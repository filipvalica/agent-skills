'''
Tests for sanitize.py on invented data. Run: python -m pytest tests -q

Guards: aliases of one company share one placeholder; ordinary lowercase words survive;
a second pass finds nothing (fixed point); a gated term needs its parent in the document;
the person heuristic takes names but not document phrases; restore puts real values back;
and the demo runs end to end from a fresh copy with an empty HOME.
'''

import importlib.util, json, subprocess, sys, zipfile
from argparse import Namespace
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('sanitize_under_test', HERE / 'scripts/sanitize.py')
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

TERMS = (
    'entity\tlabel\talias\tActive\tsource\tnote\n'
    'Contoso Ltd\tClient\tContoso Ltd\tY\ttest\t\n'
    'Contoso Ltd\tClient\tContoso\tY\ttest\t\n'
    'Fabrikam Inc\tSupplier\tFabrikam\tY\ttest\t\n'
    'Silver Lagoon (Bluegill)\tProject\tSilver Lagoon\tY\ttest\t\n'
    'Silver Lagoon (Bluegill)\tProject\tBluegill\tY\ttest\t\n'
    'Glimmer\tProject\tGlimmer\tN\ttest\t\n'
    'Lanternfish\tProject\tLanternfish\tN\ttest\tparent=Contoso Ltd\n'
    'Northwind Software\tKeep\tNorthwind Software\tY\ttest\t\n'
)


@pytest.fixture(autouse=True)
def settings(tmp_path):
    '''Every test runs on a fresh settings file in tmp_path, never on the user's own.'''
    (tmp_path / 'terms.tsv').write_text(TERMS)
    (tmp_path / 'words').write_text('the\nand\ntube\nreview\ncosting\nowner\nasset\nintegrity\nwill\nmark\n')
    cfg = {'terms': 'terms.tsv', 'state_dir': 'state', 'dictionary': 'words'}
    (tmp_path / 'settings.json').write_text(json.dumps(cfg))
    S.configure(str(tmp_path / 'settings.json'))
    S.STATE.mkdir(parents=True, exist_ok=True)
    S.FIRST_NAMES.write_text('Anna\nOmar\nMark\nThe\nWill\nAsset\n')
    S.LAST_NAMES.write_text('Lindgren\nSmith\n')
    yield
    S.configure(str(tmp_path / 'settings.json'))


@pytest.fixture
def san(tmp_path):
    return S.Sanitizer(S.Mapper(tmp_path / 'map.json'), [])


def test_aliases_share_one_number(san):
    out = san.run('Contoso Ltd, and Contoso and CONTOSO, hired Fabrikam')
    assert out == '{{Client-1}}, and {{Client-1}} and {{Client-1}}, hired {{Supplier-1}}'


def test_lowercase_words_survive(san):
    assert (
        san.run('a bluegill and a glimmer over the bridge and tunnel')
        == 'a bluegill and a glimmer over the bridge and tunnel'
    )


def test_multiword_any_case_and_subname_same_entity(san):
    out = san.run('The SILVER LAGOON project, also called Bluegill.')
    assert out.count('{{Project-1}}') == 2 and 'Bluegill' not in out


def test_fixed_point_and_inactive_report(san):
    out = san.run(
        'Contoso owns Glimmer. Email a.b@contoso.example, ref ABC123456, USD 5,000 or $2.5 million. '
        'ISA 62443-2-1:2009 clause 4.3.4.3 stays.'
    )
    assert san.residual(out) == []
    for leak in ('Contoso', 'contoso.example', 'ABC123456', '5,000', '2.5'):
        assert leak not in out
    assert '4.3.4.3' in out and '62443-2-1:2009' in out
    assert san.inactive_seen(out) == {'Glimmer': 1}


def test_gated_term_needs_its_parent(san):
    assert 'Lanternfish' in san.run('Lanternfish in a story about Fabrikam.')
    out = san.run('Contoso Ltd plans the Lanternfish launch.')
    assert 'Lanternfish' not in out and '{{Project-' in out


def test_person_heuristic(san):
    out = san.run('Owner: Anna Lindgren. Omar Haddad signs. Mark Smith too. The Supplier will. Asset Integrity.')
    assert 'Lindgren' not in out and 'Haddad' not in out and 'Smith' not in out
    assert 'The Supplier' in out and 'Asset Integrity' in out


def test_surname_first(san):
    out = san.run('Signed: Lindgren, Anna. Review, Mark said')
    assert 'Lindgren' not in out and 'Review, Mark' in out


def test_keep_shields_person_heuristic(san):
    san.fn.add('Northwind')
    san.ln.add('Software')
    assert san.run('licensed from Northwind Software') == 'licensed from Northwind Software'


def test_restore_round_trip(san, tmp_path):
    out = san.run('Contoso asked Anna Lindgren about Bluegill.')
    san.mapper.save()
    f, dst = tmp_path / 'ai.md', tmp_path / 'back.md'
    f.write_text(out)
    assert S.cmd_restore(Namespace(restore=str(f), map=str(tmp_path / 'map.json'), map_for=None, out=str(dst))) == 0
    # Aliases restore to the entity's canonical name.
    assert dst.read_text() == 'Contoso Ltd asked Anna Lindgren about Silver Lagoon (Bluegill).'


@pytest.mark.parametrize(
    'text, gone, kept',
    [
        ('VAT no: NO 123 456 789 MVA', '123 456 789', 'VAT no:'),
        ('PO number 4500123456 issued', '4500123456', 'PO number'),
        ('PO Box 12', None, 'PO Box'),
        ('a discount of 12.5% applies', '12.5%', 'discount'),
        ('availability of 99.5% uptime', None, '99.5%'),
        ('for 25 named users', '25', 'named users'),
        ('| 198765.43 | 104512.3317 | 2500000000 |', None, '104512.3317'),
        ('call 713-555-0142 or +47 12 34 56 78', '12 34 56 78', 'call'),
        ('section 3.2.1 dated 12/05/2026', None, '12/05/2026'),
        ('see https://www.iso.org/standard and https://portal.contoso.example/x', 'contoso', 'iso.org'),
    ],
)
def test_rules(san, text, gone, kept):
    out = san.run(text)
    if gone:
        assert gone not in out, out
    else:
        assert out == text, out
    if kept:
        assert kept in out, out


def test_collect_pairs_md_with_source(tmp_path):
    d = tmp_path / 'docs'
    d.mkdir()
    for n in ('A.docx', 'A.md', 'B.md', 'C.xlsx', 'C [sanitized].md', '~$lock.docx', 'D.csv', 'M.docx', 'M.pdf'):
        (d / n).write_text('x')
    assert sorted(p.name for p in S.collect(d, False)) == ['A.docx', 'C.xlsx', 'M.docx']
    assert sorted(p.name for p in S.collect(d, False, include_md=True)) == ['A.docx', 'B.md', 'C.xlsx', 'M.docx']
    with pytest.raises(SystemExit):
        S.collect(d / 'C [sanitized].md', False)


def test_map_name_does_not_leak_folder(tmp_path):
    assert 'contoso' not in S.map_path_for(tmp_path / 'contoso wavecrest files').name


def test_path_leak_ignores_dictionary_words(san, tmp_path):
    d = tmp_path / 'project - contoso costing review'
    d.mkdir()
    assert set(S.path_leaks(d / 'a.docx', 'the costing review for contoso', san)) == {'contoso'}


def test_own_documents(tmp_path):
    people = tmp_path / 'people.csv'
    people.write_text('name\nAnna Lindgren\n')
    pinned = tmp_path / 'ours.txt'
    pinned.write_text('# ours\ncust/Filled template.docx\n')
    cfg = json.loads((tmp_path / 'settings.json').read_text())
    cfg['own_documents'] = {
        'filename_pattern': r'\[internal\]',
        'names': ['Omar Haddad'],
        'people_csv': [{'path': 'people.csv', 'column': 'name'}],
        'pinned_list': 'ours.txt',
        'pinned_root': '.',
    }
    (tmp_path / 'settings.json').write_text(json.dumps(cfg))
    S.configure(str(tmp_path / 'settings.json'))
    (tmp_path / 'cust').mkdir()

    def docx(name, creator):
        f = tmp_path / 'cust' / name
        with zipfile.ZipFile(f, 'w') as z:
            z.writestr(
                'docProps/core.xml', f'<cp:coreProperties><dc:creator>{creator}</dc:creator></cp:coreProperties>'
            )
        return f

    assert S.origin_ours(docx('a.docx', 'Lindgren, Anna'))
    assert S.origin_ours(docx('b.docx', 'Omar Haddad'))
    assert S.origin_ours(docx('Plan [internal].docx', 'Someone Else'))
    assert S.origin_ours(docx('Filled template.docx', 'Someone Else')) == 'listed in the pinned list'
    assert not S.origin_ours(docx('SOW.docx', 'Someone Else'))


def test_sheet_csvs_only_when_set(san, tmp_path):
    openpyxl = pytest.importorskip('openpyxl')
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Contoso Pricing'
    ws.append(['Client', 'Rate'])
    ws.append(['Contoso', 'USD 1,200'])
    src = tmp_path / 'Prices.xlsx'
    wb.save(src)
    assert S.tab_csvs(src, san) == {}
    S.SHEET_CSVS = True
    out = S.tab_csvs(src, san)
    assert [p.name for p in out] == ['Prices-Client-1- Pricing [sanitized].csv']
    assert 'Contoso' not in str(out) and '1,200' not in str(out)


def test_sheet_csv_names_never_collide():
    names = S.sheet_csv_names(['P/L', 'P L', 'p l', '***'], 'Book')
    assert names == ['Book-P-L.csv', 'Book-P L.csv', 'Book-p l-2.csv', 'Book-sheet.csv']


def test_drop_trailing_section(tmp_path):
    S.DROP_SECTION = '## Related'
    src = tmp_path / 'a.md'
    src.write_text('Body text.\n## Related\nkept\n## Pricing\nUSD 5\n## Related\n- [[Contoso notes]]\n')
    text = S.source_text(src, tmp_path)[0]
    assert 'Body text.' in text and 'kept' in text and 'USD 5' in text and 'Contoso notes' not in text


def test_demo_end_to_end_with_empty_home(tmp_path):
    '''A fresh copy with only settings.example.json: dry run, write, restore.'''
    home = tmp_path / 'home'
    home.mkdir()
    docs = tmp_path / 'docs'
    docs.mkdir()
    src = docs / 'service-agreement.md'
    src.write_text((HERE / 'demo' / 'service-agreement.md').read_text())
    env = {'HOME': str(home), 'PATH': '/usr/bin:/bin'}

    def run(*a):
        return subprocess.run(
            [sys.executable, str(HERE / 'scripts/sanitize.py'), *a], env=env, capture_output=True, text=True
        )

    r = run(str(src), '--dry-run')
    assert r.returncode == 0, r.stderr
    assert not (docs / 'service-agreement [sanitized].md').exists()
    r = run(str(src))
    assert r.returncode == 0, r.stderr
    out = (docs / 'service-agreement [sanitized].md').read_text()
    assert out.startswith('# Services agreement summary')  # no frontmatter: the copy is the document alone
    for real in ('Contoso', 'Fabrikam', 'Jane Roe', 'jane.roe@example.com', '555-0142', 'CTE-4471902', '2.4 million'):
        assert real not in out, real
    assert 'Northwind Software' in out and 'a fish' in out
    r = run('--restore', str(docs / 'service-agreement [sanitized].md'))
    assert r.returncode == 0 and '{{' not in r.stdout
    for real in ('Contoso Ltd', 'Fabrikam Inc', 'Jane Roe', 'CTE-4471902', 'Lanternfish'):
        assert real in r.stdout, real


def test_named_settings_must_exist(tmp_path):
    '''A typo in --settings or $SANITIZE_SETTINGS stops the run; it never falls back to the demo terms.'''
    env = {'HOME': str(tmp_path), 'PATH': '/usr/bin:/bin'}
    doc = tmp_path / 'a.md'
    doc.write_text('Contoso Ltd')
    r = subprocess.run(
        [sys.executable, str(HERE / 'scripts/sanitize.py'), str(doc), '--settings', str(tmp_path / 'nope.json')],
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode != 0 and 'does not exist' in r.stderr
    r = subprocess.run(
        [sys.executable, str(HERE / 'scripts/sanitize.py'), str(doc)],
        env={**env, 'SANITIZE_SETTINGS': str(tmp_path / 'nope.json')},
        capture_output=True,
        text=True,
    )
    assert r.returncode != 0 and 'does not exist' in r.stderr
    assert not (tmp_path / 'a [sanitized].md').exists()


def test_broken_user_settings_link_stops(tmp_path):
    cfg = tmp_path / '.config/agent-skills/sanitize'
    cfg.mkdir(parents=True)
    (cfg / 'settings.json').symlink_to(tmp_path / 'gone.json')
    doc = tmp_path / 'a.md'
    doc.write_text('x')
    r = subprocess.run(
        [sys.executable, str(HERE / 'scripts/sanitize.py'), str(doc)],
        env={'HOME': str(tmp_path), 'PATH': '/usr/bin:/bin'},
        capture_output=True,
        text=True,
    )
    assert r.returncode != 0 and 'broken link' in r.stderr


def test_missing_rules_file_stops(tmp_path):
    '''A wrong rules path would switch off every rule in it; it is an error, not an empty rule set.'''
    S.RULES = [*S.RULES, tmp_path / 'no-rules.tsv']
    with pytest.raises(SystemExit, match='rules file not found'):
        S.Sanitizer(S.Mapper(tmp_path / 'm.json'), [])


def test_international_phone_rule_is_off_until_turned_on(san, tmp_path):
    '''Unspaced international numbers pass by default; the shipped off row catches them once turned on.'''
    text = 'Call +4712345678 or +47 12 34 56 78.'
    assert '+4712345678' in san.run(text) and '+47 12 34 56 78' not in san.run(text)
    row = next(r for r in (HERE / 'assets/rules.tsv').read_text().splitlines() if '\tPhone\tN\t' in r)
    (tmp_path / 'mine.tsv').write_text(row.replace('\tPhone\tN\t', '\tPhone\tY\t') + '\n')
    S.RULES = [*S.RULES, tmp_path / 'mine.tsv']
    out = S.Sanitizer(S.Mapper(tmp_path / 'm2.json'), []).run(text)
    assert '+47' not in out


def test_missing_terms_file_stops(tmp_path):
    '''A wrong "terms" path would hide no names at all; it is an error, not an empty term list.'''
    S.TERMS = tmp_path / 'no-terms.tsv'
    with pytest.raises(SystemExit, match='terms file not found'):
        S.Sanitizer(S.Mapper(tmp_path / 'm.json'), [])
    assert '{{' in S.Sanitizer(S.Mapper(tmp_path / 'm.json'), ['Acme=Client']).run('Acme')  # --term starts one
