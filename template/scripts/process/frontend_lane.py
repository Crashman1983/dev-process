#!/usr/bin/env python3
"""Judge an opted-in frontend lane from committed policy and pinned evidence."""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import unicodedata
from enum import IntEnum
from pathlib import Path, PurePosixPath
from typing import NamedTuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_review as review  # noqa: E402
import testing_config  # noqa: E402
import ui_evidence as ui  # noqa: E402
from attest_evidence import report_artifact  # noqa: E402
from markdown_read import ODD_LINE_ENDS  # noqa: E402
from process_git import git_bytes, path_matches  # noqa: E402
from quiet import is_protected_path  # noqa: E402

SUFFIXES = frozenset("""
    .js .jsx .mjs .cjs .ts .tsx .mts .cts .css .scss .sass .less .vue .svelte
    .astro .html .svg .png .jpg .jpeg .webp .avif .gif .ico .woff .woff2
""".split())
MANIFESTS = frozenset("""
    package.json package-lock.json npm-shrinkwrap.json yarn.lock .yarnrc.yml
    pnpm-lock.yaml pnpm-workspace.yaml bun.lock bun.lockb .npmrc deno.json deno.jsonc deno.lock
""".split())
RESERVED = frozenset({".process-work", review.SPECS_DIR, "news", "changelog.d"})
JOURNAL = re.compile(rf"{re.escape(review.JOURNAL_DIR)}/(?:[^/]+/)?(\d{{4}}-\d{{2}}-\d{{2}})\.md")
STEM = re.compile(r"(\d{4}-\d{2}-\d{2})-([a-z][a-z0-9-]{0,47})")
REPORT = "fast-review-r1.md"
# An info string can contain backticks only on a tilde fence.
REQUEST_FENCE = re.compile(r"(?m)^(~{3,}(?!~)|`{3,}(?=[^`\r\n]*\n))[^\r\n]*\n(?s:.+?)\n\1\n")


class Verdict(NamedTuple):
    ok: bool
    reasons: list[str]
    suite: str | None


class _Refusal(ValueError):
    """The input was readable and does not qualify."""


class _Status(IntEnum):
    GREEN = 0
    REFUSED = 1
    UNREADABLE = 2


class _Paths(NamedTuple):
    active: str
    archive: str
    plan: str
    stem: str
    evidence: str
    report: str
    journal: str | None
    captures: set[str]
    product: set[str]


def _need(condition, reason: str) -> None:
    if not condition:
        raise _Refusal(reason)


def _text(root: Path, entry: tuple[str, str, str] | None, what: str) -> str:
    if entry is None:
        raise ui.GitFailed(f"{what} is missing")
    texts = review._blob_texts(root, [entry[1]], strict=True)
    if entry[1] not in texts:
        raise ui.GitFailed(f"cannot read {what}")
    return texts[entry[1]]


def _policy(root: Path, base: str) -> tuple[dict, dict | None]:
    entry = ui._entry(root, base, testing_config.CONFIG)
    _need(entry is not None, f"{testing_config.CONFIG} is absent at base")
    _need(entry[0] in ui.REGULAR_MODES, f"{testing_config.CONFIG} is not a regular file")
    text = _text(root, entry, testing_config.CONFIG)
    try:
        config = testing_config.parse(json.loads(text))
    except (ValueError, RecursionError) as exc:
        raise _Refusal(f"{testing_config.CONFIG}: {exc}") from exc
    _need("frontend_lane" in config, "frontend_lane is not configured at base")
    _need(config.get("ui_live_acceptance") is True, "ui_live_acceptance is off at base")
    fixture = config.get("ui_fixture", {})
    return config["frontend_lane"], fixture if "generator" in fixture else None


def _date(value: str) -> bool:
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _fold(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


def _changes(root: Path, old: str, new: str) -> set[str]:
    paths = set()
    for path, reference in ui._changed_exact(root, old, new):
        _need(not any(0xDC80 <= ord(char) <= 0xDCFF for char in path),
              f"non-UTF-8 path {path!r}")
        _need(not reference, f"{path}: symlink or gitlink changed")
        paths.add(path)
    return paths


def _paths(root: Path, base: str, tip: str, policy: dict, fixture: dict | None) -> _Paths:
    paths = _changes(root, base, tip)
    denies = [_fold(glob) for key in ("contract", "dependencies", "excluded")
              for glob in policy.get(key, ())]
    product, records = set(), set()
    normalized_gate_files = {_fold(path) for path in review.GATE_FILES}
    for path in sorted(paths):
        folded = _fold(path)
        directory, _, name = folded.rpartition("/")
        _need(not (is_protected_path(folded) or folded in normalized_gate_files
                   or folded == testing_config.CONFIG or name in MANIFESTS),
              f"{path}: protected process or dependency input")
        _need(not any(path_matches(glob, folded) for glob in denies), f"{path}: excluded by base policy")
        root_news = not directory and (name in ("news.md", "changelog.md")
                                       or name.startswith(("news-", "changelog-")) and name.endswith(".md"))
        if folded.split("/", 1)[0] in RESERVED or root_news:
            records.add(path)
        else:
            _need(PurePosixPath(path).suffix.lower() in SUFFIXES
                  and any(path_matches(glob, path) for glob in policy["paths"]),
                  f"{path}: outside the frontend path or format boundary")
            product.add(path)

    _need(product, "no frontend product path changed")
    plans = sorted(p for p in records if review.record_kind(p) in ("plan", "plan-archive"))
    _need(len(plans) == 1, f"expected one new work plan; found {', '.join(plans) or 'none'}")
    plan = plans[0]
    stem = review.plan_stem(plan)
    match = STEM.fullmatch(stem)
    _need(match and _date(match[1]), f"{plan}: a dated try-out plan is required")
    slug = match[2]
    active = f"{review.PLANS_ACTIVE}/{stem}.md"
    archive = f"{review.PLANS_ARCHIVE}/{stem}.md"
    _need(plan in (active, archive), f"{plan}: plan is outside the direct record homes")
    for rel in (active, archive):
        _need(ui._entry(root, base, rel) is None, f"{rel}: plan already exists at base")
        if rel != plan:
            _need(ui._entry(root, tip, rel) is None, f"{rel}: active/archive plan collision")
    for home in (review.PLANS_ACTIVE, review.SPECS_DIR):
        for _, _, rel in ui.tree_entries(root, base, home):
            if review.record_kind(rel) in (*review.PLAN_KINDS, "plan-archive"):
                _need(_fold(review.DATE_PREFIX.sub("", review.plan_stem(rel))) != _fold(slug),
                      f"{rel}: existing plan shares the evidence slug {slug}")
    evidence = f"{ui.EVIDENCE_DIR}/{slug}"
    report = f"{evidence}/{REPORT}"
    for key in (slug, stem):
        rel = f"{ui.EVIDENCE_DIR}/{key}"
        _need(ui._entry(root, base, rel) is None, f"{rel}: evidence already exists at base")
    captures = set()
    journal = None
    for path in sorted(records):
        at_tip = ui._entry(root, tip, path)
        _need(at_tip is not None and at_tip[0] == "100644",
              f"{path}: a lane record must be a non-executable regular file at tip")
        if path in (plan, report):
            continue
        if shard := JOURNAL.fullmatch(path):
            previous = ui._entry(root, base, path)
            _need(journal is None and _date(shard[1]) and review.record_kind(path) == "journal"
                  and (previous is None or previous[0] == "100644"),
                  f"{path}: expected one regular dated journal shard")
            journal = path
            continue
        parent, _, name = path.rpartition("/")
        pair = ui.pair_key(name)
        _need(parent == evidence and (pair and pair[1] in policy["screens"]
                                      or name == ui.FIXTURE_FILE and fixture is not None),
              f"{path}: outside the work's allowed records")
        captures.add(path)
    return _Paths(active, archive, plan, stem, evidence, report, journal, captures, product)


def _stub(root: Path, sha: str, paths: _Paths) -> str:
    text = _text(root, ui._entry(root, sha, paths.active), paths.active)
    visible = [line for line in review._unfenced(text).splitlines() if line.strip()]
    _need(review.plan_tier(text) in (0, 1)
          and len(visible) in (3, 4)
          and visible[0].startswith("# ")
          and review.TIER_DECL.fullmatch(visible[1])
          and (len(visible) == 3 or visible[2] in ("## Anlass", "## Request"))
          and visible[-1] == "## Decisions"
          and REQUEST_FENCE.search(text)
          and review.fenced_lines(text)[1] is None,
          f"{paths.active}: expected the Tier 0–1 stub with a fenced request and empty Decisions")
    return text


def _history(root: Path, base: str, tip: str, paths: _Paths) -> tuple[str, str, str, str]:
    history = list(ui._plan_ancestry(root, base, tip, paths.plan))
    staged = paths.plan == paths.archive
    _need(len(history) == (5 if staged else 4) and history[0][0] == tip,
          "expected stub → keep → acceptance → attestation on the pinned base")
    if staged:
        merge, _, _, parents = history.pop(0)
        attestation = history[0][0]
        _need([p[0] for p in parents] == [base, attestation]
              and _changes(root, attestation, merge) == {paths.active, paths.archive},
              "staging must only archive the active stub in a merge of base and attestation")
        active = ui._entry(root, attestation, paths.active)
        archive = ui._entry(root, merge, paths.archive)
        _need(active and archive and active[:2] == archive[:2],
              "the staging archive changed the active stub")
    newer = [row[0] for row in history]
    for row, parent in zip(history, [*newer[1:], base]):
        _need(row[1] == paths.active and [p[:2] for p in row[3]] == [(parent, paths.active)],
              "the passenger must have one parent per commit on the pinned base")
    e, a, h, s = newer
    _need(_changes(root, base, s) == {paths.active}, "the stub commit must add only the active stub")
    _need(_changes(root, s, h) == paths.product | paths.captures,
          "the keep commit must hold exactly the product change and captures")
    _need(_changes(root, h, a) == {paths.active}, "acceptance must change only the active stub")
    _need(paths.journal and _changes(root, a, e) == {paths.report, paths.journal}
          and ui._entry(root, a, paths.report) is None,
          "attestation must append one journal shard and add the fast-review report")
    return s, h, a, e


def _captures(root: Path, base: str, head: str, paths: _Paths, policy: dict, fixture: dict | None) -> None:
    entries = [row for row in ui.tree_entries(root, head, paths.evidence) if row[2] in paths.captures]
    images = [row for row in entries if ui.pair_key(PurePosixPath(row[2]).name)]
    keys = [ui.pair_key(PurePosixPath(row[2]).name) for row in images]
    expected = {(side, screen) for side in ("before", "after") for screen in policy["screens"]}
    _need(set(keys) == expected and len(keys) == len(expected),
          "keep requires one unambiguous before/after pair for every configured screen")
    base_blobs = {sha for _, sha, _ in ui.tree_entries(root, base, None)}
    void = {sha for tree in (base, head) for _, sha, path in ui.tree_entries(root, tree, ui.VOID_DIR)
            if ui.IMAGE_RE.search(path)}
    pairs = ui.judged_pairs(root, head, [paths.evidence], base_blobs, void, images)
    _need(len(pairs) == len(policy["screens"]) and all(pair.before_path for pair in pairs),
          "the configured captures must be fresh pairs without void images")
    independent = set()
    for pair in pairs:
        hashes = {pair.before_blob, pair.after_blob}
        _need(not independent & hashes, "one capture blob is shared by multiple screen IDs")
        independent.update(hashes)
    contents = ui.blobs(root, [sha for _, sha, _ in entries], strict=True)
    for _, sha, path in entries:
        if sha not in contents:
            raise ui.GitFailed(f"cannot read capture blob {path}")
        if path.endswith("/" + ui.FIXTURE_FILE):
            contents[sha].decode("utf-8")
        else:
            problem = ui.structure_problem(contents[sha])
            _need(problem is None, f"{path}: {problem}")
    if fixture is not None:
        manifest = next((row for row in entries if row[2] == f"{paths.evidence}/{ui.FIXTURE_FILE}"), None)
        problem = ui.fixture_problem(manifest, contents[manifest[1]] if manifest else None, fixture)
        _need(problem is None, problem)


def _fast_report(text: str, paths: _Paths, base: str, head: str) -> None:
    headers = review.report_header(text)
    raw: dict[str, list[str]] = {}
    for line in review._unfenced(text).splitlines():
        if not line.strip():
            break
        if claim := review._REPORT_KEY.match(line):
            raw.setdefault(claim[1].lower(), []).append(review.ref_token(claim[2]))
    _need(raw.get("work") == [paths.stem] and raw.get("review") == ["pass"]
          and all(headers.get(k) == [v] for k, v in (("phase", "code"), ("round", "1"), ("review", "pass"))),
          "fast-review report must name this work, code phase, round 1 and pass once")
    artifacts = report_artifact(text.encode("utf-8"))
    fields = [token.partition("=") for token in artifacts[0].split()] if len(artifacts) == 1 else []
    _need(fields and all(sep and key and value for key, sep, value in fields)
          and len({key for key, _, _ in fields}) == len(fields),
          "fast-review report must have one artifact header without duplicate claims")
    bounds = review.report_artifact(text)
    _need(bounds.get("base") == base and bounds.get("head") == head,
          "fast-review report artifact must bind the pinned base and kept head")


def _fast_review(root: Path, base: str, head: str, accepted: str, tip: str,
                 paths: _Paths, stub: str) -> None:
    shard = paths.journal
    previous = ui._entry(root, accepted, shard)
    before = _text(root, previous, shard) if previous else ""
    after = _text(root, ui._entry(root, tip, shard), shard)
    _need(after.startswith(before) and (not before or before.endswith("\n")),
          "the journal must append at a complete LF line boundary")
    suffix = after[len(before):]
    if not before:
        heading = f"# {PurePosixPath(shard).stem}\n\n"
        _need(suffix.startswith(heading), "a new journal shard needs its dated heading")
        suffix = suffix[len(heading):]
    size = rf"SIZE work={re.escape(paths.stem)} round=1 lines=[0-9]+ files=[0-9]+"
    _need(not ODD_LINE_ENDS.search(suffix) and re.fullmatch(rf"REVIEW [^\r\n]+\n(?:{size}\n)?", suffix),
          "attestation may append only one REVIEW line and its optional SIZE line")
    parsed, errors = review.parse_review_lines(suffix)
    _need(len(parsed) == 1 and not errors, "invalid REVIEW line")
    record = parsed[0][1]
    expected = {"work": paths.stem, "tier": "1", "round": "1", "verdict": "pass", "base": base, "head": head}
    _need(all(record.get(k) == v for k, v in expected.items()) and record.get("mode", "full") == "full"
          and re.fullmatch(r"gemini-.+", record["model"])
          and {"bundle", "non-implementing"} <= set(record["independence"].split(",")),
          "expected one full independent Gemini round-1 pass for the pinned kept artifact")

    # The shared range reader compares journal identities. Read its inputs strictly
    # first so an invalid encoding cannot hide a prior attempt.
    journals = {sha for ref in (base, tip) for _, sha in review._journal_blobs(root, ref, strict=True)}
    review._blob_texts(root, sorted(journals), strict=True)
    records = review.range_records(root, base, tip)
    work_ids = review._plan_work_ids(paths.stem, review._unfenced(stub), include_dedated=True)
    ids = {review.work_key(work) for work in work_ids}
    _need(records.added == [record]
          and not any(review.work_key(old["work"]) in ids for old in records.at_base),
          "the journal already carries a review attempt for this work or adds another review")
    prior_plans = review._record_blobs(root, review.PLAN_KINDS + ("plan-archive",), base)
    if prior_plans is None:
        raise ui.GitFailed("cannot read the base plans")
    texts = review._blob_texts(root, [sha for _, sha, _ in prior_plans], strict=True)
    for rel, sha, _ in prior_plans:
        _need(not any(review.work_key(old["work"]) in ids for _, old in review.parse_review_lines(texts[sha])[0]),
              f"{rel}: an earlier review attempt names this work")
    _fast_report(_text(root, ui._entry(root, tip, paths.report), paths.report), paths, base, head)


def _evaluate(root: Path, base: str | None, tip: str, *, paths_only: bool = False,
              config: bool = False) -> tuple[_Status, Verdict]:
    try:
        tip = ui._commit_id(root, tip, "cannot read the candidate tip")
        if base is None:
            base = review.merge_base(root, tip, strict=True)
            _need(base is not None, "cannot resolve a proper integration fork; supply --base")
        base = ui._commit_id(root, base, "cannot read the integration base")
        policy, fixture = _policy(root, base)
        if config:
            print(json.dumps(policy, indent=2))
        else:
            paths = _paths(root, base, tip, policy, fixture)
            if not paths_only:
                s, h, a, e = _history(root, base, tip, paths)
                stub = _stub(root, s, paths)
                _captures(root, base, h, paths, policy, fixture)
                plan = _text(root, ui._entry(root, tip, paths.plan), paths.plan)
                accepted = ui.live_acceptance(root, paths.plan, tip, base=base)
                if not accepted.counts and any(r.startswith("the record cannot be read") for r in accepted.reasons):
                    # The shared reader reports record syntax and Git failures together.
                    if accepted.line is not None:
                        try:
                            ui._live_fields(accepted.line)
                        except ValueError as exc:
                            raise _Refusal(f"invalid LIVE-ACCEPT: {exc}") from exc
                    raise ui.GitFailed("; ".join(accepted.reasons))
                _need(accepted.counts and accepted.commit == a,
                      "; ".join(accepted.reasons) or "LIVE-ACCEPT does not stand at its pinned acceptance commit")
                remaining = [line for line in review._unfenced(plan).splitlines()
                             if line.strip() and line != accepted.line]
                _need(remaining == [line for line in review._unfenced(stub).splitlines() if line.strip()],
                      "acceptance inserted content besides the LIVE-ACCEPT record")
                _fast_review(root, base, h, a, e, paths, stub)
    except _Refusal as exc:
        return _Status.REFUSED, Verdict(False, [str(exc)], None)
    except (ui.GitFailed, review.GitReadError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
        return _Status.UNREADABLE, Verdict(False, [str(exc)], None)
    return _Status.GREEN, Verdict(True, [], None if paths_only else policy["suite"])


def eligibility(root: Path, base: str, tip: str) -> tuple[bool, list[str]]:
    """The path/config result at keep, before the fast review exists."""
    _, result = _evaluate(root, base, tip, paths_only=True)
    return result.ok, result.reasons


def verdict(root: Path, base: str, tip: str) -> Verdict:
    """Full lane verdict for the active passenger or its single staged archive merge."""
    return _evaluate(root, base, tip)[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check")
    config = sub.add_parser("config")
    for command in (check, config):
        command.add_argument("--base")
        command.add_argument("--tip", default="HEAD")
    check.add_argument("--paths-only", action="store_true")
    args = parser.parse_args(argv)
    top = git_bytes(Path.cwd(), "rev-parse", "--show-toplevel", timeout=120)
    if not top:
        print("frontend-lane: cannot resolve the Git worktree root", file=sys.stderr)
        return int(_Status.UNREADABLE)
    root = Path(os.fsdecode(top.removesuffix(b"\n")))
    status, result = _evaluate(root, args.base, args.tip, paths_only=getattr(args, "paths_only", False),
                               config=args.command == "config")
    if result.ok and args.command == "check":
        print("frontend-lane: eligible" if args.paths_only else "frontend-lane: pass")
    for reason in result.reasons:
        print(f"frontend-lane: {reason}", file=sys.stderr)
    return int(status)


if __name__ == "__main__":
    raise SystemExit(main())
