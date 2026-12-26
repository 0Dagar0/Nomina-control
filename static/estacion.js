/* Estación fija: QR rotativo cada 15 s y respaldo por cédula + PIN. */
(function () {
  "use strict";
  const $ = sel => document.querySelector(sel);
  let secondsLeft = 0;
  let nextFetch = null;
  const WINDOW_SECONDS = 15;

  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function showBox(el, text, kind) {
    el.textContent = text;
    el.className = "estacion-msg " + (kind || "info");
    el.classList.remove("hidden");
  }
  function hideBox(el) {
    el.textContent = "";
    el.className = "estacion-msg hidden";
  }

  function updateCountdown() {
    const pct = Math.max(0, Math.min(100, (secondsLeft / WINDOW_SECONDS) * 100));
    const bar = $("#qrBar");
    if (bar) bar.style.width = pct + "%";
    const label = $("#qrCountdown");
    if (label) {
      label.textContent = secondsLeft > 0
        ? `El QR cambia en ${secondsLeft} s. El servidor acepta este y el anterior (máximo 30 s).`
        : "Actualizando QR…";
    }
  }

  async function loadQr() {
    try {
      const res = await fetch("/api/kiosk/qr", { credentials: "same-origin" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const message = res.status === 401
          ? "Inicia sesión en el panel y vuelve a abrir esta estación."
          : (data.error || "No se pudo cargar el QR.");
        showBox($("#qrMsg"), message, "error");
        clearTimeout(nextFetch);
        nextFetch = setTimeout(loadQr, 5000);
        return;
      }
      $("#qrBox").innerHTML = data.svg;
      $("#manualCode").textContent = data.manual_code;
      secondsLeft = Number(data.seconds_left || 0);
      updateCountdown();
      hideBox($("#qrMsg"));
      clearTimeout(nextFetch);
      nextFetch = setTimeout(loadQr, Math.max(500, (secondsLeft + 0.25) * 1000));
    } catch (err) {
      showBox($("#qrMsg"), "Sin conexión con el servidor. Reintentando…", "error");
      clearTimeout(nextFetch);
      nextFetch = setTimeout(loadQr, 3000);
    }
  }

  function renderStatus(status) {
    const box = $("#kMarks");
    const marks = (status && status.marks) || [];
    if (!marks.length) {
      box.innerHTML = `<div class="p-empty">Este empleado todavía no tiene marcas hoy.</div>`;
      return;
    }
    box.innerHTML = marks.map(m => `<div class="p-item">
      <div>
        <b>${esc(m.label || m.mark_type)}</b>
        <div class="p-hint" style="margin:2px 0 0">${esc((m.marked_at || "").slice(11, 16))} · ${esc(m.source_label || m.source)}</div>
      </div>
      <div>${m.alert ? "⚠️ " + esc(m.alert) : "✅"}</div>
    </div>`).join("");
  }

  async function kioskMark() {
    const msg = $("#kMsg");
    hideBox(msg);
    const username = $("#kUser").value.trim();
    const pin = $("#kPin").value.trim();
    const mark_type = $("#kMark").value;
    if (!username || !pin) { showBox(msg, "Escribe la cédula y el PIN.", "error"); return; }
    const btn = $("#btnKioskMark");
    btn.disabled = true; btn.textContent = "Registrando…";
    try {
      const payload = { username, pin, mark_type };
      let res = await fetch("/api/kiosk/mark", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      let data = await res.json().catch(() => ({}));
      if (res.ok && data.needs_holiday_confirm) {
        const ok = window.confirm(data.message || "Hoy es día festivo no laborado. ¿Quiere realizar la acción?");
        if (!ok) { showBox(msg, "Marca cancelada: hoy es día festivo no laborado.", "info"); return; }
        payload.confirm_holiday = true;
        res = await fetch("/api/kiosk/mark", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload)
        });
        data = await res.json().catch(() => ({}));
      }
      if (!res.ok) { showBox(msg, data.error || "No se pudo registrar la marca.", "error"); return; }
      $("#kPin").value = "";
      $("#kMark").value = "";
      const mark = data.mark || {};
      showBox(msg, `${data.employee}: ${mark.label || ""} registrada a las ${(mark.marked_at || "").slice(11, 16)} · ${mark.alert || "Sin alerta"}`, "ok");
      renderStatus(data.status);
    } catch (err) {
      showBox(msg, "Sin conexión con el servidor. Intenta de nuevo.", "error");
    } finally {
      btn.disabled = false; btn.textContent = "Registrar marca";
    }
  }

  $("#btnKioskMark").addEventListener("click", kioskMark);
  $("#kPin").addEventListener("keydown", e => { if (e.key === "Enter") kioskMark(); });

  setInterval(() => {
    if (secondsLeft > 0) { secondsLeft -= 1; updateCountdown(); }
  }, 1000);
  updateCountdown();
  loadQr();
})();
