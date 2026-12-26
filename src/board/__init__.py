"""An Excalidraw-backed infinite whiteboard for a human and a coding agent.

zrb loads this package by name -- `ZRB_INIT_MODULES=board` -- so the package is the entry
point and there is no separate init module. `zrb_side.py` holds what loading it registers;
it is imported only when zrb with its plugin facade is there, because the server runs on
its own.
"""

try:
    import zrb.plugin  # noqa: F401
except ModuleNotFoundError as missing:
    # No zrb, or a zrb older than the facade: the board server still runs.
    # A failure inside zrb.plugin is not that case, and must not be swallowed.
    if missing.name not in ("zrb", "zrb.plugin"):
        raise
else:
    from board import zrb_side  # noqa: F401
