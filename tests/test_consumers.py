"""U8.4 (AC-18): who reads what a plan renames or removes, searched by tool.

`consumers.py` reads the plan's fenced `consumers` block, lists definitions, aliased
imports, re-exports, string paths and calls at the head, says "no block" apart from
"zero hits", and lists undeclared renames, deletions and removed exported symbols as
advisory. Evidence only: it never blocks. Synthetic repos only."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from _helpers import TEMPLATE_SCRIPTS, git, git_out, write

sys.path.insert(0, str(TEMPLATE_SCRIPTS))
import consumers  # noqa: E402

FILES = {
    "orders/parse.py": "def parse_order(raw):\n    return raw\n\n\ndef legacy_total(xs):\n    return sum(xs)\n",
    "orders/__init__.py": "from .parse import parse_order\n\n__all__ = ['parse_order']\n",
    "app/use.py": "from orders.parse import parse_order as po\n\n\ndef run(raw):\n    return po(raw)\n",
    "web/index.ts": "export { parseOrder } from './parse'\n",
    "web/parse.ts": "export function parseOrder(raw: string) {\n  return raw\n}\n",
    "web/view.ts": "import { parseOrder as p } from './parse'\n\nconst x = p('a')\n",
    "tools/load.py": "PATH = 'orders/parse.py'\n",
}


def _plan(*decls: str) -> str:
    return "# Plan\n\n## Consumers\n\n```consumers\n" + "".join(d + "\n" for d in decls) + "```\n\n## Tasks\n"


def _repo(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@t")
    git(root, "config", "user.name", "t")
    for rel, text in FILES.items():
        write(root, rel, text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root, git_out(root, "rev-parse", "HEAD")


def test_no_block_is_said_apart_from_an_empty_block_and_from_zero_hits(tmp_path):
    root, _ = _repo(tmp_path)
    assert consumers.block("# Plan\n\n## Tasks\n") is None
    assert consumers.block(_plan()) == []
    assert "no `consumers` block" in consumers.evidence(root, "# Plan\n")[0]
    assert "declares nothing" in consumers.evidence(root, _plan())[0]
    [line] = consumers.evidence(root, _plan("remove nowhere_used"))
    assert line == "remove nowhere_used: zero hits"


def test_an_unreadable_declaration_is_named_not_dropped():
    assert consumers.block(_plan("move a b")) == [consumers.Declaration("invalid", "move a b")]


def test_python_definition_aliased_import_and_call_and_reexport_are_found(tmp_path):
    root, _ = _repo(tmp_path)
    hits = consumers.search(root, consumers.Declaration("rename", "parse_order", "read_order"))
    assert hits["definition"] == ["orders/parse.py:1"]
    assert "app/use.py:1" in hits["import"] and "orders/__init__.py:1" in hits["import"]
    assert "app/use.py:5 (as po)" in hits["call"], hits
    assert "orders/__init__.py:3" in hits["re-export"], hits  # __all__


def test_js_reexport_and_aliased_import_are_found(tmp_path):
    root, _ = _repo(tmp_path)
    hits = consumers.search(root, consumers.Declaration("rename", "parseOrder", "readOrder"))
    assert "web/index.ts:1" in hits["re-export"], hits
    assert "web/parse.ts:1" in hits["definition"], hits
    assert "web/view.ts:3 (as p)" in hits["call"], hits


def test_a_path_target_finds_its_string_path(tmp_path):
    root, _ = _repo(tmp_path)
    hits = consumers.search(root, consumers.Declaration("rename", "orders/parse.py", "orders/read.py"))
    assert "tools/load.py:1" in hits.get("string", []), hits


def test_undeclared_renames_deletions_and_removed_exports_are_advisory(tmp_path):
    root, base = _repo(tmp_path)
    git(root, "mv", "tools/load.py", "tools/loader.py")
    git(root, "rm", "-q", "web/index.ts")
    write(root, "orders/parse.py", "def parse_order(raw):\n    return raw\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "change")
    lines = consumers.evidence(root, _plan("remove web/index.ts"), base=base)
    joined = "\n".join(lines)
    assert "advisory: renamed tools/load.py -> tools/loader.py — not declared" in joined, joined
    assert "deleted web/index.ts" not in joined  # declared
    assert "advisory: orders/parse.py: exported `legacy_total` removed — not declared" in joined, joined


def test_the_cli_never_blocks(tmp_path):
    root, _ = _repo(tmp_path)
    write(root, "plan.md", _plan("remove parse_order", "nonsense"))
    r = subprocess.run([sys.executable, str(TEMPLATE_SCRIPTS / "consumers.py"), "plan.md", str(root)],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "consumers: remove parse_order:" in r.stdout, r


def test_r2_a_removed_export_lists_the_uses_it_still_has(tmp_path):
    """Finding 11: the advisory searches a removed symbol's consumers."""
    root, base = _repo(tmp_path)
    write(root, "orders/parse.py", "def legacy_total(xs):\n    return sum(xs)\n")
    write(root, "app/use.py", "from orders.parse import parse_order as po\n\n\ndef run(raw):\n    return po(raw)\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "drop parse_order")
    joined = "\n".join(consumers.evidence(root, "# Plan\n", base=base))
    assert "exported `parse_order` removed — not declared; still used: " in joined, joined
    assert "app/use.py:1" in joined and "orders/__init__.py" in joined, joined
