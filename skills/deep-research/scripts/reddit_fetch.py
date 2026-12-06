#!/usr/bin/env python3
'''
reddit_fetch.py: free Reddit reads through the Arctic Shift archive API (no account, no key).

Why: reddit.com itself blocks scripted reads, and most fetch proxies get a block page. Arctic Shift
(https://arctic-shift.photon-reddit.com) is a maintained archive of Reddit with a near-real-time
API. It is a community project with no uptime promise, so treat it as one source among several and
never read an empty result as proof that a thread does not exist.

Arctic Shift searches inside ONE subreddit (or one user) at a time; there is no query across all of
Reddit. So "what does Reddit say about X" is a search-engine job, and this script turns a thread
URL or id into the post and its comments. Search without --sub finds threads through the Brave
Search API when BRAVE_API_KEY is set; without the key that step is skipped with a message.

Usage:
  reddit_fetch.py thread <url|id|/s/ shortlink> [--limit 300] [--json]
  reddit_fetch.py search --sub <subreddit> --query <text> [--limit 25] [--json]
  reddit_fetch.py search <text>          # no subreddit known: needs BRAVE_API_KEY
  reddit_fetch.py sub <subreddit> [--limit 25] [--after DATE] [--before DATE] [--json]

Exit codes: 0 done, 2 no data (archive down, thread too new or removed, search skipped),
1 bad reference. Rate limits are waited out inside the script, at most 90 seconds per call.
'''

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://arctic-shift.photon-reddit.com/api"
BRAVE_API = "https://api.search.brave.com/res/v1/web/search"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0 Safari/537.36"
PAGE = 100  # Arctic Shift caps a single response at 100 rows
TIMEOUT = 90
WAIT_BUDGET = 90  # seconds one call may spend waiting on retries, so a research run cannot hang


def _get(path, params, budget=WAIT_BUDGET, sleep=time.sleep):
    '''One Arctic Shift call, retried on what the API itself says is temporary.

    The host answers 429 "Too many requests" with an x-ratelimit-reset header (seconds until its
    per-minute window reopens), and 422 "Timeout. Maybe slow down a bit" when a full-text search
    runs long on its side. 429 waits out the window the header names; 422 timeout, 5xx and network
    errors retry after 3, 6, 10, 15, 20, 30 s (the 422 comes back in under a second and flips at
    random, so more short tries beat a few long ones); any other 4xx is a bad request and fails at
    once. Total waiting per call is capped at `budget` seconds.
    '''
    url = f"{API}/{path}?{urllib.parse.urlencode(params)}"
    waited, backoff = 0, [3, 6, 10, 15, 20, 30]
    while True:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return json.loads(r.read().decode("utf-8")).get("data")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:200]
            why = f"HTTP {exc.code} {body}"
            if exc.code == 429:
                wait = int(exc.headers.get("x-ratelimit-reset") or exc.headers.get("Retry-After") or 10) + 1
            elif exc.code >= 500 or (exc.code == 422 and "imeout" in body):
                wait = backoff.pop(0) if backoff else None
            else:
                wait = None
        except Exception as exc:  # network error or read timeout on a community host
            why, wait = str(exc), backoff.pop(0) if backoff else None
        if wait is None or waited + wait > budget:
            print(f"arctic-shift failed: {why}\n  {url}", file=sys.stderr)
            return None
        print(f"arctic-shift: {why.strip()}; retrying in {wait}s", file=sys.stderr)
        sleep(wait)
        waited += wait


def resolve_id(ref):
    '''Accept a bare id, a /comments/<id>/ permalink, or a /s/<id> shortlink.

    The /s/ form is what Reddit's share button produces and it carries no thread id. Resolving it
    is the one reddit.com request that still works headless: it redirects to the canonical
    permalink without serving a page body.
    '''
    ref = ref.strip()
    m = re.search(r"/comments/([a-z0-9]+)", ref)
    if m:
        return m.group(1)
    if "/s/" in ref:
        try:
            req = urllib.request.Request(ref, headers={"User-Agent": UA}, method="HEAD")
            with urllib.request.urlopen(req, timeout=30) as r:
                m = re.search(r"/comments/([a-z0-9]+)", r.url)
                if m:
                    return m.group(1)
        except Exception as exc:
            # If the followed permalink answers 403, the HTTPError still carries the resolved URL.
            m = re.search(r"/comments/([a-z0-9]+)", getattr(exc, "url", "") or "")
            if m:
                return m.group(1)
            print(f"could not resolve shortlink: {exc}", file=sys.stderr)
            sys.exit(1)
    if re.fullmatch(r"[a-z0-9]{5,10}", ref):
        return ref
    print(f"unrecognized thread reference: {ref}", file=sys.stderr)
    sys.exit(1)


def fetch_thread(ref, limit):
    tid = resolve_id(ref)
    posts = _get("posts/ids", {"ids": tid}) or []
    post = posts[0] if posts else None

    comments, cursor = [], None
    while len(comments) < limit:
        params = {"link_id": tid, "limit": min(PAGE, limit - len(comments))}
        if cursor is not None:
            params["after"] = cursor
        page = _get("comments/search", params)
        if page is None:  # a failed comments page must not end the loop silently
            print(f"warning: comments are incomplete, stopped after {len(comments)}", file=sys.stderr)
        if not page:
            break
        comments.extend(page)
        new_cursor = page[-1]["created_utc"]
        if new_cursor == cursor:  # no forward progress: stop rather than spin
            break
        cursor = new_cursor
        if len(page) < PAGE:
            break
    return post, comments


def discover(query):
    '''Threads across all of Reddit, found through Brave Search (site:reddit.com), as post-like dicts.

    Needs BRAVE_API_KEY. Returns None when the key is missing. Long queries can return nothing;
    shorten to the 3-5 words that matter. Read a hit with `thread <id>`.
    '''
    key = os.environ.get("BRAVE_API_KEY")
    if not key:
        return None
    url = f"{BRAVE_API}?{urllib.parse.urlencode({'q': f'site:reddit.com {query}', 'count': 20})}"
    req = urllib.request.Request(url, headers={"X-Subscription-Token": key, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        hits = json.loads(r.read().decode("utf-8")).get("web", {}).get("results", [])
    posts = []
    for hit in hits:
        m = re.search(r"reddit\.com/r/([^/]+)/comments/([a-z0-9]+)", hit.get("url", ""))
        if m:
            posts.append(
                {
                    "subreddit": m.group(1),
                    "id": m.group(2),
                    "title": hit.get("title", ""),
                    "score": "?",
                    "num_comments": "?",
                    "description": hit.get("description", ""),
                }
            )
    return posts


def render(post, comments):
    out = []
    if post:
        out.append(f"# {post.get('title', '(no title)')}")
        out.append(
            f"r/{post.get('subreddit')} · u/{post.get('author')} · "
            f"score {post.get('score')} · {post.get('num_comments')} comments (at archive time)"
        )
        out.append(f"https://reddit.com/comments/{post.get('id')}")
        body = (post.get("selftext") or "").strip()
        if body:
            out.append("\n" + body)
        if post.get("url") and not post.get("is_self"):
            out.append(f"\nlink: {post['url']}")
    out.append(f"\n---\n## Comments ({len(comments)} fetched)\n")
    for c in comments:
        body = (c.get("body") or "").strip()
        if body in ("[deleted]", "[removed]", ""):
            continue
        out.append(f"**u/{c.get('author')}** ({c.get('score')}): {body}\n")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description="Free Reddit reads via Arctic Shift")
    sub = ap.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("thread", help="post + comments for a thread URL/id/shortlink")
    t.add_argument("ref")
    t.add_argument("--limit", type=int, default=300)
    t.add_argument("--json", action="store_true")

    s = sub.add_parser("search", help="full-text search WITHIN one subreddit")
    s.add_argument("text", nargs="?", help="query, when no --sub is known (needs BRAVE_API_KEY)")
    s.add_argument("--sub", help="search inside this subreddit (Arctic Shift full text)")
    s.add_argument("--query")
    s.add_argument("--limit", type=int, default=25)
    s.add_argument("--json", action="store_true")

    r = sub.add_parser("sub", help="recent posts in a subreddit")
    r.add_argument("subreddit")
    r.add_argument("--limit", type=int, default=25)
    r.add_argument("--after")
    r.add_argument("--before")
    r.add_argument("--json", action="store_true")

    a = ap.parse_args()

    if a.cmd == "thread":
        post, comments = fetch_thread(a.ref, a.limit)
        if not post and not comments:
            print(
                "no data returned: Arctic Shift may be down, or the thread is too "
                "new or removed. An empty result is NOT proof the thread does not exist.",
                file=sys.stderr,
            )
            sys.exit(2)
        print(json.dumps({"post": post, "comments": comments}, indent=2) if a.json else render(post, comments))
        return

    if a.cmd == "search" and not (a.query or a.text):
        ap.error("search needs a query")
    if a.cmd == "search" and not a.sub:
        try:
            posts = discover(a.query or a.text)
        except Exception as exc:
            print(f"brave discovery failed: {exc}", file=sys.stderr)
            sys.exit(2)
        if posts is None:
            print(
                "search without --sub skipped: it needs BRAVE_API_KEY (Brave Search API). Name a "
                "subreddit with --sub instead, or find thread URLs with your own web search.",
                file=sys.stderr,
            )
            sys.exit(2)
        if not posts:
            print(
                "no reddit threads found by Brave; shorten the query to 3-5 words, or name a "
                "subreddit with --sub. Not proof that no thread exists.",
                file=sys.stderr,
            )
            sys.exit(2)
    elif a.cmd == "search":
        a.query = a.query or a.text
        params = {"subreddit": a.sub, "query": a.query, "limit": min(a.limit, PAGE), "sort": "desc"}
    else:
        params = {"subreddit": a.subreddit, "limit": min(a.limit, PAGE), "sort": "desc"}
        if a.after:
            params["after"] = a.after
        if a.before:
            params["before"] = a.before

    if not (a.cmd == "search" and not a.sub):
        posts = _get("posts/search", params)
    if posts is None:
        sys.exit(2)
    if not posts:  # the API answered; every word must match, so long queries come back empty
        print("0 posts matched. Try fewer words; not proof that no thread exists.", file=sys.stderr)
    if a.json:
        print(json.dumps(posts, indent=2))
    else:
        for p in posts:
            print(
                f"[{p.get('score')}|{p.get('num_comments')}c] {p.get('title')}\n"
                f"    r/{p.get('subreddit')} https://reddit.com/comments/{p.get('id')}"
            )


if __name__ == "__main__":
    main()
