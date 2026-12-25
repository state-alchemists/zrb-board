"""The `zrb-board` commands as zrb tasks: `zrb board serve`, `zrb board status`, and the rest.

`board.commands` owns the work and the wording. Each action here hands back the string its
command prints, so zrb's runner does the printing and a failing command raises instead of
ending the process. `board.zrb_init` imports this module, so the tasks exist as soon as the
plugin loads — but `board.commands` is imported when a command runs, never when the plugin
loads, so `zrb --help` stays clear of FastAPI and uvicorn.
"""

from zrb import AnyContext, Group, cli, make_task


def _commands():
    """`board.commands`, imported when a command runs rather than when the plugin loads.

    It reaches `board.app` for the server, and with it FastAPI and uvicorn — which no other
    `zrb` command needs, while `board.zrb_init` is loaded by every one of them.
    """
    from board import commands

    return commands


board_group = cli.add_group(
    Group(
        name="board",
        description="The Excalidraw whiteboard: serve it, stop it, and ask after it",
    )
)


@make_task(
    name="serve",
    description="Serve the board on board.config's host and port",
    cli_only=True,
    retries=0,
    group=board_group,
)
def serve_board(_: AnyContext) -> None:
    """Serve in the foreground until interrupted, so it has nothing to say back."""
    _commands().serve()


@make_task(
    name="background",
    description="Serve in the background, with a pid file and a log",
    cli_only=True,
    retries=0,
    group=board_group,
)
def background_board(_: AnyContext) -> str:
    """Start the detached server, or say why there is nothing to start."""
    return _commands().background()


@make_task(
    name="stop",
    description="Stop the background server",
    cli_only=True,
    retries=0,
    group=board_group,
)
def stop_board(_: AnyContext) -> str:
    """Stop the pid in the board's pid file, after checking it is still the board."""
    return _commands().stop()


@make_task(
    name="status",
    description="Whether the board is running, and whether it answers",
    cli_only=True,
    retries=0,
    group=board_group,
)
def status_board(_: AnyContext) -> str:
    """Ask the pid file and the board's own URL."""
    return _commands().status()


@make_task(
    name="mcp",
    description="Serve the board's tools over MCP on stdin/stdout",
    cli_only=True,
    retries=0,
    group=board_group,
)
def mcp_board(_: AnyContext) -> None:
    """Run the MCP server until the client hangs up; raises when `mcp` is missing."""
    _commands().serve_mcp()


@make_task(
    name="version",
    description="Print the installed version",
    cli_only=True,
    retries=0,
    group=board_group,
)
def version_board(_: AnyContext) -> str:
    """The version of the installed `zrb-board`."""
    return _commands().version()


@make_task(
    name="help",
    description="Print what the command line takes",
    cli_only=True,
    retries=0,
    group=board_group,
)
def help_board(_: AnyContext) -> str:
    """The same usage text `zrb-board --help` prints."""
    return _commands().USAGE
