---
name: organize-notes
description: "Keeps a folder of Markdown notes tidy without moving anything: rebuilds a README index in each folder, checks note tags against a fixed list, and writes merge proposals for identical notes, near-duplicates and converted copies. Use when asked to organize, index, tidy or deduplicate a notes folder, check tags, or find duplicate notes."
allowed-tools: Bash Read
---

# Organize notes

Run `scripts/organize.py` (relative to this skill's folder) on a folder of `.md` notes. It never moves, renames,
merges or deletes a note. Settings: `--settings FILE`, else `$ORGANIZE_NOTES_SETTINGS`, else
`~/.config/agent-skills/organize-notes/settings.json`; every key is described in `settings.example.json`.
Exit codes: 0 done, 1 findings (only with `--check`), 2 bad usage, a named settings file that is missing, or an `organize-report.md` it did not write (it never overwrites one; pass `--report`). Symlinked notes and READMEs are left as they are.

```bash
scripts/organize.py --dry-run <folder>   # print what would change, write nothing
scripts/organize.py <folder>             # index, tags and dupes
scripts/organize.py index|tags|dupes <folder>   # one pass
```

1. Run `--dry-run` first on a folder you have not organized before, and tell the user which READMEs would be written.
2. Run it for real. `index` writes only between the `organize:index` markers in each folder's README.md (or creates the README), so hand-written text and a `## Related` list stay as they are. Folders that are hidden, hold a `.ignore` file, sit inside a git checkout or `node_modules`, or match an `exclude` glob are skipped.
3. Read `organize-report.md` in the folder (or the `--report` path). `tags` lists notes with no tags and tags not on the list (`assets/tags.txt` plus the user's `tags_file`), with the closest allowed tag. `dupes` names the note to keep and the numbers, dates and URLs found only in the other one.
4. Present the proposals and let the user decide. Do not merge or delete notes yourself. A converted copy (a `.md` beside a `.pdf`, `.docx` or `.pptx` of the same name) is fixed by converting again, not by editing.

Headers are off by default. With `"write_headers": true` a note that has no header gains `date`, `tags: []` and `source` (when an original sits beside it); an existing header is never edited. Do not turn it on unless the user asks.
