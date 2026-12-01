---
name: organize-notes
description: "Keeps a folder of Markdown notes tidy: rebuilds a README index in each folder, checks note tags against a fixed list, and merges duplicate notes and fixes file names through a plan the agent writes, a script checks, and the user approves. Use when asked to organize, index, tidy, deduplicate, merge or rename notes, or check tags."
allowed-tools: Bash Read Write
---

# Organize notes

Run `scripts/organize.py` (relative to this skill's folder) on a folder of `.md` notes. Settings: `--settings FILE`,
else `$ORGANIZE_NOTES_SETTINGS`, else `~/.config/agent-skills/organize-notes/settings.json`; every key is in
`settings.example.json`. Exit codes: 0 done, 1 findings (`--check`) or a plan that fails `check`, 2 bad usage,
3 `apply` waiting for approval. Symlinked notes are left as they are.

```bash
scripts/organize.py --dry-run <folder>   # print what would change, write nothing
scripts/organize.py <folder>             # index, tags and plan (writes README blocks and candidates.json)
scripts/organize.py check plan.json      # validate the plan you wrote
scripts/organize.py apply plan.json      # lists the items, exit 3; add --yes once the user approves
scripts/organize.py undo organize-journal-<time>.json
```

1. Run `--dry-run` first on a folder you have not organized before and tell the user which READMEs would change.
2. Run it for real. `index` writes only between the `organize:index` markers in each README.md. `tags` lists notes with no tags and tags not on the list. `plan` writes `candidates.json` and changes no note.
3. Read `candidates.json`. Each candidate has an `id`, a `kind`, its `files` with hashes, and evidence: `same` (identical text), `near` (similar text, with `only_in_other`: the facts only the other note carries), `name` (the file name breaks the `naming` rule, with a `suggested` name; null when taken), `conv` (a converted copy of a `.pdf`, `.docx` or `.pptx`: regenerate it, never merge or rename it), and, only when `embed_url` is set, `similar` (same meaning in other words, with `matched_chunks` and `score`: read both notes in full; most are related notes that should stay apart). If `candidates.json` has a `skipped` list, tell the user which stage did not run.
4. Write `plan.json` next to `candidates.json`. Rubric: merge only when two notes say the same thing; the surviving text must carry every number, date, URL, `[[wiki link]]` and name from both; keep the note with the better title and the more complete text; rename only to the suggested name or a name that follows the rule. When unsure, leave the candidate out. Each item needs a one-line `reason`, and a file may appear in one item only.

```json
{"items": [
  {"id": "near-1a2b3c4d", "action": "merge", "keep": "workshop-bench-v2.md", "drop": ["workshop-bench.md"],
   "merged_text": "<the full new text of workshop-bench-v2.md, header included>", "reason": "same bench notes, v2 is newer"},
  {"id": "name-5e6f7a8b", "action": "rename", "from": "Winter Tool Checklist.md", "to": "winter-tool-checklist.md",
   "reason": "name breaks kebab-case"}
]}
```

5. Run `check plan.json`. It fails closed and names every problem: unknown ids, a file used twice, a rename target that exists or breaks the rule, a file changed since the plan, a merged text that lost a fact, a header that vanished. Fix the plan and run it again until it passes.
6. Show the user the items (`apply plan.json` prints them and exits 3) and wait for their approval. Do not pass `--yes` on your own.
7. `apply plan.json --yes` rewrites inbound `[[links]]`, `![[embeds]]` and relative markdown links, turns each merged-away note into a one-line stub that points to the survivor (nothing is deleted), and writes `organize-journal-<time>.json`. A renamed note keeps its old name in `aliases` when it has a header (or `write_headers` is on); otherwise a stub stays at the old path. Run `index` again afterwards. `undo` on the journal puts every file back byte for byte, and refuses if a file changed since.

Headers are off by default. With `"write_headers": true` a note that has no header gains `date`, `tags: []` and `source`; an existing header is only ever extended with an alias. Do not turn it on unless the user asks.
