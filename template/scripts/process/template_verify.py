#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["PyYAML>=6"]
# ///
"""Compute template provenance; no saved report grants a review exemption.

The integration baseline chooses the trusted source. Both release renders
must match: losing an old project customization is a project delta too.
Git blobs, executable bits and symlink targets are compared, not decoded text.
"""
from __future__ import annotations

import argparse
import copy
import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path, PureWindowsPath

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from process_git import fork_point, git_environment  # noqa: E402
from template_update import ANSWERS, OWNED_FILE, answers, is_owned, owned_patterns, render as template_render, template_source  # noqa: E402


def render(src: str, ref: str, data: dict[str, str], dst: Path) -> bool:
    return template_render(src, ref, data, dst, trusted=False)


ACK = '.process-work/template-update-ack.json'
PIN = re.compile(r'(?:v?\d+\.\d+\.\d+(?:[-+][\w.-]+)?|[0-9a-f]{40})\Z')


def git(root: Path, *args: str) -> bytes:
    r = subprocess.run(['git', '-C', str(root), *args], capture_output=True,
                       timeout=60, env=git_environment())
    if r.returncode:
        raise ValueError(r.stderr.decode(errors='replace').strip())
    return r.stdout


def _source(src: str) -> str:
    template_source(src)  # never an option to git: refused before any clone
    if src.startswith('gh:'):
        return 'https://github.com/' + src[3:].removesuffix('.git') + '.git'
    return src


def _offline(src: str, ref: str) -> ValueError:
    return ValueError(f'template source {src} at {ref}: unreachable or offline '
                      '— verification fails closed')


_CLONES: dict[str, Path] = {}
_TEMP: list[tempfile.TemporaryDirectory] = []


def _clone(src: str, ref: str) -> Path:
    """One bare clone per source and process; it serves tags and release notes."""
    if src not in _CLONES:
        if not _TEMP:
            _TEMP.append(tempfile.TemporaryDirectory(prefix='template-verify-'))
        dst = Path(_TEMP[0].name) / str(len(_CLONES))
        for extra in (['--filter=blob:none'], []):  # a server may refuse the filter
            shutil.rmtree(dst, ignore_errors=True)
            r = subprocess.run(['git', 'clone', '--quiet', '--bare', *extra, '--', _source(src),
                                str(dst)], capture_output=True, timeout=120,
                               env=git_environment())
            if not r.returncode:
                break
        else:
            raise _offline(src, ref)
        _CLONES[src] = dst
    return _CLONES[src]


def _bare(clone: Path) -> list[str]:
    """A git command on the shared bare clone. `--git-dir` names it explicitly:
    `-C <bare>` relies on repository discovery, which `safe.bareRepository=explicit`
    (a hardening default on some hosts) refuses."""
    return ['git', f'--git-dir={clone}']


def _has(clone: Path, rev: str) -> str | None:
    r = subprocess.run([*_bare(clone), 'rev-parse', '--verify', '--quiet',
                        rev + '^{commit}'], capture_output=True, text=True,
                       timeout=60, env=git_environment())
    return None if r.returncode else r.stdout.strip()


def _fetched(src: str, ref: str, rev: str) -> str:
    """Resolve `rev` in the shared clone; refresh it once when it is missing."""
    clone = _clone(src, ref)
    found = _has(clone, rev)
    if found is None:
        r = subprocess.run([*_bare(clone), 'fetch', '--quiet', '--tags', '--force',
                            'origin', '+refs/heads/*:refs/heads/*'], capture_output=True,
                           timeout=120, env=git_environment())
        if r.returncode:
            raise _offline(src, ref)
        found = _has(clone, rev)
    if found is None:
        raise ValueError(f'template source {src}: release {ref} not found')
    return found


@functools.lru_cache(maxsize=64)
def _release(src: str, ref: str) -> str:
    if not PIN.fullmatch(ref):
        raise ValueError('release must be a version tag or a full Git SHA (not HEAD)')
    if re.fullmatch('[0-9a-f]{40}', ref):
        return ref
    return _fetched(src, ref, f'refs/tags/{ref}')  # annotated tag: its peeled commit


def _entry(root: Path, ref: str, rel: str) -> tuple[str, bytes] | None:
    raw = git(root, '--literal-pathspecs', 'ls-tree', '-z', ref, '--', rel)
    if not raw:
        return None
    mode, kind, oid = raw.split(b'\t', 1)[0].split()
    if kind != b'blob':
        raise ValueError(f'{rel}: unsupported Git object ({kind.decode()})')
    return mode.decode(), git(root, 'cat-file', 'blob', oid.decode())


def _file(root: Path, rel: str) -> tuple[str, bytes] | None:
    # Read rel with both path flavours: a drive or root component (`\x`,
    # `C:x`, `C:/x`) leaves the root on Windows even where POSIX sees a name.
    win = PureWindowsPath(rel)
    if (Path(rel).is_absolute() or win.drive or win.root
            or '..' in Path(rel).parts or '..' in win.parts):
        raise ValueError(f'{rel}: path leaves the root')
    p = root / rel
    # Lexical containment, independent of the component checks above.
    norm, top = Path(os.path.normpath(p)), Path(os.path.normpath(root))
    if norm == top or not norm.is_relative_to(top):
        raise ValueError(f'{rel}: path leaves the root')
    # A parent symlink below root could read outside the render/project; never
    # follow it. Ancestors of root (macOS /var, a symlinked temp) are the host's.
    if any(parent.is_symlink() for parent in p.parents if parent.is_relative_to(root)):
        raise ValueError(f'{rel}: symlink parent')
    if p.is_symlink():
        return '120000', os.fsencode(os.readlink(p))
    if not p.exists():
        return None
    if not p.is_file():
        raise ValueError(f'{rel}: not a regular file')
    return ('100755' if p.stat().st_mode & 0o111 else '100644'), p.read_bytes()


def _reserved(rel: str, owned: list[str]) -> bool:
    parts = Path(rel).parts
    return (any('.local.' in part for part in parts)
            or any(part.lower() in {'tests', 'test', 'hooks', '.githooks', '.hooks'}
                   for part in parts)
            or Path(rel).name.lower() in {'makefile', 'gnumakefile', 'justfile'}
            or rel in {OWNED_FILE, '.pre-commit-config.yaml', '.pre-commit-config.yml'}
            or is_owned(rel, owned))


def _enforcement(rel: str) -> bool:
    # Helpers and configuration can change enforcement transitively too.
    return (rel.startswith('scripts/process/')
            or rel.startswith('.github/workflows/')
            or rel in {'.process-gates.yml', '.process-gates.yaml',
                       'docs/process/kernel.md', 'docs/process/mandatory-rules.md',
                       'docs/process/risk-tiers.md'})


def _verify(root: Path, base: str, tip: str, *, worktree: bool = False,
            reads: set[str] | None = None) -> dict:
    result = dict(base=base, head=tip, update=False, identical=[], project_delta=[],
                  migration=False, errors=[], release_notes='')
    try:
        before = _entry(root, base, ANSWERS)
        after = _file(root, ANSWERS) if worktree else _entry(root, tip, ANSWERS)
        if before is None or before == after:
            return result
        result['update'] = True
        if after is None:
            raise ValueError('recorded template answers were deleted; no provenance')
        try:
            import yaml
        except ImportError:
            raise ValueError('PyYAML required: uv run --script scripts/process/template_verify.py')
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            old_answers, new_answers = d / 'old-answers', d / 'new-answers'
            old_answers.mkdir()
            new_answers.mkdir()
            (old_answers / ANSWERS).write_bytes(before[1])
            (new_answers / ANSWERS).write_bytes(after[1])
            try:
                old_record, new_record = yaml.safe_load(before[1]), yaml.safe_load(after[1])
            except yaml.YAMLError as exc:
                raise ValueError(f'invalid recorded answers: {exc}') from exc
            if not all(isinstance(record, dict) and
                       all(isinstance(record.get(key), str) for key in ('_commit', '_src_path'))
                       for record in (old_record, new_record)):
                raise ValueError('recorded answers must be a mapping with string source and pin')
            src, old_ref, old_data = answers(old_answers, migrate=False)
            new_src, new_ref, new_data = answers(new_answers, migrate=False)
            if old_ref == new_ref:
                result['update'] = False
                return result
            result['update'] = True
            if not src or not old_ref or not new_ref or src != new_src:
                raise ValueError('template source changed or release metadata is missing')
            template_source(src)  # before any clone or render reads it
            old_sha, new_sha = _release(src, old_ref), _release(src, new_ref)
            result.update(old_release=old_sha, new_release=new_sha)
            old, new = d / 'old', d / 'new'
            if not render(src, old_sha, old_data, old) or not render(src, new_sha, new_data, new):
                raise ValueError('release re-render failed; no exemption')
            changed = set(os.fsdecode(p) for p in git(root, 'diff', '--name-only',
                                                     '--no-renames', '-z', base, tip).split(b'\0') if p)
            rendered_paths = {p.relative_to(folder).as_posix()
                              for folder in (old, new) for p in folder.rglob('*')
                              if p.is_file() or p.is_symlink()}
            # A pin bump that fails to apply a changed template file is a
            # project delta, even when that file is absent from git diff.
            changed |= {rel for rel in rendered_paths if _file(old, rel) != _file(new, rel)}
            if worktree:
                changed |= {os.fsdecode(p) for p in git(root, 'diff', '--name-only', '-z',
                                                        tip).split(b'\0') if p}
                changed |= {os.fsdecode(p) for p in git(root, 'ls-files', '--others',
                                                        '--exclude-standard', '-z').split(b'\0') if p}
            owned = owned_patterns(root)
            # the new release's tree entry per path (mode, blob id), for the armed tier floor
            # only (`verify(released=True)`): a gate path whose entry at the pushed tip equals it
            # is released code (#275); `verify` drops the map for every other caller
            released: dict[str, list[str]] = {}
            fmt = _object_format(root)
            if fmt:
                result['released'] = released
            old_owned = _entry(root, base, OWNED_FILE)
            if old_owned:
                owned += [ln.strip() for ln in old_owned[1].decode().splitlines()
                          if ln.strip() and not ln.lstrip().startswith('#')]
            for rel in sorted(changed):
                # the prefixes mirror check_review's record homes; review reports
                # land after the reviewed head, so counting them as project delta
                # made an update's own review unseen and its ack stale (#272)
                if rel.startswith('.process-work/') and (rel == ACK or
                        rel.startswith(('.process-work/journal/', '.process-work/plans/',
                                        '.process-work/state/', '.process-work/reviews/'))):
                    continue  # existing review bookkeeping, not template evidence
                actual_old = _entry(root, base, rel)
                if reads is not None:
                    reads.add(rel)  # the memo re-reads it (verify)
                actual_new = _file(root, rel) if worktree else _entry(root, tip, rel)
                old_render, new_render = _file(old, rel), _file(new, rel)
                exact = (actual_old == old_render and actual_new == new_render
                         and (old_render is not None or new_render is not None)
                         and not _reserved(rel, owned))
                if rel == ANSWERS:
                    exact = ({k: v for k, v in old_record.items() if k != '_commit'} ==
                             {k: v for k, v in new_record.items() if k != '_commit'}
                             and not is_owned(rel, owned))
                result['identical' if exact else 'project_delta'].append(rel)
                if fmt and rel == ANSWERS and exact and after is not None:
                    released[rel] = [after[0], _blob_id(fmt, after[1])]
                elif fmt and rel != ANSWERS and new_render is not None and not _reserved(rel, owned):
                    released[rel] = [new_render[0], _blob_id(fmt, new_render[1])]
                # Gate code exactly as released was reviewed and refuted upstream, and the
                # owner acknowledges its behavior notes; only the project's own change to
                # it migrates enforcement here (downstream, every release made every
                # update a Tier 3 review of code no project line had touched).
                # A project that drops its own change back to the exact new release
                # migrates nothing (owner, v2.117 T6): the tip is the released code,
                # reviewed upstream; the path stays project delta, so a Tier 2 review of
                # the update range still covers it. Only with a concrete successor, the
                # answers unchanged (one render cannot show an answer left this file
                # alone) and no owned or reserved path.
                reverted = (new_render is not None and actual_new == new_render
                            and actual_old != old_render and not _reserved(rel, owned)
                            and {k: v for k, v in old_record.items() if k != '_commit'} ==
                            {k: v for k, v in new_record.items() if k != '_commit'})
                if _enforcement(rel) and not exact and not reverted and (
                        old_render != new_render or actual_old != actual_new):
                    result['migration'] = True
            # Acknowledgment is attested, like reviewer identity; file coverage is computed.
            ack_raw = _file(root, ACK) if worktree else _entry(root, tip, ACK)
            ack = json.loads(ack_raw[1]) if ack_raw else {}
            result['ack_expired'] = _ack_problem(root, ack, base, new_sha, result) if ack else ''
            result['acknowledged'] = bool(ack) and not result['ack_expired']
            # Releases' behavior notes travel in the report even when the render has
            # no changelog. Read them from the shared clone at the pinned commits.
            notes = _clone(src, new_ref)
            _fetched(src, old_ref, old_sha)
            _fetched(src, new_ref, new_sha)
            # Compare the actual pinned changelog blobs. This also handles this
            # template's bold version entries and chronological/mixed ordering,
            # and never sends an entire historical changelog into the review.
            diff = subprocess.run(
                [*_bare(notes), 'diff', '--no-ext-diff', '--no-textconv', '--no-color',
                 '--unified=0', old_sha, new_sha, '--', 'CHANGELOG.md'],
                capture_output=True, timeout=60, env=git_environment())
            if diff.returncode:
                raise ValueError(diff.stderr.decode(errors='replace').strip())
            result['release_notes'] = diff.stdout.decode('utf-8')
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        result['errors'].append(str(exc))
        result['identical'] = []  # any failure withdraws every exemption
        result.pop('released', None)
    return result


def _object_format(root: Path) -> str:
    """`sha1` or `sha256`; '' when git cannot tell (the floor then exempts nothing)."""
    try:
        fmt = git(root, 'rev-parse', '--show-object-format').decode().strip()
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return ''
    return fmt if fmt in ('sha1', 'sha256') else ''


def _blob_id(fmt: str, data: bytes) -> str:
    """The id git gives `data` as a blob in object format `fmt`."""
    return hashlib.new(fmt, b'blob %d\0' % len(data) + data).hexdigest()


_FULL_SHA = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')


def update_seen(root: Path, head: str, tip: str, update: dict) -> bool:
    """Did a review at `head` see the update as `tip` carries it — the answers, the owned
    list and every project-delta path the same? A review of other work, or one taken
    before the update was applied, saw none of it; with a project delta that drops a
    template change the tip's content check alone cannot tell (refute v2.75-N,
    blocker). Release-exact paths need no review, so applying one after the review
    keeps it (refute round 2); the ack is written after the review. A git failure is
    "not seen"."""
    paths = {ANSWERS, OWNED_FILE, *update.get('project_delta', ())}
    if not head:
        return False
    try:
        moved = {os.fsdecode(p) for p in git(root, 'diff', '--name-only', '--no-renames', '-z',
                                              head, tip).split(b'\0') if p}
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return False
    return not (moved & paths)


def update_paths(update: dict) -> set[str]:
    """What an update's acknowledgment and review are about: the recorded answers, the
    ack, the owned list and every path the update touches (#262). A main commit that
    changes none of them leaves the update as the owner and the reviewer saw it."""
    return {ANSWERS, ACK, OWNED_FILE, *update.get('identical', ()), *update.get('project_delta', ())}


def fingerprint(update: dict) -> dict:
    """The classification an ack acknowledges — compared, never trusted: the gate
    recomputes every value, so a matching fingerprint is the update the owner saw."""
    return dict(old_release=update.get('old_release'), identical=sorted(update.get('identical', ())),
                project_delta=sorted(update.get('project_delta', ())),
                migration=bool(update.get('migration')))


def carried_base(root: Path, old_base: str, base: str, paths: set[str]) -> str | None:
    """None when an ack or review taken at `old_base` still speaks for the update at
    `base`, else why not (#262): `old_base` is `base` or an ancestor of it, and main's
    commits between them change none of `paths`. Renames count at both names
    (`--no-renames`); every git failure is a reason, never a pass."""
    if old_base == base:
        return None
    if not old_base:
        return 'no base recorded'
    if not _FULL_SHA.fullmatch(old_base):
        # a name (`main`, `<sha>~0`) floats with the repository: it would compare the
        # fork point with itself and see nothing move (refute v2.75-N)
        return f'base {old_base[:60]!r} is no full commit id'
    known = subprocess.run(['git', '-C', str(root), 'cat-file', '-e', old_base + '^{commit}'],
                           capture_output=True, timeout=60, env=git_environment())
    if known.returncode:
        return f'base {old_base[:12]} is not in this clone (shallow?) — fetch it, or acknowledge again'
    anc = subprocess.run(['git', '-C', str(root), 'merge-base', '--is-ancestor', old_base, base],
                         capture_output=True, timeout=60, env=git_environment())
    if anc.returncode == 1:
        return f'base {old_base[:12]} is not an ancestor of the fork point {base[:12]}'
    if anc.returncode:
        return f'git cannot tell whether {old_base[:12]} precedes {base[:12]}'
    try:
        moved = {os.fsdecode(p) for p in git(root, 'diff', '--name-only', '--no-renames', '-z',
                                              old_base, base).split(b'\0') if p}
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        return f'git cannot list main between {old_base[:12]} and {base[:12]}: {exc}'
    hit = sorted(moved & paths)
    if hit:
        return f'main changed {hit[0]} since {old_base[:12]}' + (f' (+{len(hit) - 1} more)' if len(hit) > 1 else '')
    return None


def _ack_problem(root: Path, ack: dict, base: str, new_sha: str, update: dict) -> str:
    """Why the recorded ack does not acknowledge this update ('' when it does)."""
    if not (isinstance(ack.get('owner'), str) and ack['owner'].strip()):
        return 'the ack names no owner'
    if ack.get('release') != new_sha:
        return f'the ack is for release {str(ack.get("release"))[:12]}, not {new_sha[:12]}'
    if ack.get('base') == base:
        return ''
    recorded = ack.get('fingerprint')
    if not isinstance(recorded, dict):
        return (f'the ack was given at base {str(ack.get("base"))[:12]}, not the fork point '
                f'{base[:12]}, and records no fingerprint to carry it — acknowledge again')
    now = fingerprint(update)
    if not all(isinstance(recorded.get(k), list) and all(isinstance(x, str) for x in recorded[k])
               for k in ('identical', 'project_delta')):
        return 'the ack\'s fingerprint is malformed — acknowledge again'
    if recorded != now:
        was = set(recorded.get('identical', [])) | set(recorded.get('project_delta', []))
        cur = set(now['identical']) | set(now['project_delta'])
        delta = ' '.join([*(f'+{p}' for p in sorted(cur - was)), *(f'-{p}' for p in sorted(was - cur))])
        return 'fingerprint differs' + (f': {delta}' if delta else ' (release or migration)') + ' — acknowledge again'
    return carried_base(root, str(ack.get('base') or ''), base, update_paths(update)) or ''


@functools.lru_cache(maxsize=16)
def _committed(root: str, base: str, tip: str) -> dict:
    # Only immutable Git objects are cached, only for this invocation. A report
    # in the project (or Git's common dir) is never an authority.
    return _verify(Path(root), base, tip)


_WORKTREE: dict[tuple, tuple[frozenset, str, dict]] = {}


def _digest(root: Path, rels) -> str:
    digest = hashlib.sha256()
    for rel in sorted(rels):
        try:
            entry = _file(root, rel)
        except (ValueError, OSError) as exc:
            entry = ('error', str(exc).encode())
        digest.update(rel.encode() + b'\0' + repr(entry).encode() + b'\0')
    return digest.hexdigest()


def _worktree_key(root: Path, base: str, tip: str) -> tuple:
    # Content, not names: any edit to a dirty, untracked or bookkeeping file
    # changes the key. The memo lives for this process only.
    dirty = {os.fsdecode(p) for p in git(root, 'diff', '--name-only', '-z', tip).split(b'\0') if p}
    dirty |= {os.fsdecode(p) for p in git(root, 'ls-files', '--others', '--exclude-standard',
                                          '-z').split(b'\0') if p}
    return str(root), base, tip, _digest(root, dirty | {ANSWERS, ACK, OWNED_FILE})


def verify(root: Path, base: str, tip: str = 'HEAD', *, worktree: bool = False,
           released: bool = False) -> dict:
    """The update `tip` carries over the fork point with `base`. `released` (the armed tier
    floor only) keeps the `released` map: path -> [mode, blob id] of the new release's
    entry; without it the result is the base's, key for key."""
    result = _verify_any(root, base, tip, worktree=worktree)
    if not released:
        result.pop('released', None)
    return result


def _verify_any(root: Path, base: str, tip: str, *, worktree: bool) -> dict:
    root = root.resolve()
    base_sha = git(root, 'rev-parse', '--verify', base + '^{commit}').decode().strip()
    tip_sha = git(root, 'rev-parse', '--verify', tip + '^{commit}').decode().strip()
    # The baseline is the fork point, whichever integration ref the caller
    # names, and the ref's later commits are no delta. REVIEW and ack name it;
    # an older one carries while main left the update alone (`carried_base`, #262).
    # Callers pass the ref, not a pre-picked SHA: a SHA already in tip's
    # history has one merge base with it, and a criss-cross would hide.
    base_sha = fork_point(root, base_sha, tip_sha)
    if worktree:
        key = _worktree_key(root, base_sha, tip_sha)
        # every file _verify read from disk is read again: an ignored file
        # that is also a rendered path is in no dirty set (refutation)
        hit = _WORKTREE.get(key)
        if hit is None or _digest(root, hit[0]) != hit[1]:
            reads: set[str] = set()
            result = _verify(root, base_sha, tip_sha, worktree=True, reads=reads)
            hit = _WORKTREE[key] = (frozenset(reads), _digest(root, reads), result)
        return copy.deepcopy(hit[2])
    return copy.deepcopy(_committed(str(root), base_sha, tip_sha))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', nargs='?', default='.')
    parser.add_argument('--base', required=True, help='integration baseline before the update')
    parser.add_argument('--ack', metavar='OWNER', help='record acknowledgment of the behavior notes')
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        report = verify(root, args.base, worktree=True)
        if args.ack and report['update'] and not report['errors']:
            # the fingerprint comes from the committed update, as the gate will see it —
            # a stray untracked file in this worktree must not end up in it (#262)
            committed = verify(root, args.base)
            ack = dict(base=report['base'], release=report['new_release'], owner=args.ack)
            if not committed['errors'] and committed['update'] and committed['base'] == report['base']:
                ack['fingerprint'] = fingerprint(committed)
            else:
                print('template-verify: no fingerprint — commit the update first; this ack '
                      'holds only at this exact base', file=sys.stderr)
            p = root / ACK
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(ack, indent=2) + '\n', encoding='utf-8')
            report['acknowledged'] = True
            report['ack_expired'] = ''
        print(json.dumps(report, indent=2))
        return 1 if report['errors'] else 0
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        parser.exit(2, f'template-verify: {exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
