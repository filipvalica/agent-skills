# agent-skills

Claude Code skills that hide names and numbers in a document before an AI reads it, turn files into Markdown, and keep a notes folder tidy.
They also work in other agents that read the [Agent Skills](https://agentskills.io) format.

Status: new. Settings keys may still change.

| Skill | What it does |
|---|---|
| [sanitize](skills/sanitize) | Swaps company, people, project and money values in a document for numbered placeholders before an AI reads it, and puts them back afterwards. |
| [convert](skills/convert) | Turns documents, scans and recordings into Markdown, cheapest tool first: pdftotext for PDFs with text, Docling for scans and Office files, Whisper for audio and video. |
| [organize-notes](skills/organize-notes) | Keeps a folder of Markdown notes tidy: a README index in each folder, a tag check against your fixed list, and merge proposals for duplicates. Never moves or deletes a note. |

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
Contoso Ltd has engaged Fabrikam Inc under contract CTE-4471902. Contact: Jane Roe, jane.roe@example.com.
{{Client-1}} has engaged {{Supplier-1}} under contract {{Ref-1}}. Contact: {{Person-1}}, {{Email-1}}.
```

The source file is never changed. The tool writes `<name> [sanitized].md` beside it and keeps the placeholder
map in a private state folder, so the copy can go to an AI, a contractor or a forum.

**Requires** Python 3.10+. Optional: `regex` (two look-behind rules), `openpyxl` / `xlrd` (workbooks),
`pdftotext` and [Docling](https://github.com/docling-project/docling) (PDF and Office files).

**Try it** from `skills/sanitize`:

```bash
cp demo/service-agreement.md /tmp/
python3 scripts/sanitize.py /tmp/service-agreement.md --dry-run   # writes to the runs folder only
python3 scripts/sanitize.py /tmp/service-agreement.md             # writes "/tmp/service-agreement [sanitized].md"
python3 scripts/sanitize.py --restore "/tmp/service-agreement [sanitized].md"
```

**Set it up for your own documents:**

1. Copy `settings.example.json` to `~/.config/agent-skills/sanitize/settings.json` and point `terms` at your own
   terms file, kept outside any repo.
2. Fill the terms file, one row per name to hide. Columns: `entity label alias Active source note`. All aliases of
   one entity share one number. Single words match case-sensitively plus their ALL-CAPS form, so "Glimmer" is
   hidden and "a glimmer of hope" is not. Multi-word aliases match in any case.
   - `Active=N` keeps a row off, for names that are also ordinary words. The report lists the ones that still
     appear so you can turn on the real ones.
   - `parent=<entity>` in the note turns an off row on in a document that also names that entity: a codename
     like "Lanternfish" is hidden in a Contoso document and left alone everywhere else.
   - Label `Keep` names something that must stay readable (a vendor, a public place) and is never taken for a
     person.
3. Optional: `python3 scripts/build_names.py` (needs `pip install names-dataset`) builds the first-name and
   surname lists for the person check. Without them, only people in your terms file are hidden.
4. Add a word as you go and keep it: `--term "Wavecrest=Project" --save-terms`.
5. Optional: `"sheet_csvs": true` also writes one sanitized CSV per workbook sheet, and
   `"drop_trailing_section": "## Related"` leaves a notes app's generated link list out of the copy.

**What it catches:** your terms; the [AIRedactX](https://github.com/filipvalica/airedactx) rules (secrets and
tokens, email, phone, IBAN, card numbers); `assets/rules.tsv` (URLs, contract and document numbers, amounts and
rates, tax, bank and PO numbers, discount percentages, seat counts, coordinates, export-control codes); any
rule files of your own listed under `rules` in the settings (same format, applied after these); and people
written "First [M.] Last" or "Last, First".

**Checks on every run:** a second pass over the output must change nothing; words from the folder name (usually
the client) that survive fail the run with exit 1; and the report, which holds real values and stays in the
runs folder, lists off terms that still appear and name-shaped pairs that were passed over.

**Own documents:** only documents that came from outside need sanitizing. `own_documents` in the settings skips
a file whose name matches a marker, whose creator is one of your people, or that is on a pinned list.

**Tests:** `python3 -m pytest skills/sanitize/tests -q`

## convert

Any document, scan or recording to Markdown, so an agent (or you) can read and search it, with the cheapest tool
that does the job:

| Input | Tool | Typical time |
|---|---|---|
| PDF with a text layer | `pdftotext -layout` | under a second |
| Scanned PDF, .docx, .pptx, .html | [Docling](https://github.com/docling-project/docling) (OCR, layout, tables) | 10 s to a few minutes |
| .txt | copied | instant |
| Audio and video | [Whisper](https://github.com/openai/whisper) | about real time on CPU |

On PDFs that already contain text, pdftotext is a hundred times faster than a layout model and keeps form values
on the same line as their labels. A PDF counts as a scan below 100 characters of text per page.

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
already have their Markdown are skipped, so it is safe to run from cron.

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
with the same name and different extensions (`notes.txt`, `notes.pdf`) share one `notes.md`; rename one first.

**Set it up:** copy `settings.example.conf` to `~/.config/agent-skills/convert/settings.conf` (or pass
`--settings=FILE`, or set `CONVERT_SETTINGS`) and uncomment what you change. `SKIP_NAME_PATTERNS` adds your own
filename markers to the shipped `[.ignore]` one, which always applies.

**Not handled:** spreadsheets (better as one CSV per sheet), photos and screenshots, and formats Docling does not
read (.doc, .ppt, .rtf, .epub). Convert those to .docx or .pptx first, for example with
`libreoffice --headless --convert-to docx`.

**Tests:** `python3 -m pytest skills/convert/tests -q` (needs `pypdf`; the demo test is skipped without Docling and
Whisper).

## organize-notes

Point it at a folder of Markdown notes. It keeps the folder tidy and changes nothing you wrote.

- **Index:** each folder's `README.md` gets a generated list of its notes between `organize:index` markers, placed above a `## Related` heading if there is one. Text outside the markers is never touched, and a second run writes nothing.
- **Tags:** notes with no tags, and tags that are not on your list, with the closest allowed tag.
- **Duplicates:** identical notes, near-duplicates (80% shared text by default) and a `.md` that was converted from a `.pdf`, `.docx` or `.pptx` beside it. Each proposal says which note to keep and which numbers, dates and URLs exist only in the other, so a merge loses nothing. Proposals go to `organize-report.md`; nothing is moved, merged or deleted.

Folders that are hidden, hold a `.ignore` file, sit inside a git checkout or `node_modules`, or match an `exclude` glob are skipped.

**Requires** Python 3.10+, nothing else.

**Try it** from `skills/organize-notes` on a copy of the demo:

```bash
cp -r demo /tmp/demo-notes
python3 scripts/organize.py --dry-run /tmp/demo-notes   # print what would change
python3 scripts/organize.py /tmp/demo-notes             # index, tags and dupes; report in /tmp/demo-notes/organize-report.md
python3 scripts/organize.py tags /tmp/demo-notes        # one pass: index, tags or dupes
```

Exit codes: 0 done, 1 findings (only with `--check`, for CI or cron), 2 bad usage or a named settings file that is missing.

**Set it up:** copy `settings.example.json` to `~/.config/agent-skills/organize-notes/settings.json` (or pass `--settings FILE`, or set `ORGANIZE_NOTES_SETTINGS`).

| Key | Default | |
|---|---|---|
| `tags_file` | none | your own tags, one per line, added to the shipped `assets/tags.txt` |
| `exclude` | `[]` | globs for folders or notes to skip, added to the built-in skips |
| `write_headers` | `false` | add `date`, `tags` and `source` to a note that has no header; an existing header is never edited |
| `near_dup` | `0.8` | shared share of text (5-word runs) that makes two notes near-duplicates |
| `index_heading` | `## In this folder` | heading above a newly created index block |

**Not handled:** moving or renaming files, wiki links, an AI pass over the notes, and files that are not Markdown (use convert first).

**Tests:** `python3 -m pytest skills/organize-notes/tests -q`

## Tested on

Ubuntu 24.04 with Claude Code 2.1.333: installed from this repo as a plugin, and both demos run from a fresh clone.
sanitize has 31 unit tests (`python3 -m pytest skills/sanitize/tests -q`), covering the demo end to end, each rule
stage, restore, and the settings errors. convert has 14 tests (`python3 -m pytest skills/convert/tests -q`),
covering the demo end to end (each file reaches pdftotext, Docling or Whisper), the skip, size and number guards,
an ignore marker above a named file, failed writes, the output cap and the settings lookup. organize-notes has 11 tests (`python3 -m pytest skills/organize-notes/tests -q`), covering the demo end to end, the index markers and its no-op second run, the skipped folders, duplicate proposals, headers and the exit codes. Anything else, including macOS and other agents, is untested.

## Get help

Open an issue with the bug form, using the demo files or made-up text. Security problems: [SECURITY.md](SECURITY.md).
Pull requests: [CONTRIBUTING.md](CONTRIBUTING.md). This is a one-person project. Replies can be slow.

Made by Filip Valica.

## License

MIT, see [LICENSE](LICENSE).
