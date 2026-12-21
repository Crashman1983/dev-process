import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import copier
import pytest

# measurement fixtures carry their own toy tests; they are data, not part of this suite
collect_ignore_glob = ["fixtures/route-words/*"]

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)
try:
    import _helpers  # noqa: E402
except ModuleNotFoundError:
    _helpers = None

# a test that loads a gate straight from template/ (test_review._cr) triggers lazy imports
# later, outside its own guard — a __pycache__ there rides along into every render
sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parent.parent  # holds copier.yml + template/

_BASE_DEFAULTS = {
    "harnesses": {"claude": True, "antigravity": False, "copilot": False, "agents_md": False},
    "modules": {
        "speckit": False, "doc_drift_gate": False, "arch_onboarding": False,
        "feature_registry": False, "github_issues": False, "contracts": False,
        "git_hooks": False, "security_floor": False, "sbom": False,
        "telemetry": False, "arch_docs": False, "github_master": False,
        "design_contracts": False, "sim_pool": False, "tower_ui": False,
        "optimization": False, "inventories": False, "live_preview": False,
    },
    "ci": {"github": True},
}


def _merge_data(data: dict) -> dict:
    # merge partial harnesses/modules/ci dicts over the defaults — a test passing
    # {"copilot": True} keeps claude on, matching the old `| default(true)`
    # semantics that lived in the (Windows-hostile) template path names
    full = {k: dict(v) for k, v in _BASE_DEFAULTS.items()}
    rest = dict(data)
    for key in ("harnesses", "modules", "ci"):
        if key in rest:
            full[key] = {**full[key], **rest.pop(key)}
    full.update(rest)
    return full


def _copy(src: Path, dst: Path, data: dict, **kwargs) -> Path:
    copier.run_copy(str(src), str(dst), data=_merge_data(data),
                    defaults=True, unsafe=True, quiet=True, **kwargs)
    return dst


@contextlib.contextmanager
def _dir_lock(lock_path: Path):
    """Cross-platform atomic directory lock (POSIX + Windows) for cross-worker caching."""
    deadline = time.monotonic() + 180.0
    while True:
        try:
            lock_path.mkdir()
            break
        except FileExistsError:
            if time.monotonic() > deadline:
                raise TimeoutError(f"timed out waiting for render cache lock {lock_path}")
            time.sleep(0.05)
    try:
        yield
    finally:
        try:
            lock_path.rmdir()
        except OSError:
            pass


def _shared_cache_root(tmp_path_factory) -> Path:
    base = tmp_path_factory.getbasetemp()
    # Under pytest-xdist each worker gets `<basetemp>/popen-gwN`; share `<basetemp>` across workers.
    root = base.parent if os.environ.get("PYTEST_XDIST_WORKER") else base
    cache = root / "_render_cache"
    cache.mkdir(parents=True, exist_ok=True)
    return cache


@pytest.fixture(scope="session")
def _cache_root(tmp_path_factory) -> Path:
    return _shared_cache_root(tmp_path_factory)


@pytest.fixture(scope="session")
def _template_src(_cache_root: Path) -> Path:
    # Render from a git-free snapshot of the template so copier copies the
    # working tree directly: deterministic and inclusive of files added since
    # the last release tag. Rendering straight from the git repo would pin to
    # that tag, hiding any template file committed (or still uncommitted)
    # after it — which would make every new module untestable.
    snap = _cache_root / "template-src"
    ready = _cache_root / "template-src.ready"
    if ready.exists():
        return snap
    with _dir_lock(_cache_root / "template-src.lock"):
        if not ready.exists():
            staging = _cache_root / f".tmp-src-{os.getpid()}"
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / "copier.yml", staging / "copier.yml")
            shutil.copytree(REPO / "template", staging / "template")
            shutil.rmtree(snap, ignore_errors=True)
            staging.rename(snap)
            ready.write_text("1", encoding="utf-8")
    return snap


@pytest.fixture(scope="session")
def _rendered(_template_src: Path, _cache_root: Path):
    """Render each distinct normalized answer set once across all workers and hand out copies.

    A render costs ~1.5s of fixed copier startup (parse copier.yml, build the
    Jinja environment, walk the template) no matter how small the result is,
    and the suite asks for one per test. Normalizing defaults before hashing and
    sharing the cache across xdist workers avoids redundant renders completely.
    """
    store: dict[str, Path] = {}

    def _get(raw: bool, data: dict, kwargs: dict) -> Path:
        norm = data if raw else _merge_data(data)
        key = json.dumps([raw, norm, kwargs], sort_keys=True, default=repr)
        cached = store.get(key)
        if cached is not None:
            return cached
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
        target = _cache_root / f"r-{digest}"
        ready = _cache_root / f"r-{digest}.ready"
        if not ready.exists():
            with _dir_lock(_cache_root / f"r-{digest}.lock"):
                if not ready.exists():
                    staging = _cache_root / f".tmp-r-{digest}-{os.getpid()}"
                    shutil.rmtree(staging, ignore_errors=True)
                    copier.run_copy(str(_template_src), str(staging), data=norm,
                                    defaults=True, unsafe=True, quiet=True, **kwargs)
                    shutil.rmtree(target, ignore_errors=True)
                    staging.rename(target)
                    ready.write_text("1", encoding="utf-8")
        store[key] = target
        return target

    return _get


@pytest.fixture(scope="session")
def _rendered_git(_rendered, _cache_root: Path):
    """Cache a pre-initialized git repo (branch + initial commit) per answer set."""
    store: dict[str, Path] = {}

    def _get(raw: bool, data: dict, kwargs: dict, branch: str = "main", message: str = "base") -> Path:
        norm = data if raw else _merge_data(data)
        key = json.dumps([raw, norm, kwargs, branch, message], sort_keys=True, default=repr)
        cached = store.get(key)
        if cached is not None:
            return cached
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
        target = _cache_root / f"g-{digest}"
        ready = _cache_root / f"g-{digest}.ready"
        if not ready.exists():
            src = _rendered(raw, data, kwargs)
            with _dir_lock(_cache_root / f"g-{digest}.lock"):
                if not ready.exists():
                    staging = _cache_root / f".tmp-g-{digest}-{os.getpid()}"
                    shutil.rmtree(staging, ignore_errors=True)
                    shutil.copytree(src, staging, symlinks=True)
                    for cmd in (
                        ("init", "-q", "-b", branch),
                        ("config", "user.email", "t@t"),
                        ("config", "user.name", "t"),
                        ("config", "gc.auto", "0"),
                        ("config", "maintenance.auto", "false"),
                        ("add", "-A"),
                        ("commit", "-q", "-m", message),
                    ):
                        subprocess.run(["git", *cmd], cwd=staging, check=True,
                                       capture_output=True, text=True)
                    shutil.rmtree(target, ignore_errors=True)
                    staging.rename(target)
                    ready.write_text("1", encoding="utf-8")
        store[key] = target
        return target

    return _get


@pytest.fixture(scope="session")
def render_ro(_rendered):
    """Return the cached read-only rendered tree directly (zero copytree).
    Callers MUST NOT mutate anything inside the returned path."""
    def _f(data: dict, *, raw: bool = False, **kwargs) -> Path:
        return _rendered(raw, data, kwargs)

    return _f


@pytest.fixture
def render(_rendered, _rendered_git):
    if _helpers is not None:
        _helpers._GIT_CACHE_FN = _rendered_git

    def _f(dst: Path, data: dict, **kwargs) -> Path:
        shutil.copytree(_rendered(False, data, kwargs), dst, dirs_exist_ok=True)
        if _helpers is not None:
            _helpers._RENDER_ORIGINS[dst.resolve()] = (False, data, kwargs)
        return dst

    return _f


@pytest.fixture
def render_git(_rendered_git):
    """Copy a cached pre-initialized git repo (with initial commit) into `dst`."""
    def _f(dst: Path, data: dict, *, raw: bool = False, branch: str = "main",
           message: str = "base", **kwargs) -> Path:
        src = _rendered_git(raw, data, kwargs, branch=branch, message=message)
        shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)
        return dst

    return _f


@pytest.fixture
def render_raw(_rendered, _rendered_git):
    """Render passing ONLY the given answers — unlike `render`, no full modules
    dict is injected, so profile-derived module defaults actually apply."""
    if _helpers is not None:
        _helpers._GIT_CACHE_FN = _rendered_git

    def _f(dst: Path, data: dict, **kwargs) -> Path:
        shutil.copytree(_rendered(True, data, kwargs), dst, dirs_exist_ok=True)
        if _helpers is not None:
            _helpers._RENDER_ORIGINS[dst.resolve()] = (True, data, kwargs)
        return dst

    return _f


@pytest.fixture
def render_into(_template_src):
    # Not cached: this one renders *onto* an existing seed, so the result
    # depends on what is already there, not on the answers alone.
    def _f(dst: Path, seed: Path, data: dict, **kwargs) -> Path:
        shutil.copytree(seed, dst, dirs_exist_ok=True)
        return _copy(_template_src, dst, data, **kwargs)

    return _f


@pytest.fixture(autouse=True)
def _own_lanes(monkeypatch, tmp_path_factory):
    # the host's lanes (`~/.local/state/process-lanes`) are the host's: a finish or a train
    # under test holds `full` (v2.97 B7) and would queue behind a real run, or tests behind
    # each other. Outside the test's tree, which must stay clean. A test about the lane
    # directory itself drops or sets the variable.
    monkeypatch.setenv("PROCESS_LANE_DIR", str(tmp_path_factory.mktemp("lanes")))


@pytest.fixture(scope="session")
def _path_without_review_clis(tmp_path_factory) -> str | None:
    # a review without --harness routes to another CLI set up on this host (v2.117, #478): a
    # host with `agy` or `codex` installed would route the suite's reviews there. Each PATH
    # folder holding one is replaced by a folder of links to everything else in it.
    dirs = os.environ.get("PATH", "").split(os.pathsep)
    out = []
    for d in dirs:
        if d and any(shutil.which(c, path=d) for c in ("agy", "codex")):
            shadow = tmp_path_factory.mktemp("path")
            for entry in Path(d).iterdir():
                if entry.name not in ("agy", "codex"):
                    (shadow / entry.name).symlink_to(entry)
            d = str(shadow)
        out.append(d)
    return None if out == dirs else os.pathsep.join(out)


@pytest.fixture(autouse=True)
def _no_host_review_clis(monkeypatch, _path_without_review_clis):
    # a routing test puts its own fake CLIs on PATH
    if _path_without_review_clis:
        monkeypatch.setenv("PATH", _path_without_review_clis)


@pytest.fixture(autouse=True)
def _outside_ci(monkeypatch):
    # the tests exercise local behaviour (hook wiring, notes); the CI runner's
    # own CI/GITHUB_ACTIONS variables must not switch it off under them
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    # the owner digest links screenshots to the blob view when these name a CI run
    for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_SHA"):
        monkeypatch.delenv(k, raising=False)
    # dispatch refuses to start on a nearly full filesystem; a parallel suite fills
    # the host's /tmp towards that limit, and a test about something else then fails
    # on the host's disk. The disk-guard tests set or drop the variables themselves; the
    # floor (#446: dispatch refuses and the train halts below it) is off alike.
    monkeypatch.setenv("PROCESS_DISK_LIMIT_PCT", "100")
    monkeypatch.setenv("PROCESS_DISK_FLOOR_GB", "0")
    # this repository's own train runs this suite with its abort marker set (v2.95): a dispatch
    # test that refuses a start appends `disk-full …` to it (v2.98 B1), and a lane test its
    # `lane-busy …` — every train would abort on its own tests. A test about the marker sets it.
    monkeypatch.delenv("PROCESS_SUITE_ABORT", raising=False)
    # a suite run inside a dispatched worker inherits its PROCESS_WORKER — a branch of the
    # outer repository, none of a test's: report.py would refuse it (v2.97 B8)
    monkeypatch.delenv("PROCESS_WORKER", raising=False)
    # …and its track and report sync: a test's reports must not carry the outer track or push
    # report refs to a test origin
    monkeypatch.delenv("PROCESS_TRACK", raising=False)
    monkeypatch.delenv("PROCESS_REPORT_SYNC", raising=False)
    # …and its run id (v2.142): a test that sets PROCESS_WORKER would stamp the outer run's id
    # on its own lines, and a test record's `session_report` would skip them as another run's
    monkeypatch.delenv("PROCESS_RUN_ID", raising=False)
    # …and the slot lock its parent holds for a hand-over (v2.142): a test's report takes its own
    monkeypatch.delenv("PROCESS_SLOT_LOCK_HELD", raising=False)
