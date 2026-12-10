#!/usr/bin/env python3
"""Record unblinded review calibration for local reference cases.

Keep eval.local.json untracked at the project root. Set its `cases_dir` to a
directory outside the checkout (relative paths start at the project root).
Each <id>.json there holds id, ref, artifact (full SHA), paths, held_out and
expected (a list of unique {property, severity} items).

`run` scores visible FINDING lines in a Markdown review report. A finding's
rule or exact title identifies a property. A hit matches its expected severity.
Reports with no final pass/block verdict or ambiguous findings are inconclusive.
If the report declares an artifact, its header must name the case's SHA.
`mark` overrides an expected property's score. `summary` uses the receipts
alone and counts scores from conclusive receipts. A case/artifact with two
receipts counts as a complete pair when both families are conclusive and
their `oracle_sha256` digests agree over expected properties, severity and
held-out status. Older receipts without that digest still contribute family
counts. All output is advisory JSON.
"""
import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from itertools import takewhile
from pathlib import Path

sys.dont_write_bytecode = True
from check_review import GIT_SHA, _ARTIFACT_KEY, report_artifact, report_header  # noqa: E402
from markdown_read import ambiguity_problem, visible_lines  # noqa: E402
from process_git import FileLock, atomic_write_json  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
FAMILY = re.compile(r"[a-z][a-z0-9.-]*")
DIGEST = re.compile(r"[a-f0-9]{64}")
SEVERITIES = ("blocker", "major", "minor", "nit")
FINDING = re.compile(r"^\s*(?:[-*+]\s+)?[*_]*FINDING\s+(\S+=.*)$")
FINDING_KEYS = {"sev", "action", "issue", "gate", "origin", "kind", "by", "class", "rule", "at"}
SCORES = ("hits", "misses", "false_alarms")


class UnreadableJson(ValueError):
    """The file could not be decoded as JSON."""


def _object(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise UnreadableJson(f"{path}: invalid JSON ({exc})") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{path}: invalid schema (expected a JSON object)")
    return value


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _texts(value):
    return isinstance(value, list) and all(_text(item) for item in value)


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _cases_dir(root):
    path = root / "eval.local.json"
    directory = _object(path).get("cases_dir")
    if not _text(directory):
        raise ValueError(f"{path}: invalid schema (expected a nonempty cases_dir)")
    cases = (root / directory).resolve(strict=True)
    if not cases.is_dir() or cases.is_relative_to(root.resolve()):
        raise ValueError(f"{path}: cases_dir must be a directory outside the project checkout")
    if (cases / "receipts").is_symlink():
        raise ValueError(f"{cases / 'receipts'}: receipts must be stored in cases_dir")
    return cases


def _case(path, case_id, artifact):
    case = _object(path)
    expected = case.get("expected")
    if (case.get("id") != case_id or not _matches(GIT_SHA, case.get("artifact"))
            or not _text(case.get("ref")) or not _texts(case.get("paths"))
            or type(case.get("held_out")) is not bool or not isinstance(expected, list)):
        raise ValueError(f"{path}: invalid case schema")
    if case["artifact"] != artifact:
        raise ValueError(f"{path}: artifact differs from the case's SHA")
    properties = {}
    for item in expected:
        if (not isinstance(item, dict) or not _text(item.get("property"))
                or item.get("severity") not in SEVERITIES or item["property"] in properties):
            raise ValueError(f"{path}: invalid case schema (expected unique properties with severity)")
        properties[item["property"]] = item["severity"]
    return properties, case["held_out"]


def _findings(lines):
    """The calibration projection of FINDING: identity and severity."""
    for line in lines:
        if not (match := FINDING.match(line)):
            continue
        fields = {}
        malformed = False
        tokens = match[1].split()
        for index, token in enumerate(tokens):
            name, eq, value = token.partition("=")
            if not eq or name not in FINDING_KEYS:
                break
            if not value or name in fields:
                malformed = True
                break
            fields[name] = value
        else:
            index = len(tokens)
        title = " ".join(tokens[index:])
        if (malformed or not title or fields.get("sev") not in SEVERITIES
                or fields.get("action") not in ("fix", "accept", "follow-up")):
            yield None
        else:
            yield fields.get("rule"), title, fields["sev"]


def _score(path, artifact, expected):
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError as exc:
        raise ValueError(f"{path}: report must be UTF-8") from exc
    lines = [line for _, line in visible_lines(text)]
    visible = "\n".join(lines)
    if any(_ARTIFACT_KEY.match(line) for line in takewhile(str.strip, lines)):
        head = report_artifact(visible, strict=True).get("head")
        if not _matches(GIT_SHA, head):
            raise ValueError(f"{path}: expected one artifact header with a full head SHA")
        if head != artifact:
            raise ValueError(f"{path}: report artifact differs from the case's SHA")
    header = report_header(visible, strict=True)
    verdict = header.get("verdict", header.get("review", []))
    inconclusive = verdict not in (["pass"], ["block"]) or bool(ambiguity_problem(text))
    hits, false_alarms = set(), []
    for finding in _findings(lines):
        if finding is None:
            inconclusive = True
            continue
        rule, title, severity = finding
        prop = rule or title
        if prop not in expected and title in expected:
            prop = title
        if expected.get(prop) == severity:
            hits.add(prop)
        else:
            false_alarms.append(prop)
    return dict(report_sha256=hashlib.sha256(raw).hexdigest(), hits=sorted(hits),
                misses=sorted(expected.keys() - hits), false_alarms=sorted(false_alarms),
                inconclusive=inconclusive)


def _receipt_name(key):
    digest = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    return f"{digest}.json"


def _read_receipt(path):
    row = _object(path)
    key = row.get("case"), row.get("artifact"), row.get("family")
    if (not all(_matches(p, value) for p, value in zip((IDENTIFIER, GIT_SHA, FAMILY), key))
            or not _matches(DIGEST, row.get("report_sha256"))
            or ("oracle_sha256" in row and not _matches(DIGEST, row["oracle_sha256"]))
            or row.get("unblinded") is not True or type(row.get("held_out")) is not bool
            or type(row.get("inconclusive")) is not bool
            or type(row.get("duplicates")) is not int or row["duplicates"] < 0
            or not all(_texts(row.get(score)) for score in SCORES)
            or path.name != _receipt_name(key)):
        raise ValueError(f"{path}: invalid receipt schema or identity")
    items = row["hits"] + row["misses"]
    if len(set(items)) != len(items):
        raise ValueError(f"{path}: receipt has repeated expected properties")
    return row


def _write_receipt(cases, args):
    key = args.case, args.artifact, args.family
    if not all(_matches(p, value) for p, value in zip((IDENTIFIER, GIT_SHA, FAMILY), key)):
        raise ValueError("expected a case id, full artifact SHA and reviewer family")
    path = cases / "receipts" / _receipt_name(key)
    if args.command == "run":
        expected, held_out = _case(cases / f"{args.case}.json", args.case, args.artifact)
        score = _score(args.report, args.artifact, expected)
        oracle = json.dumps({"expected": expected, "held_out": held_out}, sort_keys=True)
        oracle_sha256 = hashlib.sha256(oracle.encode("utf-8")).hexdigest()
    with FileLock(path.parent / ".lock"):
        if args.command == "run":
            try:
                duplicates = _read_receipt(path)["duplicates"] + 1
            except FileNotFoundError:
                duplicates = 0
            row = dict(case=args.case, artifact=args.artifact, family=args.family,
                       held_out=held_out, oracle_sha256=oracle_sha256, unblinded=True,
                       duplicates=duplicates, **score)
        else:
            row = _read_receipt(path)
            items = set(row["hits"] + row["misses"])
            if args.item not in items:
                raise ValueError(f"{path}: unknown expected property {args.item!r}")
            hits = set(row["hits"])
            if args.mark == "hit":
                hits.add(args.item)
            else:
                hits.discard(args.item)
            row.update(hits=sorted(hits), misses=sorted(items - hits))
        atomic_write_json(path, row)
    return row


def _summary(receipts):
    groups, families = defaultdict(list), {}
    duplicates = 0
    try:
        paths = sorted(receipts.iterdir())
    except FileNotFoundError:
        paths = []
    for path in paths:
        if path.suffix != ".json":
            continue
        try:
            row = _read_receipt(path)
        except (OSError, UnreadableJson) as exc:
            print(f"review_eval: excluding {path.name}: {exc}", file=sys.stderr)
            continue
        groups[row["case"], row["artifact"]].append(row)
        counts = families.setdefault(row["family"], dict(
            receipts=0, hits=0, misses=0, false_alarms=0, inconclusive=0,
            joint_misses=0, single_misses=0, unblinded=True))
        counts["receipts"] += 1
        duplicates += row["duplicates"]
        if row["inconclusive"]:
            counts["inconclusive"] += 1
        else:
            for name in SCORES:
                counts[name] += len(row[name])

    pairs = []
    for (case, artifact), rows in sorted(groups.items()):
        if len(rows) != 2 or any(row["inconclusive"] for row in rows):
            continue
        left, right = sorted(rows, key=lambda row: row["family"])
        oracle = left.get("oracle_sha256")
        if (oracle is None or oracle != right.get("oracle_sha256")
                or left["held_out"] != right["held_out"]
                or set(left["hits"] + left["misses"]) != set(right["hits"] + right["misses"])):
            continue
        left_misses, right_misses = set(left["misses"]), set(right["misses"])
        joint = sorted(left_misses & right_misses)
        singles = {left["family"]: sorted(left_misses - right_misses),
                   right["family"]: sorted(right_misses - left_misses)}
        for family, misses in singles.items():
            families[family]["joint_misses"] += len(joint)
            families[family]["single_misses"] += len(misses)
        pairs.append(dict(case=case, artifact=artifact, families=list(singles), joint_misses=joint,
                          single_misses=singles, held_out=left["held_out"], unblinded=True))
    return dict(unblinded=True, duplicates=duplicates, complete_pairs=len(pairs),
                incomplete_pairs=len(groups) - len(pairs),
                complete_held_out_pairs=sum(pair["held_out"] for pair in pairs),
                families=dict(sorted(families.items())), pairs=pairs)


def main(argv=None, *, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="score a report and save its receipt")
    run.add_argument("case")
    run.add_argument("--artifact", required=True)
    run.add_argument("--family", required=True)
    run.add_argument("--report", type=Path, required=True)
    mark = commands.add_parser("mark", help="override an expected item's score")
    for arg in ("case", "artifact", "family", "item"):
        mark.add_argument(arg)
    mark.add_argument("mark", choices=("hit", "miss"))
    commands.add_parser("summary", help="summarize the receipts")
    args = parser.parse_args(argv)
    try:
        cases = _cases_dir(root)
        if args.command == "summary":
            result = _summary(cases / "receipts")
        else:
            result = _write_receipt(cases, args)
    except (OSError, ValueError) as exc:
        print(f"review_eval: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
