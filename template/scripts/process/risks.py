#!/usr/bin/env python3
"""Read the advisory risk register at one local commit."""
import argparse
import hashlib
import io
import json
import re
import shlex
import subprocess
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True
from check_review import (  # noqa: E402
    PLANS_ARCHIVE,
    REFUTE_LINE,
    REVIEW_REPORTS,
    SPECS_DIR,
    _LEAD,
    plan_stem,
    record_kind,
)
from markdown_read import Line, ambiguity_problem, heading, visible, visible_lines  # noqa: E402
from process_git import git_environment  # noqa: E402

DOD_DEVIATION = re.compile(_LEAD + r"DoD-deviation[*_]*\s*:(.*)$", re.IGNORECASE | re.MULTILINE)
_DOD_CONTINUES = re.compile(r"\s*([*_]*)\s*continues(?:\1)?(?![\w-])", re.IGNORECASE)
_DOD_OPEN = re.compile(r"\s*[*_]*\s*open\s+AC-[\w.]+", re.IGNORECASE)
_CLOSE = re.compile(_LEAD + r"Closes-risk[*_]*\s*:(.*)$", re.IGNORECASE)
_ID = re.compile(r"[^:,]+:[^:,]+")
_LIST = re.compile(r"^( {0,3})(?:[-*+]|\d{1,9}[.)])[ \t]+(\S.*)$")
# Legacy items may put the whole opening phrase in bold.
_LABEL = re.compile(r"^(?P<wrap>\*{1,2}|_{1,2})?(?P<label>[A-Z]{1,3}-?\d+[a-z]?)"
                    r"(?=[: \t]|(?P=wrap)|$)")
_RESIDUAL = re.compile(r"\bresidual[ \t]+([^:;]+):[ \t]*([^;]+)", re.IGNORECASE)
_TAG = re.compile(r"\[(production|data|security)\]", re.IGNORECASE)
_TAGS = ("data", "production", "security")
_BACKTICK = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_LOCATION = re.compile(r"(?::\d+(?:-\d+)?|::[^\s]+)$")
_OID = re.compile(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})")
_ROOTS = (PLANS_ARCHIVE, REVIEW_REPORTS, SPECS_DIR)
_FALLBACKS = ("refs/remotes/origin/main", "refs/remotes/origin/master",
              "refs/heads/main", "refs/heads/master")

# Projection of check_issues' FINDING grammar. The issue checker is optional.
_FINDING = re.compile(r"^\s*(?:[-*+]\s+)?[*_]*FINDING\s+(\S+=.*)$")
_FINDING_KEYS = {"sev", "action", "issue", "gate", "origin", "kind", "by", "class", "rule", "at"}
_FINDING_ACTIONS = {"fix", "accept", "follow-up"}
_AT = re.compile(r"^(-|[^\s:]+(:[1-9][0-9]*(-[1-9][0-9]*)?)?)$")


class ReadError(Exception):
    """A read that cannot support a complete result."""


class Risk(NamedTuple):
    id: str
    source: str
    text: str
    tags: frozenset[str]
    paths: frozenset[str]


class Close(NamedTuple):
    source: str
    targets: str


@dataclass
class Snapshot:
    ref: str | None
    sources: frozenset[str] = frozenset()
    risks: list[Risk] = field(default_factory=list)
    closes: list[Close] = field(default_factory=list)
    error: str | None = None

    def protected_sources(self) -> set[str]:
        return {r.source for r in self.risks} | {c.source for c in self.closes}


def display(text: str) -> str:
    """Preserve readable Unicode and escape terminal controls and raw path bytes."""
    return "".join(
        ascii(char)[1:-1] if unicodedata.category(char) in {"Cc", "Cf", "Cs"} else char
        for char in text
    )


def literal_git_environment(env: dict[str, str] | None = None) -> dict[str, str]:
    """Use literal pathspecs even when the caller configured another Git pathspec mode."""
    env = git_environment(env)
    for name in ("GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS"):
        env.pop(name, None)
    env["GIT_LITERAL_PATHSPECS"] = "1"
    return env


class GitRead:
    """Local-only reads with one deadline shared by each consumer view."""

    def __init__(self, root: Path):
        self.root = root
        self.deadline = time.monotonic() + 20
        self.env = literal_git_environment()

    def run(self, *args: str, data: bytes | None = None) -> bytes:
        command = args[0]
        timeout = min(10, self.deadline - time.monotonic())
        if timeout <= 0:
            raise ReadError(f"Git read deadline expired before {command}")
        try:
            result = subprocess.run(
                ["git", "--no-lazy-fetch", *args], cwd=self.root, env=self.env,
                input=data, capture_output=True, timeout=timeout, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ReadError(f"Git {command} timed out") from exc
        except OSError as exc:
            raise ReadError(f"could not run Git {command}") from exc
        if result.returncode or result.stderr:
            raise ReadError(f"local Git {command} failed or warned")
        return result.stdout

    def pin(self, ref: str | None, *, exact: bool = False) -> str:
        if ref is None:
            ref = self.integration_object()
            exact = True
        if exact and not is_object_id(ref):
            raise ReadError("integration base is missing or is not a full object ID")
        # A leading option in an explicit CLI ref can only be read as a revision.
        raw = self.run("rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
        sha = raw.removesuffix(b"\n").decode("ascii", "replace")
        if not is_object_id(sha) or (exact and sha != ref.lower()):
            raise ReadError("selected object is not the exact local commit")
        return sha

    def integration_object(self) -> str:
        raw = self.run("for-each-ref", "--sort=refname",
                       "--format=%(refname)%00%(symref)%00%(objectname)",
                       "refs/remotes/", "refs/heads/")
        refs: dict[str, str] = {}
        defaults: list[str] = []
        if raw and not raw.endswith(b"\n"):
            raise ReadError("incomplete Git ref inventory")
        for line in raw.decode("utf-8", "surrogateescape").split("\n")[:-1]:
            fields = line.split("\0")
            if len(fields) != 3:
                raise ReadError("invalid Git ref inventory")
            name, symref, oid = fields
            prefixes = ("refs/remotes/", "refs/heads/")
            if (not name.startswith(prefixes) or name in refs or not is_object_id(oid)
                    or (symref and not symref.startswith("refs/"))):
                raise ReadError("invalid Git ref inventory")
            refs[name] = oid
            if name.startswith(prefixes[0]) and symref.startswith(prefixes[0]):
                defaults.append(symref)
        local = ["refs/heads/" + ref.split("/", 3)[3] for ref in defaults if ref.count("/") >= 3]
        for name in (*defaults, *local, *_FALLBACKS):
            if name in refs:
                # The inventory already pinned the OID; never resolve the branch a second time.
                return refs[name]
        raise ReadError("no local integration branch found")

    def blobs(self, sha: str, roots: tuple[str, ...], select) -> dict[str, str]:
        tree = self.run("ls-tree", "--full-tree", "-r", "-t", "-z", sha, "--", *roots)
        entries: dict[str, str] = {}
        for row in _nul_fields(tree):
            metadata, tab, path = row.partition("\t")
            parts = metadata.split(" ")
            if (not tab or not path or len(parts) != 3 or not is_object_id(parts[2])
                    or (parts[0], parts[1]) not in {("040000", "tree"), ("100644", "blob"),
                                                   ("100755", "blob"), ("120000", "blob"),
                                                   ("160000", "commit")}):
                raise ReadError("invalid Git tree listing")
            if select(path):
                if parts[0] not in ("100644", "100755") or path in entries:
                    raise ReadError(f"invalid record entry: {path}")
                entries[path] = parts[2]
        if not entries:
            return {}
        batch = self.run("cat-file", "--batch",
                         data="".join(oid + "\n" for oid in entries.values()).encode("ascii"))
        return _decode_batch(entries, batch)


def is_object_id(ref: object) -> bool:
    return isinstance(ref, str) and _OID.fullmatch(ref) is not None


def _nul_fields(raw: bytes) -> list[str]:
    if raw and not raw.endswith(b"\0"):
        raise ReadError("incomplete NUL-delimited Git output")
    return raw.decode("utf-8", "surrogateescape").split("\0")[:-1]


def _decode_batch(entries: dict[str, str], batch: bytes) -> dict[str, str]:
    stream = io.BytesIO(batch)
    records: dict[str, str] = {}
    for path, oid in entries.items():
        header = stream.readline()
        match = re.fullmatch(rb"([0-9a-f]+) blob ([0-9]{1,20})\n", header)
        if not match or match[1] != oid.encode("ascii"):
            raise ReadError(f"could not read record blob: {path}")
        size = int(match[2])
        if size >= len(batch) - stream.tell():
            raise ReadError(f"incomplete record blob: {path}")
        body = stream.read(size)
        if stream.read(1) != b"\n":
            raise ReadError(f"invalid record blob boundary: {path}")
        try:
            records[path] = body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ReadError(f"record is not UTF-8: {path}") from exc
        if problem := ambiguity_problem(records[path]):
            raise ReadError(f"{path}: {problem}")
    if stream.read(1):
        raise ReadError("unexpected data after Git record blobs")
    return records


def _direct_markdown(path: str, directory: str) -> bool:
    prefix = directory + "/"
    return path.startswith(prefix) and path.endswith(".md") and "/" not in path[len(prefix):]


def _record(path: str) -> bool:
    return (any(_direct_markdown(path, root) for root in _ROOTS[:2])
            or record_kind(path) == "spec-plan")


def _normalize(text: str) -> str:
    return " ".join(text.split())


def _hash(text: str) -> str:
    return hashlib.sha1(_normalize(text).encode()).hexdigest()[:8]


def _path(token: str) -> str:
    return _LOCATION.sub("", token.removeprefix("./"))


def _paths(text: str) -> frozenset[str]:
    return frozenset(path for match in _BACKTICK.finditer(text)
                     if (path := _path(match[2])) and ("/" in path or Path(path).suffix))


def _risk(key: str, suffix: str, source: str, text: str, *, reason: str | None = None,
          at: str = "") -> Risk:
    metadata = text if reason is None else reason
    paths = _paths(metadata)
    if at != "-" and (location := _path(at).replace("%20", " ")):
        paths |= {location}
    return Risk(f"{key}:{suffix}", source, _normalize(text),
                frozenset(tag.lower() for tag in _TAG.findall(metadata)), paths)


def _residual_items(lines: list[Line]):
    level = None
    item: list[str] = []
    indent = 0
    blank = False
    previous = 0
    for number, line, continued in lines:
        gap = number > previous + 1
        previous = number
        expanded = line.expandtabs(4)
        leading = len(expanded) - len(expanded.lstrip())
        title = None if continued else heading(line)
        if title and (not item or leading < indent):
            if item:
                yield " ".join(item)
                item = []
            if title[0] >= 2 and title[1].casefold().startswith("residual"):
                level = title[0]
            elif level is not None and title[0] <= level:
                level = None
            continue
        if level is None:
            continue
        bullet = _LIST.match(line)
        if bullet and (not item or len(bullet[1]) < indent):
            if item:
                yield " ".join(item)
            item = [bullet[2]]
            indent = len(line[:bullet.start(2)].expandtabs(4))
        elif item and line.strip():
            if leading >= indent or not (blank or gap):
                item.append(line.strip())
            else:
                yield " ".join(item)
                item = []
        blank = not line.strip()
    if item:
        yield " ".join(item)


def _valid_at(value: str) -> bool:
    match = _AT.fullmatch(value)
    if not match:
        return False
    first, _, last = (match[2] or "").lstrip(":").partition("-")
    return not last or (len(first), first) <= (len(last), last)


_TITLE_KEYS = {
    "by": re.compile(r"^[a-z][a-z0-9.-]*$").fullmatch,
    "class": {"mechanical", "testable", "judgment"}.__contains__,
    "rule": re.compile(r"^[\w.:/-]+$").fullmatch,
    "at": _valid_at,
}


def _finding(match: re.Match, source: str, key: str) -> Risk | None:
    tokens = match[1].split()
    fields: dict[str, str] = {}
    ambiguous = False
    conflicting_action = False
    index = 0
    for index, token in enumerate(tokens):
        name, eq, value = token.partition("=")
        if not eq or name not in _FINDING_KEYS:
            break
        if name in _TITLE_KEYS and not _TITLE_KEYS[name](value):
            following = tokens[index + 1].partition("=") if index + 1 < len(tokens) else ("", "", "")
            if following[1] and following[0] in _FINDING_KEYS:
                ambiguous = True
                continue
            break  # Legacy title starting with a field name and an invalid value.
        if name in fields:
            ambiguous = True
            conflicting_action |= name == "action" and fields[name] != value
        fields[name] = value
    else:
        index = len(tokens)
    action = fields.get("action")
    title = " ".join(tokens[index:])
    if action not in _FINDING_ACTIONS or conflicting_action or (ambiguous and action == "accept"):
        raise ReadError(f"ambiguous FINDING fields in {source}")
    if action != "accept":
        return None
    if not title:
        raise ReadError(f"accepted FINDING has no title in {source}")
    at = fields.get("at", "")
    return _risk(key, "f-" + _hash(f"{title} {at}"), source, title, at=at)


def _payload(marker: re.Match) -> str:
    # In **Marker:** the closing emphasis starts the capture, unlike **Marker**:.
    prefix = marker.string[:marker.start(1)]
    wrapped = re.search(r"([*_]+)[A-Za-z-]+:$", prefix)
    return marker[1].removeprefix(wrapped[1] if wrapped else "").strip()


def _parse(snapshot: Snapshot, source: str, text: str) -> None:
    lines = visible(text)
    snapshot.closes.extend(Close(source, _payload(close).partition("—")[0].strip())
                           for line in lines if (close := _CLOSE.match(line.text)))
    if source.startswith(REVIEW_REPORTS + "/"):
        key = Path(source).stem
        for _, line, _ in lines:
            if (match := _FINDING.match(line)) and (risk := _finding(match, source, key)):
                snapshot.risks.append(risk)
        return

    key = plan_stem(source)
    for item in _residual_items(lines):
        label = _LABEL.match(item)
        snapshot.risks.append(_risk(key, label["label"] if label else "h" + _hash(item), source, item))
    for _, line, _ in lines:
        if refute := REFUTE_LINE.match(line):
            for entry in _RESIDUAL.finditer(refute["text"]):
                suffix = f"r{refute['round']}-{_normalize(entry[1])}"
                snapshot.risks.append(_risk(key, suffix, source, entry[2]))
        if dod := DOD_DEVIATION.match(line):
            payload = _normalize(_payload(dod))
            _, sep, reason = payload.partition("—")
            if not _DOD_CONTINUES.match(payload):
                metadata = reason if sep else ("" if _DOD_OPEN.match(payload) else payload)
                snapshot.risks.append(_risk(key, "dod-" + _hash(payload), source, payload, reason=metadata))


def _collect_pinned(reader: GitRead, sha: str) -> Snapshot:
    records = reader.blobs(sha, _ROOTS, _record)
    snapshot = Snapshot(sha, frozenset(records))
    for source, text in records.items():
        _parse(snapshot, source, text)
    return snapshot


def collect(root: Path, ref: str | None = None, *, exact: bool = False) -> Snapshot:
    reader = GitRead(root)
    sha = None
    try:
        # exact=True is the train contract; None there must not select a default.
        if exact and not is_object_id(ref):
            raise ReadError("integration base is missing or is not a full object ID")
        sha = reader.pin(ref, exact=exact)
        return _collect_pinned(reader, sha)
    except ReadError as exc:
        return Snapshot(sha or ref, error=display(str(exc))[:240])


def _register(snapshot: Snapshot) -> tuple[list[Risk], list[str]]:
    by_id: dict[str, dict[str, Risk]] = {}
    for risk in snapshot.risks:
        group = by_id.setdefault(risk.id.casefold(), {})
        if prior := group.get(risk.source):
            risk = Risk(min(prior.id, risk.id), risk.source, min(prior.text, risk.text),
                        prior.tags | risk.tags, prior.paths | risk.paths)
        group[risk.source] = risk
    closed: set[str] = set()
    unmatched: set[str] = set()
    for close in snapshot.closes:
        if close.source.startswith(REVIEW_REPORTS + "/"):
            continue  # Report declarations matter only to tidy's retention scan.
        targets = [target.strip() for target in close.targets.split(",")]
        if not all(_ID.fullmatch(target) for target in targets):
            unmatched.add(f"{close.source}: malformed Closes-risk declaration")
            continue
        for target in targets:
            folded = target.casefold()
            group = by_id.get(folded, {})
            if len(group) > 1:
                reason = "ambiguous"
            elif not group:
                reason = "unknown"
            elif plan_stem(next(iter(group))).casefold() == plan_stem(close.source).casefold():
                reason = "self"
            else:
                closed.add(folded)
                continue
            unmatched.add(f"{close.source}: {reason} close for {target}")
    risks = [risk for key, group in by_id.items() if key not in closed for risk in group.values()]
    return sorted(risks, key=lambda r: (tuple(sorted(r.tags)), r.id.casefold(), r.source)), sorted(unmatched)


def _matches(risk: Risk, files: set[str]) -> bool:
    return any(path == candidate or (path.endswith("/") and candidate.startswith(path))
               or ("/" not in path and path == candidate.rsplit("/", 1)[-1])
               or ("/" not in candidate and candidate == path.rsplit("/", 1)[-1])
               for path in risk.paths for candidate in files if path and candidate)


def open_count(snapshot: Snapshot) -> int | None:
    return None if snapshot.error else len(_register(snapshot)[0])


def list_result(snapshot: Snapshot, files: list[str] | None = None) -> dict:
    if snapshot.error:
        return {"status": "unknown", "ref": display(snapshot.ref) if snapshot.ref else None,
                "error": snapshot.error, "open": None, "risks": None, "unmatched_closes": []}
    risks, unmatched = _register(snapshot)
    if files:
        paths = {path for file in files if (path := file.removeprefix("./"))}
        risks = [risk for risk in risks if _matches(risk, paths)]
    return {"status": "complete", "ref": snapshot.ref, "error": None, "open": len(risks),
            "risks": [{"id": display(r.id), "source": display(r.source), "text": display(r.text),
                       "tags": sorted(r.tags), "paths": [display(p) for p in sorted(r.paths)]} for r in risks],
            "unmatched_closes": [display(line)[:240] for line in unmatched]}


def deploy_result(snapshot: Snapshot) -> dict:
    ref = display(snapshot.ref) if snapshot.ref else None
    lines = [f"Deploy risks — integration-base{f' {ref}' if ref else ''}",
             "Active plans and candidate changes are outside this preview. Deploy-wide risk total unknown."]
    if snapshot.error:
        lines.append(f"Integration-base open total unknown — {snapshot.error}")
    else:
        risks, _ = _register(snapshot)
        for tag in _TAGS:
            lines.extend(f"  [{tag}] {display(r.id)} ({display(r.source)}): {display(r.text)}"
                         for r in risks if tag in r.tags)
        if not any(r.tags for r in risks):
            lines.append("  no tagged risks in the scanned base records")
        lines.append(f"  {sum(not r.tags for r in risks)} unclassified")
    return {"scope": "integration-base", "ref": ref,
            "status": "unknown" if snapshot.error else "complete", "lines": lines}


def _diff_files(reader: GitRead, sha: str, tip: str) -> tuple[set[str], set[str]]:
    if not is_object_id(tip):
        raise ReadError("execute tip is not a full commit ID")
    fields = _nul_fields(reader.run("diff", "--name-status", "-z", "--no-renames",
                                    "--no-ext-diff", f"{sha}...{tip}", "--"))
    if len(fields) % 2:
        raise ReadError("incomplete execute diff")
    files, plans = set(), set()
    for status, path in zip(fields[::2], fields[1::2]):
        if not re.fullmatch(r"[ADMT]", status) or not path:
            raise ReadError("invalid execute diff")
        files.add(path)
        if status != "D" and record_kind(path) in ("plan", "spec-plan"):
            plans.add(path)
    return files, plans


def brief_note(root: Path, branch_tip: str) -> str | None:
    if not branch_tip:
        return None
    reader = GitRead(root)
    try:
        sha = reader.pin(None)
        files, plans = _diff_files(reader, sha, branch_tip)
        if not files:
            return None
        if plans:
            records = reader.blobs(branch_tip, tuple(sorted(plans)), plans.__contains__)
            if records.keys() != plans:
                raise ReadError("changed execute plan is missing from the tip")
            for text in records.values():
                files.update(_paths("\n".join(line for _, line in visible_lines(text))))
        rows = [risk for risk in _register(_collect_pinned(reader, sha))[0] if _matches(risk, files)]
    except ReadError as exc:
        return f"Open risks unknown — {display(str(exc))[:240]}. See `risks.py list`."
    if not rows:
        return None
    lines = ["Open risks matching execute files:"]
    for risk in rows[:8]:
        tags = "".join(f" [{tag}]" for tag in sorted(risk.tags))
        lines.append(f"- {display(risk.id)}{tags} ({display(risk.source)}) — {display(risk.text)}"[:200])
    if len(rows) > 8:
        lines.append(f"- {len(rows) - 8} more matching risks")
    examples = " ".join(shlex.quote(display(path)) for path in sorted(files)[:3])
    pointer = "See `risks.py list --files"
    lines.append(f"{pointer} {examples}`" if len(examples) <= 235 else f"{pointer} …`")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list")
    listing.add_argument("--files", nargs="+")
    listing.add_argument("--json", action="store_true")
    sub.add_parser("deploy").add_argument("--ref")
    args = parser.parse_args(argv)
    snapshot = collect(Path.cwd(), getattr(args, "ref", None))
    if args.command == "deploy":
        print("\n".join(deploy_result(snapshot)["lines"]))
    else:
        result = list_result(snapshot, args.files)
        if args.json:
            print(json.dumps(result, indent=2))
        elif snapshot.error:
            print(f"Register open total unknown — {snapshot.error}")
        else:
            print(f"Register at {result['ref']} — {result['open']} open")
            for row in result["risks"]:
                tags = "".join(f" [{tag}]" for tag in row["tags"])
                paths = ", ".join(row["paths"])
                print(f"- {row['id']}{tags} ({row['source']}): {row['text']}"
                      + (f" — files: {paths}" if paths else ""))
            for line in result["unmatched_closes"]:
                print(f"- unmatched close: {line}")
    if snapshot.error:
        print(f"risks: {snapshot.error}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
