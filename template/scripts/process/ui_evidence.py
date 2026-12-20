#!/usr/bin/env python3
"""ui_evidence — the one owner of UI evidence (DoD D8, #495).

A UI story carries before/after screenshots under `.process-work/reviews/<dir>/`,
named `before-<rest>` and `after-<rest>`. This module owns:

  - the names: `IMAGE_RE`, `EVIDENCE_DIR`, `VOID_DIR`, the pair rule;
  - where a plan keeps its pair (`evidence_dirs`) and what proves nothing (`void_findings`);
  - whether a pair shows a visible change (`verdict`: PNG pixels, an absolute threshold,
    anything unmeasurable counts as visible) and its thumbnail;
  - the owner's list (`changes`: merged on the integration ref; `in_progress`: open
    branches), dated by the day a blob was first seen there;
  - the D8 gate arm (`d8_findings`, called by check_review on the pushed range) and the
    CLI (`check`, `today`).

The gate never decodes pixels: it checks presence, freshness and structure from the git
trees, never the work tree. Only what counts as UI also reads this checkout's work tree:
`areas.ui` is the union of the base and tip trees and this checkout's `testing.local.json`
(`ui_globs_at`); the main checkout is never read. Decoding runs in the digest, the bundle
and tower_ui's background job, and its verdicts are cached in the git directory. Python stdlib only.

    ui_evidence.py check [--base REF]       D8 for this branch (exit 1 on a finding)
    ui_evidence.py today [--mark] [--url U] one line for the owner, at most once a day
    ui_evidence.py fixture --dir D          run the stress-data generator, write D/ui-fixture.json
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import zlib
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import NamedTuple

try:  # POSIX; elsewhere the cache is written without a lock
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

IMAGE_RE = re.compile(r"\.(png|jpe?g|webp|gif)$", re.IGNORECASE)
EVIDENCE_DIR = ".process-work/reviews"
# screenshots of states that are no evidence (a loading placeholder, an empty shell): an
# evidence image byte-identical to one of them is void
VOID_DIR = "docs/process/void-evidence"
PAIR_SIDE = re.compile(r"^(before|after)-(.+)$")
CONFIG = "docs/process/testing.local.json"
REGISTRY_DIR = "docs/process/design-contracts"

# visible: at least this many pixels differ by more than the tolerance in any channel.
# Absolute, not a page fraction: a real label change was 0.33 % of a 1440x900 page
MIN_CHANGED_PIXELS = 16
SAVE_EVERY = 8  # decoded pairs between cache saves: a run cut short keeps its work
CHANNEL_TOLERANCE = 24
MAX_PIXELS = 12_000_000
THUMB_WIDTH = 360
VERDICT_VERSION = 1
CACHE_FILE = "process-ui-evidence.json"
TOLD_FILE = "process-ui-told"
REGULAR_MODES = ("100644", "100755")
_NA_LINE = re.compile(r"^[ \t]*[*_]*ui-check[*_]*[ \t]*:[ \t]*n/?a\b[\s—–:-]*(?P<reason>.*)$",
                      re.IGNORECASE | re.MULTILINE)
_TRAIN_MERGE = re.compile(r"^train: merge (\S+)\s*$")


class Unmeasured(ValueError):
    """The image cannot be measured here (format, size, depth, corrupt data)."""


# --- names --------------------------------------------------------------------------

def pair_key(name: str) -> tuple[str, str] | None:
    """(side, rest) of an evidence image name, None for any other file."""
    if not IMAGE_RE.search(name):
        return None
    stem = name.rsplit(".", 1)[0]
    m = PAIR_SIDE.match(stem)
    return (m.group(1), m.group(2)) if m else None


def plan_slugs(plan: Path | str) -> list[str]:
    """The directory names a plan's evidence may live under: its de-dated slug, then its stem."""
    p = Path(plan)
    stem = p.parent.name if p.name == "plan.md" else p.stem
    slug = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", stem)
    return list(dict.fromkeys([slug, stem]))


def evidence_dirs(root: Path, plan: Path | str) -> list[Path]:
    """Every existing evidence directory of a plan (`reviews/<slug>`, `reviews/<stem>`)."""
    return [root / EVIDENCE_DIR / s for s in plan_slugs(plan) if (root / EVIDENCE_DIR / s).is_dir()]


# --- structure: is it an image at all (no inflate) -----------------------------------

def image_kind(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8"):
        return "jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


CONTENT_TYPES = {"png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}


def _png_chunks(data: bytes):
    pos = 8
    while pos + 12 <= len(data):
        n, typ = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if len(body) != n or pos + 12 + n > len(data):
            raise Unmeasured("truncated chunk")
        crc = struct.unpack(">I", data[pos + 8 + n:pos + 12 + n])[0]
        yield typ, body, crc
        pos += 12 + n
    if pos != len(data):
        raise Unmeasured("bytes after the last chunk")


def structure_problem(data: bytes) -> str | None:
    """None when the bytes are a well-formed image frame; else why not. No pixel is
    decoded: a gate may call this."""
    kind = image_kind(data)
    if kind is None:
        return "not an image (no PNG, JPEG, GIF or WebP signature)"
    try:
        if kind == "png":
            seen: list[bytes] = []
            for typ, body, crc in _png_chunks(data):
                if zlib.crc32(typ + body) & 0xFFFFFFFF != crc:
                    return f"PNG chunk {typ!r} has a bad CRC"
                if not seen and (typ != b"IHDR" or len(body) != 13):
                    return "PNG does not start with IHDR"
                if typ == b"IHDR":
                    w, h = struct.unpack(">II", body[:8])
                    if not (w and h):
                        return "PNG with zero width or height"
                seen.append(typ)
            if b"IDAT" not in seen or not seen or seen[-1] != b"IEND":
                return "PNG without IDAT or IEND"
            return None
        if kind == "jpeg":
            if not data.endswith(b"\xff\xd9"):
                return "JPEG without EOI"
            pos = 2
            while pos + 4 <= len(data):
                if data[pos] != 0xFF:
                    return "JPEG segment structure broken"
                marker = data[pos + 1]
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    pos += 2
                    continue
                seg = struct.unpack(">H", data[pos + 2:pos + 4])[0]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", data[pos + 5:pos + 9])
                    return None if (w and h) else "JPEG with zero width or height"
                if marker == 0xDA:
                    break
                pos += 2 + seg
            return "JPEG without a frame header (SOFn)"
        if kind == "gif":
            w, h = struct.unpack("<HH", data[6:10])
            if not (w and h):
                return "GIF with zero width or height"
            return None if data.endswith(b"\x3b") else "GIF without its trailer"
        size = struct.unpack("<I", data[4:8])[0]
        if size + 8 != len(data):
            return "WebP RIFF size does not match"
        return None if data[12:16] in (b"VP8 ", b"VP8L", b"VP8X") else "WebP without a VP8 chunk"
    except (Unmeasured, struct.error, IndexError) as exc:
        return f"{kind} structure broken ({exc})"


# --- pixels ---------------------------------------------------------------------------

def decode_png(data: bytes) -> tuple[int, int, list[bytes]]:
    """(width, height, RGBA rows) of a non-interlaced 8-bit PNG; Unmeasured otherwise."""
    if image_kind(data) != "png":
        raise Unmeasured("not a PNG")
    ihdr = None
    plte = trns = b""
    idat: list[bytes] = []
    for typ, body, _crc in _png_chunks(data):
        if typ == b"IHDR":
            if len(body) != 13:
                raise Unmeasured("IHDR of the wrong length")
            ihdr = struct.unpack(">IIBBBBB", body)
        elif typ == b"PLTE":
            plte = body
        elif typ == b"tRNS":
            trns = body
        elif typ == b"IDAT":
            idat.append(body)
        elif typ == b"IEND":
            break
    if ihdr is None:
        raise Unmeasured("no IHDR")
    w, h, depth, ctype, _comp, _filt, interlace = ihdr
    if not (w and h):
        raise Unmeasured(f"{w}x{h}: no pixels")
    if depth != 8:
        raise Unmeasured(f"bit depth {depth}")
    if interlace:
        raise Unmeasured("interlaced")
    if w * h > MAX_PIXELS:
        raise Unmeasured(f"{w}x{h} is above {MAX_PIXELS} pixels")
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
    if bpp is None or (ctype == 3 and not plte):
        raise Unmeasured(f"colour type {ctype}")
    stride = w * bpp
    expected = h * (1 + stride)
    try:
        d = zlib.decompressobj()
        raw = d.decompress(b"".join(idat), expected + 1)
    except zlib.error as exc:
        raise Unmeasured(f"zlib: {exc}") from None
    if len(raw) != expected:
        raise Unmeasured("pixel data of the wrong length")  # short, or a decompression bomb
    if ctype == 3:
        n = len(plte) // 3
        pr = bytes(plte[3 * i] if i < n else 0 for i in range(256))
        pg = bytes(plte[3 * i + 1] if i < n else 0 for i in range(256))
        pb = bytes(plte[3 * i + 2] if i < n else 0 for i in range(256))
        pa = bytes(trns[i] if i < len(trns) else 255 for i in range(256))
    rows: list[bytes] = []
    prev = bytearray(stride)
    pos = 0
    for _y in range(h):
        f = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if f == 1:
            for x in range(bpp, stride):
                line[x] = (line[x] + line[x - bpp]) & 255
        elif f == 2:
            line = bytearray((a + b) & 255 for a, b in zip(line, prev))
        elif f == 3:
            for x in range(stride):
                left = line[x - bpp] if x >= bpp else 0
                line[x] = (line[x] + ((left + prev[x]) >> 1)) & 255
        elif f == 4:
            for x in range(stride):
                a = line[x - bpp] if x >= bpp else 0
                c = prev[x - bpp] if x >= bpp else 0
                b = prev[x]
                p = a + b - c
                pa_, pb_, pc_ = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa_ <= pb_ and pa_ <= pc_ else b if pb_ <= pc_ else c)) & 255
        elif f != 0:
            raise Unmeasured(f"filter type {f}")
        prev = line
        rgba = bytearray(w * 4)
        if ctype == 6:
            rgba[:] = line
        elif ctype == 2:
            rgba[0::4], rgba[1::4], rgba[2::4] = line[0::3], line[1::3], line[2::3]
            rgba[3::4] = b"\xff" * w
        elif ctype == 0:
            rgba[0::4] = rgba[1::4] = rgba[2::4] = line
            rgba[3::4] = b"\xff" * w
        elif ctype == 4:
            rgba[0::4] = rgba[1::4] = rgba[2::4] = line[0::2]
            rgba[3::4] = line[1::2]
        else:
            idx = bytes(line)
            rgba[0::4], rgba[1::4] = idx.translate(pr), idx.translate(pg)
            rgba[2::4], rgba[3::4] = idx.translate(pb), idx.translate(pa)
        rows.append(bytes(rgba))
    return w, h, rows


def encode_png(w: int, h: int, rows: list[bytes], *, alpha: bool = True) -> bytes:
    """A PNG from RGBA (or RGB) rows, filter 0 — thumbnails and test fixtures."""
    def chunk(typ: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + typ + body + struct.pack(">I", zlib.crc32(typ + body) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6 if alpha else 2, 0, 0, 0)
    raw = b"".join(b"\x00" + r for r in rows)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def verdict(before: bytes | None, after: bytes | None) -> dict:
    """Is the change between the two images visible? Fail-visible: anything that cannot
    be measured counts as visible, with `measured: False` and the reason."""
    out = {"visible": True, "measured": False, "changed_px": None, "w": None, "h": None,
           "bbox": None, "reason": ""}
    if before is None or after is None:
        out["reason"] = "new screen" if before is None else "removed screen"
        return out
    if before == after:
        return {**out, "visible": False, "measured": True, "changed_px": 0, "reason": "identical bytes"}
    try:
        bw, bh, brows = decode_png(before)
        aw, ah, arows = decode_png(after)
    except Unmeasured as exc:
        out["reason"] = str(exc)
        return out
    out.update(w=aw, h=ah)
    if (bw, bh) != (aw, ah):
        out["reason"] = f"size {bw}x{bh} → {aw}x{ah}"
        return out
    n = 0
    x0 = y0 = 1 << 30
    x1 = y1 = -1
    tol = CHANNEL_TOLERANCE
    for y, (rb, ra) in enumerate(zip(brows, arows)):
        if rb == ra:
            continue
        for x in range(aw):
            o = 4 * x
            if rb[o:o + 4] == ra[o:o + 4]:
                continue
            if (abs(rb[o] - ra[o]) > tol or abs(rb[o + 1] - ra[o + 1]) > tol
                    or abs(rb[o + 2] - ra[o + 2]) > tol or abs(rb[o + 3] - ra[o + 3]) > tol):
                n += 1
                x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
    out.update(measured=True, changed_px=n, visible=n >= MIN_CHANGED_PIXELS,
               bbox=[x0, y0, x1, y1] if n else None, reason="")
    return out


def thumbnail(data: bytes, max_w: int = THUMB_WIDTH) -> bytes | None:
    """A small RGB PNG of a decodable PNG (nearest neighbour), None when unmeasurable."""
    try:
        w, h, rows = decode_png(data)
    except Unmeasured:
        return None
    k = max(1, -(-w // max_w))
    tw = len(range(0, w, k))
    out: list[bytes] = []
    for y in range(0, h, k):
        r = rows[y]
        rgb = bytearray(tw * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = r[0::4 * k][:tw], r[1::4 * k][:tw], r[2::4 * k][:tw]
        out.append(bytes(rgb))
    return encode_png(tw, len(out), out, alpha=False)


# --- void evidence (files on disk: the review bundle) --------------------------------

def void_findings(root: Path, imgs: list[Path]) -> list[str]:
    """Evidence that proves nothing, named. A byte-identical pair is INVISIBLE (no pixel
    changed — right only if the plan says the change is not visible). VOID: one image
    under several pair names (the harness rendered the wrong thing), other images
    identical under different names, and an image equal to a known void state."""
    def digest(f: Path) -> str:
        return hashlib.sha256(f.read_bytes()).hexdigest()
    void_dir = root / VOID_DIR
    known = {digest(f): f.name for f in sorted(void_dir.glob("*")) if f.is_file() and IMAGE_RE.search(f.name)} \
        if void_dir.is_dir() else {}
    by_hash: dict[str, list[Path]] = {}
    out: list[str] = []
    for f in imgs:
        h = digest(f)
        by_hash.setdefault(h, []).append(f)
        if h in known:
            out.append(f"- VOID: `{f.relative_to(root)}` is the known void state `{known[h]}` ({VOID_DIR}/)")
    for same in by_hash.values():
        if len(same) < 2:
            continue
        sides: dict[str, dict[str, Path]] = {}
        for f in same:
            m = PAIR_SIDE.match(f.stem)
            if m:
                sides.setdefault(m.group(2), {})[m.group(1)] = f
        pairs = {rest: pair for rest, pair in sides.items() if len(pair) == 2}
        if len(pairs) == 1 and len(same) == 2:
            rest, pair = next(iter(pairs.items()))
            out.append(f"- INVISIBLE: pair `{rest}` — `{pair['before'].relative_to(root)}` and "
                       f"`{pair['after'].relative_to(root)}` are byte-identical: no pixel changed, "
                       f"right only if the plan says this change is not visible")
            continue
        out.append("- VOID: byte-identical under different names: "
                   + ", ".join(f"`{f.relative_to(root)}`" for f in same))
    return out


# --- git ------------------------------------------------------------------------------

def _git(root: Path, *args: str, input: bytes | None = None) -> bytes | None:
    try:
        r = subprocess.run(["git", "-C", str(root), "--no-optional-locks", *args], input=input,
                           capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


class GitFailed(RuntimeError):
    pass


def _must(out: bytes | None, what: str) -> bytes:
    if out is None:
        raise GitFailed(what)
    return out


def _commit_id(root: Path, ref: str, what: str) -> str:
    return _must(_git(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"),
                 what).decode().strip()


def tree_entries(root: Path, tree: str, prefix: str | None = EVIDENCE_DIR, *,
                 recursive: bool = True) -> list[tuple[str, str, str]]:
    """[(mode, sha, path)] under `prefix` at `tree`. A nonrecursive read can return tree entries."""
    args = ["ls-tree", *(["-r"] if recursive else []), "-z", "--full-tree", tree]
    if prefix:
        args += ["--", prefix]
    out = _must(_git(root, *args), f"git ls-tree {tree}")
    rows = []
    for rec in out.decode("utf-8", "surrogateescape").split("\0"):
        if not rec:
            continue
        meta, path = rec.split("\t", 1)
        mode, typ, sha = meta.split()
        rows.append((mode, sha, path))
    return rows


def blobs(root: Path, shas: list[str], *, limit: int = 32 * 1024 * 1024,
          strict: bool = False) -> dict[str, bytes]:
    """Blob bytes by SHA through one `git cat-file --batch` (a blob over `limit` is left out).
    A failed batch read gives {} or, with `strict`, raises GitFailed."""
    want = list(dict.fromkeys(shas))
    if not want:
        return {}
    out = _git(root, "cat-file", "--batch", input="".join(f"{s}\n" for s in want).encode())
    got: dict[str, bytes] = {}
    if out is None:
        if strict:
            raise GitFailed("git cat-file --batch")
        return got
    pos = 0
    for sha in want:
        nl = out.find(b"\n", pos)
        if nl < 0:
            break
        header = out[pos:nl].split()
        pos = nl + 1
        if len(header) < 3:  # "<sha> missing": no content follows
            continue
        size = int(header[2])
        if header[1] == b"blob" and size <= limit:
            got[sha] = out[pos:pos + size]
        pos += size + 1  # every existing object carries its content, blob or not
    return got


def pairs_at(entries: list[tuple[str, str, str]]) -> dict[tuple[str, str], dict]:
    """{(dir, rest): {"before": (mode, sha, path) | None, "after": …}} of tree entries."""
    out: dict[tuple[str, str], dict] = {}
    for mode, sha, path in entries:
        d, _, name = path.rpartition("/")
        key = pair_key(name)
        if key is None:
            continue
        out.setdefault((d, key[1]), {"before": None, "after": None})[key[0]] = (mode, sha, path)
    return out


def git_common_dir(root: Path) -> Path | None:
    out = _git(root, "rev-parse", "--git-common-dir")
    if out is None:
        return None
    p = Path(out.decode().strip())
    return p if p.is_absolute() else (root / p).resolve()


# --- the cache (git directory; a reader that cannot write keeps it in memory) ---------

def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


_NEVER = _dt.datetime.min.replace(tzinfo=_dt.timezone.utc)


def _instant(stamp: str | None) -> _dt.datetime:
    if not stamp:
        return _NEVER
    try:
        when = _dt.datetime.fromisoformat(stamp)
        if when.tzinfo is None:
            when = when.replace(tzinfo=_dt.timezone.utc)
        return when.astimezone(_dt.timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return _NEVER


class Cache:
    """Verdicts keyed by version, thresholds and both blobs; first-seen stamps per blob
    (`ref`: on the integration ref, `branch`: on an open branch). Writes merge with what
    is on disk under a lock, so two writers lose nothing."""

    def __init__(self, root: Path):
        self.dir = git_common_dir(root)
        self.data = self._empty()
        self._read()

    @staticmethod
    def _empty() -> dict:
        return {"verdicts": {}, "seen": {}, "seeded": {}, "told_accept": {}, "today": {}}

    @property
    def path(self) -> Path | None:
        return self.dir / CACHE_FILE if self.dir else None

    def _read(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            for k in self.data:
                if isinstance(data.get(k), dict):
                    self.data[k] = data[k]

    @staticmethod
    def key(before: str | None, after: str | None) -> str:
        return f"{VERDICT_VERSION}:{MIN_CHANGED_PIXELS}:{CHANNEL_TOLERANCE}:{before}:{after}"

    def verdict(self, before: str | None, after: str | None) -> dict | None:
        return self.data["verdicts"].get(self.key(before, after))

    def put_verdict(self, before: str | None, after: str | None, v: dict) -> None:
        self.data["verdicts"][self.key(before, after)] = v

    def seen(self, blob: str, where: str) -> str | None:
        return (self.data["seen"].get(blob) or {}).get(where)

    def stamp(self, blob: str, where: str, when: str) -> None:
        rec = self.data["seen"].setdefault(blob, {})
        existing = _instant(rec.get(where))
        if existing == _NEVER or _NEVER < _instant(when) < existing:
            rec[where] = when

    def save(self, *, today: dict | None = None, told_accept: list[str] | None = None) -> bool:
        if self.path is None:
            return False
        lock = None
        try:
            if fcntl is not None:
                lock = open(self.dir / (CACHE_FILE + ".lock"), "a")
                fcntl.flock(lock, fcntl.LOCK_EX)
            disk = Cache.__new__(Cache)
            disk.dir, disk.data = self.dir, self._empty()
            disk._read()
            disk.data["verdicts"].update(self.data["verdicts"])
            disk.data["seeded"].update(self.data["seeded"])
            if today is not None:
                disk.data["today"] = today
                disk.data["told_accept"].update(dict.fromkeys(told_accept or (), True))
            for blob, rec in self.data["seen"].items():
                for where, when in rec.items():
                    disk.stamp(blob, where, when)
            fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".ui-evidence-")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(disk.data, fh)
            os.replace(tmp, self.path)
            self.data = disk.data
            return True
        except OSError:
            return False
        finally:
            if lock is not None:
                lock.close()


def _commit_dates(root: Path, ref: str) -> dict[str, str]:
    """{path: ISO date of the newest first-parent commit that added or changed it} under
    the evidence directory — the seed for blobs nobody saw arrive."""
    out = _git(root, "log", "--first-parent", "-m", "--no-renames", "--diff-filter=AM", "-z",
               "--name-only", "--format=%x00%cI", ref, "--", EVIDENCE_DIR)
    dates: dict[str, str] = {}
    if out is None:
        return dates
    when = ""
    for field in out.decode("utf-8", "surrogateescape").split("\0"):
        field = field.strip("\n")
        if not field:
            continue
        if re.match(r"^\d{4}-\d{2}-\d{2}T", field):
            when = field
            continue
        dates.setdefault(field, when)
    return dates


def _verdicts(root: Path, cache: Cache, pairs: list[dict]) -> None:
    """Fill each pair's `verdict`, decoding only what the cache does not know."""
    todo = [p for p in pairs if cache.verdict(p["before_blob"], p["after_blob"]) is None]
    try:
        data = blobs(root, [s for p in todo for s in (p["before_blob"], p["after_blob"]) if s],
                     strict=True)
    except GitFailed:
        # a failed read says nothing about the images: shown, unmeasured, and not cached
        for p in pairs:
            p["verdict"] = cache.verdict(p["before_blob"], p["after_blob"]) or {
                "visible": True, "measured": False, "changed_px": None, "w": None, "h": None,
                "bbox": None, "reason": "could not read"}
        return
    for n, p in enumerate(todo, 1):
        b = data.get(p["before_blob"]) if p["before_blob"] else None
        a = data.get(p["after_blob"]) if p["after_blob"] else None
        if (p["before_blob"] and b is None) or (p["after_blob"] and a is None):
            v = {"visible": True, "measured": False, "changed_px": None, "w": None, "h": None,
                 "bbox": None, "reason": "too large to read"}
        else:
            v = verdict(b, a)
        cache.put_verdict(p["before_blob"], p["after_blob"], v)
        if n % SAVE_EVERY == 0:
            cache.save()
    for p in pairs:
        p["verdict"] = cache.verdict(p["before_blob"], p["after_blob"])


def _void_blobs(root: Path, trees: list[str]) -> set[str]:
    out: set[str] = set()
    for t in trees:
        try:
            out |= {sha for _m, sha, path in tree_entries(root, t, VOID_DIR) if IMAGE_RE.search(path)}
        except GitFailed:
            continue
    return out


def _listing(root: Path, tree: str, cache: Cache, where: str, *, exclude: set[str] = frozenset(),
             seed_key: str | None = None) -> list[dict]:
    """Pairs at `tree` (a commit-ish) with their first-seen stamps. The first listing under
    `seed_key` stamps unknown blobs with their commit date, later ones with now."""
    entries = tree_entries(root, tree)
    void = _void_blobs(root, [tree])
    rows: list[dict] = []
    for (d, rest), pair in sorted(pairs_at(entries).items()):
        after, before = pair["after"], pair["before"]
        key = (after or before)[1]
        if key in exclude or key in void or (before and before[1] in void):
            continue
        rows.append({"story": d.rsplit("/", 1)[-1], "dir": d, "rest": rest,
                     "after": after[2] if after else None, "before": before[2] if before else None,
                     "after_blob": after[1] if after else None, "before_blob": before[1] if before else None,
                     "key_blob": key})
    seed_key = f"{where}:{seed_key or tree}"
    seeded = cache.data["seeded"].get(seed_key)
    dates = None
    for r in rows:
        now = _now()
        seen = cache.seen(r["key_blob"], where)
        if seen is None:
            if not seeded:
                if dates is None:
                    dates = _commit_dates(root, tree)
                seen = dates.get(r["after"] or r["before"]) or now
            else:
                seen = now
        if _instant(seen) > _instant(now):
            seen = now
        cache.stamp(r["key_blob"], where, seen)
        r["seen"] = seen
        r["day"] = seen[:10]
    cache.data["seeded"][seed_key] = True
    _verdicts(root, cache, rows)
    return [r for r in rows if r["verdict"]["visible"]]


def integration_ref(root: Path) -> str:
    try:
        import tower  # noqa: PLC0415 — one owner of "the integration ref"
        ref = tower.integration_ref(root)
    except Exception:  # noqa: BLE001 — tower may be absent; HEAD then
        ref = None
    return ref or "HEAD"


def changes(root: Path, ref: str | None = None, days: int = 7, cache: Cache | None = None) -> list[dict]:
    """Visible pairs on the integration ref first seen in the last `days` days, newest first."""
    cache = cache or Cache(root)
    ref = ref or integration_ref(root)
    rows = _listing(root, ref, cache, "ref", seed_key="integration")
    cutoff = (_dt.date.today() - _dt.timedelta(days=days)).isoformat()
    cache.save()
    return sorted((r for r in rows if r["day"] >= cutoff), key=lambda r: (r["seen"], r["story"]), reverse=True)


def in_progress(root: Path, ref: str | None, branches: list[str], cache: Cache | None = None) -> list[dict]:
    """Visible pairs of open branches whose blob is not on the integration ref yet."""
    cache = cache or Cache(root)
    ref = ref or integration_ref(root)
    try:
        on_ref = {sha for _m, sha, _p in tree_entries(root, ref)}
    except GitFailed:
        on_ref = set()
    out: list[dict] = []
    for br in branches:
        try:
            rows = _listing(root, br, cache, "branch", exclude=on_ref, seed_key=br)
        except GitFailed:
            continue
        for r in rows:
            r["branch"] = br
        out += rows
    cache.save()
    return sorted(out, key=lambda r: (r["branch"], r["story"], r["rest"]))


# --- the steward's line --------------------------------------------------------------

def _told_path(root: Path) -> Path | None:
    d = git_common_dir(root)
    return d / TOLD_FILE if d else None


def _last_told(root: Path) -> str:
    p = _told_path(root)
    if p is not None:
        try:
            return p.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    return ""


def _screen_line(root: Path, branches: list[str], url: str, last: str,
                 cache: Cache) -> tuple[str, _dt.datetime]:
    after = _instant(last)
    merged = [seen for r in changes(root, None, 3650, cache) if (seen := _instant(r["seen"])) > after]
    open_ = [seen for r in in_progress(root, None, branches, cache) if (seen := _instant(r["seen"])) > after]
    n = len(merged) + len(open_)
    line = f"{n} screens changed ({len(merged)} merged, {len(open_)} in progress)" if n else ""
    if line and url:
        line += f": {url}"
    return line, max((*merged, *open_), default=_NEVER)


def today_line(root: Path, branches: list[str], url: str, *, mark: bool = False) -> str:
    """The screen-only line for projects without live acceptance."""
    last = _last_told(root)
    now = _now()
    if last[:10] == now[:10]:
        return ""
    line, _ = _screen_line(root, branches, url, last, Cache(root))
    if line and mark:
        mark_told(root, now)
    return line


def mark_told(root: Path, when: str | None = None) -> None:
    """Remember that the owner was told (the CLI calls it only after the line is out)."""
    p = _told_path(root)
    if p is None:
        return
    try:
        p.write_text((when or _now()) + "\n", encoding="utf-8")
    except OSError:
        pass


def live_accepts(root: Path, refs: list[str]) -> list[dict]:
    """Read acceptance records from plan history, including transient side-branch records."""
    import check_review

    raw = _must(_git(root, "log", "-m", "--full-history", "--no-renames", "--no-show-signature",
                     "--reverse", "--topo-order",
                     "--format=%x00%H", "--name-only", "-z", "-GLIVE-ACCEPT",
                     "--branches", "--remotes", "--end-of-options", *refs,
                     "--", check_review.PLANS_ACTIVE, check_review.SPECS_DIR),
                "live acceptance history")
    rows = {}
    seen = set()
    commit = ""
    for field in raw.decode("utf-8", "surrogateescape").split("\0"):
        field = field.lstrip("\n")
        if re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", field):
            commit = field
            continue
        if (not commit or not check_review._judged_plan_path(field)
                or (commit, field) in seen):
            continue
        seen.add((commit, field))
        entry = _entry(root, commit, field)
        if entry is None or entry[0] not in REGULAR_MODES:
            continue
        work = check_review.plan_stem(field)
        text = _must(_git(root, "cat-file", "blob", entry[1]), f"{field} at {commit}")
        for line in _readable(text.decode("utf-8", "replace")).splitlines():
            if not LIVE_ACCEPT.fullmatch(line):
                continue
            try:
                date, head, _, words = _live_fields(line)
            except ValueError:
                continue
            ident = hashlib.sha1(f"{work}\0{line}".encode()).hexdigest()
            rows.setdefault(ident, dict(id=ident, date=date, work=work, head=head[:7], words=words, commit=commit))
    return list(rows.values())


def _print_today(line: str) -> None:
    if sys.stdout is None:
        raise OSError("no stdout for the daily line")
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def _live_today(root: Path, ref: str, url: str, *, mark: bool) -> int:
    directory = git_common_dir(root)
    if directory is None or fcntl is None:
        raise OSError("cannot lock the live acceptance digest")
    with (directory / "today.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cache = Cache(root)
        state = cache.data["today"]
        pending = state.get("pending")
        if pending:
            if mark:
                if not cache.save(today={"last": pending["when"],
                                         "day": pending.get("day", pending["when"][:10])},
                                  told_accept=pending["ids"]):
                    raise OSError("cannot acknowledge the live acceptance digest")
            else:
                _print_today(pending["line"])
            return 0
        if mark and state.get("last"):
            return 0
        if not mark and state.get("day") == _now()[:10]:
            return 0
        rows = [r for r in live_accepts(root, [ref]) if r["id"] not in cache.data["told_accept"]]
        screen, newest = _screen_line(root, _worktree_branches(root), url,
                                      state.get("last") or _last_told(root), cache)
        if not rows and not screen:
            return 0
        if mark:
            raise OSError("no pending live acceptance digest to acknowledge; run today and send its output first")
        lines = [screen or "0 screens changed"]
        lines += [f'live acceptance: {r["date"]} {r["work"]} {r["head"]} "{r["words"]}"' for r in rows]
        line = "\n".join(lines)
        now = _now()
        batch = {"line": line, "when": max(_instant(now), newest).isoformat(),
                 "day": now[:10], "ids": [r["id"] for r in rows]}
        if not cache.save(today={**state, "pending": batch}):
            raise OSError("cannot save the pending live acceptance digest")
        _print_today(line)
    return 0


# --- the D8 gate ---------------------------------------------------------------------

def _strict_config(root: Path, tree: str | None) -> dict | None:
    """The config at `tree` (None: the work tree at `root`), read strictly: malformed
    raises ValueError with a message that does not repeat the file's path."""
    import testing_config  # noqa: PLC0415

    if tree is None:
        try:
            return testing_config.load(root)
        except testing_config.ConfigError as exc:
            raise ValueError(str(exc).removeprefix(f"{CONFIG}: ")) from None
    raw = _git(root, "show", f"{tree}:{CONFIG}")
    if raw is None:
        return None
    return testing_config.parse(json.loads(raw.decode("utf-8")))


def _raw_ui(root: Path, tree: str) -> list[str] | None:
    """`areas.ui` of a config at `tree` that is JSON but fails `parse()`: every usable
    (non-empty string) element, a lone string as a one-item list; None when nothing
    usable remains."""
    raw = _git(root, "show", f"{tree}:{CONFIG}")
    try:
        data = json.loads(raw.decode("utf-8")) if raw is not None else None
    except ValueError:
        return None
    areas = data.get("areas") if isinstance(data, dict) else None
    ui = areas.get("ui") if isinstance(areas, dict) else None
    items = [ui] if isinstance(ui, str) else ui if isinstance(ui, list) else []
    usable = [g for g in items if isinstance(g, str) and g.strip()]
    return usable or None


def _uncommitted(root: Path, tip: str) -> bool:
    """The work tree has `testing.local.json` but the tip tree does not carry it as it
    stands (untracked, or an uncommitted edit)."""
    path = root / CONFIG
    if not path.is_file():
        return False
    blob = _git(root, "show", f"{tip}:{CONFIG}")
    try:
        return blob is None or blob != path.read_bytes()
    except OSError:
        return True


def _tip_reads(root: Path, tip: str) -> bool:
    """The tip has the file and it reads cleanly."""
    if _git(root, "cat-file", "-e", f"{tip}:{CONFIG}") is None:
        return False
    try:
        _strict_config(root, tip)
    except ValueError:
        return False
    return True


def _config_sources(root: Path, trees: list[str], *,
                    committed_only: bool = False) -> tuple[list[tuple[str | None, dict | None, bool]], list[str]]:
    """([(tree, cfg, excused)], notes) of the config sources D8 reads — this checkout's
    work tree (tree None), then `trees` (`[base, tip]` or `[tip]`) — the one reader of
    `areas.ui` and `ui_fixture`, so its notes are said once. Read strictly: a malformed
    file in the work tree or the tip raises ValueError. A base (by position) that cannot be
    read is excused (cfg None, excused True), with a note, only when the tip has the file
    and it reads cleanly — a branch that repairs main's config could never merge otherwise."""
    notes: list[str] = []
    if not committed_only and trees and _uncommitted(root, trees[-1]):
        notes.append(f"D8: {CONFIG} is not committed — linked worktrees and the merge train do not see it; "
                     f"commit it")
    sources: list[tuple[Path, str | None, str, bool]] = ([] if committed_only else
                                                        [(root, None, "in the work tree", False)])
    sources += [(root, t, f"at {t}", i == 0 and len(trees) > 1) for i, t in enumerate(trees)]
    out: list[tuple[str | None, dict | None, bool]] = []
    for where, tree, label, is_base in sources:
        try:
            cfg = _strict_config(where, tree)
        except ValueError as exc:  # json, ConfigError
            if not (is_base and tree is not None and _tip_reads(root, trees[-1])):
                raise ValueError(f"{CONFIG} {label}: {exc}") from None
            notes.append(f"{CONFIG} at the base ({tree[:12]}) cannot be read ({exc}); the tip's reads "
                         f"cleanly and counts — the branch repairs it")
            out.append((tree, None, True))
            continue
        out.append((tree, cfg, False))
    return out, notes


def ui_globs_at(root: Path, trees: list[str], *, committed_only: bool = False) -> tuple[list[str], bool, list[str]]:
    """(the UI globs, whether UI was declared, notes): the union of `areas.ui` over the
    current work tree's `testing.local.json` and the trees — `trees` is `[base, tip]` or
    `[tip]` — plus the design-contract `paths` of the trees, as ui-check reads them in this
    checkout. A union only arms more, never less. The main checkout is never read (owner
    fallback after integration round 4): a file the tip does not carry counts here, with a
    note — linked worktrees and the merge train see only a committed one.
    Read strictly (`_config_sources`); an excused base's usable raw `areas.ui` still counts
    when it is JSON."""
    import check_ui  # noqa: PLC0415 — check_ui imports check_review at its top

    globs: list[str] = []
    declared = False
    sources, notes = _config_sources(root, trees, committed_only=committed_only)
    for tree, cfg, excused in sources:
        if excused:
            raw_ui = _raw_ui(root, tree)
            if raw_ui is not None:
                declared = True
                globs += raw_ui
        if cfg is not None and "ui" in cfg["areas"]:
            declared = True
            globs += cfg["areas"]["ui"]
        if tree is None:
            continue
        for reg in check_ui.registries(root, ref=tree):
            if reg["paths"]:
                declared = True
                globs += reg["paths"]
    return sorted(set(globs)), declared, notes


def _is_ui_path(globs: list[str], path: str) -> bool:
    from check_ui import _is_non_ui_path
    from process_git import path_matches

    return not _is_non_ui_path(path) and any(path_matches(glob, path) for glob in globs)


def ui_fixture_at(root: Path, trees: list[str]) -> dict | None:
    """The stress fixture D8 holds the screenshots to, from the same sources as `ui_globs_at`
    (`_config_sources`; its notes are said there): the strictest declaration
    (`combine_fixtures`) — a generator anywhere beats `none`, the floors are the maximum,
    an excused base's raw `ui_fixture` still counts. None: undeclared."""
    found: list[dict] = []
    sources, _notes = _config_sources(root, trees)
    # oldest to newest — base, tip, then the work tree — so the newest generator runs (N4)
    for tree, cfg, excused in [*sources[1:], *sources[:1]]:
        if excused:
            raw = _raw_fixture(root, tree)
            if raw is not None:
                found.append(raw)
        if cfg is not None and cfg.get("ui_fixture") is not None:
            found.append(cfg["ui_fixture"])
    return combine_fixtures(found)


def legs(root: Path, base: str, tip: str = "HEAD") -> list[tuple[str, str, str]]:
    """[(from, to, label)] of the pushed range. Invariant: every leg starts at `base` or at
    a commit that descends from it. So the range is split only when its first-parent chain
    is rooted at `base` (the oldest commit's first parent is `base`, each later one's is the
    commit before it), as on a `train.py` staging branch: each `train: merge` commit is then
    judged alone on `M^1..M`, runs of other commits form one leg each. Otherwise (no train
    merge, a branch that forked before main moved, `base` not an ancestor, a root commit)
    the whole push is one leg `(base, tip)`, so main's pairs and `n/a` lines never count."""
    base = _must(_git(root, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}"),
                 "git rev-parse base").decode().strip()
    out = _must(_git(root, "log", "--first-parent", "--reverse", "--format=%H%x01%P%x01%s%x00",
                     f"{base}..{tip}"), "git log")
    commits: list[tuple[str, str, bool]] = []
    for rec in out.decode("utf-8", "surrogateescape").split("\0"):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, parents_s, subject = (rec.split("\x01", 2) + ["", ""])[:3]
        parents = parents_s.split()
        # only a real merge commit on the first-parent line, written by the train
        train = len(parents) >= 2 and bool(_TRAIN_MERGE.match(subject))
        commits.append((sha, parents[0] if parents else "", train))
    if not commits:
        return []
    rooted = all(parent == (commits[i - 1][0] if i else base) for i, (_s, parent, _t) in enumerate(commits))
    if not rooted or not any(train for _s, _p, train in commits):
        return [(base, tip, "this push")]
    result: list[tuple[str, str, str]] = []
    run_from: str | None = None
    run_to: str | None = None
    for sha, parent, train in commits:
        if train:
            if run_to:
                result.append((run_from, run_to, "this push"))
                run_from = run_to = None
            result.append((parent, sha, f"train merge {sha[:10]}"))
        else:
            run_from = run_from or parent
            run_to = sha
    if run_to:
        result.append((run_from, run_to, "this push"))
    return result


def _changed(root: Path, a: str, b: str) -> list[str]:
    out = _must(_git(root, "diff", "--name-only", "--no-renames", "-z", a, b), "git diff")
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def _changed_exact(root: Path, a: str, b: str) -> list[tuple[str, bool]]:
    """Paths changed between two commits and whether either side is a gitlink or symlink."""
    out = _must(_git(root, "diff", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff",
                     "--no-textconv", "--ignore-submodules=none", "--no-relative", "-z",
                     "--end-of-options", a, b, "--"), "git diff")
    if not out:
        return []
    width = len(a)
    fields = out[:-1].split(b"\0")
    if width not in (40, 64) or len(b) != width or not out.endswith(b"\0") or len(fields) % 2:
        raise GitFailed("malformed raw git diff")
    header = re.compile(rb":([0-7]{6}) ([0-7]{6}) [0-9a-f]{%d} [0-9a-f]{%d} [ADMT]" % (width, width))
    changed = []
    for meta, path in zip(fields[::2], fields[1::2]):
        match = header.fullmatch(meta)
        if match is None or not path:
            raise GitFailed("malformed raw git diff")
        is_reference = any(mode in (b"120000", b"160000") for mode in match.groups())
        changed.append((path.decode("utf-8", "surrogateescape"), is_reference))
    return changed


def _show(root: Path, tree: str, rel: str) -> str | None:
    out = _git(root, "show", f"{tree}:{rel}")
    return None if out is None else out.decode("utf-8", "replace")


def _has_reasoned_na(text: str) -> bool:
    return any(re.search(r"\w", m.group("reason") or "") for m in _NA_LINE.finditer(text))


def _qualifying_pairs(root: Path, tip_entries, dirs: list[str] | None, base_blobs: set[str],
                      void: set[str], allow_identical: bool, fixture: dict | None = None) -> tuple[bool, list[str]]:
    """(a pair qualifies, why the others do not) in `dirs` (None: anywhere). With a declared
    generator (`fixture`), a pair qualifies only beside a valid `ui-fixture.json` (v2.119)."""
    pairs = pairs_at(tip_entries)
    manifests = {path.rpartition("/")[0]: (mode, sha, path) for mode, sha, path in tip_entries
                 if path.rpartition("/")[2] == FIXTURE_FILE} if fixture else {}
    # VOID is one image under several names in one story: another story's AFTER may
    # well be this story's BEFORE
    blob_keys: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for key, pair in pairs.items():
        for side in ("before", "after"):
            if pair[side]:
                blob_keys.setdefault((key[0], pair[side][1]), set()).add(key)
    data = blobs(root, [p[s][1] for p in pairs.values() for s in ("before", "after") if p[s]]
                 + [m[1] for m in manifests.values()], limit=64 * 1024 * 1024)
    why: list[str] = []
    for (d, rest), pair in sorted(pairs.items()):
        if dirs is not None and d not in dirs:
            continue
        b, a = pair["before"], pair["after"]
        name = f"{d}/…-{rest}"
        if not (a and b):
            why.append(f"{name}: no {'after' if b else 'before'} image")
            continue
        if a[0] not in REGULAR_MODES or b[0] not in REGULAR_MODES:
            why.append(f"{name}: not a regular file (symlink or submodule)")
            continue
        if a[1] in void or b[1] in void:
            why.append(f"{name}: a known void state ({VOID_DIR}/)")
            continue
        if a[1] in base_blobs:
            why.append(f"{name}: the after image is not new in this push")
            continue
        if len(blob_keys[(d, a[1])]) > 1 or len(blob_keys[(d, b[1])]) > 1:
            why.append(f"{name}: VOID — one image under several pair names")
            continue
        problem = structure_problem(data.get(a[1], b"")) or structure_problem(data.get(b[1], b""))
        if problem:
            why.append(f"{name}: {problem}")
            continue
        if a[1] == b[1] and not allow_identical:
            why.append(f"{name}: before and after are identical — nobody reviews that here; "
                       f"add `ui-check: n/a — <reason>` if the change is not visible")
            continue
        if fixture:
            entry = manifests.get(d)
            problem = fixture_problem(entry, data.get(entry[1]) if entry else None, fixture)
            if problem:
                why.append(f"{name}: not rendered from the declared stress fixture — {problem}")
                continue
        return True, []
    return False, why


def _plan_tier(text: str) -> int:
    from check_review import plan_tier  # noqa: PLC0415

    return plan_tier(text) or 0


def d8_findings(root: Path, base: str, tip: str = "HEAD") -> tuple[list[str], list[str]]:
    """(findings, notes) of DoD D8 on the pushed range `base..tip`, read from git trees
    (what counts as UI also from this work tree's config, see `ui_globs_at`).
    Each finding is a presence finding: the caller makes it hard on the merge push."""
    import check_review  # noqa: PLC0415
    import check_ui  # noqa: PLC0415

    findings: list[str] = []
    try:
        globs, declared, notes = ui_globs_at(root, [base, tip])
    except ValueError as exc:
        return [f"D8: cannot read what is UI — {exc}"], []
    if not declared:
        return [], [*notes, "D8 unarmed: no UI declared (`areas.ui` in testing.local.json, or a design "
                            "contract's `paths`); `\"ui\": []` says there is none"]
    if not globs:
        return [], notes
    try:
        fixture = ui_fixture_at(root, [base, tip])
    except ValueError as exc:
        return [f"D8: cannot read what is UI — {exc}"], notes
    touched: list[str] = []
    accepted: list[tuple[str, str, str, str, str, str, list[Pair], dict[str, tuple[str, str, str]]]] = []
    try:
        leg_list = legs(root, base, tip)
        # a shared issue number is narrowed only in the leg that starts at the push's real fork
        # point (lead rulings L-D2, L-D3): a later leg's start already carries the earlier legs,
        # and leg 1's verdict must not change when a later passenger rides behind it
        fork = _commit_id(root, base, "the fork point")
        clean_merge = _clean_merge_armed(root, base)  # v2.139 M2: the fork point's committed config
        for frm, to, label in leg_list:
            findings += _leg_findings(root, frm, to, label, globs, check_review, check_ui, fork=fork,
                                      fixture=fixture if fixture and "generator" in fixture else None,
                                      touched=touched, accepted=accepted, notes=notes,
                                      clean_merge=clean_merge and label == "this push")
        if accepted:
            final = {p: (mode, sha, p) for mode, sha, p in tree_entries(root, tip)}
            for label, rel, raw, fork, passed, to, pairs, tracked in accepted:
                if any(final.get(p) != entry for p, entry in tracked.items()):
                    findings.append(f"D8 ({label}): `{rel}` — usability verdict: LIVE-ACCEPT's after blobs "
                                    "or reports changed at the pushed tip")
                    continue
                fresh = {sha for _, sha, _ in tree_entries(root, fork)}
                reports = _report_entries(root, rel, raw, fresh, tip)
                if any(p not in tracked or tracked[p] != e for p, e in reports.items()):
                    findings.append(f"D8 ({label}): `{rel}` — usability verdict: LIVE-ACCEPT's reports "
                                    "changed at the pushed tip")
                    continue
                findings += [f"D8 ({label}): `{rel}` — usability verdict: {problem}" for problem in
                             live_vetoes(root, rel, raw, fork, passed, tip, [], pairs,
                                         pass_bound=True, plan_tip=to)]
    except (GitFailed, check_review.GitReadError) as exc:
        return [f"D8: cannot read the pushed range ({exc}) — unknown is no pass"], notes
    if touched and fixture is None:
        notes.append(NO_FIXTURE_NOTE)
    return findings, notes


def _leg_findings(root, frm, to, label, globs, check_review, check_ui, *, fork: str | None = None,
                  fixture: dict | None = None, touched: list | None = None,
                  accepted: list | None = None, notes: list | None = None,
                  clean_merge: bool = False) -> list[str]:
    def is_ui(p: str) -> bool:
        return _is_ui_path(globs, p)

    paths = _changed(root, frm, to)
    ui = [p for p in paths if is_ui(p)]
    if not ui:
        return []
    if touched is not None:
        touched.append(label)
    # a branch cannot shrink a contract's `paths` (as `ui_globs_at`): the union of both ends
    regs: dict[str, dict] = {}
    regs_frm = check_ui.registries(root, ref=frm)
    for found in (regs_frm, check_ui.registries(root, ref=to)):
        for r in found:
            prev = regs.get(r["surface"], {}).get("paths", [])
            regs[r["surface"]] = {**r, "paths": sorted(set(prev) | set(r["paths"]))}
    base_blobs = {sha for _m, sha, _p in tree_entries(root, frm, None)}
    tip_entries = tree_entries(root, to)
    void = _void_blobs(root, [frm, to])
    shown = ", ".join(f"`{p}`" for p in ui[:5]) + (" …" if len(ui) > 5 else "")
    owing: list[tuple[str, str, int]] = []
    exempt = 0
    moved: set[str] = set()
    for rel, (status, src) in sorted(check_review.plan_moves(root, frm, to).items()):
        if not check_review._judged_plan_path(rel):
            continue
        if rel.startswith(check_review.PLANS_ARCHIVE + "/") and src and src.startswith(check_review.PLANS_ARCHIVE + "/"):
            continue  # history edited in place reopens nothing
        raw = _show(root, to, rel)
        if raw is None:
            continue
        text = check_ui._readable(raw)
        blocks, opt_outs = check_ui.parse_blocks(text)
        contracts = check_ui.declared_contracts(text, list(regs.values()))
        if opt_outs and not blocks and not contracts and any(re.search(r"\w", r) for _l, r in opt_outs):
            # an exemption counts only when this push wrote it
            old = None if status == "A" else _show(root, frm, src or rel)
            old_na = bool(old) and bool(check_ui.parse_blocks(check_ui._readable(old))[1])
            if not old_na:
                exempt += 1
                moved.add(rel)
            continue  # a stale n/a: the plan is not this push's, the planless rule decides
        owing.append((rel, raw, _plan_tier(raw)))
        moved.add(rel)
    out: list[str] = []
    # a Tier 2+ plan already on main whose pass this leg records judges its own pairs (R2),
    # whatever else the leg carries (code review r1: before every early return)
    scope = _Scope(ui=ui, owed={rel: tier for rel, _raw, tier in owing}, regs=list(regs.values()),
                   regs_frm=regs_frm, areas_frm=_areas_ui_at(root, frm), fork=fork, to=to,
                   changed=frozenset(paths), base_blobs=frozenset(base_blobs))
    reviewed, unresolved = _reviewed_plans(root, frm, to, check_review, scope=scope, label=label, notes=notes)
    out += [f"D8 ({label}): a REVIEW line of tier ≥ 2 for `{w}` is added here, but no plan at the tip is "
            f"that work's — its usability verdict cannot be read, and unknown is no pass" for w in unresolved]
    for rel, text, tier in reviewed:
        if rel in moved or any(o[0] == rel for o in owing):
            continue  # plan_moves above decided it in this leg
        blocks, opt_outs = check_ui.parse_blocks(check_ui._readable(text))
        if opt_outs and not blocks and not check_ui.declared_contracts(check_ui._readable(text), list(regs.values())) \
                and any(re.search(r"\w", r) for _l, r in opt_outs):
            continue  # its UI is only carried along (main's own n/a): the planless rule decides
        owing.append((rel, text, max(tier, _plan_tier(text))))
    commits = _Commits(root, frm, to, set(ui), train=label.startswith("train merge"), clean_merge=clean_merge)
    claimed: set[str] = set()
    plans = None
    for rel, raw, tier in owing:
        dirs = [f"{EVIDENCE_DIR}/{s}" for s in plan_slugs(rel)]
        claimed |= set(dirs)
        ok, why = _qualifying_pairs(root, tip_entries, dirs, base_blobs, void, allow_identical=tier >= 2,
                                    fixture=fixture)
        if not ok:
            out.append(f"D8 ({label}): `{rel}` changes UI ({shown}) without a fresh before/after pair in "
                       f"`{dirs[0]}/` (`before-<story>-<viewport>-<theme>.png` and `after-…`)"
                       + (f" — {'; '.join(why[:3])}" if why else "")
                       + "; or write `ui-check: n/a — <reason>` in the plan if its UI is only carried along")
            continue
        pairs = judged_pairs(root, to, dirs, base_blobs, void, tip_entries)
        if not pairs:
            continue
        if tier >= 2:
            if plans is None:
                try:
                    plans = regular_plans(root, to, fork=frm)
                except GitFailed:
                    plans = {}  # keep the own-pair verdict and refuse foreign lines
            scoped = plans
            if rel not in plans and check_review.record_kind(rel) == "plan-archive":
                try:
                    scoped = regular_plans(root, to, fork=frm, own_rel=rel)
                except GitFailed:
                    scoped = {}
            elsewhere = foreign_pairs(root, to, dirs, base_blobs, void, tip_entries, own_rel=rel, plans=scoped)
            live, passed, fork, tracked = _live_leg(root, rel, raw, tier, pairs, commits, globs)
            if live.counts and passed and fork:
                problems = live_vetoes(root, rel, raw, fork, passed, to, [], pairs, pass_bound=True, plan_tip=to)
                if not problems and accepted is not None:
                    accepted.append((label, rel, raw, fork, passed, to, pairs, tracked))
            else:
                _texts, problems = decisive(root, rel, frm, to, pairs=pairs, fresh_against=base_blobs,
                                            plan_text=raw, elsewhere=elsewhere, live=live)
            if problems and rel in scoped and shared_plan_keys(rel, scoped):
                problems.insert(0, SHARED_REPORT_KEY)
            out += [f"D8 ({label}): `{rel}` — usability verdict: {p}" for p in problems[:6]]
        else:
            out += [f"D8 ({label}): `{rel}` (tier {tier}) — {p}" for p in commits.verdict_problems(pairs)]
    judged = judged_pairs(root, to, None, base_blobs, void, tip_entries)
    if owing or exempt or unresolved:
        # nothing fresh escapes: a pair no owed plan claims owes the implementer's verdict (R3);
        # a covering `not usable` blocks whatever the plans say (N4)
        rest = [p for p in judged if p.dir not in claimed]
        if rest:
            out += [f"D8 ({label}): UI changed ({shown}) — {p}" for p in commits.verdict_problems(rest)]
        elif (worst := commits.not_usable({p.after_path for p in judged})):
            out.append(f"D8 ({label}): `usability: not usable` in {worst[:10]} — the screen blocks until it "
                       f"is fixed, whatever else the push says")
        return out
    after = {p.after_path for p in judged}
    worst = commits.not_usable(after)
    if worst:
        out.append(f"D8 ({label}): `usability: not usable` in {worst[:10]} — the screen blocks until it is "
                   f"fixed, whatever else the push says")
        return out
    if commits.covering_na(after):
        return out
    ok, why = _qualifying_pairs(root, tip_entries, None, base_blobs, void, allow_identical=False, fixture=fixture)
    if not ok:
        out.append(f"D8 ({label}): UI changed ({shown}) without a fresh before/after pair — add one under "
                   f"`{EVIDENCE_DIR}/<branch-leaf>/` (`before-<story>-<viewport>-<theme>.png` and `after-…`)"
                   + (f" — {'; '.join(why[:3])}" if why else "")
                   + ", or a commit line `ui-check: n/a — <reason>` at or after the last UI change if "
                     "nothing visible changed")
        return out
    if judged:
        out += [f"D8 ({label}): UI changed ({shown}) — {p}" for p in commits.verdict_problems(judged)]
    return out


class _Commits:
    """The commit messages of a leg (`frm..to`, topo order, newest first) and which of them
    cover the leg's final UI state: commit C covers it when `C..to` changes none of the
    leg's UI paths and no judged AFTER — on diamonds and on merge commits that edit UI too
    (v2.119 R4). Only the leg's own UI paths count: in a train leg `C..M` also holds the
    earlier passengers' changes, which are not this leg's. On a train merge leg `M^1..M` a
    passenger commit is measured against the passenger tip `M^2` plus what the merge itself
    resolved beyond git's clean merge (code review r1: a file two passengers share is no
    later change). The changed paths are cached per commit, the comparison is not: the
    judged AFTERs grow per plan."""

    def __init__(self, root: Path, frm: str, to: str, leg_ui: set[str], *, train: bool = False,
                 clean_merge: bool = False) -> None:
        self.root, self.frm, self.to, self.leg_ui = root, frm, to, leg_ui
        self.clean_merge = clean_merge  # v2.139 M2: an ordinary "this push" leg, armed
        self._bodies: list[tuple[str, str]] | None = None
        self._later: dict[str, set[str]] = {}
        self._side: tuple[str, set[str]] | None = self._train_side() if train else None

    def _train_side(self) -> tuple[str, set[str]] | None:
        """(M^2, the paths M changes beyond git's clean merge of M^1 and M^2), or None when
        that cannot be computed (then `C..M` decides, as on any leg)."""
        side = _git(self.root, "rev-parse", "--verify", "-q", f"{self.to}^2")
        tree = _git(self.root, "merge-tree", "--write-tree", "-z", f"{self.to}^1", f"{self.to}^2")
        if side is None or tree is None:
            return None
        oid = tree.decode("utf-8", "replace").split("\0", 1)[0].strip()
        resolved = _git(self.root, "diff", "--name-only", "--no-renames", "-z", oid, self.to)
        if resolved is None:
            return None
        return side.decode().strip(), {p for p in resolved.decode("utf-8", "surrogateescape").split("\0") if p}

    def bodies(self) -> list[tuple[str, str]]:
        if self._bodies is None:
            out = _must(_git(self.root, "log", "--topo-order", "--format=%H%x00%B%x00",
                             f"{self.frm}..{self.to}"), "git log --topo-order")
            parts = out.decode("utf-8", "replace").split("\0")
            self._bodies = [(parts[i].strip(), parts[i + 1]) for i in range(0, len(parts) - 1, 2)
                            if parts[i].strip()]
        return self._bodies

    def covers(self, sha: str, after: set[str] | frozenset[str] = frozenset()) -> bool:
        if sha not in self._later:
            if self._side is not None and sha != self.to:
                side, resolved = self._side
                self._later[sha] = set(_changed(self.root, sha, side)) | resolved
            else:
                self._later[sha] = set(_changed(self.root, sha, self.to))
        return not any(p in self.leg_ui or p in after for p in self._later[sha])

    def _verdict_lines(self, body: str) -> list[str]:
        return [m.group("rest").strip() for ln in body.splitlines()
                if (m := _COMMIT_VERDICT.match(_LINE_LEAD.sub("", ln, count=1)))]

    def not_usable(self, after: set[str] | frozenset[str] = frozenset()) -> str | None:
        for sha, body in self.bodies():
            if any(re.match(r"^[*_]*not[ \t]+usable\b", v, re.IGNORECASE) for v in self._verdict_lines(body)) \
                    and self.covers(sha, after):
                return sha
        return None

    def covering_na(self, after: set[str] | frozenset[str] = frozenset()) -> bool:
        if any(_has_reasoned_na(body) and self.covers(sha, after) for sha, body in self.bodies()):
            return True
        if not self.clean_merge:
            return False
        try:
            return self._clean_merge_na(after)
        except Exception:  # noqa: BLE001 — git cannot answer: the base exactly
            return False

    def _clean_merge_na(self, after: set[str] | frozenset[str]) -> bool:
        """v2.139 M2 (#537): the newest reasoned `n/a` commit C covers the leg when, after it,
        the branch adds nothing but git's own merges of integration commits — every commit
        on the first-parent chain C..to is a two-parent merge whose first parent is C or the
        merge before it, whose second parent and every other commit of C..to are ancestors of
        a remote-tracking integration ref, and whose tree equals `git merge-tree --write-tree` of its own two
        parents with no conflict — and no commit of the leg carries `usability: not usable`.
        Any other shape, or a question git cannot answer, is False (the base)."""
        import check_review  # noqa: PLC0415

        bodies = self.bodies()
        c = next((sha for sha, body in bodies if _has_reasoned_na(body)), None)
        if c is None or any(re.match(r"^[*_]*not[ \t]+usable\b", v, re.IGNORECASE)
                            for _sha, body in bodies for v in self._verdict_lines(body)):
            return False
        if any(p in after for p in _changed(self.root, c, self.to)):
            return False
        walk = _git(self.root, "rev-list", "--first-parent", "--parents", self.to, f"^{c}", "--")
        if walk is None:
            return False
        chain = [ln.split() for ln in walk.decode("utf-8", "replace").splitlines() if ln.strip()]
        if not chain or any(len(m) != 3 for m in chain) \
                or any(chain[i][1] != chain[i + 1][0] for i in range(len(chain) - 1)) or chain[-1][1] != c:
            return False
        # remote-tracking integration refs only, each a `<remote>/<branch>` whose remote is
        # configured: never derived from a local spelling (a local default could carry
        # unpushed commits; `release/train` could name a remote called `release`)
        remotes = set((_git(self.root, "remote") or b"").decode().split())
        named = dict.fromkeys([*check_review._remote_defaults(self.root), *check_review.INTEGRATION_REFS])
        refs = [f"refs/remotes/{r}" for r in named if "/" in r and r.split("/", 1)[0] in remotes]
        refs = [r for r in refs
                if _git(self.root, "rev-parse", "--verify", "-q", "--end-of-options", f"{r}^{{commit}}") is not None]
        if not refs:
            return False
        for _merge, _first, second in chain:
            if not any(_git(self.root, "merge-base", "--is-ancestor", second, r) is not None for r in refs):
                return False
        rest = _git(self.root, "rev-list", self.to, f"^{c}", *(f"^{r}" for r in refs), "--")
        if rest is None or set(rest.decode().split()) - {m[0] for m in chain}:
            return False
        for merge, first, second in chain:
            auto = _git(self.root, "merge-tree", "--write-tree", first, second)
            own = _git(self.root, "rev-parse", "--verify", f"{merge}^{{tree}}")
            if auto is None or own is None or auto.decode().split("\n", 1)[0].strip() != own.decode().strip():
                return False
        return True

    def verdict_problems(self, pairs: list[Pair]) -> list[str]:
        """The implementer's verdict at Tier 0–1: the newest covering commit with a
        `usability:` line decides (its last line); `limited` passes beside a steward's
        `usability-limited after=…` line in that commit or a later one."""
        after = {p.after_path for p in pairs}  # this call's AFTERs only (code review r2, N2)
        worst = self.not_usable(after)
        if worst:  # in any covering commit, whatever a later line says (owner: not usable always blocks)
            return [f"`usability: not usable` in {worst[:10]} — the screen blocks until it is fixed"]
        deciding = None
        for i, (sha, body) in enumerate(self.bodies()):
            lines = self._verdict_lines(body)
            if lines and self.covers(sha, after):
                deciding = (i, sha, lines[-1])
                break
        want = ("a commit line `usability: usable — <reasons>` at or after the last UI change (judge the "
                "screens against the six keys: " + ", ".join(UX_KEYS) + ")")
        if deciding is None:
            return [f"the implementer's usability verdict is missing — {want}"]
        i, sha, rest = deciding
        v = _VERDICT_VALUE.match(rest)
        if v is None or not _reasoned(v.group("reason")):
            return [f"`usability: {rest}` in {sha[:10]} is malformed or has no reason — {want}"]
        verdict = re.sub(r"\s+", " ", v.group("val").lower())
        if verdict == "usable":
            return []
        if verdict == "limited":
            later = [b for s, b in self.bodies()[:i + 1]
                     if s == sha or _git(self.root, "merge-base", "--is-ancestor", sha, s) is not None]
            if any(steward_line_ok(ln, pairs, None) for b in later for ln in b.splitlines()):
                return []
            return [f"`usability: limited` in {sha[:10]} blocks — fix it, or the steward accepts the limit with "
                    f"`DECISION <date> steward: usability-limited after=<id7>,… — <reasons>` in a commit "
                    f"message at or after it"]
        return [f"`usability: not usable` in {sha[:10]} — the screen blocks until it is fixed"]


class _Scope(NamedTuple):
    """What a leg's narrowing of a shared issue number reads (`_droppable`): the pushed UI
    paths, the plans `plan_moves` judges with evidence ({plan: tier}), the design-contract
    registries of both ends (`paths` united) and of the fork point alone, and `areas.ui` there;
    the push's fork point (only a leg starting there narrows; None: nothing is narrowed), the
    leg's tip, the paths it changes and the blob ids of its start tree."""
    ui: list[str]
    owed: dict[str, int]
    regs: list[dict]
    regs_frm: list[dict]
    areas_frm: list[str]
    fork: str | None = None
    to: str = ""
    changed: frozenset[str] = frozenset()
    base_blobs: frozenset[str] = frozenset()


def _areas_ui_at(root: Path, tree: str) -> list[str]:
    """`areas.ui` of the config at `tree`; none when it is missing or cannot be read (the
    narrowing then proves no ownership — it never decides whether D8 is armed)."""
    try:
        cfg = _strict_config(root, tree)
    except ValueError:
        return []
    return list(cfg["areas"].get("ui", [])) if cfg else []


def _contract_globs(text: str, regs: list[dict]) -> list[str]:
    """The `paths` of the design contracts the plan `text` declares among `regs`."""
    import check_ui  # noqa: PLC0415

    return [g for s in check_ui.declared_contracts(check_ui._readable(text), list(regs))
            for r in regs if r["surface"] == s for g in r["paths"]]


def _droppable(root: Path, frm: str, rel: str, text: str, tier: int, hits: list[tuple[str, str]],
               changed: set[str], scope: _Scope) -> bool:
    """May a bare-issue REVIEW line of this leg pass over the matched plan `rel` (downstream
    #3282)? Only when strictly safe (code review r1, lead ruling): (a) it stood at the fork point
    and this leg leaves it unchanged; (b) a matched plan this leg changes is judged with evidence
    (`plan_moves` owes it, no `ui-check: n/a`) at a tier ≥ the one `rel` would be judged at; (c)
    every pushed UI path lies in such a plan's ownership — a design contract it declares at the
    fork point (a branch can neither shrink `rel`'s contract nor widen its own), or `areas.ui` at
    the fork point outside every contract `rel` declares. Anything unproven keeps `rel`.

    Lead rulings L-D2/L-D3 narrow it further: only in the leg that starts at the push's real fork
    point (a `train: merge` split hands later legs a start that earlier legs changed), and never
    when the leg adds or changes evidence under `rel`'s own pair dirs or a review report that
    matches `rel` and no owner — those are `rel`'s to be judged by, not the implementer's verdict."""
    if scope.fork is None or frm != scope.fork:
        return False
    if rel in changed or _show(root, frm, rel) is None:
        return False
    own = tuple(f"{EVIDENCE_DIR}/{s}/" for s in plan_slugs(rel))
    if any(p.startswith(own) for p in changed):
        return False
    need = max(tier, _plan_tier(text))
    owners = [(q, qtext) for q, qtext in hits if q != rel and q in changed and scope.owed.get(q, -1) >= need]
    if not owners:
        return False
    # a report that matches `rel` keeps it, unless an owner matches it too (a bare `work: <issue>`
    # report of the changed plan): the owner is judged by it at a tier ≥ `need` (lead ruling L-D3)
    reports = {p for p, _ in plan_reports(root, rel, text, scope.base_blobs, scope.to)}
    if reports - {p for q, qtext in owners for p, _ in plan_reports(root, q, qtext, scope.base_blobs, scope.to)}:
        return False
    owned = [g for _q, qtext in owners for g in _contract_globs(qtext, scope.regs_frm)]
    own_contract = _contract_globs(text, scope.regs)
    return all(_is_ui_path(owned, p) or (_is_ui_path(scope.areas_frm, p) and not _is_ui_path(own_contract, p))
               for p in scope.ui)


def _reviewed_plans(root: Path, frm: str, to: str, check_review, *, scope: _Scope | None = None,
                    label: str = "", notes: list[str] | None = None
                    ) -> tuple[list[tuple[str, str, int]], list[str]]:
    """([(plan, text, tier)], unresolved works) of the Tier 2+ REVIEW lines this leg adds to
    the journal: a plan already on main whose pass the leg records is judged by its reports.
    A plan review (`work=<id>-plan`, no plan of that literal name) judges no screen. A bare
    issue number several plans declare passes over a merged one only where `_droppable` proves
    that safe; every other matched plan is judged as before."""
    shards = [(p, p) for m, _s, p in tree_entries(root, to, check_review.JOURNAL_DIR)
              if p.endswith(".md") and m in REGULAR_MODES]
    added = added_lines(root, frm, to, shards)
    works: dict[str, int] = {}
    for _ln, f in check_review.parse_review_lines("\n".join(added))[0]:
        try:
            t = int(f.get("tier", "0"))
        except ValueError:
            continue
        if t >= 2:
            works[f["work"]] = max(t, works.get(f["work"], 0))
    if not works:
        return [], []
    plans = check_review.record_texts(root, check_review.PLAN_KINDS + ("plan-archive",), ref=to)
    if plans is None:
        raise GitFailed(f"the plans at {to}")
    found: dict[str, tuple[str, int]] = {}
    unresolved: list[str] = []
    changed: set[str] | None = None
    for w, t in works.items():
        key = check_review.work_key(w)
        hits = [(rel, text) for rel, text in plans
                if key in {check_review.work_key(i) for i in check_review._plan_work_ids(
                    check_review.plan_stem(rel), check_review._unfenced(text), include_dedated=True)}]
        if len(hits) > 1 and isinstance(key, tuple) and scope is not None \
                and check_review.issue_key(w)[0] is None:
            # a bare issue number several plans declare (downstream #3282): a merged sibling the
            # line cannot mean is passed over only where that is strictly safe (`_droppable`)
            if changed is None:
                changed = set(scope.changed)
            kept = [h for h in hits if not _droppable(root, frm, h[0], h[1], t, hits, changed, scope)]
            if notes is not None:
                notes.append(f"D8 ({label}): `REVIEW work={w}` names an issue that {len(hits)} plans declare "
                             f"({', '.join(rel for rel, _t in hits)}) — D8 keeps "
                             f"{', '.join(rel for rel, _t in kept)}; write `work=<plan slug>` to name one")
            hits = kept
        if not hits and not w.endswith("-plan"):
            unresolved.append(w)  # `<id>-plan` without a plan of that name is a plan review
        for rel, text in hits:
            found[rel] = (text, max(t, found.get(rel, ("", 0))[1]))
    return [(rel, text, t) for rel, (text, t) in sorted(found.items())], unresolved


def _clean_merge_armed(root: Path, base: str) -> bool:
    """`checks.d8_clean_merge` in the fork point's committed testing config (v2.139 M2), so a
    branch cannot arm it for itself; unreadable is off."""
    try:
        cfg = _strict_config(root, base)
    except Exception:  # noqa: BLE001 — unreadable is off
        return False
    return bool(((cfg or {}).get("checks") or {}).get("d8_clean_merge"))


def gate(root: Path) -> tuple[list[str], list[str]]:
    """D8 for HEAD against its integration fork point: (findings, notes)."""
    import check_review  # noqa: PLC0415

    try:
        base = check_review.merge_base(root)
    except check_review.GitReadError as exc:
        return [f"D8: cannot bound the pushed range: {exc}"], []
    if base is None:
        try:
            forkless = check_review.forkless_refs(root)
        except check_review.GitUnavailable:
            return [], []
        if forkless:
            return [f"D8: no fork point with {', '.join(forkless)} — the pushed range is unknown, "
                    f"and unknown is no pass"], []
        return [], []  # on the integration ref, nothing ahead, or no integration ref at all
    return d8_findings(root, base)


# --- the usability verdict (v2.119 U, #498) ------------------------------------------
#
# A fresh screenshot is judged, not only described: the reviewer's report carries six
# `UX <key>:` lines, a `SCREEN`/`DELTA` pair per judged pair (whole screen first, bound to
# the AFTER blob) and one `Usability:` verdict. `limited` and `not usable` block; a
# steward's dated `usability-limited` decision lets `limited` pass (owner grant, Q3).
# This module is the one owner of the grammar (`usability_problems`), of the set that is
# judged (`judged_pairs`) and of which reports decide (`decisive`); attest and the D8 arm
# both call them.

UX_KEYS = ("purpose", "primary", "controls", "volume", "states", "tasks")
UX_MEANING = {
    "purpose": "each element has a distinct purpose; a new navigation surface says what it does "
               "that the existing one does not",
    "primary": "visual hierarchy leads to the primary action",
    "controls": "each control's effect is clear, with labels and grouping where needed",
    "volume": "the layout holds with real lengths and volumes (the stress render)",
    "states": "captured states are visibly distinct and unambiguous (empty, error, focus, hover, selection)",
    "tasks": "the screen serves the plan's tasks, or its stated intent when it names no tasks",
}
VERDICTS = ("usable", "limited", "not usable")
FIXTURE_FILE = "ui-fixture.json"
NO_FIXTURE_NOTE = ("D8: UI is declared but no stress fixture (`ui_fixture` in testing.local.json: a synthetic-data "
                   "generator, or `\"ui_fixture\": \"none — <reason>\"`) — screenshots of short seed data hide "
                   "what real lengths and volumes break")
FIXTURE_MAX_OUT = 64 * 1024
_SEP = r"[ \t]*(?:—|–|-|:)[ \t]*"
_LINE_LEAD = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+)?(?:(?:[-*+]|\d{1,3}[.)])[ \t]+)?[*_]*")
_VETO_LEAD = re.compile(r"^(?:>[ \t]*|\[[ xX]\][ \t]+)")
_UX = re.compile(r"^UX[ \t]+(?P<key>[\w-]+)[*_]*[ \t]*:[*_]*[ \t]*(?P<rest>.*)$", re.IGNORECASE)
_UX_VALUE = re.compile(r"^[*_]*(?P<val>ok|issue|n/a)[*_]*" + _SEP + r"(?P<reason>.*)$", re.IGNORECASE)
_SHOT = re.compile(r"^(?P<kind>SCREEN|DELTA)[ \t]+(?P<rest>.+?)\s+@(?P<id>[0-9a-f]{7,40})\s*[*_]*:[*_]*"
                   r"[ \t]*(?P<reason>.*)$", re.IGNORECASE)
_SHOT_ANY = re.compile(r"^(?:SCREEN|DELTA)[ \t]+.*?\s+@[0-9a-f]{7,40}\s*[*_]*:", re.IGNORECASE)
_VERDICT = re.compile(r"^Usability[*_]*[ \t]*:[*_]*[ \t]*(?P<rest>.*)$", re.IGNORECASE)
_VERDICT_VALUE = re.compile(r"^[*_]*(?P<val>not[ \t]+usable|usable|limited)[*_]*" + _SEP + r"(?P<reason>.*)$",
                            re.IGNORECASE)
# a dated steward (or owner) decision that lets a `limited` verdict pass (Q3)
_STEWARD = re.compile(r"^ {0,3}(?:(?:[-*+]|\d+[.)])[ \t]+)?[*_]*DECISION[*_]*[ \t]+\d{4}-\d{2}-\d{2}[ \t]+"
                      r"(?:steward|owner)[ \t]*:[ \t]*usability-limited\b(?P<rest>.*)$", re.IGNORECASE)
_TOKEN = re.compile(r"^(?P<key>work|after)=(?P<val>\S*)$")
# read after `_LINE_LEAD` (list, numbered, heading and emphasis leads), as the report lines are
_COMMIT_VERDICT = re.compile(r"^usability[*_]*[ \t]*:[*_]*[ \t]*(?P<rest>.*)$", re.IGNORECASE)
_LIVE_LEAD = r"^ {0,3}(?:(?:[-*+]|\d+[.)])[ \t]+)?LIVE-ACCEPT[ \t]+"
LIVE_ACCEPT = re.compile(
    _LIVE_LEAD + r"(?P<date>\d{4}-\d{2}-\d{2})[ \t]+owner[ \t]+"
    r"head=(?P<head>[0-9a-f]{40}|[0-9a-f]{64})[ \t]+shots=(?P<shots>@[0-9a-f]{7,64}(?:,@[0-9a-f]{7,64})*)"
    r'[ \t]*:[ \t]*(?:"(?P<w1>[^"]*\w[^"]*)"|“(?P<w2>[^”]*\w[^”]*)”|„(?P<w3>[^“”]*\w[^“”]*)[“”])[ \t]*$'
)


@dataclass(frozen=True)
class LiveAcceptance:
    counts: bool
    line: str | None = None
    commit: str | None = None
    reasons: tuple[str, ...] = ()


def _live_fields(line: str) -> tuple[str, str, list[str], str]:
    match = LIVE_ACCEPT.fullmatch(line)
    if match is None or any(c in line for c in ("\r", "\n")):
        raise ValueError("use the LIVE-ACCEPT grammar with quoted owner words")
    date, head, shots = match.group("date", "head", "shots")
    _dt.date.fromisoformat(date)
    words = next(match[k] for k in ("w1", "w2", "w3") if match[k] is not None)
    if not _reasoned(words):
        raise ValueError("quote the owner's words (three word characters, no placeholder)")
    return date, head, shots[1:].split(",@"), words


def live_acceptance_line(date: str, head: str, shots: list[str], words: str) -> str:
    """Format the one plan record the live session commits directly on head."""
    identifiers = [shot.removeprefix("@") for shot in shots]
    quoted = f'“{words}”' if '"' in words else f'"{words}"'
    line = f"- LIVE-ACCEPT {date} owner head={head} shots=@{',@'.join(identifiers)}: {quoted}"
    if len(line.splitlines()) != 1 or _live_fields(line) != (date, head, identifiers, words):
        raise ValueError("the LIVE-ACCEPT fields do not round-trip")
    return line


def live_acceptance_on(root: Path, ref: str) -> bool:
    import testing_config

    return (testing_config.config_at(root, ref) or {}).get("ui_live_acceptance") is True


def _entry(root: Path, tree: str, rel: str) -> tuple[str, str, str] | None:
    return next((row for row in tree_entries(root, tree, f":(literal){rel}", recursive=False)
                 if row[2] == rel), None)


def _plan_blob(root: Path, tree: str, rel: str) -> str | None:
    entry = _entry(root, tree, rel)
    if entry is None:
        return None
    if entry[0] not in REGULAR_MODES:
        raise GitFailed(f"{rel} at {tree} is not a regular plan")
    return _must(_git(root, "cat-file", "blob", entry[1]), f"{rel} at {tree}").decode("utf-8", "replace")


def _plan_ancestry(root: Path, base: str, tip: str, plan_rel: str):
    """Walk the plan backwards, following renames separately against each parent."""
    import check_review

    base = _commit_id(root, base, "plan history base")
    tip = _commit_id(root, tip, "plan history tip")
    history = _must(_git(root, "rev-list", "--topo-order", "--parents", "--end-of-options", f"{base}..{tip}"),
                    "plan history")
    tracked = {tip: {plan_rel}}

    @cache
    def text(commit: str, rel: str) -> str | None:
        return _plan_blob(root, commit, rel)

    for row in history.decode().splitlines():
        commit, *parents = row.split()
        for rel in sorted(tracked.get(commit, ())):
            now = text(commit, rel)
            previous = []
            for parent in parents:
                src = rel
                before = text(parent, src)
                if now is not None and before is None:
                    mode, renamed_from = check_review.plan_moves(root, parent, commit).get(rel, ("", None))
                    if mode.startswith("R") and renamed_from:
                        src = renamed_from
                        before = text(parent, src)
                tracked.setdefault(parent, set()).add(src)
                previous.append((parent, src, before))
            yield commit, rel, now, previous


def _adding_commit(root: Path, base: str, tip: str, plan_rel: str,
                   line: str) -> tuple[str, str, list[str]] | None:
    """Find the earliest introduction of a visible line in the plan's ancestry."""
    original = None
    for commit, rel, now, previous in _plan_ancestry(root, base, tip, plan_rel):
        inherited = any(before is not None and line in _readable(before).splitlines()
                        for _, _, before in previous)
        if now is not None and not inherited and line in _readable(now).splitlines():
            original = commit, rel, [parent for parent, _, _ in previous]
    return original


def _insert_only(root: Path, parent: str, commit: str, path: str, line: str) -> bool:
    if _changed_exact(root, parent, commit) != [(path, False)]:
        return False
    before, after = _entry(root, parent, path), _entry(root, commit, path)
    if before is None or after is None or before[0] != after[0]:
        return False
    patch = _must(_git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "-U0",
                       parent, commit, "--", f":(literal){path}"), "acceptance patch")
    added: list[str] = []
    in_hunk = False
    for row in patch.decode("utf-8", "replace").splitlines():
        if row.startswith("@@"):
            in_hunk = True
        elif in_hunk and row.startswith("-"):
            return False
        elif in_hunk and row.startswith("+"):
            added.append(row[1:])
    extra = [row for row in added if row.strip() and row != line]
    return added.count(line) == 1 and extra in ([], ["## Decisions"])


def live_acceptance(root: Path, plan_rel: str, reviewed: str, *, base: str) -> LiveAcceptance:
    """Bind the plan's record to its own commit, fresh after blobs and reviewed UI."""
    import check_review
    from process_git import fork_point, path_matches

    line = commit = None

    def refuse(reason: str) -> LiveAcceptance:
        return LiveAcceptance(False, line, commit, (reason,))

    try:
        if not check_review._judged_plan_path(plan_rel):
            return refuse("the record must stand in the work's plan")
        reviewed = _commit_id(root, reviewed, "reviewed head")
        base = _commit_id(root, base, "review fork point")
        # The range comparison maps an archive back to where the plan stood at base.
        _, src = check_review.plan_moves(root, base, reviewed).get(plan_rel, ("M", plan_rel))
        lines = added_lines(root, base, reviewed, [(plan_rel, src)])
        line = next((ln for ln in reversed(lines) if LIVE_ACCEPT.fullmatch(ln)), None)
        if line is None:
            line = next((ln for ln in reversed(lines) if re.match(_LIVE_LEAD, ln)), None)
        if line is None:
            return refuse("no LIVE-ACCEPT line added in the work's plan")
        if not live_acceptance_on(root, base):
            return refuse("ui_live_acceptance is not on at the fork point")
        _, head, shots, _ = _live_fields(line)
        origin = _adding_commit(root, base, reviewed, plan_rel, line)
        if origin is None:
            return refuse("no adding commit in the reviewed range")
        commit, path, parents = origin
        if len(parents) != 1 or not _insert_only(root, parents[0], commit, path, line):
            return refuse("the record needs its own commit inserting only the acceptance line")
        parent_reason = "head= must be the record commit's parent on the reviewed fork"
        if head != parents[0]:
            return refuse(parent_reason)
        original = base
        moved = not check_review._is_ancestor(root, base, head)
        if moved:
            integration = check_review.integration_ref(root, reviewed)
            if integration is None:
                return refuse(parent_reason)
            integration_tip = _commit_id(root, integration, "integration tip")
            # Use one pinned integration tip to verify the current fork and recover the original.
            if fork_point(root, integration_tip, reviewed) != base:
                return refuse(parent_reason)
            original = fork_point(root, integration_tip, head)
            if original in (base, head) or fork_point(root, base, head) != original:
                return refuse(parent_reason)
            if not live_acceptance_on(root, original):
                return refuse("ui_live_acceptance was not on at the original fork point")
            policy = [_entry(root, fork, CONFIG) for fork in (original, base)]
            if any(entry is None or entry[0] not in REGULAR_MODES for entry in policy):
                return refuse("live acceptance requires a regular committed policy at both fork points")
            old_policy, new_policy = (_must(_git(root, "show", f"{fork}:{CONFIG}"), f"{CONFIG} at {fork}")
                                      for fork in (original, base))
            if old_policy != new_policy:
                return refuse("live acceptance policy changed between fork points")

        changed_paths = _changed_exact(root, head, reviewed)
        for changed, reference in changed_paths:
            if reference:
                return refuse(f"the record is stale because `{changed}` changed since head=")

        dirs = [f"{EVIDENCE_DIR}/{slug}" for slug in plan_slugs(plan_rel)]
        fresh = {sha for _, sha, _ in tree_entries(root, base, None)}
        pairs = judged_pairs(root, reviewed, dirs, fresh, _void_blobs(root, [base, reviewed]))
        expected = _expected(pairs)
        head_entries = tree_entries(root, head, None if moved else EVIDENCE_DIR)
        at_head = {p: (mode, sha) for mode, sha, p in head_entries}
        after = {pair.after_path for pair in pairs}
        if moved:
            original_blobs = {sha for _, sha, _ in tree_entries(root, original, None)}
            original_pairs = judged_pairs(root, head, dirs, original_blobs, _void_blobs(root, [original, head]),
                                          head_entries)
            missing = next((p.after_path for p in original_pairs if p.after_path not in after), None)
            if missing is not None:
                return refuse(f"the record is stale because the judged after blob at `{missing}` "
                              "is no longer judged")
        covered = set()
        for ident in shots:
            matches = [pair for pair in expected if pair[1].startswith(ident)]
            if not matches:
                replaced = next((p.after_path for p in pairs if p.after_path in at_head
                                 and at_head[p.after_path][1].startswith(ident)), None)
                if replaced is not None:
                    return refuse(f"the record is stale because the judged after blob at `{replaced}` changed")
            if len(matches) != 1 or matches[0] in covered:
                return refuse("shots must match exactly one judged pair each")
            covered.add(matches[0])
        if covered != set(expected):
            return refuse("shots must cover every judged pair")
        if any(at_head.get(p.after_path, (None, None))[0] not in REGULAR_MODES
               or at_head[p.after_path][1] != p.after_blob for p in pairs):
            return refuse("the record is stale or incomplete because the judged after blobs did not stand at head=")
        # A declaration on one side cannot disable the fallback on another.
        policy_trees = list(dict.fromkeys((original, base, head, reviewed)))
        declared = all(ui_globs_at(root, [tree], committed_only=True)[1] for tree in policy_trees)
        globs, _, _ = ui_globs_at(root, policy_trees)

        def ui_path(rel: str) -> bool:
            return _is_ui_path(globs, rel) or (not declared and not rel.startswith((".process-work/", "docs/")))

        if moved:
            # A reference can conceal matching descendants even when its own name
            # is exempt as an ordinary file. Changed references were refused above.
            prefixes = {glob[:i] for glob in globs for i, char in enumerate(glob) if char == "/"}
            prefixes.update(glob for glob in globs if glob == "**" or glob.endswith(("/", "/**")))
            for mode, _, rel in head_entries:
                if mode not in ("120000", "160000"):
                    continue
                directory, _, name = rel.rpartition("/")
                key = pair_key(name) if directory in dirs else None
                if key is not None and key[0] == "after":
                    return refuse("the record cannot carry across a moved fork "
                                  f"with an after image reference at `{rel}`")
                if ui_path(rel) or any(path_matches(prefix, rel) for prefix in prefixes):
                    return refuse(f"the record cannot carry across a moved fork with a UI reference at `{rel}`")
        for changed, _ in changed_paths:
            exempt = changed in (plan_rel, path) or any(changed.startswith(d + "/") for d in dirs)
            if changed in after or ((moved or not exempt) and ui_path(changed)):
                # The fallback can classify a Spec Kit plan as UI. Allow its verified
                # record insertion when the plan entry is still identical to that commit.
                if (moved and changed == path == plan_rel and changed not in after
                        and _entry(root, reviewed, changed) == _entry(root, commit, changed)):
                    continue
                return refuse(f"the record is stale because `{changed}` changed since head=")
        if moved:
            # Keep veto history hidden by the advanced fork, including deleted reports.
            text = _plan_blob(root, reviewed, plan_rel)
            if text is None:
                raise GitFailed(f"{plan_rel} at {reviewed}")
            vetoes = live_vetoes(root, plan_rel, text, original,
                                reviewed, head, [], pairs, plan_tip=reviewed, checkout_tip=reviewed)
            if vetoes:
                return refuse("; ".join(vetoes))
        return LiveAcceptance(True, line, commit)
    except (GitFailed, check_review.GitReadError, OSError, ValueError) as exc:
        return refuse(f"the record cannot be read ({exc})")


class Pair(NamedTuple):
    """One judged screenshot pair at a tree (`before` is optional: a new screen)."""
    dir: str
    rest: str
    after_path: str
    before_path: str | None
    after_blob: str
    before_blob: str | None


def _reasoned(text: str) -> bool:
    import testing_config  # noqa: PLC0415 — the one reason rule beside the config's `none`

    return testing_config.reasoned(text)


def _readable(text: str) -> str:
    import check_review  # noqa: PLC0415

    return check_review.readable(text or "")


def judged_pairs(root: Path, tree: str, dirs: list[str] | None, base_blobs: set[str], void: set[str],
                 entries: list[tuple[str, str, str]] | None = None) -> list[Pair]:
    """The pairs that owe a usability verdict at `tree`, in `dirs` (None: anywhere under
    reviews/): the AFTER is a regular file, fresh (not in `base_blobs`, the fork point's
    or the leg's base tree) and no known void state; the BEFORE is optional — a void-state one counts as
    absent. Blob-based, no decode: an identical or a pixel-equal pair is
    judged too (`DELTA … none`), and so are shared-blob twins (VOID only for the D8 duty).
    A void-state BEFORE drops only the BEFORE, never the fresh AFTER (code review r1, R3)."""
    entries = tree_entries(root, tree) if entries is None else entries
    out: list[Pair] = []
    for (d, rest), pair in sorted(pairs_at(entries).items()):
        if dirs is not None and d not in dirs:
            continue
        a, b = pair["after"], pair["before"]
        if not a or a[0] not in REGULAR_MODES or a[1] in base_blobs or a[1] in void:
            continue
        b = b if b and b[0] in REGULAR_MODES and b[1] not in void else None  # a void BEFORE is no BEFORE
        out.append(Pair(d, rest, a[2], b[2] if b else None, a[1], b[1] if b else None))
    return out


MANUAL_REVIEW = "review manually with `--work <full stem>`"
SHARED_REPORT_KEY = f"several plans share a report key — {MANUAL_REVIEW}"


def regular_plans(root: Path, tree: str, *, fork: str | None = None,
                  own_rel: str | None = None, archives: str = "changed") -> dict[str, str]:
    """Regular active and Spec Kit plans, changed archives, and the selected plan.

    With no resolvable fork, keep every archive so uncertainty cannot relax the gate.
    Compare committed entries at the same path so new, moved and mode-changed archives
    count, and a failed git read cannot look like an empty diff.
    """
    import check_review

    if fork is None and archives != "all":
        try:
            fork = check_review.merge_base(root, tree)
        except check_review.GitReadError:
            fork = None
    inherited = {entry for entry in tree_entries(root, fork, check_review.PLANS_ACTIVE)
                 if check_review.record_kind(entry[2]) == "plan-archive"} if fork and archives != "all" else set()
    entries = [entry for home in (check_review.PLANS_ACTIVE, check_review.SPECS_DIR)
               for entry in tree_entries(root, tree, home)
               if entry[0] in REGULAR_MODES and not Path(entry[2]).name.startswith(check_review.DESIGN_DOC_PREFIX)
               and check_review.record_kind(entry[2]) in (*check_review.PLAN_KINDS, "plan-archive")
               and (entry not in inherited or entry[2] == own_rel)]
    texts = blobs(root, [sha for _, sha, _ in entries], strict=True)
    if any(sha not in texts for _, sha, _ in entries):
        raise GitFailed(f"the plan blobs at {tree}")
    return {rel: texts[sha].decode("utf-8", "replace") for _, sha, rel in entries}


def plans_naming(plans: dict[str, str], dirs: set[str]) -> set[str]:
    return {rel for rel in plans if any(f"{EVIDENCE_DIR}/{slug}" in dirs for slug in plan_slugs(rel))}


def plans_in_range(root: Path, fork: str, head: str) -> dict[str, str]:
    """Plans the reviewed range touches or whose issues its commits claim."""
    import check_review

    touched = check_review.paths_in_flight(root, head, base=fork, strict=True, no_renames=True)
    claimed = check_review.issue_refs_in_range(root, head, base=fork, strict=True)
    if touched is None or claimed is None:
        raise GitFailed(f"the paths or issue claims of {fork}..{head}")
    specs = {"/".join(p.split("/")[:2]) for p in touched if p.startswith("specs/") and p.count("/") >= 2}
    return {rel: text for rel, text in regular_plans(root, head, archives="all").items()
            if rel in touched or rel.rpartition("/")[0] in specs
            or claimed & check_review._plan_issue_numbers(_readable(text))}


def shared_plan_keys(rel: str, plans: dict[str, str]) -> list[str]:
    """Other plans whose work ids or report keys overlap this plan at the same tree."""
    import check_review as review

    def keys(path: str, text: str) -> set:
        ids = review._plan_work_ids(review.plan_stem(path), review._unfenced(text), include_dedated=True)
        slugs, issues = review.plan_report_keys(path, text)
        return {review.work_key(i) for i in ids} | set(slugs) | set(issues)

    own = keys(rel, plans[rel])
    return [path for path, text in plans.items() if path != rel and own & keys(path, text)]


def foreign_pairs(root: Path, tree: str, own_dirs: list[str], base_blobs: set[str], void: set[str],
                  entries: list[tuple[str, str, str]], *, own_rel: str | None = None,
                  plans: dict[str, str] | None = None) -> list[Pair]:
    """Judged pairs of other plans, when the own plan has unshared report keys."""
    try:
        plans = regular_plans(root, tree, own_rel=own_rel) if plans is None else plans
    except GitFailed:
        return []
    dirs = {rel: {f"{EVIDENCE_DIR}/{slug}" for slug in plan_slugs(rel)} for rel in plans}
    if own_rel is None:
        owners = [rel for rel, prefixes in dirs.items() if prefixes == set(own_dirs)]
        own_rel = owners[0] if len(owners) == 1 else None
    if own_rel not in plans or shared_plan_keys(own_rel, plans):
        return []
    foreign = set().union(*(prefixes for rel, prefixes in dirs.items() if rel != own_rel))
    return judged_pairs(root, tree, sorted(foreign - set(own_dirs)), base_blobs, void, entries)


def _foreign_hits(pairs, rest: str, ident: str) -> list[Pair]:
    return [p for p in pairs if p.rest == rest and p.after_blob.startswith(ident)]


def has_unbound_shots(text: str, pairs: list[Pair]) -> bool:
    """Whether a SCREEN or DELTA reference lacks a judged pair at this head."""
    for _, line in _block_lines(text):
        if m := _SHOT.match(line):
            if not _foreign_hits(pairs, m.group("rest").strip(), m.group("id").lower()):
                return True
    return False


def foreign_named(text: str, pairs: list[Pair], elsewhere) -> set[str]:
    """Directories named by accepted foreign lines, after matching own pairs first."""
    named: set[str] = set()
    for _, line in _block_lines(text):
        if m := _SHOT.match(line):
            rest, ident = m.group("rest").strip(), m.group("id").lower()
            if not _foreign_hits(pairs, rest, ident):
                named.update(p.dir for p in _foreign_hits(elsewhere, rest, ident))
    return named


def _expected(pairs: list[Pair]) -> list[tuple[str, str]]:
    """The judged keys `(rest, after_blob)`, once each (a pair in the slug and the stem
    directory is one screen)."""
    return list(dict.fromkeys((p.rest, p.after_blob) for p in pairs))


def _block_lines(text: str) -> list[tuple[int, str]]:
    """(index, line without its list marker and emphasis lead) of every judging line."""
    out = []
    for i, raw in enumerate(_readable(text).splitlines()):
        line = _LINE_LEAD.sub("", raw, count=1)
        if _UX.match(line) or _SHOT_ANY.match(line) or _VERDICT.match(line):
            out.append((i, line))
    return out


def carries_block(text: str) -> bool:
    """Does the report hold any judging line (`UX <key>:`, `SCREEN … @<hex>:`,
    `DELTA … @<hex>:`, `Usability:`)? Such a report must then be valid in full."""
    return bool(_block_lines(text))


def report_verdict(text: str) -> str | None:
    """The report's verdict (`usable`, `limited`, `not usable`) or None."""
    for _i, line in _block_lines(text):
        m = _VERDICT.match(line)
        v = _VERDICT_VALUE.match(m.group("rest").strip()) if m else None
        if v:
            return re.sub(r"\s+", " ", v.group("val").lower())
    return None


def report_ids(text: str) -> list[str]:
    """The `@<id>` of every SCREEN/DELTA line of a report."""
    return [m.group("id").lower() for _i, line in _block_lines(text) if (m := _SHOT.match(line))]


def usability_problems(text: str, pairs: list[Pair], *, limited_ok: bool = False,
                       elsewhere=()) -> list[str]:
    """Why one report's judging block does not stand for `pairs` ([] when it does): the
    six `UX` keys once each with a reason, a SCREEN line above a DELTA line for each judged
    `(rest, AFTER blob)` and none for another, exactly one `Usability:` line that agrees
    with the keys — and `limited` (unless `limited_ok`) or `not usable` blocks."""
    out: list[str] = []
    ux: dict[str, list[tuple[str, str]]] = {}
    verdicts: list[tuple[str, str]] = []
    shots: dict[tuple[str, str], list[tuple[str, int, str]]] = {}
    expected = _expected(pairs)
    for i, line in _block_lines(text):
        if m := _UX.match(line):
            key = m.group("key").lower()
            if key not in UX_KEYS:
                out.append(f"`UX {m.group('key')}:` is no key — the keys are {', '.join(UX_KEYS)}")
                continue
            v = _UX_VALUE.match(m.group("rest").strip())
            if v is None:
                out.append(f"`UX {key}:` must read `UX {key}: ok|issue|n/a — <reason>`")
                continue
            if not _reasoned(v.group("reason")):
                out.append(f"`UX {key}:` has no reason (three word characters, no placeholder)")
            ux.setdefault(key, []).append((v.group("val").lower(), v.group("reason")))
        elif m := _VERDICT.match(line):
            v = _VERDICT_VALUE.match(m.group("rest").strip())
            if v is None:
                out.append("`Usability:` must read `Usability: usable|limited|not usable — <reasons>`")
                verdicts.append(("", ""))
                continue
            if not _reasoned(v.group("reason")):
                out.append("`Usability:` has no reason (three word characters, no placeholder)")
            verdicts.append((re.sub(r"\s+", " ", v.group("val").lower()), v.group("reason")))
        elif m := _SHOT.match(line):
            kind, rest, ident = m.group("kind").upper(), m.group("rest").strip(), m.group("id").lower()
            hit = [k for k in expected if k[0] == rest and k[1].startswith(ident)]
            if not hit:
                if _foreign_hits(elsewhere, rest, ident):
                    continue
                old = next((p for p in elsewhere if p.rest == rest), None)
                if old:
                    out.append(f"`{kind} {rest} @{ident}:` names `{old.dir}`'s screen at an older render — "
                               "another work re-rendered since this report: a new review round")
                    continue
                out.append(f"`{kind} {rest} @{ident}:` names no judged pair — the AFTER at the tip "
                           f"is another image, or the pair is not judged here")
                continue
            if not _reasoned(m.group("reason")):
                out.append(f"`{kind} {rest} @{ident}:` has no reason")
            shots.setdefault(hit[0], []).append((kind, i, m.group("reason")))
    for key in UX_KEYS:
        got = ux.get(key, [])
        if not got:
            out.append(f"`UX {key}: ok|issue|n/a — <reason>` is missing ({UX_MEANING[key]})")
        elif len(got) > 1:
            out.append(f"`UX {key}:` appears {len(got)} times — once per report")
    if not verdicts:
        out.append("`Usability: usable|limited|not usable — <reasons>` is missing")
    elif len(verdicts) > 1:
        out.append(f"`Usability:` appears {len(verdicts)} times — one verdict per report")
    for rest, blob in expected:
        lines = shots.get((rest, blob), [])
        screens = [i for k, i, _r in lines if k == "SCREEN"]
        deltas = [i for k, i, _r in lines if k == "DELTA"]
        want = f"`SCREEN {rest} @{blob[:7]}:` above `DELTA {rest} @{blob[:7]}:`"
        if len(screens) != 1 or len(deltas) != 1:
            out.append(f"{want}, once each, is missing or repeated for the judged pair `{rest}`")
        elif screens[0] > deltas[0]:
            out.append(f"{want}: the whole screen comes before the delta")
    if len(verdicts) == 1 and verdicts[0][0]:
        verdict = verdicts[0][0]
        issues = sorted(k for k, got in ux.items() if any(v == "issue" for v, _r in got))
        if verdict == "usable" and issues:
            out.append(f"`Usability: usable` beside `UX … issue` ({', '.join(issues)}) — malformed: "
                       f"a screen with an issue is `limited` or `not usable`")
        if verdict == "not usable":
            out.append("`Usability: not usable` — the screen blocks until it is fixed")
        elif verdict == "limited" and not limited_ok:
            out.append("`Usability: limited` blocks — fix it, or the steward accepts the limit with "
                       "`DECISION <date> steward: usability-limited work=<id> after=<id7>,… — <reasons>`")
    return out


def steward_line_ok(line: str, pairs: list[Pair], work_ids: set | None) -> bool:
    """Is `line` a steward's (or owner's) `usability-limited` decision that covers every
    judged AFTER of `pairs` — `work=` one of `work_ids` (None: a Tier 0–1 commit line, no
    `work=` wanted), each `after=` token 7–40 hex, a reason?"""
    import check_review  # noqa: PLC0415

    m = _STEWARD.match(line)
    if m is None:
        return False
    rest = m.group("rest").strip()
    tokens: dict[str, str] = {}
    words = rest.split()
    n = 0
    for w in words:
        t = _TOKEN.match(w)
        if t is None:
            break
        tokens[t.group("key")] = t.group("val")
        n += 1
    reason = re.sub(r"^(?:—|–|-|:)[ \t]*", "", " ".join(words[n:]))
    if not _reasoned(reason) or "after" not in tokens:
        return False
    if work_ids is not None:
        work = tokens.get("work", "").rstrip(".,;:")
        if not work or check_review.work_key(work) not in {check_review.work_key(w) for w in work_ids}:
            return False
    prefixes = tokens["after"].split(",")
    if not prefixes or any(not re.fullmatch(r"[0-9a-f]{7,40}", p) for p in prefixes):
        return False
    expected = _expected(pairs)
    return bool(expected) and all(any(blob.startswith(p) for p in prefixes) for _r, blob in expected)


def added_lines(root: Path, frm: str, to: str, paths: list[tuple[str, str | None]]) -> list[str]:
    """The lines present in each path at `to` and absent from the same path at `frm` —
    `paths` is `[(path at to, path at frm or None)]` (an archive move compares the source).
    Blob novelty is not enough: a shared daily journal shard carries old lines too."""
    out: list[str] = []
    for rel, src in paths:
        now = _show(root, to, rel)
        if now is None:
            continue
        old = _show(root, frm, src) if src else None
        before = set(old.splitlines()) if old else set()
        out += [ln for ln in _readable(now).splitlines() if ln not in before]
    return out


def _plan_keys(root: Path, plan_rel: str, text: str, tip: str):
    """(slugs, issues, siblings, work ids) of a plan as the report readers take them —
    siblings are the slugs of the other plans at `tip` sharing one of its issues (#345)."""
    import check_review  # noqa: PLC0415

    slugs, issues = check_review.plan_report_keys(plan_rel, text)
    ids = check_review._plan_work_ids(check_review.plan_stem(plan_rel), check_review._unfenced(text),
                                      include_dedated=True)
    siblings: list[str] = []
    if issues:
        plans = check_review.record_texts(root, check_review.PLAN_KINDS + ("plan-archive",), ref=tip)
        if plans is None:
            raise GitFailed(f"the plans at {tip}")
        for rel, other in plans:
            if rel == plan_rel:
                continue
            s, i = check_review.plan_report_keys(rel, other)
            if set(i) & set(issues):
                siblings += [x for x in s if x not in slugs]
    return slugs, issues, tuple(dict.fromkeys(siblings)), ids


def plan_reports(root: Path, plan_rel: str, text: str, fresh_against: set[str], tip: str,
                 extra=()) -> list[tuple[str, str]]:
    """(path, text) of the plan's code-review reports at `tip` that are new against
    `fresh_against` (the blob ids of the fork point's or the leg's base tree): regular
    `.md` files under reviews/, this work's (`report_matches_work`, siblings passed), not
    `phase: plan`; plus `extra` (attest's riding reports, by their paths)."""
    import check_review  # noqa: PLC0415

    slugs, issues, siblings, _ids = _plan_keys(root, plan_rel, text, tip)
    found: dict[str, str] = {}
    entries = [e for e in tree_entries(root, tip, check_review.REVIEW_REPORTS)
               if e[2].endswith(".md") and not e[2].endswith(".bundle.md")
               and e[0] in REGULAR_MODES and e[1] not in fresh_against]
    data = blobs(root, [sha for _m, sha, _p in entries], strict=True)
    candidates = [(p, data.get(sha, b"").decode("utf-8", "replace")) for _m, sha, p in entries]
    candidates += [(p, t) for p, t in extra
                   if p.endswith(".md") and not p.endswith(".bundle.md")
                   and _blob_id(t.encode("utf-8")) not in fresh_against]
    for rel, body in candidates:
        if not check_review.report_matches_work(rel, body, slugs, issues, siblings):
            continue
        if any(v.lower() == "plan" for v in check_review.report_header(body).get("phase", [])):
            continue
        found[rel] = body
    return sorted(found.items())


def _blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _round_of(text: str) -> int | None:
    import check_review  # noqa: PLC0415

    vals = check_review.report_header(text).get("round", [])
    if len(vals) != 1 or not (vals[0].isascii() and vals[0].isdigit()) or int(vals[0]) < 1:
        return None
    return int(vals[0])


def _verdict_lines(text: str):
    """Scan both raw report text and the comment-free forms used by the verdict reader."""
    import check_review

    candidates = dict.fromkeys((*text.splitlines(), *check_review.uncommented(text).splitlines(),
                               *_readable(text).splitlines()))
    for raw in candidates:
        line = raw
        while True:
            unwrapped = _VETO_LEAD.sub("", _LINE_LEAD.sub("", line, count=1), count=1)
            if unwrapped == line:
                break
            line = unwrapped
        if match := _VERDICT.match(line):
            value = _VERDICT_VALUE.match(match.group("rest").strip())
            verdict = report_verdict(line) if value else None
            yield raw, verdict, bool(value and _reasoned(value.group("reason")))


def _report_history(root: Path, fork: str, *tips: str) -> list[tuple[str, str]]:
    """Full report blobs for paths in the range, including merge results and deleted paths."""
    revs = [f"^{fork}^{{commit}}", *(f"{tip}^{{commit}}" for tip in dict.fromkeys(tips))]
    history = _must(_git(root, "log", "-m", "--full-history", "--no-renames", "--no-show-signature",
                         "--no-abbrev", "--format=",
                         "--raw", "-z", "--end-of-options", *revs, "--", EVIDENCE_DIR),
                    "review report history")
    fields = history.decode("utf-8", "surrogateescape").split("\0")
    entries = {}
    for meta, path in zip(fields[::2], fields[1::2]):
        parts = meta.split()
        if len(parts) != 5:
            raise GitFailed("malformed history of review reports")
        _, mode, _, sha, _ = parts
        if mode in REGULAR_MODES and path.endswith(".md") and not path.endswith(".bundle.md"):
            entries[path, sha] = None
    data = blobs(root, [sha for _, sha in entries], strict=True)
    if any(sha not in data for _, sha in entries):
        raise GitFailed("historical review report blobs")
    return [(path, data[sha].decode("utf-8", "replace")) for path, sha in entries]


def _plan_versions(root: Path, fork: str, plan_tip: str, rel: str,
                   later: str) -> set[tuple[str, str]]:
    """Collect versions starting at the tree that holds the plan at `rel`."""
    import check_review

    fork = _commit_id(root, fork, "plan version fork")
    plan_tip = _commit_id(root, plan_tip, "plan version tip")
    later = _commit_id(root, later, "later plan version tip")
    tracked: dict[str, set[str]] = {}
    versions: set[tuple[str, str]] = set()

    def remember(commit: str, path: str, body: str | None) -> None:
        if body is not None:
            versions.add((path, body))
            tracked.setdefault(commit, set()).add(path)

    for commit, path, body, previous in _plan_ancestry(root, fork, plan_tip, rel):
        remember(commit, path, body)
        for parent, source, before in previous:
            remember(parent, source, before)

    if later != plan_tip:
        # The checkout or pushed tip may have renamed or edited the plan after
        # review or on a divergent leg. Start from the ancestors already identified.
        history = _must(_git(root, "rev-list", "--topo-order", "--reverse", "--parents", "--end-of-options",
                             f"{fork}..{later}"), "later plan history")
        for row in history.decode().splitlines():
            commit, *parents = row.split()
            for parent in parents:
                paths = tracked.get(parent, set())
                missing = set()
                for path in paths - tracked.get(commit, set()):
                    body = _plan_blob(root, commit, path)
                    if body is None:
                        missing.add(path)
                    else:
                        remember(commit, path, body)
                if missing:
                    for dest, (kind, source) in check_review.plan_moves(root, parent, commit).items():
                        if kind.startswith("R") and source in missing:
                            remember(commit, dest, _plan_blob(root, commit, dest))
    return versions


def live_vetoes(root: Path, plan_rel: str, text: str, fork: str, tip: str, history_tip: str,
                riding: list[tuple[str, str]], pairs: list[Pair], *, pass_bound: bool = False,
                checkout_tip: str | None = None, plan_tip: str | None = None) -> list[str]:
    import check_review

    slugs, issues, at_tip, ids = _plan_keys(root, plan_rel, text, tip)
    plan_tip = plan_tip or history_tip
    later = checkout_tip or history_tip
    veto_slugs, veto_issues = set(slugs), set(issues)
    veto_keys = {check_review.work_key(work) for work in ids}
    for path, body in _plan_versions(root, fork, plan_tip, plan_rel, later):
        old_slugs, old_issues = check_review.plan_report_keys(path, body)
        veto_slugs.update(old_slugs)
        veto_issues.update(old_issues)
        old_ids = check_review._plan_work_ids(check_review.plan_stem(path), check_review._unfenced(body),
                                              include_dedated=True)
        veto_keys.update(map(check_review.work_key, old_ids))
    sibling_slugs = set(at_tip)
    for ref in dict.fromkeys((plan_tip, later)):
        if ref != tip:
            _, _, at_ref, _ = _plan_keys(root, plan_rel, text, ref)
            sibling_slugs.update(at_ref)
    siblings = sorted(sibling_slugs - veto_slugs)
    issue_numbers = {number for _, number in veto_issues}
    decision_tip = history_tip if pass_bound else tip
    limited_ok = any(steward_line_ok(line, pairs, ids) for line in
                     added_lines(root, fork, decision_tip, steward_paths(root, plan_rel, fork, decision_tip)))
    base_reports = {sha for mode, sha, path in tree_entries(root, fork)
                    if mode in REGULAR_MODES and path.endswith(".md")}
    historic = _report_history(root, fork, history_tip, later)
    clearing_reports = set(plan_reports(root, plan_rel, text, base_reports, tip, () if pass_bound else riding))
    vetoes: list[tuple[int | None, str]] = []
    riding_set = set(riding)
    usable_round = 0
    for path, body in dict.fromkeys([*historic, *riding]):
        header = check_review.report_header(body)
        is_riding = (path, body) in riding_set
        # A specific work slug in this version wins over a filename from another
        # phase. Shared issue headers still use the normal sibling attribution.
        works = header.get("work", [])
        phase_siblings = [] if veto_slugs.intersection(works) else siblings
        if not is_riding:
            if any(phase.lower() == "plan" for phase in header.get("phase", [])):
                continue
            if not check_review.report_matches_work(path, body, veto_slugs, veto_issues, phase_siblings):
                if veto_keys.isdisjoint(map(check_review.work_key, works)) or (
                    phase_siblings and check_review._names_sibling(
                        path, header, list(veto_slugs), phase_siblings, issue_numbers)
                ):
                    continue
        rnd = _round_of(body)
        lines = list(_verdict_lines(body))
        blocked = [raw for raw, verdict, reason in lines
                   if not (reason and (verdict == "usable" or (verdict == "limited" and limited_ok)))]
        vetoes += [(rnd, f"`{path}` has a usability veto (`{raw.strip()}`)") for raw in blocked]
        if ((path, body) in clearing_reports
                and rnd is not None and lines
                and all(verdict == "usable" and reason for _, verdict, reason in lines)
                and carries_block(body) and not usability_problems(body, pairs)):
            usable_round = max(usable_round, rnd)
    return list(dict.fromkeys(problem for rnd, problem in vetoes if rnd is None or rnd >= usable_round))


def _report_entries(root: Path, rel: str, text: str, fresh: set[str],
                    tip: str) -> dict[str, tuple[str, str, str]]:
    reports = {path for path, _ in plan_reports(root, rel, text, fresh, tip)}
    return {entry[2]: entry for entry in tree_entries(root, tip) if entry[2] in reports}


def _live_leg(root: Path, rel: str, text: str, tier: int, pairs: list[Pair], commits: _Commits,
              globs: list[str]) -> tuple[LiveAcceptance, str | None, str | None, dict]:
    """Find the work's clearing pass and freeze the reports and pixels at that pass."""
    import check_review
    from attest_evidence import _pass_commits

    if "LIVE-ACCEPT" not in text:
        return LiveAcceptance(False), None, None, {}
    side, resolved = commits._side or (commits.to, set())
    base = _must(_git(root, "merge-base", "--end-of-options", commits.frm, side),
                 "review fork point").decode().strip()
    live = live_acceptance(root, rel, side, base=base)

    def refuse(reason: str):
        return replace(live, counts=False, reasons=(reason,)), None, None, {}

    if not live.counts:
        return live, None, None, {}
    if not live_acceptance_on(root, commits.frm):
        return refuse("ui_live_acceptance is off on the integration side")
    after = {pair.after_path for pair in pairs}
    if any(p in after or _is_ui_path(globs, p) for p in resolved):
        return refuse("the record is stale because the train merge changed UI or after images")
    _, _, _, ids = _plan_keys(root, rel, text, side)
    keys = {check_review.work_key(w) for w in ids}
    records = check_review.range_records(root, base, side).added
    clearing = check_review.clearing_passes(root, check_review.valid_passes(root, records, side), tier, base)
    clearing = [r for r in clearing if check_review.work_key(r["work"]) in keys and int(r["tier"]) >= min(tier, 3)]
    if not clearing:
        return refuse("the record must precede the work's clearing REVIEW pass")
    history = _must(_git(root, "rev-list", "--full-history", "--topo-order", "--end-of-options", f"{base}..{side}",
                         "--", check_review.JOURNAL_DIR), "clearing REVIEW history")
    anchors = []
    for sha, fields, _ in _pass_commits(root, history.decode().splitlines(), keys, all_passes=True):
        if fields not in clearing:
            continue
        parents = _must(_git(root, "rev-list", "--parents", "-n", "1", "--end-of-options", sha),
                        "clearing REVIEW commit parents").decode().split()[1:]
        # _pass_commits compares with the first parent. A merge can carry an
        # existing pass from another parent and replace its report at the same time.
        if any(fields in check_review.range_records(root, base, p).added for p in parents[1:]):
            continue
        anchors.append((sha, fields))
    latest = max(anchors, key=lambda anchor: int(anchor[1]["round"]), default=None)
    if latest is None:
        return refuse("cannot find the commit of the work's clearing REVIEW pass")
    passed, fields = latest
    reviewed = fields.get("head")
    if (not reviewed or not live.commit or not check_review._is_ancestor(root, live.commit, reviewed)
            or not check_review._is_ancestor(root, reviewed, passed)):
        return refuse("the record must precede the work's clearing REVIEW pass and be at its reviewed head")
    fresh = {sha for _, sha, _ in tree_entries(root, base)}
    reports = plan_reports(root, rel, text, fresh, passed)
    if max((_round_of(body) or 0 for _, body in reports), default=0) != int(fields["round"]):
        return refuse("the clearing REVIEW pass must have the work's report for its round")
    tracked = {p: entry for entry in tree_entries(root, passed) if (p := entry[2]) in after}
    if any(pair.after_path not in tracked or tracked[pair.after_path][1] != pair.after_blob for pair in pairs):
        return refuse("the judged after blobs changed since the clearing REVIEW pass")
    pass_reports = _report_entries(root, rel, text, fresh, passed)
    if _report_entries(root, rel, text, fresh, commits.to) != pass_reports:
        return refuse("the work's reports changed since the clearing REVIEW pass")
    return live, passed, base, tracked | pass_reports


def steward_paths(root: Path, plan_rel: str, frm: str, tip: str) -> list[tuple[str, str | None]]:
    """Where a steward's `usability-limited` line counts: the plan at `tip` (an archive move
    compares its source at `frm`, `plan_moves`) and the journal shards."""
    import check_review  # noqa: PLC0415

    src: str | None = plan_rel
    moves = check_review.plan_moves(root, frm, tip)
    if plan_rel in moves:
        status, where = moves[plan_rel]
        src = None if status == "A" else (where or plan_rel)
    shards = [(p, p) for m, _s, p in tree_entries(root, tip, check_review.JOURNAL_DIR)
              if p.endswith(".md") and m in REGULAR_MODES]
    return [(plan_rel, src), *shards]


def decisive(root: Path, plan_rel: str, fork: str, tip: str, extra=(), *, pairs: list[Pair],
             fresh_against: set[str] | None = None, plan_text: str | None = None,
             elsewhere=(), live: LiveAcceptance | None = None,
             history_tip: str | None = None, checkout_tip: str | None = None) -> tuple[list[str], list[str]]:
    """(the deciding reports' texts, problems) of a plan with judged `pairs` — the one owner
    for attest and the D8 arm. The plan's reports at `tip` new against `fork` (`plan_reports`,
    plus `extra`) each carry one positive `round:`; the highest round decides. Within it a
    report whose `@<id>` lines all name AFTER blobs no longer judged is superseded (a
    re-render). At least one other report of that round carries a block, every block
    stands (`usability_problems`), and their verdicts agree. A steward's dated
    `usability-limited` line, added in `fork..tip` to the plan or a journal shard and
    covering every judged AFTER, lets `limited` pass."""
    if fresh_against is None:
        fresh_against = {sha for _m, sha, _p in tree_entries(root, fork, None)}
    text = plan_text if plan_text is not None else _show(root, tip, plan_rel)
    if text is None:
        raise GitFailed(f"{plan_rel} at {tip}")
    if live and live.counts:
        return [], live_vetoes(root, plan_rel, text, fork, tip, history_tip or tip, list(extra), pairs,
                               checkout_tip=checkout_tip)
    texts, problems = _report_verdict(root, plan_rel, fork, tip, extra, pairs, fresh_against, text, elsewhere)
    if problems and live and live.line:
        problems.append(f"the `LIVE-ACCEPT` line in `{plan_rel}` does not count: {'; '.join(live.reasons)}")
    return texts, problems


def _report_verdict(root, plan_rel, fork, tip, extra, pairs, fresh_against, text,
                    elsewhere) -> tuple[list[str], list[str]]:
    reports = plan_reports(root, plan_rel, text, fresh_against, tip, extra)
    problems: list[str] = []
    rounds: list[tuple[int, str, str]] = []
    for rel, body in reports:
        r = _round_of(body)
        if r is None:
            problems.append(f"`{rel}` has no single positive `round:` header — the usability verdict "
                            f"is read from the newest round, so every report of the work names its round")
            continue
        rounds.append((r, rel, body))
    if problems:
        return [], problems
    if not rounds:
        return [], ["no review report new in this range carries the usability verdict (`UX …`, "
                    "`SCREEN`/`DELTA`, `Usability:`) for the judged screenshots"]
    top = max(r for r, _p, _b in rounds)
    current = {blob for _rest, blob in _expected(pairs)}
    live: list[tuple[str, str]] = []
    for r, rel, body in rounds:
        if r != top:
            continue
        ids = report_ids(body)
        if ids and not any(b.startswith(i) for i in ids for b in current):
            continue  # superseded by a re-render in the same round
        if carries_block(body):
            live.append((rel, body))
    if not live:
        return [], [f"no report of round {top} (the newest) carries the usability verdict for the judged "
                    f"screenshots — a newer round without a verdict does not fall back on an older one"]
    import check_review  # noqa: PLC0415

    ids = check_review._plan_work_ids(check_review.plan_stem(plan_rel), check_review._unfenced(text),
                                      include_dedated=True)
    lines = added_lines(root, fork, tip, steward_paths(root, plan_rel, fork, tip))
    limited_ok = any(steward_line_ok(ln, pairs, ids) for ln in lines)
    verdicts = set()
    for rel, body in live:
        problems += [f"`{rel}`: {p}" for p in usability_problems(body, pairs, limited_ok=limited_ok, elsewhere=elsewhere)]
        verdicts.add(report_verdict(body))
    if len(verdicts) > 1:
        problems.append(f"the reports of round {top} disagree on the verdict "
                        f"({', '.join(sorted(str(v) for v in verdicts))}) — one verdict per round")
    return [body for _rel, body in live], problems


# --- the stress fixture (the manifest the screenshot harness writes) ------------------

def manifest_problem(data, cfg: dict) -> str | None:
    """Why a decoded `ui-fixture.json` does not meet the declared floors (None: it does) —
    the one validator of the gate and the CLI."""
    if not isinstance(data, dict):
        return "the manifest is not one JSON object"
    if data.get("synthetic") is not True:
        return "`synthetic` is not `true` — stress screenshots use synthetic data only"
    entries, longest = data.get("entries"), data.get("longest")
    if type(entries) is not int or type(longest) is not int:
        return "`entries` and `longest` must be integers"
    if not isinstance(data.get("empty"), bool):
        return "`empty` must be true or false"
    if entries < cfg.get("min_entries", 1):
        return f"{entries} entries, below the floor of {cfg.get('min_entries')}"
    if longest < cfg.get("min_longest", 1):
        return f"the longest name has {longest} characters, below the floor of {cfg.get('min_longest')}"
    return None


def fixture_problem(entry: tuple[str, str, str] | None, data: bytes | None, cfg: dict) -> str | None:
    """Why the manifest tree entry (mode, sha, path) with its blob `data` does not stand."""
    if entry is None:
        return f"no `{FIXTURE_FILE}` (run `ui_evidence.py fixture --dir <dir>` before capturing)"
    if entry[0] not in REGULAR_MODES:
        return f"`{FIXTURE_FILE}` is not a regular file"
    try:
        decoded = json.loads((data or b"").decode("utf-8"))
    except ValueError:
        return f"`{FIXTURE_FILE}` does not parse"
    problem = manifest_problem(decoded, cfg)
    return f"`{FIXTURE_FILE}`: {problem}" if problem else None


def _raw_fixture(root: Path, tree: str) -> dict | None:
    """`ui_fixture` of a config at `tree` that is JSON but fails `parse()`: a dict keeps the
    generator armed (valid floors count, `min_entries` defaults to 20, no `min_longest`
    reads 1), a reasoned `none` string counts as none; anything else None."""
    import testing_config  # noqa: PLC0415

    raw = _git(root, "show", f"{tree}:{CONFIG}")
    try:
        data = json.loads(raw.decode("utf-8")) if raw is not None else None
    except ValueError:
        return None
    fx = data.get("ui_fixture") if isinstance(data, dict) else None
    if isinstance(fx, dict):
        def floor(key, default):
            v = fx.get(key, default)
            return v if type(v) is int and v >= 1 else default
        return {"generator": fx.get("generator") if isinstance(fx.get("generator"), list) else ["?"],
                "min_longest": floor("min_longest", 1),
                "min_entries": floor("min_entries", testing_config.DEFAULT_FIXTURE_ENTRIES)}
    if isinstance(fx, str):
        try:
            return testing_config._ui_fixture(fx)
        except testing_config.ConfigError:
            return None
    return None


def combine_fixtures(found: list[dict]) -> dict | None:
    """The strictest of the declared `ui_fixture` values: a generator anywhere beats `none`,
    the floors are the maximum over the sources (a branch cannot lower them)."""
    gens = [f for f in found if "generator" in f]
    if gens:
        return {"generator": gens[-1]["generator"],
                "min_longest": max(f["min_longest"] for f in gens),
                "min_entries": max(f["min_entries"] for f in gens),
                "timeout": max(f.get("timeout", 300.0) for f in gens)}
    nones = [f for f in found if "none" in f]
    return nones[-1] if nones else None


# --- the fixture helper ---------------------------------------------------------------

def _fixture_dir(root: Path, arg: str) -> Path | str:
    """The validated manifest directory, or why it is refused: lexically and resolved
    strictly inside `<root>/.process-work/reviews/` (not that directory itself), and no
    path component from the root down to it a symlink. Nothing is touched before this."""
    reviews = root / EVIDENCE_DIR
    p = Path(arg)
    lexical = Path(os.path.normpath(p if p.is_absolute() else root / p))
    if lexical == reviews or not lexical.is_relative_to(reviews):
        return f"--dir must name a story directory inside {EVIDENCE_DIR}/ (got {arg})"
    cur = root
    for part in lexical.relative_to(root).parts:
        cur = cur / part
        if cur.is_symlink():
            return f"--dir: {cur.relative_to(root)} is a symlink — refused"
    resolved = lexical.resolve()
    if resolved == reviews.resolve() or not resolved.is_relative_to(reviews.resolve()):
        return f"--dir resolves outside {EVIDENCE_DIR}/ — refused"
    return lexical


def _run_generator(argv: list[str], root: Path, timeout: float) -> tuple[bytes | None, int | None, str]:
    """(stdout, return code, why) of one generator run in its own process group: stdout
    read bounded (64 KiB + 1) with a deadline; on a timeout or an overflow the whole group
    is killed (a grandchild must not outlive the run)."""
    import selectors  # noqa: PLC0415
    import signal  # noqa: PLC0415
    import time  # noqa: PLC0415

    try:
        proc = subprocess.Popen(argv, cwd=root, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                start_new_session=True)
    except OSError as exc:
        return None, None, f"the generator does not start: {exc}"
    deadline = time.monotonic() + timeout
    buf = bytearray()
    why = ""
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ)
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                why = f"the generator timed out after {timeout:g} s"
                break
            if not sel.select(left):
                continue
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                break
            buf += chunk
            if len(buf) > FIXTURE_MAX_OUT:
                why = "the generator printed more than 64 KiB — one JSON object is expected"
                break
        if not why:
            try:
                proc.wait(max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                why = f"the generator timed out after {timeout:g} s"
    finally:
        sel.close()
        if why or proc.poll() is None:  # an interrupt leaves no generator behind
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                pass
        proc.stdout.close()
    return (None if why else bytes(buf)), proc.returncode, why


def fixture_cli(root: Path, arg: str) -> int:
    """`fixture --dir D`: validate D, remove its old manifest, run the declared generator
    (its timeout, its own process group), check its one JSON object against the floors
    (`manifest_problem`), then write `D/ui-fixture.json` atomically. Exit 1 on any
    violation, and then no manifest stays behind."""
    d = _fixture_dir(root, arg)
    if isinstance(d, str):
        print(f"ui_evidence fixture: {d}", file=sys.stderr)
        return 1
    for name in (FIXTURE_FILE, FIXTURE_FILE + ".partial"):
        try:
            (d / name).unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            print(f"ui_evidence fixture: cannot remove {name}: {exc}", file=sys.stderr)
            return 1
    try:
        cfg = ui_fixture_at(root, ["HEAD"] if _git(root, "rev-parse", "--verify", "HEAD") else [])
    except ValueError as exc:
        print(f"ui_evidence fixture: cannot read {CONFIG}: {exc}", file=sys.stderr)
        return 1
    if cfg is None or "generator" not in cfg:
        print(f"ui_evidence fixture: no stress-data generator declared (`ui_fixture` in {CONFIG}"
              + (f" says none — {cfg['none']}" if cfg else "") + ")", file=sys.stderr)
        return 1
    out, code, why = _run_generator(cfg["generator"], root, cfg.get("timeout", 300.0))
    if why:
        print(f"ui_evidence fixture: {why}", file=sys.stderr)
        return 1
    if code != 0:
        print(f"ui_evidence fixture: the generator exited {code}", file=sys.stderr)
        return 1
    text = out.decode("utf-8", "replace").strip()
    try:
        data, end = json.JSONDecoder().raw_decode(text)
    except ValueError:
        data, end = None, 0
    if data is None or text[end:].strip():
        print("ui_evidence fixture: the generator must print exactly one JSON object", file=sys.stderr)
        return 1
    problem = manifest_problem(data, cfg)
    if problem:
        print(f"ui_evidence fixture: {problem}", file=sys.stderr)
        return 1
    manifest = {**data, "generator": cfg["generator"], "generated_at": _now(), "story": d.name}
    d.mkdir(parents=True, exist_ok=True)
    partial = d / (FIXTURE_FILE + ".partial")
    partial.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(partial, d / FIXTURE_FILE)
    print(f"stress fixture: {d.relative_to(root) / FIXTURE_FILE} — {data['entries']} entries, "
          f"longest {data['longest']} characters")
    return 0


# --- CLI ------------------------------------------------------------------------------

def _worktree_branches(root: Path) -> list[str]:
    out = _git(root, "worktree", "list", "--porcelain") or b""
    found = [ln[len("branch refs/heads/"):] for ln in out.decode("utf-8", "replace").splitlines()
             if ln.startswith("branch refs/heads/")]
    ref = integration_ref(root)
    return [b for b in found if b not in (ref, ref.split("/", 1)[-1])]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="UI evidence: the D8 gate and the owner's daily line")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="D8 for this branch (findings are hard here)")
    c.add_argument("--base")
    fx = sub.add_parser("fixture", help="run the declared stress-data generator, write <dir>/ui-fixture.json")
    fx.add_argument("--dir", required=True, help=".process-work/reviews/<story>/")
    t = sub.add_parser("today", help="one line for the owner, at most once a day")
    t.add_argument("--mark", action="store_true", help="remember that the line was sent")
    t.add_argument("--url")
    ap.add_argument("--root", default=".")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    if a.cmd == "fixture":
        return fixture_cli(root, a.dir)
    if a.cmd == "today":
        ref = integration_ref(root)
        if live_acceptance_on(root, ref):
            if a.mark and a.url is not None:
                t.error("--mark cannot be combined with --url when live acceptance is enabled")
            try:
                return _live_today(root, ref, a.url or "", mark=a.mark)
            except (GitFailed, OSError) as exc:
                print(f"ui evidence: {exc}", file=sys.stderr)
                return 1
        url = a.url if a.url is not None else "http://127.0.0.1:8765/"
        line = today_line(root, _worktree_branches(root), url)
        if line:
            if sys.stdout is None:  # no stdout at all: print() would drop the line silently
                return 1
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
            if a.mark:  # only once the line is out: a failed print leaves it untold (U4)
                mark_told(root)
        return 0
    if a.base:
        findings, notes = d8_findings(root, a.base)
    else:
        findings, notes = gate(root)
    try:
        import check_review  # noqa: PLC0415
        base = a.base or check_review.merge_base(root)
        trees = [t for t in (base, "HEAD") if t]
        globs, declared, more = ui_globs_at(root, trees)
        notes += [n for n in more if n not in notes]  # r5: `gate()` says nothing on main
        fixture = ui_fixture_at(root, trees) if globs else None
    except Exception as exc:  # noqa: BLE001
        print(f"D8: cannot read what is UI — {exc}")
        return 1
    print(f"D8: armed ({len(globs)} globs)" if globs else
          "D8: no UI in this repository" if declared else "D8 unarmed: no UI declared")
    if globs:
        print(f"stress fixture: {fixture['generator']}" if fixture and "generator" in fixture else
              f"stress fixture: none — {fixture['none']}" if fixture else
              "stress fixture undeclared (recommended: `ui_fixture` in docs/process/testing.local.json — "
              "a synthetic-data generator, or `\"none — <reason>\"`)")
    for n in notes:
        print(f"note: {n}")
    for f in findings:
        print(f"FAILED: {f}")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
