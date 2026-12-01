'''
Tests for organize.py on the invented demo folder. Run: python3 -m pytest skills/organize-notes/tests -q

Every run uses an empty HOME and no settings, so nothing of the user's leaks in. The demo's git
checkout cannot ship (git refuses to track a path named .git), so the fixture adds the marker.

Guards: the demo runs end to end and finds its duplicate, near-duplicate, converted copy and stray tag; the
index changes only between its markers, sits above Related and is a no-op the second time; skipped folders
get no README; nothing but READMEs and the report is written, and nothing at all under --dry-run; headers
are off by default and never touch an existing one; exit codes 0, 1 and 2.
'''

import hashlib, json, os, shutil, subprocess, sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parent.parent
SCRIPT = SKILL / 'scripts/organize.py'


@pytest.fixture
def demo(tmp_path):
    dst = tmp_path / 'demo'
    shutil.copytree(SKILL / 'demo', dst)
    (dst / 'site-checkout/.git').write_text('gitdir: ../.git/modules/site\n')
    (dst / 'site-checkout/page.md').write_text('# Page\n\nA note inside a git checkout.\n')
    return dst


def run(*args, settings=None, cwd=None):
    home = Path(os.environ.get('TMPDIR', '/tmp')) / 'organize-empty-home'
    home.mkdir(exist_ok=True)
    env = {'PATH': os.environ['PATH'], 'HOME': str(home)}
    if settings:
        env['ORGANIZE_NOTES_SETTINGS'] = str(settings)
    p = subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], env=env, capture_output=True, text=True, cwd=cwd)
    return p.returncode, p.stdout, p.stderr


def snapshot(folder):
    return {
        p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.rglob('*'))
        if p.is_file()
    }


def test_demo_end_to_end(demo):
    rc, out, err = run(demo)
    assert rc == 0, err
    assert (demo / 'README.md').read_text().count('organize:index:start') == 1
    assert '[Sourdough](sourdough.md)' in (demo / 'recipes/README.md').read_text()
    report = (demo / 'organize-report.md').read_text()
    assert '`garden-plan-copy.md` has the same text as `garden-plan.md`' in report
    assert '`workshop-bench-v2.md` and `workshop-bench.md` share' in report
    assert '`seed-order.md` is a converted copy of `seed-order.pdf`' in report
    assert 'tag `recipe` is not on the list (closest: `recipes`)' in report
    assert '`seed-order.md`: no tags' in report


def test_index_stays_in_markers_above_related_and_second_run_is_a_noop(demo):
    original = (demo / 'README.md').read_text()
    assert run('index', demo)[0] == 0
    first = (demo / 'README.md').read_text()
    head, rest = first.split('## In this folder')
    assert head == original.split('## Related')[0]
    assert rest.index('organize:index:end') < rest.index('## Related')
    assert first.endswith(original[original.index('## Related') :])
    before = snapshot(demo)
    rc, out, _ = run('index', demo)
    assert rc == 0 and 'wrote' not in out and snapshot(demo) == before
    # a later edit changes the block only
    (demo / 'zucchini.md').write_text('# Zucchini bread\n')
    assert run('index', demo)[0] == 0
    now = (demo / 'README.md').read_text()
    assert '[Zucchini bread](zucchini.md)' in now
    assert now.replace('- [Zucchini bread](zucchini.md)\n', '') == first


def test_index_skips_hidden_ignore_git_node_modules_and_excluded(demo, tmp_path):
    (demo / 'drafts').mkdir()
    (demo / 'drafts/wip.md').write_text('# Work in progress\n')
    cfg = tmp_path / 's.json'
    cfg.write_text(json.dumps({'exclude': ['drafts']}))
    assert run(demo, settings=cfg)[0] == 0
    for skipped in ('.drafts', 'scratch', 'site-checkout', 'site-checkout/node_modules/leftpad', 'drafts'):
        assert not (demo / skipped / 'README.md').exists(), skipped
    assert 'wip' not in (demo / 'organize-report.md').read_text()
    assert (demo / 'recipes/README.md').exists()


def test_index_malformed_markers_leave_the_readme_alone(demo):
    (demo / 'README.md').write_text('# Mine\n\n<!-- organize:index:start -->\nno end marker\n')
    before = (demo / 'README.md').read_bytes()
    rc, out, _ = run('index', demo)
    assert rc == 0 and 'malformed' in out and (demo / 'README.md').read_bytes() == before


def test_never_modifies_notes_and_dry_run_writes_nothing(demo):
    notes = {k: v for k, v in snapshot(demo).items() if k.endswith(('.md', '.pdf')) and not k.endswith('README.md')}
    before = snapshot(demo)
    for cmd in ('all', 'dupes', 'tags'):
        args = [demo] if cmd == 'all' else [cmd, demo]
        assert run(*args, '--dry-run')[0] == 0
        assert snapshot(demo) == before, cmd
    for cmd in ('all', 'dupes', 'tags', 'index'):
        assert run(*([demo] if cmd == 'all' else [cmd, demo]))[0] == 0
    after = snapshot(demo)
    assert {k: after[k] for k in notes} == notes
    assert set(after) - set(before) == {'recipes/README.md', 'organize-report.md'}
    assert not [
        k
        for k in after
        if k not in before and k.endswith('.md') and k not in ('recipes/README.md', 'organize-report.md')
    ]


def test_never_modifies_each_proposal_lists_facts_only_in_the_other_note(demo):
    rc, out, _ = run('dupes', demo, '--dry-run')
    assert rc == 0
    near = [ln for ln in out.splitlines() if 'share' in ln]
    assert (
        len(near) == 1
        and 'Keep `workshop-bench-v2.md`' in near[0]
        and 'Facts only in `workshop-bench.md`: 86.' in near[0]
    )
    same = [ln for ln in out.splitlines() if 'same text' in ln]
    assert len(same) == 1 and 'Facts only in `garden-plan-copy.md`: none.' in same[0]
    # facts inside the kept note that the other lacks are not listed against it
    assert '$240' not in near[0]


def test_dupes_report_goes_to_report_path(demo, tmp_path):
    target = tmp_path / 'out/report.md'
    assert run('dupes', demo, '--report', target)[0] == 0
    assert 'Near-duplicates' in target.read_text() and not (demo / 'organize-report.md').exists()


def test_headers_off_by_default_and_never_edit_an_existing_one(demo, tmp_path):
    before = snapshot(demo)
    assert run('tags', demo)[0] == 0
    assert snapshot(demo) == before
    cfg = tmp_path / 's.json'
    cfg.write_text(json.dumps({'write_headers': True}))
    kept = {k: v for k, v in before.items() if k.endswith('.md') and (demo / k).read_text().startswith('---')}
    assert kept
    rc, out, _ = run('tags', demo, settings=cfg)
    assert rc == 0 and 'wrote header: seed-order.md' in out
    after = snapshot(demo)
    assert all(after[k] == v for k, v in kept.items())
    text = (demo / 'seed-order.md').read_text()
    head, _, body = text[4:].partition('\n---\n\n')
    keys = [ln.split(':')[0] for ln in head.splitlines()]
    assert keys == ['date', 'tags', 'source'] and 'source: seed-order.pdf' in head and 'tags: []' in head
    assert body == (SKILL / 'demo/seed-order.md').read_text()
    chili = (demo / 'recipes/weeknight-chili.md').read_text()
    assert 'source' not in chili.split('---')[1]
    assert run('tags', demo, settings=cfg)[0] == 0 and (demo / 'seed-order.md').read_text() == text
    for key in ('doc_id', 'rag_weight', 'partition', 'document_type'):
        assert key not in chili


def test_headers_dry_run_writes_nothing(demo, tmp_path):
    cfg = tmp_path / 's.json'
    cfg.write_text(json.dumps({'write_headers': True}))
    before = snapshot(demo)
    assert run(demo, '--dry-run', settings=cfg)[0] == 0
    assert snapshot(demo) == before


def test_tags_file_adds_to_the_shipped_list(demo, tmp_path):
    (tmp_path / 'mine.txt').write_text('# mine\nrecipe\n')
    cfg = tmp_path / 's.json'
    cfg.write_text(json.dumps({'tags_file': 'mine.txt'}))
    rc, out, _ = run('tags', demo, settings=cfg)
    assert rc == 0 and 'not on the list' not in out


def test_exit_codes(demo, tmp_path):
    rc, _, err = run(demo, settings=tmp_path / 'missing.json')
    assert rc == 2 and 'settings file not found' in err
    rc, _, err = run(tmp_path / 'nope')
    assert rc == 2 and 'not a folder' in err
    assert run()[0] == 2
    bad = tmp_path / 'bad.json'
    bad.write_text(json.dumps({'near_dup': 3}))
    assert run(demo, settings=bad)[0] == 2
    assert run(demo)[0] == 0
    assert run(demo, '--check')[0] == 1
    clean = tmp_path / 'clean'
    clean.mkdir()
    (clean / 'a.md').write_text('---\ntags: [garden]\n---\n\n# Alpha\n\nOne short note.\n')
    assert run(clean, '--check')[0] == 0


def test_never_modifies_a_report_file_the_user_wrote(demo):
    mine = demo / 'organize-report.md'
    mine.write_text('# My own report\n\nKeep this.\n')
    code, _, err = run(demo)
    assert code == 2 and 'not written by organize' in err
    assert mine.read_text() == '# My own report\n\nKeep this.\n'


def test_never_modifies_headers_skip_a_symlinked_note(demo, tmp_path):
    target = tmp_path / 'outside.md'
    target.write_text('# Outside\n\nA note kept elsewhere.\n')
    link = demo / 'link.md'
    link.symlink_to(target)
    settings = tmp_path / 'on.json'
    settings.write_text(json.dumps({'write_headers': True}))
    run('tags', demo, settings=settings)
    assert link.is_symlink() and target.read_text() == '# Outside\n\nA note kept elsewhere.\n'
