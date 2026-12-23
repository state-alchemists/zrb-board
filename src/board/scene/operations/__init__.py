"""Semantic patch operations, keyed by the public `op` name."""

from __future__ import annotations

from board.scene.operations.board import add_board_card
from board.scene.operations.connection import connect_elements
from board.scene.operations.delete import delete_elements
from board.scene.operations.diagram import add_diagram
from board.scene.operations.frame import add_frame
from board.scene.operations.layout import layout_elements
from board.scene.operations.markdown import add_markdown_card
from board.scene.operations.node import add_node
from board.scene.operations.note import add_note
from board.scene.operations.update import update_element

PATCH_OPERATIONS = {
    "add_frame": add_frame,
    "add_node": add_node,
    "add_note": add_note,
    "add_markdown": add_markdown_card,
    "add_board": add_board_card,
    "add_diagram": add_diagram,
    "connect": connect_elements,
    "update": update_element,
    "delete": delete_elements,
    "layout": layout_elements,
}
