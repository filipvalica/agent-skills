'''
Tests for organize.py on the invented demo folder. Run: python3 -m pytest skills/organize-notes/tests -q

Every run uses an empty HOME and no settings, so nothing of the user's leaks in. The demo's git
checkout cannot ship (git refuses to track a path named .git), so the fixture adds the marker.

Guards: the demo runs end to end and finds its duplicate, near-duplicate, converted copy and stray tag; the
index changes only between its markers, sits above Related and is a no-op the second time; skipped folders
get no README; plan writes only candidates.json and nothing at all under --dry-run; check fails closed and
names each problem, apply needs approval, rewrites links, stubs and refuses changed files, undo restores
every byte; headers are off by default and never touch an existing one; exit codes 0, 1, 2 and 3.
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
    assert 'tag `recipe` is not on the list (closest: `recipes`)' in out
    assert '`seed-order.md`: no tags' in out
    kinds = {c['kind']: c for c in plan_of(demo)['candidates']}
    assert set(kinds) == {'same', 'near', 'conv', 'name'}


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
    assert 'wip' not in (demo / 'candidates.json').read_text()
    assert (demo / 'recipes/README.md').exists()


def test_index_malformed_markers_leave_the_readme_alone(demo):
    (demo / 'README.md').write_text('# Mine\n\n<!-- organize:index:start -->\nno end marker\n')
    before = (demo / 'README.md').read_bytes()
    rc, out, _ = run('index', demo)
    assert rc == 0 and 'malformed' in out and (demo / 'README.md').read_bytes() == before


def plan_of(demo):
    return json.loads((demo / 'candidates.json').read_text())


def test_plan_writes_only_candidates_with_stable_ids_and_evidence(demo):
    notes = {k: v for k, v in snapshot(demo).items() if k.endswith(('.md', '.pdf'))}
    before = snapshot(demo)
    assert run('plan', demo, '--dry-run')[0] == 0 and snapshot(demo) == before
    assert run('plan', demo)[0] == 0
    after = snapshot(demo)
    assert set(after) - set(before) == {'candidates.json'} and {k: after[k] for k in notes} == notes
    first = plan_of(demo)
    by = {c['kind']: c for c in first['candidates']}
    assert by['same']['files'] == ['garden-plan.md', 'garden-plan-copy.md']
    assert by['same']['only_in_other'] == {'garden-plan-copy.md': []}
    assert by['near']['keep_suggest'] == 'workshop-bench-v2.md'
    assert by['near']['only_in_other'] == {'workshop-bench.md': ['86']} and by['near']['similarity'] >= 0.8
    assert by['conv']['files'] == ['seed-order.md'] and by['conv']['original'] == 'seed-order.pdf'
    assert by['name']['files'] == ['Winter Tool Checklist.md'] and by['name']['suggested'] == 'winter-tool-checklist.md'
    assert all(len(c['sha256']) == len(c['files']) for c in first['candidates'])
    (demo / 'candidates.json').unlink()
    run('plan', demo)
    assert plan_of(demo) == first


def test_plan_naming_rule_date_prefix_and_taken_name(demo, tmp_path):
    cfg = tmp_path / 's.json'
    cfg.write_text(json.dumps({'naming': 'date-prefix'}))
    run('plan', demo, settings=cfg)
    names = {c['files'][0]: c['suggested'] for c in plan_of(demo)['candidates'] if c['kind'] == 'name'}
    assert names['Winter Tool Checklist.md'] == '2026-11-20-winter-tool-checklist.md'
    assert names['garden-plan.md'] == '2026-03-02-garden-plan.md'
    (demo / 'winter-tool-checklist.md').write_text('# Taken\n')
    run('plan', demo)
    assert [c['suggested'] for c in plan_of(demo)['candidates'] if c['files'] == ['Winter Tool Checklist.md']] == [None]


def tree(folder):
    return {
        k: v for k, v in snapshot(folder).items() if not k.startswith('organize-journal') and k != 'candidates.json'
    }


def plan_and_write(demo, items):
    run('plan', demo)
    cands = {c['kind']: c for c in plan_of(demo)['candidates']}
    cands['all'] = plan_of(demo)['candidates']
    path = demo / 'plan.json'
    path.write_text(json.dumps({'items': [i(cands) for i in items]}))
    return path


def cand_for(c, rel):
    return next(x for x in c['all'] if x['files'] == [rel])


def rename_item(c):
    return {
        'id': cand_for(c, 'Winter Tool Checklist.md')['id'],
        'action': 'rename',
        'from': 'Winter Tool Checklist.md',
        'to': 'winter-tool-checklist.md',
        'reason': 'name breaks the rule',
    }


def merge_item(text=None):
    def make(c):
        keep = demo_text('workshop-bench-v2.md') if text is None else text
        return {
            'id': c['near']['id'],
            'action': 'merge',
            'keep': 'workshop-bench-v2.md',
            'drop': ['workshop-bench.md'],
            'merged_text': keep,
            'reason': 'near duplicate',
        }

    return make


def demo_text(name):
    return (SKILL / 'demo' / name).read_text()


def good_merge_text():
    base = demo_text('workshop-bench-v2.md')
    return base + '\nThe bench is 86 cm high, and Northwind Traders ships the legs.\n'


def test_lossless_check_names_each_dropped_fact_and_apply_refuses(demo):
    path = plan_and_write(demo, [merge_item()])
    rc, out, _ = run('check', path)
    assert rc == 1
    assert 'drops "86"' in out
    before = tree(demo)
    rc, out, _ = run('apply', path, '--yes')
    assert rc == 1 and 'plan refused' in out and tree(demo) == before
    extras = {
        'a number': ('99 cm', '99'),
        'a date': ('2026-01-05', '2026-01-05'),
        'a url': ('https://example.com/x', 'https://example.com/x'),
        'a wiki link': ('[[Bench Notes]]', '[[Bench Notes]]'),
        'a name': ('Jane Smith', 'Jane Smith'),
    }
    for what, (token, shown) in extras.items():
        (demo / 'workshop-bench.md').write_text(demo_text('workshop-bench.md') + f'\nExtra: {token}.\n')
        path = plan_and_write(demo, [merge_item(good_merge_text())])
        rc, out, _ = run('check', path)
        assert rc == 1 and f'drops "{shown}"' in out, what
        (demo / 'workshop-bench.md').write_text(demo_text('workshop-bench.md'))
    path = plan_and_write(demo, [merge_item(good_merge_text())])
    assert run('check', path)[0] == 0


def test_lossless_check_rejects_bad_targets_reuse_and_stale_files(demo):
    (demo / 'taken.md').write_text('# Taken\n')
    path = plan_and_write(demo, [rename_item])
    plan = json.loads(path.read_text())
    ok = plan['items'][0]

    def check(*items):
        path.write_text(json.dumps({'items': list(items)}))
        return run('check', path)

    assert check(ok)[0] == 0
    cases = [
        (dict(ok, to='Winter Tool.md'), 'does not follow'),
        (dict(ok, to='sub/x.md'), 'same folder'),
        (dict(ok, id='name-00000000'), 'not in candidates'),
        (dict(ok, action='merge'), 'does not fit'),
        (dict(ok, reason=''), 'needs a reason'),
    ]
    for item, msg in cases:
        rc, out, _ = check(item)
        assert rc == 1 and msg in out, msg
    (demo / 'winter-tool-checklist.md').write_text('# In the way\n')
    rc, out, _ = check(ok)
    assert rc == 1 and 'already exists' in out
    (demo / 'winter-tool-checklist.md').unlink()
    twice = dict(ok, id=ok['id'])
    rc, out, _ = check(ok, twice)
    assert rc == 1 and 'already used' in out
    (demo / 'Winter Tool Checklist.md').write_text('# Changed\n')
    rc, out, _ = check(ok)
    assert rc == 1 and 'changed since the plan' in out
    path.write_text('{not json')
    assert run('check', path)[0] == 1
    assert run('check', demo / 'absent.json')[0] == 2


def test_lossless_header_must_survive_a_merge(demo):
    path = plan_and_write(demo, [merge_item(good_merge_text().split('---', 2)[2])])
    rc, out, _ = run('check', path)
    assert rc == 1 and 'must keep one' in out


def test_apply_waits_for_approval_then_rewrites_links_stubs_and_undo_restores(demo):
    path = plan_and_write(demo, [rename_item, merge_item(good_merge_text())])
    before = tree(demo)
    rc, out, _ = run('apply', path)
    assert rc == 3 and 'rename Winter Tool Checklist.md' in out and tree(demo) == before
    assert run('apply', path, '--yes', '--dry-run')[0] == 0 and tree(demo) == before
    rc, out, err = run('apply', path, '--yes')
    assert rc == 0, out + err
    shop = (demo / 'shop-notes.md').read_text()
    assert (
        '[[winter-tool-checklist]]' in shop
        and '](winter-tool-checklist.md)' in shop
        and '![[winter-tool-checklist]]' in shop
    )
    assert 'Winter' not in shop.replace('winter-tool-checklist', '')
    renamed = (demo / 'winter-tool-checklist.md').read_text()
    assert 'aliases: [winter tools, "Winter Tool Checklist"]' in renamed
    assert not (demo / 'Winter Tool Checklist.md').exists()
    stub = (demo / 'workshop-bench.md').read_text()
    assert stub.startswith('Moved to [workshop-bench-v2.md](workshop-bench-v2.md).') and 'organize:moved' in stub
    assert '86 cm' in (demo / 'workshop-bench-v2.md').read_text()
    assert len(list(demo.glob('organize-journal-*.json'))) == 1
    # a stub is not a note: index and plan leave it out
    assert run(demo)[0] == 0
    assert 'workshop-bench.md' not in (demo / 'README.md').read_text()
    assert all('workshop-bench.md' not in c['files'] for c in plan_of(demo)['candidates'])


def apply_and_undo(demo, items):
    path = plan_and_write(demo, items)
    before = tree(demo)
    assert run('apply', path, '--yes')[0] == 0
    assert tree(demo) != before
    journal = next(demo.glob('organize-journal-*.json'))
    return before, journal


def test_undo_restores_a_byte_identical_tree(demo):
    run('index', demo)
    (demo / 'plain.md').write_text('# Plain\n\nSee [[Winter Tool Checklist]].\n')
    before, journal = apply_and_undo(demo, [rename_item, merge_item(good_merge_text())])
    changed = tree(demo)
    assert changed != before
    rc, out, _ = run('undo', journal)
    assert rc == 0 and tree(demo) == before
    # undoing twice finds files that no longer match the journal and changes nothing
    assert run('undo', journal)[0] == 0
    run('apply', demo / 'plan.json', '--yes')
    (demo / 'plain.md').write_text('edited after apply\n')
    newest = sorted(demo.glob('organize-journal-*.json'))[-1]
    snap = tree(demo)
    rc, out, _ = run('undo', newest)
    assert rc == 1 and 'changed since apply' in out and tree(demo) == snap


def test_apply_refuses_a_file_changed_since_the_plan_and_an_existing_target(demo):
    path = plan_and_write(demo, [rename_item])
    (demo / 'Winter Tool Checklist.md').write_text('# Edited after the plan\n')
    before = tree(demo)
    rc, out, _ = run('apply', path, '--yes')
    assert rc == 1 and 'changed since the plan' in out and tree(demo) == before
    (demo / 'Winter Tool Checklist.md').write_bytes((SKILL / 'demo/Winter Tool Checklist.md').read_bytes())
    path = plan_and_write(demo, [rename_item])
    (demo / 'winter-tool-checklist.md').write_text('# Arrived later\n')
    rc, out, _ = run('apply', path, '--yes')
    assert (
        rc == 1 and 'already exists' in out and (demo / 'winter-tool-checklist.md').read_text() == '# Arrived later\n'
    )


def test_apply_headerless_rename_leaves_a_stub_and_links_follow(demo, tmp_path):
    (demo / 'My Plain Note.md').write_text('# Plain\n\nNo header here.\n')
    (demo / 'linker.md').write_text('Go to [[My Plain Note|that note]] or [x](./My%20Plain%20Note.md#top).\n')
    run('plan', demo)
    c = next(c for c in plan_of(demo)['candidates'] if c['files'] == ['My Plain Note.md'])
    plan = demo / 'plan.json'
    plan.write_text(
        json.dumps(
            {
                'items': [
                    {
                        'id': c['id'],
                        'action': 'rename',
                        'from': 'My Plain Note.md',
                        'to': 'my-plain-note.md',
                        'reason': 'rule',
                    }
                ]
            }
        )
    )
    assert run('apply', plan, '--yes')[0] == 0
    assert (demo / 'my-plain-note.md').read_text() == '# Plain\n\nNo header here.\n'
    assert (demo / 'My Plain Note.md').read_text().startswith('Moved to [my-plain-note.md](my-plain-note.md).')
    assert (demo / 'linker.md').read_text() == 'Go to [[my-plain-note|that note]] or [x](my-plain-note.md#top).\n'


def test_apply_ambiguous_stem_links_are_left_alone(demo):
    (demo / 'Other Dir').mkdir()
    (demo / 'Other Dir/Winter Tool Checklist.md').write_text('# Another one\n')
    path = plan_and_write(demo, [rename_item])
    assert run('apply', path, '--yes')[0] == 0
    assert '[[Winter Tool Checklist]]' in (demo / 'shop-notes.md').read_text()
    assert '](winter-tool-checklist.md)' in (demo / 'shop-notes.md').read_text()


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


def test_headers_skip_a_symlinked_note(demo, tmp_path):
    target = tmp_path / 'outside.md'
    target.write_text('# Outside\n\nA note kept elsewhere.\n')
    link = demo / 'link.md'
    link.symlink_to(target)
    settings = tmp_path / 'on.json'
    settings.write_text(json.dumps({'write_headers': True}))
    run('tags', demo, settings=settings)
    assert link.is_symlink() and target.read_text() == '# Outside\n\nA note kept elsewhere.\n'


# ---------------------------------------------------------------- similar (local embedding model) and relative links


def load_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location('organize_mod', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Seen(list):
    pass


@pytest.fixture
def embed_server():
    '''A stub OpenAI-compatible embeddings endpoint: harbour and port texts point one way, the rest another.'''
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen = Seen()
    short = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.auth.append(self.headers.get('Authorization'))
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            seen.extend(body['input'])
            data = [
                {'index': i, 'embedding': [1.0, 0.0] if ('harbour' in t or 'port' in t) else [0.0, 1.0]}
                for i, t in enumerate(body['input'])
            ][: -1 if short else None]
            out = json.dumps({'data': data}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = HTTPServer(('localhost', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    seen.short = short
    seen.auth = []
    yield f'http://localhost:{srv.server_port}/v1', seen
    srv.shutdown()


def meaning_folder(tmp_path):
    f = tmp_path / 'notes'
    (f / 'private').mkdir(parents=True)
    (f / 'ferry.md').write_text('# Ferry\n\nThe ferry leaves the harbour at 06:30.\n')
    (f / 'boats.md').write_text('# Boats\n\nBoats depart the port early, before 07:00.\n')
    (f / 'soup.md').write_text('# Soup\n\nCabbage soup needs two hours on a low heat.\n')
    (f / 'private/secret.md').write_text('# Secret\n\nA harbour I keep to myself.\n')
    return f


def test_similar_off_by_default_makes_no_network_call(demo, monkeypatch):
    import urllib.request

    mod = load_module()
    cfg = dict(mod.DEFAULTS)
    cfg['tags_file'] = ''
    cfg['_dir'] = demo
    monkeypatch.setattr(urllib.request, 'urlopen', lambda *a, **k: pytest.fail('network call with embed_url off'))
    notes = [mod.Note(p, demo, cfg) for p in sorted(demo.rglob('*.md')) if '.git' not in p.parent.name]
    kinds = {c['kind'] for c in mod.run_plan(notes, cfg)}
    assert 'similar' not in kinds and {'same', 'near'} <= kinds
    rc, out, err = run('plan', demo)
    assert rc == 0 and 'skipped' not in plan_of(demo)
    assert 'similar' not in {c['kind'] for c in plan_of(demo)['candidates']}


def test_similar_on_pairs_notes_alike_in_meaning_and_check_accepts_a_lossless_merge(tmp_path, embed_server):
    url, seen = embed_server
    f = meaning_folder(tmp_path)
    s = tmp_path / 'settings.json'
    s.write_text(json.dumps({'embed_url': url, 'embed_model': 'any', 'exclude': ['private']}))
    rc, out, err = run('plan', f, settings=s)
    assert rc == 0, err
    sims = [c for c in plan_of(f)['candidates'] if c['kind'] == 'similar']
    assert [sorted(c['files']) for c in sims] == [['boats.md', 'ferry.md']], sims
    assert sims[0]['matched_chunks'] >= 1 and sims[0]['score'] >= 0.9
    assert seen and not any('to myself' in t for t in seen), 'an excluded note reached the endpoint'
    keep, drop = sims[0]['keep_suggest'], [x for x in sims[0]['files'] if x != sims[0]['keep_suggest']]
    merged = (f / 'ferry.md').read_text() + '\n' + (f / 'boats.md').read_text()
    plan = f / 'plan.json'
    item = {'id': sims[0]['id'], 'action': 'merge', 'keep': keep, 'drop': drop, 'merged_text': merged, 'reason': 'same'}
    plan.write_text(json.dumps({'items': [item]}))
    rc, out, err = run('check', plan, settings=s)
    assert rc == 0, out + err
    item['merged_text'] = (f / 'ferry.md').read_text()
    plan.write_text(json.dumps({'items': [item]}))
    rc, out, err = run('check', plan, settings=s)
    assert rc == 1 and 'drops "07" from boats.md' in out


def test_similar_down_endpoint_is_skipped_out_loud(demo, tmp_path):
    s = tmp_path / 'settings.json'
    s.write_text(json.dumps({'embed_url': 'http://localhost:9/v1', 'embed_model': 'any'}))
    rc, out, err = run('plan', demo, settings=s)
    assert rc == 0, err
    doc = plan_of(demo)
    assert {'same', 'near', 'conv', 'name'} <= {c['kind'] for c in doc['candidates']}
    assert doc['skipped'] and doc['skipped'][0].startswith('similar: skipped')
    assert 'similar: skipped' in err


def test_relative_wiki_rename_follows_and_undo_restores(tmp_path):
    f = tmp_path / 'notes'
    (f / 'a').mkdir(parents=True)
    (f / 'b').mkdir()
    (f / 'b/Old Note.md').write_text('# Old\n\nBody.\n')
    linker = '[[../b/Old Note]] and [[a/../b/Old Note|x]] and [[../b/Old Note.md#Top]]\n'
    (f / 'a/linker.md').write_text(linker)
    before = snapshot(f)
    run('plan', f)
    c = next(c for c in plan_of(f)['candidates'] if c['files'] == ['b/Old Note.md'])
    plan = tmp_path / 'plan.json'
    item = {'id': c['id'], 'action': 'rename', 'from': 'b/Old Note.md', 'to': 'old-note.md', 'reason': 'rule'}
    plan.write_text(json.dumps({'items': [item]}))
    rc, out, err = run('apply', plan, '--yes', '--candidates', f / 'candidates.json', '--folder', f)
    assert rc == 0, out + err
    assert (f / 'a/linker.md').read_text() == '[[../b/old-note]] and [[b/old-note|x]] and [[../b/old-note#Top]]\n'
    journal = next(f.glob('organize-journal-*.json'))
    assert run('undo', journal)[0] == 0
    after = {k: v for k, v in snapshot(f).items() if not k.startswith('organize-journal') and k != 'candidates.json'}
    assert after == {k: v for k, v in before.items()}


def test_similar_down_short_response_is_skipped_not_silent(tmp_path, embed_server):
    url, seen = embed_server
    seen.short.append(True)
    f = meaning_folder(tmp_path)
    s = tmp_path / 'settings.json'
    s.write_text(json.dumps({'embed_url': url, 'embed_model': 'any', 'exclude': ['private']}))
    rc, out, err = run('plan', f, settings=s)
    assert rc == 0, err
    doc = plan_of(f)
    assert 'similar' not in {c['kind'] for c in doc['candidates']}
    assert doc['skipped'] and 'got' in doc['skipped'][0] and 'similar: skipped' in err


def test_similar_on_sends_the_key_named_by_embed_key_env(tmp_path, embed_server):
    url, seen = embed_server
    f = meaning_folder(tmp_path)
    s = tmp_path / 'settings.json'
    s.write_text(json.dumps({'embed_url': url, 'embed_model': 'any', 'embed_key_env': 'MY_EMBED_KEY'}))
    env = {'PATH': os.environ['PATH'], 'HOME': str(tmp_path), 'MY_EMBED_KEY': 'k123'}
    p = subprocess.run(
        [sys.executable, str(SCRIPT), 'plan', str(f), '--settings', str(s)], env=env, capture_output=True, text=True
    )
    assert p.returncode == 0, p.stderr
    assert seen.auth and set(seen.auth) == {'Bearer k123'}
    assert 'k123' not in (f / 'candidates.json').read_text() + p.stdout + p.stderr


def test_similar_chunks_never_exceed_the_size():
    mod = load_module()
    text = 'Short intro.\n\n' + 'x' * 10000 + '\n\nTail paragraph.\n'
    parts = mod.chunks(text, size=1500)
    assert parts and max(map(len, parts)) <= 1500
    assert ''.join(parts).replace('\n', '').count('x') == 10000
