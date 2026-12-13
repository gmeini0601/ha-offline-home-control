//go:build windows

package main

import (
	"encoding/json"
	"fmt"
	"html"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"

	"github.com/jchv/go-webview2"
	"golang.org/x/sys/windows"
)

const (
	appTitle         = "Offline Home Control"
	appVersion       = "1.0.0"
	defaultServerURL = "http://192.168.178.195:8099"
	defaultWidth     = 1280
	defaultHeight    = 860
	minWidth         = 640
	minHeight        = 480
)

type AppConfig struct {
	ServerURL string `json:"server_url"`
	Width     int    `json:"width"`
	Height    int    `json:"height"`
}

var (
	user32               = windows.NewLazySystemDLL("user32.dll")
	dwmapi               = windows.NewLazySystemDLL("dwmapi.dll")
	procGetWindowRect    = user32.NewProc("GetWindowRect")
	procGetWindowLongPtr = user32.NewProc("GetWindowLongPtrW")
	procSetWindowLongPtr = user32.NewProc("SetWindowLongPtrW")
	procSetWindowPos     = user32.NewProc("SetWindowPos")
	procMonitorFromWin   = user32.NewProc("MonitorFromWindow")
	procGetMonitorInfo   = user32.NewProc("GetMonitorInfoW")
	procIsIconic         = user32.NewProc("IsIconic")
	procIsZoomed         = user32.NewProc("IsZoomed")
	procMessageBox       = user32.NewProc("MessageBoxW")
	procDwmSetWindowAttr = dwmapi.NewProc("DwmSetWindowAttribute")
)

const (
	gwlStyle                = -16
	wsCaption               = 0x00C00000
	wsThickFrame            = 0x00040000
	wsMinimizeBox           = 0x00020000
	wsMaximizeBox           = 0x00010000
	wsSysMenu               = 0x00080000
	swpNoOwnerZOrder        = 0x0200
	swpFrameChanged         = 0x0020
	hwndTop                 = 0
	monitorDefaultToNearest = 2
	dwmwaUseImmersiveDark   = 20
	dwmwaUseImmersiveDark19 = 19
	mbOK                    = 0x00000000
	mbIconError             = 0x00000010
)

type rect struct {
	Left   int32
	Top    int32
	Right  int32
	Bottom int32
}

type monitorInfo struct {
	CbSize    uint32
	RcMonitor rect
	RcWork    rect
	DwFlags   uint32
}

type windowState struct {
	mu           sync.Mutex
	isFullscreen bool
	savedStyle   uintptr
	savedRect    rect
}

func configFilePath() string {
	appData := os.Getenv("APPDATA")
	if appData == "" {
		home, _ := os.UserHomeDir()
		appData = filepath.Join(home, "AppData", "Roaming")
	}
	return filepath.Join(appData, "OfflineHome", "config.json")
}

func webViewDataPath() string {
	localAppData := os.Getenv("LOCALAPPDATA")
	if localAppData == "" {
		home, _ := os.UserHomeDir()
		localAppData = filepath.Join(home, "AppData", "Local")
	}
	return filepath.Join(localAppData, "OfflineHome", "WebView2")
}

func normalizeServerURL(raw string) (string, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return defaultServerURL, nil
	}
	if !strings.Contains(trimmed, "://") {
		trimmed = "http://" + trimmed
	}
	u, err := url.Parse(trimmed)
	if err != nil || u.Host == "" {
		return "", fmt.Errorf("ungültige Server-Adresse: %q", raw)
	}
	if u.Scheme != "http" && u.Scheme != "https" {
		return "", fmt.Errorf("nur http:// oder https:// werden unterstützt")
	}
	u.Path = strings.TrimRight(u.Path, "/")
	u.Fragment = ""
	return strings.TrimRight(u.String(), "/"), nil
}

func extractOrigin(rawURL string) string {
	u, err := url.Parse(rawURL)
	if err != nil || u.Scheme == "" || u.Host == "" {
		return defaultServerURL
	}
	return fmt.Sprintf("%s://%s", u.Scheme, u.Host)
}

func loadConfig() AppConfig {
	cfg := AppConfig{
		ServerURL: defaultServerURL,
		Width:     defaultWidth,
		Height:    defaultHeight,
	}
	data, err := os.ReadFile(configFilePath())
	if err != nil {
		return cfg
	}
	var loaded AppConfig
	if err := json.Unmarshal(data, &loaded); err != nil {
		return cfg
	}
	if norm, err := normalizeServerURL(loaded.ServerURL); err == nil {
		cfg.ServerURL = norm
	}
	if loaded.Width >= minWidth && loaded.Width <= 3840 {
		cfg.Width = loaded.Width
	}
	if loaded.Height >= minHeight && loaded.Height <= 2160 {
		cfg.Height = loaded.Height
	}
	return cfg
}

func saveConfig(cfg AppConfig) error {
	p := configFilePath()
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		return err
	}
	raw, err := json.MarshalIndent(cfg, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(p, raw, 0o644)
}

func enableDarkTitleBar(hwnd uintptr) {
	if hwnd == 0 {
		return
	}
	dark := int32(1)
	ret, _, _ := procDwmSetWindowAttr.Call(
		hwnd,
		uintptr(dwmwaUseImmersiveDark),
		uintptr(unsafe.Pointer(&dark)),
		uintptr(unsafe.Sizeof(dark)),
	)
	if ret != 0 {
		_, _, _ = procDwmSetWindowAttr.Call(
			hwnd,
			uintptr(dwmwaUseImmersiveDark19),
			uintptr(unsafe.Pointer(&dark)),
			uintptr(unsafe.Sizeof(dark)),
		)
	}
}

func showErrorDialog(title, msg string) {
	tPtr, _ := syscall.UTF16PtrFromString(title)
	mPtr, _ := syscall.UTF16PtrFromString(msg)
	_, _, _ = procMessageBox.Call(
		0,
		uintptr(unsafe.Pointer(mPtr)),
		uintptr(unsafe.Pointer(tPtr)),
		uintptr(mbOK|mbIconError),
	)
}

func (ws *windowState) toggleFullscreen(hwnd uintptr) bool {
	if hwnd == 0 {
		return false
	}
	ws.mu.Lock()
	defer ws.mu.Unlock()

	idx := int32(gwlStyle)
	if !ws.isFullscreen {
		style, _, _ := procGetWindowLongPtr.Call(hwnd, uintptr(idx))
		var r rect
		_, _, _ = procGetWindowRect.Call(hwnd, uintptr(unsafe.Pointer(&r)))
		ws.savedStyle = style
		ws.savedRect = r

		mon, _, _ := procMonitorFromWin.Call(hwnd, uintptr(monitorDefaultToNearest))
		var mi monitorInfo
		mi.CbSize = uint32(unsafe.Sizeof(mi))
		ok, _, _ := procGetMonitorInfo.Call(mon, uintptr(unsafe.Pointer(&mi)))
		if ok == 0 {
			return false
		}

		newStyle := style &^ uintptr(wsCaption|wsThickFrame|wsMinimizeBox|wsMaximizeBox|wsSysMenu)
		_, _, _ = procSetWindowLongPtr.Call(hwnd, uintptr(idx), newStyle)
		_, _, _ = procSetWindowPos.Call(
			hwnd,
			uintptr(hwndTop),
			uintptr(mi.RcMonitor.Left),
			uintptr(mi.RcMonitor.Top),
			uintptr(mi.RcMonitor.Right-mi.RcMonitor.Left),
			uintptr(mi.RcMonitor.Bottom-mi.RcMonitor.Top),
			uintptr(swpNoOwnerZOrder|swpFrameChanged),
		)
		ws.isFullscreen = true
		return true
	}

	_, _, _ = procSetWindowLongPtr.Call(hwnd, uintptr(idx), ws.savedStyle)
	_, _, _ = procSetWindowPos.Call(
		hwnd,
		uintptr(hwndTop),
		uintptr(ws.savedRect.Left),
		uintptr(ws.savedRect.Top),
		uintptr(ws.savedRect.Right-ws.savedRect.Left),
		uintptr(ws.savedRect.Bottom-ws.savedRect.Top),
		uintptr(swpNoOwnerZOrder|swpFrameChanged),
	)
	ws.isFullscreen = false
	return false
}

func captureWindowSize(hwnd uintptr, ws *windowState) (int, int, bool) {
	if hwnd == 0 {
		return 0, 0, false
	}
	ws.mu.Lock()
	fs := ws.isFullscreen
	ws.mu.Unlock()
	if fs {
		return 0, 0, false
	}
	iconic, _, _ := procIsIconic.Call(hwnd)
	zoomed, _, _ := procIsZoomed.Call(hwnd)
	if iconic != 0 || zoomed != 0 {
		return 0, 0, false
	}
	var r rect
	ok, _, _ := procGetWindowRect.Call(hwnd, uintptr(unsafe.Pointer(&r)))
	if ok == 0 {
		return 0, 0, false
	}
	w := int(r.Right - r.Left)
	h := int(r.Bottom - r.Top)
	if w < minWidth || h < minHeight || w > 3840 || h > 2160 {
		return 0, 0, false
	}
	return w, h, true
}

func checkServerReachable(serverURL string) (bool, string) {
	client := &http.Client{
		Timeout: 2500 * time.Millisecond,
	}
	healthURL := strings.TrimRight(serverURL, "/") + "/api/health"
	req, err := http.NewRequest(http.MethodGet, healthURL, nil)
	if err != nil {
		return false, err.Error()
	}
	resp, err := client.Do(req)
	if err != nil {
		return false, err.Error()
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 200 && resp.StatusCode < 500 {
		return true, ""
	}
	return false, fmt.Sprintf("HTTP %d", resp.StatusCode)
}

func buildSplashHTML(serverURL string) string {
	escURL := html.EscapeString(serverURL)
	return fmt.Sprintf(`<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="UTF-8">
<title>%s</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: #111318;
    color: #f1f3f8;
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    user-select: none;
  }
  .box {
    text-align: center;
    padding: 36px 40px;
    border-radius: 20px;
    background: #191d26;
    border: 1px solid rgba(255,255,255,0.08);
    box-shadow: 0 20px 60px rgba(0,0,0,0.45);
    max-width: 440px;
    width: 90%%;
  }
  .spinner {
    width: 42px;
    height: 42px;
    margin: 0 auto 20px;
    border-radius: 50%%;
    border: 3px solid rgba(99, 179, 237, 0.2);
    border-top-color: #3b82f6;
    animation: spin 0.8s linear infinite;
  }
  @keyframes spin { to { transform: rotate(360deg); } }
  h1 { font-size: 20px; font-weight: 600; margin-bottom: 8px; }
  p { font-size: 13px; color: #9aa4b8; word-break: break-all; }
</style>
</head>
<body>
  <div class="box">
    <div class="spinner"></div>
    <h1>Offline Home Control</h1>
    <p>Verbinde mit %s …</p>
  </div>
</body>
</html>`, appTitle, escURL)
}

func buildOfflineHTML(serverURL, reason string) string {
	escURL := html.EscapeString(serverURL)
	escReason := html.EscapeString(reason)
	return fmt.Sprintf(`<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="UTF-8">
<title>%s – Nicht erreichbar</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: #111318;
    color: #f1f3f8;
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    min-height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 24px;
  }
  .card {
    background: #191d26;
    border: 1px solid rgba(255,255,255,0.1);
    border-radius: 20px;
    padding: 32px;
    max-width: 500px;
    width: 100%%;
    box-shadow: 0 24px 64px rgba(0,0,0,0.5);
  }
  .badge {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 6px 12px;
    border-radius: 999px;
    background: rgba(239, 68, 68, 0.14);
    color: #fca5a5;
    font-size: 12px;
    font-weight: 600;
    margin-bottom: 16px;
  }
  h1 { font-size: 22px; font-weight: 700; margin-bottom: 10px; }
  p { font-size: 14px; line-height: 1.55; color: #b5bfd3; margin-bottom: 14px; }
  .addr {
    background: #11141c;
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 12px;
    padding: 12px 14px;
    font-family: ui-monospace, Consolas, monospace;
    font-size: 13px;
    color: #93c5fd;
    margin-bottom: 14px;
    word-break: break-all;
  }
  .detail {
    font-size: 12px;
    color: #8490a8;
    margin-bottom: 22px;
    word-break: break-word;
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
  }
  button {
    appearance: none;
    border: none;
    border-radius: 12px;
    padding: 11px 16px;
    font-size: 14px;
    font-weight: 600;
    cursor: pointer;
    transition: transform 0.1s ease, filter 0.15s ease;
  }
  button:hover { filter: brightness(1.08); }
  button:active { transform: scale(0.98); }
  .primary { background: #3b82f6; color: #fff; flex: 1 1 180px; }
  .secondary { background: #262c3a; color: #e5eaf5; flex: 1 1 180px; }
  .ghost {
    background: transparent;
    color: #9aa4b8;
    border: 1px solid rgba(255,255,255,0.12);
    width: 100%%;
    margin-top: 2px;
    font-weight: 500;
    font-size: 13px;
  }
  .hint {
    margin-top: 18px;
    font-size: 12px;
    color: #7b869c;
    text-align: center;
  }
</style>
</head>
<body data-oh-offline="1">
  <div class="card">
    <div class="badge">⚠️ Server derzeit nicht erreichbar</div>
    <h1>Keine Verbindung zu Offline Home</h1>
    <p>Der lokale Offline-Home-Server hat nicht geantwortet. Prüfe bitte, ob dein PC im Heimnetz (oder per WireGuard-VPN) verbunden ist und das Home-Assistant-Add-on läuft.</p>
    <div class="addr">%s</div>
    <div class="detail">Technischer Hinweis: %s</div>
    <div class="actions">
      <button class="primary" onclick="window.__ohDesktopRetry && window.__ohDesktopRetry()">🔄 Erneut versuchen</button>
      <button class="secondary" onclick="window.__ohShowServerModal && window.__ohShowServerModal()">⚙️ Server-Adresse ändern</button>
      <button class="ghost" onclick="window.__ohDesktopForceNavigate && window.__ohDesktopForceNavigate()">🌐 Trotzdem direkt laden</button>
    </div>
    <div class="hint">Tastenkürzel: F5 Neu laden · F9 Server-Adresse · F11 Vollbild</div>
  </div>
</body>
</html>`, appTitle, escURL, escReason)
}

func buildInitScript(initialServerURL string) string {
	urlJSON, _ := json.Marshal(initialServerURL)
	verJSON, _ := json.Marshal(appVersion)
	defJSON, _ := json.Marshal(defaultServerURL)
	return fmt.Sprintf(`(function () {
  if (window.__ohDesktopInitDone) return;
  window.__ohDesktopInitDone = true;
  window.__ohDesktopCurrentUrl = %s;

  window.OfflineHomeDesktop = {
    isNativeApp: function () { return true; },
    platform: "windows",
    getAppVersion: function () { return %s; },
    getServerUrl: function () { return window.__ohDesktopCurrentUrl || %s; },
    openServerSettings: function () {
      if (typeof window.__ohShowServerModal === "function") {
        window.__ohShowServerModal();
      }
    },
    toggleFullscreen: function () {
      if (typeof window.__ohDesktopToggleFullscreen === "function") {
        window.__ohDesktopToggleFullscreen();
      }
    }
  };

  if (typeof window.__ohDesktopGetServerUrl === "function") {
    window.__ohDesktopGetServerUrl().then(function (u) {
      if (u) window.__ohDesktopCurrentUrl = u;
    }).catch(function () {});
  }

  var ohResizeTimer = null;
  window.addEventListener("resize", function () {
    if (ohResizeTimer) clearTimeout(ohResizeTimer);
    ohResizeTimer = setTimeout(function () {
      if (typeof window.__ohDesktopSaveWindowSize === "function") {
        window.__ohDesktopSaveWindowSize().catch(function () {});
      }
    }, 600);
  });

  window.__ohShowServerModal = function () {
    var existing = document.getElementById("oh-desktop-server-modal");
    if (existing) {
      existing.remove();
    }
    var overlay = document.createElement("div");
    overlay.id = "oh-desktop-server-modal";
    overlay.style.cssText = [
      "position:fixed", "inset:0", "z-index:2147483647",
      "background:rgba(8,10,16,0.72)", "backdrop-filter:blur(6px)",
      "display:flex", "align-items:center", "justify-content:center",
      "padding:20px", "font-family:'Segoe UI',system-ui,sans-serif"
    ].join(";");

    var card = document.createElement("div");
    card.style.cssText = [
      "background:#191d26", "color:#f1f3f8",
      "border:1px solid rgba(255,255,255,0.12)", "border-radius:18px",
      "padding:24px", "width:100%%", "max-width:460px",
      "box-shadow:0 24px 64px rgba(0,0,0,0.6)"
    ].join(";");

    card.innerHTML =
      '<div style="font-size:18px;font-weight:700;margin-bottom:6px;">⚙️ Server-Adresse ändern</div>' +
      '<div style="font-size:13px;color:#9aa4b8;line-height:1.45;margin-bottom:16px;">' +
        'Lokale Adresse deines Offline-Home-Add-ons (Standard im Heimnetz: <code>' + %s + '</code>).' +
      '</div>' +
      '<label style="display:block;font-size:12px;font-weight:600;color:#c2cbdc;margin-bottom:6px;" for="oh-desktop-url-input">Server-URL</label>' +
      '<input id="oh-desktop-url-input" type="url" autocomplete="off" spellcheck="false" style="width:100%%;box-sizing:border-box;padding:11px 13px;border-radius:10px;border:1px solid rgba(255,255,255,0.16);background:#10131b;color:#fff;font-size:14px;outline:none;margin-bottom:10px;" />' +
      '<div id="oh-desktop-url-err" style="display:none;font-size:12px;color:#fca5a5;margin-bottom:10px;"></div>' +
      '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:18px;">' +
        '<button type="button" id="oh-desktop-preset-lan" style="background:#232938;color:#cbd5e1;border:1px solid rgba(255,255,255,0.1);border-radius:8px;padding:6px 10px;font-size:12px;cursor:pointer;">🏠 Heimnetz-Standard</button>' +
      '</div>' +
      '<div style="display:flex;gap:10px;justify-content:flex-end;">' +
        '<button type="button" id="oh-desktop-cancel" style="background:#262c3a;color:#e5eaf5;border:none;border-radius:10px;padding:10px 16px;font-size:13px;font-weight:600;cursor:pointer;">Abbrechen</button>' +
        '<button type="button" id="oh-desktop-save" style="background:#3b82f6;color:#ffffff;border:none;border-radius:10px;padding:10px 18px;font-size:13px;font-weight:600;cursor:pointer;">Speichern & verbinden</button>' +
      '</div>' +
      '<div style="margin-top:14px;font-size:11px;color:#7b869c;">Windows-App v' + %s + ' · F5 Neu laden · F9 Server · F11 Vollbild</div>';

    overlay.appendChild(card);
    document.body.appendChild(overlay);

    var input = document.getElementById("oh-desktop-url-input");
    var errEl = document.getElementById("oh-desktop-url-err");
    var saveBtn = document.getElementById("oh-desktop-save");
    var cancelBtn = document.getElementById("oh-desktop-cancel");
    var presetBtn = document.getElementById("oh-desktop-preset-lan");

    input.value = window.__ohDesktopCurrentUrl || %s;
    if (typeof window.__ohDesktopGetServerUrl === "function") {
      window.__ohDesktopGetServerUrl().then(function (u) {
        if (u) {
          window.__ohDesktopCurrentUrl = u;
          if (input && document.activeElement !== input) input.value = u;
        }
      }).catch(function () {});
    }
    setTimeout(function () { input.focus(); input.select(); }, 30);

    function closeModal() {
      if (overlay && overlay.parentNode) overlay.parentNode.removeChild(overlay);
    }

    function submit() {
      errEl.style.display = "none";
      var val = (input.value || "").trim();
      if (!val) {
        errEl.textContent = "Bitte eine gültige Server-URL eingeben.";
        errEl.style.display = "block";
        return;
      }
      saveBtn.disabled = true;
      saveBtn.textContent = "Verbinde …";
      if (typeof window.__ohDesktopSaveServer === "function") {
        window.__ohDesktopSaveServer(val).then(function (res) {
          if (res && res.ok) {
            window.__ohDesktopCurrentUrl = res.url || val;
            closeModal();
          } else {
            errEl.textContent = (res && res.error) ? res.error : "Server-Adresse konnte nicht gespeichert werden.";
            errEl.style.display = "block";
            saveBtn.disabled = false;
            saveBtn.textContent = "Speichern & verbinden";
          }
        }).catch(function (e) {
          errEl.textContent = String(e || "Fehler beim Speichern.");
          errEl.style.display = "block";
          saveBtn.disabled = false;
          saveBtn.textContent = "Speichern & verbinden";
        });
      }
    }

    presetBtn.addEventListener("click", function () {
      input.value = %s;
      input.focus();
    });
    cancelBtn.addEventListener("click", closeModal);
    saveBtn.addEventListener("click", submit);
    overlay.addEventListener("click", function (ev) {
      if (ev.target === overlay) closeModal();
    });
    input.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") {
        ev.preventDefault();
        submit();
      } else if (ev.key === "Escape") {
        ev.preventDefault();
        closeModal();
      }
    });
  };

  window.addEventListener("keydown", function (ev) {
    if (ev.key === "F5") {
      ev.preventDefault();
      if (document.body && document.body.getAttribute("data-oh-offline") === "1" && typeof window.__ohDesktopRetry === "function") {
        window.__ohDesktopRetry();
      } else {
        location.reload();
      }
    } else if (ev.key === "F9" || ((ev.ctrlKey || ev.metaKey) && ev.key === ",")) {
      var isOfflinePage = document.body && document.body.getAttribute("data-oh-offline") === "1";
      var isFamilyLocked = document.body && document.body.classList.contains("family-mode");
      if (isOfflinePage || !isFamilyLocked) {
        ev.preventDefault();
        window.__ohShowServerModal();
      }
    } else if (ev.key === "F11") {
      ev.preventDefault();
      if (typeof window.__ohDesktopToggleFullscreen === "function") {
        window.__ohDesktopToggleFullscreen();
      }
    } else if (ev.key === "Escape") {
      var modal = document.getElementById("oh-desktop-server-modal");
      if (modal) {
        ev.preventDefault();
        modal.remove();
      }
    }
  });
})();`, urlJSON, verJSON, defJSON, defJSON, verJSON, defJSON, defJSON)
}

func main() {
	cfg := loadConfig()
	var cfgMu sync.Mutex

	// Allow microphone / Web Speech on local HTTP LAN origin inside WebView2.
	origin := extractOrigin(cfg.ServerURL)
	if strings.HasPrefix(origin, "http://") {
		extraFlag := "--unsafely-treat-insecure-origin-as-secure=" + origin
		existing := strings.TrimSpace(os.Getenv("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"))
		if existing == "" {
			_ = os.Setenv("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", extraFlag)
		} else if !strings.Contains(existing, extraFlag) {
			_ = os.Setenv("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", existing+" "+extraFlag)
		}
	}

	dataDir := webViewDataPath()
	_ = os.MkdirAll(dataDir, 0o755)

	w := webview2.NewWithOptions(webview2.WebViewOptions{
		Debug:     false,
		AutoFocus: true,
		DataPath:  dataDir,
		WindowOptions: webview2.WindowOptions{
			Title:  appTitle,
			Width:  uint(cfg.Width),
			Height: uint(cfg.Height),
			IconId: 2, // Verified RT_GROUP_ICON ID in rsrc_windows_amd64.syso
			Center: true,
		},
	})
	if w == nil {
		showErrorDialog(
			appTitle,
			"Microsoft Edge WebView2 Runtime wurde auf diesem PC nicht gefunden.\n\n"+
				"Bitte installiere die kostenlose WebView2 Runtime von Microsoft:\n"+
				"https://go.microsoft.com/fwlink/p/?LinkId=2124703",
		)
		os.Exit(1)
	}

	hwnd := uintptr(w.Window())
	enableDarkTitleBar(hwnd)
	ws := &windowState{}

	w.Init(buildInitScript(cfg.ServerURL))

	probeAndOpen := func(targetURL string) {
		go func(u string) {
			ok, reason := checkServerReachable(u)
			w.Dispatch(func() {
				if ok {
					w.Navigate(u)
				} else {
					w.SetHtml(buildOfflineHTML(u, reason))
				}
			})
		}(targetURL)
	}

	connectToServer := func(targetURL string) {
		w.Dispatch(func() {
			w.SetHtml(buildSplashHTML(targetURL))
		})
		probeAndOpen(targetURL)
	}

	_ = w.Bind("__ohDesktopGetServerUrl", func() string {
		cfgMu.Lock()
		defer cfgMu.Unlock()
		return cfg.ServerURL
	})

	_ = w.Bind("__ohDesktopSaveServer", func(rawURL string) map[string]any {
		norm, err := normalizeServerURL(rawURL)
		if err != nil {
			return map[string]any{"ok": false, "error": err.Error()}
		}
		cfgMu.Lock()
		cfg.ServerURL = norm
		err = saveConfig(cfg)
		cfgMu.Unlock()
		if err != nil {
			return map[string]any{"ok": false, "error": "Konfiguration konnte nicht gespeichert werden: " + err.Error()}
		}
		connectToServer(norm)
		return map[string]any{"ok": true, "url": norm}
	})

	_ = w.Bind("__ohDesktopRetry", func() {
		cfgMu.Lock()
		u := cfg.ServerURL
		cfgMu.Unlock()
		connectToServer(u)
	})

	_ = w.Bind("__ohDesktopForceNavigate", func() {
		cfgMu.Lock()
		u := cfg.ServerURL
		cfgMu.Unlock()
		w.Dispatch(func() {
			w.Navigate(u)
		})
	})

	_ = w.Bind("__ohDesktopToggleFullscreen", func() bool {
		return ws.toggleFullscreen(hwnd)
	})

	_ = w.Bind("__ohDesktopSaveWindowSize", func() {
		if width, height, ok := captureWindowSize(hwnd, ws); ok {
			cfgMu.Lock()
			if cfg.Width != width || cfg.Height != height {
				cfg.Width = width
				cfg.Height = height
				_ = saveConfig(cfg)
			}
			cfgMu.Unlock()
		}
	})

	// Show splash synchronously before Run(), then probe & navigate asynchronously
	w.SetHtml(buildSplashHTML(cfg.ServerURL))
	probeAndOpen(cfg.ServerURL)

	w.Run()
	w.Destroy()
}
