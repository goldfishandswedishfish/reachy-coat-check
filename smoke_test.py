"""
coat_check smoke test — BLIP model + outfit warmth scoring
──────────────────────────────────────────────────────────
Verifies that:
  1. BLIP loads and runs inference without crashing
  2. _score_outfit_warmth() maps descriptions to sensible scores
  3. _get_recommendation() uses outfit context correctly

Usage:
  # With a dummy image (confirms model loads; description will be generic):
  python smoke_test.py

  # With your own photo — try pointing at a photo of someone in a coat:
  python smoke_test.py /path/to/photo.jpg
"""

import sys
import time
from pathlib import Path

# Make coat_check importable without installing it
sys.path.insert(0, str(Path(__file__).parent))

from coat_check.main import _get_recommendation, _score_outfit_warmth

RESET  = "\033[0m"
BOLD   = "\033[1m"
GREEN  = "\033[32m"
YELLOW = "\033[33m"
CYAN   = "\033[36m"
DIM    = "\033[2m"


# ── 1. Warmth scoring table ────────────────────────────────────────────────────

SCORE_EXAMPLES = [
    (1, "a person wearing a tank top and shorts"),
    (2, "a person wearing a blue t-shirt and jeans"),
    (3, "a person wearing a grey hoodie"),
    (4, "a person wearing a denim jacket"),
    (5, "a person wearing a heavy winter coat and scarf"),
]

print(f"\n{BOLD}── Outfit warmth scoring ─────────────────────────────{RESET}")
print(f"{'Score':<8} {'Keyword':<10} Description")
print(f"{'─'*60}")

labels = {1: "☀️  light", 2: "🌤  shirt ", 3: "🌥  mid   ", 4: "🌧  jacket", 5: "❄️  coat  "}
all_ok = True

for expected, desc in SCORE_EXAMPLES:
    got = _score_outfit_warmth(desc)
    status = "✓" if got == expected else f"✗ (expected {expected})"
    colour = GREEN if got == expected else YELLOW
    all_ok = all_ok and (got == expected)
    print(f"  {colour}{got}/5{RESET}  {labels[got]}  {DIM}{desc}{RESET}  {colour}{status}{RESET}")

print()

# Also show an ambiguous / no-keyword case
desc = "a person wearing something colourful"
score = _score_outfit_warmth(desc)
print(f"  {score}/5  🤷 default   {DIM}{desc}{RESET}  {DIM}(no keyword → 3){RESET}")


# ── 2. Recommendation engine ───────────────────────────────────────────────────

print(f"\n{BOLD}── Recommendation engine (simulated history) ─────────{RESET}")

def e(temp, feedback, warmth):
    return {"temperature_out": temp, "comfort_feedback": feedback, "outfit_warmth_score": warmth}

scenarios = [
    (
        "Fewer than 3 rated entries → no advice yet",
        [e(8.0, "cold", 2)],
        8.0, 2,
        None,
    ),
    (
        "Similar outfit, cold → outfit-specific warning",
        [e(8.0, "cold", 2)] * 3,
        8.0, 2,
        "Last time you wore something like this",
    ),
    (
        "Similar outfit, warm → outfit-specific reassurance",
        [e(15.0, "warm", 5)] * 3,
        15.0, 5,
        "similar outfit",
    ),
    (
        "Different outfit (wore coat, now in t-shirt) → generic temp warning",
        [e(8.0, "cold", 5)] * 3,
        8.0, 1,
        "usually felt cold",
    ),
    (
        "Mixed feedback at temp → no recommendation",
        [e(10.0, "cold", 3)] * 3 + [e(10.0, "warm", 3)] * 3,
        10.0, 3,
        None,
    ),
]

rec_ok = True
for label, entries, temp, warmth, expected_fragment in scenarios:
    result = _get_recommendation(entries, temp, warmth)

    if expected_fragment is None:
        passed = result is None
    else:
        passed = result is not None and expected_fragment.lower() in result.lower()

    rec_ok = rec_ok and passed
    icon = f"{GREEN}✓{RESET}" if passed else f"{YELLOW}✗{RESET}"
    print(f"\n  {icon} {BOLD}{label}{RESET}")
    if result:
        print(f"     {CYAN}Reachy: \"{result}\"{RESET}")
    else:
        print(f"     {DIM}(no recommendation yet){RESET}")


# ── 3. BLIP model load + inference ────────────────────────────────────────────

print(f"\n{BOLD}── BLIP model load + inference ───────────────────────{RESET}")

import numpy as np
from PIL import Image

# Use a supplied image, or fall back to a synthetic placeholder
if len(sys.argv) > 1:
    img_path = sys.argv[1]
    print(f"  Loading image: {img_path}")
    frame = np.array(Image.open(img_path).convert("RGB"))
else:
    print(f"  {DIM}No image path supplied — using a synthetic placeholder image.{RESET}")
    print(f"  {DIM}(Run `python smoke_test.py /path/to/photo.jpg` for a real caption){RESET}")
    # Simple gradient image — BLIP will return a generic description, which is fine;
    # we just want to confirm it loads and runs without crashing.
    h, w = 224, 224
    r = np.linspace(50, 200, w, dtype=np.uint8)
    g = np.linspace(80, 180, w, dtype=np.uint8)
    b = np.full(w, 120, dtype=np.uint8)
    frame = np.stack([r, g, b], axis=0)[np.newaxis].repeat(h, axis=0).squeeze()
    frame = np.stack([
        np.tile(r, (h, 1)),
        np.tile(g, (h, 1)),
        np.tile(b, (h, 1)),
    ], axis=2)

print(f"  Image shape: {frame.shape}  dtype: {frame.dtype}")
print(f"\n  Loading BLIP — this will download ~900 MB on first run…")

t0 = time.time()
from coat_check.main import OutfitAnalyzer
analyzer = OutfitAnalyzer()
load_time = time.time() - t0
print(f"  {GREEN}Model loaded in {load_time:.1f}s{RESET}")

print(f"\n  Running inference…")
t0 = time.time()
caption = analyzer.analyze(frame)
infer_time = time.time() - t0
print(f"  {GREEN}Inference done in {infer_time:.1f}s{RESET}")
print(f"\n  {BOLD}Caption:{RESET}  {CYAN}{caption}{RESET}")

warmth = _score_outfit_warmth(caption)
print(f"  {BOLD}Warmth score:{RESET} {warmth}/5  {labels.get(warmth, '')}")


# ── Summary ────────────────────────────────────────────────────────────────────

print(f"\n{BOLD}── Summary ───────────────────────────────────────────{RESET}")
print(f"  Scoring table   {'✓ all correct' if all_ok else '✗ mismatches found'}")
print(f"  Recommendation  {'✓ all passed'  if rec_ok else '✗ failures found'}")
print(f"  BLIP model      {GREEN}✓ loaded and ran{RESET}")
print()
