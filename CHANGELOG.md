# Changelog

## Unreleased

- sanitize: numbered placeholders for names, numbers and money in a document, with a private map to restore them.
- convert: documents, scans and recordings to Markdown, cheapest tool first.
- convert: `--settings=FILE`; your `SKIP_NAME_PATTERNS` now add to the shipped `[.ignore]` marker instead of replacing it.
- convert: two sources with one name (`notes.pdf`, `notes.docx`) no longer share one `notes.md`; each output keeps its extension (`notes.pdf.md`).
- organize-notes: README index per folder, tag check against a fixed list, and `plan`, `check`, `apply` and `undo` for merging duplicates and fixing file names: the agent writes the plan, the script checks it loses no fact, nothing is deleted, undo is byte-exact.
- organize-media: plan, check, apply and undo for a library of books, audiobooks, music or downloads; junk and exact duplicates go to a quarantine folder, never deleted.
