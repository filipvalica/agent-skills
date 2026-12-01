'''
Tests for convert.sh on invented files. Run: python3 -m pytest skills/convert/tests -q

Fast tests run with an empty HOME and no settings, so nothing of the user's leaks in. They need
bash and poppler-utils (pdftotext, pdfinfo) and the pypdf package. The demo test also needs Docling
and Whisper; it keeps the real HOME so their model caches are reused, and is skipped when either
tool is missing.

Guards: each demo file reaches the right engine; ignore markers, an existing .md, an oversize
file, an unsupported type and a dry run are skipped with their reason; a failed write is reported
and fails the run; output over the cap is deleted; a named settings file that is missing is an
error; settings add to the shipped skip list instead of replacing it; two sources with one name
keep their extensions in the output name.
'''

import os, shutil, subprocess
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parent.parent
DEMO_PDF = SKILL / 'demo/service-record.pdf'


@pytest.fixture
def skill(tmp_path):
    '''A copy of the skill without any Markdown already converted in demo/.'''
    dst = tmp_path / 'convert'
    shutil.copytree(SKILL, dst, ignore=shutil.ignore_patterns('*.md', 'tests', '__pycache__'))
    return dst


def run(skill, *args, home=None, settings=None):
    home = home or skill.parent / 'home'
    home.mkdir(exist_ok=True)
    env = {'PATH': os.environ['PATH'], 'HOME': str(home)}
    if settings:
        env['CONVERT_SETTINGS'] = str(settings)
    p = subprocess.run(
        ['bash', 'scripts/convert.sh', *args], cwd=skill, env=env, capture_output=True, text=True, timeout=900
    )
    return p.returncode, p.stdout, p.stderr


def test_text_pdf_goes_to_pdftotext(skill):
    rc, out, _ = run(skill, 'demo/service-record.pdf')
    assert rc == 0 and 'done pdftotext: demo/service-record.pdf' in out
    assert 'Next service due: April 2027' in (skill / 'demo/service-record.md').read_text()


def test_dry_run_plans_every_engine_and_writes_nothing(skill):
    rc, out, _ = run(skill, '--dry-run', 'demo')
    assert rc == 0
    for line in (
        'plan pdftotext: demo/service-record.pdf',
        'plan docling: demo/service-record-scanned.pdf',
        'plan docling: demo/paint-colors.docx',
        'plan whisper: demo/air-filter-reminder.mp4',
    ):
        assert line in out
    assert not list((skill / 'demo').glob('*.md'))


@pytest.mark.skipif(not (shutil.which('docling') and shutil.which('whisper')), reason='needs Docling and Whisper')
def test_demo_end_to_end(skill, tmp_path):
    empty_cfg = tmp_path / 'cfg'
    empty_cfg.mkdir()
    env = {**os.environ, 'XDG_CONFIG_HOME': str(empty_cfg)}
    env.pop('CONVERT_SETTINGS', None)
    p = subprocess.run(
        ['bash', 'scripts/convert.sh', 'demo'], cwd=skill, env=env, capture_output=True, text=True, timeout=900
    )
    assert p.returncode == 0, p.stdout + p.stderr
    for line in (
        'done pdftotext: demo/service-record.pdf',
        'done docling: demo/service-record-scanned.pdf',
        'done docling: demo/paint-colors.docx',
        'done whisper: demo/air-filter-reminder.mp4',
    ):
        assert line in p.stdout
    d = skill / 'demo'
    assert '2027' in (d / 'service-record-scanned.md').read_text()
    assert 'Agreeable Gray' in (d / 'paint-colors.md').read_text()
    assert 'air filter' in (d / 'air-filter-reminder.transcript.md').read_text().lower()
    rc, out, _ = run(skill, 'demo')
    assert rc == 0 and out.count('skip already converted') == 4


def test_guards(skill, tmp_path):
    from pypdf import PdfReader, PdfWriter

    t = tmp_path / 'docs'
    (t / 'private').mkdir(parents=True)
    (t / 'private/.ignore').touch()
    (t / 'private/a.txt').write_text('x')
    (t / 'keep [.ignore].txt').write_text('x')
    (t / 'done.txt').write_text('x')
    (t / 'done.md').write_text('old')
    (t / 'big.txt').write_text('y' * (2 * 1048576))
    (t / 'code.py').write_text('print(1)')
    (t / 'new.txt').write_text('hello')
    w = PdfWriter(clone_from=PdfReader(DEMO_PDF))
    w.encrypt('secret')
    w.write(t / 'locked.pdf')
    settings = tmp_path / 's.conf'
    settings.write_text('DOCLING_BIN=/nonexistent/docling\n')

    rc, out, _ = run(skill, '--dry-run', '--max-size=1', str(t), settings=settings)
    assert rc == 0
    assert f'plan copy: {t}/new.txt' in out and not (t / 'new.md').exists()

    rc, out, err = run(skill, '--max-size=1', str(t), settings=settings)
    assert f'skip ignored folder: {t}/private/a.txt' in out
    assert 'skip name matches' in out and 'keep [.ignore].txt' in out
    assert f'skip already converted: {t}/done.txt' in out and (t / 'done.md').read_text() == 'old'
    assert f'skip over 1MB: {t}/big.txt' in out
    assert 'code.py' not in out
    assert f'done copy: {t}/new.txt' in out
    assert f'fail docling not installed: {t}/locked.pdf' in out  # no readable text layer, so Docling
    assert rc == 1 and 'failed 1' in err


def test_write_failure_is_reported(skill, tmp_path):
    t = tmp_path / 'ro'
    t.mkdir()
    (t / 'a.txt').write_text('x')
    shutil.copy(DEMO_PDF, t / 'r.pdf')
    t.chmod(0o555)
    try:
        rc, out, err = run(skill, str(t))
    finally:
        t.chmod(0o755)
    assert f'fail cannot write {t}/a.md: {t}/a.txt' in out
    assert f'fail cannot write {t}/r.md: {t}/r.pdf' in out
    assert rc == 1 and 'failed 2' in err


def test_output_over_cap_is_dropped(skill, tmp_path):
    (tmp_path / 'p').mkdir()
    shutil.copy(DEMO_PDF, tmp_path / 'p/r.pdf')
    _, out, _ = run(skill, '--max-output=0', str(tmp_path / 'p'))
    assert 'drop pdftotext output over 0MB' in out and not (tmp_path / 'p/r.md').exists()


def test_unsupported_files_named_on_the_command_line(skill, tmp_path):
    (tmp_path / 'x.py').write_text('print(1)')
    (tmp_path / 'Makefile').write_text('all:')
    rc, out, _ = run(skill, '--dry-run', str(tmp_path / 'x.py'), str(tmp_path / 'Makefile'))
    assert rc == 0 and out.count('skip unsupported type') == 2


def test_missing_named_settings_is_an_error(skill, tmp_path):
    rc, _, err = run(skill, 'demo', settings=tmp_path / 'typo.conf')
    assert rc == 2 and 'settings file not found' in err
    rc, _, err = run(skill, f'--settings={tmp_path}/typo.conf', 'demo')
    assert rc == 2 and 'settings file not found' in err


def test_settings_lookup_order(skill, tmp_path):
    '''--settings beats $CONVERT_SETTINGS, which beats the XDG file.'''
    (tmp_path / 'a.txt').write_text('x')
    home = tmp_path / 'h'
    (home / '.config/agent-skills/convert').mkdir(parents=True)
    (home / '.config/agent-skills/convert/settings.conf').write_text("SKIP_NAME_PATTERNS=('a.*')\n")
    _, out, _ = run(skill, '--dry-run', str(tmp_path / 'a.txt'), home=home)
    assert 'skip name matches a.*' in out
    env_file = tmp_path / 'env.conf'
    env_file.write_text("SKIP_NAME_PATTERNS=('*.txt')\n")
    _, out, _ = run(skill, '--dry-run', str(tmp_path / 'a.txt'), home=home, settings=env_file)
    assert 'skip name matches *.txt' in out
    flag_file = tmp_path / 'flag.conf'
    flag_file.write_text('')
    _, out, _ = run(
        skill, '--dry-run', f'--settings={flag_file}', str(tmp_path / 'a.txt'), home=home, settings=env_file
    )
    assert 'plan copy' in out


def test_settings_add_to_shipped_skip_list(skill, tmp_path):
    t = tmp_path / 'd'
    t.mkdir()
    (t / 'keep [.ignore].txt').write_text('x')
    (t / 'mine [private].txt').write_text('x')
    settings = tmp_path / 's.conf'
    settings.write_text("SKIP_NAME_PATTERNS=('*[[]private[]]*')\n")
    _, out, _ = run(skill, '--dry-run', str(t), settings=settings)
    assert out.count('skip name matches') == 2


def test_example_settings_run_the_demo_as_is(skill):
    rc, out, _ = run(skill, '--dry-run', 'demo', settings=skill / 'settings.example.conf')
    assert rc == 0 and out.count('plan ') == 4


def test_ignore_marker_above_a_named_file_or_subfolder(skill, tmp_path):
    '''A marker counts when a file or subfolder inside the marked folder is named directly.'''
    (tmp_path / 'private/sub').mkdir(parents=True)
    (tmp_path / 'private/.ignore').touch()
    (tmp_path / 'private/a.txt').write_text('x')
    (tmp_path / 'private/sub/b.txt').write_text('x')
    _, out, _ = run(skill, str(tmp_path / 'private/a.txt'), str(tmp_path / 'private/sub'))
    assert out.count('skip ignored folder') == 2
    assert not list(tmp_path.rglob('*.md'))


def test_bad_number_stops_the_run(skill):
    for flag in ('--max-size=20M', '--max-output=', '--jobs=0'):
        rc, _, err = run(skill, flag, 'demo')
        assert rc == 2 and 'bad value' in err, flag


def test_text_copy_obeys_the_output_cap(skill, tmp_path):
    (tmp_path / 't').mkdir()
    (tmp_path / 't/big.txt').write_text('y' * (2 * 1048576))
    _, out, _ = run(skill, '--max-size=10', '--max-output=1', str(tmp_path / 't'))
    assert 'drop copy output over 1MB' in out
    assert not list((tmp_path / 't').glob('*.md*'))


def test_shared_name_keeps_each_extension(skill, tmp_path):
    '''notes.txt and notes.pdf would both write notes.md: each keeps its extension instead.'''
    t = tmp_path / 's'
    t.mkdir()
    (t / 'notes.txt').write_text('plain notes')
    shutil.copy(DEMO_PDF, t / 'notes.pdf')
    shutil.copy(DEMO_PDF, t / 'notes.backup.pdf')
    (t / 'alone.txt').write_text('x')
    rc, _, _ = run(skill, str(t))
    assert rc == 0
    assert sorted(p.name for p in t.glob('*.md')) == ['alone.md', 'notes.backup.md', 'notes.pdf.md', 'notes.txt.md']
    assert (t / 'notes.txt.md').read_text() == 'plain notes'
    _, out, _ = run(skill, str(t))
    assert out.count('skip already converted') == 4
    (t / 'old.txt').write_text('x')
    (t / 'old.html').write_text('<p>x</p>')
    (t / 'old.md').write_text('converted before')
    _, out, _ = run(skill, '--dry-run', str(t))
    assert out.count('skip already converted') == 6 and 'plan' not in out
