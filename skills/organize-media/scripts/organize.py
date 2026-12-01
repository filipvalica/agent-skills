#!/usr/bin/env python3
'''
organize.py: clean up a media or download library without deleting anything.

  inventory <root> [--out manifest.jsonl]   read-only census: types, junk, singleton wrapper folders
  plan <root> --out plan.json               snapshot + proposed junk, duplicate and scene-name ops
  check plan.json                           validate a plan (the agent edits it first); exit 1 on problems
  apply plan.json [--dry-run|--yes]         run a checked plan; writes a journal; exit 3 without --yes
  undo journal.json [--yes]                 put everything back exactly
  verify <root> [--also DIR]                every duplicate in quarantine still has a twin
    --settings FILE

Nothing is deleted: junk and duplicates move to a flat quarantine folder inside the library. A file that
changed since the plan, an existing target and a file touched twice are refused. Exit codes: 0 done,
1 check or verify failed, 2 bad usage or a missing settings file, 3 approval needed.
'''

import argparse, fnmatch, hashlib, json, os, re, shutil, sys
from collections import Counter
from datetime import datetime
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
DEFAULTS = {
    'exclude': [],
    'quarantine_dir': '_cleanup_quarantine',
    'junk_names': [],
    'junk_exts': [],
    'junk_patterns': [],
    'release_tokens': [],
}
# Files that ride along with one payload (covers, pointers): a folder holding one payload and only these is a wrapper.
SIDECAR_EXTS = {
    '.txt',
    '.nfo',
    '.url',
    '.jpg',
    '.jpeg',
    '.png',
    '.gif',
    '.ini',
    '.db',
    '.sfv',
    '.md5',
    '.diz',
    '.htm',
    '.html',
    '.cue',
    '.m3u',
    '.srt',
    '.xml',
    '.json',
    '.md',
}
# Quarantined for being junk or spent, not for being a copy: verify does not expect a twin for these.
NON_DUP_EXTS = SIDECAR_EXTS | {'.css', '.js', '.rar', '.zip', '.7z', '.tar', '.tgz', '.exe', '.bmp'}
EBOOK_TAG = re.compile(r'\((?:[\w -]*\b)?e-?book\b[\w ,-]*\)|^e-?book\b[\s-]*(?:pdf\b[\s-]*)?-\s*', re.I)
FORMAT_TAG = re.compile(r'\(\s*(?:(?:pdf|epub|mobi|azw3?|djvu)\s*,?\s*)+\)', re.I)
BRACKET_TAG = re.compile(r'\s*\[[^\]]*\]|\s*www\.\S+', re.I)
ISBN = re.compile(r'\bISBN[\s.:-]*[\dXx-]{10,17}\b', re.I)


def die(msg):
    print(f'organize.py: {msg}', file=sys.stderr)
    sys.exit(2)


def load_settings(named):
    named = named or os.environ.get('ORGANIZE_MEDIA_SETTINGS')
    xdg = os.environ.get('XDG_CONFIG_HOME') or str(Path.home() / '.config')
    path = Path(named).expanduser() if named else Path(xdg) / 'agent-skills/organize-media/settings.json'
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
    for k, default in DEFAULTS.items():
        if not isinstance(cfg[k], type(default)) or (
            isinstance(default, list) and not all(isinstance(x, str) for x in cfg[k])
        ):
            die(f'{k} must be a {"list of strings" if isinstance(default, list) else "string"}')
    q = cfg['quarantine_dir']
    if not q or '/' in q or q in ('.', '..'):
        die('quarantine_dir must be a plain folder name')
    return cfg


def load_rules(cfg):
    base = json.loads((SKILL / 'assets/junk.json').read_text(encoding='utf-8'))
    try:
        pats = [re.compile(p, re.I) for p in base['patterns'] + cfg['junk_patterns']]
    except re.error as e:
        die(f'junk_patterns holds a bad regular expression: {e}')
    toks = [
        t.strip()
        for t in (SKILL / 'assets/release-tokens.txt').read_text(encoding='utf-8').splitlines()
        if t.strip() and t[0] != '#'
    ] + cfg['release_tokens']
    toks = sorted({t.lower() for t in toks if t.strip()}, key=len, reverse=True)
    return {
        'names': {n.lower() for n in base['names'] + cfg['junk_names']},
        'exts': {e.lower() for e in base['exts'] + cfg['junk_exts']},
        'pats': pats,
        'tokens': re.compile(r'(?<![A-Za-z0-9])(?:' + '|'.join(map(re.escape, toks)) + r')(?![A-Za-z0-9])', re.I)
        if toks
        else None,
    }


def junk_reason(name, size, rules):
    low = name.lower()
    if size == 0:
        return 'zero-byte file'
    if low in rules['names'] or Path(low).suffix in rules['exts']:
        return 'junk name or type'
    return 'junk name pattern' if any(p.search(name) for p in rules['pats']) else ''


def clean_stem(stem, rules):
    s = EBOOK_TAG.sub(' ', stem)
    s = FORMAT_TAG.sub(' ', s)
    s = BRACKET_TAG.sub(' ', s)
    s = ISBN.sub(' ', s)
    if ' ' not in s.strip() and len(re.findall(r'[._]', s)) >= 2:
        s = re.sub(r'[._]+', ' ', s)
    if rules['tokens']:
        t = rules['tokens'].sub(' ', s)
        if t != s:
            s = (
                re.sub(r'\s*-\s*\w+\s*$', '', t)
                if re.search(r'-\s*\w+\s*$', t) and not re.search(r'\s-\s', t[-12:])
                else t
            )
    return re.sub(r'\s+', ' ', s).strip(' -_.')


def excluded(rel, cfg):
    parts = rel.split('/')
    return any(fnmatch.fnmatch(p, g) for g in cfg['exclude'] for p in parts) or any(
        fnmatch.fnmatch('/'.join(parts[:i]), g) for g in cfg['exclude'] for i in range(1, len(parts) + 1)
    )


def walk(root, cfg):
    files = {}
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath).relative_to(root).as_posix()
        here = '' if here == '.' else here
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not (here == '' and d == cfg['quarantine_dir'])
            and not os.path.islink(os.path.join(dirpath, d))
            and not excluded(f'{here}/{d}'.lstrip('/'), cfg)
        )
        for f in sorted(filenames):
            p = os.path.join(dirpath, f)
            rel = f'{here}/{f}'.lstrip('/')
            if not os.path.islink(p) and not excluded(rel, cfg):
                st = os.stat(p)
                files[rel] = [st.st_size, st.st_mtime_ns]
    return files


def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def keep_key(rel):
    return (0 if Path(rel).suffix else 1, rel.count('/'), len(rel), rel)


def singletons(files):
    by_dir = {}
    for rel in files:
        by_dir.setdefault(rel.rpartition('/')[0], []).append(rel)
    parents = {d.rpartition('/')[0] for d in by_dir if d}
    out = []
    for d, fs in sorted(by_dir.items()):
        pay = [f for f in fs if Path(f).suffix.lower() not in SIDECAR_EXTS]
        if d and d not in parents and len(pay) == 1:
            out.append({'folder': d, 'payload': pay[0], 'sidecars': [f for f in fs if f != pay[0]]})
    return out


def cmd_inventory(a, cfg):
    root = Path(a.root).resolve()
    if not root.is_dir():
        die(f'folder not found: {root}')
    rules = load_rules(cfg)
    files = walk(root, cfg)
    exts, tops = Counter(), Counter()
    if a.out:
        with open(a.out, 'w', encoding='utf-8') as fh:
            for rel, (size, _) in files.items():
                fh.write(
                    json.dumps(
                        {
                            'rel': rel,
                            'size': size,
                            'ext': Path(rel).suffix.lower(),
                            'top': rel.split('/')[0],
                            'depth': rel.count('/') + 1,
                        },
                        ensure_ascii=False,
                    )
                    + '\n'
                )
    for rel in files:
        exts[Path(rel).suffix.lower() or '(none)'] += 1
        tops[rel.split('/')[0]] += 1
    junk = [r for r, (s, _) in files.items() if junk_reason(Path(r).name, s, rules)]
    wraps = singletons(files)
    print(f'root: {root}\nfiles: {len(files)}   size: {sum(s for s, _ in files.values()) / 1e6:.1f} MB')
    print('top extensions: ' + '  '.join(f'{e}={n}' for e, n in exts.most_common(20)))
    print(f'singleton wrapper folders (one payload plus sidecars): {len(wraps)}')
    for w in wraps[:10]:
        print(f'    {w["folder"]}')
    print(f'junk files (the whole tree, not only folders you restructure): {len(junk)}')
    for j in junk[:10]:
        print(f'    {j}')
    print(f'top-level entries ({len(tops)}):')
    for name, n in tops.most_common():
        print(f'  {n:>6}  {name}')


def cmd_plan(a, cfg):
    root = Path(a.root).resolve()
    out = Path(a.out).resolve()
    if not root.is_dir():
        die(f'folder not found: {root}')
    if root in out.parents or out == root:
        die('the plan file must be outside the library')
    if out.exists() and not a.force:
        die(f'{out} exists; pass --force to replace it')
    rules = load_rules(cfg)
    files = walk(root, cfg)
    ops, taken = [], set(files)
    junk = {r for r, (s, _) in files.items() if junk_reason(Path(r).name, s, rules)}
    by_size = {}
    for r, (s, _) in files.items():
        if r not in junk and s:
            by_size.setdefault(s, []).append(r)
    losers = set()
    for group in by_size.values():
        by_hash = {}
        for r in group if len(group) > 1 else []:
            by_hash.setdefault(sha(root / r), []).append(r)
        for twins in by_hash.values():
            twins.sort(key=keep_key)
            for r in twins[1:]:
                losers.add(r)
                ops.append({'op': 'QUARANTINE', 'src': r, 'keep': twins[0], 'reason': f'exact duplicate of {twins[0]}'})
    for r in sorted(junk):
        ops.append({'op': 'QUARANTINE', 'src': r, 'reason': junk_reason(Path(r).name, files[r][0], rules)})
    for r in sorted(set(files) - junk - losers):
        p = Path(r)
        new = clean_stem(p.stem, rules)
        dst = str(p.with_name(new + p.suffix)).replace(os.sep, '/')
        if new and new != p.stem and dst not in taken:
            taken.add(dst)
            ops.append({'op': 'MOVE', 'src': r, 'dst': dst, 'reason': 'release tags or separators'})
    for i, op in enumerate(ops, 1):
        op['id'] = i
    plan = {
        'version': 1,
        'root': str(root),
        'quarantine': cfg['quarantine_dir'],
        'created': datetime.now().isoformat(timespec='seconds'),
        'singletons': singletons(files),
        'ops': ops,
        'files': files,
    }
    out.write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding='utf-8')
    c = Counter(o['reason'].split(' of ')[0] for o in ops)
    print(f'plan: {out}\nops: {len(ops)}   ' + '  '.join(f'{k}={n}' for k, n in sorted(c.items())))
    print(f'singleton wrapper folders to collapse by hand in the plan: {len(plan["singletons"])}')
    print('Edit the plan (add MOVE ops for the category tree and for singletons), then run check.')


def load_plan(path):
    try:
        plan = json.loads(Path(path).read_text(encoding='utf-8'))
        assert plan['version'] == 1 and isinstance(plan['ops'], list) and isinstance(plan['files'], dict)
        Path(plan['root'])
        assert isinstance(plan['quarantine'], str)
    except (OSError, ValueError, KeyError, AssertionError, TypeError) as e:
        die(f'cannot read plan {path}: {e!r}')
    return plan


def norm(rel, q):
    if not isinstance(rel, str) or not rel or rel.startswith('/'):
        return None
    n = os.path.normpath(rel).replace(os.sep, '/')
    return None if n.startswith('..') or n == '.' or n.split('/')[0] == q else n


def flat_name(rel):
    p = rel.split('/')
    return (f'{p[-2]} - {p[-1]}' if len(p) > 1 else p[-1]).replace('/', '_')


def bump(path, taken):
    p, n = path, 2
    while p in taken or os.path.lexists(p):
        p = path.with_name(f'{path.stem} ({n}){path.suffix}' if path.suffix else f'{path.name} ({n})')
        n += 1
    return p


def under(snapshot, rel):
    pre = rel + '/'
    return {k: tuple(v) for k, v in snapshot.items() if k == rel or k.startswith(pre)}


def current(root, rel):
    p = root / rel
    if p.is_file():
        st = p.stat()
        return {rel: (st.st_size, st.st_mtime_ns)}
    out = {}
    for dp, _d, fn in os.walk(p):
        for f in fn:
            fp = os.path.join(dp, f)
            if not os.path.islink(fp):
                st = os.stat(fp)
                out[Path(fp).relative_to(root).as_posix()] = (st.st_size, st.st_mtime_ns)
    return out


def check_plan(plan, cfg):
    '''Return (errors, resolved) where resolved is a list of (op, src, dst) as absolute paths.'''
    root, q, errs, res = Path(plan['root']), plan['quarantine'], [], []
    if not root.is_dir():
        return [f'library folder not found: {root}'], []
    snap, srcs, dsts, quar, keeps, taken = plan['files'], [], set(), set(), [], set()
    for i, op in enumerate(plan['ops'], 1):
        tag = f'op {op.get("id", i)}' if isinstance(op, dict) else f'op {i}'
        kind = op.get('op') if isinstance(op, dict) else None
        if kind not in ('MOVE', 'QUARANTINE'):
            errs.append(f'{tag}: op must be MOVE or QUARANTINE')
            continue
        src = norm(op.get('src'), q)
        if not src:
            errs.append(f'{tag}: bad src {op.get("src")!r}')
            continue
        want = under(snap, src)
        if not want:
            errs.append(f'{tag}: {src} is not in the plan snapshot')
        elif current(root, src) != want:
            errs.append(f'{tag}: {src} changed since the plan was made; run plan again')
        if excluded(src, cfg):
            errs.append(f'{tag}: {src} is excluded by your settings')
        if src in srcs:
            errs.append(f'{tag}: {src} is touched twice')
        srcs.append(src)
        if kind == 'QUARANTINE':
            quar.add(src)
            if op.get('keep'):
                keeps.append((tag, norm(op['keep'], q)))
            dst = bump(root / q / flat_name(src), taken)
            taken.add(dst)
            res.append((op, root / src, dst))
            continue
        dst = norm(op.get('dst'), q)
        if not dst:
            errs.append(f'{tag}: bad dst {op.get("dst")!r}')
            continue
        if dst == src or dst.startswith(src + '/'):
            errs.append(f'{tag}: dst {dst} is the same place as src')
        if (root / src).is_file() and Path(dst).suffix != Path(src).suffix:
            errs.append(f'{tag}: the extension changes from {Path(src).suffix!r} to {Path(dst).suffix!r}')
        if excluded(dst, cfg):
            errs.append(f'{tag}: {dst} is excluded by your settings')
        if os.path.lexists(root / dst):
            errs.append(f'{tag}: target {dst} already exists')
        if dst in dsts:
            errs.append(f'{tag}: target {dst} is used twice')
        dsts.add(dst)
        parent = Path(dst).parent
        for anc in [parent, *parent.parents]:
            if str(anc) != '.' and (root / anc).exists() and not (root / anc).is_dir():
                errs.append(f'{tag}: {anc} is a file, not a folder')
        res.append((op, root / src, root / dst))
    sset = set(srcs)
    for s in srcs:
        if any('/'.join(s.split('/')[:k]) in sset for k in range(1, s.count('/') + 1)):
            errs.append(f'{s} is touched twice (inside another op\'s folder)')
    for tag, k in keeps:
        if not k or k not in snap or k in quar or any(k.startswith(x + '/') for x in quar):
            errs.append(f'{tag}: the kept copy {k} is missing or is quarantined too')
    return errs, res


def cmd_check(a, cfg):
    plan = load_plan(a.plan)
    errs, _ = check_plan(plan, cfg)
    for e in errs:
        print(f'  {e}')
    print(f'check: {"FAILED, " + str(len(errs)) + " problem(s)" if errs else "ok, " + str(len(plan["ops"])) + " ops"}')
    return 1 if errs else 0


def cmd_apply(a, cfg):
    plan = load_plan(a.plan)
    errs, res = check_plan(plan, cfg)
    if errs:
        for e in errs:
            print(f'  {e}')
        print('apply: refused, the plan does not pass check')
        return 1
    root = Path(plan['root'])
    print(f'{len(res)} ops: ' + '  '.join(f'{k}={n}' for k, n in sorted(Counter(o["op"] for o, _, _ in res).items())))
    for op, src, dst in res[:40]:
        print(f'  {op["op"]:<10} {src.relative_to(root)} -> {dst.relative_to(root)}')
    if len(res) > 40:
        print(f'  ... and {len(res) - 40} more')
    if a.dry_run:
        print('dry run: nothing changed')
        return 0
    if not a.yes:
        print('Approval needed: show these to the user, then run again with --yes.')
        return 3
    stamp = datetime.now().strftime('%Y%m%dT%H%M%S')
    jpath = Path(a.journal_dir or Path(a.plan).resolve().parent) / f'organize-media-journal-{stamp}.json'
    qdir = root / plan['quarantine']
    journal = {
        'version': 1,
        'root': str(root),
        'quarantine': plan['quarantine'],
        'moves': [],
        'created_dirs': [],
        'pruned_dirs': [],
    }

    def save():
        jpath.write_text(json.dumps(journal, indent=1), encoding='utf-8')

    failed = 0
    for _op, src, dst in res:
        try:
            missing = [p for p in reversed([dst.parent, *dst.parent.parents]) if not p.exists() and root in p.parents]
            dst.parent.mkdir(parents=True, exist_ok=True)
            journal['created_dirs'] += [p.relative_to(root).as_posix() for p in missing]
            shutil.move(str(src), str(dst))
            journal['moves'].append({'src': src.relative_to(root).as_posix(), 'dst': dst.relative_to(root).as_posix()})
        except OSError as e:
            failed += 1
            print(f'  FAILED {src.relative_to(root)}: {e}', file=sys.stderr)
    emptied = {p for _, src, _ in res for p in src.parents if root in p.parents and p != qdir and p.exists()}
    for d in sorted(emptied, key=lambda p: len(p.parts), reverse=True):
        try:
            d.rmdir()
            journal['pruned_dirs'].append(d.relative_to(root).as_posix())
        except OSError:
            pass
    save()
    print(f'done: {len(journal["moves"])} ok, {failed} failed, {len(journal["pruned_dirs"])} pruned\njournal: {jpath}')
    if qdir.is_dir():
        print(f'Next: verify "{root}", then review {qdir}. Do not leave it where automatic labelling tools scan.')
    return 1 if failed else 0


def cmd_undo(a, cfg):
    try:
        j = json.loads(Path(a.journal).read_text(encoding='utf-8'))
        root, moves = Path(j['root']), j['moves']
        assert j['version'] == 1
    except (OSError, ValueError, KeyError, AssertionError) as e:
        die(f'cannot read journal {a.journal}: {e!r}')
    errs = [f'{m["dst"]} is missing' for m in moves if not os.path.lexists(root / m['dst'])]
    errs += [f'{m["src"]} already exists' for m in moves if os.path.lexists(root / m['src'])]
    if errs:
        print('\n'.join(f'  {e}' for e in errs) + '\nundo: refused, the library no longer matches the journal')
        return 1
    print(f'{len(moves)} moves to reverse')
    if not a.yes:
        print('Approval needed: run again with --yes.')
        return 3
    for d in reversed(j['pruned_dirs']):
        (root / d).mkdir(parents=True, exist_ok=True)
    for m in reversed(moves):
        (root / m['src']).parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(root / m['dst']), str(root / m['src']))
    for d in sorted(j['created_dirs'], key=lambda s: s.count('/'), reverse=True):
        try:
            (root / d).rmdir()
        except OSError:
            pass
    print('undo: done')
    return 0


def cmd_verify(a, cfg):
    root = Path(a.root).resolve()
    qdir = root / cfg['quarantine_dir']
    if not qdir.is_dir():
        print(f'no quarantine folder at {qdir}; nothing to verify')
        return 0
    quar = {p: sha(p) for p in qdir.rglob('*') if p.is_file() and p.stat().st_size}
    sizes = {p.stat().st_size for p in quar}
    alive = set()
    for base in [root, *map(lambda x: Path(x).resolve(), a.also)]:
        for dp, dn, fn in os.walk(base):
            dn[:] = [d for d in dn if d != cfg['quarantine_dir']]
            alive |= {sha(os.path.join(dp, f)) for f in fn if os.path.getsize(os.path.join(dp, f)) in sizes}
    orphans = [p for p, h in quar.items() if h not in alive and p.suffix.lower() not in NON_DUP_EXTS]
    print(f'quarantined files: {len(quar)}   without a twin: {len(orphans)}')
    for p in orphans[:60]:
        print(f'  {p.relative_to(qdir)}')
    print(
        'Do not clear the quarantine until each of these is explained.'
        if orphans
        else 'SAFE: every quarantined copy still has a twin.'
    )
    return 1 if orphans else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--settings', metavar='FILE')
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name, args in {
        'inventory': [('root',), ('--out',)],
        'plan': [('root',), ('--out',), ('--force',)],
        'check': [('plan',)],
        'apply': [('plan',), ('--dry-run',), ('--yes',), ('--journal-dir',)],
        'undo': [('journal',), ('--yes',)],
        'verify': [('root',), ('--also',)],
    }.items():
        sp = sub.add_parser(name)
        sp.add_argument('--settings', metavar='FILE', dest='settings2')
        for arg in args:
            kw = {'action': 'store_true'} if arg[0] in ('--force', '--dry-run', '--yes') else {}
            if arg[0] == '--also':
                kw = {'action': 'append', 'default': []}
            if arg[0] == '--out' and name == 'plan':
                kw = {'required': True}
            sp.add_argument(*arg, **kw)
    a = ap.parse_args()
    cfg = load_settings(a.settings2 or a.settings)
    return {
        'inventory': cmd_inventory,
        'plan': cmd_plan,
        'check': cmd_check,
        'apply': cmd_apply,
        'undo': cmd_undo,
        'verify': cmd_verify,
    }[a.cmd](a, cfg) or 0


if __name__ == '__main__':
    sys.exit(main())
