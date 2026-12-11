/* Offline Home Control — Frontend Logic (Strict relative paths for Ingress & direct IP) */

(() => {
  "use strict";

  const FAMILY_STORAGE_KEY = "ohc_family_mode";
  const FAMILY_LOCK_STORAGE_KEY = "ohc_family_locked";
  const PIN_FAVORITES_STORAGE_KEY = "ohc_pin_favorites";
  const VOICE_TTS_STORAGE_KEY = "ohc_voice_tts";

  const state = {
    devices: [],
    rooms: [],
    energy: null,
    geminiConfigured: false,
    activeFilter: "all", // "favorites" | "all" | "new" | "hidden" | "room:<name>"
    onlyActive: false,
    scanning: false,
    resyncing: false,
    cloudImporting: false,
    familyMode: false,
    familyLocked: false,
    pinFavorites: true,
    voiceTts: false,
    userPickedFilter: false,
    wsConnected: false,
    busyIds: new Set(),
    editingDeviceId: null,
    editingSafetyMode: "normal",
    deleteArmed: false,
    pendingConfirmAction: null,
    pendingVoiceText: "",
    lastUndoActions: [],
  };

  let ws = null;
  let wsReconnectTimer = null;
  let wsPingTimer = null;
  let speechRecognition = null;
  let isListening = false;

  // DOM References
  const elConnectionDot = document.getElementById("connection-dot");
  const elConnectionLabel = document.getElementById("connection-label");
  const elFamilyModeBtn = document.getElementById("family-mode-btn");
  const elScanBtn = document.getElementById("scan-btn");
  const elScanBtnLabel = document.getElementById("scan-btn-label");
  const elScanNewBadge = document.getElementById("scan-new-badge");
  const elFilterPills = document.getElementById("filter-pills");
  const elEnergyBar = document.getElementById("energy-bar");
  const elContextBar = document.getElementById("context-bar");
  const elContextSummary = document.getElementById("context-summary");
  const elOnlyActiveBtn = document.getElementById("only-active-btn");
  const elOnlyActiveLabel = document.getElementById("only-active-label");
  const elRoomOffBtn = document.getElementById("room-off-btn");
  const elPinFavoritesBtn = document.getElementById("pin-favorites-btn");
  const elResyncNamesBtn = document.getElementById("resync-names-btn");
  const elResyncNamesLabel = document.getElementById("resync-names-label");
  const elShellyCloudBtn = document.getElementById("shelly-cloud-btn");
  const elShellyCloudLabel = document.getElementById("shelly-cloud-label");
  const elMarkSeenBtn = document.getElementById("mark-seen-btn");
  const elDeviceGrid = document.getElementById("device-grid");
  const elEmptyState = document.getElementById("empty-state");
  const elEmptyTitle = document.getElementById("empty-title");
  const elEmptyDesc = document.getElementById("empty-description");
  const elEmptyScanBtn = document.getElementById("empty-scan-btn");

  // Edit Modal Refs
  const elModalBackdrop = document.getElementById("edit-modal-backdrop");
  const elModalCloseBtn = document.getElementById("modal-close-btn");
  const elModalDeviceType = document.getElementById("modal-device-type");
  const elEditForm = document.getElementById("edit-form");
  const elEditDeviceId = document.getElementById("edit-device-id");
  const elEditName = document.getElementById("edit-name");
  const elEditRoom = document.getElementById("edit-room");
  const elRoomSuggestions = document.getElementById("room-suggestions");
  const elEditFavorite = document.getElementById("edit-favorite");
  const elEditVisible = document.getElementById("edit-visible");
  const elEditSafetyGroup = document.getElementById("edit-safety-group");
  const elEditSafetySegmented = document.getElementById("edit-safety-segmented");
  const elEditMetaCard = document.getElementById("edit-meta-card");
  const elModalError = document.getElementById("modal-error");
  const elCancelEditBtn = document.getElementById("cancel-edit-btn");
  const elDeleteDeviceBtn = document.getElementById("delete-device-btn");

  // Confirm Modal Refs
  const elConfirmBackdrop = document.getElementById("confirm-modal-backdrop");
  const elConfirmTitle = document.getElementById("confirm-modal-title");
  const elConfirmSubtitle = document.getElementById("confirm-modal-subtitle");
  const elConfirmMessage = document.getElementById("confirm-modal-message");
  const elConfirmCloseBtn = document.getElementById("confirm-close-btn");
  const elConfirmCancelBtn = document.getElementById("confirm-cancel-btn");
  const elConfirmOkBtn = document.getElementById("confirm-ok-btn");

  // Voice Assistant Refs
  const elVoiceFab = document.getElementById("voice-fab");
  const elVoiceBackdrop = document.getElementById("voice-modal-backdrop");
  const elVoiceModeHint = document.getElementById("voice-mode-hint");
  const elVoiceTtsBtn = document.getElementById("voice-tts-btn");
  const elVoiceCloseBtn = document.getElementById("voice-close-btn");
  const elVoiceForm = document.getElementById("voice-form");
  const elVoiceMicBtn = document.getElementById("voice-mic-btn");
  const elVoiceInput = document.getElementById("voice-input");
  const elVoiceSendBtn = document.getElementById("voice-send-btn");
  const elVoiceHttpHint = document.getElementById("voice-http-hint");
  const elVoiceChips = document.getElementById("voice-chips");
  const elVoiceResult = document.getElementById("voice-result");
  const elVoiceSourceTag = document.getElementById("voice-source-tag");
  const elVoiceResultText = document.getElementById("voice-result-text");
  const elVoiceResultActions = document.getElementById("voice-result-actions");
  const elVoiceConfirmBtn = document.getElementById("voice-confirm-btn");
  const elVoiceUndoBtn = document.getElementById("voice-undo-btn");

  const elToastContainer = document.getElementById("toast-container");

  const TYPE_LABELS = {
    shelly_gen2: "Shelly (Gen2/3/4 · WebSocket)",
    shelly_gen1: "Shelly (Gen1 · Lokal HTTP)",
    fronius: "Fronius Wechselrichter",
    http_web: "Lokale Weboberfläche",
    ha_entity: "Home Assistant Entität",
  };

  function isSwitchable(device) {
    return (
      device.type === "shelly_gen1" ||
      device.type === "shelly_gen2" ||
      device.type === "ha_entity"
    );
  }

  function hapticTap() {
    try {
      if (navigator.vibrate) {
        navigator.vibrate(15);
      }
    } catch (_err) {
      // Ignore unsupported environments
    }
  }

  function formatPower(watts) {
    if (watts === null || watts === undefined || Number.isNaN(Number(watts))) {
      return null;
    }
    const num = Number(watts);
    if (Math.abs(num) >= 1000) {
      return `${(num / 1000).toLocaleString("de-DE", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      })} kW`;
    }
    return `${num.toLocaleString("de-DE", {
      minimumFractionDigits: Math.abs(num) < 10 && num !== 0 ? 1 : 0,
      maximumFractionDigits: 1,
    })} W`;
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function buildWsUrl() {
    const resolved = new URL("./ws", window.location.href);
    resolved.protocol = resolved.protocol === "https:" ? "wss:" : "ws:";
    return resolved.toString();
  }

  function showToast(message, variant = "info") {
    const toast = document.createElement("div");
    toast.className = `toast ${variant}`;
    toast.textContent = message;
    elToastContainer.appendChild(toast);
    window.setTimeout(() => {
      toast.style.opacity = "0";
      toast.style.transition = "opacity 0.2s ease";
      window.setTimeout(() => toast.remove(), 220);
    }, 3400);
  }

  function getDeviceIconSvg(device) {
    const vendor = (device.vendor || "").toLowerCase();
    const name = (device.name || "").toLowerCase();

    if (device.type === "fronius") {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <circle cx="12" cy="12" r="4"/>
        <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>
      </svg>`;
    }

    if (isSwitchable(device)) {
      if (name.includes("licht") || name.includes("lampe") || name.includes("spot")) {
        return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M9 18h6M10 22h4M12 2a7 7 0 0 0-4 12.74V16a1 1 0 0 0 1 1h6a1 1 0 0 0 1-1v-1.26A7 7 0 0 0 12 2Z"/>
        </svg>`;
      }
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 2v10"/>
        <path d="M18.4 6.6a9 9 0 1 1-12.77.04"/>
      </svg>`;
    }

    if (vendor.includes("avm") || name.includes("fritz")) {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <rect x="2" y="14" width="20" height="6" rx="2"/>
        <path d="M6 17h.01M10 17h.01M15 14v-3M19 14V7M12 10a4 4 0 0 1 6 0"/>
      </svg>`;
    }

    if (vendor.includes("bambu") || name.includes("drucker") || name.includes("printer")) {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M6 9V3h12v6"/>
        <rect x="4" y="9" width="16" height="8" rx="2"/>
        <path d="M8 17v4h8v-4"/>
      </svg>`;
    }

    if (vendor.includes("viessmann") || name.includes("heizung") || name.includes("wärmepumpe")) {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 2s5 4.2 5 9a5 5 0 1 1-10 0c0-2.4 1.2-4.6 2.5-6.2 0 1.7 1 2.7 2.5 2.7 0-2-.5-3.8 0-5.5Z"/>
      </svg>`;
    }

    if (vendor.includes("raspberry") || name.includes("home assistant")) {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <rect x="3" y="4" width="18" height="7" rx="2"/>
        <rect x="3" y="13" width="18" height="7" rx="2"/>
        <path d="M7 7.5h.01M7 16.5h.01"/>
      </svg>`;
    }

    return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="12" cy="12" r="9"/>
      <path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>
    </svg>`;
  }

  function updateConnectionUi(connected) {
    state.wsConnected = connected;
    elConnectionDot.classList.toggle("connected", connected);
    elConnectionDot.classList.toggle("disconnected", !connected);
    elConnectionLabel.textContent = connected ? "Live verbunden" : "Verbinde neu…";
  }

  function updateScanUi() {
    elScanBtn.disabled = state.scanning;
    elScanBtn.classList.toggle("scanning", state.scanning);
    elScanBtnLabel.textContent = state.scanning ? "Scanne…" : "Netzwerk scannen";

    const newCount = state.devices.filter((d) => d.is_new && d.visible).length;
    if (newCount > 0) {
      elScanNewBadge.textContent = String(newCount);
      elScanNewBadge.classList.remove("hidden");
    } else {
      elScanNewBadge.classList.add("hidden");
    }
  }

  function computeRooms() {
    const roomSet = new Set();
    for (const dev of state.devices) {
      if (dev.visible && dev.room && dev.room.trim()) {
        roomSet.add(dev.room.trim());
      }
    }
    return Array.from(roomSet).sort((a, b) => a.localeCompare(b, "de"));
  }

  function sortByRoomAndName(list) {
    return list.slice().sort((a, b) => {
      const roomCmp = (a.room || "zzz").localeCompare(b.room || "zzz", "de");
      if (roomCmp !== 0) return roomCmp;
      return (a.name || "").localeCompare(b.name || "", "de");
    });
  }

  function getTabBaseDevices() {
    if (state.activeFilter === "favorites") {
      return sortByRoomAndName(
        state.devices.filter((d) => d.visible && Boolean(d.favorite))
      );
    }
    if (state.activeFilter === "all") {
      const visible = state.devices.filter((d) => d.visible);
      if (!state.pinFavorites) {
        return sortByRoomAndName(visible);
      }
      return visible.slice().sort((a, b) => {
        const favDiff = Number(Boolean(b.favorite)) - Number(Boolean(a.favorite));
        if (favDiff !== 0) return favDiff;
        const roomCmp = (a.room || "zzz").localeCompare(b.room || "zzz", "de");
        if (roomCmp !== 0) return roomCmp;
        return (a.name || "").localeCompare(b.name || "", "de");
      });
    }
    if (state.activeFilter === "new") {
      return sortByRoomAndName(state.devices.filter((d) => d.is_new && d.visible));
    }
    if (state.activeFilter === "hidden") {
      return sortByRoomAndName(state.devices.filter((d) => !d.visible));
    }
    if (state.activeFilter.startsWith("room:")) {
      const roomName = state.activeFilter.slice(5);
      return sortByRoomAndName(
        state.devices.filter(
          (d) => d.visible && (d.room || "").trim() === roomName
        )
      );
    }
    return sortByRoomAndName(state.devices.filter((d) => d.visible));
  }

  function getFilteredDevices() {
    const base = getTabBaseDevices();
    if (!state.onlyActive) {
      return base;
    }
    return base.filter((d) => isSwitchable(d) && d.online !== false && d.is_on === true);
  }

  function applyDefaultFamilyTabIfNeeded() {
    if (!state.familyMode || state.userPickedFilter) return;
    const hasFavorites = state.devices.some((d) => d.visible && Boolean(d.favorite));
    state.activeFilter = hasFavorites ? "favorites" : "all";
  }

  function initPreferences() {
    try {
      state.pinFavorites = window.localStorage.getItem(PIN_FAVORITES_STORAGE_KEY) !== "0";
      state.voiceTts = window.localStorage.getItem(VOICE_TTS_STORAGE_KEY) === "1";
    } catch (_err) {
      state.pinFavorites = true;
      state.voiceTts = false;
    }
    if (elVoiceTtsBtn) {
      elVoiceTtsBtn.classList.toggle("active", state.voiceTts);
      elVoiceTtsBtn.setAttribute("aria-pressed", String(state.voiceTts));
    }
  }

  function initFamilyMode() {
    initPreferences();
    const params = new URLSearchParams(window.location.search);
    const paramVal = params.get("family");
    const lockVal = params.get("lock");

    if (paramVal === "1" || paramVal === "true") {
      state.familyMode = true;
      try {
        window.localStorage.setItem(FAMILY_STORAGE_KEY, "1");
      } catch (_err) {
        // Ignore
      }
    } else if (paramVal === "0" || paramVal === "false") {
      state.familyMode = false;
      try {
        window.localStorage.setItem(FAMILY_STORAGE_KEY, "0");
      } catch (_err) {
        // Ignore
      }
    } else {
      try {
        state.familyMode = window.localStorage.getItem(FAMILY_STORAGE_KEY) === "1";
      } catch (_err) {
        state.familyMode = false;
      }
    }

    if (lockVal === "1" || lockVal === "true") {
      state.familyMode = true;
      state.familyLocked = true;
      try {
        window.localStorage.setItem(FAMILY_STORAGE_KEY, "1");
        window.localStorage.setItem(FAMILY_LOCK_STORAGE_KEY, "1");
      } catch (_err) {
        // Ignore
      }
    } else if (lockVal === "0" || lockVal === "false") {
      state.familyLocked = false;
      try {
        window.localStorage.setItem(FAMILY_LOCK_STORAGE_KEY, "0");
      } catch (_err) {
        // Ignore
      }
    } else {
      try {
        state.familyLocked =
          state.familyMode && window.localStorage.getItem(FAMILY_LOCK_STORAGE_KEY) === "1";
      } catch (_err) {
        state.familyLocked = false;
      }
    }

    applyFamilyModeUi();
  }

  function applyFamilyModeUi() {
    document.body.classList.toggle("family-mode", state.familyMode);
    document.body.classList.toggle("family-locked", state.familyMode && state.familyLocked);
    if (elFamilyModeBtn) {
      elFamilyModeBtn.classList.toggle("active", state.familyMode);
      elFamilyModeBtn.setAttribute("aria-pressed", String(state.familyMode));
    }
    if (state.familyMode) {
      if (state.activeFilter === "new" || state.activeFilter === "hidden") {
        state.activeFilter = "all";
      }
      if (!elModalBackdrop.classList.contains("hidden")) {
        closeEditModal();
      }
    }
  }

  function toggleFamilyMode() {
    if (state.familyLocked) return;
    state.familyMode = !state.familyMode;
    try {
      window.localStorage.setItem(FAMILY_STORAGE_KEY, state.familyMode ? "1" : "0");
    } catch (_err) {
      // Ignore
    }
    if (state.familyMode) {
      state.userPickedFilter = false;
      applyDefaultFamilyTabIfNeeded();
    }
    applyFamilyModeUi();
    renderDevices();
    showToast(
      state.familyMode ? "Familien-Ansicht aktiviert" : "Verwaltungs-Ansicht aktiviert",
      "info"
    );
  }

  function togglePinFavorites() {
    state.pinFavorites = !state.pinFavorites;
    try {
      window.localStorage.setItem(
        PIN_FAVORITES_STORAGE_KEY,
        state.pinFavorites ? "1" : "0"
      );
    } catch (_err) {
      // Ignore
    }
    renderDevices();
  }

  function toggleOnlyActive() {
    state.onlyActive = !state.onlyActive;
    renderDevices();
  }

  function renderEnergyBar() {
    if (!elEnergyBar) return;
    const e = state.energy;
    if (!e) {
      elEnergyBar.classList.add("hidden");
      elEnergyBar.innerHTML = "";
      return;
    }

    const chips = [];
    if (e.pv_w !== null && e.pv_w !== undefined) {
      chips.push(
        `<span class="energy-chip pv">☀️ PV ${escapeHtml(formatPower(e.pv_w) || "0 W")}</span>`
      );
    }
    if (e.load_w !== null && e.load_w !== undefined) {
      chips.push(
        `<span class="energy-chip">🏠 Haus ${escapeHtml(formatPower(e.load_w) || "0 W")}</span>`
      );
    }
    if (e.grid_w !== null && e.grid_w !== undefined) {
      const g = Number(e.grid_w);
      if (g < -5) {
        chips.push(
          `<span class="energy-chip export">⚡ Einspeisung ${escapeHtml(formatPower(Math.abs(g)))}</span>`
        );
      } else if (g > 5) {
        chips.push(
          `<span class="energy-chip import">🔌 Netz ${escapeHtml(formatPower(g))}</span>`
        );
      } else {
        chips.push(`<span class="energy-chip">⚡ Netz 0 W</span>`);
      }
    }
    if (e.battery_soc !== null && e.battery_soc !== undefined) {
      chips.push(
        `<span class="energy-chip battery">🔋 Akku ${escapeHtml(String(Math.round(Number(e.battery_soc))))} %</span>`
      );
    }

    if (chips.length === 0) {
      elEnergyBar.classList.add("hidden");
      return;
    }

    elEnergyBar.innerHTML = chips.join("");
    elEnergyBar.classList.remove("hidden");
  }

  function renderFilterPills() {
    const visibleCount = state.devices.filter((d) => d.visible).length;
    const favCount = state.devices.filter((d) => d.visible && Boolean(d.favorite)).length;
    const newCount = state.devices.filter((d) => d.is_new && d.visible).length;
    const hiddenCount = state.devices.filter((d) => !d.visible).length;
    const rooms = computeRooms();

    if (state.familyMode && (state.activeFilter === "new" || state.activeFilter === "hidden")) {
      state.activeFilter = favCount > 0 ? "favorites" : "all";
    }

    if (state.activeFilter.startsWith("room:")) {
      const target = state.activeFilter.slice(5);
      if (!rooms.includes(target)) {
        state.activeFilter = "all";
      }
    }

    const pills = [
      {
        id: "favorites",
        label: "★ Favoriten",
        count: favCount,
        highlight: false,
        extraClass: "favorites-pill",
      },
      { id: "all", label: "Alle", count: visibleCount, highlight: false, extraClass: "" },
    ];
    if (!state.familyMode) {
      pills.push(
        { id: "new", label: "Neu gefunden", count: newCount, highlight: newCount > 0, extraClass: "" },
        { id: "hidden", label: "Ausgeblendet", count: hiddenCount, highlight: false, extraClass: "" }
      );
    }
    pills.push(
      ...rooms.map((room) => ({
        id: `room:${room}`,
        label: room,
        count: state.devices.filter((d) => d.visible && (d.room || "").trim() === room).length,
        highlight: false,
        extraClass: "",
      }))
    );

    elFilterPills.innerHTML = pills
      .map((pill) => {
        const isActive = state.activeFilter === pill.id;
        const badgeHtml =
          pill.count > 0 || pill.id === "all" || pill.id === "favorites"
            ? `<span class="pill-count ${pill.highlight ? "highlight" : ""}">${pill.count}</span>`
            : "";
        return `<button
          type="button"
          role="tab"
          aria-selected="${isActive}"
          class="filter-pill ${pill.extraClass} ${isActive ? "active" : ""}"
          data-filter="${escapeHtml(pill.id)}"
        >${escapeHtml(pill.label)}${badgeHtml}</button>`;
      })
      .join("");
  }

  function updateResyncUi() {
    const locked = state.resyncing || state.scanning || state.cloudImporting;
    elResyncNamesBtn.disabled = locked;
    elResyncNamesBtn.classList.toggle("syncing", state.resyncing);
    elResyncNamesLabel.textContent = state.resyncing
      ? "Gleiche ab…"
      : "Namen aus HA/Shelly neu abgleichen";

    if (elShellyCloudBtn) {
      elShellyCloudBtn.disabled = locked;
      elShellyCloudBtn.classList.toggle("syncing", state.cloudImporting);
      elShellyCloudLabel.textContent = state.cloudImporting
        ? "Lade Räume…"
        : "Räume aus Shelly Cloud laden";
    }
  }

  function renderContextBar(baseDevices, filteredDevices) {
    const newCount = state.devices.filter((d) => d.is_new && d.visible).length;
    const favCount = state.devices.filter((d) => d.visible && Boolean(d.favorite)).length;
    const showMarkSeen = !state.familyMode && state.activeFilter === "new" && newCount > 0;
    const showPinFavorites = state.activeFilter === "all" && favCount > 0 && !state.onlyActive;
    const hasAnyDevices = state.devices.length > 0;

    const switchables = baseDevices.filter(isSwitchable);
    const activeCount = switchables.filter(
      (d) => d.online !== false && d.is_on === true
    ).length;
    const turnableOffInRoom =
      state.activeFilter.startsWith("room:") &&
      switchables.some(
        (d) => d.online !== false && d.is_on === true && d.safety_mode !== "readonly"
      );

    if (
      filteredDevices.length === 0 &&
      !state.onlyActive &&
      !showMarkSeen &&
      (state.familyMode || !hasAnyDevices)
    ) {
      elContextBar.classList.add("hidden");
      return;
    }

    const totalPower = filteredDevices.reduce((sum, d) => {
      if (
        d.online !== false &&
        typeof d.power_w === "number" &&
        !Number.isNaN(d.power_w) &&
        d.type !== "fronius"
      ) {
        return sum + d.power_w;
      }
      return sum;
    }, 0);

    const parts = [
      `${filteredDevices.length} ${filteredDevices.length === 1 ? "Gerät" : "Geräte"}`,
    ];
    if (totalPower > 0.2) {
      parts.push(formatPower(totalPower));
    }
    elContextSummary.textContent = parts.join(" · ");

    if (elOnlyActiveBtn) {
      const showActiveToggle = switchables.length > 0 && (activeCount > 0 || state.onlyActive);
      elOnlyActiveBtn.classList.toggle("hidden", !showActiveToggle);
      elOnlyActiveBtn.classList.toggle("active", state.onlyActive);
      elOnlyActiveBtn.setAttribute("aria-pressed", String(state.onlyActive));
      elOnlyActiveLabel.textContent = state.onlyActive
        ? `Nur aktiv (${activeCount}) ×`
        : `${activeCount} aktiv`;
    }

    if (elRoomOffBtn) {
      elRoomOffBtn.classList.toggle("hidden", !turnableOffInRoom);
    }

    if (elPinFavoritesBtn) {
      elPinFavoritesBtn.classList.toggle("hidden", !showPinFavorites);
      elPinFavoritesBtn.classList.toggle("active", state.pinFavorites);
      elPinFavoritesBtn.setAttribute("aria-pressed", String(state.pinFavorites));
    }

    elResyncNamesBtn.classList.toggle("hidden", state.familyMode || !hasAnyDevices);
    if (elShellyCloudBtn) {
      elShellyCloudBtn.classList.toggle("hidden", state.familyMode || !hasAnyDevices);
    }
    updateResyncUi();
    elMarkSeenBtn.classList.toggle("hidden", !showMarkSeen);
    elContextBar.classList.remove("hidden");
  }

  function renderDevices() {
    updateScanUi();
    renderEnergyBar();
    renderFilterPills();

    const baseDevices = getTabBaseDevices();
    const filtered = getFilteredDevices();
    renderContextBar(baseDevices, filtered);

    if (filtered.length === 0) {
      elDeviceGrid.innerHTML = "";
      elEmptyState.classList.remove("hidden");

      if (state.onlyActive) {
        elEmptyTitle.textContent = "Keine aktiven Geräte";
        elEmptyDesc.textContent =
          "In dieser Ansicht ist aktuell kein schaltbares Gerät eingeschaltet. Tippe auf „Nur aktiv ×“, um wieder alle Geräte zu sehen.";
        elEmptyScanBtn.classList.add("hidden");
      } else if (state.devices.length === 0) {
        elEmptyTitle.textContent = "Noch keine Geräte gefunden";
        elEmptyDesc.textContent = state.familyMode
          ? "Derzeit sind noch keine aktiven Geräte eingerichtet."
          : "Starte einen Netzwerk-Scan, um lokale Shelly-Geräte, Fronius-Wechselrichter und Weboberflächen im Subnetz automatisch zu erkennen.";
        elEmptyScanBtn.classList.toggle("hidden", state.familyMode);
      } else if (state.activeFilter === "favorites") {
        elEmptyTitle.textContent = "Noch keine Favoriten markiert";
        elEmptyDesc.textContent = state.familyMode
          ? "Derzeit sind keine Favoriten festgelegt. Wechsle oben auf „Alle“ oder einen Raum."
          : "Tippe auf den Stern (☆) einer Kachel oder im Bearbeiten-Dialog, um wichtige Geräte als Favorit anzupinnen.";
        elEmptyScanBtn.classList.add("hidden");
      } else if (state.activeFilter === "new") {
        elEmptyTitle.textContent = "Keine neuen Geräte";
        elEmptyDesc.textContent =
          "Alle zuletzt gefundenen Geräte wurden bereits angesehen oder bearbeitet.";
        elEmptyScanBtn.classList.toggle("hidden", state.familyMode);
      } else if (state.activeFilter === "hidden") {
        elEmptyTitle.textContent = "Keine ausgeblendeten Geräte";
        elEmptyDesc.textContent =
          "Du kannst beliebige Geräte über das Stift-Symbol vorübergehend ausblenden.";
        elEmptyScanBtn.classList.add("hidden");
      } else {
        elEmptyTitle.textContent = "Keine Geräte in dieser Ansicht";
        elEmptyDesc.textContent = state.familyMode
          ? "Wähle einen anderen Raum oben in der Leiste."
          : "Wähle einen anderen Raum oder starte einen neuen Netzwerk-Scan.";
        elEmptyScanBtn.classList.toggle("hidden", state.familyMode);
      }
      return;
    }

    elEmptyState.classList.add("hidden");

    elDeviceGrid.innerHTML = filtered
      .map((device) => {
        const switchable = isSwitchable(device);
        const isOnline = device.online !== false;
        const isOn = switchable && isOnline && device.is_on === true;
        const isBusy = state.busyIds.has(device.id);
        const isFav = Boolean(device.favorite);
        const safetyMode = device.safety_mode || "normal";

        const tileClasses = ["device-tile"];
        if (isOn) tileClasses.push("is-on");
        if (device.type === "fronius") tileClasses.push("type-fronius");
        else if (!switchable) tileClasses.push("type-web");
        if (!isOnline) tileClasses.push("is-offline");
        if (isBusy) tileClasses.push("is-busy");
        if (switchable && safetyMode === "readonly") tileClasses.push("is-readonly");

        const subtitle =
          (device.room && device.room.trim()) ||
          device.vendor ||
          device.ip ||
          "Lokal";

        let stateLabel = "";
        if (switchable) {
          if (!isOnline) {
            stateLabel = "Offline";
          } else if (device.is_on === true) {
            stateLabel = "An";
          } else if (device.is_on === false) {
            stateLabel = "Aus";
          } else {
            stateLabel = "Bereit";
          }
        } else if (device.type === "fronius") {
          stateLabel = "Solar-UI ↗";
        } else {
          stateLabel = "Weboberfläche ↗";
        }

        const safetyBadge =
          switchable && safetyMode === "readonly"
            ? `<span class="safety-pill readonly" title="Nur Messen (Schaltschutz)">🔒 Messen</span>`
            : switchable && safetyMode === "confirm"
              ? `<span class="safety-pill confirm" title="Schalten mit Bestätigung">🛡️</span>`
              : "";

        const powerText = formatPower(device.power_w);
        const showPower =
          powerText !== null &&
          isOnline &&
          (device.type === "fronius" || isOn || Number(device.power_w) > 0);

        const newBadge =
          !state.familyMode && device.is_new
            ? `<span class="new-tag">Neu</span>`
            : "";

        const favButtonHtml = state.familyMode
          ? ""
          : `<button
                type="button"
                class="fav-btn ${isFav ? "is-favorite" : ""}"
                data-fav-id="${escapeHtml(device.id)}"
                aria-pressed="${isFav}"
                aria-label="${escapeHtml(device.name)} ${isFav ? "aus Favoriten entfernen" : "als Favorit markieren"}"
                title="${isFav ? "Aus Favoriten entfernen" : "Als Favorit markieren"}"
              >
                <svg viewBox="0 0 24 24" fill="${isFav ? "currentColor" : "none"}" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>
                </svg>
              </button>`;

        const editButtonHtml = state.familyMode
          ? ""
          : `<button
                type="button"
                class="edit-btn"
                data-edit-id="${escapeHtml(device.id)}"
                aria-label="${escapeHtml(device.name)} bearbeiten"
                title="Bearbeiten"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M12 20h9"/>
                  <path d="M16.5 3.5a2.12 2.12 0 1 1 3 3L7 19l-4 1 1-4 12.5-12.5Z"/>
                </svg>
              </button>`;

        return `<article
          class="${tileClasses.join(" ")}"
          data-device-id="${escapeHtml(device.id)}"
          role="button"
          tabindex="0"
          aria-label="${escapeHtml(device.name)} (${escapeHtml(stateLabel)})"
        >
          <div class="tile-top">
            <div class="tile-icon" aria-hidden="true">${getDeviceIconSvg(device)}</div>
            <div class="tile-top-actions">
              ${newBadge}
              ${favButtonHtml}
              ${editButtonHtml}
            </div>
          </div>

          <div class="tile-middle">
            <div class="tile-name">${escapeHtml(device.name)}</div>
            <div class="tile-room">${escapeHtml(subtitle)}</div>
          </div>

          <div class="tile-bottom">
            <span class="tile-state">${escapeHtml(stateLabel)} ${safetyBadge}</span>
            ${showPower ? `<span class="tile-power">${escapeHtml(powerText)}</span>` : ""}
          </div>
        </article>`;
      })
      .join("");
  }

  function upsertDevice(updatedDevice) {
    const idx = state.devices.findIndex((d) => d.id === updatedDevice.id);
    if (idx >= 0) {
      state.devices[idx] = updatedDevice;
    } else {
      state.devices.push(updatedDevice);
    }
    state.devices.sort((a, b) => {
      const roomCmp = (a.room || "zzz").localeCompare(b.room || "zzz", "de");
      if (roomCmp !== 0) return roomCmp;
      return (a.name || "").localeCompare(b.name || "", "de");
    });
  }

  // API Calls (strict relative paths)
  async function loadDevices() {
    try {
      const resp = await fetch("./api/devices", { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      state.devices = Array.isArray(data.devices) ? data.devices : [];
      state.rooms = Array.isArray(data.rooms) ? data.rooms : [];
      state.scanning = Boolean(data.scanning);
      state.energy = data.energy || null;
      state.geminiConfigured = Boolean(data.gemini_configured);
      applyDefaultFamilyTabIfNeeded();
      renderDevices();
    } catch (err) {
      showToast(`Geräte konnten nicht geladen werden: ${err.message}`, "error");
    }
  }

  async function triggerScan() {
    if (state.scanning) return;
    state.scanning = true;
    updateScanUi();

    try {
      const resp = await fetch("./api/scan", { method: "POST" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      state.devices = Array.isArray(data.devices) ? data.devices : state.devices;
      state.rooms = Array.isArray(data.rooms) ? data.rooms : state.rooms;

      const found = data.found_count ?? 0;
      const newly = data.new_count ?? 0;
      if (newly > 0) {
        showToast(
          `Scan fertig: ${found} Geräte erkannt (${newly} neu)`,
          "success"
        );
      } else {
        showToast(`Scan fertig: ${found} Geräte im Netzwerk erkannt`, "success");
      }
    } catch (err) {
      showToast(`Scan fehlgeschlagen: ${err.message}`, "error");
    } finally {
      state.scanning = false;
      renderDevices();
    }
  }

  // Safety Confirmation Dialog
  function openConfirmModal({ title, subtitle, message, okLabel, onConfirm }) {
    state.pendingConfirmAction = onConfirm;
    elConfirmTitle.textContent = title || "Schaltschutz bestätigen";
    elConfirmSubtitle.textContent = subtitle || "Geschütztes Gerät";
    elConfirmMessage.textContent = message || "";
    elConfirmOkBtn.textContent = okLabel || "Bestätigen";
    elConfirmBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";
  }

  function closeConfirmModal() {
    state.pendingConfirmAction = null;
    elConfirmBackdrop.classList.add("hidden");
    document.body.style.overflow = "";
  }

  function requestToggleDevice(device) {
    const mode = device.safety_mode || "normal";
    if (mode === "readonly") {
      showToast(`${device.name}: Schaltschutz aktiv (Nur Messen)`, "info");
      return;
    }
    if (mode === "confirm") {
      const verb = device.is_on === true ? "ausschalten" : "einschalten";
      openConfirmModal({
        title: "Sicherheitsabfrage",
        subtitle: device.room || "Geschütztes Gerät",
        message: `Möchtest du „${device.name}“ wirklich ${verb}?`,
        okLabel: device.is_on === true ? "Ja, ausschalten" : "Ja, einschalten",
        onConfirm: () => toggleDevice(device),
      });
      return;
    }
    toggleDevice(device);
  }

  async function toggleDevice(device) {
    if (state.busyIds.has(device.id)) return;
    hapticTap();
    state.busyIds.add(device.id);
    renderDevices();

    try {
      const resp = await fetch(
        `./api/devices/${encodeURIComponent(device.id)}/toggle`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        }
      );
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      if (data.device) {
        upsertDevice(data.device);
      }
    } catch (err) {
      showToast(err.message || "Schaltbefehl fehlgeschlagen", "error");
    } finally {
      state.busyIds.delete(device.id);
      renderDevices();
    }
  }

  async function turnOffCurrentRoom(includeConfirm = false) {
    if (!state.activeFilter.startsWith("room:")) return;
    const roomName = state.activeFilter.slice(5);
    hapticTap();

    try {
      const resp = await fetch("./api/rooms/turn-off", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ room: roomName, include_confirm: includeConfirm }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      if (Array.isArray(data.executed)) {
        for (const dev of data.executed) {
          upsertDevice(dev);
        }
      }
      renderDevices();

      const switched = data.switched_count ?? 0;
      const pending = Array.isArray(data.needs_confirmation)
        ? data.needs_confirmation
        : [];
      const skipped = Array.isArray(data.skipped_readonly)
        ? data.skipped_readonly
        : [];

      if (switched > 0) {
        const extra = skipped.length > 0 ? ` (${skipped.length} geschützt)` : "";
        showToast(`${roomName}: ${switched} Geräte ausgeschaltet${extra}`, "success");
      } else if (pending.length === 0) {
        showToast(`${roomName}: Keine weiteren Geräte auszuschalten`, "info");
      }

      if (pending.length > 0 && !includeConfirm) {
        const names = pending.map((p) => p.name).join(", ");
        openConfirmModal({
          title: "Geschützte Geräte im Raum",
          subtitle: roomName,
          message: `Folgende geschützte Geräte ebenfalls ausschalten? ${names}`,
          okLabel: "Ebenfalls ausschalten",
          onConfirm: () => turnOffCurrentRoom(true),
        });
      }
    } catch (err) {
      showToast(`Raum ausschalten fehlgeschlagen: ${err.message}`, "error");
    }
  }

  async function markAllSeen() {
    try {
      const resp = await fetch("./api/devices/mark-seen", { method: "POST" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      state.devices = Array.isArray(data.devices) ? data.devices : state.devices;
      renderDevices();
      showToast("Alle neuen Geräte als gesehen markiert", "success");
    } catch (err) {
      showToast(`Aktion fehlgeschlagen: ${err.message}`, "error");
    }
  }

  async function resyncNames() {
    if (state.resyncing || state.scanning || state.cloudImporting) return;
    state.resyncing = true;
    updateResyncUi();

    try {
      const resp = await fetch("./api/devices/resync-names", { method: "POST" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      if (Array.isArray(data.devices)) {
        state.devices = data.devices;
      }
      if (Array.isArray(data.rooms)) {
        state.rooms = data.rooms;
      }
      const updated = data.updated_count ?? 0;
      if (updated > 0) {
        showToast(
          `Abgleich fertig: ${updated} ${updated === 1 ? "Gerät" : "Geräte"} aktualisiert`,
          "success"
        );
      } else {
        showToast("Alle Standardnamen & Räume sind bereits aktuell", "success");
      }
    } catch (err) {
      showToast(`Abgleich fehlgeschlagen: ${err.message}`, "error");
    } finally {
      state.resyncing = false;
      renderDevices();
    }
  }

  async function importShellyCloud() {
    if (state.cloudImporting || state.scanning || state.resyncing) return;
    state.cloudImporting = true;
    updateResyncUi();

    try {
      const resp = await fetch("./api/devices/import-shelly-cloud", {
        method: "POST",
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      if (Array.isArray(data.devices)) {
        state.devices = data.devices;
      }
      if (Array.isArray(data.rooms)) {
        state.rooms = data.rooms;
      }
      const matched = data.matched_count ?? 0;
      const updated = data.updated_count ?? 0;
      if (updated > 0) {
        showToast(
          `Shelly Cloud: ${updated} ${updated === 1 ? "Gerät" : "Geräte"} aktualisiert (${matched} zugeordnet)`,
          "success"
        );
      } else if (matched > 0) {
        showToast(
          `Shelly Cloud: ${matched} Geräte erkannt — Räume bereits aktuell`,
          "success"
        );
      } else {
        showToast(
          "Shelly Cloud geladen, aber keine passenden lokalen Geräte gefunden",
          "info"
        );
      }
    } catch (err) {
      showToast(`Shelly Cloud Import: ${err.message}`, "error");
    } finally {
      state.cloudImporting = false;
      renderDevices();
    }
  }

  async function toggleFavorite(device) {
    if (state.familyMode || !device) return;
    const nextFav = !Boolean(device.favorite);

    try {
      const resp = await fetch(`./api/devices/${encodeURIComponent(device.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ favorite: nextFav }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      if (data.device) {
        upsertDevice(data.device);
      }
      renderDevices();
    } catch (err) {
      showToast(`Favorit konnte nicht geändert werden: ${err.message}`, "error");
    }
  }

  // Voice & Command Assistant Logic
  function getSpeechRecognitionCtor() {
    return window.SpeechRecognition || window.webkitSpeechRecognition || null;
  }

  function speakReply(text) {
    if (!state.voiceTts || !text || !("speechSynthesis" in window)) return;
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      utter.lang = "de-DE";
      utter.rate = 1.05;
      window.speechSynthesis.speak(utter);
    } catch (_err) {
      // Ignore TTS errors
    }
  }

  function renderVoiceChips() {
    const rooms = computeRooms();
    const suggestions = ["Alle Lichter aus", "Was ist an?", "PV-Status"];
    if (rooms.some((r) => r.toLowerCase().includes("keller"))) {
      suggestions.unshift("Schalte die Lichter im Keller aus");
    } else if (rooms.length > 0) {
      suggestions.unshift(`Schalte ${rooms[0]} aus`);
    }
    elVoiceChips.innerHTML = suggestions
      .map(
        (cmd) =>
          `<button type="button" class="voice-chip" data-voice-cmd="${escapeHtml(cmd)}">${escapeHtml(cmd)}</button>`
      )
      .join("");
  }

  function openVoiceModal() {
    const SpeechCtor = getSpeechRecognitionCtor();
    const canLiveListen = Boolean(SpeechCtor) && window.isSecureContext;

    elVoiceModeHint.textContent = state.geminiConfigured
      ? "Offline-Parser + Gemini KI aktiv"
      : "100 % lokaler Offline-Befehlsparser aktiv";
    elVoiceHttpHint.classList.toggle("hidden", canLiveListen);
    renderVoiceChips();

    elVoiceBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";

    if (canLiveListen) {
      startVoiceListening();
    } else {
      window.setTimeout(() => elVoiceInput.focus(), 80);
    }
  }

  function stopVoiceListening() {
    isListening = false;
    elVoiceMicBtn.classList.remove("listening");
    if (speechRecognition) {
      try {
        speechRecognition.stop();
      } catch (_err) {
        // Ignore
      }
      speechRecognition = null;
    }
  }

  function closeVoiceModal() {
    stopVoiceListening();
    elVoiceBackdrop.classList.add("hidden");
    document.body.style.overflow = "";
  }

  function startVoiceListening() {
    const SpeechCtor = getSpeechRecognitionCtor();
    if (!SpeechCtor || !window.isSecureContext) {
      elVoiceHttpHint.classList.remove("hidden");
      elVoiceInput.focus();
      return;
    }
    if (isListening) {
      stopVoiceListening();
      return;
    }

    const rec = new SpeechCtor();
    rec.lang = "de-DE";
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    speechRecognition = rec;
    isListening = true;
    elVoiceMicBtn.classList.add("listening");

    let finalTranscript = "";
    rec.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const chunk = event.results[i][0].transcript;
        if (event.results[i].isFinal) {
          finalTranscript += chunk;
        } else {
          interim += chunk;
        }
      }
      elVoiceInput.value = (finalTranscript || interim).trim();
    };

    rec.onerror = () => {
      stopVoiceListening();
    };

    rec.onend = () => {
      const spoken = (finalTranscript || elVoiceInput.value).trim();
      stopVoiceListening();
      if (spoken) {
        runVoiceCommand(spoken, false);
      }
    };

    try {
      rec.start();
    } catch (_err) {
      stopVoiceListening();
      elVoiceInput.focus();
    }
  }

  async function runVoiceCommand(text, confirmed = false) {
    const cleaned = (text || "").trim();
    if (!cleaned) return;

    state.pendingVoiceText = cleaned;
    elVoiceSendBtn.disabled = true;
    elVoiceResult.classList.remove("hidden", "error");
    elVoiceSourceTag.textContent = "Verarbeite…";
    elVoiceResultText.textContent = `„${cleaned}“`;
    elVoiceResultActions.classList.add("hidden");
    elVoiceConfirmBtn.classList.add("hidden");
    elVoiceUndoBtn.classList.add("hidden");

    try {
      const resp = await fetch("./api/voice/command", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: cleaned, confirmed }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }

      if (Array.isArray(data.executed)) {
        for (const dev of data.executed) {
          upsertDevice(dev);
        }
        renderDevices();
      }

      elVoiceSourceTag.textContent =
        data.source === "gemini" ? "Gemini KI" : "Lokal Offline";
      elVoiceResultText.textContent = data.reply || "Fertig.";
      elVoiceResult.classList.toggle(
        "error",
        data.status === "unknown" || data.status === "error"
      );

      state.lastUndoActions = Array.isArray(data.undo_actions)
        ? data.undo_actions
        : [];

      const showConfirm = data.status === "confirm";
      const showUndo = state.lastUndoActions.length > 0;
      elVoiceConfirmBtn.classList.toggle("hidden", !showConfirm);
      elVoiceUndoBtn.classList.toggle("hidden", !showUndo);
      elVoiceResultActions.classList.toggle("hidden", !showConfirm && !showUndo);

      if (data.reply) {
        speakReply(data.reply);
      }
    } catch (err) {
      elVoiceSourceTag.textContent = "Fehler";
      elVoiceResult.classList.add("error");
      elVoiceResultText.textContent = err.message || "Befehl fehlgeschlagen.";
    } finally {
      elVoiceSendBtn.disabled = false;
    }
  }

  async function undoLastVoiceCommand() {
    if (!state.lastUndoActions.length) return;
    elVoiceUndoBtn.disabled = true;
    try {
      const resp = await fetch("./api/voice/undo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ actions: state.lastUndoActions }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      if (Array.isArray(data.executed)) {
        for (const dev of data.executed) {
          upsertDevice(dev);
        }
        renderDevices();
      }
      state.lastUndoActions = [];
      elVoiceUndoBtn.classList.add("hidden");
      elVoiceResultActions.classList.add("hidden");
      elVoiceResultText.textContent = `Rückgängig ausgeführt (${data.restored_count ?? 0} Geräte wiederhergestellt).`;
      showToast("Letzte Aktion rückgängig gemacht", "success");
    } catch (err) {
      showToast(`Rückgängig fehlgeschlagen: ${err.message}`, "error");
    } finally {
      elVoiceUndoBtn.disabled = false;
    }
  }

  // Edit Modal Logic
  function renderRoomSuggestions(currentRoom) {
    const existingRooms = Array.from(
      new Set(
        state.devices
          .map((d) => (d.room || "").trim())
          .filter(Boolean)
      )
    ).sort((a, b) => a.localeCompare(b, "de"));

    const chips = [
      `<button type="button" class="room-chip ${!currentRoom ? "selected" : ""}" data-room-pick="">Ohne Raum</button>`,
      ...existingRooms.map(
        (room) =>
          `<button type="button" class="room-chip ${
            currentRoom === room ? "selected" : ""
          }" data-room-pick="${escapeHtml(room)}">${escapeHtml(room)}</button>`
      ),
    ];
    elRoomSuggestions.innerHTML = chips.join("");
  }

  function setSafetySelection(mode) {
    state.editingSafetyMode = mode || "normal";
    if (!elEditSafetySegmented) return;
    for (const btn of elEditSafetySegmented.querySelectorAll(".safety-opt")) {
      btn.classList.toggle("active", btn.dataset.safety === state.editingSafetyMode);
    }
  }

  function setModalError(message) {
    if (!message) {
      elModalError.textContent = "";
      elModalError.classList.add("hidden");
      return;
    }
    elModalError.textContent = message;
    elModalError.classList.remove("hidden");
  }

  function openEditModal(deviceId) {
    const device = state.devices.find((d) => d.id === deviceId);
    if (!device) return;

    state.editingDeviceId = device.id;
    state.deleteArmed = false;
    setModalError("");
    elDeleteDeviceBtn.textContent = "Entfernen";
    elDeleteDeviceBtn.classList.remove("confirming");

    elEditDeviceId.value = device.id;
    elEditName.value = device.name || "";
    elEditRoom.value = device.room || "";
    if (elEditFavorite) {
      elEditFavorite.checked = Boolean(device.favorite);
    }
    elEditVisible.checked = Boolean(device.visible);
    if (elEditSafetyGroup) {
      elEditSafetyGroup.classList.toggle("hidden", !isSwitchable(device));
    }
    setSafetySelection(device.safety_mode || "normal");
    elModalDeviceType.textContent = TYPE_LABELS[device.type] || device.type;

    renderRoomSuggestions((device.room || "").trim());

    const metaItems = [
      { label: "IP-Adresse", value: device.ip || "—" },
      { label: "MAC-Adresse", value: device.mac ? device.mac.toUpperCase() : "—" },
      { label: "Hersteller", value: device.vendor || "Unbekannt" },
      {
        label: "Modell / Firmware",
        value: [device.model, device.firmware].filter(Boolean).join(" · ") || "—",
      },
    ];

    let metaHtml = metaItems
      .map(
        (item) => `<div class="meta-item">
          <span class="meta-label">${escapeHtml(item.label)}</span>
          <span class="meta-value" title="${escapeHtml(item.value)}">${escapeHtml(item.value)}</span>
        </div>`
      )
      .join("");

    if (device.web_url) {
      metaHtml += `<div class="meta-item full">
        <span class="meta-label">Lokale Weboberfläche</span>
        <a class="meta-link" href="${escapeHtml(device.web_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(device.web_url)} ↗</a>
      </div>`;
    }

    elEditMetaCard.innerHTML = metaHtml;
    elModalBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";
  }

  function closeEditModal() {
    state.editingDeviceId = null;
    state.deleteArmed = false;
    setModalError("");
    elModalBackdrop.classList.add("hidden");
    document.body.style.overflow = "";
  }

  async function saveEditForm(event) {
    event.preventDefault();
    setModalError("");
    const deviceId = elEditDeviceId.value;
    const name = elEditName.value.trim();
    const room = elEditRoom.value.trim();
    const favorite = elEditFavorite ? elEditFavorite.checked : false;
    const visible = elEditVisible.checked;
    const safety_mode = state.editingSafetyMode || "normal";

    if (!name) {
      elEditName.focus();
      setModalError("Bitte einen Gerätenamen eingeben.");
      return;
    }

    try {
      const resp = await fetch(`./api/devices/${encodeURIComponent(deviceId)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          room,
          visible,
          favorite,
          safety_mode,
          is_new: false,
        }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      if (data.device) {
        upsertDevice(data.device);
      }
      if (Array.isArray(data.rooms)) {
        state.rooms = data.rooms;
      }
      closeEditModal();
      renderDevices();
      showToast("Änderungen gespeichert", "success");
    } catch (err) {
      const msg = `Speichern fehlgeschlagen: ${err.message}`;
      setModalError(msg);
      showToast(msg, "error");
    }
  }

  async function handleDeleteDevice() {
    const deviceId = state.editingDeviceId;
    if (!deviceId) return;
    setModalError("");

    if (!state.deleteArmed) {
      state.deleteArmed = true;
      elDeleteDeviceBtn.textContent = "Wirklich löschen?";
      elDeleteDeviceBtn.classList.add("confirming");
      return;
    }

    try {
      const resp = await fetch(`./api/devices/${encodeURIComponent(deviceId)}`, {
        method: "DELETE",
      });
      if (!resp.ok) {
        const data = await resp.json().catch(() => ({}));
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      state.devices = state.devices.filter((d) => d.id !== deviceId);
      closeEditModal();
      renderDevices();
      showToast("Gerät entfernt", "success");
    } catch (err) {
      const msg = `Entfernen fehlgeschlagen: ${err.message}`;
      setModalError(msg);
      showToast(msg, "error");
    }
  }

  // Live WebSocket Connection
  function connectWebSocket() {
    if (wsReconnectTimer) {
      clearTimeout(wsReconnectTimer);
      wsReconnectTimer = null;
    }
    if (wsPingTimer) {
      clearInterval(wsPingTimer);
      wsPingTimer = null;
    }

    try {
      ws = new WebSocket(buildWsUrl());
    } catch (_err) {
      updateConnectionUi(false);
      scheduleReconnect();
      return;
    }

    ws.addEventListener("open", () => {
      updateConnectionUi(true);
      wsPingTimer = window.setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ action: "ping" }));
        }
      }, 25000);
    });

    ws.addEventListener("message", (event) => {
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch (_err) {
        return;
      }

      if (msg.type === "init" || msg.type === "devices_sync") {
        if (Array.isArray(msg.devices)) {
          state.devices = msg.devices;
        }
        if (Array.isArray(msg.rooms)) {
          state.rooms = msg.rooms;
        }
        if (typeof msg.scanning === "boolean") {
          state.scanning = msg.scanning;
        }
        if (msg.energy !== undefined) {
          state.energy = msg.energy;
        }
        if (msg.type === "init") {
          applyDefaultFamilyTabIfNeeded();
        }
        renderDevices();
      } else if (msg.type === "device_update" && msg.device) {
        upsertDevice(msg.device);
        renderDevices();
      } else if (msg.type === "energy_update") {
        state.energy = msg.energy || null;
        renderEnergyBar();
      } else if (msg.type === "scan_status") {
        state.scanning = Boolean(msg.scanning);
        updateScanUi();
      } else if (msg.type === "error" && msg.message) {
        showToast(msg.message, "error");
      }
    });

    ws.addEventListener("close", () => {
      updateConnectionUi(false);
      if (wsPingTimer) {
        clearInterval(wsPingTimer);
        wsPingTimer = null;
      }
      scheduleReconnect();
    });

    ws.addEventListener("error", () => {
      try {
        ws.close();
      } catch (_err) {
        // Ignore close errors
      }
    });
  }

  function scheduleReconnect() {
    if (wsReconnectTimer) return;
    wsReconnectTimer = window.setTimeout(() => {
      wsReconnectTimer = null;
      connectWebSocket();
    }, 2500);
  }

  // Event Listeners
  if (elFamilyModeBtn) {
    elFamilyModeBtn.addEventListener("click", toggleFamilyMode);
  }
  if (elOnlyActiveBtn) {
    elOnlyActiveBtn.addEventListener("click", toggleOnlyActive);
  }
  if (elRoomOffBtn) {
    elRoomOffBtn.addEventListener("click", () => turnOffCurrentRoom(false));
  }
  if (elPinFavoritesBtn) {
    elPinFavoritesBtn.addEventListener("click", togglePinFavorites);
  }
  elScanBtn.addEventListener("click", triggerScan);
  elEmptyScanBtn.addEventListener("click", triggerScan);
  elResyncNamesBtn.addEventListener("click", resyncNames);
  if (elShellyCloudBtn) {
    elShellyCloudBtn.addEventListener("click", importShellyCloud);
  }
  elMarkSeenBtn.addEventListener("click", markAllSeen);

  elFilterPills.addEventListener("click", (event) => {
    const pill = event.target.closest(".filter-pill");
    if (!pill) return;
    state.userPickedFilter = true;
    state.activeFilter = pill.dataset.filter || "all";
    renderDevices();
  });

  function handleTileInteraction(target) {
    const favBtn = target.closest(".fav-btn");
    if (favBtn) {
      if (!state.familyMode) {
        const dev = state.devices.find((d) => d.id === favBtn.dataset.favId);
        if (dev) toggleFavorite(dev);
      }
      return;
    }
    const editBtn = target.closest(".edit-btn");
    if (editBtn) {
      if (!state.familyMode) {
        openEditModal(editBtn.dataset.editId);
      }
      return;
    }
    const tile = target.closest(".device-tile");
    if (!tile) return;
    const device = state.devices.find((d) => d.id === tile.dataset.deviceId);
    if (!device) return;

    if (isSwitchable(device)) {
      requestToggleDevice(device);
    } else if (device.web_url) {
      window.open(device.web_url, "_blank", "noopener,noreferrer");
    } else if (!state.familyMode) {
      openEditModal(device.id);
    }
  }

  elDeviceGrid.addEventListener("click", (event) => {
    handleTileInteraction(event.target);
  });

  elDeviceGrid.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const tile = event.target.closest(".device-tile");
    if (!tile || event.target.closest(".edit-btn") || event.target.closest(".fav-btn")) return;
    event.preventDefault();
    handleTileInteraction(tile);
  });

  if (elEditSafetySegmented) {
    elEditSafetySegmented.addEventListener("click", (event) => {
      const opt = event.target.closest(".safety-opt");
      if (!opt) return;
      setSafetySelection(opt.dataset.safety || "normal");
    });
  }

  elRoomSuggestions.addEventListener("click", (event) => {
    const chip = event.target.closest(".room-chip");
    if (!chip) return;
    const picked = chip.dataset.roomPick || "";
    elEditRoom.value = picked;
    renderRoomSuggestions(picked);
  });

  elEditRoom.addEventListener("input", () => {
    renderRoomSuggestions(elEditRoom.value.trim());
  });

  elEditForm.addEventListener("submit", saveEditForm);
  elModalCloseBtn.addEventListener("click", closeEditModal);
  elCancelEditBtn.addEventListener("click", closeEditModal);
  elDeleteDeviceBtn.addEventListener("click", handleDeleteDevice);

  elModalBackdrop.addEventListener("click", (event) => {
    if (event.target === elModalBackdrop) {
      closeEditModal();
    }
  });

  // Confirm Modal Listeners
  elConfirmCloseBtn.addEventListener("click", closeConfirmModal);
  elConfirmCancelBtn.addEventListener("click", closeConfirmModal);
  elConfirmOkBtn.addEventListener("click", () => {
    const fn = state.pendingConfirmAction;
    closeConfirmModal();
    if (typeof fn === "function") fn();
  });
  elConfirmBackdrop.addEventListener("click", (event) => {
    if (event.target === elConfirmBackdrop) closeConfirmModal();
  });

  // Voice Assistant Listeners
  elVoiceFab.addEventListener("click", openVoiceModal);
  elVoiceCloseBtn.addEventListener("click", closeVoiceModal);
  elVoiceBackdrop.addEventListener("click", (event) => {
    if (event.target === elVoiceBackdrop) closeVoiceModal();
  });
  elVoiceMicBtn.addEventListener("click", startVoiceListening);
  elVoiceTtsBtn.addEventListener("click", () => {
    state.voiceTts = !state.voiceTts;
    try {
      window.localStorage.setItem(VOICE_TTS_STORAGE_KEY, state.voiceTts ? "1" : "0");
    } catch (_err) {
      // Ignore
    }
    elVoiceTtsBtn.classList.toggle("active", state.voiceTts);
    elVoiceTtsBtn.setAttribute("aria-pressed", String(state.voiceTts));
    showToast(
      state.voiceTts ? "Sprachausgabe aktiviert" : "Sprachausgabe deaktiviert",
      "info"
    );
  });
  elVoiceForm.addEventListener("submit", (event) => {
    event.preventDefault();
    runVoiceCommand(elVoiceInput.value, false);
  });
  elVoiceChips.addEventListener("click", (event) => {
    const chip = event.target.closest(".voice-chip");
    if (!chip) return;
    const cmd = chip.dataset.voiceCmd || "";
    elVoiceInput.value = cmd;
    runVoiceCommand(cmd, false);
  });
  elVoiceConfirmBtn.addEventListener("click", () => {
    if (state.pendingVoiceText) {
      runVoiceCommand(state.pendingVoiceText, true);
    }
  });
  elVoiceUndoBtn.addEventListener("click", undoLastVoiceCommand);

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (!elConfirmBackdrop.classList.contains("hidden")) {
      closeConfirmModal();
    } else if (!elVoiceBackdrop.classList.contains("hidden")) {
      closeVoiceModal();
    } else if (!elModalBackdrop.classList.contains("hidden")) {
      closeEditModal();
    }
  });

  // Register local Service Worker for standalone offline PWA shell
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker
        .register("./sw.js", { scope: "./" })
        .catch(() => {
          // Ignore registration errors on non-secure HTTP origins without SW support
        });
    });
  }

  // Bootstrap
  initFamilyMode();
  loadDevices();
  connectWebSocket();
})();
