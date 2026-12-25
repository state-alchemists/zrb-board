"""What `zrb-board` does with the words after it on the command line.

The one that mattered: an argument it did not know started a server anyway, so
`zrb-board --version` served the board and never said which version it was.

The same words are zrb tasks now, and the two spellings have to say one thing.
"""

import sys

import pytest

from board import __main__ as cli_module
from board import commands as commands_module

# A zrb task's name, and what the console script spells it as.
SPELLINGS = {
    "version": "--version",
    "help": "--help",
    "stop": "stop",
    "status": "status",
}


@pytest.fixture
def served(monkeypatch):
    """The uvicorn calls, so a test can say "started nothing" without trusting it."""
    calls = []
    monkeypatch.setattr(
        commands_module.uvicorn, "run", lambda *args, **kwargs: calls.append((args, kwargs))
    )
    return calls


def _run(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["zrb-board", *argv])
    return cli_module.main()


def _printed(monkeypatch, capsys, *argv):
    """What `zrb-board <argv>` writes to stdout, without the newline `print` adds."""
    _run(monkeypatch, *argv)
    return capsys.readouterr().out.rstrip("\n")


def test_should_print_the_installed_version_and_start_nothing(
    monkeypatch, capsys, served
):
    _run(monkeypatch, "--version")
    assert capsys.readouterr().out.strip() == commands_module.version()
    assert served == []


def test_should_refuse_an_argument_it_does_not_know(monkeypatch, capsys, served):
    with pytest.raises(SystemExit) as refused:
        _run(monkeypatch, "--serve-in-the-background")
    assert refused.value.code == 2
    assert "unknown argument" in capsys.readouterr().err
    assert served == []


def test_should_serve_when_given_no_argument(monkeypatch, served, tmp_path):
    monkeypatch.setenv("ZRB_BOARD_HOME", str(tmp_path))
    _run(monkeypatch)
    assert len(served) == 1


def test_should_refuse_a_command_it_has_retired(monkeypatch, capsys, served):
    with pytest.raises(SystemExit) as refused:
        _run(monkeypatch, "init-path")
    printed = capsys.readouterr()
    assert refused.value.code == 2
    assert printed.out == ""
    assert "`init-path` is gone" in printed.err
    assert "ZRB_INIT_MODULES" in printed.err
    assert served == []


def test_should_name_the_variable_zrb_reads_under_its_own_prefix(
    monkeypatch, capsys, served
):
    monkeypatch.setenv("_ZRB_ENV_PREFIX", "ACME")
    with pytest.raises(SystemExit) as refused:
        _run(monkeypatch, "init-path")
    printed = capsys.readouterr()
    assert refused.value.code == 2
    assert 'export ACME_INIT_MODULES="${ACME_INIT_MODULES:+$ACME_INIT_MODULES,}board.zrb_init"' in printed.err
    assert "ZRB_INIT_MODULES" not in printed.err
    assert served == []


def test_should_say_how_to_install_mcp_when_it_is_missing(monkeypatch, capsys, served):
    monkeypatch.setitem(sys.modules, "board.mcp_server", None)
    with pytest.raises(SystemExit) as refused:
        _run(monkeypatch, "mcp")
    printed = capsys.readouterr()
    assert refused.value.code == 2
    assert printed.out == ""
    assert "zrb-board[mcp]" in printed.err
    assert served == []


def test_should_explain_itself_when_asked(monkeypatch, capsys, served):
    _run(monkeypatch, "--help")
    printed = capsys.readouterr().out
    assert "--version" in printed and "mcp" in printed
    assert "init-path" not in printed
    assert served == []


def test_the_commands_are_zrb_tasks_saying_what_the_console_script_says(
    monkeypatch, capsys, served, tmp_path
):
    """`zrb board status` runs the same function, so both spellings say it once."""
    pytest.importorskip("zrb")
    from zrb import cli

    import board.tasks  # noqa: F401  -- registers the `board` group

    monkeypatch.setattr(commands_module.config, "home", lambda: tmp_path)
    monkeypatch.setattr(commands_module.daemon, "answering", lambda url, timeout=1.0: False)
    group = cli.get_group_by_alias("board")
    assert group is not None
    assert set(group.subtasks) == {
        "serve",
        "background",
        "stop",
        "status",
        "mcp",
        "version",
        "help",
    }
    for word, spelling in SPELLINGS.items():
        task = group.get_task_by_alias(word)
        printed = _printed(monkeypatch, capsys, spelling)
        assert printed, word
        assert task.action(None).rstrip("\n") == printed, word
