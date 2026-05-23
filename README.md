---
title: Coat Check
emoji: 🧥
colorFrom: blue
colorTo: indigo
sdk: static
pinned: false
short_description: Reachy learns your personal weather comfort zone and tells you whether you need a coat.
tags:
 - reachy_mini
 - reachy_mini_python_app
---

# 🧥 Coat Check

Reachy watches what you wear each day, logs the temperature, and asks how you felt when you got home. Over time it learns *your* comfort zone — not a generic one — and starts telling you whether you need a coat before you head out.

---

## How it works

| Antenna | What it does |
|---|---|
| **Left** | You're heading out — Reachy photographs your outfit and notes the temperature |
| **Right** | You're back — Reachy asks if you were cold, warm, or just right |

After a few check-ins, Reachy will start giving personalised coat advice based on your own history. The recommendation is entirely local — no cloud, no account.

## Setup

1. Install from the Reachy Mini dashboard
2. Tap the gear icon to open settings (`http://reachy-mini.local:8042`)
3. Type your city and save — that's it

**First run note:** Coat Check uses [BLIP](https://huggingface.co/Salesforce/blip-image-captioning-base) to analyse outfit photos locally. The model (~900 MB) downloads automatically on first start. Reachy will say "loading" for a minute or two — this is normal and only happens once.

## What it needs

- No API keys
- No account
- Weather via [Open-Meteo](https://open-meteo.com/) (free, no sign-up)
- Vision via [BLIP](https://huggingface.co/Salesforce/blip-image-captioning-base) (runs on-device)
- Speech via system TTS (`espeak` on Linux — install with `sudo apt install espeak` if missing)

---

## ⚠️ Untested on real hardware

This app was built without access to a physical Reachy Mini and tested only in simulation mode. It follows the SDK patterns from the official docs, but there may be rough edges on a real robot — especially around audio output, camera timing, and antenna sensitivity.

**If you try it, we'd love to hear how it goes.** Please open an issue or leave a comment in the Community tab with:
- Which version of Reachy Mini you have (Lite or Wireless)
- Anything that didn't work as expected
- Any suggestions

Your feedback is what turns a sim-tested app into a solid community tool.

## Credits

Built with the [Reachy Mini SDK](https://huggingface.co/docs/reachy_mini) by Pollen Robotics.
