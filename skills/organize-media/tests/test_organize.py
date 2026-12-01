'''
Tests for organize.py on the invented demo library. Run: python3 -m pytest skills/organize-media/tests -q

Every run uses an empty HOME and the shipped example settings or none. Guards: plan finds junk, the exact
duplicate and scene-tagged names and writes only the plan file; check names each unsafe edit; apply needs
approval, quarantines and never deletes, refuses a changed file; undo restores a byte-identical tree; excluded
folders are never planned or touched; verify flags a quarantined file with no twin; exit codes 0, 1, 2 and 3.
'''

import hashlib, json, os, shutil, subprocess, sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parent.parent
SCRIPT = SKILL / 'scripts/organize.py'
Q = '_cleanup_quarantine'


@pytest.fixture
def lib(tmp_path):
    dst = tmp_path / 'lib'
    shutil.copytree(SKILL / 'demo', dst)
    return dst


def run(*args, settings=None, tmp=None):
    home = Path(os.environ.get('TMPDIR', '/tmp')) / 'organize-media-empty-home'
    home.mkdir(exist_ok=True)
    env = {'PATH': os.environ['PATH'], 'HOME': str(home)}
    cmd = [sys.executable, str(SCRIPT)] + (['--settings', str(settings)] if settings else []) + [str(a) for a in args]
    p = subprocess.run(cmd, env=env, capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def snapshot(folder):
    out = {}
    for p in sorted(folder.rglob('*')):
        out[p.relative_to(folder).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else 'dir'
    return out


def make_plan(lib, tmp_path, settings=SKILL / 'settings.example.json'):
    plan = tmp_path / 'plan.json'
    rc, out, err = run('plan', lib, '--out', plan, settings=settings)
    assert rc == 0, err
    return plan


def edit(plan, fn):
    d = json.loads(plan.read_text())
    fn(d)
    plan.write_text(json.dumps(d))


def srcs(plan):
    return {o['src']: o for o in json.loads(plan.read_text())['ops']}


def test_plan_finds_junk_dupes_and_names_and_writes_only_the_plan(lib, tmp_path):
    before = snapshot(lib)
    plan = make_plan(lib, tmp_path)
    assert snapshot(lib) == before
    ops = srcs(plan)
    dup = ops['Books/dump/Garden Notes copy.epub']
    assert dup['keep'] == 'Books/Jane Example - Garden Notes.epub'
    for junk in (
        'Books/Downloaded from example.com.txt',
        'Books/dump/Get More Books.url',
        'Books/dump/release.nfo',
        'Music/Thumbs.db',
        'Books/Northwind Press/empty.pdf',
    ):
        assert ops[junk]['op'] == 'QUARANTINE'
    book = ops['Books/(Ebook) Northwind.Basics.of.Bookkeeping.2nd.Edition.2010.ISBN.0672331063.pdf']
    assert book['dst'] == 'Books/Northwind Basics of Bookkeeping 2nd Edition 2010.pdf'
    song = ops['Music/Contoso.Quartet.-.Live.at.Fabrikam.2009.320kbps-[GLODLS].mp3']
    assert song['dst'] == 'Music/Contoso Quartet - Live at Fabrikam 2009.mp3'
    wrappers = {w['folder'] for w in json.loads(plan.read_text())['singletons']}
    assert 'Magazines/Workshop Weekly Issue 48' in wrappers


def test_exclude_setting_keeps_folders_out(lib, tmp_path):
    plan = make_plan(lib, tmp_path)
    assert not any(k.startswith('Shows/') for k in json.loads(plan.read_text())['files'])
    plan2 = tmp_path / 'p2.json'
    assert run('plan', lib, '--out', plan2)[0] == 0
    assert any(k.startswith('Shows/') for k in json.loads(plan2.read_text())['files'])
    edit(plan, lambda d: d['ops'].append({'op': 'QUARANTINE', 'src': 'Shows/Example Show/x.mkv'}))
    rc, out, _ = run('check', plan, settings=SKILL / 'settings.example.json')
    assert rc == 1 and 'not in the plan snapshot' in out


def test_apply_check_undo_round_trip(lib, tmp_path):
    before = snapshot(lib)
    plan = make_plan(lib, tmp_path)
    edit(
        plan,
        lambda d: d['ops'].extend(
            [
                {
                    'op': 'MOVE',
                    'src': 'Magazines/Workshop Weekly Issue 48/issue.pdf',
                    'dst': 'Magazines/Workshop Weekly/Issue 48.pdf',
                },
                {'op': 'QUARANTINE', 'src': 'Magazines/Workshop Weekly Issue 48/cover.jpg'},
                {'op': 'QUARANTINE', 'src': 'Magazines/Workshop Weekly Issue 48/readme.txt'},
            ]
        ),
    )
    s = SKILL / 'settings.example.json'
    assert run('check', plan, settings=s)[0] == 0
    rc, out, _ = run('apply', plan, '--journal-dir', tmp_path, settings=s)
    assert rc == 3 and snapshot(lib) == before
    assert run('apply', plan, '--dry-run', settings=s)[0] == 0 and snapshot(lib) == before
    rc, out, err = run('apply', plan, '--yes', '--journal-dir', tmp_path, settings=s)
    assert rc == 0, out + err
    assert (lib / 'Magazines/Workshop Weekly/Issue 48.pdf').is_file()
    assert not (lib / 'Magazines/Workshop Weekly Issue 48').exists()
    assert (lib / Q / 'dump - Garden Notes copy.epub').read_bytes() == (
        lib / 'Books/Jane Example - Garden Notes.epub'
    ).read_bytes()
    assert (lib / 'Shows/Example Show/Example.Show.S01E01.720p.x264-GRP.mkv').is_file()
    assert run('verify', lib, settings=s)[0] == 0
    journal = next(tmp_path.glob('organize-media-journal-*.json'))
    assert run('undo', journal, settings=s)[0] == 3
    rc, out, err = run('undo', journal, '--yes', settings=s)
    assert rc == 0, out + err
    assert snapshot(lib) == before


@pytest.mark.parametrize(
    'mutate,expect',
    [
        (lambda d: d['ops'].append({'op': 'MOVE', 'src': 'Music/Thumbs.db', 'dst': 'Music/x.db'}), 'touched twice'),
        (
            lambda d: d['ops'].append(
                {'op': 'MOVE', 'src': 'Books/dump/release.nfo', 'dst': 'Books/Jane Example - Garden Notes.epub'}
            ),
            'extension changes',
        ),
        (
            lambda d: d['ops'].append(
                {
                    'op': 'MOVE',
                    'src': 'Magazines/Workshop Weekly Issue 49/issue.pdf',
                    'dst': 'Magazines/Workshop Weekly Issue 48/issue.pdf',
                }
            ),
            'already exists',
        ),
        (
            lambda d: d['ops'].append(
                {'op': 'MOVE', 'src': 'Magazines/Workshop Weekly Issue 49/issue.pdf', 'dst': '../outside.pdf'}
            ),
            'bad dst',
        ),
        (lambda d: d['ops'].append({'op': 'MOVE', 'src': '../outside.pdf', 'dst': 'a.pdf'}), 'bad src'),
        (lambda d: d['ops'].append({'op': 'DELETE', 'src': 'Music/Thumbs.db'}), 'must be MOVE or QUARANTINE'),
        (
            lambda d: d['ops'].extend(
                [
                    {'op': 'MOVE', 'src': 'Magazines/Workshop Weekly Issue 49/issue.pdf', 'dst': 'N/a.pdf'},
                    {'op': 'MOVE', 'src': 'Magazines/Workshop Weekly Issue 48/issue.pdf', 'dst': 'N/a.pdf'},
                ]
            ),
            'used twice',
        ),
        (
            lambda d: d['ops'].append({'op': 'QUARANTINE', 'src': 'Books/Jane Example - Garden Notes.epub'}),
            'quarantined too',
        ),
    ],
)
def test_check_names_each_unsafe_edit(lib, tmp_path, mutate, expect):
    plan = make_plan(lib, tmp_path)
    edit(plan, mutate)
    before = snapshot(lib)
    rc, out, _ = run('check', plan, settings=SKILL / 'settings.example.json')
    assert rc == 1 and expect in out, out
    rc, out, _ = run('apply', plan, '--yes', settings=SKILL / 'settings.example.json')
    assert rc == 1 and 'refused' in out and snapshot(lib) == before


def test_changed_file_is_refused(lib, tmp_path):
    plan = make_plan(lib, tmp_path)
    f = lib / 'Music/Thumbs.db'
    f.write_text('changed since the plan')
    rc, out, _ = run('apply', plan, '--yes', settings=SKILL / 'settings.example.json')
    assert rc == 1 and 'changed since the plan' in out
    assert f.read_text() == 'changed since the plan'


def test_undo_refuses_when_the_library_moved_on(lib, tmp_path):
    plan = make_plan(lib, tmp_path)
    s = SKILL / 'settings.example.json'
    assert run('apply', plan, '--yes', '--journal-dir', tmp_path, settings=s)[0] == 0
    (lib / 'Music/Contoso Quartet - Live at Fabrikam 2009.mp3').unlink()
    journal = next(tmp_path.glob('organize-media-journal-*.json'))
    rc, out, _ = run('undo', journal, '--yes', settings=s)
    assert rc == 1 and 'refused' in out


def test_verify_flags_a_quarantined_file_without_a_twin(lib, tmp_path):
    plan = make_plan(lib, tmp_path)
    s = SKILL / 'settings.example.json'
    assert run('apply', plan, '--yes', '--journal-dir', tmp_path, settings=s)[0] == 0
    (lib / 'Books/Jane Example - Garden Notes.epub').unlink()
    rc, out, _ = run('verify', lib, settings=s)
    assert rc == 1 and 'Garden Notes copy.epub' in out


def test_settings_add_to_shipped_junk_and_errors(lib, tmp_path):
    cfg = tmp_path / 's.json'
    cfg.write_text(json.dumps({'junk_names': ['Music/x'], 'junk_patterns': ['^Jane Example']}))
    plan = make_plan(lib, tmp_path, settings=cfg)
    ops = srcs(plan)
    assert ops['Books/Jane Example - Garden Notes.epub']['op'] == 'QUARANTINE'
    assert ops['Music/Thumbs.db']['op'] == 'QUARANTINE'
    assert run('plan', lib, '--out', tmp_path / 'q.json', settings=tmp_path / 'missing.json')[0] == 2
    cfg.write_text('{not json')
    assert run('plan', lib, '--out', tmp_path / 'q.json', settings=cfg)[0] == 2
    assert run('plan', lib / 'nope', '--out', tmp_path / 'q.json')[0] == 2
    assert run('plan', lib, '--out', lib / 'plan.json')[0] == 2
    assert run('plan', lib, '--out', plan)[0] == 2


def test_inventory_is_read_only(lib, tmp_path):
    before = snapshot(lib)
    rc, out, _ = run('inventory', lib, '--out', tmp_path / 'm.jsonl')
    assert rc == 0 and 'singleton wrapper folders' in out and 'junk files' in out
    assert snapshot(lib) == before
