#!/usr/bin/env python3
'''
source_check.py: fetch the pages a research note cites and cut out the passage around each claim.

Why: two sources repeating a claim does not mean either one read it right, and a link that opens
is not a claim that holds. A check that re-reads the cited page catches the claim that says more
than its source. This script is the code half of that check: it makes no model call. It prints
JSON for a fresh reviewer (a subagent that has not seen the note's conclusions) to grade.

Steps, all code:
  1. Claims: every sentence of the note that carries a markdown link, with that link as its
     source. Sentences with numbers come first; at most --max-claims are kept. Or pass your own
     list with --claims FILE, a JSON array of {"claim": "...", "url": "https://..."}.
  2. Fetch: a plain GET of each page once; --jina falls back to the r.jina.ai reader when that
     fails (it sends the URL to that service). A page that cannot be read is "unreachable",
     never "confirmed".
  3. Window: the paragraphs of the page that share the most words and numbers with the claim
     (numbers weigh 3x), in page order, capped, so a number deep in a long page still reaches
     the reviewer without sending the whole page.

Output (stdout): {"note": ..., "claims": [{"i", "claim", "url", "status", "window"}]} where status
is "fetched" (window holds the passage), "no_match" (page read, no paragraph shares the claim's
terms) or "unreachable". The reviewer grades each as confirmed, overstated, unsupported or
unreachable; SKILL.md has the rules.

  source_check.py <note.md> [--max-claims 8] [--claims FILE] [--jina] [--window-chars 5000]

Exit codes: 0 done (even when pages are unreachable), 2 bad usage or an unreadable note.
'''

import argparse
import html
import json
import re
import sys
from pathlib import Path

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"
WINDOW_CHARS = 5000
MARKER = "## Source check"
LINK = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")
SKIP_HEADINGS = ("source list", "sources", "source check")


def strip_tags(page):
    page = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", page)
    page = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>|</tr>", "\n", page)
    return html.unescape(re.sub(r"<[^>]+>", " ", page))


def fetch(url, jina=False, timeout=40):
    '''Page text, or "" when every route fails. JSON, XML and plain-text pages count too.'''
    import requests

    routes = [url] + (["https://r.jina.ai/" + url] if jina else [])
    for target in routes:
        try:
            r = requests.get(target, timeout=timeout, headers={"User-Agent": UA})
            ctype = r.headers.get("content-type", "html")
            if r.ok and any(t in ctype for t in ("html", "json", "xml", "text/plain")):
                text = strip_tags(r.text)
                if len(text.split()) > 40:
                    return text
        except Exception:  # a failed route falls through to the next, then "unreachable"
            pass
    return ""


def window(page, claim, limit=WINDOW_CHARS):
    '''The paragraphs of page most relevant to claim, in page order, up to limit chars.'''
    words = set(re.findall(r"[a-z]{4,}", claim.lower()))
    nums = set(re.findall(r"\d+(?:\.\d+)?", claim))
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", page) if len(p.strip()) > 30]
    scored = []
    for i, p in enumerate(paras):
        low = p.lower()
        s = sum(1 for w in words if w in low) + 3 * sum(1 for n in nums if n in p)
        if s:
            scored.append((s, i))
    keep, size = set(), 0
    for _, i in sorted(scored, reverse=True):
        if size + len(paras[i]) > limit:
            continue
        keep.add(i)
        size += len(paras[i])
    return "\n".join(paras[i] for i in sorted(keep))


def extract_claims(text, max_claims=8):
    '''(claim, url) pairs: each linked sentence of the note, number-bearing ones first.'''
    found, seen, skipping = [], set(), False
    for line in text.splitlines():
        head = re.match(r"#+\s*(.*)", line)
        if head:
            skipping = head.group(1).strip().lower().startswith(SKIP_HEADINGS)
        if skipping or not LINK.search(line):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z\[\"(])", line):
            for _, url in LINK.findall(sentence):
                claim = re.sub(r"^\s*(?:[-*>]|\d+\.)\s+", "", LINK.sub(r"\1", sentence)).strip()
                if (claim, url) not in seen and len(claim.split()) > 3:
                    seen.add((claim, url))
                    found.append((claim, url))
    found.sort(key=lambda c: not re.search(r"\d", c[0]))
    return found[:max_claims]


def check(text, claims=None, max_claims=8, fetch_fn=fetch, limit=WINDOW_CHARS):
    '''List of claim dicts with their windows. Pure apart from fetch_fn, which tests stub.'''
    pairs = [(c["claim"], c["url"]) for c in claims] if claims else extract_claims(text, max_claims)
    pages, out = {}, []
    for i, (claim, url) in enumerate(pairs):
        if url not in pages:
            pages[url] = fetch_fn(url)
        win = window(pages[url], claim, limit) if pages[url] else ""
        status = "unreachable" if not pages[url] else "fetched" if win else "no_match"
        out.append({"i": i, "claim": claim, "url": url, "status": status, "window": win})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("note", type=Path)
    ap.add_argument("--max-claims", type=int, default=8)
    ap.add_argument("--claims", type=Path, help="JSON array of {claim, url} instead of the automatic pick")
    ap.add_argument(
        "--jina", action="store_true", help="fall back to the r.jina.ai reader for pages a plain GET cannot read"
    )
    ap.add_argument("--window-chars", type=int, default=WINDOW_CHARS)
    a = ap.parse_args()
    try:
        text = a.note.read_text(encoding="utf-8")
        claims = json.loads(a.claims.read_text(encoding="utf-8")) if a.claims else None
    except (OSError, ValueError) as exc:
        print(f"cannot read input: {exc}", file=sys.stderr)
        sys.exit(2)
    if MARKER in text:
        print(
            f"note already has a '{MARKER}' section; the pages are checked against the claims above it.",
            file=sys.stderr,
        )
        text = text.split(MARKER)[0]
    results = check(text, claims, a.max_claims, lambda u: fetch(u, a.jina), a.window_chars)
    if not results:
        print(
            "no linked claims found: the note cites no [title](url) links, so there is nothing to check.",
            file=sys.stderr,
        )
    print(json.dumps({"note": str(a.note), "claims": results}, indent=1))


if __name__ == "__main__":
    main()
