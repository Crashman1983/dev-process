"""v2.119 T (#501): a timeout under host load is the environment, not the candidate.

The train samples the host's load while a suite runs and reads the runner's own failure
sections. A red run whose failures are timeouts on a loaded host waits for the load and
runs once more, quietly; nobody is blamed under load. Every green still needs a real
green run. The fakes are `test_train._aborting`'s: the real `_sh` on real trees, the
load a run samples (`run_load`, 4 CPUs) apart from the load a wait reads (`wait_load`)."""
import json
import sys
from pathlib import Path

import pytest

from test_train import (_UNIT_STAGE, _aborting, _branch, _git, _load_train, _phases, _repo, _shape, _with_origin)

FIX = Path(__file__).resolve().parent / "fixtures" / "timeouts"
TIMEOUT = f"cat {FIX / 'vitest-retry-timeout.txt'}; exit 1"   # all timeouts, parsed: red set known
MIX = f"cat {FIX / 'vitest-first-mix.txt'}; exit 1"           # timeouts and assertions
THREAD = f"cat {FIX / 'pytest-thread.txt'}; exit 1"            # the thread banner: red set unknown
ASSERT = "echo 'AssertionError: 1 != 2'; exit 1"               # no timeout at all
HIGH, MID, SLOW, LOW, STORM = 8.0, 6.4, 4.8, 2.0, 12.0          # on 4 CPUs: 2.0, 1.6, 1.2, 0.5, 3.0 per CPU


def QUIET(clock):  # noqa: N802 — a wait finds the host quiet at once
    return 1.0


def NEVER(clock):  # noqa: N802 — the load never falls
    return 64.0


def _ledger(r) -> list[dict]:
    f = r.out / ".git/process-flakes.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def _env(r) -> list[dict]:
    return [e for e in _ledger(r) if e.get("event") == "environment" and e.get("cause") == "load"]


def _load_certs(r) -> list[dict]:
    return [c for c in r.certs if c.get("reason") == "load"]


def _cmds(r) -> list[str]:
    return [cmd for _sub, cmd in r.calls]


def _seed_stops(repo: Path, sha: str, n: int = 2):
    """An `on_build` hook: the ledger of `repo` holds `n` load-stops of `sha` before the first build."""
    done = []

    def seed(_subset):
        if not done:
            done.append(1)
            flakes = sys.modules["flakes"]
            assert flakes.record(repo, [{"event": "environment", "cause": "load", "run": "train",
                                               "outcome": "stopped", "shas": [sha], "t": i} for i in range(n)])
    return seed


# --- T3: the watch, the wait --------------------------------------------------------------

def test_load_watch_samples_first_and_last_synchronously(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    train = _load_train(out)
    seq = iter(range(1, 100))
    order: list[str] = []
    monkeypatch.setattr(train, "_load_sample", lambda: float(next(seq)))
    watch = train._LoadWatch()
    watch.start()
    watch.stop()
    watch.stop()  # idempotent: one last sample
    assert [v for _t, v in watch.read()] == [1.0, 2.0]
    obs: dict = {}
    real_stop = train._LoadWatch.stop

    def stop(self):
        order.append("stop")
        real_stop(self)
    monkeypatch.setattr(train._LoadWatch, "stop", stop)
    real_result = train.flakes.TimeoutScan.result

    def result(self):
        order.append("scan")
        return real_result(self)
    monkeypatch.setattr(train.flakes.TimeoutScan, "result", result)
    state = train._sh(out, TIMEOUT, lambda _l: None, observe=obs)
    assert state == "red" and len(obs["samples"]) == 2 and obs["scan"].timeouts == 1, obs
    assert order[0] == "stop", order  # the watch stops before the observation is read (F8b)
    assert obs["killed"] is False and obs["start"] <= obs["end"]


def test_a_killed_run_is_observed_as_killed(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    train = _load_train(out)
    obs: dict = {}
    assert train._sh(out, "sleep 5", lambda _l: None, 0.3, observe=obs) == "red"
    assert obs["killed"] is True and obs["samples"], obs


def test_wait_for_load_reports_progress_every_minute(render, tmp_path, monkeypatch):
    train = _load_train(render(tmp_path / "repo", {"project_name": "d", "modules": {}}))
    now = [0.0]
    monkeypatch.setattr(train.os, "getloadavg", lambda: (9.0 if now[0] < 150 else 1.0, 0.0, 0.0), raising=False)
    monkeypatch.setattr(train.os, "sched_getaffinity", lambda pid: {0, 1, 2, 3}, raising=False)
    said: list[tuple] = []
    waited, ended = train.wait_for_load(lambda _l: None, budget=1800, clock=lambda: now[0],
                                        sleep=lambda s: now.__setitem__(0, now[0] + s),
                                        progress=lambda w, load, cpus: said.append((w, load, cpus)))
    assert ended == "load" and waited == 150
    assert said == [(60.0, 9.0, 4), (120.0, 9.0, 4)], said


def test_a_load_wait_is_visible_on_stderr_and_in_the_log(render, tmp_path, monkeypatch):
    fell = []

    def wait(clock):
        if clock >= 130:
            fell.append(1)
        return 1.0 if fell else 64.0
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: TIMEOUT if nth == 1 else "green",
                  run_load=lambda sub, nth: MID if nth == 1 else LOW, wait_load=wait)
    assert "waiting for the load to fall below the CPUs" in r.err and "1800 s of the train's load budget left" in r.err
    assert "still waiting for the load: 64.0 on 4 CPUs after 60 s" in r.err, r.err
    assert "still waiting for the load: 64.0 on 4 CPUs after 120 s" in r.log, r.log
    assert r.phases["load_wait"] == 130.0


def test_a_red_run_logs_its_load_verdict(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: TIMEOUT if nth == 1 else "green",
                  run_load=lambda sub, nth: MID if nth == 1 else LOW, wait_load=QUIET)
    assert "first: environment: load (peak 1.6/CPU, mean 1.6/CPU; 1 of 1 failures are timeouts)" in r.log, r.log
    r = _aborting(render, tmp_path / "2", monkeypatch, n=1, sh=lambda sub, cmd, nth: ASSERT if nth == 1 else "green",
                  run_load=lambda sub, nth: MID, wait_load=QUIET)
    assert "first: load: not the environment — no timeout in the failures" in r.log, r.log


def test_stage_record_carries_load_and_clears_environment_on_green(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    train = _load_train(out)
    folder = out / ".git/merge-suite"
    folder.mkdir()
    (folder / "stages").write_text("unit\n")
    (folder / "unit.time").write_text("100 160 0\n")
    stages = {"unit": {"seconds": 50, "runs": 1, "state": "red", "environment": "load",
                       "load": {"peak": 1.6, "mean": 1.2, "cpus": 4, "samples": 6}}}
    train._collect_stage_times(out, stages, set(), lambda _l: None)
    assert stages["unit"]["state"] == "green" and "environment" not in stages["unit"], stages
    assert stages["unit"]["load"]["peak"] == 1.6  # the load stays on the record


# --- T4: the rule in the red path ------------------------------------------------------------

def test_the_trigger_trace_mix_then_load_red_retry_then_quiet_full_rerun_merges(render, tmp_path, monkeypatch):
    """The trigger of #501 traced: the first run is a mix (today's retry, no wait), the retry is load-red at
    1.6/CPU, the third run is `retry_load` — the whole suite, never `--retry` again — green."""
    r = _aborting(render, tmp_path, monkeypatch, n=1, retry="make retry",
                  sh=lambda sub, cmd, nth: {1: MIX, 2: TIMEOUT}.get(nth, "green") if sub else "green",
                  run_load=lambda sub, nth: MID if nth <= 2 else LOW, wait_load=QUIET)
    assert r.raised is None and r.written == [], (r.raised, r.err)
    assert _cmds(r) == ["s", "make retry", "s"], r.calls
    assert r.measure["rounds"][0]["red_path"] == "load", r.measure
    assert "retry_load" in r.measure["rounds"][0]["runs"], r.measure
    (cert,) = _load_certs(r)
    assert cert["retried"] == ["suite"] and cert["load"]["peak"] == 1.6, cert
    assert [e["outcome"] for e in _env(r)] == ["merged"]


def test_all_timeouts_under_load_wait_then_retry_green_merges_with_retried_load(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=1,
                  sh=lambda sub, cmd, nth: TIMEOUT if nth == 1 else "green",
                  run_load=lambda sub, nth: MID if nth == 1 else LOW, wait_load=QUIET)
    assert r.raised is None and r.written == [], (r.raised, r.err)
    assert r.measure["rounds"][0]["red_path"] == "load"
    assert "environment: load — red under load, green at quiet load; merging" in r.err
    (cert,) = _load_certs(r)
    assert cert["retried"] == ["suite"] and cert["first_log"], cert
    (line,) = _env(r)
    assert line["outcome"] == "merged" and line["shas"] == ["b1"] and line["board"] and "id" not in line, line
    assert [x["outcome"] for x in r.measure["rounds"][0]["load"]] == ["waited"]


def test_a_load_green_never_prints_flaky(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: TIMEOUT if nth == 1 else "green",
                  run_load=lambda sub, nth: MID if nth == 1 else LOW, wait_load=QUIET)
    assert "FLAKY" not in r.err and "flaky" not in r.log, (r.err, r.log)


def test_the_same_timeouts_at_low_load_take_todays_path(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: TIMEOUT if nth == 1 else "green",
                  run_load=lambda sub, nth: LOW, wait_load=NEVER)
    assert "FLAKY" in r.err and _shape(r.measure)[0][0] == "flaky", (r.err, r.measure)
    assert not r.phases.get("load_wait") and _load_certs(r) == []


def test_a_mix_of_timeout_and_assertion_takes_todays_path(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: MIX if nth == 1 else "green",
                  run_load=lambda sub, nth: HIGH, wait_load=NEVER)
    assert "FLAKY" in r.err and "are not timeouts" in r.log, r.log
    assert not r.phases.get("load_wait")


def test_an_always_slow_test_on_an_idle_host_is_dropped(render, tmp_path, monkeypatch):
    """The suite's own load (1.2/CPU) on every run: the quiet re-run under LOAD_AGAIN is a
    measurement — red there takes the normal path and the slow test is blamed."""
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: TIMEOUT if sub else "green",
                  run_load=lambda sub, nth: SLOW, wait_load=QUIET)
    assert r.raised is None and r.written == [("blocked", "b1")], (r.raised, r.written, r.log)
    assert [e["outcome"] for e in _env(r)] == ["measured-red"]


def test_red_set_unknown_with_retry_configured_runs_retry_load_never_retry(render, tmp_path, monkeypatch):
    """Round 2, A1: the thread banner killed the session — a `--retry` would forget the test."""
    r = _aborting(render, tmp_path, monkeypatch, n=1, retry="make retry",
                  sh=lambda sub, cmd, nth: THREAD if nth == 1 else "green",
                  run_load=lambda sub, nth: HIGH if nth == 1 else LOW, wait_load=QUIET)
    assert _cmds(r) == ["s", "s"], r.calls
    assert "red set unknown under load" in r.log and "retry_load" in r.measure["rounds"][0]["runs"], r.log
    (cert,) = _load_certs(r)
    assert cert["retried"] == ["suite"]


def test_red_set_unknown_reruns_the_whole_suite_and_certifies_non_plain(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: THREAD if nth == 1 else "green",
                  run_load=lambda sub, nth: HIGH if nth == 1 else LOW, wait_load=QUIET)
    assert r.raised is None and r.written == []
    assert [c.get("reason") for c in r.certs] == ["load"], r.certs


def test_the_third_run_never_reruns_retry_after_its_list_shrank(render, tmp_path, monkeypatch):
    """Refute 1: a `--retry` red under load is followed by the whole suite, not `--retry`."""
    r = _aborting(render, tmp_path, monkeypatch, n=1, retry="make retry",
                  sh=lambda sub, cmd, nth: {1: ASSERT, 2: TIMEOUT}.get(nth, "green"),
                  run_load=lambda sub, nth: MID if nth == 2 else LOW, wait_load=QUIET)
    assert _cmds(r) == ["s", "make retry", "s"], r.calls


def test_the_quiet_rerun_keeps_the_configured_workers(render, tmp_path, monkeypatch):
    seen = tmp_path / "workers"
    rec = f"echo \"$PROCESS_TEST_WORKERS\" >> {seen}; "
    r = _aborting(render, tmp_path, monkeypatch, n=1, test_workers=4,
                  sh=lambda sub, cmd, nth: rec + (TIMEOUT if nth == 1 else "true"),
                  run_load=lambda sub, nth: HIGH if nth == 1 else LOW, wait_load=QUIET)
    assert r.raised is None, r.log
    assert seen.read_text().split() == ["4", "4"]


def test_load_that_never_falls_stops_the_train_and_blames_nobody(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=1, via_run=True, sh=lambda sub, cmd, nth: TIMEOUT,
                  run_load=lambda sub, nth: HIGH, wait_load=NEVER)
    assert r.written == [] and r.rc == 1, (r.written, r.rc, r.err)
    assert r.measure["rounds"][-1]["red_path"] == "load-stop" and r.phases["result"] == "environment"
    assert "the host stayed loaded for 1800 s; nobody is blamed, nothing merged" in r.err, r.err
    assert [e["outcome"] for e in _env(r)] == ["stopped"]
    assert r.phases["load_wait"] == 1800.0


def test_a_quiet_rerun_at_load_again_stops(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: TIMEOUT if sub else "green",
                  run_load=lambda sub, nth: HIGH, wait_load=QUIET)
    assert isinstance(r.raised, r.train.LoadRed) and r.written == [], (r.raised, r.log)
    assert "red again on its quiet re-run" in str(r.raised)


def test_the_backstop_runs_on_budget_and_counts_as_measured(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=1, on_build=_seed_stops(tmp_path / "repo", "b1"),
                  sh=lambda sub, cmd, nth: TIMEOUT if sub else "green",
                  run_load=lambda sub, nth: STORM, wait_load=NEVER)
    assert r.raised is None and r.written == [("blocked", "b1")], (r.raised, r.written, r.log)
    assert "load backstop: b1 stopped 2 trains in a row" in r.err, r.err
    assert "the backstop is active: the quiet re-run starts anyway" in r.log


def test_the_backstop_counts_per_sha_across_changing_boards(render, tmp_path, monkeypatch):
    """Refute 4b: the stops of b1 counted on another board still count for b1."""
    r = _aborting(render, tmp_path, monkeypatch, n=2, on_build=_seed_stops(tmp_path / "repo", "b1"),
                  sh=lambda sub, cmd, nth: TIMEOUT if sub else "green",
                  run_load=lambda sub, nth: STORM, wait_load=NEVER)
    assert r.raised is None and r.written, (r.raised, r.log)
    assert "load backstop: b1 stopped" in r.err


def test_an_unwritable_ledger_says_the_backstop_cannot_count(render, tmp_path, monkeypatch):
    def broken(_subset):
        monkeypatch.setattr(sys.modules["flakes"], "record", lambda root, entries: False)
    r = _aborting(render, tmp_path, monkeypatch, n=1, on_build=broken, sh=lambda sub, cmd, nth: TIMEOUT,
                  run_load=lambda sub, nth: HIGH, wait_load=NEVER)
    assert isinstance(r.raised, r.train.LoadRed) and r.written == []
    assert "the flake ledger cannot be written — the load backstop cannot count" in r.err, r.err


def test_a_probe_red_under_load_blames_nobody(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=3,
                  sh=lambda sub, cmd, nth: ASSERT if len(sub) == 3 else (TIMEOUT if sub else "green"),
                  run_load=lambda sub, nth: HIGH, wait_load=QUIET)
    assert isinstance(r.raised, r.train.LoadRed) and r.written == [], (r.raised, r.written, r.log)
    assert "the probe run was red under load" in str(r.raised)


def test_a_load_probe_green_later_merges_with_a_load_certificate(render, tmp_path, monkeypatch):
    """Refute 2, B4: the probe's quiet repeat is green — its certificate carries the load."""
    seen: list[int] = []

    def sh(sub, cmd, nth):
        if len(sub) == 2:
            return ASSERT
        if sub:
            seen.append(nth)
            return TIMEOUT if len(seen) == 1 else "green"
        return "green"
    r = _aborting(render, tmp_path, monkeypatch, n=2, sh=sh,
                  run_load=lambda sub, nth: MID if seen and nth == seen[0] else LOW, wait_load=QUIET)
    assert r.raised is None and "red with b2 aboard — dropped" in r.log, (r.raised, r.log)
    assert "red with b1 aboard" not in r.log
    assert [c["retried"] for c in _load_certs(r)][:1] == [["suite"]], r.certs


def test_a_base_red_under_load_is_not_fix_main_first(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: ASSERT if sub else TIMEOUT,
                  run_load=lambda sub, nth: HIGH, wait_load=QUIET)
    assert isinstance(r.raised, r.train.LoadRed) and r.written == [], (r.raised, r.log)
    assert "fix main first" not in r.err
    assert [sub for sub, _c in r.calls].count(()) == 2  # the base, and its one quiet repeat


def test_the_fresh_base_of_abort_rule_red_under_load_stops(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: "abort" if sub else TIMEOUT,
                  run_load=lambda sub, nth: HIGH, wait_load=QUIET)
    assert isinstance(r.raised, r.train.LoadRed) and r.written == [], (r.raised, r.log)
    assert "fresh base of the abort rule is red under load" in str(r.raised)


def test_the_backstop_breaks_a_fresh_base_load_stop_loop(render, tmp_path, monkeypatch):
    """Round 2, F6: with the backstop active a load-red fresh base is main's red."""
    r = _aborting(render, tmp_path, monkeypatch, n=1, on_build=_seed_stops(tmp_path / "repo", "b1"),
                  sh=lambda sub, cmd, nth: "abort" if sub else TIMEOUT,
                  run_load=lambda sub, nth: HIGH, wait_load=QUIET)
    assert r.raised is None and r.rc == 1 and "fix main first" in r.err, (r.raised, r.err)


def test_load_red_after_an_earlier_real_drop_reports_only_that_drop(render, tmp_path, monkeypatch):
    def sh(sub, cmd, nth):
        # round 1: b2 is the offender (the probe [b1] green, [b1, b2] red); round 2: [b1, b3]
        # red under a load that never falls
        return {3: ASSERT, 2: ASSERT if sub == ("b1", "b2") else TIMEOUT, 1: "green"}.get(len(sub), "green")
    r = _aborting(render, tmp_path, monkeypatch, n=3, via_run=True, sh=sh,
                  run_load=lambda sub, nth: HIGH, wait_load=NEVER)
    assert r.written == [("blocked", "b2")], (r.written, r.err)
    assert r.measure["rounds"][-1]["red_path"] == "load-stop"


def test_an_unread_load_reruns_at_once_and_says_why(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: TIMEOUT if nth == 1 else "green",
                  run_load=lambda sub, nth: HIGH if nth == 1 else LOW, wait_load=lambda c: None)
    assert r.raised is None and r.written == []
    assert "the load cannot be read — the quiet re-run starts at once" in r.log, r.log


def test_an_aborted_run_is_never_load_red(render, tmp_path, monkeypatch):
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: "abort" if nth == 1 else "green",
                  run_load=lambda sub, nth: HIGH, wait_load=QUIET)
    assert r.raised is None and "environment: load" not in r.log, r.log


def test_the_load_waits_share_one_budget(render, tmp_path, monkeypatch):
    fell: list[int] = []

    def wait(clock):
        if clock >= 1700 and not fell:
            fell.append(1)
            return 1.0
        return 64.0
    r = _aborting(render, tmp_path, monkeypatch, n=2,
                  sh=lambda sub, cmd, nth: TIMEOUT if sub else "green",
                  run_load=lambda sub, nth: SLOW if nth == 2 else HIGH, wait_load=wait)
    assert isinstance(r.raised, r.train.LoadRed) and r.written == [], (r.raised, r.log)
    assert "the host stayed loaded for 100 s" in str(r.raised)
    assert r.phases["load_wait"] == 1800.0


def test_a_quiet_rerun_that_aborts_and_passes_on_repeat_writes_a_load_certificate(render, tmp_path, monkeypatch):
    """Round 2, A3/F2: the load context goes through abort_rule → _repeat → attempt."""
    r = _aborting(render, tmp_path, monkeypatch, n=1,
                  sh=lambda sub, cmd, nth: {1: TIMEOUT, 2: "abort"}.get(nth, "green"),
                  run_load=lambda sub, nth: HIGH if nth == 1 else LOW, wait_load=QUIET)
    assert r.raised is None and r.written == [], r.log
    (cert,) = _load_certs(r)
    assert cert["retried"] == ["suite"]


def test_a_load_green_after_a_gates_retry_logs_load_not_gate_flaky(render, tmp_path, monkeypatch):
    """F8a: gates red, the gates retry green, its first suite red under load, the quiet repeat green."""
    r = _aborting(render, tmp_path, monkeypatch, n=1, gates=[False, True],
                  sh=lambda sub, cmd, nth: TIMEOUT if nth == 1 else "green",
                  run_load=lambda sub, nth: HIGH if nth == 1 else LOW, wait_load=QUIET)
    assert r.measure["rounds"][0]["red_path"] == "load", (r.measure, r.err)
    assert "gate flake" not in r.err and "green at quiet load" in r.err


def _stage_cmd(body: str, *, unit: int | None, web: int | None) -> str:
    d = '"$(git rev-parse --absolute-git-dir)/merge-suite"'
    marks = "".join(f'echo "$(date +%s) $(date +%s) {rc}" > {d}/{name}.time; '
                    for name, rc in (("unit", unit), ("web", web)) if rc is not None)
    return f"mkdir -p {d}; printf 'unit\\nweb\\n' > {d}/stages; {marks}{body}"


def test_retry_certificate_names_the_red_stages_before_retry_rewrote_them(render, tmp_path, monkeypatch):
    """B4.3 and round 2 F4: the web stage was red (or never wrote its marker) on the load-red run."""
    first = _stage_cmd(TIMEOUT, unit=0, web=None)
    again = _stage_cmd("true", unit=0, web=0)
    r = _aborting(render, tmp_path, monkeypatch, n=1, retry="make retry",
                  sh=lambda sub, cmd, nth: first if nth == 1 else again,
                  run_load=lambda sub, nth: HIGH if nth == 1 else LOW, wait_load=QUIET)
    assert _cmds(r) == ["s", "make retry"], r.calls
    (cert,) = _load_certs(r)
    assert cert["retried"] == ["stage:web"], cert


def test_a_retry_with_a_missing_stage_marker_records_suite(render, tmp_path, monkeypatch):
    """F4: no stage can be named — `["suite"]`, never an empty `retried`."""
    first = _stage_cmd(TIMEOUT, unit=0, web=0)
    again = _stage_cmd("true", unit=0, web=0)
    r = _aborting(render, tmp_path, monkeypatch, n=1, retry="make retry",
                  sh=lambda sub, cmd, nth: first.replace("printf 'unit\\nweb\\n'", "printf ''") if nth == 1 else again,
                  run_load=lambda sub, nth: HIGH if nth == 1 else LOW, wait_load=QUIET)
    certs = _load_certs(r)
    assert certs and all(c["retried"] for c in certs), r.certs


# --- the narrowed re-run under load (#490 with T) --------------------------------------------

_UNIT_TIMEOUT_TESTS = """
import os
from pathlib import Path
def test_a(): pass
def test_b():
    p = Path(os.environ["HEAL_STATE"]) / "FLAKE"
    if p.exists():
        p.unlink()
        raise Exception("Failed: Timeout (>1.0s) from pytest-timeout.")
def test_c():
    if (Path(os.environ["HEAL_STATE"]) / "RED").exists():
        raise Exception("Failed: Timeout (>1.0s) from pytest-timeout.")
"""


def _unit_load(render, tmp_path, monkeypatch, *, red=False, after="", run_load, wait_load=QUIET, **kw):
    """`test_train._unit_heal` with pytest-timeout's text: `after` runs after the stage in the
    narrowed re-run only (the second run)."""
    script = tmp_path / "stage.py"
    script.write_text(_UNIT_STAGE)
    tests = tmp_path / "ut"
    tests.mkdir()
    (tests / "test_unit.py").write_text(_UNIT_TIMEOUT_TESTS)
    state = tmp_path / "heal-state"
    state.mkdir()
    (state / ("RED" if red else "FLAKE")).write_text("x")
    for k in ("PYTEST_ADDOPTS", "PYTEST_XDIST_WORKER", "PYTHONPATH", "PYTEST_PLUGINS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HEAL_STATE", str(state))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    entry = {"stage": "unit", "rootdir": ".", "lastfailed": None, "stack": None, "lane": None, "narrow": True}
    run = f"{sys.executable} {script} {tests / 'test_unit.py'}"
    return _aborting(render, tmp_path, monkeypatch, n=1, red_ids=[entry], run_load=run_load, wait_load=wait_load,
                     sh=lambda sub, cmd, nth: (f"{run}{after}" if nth == 2 else run) if sub else "true", **kw)


def test_a_load_waited_unit_heal_with_test_workers_heals(render, tmp_path, monkeypatch):
    """B1: no halving — the heal's session key stays the first run's; the heal is a load heal."""
    r = _unit_load(render, tmp_path, monkeypatch, run_load=lambda sub, nth: HIGH if nth == 1 else LOW, test_workers=4)
    assert r.raised is None, (r.raised, r.log)
    assert _shape(r.measure)[0] == ("load", {"first": 1, "retry_unit": 1}), (r.measure, r.log)
    (heal,) = [e for e in _ledger(r) if e.get("event") == "healed"]
    assert heal["load"] is True
    recs = [json.loads(p.read_text()) for p in (r.out / ".git/process-certificates/merge").iterdir()]
    assert [(rec.get("reason"), len(rec.get("retried") or [])) for rec in recs] == [("load", 1)], recs
    assert "flaky — a defect" not in r.err


def test_a_unit_heal_red_at_load_again_stops_whatever_again_says(render, tmp_path, monkeypatch):
    r = _unit_load(render, tmp_path, monkeypatch, red=True, run_load=lambda sub, nth: HIGH)
    assert isinstance(r.raised, r.train.LoadRed) and r.written == [], (r.raised, r.log)


def test_a_unit_heal_load_red_after_a_non_load_first_takes_the_quiet_repeat(render, tmp_path, monkeypatch):
    r = _unit_load(render, tmp_path, monkeypatch, red=True,
                   run_load=lambda sub, nth: {1: LOW, 2: HIGH}.get(nth, LOW))
    assert "retry_load" in r.measure["rounds"][0]["runs"], (r.measure, r.log)


def test_a_unit_heal_load_red_uses_its_own_markers_and_early_failure_has_no_stale_observation(
        render, tmp_path, monkeypatch):
    """F1: a narrowed re-run that could not run carries no verdict — the first run's
    load-red observation is not read again for it."""
    def broken(_subset):
        def write_ids(folder, plan):
            raise OSError("read-only")
        monkeypatch.setattr(sys.modules["flakes"], "write_ids", write_ids)
    r = _unit_load(render, tmp_path, monkeypatch, on_build=broken,
                   run_load=lambda sub, nth: HIGH if nth == 1 else LOW)
    assert "retry_unit: environment: load" not in r.log and "retry_unit: load:" not in r.log, r.log
    assert "narrowed re-run proved nothing" in r.log


def test_a_quiet_unit_heal_that_proved_nothing_falls_back_quiet_with_the_context(render, tmp_path, monkeypatch):
    """F5: the `--retry`/full fallback after a quiet heal that proved nothing inherits the load."""
    r = _unit_load(render, tmp_path, monkeypatch, after="; exit 3",
                   run_load=lambda sub, nth: HIGH if nth == 1 else LOW)
    assert "narrowed re-run proved nothing — retry: full" in r.log, r.log
    assert r.measure["rounds"][0]["red_path"] == "load", (r.measure, r.log)
    assert all(c.get("reason") == "load" for c in r.certs[1:]), r.certs


# --- preboard (#386 with T, round 2 A2) ---------------------------------------------------

def _preboard_load(render, tmp_path, monkeypatch, *, suite):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _branch(out, "alpha", {"src/a.py": "a\n"})
    _branch(out, "beta", {"src/b.py": "b\n"})
    train = _load_train(out)
    monkeypatch.setattr(train, "_load_sample", lambda: HIGH)
    monkeypatch.setattr(train.os, "getloadavg", lambda: (1.0, 0.0, 0.0), raising=False)
    monkeypatch.setattr(train.os, "sched_getaffinity", lambda pid: {0, 1, 2, 3}, raising=False)
    writes: list = []
    monkeypatch.setattr(train, "_write", lambda root, state, note, worker: writes.append((state, worker)))
    check = f"if test -f src/a.py; then {TIMEOUT}; fi"
    rc = train.run(out, suite=suite, deploy=None, push=False, min_candidates=1, max_wait_hours=0, force=True,
                   keep_branches=True, dry_run=False, preboard=check)
    return out, rc, writes


def test_preboard_red_under_load_boards_unchecked(render, tmp_path, monkeypatch, capsys):
    out, rc, writes = _preboard_load(render, tmp_path, monkeypatch, suite="true")
    assert writes == [] and rc == 0, capsys.readouterr().err
    row = _phases(out)[-1]
    assert sorted(row["branches"]) == ["alpha", "beta"]
    assert row["preboard_checks"]["unchecked"] == 1 and "environment: load" in row["preboard_checks"]["reason"]


def test_preboard_red_under_load_without_a_suite_never_merges_unchecked(render, tmp_path, monkeypatch, capsys):
    """Round 2, A2: without a merge suite nothing would judge it — alpha stays off this train,
    nobody is blamed, beta merges."""
    out, rc, writes = _preboard_load(render, tmp_path, monkeypatch, suite=None)
    err = capsys.readouterr().err
    assert writes == [], err
    row = _phases(out)[-1]
    assert row["branches"] == ["beta"], (row, err)
    assert row["preboard_checks"]["load"] == ["alpha"]
    assert "rides the next train" in err


def _preboard_scripted(render, tmp_path, monkeypatch, decide, *, suite=None, alpha="src/a.py", setup=None):
    """Code review r1: `decide(who, nth)` gives the load each preboard probe samples and an
    optional state it ends in (`who` is "base", "alpha" or "beta"; nth counts per who)."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    if setup is not None:
        setup(out)
    _branch(out, "alpha", {alpha: "a\n"})
    _branch(out, "beta", {"src/b.py": "b\n"})
    train = _load_train(out)
    load = [LOW]
    monkeypatch.setattr(train, "_load_sample", lambda: load[0])
    monkeypatch.setattr(train.os, "getloadavg", lambda: (1.0, 0.0, 0.0), raising=False)
    monkeypatch.setattr(train.os, "sched_getaffinity", lambda pid: {0, 1, 2, 3}, raising=False)
    writes: list = []
    monkeypatch.setattr(train, "_write", lambda root, state, note, worker: writes.append((state, worker)))
    seen: dict = {}
    real = train._marked_sh

    def scripted(root, stamp, cwd, cmd, log, *a, **kw):
        if "observe" not in kw:
            return real(root, stamp, cwd, cmd, log, *a, **kw)
        who = "alpha" if (Path(cwd) / alpha).exists() else "beta" if (Path(cwd) / "src/b.py").exists() else "base"
        seen[who] = seen.get(who, 0) + 1
        load[0], state = decide(who, seen[who])
        got = real(root, stamp, cwd, cmd, log, *a, **kw)
        return (state, got[1]) if state else got

    monkeypatch.setattr(train, "_marked_sh", scripted)
    check = f"if test -f {alpha}; then {TIMEOUT}; fi"
    rc = train.run(out, suite=suite, deploy=None, push=False, min_candidates=1, max_wait_hours=0, force=True,
                   keep_branches=True, dry_run=False, preboard=check)
    return out, rc, writes, train


@pytest.mark.parametrize("quiet", ["undefined", "aborted", "not built"])
def test_preboard_red_under_load_without_a_suite_quiet_repeat_undefined_never_merges(
        render, tmp_path, monkeypatch, capsys, quiet):
    """Code review r1 (BLOCK): only an explicit green quiet repeat boards; any other state
    holds the candidate, nobody blamed — it never merges untested."""
    out, rc, writes, _t = _preboard_scripted(
        render, tmp_path, monkeypatch,
        lambda who, nth: (HIGH, None) if who == "alpha" and nth == 1 else
        (LOW, quiet) if who == "alpha" else (LOW, None))
    err = capsys.readouterr().err
    assert writes == [], err
    row = _phases(out)[-1]
    assert row["branches"] == ["beta"], (row, err)
    assert row["preboard_checks"]["load"] == ["alpha"], row


def test_preboard_red_under_load_quiet_range_with_suite_waits_and_repeats(render, tmp_path, monkeypatch, capsys):
    """Code review r2 (refute A1): a merge suite is set, but alpha's range is quiet, so the
    suite never judges it — its preboard red under load waits and repeats like the no-suite
    case; red under load again, it stays off this train, nobody blamed."""
    marker = tmp_path / "suite-ran"
    suite = f"{sys.executable} -c \"import pathlib; pathlib.Path({str(marker)!r}).write_text('ran')\""

    def setup(out):
        (out / "docs/process/testing.local.json").write_text(json.dumps({"areas": {"inert": "default"}}))
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "-m", "inert docs")
        _with_origin(out, tmp_path)

    out, rc, writes, _t = _preboard_scripted(
        render, tmp_path / "w", monkeypatch, lambda who, nth: (HIGH, None) if who == "alpha" else (LOW, None),
        suite=suite, alpha="docs/guide.md", setup=setup)
    err = capsys.readouterr().err
    assert writes == [], err
    row = _phases(out)[-1]
    assert "alpha" not in row["branches"], (row, err)
    assert row["preboard_checks"]["load"] == ["alpha"], row
    assert "its quiet repeat red" in err, err  # the suite runs for beta (code), never judged alpha


def test_preboard_base_recheck_red_keeps_load_held_off(render, tmp_path, monkeypatch, capsys):
    """Code review r1 (refute 2): beta red twice brings the base recheck; a red base lets the
    dropped board unchecked as before, never the load-held alpha."""
    out, rc, writes, _t = _preboard_scripted(
        render, tmp_path, monkeypatch,
        lambda who, nth: (HIGH, None) if who == "alpha" else
        (LOW, "red") if who == "beta" or (who == "base" and nth == 2) else (LOW, None))
    err = capsys.readouterr().err
    row = _phases(out)[-1]
    assert "alpha" not in row["branches"], (row, err)
    assert row["preboard_checks"]["load"] == ["alpha"], row


def test_preboard_load_hold_writes_ledger(render, tmp_path, monkeypatch, capsys):
    """Code review r1 (Neon 2 / refute 4): the hold is a `stopped` load line for the held
    SHA only — the backstop counts it, the Tower sees it."""
    out, rc, writes, train = _preboard_scripted(
        render, tmp_path, monkeypatch, lambda who, nth: (HIGH, None) if who == "alpha" else (LOW, None))
    capsys.readouterr()
    fl = sys.modules["flakes"]
    alpha = train._out(out, "rev-parse", "alpha").strip()
    beta = train._out(out, "rev-parse", "beta").strip()
    lines = [e for e in fl.ledger(out) if e.get("event") == "environment" and e.get("cause") == "load"]
    assert [(e["outcome"], e["shas"]) for e in lines] == [("stopped", [alpha])], lines
    assert fl.load_stops(out, alpha) == 1 and fl.load_stops(out, beta) == 0


# --- T2: the key reaches the train ------------------------------------------------------

def test_timeout_signatures_reach_the_train_and_the_preboard(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    cfg = out / "docs/process/testing.local.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"timeout_signatures": ["waitFor gave up"]}))
    train = _load_train(out)
    got: dict = {}
    monkeypatch.setattr(train, "run", lambda root, **kw: got.update(kw) or 0)
    assert train.main(["run", "--root", str(out), "--force", "--suite", "true"]) == 0
    assert got["timeout_signatures"] == ["waitFor gave up"]


def test_train_writes_explicit_red_class(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    train = _load_train(out)
    train._write(out, "blocked", "dropped from train: verified red", "main")
    [line] = train._report.read_reports(out)
    assert line["blocked_class"] == "red"
