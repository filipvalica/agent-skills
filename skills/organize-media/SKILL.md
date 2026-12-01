---
name: organize-media
description: "Organizes a library of books, audiobooks, music, downloads or a drive dump: finds junk, exact duplicates and scene-tagged names, then moves files into a category tree with clean names. Nothing is deleted; junk and duplicates go to a quarantine folder, and every run can be undone. Use when asked to organize or clean up a folder of ebooks, audiobooks, music files, downloads or a drive dump, to remove duplicate files, or to strip release tags from file names."
allowed-tools: Bash Read
---

# Organize media

Run `scripts/organize.py` (relative to this skill's folder; Python 3.10+, no packages). It never deletes: junk and
exact duplicates move to a flat quarantine folder inside the library, and `undo` puts everything back.
Settings: `--settings FILE`, else `$ORGANIZE_MEDIA_SETTINGS`, else `~/.config/agent-skills/organize-media/settings.json`;
every key is described in `settings.example.json`. Exit codes: 0 done, 1 check or verify failed, 2 bad usage or a
named settings file that is missing, 3 approval needed.

This skill is for files and folders. For a folder of Markdown notes use organize-notes.

## Steps

1. **Intake.** Confirm the one folder to organize and never go outside it. If it already holds `TAXONOMY.md`, that tree and its
   rules are locked: new files slot in. A folder that already looks organized needs the user's OK before a reshuffle. Folders
   another tool manages (a TV or movie manager) belong in the settings `exclude`, not in a plan.
2. **Look.** `scripts/organize.py inventory <folder>` prints types, junk and singleton wrapper folders. Read `references/` for the
   kind of library: `books.md`, `audiobooks.md`, `music.md`, `downloads.md`.
3. **Plan.** `scripts/organize.py plan <folder> --out <scratch>/plan.json` snapshots the folder and proposes junk and exact
   duplicates (QUARANTINE, with the copy it keeps) and scene-tag renames (MOVE). The plan must live outside the library.
4. **Edit the plan.** Add `{"op": "MOVE", "src": "<path>", "dst": "<Category>/<Clean Name>.ext", "reason": "..."}` for the category
   tree, for each singleton wrapper listed in `singletons` and for the names the rules in `references/` ask for, and
   `{"op": "QUARANTINE", "src": "<path>", "reason": "..."}` for the sidecars left behind. Paths are relative to the library.
   `src` may be a whole folder. An extension never changes. If unsure, leave the file alone and list it under "needs a human call".
5. **Check.** `scripts/organize.py check <scratch>/plan.json` names every problem: a path outside the snapshot, a file touched
   twice, an existing target, a changed extension, a kept copy that is also quarantined, a file changed since the plan. Fix and repeat until it passes.
6. **Approve.** Show the user the category tree with counts, about ten before and after names, and the junk and duplicate counts.
   One approval covers the plan. `scripts/organize.py apply <plan> --dry-run` lists the actions; without `--yes` it exits 3.
7. **Apply.** `scripts/organize.py apply <plan> --yes`. It writes `organize-media-journal-<time>.json` beside the plan. Keep it:
   `scripts/organize.py undo <journal> --yes` reverses the run exactly, and refuses if the library no longer matches.
8. **Verify, then close the quarantine.** `scripts/organize.py verify <folder>` proves each quarantined copy still has an identical
   twin (by content, never by name; add `--also <other library>` after moving content out of this folder). Investigate every
   file it lists. Then tell the user the quarantine is safe to clear and should not stay where automatic labelling tools scan.
   Write the approved tree and naming rules to `TAXONOMY.md` in the folder so the next run stays consistent.

## Rules

- Quarantine, never delete. Run `check` and a dry run before any `apply`. A plan is stale after any change to the folder: run `plan` again.
- Never run on a folder the user did not name, and never on one a media manager owns.
