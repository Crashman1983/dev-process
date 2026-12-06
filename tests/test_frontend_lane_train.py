"""One-passenger train and the scoped Rule 4 exception."""
import json
import shlex
import importlib
import time

import pytest

from _helpers import TEMPLATE_SCRIPTS, commit, git, git_out, init_repo, load_script, run_py, write
from test_frontend_lane import CONFIG, POLICY, Passenger, lane, png, save

FIXTURE_POLICY = {"generator": ["true"], "min_entries": 2, "min_longest": 8}
MANIFEST = {"synthetic": True, "entries": 2, "longest": 9, "empty": True}


def train_cli(root, *args):
    return run_py(root / "scripts/process/train.py", *args, cwd=root)


def project(render, tmp_path, *, suite=None, fixture=False, shared=False, remote=False):
    root = render(tmp_path / "p", {"project_name": "lane", "modules": {"live_preview": fixture}})
    marker = tmp_path / "suite-runs"
    cmd = suite or f"git rev-parse HEAD >> {shlex.quote(str(marker))}"
    policy = POLICY | {
        "frontend_lane": POLICY["frontend_lane"] | {"suite": cmd},
        "merge_suite": f"echo ordinary >> {shlex.quote(str(tmp_path / 'ordinary'))}",
        "areas": POLICY["areas"] | {"inert": ["frontend/**/*.png"]},
    }
    if fixture:
        policy["ui_fixture"] = FIXTURE_POLICY
    if shared:
        write(root, "docs/process/ui-hygiene.local.json", json.dumps({
            "token_paths": ["frontend/ui/**"], "token_owners": ["frontend/ui/**"],
            "require_plan_for_shared": True, "check_raw_sinks": True,
        }))
    write(root, CONFIG, json.dumps(policy))
    init_repo(root)
    if remote:
        origin = tmp_path / "origin"
        git(root, "init", "--bare", str(origin))
        git(root, "remote", "add", "origin", str(origin))
        git(root, "push", "-u", "origin", "main")
    return root, marker, policy


def board(root, *, slug="widget", product="frontend/ui/widget.css", fixture=None, real_accept=False,
          real_attest=False, product_bytes=None):
    p = Passenger(root, slug=slug)
    p.keep(product=product, fixture=fixture)
    if product_bytes is not None:
        write(root, product, product_bytes)
        git(root, "add", product)
        git(root, "commit", "--amend", "--no-edit")
        p.kept = git_out(root, "rev-parse", "HEAD")
    if real_accept:
        live = root / "scripts/process/live.py"
        args = ["accept", "--work", p.stem, "--plan", p.plan]
        result = run_py(live, *args, "--words", "The layout works", cwd=root)
        assert result.returncode == 0, (result.stdout, result.stderr)
        p.accepted = save(root, "accept")
        checked = run_py(live, *args, "--check", "--expected-line", result.stdout.strip(), cwd=root)
        assert checked.returncode == 0, (checked.stdout, checked.stderr)
    else:
        p.accept()
    p.attest(real=real_attest)
    git(root, "checkout", "main")
    return p


def test_opt_out_preserves_ordinary_cli_and_config(render, tmp_path):
    """AC-1: the ordinary config projection and plan JSON have no lane keys."""
    root = render(tmp_path / "p", {"project_name": "opt-out"})
    write(root, CONFIG, "{}")
    init_repo(root)
    p = Passenger(root)
    p.keep()
    git(root, "checkout", "main")
    result = train_cli(root, "plan", "--json")
    assert result.returncode == 0, result.stderr
    view = json.loads(result.stdout)
    assert set(view) == {"integration", "base", "base_sha", "no_lead", "candidates", "ready",
                         "why", "fetch_problem", "conflicts"}
    [candidate] = view["candidates"]
    assert set(candidate) == {"branch", "sha", "seen_sha", "ahead", "behind", "eligible",
                              "reasons", "plans", "by", "skipped"}
    assert candidate["reasons"] == ["no archived plan on the branch and no review-pass report (run /finish first)"]
    cfg = load_script(TEMPLATE_SCRIPTS / "testing_config.py")
    assert "frontend_lane" not in cfg.parse({})
    assert cfg.parse({}) == cfg.config_at(root, "HEAD")
    certificate = load_script(TEMPLATE_SCRIPTS / "certificate.py")
    assert certificate.evidence_hash(json.dumps(cfg.parse({}), sort_keys=True)) == "41416e17b769b464"
    result = train_cli(root, "run", "--frontend-lane")
    assert result.returncode == 0 and "not configured at base" in result.stdout, result.stderr


def test_lane_train_stages_one_current_passenger(render, tmp_path, monkeypatch, capsys):
    """AC-8: one oldest green boards, with a second verdict on the actual staged merge."""
    root, marker, _ = project(render, tmp_path)
    now = int(time.time())
    with monkeypatch.context() as old:
        old.setenv("GIT_COMMITTER_DATE", str(now - 3600))
        first = board(root, slug="zzz-oldest")
    newer = board(root, slug="aaa-newer")
    rejected = board(root, slug="contract", product="frontend/api/types.ts")
    train = load_script(TEMPLATE_SCRIPTS / "train.py")
    original_build = train.build_train
    verifier = importlib.import_module("frontend_lane")
    original_verdict = verifier.verdict

    def stage_unreadable(wt, base, tip):
        if wt != root:
            return verifier.Verdict(False, ["injected staging read failure"], None)
        return original_verdict(wt, base, tip)

    with monkeypatch.context() as fault:
        fault.setattr(verifier, "verdict", stage_unreadable)
        assert train.main(["run", "--frontend-lane", "--root", str(root)]) == 1
        assert "injected staging read failure" in capsys.readouterr().err
        assert not marker.exists() and git_out(root, "rev-parse", "HEAD") == first.base

    def wrong_tree(*args, **kwargs):
        wt, branch, merged, dropped = original_build(*args, **kwargs)
        commit(wt, "frontend/late.ts", "export {}\n", "alter staging")
        return wt, branch, merged, dropped

    with monkeypatch.context() as fault:
        fault.setattr(train, "build_train", wrong_tree)
        assert train.main(["run", "--frontend-lane", "--root", str(root)]) == 1
        assert not marker.exists() and git_out(root, "rev-parse", "HEAD") == first.base
        assert "nobody is blamed" in capsys.readouterr().err
    result = train_cli(root, "run", "--frontend-lane", "--keep-branches")
    assert result.returncode == 0, (result.stdout, result.stderr)
    head = git_out(root, "rev-parse", "HEAD")
    assert marker.read_text().splitlines() == [head]
    assert (root / first.archive).is_file()
    assert not (root / newer.archive).exists() and not (root / rejected.archive).exists()
    assert "frontend/api/types.ts" in result.stdout
    result = train_cli(root, "run", "--frontend-lane", "--keep-branches")
    assert result.returncode == 0 and "pinned base" in result.stdout
    assert git_out(root, "rev-parse", f"{newer.slug}~1") == newer.accepted
    assert marker.read_text().splitlines() == [head]


@pytest.mark.parametrize("failure", ["red", "aborted", "no-op", "dirty", "untracked-hidden", "ref-moved"])
def test_lane_landing_requires_fresh_suite_green(render, tmp_path, monkeypatch, failure):
    """AC-9: no proof lookup or retry on a lane and the final fast-forward uses M."""
    marker = tmp_path / "suite-runs"
    command = f"git rev-parse HEAD >> {shlex.quote(str(marker))}"
    command += {"red": "; exit 1", "aborted": "; exit 75"}.get(failure, "")
    root, _, _ = project(render, tmp_path, suite=command)
    p = board(root, product="frontend/ui/icon.png", product_bytes=png(120))
    retried = train_cli(root, "run", "--frontend-lane", "--retry", "true")
    assert retried.returncode == 2 and "--retry" in retried.stderr
    assert not marker.exists()
    train = load_script(TEMPLATE_SCRIPTS / "train.py")

    def unexpected(*args, **kwargs):
        pytest.fail("ordinary suite proof or selection used by the frontend lane")

    monkeypatch.setattr(train.certificate, "find", unexpected)
    monkeypatch.setattr(train, "_remember_green_suite", unexpected)
    monkeypatch.setattr(train, "_suite_seen_green", unexpected)
    monkeypatch.setattr(train, "_certify_merge", unexpected)
    monkeypatch.setattr(train, "_suite_key", unexpected)
    if failure == "no-op":
        monkeypatch.setenv("MAKEFLAGS", "n")
    if failure in ("dirty", "untracked-hidden"):
        real_gates = train._run_gates
        if failure == "untracked-hidden":
            git(root, "config", "status.showUntrackedFiles", "no")

        def dirty_after_gates(wt, *args, **kwargs):
            result = real_gates(wt, *args, **kwargs)
            write(wt, "frontend/ui/icon.png" if failure == "dirty" else "unexpected-file", png(130))
            return result

        monkeypatch.setattr(train, "_run_gates", dirty_after_gates)
    if failure == "ref-moved":
        real_git = train._git

        def move_before_landing(wt, *args, **kwargs):
            if wt == root and args[:2] == ("merge", "--ff-only"):
                staging = train._train_worktree(root)
                ref = git_out(staging, "symbolic-ref", "HEAD")
                git(root, "update-ref", ref, p.base)
                assert args[2] == marker.read_text().strip()
            return real_git(wt, *args, **kwargs)

        monkeypatch.setattr(train, "_git", move_before_landing)
    rc = train.main(["run", "--frontend-lane", "--keep-branches", "--root", str(root)])
    current = git_out(root, "rev-parse", "HEAD")
    if failure == "ref-moved":
        assert rc == 0 and current == marker.read_text().strip()
    else:
        assert rc == 1 and current == p.base
        if failure != "no-op":
            assert len(marker.read_text().splitlines()) == 1
    assert not (tmp_path / "ordinary").exists()


def test_lane_lands_valid_d8_fixture_locally_and_refuses_publish(render, tmp_path):
    """AC-10: real acceptance/attestation, D8 manifest validation and fixture-backed landing."""
    root, marker, _ = project(render, tmp_path, fixture=True, remote=True)
    for slug, fixture in (("missing", None), ("invalid", MANIFEST | {"synthetic": False})):
        p = board(root, slug=slug, fixture=fixture)
        result = lane().verdict(root, p.base, p.slug)
        assert not result.ok and "ui-fixture.json" in result.reasons[0]
    p = board(root, fixture=MANIFEST, real_accept=True, real_attest=True)
    assert lane().verdict(root, p.base, p.slug).ok
    stage = p.stage(p.slug)
    assert lane().ui.d8_findings(root, p.base, stage) == ([], [])
    write(root, f"{p.evidence}/ui-fixture.json", json.dumps(MANIFEST | {"entries": 3}))
    changed = save(root, "edit fixture after acceptance")
    assert not lane().verdict(root, p.base, changed).ok
    git(root, "checkout", "main")
    for option in (("--push",), ("--deploy", "true"), ("--suite", "true"), ("--suite-differs-ok",),
                   ("--preboard", "true"), ("--min-candidates=1",)):
        result = train_cli(root, "run", "--frontend-lane", *option)
        assert result.returncode == 2 and option[0].split("=")[0] in result.stderr
    assert git_out(root, "rev-parse", "HEAD") == git_out(root, "rev-parse", "origin/main") == p.base
    assert not marker.exists() and not (tmp_path / "ordinary").exists()
    result = train_cli(root, "run", "--frontend-lane", "--keep-branches")
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert (root / p.archive).is_file()
    assert marker.read_text().splitlines() == [git_out(root, "rev-parse", "HEAD")]
    assert git_out(root, "rev-parse", "origin/main") == p.base
    common = root / ".git"
    assert not list(common.rglob("green-suites"))
    assert not list(common.rglob("process-gates-ok"))
    assert not (tmp_path / "ordinary").exists()


def test_lane_preflight_uses_the_pinned_base(render, tmp_path):
    """AC-8: an older integration checkout cannot omit the boarded base's preflight."""
    root, marker, policy = project(render, tmp_path, remote=True)
    old = git_out(root, "rev-parse", "HEAD")
    flag = tmp_path / "preflight"
    command = ["sh", "-c", f"touch {shlex.quote(str(flag))}; exit 1"]
    commit(root, CONFIG, json.dumps(policy | {"preflight": command}), "configure preflight")
    git(root, "push", "origin", "main")
    board(root, slug="new-base")
    git(root, "reset", "--hard", old)
    result = train_cli(root, "run", "--frontend-lane", "--keep-branches")
    assert result.returncode == 1 and "preflight" in result.stderr, (result.stdout, result.stderr)
    assert flag.is_file() and not marker.exists() and git_out(root, "rev-parse", "HEAD") == old


def test_lane_miss_requires_ordinary_tier_before_boarding(render, tmp_path):
    """AC-11: a fast report is not an ordinary worker boarding status."""
    root, marker, _ = project(render, tmp_path)
    p = board(root, product="frontend/api/types.ts")
    result = train_cli(root, "run", "--frontend-lane")
    assert result.returncode == 0 and "frontend/api/types.ts" in result.stdout
    result = train_cli(root, "plan", "--json")
    [candidate] = json.loads(result.stdout)["candidates"]
    assert not candidate["eligible"] and "/finish" in candidate["reasons"][0]
    git(root, "checkout", p.slug)
    (root / p.archive).parent.mkdir(exist_ok=True)
    git(root, "mv", p.plan, p.archive)
    write(root, p.archive, (root / p.archive).read_text().replace("tier: 1", "tier: 2"))
    save(root, "classify as Tier 2")
    git(root, "checkout", "main")
    [candidate] = json.loads(train_cli(root, "plan", "--json").stdout)["candidates"]
    assert not candidate["eligible"] and "Tier 2+" in candidate["reasons"][0]
    assert not marker.exists()


def test_shared_lane_yields_rule_four_only_after_local_suite(render, tmp_path, monkeypatch):
    """AC-12: the gate-runner stamp and Rule 4 exception cannot escape the lane."""
    root, marker, _ = project(render, tmp_path, shared=True, remote=True)
    modes = root / "scripts/process/gate_modes.py"
    restore = run_py(modes, "restore", "ui-check", "--reason", "exercise the blocking UI gate", cwd=root)
    assert restore.returncode == 0, (restore.stdout, restore.stderr)
    save(root, "arm UI hygiene")
    git(root, "push", "origin", "main")
    p = board(root, product="frontend/ui/asset.png", product_bytes=png(100))
    report = run_py(root / "scripts/process/report.py", "review-pass", "--worker", p.slug, cwd=root)
    assert report.returncode == 0, report.stderr
    [candidate] = json.loads(train_cli(root, "plan", "--json").stdout)["candidates"]
    assert candidate["eligible"] and "worker report" in candidate["by"]
    ordinary = train_cli(root, "run", "--force", "--keep-branches")
    assert git_out(root, "rev-parse", "HEAD") == p.base and not marker.exists(), (ordinary.stdout, ordinary.stderr)
    assert "shared UI primitives/tokens" in ordinary.stdout
    # The ordinary failure may update a worker hold. Clear only that test's own report.
    report = run_py(root / "scripts/process/report.py", "review-pass", "--worker", p.slug, cwd=root)
    assert report.returncode == 0, report.stderr
    train = load_script(TEMPLATE_SCRIPTS / "train.py")
    real_gates = train._run_gates

    def check_after_suite(wt, log, target=None, *, lane_pins=None):
        assert lane_pins == (p.base, git_out(wt, "rev-parse", "HEAD"))
        assert marker.read_text().strip() == lane_pins[1]
        assert real_gates(wt, log, target, lane_pins=lane_pins)
        gate = wt / "scripts/process/gate_runner.py"
        baseline = run_py(gate, cwd=wt)
        assert baseline.returncode == 1 and "shared UI primitives/tokens" in baseline.stdout
        ui = wt / "scripts/process/check_ui.py"
        wrong = run_py(ui, ".", "--frontend-lane", p.base, p.accepted, cwd=wt)
        assert wrong.returncode == 1 and "shared UI primitives/tokens" in wrong.stdout
        write(wt, "unexpected-file", "dirty")
        dirty = run_py(ui, ".", "--frontend-lane", *lane_pins, cwd=wt)
        assert dirty.returncode == 1 and "shared UI primitives/tokens" in dirty.stdout
        (wt / "unexpected-file").unlink()
        return True

    monkeypatch.setattr(train, "_run_gates", check_after_suite)
    assert train.main(["run", "--frontend-lane", "--keep-branches", "--root", str(root), "--force"]) == 0
    assert (root / p.archive).is_file()

    git(root, "reset", "--hard", p.base)
    sink = board(root, slug="sink", product="frontend/ui/widget.tsx",
                 product_bytes=b"export const X = () => <div dangerouslySetInnerHTML={{__html: html}} />;\n")
    stage = sink.stage(sink.slug)
    checked = run_py(root / "scripts/process/check_ui.py", ".", "--frontend-lane", sink.base, stage, cwd=root)
    assert checked.returncode == 1 and "dangerouslySetInnerHTML" in checked.stdout
    assert "shared UI primitives/tokens" not in checked.stdout


def test_replacement_ui_gate_gets_only_project_arguments(render, tmp_path):
    """AC-12: the pinned lane exception is private to the built-in blocking gate."""
    root, marker, _ = project(render, tmp_path, shared=True, remote=True)
    modes = root / "scripts/process/gate_modes.py"
    restore = run_py(modes, "restore", "ui-check", "--reason", "exercise a blocking replacement", cwd=root)
    assert restore.returncode == 0, (restore.stdout, restore.stderr)
    calls = tmp_path / "ui-gate-args"
    script = "scripts/project_ui_gate.py"
    write(root, script,
          "import json, sys\nfrom pathlib import Path\n"
          f"with Path({str(calls)!r}).open('a') as log:\n"
          "    log.write(json.dumps(sys.argv[1:]) + '\\n')\n")
    write(root, "docs/process/gates.local.json", json.dumps({
        "ui-check": {"module": None, "command": [script, "project-argument"]},
    }))
    save(root, "configure a blocking project UI gate")
    git(root, "push", "origin", "main")
    board(root)

    result = train_cli(root, "run", "--frontend-lane", "--keep-branches")
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert marker.read_text().splitlines() == [git_out(root, "rev-parse", "HEAD")]
    assert [json.loads(row) for row in calls.read_text().splitlines()] == [["project-argument"]]
