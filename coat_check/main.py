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
import re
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

DATA_DIR      = Path(__file__).parent / "data"
IMAGES_DIR    = DATA_DIR / "outfit_images"
DATA_FILE     = DATA_DIR / "log.json"
DEFAULT_PROFILE = "default"          # key used when no named profile is active


# ── data helpers ───────────────────────────────────────────────────────────────
def _load_data() -> dict:
    if DATA_FILE.exists():
        data = json.loads(DATA_FILE.read_text())
        # Migration: old format stored entries as a flat list
        if isinstance(data.get("entries"), list):
            data["entries"] = {DEFAULT_PROFILE: data["entries"]}
        data.setdefault("settings", {}).setdefault("profiles", [])
        data["settings"].setdefault("temperature_unit", "celsius")
        data["settings"].setdefault("profile_settings", {})
        data.setdefault("entries", {DEFAULT_PROFILE: []})
        return data
    return {
        "settings": {
            "city": "", "latitude": 48.8566, "longitude": 2.3522,
            "profiles": [], "temperature_unit": "celsius",
            "profile_settings": {},
        },
        "entries": {DEFAULT_PROFILE: []},
    }


def _save_data(data: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DATA_FILE.write_text(json.dumps(data, indent=2))


def _get_entries(data: dict, profile: str) -> list[dict]:
    """Return (and auto-create) the entry list for a given profile key."""
    key = _normalise_profile(profile)
    return data["entries"].setdefault(key, [])


def _get_profile_unit(data: dict, profile: str) -> str:
    """Return the temperature unit for a profile, falling back to the global setting."""
    key = _normalise_profile(profile)
    return (
        data["settings"]
        .get("profile_settings", {})
        .get(key, {})
        .get("temperature_unit", data["settings"].get("temperature_unit", "celsius"))
    )


# ── profile helpers ─────────────────────────────────────────────────────────────
def _normalise_profile(name: str) -> str:
    """Lowercase + strip — used as the dict key for a profile."""
    return name.lower().strip()


def _match_profile(spoken: str, profiles: list[str]) -> Optional[str]:
    """
    Return the matching profile display name for a spoken word, or None.
    Tries exact match, then substring, then fuzzy (handles STT mishearings
    like 'Cara' for 'Kara').
    """
    import difflib
    s = _normalise_profile(spoken)
    normalised = [_normalise_profile(p) for p in profiles]

    # Exact match
    for p, pn in zip(profiles, normalised):
        if pn == s:
            return p
    # Substring
    for p, pn in zip(profiles, normalised):
        if s in pn or pn in s:
            return p
    # Fuzzy (similarity ≥ 0.75)
    matches = difflib.get_close_matches(s, normalised, n=1, cutoff=0.75)
    if matches:
        return profiles[normalised.index(matches[0])]
    return None


def _extract_name_and_command(
    text: str, profiles: list[str]
) -> tuple[Optional[str], str]:
    """
    Parse the text that follows 'coat check' for an optional profile name
    and an optional command.

    Examples
    --------
    "it's Kara, is this warm enough?" → ("Kara", "is this warm enough?")
    "for Alex"                         → ("Alex", "")
    "what's the temperature?"          → (None,   "what's the temperature?")
    """
    text_lower = text.lower()

    # ── Pass 1: exact phrase patterns ─────────────────────────────────────────
    for profile in profiles:
        name_l = _normalise_profile(profile)
        for pattern in (
            f"it's {name_l}", f"its {name_l}",
            f"for {name_l}", f"i'm {name_l}", f"im {name_l}",
            f"this is {name_l}", f"{name_l} here",
            name_l,                              # bare name as last resort
        ):
            if pattern in text_lower:
                remaining = text_lower.replace(pattern, "", 1).strip().lstrip(",. ")
                return profile, remaining

    # ── Pass 2: fuzzy word-level match (handles STT mishearings e.g. Cara→Kara)
    words = text_lower.split()
    for i, word in enumerate(words):
        matched = _match_profile(word, profiles)
        if matched:
            remaining = " ".join(words[i + 1:]).strip().lstrip(",. ")
            logger.info("Fuzzy name match: '%s' → '%s'", word, matched)
            return matched, remaining

    return None, text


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


def _get_weather(lat: float, lon: float, unit: str = "celsius") -> dict:
    """Return current temp + today's min/max from Open-Meteo (no API key needed)."""
    unit_param = "fahrenheit" if unit == "fahrenheit" else "celsius"
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        "&current=temperature_2m"
        "&daily=temperature_2m_max,temperature_2m_min"
        f"&temperature_unit={unit_param}"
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
            # No --data-format flag: let `say` use its default AIFF encoding.
            # Specifying LEI16 causes a non-zero exit in some macOS subprocess
            # environments (e.g. when launched from the Reachy daemon).
            subprocess.run(
                ["say", "-o", tmpfile, text],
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

        # Resample to match the SDK's actual output device sample rate.
        # (Falls back to 16 kHz if the audio backend isn't initialised.)
        try:
            target_sr = int(mini.media.audio.get_output_audio_samplerate())
        except Exception:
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
    """
    Local outfit description using BLIP image captioning.

    Using BLIP (Salesforce/blip-image-captioning-base) rather than SmolVLM2
    because SmolVLM2 requires transformers>=5.x which in turn requires
    torch>=2.4. BLIP works with torch 2.2 and transformers 4.x and is a
    ~900 MB one-time download.

    Upgrade path: once on hardware with torch>=2.4, swap MODEL_ID back to
    HuggingFaceTB/SmolVLM2-256M-Instruct and restore the chat-template
    inference path below.
    """

    MODEL_ID = "Salesforce/blip-image-captioning-base"
    # Conditional prompt — BLIP continues this sentence from the image
    PROMPT = "a photo of a person wearing"

    def __init__(self) -> None:
        from transformers import BlipForConditionalGeneration, BlipProcessor
        import torch

        logger.info("Loading BLIP (%s) — first run downloads ~900 MB…", self.MODEL_ID)
        self._torch = torch
        self.processor = BlipProcessor.from_pretrained(self.MODEL_ID)
        self.model = BlipForConditionalGeneration.from_pretrained(
            self.MODEL_ID,
            torch_dtype=torch.float32,
        )
        self.model.eval()
        logger.info("BLIP ready.")

    def analyze(self, frame: np.ndarray) -> str:
        pil_image = Image.fromarray(frame)
        inputs = self.processor(pil_image, self.PROMPT, return_tensors="pt")
        with self._torch.no_grad():
            output = self.model.generate(**inputs, max_new_tokens=60)
        return self.processor.decode(output[0], skip_special_tokens=True)


# ── recommendation engine ──────────────────────────────────────────────────────
def _score_outfit_warmth(description: str) -> int:
    """
    Score how warm-looking an outfit description sounds, from 1 (very light)
    to 5 (heavy coat).  Parses BLIP-generated captions for clothing keywords,
    checking from warmest to coolest so the first match wins.

    Returns 3 (neutral) when no clear signal is found.

    Scale:
        5 — heavy outerwear (parka, puffer, winter coat …)
        4 — jacket / blazer / fleece
        3 — sweater / hoodie / cardigan / long-sleeve  [default]
        2 — shirt / blouse / polo
        1 — tank top / sleeveless
    """
    desc = description.lower()

    if any(w in desc for w in (
        "parka", "puffer", "down jacket", "overcoat",
        "heavy coat", "winter coat", "winter jacket", "trench coat",
    )):
        return 5

    if any(w in desc for w in (
        "coat", "jacket", "blazer", "fur", "fleece",
        "wool sweater", "thick sweater",
    )):
        return 4

    if any(w in desc for w in (
        "sweater", "pullover", "sweatshirt", "hoodie",
        "cardigan", "jumper", "long sleeve", "long-sleeve",
    )):
        return 3

    if any(w in desc for w in ("shirt", "blouse", "polo", "tee")):
        return 2

    if any(w in desc for w in ("tank", "sleeveless", "vest", "singlet")):
        return 1

    return 3  # neutral default when no clear signal


def _get_recommendation(
    entries: list[dict],
    current_temp: float,
    current_warmth: int = 3,
) -> Optional[str]:
    """
    Look at past check-ins near today's temperature and give coat advice.

    Priority 1 — similar temp AND similar outfit warmth (±1 score):
        Returns outfit-specific phrasing ("last time you wore something like this…").
    Priority 2 — similar temp but different outfit warmth (or mixed Priority-1 result):
        Returns generic temperature-based advice.

    Needs at least 3 rated entries before making any suggestion.
    """
    rated = [e for e in entries if e.get("comfort_feedback") not in (None, "just right")]
    if len(rated) < 3:
        return None

    # Entries within ±3 °C of today
    near_temp = [e for e in rated if abs(e["temperature_out"] - current_temp) <= 3]
    if not near_temp:
        return None

    temp_label = f"{current_temp:.0f}°"

    # ── Priority 1: similar outfit warmth (within ±1 score) ───────────────────
    similar_outfit = [
        e for e in near_temp
        if abs(e.get("outfit_warmth_score", 3) - current_warmth) <= 1
    ]
    if similar_outfit:
        cold_frac = sum(1 for e in similar_outfit if e["comfort_feedback"] == "cold") / len(similar_outfit)
        warm_frac = sum(1 for e in similar_outfit if e["comfort_feedback"] == "warm") / len(similar_outfit)
        if cold_frac >= 0.6:
            return (
                f"Last time you wore something like this at {temp_label}, you were cold. "
                "You might want an extra layer today."
            )
        if warm_frac >= 0.6:
            return (
                f"In a similar outfit at {temp_label} before, you felt too warm. "
                "You probably don't need a heavy coat."
            )

    # ── Priority 2: temperature-based fallback ─────────────────────────────────
    cold_frac = sum(1 for e in near_temp if e["comfort_feedback"] == "cold") / len(near_temp)
    warm_frac = sum(1 for e in near_temp if e["comfort_feedback"] == "warm") / len(near_temp)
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


# ── voice commands ─────────────────────────────────────────────────────────────
WAKE_PHRASE = "coat check"

def _handle_voice_command(
    mini: ReachyMini,
    text: str,
    analyzer: OutfitAnalyzer,
    profile: str = DEFAULT_PROFILE,
) -> None:
    """
    Dispatch a recognised voice command to the right handler.

    Supported intents (keyword-matched):
      outfit   — "warm enough", "cold", "will I be", "do I need a coat" …
      weather  — "temperature", "how cold", "outside", "degrees" …
      history  — "yesterday", "last time", "what did I wear" …
    """
    data = _load_data()
    s = data["settings"]

    # ── intent: outfit assessment ──────────────────────────────────────────────
    outfit_kw = (
        "warm enough", "cold", "warm", "outfit", "what should i wear",
        "do i need", "will i be", "is this",
    )
    if any(kw in text for kw in outfit_kw):
        _speak(mini, "Let me take a look.")
        try:
            frame = mini.media.get_frame()
        except Exception as e:
            logger.warning("Camera unavailable in voice handler: %s", e)
            _speak(mini, "I can't see you right now — the camera isn't available.")
            return

        done = threading.Event()
        think = threading.Thread(
            target=_antennas_thinking, args=(mini, done), daemon=True
        )
        think.start()
        outfit_desc = analyzer.analyze(frame)
        done.set()
        think.join()

        warmth = _score_outfit_warmth(outfit_desc)
        try:
            weather = _get_weather(s["latitude"], s["longitude"], _get_profile_unit(data, profile))
            temp, unit = weather["current"], weather["unit"]
        except Exception as e:
            logger.warning("Weather failed in voice handler: %s", e)
            _speak(mini, "I can see your outfit but couldn't fetch the weather.")
            return

        entries = _get_entries(data, profile)
        rec = _get_recommendation(entries, temp, warmth)
        if rec:
            _speak(mini, rec)
        else:
            labels = {1: "very light", 2: "light", 3: "mid-weight", 4: "warm", 5: "heavy"}
            _speak(
                mini,
                f"I can see you're wearing something {labels[warmth]}. "
                f"It's {temp:.0f}°{unit} right now. "
                "I'll have more specific advice once I've seen a few more check-ins.",
            )
        return

    # ── intent: temperature / weather query ────────────────────────────────────
    weather_kw = (
        "temperature", "weather", "how cold", "how warm",
        "degrees", "outside", "what's it like",
    )
    if any(kw in text for kw in weather_kw):
        try:
            weather = _get_weather(s["latitude"], s["longitude"], _get_profile_unit(data, profile))
            _speak(
                mini,
                f"It's {weather['current']:.0f}°{weather['unit']} right now, "
                f"with a high of {weather['max']:.0f}° "
                f"and a low of {weather['min']:.0f}° today.",
            )
        except Exception as e:
            logger.warning("Weather failed in voice handler: %s", e)
            _speak(mini, "I couldn't reach the weather service right now.")
        return

    # ── intent: outfit history ─────────────────────────────────────────────────
    history_kw = (
        "yesterday", "last time", "what did i wear",
        "what was i wearing", "last outfit", "wore",
    )
    if any(kw in text for kw in history_kw):
        entries = _get_entries(data, profile)
        rated = [e for e in reversed(entries) if e.get("comfort_feedback")]
        if not rated:
            _speak(
                mini,
                "I don't have any completed check-ins yet. "
                "Press my left antenna next time you head out, "
                "and my right antenna when you're back.",
            )
            return
        last = rated[0]
        _speak(
            mini,
            f"Last time on {last['date']}, you were wearing "
            f"{last.get('outfit_description', 'your outfit')} "
            f"in {last['temperature_out']:.0f}° weather, "
            f"and you felt {last['comfort_feedback']}.",
        )
        return

    # ── fallback ───────────────────────────────────────────────────────────────
    _speak(
        mini,
        "I heard coat check, but I'm not sure what you're asking. "
        "Try: 'coat check, is this warm enough?' "
        "or 'coat check, what's the temperature?'",
    )


def _listen_loop(
    mini: ReachyMini,
    stop_event: threading.Event,
    analyzer: OutfitAnalyzer,
    active_profile: list,          # mutable single-element list: [profile_name]
) -> None:
    """
    Always-on voice listener — runs in a daemon background thread.

    Captures audio with sounddevice, detects speech via energy threshold,
    transcribes each utterance with Google Speech (free, no API key, needs
    internet), and dispatches to _handle_voice_command() when the wake
    phrase 'coat check' is heard.

    Degrades gracefully: if sounddevice or SpeechRecognition are missing,
    or the microphone can't be opened, voice simply stays disabled and the
    rest of the app runs normally.
    """
    try:
        import queue as q
        import sounddevice as sd
        import speech_recognition as sr
    except Exception as e:
        logger.warning("Voice listener disabled — could not load dependencies: %s", e)
        return

    SAMPLE_RATE   = 16_000
    CHUNK         = int(SAMPLE_RATE * 0.1)   # 100 ms blocks
    ENERGY_THRESH = 400                       # RMS silence threshold (tune if needed)
    SILENCE_END   = int(1.5 / 0.1)           # silence chunks that end an utterance
    MAX_CHUNKS    = int(8.0  / 0.1)          # hard cap on utterance length
    PREBUFFER     = 8                         # pre-roll chunks to include

    recognizer = sr.Recognizer()
    audio_q: q.Queue = q.Queue()

    def _on_audio(indata, frames, time_info, status):
        audio_q.put(indata.copy())

    try:
        stream = sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="int16",
            blocksize=CHUNK, callback=_on_audio,
        )
    except Exception as e:
        logger.warning("Voice listener could not open microphone: %s", e)
        return

    logger.info("Voice: listening for wake phrase '%s'", WAKE_PHRASE)

    def _transcribe(chunks) -> Optional[str]:
        raw = np.concatenate(chunks, axis=0).tobytes()
        audio_data = sr.AudioData(raw, SAMPLE_RATE, 2)
        try:
            return recognizer.recognize_google(audio_data).lower()
        except sr.UnknownValueError:
            return None
        except Exception as e:
            logger.debug("STT error: %s", e)
            return None

    with stream:
        pre_buffer: list = []

        while not stop_event.is_set():
            try:
                chunk = audio_q.get(timeout=0.2)
            except q.Empty:
                continue

            rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))

            if rms < ENERGY_THRESH:
                pre_buffer.append(chunk)
                if len(pre_buffer) > PREBUFFER:
                    pre_buffer.pop(0)
                continue

            # ── speech detected: collect utterance ────────────────────────────
            utterance = list(pre_buffer)
            utterance.append(chunk)
            silence_count = 0
            pre_buffer.clear()

            while not stop_event.is_set() and len(utterance) < MAX_CHUNKS:
                try:
                    chunk = audio_q.get(timeout=0.2)
                except q.Empty:
                    break
                utterance.append(chunk)
                rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
                silence_count = silence_count + 1 if rms < ENERGY_THRESH else 0
                if silence_count >= SILENCE_END:
                    break

            text = _transcribe(utterance)
            if not text or WAKE_PHRASE not in text:
                continue

            logger.info("Wake phrase detected in: '%s'", text)

            after = text.split(WAKE_PHRASE, 1)[-1].strip().lstrip(",. ")

            def _resolve(raw: str) -> None:
                """Identify speaker if named, then dispatch any command."""
                profiles = _load_data()["settings"].get("profiles", [])
                name, command = _extract_name_and_command(raw, profiles)

                if name:
                    active_profile[0] = name
                    logger.info("Active profile → '%s'", name)
                    if command:
                        _speak(mini, f"Hi {name}! On it.")
                        _handle_voice_command(mini, command, analyzer, profile=name)
                    else:
                        _speak(mini, f"Hi {name}! I'll remember that's you.")
                elif command:
                    _speak(mini, "On it.")
                    _handle_voice_command(mini, command, analyzer,
                                         profile=active_profile[0])
                else:
                    _speak(mini, "Yes?")

            if after:
                _resolve(after)
                continue

            # No inline text — say "Yes?" then wait for follow-up
            _speak(mini, "Yes?")

            cmd_chunks: list = []
            silence_count = 0
            cmd_max = int(6.0 / 0.1)

            while not stop_event.is_set() and len(cmd_chunks) < cmd_max:
                try:
                    chunk = audio_q.get(timeout=0.2)
                except q.Empty:
                    break
                cmd_chunks.append(chunk)
                rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
                silence_count = silence_count + 1 if rms < ENERGY_THRESH else 0
                if silence_count >= SILENCE_END and len(cmd_chunks) > PREBUFFER:
                    break

            if cmd_chunks:
                command = _transcribe(cmd_chunks)
                if command:
                    logger.info("Voice follow-up: '%s'", command)
                    _resolve(command)
                else:
                    _speak(mini, "Sorry, I didn't catch that.")


# ── main app ───────────────────────────────────────────────────────────────────
class CoatCheck(ReachyMiniApp):
    custom_app_url: str | None = "http://0.0.0.0:8042"
    request_media_backend: str | None = None

    def __init__(self) -> None:
        # Auto-select media backend before the SDK reads request_media_backend.
        # In sim mode the camera UDP stream doesn't exist, so "default" crashes.
        # "default_no_video" gives us the audio backend (TTS) but skips the camera.
        # On a real robot the camera is always available, so we use "default".
        try:
            r = requests.get("http://127.0.0.1:8000/api/daemon/status", timeout=1)
            sim = r.json().get("simulation_enabled", False)
        except Exception:
            sim = False
        self.request_media_backend = "default_no_video" if sim else "default"
        logger.info("Media backend selected: %s (sim=%s)", self.request_media_backend, sim)
        super().__init__()

    # ── run ────────────────────────────────────────────────────────────────────
    def run(self, reachy_mini: ReachyMini, stop_event: threading.Event) -> None:
        mini = reachy_mini
        try:
            mini.media.start_playing()
        except Exception as e:
            logger.warning("Media backend unavailable (sim mode?): %s", e)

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

        # ── profile API ────────────────────────────────────────────────────────
        class UnitUpdate(BaseModel):
            unit: str   # "celsius" or "fahrenheit"
        class ProfileBody(BaseModel):
            name: str

        @self.settings_app.get("/settings/profiles")
        def get_profiles():
            data = _load_data()
            profiles = data["settings"].get("profiles", [])
            ps = data["settings"].get("profile_settings", {})
            global_unit = data["settings"].get("temperature_unit", "celsius")
            return [
                {
                    "name": p,
                    "temperature_unit": ps.get(_normalise_profile(p), {}).get(
                        "temperature_unit", global_unit
                    ),
                }
                for p in profiles
            ]

        @self.settings_app.post("/settings/profiles/{name}/unit")
        def set_profile_unit(name: str, body: UnitUpdate):
            if body.unit not in ("celsius", "fahrenheit"):
                return {"ok": False, "error": "Must be 'celsius' or 'fahrenheit'"}
            data = _load_data()
            key = _normalise_profile(name)
            data["settings"].setdefault("profile_settings", {}).setdefault(key, {})
            data["settings"]["profile_settings"][key]["temperature_unit"] = body.unit
            _save_data(data)
            return {"ok": True}

        @self.settings_app.post("/settings/profiles")
        def add_profile(body: ProfileBody):
            data = _load_data()
            profiles = data["settings"].setdefault("profiles", [])
            if not any(_normalise_profile(p) == _normalise_profile(body.name)
                       for p in profiles):
                profiles.append(body.name)
                _get_entries(data, body.name)   # initialise empty entry list
                _save_data(data)
            return {"ok": True, "profiles": profiles}

        @self.settings_app.delete("/settings/profiles/{name}")
        def remove_profile(name: str):
            data = _load_data()
            profiles = data["settings"].get("profiles", [])
            data["settings"]["profiles"] = [
                p for p in profiles
                if _normalise_profile(p) != _normalise_profile(name)
            ]
            _save_data(data)
            return {"ok": True, "profiles": data["settings"]["profiles"]}

        @self.settings_app.get("/history")
        def get_history():
            data = _load_data()
            profiles = data["settings"].get("profiles", [])
            all_entries = []
            for key, entries in data.get("entries", {}).items():
                # Resolve display name for this key
                display = next(
                    (p for p in profiles if _normalise_profile(p) == key),
                    None,
                )
                for e in entries:
                    row = dict(e)
                    if display:
                        row["profile"] = display
                    all_entries.append(row)
            all_entries.sort(
                key=lambda e: (e.get("date", ""), e.get("time_out", "")),
                reverse=True,
            )
            return all_entries[:20]

        # ── boot ──────────────────────────────────────────────────────────────
        # Centre antennas
        mini.goto_target(antennas=np.deg2rad([0, 0]), duration=0.5)

        _speak(mini, "Coat Check is loading its vision model. This may take a moment.")
        analyzer = OutfitAnalyzer()
        _speak(
            mini,
            "Ready! Press my left antenna when you're heading out, "
            "or my right antenna when you get home. "
            "You can also say 'coat check' any time to ask me a question.",
        )

        # Shared mutable state: which profile is currently active.
        # Written by the voice thread when a name is heard; read by both loops.
        active_profile: list = [DEFAULT_PROFILE]

        # ── voice listener (always-on, background thread) ──────────────────────
        voice_thread = threading.Thread(
            target=_listen_loop,
            args=(mini, stop_event, analyzer, active_profile),
            daemon=True,
        )
        voice_thread.start()

        # ── main loop ─────────────────────────────────────────────────────────
        last_trigger = 0.0

        while not stop_event.is_set():
            pressed = _check_antenna(mini)

            if pressed and (time.time() - last_trigger) > DEBOUNCE_SECONDS:
                last_trigger = time.time()

                # If multiple profiles exist and no one has identified yet,
                # prompt them to say their name before proceeding.
                profiles = _load_data()["settings"].get("profiles", [])
                if len(profiles) > 1 and active_profile[0] == DEFAULT_PROFILE:
                    names = " or ".join(f"'{p}'" for p in profiles)
                    _speak(
                        mini,
                        f"Who's heading out? Say 'coat check, it's {profiles[0]}' "
                        f"so I can use the right history.",
                    )
                    time.sleep(0.1)
                    continue

                if pressed == "left":
                    self._handle_going_out(mini, stop_event, analyzer, active_profile)
                else:
                    self._handle_returning(mini, stop_event, active_profile)

            time.sleep(0.1)

        try:
            mini.media.stop_playing()
        except Exception as e:
            logger.warning("Media stop failed: %s", e)

    # ── going-out handler ──────────────────────────────────────────────────────
    def _handle_going_out(
        self,
        mini: ReachyMini,
        stop_event: threading.Event,
        analyzer: OutfitAnalyzer,
        active_profile: list,
    ) -> None:
        data = _load_data()
        s = data["settings"]
        profile = active_profile[0]

        _speak(mini, "Let me take a look at your outfit!")

        # Capture photo
        try:
            frame = mini.media.get_frame()
        except Exception as e:
            logger.warning("Camera unavailable in going-out handler: %s", e)
            _speak(mini, "I can't see you right now — the camera isn't available in this mode.")
            return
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

        # Score how warm the outfit looks (1 = very light, 5 = heavy coat)
        warmth_score = _score_outfit_warmth(outfit_desc)
        logger.info("Outfit warmth score: %d/5", warmth_score)

        # Fetch weather
        try:
            weather = _get_weather(s["latitude"], s["longitude"], _get_profile_unit(data, profile))
            temp_str = f"{weather['current']:.0f}°{weather['unit']}"
            will_drop = weather["min"] < weather["current"] - 3
        except Exception as e:
            logger.warning("Weather fetch failed: %s", e)
            weather = {"current": 15.0, "min": 10.0, "unit": "C"}
            temp_str = "unknown temperature"
            will_drop = False

        # Log entry into this profile's history
        entries = _get_entries(data, profile)
        entry = {
            "id": ts,
            "date": datetime.now().strftime("%Y-%m-%d"),
            "time_out": datetime.now().strftime("%H:%M"),
            "temperature_out": weather["current"],
            "outfit_description": outfit_desc,
            "outfit_warmth_score": warmth_score,
            "image_path": img_path,
            "comfort_feedback": None,
            "time_back": None,
        }
        entries.append(entry)
        _save_data(data)

        # Build spoken response
        recommendation = _get_recommendation(entries, weather["current"], warmth_score)
        num_rated = sum(1 for e in entries if e.get("comfort_feedback"))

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
        self,
        mini: ReachyMini,
        stop_event: threading.Event,
        active_profile: list,
    ) -> None:
        data = _load_data()
        profile = active_profile[0]
        entries = _get_entries(data, profile)
        today = datetime.now().strftime("%Y-%m-%d")

        # Find today's open entry (no feedback yet)
        open_entry = next(
            (
                e for e in reversed(entries)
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
        for e in entries:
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
