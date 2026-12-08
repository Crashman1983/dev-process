"""A selected red is localized on rebound trees through the real train entry."""
from test_select_armed_train import SELECTED, _call, _change, _merge_records, _runs, _tree, _world
from test_train import _branch, _git


def test_train_selects_certifies_and_rebinds_through_the_real_entry_points(render, tmp_path):
    repo, env = _world(render, tmp_path)
    _change(repo)
    _call(repo, env, "train", "run", "--force", "--push")
    assert [row[1:] for row in _runs(env)] == [SELECTED]
    before = _merge_records(repo)

    _branch(repo, "bravo", {"app/pay/pricing.py": "broken\n"})
    _branch(repo, "charlie", {"app/pay/extra.py": "green\n"})
    log = _call(repo, env, "train", "run", "--force", "--push")
    rows = _runs(env)
    assert "dropping it and rebuilding" in log and "bravo" in log, log
    assert len(rows) >= 3 and all(row[1:] == SELECTED for row in rows), rows
    written = [item for name, item in _merge_records(repo).items() if before.get(name) != item]
    assert {item["tree"] for item in written} == {_tree(repo, env)}, (written, rows, log)
    assert (repo / "app/pay/extra.py").exists()
    _git(repo, "branch", "-D", "bravo")


def test_train_without_opt_in_does_not_create_a_full_run_record(render, tmp_path):
    repo, env = _world(render, tmp_path, opted_in=False)
    _change(repo)
    log = _call(repo, env, "train", "run", "--force", "--push")
    assert "merge certificate written" in log, log
    assert not (repo / ".git/process-nightly/full.json").exists(), log
