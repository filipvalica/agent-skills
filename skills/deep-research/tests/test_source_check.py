'''
source_check.py: each claim gets the paragraphs of its page that hold its number; a page that cannot
be read is "unreachable", never confirmed; and nothing here calls a model. Offline: fetch is stubbed.
'''

import json
import subprocess
import sys

import pytest

from conftest import SCRIPTS, load

sc = load('source_check')

NOTE = '''## Deep Research: test
- [CONFIRMED] The Model A battery lasts 14 hours in the lab test ([Lab page](https://example.com/lab)).
- [CONFIRMED] The Model B costs $249 at launch ([Store page](https://example.com/store)).
- [UNVERIFIED] The vendor says Model C ships in spring ([Vendor page](https://example.com/gone)).
- Plain claim with no link at all about something else entirely.

### Source list
- [Lab page](https://example.com/lab) (2026-03): battery figure
'''

LONG = '\n\n'.join(
    f'Filler paragraph number {n} about nothing relevant to the question asked here at all.' for n in range(400)
)
PAGES = {
    'https://example.com/lab': LONG
    + '\n\nIn our test the Model A battery lasted 14 hours at medium brightness.\n\n'
    + LONG,
    'https://example.com/store': 'Store front page. ' * 30
    + '\n\nModel B launch price: $249 with the stand included.\n\nUnrelated shipping notes ' * 3,
    'https://example.com/gone': '',
}


def stub_fetch(url):
    return PAGES[url]


def test_each_claim_gets_the_paragraphs_holding_its_number():
    out = sc.check(NOTE, fetch_fn=stub_fetch)
    by_url = {r['url']: r for r in out}
    assert len(out) == 3  # the unlinked sentence and the source list are not claims
    lab = by_url['https://example.com/lab']
    assert lab['status'] == 'fetched' and 'lasted 14 hours' in lab['window']
    assert len(lab['window']) < 5200 and len(LONG) > 30000  # the number was deep in a long page
    assert '$249' in by_url['https://example.com/store']['window']


def test_unreachable_page_is_reported_unreachable_never_confirmed():
    out = sc.check(NOTE, fetch_fn=stub_fetch)
    gone = next(r for r in out if r['url'].endswith('/gone'))
    assert gone['status'] == 'unreachable' and gone['window'] == ''
    assert all(r['status'] in ('fetched', 'no_match', 'unreachable') for r in out)  # the script never grades


def test_page_read_but_unrelated_is_no_match():
    out = sc.check(
        '- The Zebra quartz clock measures 99 millimetres wide ([Page](https://example.com/p)).',
        fetch_fn=lambda u: 'Entirely different subject matter about rivers and bridges. ' * 20,
    )
    assert out[0]['status'] == 'no_match'


def test_numbered_claims_come_first_and_max_claims_caps():
    text = '\n'.join(
        f'- Claim {"abcde"[n]} says something worth checking here ([Page](https://example.com/{n})).' for n in range(5)
    )
    text += '\n- The late claim holds 42 units in stock today ([Page](https://example.com/9)).'
    out = sc.check(text, max_claims=2, fetch_fn=lambda u: '')
    assert len(out) == 2 and '42' in out[0]['claim']


def test_each_page_is_fetched_once():
    calls = []
    text = (
        '- First claim about the 14 hour battery life figure ([P](https://example.com/p)).\n'
        '- Second claim about the 3 year warranty term ([P](https://example.com/p)).'
    )
    sc.check(text, fetch_fn=lambda u: calls.append(u) or 'x')
    assert calls == ['https://example.com/p']


def test_own_claims_file_replaces_the_automatic_pick():
    out = sc.check(
        '', claims=[{'claim': 'Model B costs $249', 'url': 'https://example.com/store'}], fetch_fn=stub_fetch
    )
    assert out[0]['claim'] == 'Model B costs $249' and '$249' in out[0]['window']


def test_fetch_reads_json_and_text_pages_and_skips_binary(monkeypatch):
    class R:
        def __init__(self, ctype, text, ok=True):
            self.headers, self.text, self.ok = {'content-type': ctype}, text, ok

    body = 'word ' * 60
    seen = []

    def get(url, timeout=None, headers=None):
        seen.append(url)
        return (
            {
                'https://a.test/api': R('application/json', body),
                'https://a.test/pdf': R('application/pdf', body),
                'https://a.test/404': R('text/html', body, ok=False),
            }[url]
            if 'r.jina.ai' not in url
            else R('text/plain', body)
        )

    monkeypatch.setattr('requests.get', get)
    assert sc.fetch('https://a.test/api').split() == ['word'] * 60
    assert sc.fetch('https://a.test/pdf') == ''
    assert sc.fetch('https://a.test/404') == '' and not any('jina' in u for u in seen)  # the reader proxy is opt-in
    assert sc.fetch('https://a.test/404', jina=True) != ''


def test_cli_prints_json_and_makes_no_model_call(tmp_path, monkeypatch, capsys):
    note = tmp_path / 'n.md'
    note.write_text(
        NOTE + '\n## Source check\n\nold section\n- **confirmed**: Model Z is 1 ([x](https://example.com/z))\n'
    )
    monkeypatch.setattr(sc, 'fetch', lambda url, jina=False: PAGES[url])
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: pytest.fail('no subprocess, so no claude -p'))
    monkeypatch.setattr('sys.argv', ['source_check.py', str(note)])
    sc.main()
    data = json.loads(capsys.readouterr().out)
    assert [c['status'] for c in data['claims']] == [
        'fetched',
        'fetched',
        'unreachable',
    ]  # the old section's claim is not re-read


def test_script_imports_no_model_client():
    src = (SCRIPTS / 'source_check.py').read_text()
    for banned in ('anthropic', 'openai', 'claude -p', 'subprocess', 'claude_headless'):
        assert banned not in src


def test_cli_bad_path_exits_2(tmp_path):
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / 'source_check.py'), str(tmp_path / 'missing.md')], capture_output=True, text=True
    )
    assert r.returncode == 2 and 'Traceback' not in r.stderr


def test_demo_note_pages_are_unreachable_offline(monkeypatch, capsys):
    demo = SCRIPTS.parent / 'demo/sample-note.md'
    out = sc.check(demo.read_text().split('## Source check')[0], fetch_fn=lambda u: '')
    assert out and all(r['status'] == 'unreachable' for r in out)
