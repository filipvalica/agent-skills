#!/usr/bin/env python3
'''
organize.py: keep a folder of Markdown notes tidy.

  organize.py <folder>                 index, tags and plan
  organize.py index <folder>           README index block per folder
  organize.py tags <folder>            tag check against a fixed list
  organize.py plan <folder>            candidates.json: duplicates, converted copies, names that break the rule
                                       (with embed_url set, also notes alike in meaning, by a local embedding model)
  organize.py check plan.json          validate a plan an agent wrote (fails closed)
  organize.py apply plan.json [--yes]  merge and rename; asks for approval first (exit 3 without --yes)
  organize.py undo organize-journal-*.json
    --dry-run  --check  --settings FILE  --out PATH  --candidates PATH  --folder DIR  --journal PATH

index, tags and plan never move or change a note beyond README index blocks (and a header with
"write_headers"). Only apply changes notes, and only what a checked, approved plan names; it keeps a
journal so undo restores every byte. Exit codes: 0 done, 1 findings (--check), a plan that fails check or an
undo that finds a changed file, 2 bad usage or a missing settings file, 3 apply waiting for approval.
'''

import argparse, base64, difflib, fnmatch, hashlib, json, os, posixpath, re, sys, tempfile, unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote

SKILL = Path(__file__).resolve().parent.parent
CANDIDATES = 'candidates.json'
STUB = '<!-- organize:moved -->'
BOM = chr(0xFEFF)
SOURCE_EXTS = ('.pdf', '.docx', '.pptx')
DEFAULTS = {
    'tags_file': '',
    'exclude': [],
    'write_headers': False,
    'near_dup': 0.8,
    'embed_url': '',
    'embed_model': '',
    'embed_key_env': '',
    'similar': 0.9,
    'naming': 'kebab-case',
    'index_heading': '## In this folder',
    'index_start': '<!-- organize:index:start -->',
    'index_end': '<!-- organize:index:end -->',
    'index_separator': ' - ',
    'index_empty_line': '',
    'index_tags': 0,
    'title_keys': ['title'],
}
HEADER_RE = re.compile(r'\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)', re.DOTALL)
RELATED_RE = re.compile(r'(?m)^## Related[ \t]*\r?$')
FACT_RE = re.compile(
    r'https?://[^\s)\]>]+|\[\[[^\]\n]+\]\]|\d{4}-\d{2}-\d{2}|\$\s?\d[\d,.]*|\d[\d,.]*'
    r'|\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b'
)
KEBAB = r'[a-z0-9]+(?:-[a-z0-9]+)*'
WIKI_RE = re.compile(r'(!?)\[\[([^\]|#^\n]*)([#^][^\]|\n]*)?(\|[^\]\n]*)?\]\]')
MDLINK_RE = re.compile(r'(\]\()(<[^>\n]*>|[^)\s]*)((?:\s+"[^"\n]*")?\))')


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
    sim = cfg['similar']
    if isinstance(sim, bool) or not isinstance(sim, (int, float)) or not 0 < sim <= 1:
        die('similar must be a number above 0 and at most 1')
    if not all(isinstance(cfg[k], str) for k in ('embed_url', 'embed_model', 'embed_key_env')):
        die('embed_url, embed_model and embed_key_env must be strings')
    if not isinstance(cfg['write_headers'], bool):
        die('write_headers must be true or false')
    if not isinstance(cfg['exclude'], list) or not isinstance(cfg['tags_file'], str):
        die('exclude must be a list and tags_file a string')
    if cfg['naming'] not in ('kebab-case', 'date-prefix'):
        die('naming must be "kebab-case" or "date-prefix"')
    if not isinstance(cfg['title_keys'], list) or not isinstance(cfg['index_tags'], int):
        die('title_keys must be a list and index_tags a whole number')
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


def sha(data):
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- notes


YAML_ESC = {
    '0': '\0',
    'a': '\a',
    'b': '\b',
    't': '\t',
    'n': '\n',
    'v': '\v',
    'f': '\f',
    'r': '\r',
    'e': '\x1b',
    ' ': ' ',
    '"': '"',
    '/': '/',
    '\\': '\\',
    'N': '\x85',
    '_': '\xa0',
    'L': '\u2028',
    'P': '\u2029',
}


def yaml_escape(m):
    e = m[1]
    return chr(int(e[1:], 16)) if e[0] in 'xuU' else YAML_ESC.get(e, m[0])


def unquote_yaml(v):
    '''A header value without its quotes; escapes in a double-quoted value are decoded the YAML way.'''
    v = v.strip()
    if len(v) > 1 and v[0] == v[-1] == '"':
        v = re.sub(r'\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|.)', yaml_escape, v[1:-1])
    elif len(v) > 1 and v[0] == v[-1] == "'":
        v = v[1:-1].replace("''", "'")
    return v.encode('utf-16', 'surrogatepass').decode('utf-16', 'replace')


class Note:
    def __init__(self, path, root, cfg):
        self.path, self.rel = path, path.relative_to(root).as_posix()
        self.raw = path.read_bytes()
        self.sha = sha(self.raw)
        self.text = self.raw.decode('utf-8', errors='replace').lstrip(BOM)
        m = HEADER_RE.match(self.text)
        self.has_header = bool(m)
        head, self.body = {}, self.text[m.end() :] if m else self.text
        key = None
        for line in (m.group(1) if m else '').splitlines():
            kv = re.match(r'([A-Za-z_][\w-]*):\s*(.*)$', line)
            item = re.match(r'\s*-\s*(.+)$', line)
            if kv:
                key = kv[1].lower()
                head[key] = kv[2].strip()
            elif item and key == 'tags':
                head['tags'] += ',' + item[1]
        self.head = head
        self.tags = [t for t in (x.strip(' \'"#') for x in re.split(r'[,\[\]]', head.get('tags', ''))) if t]
        h1 = re.search(r'(?m)^#[ \t]+(.+?)[ \t#]*$', self.body)
        named = next(
            (t for t in (re.sub(r'\s+', ' ', unquote_yaml(head.get(k, ''))).strip() for k in cfg['title_keys']) if t),
            '',
        )
        self.title = re.sub(r'\s+', ' ', named or (h1[1] if h1 else '') or self.path.stem).strip()
        desc = re.sub(r'\s+', ' ', unquote_yaml(head.get('description') or head.get('summary') or ''))
        self.desc = desc if len(desc) <= 160 else desc[:157].rstrip() + '...'
        self.cfg = cfg
        self.is_stub = STUB in self.body and len(self.body) < 500

    def generated_free(self):
        '''Body without the index block and the Related list, which tools rewrite.'''
        body = re.sub(
            re.escape(self.cfg['index_start']) + r'.*?' + re.escape(self.cfg['index_end']), '', self.body, flags=re.S
        )
        return re.sub(r'(?ms)^## Related[ \t]*$.*?(?=^## |\Z)', '', body)

    def words(self):
        return re.findall(r'\w+', self.generated_free().lower())

    def original(self):
        stem = self.path.stem.removesuffix('.transcript').lower()
        for sib in self.path.parent.iterdir():
            if sib.suffix.lower() in SOURCE_EXTS and sib.stem.lower() == stem:
                return sib.name
        return None


def is_readme(name):
    return name.lower() == 'readme.md'


def excluded(rel, name, cfg):
    '''A glob starting with "/" matches the path from the folder you named; any other glob matches the
    path or the bare name.'''
    return any(
        fnmatch.fnmatch(rel, g[1:]) if g.startswith('/') else fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(name, g)
        for g in cfg['exclude']
    )


def folders(root, cfg, skip_files=()):
    '''Yield (folder, notes) for every folder that is not skipped: hidden, .ignore, git checkout, node_modules,
    exclude globs. The root itself is yours to name, so only its .ignore applies to it. Stubs left by apply
    are not notes.'''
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
            Note(here / f, root, cfg)
            for f in sorted(files, key=lambda f: (f.casefold(), f))
            if f.lower().endswith('.md')
            and not f.startswith('.')
            and not is_readme(f)
            and (here / f).resolve() not in skip_files
            and not excluded((here / f).relative_to(root).as_posix(), f, cfg)
        ]
        yield here, [n for n in notes if not n.is_stub]


def write_bytes(path, data):
    '''Write bytes through a temp file; do nothing when the content is the same.'''
    if path.is_symlink():
        print(f'skipped (symlink, left as is): {path}', file=sys.stderr)
        return False
    if path.is_file() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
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


def index_block(notes, cfg):
    lines = []
    for n in notes:
        title = n.title.replace('\\', '\\\\').replace('[', '\\[').replace(']', '\\]')
        line = f'- [{title}]({quote(n.path.name)})' + (cfg['index_separator'] + n.desc if n.desc else '')
        tags = list(dict.fromkeys(n.tags))[: cfg['index_tags']]
        lines.append(line + (' · tags: ' + ', '.join(tags) if tags else ''))
    return '\n'.join(
        [
            cfg['index_start'],
            *(lines or ([cfg['index_empty_line']] if cfg['index_empty_line'] else [])),
            cfg['index_end'],
        ]
    )


def with_index(text, notes, cfg):
    '''New README text, or None when the markers are malformed or there is nothing to list. Only the block
    between the markers is ever replaced. A first insert goes directly above "## Related", which a link-list
    job may rewrite to its end.'''
    start, end = cfg['index_start'], cfg['index_end']
    nl = '\r\n' if '\r\n' in text else '\n'
    block = index_block(notes, cfg).replace('\n', nl)
    s, e = text.find(start), text.find(end)
    if s != -1 or e != -1:
        if s == -1 or e < s or text.count(start) > 1 or text.count(end) > 1:
            return None
        return text[:s] + block + text[e + len(end) :]
    if not notes:
        return text
    section = cfg['index_heading'] + nl + block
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
            new = f'# {folder.name}\n\n{cfg["index_heading"]}\n{index_block(notes, cfg)}\n'
        else:
            old = readme.read_bytes().decode('utf-8', errors='replace')
            new = with_index(old, notes, cfg)
            if new is None:
                print(f'warn: malformed organize markers, skipped: {readme.relative_to(root).as_posix()}')
                continue
            if new == old:
                continue
        readme = readme or folder / 'README.md'
        changed += 1
        print(f'{"would write" if dry else "wrote"} index: {readme.relative_to(root).as_posix()}')
        if not dry:
            write_bytes(readme, new.encode('utf-8'))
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
            write_bytes(n.path, bom + head + n.raw[len(bom) :])
            print(f'wrote header: {n.rel}')
        if not n.tags:
            out.append(f'- `{n.rel}`: no tags')
        for t in n.tags:
            if t.lower() not in allowed:
                near = difflib.get_close_matches(t.lower(), sorted(allowed), 1, 0.6)
                out.append(f'- `{n.rel}`: tag `{t}` is not on the list' + (f' (closest: `{near[0]}`)' if near else ''))
    return out


# ---------------------------------------------------------------- plan


def norm(s):
    return re.sub(r'(?<=\d),(?=\d)', '', re.sub(r'\s+', ' ', s.lower()))


def facts(text):
    '''Numbers, dates, URLs, amounts, wiki links and capitalised names, normalised for comparison.'''
    found = {}
    for f in FACT_RE.findall(text):
        f = f.rstrip('.,;:')
        if f and not re.fullmatch(r'\d', f):
            found.setdefault(norm(f).replace('$ ', '$'), f)
    return found


def has_fact(key, haystack):
    return re.search(r'(?<![\w])(?<!\d[.,])' + re.escape(key) + r'(?![\w])(?![.,]\d)', haystack) is not None


def only_in(other, keep):
    hay = norm(keep).replace('$ ', '$')
    return sorted(f for k, f in facts(other).items() if not has_fact(k, hay))


def kebab(s):
    s = unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode()
    return re.sub(r'[^a-z0-9]+', '-', s.lower()).strip('-')


def name_ok(stem, naming):
    return re.fullmatch(KEBAB if naming == 'kebab-case' else r'\d{4}-\d{2}-\d{2}-' + KEBAB, stem) is not None


def suggest_name(n, naming):
    stem = kebab(n.path.stem)
    if naming == 'date-prefix':
        m = re.match(r'\d{4}-\d{2}-\d{2}', n.head.get('date', '')) or re.match(r'\d{4}-\d{2}-\d{2}', n.path.stem)
        day = m[0] if m else datetime.fromtimestamp(n.path.stat().st_mtime).date().isoformat()
        stem = day + '-' + re.sub(r'^\d{4}-\d{2}-\d{2}-?', '', stem).strip('-')
    return stem


def cand_id(kind, files):
    return f'{kind}-' + hashlib.sha1((kind + '|' + '|'.join(sorted(files))).encode()).hexdigest()[:8]


def chunks(text, size=1500):
    '''Paragraph groups of about `size` characters; the unit the embedding model sees.'''
    out, cur = [], ''
    for block in re.split(r'\n\s*\n', text):
        block = block.strip()
        for para in (block[i : i + size] for i in range(0, len(block), size)):
            if cur and len(cur) + 2 + len(para) > size:
                out.append(cur)
                cur = ''
            cur = f'{cur}\n\n{para}' if cur else para
    return [c for c in out + [cur] if c.strip()]


def embed(texts, cfg, batch=32):
    '''Vectors from an OpenAI-compatible embeddings endpoint, such as a model server on this machine.'''
    import urllib.request

    headers = {'Content-Type': 'application/json'}
    key = os.environ.get(cfg['embed_key_env'], '') if cfg['embed_key_env'] else ''
    if key:
        headers['Authorization'] = f'Bearer {key}'
    vecs = []
    for i in range(0, len(texts), batch):
        body = json.dumps({'model': cfg['embed_model'], 'input': texts[i : i + batch]}).encode()
        req = urllib.request.Request(cfg['embed_url'].rstrip('/') + '/embeddings', body, headers)
        with urllib.request.urlopen(req, timeout=300) as r:
            data = json.load(r)['data']
        if len(data) != len(texts[i : i + batch]):
            raise ValueError(f'asked for {len(texts[i : i + batch])} vectors, got {len(data)}')
        vecs += [d['embedding'] for d in sorted(data, key=lambda d: d['index'])]
    return vecs


def note_pairs(owners, M, sim, block=1000):
    '''{(owner_a, owner_b): [(chunk_i, chunk_j), ...]} for chunk pairs of different owners at cosine >= sim.
    `owners[i]` names the note of row i of M; rows must be unit length. Works on vectors from any existing index too.'''
    import numpy as np

    pairs = {}
    for a in range(0, len(owners), block):
        r, c = np.nonzero(M[a : a + block] @ M.T >= sim)
        for i, j in zip(r + a, c, strict=True):
            if i < j and owners[i] != owners[j]:
                k, hit = (
                    ((owners[i], owners[j]), (int(i), int(j)))
                    if owners[i] < owners[j]
                    else ((owners[j], owners[i]), (int(j), int(i)))
                )
                pairs.setdefault(k, []).append(hit)
    return pairs


def similar_pairs(pool, cfg):
    '''Pairs of notes that say the same thing in other words, by chunk embeddings. Off unless embed_url is set.'''
    try:
        import numpy as np
    except ImportError:
        die('embed_url is set but numpy is not installed (pip install numpy)')
    owners, texts = [], []
    for n in pool:
        for c in chunks(n.generated_free()):
            owners.append(n.rel)
            texts.append(c)
    if not texts:
        return {}
    M = np.array(embed(texts, cfg), dtype=np.float32)
    M /= np.linalg.norm(M, axis=1, keepdims=True) + 1e-9
    pairs = note_pairs(owners, M, cfg['similar'])
    return {k: (len(v), round(float(max(M[i] @ M[j] for i, j in v)), 3)) for k, v in pairs.items()}


def run_plan(notes, cfg, skipped=None):
    '''Candidates, deterministic: identical bodies, near-duplicates, converted copies and
    names that break the naming rule, plus notes alike in meaning when embed_url is set. Each carries a stable
    id, the files' hashes and its evidence.'''
    by_rel = {n.rel: n for n in notes}
    words = {n.rel: n.words() for n in notes if not n.original()}

    def cand(kind, files, **evidence):
        return {
            'id': cand_id(kind, files),
            'kind': kind,
            'files': files,
            'sha256': {f: by_rel[f].sha for f in files},
            **evidence,
        }

    out = []
    same = {}
    for n in notes:
        if words.get(n.rel):
            same.setdefault(' '.join(words[n.rel]), []).append(n)
    pool = []
    for group in same.values():
        keep, *rest = sorted(group, key=lambda n: (len(n.rel), n.rel))
        pool.append(keep)
        if rest:
            out.append(
                cand(
                    'same',
                    [keep.rel, *(o.rel for o in rest)],
                    keep_suggest=keep.rel,
                    only_in_other={o.rel: only_in(o.body, keep.body) for o in rest},
                )
            )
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
    near = set()
    for (a, b), c in sorted(shared.items()):
        j = c / (len(shingles[a]) + len(shingles[b]) - c)
        if j >= cfg['near_dup']:
            near.add((min(a, b), max(a, b)))
            keep, other = sorted((by_rel[a], by_rel[b]), key=lambda n: (-len(words[n.rel]), n.rel))
            out.append(
                cand(
                    'near',
                    [keep.rel, other.rel],
                    keep_suggest=keep.rel,
                    similarity=round(j, 3),
                    only_in_other={other.rel: only_in(other.body, keep.body)},
                )
            )
    if cfg['embed_url']:
        try:
            found = similar_pairs(pool, cfg)
        except (OSError, ValueError, KeyError, TypeError) as e:
            found = {}
            msg = f'similar: skipped, embeddings endpoint {cfg["embed_url"]} failed: {e}'
            print(f'organize.py: {msg}', file=sys.stderr)
            if skipped is not None:
                skipped.append(msg)
        for (a, b), (hits, best) in sorted(found.items()):
            if (a, b) not in near:
                keep, other = sorted((by_rel[a], by_rel[b]), key=lambda n: (-len(words[n.rel]), n.rel))
                out.append(
                    cand(
                        'similar',
                        [keep.rel, other.rel],
                        keep_suggest=keep.rel,
                        matched_chunks=hits,
                        score=best,
                        only_in_other={other.rel: only_in(other.body, keep.body)},
                        note='same meaning, different words: read both before proposing a merge',
                    )
                )
    for n in notes:
        if n.original():
            out.append(
                cand(
                    'conv',
                    [n.rel],
                    original=n.original(),
                    note='a converted copy: regenerate it with convert, do not merge or rename it',
                )
            )
        elif not name_ok(n.path.stem, cfg['naming']):
            new = suggest_name(n, cfg['naming'])
            taken = any(p.name.casefold() == new.casefold() + '.md' for p in n.path.parent.iterdir())
            out.append(cand('name', [n.rel], rule=cfg['naming'], suggested=None if taken or not new else new + '.md'))
    return out


def write_candidates(root, notes, cfg, out_path, dry):
    skipped = []
    cands = run_plan(notes, cfg, skipped)
    doc = {'version': 1, 'root': str(root), 'naming': cfg['naming'], 'candidates': cands}
    if skipped:
        doc['skipped'] = skipped
    if not dry:
        write_bytes(out_path, (json.dumps(doc, indent=1, ensure_ascii=False) + '\n').encode('utf-8'))
    print(f'{"candidates (not written)" if dry else "candidates"}: {len(cands)} -> {out_path}')
    for c in cands:
        print(f'  {c["id"]}  {c["kind"]:5} {", ".join(c["files"])}')
    return len(cands)


# ---------------------------------------------------------------- check


def load_plan(plan_path, cand_path, folder):
    plan_path = Path(plan_path).expanduser()
    if not plan_path.is_file():
        die(f'not a file: {plan_path}')
    cand_path = Path(cand_path).expanduser() if cand_path else plan_path.parent / CANDIDATES
    if not cand_path.is_file():
        die(f'candidates file not found: {cand_path} (run plan first, or pass --candidates)')
    try:
        cand = json.loads(cand_path.read_text(encoding='utf-8'))
        root = Path(folder).expanduser() if folder else Path(cand['root'])
        cand['candidates']
    except (ValueError, KeyError, TypeError) as e:
        die(f'candidates file {cand_path} is not a candidates file: {e}')
    if not root.is_dir():
        die(f'not a folder: {root}')
    try:
        plan = json.loads(plan_path.read_text(encoding='utf-8'))
    except ValueError as e:
        plan = e
    return plan, cand, root.resolve()


def strs(v, n=None):
    return isinstance(v, list) and v and all(isinstance(x, str) and x for x in v)


def check_plan(plan, cand, root, cfg):
    '''Return the list of problems; an empty list means the plan may be applied.'''
    if isinstance(plan, Exception):
        return [f'plan is not valid JSON: {plan}']
    items = plan.get('items') if isinstance(plan, dict) else None
    if not isinstance(items, list) or not items:
        return ['plan must be an object with a non-empty "items" list']
    byid = {c['id']: c for c in cand['candidates']}
    errs, used = [], {}

    def touch(rel, iid):
        if rel in used:
            errs.append(f'{iid}: {rel} is already used by {used[rel]} (a file may be touched once)')
        used[rel] = iid

    for k, it in enumerate(items):
        iid = it.get('id') if isinstance(it, dict) and isinstance(it.get('id'), str) else f'item {k}'
        if not isinstance(it, dict):
            errs.append(f'{iid}: must be an object')
            continue
        c = byid.get(it.get('id'))
        act = it.get('action')
        if c is None:
            errs.append(f'{iid}: id is not in candidates.json')
            continue
        if not isinstance(it.get('reason'), str) or not it['reason'].strip():
            errs.append(f'{iid}: needs a reason')
        if act == 'merge' and c['kind'] in ('same', 'near', 'similar'):
            keep, drop, text = it.get('keep'), it.get('drop'), it.get('merged_text')
            if keep not in c['files'] or not strs(drop) or not set(drop) <= set(c['files']) - {keep}:
                errs.append(f'{iid}: keep and drop must come from the candidate files {c["files"]}, drop without keep')
                continue
            if not isinstance(text, str) or not text.strip():
                errs.append(f'{iid}: merged_text must be the full text of the surviving note')
                continue
            for rel in [keep, *drop]:
                touch(rel, iid)
            notes = {}
            for rel in [keep, *drop]:
                p = root / rel
                if p.is_symlink() or not p.is_file():
                    errs.append(f'{iid}: {rel} is missing or a symlink')
                elif sha(p.read_bytes()) != c['sha256'][rel]:
                    errs.append(f'{iid}: {rel} changed since the plan was made; run plan again')
                else:
                    notes[rel] = Note(p, root, cfg)
            if len(notes) < 1 + len(drop):
                continue
            if notes[keep].has_header and not HEADER_RE.match(text):
                errs.append(f'{iid}: {keep} has a header; merged_text must keep one')
            have = norm(text).replace('$ ', '$')
            for rel, src in [(keep, notes[keep].generated_free()), *((d, notes[d].generated_free()) for d in drop)]:
                for key, f in facts(src).items():
                    if not has_fact(key, have):
                        errs.append(f'{iid}: merged_text drops "{f}" from {rel}')
        elif act == 'rename' and c['kind'] == 'name':
            src, dst = it.get('from'), it.get('to')
            if src not in c['files'] or not isinstance(dst, str) or not dst:
                errs.append(f'{iid}: from must be {c["files"]} and to a file name')
                continue
            touch(src, iid)
            p = root / src
            new = posixpath.join(posixpath.dirname(src), dst)
            if '/' in dst or not dst.endswith('.md'):
                errs.append(f'{iid}: to must be a .md file name in the same folder, got {dst}')
                continue
            touch(new, iid)
            if not name_ok(dst[:-3], cfg['naming']):
                errs.append(f'{iid}: {dst} does not follow the {cfg["naming"]} rule')
            if new != src and any(q.name.casefold() == dst.casefold() for q in p.parent.iterdir() if q.name != p.name):
                errs.append(f'{iid}: {new} already exists')
            if p.is_symlink() or not p.is_file():
                errs.append(f'{iid}: {src} is missing or a symlink')
            elif sha(p.read_bytes()) != c['sha256'][src]:
                errs.append(f'{iid}: {src} changed since the plan was made; run plan again')
        else:
            kinds = 'merge: same, near, similar; rename: name'
            errs.append(f'{iid}: action "{act}" does not fit a {c["kind"]} candidate ({kinds})')
    return errs


# ---------------------------------------------------------------- apply


def add_alias(text, alias):
    '''Add alias to the header's aliases; create the header when there is none.'''
    q = json.dumps(alias, ensure_ascii=False)
    m = HEADER_RE.match(text)
    if not m:
        return f'---\naliases: [{q}]\n---\n\n' + text
    nl = '\r\n' if '\r\n' in m.group(1) or '\r\n' in text[: m.end()] else '\n'
    lines = m.group(1).splitlines()
    for i, ln in enumerate(lines):
        kv = re.match(r'aliases:\s*(.*?)\s*$', ln)
        if not kv:
            continue
        v = kv[1]
        if v.startswith('[') and v.endswith(']'):
            inner = v[1:-1].strip()
            lines[i] = f'aliases: [{inner + ", " if inner else ""}{q}]'
        elif not v:
            j = i
            while j + 1 < len(lines) and re.match(r'\s+-\s', lines[j + 1]):
                j += 1
            lines.insert(j + 1, (re.match(r'\s*', lines[j])[0] if j > i else '  ') + f'- {q}')
        else:
            lines[i] = f'aliases: [{v}, {q}]'
        break
    else:
        lines.append(f'aliases: [{q}]')
    return text[: m.start(1)] + nl.join(lines) + text[m.end(1) :]


def rewrite_links(text, here, moves, unique):
    '''Point [[wiki]], ![[embed]] and relative markdown links at the new names. `here` is the linking note's
    path from the folder root; `moves` maps old path to new path; `unique` holds the stems that name one note.'''
    wiki = {}
    for old, new in moves.items():
        if '/' in old:
            wiki[old[:-3].casefold()] = new[:-3]
        if posixpath.basename(old[:-3]).casefold() in unique:
            wiki.setdefault(posixpath.basename(old[:-3]).casefold(), posixpath.basename(new[:-3]))

    folded = {k.casefold(): v for k, v in moves.items()}

    def w(m):
        target = m[2].strip()
        t = target[:-3] if target.endswith('.md') else target
        if t.startswith(('./', '../')):
            dest = folded.get(posixpath.normpath(posixpath.join(posixpath.dirname(here), t)).casefold() + '.md')
            new = dest and posixpath.relpath(dest[:-3], posixpath.dirname(here) or '.')
            new = new if not new or new.startswith('../') else './' + new
        else:
            new = wiki.get(posixpath.normpath(t).casefold() if '/' in t else t.casefold())
        return m[0] if new is None else f'{m[1]}[[{new}{m[3] or ""}{m[4] or ""}]]'

    def md(m):
        raw = m[2]
        angle = raw.startswith('<')
        target = raw[1:-1] if angle else raw
        mm = re.match(r'([^#?]*)([#?].*)?$', target)
        path, tail = mm[1], mm[2] or ''
        if not path or re.match(r'[A-Za-z][A-Za-z0-9+.-]*:|/', path):
            return m[0]
        dest = moves.get(posixpath.normpath(posixpath.join(posixpath.dirname(here), unquote(path))))
        if dest is None:
            return m[0]
        rel = posixpath.relpath(dest, posixpath.dirname(here) or '.')
        rel = rel if angle else quote(rel, safe='/')
        return f'{m[1]}{"<" + rel + ">" if angle else rel}{tail}{m[3]}'

    return MDLINK_RE.sub(md, WIKI_RE.sub(w, text))


def stub_text(here, dest):
    rel = posixpath.relpath(dest, posixpath.dirname(here) or '.')
    return f'Moved to [{posixpath.basename(dest)}]({quote(rel, safe="/")}). {STUB}\n'


def all_notes(root):
    for cur, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d != 'node_modules')
        for f in sorted(files):
            if f.lower().endswith('.md') and not f.startswith('.'):
                yield (Path(cur) / f).relative_to(root).as_posix()


def apply_plan(plan, cand, root, cfg, yes, dry, journal):
    errs = check_plan(plan, cand, root, cfg)
    if errs:
        print('plan refused:\n' + '\n'.join(f'- {e}' for e in errs))
        return 1
    moves, writes, aliases = {}, {}, {}
    for it in plan['items']:
        if it['action'] == 'rename':
            new = posixpath.join(posixpath.dirname(it['from']), it['to'])
            moves[it['from']] = new
            aliases[new] = [posixpath.basename(it['from'])[:-3]]
            print(f'rename {it["from"]} -> {new}: {it["reason"]}')
        else:
            for d in it['drop']:
                moves[d] = it['keep']
                aliases.setdefault(it['keep'], []).append(posixpath.basename(d)[:-3])
            print(f'merge {", ".join(it["drop"])} into {it["keep"]}: {it["reason"]}')
    if not yes:
        print('\nnothing changed. Approve these with --yes.')
        return 3
    stems = {}
    for rel in all_notes(root):
        stems.setdefault(posixpath.basename(rel)[:-3].casefold(), []).append(rel)
    unique = {s for s, v in stems.items() if len(v) == 1}
    texts = {}
    for it in plan['items']:
        if it['action'] == 'rename':
            texts[it['from']] = (root / it['from']).read_bytes().decode('utf-8', errors='replace')
        else:
            texts[it['keep']] = it['merged_text']
    final = {}  # new path -> text
    for it in plan['items']:
        if it['action'] == 'rename':
            src, dst = it['from'], moves[it['from']]
            n = Note(root / src, root, cfg)
            text = rewrite_links(texts[src], dst, moves, unique)
            if n.has_header or cfg['write_headers']:
                for a in aliases[dst]:
                    text = add_alias(text, a)
                writes[src] = None
            else:
                writes[src] = stub_text(src, dst).encode()
            final[dst] = text
        else:
            keep = it['keep']
            text = rewrite_links(texts[keep], keep, moves, unique)
            if Note(root / keep, root, cfg).has_header or cfg['write_headers'] or HEADER_RE.match(text):
                for a in aliases[keep]:
                    text = add_alias(text, a)
            final[keep] = text
            for d in it['drop']:
                writes[d] = stub_text(d, keep).encode()
    for dst, text in final.items():
        writes[dst] = text.encode('utf-8')
    done = set(writes)
    for rel in all_notes(root):
        p = root / rel
        if rel in done or p.is_symlink():
            continue
        old = p.read_bytes()
        try:
            text = old.decode('utf-8')
        except UnicodeDecodeError:
            continue
        new = rewrite_links(text, rel, moves, unique)
        if new != text:
            writes[rel] = new.encode('utf-8')
    entries = []
    for rel, data in sorted(writes.items()):
        p = root / rel
        before = p.read_bytes() if p.is_file() else None
        entries.append(
            {
                'path': rel,
                'before': None if before is None else base64.b64encode(before).decode(),
                'before_sha256': None if before is None else sha(before),
                'after_sha256': None if data is None else sha(data),
            }
        )
    if dry:
        print(f'dry run: {len(writes)} files would change; nothing written')
        return 0
    jpath = Path(journal).expanduser() if journal else root / f'organize-journal-{datetime.now():%Y%m%dT%H%M%S}.json'
    write_bytes(jpath, json.dumps({'version': 1, 'root': str(root), 'entries': entries}, indent=1).encode())
    for rel, data in sorted(writes.items()):
        if data is None:
            (root / rel).unlink()
        else:
            write_bytes(root / rel, data)
    print(f'applied {len(plan["items"])} items, {len(writes)} files changed; journal: {jpath}')
    return 0


def undo(journal, folder):
    jpath = Path(journal).expanduser()
    if not jpath.is_file():
        die(f'not a file: {jpath}')
    try:
        j = json.loads(jpath.read_text(encoding='utf-8'))
        root = Path(folder or j['root']).expanduser().resolve()
        entries = j['entries']
    except (ValueError, KeyError, TypeError) as e:
        die(f'{jpath} is not a journal: {e}')
    bad = []
    for e in entries:
        p = root / e['path']
        now = sha(p.read_bytes()) if p.is_file() else None
        if now not in (e['after_sha256'], e['before_sha256']) or p.is_symlink():
            bad.append(e['path'])
    if bad:
        print('undo refused, changed since apply:\n' + '\n'.join(f'- {b}' for b in bad))
        return 1
    for e in entries:
        p = root / e['path']
        if e['before'] is None:
            p.unlink(missing_ok=True)
        else:
            write_bytes(p, base64.b64decode(e['before']))
    print(f'restored {len(entries)} files from {jpath}')
    return 0


# ---------------------------------------------------------------- main


COMMANDS = ('index', 'tags', 'plan', 'check', 'apply', 'undo')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('args', nargs='+', metavar='[index|tags|plan|check|apply|undo] FOLDER|FILE')
    ap.add_argument('--dry-run', action='store_true', help='write nothing, print what would change')
    ap.add_argument('--check', action='store_true', help='exit 1 when there are findings')
    ap.add_argument('--yes', action='store_true', help='apply: approve every item in the plan')
    ap.add_argument('--settings', metavar='FILE')
    ap.add_argument('--out', metavar='PATH', help=f'where plan writes candidates (default FOLDER/{CANDIDATES})')
    ap.add_argument(
        '--candidates', metavar='PATH', help=f'check, apply: the candidates file (default {CANDIDATES} beside the plan)'
    )
    ap.add_argument(
        '--folder', metavar='DIR', help='check, apply, undo: the notes folder (default: the one in the file)'
    )
    ap.add_argument('--journal', metavar='PATH', help='apply: where to write the journal')
    a = ap.parse_args(argv)
    cmd, rest = (a.args[0], a.args[1:]) if a.args[0] in COMMANDS else ('all', a.args)
    if len(rest) != 1:
        ap.error('give exactly one folder' if cmd not in ('check', 'apply', 'undo') else 'give exactly one file')
    cfg = load_settings(a.settings)
    if cmd == 'undo':
        return undo(rest[0], a.folder)
    if cmd in ('check', 'apply'):
        plan, cand, root = load_plan(rest[0], a.candidates, a.folder)
        if cmd == 'apply':
            return apply_plan(plan, cand, root, cfg, a.yes, a.dry_run, a.journal)
        errs = check_plan(plan, cand, root, cfg)
        print('\n'.join(f'- {e}' for e in errs) if errs else f'plan ok: {len(plan["items"])} items')
        return 1 if errs else 0
    root = Path(rest[0]).expanduser()
    if not root.is_dir():
        die(f'not a folder: {root}')
    root = root.resolve()
    allowed = load_tags(cfg)
    out = Path(a.out).expanduser().resolve() if a.out else root / CANDIDATES

    if cmd in ('index', 'all'):
        run_index(root, cfg, a.dry_run, set())
    notes = [n for _, ns in folders(root, cfg) for n in ns]
    findings = 0
    if cmd in ('tags', 'all'):
        rows = run_tags(notes, allowed, cfg, a.dry_run)
        findings += len(rows)
        print('\n'.join(['## Tags', '', *(rows or ['None.']), '']))
    if cmd in ('plan', 'all'):
        findings += write_candidates(root, notes, cfg, out, a.dry_run)
    print(f'findings: {findings}')
    return 1 if a.check and findings else 0


if __name__ == '__main__':
    sys.exit(main())
