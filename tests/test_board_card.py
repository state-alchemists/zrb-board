"""The board card: a tile that names another board and opens it."""

import pytest

from board import digest, scene
from board.scene.errors import PatchError


def test_add_board_draws_a_tile_naming_another_board(store):
    store.create("src", title="Root")
    elements, summary = scene.apply_patch(
        [],
        [
            {"op": "add_frame", "id": "f1", "title": "Levels"},
            {
                "op": "add_board",
                "id": "b1",
                "board": "goodbye-umg",
                "title": "Goodbye UMG",
                "frame": "f1",
            },
        ],
    )
    card = next(el for el in elements if el["id"] == "b1")
    assert card["type"] == "embeddable"
    assert card["customData"] == {
        "kind": "board",
        "board": "goodbye-umg",
        "title": "Goodbye UMG",
    }
    assert card["link"] == "https://zrb-board.local/board"
    assert card["frameId"] == "f1"
    assert card["strokeColor"] == "#0c8599"
    assert any("-> goodbye-umg" in line for line in summary)


def test_add_board_refuses_a_target_it_could_never_open():
    with pytest.raises(PatchError, match="not a board name"):
        scene.apply_patch([], [{"op": "add_board", "board": "../etc"}])
    with pytest.raises(PatchError, match="requires 'board'"):
        scene.apply_patch([], [{"op": "add_board", "title": "Nameless"}])


def test_board_map_names_the_target_and_counts_board_cards(store):
    store.create("src", title="Root")
    elements, _ = scene.apply_patch(
        [],
        [
            {"op": "add_frame", "id": "f1", "title": "Levels"},
            {"op": "add_board", "id": "b1", "board": "sub", "title": "Sub", "frame": "f1"},
        ],
    )
    board, _ = store.save("src", elements, actor="agent")
    text = digest.build_map(board)
    assert "- [b1] board \"Sub\" -> sub" in text
    assert "1 board card(s)" in text
    assert "0 shape(s)" in text


def test_update_retargets_a_board_card(store):
    store.create("src", title="Root")
    elements, _ = scene.apply_patch(
        [], [{"op": "add_board", "id": "b1", "board": "old-target"}]
    )
    elements, _ = scene.apply_patch(
        elements, [{"op": "update", "id": "b1", "board": "new-target"}]
    )
    card = next(el for el in elements if el["id"] == "b1")
    assert card["customData"]["board"] == "new-target"
    with pytest.raises(PatchError, match="not a board name"):
        scene.apply_patch(
            elements, [{"op": "update", "id": "b1", "board": "no/slashes"}]
        )
