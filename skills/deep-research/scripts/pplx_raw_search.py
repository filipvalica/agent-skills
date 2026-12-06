#!/usr/bin/env python3
'''
Raw Perplexity Search API results (no generated answer), one call per site.

Finds user posts and reviews on sites an ordinary page fetch cannot read (LinkedIn, X, retailer
review pages). Results are snippets from Perplexity's index, so they are leads: Reddit snippets
are paraphrased and prices can be stale. Open the page before quoting.

Why one call per site at 20 results: max_results caps the whole filter, so in a shared list the
site with the most pages takes the slots, and the price is per request (about $0.005), not per
result. The full results go to a JSON file; stdout shows the top --show per site, because 20
results x 10 sites of snippets is far too much to read in one tool output.

Needs PERPLEXITY_API_KEY in the environment. Without it the script prints a message and exits 2,
so a research run can say the step was skipped and carry on.

  pplx_raw_search.py --domains social "q1" "q2" [--after MM/DD/YYYY] [--show 5]
  pplx_raw_search.py --show-settings        # print the resolved settings as JSON, then exit

Settings (JSON, first found wins): --settings FILE, $DEEP_RESEARCH_SETTINGS,
${XDG_CONFIG_HOME:-~/.config}/agent-skills/deep-research/settings.json, then the defaults below.
A named file that does not exist stops the run. Relative paths in settings resolve against the
current directory, so a project keeps its own research folder.

Exit codes: 0 done, 2 no API key or bad usage, 1 the API call failed.
'''

import argparse
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

API_BASE = "https://api.perplexity.ai"
DEFAULTS = {"research_dir": "./research/", "tags_file": "", "raw_dir": "./research/.raw/"}

DOMAINS = {
    # Social whitelist from an audit of 14 sites on 4 topics. Dropped: twitter.com (same site as
    # x.com), threads.net, facebook.com, quora.com (no results), tiktok.com (its own help pages),
    # mastodon.social (off topic).
    "social": [
        "reddit.com",
        "youtube.com",
        "x.com",
        "bsky.app",
        "threads.com",
        "instagram.com",
        "linkedin.com",
        "news.ycombinator.com",
    ],
    "shop-social": ["reddit.com", "youtube.com"],
    # Shopping research: "general" plus one topic group, at most 5 sites a group.
    "general": ["amazon.com", "costco.com", "walmart.com", "target.com", "ebay.com"],
    "tools": ["homedepot.com", "lowes.com", "harborfreight.com", "northerntool.com", "tractorsupply.com"],
    "home": ["homedepot.com", "lowes.com", "acehardware.com", "flooranddecor.com"],
    "maker-hardware": ["homedepot.com", "lowes.com", "acehardware.com", "mcmaster.com", "grainger.com"],
    "woodworking": ["rockler.com", "woodcraft.com"],
    "auto": ["autozone.com", "oreillyauto.com", "advanceautoparts.com", "rockauto.com"],
    "electronics": ["bestbuy.com", "newegg.com", "microcenter.com", "bhphotovideo.com"],
    "maker-electronics": ["adafruit.com", "pishop.us", "canakit.com", "sparkfun.com", "digikey.com"],
    "health": ["walgreens.com", "heb.com", "kroger.com"],
    "outdoor": ["rei.com"],
}


def find_settings(explicit=None):
    '''The settings file to use, or None for the defaults. A file that is named must exist.'''
    for how, c in (("--settings", explicit), ("$DEEP_RESEARCH_SETTINGS", os.environ.get("DEEP_RESEARCH_SETTINGS"))):
        if c:
            if not Path(c).expanduser().exists():
                raise SystemExit(f"{how} names {c}, which does not exist")
            return Path(c).expanduser().resolve()
    user = (
        Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "agent-skills/deep-research/settings.json"
    )
    return user.resolve() if user.exists() else None


def load_settings(explicit=None):
    '''Defaults overlaid with the settings file; keys that start with an underscore are notes.'''
    cfg = dict(DEFAULTS)
    path = find_settings(explicit)
    if path:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"{path}: cannot read settings ({exc})") from exc
        cfg.update({k: v for k, v in data.items() if not k.startswith("_")})
    cfg["settings_file"] = str(path) if path else ""
    return cfg


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("queries", nargs="*", help="1 to 5 search queries")
    p.add_argument(
        "--domains", default="social", help=f"groups joined by + ({', '.join(DOMAINS)}) or a comma list of sites"
    )
    p.add_argument("--after", help="published after MM/DD/YYYY")
    p.add_argument("--show", type=int, default=5, help="results printed per site (all are saved)")
    p.add_argument("--settings", help="settings JSON (see the module docstring for the lookup order)")
    p.add_argument("--show-settings", action="store_true", help="print the resolved settings and exit")
    a = p.parse_args()

    cfg = load_settings(a.settings)
    if a.show_settings:
        print(json.dumps(cfg, indent=1))
        return
    if not a.queries:
        p.error("give 1 to 5 queries")
    key = os.environ.get("PERPLEXITY_API_KEY")
    if not key:
        print(
            "PERPLEXITY_API_KEY is not set: social-index search skipped. Set it to turn the step "
            "on, or say in the report that it was not run.",
            file=sys.stderr,
        )
        sys.exit(2)

    sites = []
    for part in a.domains.split("+"):
        sites += [s for s in DOMAINS.get(part, part.split(",")) if s not in sites]

    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json"}
    by_site = {}
    for site in sites:
        body = {"query": a.queries[:5], "max_results": 20, "search_domain_filter": [site]}
        if a.after:
            body["search_after_date_filter"] = a.after
        try:
            r = requests.post(f"{API_BASE}/search", headers=headers, json=body, timeout=60)
            r.raise_for_status()
        except requests.RequestException as exc:
            print(f"perplexity search failed for {site}: {exc}", file=sys.stderr)
            sys.exit(1)
        by_site[site] = r.json().get("results", [])

    out_dir = Path(cfg["raw_dir"]).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps({"queries": a.queries, "results": by_site}, indent=1))
    print(f"{len(sites)} calls, {sum(map(len, by_site.values()))} results, all saved to {out}\n")
    for site, results in by_site.items():
        print(f"## {site}: {len(results)} results")
        for x in results[: a.show]:
            host = urlparse(x["url"]).netloc.removeprefix("www.")
            snippet = " ".join(x.get("snippet", "").split())[:300]
            print(f"- [{host} {x.get('date') or '?'}] {x['title']}\n  {x['url']}\n  {snippet}")
        print()


if __name__ == "__main__":
    main()
