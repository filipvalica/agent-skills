#!/usr/bin/env python3
'''
sanitize: write one "<stem> [sanitized].md" next to each source document, with company,
place, people, contract-number and money values swapped for numbered placeholders such as
{{Company-1}}. A private map file lets --restore put the real values back into text an AI
wrote from the sanitized copy.

Why {{..}} and not [[..]]: in Obsidian and other wiki-style notes, [[Company-1]] is a link,
so every placeholder would become a broken link.

Pipeline, per document (order matters: a later stage never sees inside an earlier
placeholder):
  1. text:  an existing "<stem>.md" next to the source is reused as-is; otherwise the source
            is converted in the run folder (pdftotext for text PDFs, docling for the rest,
            openpyxl/xlrd for workbooks, one markdown table per sheet).
  2. AIRedactX regex rules (secrets, email, phone, IPv6, IBAN; IPv4 is skipped): assets/airedactx_rules.tsv.
  3. terms: the terms TSV, literal aliases keyed by entity (all aliases of one company
     share one number), case-sensitive whole-word plus the ALL-CAPS form; --term adds more.
  4. regex rules (contract and document refs, money, URLs, tax and bank ids): assets/rules.tsv,
     then your own files listed under "rules" in the settings.
  5. person heuristic: "Firstname [M.] Surname" where Firstname is in the first-name list
     and the surname is a known surname or neither word is an English dictionary word.
Then a fixed-point check re-runs stages 2-5 on the output (must find nothing) and lists
INACTIVE terms that still appear, which is where a project codename that is also an
ordinary word shows up.

Numbering is shared per source folder (one map per folder), so a company is {{Company-1}}
in every file of one document set. Maps live in the state folder, never next to the documents.

Settings (paths, optional features) come from a JSON file: --settings, then
$SANITIZE_SETTINGS, then ${XDG_CONFIG_HOME:-~/.config}/agent-skills/sanitize/settings.json,
then settings.example.json in the skill folder. See settings.example.json for every key.

Usage:
  sanitize.py PATH [--dry-run] [--term "Acme=Company"]... [--save-terms] [--force]
              [--recursive] [--no-names] [--prune] [--include-md] [--include-ours] [--settings FILE]
  sanitize.py --restore FILE [--map MAPFILE | --map-for FOLDER] [--out FILE]
Exit: 0 ok, 1 residual matches after sanitizing (output still written, report says where), 2 error.
'''

import argparse, csv, datetime as dt, hashlib, json, os, re, shutil, subprocess, sys
from collections import Counter, defaultdict
from pathlib import Path

try:
    import regex as rule_re  # the AIRedactX rules use JS-style variable-width look-behinds
except ImportError:
    rule_re = None

HERE = Path(__file__).resolve().parent.parent  # the skill folder: settings.example.json, assets/
TAG = ' [sanitized]'
PH = re.compile(r'\{\{[A-Za-z][\w ]*-\d+\}\}')
DOC_EXTS = {'.pdf', '.docx', '.pptx', '.html', '.htm', '.txt', '.md'}
BOOK_EXTS = {'.xlsx', '.xlsm', '.xls'}
MAX_ROWS = 5000
SKIP_BUNDLED = {'IPv4'}
STEM_PRIORITY = {
    '.docx': 0,
    '.pptx': 1,
    '.xlsx': 2,
    '.xlsm': 2,
    '.xls': 3,
    '.pdf': 4,
    '.html': 5,
    '.htm': 5,
    '.txt': 6,
    '.md': 7,
}
PATH_STOP = {
    'project',
    'projects',
    'customers',
    'customer',
    'work',
    'internal',
    'meetings',
    'notes',
    'final',
    'draft',
    'copy',
    'docs',
}

# Filled by configure(); module-level so tests can monkeypatch single values.
SETTINGS_FILE = None
TERMS = RULES = BUNDLED = STATE = MAPS = FIRST_NAMES = LAST_NAMES = DICT = TEMP = None
DOCLING = 'docling'
SHEET_CSVS = False  # workbooks also get one sanitized CSV per sheet
DROP_SECTION = ''  # heading line of a trailing section to drop from the input, e.g. "## Related"
OURS_MARK = None  # filename regex that marks our own documents
OURS_NAMES_FIXED = set()
OURS_CSVS = []  # [(path, column)]: people whose documents count as ours
OURS_LISTS = []  # [(path, regex)]: one name per match, group 1
OURS_LIST = None  # hand list of our own documents, paths relative to OURS_ROOT
OURS_ROOT = None


def _expand(base, p):
    p = Path(os.path.expanduser(str(p)))
    return p if p.is_absolute() else (base / p)


def find_settings(explicit=None):
    '''A settings file that is named (--settings, $SANITIZE_SETTINGS) must exist: falling back to the
    demo terms would write a "sanitized" copy with every real name still in it. The user file
    is optional; without it the demo settings are used, with a warning.'''
    for how, c in (('--settings', explicit), ('$SANITIZE_SETTINGS', os.environ.get('SANITIZE_SETTINGS'))):
        if c:
            if not Path(c).expanduser().exists():
                raise SystemExit(f'{how} names {c}, which does not exist')
            return Path(c).expanduser().resolve()
    user = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'agent-skills/sanitize/settings.json'
    if user.is_symlink() and not user.exists():
        raise SystemExit(f'{user} is a broken link')
    if user.exists():
        return user.resolve()
    print(f'WARN: no {user}; using the demo settings ({HERE / "settings.example.json"})', file=sys.stderr)
    return HERE / 'settings.example.json'


def configure(path=None):
    '''Load settings into module globals. Relative paths resolve against the settings folder.'''
    global SETTINGS_FILE, TERMS, RULES, BUNDLED, STATE, MAPS, FIRST_NAMES, LAST_NAMES, DICT, TEMP, DOCLING
    global SHEET_CSVS, DROP_SECTION, OURS_MARK, OURS_NAMES_FIXED, OURS_CSVS, OURS_LISTS, OURS_LIST, OURS_ROOT
    global PATH_STOP, _ours_names
    SETTINGS_FILE = find_settings(path)
    cfg = json.loads(SETTINGS_FILE.read_text(encoding='utf-8'))
    base = SETTINGS_FILE.parent

    def get(k, d=None):
        return _expand(base, cfg[k]) if cfg.get(k) else (_expand(base, d) if d else None)

    TERMS = get('terms', 'terms.tsv')
    # Shipped rules always load; "rules" in the settings adds your own files after them.
    BUNDLED = HERE / 'assets/airedactx_rules.tsv'
    if not isinstance(cfg.get('rules', []), list):
        raise SystemExit(f'{SETTINGS_FILE}: "rules" is a list of your own rule files')
    RULES = [HERE / 'assets/rules.tsv', *(_expand(base, x) for x in cfg.get('rules', []))]
    STATE = get('state_dir', '~/.local/state/agent-skills/sanitize')
    MAPS = STATE / 'maps'
    FIRST_NAMES, LAST_NAMES = STATE / 'first-names.txt', STATE / 'last-names.txt'
    DICT = get('dictionary', '/usr/share/dict/words')
    TEMP = get('runs_dir') or STATE / 'runs'
    DOCLING = os.environ.get('DOCLING_BIN') or cfg.get('docling') or 'docling'
    PATH_STOP = PATH_STOP | {w.lower() for w in cfg.get('path_stopwords', [])}
    SHEET_CSVS = bool(cfg.get('sheet_csvs'))
    DROP_SECTION = (cfg.get('drop_trailing_section') or '').strip()
    if DROP_SECTION and not re.fullmatch(r'#{1,6} \S.*', DROP_SECTION):
        raise SystemExit(f'{SETTINGS_FILE}: "drop_trailing_section" is a heading line such as "## Related"')
    o = cfg.get('own_documents') or {}
    OURS_MARK = re.compile(o['filename_pattern'], re.I) if o.get('filename_pattern') else None
    OURS_NAMES_FIXED = {n.lower() for n in o.get('names', [])}
    OURS_CSVS = [(_expand(base, x['path']), x.get('column', 'name')) for x in o.get('people_csv', [])]
    OURS_LISTS = [(_expand(base, x['path']), x['pattern']) for x in o.get('people_lists', [])]
    OURS_LIST = _expand(base, o['pinned_list']) if o.get('pinned_list') else None
    OURS_ROOT = _expand(base, o.get('pinned_root', '.'))
    _ours_names = None


# ---------------------------------------------------------------- rule files


def luhn(s):
    d = [int(c) for c in s if c.isdigit()]
    tot = sum(d[-1::-2]) + sum(sum(divmod(2 * x, 10)) for x in d[-2::-2])
    return len(d) >= 13 and tot % 10 == 0


def iban(s):
    '''IBAN checksum (mod 97); without it, words like is24HourFormat match.'''
    t = ''.join(c for c in s if c.isalnum()).upper()
    if not 15 <= len(t) <= 34 or not t[:2].isalpha() or not t[2:4].isdigit():
        return False
    return int(''.join(str(int(c, 36)) for c in t[4:] + t[:4])) % 97 == 1


VALIDATORS = {'luhn': luhn, 'iban': iban, 'any': lambda _: True}  # 'any': skip the label check below


def load_rules(path, errors):
    '''Active regex rows of an AIRedactX-format TSV: type, find, replace(label), Active, Note, Validate.'''
    rules = []
    if not path:
        return rules
    if not path.exists():
        # A missing rules file would switch off every rule in it with no sign in the output.
        errors.append(f'{path}: rules file not found (check "rules" in the settings)')
        return rules
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip() or line.startswith('#') or line.startswith('type\t'):
            continue
        f = line.split('\t') + [''] * 6
        kind, find, label, active, validate = f[0], f[1], f[2], f[3], f[5].strip()
        if kind in ('divider', 'literal') or active.strip().upper() != 'Y':
            continue
        mod = rule_re or re
        flags = 0
        if find.startswith('(?i)'):
            find, flags = find[4:], mod.I
        try:
            rules.append((label, mod.compile(find, flags), VALIDATORS.get(validate)))
        except mod.error as e:
            if rule_re is None and 'look-behind' in str(e):
                print(
                    f'WARN: {path.name}:{n}: {label} rule skipped: needs the regex package (pip install regex)',
                    file=sys.stderr,
                )
                continue
            errors.append(f'{path.name}:{n}: {label}: {e}')
    return rules


# ---------------------------------------------------------------- placeholder map


def phone_ok(s):
    """The US phone rule also takes "104512.3317" and "2500000000", which in a pricing
    workbook are amounts. A phone has two separators or a bracketed area code.
    The check covers every Phone rule without its own Validate value, so international numbers
    written with no spaces, or one space after the country code, pass through. assets/rules.tsv ships an off row
    (Validate=any) that takes those too, at the cost of long amounts and ids read as phones."""
    return '(' in s or len(re.findall(r'[-.\s]', s)) >= 2


LABEL_CHECKS = {'Phone': phone_ok}


class Mapper:
    '''{{Label-N}} numbering, persisted per folder. Entities key by canonical name, regex
    values by the matched string.'''

    def __init__(self, path):
        self.path = path
        self.data = json.loads(path.read_text()) if path.exists() else {'labels': {}}

    def get(self, label, key):
        tbl = self.data['labels'].setdefault(label, {})
        if key not in tbl:
            tbl[key] = len(tbl) + 1
        return '{{%s-%d}}' % (label, tbl[key])

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False))
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    def inverse(self):
        return {'{{%s-%d}}' % (lab, n): key for lab, tbl in self.data['labels'].items() for key, n in tbl.items()}


def map_path_for(folder):
    # Hash only: the map name is printed and kept beside other maps, and a folder name
    # like "acme - project wavecrest" would leak the customer and codename there.
    folder = Path(folder).resolve()
    return MAPS / f'{hashlib.sha1(str(folder).encode()).hexdigest()[:12]}.json'


# ---------------------------------------------------------------- matching stages


def outside_placeholders(text, fn):
    '''Apply fn to the text between existing placeholders only.'''
    out, pos = [], 0
    for m in PH.finditer(text):
        out.append(fn(text[pos : m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(fn(text[pos:]))
    return ''.join(out)


def load_terms(extra):
    if not TERMS.exists() and not extra:
        # No terms means no company, project or person names hidden, with nothing else to show for it.
        raise SystemExit(
            f'{TERMS}: terms file not found. Check "terms" in the settings, '
            'or start one with --term "Name=Label" --save-terms.'
        )
    rows = list(csv.DictReader(TERMS.open(encoding='utf-8'), delimiter='\t')) if TERMS.exists() else []
    for t in extra:
        # "Alias=Label" or "Alias=Label=Entity" (shares the entity's placeholder number)
        alias, label, entity = (t.split('=', 2) + ['', ''])[:3]
        rows.append(
            dict(
                entity=(entity or alias).strip(),
                label=(label or 'Term').strip(),
                alias=alias.strip(),
                Active='Y',
                source='cli',
                note='',
            )
        )
    active, inactive = {}, {}
    for r in rows:
        a = (r.get('alias') or '').strip()
        if not a:
            continue
        if (r.get('label') or '').strip() == 'Keep':
            continue  # handled by load_keep(): never replaced, shields the person heuristic
        tgt = active if r.get('Active', '').strip().upper() == 'Y' else inactive
        val = (r['entity'].strip() or a, r['label'].strip() or 'Term')
        # Multi-word aliases match in any case; single words only exact or ALL-CAPS,
        # because "bridge" and "summit" are ordinary words.
        forms = {a.lower()} if ' ' in a else {a, a.upper()}
        for form in forms:
            # An active row always wins over an inactive one for the same string.
            if tgt is active or form not in active:
                tgt.setdefault(form, val)
    for k in list(inactive):
        if k in active:
            del inactive[k]
    # Inactive rows that name a parent ("parent=Acme" in the note): switched on per document
    # when that parent is named in it. "Wavecrest" is a word, but not in an Acme document.
    gated = {}
    for r in rows:
        m = re.search(r'parent=([^;]+)', r.get('note') or '')
        a = (r.get('alias') or '').strip()
        if m and r.get('Active', '').strip().upper() != 'Y' and len(a) >= 3 and a not in active:
            gated[a] = (r['entity'].strip(), r['label'].strip(), m.group(1).strip())
    return active, inactive, gated


def load_keep():
    """Label `Keep` rows: names that must stay readable (vendors, public places) and must
    not be read as a person."""
    if not TERMS.exists():
        return set()
    return {
        r['alias'].strip()
        for r in csv.DictReader(TERMS.open(encoding='utf-8'), delimiter='\t')
        if (r.get('label') or '').strip() == 'Keep' and (r.get('alias') or '').strip()
    }


def term_regex(table):
    if not table:
        return None
    alts = sorted(table, key=len, reverse=True)
    pat = '|'.join(('(?i:%s)' % re.escape(a)) if ' ' in a else re.escape(a) for a in alts)
    return re.compile(r'(?<![\w.])(?:' + pat + r')(?![\w])')


def lookup(table, s):
    return table.get(s) or table.get(s.lower())


def dictionary_words():
    if not DICT or not DICT.exists():
        print(
            f'WARN: no word list at {DICT}; set "dictionary" in settings (person heuristic and '
            'folder-name check get weaker)',
            file=sys.stderr,
        )
        return set()
    return {w.strip() for w in DICT.read_text(errors='ignore').splitlines() if w.strip().islower()}


class Sanitizer:
    def __init__(self, mapper, extra_terms, names=True):
        self.mapper = mapper
        errs = []
        # IPv4 is skipped: in standards text it eats clause numbers ("4.3.4.3"),
        # exactly the references an AI is asked about, and real IPs are rare in business documents.
        self.bundled = [r for r in load_rules(BUNDLED, errs) if r[0] not in SKIP_BUNDLED]
        self.rules = [r for path in RULES for r in load_rules(path, errs)]
        if errs:
            raise SystemExit('rule errors:\n  ' + '\n  '.join(errs))
        self.active, self.inactive, gated = load_terms(extra_terms)
        # gated alias -> (entity, label, parent entity), the parent resolved through the active table
        self.gated = {}
        for a, (ent, lab, parent) in gated.items():
            hit = lookup(self.active, parent)
            if hit:
                self.gated[a] = (ent, lab, hit[0])
        self._gate_cache = {}
        self._present_cache = {}
        self.term_re = term_regex(self.active)
        self.keep = load_keep()
        self.inactive_re = term_regex(self.inactive)
        self.common_words = dictionary_words()
        self.names = names and FIRST_NAMES.exists() and LAST_NAMES.exists()
        if self.names:
            self.fn = set(FIRST_NAMES.read_text().split())
            self.ln = set(LAST_NAMES.read_text().split())
        self.hits = defaultdict(list)  # stage:label -> [(original, placeholder, context)]
        self.rejected = []  # "First Last" pairs the person check turned down

    def _note(self, stage, label, orig, ph, text, m):
        if len(self.hits[f'{stage}:{label}']) < 200:
            a, b = max(0, m.start() - 40), min(len(text), m.end() + 40)
            ctx = (text[a : m.start()] + '«' + orig + '»' + text[m.end() : b]).replace('\n', ' ')
            self.hits[f'{stage}:{label}'].append((orig, ph, ctx))

    def _regex_stage(self, text, rules, stage, record=True):
        for label, rx, validate in rules:

            def sub(seg, label=label, rx=rx, validate=validate):
                def one(m):
                    # A rule with a (?P<v>...) group keeps its label ("VAT no: {{TaxID-1}}")
                    # and replaces only the value.
                    g = 'v' if 'v' in m.re.groupindex and m.group('v') else 0
                    val = m.group(g)
                    if validate and not validate(val):
                        return m.group(0)
                    if not validate and label in LABEL_CHECKS and not LABEL_CHECKS[label](val):
                        return m.group(0)
                    ph = self.mapper.get(label.replace(' ', ''), val)
                    if record:
                        self._note(stage, label, val, ph, seg, m)
                    a, b = m.start(g) - m.start(), m.end(g) - m.start()
                    return m.group(0)[:a] + ph + m.group(0)[b:]

                return rx.sub(one, seg)

            text = outside_placeholders(text, sub)
        return text

    def _terms(self, text, record=True):
        if not self.term_re:
            return text

        def sub(seg):
            def one(m):
                entity, label = lookup(self.active, m.group(0))
                ph = self.mapper.get(label, entity)
                if record:
                    self._note('terms', label, m.group(0), ph, seg, m)
                return ph

            return self.term_re.sub(one, seg)

        return outside_placeholders(text, sub)

    _U, _L = 'A-ZÀ-ÖØ-Þ', 'a-zß-öø-ÿ'
    _W = f"[{_U}][{_L}]+(?:-[{_U}][{_L}]+)?"
    # First [M.] Surname, then up to two more capitalised tokens ("Anna Maria Berg Lund").
    NAME_RX = re.compile(rf"(?<![\w{{])({_W})\s(?:([{_U}])\.?\s)?((?:Mc|Mac|O')?{_W})((?:\s{_W}){{0,2}})(?![\w}}])")

    REV_RX = re.compile(rf"(?<![\w{{])({_W}),\s({_W})(?![\w}}])")

    def is_person(self, first, last):
        if first not in self.fn:
            return False
        fc, lc = first.lower() in self.common_words, last.lower() in self.common_words
        if fc and len(last) < 3:
            return False  # "Asset Co-pilot"
        return last in self.ln or (not fc and not lc)

    def _people(self, text, record=True):
        if not self.names:
            return text

        def sub(seg):
            def one(m):
                first, last = m.group(1), m.group(3)
                if any(m.group(0).startswith(k) or f'{first} {last}'.startswith(k) for k in self.keep):
                    return m.group(0)
                if not self.is_person(first, last):
                    if record and first in self.fn:
                        self.rejected.append(f'{first} {last}')
                    return m.group(0)
                # Extra tokens join the name only while they are not ordinary words
                # ("Anna Berg Lund" yes; "Anna Berg Owner" stops at Owner).
                extra = []
                for t in m.group(4).split():
                    if t.lower() in self.common_words:
                        break
                    extra.append(t)
                name = ' '.join([first, last] + extra)
                tail = m.group(0)[m.group(0).index(last) + len(last) :]
                kept = ' '.join(extra)
                rest = tail[tail.index(kept) + len(kept) :] if kept else tail
                ph = self.mapper.get('Person', name)
                if record:
                    self._note('names', 'Person', name, ph, seg, m)
                return ph + rest

            seg = self.NAME_RX.sub(one, seg)

            def rev(m):
                # "Berg, Anna" (signature blocks, metadata-style lists)
                last, first = m.group(1), m.group(2)
                if first not in self.fn or first.lower() in self.common_words:
                    return m.group(0)
                if last.lower() in self.common_words and last not in self.ln:
                    return m.group(0)
                if any(k in (last, first) for k in self.keep):
                    return m.group(0)
                ph = self.mapper.get('Person', f'{first} {last}')
                if record:
                    self._note('names', 'Person', m.group(0), ph, seg, m)
                return ph

            return self.REV_RX.sub(rev, seg)

        return outside_placeholders(text, sub)

    def _gated(self, text, record=True, context=None):
        """Second term pass: gated terms whose parent entity appears in this text (or in
        `context`, the whole document, when text is one spreadsheet cell)."""
        if not self.gated:
            return text
        src = context or text
        key = hash(src)
        if key not in self._present_cache:
            # Cached: spreadsheet cells all pass the same whole-document context, and
            # rescanning it per cell made a 1,000-row workbook take over ten minutes.
            if len(self._present_cache) > 64:
                self._present_cache.clear()
            self._present_cache[key] = {lookup(self.active, m.group(0))[0] for m in self.term_re.finditer(src)}
        present = self._present_cache[key]
        on = frozenset(a for a, (_, _, parent) in self.gated.items() if parent in present)
        if not on:
            return text
        if on not in self._gate_cache:
            self._gate_cache[on] = re.compile(
                r'(?<![\w@.])(?:' + '|'.join(map(re.escape, sorted(on, key=len, reverse=True))) + r')(?![\w])'
            )
        rx = self._gate_cache[on]

        def sub(seg):
            def one(m):
                entity, label, _ = self.gated[m.group(0)]
                ph = self.mapper.get(label, entity)
                if record:
                    self._note('terms-gated', label, m.group(0), ph, seg, m)
                return ph

            return rx.sub(one, seg)

        return outside_placeholders(text, sub)

    def run(self, text, record=True, context=None):
        text = self._regex_stage(text, self.bundled, 'airedactx', record)
        text = self._gated(text, record, context)
        text = self._terms(text, record)
        text = self._regex_stage(text, self.rules, 'rules', record)
        return self._people(text, record)

    def residual(self, text, context=None):
        '''Fixed point: what a second pass would still change, ignoring placeholders.'''
        before = json.dumps(self.mapper.data)
        again = self.run(text, record=False, context=context)
        self.mapper.data = json.loads(before)
        if again == text:
            return []
        extra = Counter(m.group(0) for m in PH.finditer(again)) - Counter(m.group(0) for m in PH.finditer(text))
        return sorted(extra) or ['(text changed)']

    def inactive_seen(self, text):
        if not self.inactive_re:
            return Counter()
        c = Counter()

        def count(seg):
            c.update(m.group(0) for m in self.inactive_re.finditer(seg) if not lookup(self.active, m.group(0)))
            return seg

        outside_placeholders(text, count)
        return c


# ---------------------------------------------------------------- conversion


def strip_frontmatter(text):
    if text.startswith('---\n'):
        end = text.find('\n---\n', 4)
        if end != -1:
            text = text[end + 5 :]
    if DROP_SECTION:
        # Notes tools append generated link lists ("## Related"); they are not the document.
        # Only the last one: no heading may follow, so a same-named section mid-document stays.
        text = re.sub(r'\n' + re.escape(DROP_SECTION) + r'\n(?:(?!\n#{1,6} ).)*\Z', '\n', text, flags=re.S)
    return text


def cell(v):
    if v is None:
        return ''
    if isinstance(v, float):
        # Unrounded spreadsheet floats (412345.6789012345) read as phone and card numbers.
        v = int(v) if v.is_integer() else (f'{round(v, 6):.6f}'.rstrip('0').rstrip('.'))
    return str(v).replace('|', '\\|').replace('\r', '').replace('\n', '<br>').strip()


def table_md(name, rows):
    rows = [[cell(c) for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return ''
    width = max(max((i + 1 for i, c in enumerate(r) if c), default=0) for r in rows)
    rows = [(r + [''] * width)[:width] for r in rows]
    more = len(rows) - MAX_ROWS
    rows = rows[:MAX_ROWS]
    out = [f'## Sheet: {name}', '', '| ' + ' | '.join(rows[0]) + ' |', '|' + '---|' * width]
    out += ['| ' + ' | '.join(r) + ' |' for r in rows[1:]]
    if more > 0:
        out.append(f'\n_{more} more rows not shown._')
    return '\n'.join(out) + '\n'


def workbook_sheets(path):
    """[(sheet name, rows)] with cached values, for .xlsx/.xlsm (openpyxl) and .xls (xlrd)."""
    if path.suffix.lower() == '.xls':
        import xlrd

        wb = xlrd.open_workbook(str(path))
        return [(sh.name, [sh.row_values(i) for i in range(sh.nrows)]) for sh in wb.sheets()]
    import openpyxl, warnings

    warnings.filterwarnings('ignore', module='openpyxl')
    wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
    try:
        return [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets]
    finally:
        wb.close()


def workbook_md(path):
    return '\n'.join(p for p in (table_md(n, rows) for n, rows in workbook_sheets(path)) if p)


SAFE_SHEET = re.compile(r"[^A-Za-z0-9 _.,&()'+-]+")


def sheet_csv_names(sheets, stem):
    """One CSV filename per sheet, in sheet order: "<stem>-<sheet>.csv" with unsafe characters
    replaced. Two sheets that come out alike ("P/L" and "P L") get -2, -3 rather than one
    overwriting the other, which would lose a whole sheet and look like success."""
    used, names = set(), []
    for sheet in sheets:
        base = re.sub(r'\s+', ' ', SAFE_SHEET.sub('-', sheet)).strip(' .-') or 'sheet'
        candidate, n = base, 1
        while candidate.lower() in used:
            n += 1
            candidate = f'{base}-{n}'
        used.add(candidate.lower())
        names.append(f'{stem}-{candidate}.csv')
    return names


def tab_csvs(src, san, context=None):
    """{sanitized csv path: rows} for each non-empty sheet. Cells are sanitized one by one so
    the CSV keeps its shape; the sheet name in the filename is sanitized too."""
    if not SHEET_CSVS:
        return {}
    sheets = [
        (n, [[cell(c).replace('<br>', '\n').replace('\\|', '|') for c in r] for r in rows])
        for n, rows in workbook_sheets(src)
    ]
    sheets = [(n, [r for r in rows if any(r)]) for n, rows in sheets]
    sheets = [(n, rows) for n, rows in sheets if rows]
    names = sheet_csv_names([san.run(n, record=False) for n, _ in sheets], src.stem)
    out = {}
    for (_, rows), safe in zip(sheets, names, strict=True):
        width = max(len(r) for r in rows)
        out[src.with_name(safe[:-4] + TAG + '.csv')] = [
            [san.run(c, record=False, context=context) if c else '' for c in (r + [''] * width)[:width]] for r in rows
        ]
    return out


def originals(src):
    """Unsanitized derivatives of src that other tools wrote: <stem>.md, per-sheet CSVs named
    the way sheet_csv_names names them (exact names, never a glob) and docling's page images."""
    found = []
    if src.suffix.lower() != '.md' and src.with_suffix('.md').exists():
        found.append(src.with_suffix('.md'))
    if src.suffix.lower() in BOOK_EXTS and SHEET_CSVS:
        try:
            names = sheet_csv_names([n for n, _ in workbook_sheets(src)], src.stem)
        except Exception:
            names = []
        found += [src.with_name(n) for n in names if src.with_name(n).exists()]
    # docling's page images (signed PDFs: signatures, stamps). Readable by an AI, so they
    # count as unsanitized copies.
    art = src.with_name(src.stem + '_artifacts')
    if art.is_dir():
        found.append(art)
    return found


def docling_md(path, tmp):
    if not shutil.which(DOCLING):
        raise RuntimeError(f'{path.name} needs docling (pip install docling) or a "<stem>.md" beside it')
    out = tmp / 'docling'
    out.mkdir(parents=True, exist_ok=True)
    cmd = [
        DOCLING,
        str(path),
        '--to',
        'md',
        '--table-mode',
        'accurate',
        '--tables',
        '--image-export-mode',
        'placeholder',
        '--output',
        str(out),
    ]
    # Cap docling's memory where systemd user scopes exist; a large scan can take the box down.
    guard = ['systemd-run', '--user', '--scope', '-q', '-p', 'MemoryMax=8G', '-p', 'MemorySwapMax=0']
    if shutil.which('systemd-run') and subprocess.run(guard + ['/bin/true'], capture_output=True).returncode == 0:
        cmd = guard + cmd
    subprocess.run(cmd, capture_output=True, timeout=1800)
    got = sorted(out.glob('*.md'), key=lambda p: p.stat().st_mtime)
    if not got:
        raise RuntimeError(f'docling produced no markdown for {path.name}')
    text = got[-1].read_text(encoding='utf-8', errors='replace')
    shutil.rmtree(out, ignore_errors=True)
    return text


def pdf_md(path, tmp):
    if shutil.which('pdftotext'):
        r = subprocess.run(['pdftotext', '-layout', str(path), '-'], capture_output=True, text=True)
        pages = max(1, r.stdout.count('\f'))
        if r.returncode == 0 and len(r.stdout.strip()) / pages >= 100:
            return r.stdout.replace('\f', '\n\n')
    return docling_md(path, tmp)


def source_text(src, tmp):
    '''Returns (text, how). Reuses an existing <stem>.md sibling when there is one.'''
    ext = src.suffix.lower()
    sib = src.with_suffix('.md')
    # Workbooks are always read directly: a <stem>.md beside one may be an index note, not the data.
    if ext != '.md' and ext not in BOOK_EXTS and sib.exists():
        return strip_frontmatter(sib.read_text(encoding='utf-8', errors='replace')), f'existing {sib.name}'
    if ext == '.md':
        return strip_frontmatter(src.read_text(encoding='utf-8', errors='replace')), 'markdown'
    if ext == '.txt':
        return src.read_text(encoding='utf-8', errors='replace'), 'text'
    if ext in BOOK_EXTS:
        return workbook_md(src), 'workbook'
    if ext == '.pdf':
        return pdf_md(src, tmp), 'pdf'
    if ext in DOC_EXTS:
        return docling_md(src, tmp), 'docling'
    raise RuntimeError(f'unsupported type {ext} (re-save .doc/.ppt as .docx/.pptx)')


def path_tokens(src):
    """Words from the source's folder path (two levels up). A folder is usually named for the
    customer and project, so these are the likeliest leaks the term list does not know."""
    parts = [src.parent.name, src.parent.parent.name]
    toks = {t.lower() for p in parts for t in re.findall(r'[A-Za-z]{4,}', p)}
    return toks - PATH_STOP


def path_leaks(src, text, san=None):
    c = Counter()
    toks = path_tokens(src)
    if san is not None:
        known = {k.lower() for k in list(san.active) + list(san.inactive)}
        keep = {w.lower() for k in san.keep for w in k.split()}
        toks = {t for t in toks if (t in known or t not in san.common_words) and t not in keep}
    bare = PH.sub(' ', text)
    for t in toks:
        n = len(re.findall(r'(?<![A-Za-z])' + re.escape(t) + r'(?![A-Za-z])', bare, re.I))
        if n:
            c[t] = n
    return c


# ---------------------------------------------------------------- our own documents


def _first_last(n):
    n = re.sub(r'@.*$', '', n.lower()).replace('.', ' ').replace('_', ' ')
    if ',' in n:  # "Last, First Middle"
        last, first = [x.strip() for x in n.split(',', 1)]
        n = f'{first} {last}'
    parts = [x for x in re.split(r'\s+', n) if x and not re.search(r'[/\d]', x)]
    return f'{parts[0]} {parts[-1]}' if len(parts) >= 2 else ''


_ours_names = None


def ours_names():
    """First+last names of our own people: settings names, people CSVs and people lists."""
    global _ours_names
    if _ours_names is None:
        names = set(OURS_NAMES_FIXED)
        for path, col in OURS_CSVS:
            if path.exists():
                for r in csv.DictReader(path.open(encoding='utf-8')):
                    fl = _first_last(r.get(col) or '')
                    if fl:
                        names.add(fl)
        for path, pat in OURS_LISTS:
            if path.exists():
                for m in re.finditer(pat, path.read_text(), re.M):
                    fl = _first_last(m.group(1))
                    if fl:
                        names.add(fl)
        _ours_names = names
    return _ours_names


def doc_creator(src):
    ext = src.suffix.lower()
    try:
        if ext in ('.docx', '.pptx', '.xlsx', '.xlsm'):
            import zipfile

            with zipfile.ZipFile(src) as z:
                xml = z.read('docProps/core.xml').decode('utf-8', 'replace')
            m = re.search(r'<dc:creator>([^<]*)', xml)
            return m.group(1).strip() if m else ''
        if ext == '.pdf':
            out = subprocess.run(['pdfinfo', str(src)], capture_output=True, text=True).stdout
            m = re.search(r'^Author:\s*(.*)$', out, re.M)
            return m.group(1).strip() if m else ''
    except Exception:
        return ''
    return ''


def ours_pinned():
    """Hand-kept list of our own documents the creator/filename check misreads as external."""
    if not OURS_LIST or not OURS_LIST.exists():
        return set()
    return {
        (OURS_ROOT / line.strip()).resolve()
        for line in OURS_LIST.read_text(encoding='utf-8').splitlines()
        if line.strip() and not line.lstrip().startswith('#')
    }


def origin_ours(src):
    """Why src looks like one of our own documents, or ''. Only documents that came from
    outside get sanitized; our own stay readable."""
    if src.resolve() in ours_pinned():
        return 'listed in the pinned list'
    if OURS_MARK and OURS_MARK.search(src.name):
        return f'filename marker "{OURS_MARK.search(src.name).group(0)}"'
    c = doc_creator(src)
    if c and _first_last(c) in ours_names():
        return f'creator "{c}" is one of ours'
    return ''


def out_path(src):
    return src.with_name(src.stem + TAG + '.md')


def collect(target, recursive, include_md=False):
    if target.is_file():
        if TAG in target.name:
            raise SystemExit(f'refusing {target.name}: already a sanitized copy')
        return [target]
    walk = target.rglob('*') if recursive else target.glob('*')
    files = sorted(
        p
        for p in walk
        if p.is_file()
        and not p.name.startswith(('.', '~$'))
        and TAG not in p.name
        and p.suffix.lower() in DOC_EXTS | BOOK_EXTS
    )
    stems = {(p.parent, p.stem) for p in files if p.suffix.lower() != '.md'}
    # A <stem>.md beside its source is that source's text, not a document of its own.
    # Standalone notes (README.md, hand-written notes) only with --include-md.
    files = [p for p in files if p.suffix.lower() != '.md' or (include_md and (p.parent, p.stem) not in stems)]
    # Two sources with one stem ("X.docx" + its "X.pdf" export) would write the same
    # "X [sanitized].md"; keep the most editable one.
    best = {}
    for p in files:
        k = (p.parent, p.stem)
        if k not in best or STEM_PRIORITY.get(p.suffix.lower(), 9) < STEM_PRIORITY.get(best[k].suffix.lower(), 9):
            best[k] = p
    return sorted(best.values())


# ---------------------------------------------------------------- commands


def report(run_dir, results, san):
    lines = [f'# Sanitize report {run_dir.name}', '']
    for r in results:
        lines.append(f"- {r['status']}: {r['src']} ({r.get('how', '')}) {r.get('note', '')}")
    lines += ['', '## Replacements by rule', '']
    for key in sorted(san.hits, key=lambda k: -len(san.hits[k])):
        h = san.hits[key]
        distinct = Counter(o for o, _, _ in h)
        lines.append(f'### {key}: {len(h)} hits, {len(distinct)} distinct')
        lines.append('- top: ' + ', '.join(f'{o} x{n}' for o, n in distinct.most_common(12)))
        for _, ph, ctx in h[:3]:
            lines.append(f'  - {ph}: …{ctx}…')
        lines.append('')
    inact = Counter()
    for r in results:
        inact.update(r.get('inactive', {}))
    lines += [
        '## Inactive terms still in the output (possible leaks)',
        '',
        'Add the real ones with --term "Name=Label" --save-terms, or flip Active to Y in the terms file.',
        '',
    ]
    for t, n in inact.most_common(60):
        lines.append(f'- {t} ({lookup(san.inactive, t)[1]}) x{n}')
    leak = Counter()
    for r in results:
        leak.update(r.get('pathleak', {}))
    lines += [
        '',
        '## Folder-name words still in the output',
        '',
        'Words from the folder path (customer, project codename) that survived. Usually the',
        'first thing to add as --term.',
        '',
    ]
    lines += [f'- {t} x{n}' for t, n in leak.most_common()] or ['- none']
    rej = Counter(san.rejected)
    lines += ['', '## Name-shaped pairs the person heuristic rejected (review for misses)', '']
    lines += [f'- {t} x{n}' for t, n in rej.most_common(25)] or ['- none']
    p = run_dir / 'report.md'
    p.write_text('\n'.join(lines) + '\n')
    return p, inact


def save_terms(extra):
    new = not TERMS.exists()
    with TERMS.open('a', encoding='utf-8') as f:
        if new:
            f.write('entity\tlabel\talias\tActive\tsource\tnote\n')
        for t in extra:
            alias, label, entity = (t.split('=', 2) + ['', ''])[:3]
            row = [
                (entity or alias).strip(),
                (label or 'Term').strip(),
                alias.strip(),
                'Y',
                'hand',
                f'added {dt.date.today()}',
            ]
            f.write('\t'.join(row) + '\n')


def cmd_sanitize(a):
    target = Path(a.path).resolve()
    if not target.exists():
        print(f'no such path: {target}', file=sys.stderr)
        return 2
    folder = target if target.is_dir() else target.parent
    map_file = map_path_for(folder)
    mapper = Mapper(map_file)
    san = Sanitizer(mapper, a.term, names=not a.no_names)
    if not san.names and not a.no_names:
        print(f'WARN: name lists missing under {STATE}; person heuristic off (run build_names.py)', file=sys.stderr)
    run_dir = TEMP / dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    run_dir.mkdir(parents=True, exist_ok=True)
    results, rc, pruned = [], 0, []
    try:
        for src in collect(target, a.recursive, a.include_md):
            dst = out_path(src)
            r = {'src': str(src.relative_to(folder)) if folder in src.parents else src.name}
            why = origin_ours(src)
            if why and not a.include_ours:
                if target.is_dir() or why == 'listed in the pinned list':
                    results.append({**r, 'status': 'SKIP', 'note': f'(ours: {why}; --include-ours to sanitize)'})
                    continue
                print(f'WARN: {src.name} looks like our own document ({why})', file=sys.stderr)
            if (
                dst.exists()
                and not a.force
                and dst.stat().st_mtime >= src.stat().st_mtime
                and not a.dry_run
                and not (a.prune and originals(src))
            ):
                results.append({**r, 'status': 'SKIP', 'note': '(up to date; --force to redo)'})
                continue
            try:
                text, how = source_text(src, run_dir)
            except Exception as e:
                results.append({**r, 'status': 'ERROR', 'note': str(e)})
                rc = 2
                continue
            clean = san.run(text)
            left = san.residual(clean)
            r.update(how=how, inactive=dict(san.inactive_seen(clean)), pathleak=dict(path_leaks(src, clean, san)))
            if left:
                rc = max(rc, 1)
                r['note'] = f'RESIDUAL {len(left)} placeholder(s) a second pass would add'
            csvs = {}
            if src.suffix.lower() in BOOK_EXTS:
                csvs = tab_csvs(src, san, context=text)
                for rows in csvs.values():
                    if any(san.residual(c, context=text) for row in rows for c in row if c):
                        rc = max(rc, 1)
                        r['note'] = r.get('note', '') + ' RESIDUAL in a tab CSV'
            if a.dry_run:
                (run_dir / dst.name).write_text(clean)
                for cp, rows in csvs.items():
                    with (run_dir / cp.name).open('w', newline='', encoding='utf-8') as f:
                        csv.writer(f).writerows(rows)
                results.append({**r, 'status': 'DRY'})
            else:
                dst.write_text(clean)
                for cp, rows in csvs.items():
                    with cp.open('w', newline='', encoding='utf-8') as f:
                        csv.writer(f).writerows(rows)
                note = r.get('note', '') + f' -> {dst.name}' + (f' + {len(csvs)} tab csv' if csvs else '')
                # Prune only when this file came out clean on both checks.
                if a.prune and not left and not r['pathleak'] and 'RESIDUAL' not in note:
                    gone = originals(src)
                    gone = [g for g in gone if g not in pruned]
                    if gone:
                        pruned.extend(gone)
                        note += f'; pruned {len(gone)} unsanitized'
                results.append({**r, 'status': 'WROTE', 'note': note})
    finally:  # save the numbering of every copy written, even when a later file fails
        if not a.dry_run:
            mapper.save()
    if pruned:
        # Tar first: a hand-edited note could share a stem with its source.
        import tarfile

        tgz = run_dir / 'pruned-originals.tgz'
        with tarfile.open(tgz, 'w:gz') as t:
            for f in pruned:
                t.add(f, arcname=str(f.relative_to(folder)) if folder in f.parents else f.name)
        for f in pruned:
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        print(f'pruned {len(pruned)} unsanitized derivative(s); copy kept in {tgz}')
    if a.save_terms and a.term:
        save_terms(a.term)
    rep, inact = report(run_dir, results, san)
    leak = Counter()
    for r in results:
        leak.update(r.get('pathleak', {}))
    for r in results:
        print(f"{r['status']:5} {r['src']}  {r.get('note', '')}")
    tot = Counter(k.split(':', 1)[1] for k, v in san.hits.items() for _ in v)
    print('replaced: ' + ', '.join(f'{k} {n}' for k, n in tot.most_common()))
    if inact:
        print('inactive terms still present: ' + ', '.join(f'{t} x{n}' for t, n in inact.most_common(10)))
    if leak:
        print(
            'FOLDER-NAME WORDS STILL PRESENT: '
            + ', '.join(f'{t} x{n}' for t, n in leak.most_common())
            + '  (add with --term)'
        )
        rc = max(rc, 1)
    print(f'report: {rep}')
    print(f'map: {map_file}' + (' (not written: dry run)' if a.dry_run else ''))
    return rc


def cmd_restore(a):
    mp = Path(a.map) if a.map else map_path_for(a.map_for or Path(a.restore).resolve().parent)
    if not mp.exists():
        print(f'no map at {mp}', file=sys.stderr)
        return 2
    inv = Mapper(mp).inverse()
    text = Path(a.restore).read_text(encoding='utf-8')
    out = PH.sub(lambda m: inv.get(m.group(0), m.group(0)), text)
    if a.out:
        Path(a.out).write_text(out)
    else:
        sys.stdout.write(out)
    return 0


def main():
    ap = argparse.ArgumentParser(
        description=__doc__.split('\n')[1], formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument('path', nargs='?')
    ap.add_argument(
        '--settings',
        help='settings JSON (default: $SANITIZE_SETTINGS, ~/.config/agent-skills/sanitize/settings.json, the example)',
    )
    ap.add_argument('--dry-run', action='store_true', help='write outputs + report to the runs folder only')
    ap.add_argument('--term', action='append', default=[], help='extra literal, "Alias=Label" (repeatable)')
    ap.add_argument('--save-terms', action='store_true', help='append --term rows to the terms file')
    ap.add_argument('--force', action='store_true', help='rewrite outputs that are newer than their source')
    ap.add_argument('--recursive', action='store_true')
    ap.add_argument('--no-names', action='store_true', help='skip the first-name heuristic')
    ap.add_argument(
        '--prune',
        action='store_true',
        help='delete the unsanitized <stem>.md and per-tab CSVs of each clean output (tarred to the run folder first)',
    )
    ap.add_argument('--include-md', action='store_true', help='folder mode: also sanitize standalone .md notes')
    ap.add_argument(
        '--include-ours', action='store_true', help='folder mode: also sanitize files that look like our own documents'
    )
    ap.add_argument('--restore', metavar='FILE', help='put real values back into FILE')
    ap.add_argument('--map', help='map file for --restore')
    ap.add_argument('--map-for', help='source folder whose map --restore should use')
    ap.add_argument('--out', help='--restore output file (default stdout)')
    a = ap.parse_args()
    configure(a.settings)
    if a.restore:
        return cmd_restore(a)
    if not a.path:
        ap.error('PATH required')
    return cmd_sanitize(a)


configure()

if __name__ == '__main__':
    sys.exit(main())
