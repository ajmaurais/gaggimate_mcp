"""Firmware 1.10 ``ratio`` stop targets in the shot-analyzer port.

Mirrors gaggimate v1.10.0 web analyzer behaviour: ``resolveRatioTargets``
(shotAnalysis.js) turns ratio multipliers into grams using the notes doseIn
or the profile dose, and ``isWeightType`` (exitReasons.js) treats ``ratio``
like a weight target everywhere.
"""

import copy
import json
from pathlib import Path

import pytest

from gaggimate_mcp.analysis.shot_analyzer import (
    _format_stop_reason,
    _is_weight_type,
    _resolve_ratio_targets,
    classify_phase_exits,
    estimate_auto_delay,
)
from gaggimate_mcp.parsers.shot import parse_binary_shot

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "shots"
DOSE = 18.0


def _profile(targets, dose=None):
    profile = {"phases": [{"name": "Brew", "targets": targets}]}
    if dose is not None:
        profile["dose"] = dose
    return profile


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("type_", ["volumetric", "weight", "ratio"])
def test_is_weight_type_true(type_):
    assert _is_weight_type(type_)


@pytest.mark.parametrize("type_", ["pressure", "flow", "pumped", "duration", None])
def test_is_weight_type_false(type_):
    assert not _is_weight_type(type_)


def test_format_stop_reason_ratio():
    assert _format_stop_reason("ratio") == "Ratio Stop"


def test_resolve_uses_profile_dose():
    out = _resolve_ratio_targets(_profile([{"type": "ratio", "operator": "gte", "value": 2}], dose=18))
    assert out["phases"][0]["targets"] == [
        {"type": "ratio", "operator": "gte", "value": 36.0, "ratio": 2.0}
    ]


def test_resolve_prefers_notes_dose_over_profile_dose():
    out = _resolve_ratio_targets(
        _profile([{"type": "ratio", "operator": "gte", "value": 2}], dose=18), dose_in=20
    )
    assert out["phases"][0]["targets"][0]["value"] == 40.0


@pytest.mark.parametrize("dose", [None, 0, "not-a-number"])
def test_resolve_drops_ratio_without_dose(dose):
    """Firmware skips ratio targets without a dose; so must the analyzer."""
    pressure = {"type": "pressure", "operator": "gte", "value": 9}
    out = _resolve_ratio_targets(
        _profile([{"type": "ratio", "operator": "gte", "value": 2}, pressure], dose=dose)
    )
    assert out["phases"][0]["targets"] == [pressure]


def test_resolve_leaves_profile_without_ratio_untouched():
    profile = _profile([{"type": "volumetric", "operator": "gte", "value": 36}], dose=18)
    assert _resolve_ratio_targets(profile) is profile


def test_resolve_does_not_mutate_input():
    profile = _profile([{"type": "ratio", "operator": "gte", "value": 2}], dose=18)
    snapshot = copy.deepcopy(profile)
    _resolve_ratio_targets(profile)
    assert profile == snapshot


# ---------------------------------------------------------------------------
# equivalence on real shots: ratio×dose must classify like the gram target
# ---------------------------------------------------------------------------


def _as_ratio_profile(profile: dict, dose: float, put_dose_on_profile: bool) -> dict:
    out = copy.deepcopy(profile)
    for phase in out["phases"]:
        for target in phase.get("targets") or []:
            if target.get("type") == "volumetric":
                target["type"] = "ratio"
                target["value"] = target["value"] / dose
    if put_dose_on_profile:
        out["dose"] = dose
    return out


def _strip_ratio_keys(value):
    """Make gram/ratio runs comparable.

    Drops the informational ``ratio`` multiplier from target dicts, and fills
    ``targets: []`` on profile phases that had none (resolveRatioTargets adds
    it to every phase, as the JS does).
    """
    if isinstance(value, dict):
        is_target = "operator" in value
        out = {
            k: _strip_ratio_keys(v)
            for k, v in value.items()
            if not (is_target and k == "ratio")
        }
        if "phase" in out and "pump" in out:  # a profile phase
            out.setdefault("targets", [])
        return out
    if isinstance(value, list):
        return [_strip_ratio_keys(v) for v in value]
    return value


def _normalise_exit_type(phases):
    """A ratio target exits as type 'ratio' where the gram target said 'volumetric'."""
    text = json.dumps(_strip_ratio_keys(phases))
    return json.loads(
        text.replace('"ratio"', '"volumetric"').replace("Ratio Stop", "Weight Stop")
    )


@pytest.mark.parametrize("shot_id", ["246", "247", "249"])
@pytest.mark.parametrize("dose_source", ["profile", "notes"])
def test_ratio_profile_matches_volumetric_profile(shot_id, dose_source):
    shot = parse_binary_shot(
        (FIXTURE_DIR / f"{shot_id}.slog").read_bytes(), shot_id.zfill(6)
    )
    gram_profile = json.loads((FIXTURE_DIR / f"{shot_id}.profile.json").read_text())
    ratio_profile = _as_ratio_profile(
        gram_profile, DOSE, put_dose_on_profile=(dose_source == "profile")
    )
    dose_in = DOSE if dose_source == "notes" else None

    expected = classify_phase_exits(shot, gram_profile)
    actual = classify_phase_exits(shot, ratio_profile, dose_in=dose_in)

    assert _normalise_exit_type(actual) == _normalise_exit_type(expected)
    assert estimate_auto_delay(shot, ratio_profile, dose_in=dose_in) == estimate_auto_delay(
        shot, gram_profile
    )


# ---------------------------------------------------------------------------
# analyze_shot: notes doseIn lookup
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_analyze_shot_resolves_ratio_with_notes_dose():
    from unittest.mock import AsyncMock, patch

    import gaggimate_mcp.server as server

    shot = parse_binary_shot((FIXTURE_DIR / "246.slog").read_bytes(), "000246")
    gram_profile = json.loads((FIXTURE_DIR / "246.profile.json").read_text())
    ratio_profile = _as_ratio_profile(gram_profile, DOSE, put_dose_on_profile=False)

    with (
        patch.object(server.http_client, "fetch_shot", new_callable=AsyncMock) as mock_fetch,
        patch.object(server.ws_client, "load_profile", new_callable=AsyncMock) as mock_load,
        patch.object(server.ws_client, "get_shot_notes", new_callable=AsyncMock) as mock_notes,
    ):
        mock_fetch.return_value = shot
        mock_load.return_value = ratio_profile
        mock_notes.return_value = {"id": "246", "doseIn": str(DOSE)}
        response = json.loads(await server.analyze_shot(shot_id="246"))

    mock_notes.assert_awaited_once()
    exit_types = [p["exit_reason_type"] for p in response["phase_exits"]]
    assert "ratio" in exit_types


@pytest.mark.asyncio
async def test_analyze_shot_skips_notes_lookup_without_ratio_targets():
    from unittest.mock import AsyncMock, patch

    import gaggimate_mcp.server as server

    shot = parse_binary_shot((FIXTURE_DIR / "246.slog").read_bytes(), "000246")
    gram_profile = json.loads((FIXTURE_DIR / "246.profile.json").read_text())

    with (
        patch.object(server.http_client, "fetch_shot", new_callable=AsyncMock) as mock_fetch,
        patch.object(server.ws_client, "load_profile", new_callable=AsyncMock) as mock_load,
        patch.object(server.ws_client, "get_shot_notes", new_callable=AsyncMock) as mock_notes,
    ):
        mock_fetch.return_value = shot
        mock_load.return_value = gram_profile
        await server.analyze_shot(shot_id="246")

    mock_notes.assert_not_awaited()
