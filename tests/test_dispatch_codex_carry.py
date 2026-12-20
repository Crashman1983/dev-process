"""Stream K3 of the one-runner release, effort part: armed `autopilot.codex_isolation`, every
supervised Codex phase runs with an explicit effort the project chose — never one the
user's own Codex configuration sets, and (AC-7, through the codex launcher) the user's
config is ignored. Flags off, the argv is the base's. (K2, the carry, is cut.)"""
import ast
import json
from pathlib import Path

import pytest

from test_dispatch_codex import PASS, _start_env, fake_codex, mods as mods, review_repo as review_repo

EFFORT = ["-c", "model_reasoning_effort=medium"]


def _variant(out: Path, binary: Path, *, placeholder: bool) -> None:
    """The Codex variant on the fake CLI; its commands carry `{effort}` or not."""
    p = out / "docs/process/model-policy.codex.json"
    v = json.loads(p.read_text())
    for row in [v["default"], *v["tiers"].values(), *v["classes"].values()]:
        for ph in row:
            row[ph] = "gpt-6-sol"
    effort = " -c model_reasoning_effort={effort}" if placeholder else ""
    v["command"] = f"{binary} exec --model {{model}} --sandbox workspace-write{effort} {{prompt}}"
    v["phases"]["review"]["command"] = f"{binary} exec --model {{model}} --sandbox read-only{effort} {{prompt}}"
    p.write_text(json.dumps(v))


def _argv(said: str) -> list[str]:
    """The argv a dry run would start."""
    lines = said.splitlines()
    at = next(i for i, ln in enumerate(lines) if ln.startswith("dispatch: would start"))
    return ast.literal_eval(lines[at + 1].strip())


def _dry(d, out, capsys, phase: str, **kw) -> list[str]:
    try:
        rc = d.start(out, issue=7, phase=phase, tier=2, branch="7-x", title=None, dry_run=True, **kw)
    except SystemExit as exc:  # a policy the start cannot read: a red assertion, not an error
        rc = exc
    said = capsys.readouterr()
    assert rc == 0, said.err
    return _argv(said.out)


def _arm(d, out, *, isolation: bool, codex_overlay: dict | None = None) -> None:
    (out / d.LOCAL_POLICY).write_text(json.dumps({"autopilot": {"codex_isolation": isolation}}))
    (out / d.CODEX_LOCAL_POLICY).write_text(json.dumps({"effort_defaults": {}} if codex_overlay is None
                                                       else codex_overlay))


def _effort_of(argv: list[str]) -> str | None:
    pairs = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "-c"]
    return next((p.split("=", 1)[1] for p in pairs if p.startswith("model_reasoning_effort=")), None)


def test_armed_isolation_sets_explicit_effort(mods, tmp_path, monkeypatch, capsys):
    """AC-5"""
    mod, out = mods
    d = mod("dispatch")
    shipped = json.loads((out / "docs/process/model-policy.codex.json").read_text())
    assert "isolated_effort_defaults" not in shipped  # the built-in default: `medium` for every cell
    _variant(out, fake_codex(tmp_path / "bin"), placeholder=True)
    _start_env(d, out, monkeypatch, tmp_path)
    _arm(d, out, isolation=True)
    for phase in ("execute", "brainstorm", "plan", "review"):
        argv = _dry(d, out, capsys, phase, harness="codex")
        assert _effort_of(argv) == "medium", (phase, argv)
        assert argv[-1].startswith("<prompt") and argv[-3:-1] == EFFORT, (phase, argv)
    # an effort the project names still wins over the isolated default
    _arm(d, out, isolation=True, codex_overlay={"effort_defaults": {"execute": "high"}})
    assert _effort_of(_dry(d, out, capsys, "execute", harness="codex")) == "high"
    # armed, a cell with no default anywhere (the key set, the cell left out) is refused,
    # never left to the user's config
    variant = out / "docs/process/model-policy.codex.json"
    v = json.loads(variant.read_text())
    v["isolated_effort_defaults"] = {}
    variant.write_text(json.dumps(v))
    _arm(d, out, isolation=True)
    rc = d.start(out, issue=7, phase="execute", tier=2, branch="7-x", title=None, dry_run=True, harness="codex")
    assert rc == 3 and "codex_isolation" in capsys.readouterr().err
    # the validator judges the key
    assert "codex_isolation" in d.AUTOPILOT_FLAGS
    with pytest.raises(SystemExit):
        d._check_isolated_effort({"isolated_effort_defaults": {"execute": "turbo"}}, "x")
    d._check_isolated_effort({"isolated_effort_defaults": {"execute": "low"}}, "x")


def test_armed_isolation_sets_effort_for_parity_promoted_codex_review(review_repo, tmp_path, monkeypatch, capsys):
    """AC-5: a review cell of the base policy that `autopilot.harness_parity` puts under the
    Codex supervisor takes its effort from the Codex variant's defaults when armed."""
    out, d, _codex = review_repo(PASS)
    binary = tmp_path / "bin" / "codex"
    pol = json.loads((out / "docs/process/model-policy.json").read_text())
    cell = {"model": "gpt-6-sol", "command": f"{binary} exec --model {{model}} --sandbox read-only {{prompt}}"}
    with (out / ".git/info/exclude").open("a") as fh:
        fh.write("\n/docs/process/model-policy.local.json\n/docs/process/model-policy.codex.local.json\n")
    (out / d.CODEX_LOCAL_POLICY).write_text(json.dumps({"effort_defaults": {}}))
    monkeypatch.setattr(d, "route_review", lambda *a, **k: None)

    def review(**flags) -> list[str]:
        (out / d.LOCAL_POLICY).write_text(json.dumps({"tiers": {"2": {**pol["tiers"]["2"], "review": cell}},
                                                      "autopilot": {"harness_parity": True, **flags}}))
        try:
            rc = d.start(out, issue=7, phase="review", tier=2, branch="7-widget", title=None, dry_run=True)
        except SystemExit as exc:
            rc = exc
        said = capsys.readouterr()
        assert rc == 0, said.err
        assert "UNVERIFIED Codex argv preview" in said.out  # supervised: the parity promotion
        return _argv(said.out)
    base = review()
    assert _effort_of(base) is None  # parity alone: the base's argv, the effort left to the CLI
    armed = review(codex_isolation=True)
    assert _effort_of(armed) == "medium" and armed[-3:-1] == EFFORT, armed
    assert armed[1:3] == ["exec", "--ignore-user-config"], armed  # AC-7: armed, the user config is ignored
    assert [a for a in armed[:-1] if a not in [*EFFORT, "--ignore-user-config"]] == base[:-1]


def test_armed_isolation_passes_effort_with_bare_codex_command(mods, tmp_path, monkeypatch, capsys):
    """AC-6"""
    mod, out = mods
    d, codex = mod("dispatch"), mod("_dispatch_codex")
    binary = fake_codex(tmp_path / "bin")
    _variant(out, binary, placeholder=False)
    _start_env(d, out, monkeypatch, tmp_path)
    _arm(d, out, isolation=True, codex_overlay={"effort_defaults": {"execute": "high"}})
    argv = _dry(d, out, capsys, "execute", harness="codex")
    assert argv[:-1] == [str(binary), "exec", codex.ISOLATION_FLAG, "--model", "gpt-6-sol", "--sandbox",
                         "workspace-write", "-c", "model_reasoning_effort=high"], argv
    # the supervisor's strict shape takes it as it is
    codex.executable([*argv[:-1], "PROMPT"], "gpt-6-sol", "execute", "high", preview=True, isolated=True)
    _arm(d, out, isolation=True)  # no project default: the isolated one
    assert _effort_of(_dry(d, out, capsys, "execute", harness="codex")) == "medium"


def test_flags_off_carry_and_argv_equal_base(mods, tmp_path, monkeypatch, capsys):
    """AC-12: with every flag off the Codex dry-run argv equals the base's — the new
    `isolated_effort_defaults` key is not read — and nothing is carried."""
    mod, out = mods
    d = mod("dispatch")
    binary = fake_codex(tmp_path / "bin")
    _start_env(d, out, monkeypatch, tmp_path)
    for placeholder in (True, False):
        _variant(out, binary, placeholder=placeholder)
        for flags in ({}, {"codex_isolation": False}):
            (out / d.LOCAL_POLICY).write_text(json.dumps({"autopilot": flags}))
            (out / d.CODEX_LOCAL_POLICY).unlink(missing_ok=True)
            write = [str(binary), "exec", "--model", "gpt-6-sol", "--sandbox", "workspace-write"]
            read = [str(binary), "exec", "--model", "gpt-6-sol", "--sandbox", "read-only"]
            # the shipped defaults name review only: execute and brainstorm leave effort to the CLI
            assert _dry(d, out, capsys, "execute", harness="codex")[:-1] == write
            assert _dry(d, out, capsys, "brainstorm", harness="codex")[:-1] == write
            review = _dry(d, out, capsys, "review", harness="codex")[:-1]
            assert review == (read + EFFORT if placeholder else read), review
            (out / d.CODEX_LOCAL_POLICY).write_text(json.dumps({"effort_defaults": {}}))
            assert _dry(d, out, capsys, "review", harness="codex")[:-1] == read
    assert not list(out.rglob("carry.json"))
    # the base rule of the carried harness stands (tests/test_dispatch_harness.py)
    legacy = {"phase": "plan", "harness": "codex"}
    assert d.carried_harness(legacy, "execute") == "codex"
    assert d.carried_harness(legacy, "review") is None
    assert d.carried_harness({**legacy, "phase": "review"}, "execute") is None


def test_armed_isolation_passes_effort_with_prompt_inside_the_last_argument(mods, tmp_path, monkeypatch, capsys):
    """AC-6, code review round 1: `{prompt}` inside the final argument, as the supervisor accepts it."""
    mod, out = mods
    d, codex = mod("dispatch"), mod("_dispatch_codex")
    binary = fake_codex(tmp_path / "bin")
    _variant(out, binary, placeholder=False)
    p = out / "docs/process/model-policy.codex.json"
    v = json.loads(p.read_text())
    v["command"] = f"{binary} exec --model {{model}} --sandbox workspace-write 'Project header {{prompt}}'"
    p.write_text(json.dumps(v))
    _start_env(d, out, monkeypatch, tmp_path)
    _arm(d, out, isolation=True)
    rc = d.start(out, issue=7, phase="execute", tier=2, branch="7-x", title=None, dry_run=True, harness="codex")
    said = capsys.readouterr()
    assert rc == 0, said.err
    argv = d.build_argv(d.load_policy(out, harness="codex"), "gpt-6-sol", "P", "7-x", 7, "execute", "medium",
                        d.isolated_command(v["command"]))
    assert argv == [str(binary), "exec", "--model", "gpt-6-sol", "--sandbox", "workspace-write",
                    "-c", "model_reasoning_effort=medium", "Project header P"], argv
    codex.executable(argv, "gpt-6-sol", "execute", "medium", preview=True)


def test_armed_isolation_ignores_user_config_in_every_supervised_phase(mods, tmp_path, monkeypatch, capsys):
    """AC-7: armed, every supervised Codex argv — reviews included — carries
    `--ignore-user-config` right after `exec`, and `executable` accepts it there only; the
    probe never carries it (`codex app-server` refuses it: a recorded narrowing). Off, no flag."""
    mod, out = mods
    d, codex = mod("dispatch"), mod("_dispatch_codex")
    _variant(out, fake_codex(tmp_path / "bin"), placeholder=True)
    _start_env(d, out, monkeypatch, tmp_path)
    for armed in (False, True):
        _arm(d, out, isolation=armed)
        for phase in ("execute", "brainstorm", "plan", "review"):
            argv = _dry(d, out, capsys, phase, harness="codex")
            if not armed:
                assert codex.ISOLATION_FLAG not in argv, (phase, argv)
                continue
            assert argv[1:3] == ["exec", codex.ISOLATION_FLAG] and argv.count(codex.ISOLATION_FLAG) == 1, argv
            shaped = [*argv[:-1], "P"]
            codex.executable(shaped, "gpt-6-sol", phase, "medium", preview=True, isolated=True)
            with pytest.raises(ValueError):  # one fixed place: anywhere else is refused
                codex.executable([*shaped[:1], *shaped[3:-1], codex.ISOLATION_FLAG, "P"], "gpt-6-sol", phase,
                                 "medium", preview=True, isolated=True)
