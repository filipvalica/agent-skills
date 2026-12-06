'''Shared setup: load the scripts by path, and keep every test off the user's own settings and keys.'''

import importlib.util
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / 'scripts'


def load(name):
    spec = importlib.util.spec_from_file_location(f'dr_{name}', SCRIPTS / f'{name}.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for var in ('DEEP_RESEARCH_SETTINGS', 'PERPLEXITY_API_KEY', 'BRAVE_API_KEY', 'XDG_CONFIG_HOME'):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.chdir(tmp_path)
