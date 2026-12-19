/* Offline Home Control — Frontend Logic (Strict relative paths for Ingress & direct IP) */

(() => {
  "use strict";

  const ADMIN_UNLOCKED_SESSION_KEY = "ohc_admin_unlocked";
  const FAMILY_LOCK_STORAGE_KEY = "ohc_family_locked";
  const PIN_FAVORITES_STORAGE_KEY = "ohc_pin_favorites";
  const GROUP_BY_CATEGORY_STORAGE_KEY = "ohc_group_by_category";
  const VOICE_TTS_STORAGE_KEY = "ohc_voice_tts";
  const THEME_STORAGE_KEY = "ohc_theme";
  const FONT_SIZE_STORAGE_KEY = "ohc_font_size";

  const state = {
    devices: [],
    rooms: [],
    energy: null,
    geminiConfigured: false,
    activeFilter: "all", // "favorites" | "all" | "new" | "hidden" | "room:<name>" | "cat:<id>"
    onlyActive: false,
    searchOpen: false,
    searchQuery: "",
    groupByCategory: false,
    scanning: false,
    resyncing: false,
    cloudImporting: false,
    familyMode: true,
    familyLocked: false,
    pinFavorites: true,
    voiceTts: false,
    theme: "dark",
    fontSize: "medium",
    userPickedFilter: false,
    wsConnected: false,
    busyIds: new Set(),
    editingDeviceId: null,
    editingSafetyMode: "normal",
    deleteArmed: false,
    pendingConfirmAction: null,
    pendingVoiceText: "",
    lastUndoActions: [],
    pinBuffer: "",
    pinBusy: false,
    activeCameraId: null,
    activeCameraDoorOpenerId: null,
    activeCameraDoorOpenerName: null,
    recordings: [],
    recordingsMeta: null,
    recordingsFilterCameraId: "",
    selectedRecordingFile: null,
    activeRecordingCameras: [],
  };

  let ws = null;
  let wsReconnectTimer = null;
  let wsPingTimer = null;
  let wsFailedAttempts = 0;
  let speechRecognition = null;
  let isListening = false;
  let voiceMediaRecorder = null;
  let voiceMediaStream = null;
  let voiceAudioCtx = null;
  let voiceMaxTimer = null;
  let voiceSilenceInterval = null;
  let voiceCancelAudioUpload = false;
  let cameraWs = null;
  let cameraPc = null;
  let cameraFallbackTimer = null;
  let cameraSnapshotTimer = null;
  let cameraStreamSeq = 0;

  // DOM References
  const elMetaThemeColor = document.getElementById("meta-theme-color");
  const elMenuBtn = document.getElementById("menu-btn");
  const elMenuNewDot = document.getElementById("menu-new-dot");
  const elHeaderViewBtn = document.getElementById("header-view-btn");
  const elHeaderViewTitle = document.getElementById("header-view-title");
  const elSearchToggleBtn = document.getElementById("search-toggle-btn");
  const elHeaderSearchBar = document.getElementById("header-search-bar");
  const elDeviceSearchInput = document.getElementById("device-search-input");
  const elSearchCountBadge = document.getElementById("search-count-badge");
  const elSearchClearBtn = document.getElementById("search-clear-btn");
  const elNavDrawerBackdrop = document.getElementById("nav-drawer-backdrop");
  const elNavDrawer = document.getElementById("nav-drawer");
  const elDrawerCloseBtn = document.getElementById("drawer-close-btn");
  const elDrawerViewsSection = document.getElementById("drawer-views-section");
  const elDrawerViewsToggle = document.getElementById("drawer-views-toggle");
  const elDrawerViewsCount = document.getElementById("drawer-views-count");
  const elDrawerViews = document.getElementById("drawer-views");
  const elDrawerCategoriesSection = document.getElementById("drawer-categories-section");
  const elDrawerCategoriesToggle = document.getElementById("drawer-categories-toggle");
  const elDrawerCategoriesCount = document.getElementById("drawer-categories-count");
  const elDrawerCategories = document.getElementById("drawer-categories");
  const elDrawerRoomsSection = document.getElementById("drawer-rooms-section");
  const elDrawerRoomsToggle = document.getElementById("drawer-rooms-toggle");
  const elDrawerRoomsCount = document.getElementById("drawer-rooms-count");
  const elDrawerRooms = document.getElementById("drawer-rooms");
  const elDrawerSettings = document.getElementById("drawer-settings");
  const elDrawerSettingsToggle = document.getElementById("drawer-settings-toggle");
  const elDrawerSettingsBody = document.getElementById("drawer-settings-body");
  const elDrawerSettingsFwBadge = document.getElementById("drawer-settings-fw-badge");
  const elThemeSegmented = document.getElementById("theme-segmented");
  const elFontSizeSegmented = document.getElementById("font-size-segmented");
  const elAndroidApkDownloadBtn = document.getElementById("android-apk-download-btn");
  const elWindowsExeDownloadBtn = document.getElementById("windows-exe-download-btn");
  const elNativeServerBtn = document.getElementById("native-server-btn");
  const elShellyFwOpenBtn = document.getElementById("shelly-fw-open-btn");
  const elShellyFwBadge = document.getElementById("shelly-fw-badge");
  const elShellyFwBackdrop = document.getElementById("shelly-fw-modal-backdrop");
  const elShellyFwCloseBtn = document.getElementById("shelly-fw-close-btn");
  const elShellyFwHelpBtn = document.getElementById("shelly-fw-help-btn");
  const elShellyFwHelpPanel = document.getElementById("shelly-fw-help-panel");
  const elShellyFwSubtitle = document.getElementById("shelly-fw-modal-subtitle");
  const elShellyFwBody = document.getElementById("shelly-fw-modal-body");
  const elGaOpenBtn = document.getElementById("ga-open-btn");
  const elGaCountBadge = document.getElementById("ga-count-badge");
  const elGaBackdrop = document.getElementById("ga-modal-backdrop");
  const elGaCloseBtn = document.getElementById("ga-close-btn");
  const elGaHelpBtn = document.getElementById("ga-help-btn");
  const elGaHelpPanel = document.getElementById("ga-help-panel");
  const elGaSubtitle = document.getElementById("ga-modal-subtitle");
  const elGaBody = document.getElementById("ga-modal-body");
  const elGaFooter = document.getElementById("ga-footer");
  const elGaFooterStatus = document.getElementById("ga-footer-status");
  const elGaSaveBtn = document.getElementById("ga-save-btn");
  const elCaretakerOpenBtn = document.getElementById("caretaker-open-btn");
  const elCaretakerWarnBadge = document.getElementById("caretaker-warn-badge");
  const elCaretakerBackdrop = document.getElementById("caretaker-modal-backdrop");
  const elCaretakerCloseBtn = document.getElementById("caretaker-close-btn");
  const elCaretakerSubtitle = document.getElementById("caretaker-modal-subtitle");
  const elCaretakerHelpBtn = document.getElementById("caretaker-help-btn");
  const elCaretakerHelpPanel = document.getElementById("caretaker-help-panel");
  const elCaretakerBody = document.getElementById("caretaker-modal-body");
  const elVoiceHelpBtn = document.getElementById("voice-help-btn");
  const elVoiceHelpPanel = document.getElementById("voice-help-panel");
  const elEditHelpBtn = document.getElementById("edit-help-btn");
  const elEditHelpPanel = document.getElementById("edit-help-panel");
  const elRecordingsHelpBtn = document.getElementById("recordings-help-btn");
  const elRecordingsHelpPanel = document.getElementById("recordings-help-panel");
  const elAppHelpOpenBtn = document.getElementById("app-help-open-btn");
  const elAppHelpBackdrop = document.getElementById("app-help-modal-backdrop");
  const elAppHelpCloseBtn = document.getElementById("app-help-close-btn");
  const elAppHelpSubtitle = document.getElementById("app-help-modal-subtitle");
  const elAppHelpSearch = document.getElementById("app-help-search");
  const elAppHelpTabs = document.getElementById("app-help-tabs");
  const elAppHelpBody = document.getElementById("app-help-modal-body");
  const elConnectionStatus = document.getElementById("connection-status");
  const elConnectionDot = document.getElementById("connection-dot");
  const elConnectionLabel = document.getElementById("connection-label");
  const elRecordingsBtn = document.getElementById("recordings-btn");
  const elRecordingsActiveDot = document.getElementById("recordings-active-dot");
  const elFamilyModeBtn = document.getElementById("family-mode-btn");
  const elFamilyToggleIcon = document.getElementById("family-toggle-icon");
  const elFamilyToggleLabel = document.getElementById("family-toggle-label");
  const elScanBtn = document.getElementById("scan-btn");
  const elScanBtnLabel = document.getElementById("scan-btn-label");
  const elScanNewBadge = document.getElementById("scan-new-badge");
  const elEnergyBar = document.getElementById("energy-bar");
  const elContextBar = document.getElementById("context-bar");
  const elContextSummary = document.getElementById("context-summary");
  const elOnlyActiveBtn = document.getElementById("only-active-btn");
  const elOnlyActiveLabel = document.getElementById("only-active-label");
  const elRoomOffBtn = document.getElementById("room-off-btn");
  const elPinFavoritesBtn = document.getElementById("pin-favorites-btn");
  const elGroupByCatBtn = document.getElementById("group-by-cat-btn");
  const elCategoryChipBar = document.getElementById("category-chip-bar");
  const elDragHintPill = document.getElementById("drag-hint-pill");
  const elResyncNamesBtn = document.getElementById("resync-names-btn");
  const elResyncNamesLabel = document.getElementById("resync-names-label");
  const elShellyCloudBtn = document.getElementById("shelly-cloud-btn");
  const elShellyCloudLabel = document.getElementById("shelly-cloud-label");
  const elDoorbellTestBtn = document.getElementById("doorbell-test-btn");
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
  const elEditCategory = document.getElementById("edit-category");
  const elRoomSuggestions = document.getElementById("room-suggestions");
  const elEditFavorite = document.getElementById("edit-favorite");
  const elEditVisible = document.getElementById("edit-visible");
  const elEditSafetyGroup = document.getElementById("edit-safety-group");
  const elEditSafetySegmented = document.getElementById("edit-safety-segmented");
  const elEditPowerstationSafetyGroup = document.getElementById("edit-powerstation-safety-group");
  const elEditAcSafetySegmented = document.getElementById("edit-ac-safety-segmented");
  const elEditDcSafetySegmented = document.getElementById("edit-dc-safety-segmented");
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

  // PIN Modal Refs
  const elPinBackdrop = document.getElementById("pin-modal-backdrop");
  const elPinSheet = document.getElementById("pin-sheet");
  const elPinCloseBtn = document.getElementById("pin-close-btn");
  const elPinDots = document.getElementById("pin-dots");
  const elPinError = document.getElementById("pin-error");
  const elPinKeypad = document.getElementById("pin-keypad");

  // Camera & Silent Doorbell Modal Refs
  const elCameraBackdrop = document.getElementById("camera-modal-backdrop");
  const elCameraDoorbellBanner = document.getElementById("camera-doorbell-banner");
  const elCameraDoorbellTitle = document.getElementById("camera-doorbell-title");
  const elCameraTitle = document.getElementById("camera-modal-title");
  const elCameraSubtitle = document.getElementById("camera-modal-subtitle");
  const elCameraHelpBtn = document.getElementById("camera-help-btn");
  const elCameraCloseBtn = document.getElementById("camera-close-btn");
  const elCameraHelpPanel = document.getElementById("camera-help-panel");
  const elCameraStage = document.getElementById("camera-stage");
  const elCameraVideo = document.getElementById("camera-video");
  const elCameraSnapshot = document.getElementById("camera-snapshot");
  const elCameraLoading = document.getElementById("camera-loading");
  const elCameraLoadingText = document.getElementById("camera-loading-text");
  const elCameraStatusPill = document.getElementById("camera-status-pill");
  const elCameraFitBtn = document.getElementById("camera-fit-btn");
  const elCameraFullscreenStageBtn = document.getElementById("camera-fullscreen-stage-btn");
  const elCameraFullscreenBtn = document.getElementById("camera-fullscreen-btn");
  const elCameraMuteBtn = document.getElementById("camera-mute-btn");
  const elCameraReloadBtn = document.getElementById("camera-reload-btn");
  const elCameraRecordBtn = document.getElementById("camera-record-btn");
  const elCameraGoogleHomeBtn = document.getElementById("camera-google-home-btn");
  const elCameraOpenDoorBtn = document.getElementById("camera-open-door-btn");
  const elCameraAudioNote = document.getElementById("camera-audio-note");

  // Recordings Gallery Modal Refs
  const elRecordingsBackdrop = document.getElementById("recordings-modal-backdrop");
  const elRecordingsCloseBtn = document.getElementById("recordings-close-btn");
  const elRecordingsSummary = document.getElementById("recordings-summary");
  const elRecordingsFilterRow = document.getElementById("recordings-filter-row");
  const elRecordingsPlayerWrap = document.getElementById("recordings-player-wrap");
  const elRecordingsPlayer = document.getElementById("recordings-player");
  const elRecordingsPlayerMeta = document.getElementById("recordings-player-meta");
  const elRecordingsFullscreenBtn = document.getElementById("recordings-fullscreen-btn");
  const elRecordingsDownloadLink = document.getElementById("recordings-download-link");
  const elRecordingsDeleteBtn = document.getElementById("recordings-delete-btn");
  const elRecordingsList = document.getElementById("recordings-list");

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

  // Universal Rich Detail Control Modal Refs
  const elDetailBackdrop = document.getElementById("detail-modal-backdrop");
  const elDetailTitle = document.getElementById("detail-modal-title");
  const elDetailSubtitle = document.getElementById("detail-modal-subtitle");
  const elDetailHelpBtn = document.getElementById("detail-help-btn");
  const elDetailCloseBtn = document.getElementById("detail-close-btn");
  const elDetailHelpPanel = document.getElementById("detail-help-panel");
  const elDetailBody = document.getElementById("detail-modal-body");

  let activeDetailDeviceId = null;
  let longPressTimer = null;
  let longPressTriggered = false;
  let dragState = null;
  let pendingRenderAfterDrag = false;
  let caretakerData = null;
  let caretakerDraft = null;
  let caretakerTab = "checks";
  let caretakerLoading = false;
  let caretakerSaving = false;
  let caretakerDirty = false;
  let caretakerHelpOpen = false;

  const TYPE_LABELS = {
    shelly_gen2: "Shelly (Gen2/3/4 · WebSocket)",
    shelly_gen1: "Shelly (Gen1 · Lokal HTTP)",
    govee_lan: "Govee LED (Lokal LAN · UDP)",
    fronius: "Fronius Wechselrichter",
    http_web: "Lokale Weboberfläche",
    ha_entity: "Home Assistant Entität",
    ha_camera: "Home Assistant Kamera (Live WebRTC)",
    ha_wallbox: "Fronius Wattpilot Wallbox",
    ha_climate: "Heizung / Thermostat",
    ha_powerstation: "Powerstation (Bluetti)",
    ha_pc: "Computer (Wake-on-LAN)",
    ha_smoke: "Rauchmelder (Shelly Plus Smoke)",
    shelly_button: "Shelly Button1 (Taster)",
    ha_caretaker: "Smartphone-Hausmeister",
    ha_system: "Home Assistant Server",
  };

  function isSwitchable(device) {
    if (hasCapability(device, "blu_gateway")) return false;
    return (
      device.type === "shelly_gen1" ||
      device.type === "shelly_gen2" ||
      device.type === "govee_lan" ||
      device.type === "ha_entity"
    );
  }

  function isCamera(device) {
    return device.type === "ha_camera";
  }

  function hasCapability(device, cap) {
    return Array.isArray(device.capabilities) && device.capabilities.includes(cap);
  }

  function hasRichControls(device) {
    if (isCamera(device)) return false;
    if (Array.isArray(device.capabilities) && device.capabilities.length > 0) {
      return true;
    }
    return (
      device.type === "govee_lan" ||
      device.type === "shelly_gen1" ||
      device.type === "shelly_gen2" ||
      device.type === "fronius" ||
      device.type === "ha_wallbox" ||
      device.type === "ha_climate" ||
      device.type === "ha_powerstation" ||
      device.type === "ha_pc" ||
      device.type === "ha_smoke" ||
      device.type === "shelly_button" ||
      device.type === "ha_caretaker" ||
      device.type === "ha_system"
    );
  }

  function opensDetailDirectly(device) {
    return (
      device.type === "fronius" ||
      device.type === "ha_wallbox" ||
      device.type === "ha_climate" ||
      device.type === "ha_powerstation" ||
      device.type === "ha_pc" ||
      device.type === "ha_smoke" ||
      device.type === "shelly_button" ||
      device.type === "ha_caretaker" ||
      device.type === "ha_system" ||
      hasCapability(device, "blu_gateway") ||
      hasCapability(device, "printer_ink") ||
      hasCapability(device, "router_guest_wifi")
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

  function buildCameraWsUrl(deviceId) {
    const resolved = new URL(
      `./ws/camera/${encodeURIComponent(deviceId)}`,
      window.location.href
    );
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
    const model = (device.model || "").toLowerCase();

    if (isCamera(device)) {
      if (
        name.includes("haustür") ||
        name.includes("haustur") ||
        name.includes("klingel") ||
        model.includes("doorbell")
      ) {
        return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <rect x="6" y="2" width="12" height="20" rx="4"/>
          <circle cx="12" cy="9" r="3"/>
          <circle cx="12" cy="17" r="1.5" fill="currentColor"/>
        </svg>`;
      }
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M14.5 7H5a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2h9.5a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2Z"/>
        <path d="m16.5 10.5 4.5-2.5v8l-4.5-2.5"/>
        <circle cx="8" cy="12" r="1.5" fill="currentColor"/>
      </svg>`;
    }

    if (device.type === "ha_wallbox") {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <rect x="4" y="3" width="12" height="18" rx="2"/>
        <path d="M10 8l-2 4h3l-1 4"/>
        <path d="M16 7h2a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/>
      </svg>`;
    }

    if (device.type === "ha_climate") {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M14 14.76V3.5a2.5 2.5 0 0 0-5 0v11.26a4.5 4.5 0 1 0 5 0Z"/>
      </svg>`;
    }

    if (device.type === "ha_powerstation") {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <rect x="2" y="7" width="18" height="11" rx="2"/>
        <path d="M22 11v3"/>
        <path d="M11.5 9.5 9 13h2.5l-1 3 3-4H11l.5-2.5Z" fill="currentColor" stroke="none"/>
      </svg>`;
    }

    if (device.type === "ha_pc") {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <rect x="3" y="4" width="18" height="12" rx="2"/>
        <path d="M8 20h8"/>
        <path d="M12 16v4"/>
      </svg>`;
    }

    if (device.type === "ha_caretaker") {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/>
        <path d="m9 12 2 2 4-4"/>
      </svg>`;
    }

    if (device.type === "ha_system") {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M3 10.5 12 3l9 7.5"/>
        <path d="M5 9.5V20a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9.5"/>
        <circle cx="12" cy="14" r="2"/>
        <path d="M12 16v5"/>
        <path d="M9 17.5 12 15l3 2.5"/>
      </svg>`;
    }

    if (device.type === "ha_smoke") {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <circle cx="12" cy="12" r="9"/>
        <circle cx="12" cy="12" r="5"/>
        <circle cx="12" cy="12" r="1.6" fill="currentColor" stroke="none"/>
        <path d="M12 3v2M12 19v2M3 12h2M19 12h2"/>
      </svg>`;
    }

    if (device.type === "shelly_button") {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <rect x="4" y="4" width="16" height="16" rx="5"/>
        <circle cx="12" cy="12" r="4"/>
        <circle cx="12" cy="12" r="1.2" fill="currentColor" stroke="none"/>
      </svg>`;
    }

    if (device.type === "fronius") {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <circle cx="12" cy="12" r="4"/>
        <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>
      </svg>`;
    }

    if (isSwitchable(device)) {
      if (
        device.type === "govee_lan" ||
        hasCapability(device, "rgb") ||
        hasCapability(device, "brightness") ||
        name.includes("licht") ||
        name.includes("lampe") ||
        name.includes("spot") ||
        name.includes("led") ||
        name.includes("beleuchtung") ||
        name.includes("rgb")
      ) {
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

    if (
      vendor.includes("bambu") ||
      vendor.includes("epson") ||
      name.includes("epson") ||
      name.includes("drucker") ||
      name.includes("printer") ||
      hasCapability(device, "printer_ink")
    ) {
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

  function isDirectLanAccess() {
    const path = window.location.pathname || "";
    if (path.includes("/api/hassio_ingress/")) return false;
    const host = (window.location.hostname || "").toLowerCase();
    return (
      /^192\.168\./.test(host) ||
      /^10\./.test(host) ||
      /^172\.(1[6-9]|2\d|3[01])\./.test(host) ||
      host.endsWith(".local") ||
      host.endsWith(".fritz.box")
    );
  }

  function updateConnectionUi(connected) {
    state.wsConnected = connected;
    if (connected) {
      wsFailedAttempts = 0;
    } else {
      wsFailedAttempts += 1;
    }
    elConnectionDot.classList.toggle("connected", connected);
    elConnectionDot.classList.toggle("disconnected", !connected);
    if (connected) {
      elConnectionLabel.textContent = "Live verbunden";
      if (elConnectionStatus) {
        elConnectionStatus.classList.remove("vpn-hint");
        elConnectionStatus.title = "Echtzeit-Verbindung zum lokalen Server aktiv";
      }
    } else if (wsFailedAttempts >= 1 && isDirectLanAccess()) {
      elConnectionLabel.textContent = "Offline · WireGuard prüfen?";
      if (elConnectionStatus) {
        elConnectionStatus.classList.add("vpn-hint");
        elConnectionStatus.title =
          "Nicht im Heimnetz? Prüfe deinen WireGuard-Tunnel (z. B. WG Tunnel), um unterwegs auf das Heimnetz zuzugreifen.";
      }
    } else {
      elConnectionLabel.textContent = "Verbinde neu…";
      if (elConnectionStatus) {
        elConnectionStatus.classList.remove("vpn-hint");
        elConnectionStatus.title = "Versuche Verbindung wiederherzustellen";
      }
    }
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

  function compareDevices(a, b) {
    const aHas = typeof a.sort_order === "number" && !Number.isNaN(a.sort_order);
    const bHas = typeof b.sort_order === "number" && !Number.isNaN(b.sort_order);
    if (aHas !== bHas) return aHas ? -1 : 1;
    if (aHas && bHas && a.sort_order !== b.sort_order) {
      return a.sort_order - b.sort_order;
    }
    const roomCmp = (a.room || "zzz").localeCompare(b.room || "zzz", "de");
    if (roomCmp !== 0) return roomCmp;
    const nameCmp = (a.name || "").localeCompare(b.name || "", "de");
    if (nameCmp !== 0) return nameCmp;
    return (a.ip || "").localeCompare(b.ip || "", "de");
  }

  function sortDevices(list) {
    return list.slice().sort(compareDevices);
  }

  const DEVICE_CATEGORIES = [
    { id: "light", label: "Licht", shortLabel: "Licht", icon: "💡" },
    { id: "switch", label: "Schalter & Tore", shortLabel: "Schalter", icon: "🔌" },
    { id: "climate", label: "Heizung & Klima", shortLabel: "Heizung", icon: "🌡️" },
    { id: "energy", label: "Energie & Laden", shortLabel: "Energie", icon: "☀️" },
    { id: "camera", label: "Kameras", shortLabel: "Kameras", icon: "📷" },
    { id: "safety", label: "Sicherheit & Taster", shortLabel: "Sicherheit", icon: "🛡️" },
    { id: "network", label: "Netzwerk & Gateways", shortLabel: "Netzwerk", icon: "🌐" },
    { id: "media", label: "Medien, PC & Drucker", shortLabel: "Medien & PC", icon: "🖥️" },
  ];
  const DEVICE_CATEGORY_IDS = new Set(DEVICE_CATEGORIES.map((c) => c.id));

  function getCategoryMeta(catId) {
    return (
      DEVICE_CATEGORIES.find((c) => c.id === catId) ||
      DEVICE_CATEGORIES.find((c) => c.id === "network") ||
      DEVICE_CATEGORIES[0]
    );
  }

  function getDeviceCategory(device) {
    if (!device) return "network";
    const manual = String(device.category || "").trim().toLowerCase();
    if (manual && DEVICE_CATEGORY_IDS.has(manual)) {
      return manual;
    }
    const type = String(device.type || "").toLowerCase();
    if (type === "ha_camera") return "camera";
    if (type === "ha_smoke" || type === "shelly_button" || type === "ha_caretaker") return "safety";
    if (type === "ha_climate") return "climate";
    if (type === "fronius" || type === "ha_wallbox" || type === "ha_powerstation") return "energy";
    if (type === "ha_pc" || hasCapability(device, "printer_ink")) return "media";
    if (hasCapability(device, "blu_gateway") || hasCapability(device, "router_diag")) return "network";
    if (type === "govee_lan" || hasCapability(device, "rgb") || hasCapability(device, "brightness")) {
      return "light";
    }

    const hay = `${device.name || ""} ${device.model || ""} ${device.vendor || ""}`.toLowerCase();
    if (type === "shelly_gen1" || type === "shelly_gen2") {
      if (/(licht|lampe|led|bulb|gu10|leucht|spüle|spule|dunstabzug|spot|decke|wandbeleucht)/.test(hay)) {
        return "light";
      }
      return "switch";
    }

    if (/(rauchmelder|smoke|taster|button|alarm|sirene|sicherheit)/.test(hay)) {
      return "safety";
    }
    if (/(fronius|wattpilot|bluetti|symo|gen\s?24|solar|wechselrichter)/.test(hay)) {
      return "energy";
    }
    if (/(fritz|repeater|dlan|devolo|gateway|router|pi5|home\s?assistant|homeasisstant|unifi|wlan|wifi|mesh)/.test(hay)) {
      return "network";
    }
    if (/(tv|gigatv|nest|hub|mini|echo|sonos|chromecast|drucker|epson|canon|brother|\bpc\b|laptop|kodi|plex)/.test(hay)) {
      return "media";
    }
    return "network";
  }

  function matchesSearchQuery(device, rawQuery) {
    const q = String(rawQuery || "").trim().toLowerCase();
    if (!q) return true;
    const cat = getCategoryMeta(getDeviceCategory(device));
    const isOnline = device.online !== false;
    const isActive = isOnline && device.is_on === true;
    const extra = device.extra || {};
    const detectorTokens =
      device.type === "ha_smoke" && Array.isArray(extra.detectors)
        ? extra.detectors
            .map((det) => `${det.name || ""} ${det.room || ""} ${det.ip || ""} ${det.mac || ""}`)
            .join(" ")
        : "";
    const statusTokens = [
      isOnline ? "online" : "offline",
      isActive ? "aktiv an ein eingeschaltet" : "aus ausgeschaltet",
      device.favorite ? "favorit stern" : "",
      device.is_new ? "neu" : "",
      detectorTokens,
    ].join(" ");
    const haystack = [
      device.name || "",
      device.room || "",
      device.ip || "",
      device.mac || "",
      device.vendor || "",
      device.model || "",
      device.type || "",
      TYPE_LABELS[device.type] || "",
      cat.label,
      cat.shortLabel,
      cat.id,
      statusTokens,
    ]
      .join(" ")
      .toLowerCase();
    return q.split(/\s+/).every((term) => haystack.includes(term));
  }

  function canReorderInCurrentView() {
    if (state.familyMode || state.onlyActive || state.groupByCategory) return false;
    if ((state.searchQuery || "").trim()) return false;
    return (
      state.activeFilter === "favorites" ||
      state.activeFilter === "all" ||
      state.activeFilter.startsWith("room:")
    );
  }

  function getTabBaseDevices() {
    if ((state.searchQuery || "").trim()) {
      const pool =
        state.activeFilter === "hidden" && !state.familyMode
          ? state.devices
          : state.devices.filter((d) => d.visible);
      return sortDevices(pool.filter((d) => matchesSearchQuery(d, state.searchQuery)));
    }
    if (state.activeFilter === "favorites") {
      return sortDevices(
        state.devices.filter((d) => d.visible && Boolean(d.favorite))
      );
    }
    if (state.activeFilter === "all") {
      const visible = state.devices.filter((d) => d.visible);
      if (!state.pinFavorites) {
        return sortDevices(visible);
      }
      return visible.slice().sort((a, b) => {
        const favDiff = Number(Boolean(b.favorite)) - Number(Boolean(a.favorite));
        if (favDiff !== 0) return favDiff;
        return compareDevices(a, b);
      });
    }
    if (state.activeFilter === "new") {
      return sortDevices(state.devices.filter((d) => d.is_new && d.visible));
    }
    if (state.activeFilter === "hidden") {
      return sortDevices(state.devices.filter((d) => !d.visible));
    }
    if (state.activeFilter.startsWith("cat:")) {
      const catId = state.activeFilter.slice(4);
      return sortDevices(
        state.devices.filter((d) => d.visible && getDeviceCategory(d) === catId)
      );
    }
    if (state.activeFilter.startsWith("room:")) {
      const roomName = state.activeFilter.slice(5);
      return sortDevices(
        state.devices.filter(
          (d) => d.visible && (d.room || "").trim() === roomName
        )
      );
    }
    return sortDevices(state.devices.filter((d) => d.visible));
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
      state.groupByCategory = window.localStorage.getItem(GROUP_BY_CATEGORY_STORAGE_KEY) === "1";
      state.voiceTts = window.localStorage.getItem(VOICE_TTS_STORAGE_KEY) === "1";
    } catch (_err) {
      state.pinFavorites = true;
      state.groupByCategory = false;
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

    // Lock flag (?family=1&lock=1) permanently hides the Edit/PIN button on kiosk/family devices
    if (lockVal === "1" || lockVal === "true") {
      state.familyLocked = true;
      try {
        window.localStorage.setItem(FAMILY_LOCK_STORAGE_KEY, "1");
        window.sessionStorage.removeItem(ADMIN_UNLOCKED_SESSION_KEY);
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
        state.familyLocked = window.localStorage.getItem(FAMILY_LOCK_STORAGE_KEY) === "1";
      } catch (_err) {
        state.familyLocked = false;
      }
    }

    // Default: ALWAYS start in Family Mode unless unlocked in the current browser session
    let sessionUnlocked = false;
    try {
      sessionUnlocked = window.sessionStorage.getItem(ADMIN_UNLOCKED_SESSION_KEY) === "1";
    } catch (_err) {
      sessionUnlocked = false;
    }

    if (paramVal === "1" || paramVal === "true" || state.familyLocked) {
      state.familyMode = true;
      try {
        window.sessionStorage.removeItem(ADMIN_UNLOCKED_SESSION_KEY);
      } catch (_err) {
        // Ignore
      }
    } else {
      state.familyMode = !sessionUnlocked;
    }

    applyFamilyModeUi();
  }

  function applyFamilyModeUi() {
    document.body.classList.toggle("family-mode", state.familyMode);
    document.body.classList.toggle("family-locked", state.familyMode && state.familyLocked);
    if (elFamilyModeBtn) {
      const unlocked = !state.familyMode;
      elFamilyModeBtn.classList.toggle("unlocked", unlocked);
      elFamilyModeBtn.classList.toggle("active", false);
      elFamilyModeBtn.setAttribute("aria-pressed", String(unlocked));
      elFamilyModeBtn.title = unlocked
        ? "Zurück zur Familien-Ansicht (Bearbeitung sperren)"
        : "Bearbeitungsansicht per PIN entsperren";
    }
    if (elFamilyToggleLabel) {
      elFamilyToggleLabel.textContent = state.familyMode ? "Bearbeiten" : "Sperren";
    }
    if (elFamilyToggleIcon) {
      elFamilyToggleIcon.innerHTML = state.familyMode
        ? `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <rect x="3" y="11" width="18" height="11" rx="2" ry="2"/>
            <path d="M7 11V7a5 5 0 0 1 10 0v4"/>
          </svg>`
        : `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <rect x="3" y="11" width="18" height="11" rx="2" ry="2"/>
            <path d="M7 11V7a5 5 0 0 1 9.9-1"/>
          </svg>`;
    }
    if (state.familyMode) {
      if (state.activeFilter === "new" || state.activeFilter === "hidden") {
        state.activeFilter = "all";
      }
      if (!elModalBackdrop.classList.contains("hidden")) {
        closeEditModal();
      }
      if (caretakerTab === "settings") {
        caretakerTab = "checks";
      }
      if (elGaBackdrop && !elGaBackdrop.classList.contains("hidden")) {
        closeGoogleAssistantModal();
      }
    }
    if (elCaretakerBackdrop && !elCaretakerBackdrop.classList.contains("hidden")) {
      renderCaretakerModal();
    }
  }

  function lockToFamilyMode() {
    state.familyMode = true;
    try {
      window.sessionStorage.removeItem(ADMIN_UNLOCKED_SESSION_KEY);
    } catch (_err) {
      // Ignore
    }
    state.userPickedFilter = false;
    applyDefaultFamilyTabIfNeeded();
    applyFamilyModeUi();
    renderDevices();
    showToast("Familien-Ansicht aktiv (gesperrt)", "info");
  }

  function unlockAdminMode() {
    state.familyMode = false;
    try {
      window.sessionStorage.setItem(ADMIN_UNLOCKED_SESSION_KEY, "1");
    } catch (_err) {
      // Ignore
    }
    closePinModal();
    applyFamilyModeUi();
    renderDevices();
    showToast("Bearbeitungsansicht entsperrt", "success");
  }

  function toggleFamilyMode() {
    if (state.familyLocked) return;
    if (state.familyMode) {
      openPinModal();
    } else {
      lockToFamilyMode();
    }
  }

  // PIN Unlock Modal Logic
  function renderPinDots() {
    if (!elPinDots) return;
    const count = Math.max(4, Math.min(8, state.pinBuffer.length));
    let html = "";
    for (let i = 0; i < count; i += 1) {
      const filled = i < state.pinBuffer.length;
      html += `<span class="pin-dot ${filled ? "filled" : ""}"></span>`;
    }
    elPinDots.innerHTML = html;
  }

  function setPinError(message) {
    if (!elPinError) return;
    if (!message) {
      elPinError.textContent = "";
      elPinError.classList.add("hidden");
      return;
    }
    elPinError.textContent = message;
    elPinError.classList.remove("hidden");
  }

  function openPinModal() {
    state.pinBuffer = "";
    state.pinBusy = false;
    setPinError("");
    renderPinDots();
    elPinBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";
  }

  function closePinModal() {
    state.pinBuffer = "";
    state.pinBusy = false;
    setPinError("");
    elPinBackdrop.classList.add("hidden");
    if (elCameraBackdrop.classList.contains("hidden")) {
      document.body.style.overflow = "";
    }
  }

  async function verifyPinInput({ silent = false } = {}) {
    if (state.pinBusy || !state.pinBuffer) return;
    state.pinBusy = true;
    const candidate = state.pinBuffer;
    try {
      const resp = await fetch("./api/auth/verify-pin", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin: candidate }),
      });
      if (resp.ok) {
        hapticTap();
        unlockAdminMode();
        return;
      }
      if (!silent) {
        const data = await resp.json().catch(() => ({}));
        setPinError(data.detail || "Falsche PIN.");
        state.pinBuffer = "";
        renderPinDots();
        if (elPinSheet) {
          elPinSheet.classList.remove("pin-shake");
          void elPinSheet.offsetWidth;
          elPinSheet.classList.add("pin-shake");
        }
      }
    } catch (_err) {
      if (!silent) {
        setPinError("PIN-Prüfung fehlgeschlagen — Server nicht erreichbar.");
      }
    } finally {
      state.pinBusy = false;
    }
  }

  function handlePinDigit(digit) {
    if (state.pinBusy || state.pinBuffer.length >= 8) return;
    setPinError("");
    state.pinBuffer += digit;
    renderPinDots();
    // Auto-unlock smoothly on 4 digits (default PIN length), without erroring if user has a longer PIN
    if (state.pinBuffer.length === 4) {
      verifyPinInput({ silent: true });
    }
  }

  function handlePinBackspace() {
    if (state.pinBusy || !state.pinBuffer.length) return;
    setPinError("");
    state.pinBuffer = state.pinBuffer.slice(0, -1);
    renderPinDots();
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

  function getOutdoorTempSource() {
    for (const dev of state.devices) {
      if (dev && dev.extra && typeof dev.extra.outdoor_temp === "number") {
        return { device: dev, temp: dev.extra.outdoor_temp };
      }
    }
    return null;
  }

  function renderEnergyBar() {
    if (!elEnergyBar) return;
    const e = state.energy;
    const outdoor = getOutdoorTempSource();
    if (!e && !outdoor) {
      elEnergyBar.classList.add("hidden");
      elEnergyBar.innerHTML = "";
      return;
    }

    const chips = [];
    if (e && e.pv_w !== null && e.pv_w !== undefined) {
      chips.push(
        `<button type="button" class="energy-chip pv energy-chip-btn" data-open-energy-portal="solar" title="Solar.web-Klon (100 % lokal) öffnen">☀️ PV ${escapeHtml(formatPower(e.pv_w) || "0 W")}</button>`
      );
    }
    if (e && e.load_w !== null && e.load_w !== undefined) {
      chips.push(
        `<button type="button" class="energy-chip energy-chip-btn" data-open-energy-portal="solar" title="Solar.web Live-Energiefluss öffnen">🏠 Haus ${escapeHtml(formatPower(e.load_w) || "0 W")}</button>`
      );
    }
    if (e && e.grid_w !== null && e.grid_w !== undefined) {
      const g = Number(e.grid_w);
      if (g < -5) {
        chips.push(
          `<button type="button" class="energy-chip export energy-chip-btn" data-open-energy-portal="solar" title="Solar.web Live-Energiefluss öffnen">⚡ Einspeisung ${escapeHtml(formatPower(Math.abs(g)))}</button>`
        );
      } else if (g > 5) {
        chips.push(
          `<button type="button" class="energy-chip import energy-chip-btn" data-open-energy-portal="solar" title="Solar.web Live-Energiefluss öffnen">🔌 Netz ${escapeHtml(formatPower(g))}</button>`
        );
      } else {
        chips.push(`<button type="button" class="energy-chip energy-chip-btn" data-open-energy-portal="solar" title="Solar.web Live-Energiefluss öffnen">⚡ Netz 0 W</button>`);
      }
    }
    if (e && e.battery_soc !== null && e.battery_soc !== undefined) {
      chips.push(
        `<button type="button" class="energy-chip battery energy-chip-btn" data-open-energy-portal="solar" title="Solar.web BYD-Speicher & Historie öffnen">🔋 Akku ${escapeHtml(String(Math.round(Number(e.battery_soc))))} %</button>`
      );
    }
    if (outdoor) {
      const tempText = outdoor.temp.toLocaleString("de-DE", {
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
      });
      chips.push(
        `<button type="button" class="energy-chip outdoor energy-chip-btn" data-outdoor-device-id="${escapeHtml(outdoor.device.id)}" title="Außentemperatur (${escapeHtml(outdoor.device.name)}) – tippen für Details">🌡️ Außen ${escapeHtml(tempText)} °C</button>`
      );
    }

    if (chips.length === 0) {
      elEnergyBar.classList.add("hidden");
      return;
    }

    elEnergyBar.innerHTML = chips.join("");
    elEnergyBar.classList.remove("hidden");
  }

  function getNativeAndroidBridge() {
    return window.OfflineHomeAndroid && typeof window.OfflineHomeAndroid.isNativeApp === "function"
      ? window.OfflineHomeAndroid
      : null;
  }

  function getNativeDesktopBridge() {
    return window.OfflineHomeDesktop && typeof window.OfflineHomeDesktop.isNativeApp === "function"
      ? window.OfflineHomeDesktop
      : null;
  }

  function applyTheme(theme, persist = true) {
    const clean = theme === "light" ? "light" : "dark";
    state.theme = clean;
    document.documentElement.setAttribute("data-theme", clean);
    if (elMetaThemeColor) {
      elMetaThemeColor.setAttribute(
        "content",
        clean === "light" ? "#f2f4f8" : "#111318"
      );
    }
    if (elThemeSegmented) {
      elThemeSegmented.querySelectorAll("[data-theme-choice]").forEach((btn) => {
        const isActive = btn.dataset.themeChoice === clean;
        btn.classList.toggle("active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
      });
    }
    const bridge = getNativeAndroidBridge();
    if (bridge && typeof bridge.setTheme === "function") {
      try {
        bridge.setTheme(clean);
      } catch (_err) {
        // Ignore bridge errors
      }
    }
    if (persist) {
      try {
        window.localStorage.setItem(THEME_STORAGE_KEY, clean);
      } catch (_err) {
        // Ignore storage errors
      }
    }
  }

  function applyFontSize(size, persist = true) {
    const clean = size === "small" || size === "large" ? size : "medium";
    state.fontSize = clean;
    document.documentElement.setAttribute("data-font-size", clean);
    if (elFontSizeSegmented) {
      elFontSizeSegmented.querySelectorAll("[data-font-choice]").forEach((btn) => {
        const isActive = btn.dataset.fontChoice === clean;
        btn.classList.toggle("active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
      });
    }
    if (persist) {
      try {
        window.localStorage.setItem(FONT_SIZE_STORAGE_KEY, clean);
      } catch (_err) {
        // Ignore storage errors
      }
    }
  }

  function initDisplayPreferences() {
    let savedTheme = "dark";
    let savedFont = "medium";
    try {
      const t = window.localStorage.getItem(THEME_STORAGE_KEY);
      if (t === "light" || t === "dark") savedTheme = t;
      const fs = window.localStorage.getItem(FONT_SIZE_STORAGE_KEY);
      if (fs === "small" || fs === "medium" || fs === "large") savedFont = fs;
    } catch (_err) {
      // Ignore
    }
    applyTheme(savedTheme, false);
    applyFontSize(savedFont, false);
  }

  function openNavDrawer() {
    if (!elNavDrawerBackdrop) return;
    renderFilterPills();
    elNavDrawerBackdrop.classList.remove("hidden");
    elNavDrawerBackdrop.setAttribute("aria-hidden", "false");
    if (elMenuBtn) elMenuBtn.setAttribute("aria-expanded", "true");
    document.body.style.overflow = "hidden";
  }

  function setDrawerSectionOpen(sectionEl, toggleEl, listEl, open) {
    if (!sectionEl || !toggleEl || !listEl) return;
    const isOpen = Boolean(open);
    sectionEl.classList.toggle("open", isOpen);
    listEl.classList.toggle("hidden", !isOpen);
    toggleEl.setAttribute("aria-expanded", String(isOpen));
  }

  function resetDrawerSectionsToDefault() {
    setDrawerSectionOpen(elDrawerViewsSection, elDrawerViewsToggle, elDrawerViews, true);
    setDrawerSectionOpen(elDrawerCategoriesSection, elDrawerCategoriesToggle, elDrawerCategories, false);
    setDrawerSectionOpen(elDrawerRoomsSection, elDrawerRoomsToggle, elDrawerRooms, false);
    setDrawerSettingsOpen(false);
  }

  function setDrawerSettingsOpen(open) {
    if (!elDrawerSettings || !elDrawerSettingsBody || !elDrawerSettingsToggle) return;
    const isOpen = Boolean(open);
    elDrawerSettings.classList.toggle("open", isOpen);
    elDrawerSettingsBody.classList.toggle("hidden", !isOpen);
    elDrawerSettingsToggle.setAttribute("aria-expanded", String(isOpen));
  }

  function closeNavDrawer() {
    if (!elNavDrawerBackdrop) return;
    elNavDrawerBackdrop.classList.add("hidden");
    elNavDrawerBackdrop.setAttribute("aria-hidden", "true");
    if (elMenuBtn) elMenuBtn.setAttribute("aria-expanded", "false");
    resetDrawerSectionsToDefault();
    document.body.style.overflow = "";
  }

  function getActiveViewTitle() {
    if ((state.searchQuery || "").trim()) {
      return `🔍 Suche`;
    }
    if (state.activeFilter === "favorites") return "★ Favoriten";
    if (state.activeFilter === "all") return "Alle Geräte";
    if (state.activeFilter === "new") return "Neu gefunden";
    if (state.activeFilter === "hidden") return "Ausgeblendet";
    if (state.activeFilter.startsWith("cat:")) {
      const cat = getCategoryMeta(state.activeFilter.slice(4));
      return `${cat.icon} ${cat.label}`;
    }
    if (state.activeFilter.startsWith("room:")) {
      return state.activeFilter.slice(5) || "Offline Home";
    }
    return "Offline Home";
  }

  function getDrawerViewIconSvg(id) {
    if (id === "favorites") {
      return `<svg viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>`;
    }
    if (id === "all") {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg>`;
    }
    if (id === "new") {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2Z"/></svg>`;
    }
    if (id === "hidden") {
      return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94"/><path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19"/><line x1="1" y1="1" x2="23" y2="23"/></svg>`;
    }
    return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-9.5Z"/></svg>`;
  }

  function renderFilterPills() {
    const visibleDevices = state.devices.filter((d) => d.visible);
    const visibleCount = visibleDevices.length;
    const favCount = visibleDevices.filter((d) => Boolean(d.favorite)).length;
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

    if (elHeaderViewTitle) {
      elHeaderViewTitle.textContent = getActiveViewTitle();
    }
    if (elMenuNewDot) {
      elMenuNewDot.classList.toggle("hidden", state.familyMode || newCount === 0);
    }

    const viewItems = [
      {
        id: "favorites",
        label: "Favoriten",
        count: favCount,
        highlight: false,
        extraClass: "favorites-item",
      },
      {
        id: "all",
        label: "Alle Geräte",
        count: visibleCount,
        highlight: false,
        extraClass: "",
      },
    ];
    if (!state.familyMode) {
      viewItems.push(
        {
          id: "new",
          label: "Neu gefunden",
          count: newCount,
          highlight: newCount > 0,
          extraClass: "",
        },
        {
          id: "hidden",
          label: "Ausgeblendet",
          count: hiddenCount,
          highlight: false,
          extraClass: "",
        }
      );
    }

    if (elDrawerViews) {
      if (elDrawerViewsCount) {
        elDrawerViewsCount.textContent = String(viewItems.length);
      }
      if (elDrawerViewsSection) {
        const isViewActive = viewItems.some((item) => state.activeFilter === item.id);
        elDrawerViewsSection.classList.toggle("has-active-child", isViewActive);
      }
      elDrawerViews.innerHTML = viewItems
        .map((item) => {
          const isActive = state.activeFilter === item.id;
          return `<button
            type="button"
            role="tab"
            aria-selected="${isActive}"
            class="drawer-nav-item ${item.extraClass} ${isActive ? "active" : ""}"
            data-filter="${escapeHtml(item.id)}"
          >
            <span class="drawer-item-left">
              <span class="drawer-item-icon" aria-hidden="true">${getDrawerViewIconSvg(item.id)}</span>
              <span class="drawer-item-label">${escapeHtml(item.label)}</span>
            </span>
            <span class="drawer-item-right">
              <span class="drawer-count ${item.highlight ? "highlight" : ""}">${item.count}</span>
            </span>
          </button>`;
        })
        .join("");
    }

    // Build live category counts & render both Drawer Categories and Horizontal Category Chip Bar
    const catBuckets = DEVICE_CATEGORIES.map((cat) => {
      const list = visibleDevices.filter((d) => getDeviceCategory(d) === cat.id);
      const hasActive = list.some(
        (d) => isSwitchable(d) && d.online !== false && d.is_on === true
      );
      return { ...cat, count: list.length, hasActive };
    }).filter((c) => c.count > 0);

    if (state.activeFilter.startsWith("cat:")) {
      const activeCat = state.activeFilter.slice(4);
      if (!catBuckets.some((c) => c.id === activeCat)) {
        state.activeFilter = "all";
      }
    }

    if (elDrawerCategoriesSection && elDrawerCategories) {
      elDrawerCategoriesSection.classList.toggle("hidden", catBuckets.length === 0);
      elDrawerCategoriesSection.classList.toggle(
        "has-active-child",
        state.activeFilter.startsWith("cat:")
      );
      if (elDrawerCategoriesCount) {
        elDrawerCategoriesCount.textContent = String(catBuckets.length);
      }
      elDrawerCategories.innerHTML = catBuckets
        .map((cat) => {
          const filterId = `cat:${cat.id}`;
          const isActive = state.activeFilter === filterId;
          const activeDotHtml = cat.hasActive
            ? `<span class="drawer-room-active-dot" title="Mindestens ein Gerät eingeschaltet"></span>`
            : "";
          return `<button
            type="button"
            role="tab"
            aria-selected="${isActive}"
            class="drawer-nav-item ${isActive ? "active" : ""}"
            data-filter="${escapeHtml(filterId)}"
          >
            <span class="drawer-item-left">
              <span class="drawer-item-icon drawer-cat-emoji" aria-hidden="true">${cat.icon}</span>
              <span class="drawer-item-label">${escapeHtml(cat.label)}</span>
            </span>
            <span class="drawer-item-right">
              ${activeDotHtml}
              <span class="drawer-count">${cat.count}</span>
            </span>
          </button>`;
        })
        .join("");
    }

    if (elCategoryChipBar) {
      const showChipBar =
        !(state.searchQuery || "").trim() &&
        catBuckets.length > 1 &&
        (state.activeFilter === "all" || state.activeFilter.startsWith("cat:"));
      elCategoryChipBar.classList.toggle("hidden", !showChipBar);
      if (showChipBar) {
        const allChip = `<button
          type="button"
          role="tab"
          aria-selected="${state.activeFilter === "all"}"
          class="cat-chip ${state.activeFilter === "all" ? "active" : ""}"
          data-cat-filter="all"
        ><span>Alle</span><span class="cat-chip-cnt">${visibleCount}</span></button>`;
        const catChips = catBuckets
          .map((cat) => {
            const filterId = `cat:${cat.id}`;
            const isActive = state.activeFilter === filterId;
            return `<button
              type="button"
              role="tab"
              aria-selected="${isActive}"
              class="cat-chip ${isActive ? "active" : ""} ${cat.hasActive ? "has-active" : ""}"
              data-cat-filter="${escapeHtml(filterId)}"
            ><span aria-hidden="true">${cat.icon}</span><span>${escapeHtml(cat.shortLabel)}</span><span class="cat-chip-cnt">${cat.count}</span></button>`;
          })
          .join("");
        elCategoryChipBar.innerHTML = allChip + catChips;
      }
    }

    if (elDrawerRoomsSection && elDrawerRooms) {
      elDrawerRoomsSection.classList.toggle("hidden", rooms.length === 0);
      elDrawerRoomsSection.classList.toggle(
        "has-active-child",
        state.activeFilter.startsWith("room:")
      );
      if (elDrawerRoomsCount) {
        elDrawerRoomsCount.textContent = String(rooms.length);
      }
      elDrawerRooms.innerHTML = rooms
        .map((room) => {
          const filterId = `room:${room}`;
          const isActive = state.activeFilter === filterId;
          const roomDevices = visibleDevices.filter((d) => (d.room || "").trim() === room);
          const hasActiveSwitch = roomDevices.some(
            (d) => isSwitchable(d) && d.online !== false && d.is_on === true
          );
          const activeDotHtml = hasActiveSwitch
            ? `<span class="drawer-room-active-dot" title="Mindestens ein Gerät eingeschaltet"></span>`
            : "";
          return `<button
            type="button"
            role="tab"
            aria-selected="${isActive}"
            class="drawer-nav-item ${isActive ? "active" : ""}"
            data-filter="${escapeHtml(filterId)}"
          >
            <span class="drawer-item-left">
              <span class="drawer-item-icon" aria-hidden="true">${getDrawerViewIconSvg("room")}</span>
              <span class="drawer-item-label">${escapeHtml(room)}</span>
            </span>
            <span class="drawer-item-right">
              ${activeDotHtml}
              <span class="drawer-count">${roomDevices.length}</span>
            </span>
          </button>`;
        })
        .join("");
    }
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
    const isSearching = Boolean((state.searchQuery || "").trim());
    const showMarkSeen = !isSearching && state.activeFilter === "new" && newCount > 0;
    const showPinFavorites =
      !isSearching && state.activeFilter === "all" && favCount > 0 && !state.onlyActive && !state.groupByCategory;
    const showGroupToggle =
      filteredDevices.length > 1 &&
      !state.activeFilter.startsWith("cat:") &&
      state.activeFilter !== "new" &&
      state.activeFilter !== "hidden";
    const hasAnyDevices = state.devices.length > 0;

    if (elSearchCountBadge) {
      elSearchCountBadge.classList.toggle("hidden", !isSearching);
      if (isSearching) {
        elSearchCountBadge.textContent = `${filteredDevices.length} ${filteredDevices.length === 1 ? "Treffer" : "Treffer"}`;
      }
    }

    const switchables = baseDevices.filter(isSwitchable);
    const activeCount = switchables.filter(
      (d) => d.online !== false && d.is_on === true
    ).length;
    const turnableOffInRoom =
      !isSearching &&
      (state.activeFilter.startsWith("room:") || state.activeFilter.startsWith("cat:")) &&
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
      if (state.activeFilter.startsWith("cat:")) {
        const cm = getCategoryMeta(state.activeFilter.slice(4));
        elRoomOffBtn.textContent = `${cm.shortLabel} aus`;
      } else {
        elRoomOffBtn.textContent = "Raum ausschalten";
      }
    }

    if (elPinFavoritesBtn) {
      elPinFavoritesBtn.classList.toggle("hidden", !showPinFavorites);
      elPinFavoritesBtn.classList.toggle("active", state.pinFavorites);
      elPinFavoritesBtn.setAttribute("aria-pressed", String(state.pinFavorites));
    }

    if (elGroupByCatBtn) {
      elGroupByCatBtn.classList.toggle("hidden", !showGroupToggle);
      elGroupByCatBtn.classList.toggle("active", state.groupByCategory);
      elGroupByCatBtn.setAttribute("aria-pressed", String(state.groupByCategory));
    }

    if (elDragHintPill) {
      const showDragHint = canReorderInCurrentView() && filteredDevices.length > 1;
      elDragHintPill.classList.toggle("hidden", !showDragHint);
    }

    elResyncNamesBtn.classList.toggle("hidden", state.familyMode || !hasAnyDevices);
    if (elShellyCloudBtn) {
      elShellyCloudBtn.classList.toggle("hidden", state.familyMode || !hasAnyDevices);
    }
    if (elDoorbellTestBtn) {
      const hasCameras = state.devices.some(isCamera);
      elDoorbellTestBtn.classList.toggle("hidden", state.familyMode || !hasCameras);
    }
    updateResyncUi();
    elMarkSeenBtn.classList.toggle("hidden", !showMarkSeen);
    elContextBar.classList.remove("hidden");
  }

  function updateRecordingsHeaderUi() {
    if (!elRecordingsBtn) return;
    const hasCameras = state.devices.some(isCamera);
    elRecordingsBtn.classList.toggle("hidden", !hasCameras);
    if (elRecordingsActiveDot) {
      elRecordingsActiveDot.classList.toggle(
        "hidden",
        state.activeRecordingCameras.length === 0
      );
    }
  }

  function getBydBalancingInfo(cal) {
    if (!cal || typeof cal !== "object" || !cal.active) {
      return { active: false };
    }
    const statusStr = String(cal.status || "");
    const statusLow = statusStr.toLowerCase();
    const isNachlauf =
      Boolean(cal.balancing_nachlauf) ||
      statusLow.includes("nachlauf") ||
      (statusLow.includes("balancing") && statusLow.includes("entladesperre"));
    if (!isNachlauf) {
      return { active: false };
    }
    const durationS =
      typeof cal.balancing_duration_s === "number" && cal.balancing_duration_s > 0
        ? cal.balancing_duration_s
        : 1800;
    const durationMin = Math.round(durationS / 60);
    let remainingS = null;
    let endsAtLabel = "";
    if (cal.balancing_ends_at) {
      const endsMs = Date.parse(String(cal.balancing_ends_at));
      if (!Number.isNaN(endsMs)) {
        remainingS = Math.max(0, Math.round((endsMs - Date.now()) / 1000));
        endsAtLabel = new Date(endsMs).toLocaleTimeString("de-DE", {
          hour: "2-digit",
          minute: "2-digit",
        });
      }
    }
    if (remainingS === null && typeof cal.balancing_remaining_s === "number") {
      remainingS = Math.max(0, Math.round(cal.balancing_remaining_s));
    }
    const remainingMin =
      remainingS === null
        ? null
        : remainingS === 0
          ? 0
          : Math.max(1, Math.ceil(remainingS / 60));
    const elapsedPct =
      remainingS !== null && durationS > 0
        ? Math.max(0, Math.min(100, Math.round(((durationS - remainingS) / durationS) * 100)))
        : null;
    return {
      active: true,
      remainingS,
      remainingMin,
      durationMin,
      elapsedPct,
      endsAtLabel,
    };
  }

  function renderDevices() {
    if (dragState && dragState.active) {
      pendingRenderAfterDrag = true;
      return;
    }
    updateScanUi();
    updateCaretakerBadge();
    updateRecordingsHeaderUi();
    renderEnergyBar();
    renderFilterPills();

    const baseDevices = getTabBaseDevices();
    const filtered = getFilteredDevices();
    renderContextBar(baseDevices, filtered);
    elDeviceGrid.classList.toggle(
      "is-reorderable",
      canReorderInCurrentView() && filtered.length > 1
    );

    if (filtered.length === 0) {
      elDeviceGrid.classList.remove("is-grouped");
      elDeviceGrid.innerHTML = "";
      elEmptyState.classList.remove("hidden");

      if ((state.searchQuery || "").trim()) {
        elEmptyTitle.textContent = "Keine Treffer gefunden";
        elEmptyDesc.textContent = `Kein Gerät passt zu „${state.searchQuery.trim()}“. Versuche einen anderen Namen, Raum, eine IP oder „offline“ / „aktiv“.`;
        elEmptyScanBtn.classList.add("hidden");
      } else if (state.onlyActive) {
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

    const renderTileHtml = (device) => {
        const switchable = isSwitchable(device);
        const camera = isCamera(device);
        const isOnline = device.online !== false;
        const extra = device.extra || {};
        const isOn =
          (switchable ||
            device.type === "ha_wallbox" ||
            device.type === "ha_powerstation" ||
            device.type === "ha_pc") &&
          isOnline &&
          device.is_on === true;
        const isBusy = state.busyIds.has(device.id);
        const isFav = Boolean(device.favorite);
        const safetyMode = device.safety_mode || "normal";

        const tileClasses = ["device-tile"];
        if (isOn) tileClasses.push("is-on");
        if (camera) tileClasses.push("type-camera");
        else if (device.type === "fronius") {
          tileClasses.push("type-fronius");
          if (extra.byd && extra.byd.calibration && extra.byd.calibration.active) {
            tileClasses.push("is-calibrating");
          }
        }
        else if (device.type === "ha_wallbox") tileClasses.push("type-wallbox");
        else if (device.type === "ha_climate") tileClasses.push("type-climate");
        else if (device.type === "ha_powerstation") tileClasses.push("type-powerstation");
        else if (device.type === "ha_pc") {
          tileClasses.push("type-pc");
          if (!isOn && extra.pc_state === "standby") tileClasses.push("is-standby");
        }
        else if (device.type === "ha_smoke") {
          tileClasses.push("type-smoke");
          if ((extra.alarm_count || 0) > 0) tileClasses.push("is-alarm");
          else if (
            (extra.low_battery_count || 0) > 0 ||
            (extra.offline_count || 0) > 0 ||
            (extra.mute_count || 0) > 0
          ) {
            tileClasses.push("is-warn");
          }
        }
        else if (device.type === "shelly_button") {
          tileClasses.push("type-button");
          if (extra.button_color === "white") tileClasses.push("is-button-white");
          else if (extra.button_color === "black") tileClasses.push("is-button-black");
          if (extra.low_battery) tileClasses.push("is-warn");
        }
        else if (device.type === "ha_caretaker") {
          tileClasses.push("type-caretaker");
          const sev = extra.enabled === false ? "paused" : (extra.overall_severity || "ok");
          tileClasses.push(`is-${sev}`);
        }
        else if (device.type === "ha_system") {
          tileClasses.push("type-ha-system");
          const sev = !isOnline ? "error" : (extra.overall_severity || "ok");
          tileClasses.push(`is-${sev}`);
        }
        else if (!switchable) tileClasses.push("type-web");
        if (
          (device.type === "shelly_gen1" || device.type === "shelly_gen2") &&
          extra.door_sensor_present &&
          extra.door_open === true
        ) {
          tileClasses.push("is-door-open");
        }
        if (!isOnline) tileClasses.push("is-offline");
        if (isBusy) tileClasses.push("is-busy");
        if (switchable && safetyMode === "readonly") tileClasses.push("is-readonly");

        const subtitle =
          (device.room && device.room.trim()) ||
          device.vendor ||
          device.ip ||
          "Lokal";

        let statePrefixHtml = "";
        let stateLabel = "";
        let rightBadgeHtml = "";

        if (camera) {
          stateLabel = isOnline ? "Live-Ansicht" : "Offline";
        } else if (device.type === "ha_wallbox") {
          const wbMode = extra.mode || "Standard";
          const carSt = (extra.car_state || "").toLowerCase();
          stateLabel = !isOnline
            ? "Offline"
            : isOn || carSt === "charging"
              ? `${wbMode} · Lädt`
              : `${wbMode} · Bereit`;
          if (typeof extra.day_kwh === "number" && extra.day_kwh > 0) {
            rightBadgeHtml = `<span class="tile-power">${extra.day_kwh.toLocaleString("de-DE", { maximumFractionDigits: 1 })} kWh</span>`;
          }
        } else if (device.type === "ha_climate") {
          const curT = typeof extra.current_temp === "number" ? extra.current_temp : null;
          const tgtT = typeof extra.target_temp === "number" ? extra.target_temp : null;
          if (hasCapability(device, "water_heater")) {
            const parts = [];
            if (typeof extra.flow_temp === "number") {
              parts.push(`Vorl. ${extra.flow_temp.toLocaleString("de-DE", { maximumFractionDigits: 0 })} °C`);
            }
            if (typeof extra.ww_current_temp === "number") {
              parts.push(`WW ${extra.ww_current_temp.toLocaleString("de-DE", { maximumFractionDigits: 1 })} °C`);
            }
            stateLabel = parts.length ? parts.join(" · ") : (tgtT !== null ? `Ziel ${tgtT} °C` : "Bereit");
            if (typeof extra.elec_power_w === "number" && extra.elec_power_w > 25) {
              rightBadgeHtml = `<span class="tile-power" title="Elektrische Leistung">${escapeHtml(formatPower(extra.elec_power_w))}</span>`;
            } else if (typeof extra.cop_day === "number" && extra.cop_day > 0) {
              rightBadgeHtml = `<span class="tile-power" title="Tages-COP">COP ${extra.cop_day.toLocaleString("de-DE", { maximumFractionDigits: 1 })}</span>`;
            } else if (typeof extra.outdoor_temp === "number") {
              rightBadgeHtml = `<span class="tile-power">${extra.outdoor_temp.toLocaleString("de-DE", { maximumFractionDigits: 1 })} °C</span>`;
            }
          } else if (
            extra.is_blu_trv ||
            extra.blu_trv_id !== undefined ||
            String(device.id || "").toLowerCase().includes("blutrv")
          ) {
            const curStr = curT !== null ? curT.toLocaleString("de-DE", { maximumFractionDigits: 1 }) : "–";
            const tgtStr = tgtT !== null ? tgtT.toLocaleString("de-DE", { maximumFractionDigits: 1 }) : "–";
            if (extra.window_open === true) {
              stateLabel = `🪟 Offen · ${curStr} → ${tgtStr} °C`;
              rightBadgeHtml = `<span class="tile-power trv-badge-warn" title="Fenster geöffnet">🪟 Offen</span>`;
            } else if (extra.boost_active) {
              stateLabel = `🚀 Boost · ${curStr} °C`;
              rightBadgeHtml = `<span class="tile-power trv-badge-boost" title="Boost aktiv (100 % Ventilöffnung)">🚀 Boost</span>`;
            } else {
              stateLabel = curT !== null && tgtT !== null ? `${curStr} → ${tgtStr} °C` : `Ziel ${tgtStr} °C`;
              if (typeof extra.valve_pct === "number") {
                const lockPref = extra.child_lock ? "🔒 " : "";
                const heatPref = extra.valve_pct > 0 ? "🔥 " : "";
                rightBadgeHtml = `<span class="tile-power ${extra.valve_pct > 0 ? "trv-badge-heat" : ""}" title="Ventilstellung${extra.child_lock ? " · Tastensperre aktiv" : ""}">${lockPref}${heatPref}${extra.valve_pct} %</span>`;
              }
            }
          } else if (curT !== null && tgtT !== null) {
            stateLabel = `${curT.toLocaleString("de-DE", { maximumFractionDigits: 1 })} → ${tgtT.toLocaleString("de-DE", { maximumFractionDigits: 1 })} °C`;
          } else if (tgtT !== null) {
            stateLabel = `Ziel ${tgtT.toLocaleString("de-DE", { maximumFractionDigits: 1 })} °C`;
          } else {
            stateLabel = extra.hvac_mode || "Bereit";
          }
        } else if (device.type === "ha_powerstation") {
          const soc = typeof extra.soc_pct === "number" ? `${extra.soc_pct} %` : "—";
          stateLabel = `🔋 ${soc}${extra.ac_on ? " · AC" : ""}${extra.dc_on ? " · DC" : ""}`;
        } else if (device.type === "ha_pc") {
          stateLabel = !isOnline
            ? "Offline"
            : isOn
              ? "Online · An"
              : extra.pc_state === "standby"
                ? "🌙 Standby"
                : "Aus";
        } else if (hasCapability(device, "printer_ink")) {
          stateLabel = extra.printer_status ? String(extra.printer_status).replace("Druckerstatus ", "") : "Drucker";
          const inks = [
            { val: extra.ink_black, col: "#334155" },
            { val: extra.ink_cyan, col: "#06b6d4" },
            { val: extra.ink_magenta, col: "#ec4899" },
            { val: extra.ink_yellow, col: "#eab308" },
          ].filter((x) => typeof x.val === "number");
          if (inks.length) {
            rightBadgeHtml = `<span class="tile-ink-dots" title="Tintenstände C/M/Y/K">${inks
              .map(
                (i) =>
                  `<span class="ink-dot" style="background:${i.col};opacity:${Math.max(0.25, i.val / 100)}"></span>`
              )
              .join("")}</span>`;
          }
        } else if (hasCapability(device, "router_guest_wifi")) {
          const fmtRate = (kbs) => {
            if (typeof kbs !== "number") return null;
            if (kbs >= 1000) return `${(kbs / 1000).toLocaleString("de-DE", { maximumFractionDigits: 1 })} MB/s`;
            return `${Math.round(kbs)} kB/s`;
          };
          const dStr = fmtRate(extra.down_kbs);
          const uStr = fmtRate(extra.up_kbs);
          if (dStr || uStr) {
            stateLabel = `↓ ${dStr || "0 kB/s"} · ↑ ${uStr || "0 kB/s"}`;
          } else {
            stateLabel = extra.guest_wifi_on ? "Gast-WLAN: An" : "Gast-WLAN: Aus";
          }
          if (typeof extra.cpu_temp_c === "number") {
            rightBadgeHtml = `<span class="tile-power" title="FRITZ!Box CPU-Temperatur">CPU ${extra.cpu_temp_c} °C</span>`;
          }
        } else if (switchable) {
          if (!isOnline) {
            stateLabel = "Offline";
          } else if (device.is_on === true) {
            const bright =
              typeof extra.brightness === "number" &&
              (hasCapability(device, "brightness") || device.type === "govee_lan")
                ? ` · ${extra.brightness} %`
                : "";
            stateLabel = `An${bright}`;
            if (Array.isArray(extra.rgb) && extra.rgb.length === 3) {
              const [r, g, b] = extra.rgb;
              statePrefixHtml = `<span class="tile-color-dot" style="background:rgb(${r},${g},${b})" aria-hidden="true"></span>`;
            }
          } else if (device.is_on === false) {
            stateLabel = extra.door_sensor_present
              ? (extra.door_open ? "🔓 Tor OFFEN" : "🔒 Geschlossen")
              : "Aus";
          } else {
            stateLabel = extra.door_sensor_present
              ? (extra.door_open ? "🔓 Tor OFFEN" : "🔒 Geschlossen")
              : "Bereit";
          }
          if (isOnline && typeof extra.timer_remaining === "number" && extra.timer_remaining > 0) {
            const mins = Math.max(1, Math.ceil(extra.timer_remaining / 60));
            rightBadgeHtml = `<span class="tile-timer-badge">⏱ ${mins}m</span>`;
          } else if (isOnline && typeof extra.sensor_temp_c === "number") {
            const tStr = `${extra.sensor_temp_c.toLocaleString("de-DE", { maximumFractionDigits: 1 })} °C`;
            const hStr =
              typeof extra.sensor_humidity_pct === "number"
                ? ` · ${Math.round(extra.sensor_humidity_pct)} %`
                : "";
            rightBadgeHtml = `<span class="tile-power" title="Externer Shelly Add-On Sensor">${escapeHtml(tStr + hStr)}</span>`;
          }
        } else if (device.type === "fronius") {
          const socNum = typeof extra.battery_soc === "number" ? Math.round(extra.battery_soc) : null;
          const battW = typeof extra.battery_w === "number" ? extra.battery_w : null;
          const balInfo = getBydBalancingInfo(extra.byd && extra.byd.calibration);
          const manualBlock = Boolean(
            !balInfo.active &&
              !(extra.byd && extra.byd.calibration && extra.byd.calibration.active) &&
              extra.byd &&
              extra.byd.controls &&
              extra.byd.controls.discharge_block_active
          );
          if (socNum !== null) {
            if (battW !== null && Math.abs(battW) > 15) {
              stateLabel = `${socNum} % · ${battW < 0 ? "+" : "−"}${formatPower(Math.abs(battW))}`;
            } else if (balInfo.active || manualBlock) {
              stateLabel = `${socNum} % · 🔒 Entladesperre`;
            } else {
              stateLabel = `${socNum} %`;
            }
          } else {
            stateLabel = "Solar";
          }
          const pvVal = formatPower(extra.pv_w ?? device.power_w ?? 0);
          if (isOnline && pvVal !== null) {
            rightBadgeHtml = `<span class="tile-power" title="Aktuelle PV-Erzeugung">PV ${escapeHtml(pvVal)}</span>`;
          }
        } else if (device.type === "ha_smoke") {
          const total = typeof extra.total_count === "number" ? extra.total_count : (Array.isArray(extra.detectors) ? extra.detectors.length : 0);
          const okCnt = typeof extra.ok_count === "number" ? extra.ok_count : total;
          const alarmCnt = extra.alarm_count || 0;
          const offCnt = extra.offline_count || 0;
          const lowCnt = extra.low_battery_count || 0;
          if (alarmCnt > 0) {
            stateLabel = `🔥 RAUCHALARM (${alarmCnt})`;
          } else if (offCnt > 0 || lowCnt > 0) {
            stateLabel = `${okCnt}/${total} OK`;
          } else if (total > 0) {
            stateLabel = `Alle ${total} OK`;
          } else {
            stateLabel = "Aktiv";
          }
          if (typeof extra.min_battery_pct === "number") {
            const isLow = extra.min_battery_pct < 20;
            rightBadgeHtml = `<span class="tile-power ${isLow ? "is-low-bat" : ""}" title="Niedrigster Batteriestand aller Rauchmelder">${isLow ? "🪫" : "🔋"} Min. ${extra.min_battery_pct} %</span>`;
          } else if (total > 0) {
            rightBadgeHtml = `<span class="tile-power" title="Anzahl überwachter Rauchmelder">${total} Melder</span>`;
          }
        } else if (device.type === "shelly_button") {
          const batPct = typeof extra.battery_pct === "number" ? extra.battery_pct : null;
          if (extra.charger) {
            stateLabel = "⚡ USB-Laden";
          } else if (extra.awake) {
            stateLabel = "Wach · Aktiv";
          } else if (extra.last_event_label) {
            stateLabel = `Schlafmodus · ${extra.last_event_label}`;
          } else {
            stateLabel = "Schlafmodus";
          }
          if (batPct !== null) {
            const isLow = Boolean(extra.low_battery || batPct < 20);
            rightBadgeHtml = `<span class="tile-power ${isLow ? "is-low-bat" : ""}" title="Batteriestand">${isLow ? "🪫" : "🔋"} ${batPct} %</span>`;
          } else if (device.ip) {
            rightBadgeHtml = `<span class="tile-power">${escapeHtml(device.ip)}</span>`;
          }
        } else if (device.type === "ha_caretaker") {
          stateLabel = extra.summary || (extra.enabled === false ? "Pausiert" : "Bereit");
          const totalP = typeof extra.presence_total_count === "number" ? extra.presence_total_count : 0;
          const homeP = typeof extra.presence_home_count === "number" ? extra.presence_home_count : 0;
          if (totalP > 0) {
            rightBadgeHtml = extra.all_away
              ? `<span class="tile-power" title="Alle Familien-Smartphones abwesend">🌙 Abwesend</span>`
              : `<span class="tile-power" title="Aktuell anwesende Familien-Smartphones">🏠 ${homeP}/${totalP}</span>`;
          }
        } else if (device.type === "ha_system") {
          if (!isOnline) {
            stateLabel = "Offline · Nicht erreichbar";
          } else {
            const mParts = [];
            if (extra.version) mParts.push(`v${extra.version}`);
            if (typeof extra.cpu_percent === "number") {
              mParts.push(`CPU ${Math.round(extra.cpu_percent)} %`);
            }
            if (typeof extra.memory_percent === "number") {
              mParts.push(`RAM ${Math.round(extra.memory_percent)} %`);
            }
            if (typeof extra.cpu_temp_c === "number") {
              mParts.push(`${extra.cpu_temp_c.toLocaleString("de-DE", { maximumFractionDigits: 0 })} °C`);
            }
            stateLabel = mParts.length ? mParts.join(" · ") : "Online";
            if (typeof extra.disk_percent === "number") {
              rightBadgeHtml = `<span class="tile-power" title="Speicherbelegung">💾 ${Math.round(extra.disk_percent)} %</span>`;
            } else if (typeof extra.db_size_mb === "number") {
              rightBadgeHtml = `<span class="tile-power" title="Datenbankgröße">🗄️ ${extra.db_size_mb.toLocaleString("de-DE", { maximumFractionDigits: 0 })} MB</span>`;
            }
          }
        } else {
          stateLabel = "Weboberfläche ↗";
        }

        const psAcSafety =
          device.type === "ha_powerstation"
            ? device.ac_safety_mode || safetyMode
            : "normal";
        const psDcSafety =
          device.type === "ha_powerstation"
            ? device.dc_safety_mode || safetyMode
            : "normal";
        const psBothReadonly =
          device.type === "ha_powerstation" &&
          psAcSafety === "readonly" &&
          psDcSafety === "readonly";
        const psAnyProtected =
          device.type === "ha_powerstation" &&
          (psAcSafety !== "normal" || psDcSafety !== "normal");

        const safetyBadge =
          camera && isOnline
            ? `<span class="camera-live-badge"><span class="camera-live-dot" aria-hidden="true"></span>LIVE</span>`
            : (switchable && safetyMode === "readonly") ||
                psBothReadonly ||
                (device.type === "ha_pc" && safetyMode === "readonly")
              ? `<span class="safety-pill readonly" title="Nur Messen (Schaltschutz)">🔒 Messen</span>`
              : (switchable && safetyMode === "confirm") ||
                  psAnyProtected ||
                  (device.type === "ha_pc" && safetyMode === "confirm")
                ? `<span class="safety-pill confirm" title="Schaltschutz aktiv">🛡️</span>`
                : "";

        let froniusTileBadge = "";
        if (device.type === "fronius") {
          const bydErr = extra.byd && extra.byd.error_number > 0;
          const bydCal = extra.byd && extra.byd.calibration && extra.byd.calibration.active;
          const balInfo = getBydBalancingInfo(extra.byd && extra.byd.calibration);
          const socLim = extra.soc_limits && extra.soc_limits.configured && !extra.soc_limits.auth_error ? extra.soc_limits : null;
          if (bydErr) {
            froniusTileBadge = `<span class="fronius-tile-badge is-error" title="${escapeHtml(extra.byd.error_string || "BYD-Fehler")}">⚠ BYD Fehler</span>`;
          } else if (balInfo.active) {
            const balBadgeText =
              balInfo.remainingMin > 0
                ? `⚖ Nachlauf · noch ${balInfo.remainingMin} Min.`
                : balInfo.remainingMin === 0
                  ? "⚖ Nachlauf · endet gleich"
                  : "⚖ Balancing · Entladesperre";
            const balTip =
              "Balancing-Nachlauf: Entladesperre aktiv für Zellausgleich" +
              (balInfo.endsAtLabel ? ` (Ende ca. ${balInfo.endsAtLabel} Uhr)` : "");
            froniusTileBadge = `<span class="fronius-tile-badge is-balancing" title="${escapeHtml(balTip)}">${escapeHtml(balBadgeText)}</span>`;
          } else if (bydCal) {
            froniusTileBadge = `<span class="fronius-tile-badge is-calibrating" title="${escapeHtml(extra.byd.calibration.status || "BYD-Kalibrierung aktiv")}">⚡ Kalibrierung</span>`;
          } else if (socLim && typeof socLim.soc_min === "number" && typeof socLim.soc_max === "number") {
            const autoIcon = extra.soc_auto && extra.soc_auto.enabled ? "🤖" : "🔋";
            froniusTileBadge =
              socLim.mode === "manual"
                ? `<span class="fronius-tile-badge is-info" title="${autoIcon === "🤖" ? "PV-Reserve-Automatik aktiv" : "BYD Ladebereich (GEN24 Manuell)"}">${autoIcon} ${socLim.soc_min}–${socLim.soc_max} %</span>`
                : `<span class="fronius-tile-badge is-neutral" title="BYD Ladebereich (GEN24 Automatisch)">${autoIcon} Auto</span>`;
          }
        } else if (device.type === "ha_smoke") {
          if ((extra.alarm_count || 0) > 0) {
            froniusTileBadge = `<span class="fronius-tile-badge is-error">🔥 RAUCHALARM</span>`;
          } else if ((extra.low_battery_count || 0) > 0) {
            froniusTileBadge = `<span class="fronius-tile-badge is-error">🪫 ${extra.low_battery_count}× Batterie</span>`;
          } else if ((extra.offline_count || 0) > 0) {
            froniusTileBadge = `<span class="fronius-tile-badge is-calibrating">⚠ ${extra.offline_count} Offline</span>`;
          } else {
            froniusTileBadge = `<span class="fronius-tile-badge is-ok">🛡️ Sicher</span>`;
          }
        } else if (device.type === "shelly_button") {
          if (extra.low_battery) {
            froniusTileBadge = `<span class="fronius-tile-badge is-error">🪫 Akku laden!</span>`;
          } else if (extra.charger) {
            froniusTileBadge = `<span class="fronius-tile-badge is-ok">⚡ USB</span>`;
          } else if (extra.button_color === "white") {
            froniusTileBadge = `<span class="fronius-tile-badge is-neutral">⚪ Weiß</span>`;
          } else if (extra.button_color === "black") {
            froniusTileBadge = `<span class="fronius-tile-badge is-neutral">⚫ Schwarz</span>`;
          }
        } else if (device.type === "ha_climate" && hasCapability(device, "water_heater")) {
          if (extra.frost_protection) {
            froniusTileBadge = `<span class="fronius-tile-badge is-error">❄ Frostschutz</span>`;
          } else if (extra.ww_boost_active) {
            froniusTileBadge = `<span class="fronius-tile-badge is-calibrating">🔥 WW-Boost</span>`;
          } else if (extra.compressor_on) {
            froniusTileBadge = `<span class="fronius-tile-badge is-ok">● Kompressor aktiv</span>`;
          } else if (extra.operating_mode === "standby" || extra.hvac_mode === "off") {
            froniusTileBadge = `<span class="fronius-tile-badge is-neutral">Standby</span>`;
          }
        } else if (hasCapability(device, "router_guest_wifi")) {
          if (extra.wan_connected === false) {
            froniusTileBadge = `<span class="fronius-tile-badge is-error">● WAN Offline</span>`;
          } else if (extra.guest_wifi_on) {
            froniusTileBadge = `<span class="fronius-tile-badge is-calibrating">📶 Gast-WLAN AN</span>`;
          } else if (extra.update_available) {
            froniusTileBadge = `<span class="fronius-tile-badge is-info">⬆ FRITZ!OS Update</span>`;
          } else if (extra.wan_connected === true) {
            froniusTileBadge = `<span class="fronius-tile-badge is-ok">● Online</span>`;
          }
        } else if (hasCapability(device, "blu_gateway") && extra.blu_gateway) {
          const gw = extra.blu_gateway;
          const trvCnt = Array.isArray(gw.trvs) ? gw.trvs.length : 0;
          const sensCnt = Array.isArray(gw.sensors) ? gw.sensors.length : 0;
          if (gw.low_battery_count > 0) {
            froniusTileBadge = `<span class="fronius-tile-badge is-error" title="Mindestens ein BLU-Sensor hat schwache Batterie">⚠ ${gw.low_battery_count}× Batterie</span>`;
          } else {
            froniusTileBadge = `<span class="fronius-tile-badge is-info">📡 ${trvCnt} TRV · ${sensCnt} Sens.</span>`;
          }
        } else if (device.type === "ha_caretaker") {
          const ctBadges = [];
          if (extra.enabled === false) {
            ctBadges.push(`<span class="fronius-tile-badge is-neutral">⏸ Pausiert</span>`);
          } else {
            if (extra.notstrom_state === "NOTSTROM_AKTIV") {
              ctBadges.push(
                `<span class="fronius-tile-badge is-error" title="Notstrombetrieb aktiv">🚨 NOTSTROM</span>`
              );
            } else if ((extra.critical_count || 0) > 0) {
              ctBadges.push(`<span class="fronius-tile-badge is-error">🚨 ${extra.critical_count} Kritisch</span>`);
            } else if ((extra.warning_count || 0) > 0) {
              const wCnt = extra.warning_count;
              ctBadges.push(
                `<span class="fronius-tile-badge is-calibrating">⚠ ${wCnt} Warnung${wCnt === 1 ? "" : "en"}</span>`
              );
            } else if ((extra.info_count || 0) > 0) {
              ctBadges.push(
                `<span class="fronius-tile-badge is-info">ℹ️ ${extra.info_count} Hinweis${extra.info_count === 1 ? "" : "e"}</span>`
              );
            } else {
              ctBadges.push(`<span class="fronius-tile-badge is-ok">✅ Alles OK</span>`);
            }
            if (extra.notstrom_enabled !== false) {
              const nsOv = String(extra.notstrom_override_mode || "auto");
              if (nsOv === "force_standby") {
                ctBadges.push(
                  `<span class="fronius-tile-badge is-error" title="Notstrom-Steuermodus: Not-Standby erzwungen">⚡ 🛑 Not-Standby</span>`
                );
              } else if (nsOv === "force_normal") {
                ctBadges.push(
                  `<span class="fronius-tile-badge is-calibrating" title="Notstrom-Steuermodus: Normalbetrieb erzwungen">⚡ ▶️ Normal</span>`
                );
              } else {
                ctBadges.push(
                  `<span class="fronius-tile-badge is-info" title="Notstrom-Steuermodus: Automatik">⚡ 🤖 Auto</span>`
                );
              }
            }
          }
          froniusTileBadge = `<div class="tile-badge-row">${ctBadges.join("")}</div>`;
        } else if (device.type === "ha_system") {
          if (!isOnline) {
            froniusTileBadge = `<span class="fronius-tile-badge is-error">🔴 Offline</span>`;
          } else if ((extra.updates_count || 0) > 0) {
            const uCnt = extra.updates_count;
            froniusTileBadge = `<span class="fronius-tile-badge is-calibrating" title="Ausstehende Home-Assistant-Updates">⬆ ${uCnt} Update${uCnt === 1 ? "" : "s"}</span>`;
          } else if ((extra.unavailable_count || 0) >= 5) {
            froniusTileBadge = `<span class="fronius-tile-badge is-calibrating" title="Nicht verfügbare Entitäten in Home Assistant">⚠ ${extra.unavailable_count} offline</span>`;
          } else {
            froniusTileBadge = `<span class="fronius-tile-badge is-ok">● Online</span>`;
          }
        } else if (
          (device.type === "shelly_gen1" || device.type === "shelly_gen2") &&
          extra.door_sensor_present
        ) {
          froniusTileBadge =
            extra.door_open === true
              ? `<span class="fronius-tile-badge is-error" title="Magnetsensor am Tor meldet OFFEN">🔓 OFFEN</span>`
              : `<span class="fronius-tile-badge is-ok" title="Magnetsensor am Tor meldet Geschlossen">🔒 Geschlossen</span>`;
        } else if (device.type === "ha_climate" && extra.local_rpc) {
          froniusTileBadge = `<span class="fronius-tile-badge is-ok" title="Direkte lokale Offline-Steuerung über Shelly BLU Gateway">📡 Lokal</span>`;
        }
        if (
          !froniusTileBadge &&
          extra.fw &&
          extra.fw.has_update &&
          !extra.fw.updating
        ) {
          froniusTileBadge = `<span class="fronius-tile-badge is-info" title="Shelly Firmware-Update verfügbar (${escapeHtml(extra.fw.installed || "?")} → ${escapeHtml(extra.fw.latest || "?")})">⬆ FW ${escapeHtml(extra.fw.latest || "")}</span>`;
        } else if (extra.fw && extra.fw.updating) {
          froniusTileBadge = `<span class="fronius-tile-badge is-calibrating">⏳ Update…</span>`;
        }

        const powerText = formatPower(device.power_w);
        const showPower =
          !rightBadgeHtml &&
          powerText !== null &&
          isOnline &&
          (device.type === "fronius" ||
            device.type === "ha_powerstation" ||
            isOn ||
            Number(device.power_w) > 0);

        const newBadge =
          !state.familyMode && device.is_new
            ? `<span class="new-tag">Neu</span>`
            : "";

        const detailButtonHtml = hasRichControls(device)
          ? `<button
                type="button"
                class="detail-btn"
                data-detail-id="${escapeHtml(device.id)}"
                aria-label="Details & Funktionen für ${escapeHtml(device.name)}"
                title="Funktionen & Details öffnen"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/>
                  <line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/>
                  <line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/>
                  <line x1="2" y1="14" x2="6" y2="14"/><line x1="10" y1="8" x2="14" y2="8"/><line x1="18" y1="16" x2="22" y2="16"/>
                </svg>
              </button>`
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

        const haWebBtnHtml =
          device.type === "ha_system"
            ? `<button
                type="button"
                class="ha-web-btn"
                data-web-url="${escapeHtml(device.web_url || "https://gmeini-ha.duckdns.org/")}"
                aria-label="Home Assistant Weboberfläche öffnen"
                title="Home Assistant öffnen (${escapeHtml(device.web_url || "https://gmeini-ha.duckdns.org/")})"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>
                  <polyline points="15 3 21 3 21 9"/>
                  <line x1="10" y1="14" x2="21" y2="3"/>
                </svg>
              </button>`
            : "";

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
              ${haWebBtnHtml}
              ${detailButtonHtml}
              ${favButtonHtml}
              ${editButtonHtml}
            </div>
          </div>

          <div class="tile-middle">
            <div class="tile-name">${escapeHtml(device.name)}</div>
            <div class="tile-room">${escapeHtml(subtitle)}</div>
            ${froniusTileBadge}
          </div>

          <div class="tile-bottom">
            <span class="tile-state">${statePrefixHtml}${escapeHtml(stateLabel)} ${safetyBadge}</span>
            ${rightBadgeHtml || (showPower ? `<span class="tile-power">${escapeHtml(powerText)}</span>` : "")}
          </div>
        </article>`;
      };

    const useGrouping =
      state.groupByCategory &&
      !state.activeFilter.startsWith("cat:") &&
      state.activeFilter !== "new" &&
      state.activeFilter !== "hidden";

    elDeviceGrid.classList.toggle("is-grouped", useGrouping);

    if (useGrouping) {
      const groupedHtml = DEVICE_CATEGORIES.map((cat) => {
        const items = filtered.filter((d) => getDeviceCategory(d) === cat.id);
        if (items.length === 0) return "";
        const activeTurnable = items.filter(
          (d) =>
            isSwitchable(d) &&
            d.online !== false &&
            d.is_on === true &&
            (d.safety_mode || "normal") !== "readonly"
        );
        const groupOffBtnHtml =
          (cat.id === "light" || cat.id === "switch") && activeTurnable.length > 0
            ? `<button type="button" class="group-off-btn" data-group-off-cat="${escapeHtml(cat.id)}" title="Alle aktiven Geräte in „${escapeHtml(cat.label)}“ ausschalten">${cat.id === "light" ? "Alle Lichter aus" : "Alle aus"} (${activeTurnable.length})</button>`
            : "";
        return `
          <section class="device-group-section" data-group-cat="${escapeHtml(cat.id)}">
            <div class="device-group-head">
              <div class="device-group-title">
                <span aria-hidden="true">${cat.icon}</span>
                <span>${escapeHtml(cat.label)}</span>
                <span class="device-group-count">${items.length}</span>
              </div>
              ${groupOffBtnHtml}
            </div>
            <div class="device-group-grid">
              ${items.map(renderTileHtml).join("")}
            </div>
          </section>
        `;
      })
        .filter(Boolean)
        .join("");
      elDeviceGrid.innerHTML = groupedHtml;
    } else {
      elDeviceGrid.innerHTML = filtered.map(renderTileHtml).join("");
    }
  }

  function upsertDevice(updatedDevice) {
    const idx = state.devices.findIndex((d) => d.id === updatedDevice.id);
    if (idx >= 0) {
      state.devices[idx] = updatedDevice;
    } else {
      state.devices.push(updatedDevice);
    }
    state.devices.sort(compareDevices);
    if (
      activeDetailDeviceId === updatedDevice.id &&
      elDetailBackdrop &&
      !elDetailBackdrop.classList.contains("hidden") &&
      !lightWheelDragging &&
      !(
        document.activeElement &&
        (document.activeElement.type === "range" || document.activeElement.type === "time")
      )
    ) {
      renderDetailModal(updatedDevice);
    }
  }

  async function persistDeviceOrder(orderedIds) {
    if (!Array.isArray(orderedIds) || orderedIds.length < 2) return;

    // Optimistically update local sort_order across the affected subset slots
    const validSet = new Set(orderedIds);
    const sortedAll = state.devices.slice().sort(compareDevices);
    sortedAll.forEach((d, idx) => {
      if (typeof d.sort_order !== "number" || Number.isNaN(d.sort_order)) {
        d.sort_order = idx;
      }
    });
    const subsetSlots = sortedAll
      .filter((d) => validSet.has(d.id))
      .map((d) => d.sort_order)
      .sort((a, b) => a - b);

    const byId = new Map(state.devices.map((d) => [d.id, d]));
    orderedIds.forEach((id, idx) => {
      const dev = byId.get(id);
      if (dev && idx < subsetSlots.length) {
        dev.sort_order = subsetSlots[idx];
      }
    });
    state.devices.sort(compareDevices);
    renderDevices();

    try {
      const resp = await fetch("./api/devices/reorder", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ordered_ids: orderedIds }),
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
      renderDevices();
      showToast("Reihenfolge gespeichert", "success");
    } catch (err) {
      showToast(`Sortierung konnte nicht gespeichert werden: ${err.message}`, "error");
      loadDevices();
    }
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
      updateShellyFwBadge(data.shelly_updates_available);
      handleCameraDeepLinkOrRecentDoorbell(data.recent_doorbell || null);
    } catch (err) {
      if (isDirectLanAccess()) {
        showToast(
          "Heimnetz nicht erreichbar – unterwegs bitte WireGuard-Tunnel prüfen.",
          "error"
        );
      } else {
        showToast(`Geräte konnten nicht geladen werden: ${err.message}`, "error");
      }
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
    if (!elCameraBackdrop || elCameraBackdrop.classList.contains("hidden")) {
      document.body.style.overflow = "";
    }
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

  function canAudioRecordWithGemini() {
    return Boolean(
      window.isSecureContext &&
        navigator.mediaDevices &&
        typeof navigator.mediaDevices.getUserMedia === "function" &&
        typeof window.MediaRecorder !== "undefined" &&
        state.geminiConfigured
    );
  }

  function pickAudioRecorderMimeType() {
    if (typeof window.MediaRecorder === "undefined" || !window.MediaRecorder.isTypeSupported) {
      return "";
    }
    const candidates = [
      "audio/webm;codecs=opus",
      "audio/webm",
      "audio/mp4",
      "audio/ogg;codecs=opus",
      "audio/ogg",
    ];
    for (const mime of candidates) {
      try {
        if (window.MediaRecorder.isTypeSupported(mime)) return mime;
      } catch (_err) {
        // Ignore unsupported checks
      }
    }
    return "";
  }

  function setVoiceHint(message) {
    if (!elVoiceHttpHint) return;
    const text = (message || "").trim();
    if (!text) {
      elVoiceHttpHint.classList.add("hidden");
      elVoiceHttpHint.textContent = "";
      return;
    }
    elVoiceHttpHint.textContent = text;
    elVoiceHttpHint.classList.remove("hidden");
  }

  function stopSpeakingReply() {
    const bridge = getNativeAndroidBridge();
    if (bridge && typeof bridge.stopSpeaking === "function") {
      try {
        bridge.stopSpeaking();
      } catch (_err) {
        // Ignore bridge errors
      }
    }
    if ("speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch (_err) {
        // Ignore TTS errors
      }
    }
  }

  function speakReply(text) {
    if (!state.voiceTts || !text) return;
    const bridge = getNativeAndroidBridge();
    if (bridge && typeof bridge.speak === "function") {
      try {
        bridge.speak(String(text));
        return;
      } catch (_err) {
        // Fall through to Web SpeechSynthesis
      }
    }
    if (!("speechSynthesis" in window)) return;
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
    const suggestions = [
      "Alle Lichter aus",
      "Sind die Garagentore zu?",
      "PV-Status",
      "Was ist an?",
      "Wie funktioniert der Hausmeister?",
    ];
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

  function cleanupAudioRecorderResources() {
    if (voiceMaxTimer) {
      window.clearTimeout(voiceMaxTimer);
      voiceMaxTimer = null;
    }
    if (voiceSilenceInterval) {
      window.clearInterval(voiceSilenceInterval);
      voiceSilenceInterval = null;
    }
    if (voiceAudioCtx) {
      try {
        voiceAudioCtx.close();
      } catch (_err) {
        // Ignore
      }
      voiceAudioCtx = null;
    }
    if (voiceMediaStream) {
      try {
        for (const track of voiceMediaStream.getTracks()) {
          track.stop();
        }
      } catch (_err) {
        // Ignore
      }
      voiceMediaStream = null;
    }
  }

  function stopVoiceListening(cancelUpload = false) {
    isListening = false;
    elVoiceMicBtn.classList.remove("listening");

    if (speechRecognition) {
      const rec = speechRecognition;
      speechRecognition = null;
      try {
        if (cancelUpload && typeof rec.abort === "function") {
          rec.abort();
        } else {
          rec.stop();
        }
      } catch (_err) {
        // Ignore
      }
    }

    if (voiceMediaRecorder) {
      voiceCancelAudioUpload = Boolean(cancelUpload);
      const recorder = voiceMediaRecorder;
      voiceMediaRecorder = null;
      try {
        if (recorder.state !== "inactive") {
          recorder.stop();
        } else {
          cleanupAudioRecorderResources();
        }
      } catch (_err) {
        cleanupAudioRecorderResources();
      }
    } else {
      cleanupAudioRecorderResources();
    }
  }

  function openVoiceModal() {
    const bridge = getNativeAndroidBridge();
    const canNativeVoice = Boolean(bridge && typeof bridge.startVoiceRecognition === "function");
    const SpeechCtor = getSpeechRecognitionCtor();
    const canWebSpeech = Boolean(SpeechCtor) && window.isSecureContext;
    const canGeminiAudio = canAudioRecordWithGemini();
    const canLiveListen = canNativeVoice || canWebSpeech || canGeminiAudio;

    elVoiceModeHint.textContent = state.geminiConfigured
      ? "Offline-Parser + Gemini KI aktiv"
      : "100 % lokaler Offline-Befehlsparser aktiv";
    renderVoiceChips();

    if (canNativeVoice) {
      setVoiceHint("");
    } else if (!window.isSecureContext) {
      setVoiceHint(
        "Hinweis: Direktes Browser-Mikrofon erfordert HTTPS (z. B. über die Home-Assistant-App oder unsere eigene Android-App). Bei lokalem HTTP einfach ins Textfeld tippen und das Mikrofon deiner Handy-Tastatur nutzen."
      );
    } else if (!canLiveListen) {
      setVoiceHint(
        "Hinweis: Diese App-Ansicht unterstützt keine Browser-Spracherkennung. Nutze das Mikrofon deiner Handy-Tastatur – oder hinterlege einen Gemini API-Key in den Add-on-Einstellungen für direkte Mikrofon-Aufnahme."
      );
    } else {
      setVoiceHint("");
    }

    setModalHelpOpen("voice", false);
    elVoiceBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";

    if (canLiveListen) {
      startVoiceListening();
    } else {
      window.setTimeout(() => elVoiceInput.focus(), 80);
    }
  }

  function closeVoiceModal() {
    stopVoiceListening(true);
    stopSpeakingReply();
    setModalHelpOpen("voice", false);
    elVoiceBackdrop.classList.add("hidden");
    document.body.style.overflow = "";
  }

  function applyVoiceApiResponse(data) {
    if (data.transcript) {
      elVoiceInput.value = data.transcript;
      state.pendingVoiceText = data.transcript;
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
  }

  async function blobToBase64(blob) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onloadend = () => {
        const result = String(reader.result || "");
        const commaIdx = result.indexOf(",");
        resolve(commaIdx >= 0 ? result.slice(commaIdx + 1) : result);
      };
      reader.onerror = () => reject(new Error("Audio konnte nicht gelesen werden."));
      reader.readAsDataURL(blob);
    });
  }

  async function sendVoiceAudioBlob(blob, mimeType) {
    if (!blob || blob.size < 200) {
      setVoiceHint("Aufnahme war zu kurz. Bitte nochmal tippen und deutlich sprechen.");
      return;
    }

    elVoiceSendBtn.disabled = true;
    elVoiceResult.classList.remove("hidden", "error");
    elVoiceSourceTag.textContent = "Transkribiere…";
    elVoiceResultText.textContent = "Sprachbefehl wird mit Gemini ausgewertet…";
    elVoiceResultActions.classList.add("hidden");
    elVoiceConfirmBtn.classList.add("hidden");
    elVoiceUndoBtn.classList.add("hidden");

    try {
      const audioBase64 = await blobToBase64(blob);
      const resp = await fetch("./api/voice/audio", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          audio_base64: audioBase64,
          mime_type: mimeType || blob.type || "audio/webm",
          confirmed: false,
        }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      setVoiceHint("");
      applyVoiceApiResponse(data);
    } catch (err) {
      elVoiceSourceTag.textContent = "Fehler";
      elVoiceResult.classList.add("error");
      elVoiceResultText.textContent =
        err.message || "Audio-Spracheingabe fehlgeschlagen.";
    } finally {
      elVoiceSendBtn.disabled = false;
    }
  }

  async function startAudioRecordingWithGemini() {
    if (!canAudioRecordWithGemini()) {
      setVoiceHint(
        "Hinweis: Für direkte Audio-Spracheingabe wird HTTPS und ein Gemini API-Key benötigt. Alternativ nutze das Mikrofon deiner Handy-Tastatur."
      );
      elVoiceInput.focus();
      return;
    }

    stopVoiceListening(true);
    voiceCancelAudioUpload = false;
    elVoiceInput.value = "";
    setVoiceHint("🎙️ Mikrofon wird gestartet…");

    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
    } catch (err) {
      const errName = (err && err.name) || "";
      if (errName === "NotAllowedError" || errName === "PermissionDeniedError") {
        setVoiceHint(
          "Mikrofon-Zugriff wurde blockiert. Bitte erlaube der Home-Assistant-App bzw. dem Browser in den Handy-Einstellungen das Mikrofon – oder nutze das Mikrofon deiner Tastatur."
        );
      } else if (errName === "NotFoundError") {
        setVoiceHint("Kein Mikrofon auf diesem Gerät gefunden.");
      } else {
        setVoiceHint(
          `Mikrofon konnte nicht geöffnet werden (${errName || "Fehler"}). Tipp: Nutze das Mikrofon deiner Handy-Tastatur.`
        );
      }
      elVoiceInput.focus();
      return;
    }

    const mimeType = pickAudioRecorderMimeType();
    let recorder;
    try {
      recorder = mimeType
        ? new window.MediaRecorder(stream, { mimeType })
        : new window.MediaRecorder(stream);
    } catch (_err) {
      try {
        recorder = new window.MediaRecorder(stream);
      } catch (err2) {
        for (const t of stream.getTracks()) t.stop();
        setVoiceHint(
          `Audio-Aufnahme wird von diesem Browser nicht unterstützt (${err2.message || "Fehler"}). Nutze das Tastatur-Mikrofon.`
        );
        elVoiceInput.focus();
        return;
      }
    }

    voiceMediaStream = stream;
    voiceMediaRecorder = recorder;
    isListening = true;
    elVoiceMicBtn.classList.add("listening");
    setVoiceHint("🎙️ Ich höre zu… Sprich jetzt (tippe erneut zum Senden).");

    const chunks = [];
    recorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) {
        chunks.push(ev.data);
      }
    };

    recorder.onstop = () => {
      const shouldCancel = voiceCancelAudioUpload;
      const recordedMime = recorder.mimeType || mimeType || "audio/webm";
      voiceMediaRecorder = null;
      isListening = false;
      elVoiceMicBtn.classList.remove("listening");
      cleanupAudioRecorderResources();

      if (shouldCancel) {
        return;
      }
      const blob = new Blob(chunks, { type: recordedMime });
      sendVoiceAudioBlob(blob, recordedMime);
    };

    recorder.onerror = () => {
      stopVoiceListening(true);
      setVoiceHint("Audio-Aufnahme unterbrochen. Bitte erneut versuchen oder Tastatur-Mikrofon nutzen.");
    };

    // Optional automatic silence detection after speech starts
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (AudioCtx) {
        const ctx = new AudioCtx();
        voiceAudioCtx = ctx;
        const source = ctx.createMediaStreamSource(stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 1024;
        source.connect(analyser);
        const samples = new Uint8Array(analyser.fftSize);
        const startedAt = Date.now();
        let heardSpeech = false;
        let lastSpeechAt = startedAt;

        voiceSilenceInterval = window.setInterval(() => {
          if (!voiceMediaRecorder || voiceMediaRecorder.state !== "recording") {
            return;
          }
          analyser.getByteTimeDomainData(samples);
          let sumSq = 0;
          for (let i = 0; i < samples.length; i += 1) {
            const norm = (samples[i] - 128) / 128;
            sumSq += norm * norm;
          }
          const rms = Math.sqrt(sumSq / samples.length);
          const now = Date.now();
          if (rms > 0.03) {
            heardSpeech = true;
            lastSpeechAt = now;
          } else if (heardSpeech && now - startedAt > 1200 && now - lastSpeechAt > 1400) {
            stopVoiceListening(false);
          }
        }, 120);
      }
    } catch (_err) {
      // Silence detection is optional; manual stop + max timer always work
    }

    voiceMaxTimer = window.setTimeout(() => {
      if (voiceMediaRecorder && voiceMediaRecorder.state === "recording") {
        stopVoiceListening(false);
      }
    }, 10000);

    try {
      recorder.start(250);
    } catch (_err) {
      stopVoiceListening(true);
      setVoiceHint("Aufnahme konnte nicht gestartet werden. Bitte Tastatur-Mikrofon nutzen.");
    }
  }

  function startWebSpeechListening(SpeechCtor) {
    const rec = new SpeechCtor();
    rec.lang = "de-DE";
    rec.continuous = false;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    speechRecognition = rec;
    isListening = true;
    elVoiceInput.value = "";
    elVoiceMicBtn.classList.add("listening");
    setVoiceHint("🎙️ Ich höre zu… Sprich jetzt deinen Befehl.");

    let latestTranscript = "";
    let hadError = false;
    let switchedToFallback = false;

    rec.onresult = (event) => {
      const parts = [];
      for (let i = 0; i < event.results.length; i += 1) {
        const alt = event.results[i] && event.results[i][0];
        const txt = (alt && alt.transcript ? alt.transcript : "").trim();
        if (txt) {
          // Deduplicate Android Chrome's occasional cumulative result repetition
          if (parts.length > 0 && txt.toLowerCase().startsWith(parts[parts.length - 1].toLowerCase())) {
            parts[parts.length - 1] = txt;
          } else {
            parts.push(txt);
          }
        }
      }
      latestTranscript = parts.join(" ").trim();
      elVoiceInput.value = latestTranscript;
    };

    rec.onerror = (event) => {
      const code = (event && event.error) || "unknown";
      hadError = true;
      speechRecognition = null;
      isListening = false;
      elVoiceMicBtn.classList.remove("listening");

      // Automatically fall back to MediaRecorder + Gemini Audio when browser Speech API is unavailable/blocked in WebView
      if (
        (code === "service-not-allowed" ||
          code === "network" ||
          code === "language-not-supported" ||
          code === "not-allowed") &&
        canAudioRecordWithGemini()
      ) {
        switchedToFallback = true;
        startAudioRecordingWithGemini();
        return;
      }

      if (code === "no-speech") {
        setVoiceHint("Keine Sprache gehört. Tippe erneut aufs Mikrofon und sprich direkt los.");
      } else if (code === "not-allowed" || code === "service-not-allowed") {
        setVoiceHint(
          "Mikrofon-Spracherkennung wurde blockiert. Bitte Mikrofon-Berechtigung erlauben oder das Mikrofon deiner Handy-Tastatur nutzen."
        );
      } else if (code === "audio-capture") {
        setVoiceHint("Kein Mikrofon verfügbar. Bitte Berechtigung prüfen oder Tastatur-Mikrofon nutzen.");
      } else if (code === "network") {
        setVoiceHint(
          "Browser-Spracherkennung benötigt eine Internetverbindung. Nutze offline das Textfeld oder die Schnellbefehle."
        );
      } else if (code !== "aborted") {
        setVoiceHint(`Spracherkennung fehlgeschlagen (${code}). Tipp: Nutze das Mikrofon deiner Tastatur.`);
      }
    };

    rec.onend = () => {
      if (switchedToFallback) return;
      const spoken = latestTranscript.trim();
      speechRecognition = null;
      isListening = false;
      elVoiceMicBtn.classList.remove("listening");
      if (!hadError && spoken) {
        setVoiceHint("");
        runVoiceCommand(spoken, false);
      }
    };

    try {
      rec.start();
    } catch (_err) {
      speechRecognition = null;
      isListening = false;
      elVoiceMicBtn.classList.remove("listening");
      if (canAudioRecordWithGemini()) {
        startAudioRecordingWithGemini();
      } else {
        setVoiceHint(
          "Spracherkennung konnte nicht gestartet werden. Nutze das Mikrofon deiner Handy-Tastatur."
        );
        elVoiceInput.focus();
      }
    }
  }

  function startVoiceListening() {
    if (isListening) {
      // Tapping mic while MediaRecorder is active stops & sends the recording immediately
      stopVoiceListening(false);
      return;
    }

    const bridge = getNativeAndroidBridge();
    if (bridge && typeof bridge.startVoiceRecognition === "function") {
      setVoiceHint("");
      elVoiceMicBtn.classList.add("listening");
      try {
        bridge.startVoiceRecognition();
      } catch (_err) {
        elVoiceMicBtn.classList.remove("listening");
        setVoiceHint("Android-Spracherkennung konnte nicht gestartet werden.");
      }
      return;
    }

    if (!window.isSecureContext) {
      setVoiceHint(
        "Hinweis: Direktes Browser-Mikrofon erfordert HTTPS (z. B. über die Home-Assistant-App oder unsere eigene Android-App). Bei lokalem HTTP einfach ins Textfeld tippen und das Mikrofon deiner Handy-Tastatur nutzen."
      );
      elVoiceInput.focus();
      return;
    }

    const SpeechCtor = getSpeechRecognitionCtor();
    if (SpeechCtor) {
      startWebSpeechListening(SpeechCtor);
      return;
    }

    if (canAudioRecordWithGemini()) {
      startAudioRecordingWithGemini();
      return;
    }

    setVoiceHint(
      "Hinweis: Diese App-Ansicht unterstützt keine direkte Browser-Spracherkennung. Nutze das Mikrofon deiner Handy-Tastatur – oder hinterlege einen Gemini API-Key in den Add-on-Einstellungen für direkte Audio-Spracheingabe."
    );
    elVoiceInput.focus();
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
      applyVoiceApiResponse(data);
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

  function setAcSafetySelection(mode) {
    state.editingAcSafetyMode = mode || "normal";
    if (!elEditAcSafetySegmented) return;
    for (const btn of elEditAcSafetySegmented.querySelectorAll(".safety-opt")) {
      btn.classList.toggle("active", btn.dataset.acSafety === state.editingAcSafetyMode);
    }
  }

  function setDcSafetySelection(mode) {
    state.editingDcSafetyMode = mode || "normal";
    if (!elEditDcSafetySegmented) return;
    for (const btn of elEditDcSafetySegmented.querySelectorAll(".safety-opt")) {
      btn.classList.toggle("active", btn.dataset.dcSafety === state.editingDcSafetyMode);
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
    if (elEditCategory) {
      elEditCategory.value = device.category || "";
    }
    if (elEditFavorite) {
      elEditFavorite.checked = Boolean(device.favorite);
    }
    elEditVisible.checked = Boolean(device.visible);
    const isPowerstation = device.type === "ha_powerstation";
    const supportsGenericSafety = isSwitchable(device) || device.type === "ha_pc";
    if (elEditSafetyGroup) {
      elEditSafetyGroup.classList.toggle("hidden", isPowerstation || !supportsGenericSafety);
    }
    if (elEditPowerstationSafetyGroup) {
      elEditPowerstationSafetyGroup.classList.toggle("hidden", !isPowerstation);
    }
    setSafetySelection(device.safety_mode || "normal");
    setAcSafetySelection(device.ac_safety_mode || device.safety_mode || "normal");
    setDcSafetySelection(device.dc_safety_mode || device.safety_mode || "normal");
    elModalDeviceType.textContent = TYPE_LABELS[device.type] || device.type;

    renderRoomSuggestions((device.room || "").trim());

    const metaItems = isCamera(device)
      ? [
          { label: "HA-Entität", value: device.ha_entity_id || device.id },
          { label: "Stream", value: "WebRTC + Snapshot" },
          { label: "Hersteller", value: device.vendor || "Home Assistant" },
          { label: "Modell", value: device.model || "Kamera" },
        ]
      : [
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
    setModalHelpOpen("edit", false);
    elModalBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";
  }

  function closeEditModal() {
    state.editingDeviceId = null;
    state.deleteArmed = false;
    setModalError("");
    setModalHelpOpen("edit", false);
    elModalBackdrop.classList.add("hidden");
    document.body.style.overflow = "";
  }

  async function saveEditForm(event) {
    event.preventDefault();
    setModalError("");
    const deviceId = elEditDeviceId.value;
    const editingDev = state.devices.find((d) => d.id === deviceId);
    const name = elEditName.value.trim();
    const room = elEditRoom.value.trim();
    const category = elEditCategory ? elEditCategory.value.trim() : "";
    const favorite = elEditFavorite ? elEditFavorite.checked : false;
    const visible = elEditVisible.checked;
    let safety_mode = state.editingSafetyMode || "normal";
    const patchBody = {
      name,
      room,
      category,
      visible,
      favorite,
      safety_mode,
      is_new: false,
    };
    if (editingDev && editingDev.type === "ha_powerstation") {
      const acMode = state.editingAcSafetyMode || "normal";
      const dcMode = state.editingDcSafetyMode || "normal";
      patchBody.ac_safety_mode = acMode;
      patchBody.dc_safety_mode = dcMode;
      if (acMode === "readonly" && dcMode === "readonly") {
        patchBody.safety_mode = "readonly";
      } else if (acMode !== "normal" || dcMode !== "normal") {
        patchBody.safety_mode = "confirm";
      } else {
        patchBody.safety_mode = "normal";
      }
    }

    if (!name) {
      elEditName.focus();
      setModalError("Bitte einen Gerätenamen eingeben.");
      return;
    }

    try {
      const resp = await fetch(`./api/devices/${encodeURIComponent(deviceId)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patchBody),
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

  // Live Camera WebRTC & Silent Doorbell Pop-up Logic
  function setCameraStatus(label, variant = "") {
    if (!elCameraStatusPill) return;
    elCameraStatusPill.textContent = label;
    elCameraStatusPill.classList.remove("live", "error");
    if (variant) {
      elCameraStatusPill.classList.add(variant);
    }
  }

  function updateCameraMuteUi() {
    if (!elCameraMuteBtn || !elCameraVideo) return;
    const muted = Boolean(elCameraVideo.muted);
    elCameraMuteBtn.textContent = muted ? "🔇 Ton aus" : "🔊 Ton an";
    elCameraMuteBtn.setAttribute("aria-pressed", String(muted));
  }

  function findLocalDoorOpenerForCamera(device) {
    if (!device) return null;
    const hay = `${device.id} ${device.name || ""} ${device.room || ""} ${device.model || ""}`.toLowerCase();
    const isDoorbellCam =
      hay.includes("haustür") ||
      hay.includes("haustur") ||
      hay.includes("klingel") ||
      hay.includes("doorbell");
    if (!isDoorbellCam) return null;

    return (
      state.devices.find((d) => {
        if (!d.visible || !isSwitchable(d) || d.safety_mode === "readonly") return false;
        const dh = `${d.id} ${d.name || ""} ${d.room || ""} ${d.ha_entity_id || ""}`.toLowerCase();
        return (
          dh.includes("haustür") ||
          dh.includes("haustur") ||
          dh.includes("haustuer") ||
          dh.includes("türöffner") ||
          dh.includes("tueroeffner")
        );
      }) || null
    );
  }

  function stopCameraStream() {
    cameraStreamSeq += 1;
    if (cameraFallbackTimer) {
      clearTimeout(cameraFallbackTimer);
      cameraFallbackTimer = null;
    }
    if (cameraSnapshotTimer) {
      clearInterval(cameraSnapshotTimer);
      cameraSnapshotTimer = null;
    }
    if (cameraWs) {
      try {
        cameraWs.close();
      } catch (_err) {
        // Ignore
      }
      cameraWs = null;
    }
    if (cameraPc) {
      try {
        cameraPc.ontrack = null;
        cameraPc.onicecandidate = null;
        cameraPc.onconnectionstatechange = null;
        cameraPc.close();
      } catch (_err) {
        // Ignore
      }
      cameraPc = null;
    }
    if (elCameraVideo) {
      try {
        elCameraVideo.pause();
        elCameraVideo.srcObject = null;
      } catch (_err) {
        // Ignore
      }
    }
  }

  function startCameraSnapshotFallback(deviceId, seq, reasonText) {
    if (seq !== cameraStreamSeq) return;
    if (cameraFallbackTimer) {
      clearTimeout(cameraFallbackTimer);
      cameraFallbackTimer = null;
    }
    if (cameraWs) {
      try {
        cameraWs.close();
      } catch (_err) {
        // Ignore
      }
      cameraWs = null;
    }
    if (cameraPc) {
      try {
        cameraPc.close();
      } catch (_err) {
        // Ignore
      }
      cameraPc = null;
    }

    elCameraVideo.classList.add("hidden");
    elCameraSnapshot.classList.remove("hidden");
    elCameraLoading.classList.add("hidden");
    setCameraStatus(reasonText || "Standbild", "");

    const refresh = () => {
      if (seq !== cameraStreamSeq) return;
      elCameraSnapshot.src = `./api/cameras/${encodeURIComponent(deviceId)}/snapshot?t=${Date.now()}`;
    };
    elCameraSnapshot.onerror = () => {
      if (seq !== cameraStreamSeq) return;
      setCameraStatus("Kein Bild verfügbar", "error");
    };
    refresh();
    cameraSnapshotTimer = window.setInterval(refresh, 4000);
  }

  function startCameraWebRTC(deviceId, { startMuted = true } = {}) {
    stopCameraStream();
    const seq = cameraStreamSeq;

    elCameraSnapshot.classList.add("hidden");
    elCameraVideo.classList.remove("hidden");
    elCameraVideo.volume = 1.0;
    elCameraVideo.muted = Boolean(startMuted);
    updateCameraMuteUi();
    elCameraLoading.classList.remove("hidden");
    elCameraLoadingText.textContent = "Verbinde Live-Stream…";
    setCameraStatus("Verbinde…", "");

    if (typeof window.RTCPeerConnection !== "function") {
      startCameraSnapshotFallback(deviceId, seq, "Standbild (kein WebRTC)");
      return;
    }

    let gotVideoTrack = false;
    let gotAudioTrack = false;
    let remoteDescriptionSet = false;
    const queuedRemoteCandidates = [];
    const mediaStream = new MediaStream();

    const playCameraVideo = () => {
      if (!elCameraVideo) return;
      elCameraVideo.volume = 1.0;
      const playPromise = elCameraVideo.play();
      if (playPromise && typeof playPromise.catch === "function") {
        playPromise.catch(() => {
          // If browser blocks unmuted autoplay, gracefully fall back to muted playback
          if (!elCameraVideo.muted) {
            elCameraVideo.muted = true;
            updateCameraMuteUi();
            elCameraVideo.play().catch(() => {});
          }
        });
      }
    };

    cameraFallbackTimer = window.setTimeout(() => {
      if (!gotVideoTrack && seq === cameraStreamSeq) {
        startCameraSnapshotFallback(deviceId, seq, "Standbild (Fallback)");
      }
    }, 14000);

    try {
      cameraWs = new WebSocket(buildCameraWsUrl(deviceId));
    } catch (_err) {
      startCameraSnapshotFallback(deviceId, seq, "Standbild");
      return;
    }

    cameraWs.addEventListener("message", async (event) => {
      if (seq !== cameraStreamSeq) return;
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch (_err) {
        return;
      }

      if (msg.type === "config") {
        const cfg = msg.config || {};
        const rtcConfig = cfg.configuration || {
          iceServers: [{ urls: ["stun:stun.home-assistant.io:3478"] }],
        };
        try {
          cameraPc = new RTCPeerConnection(rtcConfig);
          // Required by Google Nest SDM WebRTC: audio + video recvonly + dataChannel before createOffer
          cameraPc.addTransceiver("audio", { direction: "recvonly" });
          cameraPc.addTransceiver("video", { direction: "recvonly" });
          if (cfg.dataChannel) {
            cameraPc.createDataChannel(cfg.dataChannel);
          }

          cameraPc.ontrack = (ev) => {
            if (seq !== cameraStreamSeq) return;
            // Always combine ALL tracks (audio + video) into a single MediaStream.
            // Google Nest SDM delivers audio and video in separate streams/events;
            // overwriting srcObject with ev.streams[0] would drop the audio track!
            const incomingTracks = [];
            if (ev.track) {
              incomingTracks.push(ev.track);
            }
            if (ev.streams && ev.streams[0]) {
              for (const t of ev.streams[0].getTracks()) {
                incomingTracks.push(t);
              }
            }
            for (const track of incomingTracks) {
              if (!mediaStream.getTracks().some((existing) => existing.id === track.id)) {
                mediaStream.addTrack(track);
              }
              if (track.kind === "audio") {
                gotAudioTrack = true;
              }
              if (track.kind === "video") {
                gotVideoTrack = true;
              }
            }
            if (elCameraVideo.srcObject !== mediaStream) {
              elCameraVideo.srcObject = mediaStream;
            }
            if (gotVideoTrack) {
              if (cameraFallbackTimer) {
                clearTimeout(cameraFallbackTimer);
                cameraFallbackTimer = null;
              }
              elCameraLoading.classList.add("hidden");
              setCameraStatus(gotAudioTrack ? "● LIVE · Ton" : "● LIVE", "live");
            }
            playCameraVideo();
          };

          cameraPc.onicecandidate = (ev) => {
            if (seq !== cameraStreamSeq || !ev.candidate || !cameraWs) return;
            if (cameraWs.readyState === WebSocket.OPEN) {
              cameraWs.send(
                JSON.stringify({
                  type: "candidate",
                  candidate: ev.candidate.toJSON(),
                })
              );
            }
          };

          cameraPc.onconnectionstatechange = () => {
            if (!cameraPc || seq !== cameraStreamSeq) return;
            if (cameraPc.connectionState === "connected") {
              elCameraLoading.classList.add("hidden");
              setCameraStatus(gotAudioTrack ? "● LIVE · Ton" : "● LIVE", "live");
              playCameraVideo();
            } else if (
              cameraPc.connectionState === "failed" ||
              cameraPc.connectionState === "disconnected"
            ) {
              if (!gotVideoTrack) {
                startCameraSnapshotFallback(deviceId, seq, "Standbild (Fallback)");
              } else {
                setCameraStatus("Verbindung unterbrochen", "error");
              }
            }
          };

          const offer = await cameraPc.createOffer();
          await cameraPc.setLocalDescription(offer);
          if (cameraWs && cameraWs.readyState === WebSocket.OPEN) {
            cameraWs.send(JSON.stringify({ type: "offer", sdp: offer.sdp }));
          }
        } catch (_err) {
          startCameraSnapshotFallback(deviceId, seq, "Standbild");
        }
      } else if (msg.type === "answer" && msg.sdp && cameraPc) {
        try {
          await cameraPc.setRemoteDescription({ type: "answer", sdp: msg.sdp });
          remoteDescriptionSet = true;
          while (queuedRemoteCandidates.length > 0) {
            const cand = queuedRemoteCandidates.shift();
            await cameraPc.addIceCandidate(new RTCIceCandidate(cand)).catch(() => {});
          }
        } catch (_err) {
          startCameraSnapshotFallback(deviceId, seq, "Standbild");
        }
      } else if (msg.type === "candidate" && msg.candidate && cameraPc) {
        if (remoteDescriptionSet) {
          cameraPc.addIceCandidate(new RTCIceCandidate(msg.candidate)).catch(() => {});
        } else {
          queuedRemoteCandidates.push(msg.candidate);
        }
      } else if (msg.type === "error") {
        if (!gotVideoTrack) {
          startCameraSnapshotFallback(deviceId, seq, "Standbild");
        } else {
          setCameraStatus(msg.message || "Stream-Fehler", "error");
        }
      }
    });

    cameraWs.addEventListener("error", () => {
      if (!gotVideoTrack && seq === cameraStreamSeq) {
        startCameraSnapshotFallback(deviceId, seq, "Standbild");
      }
    });
  }

  function openCameraModal(
    device,
    {
      isDoorbell = false,
      doorbellTitle = "",
      doorOpenerId = null,
      doorOpenerName = null,
    } = {}
  ) {
    if (!device || !device.id) return;
    markDeviceSeenIfNew(device);

    state.activeCameraId = device.id;
    let resolvedOpenerId = doorOpenerId;
    let resolvedOpenerName = doorOpenerName;
    if (!resolvedOpenerId) {
      const localOpener = findLocalDoorOpenerForCamera(device);
      if (localOpener) {
        resolvedOpenerId = localOpener.id;
        resolvedOpenerName = localOpener.name;
      }
    }
    state.activeCameraDoorOpenerId = resolvedOpenerId || null;
    state.activeCameraDoorOpenerName = resolvedOpenerName || "Haustüre";

    elCameraTitle.textContent = device.name || "Kamera";
    elCameraSubtitle.textContent =
      [device.room, device.vendor, device.model].filter(Boolean).join(" · ") ||
      "Live-Ansicht";

    if (isDoorbell) {
      elCameraDoorbellTitle.textContent =
        doorbellTitle || `Es klingelt an der ${device.name || "Haustüre"}!`;
      elCameraDoorbellBanner.classList.remove("hidden");
    } else {
      elCameraDoorbellBanner.classList.add("hidden");
    }

    const isNestCam = `${device.vendor || ""} ${device.model || ""} ${device.id || ""}`
      .toLowerCase()
      .includes("nest");
    if (elCameraGoogleHomeBtn) {
      elCameraGoogleHomeBtn.classList.toggle("hidden", !isNestCam);
    }
    if (elCameraAudioNote) {
      elCameraAudioNote.classList.toggle("hidden", !isNestCam);
    }

    if (state.activeCameraDoorOpenerId) {
      elCameraOpenDoorBtn.textContent = `🔓 ${state.activeCameraDoorOpenerName} öffnen`;
      elCameraOpenDoorBtn.classList.remove("hidden");
    } else {
      elCameraOpenDoorBtn.classList.add("hidden");
    }

    if (elCameraHelpPanel) {
      elCameraHelpPanel.innerHTML = renderHelpPanelHtml(
        getCameraHelpContent(device, {
          isNestCam,
          hasDoorOpener: Boolean(state.activeCameraDoorOpenerId),
        }),
        "camera"
      );
    }
    setCameraHelpOpen(false);

    elCameraBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";
    // Doorbell pop-up MUST stay silent/muted (DND-safe); manual tile tap starts with audio enabled!
    startCameraWebRTC(device.id, { startMuted: Boolean(isDoorbell) });
  }

  function isCameraFullscreen() {
    return Boolean(elCameraBackdrop && elCameraBackdrop.classList.contains("is-fullscreen"));
  }

  function setCameraFullscreen(active, { skipNative = false } = {}) {
    if (!elCameraBackdrop) return;
    const on = Boolean(active);
    if (on) {
      setCameraHelpOpen(false);
    }
    elCameraBackdrop.classList.toggle("is-fullscreen", on);
    elCameraBackdrop.classList.remove("fs-ui-hidden");
    if (!on && elCameraStage) {
      elCameraStage.classList.remove("is-cover");
    }
    if (elCameraFitBtn) {
      elCameraFitBtn.classList.toggle("hidden", !on);
      elCameraFitBtn.textContent =
        elCameraStage && elCameraStage.classList.contains("is-cover") ? "⊡" : "⤢";
    }
    if (elCameraFullscreenBtn) {
      elCameraFullscreenBtn.setAttribute("aria-pressed", String(on));
      elCameraFullscreenBtn.textContent = on ? "✕ Vollbild aus" : "⛶ Vollbild";
    }
    if (elCameraFullscreenStageBtn) {
      const enterIco = elCameraFullscreenStageBtn.querySelector(".icon-fs-enter");
      const exitIco = elCameraFullscreenStageBtn.querySelector(".icon-fs-exit");
      if (enterIco) enterIco.classList.toggle("hidden", on);
      if (exitIco) exitIco.classList.toggle("hidden", !on);
    }

    // Best-effort native browser Fullscreen API (skipped in Android WebView APK where CSS 100dvh is native Edge-to-Edge)
    if (!skipNative && !getNativeAndroidBridge()) {
      try {
        if (on && !document.fullscreenElement && elCameraBackdrop.requestFullscreen) {
          elCameraBackdrop.requestFullscreen().catch(() => {});
        } else if (!on && document.fullscreenElement === elCameraBackdrop && document.exitFullscreen) {
          document.exitFullscreen().catch(() => {});
        }
      } catch (_err) {
        // Fallback CSS fullscreen already active
      }
    }
  }

  function isRecordingsFullscreen() {
    return Boolean(elRecordingsPlayerWrap && elRecordingsPlayerWrap.classList.contains("is-fullscreen"));
  }

  function setRecordingsFullscreen(active, { skipNative = false } = {}) {
    if (!elRecordingsPlayerWrap) return;
    const on = Boolean(active);
    elRecordingsPlayerWrap.classList.toggle("is-fullscreen", on);
    if (elRecordingsFullscreenBtn) {
      elRecordingsFullscreenBtn.textContent = on ? "✕ Vollbild aus" : "⛶ Vollbild";
    }
    if (!skipNative && !getNativeAndroidBridge()) {
      try {
        if (on && !document.fullscreenElement && elRecordingsPlayerWrap.requestFullscreen) {
          elRecordingsPlayerWrap.requestFullscreen().catch(() => {});
        } else if (!on && document.fullscreenElement === elRecordingsPlayerWrap && document.exitFullscreen) {
          document.exitFullscreen().catch(() => {});
        }
      } catch (_err) {
        // Fallback CSS fullscreen already active
      }
    }
  }

  function closeCameraModal() {
    setCameraHelpOpen(false);
    setCameraFullscreen(false);
    stopCameraStream();
    state.activeCameraId = null;
    state.activeCameraDoorOpenerId = null;
    state.activeCameraDoorOpenerName = null;
    elCameraBackdrop.classList.add("hidden");
    document.body.style.overflow = "";
  }

  async function executeOpenDoor() {
    if (!state.activeCameraDoorOpenerId) return;
    try {
      const resp = await fetch("./api/doorbell/open-door", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ device_id: state.activeCameraDoorOpenerId }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      if (data.device) {
        upsertDevice(data.device);
        renderDevices();
      }
      showToast(`${state.activeCameraDoorOpenerName || "Haustüre"} wurde geöffnet`, "success");
    } catch (err) {
      showToast(`Türöffner fehlgeschlagen: ${err.message}`, "error");
    }
  }

  async function triggerDoorbellTest() {
    try {
      const resp = await fetch("./api/doorbell/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
    } catch (err) {
      showToast(`Klingel-Test fehlgeschlagen: ${err.message}`, "error");
    }
  }

  const SEEN_DOORBELL_SESSION_KEY = "ohc_seen_doorbell_ts";
  let deepLinkConsumed = false;

  function markDoorbellSeen(timestamp) {
    if (!timestamp) return;
    try {
      window.sessionStorage.setItem(SEEN_DOORBELL_SESSION_KEY, String(timestamp));
    } catch (_err) {
      // Ignore
    }
  }

  function wasDoorbellSeen(timestamp) {
    if (!timestamp) return false;
    try {
      return window.sessionStorage.getItem(SEEN_DOORBELL_SESSION_KEY) === String(timestamp);
    } catch (_err) {
      return false;
    }
  }

  function findDefaultDoorbellCamera() {
    const cams = state.devices.filter(isCamera);
    if (!cams.length) return null;
    const preferred = cams.find((c) => {
      const h = `${c.id} ${c.name || ""} ${c.room || ""} ${c.model || ""}`.toLowerCase();
      return (
        h.includes("haustür") ||
        h.includes("haustur") ||
        h.includes("klingel") ||
        h.includes("doorbell")
      );
    });
    return preferred || cams[0];
  }

  function handleCameraDeepLinkOrRecentDoorbell(recentDoorbell) {
    // 1. Explicit URL deep-link (?doorbell=1 or ?camera=<entity_id>)
    if (!deepLinkConsumed) {
      const params = new URLSearchParams(window.location.search);
      const isDoorbellParam =
        params.get("doorbell") === "1" || params.get("doorbell") === "true";
      const camParam = (params.get("camera") || "").trim();

      if (isDoorbellParam || camParam) {
        let targetCam = camParam
          ? state.devices.find(
              (d) =>
                isCamera(d) &&
                (d.id === camParam || d.ha_entity_id === camParam)
            )
          : null;
        if (!targetCam && isDoorbellParam) {
          targetCam = findDefaultDoorbellCamera();
        }
        if (targetCam) {
          deepLinkConsumed = true;
          try {
            params.delete("doorbell");
            params.delete("camera");
            const qs = params.toString();
            const cleanUrl = `${window.location.pathname}${qs ? `?${qs}` : ""}${window.location.hash}`;
            window.history.replaceState({}, "", cleanUrl);
          } catch (_err) {
            // Ignore
          }
          if (recentDoorbell && recentDoorbell.timestamp) {
            markDoorbellSeen(recentDoorbell.timestamp);
          }
          openCameraModal(targetCam, {
            isDoorbell: isDoorbellParam,
            doorbellTitle: isDoorbellParam
              ? `Es klingelt an der ${targetCam.name || "Haustüre"}!`
              : "",
          });
          return;
        }
      }
    }

    // 2. Recent doorbell ring within 45s (works seamlessly when tapped via HA Companion App Ingress!)
    if (
      recentDoorbell &&
      recentDoorbell.timestamp &&
      !wasDoorbellSeen(recentDoorbell.timestamp) &&
      (!elCameraBackdrop || elCameraBackdrop.classList.contains("hidden"))
    ) {
      handleDoorbellRing(recentDoorbell);
    }
  }

  function handleDoorbellRing(msg) {
    // Strictly SILENT: no audio chime and no forced vibration so smartphone DND ("Nicht stören") is always respected!
    if (msg.timestamp) {
      markDoorbellSeen(msg.timestamp);
    }
    const camId = msg.camera_id;
    let cameraDevice = camId
      ? state.devices.find((d) => d.id === camId || d.ha_entity_id === camId)
      : null;
    if (!cameraDevice && camId) {
      cameraDevice = {
        id: camId,
        type: "ha_camera",
        name: msg.camera_name || "Haustüre",
        room: msg.camera_room || "",
        vendor: "Google Nest",
        model: "Doorbell",
      };
    }

    if (cameraDevice) {
      openCameraModal(cameraDevice, {
        isDoorbell: true,
        doorbellTitle: msg.title || "Es klingelt an der Haustüre!",
        doorOpenerId: msg.door_opener_id || null,
        doorOpenerName: msg.door_opener_name || null,
      });
    } else {
      showToast(msg.title || "Es klingelt an der Haustüre!", "info");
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
        if (msg.type === "init") {
          handleCameraDeepLinkOrRecentDoorbell(msg.recent_doorbell || null);
        }
      } else if (msg.type === "device_update" && msg.device) {
        upsertDevice(msg.device);
        renderDevices();
        if (
          msg.device.type === "ha_caretaker" &&
          elCaretakerBackdrop &&
          !elCaretakerBackdrop.classList.contains("hidden") &&
          caretakerTab !== "settings" &&
          !caretakerDirty
        ) {
          loadCaretakerState({ preserveDraft: true }).catch(() => {});
        }
      } else if (msg.type === "energy_update") {
        state.energy = msg.energy || null;
        renderEnergyBar();
        if (typeof window.onEnergyPortalWsTick === "function") {
          window.onEnergyPortalWsTick(state.energy);
        }
      } else if (msg.type === "scan_status") {
        state.scanning = Boolean(msg.scanning);
        updateScanUi();
      } else if (msg.type === "doorbell_ring") {
        handleDoorbellRing(msg);
      } else if (msg.type === "recording_status") {
        state.activeRecordingCameras = Array.isArray(msg.active_cameras)
          ? msg.active_cameras
          : [];
        updateRecordingsHeaderUi();
        if (msg.completed && msg.completed.filename) {
          showToast(
            `Aufnahme gespeichert: ${msg.completed.camera_name || "Kamera"} (${msg.completed.trigger_label || "Clip"})`,
            "success"
          );
          if (elRecordingsBackdrop && !elRecordingsBackdrop.classList.contains("hidden")) {
            loadRecordings();
          }
        }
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

  // Recordings Gallery & Manual Recording Logic
  function formatFileSize(bytes) {
    const n = Number(bytes || 0);
    if (n >= 1024 * 1024) {
      return `${(n / (1024 * 1024)).toLocaleString("de-DE", {
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
      })} MB`;
    }
    return `${Math.max(1, Math.round(n / 1024))} KB`;
  }

  function formatGermanDateTime(isoStr) {
    if (!isoStr) return "";
    const dt = new Date(isoStr);
    if (Number.isNaN(dt.getTime())) return isoStr;
    return `${dt.toLocaleDateString("de-DE", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
    })} · ${dt.toLocaleTimeString("de-DE", {
      hour: "2-digit",
      minute: "2-digit",
    })} Uhr`;
  }

  function triggerIconFor(trigger) {
    if (trigger === "doorbell" || trigger === "preroll_doorbell") return "🔔";
    if (trigger === "person" || trigger === "preroll_person") return "🚶";
    if (trigger === "blu_motion") return "📡";
    if (trigger === "garage_door") return "🚪";
    if (trigger === "garage_door_motion") return "🚪🏃";
    if (trigger === "manual") return "⏺";
    return "⚡";
  }

  function renderRecordingsFilterPills() {
    if (!elRecordingsFilterRow) return;
    const cams = state.devices.filter(isCamera);
    const pills = [
      { id: "", label: "Alle Kameras" },
      ...cams.map((c) => ({ id: c.id, label: c.name || c.id })),
    ];
    elRecordingsFilterRow.innerHTML = pills
      .map(
        (p) =>
          `<button type="button" class="filter-pill ${
            state.recordingsFilterCameraId === p.id ? "active" : ""
          }" data-rec-cam="${escapeHtml(p.id)}">${escapeHtml(p.label)}</button>`
      )
      .join("");
  }

  function selectRecording(item) {
    if (!item || !elRecordingsPlayerWrap || !elRecordingsPlayer) return;
    state.selectedRecordingFile = item.filename;
    elRecordingsPlayer.src = item.video_url;
    elRecordingsPlayer.load();
    elRecordingsPlayer.play().catch(() => {});
    elRecordingsPlayerMeta.textContent = `${item.camera_name} · ${formatGermanDateTime(
      item.created_at
    )} · ${item.trigger_label}`;
    if (elRecordingsDownloadLink) {
      elRecordingsDownloadLink.href = item.video_url;
      elRecordingsDownloadLink.setAttribute("download", item.filename);
    }
    elRecordingsPlayerWrap.classList.remove("hidden");
    renderRecordingsList();
  }

  function renderRecordingsList() {
    if (!elRecordingsList) return;
    if (!state.recordings.length) {
      elRecordingsList.innerHTML = `<div class="recordings-empty">
        Noch keine Aufnahmen gespeichert.<br>
        Bei Bewegung, Person oder Klingeln werden Clips automatisch für ${escapeHtml(
          String(state.recordingsMeta?.retention_days ?? 30)
        )} Tage lokal gespeichert.
      </div>`;
      return;
    }

    elRecordingsList.innerHTML = state.recordings
      .map((item) => {
        const active = item.filename === state.selectedRecordingFile;
        const isPreroll = String(item.trigger || "").startsWith("preroll_");
        const trigClass = isPreroll
          ? "preroll"
          : item.trigger === "doorbell"
            ? "doorbell"
            : item.trigger === "garage_door_motion"
              ? "garage-motion"
              : item.trigger === "person"
                ? "person"
                : "";
        return `<button type="button" class="recording-item ${active ? "active" : ""}" data-rec-file="${escapeHtml(
          item.filename
        )}">
          <span class="recording-item-main">
            <span class="recording-item-title">${escapeHtml(item.camera_name)}</span>
            <span class="recording-item-sub">${escapeHtml(
              formatGermanDateTime(item.created_at)
            )}</span>
          </span>
          <span class="recording-item-right">
            <span class="recording-trigger-pill ${trigClass}">${triggerIconFor(
              item.trigger
            )} ${escapeHtml(item.trigger_label)}</span>
            <span class="recording-size">${escapeHtml(formatFileSize(item.size_bytes))}</span>
          </span>
        </button>`;
      })
      .join("");
  }

  async function loadRecordings() {
    if (!elRecordingsSummary) return;
    renderRecordingsFilterPills();
    try {
      const qs = state.recordingsFilterCameraId
        ? `?camera_id=${encodeURIComponent(state.recordingsFilterCameraId)}`
        : "";
      const resp = await fetch(`./api/recordings${qs}`, { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      state.recordings = Array.isArray(data.recordings) ? data.recordings : [];
      state.recordingsMeta = data;
      state.activeRecordingCameras = Array.isArray(data.active_cameras)
        ? data.active_cameras
        : [];
      updateRecordingsHeaderUi();

      const sizeText = `${Number(data.total_size_mb || 0).toLocaleString("de-DE", {
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
      })} MB`;
      const activeSuffix =
        state.activeRecordingCameras.length > 0 ? " · ⏺ Aufnahme läuft…" : "";
      elRecordingsSummary.textContent = `${data.count ?? 0} Clips · ${sizeText} · ${
        data.retention_days ?? 30
      } Tage Speicher${activeSuffix}`;

      if (
        state.selectedRecordingFile &&
        !state.recordings.some((r) => r.filename === state.selectedRecordingFile)
      ) {
        state.selectedRecordingFile = null;
        elRecordingsPlayerWrap.classList.add("hidden");
        elRecordingsPlayer.pause();
        elRecordingsPlayer.removeAttribute("src");
      }

      renderRecordingsList();
    } catch (err) {
      elRecordingsSummary.textContent = `Fehler beim Laden: ${err.message}`;
    }
  }

  function openRecordingsModal() {
    if (!elRecordingsBackdrop) return;
    setModalHelpOpen("recordings", false);
    elRecordingsBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";
    loadRecordings();
  }

  function closeRecordingsModal() {
    setRecordingsFullscreen(false);
    setModalHelpOpen("recordings", false);
    if (!elRecordingsBackdrop) return;
    if (elRecordingsPlayer) {
      try {
        elRecordingsPlayer.pause();
      } catch (_err) {
        // Ignore
      }
    }
    elRecordingsBackdrop.classList.add("hidden");
    if (!elCameraBackdrop || elCameraBackdrop.classList.contains("hidden")) {
      document.body.style.overflow = "";
    }
  }

  async function deleteSelectedRecording() {
    const filename = state.selectedRecordingFile;
    if (!filename || state.familyMode) return;
    try {
      const resp = await fetch(
        `./api/recordings/${encodeURIComponent(filename)}`,
        { method: "DELETE" }
      );
      if (!resp.ok) {
        const data = await resp.json().catch(() => ({}));
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      state.selectedRecordingFile = null;
      if (elRecordingsPlayer) {
        elRecordingsPlayer.pause();
        elRecordingsPlayer.removeAttribute("src");
      }
      if (elRecordingsPlayerWrap) {
        elRecordingsPlayerWrap.classList.add("hidden");
      }
      showToast("Aufnahme gelöscht", "success");
      loadRecordings();
    } catch (err) {
      showToast(`Löschen fehlgeschlagen: ${err.message}`, "error");
    }
  }

  async function triggerManualRecording(cameraId) {
    if (!cameraId) return;
    try {
      const resp = await fetch("./api/recordings/trigger", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ camera_id: cameraId }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      showToast(
        `Aufnahme gestartet (${data.duration_seconds ?? 25} Sek. inkl. Ton)…`,
        "success"
      );
    } catch (err) {
      showToast(`Aufnahme fehlgeschlagen: ${err.message}`, "error");
    }
  }

  function openSearchBar() {
    state.searchOpen = true;
    if (elHeaderSearchBar) elHeaderSearchBar.classList.remove("hidden");
    if (elSearchToggleBtn) {
      elSearchToggleBtn.classList.add("active");
      elSearchToggleBtn.setAttribute("aria-expanded", "true");
    }
    if (elDeviceSearchInput) {
      window.setTimeout(() => {
        elDeviceSearchInput.focus();
        elDeviceSearchInput.select();
      }, 20);
    }
  }

  function closeSearchBar({ clear = true } = {}) {
    state.searchOpen = false;
    if (clear) {
      state.searchQuery = "";
      if (elDeviceSearchInput) elDeviceSearchInput.value = "";
    }
    if (elHeaderSearchBar) elHeaderSearchBar.classList.add("hidden");
    if (elSearchToggleBtn) {
      elSearchToggleBtn.classList.remove("active");
      elSearchToggleBtn.setAttribute("aria-expanded", "false");
    }
    renderDevices();
  }

  function toggleGroupByCategory() {
    state.groupByCategory = !state.groupByCategory;
    try {
      window.localStorage.setItem(
        GROUP_BY_CATEGORY_STORAGE_KEY,
        state.groupByCategory ? "1" : "0"
      );
    } catch (_err) {
      // Ignore
    }
    renderDevices();
    hapticTap();
  }

  async function turnOffCategoryGroup(catId) {
    const catMeta = getCategoryMeta(catId);
    const filtered = getFilteredDevices();
    const targets = filtered.filter(
      (d) =>
        getDeviceCategory(d) === catId &&
        isSwitchable(d) &&
        d.online !== false &&
        d.is_on === true &&
        (d.safety_mode || "normal") !== "readonly"
    );
    if (targets.length === 0) return;

    const execute = async () => {
      let okCount = 0;
      for (const dev of targets) {
        try {
          const resp = await fetch(`./api/devices/${encodeURIComponent(dev.id)}/toggle`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ on: false }),
          });
          if (resp.ok) {
            const data = await resp.json().catch(() => ({}));
            if (data.device) upsertDevice(data.device);
            okCount += 1;
          }
        } catch (_err) {
          // Continue turning off remaining devices
        }
      }
      renderDevices();
      if (okCount > 0) {
        showToast(`${catMeta.icon} ${okCount}× ${catMeta.shortLabel} ausgeschaltet`, "success");
      }
    };

    const hasConfirm = targets.some((d) => (d.safety_mode || "normal") === "confirm");
    if (hasConfirm || targets.length >= 2) {
      const names = targets.slice(0, 5).map((d) => d.name).join(", ");
      const suffix = targets.length > 5 ? ` (+${targets.length - 5} weitere)` : "";
      openConfirmModal({
        title: catId === "light" ? "Alle Lichter ausschalten?" : `Alle in „${catMeta.label}“ ausschalten?`,
        subtitle: `${targets.length} aktive Geräte`,
        message: `Folgende Geräte werden ausgeschaltet: ${names}${suffix}.`,
        okLabel: "Ja, ausschalten",
        onConfirm: execute,
      });
    } else {
      await execute();
    }
  }

  // Event Listeners
  if (elSearchToggleBtn) {
    elSearchToggleBtn.addEventListener("click", () => {
      if (state.searchOpen) {
        closeSearchBar({ clear: true });
      } else {
        openSearchBar();
      }
      hapticTap();
    });
  }
  if (elDeviceSearchInput) {
    elDeviceSearchInput.addEventListener("input", () => {
      state.searchQuery = elDeviceSearchInput.value || "";
      renderDevices();
    });
    elDeviceSearchInput.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        ev.preventDefault();
        closeSearchBar({ clear: true });
      }
    });
  }
  if (elSearchClearBtn) {
    elSearchClearBtn.addEventListener("click", () => {
      closeSearchBar({ clear: true });
      hapticTap();
    });
  }
  if (elCategoryChipBar) {
    elCategoryChipBar.addEventListener("click", (event) => {
      const chip = event.target.closest("[data-cat-filter]");
      if (!chip) return;
      state.userPickedFilter = true;
      state.onlyActive = false;
      state.activeFilter = chip.dataset.catFilter || "all";
      renderDevices();
      hapticTap();
    });
  }
  if (elGroupByCatBtn) {
    elGroupByCatBtn.addEventListener("click", toggleGroupByCategory);
  }
  if (elDeviceGrid) {
    elDeviceGrid.addEventListener("click", (event) => {
      const groupOff = event.target.closest("[data-group-off-cat]");
      if (!groupOff) return;
      event.stopPropagation();
      turnOffCategoryGroup(groupOff.dataset.groupOffCat);
    });
  }
  window.addEventListener("keydown", (ev) => {
    const tag = (document.activeElement && document.activeElement.tagName || "").toLowerCase();
    const isTyping = tag === "input" || tag === "textarea" || tag === "select";
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "f") {
      ev.preventDefault();
      openSearchBar();
    } else if (!isTyping && ev.key === "/" && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
      ev.preventDefault();
      openSearchBar();
    } else if (ev.key === "Escape" && state.searchOpen && !isTyping) {
      closeSearchBar({ clear: true });
    }
  });
  if (elRecordingsBtn) {
    elRecordingsBtn.addEventListener("click", openRecordingsModal);
  }
  if (elFamilyModeBtn) {
    elFamilyModeBtn.addEventListener("click", toggleFamilyMode);
  }
  if (elOnlyActiveBtn) {
    elOnlyActiveBtn.addEventListener("click", toggleOnlyActive);
  }
  if (elRoomOffBtn) {
    elRoomOffBtn.addEventListener("click", () => {
      if (state.activeFilter.startsWith("cat:")) {
        turnOffCategoryGroup(state.activeFilter.slice(4));
      } else {
        turnOffCurrentRoom(false);
      }
    });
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
  if (elDoorbellTestBtn) {
    elDoorbellTestBtn.addEventListener("click", triggerDoorbellTest);
  }
  elMarkSeenBtn.addEventListener("click", markAllSeen);

  if (elMenuBtn) {
    elMenuBtn.addEventListener("click", openNavDrawer);
  }
  if (elHeaderViewBtn) {
    elHeaderViewBtn.addEventListener("click", openNavDrawer);
  }
  if (elDrawerCloseBtn) {
    elDrawerCloseBtn.addEventListener("click", closeNavDrawer);
  }
  if (elNavDrawerBackdrop) {
    elNavDrawerBackdrop.addEventListener("click", (event) => {
      if (event.target === elNavDrawerBackdrop) {
        closeNavDrawer();
      }
    });
  }
  if (elNavDrawer) {
    elNavDrawer.addEventListener("click", (event) => {
      const item = event.target.closest(".drawer-nav-item");
      if (!item) return;
      state.userPickedFilter = true;
      state.onlyActive = false;
      state.activeFilter = item.dataset.filter || "all";
      if (state.searchOpen || (state.searchQuery || "").trim()) {
        closeSearchBar({ clear: true });
      } else {
        renderDevices();
      }
      closeNavDrawer();
      hapticTap();
    });
  }
  [
    [elDrawerViewsSection, elDrawerViewsToggle, elDrawerViews],
    [elDrawerCategoriesSection, elDrawerCategoriesToggle, elDrawerCategories],
    [elDrawerRoomsSection, elDrawerRoomsToggle, elDrawerRooms],
  ].forEach(([sectionEl, toggleEl, listEl]) => {
    if (!toggleEl || !listEl) return;
    toggleEl.addEventListener("click", () => {
      const nextOpen = listEl.classList.contains("hidden");
      setDrawerSectionOpen(sectionEl, toggleEl, listEl, nextOpen);
      hapticTap();
    });
  });
  if (elDrawerSettingsToggle) {
    elDrawerSettingsToggle.addEventListener("click", () => {
      const nextOpen = elDrawerSettingsBody ? elDrawerSettingsBody.classList.contains("hidden") : false;
      setDrawerSettingsOpen(nextOpen);
      hapticTap();
    });
  }
  if (elThemeSegmented) {
    elThemeSegmented.addEventListener("click", (event) => {
      const btn = event.target.closest("[data-theme-choice]");
      if (!btn) return;
      applyTheme(btn.dataset.themeChoice, true);
      hapticTap();
    });
  }
  if (elFontSizeSegmented) {
    elFontSizeSegmented.addEventListener("click", (event) => {
      const btn = event.target.closest("[data-font-choice]");
      if (!btn) return;
      applyFontSize(btn.dataset.fontChoice, true);
      hapticTap();
    });
  }

  // =========================================================================
  // Universal Rich Device Detail Control Sheet (Phases 1, 2 & 3)
  // =========================================================================

  const SHELLY_COLOR_PRESETS = [
    { label: "Rot", rgb: [255, 0, 0], css: "#d94040", darkText: false },
    { label: "Grün", rgb: [0, 255, 0], css: "#7ec252", darkText: false },
    { label: "Blau", rgb: [0, 0, 255], css: "#2f86d6", darkText: false },
    { label: "Gelb", rgb: [255, 255, 0], css: "#f2e548", darkText: true },
  ];

  const SHELLY_WHITE_PRESETS = [
    { label: "Warm", ct: 3000, css: "#f5a65b", darkText: true },
    { label: "Weiß", ct: 4500, css: "#ffffff", darkText: true },
    { label: "Kalt", ct: 6500, css: "#c4d7ff", darkText: true },
  ];

  const SHELLY_EFFECT_LABELS = [
    { id: 0, label: "Aus" },
    { id: 1, label: "Meteor" },
    { id: 2, label: "Übergang" },
    { id: 3, label: "Blitz" },
    { id: 4, label: "Atem" },
  ];

  function rgbToHex(rgb) {
    if (!Array.isArray(rgb) || rgb.length !== 3) return "#ff0000";
    return (
      "#" +
      rgb
        .map((c) => Math.max(0, Math.min(255, Number(c) || 0)).toString(16).padStart(2, "0"))
        .join("")
    );
  }

  function hexToRgb(hex) {
    const clean = String(hex || "").replace("#", "");
    if (clean.length !== 6) return [255, 213, 114];
    return [
      parseInt(clean.slice(0, 2), 16),
      parseInt(clean.slice(2, 4), 16),
      parseInt(clean.slice(4, 6), 16),
    ];
  }

  function hsvToRgb(h, s, v) {
    const hh = ((h % 360) + 360) % 360;
    const c = v * s;
    const x = c * (1 - Math.abs(((hh / 60) % 2) - 1));
    const m = v - c;
    let r = 0;
    let g = 0;
    let b = 0;
    if (hh < 60) {
      r = c;
      g = x;
    } else if (hh < 120) {
      r = x;
      g = c;
    } else if (hh < 180) {
      g = c;
      b = x;
    } else if (hh < 240) {
      g = x;
      b = c;
    } else if (hh < 300) {
      r = x;
      b = c;
    } else {
      r = c;
      b = x;
    }
    return [Math.round((r + m) * 255), Math.round((g + m) * 255), Math.round((b + m) * 255)];
  }

  function rgbToHsv(r, g, b) {
    const rn = Math.max(0, Math.min(255, Number(r) || 0)) / 255;
    const gn = Math.max(0, Math.min(255, Number(g) || 0)) / 255;
    const bn = Math.max(0, Math.min(255, Number(b) || 0)) / 255;
    const max = Math.max(rn, gn, bn);
    const min = Math.min(rn, gn, bn);
    const d = max - min;
    let h = 0;
    if (d > 1e-6) {
      if (max === rn) h = ((gn - bn) / d + (gn < bn ? 6 : 0)) * 60;
      else if (max === gn) h = ((bn - rn) / d + 2) * 60;
      else h = ((rn - gn) / d + 4) * 60;
    }
    const s = max > 1e-6 ? d / max : 0;
    return { h, s, v: max };
  }

  function kelvinToCss(k, minK = 3000, maxK = 6500) {
    const t = Math.max(0, Math.min(1, (k - minK) / Math.max(1, maxK - minK)));
    let r;
    let g;
    let b;
    if (t <= 0.5) {
      const u = t / 0.5;
      r = 255;
      g = Math.round(166 + (255 - 166) * u);
      b = Math.round(88 + (255 - 88) * u);
    } else {
      const u = (t - 0.5) / 0.5;
      r = Math.round(255 - (255 - 196) * u);
      g = Math.round(255 - (255 - 218) * u);
      b = 255;
    }
    return `rgb(${r}, ${g}, ${b})`;
  }

  let lightColorWheelCache = null; // { sizePx, imageData }

  function drawLightWheelCanvas(canvas, mode) {
    if (!canvas) return;
    const cssSize = canvas.clientWidth || 210;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const px = Math.max(120, Math.round(cssSize * dpr));
    if (canvas.width !== px || canvas.height !== px) {
      canvas.width = px;
      canvas.height = px;
    }
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.clearRect(0, 0, px, px);

    const cx = px / 2;
    const cy = px / 2;
    const radius = px / 2 - 2;

    if (mode === "white") {
      ctx.save();
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, Math.PI * 2);
      ctx.closePath();
      ctx.clip();
      const grad = ctx.createLinearGradient(cx - radius, cy, cx + radius, cy);
      grad.addColorStop(0.0, "#ffa24c");
      grad.addColorStop(0.36, "#ffe1be");
      grad.addColorStop(0.5, "#ffffff");
      grad.addColorStop(0.7, "#e8f1ff");
      grad.addColorStop(1.0, "#bdd6ff");
      ctx.fillStyle = grad;
      ctx.fillRect(0, 0, px, px);
      ctx.restore();
      return;
    }

    if (lightColorWheelCache && lightColorWheelCache.sizePx === px) {
      ctx.putImageData(lightColorWheelCache.imageData, 0, 0);
      return;
    }

    const img = ctx.createImageData(px, px);
    const data = img.data;
    for (let y = 0; y < px; y += 1) {
      const dy = y - cy;
      for (let x = 0; x < px; x += 1) {
        const dx = x - cx;
        const dist = Math.hypot(dx, dy);
        if (dist > radius + 1) continue;
        const idx = (y * px + x) * 4;
        // Exact Shelly Color Wheel orientation: Red at 3 o'clock (0°), Yellow 5 o'clock, Green 7 o'clock, Cyan 9 o'clock, Blue 11 o'clock
        const hue = ((Math.atan2(dy, dx) * 180) / Math.PI + 360) % 360;
        const sat = Math.min(1, dist / radius);
        const [r, g, b] = hsvToRgb(hue, sat, 1);
        const alpha = dist > radius ? Math.max(0, Math.round((1 - (dist - radius)) * 255)) : 255;
        data[idx] = r;
        data[idx + 1] = g;
        data[idx + 2] = b;
        data[idx + 3] = alpha;
      }
    }
    ctx.putImageData(img, 0, 0);
    lightColorWheelCache = { sizePx: px, imageData: img };
  }

  function getRoomRgbPeers(device) {
    const roomKey = String(device && device.room ? device.room : "").trim().toLowerCase();
    if (!roomKey) return [];
    return state.devices.filter(
      (d) =>
        d.id !== device.id &&
        d.visible !== false &&
        String(d.room || "").trim().toLowerCase() === roomKey &&
        d.safety_mode !== "readonly" &&
        (hasCapability(d, "rgb") || d.type === "govee_lan")
    );
  }

  function formatMinutesDe(totalMin) {
    if (typeof totalMin !== "number" || Number.isNaN(totalMin) || totalMin <= 0) return "—";
    const h = Math.floor(totalMin / 60);
    const m = Math.round(totalMin % 60);
    return h > 0 ? `${h} Std ${m} Min` : `${m} Min`;
  }

  async function sendDeviceControl(deviceId, payload, { toastMsg = "", silent = false } = {}) {
    try {
      const resp = await fetch(`./api/devices/${encodeURIComponent(deviceId)}/control`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      if (data.device) {
        upsertDevice(data.device);
        renderDevices();
        if (activeDetailDeviceId === data.device.id && !lightWheelDragging) {
          renderDetailModal(data.device);
        }
      }
      if (toastMsg && !silent) showToast(toastMsg, "success");
      if (!silent) hapticTap();
      return true;
    } catch (err) {
      const msg = String(err.message || "Unbekannter Fehler");
      if (!silent) {
        showToast(
          msg.startsWith("Steuerung fehlgeschlagen") ? msg : `Steuerung fehlgeschlagen: ${msg}`,
          "error"
        );
      }
      return false;
    }
  }

  let routerMeshOpen = false;
  let routerMeshFilter = "all";
  const routerMeshCollapsedNodes = new Set();
  let froniusSocDraft = null;
  let vitocalHistoryOpen = false;
  let vitocalHistoryTab = "winter";
  let lightActiveTab = "color";
  let lightEffectsOpen = false;
  let lightWheelDragging = false;
  let lightWheelThrottleTimer = null;
  let lightWheelLastSentAt = 0;
  let lightWheelPendingPayload = null;

  const HELP_CACHE_KEY = "offline_home_help_cache_v1";
  let helpRegistry = { version: "", modals: {}, devices: {} };
  let helpRegistryPromise = null;
  let appHelpTab = "all";
  let appHelpQuery = "";

  try {
    const cachedHelpRaw = localStorage.getItem(HELP_CACHE_KEY);
    if (cachedHelpRaw) {
      const parsedHelp = JSON.parse(cachedHelpRaw);
      if (parsedHelp && typeof parsedHelp === "object" && parsedHelp.modals && parsedHelp.devices) {
        helpRegistry = parsedHelp;
      }
    }
  } catch (_err) {
    // Ignore storage errors
  }

  async function loadHelpRegistry({ force = false } = {}) {
    if (!force && helpRegistryPromise) return helpRegistryPromise;
    helpRegistryPromise = (async () => {
      try {
        const resp = await fetch("./api/help", { cache: "no-store" });
        if (!resp.ok) return helpRegistry;
        const data = await resp.json();
        if (data && typeof data === "object" && data.modals && data.devices) {
          helpRegistry = data;
          try {
            localStorage.setItem(HELP_CACHE_KEY, JSON.stringify(data));
          } catch (_err) {
            // Ignore quota errors
          }
          if (elAppHelpBackdrop && !elAppHelpBackdrop.classList.contains("hidden")) {
            renderAppHelpModal();
          }
          if (activeDetailDeviceId && elDetailHelpPanel && !elDetailHelpPanel.classList.contains("hidden")) {
            const dev = state.devices.find((d) => d.id === activeDetailDeviceId);
            if (dev) elDetailHelpPanel.innerHTML = renderHelpPanelHtml(getDeviceHelpContent(dev), "detail");
          }
          if (caretakerHelpOpen && elCaretakerHelpPanel) {
            elCaretakerHelpPanel.innerHTML = renderHelpPanelHtml(getModalHelpContent("caretaker"), "caretaker");
          }
        }
      } catch (_err) {
        // Offline fallback uses localStorage cache
      }
      return helpRegistry;
    })();
    return helpRegistryPromise;
  }

  function renderHelpPanelHtml(help, scope, { hideClose = false } = {}) {
    if (!help) return "";
    const blocksHtml = Array.isArray(help.blocks)
      ? `<div class="help-blocks-list">
          ${help.blocks
            .map(
              (blk) => `
                <div class="help-block">
                  <strong>${blk.heading}</strong>
                  <ul>
                    ${(blk.items || []).map((item) => `<li>${item}</li>`).join("")}
                  </ul>
                </div>
              `
            )
            .join("")}
        </div>`
      : "";
    const warnHtml = help.warning
      ? `<div class="help-warn-box">${help.warning}</div>`
      : "";
    const ver = help.version || helpRegistry.version || "";
    const footerHtml = ver
      ? `<div class="help-panel-footer">
          <span>Offline Home Hilfe-Standard</span>
          <span class="help-panel-version">Stand: v${escapeHtml(ver)}</span>
        </div>`
      : "";
    const closeBtnHtml = hideClose
      ? ""
      : `<button type="button" class="help-panel-close-btn" data-help-close="${escapeHtml(scope)}">Ausblenden</button>`;
    return `
      <div class="help-panel-head">
        <span class="help-panel-title">📖 ${escapeHtml(help.title || "Hilfe & Anleitung")}</span>
        ${closeBtnHtml}
      </div>
      ${help.intro ? `<p class="help-panel-intro">${help.intro}</p>` : ""}
      ${blocksHtml}
      ${warnHtml}
      ${footerHtml}
    `;
  }

  function getModalHelpContent(modalKey, { titleOverride = "" } = {}) {
    const entry = (helpRegistry.modals && helpRegistry.modals[modalKey]) || null;
    if (!entry) {
      loadHelpRegistry();
      return {
        title: titleOverride || "Hilfe & Anleitung",
        intro: "Hilfetexte werden geladen …",
        blocks: [],
        warning: null,
        version: helpRegistry.version || "",
      };
    }
    return {
      ...entry,
      title: titleOverride || entry.title,
      version: helpRegistry.version || "",
    };
  }

  function resolveDeviceHelpKey(device) {
    if (!device) return "ha_entity_generic";
    const extra = device.extra || {};
    if (device.type === "ha_system") return "ha_system";
    if (device.type === "fronius") {
      const hasBattery = Boolean(
        extra.byd ||
          extra.soc_limits ||
          extra.soc_auto ||
          extra.battery_soc !== undefined
      );
      return hasBattery ? "fronius_hybrid" : "fronius_symo";
    }
    if (device.type === "ha_climate") {
      return hasCapability(device, "water_heater") ? "vitocal" : "blu_trv";
    }
    if (hasCapability(device, "router_guest_wifi") || hasCapability(device, "router_diag")) {
      return "fritzbox";
    }
    if (device.type === "ha_wallbox") return "wattpilot";
    if (device.type === "ha_powerstation") return "powerstation";
    if (
      isSwitchable(device) &&
      (hasCapability(device, "rgb") ||
        hasCapability(device, "white_channel") ||
        device.type === "govee_lan")
    ) {
      return hasCapability(device, "white_channel") ? "rgbw2" : "rgb_light";
    }
    if (hasCapability(device, "blu_gateway")) return "blu_gateway";
    if (device.type === "ha_smoke") return "ha_smoke";
    if (device.type === "shelly_button") return "shelly_button";
    if (device.type === "ha_pc") return "ha_pc";
    if (
      extra.door_sensor_present ||
      /garagentor/i.test(String(device.name || ""))
    ) {
      return "garage_door_shelly";
    }
    if (extra.printer_status) return "ha_printer";
    if (device.type === "shelly_gen1" || device.type === "shelly_gen2") {
      return "shelly_switch";
    }
    return "ha_entity_generic";
  }

  function getDeviceHelpContent(device) {
    if (!device) return null;
    const key = resolveDeviceHelpKey(device);
    const entry =
      (helpRegistry.devices && (helpRegistry.devices[key] || helpRegistry.devices.ha_entity_generic)) ||
      null;
    if (!entry) {
      loadHelpRegistry();
      return {
        title: device.name || "Gerätesteuerung",
        intro: "Hilfetext wird geladen …",
        blocks: [],
        warning: null,
        version: helpRegistry.version || "",
      };
    }
    return { ...entry, version: helpRegistry.version || "" };
  }

  function getCameraHelpContent(device) {
    const name = (device && device.name) || "Live-Ansicht";
    return getModalHelpContent("camera", { titleOverride: `Kamera-Hilfe: ${name}` });
  }

  const MODAL_HELP_BINDINGS = {
    voice: {
      modalKey: "voice",
      btn: () => elVoiceHelpBtn,
      panel: () => elVoiceHelpPanel,
      sheet: () => elVoiceBackdrop && elVoiceBackdrop.querySelector(".voice-sheet"),
    },
    edit: {
      modalKey: "edit_device",
      btn: () => elEditHelpBtn,
      panel: () => elEditHelpPanel,
      sheet: () => document.getElementById("edit-modal"),
    },
    recordings: {
      modalKey: "recordings",
      btn: () => elRecordingsHelpBtn,
      panel: () => elRecordingsHelpPanel,
      sheet: () => elRecordingsBackdrop && elRecordingsBackdrop.querySelector(".recordings-sheet"),
    },
    shelly_fw: {
      modalKey: "shelly_fw",
      btn: () => elShellyFwHelpBtn,
      panel: () => elShellyFwHelpPanel,
      sheet: () => elShellyFwBackdrop && elShellyFwBackdrop.querySelector(".detail-sheet"),
    },
    ga: {
      modalKey: "google_assistant",
      btn: () => elGaHelpBtn,
      panel: () => elGaHelpPanel,
      sheet: () => elGaBackdrop && elGaBackdrop.querySelector(".ga-sheet"),
    },
  };

  function setModalHelpOpen(scope, open) {
    const cfg = MODAL_HELP_BINDINGS[scope];
    if (!cfg) return;
    const btn = cfg.btn();
    const panel = cfg.panel();
    if (!btn || !panel) return;
    const isOpen = Boolean(open);
    if (isOpen) {
      panel.innerHTML = renderHelpPanelHtml(getModalHelpContent(cfg.modalKey), scope);
    }
    panel.classList.toggle("hidden", !isOpen);
    btn.classList.toggle("active", isOpen);
    btn.setAttribute("aria-expanded", String(isOpen));
    if (isOpen) {
      const sheet = cfg.sheet();
      if (sheet) sheet.scrollTop = 0;
    }
  }

  function setDetailHelpOpen(open) {
    if (!elDetailHelpPanel || !elDetailHelpBtn) return;
    const canShow = !elDetailHelpBtn.classList.contains("hidden");
    const isOpen = Boolean(open) && canShow;
    if (isOpen && activeDetailDeviceId) {
      const dev = state.devices.find((d) => d.id === activeDetailDeviceId);
      if (dev) {
        elDetailHelpPanel.innerHTML = renderHelpPanelHtml(getDeviceHelpContent(dev), "detail");
      }
    }
    elDetailHelpPanel.classList.toggle("hidden", !isOpen);
    elDetailHelpBtn.classList.toggle("active", isOpen);
    elDetailHelpBtn.setAttribute("aria-expanded", String(isOpen));
    if (isOpen && elDetailBackdrop) {
      const sheet = elDetailBackdrop.querySelector(".detail-sheet");
      if (sheet) sheet.scrollTop = 0;
    }
  }

  function setCameraHelpOpen(open) {
    if (!elCameraHelpPanel || !elCameraHelpBtn) return;
    const isOpen = Boolean(open);
    if (isOpen && state.activeCameraDeviceId) {
      const dev = state.devices.find((d) => d.id === state.activeCameraDeviceId);
      elCameraHelpPanel.innerHTML = renderHelpPanelHtml(getCameraHelpContent(dev), "camera");
    }
    elCameraHelpPanel.classList.toggle("hidden", !isOpen);
    elCameraHelpBtn.classList.toggle("active", isOpen);
    elCameraHelpBtn.setAttribute("aria-expanded", String(isOpen));
    if (isOpen && elCameraBackdrop) {
      const sheet = elCameraBackdrop.querySelector(".camera-sheet");
      if (sheet) sheet.scrollTop = 0;
    }
  }

  function renderAppHelpModal() {
    if (!elAppHelpBody || !elAppHelpTabs) return;
    const ver = helpRegistry.version || "";
    if (elAppHelpSubtitle) {
      elAppHelpSubtitle.textContent = ver
        ? `Einheitliche Anleitung zu allen Bereichen & Geräten · Stand v${ver}`
        : "Einheitliche Anleitung zu allen Bereichen & Geräten";
    }
    const tabs = [
      { id: "all", label: "Alle Themen" },
      { id: "guide", label: "App & Funktionen" },
      { id: "devices", label: "Geräte-Hilfen" },
    ];
    elAppHelpTabs.innerHTML = tabs
      .map(
        (t) => `<button type="button" class="app-help-tab ${appHelpTab === t.id ? "active" : ""}" data-app-help-tab="${t.id}" role="tab" aria-selected="${appHelpTab === t.id}">${t.label}</button>`
      )
      .join("");

    const entries = [];
    const modals = helpRegistry.modals || {};
    const devicesMap = helpRegistry.devices || {};
    if (appHelpTab === "all" || appHelpTab === "guide") {
      Object.entries(modals).forEach(([key, val]) => {
        entries.push({ key: `modal_${key}`, entry: val });
      });
    }
    if (appHelpTab === "all" || appHelpTab === "devices") {
      Object.entries(devicesMap).forEach(([key, val]) => {
        entries.push({ key: `device_${key}`, entry: val });
      });
    }

    const q = (appHelpQuery || "").trim().toLowerCase();
    const filtered = q
      ? entries.filter(({ entry }) => {
          const hay = [
            entry.title || "",
            entry.intro || "",
            ...(entry.keywords || []),
            ...(entry.blocks || []).flatMap((b) => [b.heading || "", ...(b.items || [])]),
            entry.warning || "",
          ]
            .join(" ")
            .toLowerCase();
          return hay.includes(q);
        })
      : entries;

    if (!filtered.length) {
      elAppHelpBody.innerHTML = `<div class="app-help-empty">Keine passenden Hilfethemen zu „${escapeHtml(appHelpQuery)}“ gefunden.</div>`;
      return;
    }

    elAppHelpBody.innerHTML = filtered
      .map(
        ({ key, entry }) =>
          `<section class="detail-help-panel app-help-entry">${renderHelpPanelHtml(entry, key, { hideClose: true })}</section>`
      )
      .join("");
  }

  function openAppHelpModal() {
    if (!elAppHelpBackdrop) return;
    closeNavDrawer();
    appHelpQuery = "";
    appHelpTab = "all";
    if (elAppHelpSearch) elAppHelpSearch.value = "";
    elAppHelpBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";
    renderAppHelpModal();
    loadHelpRegistry();
  }

  function closeAppHelpModal() {
    if (!elAppHelpBackdrop) return;
    elAppHelpBackdrop.classList.add("hidden");
    document.body.style.overflow = "";
  }

  function initHelpSystem() {
    Object.entries(MODAL_HELP_BINDINGS).forEach(([scope, cfg]) => {
      const btn = cfg.btn();
      const panel = cfg.panel();
      if (btn) {
        btn.addEventListener("click", () => {
          const nextOpen = panel ? panel.classList.contains("hidden") : false;
          setModalHelpOpen(scope, nextOpen);
        });
      }
      if (panel) {
        panel.addEventListener("click", (event) => {
          if (event.target.closest("[data-help-close]")) {
            setModalHelpOpen(scope, false);
          }
        });
      }
    });

    if (elAppHelpOpenBtn) {
      elAppHelpOpenBtn.addEventListener("click", openAppHelpModal);
    }
    if (elAppHelpCloseBtn) {
      elAppHelpCloseBtn.addEventListener("click", closeAppHelpModal);
    }
    if (elAppHelpBackdrop) {
      elAppHelpBackdrop.addEventListener("click", (event) => {
        if (event.target === elAppHelpBackdrop) closeAppHelpModal();
      });
    }
    if (elAppHelpSearch) {
      elAppHelpSearch.addEventListener("input", () => {
        appHelpQuery = elAppHelpSearch.value || "";
        renderAppHelpModal();
      });
    }
    if (elAppHelpTabs) {
      elAppHelpTabs.addEventListener("click", (event) => {
        const tabBtn = event.target.closest("[data-app-help-tab]");
        if (!tabBtn) return;
        appHelpTab = tabBtn.getAttribute("data-app-help-tab") || "all";
        renderAppHelpModal();
      });
    }

    loadHelpRegistry();
  }

  let haSystemData = null;
  let haSystemLoading = false;
  let haSystemBusyAction = null;
  let haSystemConfigCheck = null;
  let haSystemLastResult = null;
  let haSystemPendingConfirm = null;
  let haBackupData = null;
  let haBackupDraft = null;
  let haBackupDirty = false;
  let haBackupSaving = false;
  let haBackupPollTimer = null;

  const HA_BACKUP_WEEKDAYS = [
    ["monday", "Montag"],
    ["tuesday", "Dienstag"],
    ["wednesday", "Mittwoch"],
    ["thursday", "Donnerstag"],
    ["friday", "Freitag"],
    ["saturday", "Samstag"],
    ["sunday", "Sonntag"],
  ];

  function clearHaBackupPolling() {
    if (haBackupPollTimer) {
      clearTimeout(haBackupPollTimer);
      haBackupPollTimer = null;
    }
  }

  function defaultHaBackupConfig() {
    return {
      enabled: true,
      interval: "weekly",
      weekday: "monday",
      day_of_month: 1,
      time: "03:00",
      max_local_backups: 2,
      max_drive_backups: 5,
      drive_folder_name: "Home Assistant",
    };
  }

  function ensureHaBackupDraft() {
    if (!haBackupDraft) {
      const cfg = (haBackupData && haBackupData.config) || defaultHaBackupConfig();
      haBackupDraft = {
        enabled: cfg.enabled !== false,
        interval: cfg.interval === "monthly" ? "monthly" : "weekly",
        weekday: String(cfg.weekday || "monday").toLowerCase(),
        day_of_month: Number(cfg.day_of_month || 1),
        time: String(cfg.time || "03:00"),
        max_local_backups: Number(cfg.max_local_backups || 2),
        max_drive_backups: Number(cfg.max_drive_backups || 5),
        drive_folder_name: String(cfg.drive_folder_name || "Home Assistant"),
      };
    }
    return haBackupDraft;
  }

  function syncHaBackupDraftFromPayload(payload, { force = false } = {}) {
    if (!payload || !payload.config) return;
    if (!haBackupDraft || !haBackupDirty || force) {
      haBackupDraft = null;
      const cfg = payload.config;
      haBackupDraft = {
        enabled: cfg.enabled !== false,
        interval: cfg.interval === "monthly" ? "monthly" : "weekly",
        weekday: String(cfg.weekday || "monday").toLowerCase(),
        day_of_month: Number(cfg.day_of_month || 1),
        time: String(cfg.time || "03:00"),
        max_local_backups: Number(cfg.max_local_backups || 2),
        max_drive_backups: Number(cfg.max_drive_backups || 5),
        drive_folder_name: String(cfg.drive_folder_name || "Home Assistant"),
      };
      haBackupDirty = false;
    }
  }

  async function fetchHaBackupConfig({ refresh = false } = {}) {
    try {
      const resp = await fetch(`./api/ha/backup/config${refresh ? "?refresh=1" : ""}`, {
        cache: "no-store",
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const payload = await resp.json();
      if (payload && typeof payload === "object") {
        const wasRunning = Boolean(
          haBackupData && haBackupData.progress && haBackupData.progress.running
        );
        haBackupData = payload;
        syncHaBackupDraftFromPayload(payload);
        const isRunning = Boolean(payload.progress && payload.progress.running);
        clearHaBackupPolling();
        const activeDev = activeDetailDeviceId
          ? state.devices.find((d) => d.id === activeDetailDeviceId && d.type === "ha_system")
          : null;
        if (activeDev) {
          if (isRunning) {
            haBackupPollTimer = setTimeout(() => {
              fetchHaBackupConfig({ refresh: false });
            }, 2500);
          } else if (wasRunning) {
            fetchHaSystemData({ refresh: true });
          }
          renderDetailModal(activeDev);
        }
      }
    } catch (_err) {
      // Non-fatal: HA System tile still displays local Supervisor snapshot summary
    }
  }

  function formatHaSysDate(isoStr) {
    if (!isoStr) return "–";
    try {
      const d = new Date(isoStr);
      if (Number.isNaN(d.getTime())) return String(isoStr);
      return d.toLocaleString("de-DE", {
        day: "2-digit",
        month: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch (_err) {
      return String(isoStr);
    }
  }

  async function fetchHaSystemData({ refresh = false } = {}) {
    if (haSystemLoading) return;
    haSystemLoading = true;
    const curDev = activeDetailDeviceId
      ? state.devices.find((d) => d.id === activeDetailDeviceId && d.type === "ha_system")
      : null;
    if (curDev) renderDetailModal(curDev);
    try {
      const resp = await fetch(`./api/ha-system${refresh ? "?refresh=1" : ""}`, {
        cache: "no-store",
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const payload = await resp.json();
      if (payload && payload.system) {
        haSystemData = payload.system;
      }
    } catch (err) {
      showToast(`Home-Assistant-Daten konnten nicht geladen werden: ${err.message}`, "error");
    } finally {
      haSystemLoading = false;
      const activeDev = activeDetailDeviceId
        ? state.devices.find((d) => d.id === activeDetailDeviceId && d.type === "ha_system")
        : null;
      if (activeDev) renderDetailModal(activeDev);
    }
  }

  function renderHaSystemDetailHtml(device) {
    const extra = device.extra || {};
    const sys = haSystemData || {};
    const core = sys.core || {};
    const sup = sys.supervisor || {};
    const osInfo = sys.os || {};
    const host = sys.host || {};
    const db = sys.database || {};
    const entities = sys.entities || {};
    const updates = Array.isArray(sys.updates) ? sys.updates : [];
    const backups = sys.backups || {};
    const addons = sys.addons || {};
    const errLog = sys.error_log || {};
    const automations = sys.automations || {};

    const online = sys.checked_at ? Boolean(sys.online) : device.online !== false;
    const webUrl = device.web_url || sys.web_url || "https://gmeini-ha.duckdns.org/";
    const coreVer = core.version || extra.version || "–";
    const cpuPct = typeof host.cpu_percent === "number" ? host.cpu_percent : extra.cpu_percent;
    const memPct = typeof host.memory_percent === "number" ? host.memory_percent : extra.memory_percent;
    const diskPct = typeof host.disk_percent === "number" ? host.disk_percent : extra.disk_percent;
    const cpuTemp = typeof host.cpu_temp_c === "number" ? host.cpu_temp_c : extra.cpu_temp_c;
    const dbMb = typeof db.size_mb === "number" ? db.size_mb : extra.db_size_mb;
    const uptimeLbl = host.uptime_label || extra.uptime_label || "–";
    const unavailCnt = typeof entities.unavailable_count === "number" ? entities.unavailable_count : (extra.unavailable_count || 0);
    const totalEnt = typeof entities.total === "number" ? entities.total : (extra.entities_total || 0);
    const unavailItems = Array.isArray(entities.unavailable_items) ? entities.unavailable_items : [];
    const addonItems = Array.isArray(addons.items) ? addons.items : [];
    const backupItems = Array.isArray(backups.items) ? backups.items : [];
    const logEntries = Array.isArray(errLog.entries) ? errLog.entries : [];
    const recentAutos = Array.isArray(automations.recent) ? automations.recent : [];

    const fmtNum = (v, unit = "", digits = 1) =>
      typeof v === "number"
        ? `${v.toLocaleString("de-DE", { maximumFractionDigits: digits })}${unit}`
        : "–";

    const isBusy = (key) => haSystemBusyAction === key;

    // Inline Confirmation / PIN Dialog (works reliably in HA Ingress iframe & Mobile WebViews)
    const confirmBoxHtml = haSystemPendingConfirm
      ? `<div class="ha-sys-confirm-box ${haSystemPendingConfirm.danger ? "is-danger" : ""}" id="ha-sys-confirm-box">
          <div class="ha-sys-confirm-title">${escapeHtml(haSystemPendingConfirm.title)}</div>
          ${
            haSystemPendingConfirm.requiresPin
              ? `<div class="ha-sys-confirm-pin-row">
                  <input
                    type="password"
                    inputmode="numeric"
                    autocomplete="one-time-code"
                    id="ha-sys-pin-input"
                    class="ha-sys-pin-input"
                    placeholder="Admin-PIN eingeben…"
                  />
                </div>`
              : `<div class="ha-sys-confirm-sub">Bitte Aktion bestätigen.</div>`
          }
          <div class="ha-sys-confirm-actions">
            <button type="button" class="ha-sys-btn ${haSystemPendingConfirm.danger ? "is-danger" : "is-primary"}" data-ha-sys-action="confirm-exec">
              ${haSystemPendingConfirm.requiresPin ? "🔒 Jetzt ausführen" : "✓ Bestätigen"}
            </button>
            <button type="button" class="ha-sys-btn is-subtle" data-ha-sys-action="confirm-cancel">
              Abbrechen
            </button>
          </div>
        </div>`
      : "";

    // Header + Web-UI CTA
    const headerHtml = `
      <div class="ha-sys-hero">
        <div class="ha-sys-hero-left">
          <span class="ha-sys-pill ${online ? "is-ok" : "is-error"}">${online ? "● Online" : "● Offline"}</span>
          <span class="ha-sys-ver">Core ${escapeHtml(coreVer)}</span>
          ${haSystemLoading ? `<span class="ha-sys-loading">Lädt…</span>` : ""}
        </div>
        <div class="ha-sys-hero-actions">
          <button type="button" class="ha-sys-btn is-subtle" data-ha-sys-action="refresh" ${haSystemLoading ? "disabled" : ""}>
            ↻ Aktualisieren
          </button>
          <a class="ha-sys-btn is-primary" href="${escapeHtml(webUrl)}" target="_blank" rel="noopener noreferrer">
            Weboberfläche ↗
          </a>
        </div>
      </div>
      ${confirmBoxHtml}
    `;

    // A. System & Health
    const memSub =
      typeof host.memory_used_mb === "number" && typeof host.memory_total_mb === "number"
        ? `${Math.round(host.memory_used_mb)} / ${Math.round(host.memory_total_mb)} MB`
        : "";
    const diskSub =
      typeof host.disk_free_gb === "number" && typeof host.disk_total_gb === "number"
        ? `${host.disk_free_gb.toLocaleString("de-DE", { maximumFractionDigits: 1 })} GB frei`
        : "";

    const unavailListHtml = unavailItems.length
      ? `<details class="ha-sys-details">
          <summary>Nicht verfügbare Entitäten anzeigen (${unavailItems.length})</summary>
          <div class="ha-sys-list">
            ${unavailItems
              .map(
                (item) => `<div class="ha-sys-row">
                  <div class="ha-sys-row-main">
                    <span class="ha-sys-row-title">${escapeHtml(item.name || item.entity_id)}</span>
                    <span class="ha-sys-row-sub">${escapeHtml(item.entity_id)}</span>
                  </div>
                  <span class="ha-sys-tag is-warn">${escapeHtml(item.state || "unavailable")}</span>
                </div>`
              )
              .join("")}
          </div>
        </details>`
      : "";

    const sectionA = `
      <section class="detail-section ha-sys-section">
        <div class="ha-sys-section-title">A · System- &amp; Gesundheitsstatus</div>
        <div class="ha-sys-metrics-grid">
          <div class="ha-sys-metric">
            <span class="ha-sys-metric-label">CPU</span>
            <strong class="ha-sys-metric-val">${escapeHtml(fmtNum(cpuPct, " %", 0))}</strong>
          </div>
          <div class="ha-sys-metric ${typeof memPct === "number" && memPct >= 85 ? "is-warn" : ""}">
            <span class="ha-sys-metric-label">RAM</span>
            <strong class="ha-sys-metric-val">${escapeHtml(fmtNum(memPct, " %", 0))}</strong>
            ${memSub ? `<span class="ha-sys-metric-sub">${escapeHtml(memSub)}</span>` : ""}
          </div>
          <div class="ha-sys-metric ${typeof diskPct === "number" && diskPct >= 85 ? "is-warn" : ""}">
            <span class="ha-sys-metric-label">Speicher</span>
            <strong class="ha-sys-metric-val">${escapeHtml(fmtNum(diskPct, " %", 0))}</strong>
            ${diskSub ? `<span class="ha-sys-metric-sub">${escapeHtml(diskSub)}</span>` : ""}
          </div>
          <div class="ha-sys-metric ${typeof cpuTemp === "number" && cpuTemp >= 75 ? "is-warn" : ""}">
            <span class="ha-sys-metric-label">CPU-Temp</span>
            <strong class="ha-sys-metric-val">${escapeHtml(fmtNum(cpuTemp, " °C", 1))}</strong>
          </div>
          <div class="ha-sys-metric">
            <span class="ha-sys-metric-label">Laufzeit</span>
            <strong class="ha-sys-metric-val">${escapeHtml(uptimeLbl)}</strong>
          </div>
          <div class="ha-sys-metric">
            <span class="ha-sys-metric-label">Datenbank</span>
            <strong class="ha-sys-metric-val">${escapeHtml(fmtNum(dbMb, " MB", 1))}</strong>
          </div>
        </div>
        <div class="ha-sys-meta-grid">
          <div><span>HA Core</span><strong>${escapeHtml(coreVer)}</strong></div>
          <div><span>Supervisor</span><strong>${escapeHtml(sup.version || (sup.available ? "Aktiv" : "–"))}</strong></div>
          <div><span>HA OS</span><strong>${escapeHtml(osInfo.version || osInfo.operating_system || "–")}</strong></div>
          <div><span>Host / Board</span><strong>${escapeHtml(osInfo.hostname || osInfo.board || core.machine || "–")}</strong></div>
          <div><span>Entitäten</span><strong>${totalEnt} gesamt · ${unavailCnt} offline</strong></div>
          <div><span>Web-URL</span><strong>${escapeHtml(webUrl.replace(/^https?:\/\//, "").replace(/\/$/, ""))}</strong></div>
        </div>
        ${unavailListHtml}
      </section>
    `;

    // B. Updates & Backups
    const updatesHtml = updates.length
      ? `<div class="ha-sys-list">
          ${updates
            .map(
              (u) => `<div class="ha-sys-row">
                <div class="ha-sys-row-main">
                  <span class="ha-sys-row-title">${escapeHtml(u.title || u.id)}</span>
                  <span class="ha-sys-row-sub">${escapeHtml(u.category || "Update")}</span>
                </div>
                <span class="ha-sys-tag is-info">${escapeHtml(u.installed_version || "?")} → ${escapeHtml(u.latest_version || "?")}</span>
              </div>`
            )
            .join("")}
        </div>`
      : `<div class="ha-sys-empty">✅ Alle Systeme &amp; Add-ons sind aktuell.</div>`;

    const latestBackup = backups.latest || null;
    const bk = haBackupData || {};
    const bkCfg = haBackupDraft || bk.config || defaultHaBackupConfig();
    const bkSt = bk.status || {};
    const bkProg = bk.progress || {};
    const bkLocal = bk.local || {};
    const bkDrive = bk.drive || {};
    const bkNext = bk.next_run || {};
    const driveConfigured = Boolean(bk.drive_configured);
    const localFullCount =
      typeof bkLocal.full_count === "number"
        ? bkLocal.full_count
        : backupItems.filter((b) => String(b.type || "").toLowerCase() === "full").length;
    const localTotalCount =
      typeof bkLocal.total_count === "number" ? bkLocal.total_count : backups.count || 0;
    const driveCount = typeof bkDrive.count === "number" ? bkDrive.count : 0;
    const lastFullSnap = bkLocal.latest_full || latestBackup;
    const lastFullDate = lastFullSnap ? lastFullSnap.date : bkSt.last_run_at;
    const lastFullSize =
      lastFullSnap && typeof lastFullSnap.size_mb === "number"
        ? lastFullSnap.size_mb
        : bkSt.last_backup_size_mb;
    const lastFullSizeStr =
      typeof lastFullSize === "number"
        ? `${lastFullSize.toLocaleString("de-DE", { maximumFractionDigits: 1 })} MB`
        : "–";
    const backupRunning = Boolean(bkProg.running) || isBusy("backup-run-now") || isBusy("backup");
    const folderName = bk.drive_folder_name || bkCfg.drive_folder_name || "Home Assistant";
    const pct = Math.max(0, Math.min(100, Math.round(Number(bkProg.progress_pct || 0))));

    const backupScheduleSubHtml =
      bkCfg.interval === "monthly"
        ? `<label class="ha-bk-field">
             <span>Tag im Monat</span>
             <select class="ha-bk-input" data-ha-bk-field="day_of_month">
               ${Array.from({ length: 28 }, (_, idx) => {
                 const dayNum = idx + 1;
                 return `<option value="${dayNum}"${Number(bkCfg.day_of_month) === dayNum ? " selected" : ""}>${dayNum}. Tag</option>`;
               }).join("")}
             </select>
           </label>`
        : `<label class="ha-bk-field">
             <span>Wochentag</span>
             <select class="ha-bk-input" data-ha-bk-field="weekday">
               ${HA_BACKUP_WEEKDAYS.map(
                 ([val, lbl]) =>
                   `<option value="${val}"${String(bkCfg.weekday || "monday") === val ? " selected" : ""}>${lbl}</option>`
               ).join("")}
             </select>
           </label>`;

    const progressHtml = bkProg.running
      ? `<div class="ha-bk-progress-card">
           <div class="ha-bk-progress-head">
             <strong>⏳ ${escapeHtml(bkProg.step_label || "Vollbackup läuft…")}</strong>
             <span>${pct} %</span>
           </div>
           <div class="ha-bk-progress"><div class="ha-bk-progress-fill" style="width:${pct}%"></div></div>
           ${bkProg.detail ? `<div class="ha-bk-subnote">${escapeHtml(bkProg.detail)}</div>` : ""}
         </div>`
      : "";

    const collisionActive = Boolean(
      bk.collision_info &&
        (bk.collision_info.parallel_addon_active || bk.collision_info.sabeechen_running)
    );
    const collisionNote =
      collisionActive && bk.collision_info.note
        ? `<div class="ha-bk-note">ℹ️ ${escapeHtml(bk.collision_info.note)}</div>`
        : "";

    const errorNote = bkSt.last_error
      ? `<div class="ha-bk-note is-error">⚠️ Letzter Backup-Hinweis: ${escapeHtml(bkSt.last_error)}</div>`
      : "";

    const sectionB = `
      <section class="detail-section ha-sys-section">
        <div class="ha-sys-section-title">B · Updates (${updates.length}) &amp; Vollbackups (${localTotalCount})</div>
        ${updatesHtml}

        <div class="ha-bk-header">
          <div class="ha-bk-title">🛡️ Automatisches Vollbackup &amp; Google Drive Sync</div>
          <div class="ha-bk-pills">
            <span class="ha-sys-pill ${bkCfg.enabled ? "is-ok" : "is-warn"}">${bkCfg.enabled ? "✅ Zeitplan aktiv" : "⏸️ Pausiert"}</span>
            <span class="ha-sys-pill ${driveConfigured ? "is-ok" : "is-warn"}">${driveConfigured ? "✅ Drive aktiv" : "⚠️ Drive-Login offen"}</span>
          </div>
        </div>

        <div class="ha-bk-grid">
          <div class="ha-bk-card">
            <span class="ha-bk-card-label">Letztes Vollbackup</span>
            <strong class="ha-bk-card-val">${lastFullDate ? escapeHtml(formatHaSysDate(lastFullDate)) : "Noch keins"}</strong>
            <span class="ha-bk-card-sub">${lastFullSnap ? `${escapeHtml(lastFullSnap.name || "Vollbackup")} · ` : ""}${escapeHtml(lastFullSizeStr)}</span>
          </div>
          <div class="ha-bk-card">
            <span class="ha-bk-card-label">Nächster Lauf</span>
            <strong class="ha-bk-card-val">${escapeHtml(bkNext.next_run_label || "–")}</strong>
            <span class="ha-bk-card-sub">${bkSt.last_drive_upload_at ? `Drive-Sync: ${escapeHtml(formatHaSysDate(bkSt.last_drive_upload_at))}` : "Inkl. Drive-Sync &amp; Rotation"}</span>
          </div>
          <div class="ha-bk-card">
            <span class="ha-bk-card-label">Lokal (Pi-SSD)</span>
            <strong class="ha-bk-card-val">${localFullCount} / max. ${Number(bkCfg.max_local_backups || 2)} Voll</strong>
            <span class="ha-bk-card-sub">${localTotalCount} Snapshots gesamt</span>
          </div>
          <div class="ha-bk-card">
            <span class="ha-bk-card-label">Google Drive</span>
            <strong class="ha-bk-card-val">${driveConfigured ? `${driveCount} / max. ${Number(bkCfg.max_drive_backups || 5)}` : `– / max. ${Number(bkCfg.max_drive_backups || 5)}`}</strong>
            <span class="ha-bk-card-sub">${escapeHtml(folderName)}</span>
          </div>
        </div>

        ${progressHtml}
        ${errorNote}
        ${collisionNote}

        <div class="ha-bk-form">
          <div class="ha-bk-form-row">
            <label class="ha-bk-toggle">
              <input type="checkbox" data-ha-bk-field="enabled"${bkCfg.enabled ? " checked" : ""} />
              <span>Automatisches Vollbackup aktiv</span>
            </label>
            <label class="ha-bk-field">
              <span>Intervall</span>
              <select class="ha-bk-input" data-ha-bk-field="interval">
                <option value="weekly"${bkCfg.interval !== "monthly" ? " selected" : ""}>Wöchentlich</option>
                <option value="monthly"${bkCfg.interval === "monthly" ? " selected" : ""}>Monatlich</option>
              </select>
            </label>
          </div>
          <div class="ha-bk-form-row">
            ${backupScheduleSubHtml}
            <label class="ha-bk-field">
              <span>Uhrzeit</span>
              <input type="time" class="ha-bk-input" data-ha-bk-field="time" value="${escapeHtml(bkCfg.time || "03:00")}" />
            </label>
          </div>
          <div class="ha-bk-form-row">
            <label class="ha-bk-field">
              <span>Aufbewahrung Lokal (Vollbackups)</span>
              <input type="number" min="1" max="20" class="ha-bk-input" data-ha-bk-field="max_local_backups" value="${Number(bkCfg.max_local_backups || 2)}" />
            </label>
            <label class="ha-bk-field">
              <span>Aufbewahrung Google Drive</span>
              <input type="number" min="1" max="30" class="ha-bk-input" data-ha-bk-field="max_drive_backups" value="${Number(bkCfg.max_drive_backups || 5)}" />
            </label>
          </div>
          <div class="ha-sys-backup-bar">
            <button type="button" class="ha-sys-btn is-primary" data-ha-sys-action="save-backup-config" ${haBackupSaving ? "disabled" : ""}>
              ${haBackupSaving ? "⏳ Speichere…" : `💾 Zeitplan speichern${haBackupDirty ? " *" : ""}`}
            </button>
            <button type="button" class="ha-sys-btn is-accent" data-ha-sys-action="backup-run-now" ${backupRunning ? "disabled" : ""}>
              ${backupRunning ? "⏳ Vollbackup läuft…" : "☁️ Vollbackup jetzt starten"}
            </button>
          </div>
        </div>

        ${
          backupItems.length > 0
            ? `<details class="ha-sys-details">
                <summary>Lokale Snapshots anzeigen (${backupItems.length})</summary>
                <div class="ha-sys-list">
                  ${backupItems
                    .map(
                      (b) => `<div class="ha-sys-row">
                        <div class="ha-sys-row-main">
                          <span class="ha-sys-row-title">${String(b.type || "").toLowerCase() === "full" ? "📦" : "🧩"} ${escapeHtml(b.name || b.slug)}</span>
                          <span class="ha-sys-row-sub">${escapeHtml(formatHaSysDate(b.date))} · ${escapeHtml(b.type || "full")}</span>
                        </div>
                        <span class="ha-sys-tag">${typeof b.size_mb === "number" ? `${b.size_mb.toLocaleString("de-DE", { maximumFractionDigits: 1 })} MB` : "–"}</span>
                      </div>`
                    )
                    .join("")}
                </div>
              </details>`
            : ""
        }
      </section>
    `;

    // C. Add-ons
    const addonsListHtml = addonItems.length
      ? `<div class="ha-sys-list ha-sys-addons-list">
          ${addonItems
            .map((a) => {
              const running = Boolean(a.running);
              const isSelf = Boolean(a.is_self);
              return `<div class="ha-sys-row">
                <div class="ha-sys-row-main">
                  <span class="ha-sys-row-title">
                    <span class="ha-sys-dot ${running ? "is-on" : "is-off"}"></span>
                    ${escapeHtml(a.name)}
                    ${a.update_available ? `<span class="ha-sys-tag is-info">⬆ ${escapeHtml(a.version_latest)}</span>` : ""}
                  </span>
                  <span class="ha-sys-row-sub">v${escapeHtml(a.version || "–")} · ${running ? "Läuft" : "Gestoppt"}</span>
                </div>
                <div class="ha-sys-addon-btns">
                  ${
                    running
                      ? `<button type="button" class="ha-sys-mini-btn" data-ha-sys-action="addon" data-addon-slug="${escapeHtml(a.slug)}" data-addon-name="${escapeHtml(a.name)}" data-addon-cmd="restart" ${isBusy(`addon:${a.slug}:restart`) ? "disabled" : ""} title="Mit Admin-PIN neu starten">🔒 ↻</button>
                         ${
                           isSelf
                             ? ""
                             : `<button type="button" class="ha-sys-mini-btn is-danger" data-ha-sys-action="addon" data-addon-slug="${escapeHtml(a.slug)}" data-addon-name="${escapeHtml(a.name)}" data-addon-cmd="stop" ${isBusy(`addon:${a.slug}:stop`) ? "disabled" : ""} title="Mit Admin-PIN stoppen">🔒 ■</button>`
                         }`
                      : `<button type="button" class="ha-sys-mini-btn is-ok" data-ha-sys-action="addon" data-addon-slug="${escapeHtml(a.slug)}" data-addon-name="${escapeHtml(a.name)}" data-addon-cmd="start" ${isBusy(`addon:${a.slug}:start`) ? "disabled" : ""} title="Add-on starten">▶ Start</button>`
                  }
                </div>
              </div>`;
            })
            .join("")}
        </div>`
      : `<div class="ha-sys-empty">${sup.available ? "Keine Add-ons gefunden." : "Supervisor-API nicht aktiv – Add-on nach Update ggf. einmal neu starten."}</div>`;

    const sectionC = `
      <section class="detail-section ha-sys-section">
        <div class="ha-sys-section-title">C · Add-ons (${addons.running || 0} aktiv · ${addons.stopped || 0} gestoppt)</div>
        ${addonsListHtml}
      </section>
    `;

    // D. Quick Actions & Maintenance
    const checkBoxHtml = haSystemConfigCheck
      ? `<div class="ha-sys-check-result ${haSystemConfigCheck.valid ? "is-ok" : "is-error"}">
          <strong>${haSystemConfigCheck.valid ? "✅ Konfiguration ist gültig." : "❌ Konfigurationsfehler gefunden:"}</strong>
          ${haSystemConfigCheck.errors ? `<pre>${escapeHtml(haSystemConfigCheck.errors)}</pre>` : ""}
        </div>`
      : "";

    const lastResHtml = haSystemLastResult
      ? `<div class="ha-sys-check-result ${haSystemLastResult.ok ? "is-ok" : "is-error"}">
          <strong>${haSystemLastResult.ok ? "✅ " : "❌ "}${escapeHtml(haSystemLastResult.message)}</strong>
        </div>`
      : "";

    const sectionD = `
      <section class="detail-section ha-sys-section">
        <div class="ha-sys-section-title">D · Schnellaktionen &amp; Wartung</div>
        <div class="ha-sys-action-group">
          <button type="button" class="ha-sys-btn is-action" data-ha-sys-action="check-config" ${isBusy("check-config") ? "disabled" : ""}>
            ${isBusy("check-config") ? "⏳ Prüfe…" : "✓ Konfiguration prüfen"}
          </button>
          <button type="button" class="ha-sys-btn is-action" data-ha-sys-action="reload" data-reload-target="all" ${isBusy("reload:all") ? "disabled" : ""}>
            ${isBusy("reload:all") ? "⏳ Lädt…" : "↻ Alle YAML neu laden"}
          </button>
          <button type="button" class="ha-sys-btn is-action" data-ha-sys-action="reload" data-reload-target="automations" ${isBusy("reload:automations") ? "disabled" : ""}>
            ${isBusy("reload:automations") ? "⏳ Lädt…" : "↻ Automationen"}
          </button>
          <button type="button" class="ha-sys-btn is-action" data-ha-sys-action="reload" data-reload-target="scripts" ${isBusy("reload:scripts") ? "disabled" : ""}>
            ${isBusy("reload:scripts") ? "⏳ Lädt…" : "↻ Skripte"}
          </button>
          <button type="button" class="ha-sys-btn is-action" data-ha-sys-action="reload" data-reload-target="scenes" ${isBusy("reload:scenes") ? "disabled" : ""}>
            ${isBusy("reload:scenes") ? "⏳ Lädt…" : "↻ Szenen"}
          </button>
          <button type="button" class="ha-sys-btn is-action" data-ha-sys-action="reload" data-reload-target="templates" ${isBusy("reload:templates") ? "disabled" : ""}>
            ${isBusy("reload:templates") ? "⏳ Lädt…" : "↻ Templates"}
          </button>
        </div>
        ${checkBoxHtml}
        ${lastResHtml}
        <div class="ha-sys-danger-bar">
          <button type="button" class="ha-sys-btn is-warn" data-ha-sys-action="restart-core" ${isBusy("restart-core") ? "disabled" : ""}>
            ${isBusy("restart-core") ? "⏳ Startet neu…" : "🔒 HA Core neu starten"}
          </button>
          <button type="button" class="ha-sys-btn is-danger" data-ha-sys-action="reboot-host" ${isBusy("reboot-host") ? "disabled" : ""}>
            ${isBusy("reboot-host") ? "⏳ Startet neu…" : "🔒 Host / Server neu starten"}
          </button>
        </div>
      </section>
    `;

    // E. Diagnostics & Logs
    const logsHtml = logEntries.length
      ? `<div class="ha-sys-log-list">
          ${logEntries
            .map(
              (entry) => `<div class="ha-sys-log-item is-${String(entry.level || "WARNING").toLowerCase()}">
                <div class="ha-sys-log-head">
                  <span class="ha-sys-tag ${entry.level === "ERROR" ? "is-error" : "is-warn"}">${escapeHtml(entry.level)}</span>
                  <span class="ha-sys-log-ts">${escapeHtml(entry.timestamp || "")}</span>
                  <span class="ha-sys-log-src">${escapeHtml(entry.source || "")}</span>
                </div>
                <div class="ha-sys-log-msg">${escapeHtml(entry.message || "")}</div>
              </div>`
            )
            .join("")}
        </div>`
      : `<div class="ha-sys-empty">Keine aktuellen Fehler oder Warnungen im Log.</div>`;

    const autosHtml = recentAutos.length
      ? `<details class="ha-sys-details">
          <summary>Letzte Automationen (${automations.active || 0} aktiv / ${automations.total || 0} gesamt)</summary>
          <div class="ha-sys-list">
            ${recentAutos
              .map(
                (au) => `<div class="ha-sys-row">
                  <div class="ha-sys-row-main">
                    <span class="ha-sys-row-title">${escapeHtml(au.name || au.entity_id)}</span>
                    <span class="ha-sys-row-sub">${escapeHtml(au.entity_id)}</span>
                  </div>
                  <span class="ha-sys-tag">${escapeHtml(formatHaSysDate(au.last_triggered))}</span>
                </div>`
              )
              .join("")}
          </div>
        </details>`
      : "";

    // ── S · Sicherheit & Login-Abwehr (v1.48.0) ──────────────────────────────
    const sec = sys.security || {};
    const httpBan = sec.http_ban || {};
    const secNotifs = Array.isArray(sec.notifications) ? sec.notifications : [];
    const secAttempts = Array.isArray(sec.login_attempts) ? sec.login_attempts : [];
    const secBans = Array.isArray(sec.banned_ips) ? sec.banned_ips : [];
    const secActLog = Array.isArray(sec.activity_log) ? sec.activity_log : [];
    const autoDismissOn = Boolean(sec.auto_dismiss_scanners);
    const isRo = document.body.classList.contains("family-mode");
    const loginNotifs = secNotifs.filter((n) => n && n.is_http_login);
    const realLoginCnt = secAttempts.filter((a) => a && a.classification === "real_login").length;
    const scannerCnt = secAttempts.filter((a) => a && a.classification === "scanner").length;

    const ipBanEnabled = httpBan.ip_ban_enabled;
    const banThresh = httpBan.login_attempts_threshold;
    const banActive = ipBanEnabled === true && typeof banThresh === "number" && banThresh >= 1;
    const banPillHtml = banActive
      ? `<span class="caretaker-pill is-ok">✅ IP-Ban aktiv (ab ${banThresh} Fehlversuchen)</span>`
      : `<span class="caretaker-pill is-warn">⚠️ IP-Ban inaktiv (Schwelle ${banThresh ?? "–"})</span>`;

    const banWarnHtml = httpBan.ban_inactive_warning
      ? `<div class="ha-sec-warn-box">⚠️ ${escapeHtml(
          httpBan.hint ||
            "IP-Sperre ist deaktiviert (login_attempts_threshold = -1). Zum Aktivieren: Einstellungen → System → Netzwerk → HTTP-Server."
        )}</div>`
      : "";

    const unbanRestartHtml =
      haSystemLastResult && haSystemLastResult.restartRequired
        ? `<div class="ha-sec-restart-box">
             <span>🔄 ${escapeHtml(haSystemLastResult.message || "IP entfernt — HA-Core-Neustart nötig.")}</span>
             <button type="button" class="ha-sys-mini-btn" data-ha-sys-action="restart-core" ${isBusy("restart-core") ? "disabled" : ""}>🔒 HA Core jetzt neu starten</button>
           </div>`
        : "";

    const notifsListHtml = secNotifs.length
      ? `<div class="ha-sec-list">
          ${secNotifs
            .map(
              (n) => `
            <div class="ha-sec-item">
              <div class="ha-sec-item-head">
                <strong>${n.is_http_login ? "🔔 " : "ℹ️ "}${escapeHtml(n.title || n.notification_id)}</strong>
                ${
                  !isRo
                    ? `<button type="button" class="ha-sys-mini-btn" data-ha-sys-action="dismiss-notif" data-notif-id="${escapeHtml(n.notification_id)}" ${isBusy(`dismiss:${n.notification_id}`) ? "disabled" : ""}>✓ Quittieren</button>`
                    : ""
                }
              </div>
              <div class="ha-sec-meta">${escapeHtml(n.message || "")}</div>
              ${n.created_at ? `<div class="ha-sec-meta" style="margin-top:2px">Erstellt: ${escapeHtml(String(n.created_at).slice(0, 19).replace("T", " "))}</div>` : ""}
            </div>`
            )
            .join("")}
        </div>`
      : `<div class="ha-sec-meta" style="margin:4px 0 8px">✅ Keine aktiven Home-Assistant-Benachrichtigungen.</div>`;

    const attemptsHtml = secAttempts.length
      ? `<div class="ha-sec-list">
          ${secAttempts
            .map((a) => {
              const isReal = a.classification === "real_login";
              const badgeCls = isReal ? "is-login" : "is-scanner";
              const badgeTxt = isReal ? "🚨 Echter Login-Versuch" : "🤖 Bot/Scanner";
              const hostStr = a.hostname ? `${a.hostname} (${a.ip || "?"})` : (a.ip || "Unbekannte IP");
              return `
                <div class="ha-sec-item">
                  <div class="ha-sec-item-head">
                    <span class="ha-sec-badge ${badgeCls}">${badgeTxt}</span>
                    <span class="ha-sec-meta">${escapeHtml(a.timestamp || "")}${a.group_count > 1 ? ` · ${a.group_count}× im Log` : ""}</span>
                  </div>
                  <div><strong>${escapeHtml(hostStr)}</strong> → <code>${escapeHtml(a.requested_url || "–")}</code></div>
                  ${a.user_agent ? `<div class="ha-sec-meta" style="margin-top:2px">${escapeHtml(a.user_agent)}</div>` : ""}
                </div>`;
            })
            .join("")}
        </div>`
      : `<div class="ha-sec-meta" style="margin:4px 0">Keine fehlgeschlagenen Login-/Scanner-Einträge im aktuellen System-Log.</div>`;

    const bansHtml = secBans.length
      ? `<div class="ha-sec-list">
          ${secBans
            .map(
              (b) => `
            <div class="ha-sec-item">
              <div class="ha-sec-item-head">
                <strong>🚫 ${escapeHtml(b.ip)}</strong>
                ${
                  !isRo
                    ? `<button type="button" class="ha-sys-mini-btn is-danger" data-ha-sys-action="unban-ip" data-ban-ip="${escapeHtml(b.ip)}" ${isBusy(`unban:${b.ip}`) ? "disabled" : ""} title="Mit Admin-PIN aus ip_bans.yaml entfernen">🔒 Entsperren</button>`
                    : ""
                }
              </div>
              <div class="ha-sec-meta">Gesperrt am: ${escapeHtml(b.banned_at || "unbekannt")}</div>
            </div>`
            )
            .join("")}
        </div>`
      : `<div class="ha-sec-meta" style="margin:4px 0">Keine gesperrten IPs in <code>ip_bans.yaml</code>.</div>`;

    const actLogHtml = secActLog.length
      ? `<details class="ha-sys-details" style="margin-top:6px">
          <summary>Lokales Sicherheitsprotokoll (${secActLog.length})</summary>
          <div class="ha-sec-list">
            ${secActLog
              .slice(0, 15)
              .map(
                (e) => `<div class="ha-sec-item"><div class="ha-sec-meta">${escapeHtml(e.timestamp || "")}</div><div>${escapeHtml(e.message || "")}</div></div>`
              )
              .join("")}
          </div>
        </details>`
      : "";

    const sectionSecurity = `
      <section class="detail-section ha-sys-section">
        <div class="ha-sys-section-title">🛡️ Sicherheit &amp; Login-Abwehr (${secNotifs.length} Meldung${secNotifs.length === 1 ? "" : "en"} · ${secBans.length} gesperrt)</div>
        <div class="ha-sec-status-row">
          ${banPillHtml}
          <span class="caretaker-pill ${realLoginCnt > 0 ? "is-danger" : "is-neutral"}">${realLoginCnt} echte Logins · ${scannerCnt} Bot/Scanner</span>
          ${
            !isRo && loginNotifs.length > 0
              ? `<button type="button" class="ha-sys-mini-btn" data-ha-sys-action="dismiss-login-notifs" ${isBusy("dismiss-login") ? "disabled" : ""}>🧹 Alle Login-Meldungen löschen</button>`
              : ""
          }
        </div>
        ${banWarnHtml}
        ${unbanRestartHtml}
        ${notifsListHtml}
        <div class="ha-sec-toggle-row">
          <div>
            <strong>Reine Bot-/Scanner-Meldungen (<code>http-login</code>) automatisch quittieren</strong>
            <div class="ha-sec-meta">Schließt <code>http-login</code> nur bei eindeutigen Scanner-Pfaden (nie bei <code>/auth/login_flow</code>) und protokolliert lokal.</div>
          </div>
          <button type="button" class="ha-sys-mini-btn ${autoDismissOn ? "is-ok" : ""}" data-ha-sys-action="toggle-auto-dismiss" data-next-val="${autoDismissOn ? "0" : "1"}" ${isRo || isBusy("sec-config") ? "disabled" : ""}>
            ${autoDismissOn ? "✅ Aktiv" : "Aus"}
          </button>
        </div>
        <details class="ha-sys-details" ${secAttempts.length > 0 ? "open" : ""}>
          <summary>Letzte Login- &amp; Scanner-Versuche (${secAttempts.length})</summary>
          ${attemptsHtml}
        </details>
        <details class="ha-sys-details" ${secBans.length > 0 ? "open" : ""}>
          <summary>Gesperrte IPs in <code>ip_bans.yaml</code> (${secBans.length})</summary>
          ${bansHtml}
        </details>
        ${actLogHtml}
      </section>
    `;

    const sectionE = `
      <section class="detail-section ha-sys-section">
        <div class="ha-sys-section-title">E · Diagnose &amp; Logs (${errLog.error_count || 0} Fehler · ${errLog.warning_count || 0} Warnungen)</div>
        <details class="ha-sys-details" ${logEntries.length > 0 ? "open" : ""}>
          <summary>Letzte Fehler &amp; Warnungen (${logEntries.length})</summary>
          ${logsHtml}
        </details>
        ${autosHtml}
      </section>
    `;

    return `${headerHtml}${sectionA}${sectionSecurity}${sectionB}${sectionC}${sectionD}${sectionE}`;
  }

  async function handleHaSystemAction(action, dataset) {
    const rerender = () => {
      const activeDev = activeDetailDeviceId
        ? state.devices.find((d) => d.id === activeDetailDeviceId && d.type === "ha_system")
        : null;
      if (activeDev) renderDetailModal(activeDev);
    };

    if (action === "refresh") {
      await Promise.all([
        fetchHaSystemData({ refresh: true }),
        fetchHaBackupConfig({ refresh: true }),
      ]);
      showToast("Home-Assistant-Status aktualisiert.", "success");
      return;
    }

    if (action === "confirm-cancel") {
      haSystemPendingConfirm = null;
      rerender();
      return;
    }

    if (action === "confirm-exec") {
      const pending = haSystemPendingConfirm;
      if (!pending) return;
      let pin = "";
      if (pending.requiresPin) {
        const pinEl = document.getElementById("ha-sys-pin-input");
        pin = pinEl ? String(pinEl.value || "").trim() : "";
        if (!pin) {
          showToast("Bitte Admin-PIN eingeben.", "error");
          if (pinEl) pinEl.focus();
          return;
        }
      }
      haSystemPendingConfirm = null;
      await executeHaSystemConfirmed(pending, pin);
      return;
    }

    const requestInlineConfirm = (cfg) => {
      haSystemPendingConfirm = cfg;
      rerender();
      if (elDetailBody) elDetailBody.scrollTop = 0;
      setTimeout(() => {
        const pinEl = document.getElementById("ha-sys-pin-input");
        if (pinEl) pinEl.focus();
      }, 30);
    };

    try {
      if (action === "dismiss-notif") {
        const nid = dataset.notifId || "";
        if (!nid) return;
        haSystemBusyAction = `dismiss:${nid}`;
        rerender();
        const resp = await fetch(`./api/ha-system/notifications/${encodeURIComponent(nid)}/dismiss`, {
          method: "POST",
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        showToast(data.message || "Meldung quittiert.", "success");
        await fetchHaSystemData({ refresh: true });
      } else if (action === "dismiss-login-notifs") {
        haSystemBusyAction = "dismiss-login";
        rerender();
        const resp = await fetch("./api/ha-system/notifications/dismiss-login", { method: "POST" });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        showToast(data.message || "Login-Meldungen gelöscht.", "success");
        await fetchHaSystemData({ refresh: true });
      } else if (action === "toggle-auto-dismiss") {
        const nextVal = dataset.nextVal === "1";
        haSystemBusyAction = "sec-config";
        rerender();
        const resp = await fetch("./api/ha-system/security/config", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ auto_dismiss_scanners: nextVal }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        showToast(data.message || "Sicherheitseinstellung gespeichert.", "success");
        await fetchHaSystemData({ refresh: true });
      } else if (action === "unban-ip") {
        const ip = dataset.banIp || "";
        if (!ip) return;
        requestInlineConfirm({
          kind: "unban-ip",
          ip,
          title: `IP ${ip} aus ip_bans.yaml entfernen (Entsperren)`,
          requiresPin: true,
          danger: true,
        });
      } else if (action === "check-config") {
        haSystemBusyAction = "check-config";
        haSystemLastResult = null;
        rerender();
        const resp = await fetch("./api/ha-system/check-config", { method: "POST" });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        haSystemConfigCheck = data.check || null;
        showToast(
          haSystemConfigCheck && haSystemConfigCheck.valid
            ? "Home-Assistant-Konfiguration ist gültig."
            : "Konfigurationsfehler gefunden!",
          haSystemConfigCheck && haSystemConfigCheck.valid ? "success" : "error"
        );
      } else if (action === "reload") {
        const target = dataset.reloadTarget || "all";
        haSystemBusyAction = `reload:${target}`;
        haSystemLastResult = null;
        rerender();
        const resp = await fetch("./api/ha-system/reload", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ target }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        const msg = data.message || "Neu geladen.";
        haSystemLastResult = { ok: true, message: msg };
        showToast(msg, "success");
      } else if (action === "save-backup-config") {
        const draft = ensureHaBackupDraft();
        haBackupSaving = true;
        rerender();
        const resp = await fetch("./api/ha/backup/config", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            enabled: draft.enabled !== false,
            interval: draft.interval === "monthly" ? "monthly" : "weekly",
            weekday: String(draft.weekday || "monday"),
            day_of_month: Math.max(1, Math.min(28, Number(draft.day_of_month || 1))),
            time: String(draft.time || "03:00"),
            max_local_backups: Math.max(1, Math.min(20, Number(draft.max_local_backups || 2))),
            max_drive_backups: Math.max(1, Math.min(30, Number(draft.max_drive_backups || 5))),
          }),
        });
        const data = await resp.json().catch(() => ({}));
        haBackupSaving = false;
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        haBackupData = data;
        syncHaBackupDraftFromPayload(data, { force: true });
        showToast("Backup-Zeitplan gespeichert.", "success");
      } else if (action === "backup-run-now") {
        requestInlineConfirm({
          kind: "backup-run-now",
          title: "Jetzt ein Vollbackup erstellen, in den Google-Drive-Ordner „Home Assistant“ hochladen & rotieren?",
          requiresPin: false,
          danger: false,
        });
      } else if (action === "backup") {
        requestInlineConfirm({
          kind: "backup",
          title: "Jetzt ein vollständiges Home-Assistant-Backup erstellen?",
          requiresPin: false,
          danger: false,
        });
      } else if (action === "restart-core") {
        requestInlineConfirm({
          kind: "restart-core",
          title: "Home Assistant Core neu starten",
          requiresPin: true,
          danger: true,
        });
      } else if (action === "reboot-host") {
        requestInlineConfirm({
          kind: "reboot-host",
          title: "Host / Server komplett neu starten",
          requiresPin: true,
          danger: true,
        });
      } else if (action === "addon") {
        const slug = dataset.addonSlug || "";
        const name = dataset.addonName || slug;
        const cmd = dataset.addonCmd || "";
        const needsPin = cmd === "stop" || cmd === "restart";
        const verb = cmd === "stop" ? "stoppen" : cmd === "restart" ? "neu starten" : "starten";
        requestInlineConfirm({
          kind: "addon",
          slug,
          name,
          cmd,
          title: `Add-on „${name}“ ${verb}`,
          requiresPin: needsPin,
          danger: cmd === "stop",
        });
      }
    } catch (err) {
      const msg = err.message || "Aktion fehlgeschlagen.";
      haSystemLastResult = { ok: false, message: msg };
      showToast(msg, "error");
    } finally {
      haSystemBusyAction = null;
      rerender();
    }
  }

  async function executeHaSystemConfirmed(pending, pin) {
    const rerender = () => {
      const activeDev = activeDetailDeviceId
        ? state.devices.find((d) => d.id === activeDetailDeviceId && d.type === "ha_system")
        : null;
      if (activeDev) renderDetailModal(activeDev);
    };
    try {
      if (pending.kind === "unban-ip") {
        haSystemBusyAction = `unban:${pending.ip}`;
        rerender();
        const resp = await fetch("./api/ha-system/security/unban", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ip: pending.ip, pin }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        const msg = data.message || `IP ${pending.ip} entfernt (HA-Neustart nötig).`;
        haSystemLastResult = { ok: true, message: msg, restartRequired: Boolean(data.restart_required) };
        showToast(msg, "success");
        await fetchHaSystemData({ refresh: true });
      } else if (pending.kind === "backup-run-now") {
        haSystemBusyAction = "backup-run-now";
        rerender();
        const resp = await fetch("./api/ha/backup/run-now", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if (data.backup) {
          haBackupData = data.backup;
        }
        showToast(
          data.status === "running"
            ? "Vollbackup läuft bereits im Hintergrund."
            : "Vollbackup & Drive-Sync gestartet…",
          "success"
        );
        await fetchHaBackupConfig({ refresh: false });
      } else if (pending.kind === "backup") {
        haSystemBusyAction = "backup";
        rerender();
        const resp = await fetch("./api/ha-system/backup", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        showToast(data.message || "Backup erstellt.", "success");
        await fetchHaSystemData({ refresh: true });
      } else if (pending.kind === "restart-core") {
        haSystemBusyAction = "restart-core";
        rerender();
        const resp = await fetch("./api/ha-system/restart-core", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pin }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        const msg = data.message || "Home Assistant Core wird neu gestartet…";
        haSystemLastResult = { ok: true, message: msg };
        showToast(msg, "success");
      } else if (pending.kind === "reboot-host") {
        haSystemBusyAction = "reboot-host";
        rerender();
        const resp = await fetch("./api/ha-system/reboot-host", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pin }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        const msg = data.message || "Host / Server wird neu gestartet…";
        haSystemLastResult = { ok: true, message: msg };
        showToast(msg, "success");
      } else if (pending.kind === "addon") {
        haSystemBusyAction = `addon:${pending.slug}:${pending.cmd}`;
        rerender();
        const resp = await fetch(
          `./api/ha-system/addons/${encodeURIComponent(pending.slug)}/${encodeURIComponent(pending.cmd)}`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ pin }),
          }
        );
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        showToast(data.message || "Add-on-Aktion ausgeführt.", "success");
        await fetchHaSystemData({ refresh: true });
      }
    } catch (err) {
      const msg = err.message || "Aktion fehlgeschlagen.";
      haSystemLastResult = { ok: false, message: msg };
      showToast(msg, "error");
    } finally {
      haSystemBusyAction = null;
      rerender();
    }
  }

  function markDeviceSeenIfNew(device) {
    if (!device || !device.is_new || !device.id) return;
    device.is_new = false;
    fetch(`./api/devices/${encodeURIComponent(device.id)}/seen`, { method: "POST" })
      .catch(() => {});
    rerender();
  }

  let detailConsumerMix = null;
  let detailConsumerMixLoading = false;

  async function fetchDetailConsumerMix() {
    if (detailConsumerMixLoading) return;
    detailConsumerMixLoading = true;
    try {
      const resp = await fetch("./api/energy/consumer-mix", { cache: "no-store" });
      if (resp.ok) {
        detailConsumerMix = await resp.json();
        if (activeDetailDeviceId && elDetailBackdrop && !elDetailBackdrop.classList.contains("hidden")) {
          const cur = devices.find((d) => d.id === activeDetailDeviceId);
          if (cur) renderDetailModal(cur, { resetScroll: false });
        }
      }
    } catch {
      /* ignore network hiccup */
    } finally {
      detailConsumerMixLoading = false;
    }
  }

  function renderDetailMixBarHtml(entry, label) {
    const e = entry || {};
    const tot = Number(e.total_kwh || 0);
    const pvPct = Number(e.pv_pct || 0);
    const bydPct = Number(e.byd_pct || 0);
    const gridPct = Number(e.grid_pct || 0);
    const fmtD = (v, d = 1) =>
      Number(v || 0).toLocaleString("de-DE", { minimumFractionDigits: d, maximumFractionDigits: d });
    const digits = tot > 0 && tot < 1 ? 2 : 1;
    if (tot <= 0.0005) {
      return `
        <div class="ep-mix-subblock">
          <div class="ep-mix-row-head">
            <span class="ep-mix-sublabel">${escapeHtml(label)}</span>
            <strong class="ep-mix-total">0,0 kWh</strong>
          </div>
          <div class="ep-mix-bar is-empty"></div>
        </div>
      `;
    }
    return `
      <div class="ep-mix-subblock">
        <div class="ep-mix-row-head">
          <span class="ep-mix-sublabel">${escapeHtml(label)}</span>
          <strong class="ep-mix-total">${fmtD(tot, digits)} kWh</strong>
        </div>
        <div class="ep-mix-bar" title="PV ${pvPct}% · BYD ${bydPct}% · Netz ${gridPct}%">
          ${pvPct > 0 ? `<div class="ep-mix-seg is-pv" style="width:${pvPct}%"></div>` : ""}
          ${bydPct > 0 ? `<div class="ep-mix-seg is-byd" style="width:${bydPct}%"></div>` : ""}
          ${gridPct > 0 ? `<div class="ep-mix-seg is-grid" style="width:${gridPct}%"></div>` : ""}
        </div>
        <div class="ep-mix-meta">
          <span class="ep-mix-chip is-pv">☀️ PV ${fmtD(pvPct, 0)}% (${fmtD(e.pv_kwh, digits)} kWh)</span>
          <span class="ep-mix-chip is-byd">🔋 BYD ${fmtD(bydPct, 0)}% (${fmtD(e.byd_kwh, digits)} kWh)</span>
          <span class="ep-mix-chip is-grid">⚡ Netz ${fmtD(gridPct, 0)}% (${fmtD(e.grid_kwh, digits)} kWh)</span>
        </div>
        <div class="ep-mix-costs is-compact">
          <span>Netzkosten: <strong>${fmtD(e.grid_cost_eur, 2)} €</strong></span>
          <span>Ersparnis: <strong class="is-ok">${fmtD(e.savings_eur, 2)} €</strong></span>
        </div>
      </div>
    `;
  }

  function renderDetailConsumerMixSection(consumerKey) {
    const isWb = consumerKey === "wattpilot_1" || consumerKey === "wattpilot_2";
    const title = isWb
      ? "⚡ Stromherkunft (PV / BYD / Netz)"
      : "⚡ Stromherkunft Heizung (inkl. Vitotrans)";
    if (!detailConsumerMix) {
      return `
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">${title}</span>
          </div>
          <div class="ep-mix-meta">⏳ Lade Stromherkunft…</div>
        </div>
      `;
    }
    const todayEntry = (detailConsumerMix.today && detailConsumerMix.today.consumers && detailConsumerMix.today.consumers[consumerKey]) || {};
    const monthEntry = (detailConsumerMix.month && detailConsumerMix.month.consumers && detailConsumerMix.month.consumers[consumerKey]) || {};
    const sess = isWb && detailConsumerMix.wallbox_sessions ? detailConsumerMix.wallbox_sessions[consumerKey] : null;
    const sessHtml =
      sess && Number(sess.total_kwh || 0) > 0.0005
        ? renderDetailMixBarHtml(sess, sess.active ? "⚡ Aktuelle Ladung" : "Letzte Ladung")
        : "";
    const recentList =
      isWb && detailConsumerMix.recent_sessions && Array.isArray(detailConsumerMix.recent_sessions[consumerKey])
        ? detailConsumerMix.recent_sessions[consumerKey]
        : [];
    const recentHtml = recentList.length
      ? `
        <div class="ep-mix-subblock">
          <div class="ep-mix-row-head" style="margin-bottom:6px">
            <span class="ep-mix-sublabel">📋 Letzte ${recentList.length} Ladevorgänge</span>
          </div>
          <div class="ep-wb-hist-list is-compact">
            ${recentList
              .map((s) => {
                const dFmt = s.date_local ? `${s.date_local.slice(8, 10)}.${s.date_local.slice(5, 7)}.${s.date_local.slice(2, 4)}` : "";
                const tFmt = s.started_at && s.started_at.length >= 16 ? s.started_at.slice(11, 16) : "";
                const kwhStr = Number(s.energy_kwh || 0).toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
                return `
                  <div class="ep-wb-hist-item">
                    <div class="ep-wb-hist-top">
                      <span>${escapeHtml(dFmt)}${tFmt ? ` · ${escapeHtml(tFmt)}` : ""}</span>
                      <strong>${kwhStr} kWh</strong>
                    </div>
                    <div class="ep-wb-hist-meta">
                      ${s.charge_duration ? `<span>⏱ ${escapeHtml(s.charge_duration)}</span>` : ""}
                      ${s.eco_pct > 0 ? `<span>🍃 Eco ${Math.round(s.eco_pct)}%</span>` : ""}
                      <span>${s.estimated ? "~" : ""}☀️ ${Math.round(s.pv_pct || 0)}% · 🔋 ${Math.round(s.byd_pct || 0)}% · ⚡ ${Math.round(s.grid_pct || 0)}%</span>
                    </div>
                  </div>
                `;
              })
              .join("")}
          </div>
        </div>
      `
      : "";
    const evCmpObj = isWb && detailConsumerMix.ev_comparison ? detailConsumerMix.ev_comparison[consumerKey] : null;
    let evCmpHtml = "";
    if (evCmpObj) {
      const mCmp = evCmpObj.month || {};
      const sCmp = evCmpObj.session || {};
      const cfg = mCmp.config || sCmp.config || {};
      const useCash = cfg.cost_mode === "cash";
      const fuelLbl = mCmp.fuel_label || sCmp.fuel_label || "Diesel";
      const fmtE = (v) => `${Number(v || 0).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €`;
      const lines = [];
      if (sCmp.has_data) {
        const bevC = useCash ? sCmp.bev_cost_cash_eur : sCmp.bev_cost_opp_eur;
        const sav = useCash ? sCmp.savings_cash_eur : sCmp.savings_opp_eur;
        lines.push(
          `<div class="ep-ev-detail-line"><span>Ladung: <strong>+${Math.round(sCmp.charged_km || 0)} km</strong></span><span>${fmtE(bevC)} statt ${fmtE(sCmp.ice_cost_eur)} ${escapeHtml(fuelLbl)} → <strong class="is-ok">${fmtE(sav)} gespart</strong></span></div>`
        );
      }
      if (mCmp.has_data) {
        const bevC = useCash ? mCmp.bev_cost_cash_eur : mCmp.bev_cost_opp_eur;
        const sav = useCash ? mCmp.savings_cash_eur : mCmp.savings_opp_eur;
        const b100 = useCash ? mCmp.bev_eur_per_100km_cash : mCmp.bev_eur_per_100km_opp;
        lines.push(
          `<div class="ep-ev-detail-line"><span>Monat: <strong>${Math.round(mCmp.charged_km || 0).toLocaleString("de-DE")} km</strong> (${fmtE(b100)}/100 km)</span><span>${fmtE(bevC)} statt ${fmtE(mCmp.ice_cost_eur)} → <strong class="is-ok">${fmtE(sav)} gespart</strong></span></div>`
        );
      }
      if (lines.length) {
        evCmpHtml = `
          <div class="ep-mix-subblock ep-ev-detail-box">
            <div class="ep-mix-row-head" style="margin-bottom:4px">
              <span class="ep-mix-sublabel">🚗 Solar-BEV vs. ${escapeHtml(fuelLbl)} (${useCash ? "Nur Netz" : "inkl. entg. Einspeisung"})</span>
            </div>
            ${lines.join("")}
          </div>
        `;
      }
    }
    return `
      <div class="detail-section ep-mix-detail">
        <div class="detail-section-head">
          <span class="detail-section-title">${title}</span>
          <span class="detail-section-val">Proportional-Mix</span>
        </div>
        ${sessHtml}
        ${renderDetailMixBarHtml(todayEntry, "Heute")}
        ${renderDetailMixBarHtml(monthEntry, "Aktueller Monat")}
        ${evCmpHtml}
        ${recentHtml}
      </div>
    `;
  }

  function openDetailModal(device) {
    if (!elDetailBackdrop || !device) return;
    if (device.type === "ha_caretaker") {
      markDeviceSeenIfNew(device);
      openCaretakerModal();
      return;
    }
    markDeviceSeenIfNew(device);
    activeDetailDeviceId = device.id;
    routerMeshOpen = false;
    routerMeshFilter = "all";
    routerMeshCollapsedNodes.clear();
    froniusSocDraft = null;
    vitocalHistoryOpen = false;
    vitocalHistoryTab = "winter";
    const ex = device.extra || {};
    const isRgbwDev = hasCapability(device, "white_channel");
    const isDualModeDev =
      !isRgbwDev &&
      (hasCapability(device, "rgb") || device.type === "govee_lan") &&
      (hasCapability(device, "color_temp") || device.type === "govee_lan");
    lightActiveTab =
      isDualModeDev && String(ex.mode || "").toLowerCase() === "white" ? "white" : "color";
    lightEffectsOpen = typeof ex.effect === "number" && ex.effect > 0;
    lightWheelDragging = false;
    if (lightWheelThrottleTimer) {
      clearTimeout(lightWheelThrottleTimer);
      lightWheelThrottleTimer = null;
    }
    lightWheelPendingPayload = null;

    const help = getDeviceHelpContent(device);
    if (elDetailHelpBtn && elDetailHelpPanel) {
      elDetailHelpBtn.classList.toggle("hidden", !help);
      elDetailHelpPanel.innerHTML = help ? renderHelpPanelHtml(help, "detail") : "";
      setDetailHelpOpen(false);
    }

    renderDetailModal(device, { resetScroll: true });
    if (device.type === "ha_system") {
      haSystemConfigCheck = null;
      haSystemLastResult = null;
      haSystemPendingConfirm = null;
      haSystemBusyAction = null;
      haBackupDirty = false;
      haBackupSaving = false;
      fetchHaSystemData({ refresh: true });
      fetchHaBackupConfig({ refresh: true });
    }
    if (
      device.type === "ha_wallbox" ||
      (device.type === "ha_climate" &&
        (hasCapability(device, "water_heater") ||
          ex.compressor_on !== undefined ||
          ex.cop_day !== undefined))
    ) {
      fetchDetailConsumerMix();
    }
    elDetailBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";
  }

  function closeDetailModal() {
    if (!elDetailBackdrop) return;
    activeDetailDeviceId = null;
    clearHaBackupPolling();
    routerMeshOpen = false;
    froniusSocDraft = null;
    vitocalHistoryOpen = false;
    setDetailHelpOpen(false);
    lightWheelDragging = false;
    if (lightWheelThrottleTimer) {
      clearTimeout(lightWheelThrottleTimer);
      lightWheelThrottleTimer = null;
    }
    lightWheelPendingPayload = null;
    elDetailBackdrop.classList.add("hidden");
    document.body.style.overflow = "";
  }

  function flushLightWheelControl(deviceId, payload, { immediate = false } = {}) {
    if (!deviceId || !payload) return;
    const now = Date.now();
    if (immediate) {
      if (lightWheelThrottleTimer) {
        clearTimeout(lightWheelThrottleTimer);
        lightWheelThrottleTimer = null;
      }
      lightWheelPendingPayload = null;
      lightWheelLastSentAt = now;
      sendDeviceControl(deviceId, payload, { silent: true });
      return;
    }
    lightWheelPendingPayload = payload;
    const wait = 180 - (now - lightWheelLastSentAt);
    if (wait <= 0) {
      if (lightWheelThrottleTimer) {
        clearTimeout(lightWheelThrottleTimer);
        lightWheelThrottleTimer = null;
      }
      const p = lightWheelPendingPayload;
      lightWheelPendingPayload = null;
      lightWheelLastSentAt = now;
      sendDeviceControl(deviceId, p, { silent: true });
    } else if (!lightWheelThrottleTimer) {
      lightWheelThrottleTimer = setTimeout(() => {
        lightWheelThrottleTimer = null;
        if (!lightWheelPendingPayload) return;
        const p = lightWheelPendingPayload;
        lightWheelPendingPayload = null;
        lightWheelLastSentAt = Date.now();
        sendDeviceControl(deviceId, p, { silent: true });
      }, wait);
    }
  }

  function mountLightWheelIfPresent(device) {
    const wrap = elDetailBody ? elDetailBody.querySelector(".light-wheel-wrap") : null;
    if (!wrap || !device) return;
    const canvas = wrap.querySelector(".light-wheel-canvas");
    const cursor = wrap.querySelector(".light-wheel-cursor");
    const preview = elDetailBody.querySelector(".light-color-preview");
    const kelvinLbl = document.getElementById("detail-kelvin-live");
    if (!canvas || !cursor) return;

    const mode = wrap.dataset.wheelMode || "color";
    const minK = Number(wrap.dataset.minK || 3000);
    const maxK = Number(wrap.dataset.maxK || 6500);
    const readonly = wrap.dataset.readonly === "true";

    drawLightWheelCanvas(canvas, mode);

    const applyPoint = (clientX, clientY, { send = false, immediate = false } = {}) => {
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const r = rect.width / 2;
      let dx = clientX - (rect.left + r);
      let dy = clientY - (rect.top + r);
      const dist = Math.hypot(dx, dy);
      const maxR = r - 3;
      if (dist > maxR && dist > 0) {
        dx = (dx / dist) * maxR;
        dy = (dy / dist) * maxR;
      }
      const xPct = ((r + dx) / rect.width) * 100;
      const yPct = ((r + dy) / rect.height) * 100;
      cursor.style.left = `${xPct.toFixed(2)}%`;
      cursor.style.top = `${yPct.toFixed(2)}%`;

      if (mode === "white") {
        const t = Math.max(0, Math.min(1, (dx + maxR) / (2 * maxR)));
        const rawK = minK + t * (maxK - minK);
        const kelvin = Math.max(minK, Math.min(maxK, Math.round(rawK / 100) * 100));
        const cssCol = kelvinToCss(kelvin, minK, maxK);
        if (preview) preview.style.background = cssCol;
        if (kelvinLbl) kelvinLbl.textContent = `${kelvin} K`;
        if (send && !readonly) {
          flushLightWheelControl(
            device.id,
            { action: "set_color_temp", color_temp: kelvin },
            { immediate }
          );
        }
      } else {
        const hue = ((Math.atan2(dy, dx) * 180) / Math.PI + 360) % 360;
        const sat = Math.min(1, Math.hypot(dx, dy) / maxR);
        const rgb = hsvToRgb(hue, sat, 1);
        const hex = rgbToHex(rgb);
        if (preview) preview.style.background = hex;
        if (send && !readonly) {
          flushLightWheelControl(
            device.id,
            { action: "set_rgb", rgb },
            { immediate }
          );
        }
      }
    };

    if (readonly) return;

    canvas.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      lightWheelDragging = true;
      try {
        canvas.setPointerCapture(ev.pointerId);
      } catch (_) {}
      applyPoint(ev.clientX, ev.clientY, { send: true, immediate: false });
      hapticTap();
    });

    canvas.addEventListener("pointermove", (ev) => {
      if (!lightWheelDragging) return;
      ev.preventDefault();
      applyPoint(ev.clientX, ev.clientY, { send: true, immediate: false });
    });

    const finishDrag = (ev) => {
      if (!lightWheelDragging) return;
      ev.preventDefault();
      lightWheelDragging = false;
      try {
        canvas.releasePointerCapture(ev.pointerId);
      } catch (_) {}
      applyPoint(ev.clientX, ev.clientY, { send: true, immediate: true });
    };

    canvas.addEventListener("pointerup", finishDrag);
    canvas.addEventListener("pointercancel", finishDrag);
  }

  function renderDetailModal(device, { resetScroll = false } = {}) {
    if (!elDetailTitle || !elDetailSubtitle || !elDetailBody) return;
    const prevScrollTop = resetScroll ? 0 : elDetailBody.scrollTop;
    const extra = device.extra || {};
    const readonly = device.safety_mode === "readonly";
    elDetailTitle.textContent = device.name;
    const parts = [
      device.room ? device.room : null,
      TYPE_LABELS[device.type] || device.type,
      device.ip ? device.ip : null,
    ].filter(Boolean);
    elDetailSubtitle.textContent = parts.join(" · ");

    if (device.type === "ha_system") {
      elDetailBody.innerHTML = renderHaSystemDetailHtml(device);
      if (prevScrollTop > 0) {
        elDetailBody.scrollTop = prevScrollTop;
      }
      return;
    }

    const sections = [];

    // 1) Switch / Light Power + Light Controls (Shelly Color Bulb, Shelly RGBW2, Govee LAN, Dimmers, Relays)
    if (isSwitchable(device)) {
      const isOn = device.is_on === true;
      const isRgbLight = hasCapability(device, "rgb") || device.type === "govee_lan";
      const isRgbwLight = hasCapability(device, "white_channel");
      const supportsCt = hasCapability(device, "color_temp") || device.type === "govee_lan";
      const isDualModeLight = isRgbLight && supportsCt && !isRgbwLight;

      if (isRgbLight) {
        const activeMode = isDualModeLight ? lightActiveTab : "color";
        const minK = device.type === "govee_lan" ? 2000 : 3000;
        const maxK = 6500;
        const curRgb = Array.isArray(extra.rgb) && extra.rgb.length === 3 ? extra.rgb : [255, 0, 0];
        const curK = Math.max(
          minK,
          Math.min(maxK, typeof extra.color_temp === "number" ? extra.color_temp : 3200)
        );
        const colorBright =
          typeof extra.gain === "number"
            ? extra.gain
            : typeof extra.brightness === "number"
              ? extra.brightness
              : 100;
        const whiteBright =
          typeof extra.white_brightness === "number"
            ? extra.white_brightness
            : typeof extra.brightness === "number"
              ? extra.brightness
              : 100;
        const curSliderBright = activeMode === "white" ? whiteBright : colorBright;
        const whiteChVal = typeof extra.white === "number" ? extra.white : 0;
        const whiteChPct = Math.round((whiteChVal / 255) * 100);
        const powerStr =
          typeof device.power_w === "number" && !Number.isNaN(device.power_w)
            ? `⚡ ${device.power_w >= 10 ? Math.round(device.power_w) : device.power_w.toLocaleString("de-DE", { maximumFractionDigits: 1 })} W`
            : "";

        // Compute initial cursor position & preview swatch
        let cursorLeft = 50;
        let cursorTop = 50;
        let previewCss = rgbToHex(curRgb);
        if (activeMode === "white") {
          const t = (curK - minK) / Math.max(1, maxK - minK);
          cursorLeft = 7 + t * 86;
          cursorTop = 50;
          previewCss = kelvinToCss(curK, minK, maxK);
        } else {
          const hsv = rgbToHsv(curRgb[0], curRgb[1], curRgb[2]);
          const rad = (hsv.h * Math.PI) / 180;
          const distPct = hsv.s * 47.5;
          cursorLeft = 50 + Math.cos(rad) * distPct;
          cursorTop = 50 + Math.sin(rad) * distPct;
        }

        const tabsHtml = isDualModeLight
          ? `<div class="light-mode-tabs" role="tablist" aria-label="Lichtmodus">
              <button type="button" role="tab" class="light-mode-tab ${activeMode === "color" ? "active" : ""}" aria-selected="${activeMode === "color"}" data-light-tab="color">FARBE</button>
              <button type="button" role="tab" class="light-mode-tab ${activeMode === "white" ? "active" : ""}" aria-selected="${activeMode === "white"}" data-light-tab="white">WEISS</button>
            </div>`
          : "";

        const presetsHtml =
          activeMode === "white"
            ? `<div class="light-preset-row presets-white">
                ${SHELLY_WHITE_PRESETS.map(
                  (p) =>
                    `<button type="button" class="light-preset-btn ${p.darkText ? "dark-text" : ""} ${Math.abs(curK - p.ct) <= 300 ? "is-selected" : ""}" style="background:${p.css}" data-ctrl-action="set_color_temp" data-ctrl-ct="${p.ct}" ${readonly ? "disabled" : ""}>${escapeHtml(p.label)}</button>`
                ).join("")}
              </div>`
            : `<div class="light-preset-row presets-color">
                ${SHELLY_COLOR_PRESETS.map(
                  (p) =>
                    `<button type="button" class="light-preset-btn ${p.darkText ? "dark-text" : ""}" style="background:${p.css}" data-ctrl-action="set_rgb" data-ctrl-rgb="${p.rgb.join(",")}" ${readonly ? "disabled" : ""}>${escapeHtml(p.label)}</button>`
                ).join("")}
              </div>`;

        const sliderMin = isRgbwLight ? 0 : 1;
        const brightLabel = isRgbwLight
          ? "Farb-Helligkeit"
          : activeMode === "white"
            ? "Weiß-Helligkeit"
            : "Helligkeit";

        const rgbwWhiteHtml = isRgbwLight
          ? `<div class="light-slider-block">
              <div class="light-slider-head">
                <span class="light-slider-lbl">WEISS-KANAL</span>
                <span class="light-slider-val" id="detail-white-val">${whiteChPct} %</span>
              </div>
              <input type="range" class="detail-range light-shelly-range" min="0" max="255" step="5" value="${whiteChVal}" data-ctrl-range="white" ${readonly ? "disabled" : ""}>
            </div>
            <div class="light-rgbw-quick-row">
              <button type="button" class="detail-pill ${whiteChVal >= 200 && colorBright === 0 ? "active" : ""}" data-rgbw-preset="only_white" ${readonly ? "disabled" : ""}>☀️ Nur Weiß</button>
              <button type="button" class="detail-pill ${whiteChVal === 0 && colorBright > 0 ? "active" : ""}" data-rgbw-preset="only_color" ${readonly ? "disabled" : ""}>🎨 Nur Farbe</button>
            </div>`
          : "";

        let effectsHtml = "";
        if (hasCapability(device, "effects") && activeMode === "color") {
          const curEff = typeof extra.effect === "number" ? extra.effect : 0;
          const supportsExtendedEffects = String(device.model || "").toLowerCase().includes("shblb");
          const availableEffects = supportsExtendedEffects
            ? SHELLY_EFFECT_LABELS
            : SHELLY_EFFECT_LABELS.filter((ef) => ef.id <= 3);
          const activeEffObj = availableEffects.find((ef) => ef.id === curEff);
          effectsHtml = `
            <details class="detail-collapsible light-effects-details" ${lightEffectsOpen ? "open" : ""}>
              <summary class="detail-collapsible-summary">
                <span>✨ Effekte${curEff > 0 && activeEffObj ? ` · ${escapeHtml(activeEffObj.label)}` : ""}</span>
              </summary>
              <div class="detail-collapsible-body">
                <div class="detail-pill-row">
                  ${availableEffects
                    .map(
                      (ef) =>
                        `<button type="button" class="detail-pill ${curEff === ef.id ? "active" : ""}" data-ctrl-action="set_effect" data-ctrl-effect="${ef.id}" ${readonly ? "disabled" : ""}>${escapeHtml(ef.label)}</button>`
                    )
                    .join("")}
                </div>
              </div>
            </details>
          `;
        }

        const roomPeers = getRoomRgbPeers(device);
        const roomSyncHtml =
          roomPeers.length > 0 && !readonly
            ? `<button type="button" class="detail-pill light-room-sync-btn" data-light-room-sync="1">
                🔗 Auf alle ${roomPeers.length + 1} RGB in ${escapeHtml(device.room)} anwenden
              </button>`
            : "";

        sections.push(`
          <div class="detail-section light-shelly-card">
            ${tabsHtml}
            <div class="light-stage-meta">
              <span class="light-stage-status">${isOn ? "● Eingeschaltet" : "○ Ausgeschaltet"}${activeMode === "white" ? ` · <strong id="detail-kelvin-live">${curK} K</strong>` : ""}</span>
              ${powerStr ? `<span class="light-stage-watt">${escapeHtml(powerStr)}</span>` : ""}
            </div>

            <div class="light-wheel-stage">
              <button type="button" class="light-power-circle ${isOn ? "is-on" : ""}" data-ctrl-action="turn" data-ctrl-on="${!isOn}" aria-label="${isOn ? "Ausschalten" : "Einschalten"}" title="${isOn ? "Ausschalten" : "Einschalten"}" ${readonly ? "disabled" : ""}>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="M18.36 6.64a9 9 0 1 1-12.73 0"/>
                  <line x1="12" y1="2" x2="12" y2="12"/>
                </svg>
              </button>

              <div class="light-wheel-wrap" data-wheel-mode="${activeMode}" data-min-k="${minK}" data-max-k="${maxK}" data-readonly="${readonly}">
                <span class="light-color-preview" style="background:${previewCss}" aria-hidden="true"></span>
                <canvas class="light-wheel-canvas" aria-label="${activeMode === "white" ? "Weißtemperatur wählen" : "Farbe wählen"}"></canvas>
                <span class="light-wheel-cursor ${activeMode === "white" ? "dark-ring" : ""}" style="left:${cursorLeft.toFixed(2)}%;top:${cursorTop.toFixed(2)}%" aria-hidden="true"></span>
              </div>
            </div>

            ${presetsHtml}

            <div class="light-slider-block">
              <div class="light-slider-head">
                <span class="light-slider-lbl">${escapeHtml(brightLabel)}</span>
                <span class="light-slider-val" id="detail-brightness-val">${curSliderBright} %</span>
              </div>
              <input type="range" class="detail-range light-shelly-range" min="${sliderMin}" max="100" step="1" value="${Math.max(sliderMin, Math.min(100, curSliderBright))}" data-ctrl-range="brightness" data-ctrl-mode="${activeMode}" ${readonly ? "disabled" : ""}>
            </div>

            ${rgbwWhiteHtml}
            ${effectsHtml}
            ${roomSyncHtml}
          </div>
        `);
      } else {
        // Non-RGB switch / dimmer / pure CCT light
        sections.push(`
          <button type="button" class="detail-power-btn ${isOn ? "is-on" : ""}" data-ctrl-action="turn" data-ctrl-on="${!isOn}" ${readonly ? "disabled" : ""}>
            <span>${isOn ? "● Eingeschaltet — Tippen zum Ausschalten" : "○ Ausgeschaltet — Tippen zum Einschalten"}</span>
          </button>
        `);

        if (hasCapability(device, "brightness")) {
          const bright = typeof extra.brightness === "number" ? extra.brightness : 100;
          sections.push(`
            <div class="detail-section">
              <div class="detail-section-head">
                <span class="detail-section-title">Helligkeit</span>
                <span class="detail-section-val" id="detail-brightness-val">${bright} %</span>
              </div>
              <input type="range" class="detail-range" min="1" max="100" step="1" value="${bright}" data-ctrl-range="brightness" ${readonly ? "disabled" : ""}>
            </div>
          `);
        }

        if (hasCapability(device, "color_temp")) {
          const minK = 3000;
          const maxK = 6500;
          const curK = typeof extra.color_temp === "number" ? extra.color_temp : 3200;
          sections.push(`
            <div class="detail-section">
              <div class="detail-section-head">
                <span class="detail-section-title">Farbtemperatur</span>
                <span class="detail-section-val" id="detail-kelvin-val">${curK} K</span>
              </div>
              <input type="range" class="detail-range range-kelvin" min="${minK}" max="${maxK}" step="100" value="${Math.max(minK, Math.min(maxK, curK))}" data-ctrl-range="color_temp" ${readonly ? "disabled" : ""}>
            </div>
          `);
        }
      }

      // Local Auto-Off Timer (Shelly Gen1 & Gen2/3/4)
      if (
        hasCapability(device, "timer") &&
        (device.type === "shelly_gen1" || device.type === "shelly_gen2")
      ) {
        const rem = typeof extra.timer_remaining === "number" && extra.timer_remaining > 0 ? extra.timer_remaining : 0;
        const remLabel = rem > 0 ? `Aktiv: noch ${Math.ceil(rem / 60)} Min` : "Aus";
        sections.push(`
          <div class="detail-section">
            <div class="detail-section-head">
              <span class="detail-section-title">Auto-Aus-Timer (lokal im Shelly)</span>
              <span class="detail-section-val">${escapeHtml(remLabel)}</span>
            </div>
            <div class="detail-pill-row">
              <button type="button" class="detail-pill" data-ctrl-action="set_timer" data-ctrl-timer="900" ${readonly ? "disabled" : ""}>15 Min</button>
              <button type="button" class="detail-pill" data-ctrl-action="set_timer" data-ctrl-timer="1800" ${readonly ? "disabled" : ""}>30 Min</button>
              <button type="button" class="detail-pill" data-ctrl-action="set_timer" data-ctrl-timer="3600" ${readonly ? "disabled" : ""}>60 Min</button>
              <button type="button" class="detail-pill" data-ctrl-action="set_timer" data-ctrl-timer="7200" ${readonly ? "disabled" : ""}>2 Std</button>
              ${rem > 0 ? `<button type="button" class="detail-pill danger" data-ctrl-action="set_timer" data-ctrl-timer="0" ${readonly ? "disabled" : ""}>Timer aus</button>` : ""}
            </div>
          </div>
        `);
      }

      // Live Telemetry KPIs (Add-On Sensors, Power, Energy kWh, Internal Chip Temp, RSSI)
      const kpis = [];
      if (Array.isArray(extra.ext_temperatures) && extra.ext_temperatures.length > 1) {
        extra.ext_temperatures.forEach((entry, idx) => {
          if (entry && typeof entry.tC === "number") {
            kpis.push({
              label: `Temperatur Sensor ${idx + 1}`,
              val: `${entry.tC.toLocaleString("de-DE", { maximumFractionDigits: 1 })} °C`,
            });
          }
        });
      } else if (typeof extra.sensor_temp_c === "number") {
        kpis.push({
          label: "Temperatur (Add-On)",
          val: `${extra.sensor_temp_c.toLocaleString("de-DE", { maximumFractionDigits: 1 })} °C`,
        });
      }
      if (typeof extra.sensor_humidity_pct === "number") {
        kpis.push({
          label: "Luftfeuchtigkeit",
          val: `${extra.sensor_humidity_pct.toLocaleString("de-DE", { maximumFractionDigits: 1 })} %`,
        });
      }
      if (device.power_w !== null && device.power_w !== undefined) {
        kpis.push({ label: "Aktuelle Leistung", val: formatPower(device.power_w) || "0 W" });
      }
      if (typeof extra.energy_kwh === "number") {
        kpis.push({
          label: "Gesamtverbrauch",
          val: `${extra.energy_kwh.toLocaleString("de-DE", { maximumFractionDigits: 2 })} kWh`,
        });
      }
      if (typeof extra.temperature_c === "number") {
        kpis.push({
          label: "Gerätetemperatur (intern)",
          val: `${extra.temperature_c.toLocaleString("de-DE", { maximumFractionDigits: 1 })} °C`,
        });
      }
      if (typeof extra.rssi === "number") {
        kpis.push({ label: "WLAN-Signal", val: `${extra.rssi} dBm` });
      }
      if (kpis.length) {
        sections.push(`
          <div class="detail-kpi-grid">
            ${kpis
              .map(
                (k) => `<div class="detail-kpi"><span class="detail-kpi-label">${escapeHtml(k.label)}</span><span class="detail-kpi-val">${escapeHtml(k.val)}</span></div>`
              )
              .join("")}
          </div>
        `);
      }
    }

    // 2) Fronius GEN24 Solar, BYD HVS & Calibration Detail Sheet
    if (device.type === "fronius") {
      const pvW = typeof extra.pv_w === "number" ? extra.pv_w : (typeof device.power_w === "number" ? device.power_w : 0);
      const loadW = typeof extra.load_w === "number" ? extra.load_w : null;
      const gridW = typeof extra.grid_w === "number" ? extra.grid_w : null;
      const battW = typeof extra.battery_w === "number" ? extra.battery_w : null;
      const battSoc = typeof extra.battery_soc === "number" ? Math.round(extra.battery_soc) : null;

      // 2.1 Kompakter Live-Energiefluss (4 Knoten: PV, Haus, Netz, BYD)
      const pvActive = pvW > 15;
      const gridImport = gridW !== null && gridW > 15;
      const gridExport = gridW !== null && gridW < -15;
      const battCharge = battW !== null && battW < -15;
      const battDischarge = battW !== null && battW > 15;

      const gridDir = gridImport
        ? "↓ Netzbezug"
        : gridExport
          ? "↑ Einspeisung"
          : "● Ausgeglichen";
      const gridCls = gridImport ? "is-import" : gridExport ? "is-export" : "";

      const bydFlowObj = extra.byd && typeof extra.byd === "object" ? extra.byd : null;
      const balInfoFlow = getBydBalancingInfo(bydFlowObj && bydFlowObj.calibration);
      const manualBlockFlow = Boolean(
        !balInfoFlow.active &&
          !(bydFlowObj && bydFlowObj.calibration && bydFlowObj.calibration.active) &&
          bydFlowObj &&
          bydFlowObj.controls &&
          bydFlowObj.controls.discharge_block_active
      );

      const battDir = battCharge
        ? `▲ Lädt +${formatPower(Math.abs(battW))}`
        : battDischarge
          ? `▼ Entlädt −${formatPower(Math.abs(battW))}`
          : balInfoFlow.active
            ? balInfoFlow.remainingMin > 0
              ? `🔒 Balancing (noch ${balInfoFlow.remainingMin} Min.)`
              : "🔒 Balancing (endet gleich)"
            : manualBlockFlow
              ? "🔒 Entladesperre aktiv"
              : extra.storage_charge_state || "● Bereit";
      const battCls = battCharge ? "is-charge" : battDischarge ? "is-discharge" : "";

      sections.push(`
        <div class="ep-quick-link-row">
          <button type="button" class="detail-pill active" data-open-energy-portal="solar" style="width:100%">☀️ Solar.web-Ansicht (Live-Fluss, Kurven &amp; Historie ab 2022) öffnen ↗</button>
        </div>
        <div class="fronius-flow-grid" aria-label="Live-Energiefluss">
          <div class="fronius-flow-node node-pv ${pvActive ? "is-active" : ""}">
            <div class="fronius-flow-head"><span class="fronius-flow-ico">☀</span><span>PV-Anlage</span></div>
            <div class="fronius-flow-val">${escapeHtml(formatPower(pvW) || "0 W")}</div>
            <div class="fronius-flow-dir">${pvActive ? "↓ Erzeugung" : "● Ruhe"}</div>
          </div>
          <div class="fronius-flow-node node-load">
            <div class="fronius-flow-head"><span class="fronius-flow-ico">🏠</span><span>Haus</span></div>
            <div class="fronius-flow-val">${escapeHtml(loadW !== null ? formatPower(loadW) : "–")}</div>
            <div class="fronius-flow-dir">● Verbrauch</div>
          </div>
          <div class="fronius-flow-node node-grid ${gridCls}">
            <div class="fronius-flow-head"><span class="fronius-flow-ico">⚡</span><span>Stromnetz</span></div>
            <div class="fronius-flow-val">${escapeHtml(gridW !== null ? formatPower(Math.abs(gridW)) : "–")}</div>
            <div class="fronius-flow-dir">${escapeHtml(gridDir)}</div>
          </div>
          <div class="fronius-flow-node node-batt ${battCls}">
            <div class="fronius-flow-head"><span class="fronius-flow-ico">🔋</span><span>BYD Speicher</span></div>
            <div class="fronius-flow-val">${battSoc !== null ? `${battSoc} %` : "–"}</div>
            <div class="fronius-flow-dir">${escapeHtml(battDir)}</div>
          </div>
        </div>
      `);

      // 2.2 Erweiterte KPIs + Wechselrichter-Status + MPPT String 1 & 2
      const kpis = [];
      if (typeof extra.day_kwh === "number") {
        kpis.push({
          label: "Tagesertrag",
          val: `${extra.day_kwh.toLocaleString("de-DE", { maximumFractionDigits: 2 })} kWh`,
        });
      }
      if (typeof extra.total_kwh === "number") {
        kpis.push({
          label: "Gesamtertrag",
          val: `${extra.total_kwh.toLocaleString("de-DE", { maximumFractionDigits: 1 })} kWh`,
        });
      }
      if (typeof extra.autonomy_pct === "number") {
        kpis.push({ label: "Autarkiegrad", val: `${Math.round(extra.autonomy_pct)} %` });
      }
      if (extra.inverter_status_label || typeof extra.inverter_status_code === "number") {
        const errSuffix =
          typeof extra.inverter_error_code === "number" && extra.inverter_error_code > 0
            ? ` (Fehler ${extra.inverter_error_code})`
            : "";
        kpis.push({
          label: "Wechselrichter",
          val: `${extra.inverter_status_label || `Status ${extra.inverter_status_code}`}${errSuffix}`,
        });
      }
      if (typeof extra.ac_freq_hz === "number") {
        kpis.push({
          label: "AC-Frequenz",
          val: `${extra.ac_freq_hz.toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} Hz`,
        });
      }
      if (typeof extra.storage_dc_v === "number" || typeof extra.storage_temp_c === "number") {
        const parts = [];
        if (typeof extra.storage_dc_v === "number") {
          parts.push(`${extra.storage_dc_v.toLocaleString("de-DE", { maximumFractionDigits: 1 })} V`);
        }
        if (typeof extra.storage_temp_c === "number") {
          parts.push(`${extra.storage_temp_c.toLocaleString("de-DE", { maximumFractionDigits: 1 })} °C`);
        }
        kpis.push({ label: "Speicher DC / Temp", val: parts.join(" · ") });
      }
      if (kpis.length) {
        sections.push(`
          <div class="detail-kpi-grid">
            ${kpis
              .map(
                (k) => `<div class="detail-kpi"><span class="detail-kpi-label">${escapeHtml(k.label)}</span><span class="detail-kpi-val">${escapeHtml(k.val)}</span></div>`
              )
              .join("")}
          </div>
        `);
      }

      const mppt = extra.mppt && typeof extra.mppt === "object" ? extra.mppt : null;
      if (mppt && (mppt.s1_v !== undefined || mppt.s2_v !== undefined || mppt.s1_w !== undefined || mppt.s2_w !== undefined)) {
        const renderStringBox = (title, w, v, a) => {
          const wStr = typeof w === "number" ? formatPower(w) : "0 W";
          const vStr = typeof v === "number" ? `${v.toLocaleString("de-DE", { maximumFractionDigits: 1 })} V` : "– V";
          const aStr = typeof a === "number" ? `${a.toLocaleString("de-DE", { maximumFractionDigits: 2 })} A` : "– A";
          return `
            <div class="fronius-mppt-card">
              <span class="fronius-mppt-title">${escapeHtml(title)}</span>
              <span class="fronius-mppt-watt">${escapeHtml(wStr)}</span>
              <span class="fronius-mppt-meta">${escapeHtml(vStr)} · ${escapeHtml(aStr)}</span>
            </div>
          `;
        };
        const cellMeta = extra.storage_cell_status_label
          ? `Zellen: ${extra.storage_cell_status_label}${extra.storage_enabled === false ? " (Deaktiviert)" : ""}`
          : "";
        sections.push(`
          <div class="detail-section">
            <div class="detail-section-head">
              <span class="detail-section-title">MPPT Strings</span>
              ${cellMeta ? `<span class="detail-section-val">${escapeHtml(cellMeta)}</span>` : ""}
            </div>
            <div class="fronius-mppt-grid">
              ${renderStringBox("String 1", mppt.s1_w, mppt.s1_v, mppt.s1_a)}
              ${renderStringBox("String 2", mppt.s2_w, mppt.s2_v, mppt.s2_a)}
            </div>
          </div>
        `);
      }

      const byd = extra.byd && typeof extra.byd === "object" ? extra.byd : null;
      if (byd) {
        // 2.3 BYD HVS Turm-1 & Turm-2 Diagnose
        const towers = Array.isArray(byd.towers) ? byd.towers : [];
        if (towers.length || byd.error_number !== undefined || byd.error_string) {
          const hasBydErr = typeof byd.error_number === "number" && byd.error_number > 0;
          const errLabel = hasBydErr
            ? `⚠ Fehler ${byd.error_number}${byd.error_string ? `: ${byd.error_string}` : ""}`
            : `✓ ${byd.error_string && byd.error_string !== "No Error" ? byd.error_string : "Kein Fehler"}`;

          const deltaClass = (mv) => {
            if (typeof mv !== "number") return "neutral";
            if (mv <= 5) return "ok";
            if (mv <= 11) return "warn";
            return "crit";
          };

          const towerCardsHtml = towers
            .map((t) => {
              const deltas = t.module_deltas_mv || {};
              const modOrder = ["m4", "m3", "m2", "m1"];
              const hasMods = modOrder.some((k) => typeof deltas[k] === "number");
              const modHtml = hasMods
                ? `<div class="byd-delta-row">
                    ${modOrder
                      .map((mk) => {
                        const mv = deltas[mk];
                        const cls = deltaClass(mv);
                        const label = mk.toUpperCase();
                        return `<div class="byd-delta-chip ${cls}"><span class="byd-delta-mod">${label}</span><span class="byd-delta-val">${typeof mv === "number" ? `${mv} mV` : "–"}</span></div>`;
                      })
                      .join("")}
                  </div>`
                : "";

              const metaParts = [];
              if (typeof t.max_cell_mv === "number") {
                metaParts.push(`Max ${t.max_cell_mv} mV`);
              }
              if (typeof t.min_cell_mv === "number") {
                metaParts.push(`Min ${t.min_cell_mv} mV`);
              }
              if (typeof t.cell_delta_mv === "number") {
                metaParts.push(`Δ ${t.cell_delta_mv} mV`);
              }
              const balCount = typeof t.balancing_count === "number" ? t.balancing_count : null;
              const balHtml =
                balCount !== null
                  ? `<span class="byd-bal-pill ${balCount > 0 ? "is-active" : ""}">Bal: ${balCount}</span>`
                  : "";

              return `
                <div class="byd-tower-card">
                  <div class="byd-tower-head">
                    <span class="byd-tower-name">Turm ${escapeHtml(String(t.tower))}</span>
                    <div class="byd-tower-badges">
                      ${typeof t.soh_pct === "number" ? `<span class="byd-mini-stat">SOH <strong>${t.soh_pct} %</strong></span>` : ""}
                      ${typeof t.soc_diag_pct === "number" ? `<span class="byd-mini-stat">SOC-Diag <strong>${t.soc_diag_pct.toLocaleString("de-DE", { maximumFractionDigits: 1 })} %</strong></span>` : ""}
                    </div>
                  </div>
                  ${modHtml}
                  <div class="byd-tower-foot">
                    <span class="byd-tower-cells">${escapeHtml(metaParts.join(" · ") || "Zellwerte nicht verfügbar")}</span>
                    ${balHtml}
                  </div>
                </div>
              `;
            })
            .join("");

          sections.push(`
            <div class="detail-section">
              <div class="detail-section-head">
                <span class="detail-section-title">BYD HVS Diagnose</span>
                <span class="byd-err-badge ${hasBydErr ? "is-error" : "is-ok"}">${escapeHtml(errLabel)}</span>
              </div>
              <div class="byd-towers-list">
                ${towerCardsHtml}
              </div>
            </div>
          `);
        }

        // 2.4 Kalibrierungsladung-Box
        const cal = byd.calibration && typeof byd.calibration === "object" ? byd.calibration : null;
        if (cal) {
          const calActive = Boolean(cal.active);
          const calAuto = Boolean(cal.auto_monthly);
          const balInfo = getBydBalancingInfo(cal);
          const calStatusText = cal.status || (calActive ? "Aktiv" : "Bereit");
          const isNotAus = calStatusText.toLowerCase().includes("not-aus") || calStatusText.toLowerCase().includes("fehler");
          const statusCls = isNotAus ? "is-error" : calActive ? "is-active" : "is-idle";

          let lastChargeText = "Unbekannt";
          if (cal.last_full_charge) {
            const norm = String(cal.last_full_charge).trim().replace(" ", "T");
            const dt = new Date(norm);
            if (!Number.isNaN(dt.getTime())) {
              const dateStr = dt.toLocaleDateString("de-DE", {
                day: "2-digit",
                month: "2-digit",
                year: "numeric",
              });
              const diffDays = Math.max(0, Math.floor((Date.now() - dt.getTime()) / 86400000));
              const ageStr =
                diffDays === 0 ? "heute" : diffDays === 1 ? "vor 1 Tag" : `vor ${diffDays} Tagen`;
              lastChargeText = `${dateStr} (${ageStr})`;
            } else {
              lastChargeText = String(cal.last_full_charge);
            }
          }
          const intervalDays = typeof cal.interval_days === "number" ? cal.interval_days : null;
          const nachlaufBannerHtml = balInfo.active
            ? `
              <div class="fronius-nachlauf-banner">
                <div class="fronius-nachlauf-head">
                  <span>⚖ Balancing-Nachlauf · Entladesperre aktiv</span>
                  <span class="fronius-nachlauf-pill">${
                    balInfo.remainingMin > 0
                      ? `noch ca. ${balInfo.remainingMin} Min.`
                      : balInfo.remainingMin === 0
                        ? "endet gleich"
                        : `ca. ${balInfo.durationMin} Min.`
                  }</span>
                </div>
                <div class="fronius-nachlauf-text">
                  Der Speicher ist voll und hält die Entladesperre für den Zellausgleich aktiv${
                    balInfo.endsAtLabel ? ` (Ende ca. ${escapeHtml(balInfo.endsAtLabel)} Uhr)` : ""
                  }. Danach entlädt der BYD automatisch wieder.
                </div>
                ${
                  balInfo.elapsedPct !== null
                    ? `<div class="fronius-nachlauf-bar" aria-hidden="true"><div class="fronius-nachlauf-fill" style="width:${balInfo.elapsedPct}%"></div></div>`
                    : ""
                }
              </div>
            `
            : "";

          sections.push(`
            <div class="detail-section fronius-cal-box ${calActive ? "is-cal-active" : ""}">
              <div class="detail-section-head">
                <span class="detail-section-title">Kalibrierungsladung</span>
                <span class="fronius-cal-status ${statusCls}">${escapeHtml(calStatusText)}</span>
              </div>
              <div class="fronius-cal-meta">
                <span>Letzte Vollladung: <strong>${escapeHtml(lastChargeText)}</strong></span>
                ${intervalDays !== null ? `<span class="fronius-cal-interval">Intervall: ${intervalDays} Tage</span>` : ""}
              </div>
              ${nachlaufBannerHtml}
              <div class="detail-pill-row">
                ${
                  calActive
                    ? `<button type="button" class="detail-pill danger" data-ctrl-action="fronius_calibration_active" data-ctrl-on="false">⏹ Sofort stoppen</button>`
                    : `<button type="button" class="detail-pill success" data-ctrl-action="fronius_calibration_active" data-ctrl-on="true">▶ Kalibrierung starten</button>`
                }
              </div>
              <div class="detail-switch-row">
                <div class="detail-switch-info">
                  <span class="detail-switch-title">Monatliche Automatik</span>
                  <span class="detail-switch-sub">${calAuto ? "Automatische 3-Stufen-Kalibrierung aktiv" : "Manueller Modus (Automatik aus)"}</span>
                </div>
                <button type="button" class="detail-pill ${calAuto ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="fronius_calibration_auto" data-ctrl-on="${!calAuto}">
                  ${calAuto ? "AN" : "AUS"}
                </button>
              </div>
            </div>
          `);
        }

        // 2.5 Speicher-Schnellaktionen (Entladesperre + Notstrom-Mindestreserve Presets)
        const ctrls = byd.controls && typeof byd.controls === "object" ? byd.controls : null;
        if (ctrls) {
          const calActive = Boolean(byd.calibration && byd.calibration.active);
          const balInfoCtrl = getBydBalancingInfo(byd.calibration);
          const disBlockOn = Boolean(ctrls.discharge_block_active);
          const minRes = typeof ctrls.min_reserve_pct === "number" ? ctrls.min_reserve_pct : null;
          const disSubText = balInfoCtrl.active
            ? balInfoCtrl.remainingMin > 0
              ? `🔒 Balancing-Nachlauf – noch ca. ${balInfoCtrl.remainingMin} Min. (hebt sich automatisch auf)`
              : "🔒 Balancing-Nachlauf endet gleich (hebt sich automatisch auf)"
            : calActive
              ? "🔒 Gesperrt während aktiver Kalibrierung"
              : disBlockOn
                ? "Akku wird gehalten (Entladegrenze 0 %)"
                : "Normale Akku-Entladung aktiv";

          sections.push(`
            <div class="detail-section">
              <div class="detail-section-head">
                <span class="detail-section-title">Speicher-Schnellaktionen</span>
              </div>
              <div class="detail-switch-row ${calActive ? "is-warn-locked" : ""}">
                <div class="detail-switch-info">
                  <span class="detail-switch-title">Entladesperre (Akku halten)</span>
                  <span class="detail-switch-sub">${escapeHtml(disSubText)}</span>
                </div>
                <button type="button"
                  class="detail-pill ${disBlockOn && !calActive ? "active" : ""} ${calActive ? "is-locked" : ""}"
                  style="flex:0 0 auto"
                  data-ctrl-action="fronius_discharge_block"
                  data-ctrl-on="${!disBlockOn}"
                  data-cal-locked="${calActive ? "1" : "0"}">
                  ${calActive ? "🔒 Gesperrt" : disBlockOn ? "Aktiv" : "Aus"}
                </button>
              </div>
              <div class="detail-section-head" style="margin-top:4px">
                <span class="detail-section-title">Notstrom-Mindestreserve</span>
                <span class="detail-section-val">${minRes !== null ? `${minRes} %` : "–"}</span>
              </div>
              <div class="detail-pill-row">
                ${[5, 20, 50]
                  .map(
                    (pct) =>
                      `<button type="button" class="detail-pill ${minRes === pct ? "active" : ""}" data-ctrl-action="fronius_min_reserve" data-ctrl-value="${pct}">${pct} %</button>`
                  )
                  .join("")}
              </div>
            </div>
          `);
        }
      }

      // 2.6 Lokaler GEN24 BYD Min/Max SoC Ladebereich (100 % lokal über GEN24 Web-API)
      const socLimits =
        extra.soc_limits && typeof extra.soc_limits === "object" ? extra.soc_limits : null;
      if (socLimits) {
        const calActive = Boolean(byd && byd.calibration && byd.calibration.active);
        if (!socLimits.configured) {
          sections.push(`
            <div class="detail-section">
              <div class="detail-section-head">
                <span class="detail-section-title">BYD Ladebereich (Min / Max SoC)</span>
                <span class="detail-section-val">Nicht eingerichtet</span>
              </div>
              <div class="soc-info-note">
                Trage dein GEN24 <strong>Technician-Passwort</strong> in Home Assistant unter
                <em>Add-ons → Offline Home Control → Konfiguration</em> (<code>fronius_web_password</code>) ein,
                um Min- und Max-SoC direkt lokal am GEN24 anzuzeigen und zu ändern.
              </div>
            </div>
          `);
        } else if (socLimits.auth_error) {
          sections.push(`
            <div class="detail-section">
              <div class="detail-section-head">
                <span class="detail-section-title">BYD Ladebereich (Min / Max SoC)</span>
                <span class="detail-section-val" style="color:var(--danger,#f87171)">Login-Fehler</span>
              </div>
              <div class="soc-info-note is-error">
                Anmeldung am GEN24 fehlgeschlagen. Bitte Benutzername (<code>technician</code> / <code>customer</code>)
                und Passwort in den Add-on-Einstellungen prüfen und das Add-on neu starten.
              </div>
            </div>
          `);
        } else {
          const liveMode = socLimits.mode === "manual" ? "manual" : "auto";
          const liveMin = typeof socLimits.soc_min === "number" ? socLimits.soc_min : 5;
          const liveMax = typeof socLimits.soc_max === "number" ? socLimits.soc_max : 100;
          const draft =
            froniusSocDraft && froniusSocDraft.deviceId === device.id
              ? froniusSocDraft
              : { deviceId: device.id, mode: liveMode, soc_min: liveMin, soc_max: liveMax };

          const dMode = draft.mode === "manual" ? "manual" : "auto";
          const dMin = dMode === "auto" ? 5 : Math.max(5, Math.min(95, Number(draft.soc_min) || 5));
          const dMax = dMode === "auto" ? 100 : Math.max(dMin, Math.min(100, Number(draft.soc_max) || 100));
          const isDirty =
            dMode !== liveMode ||
            (dMode === "manual" && (dMin !== liveMin || dMax !== liveMax));

          const curSocPct =
            typeof extra.battery_soc === "number"
              ? Math.max(0, Math.min(100, Math.round(extra.battery_soc)))
              : null;
          const barLeft = dMin;
          const barWidth = Math.max(2, dMax - dMin);

          const manualControlsHtml =
            dMode === "manual"
              ? `
                <div class="soc-control-group">
                  <div class="detail-section-head">
                    <span class="detail-section-title">Minimaler Ladezustand (Min SoC)</span>
                    <span class="detail-section-val">${dMin} %</span>
                  </div>
                  <div class="detail-stepper">
                    <button type="button" class="stepper-btn" data-soc-draft-step="min:-5" ${readonly || dMin <= 5 ? "disabled" : ""}>−5 %</button>
                    <div class="stepper-center">
                      <span class="stepper-target">${dMin} %</span>
                      <span class="stepper-sub">Untere Grenze (5–95 %)</span>
                    </div>
                    <button type="button" class="stepper-btn" data-soc-draft-step="min:+5" ${readonly || dMin >= Math.min(95, dMax) ? "disabled" : ""}>+5 %</button>
                  </div>
                  <div class="detail-pill-row">
                    ${[5, 20, 40, 60]
                      .map(
                        (p) =>
                          `<button type="button" class="detail-pill ${dMin === p ? "active" : ""}" data-soc-draft-set="min:${p}" ${readonly || p > dMax ? "disabled" : ""}>${p} %</button>`
                      )
                      .join("")}
                  </div>
                </div>

                <div class="soc-control-group">
                  <div class="detail-section-head">
                    <span class="detail-section-title">Maximaler Ladezustand (Max SoC)</span>
                    <span class="detail-section-val">${dMax} %</span>
                  </div>
                  <div class="detail-stepper">
                    <button type="button" class="stepper-btn" data-soc-draft-step="max:-5" ${readonly || calActive || dMax <= Math.max(10, dMin) ? "disabled" : ""}>−5 %</button>
                    <div class="stepper-center">
                      <span class="stepper-target">${dMax} %</span>
                      <span class="stepper-sub">${calActive ? "🔒 Kalibrierung aktiv (100 %)" : "Obere Grenze (10–100 %)"}</span>
                    </div>
                    <button type="button" class="stepper-btn" data-soc-draft-step="max:+5" ${readonly || dMax >= 100 ? "disabled" : ""}>+5 %</button>
                  </div>
                  <div class="detail-pill-row">
                    ${[70, 80, 90, 100]
                      .map(
                        (p) =>
                          `<button type="button" class="detail-pill ${dMax === p ? "active" : ""}" data-soc-draft-set="max:${p}" ${readonly || p < dMin || (calActive && p < 100) ? "disabled" : ""}>${p} %</button>`
                      )
                      .join("")}
                  </div>
                </div>
              `
              : `<div class="soc-info-note">Im Modus <strong>Automatisch</strong> nutzt der GEN24 den vollen Standard-Bereich (5 % – 100 %).</div>`;

          sections.push(`
            <div class="detail-section">
              <div class="detail-section-head">
                <span class="detail-section-title">BYD Ladebereich (GEN24)</span>
                <span class="detail-section-val">${liveMode === "manual" ? `${liveMin} – ${liveMax} %` : "Automatisch"}</span>
              </div>

              <div class="soc-range-wrap" aria-label="BYD SoC Ladebereich">
                <div class="soc-range-track">
                  <div class="soc-range-fill" style="left:${barLeft}%;width:${barWidth}%"></div>
                  ${
                    curSocPct !== null
                      ? `<div class="soc-range-marker" style="left:${curSocPct}%" title="Aktueller BYD-Stand: ${curSocPct} %"></div>`
                      : ""
                  }
                </div>
                <div class="soc-range-labels">
                  <span>Min ${dMin} %</span>
                  ${curSocPct !== null ? `<span class="soc-range-now">Aktuell ${curSocPct} %</span>` : ""}
                  <span>Max ${dMax} %</span>
                </div>
              </div>

              <div class="detail-pill-row">
                <button type="button" class="detail-pill ${dMode === "manual" ? "active" : ""}" data-soc-draft-mode="manual" ${readonly ? "disabled" : ""}>Manuell</button>
                <button type="button" class="detail-pill ${dMode === "auto" ? "active" : ""}" data-soc-draft-mode="auto" ${readonly ? "disabled" : ""}>Automatisch</button>
              </div>

              ${manualControlsHtml}

              <div class="detail-pill-row" style="margin-top:4px">
                <button type="button" class="detail-pill ${isDirty ? "active" : ""}" data-soc-save="1" ${readonly || !isDirty ? "disabled" : ""}>
                  ${isDirty ? "💾 Am GEN24 speichern" : "✓ Gespeichert"}
                </button>
                ${
                  isDirty
                    ? `<button type="button" class="detail-pill" style="flex:0 0 auto" data-soc-reset="1">Zurücksetzen</button>`
                    : ""
                }
              </div>
            </div>
          `);
        }
      }

      // 2.7 Dynamische PV-Reserve-Automatik (06:00 & 17:00 Uhr, Flash-schonend)
      const socAuto =
        extra.soc_auto && typeof extra.soc_auto === "object" ? extra.soc_auto : null;
      if (socAuto) {
        const autoOn = Boolean(socAuto.enabled);
        const notifyOn = socAuto.notify_enabled !== false;
        const calActive = Boolean(byd && byd.calibration && byd.calibration.active);
        const winRes = typeof socAuto.winter_reserve_pct === "number" ? socAuto.winter_reserve_pct : 70;
        const fToday =
          typeof socAuto.forecast_today_kwh === "number"
            ? `${socAuto.forecast_today_kwh.toLocaleString("de-DE", { maximumFractionDigits: 1 })} kWh`
            : "–";
        const fTom =
          typeof socAuto.forecast_tomorrow_kwh === "number"
            ? `${socAuto.forecast_tomorrow_kwh.toLocaleString("de-DE", { maximumFractionDigits: 1 })} kWh`
            : "–";
        const baseL =
          typeof socAuto.base_load_kwh === "number"
            ? `~${socAuto.base_load_kwh.toLocaleString("de-DE", { maximumFractionDigits: 0 })} kWh`
            : "–";
        const tgtMin = typeof socAuto.target_min_soc === "number" ? socAuto.target_min_soc : winRes;
        const resKwh =
          typeof socAuto.reserve_kwh === "number"
            ? socAuto.reserve_kwh.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })
            : "–";
        const stageLbl = socAuto.stage_label || "Bereit";
        const basisLbl = socAuto.basis_label || "Heute";
        const canRunNow = Boolean(
          socLimits && socLimits.configured && !socLimits.auth_error && socAuto.available && !calActive
        );
        let lastRunHtml = "";
        if (socAuto.last_run_at || socAuto.last_action) {
          let tStr = "";
          if (socAuto.last_run_at) {
            const dt = new Date(socAuto.last_run_at);
            if (!Number.isNaN(dt.getTime())) {
              tStr = dt.toLocaleString("de-DE", {
                day: "2-digit",
                month: "2-digit",
                hour: "2-digit",
                minute: "2-digit",
              });
            }
          }
          const partsLast = [tStr ? `Zuletzt: ${tStr}` : "", socAuto.last_action || ""].filter(Boolean);
          if (partsLast.length) {
            lastRunHtml = `<div class="soc-auto-last">${escapeHtml(partsLast.join(" · "))}</div>`;
          }
        }
        const mHr = String(socAuto.morning_hour ?? 6).padStart(2, "0");
        const eHr = String(socAuto.evening_hour ?? 17).padStart(2, "0");

        const autoStatusCls = !autoOn ? "is-off" : calActive ? "is-paused" : "is-active";
        const autoStatusTxt = !autoOn
          ? "Automatik aus"
          : calActive
            ? "Pausiert · Kalibrierung"
            : `Automatik aktiv · ${mHr}:00 &amp; ${eHr}:00`;

        sections.push(`
          <div class="detail-section ${autoOn && !calActive ? "soc-auto-active" : ""}">
            <div class="detail-section-head">
              <span class="detail-section-title">🤖 PV-Reserve-Automatik</span>
              <span class="soc-auto-status-badge ${autoStatusCls}"><span class="soc-auto-status-dot" aria-hidden="true"></span>${autoStatusTxt}</span>
            </div>

            <div class="detail-switch-row">
              <div class="detail-switch-info">
                <span class="detail-switch-title">Dynamische Notstromreserve</span>
                <span class="detail-switch-sub">${
                  calActive
                    ? "🔒 Pausiert während BYD-Kalibrierung"
                    : autoOn
                      ? `Öffnet Fenster schrittweise bei PV-Überschuss (max. 2×/Tag)`
                      : "Derzeit deaktiviert – manuelle Steuerung aktiv"
                }</span>
              </div>
              <button type="button" class="detail-pill soc-auto-toggle-btn ${autoStatusCls} ${autoOn ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="fronius_soc_auto_config" data-ctrl-on="${!autoOn}" ${readonly ? "disabled" : ""}>
                ${!autoOn ? "AUS" : calActive ? "PAUSIERT" : "● AN"}
              </button>
            </div>

            <div class="detail-switch-row">
              <div class="detail-switch-info">
                <span class="detail-switch-title">🔔 Push-Benachrichtigung</span>
                <span class="detail-switch-sub">${
                  notifyOn
                    ? "Handy-Push bei Anpassung (mit Ziel-% &amp; Grund)"
                    : "Aus – keine Handy-Benachrichtigung"
                }</span>
              </div>
              <button type="button" class="detail-pill soc-auto-toggle-btn ${notifyOn ? "is-active active" : "is-off"}" style="flex:0 0 auto" data-ctrl-action="fronius_soc_auto_config" data-ctrl-notify="${!notifyOn}" ${readonly ? "disabled" : ""}>
                ${notifyOn ? "● AN" : "AUS"}
              </button>
            </div>

            <div class="detail-section-head" style="margin-top:4px">
              <span class="detail-section-title">Max. Winter-Notstromreserve</span>
              <span class="detail-section-val">${winRes} % (~${(20.48 * winRes / 100).toLocaleString("de-DE", { maximumFractionDigits: 1 })} kWh)</span>
            </div>
            <div class="detail-pill-row">
              ${[40, 50, 60, 70, 80]
                .map(
                  (pct) =>
                    `<button type="button" class="detail-pill ${winRes === pct ? "active" : ""}" data-ctrl-action="fronius_soc_auto_config" data-ctrl-value="${pct}" ${readonly ? "disabled" : ""}>${pct} %</button>`
                )
                .join("")}
            </div>

            <div class="soc-auto-kpi-grid">
              <div class="soc-auto-kpi">
                <span class="soc-auto-kpi-lbl">PV Heute</span>
                <span class="soc-auto-kpi-val">${escapeHtml(fToday)}</span>
              </div>
              <div class="soc-auto-kpi">
                <span class="soc-auto-kpi-lbl">PV Morgen</span>
                <span class="soc-auto-kpi-val">${escapeHtml(fTom)}</span>
              </div>
              <div class="soc-auto-kpi">
                <span class="soc-auto-kpi-lbl">Ø Basislast</span>
                <span class="soc-auto-kpi-val">${escapeHtml(baseL)}</span>
              </div>
            </div>

            <div class="soc-auto-calc-box">
              <div class="soc-auto-calc-head">
                <strong>Ziel-Min-SoC: ${tgtMin} % (${resKwh} kWh Reserve)</strong>
                <span class="soc-auto-stage-pill">${escapeHtml(stageLbl)}</span>
              </div>
              <div class="soc-auto-calc-sub">
                Basis: Prognose ${escapeHtml(basisLbl)} · ${escapeHtml(socAuto.load_source || "Haus + WP")}${
                  typeof socAuto.vitocal_avg_kwh === "number"
                    ? ` (WP Ø ${socAuto.vitocal_avg_kwh.toLocaleString("de-DE", { maximumFractionDigits: 1 })} kWh)`
                    : ""
                }
              </div>
              ${lastRunHtml}
            </div>

            <div class="detail-pill-row">
              <button type="button" class="detail-pill ${canRunNow ? "active" : ""}" data-ctrl-action="fronius_soc_auto_run" ${readonly || !canRunNow ? "disabled" : ""}>
                ▶ Jetzt prüfen &amp; anwenden (${tgtMin} %)
              </button>
            </div>
          </div>
        `);
      }
    }

    // 3) Fronius Wattpilot Wallbox Sheet
    if (device.type === "ha_wallbox") {
      const carStateMap = {
        charging: "Lädt",
        idle: "Bereit",
        complete: "Fertig",
        waitcar: "Wartet auf Auto",
        "no car": "Kein Auto",
      };
      const rawCarState = String(extra.car_state || "Idle");
      const niceCarState = carStateMap[rawCarState.toLowerCase()] || rawCarState;
      const isCarConn = Boolean(
        extra.car_connected_bool ??
          (rawCarState.toLowerCase() !== "idle" &&
            String(extra.car_connected || "").toLowerCase() !== "no car")
      );
      const sessionKwh =
        typeof extra.session_kwh === "number"
          ? extra.session_kwh
          : typeof extra.day_kwh === "number"
            ? extra.day_kwh
            : null;
      const kpis = [
        { label: "Status", val: niceCarState },
        { label: "Ladeleistung", val: formatPower(device.power_w ?? 0) || "0 W" },
      ];
      if (sessionKwh !== null) {
        kpis.push({
          label: isCarConn ? "Aktuelle Ladung" : "Letzte Ladung",
          val: `${sessionKwh.toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} kWh`,
        });
      }
      if (typeof extra.total_kwh === "number") {
        kpis.push({
          label: "Gesamt geladen",
          val: `${extra.total_kwh.toLocaleString("de-DE", { maximumFractionDigits: 1 })} kWh`,
        });
      }
      const nextTripTime =
        typeof extra.next_trip_time === "string" && /^\d{2}:\d{2}/.test(extra.next_trip_time)
          ? extra.next_trip_time.slice(0, 5)
          : "07:00";
      const nextTripKwh =
        typeof extra.next_trip_kwh === "number" ? extra.next_trip_kwh : null;
      const hasNextTripKwh =
        nextTripKwh !== null && extra.entities && extra.entities.next_trip_charging;
      const nextTripActive = String(extra.mode || "").toLowerCase() === "next trip";

      const wbKey = /wattpilot[_\s-]*2|\b2\b/.test(`${device.id || ""} ${device.name || ""}`.toLowerCase())
        ? "wattpilot_2"
        : "wattpilot_1";
      sections.push(`
        <div class="detail-kpi-grid">
          ${kpis.map((k) => `<div class="detail-kpi"><span class="detail-kpi-label">${escapeHtml(k.label)}</span><span class="detail-kpi-val">${escapeHtml(k.val)}</span></div>`).join("")}
        </div>
        ${renderDetailConsumerMixSection(wbKey)}
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">Ladevorgang</span>
          </div>
          <div class="detail-pill-row">
            <button type="button" class="detail-pill success" data-ctrl-action="wallbox_start">▶ Starten</button>
            <button type="button" class="detail-pill danger" data-ctrl-action="wallbox_stop">■ Stoppen</button>
            <button type="button" class="detail-pill" data-ctrl-action="wallbox_force">⚡ Sofortladen</button>
          </div>
        </div>
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">Lademodus</span>
            <span class="detail-section-val">${escapeHtml(extra.mode === "Default" ? "Standard" : extra.mode || "Standard")}</span>
          </div>
          <div class="detail-pill-row">
            ${(extra.modes || ["Default", "Eco", "Next Trip"])
              .map(
                (m) =>
                  `<button type="button" class="detail-pill ${extra.mode === m ? "active" : ""}" data-ctrl-action="wallbox_mode" data-ctrl-mode="${escapeHtml(m)}">${escapeHtml(m === "Default" ? "Standard" : m)}</button>`
              )
              .join("")}
          </div>
        </div>
        <div class="detail-section ${nextTripActive ? "is-next-trip-active" : ""}">
          <div class="detail-section-head">
            <span class="detail-section-title">🕒 Next Trip Abfahrtszeit</span>
            <span class="detail-section-val">${extra.next_trip_time ? `${escapeHtml(nextTripTime)} Uhr` : "Einstellen"}</span>
          </div>
          <div class="detail-time-row">
            <input type="time" id="detail-next-trip-time" class="detail-time-input" value="${escapeHtml(nextTripTime)}" aria-label="Next Trip Abfahrtszeit">
            <button type="button" class="detail-pill active" style="flex:0 0 auto" data-ctrl-action="wallbox_next_trip_time">Übernehmen</button>
          </div>
          ${
            hasNextTripKwh
              ? `<div class="detail-switch-row">
                  <div class="detail-switch-info">
                    <span class="detail-switch-title">Ziel-Energiemenge</span>
                    <span class="detail-switch-sub">Bis zur Abfahrt nachzuladen</span>
                  </div>
                  <div class="detail-mini-stepper">
                    <button type="button" class="detail-mini-btn" data-ctrl-action="wallbox_next_trip_kwh" data-ctrl-kwh="${Math.max(5, Math.round(nextTripKwh - 5))}" aria-label="5 kWh weniger">−</button>
                    <span class="detail-mini-val">${nextTripKwh.toLocaleString("de-DE", { maximumFractionDigits: 0 })} kWh</span>
                    <button type="button" class="detail-mini-btn" data-ctrl-action="wallbox_next_trip_kwh" data-ctrl-kwh="${Math.min(120, Math.round(nextTripKwh + 5))}" aria-label="5 kWh mehr">+</button>
                  </div>
                </div>`
              : ""
          }
        </div>
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">Max. Ladestrom</span>
            <span class="detail-section-val" id="detail-current-val">${extra.max_current_a ?? 16} A</span>
          </div>
          <input type="range" class="detail-range" min="${extra.min_current_a ?? 6}" max="${extra.max_current_limit_a ?? 16}" step="1" value="${extra.max_current_a ?? 16}" data-ctrl-range="wallbox_current">
        </div>
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">Phasenwahl &amp; Optionen</span>
          </div>
          <div class="detail-pill-row">
            ${(extra.phase_modes || ["Auto", "1 Phase", "3 Phases"])
              .map(
                (p) =>
                  `<button type="button" class="detail-pill ${extra.phase_mode === p ? "active" : ""}" data-ctrl-action="wallbox_phase" data-ctrl-mode="${escapeHtml(p)}">${escapeHtml(p === "3 Phases" ? "3 Phasen" : p === "1 Phase" ? "1 Phase" : "Auto")}</button>`
              )
              .join("")}
          </div>
          <div class="detail-switch-row">
            <div class="detail-switch-info">
              <span class="detail-switch-title">PV-Überschussladen</span>
              <span class="detail-switch-sub">Nutzt überschüssigen Solarstrom</span>
            </div>
            <button type="button" class="detail-pill ${extra.pv_surplus ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="wallbox_pv_surplus" data-ctrl-on="${!extra.pv_surplus}">
              ${extra.pv_surplus ? "An" : "Aus"}
            </button>
          </div>
          <div class="detail-switch-row">
            <div class="detail-switch-info">
              <span class="detail-switch-title">Lade-Boost</span>
              <span class="detail-switch-sub">Schnellladen mit Speicher-Unterstützung</span>
            </div>
            <button type="button" class="detail-pill ${extra.boost ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="wallbox_boost" data-ctrl-on="${!extra.boost}">
              ${extra.boost ? "An" : "Aus"}
            </button>
          </div>
        </div>
      `);
    }

    // 4) Climate / Viessmann Vitocal / Shelly BLU TRV Sheet
    if (device.type === "ha_climate") {
      const targetT = typeof extra.target_temp === "number" ? extra.target_temp : 20.0;
      const curT = typeof extra.current_temp === "number" ? extra.current_temp : null;
      const flowT = typeof extra.flow_temp === "number" ? extra.flow_temp : null;
      const minT = typeof extra.min_temp === "number" ? extra.min_temp : 5.0;
      const maxT = typeof extra.max_temp === "number" ? extra.max_temp : 30.0;
      const stepT =
        typeof extra.temp_step === "number" && extra.temp_step >= 0.5 ? extra.temp_step : 0.5;
      const nextDown = Math.max(minT, Math.round((targetT - stepT) * 10) / 10);
      const nextUp = Math.min(maxT, Math.round((targetT + stepT) * 10) / 10);
      const isHeatPumpCurve = Boolean(extra.current_temp_is_flow);
      const isVitocal = Boolean(
        hasCapability(device, "water_heater") ||
          extra.compressor_on !== undefined ||
          extra.cop_day !== undefined
      );
      const isBluTrv = Boolean(
        !isVitocal &&
          (extra.is_blu_trv ||
            extra.blu_trv_id !== undefined ||
            String(device.id || "").toLowerCase().includes("blutrv"))
      );
      const programLabels = {
        reducedHeating: "Reduziert",
        reducedEnergySaving: "Reduziert (Eco)",
        normalHeating: "Normal",
        normalEnergySaving: "Normal (Eco)",
        comfortHeating: "Komfort",
        comfortEnergySaving: "Komfort (Eco)",
        standby: "Standby",
        fixed: "Festwert",
        frostprotection: "Frostschutz",
      };
      const modeLabel =
        extra.hvac_mode === "auto"
          ? "Automatik"
          : extra.hvac_mode === "heat"
            ? "Heizen"
            : extra.hvac_mode === "off"
              ? "Aus"
              : extra.hvac_mode || "Heizen";
      const progLabel = extra.active_program ? programLabels[extra.active_program] || "" : "";
      const headStatus = isBluTrv
        ? extra.boost_active
          ? "🚀 Boost · 100 % Ventil"
          : typeof extra.valve_pct === "number" && extra.valve_pct > 0
            ? `🔥 Heizt · Ventil ${extra.valve_pct} %`
            : "💤 Standby · Ventil 0 %"
        : progLabel
          ? `${modeLabel} · ${progLabel}`
          : modeLabel;
      const subTempText =
        curT !== null
          ? `Raum: ${curT.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C`
          : flowT !== null
            ? `Vorlauf: ${flowT.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C`
            : "Temperatur regeln";
      const targetDisplay =
        stepT >= 1 && Number.isInteger(targetT)
          ? targetT.toLocaleString("de-DE", { maximumFractionDigits: 0 })
          : targetT.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

      // 4.0 Shelly BLU TRV 4-Node Live Status Grid
      if (isBluTrv) {
        const valvePct = typeof extra.valve_pct === "number" ? extra.valve_pct : null;
        const battPct = typeof extra.battery_pct === "number" ? extra.battery_pct : null;
        const rssiVal = typeof extra.rssi === "number" ? `${extra.rssi} dBm` : "";
        const linkMode = extra.local_rpc ? "📡 Lokal" : "HA";
        const roomVal =
          curT !== null
            ? `${curT.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C`
            : "–";
        const roomSub =
          typeof extra.external_temp_c === "number"
            ? `Ext. Sensor: ${extra.external_temp_c.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C`
            : `Soll ${targetDisplay} °C`;
        const valveVal = valvePct !== null ? `${valvePct} %` : "–";
        const valveSub = extra.boost_active
          ? "🚀 Boost aktiv"
          : valvePct !== null && valvePct > 0
            ? "🔥 Heizt aktiv"
            : "💤 Geschlossen";
        const battVal = battPct !== null ? `${battPct} %` : "–";
        const battSub = [rssiVal, linkMode].filter(Boolean).join(" · ") || linkMode;
        const battCls = battPct !== null && battPct <= 20 ? "is-import" : "";

        let ctxTitle = "Tastensperre";
        let ctxIco = extra.child_lock ? "🔒" : "🔓";
        let ctxVal = extra.child_lock ? "Gesperrt" : "Frei";
        let ctxSub = "Drehrad am TRV";
        let ctxCls = "";
        if (extra.window_sensor_name) {
          ctxTitle = "Fenster";
          ctxIco = "🪟";
          ctxVal = extra.window_open ? "Offen" : "Zu";
          ctxSub = String(extra.window_sensor_name);
          ctxCls = extra.window_open ? "is-import" : "is-export";
        } else if (extra.linked_temp_sensor_name && typeof extra.linked_temp_c === "number") {
          ctxTitle = "Raumsensor";
          ctxIco = "🌡️";
          ctxVal = `${extra.linked_temp_c.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C`;
          ctxSub =
            typeof extra.linked_humidity_pct === "number"
              ? `${extra.linked_humidity_pct} % · ${extra.linked_temp_sensor_name}`
              : String(extra.linked_temp_sensor_name);
        }

        sections.push(`
          <div class="fronius-flow-grid" aria-label="Heizkörper Live-Status">
            <div class="fronius-flow-node node-pv ${curT !== null ? "is-active" : ""}">
              <div class="fronius-flow-head"><span class="fronius-flow-ico">🌡️</span><span>Raum / Ist</span></div>
              <div class="fronius-flow-val">${escapeHtml(roomVal)}</div>
              <div class="fronius-flow-dir">${escapeHtml(roomSub)}</div>
            </div>
            <div class="fronius-flow-node node-batt ${extra.boost_active || (valvePct !== null && valvePct > 0) ? "is-charge" : ""}">
              <div class="fronius-flow-head"><span class="fronius-flow-ico">🔧</span><span>Ventil</span></div>
              <div class="fronius-flow-val">${escapeHtml(valveVal)}</div>
              <div class="fronius-flow-dir">${escapeHtml(valveSub)}</div>
            </div>
            <div class="fronius-flow-node node-grid ${battCls}">
              <div class="fronius-flow-head"><span class="fronius-flow-ico">🔋</span><span>Batterie</span></div>
              <div class="fronius-flow-val">${escapeHtml(battVal)}</div>
              <div class="fronius-flow-dir">${escapeHtml(battSub)}</div>
            </div>
            <div class="fronius-flow-node node-load ${ctxCls}">
              <div class="fronius-flow-head"><span class="fronius-flow-ico">${ctxIco}</span><span>${escapeHtml(ctxTitle)}</span></div>
              <div class="fronius-flow-val">${escapeHtml(ctxVal)}</div>
              <div class="fronius-flow-dir">${escapeHtml(ctxSub)}</div>
            </div>
          </div>
        `);
      }

      // 4.1 Vitocal 4-Node Live Status Grid
      if (isVitocal && (extra.compressor_on !== undefined || extra.cop_day !== undefined || extra.system_pressure_bar !== undefined)) {
        const compOn = Boolean(extra.compressor_on);
        const elW = typeof extra.elec_power_w === "number" ? extra.elec_power_w : null;
        const thW = typeof extra.thermal_power_w === "number" ? extra.thermal_power_w : null;
        const compVal = compOn ? (elW !== null ? formatPower(elW) : "Aktiv") : "Bereit";
        const compSub = compOn && thW !== null
          ? `→ ${formatPower(thW)} Wärme`
          : extra.circ_pump_on
            ? "Umwälzpumpe aktiv"
            : "Standby";

        const copVal =
          typeof extra.cop_day === "number" && extra.cop_day > 0
            ? `COP ${extra.cop_day.toLocaleString("de-DE", { maximumFractionDigits: 1 })}`
            : typeof extra.jaz_total === "number"
              ? `JAZ ${extra.jaz_total.toLocaleString("de-DE", { maximumFractionDigits: 1 })}`
              : "–";
        const jazParts = [];
        if (typeof extra.jaz_total === "number") {
          jazParts.push(`JAZ ${extra.jaz_total.toLocaleString("de-DE", { maximumFractionDigits: 1 })}`);
        }
        if (typeof extra.jaz_heating === "number" && typeof extra.jaz_ww === "number") {
          jazParts.push(`H ${extra.jaz_heating.toLocaleString("de-DE", { maximumFractionDigits: 1 })} · WW ${extra.jaz_ww.toLocaleString("de-DE", { maximumFractionDigits: 1 })}`);
        }
        const copSub = jazParts.join(" · ") || "Tages-Effizienz";

        const press = typeof extra.system_pressure_bar === "number" ? extra.system_pressure_bar : null;
        const pressCls =
          press === null ? "" : press < 0.9 ? "is-import" : press < 1.2 ? "is-discharge" : "is-export";
        const pressVal =
          press !== null
            ? `${press.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} bar`
            : "–";
        const hydParts = [];
        if (typeof extra.flow_rate_m3h === "number") {
          hydParts.push(`${extra.flow_rate_m3h.toLocaleString("de-DE", { maximumFractionDigits: 2 })} m³/h`);
        }
        if (typeof extra.internal_pump_pct === "number") {
          hydParts.push(`Pumpe ${extra.internal_pump_pct} %`);
        }
        const hydSub = hydParts.join(" · ") || (extra.circ_pump_on ? "Pumpe aktiv" : "Pumpe aus");

        const elecToday = typeof extra.elec_day_kwh === "number" ? extra.elec_day_kwh : null;
        const heatToday = typeof extra.heat_day_kwh === "number" ? extra.heat_day_kwh : null;
        const todayVal =
          elecToday !== null
            ? `${elecToday.toLocaleString("de-DE", { maximumFractionDigits: 1 })} kWh`
            : "–";
        const todaySub =
          heatToday !== null
            ? `Wärme: ${heatToday.toLocaleString("de-DE", { maximumFractionDigits: 1 })} kWh`
            : "Strom heute";

        sections.push(`
          <div class="fronius-flow-grid" aria-label="Vitocal Live-Status">
            <div class="fronius-flow-node node-batt ${compOn ? "is-charge" : ""}">
              <div class="fronius-flow-head"><span class="fronius-flow-ico">⚙️</span><span>Kompressor</span></div>
              <div class="fronius-flow-val">${escapeHtml(compVal)}</div>
              <div class="fronius-flow-dir">${escapeHtml(compSub)}</div>
            </div>
            <div class="fronius-flow-node node-pv ${typeof extra.cop_day === "number" && extra.cop_day >= 3 ? "is-active" : ""}">
              <div class="fronius-flow-head"><span class="fronius-flow-ico">📊</span><span>Effizienz</span></div>
              <div class="fronius-flow-val">${escapeHtml(copVal)}</div>
              <div class="fronius-flow-dir">${escapeHtml(copSub)}</div>
            </div>
            <div class="fronius-flow-node node-grid ${pressCls}">
              <div class="fronius-flow-head"><span class="fronius-flow-ico">💧</span><span>Hydraulik</span></div>
              <div class="fronius-flow-val">${escapeHtml(pressVal)}</div>
              <div class="fronius-flow-dir">${escapeHtml(hydSub)}</div>
            </div>
            <div class="fronius-flow-node node-load">
              <div class="fronius-flow-head"><span class="fronius-flow-ico">⚡</span><span>Heute</span></div>
              <div class="fronius-flow-val">${escapeHtml(todayVal)}</div>
              <div class="fronius-flow-dir">${escapeHtml(todaySub)}</div>
            </div>
          </div>
        `);
      }

      // 4.2 Haupt-Stepper + Betriebsart + Programm-Presets
      const presetMap = { comfort: "Komfort", home: "Normal", sleep: "Reduziert" };
      const opModeMap = { heating: "Heizen", standby: "Standby" };
      const presetButtonsHtml =
        Array.isArray(extra.preset_modes) && extra.preset_modes.length > 0
          ? `<div class="detail-section-head" style="margin-top:4px">
              <span class="detail-section-title">Heizprogramm</span>
              <span class="detail-section-val">${escapeHtml(presetMap[extra.preset_mode] || progLabel || "")}</span>
            </div>
            <div class="detail-pill-row">
              ${extra.preset_modes
                .map(
                  (pm) =>
                    `<button type="button" class="detail-pill ${extra.preset_mode === pm ? "active" : ""}" data-ctrl-action="climate_preset" data-ctrl-mode="${escapeHtml(pm)}">${escapeHtml(presetMap[pm] || pm)}</button>`
                )
                .join("")}
            </div>`
          : "";

      const opModeHtml =
        Array.isArray(extra.operating_modes) && extra.operating_modes.length > 1 && extra.entities && extra.entities.operating_mode
          ? `<div class="detail-pill-row">
              ${extra.operating_modes
                .map(
                  (om) =>
                    `<button type="button" class="detail-pill ${extra.operating_mode === om ? "active" : ""}" data-ctrl-action="climate_operating_mode" data-ctrl-mode="${escapeHtml(om)}">${escapeHtml(opModeMap[om] || om)}</button>`
                )
                .join("")}
            </div>`
          : "";

      const trvQuickPresetsHtml = isBluTrv
        ? (() => {
            const trvPresets = [
              { ico: "❄️", label: "Frost", temp: 8 },
              { ico: "🌙", label: "Nacht", temp: 16 },
              { ico: "🍃", label: "Eco", temp: 18 },
              { ico: "🏠", label: "Komfort", temp: 21 },
              { ico: "🔥", label: "Warm", temp: 23 },
            ];
            return `
              <div class="trv-preset-row" aria-label="Temperatur-Schnellwahl">
                ${trvPresets
                  .map((p) => {
                    const isAct = Math.abs(targetT - p.temp) < 0.05;
                    return `<button type="button" class="detail-pill trv-preset-btn ${isAct ? "active" : ""}" data-ctrl-action="climate_temperature" data-ctrl-temp="${p.temp}" title="${p.label} (${p.temp} °C)"><span>${p.ico}</span><span>${p.temp}°</span></button>`;
                  })
                  .join("")}
              </div>
            `;
          })()
        : "";

      sections.push(`
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">${isHeatPumpCurve ? "Heizkurve (Soll)" : "Soll-Temperatur"}</span>
            <span class="detail-section-val">${escapeHtml(headStatus)}</span>
          </div>
          <div class="temp-stepper">
            <button type="button" class="temp-step-btn" data-ctrl-action="climate_temperature" data-ctrl-temp="${nextDown}" aria-label="Temperatur senken">−</button>
            <div class="temp-step-center">
              <div class="temp-step-target">${targetDisplay} °C</div>
              <div class="temp-step-current">${escapeHtml(subTempText)}</div>
            </div>
            <button type="button" class="temp-step-btn" data-ctrl-action="climate_temperature" data-ctrl-temp="${nextUp}" aria-label="Temperatur erhöhen">+</button>
          </div>
          ${trvQuickPresetsHtml}
          ${
            Array.isArray(extra.hvac_modes) && extra.hvac_modes.length > 1
              ? `<div class="detail-pill-row">
                  ${extra.hvac_modes
                    .map(
                      (m) =>
                        `<button type="button" class="detail-pill ${extra.hvac_mode === m ? "active" : ""}" data-ctrl-action="climate_mode" data-ctrl-hvac="${escapeHtml(m)}">${escapeHtml(m === "auto" ? "Automatik" : m === "heat" ? "Heizen" : m === "off" ? "Aus" : m)}</button>`
                    )
                    .join("")}
                </div>`
              : ""
          }
          ${presetButtonsHtml}
          ${opModeHtml}
        </div>
      `);
      if (isVitocal) {
        sections.push(renderDetailConsumerMixSection("vitocal"));
      }

      // 4.2b Shelly BLU TRV Boost, Verknüpfte Sensoren/Automatik & Geräteeinstellungen
      if (isBluTrv) {
        const boostOn = Boolean(extra.boost_active);
        let boostSub = "Öffnet das Ventil für schnelles Aufheizen auf 100 %";
        if (boostOn) {
          const endsAt = typeof extra.boost_ends_at === "number" ? extra.boost_ends_at : null;
          const remMin = endsAt ? Math.max(1, Math.ceil((endsAt - Date.now() / 1000) / 60)) : null;
          boostSub = remMin ? `Läuft · noch ca. ${remMin} Min. (Ventil 100 %)` : "Aktiv · Ventil auf 100 % geöffnet";
        }
        const valveBarPct = typeof extra.valve_pct === "number" ? Math.max(0, Math.min(100, extra.valve_pct)) : 0;

        sections.push(`
          <div class="detail-section">
            <div class="detail-section-head">
              <span class="detail-section-title">🚀 Boost &amp; Ventilöffnung</span>
              <span class="detail-section-val">${boostOn ? "Aktiv" : `${valveBarPct} %`}</span>
            </div>
            <div class="ink-track" style="margin-bottom:8px">
              <div class="ink-fill" style="width:${valveBarPct}%;background:${boostOn ? "#f97316" : valveBarPct > 0 ? "#fb923c" : "#475569"}"></div>
            </div>
            <p class="detail-pc-hint" style="margin:0 0 8px">${escapeHtml(boostSub)}</p>
            ${
              boostOn
                ? `<button type="button" class="detail-pill active trv-boost-stop-btn" style="width:100%" data-ctrl-action="climate_boost_stop">⏹ Boost sofort stoppen</button>`
                : `<div class="detail-pill-row">
                    <button type="button" class="detail-pill" data-ctrl-action="climate_boost" data-ctrl-timer="900">🚀 15 Min</button>
                    <button type="button" class="detail-pill" data-ctrl-action="climate_boost" data-ctrl-timer="1800">🚀 30 Min</button>
                    <button type="button" class="detail-pill" data-ctrl-action="climate_boost" data-ctrl-timer="3600">🚀 60 Min</button>
                  </div>`
            }
          </div>
        `);

        const linkedSensors = Array.isArray(extra.linked_sensors) ? extra.linked_sensors : [];
        const linkedAutos = Array.isArray(extra.linked_automations) ? extra.linked_automations : [];
        if (linkedSensors.length > 0 || linkedAutos.length > 0) {
          const sensorsRowsHtml = linkedSensors
            .map((s) => {
              const vals = [];
              if (typeof s.temp_c === "number") {
                vals.push(`${s.temp_c.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C`);
              }
              if (typeof s.humidity_pct === "number") vals.push(`${s.humidity_pct} %`);
              if (s.window_open === true) vals.push("🪟 Offen");
              else if (s.window_open === false) vals.push("🪟 Geschlossen");
              if (typeof s.lux === "number") vals.push(`${s.lux} lx`);
              const ico = s.window_open !== null && s.window_open !== undefined ? "🪟" : "🌡️";
              const battHtml =
                typeof s.battery_pct === "number"
                  ? `<span class="blu-batt-pill ${s.low_battery ? "is-low" : ""}">${s.low_battery ? "⚠️ " : "🔋 "}${s.battery_pct} %</span>`
                  : "";
              return `
                <div class="blu-sensor-row ${s.window_open === true || s.low_battery ? "is-warn" : ""}">
                  <div class="blu-sensor-main">
                    <div class="blu-sensor-name">${ico} ${escapeHtml(s.name || "Sensor")}</div>
                    <div class="blu-sensor-meta">${escapeHtml(vals.join(" · ") || "Verbunden")}</div>
                  </div>
                  ${battHtml}
                </div>
              `;
            })
            .join("");

          const autoRowsHtml = linkedAutos
            .map(
              (a) => `
                <div class="detail-switch-row">
                  <div class="detail-switch-info">
                    <span class="detail-switch-title">🤖 ${escapeHtml(a.name || a.entity_id)}</span>
                    <span class="detail-switch-sub">Home-Assistant-Automatik</span>
                  </div>
                  <button type="button" class="detail-pill ${a.enabled ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="climate_linked_automation" data-ctrl-entity="${escapeHtml(a.entity_id)}" data-ctrl-on="${!a.enabled}">${a.enabled ? "Aktiv" : "Aus"}</button>
                </div>
              `
            )
            .join("");

          sections.push(`
            <div class="detail-section">
              <div class="detail-section-head">
                <span class="detail-section-title">🔗 Verknüpfte Sensoren &amp; Automatik</span>
              </div>
              ${sensorsRowsHtml ? `<div class="blu-sensor-list" style="margin-bottom:${autoRowsHtml ? "10px" : "0"}">${sensorsRowsHtml}</div>` : ""}
              ${autoRowsHtml}
            </div>
          `);
        }

        // Collapsible local TRV device settings & diagnostics
        const flags = (extra.trv_flags && typeof extra.trv_flags === "object") ? extra.trv_flags : {};
        const childLock = Boolean(extra.child_lock);
        const displayFlip = Boolean(extra.display_flip);
        const silentMode = Boolean(flags.silent_mode);
        const powerSave = flags.power_save !== undefined ? Boolean(flags.power_save) : true;
        const anticlog = Boolean(flags.anticlog);
        const autoCal = Boolean(flags.auto_calibrate);
        const trvErrors = Array.isArray(extra.trv_errors) ? [...extra.trv_errors] : [];
        if (extra.calibration_problem && !trvErrors.includes("not_calibrated")) {
          trvErrors.push("not_calibrated");
        }
        const errLabels = {
          not_calibrated: "Nicht kalibriert",
          not_mounted: "Gehäuse / Montage prüfen",
          battery_low: "Batterie schwach",
          ext_temp_missing: "Externer Temp.-Sensor fehlt",
        };
        const diagHtml =
          trvErrors.length === 0
            ? `<div class="trv-diag-ok">✅ Diagnose: Alles in Ordnung${extra.fw_ver ? ` · FW ${escapeHtml(extra.fw_ver)}` : ""}</div>`
            : `<div class="trv-diag-warn">⚠️ Hinweise: ${escapeHtml(trvErrors.map((e) => errLabels[e] || e).join(" · "))}</div>`;

        sections.push(`
          <div class="detail-section">
            <details class="detail-collapsible">
              <summary class="detail-collapsible-summary">⚙️ Geräteeinstellungen &amp; Kalibrierung (Lokal RPC)</summary>
              <div class="detail-collapsible-body">
                <div class="detail-switch-row">
                  <div class="detail-switch-info">
                    <span class="detail-switch-title">🔒 Tastensperre (Kindersicherung)</span>
                    <span class="detail-switch-sub">Sperrt das Drehrad direkt am Heizkörper</span>
                  </div>
                  <button type="button" class="detail-pill ${childLock ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="climate_trv_ui" data-ctrl-mode="child_lock" data-ctrl-on="${!childLock}">${childLock ? "Gesperrt" : "Frei"}</button>
                </div>
                <div class="detail-switch-row">
                  <div class="detail-switch-info">
                    <span class="detail-switch-title">🔇 Leisemodus</span>
                    <span class="detail-switch-sub">Sanftere, besonders leise Motorfahrten</span>
                  </div>
                  <button type="button" class="detail-pill ${silentMode ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="climate_trv_flag" data-ctrl-mode="silent_mode" data-ctrl-on="${!silentMode}">${silentMode ? "An" : "Aus"}</button>
                </div>
                <div class="detail-switch-row">
                  <div class="detail-switch-info">
                    <span class="detail-switch-title">⚡ Energiesparmodus</span>
                    <span class="detail-switch-sub">Weniger Motorbewegungen für längere Batterielaufzeit</span>
                  </div>
                  <button type="button" class="detail-pill ${powerSave ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="climate_trv_flag" data-ctrl-mode="power_save" data-ctrl-on="${!powerSave}">${powerSave ? "An" : "Aus"}</button>
                </div>
                <div class="detail-switch-row">
                  <div class="detail-switch-info">
                    <span class="detail-switch-title">🔄 Verkalkungsschutz</span>
                    <span class="detail-switch-sub">Bewegt das Ventil regelmäßig gegen Festsetzen</span>
                  </div>
                  <button type="button" class="detail-pill ${anticlog ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="climate_trv_flag" data-ctrl-mode="anticlog" data-ctrl-on="${!anticlog}">${anticlog ? "An" : "Aus"}</button>
                </div>
                <div class="detail-switch-row">
                  <div class="detail-switch-info">
                    <span class="detail-switch-title">🎯 Auto-Kalibrierung</span>
                    <span class="detail-switch-sub">Automatische Korrektur der Ventil-Endpunkte</span>
                  </div>
                  <button type="button" class="detail-pill ${autoCal ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="climate_trv_flag" data-ctrl-mode="auto_calibrate" data-ctrl-on="${!autoCal}">${autoCal ? "An" : "Aus"}</button>
                </div>
                <div class="detail-switch-row">
                  <div class="detail-switch-info">
                    <span class="detail-switch-title">📺 Display drehen (180°)</span>
                    <span class="detail-switch-sub">Anzeige je nach Montage-Richtung kippen</span>
                  </div>
                  <button type="button" class="detail-pill ${displayFlip ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="climate_trv_ui" data-ctrl-mode="display_flip" data-ctrl-on="${!displayFlip}">${displayFlip ? "Gedreht" : "Normal"}</button>
                </div>
                <div style="margin-top:10px">
                  <button type="button" class="detail-pill" style="width:100%" data-ctrl-action="climate_calibrate">🔧 Ventil jetzt kalibrieren (ca. 10 Sek.)</button>
                </div>
                ${diagHtml}
              </div>
            </details>
          </div>
        `);
      }

      // 4.3 Vitocal 3 Soll-Stufen (Komfort / Normal / Reduziert) + Heizkurven-Feintuning
      const hasLevels =
        extra.entities &&
        (extra.entities.temp_comfort || extra.entities.temp_normal || extra.entities.temp_reduced);
      if (hasLevels) {
        const levelRows = [
          { key: "comfort", label: "Komfort-Temperatur", sub: "Tag / Anwesend", val: extra.temp_comfort },
          { key: "normal", label: "Normal-Temperatur", sub: "Standardbetrieb", val: extra.temp_normal },
          { key: "reduced", label: "Reduziert-Temperatur", sub: "Nacht / Absenkung", val: extra.temp_reduced },
        ]
          .filter((lvl) => typeof lvl.val === "number" && extra.entities[`temp_${lvl.key}`])
          .map(
            (lvl) => `
              <div class="detail-switch-row">
                <div class="detail-switch-info">
                  <span class="detail-switch-title">${escapeHtml(lvl.label)}</span>
                  <span class="detail-switch-sub">${escapeHtml(lvl.sub)}</span>
                </div>
                <div class="detail-mini-stepper">
                  <button type="button" class="detail-mini-btn" data-ctrl-action="climate_level_temp" data-ctrl-mode="${lvl.key}" data-ctrl-temp="${Math.max(10, lvl.val - 1)}" aria-label="${escapeHtml(lvl.label)} senken">−</button>
                  <span class="detail-mini-val">${lvl.val} °C</span>
                  <button type="button" class="detail-mini-btn" data-ctrl-action="climate_level_temp" data-ctrl-mode="${lvl.key}" data-ctrl-temp="${Math.min(30, lvl.val + 1)}" aria-label="${escapeHtml(lvl.label)} erhöhen">+</button>
                </div>
              </div>
            `
          )
          .join("");

        const hasCurve =
          (typeof extra.curve_slope === "number" && extra.entities.curve_slope) ||
          (typeof extra.curve_shift === "number" && extra.entities.curve_shift);
        const curveHtml = hasCurve
          ? `<details class="detail-collapsible">
              <summary class="detail-collapsible-summary">⚙ Heizkurven-Feintuning (Steigung &amp; Niveau)</summary>
              <div class="detail-collapsible-body">
                ${
                  typeof extra.curve_slope === "number" && extra.entities.curve_slope
                    ? `<div class="detail-switch-row">
                        <div class="detail-switch-info">
                          <span class="detail-switch-title">Steigung</span>
                          <span class="detail-switch-sub">Neigung der Heizkurve (0,2–3,5)</span>
                        </div>
                        <div class="detail-mini-stepper">
                          <button type="button" class="detail-mini-btn" data-ctrl-action="climate_curve_slope" data-ctrl-value="${Math.max(0.2, Math.round((extra.curve_slope - 0.1) * 10) / 10)}" aria-label="Steigung senken">−</button>
                          <span class="detail-mini-val">${extra.curve_slope.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}</span>
                          <button type="button" class="detail-mini-btn" data-ctrl-action="climate_curve_slope" data-ctrl-value="${Math.min(3.5, Math.round((extra.curve_slope + 0.1) * 10) / 10)}" aria-label="Steigung erhöhen">+</button>
                        </div>
                      </div>`
                    : ""
                }
                ${
                  typeof extra.curve_shift === "number" && extra.entities.curve_shift
                    ? `<div class="detail-switch-row">
                        <div class="detail-switch-info">
                          <span class="detail-switch-title">Verschiebung (Niveau)</span>
                          <span class="detail-switch-sub">Parallelverschiebung in Kelvin</span>
                        </div>
                        <div class="detail-mini-stepper">
                          <button type="button" class="detail-mini-btn" data-ctrl-action="climate_curve_shift" data-ctrl-value="${Math.max(-13, extra.curve_shift - 1)}" aria-label="Niveau senken">−</button>
                          <span class="detail-mini-val">${extra.curve_shift > 0 ? `+${extra.curve_shift}` : extra.curve_shift} K</span>
                          <button type="button" class="detail-mini-btn" data-ctrl-action="climate_curve_shift" data-ctrl-value="${Math.min(40, extra.curve_shift + 1)}" aria-label="Niveau erhöhen">+</button>
                        </div>
                      </div>`
                    : ""
                }
              </div>
            </details>`
          : "";

        sections.push(`
          <div class="detail-section">
            <div class="detail-section-head">
              <span class="detail-section-title">Soll-Stufen &amp; Heizkurve</span>
            </div>
            ${levelRows}
            ${curveHtml}
          </div>
        `);
      }

      // 4.4 Viessmann Warmwasser (Stepper + Betriebsart + Boost Start/Stopp)
      if (hasCapability(device, "water_heater")) {
        const wwTarget = typeof extra.ww_target_temp === "number" ? extra.ww_target_temp : 48;
        const wwCur = typeof extra.ww_current_temp === "number" ? extra.ww_current_temp : null;
        const wwModeLabels = {
          efficient: "Effizient",
          efficient_with_min_comfort: "Komfort",
          off: "Aus",
        };
        const wwModesHtml =
          Array.isArray(extra.ww_modes) && extra.ww_modes.length > 0 && extra.entities && extra.entities.ww_mode
            ? `<div class="detail-pill-row">
                ${extra.ww_modes
                  .map(
                    (wm) =>
                      `<button type="button" class="detail-pill ${extra.ww_mode === wm ? "active" : ""}" data-ctrl-action="water_heater_mode" data-ctrl-mode="${escapeHtml(wm)}">${escapeHtml(wwModeLabels[wm] || wm)}</button>`
                  )
                  .join("")}
              </div>`
            : "";

        const wwBoostActive = Boolean(extra.ww_boost_active);
        let wwBoostBtnHtml = "";
        if (wwBoostActive && extra.entities && extra.entities.ww_boost_stop) {
          wwBoostBtnHtml = `<button type="button" class="detail-pill danger" data-ctrl-action="water_heater_boost_stop">⏹ Warmwasser-Boost abbrechen</button>`;
        } else if (extra.entities && extra.entities.ww_boost) {
          wwBoostBtnHtml = `<button type="button" class="detail-pill success" data-ctrl-action="water_heater_boost">🔥 Einmalige Warmwasser-Aufladung (Boost)</button>`;
        }

        sections.push(`
          <div class="detail-section ${wwBoostActive ? "fronius-cal-box is-cal-active" : ""}">
            <div class="detail-section-head">
              <span class="detail-section-title">Warmwasser</span>
              <span class="detail-section-val">${wwBoostActive ? "🔥 Boost aktiv · " : ""}${wwCur !== null ? `Ist: ${wwCur.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C` : ""}</span>
            </div>
            <div class="temp-stepper">
              <button type="button" class="temp-step-btn" data-ctrl-action="water_heater_temperature" data-ctrl-ww="${Math.max(30, wwTarget - 1)}" aria-label="Warmwasser kälter">−</button>
              <div class="temp-step-center">
                <div class="temp-step-target">${wwTarget.toLocaleString("de-DE", { maximumFractionDigits: 0 })} °C</div>
                <div class="temp-step-current">Warmwasser-Ziel</div>
              </div>
              <button type="button" class="temp-step-btn" data-ctrl-action="water_heater_temperature" data-ctrl-ww="${Math.min(60, wwTarget + 1)}" aria-label="Warmwasser wärmer">+</button>
            </div>
            ${wwModesHtml}
            ${wwBoostBtnHtml}
          </div>
        `);
      }

      // 4.5 Anlagen-Diagnose & Energie-KPIs
      const climateKpis = [];
      if (typeof extra.outdoor_temp === "number") {
        climateKpis.push({ label: "Außentemperatur", val: `${extra.outdoor_temp.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C` });
      }
      if (typeof extra.flow_temp === "number") {
        climateKpis.push({ label: "Vorlauftemperatur", val: `${extra.flow_temp.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C` });
      }
      if (typeof extra.return_temp === "number") {
        climateKpis.push({ label: "Rücklauftemperatur", val: `${extra.return_temp.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C` });
      }
      if (typeof extra.buffer_temp === "number") {
        climateKpis.push({ label: "Pufferspeicher", val: `${extra.buffer_temp.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C` });
      }
      if (typeof extra.elec_heat_day_kwh === "number" || typeof extra.elec_ww_day_kwh === "number") {
        const eh = typeof extra.elec_heat_day_kwh === "number" ? extra.elec_heat_day_kwh.toLocaleString("de-DE", { maximumFractionDigits: 1 }) : "–";
        const ew = typeof extra.elec_ww_day_kwh === "number" ? extra.elec_ww_day_kwh.toLocaleString("de-DE", { maximumFractionDigits: 1 }) : "–";
        climateKpis.push({ label: "Strom heute (H / WW)", val: `${eh} / ${ew} kWh` });
      }
      if (typeof extra.heat_heating_day_kwh === "number" || typeof extra.heat_ww_day_kwh === "number") {
        const hh = typeof extra.heat_heating_day_kwh === "number" ? extra.heat_heating_day_kwh.toLocaleString("de-DE", { maximumFractionDigits: 1 }) : "–";
        const hw = typeof extra.heat_ww_day_kwh === "number" ? extra.heat_ww_day_kwh.toLocaleString("de-DE", { maximumFractionDigits: 1 }) : "–";
        climateKpis.push({ label: "Wärme heute (H / WW)", val: `${hh} / ${hw} kWh` });
      }
      if (typeof extra.compressor_hours === "number") {
        const stStr = typeof extra.compressor_starts === "number" ? ` · ${extra.compressor_starts.toLocaleString("de-DE")} Starts` : "";
        climateKpis.push({ label: "Kompressor", val: `${extra.compressor_hours.toLocaleString("de-DE")} h${stStr}` });
      }
      if (typeof extra.rod_hours === "number") {
        const rsStr = typeof extra.rod_starts === "number" ? ` · ${extra.rod_starts.toLocaleString("de-DE")} Starts` : "";
        climateKpis.push({ label: "Heizstab", val: `${extra.rod_hours.toLocaleString("de-DE")} h${rsStr}` });
      }
      if (typeof extra.valve_pct === "number") {
        climateKpis.push({ label: "Ventilöffnung", val: `${extra.valve_pct} %` });
      }
      if (typeof extra.battery_pct === "number") {
        climateKpis.push({ label: "Batterie", val: `${extra.battery_pct} %` });
      }
      if (climateKpis.length) {
        sections.push(`
          <div class="detail-kpi-grid">
            ${climateKpis.map((k) => `<div class="detail-kpi"><span class="detail-kpi-label">${escapeHtml(k.label)}</span><span class="detail-kpi-val">${escapeHtml(k.val)}</span></div>`).join("")}
          </div>
        `);
      }

      // 4.6 ViCare Monats-, Jahres- & Wintervergleich (dauerhaft archiviert)
      if (isVitocal) {
        sections.push(`
          <div class="ep-quick-link-row">
            <button type="button" class="detail-pill active" data-open-energy-portal="vitocal" style="width:100%">🔥 ViCare / Vitocal Vollansicht (Kältekreis, COP &amp; Historie) öffnen ↗</button>
          </div>
        `);
      }
      const vh = extra.vitocal_history;
      if (isVitocal && vh && ((Array.isArray(vh.months) && vh.months.length) || (Array.isArray(vh.years) && vh.years.length))) {
        const fmtKwh = (v, dec = 0) =>
          typeof v === "number"
            ? `${v.toLocaleString("de-DE", { minimumFractionDigits: dec, maximumFractionDigits: dec })} kWh`
            : "–";
        const fmtCop = (v) =>
          typeof v === "number"
            ? v.toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })
            : "–";
        const wc = vh.winter_comparison || {};
        const nowDate = new Date();
        const winStartYear = nowDate.getMonth() >= 11 ? nowDate.getFullYear() : nowDate.getFullYear() - 1;
        const fmtSeason = (y) => `${String(y % 100).padStart(2, "0")}/${String((y + 1) % 100).padStart(2, "0")}`;
        const prevSeason = wc.prev_season || fmtSeason(winStartYear - 1);
        const currSeason = wc.curr_season || fmtSeason(winStartYear);
        const wRows = Array.isArray(wc.rows) ? wc.rows : [];
        const maxWinterKwh = Math.max(
          1,
          ...wRows.flatMap((r) => [r.prev_elec || 0, r.curr_elec || 0])
        );

        let tabContentHtml = "";
        if (vitocalHistoryTab === "winter") {
          const rowsHtml = wRows
            .map((r) => {
              const pPct = typeof r.prev_elec === "number" ? Math.round((r.prev_elec / maxWinterKwh) * 100) : 0;
              const cPct = typeof r.curr_elec === "number" ? Math.round((r.curr_elec / maxWinterKwh) * 100) : 0;
              let badgeHtml = `<span class="vh-badge muted">offen</span>`;
              if (r.is_partial) {
                badgeHtml = `<span class="vh-badge live">laufend</span>`;
              } else if (typeof r.delta_pct === "number") {
                const sign = r.delta_pct > 0 ? "+" : "";
                const cls = r.delta_pct <= 0 ? "good" : "warn";
                badgeHtml = `<span class="vh-badge ${cls}">${sign}${r.delta_pct.toLocaleString("de-DE", { maximumFractionDigits: 1 })} %</span>`;
              }
              const copNote =
                typeof r.curr_cop === "number"
                  ? `<span class="vh-cop-pill">COP ${fmtCop(r.curr_cop)}</span>`
                  : "";
              return `
                <div class="vh-winter-row">
                  <div class="vh-winter-head">
                    <span class="vh-month-name">${escapeHtml(r.month)}</span>
                    <div class="vh-winter-badges">${copNote}${badgeHtml}</div>
                  </div>
                  <div class="vh-dual-bars">
                    <div class="vh-bar-line">
                      <span class="vh-bar-lbl">${escapeHtml(prevSeason)}</span>
                      <div class="vh-bar-track"><div class="vh-bar-fill prev" style="width:${pPct}%"></div></div>
                      <span class="vh-bar-val">${fmtKwh(r.prev_elec, 0)}</span>
                    </div>
                    <div class="vh-bar-line">
                      <span class="vh-bar-lbl">${escapeHtml(currSeason)}</span>
                      <div class="vh-bar-track"><div class="vh-bar-fill curr" style="width:${cPct}%"></div></div>
                      <span class="vh-bar-val">${fmtKwh(r.curr_elec, 0)}</span>
                    </div>
                  </div>
                </div>
              `;
            })
            .join("");

          const compSummary =
            typeof wc.comparable_delta_pct === "number"
              ? ` · Vergleichbar (${wc.comparable_months} Mon.): <strong>${wc.comparable_delta_pct > 0 ? "+" : ""}${wc.comparable_delta_pct.toLocaleString("de-DE", { maximumFractionDigits: 1 })} %</strong>`
              : "";
          tabContentHtml = `
            <div class="vh-winter-list">${rowsHtml}</div>
            <div class="vh-summary-strip">
              <span><strong>${escapeHtml(prevSeason)}:</strong> ${fmtKwh(wc.prev_total_kwh, 0)}</span>
              <span><strong>${escapeHtml(currSeason)}:</strong> ${fmtKwh(wc.curr_total_kwh, 0)}${compSummary}</span>
            </div>
          `;
        } else if (vitocalHistoryTab === "years") {
          const yearsArr = Array.isArray(vh.years) ? vh.years : [];
          tabContentHtml = `
            <div class="vh-years-grid">
              ${yearsArr
                .map((y) => {
                  const jazCls =
                    typeof y.jaz === "number" ? (y.jaz >= 3.5 ? "good" : y.jaz >= 3.0 ? "ok" : "warn") : "muted";
                  return `
                    <div class="vh-year-card">
                      <div class="vh-year-head">
                        <span class="vh-year-title">${y.year}</span>
                        <span class="vh-badge ${jazCls}">JAZ ${fmtCop(y.jaz)}</span>
                      </div>
                      <div class="vh-year-stats">
                        <div><span>Strom gesamt</span><strong>${fmtKwh(y.elec_total, 0)}</strong></div>
                        <div><span>Heizung / WW</span><strong>${fmtKwh(y.elec_heating, 0)} / ${fmtKwh(y.elec_dhw, 0)}</strong></div>
                        <div><span>Wärme erzeugt</span><strong>${fmtKwh(y.heat_total, 0)}</strong></div>
                        <div><span>Heizstab</span><strong>${fmtKwh(y.rod_total, 1)}</strong></div>
                      </div>
                    </div>
                  `;
                })
                .join("")}
            </div>
          `;
        } else {
          const monthsArr = Array.isArray(vh.months) ? vh.months : [];
          const maxMonthKwh = Math.max(1, ...monthsArr.map((m) => m.elec_total || 0));
          tabContentHtml = `
            <div class="vh-months-list">
              ${monthsArr
                .map((m) => {
                  const eh = typeof m.elec_heating === "number" ? m.elec_heating : 0;
                  const ed = typeof m.elec_dhw === "number" ? m.elec_dhw : 0;
                  const tot = typeof m.elec_total === "number" ? m.elec_total : eh + ed;
                  const hPct = Math.round((eh / maxMonthKwh) * 100);
                  const dPct = Math.round((ed / maxMonthKwh) * 100);
                  const copHtml =
                    typeof m.cop === "number"
                      ? `<span class="vh-cop-pill">COP ${fmtCop(m.cop)}</span>`
                      : "";
                  return `
                    <div class="vh-month-row">
                      <span class="vh-m-lbl">${escapeHtml(m.short_label || m.ym)}</span>
                      <div class="vh-bar-track stacked" title="Heizung ${fmtKwh(eh, 1)} · WW ${fmtKwh(ed, 1)}">
                        <div class="vh-bar-fill heat" style="width:${hPct}%"></div>
                        <div class="vh-bar-fill dhw" style="width:${dPct}%"></div>
                      </div>
                      <span class="vh-m-val">${fmtKwh(tot, 0)}</span>
                      ${copHtml}
                    </div>
                  `;
                })
                .join("")}
            </div>
            <div class="vh-legend">
              <span><i class="vh-dot heat"></i>Heizung</span>
              <span><i class="vh-dot dhw"></i>Warmwasser</span>
            </div>
          `;
        }

        const updatedLabel = vh.updated_at
          ? new Date(vh.updated_at).toLocaleString("de-DE", {
              day: "2-digit",
              month: "2-digit",
              hour: "2-digit",
              minute: "2-digit",
            })
          : "–";

        sections.push(`
          <div class="detail-section">
            <details class="detail-collapsible vitocal-history-details" ${vitocalHistoryOpen ? "open" : ""}>
              <summary class="detail-collapsible-summary">
                📊 Monats- &amp; Wintervergleich (ViCare · ${vh.month_count || 0} Mon.)
              </summary>
              <div class="detail-collapsible-body vh-body">
                <div class="detail-pill-row vh-tabs">
                  <button type="button" class="detail-pill ${vitocalHistoryTab === "winter" ? "active" : ""}" data-vh-tab="winter">❄️ Winter ${escapeHtml(prevSeason)} / ${escapeHtml(currSeason)}</button>
                  <button type="button" class="detail-pill ${vitocalHistoryTab === "years" ? "active" : ""}" data-vh-tab="years">📅 Jahre</button>
                  <button type="button" class="detail-pill ${vitocalHistoryTab === "months" ? "active" : ""}" data-vh-tab="months">📈 Monate</button>
                </div>
                ${tabContentHtml}
                <div class="vh-footer">
                  <span class="vh-updated">Archiv-Stand: ${escapeHtml(updatedLabel)}</span>
                  <button type="button" class="detail-pill vh-sync-btn" data-ctrl-action="vitocal_history_sync">🔄 Aktualisieren</button>
                </div>
              </div>
            </details>
          </div>
        `);
      }
    }

    // 5) Bluetti Powerstation Sheet
    if (device.type === "ha_powerstation") {
      const soc = typeof extra.soc_pct === "number" ? extra.soc_pct : 0;
      const socColor = soc >= 50 ? "#22c55e" : soc >= 20 ? "#f59e0b" : "#ef4444";
      const acSafety = device.ac_safety_mode || device.safety_mode || "normal";
      const dcSafety = device.dc_safety_mode || device.safety_mode || "normal";
      const renderSafetyTag = (mode) =>
        mode === "readonly"
          ? `<span class="detail-safety-tag readonly" title="Nur Messen (gesperrt)">🔒 Messen</span>`
          : mode === "confirm"
            ? `<span class="detail-safety-tag confirm" title="Mit Sicherheitsabfrage">🛡️ Bestätigen</span>`
            : "";
      const acBtnLabel = `${acSafety === "readonly" ? "🔒 " : ""}${extra.ac_on ? "An" : "Aus"}`;
      const dcBtnLabel = `${dcSafety === "readonly" ? "🔒 " : ""}${extra.dc_on ? "An" : "Aus"}`;
      const editSafetyBtnHtml = !state.familyMode
        ? `<button type="button" class="detail-edit-safety-link" data-open-edit-safety="1" title="Schaltschutz für AC und DC einstellen">⚙️ Schaltschutz</button>`
        : "";
      sections.push(`
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">Akkustand (SoC)</span>
            <span class="detail-section-val">${soc} %</span>
          </div>
          <div class="ink-track">
            <div class="ink-fill" style="width:${Math.max(0, Math.min(100, soc))}%;background:${socColor}"></div>
          </div>
          <div class="detail-kpi-grid">
            <div class="detail-kpi"><span class="detail-kpi-label">AC-Ausgang</span><span class="detail-kpi-val">${formatPower(extra.ac_power_w ?? 0)}</span></div>
            <div class="detail-kpi"><span class="detail-kpi-label">DC-Ausgang</span><span class="detail-kpi-val">${formatPower(extra.dc_power_w ?? 0)}</span></div>
            <div class="detail-kpi"><span class="detail-kpi-label">PV / Netz Eingang</span><span class="detail-kpi-val">${formatPower((extra.pv_in_w ?? 0) + (extra.grid_in_w ?? 0))}</span></div>
            <div class="detail-kpi"><span class="detail-kpi-label">Restlaufzeit</span><span class="detail-kpi-val">${formatMinutesDe(extra.remaining_min)}</span></div>
          </div>
        </div>
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">Ausgänge schalten</span>
            ${editSafetyBtnHtml}
          </div>
          <div class="detail-switch-row">
            <div class="detail-switch-info">
              <span class="detail-switch-title">AC-Steckdosen (230 V)${renderSafetyTag(acSafety)}</span>
              <span class="detail-switch-sub">Aktuell ${formatPower(extra.ac_power_w ?? 0)}</span>
            </div>
            <button type="button" class="detail-pill ${extra.ac_on ? "active" : ""} ${acSafety === "readonly" ? "is-locked" : ""}" style="flex:0 0 auto" data-ctrl-action="powerstation_ac" data-ctrl-on="${!extra.ac_on}">${acBtnLabel}</button>
          </div>
          <div class="detail-switch-row">
            <div class="detail-switch-info">
              <span class="detail-switch-title">DC-Ausgänge (12 V / USB)${renderSafetyTag(dcSafety)}</span>
              <span class="detail-switch-sub">Aktuell ${formatPower(extra.dc_power_w ?? 0)}</span>
            </div>
            <button type="button" class="detail-pill ${extra.dc_on ? "active" : ""} ${dcSafety === "readonly" ? "is-locked" : ""}" style="flex:0 0 auto" data-ctrl-action="powerstation_dc" data-ctrl-on="${!extra.dc_on}">${dcBtnLabel}</button>
          </div>
          ${
            Array.isArray(extra.working_modes) && extra.working_modes.length
              ? `<div class="detail-section-title" style="margin-top:4px">USV-Modus</div>
                 <div class="detail-pill-row">
                   ${extra.working_modes
                     .map(
                       (m) =>
                         `<button type="button" class="detail-pill ${extra.working_mode === m ? "active" : ""}" data-ctrl-action="powerstation_mode" data-ctrl-mode="${escapeHtml(m)}">${escapeHtml(m)}</button>`
                     )
                     .join("")}
                 </div>`
              : ""
          }
        </div>
      `);
    }

    // 5B) Wake-on-LAN Computer / Keller PC Sheet
    if (device.type === "ha_pc") {
      const pcOn = device.is_on === true;
      const pcStandby = !pcOn && extra.pc_state === "standby";
      const statusLabel = pcOn
        ? "🟢 Online · An"
        : pcStandby
          ? "🌙 Standby"
          : "Aus (Heruntergefahren)";
      const hasStandby = Boolean(extra.has_standby ?? hasCapability(device, "pc_standby"));
      const hasShutdown = Boolean(extra.has_shutdown ?? hasCapability(device, "pc_shutdown"));
      const pcSafety = device.safety_mode || "normal";
      const pcLocked = pcSafety === "readonly";
      const editSafetyBtnHtml = !state.familyMode
        ? `<button type="button" class="detail-edit-safety-link" data-open-edit-safety="1" title="Schaltschutz einstellen">⚙️ Schaltschutz</button>`
        : "";
      sections.push(`
        <div class="detail-kpi-grid">
          <div class="detail-kpi">
            <span class="detail-kpi-label">Status</span>
            <span class="detail-kpi-val">${statusLabel}</span>
          </div>
          <div class="detail-kpi">
            <span class="detail-kpi-label">Steuerung</span>
            <span class="detail-kpi-val">Wake-on-LAN</span>
          </div>
        </div>
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">PC-Steuerung</span>
            ${editSafetyBtnHtml}
          </div>
          <div class="detail-pill-row">
            <button type="button" class="detail-pill success ${pcLocked ? "is-locked" : ""}" data-ctrl-action="pc_wake">⚡ Aufwecken (WoL)</button>
            ${
              hasStandby
                ? `<button type="button" class="detail-pill ${pcLocked ? "is-locked" : ""}" data-ctrl-action="pc_standby">🌙 Standby</button>`
                : ""
            }
          </div>
          <div class="detail-pill-row" style="margin-top:8px">
            <button type="button" class="detail-pill danger ${pcLocked || !hasShutdown ? "is-locked" : ""}" data-ctrl-action="pc_shutdown" ${!hasShutdown ? 'data-pc-shutdown-missing="1"' : ""}><svg class="detail-pill-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2v10"/><path d="M18.36 6.64a9 9 0 1 1-12.73 0"/></svg><span>Herunterfahren</span></button>
          </div>
          ${
            !hasShutdown
              ? `<p class="detail-pc-hint">Hinweis: Für „Herunterfahren“ in Home Assistant einfach <code>rest_command.keller_pc_shutdown</code> oder <code>button.keller_pc_shutdown</code> anlegen – der Button wird dann automatisch aktiv.</p>`
              : ""
          }
        </div>
      `);
    }

    // 6) Epson Printer Ink Sheet
    if (hasCapability(device, "printer_ink")) {
      const inks = [
        { name: "Schwarz (Black)", val: extra.ink_black, col: "#475569" },
        { name: "Cyan", val: extra.ink_cyan, col: "#06b6d4" },
        { name: "Magenta", val: extra.ink_magenta, col: "#ec4899" },
        { name: "Gelb (Yellow)", val: extra.ink_yellow, col: "#eab308" },
      ].filter((x) => typeof x.val === "number");
      sections.push(`
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">Tintenstände</span>
            <span class="detail-section-val">${escapeHtml(extra.printer_status || "Bereit")}</span>
          </div>
          <div class="ink-bar-list">
            ${inks
              .map(
                (i) => `
                  <div class="ink-row">
                    <div class="ink-row-head"><span>${escapeHtml(i.name)}</span><span>${i.val} %</span></div>
                    <div class="ink-track"><div class="ink-fill" style="width:${Math.max(0, Math.min(100, i.val))}%;background:${i.col}"></div></div>
                  </div>
                `
              )
              .join("")}
          </div>
          ${
            typeof extra.total_pages === "number"
              ? `<div class="detail-kpi" style="margin-top:6px"><span class="detail-kpi-label">Gedruckte Seiten gesamt</span><span class="detail-kpi-val">${extra.total_pages.toLocaleString("de-DE")}</span></div>`
              : ""
          }
        </div>
      `);
    }

    // 7) FRITZ!Box Router Diagnosis, Wi-Fi + Guest QR, Maintenance & Call/Port Sheet
    if (hasCapability(device, "router_guest_wifi")) {
      const routerEntities = extra.entities || {};
      const fmtRate = (kbs) => {
        if (typeof kbs !== "number") return "–";
        if (kbs >= 1000) return `${(kbs / 1000).toLocaleString("de-DE", { maximumFractionDigits: 1 })} MB/s`;
        return `${Math.round(kbs)} kB/s`;
      };

      // 7.1 4-Node Internet & Router Health Grid
      const hasDiag =
        extra.wan_connected !== undefined ||
        typeof extra.down_kbs === "number" ||
        typeof extra.cpu_temp_c === "number" ||
        typeof extra.link_down_mbit === "number";

      if (hasDiag) {
        const wanOk = extra.wan_connected !== false;
        let uptimeText = wanOk ? "Internet aktiv" : "Keine Verbindung";
        if (extra.last_reboot) {
          const rbDate = new Date(String(extra.last_reboot));
          if (!Number.isNaN(rbDate.getTime())) {
            const diffMin = Math.max(0, Math.floor((Date.now() - rbDate.getTime()) / 60000));
            const days = Math.floor(diffMin / 1440);
            const hrs = Math.floor((diffMin % 1440) / 60);
            const mins = diffMin % 60;
            const durStr =
              days > 0
                ? `${days} T ${hrs} Std.`
                : hrs > 0
                  ? `${hrs} Std. ${mins} Min.`
                  : `${mins} Min.`;
            uptimeText = `Online: ${durStr}`;
          }
        }

        const linkVal =
          typeof extra.link_down_mbit === "number"
            ? `${extra.link_down_mbit.toLocaleString("de-DE", { maximumFractionDigits: 0 })} Mbit/s`
            : "–";
        const linkSub =
          typeof extra.link_up_mbit === "number"
            ? `↑ ${extra.link_up_mbit.toLocaleString("de-DE", { maximumFractionDigits: 1 })} Mbit/s Sync`
            : "Kabel-Leitung";

        const cpuT = typeof extra.cpu_temp_c === "number" ? extra.cpu_temp_c : null;
        const cpuCls =
          cpuT === null ? "" : cpuT >= 85 ? "is-import" : cpuT >= 70 ? "is-discharge" : "is-export";
        const gbSub =
          typeof extra.gb_received === "number" || typeof extra.gb_sent === "number"
            ? `↓ ${(extra.gb_received ?? 0).toLocaleString("de-DE", { maximumFractionDigits: 1 })} · ↑ ${(extra.gb_sent ?? 0).toLocaleString("de-DE", { maximumFractionDigits: 1 })} GB`
            : "CPU-Temperatur";

        sections.push(`
          <div class="fronius-flow-grid" aria-label="FRITZ!Box Live-Status">
            <div class="fronius-flow-node node-grid ${wanOk ? "is-export" : "is-import"}">
              <div class="fronius-flow-head"><span class="fronius-flow-ico">🌐</span><span>WAN-Status</span></div>
              <div class="fronius-flow-val">${wanOk ? "Verbunden" : "Getrennt"}</div>
              <div class="fronius-flow-dir">${escapeHtml(uptimeText)}</div>
            </div>
            <div class="fronius-flow-node node-load">
              <div class="fronius-flow-head"><span class="fronius-flow-ico">⇅</span><span>Live-Traffic</span></div>
              <div class="fronius-flow-val">↓ ${escapeHtml(fmtRate(extra.down_kbs))}</div>
              <div class="fronius-flow-dir">↑ ${escapeHtml(fmtRate(extra.up_kbs))}</div>
            </div>
            <div class="fronius-flow-node node-batt is-charge">
              <div class="fronius-flow-head"><span class="fronius-flow-ico">📡</span><span>Leitung</span></div>
              <div class="fronius-flow-val">${escapeHtml(linkVal)}</div>
              <div class="fronius-flow-dir">${escapeHtml(linkSub)}</div>
            </div>
            <div class="fronius-flow-node node-grid ${cpuCls}">
              <div class="fronius-flow-head"><span class="fronius-flow-ico">🌡</span><span>FRITZ!Box</span></div>
              <div class="fronius-flow-val">${cpuT !== null ? `${cpuT} °C` : "–"}</div>
              <div class="fronius-flow-dir">${escapeHtml(gbSub)}</div>
            </div>
          </div>
        `);
      }

      // 7.2 WLAN-Zentrale + Gast-WLAN QR-Code
      const guestOn = Boolean(extra.guest_wifi_on);
      const showQrBox = guestOn && Boolean(extra.guest_wifi_qr_available) && state.haConnected !== false;
      const qrSrc = `./api/devices/${encodeURIComponent(device.id)}/guest-wifi-qr?t=${Math.floor(Date.now() / 30000)}`;

      const qrHtml = showQrBox
        ? `<div class="router-qr-box">
            <div class="router-qr-frame">
              <img class="router-qr-img" src="${escapeHtml(qrSrc)}" alt="Gast-WLAN QR-Code" loading="lazy" onerror="this.closest('.router-qr-box').style.display='none'">
            </div>
            <div class="router-qr-caption">
              <strong>Gast-WLAN QR-Code</strong>
              <span>Einfach mit der Handykamera scannen zum Verbinden</span>
            </div>
          </div>`
        : "";

      const mainWifiRows = [];
      if (routerEntities.wifi_24) {
        const w24 = Boolean(extra.wifi_24_on);
        mainWifiRows.push(`
          <div class="detail-switch-row">
            <div class="detail-switch-info">
              <span class="detail-switch-title">Haupt-WLAN 2,4 GHz</span>
              <span class="detail-switch-sub">${w24 ? "Aktiv (Smart Home & Reichweite)" : "Ausgeschaltet"}</span>
            </div>
            <button type="button" class="detail-pill ${w24 ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="router_wifi_24" data-ctrl-on="${!w24}">
              ${w24 ? "An" : "Aus"}
            </button>
          </div>
        `);
      }
      if (routerEntities.wifi_5) {
        const w5 = Boolean(extra.wifi_5_on);
        mainWifiRows.push(`
          <div class="detail-switch-row">
            <div class="detail-switch-info">
              <span class="detail-switch-title">Haupt-WLAN 5 GHz</span>
              <span class="detail-switch-sub">${w5 ? "Aktiv (Highspeed-WLAN)" : "Ausgeschaltet"}</span>
            </div>
            <button type="button" class="detail-pill ${w5 ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="router_wifi_5" data-ctrl-on="${!w5}">
              ${w5 ? "An" : "Aus"}
            </button>
          </div>
        `);
      }

      sections.push(`
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">WLAN-Zentrale</span>
            ${guestOn ? `<span class="fronius-cal-status is-active">Gast-WLAN aktiv</span>` : ""}
          </div>
          <div class="detail-switch-row">
            <div class="detail-switch-info">
              <span class="detail-switch-title">FRITZ!Box Gast-WLAN</span>
              <span class="detail-switch-sub">${guestOn ? "Eingeschaltet – QR-Code bereit" : "Derzeit ausgeschaltet"}</span>
            </div>
            <button type="button" class="detail-pill ${guestOn ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="router_guest_wifi" data-ctrl-on="${!guestOn}">
              ${guestOn ? "An" : "Aus"}
            </button>
          </div>
          ${qrHtml}
          ${mainWifiRows.join("")}
        </div>
      `);

      // 7.2b Ausklappbare FRITZ!Box Mesh-Ansicht (mit Offline-Home-Gerätenamen)
      const meshData = extra.mesh && Array.isArray(extra.mesh.nodes) ? extra.mesh : null;
      if (meshData && meshData.nodes.length > 0) {
        const devById = new Map();
        const devByIp = new Map();
        const devByMac = new Map();
        for (const d of state.devices) {
          devById.set(d.id, d);
          const dip = String(d.ip || "").trim().split(":")[0];
          if (/^\d{1,3}(?:\.\d{1,3}){3}$/.test(dip)) {
            const prev = devByIp.get(dip);
            if (!prev || (!prev.visible && d.visible) || (prev.switch_id !== 0 && d.switch_id === 0)) {
              devByIp.set(dip, d);
            }
          }
          const dmac = String(d.mac || "").replace(/[^0-9a-fA-F]/g, "").toUpperCase();
          if (dmac.length === 12) {
            const prevM = devByMac.get(dmac);
            if (!prevM || (!prevM.visible && d.visible) || (prevM.switch_id !== 0 && d.switch_id === 0)) {
              devByMac.set(dmac, d);
            }
          }
        }

        const resolveClient = (c) => {
          const cmac = String(c.mac || "").replace(/[^0-9a-fA-F]/g, "").toUpperCase();
          const liveDev =
            (c.device_id ? devById.get(c.device_id) : null) ||
            (c.ip ? devByIp.get(c.ip) : null) ||
            (cmac.length === 12 ? devByMac.get(cmac) : null) ||
            null;
          const displayName = (liveDev && liveDev.name) || c.name || c.host_name || c.ip;
          const room = (liveDev && liveDev.room) || c.room || "";
          const openId = liveDev ? liveDev.id : null;
          const isMatched = Boolean(liveDev || c.matched);
          return {
            ...c,
            displayName,
            room,
            openId,
            isMatched,
          };
        };

        let totalAll = 0;
        let totalNamed = 0;
        let totalWlan = 0;
        let totalLan = 0;

        const resolvedNodes = meshData.nodes.map((node) => {
          const resolvedClients = (node.clients || []).map(resolveClient);
          resolvedClients.sort((a, b) => a.displayName.localeCompare(b.displayName, "de", { sensitivity: "base" }));
          for (const rc of resolvedClients) {
            totalAll += 1;
            if (rc.isMatched) totalNamed += 1;
            const ct = String(rc.connection_type || "").toUpperCase();
            if (ct === "WLAN") totalWlan += 1;
            else if (ct === "LAN" || ct === "PLC") totalLan += 1;
          }
          const filtered = resolvedClients.filter((rc) => {
            if (routerMeshFilter === "named") return rc.isMatched;
            if (routerMeshFilter === "wlan") return String(rc.connection_type || "").toUpperCase() === "WLAN";
            if (routerMeshFilter === "lan") {
              const ct = String(rc.connection_type || "").toUpperCase();
              return ct === "LAN" || ct === "PLC";
            }
            return true;
          });
          return { ...node, filteredClients: filtered, totalInNode: resolvedClients.length };
        });

        const visibleNodes = resolvedNodes.filter((n) => n.filteredClients.length > 0);
        const meshNodeCount = Number(meshData.node_count) || resolvedNodes.filter((n) => n.role !== "other").length;

        const renderMeshNode = (node) => {
          const isMaster = node.role === "master";
          const isOther = node.role === "other";
          const isCollapsed = routerMeshCollapsedNodes.has(node.id);
          const ico = isMaster ? "🌐" : node.role === "powerline" ? "🔌" : isOther ? "🔀" : "📡";
          const badgeHtml = isMaster
            ? `<span class="mesh-badge">Mesh Master</span>`
            : isOther
              ? `<span class="mesh-badge is-other">Switch / AP</span>`
              : `<span class="mesh-badge">Mesh</span>`;
          const tempHtml = typeof node.cpu_temp_c === "number" ? `<span>${node.cpu_temp_c} °C</span>` : "";

          const clientsHtml = isCollapsed
            ? ""
            : `<div class="mesh-client-list">
                ${node.filteredClients
                  .map((c) => {
                    const ct = String(c.connection_type || "").toUpperCase();
                    let connCls = "is-active";
                    let connTxt = "● Aktiv";
                    if (c.is_guest) {
                      connCls = "is-guest";
                      connTxt = "📶 Gast";
                    } else if (ct === "WLAN") {
                      connCls = "is-wlan";
                      connTxt = "📶 WLAN";
                    } else if (ct === "LAN") {
                      connCls = "is-lan";
                      connTxt = "🔌 LAN";
                    } else if (ct === "PLC") {
                      connCls = "is-plc";
                      connTxt = "⚡ PLC";
                    }
                    const hostDiff =
                      c.host_name &&
                      c.host_name.toLowerCase() !== c.displayName.toLowerCase()
                        ? ` · ${c.host_name}`
                        : "";
                    const clickableAttr = c.openId
                      ? `data-mesh-open-device="${escapeHtml(c.openId)}" role="button" tabindex="0"`
                      : "";
                    return `
                      <div class="mesh-client-row ${c.openId ? "is-clickable" : ""}" ${clickableAttr}>
                        <div class="mesh-client-main">
                          <div class="mesh-client-top">
                            <span class="mesh-client-name">${escapeHtml(c.displayName)}</span>
                            ${c.room ? `<span class="mesh-room-tag">${escapeHtml(c.room)}</span>` : ""}
                          </div>
                          <span class="mesh-client-meta">${escapeHtml(c.ip)}${escapeHtml(hostDiff)}</span>
                        </div>
                        <div class="mesh-client-right">
                          <span class="mesh-conn-badge ${connCls}">${connTxt}</span>
                          ${c.openId ? `<span class="mesh-open-arrow" aria-hidden="true">›</span>` : ""}
                        </div>
                      </div>
                    `;
                  })
                  .join("")}
              </div>`;

          return `
            <div class="mesh-node ${isMaster ? "is-master" : isOther ? "is-other" : "is-child"} ${isCollapsed ? "is-collapsed" : ""}">
              <button type="button" class="mesh-node-head" data-mesh-toggle-node="${escapeHtml(node.id)}">
                <div class="mesh-node-head-left">
                  <span class="mesh-node-ico" aria-hidden="true">${ico}</span>
                  <div class="mesh-node-titles">
                    <span class="mesh-node-name">${escapeHtml(node.name)}</span>
                    <div class="mesh-node-sub">${badgeHtml}${tempHtml}</div>
                  </div>
                </div>
                <div class="mesh-node-head-right">
                  <span class="mesh-count-pill">${node.filteredClients.length}</span>
                  <span class="mesh-chevron" aria-hidden="true">▾</span>
                </div>
              </button>
              ${clientsHtml}
            </div>
          `;
        };

        sections.push(`
          <details class="detail-collapsible mesh-details" ${routerMeshOpen ? "open" : ""}>
            <summary class="detail-collapsible-summary">
              <span class="mesh-summary-left"><span>🌐</span><span>Mesh-Übersicht</span></span>
              <span class="mesh-summary-meta">${totalAll} aktiv · ${meshNodeCount} Knoten</span>
            </summary>
            <div class="detail-collapsible-body">
              <div class="mesh-filter-row" role="group" aria-label="Mesh-Filter">
                <button type="button" class="mesh-filter-pill ${routerMeshFilter === "all" ? "active" : ""}" data-mesh-filter="all">Alle (${totalAll})</button>
                <button type="button" class="mesh-filter-pill ${routerMeshFilter === "named" ? "active" : ""}" data-mesh-filter="named">Meine Geräte (${totalNamed})</button>
                <button type="button" class="mesh-filter-pill ${routerMeshFilter === "wlan" ? "active" : ""}" data-mesh-filter="wlan">WLAN (${totalWlan})</button>
                <button type="button" class="mesh-filter-pill ${routerMeshFilter === "lan" ? "active" : ""}" data-mesh-filter="lan">LAN (${totalLan})</button>
              </div>
              <div class="mesh-tree">
                ${
                  visibleNodes.length > 0
                    ? visibleNodes.map(renderMeshNode).join("")
                    : `<div class="mesh-empty">Keine aktiven Teilnehmer für diesen Filter.</div>`
                }
              </div>
            </div>
          </details>
        `);
      }

      // 7.3 Wartung & Leitung (Reconnect / Neustart + Externe IP & FRITZ!OS)
      const hasMaint = Boolean(routerEntities.reconnect || routerEntities.reboot);
      if (hasMaint || extra.external_ip || extra.update_available !== undefined) {
        const routerKpis = [];
        if (extra.external_ip) {
          routerKpis.push({ label: "Externe IPv4", val: extra.external_ip });
        }
        if (extra.update_available !== undefined) {
          routerKpis.push({
            label: "FRITZ!OS",
            val: extra.update_available ? "⬆ Update verfügbar" : "✓ Aktuell",
          });
        }
        sections.push(`
          <div class="detail-section">
            <div class="detail-section-head">
              <span class="detail-section-title">Wartung &amp; Anschluss</span>
            </div>
            ${
              routerKpis.length
                ? `<div class="detail-kpi-grid">
                    ${routerKpis.map((k) => `<div class="detail-kpi"><span class="detail-kpi-label">${escapeHtml(k.label)}</span><span class="detail-kpi-val">${escapeHtml(k.val)}</span></div>`).join("")}
                  </div>`
                : ""
            }
            ${
              hasMaint
                ? `<div class="detail-pill-row">
                    ${
                      routerEntities.reconnect
                        ? `<button type="button" class="detail-pill" data-ctrl-action="router_reconnect">🔄 Neu verbinden</button>`
                        : ""
                    }
                    ${
                      routerEntities.reboot
                        ? `<button type="button" class="detail-pill danger" data-ctrl-action="router_reboot">⚠ FRITZ!Box neu starten</button>`
                        : ""
                    }
                  </div>`
                : ""
            }
          </div>
        `);
      }

      // 7.4 Rufsperre (Anonyme Anrufer) & HTTPS-Portfreigabe
      const advRows = [];
      if (routerEntities.call_deflection_1) {
        const c1 = Boolean(extra.call_deflection_1_on);
        advRows.push(`
          <div class="detail-switch-row">
            <div class="detail-switch-info">
              <span class="detail-switch-title">Rufsperre: Anonyme Anrufer</span>
              <span class="detail-switch-sub">${c1 ? "Aktiviert · unterdrückte Nummern abweisen" : "Aus · anonyme Anrufe erlaubt"}</span>
            </div>
            <button type="button" class="detail-pill ${c1 ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="router_call_deflection_1" data-ctrl-on="${!c1}">
              ${c1 ? "An" : "Aus"}
            </button>
          </div>
        `);
      }
      if (routerEntities.port_forward_https) {
        const pf = Boolean(extra.port_forward_https_on);
        const httpsHost = extra.port_forward_https_host || "gmeini-ha.duckdns.org";
        const pfTarget = extra.port_forward_https_target ? ` → ${extra.port_forward_https_target}` : "";
        advRows.push(`
          <div class="detail-switch-row">
            <div class="detail-switch-info">
              <span class="detail-switch-title">HTTPS-Portfreigabe</span>
              <span class="detail-switch-sub">${
                pf
                  ? `Freigegeben · ${escapeHtml(httpsHost)}${escapeHtml(pfTarget)}`
                  : `Gesperrt · ${escapeHtml(httpsHost)} nicht erreichbar`
              }</span>
            </div>
            <button type="button" class="detail-pill ${pf ? "active" : ""}" style="flex:0 0 auto" data-ctrl-action="router_port_forward_https" data-ctrl-on="${!pf}">
              ${pf ? "An" : "Aus"}
            </button>
          </div>
        `);
      }
      if (advRows.length) {
        sections.push(`
          <div class="detail-section">
            <div class="detail-section-head">
              <span class="detail-section-title">Telefonie &amp; Freigaben</span>
            </div>
            ${advRows.join("")}
          </div>
        `);
      }
    }

    // 8) Shelly BLU Gateway Gen3 Overview (coupled BLU TRVs + BTHome sensors + Reboot)
    if (hasCapability(device, "blu_gateway") || extra.blu_gateway) {
      const gw = extra.blu_gateway || {};
      const trvs = Array.isArray(gw.trvs) ? gw.trvs : [];
      const sensors = Array.isArray(gw.sensors) ? gw.sensors : [];
      const fmtBatt = (b) => {
        if (typeof b !== "number") return "";
        const cls = b <= 20 ? "is-low" : b <= 40 ? "is-mid" : "is-ok";
        return `<span class="blu-batt ${cls}">${b <= 20 ? "⚠ " : "🔋 "}${b} %</span>`;
      };

      const trvRowsHtml = trvs.length
        ? trvs
            .map((t) => {
              const cur =
                typeof t.current_temp === "number"
                  ? `${t.current_temp.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C`
                  : "–";
              const tgt =
                typeof t.target_temp === "number"
                  ? `Soll ${t.target_temp.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C`
                  : "";
              const pos = typeof t.valve_pct === "number" ? `Ventil ${t.valve_pct} %` : "";
              const rssi = typeof t.rssi === "number" ? `${t.rssi} dBm` : "";
              const sub = [cur, tgt, pos, rssi].filter(Boolean).join(" · ");
              const openAttr = t.device_id
                ? `data-mesh-open-device="${escapeHtml(t.device_id)}" role="button" tabindex="0"`
                : "";
              return `
                <div class="blu-item-row ${t.device_id ? "is-clickable" : ""}" ${openAttr}>
                  <div class="blu-item-info">
                    <span class="blu-item-name">🌡️ ${escapeHtml(t.name || `BLU TRV #${t.trv_id}`)}${t.room ? ` <small>· ${escapeHtml(t.room)}</small>` : ""}</span>
                    <span class="blu-item-sub">${escapeHtml(sub)}</span>
                  </div>
                  <div class="blu-item-right">
                    ${fmtBatt(t.battery_pct)}
                    ${t.device_id ? `<span class="blu-item-arrow">›</span>` : ""}
                  </div>
                </div>
              `;
            })
            .join("")
        : `<div class="blu-empty">Keine gekoppelten BLU TRVs erkannt.</div>`;

      const sensorRowsHtml = sensors.length
        ? sensors
            .map((s) => {
              const vals = [];
              if (typeof s.temp_c === "number") {
                vals.push(`${s.temp_c.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C`);
              }
              if (typeof s.humidity_pct === "number") vals.push(`${s.humidity_pct} %`);
              if (s.window_open === true) vals.push("🪟 Offen");
              else if (s.window_open === false) vals.push("🪟 Zu");
              if (s.motion === true) vals.push("🏃 Bewegung");
              else if (s.motion === false) vals.push("Ruhe");
              if (typeof s.lux === "number") vals.push(`${s.lux} lx`);
              const ico =
                s.window_open !== null
                  ? "🪟"
                  : s.motion !== null
                    ? "👁️"
                    : typeof s.temp_c === "number"
                      ? "🌡️"
                      : "📡";
              return `
                <div class="blu-item-row ${s.low_battery ? "is-warn" : ""}">
                  <div class="blu-item-info">
                    <span class="blu-item-name">${ico} ${escapeHtml(s.name)}</span>
                    <span class="blu-item-sub">${escapeHtml(vals.join(" · ") || "Aktiv")}</span>
                  </div>
                  <div class="blu-item-right">${fmtBatt(s.battery_pct)}</div>
                </div>
              `;
            })
            .join("")
        : `<div class="blu-empty">Keine BTHome-Sensoren über Home Assistant gefunden.</div>`;

      sections.push(`
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">📡 Shelly BLU Gateway Status</span>
            <span class="detail-section-val">${gw.fw_ver ? `FW ${escapeHtml(gw.fw_ver)}` : "Online"}</span>
          </div>
          <div class="detail-kpi-grid">
            <div class="detail-kpi"><span class="detail-kpi-label">Gekoppelte TRVs</span><span class="detail-kpi-val">${trvs.length} (Lokal RPC)</span></div>
            <div class="detail-kpi"><span class="detail-kpi-label">BLU Sensoren</span><span class="detail-kpi-val">${sensors.length}</span></div>
            <div class="detail-kpi"><span class="detail-kpi-label">WLAN-Signal</span><span class="detail-kpi-val">${typeof gw.rssi === "number" ? `${gw.rssi} dBm` : "–"}</span></div>
            <div class="detail-kpi"><span class="detail-kpi-label">Batterie-Warnungen</span><span class="detail-kpi-val">${gw.low_battery_count > 0 ? `⚠ ${gw.low_battery_count}` : "✓ Alle OK"}</span></div>
          </div>
        </div>
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">Heizkörperthermostate (BLU TRV · Offline-RPC)</span>
          </div>
          <div class="blu-list">${trvRowsHtml}</div>
        </div>
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">Shelly BLU / BTHome Sensoren</span>
          </div>
          <div class="blu-list">${sensorRowsHtml}</div>
        </div>
        <div class="detail-section">
          <div class="detail-pill-row">
            <button type="button" class="detail-pill" data-ctrl-action="shelly_reboot">🔄 Gateway neu starten</button>
          </div>
        </div>
      `);
    }

    // 9) Universal Shelly Firmware Bar (Gen1, Gen2/3, BLU Gateway, BLU TRVs)
    if (
      extra.fw &&
      (device.type === "shelly_gen1" ||
        device.type === "shelly_gen2" ||
        extra.local_rpc ||
        extra.fw.generation === "blu_trv")
    ) {
      const fw = extra.fw;
      const instVer = fw.installed || extra.fw_ver || "–";
      const latVer = fw.latest || instVer;
      const isUpd = Boolean(fw.updating);
      const hasUpd = Boolean(fw.has_update) && !isUpd;
      sections.push(`
        <div class="detail-section fw-detail-section ${hasUpd ? "has-update" : ""}">
          <div class="detail-switch-row">
            <div class="detail-switch-info">
              <span class="detail-switch-title">Shelly Firmware</span>
              <span class="detail-switch-sub">${
                isUpd
                  ? "⏳ Update wird installiert – Gerät startet gleich neu…"
                  : hasUpd
                    ? `Installiert: ${escapeHtml(instVer)} → Neu: ${escapeHtml(latVer)} (Stable)`
                    : `Installiert: ${escapeHtml(instVer)} · ✓ Aktuell`
              }${extra.local_rpc ? " · 📡 Lokal RPC" : ""}</span>
            </div>
            ${
              hasUpd
                ? `<button type="button" class="detail-pill active" style="flex:0 0 auto" data-ctrl-action="shelly_update">⬆ Update</button>`
                : isUpd
                  ? `<span class="fw-pill-ok">⏳ Läuft</span>`
                  : `<span class="fw-pill-ok">✓ Aktuell</span>`
            }
          </div>
        </div>
      `);
    }

    const fmtRelativeTs = (raw) => {
      if (!raw) return "–";
      const normalized = String(raw).trim().replace(" ", "T");
      const dt = new Date(normalized);
      if (Number.isNaN(dt.getTime())) return String(raw);
      const diffMs = Date.now() - dt.getTime();
      const diffMin = Math.floor(diffMs / 60000);
      if (diffMin >= 0 && diffMin < 2) return "gerade eben";
      if (diffMin >= 2 && diffMin < 60) return `vor ${diffMin} Min.`;
      const diffH = Math.floor(diffMin / 60);
      if (diffH >= 1 && diffH < 24) return `vor ${diffH} Std.`;
      const diffD = Math.floor(diffH / 24);
      if (diffD >= 1 && diffD <= 14) return `vor ${diffD} ${diffD === 1 ? "Tag" : "Tagen"}`;
      return dt.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    };

    // 9) Shelly Plus Smoke Group Sheet (all smoke detectors in one overview)
    if (device.type === "ha_smoke") {
      const detectors = Array.isArray(extra.detectors) ? extra.detectors : [];
      const total = typeof extra.total_count === "number" ? extra.total_count : detectors.length;
      const okCnt = typeof extra.ok_count === "number" ? extra.ok_count : 0;
      const alarmCnt = extra.alarm_count || 0;
      const lowBatCnt = extra.low_battery_count || 0;
      const offCnt = extra.offline_count || 0;
      const minBat = typeof extra.min_battery_pct === "number" ? `${extra.min_battery_pct} %` : "–";

      let bannerClass = "is-ok";
      let bannerTitle = `🛡️ Alle ${total} Rauchmelder aktiv & OK`;
      let bannerSub = extra.cloud_synced
        ? `Shelly Cloud synchronisiert${extra.updated_at ? ` · ${fmtRelativeTs(extra.updated_at)}` : ""}`
        : "Überwachung via Home Assistant / FRITZ!Box aktiv";
      if (alarmCnt > 0) {
        bannerClass = "is-alarm";
        bannerTitle = `🔥 RAUCHALARM AUSGELÖST (${alarmCnt} Melder)!`;
        bannerSub = "Bitte sofort die betroffenen Räume prüfen!";
      } else if (lowBatCnt > 0 || offCnt > 0) {
        bannerClass = "is-warn";
        const warns = [];
        if (lowBatCnt > 0) warns.push(`${lowBatCnt}× Batterie schwach`);
        if (offCnt > 0) warns.push(`${offCnt}× Offline / nicht erreichbar`);
        bannerTitle = `⚠ Aufmerksamkeit erforderlich`;
        bannerSub = warns.join(" · ");
      }

      const sourceLabels = { ha: "HA Lokal", cloud: "Shelly Cloud", fritz: "FRITZ!Box" };
      const statusBadgeMap = {
        alarm: `<span class="smoke-status-pill is-alarm">🔥 ALARM</span>`,
        mute: `<span class="smoke-status-pill is-warn">🔇 Stumm</span>`,
        low_battery: `<span class="smoke-status-pill is-warn">🪫 Batterie</span>`,
        offline: `<span class="smoke-status-pill is-offline">⚠ Offline</span>`,
        ok: `<span class="smoke-status-pill is-ok">✓ OK</span>`,
      };

      const rowsHtml = detectors
        .map((det) => {
          const st = det.status || "ok";
          const bat = typeof det.battery_pct === "number" ? det.battery_pct : null;
          const batCls =
            bat === null ? "" : bat < 20 ? "is-low" : bat < 40 ? "is-mid" : "is-high";
          const roomChip = det.room
            ? `<span class="smoke-room-chip">${escapeHtml(det.room)}</span>`
            : "";
          const metaParts = [];
          if (det.ip) metaParts.push(det.ip);
          if (typeof det.rssi === "number") metaParts.push(`${det.rssi} dBm`);
          if (det.last_seen) metaParts.push(`Aktiv: ${fmtRelativeTs(det.last_seen)}`);
          if (det.source) metaParts.push(sourceLabels[det.source] || det.source);
          return `
            <div class="smoke-detector-row status-${escapeHtml(st)}">
              <div class="smoke-detector-top">
                <div class="smoke-detector-title-wrap">
                  <span class="smoke-detector-name">${escapeHtml(det.name || "Rauchmelder")}</span>
                  ${roomChip}
                </div>
                ${statusBadgeMap[st] || statusBadgeMap.ok}
              </div>
              <div class="smoke-detector-bottom">
                <span class="smoke-detector-meta">${escapeHtml(metaParts.join(" · ") || det.mac || "")}</span>
                ${
                  bat !== null
                    ? `<span class="smoke-bat-wrap ${batCls}" title="${typeof det.battery_v === "number" ? `${det.battery_v} V` : ""}">
                        <span class="smoke-bat-track"><span class="smoke-bat-fill" style="width:${Math.max(4, Math.min(100, bat))}%"></span></span>
                        <span class="smoke-bat-val">${bat} %</span>
                      </span>`
                    : `<span class="smoke-bat-unknown" title="Melder im Schlafmodus – Batteriestand nach nächstem Cloud-Check-in">Batterie –</span>`
                }
              </div>
            </div>
          `;
        })
        .join("");

      sections.push(`
        <div class="detail-section">
          <div class="smoke-hero-banner ${bannerClass}">
            <div class="smoke-hero-title">${escapeHtml(bannerTitle)}</div>
            <div class="smoke-hero-sub">${escapeHtml(bannerSub)}</div>
          </div>
          <div class="detail-kpi-grid" style="margin-top:10px">
            <div class="detail-kpi">
              <span class="detail-kpi-label">Melder gesamt</span>
              <span class="detail-kpi-val">${total}</span>
            </div>
            <div class="detail-kpi">
              <span class="detail-kpi-label">Status OK</span>
              <span class="detail-kpi-val">${okCnt}/${total}</span>
            </div>
            <div class="detail-kpi">
              <span class="detail-kpi-label">Min. Batterie</span>
              <span class="detail-kpi-val">${escapeHtml(minBat)}</span>
            </div>
            <div class="detail-kpi">
              <span class="detail-kpi-label">Warnung / Offline</span>
              <span class="detail-kpi-val">${alarmCnt + lowBatCnt + offCnt}</span>
            </div>
          </div>
        </div>
        <div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">Alle Rauchmelder (${total})</span>
            <button type="button" class="detail-pill" style="flex:0 0 auto" data-ctrl-action="shelly_cloud_refresh">🔄 Aktualisieren</button>
          </div>
          <div class="smoke-detector-list">
            ${rowsHtml || `<p class="detail-pc-hint">Noch keine Rauchmelder gefunden.</p>`}
          </div>
        </div>
      `);
    }

    // 10) Shelly Button1 Sheet (battery gauge, low-battery warning, USB charger, last click event)
    if (device.type === "shelly_button") {
      const batPct = typeof extra.battery_pct === "number" ? extra.battery_pct : null;
      const isLow = Boolean(extra.low_battery || (batPct !== null && batPct < 20));
      const batCls = batPct === null ? "" : isLow ? "is-low" : batPct < 40 ? "is-mid" : "is-high";
      const colorBadge =
        extra.button_color === "white"
          ? "⚪ Weiß"
          : extra.button_color === "black"
            ? "⚫ Schwarz"
            : "Taster";
      const stateBadge = extra.charger
        ? "⚡ USB-Laden"
        : extra.awake
          ? "🟢 Wach · Verbunden"
          : "🌙 Schlafmodus";
      const batSourceLabel =
        extra.battery_source === "ha"
          ? "Home Assistant (Live)"
          : extra.battery_source === "cloud"
            ? "Shelly Cloud"
            : "Noch nicht gemeldet";
      const lastEvText = extra.last_event_label
        ? `${extra.last_event_label}${typeof extra.event_cnt === "number" ? ` (#${extra.event_cnt})` : ""}`
        : "–";

      sections.push(`
        <div class="detail-section">
          <div class="button-detail-hero ${isLow ? "is-warn" : ""}">
            <div class="button-hero-top">
              <span class="button-color-pill">${colorBadge}</span>
              <span class="button-state-pill ${extra.awake || extra.charger ? "is-awake" : ""}">${stateBadge}</span>
            </div>
            <div class="button-bat-row">
              <div class="button-bat-big ${batCls}">${batPct !== null ? `${isLow ? "🪫" : "🔋"} ${batPct} %` : "🔋 –"}</div>
              <div class="button-bat-meta">
                <span>${escapeHtml(batSourceLabel)}</span>
                ${typeof extra.battery_v === "number" ? `<span>${extra.battery_v.toLocaleString("de-DE", { maximumFractionDigits: 2 })} V</span>` : ""}
              </div>
            </div>
            ${
              batPct !== null
                ? `<div class="smoke-bat-track is-large ${batCls}"><div class="smoke-bat-fill" style="width:${Math.max(4, Math.min(100, batPct))}%"></div></div>`
                : ""
            }
            ${
              isLow
                ? `<div class="button-low-bat-alert">⚠ Akku niedrig (${batPct} %) – bitte zeitnah per Micro-USB laden!</div>`
                : ""
            }
          </div>
          <div class="detail-kpi-grid" style="margin-top:10px">
            <div class="detail-kpi">
              <span class="detail-kpi-label">Letzter Tastendruck</span>
              <span class="detail-kpi-val">${escapeHtml(lastEvText)}</span>
            </div>
            <div class="detail-kpi">
              <span class="detail-kpi-label">Zuletzt aktiv</span>
              <span class="detail-kpi-val">${escapeHtml(fmtRelativeTs(extra.last_seen))}</span>
            </div>
            <div class="detail-kpi">
              <span class="detail-kpi-label">IP-Adresse</span>
              <span class="detail-kpi-val">${escapeHtml(device.ip || "–")}</span>
            </div>
            <div class="detail-kpi">
              <span class="detail-kpi-label">WLAN / RSSI</span>
              <span class="detail-kpi-val">${typeof extra.rssi === "number" ? `${extra.rssi} dBm` : "–"}</span>
            </div>
          </div>
          <div class="detail-pill-row" style="margin-top:10px">
            <button type="button" class="detail-pill" data-ctrl-action="shelly_cloud_refresh">🔄 Status &amp; Akku aktualisieren</button>
          </div>
        </div>
      `);
    }

    // Optional Direct Local Web-UI Button
    if (device.web_url) {
      sections.push(`
        <a class="detail-link-btn" href="${escapeHtml(device.web_url)}" target="_blank" rel="noopener noreferrer">
          Lokale Weboberfläche öffnen ↗
        </a>
      `);
    }

    elDetailBody.innerHTML = sections.join("");
    mountLightWheelIfPresent(device);
    if (prevScrollTop > 0) {
      elDetailBody.scrollTop = prevScrollTop;
    }
  }

  if (elDetailHelpBtn) {
    elDetailHelpBtn.addEventListener("click", () => {
      const nextOpen = elDetailHelpPanel ? elDetailHelpPanel.classList.contains("hidden") : false;
      setDetailHelpOpen(nextOpen);
      hapticTap();
    });
  }
  if (elDetailHelpPanel) {
    elDetailHelpPanel.addEventListener("click", (event) => {
      if (event.target.closest("[data-help-close]")) {
        setDetailHelpOpen(false);
        hapticTap();
      }
    });
  }
  if (elDetailCloseBtn) {
    elDetailCloseBtn.addEventListener("click", closeDetailModal);
  }
  if (elDetailBackdrop) {
    elDetailBackdrop.addEventListener("click", (event) => {
      if (event.target === elDetailBackdrop) closeDetailModal();
    });
  }
  const tempControlDebounceTimers = new Map();

  if (elDetailBody) {
    elDetailBody.addEventListener(
      "toggle",
      (event) => {
        const det = event.target;
        if (det && det.classList && det.classList.contains("mesh-details")) {
          routerMeshOpen = Boolean(det.open);
        }
        if (det && det.classList && det.classList.contains("vitocal-history-details")) {
          vitocalHistoryOpen = Boolean(det.open);
        }
        if (det && det.classList && det.classList.contains("light-effects-details")) {
          lightEffectsOpen = Boolean(det.open);
        }
      },
      true
    );

    elDetailBody.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && event.target && event.target.id === "ha-sys-pin-input") {
        event.preventDefault();
        handleHaSystemAction("confirm-exec", {});
      }
    });

    elDetailBody.addEventListener("click", (event) => {
      const haSysBtn = event.target.closest("[data-ha-sys-action]");
      if (haSysBtn) {
        event.preventDefault();
        hapticTap();
        handleHaSystemAction(haSysBtn.dataset.haSysAction, haSysBtn.dataset);
        return;
      }
      const lightTabBtn = event.target.closest("[data-light-tab]");
      if (lightTabBtn && activeDetailDeviceId) {
        const nextTab = lightTabBtn.dataset.lightTab === "white" ? "white" : "color";
        const curDev = state.devices.find((d) => d.id === activeDetailDeviceId);
        if (curDev) {
          lightActiveTab = nextTab;
          renderDetailModal(curDev);
          hapticTap();
          // Switch hardware mode immediately ONLY if the light is already ON
          if (curDev.is_on === true && curDev.safety_mode !== "readonly") {
            sendDeviceControl(
              curDev.id,
              { action: "set_mode", mode: nextTab, on: true },
              { silent: true }
            );
          }
        }
        return;
      }

      const rgbwPresetBtn = event.target.closest("[data-rgbw-preset]");
      if (rgbwPresetBtn && activeDetailDeviceId) {
        const curDev = state.devices.find((d) => d.id === activeDetailDeviceId);
        if (curDev && curDev.safety_mode !== "readonly") {
          const preset = rgbwPresetBtn.dataset.rgbwPreset;
          if (preset === "only_white") {
            sendDeviceControl(
              curDev.id,
              { action: "set_white", white: 255, brightness: 0 },
              { toastMsg: "☀️ Nur Weiß-Kanal aktiv (100 %)" }
            );
          } else if (preset === "only_color") {
            const ex = curDev.extra || {};
            const curGain =
              typeof ex.gain === "number" && ex.gain > 0
                ? ex.gain
                : typeof ex.brightness === "number" && ex.brightness > 0
                  ? ex.brightness
                  : 100;
            sendDeviceControl(
              curDev.id,
              { action: "set_white", white: 0, brightness: curGain },
              { toastMsg: `🎨 Nur Farbe aktiv (${curGain} %)` }
            );
          }
        }
        return;
      }

      const roomSyncBtn = event.target.closest("[data-light-room-sync]");
      if (roomSyncBtn && activeDetailDeviceId) {
        const curDev = state.devices.find((d) => d.id === activeDetailDeviceId);
        if (curDev) {
          const peers = getRoomRgbPeers(curDev);
          if (peers.length > 0) {
            const ex = curDev.extra || {};
            const isRgbwCur = hasCapability(curDev, "white_channel");
            const curMode = isRgbwCur ? "color" : lightActiveTab;
            const curRgb =
              Array.isArray(ex.rgb) && ex.rgb.length === 3 ? ex.rgb : [255, 0, 0];
            const curK = typeof ex.color_temp === "number" ? ex.color_temp : 3200;
            const curBright =
              curMode === "white"
                ? typeof ex.white_brightness === "number"
                  ? ex.white_brightness
                  : typeof ex.brightness === "number"
                    ? ex.brightness
                    : 100
                : typeof ex.gain === "number"
                  ? ex.gain
                  : typeof ex.brightness === "number"
                    ? ex.brightness
                    : 100;
            const curWhite = typeof ex.white === "number" ? ex.white : 0;

            roomSyncBtn.disabled = true;
            Promise.all(
              peers.map((peer) => {
                const peerHasCt =
                  hasCapability(peer, "color_temp") || peer.type === "govee_lan";
                const peerHasWhite = hasCapability(peer, "white_channel");
                let syncPayload;
                if (curMode === "white" && peerHasCt) {
                  syncPayload = {
                    action: "set_color_temp",
                    color_temp: curK,
                    brightness: Math.max(1, curBright),
                  };
                } else {
                  syncPayload = {
                    action: "set_rgb",
                    rgb: curRgb,
                    brightness: peerHasWhite ? curBright : Math.max(1, curBright),
                  };
                  if (peerHasWhite && isRgbwCur) {
                    syncPayload.white = curWhite;
                  }
                }
                return sendDeviceControl(peer.id, syncPayload, { silent: true });
              })
            ).then((results) => {
              const okCount = results.filter(Boolean).length;
              const totalCount = peers.length + 1;
              if (okCount === peers.length) {
                showToast(`🔗 Auf alle ${totalCount} RGB in ${curDev.room} angewendet`, "success");
              } else if (okCount > 0) {
                showToast(
                  `🔗 Auf ${okCount + 1}/${totalCount} RGB in ${curDev.room} angewendet (offline übersprungen)`,
                  "info"
                );
              } else {
                showToast(`Andere RGB-Lampen in ${curDev.room} sind derzeit nicht erreichbar`, "error");
              }
              hapticTap();
              const latest = state.devices.find((d) => d.id === activeDetailDeviceId);
              if (latest) renderDetailModal(latest);
            });
          }
        }
        return;
      }

      const vhTabBtn = event.target.closest("[data-vh-tab]");
      if (vhTabBtn && activeDetailDeviceId) {
        vitocalHistoryTab = vhTabBtn.dataset.vhTab || "winter";
        vitocalHistoryOpen = true;
        const curDev = state.devices.find((d) => d.id === activeDetailDeviceId);
        if (curDev) renderDetailModal(curDev);
        return;
      }

      const meshFilterBtn = event.target.closest("[data-mesh-filter]");
      if (meshFilterBtn && activeDetailDeviceId) {
        routerMeshFilter = meshFilterBtn.dataset.meshFilter || "all";
        routerMeshOpen = true;
        const curDev = state.devices.find((d) => d.id === activeDetailDeviceId);
        if (curDev) renderDetailModal(curDev);
        return;
      }

      const meshToggleNodeBtn = event.target.closest("[data-mesh-toggle-node]");
      if (meshToggleNodeBtn && activeDetailDeviceId) {
        const nodeId = meshToggleNodeBtn.dataset.meshToggleNode || "";
        if (routerMeshCollapsedNodes.has(nodeId)) {
          routerMeshCollapsedNodes.delete(nodeId);
        } else {
          routerMeshCollapsedNodes.add(nodeId);
        }
        routerMeshOpen = true;
        const curDev = state.devices.find((d) => d.id === activeDetailDeviceId);
        if (curDev) renderDetailModal(curDev);
        return;
      }

      const meshOpenDevEl = event.target.closest("[data-mesh-open-device]");
      if (meshOpenDevEl) {
        const targetDevId = meshOpenDevEl.dataset.meshOpenDevice;
        const targetDev = state.devices.find((d) => d.id === targetDevId);
        if (targetDev) {
          if (targetDev.type === "ha_camera") {
            closeDetailModal();
            openCameraModal(targetDev);
          } else {
            openDetailModal(targetDev);
          }
        }
        return;
      }

      // Fronius GEN24 local BYD Min/Max SoC draft & save controls
      const socModeBtn = event.target.closest("[data-soc-draft-mode]");
      const socStepBtn = event.target.closest("[data-soc-draft-step]");
      const socSetBtn = event.target.closest("[data-soc-draft-set]");
      const socResetBtn = event.target.closest("[data-soc-reset]");
      const socSaveBtn = event.target.closest("[data-soc-save]");
      if ((socModeBtn || socStepBtn || socSetBtn || socResetBtn || socSaveBtn) && activeDetailDeviceId) {
        const curDev = state.devices.find((d) => d.id === activeDetailDeviceId);
        if (!curDev) return;
        const curLim = (curDev.extra && curDev.extra.soc_limits) || {};
        const ensureDraft = () => {
          if (!froniusSocDraft || froniusSocDraft.deviceId !== curDev.id) {
            froniusSocDraft = {
              deviceId: curDev.id,
              mode: curLim.mode === "manual" ? "manual" : "auto",
              soc_min: typeof curLim.soc_min === "number" ? curLim.soc_min : 5,
              soc_max: typeof curLim.soc_max === "number" ? curLim.soc_max : 100,
            };
          }
          return froniusSocDraft;
        };

        if (socResetBtn) {
          froniusSocDraft = null;
          renderDetailModal(curDev);
          return;
        }
        if (socModeBtn) {
          const d = ensureDraft();
          d.mode = socModeBtn.dataset.socDraftMode === "manual" ? "manual" : "auto";
          if (d.mode === "manual") {
            d.soc_min = Math.max(5, Math.min(95, Number(d.soc_min) || 5));
            d.soc_max = Math.max(d.soc_min, Math.min(100, Number(d.soc_max) || 100));
          }
          renderDetailModal(curDev);
          return;
        }
        if (socStepBtn) {
          const d = ensureDraft();
          d.mode = "manual";
          const [which, deltaStr] = String(socStepBtn.dataset.socDraftStep || "").split(":");
          const delta = Number(deltaStr) || 0;
          if (which === "min") {
            d.soc_min = Math.max(5, Math.min(Math.min(95, d.soc_max), (Number(d.soc_min) || 5) + delta));
          } else if (which === "max") {
            d.soc_max = Math.max(Math.max(10, d.soc_min), Math.min(100, (Number(d.soc_max) || 100) + delta));
          }
          renderDetailModal(curDev);
          return;
        }
        if (socSetBtn) {
          const d = ensureDraft();
          d.mode = "manual";
          const [which, valStr] = String(socSetBtn.dataset.socDraftSet || "").split(":");
          const val = Number(valStr);
          if (which === "min" && !Number.isNaN(val)) {
            d.soc_min = Math.max(5, Math.min(Math.min(95, d.soc_max), val));
          } else if (which === "max" && !Number.isNaN(val)) {
            d.soc_max = Math.max(Math.max(10, d.soc_min), Math.min(100, val));
          }
          renderDetailModal(curDev);
          return;
        }
        if (socSaveBtn) {
          const d = ensureDraft();
          const targetId = curDev.id;
          const payload =
            d.mode === "auto"
              ? { action: "fronius_soc_limits", mode: "auto", soc_min: 5, soc_max: 100 }
              : {
                  action: "fronius_soc_limits",
                  mode: "manual",
                  soc_min: Math.round(d.soc_min),
                  soc_max: Math.round(d.soc_max),
                };
          const summary =
            payload.mode === "auto"
              ? "Automatisch (5 % – 100 %)"
              : `Manuell (${payload.soc_min} % – ${payload.soc_max} %)`;
          openConfirmModal({
            title: "BYD Ladebereich am GEN24 speichern?",
            subtitle: curDev.name,
            message: `Begrenzung des Ladezustands wirklich auf „${summary}“ am GEN24 speichern?`,
            okLabel: "Ja, speichern",
            onConfirm: async () => {
              await sendDeviceControl(targetId, payload, {
                toastMsg: `GEN24 Ladebereich gespeichert: ${summary}`,
              });
              froniusSocDraft = null;
              const refreshed = state.devices.find((x) => x.id === targetId);
              if (refreshed && activeDetailDeviceId === targetId) {
                renderDetailModal(refreshed);
              }
            },
          });
          return;
        }
      }

      const editSafetyBtn = event.target.closest("[data-open-edit-safety]");
      if (editSafetyBtn && activeDetailDeviceId) {
        const targetId = activeDetailDeviceId;
        closeDetailModal();
        openEditModal(targetId);
        return;
      }

      const btn = event.target.closest("[data-ctrl-action]");
      if (!btn || !activeDetailDeviceId) return;
      const action = btn.dataset.ctrlAction;
      const payload = { action };
      let toastMsg = "";

      if (btn.dataset.ctrlOn !== undefined) {
        payload.on = btn.dataset.ctrlOn === "true";
      }
      if (btn.dataset.ctrlNotify !== undefined) {
        payload.notify_enabled = btn.dataset.ctrlNotify === "true";
      }
      if (btn.dataset.ctrlRgb) {
        payload.rgb = btn.dataset.ctrlRgb.split(",").map((v) => Number(v));
      }
      if (btn.dataset.ctrlCt) {
        payload.color_temp = Number(btn.dataset.ctrlCt);
      }
      if (btn.dataset.ctrlEffect !== undefined) {
        payload.effect = Number(btn.dataset.ctrlEffect);
      }
      if (btn.dataset.ctrlTimer !== undefined) {
        payload.timer_seconds = Number(btn.dataset.ctrlTimer);
        toastMsg =
          payload.timer_seconds > 0
            ? `Timer gesetzt (${Math.round(payload.timer_seconds / 60)} Min)`
            : "Timer deaktiviert";
      }
      if (btn.dataset.ctrlMode) {
        payload.mode = btn.dataset.ctrlMode;
      }
      if (btn.dataset.ctrlTemp) {
        payload.temperature = Number(btn.dataset.ctrlTemp);
      }
      if (btn.dataset.ctrlWw) {
        payload.ww_temperature = Number(btn.dataset.ctrlWw);
      }
      if (btn.dataset.ctrlHvac) {
        payload.hvac_mode = btn.dataset.ctrlHvac;
      }
      if (btn.dataset.ctrlKwh) {
        payload.energy_kwh = Number(btn.dataset.ctrlKwh);
        toastMsg = `Next Trip Ziel: ${payload.energy_kwh} kWh`;
      }
      if (btn.dataset.ctrlEntity) {
        payload.entity_id = btn.dataset.ctrlEntity;
      }
      if (btn.dataset.ctrlValue !== undefined) {
        payload.value = Number(btn.dataset.ctrlValue);
      }
      if (action === "wallbox_next_trip_time") {
        const timeInput = elDetailBody.querySelector("#detail-next-trip-time");
        const val = timeInput ? String(timeInput.value || "").trim() : "";
        if (!/^\d{2}:\d{2}/.test(val)) {
          showToast("Bitte eine gültige Abfahrtszeit wählen.", "error");
          return;
        }
        payload.trigger_time = val;
        toastMsg = `Next Trip Abfahrt: ${val.slice(0, 5)} Uhr`;
      } else if (action === "climate_boost") {
        const mins = Math.round((payload.timer_seconds || 1800) / 60);
        toastMsg = `🚀 Boost gestartet (${mins} Min · Ventil 100 %)`;
      } else if (action === "climate_boost_stop") {
        toastMsg = "⏹ Boost gestoppt";
      } else if (action === "climate_trv_flag") {
        const fMap = {
          silent_mode: "Leisemodus",
          power_save: "Energiesparmodus",
          anticlog: "Verkalkungsschutz",
          auto_calibrate: "Auto-Kalibrierung",
        };
        toastMsg = `${fMap[payload.mode] || payload.mode}: ${payload.on ? "Aktiviert" : "Deaktiviert"}`;
      } else if (action === "climate_trv_ui") {
        if (payload.mode === "child_lock") {
          toastMsg = payload.on ? "🔒 Tastensperre aktiviert" : "🔓 Tastensperre aufgehoben";
        } else if (payload.mode === "display_flip") {
          toastMsg = payload.on ? "📺 Display um 180° gedreht" : "📺 Display normal ausgerichtet";
        }
      } else if (action === "climate_linked_automation") {
        toastMsg = payload.on ? "🤖 Automatik aktiviert" : "🤖 Automatik pausiert";
      } else if (action === "climate_calibrate") {
        const targetId = activeDetailDeviceId;
        const dev = state.devices.find((d) => d.id === targetId);
        openConfirmModal({
          title: "Heizkörper-Ventil kalibrieren?",
          subtitle: dev ? dev.name : "Shelly BLU TRV",
          message:
            "Der Motor fährt das Ventil einmal vollständig auf und zu (ca. 10 Sekunden). Währenddessen reagiert der Thermostat kurz nicht. Jetzt starten?",
          okLabel: "Ja, kalibrieren",
          onConfirm: () =>
            sendDeviceControl(targetId, payload, {
              toastMsg: "🔧 Ventil-Kalibrierung gestartet (ca. 10 Sek.)",
            }),
        });
        return;
      } else if (action === "shelly_cloud_refresh") {
        toastMsg = "🔄 Status & Batteriewerte aktualisiert";
      } else if (action === "water_heater_boost") {
        toastMsg = "Warmwasser-Boost gestartet";
      } else if (action === "water_heater_boost_stop") {
        toastMsg = "Warmwasser-Boost abgebrochen";
      } else if (action === "water_heater_mode") {
        const wmMap = { efficient: "Effizient", efficient_with_min_comfort: "Komfort", off: "Aus" };
        toastMsg = `Warmwasser-Modus: ${wmMap[payload.mode] || payload.mode}`;
      } else if (action === "climate_preset") {
        const pMap = { comfort: "Komfort", home: "Normal", sleep: "Reduziert" };
        toastMsg = `Heizprogramm: ${pMap[payload.mode] || payload.mode}`;
      } else if (action === "climate_operating_mode") {
        toastMsg = `Betriebsart: ${payload.mode === "standby" ? "Standby" : "Heizen"}`;
      } else if (action === "climate_level_temp") {
        const lMap = { comfort: "Komfort", normal: "Normal", reduced: "Reduziert" };
        toastMsg = `${lMap[payload.mode] || payload.mode}: ${payload.temperature} °C`;
      } else if (action === "climate_curve_slope") {
        toastMsg = `Heizkurve Steigung: ${payload.value.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}`;
      } else if (action === "climate_curve_shift") {
        toastMsg = `Heizkurve Niveau: ${payload.value > 0 ? `+${payload.value}` : payload.value} K`;
      } else if (action === "router_guest_wifi") {
        toastMsg = payload.on ? "Gast-WLAN eingeschaltet" : "Gast-WLAN ausgeschaltet";
      } else if (action === "router_wifi_24") {
        toastMsg = payload.on ? "Haupt-WLAN 2,4 GHz aktiviert" : "Haupt-WLAN 2,4 GHz deaktiviert";
      } else if (action === "router_wifi_5") {
        toastMsg = payload.on ? "Haupt-WLAN 5 GHz aktiviert" : "Haupt-WLAN 5 GHz deaktiviert";
      } else if (action === "router_reconnect") {
        toastMsg = "FRITZ!Box verbindet Internet neu…";
      } else if (action === "router_reboot") {
        toastMsg = "FRITZ!Box startet neu (ca. 2–3 Min.)…";
      } else if (action === "router_call_deflection_1") {
        toastMsg = payload.on
          ? "Rufsperre: Anonyme Anrufer aktiviert"
          : "Rufsperre: Anonyme Anrufer deaktiviert";
      } else if (action === "router_port_forward_https") {
        toastMsg = payload.on ? "HTTPS-Portfreigabe aktiviert" : "HTTPS-Portfreigabe gesperrt";
      } else if (action === "wallbox_start") {
        toastMsg = "Ladevorgang gestartet";
      } else if (action === "wallbox_stop") {
        toastMsg = "Ladevorgang gestoppt";
      } else if (action === "wallbox_force") {
        toastMsg = "Sofortladen aktiviert";
      } else if (action === "pc_wake") {
        toastMsg = "Wake-on-LAN Paket gesendet";
      } else if (action === "pc_standby") {
        toastMsg = "PC wird in Standby geschaltet";
      } else if (action === "pc_shutdown") {
        toastMsg = "PC wird heruntergefahren";
      } else if (action === "fronius_calibration_active") {
        toastMsg = payload.on
          ? "BYD-Kalibrierungsladung gestartet"
          : "BYD-Kalibrierungsladung gestoppt";
      } else if (action === "fronius_calibration_auto") {
        toastMsg = payload.on
          ? "Monatliche Kalibrierungs-Automatik aktiviert"
          : "Monatliche Kalibrierungs-Automatik deaktiviert";
      } else if (action === "fronius_discharge_block") {
        toastMsg = payload.on
          ? "Entladesperre aktiviert (Akku halten)"
          : "Entladesperre deaktiviert";
      } else if (action === "fronius_min_reserve") {
        toastMsg = `Notstrom-Mindestreserve auf ${payload.value} % gesetzt`;
      } else if (action === "fronius_soc_auto_config") {
        if (payload.notify_enabled !== undefined) {
          toastMsg = payload.notify_enabled
            ? "🔔 Push-Benachrichtigung aktiviert"
            : "🔕 Push-Benachrichtigung deaktiviert";
        } else if (payload.on !== undefined) {
          toastMsg = payload.on
            ? "PV-Reserve-Automatik aktiviert (06:00 & 17:00 Uhr)"
            : "PV-Reserve-Automatik deaktiviert";
        } else if (payload.value !== undefined) {
          toastMsg = `Max. Winter-Notstromreserve auf ${payload.value} % gesetzt`;
        }
      } else if (action === "fronius_soc_auto_run") {
        toastMsg = "PV-Reserve-Automatik ausgeführt";
      } else if (action === "vitocal_history_sync") {
        toastMsg = "ViCare-Archiv aktualisiert";
      } else if (action === "shelly_reboot") {
        toastMsg = "Shelly wird neu gestartet…";
      } else if (action === "shelly_update") {
        toastMsg = "Shelly Firmware-Update gestartet";
      }

      if (action === "shelly_reboot" || action === "shelly_update") {
        const targetId = activeDetailDeviceId;
        const dev = state.devices.find((d) => d.id === targetId);
        if (dev) {
          const isUpd = action === "shelly_update";
          const fw = (dev.extra && dev.extra.fw) || {};
          const safetyWarn =
            (dev.safety_mode || "normal") !== "normal"
              ? " Achtung: Für dieses Gerät ist ein Schaltschutz aktiv – beim Neustart kann das Relais kurz schalten."
              : "";
          openConfirmModal({
            title: isUpd
              ? `Shelly-Update (${fw.latest || "Stable"}) starten?`
              : "Shelly neu starten?",
            subtitle: dev.name,
            message: isUpd
              ? `Offizielles Stable-Firmware-Update (${fw.installed || "?"} → ${fw.latest || "neu"}) für „${dev.name}“ starten? Das Gerät startet dabei kurz neu.${safetyWarn}`
              : `„${dev.name}“ jetzt lokal neu starten? Die Verbindung ist für ca. 10–15 Sekunden unterbrochen.${safetyWarn}`,
            okLabel: isUpd ? "Ja, Update starten" : "Ja, neu starten",
            onConfirm: async () => {
              await sendDeviceControl(targetId, payload, { toastMsg });
            },
          });
          return;
        }
      }

      if (action === "fronius_soc_auto_run") {
        const targetId = activeDetailDeviceId;
        const dev = state.devices.find((d) => d.id === targetId);
        if (dev) {
          if ((dev.safety_mode || "normal") === "readonly") {
            showToast(`${dev.name}: Schaltschutz aktiv (Nur Messen)`, "info");
            return;
          }
          const sa = (dev.extra && dev.extra.soc_auto) || {};
          const tgt = typeof sa.target_min_soc === "number" ? sa.target_min_soc : sa.winter_reserve_pct || 70;
          const resKwh = typeof sa.reserve_kwh === "number" ? sa.reserve_kwh.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) : "–";
          openConfirmModal({
            title: "PV-Reserve-Automatik jetzt anwenden?",
            subtitle: dev.name,
            message: `Berechnetes Ladefenster „Manuell (${tgt} % – 100 %, ca. ${resKwh} kWh Notstromreserve)“ jetzt am GEN24 prüfen & übernehmen? (Bei identischem Wert wird kein Flash-Schreibvorgang ausgelöst.)`,
            okLabel: "Ja, anwenden",
            onConfirm: async () => {
              await sendDeviceControl(targetId, payload, {
                toastMsg: `PV-Reserve-Automatik angewendet (${tgt}–100 %)`,
              });
              froniusSocDraft = null;
            },
          });
          return;
        }
      }

      // FRITZ!Box safety confirmations (Reboot, Reconnect, Main Wi-Fi OFF, Anonymous Call Block, HTTPS Port)
      if (
        action === "router_reboot" ||
        action === "router_reconnect" ||
        ((action === "router_wifi_24" || action === "router_wifi_5") && payload.on === false) ||
        action === "router_call_deflection_1" ||
        action === "router_port_forward_https"
      ) {
        const targetId = activeDetailDeviceId;
        const dev = state.devices.find((d) => d.id === targetId);
        if (dev) {
          if ((dev.safety_mode || "normal") === "readonly") {
            showToast(`${dev.name}: Schaltschutz aktiv (Nur Messen)`, "info");
            return;
          }
          const devExtra = dev.extra || {};
          const httpsHost = devExtra.port_forward_https_host || "gmeini-ha.duckdns.org";
          const pfTarget = devExtra.port_forward_https_target || "Home Assistant";
          const pfExtPort = devExtra.port_forward_https_ext_port || 443;
          let title = "Sicherheitsabfrage";
          let msg = "";
          let okLabel = "Ja, ausführen";
          if (action === "router_reboot") {
            title = "FRITZ!Box neu starten?";
            msg = "Internet, WLAN und Telefon sind für ca. 2–3 Minuten unterbrochen. Wirklich neu starten?";
            okLabel = "Ja, neu starten";
          } else if (action === "router_reconnect") {
            title = "Internet neu verbinden?";
            msg = "Die Internetverbindung wird kurz getrennt und neu aufgebaut (neue Verbindung). Fortfahren?";
            okLabel = "Ja, neu verbinden";
          } else if (action === "router_wifi_24" || action === "router_wifi_5") {
            const band = action === "router_wifi_24" ? "2,4 GHz" : "5 GHz";
            title = `Haupt-WLAN (${band}) ausschalten?`;
            msg = `Möchtest du das ${band}-WLAN wirklich ausschalten? Verbundene Geräte verlieren dabei die WLAN-Verbindung.`;
            okLabel = "Ja, ausschalten";
          } else if (action === "router_port_forward_https") {
            title = payload.on ? "HTTPS-Portfreigabe aktivieren?" : "HTTPS-Portfreigabe sperren?";
            msg = payload.on
              ? `Möchtest du die HTTPS-Portfreigabe (Port ${pfExtPort} → ${pfTarget}) für den Fernzugriff über ${httpsHost} wirklich aktivieren?`
              : `Achtung: Wenn du die HTTPS-Portfreigabe sperrst, ist Home Assistant von außen über ${httpsHost} nicht mehr erreichbar (Zugriff dann nur noch im Heimnetz oder per WireGuard-VPN). Wirklich sperren?`;
            okLabel = payload.on ? "Ja, aktivieren" : "Ja, sperren";
          } else {
            title = payload.on
              ? "Rufsperre für anonyme Anrufer aktivieren?"
              : "Rufsperre für anonyme Anrufer deaktivieren?";
            msg = payload.on
              ? "Eingehende Anrufe mit unterdrückter Rufnummer werden künftig direkt abgewiesen."
              : "Eingehende Anrufe mit unterdrückter Rufnummer klingeln wieder normal durch.";
            okLabel = payload.on ? "Ja, aktivieren" : "Ja, deaktivieren";
          }
          openConfirmModal({
            title,
            subtitle: dev.name,
            message: msg,
            okLabel,
            onConfirm: () => sendDeviceControl(targetId, payload, { toastMsg }),
          });
          return;
        }
      }

      // Fronius / BYD guards: calibration lock on Entladesperre + confirm before starting calibration
      if (
        action === "fronius_calibration_active" ||
        action === "fronius_calibration_auto" ||
        action === "fronius_discharge_block" ||
        action === "fronius_min_reserve"
      ) {
        const targetId = activeDetailDeviceId;
        const dev = state.devices.find((d) => d.id === targetId);
        if (dev) {
          if ((dev.safety_mode || "normal") === "readonly") {
            showToast(`${dev.name}: Schaltschutz aktiv (Nur Messen)`, "info");
            return;
          }
          if (action === "fronius_discharge_block" && btn.dataset.calLocked === "1") {
            showToast(
              "Entladesperre ist während aktiver BYD-Kalibrierung gesperrt.",
              "info"
            );
            return;
          }
          if (action === "fronius_calibration_active" && payload.on === true) {
            openConfirmModal({
              title: "Kalibrierung starten?",
              subtitle: `${dev.name} · BYD HVS 3-Stufen-Ladung`,
              message:
                "Möchtest du jetzt die 3-Stufen-Kalibrierungsladung für den BYD-Speicher starten? (Netzladung und Entladesperre werden automatisch gesteuert.)",
              okLabel: "Ja, starten",
              onConfirm: () => sendDeviceControl(targetId, payload, { toastMsg }),
            });
            return;
          }
        }
      }

      // Enforce Schaltschutz & Shutdown confirmation for ha_pc
      if (action === "pc_wake" || action === "pc_standby" || action === "pc_shutdown") {
        const targetId = activeDetailDeviceId;
        const dev = state.devices.find((d) => d.id === targetId);
        if (dev) {
          if (action === "pc_shutdown" && btn.dataset.pcShutdownMissing === "1") {
            showToast(
              "Herunterfahren ist in HA noch nicht eingerichtet (rest_command.keller_pc_shutdown).",
              "info"
            );
            return;
          }
          const pcSafety = dev.safety_mode || "normal";
          if (pcSafety === "readonly") {
            showToast(`${dev.name}: Schaltschutz aktiv (Nur Messen)`, "info");
            return;
          }
          if (action === "pc_shutdown" || pcSafety === "confirm") {
            const actionText =
              action === "pc_shutdown"
                ? "wirklich komplett herunterfahren"
                : action === "pc_standby"
                  ? "wirklich in den Standby schalten"
                  : "wirklich per Wake-on-LAN aufwecken";
            const okText =
              action === "pc_shutdown"
                ? "Ja, herunterfahren"
                : action === "pc_standby"
                  ? "Ja, Standby"
                  : "Ja, aufwecken";
            openConfirmModal({
              title: "Sicherheitsabfrage",
              subtitle: `${dev.name} · ${dev.room || "Computer"}`,
              message: `Möchtest du „${dev.name}“ ${actionText}?`,
              okLabel: okText,
              onConfirm: () => sendDeviceControl(targetId, payload, { toastMsg }),
            });
            return;
          }
        }
      }

      // Enforce per-output Schaltschutz (Normal / Bestätigen / Nur Messen) for Bluetti AC & DC
      if (action === "powerstation_ac" || action === "powerstation_dc") {
        const targetId = activeDetailDeviceId;
        const dev = state.devices.find((d) => d.id === targetId);
        if (dev) {
          const isAc = action === "powerstation_ac";
          const outSafety =
            (isAc ? dev.ac_safety_mode : dev.dc_safety_mode) || dev.safety_mode || "normal";
          const outLabel = isAc ? "AC-Steckdosen (230 V)" : "DC-Ausgänge (12 V / USB)";
          if (outSafety === "readonly") {
            showToast(`${outLabel}: Schaltschutz aktiv (Nur Messen)`, "info");
            return;
          }
          if (outSafety === "confirm") {
            const turningOff = payload.on === false;
            const verb = turningOff ? "ausschalten" : "einschalten";
            const ex = dev.extra || {};
            const liveW = isAc ? ex.ac_power_w : ex.dc_power_w;
            const loadHint =
              turningOff && typeof liveW === "number" && liveW > 0
                ? ` (Aktuelle Last: ${formatPower(liveW)})`
                : "";
            openConfirmModal({
              title: "Sicherheitsabfrage",
              subtitle: `${dev.name} · ${outLabel}`,
              message: `Möchtest du die ${outLabel} wirklich ${verb}?${loadHint}`,
              okLabel: turningOff ? "Ja, ausschalten" : "Ja, einschalten",
              onConfirm: () => sendDeviceControl(targetId, payload, { toastMsg }),
            });
            return;
          }
        }
      }

      // Debounce rapid +/- taps on slow Bluetooth/climate thermostats (e.g. Shelly BLU TRV)
      if (action === "climate_temperature" || action === "water_heater_temperature") {
        const targetId = activeDetailDeviceId;
        const dev = state.devices.find((d) => d.id === targetId);
        if (dev) {
          hapticTap();
          dev.extra = dev.extra || {};
          if (action === "climate_temperature" && typeof payload.temperature === "number") {
            dev.extra.target_temp = payload.temperature;
          } else if (action === "water_heater_temperature" && typeof payload.ww_temperature === "number") {
            dev.extra.ww_target_temp = payload.ww_temperature;
          }
          renderDetailModal(dev);
          renderDevices();
        }
        const key = `${targetId}:${action}`;
        if (tempControlDebounceTimers.has(key)) {
          window.clearTimeout(tempControlDebounceTimers.get(key));
        }
        const timerId = window.setTimeout(() => {
          tempControlDebounceTimers.delete(key);
          const degVal =
            action === "climate_temperature" ? payload.temperature : payload.ww_temperature;
          const degStr =
            typeof degVal === "number"
              ? `${degVal.toLocaleString("de-DE", { maximumFractionDigits: 1 })} °C`
              : "";
          sendDeviceControl(targetId, payload, {
            toastMsg: degStr ? `Soll-Temperatur ${degStr} gesendet` : "",
          });
        }, 600);
        tempControlDebounceTimers.set(key, timerId);
        return;
      }

      sendDeviceControl(activeDetailDeviceId, payload, { toastMsg });
    });

    // Live label preview while dragging sliders
    elDetailBody.addEventListener("input", (event) => {
      const bkInput = event.target.closest("[data-ha-bk-field]");
      if (bkInput) {
        const draft = ensureHaBackupDraft();
        const f = bkInput.dataset.haBkField;
        if (f === "time") {
          draft.time = String(bkInput.value || "03:00");
          haBackupDirty = true;
        } else if (f === "max_local_backups" || f === "max_drive_backups") {
          const val = Number(bkInput.value);
          if (Number.isFinite(val) && val >= 1) {
            draft[f] = Math.round(val);
            haBackupDirty = true;
          }
        }
        return;
      }
      const range = event.target.closest("[data-ctrl-range]");
      if (!range) return;
      const kind = range.dataset.ctrlRange;
      if (kind === "brightness") {
        const el = document.getElementById("detail-brightness-val");
        if (el) el.textContent = `${range.value} %`;
      } else if (kind === "color_temp") {
        const el = document.getElementById("detail-kelvin-val");
        if (el) el.textContent = `${range.value} K`;
      } else if (kind === "white") {
        const el = document.getElementById("detail-white-val");
        if (el) el.textContent = `${Math.round((Number(range.value) / 255) * 100)} %`;
      } else if (kind === "wallbox_current") {
        const el = document.getElementById("detail-current-val");
        if (el) el.textContent = `${range.value} A`;
      }
    });

    // Send command on release of sliders or color picker
    elDetailBody.addEventListener("change", (event) => {
      if (!activeDetailDeviceId) return;
      const bkField = event.target.closest("[data-ha-bk-field]");
      if (bkField) {
        const draft = ensureHaBackupDraft();
        const f = bkField.dataset.haBkField;
        if (f === "enabled") {
          draft.enabled = Boolean(bkField.checked);
        } else if (f === "interval") {
          draft.interval = bkField.value === "monthly" ? "monthly" : "weekly";
        } else if (f === "weekday") {
          draft.weekday = String(bkField.value || "monday");
        } else if (f === "day_of_month") {
          draft.day_of_month = Math.max(1, Math.min(28, Number(bkField.value || 1)));
        } else if (f === "time") {
          draft.time = String(bkField.value || "03:00");
        } else if (f === "max_local_backups") {
          draft.max_local_backups = Math.max(1, Math.min(20, Number(bkField.value || 2)));
        } else if (f === "max_drive_backups") {
          draft.max_drive_backups = Math.max(1, Math.min(30, Number(bkField.value || 5)));
        }
        haBackupDirty = true;
        if (f === "enabled" || f === "interval") {
          const curDev = state.devices.find(
            (d) => d.id === activeDetailDeviceId && d.type === "ha_system"
          );
          if (curDev) renderDetailModal(curDev);
        }
        return;
      }
      const range = event.target.closest("[data-ctrl-range]");
      if (range) {
        const kind = range.dataset.ctrlRange;
        if (kind === "brightness") {
          const bPayload = {
            action: "set_brightness",
            brightness: Number(range.value),
          };
          if (range.dataset.ctrlMode) {
            bPayload.mode = range.dataset.ctrlMode;
          }
          sendDeviceControl(activeDetailDeviceId, bPayload);
        } else if (kind === "color_temp") {
          sendDeviceControl(activeDetailDeviceId, {
            action: "set_color_temp",
            color_temp: Number(range.value),
          });
        } else if (kind === "white") {
          sendDeviceControl(activeDetailDeviceId, {
            action: "set_white",
            white: Number(range.value),
          });
        } else if (kind === "wallbox_current") {
          sendDeviceControl(activeDetailDeviceId, {
            action: "wallbox_current",
            current_a: Number(range.value),
          });
        }
        return;
      }

      const picker = event.target.closest("[data-ctrl-color-picker]");
      if (picker) {
        sendDeviceControl(activeDetailDeviceId, {
          action: "set_rgb",
          rgb: hexToRgb(picker.value),
        });
      }
    });
  }

  function handleTileInteraction(target) {
    const haWebBtn = target.closest(".ha-web-btn");
    if (haWebBtn) {
      const url = haWebBtn.dataset.webUrl || "https://gmeini-ha.duckdns.org/";
      window.open(url, "_blank", "noopener,noreferrer");
      hapticTap();
      return;
    }
    const detailBtn = target.closest(".detail-btn");
    if (detailBtn) {
      const dev = state.devices.find((d) => d.id === detailBtn.dataset.detailId);
      if (dev) {
        if (dev.type === "ha_caretaker") openCaretakerModal();
        else openDetailModal(dev);
      }
      return;
    }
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

    if (device.type === "ha_caretaker") {
      openCaretakerModal();
    } else if (isCamera(device)) {
      openCameraModal(device, { isDoorbell: false });
    } else if (opensDetailDirectly(device)) {
      openDetailModal(device);
    } else if (isSwitchable(device)) {
      requestToggleDevice(device);
    } else if (device.web_url) {
      window.open(device.web_url, "_blank", "noopener,noreferrer");
    } else if (!state.familyMode) {
      openEditModal(device.id);
    }
  }

  // Dual-Mode Long-Press Engine:
  // - Family Mode: 460 ms long-press on rich tiles opens Detail Control Sheet
  // - Edit Mode: 240 ms long-press on any tile starts Touch/Mouse Drag-&-Drop reordering
  let longPressResetTimer = null;

  function armSuppressNextClick() {
    longPressTriggered = true;
    window.clearTimeout(longPressResetTimer);
    longPressResetTimer = window.setTimeout(() => {
      longPressTriggered = false;
      longPressResetTimer = null;
    }, 300);
  }

  function cancelPendingLongPress() {
    if (longPressTimer) {
      window.clearTimeout(longPressTimer);
      longPressTimer = null;
    }
  }

  function getGridDeviceIds() {
    return Array.from(elDeviceGrid.querySelectorAll(".device-tile"))
      .map((el) => el.dataset.deviceId)
      .filter(Boolean);
  }

  function updateDragGhostPosition() {
    if (!dragState || !dragState.active || !dragState.ghost) return;
    const dx = dragState.lastX - dragState.startX;
    const dy = dragState.lastY - dragState.startY;
    dragState.ghost.style.transform = `translate3d(${dx}px, ${dy}px, 0) scale(1.04)`;
  }

  function trySwapDraggedTile(clientX, clientY) {
    if (!dragState || !dragState.active || !dragState.tile) return;
    const now = Date.now();
    if (now - dragState.lastSwapTs < 45) return;

    const elements = document.elementsFromPoint(clientX, clientY);
    let targetTile = null;
    for (const el of elements) {
      if (el.classList && el.classList.contains("drag-ghost")) continue;
      const candidate = el.closest ? el.closest(".device-tile") : null;
      if (
        candidate &&
        candidate !== dragState.tile &&
        candidate.parentElement === elDeviceGrid &&
        !candidate.classList.contains("drag-ghost")
      ) {
        targetTile = candidate;
        break;
      }
    }
    if (!targetTile) return;

    // In "Alle" view with "★ Favoriten oben" enabled, keep swaps inside the same group
    // so tiles never visually jump back after dropping.
    if (state.activeFilter === "all" && state.pinFavorites) {
      const targetDev = state.devices.find((d) => d.id === targetTile.dataset.deviceId);
      if (targetDev && Boolean(targetDev.favorite) !== dragState.isFavorite) {
        return;
      }
    }

    const tiles = Array.from(elDeviceGrid.children);
    const placeholderIdx = tiles.indexOf(dragState.tile);
    const targetIdx = tiles.indexOf(targetTile);
    if (placeholderIdx < 0 || targetIdx < 0 || placeholderIdx === targetIdx) return;

    if (placeholderIdx < targetIdx) {
      targetTile.after(dragState.tile);
    } else {
      targetTile.before(dragState.tile);
    }
    dragState.lastSwapTs = now;
    try {
      if (navigator.vibrate) navigator.vibrate(8);
    } catch (_err) {
      // Ignore
    }
  }

  function runDragAutoScroll() {
    if (!dragState || !dragState.active) return;
    const edge = 76;
    const y = dragState.lastY;
    let delta = 0;
    if (y < edge) {
      delta = -Math.ceil(((edge - y) / edge) * 14);
    } else if (y > window.innerHeight - edge) {
      delta = Math.ceil(((y - (window.innerHeight - edge)) / edge) * 14);
    }
    if (delta !== 0) {
      window.scrollBy(0, delta);
      trySwapDraggedTile(dragState.lastX, dragState.lastY);
    }
    dragState.scrollRaf = window.requestAnimationFrame(runDragAutoScroll);
  }

  function activateTileDrag() {
    if (!dragState || dragState.active) return;
    const tile = dragState.tile;
    if (!tile || !tile.isConnected) {
      dragState = null;
      return;
    }

    const rect = tile.getBoundingClientRect();
    const ghost = tile.cloneNode(true);
    ghost.classList.remove("drag-placeholder");
    ghost.classList.add("drag-ghost");
    ghost.style.left = `${rect.left}px`;
    ghost.style.top = `${rect.top}px`;
    ghost.style.width = `${rect.width}px`;
    ghost.style.height = `${rect.height}px`;
    ghost.style.transform = "translate3d(0, 0, 0) scale(1.04)";
    ghost.setAttribute("aria-hidden", "true");
    document.body.appendChild(ghost);

    tile.classList.add("drag-placeholder");
    document.body.classList.add("is-dragging");

    dragState.active = true;
    dragState.ghost = ghost;
    dragState.initialIds = getGridDeviceIds();
    dragState.lastSwapTs = 0;
    armSuppressNextClick();

    try {
      if (navigator.vibrate) navigator.vibrate(25);
    } catch (_err) {
      // Ignore
    }
    try {
      tile.setPointerCapture(dragState.pointerId);
    } catch (_err) {
      // Ignore unsupported capture
    }

    updateDragGhostPosition();
    dragState.scrollRaf = window.requestAnimationFrame(runDragAutoScroll);
  }

  function finishTileDrag(commitOrder) {
    cancelPendingLongPress();
    if (!dragState) return;

    const current = dragState;
    dragState = null;

    if (current.scrollRaf) {
      window.cancelAnimationFrame(current.scrollRaf);
    }
    if (current.ghost && current.ghost.parentElement) {
      current.ghost.remove();
    }
    if (current.tile) {
      current.tile.classList.remove("drag-placeholder");
      try {
        if (current.tile.hasPointerCapture(current.pointerId)) {
          current.tile.releasePointerCapture(current.pointerId);
        }
      } catch (_err) {
        // Ignore
      }
    }
    document.body.classList.remove("is-dragging");

    if (!current.active) return;

    armSuppressNextClick();
    const finalIds = getGridDeviceIds();
    const changed =
      commitOrder &&
      finalIds.length === current.initialIds.length &&
      finalIds.some((id, idx) => id !== current.initialIds[idx]);

    const hadDeferredRender = pendingRenderAfterDrag;
    pendingRenderAfterDrag = false;

    if (changed) {
      persistDeviceOrder(finalIds);
    } else if (hadDeferredRender || !commitOrder) {
      renderDevices();
    }
  }

  elDeviceGrid.addEventListener("pointerdown", (event) => {
    if (event.pointerType === "mouse" && event.button !== 0) return;
    if (
      event.target.closest(".detail-btn") ||
      event.target.closest(".fav-btn") ||
      event.target.closest(".edit-btn")
    ) {
      return;
    }
    const tile = event.target.closest(".device-tile");
    if (!tile) return;
    const device = state.devices.find((d) => d.id === tile.dataset.deviceId);
    if (!device) return;

    longPressTriggered = false;
    cancelPendingLongPress();

    // Edit Mode: Drag-&-Drop reordering via long-press (240 ms)
    if (canReorderInCurrentView() && elDeviceGrid.children.length > 1) {
      dragState = {
        active: false,
        tile,
        deviceId: device.id,
        isFavorite: Boolean(device.favorite),
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        lastX: event.clientX,
        lastY: event.clientY,
        ghost: null,
        initialIds: [],
        scrollRaf: null,
        lastSwapTs: 0,
      };
      longPressTimer = window.setTimeout(() => {
        longPressTimer = null;
        activateTileDrag();
      }, 240);
      return;
    }

    // Family Mode (or non-reorderable views): Long-press opens Detail Control Sheet
    if (!hasRichControls(device)) return;
    const startX = event.clientX;
    const startY = event.clientY;
    dragState = {
      active: false,
      detailOnly: true,
      pointerId: event.pointerId,
      startX,
      startY,
    };
    longPressTimer = window.setTimeout(() => {
      longPressTimer = null;
      dragState = null;
      armSuppressNextClick();
      hapticTap();
      openDetailModal(device);
    }, 460);
  });

  window.addEventListener("pointermove", (event) => {
    if (!dragState || event.pointerId !== dragState.pointerId) return;

    if (!dragState.active) {
      const dist = Math.hypot(
        event.clientX - dragState.startX,
        event.clientY - dragState.startY
      );
      if (dist > 10) {
        cancelPendingLongPress();
        dragState = null;
      }
      return;
    }

    dragState.lastX = event.clientX;
    dragState.lastY = event.clientY;
    updateDragGhostPosition();
    trySwapDraggedTile(event.clientX, event.clientY);
  });

  window.addEventListener("pointerup", (event) => {
    if (!dragState || event.pointerId !== dragState.pointerId) return;
    finishTileDrag(true);
  });

  window.addEventListener("pointercancel", (event) => {
    if (!dragState || event.pointerId !== dragState.pointerId) return;
    finishTileDrag(false);
  });

  // Prevent mobile page scrolling while dragging a tile
  window.addEventListener(
    "touchmove",
    (event) => {
      if (dragState && dragState.active) {
        event.preventDefault();
      }
    },
    { passive: false }
  );

  // Prevent long-press browser context menu on tiles in Edit Mode
  elDeviceGrid.addEventListener("contextmenu", (event) => {
    if ((dragState && !dragState.detailOnly) || canReorderInCurrentView()) {
      event.preventDefault();
    }
  });

  elDeviceGrid.addEventListener("click", (event) => {
    if (longPressTriggered) {
      longPressTriggered = false;
      window.clearTimeout(longPressResetTimer);
      longPressResetTimer = null;
      return;
    }
    handleTileInteraction(event.target);
  });

  elDeviceGrid.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const tile = event.target.closest(".device-tile");
    if (
      !tile ||
      event.target.closest(".detail-btn") ||
      event.target.closest(".edit-btn") ||
      event.target.closest(".fav-btn")
    ) {
      return;
    }
    event.preventDefault();
    handleTileInteraction(tile);
  });

  // ============================================================================
  // Horizontal Swipe Gesture: Circular View/Room Switching (Wrap-around)
  // ============================================================================
  const elMainContent = document.querySelector(".main-content");
  let viewSwipeAnimTimer = null;

  function hasOpenOverlay() {
    return Boolean(
      document.querySelector(
        ".modal-backdrop:not(.hidden), .nav-drawer-backdrop:not(.hidden)"
      )
    );
  }

  function hasHorizontalScrollAncestor(target) {
    let el = target instanceof Element ? target : null;
    while (el && el !== document.body && el !== document.documentElement) {
      if (
        el.matches(
          ".top-bar, .energy-bar, .voice-fab, input, textarea, select, [data-no-swipe]"
        )
      ) {
        return true;
      }
      if (el.scrollWidth > el.clientWidth + 6) {
        const ox = window.getComputedStyle(el).overflowX;
        if (ox === "auto" || ox === "scroll") {
          return true;
        }
      }
      el = el.parentElement;
    }
    return false;
  }

  function getSwipeableViews() {
    const views = [];
    const hasFavs = state.devices.some((d) => d.visible && Boolean(d.favorite));
    if (hasFavs || state.activeFilter === "favorites") {
      views.push("favorites");
    }
    views.push("all");
    const rooms = computeRooms();
    for (const room of rooms) {
      views.push(`room:${room}`);
    }
    return views;
  }

  function switchViewBySwipe(delta) {
    const views = getSwipeableViews();
    if (views.length < 2) return false;

    const curIdx = views.indexOf(state.activeFilter);
    let nextIdx;
    if (curIdx < 0) {
      nextIdx = delta > 0 ? 0 : views.length - 1;
    } else {
      nextIdx = (curIdx + delta + views.length) % views.length;
    }

    const nextFilter = views[nextIdx];
    if (nextFilter === state.activeFilter) return false;

    state.activeFilter = nextFilter;
    renderFilterPills();
    renderDevices();

    if (window.scrollY > 40) {
      window.scrollTo({ top: 0, behavior: "instant" });
    }

    hapticTap();

    const animTarget = elMainContent || elDeviceGrid;
    if (animTarget) {
      if (viewSwipeAnimTimer) {
        window.clearTimeout(viewSwipeAnimTimer);
        viewSwipeAnimTimer = null;
      }
      animTarget.classList.remove("swipe-enter-from-right", "swipe-enter-from-left");
      // Force reflow so rapid consecutive swipes re-trigger the transition cleanly
      void animTarget.offsetWidth;
      animTarget.classList.add(
        delta > 0 ? "swipe-enter-from-right" : "swipe-enter-from-left"
      );
      viewSwipeAnimTimer = window.setTimeout(() => {
        animTarget.classList.remove("swipe-enter-from-right", "swipe-enter-from-left");
        viewSwipeAnimTimer = null;
      }, 240);
    }

    if (elHeaderViewTitle) {
      elHeaderViewTitle.classList.remove("view-title-pop");
      void elHeaderViewTitle.offsetWidth;
      elHeaderViewTitle.classList.add("view-title-pop");
    }
    return true;
  }

  let viewSwipe = null;

  function resetSwipePreview(animated) {
    if (!elMainContent) return;
    if (animated) {
      elMainContent.style.transition = "transform 0.18s ease-out, opacity 0.18s ease-out";
      elMainContent.style.transform = "";
      elMainContent.style.opacity = "";
      window.setTimeout(() => {
        if (!viewSwipe || !viewSwipe.horizontal) {
          elMainContent.style.transition = "";
        }
      }, 190);
    } else {
      elMainContent.style.transition = "";
      elMainContent.style.transform = "";
      elMainContent.style.opacity = "";
    }
  }

  document.addEventListener(
    "touchstart",
    (event) => {
      if (event.touches.length !== 1) {
        if (viewSwipe && viewSwipe.horizontal) resetSwipePreview(false);
        viewSwipe = null;
        return;
      }
      if (
        hasOpenOverlay() ||
        document.body.classList.contains("is-dragging") ||
        (dragState && dragState.active)
      ) {
        viewSwipe = null;
        return;
      }
      const touch = event.touches[0];
      // Leave outermost 24 px edges free for Android's system Back gesture
      const edgeGuard = 24;
      if (
        touch.clientX < edgeGuard ||
        touch.clientX > window.innerWidth - edgeGuard
      ) {
        viewSwipe = null;
        return;
      }
      if (hasHorizontalScrollAncestor(event.target)) {
        viewSwipe = null;
        return;
      }
      viewSwipe = {
        startX: touch.clientX,
        startY: touch.clientY,
        lastX: touch.clientX,
        lastY: touch.clientY,
        startTime: Date.now(),
        horizontal: false,
        aborted: false,
      };
    },
    { passive: true }
  );

  document.addEventListener(
    "touchmove",
    (event) => {
      if (!viewSwipe || viewSwipe.aborted) return;
      if (
        event.touches.length !== 1 ||
        document.body.classList.contains("is-dragging") ||
        (dragState && dragState.active) ||
        hasOpenOverlay()
      ) {
        if (viewSwipe.horizontal) resetSwipePreview(false);
        viewSwipe = null;
        return;
      }

      const touch = event.touches[0];
      const dx = touch.clientX - viewSwipe.startX;
      const dy = touch.clientY - viewSwipe.startY;
      viewSwipe.lastX = touch.clientX;
      viewSwipe.lastY = touch.clientY;

      if (!viewSwipe.horizontal) {
        const dist = Math.hypot(dx, dy);
        if (dist < 14) return;
        if (Math.abs(dy) * 1.15 >= Math.abs(dx)) {
          // Vertical scroll intent -> abort swipe tracking
          viewSwipe.aborted = true;
          return;
        }
        if (Math.abs(dx) > Math.abs(dy) * 1.35) {
          viewSwipe.horizontal = true;
          // Cancel any pending long-press so a horizontal swipe never opens detail/drag
          cancelPendingLongPress();
          if (dragState && !dragState.active) {
            dragState = null;
          }
        } else {
          return;
        }
      }

      if (viewSwipe.horizontal && elMainContent) {
        const damped = Math.sign(dx) * Math.min(44, Math.abs(dx) * 0.3);
        const fade = Math.max(0.82, 1 - Math.abs(dx) / 520);
        elMainContent.style.transition = "none";
        elMainContent.style.transform = `translate3d(${damped.toFixed(1)}px, 0, 0)`;
        elMainContent.style.opacity = fade.toFixed(3);
      }
    },
    { passive: true }
  );

  function finishViewSwipe(cancelled) {
    if (!viewSwipe) return;
    const current = viewSwipe;
    viewSwipe = null;

    if (cancelled || current.aborted || !current.horizontal) {
      if (current.horizontal) resetSwipePreview(true);
      return;
    }

    const dx = current.lastX - current.startX;
    const dy = current.lastY - current.startY;
    const elapsed = Math.max(1, Date.now() - current.startTime);
    const absDx = Math.abs(dx);
    const absDy = Math.abs(dy);

    const committed =
      absDx > absDy * 1.35 &&
      (absDx >= 54 || (absDx >= 32 && elapsed < 260));

    if (committed) {
      resetSwipePreview(false);
      armSuppressNextClick();
      // Swipe left (dx < 0) -> next view; Swipe right (dx > 0) -> previous view
      switchViewBySwipe(dx < 0 ? 1 : -1);
    } else {
      resetSwipePreview(true);
    }
  }

  document.addEventListener("touchend", () => finishViewSwipe(false), { passive: true });
  document.addEventListener("touchcancel", () => finishViewSwipe(true), { passive: true });

  if (elEditSafetySegmented) {
    elEditSafetySegmented.addEventListener("click", (event) => {
      const opt = event.target.closest(".safety-opt");
      if (!opt) return;
      setSafetySelection(opt.dataset.safety || "normal");
    });
  }

  if (elEditAcSafetySegmented) {
    elEditAcSafetySegmented.addEventListener("click", (event) => {
      const opt = event.target.closest(".safety-opt");
      if (!opt) return;
      setAcSafetySelection(opt.dataset.acSafety || "normal");
    });
  }

  if (elEditDcSafetySegmented) {
    elEditDcSafetySegmented.addEventListener("click", (event) => {
      const opt = event.target.closest(".safety-opt");
      if (!opt) return;
      setDcSafetySelection(opt.dataset.dcSafety || "normal");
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

  // PIN Modal Listeners
  if (elPinCloseBtn) {
    elPinCloseBtn.addEventListener("click", closePinModal);
  }
  if (elPinBackdrop) {
    elPinBackdrop.addEventListener("click", (event) => {
      if (event.target === elPinBackdrop) closePinModal();
    });
  }
  if (elPinKeypad) {
    elPinKeypad.addEventListener("click", (event) => {
      const key = event.target.closest(".pin-key");
      if (!key) return;
      if (key.dataset.pinDigit !== undefined) {
        handlePinDigit(key.dataset.pinDigit);
      } else if (key.dataset.pinAction === "backspace") {
        handlePinBackspace();
      } else if (key.dataset.pinAction === "submit") {
        verifyPinInput({ silent: false });
      }
    });
  }

  // Camera Modal Listeners
  if (elCameraHelpBtn) {
    elCameraHelpBtn.addEventListener("click", () => {
      const nextOpen = elCameraHelpPanel ? elCameraHelpPanel.classList.contains("hidden") : false;
      setCameraHelpOpen(nextOpen);
      hapticTap();
    });
  }
  if (elCameraHelpPanel) {
    elCameraHelpPanel.addEventListener("click", (event) => {
      if (event.target.closest("[data-help-close]")) {
        setCameraHelpOpen(false);
        hapticTap();
      }
    });
  }
  if (elCameraCloseBtn) {
    elCameraCloseBtn.addEventListener("click", () => {
      if (isCameraFullscreen()) {
        setCameraFullscreen(false);
      } else {
        closeCameraModal();
      }
    });
  }
  if (elCameraBackdrop) {
    elCameraBackdrop.addEventListener("click", (event) => {
      if (event.target === elCameraBackdrop && !isCameraFullscreen()) {
        closeCameraModal();
      }
    });
  }
  if (elCameraFullscreenBtn) {
    elCameraFullscreenBtn.addEventListener("click", () => {
      hapticTap();
      setCameraFullscreen(!isCameraFullscreen());
    });
  }
  if (elCameraFullscreenStageBtn) {
    elCameraFullscreenStageBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      hapticTap();
      setCameraFullscreen(!isCameraFullscreen());
    });
  }
  if (elCameraFitBtn) {
    elCameraFitBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      if (!elCameraStage) return;
      const isCover = elCameraStage.classList.toggle("is-cover");
      elCameraFitBtn.textContent = isCover ? "⊡" : "⤢";
      showToast(isCover ? "Bild: Ausfüllen" : "Bild: Einpassen", "info");
    });
  }
  if (elCameraStage) {
    let lastStageTapTs = 0;
    let stageTapTimer = null;
    elCameraStage.addEventListener("click", (event) => {
      if (event.target.closest("button")) return;
      const now = Date.now();
      if (now - lastStageTapTs < 300) {
        if (stageTapTimer) {
          window.clearTimeout(stageTapTimer);
          stageTapTimer = null;
        }
        lastStageTapTs = 0;
        hapticTap();
        setCameraFullscreen(!isCameraFullscreen());
        return;
      }
      lastStageTapTs = now;
      if (isCameraFullscreen() && elCameraBackdrop) {
        stageTapTimer = window.setTimeout(() => {
          stageTapTimer = null;
          if (isCameraFullscreen()) {
            elCameraBackdrop.classList.toggle("fs-ui-hidden");
          }
        }, 280);
      }
    });
  }
  document.addEventListener("fullscreenchange", () => {
    if (!document.fullscreenElement) {
      if (isCameraFullscreen()) setCameraFullscreen(false, { skipNative: true });
      if (isRecordingsFullscreen()) setRecordingsFullscreen(false, { skipNative: true });
    }
  });
  if (elCameraMuteBtn) {
    elCameraMuteBtn.addEventListener("click", () => {
      if (!elCameraVideo) return;
      elCameraVideo.muted = !elCameraVideo.muted;
      elCameraVideo.volume = 1.0;
      if (!elCameraVideo.muted) {
        elCameraVideo.play().catch(() => {});
      }
      updateCameraMuteUi();
    });
  }
  if (elCameraReloadBtn) {
    elCameraReloadBtn.addEventListener("click", () => {
      if (state.activeCameraId) {
        startCameraWebRTC(state.activeCameraId, {
          startMuted: Boolean(elCameraVideo && elCameraVideo.muted),
        });
      }
    });
  }
  if (elCameraRecordBtn) {
    elCameraRecordBtn.addEventListener("click", () => {
      if (state.activeCameraId) {
        triggerManualRecording(state.activeCameraId);
      }
    });
  }
  if (elCameraOpenDoorBtn) {
    elCameraOpenDoorBtn.addEventListener("click", () => {
      if (!state.activeCameraDoorOpenerId) return;
      const targetName = state.activeCameraDoorOpenerName || "Haustüre";
      openConfirmModal({
        title: "Haustüre öffnen?",
        subtitle: "Sicherheitsabfrage",
        message: `Möchtest du „${targetName}“ jetzt wirklich öffnen?`,
        okLabel: "Ja, öffnen",
        onConfirm: executeOpenDoor,
      });
    });
  }

  // Recordings Gallery Listeners
  if (elRecordingsCloseBtn) {
    elRecordingsCloseBtn.addEventListener("click", closeRecordingsModal);
  }
  if (elRecordingsBackdrop) {
    elRecordingsBackdrop.addEventListener("click", (event) => {
      if (event.target === elRecordingsBackdrop && !isRecordingsFullscreen()) {
        closeRecordingsModal();
      }
    });
  }
  if (elRecordingsFullscreenBtn) {
    elRecordingsFullscreenBtn.addEventListener("click", () => {
      hapticTap();
      setRecordingsFullscreen(!isRecordingsFullscreen());
    });
  }
  if (elRecordingsFilterRow) {
    elRecordingsFilterRow.addEventListener("click", (event) => {
      const btn = event.target.closest("[data-rec-cam]");
      if (!btn) return;
      state.recordingsFilterCameraId = btn.dataset.recCam || "";
      loadRecordings();
    });
  }
  if (elRecordingsList) {
    elRecordingsList.addEventListener("click", (event) => {
      const btn = event.target.closest("[data-rec-file]");
      if (!btn) return;
      const item = state.recordings.find((r) => r.filename === btn.dataset.recFile);
      if (item) selectRecording(item);
    });
  }
  if (elRecordingsDeleteBtn) {
    elRecordingsDeleteBtn.addEventListener("click", deleteSelectedRecording);
  }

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
    if (!state.voiceTts) {
      stopSpeakingReply();
      showToast("Sprachausgabe deaktiviert", "info");
    } else {
      const bridge = getNativeAndroidBridge();
      if (bridge && typeof bridge.speak !== "function") {
        showToast(
          "Bitte im Menü kurz auf „Android-App aktualisieren“ tippen, um Sprachausgabe zu aktivieren.",
          "info"
        );
      } else {
        showToast("Sprachausgabe aktiviert", "info");
        speakReply("Sprachausgabe aktiviert.");
      }
    }
  });
  elVoiceInput.addEventListener("input", () => {
    if (isListening) {
      stopVoiceListening(true);
    }
  });
  elVoiceForm.addEventListener("submit", (event) => {
    event.preventDefault();
    if (isListening) {
      stopVoiceListening(true);
    }
    runVoiceCommand(elVoiceInput.value, false);
  });
  elVoiceChips.addEventListener("click", (event) => {
    const chip = event.target.closest(".voice-chip");
    if (!chip) return;
    if (isListening) {
      stopVoiceListening(true);
    }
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
    // Allow direct keyboard typing when PIN modal is open
    if (elPinBackdrop && !elPinBackdrop.classList.contains("hidden")) {
      if (event.key >= "0" && event.key <= "9") {
        event.preventDefault();
        handlePinDigit(event.key);
        return;
      }
      if (event.key === "Backspace") {
        event.preventDefault();
        handlePinBackspace();
        return;
      }
      if (event.key === "Enter") {
        event.preventDefault();
        verifyPinInput({ silent: false });
        return;
      }
      if (event.key === "Escape") {
        closePinModal();
        return;
      }
    }

    if (event.key !== "Escape") return;
    if (isRecordingsFullscreen()) {
      setRecordingsFullscreen(false);
    } else if (isCameraFullscreen()) {
      setCameraFullscreen(false);
    } else if (elAppHelpBackdrop && !elAppHelpBackdrop.classList.contains("hidden")) {
      closeAppHelpModal();
    } else if (!elConfirmBackdrop.classList.contains("hidden")) {
      closeConfirmModal();
    } else if (elDetailBackdrop && !elDetailBackdrop.classList.contains("hidden")) {
      closeDetailModal();
    } else if (elGaBackdrop && !elGaBackdrop.classList.contains("hidden")) {
      closeGoogleAssistantModal();
    } else if (elShellyFwBackdrop && !elShellyFwBackdrop.classList.contains("hidden")) {
      closeShellyFwModal();
    } else if (elCaretakerBackdrop && !elCaretakerBackdrop.classList.contains("hidden")) {
      closeCaretakerModal();
    } else if (elNavDrawerBackdrop && !elNavDrawerBackdrop.classList.contains("hidden")) {
      closeNavDrawer();
    } else if (elRecordingsBackdrop && !elRecordingsBackdrop.classList.contains("hidden")) {
      closeRecordingsModal();
    } else if (elCameraBackdrop && !elCameraBackdrop.classList.contains("hidden")) {
      closeCameraModal();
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

  if (elEnergyBar) {
    elEnergyBar.addEventListener("click", (event) => {
      const portalBtn = event.target.closest("[data-open-energy-portal]");
      if (portalBtn && typeof window.openEnergyPortal === "function") {
        hapticTap();
        window.openEnergyPortal(portalBtn.dataset.openEnergyPortal || "solar");
        return;
      }
      const btn = event.target.closest("[data-outdoor-device-id]");
      if (!btn) return;
      const dev = state.devices.find((d) => d.id === btn.dataset.outdoorDeviceId);
      if (dev) {
        hapticTap();
        openDetailModal(dev);
      }
    });
  }

  // Global bridge helpers for energy_portal.js
  window.__ohcShowToast = showToast;
  window.__ohcCloseDrawer = closeNavDrawer;
  window.__ohcRenderModalHelp = (modalKey) =>
    renderHelpPanelHtml(getModalHelpContent(modalKey), modalKey);

  if (elDetailBody) {
    elDetailBody.addEventListener("click", (event) => {
      const portalBtn = event.target.closest("[data-open-energy-portal]");
      if (portalBtn && typeof window.openEnergyPortal === "function") {
        event.stopPropagation();
        hapticTap();
        closeDetailModal();
        window.openEnergyPortal(portalBtn.dataset.openEnergyPortal || "solar");
      }
    });
  }

  // Native Android App Bridge Callbacks (OfflineHome.apk)
  window.__ohcNativeVoiceResult = (text) => {
    elVoiceMicBtn.classList.remove("listening");
    const cleaned = (text || "").trim();
    if (!cleaned) return;
    elVoiceInput.value = cleaned;
    runVoiceCommand(cleaned, false);
  };

  window.__ohcNativeVoiceError = (msg) => {
    elVoiceMicBtn.classList.remove("listening");
    if (msg) {
      setVoiceHint(msg);
    }
  };

  window.__ohcHandleNativeBack = () => {
    if (isRecordingsFullscreen()) {
      setRecordingsFullscreen(false);
      return true;
    }
    if (isCameraFullscreen()) {
      setCameraFullscreen(false);
      return true;
    }
    if (elPinBackdrop && !elPinBackdrop.classList.contains("hidden")) {
      closePinModal();
      return true;
    }
    if (!elConfirmBackdrop.classList.contains("hidden")) {
      closeConfirmModal();
      return true;
    }
    if (elDetailBackdrop && !elDetailBackdrop.classList.contains("hidden")) {
      closeDetailModal();
      return true;
    }
    if (elNavDrawerBackdrop && !elNavDrawerBackdrop.classList.contains("hidden")) {
      closeNavDrawer();
      return true;
    }
    if (elRecordingsBackdrop && !elRecordingsBackdrop.classList.contains("hidden")) {
      closeRecordingsModal();
      return true;
    }
    if (elCameraBackdrop && !elCameraBackdrop.classList.contains("hidden")) {
      closeCameraModal();
      return true;
    }
    if (!elVoiceBackdrop.classList.contains("hidden")) {
      closeVoiceModal();
      return true;
    }
    if (elGaBackdrop && !elGaBackdrop.classList.contains("hidden")) {
      closeGoogleAssistantModal();
      return true;
    }
    if (elShellyFwBackdrop && !elShellyFwBackdrop.classList.contains("hidden")) {
      closeShellyFwModal();
      return true;
    }
    if (elCaretakerBackdrop && !elCaretakerBackdrop.classList.contains("hidden")) {
      closeCaretakerModal();
      return true;
    }
    if (!elModalBackdrop.classList.contains("hidden")) {
      closeEditModal();
      return true;
    }
    return false;
  };

  // =========================================================================
  // Google Home Freigaben & Sicherheits-PIN (Hamburger -> App-Einstellungen, nur Bearbeitungsmodus)
  // =========================================================================
  let gaData = null;
  let gaLoading = false;
  let gaSaving = false;
  let gaDirty = false;
  let gaPinVisible = false;
  let gaDraftPin = "";
  const gaDraftExposed = new Set();
  const gaFilter = { search: "", category: "all", room: "", showSystem: false };
  const GA_CATEGORY_CHIPS = [
    { id: "all", label: "Alle" },
    { id: "lock", label: "🔒 Schlösser & Tore" },
    { id: "light", label: "💡 Lichter" },
    { id: "switch", label: "🔌 Schalter" },
    { id: "climate", label: "🌡️ Klima & Wasser" },
    { id: "scene_script", label: "🎬 Szenen & Scripts" },
    { id: "sensor_other", label: "📊 Sensoren / Sonstige" },
    { id: "exposed", label: "✅ Nur freigegebene" },
  ];

  function gaPinValid(pin) {
    return /^\d{4,6}$/.test(String(pin || ""));
  }

  function updateGaCountBadge() {
    if (!elGaCountBadge) return;
    const count = gaData ? gaDraftExposed.size : 0;
    elGaCountBadge.textContent = String(count);
    elGaCountBadge.classList.toggle("hidden", !gaData || count === 0);
  }

  function closeGoogleAssistantModal() {
    if (!elGaBackdrop) return;
    setModalHelpOpen("ga", false);
    elGaBackdrop.classList.add("hidden");
    document.body.style.overflow = "";
  }

  async function openGoogleAssistantModal() {
    if (state.familyMode) {
      showToast("Nur im Bearbeitungsmodus möglich.", "info");
      return;
    }
    if (!elGaBackdrop) return;
    closeNavDrawer();
    setModalHelpOpen("ga", false);
    elGaBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";
    renderGoogleAssistantModal();
    await loadGoogleAssistantConfig({ preserveDraft: gaDirty });
  }

  function applyGoogleAssistantData(data, { preserveDraft = false } = {}) {
    gaData = data || null;
    if (!preserveDraft) {
      gaDraftExposed.clear();
      (gaData?.entities || []).forEach((e) => {
        if (e.exposed && !e.blocked) gaDraftExposed.add(e.entity_id);
      });
      gaDraftPin = gaData?.pin || "";
      gaDirty = false;
    }
    updateGaCountBadge();
  }

  async function loadGoogleAssistantConfig({ preserveDraft = false } = {}) {
    if (state.familyMode || gaLoading) return;
    gaLoading = true;
    renderGoogleAssistantModal();
    try {
      const resp = await fetch("./api/google-assistant/config", { cache: "no-store" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      applyGoogleAssistantData(data, { preserveDraft });
    } catch (err) {
      showToast(`Google-Home-Freigaben konnten nicht geladen werden: ${err.message}`, "error");
    } finally {
      gaLoading = false;
      renderGoogleAssistantModal();
    }
  }

  function gaFilteredEntities() {
    const all = gaData?.entities || [];
    const q = gaFilter.search.trim().toLowerCase();
    return all.filter((e) => {
      const checked = gaDraftExposed.has(e.entity_id);
      if (e.is_system && !gaFilter.showSystem && !checked) return false;
      if (gaFilter.category === "exposed") {
        if (!checked) return false;
      } else if (gaFilter.category !== "all" && e.category !== gaFilter.category) {
        return false;
      }
      if (gaFilter.room && (e.room || "") !== gaFilter.room) return false;
      if (q) {
        const hay = [e.effective_name, e.ha_name, e.app_name, e.entity_id, e.room, ...(e.aliases || [])]
          .filter(Boolean)
          .join(" ")
          .toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function gaRowHtml(e) {
    const checked = gaDraftExposed.has(e.entity_id);
    const badges = [];
    if (e.pin_protected) {
      const pinLabel = e.pin_mode === "open" ? "🔒 PIN beim Öffnen" : "🔒 PIN-geschützt";
      const pinTitle = e.pin_mode === "open" ? "Öffnen nur mit PIN – Schließen ohne PIN" : "Entriegeln nur mit PIN";
      badges.push(`<span class="ga-badge ga-badge-lock" title="${pinTitle}">${pinLabel}</span>`);
    }
    if (e.blocked) badges.push(`<span class="ga-badge ga-badge-blocked">🛡️ Gesperrt (PIN-Pflicht über Tor/Tür-Gerät)</span>`);
    if (e.caution_reason) badges.push(`<span class="ga-badge ga-badge-caution" title="${escapeHtml(e.caution_reason)}">⚠️ Dauerverbraucher</span>`);
    if (e.is_system) badges.push(`<span class="ga-badge ga-badge-system">System</span>`);
    if (e.in_ha === false) badges.push(`<span class="ga-badge ga-badge-system">Nicht in HA gefunden</span>`);
    const meta = [
      e.room ? `<span class="ga-room-tag">📍 ${escapeHtml(e.room)}</span>` : "",
      `<code class="ga-eid">${escapeHtml(e.entity_id)}</code>`,
    ].filter(Boolean).join("");
    const haHint = e.name_source !== "ha" && e.ha_name && e.ha_name !== e.effective_name
      ? `<div class="ga-row-sub">HA: ${escapeHtml(e.ha_name)}</div>`
      : "";
    const blockedHint = e.blocked && e.blocked_reason
      ? `<div class="ga-row-sub ga-row-sub-blocked">${escapeHtml(e.blocked_reason)}</div>`
      : "";
    const cautionHint = e.caution_reason && checked
      ? `<div class="ga-row-sub ga-row-sub-caution">${escapeHtml(e.caution_reason)}</div>`
      : "";
    const aliasHint = (e.aliases || []).length
      ? `<div class="ga-row-sub">Aliase: ${escapeHtml(e.aliases.join(", "))}</div>`
      : "";
    return `
      <label class="ga-row ${checked ? "is-on" : ""} ${e.blocked ? "is-blocked" : ""} ${e.pin_protected ? "is-lock" : ""}">
        <input type="checkbox" class="ga-row-check" data-ga-eid="${escapeHtml(e.entity_id)}" ${checked ? "checked" : ""} ${e.blocked ? "disabled" : ""} aria-label="Für Google Home freigeben" />
        <span class="ga-switch" aria-hidden="true"></span>
        <div class="ga-row-main">
          <div class="ga-row-title">
            <span>${escapeHtml(e.effective_name)}</span>
            ${e.name_source === "offline_home" ? `<span class="ga-pill-app">Name aus App</span>` : ""}
          </div>
          <div class="ga-row-meta">${meta}</div>
          ${badges.length ? `<div class="ga-row-badges">${badges.join("")}</div>` : ""}
          ${blockedHint}${cautionHint}${haHint}${aliasHint}
        </div>
      </label>`;
  }

  function renderGaList() {
    if (!elGaBody) return;
    const listEl = elGaBody.querySelector("#ga-list");
    if (!listEl) return;
    const items = gaFilteredEntities();
    listEl.innerHTML = items.length
      ? items.map(gaRowHtml).join("")
      : `<div class="blu-empty">Keine passenden Geräte gefunden.</div>`;
    renderGaFooter();
  }

  function renderGaFooter() {
    const statusEl = elGaFooterStatus || (elGaBackdrop && elGaBackdrop.querySelector("#ga-footer-status"));
    const saveBtn = elGaSaveBtn || (elGaBackdrop && elGaBackdrop.querySelector("#ga-save-btn"));
    const showFooter = Boolean(!state.familyMode && gaData);
    if (elGaFooter) elGaFooter.classList.toggle("hidden", !showFooter);
    const pinOk = !gaDraftPin || gaPinValid(gaDraftPin);
    if (statusEl) {
      statusEl.innerHTML = `${gaDirty ? `<span class="ga-dirty">● Ungespeicherte Änderungen</span>` : `<span>Alles gespeichert</span>`} · <strong>${gaDraftExposed.size}</strong> Geräte freigegeben`;
    }
    if (saveBtn) {
      saveBtn.disabled = gaSaving || !pinOk;
      saveBtn.innerHTML = gaSaving
        ? `<span class="ga-spinner" aria-hidden="true"></span> Prüfe, speichere &amp; synchronisiere…`
        : "💾 Speichern &amp; mit Google synchronisieren";
    }
    updateGaCountBadge();
  }

  function renderGaPinHint() {
    if (!elGaBody) return;
    const hint = elGaBody.querySelector("#ga-pin-hint");
    if (!hint) return;
    if (!gaDraftPin) {
      hint.className = "ga-pin-hint is-error";
      hint.textContent = "Bitte eine 4–6-stellige PIN eingeben.";
    } else if (!gaPinValid(gaDraftPin)) {
      hint.className = "ga-pin-hint is-error";
      hint.textContent = "Nur Ziffern, 4 bis 6 Stellen.";
    } else if (gaDraftPin === "0000") {
      hint.className = "ga-pin-hint is-warn";
      hint.textContent = "„0000“ ist nur ein Platzhalter – bitte eine eigene PIN wählen.";
    } else {
      hint.className = "ga-pin-hint is-ok";
      hint.textContent = gaDraftPin !== (gaData?.pin || "") ? "✓ Gültig – wird beim Speichern übernommen." : "✓ Aktive PIN";
    }
  }

  function renderGoogleAssistantModal() {
    if (!elGaBody) return;
    if (state.familyMode) {
      if (elGaFooter) elGaFooter.classList.add("hidden");
      elGaBody.innerHTML = `<div class="blu-empty">🔒 Nur im Bearbeitungsmodus verfügbar.</div>`;
      return;
    }
    if (!gaData) {
      if (elGaFooter) elGaFooter.classList.add("hidden");
      elGaBody.innerHTML = `<div class="blu-empty">${gaLoading ? "⏳ Lade Google-Home-Freigaben aus Home Assistant…" : "Keine Daten geladen."}</div>`;
      return;
    }
    if (elGaSubtitle) {
      elGaSubtitle.textContent = `${gaDraftExposed.size} freigegeben · ${(gaData.entities || []).length} Geräte in Home Assistant`;
    }
    const configWarn = !gaData.ha_config_available
      ? `<div class="ga-alert ga-alert-error">⚠️ Der Home-Assistant-Konfigurationsordner ist im Add-on nicht eingebunden – Speichern ist nicht möglich.</div>`
      : "";
    const placeholderWarn = gaData.pin_is_placeholder
      ? `<div class="ga-alert ga-alert-warn">⚠️ Es ist noch keine eigene PIN aktiv (Platzhalter „0000“). Bitte jetzt deine Wunsch-PIN festlegen.</div>`
      : "";
    const roomOptions = (gaData.rooms || [])
      .map((r) => `<option value="${escapeHtml(r)}" ${gaFilter.room === r ? "selected" : ""}>${escapeHtml(r)}</option>`)
      .join("");
    const chips = GA_CATEGORY_CHIPS.map(
      (c) => `<button type="button" class="ga-chip ${gaFilter.category === c.id ? "active" : ""}" data-ga-cat="${c.id}">${escapeHtml(c.label)}</button>`
    ).join("");

    elGaBody.innerHTML = `
      ${configWarn}
      <section class="ga-card ga-pin-card">
        <div class="ga-card-head">
          <span class="ga-card-icon" aria-hidden="true">🔐</span>
          <div>
            <h3>Google-Sicherheits-PIN</h3>
            <p>Diese PIN fragt Google Assistant zwingend ab, sobald <strong>Haustür</strong> oder <strong>Garagentor 1 &amp; 2</strong> per Sprache <strong>geöffnet</strong> werden. Schließen der Garagentore geht ohne PIN.</p>
          </div>
        </div>
        <div class="ga-pin-row">
          <input id="ga-pin-input" class="ga-pin-input" type="${gaPinVisible ? "text" : "password"}" inputmode="numeric" pattern="[0-9]*" maxlength="6" autocomplete="off" placeholder="••••" value="${escapeHtml(gaDraftPin)}" aria-label="Google-Sicherheits-PIN" />
          <button type="button" class="ga-pin-toggle" id="ga-pin-toggle" aria-label="${gaPinVisible ? "PIN verbergen" : "PIN anzeigen"}" title="${gaPinVisible ? "PIN verbergen" : "PIN anzeigen"}">${gaPinVisible ? "🙈" : "👁️"}</button>
        </div>
        <div id="ga-pin-hint" class="ga-pin-hint"></div>
        ${placeholderWarn}
      </section>

      <section class="ga-card ga-filter-card">
        <input type="search" id="ga-search" class="ga-search" placeholder="🔍 Suchen (Name, Raum, Entity-ID)…" value="${escapeHtml(gaFilter.search)}" />
        <div class="ga-chips" role="tablist">${chips}</div>
        <div class="ga-filter-row">
          <select id="ga-room-filter" class="ga-room-filter" aria-label="Raum-Filter">
            <option value="">Alle Räume</option>
            ${roomOptions}
          </select>
          <label class="ga-system-toggle">
            <input type="checkbox" id="ga-show-system" ${gaFilter.showSystem ? "checked" : ""} />
            <span>System-Schalter anzeigen (FRITZ!Box etc.)</span>
          </label>
        </div>
        <p class="ga-info">Namen &amp; Räume aus Offline Home werden automatisch als Google-Home-Namen übernommen. Die rohen Tür-/Tor-Relais sind gesperrt – freigeben lassen sich nur die PIN-geschützten Tür- &amp; Tor-Geräte.</p>
      </section>

      <div class="ga-list" id="ga-list"></div>`;
    renderGaPinHint();
    renderGaList();
  }

  async function saveGoogleAssistantConfig() {
    if (state.familyMode) {
      showToast("Nur im Bearbeitungsmodus möglich.", "info");
      return;
    }
    if (gaSaving || !gaData) return;
    if (!gaPinValid(gaDraftPin)) {
      showToast("Die Google-PIN muss aus 4 bis 6 Ziffern bestehen.", "error");
      return;
    }
    gaSaving = true;
    renderGaFooter();
    try {
      const body = {
        exposed_entity_ids: Array.from(gaDraftExposed),
        sync: true,
      };
      if (gaDraftPin !== (gaData.pin || "")) body.pin = gaDraftPin;
      const resp = await fetch("./api/google-assistant/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join(", ") : data.detail;
        throw new Error(detail || `HTTP ${resp.status}`);
      }
      applyGoogleAssistantData(data.config, { preserveDraft: false });
      const parts = ["✓ Gespeichert"];
      if (data.checked) parts.push("Konfiguration geprüft");
      if (data.reloaded) parts.push("HA neu geladen");
      if (data.synced) parts.push("mit Google synchronisiert");
      if (data.pin_changed) parts.push("PIN aktualisiert");
      showToast(`${parts.join(" · ")} (${data.exposed_count} Geräte)`, "success");
      (data.warnings || []).forEach((w) => showToast(w, "info"));
    } catch (err) {
      showToast(`Speichern fehlgeschlagen: ${err.message}`, "error");
    } finally {
      gaSaving = false;
      renderGoogleAssistantModal();
    }
  }

  if (elGaOpenBtn) {
    elGaOpenBtn.addEventListener("click", () => openGoogleAssistantModal());
  }
  if (elGaCloseBtn) {
    elGaCloseBtn.addEventListener("click", closeGoogleAssistantModal);
  }
  if (elGaBackdrop) {
    elGaBackdrop.addEventListener("click", (event) => {
      if (event.target === elGaBackdrop) closeGoogleAssistantModal();
    });
  }
  if (elGaBody) {
    elGaBody.addEventListener("input", (event) => {
      const t = event.target;
      if (t.id === "ga-pin-input") {
        const digits = String(t.value || "").replace(/\D/g, "").slice(0, 6);
        if (digits !== t.value) t.value = digits;
        gaDraftPin = digits;
        gaDirty = true;
        renderGaPinHint();
        renderGaFooter();
      } else if (t.id === "ga-search") {
        gaFilter.search = t.value || "";
        renderGaList();
      }
    });
    elGaBody.addEventListener("change", (event) => {
      if (state.familyMode) return;
      const t = event.target;
      if (t.classList && t.classList.contains("ga-row-check")) {
        const eid = t.dataset.gaEid;
        const ent = (gaData?.entities || []).find((e) => e.entity_id === eid);
        if (!eid || !ent || ent.blocked) {
          t.checked = false;
          return;
        }
        if (t.checked) gaDraftExposed.add(eid);
        else gaDraftExposed.delete(eid);
        gaDirty = true;
        renderGaList();
      } else if (t.id === "ga-room-filter") {
        gaFilter.room = t.value || "";
        renderGaList();
      } else if (t.id === "ga-show-system") {
        gaFilter.showSystem = Boolean(t.checked);
        renderGaList();
      }
    });
    elGaBody.addEventListener("click", (event) => {
      const chip = event.target.closest("[data-ga-cat]");
      if (chip) {
        gaFilter.category = chip.dataset.gaCat || "all";
        elGaBody.querySelectorAll("[data-ga-cat]").forEach((b) => b.classList.toggle("active", b === chip));
        renderGaList();
        return;
      }
      if (event.target.closest("#ga-pin-toggle")) {
        gaPinVisible = !gaPinVisible;
        const input = elGaBody.querySelector("#ga-pin-input");
        const btn = elGaBody.querySelector("#ga-pin-toggle");
        if (input) input.type = gaPinVisible ? "text" : "password";
        if (btn) {
          btn.textContent = gaPinVisible ? "🙈" : "👁️";
          btn.setAttribute("aria-label", gaPinVisible ? "PIN verbergen" : "PIN anzeigen");
        }
        return;
      }
    });
  }
  if (elGaSaveBtn) {
    elGaSaveBtn.addEventListener("click", () => saveGoogleAssistantConfig());
  }

  // =========================================================================
  // Shelly Firmware Center Modal (Hamburger Menu -> "Shelly-Updates")
  // =========================================================================
  let shellyFwReport = null;
  let shellyFwLoading = false;
  let shellyFwUpdating = false;
  const shellyFwSelectedIds = new Set();

  function updateShellyFwBadge(explicitCount) {
    if (!elShellyFwBadge) return;
    let count = 0;
    if (typeof explicitCount === "number" && !Number.isNaN(explicitCount)) {
      count = explicitCount;
    } else if (shellyFwReport && typeof shellyFwReport.updates_available === "number") {
      count = shellyFwReport.updates_available;
    } else {
      count = state.devices.filter((d) => d.extra && d.extra.fw && d.extra.fw.has_update).length;
    }
    if (count > 0) {
      elShellyFwBadge.textContent = String(count);
      elShellyFwBadge.classList.remove("hidden");
      if (elDrawerSettingsFwBadge) {
        elDrawerSettingsFwBadge.textContent = String(count);
        elDrawerSettingsFwBadge.classList.remove("hidden");
      }
    } else {
      elShellyFwBadge.classList.add("hidden");
      if (elDrawerSettingsFwBadge) {
        elDrawerSettingsFwBadge.classList.add("hidden");
      }
    }
  }

  function closeShellyFwModal() {
    if (!elShellyFwBackdrop) return;
    setModalHelpOpen("shelly_fw", false);
    elShellyFwBackdrop.classList.add("hidden");
    document.body.style.overflow = "";
  }

  async function openShellyFwModal() {
    if (!elShellyFwBackdrop) return;
    closeNavDrawer();
    setModalHelpOpen("shelly_fw", false);
    elShellyFwBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";
    renderShellyFwModal();
    await loadShellyFirmware(false);
  }

  async function loadShellyFirmware(forceCheck = false) {
    if (shellyFwLoading) return;
    shellyFwLoading = true;
    renderShellyFwModal();
    try {
      const resp = await fetch(
        forceCheck ? "./api/shelly/firmware/check" : "./api/shelly/firmware",
        {
          method: forceCheck ? "POST" : "GET",
          cache: "no-store",
        }
      );
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      shellyFwReport = data.firmware || { checked_at: null, items: [], updates_available: 0 };

      // Pre-select safe updates (normal safety mode); leave protected devices unchecked by default
      shellyFwSelectedIds.clear();
      for (const item of shellyFwReport.items || []) {
        if (
          item.has_update &&
          item.online &&
          !item.updating &&
          (item.safety_mode || "normal") === "normal"
        ) {
          shellyFwSelectedIds.add(item.device_id);
        }
      }
      updateShellyFwBadge(shellyFwReport.updates_available);
      if (forceCheck) {
        const cnt = shellyFwReport.updates_available || 0;
        showToast(
          cnt > 0
            ? `${cnt} Shelly-Update${cnt === 1 ? "" : "s"} verfügbar`
            : "Alle Shellys sind aktuell",
          cnt > 0 ? "info" : "success"
        );
      }
    } catch (err) {
      showToast(`Firmware-Prüfung fehlgeschlagen: ${err.message}`, "error");
    } finally {
      shellyFwLoading = false;
      renderShellyFwModal();
    }
  }

  async function executeShellyBatchUpdate(ids) {
    if (!ids.length || shellyFwUpdating) return;
    shellyFwUpdating = true;
    renderShellyFwModal();
    try {
      const resp = await fetch("./api/shelly/firmware/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ device_ids: ids }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      const started = data.started || 0;
      const failed = data.failed || 0;
      if (shellyFwReport && Array.isArray(shellyFwReport.items)) {
        const okSet = new Set(
          (data.results || []).filter((r) => r.ok).map((r) => r.device_id)
        );
        for (const item of shellyFwReport.items) {
          if (okSet.has(item.device_id)) {
            item.updating = true;
            shellyFwSelectedIds.delete(item.device_id);
          }
        }
      }
      showToast(
        failed > 0
          ? `${started} Update(s) gestartet, ${failed} fehlgeschlagen`
          : `${started} Shelly-Update${started === 1 ? "" : "s"} gestaffelt gestartet`,
        failed > 0 ? "error" : "success"
      );
    } catch (err) {
      showToast(`Sammel-Update fehlgeschlagen: ${err.message}`, "error");
    } finally {
      shellyFwUpdating = false;
      renderShellyFwModal();
    }
  }

  function renderShellyFwModal() {
    if (!elShellyFwBody) return;
    const items = (shellyFwReport && Array.isArray(shellyFwReport.items)) ? shellyFwReport.items : [];
    const checkedLabel =
      shellyFwReport && shellyFwReport.checked_at
        ? new Date(shellyFwReport.checked_at).toLocaleString("de-DE", {
            day: "2-digit",
            month: "2-digit",
            hour: "2-digit",
            minute: "2-digit",
          })
        : "noch nicht geprüft";

    const withUpdate = items.filter((i) => i.has_update && i.online && i.ota_supported !== false);
    const upToDate = items.filter((i) => !i.has_update && i.online && !i.is_ble_only && !i.sleeping);
    const sleeping = items.filter((i) => i.sleeping && !i.online && !i.is_ble_only);
    const bleSensors = items.filter((i) => Boolean(i.is_ble_only));
    const offline = items.filter((i) => !i.online && !i.sleeping && !i.is_ble_only);
    const onlineCount = withUpdate.length + upToDate.length;

    if (elShellyFwSubtitle) {
      if (shellyFwLoading) {
        elShellyFwSubtitle.textContent = "Prüfe alle Shellys im Heimnetz…";
      } else if (!items.length) {
        elShellyFwSubtitle.textContent = `0 Shellys · Stand: ${checkedLabel}`;
      } else {
        const subParts = [`${items.length} Shellys`];
        if (onlineCount) subParts.push(`${onlineCount} aktiv`);
        if (sleeping.length) subParts.push(`${sleeping.length} Batterie`);
        if (bleSensors.length) subParts.push(`${bleSensors.length} BLU`);
        if (offline.length) subParts.push(`${offline.length} Offline`);
        elShellyFwSubtitle.textContent = `${subParts.join(" · ")} · Stand: ${checkedLabel}`;
      }
    }

    if (shellyFwLoading && !items.length) {
      elShellyFwBody.innerHTML = `<div class="blu-empty">🔍 Prüfe alle Shellys (Gen1, Gen2/3, Plus Smoke, Button1, BLU Gateway, TRVs &amp; BLU-Sensoren)…</div>`;
      return;
    }

    const selCount = [...shellyFwSelectedIds].filter((id) =>
      withUpdate.some((u) => u.device_id === id && !u.updating)
    ).length;

    const genBadge = (g, isGw) =>
      isGw
        ? "BLU GW"
        : g === "blu_trv"
          ? "BLU TRV"
          : g === "plus_smoke"
            ? "Plus Smoke"
            : g === "button"
              ? "Button1"
              : g === "blu_sensor"
                ? "BLU Sensor"
                : g === "gen1"
                  ? "Gen1"
                  : "Gen2/3";

    const updateRowsHtml = withUpdate.length
      ? withUpdate
          .map((item) => {
            const isProtected = (item.safety_mode || "normal") !== "normal";
            const checked = shellyFwSelectedIds.has(item.device_id) && !item.updating;
            const safetyTag = isProtected
              ? `<span class="fw-safety-tag" title="Schaltschutz aktiv – Relais kann beim Neustart kurz schalten">⚠ Schaltschutz</span>`
              : "";
            return `
              <div class="fw-item-row has-update">
                <label class="fw-item-check">
                  <input type="checkbox" data-fw-select="${escapeHtml(item.device_id)}" ${checked ? "checked" : ""} ${item.updating || shellyFwUpdating ? "disabled" : ""} />
                  <div class="fw-item-info">
                    <span class="fw-item-name">${escapeHtml(item.name)} <span class="fw-gen-tag">${genBadge(item.generation, item.is_blu_gateway)}</span>${safetyTag}</span>
                    <span class="fw-item-sub">${escapeHtml(item.room || item.ip || "")} · <strong>${escapeHtml(item.installed_version || "?")} → ${escapeHtml(item.latest_version || "?")}</strong></span>
                  </div>
                </label>
                ${
                  item.updating
                    ? `<span class="fw-pill-ok">⏳ Läuft</span>`
                    : `<button type="button" class="detail-pill active fw-one-btn" data-fw-single="${escapeHtml(item.device_id)}" ${shellyFwUpdating ? "disabled" : ""}>Update</button>`
                }
              </div>
            `;
          })
          .join("")
      : `<div class="fw-all-ok">✅ Alle erreichbaren Shellys laufen auf der neuesten Stable-Firmware!</div>`;

    const okRowsHtml = upToDate
      .map(
        (item) => `
          <div class="fw-item-row">
            <div class="fw-item-info">
              <span class="fw-item-name">${escapeHtml(item.name)} <span class="fw-gen-tag">${genBadge(item.generation, item.is_blu_gateway)}</span></span>
              <span class="fw-item-sub">${escapeHtml(item.room || item.ip || "")} · FW ${escapeHtml(item.installed_version || "–")}</span>
            </div>
            <span class="fw-pill-ok">✓ Aktuell</span>
          </div>
        `
      )
      .join("");

    const sleepingRowsHtml = sleeping
      .map((item) => {
        const battStr = item.battery_pct != null ? ` · 🔋 ${Math.round(Number(item.battery_pct))}%` : "";
        const fwStr = item.installed_version ? ` · FW ${escapeHtml(item.installed_version)}` : "";
        const subText = `${escapeHtml(item.room || item.ip || "Schlafmodus")}${battStr}${fwStr}`;
        const pillHtml =
          item.has_update && item.latest_version
            ? `<span class="fw-pill-upd-sleep" title="Gerät kurz per Taste aufwecken, dann erneut prüfen &amp; updaten">⬆ FW ${escapeHtml(item.latest_version)} · Wecken</span>`
            : `<span class="fw-pill-sleep">💤 Schlafmodus</span>`;
        return `
          <div class="fw-item-row${item.has_update ? " has-update" : ""}">
            <div class="fw-item-info">
              <span class="fw-item-name">${escapeHtml(item.name)} <span class="fw-gen-tag">${genBadge(item.generation, item.is_blu_gateway)}</span></span>
              <span class="fw-item-sub">${subText}</span>
            </div>
            ${pillHtml}
          </div>
        `;
      })
      .join("");

    const bleRowsHtml = bleSensors
      .map((item) => {
        const battStr = item.battery_pct != null ? ` · 🔋 ${Math.round(Number(item.battery_pct))}%` : "";
        const fwStr = item.installed_version
          ? item.has_update && item.latest_version
            ? ` · FW ${escapeHtml(item.installed_version)} → ${escapeHtml(item.latest_version)}`
            : ` · FW ${escapeHtml(item.installed_version)}`
          : " · FW über Bluetooth";
        const subText = `${escapeHtml(item.room || "Bluetooth LE")}${battStr}${fwStr}`;
        return `
          <div class="fw-item-row">
            <div class="fw-item-info">
              <span class="fw-item-name">${escapeHtml(item.name)} <span class="fw-gen-tag">${genBadge(item.generation, item.is_blu_gateway)}</span></span>
              <span class="fw-item-sub">${subText}</span>
            </div>
            <span class="fw-pill-ble">BLE-App</span>
          </div>
        `;
      })
      .join("");

    const offRowsHtml = offline
      .map((item) => {
        const fwPart = item.installed_version
          ? item.has_update && item.latest_version
            ? `FW ${escapeHtml(item.installed_version)} → ${escapeHtml(item.latest_version)} · `
            : `FW ${escapeHtml(item.installed_version)} · `
          : "";
        return `
          <div class="fw-item-row is-offline">
            <div class="fw-item-info">
              <span class="fw-item-name">${escapeHtml(item.name)} <span class="fw-gen-tag">${genBadge(item.generation, item.is_blu_gateway)}</span></span>
              <span class="fw-item-sub">${escapeHtml(item.room || item.ip || "")} · ${fwPart}Nicht erreichbar</span>
            </div>
            <span class="fw-pill-off">Offline</span>
          </div>
        `;
      })
      .join("");

    const sleepAvailCount = sleeping.filter((i) => i.has_update).length;

    elShellyFwBody.innerHTML = `
      <div class="detail-section">
        <div class="detail-pill-row">
          <button type="button" class="detail-pill" data-fw-action="recheck" ${shellyFwLoading || shellyFwUpdating ? "disabled" : ""}>
            ${shellyFwLoading ? "⏳ Prüfe…" : "🔍 Alle Shellys jetzt prüfen"}
          </button>
          ${
            withUpdate.length
              ? `<button type="button" class="detail-pill active" data-fw-action="batch-update" ${selCount === 0 || shellyFwUpdating ? "disabled" : ""}>
                  ${shellyFwUpdating ? "⏳ Starte Updates…" : `⬆ Ausgewählte updaten (${selCount})`}
                </button>`
              : ""
          }
        </div>
        ${
          withUpdate.some((i) => (i.safety_mode || "normal") !== "normal")
            ? `<div class="fw-hint">ℹ️ Geräte mit <strong>Schaltschutz</strong> sind standardmäßig abgewählt (Relais kann beim Neustart kurz schalten). Updates laufen gestaffelt in 2er-Wellen (BLU TRVs vor BLU Gateway).</div>`
            : withUpdate.length
              ? `<div class="fw-hint">ℹ️ Nur offizielle <strong>Stable</strong>-Firmware. Updates laufen gestaffelt in 2er-Wellen (BLU TRVs immer vor BLU Gateway).</div>`
              : ""
        }
      </div>

      <div class="detail-section">
        <div class="detail-section-head">
          <span class="detail-section-title">Verfügbare Updates</span>
          <span class="detail-section-val">${withUpdate.length}</span>
        </div>
        <div class="fw-list">${updateRowsHtml}</div>
      </div>

      ${
        upToDate.length
          ? `<div class="detail-section">
              <details class="detail-collapsible" ${withUpdate.length === 0 ? "open" : ""}>
                <summary class="detail-collapsible-summary">✓ Aktuelle Shellys (${upToDate.length})</summary>
                <div class="detail-collapsible-body fw-list">${okRowsHtml}</div>
              </details>
            </div>`
          : ""
      }

      ${
        sleeping.length
          ? `<div class="detail-section">
              <details class="detail-collapsible" ${sleepAvailCount > 0 ? "open" : ""}>
                <summary class="detail-collapsible-summary">💤 Batterie- / Schlafmodus (${sleeping.length}${sleepAvailCount ? ` · ${sleepAvailCount} Update` : ""})</summary>
                <div class="detail-collapsible-body">
                  <div class="fw-hint">💤 Batteriebetriebene Shellys schlafen zur Stromersparnis. Für ein Update kurz die Taste am Gerät drücken (aufwecken) und danach erneut prüfen.</div>
                  <div class="fw-list">${sleepingRowsHtml}</div>
                </div>
              </details>
            </div>`
          : ""
      }

      ${
        bleSensors.length
          ? `<div class="detail-section">
              <details class="detail-collapsible">
                <summary class="detail-collapsible-summary">📶 Bluetooth-Sensoren / BLU (${bleSensors.length})</summary>
                <div class="detail-collapsible-body">
                  <div class="fw-hint">📶 Reine Bluetooth-Sensoren (Door/Window, Motion, H&amp;T) werden direkt per Bluetooth über die <strong>Shelly Smart Control App</strong> aktualisiert.</div>
                  <div class="fw-list">${bleRowsHtml}</div>
                </div>
              </details>
            </div>`
          : ""
      }

      ${
        offline.length
          ? `<div class="detail-section">
              <details class="detail-collapsible">
                <summary class="detail-collapsible-summary">Offline / nicht erreichbar (${offline.length})</summary>
                <div class="detail-collapsible-body fw-list">${offRowsHtml}</div>
              </details>
            </div>`
          : ""
      }
    `;
  }

  // =========================================================================
  // Smartphone-Hausmeister (3-Tab Zentrale, Bearbeitungsmodus-gesperrte Konfig)
  // =========================================================================
  const CT_PARAM_META = {
    inactivity_minutes: { label: "Kamera-Inaktivität (Min.)", type: "number", min: 1, max: 240, step: 1 },
    evening_check_time: { label: "Abend-Check Uhrzeit", type: "time" },
    max_open_min: { label: "Max. Offen-Dauer (Min.)", type: "number", min: 1, max: 360, step: 1 },
    below_outdoor_c: { label: "Nur unter Außentemp. (°C)", type: "number", min: -25, max: 30, step: 0.5 },
    min_battery_pct: { label: "Batterie-Warnschwelle (%)", type: "number", min: 1, max: 80, step: 1 },
    ww_hyst_buffer_k: { label: "Hysterese-Puffer unter Einschaltpunkt (K)", type: "number", min: 0, max: 15, step: 0.5 },
    ww_cold_delay_min: { label: "WW-Untertemp.-Karenz (Min.)", type: "number", min: 5, max: 240, step: 5 },
    min_ww_temp_c: { label: "Fallback-Min. ohne HA-Soll (°C)", type: "number", min: 20, max: 65, step: 0.5 },
    use_baseline: { label: "Gelernte Normalwerte nutzen (30 Tage)", type: "bool" },
    ww_baseline_margin_k: { label: "Toleranz unter gelernter Untergrenze (K)", type: "number", min: 0, max: 10, step: 0.5 },
    ww_abs_floor_c: { label: "Absolute WW-Untergrenze (°C, immer Meldung)", type: "number", min: 15, max: 45, step: 0.5 },
    min_daily_cop: { label: "Tages-COP Minimum", type: "number", min: 1.0, max: 5.0, step: 0.1 },
    min_heat_kwh: { label: "Ab Tageswärme (kWh)", type: "number", min: 0.5, max: 50, step: 0.5 },
    min_outdoor_c: { label: "Ab Außentemperatur (°C)", type: "number", min: -25, max: 20, step: 0.5 },
    zero_hours: { label: "Null-Ertrag Dauer (Std.)", type: "number", min: 1, max: 12, step: 1 },
    min_forecast_kwh: { label: "Ab PV-Prognose (kWh)", type: "number", min: 1, max: 50, step: 0.5 },
    max_cell_delta_mv: { label: "BYD Zelldrift max. (mV)", type: "number", min: 10, max: 500, step: 5 },
    low_w_threshold: { label: "Leerlauf-Grenze (< W)", type: "number", min: 0.2, max: 30, step: 0.5 },
    low_w_minutes: { label: "Stillstand-Dauer (Min.)", type: "number", min: 15, max: 480, step: 5 },
    high_w_threshold: { label: "Dauerlauf-Grenze (> W)", type: "number", min: 40, max: 500, step: 5 },
    high_w_minutes: { label: "Dauerlauf-Dauer (Min.)", type: "number", min: 30, max: 480, step: 5 },
    max_pi_temp_c: { label: "Raspberry Pi Max-Temp. (°C)", type: "number", min: 45, max: 95, step: 1 },
    min_ink_pct: { label: "Tinten-Warnschwelle (%)", type: "number", min: 1, max: 50, step: 1 },
    idle_minutes: { label: "PV-Leerlauf Dauer (Min.)", type: "number", min: 10, max: 360, step: 5 },
    min_surplus_w: { label: "Min. PV-Überschuss (W)", type: "number", min: 500, max: 10000, step: 100 },
    max_on_minutes: { label: "Max. Einschaltdauer (Min.)", type: "number", min: 15, max: 720, step: 5 },
    watch_schuhtrockner: { label: "Schuhtrockner überwachen", type: "bool" },
    watch_raeucherkammer: { label: "Heizung Räucherkammer überwachen", type: "bool" },
  };

  function deepCloneJson(obj) {
    try {
      return JSON.parse(JSON.stringify(obj));
    } catch (_err) {
      return null;
    }
  }

  let caretakerOpenSwipeId = null;
  let caretakerPushFocus = null; // { id, rec, missing } – set when a phone push was tapped
  let caretakerArchiveOpen = false;
  let caretakerSuppressBusy = false;
  const caretakerOpenPickers = new Set();
  let notstromSimOpen = false;
  let notstromSimBusy = false;
  let notstromSimResult = null;
  let notstromOverrideBusy = false;
  const notstromSimInputs = {
    soc_pct: 45,
    outdoor_c: -2.0,
    pv_w: 0,
    forecast_kwh: 3.0,
    vitocal_live_w: 2400,
    vicare_online: true,
    ww_betriebsart: "efficient",
    override_mode: "auto",
  };
  const NOTSTROM_SIM_PRESETS = {
    frost_night: {
      soc_pct: 45,
      outdoor_c: -2.0,
      pv_w: 0,
      forecast_kwh: 3.0,
      vitocal_live_w: 2400,
      vicare_online: true,
      ww_betriebsart: "efficient",
      override_mode: "auto",
    },
    winter_cloudy: {
      soc_pct: 62,
      outdoor_c: 3.0,
      pv_w: 400,
      forecast_kwh: 6.0,
      vitocal_live_w: 1800,
      vicare_online: true,
      ww_betriebsart: "efficient",
      override_mode: "auto",
    },
    summer_sun: {
      soc_pct: 75,
      outdoor_c: 20.0,
      pv_w: 4000,
      forecast_kwh: 28.0,
      vitocal_live_w: 1500,
      vicare_online: true,
      ww_betriebsart: "efficient",
      override_mode: "auto",
    },
    blackout_offline: {
      soc_pct: 40,
      outdoor_c: -3.0,
      pv_w: 0,
      forecast_kwh: 2.0,
      vitocal_live_w: 2800,
      vicare_online: false,
      ww_betriebsart: "efficient",
      override_mode: "auto",
    },
  };

  async function setNotstromOverride(mode) {
    if (state.familyMode) {
      showToast("Nur im Bearbeitungsmodus möglich.", "info");
      return;
    }
    if (notstromOverrideBusy) return;
    notstromOverrideBusy = true;
    const prevScroll = elCaretakerBody ? elCaretakerBody.scrollTop : 0;
    try {
      const resp = await fetch("./api/caretaker/notstrom/override", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      caretakerData = data;
      if (caretakerDraft && data.config && data.config.notstrom) {
        caretakerDraft.notstrom = deepCloneJson(data.config.notstrom);
      }
      const lbl =
        mode === "force_normal"
          ? "Normalbetrieb erzwungen"
          : mode === "force_standby"
            ? "Not-Standby erzwungen"
            : "Automatik aktiv";
      showToast(`Notstrom-Modus: ${lbl}`, "success");
      loadDevices().catch(() => {});
    } catch (err) {
      showToast(`Notstrom-Override fehlgeschlagen: ${err.message}`, "error");
    } finally {
      notstromOverrideBusy = false;
      renderCaretakerModal();
      if (elCaretakerBody) elCaretakerBody.scrollTop = prevScroll;
    }
  }

  async function runNotstromSimulation(presetKey = null) {
    if (notstromSimBusy) return;
    if (presetKey && NOTSTROM_SIM_PRESETS[presetKey]) {
      Object.assign(notstromSimInputs, NOTSTROM_SIM_PRESETS[presetKey]);
    }
    notstromSimOpen = true;
    notstromSimBusy = true;
    const prevScroll = elCaretakerBody ? elCaretakerBody.scrollTop : 0;
    renderCaretakerModal();
    if (elCaretakerBody) elCaretakerBody.scrollTop = prevScroll;
    try {
      const resp = await fetch("./api/caretaker/notstrom/simulate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(notstromSimInputs),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      notstromSimResult = data.simulation || null;
    } catch (err) {
      showToast(`Trockentest fehlgeschlagen: ${err.message}`, "error");
    } finally {
      notstromSimBusy = false;
      renderCaretakerModal();
      if (elCaretakerBody) elCaretakerBody.scrollTop = prevScroll;
    }
  }

  function renderCaretakerNotstromCard(data) {
    const ns = (data && data.notstrom) || {};
    const snap = ns.snapshot || {};
    const vit = snap.vitocal || {};
    const est = snap.runtime_estimate || {};
    const st = String(ns.state || "NORMAL");
    const enabled = ns.enabled !== false;

    const pillCls = !enabled
      ? "is-neutral"
      : st === "NOTSTROM_AKTIV" || ns.cloud_fallback_active || ns.high_load_active
        ? "is-crit"
        : st === "NORMAL"
          ? "is-ok"
          : "is-warn";

    let badgeTxt = "⏸ Deaktiviert";
    if (enabled) {
      if (st === "NORMAL") {
        const fTxt =
          typeof snap.grid_freq_hz === "number"
            ? `${snap.grid_freq_hz.toFixed(1).replace(".", ",")} Hz`
            : "Netz OK";
        badgeTxt = `✅ ${fTxt}`;
      } else if (st === "UMSCHALTUNG") {
        badgeTxt = "⚠️ GEN24 schaltet um…";
      } else if (st === "NOTSTROM_AKTIV") {
        badgeTxt = `🚨 NOTSTROM · Stufe ${ns.stage ?? 1}`;
      } else if (st === "RUECKKEHR_HYSTERESE") {
        const rem = Math.max(0, Number(ns.hysteresis_remaining_s || 0));
        const m = Math.floor(rem / 60);
        const s = String(rem % 60).padStart(2, "0");
        badgeTxt = `🔄 Netz zurück (${m}:${s})`;
      } else {
        badgeTxt = "🔄 Wiederherstellung…";
      }
    }

    const socTxt =
      typeof snap.byd_soc_pct === "number"
        ? `${Math.round(snap.byd_soc_pct)} %`
        : "—";
    const runtimeSub = est.pv_covering
      ? "☀️ PV deckt Last"
      : typeof est.hours_standby === "number"
        ? `~${String(est.hours_standby).replace(".", ",")} h Standby${
            typeof est.hours_current === "number"
              ? ` · ~${String(est.hours_current).replace(".", ",")} h Ist`
              : ""
          }`
        : "20,5 kWh BYD";
    const vitWTxt =
      typeof snap.vitocal_live_w === "number"
        ? `${Math.round(snap.vitocal_live_w).toLocaleString("de-DE")} W`
        : "—";
    const wwModeMap = {
      efficient_with_min_comfort: "Komfort",
      efficient: "Eco",
      off: "Aus",
    };
    const wwLabel = wwModeMap[vit.ww_betriebsart] || (vit.ww_betriebsart || "—");
    const pvTxt = `${Math.round(Number(snap.pv_w || 0)).toLocaleString("de-DE")} W`;
    const fcTxt =
      typeof snap.relevant_forecast_kwh === "number"
        ? `${String(snap.relevant_forecast_kwh).replace(".", ",")} kWh`
        : "—";
    const outTxt =
      typeof snap.outdoor_c === "number"
        ? `${String(snap.outdoor_c).replace(".", ",")} °C`
        : "—";
    const vicareTxt = vit.vicare_online ? "🟢 ViCare online" : "🔴 ViCare offline";
    const evuTxt = ns.evu_configured
      ? ns.evu_active
        ? "🔒 EVU-Sperre AN"
        : "🔓 EVU bereit"
      : "EVU optional";

    const wpList = Array.isArray(snap.wattpilot_active) ? snap.wattpilot_active : [];
    const wpWarnHtml =
      wpList.length && st !== "NORMAL"
        ? `<div class="ct-ns-alert is-warn">⚠️ <strong>Wattpilot aktiv:</strong> ${escapeHtml(
            wpList.map((w) => `${w.name} (${Math.round(w.power_w)} W)`).join(", ")
          )} (passiver Hinweis)</div>`
        : "";
    const cloudWarnHtml = ns.cloud_fallback_active
      ? `<div class="ct-ns-alert is-crit">🚨 <strong>ViCare/Internet offline:</strong> Vitocal zieht weiter ${escapeHtml(vitWTxt)}! ${
          ns.evu_configured
            ? "Lokaler Shelly-EVU-Sperrkontakt wurde per LAN ausgelöst."
            : "Bitte Vitocal manuell am Display oder über die Sicherung drosseln!"
        }</div>`
      : "";
    const highLoadWarnHtml = ns.high_load_active
      ? `<div class="ct-ns-alert is-crit">🚨 <strong>Hochlast-/Heizstab-Verdacht:</strong> Smart Meter Heizung misst ${escapeHtml(vitWTxt)} im Notstrom!</div>`
      : "";
    const activeBannerHtml =
      st !== "NORMAL"
        ? `<div class="ct-ns-stage-banner ${st === "NOTSTROM_AKTIV" ? "is-crit" : "is-warn"}">
            <div class="ct-ns-stage-title">${escapeHtml(ns.stage_label || ns.state_label || st)}</div>
            <div class="ct-ns-stage-reason">${escapeHtml(ns.stage_reason || "")}</div>
            ${
              Array.isArray(ns.pending_commands) && ns.pending_commands.length
                ? `<div class="ct-ns-pending">⏳ Enforcement-Loop aktiv: ${escapeHtml(ns.pending_commands.join(" · "))}</div>`
                : ""
            }
          </div>`
        : "";

    const curOv = String(ns.override_mode || "auto");
    const ovHintMap = {
      auto: "Automatik (Standard): regelt im Notstrom dynamisch nach BYD-SoC, PV & Außentemperatur (Stufe 0–2).",
      force_normal: "Normal erzwingen: hält im Notstrom Heizung & Warmwasser ungedrosselt an (Stufe 0) — Achtung: höherer Akkuverbrauch!",
      force_standby: "Not-Standby erzwingen: schaltet im Notstrom sofort auf Vitocal Standby + WW Aus (Stufe 2, Frostschutz bleibt aktiv).",
    };
    const ovPillMeta =
      curOv === "force_standby"
        ? { cls: "is-crit", label: "🛑 Not-Standby (erzwungen)" }
        : curOv === "force_normal"
          ? { cls: "is-warn", label: "▶️ Normal (erzwungen)" }
          : { cls: "is-info", label: "🤖 Automatik" };
    const overrideControlsHtml = state.familyMode
      ? `<span class="caretaker-pill ${ovPillMeta.cls} ct-ns-override-ro" title="Aktuell eingestellter Notstrom-Steuermodus (zum Ändern Bearbeitungsmodus entsperren)">${escapeHtml(ovPillMeta.label)}</span>`
      : `<div class="ct-ns-override-btns">
            <button type="button" class="caretaker-mini-btn ${curOv === "auto" ? "is-active" : ""}" data-ct-ns-override="auto" title="Dynamische 3-Stufen-Automatik nach BYD-SoC, PV &amp; Wetter" ${notstromOverrideBusy ? "disabled" : ""}>🤖 Automatik</button>
            <button type="button" class="caretaker-mini-btn ${curOv === "force_normal" ? "is-active" : ""}" data-ct-ns-override="force_normal" title="Vitocal im Notstrom ungedrosselt in Stufe 0 (Heizen) laufen lassen" ${notstromOverrideBusy ? "disabled" : ""}>▶️ Normal</button>
            <button type="button" class="caretaker-mini-btn ${curOv === "force_standby" ? "is-active is-danger" : ""}" data-ct-ns-override="force_standby" title="Vitocal im Notstrom sofort in Stufe 2 (Standby, Kompressor &amp; WW Aus) schalten" ${notstromOverrideBusy ? "disabled" : ""}>🛑 Not-Standby</button>
          </div>`;
    const overrideHintSuffix = state.familyMode ? " · Ändern im Bearbeitungsmodus." : "";
    const overrideHtml = `
      <div class="ct-ns-override-wrap">
        <div class="ct-ns-override-row">
          <span class="ct-ns-override-lbl">Steuer-Modus (im Notstrom):</span>
          ${overrideControlsHtml}
        </div>
        <div class="ct-ns-override-hint">${escapeHtml((ovHintMap[curOv] || ovHintMap.auto) + overrideHintSuffix)}</div>
      </div>
    `;

    const sim = notstromSimResult;
    const simResultHtml = sim
      ? `<div class="ct-ns-sim-result stage-${Number(sim.stage || 0)}">
          <div class="ct-ns-sim-head">
            <strong>${escapeHtml(sim.stage_label || `Stufe ${sim.stage}`)}</strong>
            <span class="caretaker-pill is-neutral">Trockentest · Keine echte Schaltung</span>
          </div>
          <div class="ct-ns-sim-reason">${escapeHtml(sim.stage_reason || "")}</div>
          <div class="ct-ns-sim-meta">
            Restlaufzeit BYD: ${
              sim.runtime_estimate && sim.runtime_estimate.pv_covering
                ? "☀️ PV deckt Last"
                : sim.runtime_estimate && typeof sim.runtime_estimate.hours_standby === "number"
                  ? `~${String(sim.runtime_estimate.hours_standby).replace(".", ",")} h (Standby) · ~${String(sim.runtime_estimate.hours_current ?? "—").replace(".", ",")} h (Ist-Last)`
                  : "—"
            }
          </div>
          <div class="ct-ns-sim-cmds">
            <strong>Geplante Befehle:</strong> ${
              Array.isArray(sim.commands) && sim.commands.length
                ? escapeHtml(sim.commands.join(" · "))
                : "Kein Eingriff nötig"
            }
          </div>
          ${
            Array.isArray(sim.warnings) && sim.warnings.length
              ? `<div class="ct-ns-sim-warns">${sim.warnings.map((w) => `<div>⚠️ ${escapeHtml(w)}</div>`).join("")}</div>`
              : ""
          }
        </div>`
      : "";

    return `
      <div class="detail-section ct-ns-card ${st === "NOTSTROM_AKTIV" ? "is-active-outage" : ""}">
        <div class="detail-section-head">
          <span class="detail-section-title">⚡ Notstrom-Prozedur (GEN24 &amp; Vitocal)</span>
          <span class="caretaker-pill ${pillCls}">${escapeHtml(badgeTxt)}</span>
        </div>
        ${activeBannerHtml}
        ${cloudWarnHtml}
        ${highLoadWarnHtml}
        ${wpWarnHtml}
        <div class="ct-ns-kpi-grid">
          <div class="ct-ns-kpi">
            <span class="ct-ns-kpi-lbl">BYD Speicher</span>
            <strong class="ct-ns-kpi-val">${escapeHtml(socTxt)}</strong>
            <span class="ct-ns-kpi-sub">${escapeHtml(runtimeSub)}</span>
          </div>
          <div class="ct-ns-kpi">
            <span class="ct-ns-kpi-lbl">Vitocal Live</span>
            <strong class="ct-ns-kpi-val">${escapeHtml(vitWTxt)}</strong>
            <span class="ct-ns-kpi-sub">WW: ${escapeHtml(wwLabel)} · ${
              vit.ww_betriebsart === "efficient_with_min_comfort"
                ? "⚠️ Heizstab möglich"
                : "🔒 Heizstab aus"
            }</span>
          </div>
          <div class="ct-ns-kpi">
            <span class="ct-ns-kpi-lbl">PV &amp; Wetter</span>
            <strong class="ct-ns-kpi-val">${escapeHtml(pvTxt)}</strong>
            <span class="ct-ns-kpi-sub">Prog. ${escapeHtml(fcTxt)} · ${escapeHtml(outTxt)}</span>
          </div>
          <div class="ct-ns-kpi">
            <span class="ct-ns-kpi-lbl">Steuerpfad</span>
            <strong class="ct-ns-kpi-val">${escapeHtml(vicareTxt)}</strong>
            <span class="ct-ns-kpi-sub">${escapeHtml(evuTxt)}</span>
          </div>
        </div>
        ${overrideHtml}
        <details class="detail-collapsible ct-ns-sim-details" data-ct-ns-sim-details ${notstromSimOpen ? "open" : ""}>
          <summary class="detail-collapsible-summary">🧪 Trockentest / Simulation (ohne echte Schaltung)</summary>
          <div class="detail-collapsible-body">
            <div class="ct-ns-preset-row">
              <button type="button" class="caretaker-mini-btn" data-ct-ns-preset="frost_night">❄️ Frostnacht (-2 °C · 45 %)</button>
              <button type="button" class="caretaker-mini-btn" data-ct-ns-preset="winter_cloudy">☁️ Winter bewölkt (3 °C · 62 %)</button>
              <button type="button" class="caretaker-mini-btn" data-ct-ns-preset="summer_sun">☀️ Sommer-Sonne (20 °C · 4 kW)</button>
              <button type="button" class="caretaker-mini-btn" data-ct-ns-preset="blackout_offline">📡 Blackout + ViCare weg</button>
            </div>
            <div class="caretaker-params-grid" style="margin-top:8px">
              <label class="caretaker-field">
                <span>BYD SoC (%)</span>
                <input type="number" min="0" max="100" step="1" value="${escapeHtml(String(notstromSimInputs.soc_pct))}" data-ct-ns-sim-num="soc_pct">
              </label>
              <label class="caretaker-field">
                <span>Außentemp. (°C)</span>
                <input type="number" min="-20" max="40" step="0.5" value="${escapeHtml(String(notstromSimInputs.outdoor_c))}" data-ct-ns-sim-float="outdoor_c">
              </label>
              <label class="caretaker-field">
                <span>PV Live (W)</span>
                <input type="number" min="0" max="15000" step="100" value="${escapeHtml(String(notstromSimInputs.pv_w))}" data-ct-ns-sim-num="pv_w">
              </label>
              <label class="caretaker-field">
                <span>PV-Prognose (kWh)</span>
                <input type="number" min="0" max="80" step="1" value="${escapeHtml(String(notstromSimInputs.forecast_kwh))}" data-ct-ns-sim-float="forecast_kwh">
              </label>
              <label class="caretaker-field">
                <span>Vitocal Last (W)</span>
                <input type="number" min="0" max="10000" step="100" value="${escapeHtml(String(notstromSimInputs.vitocal_live_w))}" data-ct-ns-sim-num="vitocal_live_w">
              </label>
              <label class="caretaker-field">
                <span>WW-Modus (Ist)</span>
                <select data-ct-ns-sim-str="ww_betriebsart">
                  <option value="efficient" ${notstromSimInputs.ww_betriebsart === "efficient" ? "selected" : ""}>Eco (Standard – kein Heizstab)</option>
                  <option value="efficient_with_min_comfort" ${notstromSimInputs.ww_betriebsart === "efficient_with_min_comfort" ? "selected" : ""}>Komfort (Sonderfall: Heizstab aktivierbar)</option>
                  <option value="off" ${notstromSimInputs.ww_betriebsart === "off" ? "selected" : ""}>Aus (off)</option>
                </select>
              </label>
            </div>
            <div class="ct-ns-sim-actions">
              <label class="caretaker-check-row compact">
                <input type="checkbox" data-ct-ns-sim-bool="vicare_online" ${notstromSimInputs.vicare_online ? "checked" : ""}>
                <span>ViCare Cloud / Internet erreichbar</span>
              </label>
              <button type="button" class="detail-pill" data-ct-action="ns-simulate" ${notstromSimBusy ? "disabled" : ""}>
                ${notstromSimBusy ? "⏳ Rechne…" : "🧪 Szenario berechnen"}
              </button>
            </div>
            ${simResultHtml}
          </div>
        </details>
      </div>
    `;
  }

  async function suppressCaretakerFinding(findingId, mode, { hours = 24 } = {}) {
    if (state.familyMode) {
      showToast("Nur im Bearbeitungsmodus möglich.", "info");
      return;
    }
    if (!findingId || caretakerSuppressBusy) return;
    caretakerSuppressBusy = true;
    caretakerOpenSwipeId = null;
    try {
      const resp = await fetch("./api/caretaker/findings/suppress", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ finding_id: findingId, mode, hours }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      caretakerData = data;
      const modeMsg =
        mode === "mute_24h"
          ? "Hinweis für 24 Std. stummgeschaltet"
          : mode === "until_resolved"
            ? "Hinweis bis zur Behebung ignoriert"
            : "Hinweis archiviert";
      showToast(modeMsg, "success");
      await loadDevices();
    } catch (err) {
      showToast(`Aktion fehlgeschlagen: ${err.message}`, "error");
    } finally {
      caretakerSuppressBusy = false;
      renderCaretakerModal();
    }
  }

  async function unsuppressCaretakerFinding(findingId, { deleted = false } = {}) {
    if (state.familyMode) {
      showToast("Nur im Bearbeitungsmodus möglich.", "info");
      return;
    }
    if (!findingId || caretakerSuppressBusy) return;
    caretakerSuppressBusy = true;
    try {
      const resp = await fetch(
        `./api/caretaker/findings/suppress/${encodeURIComponent(findingId)}`,
        { method: "DELETE" }
      );
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      caretakerData = data;
      showToast(deleted ? "Archiv-Eintrag entfernt" : "Hinweis wieder aktiviert", "success");
      await loadDevices();
    } catch (err) {
      showToast(`Aktion fehlgeschlagen: ${err.message}`, "error");
    } finally {
      caretakerSuppressBusy = false;
      renderCaretakerModal();
    }
  }

  function updateCaretakerBadge() {
    if (!elCaretakerWarnBadge) return;
    const tile = state.devices.find((d) => d.type === "ha_caretaker");
    const ex = (tile && tile.extra) || {};
    const crit = Number(ex.critical_count || 0);
    const warn = Number(ex.warning_count || 0);
    const count = crit + warn;
    if (count > 0 && ex.enabled !== false) {
      elCaretakerWarnBadge.textContent = String(count);
      elCaretakerWarnBadge.classList.remove("hidden");
      elCaretakerWarnBadge.classList.toggle("is-crit", crit > 0);
      elCaretakerWarnBadge.classList.toggle("is-warn", crit === 0 && warn > 0);
    } else {
      elCaretakerWarnBadge.classList.add("hidden");
      elCaretakerWarnBadge.classList.remove("is-crit", "is-warn");
    }
  }

  function setCaretakerHelpOpen(open) {
    caretakerHelpOpen = Boolean(open);
    if (!elCaretakerHelpPanel || !elCaretakerHelpBtn) return;
    elCaretakerHelpPanel.classList.toggle("hidden", !caretakerHelpOpen);
    elCaretakerHelpBtn.classList.toggle("active", caretakerHelpOpen);
    elCaretakerHelpBtn.setAttribute("aria-expanded", String(caretakerHelpOpen));
    if (caretakerHelpOpen) {
      elCaretakerHelpPanel.innerHTML = renderHelpPanelHtml(
        getModalHelpContent("caretaker"),
        "caretaker"
      );
      if (elCaretakerBackdrop) {
        const sheet = elCaretakerBackdrop.querySelector(".caretaker-sheet");
        if (sheet) sheet.scrollTop = 0;
      }
    }
  }

  function closeCaretakerModal() {
    if (!elCaretakerBackdrop) return;
    elCaretakerBackdrop.classList.add("hidden");
    setCaretakerHelpOpen(false);
    document.body.style.overflow = "";
    caretakerPushFocus = null;
  }

  async function openCaretakerModal() {
    if (!elCaretakerBackdrop) return;
    const ctTile = state.devices.find((d) => d.type === "ha_caretaker");
    if (ctTile) markDeviceSeenIfNew(ctTile);
    closeNavDrawer();
    if (state.familyMode && caretakerTab === "settings") {
      caretakerTab = "checks";
    }
    setCaretakerHelpOpen(false);
    elCaretakerBackdrop.classList.remove("hidden");
    document.body.style.overflow = "hidden";
    renderCaretakerModal();
    await loadCaretakerState({ preserveDraft: caretakerDirty });
  }

  async function loadCaretakerState({ preserveDraft = false } = {}) {
    if (caretakerLoading) return;
    caretakerLoading = true;
    renderCaretakerModal();
    try {
      const resp = await fetch("./api/caretaker", { cache: "no-store" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      caretakerData = data;
      if (!preserveDraft || !caretakerDraft) {
        caretakerDraft = deepCloneJson(data.config || {});
        caretakerDirty = false;
      }
      loadDevices().catch(() => {});
    } catch (err) {
      showToast(`Hausmeister-Daten konnten nicht geladen werden: ${err.message}`, "error");
    } finally {
      caretakerLoading = false;
      renderCaretakerModal();
    }
  }

  async function runCaretakerManualCheck() {
    if (caretakerLoading) return;
    caretakerLoading = true;
    renderCaretakerModal();
    try {
      const resp = await fetch("./api/caretaker/check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ allow_actions: false }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      caretakerData = data;
      showToast("Live-Check aktualisiert", "success");
      await loadDevices();
    } catch (err) {
      showToast(`Prüfung fehlgeschlagen: ${err.message}`, "error");
    } finally {
      caretakerLoading = false;
      renderCaretakerModal();
    }
  }

  async function runCaretakerReport(sendPush) {
    if (state.familyMode) {
      showToast("Nur im Bearbeitungsmodus möglich.", "info");
      return;
    }
    if (caretakerSaving) return;
    caretakerSaving = true;
    renderCaretakerModal();
    try {
      const resp = await fetch("./api/caretaker/report", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ send_push: Boolean(sendPush) }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      if (data.caretaker) {
        caretakerData = data.caretaker;
      }
      showToast(
        sendPush ? "Tagesbericht erstellt & als Push gesendet" : "Tagesbericht aktualisiert",
        "success"
      );
      await loadDevices();
    } catch (err) {
      showToast(`Tagesbericht fehlgeschlagen: ${err.message}`, "error");
    } finally {
      caretakerSaving = false;
      renderCaretakerModal();
    }
  }

  async function testCaretakerPush() {
    if (state.familyMode) {
      showToast("Nur im Bearbeitungsmodus möglich.", "info");
      return;
    }
    try {
      const resp = await fetch("./api/caretaker/test-push", { method: "POST" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      if ((data.sent || 0) > 0) {
        showToast(`Test-Push an ${data.sent} Smartphone(s) gesendet`, "success");
      } else {
        showToast(data.detail || "Kein aktives Push-Ziel in Home Assistant erreicht", "info");
      }
      await loadCaretakerState({ preserveDraft: true });
    } catch (err) {
      showToast(`Test-Push fehlgeschlagen: ${err.message}`, "error");
    }
  }

  async function testCaretakerTts() {
    if (state.familyMode) {
      showToast("Nur im Bearbeitungsmodus möglich.", "info");
      return;
    }
    const ga = (caretakerDraft && caretakerDraft.garage) || {};
    const players = Array.isArray(ga.tts_players) ? ga.tts_players : [];
    const rawMsg =
      String(ga.tts_message || "Achtung! {door} schließt in wenigen Sekunden.").replace(
        "{door}",
        "Garagentor 1"
      );
    if (!players.length) {
      showToast("Bitte zuerst mindestens einen Lautsprecher (z. B. Nest Mini) auswählen.", "info");
      return;
    }
    try {
      const resp = await fetch("./api/caretaker/test-tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: rawMsg, players }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      if ((data.spoken || 0) > 0) {
        showToast(`Test-Durchsage auf ${data.spoken} Lautsprecher(n) gestartet`, "success");
      } else {
        showToast(data.detail || "Kein TTS-Lautsprecher konnte angesprochen werden", "info");
      }
      await loadCaretakerState({ preserveDraft: true });
    } catch (err) {
      showToast(`Test-Durchsage fehlgeschlagen: ${err.message}`, "error");
    }
  }

  async function saveCaretakerDraft() {
    if (state.familyMode) {
      showToast("Nur im Bearbeitungsmodus speicherbar.", "info");
      return;
    }
    if (!caretakerDraft || caretakerSaving) return;
    caretakerSaving = true;
    renderCaretakerModal();
    try {
      const resp = await fetch("./api/caretaker/config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ config: caretakerDraft }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      caretakerData = data;
      caretakerDraft = deepCloneJson(data.config || caretakerDraft);
      caretakerDirty = false;
      showToast("Hausmeister-Einstellungen gespeichert", "success");
      await loadDevices();
    } catch (err) {
      showToast(`Speichern fehlgeschlagen: ${err.message}`, "error");
    } finally {
      caretakerSaving = false;
      renderCaretakerModal();
    }
  }

  // ---------------------------------------------------------------------------
  // Push deep links: tapping a Hausmeister push on the phone opens
  // /<panel>/ct/<push_id> in HA → the app panel forwards the route tail to this
  // iframe via the "home-assistant/properties" postMessage protocol.
  // ---------------------------------------------------------------------------
  const CT_DEEPLINK_RE = /^\/?ct\/([A-Za-z0-9_-]{4,40})\/?$/;
  const CT_ACTION_WATCHERS = {
    presence_lights: "Aktion des Hausmeisters (Lichter ausgeschaltet)",
    presence_heating: "Aktion des Hausmeisters (Heizung)",
    daily_report: "Tagesbericht",
    test_push: "Test-Benachrichtigung",
  };
  let ctLastDeepLinkId = "";
  let ctHaPanelPrefix = "";

  function getCaretakerPushRecord(pushId) {
    const log = caretakerData && Array.isArray(caretakerData.push_log) ? caretakerData.push_log : [];
    return log.find((p) => p && p.id === pushId) || null;
  }

  function findCaretakerFocusFinding(findings) {
    if (!caretakerPushFocus) return null;
    const rec = getCaretakerPushRecord(caretakerPushFocus.id);
    if (!rec) return null;
    const list = Array.isArray(findings) ? findings : [];
    if (rec.finding_id) {
      const byId = list.find((f) => String(f.id || f.watcher_id || "") === rec.finding_id);
      if (byId) return byId;
    }
    if (rec.device_id) {
      const byDev = list.find(
        (f) => f.device_id === rec.device_id && (!rec.watcher_id || f.watcher_id === rec.watcher_id)
      );
      if (byDev) return byDev;
    }
    if (rec.watcher_id) {
      return list.find((f) => f.watcher_id === rec.watcher_id) || null;
    }
    return null;
  }

  function renderCaretakerPushFocusBanner(data, focusMatch, suppressedFindings) {
    if (!caretakerPushFocus) return "";
    const rec = getCaretakerPushRecord(caretakerPushFocus.id);
    if (!rec) {
      return `
        <div class="caretaker-pushfocus is-missing">
          <div class="caretaker-pushfocus-head">
            <span>📲 Angetippte Meldung</span>
            <button type="button" class="caretaker-mini-btn" data-ct-focus-close title="Hinweis schließen">✕</button>
          </div>
          <div class="caretaker-pushfocus-msg">Diese Benachrichtigung ist nicht mehr im Push-Verlauf (zu alt oder von einer älteren Version). Aktueller Stand siehe unten.</div>
        </div>`;
    }
    const sup = (Array.isArray(suppressedFindings) ? suppressedFindings : []).find(
      (s) => rec.finding_id && String(s.finding_id || s.watcher_id || "") === rec.finding_id
    );
    let statusCls = "is-info";
    let statusTxt = "";
    if (focusMatch && focusMatch.severity && focusMatch.severity !== "ok") {
      statusCls = focusMatch.severity === "critical" ? "is-crit" : "is-warn";
      statusTxt = `🔴 Noch aktiv: ${focusMatch.message || ""}`;
    } else if (sup) {
      statusCls = "is-neutral";
      statusTxt = `🔕 Stummgeschaltet/archiviert: ${sup.message || ""}`;
    } else if (focusMatch) {
      statusCls = "is-ok";
      statusTxt = `✅ Inzwischen erledigt – aktueller Stand: ${focusMatch.message || "unauffällig"}`;
    } else if (CT_ACTION_WATCHERS[rec.watcher_id]) {
      statusTxt = `ℹ️ ${CT_ACTION_WATCHERS[rec.watcher_id]}`;
    } else if (rec.watcher_id === "garage_doors") {
      statusTxt = "ℹ️ Garagentor-Aktion – aktueller Torstand oben unter „Garagentore“.";
    } else {
      statusCls = "is-ok";
      statusTxt = "✅ Aktuell keine offene Meldung mehr zu diesem Thema.";
    }
    const recTs = Date.parse(rec.ts || "");
    const logs = Array.isArray(data.event_log) ? data.event_log : [];
    const related = Number.isFinite(recTs)
      ? logs
          .filter((e) => {
            const t = Date.parse(e.ts || "");
            return Number.isFinite(t) && Math.abs(t - recTs) <= 30 * 60 * 1000;
          })
          .slice(0, 5)
      : [];
    const relatedHtml = related.length
      ? `<div class="caretaker-pushfocus-log">
          <div class="caretaker-pushfocus-log-title">Was war los (±30 Min.):</div>
          ${related
            .map(
              (e) =>
                `<div class="caretaker-pushfocus-log-row"><span class="caretaker-pushfocus-log-ts">${escapeHtml(e.local || "")}</span> <strong>${escapeHtml(e.title || "")}</strong> ${escapeHtml(e.message || "")}</div>`
            )
            .join("")}
        </div>`
      : "";
    const devBtn = rec.device_id
      ? `<button type="button" class="caretaker-jump-btn" data-ct-open-device="${escapeHtml(rec.device_id)}">Gerät öffnen ›</button>`
      : "";
    return `
      <div class="caretaker-pushfocus">
        <div class="caretaker-pushfocus-head">
          <span>📲 Angetippte Meldung · ${escapeHtml(rec.local || "")}</span>
          <button type="button" class="caretaker-mini-btn" data-ct-focus-close title="Hinweis schließen">✕</button>
        </div>
        <div class="caretaker-pushfocus-title">${escapeHtml(rec.title || "")}</div>
        <div class="caretaker-pushfocus-msg">${escapeHtml(rec.message || "")}</div>
        <div class="caretaker-pushfocus-status ${statusCls}">${escapeHtml(statusTxt)}</div>
        ${relatedHtml}
        <div class="caretaker-pushfocus-actions">
          ${devBtn}
          <button type="button" class="caretaker-jump-btn" data-ct-tab="reports">Zum Log ›</button>
        </div>
      </div>`;
  }

  async function openCaretakerPushFocus(pushId) {
    if (!pushId) return;
    caretakerTab = "checks";
    caretakerPushFocus = { id: pushId };
    if (typeof closeDetailModal === "function" && activeDetailDeviceId) {
      try { closeDetailModal(); } catch (_e) { /* ignore */ }
    }
    await openCaretakerModal();
    if (!caretakerPushFocus) return;
    renderCaretakerModal();
    window.requestAnimationFrame(() => {
      if (!elCaretakerBody) return;
      const target =
        elCaretakerBody.querySelector(".is-deeplink-focus") ||
        elCaretakerBody.querySelector(".caretaker-pushfocus");
      if (target) target.scrollIntoView({ block: "center", behavior: "smooth" });
    });
  }

  function handleCaretakerDeepLinkPath(path, source) {
    const m = CT_DEEPLINK_RE.exec(String(path || ""));
    if (!m) {
      if (source === "ha") ctLastDeepLinkId = "";
      return;
    }
    const pushId = m[1];
    if (pushId === ctLastDeepLinkId) return;
    ctLastDeepLinkId = pushId;
    openCaretakerPushFocus(pushId).catch(() => {});
    if (source === "ha" && ctHaPanelPrefix && window.parent && window.parent !== window) {
      // Reset HA URL to the plain panel so reloading/back does not re-open the push
      try {
        window.parent.postMessage(
          { type: "home-assistant/navigate", path: ctHaPanelPrefix, options: { replace: true } },
          "*"
        );
      } catch (_e) { /* ignore */ }
    }
    if (source === "hash") {
      try {
        history.replaceState(null, "", `${window.location.pathname}${window.location.search}`);
      } catch (_e) { /* ignore */ }
    }
  }

  function initCaretakerDeepLinks() {
    window.addEventListener("message", (ev) => {
      if (!window.parent || ev.source !== window.parent) return;
      const d = ev.data;
      if (!d || d.type !== "home-assistant/properties") return;
      const route = d.route || {};
      if (route.prefix) ctHaPanelPrefix = String(route.prefix);
      handleCaretakerDeepLinkPath(route.path, "ha");
    });
    if (window.parent && window.parent !== window) {
      try {
        window.parent.postMessage({ type: "home-assistant/subscribe-properties" }, "*");
      } catch (_e) { /* ignore */ }
    }
    const fromHash = () => {
      const m = /(?:^#|&)ct=([A-Za-z0-9_-]{4,40})/.exec(window.location.hash || "");
      if (m) handleCaretakerDeepLinkPath(`/ct/${m[1]}`, "hash");
    };
    fromHash();
    window.addEventListener("hashchange", fromHash);
  }

  function renderCaretakerBaselineHint(wid, data) {
    const bl = data.baselines || {};
    const fmt = (v, d = 1) =>
      typeof v === "number" ? v.toLocaleString("de-DE", { minimumFractionDigits: d, maximumFractionDigits: d }) : "—";
    const refreshed = bl.refreshed_at
      ? new Date(bl.refreshed_at).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })
      : null;
    const relearnBtn = `<button type="button" class="caretaker-mini-btn admin-only" data-ct-action="baseline-refresh" title="Normalwerte jetzt neu aus dem HA-Verlauf lernen">↻ Neu lernen</button>`;
    const footer = `<div class="ct-baseline-foot"><span>${refreshed ? `Stand ${escapeHtml(refreshed)}` : "Noch nicht gelernt"}${bl.error ? ` · ⚠️ ${escapeHtml(bl.error)}` : ""}</span>${relearnBtn}</div>`;
    if (wid === "vitocal_health") {
      const prof = bl.ww_profile;
      if (!prof || !prof.hours) {
        return `<div class="caretaker-indicator-note ct-baseline-box" data-ct-baseline="ww">📈 <strong>Stufe 2 – gelernte Normalwerte:</strong> noch keine ausreichenden Verlaufsdaten (min. 10 Tage je Uhrzeit).${footer}</div>`;
      }
      const now = bl.ww_now || {};
      const vals = Object.values(prof.hours).map((h) => Number(h.p10)).filter(Number.isFinite);
      const lo = Math.min(...vals) - 2;
      const hi = Math.max(...vals) + 1;
      const bars = Array.from({ length: 24 }, (_, h) => {
        const e = prof.hours[String(h)];
        if (!e) return `<span class="ct-bl-bar is-empty" title="${h} Uhr: zu wenig Daten"></span>`;
        const pct = Math.max(6, Math.round(((Number(e.p10) - lo) / Math.max(1, hi - lo)) * 100));
        const cur = now.hour === h ? " is-now" : "";
        return `<span class="ct-bl-bar${cur}" style="height:${pct}%" title="${h} Uhr: übliche Untergrenze ${fmt(e.p10)} °C · Median ${fmt(e.median)} °C"></span>`;
      }).join("");
      return `
        <div class="caretaker-indicator-note ct-baseline-box" data-ct-baseline="ww">
          📈 <strong>Stufe 2 – gelerntes WW-Stundenprofil (${escapeHtml(String(prof.days || 0))} Tage):</strong>
          Liegt das Warmwasser unter der festen Schwelle, aber im für die Uhrzeit üblichen Bereich (z. B. nachts), gibt es <strong>keine</strong> Meldung.
          ${typeof now.floor_c === "number" ? `Jetzt (${String(now.hour).padStart(2, "0")} Uhr): übliche Untergrenze <strong>${fmt(now.floor_c)} °C</strong>.` : ""}
          <div class="ct-bl-chart" aria-label="Übliche WW-Untergrenze je Uhrzeit">${bars}</div>
          <div class="ct-bl-axis"><span>0</span><span>6</span><span>12</span><span>18</span><span>23 Uhr</span></div>
          ${footer}
        </div>`;
    }
    const model = bl.cop_model;
    if (!model) {
      return `<div class="caretaker-indicator-note ct-baseline-box" data-ct-baseline="cop">📈 <strong>Stufe 2 – COP-Modell:</strong> noch zu wenige vollständige Tage (min. 7 mit Wärme ≥ Mindestmenge).${footer}</div>`;
    }
    const nowC = bl.cop_now;
    const bTxt = fmt(model.b, 2);
    return `
      <div class="caretaker-indicator-note ct-baseline-box" data-ct-baseline="cop">
        📈 <strong>Stufe 2 – gelerntes COP-Modell (${escapeHtml(String(model.n))} Tage, ${fmt(model.t_min)} … ${fmt(model.t_max)} °C):</strong>
        COP ≈ ${fmt(model.a, 2)} + ${bTxt} × Außentemp. · Toleranz ±${fmt(Math.max(0.4, 2 * Number(model.sigma || 0)), 2)}.
        ${nowC ? `Heute erwartet: <strong>${fmt(nowC.expected, 2)}</strong> bei Ø ${fmt(nowC.outdoor_c)} °C (Meldung erst unter ${fmt(nowC.low_limit, 2)}).` : ""}
        Ein niedriger COP bei Kälte gilt damit als normal; gemeldet wird nur, was fürs Wetter ungewöhnlich ist.
        ${footer}
      </div>`;
  }

  const CT_AI_VERDICT_META = {
    push: { icon: "📲", label: "Push sinnvoll", cls: "is-push" },
    digest_only: { icon: "📝", label: "Nur Tagesbericht", cls: "is-digest" },
    known_pattern: { icon: "🔁", label: "Bekanntes Muster", cls: "is-known" },
  };

  function renderCaretakerAiBadge(ai) {
    if (!ai || (!ai.verdict && !ai.error)) return "";
    const meta = CT_AI_VERDICT_META[ai.verdict];
    if (!meta) {
      return `<div class="ct-ai-badge is-error" title="${escapeHtml(ai.error || "")}">🤖 ${escapeHtml(ai.error || "Kein KI-Urteil")}</div>`;
    }
    return `<div class="ct-ai-badge ${meta.cls}" title="${escapeHtml(ai.reason || "")}">🤖 KI: ${meta.icon} ${escapeHtml(meta.label)}${ai.reason ? ` – ${escapeHtml(ai.reason)}` : ""}</div>`;
  }

  function renderCaretakerAiJudgeSettings(cfg, data) {
    const aj = data.ai_judge || {};
    const models = Array.isArray(aj.models) && aj.models.length ? aj.models : ["gemini-3.5-flash-lite"];
    const cur = cfg.ai_judge_model || models[0];
    const noKey = !data.gemini_configured;
    return `
      <div class="caretaker-subblock ct-ai-settings">
        <div class="caretaker-subhead">
          <span>🤖 KI-Richter (Stufe 3 · Schattenmodus)</span>
          <button type="button" class="caretaker-mini-btn" data-ct-action="ai-judge-test" ${noKey ? "disabled" : ""}>🧪 Jetzt testen</button>
        </div>
        <label class="caretaker-check-row">
          <input type="checkbox" data-ct-path="ai_judge_enabled" ${cfg.ai_judge_enabled !== false ? "checked" : ""} ${noKey ? "disabled" : ""}>
          <span>Warnungen zusätzlich von der KI bewerten lassen ${noKey ? "(kein Gemini-Key)" : ""}</span>
        </label>
        <div class="caretaker-params-grid">
          <label class="caretaker-field">
            <span>Modell</span>
            <select data-ct-str="ai_judge_model" ${noKey ? "disabled" : ""}>
              ${models.map((m) => `<option value="${escapeHtml(m)}" ${m === cur ? "selected" : ""}>${escapeHtml(m)}</option>`).join("")}
            </select>
          </label>
          <label class="caretaker-field">
            <span>Max. KI-Abfragen pro Tag</span>
            <input type="number" min="0" max="200" step="5" value="${escapeHtml(String(cfg.ai_judge_daily_limit ?? 40))}" data-ct-num="ai_judge_daily_limit">
          </label>
        </div>
        <div class="ct-ai-hint">
          Schattenmodus: Die KI bekommt nur Messwerte, gelernte Normalwerte &amp; den 7-Tage-Verlauf und gibt ein Urteil ab
          (Push sinnvoll / Nur Tagesbericht / Bekanntes Muster). Es wird <b>nichts stummgeschaltet</b> – Pushes laufen weiter wie bisher.
          Rauch, Shelly-Schutz, Gefriertruhe, Garage und alle kritischen Meldungen gehen nie an die KI.
          Heute: ${escapeHtml(String(aj.calls_today ?? 0))} Abfragen.
        </div>
      </div>
    `;
  }

  const CT_LOG_VISIBLE_LIMIT = 5;

  function renderCaretakerCollapsibleLog(rowsArr, emptyHtml, visibleCount = CT_LOG_VISIBLE_LIMIT) {
    if (!rowsArr.length) return emptyHtml;
    const head = rowsArr.slice(0, visibleCount).join("");
    const rest = rowsArr.slice(visibleCount);
    if (!rest.length) {
      return `<div class="caretaker-log-list">${head}</div>`;
    }
    return `
      <div class="caretaker-log-list">${head}</div>
      <details class="detail-collapsible ct-log-more">
        <summary class="detail-collapsible-summary">Ältere anzeigen (${rest.length} weitere)</summary>
        <div class="detail-collapsible-body caretaker-log-list">${rest.join("")}</div>
      </details>
    `;
  }

  function renderCaretakerAiJudgeSection(data) {
    const aj = data.ai_judge || {};
    const items = Array.isArray(aj.items) ? aj.items : [];
    const wc = aj.week_counts || {};
    const stats = Object.keys(CT_AI_VERDICT_META)
      .map((k) => `<span class="ct-ai-stat ${CT_AI_VERDICT_META[k].cls}">${CT_AI_VERDICT_META[k].icon} ${escapeHtml(CT_AI_VERDICT_META[k].label)}: <b>${Number(wc[k] || 0)}</b></span>`)
      .join("");
    const rowItems = items.map((j) => {
      const meta = CT_AI_VERDICT_META[j.verdict];
      const head = meta ? `${meta.icon} ${meta.label}` : "⚠️ Kein Urteil";
      const conf = typeof j.confidence === "number" ? ` · ${Math.round(j.confidence * 100)} %` : "";
      const extra = [j.cached ? "Cache" : "", j.latency_ms ? `${(j.latency_ms / 1000).toLocaleString("de-DE", { maximumFractionDigits: 1 })} s` : ""].filter(Boolean).join(" · ");
      return `
        <div class="caretaker-log-row ct-ai-row ${meta ? meta.cls : "is-error"}">
          <span class="caretaker-log-time">${escapeHtml(j.local || "")}</span>
          <div class="caretaker-log-main">
            <div class="caretaker-log-title">${escapeHtml(head)}${escapeHtml(conf)} – ${escapeHtml(j.title || "")}</div>
            <div class="caretaker-log-msg">${escapeHtml(j.reason || j.error || "")}${extra ? ` <span class="ct-ai-meta">(${escapeHtml(extra)})</span>` : ""}</div>
          </div>
        </div>`;
    });
    const listBlock = renderCaretakerCollapsibleLog(
      rowItems,
      `<div class="blu-empty">Noch keine KI-Urteile. Sie entstehen automatisch, sobald eine Warnung per Push rausgeht.</div>`
    );
    return `
      <div class="detail-section">
        <div class="detail-section-head">
          <span class="detail-section-title">🤖 KI-Einschätzung (Schattenmodus)</span>
          <span class="detail-section-val">${aj.active ? "aktiv" : "aus"} · ${items.length}</span>
        </div>
        <div class="ct-ai-stats">${stats}<span class="ct-ai-stat-note">letzte 7 Tage (ohne Tests)</span></div>
        ${listBlock}
      </div>
    `;
  }

  async function testCaretakerAiJudge(btn) {
    if (state.familyMode) {
      showToast("Nur im Bearbeitungsmodus möglich.", "info");
      return;
    }
    if (btn) btn.disabled = true;
    try {
      const resp = await fetch("./api/caretaker/ai-judge/test", { method: "POST" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      if (caretakerData) caretakerData.ai_judge = data.ai_judge;
      const j = data.judgment || {};
      const meta = CT_AI_VERDICT_META[j.verdict];
      if (meta) {
        showToast(`KI${data.sample ? " (Testmeldung)" : ""}: ${meta.icon} ${meta.label} – ${j.reason || ""}`, "success");
      } else {
        showToast(`KI-Test: ${j.error || "kein Urteil"}`, "error");
      }
      renderCaretakerModal();
    } catch (err) {
      showToast(`KI-Test fehlgeschlagen: ${err.message}`, "error");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function refreshCaretakerBaselines() {
    if (state.familyMode) {
      showToast("Nur im Bearbeitungsmodus möglich.", "info");
      return;
    }
    try {
      const resp = await fetch("./api/caretaker/baselines/refresh", { method: "POST" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      if (caretakerData) caretakerData.baselines = data.baselines;
      const err = data.baselines && data.baselines.error;
      showToast(err ? `Lernen fehlgeschlagen: ${err}` : "Normalwerte neu gelernt", err ? "error" : "success");
      renderCaretakerModal();
    } catch (err) {
      showToast(`Lernen fehlgeschlagen: ${err.message}`, "error");
    }
  }

  function renderCaretakerTabChecks(data) {
    const cfg = data.config || {};
    const summary = data.summary || {};
    const presence = data.presence || {};
    const findings = Array.isArray(data.findings) ? data.findings : [];
    const suppressedFindings = Array.isArray(data.suppressed_findings)
      ? data.suppressed_findings
      : (data.eval && Array.isArray(data.eval.suppressed_findings) ? data.eval.suppressed_findings : []);
    const doors = Array.isArray(data.garage_doors) ? data.garage_doors : [];
    const domLabels = data.domain_labels || {};

    const overall = cfg.enabled === false ? "paused" : summary.overall_severity || "ok";
    const heroIcon =
      overall === "critical"
        ? "🚨"
        : overall === "warning"
          ? "⚠️"
          : overall === "info"
            ? "ℹ️"
            : overall === "paused"
              ? "⏸"
              : "✅";
    const lastCheckStr = (data.eval && data.eval.local_time)
      ? new Date(data.eval.local_time).toLocaleString("de-DE", {
          day: "2-digit",
          month: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
        })
      : "Wird ermittelt…";

    const trackers = Array.isArray(presence.trackers) ? presence.trackers : [];
    const enabledTrackers = trackers.filter((t) => t.enabled);
    const trackerCards = (enabledTrackers.length ? enabledTrackers : trackers)
      .map((t) => {
        const stCls =
          t.state === "home" ? "is-home" : t.state === "away" ? "is-away" : "is-unknown";
        const stLbl =
          t.state === "home" ? "🏠 Daheim" : t.state === "away" ? "🚗 Weg" : "❓ Unbekannt";
        const reasonTxt = t.reason && !(t.state === "away" && t.reason === "Nicht im WLAN")
          ? `<span class="caretaker-presence-reason">${escapeHtml(t.reason)}</span>`
          : "";
        return `
          <div class="caretaker-presence-chip ${stCls}">
            <div class="caretaker-presence-left">
              <span class="caretaker-presence-name">${escapeHtml(t.label || t.entity_id)}</span>
              ${reasonTxt}
            </div>
            <span class="caretaker-presence-state">${stLbl}</span>
          </div>
        `;
      })
      .join("");

    const vetoBanner = presence.house_veto && presence.house_veto_reason
      ? `<div class="caretaker-veto-banner">🛡️ <strong>Haus bewohnt (Abwesenheit pausiert):</strong> ${escapeHtml(presence.house_veto_reason)}</div>`
      : "";

    const awayNote = presence.all_away
      ? `Alle abwesend seit ${Math.round(Number(presence.away_minutes || 0))} Min.${
          presence.heating_setback_active ? " · 🌡️ Heizungs-Absenkung aktiv" : ""
        }`
      : presence.house_veto && (presence.home_count || 0) === 0
        ? `Haus bewohnt (${presence.house_veto_reason || "Lebenszeichen"})`
        : `${presence.home_count || 0} von ${presence.total_enabled || 0} Personen daheim`;

    const doorsHtml = doors.length
      ? `<div class="detail-section">
          <div class="detail-section-head">
            <span class="detail-section-title">🚪 Garagentore (Live-Magnetsensor)</span>
            <span class="detail-section-val">${escapeHtml(((cfg.garage || {}).action_mode === "push_and_close") ? "Auto-Schließen aktiv" : ((cfg.garage || {}).action_mode === "off" ? "Aus" : "Nur Push"))}</span>
          </div>
          <div class="caretaker-door-grid">
            ${doors
              .map((door) => {
                const badge = !door.door_sensor_present
                  ? `<span class="caretaker-pill is-neutral">Kein Sensor</span>`
                  : door.door_open
                    ? `<span class="caretaker-pill is-crit">🔓 OFFEN</span>`
                    : `<span class="caretaker-pill is-ok">🔒 Geschlossen</span>`;
                return `
                  <button type="button" class="caretaker-door-card" data-ct-open-device="${escapeHtml(door.id)}">
                    <div>
                      <div class="caretaker-door-name">${escapeHtml(door.name)}</div>
                      <div class="caretaker-door-sub">${escapeHtml(door.ip || door.room || "")}</div>
                    </div>
                    ${badge}
                  </button>
                `;
              })
              .join("")}
          </div>
        </div>`
      : "";

    const alertFindings = findings.filter((f) => f.severity !== "ok");
    const okFindings = findings.filter((f) => f.severity === "ok");
    const focusMatch = findCaretakerFocusFinding(findings);
    const focusBannerHtml = renderCaretakerPushFocusBanner(data, focusMatch, suppressedFindings);

    const formatSuppressedBadge = (s) => {
      if (s.mode === "mute_24h") {
        const rem = Math.max(0, Number(s.remaining_minutes ?? 0));
        if (rem >= 60) {
          const h = Math.floor(rem / 60);
          const m = rem % 60;
          return m > 0 ? `🔕 noch ${h} Std. ${m} Min.` : `🔕 noch ${h} Std.`;
        }
        return `🔕 noch ${rem} Min.`;
      }
      if (s.mode === "until_resolved") {
        return "👁️ Bis behoben";
      }
      return s.active_now === false ? "📦 Archiviert (behoben)" : "📦 Archiviert";
    };

    const renderFindingCard = (f) => {
      const sev = f.severity || "ok";
      const fid = String(f.id || f.watcher_id || "");
      const focusCls = focusMatch && focusMatch === f ? " is-deeplink-focus" : "";
      const ico = sev === "critical" ? "🚨" : sev === "warning" ? "⚠️" : sev === "info" ? "ℹ️" : "✅";
      const domTxt = domLabels[f.domain] || f.domain || "";
      const jumpBtn = f.device_id
        ? `<button type="button" class="caretaker-jump-btn" data-ct-open-device="${escapeHtml(f.device_id)}">Öffnen ›</button>`
        : "";

      if (sev === "ok") {
        return `
          <div class="caretaker-finding-card sev-ok${focusCls}" data-ct-card-id="${escapeHtml(fid)}">
            <div class="caretaker-finding-top">
              <div class="caretaker-finding-title">${ico} ${escapeHtml(f.title || f.watcher_id)}</div>
              <div class="caretaker-finding-right">
                <span class="caretaker-domain-tag">${escapeHtml(domTxt)}</span>
                ${jumpBtn}
              </div>
            </div>
            <div class="caretaker-finding-msg">${escapeHtml(f.message || "")}</div>
          </div>
        `;
      }

      const isSmokeCritical = f.watcher_id === "smoke_detectors" && sev === "critical";
      const canMute24h = !isSmokeCritical;
      const canIgnoreArchive = sev !== "critical";
      const trayW = canIgnoreArchive ? 210 : 78;
      const isOpen = !state.familyMode && canMute24h && caretakerOpenSwipeId === fid;

      const muteToggleBtn = canMute24h
        ? `<button type="button" class="caretaker-mute-toggle admin-only ${isOpen ? "is-open" : ""}" data-ct-swipe-toggle="${escapeHtml(fid)}" title="Stummschalten / Archivieren" aria-label="Aktionen für Hinweis einblenden">🔕</button>`
        : "";

      const actionsHtml = canMute24h
        ? `
          <div class="caretaker-finding-actions admin-only" style="width:${trayW}px">
            <button type="button" class="caretaker-swipe-act is-mute" data-ct-suppress-mode="mute_24h" data-ct-finding-id="${escapeHtml(fid)}" title="24 Stunden stummschalten">
              <span>🔕</span><span>24 Std.</span>
            </button>
            ${
              canIgnoreArchive
                ? `
                  <button type="button" class="caretaker-swipe-act is-ignore" data-ct-suppress-mode="until_resolved" data-ct-finding-id="${escapeHtml(fid)}" title="Ignorieren bis behoben">
                    <span>👁️</span><span>Behoben</span>
                  </button>
                  <button type="button" class="caretaker-swipe-act is-archive" data-ct-suppress-mode="archive" data-ct-finding-id="${escapeHtml(fid)}" title="Archivieren bis sich die Meldung ändert">
                    <span>📦</span><span>Archiv</span>
                  </button>
                `
                : ""
            }
          </div>
        `
        : "";

      return `
        <div
          class="caretaker-finding-swipe-wrap ${isOpen ? "is-open" : ""} ${!canMute24h ? "is-locked" : ""}"
          data-ct-finding-id="${escapeHtml(fid)}"
          data-ct-tray-w="${trayW}"
          data-ct-can-mute="${canMute24h ? "true" : "false"}"
          data-ct-swipe-locked="${canMute24h ? "false" : "true"}"
        >
          ${actionsHtml}
          <div
            class="caretaker-finding-card sev-${escapeHtml(sev)}${focusCls}"
            data-ct-card-id="${escapeHtml(fid)}"
            ${isOpen ? `style="transform: translateX(-${trayW}px)"` : ""}
          >
            <div class="caretaker-finding-top">
              <div class="caretaker-finding-title">${ico} ${escapeHtml(f.title || f.watcher_id)}</div>
              <div class="caretaker-finding-right">
                <span class="caretaker-domain-tag">${escapeHtml(domTxt)}</span>
                ${jumpBtn}
                ${muteToggleBtn}
              </div>
            </div>
            <div class="caretaker-finding-msg">${escapeHtml(f.message || "")}</div>
          </div>
        </div>
      `;
    };

    const renderSuppressedRow = (s) => {
      const fid = String(s.finding_id || s.watcher_id || "");
      const sev = s.severity || "warning";
      const ico = sev === "critical" ? "🚨" : sev === "warning" ? "⚠️" : "ℹ️";
      const domTxt = domLabels[s.domain] || s.domain_label || s.domain || "";
      const badgeTxt = formatSuppressedBadge(s);
      const canReactivate = s.active_now !== false || s.mode === "archive";
      return `
        <div class="caretaker-archive-row ${s.active_now === false ? "is-resolved" : ""}">
          <div class="caretaker-archive-main">
            <div class="caretaker-finding-top">
              <div class="caretaker-finding-title">${ico} ${escapeHtml(s.title || fid)}</div>
              <div class="caretaker-finding-right">
                <span class="caretaker-pill is-neutral">${escapeHtml(badgeTxt)}</span>
                <span class="caretaker-domain-tag">${escapeHtml(domTxt)}</span>
              </div>
            </div>
            <div class="caretaker-finding-msg">${escapeHtml(s.message || "")}</div>
          </div>
          <div class="caretaker-archive-actions admin-only">
            ${
              canReactivate
                ? `<button type="button" class="caretaker-mini-btn" data-ct-unsuppress="${escapeHtml(fid)}" title="Sofort wieder aktivieren">↻ Aktivieren</button>`
                : ""
            }
            <button type="button" class="caretaker-mini-btn is-del" data-ct-unsuppress-delete="${escapeHtml(fid)}" title="Aus Archiv entfernen">🗑️</button>
          </div>
        </div>
      `;
    };

    const hasSwipeableAlert = alertFindings.some(
      (f) => !(f.watcher_id === "smoke_detectors" && f.severity === "critical")
    );
    const swipeHintHtml = hasSwipeableAlert
      ? `<div class="caretaker-swipe-hint admin-only">Tipp: Hinweis nach links wischen (Durchwisch = 24 Std. stumm) oder 🔕 tippen.</div>`
      : "";

    return `
      ${focusBannerHtml}
      <div class="caretaker-hero sev-${escapeHtml(overall)}">
        <div class="caretaker-hero-main">
          <div class="caretaker-hero-title">${heroIcon} ${escapeHtml(summary.headline || "Bereit")}</div>
          <div class="caretaker-hero-sub">
            Letzter Check: ${escapeHtml(lastCheckStr)}
            ${data.in_quiet_hours ? " · 🌙 Ruhezeit (nur Notfälle per Push)" : ""}
          </div>
        </div>
        <button type="button" class="detail-pill" data-ct-action="check-now" ${caretakerLoading ? "disabled" : ""}>
          ${caretakerLoading ? "⏳ Prüfe…" : "🔄 Jetzt prüfen"}
        </button>
      </div>

      <div class="detail-section">
        <div class="detail-section-head">
          <span class="detail-section-title">🏠 Familien-Anwesenheit</span>
          <span class="detail-section-val">${escapeHtml(awayNote)}</span>
        </div>
        <div class="caretaker-presence-grid">${trackerCards || `<div class="blu-empty">Keine Smartphone-Tracker konfiguriert.</div>`}</div>
        ${vetoBanner}
      </div>

      ${renderCaretakerNotstromCard(data)}

      ${doorsHtml}

      <div class="detail-section">
        <div class="detail-section-head">
          <span class="detail-section-title">Aktive Hinweise &amp; Meldungen</span>
          <span class="detail-section-val">${alertFindings.length}</span>
        </div>
        ${swipeHintHtml}
        <div class="caretaker-findings-list">
          ${
            alertFindings.length
              ? alertFindings.map(renderFindingCard).join("")
              : `<div class="fw-all-ok">✅ Alle aktiven Wächter melden derzeit keine Störungen oder Auffälligkeiten.</div>`
          }
        </div>
      </div>

      ${
        suppressedFindings.length
          ? `<div class="detail-section">
              <details class="detail-collapsible" data-ct-archive-details ${caretakerArchiveOpen ? "open" : ""}>
                <summary class="detail-collapsible-summary">📦 Stumm &amp; Archiviert (${suppressedFindings.length})</summary>
                <div class="detail-collapsible-body caretaker-findings-list">
                  ${suppressedFindings.map(renderSuppressedRow).join("")}
                </div>
              </details>
            </div>`
          : ""
      }

      ${
        okFindings.length
          ? `<div class="detail-section">
              <details class="detail-collapsible" ${alertFindings.length === 0 || (focusMatch && focusMatch.severity === "ok") ? "open" : ""}>
                <summary class="detail-collapsible-summary">✅ Unauffällige Wächter (${okFindings.length})</summary>
                <div class="detail-collapsible-body caretaker-findings-list">
                  ${okFindings.map(renderFindingCard).join("")}
                </div>
              </details>
            </div>`
          : ""
      }
    `;
  }

  function renderCaretakerTabReports(data) {
    const reports = Array.isArray(data.daily_reports) ? data.daily_reports : [];
    const latest = reports[0] || null;
    const older = reports.slice(1);
    const logs = Array.isArray(data.event_log) ? data.event_log : [];
    const pushes = Array.isArray(data.push_log) ? data.push_log : [];
    const pushRows = pushes.map(
      (pp) => `
        <button type="button" class="caretaker-log-row caretaker-push-row sev-${escapeHtml(pp.severity || "info")}" data-ct-push-focus="${escapeHtml(pp.id || "")}">
          <span class="caretaker-log-time">${escapeHtml(pp.local || "")}</span>
          <div class="caretaker-log-main">
            <div class="caretaker-log-title">${escapeHtml(pp.title || "")}</div>
            <div class="caretaker-log-msg">${escapeHtml(pp.message || "")}</div>
            ${renderCaretakerAiBadge(pp.ai, data)}
          </div>
          <span class="caretaker-push-row-go">›</span>
        </button>
      `
    );
    const pushesBlock = renderCaretakerCollapsibleLog(
      pushRows,
      `<div class="blu-empty">Noch keine Push-Meldungen gesendet.</div>`
    );

    const renderReportCard = (rep, isHero = false) => {
      const kpis = rep.kpis || {};
      const chipParts = [];
      if (typeof kpis.pv_day_kwh === "number") chipParts.push(`☀️ ${kpis.pv_day_kwh.toLocaleString("de-DE", { maximumFractionDigits: 1 })} kWh`);
      if (typeof kpis.byd_soc_pct === "number") {
        const disPart = typeof kpis.byd_discharge_day_kwh === "number" && kpis.byd_discharge_day_kwh > 0
          ? ` (−${kpis.byd_discharge_day_kwh.toLocaleString("de-DE", { maximumFractionDigits: 1 })} kWh)`
          : "";
        chipParts.push(`🔋 ${kpis.byd_soc_pct} %${disPart}`);
      }
      if (typeof kpis.vitocal_heat_kwh === "number") chipParts.push(`🔥 ${kpis.vitocal_heat_kwh.toLocaleString("de-DE", { maximumFractionDigits: 1 })} kWh`);
      if (typeof kpis.vitocal_cop === "number") chipParts.push(`COP ${kpis.vitocal_cop.toLocaleString("de-DE", { maximumFractionDigits: 2 })}`);
      if (typeof kpis.recordings_today === "number") chipParts.push(`📷 ${kpis.recordings_today} Clips`);
      if (kpis.presence_text) chipParts.push(`🏠 ${kpis.presence_text}`);

      const srcBadge = rep.source === "gemini"
        ? `<span class="caretaker-pill is-info">🤖 Gemini</span>`
        : `<span class="caretaker-pill is-neutral">📴 Offline</span>`;

      return `
        <div class="caretaker-report-card ${isHero ? "is-hero" : ""}">
          <div class="caretaker-report-head">
            <span class="caretaker-report-date">${escapeHtml(rep.label || rep.date || "Bericht")}</span>
            ${srcBadge}
          </div>
          ${chipParts.length ? `<div class="caretaker-kpi-chips">${chipParts.map((c) => `<span>${escapeHtml(c)}</span>`).join("")}</div>` : ""}
          <div class="caretaker-report-text">${escapeHtml(rep.text || "").replace(/\n/g, "<br>")}</div>
        </div>
      `;
    };

    const logRows = logs.map(
      (ev) => `
        <div class="caretaker-log-row sev-${escapeHtml(ev.severity || "info")}">
          <span class="caretaker-log-time">${escapeHtml(ev.local || "")}</span>
          <div class="caretaker-log-main">
            <div class="caretaker-log-title">${escapeHtml(ev.title || "")}</div>
            <div class="caretaker-log-msg">${escapeHtml(ev.message || "")}</div>
          </div>
        </div>
      `
    );
    const logsBlock = renderCaretakerCollapsibleLog(
      logRows,
      `<div class="blu-empty">Noch keine Hausmeister-Ereignisse protokolliert.</div>`
    );

    return `
      <div class="detail-section admin-only">
        <div class="detail-section-head">
          <span class="detail-section-title">Manuelle Aktionen (Bearbeitungsmodus)</span>
        </div>
        <div class="detail-pill-row">
          <button type="button" class="detail-pill" data-ct-action="report-only" ${caretakerSaving ? "disabled" : ""}>
            📝 Tagesbericht jetzt erstellen
          </button>
          <button type="button" class="detail-pill active" data-ct-action="report-push" ${caretakerSaving ? "disabled" : ""}>
            📲 Erstellen &amp; per Push senden
          </button>
          <button type="button" class="detail-pill" data-ct-action="test-push">
            🔔 Test-Push
          </button>
        </div>
      </div>

      <div class="detail-section">
        <div class="detail-section-head">
          <span class="detail-section-title">📋 Aktueller Tagesbericht</span>
          <span class="detail-section-val">${escapeHtml((data.config || {}).daily_report_time || "20:00")} Uhr</span>
        </div>
        ${latest ? renderReportCard(latest, true) : `<div class="blu-empty">Noch kein Tagesbericht vorhanden. Täglich automatisch um ${escapeHtml((data.config || {}).daily_report_time || "20:00")} Uhr.</div>`}
      </div>

      ${
        older.length
          ? `<div class="detail-section">
              <details class="detail-collapsible">
                <summary class="detail-collapsible-summary">📅 Archiv (${older.length} weitere Berichte)</summary>
                <div class="detail-collapsible-body caretaker-findings-list">
                  ${older.map((r) => renderReportCard(r, false)).join("")}
                </div>
              </details>
            </div>`
          : ""
      }

      ${renderCaretakerAiJudgeSection(data)}

      <div class="detail-section">
        <div class="detail-section-head">
          <span class="detail-section-title">📲 Gesendete Push-Meldungen</span>
          <span class="detail-section-val">${pushes.length} · 14 Tage</span>
        </div>
        ${pushesBlock}
      </div>

      <div class="detail-section">
        <div class="detail-section-head">
          <span class="detail-section-title">📜 Ereignis- &amp; Aktionsprotokoll</span>
          <span class="detail-section-val">${logs.length} · 14 Tage</span>
        </div>
        ${logsBlock}
      </div>
    `;
  }

  function renderCaretakerTimePicker(value, targetSpec, labelText) {
    const raw = String(value || "20:00").trim();
    const m = /^(\d{1,2}):(\d{1,2})/.exec(raw);
    const curH = m ? Math.max(0, Math.min(23, Number(m[1]))) : 20;
    const curM = m ? Math.max(0, Math.min(59, Number(m[2]))) : 0;
    let hOpts = "";
    for (let h = 0; h < 24; h += 1) {
      const hs = String(h).padStart(2, "0");
      hOpts += `<option value="${hs}" ${h === curH ? "selected" : ""}>${hs}</option>`;
    }
    let mOpts = "";
    for (let min = 0; min < 60; min += 1) {
      const ms = String(min).padStart(2, "0");
      mOpts += `<option value="${ms}" ${min === curM ? "selected" : ""}>${ms}</option>`;
    }
    return `
      <div class="caretaker-field">
        <span>${escapeHtml(labelText)}</span>
        <div class="caretaker-time-picker" data-ct-time-group="${escapeHtml(targetSpec)}">
          <select class="caretaker-time-sel" data-ct-time-part="h" aria-label="${escapeHtml(labelText)} Stunde">${hOpts}</select>
          <span class="caretaker-time-sep" aria-hidden="true">:</span>
          <select class="caretaker-time-sel" data-ct-time-part="m" aria-label="${escapeHtml(labelText)} Minute">${mOpts}</select>
        </div>
      </div>
    `;
  }

  function renderCaretakerTabSettings(data) {
    if (state.familyMode) return "";
    const cfg = caretakerDraft || data.config || {};
    const pr = cfg.presence || {};
    const ga = cfg.garage || {};
    const ns = cfg.notstrom || {};
    const watchers = cfg.watchers || {};
    const catalog = data.watcher_catalog || {};
    const domLabels = data.domain_labels || {};
    const candEvu = Array.isArray(data.candidate_evu_shellys) ? data.candidate_evu_shellys : [];

    const notifySet = new Set(cfg.notify_services || []);
    const allNotify = Array.from(new Set([...(data.notify_services || []), ...(cfg.notify_services || [])])).sort();
    const mediaPlayers = Array.isArray(data.media_players) ? data.media_players : [];
    const selectedPlayers = new Set(ga.tts_players || []);
    const candTrackers = Array.isArray(data.candidate_trackers) ? data.candidate_trackers : [];
    const activeTrackerMap = new Map((pr.trackers || []).map((t) => [t.entity_id, t]));
    const candLights = Array.isArray(data.candidate_lights) ? data.candidate_lights : [];
    const excludedLights = new Set(pr.lights_excluded_ids || []);
    const doors = Array.isArray(data.garage_doors) ? data.garage_doors : [];

    const domOrder = ["presence", "security", "heating", "pv", "appliances", "infra", "energy"];
    const watcherSectionsHtml = domOrder
      .map((domKey) => {
        const wIds = Object.keys(catalog).filter((wid) => catalog[wid].domain === domKey);
        if (!wIds.length) return "";
        const rowsHtml = wIds
          .map((wid) => {
            const meta = catalog[wid] || {};
            const w = watchers[wid] || meta;
            const wParams = Object.assign({}, meta.params || {}, w.params || {});
            const paramKeys = Object.keys(wParams);
            const paramsHtml = paramKeys.length
              ? `<div class="caretaker-params-grid">
                  ${paramKeys
                    .map((pkey) => {
                      const pmeta = CT_PARAM_META[pkey] || { label: pkey, type: typeof wParams[pkey] === "boolean" ? "bool" : "number" };
                      const pval = wParams[pkey];
                      if (pmeta.type === "bool") {
                        return `
                          <label class="caretaker-check-row compact">
                            <input type="checkbox" data-ct-wparam="${escapeHtml(wid)}|${escapeHtml(pkey)}" data-ptype="bool" ${pval ? "checked" : ""}>
                            <span>${escapeHtml(pmeta.label)}</span>
                          </label>
                        `;
                      }
                      if (pmeta.type === "time") {
                        return renderCaretakerTimePicker(
                          pval || "21:00",
                          `wparam:${wid}|${pkey}`,
                          pmeta.label
                        );
                      }
                      const attrs = `min="${pmeta.min ?? ""}" max="${pmeta.max ?? ""}" step="${pmeta.step ?? "any"}"`;
                      return `
                        <label class="caretaker-field">
                          <span>${escapeHtml(pmeta.label)}</span>
                          <input type="number" ${attrs} value="${escapeHtml(String(pval ?? ""))}" data-ct-wparam="${escapeHtml(wid)}|${escapeHtml(pkey)}" data-ptype="number">
                        </label>
                      `;
                    })
                    .join("")}
                </div>`
              : "";

            const vitocalLiveHintHtml =
              wid === "vitocal_health"
                ? (() => {
                    const wwi = data.vitocal_ww_info || {};
                    const curTxt =
                      typeof wwi.current_c === "number"
                        ? `${wwi.current_c.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C`
                        : "—";
                    if (typeof wwi.target_c === "number" && typeof wwi.hysteresis_ein_k === "number") {
                      const bufVal = Number(wParams.ww_hyst_buffer_k ?? wwi.buffer_k ?? 2.0);
                      const swOn = Number((wwi.target_c - wwi.hysteresis_ein_k).toFixed(1));
                      const effThr = Math.max(20, Number((swOn - bufVal).toFixed(1)));
                      return `<div id="ct-vitocal-ww-live" class="caretaker-indicator-note">📐 <strong>Live aus HA:</strong> WW ${escapeHtml(curTxt)} · Soll ${escapeHtml(String(wwi.target_c).replace(".", ","))} °C − Hysterese ${escapeHtml(String(wwi.hysteresis_ein_k).replace(".", ","))} K = Einschaltpunkt ${escapeHtml(String(swOn).replace(".", ","))} °C · − ${escapeHtml(String(bufVal).replace(".", ","))} K Puffer ⇒ <strong>Warnschwelle ${escapeHtml(String(effThr).replace(".", ","))} °C</strong> (nur wenn nicht aktiv aufheizend).</div>`;
                    }
                    const fbVal = Number(wParams.min_ww_temp_c ?? wwi.fallback_min_c ?? 40.0);
                    return `<div id="ct-vitocal-ww-live" class="caretaker-indicator-note">📐 HA-Sollwert/Hysterese aktuell nicht verfügbar · Fallback-Schwelle <strong>${escapeHtml(String(fbVal).replace(".", ","))} °C</strong> (WW aktuell: ${escapeHtml(curTxt)}).</div>`;
                  })()
                : "";

            return `
              <div class="caretaker-watcher-card ${w.enabled === false ? "is-disabled" : ""}">
                <div class="caretaker-watcher-head">
                  <label class="caretaker-switch-label">
                    <input type="checkbox" data-ct-wfield="${escapeHtml(wid)}|enabled" ${w.enabled !== false ? "checked" : ""}>
                    <strong>${escapeHtml(meta.title || wid)}</strong>
                  </label>
                  <label class="caretaker-emergency-tag" title="Durchbricht Ruhezeit nachts sofort">
                    <input type="checkbox" data-ct-wfield="${escapeHtml(wid)}|emergency" ${w.emergency ? "checked" : ""}>
                    <span>🚨 Notfall</span>
                  </label>
                </div>
                <div class="caretaker-watcher-desc">${escapeHtml(meta.description || "")}</div>
                <div class="caretaker-watcher-controls">
                  <label class="caretaker-field">
                    <span>Benachrichtigung</span>
                    <select data-ct-wfield="${escapeHtml(wid)}|notify">
                      <option value="push" ${w.notify === "push" ? "selected" : ""}>Sofort-Push</option>
                      <option value="digest" ${w.notify === "digest" ? "selected" : ""}>Nur Tagesbericht</option>
                      <option value="off" ${w.notify === "off" ? "selected" : ""}>Stumm / Aus</option>
                    </select>
                  </label>
                  <label class="caretaker-field">
                    <span>Cooldown (Min.)</span>
                    <input type="number" min="5" max="1440" step="5" value="${escapeHtml(String(w.cooldown_min ?? 60))}" data-ct-wfield="${escapeHtml(wid)}|cooldown_min">
                  </label>
                </div>
                ${vitocalLiveHintHtml}
                ${wid === "vitocal_health" || wid === "vitocal_cop" ? renderCaretakerBaselineHint(wid, data) : ""}
                ${paramsHtml}
              </div>
            `;
          })
          .join("");

        return `
          <details class="detail-collapsible" ${domKey === "security" || domKey === "pv" ? "open" : ""}>
            <summary class="detail-collapsible-summary">${escapeHtml(domLabels[domKey] || domKey)} (${wIds.length})</summary>
            <div class="detail-collapsible-body caretaker-findings-list">${rowsHtml}</div>
          </details>
        `;
      })
      .join("");

    return `
      <div class="caretaker-save-bar ${caretakerDirty ? "is-dirty" : ""}">
        <span class="caretaker-save-hint">${caretakerDirty ? "● Ungespeicherte Änderungen" : "✓ Gespeichert"}</span>
        <div class="caretaker-save-actions">
          ${caretakerDirty ? `<button type="button" class="detail-pill" data-ct-action="discard-draft">↩ Verwerfen</button>` : ""}
          <button type="button" class="detail-pill active" data-ct-action="save-config" ${caretakerSaving ? "disabled" : ""}>
            ${caretakerSaving ? "⏳ Speichere…" : "💾 Speichern"}
          </button>
        </div>
      </div>

      <div class="detail-section">
        <div class="detail-section-head">
          <span class="detail-section-title">⚙️ Allgemein, Tagesbericht &amp; Ruhezeit</span>
        </div>
        <div class="caretaker-form-grid">
          <label class="caretaker-check-row">
            <input type="checkbox" data-ct-path="enabled" ${cfg.enabled !== false ? "checked" : ""}>
            <span>Smartphone-Hausmeister aktiv</span>
          </label>
          <label class="caretaker-check-row">
            <input type="checkbox" data-ct-path="daily_report_enabled" ${cfg.daily_report_enabled !== false ? "checked" : ""}>
            <span>Täglicher Bericht aktiv</span>
          </label>
          <label class="caretaker-check-row">
            <input type="checkbox" data-ct-path="quiet_hours_enabled" ${cfg.quiet_hours_enabled !== false ? "checked" : ""}>
            <span>Nacht-Ruhezeit aktiv (nur Notfälle pushen)</span>
          </label>
          <label class="caretaker-check-row">
            <input type="checkbox" data-ct-path="gemini_briefing_enabled" ${cfg.gemini_briefing_enabled !== false ? "checked" : ""} ${data.gemini_configured ? "" : "disabled"}>
            <span>Gemini-Zusammenfassung für Bericht ${data.gemini_configured ? `(${escapeHtml(data.gemini_model || "Gemini")})` : "(nicht konfiguriert)"}</span>
          </label>
        </div>
        <div class="caretaker-params-grid">
          <label class="caretaker-field">
            <span>Prüfintervall (Sek.)</span>
            <input type="number" min="15" max="600" step="15" value="${escapeHtml(String(cfg.check_interval_s ?? 60))}" data-ct-num="check_interval_s">
          </label>
          ${renderCaretakerTimePicker(cfg.daily_report_time || "20:00", "root:daily_report_time", "Tagesbericht Uhrzeit")}
          ${renderCaretakerTimePicker(cfg.quiet_start || "22:00", "root:quiet_start", "Ruhezeit Start")}
          ${renderCaretakerTimePicker(cfg.quiet_end || "07:00", "root:quiet_end", "Ruhezeit Ende")}
        </div>
        ${renderCaretakerAiJudgeSettings(cfg, data)}
        <div class="caretaker-subblock">
          <div class="caretaker-subhead">
            <span>📲 Push-Empfänger (Home Assistant)</span>
            <button type="button" class="caretaker-mini-btn" data-ct-action="test-push">🔔 Test-Push</button>
          </div>
          <div class="caretaker-check-list">
            ${
              allNotify.length
                ? allNotify
                    .map(
                      (svc) => `
                        <label class="caretaker-check-row compact">
                          <input type="checkbox" data-ct-notify="${escapeHtml(svc)}" ${notifySet.has(svc) ? "checked" : ""}>
                          <span>notify.${escapeHtml(svc)}</span>
                        </label>
                      `
                    )
                    .join("")
                : `<div class="blu-empty">Keine Mobile-App Push-Dienste gefunden.</div>`
            }
          </div>
        </div>
      </div>

      <div class="detail-section">
        <div class="detail-section-head">
          <span class="detail-section-title">🏠 Anwesenheit, Lebenszeichen, Licht &amp; Heizung</span>
        </div>
        <div class="caretaker-subblock">
          <div class="caretaker-subhead"><span>Überwachte Familien-Smartphones (FRITZ!Box &amp; devolo-WLAN)</span></div>
          <div class="caretaker-check-list">
            ${candTrackers
              .map((tr) => {
                const active = activeTrackerMap.get(tr.entity_id);
                const checked = Boolean(active && active.enabled);
                const rawSt = String(tr.state || "unknown").toLowerCase();
                const stText =
                  rawSt === "home" || rawSt === "dahoam"
                    ? "🏠 Daheim"
                    : rawSt === "not_home" || rawSt === "away"
                      ? "🚗 Unterwegs"
                      : "Unbekannt";
                const viaNote = tr.reason && rawSt === "home" ? ` · ${tr.reason}` : "";
                return `
                  <label class="caretaker-check-row compact">
                    <input type="checkbox" data-ct-tracker="${escapeHtml(tr.entity_id)}" data-tlabel="${escapeHtml(tr.name || tr.entity_id)}" ${checked ? "checked" : ""}>
                    <span>${escapeHtml(tr.name || tr.entity_id)} <small>(${stText}${escapeHtml(viaNote)})</small></span>
                  </label>
                `;
              })
              .join("")}
          </div>
          <div class="caretaker-form-grid" style="margin-top:8px">
            <label class="caretaker-check-row compact">
              <input type="checkbox" data-ct-pr-bool="merge_mac_trackers" ${pr.merge_mac_trackers !== false ? "checked" : ""}>
              <span>FRITZ!Box &amp; devolo-WLAN automatisch per MAC zusammenführen</span>
            </label>
          </div>
        </div>
        ${(() => {
          const sigCatalog = data.presence_signal_catalog || {};
          const sigCfg = pr.signals || {};
          const liveById = new Map(((data.presence || {}).signals || []).map((s) => [s.id, s]));

          // Resolve person_signals map cleanly (with legacy fallback)
          const personSignals = {};
          if (pr.person_signals && typeof pr.person_signals === "object") {
            Object.entries(pr.person_signals).forEach(([tid, list]) => {
              if (Array.isArray(list)) personSignals[tid] = [...list];
            });
          } else {
            Object.entries(sigCatalog).forEach(([sid, meta]) => {
              if (!meta || !meta.owner_tracker) return;
              const en = sigCfg[sid] !== undefined ? Boolean(sigCfg[sid]) : meta.default_enabled !== false;
              if (en) {
                personSignals[meta.owner_tracker] = personSignals[meta.owner_tracker] || [];
                if (!personSignals[meta.owner_tracker].includes(sid)) {
                  personSignals[meta.owner_tracker].push(sid);
                }
              }
            });
          }

          // Collect live silenced device IDs from draft assignments + catalog
          const draftSilencedDevIds = new Set();
          (candTrackers.length ? candTrackers : (pr.trackers || [])).forEach((tr) => {
            const actTr = activeTrackerMap.get(tr.entity_id);
            const trEn = actTr ? Boolean(actTr.enabled) : Boolean(tr.enabled);
            if (!trEn) return;
            (personSignals[tr.entity_id] || []).forEach((sid) => {
              const meta = sigCatalog[sid];
              if (sid.startsWith("sig:dev:")) draftSilencedDevIds.add(sid.slice(8));
              if (meta && Array.isArray(meta.device_ids)) {
                meta.device_ids.forEach((did) => draftSilencedDevIds.add(did));
              }
            });
          });

          const assignableEntries = Object.entries(sigCatalog).filter(([, m]) => m && m.assignable !== false);
          const groupOrder = [
            { key: "personal", title: "⌚ Wearables, Tablets & PCs" },
            { key: "media", title: "📺 TVs & Media-Player" },
            { key: "lights", title: "💡 Raumlichter & Schalter (60-Min.-Impuls · keine Meldungen)" },
          ];
          const trackerFirstNames = new Map(
            (candTrackers.length ? candTrackers : (pr.trackers || [])).map((t) => [
              t.entity_id,
              String(t.name || t.label || t.entity_id).split("·")[0].trim(),
            ])
          );

          const personCardsHtml = (candTrackers.length ? candTrackers : (pr.trackers || []))
            .map((tr) => {
              const tid = tr.entity_id;
              const actTr = activeTrackerMap.get(tid);
              const trEnabled = actTr ? Boolean(actTr.enabled) : Boolean(tr.enabled);
              const personName = trackerFirstNames.get(tid) || tid;
              const assigned = Array.isArray(personSignals[tid]) ? personSignals[tid] : [];
              const assignedSet = new Set(assigned);

              const chipsHtml = assigned.length
                ? assigned
                    .map((sid) => {
                      const meta = sigCatalog[sid] || { short_label: sid, label: sid };
                      const live = liveById.get(sid);
                      const isLive = Boolean(live && (live.active_now || live.valid));
                      return `
                        <span class="caretaker-ind-chip ${isLive ? "is-live" : ""}" title="${escapeHtml(meta.description || meta.label || sid)}">
                          <span>${escapeHtml(meta.short_label || meta.label || sid)}</span>
                          <button type="button" class="caretaker-ind-chip-x" data-ct-remove-person-sig="${escapeHtml(tid)}|${escapeHtml(sid)}" title="Für ${escapeHtml(personName)} abwählen" aria-label="Indikator entfernen">✕</button>
                        </span>
                      `;
                    })
                    .join("")
                : `<span class="caretaker-person-empty">Nur FRITZ!Box / devolo-WLAN</span>`;

              const pickerGroupsHtml = groupOrder
                .map((grp) => {
                  const items = assignableEntries
                    .filter(([, m]) => (m.group || "personal") === grp.key)
                    .sort((a, b) => String(a[1].label || a[0]).localeCompare(String(b[1].label || b[0]), "de"));
                  if (!items.length) return "";
                  const rows = items
                    .map(([sid, meta]) => {
                      const isChecked = assignedSet.has(sid);
                      const live = liveById.get(sid);
                      let statusPill = "";
                      if (live && live.active_now) {
                        statusPill = `<span class="caretaker-pill is-ok">aktiv</span>`;
                      } else if (live && live.valid && live.age_min !== null) {
                        statusPill = `<span class="caretaker-pill is-info">vor ${Math.round(live.age_min)} Min.</span>`;
                      }
                      const kindTag =
                        meta.kind === "direct" ? "GPS" : meta.kind === "pulse" ? "Impuls" : "Solange aktiv";
                      const otherOwners = Object.entries(personSignals)
                        .filter(([oTid, list]) => oTid !== tid && Array.isArray(list) && list.includes(sid))
                        .map(([oTid]) => trackerFirstNames.get(oTid) || oTid);
                      const sharedNote = otherOwners.length
                        ? ` <small class="caretaker-ind-shared">(auch: ${escapeHtml(otherOwners.join(", "))})</small>`
                        : "";
                      return `
                        <label class="caretaker-check-row compact" title="${escapeHtml(meta.description || "")}">
                          <input type="checkbox" data-ct-person-sig="${escapeHtml(tid)}|${escapeHtml(sid)}" ${isChecked ? "checked" : ""}>
                          <span>${escapeHtml(meta.label || sid)} <small class="caretaker-ind-kind">· ${escapeHtml(kindTag)}</small>${sharedNote} ${statusPill}</span>
                        </label>
                      `;
                    })
                    .join("");
                  return `
                    <div class="caretaker-picker-cat">
                      <div class="caretaker-picker-cat-title">${escapeHtml(grp.title)}</div>
                      <div class="caretaker-picker-cat-list">${rows}</div>
                    </div>
                  `;
                })
                .join("");

              return `
                <div class="caretaker-person-card ${trEnabled ? "" : "is-disabled"}">
                  <div class="caretaker-person-head">
                    <span class="caretaker-person-title">👤 ${escapeHtml(tr.name || tr.label || tid)}</span>
                    <span class="caretaker-pill ${trEnabled ? "is-neutral" : ""}">${trEnabled ? `${assigned.length} Indikator${assigned.length === 1 ? "" : "en"}` : "Person pausiert"}</span>
                  </div>
                  <div class="caretaker-person-chips">${chipsHtml}</div>
                  <details class="detail-collapsible caretaker-person-picker" data-ct-picker-eid="${escapeHtml(tid)}" ${caretakerOpenPickers.has(tid) ? "open" : ""}>
                    <summary class="detail-collapsible-summary">🎛️ Indikatoren für ${escapeHtml(personName)} an-/abwählen</summary>
                    <div class="detail-collapsible-body caretaker-picker-body">${pickerGroupsHtml}</div>
                  </details>
                </div>
              `;
            })
            .join("");

          const houseEntries = Object.entries(sigCatalog).filter(([, m]) => m && m.assignable === false);
          const houseRowsHtml = houseEntries
            .map(([sid, meta]) => {
              const enabled = sigCfg[sid] !== undefined ? Boolean(sigCfg[sid]) : meta.default_enabled !== false;
              const live = liveById.get(sid);
              let statusPill = "";
              if (live && live.active_now) {
                statusPill = `<span class="caretaker-pill is-ok">aktiv</span>`;
              } else if (live && live.valid && live.age_min !== null) {
                statusPill = `<span class="caretaker-pill is-info">vor ${Math.round(live.age_min)} Min.</span>`;
              }
              return `
                <label class="caretaker-check-row compact" title="${escapeHtml(meta.description || "")}">
                  <input type="checkbox" data-ct-pr-signal="${escapeHtml(sid)}" ${enabled ? "checked" : ""}>
                  <span>${escapeHtml(meta.label || sid)} ${statusPill}</span>
                </label>
              `;
            })
            .join("");

          const candLightsHtml = candLights.length
            ? `<details class="detail-collapsible" style="margin-top:8px">
                <summary class="detail-collapsible-summary">💡 Ausnahmen vom Licht-Auto-Aus (${excludedLights.size} manuell · ${draftSilencedDevIds.size ? "inkl. Präsenz-Indikatoren" : "0 Indikatoren"})</summary>
                <div class="detail-collapsible-body caretaker-check-list">
                  ${candLights
                    .map((ld) => {
                      const isInd = Boolean(ld.silenced_by_indicator || draftSilencedDevIds.has(ld.id));
                      return `
                        <label class="caretaker-check-row compact ${isInd ? "is-ind-protected" : ""}">
                          <input type="checkbox" ${isInd ? 'checked disabled title="Durch Anwesenheits-Indikator automatisch geschützt"' : `data-ct-light-excl="${escapeHtml(ld.id)}" ${excludedLights.has(ld.id) ? "checked" : ""}`}>
                          <span>${escapeHtml(ld.name)}${ld.room ? ` <small>· ${escapeHtml(ld.room)}</small>` : ""}${isInd ? ` <span class="caretaker-pill is-ok">🛡️ Präsenz-Indikator</span>` : ""}</span>
                        </label>
                      `;
                    })
                    .join("")}
                </div>
              </details>`
            : "";

          return `
            <div class="caretaker-subblock">
              <div class="caretaker-subhead"><span>🔍 Anwesenheits-Indikatoren pro Person (variabel wählbar)</span></div>
              <div class="caretaker-indicator-note">
                🛡️ Sobald ein Gerät als Indikator angehakt ist, zählt es für diese Person als Lebenszeichen (Lichter als 60-Min.-Impuls) und erzeugt <strong>keine</strong> Licht-, Update-, Tinten- oder Betriebsmeldungen mehr (Brandschutz/Überlast bleibt aktiv).
              </div>
              <div class="caretaker-params-grid" style="margin-bottom:8px">
                <label class="caretaker-field">
                  <span>Haltezeit nach letztem Zeichen (Min.)</span>
                  <input type="number" min="5" max="240" step="5" value="${escapeHtml(String(pr.signal_hold_minutes ?? 60))}" data-ct-pr-num="signal_hold_minutes">
                </label>
              </div>
              <div class="caretaker-person-cards">${personCardsHtml}</div>
              ${
                houseRowsHtml
                  ? `<div class="caretaker-signal-group" style="margin-top:8px"><div class="caretaker-signal-owner">Hausweit (pausiert „Alle weg“)</div>${houseRowsHtml}</div>`
                  : ""
              }
            </div>
            <div class="caretaker-params-grid" style="margin-top:10px">
              <label class="caretaker-field">
                <span>Lichter bei Abwesenheit</span>
                <select data-ct-pr-str="lights_action_mode">
                  <option value="push_and_act" ${pr.lights_action_mode === "push_and_act" ? "selected" : ""}>Push &amp; Ausschalten</option>
                  <option value="push" ${pr.lights_action_mode === "push" ? "selected" : ""}>Nur Push-Hinweis</option>
                  <option value="off" ${pr.lights_action_mode === "off" ? "selected" : ""}>Aus</option>
                </select>
              </label>
              <label class="caretaker-field">
                <span>Lichter-Karenzzeit (Min.)</span>
                <input type="number" min="1" max="180" step="1" value="${escapeHtml(String(pr.lights_away_minutes ?? 15))}" data-ct-pr-num="lights_away_minutes">
              </label>
              <label class="caretaker-field">
                <span>Heizung bei Abwesenheit</span>
                <select data-ct-pr-str="heating_action_mode">
                  <option value="push_and_act" ${pr.heating_action_mode === "push_and_act" ? "selected" : ""}>Push &amp; Absenken (Reduzierter Betrieb · ${escapeHtml(String(data.vitocal_reduced_temp_c ?? 18).replace(".", ","))} °C)</option>
                  <option value="push" ${pr.heating_action_mode === "push" ? "selected" : ""}>Nur Push-Hinweis</option>
                  <option value="off" ${pr.heating_action_mode === "off" ? "selected" : ""}>Aus</option>
                </select>
              </label>
              <label class="caretaker-field">
                <span>Heizung-Karenzzeit (Min.)</span>
                <input type="number" min="10" max="480" step="5" value="${escapeHtml(String(pr.heating_away_minutes ?? 60))}" data-ct-pr-num="heating_away_minutes">
              </label>
              <label class="caretaker-field">
                <span>BLU TRV Absenk-Ziel (°C)</span>
                <input type="number" min="8" max="22" step="0.5" value="${escapeHtml(String(pr.trv_away_temp_c ?? 16))}" data-ct-pr-float="trv_away_temp_c">
              </label>
            </div>
            <div class="caretaker-form-grid">
              <label class="caretaker-check-row compact">
                <input type="checkbox" data-ct-pr-bool="heating_include_trvs" ${pr.heating_include_trvs !== false ? "checked" : ""}>
                <span>Shelly BLU TRVs ebenfalls absenken</span>
              </label>
              <label class="caretaker-check-row compact">
                <input type="checkbox" data-ct-pr-bool="heating_restore_on_return" ${pr.heating_restore_on_return !== false ? "checked" : ""}>
                <span>Bei Rückkehr sofort wiederherstellen</span>
              </label>
            </div>
            ${candLightsHtml}
          `;
        })()}
      </div>

      <div class="detail-section">
        <div class="detail-section-head">
          <span class="detail-section-title">🚪 Garagentore &amp; Nest Mini Sprach-Vorwarnung</span>
        </div>
        <div class="caretaker-params-grid">
          <label class="caretaker-field">
            <span>Verhalten bei offenem Tor</span>
            <select data-ct-ga-str="action_mode">
              <option value="push" ${ga.action_mode === "push" ? "selected" : ""}>Nur Push-Warnung (Standard)</option>
              <option value="push_and_close" ${ga.action_mode === "push_and_close" ? "selected" : ""}>Push &amp; Automatisch schließen</option>
              <option value="off" ${ga.action_mode === "off" ? "selected" : ""}>Aus</option>
            </select>
          </label>
          <label class="caretaker-field">
            <span>Ruhezeit ohne Bewegung (Min.)</span>
            <input type="number" min="1" max="240" step="1" value="${escapeHtml(String(ga.inactivity_minutes ?? 20))}" data-ct-ga-num="inactivity_minutes">
          </label>
          ${renderCaretakerTimePicker(ga.evening_check_time || "21:00", "garage:evening_check_time", "Abend-Check Uhrzeit")}
          <label class="caretaker-field">
            <span>Nachprüfzeit (Sek.)</span>
            <input type="number" min="25" max="180" step="5" value="${escapeHtml(String(ga.verify_delay_s ?? 60))}" data-ct-ga-num="verify_delay_s">
          </label>
          <label class="caretaker-field">
            <span>Bewegungssensor (Garage)</span>
            <input type="text" placeholder="binary_sensor.bthome_sensor_2019_bewegung" value="${escapeHtml(String(ga.motion_entity_id ?? "binary_sensor.bthome_sensor_2019_bewegung"))}" data-ct-ga-str="motion_entity_id">
          </label>
        </div>

        ${
          doors.length
            ? `<div class="caretaker-subblock">
                <div class="caretaker-subhead"><span>Magnetsensoren &amp; Kontakt-Polarität</span></div>
                <div class="caretaker-check-list">
                  ${doors
                    .map((d) => {
                      const inv = Boolean((ga.door_invert || {})[d.id]);
                      const stateTxt = !d.door_sensor_present
                        ? "Kein Add-on-Kontakt erkannt"
                        : d.door_open
                          ? `OFFEN (roh: ${String(d.door_sensor_raw)})`
                          : `Geschlossen (roh: ${String(d.door_sensor_raw)})`;
                      return `
                        <label class="caretaker-check-row compact">
                          <input type="checkbox" data-ct-door-inv="${escapeHtml(d.id)}" ${inv ? "checked" : ""}>
                          <span>${escapeHtml(d.name)} invertieren <small>· ${escapeHtml(stateTxt)}</small></span>
                        </label>
                      `;
                    })
                    .join("")}
                </div>
              </div>`
            : ""
        }

        <div class="caretaker-subblock">
          <div class="caretaker-subhead">
            <label class="caretaker-switch-label">
              <input type="checkbox" data-ct-ga-bool="tts_enabled" ${ga.tts_enabled !== false ? "checked" : ""}>
              <span>🔊 Sprach-Vorwarnung vor Schließimpuls</span>
            </label>
            <button type="button" class="caretaker-mini-btn" data-ct-action="test-tts">🔊 Test-Ansage</button>
          </div>
          <div class="caretaker-check-list">
            ${
              mediaPlayers.length
                ? mediaPlayers
                    .map(
                      (mp) => `
                        <label class="caretaker-check-row compact">
                          <input type="checkbox" data-ct-tts-player="${escapeHtml(mp.entity_id)}" ${selectedPlayers.has(mp.entity_id) ? "checked" : ""}>
                          <span>${escapeHtml(mp.name)} <small>(${escapeHtml(mp.entity_id)})</small></span>
                        </label>
                      `
                    )
                    .join("")
                : `<div class="blu-empty">Keine Home Assistant Mediaplayer (z. B. Nest Mini) gefunden.</div>`
            }
          </div>
          <div class="caretaker-params-grid" style="margin-top:8px">
            <label class="caretaker-field">
              <span>Vorwarn-Wartezeit (Sek.)</span>
              <input type="number" min="3" max="30" step="1" value="${escapeHtml(String(ga.tts_delay_s ?? 8))}" data-ct-ga-num="tts_delay_s">
            </label>
            <label class="caretaker-field caretaker-field-wide">
              <span>Ansagetext ({door} = Torname)</span>
              <input type="text" value="${escapeHtml(ga.tts_message || "Achtung! {door} schließt in wenigen Sekunden. Bitte Torbereich freihalten.")}" data-ct-ga-str="tts_message">
            </label>
          </div>
        </div>
      </div>

      <div class="detail-section">
        <div class="detail-section-head">
          <span class="detail-section-title">⚡ Notstrom-Prozedur (GEN24 &amp; Vitocal 250-A)</span>
        </div>
        <div class="caretaker-indicator-note">
          🔒 <strong>Heizstab-Schutz:</strong> Da der Vitocal-Heizstab im Praxisbetrieb nur bei Warmwasser-Modus <em>Komfort</em> anspringt, begrenzt der Hausmeister Komfort bereits in Stufe 0 auf <em>Eco</em> und schaltet Warmwasser ab Stufe 1 komplett auf <em>Aus</em>. Im Notstrom hat diese Prozedur strikten Vorrang vor der Präsenz-Heizung.
        </div>
        <div class="caretaker-form-grid">
          <label class="caretaker-check-row">
            <input type="checkbox" data-ct-ns-bool="enabled" ${ns.enabled !== false ? "checked" : ""}>
            <span>Automatische Notstrom-Drosselung der Vitocal aktiv</span>
          </label>
        </div>
        <div class="caretaker-params-grid" style="margin-top:8px">
          <label class="caretaker-field">
            <span>Stufe 0 Normal ab BYD-SoC (%)</span>
            <input type="number" min="30" max="95" step="5" value="${escapeHtml(String(ns.stage0_min_soc_pct ?? 60))}" data-ct-ns-num="stage0_min_soc_pct">
          </label>
          <label class="caretaker-field">
            <span>Stufe 0 ab PV Live (W)</span>
            <input type="number" min="500" max="15000" step="250" value="${escapeHtml(String(ns.stage0_min_pv_w ?? 2500))}" data-ct-ns-num="stage0_min_pv_w">
          </label>
          <label class="caretaker-field">
            <span>Stufe 0 ab Prognose (kWh)</span>
            <input type="number" min="2" max="80" step="1" value="${escapeHtml(String(ns.stage0_min_forecast_kwh ?? 15))}" data-ct-ns-float="stage0_min_forecast_kwh">
          </label>
          <label class="caretaker-field">
            <span>Stufe 0 ab Außentemp. (°C)</span>
            <input type="number" min="-10" max="30" step="1" value="${escapeHtml(String(ns.stage0_min_outdoor_c ?? 10))}" data-ct-ns-float="stage0_min_outdoor_c">
          </label>
          <label class="caretaker-field">
            <span>Stufe 2 Not-Standby unter SoC (%)</span>
            <input type="number" min="10" max="80" step="5" value="${escapeHtml(String(ns.stage2_soc_pct ?? 35))}" data-ct-ns-num="stage2_soc_pct">
          </label>
          <label class="caretaker-field">
            <span>Stufe 2 bei Frost unter SoC (%)</span>
            <input type="number" min="15" max="85" step="5" value="${escapeHtml(String(ns.stage2_frost_soc_pct ?? 50))}" data-ct-ns-num="stage2_frost_soc_pct">
          </label>
          <label class="caretaker-field">
            <span>Frost-Grenze (°C)</span>
            <input type="number" min="-15" max="15" step="0.5" value="${escapeHtml(String(ns.stage2_frost_temp_c ?? 0))}" data-ct-ns-float="stage2_frost_temp_c">
          </label>
          <label class="caretaker-field">
            <span>Dunkle PV-Prognose unter (kWh)</span>
            <input type="number" min="1" max="40" step="1" value="${escapeHtml(String(ns.stage2_dark_forecast_kwh ?? 8))}" data-ct-ns-float="stage2_dark_forecast_kwh">
          </label>
          <label class="caretaker-field">
            <span>SoC-Hysterese Hochstufen (%)</span>
            <input type="number" min="3" max="25" step="1" value="${escapeHtml(String(ns.soc_hysteresis_pct ?? 10))}" data-ct-ns-num="soc_hysteresis_pct">
          </label>
          <label class="caretaker-field">
            <span>Netz-Rückkehr Hysterese (Min.)</span>
            <input type="number" min="1" max="60" step="1" value="${escapeHtml(String(ns.restore_hysteresis_min ?? 5))}" data-ct-ns-num="restore_hysteresis_min">
          </label>
          <label class="caretaker-field">
            <span>ViCare-Ausfall-Alarm nach (Sek.)</span>
            <input type="number" min="30" max="900" step="30" value="${escapeHtml(String(ns.cloud_alert_after_s ?? 180))}" data-ct-ns-num="cloud_alert_after_s">
          </label>
          <label class="caretaker-field">
            <span>Hochlast-/Heizstab-Alarm (W)</span>
            <input type="number" min="2500" max="12000" step="250" value="${escapeHtml(String(ns.high_load_alert_w ?? 4500))}" data-ct-ns-num="high_load_alert_w">
          </label>
        </div>
        <div class="caretaker-subblock" style="margin-top:8px">
          <div class="caretaker-subhead"><span>🔌 Optionaler lokaler Shelly-EVU-Sperrkontakt (100 % Offline-Fallback)</span></div>
          <div class="caretaker-params-grid">
            <label class="caretaker-field caretaker-field-wide">
              <span>Shelly-Relais für EVU-Sperre (später per 1 Klick nachrüstbar)</span>
              <select data-ct-ns-str="evu_shelly_device_id">
                <option value="" ${!ns.evu_shelly_device_id ? "selected" : ""}>— Kein Shelly-EVU-Kontakt (nur ViCare + Smart-Meter-Push) —</option>
                ${candEvu
                  .map(
                    (s) =>
                      `<option value="${escapeHtml(s.id)}" ${ns.evu_shelly_device_id === s.id ? "selected" : ""}>${escapeHtml(s.name)}${s.room ? ` (${escapeHtml(s.room)})` : ""}${s.ip ? ` · ${escapeHtml(s.ip)}` : ""}</option>`
                  )
                  .join("")}
              </select>
            </label>
          </div>
          <label class="caretaker-check-row compact" style="margin-top:6px">
            <input type="checkbox" data-ct-ns-bool="evu_shelly_invert" ${ns.evu_shelly_invert ? "checked" : ""}>
            <span>Öffner-Kontakt invertieren (Relais AUS = EVU-Sperre aktiv)</span>
          </label>
        </div>
      </div>

      <div class="detail-section">
        <div class="detail-section-head">
          <span class="detail-section-title">🎛️ Alle ${Object.keys(catalog).length} Wächter einzeln parametrierbar</span>
        </div>
        ${watcherSectionsHtml}
      </div>
    `;
  }

  function renderCaretakerModal() {
    if (!elCaretakerBody || !elCaretakerBackdrop || elCaretakerBackdrop.classList.contains("hidden")) {
      return;
    }
    if (state.familyMode && caretakerTab === "settings") {
      caretakerTab = "checks";
    }
    const data = caretakerData;
    if (!data && caretakerLoading) {
      elCaretakerBody.innerHTML = `<div class="detail-loading">⏳ Lade Hausmeister-Status…</div>`;
      return;
    }
    if (!data) {
      elCaretakerBody.innerHTML = `<div class="detail-loading">Keine Hausmeister-Daten verfügbar.</div>`;
      return;
    }

    if (elCaretakerSubtitle) {
      const total = (data.summary && data.summary.total) || 19;
      elCaretakerSubtitle.textContent = state.familyMode
        ? `${total} Wächter · Leseansicht (Familienmodus)`
        : `${total} Wächter · Bearbeitungsmodus entsperrt`;
    }

    const tabsHtml = `
      <div class="caretaker-tabs" role="tablist">
        <button type="button" role="tab" class="caretaker-tab-btn ${caretakerTab === "checks" ? "active" : ""}" data-ct-tab="checks" aria-selected="${caretakerTab === "checks"}">
          📊 Live-Checks
        </button>
        <button type="button" role="tab" class="caretaker-tab-btn ${caretakerTab === "reports" ? "active" : ""}" data-ct-tab="reports" aria-selected="${caretakerTab === "reports"}">
          📋 Berichte &amp; Log
        </button>
        <button type="button" role="tab" class="caretaker-tab-btn admin-only ${caretakerTab === "settings" ? "active" : ""}" data-ct-tab="settings" aria-selected="${caretakerTab === "settings"}">
          ⚙️ Wächter &amp; Parameter
        </button>
      </div>
    `;

    let bodyHtml = "";
    if (caretakerTab === "reports") {
      bodyHtml = renderCaretakerTabReports(data);
    } else if (caretakerTab === "settings" && !state.familyMode) {
      bodyHtml = renderCaretakerTabSettings(data);
    } else {
      bodyHtml = renderCaretakerTabChecks(data);
    }

    elCaretakerBody.innerHTML = `${tabsHtml}<div class="caretaker-tab-pane">${bodyHtml}</div>`;
  }

  if (elCaretakerOpenBtn) {
    elCaretakerOpenBtn.addEventListener("click", () => openCaretakerModal());
  }
  if (elCaretakerCloseBtn) {
    elCaretakerCloseBtn.addEventListener("click", closeCaretakerModal);
  }
  if (elCaretakerBackdrop) {
    elCaretakerBackdrop.addEventListener("click", (event) => {
      if (event.target === elCaretakerBackdrop) closeCaretakerModal();
    });
  }
  if (elCaretakerHelpBtn) {
    elCaretakerHelpBtn.addEventListener("click", () => {
      setCaretakerHelpOpen(!caretakerHelpOpen);
    });
  }
  if (elCaretakerHelpPanel) {
    elCaretakerHelpPanel.addEventListener("click", (event) => {
      if (event.target.closest("[data-help-close]")) {
        setCaretakerHelpOpen(false);
      }
    });
  }
  if (elCaretakerBody) {
    elCaretakerBody.addEventListener("click", (event) => {
      const tabBtn = event.target.closest("[data-ct-tab]");
      if (tabBtn) {
        const nextTab = tabBtn.dataset.ctTab;
        if (nextTab === "settings" && state.familyMode) {
          showToast("Einstellungen sind nur im Bearbeitungsmodus sichtbar.", "info");
          return;
        }
        caretakerTab = nextTab;
        renderCaretakerModal();
        return;
      }

      const swipeToggleBtn = event.target.closest("[data-ct-swipe-toggle]");
      if (swipeToggleBtn) {
        if (state.familyMode) return;
        const fid = swipeToggleBtn.dataset.ctSwipeToggle || "";
        applySwipeDomState(caretakerOpenSwipeId === fid ? null : fid);
        return;
      }

      const suppressBtn = event.target.closest("[data-ct-suppress-mode]");
      if (suppressBtn) {
        suppressCaretakerFinding(
          suppressBtn.dataset.ctFindingId || "",
          suppressBtn.dataset.ctSuppressMode || ""
        );
        return;
      }

      const unsupBtn = event.target.closest("[data-ct-unsuppress]");
      if (unsupBtn) {
        unsuppressCaretakerFinding(unsupBtn.dataset.ctUnsuppress || "", { deleted: false });
        return;
      }

      const delArchiveBtn = event.target.closest("[data-ct-unsuppress-delete]");
      if (delArchiveBtn) {
        unsuppressCaretakerFinding(delArchiveBtn.dataset.ctUnsuppressDelete || "", { deleted: true });
        return;
      }

      const remPersonSigBtn = event.target.closest("[data-ct-remove-person-sig]");
      if (remPersonSigBtn) {
        if (state.familyMode || !caretakerDraft) return;
        const spec = String(remPersonSigBtn.dataset.ctRemovePersonSig || "");
        const sep = spec.indexOf("|");
        if (sep > 0) {
          const tid = spec.slice(0, sep);
          const sid = spec.slice(sep + 1);
          const pr = (caretakerDraft.presence = caretakerDraft.presence || {});
          const ps = ensureDraftPersonSignals(pr);
          ps[tid] = (ps[tid] || []).filter((x) => x !== sid);
          const sigs = (pr.signals = Object.assign({}, pr.signals || {}));
          sigs[sid] = Object.values(ps).some((arr) => Array.isArray(arr) && arr.includes(sid));
          caretakerDirty = true;
          const prevScroll = elCaretakerBody.scrollTop;
          renderCaretakerModal();
          elCaretakerBody.scrollTop = prevScroll;
        }
        return;
      }

      const pushFocusBtn = event.target.closest("[data-ct-push-focus]");
      if (pushFocusBtn) {
        const pid = pushFocusBtn.dataset.ctPushFocus || "";
        if (pid) {
          caretakerTab = "checks";
          caretakerPushFocus = { id: pid };
          renderCaretakerModal();
          window.requestAnimationFrame(() => {
            const target =
              elCaretakerBody.querySelector(".is-deeplink-focus") ||
              elCaretakerBody.querySelector(".caretaker-pushfocus");
            if (target) target.scrollIntoView({ block: "center", behavior: "smooth" });
          });
        }
        return;
      }

      if (event.target.closest("[data-ct-focus-close]")) {
        caretakerPushFocus = null;
        renderCaretakerModal();
        return;
      }

      const openDevBtn = event.target.closest("[data-ct-open-device]");
      if (openDevBtn) {
        const targetDev = state.devices.find((d) => d.id === openDevBtn.dataset.ctOpenDevice);
        if (targetDev) {
          closeCaretakerModal();
          if (isCamera(targetDev)) openCameraModal(targetDev, { isDoorbell: false });
          else openDetailModal(targetDev);
        }
        return;
      }

      const nsOverrideBtn = event.target.closest("[data-ct-ns-override]");
      if (nsOverrideBtn) {
        setNotstromOverride(nsOverrideBtn.dataset.ctNsOverride || "auto");
        return;
      }

      const nsPresetBtn = event.target.closest("[data-ct-ns-preset]");
      if (nsPresetBtn) {
        runNotstromSimulation(nsPresetBtn.dataset.ctNsPreset || null);
        return;
      }

      const actBtn = event.target.closest("[data-ct-action]");
      if (caretakerOpenSwipeId && !actBtn && !ctJustSwiped && !event.target.closest(".caretaker-finding-actions")) {
        applySwipeDomState(null);
      }
      if (!actBtn) return;
      const act = actBtn.dataset.ctAction;
      if (act === "ns-simulate") {
        runNotstromSimulation(null);
        return;
      }
      if (act === "baseline-refresh") {
        refreshCaretakerBaselines();
        return;
      }
      if (act === "ai-judge-test") {
        testCaretakerAiJudge(actBtn);
        return;
      }
      if (act === "check-now") {
        runCaretakerManualCheck();
      } else if (act === "report-only") {
        runCaretakerReport(false);
      } else if (act === "report-push") {
        runCaretakerReport(true);
      } else if (act === "test-push") {
        testCaretakerPush();
      } else if (act === "test-tts") {
        testCaretakerTts();
      } else if (act === "save-config") {
        saveCaretakerDraft();
      } else if (act === "discard-draft") {
        if (state.familyMode) return;
        caretakerDraft = deepCloneJson((caretakerData && caretakerData.config) || {});
        caretakerDirty = false;
        renderCaretakerModal();
        showToast("Änderungen verworfen", "info");
      }
    });

    function ensureDraftPersonSignals(pr) {
      if (pr.person_signals && typeof pr.person_signals === "object") {
        return pr.person_signals;
      }
      const sigCatalog = (caretakerData && caretakerData.presence_signal_catalog) || {};
      const sigCfg = pr.signals || {};
      const ps = {};
      Object.entries(sigCatalog).forEach(([sid, meta]) => {
        if (!meta || !meta.owner_tracker) return;
        const en = sigCfg[sid] !== undefined ? Boolean(sigCfg[sid]) : meta.default_enabled !== false;
        if (en) {
          ps[meta.owner_tracker] = ps[meta.owner_tracker] || [];
          if (!ps[meta.owner_tracker].includes(sid)) ps[meta.owner_tracker].push(sid);
        }
      });
      pr.person_signals = ps;
      return ps;
    }

    let ctSwipe = null;
    let ctJustSwiped = false;

    function applySwipeDomState(openFid) {
      caretakerOpenSwipeId = openFid || null;
      elCaretakerBody.querySelectorAll(".caretaker-finding-swipe-wrap").forEach((wrap) => {
        const wFid = wrap.dataset.ctFindingId || "";
        const shouldOpen = Boolean(!state.familyMode && caretakerOpenSwipeId && wFid === caretakerOpenSwipeId);
        const trayW = Number(wrap.dataset.ctTrayW || 210);
        const card = wrap.querySelector(".caretaker-finding-card");
        const tBtn = wrap.querySelector("[data-ct-swipe-toggle]");
        wrap.classList.toggle("is-open", shouldOpen);
        wrap.classList.remove("is-full-swipe");
        if (card) {
          card.classList.remove("is-swiping");
          card.style.transform = shouldOpen ? `translateX(-${trayW}px)` : "";
        }
        if (tBtn) tBtn.classList.toggle("is-open", shouldOpen);
      });
    }

    elCaretakerBody.addEventListener(
      "toggle",
      (event) => {
        const det = event.target;
        if (!det || !det.matches) return;
        if (det.matches("[data-ct-archive-details]")) {
          caretakerArchiveOpen = Boolean(det.open);
        } else if (det.matches("[data-ct-ns-sim-details]")) {
          notstromSimOpen = Boolean(det.open);
        } else if (det.matches("[data-ct-picker-eid]")) {
          const eid = det.dataset.ctPickerEid || "";
          if (eid) {
            if (det.open) caretakerOpenPickers.add(eid);
            else caretakerOpenPickers.delete(eid);
          }
        }
      },
      true
    );

    elCaretakerBody.addEventListener(
      "touchstart",
      (event) => {
        if (state.familyMode || caretakerSuppressBusy || event.touches.length !== 1) {
          ctSwipe = null;
          return;
        }
        const wrap = event.target.closest(".caretaker-finding-swipe-wrap");
        if (!wrap || wrap.dataset.ctSwipeLocked === "true") {
          ctSwipe = null;
          return;
        }
        if (event.target.closest(".caretaker-finding-actions, button, a")) {
          ctSwipe = null;
          return;
        }
        const card = wrap.querySelector(".caretaker-finding-card");
        if (!card) {
          ctSwipe = null;
          return;
        }
        const fid = wrap.dataset.ctFindingId || "";
        const trayW = Number(wrap.dataset.ctTrayW || 210);
        const startOffset = caretakerOpenSwipeId === fid ? -trayW : 0;
        const touch = event.touches[0];
        ctSwipe = {
          wrap,
          card,
          fid,
          trayW,
          cardW: wrap.offsetWidth || 320,
          canMute: wrap.dataset.ctCanMute === "true",
          startX: touch.clientX,
          startY: touch.clientY,
          startOffset,
          curX: startOffset,
          horizontal: false,
          aborted: false,
        };
      },
      { passive: true }
    );

    elCaretakerBody.addEventListener(
      "touchmove",
      (event) => {
        if (!ctSwipe || ctSwipe.aborted) return;
        if (state.familyMode || event.touches.length !== 1) {
          ctSwipe.card.classList.remove("is-swiping");
          ctSwipe.wrap.classList.remove("is-full-swipe");
          ctSwipe = null;
          return;
        }
        const touch = event.touches[0];
        const dx = touch.clientX - ctSwipe.startX;
        const dy = touch.clientY - ctSwipe.startY;
        if (!ctSwipe.horizontal) {
          if (Math.abs(dx) < 10 && Math.abs(dy) < 10) return;
          if (Math.abs(dy) >= Math.abs(dx)) {
            ctSwipe.aborted = true;
            return;
          }
          if (ctSwipe.startOffset === 0 && dx > 0) {
            ctSwipe.aborted = true;
            return;
          }
          ctSwipe.horizontal = true;
          if (caretakerOpenSwipeId && caretakerOpenSwipeId !== ctSwipe.fid) {
            applySwipeDomState(null);
          }
          ctSwipe.card.classList.add("is-swiping");
        }

        if (event.cancelable) event.preventDefault();
        const maxPull = -Math.max(ctSwipe.trayW + 84, Math.round(ctSwipe.cardW * 0.75));
        const nextX = Math.max(maxPull, Math.min(0, ctSwipe.startOffset + dx));
        ctSwipe.curX = nextX;
        ctSwipe.card.style.transform = `translateX(${nextX}px)`;
        const fullThresh = -Math.max(150, Math.round(ctSwipe.cardW * 0.55));
        ctSwipe.wrap.classList.toggle("is-full-swipe", ctSwipe.canMute && nextX <= fullThresh);
      },
      { passive: false }
    );

    const finishCaretakerSwipe = () => {
      if (!ctSwipe) return;
      const sw = ctSwipe;
      ctSwipe = null;
      sw.card.classList.remove("is-swiping");
      sw.wrap.classList.remove("is-full-swipe");
      if (!sw.horizontal || sw.aborted) return;
      ctJustSwiped = true;
      window.setTimeout(() => {
        ctJustSwiped = false;
      }, 250);

      const fullThresh = -Math.max(150, Math.round(sw.cardW * 0.55));
      if (sw.canMute && sw.curX <= fullThresh) {
        sw.card.style.transform = `translateX(-${sw.trayW}px)`;
        suppressCaretakerFinding(sw.fid, "mute_24h");
        return;
      }
      if (sw.curX <= -(sw.trayW * 0.4)) {
        applySwipeDomState(sw.fid);
      } else {
        applySwipeDomState(null);
      }
    };

    elCaretakerBody.addEventListener("touchend", finishCaretakerSwipe, { passive: true });
    elCaretakerBody.addEventListener("touchcancel", finishCaretakerSwipe, { passive: true });

    const handleCaretakerDraftEdit = (target) => {
      // Dry-run Notstrom simulator fields work independently of edit mode & draft dirty flag
      if (target.dataset.ctNsSimNum) {
        const n = Number(String(target.value ?? "").trim());
        if (!Number.isNaN(n)) notstromSimInputs[target.dataset.ctNsSimNum] = Math.round(n);
        return;
      }
      if (target.dataset.ctNsSimFloat) {
        const n = Number(String(target.value ?? "").trim());
        if (!Number.isNaN(n)) notstromSimInputs[target.dataset.ctNsSimFloat] = n;
        return;
      }
      if (target.dataset.ctNsSimBool) {
        notstromSimInputs[target.dataset.ctNsSimBool] = Boolean(target.checked);
        return;
      }
      if (target.dataset.ctNsSimStr) {
        notstromSimInputs[target.dataset.ctNsSimStr] = String(target.value || "");
        return;
      }
      if (state.familyMode || !caretakerDraft) return;
      let modified = false;

      if (target.dataset.ctTimePart) {
        const group = target.closest("[data-ct-time-group]");
        if (group) {
          const hSel = group.querySelector('[data-ct-time-part="h"]');
          const mSel = group.querySelector('[data-ct-time-part="m"]');
          const hh = String((hSel && hSel.value) || "20").padStart(2, "0");
          const mm = String((mSel && mSel.value) || "00").padStart(2, "0");
          const hhmm = `${hh}:${mm}`;
          const spec = String(group.dataset.ctTimeGroup || "");
          if (spec.startsWith("root:")) {
            caretakerDraft[spec.slice(5)] = hhmm;
            modified = true;
          } else if (spec.startsWith("garage:")) {
            const gKey = spec.slice(7);
            const ga = (caretakerDraft.garage = caretakerDraft.garage || {});
            ga[gKey] = hhmm;
            if (gKey === "evening_check_time") {
              caretakerDraft.watchers = caretakerDraft.watchers || {};
              const gw = (caretakerDraft.watchers.garage_doors = caretakerDraft.watchers.garage_doors || {});
              gw.params = gw.params || {};
              gw.params.evening_check_time = hhmm;
              const mirror = elCaretakerBody.querySelector('[data-ct-time-group="wparam:garage_doors|evening_check_time"]');
              if (mirror) {
                const mh = mirror.querySelector('[data-ct-time-part="h"]');
                const mmSel = mirror.querySelector('[data-ct-time-part="m"]');
                if (mh) mh.value = hh;
                if (mmSel) mmSel.value = mm;
              }
            }
            modified = true;
          } else if (spec.startsWith("wparam:")) {
            const [wid, pkey] = spec.slice(7).split("|");
            caretakerDraft.watchers = caretakerDraft.watchers || {};
            const w = (caretakerDraft.watchers[wid] = caretakerDraft.watchers[wid] || {});
            w.params = w.params || {};
            w.params[pkey] = hhmm;
            if (wid === "garage_doors" && pkey === "evening_check_time") {
              const ga = (caretakerDraft.garage = caretakerDraft.garage || {});
              ga.evening_check_time = hhmm;
              const mirror = elCaretakerBody.querySelector('[data-ct-time-group="garage:evening_check_time"]');
              if (mirror) {
                const mh = mirror.querySelector('[data-ct-time-part="h"]');
                const mmSel = mirror.querySelector('[data-ct-time-part="m"]');
                if (mh) mh.value = hh;
                if (mmSel) mmSel.value = mm;
              }
            }
            modified = true;
          }
        }
      } else if (target.dataset.ctPath) {
        caretakerDraft[target.dataset.ctPath] = Boolean(target.checked);
        modified = true;
      } else if (target.dataset.ctNum) {
        const rawVal = String(target.value ?? "").trim();
        const n = rawVal === "" ? NaN : Number(rawVal);
        if (!Number.isNaN(n)) {
          caretakerDraft[target.dataset.ctNum] = n;
          modified = true;
        }
      } else if (target.dataset.ctStr) {
        caretakerDraft[target.dataset.ctStr] = String(target.value || "");
        modified = true;
      } else if (target.dataset.ctNotify) {
        const svc = target.dataset.ctNotify;
        const arr = Array.isArray(caretakerDraft.notify_services)
          ? [...caretakerDraft.notify_services]
          : [];
        if (target.checked && !arr.includes(svc)) arr.push(svc);
        if (!target.checked) caretakerDraft.notify_services = arr.filter((s) => s !== svc);
        else caretakerDraft.notify_services = arr;
        modified = true;
      } else if (target.dataset.ctTracker) {
        const eid = target.dataset.ctTracker;
        const label = target.dataset.tlabel || eid;
        const pr = (caretakerDraft.presence = caretakerDraft.presence || {});
        const list = Array.isArray(pr.trackers) ? [...pr.trackers] : [];
        const existing = list.find((t) => t.entity_id === eid);
        if (existing) {
          existing.enabled = Boolean(target.checked);
        } else if (target.checked) {
          list.push({ entity_id: eid, label, enabled: true });
        }
        pr.trackers = list;
        modified = true;
        target._ctRerender = true;
      } else if (target.dataset.ctLightExcl) {
        const did = target.dataset.ctLightExcl;
        const pr = (caretakerDraft.presence = caretakerDraft.presence || {});
        const setEx = new Set(pr.lights_excluded_ids || []);
        if (target.checked) setEx.add(did);
        else setEx.delete(did);
        pr.lights_excluded_ids = Array.from(setEx);
        modified = true;
      } else if (target.dataset.ctPrStr) {
        const pr = (caretakerDraft.presence = caretakerDraft.presence || {});
        pr[target.dataset.ctPrStr] = String(target.value || "");
        modified = true;
      } else if (target.dataset.ctPrNum) {
        const pr = (caretakerDraft.presence = caretakerDraft.presence || {});
        const rawVal = String(target.value ?? "").trim();
        const n = rawVal === "" ? NaN : Number(rawVal);
        if (!Number.isNaN(n)) {
          pr[target.dataset.ctPrNum] = Math.round(n);
          modified = true;
        }
      } else if (target.dataset.ctPrFloat) {
        const pr = (caretakerDraft.presence = caretakerDraft.presence || {});
        const rawVal = String(target.value ?? "").trim();
        const n = rawVal === "" ? NaN : Number(rawVal);
        if (!Number.isNaN(n)) {
          pr[target.dataset.ctPrFloat] = n;
          modified = true;
        }
      } else if (target.dataset.ctPrBool) {
        const pr = (caretakerDraft.presence = caretakerDraft.presence || {});
        pr[target.dataset.ctPrBool] = Boolean(target.checked);
        modified = true;
      } else if (target.dataset.ctPersonSig) {
        const spec = String(target.dataset.ctPersonSig || "");
        const sep = spec.indexOf("|");
        if (sep > 0) {
          const tid = spec.slice(0, sep);
          const sid = spec.slice(sep + 1);
          const pr = (caretakerDraft.presence = caretakerDraft.presence || {});
          const ps = ensureDraftPersonSignals(pr);
          const arr = Array.isArray(ps[tid]) ? [...ps[tid]] : [];
          if (target.checked) {
            if (!arr.includes(sid)) arr.push(sid);
          } else {
            const idx = arr.indexOf(sid);
            if (idx >= 0) arr.splice(idx, 1);
          }
          ps[tid] = arr;
          const sigs = (pr.signals = Object.assign({}, pr.signals || {}));
          sigs[sid] = Object.values(ps).some((lst) => Array.isArray(lst) && lst.includes(sid));
          modified = true;
          target._ctRerender = true;
        }
      } else if (target.dataset.ctPrSignal) {
        const sid = target.dataset.ctPrSignal;
        const pr = (caretakerDraft.presence = caretakerDraft.presence || {});
        const sigs = (pr.signals = Object.assign({}, pr.signals || {}));
        sigs[sid] = Boolean(target.checked);
        modified = true;
      } else if (target.dataset.ctGaStr) {
        const ga = (caretakerDraft.garage = caretakerDraft.garage || {});
        ga[target.dataset.ctGaStr] = String(target.value || "");
        modified = true;
      } else if (target.dataset.ctGaNum) {
        const gaKey = target.dataset.ctGaNum;
        const ga = (caretakerDraft.garage = caretakerDraft.garage || {});
        const rawVal = String(target.value ?? "").trim();
        const n = rawVal === "" ? NaN : Number(rawVal);
        if (!Number.isNaN(n)) {
          const rounded = Math.round(n);
          ga[gaKey] = rounded;
          if (gaKey === "inactivity_minutes") {
            caretakerDraft.watchers = caretakerDraft.watchers || {};
            const gw = (caretakerDraft.watchers.garage_doors = caretakerDraft.watchers.garage_doors || {});
            gw.params = gw.params || {};
            gw.params.inactivity_minutes = rounded;
            const mirror = elCaretakerBody.querySelector('[data-ct-wparam="garage_doors|inactivity_minutes"]');
            if (mirror && mirror !== target) mirror.value = String(rounded);
          }
          modified = true;
        }
      } else if (target.dataset.ctGaBool) {
        const ga = (caretakerDraft.garage = caretakerDraft.garage || {});
        ga[target.dataset.ctGaBool] = Boolean(target.checked);
        modified = true;
      } else if (target.dataset.ctDoorInv) {
        const ga = (caretakerDraft.garage = caretakerDraft.garage || {});
        ga.door_invert = ga.door_invert || {};
        ga.door_invert[target.dataset.ctDoorInv] = Boolean(target.checked);
        modified = true;
      } else if (target.dataset.ctTtsPlayer) {
        const mp = target.dataset.ctTtsPlayer;
        const ga = (caretakerDraft.garage = caretakerDraft.garage || {});
        const arr = Array.isArray(ga.tts_players) ? [...ga.tts_players] : [];
        if (target.checked && !arr.includes(mp)) arr.push(mp);
        ga.tts_players = target.checked ? arr : arr.filter((x) => x !== mp);
        modified = true;
      } else if (target.dataset.ctNsBool) {
        const ns = (caretakerDraft.notstrom = caretakerDraft.notstrom || {});
        ns[target.dataset.ctNsBool] = Boolean(target.checked);
        modified = true;
      } else if (target.dataset.ctNsNum) {
        const ns = (caretakerDraft.notstrom = caretakerDraft.notstrom || {});
        const rawVal = String(target.value ?? "").trim();
        const n = rawVal === "" ? NaN : Number(rawVal);
        if (!Number.isNaN(n)) {
          ns[target.dataset.ctNsNum] = Math.round(n);
          modified = true;
        }
      } else if (target.dataset.ctNsFloat) {
        const ns = (caretakerDraft.notstrom = caretakerDraft.notstrom || {});
        const rawVal = String(target.value ?? "").trim();
        const n = rawVal === "" ? NaN : Number(rawVal);
        if (!Number.isNaN(n)) {
          ns[target.dataset.ctNsFloat] = n;
          modified = true;
        }
      } else if (target.dataset.ctNsStr) {
        const ns = (caretakerDraft.notstrom = caretakerDraft.notstrom || {});
        ns[target.dataset.ctNsStr] = String(target.value || "");
        modified = true;
      } else if (target.dataset.ctWfield) {
        const [wid, field] = target.dataset.ctWfield.split("|");
        caretakerDraft.watchers = caretakerDraft.watchers || {};
        const w = (caretakerDraft.watchers[wid] = caretakerDraft.watchers[wid] || {});
        if (field === "enabled" || field === "emergency") {
          w[field] = Boolean(target.checked);
        } else if (field === "cooldown_min") {
          const rawVal = String(target.value ?? "").trim();
          const n = rawVal === "" ? NaN : Number(rawVal);
          if (!Number.isNaN(n)) w[field] = Math.round(n);
        } else {
          w[field] = String(target.value || "push");
        }
        modified = true;
      } else if (target.dataset.ctWparam) {
        const [wid, pkey] = target.dataset.ctWparam.split("|");
        caretakerDraft.watchers = caretakerDraft.watchers || {};
        const w = (caretakerDraft.watchers[wid] = caretakerDraft.watchers[wid] || {});
        w.params = w.params || {};
        if (target.dataset.ptype === "bool") {
          w.params[pkey] = Boolean(target.checked);
          modified = true;
        } else if (target.dataset.ptype === "time") {
          w.params[pkey] = String(target.value || "21:00");
          modified = true;
        } else {
          const rawVal = String(target.value ?? "").trim();
          const n = rawVal === "" ? NaN : Number(rawVal);
          if (!Number.isNaN(n)) {
            w.params[pkey] = n;
            if (wid === "garage_doors" && pkey === "inactivity_minutes") {
              const ga = (caretakerDraft.garage = caretakerDraft.garage || {});
              ga.inactivity_minutes = Math.round(n);
              const mirror = elCaretakerBody.querySelector('[data-ct-ga-num="inactivity_minutes"]');
              if (mirror && mirror !== target) mirror.value = String(Math.round(n));
            }
            if (wid === "vitocal_health") {
              const liveBox = elCaretakerBody.querySelector("#ct-vitocal-ww-live");
              const wwi = (caretakerData && caretakerData.vitocal_ww_info) || {};
              if (liveBox) {
                const curTxt =
                  typeof wwi.current_c === "number"
                    ? `${wwi.current_c.toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} °C`
                    : "—";
                if (typeof wwi.target_c === "number" && typeof wwi.hysteresis_ein_k === "number") {
                  const bufVal = Number(w.params.ww_hyst_buffer_k ?? wwi.buffer_k ?? 2.0);
                  const swOn = Number((wwi.target_c - wwi.hysteresis_ein_k).toFixed(1));
                  const effThr = Math.max(20, Number((swOn - bufVal).toFixed(1)));
                  liveBox.innerHTML = `📐 <strong>Live aus HA:</strong> WW ${escapeHtml(curTxt)} · Soll ${escapeHtml(String(wwi.target_c).replace(".", ","))} °C − Hysterese ${escapeHtml(String(wwi.hysteresis_ein_k).replace(".", ","))} K = Einschaltpunkt ${escapeHtml(String(swOn).replace(".", ","))} °C · − ${escapeHtml(String(bufVal).replace(".", ","))} K Puffer ⇒ <strong>Warnschwelle ${escapeHtml(String(effThr).replace(".", ","))} °C</strong> (nur wenn nicht aktiv aufheizend).`;
                } else {
                  const fbVal = Number(w.params.min_ww_temp_c ?? wwi.fallback_min_c ?? 40.0);
                  liveBox.innerHTML = `📐 HA-Sollwert/Hysterese aktuell nicht verfügbar · Fallback-Schwelle <strong>${escapeHtml(String(fbVal).replace(".", ","))} °C</strong> (WW aktuell: ${escapeHtml(curTxt)}).`;
                }
              }
            }
            modified = true;
          }
        }
      }

      if (modified) {
        caretakerDirty = true;
        if (target._ctRerender) {
          target._ctRerender = false;
          const prevScroll = elCaretakerBody.scrollTop;
          renderCaretakerModal();
          elCaretakerBody.scrollTop = prevScroll;
        } else {
          const saveBar = elCaretakerBody.querySelector(".caretaker-save-bar");
          if (saveBar) {
            saveBar.classList.add("is-dirty");
            const hint = saveBar.querySelector(".caretaker-save-hint");
            if (hint) hint.textContent = "● Ungespeicherte Änderungen";
          }
        }
      }
    };

    elCaretakerBody.addEventListener("change", (event) => handleCaretakerDraftEdit(event.target));
    elCaretakerBody.addEventListener("input", (event) => {
      if (event.target && event.target.type !== "checkbox" && event.target.tagName !== "SELECT") {
        handleCaretakerDraftEdit(event.target);
      }
    });
  }

  if (elShellyFwOpenBtn) {
    elShellyFwOpenBtn.addEventListener("click", () => openShellyFwModal());
  }
  if (elShellyFwCloseBtn) {
    elShellyFwCloseBtn.addEventListener("click", closeShellyFwModal);
  }
  if (elShellyFwBackdrop) {
    elShellyFwBackdrop.addEventListener("click", (event) => {
      if (event.target === elShellyFwBackdrop) closeShellyFwModal();
    });
  }
  if (elShellyFwBody) {
    elShellyFwBody.addEventListener("change", (event) => {
      const cb = event.target.closest("[data-fw-select]");
      if (!cb) return;
      const did = cb.dataset.fwSelect;
      if (cb.checked) shellyFwSelectedIds.add(did);
      else shellyFwSelectedIds.delete(did);
      renderShellyFwModal();
    });
    elShellyFwBody.addEventListener("click", (event) => {
      const actBtn = event.target.closest("[data-fw-action]");
      if (actBtn) {
        const act = actBtn.dataset.fwAction;
        if (act === "recheck") {
          loadShellyFirmware(true);
        } else if (act === "batch-update") {
          const ids = [...shellyFwSelectedIds];
          if (!ids.length) return;
          const items = (shellyFwReport && shellyFwReport.items) || [];
          const names = ids
            .map((id) => (items.find((i) => i.device_id === id) || {}).name || id)
            .join(", ");
          openConfirmModal({
            title: `${ids.length} Shelly-Update${ids.length === 1 ? "" : "s"} starten?`,
            subtitle: "Shelly-Firmware-Center",
            message: `Offizielle Stable-Updates gestaffelt starten für: ${names}? Die Geräte starten dabei jeweils kurz neu.`,
            okLabel: "Ja, jetzt updaten",
            onConfirm: () => executeShellyBatchUpdate(ids),
          });
        }
        return;
      }

      const oneBtn = event.target.closest("[data-fw-single]");
      if (oneBtn) {
        const did = oneBtn.dataset.fwSingle;
        const items = (shellyFwReport && shellyFwReport.items) || [];
        const item = items.find((i) => i.device_id === did);
        const safetyWarn =
          item && (item.safety_mode || "normal") !== "normal"
            ? " Achtung: Schaltschutz aktiv (Relais kann kurz schalten)."
            : "";
        openConfirmModal({
          title: `Update für ${item ? item.name : "Shelly"} starten?`,
          subtitle: item ? `${item.installed_version || "?"} → ${item.latest_version || "Stable"}` : "",
          message: `Offizielles Stable-Update starten? Das Gerät startet dabei kurz neu.${safetyWarn}`,
          okLabel: "Ja, Update starten",
          onConfirm: () => executeShellyBatchUpdate([did]),
        });
      }
    });
  }

  const NATIVE_APK_MIN_VERSION = "1.8.3";

  function initNativeAndroidUi() {
    const bridge = getNativeAndroidBridge();
    if (bridge) {
      document.body.classList.add("native-android-app");
      let installedVer = "";
      try {
        installedVer =
          typeof bridge.getAppVersion === "function" ? String(bridge.getAppVersion() || "") : "";
      } catch (_err) {
        installedVer = "";
      }
      const needsApkUpdate = installedVer !== NATIVE_APK_MIN_VERSION || typeof bridge.speak !== "function";
      if (elAndroidApkDownloadBtn) {
        if (needsApkUpdate) {
          elAndroidApkDownloadBtn.classList.remove("hidden");
          elAndroidApkDownloadBtn.innerHTML = `<span aria-hidden="true">⬆️</span><span>Android-App aktualisieren (v${NATIVE_APK_MIN_VERSION})</span>`;
        } else {
          elAndroidApkDownloadBtn.classList.add("hidden");
        }
      }
      if (elWindowsExeDownloadBtn) {
        elWindowsExeDownloadBtn.classList.add("hidden");
      }
      if (elNativeServerBtn) {
        elNativeServerBtn.classList.remove("hidden");
        elNativeServerBtn.addEventListener("click", () => {
          if (state.familyMode) return;
          closeNavDrawer();
          if (typeof bridge.openServerSettings === "function") {
            bridge.openServerSettings();
          }
        });
      }
      return;
    }

    const desktopBridge = getNativeDesktopBridge();
    if (desktopBridge) {
      document.body.classList.add("native-desktop-app");
      if (elAndroidApkDownloadBtn) {
        elAndroidApkDownloadBtn.classList.add("hidden");
      }
      if (elWindowsExeDownloadBtn) {
        elWindowsExeDownloadBtn.classList.add("hidden");
      }
      if (elNativeServerBtn) {
        elNativeServerBtn.classList.remove("hidden");
        elNativeServerBtn.addEventListener("click", () => {
          if (state.familyMode) return;
          closeNavDrawer();
          if (typeof desktopBridge.openServerSettings === "function") {
            desktopBridge.openServerSettings();
          }
        });
      }
    }
  }

  // Bootstrap
  initNativeAndroidUi();
  initDisplayPreferences();
  initFamilyMode();
  initHelpSystem();
  loadDevices();
  connectWebSocket();
  initCaretakerDeepLinks();

  window.setInterval(() => {
    const activeBal = state.devices.some(
      (d) =>
        d.type === "fronius" &&
        getBydBalancingInfo(d.extra && d.extra.byd && d.extra.byd.calibration).active
    );
    if (!activeBal) return;
    renderDevices();
    if (activeDetailDeviceId) {
      const openDev = state.devices.find((d) => d.id === activeDetailDeviceId);
      const isFocusedInput =
        document.activeElement &&
        (document.activeElement.tagName === "INPUT" ||
          document.activeElement.tagName === "SELECT" ||
          document.activeElement.tagName === "TEXTAREA");
      if (openDev && openDev.type === "fronius" && !isFocusedInput) {
        renderDetailModal(openDev);
      }
    }
  }, 20000);
})();
