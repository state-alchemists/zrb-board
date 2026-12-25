"""HTTP surface for the Excalidraw-backed collaborative whiteboard."""

from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
import json
import queue
import sys
import time
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from board import config, daemon, digest, nudge, scene
from board.scene import PatchError, validate
from board.store import (
    AssetNotFound,
    Board,
    BoardExists,
    BoardNotFound,
    InvalidAsset,
    InvalidName,
    RevConflict,
    Store,
    UnknownStamp,
)
from board.transfer import TransferError

STATIC_DIR = Path(__file__).parent / "static"
DIST_DIR = STATIC_DIR / "dist"

# Searchable text per board, keyed by board name and validated by revision, so a
# query does not re-walk every board's elements on each keystroke.
_SEARCH_TEXTS: dict[str, tuple[str, list[str]]] = {}


def installed_version() -> str:
    try:
        return package_version("zrb-board")
    except PackageNotFoundError:
        return "0.0.0"


class CreateBoardBody(BaseModel):
    name: str
    title: str = ""


class SaveBoardBody(BaseModel):
    elements: list[dict[str, Any]] = Field(default_factory=list)
    appState: dict[str, Any] = Field(default_factory=dict)
    files: dict[str, dict[str, Any]] = Field(default_factory=dict)
    rev: str | None = None
    title: str | None = None
    actor: str = "user"
    merge: bool = True


class PatchBoardBody(BaseModel):
    ops: list[dict[str, Any]]
    rev: str = ""
    actor: str = "agent"


class TransferBody(BaseModel):
    target: str
    ids: list[str] | str
    mode: str = "copy"
    place: str = "auto"
    actor: str = "agent"


class AssetUploadBody(BaseModel):
    dataURL: str


class SnapshotUploadBody(BaseModel):
    board: str
    dataURL: str
    targets: list[str] = Field(default_factory=list)
    label: str = ""


class InboxBody(BaseModel):
    text: str = ""
    board: str = ""
    targets: list[str] = Field(default_factory=list)
    snapshot: str = ""
    message: str = ""


class RetireBody(BaseModel):
    upto: str = ""
    id: str = ""


def _search_texts(board: Board) -> list[str]:
    """Every string worth searching on one board, cached by its revision."""
    cached = _SEARCH_TEXTS.get(board.name)
    if cached and cached[0] == board.rev:
        return cached[1]
    texts: list[str] = [str(board.title or ""), board.name]
    for element in board.active_elements():
        kind = str(element.get("type") or "")
        if kind == "frame":
            texts.append(str(element.get("name") or ""))
        custom = element.get("customData") or {}
        for key in ("title", "markdown", "board"):
            value = custom.get(key)
            if isinstance(value, str):
                texts.append(value)
        if kind == "text":
            for key in ("text", "originalText"):
                value = element.get(key)
                if isinstance(value, str):
                    texts.append(value)
    kept = [text for text in texts if text.strip()]
    _SEARCH_TEXTS[board.name] = (board.rev, kept)
    return kept


def _board_summary(board: Board) -> dict[str, Any]:
    active = board.active_elements()
    frames = [
        str(el.get("name") or el.get("id"))
        for el in active
        if el.get("type") == "frame"
    ]
    images = sum(1 for el in active if el.get("type") == "image")
    non_bound = sum(
        1
        for el in active
        if not (el.get("type") == "text" and el.get("containerId"))
    )
    background = board.app_state.get("viewBackgroundColor") or "#ffffff"
    return {
        "name": board.name,
        "title": board.title,
        "rev": board.rev,
        "updated": board.updated.isoformat(timespec="seconds"),
        "elements": non_bound,
        "frames": frames,
        "images": images,
        "background": str(background),
    }


def _board_payload(board: Board) -> dict[str, Any]:
    hydrated_files: dict[str, dict[str, Any]] = {}
    for file_id, meta in board.files.items():
        entry = dict(meta)
        asset_id = entry.get("assetId")
        if asset_id:
            entry["url"] = f"/api/assets/{asset_id}"
        hydrated_files[file_id] = entry
    return {
        "type": "excalidraw",
        "version": 2,
        "name": board.name,
        "title": board.title,
        "rev": board.rev,
        "updated": board.updated.isoformat(timespec="seconds"),
        "elements": board.elements,
        "appState": board.app_state,
        "files": hydrated_files,
    }


def _not_found(name: str) -> HTTPException:
    return HTTPException(status_code=404, detail=f"no board named {name}")


def _decode_png_data_url(data_url: str) -> bytes:
    cleaned = data_url.strip()
    if "," in cleaned and cleaned.startswith("data:"):
        cleaned = cleaned.split(",", 1)[1]
    try:
        return base64.b64decode(cleaned, validate=True)
    except Exception as err:
        raise InvalidAsset(f"invalid base64 snapshot: {err}") from err


def create_app(root: Path | None = None) -> FastAPI:
    if root is None:
        store = Store(
            config.home(),
            boards_dir=config.boards_dir(),
            assets_dir=config.assets_dir(),
            meta_dir=config.meta_dir(),
        )
    else:
        store = Store(root)
    store.ensure_layout()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            store.close_streams()

    app = FastAPI(title="zrb-board", version=installed_version(), lifespan=lifespan)
    _register_routes(app, store)
    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


def _spa_index() -> FileResponse:
    index_path = DIST_DIR / "index.html"
    if not index_path.is_file():
        raise HTTPException(
            status_code=503,
            detail="frontend bundle missing; run `npm run build` to build src/board/static/dist",
        )
    return FileResponse(index_path, headers={"Cache-Control": "no-store"})


def _register_routes(app: FastAPI, store: Store) -> None:
    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return _spa_index()

    @app.get("/b/{name}", include_in_schema=False)
    @app.get("/d/{name}", include_in_schema=False)
    def board_page(name: str) -> FileResponse:
        return _spa_index()

    @app.get("/api/config")
    def board_config() -> dict[str, Any]:
        return {
            "agentName": config.agent_name(),
            "userName": config.user_name(),
            "collapseBelow": config.collapse_below(),
        }

    @app.get("/api/boards")
    def list_boards() -> dict[str, Any]:
        return {"boards": [_board_summary(b) for b in store.list_boards()]}

    @app.get("/api/search")
    def search_boards(q: str = "") -> dict[str, Any]:
        """Boards whose title, frame names, cards or text mention the query.

        The list page filters names and titles itself; this answers the wider
        question — "which board says anything about the filter?" — without
        shipping every board's text to the browser.
        """
        needle = q.strip().casefold()
        if len(needle) < 2:
            return {"q": q, "matches": []}
        boards = store.list_boards()
        matches = []
        for board in boards:
            hits = sum(1 for text in _search_texts(board) if needle in text.casefold())
            if hits:
                matches.append(
                    {
                        "name": board.name,
                        "title": board.title,
                        "hits": hits,
                    }
                )
        live = {board.name for board in boards}
        for stale in [name for name in _SEARCH_TEXTS if name not in live]:
            del _SEARCH_TEXTS[stale]
        return {"q": q, "matches": matches}

    @app.post("/api/boards", status_code=201)
    def create_board(body: CreateBoardBody) -> JSONResponse:
        try:
            board = store.create(body.name, title=body.title)
        except InvalidName:
            raise HTTPException(
                status_code=422,
                detail=f"{body.name!r} is not a valid board name: use letters, digits, "
                "dots, dashes, and underscores starting with a letter or digit",
            ) from None
        except BoardExists:
            raise HTTPException(
                status_code=409,
                detail=f"a board named {body.name!r} already exists",
            ) from None
        return JSONResponse(status_code=201, content=_board_summary(board))

    @app.get("/api/boards/{name}")
    def read_board(name: str) -> dict[str, Any]:
        try:
            return _board_payload(store.read(name))
        except (BoardNotFound, InvalidName):
            raise _not_found(name) from None

    @app.put("/api/boards/{name}")
    def save_board(name: str, body: SaveBoardBody) -> JSONResponse:
        try:
            board, changes = store.save(
                name,
                elements=body.elements,
                app_state=body.appState,
                files=body.files,
                rev=body.rev,
                title=body.title,
                actor=body.actor,
                merge=body.merge,
            )
        except (BoardNotFound, InvalidName):
            raise _not_found(name) from None
        except InvalidAsset as err:
            raise HTTPException(status_code=422, detail=str(err)) from None
        except RevConflict as conflict:
            return JSONResponse(
                status_code=409,
                content={
                    "detail": "stale revision — re-read before writing",
                    "rev": conflict.rev,
                    "board": _board_payload(conflict.board),
                },
            )
        return JSONResponse(
            content={
                "rev": board.rev,
                "updated": board.updated.isoformat(timespec="seconds"),
                "changes": changes,
                "elements": board.elements,
                "files": _board_payload(board)["files"],
            }
        )

    @app.delete("/api/boards/{name}")
    def delete_board(name: str) -> dict[str, Any]:
        try:
            return store.remove(name)
        except (BoardNotFound, InvalidName):
            raise _not_found(name) from None

    @app.post("/api/boards/{name}/patch")
    def patch_board(name: str, body: PatchBoardBody) -> JSONResponse:
        with store.transaction():
            try:
                current = store.read(name)
            except (BoardNotFound, InvalidName):
                raise _not_found(name) from None
            if body.rev and body.rev != current.rev:
                return JSONResponse(
                    status_code=409,
                    content={
                        "detail": "stale revision — re-read with BoardMap before patching",
                        "rev": current.rev,
                    },
                )
            try:
                title, element_ops = scene.split_title_operation(body.ops)
                new_elements, applied = (
                    scene.apply_patch(current.elements, element_ops)
                    if element_ops
                    else (current.elements, [])
                )
            except PatchError as err:
                raise HTTPException(status_code=422, detail=str(err)) from None
            if title is not None:
                applied = [f"renamed the board to {title!r}", *applied]
            updated_board, changes = store.save(
                name,
                elements=new_elements,
                app_state=current.app_state,
                files=current.files,
                rev=current.rev,
                title=title,
                actor=body.actor,
                merge=False,
            )
        return JSONResponse(
            content={
                "rev": updated_board.rev,
                "updated": updated_board.updated.isoformat(timespec="seconds"),
                "applied": applied,
                "changes": changes,
                "findings": [
                    finding.to_dict()
                    for finding in validate.patch_findings(
                        current.elements, updated_board.elements
                    )
                ],
            }
        )

    @app.post("/api/boards/{name}/transfer")
    def transfer_elements(name: str, body: TransferBody) -> dict[str, Any]:
        try:
            return store.transfer(
                name,
                body.target,
                body.ids,
                mode=body.mode,
                place=body.place,
                actor=body.actor,
            )
        except (BoardNotFound, InvalidName) as missing:
            raise _not_found(str(missing.args[0] if missing.args else name)) from None
        except (TransferError, InvalidAsset) as err:
            raise HTTPException(status_code=422, detail=str(err)) from None

    @app.get("/api/boards/{name}/map.md", response_class=PlainTextResponse)
    def read_map(name: str, since_rev: str = Query(default="")) -> str:
        try:
            board = store.read(name)
        except (BoardNotFound, InvalidName):
            raise _not_found(name) from None
        events = store.events(name, since_rev=since_rev)
        snapshots = store.list_snapshots(name, limit=3)
        return digest.build_map(board, events=events, snapshots=snapshots)

    @app.get("/api/boards/{name}/zoom.md", response_class=PlainTextResponse)
    def read_zoom(name: str, target: str = Query(...)) -> str:
        try:
            board = store.read(name)
        except (BoardNotFound, InvalidName):
            raise _not_found(name) from None
        snapshots = store.list_snapshots(name, limit=5)
        return digest.build_zoom(
            board, target, asset_path_of=store.asset_path, snapshots=snapshots
        )

    @app.get("/api/boards/{name}/validate.md", response_class=PlainTextResponse)
    def read_validation(name: str, scope: str = Query(default="")) -> str:
        try:
            board = store.read(name)
        except (BoardNotFound, InvalidName):
            raise _not_found(name) from None
        try:
            return validate.render_report(name, board.rev, board.elements, scope)
        except validate.UnknownScope as err:
            raise HTTPException(status_code=422, detail=str(err)) from None

    @app.get("/api/boards/{name}/visuals")
    def list_visuals(name: str, target: str = Query(default="")) -> dict[str, Any]:
        try:
            board = store.read(name)
        except (BoardNotFound, InvalidName):
            raise _not_found(name) from None
        target_set = {t.strip() for t in target.split(",") if t.strip()}
        snaps = store.list_snapshots(name, limit=10)
        if target_set:
            snaps = [
                s
                for s in snaps
                if not s.get("targets") or any(t in target_set for t in s["targets"])
            ]
        images: list[dict[str, Any]] = []
        for el in board.active_elements():
            if el.get("type") != "image":
                continue
            eid = str(el["id"])
            if target_set and eid not in target_set and str(el.get("frameId") or "") not in target_set:
                continue
            fid = str(el.get("fileId") or "")
            asset_id = str((board.files.get(fid) or {}).get("assetId") or "")
            apath = store.asset_path(asset_id) if asset_id else None
            if apath:
                images.append(
                    {
                        "element_id": eid,
                        "asset_id": asset_id,
                        "x": round(float(el.get("x", 0))),
                        "y": round(float(el.get("y", 0))),
                        "width": round(float(el.get("width", 0))),
                        "height": round(float(el.get("height", 0))),
                        "path": str(apath),
                        "url": f"/api/assets/{asset_id}",
                    }
                )
        return {"board": name, "rev": board.rev, "snapshots": snaps, "images": images}

    @app.get("/api/boards/{name}/stream")
    async def stream_board(name: str) -> StreamingResponse:
        try:
            store.read(name)
        except (BoardNotFound, InvalidName):
            raise _not_found(name) from None

        sub = store.subscribe(name)

        async def event_gen():
            try:
                yield "event: ready\ndata: {}\n\n"
                while True:
                    try:
                        msg = await asyncio.to_thread(sub.get, True, 2.0)
                        if msg is None:
                            break
                        yield f"event: update\ndata: {json.dumps(msg)}\n\n"
                    except queue.Empty:
                        yield ": keepalive\n\n"
            finally:
                store.unsubscribe(name, sub)

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/assets", status_code=201)
    def upload_asset(body: AssetUploadBody) -> dict[str, Any]:
        try:
            return store.save_asset_data_url(body.dataURL)
        except InvalidAsset as err:
            raise HTTPException(status_code=422, detail=str(err)) from None

    @app.get("/api/assets/{asset_id}")
    def get_asset(asset_id: str) -> FileResponse:
        try:
            path, mime = store.read_asset(asset_id)
        except AssetNotFound:
            raise HTTPException(status_code=404, detail=f"no asset {asset_id!r}") from None
        return FileResponse(
            path,
            media_type=mime,
            headers={
                "Cache-Control": "public, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.post("/api/snapshots", status_code=201)
    def upload_snapshot(body: SnapshotUploadBody) -> dict[str, Any]:
        try:
            raw = _decode_png_data_url(body.dataURL)
            return store.save_snapshot(
                body.board, raw, targets=body.targets, label=body.label
            )
        except BoardNotFound:
            raise _not_found(body.board) from None
        except (InvalidAsset, InvalidName) as err:
            raise HTTPException(status_code=422, detail=str(err)) from None

    @app.get("/api/snapshots/{snap_id}")
    def get_snapshot(snap_id: str) -> FileResponse:
        path = store.snapshot_path(snap_id)
        if path is None:
            raise HTTPException(status_code=404, detail=f"no snapshot {snap_id!r}")
        return FileResponse(
            path,
            media_type="image/png",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.get("/api/inbox", response_class=PlainTextResponse)
    def read_inbox() -> str:
        return store.inbox()

    @app.post("/api/inbox", status_code=201)
    def leave_marker(body: InboxBody) -> dict[str, Any]:
        if body.board:
            text = nudge.format_canvas_mark(
                body.board,
                targets=body.targets,
                snapshot_path=body.snapshot,
                message=body.message or body.text,
            )
        else:
            text = body.text
        store.notify(text)
        return {"ok": True, "text": text}

    @app.post("/api/inbox/retire")
    def retire_markers(body: RetireBody = RetireBody()) -> dict[str, int]:
        try:
            return {"retired": store.retire_marks(body.upto, body.id)}
        except UnknownStamp as refusal:
            raise HTTPException(
                status_code=422,
                detail=f"{refusal} is not a timestamp the board writes",
            ) from None


USAGE = """\
zrb-board — an Excalidraw-backed collaborative whiteboard for a human and a coding agent

    zrb-board              serve on board.config's host and port
    zrb-board -d           serve in the background, with a pid file and a log
    zrb-board stop         stop the background server
    zrb-board status       whether it is running, and whether it answers
    zrb-board mcp          serve the board's tools over MCP on stdin/stdout
    zrb-board --version    print the installed version
"""


def _board_url() -> str:
    return f"{config.url()}/api/boards"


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
        pid = daemon.detach([sys.executable, "-m", "board.app"], log)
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


class MissingMcp(ImportError):
    """`board.mcp_server` could not be imported, so there is no MCP server to run."""


def serve_mcp() -> None:
    """Serve the board's tools over MCP on stdin/stdout, until the client goes away."""
    try:
        from board.mcp_server import build
    except ImportError as failure:
        # The cause rides along: a `mcp` that is not the SDK earlier on sys.path fails the
        # import too, and the plain hint would send that person to install what they have.
        raise MissingMcp(
            f"{MCP_INSTALL_HINT}\n  (the import said: {failure})"
        ) from failure
    build().run(transport="stdio")


def _init_path_is_gone_message() -> str:
    """What to tell a profile still calling the retired command."""
    # The variable carries the prefix zrb runs under: a white-labeled zrb reads
    # `<its prefix>_INIT_MODULES`, and `ZRB_INIT_MODULES` would never be read.
    variable = f"{config.prefix()}_INIT_MODULES"
    return (
        "zrb-board: `init-path` is gone. Load this package as an init module instead:\n"
        f'  export {variable}="${{{variable}:+${variable},}}board.zrb_init"'
    )


def main() -> None:
    """Run the `zrb-board` command line, printing whatever the command returned."""
    args = sys.argv[1:]
    if args == ["init-path"]:
        print(_init_path_is_gone_message(), file=sys.stderr)
        raise SystemExit(2)
    if args in (["-V"], ["--version"]):
        print(installed_version())
        return
    if args in (["-h"], ["--help"]):
        print(USAGE)
        return
    if args == ["mcp"]:
        try:
            serve_mcp()
        except MissingMcp as missing:
            print(missing, file=sys.stderr)
            raise SystemExit(2) from None
        return
    if args in (["-d"], ["--background"]):
        print(background())
        return
    if args == ["stop"]:
        print(stop())
        return
    if args == ["status"]:
        print(status())
        return
    if args:
        print(f"zrb-board: unknown argument {args[0]!r}", file=sys.stderr)
        print("Run `zrb-board --help` for what it takes.", file=sys.stderr)
        raise SystemExit(2)
    serve()


if __name__ == "__main__":
    main()
