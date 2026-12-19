/* Offline Home Control — Energie & Heizung Portal (Solar.web 100 % lokal + ViCare/Vitocal Klon)
 * Zero external dependencies / 100 % offline-capable SVG energy flow, interactive scrubbing & Drive backup.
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

  function isoToday() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function isoDaysAgo(days) {
    const d = new Date();
    d.setDate(d.getDate() - days);
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  const ep = {
    open: false,
    tab: "solar", // "solar" | "vitocal"
    solarRange: "day", // "day" | "month" | "year" | "total"
    solarPerspective: "production", // "production" | "consumption" | "profitability" | "costs"
    solarDate: isoToday(),
    vitocalRange: "month", // "day" | "month" | "year" | "total"
    vitocalMixScope: "month", // "day" | "month" | "year" | "total"
    vitocalDate: isoToday(),
    vitocalView: "standard", // "standard" | "report"
    reportFrom: "2023-09-21",
    reportTo: isoToday(),
    reportGranularity: "month", // "hour" | "day" | "week" | "month" | "year"
    reportMetric: "elec", // "elec" | "heat"
    reportDetailScope: "view", // "view" | "total"
    reportDetailDim: "energy", // "energy" | "temp"
    reportData: null,
    reportLoading: false,
    solarData: null,
    vitocalData: null,
    backupData: null,
    backupBusy: false,
    backupFeedback: null, // { kind: "busy"|"ok"|"info"|"error", text: string }
    backupSetupOpen: false,
    backupAuthDraft: {
      client_id: "",
      client_secret: "",
      code: "",
      refresh_token: "",
      redirect_uri: "urn:ietf:wg:oauth:2.0:oob",
      folder_id: "",
      auth_url: "",
    },
    loading: false,
    ctrlBusy: false,
    schedData: null,
    schedOpen: false, // standardmäßig eingeklappt (v1.41.0)
    schedTab: "heating", // "heating" | "dhw"
    wbHistOpen: false, // standardmäßig eingeklappt (v1.43.0)
    wbHistFilter: "all", // "all" | "wattpilot_1" | "wattpilot_2"
    wbHistData: null,
    wbHistLoading: false,
    wbHistBusy: false,
    schedLoading: false,
    schedBusy: false,
    schedEditDay: null, // "mon".."sun" | null
    schedDraft: { heating: null, dhw: null },
    schedDirty: { heating: false, dhw: false },
    schedCopyTargets: {},
    schedConfirmReset: null, // "heating" | "dhw" | null
    hygieneDraft: null,
    hygieneDirty: false,
    dhwAutoData: null,
    dhwAutoDraft: null,
    dhwAutoDirty: false,
    dhwAutoBusy: false,
    tariffEditorOpen: false,
    tariffDraft: [],
    evCmpOpen: false,
    evCmpDraft: null,
    evCmpMode: null, // "opportunity" | "cash" | null (follows config)
    evCmpBusy: false,
    providerEditorOpen: false,
    helpOpen: false,
    pollTimer: null,
    kpiIdx: 0, // 0=day, 1=month, 2=year, 3=total
    kpiPaused: false,
    kpiHoldUntil: 0,
    kpiTimer: null,
    scrubActive: false,
    chartRegistry: {},
    chartSeq: 0,
    fsOpen: false,
    fsSource: null,
    fsZoom: { start: 0, end: 1 },
    fsPanActive: false,
    fsStepCooldownUntil: 0,
    fsOverscrollPx: 0,
    fsEl: null,
    cardsOpen: {},
  };

  const EP_COLLAPSE_KEY = "oh_ep_cards_open_v1";
  const SOLAR_CARD_IDS = [
    "solar_live",
    "solar_history",
    "solar_mix",
    "solar_ev_cmp",
    "solar_wb_hist",
    "solar_backup",
  ];
  const VITOCAL_CARD_IDS = [
    "vitocal_live",
    "vitocal_controls",
    "vitocal_dhw_auto",
    "vitocal_schedules",
    "vitocal_history",
    "vitocal_solar_thermal",
    "vitocal_mix",
    "vitocal_backup",
  ];

  function loadCardsOpenState() {
    try {
      const raw = window.localStorage.getItem(EP_COLLAPSE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") return parsed;
      }
    } catch (_) {}
    return {};
  }

  function saveCardsOpenState() {
    try {
      window.localStorage.setItem(EP_COLLAPSE_KEY, JSON.stringify(ep.cardsOpen || {}));
    } catch (_) {}
  }

  ep.cardsOpen = loadCardsOpenState();
  if (Object.prototype.hasOwnProperty.call(ep.cardsOpen, "vitocal_schedules")) {
    ep.schedOpen = Boolean(ep.cardsOpen.vitocal_schedules);
  }
  if (Object.prototype.hasOwnProperty.call(ep.cardsOpen, "solar_wb_hist")) {
    ep.wbHistOpen = Boolean(ep.cardsOpen.solar_wb_hist);
  }

  function isCardOpen(cardId, defaultOpen = true) {
    if (ep.cardsOpen && Object.prototype.hasOwnProperty.call(ep.cardsOpen, cardId)) {
      return Boolean(ep.cardsOpen[cardId]);
    }
    return Boolean(defaultOpen);
  }

  function setCardOpen(cardId, open) {
    if (!ep.cardsOpen) ep.cardsOpen = {};
    ep.cardsOpen[cardId] = Boolean(open);
    if (cardId === "vitocal_schedules") ep.schedOpen = Boolean(open);
    if (cardId === "solar_wb_hist") ep.wbHistOpen = Boolean(open);
    saveCardsOpenState();
  }

  function renderCardShell(
    cardId,
    { title, summary = "", headerRight = "", body = "", extraClass = "", defaultOpen = true }
  ) {
    const open = isCardOpen(cardId, defaultOpen);
    return `
      <div class="detail-section ep-card ep-coll-card ${extraClass} ${open ? "is-open" : "is-collapsed"}">
        <div class="ep-coll-head" role="button" tabindex="0" aria-expanded="${open ? "true" : "false"}" data-ep-card-toggle="${esc(cardId)}" data-ep-card-def="${defaultOpen ? "1" : "0"}">
          <div class="ep-coll-title-wrap">
            <span class="detail-section-title">${title}</span>
            ${!open && summary ? `<span class="ep-coll-summary">${esc(summary)}</span>` : ""}
          </div>
          <div class="ep-coll-right">
            ${headerRight}
            <span class="ep-coll-chev" aria-hidden="true">${open ? "▾" : "▸"}</span>
          </div>
        </div>
        ${open ? `<div class="ep-coll-body">${body}</div>` : ""}
      </div>
    `;
  }

  function renderSolarPeriodBar({ compact = true, showTariffs = false } = {}) {
    const canPrev = ep.solarRange !== "total" && canStepPeriod("solar", ep.solarDate, ep.solarRange, -1);
    const canNext = ep.solarRange !== "total" && canStepPeriod("solar", ep.solarDate, ep.solarRange, 1);
    return `
      <div class="ep-toolbar ${compact ? "is-compact" : ""}">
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
              ? `<button type="button" class="caretaker-mini-btn" data-ep-solar-step="-1" title="Zurück" ${canPrev ? "" : "disabled"}>◀</button>
                 <span class="ep-period-lbl">${esc(formatPeriodLabel(ep.solarDate, ep.solarRange))}</span>
                 <button type="button" class="caretaker-mini-btn" data-ep-solar-step="1" title="Vor" ${canNext ? "" : "disabled"}>▶</button>`
              : `<span class="ep-period-lbl">Gesamt (ab 2022)</span>`
          }
          ${
            showTariffs && !isFamilyMode()
              ? `<button type="button" class="caretaker-mini-btn" data-ep-action="toggle-tariffs" title="Stromtarif-Zeiträume bearbeiten">💶 Tarife</button>`
              : ""
          }
        </div>
      </div>
    `;
  }

  function renderTabCollapseBar(tabName) {
    const ids = tabName === "solar" ? SOLAR_CARD_IDS : VITOCAL_CARD_IDS;
    const anyOpen = ids.some((id) =>
      isCardOpen(id, id !== "solar_wb_hist" && id !== "vitocal_schedules")
    );
    return `
      <div class="ep-cards-bar">
        <button type="button" class="caretaker-mini-btn" data-ep-cards-all="${anyOpen ? "collapse" : "expand"}" data-ep-cards-tab="${esc(tabName)}">
          ${anyOpen ? "⊟ Alle Kacheln einklappen" : "⊞ Alle Kacheln ausklappen"}
        </button>
      </div>
    `;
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

  function fmtIsoShort(isoStr) {
    if (!isoStr) return "—";
    try {
      const d = new Date(isoStr);
      if (Number.isNaN(d.getTime())) return String(isoStr).slice(0, 16);
      return d.toLocaleString("de-DE", {
        day: "2-digit",
        month: "2-digit",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return String(isoStr).slice(0, 16);
    }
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

  function periodKey(dateStr, range) {
    const s = String(dateStr || isoToday());
    if (range === "day") return s.slice(0, 10);
    if (range === "month") return s.slice(0, 7);
    if (range === "year") return s.slice(0, 4);
    return s;
  }

  function _minNonEmpty(list, sliceLen, fallback) {
    const valid = list
      .filter((v) => typeof v === "string" && v.trim().length >= sliceLen)
      .map((v) => v.trim().slice(0, sliceLen))
      .sort();
    return valid.length ? valid[0] : fallback;
  }

  function getPeriodBounds(source, range) {
    const today = isoToday();
    const db =
      source === "solar"
        ? (ep.solarData && ep.solarData.db_stats) || {}
        : (ep.vitocalData && ep.vitocalData.db_stats) || {};
    if (source === "solar") {
      if (range === "day") {
        return {
          min: _minNonEmpty([db.solar_5min && db.solar_5min.first, db.solar_daily && db.solar_daily.first], 10, "2022-05-01"),
          max: today,
        };
      }
      if (range === "month") {
        return {
          min: _minNonEmpty([db.solar_monthly && db.solar_monthly.first, db.solar_daily && db.solar_daily.first], 7, "2022-05"),
          max: today.slice(0, 7),
        };
      }
      return {
        min: _minNonEmpty([db.solar_monthly && db.solar_monthly.first, db.solar_daily && db.solar_daily.first], 4, "2022"),
        max: today.slice(0, 4),
      };
    }
    if (range === "day") {
      return {
        min: _minNonEmpty([db.vitocal_5min && db.vitocal_5min.first, db.vitocal_daily && db.vitocal_daily.first], 10, "2024-01-01"),
        max: today,
      };
    }
    if (range === "month") {
      return {
        min: _minNonEmpty([db.vitocal_monthly && db.vitocal_monthly.first, db.vitocal_daily && db.vitocal_daily.first], 7, "2024-01"),
        max: today.slice(0, 7),
      };
    }
    return {
      min: _minNonEmpty([db.vitocal_yearly && db.vitocal_yearly.first, db.vitocal_monthly && db.vitocal_monthly.first], 4, "2024"),
      max: today.slice(0, 4),
    };
  }

  function canStepPeriod(source, dateStr, range, delta) {
    if (!delta || range === "total") return false;
    const bounds = getPeriodBounds(source, range);
    const curK = periodKey(dateStr, range);
    const nextK = periodKey(shiftDate(dateStr, range, delta), range);
    if (delta < 0) return curK > bounds.min && nextK >= bounds.min;
    return curK < bounds.max && nextK <= bounds.max;
  }

  function clampPeriodDate(source, dateStr, range) {
    if (range === "total") return dateStr;
    const bounds = getPeriodBounds(source, range);
    const curK = periodKey(dateStr, range);
    if (curK < bounds.min) {
      if (range === "day") return bounds.min;
      if (range === "month") return `${bounds.min}-01`;
      return `${bounds.min}-01-01`;
    }
    if (curK > bounds.max) {
      if (range === "day") return bounds.max;
      if (range === "month") return `${bounds.max}-01`;
      return `${bounds.max}-01-01`;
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

  const FS_MIN_SPAN = 1 / 12;

  function clamp01(v) {
    return Math.max(0, Math.min(1, Number(v) || 0));
  }

  function clampZoom(start, end, minSpan = FS_MIN_SPAN) {
    const ms = Math.max(FS_MIN_SPAN, Math.min(1, Number(minSpan) || FS_MIN_SPAN));
    const span = Math.max(ms, Math.min(1, (Number(end) || 1) - (Number(start) || 0)));
    let s = Number(start);
    if (!Number.isFinite(s)) s = 0;
    s = Math.max(0, Math.min(1 - span, s));
    return { start: s, end: s + span };
  }

  function getActiveFsMinSpan() {
    if (ep.fsSource === "solar") {
      if (ep.solarRange === "day") return FS_MIN_SPAN;
      const hist = (ep.solarData && ep.solarData.history) || {};
      const arr = ep.solarRange === "month" ? hist.days : ep.solarRange === "year" ? hist.months : hist.years;
      const cnt = Array.isArray(arr) ? arr.length : 0;
      return cnt > 2 ? Math.max(FS_MIN_SPAN, Math.min(1, 2 / cnt)) : 1;
    }
    if (ep.fsSource === "vitocal_std") {
      if (ep.vitocalRange === "day") return FS_MIN_SPAN;
      const hist = (ep.vitocalData && ep.vitocalData.history) || {};
      const arr = ep.vitocalRange === "month" ? hist.days : ep.vitocalRange === "year" ? hist.months : hist.years;
      const cnt = Array.isArray(arr) ? arr.length : 0;
      return cnt > 2 ? Math.max(FS_MIN_SPAN, Math.min(1, 2 / cnt)) : 1;
    }
    if (ep.fsSource === "vitocal_report") {
      const arr = (ep.reportData && ep.reportData.items) || [];
      const cnt = Array.isArray(arr) ? arr.length : 0;
      return cnt > 2 ? Math.max(FS_MIN_SPAN, Math.min(1, 2 / cnt)) : 1;
    }
    return FS_MIN_SPAN;
  }

  function registerChart(meta, isFs = false) {
    ep.chartSeq += 1;
    const id = isFs ? `ep-fs-${ep.chartSeq}` : `ep-c-${ep.chartSeq}`;
    ep.chartRegistry[id] = meta;
    return id;
  }

  function clearFsChartRegistry() {
    Object.keys(ep.chartRegistry).forEach((k) => {
      if (k.startsWith("ep-fs-")) delete ep.chartRegistry[k];
    });
  }

  function getFsSvgDims() {
    const vw = Math.max(360, window.innerWidth || 960);
    const vh = Math.max(320, window.innerHeight || 640);
    const stageW = Math.max(320, vw - 24);
    const stageH = Math.max(240, vh - 165);
    const W = Math.max(640, Math.min(1400, Math.round(stageW)));
    const H = Math.max(280, Math.min(760, Math.round((W * stageH) / stageW)));
    return { W, H };
  }

  function shiftDateClamped(dateStr, deltaDays) {
    const parts = String(dateStr || isoToday()).split("-").map(Number);
    const dt = new Date(parts[0] || 2026, (parts[1] || 1) - 1, (parts[2] || 1) + deltaDays);
    return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
  }

  function parseIsoLocalMs(dateStr) {
    const p = String(dateStr || isoToday()).split("-").map(Number);
    return new Date(p[0] || 2026, (p[1] || 1) - 1, p[2] || 1).getTime();
  }

  function stepFullscreenPeriod(delta, alignEdge = false) {
    if (!delta) return false;
    const now = Date.now();
    if (now < ep.fsStepCooldownUntil) return false;
    const span = Math.max(FS_MIN_SPAN, ep.fsZoom.end - ep.fsZoom.start);
    const today = isoToday();
    if (ep.fsSource === "solar") {
      if (!canStepPeriod("solar", ep.solarDate, ep.solarRange, delta)) return false;
      const next = clampPeriodDate("solar", shiftDate(ep.solarDate, ep.solarRange, delta), ep.solarRange);
      ep.fsStepCooldownUntil = now + 550;
      ep.solarDate = next;
      if (alignEdge && span < 0.99) {
        ep.fsZoom = delta < 0 ? clampZoom(1 - span, 1, getActiveFsMinSpan()) : clampZoom(0, span, getActiveFsMinSpan());
      }
      loadSolar(false);
      return true;
    }
    if (ep.fsSource === "vitocal_std") {
      if (!canStepPeriod("vitocal", ep.vitocalDate, ep.vitocalRange, delta)) return false;
      const next = clampPeriodDate("vitocal", shiftDate(ep.vitocalDate, ep.vitocalRange, delta), ep.vitocalRange);
      ep.fsStepCooldownUntil = now + 550;
      ep.vitocalDate = next;
      if (alignEdge && span < 0.99) {
        ep.fsZoom = delta < 0 ? clampZoom(1 - span, 1, getActiveFsMinSpan()) : clampZoom(0, span, getActiveFsMinSpan());
      }
      loadVitocal(false);
      return true;
    }
    if (ep.fsSource === "vitocal_report") {
      const fromMs = parseIsoLocalMs(ep.reportFrom);
      const toMs = parseIsoLocalMs(ep.reportTo);
      const spanDays = Math.max(1, Math.round((toMs - fromMs) / 86400000) + 1);
      const minDate = "2023-09-21";
      if (delta < 0 && ep.reportFrom <= minDate) return false;
      if (delta > 0 && ep.reportTo >= today) return false;
      let nextFrom = shiftDateClamped(ep.reportFrom, delta * spanDays);
      let nextTo = shiftDateClamped(ep.reportTo, delta * spanDays);
      if (nextFrom < minDate) {
        nextFrom = minDate;
        nextTo = shiftDateClamped(minDate, spanDays - 1);
        if (nextTo > today) nextTo = today;
      }
      if (nextTo > today) {
        nextTo = today;
        nextFrom = shiftDateClamped(today, -(spanDays - 1));
        if (nextFrom < minDate) nextFrom = minDate;
      }
      ep.fsStepCooldownUntil = now + 550;
      ep.reportFrom = nextFrom;
      ep.reportTo = nextTo;
      if (alignEdge && span < 0.99) {
        ep.fsZoom = delta < 0 ? clampZoom(1 - span, 1, getActiveFsMinSpan()) : clampZoom(0, span, getActiveFsMinSpan());
      }
      loadVitocalReport(false);
      return true;
    }
    return false;
  }

  function applyZoomAround(factor, anchorFrac = 0.5, minSpan = getActiveFsMinSpan()) {
    const f = Number(factor);
    if (!Number.isFinite(f) || f <= 0) return;
    const s = clamp01(ep.fsZoom.start);
    const e = clamp01(ep.fsZoom.end);
    const span = Math.max(minSpan, e - s);
    const af = clamp01(anchorFrac);
    const anchor = s + af * span;
    const nextSpan = Math.max(minSpan, Math.min(1, span / f));
    const nextStart = anchor - af * nextSpan;
    ep.fsZoom = clampZoom(nextStart, nextStart + nextSpan, minSpan);
    renderFullscreenChartOnly();
  }

  function panZoomBy(deltaNorm, overscrollDeltaPx = 0) {
    const minSpan = getActiveFsMinSpan();
    const s = clamp01(ep.fsZoom.start);
    const e = clamp01(ep.fsZoom.end);
    const span = Math.max(minSpan, e - s);
    if (span >= 0.995) {
      if (Math.abs(overscrollDeltaPx) > 0) {
        ep.fsOverscrollPx = (ep.fsOverscrollPx || 0) + overscrollDeltaPx;
        if (ep.fsOverscrollPx > 75) {
          ep.fsOverscrollPx = 0;
          stepFullscreenPeriod(-1, false);
        } else if (ep.fsOverscrollPx < -75) {
          ep.fsOverscrollPx = 0;
          stepFullscreenPeriod(1, false);
        }
      }
      return;
    }
    const rawStart = s + deltaNorm;
    if (rawStart < -0.0001) {
      ep.fsZoom = { start: 0, end: span };
      renderFullscreenChartOnly();
      ep.fsOverscrollPx = (ep.fsOverscrollPx || 0) + Math.max(0, overscrollDeltaPx);
      if (ep.fsOverscrollPx > 55) {
        ep.fsOverscrollPx = 0;
        stepFullscreenPeriod(-1, true);
      }
      return;
    }
    if (rawStart + span > 1.0001) {
      ep.fsZoom = { start: 1 - span, end: 1 };
      renderFullscreenChartOnly();
      ep.fsOverscrollPx = (ep.fsOverscrollPx || 0) + Math.min(0, overscrollDeltaPx);
      if (ep.fsOverscrollPx < -55) {
        ep.fsOverscrollPx = 0;
        stepFullscreenPeriod(1, true);
      }
      return;
    }
    ep.fsOverscrollPx = 0;
    ep.fsZoom = clampZoom(rawStart, rawStart + span, minSpan);
    renderFullscreenChartOnly();
  }

  function openFullscreen(fsSource) {
    if (!fsSource) return;
    ep.fsOpen = true;
    ep.fsSource = fsSource;
    ep.fsZoom = { start: 0, end: 1 };
    ep.fsPanActive = false;
    ep.fsOverscrollPx = 0;
    ep.scrubActive = false;
    renderFullscreenOverlay();
  }

  function closeFullscreen() {
    ep.fsOpen = false;
    ep.fsSource = null;
    ep.fsZoom = { start: 0, end: 1 };
    ep.fsPanActive = false;
    ep.fsOverscrollPx = 0;
    ep.scrubActive = false;
    clearFsChartRegistry();
    if (ep.fsEl && ep.fsEl.parentNode) {
      ep.fsEl.parentNode.removeChild(ep.fsEl);
    }
    ep.fsEl = null;
  }

  // ── Data Loaders ──────────────────────────────────────────────────────────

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
      if (!silent || (!ep.scrubActive && !ep.fsPanActive && !isUserEditingForm())) {
        render();
      }
      if (!silent && ep.wbHistOpen) {
        ep.wbHistData = null;
        loadWallboxHistory({ append: false });
      }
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
      if (!silent || (!ep.scrubActive && !ep.fsPanActive && !isUserEditingForm())) {
        render();
      }
    }
  }

  async function loadVitocalReport(silent = false) {
    if (!silent) {
      ep.reportLoading = true;
      render();
    }
    try {
      const q = new URLSearchParams({
        date_from: ep.reportFrom,
        date_to: ep.reportTo,
        granularity: ep.reportGranularity,
        metric: ep.reportMetric,
      });
      const resp = await fetch(`./api/energy/vitocal/report?${q.toString()}`);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      ep.reportData = await resp.json();
    } catch (err) {
      if (!silent) toast(`Vitocal-Bericht fehlgeschlagen: ${err.message}`, "error");
    } finally {
      ep.reportLoading = false;
      if (!silent || (!ep.scrubActive && !ep.fsPanActive && !isUserEditingForm())) {
        render();
      }
    }
  }

  async function loadBackupStatus(silent = true) {
    try {
      const resp = await fetch("./api/energy/backup/status");
      if (!resp.ok) return;
      ep.backupData = await resp.json();
      if (!silent || (!ep.scrubActive && !isUserEditingForm())) {
        render();
      }
    } catch {
      // Optional banner check
    }
  }

  function cloneSched(obj) {
    return obj ? JSON.parse(JSON.stringify(obj)) : null;
  }

  async function loadVitocalSchedules(silent = false) {
    if (!silent) {
      ep.schedLoading = true;
      render();
    }
    try {
      const resp = await fetch("./api/energy/vitocal/schedules");
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const d = await resp.json();
      ep.schedData = d;
      if (!ep.schedDirty.heating) ep.schedDraft.heating = cloneSched(d.heating_schedule);
      if (!ep.schedDirty.dhw) ep.schedDraft.dhw = cloneSched(d.dhw_schedule);
      if (!ep.hygieneDirty && d.hygiene) ep.hygieneDraft = { ...d.hygiene };
    } catch (err) {
      if (!silent) toast(`Zeitprogramme laden fehlgeschlagen: ${err.message}`, "error");
    } finally {
      ep.schedLoading = false;
      if (!silent || (!ep.scrubActive && !isUserEditingForm())) {
        render();
      }
    }
  }

  function defaultDhwAutoDraft() {
    return {
      enabled: true,
      base_temp_c: 49,
      pv_boost_enabled: true,
      pv_boost_temp_c: 53,
      pv_soc_on_pct: 85,
      pv_soc_off_pct: 78,
      pv_power_min_w: 1400,
      pv_power_off_w: 600,
      midday_charge_enabled: true,
      midday_start: "13:00",
      midday_end: "15:30",
      midday_trigger_below_c: 46.5,
      min_switch_interval_min: 20,
      heizstab_guard_enabled: true,
      notify_enabled: true,
      notify_service: "mobile_app_z_fold_8_ralf",
    };
  }

  async function loadDhwAuto(silent = true) {
    try {
      const resp = await fetch("./api/energy/vitocal/dhw-auto");
      if (!resp.ok) return;
      const d = await resp.json();
      ep.dhwAutoData = d;
      if (!ep.dhwAutoDirty && d && d.config) {
        ep.dhwAutoDraft = { ...defaultDhwAutoDraft(), ...d.config };
      }
      if (!silent || (!ep.scrubActive && !isUserEditingForm() && !ep.dhwAutoDirty)) {
        render();
      }
    } catch {
      // Optional banner check
    }
  }

  function isUserEditingForm() {
    const active = document.activeElement;
    if (!active || !elBody.contains(active)) return false;
    return active.tagName === "INPUT" || active.tagName === "SELECT" || active.tagName === "TEXTAREA";
  }

  async function refreshCurrentTab(silent = true) {
    if (!ep.open) return;
    if (
      silent &&
      (ep.scrubActive ||
        ep.fsPanActive ||
        isUserEditingForm() ||
        ep.tariffEditorOpen ||
        ep.backupSetupOpen ||
        ep.schedEditDay !== null ||
        ep.schedDirty.heating ||
        ep.schedDirty.dhw ||
        ep.hygieneDirty ||
        ep.dhwAutoDirty)
    ) {
      return;
    }
    if (ep.tab === "solar") await loadSolar(silent);
    else {
      await loadVitocal(silent);
      if (!ep.dhwAutoData || !silent) {
        await loadDhwAuto(true);
      }
      if (!ep.schedData || (ep.vitocalData && ep.vitocalData.live && Object.keys(ep.vitocalData.live.pending_sync || {}).length > 0)) {
        await loadVitocalSchedules(true);
      }
      if (ep.vitocalView === "report" && !ep.reportData) {
        await loadVitocalReport(silent);
      }
    }
  }

  function updateLiveKpiCarouselDom() {
    if (!ep.open || ep.tab !== "solar" || !ep.solarData) return;
    const el = elBody.querySelector("[data-ep-live-kpis]");
    if (!el) return;
    el.innerHTML = renderSolarLiveKpis(ep.solarData.live || {}, ep.solarData.live_kpis || null);
  }

  function startLivePoll() {
    stopLivePoll();
    ep.pollTimer = window.setInterval(() => {
      if (ep.open && !document.hidden) {
        refreshCurrentTab(true).catch(() => {});
      }
    }, 5000);
    ep.kpiTimer = window.setInterval(() => {
      if (
        ep.open &&
        ep.tab === "solar" &&
        !document.hidden &&
        !ep.kpiPaused &&
        Date.now() >= ep.kpiHoldUntil &&
        ep.solarData
      ) {
        ep.kpiIdx = (ep.kpiIdx + 1) % 4;
        updateLiveKpiCarouselDom();
      }
    }, 7000);
  }

  function stopLivePoll() {
    if (ep.pollTimer) {
      window.clearInterval(ep.pollTimer);
      ep.pollTimer = null;
    }
    if (ep.kpiTimer) {
      window.clearInterval(ep.kpiTimer);
      ep.kpiTimer = null;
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
    ep.scrubActive = false;
    setHelpOpen(false);
    elBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";
    if (typeof window.__ohcCloseDrawer === "function") window.__ohcCloseDrawer();
    render();
    refreshCurrentTab(false);
    loadBackupStatus(false);
    startLivePoll();
  }

  function closeEnergyPortal() {
    closeFullscreen();
    ep.open = false;
    ep.scrubActive = false;
    stopLivePoll();
    setHelpOpen(false);
    elBackdrop.classList.add("hidden");
    document.body.style.overflow = "";
  }

  window.openEnergyPortal = openEnergyPortal;
  window.closeEnergyPortal = closeEnergyPortal;
  window.onEnergyPortalWsTick = function (energy) {
    if (!ep.open || ep.tab !== "solar" || !ep.solarData || !energy) return;
    const lv = ep.solarData.live;
    if (!lv) return;
    if (typeof energy.gen24_w === "number") lv.pv.gen24_w = Math.max(0, Math.round(energy.gen24_w));
    if (typeof energy.symo_w === "number") lv.pv.symo_w = Math.max(0, Math.round(energy.symo_w));
    if (typeof energy.gen24_w === "number" && typeof energy.symo_w === "number") {
      lv.pv.total_w = Math.max(0, Math.round(energy.gen24_w + energy.symo_w));
    } else if (typeof energy.pv_w === "number") {
      lv.pv.total_w = Math.max(0, Math.round(energy.pv_w));
    }
    if (typeof energy.grid_w === "number") {
      lv.grid.net_w = Math.round(energy.grid_w);
      lv.grid.import_w = Math.max(0, Math.round(energy.grid_w));
      lv.grid.export_w = Math.max(0, Math.round(-energy.grid_w));
    }
    if (typeof energy.battery_w === "number") {
      lv.battery.net_w = Math.round(energy.battery_w);
      lv.battery.charge_w = Math.max(0, Math.round(-energy.battery_w));
      lv.battery.discharge_w = Math.max(0, Math.round(energy.battery_w));
    }
    if (typeof energy.battery_soc === "number") lv.battery.soc_pct = energy.battery_soc;
    const knownConsumers =
      Math.max(0, Number(lv.load.vitocal_w || 0)) +
      Math.max(0, Number(lv.load.wattpilot_1_w || 0)) +
      Math.max(0, Number(lv.load.wattpilot_2_w || 0));
    if (typeof energy.load_w === "number") {
      lv.load.total_w = Math.max(knownConsumers, Math.round(energy.load_w));
    }
    lv.load.rest_house_w = Math.max(0, Math.round(Number(lv.load.total_w || 0) - knownConsumers));
    if (lv.live_ratios) {
      const loadW = Number(lv.load.total_w || 0);
      const impW = Number(lv.grid.import_w || 0);
      lv.live_ratios.autarky_pct =
        loadW > 5
          ? Math.round(Math.max(0, Math.min(100, (1 - impW / loadW) * 100)) * 10) / 10
          : Number(lv.pv.total_w || 0) > 0
            ? 100
            : 0;
    }
    const flowEl = elBody.querySelector("[data-ep-flow-container]");
    if (flowEl) {
      flowEl.innerHTML = renderSolarFlowSvg(lv);
    }
  };

  // ── Unified Mouse Hover & Touch Scrubbing Engine ──────────────────────────

  function wireChartScrubbers(rootEl = elBody) {
    const wraps = rootEl.querySelectorAll("[data-ep-scrub-chart]");
    wraps.forEach((wrap) => {
      if (wrap.dataset.epFsBound === "1") return;
      const chartId = wrap.dataset.epScrubChart;
      const meta = ep.chartRegistry[chartId];
      if (!meta || !Array.isArray(meta.items) || !meta.items.length) return;
      const svg = wrap.querySelector("svg.ep-chart-svg");
      const line = wrap.querySelector(".ep-cursor-line");
      const dot = wrap.querySelector(".ep-cursor-dot");
      const tip = wrap.querySelector(".ep-chart-tooltip");
      if (!svg || !line || !tip) return;

      let pinnedIdx = null;
      let startX = 0;
      let startY = 0;
      let startTime = 0;
      let activeTouch = false;
      let lastTapTime = 0;
      let lastTapX = 0;
      let lastTapY = 0;
      let tapTimer = null;
      let lastTouchHandledAt = 0;

      function clientToViewBoxX(clientX) {
        const rect = svg.getBoundingClientRect();
        if (!rect.width) return meta.padL;
        return ((clientX - rect.left) / rect.width) * meta.W;
      }

      function nearestIndex(vx) {
        let bestIdx = 0;
        let bestDist = Infinity;
        for (let i = 0; i < meta.items.length; i++) {
          const d = Math.abs(meta.getX(meta.items[i], i) - vx);
          if (d < bestDist) {
            bestDist = d;
            bestIdx = i;
          }
        }
        return bestIdx;
      }

      function showAt(idx) {
        const item = meta.items[idx];
        if (!item) return;
        const vx = meta.getX(item, idx);
        const vy = typeof meta.getY === "function" ? meta.getY(item, idx) : null;
        line.setAttribute("x1", vx.toFixed(1));
        line.setAttribute("x2", vx.toFixed(1));
        line.style.display = "";
        if (dot && vy !== null && Number.isFinite(vy)) {
          dot.setAttribute("cx", vx.toFixed(1));
          dot.setAttribute("cy", vy.toFixed(1));
          dot.style.display = "";
        } else if (dot) {
          dot.style.display = "none";
        }
        tip.innerHTML = meta.formatHtml(item, idx);
        tip.style.display = "block";

        const svgRect = svg.getBoundingClientRect();
        const wrapRect = wrap.getBoundingClientRect();
        const relX = (vx / meta.W) * svgRect.width + (svgRect.left - wrapRect.left);
        const onRightHalf = vx > meta.W * 0.56;
        if (onRightHalf) {
          tip.style.left = "auto";
          tip.style.right = `${Math.max(6, wrapRect.width - relX + 10).toFixed(0)}px`;
        } else {
          tip.style.right = "auto";
          tip.style.left = `${Math.max(6, relX + 10).toFixed(0)}px`;
        }
        tip.style.top = "8px";
      }

      function hideCursor() {
        line.style.display = "none";
        if (dot) dot.style.display = "none";
        tip.style.display = "none";
      }

      svg.addEventListener("dblclick", (ev) => {
        if (Date.now() - lastTouchHandledAt < 450) return;
        if (tapTimer) {
          window.clearTimeout(tapTimer);
          tapTimer = null;
        }
        if (meta.fsKey) {
          ev.preventDefault();
          openFullscreen(meta.fsKey);
        }
      });

      svg.addEventListener("pointerdown", (ev) => {
        if (ev.target && ev.target.closest("button")) return;
        startX = ev.clientX;
        startY = ev.clientY;
        startTime = Date.now();
        if (ev.pointerType !== "mouse") {
          activeTouch = true;
          ep.scrubActive = true;
          const idx = nearestIndex(clientToViewBoxX(ev.clientX));
          showAt(idx);
          try {
            svg.setPointerCapture(ev.pointerId);
          } catch {
            // ignore
          }
        }
      });

      svg.addEventListener("pointermove", (ev) => {
        if (ev.pointerType === "mouse") {
          const idx = nearestIndex(clientToViewBoxX(ev.clientX));
          showAt(idx);
        } else if (activeTouch) {
          const idx = nearestIndex(clientToViewBoxX(ev.clientX));
          showAt(idx);
        }
      });

      svg.addEventListener("pointerup", (ev) => {
        const dx = Math.abs(ev.clientX - startX);
        const dy = Math.abs(ev.clientY - startY);
        const dt = Date.now() - startTime;
        const isTap = dx < 9 && dy < 9 && dt < 380;
        const idx = nearestIndex(clientToViewBoxX(ev.clientX));
        const item = meta.items[idx];
        activeTouch = false;
        ep.scrubActive = false;

        if (isTap && item) {
          const now = Date.now();
          if (ev.pointerType !== "mouse") {
            lastTouchHandledAt = now;
            const isDoubleTap =
              meta.fsKey &&
              now - lastTapTime < 300 &&
              Math.hypot(ev.clientX - lastTapX, ev.clientY - lastTapY) < 28;
            if (isDoubleTap) {
              if (tapTimer) {
                window.clearTimeout(tapTimer);
                tapTimer = null;
              }
              lastTapTime = 0;
              openFullscreen(meta.fsKey);
              return;
            }
            lastTapTime = now;
            lastTapX = ev.clientX;
            lastTapY = ev.clientY;
          }

          if (typeof meta.onTap === "function" && meta.canTap && meta.canTap(item)) {
            if (tapTimer) window.clearTimeout(tapTimer);
            tapTimer = window.setTimeout(() => {
              tapTimer = null;
              meta.onTap(item);
            }, ev.pointerType === "mouse" ? 210 : 245);
            return;
          }
          if (pinnedIdx === idx) {
            pinnedIdx = null;
            hideCursor();
          } else {
            pinnedIdx = idx;
            showAt(idx);
          }
        }
      });

      svg.addEventListener("pointercancel", () => {
        activeTouch = false;
        ep.scrubActive = false;
        if (pinnedIdx === null) hideCursor();
      });

      svg.addEventListener("pointerleave", (ev) => {
        if (ev.pointerType === "mouse" && pinnedIdx === null) {
          hideCursor();
        }
      });
    });
  }

  function wireFsStageInteractions(stageEl) {
    if (!stageEl || stageEl.dataset.epFsStageBound === "1") return;
    stageEl.dataset.epFsStageBound = "1";

    const activePointers = new Map();
    let pinnedIdx = null;
    let isPanning = false;
    let mouseDown = false;
    let startX = 0;
    let startY = 0;
    let startTime = 0;
    let lastClientX = 0;
    let lastTapTime = 0;
    let lastTapX = 0;
    let lastTapY = 0;
    let tapTimer = null;
    let longPressTimer = null;
    let prevPinchDist = 0;
    let lastTouchHandledAt = 0;

    function getLive() {
      const wrap = stageEl.querySelector("[data-ep-scrub-chart]");
      const meta = wrap ? ep.chartRegistry[wrap.dataset.epScrubChart] : null;
      const svg = wrap ? wrap.querySelector("svg.ep-chart-svg") : null;
      const line = wrap ? wrap.querySelector(".ep-cursor-line") : null;
      const dot = wrap ? wrap.querySelector(".ep-cursor-dot") : null;
      const tip = wrap ? wrap.querySelector(".ep-chart-tooltip") : null;
      return { wrap, meta, svg, line, dot, tip };
    }

    function clientToViewBoxX(live, clientX) {
      if (!live.svg || !live.meta) return 0;
      const rect = live.svg.getBoundingClientRect();
      if (!rect.width) return live.meta.padL;
      return ((clientX - rect.left) / rect.width) * live.meta.W;
    }

    function nearestIndex(meta, vx) {
      let bestIdx = 0;
      let bestDist = Infinity;
      for (let i = 0; i < meta.items.length; i++) {
        const d = Math.abs(meta.getX(meta.items[i], i) - vx);
        if (d < bestDist) {
          bestDist = d;
          bestIdx = i;
        }
      }
      return bestIdx;
    }

    function showAt(live, idx) {
      if (!live.meta || !live.line || !live.tip || !live.svg || !live.wrap) return;
      const item = live.meta.items[idx];
      if (!item) return;
      const vx = live.meta.getX(item, idx);
      const vy = typeof live.meta.getY === "function" ? live.meta.getY(item, idx) : null;
      live.line.setAttribute("x1", vx.toFixed(1));
      live.line.setAttribute("x2", vx.toFixed(1));
      live.line.style.display = "";
      if (live.dot && vy !== null && Number.isFinite(vy)) {
        live.dot.setAttribute("cx", vx.toFixed(1));
        live.dot.setAttribute("cy", vy.toFixed(1));
        live.dot.style.display = "";
      } else if (live.dot) {
        live.dot.style.display = "none";
      }
      live.tip.innerHTML = live.meta.formatHtml(item, idx);
      live.tip.style.display = "block";
      const svgRect = live.svg.getBoundingClientRect();
      const wrapRect = live.wrap.getBoundingClientRect();
      const relX = (vx / live.meta.W) * svgRect.width + (svgRect.left - wrapRect.left);
      const onRightHalf = vx > live.meta.W * 0.56;
      if (onRightHalf) {
        live.tip.style.left = "auto";
        live.tip.style.right = `${Math.max(6, wrapRect.width - relX + 10).toFixed(0)}px`;
      } else {
        live.tip.style.right = "auto";
        live.tip.style.left = `${Math.max(6, relX + 10).toFixed(0)}px`;
      }
      live.tip.style.top = "8px";
    }

    function hideCursor(live) {
      if (live.line) live.line.style.display = "none";
      if (live.dot) live.dot.style.display = "none";
      if (live.tip) live.tip.style.display = "none";
    }

    function clearLongPress() {
      if (longPressTimer) {
        window.clearTimeout(longPressTimer);
        longPressTimer = null;
      }
    }

    function setPanState(active) {
      isPanning = active;
      ep.fsPanActive = active;
      stageEl.classList.toggle("is-panning", active);
      if (ep.fsEl) ep.fsEl.classList.toggle("is-panning", active);
      if (!active) ep.fsOverscrollPx = 0;
    }

    function pinchInfo() {
      const pts = Array.from(activePointers.values());
      if (pts.length < 2) return null;
      const dist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
      const midX = (pts[0].x + pts[1].x) / 2;
      return { dist, midX };
    }

    stageEl.addEventListener("dblclick", (ev) => {
      if (Date.now() - lastTouchHandledAt < 450) return;
      if (ev.target && ev.target.closest("button")) return;
      if (tapTimer) {
        window.clearTimeout(tapTimer);
        tapTimer = null;
      }
      ev.preventDefault();
      closeFullscreen();
    });

    stageEl.addEventListener("wheel", (ev) => {
      const live = getLive();
      if (!live.svg || !live.meta) return;
      ev.preventDefault();
      const plotW = Math.max(10, live.meta.W - live.meta.padL - live.meta.padR);
      const vx = clientToViewBoxX(live, ev.clientX);
      const anchorFrac = clamp01((vx - live.meta.padL) / plotW);
      const factor = ev.deltaY < 0 ? 1.22 : 1 / 1.22;
      applyZoomAround(factor, anchorFrac, getActiveFsMinSpan());
    }, { passive: false });

    stageEl.addEventListener("pointerdown", (ev) => {
      if (ev.target && ev.target.closest("button")) return;
      const live = getLive();
      if (!live.svg || !live.meta) return;

      activePointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      lastClientX = ev.clientX;
      startX = ev.clientX;
      startY = ev.clientY;
      startTime = Date.now();
      pinnedIdx = null;

      if (activePointers.size >= 2) {
        clearLongPress();
        if (tapTimer) {
          window.clearTimeout(tapTimer);
          tapTimer = null;
        }
        setPanState(false);
        const p = pinchInfo();
        prevPinchDist = p ? p.dist : 0;
        hideCursor(live);
        return;
      }

      if (ev.pointerType === "mouse") {
        if (ev.button === 0) {
          mouseDown = true;
          setPanState(false);
        }
      } else {
        ep.scrubActive = true;
        const idx = nearestIndex(live.meta, clientToViewBoxX(live, ev.clientX));
        showAt(live, idx);
        clearLongPress();
        longPressTimer = window.setTimeout(() => {
          longPressTimer = null;
          if (activePointers.size === 1 && ep.fsOpen) {
            setPanState(true);
            hideCursor(getLive());
            try {
              if (navigator.vibrate) navigator.vibrate(25);
            } catch {
              // ignore
            }
          }
        }, 300);
      }
      try {
        stageEl.setPointerCapture(ev.pointerId);
      } catch {
        // ignore
      }
    });

    stageEl.addEventListener("pointermove", (ev) => {
      const live = getLive();
      if (!live.svg || !live.meta) return;

      if (activePointers.has(ev.pointerId)) {
        activePointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      }

      if (activePointers.size >= 2) {
        const p = pinchInfo();
        if (p && prevPinchDist > 8 && p.dist > 8) {
          const plotW = Math.max(10, live.meta.W - live.meta.padL - live.meta.padR);
          const vx = clientToViewBoxX(live, p.midX);
          const anchorFrac = clamp01((vx - live.meta.padL) / plotW);
          applyZoomAround(p.dist / prevPinchDist, anchorFrac, getActiveFsMinSpan());
        }
        if (p) prevPinchDist = p.dist;
        return;
      }

      const rect = live.svg.getBoundingClientRect();
      const plotFracW = Math.max(0.2, (live.meta.W - live.meta.padL - live.meta.padR) / Math.max(1, live.meta.W));
      const plotPxW = Math.max(60, rect.width * plotFracW);
      const dxMove = ev.clientX - lastClientX;
      lastClientX = ev.clientX;

      if (ev.pointerType === "mouse") {
        if (mouseDown) {
          if (!isPanning && Math.hypot(ev.clientX - startX, ev.clientY - startY) > 4) {
            setPanState(true);
            hideCursor(live);
          }
          if (isPanning) {
            const span = Math.max(FS_MIN_SPAN, ep.fsZoom.end - ep.fsZoom.start);
            const deltaNorm = (-dxMove / plotPxW) * span;
            panZoomBy(deltaNorm, dxMove);
            return;
          }
        }
        const idx = nearestIndex(live.meta, clientToViewBoxX(live, ev.clientX));
        showAt(live, idx);
        return;
      }

      // Touch / Pen single pointer
      if (isPanning) {
        const span = Math.max(FS_MIN_SPAN, ep.fsZoom.end - ep.fsZoom.start);
        const deltaNorm = (-dxMove / plotPxW) * span;
        panZoomBy(deltaNorm, dxMove);
      } else {
        if (Math.hypot(ev.clientX - startX, ev.clientY - startY) >= 10) {
          clearLongPress();
        }
        const idx = nearestIndex(live.meta, clientToViewBoxX(live, ev.clientX));
        showAt(live, idx);
      }
    });

    function finishPointer(ev) {
      activePointers.delete(ev.pointerId);
      clearLongPress();
      const live = getLive();

      if (activePointers.size < 2) {
        prevPinchDist = 0;
      }
      const wasPanning = isPanning;
      if (ev.pointerType === "mouse") {
        mouseDown = false;
        setPanState(false);
      } else if (activePointers.size === 0) {
        setPanState(false);
        ep.scrubActive = false;
      }

      if (wasPanning) return;
      if (!live.meta || !live.svg) return;

      const dx = Math.abs(ev.clientX - startX);
      const dy = Math.abs(ev.clientY - startY);
      const dt = Date.now() - startTime;
      const isTap = dx < 9 && dy < 9 && dt < 380;
      const idx = nearestIndex(live.meta, clientToViewBoxX(live, ev.clientX));
      const item = live.meta.items[idx];

      if (isTap && item) {
        const now = Date.now();
        if (ev.pointerType !== "mouse") {
          lastTouchHandledAt = now;
          const isDoubleTap =
            now - lastTapTime < 300 &&
            Math.hypot(ev.clientX - lastTapX, ev.clientY - lastTapY) < 28;
          if (isDoubleTap) {
            if (tapTimer) {
              window.clearTimeout(tapTimer);
              tapTimer = null;
            }
            lastTapTime = 0;
            closeFullscreen();
            return;
          }
          lastTapTime = now;
          lastTapX = ev.clientX;
          lastTapY = ev.clientY;
        }
        if (typeof live.meta.onTap === "function" && live.meta.canTap && live.meta.canTap(item)) {
          if (tapTimer) window.clearTimeout(tapTimer);
          tapTimer = window.setTimeout(() => {
            tapTimer = null;
            live.meta.onTap(item);
          }, ev.pointerType === "mouse" ? 210 : 245);
          return;
        }
        if (pinnedIdx === idx) {
          pinnedIdx = null;
          hideCursor(live);
        } else {
          pinnedIdx = idx;
          showAt(live, idx);
        }
      }
    }

    stageEl.addEventListener("pointerup", finishPointer);
    stageEl.addEventListener("pointercancel", (ev) => {
      activePointers.delete(ev.pointerId);
      clearLongPress();
      prevPinchDist = 0;
      mouseDown = false;
      setPanState(false);
      ep.scrubActive = false;
      const live = getLive();
      if (pinnedIdx === null) hideCursor(live);
    });
    stageEl.addEventListener("pointerleave", (ev) => {
      if (ev.pointerType === "mouse" && !mouseDown && pinnedIdx === null) {
        hideCursor(getLive());
      }
    });
  }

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

          <path d="M 300 94 L 300 132" class="ep-flow-line ${pvActive ? "is-pv" : ""}" />
          ${pvActive ? `<path d="M 300 94 L 300 132" class="ep-flow-anim is-pv" style="animation-duration:${spd(pvW)}s"/>` : ""}

          <path d="M 248 165 L 154 165" class="ep-flow-line ${battFlow !== "idle" ? "is-batt" : ""}" />
          ${
            battFlow === "charge"
              ? `<path d="M 248 165 L 154 165" class="ep-flow-anim is-batt" style="animation-duration:${spd(chW)}s"/>`
              : battFlow === "discharge"
                ? `<path d="M 154 165 L 248 165" class="ep-flow-anim is-batt" style="animation-duration:${spd(disW)}s"/>`
                : ""
          }

          <path d="M 352 165 L 446 165" class="ep-flow-line ${gridFlow === "export" ? "is-export" : gridFlow === "import" ? "is-import" : ""}" />
          ${
            gridFlow === "export"
              ? `<path d="M 352 165 L 446 165" class="ep-flow-anim is-export" style="animation-duration:${spd(expW)}s"/>`
              : gridFlow === "import"
                ? `<path d="M 446 165 L 352 165" class="ep-flow-anim is-import" style="animation-duration:${spd(impW)}s"/>`
                : ""
          }

          <path d="M 300 198 L 300 236" class="ep-flow-line ${loadActive ? "is-load" : ""}" />
          ${loadActive ? `<path d="M 300 198 L 300 236" class="ep-flow-anim is-load" style="animation-duration:${spd(loadW)}s"/>` : ""}

          <g transform="translate(200,12)">
            <rect width="200" height="82" rx="16" fill="url(#epPvGrad)" class="ep-node-box ${pvActive ? "is-pv" : ""}"/>
            <text x="100" y="24" text-anchor="middle" class="ep-node-lbl">☀️ PV-Anlage (${esc(String(pv.peak_kwp || 22))} kWp)</text>
            <text x="100" y="51" text-anchor="middle" class="ep-node-val">${esc(fmtW(pvW))}</text>
            <text x="100" y="70" text-anchor="middle" class="ep-node-sub">${esc(pvSub)}</text>
          </g>

          <g transform="translate(14,122)">
            <rect width="140" height="86" rx="16" fill="url(#epBattGrad)" class="ep-node-box ${battFlow !== "idle" ? "is-batt" : ""}"/>
            <text x="70" y="22" text-anchor="middle" class="ep-node-lbl">🔋 BYD HVS 20 kWh</text>
            <text x="70" y="48" text-anchor="middle" class="ep-node-val">${soc !== null ? `${soc} %` : "—"}</text>
            <rect x="20" y="55" width="100" height="7" rx="3.5" class="ep-soc-track"/>
            <rect x="20" y="55" width="${soc !== null ? Math.max(3, Math.min(100, soc)) : 0}" height="7" rx="3.5" class="ep-soc-fill"/>
            <text x="70" y="77" text-anchor="middle" class="ep-node-sub">${esc(battStateTxt)}</text>
          </g>

          <g transform="translate(248,132)">
            <rect width="104" height="66" rx="16" class="ep-node-box is-hub"/>
            <text x="52" y="24" text-anchor="middle" class="ep-node-lbl">⚡ GEN24</text>
            <text x="52" y="42" text-anchor="middle" class="ep-node-sub">${live.backup_mode ? "🚨 NOTSTROM" : "Full-Backup"}</text>
            <text x="52" y="57" text-anchor="middle" class="ep-node-sub">${grid.freq_hz ? `${String(grid.freq_hz).replace(".", ",")} Hz` : "Lokal"}</text>
          </g>

          <g transform="translate(446,122)">
            <rect width="140" height="86" rx="16" fill="url(#epGridGrad)" class="ep-node-box ${gridFlow === "export" ? "is-export" : gridFlow === "import" ? "is-import" : ""}"/>
            <text x="70" y="22" text-anchor="middle" class="ep-node-lbl">🔌 Stromnetz</text>
            <text x="70" y="50" text-anchor="middle" class="ep-node-val">${esc(gridValTxt)}</text>
            <text x="70" y="72" text-anchor="middle" class="ep-node-sub">${esc(gridStateTxt)}</text>
          </g>

          <g transform="translate(200,236)">
            <rect width="200" height="82" rx="16" class="ep-node-box is-load"/>
            <text x="100" y="24" text-anchor="middle" class="ep-node-lbl">🏠 Hausverbrauch gesamt</text>
            <text x="100" y="52" text-anchor="middle" class="ep-node-val">${esc(fmtW(loadW))}</text>
            <text x="100" y="71" text-anchor="middle" class="ep-node-sub">Autarkie live: ${esc(fmtPct(live.live_ratios && live.live_ratios.autarky_pct))}</text>
          </g>
        </svg>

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

  // ── Pure-SVG Offline Charts with Unified Scrubbing & Right Axes ───────────
  // Original Fronius Solar.web color palette + Coral-Orange (#f97316) for Vitocal (v1.42.0)
  const SOLAR_COLORS = {
    directPv: "#ecd05b",      // Solar.web Gelb (Direkt-PV)
    wattpilot: "#9b6bb5",     // Solar.web Lila (Wattpilot 1+2)
    vitocal: "#f97316",       // Korall-Orange (Vitocal + Vitotrans)
    byd: "#82be66",           // Solar.web Hellgrün (BYD Laden / Entladen)
    grid: "#949494",          // Solar.web Grau (Einspeisung / Netzbezug)
    loadLine: "#5b9bd5",      // Solar.web Blau (Hausverbrauchslinie / Rest-Haus)
    socLine: "#5ea844",       // Solar.web Grün (BYD SoC 0–100 %)
    profitSavings: "#74b451", // Solar.web Rentabilitäts-Grün
    profitFeedin: "#ecd05b",  // Solar.web Einspeise-Gelb
    gridCost: "#949494",      // Solar.web Grau (Netzkosten)
  };

  function niceAxisMax(val, isEuro = false) {
    const v = Math.max(0.1, Number(val || 0));
    if (isEuro) {
      if (v <= 5) return Math.max(1, Math.ceil(v));
      if (v <= 20) return Math.ceil(v / 5) * 5;
      if (v <= 100) return Math.ceil(v / 20) * 20;
      if (v <= 500) return Math.ceil(v / 100) * 100;
      return Math.ceil(v / 500) * 500;
    }
    if (v <= 10) return Math.ceil(v / 2) * 2;
    if (v <= 25) return Math.ceil(v / 5) * 5;
    if (v <= 100) return Math.ceil(v / 25) * 25;
    if (v <= 500) return Math.ceil(v / 100) * 100;
    if (v <= 2000) return Math.ceil(v / 400) * 400;
    return Math.ceil(v / 500) * 500;
  }

  function padMonthDays(days, ym, daysInMonth, forecastBars) {
    if (!ym || !daysInMonth) return days || [];
    const byDate = {};
    (days || []).forEach((d) => {
      if (d && d.date) byDate[String(d.date).slice(0, 10)] = d;
    });
    const fc = forecastBars && typeof forecastBars === "object" ? forecastBars : {};
    const out = [];
    for (let day = 1; day <= daysInMonth; day++) {
      const dd = String(day).padStart(2, "0");
      const iso = `${ym}-${dd}`;
      const existing = byDate[iso];
      const fcKwh = Number(fc[iso] || 0);
      if (existing) {
        out.push({ ...existing, _forecast_kwh: fcKwh > 0 ? fcKwh : 0 });
      } else {
        out.push({
          date: iso,
          pv_kwh: 0,
          load_kwh: 0,
          grid_export_kwh: 0,
          grid_import_kwh: 0,
          batt_charge_kwh: 0,
          batt_discharge_kwh: 0,
          ev_kwh: 0,
          ev_total_kwh: 0,
          vitocal_total_kwh: 0,
          rest_total_kwh: 0,
          ev_pv_kwh: 0,
          vitocal_pv_kwh: 0,
          direct_rest_pv_kwh: 0,
          _empty: true,
          _forecast_kwh: fcKwh > 0 ? fcKwh : 0,
        });
      }
    }
    return out;
  }

  function renderSolarDayCurveSvg(points, opts = {}) {
    if (!Array.isArray(points) || points.length < 2) {
      return `<div class="ep-empty-chart">Für diesen Tag sind noch keine 5-Minuten-Kurvendaten in der lokalen Datenbank vorhanden. (Laufende Tage werden automatisch alle 5 Min. lokal mitgeschnitten.)</div>`;
    }
    const isFs = Boolean(opts.fullscreen);
    const rawPersp = ep.solarPerspective || "production";
    const persp = rawPersp === "consumption" || rawPersp === "consumers" ? rawPersp : "production";

    const W = opts.width || 640;
    const H = opts.height || 245;
    const padL = 48;
    const padR = 42; // Dedicated right axis for BYD SoC (0–100 %)
    const padT = 16;
    const padB = 28;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const vStart = clamp01(opts.viewStart ?? 0);
    const vEnd = Math.max(vStart + 0.01, clamp01(opts.viewEnd ?? 1));
    const mStart = vStart * 1440;
    const mEnd = vEnd * 1440;
    const mSpan = Math.max(15, mEnd - mStart);

    let hasEv = false;
    let hasVit = false;
    const parsed = points.map((p) => {
      const dt = new Date(p.ts_utc);
      const mins = dt.getHours() * 60 + dt.getMinutes();
      const timeLabel = `${String(dt.getHours()).padStart(2, "0")}:${String(dt.getMinutes()).padStart(2, "0")}`;
      const pv = Math.max(0, Number(p.pv_w || 0));
      const ld = Math.max(0, Number(p.load_w || 0));
      const exp = Math.max(0, Number(p.grid_export_w || 0));
      const imp = Math.max(0, Number(p.grid_import_w || 0));
      const bCh = Math.max(0, Number(p.batt_charge_w || 0));
      const bDis = Math.max(0, Number(p.batt_discharge_w || 0));
      const ev = Math.max(0, Number(p.ev_w || 0));
      const vit = Math.max(0, Number(p.vitocal_w || 0));
      if (ev > 25) hasEv = true;
      if (vit > 25) hasVit = true;

      // Proportional source mix for house consumption
      const dirPv = Math.max(0, pv - exp - bCh);
      const srcTot = dirPv + bDis + imp;
      const fPv = srcTot > 1 ? dirPv / srcTot : 0;

      // Consumers capped gently to load
      let evW = ev;
      let vitW = vit;
      if (ld > 0 && evW + vitW > ld) {
        const sc = ld / (evW + vitW);
        evW *= sc;
        vitW *= sc;
      }
      const restW = Math.max(0, ld - evW - vitW);

      // PV share per consumer (for Production stacked areas)
      let evPv = evW * fPv;
      let vitPv = vitW * fPv;
      if (evPv + vitPv > dirPv && evPv + vitPv > 1e-3) {
        const sc = dirPv / (evPv + vitPv);
        evPv *= sc;
        vitPv *= sc;
      }
      const dirRestPv = Math.max(0, dirPv - evPv - vitPv);

      return {
        mins,
        timeLabel,
        pv,
        ld,
        exp,
        imp,
        bCh,
        bDis,
        ev: evW,
        vit: vitW,
        restW,
        dirPv,
        dirRestPv,
        evPv,
        vitPv,
        soc: typeof p.batt_soc_pct === "number" ? Number(p.batt_soc_pct) : null,
      };
    });

    const vis = parsed.filter((p) => p.mins >= mStart && p.mins <= mEnd);
    const scalePts = vis.length >= 1 ? vis : parsed;
    let maxW = 1000;
    scalePts.forEach((p) => {
      const prodTop = p.dirRestPv + p.evPv + p.vitPv + p.bCh + p.exp;
      const consTop = p.dirPv + p.bDis + p.imp;
      const csmTop = p.restW + p.vit + p.ev;
      maxW = Math.max(maxW, p.pv, p.ld, prodTop, consTop, csmTop);
    });
    const yMax = maxW <= 4000 ? Math.ceil(maxW / 1000) * 1000 : Math.ceil(maxW / 4000) * 4000;
    const xOf = (m) => padL + ((m - mStart) / mSpan) * plotW;
    const yOf = (v) => padT + plotH - (Math.max(0, v) / yMax) * plotH;
    const ySoc = (s) => padT + plotH - (Math.max(0, Math.min(100, s)) / 100) * plotH;

    // Helper: build stacked area polygon between bottom(p) and top(p)
    const stackedBand = (lowFn, highFn, fill, opacity = 0.88) => {
      let hasAny = false;
      for (let i = 0; i < parsed.length; i++) {
        if (highFn(parsed[i]) - lowFn(parsed[i]) > 2) {
          hasAny = true;
          break;
        }
      }
      if (!hasAny) return "";
      const upper = parsed.map((p) => `${xOf(p.mins).toFixed(1)},${yOf(highFn(p)).toFixed(1)}`).join(" ");
      const lower = parsed
        .slice()
        .reverse()
        .map((p) => `${xOf(p.mins).toFixed(1)},${yOf(lowFn(p)).toFixed(1)}`)
        .join(" ");
      return `<polygon points="${upper} ${lower}" fill="${fill}" fill-opacity="${opacity}"/>`;
    };

    const poly = (fn) => parsed.map((p) => `${xOf(p.mins).toFixed(1)},${yOf(fn(p)).toFixed(1)}`).join(" ");

    let bandsHtml = "";
    let linesHtml = "";
    let legendHtml = "";

    if (persp === "consumption") {
      // Original Solar.web VERBRAUCH: Gelb (Direkt PV) -> Hellgrün (BYD) -> Grau (Netz)
      bandsHtml = [
        stackedBand(() => 0, (p) => p.dirPv, SOLAR_COLORS.directPv, 0.9),
        stackedBand((p) => p.dirPv, (p) => p.dirPv + p.bDis, SOLAR_COLORS.byd, 0.9),
        stackedBand((p) => p.dirPv + p.bDis, (p) => p.dirPv + p.bDis + p.imp, SOLAR_COLORS.grid, 0.78),
      ].join("");
      linesHtml = `<polyline points="${poly((p) => p.ld)}" fill="none" stroke="${SOLAR_COLORS.loadLine}" stroke-width="1.8"/>`;
      legendHtml = `
        <span><i style="background:${SOLAR_COLORS.directPv}"></i>Direkt von PV</span>
        <span><i style="background:${SOLAR_COLORS.byd}"></i>Aus Batterie (BYD)</span>
        <span><i style="background:${SOLAR_COLORS.grid}"></i>Vom Netz bezogen</span>
        <span><i style="background:${SOLAR_COLORS.loadLine}"></i>Hausverbrauch</span>
        <span><i style="background:${SOLAR_COLORS.socLine}"></i>BYD SoC (%)</span>
      `;
    } else if (persp === "consumers") {
      // NEU: VERBRAUCHER: Blau (Rest-Haus) -> Orange (Vitocal) -> Lila (Wattpilot 1+2)
      bandsHtml = [
        stackedBand(() => 0, (p) => p.restW, SOLAR_COLORS.loadLine, 0.65),
        stackedBand((p) => p.restW, (p) => p.restW + p.vit, SOLAR_COLORS.vitocal, 0.9),
        stackedBand((p) => p.restW + p.vit, (p) => p.restW + p.vit + p.ev, SOLAR_COLORS.wattpilot, 0.92),
      ].join("");
      linesHtml = `<polyline points="${poly((p) => p.pv)}" fill="none" stroke="${SOLAR_COLORS.directPv}" stroke-width="1.8" stroke-dasharray="4 3"/>`;
      legendHtml = `
        <span><i style="background:${SOLAR_COLORS.loadLine}"></i>Rest-Haushalt</span>
        <span><i style="background:${SOLAR_COLORS.vitocal}"></i>Heizung (Vitocal + Vitotrans)</span>
        <span><i style="background:${SOLAR_COLORS.wattpilot}"></i>Wattpilot 1+2</span>
        <span><i style="background:${SOLAR_COLORS.directPv}"></i>PV-Erzeugung</span>
        <span><i style="background:${SOLAR_COLORS.socLine}"></i>BYD SoC (%)</span>
      `;
    } else {
      // Original Solar.web PRODUKTION: Gelb (Direkt-Rest) -> Lila (Wattpilot PV) -> Orange (Vitocal PV) -> Hellgrün (in BYD) -> Grau (Einspeisung) + Hausverbrauch-Linie (Blau)
      bandsHtml = [
        stackedBand(() => 0, (p) => p.dirRestPv, SOLAR_COLORS.directPv, 0.92),
        stackedBand((p) => p.dirRestPv, (p) => p.dirRestPv + p.evPv, SOLAR_COLORS.wattpilot, 0.92),
        stackedBand((p) => p.dirRestPv + p.evPv, (p) => p.dirRestPv + p.evPv + p.vitPv, SOLAR_COLORS.vitocal, 0.92),
        stackedBand((p) => p.dirRestPv + p.evPv + p.vitPv, (p) => p.dirRestPv + p.evPv + p.vitPv + p.bCh, SOLAR_COLORS.byd, 0.9),
        stackedBand(
          (p) => p.dirRestPv + p.evPv + p.vitPv + p.bCh,
          (p) => p.dirRestPv + p.evPv + p.vitPv + p.bCh + p.exp,
          SOLAR_COLORS.grid,
          0.78
        ),
      ].join("");
      linesHtml = `<polyline points="${poly((p) => p.ld)}" fill="none" stroke="${SOLAR_COLORS.loadLine}" stroke-width="1.8"/>`;
      legendHtml = `
        <span><i style="background:${SOLAR_COLORS.directPv}"></i>Direkt verbraucht</span>
        ${hasEv ? `<span><i style="background:${SOLAR_COLORS.wattpilot}"></i>Wattpilot (PV)</span>` : ""}
        ${hasVit ? `<span><i style="background:${SOLAR_COLORS.vitocal}"></i>Vitocal (PV)</span>` : ""}
        <span><i style="background:${SOLAR_COLORS.byd}"></i>In BYD gespeichert</span>
        <span><i style="background:${SOLAR_COLORS.grid}"></i>Einspeisung</span>
        <span><i style="background:${SOLAR_COLORS.loadLine}"></i>Hausverbrauch</span>
        <span><i style="background:${SOLAR_COLORS.socLine}"></i>BYD SoC (%)</span>
      `;
    }

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => {
      const v = yMax * f;
      const y = yOf(v);
      const socTick = Math.round(f * 100);
      return `
        <line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" class="ep-grid-line"/>
        <text x="${padL - 6}" y="${(y + 4).toFixed(1)}" text-anchor="end" class="ep-axis-lbl">${(v / 1000).toFixed(v >= 10000 ? 0 : 1)} kW</text>
        <text x="${W - padR + 6}" y="${(y + 4).toFixed(1)}" text-anchor="start" class="ep-axis-lbl is-soc-lbl">${socTick} %</text>
      `;
    });

    const stepMin = mSpan > 780 ? 240 : mSpan > 380 ? 120 : mSpan > 180 ? 60 : mSpan > 80 ? 30 : 15;
    const xTicks = [];
    const firstTick = Math.ceil(mStart / stepMin) * stepMin;
    for (let m = firstTick; m <= mEnd + 0.01; m += stepMin) {
      const x = xOf(m);
      const hh = Math.floor(m / 60);
      const mm = Math.round(m % 60);
      const lbl = `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
      xTicks.push(`<text x="${x.toFixed(1)}" y="${H - 8}" text-anchor="middle" class="ep-axis-lbl">${lbl}</text>`);
    }

    const socPts = parsed.filter((p) => p.soc !== null);
    const socPath =
      socPts.length >= 2
        ? `<polyline points="${socPts
            .map((p) => `${xOf(p.mins).toFixed(1)},${ySoc(p.soc).toFixed(1)}`)
            .join(" ")}" fill="none" stroke="${SOLAR_COLORS.socLine}" stroke-width="2.2"/>`
        : "";

    const chartId = registerChart({
      W,
      H,
      padL,
      padR,
      padT,
      padB,
      fsKey: "solar",
      isFs,
      minSpan: FS_MIN_SPAN,
      items: vis.length ? vis : parsed,
      getX: (p) => xOf(p.mins),
      getY: (p) => (p.soc !== null ? ySoc(p.soc) : yOf(p.pv)),
      formatHtml: (p) => `
        <div class="ep-tt-head">${esc(p.timeLabel)} Uhr</div>
        <div class="ep-tt-row"><i style="background:${SOLAR_COLORS.directPv}"></i><span>PV-Erzeugung</span><strong>${esc(fmtW(p.pv))}</strong></div>
        <div class="ep-tt-row"><i style="background:${SOLAR_COLORS.loadLine}"></i><span>Hausverbrauch</span><strong>${esc(fmtW(p.ld))}</strong></div>
        ${p.vit > 5 || hasVit ? `<div class="ep-tt-row"><i style="background:${SOLAR_COLORS.vitocal}"></i><span>Vitocal (Heizung)</span><strong>${esc(fmtW(p.vit))}</strong></div>` : ""}
        ${p.ev > 5 || hasEv ? `<div class="ep-tt-row"><i style="background:${SOLAR_COLORS.wattpilot}"></i><span>Wattpilot 1+2</span><strong>${esc(fmtW(p.ev))}</strong></div>` : ""}
        ${p.bCh > 5 ? `<div class="ep-tt-row"><i style="background:${SOLAR_COLORS.byd}"></i><span>In BYD geladen</span><strong>${esc(fmtW(p.bCh))}</strong></div>` : ""}
        ${p.bDis > 5 ? `<div class="ep-tt-row"><i style="background:${SOLAR_COLORS.byd}"></i><span>Aus BYD entladen</span><strong>${esc(fmtW(p.bDis))}</strong></div>` : ""}
        ${p.imp > 5 ? `<div class="ep-tt-row"><i style="background:${SOLAR_COLORS.grid}"></i><span>Netzbezug</span><strong>${esc(fmtW(p.imp))}</strong></div>` : ""}
        ${p.exp > 5 ? `<div class="ep-tt-row"><i style="background:${SOLAR_COLORS.grid}"></i><span>Einspeisung</span><strong>${esc(fmtW(p.exp))}</strong></div>` : ""}
        <div class="ep-tt-row"><i style="background:${SOLAR_COLORS.socLine}"></i><span>BYD SoC</span><strong>${p.soc !== null ? `${Math.round(p.soc)} %` : "—"}</strong></div>
      `,
    }, isFs);

    const clipId = `ep-clip-${chartId}`;
    return `
      <div class="ep-chart-wrap ${isFs ? "is-fs" : ""}" data-ep-scrub-chart="${chartId}">
        ${!isFs ? `<button type="button" class="ep-fs-btn" data-ep-fs-open="solar" title="Vollbild &amp; Zoom (oder Doppelklick)">⛶</button>` : ""}
        <svg class="ep-chart-svg" viewBox="0 0 ${W} ${H}">
          <defs><clipPath id="${clipId}"><rect x="${padL}" y="${padT}" width="${plotW}" height="${plotH}"/></clipPath></defs>
          ${yTicks.join("")}
          ${xTicks.join("")}
          <g clip-path="url(#${clipId})">
            ${bandsHtml}
            ${linesHtml}
            ${socPath}
          </g>
          <line class="ep-cursor-line" x1="0" y1="${padT}" x2="0" y2="${padT + plotH}" style="display:none"/>
          <circle class="ep-cursor-dot" cx="0" cy="0" r="4" fill="${SOLAR_COLORS.socLine}" style="display:none"/>
        </svg>
        <div class="ep-chart-tooltip" style="display:none"></div>
        <div class="ep-legend">
          ${legendHtml}
        </div>
      </div>
    `;
  }

  function renderSolarBarChartSvg(items, labelFn, clickRange = null, opts = {}) {
    const paddedItems =
      clickRange === "day" && opts.ym && opts.daysInMonth
        ? padMonthDays(items, opts.ym, opts.daysInMonth, opts.forecastBars)
        : items;

    if (!Array.isArray(paddedItems) || !paddedItems.length) {
      return `<div class="ep-empty-chart">Für diesen Zeitraum liegen noch keine historischen Daten vor.</div>`;
    }
    const isFs = Boolean(opts.fullscreen);
    const persp = ep.solarPerspective || "production";
    const isEuro = persp === "profitability" || persp === "costs";
    const W = opts.width || 640;
    const H = opts.height || 240;
    const padL = 54;
    const padR = 14;
    const padT = 16;
    const padB = 30;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    let anyEvPv = false;
    let anyVitPv = false;
    let anyForecast = false;

    const extractSegments = (it) => {
      const pv = Math.max(0, Number(it.pv_kwh || 0));
      const load = Math.max(0, Number(it.load_kwh || 0));
      const exp = Math.max(0, Number(it.grid_export_kwh || 0));
      const imp = Math.max(0, Number(it.grid_import_kwh || 0));
      const bCh = Math.max(0, Number(it.batt_charge_kwh || 0));
      const bDis = Math.max(0, Number(it.batt_discharge_kwh || 0));
      const dirProd = it.direct_prod_kwh !== undefined && it.direct_prod_kwh !== null
        ? Math.max(0, Number(it.direct_prod_kwh))
        : Math.max(0, pv - exp - bCh);
      const dirCons = it.direct_cons_kwh !== undefined && it.direct_cons_kwh !== null
        ? Math.max(0, Number(it.direct_cons_kwh))
        : Math.max(0, load > 0 ? load - imp - bDis : dirProd);
      const evPv = Math.max(0, Number(it.ev_pv_kwh || 0));
      const vitPv = Math.max(0, Number(it.vitocal_pv_kwh || 0));
      const dirRestPv = it.direct_rest_pv_kwh !== undefined && it.direct_rest_pv_kwh !== null
        ? Math.max(0, Number(it.direct_rest_pv_kwh))
        : Math.max(0, dirProd - evPv - vitPv);
      const evTot = Math.max(0, Number(it.ev_total_kwh ?? it.ev_kwh ?? 0));
      const vitTot = Math.max(0, Number(it.vitocal_total_kwh || 0));
      const restTot = it.rest_total_kwh !== undefined && it.rest_total_kwh !== null
        ? Math.max(0, Number(it.rest_total_kwh))
        : Math.max(0, load - evTot - vitTot);
      const feedEur = it.feedin_revenue_eur !== undefined && it.feedin_revenue_eur !== null
        ? Math.max(0, Number(it.feedin_revenue_eur))
        : Math.max(0, exp * Number(it.tariff_export_eur || 0.1115));
      const savEur = it.savings_eur !== undefined && it.savings_eur !== null
        ? Math.max(0, Number(it.savings_eur))
        : Math.max(0, Number(it.self_consumption_kwh || 0) * Number(it.tariff_import_eur || 0.2551));
      const costEur = it.grid_cost_eur !== undefined && it.grid_cost_eur !== null
        ? Math.max(0, Number(it.grid_cost_eur))
        : Math.max(0, imp * Number(it.tariff_import_eur || 0.2551));
      const fcKwh = persp === "production" ? Math.max(0, Number(it._forecast_kwh || 0)) : 0;

      if (evPv > 0.05) anyEvPv = true;
      if (vitPv > 0.05) anyVitPv = true;
      if (fcKwh > 0.05) anyForecast = true;

      const meta = {
        pv,
        load,
        dirProd,
        dirCons,
        bCh,
        bDis,
        exp,
        imp,
        evTot,
        vitTot,
        restTot,
        feedEur,
        savEur,
        costEur,
        fcKwh,
        rev: Number(it.revenue_eur || 0),
      };

      if (persp === "consumption") {
        // Original Solar.web VERBRAUCH: Gelb (Direkt PV) -> Hellgrün (BYD) -> Grau (Netz)
        return {
          total: dirCons + bDis + imp,
          fcKwh: 0,
          segs: [
            { val: dirCons, color: SOLAR_COLORS.directPv, label: "Direkt von PV" },
            { val: bDis, color: SOLAR_COLORS.byd, label: "Aus Batterie (BYD)" },
            { val: imp, color: SOLAR_COLORS.grid, label: "Vom Netz bezogen" },
          ],
          meta,
        };
      }
      if (persp === "consumers") {
        // NEU: VERBRAUCHER: Blau (Rest-Haus) -> Orange (Vitocal) -> Lila (Wattpilot 1+2)
        return {
          total: restTot + vitTot + evTot,
          fcKwh: 0,
          segs: [
            { val: restTot, color: SOLAR_COLORS.loadLine, label: "Rest-Haushalt" },
            { val: vitTot, color: SOLAR_COLORS.vitocal, label: "Heizung (Vitocal + Vitotrans)" },
            { val: evTot, color: SOLAR_COLORS.wattpilot, label: "Wattpilot 1+2" },
          ],
          meta,
        };
      }
      if (persp === "profitability") {
        // Original Solar.web RENTABILITÄT: Grün (Ersparnis) -> Gelb (Einspeisung)
        return {
          total: feedEur + savEur,
          fcKwh: 0,
          segs: [
            { val: savEur, color: SOLAR_COLORS.profitSavings, label: "Ersparnis (Eigenverbrauch)" },
            { val: feedEur, color: SOLAR_COLORS.profitFeedin, label: "Ertrag (Einspeisung)" },
          ],
          meta,
        };
      }
      if (persp === "costs") {
        return {
          total: savEur + costEur,
          fcKwh: 0,
          segs: [
            { val: savEur, color: SOLAR_COLORS.profitSavings, label: "Ersparnis (Direkt & BYD)" },
            { val: costEur, color: SOLAR_COLORS.gridCost, label: "Netzbezugskosten" },
          ],
          meta,
        };
      }
      // Default: Original Solar.web PRODUKTION: Gelb (Direkt-Rest) -> Lila (Wattpilot PV) -> Orange (Vitocal PV) -> Hellgrün (BYD) -> Grau (Einspeisung)
      return {
        total: Math.max(dirRestPv + evPv + vitPv + bCh + exp, fcKwh),
        actualTotal: dirRestPv + evPv + vitPv + bCh + exp,
        fcKwh,
        segs: [
          { val: dirRestPv, color: SOLAR_COLORS.directPv, label: "Direkt verbraucht" },
          { val: evPv, color: SOLAR_COLORS.wattpilot, label: "Wattpilot (PV)" },
          { val: vitPv, color: SOLAR_COLORS.vitocal, label: "Vitocal (PV)" },
          { val: bCh, color: SOLAR_COLORS.byd, label: "In Batterie (BYD)" },
          { val: exp, color: SOLAR_COLORS.grid, label: "Ins Netz eingespeist" },
        ],
        meta,
      };
    };

    const computedAll = paddedItems.map((it) => ({ it, ...extractSegments(it) }));
    const nAll = computedAll.length;
    const vStart = clamp01(opts.viewStart ?? 0);
    const vEnd = Math.max(vStart + 0.01, clamp01(opts.viewEnd ?? 1));
    const i0 = Math.max(0, Math.min(nAll - 1, Math.floor(vStart * nAll)));
    const i1 = Math.max(i0 + 1, Math.min(nAll, Math.ceil(vEnd * nAll)));
    const computed = computedAll.slice(i0, i1);

    let maxV = isEuro ? 1 : 5;
    computed.forEach((c) => {
      maxV = Math.max(maxV, c.total);
    });
    const yMax = niceAxisMax(maxV, isEuro);
    const step = plotW / computed.length;
    const barW = Math.max(5, Math.min(46, step * 0.64));

    const yTicks = [0, 0.2, 0.4, 0.6, 0.8, 1].map((f) => {
      const v = yMax * f;
      const y = padT + plotH - f * plotH;
      const lbl = isEuro
        ? `${Number.isInteger(v) ? v.toLocaleString("de-DE") : v.toFixed(1).replace(".", ",")} €`
        : yMax >= 5000
          ? `${(v / 1000).toFixed(1)} MWh`
          : `${Math.round(v)} kWh`;
      return `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" class="ep-grid-line"/>
              <text x="${padL - 6}" y="${(y + 4).toFixed(1)}" text-anchor="end" class="ep-axis-lbl">${lbl}</text>`;
    });

    const chartId = registerChart({
      W,
      H,
      padL,
      padR,
      padT,
      padB,
      fsKey: "solar",
      isFs,
      minSpan: nAll > 2 ? Math.max(FS_MIN_SPAN, Math.min(1, 2 / nAll)) : 1,
      items: computed,
      getX: (_c, idx) => padL + idx * step + step / 2,
      getY: (c) => padT + plotH - (c.total / yMax) * plotH,
      canTap: (c) => Boolean(clickRange && !c.it._empty && (c.it.date || c.it.ym || c.it.year)),
      onTap: (c) => {
        const targetDate = c.it.date || (c.it.ym ? `${c.it.ym}-01` : `${c.it.year}-01-01`);
        if (clickRange && !c.it._empty && targetDate) {
          ep.solarRange = clickRange;
          ep.solarDate = targetDate;
          if (ep.fsOpen) ep.fsZoom = { start: 0, end: 1 };
          loadSolar(false);
        }
      },
      formatHtml: (c) => {
        const lbl = labelFn(c.it);
        const m = c.meta;
        const headerTitle = c.it.date || c.it.ym || c.it.year || lbl;
        const visibleSegs = c.segs.filter((sg) => sg.val > 0.01);
        return `
          <div class="ep-tt-head">${esc(headerTitle)}</div>
          ${visibleSegs.map((sg) => `<div class="ep-tt-row"><i style="background:${sg.color}"></i><span>${esc(sg.label)}</span><strong>${esc(isEuro ? fmtEur(sg.val) : fmtKwh(sg.val, 1))}</strong></div>`).join("")}
          ${m.fcKwh > 0.05 ? `<div class="ep-tt-row"><i style="background:${SOLAR_COLORS.directPv}"></i><span>☀️ PV-Prognose</span><strong>${esc(fmtKwh(m.fcKwh, 1))}</strong></div>` : ""}
          ${!c.it._empty ? `
            <div class="ep-tt-sep"></div>
            <div class="ep-tt-row"><span>PV-Ertrag / Haus</span><strong>${esc(fmtKwh(m.pv, 1))} / ${esc(fmtKwh(m.load, 1))}</strong></div>
            <div class="ep-tt-row"><span>BYD Lad / Entl</span><strong>${esc(fmtKwh(m.bCh, 1))} / ${esc(fmtKwh(m.bDis, 1))}</strong></div>
            <div class="ep-tt-row"><span>Rentabilität</span><strong>${esc(fmtEur(m.rev))}</strong></div>
          ` : ""}
        `;
      },
    }, isFs);

    const hatchId = `ep-hatch-pv-${chartId}`;
    const bars = computed.map((c, idx) => {
      const cx = padL + idx * step + step / 2;
      const base = padT + plotH;
      let accY = base;
      const rects = c.segs
        .map((sg) => {
          const h = (sg.val / yMax) * plotH;
          if (h <= 0.15) return "";
          accY -= h;
          return `<rect x="${(cx - barW / 2).toFixed(1)}" y="${accY.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="1.2" fill="${sg.color}"/>`;
        })
        .join("");

      // Hatched PV forecast bar (if forecast exceeds actual production or empty future day)
      let fcRect = "";
      if (c.fcKwh > 0.05) {
        const actualH = ((c.actualTotal || 0) / yMax) * plotH;
        const fcH = (c.fcKwh / yMax) * plotH;
        if (fcH > actualH + 1) {
          const topY = base - fcH;
          const remH = fcH - actualH;
          fcRect = `<rect x="${(cx - barW / 2).toFixed(1)}" y="${topY.toFixed(1)}" width="${barW.toFixed(1)}" height="${remH.toFixed(1)}" rx="1.2" fill="url(#${hatchId})" stroke="${SOLAR_COLORS.directPv}" stroke-width="0.9"/>`;
        }
      }

      const lbl = labelFn(c.it);
      const showLbl =
        computed.length <= 16
          ? true
          : idx % (computed.length > 26 ? 2 : 1) === 0 || idx === computed.length - 1;
      const canDrill = Boolean(clickRange && !c.it._empty && (c.it.date || c.it.ym || c.it.year));
      return `
        <g style="${canDrill ? "cursor:pointer" : ""}">
          ${fcRect}
          ${rects}
          ${showLbl ? `<text x="${cx.toFixed(1)}" y="${H - 8}" text-anchor="middle" class="ep-axis-lbl">${esc(lbl)}</text>` : ""}
        </g>
      `;
    });

    const legendSegs = computed[0].segs.filter((sg) => {
      if (persp === "production" && sg.label === "Wattpilot (PV)") return anyEvPv;
      if (persp === "production" && sg.label === "Vitocal (PV)") return anyVitPv;
      return true;
    });
    const legendItems = legendSegs.map(
      (sg) => `<span><i style="background:${sg.color}"></i>${esc(sg.label)}</span>`
    );
    if (anyForecast && persp === "production") {
      legendItems.push(`<span><i style="background:repeating-linear-gradient(-45deg,#ecd05b,#ecd05b 2px,transparent 2px,transparent 4px);border:1px solid #ecd05b"></i>PV-Prognose</span>`);
    }

    return `
      <div class="ep-chart-wrap ${isFs ? "is-fs" : ""}" data-ep-scrub-chart="${chartId}">
        ${!isFs ? `<button type="button" class="ep-fs-btn" data-ep-fs-open="solar" title="Vollbild &amp; Zoom (oder Doppelklick)">⛶</button>` : ""}
        <svg class="ep-chart-svg" viewBox="0 0 ${W} ${H}">
          <defs>
            <pattern id="${hatchId}" width="6" height="6" patternTransform="rotate(45 0 0)" patternUnits="userSpaceOnUse">
              <line x1="0" y1="0" x2="0" y2="6" stroke="${SOLAR_COLORS.directPv}" stroke-width="3.2"/>
            </pattern>
          </defs>
          ${yTicks.join("")}
          ${bars.join("")}
          <line class="ep-cursor-line" x1="0" y1="${padT}" x2="0" y2="${padT + plotH}" style="display:none"/>
          <circle class="ep-cursor-dot" cx="0" cy="0" r="3.5" fill="#fff" style="display:none"/>
        </svg>
        <div class="ep-chart-tooltip" style="display:none"></div>
        <div class="ep-legend">
          ${legendItems.join("")}
          ${clickRange ? `<span class="ep-legend-hint">· Antippen zum Reinzoomen</span>` : ""}
        </div>
      </div>
    `;
  }

  function renderVitocalDayCurveSvg(points, opts = {}) {
    if (!Array.isArray(points) || points.length < 2) {
      return `<div class="ep-empty-chart">5-Minuten-Verlauf für diesen Tag wird automatisch lokal aufgezeichnet.</div>`;
    }
    const isFs = Boolean(opts.fullscreen);
    const W = opts.width || 640;
    const H = opts.height || 230;
    const padL = 48;
    const padR = 42;
    const padT = 16;
    const padB = 28;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const vStart = clamp01(opts.viewStart ?? 0);
    const vEnd = Math.max(vStart + 0.01, clamp01(opts.viewEnd ?? 1));
    const mStart = vStart * 1440;
    const mEnd = vEnd * 1440;
    const mSpan = Math.max(15, mEnd - mStart);

    const parsed = points.map((p) => {
      const dt = new Date(p.ts_utc);
      const mins = dt.getHours() * 60 + dt.getMinutes();
      const timeLabel = `${String(dt.getHours()).padStart(2, "0")}:${String(dt.getMinutes()).padStart(2, "0")}`;
      const th = Math.max(0, Number(p.thermal_w || 0));
      const el = Math.max(0, Number(p.elec_w || 0));
      return {
        mins,
        timeLabel,
        th,
        el,
        cop: typeof p.cop === "number" ? Number(p.cop) : null,
        outdoor: typeof p.outdoor_c === "number" ? Number(p.outdoor_c) : null,
        flow: typeof p.flow_c === "number" ? Number(p.flow_c) : null,
        ww: typeof p.ww_c === "number" ? Number(p.ww_c) : null,
      };
    });
    const vis = parsed.filter((p) => p.mins >= mStart && p.mins <= mEnd);
    const scalePts = vis.length >= 1 ? vis : parsed;
    let maxW = 500;
    scalePts.forEach((p) => {
      maxW = Math.max(maxW, p.th, p.el);
    });
    const yMax = maxW <= 2500 ? Math.ceil(Math.max(1000, maxW) / 500) * 500 : Math.ceil(maxW / 1000) * 1000;
    const maxCop = 6.0;
    const xOf = (m) => padL + ((m - mStart) / mSpan) * plotW;
    const yOf = (v) => padT + plotH - (Math.max(0, v) / yMax) * plotH;
    const yCop = (c) => padT + plotH - (Math.max(0, Math.min(maxCop, c)) / maxCop) * plotH;

    const poly = (fn) => parsed.map((p) => `${xOf(p.mins).toFixed(1)},${yOf(fn(p)).toFixed(1)}`).join(" ");
    const area = (fn) => {
      const firstX = xOf(parsed[0].mins).toFixed(1);
      const lastX = xOf(parsed[parsed.length - 1].mins).toFixed(1);
      const baseY = (padT + plotH).toFixed(1);
      return `${firstX},${baseY} ${poly(fn)} ${lastX},${baseY}`;
    };

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => {
      const v = yMax * f;
      const y = yOf(v);
      return `
        <line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" class="ep-grid-line"/>
        <text x="${padL - 6}" y="${(y + 4).toFixed(1)}" text-anchor="end" class="ep-axis-lbl">${(v / 1000).toFixed(1)} kW</text>
        <text x="${W - padR + 6}" y="${(y + 4).toFixed(1)}" text-anchor="start" class="ep-axis-lbl is-soc-lbl">COP ${(maxCop * f).toFixed(1)}</text>
      `;
    });

    const stepMin = mSpan > 780 ? 240 : mSpan > 380 ? 120 : mSpan > 180 ? 60 : mSpan > 80 ? 30 : 15;
    const xTicks = [];
    const firstTick = Math.ceil(mStart / stepMin) * stepMin;
    for (let m = firstTick; m <= mEnd + 0.01; m += stepMin) {
      const x = xOf(m);
      const hh = Math.floor(m / 60);
      const mm = Math.round(m % 60);
      const lbl = `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
      xTicks.push(`<text x="${x.toFixed(1)}" y="${H - 8}" text-anchor="middle" class="ep-axis-lbl">${lbl}</text>`);
    }

    const copPts = parsed.filter((p) => p.cop !== null && p.cop > 0);
    const copPath =
      copPts.length >= 2
        ? `<polyline points="${copPts.map((p) => `${xOf(p.mins).toFixed(1)},${yCop(p.cop).toFixed(1)}`).join(" ")}" fill="none" stroke="#10b981" stroke-width="2"/>`
        : "";

    const chartId = registerChart({
      W,
      H,
      padL,
      padR,
      padT,
      padB,
      fsKey: "vitocal_std",
      isFs,
      minSpan: FS_MIN_SPAN,
      items: vis.length ? vis : parsed,
      getX: (p) => xOf(p.mins),
      getY: (p) => yOf(p.th),
      formatHtml: (p) => `
        <div class="ep-tt-head">${esc(p.timeLabel)} Uhr</div>
        <div class="ep-tt-row"><i style="background:#f97316"></i><span>Wärmeleistung</span><strong>${esc(fmtW(p.th))}</strong></div>
        <div class="ep-tt-row"><i style="background:#38bdf8"></i><span>Stromaufnahme</span><strong>${esc(fmtW(p.el))}</strong></div>
        <div class="ep-tt-row"><i style="background:#10b981"></i><span>COP live</span><strong>${esc(fmtNum(p.cop, 2))}</strong></div>
        ${p.outdoor !== null ? `<div class="ep-tt-row"><span>Außen / Vorlauf</span><strong>${esc(fmtTemp(p.outdoor))} / ${esc(fmtTemp(p.flow))}</strong></div>` : ""}
        ${p.ww !== null ? `<div class="ep-tt-row"><span>Warmwasser</span><strong>${esc(fmtTemp(p.ww))}</strong></div>` : ""}
      `,
    }, isFs);

    const clipId = `ep-clip-${chartId}`;
    return `
      <div class="ep-chart-wrap ${isFs ? "is-fs" : ""}" data-ep-scrub-chart="${chartId}">
        ${!isFs ? `<button type="button" class="ep-fs-btn" data-ep-fs-open="vitocal_std" title="Vollbild &amp; Zoom (oder Doppelklick)">⛶</button>` : ""}
        <svg class="ep-chart-svg" viewBox="0 0 ${W} ${H}">
          <defs><clipPath id="${clipId}"><rect x="${padL}" y="${padT}" width="${plotW}" height="${plotH}"/></clipPath></defs>
          ${yTicks.join("")}
          ${xTicks.join("")}
          <g clip-path="url(#${clipId})">
            <polygon points="${area((p) => p.th)}" fill="rgba(249, 115, 22, 0.22)"/>
            <polyline points="${poly((p) => p.th)}" fill="none" stroke="#f97316" stroke-width="2"/>
            <polyline points="${poly((p) => p.el)}" fill="none" stroke="#38bdf8" stroke-width="1.9"/>
            ${copPath}
          </g>
          <line class="ep-cursor-line" x1="0" y1="${padT}" x2="0" y2="${padT + plotH}" style="display:none"/>
          <circle class="ep-cursor-dot" cx="0" cy="0" r="4" fill="#f97316" style="display:none"/>
        </svg>
        <div class="ep-chart-tooltip" style="display:none"></div>
        <div class="ep-legend">
          <span><i style="background:#f97316"></i>Wärmeleistung</span>
          <span><i style="background:#38bdf8"></i>Stromaufnahme</span>
          <span><i style="background:#10b981"></i>COP</span>
        </div>
      </div>
    `;
  }

  function renderVitocalBarChartSvg(items, labelFn, opts = {}) {
    if (!Array.isArray(items) || !items.length) {
      return `<div class="ep-empty-chart">Für diesen Zeitraum liegen noch keine Vitocal-Daten vor.</div>`;
    }
    const isFs = Boolean(opts.fullscreen);
    const W = opts.width || 640;
    const H = opts.height || 230;
    const padL = 52;
    const padR = 40;
    const padT = 16;
    const padB = 30;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const nAll = items.length;
    const vStart = clamp01(opts.viewStart ?? 0);
    const vEnd = Math.max(vStart + 0.01, clamp01(opts.viewEnd ?? 1));
    const i0 = Math.max(0, Math.min(nAll - 1, Math.floor(vStart * nAll)));
    const i1 = Math.max(i0 + 1, Math.min(nAll, Math.ceil(vEnd * nAll)));
    const vis = items.slice(i0, i1);

    let maxV = 10;
    vis.forEach((it) => {
      maxV = Math.max(maxV, Number(it.elec_total_kwh || 0), Number(it.heat_total_kwh || 0));
    });
    const yMax = maxV >= 1000 ? Math.ceil(maxV / 500) * 500 : maxV >= 50 ? Math.ceil(maxV / 25) * 25 : Math.ceil(maxV / 5) * 5;
    const step = plotW / vis.length;
    const barW = Math.max(4, Math.min(34, step * 0.36));
    const maxCop = 6.0;

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => {
      const v = yMax * f;
      const y = padT + plotH - f * plotH;
      const lbl = yMax >= 5000 ? `${(v / 1000).toFixed(1)} MWh` : `${Math.round(v)} kWh`;
      return `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" class="ep-grid-line"/>
              <text x="${padL - 6}" y="${(y + 4).toFixed(1)}" text-anchor="end" class="ep-axis-lbl">${lbl}</text>`;
    });

    const copPoints = [];
    const bars = vis.map((it, idx) => {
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
      const showLbl = vis.length <= 14 || idx % Math.ceil(vis.length / 10) === 0 || idx === vis.length - 1;
      return `
        <g>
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
      .map((p) => `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="3.0" fill="#10b981"/>`)
      .join("");

    const chartId = registerChart({
      W,
      H,
      padL,
      padR,
      padT,
      padB,
      fsKey: "vitocal_std",
      isFs,
      minSpan: nAll > 2 ? Math.max(FS_MIN_SPAN, Math.min(1, 2 / nAll)) : 1,
      items: vis,
      getX: (_it, idx) => padL + idx * step + step / 2,
      getY: (it) => padT + plotH - (Math.max(Number(it.heat_total_kwh || 0), Number(it.elec_total_kwh || 0)) / yMax) * plotH,
      formatHtml: (it) => {
        const lbl = it.date || it.ym || it.year || labelFn(it);
        const cop = it.cop ?? it.jaz;
        return `
          <div class="ep-tt-head">${esc(lbl)}</div>
          <div class="ep-tt-row"><i style="background:#38bdf8"></i><span>Strom gesamt</span><strong>${esc(fmtKwh(it.elec_total_kwh, 1))}</strong></div>
          ${it.elec_heating_kwh !== null && it.elec_heating_kwh !== undefined ? `<div class="ep-tt-row"><span>· Heizen / WW</span><strong>${esc(fmtKwh(it.elec_heating_kwh, 1))} / ${esc(fmtKwh(it.elec_dhw_kwh, 1))}</strong></div>` : ""}
          <div class="ep-tt-row"><i style="background:#f97316"></i><span>Wärme erzeugt</span><strong>${esc(fmtKwh(it.heat_total_kwh, 1))}</strong></div>
          <div class="ep-tt-row"><i style="background:#10b981"></i><span>COP / JAZ</span><strong>${esc(fmtNum(cop, 2))}</strong></div>
          ${it.outdoor_avg_c !== null && it.outdoor_avg_c !== undefined ? `<div class="ep-tt-row"><span>Außen Ø / Min–Max</span><strong>${esc(fmtTemp(it.outdoor_avg_c))} (${esc(fmtNum(it.outdoor_min_c, 1))}..${esc(fmtNum(it.outdoor_max_c, 1))})</strong></div>` : ""}
        `;
      },
    }, isFs);

    return `
      <div class="ep-chart-wrap ${isFs ? "is-fs" : ""}" data-ep-scrub-chart="${chartId}">
        ${!isFs ? `<button type="button" class="ep-fs-btn" data-ep-fs-open="vitocal_std" title="Vollbild &amp; Zoom (oder Doppelklick)">⛶</button>` : ""}
        <svg class="ep-chart-svg" viewBox="0 0 ${W} ${H}">
          ${yTicks.join("")}
          ${bars.join("")}
          ${copLine}
          ${copDots}
          <text x="${W - 4}" y="${padT + 8}" text-anchor="end" class="ep-axis-lbl" fill="#10b981">COP 6</text>
          <text x="${W - 4}" y="${padT + plotH / 2 + 4}" text-anchor="end" class="ep-axis-lbl" fill="#10b981">COP 3</text>
          <line class="ep-cursor-line" x1="0" y1="${padT}" x2="0" y2="${padT + plotH}" style="display:none"/>
          <circle class="ep-cursor-dot" cx="0" cy="0" r="3.5" fill="#10b981" style="display:none"/>
        </svg>
        <div class="ep-chart-tooltip" style="display:none"></div>
        <div class="ep-legend">
          <span><i style="background:#38bdf8"></i>Stromverbrauch (kWh)</span>
          <span><i style="background:#f97316"></i>Erzeugte Wärme (kWh)</span>
          <span><i style="background:#10b981"></i>COP / JAZ</span>
        </div>
      </div>
    `;
  }

  function renderVitocalReportChartSvg(report, opts = {}) {
    const itemsAll = (report && report.items) || [];
    if (!itemsAll.length) {
      return `<div class="ep-empty-chart">Für den gewählten Zeitraum und diese Granularität liegen keine Daten vor.</div>`;
    }
    const isFs = Boolean(opts.fullscreen);
    const metric = report.metric === "heat" ? "heat" : "elec";
    const valKey = metric === "heat" ? "heat_total_kwh" : "elec_total_kwh";
    const barColor = metric === "heat" ? "#f97316" : "#38bdf8";

    const W = opts.width || 640;
    const H = opts.height || 250;
    const padL = 52;
    const padR = 44;
    const padT = 18;
    const padB = 34;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const nAll = itemsAll.length;
    const vStart = clamp01(opts.viewStart ?? 0);
    const vEnd = Math.max(vStart + 0.01, clamp01(opts.viewEnd ?? 1));
    const i0 = Math.max(0, Math.min(nAll - 1, Math.floor(vStart * nAll)));
    const i1 = Math.max(i0 + 1, Math.min(nAll, Math.ceil(vEnd * nAll)));
    const items = itemsAll.slice(i0, i1);

    let maxE = 5;
    let minT = Infinity;
    let maxT = -Infinity;
    items.forEach((it) => {
      maxE = Math.max(maxE, Number(it[valKey] || 0));
      [it.outdoor_min_c, it.outdoor_avg_c, it.outdoor_max_c].forEach((tv) => {
        if (typeof tv === "number") {
          minT = Math.min(minT, tv);
          maxT = Math.max(maxT, tv);
        }
      });
    });
    const yMaxE = maxE >= 1000 ? Math.ceil(maxE / 500) * 500 : maxE >= 100 ? Math.ceil(maxE / 25) * 25 : maxE >= 10 ? Math.ceil(maxE / 5) * 5 : Math.ceil(maxE);
    const hasTemps = Number.isFinite(minT) && Number.isFinite(maxT);
    const tMinScale = hasTemps ? Math.floor((minT - 2) / 5) * 5 : -10;
    const tMaxScale = hasTemps ? Math.ceil((maxT + 2) / 5) * 5 : 35;
    const tSpan = Math.max(5, tMaxScale - tMinScale);

    const step = plotW / items.length;
    const barW = Math.max(2, Math.min(36, step * 0.56));
    const xOf = (idx) => padL + idx * step + step / 2;
    const yE = (v) => padT + plotH - (Math.max(0, v) / yMaxE) * plotH;
    const yT = (t) => padT + plotH - ((t - tMinScale) / tSpan) * plotH;

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => {
      const vE = yMaxE * f;
      const vT = tMinScale + tSpan * f;
      const y = padT + plotH - f * plotH;
      const lblE = yMaxE >= 5000 ? `${(vE / 1000).toFixed(1)} MWh` : `${Math.round(vE)} kWh`;
      return `
        <line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" class="ep-grid-line"/>
        <text x="${padL - 6}" y="${(y + 4).toFixed(1)}" text-anchor="end" class="ep-axis-lbl">${lblE}</text>
        ${hasTemps ? `<text x="${W - padR + 6}" y="${(y + 4).toFixed(1)}" text-anchor="start" class="ep-axis-lbl">${Math.round(vT)} °C</text>` : ""}
      `;
    });

    const zeroLine =
      hasTemps && tMinScale < 0 && tMaxScale > 0
        ? `<line x1="${padL}" y1="${yT(0).toFixed(1)}" x2="${W - padR}" y2="${yT(0).toFixed(1)}" stroke="rgba(148,163,184,0.45)" stroke-dasharray="2 3" stroke-width="1"/>`
        : "";

    const bars = items.map((it, idx) => {
      const cx = xOf(idx);
      const val = Math.max(0, Number(it[valKey] || 0));
      const h = (val / yMaxE) * plotH;
      const showLbl = items.length <= 12 || idx % Math.ceil(items.length / 9) === 0 || idx === items.length - 1;
      return `
        <g>
          ${val > 0 ? `<rect x="${(cx - barW / 2).toFixed(1)}" y="${(padT + plotH - h).toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="1.5" fill="${barColor}" opacity="0.86"/>` : ""}
          ${showLbl ? `<text x="${cx.toFixed(1)}" y="${H - 10}" text-anchor="middle" class="ep-axis-lbl">${esc(it.label || it.key)}</text>` : ""}
        </g>
      `;
    });

    // Temperature band polygon + Max / Avg(dashed) / Min lines
    let bandPoly = "";
    let maxLine = "";
    let avgLine = "";
    let minLine = "";
    if (hasTemps) {
      const bandPts = [];
      const maxPts = [];
      const avgPts = [];
      const minPts = [];
      items.forEach((it, idx) => {
        const cx = xOf(idx);
        const mx = typeof it.outdoor_max_c === "number" ? it.outdoor_max_c : it.outdoor_avg_c;
        const mn = typeof it.outdoor_min_c === "number" ? it.outdoor_min_c : it.outdoor_avg_c;
        const av = it.outdoor_avg_c;
        if (typeof mx === "number" && typeof mn === "number") {
          bandPts.push({ x: cx, yMax: yT(mx), yMin: yT(mn) });
        }
        if (typeof it.outdoor_max_c === "number") maxPts.push(`${cx.toFixed(1)},${yT(it.outdoor_max_c).toFixed(1)}`);
        if (typeof av === "number") avgPts.push(`${cx.toFixed(1)},${yT(av).toFixed(1)}`);
        if (typeof it.outdoor_min_c === "number") minPts.push(`${cx.toFixed(1)},${yT(it.outdoor_min_c).toFixed(1)}`);
      });
      if (bandPts.length >= 2) {
        const topEdge = bandPts.map((p) => `${p.x.toFixed(1)},${p.yMax.toFixed(1)}`);
        const botEdge = [...bandPts].reverse().map((p) => `${p.x.toFixed(1)},${p.yMin.toFixed(1)}`);
        bandPoly = `<polygon points="${topEdge.concat(botEdge).join(" ")}" fill="rgba(96, 165, 250, 0.22)"/>`;
      }
      if (maxPts.length >= 2) maxLine = `<polyline points="${maxPts.join(" ")}" fill="none" stroke="#ef4444" stroke-width="1.6"/>`;
      if (avgPts.length >= 2) avgLine = `<polyline points="${avgPts.join(" ")}" fill="none" stroke="#facc15" stroke-width="1.8" stroke-dasharray="5 3"/>`;
      if (minPts.length >= 2) minLine = `<polyline points="${minPts.join(" ")}" fill="none" stroke="#60a5fa" stroke-width="1.6"/>`;
    }

    const chartId = registerChart({
      W,
      H,
      padL,
      padR,
      padT,
      padB,
      fsKey: "vitocal_report",
      isFs,
      minSpan: nAll > 2 ? Math.max(FS_MIN_SPAN, Math.min(1, 2 / nAll)) : 1,
      items,
      getX: (_it, idx) => xOf(idx),
      getY: (it) => (it[valKey] !== null && it[valKey] !== undefined ? yE(it[valKey]) : (typeof it.outdoor_avg_c === "number" ? yT(it.outdoor_avg_c) : padT + plotH / 2)),
      formatHtml: (it) => `
        <div class="ep-tt-head">${esc(it.label || it.key)} <small>(${esc(it.key)})</small></div>
        <div class="ep-tt-row"><i style="background:#38bdf8"></i><span>Strom gesamt</span><strong>${esc(fmtKwh(it.elec_total_kwh, 1))}</strong></div>
        ${it.elec_heating_kwh !== null && it.elec_heating_kwh !== undefined ? `<div class="ep-tt-row"><span>· Heizen / WW</span><strong>${esc(fmtKwh(it.elec_heating_kwh, 1))} / ${esc(fmtKwh(it.elec_dhw_kwh, 1))}</strong></div>` : ""}
        <div class="ep-tt-row"><i style="background:#f97316"></i><span>Wärme erzeugt</span><strong>${esc(fmtKwh(it.heat_total_kwh, 1))}</strong></div>
        <div class="ep-tt-row"><i style="background:#10b981"></i><span>COP / JAZ</span><strong>${esc(fmtNum(it.cop, 2))}</strong></div>
        <div class="ep-tt-sep"></div>
        <div class="ep-tt-row"><i style="background:#ef4444"></i><span>Außen Max</span><strong>${esc(fmtTemp(it.outdoor_max_c))}</strong></div>
        <div class="ep-tt-row"><i style="background:#facc15"></i><span>Außen Ø</span><strong>${esc(fmtTemp(it.outdoor_avg_c))}</strong></div>
        <div class="ep-tt-row"><i style="background:#60a5fa"></i><span>Außen Min</span><strong>${esc(fmtTemp(it.outdoor_min_c))}</strong></div>
      `,
    }, isFs);

    const clipId = `ep-clip-${chartId}`;
    return `
      <div class="ep-chart-wrap ${isFs ? "is-fs" : ""}" data-ep-scrub-chart="${chartId}">
        ${!isFs ? `<button type="button" class="ep-fs-btn" data-ep-fs-open="vitocal_report" title="Vollbild &amp; Zoom (oder Doppelklick)">⛶</button>` : ""}
        <svg class="ep-chart-svg" viewBox="0 0 ${W} ${H}">
          <defs><clipPath id="${clipId}"><rect x="${padL}" y="${padT}" width="${plotW}" height="${plotH}"/></clipPath></defs>
          ${yTicks.join("")}
          ${zeroLine}
          <g clip-path="url(#${clipId})">
            ${bandPoly}
            ${bars.join("")}
            ${minLine}
            ${avgLine}
            ${maxLine}
          </g>
          <line class="ep-cursor-line" x1="0" y1="${padT}" x2="0" y2="${padT + plotH}" style="display:none"/>
          <circle class="ep-cursor-dot" cx="0" cy="0" r="3.8" fill="#facc15" style="display:none"/>
        </svg>
        <div class="ep-chart-tooltip" style="display:none"></div>
        <div class="ep-legend">
          <span><i style="background:${barColor}"></i>${metric === "heat" ? "Erzeugte Wärme (kWh)" : "Stromverbrauch (kWh)"}</span>
          <span><i style="background:#ef4444"></i>Außen Max (°C)</span>
          <span><i style="background:#facc15"></i>Außen Ø (°C, gestrichelt)</span>
          <span><i style="background:#60a5fa"></i>Außen Min (°C)</span>
        </div>
      </div>
    `;
  }

  // ── Google Drive Backup Status Card ───────────────────────────────────────

  function renderBackupCard(cardId = "solar_backup") {
    const bd = ep.backupData;
    const ro = isFamilyMode();
    if (!bd) {
      return renderCardShell(cardId, {
        title: "☁️ Automatische Cloud-Sicherung (Google Drive)",
        summary: "Lade Status…",
        headerRight: `<span class="caretaker-pill is-neutral">Lade…</span>`,
        body: `<div class="ep-muted-note">Backup-Status wird geladen…</div>`,
        extraClass: "ep-backup-card",
      });
    }
    const st = bd.status || {};
    const haBk = bd.ha_backup || {};
    const addon = haBk.sabeechen_addon || {};
    const latestHa = haBk.ha_latest_backup || null;

    const driveBadge = bd.drive_configured
      ? `<span class="caretaker-pill is-ok">✅ Drive aktiv${bd.account_email ? ` (${esc(bd.account_email)})` : ""}</span>`
      : `<span class="caretaker-pill is-warn">⚠️ Drive-Login ausstehend</span>`;

    const addonBadge = addon.installed
      ? `<span class="caretaker-pill ${addon.state === "started" ? "is-ok" : "is-warn"}">${addon.state === "started" ? "✅ HA Drive Add-on aktiv" : `⚠️ HA Add-on (${esc(addon.state)})`}</span>`
      : `<span class="caretaker-pill is-neutral">HA Drive Add-on nicht installiert</span>`;

    const setupDrawerHtml =
      ep.backupSetupOpen && !ro
        ? `<div class="ep-subcard" style="margin-top:8px">
            <div class="detail-section-head">
              <span class="detail-section-title">🔐 Google Drive OAuth2 für direkten Energie-Sync</span>
            </div>
            <p class="ep-muted-note">
              Lege in der Google Cloud Console einen OAuth-Client (Desktop-App, Drive API aktiv) an, erzeuge die Freigabe-URL und füge den Auth-Code (oder direkt ein Refresh-Token) ein. Zielordner: <code>${esc(bd.folder_name || "HomeAssistant_Energy_Backup")}</code>.
            </p>
            <div class="ep-backup-form">
              <input type="text" placeholder="Google OAuth Client-ID" value="${esc(ep.backupAuthDraft.client_id)}" data-ep-bk-field="client_id">
              <input type="password" placeholder="Google OAuth Client-Secret" value="${esc(ep.backupAuthDraft.client_secret)}" data-ep-bk-field="client_secret">
              <div class="ep-tariff-actions">
                <button type="button" class="caretaker-mini-btn" data-ep-action="bk-auth-url">🔗 Google Auth-URL erzeugen</button>
              </div>
              ${
                ep.backupAuthDraft.auth_url
                  ? `<div class="ep-muted-note">1× öffnen &amp; bestätigen: <a href="${esc(ep.backupAuthDraft.auth_url)}" target="_blank" rel="noopener noreferrer">Google Drive Freigabe öffnen ↗</a></div>`
                  : ""
              }
              <input type="text" placeholder="Auth-Code von Google hier einfügen" value="${esc(ep.backupAuthDraft.code)}" data-ep-bk-field="code">
              <input type="password" placeholder="Alternativ: fertiges Refresh-Token" value="${esc(ep.backupAuthDraft.refresh_token)}" data-ep-bk-field="refresh_token">
              <div class="ep-tariff-actions">
                <button type="button" class="detail-pill active" data-ep-action="bk-save-auth">✅ Google Drive verknüpfen</button>
                ${bd.drive_configured ? `<button type="button" class="caretaker-mini-btn is-danger" data-ep-action="bk-disconnect">Trennen</button>` : ""}
                <button type="button" class="caretaker-mini-btn" data-ep-action="toggle-backup-setup">Schließen</button>
              </div>
            </div>
          </div>`
        : "";

    const sumTxt = `${bd.drive_configured ? "Drive aktiv" : "Drive ausstehend"} · Letzter Upload ${st.last_drive_upload_at ? fmtIsoShort(st.last_drive_upload_at) : "—"}`;
    const bodyHtml = `
        <div class="ep-balance-grid">
          <div class="ep-bal-item">
            <span>Letztes Energie-Archiv</span>
            <strong>${esc(fmtIsoShort(st.last_run_at))}</strong>
          </div>
          <div class="ep-bal-item">
            <span>DB + CSV Größe</span>
            <strong>${st.last_local_size_mb !== null && st.last_local_size_mb !== undefined ? `${fmtNum(st.last_local_size_mb, 2)} MB` : "—"}</strong>
          </div>
          <div class="ep-bal-item">
            <span>Letzter Drive-Upload</span>
            <strong>${st.last_drive_upload_at ? esc(fmtIsoShort(st.last_drive_upload_at)) : bd.drive_configured ? "Ausstehend" : "Lokal aktiv (03:30)"}</strong>
          </div>
          <div class="ep-bal-item">
            <span>HA Voll-Snapshots (${Number(haBk.ha_backups_count || 0)})</span>
            <strong>${latestHa ? `${esc(fmtIsoShort(latestHa.date))}${latestHa.size_mb ? ` (${Math.round(latestHa.size_mb)} MB)` : ""}` : "—"}</strong>
          </div>
        </div>

        ${st.last_error ? `<div class="ep-muted-note" style="color:var(--danger,#f87171)">⚠️ Letzter Drive-Hinweis: ${esc(st.last_error)}</div>` : ""}

        ${
          ep.backupFeedback && ep.backupFeedback.text
            ? `<div class="ep-backup-feedback is-${esc(ep.backupFeedback.kind || "info")}" role="status" aria-live="polite">
                 <span>${esc(ep.backupFeedback.text)}</span>
               </div>`
            : ""
        }

        <div class="ep-backup-actions">
          ${
            !ro
              ? `<button type="button" class="detail-pill active" data-ep-action="run-backup" ${ep.backupBusy ? "disabled" : ""}>
                  ${ep.backupBusy ? "⏳ Sichere…" : "☁️ Jetzt auf Drive sichern"}
                 </button>
                 <button type="button" class="caretaker-mini-btn" data-ep-action="toggle-backup-setup">⚙️ Drive-Sync einrichten</button>
                 ${
                   !addon.installed
                     ? `<button type="button" class="caretaker-mini-btn" data-ep-action="install-ha-addon">🧩 HA Drive Backup installieren</button>`
                     : ""
                 }`
              : `<span class="ep-muted-note">Tägliche Sicherung: 03:30 Uhr nach <code>${esc(bd.folder_name || "HomeAssistant_Energy_Backup")}</code></span>`
          }
        </div>
        ${setupDrawerHtml}
    `;

    return renderCardShell(cardId, {
      title: "☁️ Automatische Sicherung nach Google Drive",
      summary: sumTxt,
      headerRight: `<div class="ep-head-badges">${driveBadge}${addonBadge}</div>`,
      body: bodyHtml,
      extraClass: "ep-backup-card",
    });
  }

  // ── Stromherkunft nach Verbraucher (PV / BYD / Netz) – v1.41.0 ────────────

  function renderMixBar(entry, { compact = false } = {}) {
    const e = entry || {};
    const tot = Number(e.total_kwh || 0);
    const pvPct = Number(e.pv_pct || 0);
    const bydPct = Number(e.byd_pct || 0);
    const gridPct = Number(e.grid_pct || 0);
    const pvKwh = Number(e.pv_kwh || 0);
    const bydKwh = Number(e.byd_kwh || 0);
    const gridKwh = Number(e.grid_kwh || 0);
    const cost = Number(e.grid_cost_eur || 0);
    const sav = Number(e.savings_eur || 0);

    if (tot <= 0.0005) {
      return `
        <div class="ep-mix-bar is-empty"></div>
        <div class="ep-mix-meta">Noch kein Verbrauch in diesem Zeitraum erfasst.</div>
      `;
    }

    const digits = tot < 1 ? 2 : 1;
    return `
      <div class="ep-mix-bar" title="PV ${pvPct}% · BYD ${bydPct}% · Netz ${gridPct}%">
        ${pvPct > 0 ? `<div class="ep-mix-seg is-pv" style="width:${pvPct}%"></div>` : ""}
        ${bydPct > 0 ? `<div class="ep-mix-seg is-byd" style="width:${bydPct}%"></div>` : ""}
        ${gridPct > 0 ? `<div class="ep-mix-seg is-grid" style="width:${gridPct}%"></div>` : ""}
      </div>
      <div class="ep-mix-meta">
        <span class="ep-mix-chip is-pv">☀️ PV ${fmtNum(pvPct, 0)}% (${fmtKwh(pvKwh, digits)})</span>
        <span class="ep-mix-chip is-byd">🔋 BYD ${fmtNum(bydPct, 0)}% (${fmtKwh(bydKwh, digits)})</span>
        <span class="ep-mix-chip is-grid">⚡ Netz ${fmtNum(gridPct, 0)}% (${fmtKwh(gridKwh, digits)})</span>
      </div>
      <div class="ep-mix-costs${compact ? " is-compact" : ""}">
        <span>Netzkosten: <strong>${esc(fmtEur(cost))}</strong></span>
        <span>Ersparnis (PV+BYD): <strong class="is-ok">${esc(fmtEur(sav))}</strong></span>
        ${e.effective_eur_kwh > 0 ? `<span class="ep-mix-eff">Ø ${fmtNum(e.effective_eur_kwh * 100, 1)} ct/kWh</span>` : ""}
      </div>
    `;
  }

  function renderWallboxSessionSubrow(sess) {
    if (!sess || Number(sess.total_kwh || 0) <= 0.0005) return "";
    const statusBadge = sess.active
      ? `<span class="caretaker-pill is-ok">⚡ Aktive Ladung</span>`
      : `<span class="caretaker-pill is-neutral">Letzte Ladung</span>`;
    const digits = Number(sess.total_kwh) < 1 ? 2 : 1;
    return `
      <div class="ep-mix-session">
        <div class="ep-mix-session-head">
          ${statusBadge}
          <strong>${esc(fmtKwh(sess.total_kwh, digits))}</strong>
          <span>☀️ ${fmtNum(sess.pv_pct, 0)}% · 🔋 ${fmtNum(sess.byd_pct, 0)}% · ⚡ ${fmtNum(sess.grid_pct, 0)}%</span>
          <span>(${esc(fmtEur(sess.grid_cost_eur))} Netz · ${esc(fmtEur(sess.savings_eur))} gespart)</span>
        </div>
      </div>
    `;
  }

  function renderConsumerMixCard(cmix, sessions, periodLabel) {
    const consumers = (cmix && cmix.consumers) || {};
    const order = ["wattpilot_1", "wattpilot_2", "vitocal", "rest_house"];
    const firstDate = cmix && cmix.first_date ? cmix.first_date : null;
    const rowsHtml = order
      .map((key) => {
        const entry = consumers[key] || {};
        const tot = Number(entry.total_kwh || 0);
        const digits = tot > 0 && tot < 1 ? 2 : 1;
        const sessHtml =
          (key === "wattpilot_1" || key === "wattpilot_2") && sessions && sessions[key]
            ? renderWallboxSessionSubrow(sessions[key])
            : "";
        return `
          <div class="ep-mix-row">
            <div class="ep-mix-row-head">
              <span class="ep-mix-name">${esc(entry.icon || "⚡")} ${esc(entry.label || key)}</span>
              <strong class="ep-mix-total">${esc(fmtKwh(tot, digits))}</strong>
            </div>
            ${entry.note ? `<div class="ep-mix-note">${esc(entry.note)}</div>` : ""}
            ${renderMixBar(entry)}
            ${sessHtml}
          </div>
        `;
      })
      .join("");

    const hasEst = Boolean(cmix && cmix.has_estimated);
    const wpTot = Number((consumers.wattpilot_1 && consumers.wattpilot_1.total_kwh) || 0) + Number((consumers.wattpilot_2 && consumers.wattpilot_2.total_kwh) || 0);
    const vitTot = Number((consumers.vitocal && consumers.vitocal.total_kwh) || 0);
    const restTot = Number((consumers.rest_house && consumers.rest_house.total_kwh) || 0);
    const sumTxt = `WP1+2 ${fmtKwh(wpTot, 1)} · Vitocal ${fmtKwh(vitTot, 1)} · Haus ${fmtKwh(restTot, 1)}`;

    return renderCardShell("solar_mix", {
      title: `⚡ Stromherkunft nach Verbraucher (${esc(periodLabel)})`,
      summary: sumTxt,
      headerRight: `<span class="caretaker-pill is-neutral" title="Proportionaler Strommix aus Live-PV, BYD-Entladung und Netzbezug (10-Sek.-Integration)">${hasEst ? "Proportional-Mix · inkl. ~Historie" : "Proportional-Mix"}</span>`,
      extraClass: "ep-mix-card",
      body: `
        ${renderSolarPeriodBar()}
        <div class="ep-mix-list">
          ${rowsHtml}
        </div>
        <div class="ep-muted-note" style="margin-top:8px">
          ℹ️ Berechnung alle 10 Sek. nach aktuellem Haus-Strommix (☀️ PV direkt · 🔋 BYD-Entladung · ⚡ Netzbezug).
          ${hasEst ? "Historische Tage vor dem 18.12.2026 sind aus Solar-Tagesbilanzen &amp; Eco-Modus-Anteil geschätzt. " : ""}
          ${firstDate ? `Daten ab ${esc(firstDate)}.` : "Erfassung startet ab sofort."}
        </div>
      `,
    });
  }

  function renderVitocalMixCard(scopes, fallbackMix) {
    const scope = ep.vitocalMixScope || ep.vitocalRange || "month";
    const scMap = scopes && typeof scopes === "object" ? scopes : {};
    const e = scMap[scope] || fallbackMix || {};
    const tot = Number(e.total_kwh || 0);
    const digits = tot > 0 && tot < 1 ? 2 : 1;
    const scopeLabel =
      scope === "total"
        ? "Gesamt"
        : formatPeriodLabel(ep.vitocalDate || isoToday(), scope);
    const sumTxt = `${fmtKwh(tot, digits)} · ☀️ ${Math.round(e.pv_pct || 0)}% · 🔋 ${Math.round(e.byd_pct || 0)}% · ⚡ ${Math.round(e.grid_pct || 0)}%`;

    return renderCardShell("vitocal_mix", {
      title: `⚡ Stromherkunft Heizung (${esc(scopeLabel)})`,
      summary: sumTxt,
      headerRight: `<strong class="ep-mix-total">${esc(fmtKwh(tot, digits))}</strong>`,
      extraClass: "ep-mix-card",
      body: `
        <div class="ep-toolbar is-compact" style="margin-bottom:6px">
          <div class="ep-seg" role="tablist" aria-label="Stromherkunft Heizung Zeitraum">
            ${[
              ["day", "Tag"],
              ["month", "Monat"],
              ["year", "Jahr"],
              ["total", "Gesamt"],
            ]
              .map(
                ([sk, lbl]) =>
                  `<button type="button" class="ep-seg-btn ${scope === sk ? "is-active" : ""}" data-ep-vc-mix-scope="${sk}">${lbl}</button>`
              )
              .join("")}
          </div>
          <div class="ep-date-nav">
            ${
              scope !== "total"
                ? `<button type="button" class="caretaker-mini-btn" data-ep-vc-step="-1" title="Zurück" ${canStepPeriod("vitocal", ep.vitocalDate, scope, -1) ? "" : "disabled"}>◀</button>
                   <span class="ep-period-lbl">${esc(scopeLabel)}</span>
                   <button type="button" class="caretaker-mini-btn" data-ep-vc-step="1" title="Vor" ${canStepPeriod("vitocal", ep.vitocalDate, scope, 1) ? "" : "disabled"}>▶</button>`
                : `<span class="ep-period-lbl">Gesamt</span>`
            }
          </div>
        </div>
        <div class="ep-mix-note">Smart Meter Heizung (Vitocal 250-A inkl. Frischwassermodul Vitotrans &amp; Zirkulation)</div>
        ${renderMixBar(e, { compact: true })}
        <div class="ep-muted-note" style="margin-top:6px">
          ℹ️ Proportionaler Strommix (10-Sek.-Integration${e.has_estimated ? " + 5-Min.-Archiv" : ""})${e.first_date ? ` · aktiv seit ${esc(e.first_date)}` : ""}.
        </div>
      `,
    });
  }

  function renderSolarThermalCard(st) {
    if (!st || typeof st !== "object") return "";
    const w = Number(st.thermal_w || 0);
    const irr = Number(st.irradiance_wm2 || 0);
    const y = st.yield || {};
    const dDay = y.day || {};
    const dMon = y.month || {};
    const dYr = y.year || {};
    const dTot = y.total || {};
    const isAct = Boolean(st.active);
    const liveStr = w >= 1000 ? `${fmtNum(w / 1000, 2)} kW` : `${Math.round(w)} W`;
    const fcToday = st.forecast_today_kwh;
    const fcTom = st.forecast_tomorrow_kwh;

    let statusPill = isAct
      ? `<span class="caretaker-pill is-ok">☀️ Aktiv · ${esc(liveStr)}</span>`
      : `<span class="caretaker-pill is-neutral">Standby · ${Math.round(irr)} W/m²</span>`;

    let verifyBanner = "";
    if (st.fault_hint) {
      verifyBanner = `<div class="ep-st-hint is-warn">⚠️ ${esc(st.fault_hint)}</div>`;
    } else if (st.buffer_verified) {
      verifyBanner = `<div class="ep-st-hint is-ok">✅ Puffer-Anstieg heute ohne Verdichter bestätigt (+${fmtNum(st.buffer_delta_k || 0, 1)} K)</div>`;
    }

    const sumTxt = `${isAct ? `Aktiv ${liveStr}` : "Standby"} · Heute ${fmtKwh(dDay.heat_kwh || 0, 1)} · Prognose ${fcToday !== null && fcToday !== undefined ? fmtKwh(fcToday, 1) : "—"}`;
    return renderCardShell("vitocal_solar_thermal", {
      title: "☀️ Solarthermie (5 m² Flachkollektoren · 45° Süd-Ost)",
      summary: sumTxt,
      headerRight: statusPill,
      extraClass: "ep-st-card",
      body: `
        <div class="ep-balance-grid">
          <div class="ep-bal-item">
            <span>Heute (Wärme)</span>
            <strong class="is-pv">${esc(fmtKwh(dDay.heat_kwh || 0, 1))}</strong>
          </div>
          <div class="ep-bal-item">
            <span>Monat (Wärme)</span>
            <strong>${esc(fmtKwh(dMon.heat_kwh || 0, 1))}</strong>
          </div>
          <div class="ep-bal-item">
            <span>Jahr / Gesamt</span>
            <strong>${esc(fmtKwh(dYr.heat_kwh || 0, 0))} / ${esc(fmtKwh(dTot.heat_kwh || 0, 0))}</strong>
          </div>
          <div class="ep-bal-item">
            <span>Prognose Heute / Morgen</span>
            <strong>${fcToday !== null && fcToday !== undefined ? esc(fmtKwh(fcToday, 1)) : "—"} / ${fcTom !== null && fcTom !== undefined ? esc(fmtKwh(fcTom, 1)) : "—"}</strong>
          </div>
        </div>
        ${verifyBanner}
        <div class="ep-muted-note" style="margin-top:6px">
          ℹ️ Virtueller Sensor über GEN24 Süd-Ost-Strings (Einstrahlung ${Math.round(irr)} W/m² · Puffer ${st.buffer_c !== null && st.buffer_c !== undefined ? `${fmtNum(st.buffer_c, 1)} °C` : "—"} · ΔT ${fmtNum(st.delta_t_k || 0, 0)} K). Verschiebt bei ≥ 0,8 kW Solarwärme die Vitocal-Mittagsladung.
        </div>
      `,
    });
  }

  async function loadWallboxHistory({ append = false } = {}) {
    if (ep.wbHistLoading) return;
    ep.wbHistLoading = true;
    render();
    try {
      const offset = append && ep.wbHistData && Array.isArray(ep.wbHistData.items) ? ep.wbHistData.items.length : 0;
      const qs = new URLSearchParams({
        consumer: ep.wbHistFilter || "all",
        range: ep.solarRange || "total",
        date: ep.solarDate || isoToday(),
        limit: "25",
        offset: String(offset),
      });
      const resp = await fetch(`./api/energy/wallbox/history?${qs.toString()}`, { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const d = await resp.json();
      if (append && ep.wbHistData && Array.isArray(ep.wbHistData.items)) {
        d.items = [...ep.wbHistData.items, ...(d.items || [])];
      }
      ep.wbHistData = d;
    } catch (err) {
      toast(`Ladehistorie konnte nicht geladen werden: ${err.message}`, "error");
    } finally {
      ep.wbHistLoading = false;
      render();
    }
  }

  function renderEvComparisonCard(evCmp, periodLabel) {
    if (!evCmp || typeof evCmp !== "object") return "";
    const cfg = evCmp.config || {};
    const ro = isFamilyMode();
    const mode = ep.evCmpMode || cfg.cost_mode || "opportunity";
    const useCash = mode === "cash";
    const fuelLbl = evCmp.fuel_label || "Diesel";

    const bev100 = useCash ? Number(evCmp.bev_eur_per_100km_cash || 0) : Number(evCmp.bev_eur_per_100km_opp || 0);
    const ice100 = Number(evCmp.ice_eur_per_100km || 0);
    const max100 = Math.max(ice100, bev100, 1);
    const bevPct = Math.min(100, Math.round((bev100 / max100) * 100));
    const icePct = Math.min(100, Math.round((ice100 / max100) * 100));

    const bevCost = useCash ? Number(evCmp.bev_cost_cash_eur || 0) : Number(evCmp.bev_cost_opp_eur || 0);
    const iceCost = Number(evCmp.ice_cost_eur || 0);
    const savings = useCash ? Number(evCmp.savings_cash_eur || 0) : Number(evCmp.savings_opp_eur || 0);
    const co2Kg = Number(evCmp.co2_saved_kg || 0);
    const co2Txt = co2Kg >= 1000 ? `${fmtNum(co2Kg / 1000, 2)} t` : `${Math.round(co2Kg)} kg`;

    const ann = evCmp.annual || {};
    const annBev = useCash ? ann.bev_cost_cash_eur : ann.bev_cost_opp_eur;
    const annSav = useCash ? ann.savings_cash_eur : ann.savings_opp_eur;
    const annCov = ann.home_coverage_pct;

    const draft = ep.evCmpDraft || cfg;
    const settingsHtml =
      ep.evCmpOpen && !ro
        ? `<div class="ep-subcard" style="margin-top:8px">
            <div class="detail-section-head">
              <span class="detail-section-title">⚙️ Vergleichs-Parameter (BEV vs. Verbrenner)</span>
            </div>
            <div class="ep-ev-form">
              <label>BEV-Verbrauch (kWh/100 km)
                <input type="number" step="0.1" min="8" max="60" value="${esc(draft.bev_kwh_per_100km ?? 20)}" data-ep-ev-field="bev_kwh_per_100km">
              </label>
              <label>Verbrenner (L/100 km)
                <input type="number" step="0.1" min="2" max="30" value="${esc(draft.ice_l_per_100km ?? 6.8)}" data-ep-ev-field="ice_l_per_100km">
              </label>
              <label>Kraftstoffart
                <select data-ep-ev-field="fuel_type">
                  <option value="diesel" ${(draft.fuel_type || "diesel") === "diesel" ? "selected" : ""}>Diesel (2,65 kg CO₂/L)</option>
                  <option value="petrol" ${draft.fuel_type === "petrol" ? "selected" : ""}>Benzin (2,37 kg CO₂/L)</option>
                </select>
              </label>
              <label>Kraftstoffpreis (€/L)
                <input type="number" step="0.01" min="0.5" max="5" value="${esc(draft.fuel_price_eur_l ?? 1.65)}" data-ep-ev-field="fuel_price_eur_l">
              </label>
              <label>Jahresfahrleistung (km/Jahr)
                <input type="number" step="500" min="1000" max="200000" value="${esc(draft.annual_km ?? 15000)}" data-ep-ev-field="annual_km">
              </label>
            </div>
            <div class="ep-tariff-actions" style="margin-top:8px">
              <button type="button" class="detail-pill active" data-ep-action="save-ev-cmp" ${ep.evCmpBusy ? "disabled" : ""}>💾 Parameter speichern</button>
              <button type="button" class="caretaker-mini-btn" data-ep-action="toggle-ev-cmp">Schließen</button>
            </div>
          </div>`
        : "";

    const bodyHtml = evCmp.has_data
      ? `
        <div class="ep-ev-bars">
          <div class="ep-ev-bar-row">
            <span class="ep-ev-bar-lbl">⚡ BEV (${fmtNum(cfg.bev_kwh_per_100km, 1)} kWh)</span>
            <div class="ep-ev-bar-track"><div class="ep-ev-bar-fill is-bev" style="width:${bevPct}%"></div></div>
            <span class="ep-ev-bar-val">${esc(fmtEur(bev100))} / 100 km</span>
          </div>
          <div class="ep-ev-bar-row">
            <span class="ep-ev-bar-lbl">⛽ ${esc(fuelLbl)} (${fmtNum(cfg.ice_l_per_100km, 1)} L)</span>
            <div class="ep-ev-bar-track"><div class="ep-ev-bar-fill is-ice" style="width:${icePct}%"></div></div>
            <span class="ep-ev-bar-val">${esc(fmtEur(ice100))} / 100 km</span>
          </div>
        </div>

        <div class="ep-balance-grid">
          <div class="ep-bal-item">
            <span>Geladene Reichweite</span>
            <strong>${Math.round(evCmp.charged_km || 0).toLocaleString("de-DE")} km</strong>
          </div>
          <div class="ep-bal-item">
            <span>Ersparnis (${esc(periodLabel)})</span>
            <strong class="is-ok">${esc(fmtEur(savings))}</strong>
          </div>
          <div class="ep-bal-item">
            <span>Eingesparter ${esc(fuelLbl)}</span>
            <strong>${fmtNum(evCmp.ice_liters || 0, 1)} L</strong>
          </div>
          <div class="ep-bal-item">
            <span>CO₂ eingespart</span>
            <strong class="is-pv">${esc(co2Txt)}</strong>
          </div>
        </div>

        ${
          annBev !== null && annBev !== undefined
            ? `<div class="ep-ev-annual">
                 <strong>📅 Hochrechnung auf ${Math.round(ann.annual_km || 15000).toLocaleString("de-DE")} km/Jahr:</strong>
                 BEV ca. <strong>${Math.round(annBev).toLocaleString("de-DE")} €</strong> vs. ${esc(fuelLbl)} <strong>${Math.round(ann.ice_cost_eur || 0).toLocaleString("de-DE")} €</strong>
                 → <strong class="is-ok">${Math.round(annSav || 0).toLocaleString("de-DE")} €/Jahr gespart</strong>
                 ${annCov !== null && annCov !== undefined ? ` · Heimlade-Abdeckung: <strong>${fmtNum(annCov, 0)} %</strong>` : ""}
               </div>`
            : ""
        }

        <div class="ep-muted-note" style="margin-top:6px">
          ℹ️ Basis: ${esc(fmtKwh(evCmp.total_kwh, 1))} an Wattpilot 1+2 (${fmtNum(evCmp.solar_share_pct, 0)} % Solar/BYD) · BEV ${esc(fmtEur(bevCost))} vs. ${esc(fuelLbl)} ${esc(fmtEur(iceCost))} (${fmtNum(cfg.fuel_price_eur_l, 2)} €/L${useCash ? ", PV/BYD = 0 €" : `, inkl. ${fmtNum((evCmp.export_eur_kwh || 0) * 100, 2)} ct entg. Einspeisung`}).
        </div>
      `
      : `<div class="ep-muted-note">Keine Wallbox-Ladedaten in diesem Zeitraum — wechsle auf Monat, Jahr oder Gesamt für den Solar-BEV vs. ${esc(fuelLbl)}-Vergleich.</div>`;

    const sumTxt = evCmp.has_data
      ? `${Math.round(evCmp.charged_km || 0).toLocaleString("de-DE")} km · ${fmtEur(bev100)}/100 km · ${fmtEur(savings)} gespart`
      : "Keine Wallbox-Daten in diesem Zeitraum";

    return renderCardShell("solar_ev_cmp", {
      title: `🚗 Solar-BEV vs. ${esc(fuelLbl)} (${esc(periodLabel)})`,
      summary: sumTxt,
      headerRight: !ro
        ? `<button type="button" class="caretaker-mini-btn" data-ep-action="toggle-ev-cmp" title="Verbrauch, Fahrleistung &amp; Preis anpassen">⚙️</button>`
        : "",
      extraClass: "ep-ev-card",
      body: `
        ${renderSolarPeriodBar()}
        <div class="ep-toolbar is-compact" style="margin-bottom:6px">
          <div class="ep-seg" role="tablist" aria-label="BEV Kostenmodus">
            <button type="button" class="ep-seg-btn ${useCash ? "is-active" : ""}" data-ep-ev-mode="cash">💶 Nur Netz</button>
            <button type="button" class="ep-seg-btn ${!useCash ? "is-active" : ""}" data-ep-ev-mode="opportunity">⚖️ Inkl. entg. Einspeisung</button>
          </div>
        </div>
        ${bodyHtml}
        ${settingsHtml}
      `,
    });
  }

  function renderWallboxHistoryCard(wbSum, periodLabel) {
    const isOpen = isCardOpen("solar_wb_hist", false);
    const ro = isFamilyMode();
    const s = wbSum || {};
    const cnt = Number(s.total_count || 0);
    const totKwh = Number(s.total_kwh || 0);
    const summaryText =
      cnt > 0
        ? `${cnt.toLocaleString("de-DE")} Ladungen · ${fmtKwh(totKwh, 1)} (WP1 ${fmtKwh(s.wp1_kwh || 0, 0)} · WP2 ${fmtKwh(s.wp2_kwh || 0, 0)})`
        : "Noch keine Ladevorgänge in diesem Zeitraum";

    let bodyHtml = "";
    if (isOpen) {
      const hd = ep.wbHistData;
      const items = (hd && Array.isArray(hd.items) ? hd.items : []);
      const totalMatched = hd ? Number(hd.total_count || 0) : cnt;
      const hasMore = items.length < totalMatched;
      bodyHtml = `
        ${renderSolarPeriodBar()}
        <div class="ep-toolbar is-compact" style="margin-bottom:8px">
          <div class="ep-seg" role="tablist" aria-label="Wallbox-Filter">
            ${[
              ["all", "Alle"],
              ["wattpilot_1", "Wattpilot 1"],
              ["wattpilot_2", "Wattpilot 2"],
            ]
              .map(
                ([fk, lbl]) =>
                  `<button type="button" class="ep-seg-btn ${ep.wbHistFilter === fk ? "is-active" : ""}" data-ep-wb-filter="${fk}">${lbl}</button>`
              )
              .join("")}
          </div>
          ${
            !ro
              ? `<button type="button" class="caretaker-mini-btn" data-ep-action="wb-csv-trigger" ${ep.wbHistBusy ? "disabled" : ""}>${ep.wbHistBusy ? "⏳ Importiere…" : "📤 Wattpilot CSV importieren"}</button>
                 <input type="file" accept=".csv,text/csv" data-ep-wb-csv-input style="display:none">`
              : ""
          }
        </div>
        ${
          ep.wbHistLoading && !items.length
            ? `<div class="ep-loading">⏳ Lade Ladevorgänge…</div>`
            : items.length
              ? `
                <div class="ep-wb-hist-list">
                  ${items
                    .map((it) => {
                      const dFmt = it.date_local ? `${it.date_local.slice(8, 10)}.${it.date_local.slice(5, 7)}.${it.date_local.slice(0, 4)}` : "";
                      const tFmt = it.started_at && it.started_at.length >= 16 ? it.started_at.slice(11, 16) : "";
                      const wpTag = it.consumer === "wattpilot_2" ? "WP2" : "WP1";
                      return `
                        <div class="ep-wb-hist-item">
                          <div class="ep-wb-hist-top">
                            <span><span class="ep-wb-pill">${wpTag}</span>${esc(dFmt)}${tFmt ? ` · ${esc(tFmt)} Uhr` : ""}${it.chip_name ? ` · ${esc(it.chip_name)}` : ""}</span>
                            <strong>${esc(fmtKwh(it.energy_kwh, 2))}</strong>
                          </div>
                          <div class="ep-wb-hist-meta">
                            ${it.charge_duration ? `<span>⏱ ${esc(it.charge_duration)}</span>` : ""}
                            ${it.max_kw ? `<span>⚡ max ${fmtNum(it.max_kw, 1)} kW</span>` : ""}
                            ${it.eco_pct > 0 ? `<span>🍃 Eco ${Math.round(it.eco_pct)}%</span>` : ""}
                            <span>${it.estimated ? "~" : ""}☀️ ${Math.round(it.pv_pct || 0)}% · 🔋 ${Math.round(it.byd_pct || 0)}% · ⚡ ${Math.round(it.grid_pct || 0)}%</span>
                            <span>(${esc(fmtEur(it.grid_cost_eur))} Netz · ${esc(fmtEur(it.savings_eur))} gespart)</span>
                          </div>
                        </div>
                      `;
                    })
                    .join("")}
                </div>
                ${
                  hasMore
                    ? `<div style="margin-top:8px;text-align:center">
                        <button type="button" class="caretaker-mini-btn" data-ep-action="wb-hist-more" ${ep.wbHistLoading ? "disabled" : ""}>
                          ${ep.wbHistLoading ? "⏳ Lade…" : `Weitere laden (${items.length} / ${totalMatched})`}
                        </button>
                      </div>`
                    : ""
                }
              `
              : `<div class="ep-muted-note">Keine Ladevorgänge für diesen Filter gefunden.</div>`
        }
      `;
    }

    return renderCardShell("solar_wb_hist", {
      title: `🔌 Ladehistorie Wattpilot 1 &amp; 2 (${esc(periodLabel)})`,
      summary: summaryText,
      body: bodyHtml,
      extraClass: "ep-sched-card",
      defaultOpen: false,
    });
  }

  // ── Solar.web Tab Renderer ────────────────────────────────────────────────

  const SOLAR_KPI_SLOTS = [
    ["day", "Heute"],
    ["month", "Monat"],
    ["year", "Jahr"],
    ["total", "Gesamt"],
  ];

  function renderSolarLiveKpis(live, liveKpis) {
    const td = (live && live.today) || {};
    const idx = Math.max(0, Math.min(3, Number(ep.kpiIdx) || 0));
    const [slotKey, slotShort] = SOLAR_KPI_SLOTS[idx];
    const k = (liveKpis && liveKpis[slotKey]) || null;
    const isDay = slotKey === "day";

    const periodTag = k && k.label ? k.label : isDay ? "heute" : slotShort;
    const pvVal = isDay ? (k ? k.pv_kwh : td.pv_kwh) : k ? k.pv_kwh : null;
    const pvSub = isDay
      ? td.forecast_today_kwh !== null && td.forecast_today_kwh !== undefined
        ? `Prognose: ${fmtKwh(td.forecast_today_kwh, 1)}`
        : "Lokal gemessen"
      : k && k.export_kwh !== null && k.export_kwh !== undefined
        ? `Einspeisung: ${fmtKwh(k.export_kwh, 1)}`
        : "Solar.web Archiv";

    const revVal = isDay ? (k ? k.revenue_eur : td.revenue_eur) : k ? k.revenue_eur : null;
    const autVal = isDay ? (k ? k.autarky_pct : td.autarky_pct) : k ? k.autarky_pct : null;

    const battCh = isDay ? (k ? k.batt_charge_kwh : td.batt_charge_kwh) : k ? k.batt_charge_kwh : null;
    const battDis = isDay ? (k ? k.batt_discharge_kwh : td.batt_discharge_kwh) : k ? k.batt_discharge_kwh : null;
    const battSub = isDay
      ? live && live.battery && live.battery.temp_c !== null && live.battery.temp_c !== undefined
        ? `${fmtTemp(live.battery.temp_c)} · ${Math.round(live.battery.voltage_v || 0)} V`
        : "BYD HVS 20 kWh"
      : k && k.batt_cycles !== null && k.batt_cycles !== undefined
        ? `Vollzyklen: ${fmtNum(k.batt_cycles, 1)}`
        : "BYD HVS 20,48 kWh";

    const evVal = isDay ? (k ? k.ev_kwh : td.ev_kwh) : k ? k.ev_kwh : null;
    const vcVal = isDay ? (k ? k.vitocal_kwh : td.vitocal_kwh) : k ? k.vitocal_kwh : null;

    const lblPv = isDay ? "PV heute" : `PV (${periodTag})`;
    const lblRev = isDay ? "Ertrag heute" : `Ertrag (${periodTag})`;
    const lblByd = isDay ? "BYD heute (Lad / Entl)" : `BYD ${periodTag} (Lad / Entl)`;
    const lblEv = isDay ? "E-Auto & Heizung heute" : `E-Auto & Heizung (${periodTag})`;

    const dotsHtml = SOLAR_KPI_SLOTS.map(([sk, sl], i) => {
      const tip = (liveKpis && liveKpis[sk] && liveKpis[sk].label) || sl;
      return `<button type="button" class="ep-kpi-dot ${i === idx ? "is-active" : ""}" data-ep-kpi-slot="${i}" title="${esc(sl)} (${esc(tip)})" aria-label="${esc(sl)}"></button>`;
    }).join("");

    return `
      <div class="ep-kpi-grid ep-kpi-fade" style="margin-top:10px">
        <div class="ep-kpi is-clickable" data-ep-kpi-next="1" title="Antippen für nächsten Zeitraum (${esc(periodTag)})">
          <span class="ep-kpi-lbl">${esc(lblPv)}</span>
          <strong class="ep-kpi-val is-pv">${esc(fmtKwh(pvVal, isDay ? 2 : 1))}</strong>
          <span class="ep-kpi-sub">${esc(pvSub)}</span>
        </div>
        <div class="ep-kpi is-clickable" data-ep-kpi-next="1" title="Antippen für nächsten Zeitraum (${esc(periodTag)})">
          <span class="ep-kpi-lbl">${esc(lblRev)}</span>
          <strong class="ep-kpi-val is-ok">${esc(fmtEur(revVal))}</strong>
          <span class="ep-kpi-sub">Autarkie ${esc(fmtPct(autVal))}</span>
        </div>
        <div class="ep-kpi is-clickable" data-ep-kpi-next="1" title="Antippen für nächsten Zeitraum (${esc(periodTag)})">
          <span class="ep-kpi-lbl">${esc(lblByd)}</span>
          <strong class="ep-kpi-val">${esc(fmtKwh(battCh, 1))} / ${esc(fmtKwh(battDis, 1))}</strong>
          <span class="ep-kpi-sub">${esc(battSub)}</span>
        </div>
        <div class="ep-kpi is-clickable" data-ep-kpi-next="1" title="Antippen für nächsten Zeitraum (${esc(periodTag)})">
          <span class="ep-kpi-lbl">${esc(lblEv)}</span>
          <strong class="ep-kpi-val">${esc(fmtKwh(evVal, 1))} · ${esc(fmtKwh(vcVal, 1))}</strong>
          <span class="ep-kpi-sub">WP1+2 · Vitocal</span>
        </div>
      </div>
      <div class="ep-kpi-pager" role="group" aria-label="KPI-Zeitraum wechseln">
        <div class="ep-kpi-dots">${dotsHtml}</div>
        <span class="ep-kpi-pager-lbl">${esc(isDay ? "Heute" : periodTag)}</span>
        <button type="button" class="ep-kpi-pause-btn ${ep.kpiPaused ? "is-paused" : ""}" data-ep-kpi-pause="1" title="${ep.kpiPaused ? "Automatischen Wechsel fortsetzen (7 s)" : "Automatischen Wechsel pausieren"}">${ep.kpiPaused ? "▶" : "⏸"}</button>
      </div>
    `;
  }

  function renderSolarTab() {
    const data = ep.solarData;
    if (!data) {
      return `<div class="ep-loading">⏳ Lade lokale Fronius- &amp; Solar-Daten…</div>`;
    }
    const live = data.live || {};
    const td = live.today || {};
    const hist = data.history || {};
    const sum = hist.summary || {};

    if (ep.solarRange === "day" && (ep.solarPerspective === "profitability" || ep.solarPerspective === "costs")) {
      ep.solarPerspective = "production";
    }

    let chartHtml = "";
    if (ep.solarRange === "day") {
      chartHtml = renderSolarDayCurveSvg(hist.points || []);
    } else if (ep.solarRange === "month") {
      chartHtml = renderSolarBarChartSvg(
        hist.days || [],
        (d) => String(Number(String(d.date || "0").slice(8, 10)) || ""),
        "day",
        {
          ym: hist.ym || String(ep.solarDate || "").slice(0, 7),
          daysInMonth: hist.days_in_month || 31,
          forecastBars: hist.forecast_bars || {},
        }
      );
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

    const perspOptions =
      ep.solarRange === "day"
        ? [
            ["production", "☀️ Produktion"],
            ["consumption", "🏠 Verbrauch"],
            ["consumers", "⚡ Verbraucher"],
          ]
        : [
            ["production", "☀️ Produktion"],
            ["consumption", "🏠 Verbrauch"],
            ["consumers", "⚡ Verbraucher"],
            ["profitability", "💶 Rentabilität"],
            ["costs", "🔌 Kosten"],
          ];
    const perspectiveBarHtml = `
      <div class="ep-perspective-bar" role="tablist" aria-label="Analyse-Perspektive">
        ${perspOptions
          .map(
            ([pk, lbl]) =>
              `<button type="button" class="ep-persp-btn ${ep.solarPerspective === pk ? "is-active" : ""}" data-ep-solar-persp="${pk}">${lbl}</button>`
          )
          .join("")}
      </div>
    `;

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
          <p class="ep-muted-note">Formel: <code>Eigenverbrauch × (Bezugspreis + EV-Bonus) + (Einspeisung × Vergütung)</code></p>
          <div class="ep-tariff-rows">
            ${ep.tariffDraft
              .map(
                (t, i) => `
              <div class="ep-tariff-row">
                <input type="date" value="${esc(t.valid_from || "2022-01-01")}" data-ep-tariff-idx="${i}" data-ep-tariff-field="valid_from" aria-label="Gültig ab">
                <input type="number" step="0.0001" min="0" value="${esc(t.import_eur_kwh)}" data-ep-tariff-idx="${i}" data-ep-tariff-field="import_eur_kwh" placeholder="Bezug €/kWh" title="Bezugspreis €/kWh">
                <input type="number" step="0.0001" min="0" value="${esc(t.export_eur_kwh)}" data-ep-tariff-idx="${i}" data-ep-tariff-field="export_eur_kwh" placeholder="Einspeis. €/kWh" title="Einspeisevergütung €/kWh">
                <input type="number" step="0.0001" min="0" value="${esc(t.self_consumption_bonus_eur_kwh ?? 0)}" data-ep-tariff-idx="${i}" data-ep-tariff-field="self_consumption_bonus_eur_kwh" placeholder="EV-Bonus €/kWh" title="Eigenverbrauchs-Vergütung (EEG 2012) €/kWh">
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
              <thead><tr><th>Jahr</th><th>PV-Ertrag</th><th>Eigenverbrauch</th><th>Einspeisung</th><th>BYD Lad / Entl</th><th>Netzbezug</th><th>Autarkie</th><th>Ertrag (€)</th></tr></thead>
              <tbody>
                ${hist.years
                  .map(
                    (y) => `<tr data-ep-solar-drill-range="year" data-ep-solar-drill-date="${esc(y.year)}-01-01" style="cursor:pointer">
                      <td><strong>${esc(y.year)}</strong></td>
                      <td>${esc(fmtKwh(y.pv_kwh, 0))}</td>
                      <td>${esc(fmtKwh(y.self_consumption_kwh, 0))}</td>
                      <td>${esc(fmtKwh(y.grid_export_kwh, 0))}</td>
                      <td>${esc(fmtKwh(y.batt_charge_kwh, 0))} / ${esc(fmtKwh(y.batt_discharge_kwh, 0))}</td>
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

    const pvLiveW = Number((live.pv && live.pv.total_w) || 0);
    const bydSoc = live.battery && live.battery.soc_pct !== null && live.battery.soc_pct !== undefined ? Math.round(live.battery.soc_pct) : null;
    const loadLiveW = Number((live.load && live.load.total_w) || 0);
    const liveSummary = `PV ${fmtW(pvLiveW)}${bydSoc !== null ? ` · BYD ${bydSoc} %` : ""} · Haus ${fmtW(loadLiveW)}`;
    const periodLbl = ep.solarRange === "total" ? "Gesamt" : formatPeriodLabel(ep.solarDate, ep.solarRange);
    const histSummary = `PV ${fmtKwh(sum.pv_kwh, 1)} · Autarkie ${fmtPct(sum.autarky_pct)} · Ertrag ${fmtEur(sum.revenue_eur)}`;

    return `
      ${renderTabCollapseBar("solar")}

      ${renderCardShell("solar_live", {
        title: "☀️ Live-Energiefluss (100 % lokal)",
        summary: liveSummary,
        headerRight: `<span class="caretaker-pill is-ok">Fronius GEN24 + Symo · Lokal</span>`,
        body: `
          <div data-ep-flow-container>${renderSolarFlowSvg(live)}</div>
          <div data-ep-live-kpis>${renderSolarLiveKpis(live, data.live_kpis)}</div>
        `,
      })}

      ${renderCardShell("solar_history", {
        title: `📊 Energie-Archiv &amp; Diagramme (${esc(periodLbl)})`,
        summary: histSummary,
        body: `
          ${renderSolarPeriodBar({ compact: false, showTariffs: true })}

          ${perspectiveBarHtml}
          ${tariffEditorHtml}

          <div class="ep-balance-grid">
            <div class="ep-bal-item"><span>Erzeugung (Direkt / BYD / Netz)</span><strong class="is-pv">${esc(fmtKwh(sum.pv_kwh, 1))}</strong></div>
            <div class="ep-bal-item"><span>BYD Speicher (Lad / Entl)</span><strong class="is-info">${esc(fmtKwh(sum.batt_charge_kwh, 1))} / ${esc(fmtKwh(sum.batt_discharge_kwh, 1))}</strong></div>
            <div class="ep-bal-item"><span>Eigenverbrauch (${scBarPct} %)</span><strong class="is-ok">${esc(fmtKwh(sum.self_consumption_kwh, 1))}</strong></div>
            <div class="ep-bal-item"><span>Einspeisung (${esc(fmtEur(sum.feedin_revenue_eur))})</span><strong>${esc(fmtKwh(sum.grid_export_kwh, 1))}</strong></div>
            <div class="ep-bal-item"><span>Netzbezug (${esc(fmtEur(sum.grid_cost_eur))})</span><strong class="is-crit">${esc(fmtKwh(sum.grid_import_kwh, 1))}</strong></div>
            <div class="ep-bal-item"><span>Ertrag &amp; Ersparnis (Autarkie ${esc(fmtPct(sum.autarky_pct))})</span><strong class="is-ok">${esc(fmtEur(sum.revenue_eur))}</strong></div>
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
        `,
      })}

      ${renderConsumerMixCard(data.consumer_mix, data.wallbox_sessions, periodLbl)}

      ${renderEvComparisonCard(data.ev_comparison, periodLbl)}

      ${renderWallboxHistoryCard(data.wallbox_history_summary, periodLbl)}

      ${renderBackupCard("solar_backup")}
    `;
  }

  // ── Vitocal / ViCare Tab Renderer ─────────────────────────────────────────

  function renderVitocalReportPanel() {
    if (ep.reportLoading && !ep.reportData) {
      return `<div class="ep-loading">⏳ Lade Erweiterte Berichte &amp; Außentemperaturen…</div>`;
    }
    const r = ep.reportData;
    const vs = (r && r.view_stats) || {};
    const ts = (r && r.total_stats) || {};
    const activeStats = ep.reportDetailScope === "total" ? ts : vs;
    const en = activeStats.energy || {};
    const od = activeStats.outdoor || {};

    return `
      <div class="ep-report-controls">
        <div class="ep-report-presets">
          <button type="button" class="ep-persp-btn" data-ep-report-preset="30d">30 Tage</button>
          <button type="button" class="ep-persp-btn" data-ep-report-preset="12m">12 Monate</button>
          <button type="button" class="ep-persp-btn" data-ep-report-preset="2026">2026</button>
          <button type="button" class="ep-persp-btn" data-ep-report-preset="all">Seit IBN 2023</button>
        </div>
        <div class="ep-report-dates">
          <label>Von <input type="date" value="${esc(ep.reportFrom)}" data-ep-report-from></label>
          <label>Bis <input type="date" value="${esc(ep.reportTo)}" data-ep-report-to></label>
        </div>
        <div class="ep-report-row">
          <div class="ep-seg" role="tablist" aria-label="Granularität">
            ${[
              ["hour", "Stündlich"],
              ["day", "Täglich"],
              ["week", "Wöchentlich"],
              ["month", "Monatlich"],
              ["year", "Jährlich"],
            ]
              .map(
                ([gk, lbl]) =>
                  `<button type="button" class="ep-seg-btn ${ep.reportGranularity === gk ? "is-active" : ""}" data-ep-report-gran="${gk}">${lbl}</button>`
              )
              .join("")}
          </div>
          <div class="ep-seg" role="tablist" aria-label="Kennzahl">
            <button type="button" class="ep-seg-btn ${ep.reportMetric === "elec" ? "is-active" : ""}" data-ep-report-metric="elec">⚡ Strom</button>
            <button type="button" class="ep-seg-btn ${ep.reportMetric === "heat" ? "is-active" : ""}" data-ep-report-metric="heat">🔥 Wärme</button>
          </div>
        </div>
      </div>

      ${
        r && r.effective_from && r.effective_from !== r.date_from
          ? `<div class="ep-muted-note">ℹ️ Stündliche Darstellung auf max. 14 Tage begrenzt (ab ${esc(r.effective_from)}).</div>`
          : ""
      }

      ${r ? renderVitocalReportChartSvg(r) : `<div class="ep-empty-chart">Lade Daten…</div>`}

      <div class="ep-details-box">
        <div class="ep-toolbar" style="margin-bottom:8px">
          <div class="ep-seg">
            <button type="button" class="ep-seg-btn ${ep.reportDetailScope === "view" ? "is-active" : ""}" data-ep-detail-scope="view">Aktuelle Chart-Ansicht</button>
            <button type="button" class="ep-seg-btn ${ep.reportDetailScope === "total" ? "is-active" : ""}" data-ep-detail-scope="total">Gesamter Zeitraum</button>
          </div>
          <div class="ep-seg">
            <button type="button" class="ep-seg-btn ${ep.reportDetailDim === "energy" ? "is-active" : ""}" data-ep-detail-dim="energy">⚡ Energie</button>
            <button type="button" class="ep-seg-btn ${ep.reportDetailDim === "temp" ? "is-active" : ""}" data-ep-detail-dim="temp">🌡️ Außentemperatur</button>
          </div>
        </div>

        ${
          ep.reportDetailDim === "temp"
            ? `<div class="ep-balance-grid">
                <div class="ep-bal-item"><span>Ø Außentemperatur</span><strong>${esc(fmtTemp(od.avg_c))}</strong></div>
                <div class="ep-bal-item"><span>Max-Wert${od.max_label ? ` (${esc(od.max_label)})` : ""}</span><strong class="is-crit">${esc(fmtTemp(od.max_c))}</strong></div>
                <div class="ep-bal-item"><span>Min-Wert${od.min_label ? ` (${esc(od.min_label)})` : ""}</span><strong class="is-info">${esc(fmtTemp(od.min_c))}</strong></div>
              </div>`
            : `<div class="ep-balance-grid">
                <div class="ep-bal-item"><span>Gesamt-${ep.reportMetric === "heat" ? "Wärme" : "Strom"}</span><strong class="${ep.reportMetric === "heat" ? "is-pv" : "is-info"}">${esc(fmtKwh(en.selected_total_kwh, 1))}</strong></div>
                <div class="ep-bal-item"><span>Strom / Wärme gesamt</span><strong>${esc(fmtKwh(en.elec_total_kwh, 1))} / ${esc(fmtKwh(en.heat_total_kwh, 1))}</strong></div>
                <div class="ep-bal-item"><span>JAZ / COP</span><strong class="is-ok">${esc(fmtNum(en.jaz, 2))}</strong></div>
                <div class="ep-bal-item"><span>Max-Wert${en.selected_max_label ? ` (${esc(en.selected_max_label)})` : ""}</span><strong>${esc(fmtKwh(en.selected_max_kwh, 1))}</strong></div>
                <div class="ep-bal-item"><span>Min-Wert${en.selected_min_label ? ` (${esc(en.selected_min_label)})` : ""}</span><strong>${esc(fmtKwh(en.selected_min_kwh, 1))}</strong></div>
                <div class="ep-bal-item"><span>Ø pro Intervall</span><strong>${esc(fmtKwh(en.selected_avg_kwh, 1))}</strong></div>
              </div>`
        }
      </div>
    `;
  }

  function renderSyncBadge(pendObj, ...keys) {
    if (!pendObj) return "";
    const active = keys.find((k) => Boolean(pendObj[k]));
    if (!active) return "";
    const info = pendObj[active] || {};
    const sec = info.remaining_s ? ` (~${info.remaining_s} s)` : "";
    return `<span class="ep-sync-badge" title="${esc(info.label || active)}: Wartet auf Rückmeldung der Viessmann-Cloud">⏳ Cloud-Sync läuft…${sec}</span>`;
  }

  function hhmmToMins(s) {
    const [h, m] = String(s || "00:00").split(":").map(Number);
    return (h || 0) * 60 + (m || 0);
  }

  function renderTimeSelectOptions(selectedVal, { allow24 = true, stepMin = 10 } = {}) {
    const opts = [];
    const maxMin = allow24 ? 1440 : 1430;
    for (let m = 0; m <= maxMin; m += stepMin) {
      const val = `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
      opts.push(`<option value="${val}" ${val === selectedVal ? "selected" : ""}>${val}</option>`);
    }
    return opts.join("");
  }

  function renderVitocalSchedulesCard(lv, prov) {
    const ro = isFamilyMode();
    const sd = ep.schedData;
    const pend = { ...(lv.pending_sync || {}), ...((sd && sd.pending_sync) || {}) };
    const isCloud = (prov.mode || "vicare_cloud") === "vicare_cloud";

    if (ep.schedLoading && !sd) {
      return `
        <div class="detail-section ep-card">
          <div class="detail-section-head">
            <span class="detail-section-title">🗓️ Wochen-Zeitprogramme (Heizung &amp; Warmwasser)</span>
          </div>
          <div class="ep-loading">⏳ Lade Zeitprogramme, Hysterese &amp; Hygieneprogramm…</div>
        </div>
      `;
    }

    const kind = ep.schedTab === "dhw" ? "dhw" : "heating";
    const sched = (ep.schedDraft[kind]) || (sd && (kind === "heating" ? sd.heating_schedule : sd.dhw_schedule)) || {};
    const daysMeta = [
      ["mon", "Mo"],
      ["tue", "Di"],
      ["wed", "Mi"],
      ["thu", "Do"],
      ["fri", "Fr"],
      ["sat", "Sa"],
      ["sun", "So"],
    ];
    const hygDayLabels = {
      Mon: "Montag",
      Tue: "Dienstag",
      Wed: "Mittwoch",
      Thu: "Donnerstag",
      Fri: "Freitag",
      Sat: "Samstag",
      Sun: "Sonntag",
    };

    const redTemp = typeof lv.reduced_temp_c === "number" ? Math.round(lv.reduced_temp_c) : 18;
    const normTemp = typeof lv.normal_temp_c === "number" ? Math.round(lv.normal_temp_c) : 20;
    const comfTemp = typeof lv.comfort_temp_c === "number" ? Math.round(lv.comfort_temp_c) : 22;
    const wwTarget = typeof lv.ww_target_c === "number" ? Math.round(lv.ww_target_c) : 48;
    const hysOn = typeof lv.ww_hysteresis_on_k === "number" ? lv.ww_hysteresis_on_k : 5.0;
    const hysOff = typeof lv.ww_hysteresis_off_k === "number" ? lv.ww_hysteresis_off_k : 0.0;
    const wwOptions = Array.isArray(lv.ww_modes) && lv.ww_modes.length ? lv.ww_modes : ["efficient", "efficient_with_min_comfort", "off"];
    const wwModeLabels = { efficient: "Eco", efficient_with_min_comfort: "Komfort", off: "Aus" };
    const hyg = ep.hygieneDraft || (sd && sd.hygiene) || {
      enabled: true,
      active: false,
      mode: "weekly",
      weekday: "Wed",
      start_hour: 2,
      start_minute: 30,
      target_temp_c: 60,
    };
    const hygTimeStr = `${String(hyg.start_hour ?? 2).padStart(2, "0")}:${String(hyg.start_minute ?? 30).padStart(2, "0")}`;

    const topSettingsHtml =
      kind === "heating"
        ? `
          <div class="ep-sched-temps-grid">
            <div class="ep-stepper-card ep-temp-lvl is-reduced">
              <div class="ep-ctrl-head-row">
                <span class="ep-ctrl-lbl">🔵 Reduziert</span>
                ${renderSyncBadge(pend, "reduced_temp_c")}
              </div>
              <div class="temp-stepper">
                <button type="button" class="temp-step-btn" data-ep-vc-act="reduced_temp" data-ep-vc-val="${Math.max(10, redTemp - 1)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>−</button>
                <div class="temp-step-center"><div class="temp-step-target">${redTemp} °C</div></div>
                <button type="button" class="temp-step-btn" data-ep-vc-act="reduced_temp" data-ep-vc-val="${Math.min(24, redTemp + 1)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>+</button>
              </div>
            </div>
            <div class="ep-stepper-card ep-temp-lvl is-normal">
              <div class="ep-ctrl-head-row">
                <span class="ep-ctrl-lbl">🟢 Normal</span>
                ${renderSyncBadge(pend, "normal_temp_c")}
              </div>
              <div class="temp-stepper">
                <button type="button" class="temp-step-btn" data-ep-vc-act="normal_temp" data-ep-vc-val="${Math.max(14, normTemp - 1)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>−</button>
                <div class="temp-step-center"><div class="temp-step-target">${normTemp} °C</div></div>
                <button type="button" class="temp-step-btn" data-ep-vc-act="normal_temp" data-ep-vc-val="${Math.min(26, normTemp + 1)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>+</button>
              </div>
            </div>
            <div class="ep-stepper-card ep-temp-lvl is-comfort">
              <div class="ep-ctrl-head-row">
                <span class="ep-ctrl-lbl">🟠 Komfort</span>
                ${renderSyncBadge(pend, "comfort_temp_c")}
              </div>
              <div class="temp-stepper">
                <button type="button" class="temp-step-btn" data-ep-vc-act="comfort_temp" data-ep-vc-val="${Math.max(14, comfTemp - 1)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>−</button>
                <div class="temp-step-center"><div class="temp-step-target">${comfTemp} °C</div></div>
                <button type="button" class="temp-step-btn" data-ep-vc-act="comfort_temp" data-ep-vc-val="${Math.min(28, comfTemp + 1)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>+</button>
              </div>
            </div>
          </div>
        `
        : `
          <div class="ep-sched-temps-grid">
            <div class="ep-stepper-card">
              <div class="ep-ctrl-head-row">
                <span class="ep-ctrl-lbl">🚿 Wunschtemperatur</span>
                ${renderSyncBadge(pend, "ww_target_c")}
              </div>
              <div class="temp-stepper">
                <button type="button" class="temp-step-btn" data-ep-vc-act="ww_target_temp" data-ep-vc-val="${Math.max(30, wwTarget - 1)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>−</button>
                <div class="temp-step-center"><div class="temp-step-target">${wwTarget} °C</div></div>
                <button type="button" class="temp-step-btn" data-ep-vc-act="ww_target_temp" data-ep-vc-val="${Math.min(60, wwTarget + 1)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>+</button>
              </div>
            </div>
            <div class="ep-stepper-card">
              <div class="ep-ctrl-head-row">
                <span class="ep-ctrl-lbl">↕️ Einschalt-Hysterese</span>
                ${renderSyncBadge(pend, "ww_hysteresis_on_k")}
              </div>
              <div class="temp-stepper">
                <button type="button" class="temp-step-btn" data-ep-vc-act="ww_hysteresis_on" data-ep-vc-val="${Math.max(1.0, Number((hysOn - 0.5).toFixed(1)))}" ${ro || ep.ctrlBusy ? "disabled" : ""}>−</button>
                <div class="temp-step-center"><div class="temp-step-target">${fmtNum(hysOn, 1)} K</div><div class="temp-step-current">Start bei ${fmtNum(wwTarget - hysOn, 1)} °C</div></div>
                <button type="button" class="temp-step-btn" data-ep-vc-act="ww_hysteresis_on" data-ep-vc-val="${Math.min(10.0, Number((hysOn + 0.5).toFixed(1)))}" ${ro || ep.ctrlBusy ? "disabled" : ""}>+</button>
              </div>
            </div>
            <div class="ep-stepper-card">
              <div class="ep-ctrl-head-row">
                <span class="ep-ctrl-lbl">⏹ Ausschalt-Hysterese</span>
                ${renderSyncBadge(pend, "ww_hysteresis_off_k")}
              </div>
              <div class="temp-stepper">
                <button type="button" class="temp-step-btn" data-ep-vc-act="ww_hysteresis_off" data-ep-vc-val="${Math.max(0.0, Number((hysOff - 0.5).toFixed(1)))}" ${ro || ep.ctrlBusy ? "disabled" : ""}>−</button>
                <div class="temp-step-center"><div class="temp-step-target">${fmtNum(hysOff, 1)} K</div><div class="temp-step-current">Stopp bei ${fmtNum(wwTarget + hysOff, 1)} °C</div></div>
                <button type="button" class="temp-step-btn" data-ep-vc-act="ww_hysteresis_off" data-ep-vc-val="${Math.min(2.5, Number((hysOff + 0.5).toFixed(1)))}" ${ro || ep.ctrlBusy ? "disabled" : ""}>+</button>
              </div>
            </div>
          </div>

          <div class="ep-ctrl-row" style="margin-top:8px">
            <div class="ep-ctrl-head-row">
              <span class="ep-ctrl-lbl">Betriebsart Warmwasser</span>
              ${renderSyncBadge(pend, "ww_mode")}
            </div>
            <div class="detail-pill-row">
              ${wwOptions
                .map(
                  (wm) =>
                    `<button type="button" class="detail-pill ${lv.ww_mode === wm ? "active" : ""}" data-ep-vc-act="ww_mode" data-ep-vc-val="${esc(wm)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>${esc(wwModeLabels[wm] || wm)}</button>`
                )
                .join("")}
            </div>
          </div>

          <div class="ep-subcard ep-hygiene-box">
            <div class="detail-section-head">
              <span class="detail-section-title">🦠 Hygieneprogramm (Legionellenschutz)</span>
              <div class="ep-head-badges">
                ${renderSyncBadge(pend, "hygiene")}
                <span class="caretaker-pill ${hyg.active ? "is-warn" : hyg.enabled ? "is-ok" : "is-neutral"}">${hyg.active ? "🔥 Läuft gerade" : hyg.enabled ? "Aktiviert" : "Aus"}</span>
              </div>
            </div>
            <div class="ep-hygiene-grid">
              <label class="ep-hyg-field">
                <span>Status</span>
                <button type="button" class="detail-pill ${hyg.enabled ? "active" : ""}" data-ep-hyg-toggle="1" ${ro || ep.schedBusy ? "disabled" : ""}>${hyg.enabled ? "✅ Aktiviert" : "⏸ Ausgeschaltet"}</button>
              </label>
              <label class="ep-hyg-field">
                <span>Zieltemperatur</span>
                <select data-ep-hyg-field="target_temp_c" ${ro || ep.schedBusy ? "disabled" : ""}>
                  ${[55, 60, 62, 65, 68, 70].map((t) => `<option value="${t}" ${Number(hyg.target_temp_c) === t ? "selected" : ""}>${t} °C</option>`).join("")}
                </select>
              </label>
              <label class="ep-hyg-field">
                <span>Intervall</span>
                <select data-ep-hyg-field="mode" ${ro || ep.schedBusy ? "disabled" : ""}>
                  <option value="weekly" ${hyg.mode === "weekly" ? "selected" : ""}>Wöchentlich</option>
                  <option value="daily" ${hyg.mode === "daily" ? "selected" : ""}>Täglich</option>
                </select>
              </label>
              ${
                hyg.mode !== "daily"
                  ? `<label class="ep-hyg-field">
                      <span>Wochentag</span>
                      <select data-ep-hyg-field="weekday" ${ro || ep.schedBusy ? "disabled" : ""}>
                        ${Object.entries(hygDayLabels)
                          .map(([wk, lbl]) => `<option value="${wk}" ${String(hyg.weekday).toLowerCase() === wk.toLowerCase() ? "selected" : ""}>${lbl}</option>`)
                          .join("")}
                      </select>
                    </label>`
                  : ""
              }
              <label class="ep-hyg-field">
                <span>Startzeit</span>
                <select data-ep-hyg-field="time" ${ro || ep.schedBusy ? "disabled" : ""}>
                  ${renderTimeSelectOptions(hygTimeStr, { allow24: false, stepMin: 10 })}
                </select>
              </label>
              ${
                !ro
                  ? `<div class="ep-hyg-save">
                      <button type="button" class="detail-pill ${ep.hygieneDirty ? "active" : ""}" data-ep-action="save-hygiene" ${ep.schedBusy ? "disabled" : ""}>💾 Hygiene speichern</button>
                    </div>`
                  : ""
              }
            </div>
          </div>
        `;

    const timelineRowsHtml = daysMeta
      .map(([dayKey, dayShort]) => {
        const entries = Array.isArray(sched[dayKey]) ? sched[dayKey] : [];
        const isEditing = ep.schedEditDay === dayKey;
        const segmentsHtml = entries
          .map((e) => {
            const sMin = hhmmToMins(e.start);
            const eMin = hhmmToMins(e.end);
            const leftPct = ((sMin / 1440) * 100).toFixed(2);
            const widthPct = Math.max(1.2, ((eMin - sMin) / 1440) * 100).toFixed(2);
            const cls = kind === "dhw" ? "is-dhw" : e.mode === "comfort" ? "is-comfort" : "is-normal";
            const lbl = widthPct >= 14 ? `${e.start}–${e.end}` : "";
            return `<div class="ep-tl-seg ${cls}" style="left:${leftPct}%;width:${widthPct}%" title="${esc(e.start)}–${esc(e.end)} (${esc(e.mode)})"><span>${esc(lbl)}</span></div>`;
          })
          .join("");
        const summaryTxt = entries.length
          ? entries.map((e) => `${e.start}–${e.end}${kind === "heating" ? (e.mode === "comfort" ? " K" : " N") : ""}`).join(" · ")
          : kind === "heating"
            ? "Durchgehend Reduziert"
            : "Keine Freigabe (Aus)";

        const editorHtml = isEditing
          ? `<div class="ep-sched-day-editor">
              <div class="ep-sched-slots">
                ${
                  entries.length
                    ? entries
                        .map(
                          (slot, sIdx) => `
                          <div class="ep-sched-slot-row">
                            <select data-ep-slot-day="${dayKey}" data-ep-slot-idx="${sIdx}" data-ep-slot-field="start" ${ro ? "disabled" : ""}>
                              ${renderTimeSelectOptions(slot.start, { allow24: false, stepMin: 10 })}
                            </select>
                            <span>bis</span>
                            <select data-ep-slot-day="${dayKey}" data-ep-slot-idx="${sIdx}" data-ep-slot-field="end" ${ro ? "disabled" : ""}>
                              ${renderTimeSelectOptions(slot.end, { allow24: true, stepMin: 10 })}
                            </select>
                            ${
                              kind === "heating"
                                ? `<select data-ep-slot-day="${dayKey}" data-ep-slot-idx="${sIdx}" data-ep-slot-field="mode" ${ro ? "disabled" : ""}>
                                    <option value="normal" ${slot.mode === "normal" ? "selected" : ""}>Normal (${normTemp} °C)</option>
                                    <option value="comfort" ${slot.mode === "comfort" ? "selected" : ""}>Komfort (${comfTemp} °C)</option>
                                  </select>`
                                : `<span class="ep-slot-mode-tag">Freigabe (${wwTarget} °C)</span>`
                            }
                            ${
                              !ro
                                ? `<button type="button" class="caretaker-mini-btn is-danger" data-ep-slot-del="${dayKey}:${sIdx}" title="Fenster entfernen">✕</button>`
                                : ""
                            }
                          </div>`
                        )
                        .join("")
                    : `<p class="ep-muted-note">Für ${esc(dayShort)} sind keine Zeitfenster aktiv.</p>`
                }
              </div>

              ${
                !ro
                  ? `<div class="ep-sched-copy-bar">
                      ${
                        entries.length < 4
                          ? `<button type="button" class="caretaker-mini-btn" data-ep-slot-add="${dayKey}">+ Zeitfenster (${entries.length}/4)</button>`
                          : ""
                      }
                      <span class="ep-copy-lbl">Tag kopieren nach:</span>
                      <button type="button" class="caretaker-mini-btn" data-ep-copy-preset="workdays:${dayKey}">Mo–Fr</button>
                      <button type="button" class="caretaker-mini-btn" data-ep-copy-preset="weekend:${dayKey}">Sa–So</button>
                      <button type="button" class="caretaker-mini-btn" data-ep-copy-preset="all:${dayKey}">Alle Tage</button>
                    </div>
                    <div class="ep-sched-copy-days">
                      ${daysMeta
                        .filter(([dk]) => dk !== dayKey)
                        .map(
                          ([dk, dl]) => `
                          <label class="ep-copy-chk">
                            <input type="checkbox" data-ep-copy-target="${dk}" ${ep.schedCopyTargets[dk] ? "checked" : ""}>
                            <span>${dl}</span>
                          </label>`
                        )
                        .join("")}
                      <button type="button" class="caretaker-mini-btn" data-ep-action="apply-copy-days" data-ep-copy-src="${dayKey}">📋 Auf Auswahl kopieren</button>
                    </div>`
                  : ""
              }
            </div>`
          : "";

        return `
          <div class="ep-tl-row-wrap ${isEditing ? "is-open" : ""}">
            <button type="button" class="ep-tl-row" data-ep-sched-day="${dayKey}" title="Tippen zum Bearbeiten (${esc(dayShort)})">
              <span class="ep-tl-day">${dayShort}</span>
              <span class="ep-tl-track">
                ${segmentsHtml}
              </span>
              <span class="ep-tl-meta">${isEditing ? "▲" : "✎"}</span>
            </button>
            <div class="ep-tl-summary">${esc(summaryTxt)}</div>
            ${editorHtml}
          </div>
        `;
      })
      .join("");

    const syncKey = kind === "heating" ? "heating_schedule" : "dhw_schedule";
    const isDirty = Boolean(ep.schedDirty[kind]);
    const anyDirty = Boolean(ep.schedDirty.heating || ep.schedDirty.dhw || ep.hygieneDirty);
    const resetConfirmActive = ep.schedConfirmReset === kind;
    const isOpen = Boolean(ep.schedOpen);
    const summaryText = `Heizung ${redTemp}/${normTemp}/${comfTemp} °C · WW ${wwTarget} °C · Hysterese ${fmtNum(hysOn, 0)} K`;

    return `
      <div class="detail-section ep-card ep-sched-card ${isOpen ? "is-open" : "is-collapsed"}">
        <div class="detail-section-head ep-sched-head">
          <button type="button" class="ep-sched-toggle" data-ep-action="toggle-schedules" aria-expanded="${isOpen ? "true" : "false"}">
            <span class="ep-sched-chev">${isOpen ? "▾" : "▸"}</span>
            <span class="ep-sched-title-wrap">
              <span class="detail-section-title">🗓️ Wochen-Zeitprogramme (Heizung &amp; Warmwasser)</span>
              ${!isOpen ? `<span class="ep-sched-summary">${esc(summaryText)}</span>` : ""}
            </span>
          </button>
          <div class="ep-head-badges">
            ${renderSyncBadge(pend, "heating_schedule", "dhw_schedule")}
            ${anyDirty ? `<span class="caretaker-pill is-warn">Ungespeichert</span>` : ""}
            ${isOpen ? `<button type="button" class="caretaker-mini-btn" data-ep-action="refresh-schedules" title="Zeitprogramme neu laden">↻</button>` : ""}
          </div>
        </div>

        ${
          isOpen
            ? `
        <div class="ep-toolbar" style="margin-bottom:10px">
          <div class="ep-seg" role="tablist" aria-label="Zeitprogramm Typ">
            <button type="button" class="ep-seg-btn ${kind === "heating" ? "is-active" : ""}" data-ep-sched-tab="heating">🔥 Zeitprogramm Heizung</button>
            <button type="button" class="ep-seg-btn ${kind === "dhw" ? "is-active" : ""}" data-ep-sched-tab="dhw">🚿 Warmwasser &amp; Hygiene</button>
          </div>
          <span class="ep-muted-note" style="margin:0">${isCloud ? "☁️ ViCare IoT v2 (Sync 60–90 s optimistisch)" : "🔌 Lokal CAN (open3e Echtzeit)"}</span>
        </div>

        ${topSettingsHtml}

        <div class="ep-tl-axis">
          <span class="ep-tl-day"></span>
          <div class="ep-tl-ticks"><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>24:00</span></div>
          <span class="ep-tl-meta"></span>
        </div>

        <div class="ep-tl-list">
          ${timelineRowsHtml}
        </div>

        <div class="ep-legend" style="margin-top:8px">
          ${
            kind === "heating"
              ? `<span><i style="background:rgba(148,163,184,0.35)"></i>Reduziert (${redTemp} °C)</span>
                 <span><i style="background:#38bdf8"></i>Normal (${normTemp} °C)</span>
                 <span><i style="background:#f97316"></i>Komfort (${comfTemp} °C)</span>`
              : `<span><i style="background:rgba(148,163,184,0.35)"></i>Aus / Absenkung</span>
                 <span><i style="background:#06b6d4"></i>Warmwasser-Freigabe (${wwTarget} °C)</span>`
          }
          <span class="ep-legend-hint">· Wochentag antippen zum Bearbeiten</span>
        </div>

        ${
          !ro
            ? `<div class="ep-sched-actions">
                <button type="button" class="detail-pill ${isDirty ? "active" : ""}" data-ep-action="save-schedule" data-ep-sched-kind="${kind}" ${ep.schedBusy ? "disabled" : ""}>
                  ${ep.schedBusy ? "⏳ Sende…" : `💾 Zeitprogramm ${kind === "heating" ? "Heizung" : "Warmwasser"} speichern`}
                </button>
                ${
                  kind === "dhw"
                    ? `<button type="button" class="caretaker-mini-btn" data-ep-action="copy-heat-to-dhw" ${ep.schedBusy ? "disabled" : ""} title="Heizkreis-Schaltzeiten automatisch als Warmwasser-Freigabe übernehmen">🔗 Zeitprogramm für Heizkreis übernehmen</button>`
                    : ""
                }
                ${
                  resetConfirmActive
                    ? `<button type="button" class="detail-pill danger" data-ep-action="confirm-reset-schedule" data-ep-sched-kind="${kind}" ${ep.schedBusy ? "disabled" : ""}>✅ Wirklich auf Werk zurücksetzen?</button>
                       <button type="button" class="caretaker-mini-btn" data-ep-action="cancel-reset-schedule">Abbrechen</button>`
                    : `<button type="button" class="caretaker-mini-btn is-danger" data-ep-action="ask-reset-schedule" data-ep-sched-kind="${kind}" ${ep.schedBusy ? "disabled" : ""}>↺ Zurücksetzen</button>`
                }
              </div>`
            : ""
        }`
            : ""
        }
      </div>
    `;
  }

  function renderDhwAutomationCard() {
    const ro = isFamilyMode();
    const d = ep.dhwAutoData;
    const cfg = ep.dhwAutoDraft || (d && d.config) || defaultDhwAutoDraft();
    const ev = (d && d.evaluation) || {};
    const sens = (d && d.sensors) || {};
    const guard = (d && d.heizstab_guard) || {};
    const mode = ev.mode || (cfg.enabled ? "base" : "disabled");
    const modeCls =
      mode === "heizstab_lockout" || mode === "blocked_mode"
        ? "is-danger"
        : mode === "paused_notstrom" || mode === "disabled"
          ? "is-warn"
          : mode === "pv_boost" || mode === "midday_charge"
            ? "is-ok"
            : "is-info";
    const disAttr = ro || ep.dhwAutoBusy ? "disabled" : "";
    const guardBadge = guard.lockout
      ? `<span class="ep-dhw-pill is-danger">⚠️ ${esc(guard.status_label || "Heizstab-Sperre")}</span>`
      : `<span class="ep-dhw-pill is-ok">🛡️ ${esc(guard.status_label || "Heizstab aus")}</span>`;

    const dhwSummary = `${cfg.enabled ? "Aktiv" : "Aus"} · ${ev.mode_label || "Basisbetrieb"} · Basis ${cfg.base_temp_c} °C${sens.ww_temp_c != null ? ` (Ist ${Number(sens.ww_temp_c).toFixed(1)} °C)` : ""}`;
    return renderCardShell("vitocal_dhw_auto", {
      title: "☀️ Smarte Warmwasser-Automatik (600-l-Puffer &amp; PV)",
      summary: dhwSummary,
      headerRight: `<div class="ep-dhw-pills"><span class="ep-dhw-pill ${modeCls}">${esc(ev.mode_label || "Basisbetrieb")}</span>${guardBadge}</div>`,
      extraClass: "ep-dhw-auto-card",
      body: `

        <div class="ep-dhw-telemetry">
          <div class="ep-dhw-tel-item"><span>Puffer oben</span><strong>${sens.ww_temp_c != null ? `${Number(sens.ww_temp_c).toFixed(1)} °C` : "–"}</strong></div>
          <div class="ep-dhw-tel-item"><span>Ziel (Eco)</span><strong>${sens.ww_target_c != null ? `${Math.round(Number(sens.ww_target_c))} °C` : `${cfg.base_temp_c} °C`}</strong></div>
          <div class="ep-dhw-tel-item"><span>BYD SoC</span><strong>${sens.byd_soc_pct != null ? `${Math.round(Number(sens.byd_soc_pct))} %` : "–"}</strong></div>
          <div class="ep-dhw-tel-item"><span>PV Leistung</span><strong>${sens.pv_power_w != null ? `${Math.round(Number(sens.pv_power_w))} W` : "–"}</strong></div>
          <div class="ep-dhw-tel-item"><span>Außen</span><strong>${sens.outdoor_temp_c != null ? `${Number(sens.outdoor_temp_c).toFixed(1)} °C` : "–"}</strong></div>
        </div>

        <div class="ep-dhw-reason">${esc(ev.reason || "Bereit – überwacht PV-Überschuss, Mittagsladung & Heizstab.")}</div>

        ${
          guard.lockout && !ro
            ? `<div class="ep-dhw-lockout-bar">
                 <span>⚠️ ${esc(guard.lockout_reason || "Heizstab wurde während eines Laufs aktiv.")}</span>
                 <button type="button" class="detail-pill danger" data-ep-action="reset-heizstab-lockout" ${ep.dhwAutoBusy ? "disabled" : ""}>↺ Schutzsperre aufheben</button>
               </div>`
            : ""
        }

        <div class="ep-dhw-form">
          <label class="ep-dhw-chk">
            <input type="checkbox" data-ep-dhw-field="enabled" ${cfg.enabled ? "checked" : ""} ${disAttr} />
            <span>Automatik aktiv</span>
          </label>
          <label class="ep-dhw-fld">
            <span>Basis-Ziel (°C)</span>
            <input type="number" min="42" max="52" step="1" data-ep-dhw-field="base_temp_c" value="${Number(cfg.base_temp_c)}" ${disAttr} />
          </label>
          <label class="ep-dhw-chk">
            <input type="checkbox" data-ep-dhw-field="pv_boost_enabled" ${cfg.pv_boost_enabled ? "checked" : ""} ${disAttr} />
            <span>☀️ PV-Boost aktiv</span>
          </label>
          <label class="ep-dhw-fld">
            <span>PV-Ziel (°C, Kalkschutz ≤55)</span>
            <input type="number" min="50" max="55" step="1" data-ep-dhw-field="pv_boost_temp_c" value="${Number(cfg.pv_boost_temp_c)}" ${disAttr} />
          </label>
          <label class="ep-dhw-fld">
            <span>BYD Ein / Aus (%)</span>
            <div class="ep-dhw-pair">
              <input type="number" min="60" max="98" step="1" data-ep-dhw-field="pv_soc_on_pct" value="${Number(cfg.pv_soc_on_pct)}" ${disAttr} />
              <span>/</span>
              <input type="number" min="50" max="95" step="1" data-ep-dhw-field="pv_soc_off_pct" value="${Number(cfg.pv_soc_off_pct)}" ${disAttr} />
            </div>
          </label>
          <label class="ep-dhw-fld">
            <span>PV Min (W)</span>
            <input type="number" min="400" max="6000" step="100" data-ep-dhw-field="pv_power_min_w" value="${Number(cfg.pv_power_min_w)}" ${disAttr} />
          </label>
          <label class="ep-dhw-chk">
            <input type="checkbox" data-ep-dhw-field="midday_charge_enabled" ${cfg.midday_charge_enabled ? "checked" : ""} ${disAttr} />
            <span>🌤️ Mittags-Hauptladung</span>
          </label>
          <label class="ep-dhw-fld">
            <span>Mittagsfenster</span>
            <div class="ep-dhw-pair">
              <input type="time" data-ep-dhw-field="midday_start" value="${esc(cfg.midday_start || "13:00")}" ${disAttr} />
              <span>–</span>
              <input type="time" data-ep-dhw-field="midday_end" value="${esc(cfg.midday_end || "15:30")}" ${disAttr} />
            </div>
          </label>
          <label class="ep-dhw-fld">
            <span>Auslösen unter (°C)</span>
            <input type="number" min="42" max="48.5" step="0.5" data-ep-dhw-field="midday_trigger_below_c" value="${Number(cfg.midday_trigger_below_c)}" ${disAttr} />
          </label>
          <label class="ep-dhw-chk">
            <input type="checkbox" data-ep-dhw-field="heizstab_guard_enabled" ${cfg.heizstab_guard_enabled !== false ? "checked" : ""} ${disAttr} />
            <span>🛡️ Heizstab-Wächter</span>
          </label>
          <label class="ep-dhw-chk">
            <input type="checkbox" data-ep-dhw-field="notify_enabled" ${cfg.notify_enabled ? "checked" : ""} ${disAttr} />
            <span>📱 Handy-Push</span>
          </label>
        </div>

        ${
          !ro
            ? `<div class="ep-dhw-actions">
                 <button type="button" class="detail-pill ${ep.dhwAutoDirty ? "active" : ""}" data-ep-action="save-dhw-auto" ${ep.dhwAutoBusy ? "disabled" : ""}>
                   ${ep.dhwAutoBusy ? "⏳ Speichere…" : `💾 Automatik speichern${ep.dhwAutoDirty ? " *" : ""}`}
                 </button>
                 <button type="button" class="caretaker-mini-btn" data-ep-action="eval-dhw-auto" ${ep.dhwAutoBusy ? "disabled" : ""}>⚡ Jetzt prüfen</button>
               </div>`
            : `<div class="ep-dhw-readonly-hint">Änderungen im Bearbeitungsmodus möglich.</div>`
        }
      `,
    });
  }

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

    let standardChartHtml = "";
    if (ep.vitocalRange === "day") {
      standardChartHtml = renderVitocalDayCurveSvg(hist.points || []);
    } else if (ep.vitocalRange === "month") {
      standardChartHtml = renderVitocalBarChartSvg(hist.days || [], (d) => String(d.date || "").slice(8, 10));
    } else if (ep.vitocalRange === "year") {
      const mShort = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
      standardChartHtml = renderVitocalBarChartSvg(
        hist.months || [],
        (m) => mShort[Math.max(0, Math.min(11, Number(String(m.ym || "01").slice(5, 7)) - 1))]
      );
    } else {
      standardChartHtml = renderVitocalBarChartSvg(hist.years || [], (y) => String(y.year || ""));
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
    const normTemp = typeof lv.normal_temp_c === "number" ? Math.round(lv.normal_temp_c) : 20;
    const wwTarget = typeof lv.ww_target_c === "number" ? Math.round(lv.ww_target_c) : 48;
    const pend = lv.pending_sync || {};
    const hasPendingSync = Object.keys(pend).length > 0 && prov.mode !== "open3e_mqtt";

    const vcLiveSummary = `${lv.compressor_on ? "● Läuft" : "Standby"} · Puffer ${fmtTemp(lv.buffer_c)} · WW ${fmtTemp(lv.ww_temp_c)} · COP ${fmtNum(lv.cop_live ?? lv.cop_day, 2)}`;
    const vcCtrlSummary = `${modeLabels[lv.operating_mode] || lv.operating_mode || "—"} · Heizkreis ${normTemp} °C · WW ${wwTarget} °C (${wwModeLabels[lv.ww_mode] || lv.ww_mode || "Eco"})`;
    const vcPeriodLbl = ep.vitocalView === "report"
      ? "Erweiterte Berichte"
      : ep.vitocalRange === "total"
        ? "Gesamt"
        : formatPeriodLabel(ep.vitocalDate, ep.vitocalRange);
    const vcHistSummary = ep.vitocalView === "report"
      ? "Energie vs. Außentemperatur (ab 21.09.2023)"
      : `Strom ${fmtKwh(sum.elec_total_kwh, 1)} · Wärme ${fmtKwh(sum.heat_total_kwh, 1)} · COP ${fmtNum(sum.cop ?? sum.jaz, 2)}`;

    return `
      ${renderTabCollapseBar("vitocal")}

      ${renderCardShell("vitocal_live", {
        title: "🔥 Vitocal 250-A Live-Status &amp; Kältekreis",
        summary: vcLiveSummary,
        headerRight: `<div class="ep-head-badges">
            <span class="caretaker-pill ${prov.mode === "open3e_mqtt" ? "is-ok" : "is-info"}">${prov.mode === "open3e_mqtt" ? "🔌 Lokal CAN (open3e)" : "☁️ ViCare Cloud"}</span>
            ${
              !ro
                ? `<button type="button" class="caretaker-mini-btn" data-ep-action="toggle-provider" title="Datenquelle (ViCare Cloud vs. open3e CAN-Bus)">⚙️ Quelle</button>`
                : ""
            }
          </div>`,
        body: `
        ${providerSwitchHtml}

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
      `,
      })}

      ${renderCardShell("vitocal_controls", {
        title: "🎛️ Schnellsteuerung Vitocal 250-A",
        summary: vcCtrlSummary,
        headerRight: `<div class="ep-head-badges">
            ${hasPendingSync ? `<span class="ep-sync-badge">⏳ Cloud-Sync läuft…</span>` : ""}
            ${ro ? `<span class="caretaker-pill is-neutral">🔒 Familienansicht (nur Lesen)</span>` : ""}
          </div>`,
        body: `
        <div class="ep-ctrl-row">
          <div class="ep-ctrl-head-row">
            <span class="ep-ctrl-lbl">Betriebsmodus</span>
            ${renderSyncBadge(pend, "operating_mode")}
          </div>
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
            <div class="ep-ctrl-head-row">
              <span class="ep-ctrl-lbl">Heizkreis-Soll (Normal)</span>
              ${renderSyncBadge(pend, "normal_temp_c")}
            </div>
            <div class="temp-stepper">
              <button type="button" class="temp-step-btn" data-ep-vc-act="normal_temp" data-ep-vc-val="${Math.max(14, normTemp - 1)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>−</button>
              <div class="temp-step-center">
                <div class="temp-step-target">${normTemp} °C</div>
                <div class="temp-step-current">Komfort ${fmtTemp(lv.comfort_temp_c)} · Red. ${fmtTemp(lv.reduced_temp_c)}</div>
              </div>
              <button type="button" class="temp-step-btn" data-ep-vc-act="normal_temp" data-ep-vc-val="${Math.min(26, normTemp + 1)}" ${ro || ep.ctrlBusy ? "disabled" : ""}>+</button>
            </div>
          </div>

          <div class="ep-stepper-card">
            <div class="ep-ctrl-head-row">
              <span class="ep-ctrl-lbl">Warmwasser-Soll</span>
              ${renderSyncBadge(pend, "ww_target_c")}
            </div>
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
          <div class="ep-ctrl-head-row">
            <span class="ep-ctrl-lbl">Warmwasser-Betriebsart &amp; Einmalladung</span>
            ${renderSyncBadge(pend, "ww_mode", "ww_boost_active")}
          </div>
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
      `,
      })}

      ${renderDhwAutomationCard()}
      ${renderVitocalSchedulesCard(lv, prov)}

      ${renderCardShell("vitocal_history", {
        title: `📈 Heizungs-Archiv &amp; Berichte (${esc(vcPeriodLbl)})`,
        summary: vcHistSummary,
        body: `
        <div class="ep-toolbar">
          <div class="ep-seg" role="tablist" aria-label="Analyse-Ansicht">
            <button type="button" class="ep-seg-btn ${ep.vitocalView === "standard" ? "is-active" : ""}" data-ep-vc-view="standard">Standard</button>
            <button type="button" class="ep-seg-btn ${ep.vitocalView === "report" ? "is-active" : ""}" data-ep-vc-view="report">📊 Erweiterte Berichte</button>
          </div>
          ${
            ep.vitocalView === "standard"
              ? `<div class="ep-seg" role="tablist" aria-label="Zeitraum Vitocal">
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
                </div>`
              : `<span class="ep-period-lbl">Energie vs. Außentemperatur</span>`
          }
        </div>

        ${
          ep.vitocalView === "report"
            ? renderVitocalReportPanel()
            : `
              <div class="ep-date-nav" style="margin-bottom:8px">
                ${
                  ep.vitocalRange !== "total"
                    ? `<button type="button" class="caretaker-mini-btn" data-ep-vc-step="-1" title="Zurück" ${canStepPeriod("vitocal", ep.vitocalDate, ep.vitocalRange, -1) ? "" : "disabled"}>◀</button>
                       <span class="ep-period-lbl">${esc(formatPeriodLabel(ep.vitocalDate, ep.vitocalRange))}</span>
                       <button type="button" class="caretaker-mini-btn" data-ep-vc-step="1" title="Vor" ${canStepPeriod("vitocal", ep.vitocalDate, ep.vitocalRange, 1) ? "" : "disabled"}>▶</button>`
                    : `<span class="ep-period-lbl">Gesamt-Archiv (ab 21.09.2023)</span>`
                }
              </div>
              <div class="ep-balance-grid">
                <div class="ep-bal-item"><span>Strom gesamt</span><strong class="is-info">${esc(fmtKwh(sum.elec_total_kwh, 1))}</strong></div>
                <div class="ep-bal-item"><span>Strom Heizen / WW</span><strong>${esc(fmtKwh(sum.elec_heating_kwh, 1))} / ${esc(fmtKwh(sum.elec_dhw_kwh, 1))}</strong></div>
                <div class="ep-bal-item"><span>Wärme erzeugt</span><strong class="is-pv">${esc(fmtKwh(sum.heat_total_kwh, 1))}</strong></div>
                <div class="ep-bal-item"><span>Arbeitszahl (COP / JAZ)</span><strong class="is-ok">${esc(fmtNum(sum.cop ?? sum.jaz, 2))}</strong></div>
              </div>
              ${standardChartHtml}
            `
        }
      `,
      })}

      ${renderSolarThermalCard(data.solar_thermal)}

      ${renderVitocalMixCard(data.energy_mix_scopes, data.energy_mix)}

      ${renderBackupCard("vitocal_backup")}
    `;
  }

  function buildFsChartHtml() {
    const dims = getFsSvgDims();
    const opts = {
      fullscreen: true,
      viewStart: ep.fsZoom.start,
      viewEnd: ep.fsZoom.end,
      width: dims.W,
      height: dims.H,
    };
    if (ep.fsSource === "solar") {
      const hist = (ep.solarData && ep.solarData.history) || {};
      if (ep.solarRange === "day") return renderSolarDayCurveSvg(hist.points || [], opts);
      if (ep.solarRange === "month") {
        return renderSolarBarChartSvg(
          hist.days || [],
          (d) => String(Number(String(d.date || "0").slice(8, 10)) || ""),
          "day",
          {
            ...opts,
            ym: hist.ym || String(ep.solarDate || "").slice(0, 7),
            daysInMonth: hist.days_in_month || 31,
            forecastBars: hist.forecast_bars || {},
          }
        );
      }
      if (ep.solarRange === "year") {
        const mShort = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
        return renderSolarBarChartSvg(hist.months || [], (m) => mShort[Math.max(0, Math.min(11, Number(String(m.ym || "01").slice(5, 7)) - 1))], "month", opts);
      }
      return renderSolarBarChartSvg(hist.years || [], (y) => String(y.year || ""), "year", opts);
    }
    if (ep.fsSource === "vitocal_std") {
      const hist = (ep.vitocalData && ep.vitocalData.history) || {};
      if (ep.vitocalRange === "day") return renderVitocalDayCurveSvg(hist.points || [], opts);
      if (ep.vitocalRange === "month") return renderVitocalBarChartSvg(hist.days || [], (d) => String(d.date || "").slice(8, 10), opts);
      if (ep.vitocalRange === "year") {
        const mShort = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
        return renderVitocalBarChartSvg(hist.months || [], (m) => mShort[Math.max(0, Math.min(11, Number(String(m.ym || "01").slice(5, 7)) - 1))], opts);
      }
      return renderVitocalBarChartSvg(hist.years || [], (y) => String(y.year || ""), opts);
    }
    if (ep.fsSource === "vitocal_report") {
      return ep.reportData ? renderVitocalReportChartSvg(ep.reportData, opts) : `<div class="ep-empty-chart">Lade Daten…</div>`;
    }
    return "";
  }

  function getFsWindowLabel() {
    const s = clamp01(ep.fsZoom.start);
    const e = clamp01(ep.fsZoom.end);
    const fmtHm = (mins) => {
      const clamped = Math.max(0, Math.min(1440, Math.round(mins)));
      const hh = Math.floor(clamped / 60);
      const mm = clamped % 60;
      return `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
    };
    if ((ep.fsSource === "solar" && ep.solarRange === "day") || (ep.fsSource === "vitocal_std" && ep.vitocalRange === "day")) {
      return `${fmtHm(s * 1440)} – ${fmtHm(e * 1440)} Uhr`;
    }
    let arr = [];
    if (ep.fsSource === "solar") {
      const hist = (ep.solarData && ep.solarData.history) || {};
      arr = (ep.solarRange === "month" ? hist.days : ep.solarRange === "year" ? hist.months : hist.years) || [];
    } else if (ep.fsSource === "vitocal_std") {
      const hist = (ep.vitocalData && ep.vitocalData.history) || {};
      arr = (ep.vitocalRange === "month" ? hist.days : ep.vitocalRange === "year" ? hist.months : hist.years) || [];
    } else if (ep.fsSource === "vitocal_report") {
      arr = (ep.reportData && ep.reportData.items) || [];
    }
    if (!arr.length) return "";
    const i0 = Math.max(0, Math.min(arr.length - 1, Math.floor(s * arr.length)));
    const i1 = Math.max(i0, Math.min(arr.length - 1, Math.ceil(e * arr.length) - 1));
    const lblOf = (it) => String((it && (it.label || it.date || it.ym || it.year || it.key)) || "");
    const a = lblOf(arr[i0]);
    const b = lblOf(arr[i1]);
    return a === b ? a : `${a} – ${b}`;
  }

  function ensureFsOverlay() {
    if (ep.fsEl) return ep.fsEl;
    const el = document.createElement("div");
    el.id = "ep-fs-overlay";
    el.className = "ep-fs-overlay";
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-modal", "true");
    el.setAttribute("aria-label", "Diagramm Vollbild & Zoom");
    el.innerHTML = `
      <div class="ep-fs-header" data-ep-fs-header></div>
      <div class="ep-fs-stage-wrap">
        <div class="ep-fs-pan-pill">↔ Ziehen zum Scrollen</div>
        <div class="ep-fs-stage" data-ep-fs-stage></div>
      </div>
      <div class="ep-fs-footer">
        <div class="ep-fs-scrollbar" data-ep-fs-scrollbar>
          <div class="ep-fs-track" data-ep-fs-track>
            <div class="ep-fs-thumb" data-ep-fs-thumb></div>
          </div>
        </div>
        <div class="ep-fs-footer-meta">
          <span class="ep-fs-win-lbl" data-ep-fs-win-lbl></span>
          <span class="ep-fs-hint">Touch: 2-Finger-Zoom · Lang drücken + Ziehen · Doppeltipp zurück &nbsp;|&nbsp; Maus: Rad-Zoom · Ziehen · Doppelklick zurück</span>
        </div>
      </div>
    `;
    document.body.appendChild(el);
    ep.fsEl = el;

    const stageEl = el.querySelector("[data-ep-fs-stage]");
    wireFsStageInteractions(stageEl);

    // Wire draggable mini time scrollbar
    const trackEl = el.querySelector("[data-ep-fs-track]");
    let sbDragging = false;
    let sbMode = "thumb";
    let sbStartX = 0;
    let sbStartVal = 0;

    trackEl.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      const rect = trackEl.getBoundingClientRect();
      if (!rect.width) return;
      const span = Math.max(getActiveFsMinSpan(), ep.fsZoom.end - ep.fsZoom.start);
      sbDragging = true;
      sbStartX = ev.clientX;
      if (ev.target && ev.target.closest("[data-ep-fs-thumb]")) {
        sbMode = "thumb";
        sbStartVal = ep.fsZoom.start;
      } else {
        sbMode = "track";
        const clickFrac = clamp01((ev.clientX - rect.left) / rect.width);
        const nextStart = Math.max(0, Math.min(1 - span, clickFrac - span / 2));
        ep.fsZoom = clampZoom(nextStart, nextStart + span, getActiveFsMinSpan());
        sbStartVal = ep.fsZoom.start;
        renderFullscreenChartOnly();
      }
      try {
        trackEl.setPointerCapture(ev.pointerId);
      } catch {
        // ignore
      }
    });

    trackEl.addEventListener("pointermove", (ev) => {
      if (!sbDragging) return;
      const rect = trackEl.getBoundingClientRect();
      if (!rect.width) return;
      const minSpan = getActiveFsMinSpan();
      const span = Math.max(minSpan, ep.fsZoom.end - ep.fsZoom.start);
      const dxFrac = (ev.clientX - sbStartX) / rect.width;
      const nextStart = sbMode === "thumb" ? sbStartVal + dxFrac : clamp01((ev.clientX - rect.left) / rect.width) - span / 2;
      ep.fsZoom = clampZoom(Math.max(0, Math.min(1 - span, nextStart)), Math.max(0, Math.min(1 - span, nextStart)) + span, minSpan);
      renderFullscreenChartOnly();
    });

    const endSb = () => {
      sbDragging = false;
    };
    trackEl.addEventListener("pointerup", endSb);
    trackEl.addEventListener("pointercancel", endSb);

    // Header button clicks inside overlay
    el.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-ep-fs-act]");
      if (!btn) return;
      const act = btn.dataset.epFsAct;
      if (act === "close") {
        closeFullscreen();
      } else if (act === "step-prev") {
        stepFullscreenPeriod(-1, false);
      } else if (act === "step-next") {
        stepFullscreenPeriod(1, false);
      } else if (act === "zoom-in") {
        applyZoomAround(1.4, 0.5, getActiveFsMinSpan());
      } else if (act === "zoom-out") {
        applyZoomAround(1 / 1.4, 0.5, getActiveFsMinSpan());
      } else if (act === "zoom-reset") {
        ep.fsZoom = { start: 0, end: 1 };
        renderFullscreenChartOnly();
      } else if (act === "solar-persp") {
        ep.solarPerspective = btn.dataset.epVal || "production";
        render();
      } else if (act === "report-metric") {
        ep.reportMetric = btn.dataset.epVal === "heat" ? "heat" : "elec";
        loadVitocalReport(false);
      } else if (act === "report-gran") {
        ep.reportGranularity = btn.dataset.epVal || "month";
        ep.fsZoom = { start: 0, end: 1 };
        loadVitocalReport(false);
      }
    });

    return el;
  }

  function renderFsHeaderHtml() {
    let title = "Diagramm";
    let periodLabel = "";
    let canStep = true;
    let switchesHtml = "";

    if (ep.fsSource === "solar") {
      title = "☀️ Solar.web";
      canStep = ep.solarRange !== "total";
      periodLabel = formatPeriodLabel(ep.solarDate, ep.solarRange);
      const fsPersps =
        ep.solarRange === "day"
          ? [
              ["production", "Produktion"],
              ["consumption", "Verbrauch"],
              ["consumers", "Verbraucher"],
            ]
          : [
              ["production", "Produktion"],
              ["consumption", "Verbrauch"],
              ["consumers", "Verbraucher"],
              ["profitability", "Ertrag"],
              ["costs", "Kosten"],
            ];
      switchesHtml = `
        <div class="ep-fs-switches">
          ${fsPersps
            .map(([k, l]) => `<button type="button" class="ep-fs-chip ${ep.solarPerspective === k ? "is-active" : ""}" data-ep-fs-act="solar-persp" data-ep-val="${k}">${l}</button>`)
            .join("")}
        </div>
      `;
    } else if (ep.fsSource === "vitocal_std") {
      title = "🔥 Vitocal 250-A";
      canStep = ep.vitocalRange !== "total";
      periodLabel = formatPeriodLabel(ep.vitocalDate, ep.vitocalRange);
    } else if (ep.fsSource === "vitocal_report") {
      title = "🔥 Erweiterte Berichte";
      canStep = true;
      periodLabel = `${ep.reportFrom} – ${ep.reportTo}`;
      switchesHtml = `
        <div class="ep-fs-switches">
          <button type="button" class="ep-fs-chip ${ep.reportMetric === "elec" ? "is-active" : ""}" data-ep-fs-act="report-metric" data-ep-val="elec">⚡ Strom</button>
          <button type="button" class="ep-fs-chip ${ep.reportMetric === "heat" ? "is-active" : ""}" data-ep-fs-act="report-metric" data-ep-val="heat">🔥 Wärme</button>
          ${[
            ["hour", "Std"],
            ["day", "Tag"],
            ["week", "Wo"],
            ["month", "Mon"],
            ["year", "Jahr"],
          ]
            .map(([g, l]) => `<button type="button" class="ep-fs-chip ${ep.reportGranularity === g ? "is-active" : ""}" data-ep-fs-act="report-gran" data-ep-val="${g}">${l}</button>`)
            .join("")}
        </div>
      `;
    }

    const span = Math.max(getActiveFsMinSpan(), ep.fsZoom.end - ep.fsZoom.start);
    const zoomStr = `${(1 / span).toFixed(1).replace(".", ",")}×`;
    const today = isoToday();
    let canPrevFs = false;
    let canNextFs = false;
    if (canStep) {
      if (ep.fsSource === "solar") {
        canPrevFs = canStepPeriod("solar", ep.solarDate, ep.solarRange, -1);
        canNextFs = canStepPeriod("solar", ep.solarDate, ep.solarRange, 1);
      } else if (ep.fsSource === "vitocal_std") {
        canPrevFs = canStepPeriod("vitocal", ep.vitocalDate, ep.vitocalRange, -1);
        canNextFs = canStepPeriod("vitocal", ep.vitocalDate, ep.vitocalRange, 1);
      } else if (ep.fsSource === "vitocal_report") {
        canPrevFs = ep.reportFrom > "2023-09-21";
        canNextFs = ep.reportTo < today;
      }
    }

    return `
      <div class="ep-fs-head-left">
        <span class="ep-fs-title">${title}</span>
        <div class="ep-fs-nav">
          ${canStep ? `<button type="button" class="ep-fs-icon-btn" data-ep-fs-act="step-prev" title="Vorheriger Zeitraum" ${canPrevFs ? "" : "disabled"}>◀</button>` : ""}
          <span class="ep-fs-period">${esc(periodLabel)}</span>
          ${canStep ? `<button type="button" class="ep-fs-icon-btn" data-ep-fs-act="step-next" title="Nächster Zeitraum" ${canNextFs ? "" : "disabled"}>▶</button>` : ""}
        </div>
      </div>
      ${switchesHtml}
      <div class="ep-fs-head-right">
        <div class="ep-fs-zoom-grp">
          <button type="button" class="ep-fs-icon-btn" data-ep-fs-act="zoom-out" title="Herauszoomen (-)" ${span >= 0.995 ? "disabled" : ""}>−</button>
          <span class="ep-fs-zoom-badge" data-ep-fs-zoom-lbl>${zoomStr}</span>
          <button type="button" class="ep-fs-icon-btn" data-ep-fs-act="zoom-in" title="Hineinzoomen (+)" ${span <= getActiveFsMinSpan() + 0.005 ? "disabled" : ""}>+</button>
          <button type="button" class="ep-fs-icon-btn" data-ep-fs-act="zoom-reset" title="Zoom zurücksetzen (0)" ${span >= 0.995 ? "disabled" : ""}>↺</button>
        </div>
        <button type="button" class="ep-fs-close-btn" data-ep-fs-act="close" title="Vollbild schließen (Esc)">×</button>
      </div>
    `;
  }

  function updateFsFooterAndZoomUi() {
    if (!ep.fsEl) return;
    const minSpan = getActiveFsMinSpan();
    const s = clamp01(ep.fsZoom.start);
    const e = clamp01(ep.fsZoom.end);
    const span = Math.max(minSpan, e - s);
    const zoomLbl = ep.fsEl.querySelector("[data-ep-fs-zoom-lbl]");
    if (zoomLbl) zoomLbl.textContent = `${(1 / span).toFixed(1).replace(".", ",")}×`;
    const winLbl = ep.fsEl.querySelector("[data-ep-fs-win-lbl]");
    if (winLbl) winLbl.textContent = getFsWindowLabel();
    const thumb = ep.fsEl.querySelector("[data-ep-fs-thumb]");
    if (thumb) {
      thumb.style.left = `${(s * 100).toFixed(2)}%`;
      thumb.style.width = `${Math.max(4, span * 100).toFixed(2)}%`;
      thumb.classList.toggle("is-full", span >= 0.995);
    }
    const btnOut = ep.fsEl.querySelector('[data-ep-fs-act="zoom-out"]');
    const btnIn = ep.fsEl.querySelector('[data-ep-fs-act="zoom-in"]');
    const btnRst = ep.fsEl.querySelector('[data-ep-fs-act="zoom-reset"]');
    if (btnOut) btnOut.disabled = span >= 0.995;
    if (btnRst) btnRst.disabled = span >= 0.995;
    if (btnIn) btnIn.disabled = span <= minSpan + 0.005;
  }

  function renderFullscreenChartOnly() {
    if (!ep.open || !ep.fsOpen) return;
    const el = ensureFsOverlay();
    clearFsChartRegistry();
    const stageEl = el.querySelector("[data-ep-fs-stage]");
    if (stageEl) {
      stageEl.innerHTML = buildFsChartHtml();
    }
    updateFsFooterAndZoomUi();
  }

  function renderFullscreenOverlay() {
    if (!ep.open || !ep.fsOpen) return;
    const el = ensureFsOverlay();
    const headEl = el.querySelector("[data-ep-fs-header]");
    if (headEl) headEl.innerHTML = renderFsHeaderHtml();
    renderFullscreenChartOnly();
  }

  function render() {
    if (!ep.open) return;
    ep.chartRegistry = {};
    ep.chartSeq = 0;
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
    wireChartScrubbers();
    if (ep.fsOpen) {
      renderFullscreenOverlay();
    }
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
    if (ev.key === "Escape") {
      if (ep.fsOpen) {
        closeFullscreen();
        return;
      }
      if (ep.open) closeEnergyPortal();
      return;
    }
    if (!ep.open || !ep.fsOpen) return;
    const tag = document.activeElement && document.activeElement.tagName;
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
    const span = Math.max(getActiveFsMinSpan(), ep.fsZoom.end - ep.fsZoom.start);
    if (ev.key === "ArrowLeft") {
      ev.preventDefault();
      if (span < 0.995) panZoomBy(-span * 0.22, 20);
      else stepFullscreenPeriod(-1, false);
    } else if (ev.key === "ArrowRight") {
      ev.preventDefault();
      if (span < 0.995) panZoomBy(span * 0.22, -20);
      else stepFullscreenPeriod(1, false);
    } else if (ev.key === "+" || ev.key === "=") {
      ev.preventDefault();
      applyZoomAround(1.3, 0.5, getActiveFsMinSpan());
    } else if (ev.key === "-" || ev.key === "_") {
      ev.preventDefault();
      applyZoomAround(1 / 1.3, 0.5, getActiveFsMinSpan());
    } else if (ev.key === "0") {
      ev.preventDefault();
      ep.fsZoom = { start: 0, end: 1 };
      renderFullscreenChartOnly();
    }
  });

  let fsResizeRaf = 0;
  window.addEventListener("resize", () => {
    if (!ep.open || !ep.fsOpen) return;
    if (fsResizeRaf) window.cancelAnimationFrame(fsResizeRaf);
    fsResizeRaf = window.requestAnimationFrame(() => {
      fsResizeRaf = 0;
      renderFullscreenChartOnly();
    });
  });

  elBody.addEventListener("click", async (ev) => {
    const fsOpenBtn = ev.target.closest("[data-ep-fs-open]");
    if (fsOpenBtn) {
      openFullscreen(fsOpenBtn.dataset.epFsOpen);
      return;
    }

    const tabBtn = ev.target.closest("[data-ep-tab]");
    if (tabBtn) {
      ep.tab = tabBtn.dataset.epTab === "vitocal" ? "vitocal" : "solar";
      render();
      refreshCurrentTab(false);
      return;
    }

    const kpiSlotBtn = ev.target.closest("[data-ep-kpi-slot]");
    if (kpiSlotBtn) {
      ep.kpiIdx = Math.max(0, Math.min(3, Number(kpiSlotBtn.dataset.epKpiSlot || 0)));
      ep.kpiHoldUntil = Date.now() + 20000;
      updateLiveKpiCarouselDom();
      return;
    }

    const kpiNextEl = ev.target.closest("[data-ep-kpi-next]");
    if (kpiNextEl) {
      ep.kpiIdx = (ep.kpiIdx + 1) % 4;
      ep.kpiHoldUntil = Date.now() + 20000;
      updateLiveKpiCarouselDom();
      return;
    }

    const kpiPauseBtn = ev.target.closest("[data-ep-kpi-pause]");
    if (kpiPauseBtn) {
      ep.kpiPaused = !ep.kpiPaused;
      if (!ep.kpiPaused) ep.kpiHoldUntil = 0;
      updateLiveKpiCarouselDom();
      return;
    }

    const sRange = ev.target.closest("[data-ep-solar-range]");
    if (sRange) {
      ep.solarRange = sRange.dataset.epSolarRange || "day";
      ep.solarDate = clampPeriodDate("solar", ep.solarDate, ep.solarRange);
      loadSolar(false);
      if (isCardOpen("solar_wb_hist", false)) loadWallboxHistory({ append: false });
      return;
    }

    const sPersp = ev.target.closest("[data-ep-solar-persp]");
    if (sPersp) {
      ep.solarPerspective = sPersp.dataset.epSolarPersp || "production";
      render();
      return;
    }

    const cardsAllBtn = ev.target.closest("[data-ep-cards-all]");
    if (cardsAllBtn) {
      const mode = cardsAllBtn.dataset.epCardsAll;
      const tab = cardsAllBtn.dataset.epCardsTab || ep.tab;
      const ids = tab === "solar" ? SOLAR_CARD_IDS : VITOCAL_CARD_IDS;
      const open = mode === "expand";
      ids.forEach((cid) => setCardOpen(cid, open));
      render();
      if (open && tab === "solar" && !ep.wbHistData) {
        loadWallboxHistory({ append: false });
      }
      return;
    }

    const cardToggle = ev.target.closest("[data-ep-card-toggle]");
    if (cardToggle && !ev.target.closest("button, a, input, select, label")) {
      const cid = cardToggle.dataset.epCardToggle;
      const defOpen = cardToggle.dataset.epCardDef !== "0";
      const nextOpen = !isCardOpen(cid, defOpen);
      setCardOpen(cid, nextOpen);
      render();
      if (cid === "solar_wb_hist" && nextOpen) {
        loadWallboxHistory({ append: false });
      }
      return;
    }

    const sStep = ev.target.closest("[data-ep-solar-step]");
    if (sStep) {
      const delta = Number(sStep.dataset.epSolarStep || 0);
      if (!canStepPeriod("solar", ep.solarDate, ep.solarRange, delta)) return;
      ep.solarDate = clampPeriodDate("solar", shiftDate(ep.solarDate, ep.solarRange, delta), ep.solarRange);
      loadSolar(false);
      if (isCardOpen("solar_wb_hist", false)) loadWallboxHistory({ append: false });
      return;
    }

    const sDrill = ev.target.closest("[data-ep-solar-drill-range]");
    if (sDrill) {
      ep.solarRange = sDrill.dataset.epSolarDrillRange || "day";
      ep.solarDate = clampPeriodDate("solar", sDrill.dataset.epSolarDrillDate || ep.solarDate, ep.solarRange);
      loadSolar(false);
      if (isCardOpen("solar_wb_hist", false)) loadWallboxHistory({ append: false });
      return;
    }

    const vView = ev.target.closest("[data-ep-vc-view]");
    if (vView) {
      ep.vitocalView = vView.dataset.epVcView === "report" ? "report" : "standard";
      render();
      if (ep.vitocalView === "report") {
        loadVitocalReport(false);
      }
      return;
    }

    const rPreset = ev.target.closest("[data-ep-report-preset]");
    if (rPreset) {
      const p = rPreset.dataset.epReportPreset;
      ep.reportTo = isoToday();
      if (p === "30d") {
        ep.reportFrom = isoDaysAgo(29);
        ep.reportGranularity = "day";
      } else if (p === "12m") {
        ep.reportFrom = isoDaysAgo(365);
        ep.reportGranularity = "month";
      } else if (p === "2026") {
        ep.reportFrom = "2026-01-01";
        ep.reportGranularity = "month";
      } else {
        ep.reportFrom = "2023-09-21";
        ep.reportGranularity = "month";
      }
      loadVitocalReport(false);
      return;
    }

    const rGran = ev.target.closest("[data-ep-report-gran]");
    if (rGran) {
      ep.reportGranularity = rGran.dataset.epReportGran || "month";
      loadVitocalReport(false);
      return;
    }

    const rMet = ev.target.closest("[data-ep-report-metric]");
    if (rMet) {
      ep.reportMetric = rMet.dataset.epReportMetric === "heat" ? "heat" : "elec";
      loadVitocalReport(false);
      return;
    }

    const dScope = ev.target.closest("[data-ep-detail-scope]");
    if (dScope) {
      ep.reportDetailScope = dScope.dataset.epDetailScope === "total" ? "total" : "view";
      render();
      return;
    }

    const dDim = ev.target.closest("[data-ep-detail-dim]");
    if (dDim) {
      ep.reportDetailDim = dDim.dataset.epDetailDim === "temp" ? "temp" : "energy";
      render();
      return;
    }

    const vRange = ev.target.closest("[data-ep-vc-range]");
    if (vRange) {
      ep.vitocalRange = vRange.dataset.epVcRange || "month";
      ep.vitocalMixScope = ep.vitocalRange;
      ep.vitocalDate = clampPeriodDate("vitocal", ep.vitocalDate, ep.vitocalRange);
      loadVitocal(false);
      return;
    }

    const vMixScope = ev.target.closest("[data-ep-vc-mix-scope]");
    if (vMixScope) {
      const sc = vMixScope.dataset.epVcMixScope || "month";
      ep.vitocalMixScope = sc;
      ep.vitocalRange = sc;
      ep.vitocalDate = clampPeriodDate("vitocal", ep.vitocalDate, ep.vitocalRange);
      loadVitocal(false);
      return;
    }

    const vStep = ev.target.closest("[data-ep-vc-step]");
    if (vStep) {
      const delta = Number(vStep.dataset.epVcStep || 0);
      if (!canStepPeriod("vitocal", ep.vitocalDate, ep.vitocalRange, delta)) return;
      ep.vitocalDate = clampPeriodDate("vitocal", shiftDate(ep.vitocalDate, ep.vitocalRange, delta), ep.vitocalRange);
      loadVitocal(false);
      return;
    }

    const evModeBtn = ev.target.closest("[data-ep-ev-mode]");
    if (evModeBtn) {
      const m = evModeBtn.dataset.epEvMode || "opportunity";
      ep.evCmpMode = m;
      if (ep.evCmpDraft) ep.evCmpDraft.cost_mode = m;
      render();
      if (!isFamilyMode() && ep.solarData && ep.solarData.ev_comparison && ep.solarData.ev_comparison.config) {
        const nextCfg = { ...ep.solarData.ev_comparison.config, cost_mode: m };
        fetch("./api/energy/ev-comparison", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(nextCfg),
        }).catch(() => {});
      }
      return;
    }

    const actionEl = ev.target.closest("[data-ep-action]");
    if (actionEl) {
      const act = actionEl.dataset.epAction;
      if (act === "toggle-ev-cmp") {
        ep.evCmpOpen = !ep.evCmpOpen;
        if (ep.evCmpOpen && ep.solarData && ep.solarData.ev_comparison && ep.solarData.ev_comparison.config) {
          ep.evCmpDraft = { ...ep.solarData.ev_comparison.config };
          if (ep.evCmpMode) ep.evCmpDraft.cost_mode = ep.evCmpMode;
        }
        render();
        return;
      }
      if (act === "save-ev-cmp") {
        if (isFamilyMode() || ep.evCmpBusy || !ep.evCmpDraft) return;
        ep.evCmpBusy = true;
        render();
        try {
          const payload = { ...ep.evCmpDraft, cost_mode: ep.evCmpMode || ep.evCmpDraft.cost_mode || "opportunity" };
          const resp = await fetch("./api/energy/ev-comparison", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.evCmpOpen = false;
          toast("BEV-Vergleichsparameter gespeichert & neu berechnet", "success");
          await loadSolar(false);
        } catch (err) {
          toast(`Speichern fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.evCmpBusy = false;
          render();
        }
        return;
      }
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
          import_eur_kwh: 0.244,
          export_eur_kwh: 0.1122,
          self_consumption_bonus_eur_kwh: 0.0,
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
      if (act === "toggle-backup-setup") {
        ep.backupSetupOpen = !ep.backupSetupOpen;
        render();
        return;
      }
      if (act === "toggle-schedules") {
        setCardOpen("vitocal_schedules", !isCardOpen("vitocal_schedules", false));
        render();
        return;
      }
      if (act === "toggle-wb-hist") {
        const nextOpen = !isCardOpen("solar_wb_hist", false);
        setCardOpen("solar_wb_hist", nextOpen);
        render();
        if (nextOpen) loadWallboxHistory({ append: false });
        return;
      }
      if (act === "wb-hist-more") {
        loadWallboxHistory({ append: true });
        return;
      }
      if (act === "wb-csv-trigger") {
        const inp = elBody.querySelector("[data-ep-wb-csv-input]");
        if (inp) inp.click();
        return;
      }
      if (act === "run-backup") {
        if (isFamilyMode()) {
          ep.backupFeedback = {
            kind: "info",
            text: "ℹ️ Im Familien-/Lesemodus können keine manuellen Backups gestartet werden.",
          };
          render();
          return;
        }
        if (ep.backupBusy) return;
        ep.backupBusy = true;
        ep.backupFeedback = {
          kind: "busy",
          text: "⏳ Erstelle komprimiertes Energie-Archiv & lade auf Google Drive hoch… (kann bei 5 Jahren Daten 5–15 Sek. dauern)",
        };
        render();
        try {
          const resp = await fetch("./api/energy/backup/run", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ upload_to_drive: true }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          if (data.backup) ep.backupData = data.backup;
          const nowTime = new Date().toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
          const sizeTxt = data.local && data.local.size_mb !== undefined ? `${fmtNum(data.local.size_mb, 2)} MB` : "";
          if (data.drive && data.drive.file_name) {
            const msg = `✅ Auf Google Drive gesichert: ${data.drive.file_name}${sizeTxt ? ` (${sizeTxt})` : ""} um ${nowTime} Uhr`;
            ep.backupFeedback = { kind: "ok", text: msg };
            toast(msg, "success");
          } else if (data.drive_pending_auth) {
            const msg = `⚠️ Lokales Archiv${sizeTxt ? ` (${sizeTxt})` : ""} um ${nowTime} Uhr erstellt — für automatischen Google-Drive-Upload bitte unter „⚙️ Drive-Sync einrichten“ einmalig verknüpfen.`;
            ep.backupFeedback = { kind: "info", text: msg };
            toast(msg, "info");
          } else {
            const msg = `✅ Lokale Sicherung${sizeTxt ? ` (${sizeTxt})` : ""} um ${nowTime} Uhr abgeschlossen.`;
            ep.backupFeedback = { kind: "ok", text: msg };
            toast(msg, "success");
          }
        } catch (err) {
          const msg = `❌ Backup fehlgeschlagen: ${err.message}`;
          ep.backupFeedback = { kind: "error", text: msg };
          toast(msg, "error");
        } finally {
          ep.backupBusy = false;
          await loadBackupStatus(false);
          render();
        }
        return;
      }
      if (act === "bk-auth-url") {
        try {
          const resp = await fetch("./api/energy/backup/auth", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              action: "auth_url",
              client_id: ep.backupAuthDraft.client_id,
              redirect_uri: ep.backupAuthDraft.redirect_uri,
            }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.backupAuthDraft.auth_url = data.auth_url || "";
          render();
          if (ep.backupAuthDraft.auth_url) {
            window.open(ep.backupAuthDraft.auth_url, "_blank", "noopener");
          }
        } catch (err) {
          toast(`Auth-URL fehlgeschlagen: ${err.message}`, "error");
        }
        return;
      }
      if (act === "bk-save-auth") {
        try {
          const useCode = Boolean(ep.backupAuthDraft.code && ep.backupAuthDraft.code.trim());
          const resp = await fetch("./api/energy/backup/auth", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              action: useCode ? "exchange_code" : "save",
              client_id: ep.backupAuthDraft.client_id,
              client_secret: ep.backupAuthDraft.client_secret,
              code: ep.backupAuthDraft.code,
              refresh_token: ep.backupAuthDraft.refresh_token,
              redirect_uri: ep.backupAuthDraft.redirect_uri,
              folder_id: ep.backupAuthDraft.folder_id || null,
            }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          if (data.backup) ep.backupData = data.backup;
          ep.backupSetupOpen = false;
          ep.backupAuthDraft.code = "";
          ep.backupAuthDraft.refresh_token = "";
          ep.backupAuthDraft.client_secret = "";
          toast("Google Drive Sync verknüpft!", "success");
          render();
        } catch (err) {
          toast(`Google Drive Verknüpfung fehlgeschlagen: ${err.message}`, "error");
        }
        return;
      }
      if (act === "bk-disconnect") {
        try {
          const resp = await fetch("./api/energy/backup/auth", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action: "disconnect" }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          if (data.backup) ep.backupData = data.backup;
          toast("Google Drive Sync getrennt", "info");
          render();
        } catch (err) {
          toast(`Trennen fehlgeschlagen: ${err.message}`, "error");
        }
        return;
      }
      if (act === "install-ha-addon") {
        try {
          toast("Installiere Home Assistant Google Drive Backup Add-on…", "info");
          const resp = await fetch("./api/energy/backup/install-ha-addon", { method: "POST" });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          if (data.backup) ep.backupData = data.backup;
          toast("HA Google Drive Backup Add-on installiert & gestartet", "success");
          render();
        } catch (err) {
          toast(`Add-on Installation fehlgeschlagen: ${err.message}`, "error");
        }
        return;
      }
      if (act === "refresh-schedules") {
        ep.schedDirty = { heating: false, dhw: false };
        ep.hygieneDirty = false;
        await loadVitocalSchedules(false);
        return;
      }
      if (act === "save-schedule") {
        if (isFamilyMode() || ep.schedBusy) return;
        const kind = actionEl.dataset.epSchedKind === "dhw" ? "dhw" : "heating";
        const draft = ep.schedDraft[kind];
        ep.schedBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/schedules", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ kind, action: "set", schedule: draft }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.schedData = data;
          ep.schedDirty[kind] = false;
          ep.schedDraft[kind] = cloneSched(kind === "heating" ? data.heating_schedule : data.dhw_schedule);
          ep.schedEditDay = null;
          toast(
            data.provider_mode === "open3e_mqtt"
              ? "Zeitprogramm lokal per CAN/MQTT gespeichert"
              : "Zeitprogramm an ViCare-Cloud gesendet (Sync läuft…)",
            "success"
          );
        } catch (err) {
          toast(`Zeitprogramm speichern fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.schedBusy = false;
          render();
        }
        return;
      }
      if (act === "save-dhw-auto") {
        if (isFamilyMode() || ep.dhwAutoBusy) return;
        const draft = ep.dhwAutoDraft || defaultDhwAutoDraft();
        ep.dhwAutoBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/dhw-auto", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(draft),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.dhwAutoData = data;
          ep.dhwAutoDirty = false;
          if (data.config) ep.dhwAutoDraft = { ...defaultDhwAutoDraft(), ...data.config };
          toast("Warmwasser-Automatik gespeichert", "success");
        } catch (err) {
          toast(`Speichern fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.dhwAutoBusy = false;
          render();
        }
        return;
      }
      if (act === "eval-dhw-auto") {
        if (isFamilyMode() || ep.dhwAutoBusy) return;
        ep.dhwAutoBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/dhw-auto/evaluate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ dry_run: false }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.dhwAutoData = data;
          toast(`Prüfung abgeschlossen: ${(data.evaluation && data.evaluation.mode_label) || "OK"}`, "success");
        } catch (err) {
          toast(`Prüfung fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.dhwAutoBusy = false;
          render();
        }
        return;
      }
      if (act === "reset-heizstab-lockout") {
        if (isFamilyMode() || ep.dhwAutoBusy) return;
        ep.dhwAutoBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/dhw-auto/evaluate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ dry_run: true, reset_heizstab_lockout: true }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.dhwAutoData = data;
          toast("Heizstab-Schutzsperre zurückgesetzt", "info");
        } catch (err) {
          toast(`Reset fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.dhwAutoBusy = false;
          render();
        }
        return;
      }
      if (act === "copy-heat-to-dhw") {
        if (isFamilyMode() || ep.schedBusy) return;
        ep.schedBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/schedules", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              kind: "dhw",
              action: "copy_from_heating",
              schedule: ep.schedDraft.heating || (ep.schedData && ep.schedData.heating_schedule) || null,
            }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.schedData = data;
          ep.schedDirty.dhw = false;
          ep.schedDraft.dhw = cloneSched(data.dhw_schedule);
          toast("Heizkreis-Zeitprogramm als Warmwasser-Freigabe übernommen", "success");
        } catch (err) {
          toast(`Übernahme fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.schedBusy = false;
          render();
        }
        return;
      }
      if (act === "save-dhw-auto") {
        if (isFamilyMode() || ep.dhwAutoBusy) return;
        const draft = ep.dhwAutoDraft || defaultDhwAutoDraft();
        ep.dhwAutoBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/dhw-auto", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(draft),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.dhwAutoData = data;
          ep.dhwAutoDirty = false;
          if (data.config) ep.dhwAutoDraft = { ...defaultDhwAutoDraft(), ...data.config };
          toast("Warmwasser-Automatik gespeichert", "success");
        } catch (err) {
          toast(`Speichern fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.dhwAutoBusy = false;
          render();
        }
        return;
      }
      if (act === "eval-dhw-auto") {
        if (isFamilyMode() || ep.dhwAutoBusy) return;
        ep.dhwAutoBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/dhw-auto/evaluate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ dry_run: false }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.dhwAutoData = data;
          toast(`Prüfung abgeschlossen: ${(data.evaluation && data.evaluation.mode_label) || "OK"}`, "success");
        } catch (err) {
          toast(`Prüfung fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.dhwAutoBusy = false;
          render();
        }
        return;
      }
      if (act === "reset-heizstab-lockout") {
        if (isFamilyMode() || ep.dhwAutoBusy) return;
        ep.dhwAutoBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/dhw-auto/evaluate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ dry_run: true, reset_heizstab_lockout: true }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.dhwAutoData = data;
          toast("Heizstab-Schutzsperre zurückgesetzt", "info");
        } catch (err) {
          toast(`Reset fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.dhwAutoBusy = false;
          render();
        }
        return;
      }
      if (act === "ask-reset-schedule") {
        ep.schedConfirmReset = actionEl.dataset.epSchedKind === "dhw" ? "dhw" : "heating";
        render();
        return;
      }
      if (act === "cancel-reset-schedule") {
        ep.schedConfirmReset = null;
        render();
        return;
      }
      if (act === "confirm-reset-schedule") {
        if (isFamilyMode() || ep.schedBusy) return;
        const kind = actionEl.dataset.epSchedKind === "dhw" ? "dhw" : "heating";
        ep.schedBusy = true;
        ep.schedConfirmReset = null;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/schedules", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ kind, action: "reset" }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.schedData = data;
          ep.schedDirty[kind] = false;
          ep.schedDraft[kind] = cloneSched(kind === "heating" ? data.heating_schedule : data.dhw_schedule);
          toast("Zeitprogramm zurückgesetzt", "success");
        } catch (err) {
          toast(`Zurücksetzen fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.schedBusy = false;
          render();
        }
        return;
      }
      if (act === "save-dhw-auto") {
        if (isFamilyMode() || ep.dhwAutoBusy) return;
        const draft = ep.dhwAutoDraft || defaultDhwAutoDraft();
        ep.dhwAutoBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/dhw-auto", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(draft),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.dhwAutoData = data;
          ep.dhwAutoDirty = false;
          if (data.config) ep.dhwAutoDraft = { ...defaultDhwAutoDraft(), ...data.config };
          toast("Warmwasser-Automatik gespeichert", "success");
        } catch (err) {
          toast(`Speichern fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.dhwAutoBusy = false;
          render();
        }
        return;
      }
      if (act === "eval-dhw-auto") {
        if (isFamilyMode() || ep.dhwAutoBusy) return;
        ep.dhwAutoBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/dhw-auto/evaluate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ dry_run: false }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.dhwAutoData = data;
          toast(`Prüfung abgeschlossen: ${(data.evaluation && data.evaluation.mode_label) || "OK"}`, "success");
        } catch (err) {
          toast(`Prüfung fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.dhwAutoBusy = false;
          render();
        }
        return;
      }
      if (act === "reset-heizstab-lockout") {
        if (isFamilyMode() || ep.dhwAutoBusy) return;
        ep.dhwAutoBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/dhw-auto/evaluate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ dry_run: true, reset_heizstab_lockout: true }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.dhwAutoData = data;
          toast("Heizstab-Schutzsperre zurückgesetzt", "info");
        } catch (err) {
          toast(`Reset fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.dhwAutoBusy = false;
          render();
        }
        return;
      }
      if (act === "save-hygiene") {
        if (isFamilyMode() || ep.schedBusy || !ep.hygieneDraft) return;
        ep.schedBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/hygiene", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(ep.hygieneDraft),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.schedData = data;
          ep.hygieneDirty = false;
          if (data.hygiene) ep.hygieneDraft = { ...data.hygiene };
          toast("Hygieneprogramm aktualisiert", "success");
        } catch (err) {
          toast(`Hygiene speichern fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.schedBusy = false;
          render();
        }
        return;
      }
      if (act === "save-dhw-auto") {
        if (isFamilyMode() || ep.dhwAutoBusy) return;
        const draft = ep.dhwAutoDraft || defaultDhwAutoDraft();
        ep.dhwAutoBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/dhw-auto", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(draft),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.dhwAutoData = data;
          ep.dhwAutoDirty = false;
          if (data.config) ep.dhwAutoDraft = { ...defaultDhwAutoDraft(), ...data.config };
          toast("Warmwasser-Automatik gespeichert", "success");
        } catch (err) {
          toast(`Speichern fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.dhwAutoBusy = false;
          render();
        }
        return;
      }
      if (act === "eval-dhw-auto") {
        if (isFamilyMode() || ep.dhwAutoBusy) return;
        ep.dhwAutoBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/dhw-auto/evaluate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ dry_run: false }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.dhwAutoData = data;
          toast(`Prüfung abgeschlossen: ${(data.evaluation && data.evaluation.mode_label) || "OK"}`, "success");
        } catch (err) {
          toast(`Prüfung fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.dhwAutoBusy = false;
          render();
        }
        return;
      }
      if (act === "reset-heizstab-lockout") {
        if (isFamilyMode() || ep.dhwAutoBusy) return;
        ep.dhwAutoBusy = true;
        render();
        try {
          const resp = await fetch("./api/energy/vitocal/dhw-auto/evaluate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ dry_run: true, reset_heizstab_lockout: true }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
          ep.dhwAutoData = data;
          toast("Heizstab-Schutzsperre zurückgesetzt", "info");
        } catch (err) {
          toast(`Reset fehlgeschlagen: ${err.message}`, "error");
        } finally {
          ep.dhwAutoBusy = false;
          render();
        }
        return;
      }
      if (act === "apply-copy-days") {
        const srcDay = actionEl.dataset.epCopySrc;
        const kind = ep.schedTab === "dhw" ? "dhw" : "heating";
        const draft = ep.schedDraft[kind];
        if (srcDay && draft && Array.isArray(draft[srcDay])) {
          let count = 0;
          Object.keys(ep.schedCopyTargets).forEach((dk) => {
            if (ep.schedCopyTargets[dk] && dk !== srcDay) {
              draft[dk] = cloneSched(draft[srcDay]);
              count += 1;
            }
          });
          if (count > 0) {
            ep.schedDirty[kind] = true;
            ep.schedCopyTargets = {};
            toast(`Tag ${srcDay.toUpperCase()} auf ${count} Tag(e) kopiert (noch speichern)`, "info");
            render();
          }
        }
        return;
      }
    }

    const schedTabBtn = ev.target.closest("[data-ep-sched-tab]");
    if (schedTabBtn) {
      ep.schedTab = schedTabBtn.dataset.epSchedTab === "dhw" ? "dhw" : "heating";
      ep.schedEditDay = null;
      ep.schedConfirmReset = null;
      render();
      return;
    }

    const schedDayBtn = ev.target.closest("[data-ep-sched-day]");
    if (schedDayBtn) {
      const dk = schedDayBtn.dataset.epSchedDay;
      ep.schedEditDay = ep.schedEditDay === dk ? null : dk;
      render();
      return;
    }

    const slotAdd = ev.target.closest("[data-ep-slot-add]");
    if (slotAdd && !isFamilyMode()) {
      const dk = slotAdd.dataset.epSlotAdd;
      const kind = ep.schedTab === "dhw" ? "dhw" : "heating";
      const draft = ep.schedDraft[kind];
      if (draft && Array.isArray(draft[dk]) && draft[dk].length < 4) {
        const last = draft[dk][draft[dk].length - 1];
        const nextStart = last ? (hhmmToMins(last.end) < 1380 ? last.end : "22:00") : "06:00";
        const nextEndMin = Math.min(1440, hhmmToMins(nextStart) + 120);
        const nextEnd = `${String(Math.floor(nextEndMin / 60)).padStart(2, "0")}:${String(nextEndMin % 60).padStart(2, "0")}`;
        draft[dk].push({
          start: nextStart,
          end: nextEnd,
          mode: kind === "heating" ? "normal" : "on",
          position: draft[dk].length,
        });
        ep.schedDirty[kind] = true;
        render();
      }
      return;
    }

    const slotDel = ev.target.closest("[data-ep-slot-del]");
    if (slotDel && !isFamilyMode()) {
      const [dk, idxStr] = String(slotDel.dataset.epSlotDel || "").split(":");
      const idx = Number(idxStr);
      const kind = ep.schedTab === "dhw" ? "dhw" : "heating";
      const draft = ep.schedDraft[kind];
      if (draft && Array.isArray(draft[dk]) && !Number.isNaN(idx)) {
        draft[dk].splice(idx, 1);
        ep.schedDirty[kind] = true;
        render();
      }
      return;
    }

    const copyPreset = ev.target.closest("[data-ep-copy-preset]");
    if (copyPreset && !isFamilyMode()) {
      const [preset, srcDay] = String(copyPreset.dataset.epCopyPreset || "").split(":");
      const kind = ep.schedTab === "dhw" ? "dhw" : "heating";
      const draft = ep.schedDraft[kind];
      if (draft && Array.isArray(draft[srcDay])) {
        const targets =
          preset === "workdays"
            ? ["mon", "tue", "wed", "thu", "fri"]
            : preset === "weekend"
              ? ["sat", "sun"]
              : ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
        targets.forEach((dk) => {
          if (dk !== srcDay) draft[dk] = cloneSched(draft[srcDay]);
        });
        ep.schedDirty[kind] = true;
        toast(`Tag auf ${preset === "workdays" ? "Mo–Fr" : preset === "weekend" ? "Sa–So" : "alle Tage"} kopiert (noch speichern)`, "info");
        render();
      }
      return;
    }

    const hygToggle = ev.target.closest("[data-ep-hyg-toggle]");
    if (hygToggle && !isFamilyMode() && ep.hygieneDraft) {
      ep.hygieneDraft.enabled = !ep.hygieneDraft.enabled;
      ep.hygieneDirty = true;
      render();
      return;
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
        ep.schedDirty = { heating: false, dhw: false };
        ep.hygieneDirty = false;
        await loadVitocal(false);
        await loadVitocalSchedules(false);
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
        const isCloud = !(ep.vitocalData && ep.vitocalData.provider && ep.vitocalData.provider.mode === "open3e_mqtt");
        toast(
          isCloud
            ? "Befehl an ViCare-Cloud übergeben — Synchronisierung läuft…"
            : "Vitocal-Befehl lokal ausgeführt",
          "success"
        );
      } catch (err) {
        toast(`Vitocal-Steuerung fehlgeschlagen: ${err.message}`, "error");
      } finally {
        ep.ctrlBusy = false;
        render();
      }
      return;
    }

    const wbFilterBtn = ev.target.closest("[data-ep-wb-filter]");
    if (wbFilterBtn) {
      ep.wbHistFilter = wbFilterBtn.dataset.epWbFilter || "all";
      ep.wbHistData = null;
      loadWallboxHistory({ append: false });
      return;
    }
  });

  elBody.addEventListener("change", async (ev) => {
    const t = ev.target;
    if (!t) return;
    if (t.hasAttribute("data-ep-wb-csv-input")) {
      const file = t.files && t.files[0];
      if (!file || ep.wbHistBusy) return;
      ep.wbHistBusy = true;
      render();
      try {
        const csvText = await file.text();
        const resp = await fetch("./api/energy/migration/wattpilot-csv", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ filename: file.name || "", csv_text: csvText }),
        });
        const res = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(res.detail || `HTTP ${resp.status}`);
        toast(
          `Wattpilot CSV importiert (${res.consumer === "wattpilot_2" ? "WP2" : "WP1"}): ${res.sessions_imported} Ladungen (${res.total_kwh} kWh)`,
          "success"
        );
        await loadSolar(false);
        if (ep.wbHistOpen) await loadWallboxHistory({ append: false });
      } catch (err) {
        toast(`CSV-Import fehlgeschlagen: ${err.message}`, "error");
      } finally {
        ep.wbHistBusy = false;
        t.value = "";
        render();
      }
      return;
    }
    if (t.hasAttribute("data-ep-report-from")) {
      ep.reportFrom = t.value || "2023-09-21";
      loadVitocalReport(false);
    } else if (t.hasAttribute("data-ep-report-to")) {
      ep.reportTo = t.value || isoToday();
      loadVitocalReport(false);
    } else if (t.dataset.epSlotDay !== undefined) {
      const dk = t.dataset.epSlotDay;
      const idx = Number(t.dataset.epSlotIdx);
      const fld = t.dataset.epSlotField;
      const kind = ep.schedTab === "dhw" ? "dhw" : "heating";
      const draft = ep.schedDraft[kind];
      if (draft && draft[dk] && draft[dk][idx] && fld) {
        draft[dk][idx][fld] = t.value;
        ep.schedDirty[kind] = true;
        render();
      }
    } else if (t.dataset.epCopyTarget) {
      ep.schedCopyTargets[t.dataset.epCopyTarget] = Boolean(t.checked);
    } else if (t.dataset.epHygField && ep.hygieneDraft) {
      const f = t.dataset.epHygField;
      if (f === "target_temp_c") ep.hygieneDraft.target_temp_c = Number(t.value);
      else if (f === "mode") ep.hygieneDraft.mode = String(t.value);
      else if (f === "weekday") ep.hygieneDraft.weekday = String(t.value);
      else if (f === "time") {
        const [hh, mm] = String(t.value || "02:30").split(":").map(Number);
        ep.hygieneDraft.start_hour = hh;
        ep.hygieneDraft.start_minute = mm;
      }
      ep.hygieneDirty = true;
      render();
    } else if (t.dataset.epDhwField) {
      if (!ep.dhwAutoDraft) ep.dhwAutoDraft = defaultDhwAutoDraft();
      const df = t.dataset.epDhwField;
      if (t.type === "checkbox") {
        ep.dhwAutoDraft[df] = Boolean(t.checked);
      } else if (df === "midday_start" || df === "midday_end" || df === "notify_service") {
        ep.dhwAutoDraft[df] = String(t.value || "");
      } else {
        const num = Number(t.value);
        if (Number.isFinite(num)) ep.dhwAutoDraft[df] = num;
      }
      ep.dhwAutoDirty = true;
      render();
    } else if (t.dataset.epEvField) {
      if (!ep.evCmpDraft) ep.evCmpDraft = {};
      const ef = t.dataset.epEvField;
      ep.evCmpDraft[ef] = ef === "fuel_type" ? String(t.value || "diesel") : Number(t.value);
    }
  });

  elBody.addEventListener("input", (ev) => {
    const t = ev.target;
    if (!t) return;
    if (t.dataset.epEvField) {
      if (!ep.evCmpDraft) ep.evCmpDraft = {};
      const ef = t.dataset.epEvField;
      ep.evCmpDraft[ef] = ef === "fuel_type" ? String(t.value || "diesel") : Number(t.value);
      return;
    }
    if (t.dataset.epDhwField && t.type !== "checkbox") {
      if (!ep.dhwAutoDraft) ep.dhwAutoDraft = defaultDhwAutoDraft();
      const df = t.dataset.epDhwField;
      if (df === "midday_start" || df === "midday_end") {
        ep.dhwAutoDraft[df] = String(t.value || "");
      } else {
        const num = Number(t.value);
        if (Number.isFinite(num)) ep.dhwAutoDraft[df] = num;
      }
      ep.dhwAutoDirty = true;
      return;
    }
    if (t.dataset.epTariffIdx !== undefined) {
      const idx = Number(t.dataset.epTariffIdx);
      const field = t.dataset.epTariffField;
      if (ep.tariffDraft[idx] && field) {
        ep.tariffDraft[idx][field] =
          field.endsWith("_kwh") ? Number(t.value) : String(t.value || "");
      }
    } else if (t.dataset.epBkField) {
      ep.backupAuthDraft[t.dataset.epBkField] = String(t.value || "");
    }
  });
})();
