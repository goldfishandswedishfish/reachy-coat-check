/* coat_check settings page */

const cityInput   = document.getElementById("city-input");
const cityStatus  = document.getElementById("city-status");
const dropdown    = document.getElementById("city-dropdown");
const historyEl   = document.getElementById("history-list");

let debounceTimer = null;
let ignoreNextInput = false;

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

// ── city autocomplete ─────────────────────────────────────────────────────────
cityInput.addEventListener("input", () => {
  if (ignoreNextInput) { ignoreNextInput = false; return; }

  const q = cityInput.value.trim();
  clearTimeout(debounceTimer);

  if (q.length < 2) { hideDropdown(); return; }

  debounceTimer = setTimeout(() => searchCities(q), 280);
});

// Close dropdown on outside click
document.addEventListener("click", (e) => {
  if (!e.target.closest(".location-wrap")) hideDropdown();
});

// Keyboard nav in dropdown
cityInput.addEventListener("keydown", (e) => {
  const items = dropdown.querySelectorAll(".dropdown-item");
  const active = dropdown.querySelector(".dropdown-item.active");
  let idx = Array.from(items).indexOf(active);

  if (e.key === "ArrowDown") {
    e.preventDefault();
    idx = Math.min(idx + 1, items.length - 1);
    items.forEach(el => el.classList.remove("active"));
    if (items[idx]) items[idx].classList.add("active");
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    idx = Math.max(idx - 1, 0);
    items.forEach(el => el.classList.remove("active"));
    if (items[idx]) items[idx].classList.add("active");
  } else if (e.key === "Enter") {
    e.preventDefault();
    if (active) active.click();
  } else if (e.key === "Escape") {
    hideDropdown();
  }
});

async function searchCities(q) {
  try {
    const res     = await fetch(`/settings/search?q=${encodeURIComponent(q)}`);
    const results = await res.json();
    showDropdown(results);
  } catch {
    hideDropdown();
  }
}

function showDropdown(results) {
  if (!results.length) { hideDropdown(); return; }

  dropdown.innerHTML = results.map((r, i) => `
    <div class="dropdown-item" data-idx="${i}"
         data-name="${escAttr(r.name)}"
         data-display="${escAttr(r.display)}"
         data-lat="${r.latitude}"
         data-lon="${r.longitude}">
      <span class="city-name">${escHtml(r.name)}</span>
      <span class="city-region">${escHtml([r.region, r.country].filter(Boolean).join(", "))}</span>
    </div>
  `).join("");

  dropdown.querySelectorAll(".dropdown-item").forEach(el => {
    el.addEventListener("click", () => selectCity(el));
    el.addEventListener("mouseenter", () => {
      dropdown.querySelectorAll(".dropdown-item").forEach(x => x.classList.remove("active"));
      el.classList.add("active");
    });
  });

  dropdown.hidden = false;
}

function hideDropdown() {
  dropdown.hidden = true;
  dropdown.innerHTML = "";
}

async function selectCity(el) {
  const name = el.dataset.display;
  const lat  = parseFloat(el.dataset.lat);
  const lon  = parseFloat(el.dataset.lon);

  ignoreNextInput = true;
  cityInput.value = name;
  hideDropdown();
  setStatus(cityStatus, "Saving…", "");

  try {
    const res  = await fetch("/settings/location", {
      method:  "POST",
      headers: { "Content-Type": "application/json" },
      body:    JSON.stringify({ name, latitude: lat, longitude: lon }),
    });
    const data = await res.json();
    if (data.ok) {
      setStatus(cityStatus, `✓ Saved — ${name} (${lat.toFixed(2)}°, ${lon.toFixed(2)}°)`, "success");
    } else {
      setStatus(cityStatus, "✗ Could not save location.", "error");
    }
  } catch {
    setStatus(cityStatus, "✗ Could not reach the app backend.", "error");
  }
}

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
  return String(str)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function escAttr(str) {
  return String(str).replace(/"/g, "&quot;");
}

// ── init ──────────────────────────────────────────────────────────────────────
loadSettings();
loadHistory();
