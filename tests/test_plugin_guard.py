"""The optional `zrb.plugin` import swallows a missing zrb, and nothing else.

The board server runs without zrb, so that import may fail. A failure *inside*
`zrb.plugin` is a real error and must reach the user instead of being swallowed.

Both cases run in a subprocess with a stub `zrb` package on `PYTHONPATH`, ahead of any
installed zrb.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

MODULE = "board"


def _root() -> Path:
    return next(path for path in Path(__file__).resolve().parents if (path / "pyproject.toml").is_file())


def _import_with_stub(tmp_path: Path, plugin_source: str | None) -> subprocess.CompletedProcess[str]:
    package = tmp_path / "zrb"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    if plugin_source is not None:
        (package / "plugin.py").write_text(plugin_source, encoding="utf-8")
    root = _root()
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(tmp_path), str(root), str(root / "src")])
    return subprocess.run(
        [sys.executable, "-c", f"import {MODULE}"],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
    )


def test_a_zrb_without_the_facade_imports_the_package(tmp_path: Path) -> None:
    done = _import_with_stub(tmp_path, plugin_source=None)

    assert done.returncode == 0, done.stderr


def test_a_missing_dependency_inside_the_facade_is_not_swallowed(tmp_path: Path) -> None:
    done = _import_with_stub(
        tmp_path,
        plugin_source="raise ModuleNotFoundError(\"No module named 'gone_dep'\", name='gone_dep')\n",
    )

    assert done.returncode != 0
    assert "gone_dep" in done.stderr
