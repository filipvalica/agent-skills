---
name: sanitize
description: "Writes a sanitized Markdown copy of a sensitive document or folder (medical records, leases, statements, contracts): people, companies, account and policy numbers, money, emails and URLs become numbered placeholders like {{Person-1}}, with a private map that restores them. Use when asked to sanitize or redact a document before an AI reads it, on /sanitize <file|folder>, or on /sanitize --restore."
allowed-tools: Bash Read
---

# Sanitize

Run `python3 scripts/sanitize.py` (paths are relative to this skill's folder). Settings:
`~/.config/agent-skills/sanitize/settings.json`; every key is described in `settings.example.json`.
Exit codes: 0 ok, 1 a leak check failed (the copy is still written), 2 error.

## Steps

1. **Ask what counts as theirs.** Only documents that came from outside get sanitized. List the files as
   external or own and get the user's OK before writing anything.
2. **Dry run.** `python3 scripts/sanitize.py "<path>" --dry-run`. Outputs and `report.md` go to the runs folder only.
3. **Close the gaps.** The user reads `report.md` (it holds real values; do not read it or paste it into chat).
   Three sections: folder-name words still present, off terms still present, name-shaped pairs passed over.
   Add each real one with `--term "Name=Label" --save-terms` and dry-run again until they are clean.
4. **Write.** The same command without `--dry-run` (`--force` to redo an existing copy). Exit 1 means a leak check
   failed: the copy is written, so fix the gap and run again with `--force`.
5. **Report:** files written and replacements per label. The filename keeps the source name; say so if the name
   itself is sensitive.
6. **Restore** text written from the sanitized copy:
   `python3 scripts/sanitize.py --restore <file> --map-for "<source folder>" --out <file>`.

## Rules

- Read only the `[sanitized]` copy, never the source, the report or the map.
- Never paste the map or the report anywhere.
- `.doc` and `.ppt` are not supported; ask for `.docx` or `.pptx`.
