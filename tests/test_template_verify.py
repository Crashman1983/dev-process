"""Real release renders and Git history: template provenance cannot whitewash project code."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / 'template/scripts/process'
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True


def load(name):
    spec = importlib.util.spec_from_file_location('verify_test_' + name, SCRIPTS / (name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def git(root, *args):
    return subprocess.run(['git', *args], cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()


def write(root, rel, body):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding='utf-8')
    return p


def commit(root):
    git(root, 'add', '-A')
    git(root, 'commit', '-qm', 'fixture')
    return git(root, 'rev-parse', 'HEAD')


def init(root):
    root.mkdir(exist_ok=True)
    git(root, 'init', '-q', '-b', 'main')
    git(root, 'config', 'user.name', 'Test')
    git(root, 'config', 'user.email', 't@example.com')


@pytest.fixture
def update(tmp_path):
    source, root = tmp_path / 'source', tmp_path / 'project'
    init(source)
    write(source, 'copier.yml', '_subdirectory: template\nproject_name:\n  default: demo\n')
    write(source, 'template/.copier-answers.yml.jinja', '{{ _copier_answers|to_nice_yaml }}\n')
    write(source, 'template/docs/process/example.md', 'old template\n')
    write(source, 'CHANGELOG.md', '# Changelog\n\n## 1.0.0\n\nInitial release.\n')
    commit(source)
    git(source, 'tag', 'v1.0.0')
    write(source, 'template/docs/process/example.md', 'new template\n')
    write(source, 'CHANGELOG.md', '# Changelog\n\n## 1.1.0\n\nChanged behavior.\n\n## 1.0.0\n\nInitial release.\n')
    new_release = commit(source)
    git(source, 'tag', 'v1.1.0')
    import copier
    copier.run_copy(str(source), str(root), vcs_ref='v1.0.0', defaults=True, quiet=True)
    init(root)
    base = commit(root)
    git(root, 'checkout', '-qb', 'update')
    copier.run_copy(str(source), str(root), vcs_ref='v1.1.0', defaults=True,
                    overwrite=True, quiet=True)
    commit(root)
    verifier = load('template_verify')
    write(root, verifier.ACK, json.dumps(dict(base=base, release=new_release, owner='steward')))
    write(root, '.process-work/plans/update.md',
          '# Update\n\ntier: 2\ntemplate-update: true\n\n## Decisions\n')
    commit(root)
    return root, source, base, verifier


def check(root, monkeypatch):
    monkeypatch.setenv('PROCESS_PUSH_TARGETS', 'refs/heads/main')
    return load('check_review').check(root)


def test_pure_update_needs_no_review_and_lists_behavior_notes(update, monkeypatch):
    root, _, base, verifier = update
    proof = verifier.verify(root, base)
    assert proof['update'] and not proof['errors'], proof
    assert proof['identical'] == ['.copier-answers.yml', 'docs/process/example.md']
    assert proof['project_delta'] == [] and proof['acknowledged']
    assert 'Changed behavior.' in proof['release_notes']
    assert 'Initial release.' not in proof['release_notes']
    hard, _ = check(root, monkeypatch)
    assert hard == [], hard


@pytest.mark.parametrize('rel', ['docs/process/example.md', 'rule.local.md',
                                 'Makefile', '.githooks/pre-push', 'tests/test_app.py'])
def test_hand_edit_or_local_infrastructure_is_delta_and_requires_review(update, monkeypatch, rel):
    root, _, base, verifier = update
    write(root, rel, 'project change\n')
    commit(root)
    proof = verifier.verify(root, base)
    assert rel in proof['project_delta'], proof
    hard, _ = check(root, monkeypatch)
    assert any('tier 2 REVIEW of the update range required' in h for h in hard), hard


def test_matching_new_render_does_not_hide_lost_project_customization(update):
    root, _, base, verifier = update
    git(root, 'checkout', '-qb', 'customized', base)
    write(root, 'docs/process/example.md', 'project duty\n')
    customized = commit(root)
    git(root, 'checkout', 'update', '--', '.copier-answers.yml', 'docs/process/example.md')
    commit(root)
    proof = verifier.verify(root, customized)
    assert 'docs/process/example.md' in proof['project_delta']


def _gate_release(root, source, base, verifier, body='# new enforcement\n'):
    """A release that changes gate code, applied exactly as released and acknowledged."""
    write(source, 'template/scripts/process/check_something.py', body)
    new = commit(source)
    git(source, 'tag', 'v1.2.0')
    import copier
    copier.run_copy(str(source), str(root), vcs_ref='v1.2.0', defaults=True,
                    overwrite=True, quiet=True)
    write(root, verifier.ACK, json.dumps(dict(base=base, release=new, owner='owner')))
    return new


def test_release_identical_gate_code_is_a_pure_update(update, monkeypatch):
    """Downstream every release changed scripts/process/, so every update was an
    enforcement migration and paid a Tier 3 review of code no project line had
    touched. Gate code exactly as released is template provenance like any other
    file: gates, tests and the owner's acknowledgment, no review."""
    root, source, base, verifier = update
    _gate_release(root, source, base, verifier)
    shutil.rmtree(root / '.process-work/plans')
    commit(root)
    proof = verifier.verify(root, base)
    assert not proof['migration'] and 'scripts/process/check_something.py' in proof['identical'], proof
    hard, _ = check(root, monkeypatch)
    assert not any('REVIEW of the update range required' in h for h in hard), hard


def test_project_edit_to_released_gate_code_requires_tier3(update, monkeypatch):
    root, source, base, verifier = update
    _gate_release(root, source, base, verifier)
    write(root, 'scripts/process/check_something.py', '# released, then weakened locally\n')
    commit(root)
    proof = verifier.verify(root, base)
    assert proof['migration'] and 'scripts/process/check_something.py' in proof['project_delta'], proof
    hard, _ = check(root, monkeypatch)
    assert any('tier 3 REVIEW of the update range required' in h for h in hard), hard


def test_forged_report_and_changed_source_never_exempt_code(update, monkeypatch):
    root, _, base, verifier = update
    write(root, 'src/app.py', 'unreviewed = True\n')
    write(root, '.process-work/template-verification.json', '{"identical": ["src/app.py"]}')
    commit(root)
    proof = verifier.verify(root, base)
    assert 'src/app.py' in proof['project_delta']
    hard, _ = check(root, monkeypatch)
    assert any('REVIEW of the update range required' in h for h in hard), hard
    p = root / '.copier-answers.yml'
    p.write_text(p.read_text().replace(str(update[1]), str(root / 'fake')))
    commit(root)
    proof = verifier.verify(root, base)
    assert proof['errors'] and not proof['identical']


def test_missing_render_and_unpinned_head_fail_closed(update, monkeypatch):
    root, source, base, verifier = update
    monkeypatch.setattr(verifier, 'render', lambda *a: False)
    proof = verifier.verify(root, base)
    assert proof['errors'] and not proof['identical']
    p = root / '.copier-answers.yml'
    p.write_text(p.read_text().replace('v1.1.0', 'HEAD'))
    commit(root)
    proof = verifier.verify(root, base)
    assert proof['errors'] and not proof['identical']


def test_mode_change_and_symlink_target_are_project_delta(update):
    root, _, base, verifier = update
    p = root / 'docs/process/example.md'
    p.chmod(0o755)
    commit(root)
    assert 'docs/process/example.md' in verifier.verify(root, base)['project_delta']
    p.unlink()
    p.symlink_to('../../../outside')
    commit(root)
    assert 'docs/process/example.md' in verifier.verify(root, base)['project_delta']


def test_worktree_cli_ack_binds_to_actual_release_and_edit(update):
    root, _, base, verifier = update
    (root / verifier.ACK).unlink()
    write(root, 'docs/process/example.md', 'uncommitted edit\n')
    proof = verifier.verify(root, base, worktree=True)
    assert not proof['acknowledged'] and 'docs/process/example.md' in proof['project_delta']
    cli_dir = root.parent / 'cli'
    shutil.copytree(SCRIPTS, cli_dir, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    r = subprocess.run([sys.executable, str(cli_dir / 'template_update.py'),
                        '--verify', str(root), '--base', base, '--ack', 'owner'],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not (cli_dir / '__pycache__').exists()
    proof = json.loads(r.stdout)
    assert proof['acknowledged'] and 'docs/process/example.md' in proof['project_delta']


def test_deletion_of_handwritten_test_is_delta(update):
    root, _, base, verifier = update
    git(root, 'checkout', '-qb', 'tests', base)
    write(root, 'tests/test_app.py', 'assert True\n')
    base = commit(root)
    git(root, 'checkout', 'update', '--', '.copier-answers.yml', 'docs/process/example.md')
    (root / 'tests/test_app.py').unlink()
    commit(root)
    assert 'tests/test_app.py' in verifier.verify(root, base)['project_delta']


def test_project_delta_clears_with_one_exact_review_and_stales_after_another_edit(update, monkeypatch):
    root, _, base, verifier = update
    write(root, 'src/app.py', 'review_me = True\n')
    head = commit(root)
    write(root, '.process-work/journal/review.md',
          'REVIEW work=update tier=2 reviewer=fresh model=same '
          'independence=bundle,non-implementing verdict=pass round=1 '
          f'base={base} head={head}\n')
    commit(root)
    hard, _ = check(root, monkeypatch)
    assert not hard, hard
    write(root, 'src/app.py', 'late_edit = True\n')
    commit(root)
    hard, _ = check(root, monkeypatch)
    assert any('REVIEW of the update range required' in h for h in hard), hard


def test_pure_update_plan_uses_same_exemption_in_finish_and_train(update, monkeypatch):
    root, _, base, verifier = update
    review = load('check_review')
    text = (root / '.process-work/plans/update.md').read_text()
    assert review.verified_template_plan(root, '.process-work/plans/update.md', text)
    # Finish still runs gates and retains the archive duty.
    write(root, 'scripts/process/gate_runner.py', 'raise SystemExit(0)\n')
    # Test the shared helper on the already verified immutable update, not a
    # hand-written runner as template provenance.
    git(root, 'clean', '-fd')
    finish = load('finish')
    monkeypatch.setattr(finish, 'gate_runner_argv', lambda root: [sys.executable, '-c', 'pass'])
    blockers, tail = finish.check(root)
    assert not blockers, blockers
    assert any('archive' in t for t in tail), tail
    # Train evaluates an un-checked-out passenger using its tree, never HEAD's answers.
    (root / '.process-work/plans/archive').mkdir()
    (root / '.process-work/plans/update.md').rename(root / '.process-work/plans/archive/update.md')
    commit(root)
    git(root, 'checkout', '-q', 'main')
    assert review.verified_template_plan(root, '.process-work/plans/archive/update.md', text, tip='update')
    candidate = next(c for c in load('train').candidates(root, 'main', 'main') if c['branch'] == 'update')
    assert candidate['eligible'], candidate
    assert 'verified template' in candidate['by']


def test_template_deleted_file_is_exempt_only_if_old_project_file_was_unchanged(update):
    root, source, base, verifier = update
    (source / 'template/docs/process/example.md').unlink()
    commit(source)
    git(source, 'tag', 'v1.2.0')
    # Copier's update semantics represented by the committed deletion.
    p = root / '.copier-answers.yml'
    p.write_text(p.read_text().replace('v1.1.0', 'v1.2.0'))
    (root / 'docs/process/example.md').unlink()
    commit(root)
    proof = verifier.verify(root, base)
    assert 'docs/process/example.md' in proof['identical'], proof


def test_missing_answers_cannot_grant_an_exemption(update, monkeypatch):
    root, _, base, verifier = update
    (root / '.copier-answers.yml').unlink()
    commit(root)
    proof = verifier.verify(root, base)
    assert proof['update'] and proof['errors'] and not proof['identical']
    hard, _ = check(root, monkeypatch)
    assert any('recorded template answers were deleted' in h for h in hard), hard


def test_pin_bump_that_skips_a_changed_template_file_is_delta(update):
    root, _, base, verifier = update
    git(root, 'checkout', base, '--', 'docs/process/example.md')
    commit(root)
    proof = verifier.verify(root, base)
    assert 'docs/process/example.md' in proof['project_delta'], proof



def test_missing_yaml_fails_closed_before_rendering(update, monkeypatch):
    import builtins
    root, _, base, verifier = update
    original = builtins.__import__

    def no_yaml(name, *args, **kwargs):
        if name == 'yaml':
            raise ImportError('test isolation')
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', no_yaml)
    proof = verifier.verify(root, base)
    assert proof['update'] and proof['errors'] and not proof['identical']
    assert 'PyYAML required' in proof['errors'][0]
    assert 'scripts/process/template_verify.py' in proof['errors'][0]  # names the tool to run


def test_other_copier_metadata_is_project_delta(update):
    root, _, base, verifier = update
    p = root / '.copier-answers.yml'
    p.write_text(p.read_text() + '_project_option: new-value\n')
    commit(root)
    assert '.copier-answers.yml' in verifier.verify(root, base)['project_delta']


def test_migration_clears_only_with_tier3_exact_review(update, monkeypatch):
    root, source, base, verifier = update
    _gate_release(root, source, base, verifier)
    write(root, 'scripts/process/check_something.py', '# enforcement, edited by the project\n')
    head = commit(root)
    for tier in (2, 3):
        write(root, '.process-work/journal/review.md',
              f'REVIEW work=update tier={tier} reviewer=fresh model=cross '
              'independence=bundle,non-implementing,cross-model verdict=pass round=1 '
              f'base={base} head={head}\n')
        commit(root)
        hard, _ = check(root, monkeypatch)
        if tier == 2:
            assert any('tier 3 REVIEW of the update range required' in h for h in hard), hard
        else:
            assert not hard, hard


def test_owned_glob_keeps_even_identical_template_and_answers_as_project_delta(update):
    root, _, base, verifier = update
    write(root, '.process-owned', '*\n')
    commit(root)
    proof = verifier.verify(root, base)
    assert '.copier-answers.yml' in proof['project_delta']
    assert 'docs/process/example.md' in proof['project_delta']
    assert not proof['identical']



def test_release_notes_use_pinned_changes_with_the_templates_bold_version_format(update):
    root, source, base, verifier = update
    p = source / 'CHANGELOG.md'
    p.write_text('**v1.2.0 — New behavior.**\n\nOwner must know this.\n\n' + p.read_text())
    commit(source)
    git(source, 'tag', 'v1.2.0')
    p = root / '.copier-answers.yml'
    p.write_text(p.read_text().replace('v1.1.0', 'v1.2.0'))
    commit(root)
    proof = verifier.verify(root, base)
    assert not proof['errors'], proof
    assert 'Owner must know this.' in proof['release_notes']
    assert 'Changed behavior.' in proof['release_notes']
    assert 'Initial release.' not in proof['release_notes']


@pytest.mark.parametrize('rel,worktree', [
    ('scripts/process/local_gate.py', False),
    ('.process-gates.yml', False),
    ('scripts/process/local_helper.py', True),
])
def test_doc_release_with_project_enforcement_delta_requires_tier3(update, monkeypatch, rel, worktree):
    root, _, base, verifier = update
    write(root, rel, '# project enforcement change\n')
    if not worktree:
        commit(root)
    proof = verifier.verify(root, base, worktree=worktree)
    assert not proof['errors'], proof
    assert rel in proof['project_delta'] and proof['migration'], proof
    if not worktree:
        hard, _ = check(root, monkeypatch)
        assert any('tier 3 REVIEW of the update range required' in h for h in hard), hard


@pytest.mark.parametrize('trusted', [False, True])
def test_automatic_render_skips_tasks_but_explicit_update_retains_operator_contract(update, tmp_path, trusted):
    import yaml
    _, source, _, verifier = update
    marker = tmp_path / 'task-ran'
    config = yaml.safe_load((source / 'copier.yml').read_text())
    config['_tasks'] = [[sys.executable, '-c', f'from pathlib import Path; Path({str(marker)!r}).write_text("ran")']]
    write(source, 'copier.yml', yaml.safe_dump(config))
    sha = commit(source)
    target = tmp_path / 'task-render'
    if trusted:
        assert verifier.template_render(str(source), sha, {}, target)
    else:
        assert verifier.render(str(source), sha, {}, target)
    assert marker.exists() is trusted


def test_automatic_render_ignores_local_settings_trust_for_extensions(update, tmp_path, monkeypatch):
    import yaml
    _, source, _, verifier = update
    marker = tmp_path / 'extension-imported'
    extension = tmp_path / 'probe_extension.py'
    extension.write_text('from pathlib import Path\nfrom jinja2.ext import Extension\n'
                         f'Path({str(marker)!r}).write_text("imported")\n'
                         'class Probe(Extension):\n    pass\n')
    config = yaml.safe_load((source / 'copier.yml').read_text())
    config['_jinja_extensions'] = ['probe_extension.Probe']
    write(source, 'copier.yml', yaml.safe_dump(config))
    sha = commit(source)
    settings = write(tmp_path, 'settings.yml', yaml.safe_dump({'trust': [str(source)]}))
    monkeypatch.setenv('COPIER_SETTINGS_PATH', str(settings))
    monkeypatch.setenv('PYTHONPATH', str(tmp_path))
    assert not verifier.render(str(source), sha, {}, tmp_path / 'automatic')
    assert not marker.exists()
    # Prove the settings and extension form a real executable fixture.
    operator = load('template_update')
    assert operator.render(str(source), sha, {}, tmp_path / 'explicit')
    assert marker.exists()


def test_second_gate_run_in_one_process_reuses_release_lookups(update, monkeypatch):
    """Kenni #2375: a dirty tree re-verified on every gate run re-fetched the template each time."""
    root, _, _, _ = update
    review = load('check_review')
    import template_verify as shared
    calls = []
    real_run, real_render = shared.subprocess.run, shared.render

    def run(argv, *a, **kw):
        if any(word in argv for word in ('clone', 'fetch', 'ls-remote')):
            calls.append(argv)
        return real_run(argv, *a, **kw)

    def render(*a, **kw):
        calls.append('render')
        return real_render(*a, **kw)

    monkeypatch.setattr(shared.subprocess, 'run', run)
    monkeypatch.setattr(shared, 'render', render)
    write(root, 'scratch.txt', 'tracked\n')
    commit(root)
    write(root, 'scratch.txt', 'dirty\n')
    monkeypatch.setenv('PROCESS_PUSH_TARGETS', 'refs/heads/main')
    review.check(root)
    first = len(calls)
    assert first and sum('clone' in c for c in calls if c != 'render') == 1, calls
    review.check(root)
    assert len(calls) == first, calls[first:]
    write(root, 'scratch.txt', 'edited\n')
    review.check(root)
    assert len(calls) == first, 'the gate verifies the committed tip, never the worktree'


def test_gate_ignores_an_uncommitted_answers_edit_until_it_is_committed(update, monkeypatch):
    """#161: a dirty tree switched the gate to the worktree — it judged what is not pushed."""
    root, _, _, _ = update
    hard, _ = check(root, monkeypatch)
    assert hard == [], hard
    p = root / '.copier-answers.yml'
    p.write_text(p.read_text() + '_project_option: new-value\n')
    hard, _ = check(root, monkeypatch)
    assert hard == [], hard
    commit(root)
    hard, _ = check(root, monkeypatch)
    assert any('tier 2 REVIEW of the update range required' in h for h in hard), hard


def test_unreachable_source_names_source_and_ref_and_fails_closed(update, monkeypatch):
    """An offline run said only 'cannot resolve release'; the operator needs the source."""
    root, source, base, verifier = update
    missing = str(source)
    source.rename(source.with_name('gone'))
    proof = verifier.verify(root, base)
    assert not proof['identical'], proof
    assert any(missing in e and 'v1.0.0' in e and 'fails closed' in e
               for e in proof['errors']), proof['errors']
    hard, _ = check(root, monkeypatch)
    assert any('template verification failed' in h and missing in h for h in hard), hard


def test_worktree_memo_rereads_an_ignored_rendered_file(update, monkeypatch):
    """Refute: an ignored file that is also a rendered path is read from disk but sits in
    no dirty set; editing it must not be answered from the memo."""
    root, _, base, verifier = update
    git(root, 'rm', '-q', '--cached', 'docs/process/example.md')
    write(root, '.gitignore', 'docs/process/example.md\n')
    commit(root)
    renders = []
    real = verifier.render
    monkeypatch.setattr(verifier, 'render', lambda *a: renders.append(a) or real(*a))
    first = verifier.verify(root, base, worktree=True)
    assert renders and 'docs/process/example.md' in first['project_delta'] + first['identical']
    seen = len(renders)
    verifier.verify(root, base, worktree=True)
    assert len(renders) == seen  # unchanged: answered from the memo
    write(root, 'docs/process/example.md', 'edited, ignored\n')
    verifier.verify(root, base, worktree=True)
    assert len(renders) > seen


# --- the fork point: one owner (process_git.fork_point), callers pass the ref ---

def criss_cross(root):
    """main and feature merged each other: two merge bases (Kenni #2352)."""
    init(root)
    write(root, 'README.md', 'base\n')
    commit(root)
    git(root, 'checkout', '-qb', 'feature')
    write(root, 'feature.md', 'a1\n')
    a1 = commit(root)
    git(root, 'checkout', '-q', 'main')
    write(root, 'main.md', 'b1\n')
    b1 = commit(root)
    git(root, 'merge', '-q', '--no-ff', '-m', 'main takes feature', a1)
    git(root, 'checkout', '-q', 'feature')
    git(root, 'merge', '-q', '--no-ff', '-m', 'feature takes main', b1)
    tip = git(root, 'rev-parse', 'HEAD')
    assert len(git(root, 'merge-base', '--all', 'main', tip).split()) == 2
    return tip


def recording(module, monkeypatch):
    calls = []
    real = module.verify

    def record(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, 'verify', record)
    return calls


def move_main(root):
    git(root, 'checkout', '-q', 'main')
    write(root, 'unrelated/main-only.md', 'later on main\n')
    commit(root)
    git(root, 'checkout', '-q', 'update')


def test_verify_refuses_an_ambiguous_fork_point(tmp_path):
    tip = criss_cross(tmp_path / 'p')
    with pytest.raises(ValueError, match='merge bases'):
        load('template_verify').verify(tmp_path / 'p', 'main', tip)


def test_verify_names_a_missing_fork_point(tmp_path):
    root = tmp_path / 'p'
    init(root)
    write(root, 'README.md', 'main\n')
    commit(root)
    git(root, 'checkout', '-q', '--orphan', 'other')
    write(root, 'other.md', 'other\n')
    tip = commit(root)
    with pytest.raises(ValueError, match='no common ancestor'):
        load('template_verify').verify(root, 'main', tip)


def test_gate_finish_and_history_refuse_a_criss_cross(tmp_path, monkeypatch):
    """Ambiguity is a finding, never 'no base' (Kenni #2381: None turned the arms off)."""
    root = tmp_path / 'p'
    tip = criss_cross(root)
    review = load('check_review')
    calls = recording(review, monkeypatch)
    monkeypatch.delenv('PROCESS_PUSH_TARGETS', raising=False)
    hard, _ = review.check(root)
    assert any('merge bases' in h and 'rebase onto the integration branch' in h for h in hard), hard
    with pytest.raises(review.GitReadError, match='merge bases'):
        review.merge_base(root)
    # the hook's own standing-block check refuses the range instead of crashing
    assert any('merge bases' in f for f in review.standing_block_findings(root)), \
        review.standing_block_findings(root)
    # _history grants no template coverage, and never binds a picked SHA
    review._history(root, git(root, 'rev-parse', 'feature~1'), tip)
    assert all(c[1] == 'main' for c in calls), calls
    finish = load('finish')
    monkeypatch.setattr(finish, 'gate_runner_argv', lambda root: [sys.executable, '-c', 'pass'])
    blockers, _ = finish.check(root)
    assert any('merge bases' in b for b in blockers), blockers


def test_a_tip_the_integration_ref_contains_never_reads_a_fallback(tmp_path, monkeypatch):
    """Refute: on main (origin/main == HEAD) a criss-crossed upstream/main made main red."""
    root = tmp_path / 'p'
    tip = criss_cross(root)
    git(root, 'update-ref', 'refs/remotes/origin/main', tip)
    git(root, 'update-ref', 'refs/remotes/upstream/main', git(root, 'rev-parse', 'main'))
    review = load('check_review')
    assert review.merge_base(root) is None
    monkeypatch.setenv('PROCESS_PUSH_TARGETS', 'refs/heads/main')
    hard, _ = review.check(root)
    assert not any('merge bases' in h for h in hard), hard


def test_a_forged_primary_ref_at_the_tip_does_not_switch_the_base_off(tmp_path, monkeypatch):
    """Refute 2: origin/main forged to HEAD made the base None and every base-scoped arm
    (the template verification among them) silent; local main still forks the tip."""
    root = tmp_path / 'p'
    init(root)
    write(root, 'README.md', 'base\n')
    fork = commit(root)
    git(root, 'checkout', '-qb', 'feature')
    write(root, 'feature.md', 'x\n')
    tip = commit(root)
    git(root, 'update-ref', 'refs/remotes/origin/main', tip)
    review = load('check_review')
    # #429 (D1): off the merge push an origin/main at the tip is read as integrated —
    # locally it cannot be told from a merged branch; the merge push keeps the local main
    monkeypatch.delenv('PROCESS_PUSH_TARGETS', raising=False)
    monkeypatch.delenv('PRE_COMMIT_REMOTE_BRANCH', raising=False)
    assert review.merge_base(root) is None
    monkeypatch.setenv('PROCESS_PUSH_TARGETS', 'refs/heads/main')
    assert review.merge_base(root) == fork and review.integration_ref(root) == 'main'
    calls = recording(review, monkeypatch)
    review.check(root)
    assert calls and calls[0][1] == 'main', calls  # the template arm ran


def test_callers_hand_verify_the_integration_ref(update, monkeypatch):
    """Gate, finish, _history and the plan exemption pass the ref; verify forks it."""
    root, _, base, _ = update
    move_main(root)
    review = load('check_review')
    calls = recording(review, monkeypatch)
    monkeypatch.setenv('PROCESS_PUSH_TARGETS', 'refs/heads/main')
    hard, _ = review.check(root)
    assert hard == [], hard
    text = (root / '.process-work/plans/update.md').read_text()
    assert review.verified_template_plan(root, '.process-work/plans/update.md', text)
    review._history(root, base, 'HEAD')
    assert calls and all(c[1] == 'main' for c in calls), calls
    import template_verify as shared
    finish_calls = recording(shared, monkeypatch)
    finish = load('finish')
    monkeypatch.setattr(finish, 'gate_runner_argv', lambda root: [sys.executable, '-c', 'pass'])
    finish.check(root)
    assert finish_calls and all(c[1] == 'main' for c in finish_calls), finish_calls


def test_verify_binds_the_fork_point_when_integration_moved_on(update):
    root, _, base, verifier = update
    move_main(root)
    tip = git(root, 'rev-parse', 'HEAD')
    report = verifier.verify(root, 'main', tip)
    assert report['errors'] == [] and report['base'] == base
    assert report['acknowledged'] is True
    assert 'unrelated/main-only.md' not in report['project_delta']
    assert load('check_review').template_review_findings(root, report, [], tip=tip) == []


def test_template_findings_never_drop_errors_before_the_update(tmp_path):
    report = dict(base='x', head='y', update=False, identical=[], project_delta=[],
                  migration=False, errors=['cannot read base'], release_notes='')
    assert load('check_review').template_review_findings(tmp_path, report, []) == [
        'template verification failed: cannot read base']


def test_template_findings_with_errors_name_only_the_errors(tmp_path):
    """#170: an update whose verification failed asked for an acknowledgement too."""
    report = dict(base='x', head='y', update=True, identical=[], project_delta=['a.md'],
                  migration=True, errors=['render failed'], release_notes='')
    assert load('check_review').template_review_findings(tmp_path, report, []) == [
        'template verification failed: render failed']


def test_gate_reports_verification_errors_without_an_update(update, monkeypatch):
    root, _, _, _ = update
    review = load('check_review')
    failed = dict(base='x', head='y', update=False, identical=[], project_delta=[],
                  migration=False, errors=['cannot read base'], release_notes='')
    monkeypatch.setattr(review, 'verify', lambda *a, **k: dict(failed))
    monkeypatch.setenv('PROCESS_PUSH_TARGETS', 'refs/heads/main')
    hard, _ = review.check(root)
    assert 'template verification failed: cannot read base' in hard, hard


def test_gate_without_the_integration_ref_never_falls_back_to_the_sha(update, monkeypatch):
    root, _, _, _ = update
    review = load('check_review')
    calls = recording(review, monkeypatch)
    monkeypatch.setattr(review, 'integration_ref', lambda *a, **k: None)
    monkeypatch.setenv('PROCESS_PUSH_TARGETS', 'refs/heads/main')
    hard, _ = review.check(root)
    assert any('integration ref behind the merge base disappeared' in h for h in hard), hard
    # the plan exemption resolves its own ref; nothing ever verifies a fork SHA
    assert all(c[1] == 'main' for c in calls), calls


# --- _file: below the root, whatever the path flavour; host symlinks above it are fine ---

def test_verification_tolerates_a_symlinked_temp_ancestor(update, tmp_path, monkeypatch):
    """macOS puts temp under /var (a symlink); that is no render-path error."""
    import tempfile
    root, _, base, verifier = update
    real = tmp_path / 'real-tmp'
    real.mkdir()
    link = tmp_path / 'linked-tmp'
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.setattr(tempfile, 'tempdir', str(link))
    proof = verifier.verify(root, base, worktree=True)
    assert proof['errors'] == [], proof
    assert 'docs/process/example.md' in proof['identical']


@pytest.mark.parametrize('rel', ['inner/escape/file', '../outside/file', 'inner/../../outside/file',
                                 '\\outside\\file', 'C:x', 'C:\\x', 'C:/x'])
def test_file_refuses_every_escape_below_the_root(tmp_path, rel):
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'file').write_text('secret', encoding='utf-8')
    root = tmp_path / 'render'
    (root / 'inner').mkdir(parents=True)
    (root / 'inner' / 'escape').symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        load('template_verify')._file(root, rel)


@pytest.mark.parametrize('src', ['--upload-pack=touch pwned', '-u x', 'ext::sh -c touch% pwned'])
def test_an_option_shaped_template_source_never_reaches_git_or_copier(update, monkeypatch, src):
    """`_src_path` comes from the project's answers; as an option it would run a command."""
    root, source, base, verifier = update
    answers = root / '.copier-answers.yml'
    git(root, 'checkout', '-qb', 'injected', base)
    answers.write_text(answers.read_text().replace(str(source), src))
    forged_base = commit(root)
    answers.write_text(answers.read_text().replace('v1.0.0', 'v1.1.0'))
    commit(root)
    ran = []
    monkeypatch.setattr(verifier, 'render', lambda *a, **k: ran.append(a) or False)
    monkeypatch.setattr(verifier, '_clone', lambda *a, **k: ran.append(a) or root)
    proof = verifier.verify(root, forged_base)
    assert any('unsupported template source' in e for e in proof['errors']), proof
    assert not proof['identical'] and ran == []
    with pytest.raises(ValueError, match='unsupported template source'):
        verifier._source(src)
    assert load('template_update').render(src, 'v1.0.0', {}, root.parent / 'never') is False


def test_without_copier_or_uvx_the_render_names_copier(update, monkeypatch):
    """#161: no Copier and no uvx was a FileNotFoundError deep in a gate run."""
    root, _, base, verifier = update
    updater = sys.modules['template_update']
    monkeypatch.setattr(updater.shutil, 'which', lambda _name: None)
    with pytest.raises(ValueError, match='copier required'):
        updater._copier('--version')
    proof = verifier.verify(root, base)
    assert any('copier required' in e for e in proof['errors']), proof
    assert not proof['identical']


def test_finish_and_train_declare_pyyaml_the_gate_imports_it_lazily():
    """#170: finish and train verify a template update through template_verify,
    which needs PyYAML — they are no push gates, so they declare it (`uv run`
    brings it). check_review stays header-less: gate_runner runs it with its
    own environment, and a header would make every gate run `uv run`."""
    for script, declared in (('template_verify.py', True), ('check_review.py', False),
                             ('finish.py', True), ('train.py', True)):
        head = (SCRIPTS / script).read_text(encoding='utf-8').split('"""', 1)[0]
        assert ('# /// script' in head) is declared, script
        assert ('pyyaml' in head.lower()) is declared, script


@pytest.mark.parametrize('src', ['-a@h:p', 'gh:-x/y', 'git@host:-x', 'https://-x/y', 'ext::sh -c x',
                                 'https://h/a::b', 'relative/dir', '.', '--x'])
def test_template_source_refuses_every_option_or_helper_form(src):
    with pytest.raises(ValueError, match='unsupported template source'):
        load('template_update').template_source(src)


@pytest.mark.parametrize('src', ['gh:owner/repo', 'https://github.com/o/r.git', 'ssh://git@host/o/r.git',
                                 'git@github.com:o/r.git', 'user@h:~/r', 'git@h:/abs/r.git'])
def test_template_source_accepts_the_supported_forms(src, tmp_path):
    updater = load('template_update')
    assert updater.template_source(src) == src
    assert updater.template_source(str(tmp_path)) == str(tmp_path)


def test_copier_gets_the_source_after_an_end_of_options_marker(monkeypatch, tmp_path):
    updater = load('template_update')
    seen = []
    monkeypatch.setattr(updater, '_copier', lambda *a, **k: seen.append(a) or
                        subprocess.CompletedProcess(a, 0, '', ''))
    assert updater.render(str(tmp_path), 'v1', {}, tmp_path / 'dst', trusted=False)
    argv = list(seen[0])
    assert argv[argv.index('--') + 1] == str(tmp_path), argv


def test_the_shared_clone_works_under_safe_bare_repository_explicit(tmp_path, monkeypatch):
    """macOS downstream: `safe.bareRepository=explicit` refused `git -C <bare clone>`,
    so the review gate failed before it read a single release."""
    src = tmp_path / 'src'
    src.mkdir()
    git(src, 'init', '-q', '-b', 'main')
    git(src, 'config', 'user.email', 't@example.invalid')
    git(src, 'config', 'user.name', 'T')
    write(src, 'CHANGELOG.md', 'v1\n')
    commit(src)
    git(src, 'tag', 'v1.0.0')
    cfg = tmp_path / 'gitconfig'
    cfg.write_text('[safe]\n\tbareRepository = explicit\n', encoding='utf-8')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(cfg))
    verifier = load('template_verify')
    sha = git(src, 'rev-parse', 'HEAD')
    assert verifier._fetched(str(src), 'v1.0.0', 'v1.0.0') == sha


@pytest.mark.parametrize('src', ['ext::x', 'git+ext::x', '--upload-pack=x', 'ssh://-oProxyCommand=x',
                                 'file:///x', 'relative/x'])
def test_template_update_refuses_an_unsupported_source_before_copier_runs(tmp_path, src):
    """#167: main() ran `copier update` on whatever `_src_path` the answers named."""
    root, bin_dir, log = tmp_path / 'project', tmp_path / 'bin', tmp_path / 'copier.log'
    init(root)
    write(root, '.copier-answers.yml', f"_src_path: '{src}'\n_commit: v1.0.0\n")
    commit(root)
    stub = write(bin_dir, 'copier', f'#!/bin/sh\necho "$@" >> {log}\nexit 0\n')
    stub.chmod(0o755)
    env = {**os.environ, 'PATH': f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
           'PYTHONDONTWRITEBYTECODE': '1'}
    r = subprocess.run([sys.executable, str(SCRIPTS / 'template_update.py'), str(root)],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 2, r.stdout + r.stderr
    assert 'unsupported template source' in r.stderr
    assert not log.exists()


@pytest.mark.parametrize('argv,code,words', [
    (['--help'], 0, 'usage: template_update.py'),
    (['--bogus'], 2, 'unrecognized arguments'),
])
def test_template_update_help_and_unknown_arguments_never_update(tmp_path, argv, code, words):
    """Downstream: `--help` fell through to an update of the current checkout,
    and copier output landed in a foreign checkout."""
    root, bin_dir, log = tmp_path / 'project', tmp_path / 'bin', tmp_path / 'copier.log'
    init(root)
    write(root, '.copier-answers.yml', "_src_path: 'https://github.com/o/r'\n_commit: v1.0.0\n")
    commit(root)
    stub = write(bin_dir, 'copier', f'#!/bin/sh\necho "$@" >> {log}\nexit 0\n')
    stub.chmod(0o755)
    env = {**os.environ, 'PATH': f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
           'PYTHONDONTWRITEBYTECODE': '1'}
    r = subprocess.run([sys.executable, str(SCRIPTS / 'template_update.py'), *argv],
                       capture_output=True, text=True, env=env, cwd=root)
    assert r.returncode == code, r.stdout + r.stderr
    assert words in r.stdout + r.stderr
    assert not log.exists()


def test_template_update_refuses_a_directory_that_is_no_rendered_project(tmp_path):
    other = tmp_path / 'elsewhere'
    init(other)
    r = subprocess.run([sys.executable, str(SCRIPTS / 'template_update.py'), str(other)],
                       capture_output=True, text=True)
    assert r.returncode == 2 and 'no .copier-answers.yml' in r.stderr


# --- #262: ack and update REVIEW carry across main moves that leave the update alone


def _fingerprinted_ack(root, verifier, base):
    """The ack `--ack` writes since v2.75: release, owner and the fingerprint."""
    report = verifier.verify(root, base)
    ack = dict(base=report['base'], release=report['new_release'], owner='steward',
               fingerprint=verifier.fingerprint(report))
    write(root, verifier.ACK, json.dumps(ack))
    commit(root)
    return ack


def _merge_moved_main(root, rel='unrelated/main-only.md'):
    git(root, 'checkout', '-q', 'main')
    write(root, rel, 'later on main\n')
    moved = commit(root)
    git(root, 'checkout', '-q', 'update')
    git(root, 'merge', '-q', '--no-edit', 'main')
    return moved


def test_a_fingerprinted_ack_carries_when_main_moved_only_through_other_files(update):
    """AC-N1: main moved only through product files and the branch merged it — the fork
    point moved, the update did not; the ack still speaks for it (also in worktree mode)."""
    root, _, base, verifier = update
    _fingerprinted_ack(root, verifier, base)
    moved = _merge_moved_main(root)
    report = verifier.verify(root, 'main')
    assert report['base'] == moved != base
    assert report['acknowledged'] is True and report['ack_expired'] == '', report
    assert verifier.verify(root, 'main', worktree=True)['acknowledged'] is True


def test_an_ack_without_fingerprint_holds_only_at_its_own_base(update):
    """AC-N3: today's ack files carry nothing — exactly the old rule."""
    root, _, base, verifier = update
    _merge_moved_main(root)
    report = verifier.verify(root, 'main')
    assert report['acknowledged'] is False
    assert 'records no fingerprint' in report['ack_expired'], report['ack_expired']


def test_main_touching_an_update_path_expires_the_ack_and_names_it(update, monkeypatch):
    """AC-N2: `.process-owned` changed on main since the ack — and since the review."""
    root, _, base, verifier = update
    _fingerprinted_ack(root, verifier, base)
    _merge_moved_main(root, rel='.process-owned')
    report = verifier.verify(root, 'main')
    assert report['acknowledged'] is False
    assert 'main changed .process-owned' in report['ack_expired'], report['ack_expired']
    review = load('check_review')
    finding = review.template_review_findings(root, report, [], tip='HEAD')
    assert any('main changed .process-owned' in f for f in finding), finding
    # the review the moved main left behind is named with its reason (review v2.75 r1)
    monkeypatch.setattr(review, '_known_work', lambda *a, **k: {'7'})
    old = dict(work='7', tier=3, base=base, head=git(root, 'rev-parse', 'HEAD'), mode='full')
    delta = dict(report, project_delta=report['project_delta'] or ['docs/process/example.md'])
    finding = review.template_review_findings(root, delta, [old], tip='HEAD')
    assert any('the REVIEW of 7' in f and 'main changed .process-owned' in f for f in finding), finding
    # a review that never saw the update is not named as one that stopped covering it (r2)
    unrelated = dict(work='7', tier=3, base=base, head=base, mode='full')
    finding = review.template_review_findings(root, delta, [unrelated], tip='HEAD')
    assert finding and not any('no longer covers' in f for f in finding), finding


def test_a_changed_fingerprint_expires_the_ack_and_names_the_difference(update):
    root, _, base, verifier = update
    ack = _fingerprinted_ack(root, verifier, base)
    ack['fingerprint']['project_delta'] = ['docs/extra.md']
    write(root, verifier.ACK, json.dumps(ack))
    commit(root)
    _merge_moved_main(root)
    report = verifier.verify(root, 'main')
    assert report['acknowledged'] is False
    assert 'fingerprint differs: -docs/extra.md' in report['ack_expired'], report['ack_expired']


def test_another_release_is_never_carried(update):
    root, _, base, verifier = update
    ack = _fingerprinted_ack(root, verifier, base)
    ack['release'] = '0' * 40
    write(root, verifier.ACK, json.dumps(ack))
    commit(root)
    report = verifier.verify(root, base)
    assert report['acknowledged'] is False and 'not ' in report['ack_expired']


def test_carried_base_reasons(update):
    """AC-N2/N3 at the owner: a rename counts at its old name, a base that is no ancestor
    or missing from the clone carries nothing."""
    root, _, base, verifier = update
    git(root, 'checkout', '-q', 'main')
    write(root, 'notes/a.md', 'a\n')
    a = commit(root)
    git(root, 'mv', 'notes/a.md', 'notes/b.md')
    b = commit(root)
    assert verifier.carried_base(root, a, b, {'notes/a.md'}) == f'main changed notes/a.md since {a[:12]}'
    assert verifier.carried_base(root, a, b, {'other.md'}) is None
    assert 'is not an ancestor' in verifier.carried_base(root, b, a, set())
    assert 'not in this clone (shallow?)' in verifier.carried_base(root, 'f' * 40, b, set())
    # git cannot answer the ancestry (an unknown fork point): a reason, never a pass
    assert 'git cannot tell' in verifier.carried_base(root, a, 'f' * 40, set())
    git(root, 'checkout', '-q', 'update')


def test_an_update_review_on_an_older_base_still_covers_while_main_left_it_alone(update, monkeypatch):
    """AC-N4: the base binding carries; the content check stays the hurdle."""
    root, _, base, verifier = update
    review = load('check_review')
    moved = _merge_moved_main(root)
    head = git(root, 'rev-parse', 'HEAD')
    report = dict(base=moved, head=head, update=True, identical=['.copier-answers.yml'],
                  project_delta=['docs/process/example.md'], migration=True, errors=[],
                  release_notes='', acknowledged=True)
    monkeypatch.setattr(review, '_known_work', lambda *a, **k: {'7'})
    seen = []
    monkeypatch.setattr(review, '_unreviewed_paths', lambda *a, **k: seen.append(a) or set())
    old = dict(work='7', tier=3, base=base, head=head, mode='full')
    assert review.template_review_findings(root, report, [old], tip=head) == []
    assert seen, 'the content check still ran'
    tier2 = dict(old, tier=2)  # a migration still needs Tier 3
    assert any('tier 3 REVIEW' in f for f in review.template_review_findings(root, report, [tier2], tip=head))
    git(root, 'checkout', '-q', 'main')
    write(root, 'docs/process/example.md', 'main edited the update path\n')
    commit(root)
    git(root, 'checkout', '-q', 'update')
    git(root, 'merge', '-q', '--no-edit', '-X', 'ours', 'main')
    report['base'] = git(root, 'merge-base', 'HEAD', 'main')
    assert any('tier 3 REVIEW' in f for f in review.template_review_findings(root, report, [old], tip=head))


def test_ack_writes_the_fingerprint_of_the_committed_update(update):
    """n1: a stray untracked file at ack time stays out of the fingerprint."""
    root, _, base, verifier = update
    write(root, 'stray.txt', 'left over\n')
    assert verifier.main([str(root), '--base', base, '--ack', 'steward']) == 0
    ack = json.loads((root / verifier.ACK).read_text(encoding='utf-8'))
    assert 'stray.txt' not in json.dumps(ack['fingerprint'])
    assert ack['fingerprint'] == verifier.fingerprint(verifier.verify(root, base))


def _dropped_gate_fix(tmp_path, monkeypatch, rel='.githooks/pre-push'):
    """Refute v2.75-N, blocker: main holds a merged Tier 3 work W with its REVIEW; the
    update bumps the pin but drops the release's change to `rel` (a project delta that
    leaves the tree as it was). W's review never saw the update."""
    source, root = tmp_path / 'source', tmp_path / 'project'
    init(source)
    write(source, 'copier.yml', '_subdirectory: template\nproject_name:\n  default: demo\n')
    write(source, 'template/.copier-answers.yml.jinja', '{{ _copier_answers|to_nice_yaml }}\n')
    write(source, 'template/' + rel, '# old enforcement\n')
    write(source, 'CHANGELOG.md', '# Changelog\n\n## 1.0.0\n\nInitial release.\n')
    commit(source)
    git(source, 'tag', 'v1.0.0')
    write(source, 'template/' + rel, '# SECURITY FIX enforcement\n')
    write(source, 'CHANGELOG.md', '# Changelog\n\n## 1.1.0\n\nGate fix.\n\n## 1.0.0\n\nInitial release.\n')
    new_release = commit(source)
    git(source, 'tag', 'v1.1.0')
    import copier
    copier.run_copy(str(source), str(root), vcs_ref='v1.0.0', defaults=True, quiet=True)
    init(root)
    base0 = commit(root)
    git(root, 'checkout', '-qb', 'w')
    write(root, 'src/app.py', 'print(1)\n')
    write(root, '.process-work/plans/archive/w-feature.md', '# W\n\ntier: 3\n\n## Decisions\n')
    hw = commit(root)
    write(root, '.process-work/journal/2026-10-01.md',
          'REVIEW work=w-feature tier=3 reviewer=fresh model=cross '
          'independence=bundle,non-implementing,cross-model verdict=pass round=1 '
          f'base={base0} head={hw}\n')
    commit(root)
    git(root, 'checkout', '-q', 'main')
    git(root, 'merge', '-q', '--no-ff', '--no-edit', 'w')
    m1 = git(root, 'rev-parse', 'HEAD')
    git(root, 'checkout', '-qb', 'update')
    copier.run_copy(str(source), str(root), vcs_ref='v1.1.0', defaults=True, overwrite=True, quiet=True)
    git(root, 'checkout', m1, '--', rel)  # the release's fix dropped
    write(root, '.process-work/template-update-ack.json',
          json.dumps(dict(base=m1, release=new_release, owner='steward')))
    commit(root)
    monkeypatch.setenv('PROCESS_PUSH_TARGETS', 'refs/heads/main')
    return root


def test_a_merged_review_of_other_work_never_covers_an_update(tmp_path, monkeypatch):
    """Refute v2.75-N blocker: the base binding carried, so W's old review cleared the
    update; only a review whose head carries the update covers it."""
    root = _dropped_gate_fix(tmp_path, monkeypatch)
    report = load('template_verify').verify(root, 'main')
    assert report['project_delta'] == ['.githooks/pre-push'] and report['acknowledged'], report
    hard, _ = load('check_review').check(root)
    assert any('REVIEW of the update range required for project delta: .githooks/pre-push' in h
               for h in hard), hard


def test_a_malformed_fingerprint_is_a_reason_not_a_crash(update):
    """Refute v2.75-N minor: `fingerprint: {"identical": 5}` raised a TypeError."""
    root, _, base, verifier = update
    ack = _fingerprinted_ack(root, verifier, base)
    ack['fingerprint']['identical'] = 5
    write(root, verifier.ACK, json.dumps(ack))
    commit(root)
    _merge_moved_main(root)
    report = verifier.verify(root, 'main')
    assert report['acknowledged'] is False and 'malformed' in report['ack_expired'], report


def test_a_symbolic_base_carries_nothing(update):
    """Refute v2.75-N minor: `main` or `<sha>~0` floated with the repository."""
    root, _, base, verifier = update
    assert 'no full commit id' in verifier.carried_base(root, 'main', base, set())
    assert f"'{base}~0'" in verifier.carried_base(root, base + '~0', base, set())


def test_applying_a_release_file_after_the_review_keeps_the_review(update, monkeypatch):
    """Refute v2.75-N round 2: a fix round that writes a dropped file exactly as released
    turns it release-exact — the reviewed project delta did not change, the review stays."""
    root, _, base, verifier = update
    write(root, 'rule.local.md', 'project change\n')
    git(root, 'checkout', base, '--', 'docs/process/example.md')  # dropped at first
    head = commit(root)
    write(root, '.process-work/journal/review.md',
          'REVIEW work=update tier=2 reviewer=fresh model=same '
          'independence=bundle,non-implementing verdict=pass round=1 '
          f'base={base} head={head}\n')
    commit(root)
    assert check(root, monkeypatch)[0] == []
    write(root, 'docs/process/example.md', 'new template\n')  # now exactly as released
    commit(root)
    report = verifier.verify(root, base)
    assert report['project_delta'] == ['rule.local.md'], report
    hard, _ = check(root, monkeypatch)
    assert not any('REVIEW of the update range' in h for h in hard), hard


def test_the_review_report_committed_after_head_keeps_the_update_seen(update, monkeypatch):
    """#272: the review's own report lands after the reviewed head; counted as
    project delta it made the update unseen and its ack stale, so a template
    update with a project delta could never clear."""
    root, _, base, verifier = update
    write(root, 'rule.local.md', 'project change\n')
    head = commit(root)
    write(root, '.process-work/journal/review.md',
          'REVIEW work=update tier=2 reviewer=fresh model=same '
          'independence=bundle,non-implementing verdict=pass round=1 '
          f'base={base} head={head}\n')
    write(root, '.process-work/reviews/update-r1.md', '# review\nverdict: pass\n')
    commit(root)
    report = verifier.verify(root, base)
    assert report['project_delta'] == ['rule.local.md'], report
    hard, _ = check(root, monkeypatch)
    assert not any('REVIEW of the update range' in h for h in hard), hard


def _train_with(root, base, *branches):
    git(root, 'checkout', '-qb', 'train/x', base)
    for b in branches:
        git(root, 'merge', '-q', '--no-ff', '-m', f'train: merge {b}', b)


def test_a_train_with_an_update_and_another_branch_judges_the_update_on_its_own_branch(update, monkeypatch):
    """#271: the gate computed the update's project delta over the whole train,
    so the other passenger's files counted as the update's unreviewed delta."""
    root, _, base, verifier = update
    write(root, 'rule.local.md', 'project change\n')
    head = commit(root)
    write(root, '.process-work/journal/review.md',
          'REVIEW work=update tier=2 reviewer=fresh model=same '
          'independence=bundle,non-implementing verdict=pass round=1 '
          f'base={base} head={head}\n')
    commit(root)
    git(root, 'checkout', '-qb', 'other', base)
    write(root, 'src/other.py', 'x = 1\n')
    commit(root)
    _train_with(root, base, 'update', 'other')
    hard, _ = check(root, monkeypatch)
    assert not any('REVIEW of the update range' in h for h in hard), hard
    # the whole range would have counted the passenger's file as the update's delta
    assert 'src/other.py' in verifier.verify(root, base)['project_delta']


def test_two_passengers_changing_the_answers_keep_the_whole_range(update, monkeypatch):
    """Fail closed: with no single carrier the gate keeps judging the whole train."""
    root, _, base, _ = update
    cr = load('check_review')
    git(root, 'checkout', '-qb', 'second', base)
    git(root, 'checkout', 'update', '--', '.copier-answers.yml')  # same answers: merges cleanly
    write(root, 'src/second.py', 'y = 2\n')
    commit(root)
    _train_with(root, base, 'update', 'second')
    assert cr._update_carrier(root, 'main') == 'HEAD'


def test_a_passenger_that_lost_the_answers_file_is_no_certain_carrier(update, monkeypatch):
    """Refute of #271 (M1): a passenger whose answers file cannot be read differs from the
    base without carrying an update; the gate keeps judging the whole train."""
    root, _, base, _ = update
    cr = load('check_review')
    git(root, 'checkout', '-qb', 'gone', base)
    git(root, 'rm', '-q', '.copier-answers.yml')
    write(root, 'src/gone.py', 'z = 3\n')
    commit(root)
    git(root, 'checkout', '-qb', 'plain', base)
    write(root, 'src/plain.py', 'p = 1\n')
    commit(root)
    _train_with(root, base, 'gone', 'plain')
    assert cr._update_carrier(root, 'main') == 'HEAD'


# --- v2.117 T6 (#485, owner 2c): dropping one's own gate change back to the release ---

GATE = 'scripts/process/check_something.py'


def _own_gate_change_then_release(root, source, base, verifier, *, data=None, owned=False,
                                  project_only=False):
    """The project carries its own change to released gate code (base2); the next
    release changes that file, and the update renders it exactly (the own change dropped)."""
    import copier
    _gate_release(root, source, base, verifier)
    commit(root)
    if project_only:
        write(root, 'scripts/process/check_own.py', '# project-only gate\n')
    else:
        write(root, GATE, '# released, then changed locally\n')
    if owned:
        write(root, verifier.OWNED_FILE, GATE + '\n')
    base2 = commit(root)
    write(source, 'template/scripts/process/check_something.py', '# newer enforcement\n')
    new = commit(source)
    git(source, 'tag', 'v1.3.0')
    copier.run_copy(str(source), str(root), vcs_ref='v1.3.0', defaults=True, overwrite=True,
                    quiet=True, **({'data': data} if data else {}))
    if project_only:
        (root / 'scripts/process/check_own.py').unlink()
    write(root, verifier.ACK, json.dumps(dict(base=base2, release=new, owner='owner')))
    commit(root)
    return base2


def test_dropping_own_gate_change_back_to_release_is_project_delta(update):
    root, source, base, verifier = update
    base2 = _own_gate_change_then_release(root, source, base, verifier)
    proof = verifier.verify(root, base2)
    assert not proof['errors'], proof
    assert GATE in proof['project_delta'] and not proof['migration'], proof


def test_own_gate_change_kept_stays_migration(update):
    root, source, base, verifier = update
    base2 = _own_gate_change_then_release(root, source, base, verifier)
    write(root, GATE, '# released, then changed locally\n')
    commit(root)
    proof = verifier.verify(root, base2)
    assert proof['migration'] and GATE in proof['project_delta'], proof


def test_project_only_gate_file_deleted_stays_migration(update):
    root, source, base, verifier = update
    base2 = _own_gate_change_then_release(root, source, base, verifier, project_only=True)
    proof = verifier.verify(root, base2)
    assert proof['migration'] and 'scripts/process/check_own.py' in proof['project_delta'], proof


def test_answer_change_keeps_migration(update):
    root, source, base, verifier = update
    base2 = _own_gate_change_then_release(root, source, base, verifier, data={'project_name': 'other'})
    proof = verifier.verify(root, base2)
    assert proof['migration'], proof


def test_owned_gate_path_stays_migration(update):
    root, source, base, verifier = update
    base2 = _own_gate_change_then_release(root, source, base, verifier, owned=True)
    proof = verifier.verify(root, base2)
    assert proof['migration'], proof


def test_reverted_gate_change_clears_with_tier2_review(update, monkeypatch):
    root, source, base, verifier = update
    base2 = _own_gate_change_then_release(root, source, base, verifier)
    git(root, 'update-ref', 'refs/heads/main', base2)  # the project's own change is integrated
    hard, _ = check(root, monkeypatch)
    assert any('tier 2 REVIEW of the update range required' in h for h in hard), hard
    assert not any('tier 3 REVIEW' in h for h in hard), hard


def test_retained_gate_change_still_needs_tier3(update, monkeypatch):
    root, source, base, verifier = update
    base2 = _own_gate_change_then_release(root, source, base, verifier)
    git(root, 'update-ref', 'refs/heads/main', base2)
    write(root, GATE, '# released, then changed locally\n')
    commit(root)
    hard, _ = check(root, monkeypatch)
    assert any('tier 3 REVIEW of the update range required' in h for h in hard), hard
