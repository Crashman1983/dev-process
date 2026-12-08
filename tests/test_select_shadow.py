"""Shadow configuration, comparison and worker evidence (#378)."""
import builtins
import pytest
import datetime as dt
import errno
import fcntl
import subprocess
import sys
import time
import json
import os
from pathlib import Path

from test_select_shadow_policy import APP, WEB, _branch, _cfg, _commit_files, _git, _set_config, _write, testing_config, ts

import train
from test_select_shadow_policy import repo as repo

NOW = dt.datetime.now(dt.timezone.utc)


@pytest.mark.parametrize("block", [None, [], {"select_stacks": ["app"], "full_paths": []}])
def test_parse_drops_the_shadow_key(block):
    raw = _cfg()
    del raw["select_shadow"]
    assert testing_config.parse({**raw, "select_shadow": block}) == testing_config.parse(raw)


@pytest.mark.parametrize("block", [
    None, [], {}, {"unknown": True}, {"select_stacks": [[]], "full_paths": []},
    {"select_stacks": ["app", "app"], "full_paths": []},
    {"select_stacks": ["app"], "full_paths": [4]},
    {"select_stacks": ["unknown"], "full_paths": []},
    {"select_stacks": ["app"], "full_paths": [], "config_files": {"app": ["x/y"]}},
])
def test_shadow_settings_never_raises(block):
    read = getattr(testing_config, "shadow_settings", lambda _: {})
    assert read(_cfg(select_shadow=block)).get("error")


@pytest.mark.parametrize("ref", ["", "--help"])
def test_shadow_settings_rejects_invalid_refs(repo, monkeypatch, ref):
    def unexpected_git(*args, **kwargs):
        pytest.fail("invalid refs must be rejected before invoking Git")

    monkeypatch.setattr(subprocess, "run", unexpected_git)
    assert "invalid ref" in testing_config.shadow_settings_at(repo, ref)["error"]


def test_the_live_hooks_require_opt_in(repo):
    cfg = testing_config.load(repo)
    notes = []
    assert ts.train_selection(repo, repo, _git(repo, "rev-parse", "HEAD"), cfg, log=notes.append) is None
    assert not notes
    assert not ts.read_record(repo)


def test_shadow_settings_without_a_sibling_import_path(repo, monkeypatch):
    original = builtins.__import__

    def standalone(name, *args, **kwargs):
        if name == "process_git":
            raise ModuleNotFoundError("process_git unavailable")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", standalone)
    assert testing_config.shadow_settings_at(repo, None)["select_stacks"] == ["app", "web"]
    assert "process_git unavailable" in testing_config.shadow_settings_at(repo, "HEAD")["error"]


def test_the_live_key_joins_drift_detection():
    assert testing_config.SELECTION_KEYS == ("train_select",)
    with pytest.raises(testing_config.ConfigError, match="train_select needs merge_suite"):
        testing_config.parse({"train_select": {}})


def _red_sources(*ids):
    return {"stages": ["suite"], "sources": [{"stage": "suite", "rootdir": ".", "ids": list(ids)}]}


def _comparison(selected, red, red_path="none-survived", cut=False):
    compare = getattr(ts, "shadow_compare", lambda *args: {})
    return compare(selected, testing_config.parse(_cfg())["stacks"], set(), red, red_path, cut)


def test_red_ids_under_targets_or_full_stacks_are_held():
    result = _comparison({"app": ["tests/app/pay"], "web": "full"},
                         _red_sources("tests/app/pay/test_pay.py::test_it[x]", "web/tests/a/a.test.ts::fails"))
    assert result.get("held") == 2
    assert result["red"]["n_narrowed"] == 1


@pytest.mark.parametrize(("backend_tests", "lint_tests"), [
    (["backend/tests/test_*.py"], []),
    (["backend/tests/test_*.py"], ["backend/tests/test_*.py"]),
    ([], []),
])
def test_a_full_overlapping_stack_cannot_hide_a_missed_red_id(backend_tests, lint_tests):
    cfg = testing_config.parse({"stacks": {
        "backend": {**APP, "paths": ["backend/**"], "tests": backend_tests},
        "testlint": {**APP, "paths": ["backend/tests/**"], "tests": lint_tests},
    }})
    selected = {"backend": ["backend/tests/test_a.py"], "testlint": "full"}
    red = _red_sources("backend/tests/test_b.py::test_b")
    result = ts.shadow_compare(selected, cfg["stacks"], set(), red, "none-survived", False)
    assert result["missed_n"] == 1


@pytest.mark.parametrize(("path", "classification"), [
    ("dropped:feature", "confirmed"), ("none-survived", "confirmed"), ("flaky", "flake"),
    ("green", "flake"), ("load-stop", "load"), ("aborted", "unconfirmed"),
])
def test_a_missed_red_id_is_classified_by_red_path(path, classification):
    result = _comparison({"app": ["tests/app/pay"]}, _red_sources("tests/app/core/test_core.py::test_it"), path)
    assert result.get("missed_by_class") == {classification: 1}


def test_an_unowned_red_id_is_a_missed_unowned_entry():
    result = _comparison({"app": "full"}, _red_sources("elsewhere/test_it.py::test_it"))
    assert result.get("unowned_n") == 1 and result["missed"][0]["unowned"]


@pytest.mark.parametrize("coverage", ["empty", "missing", "same-stage", "marker", "stale", "cut"])
def test_partial_coverage_counts_misses_as_a_lower_bound(coverage):
    red = _red_sources("tests/app/core/test_core.py::test_core")
    if coverage in {"empty", "missing"}:
        red["stages"].append("another")
        if coverage == "empty":
            red["sources"].append({"stage": "another", "ids": []})
    elif coverage == "same-stage":
        red["sources"].append({"stage": "suite", "reason": "missing lastfailed"})
    elif coverage == "marker":
        red["reason"] = "unreadable stage marker"
    elif coverage == "stale":
        red["sources"][0]["reason"] = "stale lastfailed"
    result = _comparison({"app": ["tests/app/pay"]}, red, cut=coverage == "cut")
    assert result.get("missed_n") == 1 and result["red"]["known"] is False


def test_class_counters_are_uncapped():
    result = _comparison({"app": []}, _red_sources(*(f"tests/app/core/test_core.py::test_{i}" for i in range(60))))
    assert result.get("missed_by_class") == {"confirmed": 60}
    assert len(result["missed"]) == 50


def _time(offset=0):
    return (NOW + dt.timedelta(seconds=offset)).isoformat()


def _job(root, ident="job", **fields):
    folder = root / ".git/process-train/shadow-jobs"
    folder.mkdir(parents=True, exist_ok=True)
    job = {"v": 1, "id": ident, "kind": "job", "run": "run", "departure_id": ident,
           "commit": "a" * 40, "base": "b" * 40,
           "t": dt.datetime.now(dt.timezone.utc).isoformat(), "round": 1, "suite_ran": False, "settings": {},
           **fields}
    (folder / f"{ident}.json").write_text(json.dumps(job))
    return job


def _result(ident, **fields):
    return {"v": 1, "kind": "result", "id": ident, "t": _time(-60),
            "selection": "on", "red": {"known": True, "n_narrowed": 1}, "red_path": "none-survived",
            **fields}


def _summary(jobs=(), rows=(), phases=()):
    return getattr(ts, "shadow_summary", lambda *args: {})(jobs, rows, phases, NOW, 30)


def test_item_one_needs_a_narrowed_red_id():
    summary = _summary(rows=[_result("a", red={"known": True, "n_narrowed": 0}), _result("b")])
    assert summary.get("arming", [{}])[0].get("have") == 1


def test_report_aggregates_classes_over_rows():
    rows = [_result("a", missed_by_class={"confirmed": 60, "load": 1}),
            _result("b", missed_by_class={"load": 20, "flake": 4}),
            _result("a", missed_by_class={"confirmed": 60})]
    assert _summary(rows=rows).get("missed_by_class") == {"confirmed": 60, "load": 21, "flake": 4, "unconfirmed": 0}


@pytest.mark.parametrize(("rounds", "jobs", "missing"), [
    ([(1, 4)], [(1, 1), (1, 2), (1, 3)], 1),
    ([(1, 3)], [(1, 1), (1, 3)], 1),
    ([(1, 1), (2, 1)], [(1, 1)], 1),
    ([(1, 1)], [(1, 1)], 0),
])
def test_unrecorded_trains_mark_a_partial_window(rounds, jobs, missing):
    phases = [{"shadow": True, "stamp": "same minute", "departure_id": str(dep), "ended": _time(-60),
               "rounds": [{"runs": {"first": {"n": 1}}}] * n} for dep, n in rounds]
    jobs = [{"id": f"{dep}-{i}", "departure_id": str(dep), "round": i, "t": _time(-60)}
            for dep, i in jobs]
    summary = _summary(jobs=jobs, phases=phases)
    assert summary.get("unrecorded_rounds") == missing
    assert summary["pending"] == len(jobs)
    assert summary["arming"][4]["partial"]


@pytest.mark.parametrize(("phase", "unreadable"), [
    ({"stamp": "before opt-in"}, 0),
    (None, 1),
    ({"shadow": False, "ended": _time()}, 1),
    ({"shadow": True, "ended": _time(), "rounds": [], "departure_id": ""}, 1),
])
def test_only_shadow_departures_require_shadow_metadata(phase, unreadable):
    summary = _summary(rows=[_result("old", t=_time(-31 * 86400))], phases=[phase])
    assert summary["unreadable_phases"] == unreadable
    assert summary["arming"][4]["partial"] is bool(unreadable)


def test_shadow_report_prints_counts_window_and_arming_items(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    report = getattr(ts, "shadow_report", lambda _: 2)
    assert report([]) == 0
    printed = capsys.readouterr().out
    for label in ("config", "oldest", "pending", "pending (stale)", "unfinished",
                  "unrecorded_rounds", "confirmed", "arming item 7"):
        assert label in printed


def _store_rows(root):
    path = root / ".git/process-train/select-shadow.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_report_ignores_a_replaced_or_nonregular_marker_mtime(repo, monkeypatch, capsys):
    _job(repo)
    folder = repo / ".git/process-train"
    state = folder / ts.SHADOW_STATE / "job"
    state.parent.mkdir()
    old = repo / "old"
    old.touch()
    os.utime(old, (0, 0))
    state.symlink_to(old)
    monkeypatch.chdir(repo)
    # Simulate a swap after the reader verified and closed the original marker.
    monkeypatch.setattr(ts, "_shadow_state", lambda *_: "started")
    assert ts.shadow_report(["--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["pending"] == 1 and result["unfinished"] == 0


def _compute(root):
    return getattr(ts, "shadow_compute", lambda _: 2)(root)


@pytest.mark.parametrize(("exc", "why"), [(RuntimeError("job failed"), "job failed"), (MemoryError(), "MemoryError")])
def test_an_exception_in_one_job_is_an_error_row(repo, monkeypatch, exc, why):
    _job(repo, "a", suite_ran=True, commit="a" * 40, base="b" * 40, cfg={})
    _job(repo, "b")

    def fail(*args, **kwargs):
        raise exc

    monkeypatch.setattr(ts, "shadow_selection", fail)
    ts._shadow_work(repo, repo / ".git/process-train")
    rows = {r["id"]: r for r in _store_rows(repo)}
    assert rows.get("a", {}).get("why") == why
    assert rows["b"]["selection"] == "skipped"


@pytest.mark.parametrize("fails", [False, True])
def test_completed_job_frees_its_slot_and_preserves_the_report(repo, monkeypatch, fails):
    job = _job(repo, suite_ran=fails, commit="a" * 40, base="b" * 40, cfg={})
    folder = repo / ".git/process-train"
    path = folder / ts.SHADOW_JOBS / "job.json"
    slot = folder / ts.SHADOW_STATE / "slots/0"
    slot.parent.mkdir(parents=True)
    os.link(path, slot)
    if fails:
        def fail(*args, **kwargs):
            raise RuntimeError("observation failed")

        monkeypatch.setattr(ts, "shadow_selection", fail)
    ts._shadow_work(repo, folder)
    row, = _store_rows(repo)
    assert row["kind"] == ("error" if fails else "result")
    assert not path.exists()
    assert not slot.exists()
    assert (row["departure_id"], row["round"]) == (job["departure_id"], job["round"])
    phases = [{"ended": job["t"], "departure_id": job["departure_id"], "shadow": True,
               "rounds": [{"runs": {"first": {}}}]}]
    with_job = _summary(jobs=[job], rows=[row], phases=phases)
    assert with_job == _summary(rows=[row], phases=phases)
    assert with_job["jobs"] == with_job["arming"][3]["have"]["trains"] == 1
    assert with_job["unrecorded_rounds"] == 0


def test_worker_reclaims_the_slot_after_an_interrupted_cleanup(repo):
    job = _job(repo)
    folder = repo / ".git/process-train"
    path = folder / ts.SHADOW_JOBS / "job.json"
    slot = folder / ts.SHADOW_STATE / "slots/0"
    slot.parent.mkdir(parents=True)
    os.link(path, slot)
    row = _result("job", departure_id=job["departure_id"], round=job["round"], t=job["t"])
    ts._shadow_append(folder, row)
    assert ts._shadow_work(repo, folder) == 0
    assert _store_rows(repo) == [row]
    assert not slot.exists() and not path.exists()


@pytest.mark.parametrize("field", ["commit", "base"])
@pytest.mark.parametrize("bad_ref", [None, 42, "", "--help", "HEAD", "z" * 40, "a" * 41])
@pytest.mark.parametrize("observe", [False, True])
def test_shadow_git_reads_require_full_object_ids(repo, monkeypatch, field, bad_ref, observe):
    job = {"commit": "a" * 40, "base": "b" * 64, "cfg": {}, "settings": {}, "suite_ran": True}
    job[field] = bad_ref
    calls = []

    def git_read(*args, **kwargs):
        calls.append(args)
        return []

    monkeypatch.setattr(ts, "paths_in_flight", git_read)
    monkeypatch.setattr(ts, "_tree_entries", git_read)
    if observe:
        with pytest.raises(ValueError, match="invalid commit/base ref"):
            ts._shadow_observe(repo, job, {})
    else:
        diagnosis = ts.shadow_selection(repo, job["commit"], job["base"], {}, {})
        assert diagnosis == (None, "invalid commit/base ref", {})
    assert not calls


def test_invalid_commit_is_rejected_even_when_the_suite_did_not_run(repo):
    with pytest.raises(ValueError, match="invalid commit/base ref"):
        ts._shadow_observe(repo, {"commit": "HEAD", "base": "b" * 40, "settings": {}, "suite_ran": False}, {})


def test_a_short_write_is_a_failure(repo, monkeypatch):
    _job(repo)
    original = os.write

    def short(fd, data):
        return original(fd, data[:-1])

    monkeypatch.setattr(os, "write", short)
    ts._shadow_work(repo, repo / ".git/process-train")
    assert (repo / ".git/process-train/shadow-state/job").exists()
    assert _store_rows(repo) == []


def test_worker_records_an_invalid_job_stem_and_continues(repo):
    _job(repo, "x.y")  # same stem on every Python: "...json" changed its stem in 3.14
    _job(repo, "valid")
    folder = repo / ".git/process-train"
    assert ts._shadow_work(repo, folder) == 0
    rows = {r["id"]: r for r in _store_rows(repo)}
    assert rows["x.y"]["kind"] == "error" and "invalid job stem" in rows["x.y"]["why"]
    assert rows["valid"]["kind"] == "result"


def test_age_trim_does_not_use_invalid_stems_as_marker_paths(repo):
    _job(repo, "x.y", t=_time(-91 * 86400))
    _job(repo, "valid")
    folder = repo / ".git/process-train"
    (folder / ts.SHADOW_STATE).mkdir()
    assert ts._shadow_work(repo, folder) == 0
    assert (folder / ts.SHADOW_STATE).is_dir()
    assert not (folder / ts.SHADOW_JOBS / "x.y.json").exists()
    row, = _store_rows(repo)
    assert (row["id"], row["kind"]) == ("valid", "result")


def test_worker_refuses_to_write_through_a_marker_symlink(repo, tmp_path):
    _job(repo, "unsafe")
    _job(repo, "valid")
    folder = repo / ".git/process-train"
    state = folder / ts.SHADOW_STATE
    state.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("sentinel")
    (state / "unsafe").symlink_to(outside)
    assert ts._shadow_work(repo, folder) == 0
    assert outside.read_text() == "sentinel"
    rows = {r["id"]: r for r in _store_rows(repo)}
    assert rows["unsafe"]["kind"] == "error" and rows["valid"]["kind"] == "result"


def test_the_age_trim_keeps_the_boundary(repo):
    now = dt.datetime.now(dt.timezone.utc)  # not NOW: a long suite run must not age the margin away
    old = _job(repo, "old", t=(now - dt.timedelta(days=90, hours=1)).isoformat())
    young = _job(repo, "young", t=(now - dt.timedelta(days=90) + dt.timedelta(hours=1)).isoformat())
    path = repo / ".git/process-train/select-shadow.jsonl"
    path.write_text("".join(json.dumps(_result(j["id"], t=j["t"])) + "\n" for j in (old, young)))
    _compute(repo)
    assert {r["id"] for r in _store_rows(repo)} == {"young"}
    assert sorted(p.stem for p in (path.parent / "shadow-jobs").glob("*.json")) == ["young"]


def test_a_store_read_error_leaves_bytes_and_jobs_untouched(repo, monkeypatch):
    _job(repo)
    folder = repo / ".git/process-train"
    store = folder / ts.SHADOW_STORE
    before = ts._shadow_encode(_result("previous"))
    store.write_bytes(before)
    read = ts._shadow_reader

    def fail_store(path):
        if path == store:
            raise OSError(errno.EIO, "injected store read failure")
        return read(path)

    monkeypatch.setattr(ts, "_shadow_reader", fail_store)
    with pytest.raises(OSError, match="injected store read failure"):
        ts._shadow_work(repo, folder)
    with pytest.raises(OSError, match="injected store read failure"):
        ts._shadow_trim_rows(store, NOW)
    assert store.read_bytes() == before
    assert ts._shadow_state(folder, "job") == ""


@pytest.mark.parametrize("ending", [b"\n", b""])
def test_a_corrupt_store_line_survives_a_worker_run(repo, ending):
    _job(repo)
    store = repo / ".git/process-train" / ts.SHADOW_STORE
    corrupt = b"corrupt row" + ending
    store.write_bytes(ts._shadow_encode(_result("expired", t=_time(-91 * 86400))) + corrupt)

    assert _compute(repo) == 0
    assert store.read_bytes().startswith(corrupt)
    summary = _summary(rows=ts._shadow_lines(store))
    assert summary["malformed_rows"] == 1
    assert summary["results"] == 1


def test_store_trim_does_not_replace_a_store_under_the_limits(tmp_path):
    store = tmp_path / ts.SHADOW_STORE
    store.write_bytes(ts._shadow_encode(_result("current")))
    before = store.stat()
    ts._shadow_trim_rows(store, NOW)
    assert os.path.samestat(store.stat(), before)


def test_store_byte_cap_drops_oldest_lines_first(tmp_path, monkeypatch):
    store = tmp_path / ts.SHADOW_STORE
    old = ts._shadow_encode(_result("older", t=_time(-120)))
    newer = (json.dumps(_result("newer")) + "\n").encode()
    corrupt = b"malformed\n"
    store.write_bytes(old + newer + corrupt)
    monkeypatch.setattr(ts, "SHADOW_STORE_BYTES", len(newer + corrupt))
    ts._shadow_trim_rows(store, NOW)
    assert store.read_bytes() == newer + corrupt


@pytest.mark.parametrize("with_marker", [False, True])
def test_byte_cap_retires_evicted_jobs_without_recomputation(repo, monkeypatch, with_marker):
    folder = repo / ".git/process-train"
    jobs = [_job(repo, f"job{i}") for i in range(3)]
    calls = []
    evicted_marker = folder / ts.SHADOW_STATE / "job0"

    def observe(root, job, row):
        calls.append(job["id"])
        if with_marker and job["id"] == "job2":
            evicted_marker.write_text("started")
        return {**row, "selection": "skipped"}

    size = sum(len(ts._shadow_encode({
        "v": 1, "kind": "result", "id": job["id"], "t": job["t"],
        "departure_id": job["departure_id"], "round": job["round"], "run": job["run"],
        "red_path": None, "selection": "skipped",
    })) for job in jobs[1:])
    monkeypatch.setattr(ts, "SHADOW_STORE_BYTES", size)
    monkeypatch.setattr(ts, "_shadow_observe", observe)
    ts._shadow_work(repo, folder)
    assert [r["id"] for r in _store_rows(repo)] == ["job1", "job2"]
    ts._shadow_work(repo, folder)
    assert [r["id"] for r in _store_rows(repo)] == ["job1", "job2"]
    assert calls == ["job0", "job1", "job2"]
    assert not (folder / ts.SHADOW_JOBS / "job0.json").exists()
    assert not evicted_marker.exists()


def test_a_dangling_job_symlink_does_not_stop_the_worker(repo):
    _job(repo)
    link = repo / ".git/process-train/shadow-jobs/dangling.json"
    link.symlink_to(link.with_suffix(".missing"))
    assert _compute(repo) == 0
    assert link.is_symlink()
    assert any(row["id"] == "job" and row["kind"] == "result" for row in _store_rows(repo))


def test_stranded_publish_files_expire_after_one_hour(repo):
    _job(repo)
    folder = repo / ".git/process-train"
    jobs = folder / ts.SHADOW_JOBS
    slots = folder / ts.SHADOW_STATE / "slots"
    slots.mkdir(parents=True)
    expired = jobs / ".expired.json.tmp"
    expired.touch()
    os.link(expired, slots / "0")
    (slots / "1").touch()
    unexpired = jobs / ".unexpired.json.tmp"
    unexpired.touch()
    os.link(jobs / "job.json", slots / "2")
    for path in (expired, slots / "1", slots / "2"):
        old = NOW.timestamp() - 3601
        os.utime(path, (old, old))
    recent = NOW.timestamp() - 3599
    os.utime(unexpired, (recent, recent))

    ts._shadow_trim(folder, NOW)
    assert not expired.exists()
    assert {path.name for path in slots.iterdir()} == {"2"}
    assert unexpired.exists()


def _narrowed_job(repo, tmp_path):
    wt = _branch(repo, tmp_path, "feature", "app/pay/x.py")
    raw = _cfg()
    _job(repo, suite_ran=True, commit=_git(wt, "rev-parse", "HEAD"), base=_git(repo, "rev-parse", "HEAD"),
         cfg=testing_config.parse(raw), settings=testing_config.shadow_settings(raw), suite_s=10)
    return wt


def test_mention_widen_runs_in_the_worker(repo, tmp_path):
    _narrowed_job(repo, tmp_path)
    assert _compute(repo) == 0
    row, = _store_rows(repo)
    assert row["kind"] == "result" and row["selection"] == "on"
    assert row["stacks"]["app"]["value"] == "targets"


def test_oversized_mention_search_is_a_visible_off_row(repo, tmp_path, monkeypatch):
    _commit_files(repo, {"tests/app/core/test_core.py": "x = " + repr("y" * 300) + "\n"})
    _narrowed_job(repo, tmp_path)
    monkeypatch.setattr(ts, "MENTION_OUTPUT_BYTES", 256, raising=False)
    folder = repo / ".git/process-train"
    assert ts._shadow_work(repo, folder) == 0
    row, = _store_rows(repo)
    assert (row["kind"], row["selection"], row["off_reason"]) == (
        "result", "off", "mention search too large",
    )


def test_the_worker_runs_git_reads_only(repo, tmp_path):
    wt = _narrowed_job(repo, tmp_path)
    files = [repo / ".git/index", Path(_git(wt, "rev-parse", "--absolute-git-dir")) / "index"]
    before = [f.read_bytes() for f in files]
    statuses = [_git(path, "status", "--porcelain") for path in (repo, wt)]
    assert _compute(repo) == 0
    assert [f.read_bytes() for f in files] == before
    assert [_git(path, "status", "--porcelain") for path in (repo, wt)] == statuses


def test_a_selector_stack_is_full_and_never_run(repo, tmp_path):
    sentinel = tmp_path / "ran"
    _set_config(repo, stacks={"app": APP, "web": {**WEB, "select": ["touch", str(sentinel)],
                                                "pins": {"app/pay/x.py": ["web/tests/a"]}}})
    wt = _branch(repo, tmp_path, "feature", "app/pay/x.py")
    raw = json.loads((repo / testing_config.CONFIG).read_text())
    selected, _, notes = ts.shadow_selection(repo, _git(wt, "rev-parse", "HEAD"),
                                             _git(repo, "rev-parse", "HEAD"), testing_config.parse(raw),
                                             testing_config.shadow_settings(raw))
    assert selected == {"app": ["tests/app/pay"], "web": "full"}
    assert notes == {"web": "selector-not-run"} and not sentinel.exists()


RUN = "20261204-1200-1780000000-4242"


def _boot(repo, *, run=RUN, cap=2, prelude="", launch=None, floor="0", pct="100"):
    if launch is None:
        launch = _git(repo, "rev-parse", "HEAD")
    source = getattr(train, "SHADOW_BOOT", "")
    return subprocess.Popen([sys.executable, "-I", "-c",
                             "import os\nos.getloadavg = lambda: (0, 0, 0)\n" + prelude + source,
                             str(repo), str(repo / ".git"), launch, "scripts/process", run, str(cap), pct, floor],
                            start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def _assert_boot_exit(process):
    out, err = process.communicate(timeout=5)
    assert process.returncode == 0, (out, err)


@pytest.mark.parametrize("failure", ["wait", "lstat"])
def test_boot_cleans_its_code_after_cleanup_errors(repo, failure):
    _commit_files(repo, {"scripts/process/test_select.py": "import time; time.sleep(20)"})
    code = repo / ".git/process-train/shadow-code"
    code.mkdir(parents=True)
    if failure == "wait":
        prelude = (
            "import subprocess\n"
            "_wait = subprocess.Popen.wait\n"
            "def wait(self, timeout=None):\n"
            "    if 'shadow-compute' in self.args and timeout is not None:\n"
            "        if timeout == 2:\n"
            "            raise OSError('injected worker wait failure')\n"
            "        raise subprocess.TimeoutExpired(self.args, timeout)\n"
            "    return _wait(self, timeout=timeout)\n"
            "subprocess.Popen.wait = wait\n"
        )
    else:
        _commit_files(repo, {"scripts/process/test_select.py": "pass"})
        (code / f"{RUN}-stale").mkdir()
        prelude = (
            "from pathlib import Path\n"
            "_iterdir, _lstat = Path.iterdir, Path.lstat\n"
            "Path.iterdir = lambda self: iter(sorted(_iterdir(self), key=lambda p: not p.name.endswith('-stale')))\n"
            "def lstat(self):\n"
            "    if self.name.endswith('-stale'):\n"
            "        raise OSError('injected stale entry failure')\n"
            "    return _lstat(self)\n"
            "Path.lstat = lstat\n"
        )
    _assert_boot_exit(_boot(repo, prelude=prelude))
    assert all(p.name == f"{RUN}-stale" for p in code.iterdir())


def test_compute_child_sets_an_inherited_address_space_limit(repo):
    folder = repo / ".git/process-train"
    folder.mkdir()
    source = f"""
import os, resource, subprocess, sys
from pathlib import Path
sys.path.insert(0, {str(Path(ts.__file__).parent)!r})
import test_select as ts
def observe(root, folder):
    print(resource.getrlimit(resource.RLIMIT_AS), flush=True)
    subprocess.run([sys.executable, "-c", "import resource; print(resource.getrlimit(resource.RLIMIT_AS))"],
                   check=True)
    return 0
ts._shadow_work = observe
raise SystemExit(ts._shadow_leased(Path(sys.argv[1]), int(sys.argv[2])))
"""
    with (folder / ts.SHADOW_LEASE).open("w+b") as lease:
        child = subprocess.run(
            [sys.executable, "-I", "-c", source, str(repo), str(lease.fileno())],
            env={**os.environ, "_PROCESS_SHADOW_DEADLINE": str(time.monotonic() + 5)},
            pass_fds=(lease.fileno(),), start_new_session=True, capture_output=True, text=True, timeout=6,
        )
    assert child.returncode == 0, child.stderr
    assert child.stdout.splitlines() == [str((1 << 30, 1 << 30))] * 2


@pytest.mark.parametrize("configured", [False, True])
def test_compute_child_passes_git_pack_limits(repo, tmp_path, monkeypatch, configured):
    _narrowed_job(repo, tmp_path)
    captured = tmp_path / "git-config"
    real_git = subprocess.check_output(["which", "git"], text=True).strip()
    keys = ("shadow.inherited", "core.packedgitwindowsize", "core.packedgitlimit", "core.deltabasecachelimit")
    wrapper = tmp_path / "git"
    wrapper.write_text(
        f"#!{sys.executable}\n"
        "import os, subprocess, sys\n"
        "if 'grep' in sys.argv:\n"
        f"    with open({str(captured)!r}, 'a') as log:\n"
        f"        for key in {keys!r}:\n"
        f"            value = subprocess.run([{real_git!r}, 'config', '--get', key], "
        "capture_output=True, text=True).stdout.strip()\n"
        "            log.write(f'{key} {value}\\n')\n"
        f"os.execv({real_git!r}, [{real_git!r}, *sys.argv[1:]])\n"
    )
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "shadow.inherited")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "kept")
    if configured:
        monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'core.packedgitlimit'='1g'")
    else:
        monkeypatch.delenv("GIT_CONFIG_PARAMETERS", raising=False)
    assert _compute(repo) == 0
    assert set(captured.read_text().splitlines()) == {
        "shadow.inherited kept", "core.packedgitwindowsize 32m",
        "core.packedgitlimit 256m", "core.deltabasecachelimit 64m",
    }


def _wait_reaped(pid: str, deadline_s: float = 2.0) -> None:
    stat_path = Path(f"/proc/{pid}/stat")
    deadline = time.monotonic() + deadline_s
    while time.monotonic() < deadline:
        if not stat_path.exists():
            return
        try:
            stat = stat_path.read_text()
        except (FileNotFoundError, ProcessLookupError):
            return
        # The command name in parentheses can contain spaces.
        if stat.rsplit(")", 1)[-1].split()[0] == "Z":
            return
        time.sleep(0.03)
    pytest.fail("the capped worker left a live process")


@pytest.mark.parametrize(("stage", "vanished"), [
    ("archive", False), ("child-start", False), ("grandchild", False), ("archive", True),
], ids=["archive", "child-start", "grandchild", "archive-vanished"])
def test_the_wall_cap_kills_the_worker_group(repo, tmp_path, monkeypatch, stage, vanished):
    marker = tmp_path / "pid"
    if stage == "archive":
        _commit_files(repo, {"scripts/process/keep": "keep"})
        prelude = (
            "import subprocess, sys\n"
            "_popen = subprocess.Popen\n"
            "def spawn(argv, *a, **kw):\n"
            "    if 'archive' in argv:\n"
            f"        argv = [sys.executable, '-c', {f'from pathlib import Path; import os,time; Path({str(marker)!r}).write_text(str(os.getpid())); time.sleep(20)'!r}]\n"
            "    return _popen(argv, *a, **kw)\n"
            "subprocess.Popen = spawn\n"
        )
    else:
        child = f"import time,os,pathlib;pathlib.Path({str(marker)!r}).write_text(str(os.getpid()));time.sleep(20)"
        script = child if stage == "child-start" else f"import subprocess,sys\nsubprocess.run([sys.executable, '-c', {child!r}])"
        _commit_files(repo, {"scripts/process/test_select.py": script})
        prelude = ""
        if stage == "child-start":
            prelude = (
                "import subprocess, time\n"
                "_popen = subprocess.Popen\n"
                "def delayed_popen(argv, *a, **kw):\n"
                "    child = _popen(argv, *a, **kw)\n"
                "    if 'shadow-compute' in argv: time.sleep(3.2)\n"
                "    return child\n"
                "subprocess.Popen = delayed_popen\n"
            )
    before = time.monotonic()
    p = _boot(repo, prelude=prelude)
    _assert_boot_exit(p)
    assert time.monotonic() - before < 3
    assert marker.exists()
    _wait_reaped(marker.read_text())
    if vanished:
        live_pid = str(os.getpid())
        stat_path = Path(f"/proc/{live_pid}/stat")
        exists, read_text = Path.exists, Path.read_text

        def exists_until_read(path, *args, **kwargs):
            return path == stat_path or exists(path, *args, **kwargs)

        def vanished_on_read(path, *args, **kwargs):
            if path == stat_path:
                raise FileNotFoundError(path)
            return read_text(path, *args, **kwargs)

        monkeypatch.setattr(Path, "exists", exists_until_read)
        monkeypatch.setattr(Path, "read_text", vanished_on_read)
        _wait_reaped(live_pid)


def test_wait_reaped_fails_on_a_live_process():
    with pytest.raises(pytest.fail.Exception, match="the capped worker left a live process"):
        _wait_reaped(str(os.getpid()), deadline_s=0.2)


def test_a_busy_lease_leaves_jobs_pending(repo, tmp_path):
    marker = tmp_path / "ran"
    _commit_files(repo, {"scripts/process/test_select.py": f"open({str(marker)!r}, 'w').close()"})
    _job(repo)
    with (repo / ".git/process-train/shadow-worker.lock").open("a") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        _assert_boot_exit(_boot(repo))
        direct = subprocess.run([sys.executable, ts.__file__, "shadow-compute", "--root", str(repo)],
                                capture_output=True, timeout=5)
        assert direct.returncode == 0, direct.stderr
    assert not marker.exists() and not _store_rows(repo)


@pytest.mark.parametrize("symlink", [False, True])
def test_cleanup_never_leaves_the_code_root(repo, tmp_path, symlink):
    sentinel = tmp_path / "sentinel"
    sentinel.mkdir()
    (sentinel / "sentinel").touch()
    folder = repo / ".git/process-train"
    folder.mkdir()
    if symlink:
        (folder / "shadow-code").symlink_to(sentinel, target_is_directory=True)
    _assert_boot_exit(_boot(repo, run=RUN if symlink else "../sentinel"))
    assert (sentinel / "sentinel").exists()
    assert not (folder / "shadow-worker.lock").exists()


def test_a_non_regular_archive_member_aborts(repo, tmp_path):
    marker = tmp_path / "ran"
    _commit_files(repo, {"scripts/process/test_select.py": f"open({str(marker)!r}, 'w').close()"})
    (repo / "scripts/process/link").symlink_to(tmp_path)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "link")
    _assert_boot_exit(_boot(repo))
    code = repo / ".git/process-train/shadow-code"
    assert code.is_dir() and not list(code.iterdir()) and not marker.exists()


@pytest.mark.parametrize(("initial", "during", "started", "finished", "state_type"), [
    (0.49, 0.79, True, True, "absent"),
    (0.5, 0, False, False, "absent"),
    (0.49, 0.8, True, False, "regular"),
    (0.49, 0.8, True, False, "symlink"),
])
def test_the_load_gate_edges(repo, tmp_path, initial, during, started, finished, state_type):
    begin, end = tmp_path / "begin", tmp_path / "end"
    job = _job(repo)
    folder = repo / ".git/process-train"
    state = folder / ts.SHADOW_STATE / job["id"]
    state.parent.mkdir()
    external = tmp_path / "external"
    external.write_text("started")
    state_setup = {
        "absent": "",
        "regular": f"Path({str(state)!r}).write_text('started')\n",
        "symlink": f"Path({str(state)!r}).symlink_to({str(external)!r})\n",
    }
    _commit_files(repo, {"scripts/process/test_select.py":
                          "import os, time\nfrom pathlib import Path\n"
                          f"Path(os.environ['_PROCESS_SHADOW_ACTIVE']).write_text({job['id']!r})\n"
                          + state_setup[state_type] +
                          f"open({str(begin)!r}, 'w').close()\ntime.sleep(2.4)\n"
                          f"open({str(end)!r}, 'w').close()\n"})
    prelude = ("os.sched_getaffinity = lambda _: {0}\n"
               f"_load = iter([{initial}, {initial}, {during}])\n"
               f"os.getloadavg = lambda: (next(_load, {during}), 0, 0)\n")
    if state_type == "regular":
        prelude += (
            "import subprocess\n"
            "_wait = subprocess.Popen.wait\n"
            "def wait(self, timeout=None):\n"
            "    if 'shadow-compute' in self.args and timeout != 2 and not hasattr(self, '_test_timed_out'):\n"
            "        self._test_timed_out = True\n"
            "        raise subprocess.TimeoutExpired(self.args, timeout)\n"
            "    return _wait(self, timeout=timeout)\n"
            "subprocess.Popen.wait = wait\n"
        )
    _assert_boot_exit(_boot(repo, cap=4, prelude=prelude))
    assert begin.exists() is started and end.exists() is finished
    assert state.is_symlink() is (state_type == "symlink")
    assert ts._shadow_state(folder, job["id"]) == ""
    assert _summary(jobs=[job], rows=_store_rows(repo))["pending"] == 1


def test_disk_floor_refusal_leaves_jobs_pending(repo, tmp_path):
    marker = tmp_path / "ran"
    _commit_files(repo, {"scripts/process/test_select.py": f"open({str(marker)!r}, 'w').close()"})
    job = _job(repo)
    prelude = (
        "import shutil\n"
        "shutil.disk_usage = lambda _: (10 << 30, 9 << 30, 1 << 30)\n"
    )
    _assert_boot_exit(_boot(repo, prelude=prelude, floor="1"))
    folder = repo / ".git/process-train"
    assert not marker.exists() and not list((folder / "shadow-code").iterdir())
    assert ts._shadow_state(folder, job["id"]) == ""
    assert _summary(jobs=[job], rows=_store_rows(repo))["pending"] == 1


def test_compute_keeps_its_own_cap_and_lease(repo, tmp_path):
    marker = tmp_path / "worker"
    scripts = Path(ts.__file__).parent
    for script in scripts.glob("*.py"):
        _write(repo, f"scripts/process/{script.name}", script.read_text())
    target = repo / "scripts/process/test_select.py"
    source = target.read_text()
    target.write_text(source.replace(
        "    if argv[:1] == [\"shadow-compute\"]",
        f"    if argv[:1] == ['shadow-compute']:\n"
        f"        globals()['_shadow_observe'] = lambda *a: (Path({str(marker)!r}).write_text(str(os.getpid())), "
        f"time.sleep(20))[1]\n"
        f"    if argv[:1] == [\"shadow-compute\"]", 1))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "launch code")
    _job(repo)
    boot = _boot(repo, cap=3)
    try:
        until = time.monotonic() + 2
        while not marker.exists() and time.monotonic() < until:
            time.sleep(0.02)
        assert marker.exists()
        boot.kill()
        boot.wait(timeout=1)
        with (repo / ".git/process-train/shadow-worker.lock").open("a") as lease:
            with pytest.raises(BlockingIOError):
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            until = time.monotonic() + 4
            while time.monotonic() < until:
                try:
                    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    time.sleep(0.05)
                else:
                    break
            else:
                pytest.fail("compute did not release its inherited lease at the cap")
    finally:
        if boot.poll() is None:
            boot.kill()
            boot.wait()


def test_an_oversized_archive_is_refused(repo):
    ident = f"{RUN}-r1"
    _job(repo, ident, run=RUN)
    with (repo / "scripts-big").open("wb") as file:
        file.truncate(65 << 20)
    (repo / "scripts/process").mkdir(parents=True)
    (repo / "scripts-big").rename(repo / "scripts/process/big")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "large archive")
    _assert_boot_exit(_boot(repo, cap=8))
    folder = repo / ".git/process-train"
    assert (folder / "shadow-state" / ident).read_text() == "unfinished: archive too large"
    assert not list((folder / "shadow-code").iterdir())


def test_red_coverage_checks_every_marker_and_cache(tmp_path):
    gitdir = tmp_path / "git"
    markers = gitdir / "merge-suite"
    markers.mkdir(parents=True)
    (markers / "stages").write_text("suite other\n")
    (markers / "suite.time").write_text("1 2 1\n")
    (markers / "other.time").write_text("garbage\n")
    fresh, stale = tmp_path / "fresh", tmp_path / "stale"
    fresh.touch()
    stale.touch()
    start = time.time() - 3
    os.utime(stale, (start - 1, start - 1))
    red = {"stages": ["suite"], "sources": [
        {"stage": "suite", "lastfailed": name, "ids": {"tests/app/core/test_core.py::test_it": True}}
        for name in ("fresh", "stale")
    ]}
    measured = train._shadow_red_coverage(tmp_path, gitdir, red, start)
    assert measured["reason"] == "unreadable stage marker"
    assert measured["sources"][1]["reason"] == "stale lastfailed"
    serial, cut = train._shadow_job_red(measured)
    comparison = _comparison({"app": ["tests/app/pay"]}, serial, cut=cut)
    assert comparison["red"]["known"] is False and comparison["missed_n"] == 2


def test_red_coverage_preserves_source_reasons_and_refuses_symlinks(tmp_path):
    cache = tmp_path / "cache"
    cache.touch()
    (tmp_path / "link").symlink_to(cache)
    red = {"stages": ["suite"], "sources": [
        {"stage": "suite", "lastfailed": "missing", "reason": "too_many"},
        {"stage": "suite", "lastfailed": "link", "ids": {"tests/app/core/test_core.py::test_it": True}},
    ]}
    measured = train._shadow_red_coverage(tmp_path, tmp_path / "git", red, time.time() - 3)
    assert [src.get("reason") for src in measured["sources"]] == ["too_many", "unreadable lastfailed"]


def test_plan_without_owner_matches_main(repo):
    raw = _cfg()
    del raw["select_shadow"]
    steps = ts.plan(repo, testing_config.parse(raw), {"app/pay/x.py"}, "branch")
    assert steps[0]["action"] == "run" and steps[0]["targets"] == ["tests/app/pay"]
    assert steps[1]["action"] == "none" and steps[1]["targets"] == []


def test_parametrized_id_keeps_brackets_in_its_file_path():
    path = "tests/app/[route]/test_pay.py"
    result = _comparison({"app": ["tests/app/[route]"]}, _red_sources(path + "::test_it[one]"))
    assert result.get("held") == 1 and not result["missed"]


@pytest.mark.parametrize("runs", [{"first": {}}, {}], ids=["attempted", "stopped-before-first"])
def test_environment_rounds_are_counted_without_requiring_jobs(runs):
    phases = [{"shadow": True, "departure_id": "dep", "ended": _time(-60),
               "rounds": [{"runs": runs, "red_path": path}
                          for path in ("environment", "disk-full", "suite-aborted", "load")]}]
    summary = _summary(rows=[_result("old", t=_time(-31 * 86400))], phases=phases)
    assert summary["unrecorded_rounds"] == 0
    assert summary["environment_rounds"] == 4
    assert not summary["arming"][4]["partial"]


def test_report_reads_phases_before_jobs_and_store(repo, monkeypatch, capsys):
    _job(repo)
    monkeypatch.chdir(repo)
    reads = []
    lines = ts._shadow_lines
    job = ts._shadow_job

    def read_lines(path, **kwargs):
        reads.append(path.name)
        return lines(path, **kwargs)

    def read_job(path):
        reads.append(path.parent.name)
        return job(path)

    monkeypatch.setattr(ts, "_shadow_lines", read_lines)
    monkeypatch.setattr(ts, "_shadow_job", read_job)
    assert ts.shadow_report(["--json"]) == 0
    assert reads == ["phases.jsonl", ts.SHADOW_JOBS, ts.SHADOW_STORE]
    assert json.loads(capsys.readouterr().out)["pending"] == 1


@pytest.mark.parametrize("directory", ["shadow-jobs", "shadow-state", "shadow-state/slots"])
@pytest.mark.parametrize("cleanup", ["retire", "trim", "work"])
def test_worker_cleanup_stays_inside_real_directories(repo, tmp_path, directory, cleanup):
    job = _job(repo, t=_time(-91 * 86400))
    folder = repo / ".git/process-train"
    path = folder / ts.SHADOW_JOBS / "job.json"
    marker = folder / ts.SHADOW_STATE / "job"
    slot = marker.parent / "slots/0"
    slot.parent.mkdir(parents=True)
    marker.write_text("started")
    os.link(path, slot)
    guarded = folder / directory
    outside = tmp_path / "outside"
    guarded.rename(outside)
    guarded.symlink_to(outside, target_is_directory=True)
    sentinel = outside / {"shadow-jobs": "job.json", "shadow-state": "job", "shadow-state/slots": "0"}[directory]
    original = sentinel.read_bytes()
    if cleanup == "retire":
        ts._shadow_append(folder, _result("job"), job_path=path)
    elif cleanup == "trim":
        ts._shadow_trim(folder, NOW)
    else:
        ts._shadow_append(folder, _result("job", departure_id=job["departure_id"], round=job["round"]))
        ts._shadow_work(repo, folder)
    assert sentinel.read_bytes() == original


def test_append_rejects_a_fifo_created_after_store_lookup(tmp_path, monkeypatch):
    store = tmp_path / ts.SHADOW_STORE
    original = ts._shadow_reader
    file_open = os.open

    def reader(path):
        if path == store:
            os.mkfifo(store)
            raise FileNotFoundError(path)
        return original(path)

    def nonblocking_open(path, flags, *args):
        if path == store:
            assert flags & os.O_NONBLOCK
        return file_open(path, flags, *args)

    monkeypatch.setattr(ts, "_shadow_reader", reader)
    monkeypatch.setattr(os, "open", nonblocking_open)
    with pytest.raises(OSError, match="not a regular shadow"):
        ts._shadow_append(tmp_path, _result("job"))


def test_disk_percentage_excludes_reserved_blocks(repo, tmp_path):
    marker = tmp_path / "ran"
    _commit_files(repo, {"scripts/process/test_select.py": f"open({str(marker)!r}, 'w').close()"})
    _job(repo)
    prelude = (
        "import shutil\n"
        "shutil.disk_usage = lambda _: (100 << 30, 86 << 30, 9 << 30)\n"
    )
    _assert_boot_exit(_boot(repo, prelude=prelude, pct="90"))
    assert not marker.exists()
