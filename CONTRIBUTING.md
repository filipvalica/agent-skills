# Contributing

This is a one-person project. Bug reports are welcome. Review is slow, and I may say no to features that do not fit.

## Reporting a bug

Open an issue with the bug form. Reproduce it on the demo files or on made-up text: never post a real document,
a sanitize map or a report, since they hold the values the tool hides. Security problems go through
[SECURITY.md](SECURITY.md).

## Pull requests

Open an issue first so we agree it fits. Keep a change to one thing and add a test for it.

- Python: `ruff check .` and `ruff format --check .` (settings in `ruff.toml`), then
  `python3 -m pytest skills/sanitize/tests -q`.
- Bash: `shellcheck skills/convert/scripts/convert.sh`, then `skills/convert/scripts/convert.sh skills/convert/demo`.
- A new skill follows the layout in the README: `skills/<name>/` with `SKILL.md`, `scripts/`, a
  `settings.example` file that runs its demo, and tests. Anything personal goes in the user's settings file,
  never in the code.
- Examples and tests use made-up data: `example.com`, 555-01xx phone numbers, Contoso and Fabrikam.

By contributing you agree your work is licensed under MIT, as the rest of the project.
