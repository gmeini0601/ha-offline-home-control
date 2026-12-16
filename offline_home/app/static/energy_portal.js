/* Offline Home Control — Energie & Heizung Portal (Solar.web 100 % lokal + ViCare/Vitocal Klon)
 * Zero external dependencies / 100 % offline-capable SVG energy flow & interactive charts.
 */
(function () {
  "use strict";

  const elOpenBtn = document.getElementById("energy-portal-open-btn");
  const elBackdrop = document.getElementById("energy-portal-backdrop");
  const elCloseBtn = document.getElementById("energy-portal-close-btn");
  const elHelpBtn = document.getElementById("energy-portal-help-btn");
  const elHelpPanel = document.getElementById("energy-portal-help-panel");
  const elBody = document.getElementById("energy-portal-body");
  const elSubtitle = document.getElementById("energy-portal-subtitle");

  if (!elBackdrop || !elBody) return;

  const ep = {
    open: false,
    tab: "solar", // "solar" | "vitocal"
    solarRange: "day", // "day" | "month" | "year" | "total"
    solarDate: isoToday(),
    vitocalRange: "month", // "day" | "month" | "year" | "total"
    vitocalDate: isoToday(),
    solarData: null,
    vitocalData: null,
    loading: false,
    ctrlBusy: false,
    tariffEditorOpen: false,
    tariffDraft: [],
    providerEditorOpen: false,
    helpOpen: false,
    pollTimer: null,
  };

  function isoToday() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function isFamilyMode() {
    return document.body.classList.contains("family-mode");
  }

  function toast(msg, kind = "info") {
    if (typeof window.__ohcShowToast === "function") {
      window.__ohcShowToast(msg, kind);
    }
  }

  function fmtW(w) {
    if (w === null || w === undefined || Number.isNaN(Number(w))) return "—";
    const n = Number(w);
    const abs = Math.abs(n);
    if (abs >= 1000) {
      return `${(n / 1000).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} kW`;
    }
    return `${Math.round(n).toLocaleString("de-DE")} W`;
  }

  function fmtKwh(v, dec = 1) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    if (Math.abs(n) >= 10000) {
      return `${(n / 1000).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} MWh`;
    }
    return `${n.toLocaleString("de-DE", { minimumFractionDigits: dec, maximumFractionDigits: dec })} kWh`;
  }

  function fmtEur(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    return `${Number(v).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €`;
  }

  function fmtTemp(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    return `${Number(v).toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C`;
  }

  function fmtPct(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    return `${Number(v).toLocaleString("de-DE", { maximumFractionDigits: 1 })} %`;
  }

  function fmtNum(v, dec = 2) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    return Number(v).toLocaleString("de-DE", { minimumFractionDigits: dec, maximumFractionDigits: dec });
  }

  function shiftDate(dateStr, range, delta) {
    const parts = String(dateStr || isoToday()).split("-").map(Number);
    const y = parts[0] || new Date().getFullYear();
    const m = parts[1] || 1;
    const d = parts[2] || 1;
    if (range === "day") {
      const dt = new Date(y, m - 1, d + delta);
      return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
    }
    if (range === "month") {
      const dt = new Date(y, m - 1 + delta, 1);
      return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-01`;
    }
    if (range === "year") {
      return `${y + delta}-01-01`;
    }
    return dateStr;
  }

  function formatPeriodLabel(dateStr, range) {
    const parts = String(dateStr || isoToday()).split("-").map(Number);
    const y = parts[0] || new Date().getFullYear();
    const m = parts[1] || 1;
    const d = parts[2] || 1;
    const months = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
    if (range === "day") {
      return `${String(d).padStart(2, "0")}.${String(m).padStart(2, "0")}.${y}`;
    }
    if (range === "month") {
      return `${months[Math.max(0, Math.min(11, m - 1))]} ${y}`;
    }
    if (range === "year") {
      return `${y}`;
    }
    return "Gesamt (ab 2022)";
  }

  async function loadSolar(silent = false) {
    if (!silent) {
      ep.loading = true;
      render();
    }
    try {
      const q = new URLSearchParams({ range: ep.solarRange, date: ep.solarDate });
      const resp = await fetch(`./api/energy/solar?${q.toString()}`);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      ep.solarData = await resp.json();
      if (!ep.tariffEditorOpen && Array.isArray(ep.solarData.tariffs)) {
        ep.tariffDraft = ep.solarData.tariffs.map((t) => ({ ...t }));
      }
    } catch (err) {
      if (!silent) toast(`Solar-Daten fehlgeschlagen: ${err.message}`, "error");
    } finally {
      ep.loading = false;
      render();
    }
  }

  async function loadVitocal(silent = false) {
    if (!silent) {
      ep.loading = true;
      render();
    }
    try {
      const q = new URLSearchParams({ range: ep.vitocalRange, date: ep.vitocalDate });
      const resp = await fetch(`./api/energy/vitocal?${q.toString()}`);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      ep.vitocalData = await resp.json();
    } catch (err) {
      if (!silent) toast(`Vitocal-Daten fehlgeschlagen: ${err.message}`, "error");
    } finally {
      ep.loading = false;
      render();
    }
  }

  async function refreshCurrentTab(silent = true) {
    if (!ep.open) return;
    if (ep.tab === "solar") await loadSolar(silent);
    else await loadVitocal(silent);
  }

  function startLivePoll() {
    stopLivePoll();
    ep.pollTimer = window.setInterval(() => {
      if (ep.open && !document.hidden) {
        refreshCurrentTab(true).catch(() => {});
      }
    }, 5000);
  }

  function stopLivePoll() {
    if (ep.pollTimer) {
      window.clearInterval(ep.pollTimer);
      ep.pollTimer = null;
    }
  }

  function setHelpOpen(open) {
    ep.helpOpen = Boolean(open);
    if (!elHelpBtn || !elHelpPanel) return;
    elHelpBtn.setAttribute("aria-expanded", String(ep.helpOpen));
    elHelpBtn.classList.toggle("active", ep.helpOpen);
    if (ep.helpOpen) {
      if (typeof window.__ohcRenderModalHelp === "function") {
        elHelpPanel.innerHTML = window.__ohcRenderModalHelp("energy_portal");
      } else {
        elHelpPanel.innerHTML = `<div class="help-card"><p>Solar.web (100 % lokal über Fronius &amp; Home Assistant) sowie ViCare/Vitocal 250-A Live- &amp; Langzeitstatistik ab 2022.</p></div>`;
      }
      elHelpPanel.classList.remove("hidden");
    } else {
      elHelpPanel.classList.add("hidden");
      elHelpPanel.innerHTML = "";
    }
  }

  function openEnergyPortal(tab = "solar") {
    ep.tab = tab === "vitocal" ? "vitocal" : "solar";
    ep.open = true;
    ep.tariffEditorOpen = false;
    ep.providerEditorOpen = false;
    setHelpOpen(false);
    elBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";
    if (typeof window.__ohcCloseDrawer === "function") window.__ohcCloseDrawer();
    render();
    refreshCurrentTab(false);
    startLivePoll();
  }

  function closeEnergyPortal() {
    ep.open = false;
    stopLivePoll();
    setHelpOpen(false);
    elBackdrop.classList.add("hidden");
    document.body.style.overflow = "";
  }

  // Expose globally for app.js hooks (sticky bar click, Fronius/Vitocal quick links, live WS updates)
  window.openEnergyPortal = openEnergyPortal;
  window.closeEnergyPortal = closeEnergyPortal;
  window.onEnergyPortalWsTick = function (energy) {
    if (!ep.open || ep.tab !== "solar" || !ep.solarData || !energy) return;
    // Patch live numbers smoothly between 5s polls
    const lv = ep.solarData.live;
    if (!lv) return;
    if (typeof energy.pv_w === "number") lv.pv.total_w = Math.max(0, Math.round(energy.pv_w));
    if (typeof energy.load_w === "number") lv.load.total_w = Math.max(0, Math.round(energy.load_w));
    if (typeof energy.grid_w === "number") {
      lv.grid.net_w = Math.round(energy.grid_w);
      lv.grid.import_w = Math.max(0, Math.round(energy.grid_w));
      lv.grid.export_w = Math.max(0, Math.round(-energy.grid_w));
    }
    if (typeof energy.battery_soc === "number") lv.battery.soc_pct = energy.battery_soc;
    const flowEl = elBody.querySelector("[data-ep-flow-container]");
    if (flowEl) {
      flowEl.innerHTML = renderSolarFlowSvg(lv);
    }
  };

  // ── 5-Node Animated SVG Energy Flow (Solar.web Clone) ─────────────────────

  function renderSolarFlowSvg(live) {
    const pv = live.pv || {};
    const batt = live.battery || {};
    const grid = live.grid || {};
    const load = live.load || {};

    const pvW = Number(pv.total_w || 0);
    const chW = Number(batt.charge_w || 0);
    const disW = Number(batt.discharge_w || 0);
    const impW = Number(grid.import_w || 0);
    const expW = Number(grid.export_w || 0);
    const loadW = Number(load.total_w || 0);
    const soc = batt.soc_pct !== null && batt.soc_pct !== undefined ? Math.round(Number(batt.soc_pct)) : null;

    const pvActive = pvW > 15;
    const battFlow = chW > 15 ? "charge" : disW > 15 ? "discharge" : "idle";
    const gridFlow = expW > 15 ? "export" : impW > 15 ? "import" : "idle";
    const loadActive = loadW > 15;

    const spd = (w) => Math.max(0.7, Math.min(3.0, 2.8 - Math.min(w, 8000) / 3600)).toFixed(2);

    const pvSub = pv.symo_online
      ? `GEN24 ${fmtW(pv.gen24_w)} · Symo ${fmtW(pv.symo_w)}`
      : `GEN24 ${fmtW(pv.gen24_w)} · Symo Nacht`;
    const battStateTxt =
      battFlow === "charge"
        ? `Lädt ${fmtW(chW)}`
        : battFlow === "discharge"
          ? `Entlädt ${fmtW(disW)}`
          : batt.standby
            ? "Standby"
            : "0 W";
    const gridStateTxt =
      gridFlow === "export"
        ? `Einspeisung`
        : gridFlow === "import"
          ? `Bezug`
          : "Ausgeglichen";
    const gridValTxt =
      gridFlow === "export" ? fmtW(expW) : gridFlow === "import" ? fmtW(impW) : "0 W";

    const vitW = Number(load.vitocal_w || 0);
    const wp1W = Number(load.wattpilot_1_w || 0);
    const wp2W = Number(load.wattpilot_2_w || 0);
    const restW = Number(load.rest_house_w || 0);
    const maxL = Math.max(1, loadW);

    return `
      <div class="ep-flow-stage">
        <svg class="ep-flow-svg" viewBox="0 0 600 330" role="img" aria-label="Live-Energiefluss 5 Knoten">
          <defs>
            <linearGradient id="epPvGrad" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0%" stop-color="#f59e0b" stop-opacity="0.26"/>
              <stop offset="100%" stop-color="#eab308" stop-opacity="0.08"/>
            </linearGradient>
            <linearGradient id="epBattGrad" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0%" stop-color="#10b981" stop-opacity="0.24"/>
              <stop offset="100%" stop-color="#059669" stop-opacity="0.08"/>
            </linearGradient>
            <linearGradient id="epGridGrad" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0%" stop-color="${gridFlow === "export" ? "#10b981" : gridFlow === "import" ? "#ef4444" : "#64748b"}" stop-opacity="0.22"/>
              <stop offset="100%" stop-color="${gridFlow === "export" ? "#059669" : gridFlow === "import" ? "#dc2626" : "#475569"}" stop-opacity="0.06"/>
            </linearGradient>
          </defs>

          <!-- Flow lines (Center GEN24 = 300,165) -->
          <!-- PV (300,62) -> GEN24 (300,130) -->
          <path d="M 300 94 L 300 132" class="ep-flow-line ${pvActive ? "is-pv" : ""}" />
          ${
            pvActive
              ? `<path d="M 300 94 L 300 132" class="ep-flow-anim is-pv" style="animation-duration:${spd(pvW)}s"/>`
              : ""
          }

          <!-- GEN24 (252,165) <-> BYD (146,165) -->
          <path d="M 248 165 L 154 165" class="ep-flow-line ${battFlow !== "idle" ? "is-batt" : ""}" />
          ${
            battFlow === "charge"
              ? `<path d="M 248 165 L 154 165" class="ep-flow-anim is-batt" style="animation-duration:${spd(chW)}s"/>`
              : battFlow === "discharge"
                ? `<path d="M 154 165 L 248 165" class="ep-flow-anim is-batt" style="animation-duration:${spd(disW)}s"/>`
                : ""
          }

          <!-- GEN24 (352,165) <-> Grid (446,165) -->
          <path d="M 352 165 L 446 165" class="ep-flow-line ${gridFlow === "export" ? "is-export" : gridFlow === "import" ? "is-import" : ""}" />
          ${
            gridFlow === "export"
              ? `<path d="M 352 165 L 446 165" class="ep-flow-anim is-export" style="animation-duration:${spd(expW)}s"/>`
              : gridFlow === "import"
                ? `<path d="M 446 165 L 352 165" class="ep-flow-anim is-import" style="animation-duration:${spd(impW)}s"/>`
                : ""
          }

          <!-- GEN24 (300,198) -> Haus (300,236) -->
          <path d="M 300 198 L 300 236" class="ep-flow-line ${loadActive ? "is-load" : ""}" />
          ${
            loadActive
              ? `<path d="M 300 198 L 300 236" class="ep-flow-anim is-load" style="animation-duration:${spd(loadW)}s"/>`
              : ""
          }

          <!-- Node 1: PV 22 kWp (Top) -->
          <g transform="translate(200,12)">
            <rect width="200" height="82" rx="16" fill="url(#epPvGrad)" class="ep-node-box ${pvActive ? "is-pv" : ""}"/>
            <text x="100" y="24" text-anchor="middle" class="ep-node-lbl">☀️ PV-Anlage (${esc(String(pv.peak_kwp || 22))} kWp)</text>
            <text x="100" y="51" text-anchor="middle" class="ep-node-val">${esc(fmtW(pvW))}</text>
            <text x="100" y="70" text-anchor="middle" class="ep-node-sub">${esc(pvSub)}</text>
          </g>

          <!-- Node 2: BYD HVS 20 kWh (Left) -->
          <g transform="translate(14,122)">
            <rect width="140" height="86" rx="16" fill="url(#epBattGrad)" class="ep-node-box ${battFlow !== "idle" ? "is-batt" : ""}"/>
            <text x="70" y="22" text-anchor="middle" class="ep-node-lbl">🔋 BYD HVS 20 kWh</text>
            <text x="70" y="48" text-anchor="middle" class="ep-node-val">${soc !== null ? `${soc} %` : "—"}</text>
            <rect x="20" y="55" width="100" height="7" rx="3.5" class="ep-soc-track"/>
            <rect x="20" y="55" width="${soc !== null ? Math.max(3, Math.min(100, soc)) : 0}" height="7" rx="3.5" class="ep-soc-fill"/>
            <text x="70" y="77" text-anchor="middle" class="ep-node-sub">${esc(battStateTxt)}</text>
          </g>

          <!-- Node 3: GEN24 Inverter (Center Hub) -->
          <g transform="translate(248,132)">
            <rect width="104" height="66" rx="16" class="ep-node-box is-hub"/>
            <text x="52" y="24" text-anchor="middle" class="ep-node-lbl">⚡ GEN24</text>
            <text x="52" y="42" text-anchor="middle" class="ep-node-sub">${live.backup_mode ? "🚨 NOTSTROM" : "Full-Backup"}</text>
            <text x="52" y="57" text-anchor="middle" class="ep-node-sub">${grid.freq_hz ? `${String(grid.freq_hz).replace(".", ",")} Hz` : "Lokal"}</text>
          </g>

          <!-- Node 4: Public Grid (Right) -->
          <g transform="translate(446,122)">
            <rect width="140" height="86" rx="16" fill="url(#epGridGrad)" class="ep-node-box ${gridFlow === "export" ? "is-export" : gridFlow === "import" ? "is-import" : ""}"/>
            <text x="70" y="22" text-anchor="middle" class="ep-node-lbl">🔌 Stromnetz</text>
            <text x="70" y="50" text-anchor="middle" class="ep-node-val">${esc(gridValTxt)}</text>
            <text x="70" y="72" text-anchor="middle" class="ep-node-sub">${esc(gridStateTxt)}</text>
          </g>

          <!-- Node 5: Home Load (Bottom) -->
          <g transform="translate(200,236)">
            <rect width="200" height="82" rx="16" class="ep-node-box is-load"/>
            <text x="100" y="24" text-anchor="middle" class="ep-node-lbl">🏠 Hausverbrauch gesamt</text>
            <text x="100" y="52" text-anchor="middle" class="ep-node-val">${esc(fmtW(loadW))}</text>
            <text x="100" y="71" text-anchor="middle" class="ep-node-sub">Autarkie live: ${esc(fmtPct(live.live_ratios && live.live_ratios.autarky_pct))}</text>
          </g>
        </svg>

        <!-- Live Consumer Breakdown inside Home Load -->
        <div class="ep-consumers-grid">
          <div class="ep-consumer-chip">
            <div class="ep-cons-top"><span>🔥 Vitocal 250-A</span><strong>${esc(fmtW(vitW))}</strong></div>
            <div class="ep-cons-bar"><div class="ep-cons-fill is-heat" style="width:${Math.min(100, Math.round((vitW / maxL) * 100))}%"></div></div>
          </div>
          <div class="ep-consumer-chip">
            <div class="ep-cons-top"><span>🚗 Wattpilot 1</span><strong>${esc(fmtW(wp1W))}</strong></div>
            <div class="ep-cons-bar"><div class="ep-cons-fill is-ev" style="width:${Math.min(100, Math.round((wp1W / maxL) * 100))}%"></div></div>
          </div>
          <div class="ep-consumer-chip">
            <div class="ep-cons-top"><span>🚗 Wattpilot 2</span><strong>${esc(fmtW(wp2W))}</strong></div>
            <div class="ep-cons-bar"><div class="ep-cons-fill is-ev" style="width:${Math.min(100, Math.round((wp2W / maxL) * 100))}%"></div></div>
          </div>
          <div class="ep-consumer-chip">
            <div class="ep-cons-top"><span>🏠 Rest-Haus</span><strong>${esc(fmtW(restW))}</strong></div>
            <div class="ep-cons-bar"><div class="ep-cons-fill is-rest" style="width:${Math.min(100, Math.round((restW / maxL) * 100))}%"></div></div>
          </div>
        </div>
      </div>
    `;
  }

  // ── Pure-SVG Offline Charts (Day 5-min Line/Area + Bar Charts) ────────────

  function renderSolarDayCurveSvg(points) {
    if (!Array.isArray(points) || points.length < 2) {
      return `<div class="ep-empty-chart">Für diesen Tag sind noch keine 5-Minuten-Kurvendaten in der lokalen Datenbank vorhanden. (Laufende Tage werden automatisch alle 5 Min. lokal mitgeschnitten.)</div>`;
    }
    const W = 640;
    const H = 220;
    const padL = 44;
    const padR = 14;
    const padT = 14;
    const padB = 28;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    let maxW = 1000;
    const parsed = points.map((p) => {
      const dt = new Date(p.ts_utc);
      const mins = dt.getHours() * 60 + dt.getMinutes();
      const pv = Math.max(0, Number(p.pv_w || 0));
      const ld = Math.max(0, Number(p.load_w || 0));
      const exp = Math.max(0, Number(p.grid_export_w || 0));
      const imp = Math.max(0, Number(p.grid_import_w || 0));
      maxW = Math.max(maxW, pv, ld, exp, imp);
      return { mins, pv, ld, exp, imp, soc: p.batt_soc_pct };
    });
    // Round maxW nicely up to kW step
    const yMax = Math.ceil(maxW / 1000) * 1000;
    const xOf = (m) => padL + (m / 1440) * plotW;
    const yOf = (v) => padT + plotH - (Math.max(0, v) / yMax) * plotH;

    const poly = (fn) => parsed.map((p) => `${xOf(p.mins).toFixed(1)},${yOf(fn(p)).toFixed(1)}`).join(" ");
    const area = (fn) => {
      if (!parsed.length) return "";
      const firstX = xOf(parsed[0].mins).toFixed(1);
      const lastX = xOf(parsed[parsed.length - 1].mins).toFixed(1);
      const baseY = (padT + plotH).toFixed(1);
      return `${firstX},${baseY} ${poly(fn)} ${lastX},${baseY}`;
    };

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => {
      const v = yMax * f;
      const y = yOf(v);
      return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" class="ep-grid-line"/>
              <text x="${padL - 6}" y="${y + 4}" text-anchor="end" class="ep-axis-lbl">${(v / 1000).toFixed(v >= 10000 ? 0 : 1)} kW</text>`;
    });
    const xTicks = [0, 4, 8, 12, 16, 20, 24].map((h) => {
      const x = xOf(h * 60);
      return `<text x="${x}" y="${H - 8}" text-anchor="middle" class="ep-axis-lbl">${String(h).padStart(2, "0")}:00</text>`;
    });

    const socPts = parsed.filter((p) => typeof p.soc === "number");
    const socPath =
      socPts.length >= 2
        ? `<polyline points="${socPts
            .map((p) => `${xOf(p.mins).toFixed(1)},${(padT + plotH - (Math.max(0, Math.min(100, p.soc)) / 100) * plotH).toFixed(1)}`)
            .join(" ")}" fill="none" stroke="#10b981" stroke-width="1.6" stroke-dasharray="4 3"/>`
        : "";

    return `
      <div class="ep-chart-wrap">
        <svg class="ep-chart-svg" viewBox="0 0 ${W} ${H}">
          ${yTicks.join("")}
          ${xTicks.join("")}
          <polygon points="${area((p) => p.pv)}" fill="rgba(245, 158, 11, 0.24)"/>
          <polyline points="${poly((p) => p.pv)}" fill="none" stroke="#f59e0b" stroke-width="2.2"/>
          <polyline points="${poly((p) => p.ld)}" fill="none" stroke="#38bdf8" stroke-width="2"/>
          <polyline points="${poly((p) => p.imp)}" fill="none" stroke="#f87171" stroke-width="1.4" opacity="0.8"/>
          ${socPath}
        </svg>
        <div class="ep-legend">
          <span><i style="background:#f59e0b"></i>PV-Erzeugung</span>
          <span><i style="background:#38bdf8"></i>Hausverbrauch</span>
          <span><i style="background:#f87171"></i>Netzbezug</span>
          <span><i style="background:#10b981"></i>BYD SoC (%)</span>
        </div>
      </div>
    `;
  }

  function renderSolarBarChartSvg(items, labelFn, clickRange = null) {
    if (!Array.isArray(items) || !items.length) {
      return `<div class="ep-empty-chart">Für diesen Zeitraum liegen noch keine historischen Daten vor.</div>`;
    }
    const W = 640;
    const H = 225;
    const padL = 48;
    const padR = 12;
    const padT = 14;
    const padB = 30;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    let maxV = 1;
    items.forEach((it) => {
      maxV = Math.max(maxV, Number(it.pv_kwh || 0), Number(it.load_kwh || 0));
    });
    const yMax = maxV >= 1000 ? Math.ceil(maxV / 500) * 500 : maxV >= 50 ? Math.ceil(maxV / 25) * 25 : Math.ceil(maxV / 5) * 5;
    const step = plotW / items.length;
    const barW = Math.max(4, Math.min(28, step * 0.38));

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => {
      const v = yMax * f;
      const y = padT + plotH - f * plotH;
      const lbl = yMax >= 5000 ? `${(v / 1000).toFixed(1)} MWh` : `${Math.round(v)} kWh`;
      return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" class="ep-grid-line"/>
              <text x="${padL - 6}" y="${y + 4}" text-anchor="end" class="ep-axis-lbl">${lbl}</text>`;
    });

    const bars = items.map((it, idx) => {
      const cx = padL + idx * step + step / 2;
      const pv = Math.max(0, Number(it.pv_kwh || 0));
      const sc = Math.max(0, Math.min(pv, Number(it.self_consumption_kwh || 0)));
      const exp = Math.max(0, pv - sc);
      const imp = Math.max(0, Number(it.grid_import_kwh || 0));

      const hSc = (sc / yMax) * plotH;
      const hExp = (exp / yMax) * plotH;
      const hImp = (imp / yMax) * plotH;
      const base = padT + plotH;

      const lbl = labelFn(it);
      const showLbl = items.length <= 14 || idx % Math.ceil(items.length / 10) === 0 || idx === items.length - 1;
      const tip = `${lbl}: PV ${fmtKwh(pv, 1)} (Eigen ${fmtKwh(sc, 1)} · Einspeis. ${fmtKwh(exp, 1)}) · Netzbezug ${fmtKwh(imp, 1)} · Ertrag ${fmtEur(it.revenue_eur)}`;
      const drillAttr =
        clickRange && (it.date || it.ym || it.year)
          ? `data-ep-solar-drill-range="${clickRange}" data-ep-solar-drill-date="${esc(it.date || (it.ym ? `${it.ym}-01` : `${it.year}-01-01`))}" style="cursor:pointer"`
          : "";

      return `
        <g ${drillAttr}>
          <title>${esc(tip)}</title>
          <rect x="${(cx - barW - 1).toFixed(1)}" y="${(base - hSc).toFixed(1)}" width="${barW.toFixed(1)}" height="${hSc.toFixed(1)}" rx="2" fill="#10b981"/>
          <rect x="${(cx - barW - 1).toFixed(1)}" y="${(base - hSc - hExp).toFixed(1)}" width="${barW.toFixed(1)}" height="${hExp.toFixed(1)}" rx="2" fill="#f59e0b"/>
          <rect x="${(cx + 1).toFixed(1)}" y="${(base - hImp).toFixed(1)}" width="${barW.toFixed(1)}" height="${hImp.toFixed(1)}" rx="2" fill="#f87171" opacity="0.88"/>
          ${showLbl ? `<text x="${cx.toFixed(1)}" y="${H - 8}" text-anchor="middle" class="ep-axis-lbl">${esc(lbl)}</text>` : ""}
        </g>
      `;
    });

    return `
      <div class="ep-chart-wrap">
        <svg class="ep-chart-svg" viewBox="0 0 ${W} ${H}">
          ${yTicks.join("")}
          ${bars.join("")}
        </svg>
        <div class="ep-legend">
          <span><i style="background:#10b981"></i>Eigenverbrauch</span>
          <span><i style="background:#f59e0b"></i>Einspeisung</span>
          <span><i style="background:#f87171"></i>Netzbezug</span>
          ${clickRange ? `<span class="ep-legend-hint">· Balken antippen zum Reinzoomen</span>` : ""}
        </div>
      </div>
    `;
  }

  function renderVitocalBarChartSvg(items, labelFn) {
    if (!Array.isArray(items) || !items.length) {
      return `<div class="ep-empty-chart">Für diesen Zeitraum liegen noch keine Vitocal-Daten vor.</div>`;
    }
    const W = 640;
    const H = 225;
    const padL = 48;
    const padR = 36;
    const padT = 14;
    const padB = 30;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    let maxV = 10;
    items.forEach((it) => {
      maxV = Math.max(maxV, Number(it.elec_total_kwh || 0), Number(it.heat_total_kwh || 0));
    });
    const yMax = maxV >= 1000 ? Math.ceil(maxV / 500) * 500 : maxV >= 50 ? Math.ceil(maxV / 25) * 25 : Math.ceil(maxV / 5) * 5;
    const step = plotW / items.length;
    const barW = Math.max(4, Math.min(26, step * 0.36));
    const maxCop = 6.0;

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => {
      const v = yMax * f;
      const y = padT + plotH - f * plotH;
      const lbl = yMax >= 5000 ? `${(v / 1000).toFixed(1)} MWh` : `${Math.round(v)} kWh`;
      return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" class="ep-grid-line"/>
              <text x="${padL - 6}" y="${y + 4}" text-anchor="end" class="ep-axis-lbl">${lbl}</text>`;
    });

    const copPoints = [];
    const bars = items.map((it, idx) => {
      const cx = padL + idx * step + step / 2;
      const el = Math.max(0, Number(it.elec_total_kwh || 0));
      const ht = Math.max(0, Number(it.heat_total_kwh || 0));
      const cop = it.cop ?? it.jaz;
      const base = padT + plotH;
      const hEl = (el / yMax) * plotH;
      const hHt = (ht / yMax) * plotH;
      if (typeof cop === "number" && cop > 0 && cop <= 10) {
        const cy = padT + plotH - (Math.min(maxCop, cop) / maxCop) * plotH;
        copPoints.push({ x: cx, y: cy, cop });
      }
      const lbl = labelFn(it);
      const showLbl = items.length <= 14 || idx % Math.ceil(items.length / 10) === 0 || idx === items.length - 1;
      const tip = `${lbl}: Strom ${fmtKwh(el, 1)} · Wärme ${ht > 0 ? fmtKwh(ht, 1) : "—"}${typeof cop === "number" ? ` · COP/JAZ ${fmtNum(cop, 2)}` : ""}`;
      return `
        <g>
          <title>${esc(tip)}</title>
          <rect x="${(cx - barW - 1).toFixed(1)}" y="${(base - hEl).toFixed(1)}" width="${barW.toFixed(1)}" height="${hEl.toFixed(1)}" rx="2" fill="#38bdf8"/>
          <rect x="${(cx + 1).toFixed(1)}" y="${(base - hHt).toFixed(1)}" width="${barW.toFixed(1)}" height="${hHt.toFixed(1)}" rx="2" fill="#f97316" opacity="0.9"/>
          ${showLbl ? `<text x="${cx.toFixed(1)}" y="${H - 8}" text-anchor="middle" class="ep-axis-lbl">${esc(lbl)}</text>` : ""}
        </g>
      `;
    });

    const copLine =
      copPoints.length >= 2
        ? `<polyline points="${copPoints.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ")}" fill="none" stroke="#10b981" stroke-width="2.2"/>`
        : "";
    const copDots = copPoints
      .map((p) => `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="3.2" fill="#10b981"><title>COP/JAZ ${fmtNum(p.cop, 2)}</title></circle>`)
      .join("");

    return `
      <div class="ep-chart-wrap">
        <svg class="ep-chart-svg" viewBox="0 0 ${W} ${H}">
          ${yTicks.join("")}
          ${bars.join("")}
          ${copLine}
          ${copDots}
          <text x="${W - 4}" y="${padT + 8}" text-anchor="end" class="ep-axis-lbl" fill="#10b981">COP 6</text>
          <text x="${W - 4}" y="${padT + plotH / 2 + 4}" text-anchor="end" class="ep-axis-lbl" fill="#10b981">COP 3</text>
        </svg>
        <div class="ep-legend">
          <span><i style="background:#38bdf8"></i>Stromverbrauch (kWh)</span>
          <span><i style="background:#f97316"></i>Erzeugte Wärme (kWh)</span>
          <span><i style="background:#10b981"></i>COP / JAZ</span>
        </div>
      </div>
    `;
  }

  // ── Solar.web Tab Renderer ────────────────────────────────────────────────

  function renderSolarTab() {
    const data = ep.solarData;
    if (!data) {
      return `<div class="ep-loading">⏳ Lade lokale Fronius- &amp; Solar-Daten…</div>`;
    }
    const live = data.live || {};
    const td = live.today || {};
    const hist = data.history || {};
    const sum = hist.summary || {};

    let chartHtml = "";
    if (ep.solarRange === "day") {
      chartHtml = renderSolarDayCurveSvg(hist.points || []);
    } else if (ep.solarRange === "month") {
      chartHtml = renderSolarBarChartSvg(hist.days || [], (d) => String(d.date || "").slice(8, 10), "day");
    } else if (ep.solarRange === "year") {
      const mShort = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
      chartHtml = renderSolarBarChartSvg(
        hist.months || [],
        (m) => mShort[Math.max(0, Math.min(11, Number(String(m.ym || "01").slice(5, 7)) - 1))],
        "month"
      );
    } else {
      chartHtml = renderSolarBarChartSvg(hist.years || [], (y) => String(y.year || ""), "year");
    }

    const pvVal = Number(sum.pv_kwh || 0);
    const scVal = Number(sum.self_consumption_kwh || 0);
    const expVal = Number(sum.grid_export_kwh || 0);
    const impVal = Number(sum.grid_import_kwh || 0);
    const loadVal = Number(sum.load_kwh || 0);
    const scBarPct = pvVal > 0 ? Math.round((scVal / pvVal) * 100) : 0;
    const autBarPct = loadVal > 0 ? Math.round(Math.max(0, Math.min(100, (1 - impVal / loadVal) * 100))) : 0;

    const tariffEditorHtml = ep.tariffEditorOpen
      ? `<div class="ep-subcard ep-tariff-editor">
          <div class="detail-section-head">
            <span class="detail-section-title">💶 Stromtarif-Zeiträume (Ertragsformel)</span>
            <button type="button" class="caretaker-mini-btn" data-ep-action="add-tariff">+ Zeitraum</button>
          </div>
          <p class="ep-muted-note">Formel: <code>(Eigenverbrauch × Bezugspreis) + (Einspeisung × Vergütung)</code></p>
          <div class="ep-tariff-rows">
            ${ep.tariffDraft
              .map(
                (t, i) => `
              <div class="ep-tariff-row">
                <input type="date" value="${esc(t.valid_from || "2022-01-01")}" data-ep-tariff-idx="${i}" data-ep-tariff-field="valid_from" aria-label="Gültig ab">
                <input type="number" step="0.0001" min="0" value="${esc(t.import_eur_kwh)}" data-ep-tariff-idx="${i}" data-ep-tariff-field="import_eur_kwh" placeholder="Bezug €/kWh" title="Bezugspreis €/kWh">
                <input type="number" step="0.0001" min="0" value="${esc(t.export_eur_kwh)}" data-ep-tariff-idx="${i}" data-ep-tariff-field="export_eur_kwh" placeholder="Einspeis. €/kWh" title="Einspeisevergütung €/kWh">
                <input type="text" value="${esc(t.label || "")}" data-ep-tariff-idx="${i}" data-ep-tariff-field="label" placeholder="Bezeichnung">
                ${ep.tariffDraft.length > 1 ? `<button type="button" class="caretaker-mini-btn is-danger" data-ep-remove-tariff="${i}" title="Entfernen">✕</button>` : ""}
              </div>`
              )
              .join("")}
          </div>
          <div class="ep-tariff-actions">
            <button type="button" class="detail-pill" data-ep-action="save-tariffs">💾 Tarife speichern &amp; neu berechnen</button>
            <button type="button" class="caretaker-mini-btn" data-ep-action="toggle-tariffs">Abbrechen</button>
          </div>
        </div>`
      : "";

    const yearsTableHtml =
      ep.solarRange === "total" && Array.isArray(hist.years) && hist.years.length
        ? `<div class="ep-table-wrap">
            <table class="ep-table">
              <thead><tr><th>Jahr</th><th>PV-Ertrag</th><th>Eigenverbrauch</th><th>Einspeisung</th><th>Netzbezug</th><th>Autarkie</th><th>Ertrag (€)</th></tr></thead>
              <tbody>
                ${hist.years
                  .map(
                    (y) => `<tr data-ep-solar-drill-range="year" data-ep-solar-drill-date="${esc(y.year)}-01-01" style="cursor:pointer">
                      <td><strong>${esc(y.year)}</strong></td>
                      <td>${esc(fmtKwh(y.pv_kwh, 0))}</td>
                      <td>${esc(fmtKwh(y.self_consumption_kwh, 0))}</td>
                      <td>${esc(fmtKwh(y.grid_export_kwh, 0))}</td>
                      <td>${esc(fmtKwh(y.grid_import_kwh, 0))}</td>
                      <td>${esc(fmtPct(y.autarky_pct))}</td>
                      <td><strong>${esc(fmtEur(y.revenue_eur))}</strong></td>
                    </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>`
        : "";

    return `
      <!-- Live 5-Node Flow -->
      <div class="detail-section ep-card">
        <div class="detail-section-head">
          <span class="detail-section-title">☀️ Live-Energiefluss (100 % lokal)</span>
          <span class="caretaker-pill is-ok">Fronius GEN24 + Symo · Lokal</span>
        </div>
        <div data-ep-flow-container>${renderSolarFlowSvg(live)}</div>
      </div>

      <!-- Today's Snapshot KPIs -->
      <div class="ep-kpi-grid">
        <div class="ep-kpi">
          <span class="ep-kpi-lbl">PV heute</span>
          <strong class="ep-kpi-val is-pv">${esc(fmtKwh(td.pv_kwh, 2))}</strong>
          <span class="ep-kpi-sub">${td.forecast_today_kwh !== null && td.forecast_today_kwh !== undefined ? `Prognose: ${fmtKwh(td.forecast_today_kwh, 1)}` : "Lokal gemessen"}</span>
        </div>
        <div class="ep-kpi">
          <span class="ep-kpi-lbl">Ertrag heute</span>
          <strong class="ep-kpi-val is-ok">${esc(fmtEur(td.revenue_eur))}</strong>
          <span class="ep-kpi-sub">Autarkie ${esc(fmtPct(td.autarky_pct))}</span>
        </div>
        <div class="ep-kpi">
          <span class="ep-kpi-lbl">BYD heute (Lad / Entl)</span>
          <strong class="ep-kpi-val">${esc(fmtKwh(td.batt_charge_kwh, 1))} / ${esc(fmtKwh(td.batt_discharge_kwh, 1))}</strong>
          <span class="ep-kpi-sub">${live.battery && live.battery.temp_c !== null ? `${fmtTemp(live.battery.temp_c)} · ${Math.round(live.battery.voltage_v || 0)} V` : "BYD HVS 20 kWh"}</span>
        </div>
        <div class="ep-kpi">
          <span class="ep-kpi-lbl">E-Auto &amp; Heizung heute</span>
          <strong class="ep-kpi-val">${esc(fmtKwh(td.ev_kwh, 1))} · ${esc(fmtKwh(td.vitocal_kwh, 1))}</strong>
          <span class="ep-kpi-sub">WP1+2 · Vitocal</span>
        </div>
      </div>

      <!-- Historical Balance & Charts -->
      <div class="detail-section ep-card">
        <div class="ep-toolbar">
          <div class="ep-seg" role="tablist" aria-label="Zeitraum Solar">
            ${[
              ["day", "Tag"],
              ["month", "Monat"],
              ["year", "Jahr"],
              ["total", "Gesamt"],
            ]
              .map(
                ([rk, lbl]) =>
                  `<button type="button" class="ep-seg-btn ${ep.solarRange === rk ? "is-active" : ""}" data-ep-solar-range="${rk}">${lbl}</button>`
              )
              .join("")}
          </div>
          <div class="ep-date-nav">
            ${
              ep.solarRange !== "total"
                ? `<button type="button" class="caretaker-mini-btn" data-ep-solar-step="-1" title="Zurück">◀</button>
                   <span class="ep-period-lbl">${esc(formatPeriodLabel(ep.solarDate, ep.solarRange))}</span>
                   <button type="button" class="caretaker-mini-btn" data-ep-solar-step="1" title="Vor">▶</button>`
                : `<span class="ep-period-lbl">Gesamt (ab 2022)</span>`
            }
            ${
              !isFamilyMode()
                ? `<button type="button" class="caretaker-mini-btn" data-ep-action="toggle-tariffs" title="Stromtarif-Zeiträume bearbeiten">💶 Tarife</button>`
                : ""
            }
          </div>
        </div>

        ${tariffEditorHtml}

        <!-- Period Summary Strip -->
        <div class="ep-balance-grid">
          <div class="ep-bal-item"><span>Erzeugung</span><strong class="is-pv">${esc(fmtKwh(sum.pv_kwh, 1))}</strong></div>
          <div class="ep-bal-item"><span>Eigenverbrauch</span><strong class="is-ok">${esc(fmtKwh(sum.self_consumption_kwh, 1))} (${scBarPct} %)</strong></div>
          <div class="ep-bal-item"><span>Einspeisung</span><strong>${esc(fmtKwh(sum.grid_export_kwh, 1))}</strong></div>
          <div class="ep-bal-item"><span>Netzbezug</span><strong class="is-crit">${esc(fmtKwh(sum.grid_import_kwh, 1))}</strong></div>
          <div class="ep-bal-item"><span>Autarkiegrad</span><strong class="is-ok">${esc(fmtPct(sum.autarky_pct))}</strong></div>
          <div class="ep-bal-item"><span>Ertrag (EUR)</span><strong class="is-ok">${esc(fmtEur(sum.revenue_eur))}</strong></div>
        </div>

        <div class="ep-ratio-bars">
          <div class="ep-ratio-row">
            <span>Eigenverbrauchsquote</span>
            <div class="ep-ratio-track"><div class="ep-ratio-fill is-ok" style="width:${scBarPct}%"></div></div>
            <strong>${scBarPct} %</strong>
          </div>
          <div class="ep-ratio-row">
            <span>Autarkiegrad</span>
            <div class="ep-ratio-track"><div class="ep-ratio-fill is-pv" style="width:${autBarPct}%"></div></div>
            <strong>${autBarPct} %</strong>
          </div>
        </div>

        ${chartHtml}
        ${yearsTableHtml}
      </div>
    `;
  }

  // ── Vitocal / ViCare Tab Renderer ─────────────────────────────────────────

  function renderVitocalTab() {
    const data = ep.vitocalData;
    if (!data) {
      return `<div class="ep-loading">⏳ Lade Vitocal 250-A Live- &amp; Archivdaten…</div>`;
    }
    const lv = data.live || {};
    const circ = lv.circuit || {};
    const hist = data.history || {};
    const sum = hist.summary || {};
    const prov = data.provider || {};
    const ro = isFamilyMode();

    const modeLabels = {
      heating: "Heizen",
      dhw: "Nur WW",
      standby: "Standby",
      cooling: "Kühlen",
      heatingCooling: "Heizen/Kühlen",
    };
    const wwModeLabels = {
      efficient: "Eco (Standard)",
      efficient_with_min_comfort: "Komfort",
      off: "Aus",
    };

    let chartHtml = "";
    if (ep.vitocalRange === "day") {
      const pts = hist.points || [];
      if (pts.length >= 2) {
        chartHtml = renderSolarDayCurveSvg(
          pts.map((p) => ({
            ts_utc: p.ts_utc,
            pv_w: p.thermal_w || 0,
            load_w: p.elec_w || 0,
            grid_import_w: 0,
            batt_soc_pct: typeof p.cop === "number" ? Math.min(100, p.cop * 16) : null,
          }))
        ).replace("PV-Erzeugung", "Wärmeleistung").replace("Hausverbrauch", "Stromaufnahme").replace("BYD SoC (%)", "COP-Trend");
      } else {
        chartHtml = `<div class="ep-empty-chart">5-Minuten-Verlauf für diesen Tag wird ab sofort automatisch lokal alle 5 Min. aufgezeichnet. Tages-Summe: Strom ${fmtKwh(sum.elec_total_kwh, 1)} · Wärme ${fmtKwh(sum.heat_total_kwh, 1)}.</div>`;
      }
    } else if (ep.vitocalRange === "month") {
      chartHtml = renderVitocalBarChartSvg(hist.days || [], (d) => String(d.date || "").slice(8, 10));
    } else if (ep.vitocalRange === "year") {
      const mShort = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
      chartHtml = renderVitocalBarChartSvg(
        hist.months || [],
        (m) => mShort[Math.max(0, Math.min(11, Number(String(m.ym || "01").slice(5, 7)) - 1))]
      );
    } else {
      chartHtml = renderVitocalBarChartSvg(hist.years || [], (y) => String(y.year || ""));
    }

    const providerSwitchHtml = ep.providerEditorOpen && !ro
      ? `<div class="ep-subcard ep-provider-box">
          <div class="detail-section-head">
            <span class="detail-section-title">🔌 Datenquelle (Cloud → lokaler CAN-Bus / open3e)</span>
          </div>
          <p class="ep-muted-note">
            Alle Charts, Historien und Steuerbefehle sind entkoppelt. Nach dem Einbau des USB-CAN-Adapters (<code>open3e</code> / MQTT) einfach umschalten — kein Datenverlust.
            ${lv.open3e_detected ? "<strong>✅ open3e-Entitäten in HA erkannt!</strong>" : "<em>Aktuell noch keine <code>open3e</code>-MQTT-Entitäten in HA aktiv.</em>"}
          </p>
          <div class="detail-pill-row">
            <button type="button" class="detail-pill ${prov.mode === "vicare_cloud" ? "active" : ""}" data-ep-provider-mode="vicare_cloud">☁️ ViCare Cloud (Übergang)</button>
            <button type="button" class="detail-pill ${prov.mode === "open3e_mqtt" ? "active" : ""}" data-ep-provider-mode="open3e_mqtt">🔌 Lokal CAN (open3e / MQTT)</button>
          </div>
        </div>`
      : "";

    const opOptions = Array.isArray(lv.operating_modes) && lv.operating_modes.length ? lv.operating_modes : ["heating", "dhw", "standby"];
    const wwOptions = Array.isArray(lv.ww_modes) && lv.ww_modes.length ? lv.ww_modes : ["efficient", "efficient_with_min_comfort", "off"];
    const normTemp = typeof lv.normal_temp_c === "number" ? lv.normal_temp_c : 20;
    const wwTarget = typeof lv.ww_target_c === "number" ? lv.ww_target_c : 48;

    return `
      <!-- Live Status & Refrigeration Circuit -->
      <div class="detail-section ep-card">
        <div class="detail-section-head">
          <span class="detail-section-title">🔥 Vitocal 250-A Live-Status &amp; Kältekreis</span>
          <div class="ep-head-badges">
            <span class="caretaker-pill ${prov.mode === "open3e_mqtt" ? "is-ok" : "is-info"}">${prov.mode === "open3e_mqtt" ? "🔌 Lokal CAN (open3e)" : "☁️ ViCare Cloud"}</span>
            ${
              !ro
                ? `<button type="button" class="caretaker-mini-btn" data-ep-action="toggle-provider" title="Datenquelle (ViCare Cloud vs. open3e CAN-Bus)">⚙️ Quelle</button>`
                : ""
            }
          </div>
        </div>

        ${providerSwitchHtml}

        <!-- Primary Thermal & Efficiency KPIs -->
        <div class="ep-kpi-grid">
          <div class="ep-kpi">
            <span class="ep-kpi-lbl">Verdichter</span>
            <strong class="ep-kpi-val ${lv.compressor_on ? "is-ok" : ""}">${lv.compressor_on ? "● Läuft" : "Standby"}</strong>
            <span class="ep-kpi-sub">${esc(lv.compressor_phase || modeLabels[lv.operating_mode] || lv.operating_mode || "—")} · ${lv.compressor_hours ? `${Math.round(lv.compressor_hours).toLocaleString("de-DE")} h` : "—"}</span>
          </div>
          <div class="ep-kpi">
            <span class="ep-kpi-lbl">Strom / Wärme live</span>
            <strong class="ep-kpi-val">${esc(fmtW(lv.elec_power_w))} → ${esc(fmtW(lv.thermal_power_w))}</strong>
            <span class="ep-kpi-sub">COP live: <strong>${esc(fmtNum(lv.cop_live, 2))}</strong> · Tag: ${esc(fmtNum(lv.cop_day, 2))}</span>
          </div>
          <div class="ep-kpi">
            <span class="ep-kpi-lbl">Vorlauf / Rücklauf</span>
            <strong class="ep-kpi-val">${esc(fmtTemp(lv.flow_c))} / ${esc(fmtTemp(lv.return_c))}</strong>
            <span class="ep-kpi-sub">ΔT ${lv.spread_k !== null && lv.spread_k !== undefined ? `${fmtNum(lv.spread_k, 1)} K` : "—"} · Puffer ${esc(fmtTemp(lv.buffer_c))}</span>
          </div>
          <div class="ep-kpi">
            <span class="ep-kpi-lbl">Warmwasser &amp; Außen</span>
            <strong class="ep-kpi-val">${esc(fmtTemp(lv.ww_temp_c))} <small>(Soll ${wwTarget} °C)</small></strong>
            <span class="ep-kpi-sub">Außen ${esc(fmtTemp(lv.outdoor_c))} · ${lv.rod_active ? "🔥 Heizstab AKTIV" : lv.rod_risk_comfort ? "⚠️ WW Komfort" : "🔒 Heizstab aus"}</span>
          </div>
        </div>

        <!-- Secondary Hydraulic & SCOP Strip -->
        <div class="ep-balance-grid">
          <div class="ep-bal-item"><span>SCOP / JAZ gesamt</span><strong class="is-ok">${esc(fmtNum(lv.scop_total, 2))}</strong></div>
          <div class="ep-bal-item"><span>SCOP Heizen / WW</span><strong>${esc(fmtNum(lv.scop_heating, 2))} / ${esc(fmtNum(lv.scop_dhw, 2))}</strong></div>
          <div class="ep-bal-item"><span>Volumenstrom</span><strong>${lv.flow_rate_m3h !== null && lv.flow_rate_m3h !== undefined ? `${fmtNum(lv.flow_rate_m3h, 2)} m³/h` : "—"}</strong></div>
          <div class="ep-bal-item"><span>Vorlaufdruck</span><strong>${lv.pressure_bar !== null && lv.pressure_bar !== undefined ? `${fmtNum(lv.pressure_bar, 2)} bar` : "—"}</strong></div>
          <div class="ep-bal-item"><span>Interne Pumpe</span><strong>${lv.internal_pump_mod_pct !== null && lv.internal_pump_mod_pct !== undefined ? `${Math.round(lv.internal_pump_mod_pct)} %` : "—"}</strong></div>
          <div class="ep-bal-item"><span>Heizstab gesamt</span><strong>${lv.rod_hours !== null && lv.rod_hours !== undefined ? `${Math.round(lv.rod_hours)} h (${Math.round(lv.rod_starts || 0)}×)` : "—"}</strong></div>
        </div>

        <details class="detail-collapsible" style="margin-top:8px">
          <summary class="detail-collapsible-summary">❄️ Kältekreis- &amp; Inverter-Diagnose (Heißgas, Sauggas, Verdampfer)</summary>
          <div class="detail-collapsible-body">
            <div class="ep-balance-grid">
              <div class="ep-bal-item"><span>Heißgas</span><strong>${esc(fmtTemp(circ.hot_gas_c))}</strong></div>
              <div class="ep-bal-item"><span>Sauggastemp.</span><strong>${esc(fmtTemp(circ.suction_gas_c))}</strong></div>
              <div class="ep-bal-item"><span>Sauggasdruck</span><strong>${circ.suction_gas_bar !== null && circ.suction_gas_bar !== undefined ? `${fmtNum(circ.suction_gas_bar, 2)} bar` : "—"}</strong></div>
              <div class="ep-bal-item"><span>Verflüssiger</span><strong>${esc(fmtTemp(circ.condenser_liquid_c))}</strong></div>
              <div class="ep-bal-item"><span>Verdampfer</span><strong>${esc(fmtTemp(circ.evaporator_liquid_c))}</strong></div>
              <div class="ep-bal-item"><span>Überhitzung</span><strong>${circ.evaporator_superheat_k !== null && circ.evaporator_superheat_k !== undefined ? `${fmtNum(circ.evaporator_superheat_k, 1)} K` : "—"}</strong></div>
              <div class="ep-bal-item"><span>Inverter-Leistung</span><strong>${esc(fmtW(circ.inverter_power_w))}</strong></div>
              <div class="ep-bal-item"><span>Inverter-Strom / Temp.</span><strong>${circ.inverter_current_a !== null && circ.inverter_current_a !== undefined ? `${fmtNum(circ.inverter_current_a, 1)} A` : "—"} · ${esc(fmtTemp(circ.inverter_temp_c))}</strong></div>
            </div>
          </div>
        </details>
      </div>

      <!-- Direct Quick Controls -->
      <div class="detail-section ep-card">
        <div class="detail-section-head">
          <span class="detail-section-title">🎛️ Schnellsteuerung Vitocal 250-A</span>
          ${ro ? `<span class="caretaker-pill is-neutral">🔒 Familienansicht (nur Lesen)</span>` : ""}
        </div>

        <div class="ep-ctrl-row">
          <span class="ep-ctrl-lbl">Betriebsmodus</span>
          <div class="detail-pill-row">
            ${opOptions
              .map(
                (m) =>
                  `<button type="button" class="detail-pill ${lv.operating_mode === m ? "active" : ""}" data-ep-vc-act="operating_mode" data-ep-vc-val="${esc(m)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>${esc(modeLabels[m] || m)}</button>`
              )
              .join("")}
          </div>
        </div>

        <div class="ep-steppers-grid">
          <div class="ep-stepper-card">
            <span class="ep-ctrl-lbl">Heizkreis-Soll (Normal)</span>
            <div class="temp-stepper">
              <button type="button" class="temp-step-btn" data-ep-vc-act="normal_temp" data-ep-vc-val="${Math.max(14, normTemp - 0.5)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>−</button>
              <div class="temp-step-center">
                <div class="temp-step-target">${fmtNum(normTemp, 1)} °C</div>
                <div class="temp-step-current">Komfort ${fmtTemp(lv.comfort_temp_c)} · Red. ${fmtTemp(lv.reduced_temp_c)}</div>
              </div>
              <button type="button" class="temp-step-btn" data-ep-vc-act="normal_temp" data-ep-vc-val="${Math.min(26, normTemp + 0.5)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>+</button>
            </div>
          </div>

          <div class="ep-stepper-card">
            <span class="ep-ctrl-lbl">Warmwasser-Soll</span>
            <div class="temp-stepper">
              <button type="button" class="temp-step-btn" data-ep-vc-act="ww_target_temp" data-ep-vc-val="${Math.max(30, wwTarget - 1)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>−</button>
              <div class="temp-step-center">
                <div class="temp-step-target">${wwTarget} °C</div>
                <div class="temp-step-current">Ist: ${esc(fmtTemp(lv.ww_temp_c))}</div>
              </div>
              <button type="button" class="temp-step-btn" data-ep-vc-act="ww_target_temp" data-ep-vc-val="${Math.min(60, wwTarget + 1)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>+</button>
            </div>
          </div>
        </div>

        <div class="ep-ctrl-row" style="margin-top:8px">
          <span class="ep-ctrl-lbl">Warmwasser-Betriebsart &amp; Einmalladung</span>
          <div class="detail-pill-row">
            ${wwOptions
              .map(
                (wm) =>
                  `<button type="button" class="detail-pill ${lv.ww_mode === wm ? "active" : ""}" data-ep-vc-act="ww_mode" data-ep-vc-val="${esc(wm)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>${esc(wwModeLabels[wm] || wm)}</button>`
              )
              .join("")}
            ${
              lv.ww_boost_active
                ? `<button type="button" class="detail-pill danger" data-ep-vc-act="ww_boost_stop" data-ep-vc-val="1" ${ro || ep.ctrlBusy ? "disabled" : ""}>⏹ WW-Boost abbrechen</button>`
                : `<button type="button" class="detail-pill success" data-ep-vc-act="ww_boost_start" data-ep-vc-val="1" ${ro || ep.ctrlBusy ? "disabled" : ""}>🔥 WW-Einmalladung</button>`
            }
          </div>
        </div>
      </div>

      <!-- Energy & Heat Production Statistics -->
      <div class="detail-section ep-card">
        <div class="ep-toolbar">
          <div class="ep-seg" role="tablist" aria-label="Zeitraum Vitocal">
            ${[
              ["day", "Tag"],
              ["month", "Monat"],
              ["year", "Jahr"],
              ["total", "Gesamt"],
            ]
              .map(
                ([rk, lbl]) =>
                  `<button type="button" class="ep-seg-btn ${ep.vitocalRange === rk ? "is-active" : ""}" data-ep-vc-range="${rk}">${lbl}</button>`
              )
              .join("")}
          </div>
          <div class="ep-date-nav">
            ${
              ep.vitocalRange !== "total"
                ? `<button type="button" class="caretaker-mini-btn" data-ep-vc-step="-1" title="Zurück">◀</button>
                   <span class="ep-period-lbl">${esc(formatPeriodLabel(ep.vitocalDate, ep.vitocalRange))}</span>
                   <button type="button" class="caretaker-mini-btn" data-ep-vc-step="1" title="Vor">▶</button>`
                : `<span class="ep-period-lbl">Gesamt-Archiv</span>`
            }
          </div>
        </div>

        <div class="ep-balance-grid">
          <div class="ep-bal-item"><span>Strom gesamt</span><strong class="is-info">${esc(fmtKwh(sum.elec_total_kwh, 1))}</strong></div>
          <div class="ep-bal-item"><span>Strom Heizen / WW</span><strong>${esc(fmtKwh(sum.elec_heating_kwh, 1))} / ${esc(fmtKwh(sum.elec_dhw_kwh, 1))}</strong></div>
          <div class="ep-bal-item"><span>Wärme erzeugt</span><strong class="is-pv">${esc(fmtKwh(sum.heat_total_kwh, 1))}</strong></div>
          <div class="ep-bal-item"><span>Arbeitszahl (COP / JAZ)</span><strong class="is-ok">${esc(fmtNum(sum.cop ?? sum.jaz, 2))}</strong></div>
        </div>

        ${chartHtml}
      </div>
    `;
  }

  function render() {
    if (!ep.open) return;
    if (elSubtitle) {
      elSubtitle.textContent =
        ep.tab === "solar"
          ? "Solar.web-Klon · 100 % lokal über Fronius & Home Assistant"
          : "ViCare-Klon · Vitocal 250-A (Cloud → open3e CAN-Bus bereit)";
    }
    const tabsHtml = `
      <div class="ep-main-tabs" role="tablist">
        <button type="button" class="ep-main-tab ${ep.tab === "solar" ? "is-active" : ""}" data-ep-tab="solar" role="tab" aria-selected="${ep.tab === "solar"}">
          ☀️ Solar.web <span class="ep-tab-pill">Lokal</span>
        </button>
        <button type="button" class="ep-main-tab ${ep.tab === "vitocal" ? "is-active" : ""}" data-ep-tab="vitocal" role="tab" aria-selected="${ep.tab === "vitocal"}">
          🔥 Vitocal / ViCare
        </button>
      </div>
    `;
    const bodyHtml = ep.tab === "solar" ? renderSolarTab() : renderVitocalTab();
    elBody.innerHTML = tabsHtml + bodyHtml;
  }

  // ── Event Wiring ──────────────────────────────────────────────────────────

  if (elOpenBtn) {
    elOpenBtn.addEventListener("click", () => openEnergyPortal("solar"));
  }
  if (elCloseBtn) {
    elCloseBtn.addEventListener("click", closeEnergyPortal);
  }
  if (elHelpBtn) {
    elHelpBtn.addEventListener("click", () => setHelpOpen(!ep.helpOpen));
  }
  elBackdrop.addEventListener("click", (ev) => {
    if (ev.target === elBackdrop) closeEnergyPortal();
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && ep.open) closeEnergyPortal();
  });

  elBody.addEventListener("click", async (ev) => {
    const tabBtn = ev.target.closest("[data-ep-tab]");
    if (tabBtn) {
      ep.tab = tabBtn.dataset.epTab === "vitocal" ? "vitocal" : "solar";
      render();
      refreshCurrentTab(false);
      return;
    }

    const sRange = ev.target.closest("[data-ep-solar-range]");
    if (sRange) {
      ep.solarRange = sRange.dataset.epSolarRange || "day";
      loadSolar(false);
      return;
    }

    const sStep = ev.target.closest("[data-ep-solar-step]");
    if (sStep) {
      ep.solarDate = shiftDate(ep.solarDate, ep.solarRange, Number(sStep.dataset.epSolarStep || 0));
      loadSolar(false);
      return;
    }

    const sDrill = ev.target.closest("[data-ep-solar-drill-range]");
    if (sDrill) {
      ep.solarRange = sDrill.dataset.epSolarDrillRange || "day";
      ep.solarDate = sDrill.dataset.epSolarDrillDate || ep.solarDate;
      loadSolar(false);
      return;
    }

    const vRange = ev.target.closest("[data-ep-vc-range]");
    if (vRange) {
      ep.vitocalRange = vRange.dataset.epVcRange || "month";
      loadVitocal(false);
      return;
    }

    const vStep = ev.target.closest("[data-ep-vc-step]");
    if (vStep) {
      ep.vitocalDate = shiftDate(ep.vitocalDate, ep.vitocalRange, Number(vStep.dataset.epVcStep || 0));
      loadVitocal(false);
      return;
    }

    const actionEl = ev.target.closest("[data-ep-action]");
    if (actionEl) {
      const act = actionEl.dataset.epAction;
      if (act === "toggle-tariffs") {
        ep.tariffEditorOpen = !ep.tariffEditorOpen;
        if (ep.tariffEditorOpen && ep.solarData && Array.isArray(ep.solarData.tariffs)) {
          ep.tariffDraft = ep.solarData.tariffs.map((t) => ({ ...t }));
        }
        render();
        return;
      }
      if (act === "add-tariff") {
        ep.tariffDraft.push({
          valid_from: isoToday(),
          import_eur_kwh: 0.2551,
          export_eur_kwh: 0.1115,
          label: "Neuer Tarif",
        });
        render();
        return;
      }
      if (act === "save-tariffs") {
        try {
          const resp = await fetch("./api/energy/tariffs", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ tariffs: ep.tariffDraft }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.tariffEditorOpen = false;
          toast("Stromtarife gespeichert & Erträge neu berechnet", "success");
          await loadSolar(false);
        } catch (err) {
          toast(`Tarife speichern fehlgeschlagen: ${err.message}`, "error");
        }
        return;
      }
      if (act === "toggle-provider") {
        ep.providerEditorOpen = !ep.providerEditorOpen;
        render();
        return;
      }
    }

    const rmTariff = ev.target.closest("[data-ep-remove-tariff]");
    if (rmTariff) {
      const idx = Number(rmTariff.dataset.epRemoveTariff);
      if (!Number.isNaN(idx) && ep.tariffDraft.length > 1) {
        ep.tariffDraft.splice(idx, 1);
        render();
      }
      return;
    }

    const provBtn = ev.target.closest("[data-ep-provider-mode]");
    if (provBtn) {
      if (isFamilyMode()) return;
      const mode = provBtn.dataset.epProviderMode;
      try {
        const resp = await fetch("./api/energy/vitocal/provider", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ mode }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        toast(`Vitocal-Quelle umgestellt: ${data.provider.label}`, "success");
        ep.providerEditorOpen = false;
        await loadVitocal(false);
      } catch (err) {
        toast(`Provider-Wechsel fehlgeschlagen: ${err.message}`, "error");
      }
      return;
    }

    const vcAct = ev.target.closest("[data-ep-vc-act]");
    if (vcAct) {
      if (isFamilyMode() || ep.ctrlBusy) return;
      const action = vcAct.dataset.epVcAct;
      const value = vcAct.dataset.epVcVal;
      ep.ctrlBusy = true;
      render();
      try {
        const resp = await fetch("./api/energy/vitocal/control", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action, value }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if (data.vitocal) ep.vitocalData = data.vitocal;
        toast("Vitocal-Befehl gesendet", "success");
      } catch (err) {
        toast(`Vitocal-Steuerung fehlgeschlagen: ${err.message}`, "error");
      } finally {
        ep.ctrlBusy = false;
        render();
      }
    }
  });

  elBody.addEventListener("input", (ev) => {
    const t = ev.target;
    if (!t || t.dataset.epTariffIdx === undefined) return;
    const idx = Number(t.dataset.epTariffIdx);
    const field = t.dataset.epTariffField;
    if (ep.tariffDraft[idx] && field) {
      ep.tariffDraft[idx][field] =
        field.endsWith("_kwh") ? Number(t.value) : String(t.value || "");
    }
  });
})();
