"""v2.120 T5: the train's S wiring — the board tree runs `test_select.train_selection`'s
Selection (its `env` passed as `extra`), the base check and the probes run it rebound, a
Selection's verdict on the base stays in its round, and the full-run record is written
after a whole-suite green push and after a suite-red full base check.

S's module is not imported from its branch: a fake `train_selection` / `record_full_run`
is installed on whatever `test_select` the train imports (the API of S's plan doc)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from test_train import _aborting, _git

SELECT = "PROCESS_TEST_SELECT"
SCOPE = ["echo", "unit"]
POLICY = {"select_stacks": ["app"], "full_paths": [], "full_stages": ["unit"]}
STACK = {"app": {"paths": ["src/"], "runner": ["true", "{paths}"],
                 "tests": ["tests/**/test_*.py"], "unmapped": "skip"}}
CFG = {"merge_suite": "s", "merge_scope": SCOPE, "stacks": STACK, "train_select": POLICY}


@dataclass(frozen=True)
class FakeSel:
    selected: dict
    env: dict
    evidence: str | None
    policy: dict = field(default_factory=dict)
    reason: str = "fake: 1 target"
    tree: str = ""

    def certify_evidence(self, run_evidence):
        return None if run_evidence is None else f"{run_evidence}\nselect=fake"

    def rebind(self, wt, cfg):
        return replace(self, env={SELECT: "rebound"}, evidence="rebound-evidence", reason="rebound")


def _tree_of(wt: Path) -> str:
    """The `_aborting` trees: main, one, both, three."""
    if (wt / "c.txt").exists():
        return "three"
    if (wt / "tests/test_new.py").exists():
        return "both"
    return "one" if (wt / "a.txt").exists() else "main"


class Fake:
    """The fake S module: which trees select (`trees`), with writer evidence or none; every
    call of `train_selection` (with the tree) and `record_full_run`."""

    def __init__(self, trees=("one", "both", "three"), evidence="sel-evidence", record=True):
        self.trees, self.evidence, self.record = set(trees), evidence, record
        self.calls: list[str] = []
        self.records: list[tuple] = []
        self.order: list[str] = []

    def install(self, monkeypatch):
        def on_train(train, out):
            import test_select
            self.train = train

            # Most wiring tests exercise the decision without a real push.
            monkeypatch.setattr(train, "_selection_route", lambda *args, **kwargs: True)
            from test_train import _commit_config

            remembered = train._suite_seen_green(out, train._suite_key(out, "s"))
            _commit_config(out, CFG, "fixture: live selection policy")
            if remembered:
                train._remember_green_suite(out, train._suite_key(out, "s"))

            def selection_decision(root, wt, base, cfg, *, log=None, route=True):
                tree = _tree_of(Path(wt))
                self.calls.append(tree)
                self.order.append("select")
                if tree not in self.trees:
                    (log or print)("selection: off — fake says full; the full suite runs")
                    return test_select.SelectionDecision()
                return test_select.SelectionDecision(FakeSel({"unit": ["t"]}, {SELECT: "board"}, self.evidence))

            def record_full_run(root, tree, evidence, verdict, **kw):
                self.records.append((tree, evidence, verdict, kw))
                return self.record
            monkeypatch.setattr(test_select, "selection_decision", selection_decision)
            monkeypatch.setattr(test_select, "record_full_run", record_full_run, raising=False)
            real_find = train.certificate.find

            def find(*a, **k):
                self.order.append("find")
                return real_find(*a, **k)
            monkeypatch.setattr(train.certificate, "find", find)
        return on_train


def _cmd(rec: Path, sub, *, full: str, board: str = "red", rebound: str = "red") -> str:
    """A suite command that logs `<passengers>:<selection>` to `rec` and exits by the
    selection it runs under: `board` (the board tree's), `rebound`, or none (`full`)."""
    code = {"green": 0, "red": 1}
    return (f'echo "{len(sub)}:${{{SELECT}:-full}}" >> {rec}; '
            f'case "${{{SELECT}:-}}" in board) exit {code[board]};; rebound) exit {code[rebound]};; '
            f'*) exit {code[full]};; esac')


def _runs(rec: Path) -> list[str]:
    return rec.read_text().split() if rec.exists() else []


def test_selection_env_reaches_the_board_run_and_the_leaked_variable_none(render, tmp_path, monkeypatch):
    """I-4: the board run sees the Selection's env as `extra`; a leaked PROCESS_TEST_SELECT
    in the train's environment reaches no run (a full one included)."""
    monkeypatch.setenv(SELECT, "leaked")
    rec = tmp_path / "rec"
    fake = Fake(trees=("one",))
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green", board="green"))
    assert r.raised is None, r.log
    assert _runs(rec) == ["1:board"], (_runs(rec), r.log)
    assert "leaked" not in rec.read_text()


@pytest.mark.parametrize("via_run", [False, True])
def test_a_leaked_select_variable_never_reaches_a_full_run(render, tmp_path, monkeypatch, via_run):
    """I-4 (Neon cr1-3): no Selection — the inherited variable is stripped (`flakes.clean_env`),
    and `run()` drops it from its own environment."""
    monkeypatch.setenv(SELECT, "leaked")
    rec = tmp_path / "rec"
    fake = Fake(trees=())
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, via_run=via_run, on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green", board="green"))
    assert _runs(rec) == ["1:full"], (_runs(rec), r.log)
    assert (SELECT not in os.environ) is via_run


def test_selection_none_runs_the_full_suite_and_logs_why(render, tmp_path, monkeypatch):
    rec = tmp_path / "rec"
    fake = Fake(trees=())
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green"))
    assert _runs(rec) == ["1:full"], r.log
    assert "selection: off — fake says full" in r.log


def test_selection_is_off_when_the_suite_differs_from_merge_suite(render, tmp_path, monkeypatch):
    """refute r2-2: a `--suite` that is not `merge_suite` gets no Selection; the reason is logged."""
    rec = tmp_path / "rec"
    fake = Fake()
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg={**CFG, "merge_suite": "other"},
                  on_train=fake.install(monkeypatch), sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green"))
    assert fake.calls == [] and _runs(rec) == ["1:full"], r.log
    assert "is not the configured merge_suite" in r.log


def test_without_train_select_the_train_is_unchanged(render, tmp_path, monkeypatch):
    rec = tmp_path / "rec"
    fake = Fake()
    _aborting(render, tmp_path, monkeypatch, n=1, cfg={"merge_suite": "s"}, on_train=fake.install(monkeypatch),
              sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green"))
    assert fake.calls == [] and _runs(rec) == ["1:full"]


def test_train_selection_is_called_before_any_certificate_lookup(render, tmp_path, monkeypatch):
    """refute r1-A2: the Selection is chosen first, then the full and the selection certificate."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("one",))
    _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=fake.install(monkeypatch),
              sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green", board="green"))
    assert fake.order[:1] == ["select"] and "find" in fake.order, fake.order


def test_a_selection_certifies_the_writer_evidence_of_what_ran(render, tmp_path, monkeypatch):
    """I-1: the green under a Selection certifies `sel.certify_evidence(run evidence)` — never
    the full evidence; it is no memo and no `green_here`."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("one",))
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green", board="green"))
    assert [c.get("sel") is not None for c in r.certs] == [True], r.certs
    assert "merge certificate written (selected tests only — not a full run)" in r.log, r.log
    cert = r.train.certificate
    full = cert.run_evidence(r.out, "s", None)
    assert full and cert.find(r.out, ("merge",), {"merge": full + "\nselect=fake"}) is not None
    assert cert.find(r.out, ("merge",), {"merge": full}) is None
    assert cert.find(r.out, ("merge",), {"merge": "sel-evidence"}) is None
    assert not r.train._suite_seen_green(r.out, r.train._suite_key(r.out, "s"))


def test_a_selection_without_writer_evidence_writes_no_certificate(render, tmp_path, monkeypatch):
    rec = tmp_path / "rec"
    fake = Fake(trees=("one",), evidence=None)
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green", board="green"))
    assert "the selection has no evidence here — no merge certificate" in r.log, r.log
    assert "merge certificate written" not in r.log


def test_base_and_probes_run_the_rebound_selection_and_never_call_train_selection(render, tmp_path,
                                                                                   monkeypatch):
    """LQ3: the round's red run was a Selection — the base check and the probes run it rebound;
    The board and its retry recheck health. The base and probes only rebind."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("both",))
    r = _aborting(render, tmp_path, monkeypatch, n=2, cfg=CFG, on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green", board="red",
                                                rebound="green" if len(sub) == 0 else "red"))
    runs = _runs(rec)
    assert runs[:2] == ["2:board", "2:board"], (runs, r.log)  # the first run and its retry
    assert "0:rebound" in runs and "1:rebound" in runs, runs
    assert fake.calls == ["both", "both", "one"], fake.calls
    assert r.measure["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "b1"}
    assert all(c["sel"].reason != "rebound" for c in r.certs if c.get("sel") is not None), r.certs
    assert "merge certificate written (selected tests only — not a full run)" not in r.log


def test_under_a_selection_retry_failed_becomes_a_whole_selection_rerun(render, tmp_path, monkeypatch):
    """No `--retry` under a Selection (T5): the retry runs the Selection whole once more."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("one",))
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, retry="echo RETRY >> " + str(rec),
                  on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: cmd if "RETRY" in cmd else
                  _cmd(rec, sub, full="green", board="red" if nth == 1 else "green"))
    assert "RETRY" not in _runs(rec), (_runs(rec), r.log)
    assert _runs(rec) == ["1:board", "1:board"], r.log


def test_a_gates_retry_runs_the_suite_under_the_selection(render, tmp_path, monkeypatch):
    """Neon r2-5 / r3-4: red gates, then green — the suite behind them runs the tree's Selection,
    and the round's base check and probes follow it rebound."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("both",))
    r = _aborting(render, tmp_path, monkeypatch, n=2, cfg=CFG, gates=[False], on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green", board="red",
                                                rebound="green" if len(sub) == 0 else "red"))
    runs = _runs(rec)
    assert runs[0] == "2:board", (runs, r.log)
    assert "0:rebound" in runs and "1:rebound" in runs, runs


def test_base_verdict_under_a_selection_is_not_reused_by_a_full_round(render, tmp_path, monkeypatch):
    """LQ3 (Neon 4 / refute 3): round 1 under a Selection, the base green on it, b2 dropped;
    round 2 runs full, and main is red outside the Selection — base-red, nobody blamed there."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("both",))

    def sh(sub, cmd, nth):
        if len(sub) == 2:
            return _cmd(rec, sub, full="red", board="red")
        if len(sub) == 1:  # the probe of round 1 (rebound) green; round 2 full red
            return _cmd(rec, sub, full="red", rebound="green")
        return _cmd(rec, sub, full="red", rebound="green")  # main: red outside the Selection
    r = _aborting(render, tmp_path, monkeypatch, n=2, cfg=CFG, on_train=fake.install(monkeypatch), sh=sh)
    rounds = r.measure["rounds"]
    assert rounds[0]["red_path"] == "dropped:b2", (rounds, r.log)
    assert rounds[1]["red_path"] == "base-red", (rounds, r.log)
    assert ("blocked", "b1") not in r.written
    assert _runs(rec).count("0:full") == 1 and _runs(rec).count("0:rebound") == 1, _runs(rec)


def test_a_full_base_verdict_serves_a_later_selection_round(render, tmp_path, monkeypatch):
    """A full green on the base covers a Selection (LQ2): round 2 under a Selection runs no base."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("one",))

    def sh(sub, cmd, nth):
        if len(sub) == 2:
            return _cmd(rec, sub, full="red")
        if len(sub) == 1:  # round 1's probe full green; round 2's board under a Selection red
            return _cmd(rec, sub, full="green", board="red")
        return _cmd(rec, sub, full="green", rebound="green")
    r = _aborting(render, tmp_path, monkeypatch, n=2, cfg=CFG, on_train=fake.install(monkeypatch), sh=sh)
    runs = _runs(rec)
    assert [x for x in runs if x.startswith("0:")] == ["0:full"], (runs, r.log)
    rounds = r.measure["rounds"]
    assert rounds[0]["red_path"] == "dropped:b2", (rounds, r.log)


def test_a_suite_red_full_base_records_red(render, tmp_path, monkeypatch):
    """I-7b (Neon r3-2): a full base check whose suite is red writes the red record."""
    rec = tmp_path / "rec"
    fake = Fake(trees=())
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="red"))
    assert r.measure["rounds"][-1]["red_path"] == "base-red", r.log
    assert [(v, kw.get("writer"), kw.get("ref")) for _t, _e, v, kw in fake.records] == [("red", "train", "main")], \
        fake.records
    assert fake.records[0][1] == r.train.certificate.run_evidence(r.out, "s", None)  # the run's evidence
    assert fake.records[0][3]["head"] == _git(r.out, "rev-parse", "main").stdout.strip()


def test_a_rebound_or_gate_red_base_records_nothing(render, tmp_path, monkeypatch):
    """A red base under the rebound Selection, or red in its gates, is no full red run."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("one",))
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="red", board="red", rebound="red"))
    assert r.measure["rounds"][-1]["red_path"] == "base-red", r.log
    assert "0:rebound" in _runs(rec)
    assert fake.records == []
    rec2, fake2 = tmp_path / "rec2", Fake(trees=())
    gates = iter([False, False, False])
    r2 = _aborting(render, tmp_path / "g", monkeypatch, n=1, cfg=CFG, gates=gates,
                   on_train=fake2.install(monkeypatch), sh=lambda sub, cmd, nth: _cmd(rec2, sub, full="green"))
    assert r2.measure["rounds"][-1]["red_path"] == "base-red", r2.log
    assert fake2.records == []


def test_a_selection_round_guard_does_not_clear_the_full_memo_flag(render, tmp_path, monkeypatch):
    """Neon r3-1: on a remembered base, the `lo == 1` guard of a Selection round runs the rebound
    base round-locally — it writes neither `base_state` nor the memo flag, so a later full round
    still runs the base for real before it blames its first passenger."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("both",))

    def sh(sub, cmd, nth):
        if len(sub) == 3:
            return _cmd(rec, sub, full="red")
        if len(sub) == 2:  # round 1's probe full green; round 2's board under the Selection red
            return _cmd(rec, sub, full="green", board="red")
        if len(sub) == 1:  # round 2's probe (rebound) red; round 3's board full red
            return _cmd(rec, sub, full="red", rebound="red")
        return _cmd(rec, sub, full="green", rebound="green")
    install = fake.install(monkeypatch)

    def on_train(train, out):
        # the harness's trees repeat by size: no `green_here` or certificate hit for a passenger's tree
        install(train, out)
        real = train._suite_key
        monkeypatch.setattr(train, "_suite_key", lambda wt, *a: real(wt, *a) if _tree_of(Path(wt)) == "main"
                            else None)
        monkeypatch.setattr(train, "_certify_merge", lambda *a, **k: (False, None))
    r = _aborting(render, tmp_path, monkeypatch, n=3, cfg=CFG, seen=True, on_train=on_train, sh=sh)
    paths = [x["red_path"] for x in r.measure["rounds"]]
    assert paths == ["dropped:b3", "dropped:b1", "none-survived"], (paths, r.log)  # b2: the last drop
    assert "running the base (selection)" in r.log, r.log
    assert r.log.count("first passenger about to be blamed on a remembered base — running the base\n") == 1, r.log


def _fake_push(train, monkeypatch, fail=False):
    real = train._git

    def git(cwd, *args, **kw):
        if args[:1] == ("push",):
            from types import SimpleNamespace
            return SimpleNamespace(returncode=1 if fail else 0, stdout="", stderr="rejected" if fail else "")
        if args[:2] == ("merge", "--ff-only"):
            from types import SimpleNamespace
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if args == ("rev-parse", "--verify", "refs/heads/train/x^{commit}"):
            # the stub train branch is the judged checkout itself (v2.131 critical hold
            # names the exact staging tree before the push)
            return real(cwd, "rev-parse", "--verify", "HEAD", **kw)
        return real(cwd, *args, **kw)
    monkeypatch.setattr(train, "_git", git)
    monkeypatch.setattr(train, "_train_worktree", lambda root: root)


def _unit_marker():
    return ('d=$(git rev-parse --absolute-git-dir)/merge-suite; mkdir -p "$d"; '
            'now=$(date +%s); echo unit > "$d/stages"; echo "$now $now 0" > "$d/unit.time"; ')


def test_a_full_certified_green_train_records_the_full_run_after_the_push(render, tmp_path, monkeypatch):
    """L-5: a pushed tree whose whole suite ran green in this train, certified — the green
    record, with the pushed head, the integration ref, the run's start and writer `train`."""
    rec = tmp_path / "rec"
    fake = Fake(trees=())
    install = fake.install(monkeypatch)

    def on_train(train, out):
        install(train, out)
        _fake_push(train, monkeypatch)
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=on_train, push=True, merge_scope=SCOPE,
                  sh=lambda sub, cmd, nth: _unit_marker() + _cmd(rec, sub, full="green"))
    assert "merge certificate written" in r.log, r.log
    greens = [x for x in fake.records if x[2] == "green"]
    assert len(greens) == 1, (fake.records, r.log)
    tree, evidence, _v, kw = greens[0]
    assert evidence and "\nselect=" not in evidence
    assert kw["writer"] == "train" and kw["ref"] == "main" and isinstance(kw["started"], float)
    assert kw["head"] == _git(r.out, "rev-parse", "HEAD").stdout.strip()


def test_a_selected_green_or_a_train_without_push_records_nothing(render, tmp_path, monkeypatch):
    rec = tmp_path / "rec"
    fake = Fake(trees=("one",))
    install = fake.install(monkeypatch)

    def on_train(train, out):
        install(train, out)
        _fake_push(train, monkeypatch)
    _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=on_train, push=True,
              sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green", board="green"))
    assert fake.records == []
    fake2 = Fake(trees=())
    _aborting(render, tmp_path / "nopush", monkeypatch, n=1, cfg=CFG, on_train=fake2.install(monkeypatch),
              sh=lambda sub, cmd, nth: _cmd(tmp_path / "rec2", sub, full="green"))
    assert fake2.records == []


def test_a_retry_green_or_a_failed_push_records_nothing(render, tmp_path, monkeypatch):
    rec = tmp_path / "rec"
    fake = Fake(trees=())
    install = fake.install(monkeypatch)

    def on_train(train, out):
        install(train, out)
        _fake_push(train, monkeypatch, fail=True)
    _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=on_train, push=True, merge_scope=SCOPE,
              sh=lambda sub, cmd, nth: _unit_marker() + _cmd(rec, sub, full="green"))
    assert fake.records == []
    fake2 = Fake(trees=())
    install2 = fake2.install(monkeypatch)

    def on_train2(train, out):
        install2(train, out)
        _fake_push(train, monkeypatch)
    _aborting(render, tmp_path / "retry", monkeypatch, n=1, cfg=CFG, on_train=on_train2, push=True,
              retry="true", sh=lambda sub, cmd, nth: cmd if cmd == "true" else
              _cmd(tmp_path / "rec2", sub, full="red" if nth == 1 else "green"))
    assert [x for x in fake2.records if x[2] == "green"] == []


def test_a_refused_record_is_logged_not_an_error(render, tmp_path, monkeypatch):
    rec = tmp_path / "rec"
    fake = Fake(trees=(), record=False)
    install = fake.install(monkeypatch)

    def on_train(train, out):
        install(train, out)
        _fake_push(train, monkeypatch)
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=on_train, push=True, merge_scope=SCOPE,
                  sh=lambda sub, cmd, nth: _unit_marker() + _cmd(rec, sub, full="green"))
    assert "full-run record (green) refused" in r.log, r.log
    assert r.rc == 0, (r.rc, r.err)


def test_the_train_config_keys_include_the_selection_keys(render, tmp_path):
    from test_train import _load_train
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    train = _load_train(out)
    import testing_config
    assert set(getattr(testing_config, "SELECTION_KEYS", ())) <= set(train.train_config_keys())
    assert set(train.TRAIN_CONFIG_KEYS) <= set(train.train_config_keys())


def test_a_changed_selection_key_is_refused_like_merge_suite(render, tmp_path, capsys):
    """AC-3: both committed policies parse and only train_select drifts."""
    import testing_config
    from test_train import _base_moves_config, _branch, _load_train, _no_trace_of_a_departure, _repo

    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    old = {**CFG, "merge_suite": "true"}
    newer = {**old, "train_select": {**POLICY, "full_paths": ["docs/**"]}}
    (out / "docs/process/testing.local.json").write_text(json.dumps(old))
    _repo(out)
    _branch(out, "alpha", {"src/a.py": "a\n"})
    remote = _base_moves_config(out, tmp_path, newer)
    train = _load_train(out)
    assert testing_config.config_at(out, "HEAD") == testing_config.parse(old)
    assert testing_config.config_at(out, remote) == testing_config.parse(newer)
    capsys.readouterr()
    rc = train.main(["run", "--force", "--root", str(out)])
    said = capsys.readouterr()
    assert rc == 2 and "testing config differs from" in said.err and "(train_select)" in said.err, said.out + said.err
    _no_trace_of_a_departure(out)


def test_the_selection_keys_join_the_compared_keys(render, tmp_path, monkeypatch):
    """I-5 (Neon cr1-3): with S's `SELECTION_KEYS`, a differing `train_select` is drift."""
    from test_train import _load_train
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    train = _load_train(out)
    import testing_config
    monkeypatch.setattr(testing_config, "SELECTION_KEYS", ("train_select",), raising=False)
    assert train.train_config_keys()[-1] == "train_select"
    sides = {"ours": {"merge_suite": "s"}, "theirs": {"merge_suite": "s", "train_select": {"full_paths": []}}}
    monkeypatch.setattr(testing_config, "config_at", lambda root, ref: sides[ref])
    assert train._config_drift(out, "ours", "theirs") == (["train_select"], None)


# --- the paths Neon cr1-1 named untested ------------------------------------------------------

def test_a_full_certificate_satisfies_a_selected_tree(render, tmp_path, monkeypatch):
    """LQ2: a full certificate of the board tree is green for its Selection — nothing runs,
    and a hit records no full run (it is no run of this train)."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("one",))
    install = fake.install(monkeypatch)

    def on_train(train, out):
        install(train, out)
        _fake_push(train, monkeypatch)
        real = train.certificate.find

        def find(root, kinds, evidence, **k):
            ev = evidence.get("merge", "")
            if "select" not in ev and ev != "sel-evidence":
                return {"kind": "merge", "tree": "t", "writer": "train", "time": 1.0, "evidence": ev}
            return real(root, kinds, evidence, **k)
        monkeypatch.setattr(train.certificate, "find", find)
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=on_train, push=True,
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="red", board="red"))
    assert _runs(rec) == [] and fake.calls == ["one"], (_runs(rec), r.log)
    assert "— not run again" in r.log and "(selection)" not in r.log, r.log
    assert fake.records == []


def test_a_selection_certificate_hit_is_green_and_records_nothing(render, tmp_path, monkeypatch):
    rec = tmp_path / "rec"
    fake = Fake(trees=("one",))
    install = fake.install(monkeypatch)

    def on_train(train, out):
        install(train, out)
        _fake_push(train, monkeypatch)
        real = train.certificate.find

        def find(root, kinds, evidence, **k):
            if evidence.get("merge") == "sel-evidence":
                return {"kind": "merge", "tree": "t", "writer": "train", "time": 1.0, "evidence": "sel-evidence"}
            return real(root, kinds, evidence, **k)
        monkeypatch.setattr(train.certificate, "find", find)
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=on_train, push=True,
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="red", board="red"))
    assert _runs(rec) == [], (_runs(rec), r.log)
    assert "(selected tests only) — not run again" in r.log, r.log
    assert fake.records == []


_PLUGIN_RED = 'echo \'Error importing plugin "pytest_heal": x\'; exit 1'
ENTRY = {"stage": "unit", "rootdir": ".", "lastfailed": None, "stack": None, "lane": None, "narrow": True}


def test_a_plugin_unloaded_rerun_keeps_the_selection(render, tmp_path, monkeypatch):
    """Neon r2-5 / cr1-1: the run once more without the plugin is the same Selection."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("one",))

    def sh(sub, cmd, nth):
        log = f'echo "{len(sub)}:${{{SELECT}:-full}}" >> {rec}; '
        return log + _PLUGIN_RED if nth == 1 else _cmd(rec, sub, full="red", board="green")
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, red_ids=[ENTRY], on_train=fake.install(monkeypatch),
                  sh=sh)
    assert "cannot load in this suite" in r.log, r.log
    assert _runs(rec) == ["1:board", "1:board"], (_runs(rec), r.log)
    assert [c["sel"].reason for c in r.certs] == ["fake: 1 target"], r.certs


def test_a_plugin_unloaded_rebound_base_stays_rebound_and_never_certifies(render, tmp_path, monkeypatch):
    rec = tmp_path / "rec"
    fake = Fake(trees=("both",))
    seen: list[int] = []

    def sh(sub, cmd, nth):
        if not sub and not seen:
            seen.append(nth)
            return f'echo "0:${{{SELECT}:-full}}" >> {rec}; ' + _PLUGIN_RED
        return _cmd(rec, sub, full="red", board="red", rebound="green" if not sub else "red")
    r = _aborting(render, tmp_path, monkeypatch, n=2, cfg=CFG, red_ids=[ENTRY], on_train=fake.install(monkeypatch),
                  sh=sh)
    assert "cannot load in this suite" in r.log, r.log
    # round 1's base: the plugin run and its repeat, both rebound (a later full round runs its own)
    assert [x for x in _runs(rec) if x.startswith("0:")][:2] == ["0:rebound", "0:rebound"], (_runs(rec), r.log)
    assert all(c["sel"] is not None and c["sel"].reason != "rebound" for c in r.certs), r.certs


def test_a_selection_that_cannot_rebind_stops_the_train(render, tmp_path, monkeypatch):
    rec = tmp_path / "rec"
    fake = Fake(trees=("both",))
    monkeypatch.setattr(FakeSel, "rebind", lambda self, wt, cfg: (_ for _ in ()).throw(OSError("no tree")))
    r = _aborting(render, tmp_path, monkeypatch, n=2, cfg=CFG, on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green", board="red"))
    assert r.raised is not None and "cannot be rebound" in str(r.raised), (r.raised, r.log)
    assert ("blocked", "b1") not in r.written and ("blocked", "b2") not in r.written


# --- code review round 1: the red record, rebound lookups, the tree's certificate_env ---------

def test_a_base_red_on_the_repeat_of_an_abort_records_red(render, tmp_path, monkeypatch):
    """Refute cr1-1 / Neon cr1-2: the base's run aborts, its repeat (`retry_abort`) is red —
    main is red, the record says so, with the run's evidence, the ref and its start."""
    rec = tmp_path / "rec"
    fake = Fake(trees=())
    base_runs: list[int] = []

    def sh(sub, cmd, nth):
        if sub:
            return _cmd(rec, sub, full="red")
        base_runs.append(nth)
        return "abort" if len(base_runs) == 1 else _cmd(rec, sub, full="red")
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=fake.install(monkeypatch), sh=sh)
    assert r.measure["rounds"][-1]["red_path"] == "base-red", r.log
    assert len(base_runs) == 2, r.log
    assert [x[2] for x in fake.records] == ["red"], (fake.records, r.log)
    tree, evidence, _v, kw = fake.records[0]
    assert tree and evidence and kw["ref"] == "main" and isinstance(kw["started"], float), fake.records


def test_a_dirty_base_red_still_records_red(render, tmp_path, monkeypatch):
    """Refute cr1-1: a red verdict needs no clean tree — only a certificate does."""
    rec = tmp_path / "rec"
    fake = Fake(trees=())
    install = fake.install(monkeypatch)

    def on_train(train, out):
        install(train, out)
        real = train.certificate.clean_tree_problem
        monkeypatch.setattr(train.certificate, "clean_tree_problem",
                            lambda wt: "an untracked file" if _tree_of(Path(wt)) == "main" else real(wt))
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=on_train,
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="red"))
    assert r.measure["rounds"][-1]["red_path"] == "base-red", r.log
    assert [x[2] for x in fake.records] == ["red"], (fake.records, r.log)


def test_a_rebound_base_runs_even_with_a_full_certificate(render, tmp_path, monkeypatch):
    """Neon cr1-4 (R14): a rebound base never reads a certificate — else the `lo == 1` guard
    reads the same certificate again and blames the first passenger on a red main."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("one",))
    install = fake.install(monkeypatch)

    def on_train(train, out):
        install(train, out)
        real = train.certificate.find

        def find(root, kinds, evidence, **k):
            if _tree_of(Path(root)) == "main" and "select" not in evidence.get("merge", ""):
                return {"kind": "merge", "tree": "t", "writer": "train", "time": 1.0, "evidence": "x"}
            return real(root, kinds, evidence, **k)
        monkeypatch.setattr(train.certificate, "find", find)
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=on_train,
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green", board="red", rebound="red"))
    assert "0:rebound" in _runs(rec), (_runs(rec), r.log)
    assert r.measure["rounds"][-1]["red_path"] == "base-red", r.log
    assert ("blocked", "b1") not in r.written


def test_a_passenger_adding_a_certificate_env_name_gets_no_certificate(render, tmp_path, monkeypatch):
    """Refute cr1-2: the tree lists `SKIP_SLOW`, the train's shell has it set — the train's own
    config does not list it, yet the run certifies nothing (all four certify sites share
    `_certify_merge`)."""
    rec = tmp_path / "rec"
    monkeypatch.setenv("SKIP_SLOW", "1")
    fake = Fake(trees=())
    install = fake.install(monkeypatch)

    def on_train(train, out):
        install(train, out)
        import testing_config
        real = testing_config.config_at
        monkeypatch.setattr(testing_config, "config_at", lambda root, ref: {"certificate_env": ["SKIP_SLOW"]}
                            if ref == "HEAD" and _tree_of(Path(root)) == "one" else real(root, ref))
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=on_train,
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green"))
    assert "SKIP_SLOW" in r.log and "merge certificate written" not in r.log, r.log


# --- code review round 2 -----------------------------------------------------------------------

def test_a_base_red_before_its_stages_records_the_predicted_scope(render, tmp_path, monkeypatch):
    """Neon cr2-2: `merge_scope` set and the base red before it wrote `stages` — the run's own
    evidence is unknown, the red record carries the predicted one (never None)."""
    rec = tmp_path / "rec"
    fake = Fake(trees=())
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=fake.install(monkeypatch),
                  merge_scope=["echo", "unit"], sh=lambda sub, cmd, nth: _cmd(rec, sub, full="red"))
    assert r.measure["rounds"][-1]["red_path"] == "base-red", r.log
    assert [x[2] for x in fake.records] == ["red"], (fake.records, r.log)
    assert fake.records[0][1] == "s\nscope=unit", fake.records


def test_a_selection_that_rebinds_to_none_stops_the_train(render, tmp_path, monkeypatch):
    """Neon cr2-3: `rebind` giving None is no full, certifying probe in a Selection round."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("both",))
    monkeypatch.setattr(FakeSel, "rebind", lambda self, wt, cfg: None)
    r = _aborting(render, tmp_path, monkeypatch, n=2, cfg=CFG, on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green", board="red"))
    assert r.raised is not None and "gave none when rebound" in str(r.raised), (r.raised, r.log)
    assert [x for x in _runs(rec) if not x.endswith(":board")] == [], _runs(rec)


def test_an_unreadable_tree_config_certifies_nothing(render, tmp_path, monkeypatch):
    """Neon cr2-5 (refute cr1-2): the tree's `certificate_env` is unknown — no certificate."""
    rec = tmp_path / "rec"
    fake = Fake(trees=())
    install = fake.install(monkeypatch)

    def on_train(train, out):
        install(train, out)
        import testing_config
        real = testing_config.config_at
        monkeypatch.setattr(testing_config, "config_at", lambda root, ref: None
                            if ref == "HEAD" and _tree_of(Path(root)) == "one" else real(root, ref))
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=on_train,
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green"))
    assert "the tree's testing config cannot be read — no merge certificate" in r.log, r.log
    assert "merge certificate written" not in r.log


def test_the_selection_guard_still_runs_the_rebound_base(render, tmp_path, monkeypatch):
    rec = tmp_path / "rec"
    fake = Fake(trees=("one",))
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, seen=True, on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green", rebound="green"))
    assert [run for run in _runs(rec) if run.startswith("0:")] == ["0:rebound"], r.log
    assert "running the base (selection)" in r.log
    assert ("blocked", "b1") in r.written
    assert r.certs == [] and fake.records == []


def test_a_selection_guard_behind_a_quiet_prefix_stops_on_an_undefined_rebound_base(render, tmp_path, monkeypatch):
    """H-e: memo-backed base, a quiet [b1] at lo > 1, the rebound base reads undefined."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("both",))
    install = fake.install(monkeypatch)
    certified = []

    def on_train(train, out):
        install(train, out)
        import quiet
        real = quiet.classify
        monkeypatch.setattr(quiet, "classify", lambda wt, paths: {p: quiet.BOOKKEEPING_CLASS for p in paths}
                            if _tree_of(Path(wt)) == "one" else real(wt, paths))
        real_certify = train._certify_merge
        monkeypatch.setattr(train, "_certify_merge",
                            lambda wt, *a, **k: certified.append(_tree_of(Path(wt))) or real_certify(wt, *a, **k))

    def sh(sub, cmd, nth):
        if not sub:  # the base check is the memo's: the only base run is the guard's, rebound
            return "nosuch-suite-command-xyz"  # exit 127 on the suite's own word: undefined
        return f'echo "{len(sub)}:${{{SELECT}:-full}}" >> {rec}; exit 1'
    r = _aborting(render, tmp_path, monkeypatch, n=2, cfg=CFG, seen=True, on_train=on_train, sh=sh)
    assert isinstance(r.raised, r.train.EnvironmentRed), (r.raised, _runs(rec), r.log)
    assert r.written == [] and fake.records == [] and "main" not in certified, (r.written, fake.records, certified)
    assert [sub for sub, _c in r.calls].count(()) == 1, r.calls
    assert "running the base (selection)" in r.log, r.log


def _no_reuse(install, monkeypatch):
    def on_train(train, out):
        install(train, out)
        real = train._suite_key
        monkeypatch.setattr(train, "_suite_key", lambda wt, *a: real(wt, *a) if _tree_of(Path(wt)) == "main"
                            else None)
        monkeypatch.setattr(train, "_certify_merge", lambda *a, **k: (False, None))
    return on_train


def test_a_selection_drop_after_a_real_green_prefix_is_reported(render, tmp_path, monkeypatch):
    """AC-20: b3 follows a real green Selection run; the next guard reads undefined."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("both", "three"))
    bases = []

    def sh(sub, cmd, nth):
        if not sub:
            bases.append(nth)
            return "nosuch-suite-command-xyz"
        if len(sub) == 2 and not any(r.startswith("2:") for r in _runs(rec)):
            return _cmd(rec, sub, full="green", rebound="green")  # round 1's probe [b1, b2]
        return _cmd(rec, sub, full="red", board="red", rebound="red")
    r = _aborting(render, tmp_path, monkeypatch, n=3, cfg=CFG, seen=True,
                  on_train=_no_reuse(fake.install(monkeypatch), monkeypatch), sh=sh)
    assert isinstance(r.raised, r.train.EnvironmentRed), (r.raised, _runs(rec), r.log)
    assert len(bases) == 1, bases
    assert r.written == [("blocked", "b3")], (r.written, r.log)
    first = r.measure["rounds"][0]
    assert first["red_path"] == "dropped:b3", r.log
    assert first["offender"] == {"rule": "bisect", "candidate": "b3"}, r.log


def test_a_drop_after_a_green_selection_guard_is_reported(render, tmp_path, monkeypatch):
    """AC-21: b3 follows a real green prefix, b1 a green Selection guard.
    The next full guard reads undefined. Both earlier drops are confirmed."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("both",))
    bases = []

    def sh(sub, cmd, nth):
        if len(sub) == 3:
            return _cmd(rec, sub, full="red")
        if len(sub) == 2:
            return _cmd(rec, sub, full="green", board="red")
        if len(sub) == 1:
            return _cmd(rec, sub, full="red", rebound="red")
        bases.append(nth)
        return _cmd(rec, sub, full="green", rebound="green") if len(bases) == 1 else "nosuch-suite-command-xyz"
    r = _aborting(render, tmp_path, monkeypatch, n=3, cfg=CFG, seen=True,
                  on_train=_no_reuse(fake.install(monkeypatch), monkeypatch), sh=sh)
    assert isinstance(r.raised, r.train.EnvironmentRed), (r.raised, _runs(rec), r.log)
    assert "running the base (selection)" in r.log, r.log
    assert r.written == [("blocked", "b3"), ("blocked", "b1")], (r.written, r.log)
    for rnd, branch in zip(r.measure["rounds"][:2], ("b3", "b1"), strict=True):
        assert rnd["red_path"] == f"dropped:{branch}", r.log
        assert rnd["offender"] == {"rule": "bisect", "candidate": branch}, r.log


def test_green_here_does_not_inherit_the_proposed_selection(render, tmp_path, monkeypatch, capsys):
    fake = Fake(trees=("one",))
    install = fake.install(monkeypatch)

    def on_train(train, out):
        install(train, out)
        _fake_push(train, monkeypatch)
        # The in-process harness uses the root as its synthetic staging tree.
        monkeypatch.setattr(train, "_own_train_path", lambda *args: True)
        monkeypatch.setattr(train, "_clear_worktree", lambda *args: True)
        # Keep the identical earlier board tree in this test's local memo.
        monkeypatch.setattr(train.certificate, "find", lambda *args, **kwargs: None)

    r = _aborting(render, tmp_path, monkeypatch, n=2, cfg=CFG, on_train=on_train, push=True, via_run=True,
                  sh=lambda sub, cmd, nth: "red" if len(sub) == 2 else "green")
    output = capsys.readouterr().out
    assert "suite green earlier in this train" in r.log, r.log
    assert "one" in fake.calls
    assert "train judged selected tests only" not in output
    assert "selected" not in r.phases
