"""Tests for manage_profile(action="delete").

Firmware 1.10 refuses to delete the selected profile and only answers
"Delete failed"; the MCP pre-checks and returns an actionable message.
"""

import json
from unittest.mock import AsyncMock, patch

import pytest

import gaggimate_mcp.server as server


@pytest.mark.asyncio
async def test_delete_selected_profile_is_refused_with_guidance():
    with (
        patch.object(server.ws_client, "load_profile", new_callable=AsyncMock) as mock_load,
        patch.object(server.ws_client, "delete_profile", new_callable=AsyncMock) as mock_delete,
    ):
        mock_load.return_value = {"id": "abc", "label": "Bloom [AI]", "selected": True}
        result = json.loads(await server.manage_profile(
            action="delete", profile_id="abc", confirm_delete=True,
        ))

    assert result["success"] is False
    assert "currently selected" in result["error"]
    assert "select" in result["error"]
    mock_delete.assert_not_called()


@pytest.mark.asyncio
async def test_delete_unselected_ai_profile_succeeds():
    with (
        patch.object(server.ws_client, "load_profile", new_callable=AsyncMock) as mock_load,
        patch.object(server.ws_client, "delete_profile", new_callable=AsyncMock) as mock_delete,
    ):
        mock_load.return_value = {"id": "abc", "label": "Bloom [AI]", "selected": False}
        mock_delete.return_value = {}
        result = json.loads(await server.manage_profile(
            action="delete", profile_id="abc", confirm_delete=True,
        ))

    assert result["success"] is True
    mock_delete.assert_awaited_once_with("abc")


@pytest.mark.asyncio
async def test_delete_non_ai_profile_still_refused_first():
    """The [AI] guard keeps priority over the selected-profile guard."""
    with (
        patch.object(server.ws_client, "load_profile", new_callable=AsyncMock) as mock_load,
        patch.object(server.ws_client, "delete_profile", new_callable=AsyncMock) as mock_delete,
    ):
        mock_load.return_value = {"id": "abc", "label": "Classic 9 Bar", "selected": True}
        result = json.loads(await server.manage_profile(
            action="delete", profile_id="abc", confirm_delete=True,
        ))

    assert result["success"] is False
    assert "AI-created" in result["error"]
    mock_delete.assert_not_called()
