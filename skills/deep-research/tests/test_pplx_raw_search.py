'''
pplx_raw_search.py: one call per unique site, everything saved, a short print, a clean exit without a key.
Offline: requests.post is stubbed.
'''

import json
import subprocess
import sys

import pytest

from conftest import SCRIPTS, load

pp = load('pplx_raw_search')


class Resp:
    def __init__(self, results):
        self._r = results

    def raise_for_status(self):
        pass

    def json(self):
        return {'results': self._r}


def fake_post(calls, per_site=12):
    def post(url, headers=None, json=None, timeout=None):
        calls.append({'url': url, 'headers': headers, 'body': json})
        site = json['search_domain_filter'][0]
        return Resp(
            [
                {
                    'title': f'{site} {n}',
                    'url': f'https://www.{site}/p{n}',
                    'snippet': 'word ' * 200,
                    'date': '2026-11-01',
                }
                for n in range(per_site)
            ]
        )

    return post


def run_main(monkeypatch, *argv):
    monkeypatch.setattr('sys.argv', ['pplx_raw_search.py', *argv])
    pp.main()


def test_two_groups_sharing_a_site_make_one_call_per_unique_site(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv('PERPLEXITY_API_KEY', 'test-key')
    calls = []
    monkeypatch.setattr(pp.requests, 'post', fake_post(calls))
    run_main(monkeypatch, '--domains', 'social+shop-social', 'q1', 'q2')
    sites = [c['body']['search_domain_filter'][0] for c in calls]
    assert len(sites) == len(set(sites)) == 8  # reddit.com and youtube.com appear in both groups
    assert all(c['body']['max_results'] == 20 for c in calls)
    assert all(c['body']['query'] == ['q1', 'q2'] for c in calls)
    assert calls[0]['headers']['Authorization'] == 'Bearer test-key'
    assert calls[0]['url'] == 'https://api.perplexity.ai/search'


def test_every_result_is_saved_but_only_show_per_site_is_printed(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv('PERPLEXITY_API_KEY', 'test-key')
    monkeypatch.setattr(pp.requests, 'post', fake_post([]))
    run_main(monkeypatch, '--domains', 'reddit.com,x.com', '--show', '3', 'q')
    out = capsys.readouterr().out
    saved = list((tmp_path / 'research/.raw').glob('*.json'))
    assert len(saved) == 1 and str(saved[0]) in out or saved[0].name in out
    data = json.loads(saved[0].read_text())
    assert {k: len(v) for k, v in data['results'].items()} == {'reddit.com': 12, 'x.com': 12}
    assert data['queries'] == ['q']
    assert out.count('\n- [') == 6  # 3 per site, 2 sites
    assert '2 calls, 24 results' in out
    assert len(max(out.splitlines(), key=len)) < 400  # snippets are cut


def test_raw_dir_comes_from_settings(monkeypatch, tmp_path):
    cfg = tmp_path / 's.json'
    cfg.write_text(json.dumps({'raw_dir': str(tmp_path / 'elsewhere'), '_help': 'ignored'}))
    monkeypatch.setenv('DEEP_RESEARCH_SETTINGS', str(cfg))
    monkeypatch.setenv('PERPLEXITY_API_KEY', 'test-key')
    monkeypatch.setattr(pp.requests, 'post', fake_post([]))
    run_main(monkeypatch, '--domains', 'x.com', 'q')
    assert list((tmp_path / 'elsewhere').glob('*.json')) and not (tmp_path / 'research').exists()


def test_a_named_settings_file_that_is_missing_stops_the_run(monkeypatch):
    monkeypatch.setenv('DEEP_RESEARCH_SETTINGS', 'nope.json')
    with pytest.raises(SystemExit) as e:
        run_main(monkeypatch, '--show-settings')
    assert 'does not exist' in str(e.value)


def test_user_settings_are_found_under_xdg(monkeypatch, tmp_path, capsys):
    d = tmp_path / 'cfg/agent-skills/deep-research'
    d.mkdir(parents=True)
    (d / 'settings.json').write_text(json.dumps({'research_dir': 'notes/'}))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'cfg'))
    run_main(monkeypatch, '--show-settings')
    shown = json.loads(capsys.readouterr().out)
    assert shown['research_dir'] == 'notes/' and shown['raw_dir'] == './research/.raw/'


def test_defaults_without_any_settings_file(monkeypatch, capsys):
    run_main(monkeypatch, '--show-settings')
    shown = json.loads(capsys.readouterr().out)
    assert shown['research_dir'] == './research/' and shown['settings_file'] == ''


def test_no_key_exits_2_with_a_message_and_no_traceback(tmp_path):
    env = {'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path)}
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / 'pplx_raw_search.py'), 'q'],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
    )
    assert r.returncode == 2
    assert 'PERPLEXITY_API_KEY is not set' in r.stderr and 'Traceback' not in r.stderr


def test_api_failure_exits_1_with_the_site_named(monkeypatch, capsys):
    monkeypatch.setenv('PERPLEXITY_API_KEY', 'test-key')

    def boom(*a, **k):
        raise pp.requests.ConnectionError('no route')

    monkeypatch.setattr(pp.requests, 'post', boom)
    with pytest.raises(SystemExit) as e:
        run_main(monkeypatch, '--domains', 'x.com', 'q')
    assert e.value.code == 1 and 'x.com' in capsys.readouterr().err
