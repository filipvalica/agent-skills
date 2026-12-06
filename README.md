# agent-skills

Claude Code skills that keep your second brain (your notes and files) organized and formatted for agent access. They work with agents that read the [Agent Skills](https://agentskills.io) format.

Status: new. Settings keys may still change.

| Skill | What it does |
|---|---|
| [sanitize](skills/sanitize) | Swaps company, people, project and money values in a document [regex rules] for numbered placeholders before an LLM reads it, and puts them back afterwards. |
| [convert](skills/convert) | Turns documents, scans and recordings into Markdown (.md) using existing open source tools, most token-efficient tool first: pdftotext for PDFs with text, Docling for scans and Office files, Whisper for audio and video ([poppler](https://gitlab.freedesktop.org/poppler/poppler), [Docling](https://github.com/docling-project/docling), [Whisper](https://github.com/openai/whisper)). |
| [organize-notes](skills/organize-notes) | Keeps a folder of Markdown notes tidy: a README index in each folder, a tag check against your fixed list of tags, and merges and renames duplicate files through a checked, approved plan with undo. Never deletes a note. |
| [organize-media](skills/organize-media) | Cleans up a library of books, audiobooks, music, downloads or a drive dump: finds junk, exact duplicates and scene-tagged names, moves files into a category tree, quarantines instead of deleting, and can undo the whole run. |
| [deep-research](skills/deep-research) | Researches a question across many sources and writes a note where every claim links to its exact page; a fresh reviewer then re-reads the cited pages and downgrades claims that say more than their source. |

## Install

In Claude Code:

```
/plugin marketplace add filipvalica/agent-skills
/plugin install agent-skills@filipvalica
```

Or copy one skill folder into `~/.claude/skills/` (for example `skills/sanitize` to `~/.claude/skills/sanitize`).

These skills run scripts on your machine. Read a skill's `SKILL.md` and scripts before you install it.

## Your settings

Each skill reads its settings from `~/.config/agent-skills/<skill>/` (or `$XDG_CONFIG_HOME/agent-skills/<skill>/`).
Every skill ships a `settings.example` file that runs its demo as is; copy it there and edit the copy. Your
settings and the private data they point to stay outside the repo, so pulling an update never touches them and
nothing of yours is ever committed.

## sanitize

Before you hand a sensitive document to an AI, swap the names that matter for numbered placeholders.
Afterwards, put the real values back into whatever the AI wrote.

```
Jane Roe sees Dr. John Doe at Lakeside Family Clinic. Insurer: Contoso Health, policy CTE-4471902. Email: jane.roe@example.com.
{{Person-1}} sees Dr. {{Person-2}} at {{Clinic-1}}. Insurer: {{Insurer-1}}, policy {{Ref-1}}. Email: {{Email-1}}.
```

The source file is never changed. The tool writes `<name> [sanitized].md` beside it and keeps the placeholder
map in a private state folder, so the copy can go to an AI, a doctor's portal or a forum.

**Requires** Python 3.10+. Optional: `regex` (two look-behind rules), `openpyxl` / `xlrd` (workbooks),
`pdftotext` and [Docling](https://github.com/docling-project/docling) (PDF and Office files).

**Try it** from `skills/sanitize`:

```bash
cp demo/medical-history.md /tmp/
python3 scripts/sanitize.py /tmp/medical-history.md --dry-run   # writes to the runs folder only
python3 scripts/sanitize.py /tmp/medical-history.md             # writes "/tmp/medical-history [sanitized].md"
python3 scripts/sanitize.py --restore "/tmp/medical-history [sanitized].md"
```

**Set it up for your own documents:**

1. Copy `settings.example.json` to `~/.config/agent-skills/sanitize/settings.json` and point `terms` at your own
   terms file, kept outside any repo.
2. Fill the terms file, one row per name to hide. Columns: `entity label alias Active source note`. All aliases of
   one entity share one number. Single words match case-sensitively plus their ALL-CAPS form, so "Glimmer" is
   hidden and "a glimmer of hope" isn't. Multi-word aliases match in any case.
   - `Active=N` keeps a row off, for names that are also ordinary words. The report lists the ones that still
     appear so you can turn on the real ones.
   - `parent=<entity>` in the note turns an off row on in a document that also names that entity: a name
     like "Willow" is hidden in a document about Jane Roe and left alone everywhere else.
   - Label `Keep` names something that must stay readable (a pharmacy, a public place) and is never taken for a
     person.
3. Optional: `python3 scripts/build_names.py` (needs `pip install names-dataset`) builds the first-name and
   surname lists for the person check. Without them, only people in your terms file are hidden.
4. Add a word as you go and keep it: `--term "Riverbend Orthopedics=Clinic" --save-terms`.
5. Optional: `"sheet_csvs": true` also writes one sanitized CSV per workbook sheet, and
   `"drop_trailing_section": "## Related"` leaves a notes app's generated link list out of the copy.

**What it catches:** your terms; the [AIRedactX](https://github.com/filipvalica/airedactx) rules (secrets and
API tokens, email, phone, IBAN, card numbers); `assets/rules.tsv` (URLs, contract and document numbers, amounts and
rates, tax, bank and PO numbers, coordinates, export-control codes); any rule files of your own listed under `rules` in the settings (same format, applied after these); and people
written "First [M.] Last" or "Last, First".

**Checks on every run:** a second pass over the output must change nothing; words from the folder's name that survive fail the run with exit 1; and the report, which holds real values and stays in the
runs folder, lists off terms that still appear and name-shaped pairs that were passed over.

**Own documents:** only documents that came from outside need sanitizing. `own_documents` in the settings skips
a file whose name matches a marker, that you or someone on your team created, or that's on a pinned list.

**Tests:** `python3 -m pytest skills/sanitize/tests -q`

**How I use it:** I pulled years of doctor's notes, lab results and insurance letters into one medical history
file, then sanitized it so an AI could help me read it without seeing my name, policy numbers or providers. I do
the same with tax papers, rental leases and bank statements before asking for help with a budget or a form. The
map stays on my machine, so I can put the real names back into whatever the AI writes.

## convert

Any document, scan or recording to Markdown, so an agent or you can read and search it, with the cheapest tool
that does the job:

| Input | Tool | Typical time |
|---|---|---|
| PDF with a text layer | `pdftotext -layout` | under a second |
| Scanned PDF, .docx, .pptx, .html | [Docling](https://github.com/docling-project/docling) (OCR, layout, tables) | 10 s to a few minutes |
| .txt | copied | instant |
| Audio and video | [Whisper](https://github.com/openai/whisper) | about real time on CPU |

On PDFs that already contain text, pdftotext is 100x faster than a layout model and keeps form values on the same line as their labels. A PDF counts as a scan below 100 characters of text per page.

**Requires** Linux or WSL (bash 4.3+, GNU find):

```bash
sudo apt install poppler-utils ffmpeg     # pdftotext, pdfinfo; ffmpeg for Whisper
pipx install docling                      # scans and Office files
pipx install openai-whisper               # audio and video
```

Either Python tool can be left out; files that need it are reported as `fail ... not installed`.

**Try it** from `skills/convert`:

```bash
scripts/convert.sh --dry-run demo    # what would happen
scripts/convert.sh demo              # convert
```

Output goes next to each source: `report.pdf` gives `report.md`, `call.mp4` gives `call.transcript.md`. Files that
already have their Markdown are skipped, so it's safe to run from cron.

| Flag | Default | |
|---|---|---|
| `--dry-run` | | list what each file would get, change nothing |
| `--jobs=N` | 2 | parallel conversions |
| `--max-size=MB` | 20 | skip larger documents (media exempt) |
| `--max-output=MB` | 25 | delete Markdown at or above this size |
| `--mem=SIZE` | none | shared RAM cap for Docling, e.g. `8G` (needs systemd) |
| `--settings=FILE` | | settings file to use instead of the default location |

Exit codes: 0 every file converted, skipped or dropped (output over the cap), 1 a file failed, 2 a usage or
settings error.

To skip a folder, put an empty `.ignore` file in it. To skip one file, put `[.ignore]` in its name. Two sources
with the same name and different extensions (`notes.txt`, `notes.pdf`) each keep their extension in the output
name (`notes.txt.md`, `notes.pdf.md`); a file alone with its name gets plain `notes.md`, and an existing
`notes.md` still counts as converted for both.

**Set it up:** copy `settings.example.conf` to `~/.config/agent-skills/convert/settings.conf` (or pass
`--settings=FILE`, or set `CONVERT_SETTINGS`) and uncomment what you change. `SKIP_NAME_PATTERNS` adds your own
filename markers to the shipped `[.ignore]` one, which always applies.

**Not handled:** spreadsheets (better as one CSV per sheet), photos and screenshots, and formats Docling doesn't
read (.doc, .ppt, .rtf, .epub). Convert those to .docx or .pptx first, for example with
`libreoffice --headless --convert-to docx`.

**Tests:** `python3 -m pytest skills/convert/tests -q` (needs `pypdf`; the demo test is skipped without Docling and
Whisper).

**How I use it:** scans, PDFs and Office files land in a folder that syncs from network shares and cloud backup as they're modified. A watcher runs convert over that folder, so each new file gets an LLM-friendly Markdown copy beside it.
Files that already have one are skipped, so the job stays cheap. My agent then searches and quotes the
Markdown instead of opening the originals.

## organize-notes

Point it at a folder of Markdown notes. It indexes and tag-checks without changing what you wrote, and it merges duplicates and fixes file names only through a plan your agent writes, a script checks and you approve.

- **Index:** each folder's `README.md` gets a generated list of its notes between `organize:index` markers, placed above a `## Related` heading if there's one. Text outside the markers is never touched, and a second run writes nothing.
- **Tags:** notes with no tags, and tags that aren't on your list, with the closest allowed tag.
- **Plan:** `plan` writes `candidates.json`: identical notes, near-duplicates (80% shared text by default), a `.md` converted from a `.pdf`, `.docx` or `.pptx` beside it, and names that break your naming rule (`kebab-case` or `date-prefix`). Each has a stable id, the files' hashes and its evidence, including the numbers, dates and URLs only the other note holds. No model runs by default.
- **Same meaning, other words (optional, off by default):** set `embed_url` to an embedding model you run yourself and `plan` also proposes notes that say the same thing in different words (`similar`). Text overlap catches copies; this catches the rest. On one 3,000-note folder it found 225 such pairs that text overlap missed. Each note is split into chunks, the chunks are embedded through any OpenAI-compatible `/v1/embeddings` endpoint, and two notes pair when chunks of theirs score at or above `similar` (cosine, default `0.9`). Excluded folders are never sent. If the endpoint is down, `plan` still writes everything else and records the stage under `skipped`. A small local model is enough and keeps the notes on your machine; the agent still judges every pair.
- **Check, apply, undo:** your agent reads the candidates and writes `plan.json` (`SKILL.md` has the rubric and schema): merge, or rename. `check` fails closed with a specific error per problem, including any number, date, URL, wiki link or name in a dropped note that the merged text lost. `apply` needs a passing check and your approval (`--yes`, else it lists the items and exits 3). It rewrites inbound `[[links]]`, `![[embeds]]` and relative markdown links, leaves a one-line stub where a note went (nothing is deleted), refuses a file changed since the plan and an existing target, and writes a journal. `undo` puts every file back byte for byte.

Folders that are hidden, hold a `.ignore` file, sit inside a git checkout or `node_modules`, or match an `exclude` glob are skipped.

**Requires** Python 3.10+, nothing else; `numpy` and an embeddings endpoint only with `embed_url` set.

**Try it** from `skills/organize-notes` on a copy of the demo:

```bash
cp -r demo /tmp/demo-notes
python3 scripts/organize.py --dry-run /tmp/demo-notes   # print what would change
python3 scripts/organize.py /tmp/demo-notes             # index, tags and plan; candidates in /tmp/demo-notes/candidates.json
python3 scripts/organize.py check /tmp/demo-notes/plan.json   # after your agent writes plan.json
python3 scripts/organize.py apply /tmp/demo-notes/plan.json --yes
python3 scripts/organize.py undo /tmp/demo-notes/organize-journal-*.json
```

Exit codes: 0 done, 1 findings (only with `--check`) or a plan that fails check, 2 bad usage or a named settings file that's missing, 3 apply waiting for approval.

**Set it up:** copy `settings.example.json` to `~/.config/agent-skills/organize-notes/settings.json` (or pass `--settings FILE`, or set `ORGANIZE_NOTES_SETTINGS`).

| Key | Default | |
|---|---|---|
| `tags_file` | none | your own tags, one per line, added to the shipped `assets/tags.txt` |
| `exclude` | `[]` | globs for folders or notes to skip, added to the built-in skips; a glob starting with `/` matches the path from the folder you name |
| `write_headers` | `false` | add `date`, `tags` and `source` to a note that has no header; an existing header is only ever extended with an alias |
| `near_dup` | `0.8` | shared share of text (5-word runs) that makes two notes near-duplicates |
| `embed_url`, `embed_model` | off | an OpenAI-compatible base URL (for example `http://localhost:11434/v1`) and model name; set both to turn on the `similar` stage |
| `embed_key_env` | none | the name of an environment variable holding the endpoint's key, sent as a bearer token |
| `similar` | `0.9` | chunk cosine that pairs two notes alike in meaning |
| `naming` | `kebab-case` | file-name rule: `kebab-case` or `date-prefix` (`2026-03-02-garden-plan`) |
| `index_heading`, `index_start`, `index_end`, `index_separator`, `index_empty_line`, `index_tags`, `title_keys` | organize defaults | shape of the index block and which header keys name a note |

**Not handled:** moving notes between folders, an AI judge inside the script (the agent that runs it supplies the judgment; the optional embedding model only finds pairs), and files that aren't Markdown (use convert first).

**Tests:** `python3 -m pytest skills/organize-notes/tests -q`

**How I use it:** my notes folder has hundreds of notes across professional development, hobbies, house stuff (appliance manuals, property records, recipes) and saved whitepapers
and research. organize-notes keeps an index at the top of each folder and flags notes with missing or
off-list tags. When the same article was saved twice, or a PDF and its Markdown copy both turn up, it proposes
the merge and I approve it.

## organize-media

Point it at a folder of books, audiobooks, music, downloads or a copied drive. The agent plans the clean-up, you approve it, and a journal lets you undo it.

- **Plan:** `plan` snapshots the folder and proposes junk (advert texts, `.url`, `.nfo`, `Thumbs.db`, zero-byte files), exact duplicates (by content, with the copy it keeps) and scene-tagged names. The agent edits that plan to add the category tree and to collapse folders that wrap a single file.
- **Check:** `check` fails closed on a path outside the snapshot, a file touched twice, an existing target, a changed extension, a kept copy that's also quarantined, and any file that changed since the plan.
- **Apply and undo:** nothing is deleted; junk and duplicates move to a flat quarantine folder in the library. `apply` asks for approval (`--yes`) and writes a journal; `undo` restores the tree exactly. `verify` proves every quarantined copy still has a twin.

Folders another tool manages (a TV or movie manager) go in the `exclude` setting and are never touched. `references/` holds the naming and sorting rules for books, audiobooks, music and downloads.

**Requires** Python 3.10+, nothing else.

**Try it** from `skills/organize-media` on a copy of the demo:

```bash
cp -r demo /tmp/demo-media
python3 scripts/organize.py inventory /tmp/demo-media
python3 scripts/organize.py --settings settings.example.json plan /tmp/demo-media --out /tmp/plan.json
python3 scripts/organize.py --settings settings.example.json check /tmp/plan.json
python3 scripts/organize.py --settings settings.example.json apply /tmp/plan.json --yes
python3 scripts/organize.py --settings settings.example.json undo /tmp/organize-media-journal-*.json --yes
```

Exit codes: 0 done, 1 check or verify failed, 2 bad usage or a named settings file that's missing, 3 approval needed.

**Set it up:** copy `settings.example.json` to `~/.config/agent-skills/organize-media/settings.json` (or pass `--settings FILE`, or set `ORGANIZE_MEDIA_SETTINGS`).

| Key | Default | |
|---|---|---|
| `exclude` | `[]` | globs, relative to the folder, for folders to leave alone |
| `quarantine_dir` | `_cleanup_quarantine` | folder name inside the library for junk and duplicates |
| `junk_names`, `junk_exts`, `junk_patterns` | `[]` | more junk, added to `assets/junk.json` |
| `release_tokens` | `[]` | more release-tag words, added to `assets/release-tokens.txt` |

**Not handled:** deleting, extracting archives, tag lookup from a music or book database, and near-duplicates (the same song at two bitrates); those are listed for a person to decide.

**Tests:** `python3 -m pytest skills/organize-media/tests -q`

**How I use it:** My ebook library grew over years of different devices (Nook, Kindle, direct purchases) and file types, with some duplicates and advert files mixed in. organize-media sorted them into a category tree, cleaned the names to author and title,
and put the junk and duplicate copies in a quarantine folder instead of deleting them.

## deep-research

Answers a question with sources you can check. The agent splits it into sub-questions, searches each three ways
(direct, recent, primary source), opens every page a claim rests on, ranks sources by authority instead of count,
and writes a note where each claim links to the exact page that states it. Then a fresh reviewer re-reads the
cited pages and downgrades claims that say more than their source.

**Requires** Python 3.10+ and `requests`. The agent uses its own web search and page fetch. Optional:
`PERPLEXITY_API_KEY` (a one-call-per-site index of LinkedIn, X, YouTube and Reddit posts, about $0.04 a run;
skipped with a message without it) and `BRAVE_API_KEY` (find Reddit threads without naming a subreddit).

**Try it** from `skills/deep-research`:

```bash
python3 scripts/reddit_fetch.py sub AskReddit --limit 3           # free Reddit reads, no key
python3 scripts/pplx_raw_search.py --show-settings                 # the settings in effect
python3 scripts/source_check.py demo/sample-note.md                # windows around each cited claim (the demo pages are example.com stand-ins, so they read as unreachable)
```

`demo/question.txt` is an invented question and `demo/sample-note.md` the finished note with its source check.

**Set it up for your own notes:** copy `settings.example.json` to `~/.config/agent-skills/deep-research/settings.json`.
`research_dir` is where notes are saved (default `./research/`), `tags_file` is an optional JSON tree of tags so
each note is filed under `<research_dir>/<tag>/research/`, and `raw_dir` holds the saved social-index results.

**What the scripts do:** `reddit_fetch.py` reads threads and subreddit searches through the Arctic Shift archive
and waits out its rate limits; `pplx_raw_search.py` makes one Perplexity Search API call per site and saves every
result; `source_check.py` fetches the cited pages and cuts the passage around each claim. None of them calls a
model: the source check is graded by a subagent the agent spawns, with the rules in `SKILL.md`.

**Tests:** `python3 -m pytest skills/deep-research/tests -q`

**How I use it:** a typical Perplexity Sonar call gives one answer with citations, and the cited page doesn't always
match what it reported. This skill searches each sub-question three ways (direct, recent and primary source), opens every page it cites,
and has a second reviewer check each claim against its page. In my own test on 4 questions it beat or tied every
other option, Perplexity's deep research included, on 3. Perplexity still has a place here, as a cheap index of social posts, since those tend to sit behind a bot wall.

## Tested on

Ubuntu 24.04 with Claude Code 2.1.333: installed from this repo as a plugin, and every demo runs from a fresh clone.
sanitize has 30 unit tests (`python3 -m pytest skills/sanitize/tests -q`), covering the demo end to end, each rule
stage, restore, and the settings errors. convert has 15 tests (`python3 -m pytest skills/convert/tests -q`),
covering the demo end to end (each file reaches pdftotext, Docling or Whisper), the skip, size and number guards,
an ignore marker above a named file, failed writes, the output cap and the settings lookup. organize-notes has 26 tests (`python3 -m pytest skills/organize-notes/tests -q`), covering the demo end to end, the index markers and its no-op second run, the skipped folders, the plan, the optional meaning match against a stub endpoint (off, on, down), the lossless check, apply with its links and stubs (relative wiki links included), undo, headers and the exit codes. organize-media has 16 tests (`python3 -m pytest skills/organize-media/tests -q`), covering the demo plan, the unsafe edits `check` names, approval, a changed file, the quarantine and `verify`, and an undo that restores the tree byte for byte. deep-research has 31 tests (`python3 -m pytest skills/deep-research/tests -q`), covering the Arctic Shift retry rules, the one-call-per-site index search and its no-key exit, the claim windows and unreachable pages, and the settings lookup, all with the network stubbed. Anything else, including macOS and other agents, is untested.

## Get help

Open an issue with the bug form, using the demo files or made-up text. Security problems: [SECURITY.md](SECURITY.md).
Pull requests: [CONTRIBUTING.md](CONTRIBUTING.md). You're also welcome to email me with suggestions at me@filipvalica.com. This is a one-person project, so my replies might be slow.

Made by Filip Valica.

## License

MIT, see [LICENSE](LICENSE).
