# Changelog

## Unreleased

- sanitize: numbered placeholders for names, numbers and money in a document, with a private map to restore them.
- convert: documents, scans and recordings to Markdown, cheapest tool first.
- convert: `--settings=FILE`; your `SKIP_NAME_PATTERNS` now add to the shipped `[.ignore]` marker instead of replacing it.
- convert: two sources with one name (`notes.pdf`, `notes.docx`) no longer share one `notes.md`; each output keeps its extension (`notes.pdf.md`).
- organize-notes: README index per folder, tag check against a fixed list, and `plan`, `check`, `apply` and `undo` for merging duplicates and fixing file names: the agent writes the plan, the script checks it loses no fact, nothing is deleted, undo is byte-exact.
- organize-notes: optional `similar` stage, off by default: notes alike in meaning, found by an embedding model you run (`embed_url`); and `apply` now follows relative wiki links (`[[../folder/note]]`).
- organize-media: plan, check, apply and undo for a library of books, audiobooks, music or downloads; junk and exact duplicates go to a quarantine folder, never deleted.
- deep-research: a research method for questions with a findable answer (three searches per sub-question, every claim opened and linked, a fresh reviewer re-checks the cited pages), with a free Reddit reader, an optional social-site index and the page-window helper for the check.
