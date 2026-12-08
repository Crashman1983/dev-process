#!/usr/bin/env python3
"""Write and check the opt-in form of plans and review reports."""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

sys.dont_write_bytecode = True
import attest  # noqa: E402
import attest_evidence as ev  # noqa: E402
import check_review as review  # noqa: E402
import gate_events  # noqa: E402
from check_plan_structure import _heading_level, _is_proof  # noqa: E402
from markdown_read import ambiguity_problem, blanked, headings, visible_lines  # noqa: E402
from process_git import FileLock, git_environment  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
REPORT_MARKER = "<!-- form:report v1 -->"
ACCEPTANCE = "## Acceptance"
_MODEL = re.compile(review._REPORT_FIELD.format(keys="model"), re.IGNORECASE)
_BUNDLE_WRITER = re.compile(
    r"^[ \t]+python scripts/process/form\.py report new [^\r\n]*", re.MULTILINE)
_BUNDLE_ROUND = re.compile(r"(?:^|[ \t])--round[ \t]+([0-9]+)(?=[ \t]|$)")
_UNSAFE = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029\ufeff\ufffd]|<!--|-->")
_PLACEHOLDER = re.compile(review.PLACEHOLDER + r"\S")
_FIELD_PLACEHOLDER = re.compile(r"<(?:trigger|system|response|path|test|id|issue|reason|name|model)>")


class Findings(ValueError):
    """The check ran and found invalid form."""


def _report_layout(raw: str) -> tuple[list[str], int, int]:
    lines = raw.splitlines()
    sep = next((i for i, line in enumerate(lines) if not line.strip()), len(lines))
    markers = ev.marker_lines(lines, "report")
    if (markers != [sep + 2] or lines[sep + 1] != REPORT_MARKER
            or not ev.marker_visible(lines, sep + 2)):
        raise Findings("report needs one visible form marker immediately after the header separator")
    shown, continued = blanked(raw)
    atx = [h.lineno for h in headings(raw) if h.text.casefold() == "acceptance"]
    setext = [i for i, line in enumerate(shown) if i > 0 and shown[i - 1].strip().casefold() == "acceptance"
              and re.fullmatch(r" {0,3}(?:=+|-+)[ \t]*", line)
              and _heading_level(shown, i, set(), continued) is not None]
    if (len(atx) != 1 or setext or atx[0] <= sep + 2 or lines[atx[0] - 1] != ACCEPTANCE):
        raise Findings("report needs exactly one final `## Acceptance` section")
    return lines, sep, atx[0]


def _check_report(rel: str, raw: str, data: bytes) -> None:
    if not ev.form_encoding_ok(raw):
        raise Findings("report needs UTF-8 without BOM or replacement characters")
    lines, sep, acceptance = _report_layout(raw)
    if problem := ambiguity_problem(raw):
        raise Findings(problem)
    header = "\n".join(lines[:sep])
    visible_header = review.readable(header)
    if visible_header != header or "<!--" in header or "-->" in header:
        raise Findings("all report header fields must be visible and outside comments and fences")
    fields = review.report_header(visible_header, strict=True)
    declared: dict[str, list[str]] = {}
    for line in lines[:sep]:
        if m := review._REPORT_KEY.fullmatch(line):
            declared.setdefault(m[1].lower(), []).append(m[2].strip())
    for key in ("work", "review"):
        values = fields.get(key, [])
        if len(declared.get(key, ())) != 1 or len(values) != 1 or not values[0]:
            raise Findings(f"expected exactly one nonempty `{key}:` header field")
    models = [m[2].strip() for line in lines[:sep] if (m := _MODEL.fullmatch(line))]
    if len(models) != 1 or not models[0]:
        raise Findings("expected exactly one nonempty `model:` header field")
    for key, allowed in (("phase", ("plan", "code")), ("verdict", ("pass", "block"))):
        values = declared.get(key, [])
        if values and (len(values) != 1 or fields.get(key) != [review.ref_token(values[0])]
                       or fields[key][0] not in allowed):
            raise Findings(f"expected one `{key}:` header field with value {' or '.join(allowed)}")
    rounds = declared.get("round", [])
    if rounds:
        value = review.ref_token(rounds[0])
        if len(rounds) != 1 or fields.get("round") != [value] or attest.report_round(value) is None:
            raise Findings("expected one positive `round:` header field")
    artifact = review.report_artifact(visible_header, strict=True)
    base, head = artifact.get("base", ""), artifact.get("head", "")
    snap = SimpleNamespace(files=(ev.SnapFile(rel, data, None),))
    ranges, problems = attest.report_ranges(snap)
    if problems or not all(review.GIT_SHA.fullmatch(sha) for sha in (base, head)) \
            or ranges != [(rel, base, head)]:
        raise Findings("expected one visible `artifact:` header with full base and head SHAs")

    seen: dict[str, list[str]] = {}
    visible = dict(visible_lines(raw))
    for n, line in enumerate(lines[acceptance:], acceptance + 1):
        if not line.strip():
            continue
        row = ev.AC_LINE.fullmatch(line)
        if not row or not row["id"].isascii() or visible.get(n) != line:
            raise Findings(f"line {n} in Acceptance must be a visible AC row")
        key, body = ev.ac_key(row), row["body"]
        if (body != "unproven" and not ev._STRUCK_CONFIRMED.match(body)
                and not ev.form_test_ref(body, quoted=False)):
            raise Findings(f"line {n} in Acceptance needs one complete PATH::TEST, struck, or unproven")
        seen.setdefault(key, []).append(body)
    if seen != ev._claims([review.readable(raw)]):
        raise Findings("put every evidence row inside the final Acceptance section")


def form_findings(rel: str, data: bytes) -> list[str]:
    """Check intrinsic form only, from the caller's already fixed bytes."""
    if ev.plan_form_path(rel):
        return ev.criteria_block(data.decode("utf-8", errors="replace"), rel)[1]
    if ev.riding_report_path(rel):
        raw = data.decode("utf-8", errors="replace")
        if ev.marker_lines(raw.splitlines(), "report"):
            try:
                _check_report(rel, raw, data)
            except Findings as exc:
                return [f"{rel}: form {exc}"]
    return []


def _pinned_plan(root: Path, work: str, tip: str) -> tuple[str, str]:
    if not review.GIT_SHA.fullmatch(tip) or attest._full_or_none(root, tip) is None:
        raise ValueError(f"unreadable tip {tip!r} — pass a full commit SHA present in this clone")
    state, rel, raw, _ = ev._plan(root, {review.work_key(work)}, tip, work=work,
                                  ignore_design=True, strict_identity=True)
    if state == "ambiguous":
        raise ValueError(f"ambiguous work {work!r}: {rel} — pass an exact full plan slug")
    if state != "ok":
        raise ValueError(f"{state} plan {rel or repr(work)} at {tip[:12]}")
    return rel, raw


def validate_work(root: Path, *, work: str, tip: str) -> list[str]:
    """Check one plan at the pinned commit. Registry policy belongs to the gate runner."""
    rel, raw = _pinned_plan(root, work, tip)
    return ev.criteria_block(raw, rel)[1] if ev.plan_form_path(rel) else []


def _git(root: Path, *args: str) -> bytes:
    proc = subprocess.run(["git", "-C", str(root), *args], env=git_environment(),
                          capture_output=True, check=False)
    if proc.returncode:
        raise OSError(f"git {' '.join(args)}: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout


def _staged_findings(root: Path) -> list[str]:
    # A rename is an add at its destination and a deletion at its source.
    changed = _git(root, "diff", "--cached", "--no-renames", "--name-only", "-z",
                   "--diff-filter=AMRTU", "--")
    paths = [rel for rel in os.fsdecode(changed).split("\0")
             if ev.plan_form_path(rel) or ev.riding_report_path(rel)]
    if not paths:
        return []
    entries = ev._entries(os.fsdecode(_git(root, "--literal-pathspecs", "ls-files", "-s", "-z", "--", *paths)))
    findings = []
    for rel in paths:
        mode, oid = entries.get(rel, ("", ""))
        if mode not in ("100644", "100755") or not review.GIT_SHA.fullmatch(oid):
            raise OSError(f"{rel}: expected a regular stage-zero blob — resolve or restage this path")
        try:
            data = _git(root, "cat-file", "blob", oid)
        except OSError as exc:
            raise OSError(f"{rel}: cannot read staged blob — {exc}") from exc
        findings += form_findings(rel, data)
    return findings


def _path(root: Path, path: str, *, plan: bool, write: bool = False) -> str:
    rel, why = ev._repo_rel(root, Path(path))
    if rel is None:
        raise OSError(why)
    if plan:
        if not ev.plan_form_path(rel) or (write and review.record_kind(rel) != "plan"):
            raise ValueError(f"{rel}: use a regular {'active ' if write else ''}plan under {review.PLANS_ACTIVE}")
    elif not (ev._is_report_path(rel) if write else ev.riding_report_path(rel)):
        raise ValueError(f"{rel}: use a report under {review.REVIEW_REPORTS}"
                         + (" with a portable .md path" if write else ""))
    return rel


class Source(NamedTuple):
    data: bytes
    ident: tuple[int, int]
    mode: int


def _source(root: Path, rel: str) -> Source:
    checked, data, ident = ev._repo_file(root, root / rel, may_be_missing=False)
    if checked is None:
        raise OSError(data)
    st = (root / rel).lstat()
    if (st.st_dev, st.st_ino) != ident:
        raise OSError(f"{rel}: source changed while it was read")
    return Source(data, ident, stat.S_IMODE(st.st_mode))


def _decode(data: bytes) -> str:
    raw = data.decode("utf-8")
    if not ev.form_encoding_ok(raw):
        raise ValueError("use UTF-8 without BOM or replacement characters")
    return raw


def _require_form(rel: str, data: bytes) -> None:
    if findings := form_findings(rel, data):
        raise Findings("\n".join(findings))


def _publish(root: Path, rel: str, data: bytes, old: Source | None = None) -> None:
    _require_form(rel, data)
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".form-", delete=False) as output:
            tmp = Path(output.name)
            output.write(data)
        if old is None:
            checked, why = ev._repo_rel(root, path)
            if checked is None:
                raise OSError(why)
            os.link(tmp, path)  # completed file, exclusive publication
        else:
            os.chmod(tmp, old.mode)
            if _source(root, rel) != old:
                raise OSError(f"{rel}: source changed before publication — retry with its current bytes")
            os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _line(value: str, field: str) -> str:
    if _UNSAFE.search(value) or _FIELD_PLACEHOLDER.search(value) or not _PLACEHOLDER.match(value.strip()):
        raise Findings(f"{field} needs one nonempty line without placeholders or comment delimiters")
    return value.strip()


def _id(value: str) -> str:
    match = ev.AC_ID.fullmatch(value) or ev.AC_ID.fullmatch(f"AC-{value}")
    if not match or not value.isascii():
        raise Findings(f"invalid AC id {value!r} — use an ASCII id such as AC-1")
    return ev.ac_key(match)


def _test(value: str) -> str:
    body = f"`{_line(value, 'test reference')}`"
    if not ev.form_test_ref(body, quoted=True) or not _is_proof(body):
        raise Findings("use one complete PATH::TEST that both evidence readers can read")
    return body


def _ending(raw: str) -> str:
    newline = re.search(r"\r?\n", raw)
    return newline[0] if newline else "\n"


def _append(raw: str, text: str, nl: str, *, blank: bool = False) -> str:
    if raw and not raw.endswith(("\r", "\n")):
        raw += nl
    if blank and raw and raw.splitlines()[-1].strip():
        raw += nl
    return raw + text


def _new_id(ids: frozenset[str]) -> str:
    return next(str(n) for n in range(1, len(ids) + 2) if str(n) not in ids)


def _edit_ac(args, root: Path) -> str:
    rel = _path(root, args.plan, plan=True, write=True)
    old = _source(root, rel)
    raw = _decode(old.data)
    nl = _ending(raw)
    lines = raw.splitlines(keepends=True)
    block, findings = ev.criteria_block(raw, rel, reseal=args.action == "seal")
    if findings:
        raise Findings("\n".join(findings))
    if block is None and args.action != "add":
        raise Findings(f"{rel}: no form criteria block — start with `ac add` on a new plan")
    ids = block.ids if block else frozenset()
    if args.action == "seal" or block is None:
        outside = "".join(lines[:block.start - 1] + lines[block.end:]) if block else raw
        names = ev._named_criteria(review.readable(outside), "")[2] - ids
        if names:
            raise Findings(f"{rel}: existing criteria outside the form ({', '.join('AC-' + n for n in sorted(names))})"
                           " — qualify the citations or keep the legacy plan")
    if block is None:
        key = _id(args.id) if args.id is not None else "1"
        rows = _added_rows(args, key, nl)
        sections = [h.lineno for h in headings(raw)
                    if h.level == 2 and h.text.casefold() == "acceptance criteria"]
        if len(sections) > 1:
            raise Findings(f"{rel}: multiple Acceptance criteria sections")
        rendered = _sealed(rows, nl)
        if sections:
            at = sections[0]
            prefix = "".join(lines[:at])
            candidate = _append(prefix, rendered + nl, nl, blank=True) + "".join(lines[at:])
        else:
            candidate = _append(raw, f"## Acceptance criteria{nl}{nl}" + rendered, nl, blank=True)
    else:
        rows = lines[block.start:block.end - 1]
        if args.action != "seal":
            key = _id(args.id) if args.id is not None else _new_id(ids)
            rows = _edit_rows(args, key, ids, rows, nl)
        # Replacing the seal preserves the original marker's line ending.
        opening = lines[block.start - 1]
        start = ev.CRITERIA_MARKER.format(seal=ev.criteria_seal([line.rstrip("\r\n") for line in rows]))
        candidate = ("".join(lines[:block.start - 1]) + start + opening[len(opening.rstrip("\r\n")):]
                     + "".join(rows) + "".join(lines[block.end - 1:]))
    _publish(root, rel, candidate.encode("utf-8"), old)
    return rel


def _sealed(rows: list[str], nl: str) -> str:
    opening = ev.CRITERIA_MARKER.format(seal=ev.criteria_seal([line.rstrip("\r\n") for line in rows]))
    return opening + nl + "".join(rows) + ev.CRITERIA_END + nl


def _added_rows(args, key: str, nl: str) -> list[str]:
    text = _line(args.text, "criterion")
    if _is_proof(text) or ev.STRUCK_LINE.match(f"- AC-{key}: {text}"):
        raise Findings("criterion text must be a requirement")
    return [f"- AC-{key}: {text}{nl}", f"- AC-{key}: {_test(args.test)}{nl}"]


def _edit_rows(args, key: str, ids: frozenset[str], rows: list[str], nl: str) -> list[str]:
    if args.action == "add":
        if key in ids:
            raise Findings(f"AC-{key} already exists — use `ac edit` or `ac test`")
        return [*rows, *_added_rows(args, key, nl)]
    if key not in ids:
        raise Findings(f"AC-{key} is not in this form criteria block")
    owned = [(i, m["body"]) for i, line in enumerate(rows)
             if (m := ev.AC_LINE.fullmatch(line.rstrip("\r\n"))) and ev.ac_key(m) == key]
    if args.action == "strike":
        body = (f"struck — {_line(args.reason, 'strike reason')}" if args.reason is not None
                else f"moved to {_line(args.move, 'follow-up issue')}")
        targets = [i for i, _ in owned]
        if not ev.STRUCK_LINE.match(f"- AC-{key}: {body}"):
            raise Findings("name a strike reason or a follow-up issue such as #123")
    else:
        if any(ev.STRUCK_LINE.match(f"- AC-{key}: {body}") for _, body in owned):
            raise Findings(f"AC-{key} is struck")
        if args.action == "test":
            body = _test(args.test)
            targets = [i for i, old in owned if _is_proof(old)]
        else:
            body = _line(args.text, "criterion")
            if _is_proof(body) or ev.STRUCK_LINE.match(f"- AC-{key}: {body}"):
                raise Findings("criterion text must be a requirement")
            targets = [i for i, old in owned if not _is_proof(old)]
    first, *extra = targets
    original = rows[first]
    suffix = original[len(original.rstrip(" \t\r\n")):]
    rows[first] = f"- AC-{key}: {body}{suffix}"
    return [row for i, row in enumerate(rows) if i not in extra]


def _new_report(args, root: Path) -> str:
    work = _line(args.work, "work")
    reviewer = _line(args.reviewer, "reviewer")
    model = _line(args.model, "model")
    if args.bundle and (args.base or args.head):
        raise ValueError("pass --bundle or --base and --head")
    bundle = None
    if args.bundle:
        path = Path(args.bundle)
        if not path.is_absolute() and not path.exists():
            path = root / path
        # A bundle includes diff bytes and uses the same text view as attest.
        bundle = path.read_text(encoding="utf-8", errors="replace")
    base, head, problems = attest.artifact_range(args, bundle_text=bundle)
    if problems:
        raise Findings("\n".join(problems))
    if not all(attest._full_or_none(root, sha) for sha in (base, head)):
        raise Findings("report range needs full base and head commit SHAs present in this clone")
    if problem := review.full_round_base_problem(root, base, head):
        if args.plan_review:
            raise Findings(problem)
        try:
            integration = review._integration_base(root, head, lagging=False)
        except review.GitReadError:
            raise Findings(problem) from None
        if not integration:
            raise Findings(problem)
        if reason := ev.delta_review_problem(root, integration[1], base, head, head, work):
            raise Findings(f"{problem}\nTier 2 post-pass delta: {reason}")
    plan, plan_text = _pinned_plan(root, work, head)
    round_ = args.round
    if bundle is not None:
        grammar = bundle.rsplit("## Required output grammar\n", 1)[-1]
        rounds = {m[1] for cmd in _BUNDLE_WRITER.findall(grammar)
                  if (m := _BUNDLE_ROUND.search(cmd))}
        if len(rounds) > 1:
            raise Findings("bundle gives multiple report rounds — rebuild it or use its explicit range")
        if rounds:
            known = rounds.pop()
            if round_ is not None and attest.report_round(round_) != attest.report_round(known):
                raise Findings("the supplied round disagrees with the bundle")
            round_ = known
    number = attest.report_round(round_) if round_ is not None else None
    if round_ is not None and number is None:
        raise Findings("round must be a positive integer")
    if args.out:
        target = args.out
    else:
        if any(c in value for value in (work, reviewer) for c in "/\\"):
            raise Findings("default report names need work and reviewer without path separators — use --out")
        phase = "-plan" if args.plan_review else ""
        suffix = f"-r{number}" if number is not None else ""
        target = f"{review.REVIEW_REPORTS}/{dt.date.today()}-{work}{phase}-{reviewer}{suffix}.md"
    rel = _path(root, target, plan=False, write=True)
    lines = [f"work: {work}", f"review: {reviewer}", f"artifact: base={base} head={head}", f"model: {model}"]
    if args.plan_review:
        lines.append("phase: plan")
    if number is not None:
        lines.append(f"round: {number}")
    if args.verdict:
        lines.append(f"verdict: {args.verdict}")
    raw = "\n".join([*lines, "", REPORT_MARKER, "# Review", "", ACCEPTANCE, ""])
    slugs, issues = review.plan_report_keys(plan, plan_text)
    if not review.report_matches_work(rel, raw, (*slugs, review.plan_stem(plan)), issues):
        raise Findings(f"{rel}: its work field does not bind to {plan} at the reviewed head")
    _publish(root, rel, raw.encode("utf-8"))
    return rel


def _edit_report(args, root: Path) -> str:
    rel = _path(root, args.report, plan=False)
    old = _source(root, rel)
    raw = _decode(old.data)
    _require_form(rel, old.data)
    _, sep, _ = _report_layout(raw)
    nl = _ending(raw)
    if args.command == "evidence":
        body = _test(args.test) if args.test is not None else "struck" if args.struck else "unproven"
        raw = _append(raw, f"- AC-{_id(args.ac)}: {body}{nl}", nl)
    else:
        lines = raw.splitlines(keepends=True)
        for i, line in enumerate(lines[:sep]):
            m = review._REPORT_KEY.fullmatch(line.rstrip("\r\n"))
            if m and m[1].lower() == "verdict":
                lines[i] = f"verdict: {args.verdict}" + line[len(line.rstrip("\r\n")):]
                break
        else:
            lines.insert(sep, f"verdict: {args.verdict}{nl}")
        raw = "".join(lines)
    _publish(root, rel, raw.encode("utf-8"), old)
    return rel


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    ac = commands.add_parser("ac").add_subparsers(dest="action", required=True)
    for action in ("add", "edit", "test", "strike", "seal"):
        cmd = ac.add_parser(action)
        cmd.add_argument("--plan", required=True)
        if action != "seal":
            cmd.add_argument("--id", "--ac", required=action != "add")
        if action in ("add", "edit"):
            cmd.add_argument("--text", required=True)
        if action in ("add", "test"):
            cmd.add_argument("--test", required=True)
        if action == "strike":
            how = cmd.add_mutually_exclusive_group(required=True)
            how.add_argument("--reason")
            how.add_argument("--move", "--moved-to")
    reports = commands.add_parser("report").add_subparsers(dest="action", required=True)
    new = reports.add_parser("new")
    for field in ("work", "reviewer", "model"):
        new.add_argument("--" + field, required=True)
    for field in ("bundle", "base", "head", "round", "out"):
        new.add_argument("--" + field)
    new.add_argument("--plan-review", action="store_true")
    new.add_argument("--verdict", choices=("pass", "block"))
    verdict = reports.add_parser("verdict")
    verdict.add_argument("--report", required=True)
    verdict.add_argument("verdict", choices=("pass", "block"))
    evidence = commands.add_parser("evidence").add_subparsers(dest="action", required=True).add_parser("add")
    evidence.add_argument("--report", required=True)
    evidence.add_argument("--ac", required=True)
    proof = evidence.add_mutually_exclusive_group(required=True)
    proof.add_argument("--test")
    proof.add_argument("--struck", action="store_true")
    proof.add_argument("--unproven", action="store_true")
    check = commands.add_parser("check").add_mutually_exclusive_group(required=True)
    check.add_argument("--staged", action="store_true")
    check.add_argument("--plan")
    check.add_argument("--report")
    return parser


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    args = _parser().parse_args(argv)
    started = time.monotonic()
    rc = 0
    try:
        if args.command == "check":
            if args.staged:
                findings = _staged_findings(root)
            else:
                rel = _path(root, args.plan or args.report, plan=bool(args.plan))
                findings = form_findings(rel, _source(root, rel).data)
            if findings:
                raise Findings("\n".join(findings) + "\nCorrect the form and stage the intended bytes.")
        else:
            metadata = Path(os.fsdecode(_git(root, "rev-parse", "--absolute-git-dir")).rstrip("\r\n"))
            with FileLock(metadata / "process-form.lock", nonblocking=True):
                if args.command == "ac":
                    rel = _edit_ac(args, root)
                elif args.command == "report" and args.action == "new":
                    rel = _new_report(args, root)
                else:
                    rel = _edit_report(args, root)
            print(rel)
    except Findings as exc:
        print(f"form: {exc}", file=sys.stderr)
        rc = 1
    except (OSError, ValueError) as exc:
        print(f"form: {exc}", file=sys.stderr)
        rc = 2
    gate_events.append(gate_events.events_path(root), {
        "gate": f"form:{args.command}", "mode": "form", "rc": rc,
        "outcome": "fail" if rc else "pass", "duration_s": round(time.monotonic() - started, 3),
    })
    return rc


if __name__ == "__main__":
    sys.exit(main())
