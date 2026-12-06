# shellcheck shell=bash
# Shared by pre-commit and pre-push. Sourced, never run.
#
# scan_dir DIR: check a folder of exported files. Returns 1 on any finding.
#   1. Generic rules that need nothing installed: no notes-vault header keys at a line start,
#      and no AI-attribution trailer in a commit message.
#   2. Your own scanner, if you set one: env AGENT_SKILLS_SCAN or `git config agent-skills.scan "<command>"`
#      (local config, never committed). It is run as `<command> DIR` and must exit 0 when clean.
#   3. gitleaks, when installed.

scan_dir() {
	local dir="$1" rc=0 out cmd
	out=$(grep -rnIE '^(doc_id|rag_weight|partition|document_type):' "$dir" 2>/dev/null) && {
		echo "blocked: notes-vault header key"
		echo "$out"
		rc=1
	}
	if [[ -f "$dir/.git-commit-message" ]]; then
		out=$(grep -nIiE '^(co-authored-by|claude-session):|generated with \[?claude' "$dir/.git-commit-message") && {
			echo "blocked: AI attribution in a commit message"
			echo "$out"
			rc=1
		}
	fi
	cmd="${AGENT_SKILLS_SCAN:-$(git config --get agent-skills.scan || true)}"
	if [[ -n "$cmd" ]]; then
		# A scanner that errors blocks too: a gate that fails open is not a gate.
		eval "$cmd \"\$dir\"" || {
			echo "blocked: scanner exited nonzero ($cmd)"
			rc=1
		}
	fi
	if command -v gitleaks >/dev/null; then
		gitleaks detect --no-git --source "$dir" --redact --no-banner >&2 || {
			echo "blocked: gitleaks found a secret"
			rc=1
		}
	fi
	return $rc
}

# export_commit COMMIT DIR: the files COMMIT adds or changes, plus its author and message.
export_commit() {
	local c="$1" dir="$2" p
	git show -s --format='%an%n%ae%n%B' "$c" >"$dir/.git-commit-message"
	while IFS= read -r -d '' p; do
		mkdir -p "$dir/$(dirname -- "$p")"
		git show "$c:$p" >"$dir/$p" 2>/dev/null || true
	done < <(git diff-tree --root -r -m --no-commit-id --name-only --diff-filter=ACMR -z "$c")
	# The current allow list applies, not the copy inside an older commit (copied last so it wins).
	if [[ -f .public-scan-allow ]]; then cp .public-scan-allow "$dir/"; else rm -f "$dir/.public-scan-allow"; fi
}
