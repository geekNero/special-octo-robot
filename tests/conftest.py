from contextlib import closing

import pytest
from click.testing import CliRunner

from app.config import data_paths
from app.database import connect
from devcord import cli


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("DEBUG", raising=False)
    monkeypatch.delenv("DEVCORD_VIEW", raising=False)


@pytest.fixture
def db():
    conn, _ = connect(*data_paths())
    with closing(conn):
        yield conn


@pytest.fixture
def run():
    runner = CliRunner()

    def invoke(*args, code=0, **kwargs):
        result = runner.invoke(cli, args, **kwargs)
        assert result.exit_code == code, (result.output, result.exception)
        return result

    return invoke
