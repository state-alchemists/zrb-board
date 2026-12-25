"""What each `zrb-board` command does, and the line it says once it has done it.

Nothing here prints. A command returns the text the console script prints, or raises
`CommandError` when it cannot do its job — so `board.__main__`, the `zrb board` tasks in
`board.tasks`, and any other caller all get one sentence to work with and decide the
printing and the exit code themselves.

The server is `board.app`; this module only drives it.
"""

from __future__ import annotations

import sys
import time
from typing import NoReturn

import uvicorn

from board import config, daemon
from board.app import _board_url, create_app, installed_version

# What the console script exits with when it cannot carry a command out. It has always
# been 2 — `zrb-board init-path`, an unknown argument, and a missing `mcp` all used it —
# so a profile or a script that reads the number keeps reading the same one.
EXIT_REFUSED = 2


class CommandError(Exception):
    """A command that cannot do its job, carrying the sentence to say about it."""

    def __init__(self, message: str, code: int = EXIT_REFUSED) -> None:
        super().__init__(message)
        self.code = code


USAGE = """\
zrb-board — an Excalidraw-backed collaborative whiteboard for a human and a coding agent

    zrb-board              serve on board.config's host and port
    zrb-board -d           serve in the background, with a pid file and a log
    zrb-board stop         stop the background server
    zrb-board status       whether it is running, and whether it answers
    zrb-board mcp          serve the board's tools over MCP on stdin/stdout
    zrb-board --version    print the installed version
"""


def version() -> str:
    """The version of the installed `zrb-board`."""
    return installed_version()


def serve() -> None:
    """Serve the board in the foreground, on board.config's host and port, until interrupted."""
    uvicorn.run(
        create_app(),
        host=config.host(),
        port=config.port(),
        timeout_graceful_shutdown=2,
    )


def background() -> str:
    """Start the board detached, and say where it serves and where its log went."""
    home = config.home()
    home.mkdir(parents=True, exist_ok=True)
    url = _board_url()
    with daemon.only_one(daemon.lock_path(home)) as alone:
        if not alone:
            for _ in range(50):
                if daemon.answering(url):
                    return f"Another `zrb-board -d` started it: serving at {url}."
                time.sleep(0.1)
            return "Another `zrb-board -d` is starting the board: nothing started."
        if daemon.answering(url):
            return f"Already serving at {url}: nothing started."
        recorded = daemon.read_pid(daemon.pid_path(home))
        if recorded is not None and daemon.running(recorded):
            recorded_id = daemon.read_identity(daemon.pid_path(home))
            if recorded_id and recorded_id == daemon.started_at(recorded):
                return (
                    f"pid {recorded} is recorded as the board and is still running, though "
                    f"nothing answers at {url} yet: `zrb-board status` will say more."
                )
            daemon.pid_path(home).unlink(missing_ok=True)
        log = daemon.log_path(home)
        pid = daemon.detach([sys.executable, "-m", "board"], log)
        daemon.write_pid(daemon.pid_path(home), pid)
        for _ in range(50):
            if daemon.answering(url):
                return f"Serving in the background as pid {pid}: {url}\nLog: {log}"
            if not daemon.running(pid):
                break
            time.sleep(0.1)
    return f"Started pid {pid}, but nothing answers at {url} yet. Log: {log}"


def stop() -> str:
    """Stop the background server, and say what happened."""
    home = config.home()
    with daemon.only_one(daemon.lock_path(home)) as alone:
        if not alone:
            return "A board is being started or stopped right now: try again in a moment."
        return daemon.stop(daemon.pid_path(home))


def status() -> str:
    """Whether the board is running, and whether it answers."""
    return daemon.describe(daemon.pid_path(config.home()), _board_url())


MCP_INSTALL_HINT = (
    "zrb-board: the MCP server needs the `mcp` package:\n"
    '  pip install "zrb-board[mcp]"'
)


def serve_mcp() -> None:
    """Serve the board's tools over MCP on stdin/stdout, until the client goes away."""
    try:
        from board.mcp_server import build
    except ImportError as failure:
        # The cause rides along: a `mcp` that is not the SDK earlier on sys.path fails the
        # import too, and the plain hint would send that person to install what they have.
        raise CommandError(
            f"{MCP_INSTALL_HINT}\n  (the import said: {failure})"
        ) from failure
    build().run(transport="stdio")


def refuse_init_path() -> NoReturn:
    """Say that `init-path` is gone, and where a profile should name the module instead."""
    # The variable carries the prefix zrb runs under: a white-labeled zrb reads
    # `<its prefix>_INIT_MODULES`, and `ZRB_INIT_MODULES` would never be read.
    variable = f"{config.prefix()}_INIT_MODULES"
    raise CommandError(
        "zrb-board: `init-path` is gone. Load this package as an init module instead:\n"
        f'  export {variable}="${{{variable}:+${variable},}}board.zrb_init"'
    )
