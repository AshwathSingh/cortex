from pathlib import Path

import pytest

from scripts.run_local import local_environment


def test_local_databases_and_encryption_override_injected_values(tmp_path):
    file = tmp_path / '.env'
    file.write_text('DATABASE_URL=local-db\nNEO4J_URI=bolt://localhost:7687\nTOKEN_ENCRYPTION_KEY=local-key\nSECURE_COOKIES=false\n')
    result = local_environment(file, {'DATABASE_URL': 'injected-db', 'TOKEN_ENCRYPTION_KEY': 'injected-key', 'JEV_API_KEY': 'injected-jev', 'SECURE_COOKIES': 'true'})
    assert result['DATABASE_URL'] == 'local-db'
    assert result['TOKEN_ENCRYPTION_KEY'] == 'local-key'
    assert result['NEO4J_URI'] == 'bolt://localhost:7687'
    assert result['SECURE_COOKIES'] == 'false'
    assert result['JEV_API_KEY'] == 'injected-jev'


@pytest.mark.parametrize('local_key', ['', 'outdated-key'])
def test_injected_external_credentials_win_over_local_fallback(tmp_path, local_key):
    file = tmp_path / '.env'
    file.write_text(f'JEV_API_KEY={local_key}\nGITHUB_CLIENT_SECRET=old-secret\n')
    inherited = {'JEV_API_KEY': 'personal-key', 'GITHUB_CLIENT_SECRET': 'current-secret'}
    assert local_environment(file, inherited) == inherited


def test_local_file_supplies_missing_values_without_mutating_parent(tmp_path):
    file = tmp_path / '.env'
    file.write_text('JEV_API_KEY=local-fallback\nNEO4J_USER=neo4j\n')
    inherited = {'PATH': '/example'}
    result = local_environment(file, inherited)
    assert result['JEV_API_KEY'] == 'local-fallback'
    assert inherited == {'PATH': '/example'}


def test_missing_file_refuses_startup(tmp_path):
    with pytest.raises(FileNotFoundError):
        local_environment(tmp_path / 'absent.env', {})


def test_launcher_executes_uvicorn_with_merged_environment(tmp_path, monkeypatch):
    import os
    import sys
    from scripts import run_local
    file = tmp_path / '.env'
    file.write_text('DATABASE_URL=local-db\nJEV_API_KEY=old-key\n')
    monkeypatch.setenv('JEV_API_KEY', 'injected-personal-key')
    monkeypatch.setattr(sys, 'argv', ['run_local', '--env-file', str(file), '--', '--port', '8000'])
    calls = []
    monkeypatch.setattr(os, 'execve', lambda executable, args, environment: calls.append((executable, args, environment)))
    run_local.main()
    executable, args, environment = calls[0]
    assert executable == sys.executable
    assert args == [sys.executable, '-m', 'uvicorn', 'app.main:app', '--port', '8000']
    assert environment['DATABASE_URL'] == 'local-db'
    assert environment['JEV_API_KEY'] == 'injected-personal-key'
