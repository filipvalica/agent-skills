#!/usr/bin/env bash
# Turns on the repo's commit and push checks for this clone. Run once after cloning.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
chmod +x hooks/pre-commit hooks/pre-push
git config core.hooksPath hooks
echo "hooks on: core.hooksPath = hooks"
echo "Optional: your own scanner for private terms, kept out of the repo:"
echo "  git config agent-skills.scan \"/path/to/scanner --flags\"   (run as: <command> DIR)"
