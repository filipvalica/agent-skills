'''
reddit_fetch.py retry rules and the key-less search path. Offline: urlopen and sleep are stubbed.

Guards the failure that made Reddit look dead in research runs: a 429 or 422 burst from Arctic Shift
used up three retries in about 4 seconds, inside the same closed rate window.
'''

import io
import json
import urllib.error

import pytest

from conftest import load

rf = load('reddit_fetch')


def http_error(code, body, headers=None):
    return urllib.error.HTTPError('u', code, 'x', headers or {}, io.BytesIO(body.encode()))


class OK:
    def __init__(self, data=None):
        self.data = [{'id': 'abc'}] if data is None else data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps({'data': self.data}).encode()


def run(monkeypatch, replies, budget=90):
    '''Feed _get a list of replies (exceptions are raised); return (result, sleeps, calls).'''
    sleeps, calls = [], []

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(rf.urllib.request, 'urlopen', fake_urlopen)
    return rf._get('posts/search', {'subreddit': 'x'}, budget=budget, sleep=sleeps.append), sleeps, calls


def test_429_then_422_then_200_waits_the_header_and_retries(monkeypatch):
    replies = [
        http_error(429, '{"error":"Too many requests"}', {'x-ratelimit-reset': '7'}),
        http_error(422, '{"error":"Timeout. Maybe slow down a bit"}'),
        OK(),
    ]
    out, sleeps, calls = run(monkeypatch, replies)
    assert out == [{'id': 'abc'}]
    assert sleeps == [8, 3] and len(calls) == 3  # header seconds + 1, then the first short backoff


def test_retry_after_header_is_the_fallback_for_429(monkeypatch):
    out, sleeps, _ = run(monkeypatch, [http_error(429, 'slow', {'Retry-After': '4'}), OK()])
    assert out == [{'id': 'abc'}] and sleeps == [5]


def test_422_timeout_backs_off_in_short_steps(monkeypatch):
    def t():
        return http_error(422, '{"error":"Timeout. Maybe slow down a bit"}')

    out, sleeps, _ = run(monkeypatch, [t(), t(), t(), OK()])
    assert out == [{'id': 'abc'}] and sleeps == [3, 6, 10]


def test_repeated_failures_give_up_inside_the_cap(monkeypatch, capsys):
    replies = [http_error(429, 'x', {'x-ratelimit-reset': '30'}) for _ in range(10)]
    out, sleeps, calls = run(monkeypatch, replies)
    assert out is None
    assert sum(sleeps) <= 90 and len(calls) <= 4  # 31 + 31 + 31 > 90, so the third wait is refused
    assert 'arctic-shift failed' in capsys.readouterr().err


def test_network_errors_use_the_same_cap(monkeypatch):
    out, sleeps, _ = run(monkeypatch, [OSError('down')] * 10)
    assert out is None and sum(sleeps) <= 90


def test_bad_request_fails_at_once(monkeypatch, capsys):
    out, sleeps, calls = run(monkeypatch, [http_error(400, '{"error":"unknown parameter"}'), OK()])
    assert out is None and sleeps == [] and len(calls) == 1
    assert 'unknown parameter' in capsys.readouterr().err


def test_422_that_is_not_a_timeout_fails_at_once(monkeypatch):
    out, sleeps, calls = run(monkeypatch, [http_error(422, '{"error":"bad query"}'), OK()])
    assert out is None and sleeps == [] and len(calls) == 1


def test_resolve_id_forms():
    assert rf.resolve_id('https://www.reddit.com/r/x/comments/1abc2d/title/') == '1abc2d'
    assert rf.resolve_id('1abc2d') == '1abc2d'
    with pytest.raises(SystemExit):
        rf.resolve_id('not a ref!')


def test_fetch_thread_pages_comments_and_stops(monkeypatch):
    pages = {'posts/ids': [{'id': 't1', 'title': 'T'}], 'comments/search': [{'body': 'a', 'created_utc': 1}]}
    monkeypatch.setattr(rf, '_get', lambda path, params, **k: pages[path])
    post, comments = rf.fetch_thread('t1abc', 300)
    assert post['title'] == 'T' and len(comments) == 1


def test_search_without_sub_and_without_key_is_skipped_with_a_message(monkeypatch, capsys):
    monkeypatch.setattr(rf.urllib.request, 'urlopen', lambda *a, **k: pytest.fail('no network without a key'))
    monkeypatch.setattr('sys.argv', ['reddit_fetch.py', 'search', 'standing desk'])
    with pytest.raises(SystemExit) as e:
        rf.main()
    assert e.value.code == 2
    assert 'BRAVE_API_KEY' in capsys.readouterr().err


def test_search_without_sub_uses_brave_when_keyed(monkeypatch, capsys):
    monkeypatch.setenv('BRAVE_API_KEY', 'test-key')
    seen = []

    class Brave(OK):
        def read(self):
            return json.dumps(
                {
                    'web': {
                        'results': [
                            {
                                'url': 'https://www.reddit.com/r/desks/comments/abc123/best_desk/',
                                'title': 'Best desk',
                                'description': 'd',
                            },
                            {'url': 'https://example.com/not-reddit', 'title': 'x'},
                        ]
                    }
                }
            ).encode()

    def fake(req, timeout=None):
        seen.append((req.full_url, req.get_header('X-subscription-token')))
        return Brave()

    monkeypatch.setattr(rf.urllib.request, 'urlopen', fake)
    monkeypatch.setattr('sys.argv', ['reddit_fetch.py', 'search', 'standing desk'])
    rf.main()
    out = capsys.readouterr().out
    assert 'r/desks https://reddit.com/comments/abc123' in out and 'not-reddit' not in out
    assert seen[0][1] == 'test-key' and 'site%3Areddit.com' in seen[0][0]


def test_sub_listing_prints_posts(monkeypatch, capsys):
    monkeypatch.setattr(
        rf,
        '_get',
        lambda path, params, **k: [{'score': 3, 'num_comments': 2, 'title': 'Hi', 'subreddit': 's', 'id': 'q'}],
    )
    monkeypatch.setattr('sys.argv', ['reddit_fetch.py', 'sub', 's'])
    rf.main()
    assert '[3|2c] Hi' in capsys.readouterr().out
