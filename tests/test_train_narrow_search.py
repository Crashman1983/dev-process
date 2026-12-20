"""#378 AC-4 (stream T, T5): `train-phases` estimates, read-only, how often a narrowed red
search could apply and what it would at most save — probe seconds only; the full base verdict
stays a mandatory cost. Synthetic `phases.jsonl` rounds in a project rendered with telemetry."""
import json

import pytest

from _helpers import init_repo, load_script

LINE = "  narrowed search: "


@pytest.fixture
def kpis(render, tmp_path):
    root = render(tmp_path, {"project_name": "d", "modules": {"telemetry": True}})
    init_repo(root)
    return root, load_script(root / "scripts/process/process_kpis.py")


def _run(n: int, suite: float) -> dict:
    return {"n": n, "build_gates_s": 5.0 * n, "suite_s": suite}


def _round(rule: str | None = "bisect", path: str = "dropped:beta", *, confirmed: bool = False,
           **runs: dict) -> dict:
    rnd: dict = {"red_path": path, "runs": {"first": _run(1, 100.0), **runs}}
    if rule is not None:
        rnd["offender"] = {"rule": rule, "candidate": "beta"}
    if confirmed:
        rnd["unit_rerun"] = "red-again"
    return rnd


def _narrow(kpis, rounds: list) -> str:
    _root, mod = kpis
    found = [line for line in mod._red_path_lines([{"stamp": "a", "result": "red", "rounds": rounds}])
             if line.startswith(LINE)]
    assert len(found) <= 1, found
    return found[0] if found else ""


def test_train_phases_counts_the_rounds_a_narrowed_search_could_take(kpis):
    unit = {"retry_unit": _run(1, 20.0)}
    rounds = [
        _round("bisect", **unit, base=_run(1, 1000.0), probe=_run(2, 800.0)),       # candidate
        _round("solo", **unit, base=_run(1, 500.0), probe=_run(1, 300.0)),          # candidate
        _round("unattributed", path="green", **unit, base=_run(1, 100.0)),          # candidate
        _round("bisect", **unit, retry_full=_run(1, 900.0), base=_run(1, 9001.0)),  # a later full retry
        _round("bisect", **unit, retry_failed=_run(1, 90.0), base=_run(1, 9002.0)),
        _round("bisect", **unit, retry_load=_run(1, 900.0), base=_run(1, 9003.0)),
        _round("new-test", **unit, base=_run(1, 9004.0)),                           # rule 1 needs no search
        _round(None, path="base-red", **unit, base=_run(1, 9005.0)),                # red main
        _round("bisect", path="base-red", **unit, base=_run(1, 9006.0)),
        _round(None, path="flaky", **unit),                                         # a flake round
        _round("bisect", base=_run(1, 9007.0), probe=_run(1, 9008.0)),              # no retry_unit
    ]
    line = _narrow(kpis, rounds)
    assert line.startswith("  narrowed search: 0 eligible offender rounds, probe ceiling 0 s, base cost 0 s"
                           " (mandatory, not saved); 3 unverified candidates (probe 1100 s, base 1600 s)"), line
    assert "upper bound" in line and "proxy" in line and "confidence: low" in line, line


def test_train_phases_excludes_abort_fallback_and_marks_unconfirmed_red_unknown(kpis):
    unit = {"retry_unit": _run(1, 20.0)}
    rounds = [
        # the unit re-run aborted: the whole-suite repeat ran, and its red was searched
        _round("bisect", confirmed=True, **unit, retry_abort=_run(1, 1000.0), base=_run(1, 700.0),
               probe=_run(1, 400.0)),
        # nothing in the row says the unit re-run failed again: today's records
        _round("bisect", **unit, base=_run(1, 600.0), probe=_run(1, 300.0)),
    ]
    line = _narrow(kpis, rounds)
    assert line.startswith("  narrowed search: 0 eligible offender rounds, probe ceiling 0 s, base cost 0 s"
                           " (mandatory, not saved); 2 unverified candidates (probe 700 s, base 1300 s)"), line
    # only a recorded confirming unit re-run, and no abort fallback, makes a candidate eligible
    line = _narrow(kpis, [*rounds, _round("solo", confirmed=True, **unit, base=_run(1, 200.0),
                                          probe=_run(1, 50.0))])
    assert line.startswith("  narrowed search: 1 eligible offender round, probe ceiling 50 s, base cost 200 s"
                           " (mandatory, not saved); 2 unverified candidates (probe 700 s, base 1300 s)"), line
    torn = {**_round("bisect", **unit, base=_run(1, 1.0)), "unit_rerun": True}
    assert "1 unverified candidate (probe 0 s, base 1 s)" in _narrow(kpis, [torn])


def test_train_phases_reports_zero_probe_opportunity_for_a_base_only_round(kpis):
    one = {"retry_unit": _run(1, 20.0), "base": _run(1, 1200.0)}  # one passenger: no probes
    line = _narrow(kpis, [_round("bisect", confirmed=True, **one)])
    assert line.startswith("  narrowed search: 1 eligible offender round, probe ceiling 0 s, base cost 1200 s"
                           " (mandatory, not saved); 0 unverified candidates (probe 0 s, base 0 s)"), line
    line = _narrow(kpis, [_round("bisect", **one)])
    assert line.startswith("  narrowed search: 0 eligible offender rounds, probe ceiling 0 s, base cost 0 s"
                           " (mandatory, not saved); 1 unverified candidate (probe 0 s, base 1200 s)"), line


def test_the_measure_changes_no_other_line(kpis, monkeypatch, capsys):
    root, mod = kpis
    unit = {"retry_unit": _run(1, 20.0)}
    rounds = [_round("bisect", confirmed=True, **unit, base=_run(1, 1000.0), probe=_run(2, 800.0)),
              _round("new-test", **unit), {"red_path": "green", "runs": {"first": _run(1, 300.0)}}]
    # the base's lines for these rounds, as the base prints them
    base = ["  red path: 3 rounds in 1/1 trains",
            "  offenders by rule: bisect 1, new-test 1",
            "  runs first          3 runs, suite median    100 s per run",
            "  runs retry_unit     2 runs, suite median     20 s per run",
            "  runs base           1 run,  suite median   1000 s per run",
            "  runs probe          2 runs, suite median    400 s per run"]
    lines = mod._red_path_lines([{"stamp": "a", "result": "red", "rounds": rounds}])
    assert [line for line in lines if not line.startswith(LINE)] == base, lines
    assert sum(line.startswith(LINE) for line in lines) == 1
    # malformed rows count as nothing, and without a candidate the line stays away
    junk = [{"rounds": "torn"}, {"rounds": ["torn", {"runs": "x", "offender": {"rule": "bisect"}},
                                            {"runs": {"retry_unit": "x"}, "offender": "bisect"},
                                            {"runs": {"retry_unit": {"n": True, "suite_s": 1}},
                                             "offender": {"rule": 1}},
                                            {"runs": [], "offender": {"rule": "bisect"}}]}]
    assert not [line for line in mod._red_path_lines(junk) if line.startswith(LINE)]
    torn = {"red_path": "dropped:b", "offender": {"rule": "bisect"},
            "runs": {"retry_unit": {"n": 1, "suite_s": 1.0}, "base": {"n": "1", "suite_s": "9"},
                     "probe": {"n": 1, "suite_s": True}}}
    assert "1 unverified candidate (probe 0 s, base 0 s)" in _narrow(kpis, [torn])
    # through the command, on what the train writes
    d = root / ".git/process-train"
    d.mkdir(parents=True, exist_ok=True)
    (d / "phases.jsonl").write_text(json.dumps({"stamp": "a", "result": "red", "rounds": rounds}) + "\n")
    monkeypatch.setattr(mod, "ROOT", root)
    assert mod.train_phases() == 0
    out = capsys.readouterr().out
    assert all(line in out.splitlines() for line in base), out
    assert out.count(LINE) == 1, out


def test_a_torn_retry_unit_entry_adds_no_candidate(kpis):
    """Code review r1: a `retry_unit` key with a torn entry is no unit re-run, so it adds nothing."""
    for torn in (None, {}, {"n": 0, "suite_s": 20.0}, {"n": True, "suite_s": 20.0}, {"n": 1}, {"n": 1, "suite_s": None}, "x"):
        rounds = [_round("bisect", retry_unit=torn, base=_run(1, 1000.0), probe=_run(1, 800.0))]
        assert _narrow(kpis, rounds) == "", torn
