"""Check the write guidance shown to operators and MCP clients."""

from __future__ import annotations

from pathlib import Path

from patlive_mcp.server import mcp


def test_readme_explains_write_safety() -> None:
    readme = Path(__file__).resolve().parents[1] / "README.md"
    assert "Each confirmed PATCH is sent once." in readme.read_text(encoding="utf-8")


def test_server_text_sent_to_clients_is_plain() -> None:
    assert mcp.description == "Read and update PATLive answering-service records."
    assert mcp.instructions is not None
    assert "confirm parameter is true" in mcp.instructions
    assert "Each confirmed PATCH is sent once." in mcp.instructions
