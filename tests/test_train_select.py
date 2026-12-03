"""v2.120 T5: the train's S wiring — the board tree runs `test_select.train_selection`'s
Selection (its `env` passed as `extra`), the base check and the probes run it rebound, a
Selection's verdict on the base stays in its round, and the full-run record is written
after a whole-suite green push and after a suite-red full base check.

S's module is not imported from its branch: a fake `train_selection` / `record_full_run`
is installed on whatever `test_select` the train imports (the API of S's plan doc)."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

from test_train import _aborting, _git

SELECT = "PROCESS_TEST_SELECT"
CFG = {"merge_suite": "s", "train_select": {}}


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

            def train_selection(root, wt, base, cfg, *, log=None):
                tree = _tree_of(Path(wt))
                self.calls.append(tree)
                self.order.append("select")
                if tree not in self.trees:
                    (log or print)("selection: off — fake says full; the full suite runs")
                    return None
                return FakeSel({"unit": ["t"]}, {SELECT: "board"}, self.evidence)

            def record_full_run(root, tree, evidence, verdict, **kw):
                self.records.append((tree, evidence, verdict, kw))
                return self.record
            monkeypatch.setattr(test_select, "train_selection", train_selection, raising=False)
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


def test_a_train_without_train_select_never_asks(render, tmp_path, monkeypatch):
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
    assert "merge certificate written (selection)" in r.log, r.log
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
    `train_selection` runs once per combined tree, never for the base or a probe."""
    rec = tmp_path / "rec"
    fake = Fake(trees=("both",))
    r = _aborting(render, tmp_path, monkeypatch, n=2, cfg=CFG, on_train=fake.install(monkeypatch),
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green", board="red",
                                                rebound="green" if len(sub) == 0 else "red"))
    runs = _runs(rec)
    assert runs[:2] == ["2:board", "2:board"], (runs, r.log)  # the first run and its retry
    assert "0:rebound" in runs and "1:rebound" in runs, runs
    assert fake.calls.count("both") == 1 and "main" not in fake.calls, fake.calls
    assert r.measure["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "b1"}
    assert all(c["sel"].reason != "rebound" for c in r.certs if c.get("sel") is not None), r.certs
    assert "merge certificate written (selection)" not in r.log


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
    assert [(v, e, kw.get("writer")) for _t, e, v, kw in fake.records] == [("red", None, "train")], fake.records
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
        return real(cwd, *args, **kw)
    monkeypatch.setattr(train, "_git", git)
    monkeypatch.setattr(train, "_train_worktree", lambda root: root)


def test_a_full_certified_green_train_records_the_full_run_after_the_push(render, tmp_path, monkeypatch):
    """L-5: a pushed tree whose whole suite ran green in this train, certified — the green
    record, with the pushed head, the integration ref, the run's start and writer `train`."""
    rec = tmp_path / "rec"
    fake = Fake(trees=())
    install = fake.install(monkeypatch)

    def on_train(train, out):
        install(train, out)
        _fake_push(train, monkeypatch)
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=on_train, push=True,
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green"))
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
    _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=on_train, push=True,
              sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green"))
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
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=CFG, on_train=on_train, push=True,
                  sh=lambda sub, cmd, nth: _cmd(rec, sub, full="green"))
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
    """I-5 / LQ1: a base whose `train_select` differs from the checkout's refuses like
    `merge_suite` (rc 2, nothing boarded). Runs once S's `SELECTION_KEYS` is merged."""
    import json

    import pytest
    from test_train import _base_moves_config, _branch, _load_train, _no_trace_of_a_departure, _repo
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    (out / "docs/process/testing.local.json").write_text(json.dumps({"merge_suite": "true"}))
    _repo(out)
    _branch(out, "alpha", {"src/a.py": "a\n"})
    _base_moves_config(out, tmp_path, {"merge_suite": "true", "train_select": {"max_age_hours": 30}})
    train = _load_train(out)
    import testing_config
    if "train_select" not in getattr(testing_config, "SELECTION_KEYS", ()):
        pytest.skip("S's SELECTION_KEYS is not merged here")
    capsys.readouterr()
    rc = train.main(["run", "--force", "--root", str(out)])
    said = capsys.readouterr()
    assert rc == 2 and "train_select" in said.err, said.out + said.err
    _no_trace_of_a_departure(out)
