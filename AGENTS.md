# Entwickler- & Agenten-Richtlinien (`ha-offline-home-control`)

Dieses Dokument ist **verbindlich für jedes Update** von **Offline Home Control** — egal ob durch Menschen oder KI-Agenten erstellt.

## 1. Einheitliches Hilfe-Standardkonzept (Single Source of Truth)
- **Zentrale Quelle:** Alle Hilfetexte liegen **ausschließlich** in `offline_home/app/help_registry.py` (`MODAL_HELP` und `DEVICE_HELP`). Keine Hilfetexte mehr im Frontend (`app.js` / `index.html`) hartcodieren!
- **Einheitliches UI-Pattern:** Jedes Modal besitzt oben rechts links neben dem Schließen-`×` denselben `?`-Button (`class="icon-close-btn modal-help-btn"`) und ein ausklappbares `<section class="detail-help-panel hidden">`, gerendert über `renderHelpPanelHtml(...)` inkl. `Stand: vX.Y.Z`.
- **Vollständige Abdeckung:** Jedes neue Modal braucht einen Eintrag in `MODAL_HELP` (und in `REQUIRED_MODAL_HELP_KEYS`). Jeder neue Gerätetyp braucht einen Eintrag in `DEVICE_HELP` (und in `REQUIRED_DEVICE_HELP_KEYS`) sowie ein Mapping in `resolveDeviceHelpKey(device)` in `app.js`.

## 2. Offline Home KI immer mitziehen
- Die Sprach- & Befehls-KI (`offline_home/app/voice.py`) liest ihren App-Wissensindex dynamisch aus `help_registry.build_ai_help_index()` und `search_help_offline(...)`.
- Bei neuen Geräten, Sensoren oder Steuer-Aktionen **müssen** zusätzlich geprüft und gepflegt werden:
  1. `_GEMINI_EXTRA_KEYS` in `offline_home/app/voice.py` (damit Gemini die neuen Live-Werte sieht)
  2. `_GEMINI_ALLOWED_CONTROL_ACTIONS` & Prompt-Beispiele (falls per Sprache steuerbar — kritische Server-Neustarts bleiben rein manuell mit Admin-PIN!)
  3. Offline-Parser (`parse_voice_command_offline`) für Statusabfragen ohne Internet
  4. Hausmeister-KI (`offline_home/app/ai_judge.py` & Tagesbericht-Prompt in `caretaker.py`), falls neue Wächter oder Sicherheitsketten hinzukommen.

## 3. Verbindliche Release-Checkliste (vor JEDEM Commit/Push)
Vor dem Hochziehen der Versionsnummer müssen **alle 6 Punkte** abgehakt sein:

1. **Hilfetexte aktualisiert:** `offline_home/app/help_registry.py` spiegelt alle neuen/geänderten Funktionen wider (inkl. `keywords`).
2. **Offline Home KI aktualisiert:** `offline_home/app/voice.py` (und ggf. `ai_judge.py` / `caretaker.py`) kennt neue Sensoren, Entitäten und Regeln.
3. **Dokumentation aktuell:** `offline_home/DOCS.md` (bei Konfigurations- oder Hauptfunktions-Änderungen), `CHANGELOG.md` und `offline_home/CHANGELOG.md` (neuer Abschnitt `## X.Y.Z`) sind gepflegt.
4. **Version synchron:** `offline_home/config.yaml` (`version:`) und `offline_home/app/__init__.py` (`__version__`) stimmen exakt überein (`HELP_VERSION` übernimmt `__version__` automatisch).
5. **Syntax & Tests grün:**
   - `node --check offline_home/app/static/app.js`
   - `pytest offline_home/tests/test_offline_home.py` (inkl. `test_help_registry_version_and_completeness` & `test_voice_ai_knows_new_sensors_and_app_help`)
6. **Live-Check nach Add-on-Update:** Protokoll auf fehlerfreien Start prüfen und geänderte UI-/Hilfe-/KI-Funktionen kurz verifizieren.
