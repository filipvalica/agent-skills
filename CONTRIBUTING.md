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

## Checks on every commit and push

Run `scripts/setup-hooks.sh` once after cloning. It turns on `hooks/pre-commit` (scans the staged files) and
`hooks/pre-push` (scans every commit being pushed). They block a private term, a notes-vault header key and a
secret (gitleaks, when installed). To add your own term list, set `git config agent-skills.scan "<command>"`:
the command is run with a folder as its last argument and must exit 0 when clean.

`git commit --no-verify` and `git push --no-verify` skip client-side hooks, so the hooks are a guard, not a
lock. The scan workflow in `.github/workflows/scan.yml` runs gitleaks and the generic check on every push and
pull request; it is detective, it reports after the fact.

By contributing you agree your work is licensed under MIT, as the rest of the project.
