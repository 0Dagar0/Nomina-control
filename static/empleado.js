/* Portal móvil del empleado: login con cédula + PIN, cambio obligatorio de PIN y marcación. */
(function () {
  "use strict";
  const $ = sel => document.querySelector(sel);
  const state = { user: null, status: null, selectedMark: null, scanStream: null, scanTimer: null };

  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function showMsg(el, text, kind) {
    el.textContent = text;
    el.className = "p-msg " + (kind || "info");
  }
  function hideMsg(el) {
    el.textContent = "";
    el.className = "p-msg hidden";
  }

  function showOnly(id) {
    ["screenLogin", "screenChangePin", "screenMain"].forEach(section => {
      document.getElementById(section).classList.toggle("hidden", section !== id);
    });
  }

  function showLogin(message) {
    showOnly("screenLogin");
    if (message) showMsg($("#loginMsg"), message, "error");
    else hideMsg($("#loginMsg"));
  }

  function showChangePin() {
    showOnly("screenChangePin");
    hideMsg($("#pinMsg"));
    $("#curPin").value = "";
    $("#newPin").value = "";
    $("#newPin2").value = "";
  }

  function showMain() {
    showOnly("screenMain");
    hideMsg($("#markMsg"));
  }

  async function request(path, options) {
    const cfg = Object.assign({ credentials: "same-origin" }, options || {});
    if (cfg.body !== undefined) {
      cfg.headers = { "Content-Type": "application/json" };
      cfg.body = JSON.stringify(cfg.body);
    }
    const res = await fetch(path, cfg);
    const data = await res.json().catch(() => ({}));
    return { res, data };
  }

  async function loadStatus() {
    try {
      const { res, data } = await request("/api/employee/status");
      if (res.status === 401) { showLogin(); return; }
      if (res.status === 403) { showLogin(data.error || "Ingresa con tu cédula y PIN de empleado."); return; }
      if (!res.ok) throw new Error(data.error || "No se pudo cargar el estado.");
      state.user = data.user;
      state.status = data.status;
      if (data.user.role !== "empleado") { showLogin("Ingresa con tu cédula y PIN de empleado."); return; }
      if (data.user.must_change) { showChangePin(); return; }
      showMain();
      renderMain();
    } catch (err) {
      showLogin(err.message);
    }
  }

  function renderMarksList() {
    const box = $("#marksList");
    const marks = (state.status && state.status.marks) || [];
    if (!marks.length) {
      box.innerHTML = `<div class="p-empty">Todavía no tienes marcas registradas hoy.</div>`;
      return;
    }
    box.innerHTML = marks.map(m => `<div class="p-item">
      <div>
        <b>${esc(m.label || m.mark_type)}</b>
        <div class="p-hint" style="margin:2px 0 0">${esc((m.marked_at || "").slice(11, 16))} · ${esc(m.source_label || m.source)}</div>
        ${m.alert ? `<div class="p-alert">${esc(m.alert)}</div>` : ""}
      </div>
      <div>${m.alert ? "⚠️" : "✅"}</div>
    </div>`).join("");
  }

  function renderMain() {
    const status = state.status || { marks: [], allowed_next: [], allowed_labels: [] };
    $("#empName").textContent = state.user ? state.user.display_name : "Empleado";
    $("#todayLabel").textContent = "Hoy: " + (status.work_date || "");
    const allowed = status.allowed_next || [];
    const allowedLabels = status.allowed_labels || [];
    const labels = {
      entrada: "Entrada", salida_almuerzo: "Salida a almuerzo",
      regreso_almuerzo: "Regreso de almuerzo", salida_final: "Salida final"
    };
    const labelFor = (t, i) => allowedLabels[i] || (status.driver && t === "entrada" ? "Inicio de jornada" : labels[t] || t);
    const buttons = $("#markButtons");
    const hint = $("#nextHint");
    const markBtn = $("#btnMark");
    if (!allowed.length) {
      state.selectedMark = null;
      buttons.innerHTML = "";
      hint.textContent = "Ya registraste todas tus marcas de hoy."
        + (status.driver ? " El almuerzo y la salida quedaron como registro informativo." : "");
      markBtn.disabled = true;
    } else {
      if (!state.selectedMark || !allowed.includes(state.selectedMark)) state.selectedMark = allowed[0];
      hint.textContent = "Siguiente marca: "
        + allowed.map((t, i) => labelFor(t, i)).join(" o ")
        + (status.driver ? " · Tu hora de inicio cuenta para el cumplimiento; almuerzo y salida son informativos." : "");
      buttons.innerHTML = allowed.map((t, i) =>
        `<button type="button" class="p-mark${t === state.selectedMark ? " selected" : ""}" data-mark="${esc(t)}">${esc(labelFor(t, i))}</button>`).join("");
      markBtn.disabled = !state.selectedMark;
    }
    renderMarksList();
  }

  async function doLogin() {
    const msg = $("#loginMsg");
    hideMsg(msg);
    const username = $("#empUser").value.trim();
    const pin = $("#empPin").value.trim();
    if (!username || !pin) { showMsg(msg, "Escribe tu cédula y tu PIN.", "error"); return; }
    const btn = $("#btnLogin");
    btn.disabled = true; btn.textContent = "Entrando…";
    try {
      const { res, data } = await request("/api/employee/login", { method: "POST", body: { username, pin } });
      if (!res.ok) { showMsg(msg, data.error || "No se pudo iniciar sesión.", "error"); return; }
      $("#empPin").value = "";
      state.user = data.user;
      state.status = data.status;
      if (data.user.must_change) { showChangePin(); return; }
      showMain();
      renderMain();
    } catch (err) {
      showMsg(msg, "Sin conexión con el servidor. Intenta de nuevo.", "error");
    } finally {
      btn.disabled = false; btn.textContent = "Entrar";
    }
  }

  async function doChangePin() {
    const msg = $("#pinMsg");
    hideMsg(msg);
    const current = $("#curPin").value.trim();
    const next = $("#newPin").value.trim();
    const repeat = $("#newPin2").value.trim();
    if (!/^\d{4}$/.test(current) || !/^\d{4}$/.test(next)) {
      showMsg(msg, "El PIN actual y el nuevo deben tener 4 números.", "error"); return;
    }
    if (next !== repeat) { showMsg(msg, "El PIN nuevo y su repetición no coinciden.", "error"); return; }
    const btn = $("#btnChangePin");
    btn.disabled = true; btn.textContent = "Guardando…";
    try {
      const { res, data } = await request("/api/auth/change-pin", {
        method: "POST", body: { current_pin: current, new_pin: next }
      });
      if (!res.ok) { showMsg(msg, data.error || "No se pudo cambiar el PIN.", "error"); return; }
      await loadStatus();
      showMsg($("#markMsg"), "PIN actualizado. Ya puedes marcar tu asistencia.", "ok");
    } catch (err) {
      showMsg(msg, "Sin conexión con el servidor. Intenta de nuevo.", "error");
    } finally {
      btn.disabled = false; btn.textContent = "Guardar PIN";
    }
  }

  function getPosition() {
    return new Promise(resolve => {
      if (!navigator.geolocation) { resolve(null); return; }
      let done = false;
      const finish = value => { if (!done) { done = true; clearTimeout(timer); resolve(value); } };
      const timer = setTimeout(() => finish(null), 8000);
      navigator.geolocation.getCurrentPosition(
        pos => finish({
          latitude: pos.coords.latitude,
          longitude: pos.coords.longitude,
          accuracy: pos.coords.accuracy
        }),
        () => finish(null),
        { enableHighAccuracy: true, timeout: 8000, maximumAge: 30000 }
      );
    });
  }

  async function doMark() {
    const msg = $("#markMsg");
    hideMsg(msg);
    if (!state.selectedMark) { showMsg(msg, "No tienes marcas pendientes hoy.", "info"); return; }
    const token = $("#qrToken").value.trim();
    if (!token) {
      showMsg(msg, "Escanea el QR de la estación o escribe el código de 6 dígitos que aparece allí.", "error");
      return;
    }
    const btn = $("#btnMark");
    btn.disabled = true; btn.textContent = "Registrando…";
    $("#geoInfo").textContent = "Consultando ubicación…";
    try {
      const pos = await getPosition();
      $("#geoInfo").textContent = pos
        ? "Ubicación obtenida."
        : "No se pudo obtener la ubicación; la marca se guardará como «Sin ubicación».";
      const payload = {
        mark_type: state.selectedMark,
        token,
        latitude: pos ? pos.latitude : null,
        longitude: pos ? pos.longitude : null,
        accuracy: pos ? pos.accuracy : null
      };
      let { res, data } = await request("/api/employee/mark", { method: "POST", body: payload });
      if (res.ok && data && data.needs_holiday_confirm) {
        const ok = window.confirm(data.message || "Hoy es día festivo no laborado. ¿Quiere realizar la acción?");
        if (!ok) {
          showMsg(msg, "Marca cancelada: hoy es día festivo no laborado.", "info");
          return;
        }
        payload.confirm_holiday = true;
        ({ res, data } = await request("/api/employee/mark", { method: "POST", body: payload }));
      }
      if (res.status === 401) { showLogin("Tu sesión venció. Ingresa de nuevo."); return; }
      if (!res.ok) { showMsg(msg, data.error || "No se pudo registrar la marca.", "error"); return; }
      state.status = data.status;
      state.selectedMark = null;
      $("#qrToken").value = "";
      renderMain();
      const mark = data.mark || {};
      const alert = mark.alert ? ` · ${mark.alert}` : "";
      showMsg(msg, `Marca registrada: ${mark.label || ""} a las ${(mark.marked_at || "").slice(11, 16)}${alert}`, "ok");
    } catch (err) {
      showMsg(msg, "Sin conexión con el servidor. Intenta de nuevo.", "error");
    } finally {
      btn.disabled = false; btn.textContent = "Registrar marca";
    }
  }

  async function openScanner() {
    const msg = $("#markMsg");
    if (!("BarcodeDetector" in window) || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showMsg(msg, "Este navegador no permite escanear con la cámara. Escribe el código de 6 dígitos que muestra la estación.", "info");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } } });
      state.scanStream = stream;
      const video = $("#scanVideo");
      video.srcObject = stream;
      await video.play();
      $("#scanModal").classList.remove("hidden");
      const detector = new BarcodeDetector({ formats: ["qr_code"] });
      const tick = async () => {
        if (!state.scanStream) return;
        try {
          const codes = await detector.detect(video);
          if (codes && codes.length) {
            $("#qrToken").value = codes[0].rawValue;
            showMsg(msg, "QR leído. Elige la marca y pulsa Registrar marca.", "ok");
            closeScanner();
            return;
          }
        } catch (e) { /* seguimos intentando */ }
        state.scanTimer = setTimeout(tick, 350);
      };
      tick();
    } catch (err) {
      showMsg(msg, "No se pudo abrir la cámara. Escribe el código de 6 dígitos que muestra la estación.", "error");
    }
  }

  function closeScanner() {
    if (state.scanTimer) clearTimeout(state.scanTimer);
    state.scanTimer = null;
    if (state.scanStream) {
      state.scanStream.getTracks().forEach(track => track.stop());
      state.scanStream = null;
    }
    const modal = $("#scanModal");
    if (modal) modal.classList.add("hidden");
  }

  async function doLogout() {
    try { await request("/api/auth/logout", { method: "POST", body: {} }); } catch (e) { /* nada */ }
    state.user = null; state.status = null; state.selectedMark = null;
    $("#empUser").value = "";
    $("#empPin").value = "";
    showLogin();
  }

  // Eventos
  $("#btnLogin").addEventListener("click", doLogin);
  $("#empPin").addEventListener("keydown", e => { if (e.key === "Enter") doLogin(); });
  $("#btnChangePin").addEventListener("click", doChangePin);
  $("#newPin2").addEventListener("keydown", e => { if (e.key === "Enter") doChangePin(); });
  $("#btnMark").addEventListener("click", doMark);
  $("#btnScan").addEventListener("click", openScanner);
  $("#scanClose").addEventListener("click", closeScanner);
  $("#btnEmpLogout").addEventListener("click", doLogout);
  $("#markButtons").addEventListener("click", e => {
    const btn = e.target.closest("[data-mark]");
    if (!btn) return;
    state.selectedMark = btn.dataset.mark;
    renderMain();
  });

  loadStatus();
})();
