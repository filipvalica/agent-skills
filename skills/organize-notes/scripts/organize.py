#!/usr/bin/env python3
'''
organize.py: keep a folder of Markdown notes tidy without moving anything.

  organize.py <folder>            all three passes
  organize.py index <folder>      README index block per folder
  organize.py tags <folder>       tag check against a fixed list
  organize.py dupes <folder>      merge proposals, written to organize-report.md
    --dry-run  --check  --settings FILE  --report PATH

Notes are never moved, renamed, merged or deleted. The only files written are README index blocks, the
report and, when "write_headers" is on, a header added to a note that has none. Exit codes: 0 done,
1 findings with --check, 2 bad usage or a named settings file that is missing.
'''

import argparse, difflib, fnmatch, json, os, re, sys, tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

SKILL = Path(__file__).resolve().parent.parent
START, END = '<!-- organize:index:start -->', '<!-- organize:index:end -->'
REPORT = 'organize-report.md'
BOM = chr(0xFEFF)
SOURCE_EXTS = ('.pdf', '.docx', '.pptx')
DEFAULTS = {
    'tags_file': '',
    'exclude': [],
    'write_headers': False,
    'near_dup': 0.8,
    'index_heading': '## In this folder',
}
HEADER_RE = re.compile(r'\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)', re.DOTALL)
RELATED_RE = re.compile(r'(?m)^## Related[ \t]*\r?$')
FACT_RE = re.compile(r'https?://[^\s)\]>]+|\d{4}-\d{2}-\d{2}|\$\s?\d[\d,.]*|\d[\d,.]*')


def die(msg):
    print(f'organize.py: {msg}', file=sys.stderr)
    sys.exit(2)


def load_settings(named):
    named = named or os.environ.get('ORGANIZE_NOTES_SETTINGS')
    xdg = os.environ.get('XDG_CONFIG_HOME') or str(Path.home() / '.config')
    path = Path(named).expanduser() if named else Path(xdg) / 'agent-skills/organize-notes/settings.json'
    cfg = dict(DEFAULTS)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except ValueError as e:
            die(f'settings file {path} is not valid JSON: {e}')
        if not isinstance(data, dict):
            die(f'settings file {path} must hold a JSON object')
        cfg.update({k: v for k, v in data.items() if not k.startswith('_')})
    elif named:
        die(f'settings file not found: {path}')
    nd = cfg['near_dup']
    if isinstance(nd, bool) or not isinstance(nd, (int, float)) or not 0 < nd <= 1:
        die('near_dup must be a number above 0 and at most 1')
    if not isinstance(cfg['write_headers'], bool):
        die('write_headers must be true or false')
    if not isinstance(cfg['exclude'], list) or not isinstance(cfg['tags_file'], str):
        die('exclude must be a list and tags_file a string')
    cfg['_dir'] = path.parent
    return cfg


def load_tags(cfg):
    files = [SKILL / 'assets/tags.txt']
    if cfg['tags_file']:
        extra = Path(cfg['tags_file']).expanduser()
        files.append(extra if extra.is_absolute() else cfg['_dir'] / extra)
    tags = set()
    for f in files:
        if not f.is_file():
            die(f'tags file not found: {f}')
        tags |= {ln.strip().lower() for ln in f.read_text(encoding='utf-8').splitlines() if ln.strip() and ln[0] != '#'}
    return tags


# ---------------------------------------------------------------- notes


class Note:
    def __init__(self, path, root):
        self.path, self.rel = path, path.relative_to(root).as_posix()
        self.raw = path.read_bytes()
        text = self.raw.decode('utf-8', errors='replace').lstrip(BOM)
        m = HEADER_RE.match(text)
        self.has_header = bool(m)
        head, self.body = {}, text[m.end() :] if m else text
        key = None
        for line in (m.group(1) if m else '').splitlines():
            kv = re.match(r'([A-Za-z_][\w-]*):\s*(.*)$', line)
            item = re.match(r'\s*-\s*(.+)$', line)
            if kv:
                key = kv[1].lower()
                head[key] = kv[2].strip()
            elif item and key == 'tags':
                head['tags'] += ',' + item[1]
        self.tags = [t for t in (x.strip(' \'"#') for x in re.split(r'[,\[\]]', head.get('tags', ''))) if t]
        h1 = re.search(r'(?m)^#[ \t]+(.+?)[ \t#]*$', self.body)
        title = head.get('title', '').strip('\'"') or (h1[1] if h1 else '') or path.stem
        self.title = re.sub(r'\s+', ' ', title).strip()
        desc = re.sub(r'\s+', ' ', (head.get('description') or head.get('summary') or '').strip('\'"'))
        self.desc = desc if len(desc) <= 160 else desc[:157].rstrip() + '...'

    def words(self):
        body = re.sub(re.escape(START) + r'.*?' + re.escape(END), '', self.body, flags=re.S)
        body = re.sub(r'(?ms)^## Related[ \t]*$.*?(?=^## |\Z)', '', body)
        return re.findall(r'\w+', body.lower())

    def original(self):
        stem = self.path.stem.removesuffix('.transcript').lower()
        for sib in self.path.parent.iterdir():
            if sib.suffix.lower() in SOURCE_EXTS and sib.stem.lower() == stem:
                return sib.name
        return None


def is_readme(name):
    return name.lower() == 'readme.md'


def excluded(rel, name, cfg):
    return any(fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(name, g) for g in cfg['exclude'])


def folders(root, cfg, skip_files):
    '''Yield (folder, notes) for every folder that is not skipped: hidden, .ignore, git checkout, node_modules,
    exclude globs. The root itself is yours to name, so only its .ignore applies to it.'''
    if (root / '.ignore').exists():
        return
    for cur, dirs, files in os.walk(root):
        here = Path(cur)
        dirs[:] = sorted(
            d
            for d in dirs
            if not d.startswith('.')
            and d != 'node_modules'
            and not (here / d / '.ignore').exists()
            and not (here / d / '.git').exists()
            and not excluded((here / d).relative_to(root).as_posix(), d, cfg)
        )
        notes = [
            Note(here / f, root)
            for f in sorted(files, key=lambda f: (f.casefold(), f))
            if f.lower().endswith('.md')
            and not f.startswith('.')
            and not is_readme(f)
            and (here / f).resolve() not in skip_files
            and not excluded((here / f).relative_to(root).as_posix(), f, cfg)
        ]
        yield here, notes


def write_if_changed(path, data):
    '''Write bytes through a temp file; do nothing when the content is the same.'''
    if path.is_symlink():
        print(f'skipped (symlink, left as is): {path}', file=sys.stderr)
        return False
    if path.is_file() and path.read_bytes() == data:
        return False
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.organize-')
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(data)
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return True


# ---------------------------------------------------------------- index


def index_block(notes):
    lines = []
    for n in notes:
        title = n.title.replace('\\', '\\\\').replace('[', '\\[').replace(']', '\\]')
        lines.append(f'- [{title}]({quote(n.path.name)})' + (f' - {n.desc}' if n.desc else ''))
    return '\n'.join([START, *lines, END])


def with_index(text, notes, heading):
    '''New README text, or None when the markers are malformed. Only the block between the markers is ever
    replaced. A first insert goes directly above "## Related", which a link-list job may rewrite to its end.'''
    nl = '\r\n' if '\r\n' in text else '\n'
    block = index_block(notes).replace('\n', nl)
    s, e = text.find(START), text.find(END)
    if s != -1 or e != -1:
        if s == -1 or e < s or text.count(START) > 1 or text.count(END) > 1:
            return None
        return text[:s] + block + text[e + len(END) :]
    section = heading + nl + block
    fm = HEADER_RE.match(text)
    rel = RELATED_RE.search(text, fm.end() if fm else 0)
    if rel:
        return text[: rel.start()] + section + nl + nl + text[rel.start() :]
    return text.rstrip('\r\n') + nl + nl + section + nl if text.strip() else section + nl


def run_index(root, cfg, dry, skip_files):
    changed = 0
    for folder, notes in folders(root, cfg, skip_files):
        readme = next((p for p in sorted(folder.iterdir()) if p.is_file() and is_readme(p.name)), None)
        if readme is None:
            if not notes:
                continue
            new = f'# {folder.name}\n\n{cfg["index_heading"]}\n{index_block(notes)}\n'
        else:
            old = readme.read_bytes().decode('utf-8', errors='replace')
            new = with_index(old, notes, cfg['index_heading'])
            if new is None:
                print(f'warn: malformed organize markers, skipped: {readme.relative_to(root).as_posix()}')
                continue
            if new == old:
                continue
        readme = readme or folder / 'README.md'
        changed += 1
        print(f'{"would write" if dry else "wrote"} index: {readme.relative_to(root).as_posix()}')
        if not dry:
            write_if_changed(readme, new.encode('utf-8'))
    return changed


# ---------------------------------------------------------------- tags


def run_tags(notes, allowed, cfg, dry):
    '''Return report lines. With write_headers, a note without any header gets one; an existing header is
    never edited.'''
    out = []
    for n in notes:
        if cfg['write_headers'] and not n.has_header and not dry:
            lines = [f'date: {datetime.fromtimestamp(n.path.stat().st_mtime).date().isoformat()}', 'tags: []']
            if n.original():
                lines.append(f'source: {n.original()}')
            head = ('---\n' + '\n'.join(lines) + '\n---\n\n').encode()
            bom = BOM.encode() if n.raw.startswith(BOM.encode()) else b''
            write_if_changed(n.path, bom + head + n.raw[len(bom) :])
            print(f'wrote header: {n.rel}')
        if not n.tags:
            out.append(f'- `{n.rel}`: no tags')
        for t in n.tags:
            if t.lower() not in allowed:
                near = difflib.get_close_matches(t.lower(), sorted(allowed), 1, 0.6)
                out.append(f'- `{n.rel}`: tag `{t}` is not on the list' + (f' (closest: `{near[0]}`)' if near else ''))
    return out


# ---------------------------------------------------------------- dupes


def fact_key(f):
    return re.sub(r'(?<=\d),(?=\d)', '', f.lower()).replace(' ', '')


def only_in(other, keep):
    '''Facts (numbers, dates, URLs, amounts) in `other` that `keep` does not carry.'''
    have = {fact_key(f) for f in FACT_RE.findall(keep.body)}
    found = {}
    for f in FACT_RE.findall(other.body):
        f = f.rstrip('.,;:')
        if not re.fullmatch(r'\d', f) and fact_key(f) not in have:
            found.setdefault(fact_key(f), f)
    return sorted(found.values())


def run_dupes(notes, cfg):
    '''Return (report lines, count): identical bodies, near-duplicates, converted copies. Proposes only.'''
    words = {n.rel: n.words() for n in notes if not n.original()}

    def line(keep, other, lead):
        facts = only_in(other, keep)
        return f'- {lead} Keep `{keep.rel}`. Facts only in `{other.rel}`: {", ".join(facts) if facts else "none"}.'

    same = {}
    for n in notes:
        if words.get(n.rel):
            same.setdefault(' '.join(words[n.rel]), []).append(n)
    ident, pool = [], []
    for group in same.values():
        keep, *rest = sorted(group, key=lambda n: (len(n.rel), n.rel))
        pool.append(keep)
        ident += [line(keep, o, f'`{o.rel}` has the same text as `{keep.rel}`.') for o in rest]
    shingles = {n.rel: {' '.join(w[i : i + 5]) for i in range(len(w) - 4)} for n in pool for w in [words[n.rel]]}
    owners = {}
    for rel, s in shingles.items():
        for sh in s:
            owners.setdefault(sh, []).append(rel)
    shared = {}
    for rels in owners.values():
        for i, a in enumerate(rels):
            for b in rels[i + 1 :]:
                shared[(a, b)] = shared.get((a, b), 0) + 1
    by_rel = {n.rel: n for n in pool}
    near = []
    for (a, b), c in sorted(shared.items()):
        j = c / (len(shingles[a]) + len(shingles[b]) - c)
        if j >= cfg['near_dup']:
            keep, other = sorted((by_rel[a], by_rel[b]), key=lambda n: (-len(words[n.rel]), n.rel))
            near.append(line(keep, other, f'`{a}` and `{b}` share {j:.0%} of their text.'))
    copies = [
        f'- `{n.rel}` is a converted copy of `{n.original()}`. Keep the original; regenerate the copy with convert.'
        for n in notes
        if n.original()
    ]
    out = []
    for title, rows in (('Identical notes', ident), ('Near-duplicates', near), ('Converted copies', copies)):
        out += [f'## {title}', '', *(rows or ['None.']), '']
    return out, len(ident) + len(near) + len(copies)


# ---------------------------------------------------------------- main


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('args', nargs='+', metavar='[index|tags|dupes] FOLDER')
    ap.add_argument('--dry-run', action='store_true', help='write nothing, print what would change')
    ap.add_argument('--check', action='store_true', help='exit 1 when there are findings')
    ap.add_argument('--settings', metavar='FILE')
    ap.add_argument('--report', metavar='PATH', help=f'where dupes writes its report (default FOLDER/{REPORT})')
    a = ap.parse_args(argv)
    cmd, rest = (a.args[0], a.args[1:]) if a.args[0] in ('index', 'tags', 'dupes') else ('all', a.args)
    if len(rest) != 1:
        ap.error('give exactly one folder')
    root = Path(rest[0]).expanduser()
    if not root.is_dir():
        die(f'not a folder: {root}')
    root = root.resolve()
    cfg = load_settings(a.settings)
    allowed = load_tags(cfg)
    report = Path(a.report).expanduser().resolve() if a.report else root / REPORT
    skip = {report, (root / REPORT).resolve()}

    if cmd in ('index', 'all'):
        run_index(root, cfg, a.dry_run, skip)
    notes = [n for _, ns in folders(root, cfg, skip) for n in ns]
    findings = 0
    sections = []
    if cmd in ('tags', 'all'):
        rows = run_tags(notes, allowed, cfg, a.dry_run)
        findings += len(rows)
        sections += ['## Tags', '', *(rows or ['None.']), '']
    if cmd in ('dupes', 'all'):
        rows, n = run_dupes(notes, cfg)
        findings += n
        sections += rows
    if sections:
        text = '\n'.join(['# Organize report', '', *sections]).rstrip('\n') + '\n'
        if cmd == 'tags' or a.dry_run:
            print(text, end='')
        else:
            if report.exists() and not report.read_bytes().startswith(b'# Organize report'):
                die(f'{report} exists and was not written by organize; pass --report to write elsewhere')
            report.parent.mkdir(parents=True, exist_ok=True)
            write_if_changed(report, text.encode('utf-8'))
            print(f'report: {report}')
    print(f'findings: {findings}')
    return 1 if a.check and findings else 0


if __name__ == '__main__':
    sys.exit(main())
