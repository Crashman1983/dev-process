"""The train's differential shadow checks and recording boundaries (#378)."""
import datetime as dt
import fcntl
import json
import os
import shlex
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from threading import Barrier, Event, Thread

import pytest
from test_select_shadow_policy import ts
from test_train import _branch, _find_merge_certificate, _git, _load_train, _main_commit, _phases, _repo, _train
from test_train_guard import _cert_on

STAMP = "20261204-1200"
CFG = "docs/process/testing.local.json"
POLICY = {"full_paths": [], "select_stacks": ["py"]}
SUITE = 'test ! -e src/red.py'


def _fixture(render, path, *, shadow=True, red=False, push=False, suite=SUITE):
    out = render(path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    cfg = {"merge_suite": suite, "stacks": {"py": {
        "paths": ["src/"], "unmapped": "skip", "runner": ["echo", "{paths}"], "tests": ["tests/test_*.py"],
    }}}
    if shadow:
        cfg["select_shadow"] = POLICY
    _main_commit(out, {CFG: json.dumps(cfg)}, "configure tests")
    if push:
        hook = out / ".git/hooks/pre-push"
        hook.write_text(
            "#!/bin/sh\n"
            f'{shlex.quote(sys.executable)} scripts/process/pre_push.py "$@" >> {shlex.quote(str(path / "hook.log"))} 2>&1\n'
        )
        hook.chmod(0o755)
        bare = path / "origin.git"
        _git(out, "clone", "-q", "--bare", str(out), str(bare))
        _git(out, "remote", "add", "origin", str(bare))
        _git(out, "fetch", "-q", "origin")
        _git(out, "branch", "-q", "--set-upstream-to=origin/main", "main")
    _branch(out, "alpha", {"src/alpha.py": "pass\n"})
    if red:
        _branch(out, "red", {"src/red.py": "pass\n"})
    return out


@pytest.fixture
def pending_fixture(render):
    with ExitStack() as leases:
        def make_repo(path, **kwargs):
            out = _fixture(render, path, **kwargs)
            if kwargs.get("shadow", True):
                folder = out / ".git/process-train"
                folder.mkdir(exist_ok=True)
                lease = leases.enter_context((folder / "shadow-worker.lock").open("a"))
                fcntl.flock(lease, fcntl.LOCK_EX)
            return out

        yield make_repo


def _jobs(out):
    folder = out / ".git/process-train/shadow-jobs"
    return [json.loads(p.read_bytes()) for p in sorted(folder.glob("*.json"))]


def _logs(out):
    return "\n".join(p.read_text() for p in (out / ".git/process-train").glob("*.log"))


def _run(train, out):
    return train.main(["run", "--root", str(out), "--force"])


def test_without_the_key_nothing_shadow_happens(render, tmp_path):
    out = _fixture(render, tmp_path, shadow=False)
    assert _train(out, "run", "--force").returncode == 0
    assert not _jobs(out) and "shadow:" not in _logs(out)
    assert "departure_id" not in _phases(out)[-1]


@pytest.mark.parametrize("red", [False, True])
def test_shadow_changes_no_suite_command_environment_or_deadline(pending_fixture, tmp_path, monkeypatch, red):
    def observe(out):
        train = _load_train(out)
        runs = []
        original = subprocess.Popen
        import testing_config
        export_deadline = testing_config.export_suite_deadline
        pinned = 1_790_000_000

        def popen(argv, *args, **kwargs):
            if argv == ["sh", "-c", SUITE]:
                env = dict(kwargs["env"])
                offset = float(env.pop("PROCESS_SUITE_DEADLINE")) - pinned
                # The abort file is unique inside each checkout; its naming convention is shared.
                abort = Path(env.pop("PROCESS_SUITE_ABORT"))
                assert abort.parent.parent.name == "process-train"
                runs.append((argv, offset, env))
            return original(argv, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(testing_config, "export_suite_deadline",
                          lambda env, timeout: export_deadline(env, timeout, now=pinned))
            patch.setattr(subprocess, "Popen", popen)
            assert _run(train, out) == 0
        return runs

    baseline = pending_fixture(tmp_path / "base", shadow=False, red=red)
    shadow = pending_fixture(tmp_path / "shadow", red=red)
    baseline_runs, shadow_runs = observe(baseline), observe(shadow)
    assert baseline_runs and baseline_runs == shadow_runs
    assert _jobs(shadow)


@pytest.mark.parametrize("red", [False, True])
def test_shadow_changes_no_verdict(pending_fixture, tmp_path, red):
    observed = []
    for enabled in (False, True):
        out = pending_fixture(tmp_path / str(enabled), shadow=enabled, red=red)
        run = _train(out, "run", "--force")
        row = _phases(out)[-1] if run.returncode == 0 else {}
        observed.append((run.returncode, row.get("result"), row.get("branches")))
    assert observed == [(0, "green", ["alpha"])] * 2
    assert _jobs(out)


def test_shadow_changes_no_certificate(pending_fixture, tmp_path):
    counts = []
    for enabled in (False, True):
        out = pending_fixture(tmp_path / str(enabled), shadow=enabled)
        run = _train(out, "run", "--force")
        assert run.returncode == 0, run.stderr
        hit = _find_merge_certificate(out, SUITE)
        assert hit and hit["writer"] == "train" and hit["kind"] == "merge"
        assert hit["head"] == _git(out, "rev-parse", "main").stdout.strip()
        counts.append(len(list((out / ".git/process-certificates").glob("merge/*"))))
    assert counts[0] == counts[1] > 0
    assert _jobs(out)


def test_cli_push_with_shadow_matches_without(pending_fixture, tmp_path):
    for enabled in (False, True):
        path = tmp_path / str(enabled)
        out = pending_fixture(path, shadow=enabled, push=True)
        run = _train(out, "run", "--force", "--push")
        assert run.returncode == 0, run.stderr
        remote = _git(out, "--git-dir", str(path / "origin.git"), "rev-parse", "main").stdout
        assert remote == _git(out, "rev-parse", "main").stdout
        hit = _find_merge_certificate(out, SUITE)
        assert hit and hit["head"] == remote.strip()
        consumed = (path / "hook.log").read_text()
        assert f"merge certificate of tree {hit['tree'][:12]}" in consumed and "no tests run" in consumed
    assert _jobs(out)


def test_a_shadowed_train_writes_its_job_files(pending_fixture, tmp_path):
    out = pending_fixture(tmp_path)
    run = _train(out, "run", "--force")
    assert run.returncode == 0, run.stderr
    job, = _jobs(out)
    departure = _phases(out)[-1]
    assert job["suite_ran"] and job["round"] == 1
    assert job["id"] == f'{job["run"]}-r1'
    assert departure["shadow"] is True and job["departure_id"] == departure["departure_id"]


def test_a_guard_base_run_adds_no_shadow_job(pending_fixture, tmp_path, monkeypatch):
    suite = "if test -e src/alpha.py; then sleep 0.2; else sleep 1.2; fi; exit 1"
    out = pending_fixture(tmp_path, suite=suite)
    train = _load_train(out)
    main_tree = train.certificate.evidence_tree(out)
    _cert_on(lambda: {main_tree}, train, monkeypatch)

    _run(train, out)

    job, = _jobs(out)
    rnd, = _phases(out)[-1]["rounds"]
    assert job["red_path"] == rnd["red_path"] == "base-red"
    assert rnd["runs"]["base"]["suite_s"] > rnd["runs"]["first"]["suite_s"]
    assert round(job["suite_s"], 1) == rnd["runs"]["first"]["suite_s"]


def test_shadow_note_captures_only_the_first_three_of_four_rounds(pending_fixture, tmp_path, monkeypatch):
    out = pending_fixture(tmp_path, red=True, suite='test -z "$(find src -name \'red*.py\' -print -quit)"')
    _branch(out, "red-two", {"src/red-two.py": "pass\n"})
    _branch(out, "red-three", {"src/red-three.py": "pass\n"})
    train = _load_train(out)
    captures = []
    original = train._shadow_capture

    def capture(root, shadow, *args):
        if args == ("HEAD", "--absolute-git-dir"):
            captures.append(1)
        return original(root, shadow, *args)

    monkeypatch.setattr(train, "_shadow_capture", capture)
    assert _run(train, out) == 0
    assert len(_phases(out)[-1]["rounds"]) == 4
    assert len(captures) == 3
    assert [job["round"] for job in _jobs(out)] == [1, 2, 3]


def _wait_for(path, content=None):
    # The worker creates the file before it writes: wait for the content too.
    until = time.monotonic() + 30
    while time.monotonic() < until:
        if path.exists() and (content is None or path.read_text() == content):
            return
        time.sleep(0.02)
    assert path.exists()


def test_the_train_never_waits_for_the_worker(render, tmp_path, monkeypatch):
    out = _fixture(render, tmp_path)
    train = _load_train(out)
    fifo = tmp_path / "stop"
    booted = tmp_path / "booted"
    os.mkfifo(fifo)
    stub = f"open({str(booted)!r}, 'w').close(); open({str(fifo)!r}).read()"
    monkeypatch.setattr(train, "SHADOW_BOOT", stub, raising=False)
    assert _run(train, out) == 0
    _wait_for(booted)
    with fifo.open("w") as stop:
        stop.write("done")


def test_a_running_worker_never_blocks_the_next_train(render, tmp_path):
    out = _fixture(render, tmp_path)
    folder = out / ".git/process-train"
    folder.mkdir(exist_ok=True)
    with (folder / "shadow-worker.lock").open("a") as lease, (folder / "select-shadow.lock").open("a") as store:
        fcntl.flock(lease, fcntl.LOCK_EX)
        fcntl.flock(store, fcntl.LOCK_EX)
        assert _train(out, "run", "--force").returncode == 0
        assert len(_jobs(out)) == 1


def test_a_stalled_flush_never_holds_the_train_lock(render, tmp_path, monkeypatch):
    out = _fixture(render, tmp_path)
    train = _load_train(out)
    entered, finish = Event(), Event()
    answers = []

    def stall(*args):
        entered.set()
        assert finish.wait(10)

    monkeypatch.setattr(train, "_shadow_flush", stall, raising=False)
    thread = Thread(target=lambda: answers.append(_run(train, out)))
    thread.start()
    try:
        assert entered.wait(10)
        _branch(out, "second", {"src/second.py": "pass\n"})
        run = _train(out, "run", "--force")
        assert run.returncode == 0, run.stderr
    finally:
        finish.set()
        thread.join(10)
    assert answers == [0]


def test_a_stalled_capture_is_bounded(render, tmp_path, monkeypatch):
    out = _fixture(render, tmp_path)
    train = _load_train(out)
    original = subprocess.run
    budgets = []
    elapsed = []

    def run(argv, *args, **kwargs):
        if argv[:2] == ["git", "-C"] and "HEAD" in argv and "--git-common-dir" in argv:
            budgets.append(kwargs["timeout"])
            start = time.monotonic()
            try:
                return original([sys.executable, "-c", "import time; time.sleep(30)"], *args, **kwargs)
            finally:
                elapsed.append(time.monotonic() - start)
        return original(argv, *args, **kwargs)

    monkeypatch.setattr(train, "SHADOW_CAPTURE_BUDGET_S", 0.1, raising=False)
    monkeypatch.setattr(train.subprocess, "run", run)
    assert _run(train, out) == 0
    assert elapsed and sum(elapsed) < 1.1
    assert budgets and max(budgets) <= 0.1 and not _jobs(out)


@pytest.mark.parametrize("seam", ["capture", "flush", "write", "spawn"])
def test_a_raising_shadow_call_site_never_changes_the_exit(render, tmp_path, monkeypatch, seam):
    out = _fixture(render, tmp_path)
    train = _load_train(out)
    calls = []

    def fail(*args, **kwargs):
        calls.append(seam)
        raise RuntimeError(seam)

    if seam in {"capture", "flush"}:
        monkeypatch.setattr(train, "_shadow_" + seam, fail, raising=False)
    elif seam == "write":
        original = os.replace

        def replace(source, dest):
            return fail() if Path(dest).parent.name == "shadow-jobs" else original(source, dest)

        monkeypatch.setattr(train.os, "replace", replace)
    else:
        original = subprocess.Popen

        def popen(args, *rest, **kwargs):
            return fail() if args[:3] == [sys.executable, "-I", "-c"] else original(args, *rest, **kwargs)

        monkeypatch.setattr(train.subprocess, "Popen", popen)
    assert _run(train, out) == 0
    assert calls == [seam]


def test_a_train_ending_on_an_exception_skips_the_flush(render, tmp_path, monkeypatch):
    out = _fixture(render, tmp_path)
    train = _load_train(out)
    original = train._run_batch

    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("ending")

    monkeypatch.setattr(train, "_run_batch", fail)
    with pytest.raises(RuntimeError, match="ending"):
        _run(train, out)
    assert "shadow: skipped" in _logs(out) and not _jobs(out)


def test_two_trains_in_one_minute_keep_their_jobs(pending_fixture, tmp_path, monkeypatch):
    out = pending_fixture(tmp_path)
    train = _load_train(out)

    class SameMinute(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 4, 12, 0, tzinfo=tz)

    monkeypatch.setattr(train._dt, "datetime", SameMinute)
    for branch in ("alpha", "second"):
        if branch != "alpha":
            _branch(out, branch, {"src/second.py": "pass\n"})
        assert _run(train, out) == 0
    jobs = _jobs(out)
    assert len({j["id"] for j in jobs}) == 2
    assert len({j["departure_id"] for j in jobs}) == 2


def test_no_key_train_never_reopens_the_config(render, tmp_path, monkeypatch):
    out = _fixture(render, tmp_path, shadow=False)
    train = _load_train(out)
    path = out / CFG
    lane_policy = tmp_path / "lane-policy.json"
    lane_policy.write_text(json.dumps({"config": json.loads(path.read_text())}))
    # Exercise the shadow capture with the existing lane readers on their own policy source.
    monkeypatch.setenv("PROCESS_LANE_POLICY", str(lane_policy))
    original = train._run_batch

    def swapped(*args, **kwargs):
        saved = path.with_suffix(".saved")
        path.rename(saved)
        os.mkfifo(path)
        # Detect a new open before it can block on the FIFO.
        reads = []
        path_open = Path.open

        def guarded(self, *a, **kw):
            if self == path:
                reads.append(self)
                raise AssertionError("config reopened after parsing")
            return path_open(self, *a, **kw)

        try:
            with monkeypatch.context() as patch:
                patch.setattr(Path, "open", guarded)
                answer = original(*args, **kwargs)
            assert not reads
            return answer
        finally:
            path.unlink()
            saved.rename(path)

    monkeypatch.setattr(train, "_run_batch", swapped)
    assert _run(train, out) == 0


def test_the_worker_runs_the_launch_version(render, tmp_path, monkeypatch):
    out = _fixture(render, tmp_path)
    marker = tmp_path / "source"
    rel = "scripts/process/test_select.py"
    launch_code = f"open({str(marker)!r}, 'w').write('launch')\n"
    _main_commit(out, {rel: launch_code}, "launch marker")
    launch = _git(out, "rev-parse", "HEAD").stdout.strip()
    launch_blob = _git(out, "rev-parse", f"{launch}:{rel}").stdout.strip()
    passenger_code = launch_code.replace("'launch'", "'passenger'")
    _main_commit(out, {rel: passenger_code}, "passenger marker")
    root_sha = _git(out, "rev-parse", "HEAD").stdout.strip()
    assert (out / rel).read_text() == passenger_code
    assert root_sha != launch
    passenger_blob = _git(out, "rev-parse", f"HEAD:{rel}").stdout.strip()
    _git(out, "replace", launch_blob, passenger_blob)
    train = _load_train(out)
    source = getattr(train, "SHADOW_BOOT", "")
    monkeypatch.setattr(train, "SHADOW_BOOT", "import os\nos.getloadavg = lambda: (0,0,0)\n" + source, raising=False)
    monkeypatch.setattr(train.process_git, "DISK_LIMIT_PCT", 100)
    monkeypatch.setattr(train.process_git, "DISK_FLOOR_GB", 0)
    job = {"departure_id": "a" * 32, "common": out / ".git", "launch": launch, "base": root_sha,
           "cfg": {}, "settings": {}, "notes": [{"round_index": 0, "commit": root_sha, "suite_ran": True}]}
    flush = getattr(train, "_shadow_flush", lambda *a: None)
    flush(out, STAMP, {"shadow": job, "rounds": [{}]}, print)
    _wait_for(marker, "launch")
    assert marker.read_text() == "launch"


def test_an_all_conflict_round_never_inherits_a_suite_run(pending_fixture, tmp_path, monkeypatch):
    out = pending_fixture(tmp_path, red=True)
    train = _load_train(out)
    original = train.build_train

    def build(root, base, subset, stamp, log, **kw):
        result = original(root, base, subset, stamp, log, **kw)
        if subset == ["alpha"] and build.alpha_runs:
            return result[0], result[1], [], list(subset)
        if subset == ["alpha"]:
            build.alpha_runs += 1
        return result

    build.alpha_runs = 0
    monkeypatch.setattr(train, "build_train", build)
    _run(train, out)
    assert len(_jobs(out)) == 2
    assert _jobs(out)[0]["suite_ran"] and not _jobs(out)[1]["suite_ran"]


def test_concurrent_flushes_share_the_job_capacity(render, tmp_path, monkeypatch):
    out = _fixture(render, tmp_path)
    train = _load_train(out)
    monkeypatch.setattr(train, "SHADOW_MAX_JOBS", 1)
    monkeypatch.setattr(train, "SHADOW_BOOT", "")
    checkout = _git(out, "rev-parse", "HEAD").stdout.strip()
    ready = Barrier(2)
    original = train._shadow_job_red

    def red_shape(raw):
        ready.wait(timeout=5)
        return original(raw)

    monkeypatch.setattr(train, "_shadow_job_red", red_shape)
    threads = []
    for i in range(2):
        shadow = {"departure_id": str(i), "common": out / ".git", "launch": checkout, "base": checkout,
                  "cfg": {}, "settings": {}, "notes": [{"round_index": 0, "commit": checkout, "suite_ran": True}]}
        thread = Thread(target=train._shadow_flush,
                        args=(out, f"20261204-120{i}", {"shadow": shadow, "rounds": [{}]}, print))
        threads.append(thread)
        thread.start()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()
    assert len(_jobs(out)) == 1


def test_six_hundred_completed_rounds_never_fill_the_job_directory(tmp_path, monkeypatch):
    import train

    common = tmp_path / ".git"
    folder = common / train.TRAIN_DIR
    checkout = "a" * 40
    epoch = time.time()
    monkeypatch.setattr(train.time, "time", lambda: epoch)
    monkeypatch.setattr(train.subprocess, "Popen", lambda *args, **kwargs: None)
    log = []
    for i in range(600):
        shadow = {"departure_id": f"{i:032x}", "common": common, "launch": checkout, "base": checkout,
                  "cfg": {}, "settings": {}, "notes": [{"round_index": 0, "commit": checkout, "suite_ran": False}]}
        stamp = str(202612041200 + max(0, i - 1))
        train._shadow_flush(Path(train.__file__).parent, f"{stamp[:8]}-{stamp[8:]}",
                            {"shadow": shadow, "rounds": [{}]}, log.append)
        assert ts._shadow_work(tmp_path, folder) == 0
    assert not any("job directory is full" in line for line in log)
    assert len(ts._shadow_results(ts._shadow_lines(folder / ts.SHADOW_STORE))) == 600
    assert not _jobs(tmp_path)


def test_shadow_flush_checks_jobs_symlink_before_mkdir(tmp_path, monkeypatch):
    import train

    common = tmp_path / ".git"
    folder = common / train.TRAIN_DIR / train.SHADOW_JOBS
    folder.parent.mkdir(parents=True)
    folder.symlink_to(tmp_path / "absent", target_is_directory=True)
    mkdir = Path.mkdir
    attempted = []

    def record(path, *args, **kwargs):
        if path == folder:
            attempted.append(path)
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", record)
    train._shadow_flush(tmp_path, STAMP, {"shadow": {"notes": [{}], "common": common, "launch": "a" * 40}}, print)
    assert not attempted


def test_gate_red_is_the_same_with_and_without_shadow(pending_fixture, tmp_path, monkeypatch):
    outcomes = []
    for enabled in (False, True):
        out = pending_fixture(tmp_path / str(enabled), shadow=enabled)
        train = _load_train(out)
        monkeypatch.setattr(train, "_run_gates", lambda *a, **k: False)
        result = _run(train, out)
        phase = _phases(out)[-1]
        outcomes.append((result, phase["result"], phase["branches"], phase["suite"]))
    assert outcomes[0] == outcomes[1]
    assert outcomes[0][0] != 0 and not outcomes[0][2]
    job, = _jobs(out)
    assert not job["suite_ran"]


@pytest.mark.parametrize(("retry_ids", "missing_marker"), [(True, False), (False, False), (True, True)],
                         ids=["fresh-ids", "missing-ids", "partial-markers"])
def test_shadow_compares_the_final_red_retry(pending_fixture, tmp_path, retry_ids, missing_marker):
    first = tmp_path / "first"
    script = tmp_path / "suite.sh"
    script.write_text(f"""test -e src/red.py || exit 0
gitdir=$(git rev-parse --absolute-git-dir)
mkdir -p "$gitdir/merge-suite"
began=$(date +%s.%N)
if test -e {shlex.quote(str(first))}; then
    stage=s2
    printf 's1\ns2\n' > "$gitdir/merge-suite/stages"
    if test {int(missing_marker)} = 1; then
        printf 's3\n' >> "$gitdir/merge-suite/stages"
    fi
    printf '%s %s 0\n' "$began" "$began" > "$gitdir/merge-suite/s1.time"
else
    touch {shlex.quote(str(first))}
    stage=s1
    printf 's1\n' > "$gitdir/merge-suite/stages"
fi
printf '%s %s 1\n' "$began" "$(date +%s.%N)" > "$gitdir/merge-suite/$stage.time"
if test "$stage" = s1 || test {int(retry_ids)} = 1; then
    printf '{{"tests/test_%s.py::test_red": true}}\n' "$stage" > "$stage.lastfailed"
fi
exit 1
""")
    out = pending_fixture(tmp_path, red=True, suite=f"sh {shlex.quote(str(script))}")
    cfg = json.loads((out / CFG).read_bytes())
    cfg["red_ids"] = [{"stage": stage, "lastfailed": f"{stage}.lastfailed"} for stage in ("s1", "s2")]
    _main_commit(out, {CFG: json.dumps(cfg)}, "configure stage failure ids")

    assert _run(_load_train(out), out) == 0
    phase = _phases(out)[-1]["rounds"][0]
    assert phase["red_path"].startswith("dropped:")
    assert phase["red_tests"]["stages"] == ["s1"]
    job = next(job for job in _jobs(out) if job["round"] == 1)
    result = ts.shadow_compare({"py": ["tests/test_s1.py"]}, job["cfg"]["stacks"],
                               {"tests/test_s1.py", "tests/test_s2.py"},
                               job["red_tests"], job["red_path"], job["ids_cut"])
    assert result["held"] == 0
    assert result["red"]["known"] is (retry_ids and not missing_marker)
    if retry_ids:
        assert result["missed_by_class"] == {"confirmed": 1}
        assert result["missed"][0]["id"] == "tests/test_s2.py::test_red"
        if missing_marker:
            assert result["red"]["reason"] == "unreadable stage marker"
    else:
        assert result["red"]["reason"] == "red set is from the first run only"


def test_gate_flake_then_suite_drop_counts_as_skipped_and_unknown(pending_fixture, tmp_path, monkeypatch):
    out = pending_fixture(tmp_path, red=True)
    train = _load_train(out)
    gates = iter([False])
    monkeypatch.setattr(train, "_run_gates", lambda *a, **k: next(gates, True))

    assert _run(train, out) == 0
    departure = _phases(out)[-1]
    assert departure["rounds"][0]["red_path"].startswith("dropped:")
    job = next(job for job in _jobs(out) if job["round"] == 1)
    assert job["suite_ran"] is False
    row = ts._shadow_observe(out, job, {**job, "kind": "result"})
    summary = ts.shadow_summary([], [row], [departure], dt.datetime.now(dt.timezone.utc), 30)
    assert row["selection"] == "skipped"
    assert summary["red_unknown"] == 1
    assert summary["skipped"] == 1


@pytest.mark.parametrize("flag", [True, False, "true", 1])
def test_an_armed_round_is_never_shadow_evidence(pending_fixture, tmp_path, flag):
    out = pending_fixture(tmp_path)
    assert _train(out, "run", "--force").returncode == 0
    job, = _jobs(out)
    row = {**job, "kind": "result"}
    legacy = ts._shadow_observe(out, job, row)
    assert legacy["selection"] != "skipped"
    if flag is True:
        found = ts._shadow_observe(out, {**job, "selected": True, "suite_ran": False}, row)
        assert found["selection"] == "skipped"
        assert found["off_reason"] == "the round ran under an armed selection"
    else:
        with pytest.raises(ValueError, match="selected"):
            ts._shadow_observe(out, {**job, "selected": flag}, row)


def test_a_selected_train_serializes_the_shadow_skip(render, tmp_path):
    from test_select_armed_train import SELECTED, _call, _change, _runs, _world

    repo, env = _world(render, tmp_path, shadow=True)
    _change(repo)
    with (repo / ".git/process-train/shadow-worker.lock").open("a") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        _call(repo, env, "train", "run", "--force", "--push")
        job, = _jobs(repo)
    assert [row[1:] for row in _runs(env)] == [SELECTED]
    assert job["selected"] is True and job["suite_ran"] is False
    result = ts._shadow_observe(repo, job, {"kind": "result"})
    assert result == {"kind": "result", "selection": "skipped",
                      "off_reason": "the round ran under an armed selection"}


def test_a_selected_gate_retry_serializes_the_shadow_skip(render, tmp_path):
    from test_select_armed_train import SELECTED, _change, _runs, _world

    repo, env = _world(render, tmp_path, shadow=True)
    _change(repo)
    code = """
import sys
sys.path.insert(0, "scripts/process")
import train

real_gates = train._run_gates
def first_red(*args, **kwargs):
    train._run_gates = real_gates
    return False

train._run_gates = first_red
raise SystemExit(train.main(["run", "--force", "--push"]))
"""
    with (repo / ".git/process-train/shadow-worker.lock").open("a") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        run = subprocess.run([sys.executable, "-c", code], cwd=repo, env=env, text=True, capture_output=True)
        assert run.returncode == 0, run.stderr
        job, = _jobs(repo)
    assert [row[1:] for row in _runs(env)] == [SELECTED]
    assert job["selected"] is True and job["suite_ran"] is False
