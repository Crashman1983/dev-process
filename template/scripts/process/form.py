#!/usr/bin/env python3
"""Write and check the opt-in form of plans and review reports."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shlex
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
from critical_hold import header_risk, parse_plan, section  # noqa: E402
import gate_events  # noqa: E402
from check_plan_structure import _heading_level, _is_proof  # noqa: E402
from markdown_read import ambiguity_problem, blanked, headings, visible_lines  # noqa: E402
from process_git import FileLock, git_environment, git_out  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
REPORT_MARKERS = ("<!-- form:report v1 -->", "<!-- form:report v1 required -->")
PLAN_MARKERS = ("<!-- form:plan v1 -->", "<!-- form:plan v1 required -->")
PLAN_SECTIONS = ("Core goal", "Tasks", "Tests", "Acceptance criteria", "Residuals")
TEST_PLACEHOLDER = "`tests/TODO.py::test_TODO`"
# These template directories are reserved even before their first use.
_RESERVED_WORK_DIRS = frozenset({
    "improvement", "journal", "live", "optimizations", "plans", "reports", "reviews",
    "state", "template-delta", "tmp", "umbrellas",
})
EFFECTS = "## Finding effects"
EFFECT_COLUMNS = "| finding | repeat-of | property | effect |"
EFFECT_DIVIDER = "| --- | --- | --- | --- |"
ACCEPTANCE = "## Acceptance"
_MODEL = re.compile(review._REPORT_FIELD.format(keys="model"), re.IGNORECASE)
_BUNDLE_WRITER = re.compile(
    r"^[ \t]+python scripts/process/form\.py report new [^\r\n]*", re.MULTILINE)
_BUNDLE_ROUND = re.compile(r"(?:^|[ \t])--round[ \t]+([0-9]+)(?=[ \t]|$)")
_UNSAFE = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029\ufeff\ufffd]|<!--|-->")
_PLACEHOLDER = re.compile(review.PLACEHOLDER + r"\S")
_SECTION_PLACEHOLDER = re.compile(r"<[\w.…][^<>:/=@]*>|\.{3}|…|(?i:TODO)(?::[ \t]+.*)?")
_CLOSING_TAG = re.compile(r"</[A-Za-z][\w-]*>")
_FIELD_PLACEHOLDER = re.compile(r"<(?:trigger|system|response|path|test|id|issue|reason|name|model|why)>")
_REALITY_FIELDS = {"exists", "solved", "reuse", "cut", "systemic", "outcome"}
_REALITY_OUTCOMES = {"build", "no-build", "reuse", "recut", "consolidate"}
_REALITY_FIELD = re.compile(r"^(?:[-*+]\s+)?([a-z]+):[ \t]*(.*)$")
_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(?:(?!\n[ \t]*\n)[\s\S])*?(?<!`)\1(?!`)")


class Finding(NamedTuple):
    rule: str
    rel: str
    message: str
    fix: str

    def __str__(self) -> str:
        return f"{self.rel}: {self.rule}: {self.message} — fix: {self.fix}"


class Findings(ValueError):
    """The check ran and found invalid form."""


def _report_layout(raw: str) -> tuple[list[str], int, int]:
    lines = raw.splitlines()
    sep = next((i for i, line in enumerate(lines) if not line.strip()), len(lines))
    markers = ev.marker_lines(lines, "report")
    if (markers != [sep + 2] or lines[sep + 1] not in REPORT_MARKERS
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
        _, problems = ev.criteria_block(data.decode("utf-8", errors="replace"), rel)
        return [str(Finding("form.plan.criteria", rel, problem.removeprefix(rel + ":").lstrip(),
                            "correct the Criteria block and use form.py ac seal")) for problem in problems]
    if ev.riding_report_path(rel):
        raw = data.decode("utf-8", errors="replace")
        if ev.marker_lines(raw.splitlines(), "report"):
            try:
                _check_report(rel, raw, data)
            except Findings as exc:
                return [str(Finding("form.report.layout", rel, str(exc),
                                    "correct the named report header or Acceptance row"))]
    return []


def example_findings(rel: str, data: bytes, *, read=None) -> list[str]:
    """The owner-example part of the plan contract, with optional snapshot reads."""
    if not ev.plan_form_path(rel):
        return []
    plan = parse_plan(rel, data.decode("utf-8", errors="replace"))
    if plan.risk not in {"critical", "elevated"}:
        return []
    if not plan.valid_examples:
        return [str(Finding("form.owner-examples", rel, "a risky plan needs 2–3 distinct owner examples",
                            "write `EX-<n>: <input> → <expected output>` lines under `## Owner examples`"))]
    if read is None:
        return []
    missing = ev.unproven_examples(rel, plan.work, plan.text, plan.example_ids, read=read)
    return [str(Finding("form.ex-unmapped", rel, f"{example} has no live sealed AC with a planned test",
                        "bind a live criterion with a test reference using form.py ac meta"))
            for example in missing]


def reality_outcome(text: str) -> str:
    """The outcome of one complete, visible Reality check, or `unset`."""
    fields = {}
    for line in section(review.readable(text), "Reality check"):
        match = _REALITY_FIELD.fullmatch(line)
        if match is None or match[1] not in _REALITY_FIELDS:
            continue
        key, value = match[1], match[2].strip()
        if key in fields or not _PLACEHOLDER.match(value):
            return "unset"
        fields[key] = value
    outcome = fields.get("outcome")
    if fields.keys() != _REALITY_FIELDS or outcome not in _REALITY_OUTCOMES:
        return "unset"
    return outcome


def reality_findings(rel: str, data: bytes) -> list[str]:
    """Advisory findings for the form observer, separate from the form gate."""
    if not ev.plan_form_path(rel) or reality_outcome(data.decode("utf-8", errors="replace")) != "unset":
        return []
    return [str(Finding("form.reality-unset", rel, "the Reality check is incomplete or invalid",
                        "fill exists, solved, reuse, cut, systemic and outcome under `## Reality check`"))]


def required_marker(rel: str, data: bytes) -> bool:
    if ev.plan_form_path(rel):
        name, marker = "plan", PLAN_MARKERS[1]
    elif ev.riding_report_path(rel):
        name, marker = "report", REPORT_MARKERS[1]
    else:
        return False
    lines = data.decode("utf-8", errors="replace").splitlines()
    return any(lines[n - 1] == marker and ev.marker_visible(lines, n)
               for n in ev.marker_lines(lines, name))


def contract_findings(rel: str, data: bytes, *, read=None) -> list[str]:
    """Check the new byte contract separately from the legacy form checks."""
    raw = data.decode("utf-8", errors="replace")
    if ev.riding_report_path(rel):
        return []  # report layout and rows are already checked by form_findings
    if not ev.plan_form_path(rel):
        return []
    out: list[str] = []

    def finding(rule: str, message: str, fix: str) -> None:
        out.append(str(Finding(f"form.{rule}", rel, message, fix)))

    lines = raw.splitlines()
    markers = ev.marker_lines(lines, "plan")
    if (len(markers) != 1 or lines[markers[0] - 1] not in PLAN_MARKERS
            or not ev.marker_visible(lines, markers[0])):
        finding("plan-marker", "expected one visible plan marker",
                "use form.py plan new for a new plan")
    sections = headings(raw)
    header = "\n".join(lines[:next((h.lineno - 1 for h in sections if h.level > 1), len(lines))])
    shown_header = review.readable(header)
    tier = list(review.TIER_DECL.finditer(shown_header))
    risk = header_risk(raw)
    if len(tier) != 1:
        finding("tier", "expected one numeric tier declaration", "fill the tier: header")
    if risk is None:
        finding("risk", "expected one risk declaration (critical, elevated, low)", "fill the risk: header")
    visible = dict(visible_lines(raw))
    for name in PLAN_SECTIONS:
        matches = [h.lineno for h in sections if h.level == 2 and h.text.casefold() == name.casefold()]
        if len(matches) != 1:
            finding("section-missing", f"expected one ## {name} section", f"fill ## {name}")
            continue
        start = matches[0]
        end = next((h.lineno for h in sections if h.lineno > start and h.level <= 2), len(lines) + 1)
        body = [visible[n].strip() for n in range(start + 1, end) if visible.get(n, "").strip()]
        opening_tags = {"<" + line[2:].casefold() for line in body if _CLOSING_TAG.fullmatch(line)}
        if not body or any(_SECTION_PLACEHOLDER.fullmatch(line) and line.casefold() not in opening_tags
                           for line in body):
            finding("placeholder", f"unfinished ## {name} section", f"fill ## {name}")
    block, _ = ev.criteria_block(raw, rel)
    acceptance = next((h.lineno for h in sections if h.level == 2
                       and h.text.casefold() == "acceptance criteria"), None)
    if block is None or acceptance is None or not acceptance < block.start < block.end < next(
            (h.lineno for h in sections if h.lineno > acceptance and h.level <= 2), len(lines) + 1):
        finding("seal-missing", "expected a valid seal inside ## Acceptance criteria",
                "correct the rows and run form.py ac seal")
    for line in visible.values():
        if (row := ev.AC_LINE.fullmatch(line)) and row["body"] == TEST_PLACEHOLDER:
            finding("placeholder", f"AC-{ev.ac_key(row)} has a placeholder test",
                    f"run form.py ac test --plan {shlex.quote(rel)} --id AC-{ev.ac_key(row)} --test PATH::TEST")
    if risk in ("critical", "elevated"):
        out.extend(example_findings(rel, data, read=read))
    return out


def form_observation(root: Path, *, entry: str, mode: str, work: str | None,
                     head: str | None, eligible: bool, findings: list[str], rel: str,
                     once: bool = False, advisory: bool = False) -> None:
    """Write the capture plan's passive observation when telemetry is present."""
    try:
        import observe_events
    except ImportError:
        return
    rules = sorted({line.removeprefix(f"{rel}: ").partition(":")[0] for line in findings})
    row = {
        "at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "kind": "form", "entry": entry, "mode": mode,
        "outcome": "observed" if advisory else (
            "refused" if eligible and mode == "armed" else "would-refuse"),
        "work": work, "head": head, "eligible": eligible, "rules": rules,
    }
    if not once:
        observe_events.append(root, row)
        return
    # Serialize the lookup and append with other form gates. The observation
    # stream itself supplies the deduplication history across worktrees.
    try:
        git_common = git_out(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if not git_common:
            return
        common = Path(git_common)
        with FileLock(common / "form-observation.lock"):
            months = sorted(common.glob("observations-????-??.jsonl"))
            if months:
                first, last = (dt.datetime.fromisoformat(path.stem.removeprefix("observations-") + "-01")
                               .replace(tzinfo=dt.timezone.utc) for path in (months[0], months[-1]))
                rows, _ = observe_events.read(root, first, last + dt.timedelta(days=32))
                keys = ("kind", "entry", "outcome", "head", "rules")
                if any(all(old.get(key) == row[key] for key in keys) for old in rows):
                    return
            observe_events.append(root, row)
    except (OSError, ValueError) as exc:
        print(f"form: observation unavailable: {exc}", file=sys.stderr)


def observe_reality(root: Path, rel: str, data: bytes, *, entry: str, work: str,
                    head: str | None, mode: str = "observe") -> None:
    if findings := reality_findings(rel, data):
        form_observation(root, entry=entry, mode=mode, work=work, head=head,
                         eligible=False, findings=findings, rel=rel, advisory=True)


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


def _staged_paths(root: Path) -> list[str]:
    # A rename is an add at its destination and a deletion at its source.
    changed = _git(root, "diff", "--cached", "--no-renames", "--name-only", "-z",
                   "--diff-filter=AMRTU", "--")
    return [rel for rel in os.fsdecode(changed).split("\0")
            if ev.plan_form_path(rel) or ev.riding_report_path(rel)]


def _staged_findings(root: Path, paths: list[str]) -> list[str]:
    if not paths:
        return []
    listing = _git(root, "--literal-pathspecs", "ls-files", "-s", "-z", "--", ".process-work")
    entries = ev._entries(os.fsdecode(listing))

    def read(rel: str) -> str | None:
        mode, oid = entries.get(rel, ("", ""))
        if mode not in ("100644", "100755") or not review.GIT_SHA.fullmatch(oid):
            return None
        text = _git(root, "cat-file", "blob", oid).decode("utf-8", errors="replace")
        return text if ev.form_encoding_ok(text) else None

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
        if required_marker(rel, data):
            # The bundle and form-strict push gate own contract enforcement;
            # an advisory note never blocks the commit, not even on an error.
            try:
                notes = contract_findings(rel, data, read=read)
            except Exception as exc:  # noqa: BLE001 — advisory only
                notes = [f"{rel}: contract notes unavailable — {type(exc).__name__}: {exc}"]
            for note in notes:
                print(f"form: note — {note}", file=sys.stderr)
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


def _publish(root: Path, rel: str, data: bytes, old: Source | None = None,
             *, replace_new: bool = False) -> None:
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
            if replace_new:
                if path.exists():
                    raise FileExistsError(f"{rel}: metadata appeared during the edit — retry")
                os.replace(tmp, path)
            else:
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


def _ac_meta(args, root: Path) -> str:
    rel = _path(root, args.plan, plan=True)
    plan = _source(root, rel)
    raw = _decode(plan.data)
    block, problems = ev.criteria_block(raw, rel)
    key = _id(args.ac)
    if block is None or key not in block.ids:
        raise Findings("\n".join([*problems, f"AC-{key} must be in the plan's seal"]))
    work = ev.provenance_work(rel)
    if not work or work in (".", ".."):
        raise Findings(f"{rel}: use a plan name with a work slug")
    if work.casefold() in _RESERVED_WORK_DIRS:
        renamed = Path(rel).with_stem(f"{Path(rel).stem}-work").as_posix()
        raise Findings(f"{rel}: work slug {work!r} collides with a reserved .process-work directory — "
                       f"fix: mv -i -- {shlex.quote(rel)} {shlex.quote(renamed)}")
    sidecar, why = ev._repo_rel(root, Path(ev.provenance_path(work)))
    if sidecar is None:
        raise OSError(why)
    old = _source(root, sidecar) if (root / sidecar).exists() else None
    data = json.loads(old.data) if old else {"work": work, "plan": rel, "rows": {}}
    old_plan = data.get("plan") if isinstance(data, dict) else None
    if (not isinstance(old_plan, str) or not ev.plan_form_path(old_plan)
            or Path(old_plan).name != Path(rel).name or data.get("work") != work
            or not isinstance(data.get("rows"), dict)):
        raise Findings(f"{sidecar}: expected provenance for {rel}")
    fields = ("source", "confirmed", "verified", "kind")
    row = data["rows"].setdefault(f"AC-{key}", dict.fromkeys(fields))
    if not isinstance(row, dict):
        raise Findings(f"{sidecar}: expected metadata fields for AC-{key}")
    updates = {field: getattr(args, field) for field in fields if getattr(args, field) is not None}
    if not updates:
        raise ValueError("ac meta needs at least one of --source, --confirmed, --verified or --kind")
    if "source" in updates:
        updates["source"] = _line(updates["source"], "AC source")
    if "confirmed" in updates:
        updates["confirmed"] = updates["confirmed"] == "yes"
    row.update(updates)
    source = row.get("source")
    if isinstance(source, str) and source.startswith("EX-"):
        if not re.fullmatch(r"EX-[1-9][0-9]*", source):
            raise Findings("use an owner example id such as EX-1")
        if key in ev.struck(raw):
            raise Findings(f"AC-{key} is struck — an owner example needs a live criterion")
    data["plan"] = rel
    if _source(root, rel) != plan:
        raise OSError(f"{rel}: plan changed while writing provenance — retry")
    _publish(root, sidecar, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
             old, replace_new=True)
    return sidecar


def _sealed(rows: list[str], nl: str) -> str:
    opening = ev.CRITERIA_MARKER.format(seal=ev.criteria_seal([line.rstrip("\r\n") for line in rows]))
    return opening + nl + "".join(rows) + ev.CRITERIA_END + nl


def _new_plan(args, root: Path) -> str:
    rel = _path(root, args.path, plan=True, write=True)
    if not re.fullmatch(r"#[1-9][0-9]*", args.issue):
        raise ValueError("--issue needs #N")
    if args.tier < 0:
        raise ValueError("--tier needs a nonnegative integer")
    title = _line(args.title, "title")
    tests = {}
    valid_keys = {f"AC-{n}" for n in range(1, len(args.ac) + 1)}
    for value in args.test:
        key, sep, reference = value.partition("=")
        if not sep or key not in valid_keys or key in tests:
            raise ValueError("--test needs one AC-N=PATH::TEST per declared criterion")
        tests[key] = _test(reference)
    rows = []
    for n, value in enumerate(args.ac, 1):
        criterion = _line(value, "--ac")
        key = f"AC-{n}"
        rows.extend([f"- {key}: {criterion}\n", f"- {key}: {tests.get(key, TEST_PLACEHOLDER)}\n"])
    sections = {
        "Core goal": "TODO: describe the outcome.",
        "Tasks": "TODO: describe the tasks.",
        "Tests": "TODO: describe how the change will be verified.",
        "Acceptance criteria": _sealed(rows, "\n").rstrip("\n"),
        "Residuals": "TODO: name remaining work or write None.",
    }
    if args.risk in ("critical", "elevated"):
        sections["Owner examples"] = "TODO: supply owner examples with expected outputs."
    sections["Reality check"] = (
        "exists: TODO\nsolved: TODO\nreuse: TODO\ncut: TODO\nsystemic: TODO\noutcome: TODO"
    )
    raw = (f"# {title}\n\n{PLAN_MARKERS[1]}\n\n"
           f"tier: {args.tier}\nrisk: {args.risk}\nissue: {args.issue}\n")
    raw += "".join(f"\n## {name}\n\n{body}\n" for name, body in sections.items())
    _publish(root, rel, raw.encode("utf-8"))
    return rel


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
    bundle_digest = None
    if args.bundle:
        path = Path(args.bundle)
        if not path.is_absolute() and not path.exists():
            path = root / path
        # A bundle includes diff bytes and uses the same text view as attest.
        data = path.read_bytes()
        bundle_digest = hashlib.sha256(data).hexdigest()
        bundle = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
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
    if bundle_digest is not None:
        lines.insert(3, f"bundle: sha256={bundle_digest}")
    if args.plan_review:
        lines.append("phase: plan")
    if number is not None:
        lines.append(f"round: {number}")
    if args.verdict:
        lines.append(f"verdict: {args.verdict}")
    raw = "\n".join([*lines, "", REPORT_MARKERS[1], "# Review", "", ACCEPTANCE, ""])
    slugs, issues = review.plan_report_keys(plan, plan_text)
    if not review.report_matches_work(rel, raw, (*slugs, review.plan_stem(plan)), issues):
        raise Findings(f"{rel}: its work field does not bind to {plan} at the reviewed head")
    _publish(root, rel, raw.encode("utf-8"))
    return rel


def _evidence_rows(raw: str, acceptance: int, key: str, body: str, *, replace_rows: bool) -> str:
    nl = _ending(raw)
    row = f"- AC-{key}: {body}"
    lines = raw.splitlines(keepends=True)
    owned = [i for i in range(acceptance, len(lines))
             if replace_rows and (m := ev.AC_LINE.fullmatch(lines[i].rstrip("\r\n")))
             and ev.ac_key(m) == key]
    if not owned:
        return _append(raw, row + nl, nl)
    first, *extra = owned
    old_line = lines[first]
    lines[first] = row + old_line[len(old_line.rstrip("\r\n")):]
    remove = set(extra)
    return "".join(line for i, line in enumerate(lines) if i not in remove)


def can_set_evidence(rel: str, raw: str, key: str) -> bool:
    """Whether replacing these rows can publish a valid form, given a valid new claim."""
    if not key.isascii():
        return False
    try:
        _, _, acceptance = _report_layout(raw)
        candidate = _evidence_rows(raw, acceptance, key, "struck", replace_rows=True)
        _check_report(rel, candidate, candidate.encode("utf-8"))
    except Findings:
        return False
    return True


def _edit_report(args, root: Path) -> str:
    rel = _path(root, args.report, plan=False)
    old = _source(root, rel)
    raw = _decode(old.data)
    if args.command != "evidence" or args.action != "set":
        _require_form(rel, old.data)
    _, sep, acceptance = _report_layout(raw)
    if args.command == "evidence":
        key = _id(args.ac)
        body = (_checked_test(root, rel, raw, args.test) if args.test is not None
                else "struck" if args.struck else "unproven")
        raw = _evidence_rows(raw, acceptance, key, body, replace_rows=args.action == "set")
    else:
        lines = raw.splitlines(keepends=True)
        for i, line in enumerate(lines[:sep]):
            m = review._REPORT_KEY.fullmatch(line.rstrip("\r\n"))
            if m and m[1].lower() == "verdict":
                lines[i] = f"verdict: {args.verdict}" + line[len(line.rstrip("\r\n")):]
                break
        else:
            lines.insert(sep, f"verdict: {args.verdict}{_ending(raw)}")
        raw = "".join(lines)
        if note := verdict_mismatch(raw, args.verdict):
            print(f"form: note — verdict mismatch: {note}", file=sys.stderr)
    _publish(root, rel, raw.encode("utf-8"), old)
    return rel


_SEVERITIES = ("nit", "minor", "major", "blocker")


def verdict_mismatch(raw: str, verdict: str) -> str | None:
    """The pre-submit check (structural rebuild, section 4): does the verdict match the
    report's severities? A note, never a refusal — a block always stands."""
    lines = re.findall(r"^[ \t]*(?:[-*+]\s+)?[*_]*FINDING\s+(\S+=.*)$", review._unfenced(raw), re.MULTILINE)
    sevs = [m[1].lower() for line in lines if (m := re.search(r"(?:^|\s)sev=(\w+)", line))]
    top = max((s for s in sevs if s in _SEVERITIES), key=_SEVERITIES.index, default=None)
    if verdict == "block" and top != "blocker":
        return (f"verdict block but the highest finding is {top or 'none'} — keep the block on a stated "
                "ground (a blocker with input, path and wrong outcome, or a stop such as a tier mismatch "
                "or a veto), or pass and keep the findings as residuals")
    if verdict == "pass" and top == "blocker":
        return "verdict pass beside a blocker finding — block, or lower the finding with its reason"
    return None


def _finding_family(root: Path, raw: str, n: int) -> str:
    try:
        from check_issues import report_findings
    except ImportError:
        lines = re.findall(r"^[ \t]*(?:[-*+]\s+)?[*_]*FINDING\s+(\S+=.*)$",
                           review._unfenced(raw), re.MULTILINE)
        if not 1 <= n <= len(lines):
            raise Findings(f"finding {n} does not name a visible FINDING line")
        by = re.search(r"(?:^|\s)by=([a-z][a-z0-9.-]*)(?=\s|$)", lines[n - 1])
        if by:
            return by[1]
    else:
        findings = report_findings(raw)
        if not 1 <= n <= len(findings):
            raise Findings(f"finding {n} does not name a visible FINDING line")
        fields, problem, _ = findings[n - 1]
        if fields is None:
            raise Findings(f"finding {n}: {problem}")
        if family := fields.get("by"):
            return family
    header = raw.split("\n\n", 1)[0].splitlines()
    model = next((m[2].strip() for line in header if (m := _MODEL.fullmatch(line))), None)
    base = review.report_artifact(raw, strict=True).get("base")
    policy, _ = ev.review_policy(root, base)
    model_cls = ev.model_class(model, policy.get("ranks", {}), policy.get("families", ())) if model else None
    return model_cls[0].split("-", 1)[0] if model_cls else "unknown"


def _effect_cell(value: str, field: str) -> str:
    value = _line(value, field)
    if "|" in value:
        raise Findings(f"{field} cannot contain a table pipe")
    return value


def _finding_effect(args, root: Path) -> str:
    rel = _path(root, args.report, plan=False, write=True)
    old = _source(root, rel)
    raw = _decode(old.data)
    _require_form(rel, old.data)
    _, _, acceptance = _report_layout(raw)
    header = review.report_header(raw, strict=True)
    round_ = attest.report_round(header.get("round", [""])[0])
    if round_ is None:
        raise Findings("finding effect needs the report's positive round: header")
    phase = header.get("phase", ["code"])[0]
    work = _effect_cell(header["work"][0], "report work")
    family = _finding_family(root, raw, args.n)
    finding = f"{work}-{phase}-r{round_}-{family}-{args.n}"
    repeat = _effect_cell(args.repeat_of, "repeat-of") if args.repeat_of is not None else "-"
    prop = _effect_cell(args.property, "property")
    effect = _effect_cell(args.effect, "effect")
    sections = headings(raw)
    matches = [h.lineno for h in sections if h.level == 2 and h.text.casefold() == "finding effects"]
    if len(matches) > 1:
        raise Findings("use one ## Finding effects section")
    nl = _ending(raw)
    lines = raw.splitlines(keepends=True)
    rows = {}
    if matches:
        start = matches[0]
        end = next(h.lineno - 1 for h in sections if h.lineno > start and h.level <= 2)
        table = [line.strip() for line in lines[start:end] if line.strip()]
        if table[:2] != [EFFECT_COLUMNS, EFFECT_DIVIDER]:
            raise Findings("use the finding, repeat-of, property and effect columns in ## Finding effects")
        for line in table[2:]:
            cells = line.split("|")
            if len(cells) != 6 or cells[0] or cells[-1] or cells[1].strip() in rows:
                raise Findings("invalid or duplicate row in ## Finding effects")
            rows[cells[1].strip()] = line
        left, right = "".join(lines[:start - 1]), "".join(lines[end:])
    else:
        left, right = "".join(lines[:acceptance - 1]), "".join(lines[acceptance - 1:])
    rows[finding] = f"| {finding} | {repeat} | {prop} | {effect} |"
    section = nl.join((EFFECTS, "", EFFECT_COLUMNS, EFFECT_DIVIDER, *rows.values(), "", ""))
    _publish(root, rel, (_append(left, section, nl, blank=True) + right).encode("utf-8"), old)
    return rel


def _qualify_plan(args, root: Path) -> str:
    rel = _path(root, args.plan, plan=True)
    old = _source(root, rel)
    raw = _decode(old.data)
    key = _id(args.ac)
    qualified = f"{_line(args.story, 'story id')}#AC{key}"
    if not ev._REGISTRY_REF.fullmatch(qualified):
        raise Findings(Finding("form.plan.qualify", rel, "invalid qualified criterion",
                               "use a registry story id such as NAV-US-003 and a numeric AC"))
    if any(ev.ac_key(row) == key for row in ev.AC_LINE.finditer(review.readable(raw))):
        raise Findings(Finding("form.plan.qualify", rel, f"AC-{key} is declared by this plan",
                               "qualify only the references to the registry item"))
    lines = raw.splitlines(keepends=True)
    shown, _ = blanked(raw)
    prose = "\n".join(shown)
    masked = list(prose)
    # Find both kinds of span on the original view. For example, a registry
    # citation can continue in prose after the first item's closing backtick.
    for grammar in (_CODE_SPAN, ev._REGISTRY_REF):
        for span in grammar.finditer(prose):
            masked[span.start():span.end()] = re.sub(r"[^\n]", " ", span[0])
    changed = False
    for i, mask in enumerate("".join(masked).split("\n")):
        if shown[i].startswith(("    ", "\t")):
            continue
        references = [m for m in ev._LOOSE_ITEM.finditer(mask) if m["id"] == key]
        for ref in reversed(references):
            current = lines[i]
            start, end = ref.span()
            wanted = shown[i][:start] + qualified + shown[i][end:]
            if current.rstrip("\r\n") == shown[i]:
                lines[i] = current[:start] + qualified + current[end:]
            else:
                # Inline comments can hide an identical token on this line.
                # Accept only the edit that changes the intended rendered text.
                for actual in ev._LOOSE_ITEM.finditer(current):
                    if actual["id"] != key:
                        continue
                    lines[i] = current[:actual.start()] + qualified + current[actual.end():]
                    if dict(visible_lines("".join(lines))).get(i + 1) == wanted:
                        break
                else:
                    raise Findings(Finding("form.plan.qualify", rel, f"cannot isolate AC{key} on line {i + 1}",
                                           f"edit line {i + 1} to write {qualified}"))
            shown[i] = wanted
            changed = True
    if not changed:
        raise Findings(Finding("form.plan.qualify", rel, f"no bare AC{key} in visible prose",
                               "name an unqualified item in the plan"))
    _publish(root, rel, "".join(lines).encode("utf-8"), old)
    return rel


def _checked_test(root: Path, rel: str, raw: str, value: str) -> str:
    body = _test(value)
    artifact = review.report_artifact(raw, strict=True)
    base, head = artifact.get("base", ""), artifact.get("head", "")
    if not all(review.GIT_SHA.fullmatch(sha) and attest._full_or_none(root, sha)
               for sha in (base, head)):
        raise OSError(f"{rel}: the report needs a readable full artifact base and head")
    header = review.report_header(raw, strict=True)
    plan_review = header.get("phase") == ["plan"]
    # Evidence is normally written before the verdict. Prepare it for a pass.
    verdict = header.get("verdict", ["pass"])[0]
    tier = None
    if not plan_review and verdict == "pass" and header.get("work"):
        try:
            _, plan = _pinned_plan(root, header["work"][0], head)
        except ValueError:
            pass  # without a bound plan a Tier 2 delta cannot stand
        else:
            tier = review.plan_tier(plan)
    delta_fork = attest.review_delta_fork(root, base, head, tier=tier, verdict=verdict,
                                          plan_review=plan_review)
    policy, problem = ev.review_policy(root, delta_fork or base)
    if problem:
        raise OSError(f"{rel}: {problem}")
    (file, name), = ev.claimed_tests(body)
    if why := ev.test_status(root, head, file, name, policy):
        raise Findings(Finding("form.report.test-at-head", rel, why,
                               "name a test collected at the report's artifact head"))
    return body


def _write_skip(args, root: Path) -> str:
    if args.kind == ev.UNAVAILABLE:
        rel = write_unavailable(root, args.plan, args.work, args.reason, args.head)
    elif args.head is not None:
        raise Findings(Finding("form.plan.skip", args.plan, "--head binds only a reviewer-unavailable skip",
                               "drop --head"))
    else:
        rel = write_skip(root, args.plan, args.work, args.kind, args.reason)
    print(f"attest with --with {shlex.quote(rel)}")
    return rel


def write_unavailable(root: Path, plan: str, work: str, reason: str, head: str | None) -> str:
    """v2.135 U1.8 (#538), armed `plan_quality.attest_fixes` only: append `skipped
    reviewer-unavailable work=<id>: head=<oid> — <reason>` to today's journal shard
    (`attest._journal_target`), bound to a work id of `plan` (`<id>-plan` for a plan review)
    and to the reviewed commit `head`. The plan is read, never written: unarmed, nothing
    changes and the shared skip grammar stays the base's."""
    rule = "form.plan.skip"
    rel = _path(root, plan, plan=True)
    if not ev.attest_fixes_armed(root):
        raise Findings(Finding(rule, rel, f"a {ev.UNAVAILABLE} skip needs plan_quality.attest_fixes armed",
                               "arm it at the integration branch, or record `skipped cross-model`"))
    raw = _decode(_source(root, rel).data)
    work, reason, oid = _line(work, "work"), _line(reason, "reason"), head or ""
    if not review.GIT_SHA.fullmatch(oid) or ev._git(root, "cat-file", "-e", f"{oid}^{{commit}}").returncode:
        raise Findings(Finding(rule, rel, f"a {ev.UNAVAILABLE} skip binds the reviewed head",
                               "pass --head <the reviewed commit's full id>"))
    ids = review._plan_work_ids(review.plan_stem(rel), review._unfenced(raw), include_dedated=True)
    line = f"skipped {ev.UNAVAILABLE} work={work}: head={oid} — {reason}"
    if not ev.UNAVAILABLE_LINE.fullmatch(line) \
            or not ev._binds(work, ev.skip_ids(ids, False) | ev.skip_ids(ids, True)):
        raise Findings(Finding(rule, rel, "skip does not bind to this plan",
                               "use one of the plan's work ids, suffixed -plan for a plan review"))
    target = attest._journal_target(root, root / review.JOURNAL_DIR)
    shard = target.relative_to(root).as_posix()
    old = target.read_text(encoding="utf-8") if target.is_file() else ""
    if any(m.group("work") == work and m.group("head") == oid
           for _rel, _i, raw_line in ev._journal_lines([(shard, old)])
           if (m := ev.UNAVAILABLE_LINE.match(raw_line))):
        raise Findings(Finding(rule, shard, "this work and head already have the skip",
                               "carry the existing skip with --with"))
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(("\n" if old and not old.endswith("\n") else "") + ("\n" if old else "") + line + "\n")
    return shard


def write_skip(root: Path, plan: str, work: str, kind: str, reason: str) -> str:
    """Append a bound, visible skip using the form command's validation."""
    rel = _path(root, plan, plan=True, write=True)
    old = _source(root, rel)
    raw = _decode(old.data)
    work = _line(work, "work")
    reason = _line(reason, "reason")
    ids = review._plan_work_ids(review.plan_stem(rel), review._unfenced(raw), include_dedated=True)
    line = f"skipped {kind} work={work}: {reason}"
    match = review.SKIP_LINE.fullmatch(line)
    rule = "form.plan.skip"
    if not match or not ev._binds(work, ev.skip_ids(ids, False) | ev.skip_ids(ids, True)):
        raise Findings(Finding(rule, rel, "skip does not bind to this plan",
                               "use one of the plan's work ids, suffixed -plan for a plan review"))
    if ev._skip_kind(match) in ev._bound_skips(review.readable(raw), {work}):
        raise Findings(Finding(rule, rel, "this kind and work already have a skip",
                               "carry the existing skip with --with"))
    nl = _ending(raw)
    candidate = _append(raw, line + nl, nl, blank=True)
    if not review.records_only(raw, candidate):
        raise Findings(Finding(rule, rel, "skip would not be a visible appended record",
                               "end the open Markdown block before adding the skip"))
    _publish(root, rel, candidate.encode("utf-8"), old)
    return rel


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    ac = commands.add_parser("ac").add_subparsers(dest="action", required=True)
    meta = ac.add_parser("meta")
    meta.add_argument("plan")
    meta.add_argument("ac")
    meta.add_argument("--source")
    meta.add_argument("--confirmed", choices=("yes", "no"), nargs="?", const="yes")
    meta.add_argument("--verified", choices=("named", "present", "run", "passed", "red-green", "confirmed"))
    meta.add_argument("--kind", choices=("unit", "integration", "device", "runtime", "other"))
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
    findings = commands.add_parser("finding").add_subparsers(dest="action", required=True)
    effect = findings.add_parser("effect")
    effect.add_argument("report")
    effect.add_argument("--n", type=int, required=True)
    effect.add_argument("--repeat-of")
    effect.add_argument("--property", required=True)
    effect.add_argument("--effect", required=True)
    evidence = commands.add_parser("evidence").add_subparsers(dest="action", required=True)
    for action in ("add", "set"):
        edit = evidence.add_parser(action)
        edit.add_argument("--report", required=True)
        edit.add_argument("--ac", required=True)
        proof = edit.add_mutually_exclusive_group(required=True)
        proof.add_argument("--test")
        proof.add_argument("--struck", action="store_true")
        proof.add_argument("--unproven", action="store_true")
    skip = commands.add_parser("skip")
    skip.add_argument("--plan", required=True)
    skip.add_argument("--kind", choices=(*review.SKIP_KINDS, ev.UNAVAILABLE), required=True)
    skip.add_argument("--work", required=True)
    skip.add_argument("--reason", required=True)
    skip.add_argument("--head", help=f"{ev.UNAVAILABLE} only (armed attest_fixes): the reviewed commit; "
                                     "the skip goes to today's journal shard")
    plans = commands.add_parser("plan").add_subparsers(dest="action", required=True)
    new_plan = plans.add_parser("new")
    for field in ("path", "title", "issue"):
        new_plan.add_argument("--" + field, required=True)
    new_plan.add_argument("--tier", type=int, required=True)
    new_plan.add_argument("--risk", choices=("critical", "elevated", "low"), required=True)
    new_plan.add_argument("--ac", action="append", required=True)
    new_plan.add_argument("--test", action="append", default=[])
    qualify = plans.add_parser("qualify")
    qualify.add_argument("--plan", required=True)
    qualify.add_argument("--ac", required=True)
    qualify.add_argument("--story", required=True)
    check = commands.add_parser("check").add_mutually_exclusive_group(required=True)
    check.add_argument("--staged", action="store_true")
    check.add_argument("--plan")
    check.add_argument("--report")
    return parser


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    args = _parser().parse_args(argv)
    started = time.monotonic()
    rc = 0
    reason = None
    paths = []
    path = getattr(args, "plan", None) or getattr(args, "report", None) or getattr(args, "out", None)
    if path:
        rel, _ = ev._lexical_rel(root, Path(path))
        if rel:
            paths.append(rel)
    try:
        if args.command == "check":
            if args.staged:
                paths = _staged_paths(root)
                findings = _staged_findings(root, paths)
            else:
                rel = _path(root, args.plan or args.report, plan=bool(args.plan))
                findings = form_findings(rel, _source(root, rel).data)
            if findings:
                raise Findings("\n".join(findings) + "\nCorrect the form and stage the intended bytes.")
        else:
            metadata = Path(os.fsdecode(_git(root, "rev-parse", "--absolute-git-dir")).rstrip("\r\n"))
            with FileLock(metadata / "process-form.lock", nonblocking=True):
                if args.command == "ac":
                    rel = _ac_meta(args, root) if args.action == "meta" else _edit_ac(args, root)
                elif args.command == "finding":
                    rel = _finding_effect(args, root)
                elif args.command == "report" and args.action == "new":
                    rel = _new_report(args, root)
                elif args.command == "skip":
                    rel = _write_skip(args, root)
                elif args.command == "plan":
                    rel = _new_plan(args, root) if args.action == "new" else _qualify_plan(args, root)
                else:
                    rel = _edit_report(args, root)
            print(rel)
            paths = [rel]
    except Findings as exc:
        print(f"form: {exc}", file=sys.stderr)
        reason = next(iter(str(exc).splitlines()), "invalid form")[:240]
        rc = 1
    except (OSError, ValueError) as exc:
        print(f"form: {exc}", file=sys.stderr)
        reason = next(iter(str(exc).splitlines()), "unreadable form input")[:240]
        rc = 2
    gate_events.append(gate_events.events_path(root), {
        "gate": f"form:{args.command}", "mode": "form", "rc": rc,
        "outcome": "fail" if rc else "pass", "duration_s": round(time.monotonic() - started, 3),
        "reason": reason, "paths": paths[:20],
    })
    return rc


if __name__ == "__main__":
    sys.exit(main())
