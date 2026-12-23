#!/usr/bin/env python3
"""
Gerçek Chromium (Headless Chrome) üzerinde alttan açılan seçim paneli (bottom sheet) E2E testi.

Doğrulanan senaryolar:
1. Buton sol kenardayken (350x420) panelin ekranın altına yapışık, ortalı ve kesilmeden açılması.
2. JWPlayer / Plyr kontrol ikonları videodan SONRA (asenkron) ve CSS `order` ile eklendiğinde
   `▶ mpv` butonunun otomatik olarak sağdaki ayar/tam ekran ikonlarının yanına geçmesi.
3. Çok basık 16:9 mobil iframe (320x180) + `overflow: hidden` + `transform: translateY(0)` altında
   Top Layer (`popover="manual"`) sayesinde panelin kesilmemesi ve listenin sonuna kaydırılabilmesi.
4. Sayfanın en üstündeki mobil oynatıcıda (390x780) panelin oynatıcının değil ekranın altından açılması.
5. Geniş masaüstü ekranında (1280x720) panelin dar ve ortalı kalması.
6. Karartmaya tıklama (oynatıcıya ulaşmadan), ✕, Escape ve aşağı sürükleme ile kapanma.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
CONTENT_JS_PATH = ROOT_DIR / "extension" / "content.js"


def find_chrome_binary() -> str | None:
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("google-chrome") or "",
        shutil.which("chromium") or "",
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def build_test_html(content_js_code: str) -> str:
    # Chrome uzantı API'sini Android mobil senaryosuyla taklit et (4 öğe + VLC, Open with ve Share üretir)
    mock_chrome = """
    window.localData = {};
    window.chrome = {
      storage: {
        local: {
          get: async () => ({ ...window.localData }),
          set: async (obj) => { Object.assign(window.localData, obj); }
        }
      },
      runtime: {
        onMessage: { addListener: () => {} },
        sendMessage: async (msg) => {
          if (msg && msg.type === "GET_VIDEO_RESOLUTIONS" && window.mockDelayMs) {
            await new Promise((r) => setTimeout(r, window.mockDelayMs));
          }
          if (msg && msg.type === "GET_QUEUE_STATUS") return { ok: true, active: Boolean(window.mockQueue) };
          if (msg && msg.type === "OPEN_FROM_VIDEO_OVERLAY") {
            window.lastOpen = msg;
            return { ok: true, queued: msg.enqueue, startPosition: msg.startPosition };
          }
          if (msg && msg.type === "GET_VIDEO_RESOLUTIONS" && window.mockDesktop) {
            return {
              ok: true, isAndroid: false, mode: "direct", heights: [2160, 1440, 1080, 720, 480, 360],
              streamUrls: { best: "https://cdn.example.com/v.mp4" }
            };
          }
          if (msg && msg.type === "GET_VIDEO_RESOLUTIONS") {
            return {
              ok: true,
              mode: "hls_master",
              heights: [1080, 720, 480],
              isAndroid: true,
              androidIntents: {
                best: "intent://cdn.example.com/master.m3u8#Intent;scheme=https;package=is.xyz.mpv;type=video/*;end",
                "1080": "intent://cdn.example.com/1080.m3u8#Intent;scheme=https;package=is.xyz.mpv;type=video/*;end",
                "720": "intent://cdn.example.com/720.m3u8#Intent;scheme=https;package=is.xyz.mpv;type=video/*;end",
                "480": "intent://cdn.example.com/480.m3u8#Intent;scheme=https;package=is.xyz.mpv;type=video/*;end"
              },
              streamUrls: {
                best: "https://cdn.example.com/master.m3u8"
              },
              altIntents: {
                vlc: "intent://cdn.example.com/master.m3u8#Intent;scheme=https;package=org.videolan.vlc;type=video/*;end",
                chooser: "intent://cdn.example.com/master.m3u8#Intent;scheme=https;type=video/*;end"
              }
            };
          }
          return { ok: true };
        }
      }
    };
    """

    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <style>
    html, body {{
      margin: 0;
      padding: 0;
      background: #111;
      color: #fff;
      font-family: sans-serif;
    }}
    .player-shell {{
      position: relative;
      width: 100%;
      height: var(--player-h, 100vh);
      overflow: hidden;
      background: #000;
    }}
    video {{
      width: 100%;
      height: 100%;
      display: block;
      object-fit: cover;
    }}
    .control-bar {{
      position: absolute;
      left: 0;
      right: 0;
      bottom: 0;
      height: 40px;
      display: flex;
      align-items: center;
      padding: 0 6px;
      box-sizing: border-box;
      background: rgba(0, 0, 0, 0.7);
      overflow: hidden;
      transform: translateY(0);
      backdrop-filter: blur(4px);
    }}
    .spacer {{
      flex: 1 1 auto;
    }}
    .icon-btn {{
      width: 28px;
      height: 28px;
      flex-shrink: 0;
    }}
  </style>
</head>
<body>
  <div id="mount"></div>
  <script>{mock_chrome}</script>
  <script>{content_js_code}</script>
  <script>
    async function waitFrames(n = 3) {{
      for (let i = 0; i < n; i++) {{
        await new Promise((r) => requestAnimationFrame(r));
      }}
    }}

    window.runScenario = async function(kind) {{
      const mount = document.getElementById("mount");
      mount.innerHTML = "";
      document.documentElement.style.removeProperty("--player-h");

      if (kind === "left_edge_button") {{
        // Özel bir kontrol barında buton en solda (x ≈ 6px) olsa bile menü soldan kesilmemeli!
        mount.innerHTML = `
          <div class="player-shell jwplayer">
            <video src="https://cdn.example.com/v.mp4"></video>
            <div class="control-bar jw-button-container">
              <div class="spacer" style="order: 10"></div>
            </div>
          </div>
        `;
        await waitFrames(4);
        const host = document.querySelector("[data-mpv-control-host]");
        // Zorla en sola sabitle (kullanıcının ekran görüntüsündeki senaryoyu birebir simüle et)
        host.style.order = "-1";
        await waitFrames(2);
      }} else if (kind === "async_jwplayer_order") {{
        // Önce <video> ve boş .jw-button-container oluşur, 40ms sonra sağ/sol ikonlar CSS order ile eklenir
        mount.innerHTML = `
          <div class="player-shell jwplayer">
            <video src="https://cdn.example.com/v.mp4"></video>
            <div class="control-bar jw-button-container"></div>
          </div>
        `;
        await waitFrames(3);
        const bar = mount.querySelector(".jw-button-container");
        bar.insertAdjacentHTML("beforeend", `
          <div class="icon-btn jw-icon-volume" style="order: 3"></div>
          <div class="spacer jw-spacer" style="order: 6"></div>
          <div class="icon-btn jw-icon-settings" style="order: 9"></div>
          <div class="icon-btn jw-icon-pip" style="order: 10"></div>
          <div class="icon-btn jw-icon-fullscreen" style="order: 12"></div>
        `);
        await waitFrames(4);
      }} else if (kind === "cramped_16_9_iframe") {{
        mount.innerHTML = `
          <div class="player-shell video-js">
            <video src="https://cdn.example.com/v.mp4"></video>
            <div class="control-bar vjs-control-bar">
              <div class="spacer"></div>
              <div class="icon-btn vjs-fullscreen-control"></div>
            </div>
          </div>
        `;
        await waitFrames(4);
      }} else if (kind === "top_of_page_youtube") {{
        document.documentElement.style.setProperty("--player-h", "205px");
        mount.innerHTML = `
          <div class="player-shell html5-video-player">
            <video src="https://cdn.example.com/v.mp4"></video>
            <div class="control-bar ytp-right-controls" style="justify-content: flex-end;">
              <div class="icon-btn"></div>
            </div>
          </div>
          <div style="height: 600px; padding: 16px;">Page content below video</div>
        `;
        await waitFrames(4);
      }}

      const host = document.querySelector("[data-mpv-control-host]");
      const shadow = host.shadowRoot;
      const trigger = shadow.querySelector(".mpv-trigger");
      const menu = shadow.querySelector(".mpv-menu");

      window.playerClicks = 0;
      mount.firstElementChild.addEventListener("click", () => {{ window.playerClicks++; }});

      await window.openSheet();

      const triggerRect = trigger.getBoundingClientRect();
      const menuRect = menu.getBoundingClientRect();
      const items = [...shadow.querySelectorAll(".mpv-item")];
      const list = shadow.querySelector(".mpv-menu-items");
      const firstItemRect = items[0].getBoundingClientRect();

      // Görsel kesilme (overflow: hidden clipping) testi:
      // Panel gerçekten Top Layer'daysa, sol ve sağ kenarına yakın noktalarda elementFromPoint host'u görür!
      const probeLeftX = Math.round(menuRect.left + 20);
      const probeRightX = Math.round(menuRect.right - 20);
      const probeY = Math.round(firstItemRect.top + firstItemRect.height / 2);

      const outerHitLeft = document.elementFromPoint(probeLeftX, probeY);
      const outerHitRight = document.elementFromPoint(probeRightX, probeY);
      const shadowHitLeft = shadow.elementFromPoint(probeLeftX, probeY);
      const shadowHitRight = shadow.elementFromPoint(probeRightX, probeY);

      // Son öğeye kaydırarak ulaşılabiliyor mu?
      list.scrollTop = list.scrollHeight;
      const lastRect = items[items.length - 1].getBoundingClientRect();
      const lastHit = shadow.elementFromPoint(lastRect.left + 20, lastRect.top + lastRect.height / 2);
      const lastItemReachable =
        lastRect.bottom <= window.innerHeight && items[items.length - 1].contains(lastHit);
      list.scrollTop = 0;

      return {{
        vw: window.innerWidth,
        vh: window.innerHeight,
        triggerLeft: triggerRect.left,
        menuLeft: menuRect.left,
        menuRight: menuRect.right,
        menuTop: menuRect.top,
        menuBottom: menuRect.bottom,
        menuWidth: menuRect.width,
        menuHeight: menuRect.height,
        minItemHeight: Math.min(...items.map((i) => i.getBoundingClientRect().height)),
        itemCount: items.length,
        lastItemReachable,
        outerHitLeftIsHost: outerHitLeft === host,
        outerHitRightIsHost: outerHitRight === host,
        shadowHitLeftInsideMenu: Boolean(shadowHitLeft && menu.contains(shadowHitLeft)),
        shadowHitRightInsideMenu: Boolean(shadowHitRight && menu.contains(shadowHitRight)),
      }};
    }};

    window.sheetParts = function() {{
      const shadow = document.querySelector("[data-mpv-control-host]").shadowRoot;
      return {{
        shadow,
        menu: shadow.querySelector(".mpv-menu"),
        scrim: shadow.querySelector(".mpv-scrim"),
      }};
    }};

    window.openSheet = async function() {{
      const {{ shadow, menu, scrim }} = window.sheetParts();
      shadow.querySelector(".mpv-trigger").click();
      for (let i = 0; i < 100 && !(menu.classList.contains("open") && !menu.hasAttribute("aria-busy")); i++) {{
        await new Promise((r) => setTimeout(r, 20));
      }}
      await Promise.all([scrim, menu].flatMap((el) => el.getAnimations()).map((a) => a.finished));
      await waitFrames(2);
      const r = menu.getBoundingClientRect();
      const c = shadow.querySelector(".mpv-sheet-close").getBoundingClientRect();
      return {{ top: r.top, left: r.left, closeX: c.left + c.width / 2, closeY: c.top + c.height / 2 }};
    }};

    window.sheetItems = () => [...window.sheetParts().shadow.querySelectorAll(".mpv-item")];
    window.itemTexts = () => window.sheetItems().map((i) => i.textContent.trim());
    window.toastText = () => window.sheetParts().shadow.querySelector(".mpv-toast").textContent;
    window.setPlayback = function(currentTime, duration) {{
      const v = document.querySelector("video");
      Object.defineProperty(v, "currentTime", {{ configurable: true, get: () => currentTime }});
      Object.defineProperty(v, "duration", {{ configurable: true, get: () => duration }});
    }};
    window.pick = async function(text) {{
      await window.openSheet();
      window.lastOpen = null;
      window.sheetItems().find((i) => i.textContent.includes(text)).click();
      await new Promise((r) => setTimeout(r, 30));
      return {{ open: window.lastOpen, toast: window.toastText() }};
    }};

    window.sheetState = function() {{
      const {{ menu, scrim }} = window.sheetParts();
      return {{
        open: menu.classList.contains("open"),
        shown: scrim.matches(":popover-open"),
        playerClicks: window.playerClicks
      }};
    }};
  </script>
</body>
</html>
"""


class MiniCDP:
    """Basit WebSocket/CDP istemcisi (harici Python paketi gerektirmez)."""

    def __init__(self, ws_url: str):
        import hashlib
        from urllib.parse import urlparse

        parsed = urlparse(ws_url)
        self.sock = socket.create_connection((parsed.hostname, parsed.port), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {parsed.path} HTTP/1.1\r\n"
            f"Host: {parsed.hostname}:{parsed.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(handshake.encode("ascii"))
        resp = b""
        while b"\r\n\r\n" not in resp:
            resp += self.sock.recv(4096)
        expected = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        ).decode()
        assert expected in resp.decode("latin1"), f"WebSocket handshake failed: {resp!r}"
        self.next_id = 1

    def _send_frame(self, payload: bytes) -> None:
        mask = os.urandom(4)
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(length.to_bytes(2, "big"))
        else:
            header.append(0x80 | 127)
            header.extend(length.to_bytes(8, "big"))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("WebSocket closed")
            buf.extend(chunk)
        return bytes(buf)

    def _recv_frame(self) -> str:
        while True:
            b1, b2 = self._recv_exact(2)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = int.from_bytes(self._recv_exact(2), "big")
            elif length == 127:
                length = int.from_bytes(self._recv_exact(8), "big")
            mask = self._recv_exact(4) if masked else b""
            data = self._recv_exact(length)
            if masked:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 0x8:
                raise ConnectionError("WebSocket closed by peer")
            if opcode == 0x9:
                # Ping -> Pong
                pong = bytearray([0x8A, 0x80]) + os.urandom(4)
                self.sock.sendall(bytes(pong))
                continue
            if opcode == 0x1:
                return data.decode("utf-8")

    def call(self, method: str, params: dict | None = None) -> dict:
        msg_id = self.next_id
        self.next_id += 1
        self._send_frame(json.dumps({"id": msg_id, "method": method, "params": params or {}}).encode("utf-8"))
        while True:
            msg = json.loads(self._recv_frame())
            if msg.get("id") == msg_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP error on {method}: {msg['error']}")
                return msg.get("result", {})

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


def assert_sheet_docked(label: str, r: dict, item_count: int = 7) -> None:
    assert abs(r["menuBottom"] - r["vh"]) <= 1, f"[{label}] Sheet not docked to the bottom edge: {r}"
    assert r["menuTop"] >= 0, f"[{label}] Sheet clipped on TOP! {r}"
    assert r["menuLeft"] >= 0 and r["menuRight"] <= r["vw"], f"[{label}] Sheet overflows sideways! {r}"
    assert abs((r["menuLeft"] + r["menuRight"]) / 2 - r["vw"] / 2) <= 1, f"[{label}] Sheet not centred: {r}"
    assert abs(r["menuWidth"] - min(r["vw"], 480)) <= 1, f"[{label}] Unexpected sheet width: {r}"
    assert r["minItemHeight"] >= (40 if r["vh"] <= 360 else 48), f"[{label}] Touch targets too small: {r}"
    assert r["itemCount"] == item_count and r["lastItemReachable"], f"[{label}] Last option cannot be reached: {r}"
    assert r["outerHitLeftIsHost"] and r["shadowHitLeftInsideMenu"], (
        f"[{label}] Left side of sheet visually clipped by ancestor overflow! {r}"
    )
    assert r["outerHitRightIsHost"] and r["shadowHitRightInsideMenu"], (
        f"[{label}] Right side of sheet visually clipped by ancestor overflow! {r}"
    )
    print(
        f"  [PASS] {label}: sheet=[{r['menuLeft']:.0f}..{r['menuRight']:.0f} x "
        f"{r['menuTop']:.0f}..{r['menuBottom']:.0f}] inside {r['vw']}x{r['vh']}"
    )


def main() -> None:
    print("=== Running Bottom Sheet Layout & Dismissal UI Tests (Headless Chrome) ===")
    chrome_bin = find_chrome_binary()
    if not chrome_bin:
        print("  [SKIP] Google Chrome / Chromium not found; skipping headless UI geometry test.")
        return

    content_js = CONTENT_JS_PATH.read_text(encoding="utf-8")
    port = pick_free_port()

    with tempfile.TemporaryDirectory(prefix="mpv_ui_test_", ignore_cleanup_errors=True) as tmp_dir:
        html_file = Path(tmp_dir) / "test.html"
        html_file.write_text(build_test_html(content_js), encoding="utf-8")
        profile_dir = Path(tmp_dir) / "profile"

        proc = subprocess.Popen(
            [
                chrome_bin,
                "--headless=new",
                f"--remote-debugging-port={port}",
                f"--user-data-dir={profile_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-gpu",
                html_file.as_uri(),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        cdp: MiniCDP | None = None
        try:
            targets = None
            for _ in range(40):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                        page_targets = [t for t in data if t.get("type") == "page"]
                        if page_targets:
                            targets = page_targets
                            break
                except Exception:
                    time.sleep(0.1)

            assert targets, "Failed to connect to Headless Chrome DevTools target"
            cdp = MiniCDP(targets[0]["webSocketDebuggerUrl"])
            cdp.call("Page.enable")
            cdp.call("Runtime.enable")

            # Sayfanın yüklenmesini bekle
            for _ in range(30):
                ready = cdp.call(
                    "Runtime.evaluate",
                    {"expression": "typeof window.runScenario === 'function'", "returnByValue": True},
                )
                if ready.get("result", {}).get("value") is True:
                    break
                time.sleep(0.1)

            shot_dir = os.environ.get("STM_SCREENSHOT_DIR")  # Görsel kontrol için isteğe bağlı ekran görüntüsü

            def evaluate(expression: str):
                res = cdp.call(
                    "Runtime.evaluate",
                    {"expression": expression, "awaitPromise": True, "returnByValue": True},
                )
                assert "exceptionDetails" not in res, res["exceptionDetails"]
                return res["result"].get("value")

            def mouse(kind: str, x: float, y: float) -> None:
                held = kind != "mouseReleased"
                cdp.call(
                    "Input.dispatchMouseEvent",
                    {"type": kind, "x": x, "y": y, "button": "left", "buttons": int(held), "clickCount": 1},
                )

            def run_case(width: int, height: int, scenario: str) -> dict:
                cdp.call(
                    "Emulation.setDeviceMetricsOverride",
                    {"width": width, "height": height, "deviceScaleFactor": 2, "mobile": True},
                )
                result = evaluate(f"window.runScenario({json.dumps(scenario)})")
                if shot_dir:
                    png = cdp.call("Page.captureScreenshot", {"format": "png"})["data"]
                    Path(shot_dir, f"{scenario}-{width}x{height}.png").write_bytes(base64.b64decode(png))
                return result

            r1 = run_case(350, 420, "left_edge_button")
            assert_sheet_docked("Scenario 1 (Button forced to far-left on 350x420 mobile iframe)", r1)

            # Asenkron JWPlayer kontrol barı + CSS flex `order` -> buton sağ tarafa yerleşmeli
            r2 = run_case(350, 420, "async_jwplayer_order")
            assert r2["triggerLeft"] > 175, f"Expected trigger to move to right half of JWPlayer bar, got: {r2}"
            assert_sheet_docked("Scenario 2 (Async JWPlayer flex order -> right-side button)", r2)

            r3 = run_case(320, 180, "cramped_16_9_iframe")
            assert_sheet_docked("Scenario 3 (Cramped 320x180 iframe with overflow:hidden + transform)", r3)

            r4 = run_case(390, 780, "top_of_page_youtube")
            assert_sheet_docked("Scenario 4 (Top-of-page mobile video, sheet docked to the screen)", r4)

            evaluate("window.mockDesktop = true; window.mockQueue = true")
            r5 = run_case(1280, 720, "cramped_16_9_iframe")
            assert_sheet_docked("Scenario 5 (Wide desktop viewport, all resolutions, queue and copy)", r5, 9)
            evaluate("window.mockDesktop = false; window.mockQueue = false")

            # Kapatma yolları: gerçek fare / klavye olaylarıyla
            closed = {"open": False, "shown": False, "playerClicks": 0}
            run_case(390, 780, "top_of_page_youtube")

            mouse("mousePressed", 195, 100)  # karartmanın arkasında oynatıcı var
            mouse("mouseReleased", 195, 100)
            state = evaluate("window.sheetState()")
            assert state == closed, f"Scrim tap must close the sheet without reaching the player: {state}"

            pos = evaluate("window.openSheet()")
            mouse("mousePressed", pos["closeX"], pos["closeY"])
            mouse("mouseReleased", pos["closeX"], pos["closeY"])
            state = evaluate("window.sheetState()")
            assert state == closed, f"Close button must close the sheet: {state}"

            evaluate("window.openSheet()")
            for kind in ("keyDown", "keyUp"):
                cdp.call("Input.dispatchKeyEvent", {"type": kind, "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
            state = evaluate("window.sheetState()")
            assert state == closed, f"Escape must close the sheet: {state}"

            pos = evaluate("window.openSheet()")
            x, y = pos["left"] + 60, pos["top"] + 20
            mouse("mousePressed", x, y)
            mouse("mouseMoved", x, y + 10)
            time.sleep(0.3)  # yavaş ve kısa sürükleme: panel yerine dönmeli
            mouse("mouseReleased", x, y + 10)
            state = evaluate("window.sheetState()")
            assert state["open"], f"A short drag must not close the sheet: {state}"
            snapped_top = evaluate("window.sheetParts().menu.getBoundingClientRect().top")
            assert abs(snapped_top - pos["top"]) <= 1, f"Sheet did not snap back: {snapped_top} vs {pos}"

            mouse("mousePressed", x, y)
            mouse("mouseMoved", x, y + 60)
            mouse("mouseMoved", x, y + 140)
            mouse("mouseReleased", x, y + 140)
            state = evaluate("window.sheetState()")
            assert state == closed, f"Dragging the header down must close the sheet: {state}"
            print("  [PASS] Sheet closes via scrim tap, close button, Escape and drag-down; clicks never reach the player")

            # Panel, video aranırken hemen açılır; arama sürerken kapatılırsa geri açılmaz
            evaluate("window.mockDelayMs = 400")
            loading = evaluate(
                """(async () => {
                  const { shadow, menu } = window.sheetParts();
                  shadow.querySelector(".mpv-trigger").click();
                  await waitFrames(2);
                  const early = { open: menu.classList.contains("open"), busy: menu.hasAttribute("aria-busy"),
                                  items: window.sheetItems().length, text: menu.textContent.includes("Looking for the video") };
                  shadow.querySelector(".mpv-sheet-close").click();
                  await new Promise((r) => setTimeout(r, 700));
                  return { early, later: menu.classList.contains("open") };
                })()"""
            )
            assert loading == {"early": {"open": True, "busy": True, "items": 0, "text": True}, "later": False}, loading
            evaluate("window.mockDelayMs = 0")
            print("  [PASS] Sheet opens instantly with a loading state; closing it during the search keeps it closed")

            # Android: intent'e konum eklenir (int, ms); seçilen kalite sonraki açılışta öne çıkar
            evaluate("window.localData = {}; window.setPlayback(754.8, 1440)")
            android = evaluate(
                """(async () => {
                  const block = (ev) => ev.preventDefault();
                  document.addEventListener("click", block, true);
                  await window.openSheet();
                  const links = window.sheetItems();
                  const l720 = links.find((i) => i.textContent.includes("720p"));
                  const vlc = links.find((i) => i.textContent.includes("VLC"));
                  l720.click(); vlc.click();
                  const hrefs = [l720.getAttribute("href"), vlc.getAttribute("href")];
                  await new Promise((r) => setTimeout(r, 120));
                  await window.openSheet();
                  document.removeEventListener("click", block, true);
                  return { hrefs, items: window.itemTexts(), stored: window.localData.lastResolution };
                })()"""
            )
            assert all(h.endswith(";type=video/*;i.position=754000;end") for h in android["hrefs"]), android
            assert android["stored"] == "720" and android["items"][:2] == ["Open in mpv · 720pLAST USED", "Open in mpvBEST"], android
            evaluate("window.sheetParts().shadow.querySelector('.mpv-sheet-close').click()")

            # Masaüstü: konum, son seçim, sıra
            evaluate("window.mockDesktop = true; window.mockQueue = true; window.localData = { lastResolution: 'best' }")
            r = evaluate("window.pick('1080p')")
            assert r["open"]["preferredResolution"] == "1080" and r["open"]["startPosition"] == 754, r
            assert r["toast"] == "Opening in mpv (1080p) from 12:34", r
            r = evaluate("window.pick('Add to mpv queue')")
            assert r["open"]["enqueue"] is True and r["open"]["startPosition"] == 0, r
            assert r["open"]["preferredResolution"] == "1080" and r["toast"] == "Added to the mpv queue", r
            assert evaluate("window.itemTexts().slice(0, 2)") == ["1080pLAST USED", "Auto (Best Quality)BEST"]
            for label, now, length in (("start", 6, 1440), ("end", 1430, 1440), ("live", 900, None)):
                evaluate(f"window.setPlayback({now}, {length if length else 'Infinity'})")
                assert evaluate("window.pick('Auto')")["open"]["startPosition"] == 0, label
            evaluate(
                """document.querySelector("video").dispatchEvent(new Event("emptied"));
                for (const d of [1000, 1006, 1012, 1018]) {
                  window.setPlayback(900, d); document.querySelector("video").dispatchEvent(new Event("durationchange"));
                }"""
            )
            assert evaluate("window.pick('Auto')")["open"]["startPosition"] == 0, "live stream with a growing duration"
            print("  [PASS] Resume position, last used quality and mpv queue; live streams and the first seconds start normally")

            # Link kopyalama: Clipboard API'si kapalıyken (http sayfa / gömme iframe) yedek yöntem
            evaluate(
                """Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
                document.addEventListener("copy", (ev) => {
                  window.copied = window.sheetParts().shadow.activeElement?.value;
                });"""
            )
            pos = evaluate(
                """(async () => { await window.openSheet();
                  const el = window.sheetItems().find((i) => i.textContent.includes("Copy video link"));
                  el.scrollIntoView(); const r = el.getBoundingClientRect(); return { x: r.left + 40, y: r.top + 20 }; })()"""
            )
            mouse("mousePressed", pos["x"], pos["y"])
            mouse("mouseReleased", pos["x"], pos["y"])
            time.sleep(0.1)
            copied = evaluate("({ text: window.copied, toast: window.toastText() })")
            assert copied == {"text": "https://cdn.example.com/v.mp4", "toast": "Video link copied"}, copied
            print("  [PASS] Copy video link works where the Clipboard API is unavailable")

            print("All bottom sheet layout & dismissal scenarios passed!\n")
        finally:
            if cdp:
                cdp.close()
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
