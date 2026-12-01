# Audiobooks

- **Tree.** `Author/Title/` when the book is several files, a loose `Author - Title.m4b` when it is one. Keep a book split into
  tracks together: that folder is a collection, never a wrapper to collapse.
- **Names.** `Author - Title` for the folder or file; tracks keep their order prefix (`01`, `02`) so they sort. Strip site tags,
  bitrate and ripper names (`320kbps`, `[Narrator rip]`), keep narrator only when two recordings of one title exist.
- **Duplicates.** The same book as `.mp3` tracks and as one `.m4b` is not a byte-identical duplicate: the finder will not see it.
  Report it under "needs a human call" and let the user choose the format.
- **Junk.** Scene advert texts, `.nfo`, `.url`, "free audiobook version" notes, samples and zero-byte files.
- **No free matcher.** Cleaned names are final; do not promise tag lookup.
- Check before a verify run that the audiobooks you moved out of a library are listed with `--also`.
