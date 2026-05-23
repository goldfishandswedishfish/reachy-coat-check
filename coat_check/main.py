"""
coat_check — Reachy Mini app
────────────────────────────
Reachy watches what you wear each day, logs the temperature, asks how you
felt when you got home, and eventually tells you whether you need a coat.

Antenna controls
  Left  → "I'm heading out"  (captures outfit + gives advice)
  Right → "I'm back"         (asks cold / warm / just right)

Comfort feedback (after pressing right):
  Left  → "I was cold"
  Right → "I was too warm"
  (wait / no press) → "Just right"
"""

import json
import logging
import os
import platform
import subprocess
import tempfile
import threading
import time
from datetime import datetime
from math import gcd
from pathlib import Path
from typing import Optional

import numpy as np
import requests
from PIL import Image
from pydantic import BaseModel
from reachy_mini import ReachyMini, ReachyMiniApp
from reachy_mini.utils import create_head_pose

logger = logging.getLogger(__name__)

# ── constants ──────────────────────────────────────────────────────────────────
ANTENNA_THRESHOLD = 0.3    # radians — push threshold (~17°)
DEBOUNCE_SECONDS  = 3.0    # min gap between main-loop triggers
FEEDBACK_TIMEOUT  = 15.0   # seconds to wait for cold/warm antenna press

DATA_DIR   = Path(__file__).parent / "data"
IMAGES_DIR = DATA_DIR / "outfit_images"
DATA_FILE  = DATA_DIR / "log.json"


# ── data helpers ───────────────────────────────────────────────────────────────
def _load_data() -> dict:
    if DATA_FILE.exists():
        return json.loads(DATA_FILE.read_text())
    return {
        "settings": {"city": "", "latitude": 48.8566, "longitude": 2.3522},
        "entries": [],
    }


def _save_data(data: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DATA_FILE.write_text(json.dumps(data, indent=2))


# ── weather ────────────────────────────────────────────────────────────────────
def _geocode(city: str) -> Optional[tuple[float, float]]:
    """Look up lat/lon for a city name using the free Open-Meteo geocoding API."""
    try:
        r = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1},
            timeout=6,
        )
        results = r.json().get("results", [])
        if results:
            return results[0]["latitude"], results[0]["longitude"]
    except Exception as e:
        logger.warning("Geocoding failed: %s", e)
    return None


def _get_weather(lat: float, lon: float) -> dict:
    """Return current temp + today's min/max from Open-Meteo (no API key needed)."""
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        "&current=temperature_2m"
        "&daily=temperature_2m_max,temperature_2m_min"
        "&timezone=auto&forecast_days=1"
    )
    r = requests.get(url, timeout=8)
    d = r.json()
    return {
        "current": d["current"]["temperature_2m"],
        "max":     d["daily"]["temperature_2m_max"][0],
        "min":     d["daily"]["temperature_2m_min"][0],
        "unit":    d["current_units"]["temperature_2m"],
    }


# ── TTS ────────────────────────────────────────────────────────────────────────
def _speak(mini: ReachyMini, text: str) -> None:
    """
    Generate speech with the system TTS and push it through Reachy's speaker.

    macOS  → uses built-in `say` command (no install needed)
    Linux  → uses `espeak`  (install: sudo apt install espeak)

    Falls back to console-only logging if audio fails.
    """
    logger.info("REACHY SAYS: %s", text)
    try:
        import soundfile as sf
        from scipy.signal import resample_poly

        system = platform.system()
        suffix = ".aiff" if system == "Darwin" else ".wav"

        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            tmpfile = f.name

        if system == "Darwin":
            subprocess.run(
                ["say", "-o", tmpfile, "--data-format=LEI16@22050", text],
                check=True, capture_output=True,
            )
        else:
            subprocess.run(
                ["espeak", "-w", tmpfile, "-r", "130", text],
                check=True, capture_output=True,
            )

        data, sr = sf.read(tmpfile)
        os.unlink(tmpfile)

        # Mono float32
        if data.ndim > 1:
            data = data.mean(axis=1)
        data = data.astype(np.float32)

        # Resample to Reachy's 16 kHz output
        target_sr = 16_000
        if int(sr) != target_sr:
            g = gcd(int(sr), target_sr)
            data = resample_poly(data, target_sr // g, int(sr) // g)

        mini.media.push_audio_sample(data.reshape(-1, 1))
        # Wait for playback to finish
        time.sleep(len(data) / target_sr + 0.4)

    except Exception as e:
        logger.warning("TTS failed (%s) — message printed to log only.", e)


# ── antenna helpers ────────────────────────────────────────────────────────────
def _check_antenna(mini: ReachyMini) -> Optional[str]:
    """Return 'left', 'right', or None."""
    _, antennas = mini.get_current_joint_positions()
    if antennas is None:
        return None
    left, right = antennas
    if abs(left) > ANTENNA_THRESHOLD:
        return "left"
    if abs(right) > ANTENNA_THRESHOLD:
        return "right"
    return None


def _wait_for_antenna(
    mini: ReachyMini,
    stop_event: threading.Event,
    timeout: float = FEEDBACK_TIMEOUT,
) -> str:
    """
    Wait for a deliberate antenna press.

    First waits for any held antenna to return to neutral, then waits for
    a fresh press.  Returns 'left', 'right', or 'timeout'.
    """
    deadline = time.time() + timeout

    # Wait for release (in case antenna is still pushed from previous action)
    while time.time() < deadline and not stop_event.is_set():
        if _check_antenna(mini) is None:
            break
        time.sleep(0.05)

    # Wait for a new press
    while time.time() < deadline and not stop_event.is_set():
        pressed = _check_antenna(mini)
        if pressed:
            return pressed
        time.sleep(0.05)

    return "timeout"


# ── antenna expressions ────────────────────────────────────────────────────────
def _antennas_happy(mini: ReachyMini) -> None:
    mini.goto_target(antennas=np.deg2rad([50, 50]), duration=0.3)
    time.sleep(0.35)
    mini.goto_target(antennas=np.deg2rad([0, 0]), duration=0.3)
    time.sleep(0.35)


def _antennas_thinking(mini: ReachyMini, stop_event: threading.Event) -> None:
    """Slow side-to-side wave while the vision model is running."""
    for _ in range(4):
        if stop_event.is_set():
            break
        mini.goto_target(antennas=np.deg2rad([20, -20]), duration=0.45)
        time.sleep(0.5)
        mini.goto_target(antennas=np.deg2rad([-20, 20]), duration=0.45)
        time.sleep(0.5)
    mini.goto_target(antennas=np.deg2rad([0, 0]), duration=0.3)


# ── vision ─────────────────────────────────────────────────────────────────────
class OutfitAnalyzer:
    """Wraps SmolVLM2-256M for local, offline outfit description."""

    MODEL_ID = "HuggingFaceTB/SmolVLM2-256M-Instruct"

    PROMPT = (
        "Describe what this person is wearing in one concise sentence. "
        "Focus on: whether they have a coat or jacket, number of layers, "
        "and how warm the outfit looks overall."
    )

    def __init__(self) -> None:
        from transformers import AutoModelForVision2Seq, AutoProcessor
        import torch

        logger.info("Loading SmolVLM2 (%s) — first run downloads ~500 MB…", self.MODEL_ID)
        self._torch = torch
        self.processor = AutoProcessor.from_pretrained(self.MODEL_ID)
        self.model = AutoModelForVision2Seq.from_pretrained(
            self.MODEL_ID,
            torch_dtype=torch.float32,
        )
        self.model.eval()
        logger.info("SmolVLM2 ready.")

    def analyze(self, frame: np.ndarray) -> str:
        pil_image = Image.fromarray(frame)
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image"},
                    {"type": "text", "text": self.PROMPT},
                ],
            }
        ]
        inputs = self.processor.apply_chat_template(
            messages,
            add_generation_prompt=True,
            tokenize=True,
            return_tensors="pt",
            return_dict=True,
            images=[pil_image],
        )
        with self._torch.no_grad():
            generated = self.model.generate(
                **inputs, max_new_tokens=80, do_sample=False
            )
        # Decode only the newly generated tokens
        new_tokens = generated[:, inputs["input_ids"].shape[1]:]
        return self.processor.batch_decode(
            new_tokens, skip_special_tokens=True
        )[0].strip()


# ── recommendation engine ──────────────────────────────────────────────────────
def _get_recommendation(entries: list[dict], current_temp: float) -> Optional[str]:
    """
    Look at past check-ins near today's temperature and give coat advice.
    Needs at least 3 rated entries before making any suggestion.
    """
    rated = [e for e in entries if e.get("comfort_feedback") not in (None, "just right")]
    if len(rated) < 3:
        return None

    # Entries within ±3 °C of today
    near = [e for e in rated if abs(e["temperature_out"] - current_temp) <= 3]
    if not near:
        return None

    cold_frac = sum(1 for e in near if e["comfort_feedback"] == "cold") / len(near)
    warm_frac = sum(1 for e in near if e["comfort_feedback"] == "warm") / len(near)

    temp_label = f"{current_temp:.0f}°"
    if cold_frac >= 0.6:
        return (
            f"Heads up — around {temp_label} you've usually felt cold. "
            "It might be worth grabbing an extra layer."
        )
    if warm_frac >= 0.6:
        return (
            f"At {temp_label} you've felt too warm before — "
            "you probably don't need a heavy coat."
        )
    return None


# ── main app ───────────────────────────────────────────────────────────────────
class CoatCheck(ReachyMiniApp):
    custom_app_url: str | None = "http://0.0.0.0:8042"
    request_media_backend: str | None = None

    # ── run ────────────────────────────────────────────────────────────────────
    def run(self, reachy_mini: ReachyMini, stop_event: threading.Event) -> None:
        mini = reachy_mini
        mini.media.start_playing()

        # ── settings & history API endpoints ──────────────────────────────────
        class CityUpdate(BaseModel):
            city: str

        @self.settings_app.post("/settings/city")
        def update_city(body: CityUpdate):
            data = _load_data()
            coords = _geocode(body.city)
            if coords is None:
                return {"ok": False, "error": "City not found — check spelling."}
            lat, lon = coords
            data["settings"].update({"city": body.city, "latitude": lat, "longitude": lon})
            _save_data(data)
            return {"ok": True, "city": body.city, "latitude": lat, "longitude": lon}

        @self.settings_app.get("/settings")
        def get_settings():
            return _load_data()["settings"]

        @self.settings_app.get("/settings/search")
        def search_city(q: str = ""):
            """Autocomplete endpoint — returns up to 5 matching cities."""
            if len(q) < 2:
                return []
            try:
                r = requests.get(
                    "https://geocoding-api.open-meteo.com/v1/search",
                    params={"name": q, "count": 5},
                    timeout=5,
                )
                results = r.json().get("results", [])
                return [
                    {
                        "name":      item["name"],
                        "country":   item.get("country", ""),
                        "region":    item.get("admin1", ""),
                        "latitude":  item["latitude"],
                        "longitude": item["longitude"],
                        "display":   ", ".join(filter(None, [
                            item["name"],
                            item.get("admin1", ""),
                            item.get("country", ""),
                        ])),
                    }
                    for item in results
                ]
            except Exception as e:
                logger.warning("City search failed: %s", e)
                return []

        class LocationUpdate(BaseModel):
            name: str
            latitude: float
            longitude: float

        @self.settings_app.post("/settings/location")
        def save_location(body: LocationUpdate):
            """Save a pre-resolved location (from the autocomplete dropdown)."""
            data = _load_data()
            data["settings"].update({
                "city":      body.name,
                "latitude":  body.latitude,
                "longitude": body.longitude,
            })
            _save_data(data)
            return {"ok": True}

        @self.settings_app.get("/history")
        def get_history():
            # Return newest first
            return list(reversed(_load_data()["entries"]))

        # ── boot ──────────────────────────────────────────────────────────────
        # Centre antennas
        mini.goto_target(antennas=np.deg2rad([0, 0]), duration=0.5)

        _speak(mini, "Coat Check is loading its vision model. This may take a moment.")
        analyzer = OutfitAnalyzer()
        _speak(
            mini,
            "Ready! Press my left antenna when you're heading out, "
            "or my right antenna when you get home.",
        )

        # ── main loop ─────────────────────────────────────────────────────────
        last_trigger = 0.0

        while not stop_event.is_set():
            pressed = _check_antenna(mini)

            if pressed and (time.time() - last_trigger) > DEBOUNCE_SECONDS:
                last_trigger = time.time()

                if pressed == "left":
                    self._handle_going_out(mini, stop_event, analyzer)
                else:
                    self._handle_returning(mini, stop_event)

            time.sleep(0.1)

        mini.media.stop_playing()

    # ── going-out handler ──────────────────────────────────────────────────────
    def _handle_going_out(
        self,
        mini: ReachyMini,
        stop_event: threading.Event,
        analyzer: OutfitAnalyzer,
    ) -> None:
        data = _load_data()
        s = data["settings"]

        _speak(mini, "Let me take a look at your outfit!")

        # Capture photo
        frame = mini.media.get_frame()
        IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
        img_path = str(IMAGES_DIR / f"{ts}.jpg")
        Image.fromarray(frame).save(img_path)

        # Run vision model while antennas wave
        think_thread = threading.Thread(
            target=_antennas_thinking, args=(mini, stop_event), daemon=True
        )
        think_thread.start()
        outfit_desc = analyzer.analyze(frame)
        think_thread.join()
        logger.info("Outfit description: %s", outfit_desc)

        # Fetch weather
        try:
            weather = _get_weather(s["latitude"], s["longitude"])
            temp_str = f"{weather['current']:.0f}°{weather['unit']}"
            will_drop = weather["min"] < weather["current"] - 3
        except Exception as e:
            logger.warning("Weather fetch failed: %s", e)
            weather = {"current": 15.0, "min": 10.0, "unit": "C"}
            temp_str = "unknown temperature"
            will_drop = False

        # Log entry
        entry = {
            "id": ts,
            "date": datetime.now().strftime("%Y-%m-%d"),
            "time_out": datetime.now().strftime("%H:%M"),
            "temperature_out": weather["current"],
            "outfit_description": outfit_desc,
            "image_path": img_path,
            "comfort_feedback": None,
            "time_back": None,
        }
        data["entries"].append(entry)
        _save_data(data)

        # Build spoken response
        recommendation = _get_recommendation(data["entries"], weather["current"])
        num_rated = sum(1 for e in data["entries"] if e.get("comfort_feedback"))

        if recommendation:
            _speak(mini, recommendation)
        elif num_rated < 3:
            remaining = 3 - num_rated
            _speak(
                mini,
                f"It's {temp_str} out there. "
                f"I need {remaining} more check-in{'s' if remaining > 1 else ''} "
                "before I can start giving coat advice. Have a great day!",
            )
        else:
            msg = f"It's {temp_str} out there."
            if will_drop:
                msg += f" It'll drop to {weather['min']:.0f}° later, so keep that in mind."
            msg += " You seem comfortable at this temperature — enjoy your day!"
            _speak(mini, msg)

        _antennas_happy(mini)

    # ── returning handler ──────────────────────────────────────────────────────
    def _handle_returning(
        self, mini: ReachyMini, stop_event: threading.Event
    ) -> None:
        data = _load_data()
        today = datetime.now().strftime("%Y-%m-%d")

        # Find today's open entry (no feedback yet)
        open_entry = next(
            (
                e for e in reversed(data["entries"])
                if e["date"] == today and e["comfort_feedback"] is None
            ),
            None,
        )

        if open_entry is None:
            _speak(
                mini,
                "Welcome back! I don't have a record of you heading out today. "
                "Press my left antenna next time before you leave!",
            )
            return

        _speak(
            mini,
            "Welcome back! How did you feel out there? "
            "Press my left antenna if you were cold, "
            "right if you were too warm, "
            "or just wait if you were just right.",
        )

        result = _wait_for_antenna(mini, stop_event, timeout=FEEDBACK_TIMEOUT)
        feedback = {"left": "cold", "right": "warm", "timeout": "just right"}[result]

        # Save feedback
        for e in data["entries"]:
            if e["id"] == open_entry["id"]:
                e["comfort_feedback"] = feedback
                e["time_back"] = datetime.now().strftime("%H:%M")
                break
        _save_data(data)

        responses = {
            "cold":       "Got it — you were cold! I'll keep that in mind next time.",
            "warm":       "Noted — you were too warm. I'll remember that.",
            "just right": "Perfect! Sounds like you nailed the outfit today.",
        }
        _speak(mini, responses[feedback])
        _antennas_happy(mini)


# ── entry point ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = CoatCheck()
    try:
        app.wrapped_run()
    except KeyboardInterrupt:
        app.stop()
