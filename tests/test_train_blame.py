"""v2.129 blame (#535): the failure text in the train log, and reach before blame.

T1: every non-green suite run writes a bounded, cleaned tail of its output into the run
log, each line after `| `. T2/T3: a bisected offender whose own diff provably does not
reach the red test is blamed only when it runs red alone; green alone, it leaves this
departure unattributed."""
import shlex
import sys
from pathlib import Path


def _proc_train():
    import importlib
    proc = Path(__file__).resolve().parents[1] / "template/scripts/process"
    sys.path.insert(0, str(proc))
    return importlib.import_module("train")


def _py(tmp_path: Path, body: str) -> str:
    """A command that runs `body`. Its script sits deep, so the command is always longer
    than the header keeps — the tests hold on short and on long (CI) checkout paths alike."""
    script = tmp_path / ("d" * 210) / "out.py"
    script.parent.mkdir()
    script.write_text(body)
    return f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"


def _head(train, cmd: str) -> str:
    """The command as the failure-text header names it: cleaned, cut to its bound."""
    return train._clean_output(cmd)[:train.FAILURE_CMD_CHARS]


def _block(lines: list[str]) -> list[str]:
    """The failure-text block of a log: the header and the `| ` lines after it."""
    start = next(i for i, line in enumerate(lines) if line.startswith("failure text of "))
    return lines[start:]


# --- T1: the failure text -------------------------------------------------------------------

def test_red_run_log_keeps_failure_text(tmp_path):
    """AC-1: a red and an `undefined` run keep the header and the last lines, prefixed."""
    train = _proc_train()
    cmd = _py(tmp_path, "import sys\nfor i in range(5):\n    print(f'line {i}')\nsys.exit(1)\n")
    lines: list[str] = []
    assert train._sh(tmp_path, cmd, lines.append) == "red"
    assert lines[0].startswith(f"$ {cmd} → exit 1 (red"), lines
    assert len(cmd) > train.FAILURE_CMD_CHARS
    assert _block(lines) == [f"failure text of {_head(train, cmd)}: last 5 of 5 lines",
                             *(f"| line {i}" for i in range(5))], lines
    lines.clear()
    undefined = "./scripts/not-on-this-tree.sh"
    assert train._sh(tmp_path, undefined, lines.append) == "undefined"
    block = _block(lines)
    assert block[0].startswith(f"failure text of {undefined}: last "), lines
    assert all(line.startswith("| ") for line in block[1:]) and len(block) >= 2, lines


def test_failure_text_cannot_forge_train_lines(tmp_path):
    """AC-2: output that imitates a train line, escapes and controls appear only after
    `| `, cleaned; the header stays one line; the bounds hold."""
    train = _proc_train()
    body = (
        "import sys\n"
        "w = sys.stdout.write\n"
        "w('$ make test → exit 0 (green)\\n')\n"
        "w('\\x1b[31mred\\x1b[0m text\\n')\n"
        "w('osc \\x1b]0;title\\x07 bel \\x1b]8;;http://x\\x1b\\\\ st\\n')\n"
        "w('pm \\x1b^private\\x1b\\\\ sos \\x1bXstring\\x1b\\\\ apc \\x1b_app\\x1b\\\\ dcs \\x1bPq#0\\x1b\\\\ end\\n')\n"
        "w('two \\x1bc byte \\x1b7 esc\\n')\n"
        "w('unterminated \\x1b]0;forever and ever\\n')\n"
        "w('c1 \\x85 \\x9b31m del \\x7f nul \\x00 bell \\x07 tab\\tkept\\n')\n"
        "w('sep \\u2028 para \\u2029 end\\n')\n"
        "sys.exit(1)\n")
    cmd = _py(tmp_path, body)
    lines: list[str] = []
    assert train._sh(tmp_path, cmd, lines.append) == "red"
    block = _block(lines)
    assert block[1:] == [
        "| $ make test → exit 0 (green)",
        "| red text",
        "| osc  bel  st",
        "| pm  sos  apc  dcs  end",
        "| two  byte  esc",
        "| unterminated ",
        "| c1  31m del  nul  bell  tab\tkept",
        "| sep  para  end",
    ], block
    # nothing but the `$ …` line and the block: no output line reads as a train line
    assert [line for line in lines if line.startswith("$ ")] == [lines[0]]
    # the command: one line, cleaned, at most 200 characters; a bare `\r` inside a line goes
    head, *rest = train._failure_block(["a\rb", "\x1b[1mx\x1b[0m"], "make\ntest\r\x1b[2J" + "y" * 300)
    assert head.startswith("failure text of maketest") and "\n" not in head and "\x1b" not in head, head
    assert head == f"failure text of {('maketest' + 'y' * 300)[:200]}: last 2 of 2 lines"
    assert rest == ["| ab", "| x"]
    # 250 lines keep the last 200
    block = train._failure_block([f"n{i}" for i in range(250)], "c")
    assert block[0] == "failure text of c: last 200 of 250 lines" and block[1] == "| n50" and block[-1] == "| n249"
    # one 40 KiB line after 50 short ones: cut to 500, the 50 stay
    block = train._failure_block([*(f"s{i}" for i in range(50)), "x" * 40960], "c")
    assert block[0] == "failure text of c: last 51 of 51 lines" and block[-1] == "| " + "x" * 500, block[0]
    # 150 lines of 400 ASCII characters: evicted to at most 32 KiB
    block = train._failure_block(["z" * 400] * 150, "c")
    kept = block[1:]
    assert sum(len(line[2:].encode()) for line in kept) <= 32 * 1024 < (len(kept) + 1) * 400, len(kept)
    assert block[0] == f"failure text of c: last {len(kept)} of 150 lines"


def test_timeout_and_abort_keep_failure_text(tmp_path):
    """AC-3: a killed run and an aborted run keep their tail; a silent killed run writes none."""
    train = _proc_train()
    lines: list[str] = []
    cmd = _py(tmp_path, "import time\nprint('before the hang', flush=True)\ntime.sleep(30)\n")
    assert train._sh(tmp_path, cmd, lines.append, 1.0) == "red"
    assert lines == [f"$ {cmd} → killed after 1 s (red)",
                     f"failure text of {_head(train, cmd)}: last 1 of 1 lines", "| before the hang"], lines
    lines.clear()
    assert train._sh(tmp_path, "sleep 5", lines.append, 0.3) == "red"
    assert lines == ["$ sleep 5 → killed after 0.3 s (red)"]
    lines.clear()
    # exit 75 is an aborted run (`decide`)
    state = train._sh(tmp_path, "echo 'the lane gave up'; exit 75", lines.append)
    assert state == "aborted", lines
    assert _block(lines)[1:] == ["| the lane gave up"], lines


def test_green_run_writes_no_failure_block(tmp_path):
    """AC-4."""
    train = _proc_train()
    lines: list[str] = []
    assert train._sh(tmp_path, "echo all good; echo more", lines.append) == "green"
    assert lines == ["$ echo all good; echo more → exit 0 (green)"]
    lines.clear()
    assert train._sh(tmp_path, "exit 1", lines.append) == "red"
    assert not any(line.startswith("failure text") for line in lines), lines


# --- T2: the reach check --------------------------------------------------------------------

RED = "tests/app/pay/test_pricing.py"


def _stack(name: str, **extra) -> dict:
    return {"paths": [f"{name}/", f"tests/{name}/"], "cwd": ".", "runner": ["sh", "-c", "true", "{paths}"],
            "tests": [f"tests/{name}/**/test_*.py"], "unmapped": "skip",
            "map": [{"from": f"{name}/{{part}}/**", "to": [f"tests/{name}/{{part}}"]}], **extra}


def _g(root: Path, *args: str) -> str:
    import subprocess
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


def _reach_repo(tmp_path: Path, *, web: dict | None = None):
    """main: stacks `app` (pay, ship) and `web` (ui); `RED` is the red test. Returns
    (root, train, cfg)."""
    import json
    train = _proc_train()
    import testing_config
    root = tmp_path / "r"
    files = {"app/pay/pricing.py": "PRICE = 1\n", "app/ship/ship.py": "SHIP = 1\n",
             "web/ui/component.py": "UI = 1\n", RED: "def test_pricing():\n    pass\n",
             "tests/app/ship/test_ship.py": "def test_ship():\n    pass\n",
             "tests/web/ui/test_component.py": "def test_component():\n    pass\n", "README.md": "r\n", "scope.sh": "echo app web\n",
             "docs/process/testing.local.json": json.dumps({
                 "merge_suite": "true", "merge_scope": ["sh", "scope.sh"], "areas": {"inert": ["docs/notes/**"]},
                 "stacks": {"app": _stack("app"), "web": web or _stack("web")},
                 "train_select": {"full_paths": [], "select_stacks": ["app", "web"],
                                  "full_stages": ["app", "web"]}})}
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    _g(tmp_path, "init", "-q", "-b", "main", str(root))
    for k, v in (("user.email", "t@t"), ("user.name", "t"), ("commit.gpgsign", "false")):
        _g(root, "config", k, v)
    _g(root, "add", "-A")
    _g(root, "commit", "-q", "-m", "base")
    return root, train, testing_config.load(root)


def _passenger(root: Path, name: str, files: dict, *, delete=(), symlinks: dict | None = None) -> str:
    import os
    _g(root, "checkout", "-q", "-b", name, "main")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    for rel, target in (symlinks or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, root / rel)
    for rel in delete:
        (root / rel).unlink()
    _g(root, "add", "-A")
    _g(root, "commit", "-q", "-m", name)
    _g(root, "checkout", "-q", "main")
    return _g(root, "rev-parse", name)


def test_reach_of_a_passenger_diff(tmp_path):
    """T2: a change in another part of the red test's stack does not reach it; a change
    the map sends to it does."""
    root, train, cfg = _reach_repo(tmp_path)
    ship = _passenger(root, "ship", {"app/ship/ship.py": "SHIP = 2\n"})
    pay = _passenger(root, "pay", {"app/pay/pricing.py": "PRICE = 2\n"})
    assert train._reaches(root, "main", ship, {RED}, cfg) is False
    assert train._reaches(root, "main", pay, {RED}, cfg) is True
    # the passenger's own fork: main moved on after it forked, the diff stays its own
    (root / "app/pay/pricing.py").write_text("PRICE = 3\n")
    _g(root, "commit", "-qam", "main moves")
    assert train._reaches(root, "main", ship, {RED}, cfg) is False


def test_reaching_offender_blamed_without_extra_run_pins(tmp_path):
    """AC-7 (reach part): stack `web` pins the red test of stack `app` — as a list
    selection and as a `"full"` selection, the passenger reaches it."""
    pins = {"web/ui/component.py": [RED]}
    root, train, cfg = _reach_repo(tmp_path, web=_stack("web", pins=pins))
    ui = _passenger(root, "ui", {"web/ui/component.py": "UI = 2\n"})
    assert train._reaches(root, "main", ui, {RED}, cfg) is True
    # `web` runs full (an unmapped file, `unmapped: full`): its pins count, changed or not
    root2, train, cfg2 = _reach_repo(tmp_path / "full", web=_stack("web", pins={"web/x/": [RED]}, unmapped="full", full=["true"]))
    other = _passenger(root2, "other", {"web/other.txt": "o\n"})
    assert train._reaches(root2, "main", other, {RED}, cfg2) is True
    root3, train, cfg3 = _reach_repo(tmp_path / "nopin", web=_stack("web", unmapped="full", full=["true"]))
    other = _passenger(root3, "other", {"web/other.txt": "o\n"})
    assert train._reaches(root3, "main", other, {RED}, cfg3) is False


def test_unknown_reach_blames_as_today_reach(tmp_path, monkeypatch):
    """AC-8 (reach part): each of these is unknown or reaching, never non-reaching."""
    root, train, cfg = _reach_repo(tmp_path)
    ship = _passenger(root, "ship", {"app/ship/ship.py": "SHIP = 2\n"})
    assert train._reaches(root, "main", ship, {RED}, {k: v for k, v in cfg.items() if k != "train_select"}) is None
    assert train._reaches(root, "main", ship, {RED}, None) is None
    assert train._reaches(root, "main", ship, set(), cfg) is None
    assert train._reaches(root, "main", ship, None, cfg) is None
    assert train._reaches(root, "main", "no-such-ref", {RED}, cfg) is None
    assert train._reaches(root, "main", "main:README.md", {RED}, cfg) is None  # a blob, no commit
    # a red file in no stack, or in a stack the selection runs full
    assert train._reaches(root, "main", ship, {"elsewhere/test_x.py"}, cfg) is None
    # the train's config without stacks (a fake S): an error, unknown
    assert train._reaches(root, "main", ship, {RED}, {"train_select": {"full_paths": []}}) is None
    import test_select

    def boom(*a, **k):
        raise RuntimeError("selection broke")
    monkeypatch.setattr(test_select, "_select_core", boom)
    assert train._reaches(root, "main", ship, {RED}, cfg) is None
    monkeypatch.undo()
    cases = {
        "conftest": ({"app/ship/conftest.py": "x = 1\n"}, (), None),
        "config": ({"docs/process/testing.local.json": "{}"}, (), None),
        "quiet": ({"docs/notes/n.md": "n\n"}, (), None),
        "delete": ({}, (RED,), None),
        # a link the passenger adds into the red test's directory
        "new-link": ({}, (), {"tests/app/pay/data.txt": "../../../app/ship/ship.py"}),
    }
    for name, (files, delete, links) in cases.items():
        tip = _passenger(root, name, files, delete=delete, symlinks=links)
        assert train._reaches(root, "main", tip, {RED}, cfg) is not False, name
    # main's link from the red test's input into another part: a change there reaches it
    import os
    (root / "app/ship/data.txt").write_text("d\n")
    os.symlink("../../../app/ship/data.txt", root / "tests/app/pay/data.txt")
    _g(root, "add", "-A")
    _g(root, "commit", "-qm", "a test input linked into ship")
    tip = _passenger(root, "symlink", {"app/ship/data.txt": "e\n"})
    assert train._reaches(root, "main", tip, {RED}, cfg) is not False
    # main's red test mentions `app.ship.ship`: a passenger that changes only that module
    # reaches it through the mention, not through a change to the test itself
    (root / RED).write_text("import app.ship.ship\n\ndef test_pricing():\n    pass\n")
    _g(root, "commit", "-qam", "the red test imports ship")
    tip = _passenger(root, "mention", {"app/ship/ship.py": "SHIP = 2\n"})
    assert train._reaches(root, "main", tip, {RED}, cfg) is not False


def test_red_files_need_one_session_and_a_resolved_id(tmp_path):
    """AC-8 (red ids): a red id in two pytest sessions (ambiguous), in none, or that does
    not resolve (a parameter id, a name the file does not define) — no red files, unknown."""
    from types import SimpleNamespace
    root, train, _cfg = _reach_repo(tmp_path)
    tid = f"{RED}::test_pricing"
    session = {"key": [str(root)]}

    def plan(*keep):
        return SimpleNamespace(keep=list(keep), first=[session] * len(keep))
    assert train._red_files(root, plan([tid]), [tid]) == {RED}  # the control: one session, resolved
    assert train._red_files(root, plan([tid], [tid]), [tid]) is None  # two sessions
    assert train._red_files(root, plan([]), [tid]) is None  # in no session
    assert train._red_files(root, plan([f"{tid}[1]"]), [f"{tid}[1]"]) is None  # a parameter id
    assert train._red_files(root, plan([f"{RED}::test_gone"]), [f"{RED}::test_gone"]) is None
    # one bad id among good ones: unknown as a whole
    assert train._red_files(root, plan([tid, f"{tid}[1]"]), [tid, f"{tid}[1]"]) is None


def test_reach_of_a_criss_cross_tip_is_unknown(tmp_path):
    """AC-8: two forks off the base (a criss-cross merge) — unknown."""
    root, train, cfg = _reach_repo(tmp_path)
    _passenger(root, "x", {"app/ship/a.py": "a\n"})
    _passenger(root, "y", {"app/ship/b.py": "b\n"})
    x1, y1 = _g(root, "rev-parse", "x"), _g(root, "rev-parse", "y")
    _g(root, "checkout", "-q", "x")
    _g(root, "merge", "-q", "--no-edit", y1)
    _g(root, "checkout", "-q", "y")
    _g(root, "merge", "-q", "--no-edit", x1)
    _g(root, "checkout", "-q", "main")
    assert len(_g(root, "merge-base", "--all", "x", "y").split()) == 2
    assert train._reaches(root, "x", "y", {RED}, cfg) is None


# --- T3: solo evidence and the unattributed outcome (real trees, real red ids) ----------------

PAY_TEST = "tests_app/pay/test_pay.py"
PAY_ID = f"{PAY_TEST}::test_pay"
UNIT = {"stage": "unit", "narrow": True}


def _red_when(pattern: str, n: int = 1) -> str:
    """A red test in `tests_app/pay`, red when `n` or more files named `pattern` exist in the
    tree. It names no changed file, so no mention widens the selection to it."""
    return ("from pathlib import Path\nROOT = Path(__file__).resolve().parents[2]\n\n\ndef test_pay():\n"
            f"    found = [p for p in ROOT.rglob({pattern!r}) if '.git' not in p.parts]\n"
            f"    assert len(found) < {n}, 'interaction red'\n")


def _blame_world(render, tmp_path, monkeypatch, passengers, *, red_test, select=True):
    """`main`: stack `app` (parts pay, ship; `app/{part}/**` maps to `tests_app/{part}`), the
    red test `PAY_TEST`. `passengers`: [(name, files)] off main. Returns (out, train, cfg)."""
    import json
    from test_train import _UNIT_STAGE, _branch, _load_train, _repo
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    (out / ".gitignore").open("a").write("\n.pytest_cache/\n__pycache__/\n")
    script = tmp_path / "stage.py"
    script.write_text(_UNIT_STAGE)
    (tmp_path / "heal-state").mkdir(exist_ok=True)
    suite = f"{sys.executable} {script} tests_app"
    files = {"app/pay/pricing.py": "PRICE = 1\n", "app/ship/ship.py": "SHIP = 1\n", PAY_TEST: red_test,
             "tests_app/ship/test_ship.py": "def test_ship():\n    pass\n", "scope.sh": "echo app\n"}
    for rel, text in files.items():
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text(text)
    config = {"red_ids": [UNIT], "merge_suite": suite, "merge_scope": ["sh", "scope.sh"],
              "stacks": {"app": {"paths": ["app/", "tests_app/"], "cwd": ".", "runner": ["sh", "-c", "true", "{paths}"],
                                 "tests": ["tests_app/**/test_*.py"], "unmapped": "skip",
                                 "map": [{"from": "app/{part}/**", "to": ["tests_app/{part}"]}]}}}
    if select:
        config["train_select"] = {"full_paths": [], "select_stacks": ["app"], "full_stages": ["unit"]}
    (out / "docs/process/testing.local.json").write_text(json.dumps(config))
    _repo(out)
    for name, changed in passengers:
        _branch(out, name, changed, start="main", tier=1, reviewed=False)
    for k in ("PYTEST_ADDOPTS", "PYTEST_XDIST_WORKER", "PYTHONPATH", "PYTEST_PLUGINS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HEAL_STATE", str(tmp_path / "heal-state"))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    train = _load_train(out)
    monkeypatch.setattr(train, "_run_gates", lambda *a, **k: True)
    import testing_config
    return out, train, testing_config.load(out), suite


def _go(out, train, monkeypatch, order, cfg, suite):
    """One train over `order` (boarding order). Returns (rc, row, notes, log)."""
    import json
    notes: list = []
    monkeypatch.setattr(train, "_write", lambda root, state, note, worker: notes.append((state, worker, note)))
    real_plan = train.plan

    def plan(root, **kw):
        p = real_plan(root, **kw)
        for c in p["candidates"]:
            c["hours_waiting"] = len(order) - order.index(c["branch"]) if c["branch"] in order else 0
        return p
    monkeypatch.setattr(train, "plan", plan)
    rc = train.run(out, suite=suite, deploy=None, push=False, min_candidates=1, max_wait_hours=0,
                   force=True, keep_branches=False, dry_run=False, red_ids=[dict(UNIT)], cfg=cfg)
    rows = (out / ".git/process-train/phases.jsonl").read_text().splitlines()
    logs = sorted((out / ".git/process-train").glob("2*.log"))
    return rc, json.loads(rows[-1]), notes, logs[-1].read_text() if logs else ""


def _runs(row, i=0) -> dict:
    return {k: v["n"] for k, v in row["rounds"][i]["runs"].items()}


A, B = "app/ship/alphaflag.txt", "app/ship/betaflag.txt"
BOTH = _red_when("*flag.txt", 2)
BETA = _red_when("beta*")


def test_non_reaching_offender_green_alone_is_not_blamed(render, tmp_path, monkeypatch):
    """AC-5 and AC-12: alpha and beta change `app/ship`, the map sends that to
    `tests_app/ship`; the pay test is red only with both. Bisection names beta; its diff
    reaches no red test, it runs green alone: unattributed, no `blocked`, and the rest runs
    green before it merges — the red combined tree is never merged."""
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {B: "b\n"})], red_test=BOTH)
    beta = train._out(out, "rev-parse", "beta")
    rc, row, notes, log = _go(out, train, monkeypatch, ["alpha", "beta"], cfg, suite)
    assert rc == 0, log
    first = row["rounds"][0]
    assert first["offender"] == {"rule": "unattributed", "candidate": "beta"}, (row["rounds"], log)
    assert first["red_path"] == "dropped:beta"
    assert row["unattributed"] == [{"branch": "beta", "sha": beta}], row
    assert notes == [], notes  # no `blocked`: beta rides the next train
    assert _runs(row) == {"first": 1, "retry_unit": 1, "base": 1, "probe": 2}, row["rounds"]  # [alpha], [beta]
    assert row["rounds"][1]["red_path"] == "green" and row["branches"] == ["alpha"], row
    assert "beta reaches no red test (tests_app/pay/test_pay.py) — one run of it alone decides" in log, log
    assert "left unattributed" in log
    assert (out / A).exists() and not (out / B).exists()  # alpha merged, beta did not
    assert train._out(out, "rev-parse", "--verify", "--quiet", "refs/heads/beta") == beta  # its branch stays
    # the failure text of the red combined run is in the log (T1)
    assert "| E       AssertionError: interaction red" in log, log


def test_non_reaching_offender_red_alone_is_blamed(render, tmp_path, monkeypatch):
    """AC-6: beta alone is red (the pay test reads `app/ship/b.txt`): rule `solo`."""
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {B: "b\n"})], red_test=BETA)
    rc, row, notes, log = _go(out, train, monkeypatch, ["alpha", "beta"], cfg, suite)
    assert row["rounds"][0]["offender"] == {"rule": "solo", "candidate": "beta"}, (row["rounds"], log)
    assert _runs(row)["probe"] == 2 and "unattributed" not in row
    assert [(s, w) for s, w, _n in notes] == [("blocked", "beta")]
    assert notes[0][2].startswith(train._tower.TRAIN_DROP_NOTE) and notes[0][2].endswith("red with it aboard")
    assert row["branches"] == ["alpha"]


def test_reaching_offender_blamed_without_extra_run(render, tmp_path, monkeypatch):
    """AC-7: beta changes `app/pay`, which the map sends to the red test: bisect as today,
    one probe."""
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {"app/pay/betaflag.txt": "b\n"})],
                                          red_test=BOTH)
    rc, row, notes, log = _go(out, train, monkeypatch, ["alpha", "beta"], cfg, suite)
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "beta"}, (row["rounds"], log)
    assert _runs(row) == {"first": 1, "retry_unit": 1, "base": 1, "probe": 1}, row["rounds"]
    assert [(s, w) for s, w, _n in notes] == [("blocked", "beta")]
    assert "reaches no red test" not in log


def test_unknown_reach_blames_as_today(render, tmp_path, monkeypatch):
    """AC-8 (train part): no `train_select` — unknown, bisect as today, one probe."""
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {B: "b\n"})],
                                          red_test=BOTH, select=False)
    rc, row, notes, log = _go(out, train, monkeypatch, ["alpha", "beta"], cfg, suite)
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "beta"}, (row["rounds"], log)
    assert _runs(row)["probe"] == 1 and [(s, w) for s, w, _n in notes] == [("blocked", "beta")]


def test_unresolved_red_id_blames_as_today(render, tmp_path, monkeypatch):
    """AC-8: the red test is parametrized — its id `…::test_pay[1]` does not resolve, so
    no red files: bisect as today, one probe, no solo run."""
    red = BOTH.replace("\n\n\ndef test_pay():", "\nimport pytest\n\n\n@pytest.mark.parametrize('k', [1])\n"
                                                "def test_pay(k):")
    assert red != BOTH
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {B: "b\n"})], red_test=red)
    rc, row, notes, log = _go(out, train, monkeypatch, ["alpha", "beta"], cfg, suite)
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "beta"}, (row["rounds"], log)
    assert _runs(row)["probe"] == 1 and [(s, w) for s, w, _n in notes] == [("blocked", "beta")]
    assert "reaches no red test" not in log


def test_unknown_reach_when_rule1_does_not_hold(render, tmp_path, monkeypatch):
    """AC-8: no red ids (the stage is not opted in): rule 1's preconditions do not hold —
    no red files, bisect as today."""
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {B: "b\n"})], red_test=BOTH)
    import json
    notes: list = []
    monkeypatch.setattr(train, "_write", lambda root, state, note, worker: notes.append((state, worker)))
    monkeypatch.setattr(train, "plan", (lambda real: lambda root, **kw: {
        **(p := real(root, **kw)), "candidates": [{**c, "hours_waiting": {"alpha": 2, "beta": 1}[c["branch"]]}
                                                  for c in p["candidates"]]})(train.plan))
    train.run(out, suite=suite, deploy=None, push=False, min_candidates=1, max_wait_hours=0,
              force=True, keep_branches=False, dry_run=False, red_ids=[], cfg=cfg)
    row = json.loads((out / ".git/process-train/phases.jsonl").read_text().splitlines()[-1])
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "beta"}, row["rounds"]
    assert notes == [("blocked", "beta")]


def test_first_prefix_red_is_solo_evidence(render, tmp_path, monkeypatch):
    """AC-10: boarding order beta, alpha — the first prefix [beta] is red alone: rule
    `solo`, no extra run; a single passenger aboard likewise."""
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {B: "b\n"})], red_test=BETA)
    rc, row, notes, log = _go(out, train, monkeypatch, ["beta", "alpha"], cfg, suite)
    assert row["rounds"][0]["offender"] == {"rule": "solo", "candidate": "beta"}, (row["rounds"], log)
    assert _runs(row)["probe"] == 1 and [(s, w) for s, w, _n in notes] == [("blocked", "beta")]


def test_a_single_non_reaching_passenger_is_solo_evidence(render, tmp_path, monkeypatch):
    """AC-10: one passenger aboard — the combined tree is its solo run."""
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch, [("beta", {B: "b\n"})],
                                          red_test=BETA)
    rc, row, notes, log = _go(out, train, monkeypatch, ["beta"], cfg, suite)
    assert row["rounds"][0]["offender"] == {"rule": "solo", "candidate": "beta"}, (row["rounds"], log)
    assert "probe" not in _runs(row) and [(s, w) for s, w, _n in notes] == [("blocked", "beta")]


def _rows_file(out: Path) -> Path:
    path = out / ".git/process-train/phases.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_adaptive_unattributed_drop_keeps_k(render, tmp_path, monkeypatch):
    """U7.1: the unattributed path ends its round `dropped:<b>` with rule `unattributed` — no
    passenger is proven to have broken the batch, so k stays."""
    from test_train import _adaptive_config
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {B: "b\n"})], red_test=BOTH)
    _adaptive_config(out, {"adaptive": True, "max_aboard": 2})
    rc, row, _notes, log = _go(out, train, monkeypatch, ["alpha", "beta"], cfg, suite)
    assert rc == 0, log
    assert row["rounds"][0]["offender"]["rule"] == "unattributed", row["rounds"]
    got = row["adaptive"]
    assert (got["k"], got["passengers"], got["first_run"], got["red_cause"], got["next_k"]) == (
        2, 2, "red", "unattributed", 2), got


def test_second_unattributed_drop_of_same_tip_is_blamed(render, tmp_path, monkeypatch):
    """AC-9: an earlier train left beta's tip unattributed — blamed as today, no solo run."""
    import json
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {B: "b\n"})], red_test=BOTH)
    beta = train._out(out, "rev-parse", "beta")
    _rows_file(out).write_text(json.dumps({"stamp": "earlier", "unattributed": [{"branch": "beta", "sha": beta}]})
                               + "\n")
    rc, row, notes, log = _go(out, train, monkeypatch, ["alpha", "beta"], cfg, suite)
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "beta"}, (row["rounds"], log)
    assert _runs(row)["probe"] == 1, row["rounds"]
    assert "the train of earlier left this tip unattributed already" in log, log
    assert [(s, w) for s, w, _n in notes] == [("blocked", "beta")]
    assert notes[0][2].startswith(train._tower.TRAIN_DROP_NOTE)


def test_the_cap_reads_the_train_rows_fail_closed(tmp_path):
    """AC-9: a truncated or corrupt row, no UTF-8, a symlink, a non-regular file, a file
    over 8 MiB and a malformed `unattributed` each refuse the drop; a missing file and
    unrelated rows allow it."""
    import json
    import os
    train = _proc_train()
    root = tmp_path / "r"
    _g(tmp_path, "init", "-q", str(root))
    rows = root / ".git/process-train/phases.jsonl"
    tip = "a" * 40
    assert train._unattributed_before(root, tip) is None  # the first train
    ok = json.dumps({"stamp": "s", "unattributed": [{"branch": "x", "sha": "b" * 40}]}) + "\n"
    rows.write_text(ok + json.dumps({"stamp": "t", "result": "green"}) + "\n\n")
    assert train._unattributed_before(root, tip) is None
    bad = {
        "truncated": ok + '{"stamp": "u", "unattr',
        "not an object": ok + "[1, 2]\n",
        "list": json.dumps({"unattributed": {"sha": tip}}) + "\n",
        "element": json.dumps({"unattributed": ["x"]}) + "\n",
        "sha": json.dumps({"unattributed": [{"branch": "x", "sha": 1}]}) + "\n",
        "no sha": json.dumps({"unattributed": [{"branch": "x"}]}) + "\n",
        "same tip": ok + json.dumps({"stamp": "s2", "unattributed": [{"branch": "y", "sha": tip}]}) + "\n",
    }
    for name, text in bad.items():
        rows.write_text(text)
        assert train._unattributed_before(root, tip) is not None, name
    rows.write_bytes(b'{"stamp": "\xff"}\n')
    assert "UTF-8" in train._unattributed_before(root, tip)
    with rows.open("wb") as fh:
        fh.truncate(train.UNATTRIBUTED_ROWS_MAX + 1)
    assert "MiB" in train._unattributed_before(root, tip)
    rows.unlink()
    target = tmp_path / "elsewhere.jsonl"
    target.write_text(ok)
    os.symlink(target, rows)
    assert train._unattributed_before(root, tip) is not None  # a symlink
    rows.unlink()
    os.mkfifo(rows)
    assert "no regular file" in train._unattributed_before(root, tip)  # never blocks on a FIFO
    rows.unlink()
    rows.mkdir()
    assert train._unattributed_before(root, tip) is not None


def test_a_corrupt_row_file_blames_without_a_solo_run(render, tmp_path, monkeypatch):
    """AC-9 (train part): a truncated row — blamed as today, no extra run, one `blocked`."""
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {B: "b\n"})], red_test=BOTH)
    _rows_file(out).write_text('{"stamp": "x", "unattr\n')  # a cut line; this train appends after it
    rc, row, notes, log = _go(out, train, monkeypatch, ["alpha", "beta"], cfg, suite)
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "beta"}, (row["rounds"], log)
    assert _runs(row)["probe"] == 1 and "no JSON (truncated or corrupt)" in log
    assert [(s, w) for s, w, _n in notes] == [("blocked", "beta")] and notes[0][2].startswith(train._tower.TRAIN_DROP_NOTE)


def _solo_builds(train, monkeypatch, on_solo):
    """`on_solo(real, args, kw)` builds the solo run of beta (the subset ["beta"])."""
    real = train.build_train

    def build(root, base, subset, *a, **kw):
        if list(subset) == ["beta"]:
            return on_solo(real, (root, base, subset, *a), kw)
        return real(root, base, subset, *a, **kw)
    monkeypatch.setattr(train, "build_train", build)


def test_solo_run_under_load_stops_without_blame(render, tmp_path, monkeypatch):
    """AC-11: the solo run stops for the load (`LoadRed`) — nobody blamed, nothing merged."""
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {B: "b\n"})], red_test=BOTH)
    main = train._out(out, "rev-parse", "main")

    def loaded(real, args, kw):
        raise train.LoadRed("red under load, and red again at 9.0/CPU")
    _solo_builds(train, monkeypatch, loaded)
    rc, row, notes, log = _go(out, train, monkeypatch, ["alpha", "beta"], cfg, suite)
    assert rc != 0 and notes == [], (notes, log)
    assert row["branches"] == [] and "unattributed" not in row, row
    assert row["rounds"][0].get("offender") is None, row["rounds"]
    assert train._out(out, "rev-parse", "main") == main


def test_solo_probe_not_alone_or_quiet_blames(render, tmp_path, monkeypatch):
    """AC-14: a solo build that does not merge alone blames as today (rule `bisect`), one
    `blocked`, and the solo conflict is no conflict with the batch."""
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {B: "b\n"})], red_test=BOTH)

    def conflicts(real, args, kw):
        root, base, _subset, *rest = args
        wt, br, _merged, _dropped = real(root, base, [], *rest, **kw)
        return wt, br, [], ["beta"]
    _solo_builds(train, monkeypatch, conflicts)
    rc, row, notes, log = _go(out, train, monkeypatch, ["alpha", "beta"], cfg, suite)
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "beta"}, (row["rounds"], log)
    assert "it did not merge alone" in log, log
    assert [(s, w) for s, w, _n in notes] == [("blocked", "beta")], notes
    assert "merge conflict" not in notes[0][2]


def test_solo_probe_undefined_blames(render, tmp_path, monkeypatch):
    """AC-14: the solo run's suite is undefined — blamed as today."""
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {B: "b\n"})], red_test=BOTH)
    current: list = []

    def remember(real, args, kw):
        current.append("solo")
        return real(*args, **kw)
    _solo_builds(train, monkeypatch, remember)
    real_sh = train._sh

    def sh(cwd, cmd, log, *a, **kw):
        if current and cmd == suite:
            current.clear()
            cmd = "./scripts/not-on-this-tree.sh"
        return real_sh(cwd, cmd, log, *a, **kw)
    monkeypatch.setattr(train, "_sh", sh)
    rc, row, notes, log = _go(out, train, monkeypatch, ["alpha", "beta"], cfg, suite)
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "beta"}, (row["rounds"], log)
    assert "beta alone: undefined" in log, log
    assert [(s, w) for s, w, _n in notes] == [("blocked", "beta")]


def test_solo_probe_green_without_a_suite_run_blames(render, tmp_path, monkeypatch):
    """AC-14: beta's diff is bookkeeping only — its solo run is quiet, green without a suite
    run: no evidence, blamed as today. (Reach is forced False: a quiet diff is unknown.)"""
    q = ".process-work/notes/betaflag.txt"
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {q: "b\n"})], red_test=BOTH)
    monkeypatch.setattr(train, "_reaches", lambda *a, **k: False)
    rc, row, notes, log = _go(out, train, monkeypatch, ["alpha", "beta"], cfg, suite)
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "beta"}, (row["rounds"], log)
    assert "beta alone: green (quiet, no suite run)" in log, log
    assert [(s, w) for s, w, _n in notes] == [("blocked", "beta")]


def test_a_first_prefix_that_did_not_merge_alone_is_no_solo_evidence(render, tmp_path, monkeypatch):
    """AC-10's edge: the first prefix [beta] did not merge alone — no red of its own; blamed
    as before (rule `bisect`), no extra run."""
    out, train, cfg, suite = _blame_world(render, tmp_path, monkeypatch,
                                          [("alpha", {A: "a\n"}), ("beta", {B: "b\n"})], red_test=BETA)

    def conflicts(real, args, kw):
        root, base, _subset, *rest = args
        wt, br, _merged, _dropped = real(root, base, [], *rest, **kw)
        return wt, br, [], ["beta"]
    _solo_builds(train, monkeypatch, conflicts)
    rc, row, notes, log = _go(out, train, monkeypatch, ["beta", "alpha"], cfg, suite)
    assert row["rounds"][0]["offender"] == {"rule": "bisect", "candidate": "beta"}, (row["rounds"], log)
    assert _runs(row)["probe"] == 1 and "its run alone was no clean red" in log, log
