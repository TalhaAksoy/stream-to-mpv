/**
 * Güncelleme sonrası sayfası (yalnızca masaüstü): native host eskiyse 'make' adımını anlatır ve kurulumu
 * kendisi fark eder. background.js, eklenti güncellendiğinde host gerçekten eskiyse bu sayfayı açar.
 */

const CHECK_INTERVAL_MS = 4000;
const statusEl = document.getElementById("status");

async function isHostUpToDate() {
  try {
    const res = await chrome.runtime.sendMessage({ type: "CHECK_HOST_STATUS" });
    return Boolean(res?.hostInstalled) && !res.hostUpdateAvailable;
  } catch {
    return false;
  }
}

async function checkUntilUpdated() {
  // Her denetim kısa bir python süreci başlatır; sekme arka plandayken beklenir
  if (!document.hidden && (await isHostUpToDate())) {
    statusEl.textContent = "✓ All set! You can close this tab.";
    statusEl.className = "status done";
    document.querySelector("h1").textContent = "Stream to mpv is up to date.";
    document.title = "All set — Stream to mpv";
    document.getElementById("steps").hidden = true;
    document.getElementById("noFolder").hidden = true;
    return;
  }
  setTimeout(checkUntilUpdated, CHECK_INTERVAL_MS);
}

for (const button of document.querySelectorAll("[data-copy]")) {
  button.addEventListener("click", async () => {
    const code = document.getElementById(button.dataset.copy);
    try {
      await navigator.clipboard.writeText(code.textContent);
      button.textContent = "Copied";
    } catch {
      getSelection().selectAllChildren(code);
      button.textContent = "Press Ctrl/Cmd+C";
    }
    setTimeout(() => (button.textContent = "Copy"), 2000);
  });
}

checkUntilUpdated();
