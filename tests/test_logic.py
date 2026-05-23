"""
coat_check unit tests
─────────────────────
Tests everything that doesn't need a real Reachy Mini:
  - Recommendation engine
  - Data load / save
  - Geocoding (mocked HTTP)
  - Weather fetch (mocked HTTP)
  - Antenna detection (mocked ReachyMini)
  - Antenna wait loop (mocked ReachyMini + threading)
"""

import json
import threading
import time
from unittest.mock import MagicMock, patch

import pytest


# ── helpers ────────────────────────────────────────────────────────────────────

def entry(temp, feedback):
    """Make a minimal log entry."""
    return {"temperature_out": temp, "comfort_feedback": feedback}


def make_mini(left=0.0, right=0.0):
    """Mock ReachyMini that reports fixed antenna positions."""
    mini = MagicMock()
    mini.get_current_joint_positions.return_value = (None, (left, right))
    return mini


# ══════════════════════════════════════════════════════════════════════════════
# _get_recommendation
# ══════════════════════════════════════════════════════════════════════════════

class TestGetRecommendation:

    def test_no_entries_returns_none(self):
        from coat_check.main import _get_recommendation
        assert _get_recommendation([], 10.0) is None

    def test_fewer_than_3_rated_entries_returns_none(self):
        from coat_check.main import _get_recommendation
        assert _get_recommendation([entry(10.0, "cold"), entry(10.0, "cold")], 10.0) is None

    def test_just_right_does_not_count_toward_minimum(self):
        from coat_check.main import _get_recommendation
        entries = [entry(10.0, "just right")] * 5
        assert _get_recommendation(entries, 10.0) is None

    def test_none_feedback_does_not_count_toward_minimum(self):
        from coat_check.main import _get_recommendation
        entries = [entry(10.0, None)] * 5
        assert _get_recommendation(entries, 10.0) is None

    def test_no_entries_near_current_temp_returns_none(self):
        from coat_check.main import _get_recommendation
        # All entries at 20°, checking at 10° — 10° apart, outside ±3° window
        entries = [entry(20.0, "cold")] * 3
        assert _get_recommendation(entries, 10.0) is None

    def test_cold_warning_when_60_percent_cold(self):
        from coat_check.main import _get_recommendation
        entries = [entry(10.0, "cold")] * 3 + [entry(10.0, "warm")] * 2
        result = _get_recommendation(entries, 10.0)
        assert result is not None
        assert "cold" in result.lower()
        assert "layer" in result.lower()

    def test_warm_warning_when_60_percent_warm(self):
        from coat_check.main import _get_recommendation
        entries = [entry(10.0, "warm")] * 3 + [entry(10.0, "cold")] * 2
        result = _get_recommendation(entries, 10.0)
        assert result is not None
        assert "warm" in result.lower()
        assert "coat" in result.lower()

    def test_mixed_feedback_returns_none(self):
        from coat_check.main import _get_recommendation
        # 50/50 split — neither threshold hit
        entries = [entry(10.0, "cold")] * 2 + [entry(10.0, "warm")] * 2
        # Only 4 entries but both rated — 50% each, no recommendation
        # Add a 5th so we have 3+ rated entries:  3 cold, 2 warm = 60% cold → will warn
        # Make it truly mixed: 3 cold 3 warm
        entries = [entry(10.0, "cold")] * 3 + [entry(10.0, "warm")] * 3
        result = _get_recommendation(entries, 10.0)
        assert result is None  # 50/50, neither hits 60%

    def test_temperature_included_in_response(self):
        from coat_check.main import _get_recommendation
        entries = [entry(8.0, "cold")] * 3
        result = _get_recommendation(entries, 8.0)
        assert "8°" in result

    def test_entries_within_3_degrees_are_included(self):
        from coat_check.main import _get_recommendation
        # Entry at 10°, checking at 13° — exactly at the ±3 boundary
        entries = [entry(10.0, "cold")] * 3
        assert _get_recommendation(entries, 13.0) is not None

    def test_entries_beyond_3_degrees_are_excluded(self):
        from coat_check.main import _get_recommendation
        # Entry at 10°, checking at 13.1° — just outside boundary
        entries = [entry(10.0, "cold")] * 3
        assert _get_recommendation(entries, 13.1) is None

    def test_exactly_60_percent_cold_triggers_warning(self):
        from coat_check.main import _get_recommendation
        # 3 cold out of 5 = 60% exactly — should trigger
        entries = [entry(10.0, "cold")] * 3 + [entry(10.0, "warm")] * 2
        result = _get_recommendation(entries, 10.0)
        assert result is not None

    def test_59_percent_cold_does_not_trigger(self):
        from coat_check.main import _get_recommendation
        # 6 cold out of 10 is 60%, so 5 cold out of 9 is 55.5% — no warning
        entries = [entry(10.0, "cold")] * 5 + [entry(10.0, "warm")] * 4
        result = _get_recommendation(entries, 10.0)
        assert result is None


# ══════════════════════════════════════════════════════════════════════════════
# _load_data / _save_data
# ══════════════════════════════════════════════════════════════════════════════

class TestDataStore:

    def test_load_returns_default_when_no_file(self, tmp_path, monkeypatch):
        import coat_check.main as m
        monkeypatch.setattr(m, "DATA_FILE", tmp_path / "nonexistent.json")
        data = m._load_data()
        # entries is now a dict keyed by profile name
        assert isinstance(data["entries"], dict)
        assert data["entries"][m.DEFAULT_PROFILE] == []
        assert "settings" in data
        assert "latitude" in data["settings"]
        assert "longitude" in data["settings"]

    def test_default_settings_are_valid_coordinates(self, tmp_path, monkeypatch):
        import coat_check.main as m
        monkeypatch.setattr(m, "DATA_FILE", tmp_path / "nonexistent.json")
        data = m._load_data()
        assert -90 <= data["settings"]["latitude"] <= 90
        assert -180 <= data["settings"]["longitude"] <= 180

    def test_save_and_load_roundtrip(self, tmp_path, monkeypatch):
        import coat_check.main as m
        monkeypatch.setattr(m, "DATA_FILE", tmp_path / "log.json")
        monkeypatch.setattr(m, "DATA_DIR", tmp_path)

        payload = {
            "settings": {"city": "Montreal", "latitude": 45.5, "longitude": -73.6,
                         "profiles": []},
            "entries": {"default": [{"id": "abc", "comfort_feedback": "cold"}]},
        }
        m._save_data(payload)
        loaded = m._load_data()

        assert loaded["settings"]["city"] == "Montreal"
        assert loaded["entries"]["default"][0]["comfort_feedback"] == "cold"

    def test_save_creates_nested_directory(self, tmp_path, monkeypatch):
        import coat_check.main as m
        nested = tmp_path / "a" / "b" / "c"
        monkeypatch.setattr(m, "DATA_DIR", nested)
        monkeypatch.setattr(m, "DATA_FILE", nested / "log.json")

        m._save_data({"settings": {}, "entries": []})
        assert (nested / "log.json").exists()

    def test_saved_file_is_valid_json(self, tmp_path, monkeypatch):
        import coat_check.main as m
        log_file = tmp_path / "log.json"
        monkeypatch.setattr(m, "DATA_FILE", log_file)
        monkeypatch.setattr(m, "DATA_DIR", tmp_path)

        m._save_data({"settings": {"city": "Paris"}, "entries": []})
        content = log_file.read_text()
        parsed = json.loads(content)  # should not raise
        assert parsed["settings"]["city"] == "Paris"

    def test_entries_persist_across_saves(self, tmp_path, monkeypatch):
        import coat_check.main as m
        monkeypatch.setattr(m, "DATA_FILE", tmp_path / "log.json")
        monkeypatch.setattr(m, "DATA_DIR", tmp_path)

        data = m._load_data()
        m._get_entries(data, m.DEFAULT_PROFILE).append(entry(10.0, "cold"))
        m._save_data(data)

        data2 = m._load_data()
        m._get_entries(data2, m.DEFAULT_PROFILE).append(entry(12.0, "warm"))
        m._save_data(data2)

        final = m._load_data()
        default_entries = m._get_entries(final, m.DEFAULT_PROFILE)
        assert len(default_entries) == 2
        assert default_entries[0]["comfort_feedback"] == "cold"
        assert default_entries[1]["comfort_feedback"] == "warm"


# ══════════════════════════════════════════════════════════════════════════════
# _geocode
# ══════════════════════════════════════════════════════════════════════════════

class TestGeocode:

    def _mock_response(self, results):
        r = MagicMock()
        r.json.return_value = {"results": results}
        return r

    def test_returns_lat_lon_for_known_city(self):
        from coat_check.main import _geocode
        mock_r = self._mock_response([{"latitude": 45.5017, "longitude": -73.5673}])
        with patch("coat_check.main.requests.get", return_value=mock_r):
            result = _geocode("Montreal")
        assert result == (45.5017, -73.5673)

    def test_returns_none_for_unknown_city(self):
        from coat_check.main import _geocode
        mock_r = self._mock_response([])
        with patch("coat_check.main.requests.get", return_value=mock_r):
            result = _geocode("NotARealCityXYZQQQ")
        assert result is None

    def test_returns_none_on_network_error(self):
        from coat_check.main import _geocode
        with patch("coat_check.main.requests.get", side_effect=Exception("timeout")):
            result = _geocode("Montreal")
        assert result is None

    def test_uses_first_result_only(self):
        from coat_check.main import _geocode
        mock_r = self._mock_response([
            {"latitude": 1.0, "longitude": 2.0},
            {"latitude": 99.0, "longitude": 99.0},  # should be ignored
        ])
        with patch("coat_check.main.requests.get", return_value=mock_r):
            result = _geocode("Somewhere")
        assert result == (1.0, 2.0)

    def test_sends_city_name_in_request(self):
        from coat_check.main import _geocode
        mock_r = self._mock_response([{"latitude": 1.0, "longitude": 2.0}])
        with patch("coat_check.main.requests.get", return_value=mock_r) as mock_get:
            _geocode("Tokyo")
        call_kwargs = mock_get.call_args
        assert "Tokyo" in str(call_kwargs)


# ══════════════════════════════════════════════════════════════════════════════
# _get_weather
# ══════════════════════════════════════════════════════════════════════════════

class TestGetWeather:

    def _mock_weather(self, current=8.5, max_t=14.0, min_t=4.0, unit="°C"):
        r = MagicMock()
        r.json.return_value = {
            "current": {"temperature_2m": current},
            "current_units": {"temperature_2m": unit},
            "daily": {
                "temperature_2m_max": [max_t],
                "temperature_2m_min": [min_t],
            },
        }
        return r

    def test_returns_current_temperature(self):
        from coat_check.main import _get_weather
        with patch("coat_check.main.requests.get", return_value=self._mock_weather(current=8.5)):
            result = _get_weather(45.5, -73.6)
        assert result["current"] == 8.5

    def test_returns_daily_max_and_min(self):
        from coat_check.main import _get_weather
        with patch("coat_check.main.requests.get", return_value=self._mock_weather(max_t=14.0, min_t=4.0)):
            result = _get_weather(45.5, -73.6)
        assert result["max"] == 14.0
        assert result["min"] == 4.0

    def test_returns_temperature_unit(self):
        from coat_check.main import _get_weather
        with patch("coat_check.main.requests.get", return_value=self._mock_weather(unit="°C")):
            result = _get_weather(45.5, -73.6)
        assert result["unit"] == "°C"

    def test_passes_coordinates_in_url(self):
        from coat_check.main import _get_weather
        with patch("coat_check.main.requests.get", return_value=self._mock_weather()) as mock_get:
            _get_weather(45.5017, -73.5673)
        url = mock_get.call_args[0][0]
        assert "45.5017" in url
        assert "-73.5673" in url


# ══════════════════════════════════════════════════════════════════════════════
# _check_antenna
# ══════════════════════════════════════════════════════════════════════════════

class TestCheckAntenna:

    def test_returns_none_when_both_below_threshold(self):
        from coat_check.main import _check_antenna
        assert _check_antenna(make_mini(0.1, 0.1)) is None

    def test_returns_left_when_left_pushed(self):
        from coat_check.main import _check_antenna
        assert _check_antenna(make_mini(left=0.5)) == "left"

    def test_returns_right_when_right_pushed(self):
        from coat_check.main import _check_antenna
        assert _check_antenna(make_mini(right=0.5)) == "right"

    def test_handles_negative_push(self):
        from coat_check.main import _check_antenna
        # Antennas can push in either direction — abs() should handle this
        assert _check_antenna(make_mini(left=-0.5)) == "left"
        assert _check_antenna(make_mini(right=-0.5)) == "right"

    def test_returns_none_when_antennas_is_none(self):
        from coat_check.main import _check_antenna
        mini = MagicMock()
        mini.get_current_joint_positions.return_value = (None, None)
        assert _check_antenna(mini) is None

    def test_exactly_at_threshold_returns_none(self):
        from coat_check.main import _check_antenna, ANTENNA_THRESHOLD
        # abs(left) == threshold, not strictly greater — boundary should not trigger
        assert _check_antenna(make_mini(left=ANTENNA_THRESHOLD)) is None

    def test_just_above_threshold_triggers(self):
        from coat_check.main import _check_antenna, ANTENNA_THRESHOLD
        assert _check_antenna(make_mini(left=ANTENNA_THRESHOLD + 0.001)) == "left"

    def test_left_takes_priority_when_both_pushed(self):
        from coat_check.main import _check_antenna
        # If somehow both are pushed, left is checked first in the code
        assert _check_antenna(make_mini(left=0.5, right=0.5)) == "left"


# ══════════════════════════════════════════════════════════════════════════════
# _wait_for_antenna
# ══════════════════════════════════════════════════════════════════════════════

class TestWaitForAntenna:

    def test_returns_timeout_when_nothing_pressed(self):
        from coat_check.main import _wait_for_antenna
        mini = make_mini(0.0, 0.0)
        stop = threading.Event()
        result = _wait_for_antenna(mini, stop, timeout=0.15)
        assert result == "timeout"

    def test_returns_left_when_left_pressed(self):
        from coat_check.main import _wait_for_antenna
        mini = MagicMock()
        # Neutral first, then left push
        mini.get_current_joint_positions.side_effect = (
            [(None, (0.0, 0.0))] * 3 + [(None, (0.5, 0.0))] * 20
        )
        stop = threading.Event()
        result = _wait_for_antenna(mini, stop, timeout=2.0)
        assert result == "left"

    def test_returns_right_when_right_pressed(self):
        from coat_check.main import _wait_for_antenna
        mini = MagicMock()
        mini.get_current_joint_positions.side_effect = (
            [(None, (0.0, 0.0))] * 3 + [(None, (0.0, 0.5))] * 20
        )
        stop = threading.Event()
        result = _wait_for_antenna(mini, stop, timeout=2.0)
        assert result == "right"

    def test_stop_event_exits_loop(self):
        from coat_check.main import _wait_for_antenna
        mini = make_mini(0.0, 0.0)
        stop = threading.Event()

        def fire_stop():
            time.sleep(0.05)
            stop.set()

        t = threading.Thread(target=fire_stop, daemon=True)
        t.start()

        start = time.time()
        _wait_for_antenna(mini, stop, timeout=5.0)
        elapsed = time.time() - start

        # Should exit well before the 5s timeout
        assert elapsed < 1.0

    def test_waits_for_release_before_detecting_new_press(self):
        from coat_check.main import _wait_for_antenna
        mini = MagicMock()
        # Start with antenna already pushed, then release, then push again
        mini.get_current_joint_positions.side_effect = (
            [(None, (0.5, 0.0))] * 4   # still held from before
            + [(None, (0.0, 0.0))] * 3  # release
            + [(None, (0.0, 0.5))] * 20 # fresh right press
        )
        stop = threading.Event()
        result = _wait_for_antenna(mini, stop, timeout=2.0)
        # Should detect the right press (not the stale left)
        assert result == "right"


# ══════════════════════════════════════════════════════════════════════════════
# _match_profile / _extract_name_and_command
# ══════════════════════════════════════════════════════════════════════════════

class TestProfileMatching:

    def test_exact_match(self):
        from coat_check.main import _match_profile
        assert _match_profile("Kara", ["Kara", "Alex"]) == "Kara"

    def test_case_insensitive_match(self):
        from coat_check.main import _match_profile
        assert _match_profile("kara", ["Kara", "Alex"]) == "Kara"

    def test_no_match_returns_none(self):
        from coat_check.main import _match_profile
        assert _match_profile("Sam", ["Kara", "Alex"]) is None

    def test_empty_profile_list(self):
        from coat_check.main import _match_profile
        assert _match_profile("Kara", []) is None

    def test_extract_its_pattern(self):
        from coat_check.main import _extract_name_and_command
        name, cmd = _extract_name_and_command("it's Kara", ["Kara", "Alex"])
        assert name == "Kara"
        assert cmd == ""

    def test_extract_for_pattern(self):
        from coat_check.main import _extract_name_and_command
        name, cmd = _extract_name_and_command("for Alex", ["Kara", "Alex"])
        assert name == "Alex"

    def test_extract_name_with_inline_command(self):
        from coat_check.main import _extract_name_and_command
        name, cmd = _extract_name_and_command(
            "it's kara, is this warm enough?", ["Kara", "Alex"]
        )
        assert name == "Kara"
        assert "warm enough" in cmd

    def test_extract_no_name_returns_none(self):
        from coat_check.main import _extract_name_and_command
        name, cmd = _extract_name_and_command(
            "what's the temperature?", ["Kara", "Alex"]
        )
        assert name is None
        assert "temperature" in cmd

    def test_extract_bare_name(self):
        from coat_check.main import _extract_name_and_command
        name, cmd = _extract_name_and_command("alex", ["Kara", "Alex"])
        assert name == "Alex"

    def test_migration_list_to_dict(self, tmp_path, monkeypatch):
        """Old flat-list entries are migrated to dict format on load."""
        import json
        import coat_check.main as m
        log = tmp_path / "log.json"
        log.write_text(json.dumps({
            "settings": {"city": "Paris", "latitude": 48.8, "longitude": 2.3},
            "entries": [{"id": "x", "comfort_feedback": "cold"}],
        }))
        monkeypatch.setattr(m, "DATA_FILE", log)
        data = m._load_data()
        assert isinstance(data["entries"], dict)
        assert data["entries"][m.DEFAULT_PROFILE][0]["comfort_feedback"] == "cold"


# ══════════════════════════════════════════════════════════════════════════════
# _score_outfit_warmth
# ══════════════════════════════════════════════════════════════════════════════

class TestScoreOutfitWarmth:

    def test_winter_coat_scores_5(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("a photo of a person wearing a heavy winter coat") == 5

    def test_parka_scores_5(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a parka and snow boots") == 5

    def test_down_jacket_scores_5(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a down jacket") == 5

    def test_puffer_scores_5(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a puffer vest and jeans") == 5

    def test_denim_jacket_scores_4(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("a photo of a person wearing a denim jacket") == 4

    def test_blazer_scores_4(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a black blazer") == 4

    def test_fleece_scores_4(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a fleece and cargo pants") == 4

    def test_sweater_scores_3(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a green sweater") == 3

    def test_hoodie_scores_3(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a grey hoodie") == 3

    def test_cardigan_scores_3(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a cardigan and trousers") == 3

    def test_shirt_scores_2(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a blue shirt and jeans") == 2

    def test_t_shirt_scores_2(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a white t-shirt") == 2

    def test_blouse_scores_2(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a floral blouse") == 2

    def test_tank_top_scores_1(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a tank top and shorts") == 1

    def test_sleeveless_scores_1(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a sleeveless dress") == 1

    def test_unknown_clothing_defaults_to_3(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing something colourful") == 3

    def test_case_insensitive(self):
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a WINTER COAT") == 5

    def test_jacket_beats_sweater_when_both_present(self):
        """jacket (4) is checked before sweater (3) — jacket wins."""
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a jacket and a sweater") == 4

    def test_sweatshirt_scores_3_not_2(self):
        """'sweatshirt' contains 'shirt' but must score 3 because sweater family is checked first."""
        from coat_check.main import _score_outfit_warmth
        assert _score_outfit_warmth("wearing a sweatshirt") == 3


# ══════════════════════════════════════════════════════════════════════════════
# _get_recommendation — outfit-warmth-aware behaviour
# ══════════════════════════════════════════════════════════════════════════════

class TestGetRecommendationWithOutfitWarmth:
    """Tests for the two-priority outfit-aware recommendation logic."""

    def _ew(self, temp, feedback, warmth):
        """Make a log entry with an explicit outfit warmth score."""
        return {
            "temperature_out": temp,
            "comfort_feedback": feedback,
            "outfit_warmth_score": warmth,
        }

    # ── Priority 1 (similar outfit) ───────────────────────────────────────────

    def test_similar_outfit_cold_returns_outfit_specific_message(self):
        from coat_check.main import _get_recommendation
        entries = [self._ew(10.0, "cold", 2)] * 3
        result = _get_recommendation(entries, 10.0, current_warmth=2)
        assert result is not None
        assert "like this" in result.lower()

    def test_similar_outfit_warm_returns_outfit_specific_message(self):
        from coat_check.main import _get_recommendation
        entries = [self._ew(10.0, "warm", 4)] * 3
        result = _get_recommendation(entries, 10.0, current_warmth=4)
        assert result is not None
        assert "similar outfit" in result.lower()

    def test_similar_outfit_cold_mentions_temperature(self):
        from coat_check.main import _get_recommendation
        entries = [self._ew(8.0, "cold", 2)] * 3
        result = _get_recommendation(entries, 8.0, current_warmth=2)
        assert "8°" in result

    def test_warmth_within_1_counts_as_similar(self):
        """Score 3 vs 4 (difference of 1) should trigger Priority 1."""
        from coat_check.main import _get_recommendation
        entries = [self._ew(10.0, "cold", 4)] * 3
        result = _get_recommendation(entries, 10.0, current_warmth=3)
        assert result is not None
        assert "like this" in result.lower()

    # ── Priority 2 (different outfit) ─────────────────────────────────────────

    def test_different_outfit_cold_falls_through_to_generic_message(self):
        """History: score-4 outfits at this temp were cold.
        Today: score-1 outfit — different range → generic temperature advice."""
        from coat_check.main import _get_recommendation
        entries = [self._ew(10.0, "cold", 4)] * 3
        result = _get_recommendation(entries, 10.0, current_warmth=1)
        assert result is not None
        assert "usually felt cold" in result.lower()

    def test_different_outfit_message_is_not_outfit_specific(self):
        from coat_check.main import _get_recommendation
        entries = [self._ew(10.0, "cold", 5)] * 3
        result = _get_recommendation(entries, 10.0, current_warmth=1)
        assert result is not None
        assert "like this" not in result.lower()

    def test_warmth_beyond_1_counts_as_different(self):
        """Score 1 vs 4 (difference of 3) falls to Priority 2."""
        from coat_check.main import _get_recommendation
        entries = [self._ew(10.0, "cold", 4)] * 3
        result = _get_recommendation(entries, 10.0, current_warmth=1)
        assert result is not None
        assert "usually felt cold" in result.lower()

    def test_entries_without_warmth_score_treated_as_neutral_3(self):
        """Old log entries missing outfit_warmth_score default to 3 via .get()."""
        from coat_check.main import _get_recommendation
        # Entries with no outfit_warmth_score key, current_warmth also 3 → similar
        entries = [{"temperature_out": 10.0, "comfort_feedback": "cold"}] * 3
        result = _get_recommendation(entries, 10.0, current_warmth=3)
        assert result is not None
        assert "like this" in result.lower()
