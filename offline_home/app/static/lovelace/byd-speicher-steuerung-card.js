/**
 * BYD Speicher-Steuerung Card (Custom Lovelace Card)
 * Deployed automatically by Offline Home Control (v1.10.2+).
 *
 * Brings all three GEN24 / BYD control cards directly into Keller Zentrale:
 *  1) Speicher-Schnellaktionen (Entladesperre + Notstrom-Mindestreserve)
 *  2) BYD Ladebereich (GEN24 lokal: Manuell/Auto, Min/Max SoC + Flash-Schutz)
 *  3) PV-Reserve-Automatik (06:00 & 17:00 Uhr, Winter-Reserve, Live-Prognose & Sofortlauf)
 */

const CARD_TAG = "byd-speicher-steuerung-card";

class BydSpeicherSteuerungCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._config = {};
    this._lastSig = "";
    this._draft = null; // { mode, soc_min, soc_max }
    this._confirm = null; // null | "save_soc" | "run_auto"
    this._busy = false;
    this._toast = null; // { text, ok }
    this._toastTimer = null;
    this._lastSeenFeedbackTs = null;
    this._helpOpen = false;
    this.shadowRoot.addEventListener("click", (ev) => this._handleClick(ev));
    this.shadowRoot.addEventListener(
      "toggle",
      (ev) => {
        const det = ev.target;
        if (det && det.classList && det.classList.contains("help-box")) {
          this._helpOpen = Boolean(det.open);
        }
      },
      true
    );
  }

  setConfig(config) {
    this._config = {
      control_sensor: "sensor.fronius_gen24_byd_steuerung",
      soc_entity: "sensor.byd_state_of_charge",
      cal_active_entity: "input_boolean.byd_kalibrierung_aktiv",
      discharge_switch:
        "switch.heizungskeller_gemeinholzer_begrenzung_der_entladeleistung_der_batterie",
      discharge_limit_number:
        "number.heizungskeller_gemeinholzer_grenzwert_fur_die_entladeleistung_der_batterie",
      min_reserve_number:
        "number.heizungskeller_gemeinholzer_mindestreserve_der_batterie",
      ...(config || {}),
    };
    this._lastSig = "";
    if (this._hass) this._render();
  }

  getCardSize() {
    return 7;
  }

  getGridOptions() {
    return {
      columns: "full",
      rows: "auto",
      min_columns: 6,
    };
  }

  set hass(hass) {
    this._hass = hass;
    const ctrlState = hass.states[this._config.control_sensor];
    const attrs = (ctrlState && ctrlState.attributes) || {};

    // Surface fresh feedback pushed back from Offline Home Control add-on
    if (attrs.last_feedback_ts && attrs.last_feedback_ts !== this._lastSeenFeedbackTs) {
      const wasInitial = this._lastSeenFeedbackTs === null;
      this._lastSeenFeedbackTs = attrs.last_feedback_ts;
      if (!wasInitial && attrs.last_feedback) {
        this._busy = false;
        this._draft = null;
        this._showToast(attrs.last_feedback, attrs.last_feedback_ok !== false);
      }
    }

    const sig = this._computeSig();
    if (sig !== this._lastSig) {
      this._lastSig = sig;
      this._render();
    }
  }

  _computeSig() {
    if (!this._hass) return "";
    const st = (eid) => {
      const s = this._hass.states[eid];
      return s ? `${s.state}|${s.last_updated}` : "missing";
    };
    const ctrl = this._hass.states[this._config.control_sensor];
    const a = (ctrl && ctrl.attributes) || {};
    return JSON.stringify({
      ctrl: ctrl ? ctrl.state : "missing",
      sl: a.soc_limits || null,
      sa: a.soc_auto || null,
      fb: a.last_feedback_ts || null,
      soc: st(this._config.soc_entity),
      cal: st(this._config.cal_active_entity),
      dsw: st(this._config.discharge_switch),
      dlm: st(this._config.discharge_limit_number),
      res: st(this._config.min_reserve_number),
      draft: this._draft,
      confirm: this._confirm,
      busy: this._busy,
      toast: this._toast,
    });
  }

  _showToast(text, ok = true) {
    this._toast = { text: String(text), ok: Boolean(ok) };
    if (this._toastTimer) clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => {
      this._toast = null;
      this._lastSig = "";
      this._render();
    }, 6000);
    this._lastSig = "";
    this._render();
  }

  _numState(eid, fallback = null) {
    const s = this._hass && this._hass.states[eid];
    if (!s) return fallback;
    const v = parseFloat(s.state);
    return Number.isFinite(v) ? v : fallback;
  }

  _fmtDe(val, dec = 1) {
    if (typeof val !== "number" || !Number.isFinite(val)) return "–";
    return val.toLocaleString("de-DE", {
      minimumFractionDigits: dec,
      maximumFractionDigits: dec,
    });
  }

  _esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  _getCurrentLimits() {
    const ctrl = this._hass && this._hass.states[this._config.control_sensor];
    const sl = (ctrl && ctrl.attributes && ctrl.attributes.soc_limits) || {};
    const mode = sl.mode === "auto" ? "auto" : "manual";
    const soc_min = typeof sl.soc_min === "number" ? sl.soc_min : 5;
    const soc_max = typeof sl.soc_max === "number" ? sl.soc_max : 100;
    return {
      mode,
      soc_min,
      soc_max,
      configured: Boolean(sl.configured),
      auth_error: Boolean(sl.auth_error),
      available: typeof sl.soc_min === "number" || sl.mode === "auto" || sl.mode === "manual",
    };
  }

  _ensureDraft() {
    if (!this._draft) {
      const cur = this._getCurrentLimits();
      this._draft = {
        mode: cur.mode,
        soc_min: cur.soc_min,
        soc_max: cur.soc_max,
      };
    }
    return this._draft;
  }

  _isDirty() {
    if (!this._draft) return false;
    const cur = this._getCurrentLimits();
    return (
      this._draft.mode !== cur.mode ||
      this._draft.soc_min !== cur.soc_min ||
      this._draft.soc_max !== cur.soc_max
    );
  }

  async _fireControlEvent(payload, pendingLabel) {
    if (!this._hass) return;
    this._busy = true;
    this._confirm = null;
    this._showToast(pendingLabel || "Befehl an GEN24 gesendet…", true);
    try {
      const ctrl = this._hass.states[this._config.control_sensor];
      const devId = ctrl && ctrl.attributes && ctrl.attributes.device_id;
      await this._hass.callApi("POST", "events/offline_home_control", {
        ...(devId ? { device_id: devId } : {}),
        ...payload,
      });
      // Safety fallback to clear busy flag if feedback matches previous timestamp
      setTimeout(() => {
        if (this._busy) {
          this._busy = false;
          this._lastSig = "";
          this._render();
        }
      }, 4500);
    } catch (err) {
      this._busy = false;
      this._showToast(`Fehler beim Senden: ${err?.message || err}`, false);
    }
  }

  async _toggleDischargeBlock(enable) {
    if (!this._hass) return;
    const calOn =
      this._hass.states[this._config.cal_active_entity]?.state === "on";
    if (calOn) {
      this._showToast("Gesperrt während aktiver BYD-Kalibrierung.", false);
      return;
    }
    try {
      if (enable) {
        await this._hass.callService("number", "set_value", {
          entity_id: this._config.discharge_limit_number,
          value: 0,
        });
        await this._hass.callService("switch", "turn_on", {
          entity_id: this._config.discharge_switch,
        });
        this._showToast("Entladesperre aktiviert (Akku halten)", true);
      } else {
        await this._hass.callService("switch", "turn_off", {
          entity_id: this._config.discharge_switch,
        });
        this._showToast("Entladesperre deaktiviert", true);
      }
    } catch (err) {
      this._showToast(`Fehler: ${err?.message || err}`, false);
    }
  }

  async _setMinReserve(pct) {
    if (!this._hass) return;
    try {
      await this._hass.callService("number", "set_value", {
        entity_id: this._config.min_reserve_number,
        value: Number(pct),
      });
      this._showToast(`Notstrom-Mindestreserve auf ${pct} % gesetzt`, true);
    } catch (err) {
      this._showToast(`Fehler: ${err?.message || err}`, false);
    }
  }

  _handleClick(ev) {
    const btn = ev.target.closest("[data-action]");
    if (!btn || btn.disabled) return;
    const action = btn.dataset.action;

    if (action === "discharge_toggle") {
      const targetOn = btn.dataset.on === "true";
      this._toggleDischargeBlock(targetOn);
      return;
    }

    if (action === "min_reserve") {
      this._setMinReserve(Number(btn.dataset.val));
      return;
    }

    if (action === "soc_mode") {
      const d = this._ensureDraft();
      d.mode = btn.dataset.mode === "auto" ? "auto" : "manual";
      this._confirm = null;
      this._lastSig = "";
      this._render();
      return;
    }

    if (action === "soc_min") {
      const d = this._ensureDraft();
      const val = Math.max(5, Math.min(95, Number(btn.dataset.val)));
      d.mode = "manual";
      d.soc_min = Math.min(val, d.soc_max - 5);
      this._confirm = null;
      this._lastSig = "";
      this._render();
      return;
    }

    if (action === "soc_max") {
      const d = this._ensureDraft();
      const calOn =
        this._hass?.states[this._config.cal_active_entity]?.state === "on";
      let val = Math.max(10, Math.min(100, Number(btn.dataset.val)));
      if (calOn && val < 100) {
        this._showToast("Max SoC während BYD-Kalibrierung auf 100 % gesperrt.", false);
        return;
      }
      d.mode = "manual";
      d.soc_max = Math.max(val, d.soc_min + 5);
      this._confirm = null;
      this._lastSig = "";
      this._render();
      return;
    }

    if (action === "soc_save_ask") {
      if (!this._isDirty()) return;
      this._confirm = "save_soc";
      this._lastSig = "";
      this._render();
      return;
    }

    if (action === "soc_save_confirm") {
      const d = this._ensureDraft();
      this._fireControlEvent(
        {
          action: "fronius_soc_limits",
          mode: d.mode,
          soc_min: d.soc_min,
          soc_max: d.soc_max,
        },
        "Speichere Ladebereich am GEN24…"
      );
      return;
    }

    if (action === "auto_toggle") {
      const targetOn = btn.dataset.on === "true";
      this._fireControlEvent(
        { action: "fronius_soc_auto_config", on: targetOn },
        targetOn
          ? "Aktiviere PV-Reserve-Automatik…"
          : "Deaktiviere PV-Reserve-Automatik…"
      );
      return;
    }

    if (action === "auto_notify") {
      const targetNotify = btn.dataset.on === "true";
      this._fireControlEvent(
        { action: "fronius_soc_auto_config", notify_enabled: targetNotify },
        targetNotify
          ? "Aktiviere Push-Benachrichtigung…"
          : "Deaktiviere Push-Benachrichtigung…"
      );
      return;
    }

    if (action === "auto_reserve") {
      const pct = Number(btn.dataset.val);
      this._fireControlEvent(
        { action: "fronius_soc_auto_config", value: pct },
        `Setze max. Winter-Notstromreserve auf ${pct} %…`
      );
      return;
    }

    if (action === "auto_run_ask") {
      this._confirm = "run_auto";
      this._lastSig = "";
      this._render();
      return;
    }

    if (action === "auto_run_confirm") {
      this._fireControlEvent(
        { action: "fronius_soc_auto_run" },
        "Führe PV-Reserve-Automatik aus…"
      );
      return;
    }

    if (action === "cancel_confirm") {
      this._confirm = null;
      this._lastSig = "";
      this._render();
    }
  }

  _render() {
    if (!this._hass) return;

    const ctrl = this._hass.states[this._config.control_sensor];
    const attrs = (ctrl && ctrl.attributes) || {};
    const curSoc =
      this._numState(this._config.soc_entity) ??
      (typeof attrs.battery_soc === "number" ? attrs.battery_soc : null);
    const calActive =
      this._hass.states[this._config.cal_active_entity]?.state === "on";

    // Box 1: Quick actions
    const dswOn =
      this._hass.states[this._config.discharge_switch]?.state === "on";
    const dlmVal = this._numState(this._config.discharge_limit_number, 0);
    const dischargeBlocked = dswOn && (dlmVal === null || dlmVal <= 50);
    const minReserve = this._numState(this._config.min_reserve_number, 0);
    const minReserveInt = minReserve !== null ? Math.round(minReserve) : 0;

    // Box 2: GEN24 Ladebereich
    const curLim = this._getCurrentLimits();
    const viewLim = this._draft || curLim;
    const isDirty = this._isDirty();
    const isManual = viewLim.mode === "manual";
    const barMin = isManual ? viewLim.soc_min : 5;
    const barMax = isManual ? viewLim.soc_max : 100;
    const socMarkerPct =
      curSoc !== null ? Math.max(0, Math.min(100, curSoc)) : null;
    const rangeBadge = isManual
      ? `${viewLim.soc_min} – ${viewLim.soc_max} %`
      : "Automatisch";
    const canWriteGen24 = Boolean(ctrl && curLim.configured && !curLim.auth_error);

    // Box 3: PV-Reserve-Automatik
    const sa = attrs.soc_auto && typeof attrs.soc_auto === "object" ? attrs.soc_auto : null;
    const autoOn = Boolean(sa && sa.enabled);
    const notifyOn = !sa || sa.notify_enabled !== false;
    const winRes = sa && typeof sa.winter_reserve_pct === "number" ? sa.winter_reserve_pct : 70;
    const pvToday = sa && typeof sa.forecast_today_kwh === "number" ? `${this._fmtDe(sa.forecast_today_kwh, 1)} kWh` : "–";
    const pvTomorrow = sa && typeof sa.forecast_tomorrow_kwh === "number" ? `${this._fmtDe(sa.forecast_tomorrow_kwh, 1)} kWh` : "–";
    const baseLoad = sa && typeof sa.base_load_kwh === "number" ? `~${this._fmtDe(sa.base_load_kwh, 0)} kWh` : "–";
    const wpNote =
      sa && typeof sa.vitocal_avg_kwh === "number"
        ? `WP Ø ${this._fmtDe(sa.vitocal_avg_kwh, 1)} kWh`
        : "3-Tage Ø";
    const targetMin = sa && typeof sa.target_min_soc === "number" ? sa.target_min_soc : winRes;
    const resKwh = sa && typeof sa.reserve_kwh === "number" ? this._fmtDe(sa.reserve_kwh, 1) : "–";
    const stageLbl = (sa && sa.stage_label) || "Bereit";
    const reason = (sa && sa.reason) || "Warte auf PV-Prognose aus Home Assistant…";
    let lastRun = "Zeitplan: 06:00 Uhr (Heute) & 17:00 Uhr (Morgen) · GEN24-Flash-Schutz aktiv";
    if (sa && (sa.last_run_at || sa.last_action)) {
      let tsPart = "";
      if (sa.last_run_at) {
        const dt = new Date(sa.last_run_at);
        tsPart = Number.isNaN(dt.getTime())
          ? String(sa.last_run_at)
          : dt.toLocaleString("de-DE", {
              day: "2-digit",
              month: "2-digit",
              hour: "2-digit",
              minute: "2-digit",
            });
      }
      lastRun = `Letzter Lauf: ${[tsPart, sa.last_action].filter(Boolean).join(" · ")}`;
    }
    const canRunAuto = Boolean(canWriteGen24 && sa && sa.available && !calActive);

    const toastHtml = this._toast
      ? `<div class="toast ${this._toast.ok ? "ok" : "err"}">${this._toast.ok ? "✓ " : "⚠ "}${this._esc(this._toast.text)}</div>`
      : "";

    const saveConfirmHtml =
      this._confirm === "save_soc"
        ? `<div class="confirm-bar">
            <span><strong>Flash-Schutz:</strong> ${isManual ? `Manuell (${viewLim.soc_min}–${viewLim.soc_max} %)` : "Automatisch"} jetzt am GEN24 speichern?</span>
            <div class="confirm-actions">
              <button type="button" class="pill" data-action="cancel_confirm">Abbrechen</button>
              <button type="button" class="pill primary" data-action="soc_save_confirm">Ja, speichern</button>
            </div>
          </div>`
        : "";

    const runConfirmHtml =
      this._confirm === "run_auto"
        ? `<div class="confirm-bar">
            <span>Empfohlenes Fenster <strong>Manuell (${targetMin}–100 %, ca. ${resKwh} kWh)</strong> jetzt prüfen &amp; anwenden?</span>
            <div class="confirm-actions">
              <button type="button" class="pill" data-action="cancel_confirm">Abbrechen</button>
              <button type="button" class="pill primary" data-action="auto_run_confirm">Ja, anwenden</button>
            </div>
          </div>`
        : "";

    const offlineNotice = !ctrl
      ? `<div class="warn-note">⏳ Warte auf <code>${this._esc(this._config.control_sensor)}</code> vom Offline Home Control Add-on…</div>`
      : !curLim.configured
        ? `<div class="warn-note">🔑 GEN24 Passwort in den Offline-Home-Add-on-Optionen eintragen, um Min/Max SoC direkt zu schreiben.</div>`
        : curLim.auth_error
          ? `<div class="warn-note err">⚠ GEN24 Anmeldung fehlgeschlagen – Zugangsdaten in Offline Home prüfen.</div>`
          : "";

    this.shadowRoot.innerHTML = `
      <style>
        :host {
          display: block;
          font-family: var(--paper-font-body1_-_font-family, system-ui, -apple-system, sans-serif);
        }
        * { box-sizing: border-box; }
        .grid {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(305px, 1fr));
          gap: 12px;
        }
        ha-card {
          background: var(--ha-card-background, var(--card-background-color, #1a1f29));
          color: var(--primary-text-color, #f1f5f9);
          border-radius: var(--ha-card-border-radius, 16px);
          border: 1px solid var(--ha-card-border-color, var(--divider-color, rgba(148,163,184,0.18)));
          padding: 15px 16px;
          display: flex;
          flex-direction: column;
          gap: 12px;
        }
        .head {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
        }
        .title {
          font-size: 0.78rem;
          font-weight: 750;
          letter-spacing: 0.06em;
          text-transform: uppercase;
          color: var(--secondary-text-color, #94a3b8);
          display: inline-flex;
          align-items: center;
          gap: 6px;
        }
        .val-accent {
          font-size: 0.92rem;
          font-weight: 800;
          color: var(--primary-text-color, #f8fafc);
          font-variant-numeric: tabular-nums;
        }
        .status-chip {
          display: inline-flex;
          align-items: center;
          gap: 6px;
          font-size: 0.72rem;
          font-weight: 800;
          padding: 3px 10px;
          border-radius: 999px;
          letter-spacing: 0.03em;
        }
        .status-chip .dot {
          width: 7px;
          height: 7px;
          border-radius: 50%;
          background: currentColor;
        }
        .status-chip.on {
          background: rgba(34, 197, 94, 0.18);
          color: #4ade80;
          border: 1px solid rgba(34, 197, 94, 0.38);
        }
        .status-chip.paused {
          background: rgba(245, 158, 11, 0.18);
          color: #fcd34d;
          border: 1px solid rgba(245, 158, 11, 0.4);
        }
        .status-chip.off {
          background: rgba(148, 163, 184, 0.14);
          color: var(--secondary-text-color, #94a3b8);
          border: 1px solid rgba(148, 163, 184, 0.25);
        }
        .row-box {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 10px;
          padding: 11px 13px;
          border-radius: 12px;
          background: rgba(128, 128, 128, 0.09);
          border: 1px solid rgba(148, 163, 184, 0.16);
        }
        .row-info {
          display: flex;
          flex-direction: column;
          gap: 2px;
          min-width: 0;
        }
        .row-title {
          font-size: 0.9rem;
          font-weight: 700;
          color: var(--primary-text-color, #f8fafc);
        }
        .row-sub {
          font-size: 0.76rem;
          color: var(--secondary-text-color, #94a3b8);
        }
        .sub-head {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
          margin-top: 2px;
        }
        .sub-label {
          font-size: 0.73rem;
          font-weight: 700;
          letter-spacing: 0.05em;
          text-transform: uppercase;
          color: var(--secondary-text-color, #94a3b8);
        }
        .pill-row {
          display: flex;
          gap: 8px;
          flex-wrap: nowrap;
        }
        .pill {
          flex: 1 1 0;
          min-width: 0;
          padding: 9px 10px;
          border-radius: 11px;
          border: 1px solid rgba(148, 163, 184, 0.22);
          background: rgba(128, 128, 128, 0.1);
          color: var(--primary-text-color, #e2e8f0);
          font-size: 0.84rem;
          font-weight: 700;
          cursor: pointer;
          text-align: center;
          transition: background 0.14s ease, border-color 0.14s ease, transform 0.1s ease;
          font-variant-numeric: tabular-nums;
        }
        .pill:hover:not(:disabled) {
          background: rgba(56, 189, 248, 0.16);
          border-color: rgba(56, 189, 248, 0.45);
        }
        .pill:active:not(:disabled) { transform: scale(0.97); }
        .pill:disabled { opacity: 0.4; cursor: not-allowed; }
        .pill.active, .pill.primary {
          background: rgba(59, 130, 246, 0.24);
          border-color: rgba(96, 165, 250, 0.65);
          color: #93c5fd;
        }
        .pill.green-on {
          background: rgba(16, 185, 129, 0.22);
          border-color: rgba(52, 211, 153, 0.65);
          color: #6ee7b7;
        }
        .pill.danger {
          background: rgba(239, 68, 68, 0.2);
          border-color: rgba(248, 113, 113, 0.55);
          color: #fca5a5;
        }
        .pill.save-ready {
          background: linear-gradient(135deg, rgba(16, 185, 129, 0.28), rgba(56, 189, 248, 0.24));
          border-color: rgba(52, 211, 153, 0.65);
          color: #6ee7b7;
        }
        .pill.compact {
          flex: 0 0 auto;
          padding: 8px 16px;
        }
        /* SoC Range Bar */
        .range-wrap {
          display: flex;
          flex-direction: column;
          gap: 6px;
        }
        .range-track {
          position: relative;
          height: 12px;
          border-radius: 999px;
          background: rgba(148, 163, 184, 0.22);
          overflow: visible;
        }
        .range-fill {
          position: absolute;
          top: 0;
          bottom: 0;
          border-radius: 999px;
          background: linear-gradient(90deg, #38bdf8, #34d399);
          transition: left 0.2s ease, width 0.2s ease;
        }
        .range-marker {
          position: absolute;
          top: -4px;
          width: 4px;
          height: 20px;
          border-radius: 3px;
          background: #ffffff;
          box-shadow: 0 0 6px rgba(0,0,0,0.65);
          transform: translateX(-50%);
        }
        .range-labels {
          display: flex;
          justify-content: space-between;
          font-size: 0.76rem;
          color: var(--secondary-text-color, #94a3b8);
          font-variant-numeric: tabular-nums;
        }
        .range-labels strong {
          color: var(--primary-text-color, #f8fafc);
        }
        /* Horizontal Stepper */
        .stepper {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 10px;
          padding: 8px 10px;
          border-radius: 12px;
          background: rgba(128, 128, 128, 0.09);
          border: 1px solid rgba(148, 163, 184, 0.16);
        }
        .step-btn {
          flex: 0 0 auto;
          min-width: 58px;
          height: 38px;
          border-radius: 10px;
          border: 1px solid rgba(148, 163, 184, 0.25);
          background: rgba(128, 128, 128, 0.14);
          color: var(--primary-text-color, #f8fafc);
          font-size: 0.85rem;
          font-weight: 750;
          cursor: pointer;
        }
        .step-btn:hover:not(:disabled) {
          background: rgba(56, 189, 248, 0.18);
          border-color: rgba(56, 189, 248, 0.5);
        }
        .step-btn:disabled { opacity: 0.35; cursor: not-allowed; }
        .step-mid {
          flex: 1 1 auto;
          text-align: center;
        }
        .step-val {
          font-size: 1.12rem;
          font-weight: 800;
          color: var(--primary-text-color, #f8fafc);
          font-variant-numeric: tabular-nums;
        }
        .step-sub {
          font-size: 0.72rem;
          color: var(--secondary-text-color, #94a3b8);
        }
        /* KPI Grid & Calc Box */
        .kpi-grid {
          display: grid;
          grid-template-columns: repeat(3, minmax(0, 1fr));
          gap: 8px;
        }
        .kpi {
          padding: 8px 10px;
          border-radius: 11px;
          background: rgba(128, 128, 128, 0.09);
          border: 1px solid rgba(148, 163, 184, 0.16);
          display: flex;
          flex-direction: column;
          gap: 2px;
        }
        .kpi-lbl {
          font-size: 0.69rem;
          font-weight: 650;
          color: var(--secondary-text-color, #94a3b8);
        }
        .kpi-val {
          font-size: 0.88rem;
          font-weight: 800;
          color: var(--primary-text-color, #f8fafc);
          font-variant-numeric: tabular-nums;
        }
        .kpi-sub {
          font-size: 0.68rem;
          color: var(--secondary-text-color, #94a3b8);
        }
        .calc-box {
          padding: 10px 12px;
          border-radius: 12px;
          background: rgba(56, 189, 248, 0.09);
          border: 1px solid rgba(56, 189, 248, 0.3);
          display: flex;
          flex-direction: column;
          gap: 5px;
        }
        .calc-head {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 6px;
          flex-wrap: wrap;
          font-size: 0.84rem;
        }
        .stage-pill {
          font-size: 0.68rem;
          font-weight: 750;
          padding: 2px 8px;
          border-radius: 999px;
          background: rgba(16, 185, 129, 0.18);
          color: #6ee7b7;
          border: 1px solid rgba(16, 185, 129, 0.36);
        }
        .calc-sub {
          font-size: 0.75rem;
          line-height: 1.38;
          color: var(--secondary-text-color, #94a3b8);
        }
        .calc-last {
          font-size: 0.71rem;
          color: var(--secondary-text-color, #94a3b8);
          padding-top: 4px;
          border-top: 1px dashed rgba(148, 163, 184, 0.25);
        }
        .confirm-bar {
          padding: 10px 12px;
          border-radius: 11px;
          background: rgba(245, 158, 11, 0.12);
          border: 1px solid rgba(245, 158, 11, 0.4);
          display: flex;
          flex-direction: column;
          gap: 8px;
          font-size: 0.79rem;
        }
        .confirm-actions {
          display: flex;
          gap: 8px;
        }
        .warn-note {
          padding: 8px 10px;
          border-radius: 10px;
          background: rgba(245, 158, 11, 0.1);
          border: 1px solid rgba(245, 158, 11, 0.3);
          font-size: 0.76rem;
          color: var(--primary-text-color, #fde68a);
        }
        .warn-note.err {
          background: rgba(239, 68, 68, 0.12);
          border-color: rgba(239, 68, 68, 0.35);
          color: #fca5a5;
        }
        .toast {
          margin-top: 10px;
          padding: 9px 14px;
          border-radius: 11px;
          font-size: 0.82rem;
          font-weight: 650;
        }
        .toast.ok {
          background: rgba(16, 185, 129, 0.18);
          border: 1px solid rgba(16, 185, 129, 0.45);
          color: #6ee7b7;
        }
        .toast.err {
          background: rgba(239, 68, 68, 0.18);
          border: 1px solid rgba(239, 68, 68, 0.45);
          color: #fca5a5;
        }
        .cal-lock {
          padding: 8px 10px;
          border-radius: 10px;
          background: rgba(245, 158, 11, 0.14);
          border: 1px solid rgba(245, 158, 11, 0.38);
          font-size: 0.76rem;
          font-weight: 600;
        }
        details.help-box {
          margin-top: 10px;
          border-radius: var(--ha-card-border-radius, 14px);
          background: var(--ha-card-background, var(--card-background-color, #1a1f29));
          border: 1px solid var(--ha-card-border-color, var(--divider-color, rgba(148,163,184,0.18)));
          color: var(--primary-text-color, #f1f5f9);
          overflow: hidden;
        }
        details.help-box summary {
          cursor: pointer;
          list-style: none;
          padding: 11px 15px;
          font-size: 0.84rem;
          font-weight: 700;
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
          user-select: none;
        }
        details.help-box summary::-webkit-details-marker { display: none; }
        details.help-box summary::after {
          content: "▾";
          font-size: 0.9rem;
          color: var(--secondary-text-color, #94a3b8);
          transition: transform 0.18s ease;
        }
        details.help-box[open] summary::after {
          transform: rotate(180deg);
        }
        .help-grid {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
          gap: 10px;
          padding: 2px 15px 14px;
          border-top: 1px solid rgba(148, 163, 184, 0.14);
        }
        .help-col {
          padding: 10px 12px;
          border-radius: 11px;
          background: rgba(128, 128, 128, 0.08);
          border: 1px solid rgba(148, 163, 184, 0.14);
          font-size: 0.78rem;
          line-height: 1.45;
          color: var(--secondary-text-color, #cbd5e1);
        }
        .help-col h4 {
          margin: 0 0 6px;
          font-size: 0.8rem;
          font-weight: 750;
          color: var(--primary-text-color, #f8fafc);
        }
        .help-col ul {
          margin: 0;
          padding-left: 16px;
          display: flex;
          flex-direction: column;
          gap: 4px;
        }
        .help-col strong {
          color: var(--primary-text-color, #f8fafc);
        }
      </style>

      <div class="grid">
        <!-- 1) SPEICHER-SCHNELLAKTIONEN -->
        <ha-card>
          <div class="head">
            <span class="title">⚡ Speicher-Schnellaktionen</span>
            ${calActive ? `<span class="status-chip on">⚡ Kalibrierung</span>` : ""}
          </div>

          ${calActive ? `<div class="cal-lock">🔒 BYD-Kalibrierung aktiv – Entladesperre und Automatik sind pausiert.</div>` : ""}

          <div class="row-box">
            <div class="row-info">
              <span class="row-title">Entladesperre (Akku halten)</span>
              <span class="row-sub">${dischargeBlocked ? "Akku-Entladung ist aktuell gesperrt (0 W)" : "Normale Akku-Entladung aktiv"}</span>
            </div>
            <button type="button" class="pill compact ${dischargeBlocked ? "danger" : ""}" data-action="discharge_toggle" data-on="${!dischargeBlocked}" ${calActive ? "disabled" : ""}>
              ${dischargeBlocked ? "Aktiv" : "Aus"}
            </button>
          </div>

          <div class="sub-head">
            <span class="sub-label">Notstrom-Mindestreserve</span>
            <span class="val-accent">${minReserveInt} %</span>
          </div>
          <div class="pill-row">
            ${[0, 5, 20, 50]
              .map(
                (p) =>
                  `<button type="button" class="pill ${minReserveInt === p ? "active" : ""}" data-action="min_reserve" data-val="${p}">${p} %</button>`
              )
              .join("")}
          </div>

          <div class="row-box" style="margin-top:auto">
            <div class="row-info">
              <span class="row-title">Aktueller Speicherstand</span>
              <span class="row-sub">BYD HVS 20,48 kWh · 2 Türme</span>
            </div>
            <span class="val-accent">${curSoc !== null ? `${Math.round(curSoc)} %` : "–"}</span>
          </div>
        </ha-card>

        <!-- 2) BYD LADEBEREICH (GEN24) -->
        <ha-card>
          <div class="head">
            <span class="title">🔋 BYD Ladebereich (GEN24)</span>
            <span class="val-accent">${this._esc(rangeBadge)}</span>
          </div>

          ${offlineNotice}

          <div class="range-wrap">
            <div class="range-track">
              <div class="range-fill" style="left:${barMin}%;width:${Math.max(2, barMax - barMin)}%"></div>
              ${socMarkerPct !== null ? `<div class="range-marker" style="left:${socMarkerPct}%" title="Aktuell ${Math.round(curSoc)} %"></div>` : ""}
            </div>
            <div class="range-labels">
              <span>Min ${barMin} %</span>
              <strong>Aktuell ${curSoc !== null ? `${Math.round(curSoc)} %` : "–"}</strong>
              <span>Max ${barMax} %</span>
            </div>
          </div>

          <div class="pill-row">
            <button type="button" class="pill ${isManual ? "active" : ""}" data-action="soc_mode" data-mode="manual" ${!canWriteGen24 ? "disabled" : ""}>Manuell</button>
            <button type="button" class="pill ${!isManual ? "active" : ""}" data-action="soc_mode" data-mode="auto" ${!canWriteGen24 ? "disabled" : ""}>Automatisch</button>
          </div>

          <div class="sub-head">
            <span class="sub-label">Minimaler Ladezustand (Min SoC)</span>
            <span class="val-accent">${viewLim.soc_min} %</span>
          </div>
          <div class="stepper">
            <button type="button" class="step-btn" data-action="soc_min" data-val="${viewLim.soc_min - 5}" ${!canWriteGen24 || viewLim.soc_min <= 5 ? "disabled" : ""}>−5 %</button>
            <div class="step-mid">
              <div class="step-val">${viewLim.soc_min} %</div>
              <div class="step-sub">Untere Grenze (5–95 %)</div>
            </div>
            <button type="button" class="step-btn" data-action="soc_min" data-val="${viewLim.soc_min + 5}" ${!canWriteGen24 || viewLim.soc_min >= viewLim.soc_max - 5 ? "disabled" : ""}>+5 %</button>
          </div>
          <div class="pill-row">
            ${[5, 20, 40, 60]
              .map(
                (p) =>
                  `<button type="button" class="pill ${isManual && viewLim.soc_min === p ? "active" : ""}" data-action="soc_min" data-val="${p}" ${!canWriteGen24 ? "disabled" : ""}>${p} %</button>`
              )
              .join("")}
          </div>

          <div class="sub-head">
            <span class="sub-label">Maximaler Ladezustand (Max SoC)</span>
            <span class="val-accent">${viewLim.soc_max} %</span>
          </div>
          <div class="stepper">
            <button type="button" class="step-btn" data-action="soc_max" data-val="${viewLim.soc_max - 5}" ${!canWriteGen24 || calActive || viewLim.soc_max <= viewLim.soc_min + 5 ? "disabled" : ""}>−5 %</button>
            <div class="step-mid">
              <div class="step-val">${viewLim.soc_max} %</div>
              <div class="step-sub">Obere Grenze (10–100 %)</div>
            </div>
            <button type="button" class="step-btn" data-action="soc_max" data-val="${viewLim.soc_max + 5}" ${!canWriteGen24 || viewLim.soc_max >= 100 ? "disabled" : ""}>+5 %</button>
          </div>
          <div class="pill-row">
            ${[70, 80, 90, 100]
              .map(
                (p) =>
                  `<button type="button" class="pill ${isManual && viewLim.soc_max === p ? "active" : ""}" data-action="soc_max" data-val="${p}" ${!canWriteGen24 || (calActive && p < 100) ? "disabled" : ""}>${p} %</button>`
              )
              .join("")}
          </div>

          ${saveConfirmHtml}
          <button type="button" class="pill ${isDirty ? "save-ready" : ""}" data-action="soc_save_ask" ${!canWriteGen24 || !isDirty || this._busy ? "disabled" : ""}>
            ${this._busy ? "⏳ Speichere am GEN24…" : isDirty ? "💾 Am GEN24 speichern" : "✓ Gespeichert"}
          </button>
        </ha-card>

        <!-- 3) PV-RESERVE-AUTOMATIK -->
        <ha-card>
          <div class="head">
            <span class="title">🤖 PV-Reserve-Automatik</span>
            <span class="status-chip ${!autoOn ? "off" : calActive ? "paused" : "on"}"><span class="dot"></span>${!autoOn ? "AUS" : calActive ? "PAUSIERT" : "AUTOMATIK AKTIV"}</span>
          </div>

          <div class="row-box">
            <div class="row-info">
              <span class="row-title">Dynamische Notstromreserve</span>
              <span class="row-sub">Prüft täglich um 06:00 &amp; 17:00 Uhr</span>
            </div>
            <button type="button" class="pill compact ${autoOn ? "active green-on" : ""}" data-action="auto_toggle" data-on="${!autoOn}" ${!ctrl || this._busy ? "disabled" : ""}>
              ${autoOn ? "● An" : "Aus"}
            </button>
          </div>

          <div class="row-box">
            <div class="row-info">
              <span class="row-title">🔔 Push-Benachrichtigung</span>
              <span class="row-sub">${notifyOn ? "Handy-Push bei Anpassung (Ziel-% &amp; Grund)" : "Aus – keine Handy-Benachrichtigung"}</span>
            </div>
            <button type="button" class="pill compact ${notifyOn ? "active green-on" : ""}" data-action="auto_notify" data-on="${!notifyOn}" ${!ctrl || this._busy ? "disabled" : ""}>
              ${notifyOn ? "● An" : "Aus"}
            </button>
          </div>

          <div class="sub-head">
            <span class="sub-label">Max. Winter-Notstromreserve</span>
            <span class="val-accent">${winRes} %</span>
          </div>
          <div class="pill-row">
            ${[40, 50, 60, 70, 80]
              .map(
                (p) =>
                  `<button type="button" class="pill ${winRes === p ? "active" : ""}" data-action="auto_reserve" data-val="${p}" ${!ctrl || this._busy ? "disabled" : ""}>${p} %</button>`
              )
              .join("")}
          </div>

          <div class="kpi-grid">
            <div class="kpi">
              <span class="kpi-lbl">PV Heute</span>
              <span class="kpi-val">${this._esc(pvToday)}</span>
              <span class="kpi-sub">Prognose</span>
            </div>
            <div class="kpi">
              <span class="kpi-lbl">PV Morgen</span>
              <span class="kpi-val">${this._esc(pvTomorrow)}</span>
              <span class="kpi-sub">Prognose</span>
            </div>
            <div class="kpi">
              <span class="kpi-lbl">Ø Basislast</span>
              <span class="kpi-val">${this._esc(baseLoad)}</span>
              <span class="kpi-sub">${this._esc(wpNote)}</span>
            </div>
          </div>

          <div class="calc-box">
            <div class="calc-head">
              <strong>Ziel: Manuell ${targetMin}–100 % (${resKwh} kWh)</strong>
              <span class="stage-pill">${this._esc(stageLbl)}</span>
            </div>
            <div class="calc-sub">${this._esc(reason)}</div>
            <div class="calc-last">${this._esc(lastRun)}</div>
          </div>

          ${runConfirmHtml}
          <button type="button" class="pill ${canRunAuto ? "primary" : ""}" style="margin-top:auto" data-action="auto_run_ask" ${!canRunAuto || this._busy ? "disabled" : ""}>
            ▶ Jetzt prüfen &amp; anwenden
          </button>
        </ha-card>
      </div>

      <details class="help-box" ${this._helpOpen ? "open" : ""}>
        <summary>📖 Kurzanleitung: Speicher-Schnellaktionen, Ladebereich &amp; PV-Reserve-Automatik</summary>
        <div class="help-grid">
          <div class="help-col">
            <h4>⚡ 1. Speicher-Schnellaktionen</h4>
            <ul>
              <li><strong>Entladesperre (Akku halten):</strong> Setzt die Akku-Entladung sofort auf 0 W und friert den aktuellen Ladestand ein (z. B. vor Unwetter). Während aktiver BYD-Kalibrierung gesperrt.</li>
              <li><strong>Notstrom-Mindestreserve (0–50 %):</strong> Schnelle Reserve-Grenze direkt über Home Assistant, ohne Flash-Schreibvorgang am GEN24.</li>
              <li><strong>Zusammenspiel:</strong> Es gilt im Betrieb immer der <strong>höhere</strong> Wert aus Notstrom-Mindestreserve und GEN24 Min SoC.</li>
            </ul>
          </div>
          <div class="help-col">
            <h4>🔋 2. BYD Ladebereich (GEN24)</h4>
            <ul>
              <li><strong>Manuell:</strong> Feste Grenzen für Min SoC (5–95 %) und Max SoC (10–100 %) direkt im Wechselrichter – funktioniert auch 100 % offline.</li>
              <li><strong>Automatisch:</strong> Übergibt das Ladefenster wieder der Fronius-Standardsteuerung (typisch 5–100 %).</li>
              <li><strong>Flash-Schutz:</strong> Änderungen werden erst nach Klick auf <strong>„💾 Am GEN24 speichern“</strong> geschrieben, um den Wechselrichter-Speicher zu schonen.</li>
            </ul>
          </div>
          <div class="help-col">
            <h4>🤖 3. PV-Reserve-Automatik</h4>
            <ul>
              <li><strong>Ablauf (06:00 &amp; 17:00 Uhr):</strong> Vergleicht die PV-Prognose (morgens <em>Heute</em>, abends <em>Morgen</em>) mit deiner 3-Tage-Basislast (Vitocal + Haushalt, ohne Wattpilot).</li>
              <li><strong>Winter / wenig Sonne:</strong> Hält die eingestellte <strong>Max. Winter-Notstromreserve</strong> (z. B. 70 % ≈ 14,3 kWh).</li>
              <li><strong>Sonnige Tage:</strong> Öffnet den Min SoC schrittweise bis 5 %, damit PV-Überschuss voll geladen werden kann. Schreibt nur bei Wertänderung und pausiert bei BYD-Kalibrierung.</li>
            </ul>
          </div>
        </div>
      </details>
      ${toastHtml}
    `;
  }
}

if (!customElements.get(CARD_TAG)) {
  customElements.define(CARD_TAG, BydSpeicherSteuerungCard);
}

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === CARD_TAG)) {
  window.customCards.push({
    type: CARD_TAG,
    name: "BYD Speicher-Steuerung (GEN24 & PV-Automatik)",
    description:
      "Speicher-Schnellaktionen, GEN24 Min/Max SoC Ladebereich und dynamische PV-Reserve-Automatik.",
  });
}
