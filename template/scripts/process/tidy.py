#!/usr/bin/env python3
"""tidy: the residue the process leaves behind, in one report and one command.

Every stage of the process produces something that is meant to disappear
later — a feature branch after its merge, a spec directory after its
publish, an archived plan after its retention window, a journal shard after
its reasoning went stale. Each has an owner in the docs (`commits.md`
"Merge leaves no residue", `journal-state-plans.md` Retention, the speckit
publish ritual), and each was measured downstream to pile up anyway:
353 of 457 remote branches already merged, 9 of 35 spec directories fully
ticked, active plans a month old that no gate looks at. Residue accrues
where removal depends on remembering; this tool makes it one look and one
command.

Dry run by default: a report with counts and the exact command per item.
`--apply` executes the safe part:
  - delete remote branches whose tip is already contained in the default
    branch (nothing unmerged can be lost; `--keep GLOB` protects patterns)
  - publish and prune spec directories whose tasks.md is fully ticked
    (via publish_and_prune.py, where the speckit module is installed) —
    a directory the pruner would refuse (no plan, an unaccounted SC, a file
    in it a tracked file outside still references) is listed, not applied
  - fold journal shards older than the window (compact_journal.py)
  - remove archived plans older than the retention window (git history
    keeps them; the review gate reads the journal's REVIEW lines, which
    compaction preserves)
  - remove review reports of closed work older than the window — the rule
    is `old_review_reports` (newest per work, open work, campaign reports,
    reports a record names and evidence directories stay)
  - remove .process-work/template-delta/ (working memory of an update)
  - remove the worktrees of branches contained in origin/<default> (each
    carries its own venv/node_modules) — only where dispatch.py says so: no
    uncommitted change, no untracked file git does not ignore, no ignored
    file but regenerable environments and caches, no worktree nested inside,
    commits of its own on the branch, no live dispatch session, not locked,
    not the main or current worktree; the report names each one kept and why
Two things it only LISTS, because they are the owner's decision: active
plans older than the window (abandoned, or just slow?) and open issues
untouched for a while (needs `gh`; skipped without it).

`--tmp` (#493) lists the user's leftovers in temp space instead — RAM first
(`/dev/shm`, a tmpfs `/tmp`), each with why it stays; `--tmp --yes` removes
those that are provably unused and hold nothing the project lacks
(`tmp_scan.py` owns the rule; testing.md, Temp space) and records each removal.

Usage: tidy.py [root] [--apply] [--days N] [--keep GLOB ...]
       tidy.py [root] --tmp [--yes]
"""
from __future__ import annotations

import datetime as dt
import fnmatch
import os
import re
import shlex
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling imports

import process_git  # noqa: E402
from process_git import LOCAL_ENV_VARS, git_environment  # noqa: E402

PLANS_ACTIVE = ".process-work/plans"
PLANS_ARCHIVE = ".process-work/plans/archive"
SPECS = "specs"
DELTA_DIR = ".process-work/template-delta"
STATE_DIR = ".process-work/state"
DEFAULT_STATE_DAYS = 14
DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})")
SIZE_CAP = 200_000  # directory entries counted per worktree before the size reads "≥"
DEFAULT_KEEP = ("main", "master", "HEAD", "release/*", "gh-pages")


def _git_env(*, literal: bool = False) -> dict[str, str]:
    """Sanitized environment for `git -C <root>` calls: strips hook-exported repo vars
    (`GIT_DIR`, `GIT_INDEX_FILE`, `GIT_WORK_TREE`, …) so `-C <root>` always targets `root`."""
    env = {k: v for k, v in os.environ.items() if k not in LOCAL_ENV_VARS}
    if literal:
        from risks import literal_git_environment  # noqa: PLC0415

        return literal_git_environment(env)
    return git_environment(env)


def _git(root: Path, *args: str, timeout: int = 120, literal: bool = False) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                           text=True, timeout=timeout, env=_git_env(literal=literal))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def _default_branch(root: Path) -> str:
    for cand in ("main", "master"):
        if _git(root, "rev-parse", "--verify", "--quiet", f"origin/{cand}") is not None:
            return cand
    return "main"


def _dated(p: Path) -> dt.date | None:
    m = DATE_PREFIX.match(p.name)
    if not m:
        return None
    try:
        return dt.date.fromisoformat(m.group(1))
    except ValueError:
        return None


# --- the items -----------------------------------------------------------------

def merged_remote_branches(root: Path, keep: tuple[str, ...]) -> list[str]:
    """Remote branches whose tip is contained in origin/<default>."""
    default = _default_branch(root)
    _git(root, "fetch", "--prune", "--quiet", "origin", timeout=600)
    out = _git(root, "branch", "-r", "--merged", f"origin/{default}") or ""
    names: list[str] = []
    for line in out.splitlines():
        ref = line.strip()
        if "->" in ref or not ref.startswith("origin/"):
            continue
        name = ref[len("origin/"):]
        if any(fnmatch.fnmatch(name, pat) for pat in keep):
            continue
        names.append(name)
    return names


def worktree_base(root: Path) -> str:
    default = _default_branch(root)
    return f"origin/{default}" if _git(root, "rev-parse", "--verify", "--quiet", f"origin/{default}") else default


def merged_worktrees(root: Path) -> list[tuple[dict, str | None]]:
    """(worktree, keep reason or None) per worktree whose branch is contained in
    origin/<default> (local <default> without origin) — dispatch.py owns the verdict."""
    base = worktree_base(root)
    try:
        import dispatch as _dispatch  # noqa: E402  (sibling; one owner for the worktrees)
    except ImportError:
        return []
    return _dispatch.merged_worktrees(root, base)


def tree_size(path: Path, cap: int = SIZE_CAP) -> tuple[int, bool]:
    """(bytes, complete) under `path`, symlinks not followed; stops after `cap` entries."""
    total, seen, stack = 0, 0, [str(path)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    seen += 1
                    if seen > cap:
                        return total, False
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total, True


def _human(n: float) -> str:
    for unit in ("B", "KiB", "MiB"):
        if n < 1024:
            return f"{n:.0f} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GiB"


def finished_spec_dirs(root: Path) -> list[str]:
    out: list[str] = []
    sdir = root / SPECS
    if not sdir.is_dir():
        return out
    for d in sorted(p for p in sdir.iterdir() if p.is_dir()):
        tasks = d / "tasks.md"
        if not tasks.is_file():
            continue
        text = tasks.read_text(encoding="utf-8", errors="replace")
        if not re.search(r"^\s*- \[ \] ", text, re.M) and re.search(r"^\s*- \[[xX]\] ", text, re.M):
            out.append(d.name)
    return out


def spec_blocker(root: Path, name: str) -> str | None:
    """Why publish_and_prune would refuse this finished directory — None when
    it would accept it. The same preconditions, asked before `--apply`: a
    "safe" bucket that the pruner then refuses lists the same residue forever
    (observed downstream: 8 of 9 selected directories had no plan.md)."""
    d = root / SPECS / name
    missing = [f for f in ("plan.md", "spec.md") if not (d / f).is_file()]
    if missing:
        return "no " + " and no ".join(missing)
    pp = root / "scripts/process/publish_and_prune.py"
    if not pp.is_file():
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location("_tidy_publish_and_prune", pp)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except (Exception, SystemExit):  # noqa: BLE001 — a broken pruner is its own finding at --apply
        return None
    try:
        plan_text = (d / "plan.md").read_text(encoding="utf-8", errors="replace")
        spec_text = (d / "spec.md").read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"plan.md/spec.md unreadable ({exc.strerror or exc})"
    try:
        issue = mod._issue_number(plan_text)
        unaccounted = mod._unaccounted_scs(spec_text, plan_text)
    except (Exception, SystemExit):  # noqa: BLE001 — a pruner without these helpers is its own finding at --apply
        return None
    if not issue:
        return "plan.md has no issue: ref"
    if unaccounted:
        return "unaccounted Success Criteria " + ", ".join(unaccounted)
    referenced = getattr(mod, "referenced_files", None)
    if referenced is None:  # an older pruner: it decides at --apply
        return None
    try:
        refs = referenced(root, d)
    except (Exception, SystemExit) as exc:  # noqa: BLE001 — no answer is a refusal, named
        return f"reference check failed ({exc})"
    if refs:
        return "still referenced: " + ", ".join(f"{rel} by {where}"
                                                for rel, where in sorted(refs.items()))
    return None


def stale_active_plans(root: Path, days: int) -> list[str]:
    cutoff = dt.date.today() - dt.timedelta(days=days)
    pdir = root / PLANS_ACTIVE
    if not pdir.is_dir():
        return []
    return [p.name for p in sorted(pdir.glob("*.md"))
            if not p.name.startswith("design-") and (d := _dated(p)) and d < cutoff]


def old_archived_plans(root: Path, days: int) -> list[str]:
    cutoff = dt.date.today() - dt.timedelta(days=days)
    adir = root / PLANS_ARCHIVE
    if not adir.is_dir():
        return []
    return [p.name for p in sorted(adir.glob("*.md")) if (d := _dated(p)) and d < cutoff]


def old_journal_shards(root: Path, days: int) -> int:
    """Count only — compact_journal.py owns the folding."""
    cutoff = dt.date.today() - dt.timedelta(days=days)
    jdir = root / ".process-work/journal"
    if not jdir.is_dir():
        return 0
    n = 0
    for p in jdir.rglob("*.md"):
        if "archive" in p.relative_to(jdir).parts:
            continue
        m = re.search(r"(\d{4}-\d{2}-\d{2})", p.name)
        if not m:
            continue
        try:
            if dt.date.fromisoformat(m.group(1)) < cutoff:
                n += 1
        except ValueError:
            pass
    return n


_CAMPAIGN = re.compile(r"^\s*(?:[-*+]\s+)?[*_]*campaign[*_]*\s*:", re.IGNORECASE | re.MULTILINE)


def _report_date(root: Path, rel: str) -> dt.date | None:
    """The date in the report's name, else its last commit's date; None: keep."""
    d = _dated(Path(rel))
    if d:
        return d
    out = (_git(root, "log", "-1", "--format=%cs", "--", rel) or "").strip()
    try:
        return dt.date.fromisoformat(out) if out else None
    except ValueError:
        return None


def old_review_reports(root: Path, days: int) -> list[str]:
    """Top-level review reports that are residue — the one owner of that rule.

    Fail-closed: a report goes only when ALL hold — its header names exactly
    one work (`work:`, else `review:`; `check_review.report_header` — a file
    name never decides a deletion); that work's latest journal REVIEW
    verdict is pass; no active plan, `specs/*/plan.md` or spec.md references
    it (`check_review.plan_report_keys`, the plans' REVIEW lines,
    `spec_dir_issue`, or a plain `#N` / `issues/N` / whole-slug mention —
    issue numbers repository-insensitive here only); no open key reaches its
    file name (`check_review.report_matches_work`'s name rule); it is not that work's
    newest report (works grouped as `report_of` compares them); it is older
    than `days`; no `campaign:` header; and no plan, archived plan or
    journal shard names its file.
    Evidence directories (`reviews/<slug>/`) are never candidates.
    `unremovable` then keeps what git could not give back."""
    rdir = root / _review_mod().REVIEW_REPORTS
    if not rdir.is_dir():
        return []
    cr = _review_mod()
    cutoff = dt.date.today() - dt.timedelta(days=days)
    reports: list[tuple[str, str]] = []
    for f in sorted(p for p in rdir.glob("*.md") if p.is_file()):
        try:
            reports.append((f"{cr.REVIEW_REPORTS}/{f.name}", f.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    if not reports:
        return []
    journal = cr.record_texts(root, ("journal",)) or []
    plans = cr.record_texts(root, cr.PLAN_KINDS) or []
    archive = cr.record_texts(root, ("plan-archive",)) or []

    def key(ref: str):
        """A work's identity for grouping and verdicts: an issue as
        `report_of` compares it (bare `#N` is this repository's, `other/repo#N`
        another's), else the slug exactly."""
        k = cr.issue_key(cr.ref_token(ref))
        return ("#", k) if k is not None else ("slug", cr.DATE_PREFIX.sub("", cr.ref_token(ref)))

    records = [{**fields, "work": key(fields["work"])}
               for _rel, text in journal for _n, fields in cr.parse_review_lines(text)[0]]
    standing = cr.latest_verdicts(records)
    # what keeps a work open — repository-insensitive and by plain text
    # mention: wrong only toward keeping
    open_text = "\n".join(text for _rel, text in plans)
    open_slugs: set[str] = set()
    open_numbers: set[int] = set()
    for rel, text in plans:
        slugs, issues = cr.plan_report_keys(rel, text)
        open_slugs.update(slugs)
        open_numbers.update(n for _repo, n in issues)
        for _n, fields in cr.parse_review_lines(text)[0]:
            kind, value = key(fields["work"])
            if kind == "#":
                open_numbers.add(value[1])
            else:
                open_slugs.add(value)
    sdir = root / cr.SPECS_DIR
    for fdir in (sorted(p for p in sdir.iterdir() if p.is_dir()) if sdir.is_dir() else []):
        spec = fdir / "spec.md"
        if spec.is_file():
            open_text += "\n" + spec.read_text(encoding="utf-8", errors="replace")
        if (n := cr.spec_dir_issue(fdir)) is not None:
            open_numbers.add(n)
    open_numbers.update(int(n) for n in re.findall(r"(?:#|/issues/)(\d+)(?!\d)", open_text))

    def is_open(work) -> bool:
        kind, value = work
        if kind == "#":
            return value[1] in open_numbers
        return value in open_slugs or re.search(
            rf"(?<![\w-]){re.escape(value)}(?![\w-])", open_text) is not None

    by_work: dict = {}
    for rel, text in reports:  # sorted by name: the last one is the newest
        head = cr.report_header(text)
        works = set(head.get("work") or head.get("review") or [])
        if len(works) != 1 or _CAMPAIGN.search(text):
            continue  # headerless, several works, a campaign: never removed
        by_work.setdefault(key(works.pop()), []).append(rel)
    named = "\n".join(text for _rel, text in journal + plans + archive)
    by_name = (tuple(sorted(open_slugs)), tuple((None, n) for n in sorted(open_numbers)))
    out: list[str] = []
    for work, rels in by_work.items():
        verdict = standing.get(work)
        if verdict is None or verdict["verdict"] != "pass" or is_open(work):
            continue
        for rel in rels[:-1]:  # the newest stays: the next delta round reads it
            if rel.rsplit("/", 1)[-1] in named:
                continue
            if cr.report_matches_work(rel, "", *by_name) is not None:
                continue  # its file name reaches it for open work (the name rule alone)
            d = _report_date(root, rel)
            if d is not None and d < cutoff:
                out.append(rel)
    return sorted(out)


def unremovable(root: Path, rels: list[str], *, literal: bool = False) -> dict[str, str]:
    """Why each of `rels` must not be removed — untracked, not in HEAD, or its
    working bytes differ from HEAD's blob (also under assume-unchanged or
    skip-worktree, which hide an edit from `git diff`): deleting it would
    destroy what git cannot give back."""
    out: dict[str, str] = {}
    for rel in rels:
        if _git(root, "ls-files", "--error-unmatch", "--", rel, literal=literal) is None:
            out[rel] = "not tracked by git"
            continue
        committed = (_git(root, "rev-parse", "--verify", "--quiet", f"HEAD:{rel}") or "").strip()
        working = (_git(root, "hash-object", "--", rel) or "").strip()
        if not committed:
            out[rel] = "not in HEAD"
        elif working != committed:
            out[rel] = "changed against HEAD"
    return out


def review_sizes(root: Path, rels: list[str]) -> tuple[int, int, int]:
    """(bytes of `rels`, markdown bytes under the reviews folder, other bytes —
    evidence images and the like, which tidy never removes)."""
    rdir = root / _review_mod().REVIEW_REPORTS
    gone = sum((root / r).stat().st_size for r in rels if (root / r).is_file())
    md = other = 0
    if rdir.is_dir():
        for f in rdir.rglob("*"):
            if f.is_file() and not f.is_symlink():
                if f.suffix == ".md":
                    md += f.stat().st_size
                else:
                    other += f.stat().st_size
    return gone, md, other


def _review_mod():
    import check_review  # noqa: E402  (sibling; one owner for reports and REVIEW lines)
    return check_review


def quiet_open_issues(root: Path, days: int) -> list[str] | None:
    """Open issues untouched for `days` — needs gh; None when unavailable."""
    gh = shutil.which("gh")
    if not gh:
        return None
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    try:
        r = subprocess.run([gh, "issue", "list", "--state", "open", "--limit", "200",
                            "--search", f"updated:<{since}", "--json", "number,title"],
                           capture_output=True, text=True, timeout=60, cwd=str(root))
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    import json
    try:
        return [f"#{i['number']} {i['title']}" for i in json.loads(r.stdout)]
    except (json.JSONDecodeError, KeyError, TypeError):
        return None


def _branch_slugs(raw: str, *, remote: bool = False) -> set[str]:
    """Branch names from `git branch` / `git branch -r` normalized to state-file slugs."""
    out: set[str] = set()
    for line in raw.splitlines():
        ref = line.lstrip("*+ ").strip()
        if not ref or ref.startswith("(") or "->" in ref:
            continue
        if remote:
            if "/" not in ref:
                continue
            ref = ref.split("/", 1)[1]
        out.add(ref.replace("/", "-"))
    return out


def old_state_files(root: Path, state_days: int = DEFAULT_STATE_DAYS) -> list[str]:
    """State files under `.process-work/state/<slug>.md` that are safe to remove:
    never integration branches, current branch, active worktrees, or ANY unmerged local
    or remote branch slug (protects slug collisions like `feat/a-b` vs `feat-a/b`, fail
    closed on any git error). Candidates outside that protection set either match an
    existing merged branch or are orphaned (no living branch) and last committed at
    least `state_days` ago. Callers filter through `unremovable()` and remove only via
    `git rm` so untracked or locally edited files are never deleted."""
    sdir = root / STATE_DIR
    if not sdir.is_dir():
        return []
    base = worktree_base(root)
    if _git(root, "rev-parse", "--verify", "--quiet", base) is None:
        return []
    wt_raw = _git(root, "worktree", "list", "--porcelain")
    unmerged_local = _git(root, "branch", "--no-merged", base)
    unmerged_remote = _git(root, "branch", "-r", "--no-merged", base)
    merged_local = _git(root, "branch", "--merged", base)
    merged_remote = _git(root, "branch", "-r", "--merged", base)
    if None in (wt_raw, unmerged_local, unmerged_remote, merged_local, merged_remote):
        return []  # fail closed on any git error
    protected: set[str] = {"main", "master", base.split("/", 1)[-1].replace("/", "-")}
    cur = _git(root, "symbolic-ref", "--short", "HEAD")
    if cur and cur.strip():
        protected.add(cur.strip().replace("/", "-"))
    for line in wt_raw.splitlines():
        if line.startswith("branch refs/heads/"):
            protected.add(line[len("branch refs/heads/"):].strip().replace("/", "-"))
    protected |= _branch_slugs(unmerged_local, remote=False)
    protected |= _branch_slugs(unmerged_remote, remote=True)
    merged_slugs = (_branch_slugs(merged_local, remote=False)
                    | _branch_slugs(merged_remote, remote=True)) - {"main", "master"}
    cutoff_ts = int((dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=state_days)).timestamp())
    candidates: list[str] = []
    for p in sorted(sdir.glob("*.md")):
        if not p.is_file() or p.is_symlink():
            continue
        slug = p.stem
        rel = f"{STATE_DIR}/{p.name}"
        if slug in protected:
            continue
        if slug in merged_slugs:
            candidates.append(rel)
            continue
        ts = _git(root, "log", "-1", "--format=%ct", "--", rel)
        if ts and ts.strip().isdigit() and int(ts.strip()) <= cutoff_ts:
            candidates.append(rel)
    return candidates


# --- report and apply -----------------------------------------------------------

def _common_dir(root: Path) -> Path | None:
    out = (_git(root, "rev-parse", "--git-common-dir") or "").strip()
    if not out:
        return None
    p = Path(out)
    return p if p.is_absolute() else (root / p)


def merged_local_branches(root: Path, keep: tuple[str, ...],
                          removing_worktrees: set[Path] | None = None) -> list[str]:
    """Local branches contained in `worktree_base(root)` (not protected by `keep` and not
    checked out in any worktree that will remain)."""
    base = worktree_base(root)
    out = _git(root, "branch", "--format=%(refname:short)", "--merged", base)
    if not out:
        return []
    head = (_git(root, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
    removing = {p.resolve() for p in (removing_worktrees or ())}
    checked_out: set[str] = {head} if head and head != "HEAD" else set()
    for wt in process_git.worktree_list(root):
        b = wt.get("branch")
        if b and wt["path"].resolve() not in removing:
            checked_out.add(b)
    names: list[str] = []
    for line in out.splitlines():
        name = line.strip()
        if not name or name in checked_out or name.startswith("train/"):
            continue
        if any(fnmatch.fnmatch(name, pat) for pat in keep):
            continue
        names.append(name)
    return names


@contextmanager
def _try_train_lock(root: Path, *, exclusive: bool = True):
    """Non-blocking lock probe/guard on `<git-common-dir>/process-train/train.lock`.
    Yields `True` when it is safe to touch `train/*` branches (no lock file exists, or
    the lock was acquired for the duration of the `with` block), and `False` when another
    process holds the lock or the lock file cannot be opened (fail closed)."""
    common = _common_dir(root)
    if common is None:
        yield False
        return
    with process_git.try_file_lock(common / "process-train" / "train.lock", exclusive=exclusive) as ok:
        yield ok


def _train_lock_held(root: Path) -> bool:
    """True when another process currently holds `<git-common-dir>/process-train/train.lock`
    (or the lock file exists and cannot be probed — fail closed)."""
    with _try_train_lock(root, exclusive=False) as ok:
        return not ok


def _is_untracked_file(root: Path, rel: str) -> bool:
    """True ONLY when git explicitly confirms `rel` is untracked (`ls-files --error-unmatch`
    returns exit 1 under a sanitized git environment). Fails closed on exit 0 (tracked)
    and on any git/index error (e.g. exit 128)."""
    try:
        chk = subprocess.run(["git", "-C", str(root), "ls-files", "--error-unmatch", "--", rel],
                             capture_output=True, text=True, timeout=30, env=_git_env())
    except (OSError, subprocess.TimeoutExpired):
        return False
    return chk.returncode == 1


def stale_train_branches(root: Path) -> list[str]:
    """Local `train/*` staging branches not checked out in any worktree and not held by a live train."""
    if _train_lock_held(root):
        return []
    out = _git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads/train/")
    if not out:
        return []
    active: set[str] = set()
    try:
        import dispatch as _dispatch  # noqa: PLC0415
        for wt in _dispatch.worktree_entries(root):
            if wt.get("branch"):
                active.add(wt["branch"])
    except ImportError:
        pass
    return [b.strip() for b in out.splitlines() if b.strip() and b.strip() not in active]


def old_review_bundles(root: Path, days: int) -> list[Path]:
    """Untracked `.process-work/reviews/*.bundle.md` files older than `days`."""
    rdir = root / ".process-work/reviews"
    if not rdir.is_dir():
        return []
    cutoff = dt.datetime.now().timestamp() - max(0, days) * 86400
    out: list[Path] = []
    for p in sorted(rdir.glob("*.bundle.md")):
        if not p.is_file() or p.is_symlink():
            continue
        try:
            if p.stat().st_mtime >= cutoff:
                continue
            rel = p.relative_to(root).as_posix()
        except (OSError, ValueError):
            continue
        if not _is_untracked_file(root, rel):
            continue
        out.append(p)
    return out


def old_process_logs(root: Path, days: int) -> list[Path]:
    """Old `.log` files in `<git-common-dir>/process-dispatch/` & `process-train/`, plus
    old `<git-common-dir>/process-dispatch/codex/<uuid>/` directories not referenced by
    any live or unknown dispatch record."""
    common = _common_dir(root)
    if common is None or not common.is_dir():
        return []
    cutoff = dt.datetime.now().timestamp() - max(0, days) * 86400
    live_paths: set[Path] = set()
    try:
        import dispatch as _dispatch  # noqa: PLC0415
        for rec in _dispatch.records(root):
            if rec.get("alive") or rec.get("state") == "unknown":
                for k in ("log", "evidence"):
                    if rec.get(k):
                        live_paths.add(Path(rec[k]).resolve())
    except Exception:  # noqa: BLE001
        return []
    out: list[Path] = []
    for sub in ("process-dispatch", "process-train"):
        d = common / sub
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.log")):
            if not p.is_file() or p.is_symlink():
                continue
            try:
                if p.resolve() not in live_paths and p.stat().st_mtime < cutoff:
                    out.append(p)
            except OSError:
                continue
    codex_dir = common / "process-dispatch" / "codex"
    if codex_dir.is_dir():
        for p in sorted(codex_dir.iterdir()):
            if not p.is_dir() or p.is_symlink():
                continue
            try:
                rp = p.resolve()
                if any(lp == rp or rp in lp.parents for lp in live_paths):
                    continue
                if p.stat().st_mtime < cutoff:
                    out.append(p)
            except OSError:
                continue
    return out


def purge_worktree_caches(root: Path) -> tuple[int, int]:
    """Delete ONLY git-ignored (`!!`) disposable caches (`dispatch._disposable`) inside
    inactive non-main/non-current/unlocked worktrees without live or unknown sessions,
    never following symlinks and skipping any entry containing a nested repository.
    Returns `(entries_removed, bytes_freed)`."""
    try:
        import dispatch as _dispatch  # noqa: PLC0415
    except ImportError:
        return 0, 0
    recs = _dispatch.records(root)
    entries = _dispatch.worktree_entries(root)
    base = worktree_base(root)
    extra = _dispatch.extra_disposable_ignored(root, base)
    here = {p for p in (_dispatch._toplevel(root), _dispatch._toplevel(Path.cwd())) if p}
    removed_n, freed_b = 0, 0
    for wt in entries:
        path = wt["path"]
        if wt["main"] or wt["locked"] or not path.is_dir():
            continue
        real = path.resolve()
        if real in here:
            continue
        branch = wt.get("branch")
        busy = False
        for rec in recs:
            same = (branch and rec.get("branch") == branch) or (
                rec.get("worktree") and Path(rec["worktree"]).resolve() == real
            )
            if same and (rec.get("alive") or rec.get("state") == "unknown"):
                busy = True
                break
        if busy:
            continue
        st = _git(path, "status", "--porcelain", "-z", "--ignored=matching", "--untracked-files=normal")
        if st is None:
            continue
        for item in st.split("\0"):
            if not item.startswith("!! "):
                continue
            rel = item[3:]
            if not _dispatch._disposable(rel, extra):
                continue
            target = path / rel.rstrip("/")
            if target.is_symlink() or not target.exists():
                continue
            try:
                if target.resolve() == real or real not in target.resolve().parents:
                    continue
            except OSError:
                continue
            if target.is_dir() and _dispatch._nested_repository(target) is not None:
                continue
            sz = tree_size(target)[0] if target.is_dir() else (target.stat().st_size if target.is_file() else 0)
            try:
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
                removed_n += 1
                freed_b += sz
            except OSError:
                continue
    return removed_n, freed_b


def simctl_residue() -> dict | None:
    """On macOS when `xcrun simctl` is available, report unavailable and non-pool
    simulators via `sim_pool.summary()`. None on non-macOS or when simctl is absent."""
    if sys.platform != "darwin":
        return None
    try:
        import sim_pool as _sim_pool  # noqa: PLC0415
        cfg_slots = _sim_pool.pool_settings()["lanes"][_sim_pool.POOL_LANE].get("slots", _sim_pool.DEFAULT_SLOTS)
        return _sim_pool.summary(slots=int(cfg_slots))
    except Exception:  # noqa: BLE001
        return None


def _risk_retention(root: Path, candidates: list[str]) -> tuple[dict[str, str], frozenset[str]]:
    if not candidates:
        return {}, frozenset()
    from risks import collect  # noqa: PLC0415

    snapshot = collect(root, "HEAD")
    if snapshot.error:
        return dict.fromkeys(candidates, f"risk retention unknown — {snapshot.error}"), frozenset()
    protected = snapshot.protected_sources()
    return {path: "risk source or closing record" for path in candidates if path in protected}, snapshot.sources


def report(root: Path, days: int = 30, keep: tuple[str, ...] = DEFAULT_KEEP, *,
           with_remote: bool = True, sizes: bool | None = None,
           state_days: int = DEFAULT_STATE_DAYS) -> tuple[list[str], dict]:
    """(lines, items) — the digest section and the raw findings. `sizes` (default:
    `with_remote`) walks each merged worktree for its size — the offline digest skips it."""
    items: dict = {}
    lines: list[str] = []
    if with_remote and _git(root, "remote", "get-url", "origin"):
        items["branches"] = merged_remote_branches(root, keep)
    else:
        items["branches"] = []
    finished = finished_spec_dirs(root)
    blockers = {d: spec_blocker(root, d) for d in finished}
    items["specs"] = [d for d in finished if blockers[d] is None]
    items["specs_blocked"] = {d: why for d, why in blockers.items() if why}
    items["stale_plans"] = stale_active_plans(root, days)
    items["old_archive"] = old_archived_plans(root, days)
    items["journal"] = old_journal_shards(root, days)
    old_reports = old_review_reports(root, days)
    items["reviews_skipped"] = unremovable(root, old_reports, literal=True)
    items["reviews"] = [r for r in old_reports if r not in items["reviews_skipped"]]
    archive_paths = [f"{PLANS_ARCHIVE}/{name}" for name in items["old_archive"]]
    items["risk_candidates"] = archive_paths + items["reviews"]
    risk_kept, _ = _risk_retention(root, items["risk_candidates"])
    items["old_archive"] = [name for name, path in zip(items["old_archive"], archive_paths)
                            if path not in risk_kept]
    items["reviews"] = [rel for rel in items["reviews"] if rel not in risk_kept]
    old_states = old_state_files(root, state_days)
    items["state_skipped"] = unremovable(root, old_states)
    items["state_files"] = [r for r in old_states if r not in items["state_skipped"]]
    items["delta"] = (root / DELTA_DIR).is_dir()
    items["issues"] = quiet_open_issues(root, days)
    items.update(collect_host_items(root, days=days, keep=keep))

    b = items["branches"]
    lines.append(f"- remote branches already merged into the default branch: {len(b)}"
                 + (f" (e.g. {', '.join(b[:3])}{', …' if len(b) > 3 else ''})" if b else "")
                 + (" — `tidy.py --apply` deletes them (nothing unmerged is lost)" if b else ""))
    lb = items["local_branches"]
    if lb:
        lines.append(f"- local branches already merged into the default branch: {len(lb)}"
                     + f" (e.g. {', '.join(lb[:3])}{', …' if len(lb) > 3 else ''})"
                     + " — `tidy.py --apply` deletes them (`git branch -d`)")
    tb = items["train_branches"]
    if tb:
        lines.append(f"- stale local train/* staging branches: {len(tb)}"
                     + f" (e.g. {', '.join(tb[:3])}{', …' if len(tb) > 3 else ''})"
                     + " — `tidy.py --apply` removes them")
    s = items["specs"]
    lines.append(f"- spec directories fully ticked but not published/pruned: {len(s)}"
                 + (f" ({', '.join(s[:4])}{', …' if len(s) > 4 else ''}) — `tidy.py --apply` "
                    f"runs publish_and_prune per directory" if s else ""))
    sb = items["specs_blocked"]
    if sb:
        shown = "; ".join(f"{d}: {why}" for d, why in list(sb.items())[:4])
        lines.append(f"- spec directories fully ticked that publish_and_prune would refuse: {len(sb)} "
                     f"({shown}{'; …' if len(sb) > 4 else ''}) — YOUR call: add the missing piece, "
                     f"move what is still referenced out of {SPECS}/, or delete the directory "
                     f"once nothing references it (git history keeps it); `--apply` leaves them")
    p = items["stale_plans"]
    lines.append(f"- active plans older than {days} days: {len(p)}"
                 + (f" ({', '.join(p[:4])}{', …' if len(p) > 4 else ''}) — YOUR call: "
                    f"archive with a review-waived: line, or delete; nothing gates them" if p else ""))
    a = items["old_archive"]
    lines.append(f"- archived plans older than {days} days: {len(a)}"
                 + (" — `tidy.py --apply` removes them (git history keeps them)" if a else ""))
    for rel, why in risk_kept.items():
        if rel.startswith(PLANS_ARCHIVE + "/"):
            lines.append(f"    kept {rel} — {why}")
    j = items["journal"]
    lines.append(f"- journal shards older than {days} days: {j}"
                 + (" — `tidy.py --apply` folds them (REVIEW/SIZE/COST/GRADE lines kept)" if j else ""))
    rv = items["reviews"]
    gone, md, other = review_sizes(root, rv)
    lines.append(f"- review reports of closed work older than {days} days: {len(rv)} ({_human(gone)})"
                 + (" — `tidy.py --apply` removes them with `git rm` (tracked and unchanged, so "
                    "git history keeps them)" if rv else "")
                 + f"; the reviews folder holds {_human(md)} markdown, {_human(other)} other "
                   f"(evidence, never removed)")
    lines.extend(f"    {x}" for x in rv[:10])
    if len(rv) > 10:
        lines.append("    …")
    for rel, why in items["reviews_skipped"].items():
        lines.append(f"    kept: {rel} — {why}; YOUR call (commit or discard the change first)")
    for rel, why in risk_kept.items():
        if not rel.startswith(PLANS_ARCHIVE + "/"):
            lines.append(f"    kept {rel} — {why}")
    ob = items["old_bundles"]
    if ob:
        lines.append(f"- old generated review bundles (*.bundle.md > {days} days): {len(ob)}"
                     " — `tidy.py --apply` removes them")
    ol = items["old_logs"]
    if ol:
        lines.append(f"- old dispatch/train logs & Codex receipts (> {days} days): {len(ol)}"
                     " — `tidy.py --apply` removes them")
    st = items["state_files"]
    if st or items["state_skipped"]:
        lines.append(f"- stale state files (merged or orphaned > {state_days} days): {len(st)}"
                     + (" — `tidy.py --apply` removes them with `git rm` (tracked and unchanged, so "
                        "git history keeps them)" if st else ""))
        lines.extend(f"    {x}" for x in st[:10])
        if len(st) > 10:
            lines.append("    …")
        for rel, why in items["state_skipped"].items():
            lines.append(f"    kept: {rel} — {why}; YOUR call (commit or discard the change first)")
    if items["delta"]:
        lines.append(f"- {DELTA_DIR}/ left over from a template update — `tidy.py --apply` removes it")
    w = items["worktrees"]
    if sizes if sizes is not None else with_remote:
        measured = [(p, tree_size(p)) for p in w]
        partial = not all(complete for _p, (_n, complete) in measured)
        held = f", {'≥ ' if partial else ''}{_human(sum(n for _p, (n, _c) in measured))}" if w else ""
        shown = [f"{p} ({'' if c else '≥ '}{_human(n)})" for p, (n, c) in measured]
    else:
        shown, held = [str(p) for p in w], ""
    lines.append(f"- worktrees of merged branches: {len(w)}{held}"
                 + (" — `tidy.py --apply` removes them" if w else ""))
    lines.extend(f"    {x}" for x in shown)
    for path, why in items["worktrees_kept"].items():
        lines.append(f"    kept: {path} — {why}")
    sims = items["simulators"]
    if sims is not None and (sims["unavailable"] or sims["excess_pool"] or len(sims["other_available"]) > 6):
        lines.append(
            f"- macOS simulators: {len(sims['unavailable'])} unavailable, "
            f"{len(sims['pool'])} pool, {len(sims['other_available'])} non-pool"
            + (" — `tidy.py --apply` runs `xcrun simctl delete unavailable`; "
               "`sim_pool.py prune --apply` trims excess pool slots" if sims["unavailable"] else "")
        )
    iss = items["issues"]
    if iss is None:
        lines.append(f"- open issues untouched for {days} days: (needs `gh` on PATH — not checked)")
    else:
        lines.append(f"- open issues untouched for {days} days: {len(iss)}"
                     + (f" ({'; '.join(iss[:5])}{'; …' if len(iss) > 5 else ''}) — YOUR call: "
                        f"close with a reason, or re-prioritise" if iss else ""))
    return lines, items


def _delete_remote_branches(root: Path, names: list[str]) -> int:
    """Delete merged remote branches in chunks; fall back per-branch if a chunk fails."""
    rc = 0
    chunk = 20
    for i in range(0, len(names), chunk):
        batch = names[i:i + chunk]
        print(f"tidy: $ git push origin --delete {' '.join(batch)}")
        r = subprocess.run(["git", "-C", str(root), "push", "--quiet", "--porcelain",
                            "origin", "--delete", *batch], capture_output=True, text=True)
        if r.returncode == 0:
            continue
        if len(batch) == 1:
            print(f"tidy: could not delete {batch[0]}: {r.stderr.strip()}")
            rc = 1
            continue
        for name in batch:
            r1 = subprocess.run(["git", "-C", str(root), "push", "--quiet", "origin",
                                 "--delete", name], capture_output=True, text=True)
            if r1.returncode != 0:
                print(f"tidy: could not delete {name}: {r1.stderr.strip()}")
                rc = 1
    return rc


def apply(root: Path, items: dict, days: int, *, purge_caches: bool = False) -> int:
    rc = 0
    if items["branches"]:
        if _delete_remote_branches(root, items["branches"]) != 0:
            rc = 1
    pp = root / "scripts/process/publish_and_prune.py"
    for d in items["specs"]:
        if not pp.is_file():
            print(f"tidy: {SPECS}/{d} is finished but publish_and_prune.py is not installed — "
                  f"prune by hand")
            continue
        print(f"tidy: $ python scripts/process/publish_and_prune.py {d}")
        r = subprocess.run([sys.executable, str(pp), d], cwd=str(root),
                           capture_output=True, text=True)
        print((r.stdout + r.stderr).strip())
        if r.returncode != 0:
            rc = 1
    cj = root / "scripts/process/compact_journal.py"
    if items["journal"] and cj.is_file():
        print(f"tidy: $ python scripts/process/compact_journal.py --weeks {max(1, days // 7)} --apply")
        r = subprocess.run([sys.executable, str(cj), "--weeks", str(max(1, days // 7)),
                            "--apply", "."], cwd=str(root), capture_output=True, text=True)
        print(r.stdout.strip())
        if r.returncode != 0:
            rc = 1
    for rel, why in items.get("reviews_skipped", {}).items():
        print(f"tidy: kept {rel} — {why}")
        rc = 1
    candidates = items.get("risk_candidates")
    if candidates is None:
        candidates = [f"{PLANS_ARCHIVE}/{name}" for name in items["old_archive"]] + items.get("reviews", [])
    risk_kept, scanned = _risk_retention(root, candidates)
    eligible = [rel for rel in candidates if rel not in risk_kept]
    refused = unremovable(root, eligible, literal=True)
    for rel in candidates:
        if rel in risk_kept:
            print(f"tidy: kept {rel} — {risk_kept[rel]}")
            continue
        if rel in refused or rel not in scanned:
            print(f"tidy: kept {rel} — {refused.get(rel, 'not in scanned HEAD')}")
            rc = 1
            continue
        print(f"tidy: $ git --literal-pathspecs rm -q -- {shlex.quote(rel)}")
        # A literal pathspec selects just this candidate. Unforced git rm also
        # checks staged changes after the working-byte preflight.
        from risks import literal_git_environment  # noqa: PLC0415

        r = subprocess.run(["git", "-C", str(root), "rm", "-q", "--", rel],
                           capture_output=True, text=True, env=literal_git_environment())
        if r.returncode != 0:
            print(f"tidy: kept {rel} — git rm refused: {r.stderr.strip()}")
            rc = 1
    for rel, why in items.get("state_skipped", {}).items():
        print(f"tidy: kept {rel} — {why}")
        rc = 1
    for rel in items.get("state_files", []):
        print(f"tidy: $ git rm -q -- {shlex.quote(rel)}")
        # never a plain unlink: git rm refuses an untracked or locally changed state file
        r = subprocess.run(["git", "-C", str(root), "rm", "-q", "--", rel], capture_output=True, text=True)
        if r.returncode != 0:
            print(f"tidy: could not remove {rel}: {r.stderr.strip()}")
            rc = 1
    if apply_host(root, items, purge_caches=purge_caches) != 0:
        rc = 1
    if items["delta"]:
        print(f"tidy: rm -r {DELTA_DIR}")
        try:
            shutil.rmtree(root / DELTA_DIR)
        except OSError as exc:
            print(f"tidy: could not remove {DELTA_DIR}: {exc}")
            rc = 1
    print("tidy: done — commit the tree changes as an ordinary change "
          "(\"history is pruned in a commit that says so\")")
    return rc


def collect_host_items(root: Path, days: int = 30, keep: tuple[str, ...] = DEFAULT_KEEP) -> dict:
    """Collect host-local residue only (never runs `git fetch --prune`, never calls `gh`,
    never inspects tracked repo docs/specs/journal/delta)."""
    wts = merged_worktrees(root)
    worktrees = [wt["path"] for wt, why in wts if why is None]
    return {
        "worktrees": worktrees,
        "worktrees_kept": {str(wt["path"]): why for wt, why in wts if why},
        "local_branches": merged_local_branches(root, keep, set(worktrees)),
        "train_branches": stale_train_branches(root),
        "old_bundles": old_review_bundles(root, days),
        "old_logs": old_process_logs(root, days),
        "simulators": simctl_residue(),
    }


def apply_host(root: Path, items: dict, *, purge_caches: bool = False) -> int:
    """Apply ONLY host-local cleanup — merged worktrees, merged local branches, stale
    `train/*` staging branches (never while train lock is held), untracked old bundles,
    old process logs, optional inactive worktree caches, and unavailable macOS simulators.
    Never modifies tracked files or the git index in the main checkout."""
    rc = 0
    local_branches = list(items.get("local_branches", []))
    if items.get("worktrees"):
        import dispatch as _dispatch  # noqa: E402, PLC0415  (sibling; one owner for the worktrees)
        owners = {Path(e["path"]).resolve(): e["branch"] for e in _dispatch.worktree_entries(root) if e["branch"]}
        for path in items["worktrees"]:
            branch = owners.get(Path(path).resolve())
            # v2.142 (C6): the worktree's record goes first, else it refuses every tagged intent
            # for its branch — only the run judged here, before the removal (CR r1 B3); a kept
            # one keeps the worktree and the branch for the next reap (CR r1 B5)
            if branch:
                judged = next((r for r in _dispatch.records(root) if r.get("branch") == branch), None)
                try:
                    kept = branch in (_dispatch.forget_branch(root, branch, expect=judged, wait_s=0) or set())
                except Exception as exc:  # noqa: BLE001 — host cleanup: say so, never abort
                    print(f"tidy: {branch}'s dispatch record not cleared — {exc}")
                    kept = True
                if kept:
                    print(f"tidy: kept {path} and {branch} — its dispatch record stays for the next reap")
                    local_branches = [b for b in local_branches if b != branch]
                    continue
            print(f"tidy: $ git worktree remove {path}")
            failed = _dispatch.remove_worktree(root, path, worktree_base(root))
            if failed:
                print(f"tidy: could not remove {path}: {failed}")
                rc = 1
    base_ref = worktree_base(root)
    git_env = _git_env()
    for name in local_branches:
        chk = subprocess.run(
            ["git", "-C", str(root), "merge-base", "--is-ancestor", f"refs/heads/{name}", base_ref],
            capture_output=True, text=True, env=git_env,
        )
        if chk.returncode != 0:
            print(f"tidy: kept local branch {name}: not contained in {base_ref}")
            continue
        print(f"tidy: $ git branch -D {name}")
        r = subprocess.run(["git", "-C", str(root), "branch", "-D", name],
                           capture_output=True, text=True, env=git_env)
        if r.returncode != 0:
            print(f"tidy: kept local branch {name}: {r.stderr.strip()}")
    if items.get("train_branches"):
        with _try_train_lock(root, exclusive=True) as can_prune_train:
            if can_prune_train:
                for name in items["train_branches"]:
                    print(f"tidy: $ git branch -D {name}")
                    subprocess.run(["git", "-C", str(root), "branch", "-D", name],
                                   capture_output=True, text=True, env=git_env)
    for bundle in items.get("old_bundles", []):
        try:
            rel = bundle.relative_to(root).as_posix()
        except ValueError:
            continue
        if not _is_untracked_file(root, rel):
            continue
        try:
            bundle.unlink(missing_ok=True)
        except OSError:
            pass
    for log_path in items.get("old_logs", []):
        try:
            if log_path.is_dir() and not log_path.is_symlink():
                shutil.rmtree(log_path)
            elif log_path.is_file() or log_path.is_symlink():
                log_path.unlink(missing_ok=True)
        except OSError:
            pass
    if purge_caches:
        removed_n, freed_b = purge_worktree_caches(root)
        print(f"tidy: purged {removed_n} disposable cache entry/entries in inactive worktrees "
              f"({_human(freed_b)})")
    sims = items.get("simulators")
    if sims and sims.get("unavailable"):
        print("tidy: $ xcrun simctl delete unavailable")
        r = subprocess.run(["xcrun", "simctl", "delete", "unavailable"], capture_output=True, text=True)
        if r.returncode != 0:
            print(f"tidy: could not delete unavailable simulators: {r.stderr.strip()}")
    return rc


def main() -> int:
    args = sys.argv[1:]
    if "-h" in args or "--help" in args:
        print(__doc__)
        return 0
    days = 30
    state_days = DEFAULT_STATE_DAYS
    keep = list(DEFAULT_KEEP)
    if "--days" in args:
        i = args.index("--days")
        days = int(args[i + 1])
        del args[i:i + 2]
    if "--state-days" in args:
        i = args.index("--state-days")
        state_days = int(args[i + 1])
        del args[i:i + 2]
    while "--keep" in args:
        i = args.index("--keep")
        keep.append(args[i + 1])
        del args[i:i + 2]
    do_apply = "--apply" in args
    purge_caches = "--purge-caches" in args
    positional = [a for a in args if not a.startswith("--")]
    root = Path(positional[0] if positional else ".").resolve()
    if "--tmp" in args:
        import tmp_scan  # noqa: PLC0415 (sibling; the one owner of the temp-space rule)
        project = root if _git(root, "rev-parse", "--git-dir") is not None else None
        return tmp_scan.run(project, yes="--yes" in args, host=tmp_scan.Host())
    lines, items = report(root, days, tuple(keep), state_days=state_days)
    print(f"tidy: residue report (window {days} days)")
    for ln in lines:
        print(ln)
    if not do_apply:
        print("tidy: dry run — re-run with --apply to execute the safe part "
              "(branches, finished specs, journal, old archive, old review reports, "
              "stale state files, delta dir, merged worktrees; add --purge-caches to "
              "strip disposable caches in inactive worktrees)")
        return 0
    return apply(root, items, days, purge_caches=purge_caches)


if __name__ == "__main__":
    raise SystemExit(main())
