"""Committed umbrella policy, ownership and per-part review state."""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import check_review as review
from process_git import GitUnavailable, fork_point, git_run, path_matches

DIRECTORY = ".process-work/umbrellas"
ARCHIVE = f"{DIRECTORY}/archive"
STEM = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[a-z0-9-]+")
PART_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")
# A colon marks declarations (including unknown ones). Only the three known
# keywords also signal a malformed declaration when the colon is missing.
MACHINE = re.compile(
    r"^[ \t]*(?:[-*+]\s+|[0-9]+[.)]\s+)?"
    r"(umbrella-(?:[\w-]+(?=[ \t]*:)|(?:part|grant|drop)(?![\w-])))(.*)$"
)
REGULAR = {"100644", "100755"}
STAYS_ACTIVE = re.compile(review._LEAD + r"plan-stays-active[*_]*\s*:", re.IGNORECASE | re.MULTILINE)


class PolicyError(ValueError):
    """A proposed change violates the umbrella contract."""


class Entry(NamedTuple):
    mode: str
    kind: str
    oid: str


@dataclass
class Part:
    umbrella: str
    id: str
    issue: int
    branch: str
    plan: str
    owns: tuple[str, ...]
    rounds: int | None
    state: str = "open"
    grants: list[str] = field(default_factory=list)
    # U3.5: the parts that must land first (`after=`); `waiting` is set by `authority` to
    # the open part's predecessors not landed yet — `dropped` names the dropped ones
    after: tuple[str, ...] = ()
    waiting: tuple[str, ...] = ()
    dropped: tuple[str, ...] = ()

    @property
    def plans(self) -> tuple[str, str]:
        return f"{review.PLANS_ACTIVE}/{self.plan}.md", f"{review.PLANS_ARCHIVE}/{self.plan}.md"

    @property
    def work_keys(self) -> set:
        return {review.work_key(work) for work in review._plan_work_ids(
            self.plan, f"issue: #{self.issue}", include_dedated=True)}


@dataclass
class Policy:
    parts: dict[str, Part] = field(default_factory=dict)
    drops: dict[str, str] = field(default_factory=dict)
    branch_grants: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class Snapshot:
    default: str
    target_ref: str
    target: str | None
    tip: str | None
    target_entries: dict[str, Entry]
    tip_entries: dict[str, Entry]

    @property
    def active(self) -> bool:
        return bool(self.target_entries or self.tip_entries)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return git_run(root, *args, timeout=60, text=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise review.GitReadError(f"git {args[0]} failed ({exc})") from exc


def _read(root: Path, *args: str) -> bytes:
    return review._git_read(root, *args, strict=True)


def commit_at(root: Path, ref: str) -> str | None:
    """Resolve an exact ref or HEAD; distinguish missing from unreadable."""
    if ref != "HEAD" and not _ref_exists(root, ref):
        return None
    result = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if result.returncode == 0:
        return result.stdout.decode("ascii").strip()
    raise review.GitReadError(f"cannot read umbrella ref {ref}")


def _ref_exists(root: Path, ref: str) -> bool:
    exists = _git(root, "show-ref", "--exists", ref)
    if exists.returncode in (0, 2):
        return exists.returncode == 0
    if exists.returncode == 129:
        # Older Git has no --exists. Check broken refs through the diagnostics
        # and catch dangling symbolic refs that for-each-ref can omit.
        listed = _git(root, "for-each-ref", "--format=%(refname)", ref)
        if listed.returncode == 0 and not listed.stderr:
            if ref.encode() in listed.stdout.splitlines():
                return True
            symbolic = _git(root, "symbolic-ref", "--quiet", "--no-recurse", ref)
            if symbolic.returncode == 1 and not symbolic.stderr:
                return False
    raise review.GitReadError(f"cannot read umbrella ref {ref}")


def default_branch(root: Path, *, origin: bool = False) -> str:
    default = "main" if commit_at(root, "refs/heads/main") else "master"
    return _origin_default(root, default) if origin else default


def _origin_default(root: Path, default: str) -> str:
    # A clone on a feature branch need not have a local main. Only fall
    # back to its exact origin ref when the legacy target is absent.
    if (default == "master" and not _ref_exists(root, "refs/remotes/origin/master")
            and _ref_exists(root, "refs/remotes/origin/main")):
        return "main"
    return default


def _entries(root: Path, tree: str, *paths: str, include_trees: bool = False) -> dict[str, Entry]:
    options = ("-t",) if include_trees else ()
    out = _read(root, "ls-tree", "--full-tree", "-z", *options, tree, *(("--", *paths) if paths else ()))
    entries = {}
    for raw in out.split(b"\0")[:-1]:
        meta, name = raw.split(b"\t", 1)
        entries[name.decode("utf-8", errors="surrogateescape")] = Entry(*meta.decode("ascii").split())
    return entries


def _directories(root: Path, sha: str, *paths: str) -> dict[str, Entry]:
    # A parent and child pathspec can make ls-tree descend and list siblings.
    # Include the parent tree and only validate the explicitly requested paths.
    entries = _entries(root, sha, *paths, include_trees=True)
    for path in paths:
        if (entry := entries.get(path)) and entry.kind != "tree":
            raise review.GitReadError(f"{path} at {sha[:12]} is not a tree")
    return entries


def _direct_markdown(root: Path, sha: str | None) -> dict[str, Entry]:
    if not sha:
        return {}
    ancestors = _directories(root, sha, DIRECTORY, ".process-work")
    directory = ancestors.get(DIRECTORY)
    if directory is None:
        return {}
    return {f"{DIRECTORY}/{name}": entry for name, entry in _entries(root, directory.oid).items()
            if name.endswith(".md")}


def probe(root: Path, tip: str | None = "HEAD") -> Snapshot:
    """Pin the integration target and, for landing checks, the candidate tip."""
    legacy_default = default_branch(root)
    local_only = not _read(root, "remote").strip()
    default = legacy_default if local_only else _origin_default(root, legacy_default)
    target_ref = f"refs/heads/{default}" if local_only else f"refs/remotes/origin/{default}"
    target = commit_at(root, target_ref)
    tip = commit_at(root, tip) if tip == "HEAD" else tip
    target_entries = _direct_markdown(root, target)
    tip_entries = target_entries if tip == target else _direct_markdown(root, tip)
    if target_entries or tip_entries:
        if local_only or target is None:
            raise review.GitReadError(f"umbrella policy requires a readable refs/remotes/origin/{default}")
        try:
            for path, entry in target_entries.items():
                _regular(entry, path)
        except PolicyError as exc:
            raise review.GitReadError(str(exc)) from exc
        for path, entry in tip_entries.items():
            _regular(entry, path)
        review._blob_texts(root, [entry.oid for entry in (*target_entries.values(), *tip_entries.values())],
                           strict=True)
    elif default != legacy_default:
        # The origin/main fallback is only for umbrella routing.
        return Snapshot(legacy_default, f"refs/remotes/origin/{legacy_default}", None, tip, {}, {})
    return Snapshot(default, target_ref, target, tip, target_entries, tip_entries)


def _branch(root: Path, text: str, forbidden: set[str]) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9._/-]+", text) and text not in forbidden
                and _git(root, "check-ref-format", f"refs/heads/{text}").returncode == 0
                and not text.startswith("-"))


def _glob(value: str) -> str:
    parts = value.removesuffix("/").split("/")
    if "\\" in value or any(s in ("", ".", "..") for s in parts) or parts[0] == ".process-work":
        raise PolicyError(f"invalid ownership glob {value!r}")
    return value


def _fields(tokens: list[str]) -> dict[str, str]:
    fields = {}
    for token in tokens:
        key, sep, value = token.partition("=")
        if not sep or not value or key in fields:
            raise PolicyError(f"invalid or duplicate field {token!r}")
        fields[key] = value
    return fields


def _reason(text: str) -> tuple[str, str]:
    fields, _, reason = text.partition(" — ")
    if not reason.strip():
        raise PolicyError("a grant or drop needs a reason after ' — '")
    return fields, reason.strip()


def _fence_problem(text: str, patterns: tuple[re.Pattern[str], ...] | None = None) -> str | None:
    return review.unclosed_fence_problem(text, patterns) or review.fence_drift_problem(text)


def _parse(root: Path, stem: str, text: str, forbidden: set[str]) -> Policy:
    if problem := _fence_problem(text, (MACHINE,)):
        raise PolicyError(f"{stem}.md: {problem}")
    policy = Policy()
    grants = {}
    for number, line in review.fenced_lines(text)[0]:
        match = MACHINE.match(line)
        if not match:
            continue
        kind, body = match.groups()
        try:
            if not body.startswith(":"):
                raise PolicyError(f"expected {kind}:")
            body = body[1:].strip()
            if kind == "umbrella-part":
                ident, *tokens = body.split()
                fields = _fields(tokens)
                if (not PART_ID.fullmatch(ident) or ident in policy.parts
                        or fields.keys() - {"issue", "branch", "plan", "owns", "rounds", "after"}
                        or not {"issue", "branch", "plan", "owns"} <= fields.keys()):
                    raise PolicyError("invalid or duplicate part declaration")
                value = fields["issue"].removeprefix("#")
                if not re.fullmatch(r"[0-9]+", value) or (issue := int(value)) <= 0:
                    raise PolicyError("expected a positive issue number")
                branch, plan = fields["branch"], fields["plan"]
                leaf = branch.rsplit("/", 1)[-1]
                if (not _branch(root, branch, forbidden) or review.branch_issue(branch) != str(issue)
                        or not (leaf == str(issue) or leaf.startswith(f"{issue}-"))):
                    raise PolicyError(f"branch {branch!r} must start its leaf with {issue}")
                if not STEM.fullmatch(plan) or plan.endswith("-plan"):
                    raise PolicyError(f"invalid or reserved plan stem {plan!r}")
                owns = tuple(_glob(glob) for glob in fields["owns"].split(","))
                rounds = None
                if "rounds" in fields:
                    value = fields["rounds"]
                    if not re.fullmatch(r"[0-9]+", value) or not 1 <= (rounds := int(value)) <= 20:
                        raise PolicyError("rounds must be an integer from 1 to 20")
                after = tuple(fields["after"].split(",")) if "after" in fields else ()
                if (any(not PART_ID.fullmatch(name) for name in after) or len(set(after)) != len(after)
                        or ident in after):
                    raise PolicyError("after= names other part ids, each once")
                policy.parts[ident] = Part(stem, ident, issue, branch, plan, owns, rounds, after=after)
            elif kind == "umbrella-drop":
                ident, reason = _reason(body)
                if not PART_ID.fullmatch(ident) or ident in policy.drops:
                    raise PolicyError("invalid or duplicate drop")
                policy.drops[ident] = reason
            elif kind == "umbrella-grant":
                tokens, reason = _reason(body)
                fields = _fields(tokens.split())
                if set(fields) == {"branch", "path"} and _branch(root, fields["branch"], forbidden):
                    key = ("branch", fields["branch"])
                elif set(fields) == {"to", "path"} and PART_ID.fullmatch(fields["to"]):
                    key = ("to", fields["to"])
                else:
                    raise PolicyError("a grant needs exactly one valid recipient and path")
                path = _glob(fields["path"])
                if (key, path) in grants:
                    raise PolicyError("duplicate grant")
                grants[key, path] = reason
            else:
                raise PolicyError(f"unknown umbrella declaration {kind!r}")
        except ValueError as exc:
            raise PolicyError(f"{stem}.md:{number}: {exc or 'invalid declaration'}") from exc
    if not policy.parts or policy.drops.keys() - policy.parts.keys():
        raise PolicyError(f"{stem}.md: expected at least one part and known drop recipients")
    _check_order(stem, policy)
    for (key, path) in grants:
        kind, recipient = key
        if kind == "branch":
            policy.branch_grants.setdefault(recipient, []).append(path)
        elif recipient in policy.parts:
            policy.parts[recipient].grants.append(path)
        else:
            raise PolicyError(f"{stem}.md: unknown part grant recipient {recipient!r}")
    return policy


def _check_order(stem: str, policy: Policy) -> None:
    """U3.5: every `after=` names a part of the same umbrella, and the order has no cycle."""
    for part in policy.parts.values():
        if unknown := [name for name in part.after if name not in policy.parts]:
            raise PolicyError(f"{stem}.md: part {part.id!r} is after unknown part(s) {', '.join(unknown)}")
    done: set[str] = set()

    def visit(ident: str, path: list[str]) -> None:
        if ident in path:
            cycle = " -> ".join([*path[path.index(ident):], ident])
            raise PolicyError(f"{stem}.md: the after= order is cyclic ({cycle})")
        if ident in done:
            return
        for name in policy.parts[ident].after:
            visit(name, [*path, ident])
        done.add(ident)

    for ident in policy.parts:
        visit(ident, [])


def _order_states(policy: Policy) -> None:
    """An open part waits while a predecessor has not landed; a dropped predecessor never
    lands, so its dependents wait until a lead edit drops them too or removes the `after=`."""
    for part in policy.parts.values():
        if part.state != "open" or not part.after:
            continue
        part.waiting = tuple(n for n in part.after if policy.parts[n].state != "landed")
        part.dropped = tuple(n for n in part.after if policy.parts[n].state == "dropped")


def _regular(entry: Entry, path: str) -> None:
    if entry.mode not in REGULAR or entry.kind != "blob":
        raise PolicyError(f"{path!r} must be a regular Markdown file")


def read_policies(root: Path, entries: dict[str, Entry]) -> dict[str, Policy]:
    if not entries:
        return {}
    for path, entry in entries.items():
        _regular(entry, path)
        if not STEM.fullmatch(Path(path).stem):
            raise PolicyError(f"invalid umbrella path {path!r}")
    texts = review._blob_texts(root, [entry.oid for entry in entries.values()], strict=True)
    forbidden = {ref.removeprefix("refs/heads/") for ref in review.integration_targets(root)}
    policies = {Path(path).stem: _parse(root, Path(path).stem, texts[entry.oid], forbidden)
                for path, entry in entries.items()}
    keys, branches = set(), set()
    for part in all_parts(policies):
        # A phase is part of the key, after normalizing issue aliases in its base.
        identities = {(phase, key) for phase in ("code", "plan") for key in part.work_keys}
        if part.branch in branches or keys & identities:
            raise PolicyError(f"{part.umbrella}/{part.id}: duplicate branch or review work identity")
        keys.update(identities)
        branches.add(part.branch)
    for stem, policy in policies.items():
        if branches & policy.branch_grants.keys():
            raise PolicyError(f"{stem}.md: branch grant names a bound part branch")
    return policies


def all_parts(policies: dict[str, Policy]) -> list[Part]:
    return [part for policy in policies.values() for part in policy.parts.values()]


def _plan_entries(root: Path, sha: str, parts: list[Part]) -> dict[str, Entry]:
    if not parts:
        return {}
    entries = _entries(root, sha, review.PLANS_ACTIVE, review.PLANS_ARCHIVE,
                       *(path for part in parts for path in part.plans))
    for directory in (review.PLANS_ACTIVE, review.PLANS_ARCHIVE):
        if directory in entries and entries[directory].kind != "tree":
            raise review.GitReadError(f"{directory} at {sha[:12]} is not a tree")
    return entries


def plan_text(root: Path, entry: Entry, path: str, part: Part) -> str:
    _regular(entry, path)
    raw = review._blob_texts(root, [entry.oid], strict=True)[entry.oid]
    declarations = (*review.BLOCKING_LINES, *review.CLEARING_LINES, review.OPEN_TASK, STAYS_ACTIVE)
    if problem := _fence_problem(raw, declarations):
        raise PolicyError(f"{path}: {problem}")
    text = review._unfenced(raw)
    literal = f"issue: #{part.issue}"
    for source in (raw, text):
        matches = list(review.ISSUE_DECL.finditer(source))
        if len(matches) == 1:
            start = source.rfind("\n", 0, matches[0].start(1)) + 1
            if source[start:].splitlines()[0] == literal:
                continue
        raise PolicyError(f"{path} requires the sole literal declaration {literal!r}")
    try:
        tier = review.plan_tier(text)
    except ValueError as exc:
        raise PolicyError(f"{path} requires a valid tier") from exc
    if tier is None:
        raise PolicyError(f"{path} requires a valid tier")
    return text


def authority(root: Path, snapshot: Snapshot, *, errors: dict | None = None) -> dict[str, Policy]:
    """Read integration policy. Tower may retain rows with unjudgeable plan state."""
    try:
        policies = read_policies(root, snapshot.target_entries)
    except PolicyError as exc:
        raise review.GitReadError(str(exc)) from exc
    parts = []
    for policy in policies.values():
        for part in policy.parts.values():
            if part.id in policy.drops:
                part.state = "dropped"
            else:
                parts.append(part)
    try:
        entries = _plan_entries(root, snapshot.target, parts)
    except review.GitReadError as exc:
        if errors is None:
            raise
        for part in parts:
            part.state = "unknown"
            errors[part.branch] = str(exc)
        for policy in policies.values():
            _order_states(policy)
        return policies
    for part in parts:
        active, archive = part.plans
        try:
            if active in entries:
                raise PolicyError(f"unexpected active part plan {active} on integration")
            if archive in entries:
                plan_text(root, entries[archive], archive, part)
                part.state = "landed"
        except (PolicyError, review.GitReadError) as exc:
            if errors is None:
                raise review.GitReadError(str(exc)) from exc
            part.state = "unknown"
            errors[part.branch] = str(exc)
    for policy in policies.values():
        _order_states(policy)
    return policies


def range_fork(root: Path, snapshot: Snapshot) -> str:
    try:
        return fork_point(root, snapshot.target, snapshot.tip)
    except (GitUnavailable, ValueError) as exc:
        raise review.GitReadError(str(exc)) from exc


def _under(path: str, directory: str) -> bool:
    return path == directory or path.startswith(directory + "/")


def _matches(globs: list[str] | tuple[str, ...], path: str) -> bool:
    return any(path_matches(glob, path) for glob in globs)


def _lead_change(root: Path, snapshot: Snapshot, policies: dict[str, Policy], paths: set[str],
                 fork: str, branch: str, bound: Part | None) -> None:
    if bound or not all(_under(path, DIRECTORY) for path in paths):
        raise PolicyError("policy changes require an umbrella-only branch outside all part bindings")
    if fork != snapshot.target:
        raise PolicyError(f"lead changes must be based on {snapshot.target_ref}")
    candidate = read_policies(root, snapshot.tip_entries)
    if any(p.branch == branch for p in all_parts(candidate)):
        raise PolicyError("the lead branch must stay outside the resulting part bindings")
    if len(paths) == 2:
        removed = snapshot.target_entries.keys() - snapshot.tip_entries.keys()
        if len(removed) == 1:
            (source,) = removed
            destination = f"{ARCHIVE}/{Path(source).name}"
            if paths == {source, destination} and not any(
                p.state == "open" for p in policies[Path(source).stem].parts.values()
            ):
                old = _entries(root, snapshot.target, destination)
                new = _entries(root, snapshot.tip, source, destination)
                if not old and new == {destination: snapshot.target_entries[source]}:
                    return
        raise PolicyError("archive the exact committed umbrella only after every part closes")
    if len(paths) != 1 or not paths <= snapshot.tip_entries.keys():
        raise PolicyError("lead changes must add or edit one active umbrella, or archive it exactly")
    (path,) = paths
    stem = Path(path).stem
    current, incoming = policies.get(stem, Policy()), candidate[stem]
    if stem in policies and current.parts.keys() != incoming.parts.keys():
        raise PolicyError("existing umbrella part identities must stay recorded as declared")
    for ident, previous in current.parts.items():
        part = incoming.parts[ident]
        if (previous.issue, previous.branch, previous.plan) != (part.issue, part.branch, part.plan):
            raise PolicyError(f"cannot change the identity of part {ident!r}")
    if any(incoming.drops.get(ident) != reason for ident, reason in current.drops.items()):
        raise PolicyError("existing drops must stay recorded")
    for ident in incoming.drops.keys() - current.drops.keys():
        if ident not in current.parts or current.parts[ident].state != "open":
            raise PolicyError(f"can only drop a part that is open on integration ({ident})")
    fresh = [part for ident, part in incoming.parts.items() if ident not in current.parts]
    entries = _plan_entries(root, snapshot.target, fresh)
    if any(plan in entries for part in fresh for plan in part.plans):
        raise PolicyError("fresh parts must have no active or archived plan on integration")


_DECLARES_AFTER = re.compile(r"^[^\n]*umbrella-part:[^\n]*\safter=", re.MULTILINE)


def _declares_after_bytes(root: Path, oid: str) -> bool:
    try:
        raw = subprocess.run(["git", "cat-file", "blob", oid], cwd=root, capture_output=True,
                             check=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return True  # unknown is a declaration: fail closed
    return re.search(rb"(?m)^[^\n]*umbrella-part:[^\n]*\safter=", raw) is not None


def order_refusals(root: Path, target: str, branches) -> dict[str, str]:
    """U3.5 on the train route: each branch that is an umbrella part waiting on the pinned
    `target` commit for an `after=` predecessor, and why. A strict no-op (the base's train)
    unless a policy there declares `after=`: no refusal, no read failure. With one, an
    unreadable policy raises `review.GitReadError` / `PolicyError`."""
    entries = None
    try:
        entries = _direct_markdown(root, target)
        texts = review._blob_texts(root, [e.oid for e in entries.values()], strict=True) if entries else {}
    except review.GitReadError:
        # the base's train never read the policies here — unless one of them, read as bytes,
        # declares `after=`: then an unreadable policy refuses (verify A4b)
        if any(_declares_after_bytes(root, e.oid) for e in (entries or {}).values()):
            raise PolicyError("an umbrella policy declares after= but cannot be read as UTF-8") from None
        return {}
    if not any(_DECLARES_AFTER.search(text) for text in texts.values()):
        return {}
    for path, entry in entries.items():
        _regular(entry, path)
    parts = {p.branch: p for p in all_parts(authority(root, Snapshot("", "", target, None, entries, {})))}
    out: dict[str, str] = {}
    for branch in branches:
        part = parts.get(branch)
        if part is not None and part.state == "open" and part.waiting:
            out[branch] = (f"{part.umbrella}/{part.id} lands after {', '.join(part.waiting)}, "
                           f"which has not landed on {target[:12]} (umbrella order)")
    return out


class CheckedRange(NamedTuple):
    paths: set[str]
    claims: set[int]
    archive_name: str | None = None
    bound: bool = False


def check_range(root: Path, snapshot: Snapshot, branch: str, fork: str, *, landing: bool = False) -> CheckedRange:
    policies = authority(root, snapshot)
    parts = all_parts(policies)
    bound = next((p for p in parts if p.branch == branch), None)
    if landing and bound and bound.state != "open":
        raise PolicyError(f"{branch} belongs to a {bound.state} part")
    if landing and bound and bound.waiting:
        dropped = f" ({', '.join(bound.dropped)} dropped: drop this part too or remove the after=)" \
            if bound.dropped else ""
        raise PolicyError(f"{bound.umbrella}/{bound.id} lands after {', '.join(bound.waiting)}, "
                          f"which has not landed{dropped}")
    if fork == snapshot.tip:
        return CheckedRange(set(), set())
    paths = review.paths_in_flight(root, snapshot.tip, base=fork, strict=True, no_renames=True)
    open_parts = [p for p in parts if p.state == "open"]
    if open_parts and any(re.search(r"[\udc80-\udcff]", path) for path in paths):
        raise PolicyError("a non-UTF-8 path cannot be checked against umbrella ownership")
    claims = review.issue_refs_in_range(root, snapshot.tip, base=fork, strict=True)
    if any(_under(path, DIRECTORY) for path in paths):
        _lead_change(root, snapshot, policies, paths, fork, branch, bound)
    if bound and bound.state == "open":
        plan = _check_part(root, snapshot, bound, open_parts, paths, claims)
        if not landing:
            return CheckedRange(paths, claims)
        if plan is None:
            raise PolicyError(f"finish requires the plan for {bound.umbrella}/{bound.id}")
        path, text = plan
        if review.OPEN_TASK.search(text) or STAYS_ACTIVE.search(text):
            raise PolicyError(f"{path} must be complete and ready to archive")
        archive_name = Path(path).name if path == bound.plans[0] else None
        return CheckedRange(paths, claims, archive_name, bound=True)
    grants = [glob for policy in policies.values() for glob in policy.branch_grants.get(branch, [])]
    for path in sorted(paths):
        reservable = not _under(path, ".process-work") and not _matches(grants, path)
        owner = next((p for p in open_parts if any(_under(path, plan) or _under(plan, path) for plan in p.plans)
                      or (reservable and _matches(p.owns, path))), None)
        if owner:
            raise PolicyError(f"{path!r} is reserved for {owner.umbrella}/{owner.id}")
    if reserved := claims & {p.issue for p in open_parts}:
        raise PolicyError(f"issue claims {sorted(reserved)} are reserved for open umbrella parts")
    return CheckedRange(paths, claims)


def _check_part(root: Path, snapshot: Snapshot, part: Part, open_parts: list[Part],
                paths: set[str], claims: set[int]) -> tuple[str, str] | None:
    for path in sorted(paths):
        if (_under(path, review.PLANS_ACTIVE) and path not in part.plans
                and any(segment.endswith(".md") for segment in path.split("/"))):
            raise PolicyError(f"{path!r} is outside the part plan binding")
        if (_under(path, review.SPECS_DIR) and Path(path).name in ("plan.md", "tasks.md")):
            raise PolicyError(f"{path!r} is outside the part plan binding")
        if _under(path, ".process-work") or _matches(part.grants, path):
            continue
        if not _matches(part.owns, path) or any(
            owner is not part and _matches(owner.owns, path) for owner in open_parts
        ):
            raise PolicyError(f"{path!r} is not owned exclusively by {part.umbrella}/{part.id}")
    if foreign := claims - {part.issue}:
        raise PolicyError(f"issue claims {sorted(foreign)} do not belong to #{part.issue}")
    entries = _plan_entries(root, snapshot.tip, [part])
    found = [path for path in part.plans if path in entries]
    if len(found) > 1:
        raise PolicyError("both active and archived part plans exist")
    if found:
        (path,) = found
        return path, plan_text(root, entries[path], path, part)
    return None


class Rounds(NamedTuple):
    blocking: int  # distinct blocking code rounds (the local cap of `dispatch start`)
    plan: dict | None
    code: dict | None
    plan_blocking: int = 0  # distinct blocking plan rounds (`<work>-plan`; the cap roll reads both)


def round_state(root: Path, tip: str, part: Part) -> Rounds:
    _directories(root, tip, ".process-work", review.JOURNAL_DIR)
    shards = review._journal_blobs(root, tip, strict=True)
    texts = review._blob_texts(root, [oid for _, oid in shards], strict=True)
    phases: dict[str, list[dict]] = {"plan": [], "code": []}
    work_keys = part.work_keys
    for path, oid in shards:
        text = texts[oid]
        if problem := _fence_problem(text):
            raise review.GitReadError(f"{path}: {problem}")
        try:
            records, errors = review.parse_review_lines(text)
        except ValueError as exc:
            raise review.GitReadError(f"{path}: invalid review fields") from exc
        if errors:
            line, reason = errors[0]
            raise review.GitReadError(f"{path}:{line}: {reason}")
        for _, record in records:
            work = record["work"]
            phase = "plan" if work.endswith("-plan") else "code"
            try:
                key = review.work_key(work.removesuffix("-plan"))
                int(record["round"])
            except ValueError as exc:
                raise review.GitReadError(f"{path}: invalid review work or round") from exc
            if key in work_keys:
                phases[phase].append({**record, "work": phase})
    latest = review.latest_verdicts(phases["plan"] + phases["code"])

    def observation(phase: str) -> dict | None:
        row = latest.get(phase)
        return {"round": int(row["round"]), "verdict": row["verdict"]} if row else None

    def blocks(phase: str) -> int:
        return len({int(row["round"]) for row in phases[phase] if row["verdict"] == "block"})

    return Rounds(blocks("code"), observation("plan"), observation("code"), blocks("plan"))


# --- U3.6: a part at its `rounds=` cap rolls to the next release (flag `umbrella.cap_roll`) ---

ROLL_REASON = "round cap, rolls to next release"


def roll_line(part: Part) -> str:
    return f"umbrella-drop: {part.id} — {ROLL_REASON}"


# --- U3.7: authoritative integration (flag `umbrella.authoritative_integration`) ---

INTEGRATE = "uv run scripts/process/finish.py --apply --tests"
INTEGRATION_FLAG = "authoritative_integration"


def policy_root(root: Path) -> Path | None:
    """The checkout whose model policy (with its local overlay) decides the U3.7 flag for every
    worktree of the repository: the main worktree, which owns the common git dir. None when it
    cannot be established — git cannot list the worktrees, or the common repository is bare
    (no checkout owns it) — and the flag is then unreadable (review r2 #3)."""
    try:
        out = _read(root, "worktree", "list", "--porcelain", "-z")
    except review.GitReadError:
        return None
    fields = out.decode("utf-8", errors="surrogateescape").split("\0")
    first = next((f for f in fields if f.startswith("worktree ")), None)
    if first is None or "bare" in fields[fields.index(first) + 1:fields.index(first) + 3]:
        return None
    return Path(first.removeprefix("worktree "))


def guard_installed(root: Path) -> bool:
    """The standalone process pre-push guard is the effective, executable `pre-push` hook,
    byte for byte as `install_hooks.py` writes it — the one direct-push enforcement point of
    U3.7, so arming the flag needs it (review r2 #4). The pre-commit chain (`pre-push.legacy`
    behind pre-commit's hook) counts as no guard while armed (B5 code cap decision)."""
    import test_select  # noqa: PLC0415

    return test_select.standalone_guard(root) is not None


POLICY_FILES = ("docs/process/model-policy.json", "docs/process/model-policy.local.json")
_UNREAD = object()


def _raw_flag(source: Path) -> tuple[object, str]:
    """The flag as the two policy files say it, the local file laid over the base one —
    read from the raw JSON, independent of the dispatch validation (review r3 #6): an
    invalid dispatch-only setting does not hide an explicit `false`. (value, why unread);
    the value is `_UNREAD` when the flag cannot be established."""
    import json  # noqa: PLC0415

    block: object = None
    for name in POLICY_FILES:
        path = source / name
        try:
            if not path.is_file():  # as `dispatch.load_policy`: the base must be a file, the overlay is optional
                if name == POLICY_FILES[0]:
                    return _UNREAD, f"the model policy of {source} is missing ({name})"
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return _UNREAD, f"the model policy of {source} cannot be read ({name})"
        if not isinstance(data, dict):
            return _UNREAD, f"the model policy of {source} cannot be read ({name} is no object)"
        if "umbrella" in data:
            over = data["umbrella"]
            # mappings merge key by key (`dispatch._merged`), anything else replaces whole
            block = {**block, **over} if isinstance(over, dict) and isinstance(block, dict) else over
    if not isinstance(block, dict):
        return False, ""  # `_check_umbrella_flags` judges only a mapping: anything else carries no flag
    return block.get(INTEGRATION_FLAG, False), ""



def integration_state(root: Path) -> tuple[bool | None, str]:
    """`umbrella.authoritative_integration` of the model policy of `policy_root` — the same
    source for every worktree — with why it is unreadable: True, False (absent, or an
    `umbrella` value that is no mapping, as the validator reads it: the base), or None when
    the source cannot be established, a policy file cannot be read, the flag is no boolean,
    or it is armed without the standalone pre-push guard. Only this flag is judged; unlike
    `dispatch.umbrella_flag` the read fails closed: a caller treats None as armed and
    refuses the closing landing."""
    source = policy_root(root)
    if source is None:
        return None, ("the policy source cannot be established (git cannot list the worktrees, or the "
                      "repository is bare)")
    value, why = _raw_flag(source)
    if value is _UNREAD:
        return None, why
    if not isinstance(value, bool):
        return None, f"`umbrella.{INTEGRATION_FLAG}` must be true or false"
    if value and not guard_installed(root):
        return None, (f"`umbrella.{INTEGRATION_FLAG}` is armed, but the standalone process pre-push guard is "
                      f"not the effective hook (python3 scripts/process/install_hooks.py; the pre-commit "
                      f"chain is not supported while armed)")
    return value, ""


def integration_flag(root: Path) -> bool | None:
    return integration_state(root)[0]


def close_check(root: Path, target: str | None, tip: str | None, *, direct: bool = False) -> list[str]:
    """`closing`, failing closed (U3.7 review r1 #4): when the closing status cannot be read,
    the range may continue only if it provably touches no umbrella policy file; otherwise
    `PolicyError` (the caller refuses or holds). `direct` (a publication) compares the
    advertised old tree with the pushed tree, the fallback's diff too (review r3 #4)."""
    try:
        return closing(root, target, tip, direct=direct)
    except (review.GitReadError, PolicyError) as exc:
        span = (target or "", tip or "") if direct else (f"{target}...{tip}",)
        try:
            touched = _read(root, "diff", "--name-only", "-z", "--no-renames", *span, "--", DIRECTORY)
        except review.GitReadError:
            touched = b"?"
        if touched.strip(b"\0"):
            raise PolicyError(f"cannot tell whether this range closes an umbrella ({exc})") from exc
        return []


def _open(policy: Policy) -> bool:
    return any(part.state != "landed" and part.state != "dropped" for part in policy.parts.values())


def closing(root: Path, target: str | None, tip: str | None, *, direct: bool = False) -> list[str]:
    """U3.7: the umbrellas the range from `target` to `tip` closes — an active policy on
    `target` the range removes from the active directory (its archive move), or edits so that
    no part is open at `tip` while one was open on `target` (the drop of its last open part).
    A part's own landing edits no policy and closes nothing here. A passenger preview judges
    from the fork (a policy the target registered after it is no removal of the range's);
    `direct`, for a publication that replaces `target` by `tip` (the hook, a non-fast-forward
    included), compares the two trees themselves (review r3 #4). Raises
    `review.GitReadError` / `PolicyError` when the policies cannot be read: callers refuse."""
    before = _direct_markdown(root, target)
    if not before or not tip or tip == target:
        return []
    try:
        fork = target if direct else fork_point(root, target, tip)
    except (GitUnavailable, ValueError) as exc:
        raise review.GitReadError(str(exc)) from exc
    base = before if fork == target else _direct_markdown(root, fork)
    after = _direct_markdown(root, tip)
    out, edited = [], []
    for path, entry in before.items():
        if path not in after:
            if path in base:
                out.append(Path(path).stem)
        elif after[path].oid not in (entry.oid, base.get(path, entry).oid):
            edited.append(path)
    if edited:
        for path, entry in after.items():
            _regular(entry, path)
        old = authority(root, Snapshot("", "", target, None, before, {}))
        new = authority(root, Snapshot("", "", tip, None, after, {}))
        out += [Path(p).stem for p in edited if _open(old[Path(p).stem]) and not _open(new[Path(p).stem])]
    return sorted(out)


def closed_on_target(root: Path, snapshot: Snapshot, stem: str) -> bool:
    """U3.7: a recorded green closing run (`certificate.closes`) of a commit that is on the
    target and carries the target's exact policy for `stem` — a closing landing with a green
    run reached the target. Any doubt is False (the tower then reports the run due)."""
    import certificate  # noqa: PLC0415

    entry = snapshot.target_entries.get(f"{DIRECTORY}/{stem}.md")
    if entry is None or not snapshot.target:
        return False
    for record in certificate.closes(root):
        commit = record.get("commit")
        if stem not in (record.get("stems") or ()) or not isinstance(commit, str):
            continue
        path = f"{DIRECTORY}/{stem}.md"
        try:
            if (_entries(root, commit, path).get(path) == entry and
                    _git(root, "merge-base", "--is-ancestor", commit, snapshot.target).returncode == 0):
                return True
        except review.GitReadError:
            continue
    return False
