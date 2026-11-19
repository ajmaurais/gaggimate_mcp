"""Tests for profile dose handling in manage_profile (firmware 1.10 ratio targets).

Firmware 1.10 adds a top-level profile ``dose`` and a ``ratio`` stop target that
is multiplied by it; a ratio target with dose 0 is silently skipped, so the
phase runs to its full duration. These tests pin that the MCP passes dose
through, preserves it on update, and refuses ratio targets without a dose.
"""

import json
from unittest.mock import AsyncMock, patch

import pytest

import gaggimate_mcp.server as server

RATIO_PHASES = [
    {
        "name": "Extraction",
        "phase": "brew",
        "duration": 40,
        "pump": {"target": "pressure", "pressure": 9, "flow": 0},
        "targets": [{"type": "ratio", "operator": "gte", "value": 2.0}],
    }
]

PLAIN_PHASES = [
    {
        "name": "Extraction",
        "phase": "brew",
        "duration": 40,
        "pump": {"target": "pressure", "pressure": 9, "flow": 0},
        "targets": [{"type": "volumetric", "operator": "gte", "value": 36}],
    }
]


def _sent_profile(mock_save: AsyncMock) -> dict:
    """The profile dict passed to ws_client.save_profile."""
    mock_save.assert_called_once()
    return mock_save.call_args.args[0]


@pytest.fixture
def mock_storage():
    with patch.object(
        server.profile_storage, "save_profile_version", return_value={"version": 1}
    ) as m:
        yield m


@pytest.mark.asyncio
async def test_create_sends_dose(mock_storage):
    with patch.object(server.ws_client, "save_profile", new_callable=AsyncMock) as mock_save:
        mock_save.side_effect = lambda p: p
        result = json.loads(await server.manage_profile(
            action="create", profile_name="Ratio [AI]", temperature=93,
            phases=RATIO_PHASES, dose=18,
        ))
    assert result["success"] is True
    assert _sent_profile(mock_save)["dose"] == 18


@pytest.mark.asyncio
async def test_create_without_dose_omits_field(mock_storage):
    with patch.object(server.ws_client, "save_profile", new_callable=AsyncMock) as mock_save:
        mock_save.side_effect = lambda p: p
        result = json.loads(await server.manage_profile(
            action="create", profile_name="Plain [AI]", temperature=93,
            phases=PLAIN_PHASES,
        ))
    assert result["success"] is True
    assert "dose" not in _sent_profile(mock_save)


@pytest.mark.asyncio
async def test_create_ratio_without_dose_is_rejected(mock_storage):
    with patch.object(server.ws_client, "save_profile", new_callable=AsyncMock) as mock_save:
        result = json.loads(await server.manage_profile(
            action="create", profile_name="Ratio [AI]", temperature=93,
            phases=RATIO_PHASES,
        ))
    assert result["success"] is False
    assert "dose" in result["error"]
    mock_save.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_dose", [0.5, 150, "18"])
async def test_create_rejects_invalid_dose(mock_storage, bad_dose):
    with patch.object(server.ws_client, "save_profile", new_callable=AsyncMock) as mock_save:
        result = json.loads(await server.manage_profile(
            action="create", profile_name="Plain [AI]", temperature=93,
            phases=PLAIN_PHASES, dose=bad_dose,
        ))
    assert result["success"] is False
    mock_save.assert_not_called()


@pytest.mark.asyncio
async def test_update_preserves_existing_dose(mock_storage):
    """A temperature-only update must not zero a dose set on the device."""
    existing = {
        "id": "abc", "label": "Ratio [AI]", "type": "pro", "temperature": 93,
        "dose": 18, "phases": RATIO_PHASES,
    }
    with (
        patch.object(server.ws_client, "load_profile", new_callable=AsyncMock) as mock_load,
        patch.object(server.ws_client, "save_profile", new_callable=AsyncMock) as mock_save,
    ):
        mock_load.return_value = existing
        mock_save.side_effect = lambda p: p
        result = json.loads(await server.manage_profile(
            action="update", profile_id="abc", temperature=94,
        ))
    assert result["success"] is True
    sent = _sent_profile(mock_save)
    assert sent["dose"] == 18
    assert sent["temperature"] == 94


@pytest.mark.asyncio
async def test_update_overrides_dose(mock_storage):
    existing = {
        "id": "abc", "label": "Ratio [AI]", "type": "pro", "temperature": 93,
        "dose": 18, "phases": RATIO_PHASES,
    }
    with (
        patch.object(server.ws_client, "load_profile", new_callable=AsyncMock) as mock_load,
        patch.object(server.ws_client, "save_profile", new_callable=AsyncMock) as mock_save,
    ):
        mock_load.return_value = existing
        mock_save.side_effect = lambda p: p
        result = json.loads(await server.manage_profile(
            action="update", profile_id="abc", dose=20,
        ))
    assert result["success"] is True
    assert _sent_profile(mock_save)["dose"] == 20


@pytest.mark.asyncio
async def test_update_adding_ratio_to_doseless_profile_is_rejected(mock_storage):
    """Firmware serialises 'no dose' as 0; adding ratio phases then must fail."""
    existing = {
        "id": "abc", "label": "Plain [AI]", "type": "pro", "temperature": 93,
        "dose": 0, "phases": PLAIN_PHASES,
    }
    with (
        patch.object(server.ws_client, "load_profile", new_callable=AsyncMock) as mock_load,
        patch.object(server.ws_client, "save_profile", new_callable=AsyncMock) as mock_save,
    ):
        mock_load.return_value = existing
        result = json.loads(await server.manage_profile(
            action="update", profile_id="abc", phases=RATIO_PHASES,
        ))
    assert result["success"] is False
    assert "dose" in result["error"]
    mock_save.assert_not_called()


@pytest.mark.asyncio
async def test_update_doseless_profile_without_ratio_omits_dose(mock_storage):
    existing = {
        "id": "abc", "label": "Plain [AI]", "type": "pro", "temperature": 93,
        "dose": 0, "phases": PLAIN_PHASES,
    }
    with (
        patch.object(server.ws_client, "load_profile", new_callable=AsyncMock) as mock_load,
        patch.object(server.ws_client, "save_profile", new_callable=AsyncMock) as mock_save,
    ):
        mock_load.return_value = existing
        mock_save.side_effect = lambda p: p
        result = json.loads(await server.manage_profile(
            action="update", profile_id="abc", temperature=94,
        ))
    assert result["success"] is True
    assert "dose" not in _sent_profile(mock_save)
