/* coat_check settings page */

const cityInput  = document.getElementById("city-input");
const cityBtn    = document.getElementById("city-btn");
const cityStatus = document.getElementById("city-status");
const historyEl  = document.getElementById("history-list");

// ── load current settings on page open ────────────────────────────────────────
async function loadSettings() {
  try {
    const res  = await fetch("/settings");
    const data = await res.json();
    if (data.city) {
      cityInput.value = data.city;
      setStatus(cityStatus, `📍 Currently set to ${data.city}`, "success");
    }
  } catch {
    /* backend not yet up — silent */
  }
}

// ── save city ─────────────────────────────────────────────────────────────────
cityBtn.addEventListener("click", async () => {
  const city = cityInput.value.trim();
  if (!city) return;

  cityBtn.disabled   = true;
  cityBtn.textContent = "…";
  setStatus(cityStatus, "Looking up city…", "");

  try {
    const res  = await fetch("/settings/city", {
      method:  "POST",
      headers: { "Content-Type": "application/json" },
      body:    JSON.stringify({ city }),
    });
    const data = await res.json();

    if (data.ok) {
      setStatus(
        cityStatus,
        `✓ Saved — ${data.city} (${data.latitude.toFixed(2)}°, ${data.longitude.toFixed(2)}°)`,
        "success",
      );
    } else {
      setStatus(cityStatus, `✗ ${data.error}`, "error");
    }
  } catch {
    setStatus(cityStatus, "✗ Could not reach the app backend.", "error");
  }

  cityBtn.disabled   = false;
  cityBtn.textContent = "Save";
});

// ── load history ──────────────────────────────────────────────────────────────
async function loadHistory() {
  try {
    const res     = await fetch("/history");
    const entries = await res.json();

    if (!entries.length) {
      historyEl.innerHTML =
        '<p class="empty">No check-ins yet — head out and press the left antenna!</p>';
      return;
    }

    historyEl.innerHTML = entries.slice(0, 10).map(renderEntry).join("");
  } catch {
    historyEl.innerHTML = '<p class="empty">Could not load history.</p>';
  }
}

function renderEntry(e) {
  const date     = e.date ?? "—";
  const timeOut  = e.time_out ?? "";
  const temp     = e.temperature_out != null ? `${Math.round(e.temperature_out)}°` : "—";
  const outfit   = e.outfit_description ?? "No description";
  const feedback = e.comfort_feedback;

  const badgeClass = feedback
    ? `feedback-${feedback.replace(" ", "-")}`
    : "feedback-pending";
  const badgeLabel = feedback
    ? { cold: "🥶 Cold", warm: "🥵 Warm", "just right": "✓ Just right" }[feedback] ?? feedback
    : "Awaiting feedback";

  return `
    <div class="entry">
      <div class="entry-header">
        <span class="entry-date">${date} ${timeOut}</span>
        <span class="entry-temp">${temp}</span>
      </div>
      <div class="entry-outfit">${escHtml(outfit)}</div>
      <span class="feedback-badge ${badgeClass}">${badgeLabel}</span>
    </div>
  `;
}

// ── utilities ─────────────────────────────────────────────────────────────────
function setStatus(el, msg, cls) {
  el.textContent = msg;
  el.className   = "status " + cls;
}

function escHtml(str) {
  return str
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

// ── init ──────────────────────────────────────────────────────────────────────
loadSettings();
loadHistory();
