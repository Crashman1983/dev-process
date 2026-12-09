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
    script = tmp_path / "out.py"
    script.write_text(body)
    return f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"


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
    assert _block(lines) == [f"failure text of {cmd}: last 5 of 5 lines",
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
                     f"failure text of {cmd}: last 1 of 1 lines", "| before the hang"], lines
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
