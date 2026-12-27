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


@pytest.fixture
def picker(monkeypatch):
    """Drive real key bindings, replacing only the terminal I/O."""
    import asyncio

    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from app.terminal import Picker

    def send(keys):
        def interact(browser):
            with (
                create_pipe_input() as pipe,
                create_app_session(input=pipe, output=DummyOutput()),
            ):
                ui = Picker(browser)

                def timeout():
                    asyncio.get_running_loop().call_later(
                        2,
                        lambda: ui.app.exit(
                            exception=AssertionError("Picker did not exit")
                        ),
                    )

                ui.app.pre_run_callables.append(timeout)
                pipe.send_text(keys)
                return ui.run()

        monkeypatch.setattr("app.picker.run_picker", interact)

    return send
