---
title: Coat Check
emoji: 🧥
colorFrom: blue
colorTo: indigo
sdk: static
pinned: false
short_description: Reachy learns your personal weather comfort zone and tells you whether you need a coat. Built reachyless — feedback welcome!
tags:
 - reachy_mini
 - reachy_mini_python_app
---

# 🧥 Coat Check

Reachy watches what you wear each day, logs the temperature, and asks how you felt when you got home. Over time it learns *your* comfort zone — not a generic one — and starts telling you whether you need a coat before you head out.

---

## 💬 Feedback wanted — please try it and tell us what happened

> **This app was built and tested in simulation only.** We'd genuinely love to hear from anyone who runs it on a real Reachy Mini.
>
> Drop a note in the **Community tab** or open a GitHub issue with:
> - Which Reachy Mini you have (Lite or Wireless)
> - What worked, what didn't, and anything surprising
> - Any suggestions — big or small
>
> This is an early version. Your experience on real hardware is exactly what's needed to make it better. **All feedback is welcome and appreciated.**
>
> 👉 [GitHub Issues](https://github.com/goldfishandswedishfish/reachy-coat-check/issues)

---

## How it works

| Antenna | What it does |
|---|---|
| **Left** | You're heading out — Reachy photographs your outfit and notes the temperature |
| **Right** | You're back — Reachy asks if you were cold, warm, or just right |

After a few check-ins, Reachy will start giving personalised coat advice based on your own history. The recommendation is entirely local — no cloud, no account.

### Voice commands

Say **"coat check"** at any time to interact with Reachy:

| What you say | What happens |
|---|---|
| `coat check, it's [name]` | Identifies yourself so Reachy uses your history |
| `coat check, is this warm enough?` | Reachy looks at your outfit and gives advice |
| `coat check, what's the temperature?` | Reachy reads the current weather |
| `coat check, what did I wear last time?` | Reachy recalls your last check-in |

### Multiple people

Each person in the household gets their own outfit history. Add names in the settings page and Reachy will track everyone separately. Each profile has its own °C / °F preference too.

---

## Setup

1. Install from the Reachy Mini dashboard
2. Tap the gear icon to open settings (`http://reachy-mini.local:8042`)
3. Type your city and save
4. Add your name (and anyone else's) in the **Who's using Coat Check?** section

**First run note:** Coat Check uses [BLIP](https://huggingface.co/Salesforce/blip-image-captioning-base) to analyse outfit photos locally. The model (~900 MB) downloads automatically on first start. Reachy will say "loading" for a minute or two — this is normal and only happens once.

## Your first few days

Once you're set up, here's the daily rhythm:

**Heading out** — press the left antenna. Reachy will photograph your outfit and check the temperature. If you have multiple profiles, say `coat check, it's [your name]` first so Reachy logs it against the right person.

**Getting home** — press the right antenna. Reachy will ask how you felt: press left for cold, right for too warm, or just wait if you were comfortable.

**After 3 check-ins**, Reachy has enough to start making personalised suggestions. The more you use it, the more accurate it gets — it learns your specific comfort zone at specific temperatures, not a generic average.

---

## What it needs

- No API keys
- No account
- Weather via [Open-Meteo](https://open-meteo.com/) (free, no sign-up)
- Vision via [BLIP](https://huggingface.co/Salesforce/blip-image-captioning-base) (runs on-device)
- Speech via system TTS (`espeak` on Linux — `sudo apt install espeak` if missing)

---

## Credits

Built with the [Reachy Mini SDK](https://huggingface.co/docs/reachy_mini) by Pollen Robotics.
