"""The `zrb-board` console script: what the words after it ask for, and what it prints.

`board.commands` does each job and hands back its sentence; this module owns argv, the
printing, and the exit code. `[project.scripts]` points here, and `python -m board` — the
detached server `zrb-board -d` starts — runs this module too.
"""

from __future__ import annotations

import sys

from board import commands


def dispatch(args: list[str]) -> str | None:
    """Run the command `args` names, and return the line to print, if any."""
    if args == ["init-path"]:
        commands.refuse_init_path()
    if args in (["-V"], ["--version"]):
        return commands.version()
    if args in (["-h"], ["--help"]):
        return commands.USAGE
    if args == ["mcp"]:
        return commands.serve_mcp()
    if args in (["-d"], ["--background"]):
        return commands.background()
    if args == ["stop"]:
        return commands.stop()
    if args == ["status"]:
        return commands.status()
    if args:
        raise commands.CommandError(
            f"zrb-board: unknown argument {args[0]!r}\n"
            "Run `zrb-board --help` for what it takes."
        )
    return commands.serve()


def main() -> None:
    """Run the `zrb-board` command line, printing whatever the command returned."""
    try:
        printed = dispatch(sys.argv[1:])
    except commands.CommandError as refusal:
        print(refusal, file=sys.stderr)
        raise SystemExit(refusal.code) from None
    if printed is not None:
        print(printed)


if __name__ == "__main__":
    main()
