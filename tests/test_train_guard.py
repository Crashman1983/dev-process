"""The train runs a remembered base before assigning blame (#524)."""
import io
from contextlib import redirect_stderr
from types import SimpleNamespace

import pytest

import test_train_attribution as attribution
from test_train import _OUTCOME_CMD, _aborting, _git, _load_train, _repo
from test_train_load import ASSERT, HIGH, LOW, QUIET, TIMEOUT

CFG = {"merge_suite": "s"}  # the full-run record is written for the configured merge_suite only


def _cert_on(trees_of, train, monkeypatch):
    """`certificate.find` answers a merge certificate for the evidence trees `trees_of()` names."""
    real = train.certificate.find

    def find(root, kinds, evidence, tree=None, **k):
        t = tree or train.certificate.evidence_tree(root)
        if tuple(kinds) == ("merge",) and t in trees_of():
            return {"kind": "merge", "tree": t, "writer": "finish", "time": 1.0, "evidence": evidence["merge"]}
        return real(root, kinds, evidence, tree=tree, **k)
    monkeypatch.setattr(train.certificate, "find", find)


def _main_cert(monkeypatch):
    """on_train for `_aborting`: main's evidence tree is certified; records full-run calls and
    the trees `_certify_merge` wrote for."""
    box = SimpleNamespace(trees=set(), records=[], certified=[])

    def on_train(train, out):
        box.trees.add(train.certificate.evidence_tree(out))
        _cert_on(lambda: box.trees, train, monkeypatch)
        import test_select
        monkeypatch.setattr(test_select, "record_full_run",
                            lambda root, tree, ev, verdict, **kw: box.records.append((tree, verdict, kw.get("writer")))
                            or True, raising=False)
        real_certify = train._certify_merge

        def certify(wt, *a, **kw):
            res = real_certify(wt, *a, **kw)
            box.certified.append((train.certificate.evidence_tree(wt), res[0]))
            return res
        monkeypatch.setattr(train, "_certify_merge", certify)
    return box, on_train


def _base_calls(r):
    return [sub for sub, _c in r.calls].count(())


def test_a_certified_base_runs_before_the_first_passenger_is_blamed(render, tmp_path, monkeypatch):
    box, on_train = _main_cert(monkeypatch)
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: "red", on_train=on_train,
                  cfg=CFG)
    assert _base_calls(r) == 1, (r.calls, r.log)
    assert r.written == [] and r.measure["rounds"][-1]["red_path"] == "base-red", r.log
    # The unopted train keeps its base guard without publishing selection state.
    assert box.records == []


def test_a_certified_base_that_runs_green_still_blames_and_refreshes_its_certificate(render, tmp_path, monkeypatch):
    box, on_train = _main_cert(monkeypatch)
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: "green" if not sub else "red", cfg=CFG,
                  on_train=on_train)
    assert _base_calls(r) == 1 and ("blocked", "b1") in r.written, (r.calls, r.log)
    main_tree = next(iter(box.trees))
    assert (main_tree, True) in box.certified, box.certified
    assert box.records == []


def test_a_gate_red_guard_base_records_no_full_run(render, tmp_path, monkeypatch):
    box, on_train = _main_cert(monkeypatch)
    # gates: first, retry, base check, guard — the guard's gates are red
    r = _aborting(render, tmp_path, monkeypatch, n=1, gates=[True, True, True, False], cfg=CFG,
                  sh=lambda sub, cmd, nth: "red", on_train=on_train)
    assert r.written == [] and r.measure["rounds"][-1]["red_path"] == "base-red", r.log
    assert box.records == []


def test_an_undefined_guard_base_stops_without_blame(render, tmp_path, monkeypatch):
    box, on_train = _main_cert(monkeypatch)
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: "undefined", on_train=on_train)
    assert isinstance(r.raised, r.train.EnvironmentRed), (r.raised, r.log)
    assert r.written == [], r.written


def test_the_guard_base_abort_repeat_runs_the_suite(render, tmp_path, monkeypatch):
    box, on_train = _main_cert(monkeypatch)
    seen = []

    def sh(sub, cmd, nth):
        if sub:
            return "red"
        seen.append(nth)
        return "abort" if len(seen) == 1 else "red"
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=sh, on_train=on_train)
    assert _base_calls(r) == 2 and r.written == [], (r.calls, r.log)


def test_the_guard_base_quiet_load_repeat_runs_the_suite(render, tmp_path, monkeypatch):
    box, on_train = _main_cert(monkeypatch)
    first = []

    def run_load(sub, nth):
        if sub == ():
            first.append(nth)
            return HIGH if nth == first[0] else LOW
        return LOW
    r = _aborting(render, tmp_path, monkeypatch, n=1, sh=lambda sub, cmd, nth: ASSERT if sub else TIMEOUT,
                  on_train=on_train, run_load=run_load, wait_load=QUIET)
    assert _base_calls(r) == 2 and r.written == [], (r.calls, r.log, r.raised)


def _rig(render, tmp_path, monkeypatch, *, trees, sh, branches, conflicts=lambda subset, nth: (),
         held=None, cert=(), run_load=None):
    """`trees`: merged tuple -> files committed on main (an empty dict: main's own tree).
    `conflicts(subset, nth_build)`: who conflicts in that build. `held(nth_call)`: what
    `_tower.held_since` answers. `cert`: tree names whose evidence tree is certified."""
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    train = _load_train(out)
    names = {}
    for i, (merged, files) in enumerate(trees.items()):
        name = f"t{i}"
        _git(out, "checkout", "-q", "-b", name, "main")
        for rel, text in files.items():
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            (out / rel).write_text(text)
        _git(out, "add", "-A")
        _git(out, "commit", "-q", "--allow-empty", "-m", name)
        names[merged] = name
    _git(out, "checkout", "-q", "main")
    certified = set()
    for merged in cert:
        _git(out, "checkout", "-q", names[merged] if merged else "main")
        certified.add(train.certificate.evidence_tree(out))
    _git(out, "checkout", "-q", "main")
    _cert_on(lambda: certified, train, monkeypatch)
    current, calls, written, builds = [], [], [], [0]
    real_sh = train._sh

    def build(root, base, subset, stamp, log, **kw):
        builds[0] += 1
        out_now = set(conflicts(list(subset), builds[0]))
        merged = [b for b in subset if b not in out_now]
        current[:] = merged
        _git(out, "checkout", "-q", names.get(tuple(merged), "main") if merged else "main")
        return out, "train/x", merged, [b for b in subset if b in out_now]

    def fake_sh(cwd, cmd, log, *a, **kw):
        calls.append(tuple(current))
        answer = sh(tuple(current), len(calls))
        return real_sh(cwd, _OUTCOME_CMD.get(answer, answer), log, *a, **kw)
    monkeypatch.setattr(train, "build_train", build)
    monkeypatch.setattr(train, "_run_gates", lambda *a, **k: True)
    monkeypatch.setattr(train, "_sh", fake_sh)
    monkeypatch.setattr(train, "_cleanup", lambda *a: None)
    monkeypatch.setattr(train, "_write", lambda root, state, note, worker: written.append((state, worker)))
    monkeypatch.setattr(train.os, "getloadavg", lambda: (0.0, 0.0, 0.0), raising=False)
    clock = [0.0]
    monkeypatch.setattr(train, "_abort_clock", lambda: clock[0])
    monkeypatch.setattr(train, "_abort_sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    if run_load is not None:  # the run's load; a wait reads a quiet host
        monkeypatch.setattr(train.os, "sched_getaffinity", lambda pid: {0, 1, 2, 3}, raising=False)
        monkeypatch.setattr(train, "_load_sample", lambda: run_load(tuple(current)))
    p = {"base": "main", "ready": True, "why": "forced",
         "candidates": [{"branch": b, "hours_waiting": 1, "eligible": True} for b in branches]}
    if held is not None:
        p["reports_seen"] = {}
        n = [0]
        monkeypatch.setattr(train._report, "fetch_reports", lambda root: True)

        def held_since(root, seen):
            n[0] += 1
            return held(n[0])
        monkeypatch.setattr(train._tower, "held_since", held_since)
    measure: dict = {}
    raised = rc = None
    with redirect_stderr(io.StringIO()):
        try:
            rc = train._run_batch(out, "main", p, list(branches), "x", tmp_path / "t.log", suite="s", deploy=None,
                                  push=False, keep_branches=True, measure=measure)
        except SystemExit:
            rc = None
        except train.EnvironmentRed as exc:
            raised = exc
    log = (tmp_path / "t.log").read_text() if (tmp_path / "t.log").exists() else ""
    return SimpleNamespace(train=train, calls=calls, written=written, measure=measure, log=log, rc=rc,
                           raised=raised)


A = {"a.txt": "a\n"}
B = {"a.txt": "a\n", "b.txt": "b\n"}


def test_a_held_passenger_leaves_a_green_here_base_that_the_guard_runs(render, tmp_path, monkeypatch):
    """G-a: no memo, no certificate; the board [b1, b2] is main's tree (b2 reverts b1) and runs
    green; b2 is held; the smaller board is red; the base's verdict is this train's green_here."""
    reds = []

    def sh(sub, nth):
        if sub == ("b1", "b2") and not reds:
            return "green"
        reds.append(nth)
        return "red"
    r = _rig(render, tmp_path, monkeypatch, branches=["b1", "b2"], sh=sh,
             trees={("b1",): A, ("b1", "b2"): {}},
             held=lambda n: {"b2": {"state": "blocked", "note": "held"}} if n == 1 else {})
    assert r.calls.count(()) == 1, (r.calls, r.log)
    assert ("blocked", "b1") not in r.written, (r.written, r.log)


def test_the_guard_runs_a_certified_base_once_per_train(render, tmp_path, monkeypatch):
    branches = ["b1", "b2", "b3"]
    files = {b: {f"src/{b}.py": "pass\n"} for b in branches}
    trees = {
        tuple(sub): {name: content for b in sub for name, content in files[b].items()}
        for sub in [branches, ["b2", "b3"], ["b1"], ["b1", "b2"], ["b2"], ["b3"]]
    }
    r = _rig(render, tmp_path, monkeypatch, branches=branches, trees=trees, cert=[()],
             sh=lambda sub, nth: "red" if {"b1", "b2"}.intersection(sub) else "green")
    assert r.calls.count(()) == 1, (r.calls, r.log)
    assert [rnd["red_path"] for rnd in r.measure["rounds"]] == ["dropped:b1", "dropped:b2", "green"], r.log


@pytest.mark.parametrize("how", ["quiet", "certificate"])
def test_a_prefix_green_without_a_run_sends_the_base_to_the_guard(render, tmp_path, monkeypatch, how):
    """G-c: b1 is bookkeeping only (quiet) or its tree is certified; b2 changes code; main is red."""
    b1 = {".process-work/notes.md": "n\n"} if how == "quiet" else A
    r = _rig(render, tmp_path, monkeypatch, branches=["b1", "b2"], sh=lambda sub, nth: "red",
             trees={("b1",): b1, ("b1", "b2"): {**b1, "b.txt": "b\n"}},
             cert=[(), ("b1",)] if how == "certificate" else [()])
    assert r.calls.count(()) == 1, (r.calls, r.log)
    assert r.written == [] and r.measure["rounds"][-1]["red_path"] == "base-red", (r.written, r.log)
    assert ("passenger b2 about to be blamed after a prefix green without a run, "
            "on a remembered base — running the base") in r.log


def _assert_bisect_drop(rounds, written, branch, log):
    assert ("blocked", branch) in written, (written, log)
    assert rounds[0]["red_path"] == f"dropped:{branch}", log
    assert rounds[0]["offender"] == {"rule": "bisect", "candidate": branch}, log


def test_a_drop_after_a_real_green_prefix_survives_a_red_base_guard(render, tmp_path, monkeypatch):
    """AC-7: [b1] ran green before b2's drop; the next round's guard finds main red."""
    r = _remembered_drop_then(render, tmp_path, monkeypatch, lambda sub: "red")
    assert r.measure["rounds"][-1]["red_path"] == "base-red", r.log
    assert r.written == [("blocked", "b2")], (r.written, r.log)
    _assert_bisect_drop(r.measure["rounds"], r.written, "b2", r.log)


def _remembered_drop_then(render, tmp_path, monkeypatch, round2, **kw):
    """Round 1 drops b2 at lo == 2 ([b1] ran green) on a certified base; round 2 answers `round2`."""
    state = {"round2": False}

    def sh(sub, nth):
        if state["round2"]:
            return round2(sub)
        return "green" if sub == ("b1",) else "red"

    def conflicts(subset, nth):
        if subset == ["b1", "b3"]:
            state["round2"] = True
        return ()
    return _rig(render, tmp_path, monkeypatch, branches=["b1", "b2", "b3"], sh=sh, conflicts=conflicts,
                trees={("b1",): A, ("b1", "b2"): B, ("b1", "b2", "b3"): {**B, "c.txt": "c\n"},
                       ("b1", "b3"): {**A, "c.txt": "c\n"}}, cert=[()], **kw)


def test_a_drop_after_a_real_green_prefix_survives_an_abort_rules_red_base(render, tmp_path, monkeypatch):
    """AC-7a: round 2 aborts twice; the abort rule's fresh base is red (BaseRed)."""
    r = _remembered_drop_then(render, tmp_path, monkeypatch, lambda sub: "red" if sub == () else "abort")
    assert r.measure["rounds"][-1]["red_path"] == "base-red", r.log
    _assert_bisect_drop(r.measure["rounds"], r.written, "b2", r.log)


def test_a_drop_after_a_real_green_prefix_survives_a_load_red_guard(render, tmp_path, monkeypatch):
    """AC-7b: round 2's guard base is red under load twice (LoadRed)."""
    r = _remembered_drop_then(render, tmp_path, monkeypatch, lambda sub: TIMEOUT if sub == () else "red",
                              run_load=lambda sub: HIGH if sub == () else LOW)
    assert isinstance(r.raised, r.train.LoadRed), (r.raised, r.log)
    _assert_bisect_drop(r.measure["rounds"], r.written, "b2", r.log)


def test_a_rule1_drop_is_reported_when_the_guard_finds_the_base_red(render, tmp_path, monkeypatch):
    """AC-7c: both the earlier real-prefix drop and the Rule-1 drop survive a red base."""
    main_red = tmp_path / "heal-state/MAIN_RED"
    base_tests = "import os\nfrom pathlib import Path\n\n" + attribution.BASE_TEST + (
        '\n\ndef test_env():\n    assert not (Path(os.environ["HEAL_STATE"]) / "MAIN_RED").exists()\n'
    )
    monkeypatch.setattr(attribution, "BASE_TEST", base_tests)
    out, train = attribution._world(render, tmp_path, monkeypatch, [
        ("b1", {"src/b1.py": "pass\n"}, "main"),
        ("b2", {"app.py": "def pay():\n    return 2\n"}, "main"),
        ("alpha", {"tests_app/test_new.py": attribution.NEW_RED}, "main"),
    ])
    main_tree = train.certificate.evidence_tree(out)
    _cert_on(lambda: {main_tree}, train, monkeypatch)
    real_attribute = train._attribute_new
    real_find = train.certificate.find
    real_key = train._suite_key
    real_sh = train._sh
    base_calls = []

    def attribute(*args, **kwargs):
        owner, why = real_attribute(*args, **kwargs)
        if owner == "alpha":
            main_red.touch()
        return owner, why

    # Round 1 already saw [b1] run green. Make the last board observe the environment change.
    def stale_prefix(wt):
        return main_red.exists() and (wt / "src/b1.py").exists()

    def find(wt, *args, **kwargs):
        return None if stale_prefix(wt) else real_find(wt, *args, **kwargs)

    def key(wt, *args, **kwargs):
        return None if stale_prefix(wt) else real_key(wt, *args, **kwargs)

    def sh(cwd, cmd, *args, **kwargs):
        if not (cwd / "src/b1.py").exists() and not (cwd / "tests_app/test_new.py").exists() \
                and (cwd / "app.py").read_text() == attribution.APP:
            base_calls.append(cmd)
        return real_sh(cwd, cmd, *args, **kwargs)

    monkeypatch.setattr(train, "_attribute_new", attribute)
    monkeypatch.setattr(train.certificate, "find", find)
    monkeypatch.setattr(train, "_suite_key", key)
    monkeypatch.setattr(train, "_sh", sh)
    rc, row, written, log = attribution._ride(out, train, tmp_path, monkeypatch, ["b1", "b2", "alpha"])
    rounds = row["rounds"]
    assert rounds[1]["offender"]["rule"] == "new-test" and rounds[1]["red_path"] == "dropped:alpha", log
    assert rc == 1 and rounds[-1]["red_path"] == "base-red", log
    _assert_bisect_drop(rounds, written, "b2", log)
    assert [b for state, b in written if state == "blocked"] == ["b2", "alpha"], log
    assert len(base_calls) == 1, (base_calls, log)


def test_a_drop_after_a_real_green_prefix_survives_holds_emptying_the_board(render, tmp_path, monkeypatch):
    """AC-7d: [b1] ran green before b2's drop, then a hold empties the remaining board."""
    r = _rig(render, tmp_path, monkeypatch, branches=["b1", "b2"],
             sh=lambda sub, nth: "green" if sub == ("b1",) else "red",
             trees={("b1",): A, ("b1", "b2"): B}, cert=[()],
             held=lambda n: {"b1": {"state": "blocked", "note": "held"}})
    assert "b1 held during the run" in r.log, r.log
    _assert_bisect_drop(r.measure["rounds"], r.written, "b2", r.log)


def test_a_drop_after_a_real_green_prefix_is_reported_after_the_fast_forward(render, tmp_path, monkeypatch):
    """L-G7: a real prefix suite confirms the drop before the surviving board lands."""
    out, train = attribution._world(render, tmp_path, monkeypatch, [
        ("good", {"src/good.py": "pass\n"}, "main"),
        ("bad", {"app.py": "def pay():\n    return 2\n"}, "main"),
    ])
    evidence = train.certificate.merge_evidence(out, attribution._stage(tmp_path), None)
    ok, detail = train.certificate.write(
        out, "merge", evidence, before_tree=train.certificate.evidence_tree(out), writer="finish",
    )
    assert ok, detail

    rc, row, written, log = attribution._ride(out, train, tmp_path, monkeypatch, ["good", "bad"])

    assert rc == 0 and row["branches"] == ["good"], (row, log)
    assert (out / "src/good.py").is_file() and (out / "app.py").read_text() == attribution.APP
    assert row["rounds"][-1]["red_path"] == "green", log
    assert "base: merge certificate" in log and "main fast-forwarded" in log, log
    _assert_bisect_drop(row["rounds"], written, "bad", log)
