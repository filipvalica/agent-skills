---
name: convert
description: "Converts documents, scans and recordings to Markdown so an agent can read them, with the cheapest tool that works: pdftotext for PDFs with text, Docling for scans and Office files, Whisper for audio and video. Use when asked to convert a file or folder to Markdown, make PDFs or recordings readable, or prepare a document folder for an AI."
allowed-tools: Bash Read
---

# Convert

Run `scripts/convert.sh` (relative to this skill's folder) on a file or folder. Each source gets a Markdown
file beside it; existing ones are skipped. Settings: `--settings=FILE`, else `$CONVERT_SETTINGS`, else
`~/.config/agent-skills/convert/settings.conf`; every key is described in `settings.example.conf`. Exit codes: 0 every
file converted, skipped or dropped, 1 at least one file failed, 2 usage or settings error (a named settings file is missing).

```bash
scripts/convert.sh --dry-run <path>   # show what would happen, change nothing
scripts/convert.sh <path>             # convert
```

1. Run the dry run first on a folder you have not converted before, and tell the user how many files each engine will take. Docling and Whisper are slow (seconds to minutes per file); pdftotext is instant.
2. Run the conversion. Read the stdout lines: `done <engine>: <path>`, `skip <reason>: <path>`, `drop`, `fail`.
3. Report failures with their reason. A scanned PDF that failed usually means Docling is missing; an encrypted PDF fails in both tools and needs its password removed first.
4. Read the `.md` (or `.transcript.md` for media), never the binary. When two sources share a name, each output keeps its extension: `notes.pdf.md`, `notes.docx.md`.

Do not raise `--max-output` to get a file through: oversized output means the input is not a document. Do not convert a folder the user marked with a `.ignore` file.
