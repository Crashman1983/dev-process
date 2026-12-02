#!/usr/bin/env python3
"""human_digest: the owner's inbound edges, as one readable page.

The process produces everything a human owner needs — staged specs, merged
plans, waiver debts, fix clusters — but scattered across issues, journals
and directories, which in practice means the owner polls nothing and reads
nothing. This aggregator turns the owner into a real node of the loop graph:
defined inputs, one page, plain language first.

Sections, in reading order:
  1. WAITING FOR YOU — specs in the influence window (no tasks.md yet, or
     unresolved [NEEDS CLARIFICATION]); each led by its Owner brief, the
     five plain-language sentences the spec template mandates.
  2. MERGED — archived plans of the last N days (slug, tier, issue), the
     pool the sampling audit draws from, with a deterministic weekly pick.
  3. OPEN DEBTS — `<gate>-waived:` lines still standing; a
     degradation is a debt with an owner (journal-state-plans.md).
  4. FIX CLUSTERS — the rule-6-across-sessions advisory, inlined from
     process_kpis.py where the telemetry module is installed.
  (5-8: test estate, screenshots, residue, red gates; below.)
  9. NEW AND IMPROVED — the `news/` fragments of the window, in the words
     news.py shows (what is new, better or fixed for a user).

Read-only; never blocks; missing sources are named, never silently empty.
Pure stdlib. Usage:
    human_digest.py [--days N] [-o FILE]
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

sys.dont_write_bytecode = True  # the reader must not dirty the tree

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_review import plan_tier  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SPECS = "specs"
PLANS_ARCHIVE = ".process-work/plans/archive"
PLANS_ACTIVE = ".process-work/plans"
DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})-")
ISSUE = re.compile(r"^\s*(?:[-*+]\s+)?[*_]*issue[*_]*\s*:\s*(\S+)",
                   re.IGNORECASE | re.MULTILINE)
MARKER = re.compile(r"\[NEEDS CLARIFICATION[^\]]*\]")
# any gate's waiver (`review-waived:`, `spec-waived:`, a local gate's `ac-waived:` …)
WAIVER = re.compile(r"^\s*(?:[-*+]\s+)?[*_]*([a-z][a-z-]*-waived)"
                    r"[*_]*\s*:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
BRIEF_HEADING = re.compile(r"^#{1,6}\s+Owner brief\b.*$", re.IGNORECASE)


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def owner_brief(text: str) -> str | None:
    """The Owner-brief section body, if the spec carries one."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if BRIEF_HEADING.match(line.strip()):
            body: list[str] = []
            for j in range(i + 1, len(lines)):
                s = lines[j]
                if re.match(r"^#{1,6}\s", s):
                    break
                if s.strip().startswith("<!--") or s.strip().endswith("-->"):
                    continue
                body.append(s.rstrip())
            b = "\n".join(body).strip()
            return b or None
    return None


def section_waiting(root: Path) -> list[str]:
    out: list[str] = []
    sdir = root / SPECS
    if not sdir.is_dir():
        return ["(no specs/ directory — nothing staged for you)"]
    for d in sorted(p for p in sdir.iterdir() if p.is_dir()):
        spec = d / "spec.md"
        if not spec.is_file():
            continue
        text = _read(spec)
        planned = (d / "tasks.md").is_file()
        markers = MARKER.findall(text)
        if planned and not markers:
            continue  # past the influence window, no open question
        im = ISSUE.search(text)
        head = f"**{d.name}**" + (f" ({im.group(1)})" if im else " (no issue ref)")
        state = "not yet planned" if not planned else "planned, but"
        if markers:
            state += f" {len(markers)} open question(s)"
        out.append(f"{head} — {state}")
        brief = owner_brief(text)
        if brief:
            out.append(brief)
        else:
            out.append("(no Owner brief in this spec — ask for one; the "
                       "template mandates it)")
        for m in markers[:5]:
            out.append(f"  - open: {m}")
        out.append("")
    return out or ["(nothing waiting — every active spec is planned and "
                   "question-free)"]


def section_merged(root: Path, days: int) -> tuple[list[str], list[str]]:
    """(lines, candidate slugs) — archived plans dated within the window."""
    out: list[str] = []
    candidates: list[str] = []
    adir = root / PLANS_ARCHIVE
    if not adir.is_dir():
        return ["(no plan archive yet)"], []
    cutoff = _dt.date.today() - _dt.timedelta(days=days)
    for p in sorted(adir.glob("*.md")):
        m = DATE_PREFIX.match(p.name)
        if not m:
            continue
        try:
            d = _dt.date.fromisoformat(m.group(1))
        except ValueError:
            continue
        if d < cutoff:
            continue
        text = _read(p)
        tier, im = plan_tier(text), ISSUE.search(text)
        tier = str(tier) if tier is not None else "?"
        issue = im.group(1) if im else "-"
        out.append(f"- {p.name} · tier {tier} · issue {issue}")
        candidates.append(p.name)
    if not out:
        out = [f"(nothing merged in the last {days} days)"]
    return out, candidates


def sampling_pick(candidates: list[str]) -> str | None:
    """Deterministic weekly pick: same ISO week, same choice — so the pick
    cannot be quietly re-rolled until a convenient slice comes up."""
    if not candidates:
        return None
    week = _dt.date.today().isocalendar()
    seed = f"{week.year}-{week.week}"
    idx = int(hashlib.sha256(seed.encode()).hexdigest(), 16) % len(candidates)
    return sorted(candidates)[idx]


def section_debts(root: Path) -> list[str]:
    out: list[str] = []
    for rel_dir in (PLANS_ACTIVE, PLANS_ARCHIVE):
        d = root / rel_dir
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.md")):
            text = _read(p)
            # a plan that declares its tracking issue owns its waivers there
            plan_owned = bool(ISSUE.search(text)
                              and re.search(r"#?\d", ISSUE.search(text).group(1)))
            for kind, reason in WAIVER.findall(text):
                owned = plan_owned or bool(re.search(r"#\d+|https?://", reason))
                tag = "" if owned else "  ← NO OWNER (link an issue)"
                out.append(f"- {rel_dir}/{p.name}: {kind.lower()}: "
                           f"{reason.strip()[:100]}{tag}")
    return out or ["(no standing waivers)"]


TEST_FILE = re.compile(
    r"(^|/)(test_[^/]+\.py|[^/]+_test\.(go|py|rb|ts|tsx|js)"
    r"|[^/]+\.(test|spec|vitest)\.(ts|tsx|js|jsx|mjs))$")


def _test_counts(root: Path, ref: str) -> tuple[int, int] | None:
    """(unit/integration files, e2e files) among tracked test files at ref.
    Split by path: anything under a directory containing 'e2e' is the
    expensive tip; everything else is base/middle."""
    # -z: a quoted non-ASCII name still counts once, but `-z` is how every
    # process tool reads names (one decoding, `_names` in check_review)
    proc = subprocess.run(["git", "ls-tree", "-r", "-z", "--name-only", ref],
                          capture_output=True, cwd=str(root))
    if proc.returncode != 0:
        return None
    unit = e2e = 0
    for f in proc.stdout.decode(errors="surrogateescape").split("\0"):
        if TEST_FILE.search(f):
            if "e2e" in f.lower():
                e2e += 1
            else:
                unit += 1
    return unit, e2e


def section_test_estate(root: Path) -> list[str]:
    """The suite is a managed asset (testing.md): its growth should be as
    visible as the fix clusters — felt slowness is usually estate growth."""
    now = _test_counts(root, "HEAD")
    if now is None:
        return ["(not a git repository — no test-estate trend)"]
    proc = subprocess.run(["git", "rev-list", "-1", "--before=14 days ago",
                           "HEAD"], capture_output=True, text=True,
                          cwd=str(root))
    base_ref = proc.stdout.strip() if proc.returncode == 0 else ""
    line = f"test files now: {now[0]} unit/integration · {now[1]} e2e"
    if base_ref:
        then = _test_counts(root, base_ref)
        if then:
            line += (f"  (14 d ago: {then[0]} · {then[1]} — "
                     f"Δ {now[0] - then[0]:+d} · {now[1] - then[1]:+d})")
    out = [line]
    out.append("E2E tests are added by risk, not by count — only for a "
               "critical flow no cheaper test evidences; a growing tip is "
               "the usual reason tests FEEL slow (testing.md, pyramid)")
    return out


def section_clusters(root: Path) -> list[str]:
    kpis = root / "scripts/process/process_kpis.py"
    if not kpis.is_file():
        return ["(telemetry module not installed — no cluster advisory)"]
    proc = subprocess.run([sys.executable, str(kpis), "clusters"],
                          capture_output=True, text=True, cwd=str(root))
    body = (proc.stdout or "").strip()
    return body.splitlines() if body else ["(cluster reader returned nothing)"]


def build(root: Path, days: int, out_dir: Path | None = None) -> str:
    lines: list[str] = []
    lines.append(f"# Owner digest — {_dt.date.today().isoformat()}")
    lines.append("")
    lines.append("One page: what waits for your judgment, what merged, what "
                 "debts stand, what patterns repeat. Everything else is "
                 "deliberately absent.")
    lines.append("")
    lines.append("## 1 · Waiting for you (influence window)")
    lines.append("")
    lines += section_waiting(root)
    lines.append("")
    lines.append(f"## 2 · Merged (last {days} days)")
    lines.append("")
    merged, candidates = section_merged(root, days)
    lines += merged
    pick = sampling_pick(candidates)
    if pick:
        lines.append("")
        lines.append(f"**Sampling audit pick (this ISO week): `{pick}`** — one "
                     f"deep, post-merge look per week keeps the gates honest "
                     f"(`verification-independence.md`, Sampling audit). The "
                     f"pick is deterministic per week: no re-rolling.")
    lines.append("")
    lines.append("## 3 · Open debts (waivers)")
    lines.append("")
    lines += section_debts(root)
    lines.append("")
    lines.append("## 4 · Repeating patterns (fix clusters)")
    lines.append("")
    lines += section_clusters(root)
    lines.append("")
    lines.append("## 5 · Test estate (managed asset)")
    lines.append("")
    lines += section_test_estate(root)
    lines.append("")
    lines.append("## 6 · What changed on screen (screenshots to open)")
    lines.append("")
    lines += section_ui_evidence(root, days, out_dir)
    checks = section_ui_checks(root)
    if checks:
        lines.append("")
        lines.append("How the UI work in flight was considered (`ui-check`; an `n/a` is yours "
                     "to question):")
        lines += checks
    lines.append("")
    lines.append("## 7 · Residue (what tidy would remove)")
    lines.append("")
    lines += section_residue(root)
    lines.append("")
    lines.append("## 8 · Gates red on this clone (and for how long)")
    lines.append("")
    lines += section_red_gates(root)
    lines.append("")
    lines.append(f"## 9 · New and improved (last {days} days)")
    lines.append("")
    lines += section_news(root, days)
    lines.append("")
    return "\n".join(lines)


def section_news(root: Path, days: int) -> list[str]:
    """What users can notice, from the `news/` fragments (news.py owns the
    form and the dates). Its failure is named here and never stops the digest."""
    if not (root / "news").is_dir():
        return ["(no news/ directory — this project keeps no change fragments yet)"]
    since = (_dt.date.today() - _dt.timedelta(days=days)).isoformat()
    try:
        import news as _news  # noqa: E402  (sibling; one owner for fragments and dates)
        cfg = _news.load_config(root)
        entries, problems = _news.collect(root)
        shown = _news.show_lines(entries, cfg, since)
    except Exception as exc:  # the digest is read-only advice: report, never crash
        return [f"(news.py failed: {type(exc).__name__}: {exc})"]
    out = [f"- {line}" for line in shown] or [f"(no news entry in the last {days} days)"]
    if problems:
        out.append(f"({len(problems)} fragment(s) malformed and left out — `python scripts/process/"
                   f"news.py check` names them: {', '.join(p.split(':')[0] for p in problems[:5])})")
    return out


def section_red_gates(root: Path) -> list[str]:
    """The gate runner's red ledger: first day each gate went red in this
    clone. A gate red for weeks is a finding nobody reads any more — the
    owner sees the age here even when no agent mentions it."""
    proc = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-dir"],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        return ["(not a git clone)"]
    gitdir = Path(proc.stdout.strip())
    if not gitdir.is_absolute():
        gitdir = root / gitdir
    ledger = gitdir / "process-red-ledger"
    if not ledger.is_file():
        return ["(no gate has been red on this clone since the last green run — or "
                "the runner never ran here)"]
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import tower as _tower  # noqa: E402  (sibling; one reader of the red ledger)
    except ImportError:
        return ["(tower.py not installed — the red ledger is read there)"]
    out: list[str] = []
    for g in _tower.red_gates(root):
        age = g["age_days"]
        why = f" ({g['reason']})" if g["reason"] else ""
        out.append(f"- **{g['gate']}** red since {g['since']} ({age} day(s)){why} — "
                   f"{'fix or waive with a named owner; a chronic red is read by nobody' if age >= 3 else 'fresh; watch it'}")
    return out or ["(ledger empty)"]


def section_residue(root: Path) -> list[str]:
    """Residue accrues where removal depends on remembering — this puts the
    counts in front of the owner every week, with the one command per item.
    tidy.py owns the measurement; the digest only shows it (offline: no
    remote fetch here, the branch count comes from the last fetch)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import tidy as _tidy  # noqa: E402  (sibling; one owner for the residue)
    except ImportError:
        return ["(tidy.py not installed)"]
    lines, _items = _tidy.report(root, 30, with_remote=False)
    lines.append("Run `python scripts/process/tidy.py` for the full report including "
                 "remote branches, `--apply` to execute the safe part.")
    return lines




def section_ui_checks(root: Path) -> list[str]:
    """The active plans' `ui-check` blocks with their counts and every
    `ui-check: n/a` line (check_ui.summary) — never stops the digest."""
    try:
        import check_ui  # noqa: PLC0415

        texts = {}
        for pattern in (".process-work/plans/*.md", "specs/*/plan.md"):
            for p in sorted(root.glob(pattern)):
                texts[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8", errors="replace")
        return check_ui.summary(root, texts)
    except Exception as exc:  # noqa: BLE001
        return [f"(ui-check summary unreadable: {exc})"]


def _shot_url(root: Path, rel: str, out_dir: Path | None) -> str:
    """Where the owner opens a screenshot: the blob view on GitHub in CI, the
    path relative to the written digest with `-o`, else the repository path."""
    server, repo, sha = (os.environ.get(k) for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_SHA"))
    if server and repo and sha:
        return f"{server.rstrip('/')}/{repo}/blob/{sha}/{quote(rel)}"
    if out_dir is not None:
        return quote(os.path.relpath(root / rel, out_dir).replace(os.sep, "/"))
    return quote(rel)


def _na_reasons(root: Path, ref: str, days: int) -> list[str]:
    """Every reasoned `ui-check: n/a` of the window: commit messages on `ref`
    and the archived plans dated in the window."""
    import ui_evidence  # noqa: PLC0415

    reasons: list[str] = []
    proc = subprocess.run(["git", "-C", str(root), "log", f"--since={days} days ago",
                           "--format=%B%x00", ref, "--"], capture_output=True)
    texts = proc.stdout.decode("utf-8", "replace").split("\0") if proc.returncode == 0 else []
    cutoff = _dt.date.today() - _dt.timedelta(days=days)
    adir = root / PLANS_ARCHIVE
    for p in sorted(adir.glob("*.md")) if adir.is_dir() else []:
        m = DATE_PREFIX.match(p.name)
        try:
            if m and _dt.date.fromisoformat(m.group(1)) >= cutoff:
                texts.append(_read(p))
        except ValueError:
            continue
    for text in texts:
        for m in ui_evidence._NA_LINE.finditer(text):
            reason = (m.group("reason") or "").strip()
            if re.search(r"\w", reason) and reason not in reasons:
                reasons.append(reason)
    return reasons


def _baselines(root: Path, days: int) -> dict[str, int]:
    """{directory: count} of images outside `.process-work/reviews/` added or
    changed in the window — what the visual tests now accept as correct."""
    import ui_evidence  # noqa: PLC0415

    # -z: without it a screenshot under a non-ASCII path is printed quoted
    proc = subprocess.run(["git", "-C", str(root), "log", "-z", f"--since={days} days ago",
                           "--name-only", "--format=", "--diff-filter=AM", "--",
                           "*.png", "*.jpg", "*.jpeg", "*.webp", "*.gif"], capture_output=True)
    by_dir: dict[str, int] = {}
    seen: set[str] = set()
    for path in proc.stdout.decode(errors="surrogateescape").split("\0"):
        path = path.strip("\n")
        if not path or path in seen or not ui_evidence.IMAGE_RE.search(path):
            continue
        seen.add(path)
        if path.startswith(ui_evidence.EVIDENCE_DIR + "/"):
            continue
        by_dir[str(Path(path).parent)] = by_dir.get(str(Path(path).parent), 0) + 1
    return by_dir


def section_ui_evidence(root: Path, days: int, out_dir: Path | None = None) -> list[str]:
    """The owner's success check for UI work: every before/after pair whose
    pixels changed, first seen on the integration ref in the window, by day
    and story; then the `n/a` reasons and the pixel baselines. Pairs with no
    visible change are left out (the owner's rule, #495). Never stops the digest."""
    try:
        import ui_evidence  # noqa: PLC0415

        ref = ui_evidence.integration_ref(root)
        rows = ui_evidence.changes(root, ref, days)
        reasons = _na_reasons(root, ref, days)
        baselines = _baselines(root, days)
    except Exception as exc:  # noqa: BLE001 — a digest never stops on one section
        if type(exc).__name__ == "GitFailed":
            return ["(no git history to read screenshots from)"]
        return [f"(screenshots unreadable: {type(exc).__name__}: {exc})"]
    out: list[str] = []
    if rows:
        out.append(f"**{len(rows)} screen(s) changed visibly** — open the AFTER picture; "
                   f"the BEFORE is beside it:")
        day = story = None
        for r in rows:
            if r["day"] != day:
                day, story = r["day"], None
                out += ["", f"**{day}**"]
            if r["story"] != story:
                story = r["story"]
                out.append(f"- {story}")
            links = []
            for side in ("after", "before"):
                if r[side]:
                    links.append(f"[{side}]({_shot_url(root, r[side], out_dir)})")
            note = "" if r["verdict"].get("measured") else " (not measured)"
            line = f"  - **{r['rest']}**{note} — {' · '.join(links)}"
            if out_dir is not None and r["after"]:
                line += f" ![after]({_shot_url(root, r['after'], out_dir)})"
            out.append(line)
    else:
        out.append(f"(no visible screen change in the last {days} days — for merged UI "
                   f"stories that is itself worth a question: DoD D8 asks for a "
                   f"before/after pair)")
    if reasons:
        out += ["", "UI touched without screenshots (the `n/a` reasons — yours to question):"]
        out += [f"- {r}" for r in reasons[:20]]
    if baselines:
        out += ["", f"**Pixel baselines changed ({sum(baselines.values())} file(s))** — what "
                    f"the visual tests now accept as correct, by directory:"]
        out += [f"- {n} in {d}/" for d, n in sorted(baselines.items(), key=lambda kv: -kv[1])[:12]]
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="owner digest (read-only)")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("-o", dest="out")
    ap.add_argument("root", nargs="?", default=str(ROOT))
    args = ap.parse_args()
    out_dir = Path(args.out).resolve().parent if args.out else None
    digest = build(Path(args.root).resolve(), args.days, out_dir)
    if args.out:
        Path(args.out).write_text(digest, encoding="utf-8")
        print(f"digest written to {args.out}")
    else:
        print(digest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
