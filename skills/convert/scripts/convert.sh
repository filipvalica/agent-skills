#!/usr/bin/env bash
# convert.sh - turn documents, scans and recordings into Markdown, cheapest tool first.
#
#   PDF with a text layer   -> pdftotext -layout   (fast, keeps form values next to their labels)
#   scanned PDF, Office, web -> Docling            (OCR, layout, tables)
#   .txt                     -> copied as .md
#   audio and video          -> Whisper            (<name>.transcript.md)
#
# Usage: convert.sh [--dry-run] [--jobs=N] [--max-size=MB] [--max-output=MB] [--mem=SIZE]
#                   [--settings=FILE] <file|folder>...
#
# Output sits next to each source file. A file that already has its .md is skipped, so reruns
# are cheap. One line per file on stdout: "<status> <engine-or-reason>: <path>", where status is
# done, plan (dry run), skip, drop (output over the cap, deleted) or fail.
# Exit codes: 0 every file converted or skipped, 1 at least one file failed, 2 usage or settings error.
#
# Settings, first found wins: --settings=FILE, $CONVERT_SETTINGS,
# ${XDG_CONFIG_HOME:-~/.config}/agent-skills/convert/settings.conf, else the defaults below
# (settings.example.conf documents each key). A named file that is missing is an error.
# Settings add to the shipped skip list, never replace it. Command-line flags win over settings.
# Requires Linux or WSL: bash 4.3+, GNU find and stat, poppler-utils.
set -euo pipefail

# Defaults. Override any of these in the settings file.
MAX_JOBS=2
MAX_SIZE_MB=20            # documents at or above this are skipped; audio and video are exempt
MAX_OUTPUT_MB=25          # a Markdown file at or above this is deleted (bad input can expand enormously)
MEM_LIMIT=""              # e.g. 8G: shared RAM cap for all Docling jobs (systemd-run --user); empty = none
PDF_TEXT_FIRST=1          # 0 sends every PDF to Docling
PDF_MIN_CHARS_PER_PAGE=100
DOCLING_BIN=docling
DOCLING_ARGS=(--to md --table-mode accurate --tables --image-export-mode placeholder)
WHISPER_BIN=whisper
WHISPER_MODEL=turbo
IGNORE_FILE=.ignore       # a folder holding this file is skipped, with everything under it
SHIPPED_SKIP=('*[[].ignore[]]*')   # always skipped, e.g. "notes [.ignore].pdf"
SKIP_NAME_PATTERNS=()     # your own filename globs, added to SHIPPED_SKIP
DOC_EXTS=(pdf docx pptx html htm txt)
MEDIA_EXTS=(mp4 mov avi mkv webm m4v m4a mp3 wav aac)

NAMED_SETTINGS="${CONVERT_SETTINGS:-}"
for arg in "$@"; do
    [[ "$arg" == --settings=* ]] && NAMED_SETTINGS="${arg#*=}"
done
SETTINGS="${NAMED_SETTINGS:-${XDG_CONFIG_HOME:-$HOME/.config}/agent-skills/convert/settings.conf}"
if [[ -f "$SETTINGS" ]]; then
    # shellcheck source=/dev/null
    source "$SETTINGS"
elif [[ -n "$NAMED_SETTINGS" ]]; then
    echo "settings file not found: $NAMED_SETTINGS" >&2; exit 2
fi

DRY_RUN=0
TARGETS=()
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        --jobs=*) MAX_JOBS="${arg#*=}" ;;
        --max-size=*) MAX_SIZE_MB="${arg#*=}" ;;
        --max-output=*) MAX_OUTPUT_MB="${arg#*=}" ;;
        --mem=*) MEM_LIMIT="${arg#*=}" ;;
        --settings=*) ;;
        -h|--help) awk 'NR == 1 { next } !/^#/ { exit } { sub(/^# ?/, ""); print }' "$0"; exit 0 ;;
        -*) echo "unknown option: $arg" >&2; exit 2 ;;
        *) TARGETS+=("$arg") ;;
    esac
done
(( ${#TARGETS[@]} )) || { echo "usage: convert.sh [options] <file|folder>..." >&2; exit 2; }

RESULTS=$(mktemp)
trap 'rm -f "$RESULTS"' EXIT
report() { echo "$1 $2: $3"; echo "$1" >> "$RESULTS"; }
# Last line a tool printed to stderr, so a failure carries its cause.
last_err() { tail -n 1 "$1" 2>/dev/null | cut -c1-200; }

# Optional shared memory cap for Docling. Docling loads PyTorch models and one bad file can take
# several GB; a cgroup cap kills that job instead of the machine. ulimit -v does not work here:
# PyTorch cannot map its libraries under an address-space limit.
MEM_GUARD=()
if [[ -n "$MEM_LIMIT" && $DRY_RUN -eq 0 ]]; then
    # cron does not export the user bus that systemd-run --user needs
    export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"
    slice="agent-skills-convert.slice"
    if systemd-run --user --scope -q /bin/true >/dev/null 2>&1 \
       && systemctl --user --runtime set-property "$slice" "MemoryMax=$MEM_LIMIT" MemorySwapMax=0 >/dev/null 2>&1; then
        MEM_GUARD=(systemd-run --user --scope -q --slice="$slice")
    else
        echo "note: systemd-run --user unavailable, Docling runs without a memory cap" >&2
    fi
fi

# Folders marked with $IGNORE_FILE.
IGNORED_DIRS=()
for t in "${TARGETS[@]}"; do
    [[ -d "$t" ]] && mapfile -t -O "${#IGNORED_DIRS[@]}" IGNORED_DIRS < <(find "$t" -name "$IGNORE_FILE" -type f -printf '%h\n')
done
skip_reason() {
    local f="$1" name pat d
    name=$(basename "$f")
    for d in "${IGNORED_DIRS[@]+"${IGNORED_DIRS[@]}"}"; do
        [[ "$f" == "$d/"* ]] && { echo "ignored folder"; return; }
    done
    for pat in "${SHIPPED_SKIP[@]}" "${SKIP_NAME_PATTERNS[@]+"${SKIP_NAME_PATTERNS[@]}"}"; do
        # shellcheck disable=SC2053
        [[ "$name" == $pat ]] && { echo "name matches $pat"; return; }
    done
    echo ""
}

mb() { echo $(( $(stat -c%s "$1") / 1048576 )); }

# Output over the cap is deleted rather than kept: a multi-GB Markdown file only does harm.
check_output() {
    local src="$1" out="$2" engine="$3"
    if (( $(mb "$out") >= MAX_OUTPUT_MB )); then
        rm -f "$out"
        report drop "$engine output over ${MAX_OUTPUT_MB}MB" "$src"
    else
        report "done" "$engine" "$src"
    fi
}

convert_media() {
    local f="$1" out="${1%.*}.transcript.md" tmp txt
    command -v "$WHISPER_BIN" >/dev/null || { report fail "whisper not installed" "$f"; return; }
    tmp=$(mktemp -d)
    "$WHISPER_BIN" "$f" --model "$WHISPER_MODEL" --output_format txt --output_dir "$tmp" --fp16 False >/dev/null 2>"$tmp/err" || true
    txt="$tmp/$(basename "${f%.*}").txt"
    if [[ -s "$txt" ]]; then
        if { printf '# Transcript: %s\n\n> Whisper (%s), %s\n\n' "$(basename "$f")" "$WHISPER_MODEL" "$(date +%F)"; cat "$txt"; } > "$out"; then
            check_output "$f" "$out" whisper
        else
            report fail "cannot write $out" "$f"
        fi
    else
        report fail "whisper produced no text ($(last_err "$tmp/err"))" "$f"
    fi
    rm -rf "$tmp"
}

convert_docling() {
    local f="$1" out="$2" tmp md
    command -v "$DOCLING_BIN" >/dev/null || { report fail "docling not installed" "$f"; return; }
    tmp=$(mktemp -d)
    "${MEM_GUARD[@]+"${MEM_GUARD[@]}"}" "$DOCLING_BIN" "$f" "${DOCLING_ARGS[@]}" --output "$tmp" >/dev/null 2>"$tmp/err" || true
    md=$(find "$tmp" -maxdepth 1 -name '*.md' -print -quit)
    if [[ -n "$md" ]]; then
        if mv "$md" "$out"; then check_output "$f" "$out" docling; else report fail "cannot write $out" "$f"; fi
    else
        report fail "docling produced no output ($(last_err "$tmp/err"))" "$f"
    fi
    rm -rf "$tmp"
}

# Text-layer test: at least PDF_MIN_CHARS_PER_PAGE characters per page. Real libraries split
# cleanly here: scans sit near zero, born-digital PDFs far above. An encrypted PDF makes both
# tools fail, which reads as "no text layer" and falls through to Docling.
pdf_text_or_empty() {
    local f="$1" pages text
    pages=$(pdfinfo "$f" 2>/dev/null | awk '/^Pages:/ {print $2}') || pages=""
    text=$(pdftotext -layout "$f" - 2>/dev/null) || text=""
    if [[ -n "$pages" && "$pages" -gt 0 && $(( ${#text} / pages )) -ge $PDF_MIN_CHARS_PER_PAGE ]]; then
        printf '%s\n' "$text"
    fi
}

convert_one() {
    local f="$1" ext out reason text
    ext="${f##*.}"; ext="${ext,,}"
    # Same whitelist for files named on the command line as for folder scans.
    if [[ " ${MEDIA_EXTS[*]} ${DOC_EXTS[*]} " != *" $ext "* || "$(basename "$f")" != *.* ]]; then
        report skip "unsupported type" "$f"; return
    fi
    reason=$(skip_reason "$f")
    [[ -n "$reason" ]] && { report skip "$reason" "$f"; return; }

    if [[ " ${MEDIA_EXTS[*]} " == *" $ext "* ]]; then
        [[ -f "${f%.*}.transcript.md" ]] && { report skip "already converted" "$f"; return; }
        (( DRY_RUN )) && { report plan whisper "$f"; return; }
        convert_media "$f"; return
    fi

    out="${f%.*}.md"
    [[ -f "$out" ]] && { report skip "already converted" "$f"; return; }
    (( $(mb "$f") >= MAX_SIZE_MB )) && { report skip "over ${MAX_SIZE_MB}MB" "$f"; return; }

    if [[ "$ext" == txt ]]; then
        (( DRY_RUN )) && { report plan copy "$f"; return; }
        if cp "$f" "$out"; then report "done" copy "$f"; else report fail "cannot write $out" "$f"; fi
        return
    fi

    if [[ "$ext" == pdf && "$PDF_TEXT_FIRST" != 0 ]]; then
        text=$(pdf_text_or_empty "$f")
        if [[ -n "$text" ]]; then
            (( DRY_RUN )) && { report plan pdftotext "$f"; return; }
            if printf '%s\n' "$text" > "$out"; then check_output "$f" "$out" pdftotext
            else report fail "cannot write $out" "$f"; fi
            return
        fi
    fi
    (( DRY_RUN )) && { report plan docling "$f"; return; }
    convert_docling "$f" "$out"
}

# Whitelist, never "everything that is not .md": feeding source code or binaries to Docling
# can produce gigabytes of padded tables.
name_args=()
for e in "${DOC_EXTS[@]}" "${MEDIA_EXTS[@]}"; do
    name_args+=(${name_args[@]+-o} -iname "*.$e")
done
FILES=()
for t in "${TARGETS[@]}"; do
    if [[ -f "$t" ]]; then FILES+=("$t")
    elif [[ -d "$t" ]]; then mapfile -t -O "${#FILES[@]}" FILES < <(find "$t" -type f ! -name '.*' -not -path '*/.git/*' \( "${name_args[@]}" \) | sort)
    else echo "not found: $t" >&2; exit 2
    fi
done

command -v pdftotext >/dev/null && command -v pdfinfo >/dev/null \
    || echo "note: pdftotext/pdfinfo not found (poppler-utils), so every PDF goes to Docling" >&2

running=0
for f in "${FILES[@]+"${FILES[@]}"}"; do
    convert_one "$f" &
    if (( ++running >= MAX_JOBS )); then wait -n || true; (( running-- )); fi
done
wait

count() { grep -c "^$1\$" "$RESULTS" || true; }
echo "converted $(count "done"), planned $(count plan), skipped $(count skip), dropped $(count drop), failed $(count fail)" >&2
[[ $(count fail) -eq 0 ]]
