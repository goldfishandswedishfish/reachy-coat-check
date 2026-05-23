"""
coat_check demo — simulated week of check-ins
─────────────────────────────────────────────
Shows exactly what Reachy would say at each stage as your history builds up.
No daemon, no model, no robot needed — pure logic.

Run from the reachy/ directory:
  python coat_check/demo.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from coat_check.main import _get_recommendation, _score_outfit_warmth

RESET  = "\033[0m"
BOLD   = "\033[1m"
DIM    = "\033[2m"
GREEN  = "\033[32m"
YELLOW = "\033[33m"
CYAN   = "\033[36m"
ORANGE = "\033[33m"
GREY   = "\033[90m"


def show_day(day, outfit_desc, temp, feedback, history):
    warmth = _score_outfit_warmth(outfit_desc)
    warmth_bar = "█" * warmth + "░" * (5 - warmth)

    print(f"\n{'─'*58}")
    print(f"  {BOLD}Day {day}{RESET}  {temp:.0f}°C  │  {outfit_desc}")
    print(f"  {GREY}Warmth {warmth}/5  [{warmth_bar}]{RESET}")
    print()

    # What Reachy says when you leave
    rec = _get_recommendation(history, temp, warmth)
    rated_count = sum(1 for e in history if e.get("comfort_feedback"))

    if rec:
        print(f"  🤖  {CYAN}{rec}{RESET}")
    elif rated_count < 3:
        remaining = 3 - rated_count
        print(f"  🤖  {DIM}It's {temp:.0f}° out there. I need {remaining} more "
              f"check-in{'s' if remaining != 1 else ''} before I can give coat advice. "
              f"Have a great day!{RESET}")
    else:
        print(f"  🤖  {DIM}It's {temp:.0f}° out there. You seem comfortable at this "
              f"temperature — enjoy your day!{RESET}")

    # Log the entry
    entry = {
        "temperature_out": temp,
        "outfit_description": outfit_desc,
        "outfit_warmth_score": warmth,
        "comfort_feedback": None,
    }
    history.append(entry)

    # Return home
    print()
    feedback_label = {
        "cold":       f"  🥶  You get home: {YELLOW}felt cold{RESET}",
        "warm":       f"  🥵  You get home: {ORANGE}felt too warm{RESET}",
        "just right": f"  😊  You get home: {GREEN}just right{RESET}",
    }[feedback]
    print(feedback_label)
    entry["comfort_feedback"] = feedback

    return history


print(f"\n{BOLD}{'═'*58}")
print(f"  🧥  Coat Check — one week in Toronto")
print(f"{'═'*58}{RESET}")
print(f"\n  {DIM}Reachy learns your comfort zone over time.")
print(f"  Watch the advice evolve as your history builds.{RESET}")

history = []

# ── Week 1: you run cold ───────────────────────────────────────────────────────
history = show_day(1,  "a person wearing a t-shirt",              8.0,  "cold",  history)
history = show_day(2,  "a person wearing a hoodie",               7.0,  "cold",  history)
history = show_day(3,  "a person wearing a t-shirt and jeans",    9.0,  "cold",  history)

print(f"\n  {BOLD}── 3 check-ins logged — advice unlocked ─────────────{RESET}")

history = show_day(4,  "a person wearing a t-shirt",              8.0,  "cold",  history)
history = show_day(5,  "a person wearing a jacket",               8.0,  "warm",  history)
history = show_day(6,  "a person wearing a t-shirt",             22.0, "just right", history)
history = show_day(7,  "a person wearing a heavy winter coat",    8.0,  "warm",  history)

print(f"\n{'═'*58}")
print(f"\n  {BOLD}Key things to notice:{RESET}")
print(f"  {CYAN}•{RESET} Days 1–3: Reachy counts down to 3 check-ins")
print(f"  {CYAN}•{RESET} Day 4: similar outfit + similar temp → outfit-specific advice")
print(f"  {CYAN}•{RESET} Day 5: jacket (score 4) — hoodie from Day 2 is score 3 (within ±1) → still outfit-specific")
print(f"  {CYAN}•{RESET} Day 6: 22° is too far from 8° history → no relevant data, no advice")
print(f"  {CYAN}•{RESET} Day 7: heavy coat at 8° — outfit warmth way higher than past cold days → generic")
print()
