"""v2.135 B4 — invariant I4 (receipts and touched tests) through the real entry points.

I4: no reusable green (stamp, memo, certificate, publish proof) unless every failure of
that run is positively attributed, no touched-file failure healed, and reuse sees the
same attribution inputs, including the comparison range.

Flags (`docs/process/testing.local.json`): `checks.receipt_binding` and
`train.touched_never_heal`, both off by default. Where the base breaks I4 the flags-off
case is a strict xfail: it documents the break and pins that flags off still decide as
the base does. Trees and suites are real. Plan: docs/analysis/2026-12-17-autopilot.md
(Method from round 4, U6, U7.2; AC-14, AC-15). Spike S3 wrote the first cases.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

PROC = Path(__file__).resolve().parents[1] / "template/scripts/process"
# `receipts` is pure: appended last, so a rendered project's scripts (inserted first) still win
sys.path.append(str(PROC))

ARMED = {"checks": {"receipt_binding": True}, "train": {"touched_never_heal": True}}
BINDING_ONLY = {"checks": {"receipt_binding": True}}


def _off_breaks(why: str, armed=None):
    return [pytest.param(None, marks=pytest.mark.xfail(strict=True, reason=f"base breaks I4: {why}"), id="off"),
            pytest.param(armed or ARMED, id="armed")]


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


def _commit_repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@t"), ("user.name", "t"), ("commit.gpgsign", "false")):
        _git(root, "config", k, v)
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    return root


# --- the configuration: three flags, off by default, unchanged parse when absent ---------

def test_the_receipt_flags_parse_only_when_set():
    import testing_config
    base = testing_config.parse({})
    assert "checks" not in base and "train" not in base
    got = testing_config.parse({"checks": {"receipt_binding": True, "reuse_gates": False},
                                "train": {"touched_never_heal": True}})
    assert got["checks"] == {"receipt_binding": True, "reuse_gates": False}
    assert got["train"] == {"adaptive": False, "max_aboard": 4, "touched_never_heal": True}
    # A4's block keeps its parsed form when the new flag is absent (the push stamp's hash)
    assert testing_config.parse({"train": {"adaptive": True}})["train"] == {"adaptive": True, "max_aboard": 4}
    for bad in ({"checks": {"receipt_binding": 1}}, {"checks": {"quarantine": True}}, {"checks": []},
                {"train": {"touched_never_heal": "yes"}}, {"train": {"quarantine": True}}):
        with pytest.raises(testing_config.ConfigError):
            testing_config.parse(bad)


# --- the one predicate ---------------------------------------------------------------------

def test_the_predicate_binds_heal_policy_and_the_range_of_a_healed_run():
    import receipts
    rng = frozenset({"src/b.py"})
    clean = {"attribution": receipts.attribution(rng)}
    healed = {"retried": ["t/test_f.py::test_x"], "attribution": receipts.attribution(rng, ["t/test_f.py::test_x"])}
    assert healed["attribution"]["healed"] == ["t/test_f.py::test_x"]
    assert not receipts.reusable({}, receipts.reader_of(rng))[0]  # no attribution: written before
    assert not receipts.reusable({"attribution": {**clean["attribution"], "heal_policy": 0}}, None)[0]
    # a first-run-clean receipt had nothing to attribute: its range is not compared
    for other in (rng, frozenset(), None):
        assert receipts.reusable(clean, receipts.reader_of(other))[0]
    assert receipts.reusable(clean, None)[0]
    # a healed one hits only under the same touched set
    assert receipts.reusable(healed, receipts.reader_of(rng))[0]
    for other in (frozenset(), rng | {"t/test_f.py"}, None):
        assert not receipts.reusable(healed, receipts.reader_of(other))[0], other
    assert not receipts.reusable(healed, None)[0]  # a reader without a range is bound
    # the writer refuses a reusable receipt for a touched or unknown healed id
    assert receipts.attribution(rng | {"t/test_f.py"}, ["t/test_f.py::test_x"]) is None
    assert receipts.attribution(rng, ["noid"]) is None
    assert receipts.attribution(None, ["t/test_f.py::test_x"]) is None  # range unreadable


def test_ids_resolve_against_their_session_rootdir(tmp_path):
    import receipts
    flaky = "tests_app/test_flaky.py::test_flaky"
    assert receipts.classify([flaky, "noid"], frozenset({"tests_app/test_flaky.py"})) == ([flaky], ["noid"])
    assert receipts.classify([flaky], frozenset({"src/b.py"})) == ([], [])
    assert receipts.classify([flaky], None) == ([], [flaky])  # range unreadable: unknown, not touched
    assert receipts.id_path("t.py::x", root=tmp_path, rootkey=str(tmp_path / "sub")) == "sub/t.py"
    assert receipts.id_path("t.py::x", root=tmp_path, rootkey=["clone", "", "pkg"]) == "pkg/t.py"
    assert receipts.id_path("t.py::x", root=tmp_path, rootkey=None) is None  # no rootdir: unnamed
    assert receipts.id_path("../t.py::x", root=None, rootkey=None) is None


# --- a reader that passes no range is bound (`certificate.find` reads the flag) ------------

def _certificate_store(tmp_path, flags):
    import certificate
    import receipts
    cfg = {"stacks": {}} | (flags or {})
    root = _commit_repo(tmp_path / "r", {"a.py": "a = 1\n", "docs/process/testing.local.json": json.dumps(cfg)})
    rng = frozenset({"a.py"})
    ok, why = certificate.write(root, "push", "pytest -q", before_tree=certificate.evidence_tree(root),
                                writer="test", retried=["t.py::x"],
                                attribution=receipts.attribution(rng, ["t.py::x"]))
    assert ok, why
    return certificate, root, rng


@pytest.mark.parametrize("flags", _off_breaks("a reader without a range reuses a healed certificate",
                                              BINDING_ONLY))
def test_a_reader_without_a_range_is_bound(tmp_path, flags):
    import receipts
    certificate, root, rng = _certificate_store(tmp_path, flags)
    # every caller that names no range: attest, the selection readers, an old caller
    assert certificate.find(root, ("push",), {"push": "pytest -q"}) is None
    # the reader with the receipt's own range still hits
    assert certificate.find(root, ("push",), {"push": "pytest -q"}, reader=receipts.reader_of(rng)) is not None


def test_an_unreadable_config_binds(tmp_path):
    certificate, root, _rng = _certificate_store(tmp_path, None)
    (root / "docs/process/testing.local.json").write_text("{not json")
    assert certificate.find(root, ("push",), {"push": "pytest -q"}) is None


# --- the healed signal of `test_select.run` (U6.1; the slice B3 reads) ---------------------

def _select_repo(tmp_path, monkeypatch):
    from test_test_select import BACKEND, _flaky_stack, _sel_module
    files = {rel: "x = 1\n" for rel in ("backend/src/app/api/util.py", "backend/tests/api/test_api.py")}
    files["docs/process/testing.local.json"] = json.dumps({"stacks": {"backend": BACKEND}})
    root = _commit_repo(tmp_path / "r", files)
    _git(root, "checkout", "-q", "-b", "feature")
    env = _flaky_stack(root, tmp_path)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(root)
    s = _sel_module()
    import testing_config
    return root, s, testing_config.load(root), env


def test_the_healed_signal_names_a_heal_and_keeps_the_exit_code(tmp_path, monkeypatch):
    root, s, cfg, env = _select_repo(tmp_path, monkeypatch)
    changed = s.changed_paths(root, None)
    rc = s.run(root, cfg, changed, "branch", certify=False, touched_range=changed)
    assert rc == 0 and isinstance(rc, int) and rc.healed is True and rc.rc == 0
    # a first-run green is no heal; a red is never one
    rc = s.run(root, cfg, changed, "branch", certify=False)
    assert rc == 0 and rc.healed is False
    (Path(env["HEAL_STATE"]) / "RED").write_text("x")
    rc = s.run(root, cfg, changed, "branch", certify=False)
    assert rc == 1 and rc.healed is False
