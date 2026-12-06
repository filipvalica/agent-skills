---
name: deep-research
description: "Researches a question across many sources and writes a cited note: breaks it into sub-questions, searches each three ways (direct, recent, primary source), opens every page a claim rests on, ranks sources by authority instead of count, retries the gaps, links each claim to its exact page, then has a fresh reviewer re-read the cited pages and downgrade claims that say more than their source. Use when asked to research a topic, compare products or companies, find out what people say about something, verify a claim across sources, fill in a fact sheet, or when an answer needs sources and a plain web search would stop at snippets."
allowed-tools: Bash Read Write WebSearch WebFetch Agent
---

# Deep research

A method for questions with a findable answer: specs, prices, company facts, product landscape, what owners
and customers say, whether a claim holds. It spends tokens on opening pages, not on prose. Most misses come
from searches not run and pages not opened.

You use your own web search and page fetch. Two small scripts (relative to this skill's folder, Python 3.10+,
`requests` only for two of them) fill gaps your tools have: Reddit threads, a social-site index, and the
window-cutting for the final source check. Settings: `--settings FILE`, else `$DEEP_RESEARCH_SETTINGS`, else
`~/.config/agent-skills/deep-research/settings.json`, else the defaults in `settings.example.json`.
`scripts/pplx_raw_search.py --show-settings` prints what is in effect.

## Usage

```
/deep-research "<question>"                        # thorough, the default
/deep-research "<question>" --depth quick          # 2-3 searches, fast scan, no retry pass
/deep-research "<question>" --depth wide           # 4+ independent parts: one parallel subagent per part
/deep-research "<question>" --output <path>        # exact file or folder for the note
/deep-research "<question>" --tag <tag>            # file under this tag (needs tags_file in the settings)
/deep-research "<question>" --context <file>       # also compare the findings with what that file records
```

Budget: `thorough` is typically 25 to 45 tool calls; `wide` costs about twice that. Say which depth you are
running and why before you start.

## Step 0: Shape the question

1. Write today's date at the top of your working notes. Every "latest" or "current" claim is judged against it.
2. If the question is a fact sheet or template (a profile, a numbered field list), copy the fields into a
   checklist now. Every field ends filled with a cited source or as "unknown after retry" (Step 3b). No field
   may be left unknown on the first pass.
3. List the named companies, people, products and documents. They get the primary-source and recency searches
   in Step 2.

## Step 1: Decompose

Break the question into 3 to 5 independent sub-questions that together answer the whole (4 or more with
`--depth wide`). State them before searching. For each, note:

- **Who would publish this first?** A company's pricing or press page, a registry, an award body, a job
  posting, the author's own post or talk, a standards body. That is the primary source to find.
- **How fast it changes.** Prices, ownership, leadership, product status and news change in months;
  definitions and history do not.

## Step 2: Search, then open

Per sub-question (`thorough` and `wide`), run three searches and never bundle sub-questions:

1. **Direct**: specific terms, names, domain vocabulary.
2. **Recency**: the same with the current month and year, or "announced", "acquired", "shut down", "price change".
3. **Primary source**: aimed at whoever publishes it first (Step 1). Many search tools ignore `site:`; if
   yours does, name the publisher in the query. For people: what they wrote or said themselves.

Then **open the pages** behind every load-bearing claim (a number, date, name, price, anything a
recommendation rests on) with your page fetch. A search snippet is a lead, not evidence: a claim seen only
in a snippet is tagged `[snippet only]` and cannot be CONFIRMED. Re-read a page that comes back empty or as a
bot check; never click through one. JSON and XML APIs (package registries, catalogs, open data) count and are
often the most exact source. For each claim record the exact URL of the page that states it, the page's date
if visible, and its wording.

Optional upgrades, used only if you already have them: a fetch tool that tries several routes for stubborn
pages, a signed-in real browser for pages behind a login, Brave Search for `site:` queries. None is required.

**Reddit.** `scripts/reddit_fetch.py thread <url or id>` reads a thread and its comments through the free
Arctic Shift archive; `search --sub <subreddit> --query "<2-4 words>"` searches one subreddit (every word
must match); `sub <subreddit>` lists recent posts. A search with no `--sub` needs `BRAVE_API_KEY` and is
skipped with a message without it, so find thread URLs with your own search instead. The script waits out
rate limits itself (at most 90 seconds a call, the limit is per IP) so send Reddit calls one at a time. Exit
2 means no data: not proof the thread does not exist.

**Social index, once per run (optional).** With `PERPLEXITY_API_KEY` set, run
`scripts/pplx_raw_search.py --domains social "<q1>" ... "<q5>"`. It makes one Search API call per
whitelisted site (about $0.04 for all eight), prints the top 5 per site and saves every result as JSON under
`raw_dir`. It returns raw results, not a written answer; do not use Perplexity's answer models (Sonar), which summarize instead of quoting. It reaches LinkedIn, X, YouTube and Reddit posts a plain fetch cannot. Without the key it exits 2
with a message: skip the step and say in the report that it was not run. The Reddit snippets it returns are
paraphrased: quote only from the real thread (`reddit_fetch.py thread <id>`), and tag a claim seen only in a
snippet `[snippet only]`. Shopping questions can add `--domains general+tools` (groups are listed in the
script).

**Sentiment sub-questions** (how customers rate a product, service or company): check whether a regulator
or ombudsman publishes complaint data for that kind of company (insurance departments, consumer finance,
transport, vehicle safety agencies) and read it first. It is one voice among several: it counts complaints
filed, not how well claims went, so weigh it next to user reports, never in place of them. Then read the
users: Reddit, forums, owner reviews, one and two stars first.

**`--depth wide`.** Spawn one subagent per sub-question in a single message so they run in
parallel. Give each the sub-question, the Step 0 date and entities, this whole step, and: "return notes as
text (do not write files): each claim with its exact URL, the page date, and the page's own wording for every
number. List any URL you could not open." Then do Steps 3 to 6 yourself. Copy numbers exactly as the notes
give them with their URL; never derive or round one without labelling it "(my arithmetic)". There is no
separate writer step, because a writer working from summaries is where numbers drift from their source.

## Step 3: Triangulate

1. **Agreement.** Supported by 2 or more independent sources, or by one primary source you opened: CONFIRMED.
2. **Contradiction.** Flag both positions. Resolve by authority, not count: primary (the company's own filing,
   pricing page or release, a registry, the author's own words) beats trade press, which beats aggregators,
   SEO pages and vendor blogs. Say which you chose and why.
3. **Recency.** For each entity ask whether anything newer than your newest source could change the answer
   (ownership, shutdown, rename, price, leadership). If the newest source is over 6 months old for a
   fast-changing field, run one more recency search. The usual failure is an old sale, revenue or fleet
   figure presented as current.
4. **Gaps.** No good hits: UNVERIFIED, saying what is missing. Then Step 3b.

### Step 3b: Retry the gaps (thorough and wide)

For every UNVERIFIED claim, empty checklist field, or field answered only from the subject's own marketing:
run one more search aimed at the primary source for that field, and open what it finds. Typical targets: an
award body's winners page, a certification register, the company's press or compliance page, a company
registry, the vendor's pricing page. Only after this may a field read "unknown after retry".

## Step 4: Compare with context (only with --context)

Read the file. Does any finding contradict what it records, update it, or invalidate it? State conflicts
directly: "Search found X; the file records Y: consider updating."

## Step 5: Synthesis

**Citation rule.** Every claim carries an inline markdown link to the exact page that states it:
`[short title](https://exact/url)`. Not a bare URL, not a search page, not a directory root, not a URL
template. One link per page, even when two claims share it. Step 6 can only check what is linked this way.
Label your own reasoning "(inference)" and your own sums "(my arithmetic)".

Write the note in this structure (no front matter):

```
## Deep Research: <question>
Date: <today>
Depth: <quick|thorough|wide> | Searches: N | Pages opened: M | Could not open: C | Snippet-only claims: D | Social index: <run|skipped>

### Key Findings
- [CONFIRMED] <finding> ([title](url), [title](url))
- [UNVERIFIED] <claim>: one source, or snippet only ([title](url))
- [CONFLICT] <topic>: [A](url) says X; [B](url) says Y. Chose <A|B> because <authority/date>.

### Field checklist (template questions only)
- <field>: <value> ([title](url)) | unknown after retry (searched: <what>)

### Context delta (with --context only)
- <what changed, what was confirmed, what conflicts>

### Recommended actions
- <1 to 3 specific next steps>

### Source list
- [Title](url) (page date): key claim extracted
```

## Step 6: Source check, then close the loop (every depth)

Write the note to a file first (see Saving the note). Links that work are not claims that hold: in one
checked ledger, 21 of 68 claims said more than their page did. The check is a fresh reviewer who has not
seen your conclusions.

1. Run `python3 scripts/source_check.py <note.md>`. It makes no model call. It picks up to 8 linked claims
   (sentences with numbers first; `--claims FILE` takes your own `[{"claim", "url"}]`), fetches each cited
   page, and prints JSON: for every claim a `status` of `fetched` (with a `window`: the paragraphs of the page
   that share the claim's words and numbers), `no_match` (page read, nothing in it resembles the claim) or
   `unreachable` (page could not be read; `--jina` also tries a reader proxy). Exit 0 even with unreachable
   pages, 2 for a bad note path.
2. Spawn a fresh subagent. Give it only the JSON (claims and windows), never the note, and these rules:

   > You are a skeptical fact checker. For each claim, read ONLY its window and decide: **confirmed** (the
   > window says this, with this number), **overstated** (it supports a weaker, narrower or different
   > version; say what it actually says), or **unsupported** (the window does not contain it). Default to
   > overstated when the source supports only part of the claim. A window is a relevance-ranked cut of the
   > page, so "not in the window" means unsupported, not wrong. A claim whose status is `unreachable` stays
   > unreachable; never confirm it. Reply with JSON only: `[{"i": <number>, "status": "...", "note": "<what
   > the source actually says, one line; empty if confirmed>"}]`.

3. Append a `## Source check` section to the note: the date, the tally, and one line per claim as
   `- **<status>**: <claim> ([title](url)) Source says: <note>`.
4. Close the loop, claim by claim:
   - **overstated**: rewrite the claim above to the reviewer's wording.
   - **unsupported, no_match or unreachable**: open the page yourself (a window can miss on long listings and
     script-built pages). If it does say it, keep the claim and write "(verified by hand)" under the check. If
     not, find another source, tag it `[unverified from primary]`, or remove it.

In your reply, lead with what did not survive. Then name any page that could not be opened and which claim
rested on it. The reader sees the result, not the run.

If a subagent runs this skill and cannot write files, it returns the full report text starting at
`## Deep Research`, and the parent writes it and runs Step 6.

## Saving the note

Every run saves a file named `<slug>-YYYY-MM-DD.md` (the slug is the question in 3 to 6 lowercase words).
Read `research_dir` and `tags_file` from the settings (`scripts/pplx_raw_search.py --show-settings`).

1. `--output` given: use that path; a folder gets the filename above.
2. `tags_file` empty: write to `research_dir`.
3. `tags_file` set: it is a JSON tree of tags (nested keys are sub-tags, `null` is a leaf, keys starting with
   an underscore are notes). Use `--tag` if given, else pick the most specific tag the question is ABOUT, not
   who asked. The folder is `<research_dir>/<tag>/research/`. If the tag is not in the file, ask; never
   create a folder outside the taxonomy.

Create the folder if it is missing, and state the path (and tag) in the reply.

## Try it

`demo/question.txt` holds an invented question and `demo/sample-note.md` a finished note with its source
check, so you can see the shape. The pages it cites are `example.com` stand-ins, so running `source_check.py`
on it reports them unreachable, which is the correct result.
