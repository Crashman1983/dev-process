#!/usr/bin/env python3
"""receipts — the one "reusable green" predicate (v2.135 U6.1/U7.2, invariant I4).

I4: no reusable green (stamp, memo, certificate, publish proof) unless every failure of
that run is positively attributed, no touched-file failure healed, and reuse sees the
same attribution inputs, including the comparison range.

Writer side, one constructor each:
- `touched(root, base, tip)` — the comparison range's touched set (`base...tip`, both
  sides of a rename; None: git cannot tell);
- `classify(ids, paths, root, rootkeys)` — failed ids as (touched, unknown): an id whose
  file, resolved from its session rootdir, is in the range is touched; an id that cannot
  be named, or any id under an unreadable range, is unknown;
- `attribution(paths, retried, …)` — what a reusable receipt carries in the same atomic
  write as its green (`heal_policy`, the range's touched-set digest, the healed ids), or
  None when the run healed an id that is touched or unknown: no reusable receipt then.

Reader side: `bound(root, reader)` says whether binding applies (the reader reads the
flag itself — a caller that supplies no range is bound, never fail-open), and
`reusable(record, reader)` is the predicate: no or an old `heal_policy` is a miss; a
receipt whose run healed hits only a reader whose touched-set digest is equal; a
first-run-clean receipt had nothing to attribute, so its range is not compared.
The test environment (`env`) is not bound in this release (B4 code cap, 2026-12-18:
rolled to the next release); neither did the base bind it.

Flags (`docs/process/testing.local.json`, all off by default; off = the base's decisions):
`checks.receipt_binding`, `checks.reuse_gates`, `train.touched_never_heal`.
"""
from __future__ import annotations

import hashlib
import os
import posixpath
from pathlib import Path

HEAL_POLICY = 1  # the version of the binding; a receipt of another version is a miss
HP_SUFFIX = f" hp={HEAL_POLICY}"  # line-keyed receipts (train memo, push stamps) when armed
GATE_TAINT_ENV = "PROCESS_GATE_TAINT"  # heads whose gates went red in the pushing train (r2 #5)
STATION_ENV = "PROCESS_GATE_STATION"  # who ran the gates (push, review, finish): provenance only
GATE_STAMP_VERSION = 3  # the affirmative gate stamp (`checks.reuse_gates`, U6.2)


def flags(cfg: dict | None) -> dict[str, bool]:
    """The receipt flags of a parsed testing config (None: none set), and the quarantine's
    uv form (v2.139 E), so `mechanisms` shows its effective value."""
    cfg = cfg or {}
    checks, train = cfg.get("checks") or {}, cfg.get("train") or {}
    return {"receipt_binding": checks.get("receipt_binding") is True,
            "reuse_gates": checks.get("reuse_gates") is True,
            "touched_never_heal": train.get("touched_never_heal") is True,
            "quarantine_uv": checks.get("quarantine_uv") is True}


def binding_at(root: Path) -> bool:
    """`checks.receipt_binding` as the configuration at `root` stands. A file that exists
    but cannot be read binds (fail closed): it might arm it."""
    import testing_config  # noqa: PLC0415
    try:
        cfg = testing_config.load(Path(root))
    except testing_config.ConfigError:
        return True
    return flags(cfg)["receipt_binding"]


def bound(root: Path, reader: dict | None) -> bool:
    """Whether a reader at `root` is bound: the root's own flag, or a caller that supplies
    a range (it read its flag — an injected configuration, the train's). A caller can add
    binding, never remove it."""
    return reader is not None or binding_at(root)


def digest(paths) -> str | None:
    """The touched set of a comparison range, named; None when the range cannot be read."""
    if paths is None:
        return None
    return hashlib.sha256("\0".join(sorted(paths)).encode("utf-8", "surrogateescape")).hexdigest()[:16]


def touched(root, base: str | None, tip: str = "HEAD") -> frozenset[str] | None:
    """The one range constructor: paths of `base...tip` (both sides of a rename; no
    base: the fork from the integration branch). None = cannot tell."""
    from check_review import paths_in_flight  # noqa: PLC0415
    try:
        paths = paths_in_flight(Path(root), tip, base=base, no_renames=True)
    except Exception:  # noqa: BLE001 — unreadable is unknown, never empty
        return None
    return None if paths is None else frozenset(paths)


def id_path(test_id: str, root=None, rootkey=None) -> str | None:
    """The repository path of a pytest-style id (`path::name`) from its session's rootdir
    (the sidecar's `key[0]`: an absolute path, or a remote lane's `["clone", "", rel]`);
    None when it cannot be named. Without a root and a rootkey the id is read as
    repository-relative. A file-only id (a collection error: `path`, no `::`) is that file,
    resolved the same way (review B4-r3 #5); a bare word with no file name is unknown."""
    part, sep, _name = str(test_id).partition("::")
    if not part or (not sep and "." not in posixpath.basename(part)):
        return None
    prefix = ""
    if isinstance(rootkey, list) and len(rootkey) == 3 and rootkey[:2] == ["clone", ""] \
            and isinstance(rootkey[2], str):
        prefix = rootkey[2]
    elif isinstance(rootkey, str) and os.path.isabs(rootkey) and root is not None:
        prefix = os.path.relpath(os.path.realpath(rootkey), os.path.realpath(root)).replace(os.sep, "/")
    elif rootkey is not None or root is not None:
        return None
    rel = posixpath.normpath(posixpath.join(prefix, part))
    return None if rel.startswith(("/", "../")) or rel in (".", "..") else rel


def classify(ids, paths, root=None, rootkeys: dict | None = None) -> tuple[list[str], list[str]]:
    """`(touched, unknown)` of the failed ids: touched — its file is in `paths`; unknown —
    it cannot be named, or the range itself is unreadable (`paths` None)."""
    hit: list[str] = []
    unknown: list[str] = []
    for i in ids:
        # an id may have failed in several sessions (a tuple of rootkeys): each is resolved,
        # and the id is touched if any resolves into the range, unknown if any cannot be named
        keys = (rootkeys or {}).get(i)
        files = [id_path(i, root, k) for k in (keys if isinstance(keys, tuple) and keys else (keys,))]
        if any(f is not None and paths is not None and f in paths for f in files):
            hit.append(str(i))
        elif paths is None or any(f is None for f in files):
            unknown.append(str(i))
    return hit, unknown


def attribution(paths, retried=(), *, base: str | None = None, root=None,
                rootkeys: dict | None = None) -> dict | None:
    """What a reusable receipt records about its run, written in the same atomic write as
    its green. None: the run healed an id that is touched or unknown (or under an
    unreadable range) — no reusable receipt."""
    retried = [str(i) for i in retried or ()]
    if retried:
        hit, unknown = classify(retried, paths, root, rootkeys)
        if hit or unknown:
            return None
    return {"heal_policy": HEAL_POLICY, "touched": digest(paths), "base": base, "healed": sorted(retried)}


def line_suffix(binding: bool) -> str:
    """What a line-keyed receipt (train memo, push stamps) appends: "" unbound (the base);
    bound, `hp=…`."""
    return HP_SUFFIX if binding else ""


def reader_of(paths) -> dict:
    """A reader's attribution inputs: the touched set of its comparison range (None: unknown)."""
    return {"touched": digest(paths)}


def healed(record: dict) -> bool:
    att = record.get("attribution") if isinstance(record.get("attribution"), dict) else {}
    return bool(record.get("retried")) or bool(att.get("healed"))


def reusable(record: dict, reader: dict | None) -> tuple[bool, str]:
    """The predicate, for a bound reader (`bound`). `reader` supplies the reader's range
    (`touched`). No range: still bound, so a healed receipt misses."""
    att = record.get("attribution") if isinstance(record, dict) else None
    if not isinstance(att, dict) or att.get("heal_policy") != HEAL_POLICY:
        return False, "written without the current receipt binding (heal_policy) — not reused"
    if healed(record):
        mine = (reader or {}).get("touched")
        if not att.get("touched") or not mine or mine != att.get("touched"):
            return False, "a healed run under another comparison range — not reused"
    return True, ""
