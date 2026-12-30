/* ============================================================
   Huevos El Granjero - Control de personal y horario
   Frontend (vanilla JS)
   ============================================================ */

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

const moneyFmt = new Intl.NumberFormat("es-CO", {
  style: "currency", currency: "COP", maximumFractionDigits: 0
});
const numFmt = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 2 });
const money2Fmt = new Intl.NumberFormat("es-CO", {
  style: "currency", currency: "COP", minimumFractionDigits: 2, maximumFractionDigits: 2
});

const ABSENCE_ORDER = [
  "Ninguna", "Remunerado", "Permiso no remunerado", "Falta injustificada",
  "Vacaciones", "Incapacidad", "Retardo",
  "Salida anticipada", "Descanso / Festivo", "Suspension"
];

const DISCOUNT_REASONS = ["Rotura", "Compra de huevo", "Vales", "Otro"];

const PROBATION_ROLES = {
  "Auxiliar de bodega en periodo de prueba": { pay: 70000, fallback: 70000, key: "probation_aux_daily", normal: "Auxiliar de Bodega", askHours: true },
  "Conductor en periodo de prueba": { pay: 80000, fallback: 80000, key: "probation_driver_daily", normal: "Conductor", askHours: false },
  "Aux. Bodega Antiguo": { pay: 85000, fallback: 85000, key: "probation_legacy_daily", normal: "Auxiliar de Bodega", askHours: false }
};
const BASE_POSITIONS = ["Auxiliar de Bodega", "Conductor", "Asistente Administrativo", ...Object.keys(PROBATION_ROLES)];
// Valores base de respaldo (2026). Los valores reales se cargan del servidor
// por año desde /api/payroll-values (tabla payroll_values).
const PAYROLL_FALLBACK = {
  year: 2026, source_year: 2026,
  min_monthly_salary: 1750905, min_daily_salary: 58363.5,
  transport_monthly: 249095, transport_daily: 8303.17,
  bonus_monthly: 550000, bonus_daily: 18333.33,
  festive_bonus_plant: 52527, plant_daily_total: 85000,
  health_monthly: 70036.2, pension_monthly: 70036.2,
  health_daily: 2334.54, pension_daily: 2334.54,
  probation_aux_daily: 70000, probation_driver_daily: 80000,
  probation_legacy_daily: 85000
};
const CALENDAR_PERM_TYPE = "Permiso no remunerado";
const DRIVER_LEAVE_TYPES = [
  "Remunerado", "Permiso no remunerado", "Falta injustificada",
  "Vacaciones", "Incapacidad", "Suspension"
];

function normText(value) {
  return String(value || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").trim();
}

function isDriverPosition(position) {
  return normText(position).includes("conductor");
}

function isDriverEmployee(emp) {
  return !!(emp && isDriverPosition(emp.position));
}

function employeeGroupOnDate(emp, workDate) {
  if (!emp) return "planta";
  let grp = emp.pay_group || (probationRoleFor(emp.position) ? "prueba" : "planta");
  if (emp.promotion_date && workDate && String(workDate) < String(emp.promotion_date)) grp = "prueba";
  return grp;
}

// Valores de nomina efectivos para el ano de una fecha (o el ano actual).
function payrollValuesFor(workDate) {
  const info = (typeof state !== "undefined" && state && state.payrollInfo) ? state.payrollInfo : null;
  if (!info) return Object.assign({}, PAYROLL_FALLBACK);
  const list = info.values || [];
  const reqYear = workDate ? Number(String(workDate).slice(0, 4)) : Number(info.current_year || new Date().getFullYear());
  let chosen = null;
  for (const row of list) {
    if (Number(row.year) <= reqYear && (!chosen || Number(row.year) > Number(chosen.year))) chosen = row;
  }
  if (!chosen && list.length) chosen = list[0];
  return Object.assign({}, PAYROLL_FALLBACK, chosen || info.current || {});
}

function probationRateFor(role, workDate) {
  if (!role) return 0;
  const cfg = PROBATION_ROLES[role];
  const pv = payrollValuesFor(workDate);
  return Number(pv[cfg.key] || cfg.fallback || cfg.pay || 0);
}

function probationEmployeeDaily(emp, workDate) {
  if (!emp) return 0;
  const promoDaily = Number(emp.promotion_from_daily || 0);
  if (promoDaily > 0 && emp.promotion_date) return promoDaily;
  const role = probationRoleFor(emp.position);
  if (role) return probationRateFor(role, workDate);
  return Number(emp.daily_salary || 0);
}

function employeeDailyPackage(emp, workDate) {
  /* Valor que se descuenta por un dia de permiso no remunerado o sancion. */
  const pv = payrollValuesFor(workDate);
  if (!emp) return pv.plant_daily_total;
  if (employeeGroupOnDate(emp, workDate) === "prueba") {
    return probationEmployeeDaily(emp, workDate);
  }
  // Si la ficha tiene bono 0, conserva la excepcion; si no, usa el bono del ano.
  const noBonus = emp.bonus_monthly != null && Number(emp.bonus_monthly) === 0;
  const bonus = noBonus ? 0 : pv.bonus_monthly;
  return Math.round((pv.min_daily_salary + pv.transport_daily + bonus / 30) * 100) / 100;
}

function employeeHourlyDaily(emp, workDate) {
  /* Salario diario base para descuentos por hora, segun grupo y fecha. */
  const pv = payrollValuesFor(workDate);
  if (!emp) return pv.min_daily_salary;
  if (employeeGroupOnDate(emp, workDate) === "prueba") {
    return probationEmployeeDaily(emp, workDate);
  }
  return pv.min_daily_salary;
}

// Fecha local AAAA-MM-DD (no usar toISOString: en Colombia a partir de las 19:00
// ya devolvería el día siguiente en UTC).
function localIsoDate(d) {
  const x = d || new Date();
  return `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, "0")}-${String(x.getDate()).padStart(2, "0")}`;
}

const state = {
  employees: [],
  absenceTypes: [],
  today: localIsoDate(),
  month: localIsoDate().slice(0, 7),
  reportPeriod: null,
  novPeriod: null,
  novelties: null,
  probationPeriod: null,
  probationEmployees: [],
  probPayEmployees: [],
  probPayData: null,
  probPaySelected: [],
  probPayments: [],
  historyRows: [],
  historyOptionsLoaded: false,
  historyEditId: null,
  salaryTable: [],
  payrollInfo: null,
  payrollApplyYear: null,
  attendanceRows: [],
  permitRows: [],
  discounts: [],
  discountEmployees: [],
  editingAttendance: null,
  pendingPromotion: null,
  punctuality: [],
  bonusPositions: [],
  currentUser: null,
  currentTab: "dashboard",
  holidays: [],
  holidayMap: {},
  holidayLoaded: false,
  attDirtyRows: new Set(),
  attSavingRows: new Set(),
  attDateShown: "",
  attLoading: false,
  attAutoRefreshStarted: false,
  accessFilter: "",
  permissionDays: [],
  calendarMonth: null,
  calendarDraft: [],
  accessEmployeeId: null,
  adminUsers: [],
  resetAdminId: null,
  deactivateEmployeeId: null,
  employeeMenuId: null,
  retired: [],
  loans: [],
  loanDetail: null,
  loanModalEditingId: null,
  discountEditId: null,
  festiveWorks: [],
  festiveEditId: null,
  novEmployeeOpenId: null,
  novEmployeeName: "",
  rehireEmployeeId: null,
  rehireMinDate: ""
};

/* ---------------- utilidades ---------------- */
function fmtMoney(v) { return moneyFmt.format(Number(v || 0)); }
function fmtMoney2(v) { return money2Fmt.format(Number(v || 0)); }
function fmtNum(v) { return numFmt.format(Number(v || 0)); }
function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
function digitsOnly(v) { return String(v == null ? "" : v).replace(/\D/g, ""); }
function formatThousands(v) {
  const d = digitsOnly(v);
  return d ? d.replace(/\B(?=(\d{3})+(?!\d))/g, ".") : "";
}
function attachThousandsFormat(id) {
  const el = document.getElementById(id);
  if (!el) return;
  el.addEventListener("input", () => {
    const pos = el.selectionStart;
    const digitsBefore = digitsOnly(el.value.slice(0, pos)).length;
    el.value = formatThousands(el.value);
    let seen = 0, i = 0;
    while (i < el.value.length && seen < digitsBefore) {
      if (/\d/.test(el.value[i])) seen++;
      i++;
    }
    el.setSelectionRange(i, i);
  });
  el.addEventListener("blur", () => { el.value = formatThousands(el.value); });
}
function showAlert(msg, type = "info") {
  const box = document.createElement("div");
  box.className = "alert " + type;
  box.textContent = msg;
  $("#alerts").appendChild(box);
  setTimeout(() => box.remove(), 4200);
}

async function api(path, opts = {}) {
  const cfg = {
    method: opts.method || "GET",
    headers: { "X-Requested-With": "XMLHttpRequest" },
    credentials: "same-origin"
  };
  if (opts.body !== undefined) {
    cfg.headers["Content-Type"] = "application/json";
    cfg.body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, cfg);
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (e) { data = text; }
  if (res.status === 401 && path !== "/api/auth/login") {
    state.currentUser = null;
    showLogin();
    throw new Error("Sesión vencida. Inicia sesión de nuevo.");
  }
  if (!res.ok) throw new Error((data && data.error) || ("Error HTTP " + res.status));
  return data;
}

/* ---------------- confirmaciones y festivos ---------------- */
let pendingConfirm = null;
function askConfirm(opts) {
  const o = opts || {};
  return new Promise(resolve => {
    pendingConfirm = resolve;
    const modal = $("#confirmActionModal");
    if (!modal) { resolve(window.confirm(o.message || "¿Continuar?")); return; }
    $("#confirmActionTitle").textContent = o.title || "Confirmar acción";
    $("#confirmActionBody").innerHTML = o.html || esc(o.message || "");
    const ok = $("#confirmActionOk");
    ok.textContent = o.okText || "Continuar";
    ok.className = "btn " + (o.okClass || "success");
    $("#confirmActionCancel").textContent = o.cancelText || "Cancelar";
    modal.classList.remove("hidden");
    ok.focus();
  });
}
function resolveConfirm(result) {
  const modal = $("#confirmActionModal");
  if (modal) modal.classList.add("hidden");
  if (pendingConfirm) {
    const fn = pendingConfirm;
    pendingConfirm = null;
    fn(!!result);
  }
}
function isConfirmOpen() {
  const modal = $("#confirmActionModal");
  return !!(modal && !modal.classList.contains("hidden"));
}

/* Llama a la API y, si el servidor pide confirmar un dia festivo no laborado,
   muestra el modal de advertencia y reintenta con confirm_holiday=true. */
async function apiWithHolidayConfirm(url, opts) {
  const options = opts || {};
  const res = await api(url, options);
  if (res && res.needs_holiday_confirm) {
    const ok = await askConfirm({
      title: "Día festivo no laborado",
      html: `<p>${esc(res.message || "La fecha es día festivo no laborado. ¿Quiere realizar la acción?")}</p>`,
      okText: "Sí, continuar"
    });
    if (!ok) {
      const err = new Error("Acción cancelada");
      err.cancelled = true;
      throw err;
    }
    const body = Object.assign({}, options.body || {}, { confirm_holiday: true });
    return api(url, Object.assign({}, options, { body }));
  }
  return res;
}

/* Similar al anterior, para registrar festivos con vacaciones/faltas ya programadas. */
async function apiWithConflictConfirm(url, opts) {
  const options = opts || {};
  const res = await api(url, options);
  if (res && res.needs_conflict_confirm) {
    const ok = await askConfirm({
      title: "Registros en día festivo",
      html: `<p>${esc(res.message || "Hay registros de vacaciones o faltas en la fecha del festivo.")}</p>`,
      okText: "Sí, quitar y continuar"
    });
    if (!ok) return Object.assign({}, res, { cancelled: true });
    const body = Object.assign({}, options.body || {}, { confirm_conflict: true });
    return api(url, Object.assign({}, options, { body }));
  }
  return res;
}

async function loadHolidays() {
  try {
    const rows = await api("/api/holidays");
    state.holidays = rows || [];
    state.holidayMap = {};
    state.holidays.forEach(h => { state.holidayMap[h.date] = h.name; });
    state.holidayLoaded = true;
  } catch (e) {
    if (!state.holidays) state.holidays = [];
    if (!state.holidayMap) state.holidayMap = {};
  }
  return state.holidays;
}
async function ensureHolidays() {
  if (!state.holidayLoaded) await loadHolidays();
}
function holidayName(iso) {
  return (state.holidayMap || {})[iso] || null;
}

/* ---------------- sesion ---------------- */
const ROLE_LABELS = { superadmin: "Administrador", administrador: "Usuarios", empleado: "Empleado" };

function showLogin() {
  document.body.classList.add("logged-out");
  const screen = $("#loginScreen");
  if (screen) screen.classList.remove("hidden");
  const pass = $("#loginPass");
  if (pass) pass.value = "";
  setTimeout(() => {
    const user = $("#loginUser");
    if (user && !user.value) user.focus();
  }, 60);
}

function hideLogin() {
  document.body.classList.remove("logged-out");
  const screen = $("#loginScreen");
  if (screen) screen.classList.add("hidden");
  const errorBox = $("#loginError");
  if (errorBox) errorBox.classList.add("hidden");
}

function setCurrentUser(user) {
  state.currentUser = user;
  const chip = $("#currentUser");
  if (chip) chip.textContent = user ? `${user.display_name} · ${ROLE_LABELS[user.role] || user.role}` : "";
  const adminCard = $("#adminAccountsCard");
  if (adminCard) adminCard.classList.toggle("hidden", !user || user.role !== "superadmin");
  const pvBtn = $("#btnPayrollValues");
  const canEditSalary = !!user && (user.role === "superadmin" || user.role === "administrador");
  if (pvBtn) pvBtn.classList.toggle("hidden", !canEditSalary);
  if (user && user.role === "superadmin") loadAdminUsers();
}

async function doLogin(ev) {
  ev.preventDefault();
  const errorBox = $("#loginError");
  errorBox.classList.add("hidden");
  const btn = $("#loginBtn");
  btn.disabled = true;
  btn.textContent = "Entrando…";
  try {
    const res = await fetch("/api/auth/login", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest" },
      body: JSON.stringify({
        username: $("#loginUser").value.trim(),
        password: $("#loginPass").value
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || "No se pudo iniciar sesión.");
    if (data.user.role === "empleado") {
      // Los empleados marcarán desde el celular en la siguiente etapa.
      try { await api("/api/auth/logout", { method: "POST", body: {} }); } catch (e) { /* nada */ }
      throw new Error("El acceso de empleados se usará desde el celular. Ingresa con una cuenta de administración.");
    }
    setCurrentUser(data.user);
    hideLogin();
    $("#loginPass").value = "";
    await startAppData();
    showAlert(`Bienvenido, ${data.user.display_name}.`, "info");
  } catch (err) {
    errorBox.textContent = err.message;
    errorBox.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "Entrar";
  }
}

async function doLogout() {
  try {
    await api("/api/auth/logout", { method: "POST", body: {} });
  } catch (e) { /* la sesion ya no existe */ }
  setCurrentUser(null);
  document.body.classList.add("logged-out");
  showLogin();
}

async function startAppData() {
  startClock();
  setDefaults();
  await checkHealth();
  await loadPayrollValues();
  await loadAbsenceTypes();
  await loadHolidays();
  await loadEmployees();
  await loadDashboard();
  const initial = (location.hash || "").replace("#", "");
  if (initial && TAB_LOADERS[initial]) activateTab(initial);
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(",")[1]);
    r.onerror = reject;
    r.readAsDataURL(file);
  });
}

async function uploadIfAny(fileInput, subfolder, baseName) {
  if (!fileInput || !fileInput.files || !fileInput.files.length) return null;
  const file = fileInput.files[0];
  const data = await fileToBase64(file);
  const safe = (baseName + "_" + file.name).replace(/[^A-Za-z0-9._-]/g, "_");
  const res = await api("/api/upload", {
    method: "POST",
    body: { filename: safe, data: data, subfolder: subfolder }
  });
  return res.path;
}

function hoursBetween(entry, exit, mealMinutes) {
  if (!entry || !exit) return 0;
  const [eh, em] = entry.split(":").map(Number);
  const [xh, xm] = exit.split(":").map(Number);
  let mins = (xh * 60 + xm) - (eh * 60 + em);
  if (mins < 0) mins += 24 * 60;
  mins -= Math.max(0, Math.round(Number(mealMinutes) || 0));
  return Math.max(0, Math.round(mins / 60 * 100) / 100);
}

function minutesLate(expected, actual) {
  if (!expected || !actual) return 0;
  const [eh, em] = expected.split(":").map(Number);
  const [ah, am] = actual.split(":").map(Number);
  return Math.max(0, (ah * 60 + am) - (eh * 60 + em));
}

function arrStatus(mins, tol) {
  if (mins <= tol) return { key: "cumple", label: "✅ Cumple", cls: "status-cumple" };
  if (mins <= tol * 2) return { key: "medio", label: "⚠️ Medio", cls: "status-medio" };
  return { key: "no_cumple", label: "❌ No cumple", cls: "status-no" };
}

/* ---------------- navegacion ---------------- */
const TAB_LOADERS = {
  dashboard: loadDashboard,
  employees: loadEmployees,
  retirados: loadRetired,
  attendance: initAttendanceTab,
  marcacion: initMarcacionTab,
  novelties: initNoveltiesTab,
  permits: initPermitsTab,
  discounts: initDiscountsTab,
  loans: initLoansTab,
  reports: loadSummary,
  payroll: loadProbationTab,
  festivos: initFestiveTab,
  bonuses: initBonusesTab,
  history: loadHistory
};

function activateTab(tab) {
  state.currentTab = tab;
  $$("nav button[data-tab]").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
  $$(".tab-panel").forEach(p => p.classList.toggle("active", p.id === "tab-" + tab));
  if (history.replaceState) history.replaceState(null, "", "#" + tab);
  const loader = TAB_LOADERS[tab];
  if (loader) loader();
}

$$("nav button[data-tab]").forEach(btn => {
  btn.addEventListener("click", () => activateTab(btn.dataset.tab));
});
$$("[data-goto]").forEach(btn => {
  btn.addEventListener("click", () => activateTab(btn.dataset.goto));
});

/* ---------------- inicializacion ---------------- */
function setDefaults() {
  const iso = localIsoDate();
  const month = iso.slice(0, 7);

  ["attDate", "bonusDate", "permStart", "permEnd", "discDate", "marksDate"].forEach(id => {
    const el = document.getElementById(id);
    if (el && !el.value) el.value = iso;
  });
  ["dashMonth", "arrMonth", "sumMonth", "bonusMonth", "novMonth", "probMonth", "discMonth",
   "festiveMonth", "probPayMonth", "probPayListMonth"].forEach(id => {
    const el = document.getElementById(id);
    if (el && !el.value) el.value = month;
  });
  const permListStart = document.getElementById("permListStart");
  const permListEnd = document.getElementById("permListEnd");
  if (permListStart && !permListStart.value) permListStart.value = month + "-01";
  if (permListEnd && !permListEnd.value) permListEnd.value = iso;
  const probPayDate = document.getElementById("probPayDate");
  if (probPayDate && !probPayDate.value) probPayDate.value = iso;
  const festiveDate = document.getElementById("festiveDate");
  if (festiveDate && !festiveDate.value) festiveDate.value = iso;
}

function startClock() {
  const tick = () => {
    const d = new Date();
    $("#clock").textContent = d.toLocaleDateString("es-CO", {
      weekday: "short", day: "2-digit", month: "short", year: "numeric"
    }) + " · " + d.toLocaleTimeString("es-CO", { hour: "2-digit", minute: "2-digit" });
  };
  tick();
  setInterval(tick, 30000);
}

async function checkHealth() {
  const badge = $("#statusBadge");
  try {
    await api("/api/health");
    badge.textContent = "Conectado";
    badge.className = "badge ok";
  } catch (e) {
    badge.textContent = "Sin conexión";
    badge.className = "badge inactive";
  }
}

/* ---------------- empleados ---------------- */
async function loadEmployees() {
  try {
    const status = $("#empStatus").value;
    const search = encodeURIComponent($("#empSearch").value.trim());
    const cargo = encodeURIComponent($("#empCargo").value);
    const rows = await api(`/api/employees?status=${status}&search=${search}&cargo=${cargo}`);
    state.employees = rows;
    renderEmployees(rows);
    await refreshCargoOptions();
    await loadSalaryTable();
    await loadActiveEmployeesForSelects();
    await loadAccessSummary();
  } catch (err) {
    showAlert(err.message, "error");
  }
}

const ACCESS_BADGE = { sin: "neutral", pendiente: "gold", activo: "active", bloqueado: "inactive", inactivo: "neutral" };

const EMP_ICONS = {
  edit: `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>`,
  key: `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="7.5" cy="15.5" r="4.5"/><path d="m10.7 12.3 8.8-8.8"/><path d="m17 6 3 3"/><path d="m14 9 3 3"/></svg>`,
  more: `<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" stroke="none" aria-hidden="true"><circle cx="5" cy="12" r="1.7"/><circle cx="12" cy="12" r="1.7"/><circle cx="19" cy="12" r="1.7"/></svg>`,
  userX: `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="m17 8 5 5"/><path d="m22 8-5 5"/></svg>`,
  userCheck: `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="m16 11 2 2 4-4"/></svg>`
};

function renderEmployees(rows) {
  closeEmployeeMenu();
  const tbody = $("#employeesTable");
  const filter = state.accessFilter;
  const visible = filter ? rows.filter(e => e.access && e.access.status === filter) : rows;
  if (!visible.length) {
    tbody.innerHTML = `<tr><td colspan="12" class="empty">No hay empleados con esos filtros.</td></tr>`;
    return;
  }
  tbody.innerHTML = visible.map(e => {
    const active = e.status === "Activo";
    const acc = e.access || { status: "sin", label: "Sin acceso" };
    const badgeCls = ACCESS_BADGE[acc.status] || "neutral";
    return `<tr>
      <td>${esc(formatThousands(e.code || ""))}</td>
      <td class="col-employee"><b>${esc(e.full_name)}</b></td>
      <td class="col-position">${esc(e.position || "")}</td>
      <td class="col-eps">${esc(e.eps || "-")}</td>
      <td class="col-pension">${esc(e.pension_fund || "-")}</td>
      <td class="num">${fmtNum(e.workday_hours)} h</td>
      <td class="col-entry">${esc(e.entry_time || "07:00")} · ${esc(e.exit_time || "salida variable")}<div class="hint" style="margin:0">${esc(e.work_days || "L-S")} · comida ${esc(String(e.meal_minutes ?? 60))} min</div></td>
      <td class="num">${fmtMoney(e.daily_salary)}</td>
      <td class="num">${fmtMoney(e.transport_allowance)}</td>
      <td><span class="badge ${active ? "active" : "inactive"}">${esc(e.status)}</span></td>
      <td><span class="badge ${badgeCls}">${esc(acc.label)}</span></td>
      <td class="col-actions">
        <div class="row-actions">
          <button type="button" class="btn btn-soft row-menu-btn" onclick="openEmployeeMenu(event, ${e.id})" aria-haspopup="menu" aria-expanded="false" aria-label="Acciones para ${esc(e.full_name)}" title="Acciones del empleado">${EMP_ICONS.more}</button>
        </div>
      </td>
    </tr>`;
  }).join("");
}

/* ---------------- accesos de empleados ---------------- */
async function loadAccessSummary() {
  try {
    const s = await api("/api/access/summary");
    const el = $("#accessSummary");
    if (!el) return;
    el.innerHTML = `<b>Con acceso activo:</b> ${s.activo} &nbsp;·&nbsp; ` +
      `<b>Pendientes de primer ingreso:</b> ${s.pendiente} &nbsp;·&nbsp; ` +
      `<b>Bloqueados:</b> ${s.bloqueado} &nbsp;·&nbsp; ` +
      `<b>Sin acceso (activos):</b> ${s.sin_acceso}`;
  } catch (e) {
    /* el resumen no bloquea la pantalla */
  }
}

function toggleAccessFilter(filter) {
  if (filter === "" || state.accessFilter === filter) {
    state.accessFilter = "";
  } else {
    state.accessFilter = filter;
  }
  [["bloqueado", "#btnFilterBlocked"], ["pendiente", "#btnFilterPending"]].forEach(([key, sel]) => {
    const btn = $(sel);
    if (btn) btn.classList.toggle("active-filter", state.accessFilter === key);
  });
  renderEmployees(state.employees);
}

function accessInfoRows(e, info) {
  const badgeCls = ACCESS_BADGE[info.status] || "neutral";
  const rows = [
    ["Estado del acceso", `<span class="badge ${badgeCls}">${esc(info.label)}</span>`]
  ];
  if (info.status !== "sin") {
    rows.push(["Usuario (cédula)", esc(info.username || e.id_number || "—")]);
    rows.push(["PIN actual", info.must_change ? "0000 (genérico)" : "Personal (oculto)"]);
    rows.push(["Último ingreso", info.last_login_at ? esc(info.last_login_at) : "—"]);
    rows.push(["Sesiones abiertas", String(info.sessions ?? 0)]);
    rows.push(["Intentos fallidos", String(info.failed_attempts ?? 0)]);
  }
  return rows.map(r => `<tr><td>${r[0]}</td><td>${r[1]}</td></tr>`).join("");
}

async function openAccessModal(empId) {
  if (!state.employees.some(x => x.id === empId)) return;
  state.accessEmployeeId = empId;
  await refreshAccessModal();
  $("#accessModal").classList.remove("hidden");
}

async function refreshAccessModal() {
  const empId = state.accessEmployeeId;
  const e = state.employees.find(x => x.id === empId);
  if (!e) return;
  let info;
  try {
    info = await api(`/api/employees/${empId}/access`);
  } catch (err) {
    showAlert(err.message, "error");
    return;
  }
  $("#accessIntro").textContent = `${e.full_name} · Cédula (usuario): ${formatThousands(info.username || e.id_number || "") || "sin cédula"} · Estado del empleado: ${e.status}`;
  $("#accessInfo").innerHTML = accessInfoRows(e, info);
  const notice = $("#accessNotice");
  notice.classList.add("hidden");
  const box = $("#accessButtons");
  const pinBox = $("#accessPinBox");
  if (pinBox) pinBox.classList.toggle("hidden", info.status === "sin" || e.status !== "Activo" || info.is_active === false);
  if (info.status === "sin") {
    notice.textContent = "Al crear el acceso se asigna el PIN genérico 0000, que el empleado deberá cambiar en su primer ingreso desde su celular. Con PIN 0000 no puede marcar asistencia.";
    notice.classList.remove("hidden");
    box.innerHTML = `<button class="btn success" onclick="employeeAccessAction('create')">Crear acceso</button>`;
    return;
  }
  if (info.must_change) {
    notice.textContent = "El empleado aún no ha entrado desde su celular. El PIN actual es 0000 (genérico); al entrar deberá cambiarlo. Con PIN 0000 no puede marcar asistencia. Si el empleado no tiene celular ni datos, asígnale aquí un PIN personal para que marque en la estación fija con cédula + PIN.";
    notice.classList.remove("hidden");
  }
  if (info.blocked) {
    notice.textContent = "La cuenta está bloqueada. Puedes desbloquearla o restablecer el PIN a 0000.";
    notice.classList.remove("hidden");
  }
  box.innerHTML = `
    <button class="btn small secondary" onclick="employeeAccessAction('reset')">Restablecer PIN a 0000</button>
    <button class="btn small secondary" onclick="employeeAccessAction('unlock')">Desbloquear</button>
    <button class="btn small secondary" onclick="employeeAccessAction('close-sessions')">Cerrar sesiones</button>
    ${info.is_active
      ? `<button class="btn small danger" onclick="employeeAccessAction('deactivate')">Desactivar acceso</button>`
      : `<button class="btn small success" onclick="employeeAccessAction('activate')">Activar acceso</button>`}
  `;
}

async function employeeAccessAction(action) {
  const empId = state.accessEmployeeId;
  if (!empId) return;
  const labels = {
    create: ["Se creó el acceso con PIN genérico 0000.", "success"],
    reset: ["PIN restablecido a 0000. El empleado deberá cambiarlo al entrar.", "success"],
    unlock: ["Cuenta desbloqueada.", "success"],
    "close-sessions": ["Se cerraron las sesiones abiertas del empleado.", "info"],
    deactivate: ["Acceso desactivado.", "info"],
    activate: ["Acceso activado.", "success"]
  };
  const url = action === "create"
    ? `/api/employees/${empId}/access`
    : `/api/employees/${empId}/access/${action}`;
  try {
    await api(url, { method: "POST", body: {} });
    const [msg, type] = labels[action] || ["Listo.", "info"];
    showAlert(msg, type);
    await loadEmployees();
    await refreshAccessModal();
  } catch (err) {
    showAlert(err.message, "error");
  }
}

async function employeeAccessSetPin() {
  const empId = state.accessEmployeeId;
  const input = $("#accessPinInput");
  const pin = String((input && input.value) || "").trim();
  if (!/^\d{4}$/.test(pin)) {
    showAlert("El PIN debe tener exactamente 4 números.", "error");
    return;
  }
  try {
    await api(`/api/employees/${empId}/access/set-pin`, { method: "POST", body: { pin } });
    if (input) input.value = "";
    showAlert("PIN personal asignado. El empleado ya puede marcar en la estación fija con cédula + PIN, sin cambiar el PIN desde un celular.", "success");
    await refreshAccessModal();
  } catch (err) {
    showAlert(err.message, "error");
  }
}

/* ---------------- cuentas de administracion ---------------- */
async function loadAdminUsers() {
  const tbody = $("#adminUsersTable");
  if (!tbody) return;
  try {
    const rows = await api("/api/admin-users");
    state.adminUsers = rows;
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty">No hay cuentas de administración.</td></tr>`;
      return;
    }
    tbody.innerHTML = rows.map(u => {
      const me = state.currentUser && state.currentUser.id === u.id;
      const status = u.blocked
        ? `<span class="badge inactive">Bloqueado</span>`
        : `<span class="badge active">Activo</span>`;
      const resetBtn = `<button class="btn small secondary" onclick="openResetAdminModal(${u.id})">Restablecer clave</button>`;
      const blockBtn = me
        ? `<span class="hint">Tu cuenta</span>`
        : (u.blocked
          ? `<button class="btn small success" onclick="setAdminBlocked(${u.id}, false)">Desbloquear</button>`
          : `<button class="btn small danger" onclick="setAdminBlocked(${u.id}, true)">Bloquear</button>`);
      const action = `${resetBtn} ${blockBtn}`;
      return `<tr>
        <td><b>${esc(u.username)}</b></td>
        <td>${esc(u.display_name || "")}</td>
        <td>${esc(u.role_label || u.role)}</td>
        <td>${status}</td>
        <td>${u.last_login_at ? esc(u.last_login_at) : "—"}</td>
        <td>${action}</td>
      </tr>`;
    }).join("");
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty">${esc(err.message)}</td></tr>`;
  }
}

async function createAdminUser() {
  const username = $("#admNewUser").value.trim();
  const display = $("#admNewName").value.trim();
  const role = $("#admNewRole").value;
  const password = $("#admNewPass").value || "12345678";
  if (!username) {
    showAlert("Escribe el usuario.", "error");
    return;
  }
  if (password.length < 8) {
    showAlert("La contraseña debe tener al menos 8 caracteres.", "error");
    return;
  }
  try {
    await api("/api/admin-users", {
      method: "POST",
      body: { username, display_name: display || username, role, password }
    });
    showAlert("Cuenta de administración creada.", "success");
    $("#admNewUser").value = "";
    $("#admNewName").value = "";
    $("#admNewPass").value = "12345678";
    await loadAdminUsers();
  } catch (err) {
    showAlert(err.message, "error");
  }
}

function openResetAdminModal(id) {
  const u = (state.adminUsers || []).find(x => x.id === id);
  if (!u) return;
  state.resetAdminId = id;
  $("#resetPassIntro").textContent =
    `Cuenta: ${u.display_name || u.username} (${u.username}) · Rol: ${u.role_label || u.role}`;
  $("#resetPassInput").value = "12345678";
  $("#resetPassNotice").classList.add("hidden");
  $("#resetPassModal").classList.remove("hidden");
  setTimeout(() => $("#resetPassInput").focus(), 40);
}

function closeResetAdminModal() {
  $("#resetPassModal").classList.add("hidden");
  state.resetAdminId = null;
}

async function saveResetAdminPassword() {
  const id = state.resetAdminId;
  const notice = $("#resetPassNotice");
  const password = $("#resetPassInput").value;
  notice.classList.add("hidden");
  if (!id) return;
  if (password.length < 8) {
    notice.textContent = "La contraseña debe tener al menos 8 caracteres.";
    notice.classList.remove("hidden");
    return;
  }
  const btn = $("#resetPassSave");
  btn.disabled = true;
  try {
    await api(`/api/admin-users/${id}/reset-password`, { method: "POST", body: { password } });
    const isSelf = state.currentUser && state.currentUser.id === id;
    closeResetAdminModal();
    if (isSelf) {
      showAlert("Contraseña restablecida. Inicia sesión de nuevo con la nueva contraseña.", "success");
      setCurrentUser(null);
      showLogin();
      return;
    }
    showAlert("Contraseña restablecida y sesiones cerradas.", "success");
    await loadAdminUsers();
  } catch (err) {
    notice.textContent = err.message;
    notice.classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
}

async function setAdminBlocked(id, blocked) {
  const msg = blocked
    ? "¿Bloquear esta cuenta? La persona no podrá iniciar sesión."
    : "¿Desbloquear esta cuenta?";
  if (!confirm(msg)) return;
  try {
    await api(`/api/admin-users/${id}/${blocked ? "block" : "unblock"}`, { method: "POST", body: {} });
    showAlert(blocked ? "Cuenta bloqueada." : "Cuenta desbloqueada.", "info");
    await loadAdminUsers();
  } catch (err) {
    showAlert(err.message, "error");
  }
}

async function refreshCargoOptions() {
  try {
    const cargos = await api("/api/positions");
    const filter = $("#empCargo");
    const prevFilter = filter.value;
    filter.innerHTML = `<option value="">Todos los cargos</option>` +
      cargos.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
    filter.value = prevFilter;
    const form = $("#empPosition");
    const prevCargo = form.value;
    form.innerHTML = `<option value="">Selecciona el cargo</option>` +
      cargos.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
    form.value = prevCargo;
  } catch (e) { /* silencioso */ }
}

async function loadSalaryTable() {
  try {
    state.salaryTable = await api("/api/salary-table");
    renderSalaryTable(state.salaryTable);
  } catch (e) { /* silencioso */ }
}

function renderSalaryTable(rows) {
  const tbody = $("#salaryTableBody");
  if (!tbody) return;
  tbody.innerHTML = rows.map(r => `<tr>
    <td><b>${esc(r.label)}</b></td>
    <td>${esc(r.hours)}</td>
    <td class="num">${fmtMoney2(r.daily)}</td>
    <td class="num">${fmtMoney2(r.quarter)}</td>
    <td class="num">${fmtMoney2(r.monthly)}</td>
    <td class="num">${fmtMoney2(r.transport_daily)}</td>
    <td class="num">${fmtMoney2(r.transport_quarter)}</td>
    <td class="num">${fmtMoney2(r.transport_monthly)}</td>
    <td class="num">${fmtMoney2(r.bonus_monthly || 0)}</td>
    <td class="num">${fmtMoney2((r.health_daily || 0) * 30 + (r.pension_daily || 0) * 30)}</td>
    <td class="num"><b>${fmtMoney2(r.quarter_total)}</b></td>
    <td class="num"><b>${fmtMoney2(r.month_total)}</b></td>
    <td class="num"><b>${fmtMoney2(r.net_monthly)}</b></td>
  </tr>`).join("");
}

async function loadPayrollValues() {
  try {
    state.payrollInfo = await api("/api/payroll-values");
  } catch (e) { /* silencioso */ }
  updatePayrollLabels();
  return state.payrollInfo;
}

function updatePayrollLabels() {
  const pv = payrollValuesFor();
  const empHint = $("#empBonusHint");
  if (empHint) empHint.textContent = `El bono de ${fmtMoney(pv.bonus_monthly)}/mes se asigna según la ficha de cada empleado; si no aplica, deja 0 en el bono (valores de ${pv.source_year}).`;
  const calcHint = $("#salaryCalcHint");
  if (calcHint) {
    calcHint.innerHTML = `Planta = mínimo legal (${fmtMoney2(pv.min_monthly_salary)}/mes) + auxilio de transporte (${fmtMoney2(pv.transport_monthly)}/mes) + bono no prestacional (${fmtMoney2(pv.bonus_monthly)}/mes). Salud y pensión (4% + 4%) se calculan solo sobre el mínimo (${fmtMoney2(pv.health_monthly + pv.pension_monthly)}/mes). Periodo de prueba = tarifa diaria del cargo (auxiliar ${fmtMoney2(pv.probation_aux_daily)}, conductor ${fmtMoney2(pv.probation_driver_daily)}, Aux. Bodega Antiguo ${fmtMoney2(pv.probation_legacy_daily)}), sin auxilio, sin bono y sin aportes. Valores del año ${pv.source_year}.`;
  }
  const plantHint = $("#plantPayHint");
  if (plantHint) {
    plantHint.innerHTML = `Personal de planta: <b>${fmtMoney2(pv.plant_daily_total)}/día</b> con bono (${fmtMoney2(pv.min_daily_salary)} + ${fmtMoney2(pv.transport_daily)} + bono ${fmtMoney2(pv.bonus_daily)}) o <b>${fmtMoney2(pv.min_daily_salary + pv.transport_daily)}/día</b> sin bono. En periodo de prueba se descuenta la tarifa diaria del cargo (${fmtMoney2(pv.probation_aux_daily)} / ${fmtMoney2(pv.probation_driver_daily)} / Aux. Bodega Antiguo ${fmtMoney2(pv.probation_legacy_daily)}). Salud y pensión (4% + 4%) se descuentan solo sobre el mínimo. El bono no es prestacional. Valores del año ${pv.source_year}.`;
  }
  const chip = $("#chipPlantDaily");
  if (chip) chip.textContent = `Planta ${fmtMoney2(pv.plant_daily_total)}/día c/ bono · ${fmtMoney2(pv.min_daily_salary + pv.transport_daily)} sin bono`;
  const festiveChip = $("#chipFestive");
  if (festiveChip) festiveChip.textContent = `Dominical ${fmtMoney2(pv.festive_bonus_plant)}`;
  const probChip = $("#chipProbation");
  if (probChip) {
    probChip.textContent = `Prueba ${fmtMoney2(pv.probation_aux_daily)} / ${fmtMoney2(pv.probation_driver_daily)} · Aux. Bodega Antiguo ${fmtMoney2(pv.probation_legacy_daily)}`;
  }
}

function setPvNotice(msg, isError) {
  const el = $("#pvNotice");
  if (!el) return;
  if (!msg) {
    el.classList.add("hidden");
    el.textContent = "";
    return;
  }
  el.textContent = msg;
  el.classList.remove("hidden");
  el.classList.toggle("error", !!isError);
}

function renderPayrollValuesTable() {
  const tbody = $("#payrollValuesBody");
  if (!tbody) return;
  const info = state.payrollInfo || { values: [], current_year: new Date().getFullYear(), current: payrollValuesFor() };
  const rows = (info.values || []).slice().sort((a, b) => Number(a.year) - Number(b.year));
  const cur = Number(info.current_year || 0);
  const curSource = (info.current || {}).source_year || cur;
  const hint = $("#payrollValuesHint");
  if (hint) {
    hint.innerHTML = `Los valores se usan automáticamente en la nómina y descuentos de los meses del año configurado. Si un año no está configurado, se usan los del último año anterior configurado. Hoy es ${cur} y se usan los valores de ${curSource}. Cambiar valores de un año ya usado recalcula los resúmenes de ese año. Para el año nuevo: elija el año, ajuste los valores, guarde y luego pulse <b>Aplicar a empleados</b> (actualiza planta y periodo de prueba). Pueden editar los valores las cuentas de administración (Administrador y Usuarios).`;
  }
  const can = !!state.currentUser && (state.currentUser.role === "superadmin" || state.currentUser.role === "administrador");
  tbody.innerHTML = rows.map(r => `<tr>
    <td><b>${r.year}</b>${Number(r.year) === cur ? ' <span class="badge active">Año actual</span>' : ''}${Number(r.year) > cur ? ' <span class="badge gold">Próximo</span>' : ''}</td>
    <td class="num">${fmtMoney2(r.min_monthly_salary)}</td>
    <td class="num">${fmtMoney2(r.transport_monthly)}</td>
    <td class="num">${fmtMoney2(r.bonus_monthly)}</td>
    <td class="num">${fmtMoney2(r.festive_bonus_plant)}</td>
    <td class="num">${fmtMoney2(r.probation_aux_daily)}</td>
    <td class="num">${fmtMoney2(r.probation_driver_daily)}</td>
    <td class="num">${fmtMoney2(r.probation_legacy_daily)}</td>
    <td>${r.updated_at ? esc(String(r.updated_at).slice(0, 16)) : "—"}${r.updated_by_name ? `<div class="hint" style="margin:0">${esc(r.updated_by_name)}</div>` : ""}</td>
    <td><button class="btn small secondary" type="button" onclick="editPayrollYear(${r.year})">Editar</button>${can ? ` <button class="btn small success" type="button" onclick="openPayrollApply(${r.year})">Aplicar a empleados</button>` : ""}</td>
  </tr>`).join("") || `<tr><td colspan="10" class="empty">Sin valores configurados.</td></tr>`;
}

function fillPayrollYearForm(year) {
  const info = state.payrollInfo || {};
  const row = (info.values || []).find(r => Number(r.year) === Number(year));
  const eff = payrollValuesFor(`${year}-01-01`);
  $("#pvMinMonthly").value = row ? row.min_monthly_salary : eff.min_monthly_salary;
  $("#pvTransport").value = row ? row.transport_monthly : eff.transport_monthly;
  $("#pvBonus").value = row ? row.bonus_monthly : eff.bonus_monthly;
  $("#pvFestive").value = row ? row.festive_bonus_plant : eff.festive_bonus_plant;
  $("#pvProbAux").value = row ? row.probation_aux_daily : eff.probation_aux_daily;
  $("#pvProbDriver").value = row ? row.probation_driver_daily : eff.probation_driver_daily;
  const legacyEl = $("#pvProbLegacy");
  if (legacyEl) legacyEl.value = row ? (row.probation_legacy_daily ?? eff.probation_legacy_daily) : eff.probation_legacy_daily;
  const hint = $("#pvFormHint");
  if (hint) {
    hint.innerHTML = row
      ? `El año ${year} ya está configurado${row.updated_by_name ? " (última edición: " + esc(row.updated_by_name) + " · " + esc(String(row.updated_at || "").slice(0, 16)) + ")" : ""}. Cambiar sus valores recalcula los resúmenes de ese año.`
      : `El año ${year} no está configurado. Se muestran los valores efectivos heredados de ${eff.source_year}; guarda para dejarlos propios de ${year}.`;
  }
}

async function openPayrollValuesModal() {
  const role = state.currentUser ? state.currentUser.role : "";
  if (!state.currentUser || !["superadmin", "administrador"].includes(role)) {
    showAlert("Inicia sesión con una cuenta de administración (Administrador o Usuarios) para configurar los valores de nómina.", "error");
    return;
  }
  const modal = $("#payrollValuesModal");
  if (!modal) return;
  // Refresca siempre al abrir: evita mostrar la tabla vacía si se abrió
  // justo después de iniciar sesión antes de que cargara la configuración.
  await loadPayrollValues();
  const info = state.payrollInfo || { year_min: 2026, year_max: 2040, current_year: new Date().getFullYear(), values: [] };
  const sel = $("#pvYear");
  if (sel && !sel.options.length) {
    for (let y = info.year_min; y <= info.year_max; y++) {
      const opt = document.createElement("option");
      opt.value = String(y);
      opt.textContent = String(y);
      sel.appendChild(opt);
    }
  }
  const currentYear = Number(info.current_year || new Date().getFullYear());
  const nextYear = currentYear + 1 <= info.year_max ? currentYear + 1 : currentYear;
  if (sel) sel.value = String(nextYear);
  renderPayrollValuesTable();
  fillPayrollYearForm(nextYear);
  setPvNotice("");
  modal.classList.remove("hidden");
}

function closePayrollValuesModal() {
  const modal = $("#payrollValuesModal");
  if (modal) modal.classList.add("hidden");
}

function editPayrollYear(year) {
  const sel = $("#pvYear");
  if (sel) sel.value = String(year);
  fillPayrollYearForm(year);
  setPvNotice("");
  const f = $("#pvMinMonthly");
  if (f) f.focus();
}

async function savePayrollValuesFromForm() {
  const year = Number($("#pvYear").value);
  const payload = {
    year: year,
    min_monthly_salary: Number($("#pvMinMonthly").value || 0),
    transport_monthly: Number($("#pvTransport").value || 0),
    bonus_monthly: Number($("#pvBonus").value || 0),
    festive_bonus_plant: Number($("#pvFestive").value || 0),
    probation_aux_daily: Number($("#pvProbAux").value || 0),
    probation_driver_daily: Number($("#pvProbDriver").value || 0),
    probation_legacy_daily: Number((($("#pvProbLegacy") || {}).value) || 0)
  };
  if (!(payload.min_monthly_salary > 0)) {
    setPvNotice("El SMLMV mensual debe ser mayor que cero.", true);
    return;
  }
  if (!(payload.probation_aux_daily > 0) || !(payload.probation_driver_daily > 0)
      || !(payload.probation_legacy_daily > 0)) {
    setPvNotice("Las tarifas diarias de periodo de prueba (incluida Aux. Bodega Antiguo) deben ser mayores que cero.", true);
    return;
  }
  if ([payload.transport_monthly, payload.bonus_monthly, payload.festive_bonus_plant].some(v => !(v >= 0))) {
    setPvNotice("Los valores no pueden ser negativos.", true);
    return;
  }
  const exists = (state.payrollInfo && state.payrollInfo.values || []).some(r => Number(r.year) === year);
  if (exists) {
    const ok = await askConfirm({
      title: "Reemplazar valores del año",
      html: `<p>El año <b>${year}</b> ya tiene valores configurados. ¿Deseas reemplazarlos?</p>`,
      okText: "Sí, guardar"
    });
    if (!ok) return;
  }
  const btn = $("#btnSavePayrollValues");
  btn.disabled = true;
  btn.textContent = "Guardando…";
  try {
    await api("/api/payroll-values", { method: "POST", body: payload });
    await loadPayrollValues();
    await loadSalaryTable();
    renderPayrollValuesTable();
    fillPayrollYearForm(year);
    setPvNotice(`Valores de ${year} guardados. Pulsa "Aplicar a empleados" en la tabla para actualizar las fichas de los empleados activos de planta.`, false);
    showAlert(`Valores de nómina de ${year} guardados.`, "success");
    updatePayrollLabels();
    if (state.currentTab === "reports") await loadSummary();
  } catch (err) {
    setPvNotice(err.message, "error");
    showAlert(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Guardar valores";
  }
}

async function openPayrollApply(year) {
  try {
    const res = await api("/api/payroll-values/apply", { method: "POST", body: { year: year, preview: true } });
    state.payrollApplyYear = year;
    const pv = res.values;
    const pending = Number(res.pending || 0);
    const plantCount = (res.employees || []).filter(c => c.group !== "prueba").length;
    const probCount = (res.employees || []).filter(c => c.group === "prueba").length;
    $("#payrollApplyTitle").textContent = `Aplicar valores ${year} a empleados activos`;
    $("#payrollApplySummary").innerHTML = `<div class="hint" style="margin-bottom:8px">
      Se actualizarán <b>${pending}</b> de ${res.count} empleados activos (${plantCount} de planta y ${probCount} de periodo de prueba).
      Planta: sueldo diario <b>${fmtMoney2(pv.min_daily_salary)}</b>, auxilio <b>${fmtMoney2(pv.transport_monthly)}</b> y bono <b>${fmtMoney2(pv.bonus_monthly)}</b> (los de bono 0 lo conservan).
      Periodo de prueba: auxiliar <b>${fmtMoney2(pv.probation_aux_daily)}/día</b>, conductor <b>${fmtMoney2(pv.probation_driver_daily)}/día</b> y Aux. Bodega Antiguo <b>${fmtMoney2(pv.probation_legacy_daily)}/día</b> (sin auxilio ni bono).
      Los meses de años anteriores siguen usando los valores y tarifas de su propio año.
    </div>`;
    const cell = (oldv, newv) => oldv == null
      ? "— → <b>" + fmtMoney2(newv) + "</b>"
      : (Math.abs(Number(oldv) - Number(newv)) < 0.005 ? fmtMoney2(oldv) : fmtMoney2(oldv) + " → <b>" + fmtMoney2(newv) + "</b>");
    $("#payrollApplyBody").innerHTML = (res.employees || []).map(c => {
      const isProb = c.group === "prueba";
      const bonusCell = isProb
        ? '<span class="hint">No aplica</span>'
        : ((Number(c.new_bonus_monthly) === 0 && c.old_bonus_monthly != null && Number(c.old_bonus_monthly) === 0)
          ? fmtMoney2(0) + ' <span class="hint">(conserva)</span>'
          : cell(c.old_bonus_monthly, c.new_bonus_monthly));
      return `<tr>
        <td><b>${esc(c.full_name)}</b><div class="hint" style="margin:0">${esc(c.code)}</div></td>
        <td>${esc(c.position)}${isProb ? ' <span class="badge gold">Prueba</span>' : ''}</td>
        <td class="num">${fmtNum(c.workday_hours)} h</td>
        <td>${cell(c.old_daily_salary, c.new_daily_salary)}</td>
        <td>${isProb ? '<span class="hint">—</span>' : cell(c.old_transport_allowance, c.new_transport_allowance)}</td>
        <td>${bonusCell}</td>
      </tr>`;
    }).join("") || `<tr><td colspan="6" class="empty">No hay empleados activos.</td></tr>`;
    const btn = $("#payrollApplyConfirm");
    btn.disabled = pending === 0;
    btn.textContent = pending ? `Aplicar a ${pending} empleado(s)` : "Sin cambios por aplicar";
    $("#payrollApplyModal").classList.remove("hidden");
  } catch (err) {
    showAlert(err.message, "error");
  }
}

function closePayrollApply() {
  const modal = $("#payrollApplyModal");
  if (modal) modal.classList.add("hidden");
  state.payrollApplyYear = null;
}

async function confirmPayrollApply() {
  const year = state.payrollApplyYear;
  if (!year) return;
  const btn = $("#payrollApplyConfirm");
  btn.disabled = true;
  btn.textContent = "Aplicando…";
  try {
    const res = await api("/api/payroll-values/apply", { method: "POST", body: { year: year, preview: false } });
    closePayrollApply();
    showAlert(`Valores ${year} aplicados a ${res.updated} empleado(s) activo(s) de planta.`, "success");
    await loadPayrollValues();
    await loadSalaryTable();
    await loadEmployees();
    await loadDashboard();
    if (state.currentTab === "reports") await loadSummary();
    if (state.currentTab === "probation") await loadProbationTab();
  } catch (err) {
    showAlert(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Aplicar a empleados";
  }
}

async function loadActiveEmployeesForSelects() {
  try {
    const all = await api("/api/employees?status=Activo");
    state.activeEmployees = all;
    const opts = all.map(e => `<option value="${e.id}">${esc(e.full_name)}</option>`).join("");
    ["permEmployee", "bonusEmployee", "festiveEmployee", "bpEmp"].forEach(id => {
      const el = document.getElementById(id);
      if (!el) return;
      const prev = el.value;
      el.innerHTML = opts;
      if (prev) el.value = prev;
    });
  } catch (e) { /* silencioso */ }
}

function openEmployeeForm(emp) {
  $("#empFormCard").classList.remove("hidden");
  $("#empFormTitle").textContent = emp ? "Editar empleado" : "Nuevo empleado";
  $("#empId").value = emp ? emp.id : "";
  $("#empCode").value = emp ? formatThousands(emp.code || "") : "";
  $("#empName").value = emp ? emp.full_name : "";
  $("#empPosition").value = emp ? (emp.position || "") : "";
  $("#empHire").value = emp ? (emp.hire_date || "") : "";
  $("#empIdNumber").value = emp ? formatThousands(emp.id_number || "") : "";
  $("#empPhone").value = emp ? (emp.phone || "") : "";
  $("#empEmergency").value = emp ? (emp.emergency_contact || "") : "";
  $("#empEmergencyPhone").value = emp ? (emp.emergency_phone || "") : "";
  $("#empEps").value = emp ? (emp.eps || "") : "";
  $("#empPensionFund").value = emp ? (emp.pension_fund || "") : "";
  $("#empNotes").value = emp ? (emp.notes || "") : "";
  $("#empEntry").value = emp ? (emp.entry_time || "07:00") : "07:00";
  $("#empDaily").value = emp ? (emp.daily_salary ?? "") : "";
  $("#empTransport").value = emp ? (emp.transport_allowance ?? "") : "";
  $("#empExit").value = emp ? (emp.exit_time || "") : "";
  $("#empWorkDays").value = emp ? (emp.work_days || "L-S") : "L-S";
  $("#empMeal").value = emp ? (emp.meal_minutes ?? 60) : 60;
  const hirePv = payrollValuesFor(emp ? (emp.hire_date || state.today) : state.today);
  $("#empBonus").value = emp ? (emp.bonus_monthly ?? hirePv.bonus_monthly) : hirePv.bonus_monthly;
  applyRoleSalary();
  $("#empHours").value = emp && emp.workday_hours
    ? String(Math.round(Number(emp.workday_hours))) : $("#empHours").value;
  const promoWrap = $("#empPromotionWrap");
  if (promoWrap) {
    const showPromo = !!(emp && (emp.pay_group === "planta" || emp.promotion_date));
    promoWrap.classList.toggle("hidden", !showPromo);
    $("#empPromotionDate").value = emp && emp.promotion_date ? emp.promotion_date : "";
  }
  applyRoleSalary();
  $("#empFormCard").scrollIntoView({ behavior: "smooth", block: "start" });
}

function probationRoleFor(position) {
  const key = String(position || "").trim().toLowerCase();
  return Object.keys(PROBATION_ROLES).find(r => r.toLowerCase() === key) || null;
}

function salaryRowFor(position, hours) {
  const role = probationRoleFor(position);
  if (role) {
    return (state.salaryTable || []).find(r => String(r.key) === "probation:" + role) || null;
  }
  const key = Number(hours) === 8 ? "planta_8" : "planta_12";
  return (state.salaryTable || []).find(r => String(r.key) === key) || null;
}

function applyRoleSalary() {
  const position = $("#empPosition").value;
  const hint = $("#empRoleHint");
  const hoursEl = $("#empHours");
  if (!hint || !hoursEl) return;
  const role = probationRoleFor(position);
  // En periodo de prueba la jornada es 12 h; en planta se elige 8 o 12.
  hoursEl.disabled = !!role;
  if (role) hoursEl.value = "12";
  const hours = Number(hoursEl.value || 12);
  const hireDate = ($("#empHire") && $("#empHire").value) || state.today;
  const pv = payrollValuesFor(hireDate);
  let daily, transportMonthly, hoursText, hourly;
  if (role) {
    daily = probationRateFor(role, hireDate);
    transportMonthly = 0;
    hoursText = "12 h";
    hourly = daily / 12;
  } else {
    daily = Number(pv.min_daily_salary || 0);
    transportMonthly = Number(pv.transport_monthly || 0);
    hoursText = hours + " h";
    hourly = hours ? daily / hours : 0;
  }
  const transport = transportMonthly > 0
    ? ` + auxilio ${fmtMoney2(transportMonthly)}/mes`
    : " (sin auxilio de transporte)";
  const yearText = pv.source_year || pv.year || "";
  hint.textContent = `Sueldo sugerido para este cargo (${yearText}): ${fmtMoney2(daily)}/día${transport} (puedes cambiarlo arriba). ` +
    `Jornada ${hoursText} (valor hora ${fmtMoney2(hourly)}).` +
    (role ? ` Periodo de prueba: el pase a ${PROBATION_ROLES[role].normal} se hace manualmente en la nómina de prueba.` : "");
  if (!$("#empId").value) {
    $("#empDaily").value = daily;
    $("#empTransport").value = transportMonthly;
  }
  hint.classList.remove("hidden");
}

function editEmployee(id) {
  const emp = (state.employees || []).find(e => Number(e.id) === Number(id));
  if (emp) openEmployeeForm(emp);
}

async function saveEmployee() {
  const id = $("#empId").value;
  const body = {
    code: digitsOnly($("#empCode").value) || null,
    full_name: $("#empName").value.trim(),
    position: $("#empPosition").value.trim() || null,
    workday_hours: Number($("#empHours").value || 12),
    entry_time: $("#empEntry").value || "07:00",
    daily_salary: $("#empDaily").value === "" ? null : Number($("#empDaily").value),
    transport_allowance: $("#empTransport").value === "" ? null : Number($("#empTransport").value),
    exit_time: $("#empExit").value || null,
    work_days: $("#empWorkDays").value,
    meal_minutes: Number($("#empMeal").value || 0),
    bonus_monthly: $("#empBonus").value === "" ? null : Number($("#empBonus").value),
    hire_date: $("#empHire").value || null,
    id_number: digitsOnly($("#empIdNumber").value) || null,
    phone: $("#empPhone").value.trim() || null,
    emergency_contact: $("#empEmergency").value.trim() || null,
    emergency_phone: $("#empEmergencyPhone").value.trim() || null,
    eps: $("#empEps").value.trim() || null,
    pension_fund: $("#empPensionFund").value.trim() || null,
    notes: $("#empNotes").value.trim() || null
  };
  const promoWrap = $("#empPromotionWrap");
  const promoDate = $("#empPromotionDate") ? $("#empPromotionDate").value : "";
  if (promoDate && promoWrap && !promoWrap.classList.contains("hidden")) {
    body.promotion_date = promoDate;
  }
  if (!body.full_name) { showAlert("El nombre es obligatorio", "error"); return; }
  if (!body.position) { showAlert("Selecciona el cargo", "error"); return; }
  try {
    if (id) {
      await api("/api/employees/" + id, { method: "PUT", body: body });
      showAlert("Empleado actualizado", "success");
    } else {
      await api("/api/employees", { method: "POST", body: body });
      showAlert("Empleado creado", "success");
    }
    $("#empFormCard").classList.add("hidden");
    await loadEmployees();
  } catch (err) {
    showAlert(err.message, "error");
  }
}

async function loadSettlementPreviewInto(box, empId) {
  if (!box) return null;
  box.classList.add("hidden");
  box.innerHTML = "";
  try {
    const prev = await api(`/api/employees/${empId}/settlement-preview`);
    const total = Number((prev && prev.total) || 0);
    if (total > 0) {
      const items = (prev.loans || []).map(l =>
        `${esc(l.concept)}: ${fmtMoney(l.balance)}`).join(" · ");
      box.innerHTML = `Préstamos activos: ${items}. Total que pasará como <b>saldo a liquidación</b>: ` +
        `<b>${fmtMoney(total)}</b>. El descuento por nómina se detiene y el saldo queda registrado en la pestaña Retirados.`;
    } else {
      box.textContent = "Sin saldo de préstamos pendiente para liquidación.";
    }
    box.classList.remove("hidden");
    return prev;
  } catch (e) {
    return null;
  }
}

function openDeactivateModal(id) {
  const emp = (state.employees || []).find(x => x.id === id);
  if (!emp) return;
  state.deactivateEmployeeId = id;
  $("#deactivateIntro").textContent =
    `${emp.full_name} (${emp.position || "sin cargo"}) pasará a estado Inactivo. Se conservará todo su historial.`;
  $("#deactivateReason").value = "Retiro voluntario";
  $("#deactivateOther").value = "";
  $("#deactivateOtherWrap").classList.add("hidden");
  const today = localIsoDate();
  const dateInput = $("#deactivateDate");
  dateInput.max = today;
  dateInput.value = state.today || today;
  $("#deactivateNotice").classList.add("hidden");
  const settleBox = $("#deactivateSettlement");
  if (settleBox) {
    settleBox.classList.add("hidden");
    settleBox.textContent = "Consultando préstamos activos…";
    settleBox.classList.remove("hidden");
    loadSettlementPreviewInto(settleBox, id);
  }
  $("#deactivateModal").classList.remove("hidden");
}

function closeDeactivateModal() {
  $("#deactivateModal").classList.add("hidden");
  state.deactivateEmployeeId = null;
}

function updateDeactivateOther() {
  const isOther = $("#deactivateReason").value === "Otro";
  $("#deactivateOtherWrap").classList.toggle("hidden", !isOther);
}

async function confirmDeactivateEmployee() {
  const id = state.deactivateEmployeeId;
  const notice = $("#deactivateNotice");
  notice.classList.add("hidden");
  if (!id) return;
  const selected = $("#deactivateReason").value;
  const other = $("#deactivateOther").value.trim();
  const reason = selected === "Otro" ? other : selected;
  const date = $("#deactivateDate").value;
  const today = localIsoDate();
  if (!reason) {
    notice.textContent = "Escribe el motivo de la baja.";
    notice.classList.remove("hidden");
    return;
  }
  if (!date) {
    notice.textContent = "Selecciona la fecha de baja.";
    notice.classList.remove("hidden");
    return;
  }
  if (date > today) {
    notice.textContent = "La fecha de baja no puede ser futura.";
    notice.classList.remove("hidden");
    return;
  }
  const btn = $("#deactivateConfirm");
  btn.disabled = true;
  try {
    const res = await api("/api/employees/" + id + "/deactivate", {
      method: "POST", body: { reason, termination_date: date }
    });
    closeDeactivateModal();
    const extra = res && Number(res.settlement_total || 0) > 0
      ? ` · Saldo a liquidación por préstamos: ${fmtMoney(res.settlement_total)}` : "";
    showAlert("Empleado marcado como Inactivo (se conserva el historial)" + extra, "success");
    await loadEmployees();
    if (state.currentTab === "retirados") await loadRetired();
  } catch (err) {
    notice.textContent = err.message;
    notice.classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
}

/* Reincorporación: conserva la ficha y crea una nueva vinculación desde la fecha de reingreso. */
async function openRehireModal(id) {
  let emp = (state.retired || []).find(x => Number(x.id) === Number(id))
    || (state.employees || []).find(x => Number(x.id) === Number(id));
  if (!emp) return;
  if (emp.settlement_total === undefined || emp.last_end === undefined) {
    try {
      const all = await api("/api/retired");
      state.retired = all || [];
      const found = (all || []).find(x => Number(x.id) === Number(id));
      if (found) emp = found;
    } catch (e) { /* usa los datos disponibles */ }
  }
  state.rehireEmployeeId = Number(id);
  const lastEnd = emp.last_end || emp.termination_date || "";
  let minDate = "";
  if (lastEnd) {
    const d = new Date(lastEnd + "T12:00:00");
    d.setDate(d.getDate() + 1);
    minDate = localIsoDate(d);
  }
  state.rehireMinDate = minDate;
  $("#rehireIntro").textContent =
    `Reincorporar a ${emp.full_name || "empleado"} (${emp.position || "sin cargo"}).`;
  const settle = Number(emp.settlement_total || 0);
  const reason = emp.last_end_reason || emp.termination_reason || "";
  $("#rehireInfo").innerHTML = `
    <tr><td>Último retiro</td><td><b>${esc(lastEnd || "—")}</b>${reason ? " · " + esc(reason) : ""}</td></tr>
    <tr><td>Cargo / grupo</td><td>${esc(emp.position || "—")} · ${esc(emp.pay_group || "—")}</td></tr>
    <tr><td>Saldo a liquidación de préstamos</td><td>${settle > 0
      ? `<b>${fmtMoney(settle)}</b> (queda en el préstamo anterior; la nueva vinculación inicia sin esa deuda)`
      : "Sin saldo pendiente"}</td></tr>`;
  const dateInput = $("#rehireDate");
  const today = localIsoDate();
  dateInput.min = minDate || "";
  dateInput.value = (minDate && minDate > today) ? minDate : today;
  const notice = $("#rehireNotice");
  notice.classList.add("hidden");
  notice.textContent = "";
  $("#rehireModal").classList.remove("hidden");
}

function closeRehireModal() {
  $("#rehireModal").classList.add("hidden");
  state.rehireEmployeeId = null;
}

async function confirmRehire() {
  const id = state.rehireEmployeeId;
  const notice = $("#rehireNotice");
  if (!id) return;
  const date = $("#rehireDate").value;
  notice.classList.add("hidden");
  if (!date) {
    notice.textContent = "Selecciona la fecha de reingreso.";
    notice.classList.remove("hidden");
    return;
  }
  if (state.rehireMinDate && date < state.rehireMinDate) {
    notice.textContent = `La fecha de reingreso debe ser posterior al último retiro (mínimo ${state.rehireMinDate}).`;
    notice.classList.remove("hidden");
    return;
  }
  const btn = $("#rehireConfirm");
  btn.disabled = true;
  try {
    await api(`/api/employees/${id}/activate`, { method: "POST", body: { reentry_date: date } });
    closeRehireModal();
    showAlert(`Empleado reincorporado con fecha de reingreso ${date}.`, "success");
    await loadEmployees();
    if (state.currentTab === "retirados") await loadRetired();
    await loadDashboard();
  } catch (err) {
    notice.textContent = err.message;
    notice.classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
}

/* ---------------- menú de acciones por empleado ---------------- */
function closeEmployeeMenu() {
  const menu = $("#empRowMenu");
  if (!menu) return;
  menu.classList.add("hidden");
  menu.innerHTML = "";
  menu.style.top = "";
  menu.style.left = "";
  state.employeeMenuId = null;
  $$(".row-menu-btn[aria-expanded='true']").forEach(btn => btn.setAttribute("aria-expanded", "false"));
}

function openEmployeeMenu(ev, id) {
  if (ev) { ev.preventDefault(); ev.stopPropagation(); }
  const menu = $("#empRowMenu");
  const emp = (state.employees || []).find(x => Number(x.id) === Number(id));
  const btn = ev ? ev.currentTarget : null;
  if (!menu || !emp || !btn) return;
  const wasOpen = state.employeeMenuId === Number(id) && !menu.classList.contains("hidden");
  closeEmployeeMenu();
  if (wasOpen) return;
  const active = emp.status === "Activo";
  const label = active ? "Dar de baja" : "Reincorporar";
  const cls = active ? "danger" : "success";
  const icon = active ? EMP_ICONS.userX : EMP_ICONS.userCheck;
  menu.innerHTML = `
    <button type="button" class="emp-menu-item neutral" role="menuitem" onclick="chooseEmployeeMenuAction(${emp.id}, 'edit')">${EMP_ICONS.edit}<span>Editar</span></button>
    <button type="button" class="emp-menu-item gold" role="menuitem" onclick="chooseEmployeeMenuAction(${emp.id}, 'access')">${EMP_ICONS.key}<span>Acceso</span></button>
    <div class="emp-menu-sep" role="separator"></div>
    <button type="button" class="emp-menu-item ${cls}" role="menuitem" onclick="chooseEmployeeMenuAction(${emp.id}, 'status')">${icon}<span>${label}</span></button>`;
  menu.classList.remove("hidden");
  state.employeeMenuId = Number(emp.id);
  btn.setAttribute("aria-expanded", "true");
  const rect = btn.getBoundingClientRect();
  const menuRect = menu.getBoundingClientRect();
  const gap = 6;
  let top = rect.bottom + gap;
  if (top + menuRect.height > window.innerHeight - 8) {
    top = Math.max(8, rect.top - menuRect.height - gap);
  }
  const maxLeft = Math.max(8, window.innerWidth - menuRect.width - 8);
  const left = Math.min(Math.max(8, rect.right - menuRect.width), maxLeft);
  menu.style.top = `${top}px`;
  menu.style.left = `${left}px`;
  const first = menu.querySelector(".emp-menu-item");
  if (first) first.focus({ preventScroll: true });
}

function chooseEmployeeMenuAction(id, action) {
  const emp = (state.employees || []).find(x => Number(x.id) === Number(id));
  closeEmployeeMenu();
  if (!emp) return;
  if (action === "edit") editEmployee(emp.id);
  else if (action === "access") openAccessModal(emp.id);
  else if (emp.status === "Activo") openDeactivateModal(emp.id);
  else openRehireModal(emp.id);
}

/* ---------------- retirados ---------------- */
async function loadRetired() {
  const search = (($("#retSearch") || {}).value || "").trim();
  try {
    const rows = await api("/api/retired" + (search ? "?search=" + encodeURIComponent(search) : ""));
    state.retired = rows || [];
    const tbody = $("#retiredTable");
    const summary = $("#retSummary");
    const totalSettle = state.retired.reduce((s, r) => s + Number(r.settlement_total || 0), 0);
    const withDebt = state.retired.filter(r => Number(r.settlement_total || 0) > 0).length;
    if (summary) {
      summary.innerHTML = `<b>${state.retired.length}</b> empleado(s) retirado(s) · ` +
        `<b>${withDebt}</b> con saldo a liquidación por préstamos · Total: <b>${fmtMoney(totalSettle)}</b>`;
    }
    if (!tbody) return;
    if (!state.retired.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty">No hay empleados retirados${search ? " con ese filtro" : ""}.</td></tr>`;
      return;
    }
    tbody.innerHTML = state.retired.map(r => {
      const settle = Number(r.settlement_total || 0);
      const loans = (r.settlement_loans || []).map(l =>
        `${esc(l.concept)}: ${fmtMoney(l.settled_amount)}`).join("<br>");
      return `<tr>
        <td><b>${esc(r.full_name)}</b><div class="hint" style="margin:0">${esc(r.code || "")} · C.C. ${esc(r.id_number || "—")}</div></td>
        <td>${esc(r.position || "")}</td>
        <td><span class="badge neutral">${esc(r.pay_group || "")}</span></td>
        <td>${esc(r.last_end || r.termination_date || "—")}</td>
        <td>${esc(r.last_end_reason || r.termination_reason || "—")}</td>
        <td class="num">${settle > 0 ? `<b>${fmtMoney(settle)}</b><div class="hint" style="margin:0;white-space:normal">${loans}</div>` : "—"}</td>
        <td>
          <button class="btn small success" type="button" onclick="openRehireModal(${r.id})">Reincorporar</button>
          ${settle > 0 ? `<button class="btn small secondary" type="button" onclick="viewRetiredLoans(${r.id})">Ver préstamos</button>` : ""}
        </td>
      </tr>`;
    }).join("");
  } catch (err) { showAlert(err.message, "error"); }
}

function viewRetiredLoans(employeeId) {
  activateTab("loans");
  const sel = $("#loanStatus");
  if (sel) sel.value = "";
  const search = $("#loanSearch");
  const emp = (state.retired || []).find(x => Number(x.id) === Number(employeeId));
  if (search && emp) search.value = emp.full_name || "";
  loadLoans();
}

/* ---------------- asistencia ---------------- */
async function initAttendanceTab() {
  if (!state.absenceTypes.length) await loadAbsenceTypes();
  if (!state.activeEmployees) await loadActiveEmployeesForSelects();
  startAttendanceAutoRefresh();
  await loadAttendanceDay();
  await loadCompliance();
}

/* ---------------- marcaciones QR, sedes y alertas ---------------- */
async function initMarcacionTab() {
  await loadWorkCenter();
  await loadMarks();
  await loadMarkAlerts();
}

// wcEditingId: null = sin cargar, 0 = nueva sede, >0 = id de la sede que se edita.
let wcEditingId = null;

function fillWorkCenterForm(c) {
  $("#wcName").value = c.name || "";
  $("#wcLat").value = c.latitude != null ? c.latitude : "";
  $("#wcLng").value = c.longitude != null ? c.longitude : "";
  $("#wcRadius").value = c.radius_m || 150;
}

function renderWorkCenterHint(current) {
  const activas = (state.workCenters || []).filter(c => c.is_active);
  const conCoords = activas.filter(c => c.latitude != null && c.longitude != null);
  const regla = conCoords.length
    ? `El GPS se valida contra la sede activa más cercana (${conCoords.length} con coordenadas).`
    : "Ninguna sede activa tiene coordenadas: las marcas con GPS quedarán como Sin sede.";
  if (wcEditingId === 0) {
    $("#wcHint").textContent = "Nueva sede: completa los datos y pulsa Guardar sede. " + regla;
  } else if (current) {
    const estado = current.is_active ? "activa" : "inactiva";
    $("#wcHint").textContent = `Editando: ${current.name} (${estado}). ` + regla;
  } else {
    $("#wcHint").textContent = regla;
  }
}

function renderWorkCentersTable(rows) {
  const tbody = $("#wcTable");
  if (!tbody) return;
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="6">No hay sedes registradas.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows.map(c => {
    const coords = c.latitude != null && c.longitude != null;
    const estado = c.is_active
      ? `<span class="badge active">Activa</span>`
      : `<span class="badge inactive">Inactiva</span>`;
    const toggle = c.is_active
      ? `<button class="btn small danger" type="button" onclick="toggleWorkCenter(${c.id}, false)">Desactivar</button>`
      : `<button class="btn small success" type="button" onclick="toggleWorkCenter(${c.id}, true)">Activar</button>`;
    return `<tr>
      <td>${esc(c.name)}</td>
      <td>${coords ? c.latitude : "-"}</td>
      <td>${coords ? c.longitude : "-"}</td>
      <td class="num">${c.radius_m} m</td>
      <td>${estado}</td>
      <td>
        <button class="btn small secondary" type="button" onclick="editWorkCenter(${c.id})">Editar</button>
        ${toggle}
      </td>
    </tr>`;
  }).join("");
}

async function loadWorkCenter() {
  try {
    const rows = await api("/api/work-centers");
    state.workCenters = rows;
    renderWorkCentersTable(rows);
    // Al abrir la pestaña se edita la sede activa principal (no se crea una nueva por accidente).
    if (wcEditingId === null) {
      const principal = rows.find(c => c.is_active) || rows[0];
      wcEditingId = principal ? principal.id : 0;
    }
    const current = rows.find(c => c.id === wcEditingId) || null;
    if (current) fillWorkCenterForm(current);
    renderWorkCenterHint(current);
  } catch (err) { /* silencioso al cargar la pestaña */ }
}

function newWorkCenter() {
  wcEditingId = 0;
  $("#wcName").value = "";
  $("#wcLat").value = "";
  $("#wcLng").value = "";
  $("#wcRadius").value = 150;
  renderWorkCenterHint(null);
  $("#wcName").focus();
}

function editWorkCenter(id) {
  const c = (state.workCenters || []).find(x => x.id === id);
  if (!c) return;
  wcEditingId = c.id;
  fillWorkCenterForm(c);
  renderWorkCenterHint(c);
}

async function toggleWorkCenter(id, active) {
  try {
    await api(`/api/work-centers/${id}/${active ? "activate" : "deactivate"}`, {
      method: "POST",
      body: {}
    });
    showAlert(active ? "Sede activada." : "Sede desactivada.", "success");
    await loadWorkCenter();
  } catch (err) { showAlert(err.message, "error"); }
}

function useMyLocationForCenter() {
  if (!navigator.geolocation) {
    showAlert("Este navegador no permite obtener la ubicación.", "error");
    return;
  }
  $("#wcHint").textContent = "Obteniendo ubicación…";
  navigator.geolocation.getCurrentPosition(
    pos => {
      $("#wcLat").value = pos.coords.latitude.toFixed(6);
      $("#wcLng").value = pos.coords.longitude.toFixed(6);
      $("#wcHint").textContent = `Ubicación capturada con precisión de ${Math.round(pos.coords.accuracy || 0)} m. Pulsa Guardar sede.`;
    },
    err => {
      $("#wcHint").textContent = "No se pudo obtener la ubicación: " + (err.message || "permiso denegado");
    },
    { enableHighAccuracy: true, timeout: 10000 }
  );
}

async function saveWorkCenter() {
  const body = {
    name: $("#wcName").value.trim(),
    latitude: $("#wcLat").value,
    longitude: $("#wcLng").value,
    radius_m: $("#wcRadius").value
  };
  try {
    const res = wcEditingId === 0
      ? await api("/api/work-centers", { method: "POST", body })
      : await api("/api/work-centers/" + wcEditingId, { method: "PUT", body });
    wcEditingId = res.work_center.id;
    showAlert("Sede guardada. Radio de validación: " + res.work_center.radius_m + " m.", "success");
    await loadWorkCenter();
  } catch (err) { showAlert(err.message, "error"); }
}

function markLocationText(m) {
  if (m.latitude == null || m.longitude == null) return "Sin GPS";
  const dist = m.distance_m != null ? ` · ${Math.round(m.distance_m)} m` : "";
  return `${Number(m.latitude).toFixed(5)}, ${Number(m.longitude).toFixed(5)}${dist}`;
}

async function loadMarks() {
  const workDate = $("#marksDate").value;
  if (!workDate) return;
  try {
    const rows = await api("/api/marks?date=" + encodeURIComponent(workDate));
    const tbody = $("#marksTable");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty">Sin marcas registradas ese día.</td></tr>`;
      return;
    }
    tbody.innerHTML = rows.map(m => `<tr>
      <td>${esc((m.marked_at || "").slice(11, 16))}</td>
      <td>${esc(m.full_name)}</td>
      <td>${esc(m.label || m.mark_type)}</td>
      <td>${esc(m.source_label || m.source)}</td>
      <td>${esc(markLocationText(m))}</td>
      <td>${m.alert ? `<span class="badge gold">${esc(m.alert)}</span>` : `<span class="badge green">Normal</span>`}</td>
    </tr>`).join("");
  } catch (err) { showAlert(err.message, "error"); }
}

async function loadMarkAlerts() {
  try {
    const rows = await api("/api/marks/alerts?limit=50");
    const tbody = $("#markAlertsTable");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty">Sin alertas de marcación.</td></tr>`;
      return;
    }
    tbody.innerHTML = rows.map(m => `<tr>
      <td>${esc(m.marked_at)}</td>
      <td>${esc(m.full_name)}</td>
      <td>${esc(m.label || m.mark_type)}</td>
      <td>${esc(m.source_label || m.source)}</td>
      <td><span class="badge gold">${esc(m.alert)}</span></td>
      <td class="num">${m.distance_m != null ? Math.round(m.distance_m) + " m" : "—"}</td>
    </tr>`).join("");
  } catch (err) { /* silencioso */ }
}

async function loadAbsenceTypes() {
  try {
    const rows = await api("/api/absence-types");
    rows.sort((a, b) => {
      const ia = ABSENCE_ORDER.indexOf(a.name);
      const ib = ABSENCE_ORDER.indexOf(b.name);
      return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
    });
    state.absenceTypes = rows;
    const opts = rows.map(t =>
      `<option value="${esc(t.name)}" title="${esc(t.notes || "")}">${esc(t.name)}</option>`
    ).join("");
    $("#permType").innerHTML = opts;
    const perm = $("#permType");
    perm.value = "Permiso no remunerado";
    updatePermTypeHint();
  } catch (err) { showAlert(err.message, "error"); }
}

function isTimedPermType(type) {
  return type === "Retardo" || type === "Salida anticipada";
}

function updatePermHoursHint() {
  const typeEl = $("#permType");
  const row = $("#permHoursRow");
  const hint = $("#permHoursHint");
  if (!typeEl || !row) return;
  const timed = isTimedPermType(typeEl.value);
  row.style.display = timed ? "" : "none";
  if (!timed || !hint) return;
  const eid = Number($("#permEmployee").value || 0);
  const emp = (state.activeEmployees || []).find(e => e.id === eid);
  const refDate = ((state.calendarDraft || []).slice().sort()[0]) || $("#permStart").value || state.today;
  const hourly = employeeHourlyDaily(emp, refDate) / (Number(emp && emp.workday_hours) || 12);
  const lateHours = Number($("#permLateHours").value || 0);
  const hours = Number($("#permDiscountHours").value || 0);
  const amount = hours * hourly;
  if (!hours && !lateHours) {
    hint.textContent = `Tarifa: ${fmtMoney2(hourly)}/h. Escribe las horas de retardo y las horas a descontar.`;
  } else {
    hint.textContent = `Retardo: ${fmtNum(lateHours)} h · Descuento: ${fmtNum(hours)} h ≈ ${fmtMoney2(amount)} (${fmtMoney2(hourly)}/h).`;
  }
}

function updatePermTypeHint() {
  const sel = $("#permType");
  const el = $("#permTypeHint");
  if (!sel || !el) return;
  const t = state.absenceTypes.find(x => x.name === sel.value);
  el.textContent = t ? (t.notes || "") : "—";
  updatePermHoursHint();
}

async function initPermitsTab() {
  if (!state.absenceTypes.length) await loadAbsenceTypes();
  if (!state.activeEmployees) await loadActiveEmployeesForSelects();
  await loadHolidays();
  updatePermTypeHint();
  renderPermCalendar();
  const sel = $("#permListEmployee");
  if (sel) {
    const prev = sel.value;
    sel.innerHTML = `<option value="">Todos</option>` +
      (state.activeEmployees || []).map(e =>
        `<option value="${e.id}">${esc(e.full_name)}</option>`).join("");
    if (prev) sel.value = prev;
  }
  await loadPermitRecords();
}

async function loadPermitRecords() {
  const start = $("#permListStart").value;
  const end = $("#permListEnd").value;
  const eid = $("#permListEmployee").value;
  if (!start || !end) return;
  try {
    let url = `/api/attendance?start=${start}&end=${end}&only_novelties=1`;
    if (eid) url += `&employee_id=${eid}`;
    const rows = await api(url);
    state.permitRows = rows;
    const countEl = $("#permitRecordsCount");
    if (countEl) countEl.textContent = `· ${rows.length} registro(s)`;
    const tbody = $("#permitRecordsTable");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="9" class="empty">No hay novedades en ese rango.</td></tr>`;
      return;
    }
    tbody.innerHTML = rows.map(r => {
      const anexo = r.attachment_path
        ? `<a href="/api/file?path=${encodeURIComponent(r.attachment_path)}" target="_blank" rel="noopener">📎 Ver</a>`
        : `<span class="badge inactive">Falta</span>`;
      return `<tr>
        <td>${esc(fmtDateShort(r.work_date))}</td>
        <td><b>${esc(r.full_name)}</b></td>
        <td>${esc(r.absence_type)}</td>
        <td class="num">${fmtNum(r.discounted_hours)}</td>
        <td class="num">${fmtMoney(r.discounted_amount)}</td>
        <td>${anexo}</td>
        <td class="hint" style="white-space:normal;margin:0">${esc(r.observation || "")}</td>
        <td>${r.updated_by_name ? `<b>${esc(r.updated_by_name)}</b>` : `<span class="hint">${r.origin === "Automática" ? "Sistema (automática)" : "Sin edición manual"}</span>`}${r.edited_at ? `<div class="hint" style="margin:0">${esc(String(r.edited_at).slice(0, 16))}</div>` : ""}</td>
        <td>
          <button class="btn small secondary" onclick="openAttendanceEdit(${r.id}, 'novelties')">Editar</button>
          <button class="btn small danger" onclick="deleteAttendance(${r.id})">Eliminar</button>
        </td>
      </tr>`;
    }).join("");
  } catch (err) { showAlert(err.message, "error"); }
}

function recalcAttendanceRow(tr) {
  if (!tr) return;
  if (tr.dataset.driver === "1") {
    const box = tr.querySelector(".in-start");
    if (!box || box.disabled) return;
    const checked = box.checked;
    const cell = tr.querySelector(".st-cell");
    cell.className = "st-cell " + (checked ? "status-cumple" : "status-no");
    cell.textContent = checked ? "Inicio registrado" : (tr.dataset.att ? "Sin inicio" : "Sin registro");
    return;
  }
  const entryEl = tr.querySelector(".in-entry");
  const exitEl = tr.querySelector(".in-exit");
  const mealEl = tr.querySelector(".in-meal");
  const entry = entryEl ? entryEl.value : "";
  const exit = exitEl ? exitEl.value : "";
  const meal = mealEl ? mealEl.value : 0;
  const hoursCell = tr.querySelector(".hours-cell");
  const minsCell = tr.querySelector(".mins-cell");
  const cell = tr.querySelector(".st-cell");
  if (!entry) {
    if (hoursCell) hoursCell.textContent = "0";
    if (minsCell) minsCell.textContent = "—";
    if (cell) { cell.className = "st-cell"; cell.textContent = "—"; }
    return;
  }
  const h = hoursBetween(entry, exit, meal);
  if (hoursCell) hoursCell.textContent = fmtNum(h);
  const m = minutesLate(tr.dataset.scheduled, entry);
  const t = Number($("#attTolerance").value || 0);
  const s = arrStatus(m, t);
  if (minsCell) minsCell.textContent = m;
  if (cell) { cell.className = "st-cell " + s.cls; cell.textContent = s.label; }
}

function attRowSnapshot(tr) {
  if (tr.dataset.driver === "1") {
    const box = tr.querySelector(".in-start");
    return JSON.stringify({ start: box ? box.checked : false });
  }
  return JSON.stringify({
    entry: (tr.querySelector(".in-entry") || {}).value || "",
    exit: (tr.querySelector(".in-exit") || {}).value || "",
    meal: (tr.querySelector(".in-meal") || {}).value || ""
  });
}

function attPayloadForRow(tr) {
  const eid = Number(tr.dataset.emp);
  const existing = (state.attendanceRows || []).find(a => Number(a.employee_id) === eid) || {};
  const arr = (state.attendanceArrivals || []).find(a => Number(a.employee_id) === eid) || {};
  if (tr.dataset.driver === "1") {
    if (tr.dataset.drvLeave === "1") return null;
    const box = tr.querySelector(".in-start");
    const checked = !!(box && box.checked);
    const wasStarted = existing.origin === "Inicio de jornada" || !!existing.entry_time;
    if (!checked && !wasStarted) return null;
    return {
      record: {
        employee_id: eid,
        start_only: checked,
        scheduled_entry: existing.scheduled_entry || tr.dataset.scheduled || "07:00",
        absence_type: existing.absence_type || "Ninguna",
        observation: existing.observation || "",
        attachment_path: existing.attachment_path || null
      },
      arrival: null
    };
  }
  const entry = tr.querySelector(".in-entry").value || null;
  const exit = tr.querySelector(".in-exit").value || null;
  const hadTimes = !!(existing.entry_time || existing.exit_time);
  if (!entry && !exit && !hadTimes) return null;
  const mealMinutes = Math.max(0, Number(tr.querySelector(".in-meal").value || 0));
  const record = {
    employee_id: eid,
    scheduled_entry: existing.scheduled_entry || tr.dataset.scheduled || "07:00",
    entry_time: entry,
    exit_time: exit,
    meal_hours: Math.round(mealMinutes / 60 * 10000) / 10000,
    absence_type: existing.absence_type || "Ninguna",
    observation: existing.observation || "",
    attachment_path: existing.attachment_path || null
  };
  let arrival = null;
  if (entry) {
    arrival = {
      employee_id: eid,
      expected_time: existing.scheduled_entry || arr.expected_time || "07:00",
      actual_time: entry,
      notes: arr.notes || existing.observation || ""
    };
  }
  return { record, arrival };
}

function attSetRowStatus(tr, kind, text) {
  const el = tr.querySelector(".save-status");
  if (!el) return;
  el.dataset.status = kind || "";
  el.textContent = text || "";
  el.className = "save-status " + (kind || "");
}

function attIsRowRegistered(e, a) {
  if (!a || !a.id) return false;
  const absence = a.absence_type || "Ninguna";
  if (isDriverEmployee(e)) {
    const autoFalta = a.origin === "Automática" && absence === "Falta injustificada";
    const leave = DRIVER_LEAVE_TYPES.includes(absence) && !autoFalta;
    if (leave) return true;
    return a.origin === "Inicio de jornada" || !!a.entry_time;
  }
  return !!(a.entry_time || a.exit_time || absence !== "Ninguna");
}

function attRegistrationTime(a) {
  if (!a) return "99:99:99";
  if (a.entry_time) return String(a.entry_time).slice(0, 8);
  if (a.mark_start_time) return String(a.mark_start_time).slice(11, 19) || "99:99:99";
  if (a.updated_at) return String(a.updated_at).slice(11, 19) || "99:99:99";
  return "99:99:99";
}

function attNoveltyText(a) {
  if (!a || !a.id) return "Sin registro";
  const t = a.absence_type || "Ninguna";
  return t === "Ninguna" ? "-" : esc(t) + (a.origin === "Automática" ? " (automática)" : "");
}

function attActionsHtml(a) {
  return a && a.id
    ? `<button class="btn small secondary" onclick="openAttendanceEdit(${a.id})">Validar / Editar</button>
       <button class="btn small danger" onclick="deleteAttendance(${a.id})">Eliminar</button>`
    : `<span class="hint">—</span>`;
}

function attUpdateRowMeta(tr, a) {
  if (!tr || !a) return;
  tr.dataset.att = a.id || "";
  const novelty = tr.querySelector(".novelty-cell");
  if (novelty) novelty.innerHTML = attNoveltyText(a);
  const actions = tr.querySelector(".row-actions");
  if (actions) actions.innerHTML = attActionsHtml(a);
}

function attApplySavedRow(row) {
  if (!row) return null;
  const list = state.attendanceRows || (state.attendanceRows = []);
  const idx = list.findIndex(x => Number(x.employee_id) === Number(row.employee_id));
  if (idx >= 0) {
    list[idx] = Object.assign({}, list[idx], row);
    return list[idx];
  }
  list.push(row);
  return row;
}

// Clasifica cada fila de la tabla de asistencia según el estado visible
// (pendiente, registrado, novedad, descanso/festivo). Lo usan el resumen y su detalle.
function attClassifyRows() {
  const rows = $$("#attendanceTable tr[data-emp]");
  const byEmp = {};
  (state.attendanceRows || []).forEach(a => { byEmp[a.employee_id] = a; });
  const d = ($("#attDate") || {}).value || "";
  const hname = holidayName(d);
  const isHolidayDay = !!hname;
  const wd = d ? new Date(d + "T12:00:00").getDay() : -1;
  const restTypes = ["Descanso autorizado", "Descanso / Festivo"];
  const items = rows.map(tr => {
    const eid = Number(tr.dataset.emp);
    const emp = (state.activeEmployees || []).find(e => Number(e.id) === eid) || {};
    const a = byEmp[eid] || {};
    const absence = a.absence_type || "Ninguna";
    const driver = tr.dataset.driver === "1";
    let isReg = false, worked = 0, isRest = false, isNov = false, reason = "";
    let entry = "", exit = "", meal = "";
    if (driver) {
      const box = tr.querySelector(".in-start");
      const leave = tr.dataset.drvLeave === "1";
      isReg = !leave && !!(box && box.checked);
      if (!isReg && DRIVER_LEAVE_TYPES.includes(absence)) isNov = true;
      entry = a.entry_time || (a.mark_start_time ? String(a.mark_start_time).slice(11, 16) : "") || "";
    } else {
      entry = (tr.querySelector(".in-entry") || {}).value || "";
      exit = (tr.querySelector(".in-exit") || {}).value || "";
      meal = (tr.querySelector(".in-meal") || {}).value || "";
      isReg = !!(entry || exit);
      worked = entry && exit ? hoursBetween(entry, exit, meal || 0) : 0;
    }
    if (!isReg) {
      if (restTypes.includes(absence)) {
        isRest = true;
        reason = absence;
      } else if (isHolidayDay || wd === 0 || (wd === 6 && (emp.work_days || "L-S") === "L-V")) {
        if (absence === "Ninguna") {
          isRest = true;
          if (hname) reason = "Festivo: " + hname;
          else if (wd === 0) reason = "Domingo";
          else reason = "Sábado no laboral";
        } else isNov = true;
      } else if (absence !== "Ninguna") {
        isNov = true;
      }
    }
    const category = isReg ? "registered" : isNov ? "novelty" : isRest ? "rest" : "pending";
    return { eid, emp, a, absence, driver, category, worked, entry, exit, meal, reason, origin: a.origin || "" };
  });
  return { items, d };
}

function updateAttendanceSummary() {
  const tbody = $("#attendanceTable");
  if (!tbody) return;
  const { items: rows, d } = attClassifyRows();
  let pending = 0, registered = 0, novelty = 0, rest = 0, hours = 0;
  rows.forEach(x => {
    if (x.category === "registered") { registered++; hours += x.worked; }
    else if (x.category === "novelty") novelty++;
    else if (x.category === "rest") rest++;
    else pending++;
  });
  const set = (id, val) => { const el = $(id); if (el) el.textContent = val; };
  set("#attSumPending", pending);
  set("#attSumRegistered", registered);
  set("#attSumNovelty", novelty);
  set("#attSumRest", rest);
  set("#attSumHours", fmtNum(Math.round(hours * 100) / 100) + " h");
  const badge = $("#attPendingBadge");
  if (badge) {
    badge.textContent = `Pendientes: ${pending}`;
    badge.className = "badge " + (pending ? "inactive" : "active");
  }
  const hint = $("#attSummaryHint");
  if (hint) {
    hint.textContent = `Total activos: ${rows.length}${d ? " · " + fmtDateShort(d) : ""} · Actualizado ${new Date().toLocaleTimeString("es-CO", { hour12: false })}`;
  }
}

// Detalle de cada tarjeta del resumen diario (empleados que suman ese contador).
function openAttSummary(kind) {
  const modal = $("#attSummaryModal");
  if (!modal) return;
  const { items, d } = attClassifyRows();
  const head = $("#attSummaryHead");
  const body = $("#attSummaryBody");
  const title = $("#attSummaryTitle");
  const info = $("#attSummaryInfo");
  const eName = x => `<b>${esc(x.emp.full_name || x.a.full_name || "")}</b><div class="hint" style="margin:0">${esc(x.emp.code || x.a.code || "")}</div>`;
  const base = fmtDateShort(d) + (holidayName(d) ? " · Festivo: " + esc(holidayName(d)) : "");
  let list = [], cols = [], rowFn = null, heading = "", note = "";
  if (kind === "pending") {
    heading = "Pendientes por registrar";
    list = items.filter(x => x.category === "pending");
    cols = ["Empleado", "Cargo", "Jornada"];
    rowFn = x => `<tr><td>${eName(x)}</td><td>${esc(x.emp.position || "")}</td><td class="num">${x.emp.workday_hours ? fmtNum(x.emp.workday_hours) + " h" : "—"}</td></tr>`;
    note = `${list.length} empleado(s) sin registro todavía.`;
  } else if (kind === "registered") {
    heading = "Ya registrados";
    list = items.filter(x => x.category === "registered");
    cols = ["Empleado", "Cargo", "Entrada", "Salida", "Comida (min)", "Horas", "Resultado"];
    rowFn = x => {
      if (x.driver) {
        return `<tr><td>${eName(x)}</td><td>${esc(x.emp.position || "")}</td><td>${x.entry ? "Inicio: <b>" + esc(x.entry) + "</b>" : "Inicio: sin hora"}</td><td>—</td><td>—</td><td>—</td><td>Inicio registrado</td></tr>`;
      }
      const scheduled = x.a.scheduled_entry || x.emp.entry_time || "07:00";
      const tol = Number(($("#attTolerance") || {}).value || 15);
      const st = x.entry ? arrStatus(minutesLate(scheduled, x.entry), tol) : { label: "—", cls: "" };
      return `<tr><td>${eName(x)}</td><td>${esc(x.emp.position || "")}</td><td>${esc(x.entry || "—")}</td><td>${esc(x.exit || "—")}</td><td class="num">${x.meal === "" ? "—" : fmtNum(x.meal)}</td><td class="num">${x.entry && x.exit ? fmtNum(x.worked) : "—"}</td><td class="${st.cls}">${st.label}</td></tr>`;
    };
    note = `${list.length} empleado(s) con registro.`;
  } else if (kind === "novelty") {
    heading = "Con novedad";
    list = items.filter(x => x.category === "novelty");
    cols = ["Empleado", "Cargo", "Novedad", "Origen", "Observación"];
    rowFn = x => `<tr><td>${eName(x)}</td><td>${esc(x.emp.position || "")}</td><td><b>${esc(x.absence)}</b></td><td>${x.origin === "Automática" ? '<span class="badge inactive">Automática</span>' : esc(x.origin || "Manual")}</td><td class="hint" style="white-space:normal;margin:0">${esc(x.a.observation || "—")}</td></tr>`;
    note = `${list.length} empleado(s) con novedad registrada.`;
  } else if (kind === "rest") {
    heading = "Descanso / festivo";
    list = items.filter(x => x.category === "rest");
    cols = ["Empleado", "Cargo", "Motivo"];
    rowFn = x => `<tr><td>${eName(x)}</td><td>${esc(x.emp.position || "")}</td><td>${esc(x.reason || "Descanso / festivo")}</td></tr>`;
    note = `${list.length} empleado(s) en descanso o festivo.`;
  } else if (kind === "hours") {
    heading = "Horas trabajadas";
    list = items.filter(x => x.category === "registered" && !x.driver && x.worked > 0);
    cols = ["Empleado", "Cargo", "Entrada", "Salida", "Comida (min)", "Horas"];
    rowFn = x => `<tr><td>${eName(x)}</td><td>${esc(x.emp.position || "")}</td><td>${esc(x.entry || "—")}</td><td>${esc(x.exit || "—")}</td><td class="num">${x.meal === "" ? "—" : fmtNum(x.meal)}</td><td class="num"><b>${fmtNum(x.worked)}</b></td></tr>`;
    const total = list.reduce((s, x) => s + x.worked, 0);
    note = `${list.length} empleado(s) con entrada y salida · Total: <b>${fmtNum(Math.round(total * 100) / 100)} h</b>.`;
  }
  title.textContent = heading;
  info.innerHTML = `<div class="hint" style="margin-bottom:8px">${base} · ${note}</div>`;
  head.innerHTML = cols.map(c => `<th>${esc(c)}</th>`).join("");
  body.innerHTML = list.map(rowFn).join("") ||
    `<tr><td colspan="${cols.length}" class="empty">No hay empleados en este grupo.</td></tr>`;
  modal.classList.remove("hidden");
}

function closeAttSummary() {
  const modal = $("#attSummaryModal");
  if (modal) modal.classList.add("hidden");
}

// Quita las faltas injustificadas automaticas de la fecha seleccionada (p. ej.
// si la estacion QR no estuvo disponible). El servidor bloquea ese dia para que
// el vigilante no las vuelva a generar.
async function clearAutoAbsencesForDay() {
  const d = ($("#attDate") || {}).value || state.today;
  if (!d) return;
  const rows = (state.attendanceRows || []).filter(a =>
    a.work_date === d && a.absence_type === "Falta injustificada"
    && a.origin === "Automática" && !a.entry_time && !a.exit_time
  );
  if (!rows.length) {
    showAlert("No hay faltas injustificadas automáticas para quitar en " + fmtDateShort(d) + ".", "info");
    return;
  }
  const ok = await askConfirm({
    title: "Quitar faltas automáticas",
    html: "<p>Se quitarán <b>" + rows.length + "</b> falta(s) injustificada(s) automática(s) del " +
      esc(fmtDateShort(d)) + ". No se tocan marcas ni otros registros. El vigilante no las volverá a generar para ese día; " +
      "si el empleado marca o se registra su entrada, quedará como normal o Retardo según la hora.</p>",
    okText: "Sí, quitar"
  });
  if (!ok) return;
  try {
    const res = await api("/api/attendance/auto-absences/clear", { method: "POST", body: { work_date: d } });
    showAlert("Faltas automáticas quitadas: " + res.removed + ".", "success");
    await Promise.all([loadAttendanceDay(), loadCompliance()]);
  } catch (err) {
    showAlert(err.message, "error");
  }
}

async function loadAttendanceDay(opts) {
  const options = opts || {};
  const d = $("#attDate").value;
  if (!d) return;
  if (state.attLoading) return;
  state.attLoading = true;
  try {
    if (!state.activeEmployees) await loadActiveEmployeesForSelects();
    await ensureHolidays();
    const tol = Number($("#attTolerance").value || 15);
    const [existing, arrivals] = await Promise.all([
      api("/api/attendance?date=" + d),
      api("/api/arrival?date=" + d)
    ]);
    if ($("#attDate").value !== d) return;
    const signature = d + "|" + JSON.stringify(existing) + "|" + JSON.stringify(arrivals);
    if (options.silent && state.attSignature === signature) {
      updateAttendanceSummary();
      return;
    }
    state.attSignature = signature;
    state.attDateShown = d;
    state.attDirtyRows = new Set();
    state.attSavingRows = new Set();
    state.attendanceRows = existing;
    state.attendanceArrivals = arrivals;
    const byEmp = {};
    existing.forEach(a => { byEmp[a.employee_id] = a; });
    const arrByEmp = {};
    arrivals.forEach(a => { arrByEmp[a.employee_id] = a; });

    const notice = $("#attHolidayNotice");
    if (notice) {
      const hname = holidayName(d);
      if (hname) {
        notice.textContent = `El ${fmtDateShort(d)} es día festivo no laborado (${hname}). No se generan faltas automáticas ni permisos/vacaciones; cualquier acción sobre este día pedirá confirmación.`;
        notice.classList.remove("hidden");
      } else {
        notice.classList.add("hidden");
      }
    }

    const tbody = $("#attendanceTable");
    if (!state.activeEmployees.length) {
      tbody.innerHTML = `<tr><td colspan="10" class="empty">No hay empleados activos.</td></tr>`;
      updateAttendanceSummary();
      return;
    }
    const sorted = state.activeEmployees.slice().sort((ea, eb) => {
      const ra = attIsRowRegistered(ea, byEmp[ea.id]);
      const rb = attIsRowRegistered(eb, byEmp[eb.id]);
      if (ra !== rb) return ra ? 1 : -1;
      if (!ra) return (ea.full_name || "").localeCompare(eb.full_name || "", "es");
      const ta = attRegistrationTime(byEmp[ea.id]);
      const tb = attRegistrationTime(byEmp[eb.id]);
      if (ta !== tb) return ta.localeCompare(tb);
      return (ea.full_name || "").localeCompare(eb.full_name || "", "es");
    });
    tbody.innerHTML = sorted.map(e => {
      const a = byEmp[e.id] || {};
      const arr = arrByEmp[e.id] || {};
      const driver = isDriverEmployee(e);
      const scheduled = a.scheduled_entry || e.entry_time || arr.expected_time || "07:00";
      const driverStart = a.entry_time || (a.mark_start_time ? String(a.mark_start_time).slice(11, 16) : "") || arr.actual_time || "";
      const actual = driver ? driverStart : (a.entry_time || arr.actual_time || "");
      const mins = actual ? minutesLate(scheduled, actual) : 0;
      const st = actual ? arrStatus(mins, tol) : { key: "none", label: "—", cls: "" };
      const hours = a.id ? fmtNum(a.worked_hours) : "0";
      const lockTime = (state.currentUser || {}).role !== "superadmin";
      const rowMeal = a.id && a.meal_hours != null
        ? Math.round(Number(a.meal_hours) * 60)
        : Math.round(Number(e.meal_minutes ?? 60));
      const novelty = attNoveltyText(a);
      const actions = `<div class="save-status"></div><div class="row-actions">${attActionsHtml(a)}</div>`;
      if (driver) {
        const drvAutoFalta = a.origin === "Automática" && (a.absence_type || "Ninguna") === "Falta injustificada";
        const drvLeave = DRIVER_LEAVE_TYPES.includes(a.absence_type || "Ninguna") && !drvAutoFalta;
        const started = !drvLeave && (a.origin === "Inicio de jornada" || !!a.entry_time);
        const drvStatus = drvLeave
          ? "Novedad registrada"
          : (started ? "Inicio registrado" : (a.id ? "Sin inicio" : "Sin registro"));
        const drvCls = started ? "status-cumple" : (drvLeave ? "status-medio" : "status-no");
        const startTitle = drvLeave
          ? "Tiene una novedad de día completo; edítala o elimínala para marcar el inicio de jornada"
          : "Marcar si el conductor inició la jornada (la hora de inicio cuenta para el cumplimiento)";
        return `<tr data-emp="${e.id}" data-att="${a.id || ""}" data-driver="1" data-drv-leave="${drvLeave ? "1" : "0"}" data-scheduled="${esc(scheduled)}">
          <td><b>${esc(e.full_name)}</b><div class="hint" style="margin:0">${esc(e.position || "")} · solo inicio de jornada</div></td>
          <td class="num">${fmtNum(e.workday_hours)} h</td>
          <td class="num"><span class="hint">—</span></td>
          <td><label class="driver-start" title="${esc(startTitle)}"><input type="checkbox" class="in-start" ${started ? "checked" : ""} ${drvLeave ? "disabled" : ""}> Inició jornada</label>${started && actual ? `<div class="hint" style="margin:2px 0 0">Inicio: <b>${esc(actual)}</b></div>` : (started ? '<div class="hint" style="margin:2px 0 0">Inicio: sin hora</div>' : "")}</td>
          <td class="num"><span class="hint">—</span></td>
          <td class="num hours-cell">—</td>
          <td class="num mins-cell">—</td>
          <td class="st-cell ${drvCls}">${drvStatus}</td>
          <td class="novelty-cell">${novelty}</td>
          <td class="actions-cell">${actions}</td>
        </tr>`;
      }
      return `<tr data-emp="${e.id}" data-att="${a.id || ""}" data-scheduled="${esc(scheduled)}">
        <td><b>${esc(e.full_name)}</b><div class="hint" style="margin:0">${esc(e.position || "")}</div></td>
        <td class="num">${fmtNum(e.workday_hours)} h</td>
        <td class="num"><input class="cell in-meal" type="number" min="0" step="1" value="${rowMeal}" title="Tiempo de comida individual del empleado (min)"></td>
        <td><input class="cell in-entry" type="time" value="${esc(actual)}" ${lockTime ? "disabled title=\"Solo el Administrador registra o corrige las horas\"" : ""}></td>
        <td><input class="cell in-exit" type="time" value="${esc(a.exit_time || "")}" ${lockTime ? "disabled title=\"Solo el Administrador registra o corrige las horas\"" : ""}></td>
        <td class="num hours-cell">${hours}</td>
        <td class="num mins-cell">${actual ? mins : "—"}</td>
        <td class="st-cell ${st.cls}">${st.label}</td>
        <td class="novelty-cell">${novelty}</td>
        <td class="actions-cell">${actions}</td>
      </tr>`;
    }).join("");

    tbody.querySelectorAll("tr[data-emp]").forEach(tr => {
      tr.dataset.savedSnap = attRowSnapshot(tr);
      if (tr.dataset.driver === "1") {
        const box = tr.querySelector(".in-start");
        if (box) {
          box.addEventListener("change", () => {
            recalcAttendanceRow(tr);
            attMarkRowDirty(tr);
            attQueueRowSave(tr);
            updateAttendanceSummary();
          });
        }
        return;
      }
      const entryEl = tr.querySelector(".in-entry");
      const exitEl = tr.querySelector(".in-exit");
      const mealEl = tr.querySelector(".in-meal");
      [entryEl, exitEl, mealEl].forEach(el => {
        if (!el) return;
        el.addEventListener("input", () => {
          recalcAttendanceRow(tr);
          attMarkRowDirty(tr);
          updateAttendanceSummary();
        });
        el.addEventListener("change", () => {
          recalcAttendanceRow(tr);
          attMarkRowDirty(tr);
          attQueueRowSave(tr);
          updateAttendanceSummary();
        });
        el.addEventListener("blur", () => {
          recalcAttendanceRow(tr);
          if (attMarkRowDirty(tr)) attQueueRowSave(tr);
          updateAttendanceSummary();
        });
      });
    });
    updateAttendanceSummary();
  } catch (err) {
    if (!options.silent) showAlert(err.message, "error");
  } finally {
    state.attLoading = false;
  }
}

async function restDayAll() {
  const d = $("#attDate").value;
  if (!d) { showAlert("Selecciona una fecha", "error"); return; }
  try {
    const prev = await api("/api/attendance/rest-day-all", { method: "POST", body: { work_date: d, dry_run: true } });
    if (!confirm(`Se marcarán ${prev.marked} empleados como descanso el ${d}. No se descuenta nada. ${prev.skipped} ya tienen marca o novedad y no se cambian. ¿Continuar?`)) return;
    const res = await apiWithHolidayConfirm("/api/attendance/rest-day-all", { method: "POST", body: { work_date: d } });
    showAlert(`Descanso marcado para ${res.marked} empleado(s)`, "success");
    await Promise.all([loadAttendanceDay(), loadCompliance()]);
  } catch (err) {
    if (!err.cancelled) showAlert(err.message, "error");
  }
}

/* ---------------- autoguardado de asistencia ---------------- */
let attSaveChain = Promise.resolve();
let attQueueCount = 0;

function attMarkRowDirty(tr) {
  const eid = Number(tr.dataset.emp);
  const snap = attRowSnapshot(tr);
  const saved = tr.dataset.savedSnap || "";
  if (snap !== saved) {
    state.attDirtyRows.add(eid);
    if (!tr._saving) attSetRowStatus(tr, "dirty", "Sin guardar");
    return true;
  }
  state.attDirtyRows.delete(eid);
  return false;
}

function attQueueRowSave(tr) {
  if (!tr || !tr.isConnected) return;
  if (tr._saveTimer) clearTimeout(tr._saveTimer);
  tr._saveTimer = setTimeout(() => {
    tr._saveTimer = null;
    if (!tr.isConnected) return;
    if (!attMarkRowDirty(tr)) return;
    attQueueCount++;
    attSaveChain = attSaveChain
      .then(() => attSaveRowNow(tr))
      .catch(() => {})
      .finally(() => { attQueueCount = Math.max(0, attQueueCount - 1); });
  }, 180);
}

function attRevertRowToSaved(tr) {
  const saved = tr.dataset.savedSnap;
  if (!saved) return;
  try {
    const snap = JSON.parse(saved);
    if (tr.dataset.driver === "1") {
      const box = tr.querySelector(".in-start");
      if (box) box.checked = !!snap.start;
    } else {
      const setVal = (sel, v) => { const el = tr.querySelector(sel); if (el) el.value = v == null ? "" : v; };
      setVal(".in-entry", snap.entry);
      setVal(".in-exit", snap.exit);
      setVal(".in-meal", snap.meal);
    }
  } catch (e) { /* nada */ }
}

async function attSaveRowNow(tr) {
  if (!tr || !tr.isConnected) return;
  const eid = Number(tr.dataset.emp);
  const workDate = $("#attDate") ? $("#attDate").value : "";
  if (!workDate) return;
  if (tr._retryTimer) { clearTimeout(tr._retryTimer); tr._retryTimer = null; }
  const snap = attRowSnapshot(tr);
  if (snap === tr.dataset.savedSnap) {
    state.attDirtyRows.delete(eid);
    if (!tr._saving) attSetRowStatus(tr, "", "");
    updateAttendanceSummary();
    return;
  }
  const payload = attPayloadForRow(tr);
  if (!payload) {
    // Fila sin datos que guardar (por ejemplo, comida en una fila vacía): no se crea registro.
    tr.dataset.savedSnap = snap;
    state.attDirtyRows.delete(eid);
    state.attSavingRows.delete(eid);
    attSetRowStatus(tr, "", "");
    updateAttendanceSummary();
    return;
  }
  tr._saving = true;
  state.attSavingRows.add(eid);
  attSetRowStatus(tr, "saving", "Guardando…");
  try {
    const body = { work_date: workDate, records: [payload.record] };
    let res = await api("/api/attendance/batch", { method: "POST", body });
    if (res && res.needs_holiday_confirm) {
      attSetRowStatus(tr, "saving", "Esperando confirmación…");
      const ok = await askConfirm({
        title: "Día festivo no laborado",
        html: `<p>${esc(res.message || "La fecha es día festivo no laborado. ¿Quiere realizar la acción?")}</p>`,
        okText: "Sí, continuar"
      });
      if (!ok) {
        attRevertRowToSaved(tr);
        tr.dataset.savedSnap = attRowSnapshot(tr);
        state.attDirtyRows.delete(eid);
        state.attSavingRows.delete(eid);
        tr._saving = false;
        attSetRowStatus(tr, "", "");
        recalcAttendanceRow(tr);
        updateAttendanceSummary();
        return;
      }
      body.confirm_holiday = true;
      res = await api("/api/attendance/batch", { method: "POST", body });
    }
    if (Array.isArray(res.rows) && res.rows.length) {
      const savedRow = attApplySavedRow(res.rows[0]);
      attUpdateRowMeta(tr, savedRow);
    }
    if (payload.arrival) {
      await api("/api/arrival/batch", {
        method: "POST",
        body: {
          record_date: workDate,
          tolerance_minutes: Number($("#attTolerance").value || 15),
          bonus_amount: 0,
          records: [payload.arrival]
        }
      });
      const arrList = state.attendanceArrivals || (state.attendanceArrivals = []);
      const ai = arrList.findIndex(a => Number(a.employee_id) === eid);
      if (ai >= 0) Object.assign(arrList[ai], payload.arrival);
      else arrList.push(Object.assign({ employee_id: eid }, payload.arrival));
    }
    tr.dataset.savedSnap = snap;
    tr._retryDelay = 0;
    tr._errAlerted = false;
    state.attSavingRows.delete(eid);
    tr._saving = false;
    const nowSnap = attRowSnapshot(tr);
    if (nowSnap !== snap) {
      state.attDirtyRows.add(eid);
      attSetRowStatus(tr, "dirty", "Sin guardar");
      attQueueRowSave(tr);
    } else {
      state.attDirtyRows.delete(eid);
      attSetRowStatus(tr, "ok", "Guardado");
    }
    updateAttendanceSummary();
    attScheduleSoftRefresh();
  } catch (err) {
    tr._saving = false;
    state.attSavingRows.delete(eid);
    state.attDirtyRows.add(eid);
    attSetRowStatus(tr, "err", "Error, reintentando");
    if (!tr._errAlerted) {
      tr._errAlerted = true;
      showAlert("No se pudo guardar la asistencia. Reintentando automáticamente…", "error");
    }
    const delay = Math.min((tr._retryDelay || 1500) * 2, 15000);
    tr._retryDelay = delay;
    if (tr._retryTimer) clearTimeout(tr._retryTimer);
    tr._retryTimer = setTimeout(() => {
      tr._retryTimer = null;
      if (tr.isConnected) attQueueRowSave(tr);
    }, delay);
    updateAttendanceSummary();
  }
}

function attCanAutoRefresh() {
  if (document.hidden) return false;
  const modalIds = ["attendanceEditModal", "noveltyConfirmModal", "confirmActionModal", "complianceDetailModal", "noveltyKpiModal", "attSummaryModal"];
  for (const id of modalIds) {
    const el = document.getElementById(id);
    if (el && !el.classList.contains("hidden")) return false;
  }
  const active = document.activeElement;
  const table = $("#attendanceTable");
  if (active && table && table.contains(active) && /^(INPUT|SELECT|TEXTAREA)$/.test(active.tagName)) return false;
  if (state.attDirtyRows && state.attDirtyRows.size) return false;
  if (state.attSavingRows && state.attSavingRows.size) return false;
  if (attQueueCount > 0) return false;
  return true;
}

function attScheduleSoftRefresh() {
  if (state.attRefreshTimer) clearTimeout(state.attRefreshTimer);
  state.attRefreshTimer = setTimeout(() => {
    state.attRefreshTimer = null;
    if (state.currentTab !== "attendance") return;
    if (!attCanAutoRefresh()) {
      attScheduleSoftRefresh();
      return;
    }
    loadAttendanceDay({ silent: true });
  }, 1200);
}

function startAttendanceAutoRefresh() {
  if (state.attAutoRefreshStarted) return;
  state.attAutoRefreshStarted = true;
  setInterval(() => {
    if (state.currentTab !== "attendance") return;
    if (!$("#attDate") || !$("#attDate").value) return;
    if (!attCanAutoRefresh()) return;
    loadAttendanceDay({ silent: true });
  }, 30000);
  window.addEventListener("beforeunload", (e) => {
    if (!state.attDirtyRows || !state.attDirtyRows.size) return;
    e.preventDefault();
    e.returnValue = "";
    return "";
  });
}

/* ---------------- edicion / borrado de registros ---------------- */
function findAttendanceRecord(id) {
  const pools = [
    state.attendanceRows || [],
    state.permitRows || [],
    (state.novelties && state.novelties.details) || []
  ];
  for (const pool of pools) {
    const r = pool.find(x => Number(x.id) === Number(id));
    if (r) {
      // Los detalles de Novedades usan alias (date, type, entry, exit); se
      // normalizan para que el modal de edición conserve tipo y horas reales.
      const rec = Object.assign({}, r);
      rec.work_date = rec.work_date || rec.date;
      if (!rec.absence_type && rec.type) rec.absence_type = rec.type;
      if ((rec.entry_time === undefined || rec.entry_time === null) && rec.entry != null) {
        rec.entry_time = rec.entry;
      }
      if ((rec.exit_time === undefined || rec.exit_time === null) && rec.exit != null) {
        rec.exit_time = rec.exit;
      }
      return rec;
    }
  }
  return null;
}

function fillAttendanceTypeSelect(selected) {
  const sel = $("#attEditType");
  if (!sel) return;
  sel.innerHTML = state.absenceTypes.map(t =>
    `<option value="${esc(t.name)}" ${t.name === selected ? "selected" : ""}>${esc(t.name)}</option>`
  ).join("");
}

function updateAttendanceEditTimed() {
  const row = $("#attEditTimedRow");
  if (!row) return;
  row.style.display = isTimedPermType($("#attEditType").value) ? "" : "none";
}

// El modal se comparte con Novedades y Permisos. Desde Asistencia se editan
// fecha, tipo de novedad, horas, comida, observación y soporte; solo cambia
// la unidad de comida (minutos en la tabla diaria, horas en Novedades/Permisos).
function setAttendanceEditMode(source, driver) {
  const simple = source === "attendance";
  const isDriver = !!driver;
  ["attEditTypeWrap", "attEditScheduledWrap", "attEditObservationWrap", "attEditSupportRow"].forEach(id => {
    const el = $("#" + id);
    if (el) el.style.display = "";
  });
  const scheduledWrap = $("#attEditScheduledWrap");
  if (scheduledWrap && isDriver) scheduledWrap.style.display = "none";
  const timesRow = $("#attEditTimesRow");
  if (timesRow) timesRow.style.display = isDriver ? "none" : "";
  const driverRow = $("#attEditDriverRow");
  if (driverRow) driverRow.classList.toggle("hidden", !isDriver);
  const title = $("#attEditTitle");
  if (title) {
    title.textContent = isDriver && simple
      ? "Inicio de jornada del conductor"
      : (simple ? "Editar asistencia" : "Editar novedad");
  }
  const mealLabel = $("#attEditMealLabel");
  if (mealLabel) mealLabel.textContent = simple ? "Comida (min)" : "Comida (h)";
  const mealInput = $("#attEditMeal");
  if (mealInput) mealInput.step = simple ? "1" : "0.5";
  updateAttendanceEditTimed();
}

// En conductores, una novedad de dia completo (permiso, sancion, vacaciones...)
// reemplaza el inicio de jornada. La falta automatica si se puede reemplazar
// marcando el inicio.
function syncDriverStartFromType() {
  const cb = $("#attEditStartOnly");
  const typeSel = $("#attEditType");
  if (!cb || !typeSel) return;
  if (!state.editingDriver) { cb.disabled = false; return; }
  const a = state.editingAttendance || {};
  const type = typeSel.value || "Ninguna";
  const autoFalta = a.origin === "Automática" && a.absence_type === "Falta injustificada"
    && type === "Falta injustificada";
  const fullDay = DRIVER_LEAVE_TYPES.includes(type) && !autoFalta;
  cb.disabled = fullDay;
  if (fullDay) cb.checked = false;
}

function openAttendanceEdit(id, source) {
  const a = findAttendanceRecord(id);
  if (!a) {
    showAlert("No encontré el registro. Actualiza la tabla e inténtalo de nuevo.", "error");
    return;
  }
  state.editingSource = source || "attendance";
  if (state.editingSource === "novelties") {
    const nm = $("#novEmployeeModal");
    if (nm) nm.classList.add("hidden");
  }
  const empForEdit = (state.activeEmployees || []).find(x => Number(x.id) === Number(a.employee_id))
    || { position: a.position };
  const driver = isDriverEmployee(empForEdit);
  state.editingDriver = driver;
  setAttendanceEditMode(state.editingSource, driver);
  state.editingAttendance = a;
  $("#attEditId").value = a.id;
  $("#attEditIntro").textContent =
    `${a.full_name || "Empleado"} · ${fmtDateShort(a.work_date)}${driver ? " · Conductor (inicio de jornada)" : ""}`;
  fillAttendanceTypeSelect(a.absence_type || "Ninguna");
  $("#attEditDate").value = a.work_date || state.today;
  $("#attEditScheduled").value = a.scheduled_entry || "07:00";
  $("#attEditEntry").value = a.entry_time || "";
  $("#attEditExit").value = a.exit_time || "";
  const canEditTimes = (state.currentUser || {}).role === "superadmin";
  $("#attEditEntry").disabled = !canEditTimes || driver;
  $("#attEditExit").disabled = !canEditTimes || driver;
  const fullDayLeave = driver && DRIVER_LEAVE_TYPES.includes(a.absence_type || "Ninguna")
    && !(a.origin === "Automática" && a.absence_type === "Falta injustificada");
  $("#attEditStartOnly").checked = !fullDayLeave && !!(a.origin === "Inicio de jornada" || a.entry_time);
  syncDriverStartFromType();
  if (state.editingSource === "attendance") {
    const fallbackMin = empForEdit && empForEdit.meal_minutes != null ? Number(empForEdit.meal_minutes) : 60;
    $("#attEditMeal").value = a.meal_hours != null
      ? Math.round(Number(a.meal_hours) * 60)
      : Math.round(fallbackMin);
  } else {
    $("#attEditMeal").value = a.meal_hours != null ? a.meal_hours : 1;
  }
  $("#attEditLateHours").value = a.discounted_hours != null ? a.discounted_hours : "";
  $("#attEditDiscountHours").value = a.discounted_hours != null ? a.discounted_hours : "";
  $("#attEditObservation").value = a.observation || "";
  $("#attEditFile").value = "";
  $("#attEditCurrentFile").textContent = a.attachment_path
    ? `📎 ${String(a.attachment_path).split("/").pop()}`
    : "Sin soporte";
  const warn = $("#attEditWarning");
  if (a.absence_type === "Remunerado" && !a.attachment_path) {
    warn.textContent = "Sin soporte, al cierre de quincena se convierte en Permiso no remunerado (se descuenta el día completo según el grupo del empleado).";
    warn.classList.remove("hidden");
  } else {
    warn.classList.add("hidden");
  }
  updateAttendanceEditTimed();
  $("#attendanceEditModal").classList.remove("hidden");
}

function closeAttendanceEdit() {
  const wasNovelties = state.editingSource === "novelties";
  $("#attendanceEditModal").classList.add("hidden");
  state.editingAttendance = null;
  state.editingDriver = false;
  if (wasNovelties && state.novEmployeeOpenId != null) {
    const emp = ((state.novelties && state.novelties.by_employee) || [])
      .find(e => Number(e.employee_id) === Number(state.novEmployeeOpenId));
    renderNovEmployeeModal(
      state.novEmployeeOpenId,
      (emp && emp.full_name) || state.novEmployeeName || "Empleado",
      (emp && emp.position) || ""
    );
  }
}

async function saveAttendanceEdit() {
  const a = state.editingAttendance;
  if (!a) return;
  const simple = state.editingSource === "attendance";
  const driver = !!state.editingDriver;
  const type = $("#attEditType").value || "Ninguna";
  const obs = $("#attEditObservation").value.trim();
  const btn = $("#attEditSave");
  btn.disabled = true;
  btn.textContent = "Guardando…";
  try {
    let path = a.attachment_path || null;
    const workDate = $("#attEditDate").value || a.work_date;
    const fileInput = $("#attEditFile");
    if (fileInput.files && fileInput.files.length) {
      path = await uploadIfAny(fileInput, workDate, workDate + "_" + a.employee_id);
    }
    const mealHours = simple
      ? Math.round(Math.max(0, Math.round(Number($("#attEditMeal").value || 0))) / 60 * 10000) / 10000
      : Number($("#attEditMeal").value || 0);
    let body;
    if (driver) {
      // Conductores: solo se guarda si iniciaron la jornada; sin horas.
      body = {
        work_date: workDate,
        scheduled_entry: a.scheduled_entry || "07:00",
        entry_time: null,
        exit_time: null,
        absence_type: type,
        observation: obs,
        attachment_path: path,
        start_only: $("#attEditStartOnly").checked
      };
    } else {
      body = {
        work_date: workDate,
        scheduled_entry: $("#attEditScheduled").value || "07:00",
        entry_time: $("#attEditEntry").value || null,
        exit_time: $("#attEditExit").value || null,
        meal_hours: mealHours,
        absence_type: type,
        observation: obs,
        attachment_path: path
      };
      if (isTimedPermType(type)) {
        body.discount_hours = Number($("#attEditDiscountHours").value || 0);
      }
    }
    await apiWithHolidayConfirm("/api/attendance/" + a.id, { method: "PUT", body });
    if (!driver && body.entry_time) {
      await api("/api/arrival/batch", {
        method: "POST",
        body: {
          record_date: workDate,
          tolerance_minutes: Number($("#attTolerance").value || 15),
          bonus_amount: 0,
          records: [{
            employee_id: a.employee_id,
            expected_time: body.scheduled_entry,
            actual_time: body.entry_time,
            notes: body.observation
          }]
        }
      });
    }
    closeAttendanceEdit();
    showAlert("Novedad actualizada y nómina recalculada", "success");
    await Promise.all([loadAttendanceDay(), loadCompliance()]);
    if (state.permitRows && state.permitRows.length) await loadPermitRecords();
    if (state.novPeriod && $("#novMonth").value) await refreshNoveltiesAfterChange();
  } catch (err) {
    if (!err.cancelled) showAlert(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Guardar cambios";
  }
}

async function deleteAttendance(id) {
  const a = findAttendanceRecord(id);
  const label = a
    ? `${a.full_name || "Empleado"} · ${fmtDateShort(a.work_date)} · ${a.absence_type || a.type || "Novedad"}`
    : `Registro #${id}`;
  if (!confirm(`¿Eliminar ${label}?\nEsta acción no se puede deshacer.`)) return;
  try {
    await api("/api/attendance/" + id, { method: "DELETE" });
    showAlert("Registro eliminado", "success");
    await Promise.all([loadAttendanceDay(), loadCompliance()]);
    if (state.permitRows && state.permitRows.length) await loadPermitRecords();
    if (state.novPeriod && $("#novMonth").value) await refreshNoveltiesAfterChange();
  } catch (err) {
    showAlert(err.message, "error");
  }
}

let pendingPermission = null;

function fmtDateShort(iso) {
  if (!iso) return "—";
  const parts = String(iso).split("-");
  return parts.length === 3 ? `${parts[2]}/${parts[1]}/${parts[0]}` : iso;
}

function permSelectedEmployee() {
  const eid = Number($("#permEmployee").value || 0);
  return (state.activeEmployees || []).find(e => Number(e.id) === eid) || null;
}

function permRestDay(iso, emp) {
  if (holidayName(iso)) return true;
  const wd = new Date(iso + "T12:00:00").getDay();
  if (wd === 0) return true;
  if (emp && (emp.work_days || "L-S") === "L-V" && wd === 6) return true;
  return false;
}

function permNonWorkingReason(iso, emp) {
  const hname = holidayName(iso);
  if (hname) return "Festivo: " + hname + " (se omite)";
  return permRestDay(iso, emp) ? "Día de descanso (se omite)" : "";
}

function ensureCalendarMonth() {
  if (!state.calendarMonth) {
    const base = ($("#permStart") && $("#permStart").value) || state.today || localIsoDate();
    state.calendarMonth = String(base).slice(0, 7);
  }
}

function calendarSelectedInfo() {
  const emp = permSelectedEmployee();
  const dates = [...new Set(state.calendarDraft || [])].sort();
  const working = dates.filter(d => !permRestDay(d, emp));
  const skipped = dates.filter(d => permRestDay(d, emp));
  const holidays = skipped.filter(d => !!holidayName(d));
  const rest = skipped.filter(d => !holidayName(d));
  return { dates, working, skipped, holidays, rest };
}

function updateCalendarInfo() {
  const el = $("#calSelectedInfo");
  if (!el) return;
  const { dates, working, skipped, holidays } = calendarSelectedInfo();
  if (!dates.length) {
    el.textContent = "Sin días elegidos en el calendario: se usará el rango Desde–Hasta.";
    return;
  }
  const parts = [`${working.length} día(s) laboral(es): ${working.map(fmtDateShort).join(", ") || "ninguno"}`];
  if (skipped.length) {
    parts.push(`${skipped.length} de descanso/festivo se omitirán`);
    if (holidays.length) parts.push("Festivos: " + holidays.map(d => fmtDateShort(d) + " (" + holidayName(d) + ")").join(", "));
  }
  el.textContent = parts.join(" · ");
}

function toggleCalendarDate(iso) {
  state.calendarDraft = state.calendarDraft || [];
  const idx = state.calendarDraft.indexOf(iso);
  if (idx >= 0) state.calendarDraft.splice(idx, 1);
  else state.calendarDraft.push(iso);
  state.calendarDraft.sort();
  renderPermCalendar();
  updatePermHoursHint();
}

function renderPermCalendar() {
  const box = $("#permCalendar");
  if (!box) return;
  ensureCalendarMonth();
  const [y, m] = state.calendarMonth.split("-").map(Number);
  const monthNames = ["enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
  const monthLabel = $("#calMonthLabel");
  if (monthLabel) monthLabel.textContent = `${monthNames[m - 1]} ${y}`;
  const emp = permSelectedEmployee();
  const selected = new Set(state.calendarDraft || []);
  const first = new Date(y, m - 1, 1);
  const daysInMonth = new Date(y, m, 0).getDate();
  const startOffset = (first.getDay() + 6) % 7; // lunes = 0
  const dows = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"];
  let html = dows.map(d => `<div class="cal-dow">${d}</div>`).join("");
  for (let i = 0; i < startOffset; i++) html += `<div class="cal-empty"></div>`;
  const today = state.today || localIsoDate();
  for (let day = 1; day <= daysInMonth; day++) {
    const iso = `${y}-${String(m).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
    const off = permRestDay(iso, emp);
    const hname = holidayName(iso);
    const cls = ["cal-day", off ? "off" : "", hname ? "holiday" : "", selected.has(iso) ? "selected" : "",
      iso === today ? "today" : ""].filter(Boolean).join(" ");
    const title = permNonWorkingReason(iso, emp) || "Día laboral";
    html += `<button type="button" class="${cls}" data-date="${iso}" title="${esc(title)}">${day}</button>`;
  }
  box.innerHTML = html;
  box.querySelectorAll("button[data-date]").forEach(btn => {
    btn.addEventListener("click", () => toggleCalendarDate(btn.dataset.date));
  });
  updateCalendarInfo();
}

function collectPermissionRange() {
  const eid = $("#permEmployee").value;
  const type = $("#permType").value;
  const timed = isTimedPermType(type);
  const lateHours = timed ? Number($("#permLateHours").value || 0) : 0;
  const discountHours = timed ? Number($("#permDiscountHours").value || 0) : 0;
  const expected = $("#permExpectedTime").value || null;
  const rawNotes = $("#permNotes").value.trim();
  const noteParts = [];
  if (expected) noteParts.push(`Entrada programada autorizada: ${expected}.`);
  if (timed && (lateHours > 0 || discountHours > 0)) {
    noteParts.push(`Retardo/salida anticipada: ${lateHours} h registradas, ${discountHours} h descontadas.`);
  }
  if (rawNotes) noteParts.push(rawNotes);
  const cal = calendarSelectedInfo();
  const useCalendar = cal.dates.length > 0;
  let start = $("#permStart").value;
  let end = $("#permEnd").value;
  let days;
  if (!eid) { showAlert("Selecciona un empleado", "error"); return null; }
  if (useCalendar) {
    if (!cal.working.length) {
      showAlert("Los días elegidos en el calendario son de descanso; elige al menos un día laboral.", "error");
      return null;
    }
    start = cal.working[0];
    end = cal.working[cal.working.length - 1];
    days = cal.working.length;
  } else {
    if (!start || !end) { showAlert("Elige días en el calendario o completa Desde y Hasta", "error"); return null; }
    if (end < start) { showAlert("La fecha final no puede ser anterior a la inicial", "error"); return null; }
    days = Math.round((Date.parse(end) - Date.parse(start)) / 86400000) + 1;
  }
  if (timed && discountHours > 12) { showAlert("Las horas a descontar no pueden superar 12", "error"); return null; }
  const emp = permSelectedEmployee();
  const refDate = (useCalendar ? start : null) || $("#permStart").value || state.today;
  const hourly = employeeHourlyDaily(emp, refDate) / (Number(emp && emp.workday_hours) || 12);
  return {
    eid: Number(eid), start, end, type, timed, lateHours, discountHours,
    expected, notes: noteParts.join(" "), days,
    dates: useCalendar ? cal.dates : null,
    skippedRest: useCalendar ? cal.skipped : [],
    employee: emp ? emp.full_name : ("Empleado #" + eid),
    hourly, discountMoney: discountHours * hourly,
    fileInput: $("#permFile")
  };
}

function openPermissionConfirm() {
  const data = collectPermissionRange();
  if (!data) return;
  pendingPermission = data;
  const rows = [
    ["Empleado", data.employee],
    ["Novedad", data.type]
  ];
  if (data.dates) {
    rows.push(["Días laborales (" + data.days + ")", data.dates
      .filter(d => !data.skippedRest.includes(d)).map(fmtDateShort).join(", ")]);
    if (data.skippedRest.length) {
      rows.push(["Días de descanso/festivo omitidos", data.skippedRest.map(d =>
        fmtDateShort(d) + (holidayName(d) ? " (festivo)" : "")).join(", ") + " (no se descuentan)"]);
    }
  } else {
    rows.push(["Desde", fmtDateShort(data.start)]);
    rows.push(["Hasta", fmtDateShort(data.end)]);
    rows.push(["Días", data.days + (data.days === 1 ? " día" : " días")]);
  }
  if (data.timed) {
    rows.push(["Horas de retardo", fmtNum(data.lateHours) + " h"]);
    rows.push(["Horas a descontar", fmtNum(data.discountHours) + " h" +
      (data.discountHours > 0 ? " ≈ " + fmtMoney2(data.discountMoney) : " (sin descuento)")]);
  }
  if (data.expected) rows.push(["Entrada programada", data.expected]);
  const file = data.fileInput && data.fileInput.files && data.fileInput.files[0];
  rows.push(["Soporte", file ? file.name : "Sin soporte"]);
  if (data.notes) rows.push(["Observación", data.notes]);
  $("#noveltyConfirmBody").innerHTML = rows.map(([k, v]) =>
    `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("");
  const warn = $("#noveltyConfirmWarning");
  if (data.type === "Remunerado" && !file) {
    const emp = permSelectedEmployee();
    const pkg = employeeDailyPackage(emp, data.start);
    warn.textContent = `Este Remunerado no tiene soporte. Al cerrar la quincena se convertirá en Permiso no remunerado (descuento del día según su grupo: ${fmtMoney(pkg)} por día).`;
    warn.classList.remove("hidden");
  } else {
    warn.classList.add("hidden");
  }
  $("#noveltyConfirmModal").classList.remove("hidden");
  $("#noveltyConfirmOk").focus();
}

function closePermissionConfirm() {
  $("#noveltyConfirmModal").classList.add("hidden");
  pendingPermission = null;
}

async function confirmPermissionRange() {
  if (!pendingPermission) return;
  const data = pendingPermission;
  const btn = $("#noveltyConfirmOk");
  btn.disabled = true;
  btn.textContent = "Registrando…";
  try {
    const path = await uploadIfAny(data.fileInput, data.start, data.start + "_permiso_" + data.eid);
    const body = {
      employee_id: data.eid,
      absence_type: data.type, attachment_path: path, notes: data.notes,
      expected_time: data.expected, discount_hours: data.discountHours
    };
    if (data.dates && data.dates.length) {
      body.dates = data.dates;
    } else {
      body.start_date = data.start;
      body.end_date = data.end;
    }
    const res = await apiWithHolidayConfirm("/api/permissions/range", { method: "POST", body });
    closePermissionConfirm();
    let msg = `Novedad "${data.type}" registrada en ${res.saved} día(s)`;
    if (res.skipped && res.skipped.length) {
      msg += `. Se omitieron ${res.skipped.length} día(s) no laborable(s) o anterior(es) al ingreso: ${res.skipped.map(fmtDateShort).join(", ")}`;
    }
    showAlert(msg, "success");
    $("#permFile").value = "";
    $("#permNotes").value = "";
    $("#permExpectedTime").value = "";
    $("#permLateHours").value = "";
    $("#permDiscountHours").value = "";
    state.calendarDraft = [];
    renderPermCalendar();
    updatePermHoursHint();
    await Promise.all([loadAttendanceDay(), loadCompliance()]);
    await loadPermitRecords();
  } catch (err) {
    if (!err.cancelled) showAlert(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Sí, registrar";
  }
}

/* ---------------- cumplimiento ---------------- */
const COMPLIANCE_LABELS = {
  cumple: ["✅ Cumple", "status-cumple"],
  medio: ["⚠️ Medio", "status-medio"],
  no_cumple: ["❌ No cumple", "status-no"],
  novedad: ["📝 Novedad", "status-medio"],
  sin_registro: ["Sin registro", "status-no"],
  pendiente: ["Pendiente", ""]
};
const WEEKDAY_SHORT = ["Dom", "Lun", "Mar", "Mié", "Jue", "Vie", "Sáb"];

async function loadCompliance() {
  const month = $("#arrMonth").value;
  if (!month) return;
  try {
    const tol = Number(($("#attTolerance") || {}).value || 15);
    const rows = await api("/api/compliance-summary?month=" + encodeURIComponent(month) + "&tolerance=" + tol);
    state.complianceRows = rows || [];
    const tbody = $("#complianceTable");
    if (!rows || !rows.length) {
      tbody.innerHTML = `<tr><td colspan="10" class="empty">Sin datos.</td></tr>`;
      return;
    }
    tbody.innerHTML = rows.map(r => {
      const total = Number(r.total || 0);
      const pct = total ? Math.round((Number(r.cumple || 0) / total) * 100) : 0;
      const novTitle = Object.entries(r.novelty_types || {}).map(([k, v]) => `${k}: ${v}`).join(" · ");
      return `<tr>
        <td>${esc(r.full_name)}</td>
        <td>${esc(r.position || "")}</td>
        <td class="num status-cumple">${r.cumple || 0}</td>
        <td class="num status-medio">${r.medio || 0}</td>
        <td class="num status-no">${r.no_cumple || 0}</td>
        <td class="num">${total}</td>
        <td class="num"><b>${pct}%</b></td>
        <td class="num" title="${esc(novTitle)}">${r.novedades || 0}</td>
        <td class="num">${r.sin_registro || 0}</td>
        <td><button class="btn small secondary" type="button" onclick="openComplianceDetail(${r.employee_id})">Ver días</button></td>
      </tr>`;
    }).join("");
  } catch (err) { showAlert(err.message, "error"); }
}

function openComplianceDetail(employeeId) {
  const row = (state.complianceRows || []).find(r => Number(r.employee_id) === Number(employeeId));
  if (!row) return;
  const month = $("#arrMonth").value || "";
  $("#complianceDetailTitle").textContent = "Detalle diario · " + row.full_name;
  const novEntries = Object.entries(row.novelty_types || {});
  const novText = novEntries.length ? " (" + novEntries.map(([k, v]) => k + ": " + v).join(", ") + ")" : "";
  $("#complianceDetailSummary").innerHTML = `<div class="hint" style="margin-bottom:8px">
    Mes ${esc(month)} · Cargo: ${esc(row.position || "")} ·
    ✅ ${row.cumple || 0} · ⚠️ ${row.medio || 0} · ❌ ${row.no_cumple || 0} ·
    Días evaluados: ${row.total || 0} · % Cumplimiento: <b>${Math.round(Number(row.compliance_pct || 0))}%</b> ·
    Novedades: ${row.novedades || 0}${esc(novText)} · Descansos/festivos: ${row.rest_days || 0}
  </div>`;
  const days = row.days || [];
  $("#complianceDetailBody").innerHTML = days.length ? days.map(d => {
    const st = COMPLIANCE_LABELS[d.status] || [d.status, ""];
    const wd = new Date(d.date + "T12:00:00").getDay();
    const absence = d.absence && d.absence !== "Ninguna"
      ? esc(d.absence) + (d.origin === "Automática" ? " (automática)" : "")
      : "—";
    const late = d.minutes_late == null ? "—" : d.minutes_late;
    return `<tr>
      <td>${esc(fmtDateShort(d.date))}</td>
      <td>${WEEKDAY_SHORT[wd] || ""}</td>
      <td>${st[0]}</td>
      <td>${esc(d.expected || "—")}</td>
      <td>${esc(d.actual || (d.status === "cumple" && d.driver ? "Inicio registrado" : "—"))}</td>
      <td class="num ${st[1]}">${late}</td>
      <td>${absence}</td>
      <td class="num">${d.worked_hours ? fmtNum(d.worked_hours) : "—"}</td>
    </tr>`;
  }).join("") : `<tr><td colspan="8" class="empty">Sin días para mostrar en este mes.</td></tr>`;
  $("#complianceDetailModal").classList.remove("hidden");
}

function closeComplianceDetail() {
  $("#complianceDetailModal").classList.add("hidden");
}

/* ---------------- bono por cumplimiento ---------------- */
const BONUS_AMOUNTS = { 1: 170000, 2: 130000, 3: 90000, 4: 70000, 5: 40000 };

async function loadPunctuality() {
  const month = $("#bonusMonth").value;
  const tbody = $("#punctualityTable");
  if (!tbody) return;
  if (!month) {
    tbody.innerHTML = `<tr><td colspan="11" class="empty">Selecciona un mes.</td></tr>`;
    return;
  }
  try {
    const rows = await api("/api/punctuality-ranking?month=" + encodeURIComponent(month));
    state.punctuality = rows;
    renderPunctuality();
  } catch (err) { showAlert(err.message, "error"); }
}

function renderPunctuality() {
  const tbody = $("#punctualityTable");
  const hint = $("#punctualityHint");
  if (!tbody) return;
  const rows = state.punctuality || [];
  const month = $("#bonusMonth").value;
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="11" class="empty">No hay llegadas registradas en ${esc(month || "")}.</td></tr>`;
    if (hint) hint.textContent = "";
    return;
  }
  const assigned = {};
  (state.bonusPositions || []).forEach(p => { assigned[p.employee_id] = p; });
  tbody.innerHTML = rows.map(r => {
    const top = Number(r.rank) <= 5;
    const asg = assigned[r.employee_id];
    const puesto = asg
      ? `<span class="badge active">${asg.position}.°</span>`
      : (top ? `<span class="badge gold">Top ${r.rank}</span>` : `<span class="badge neutral">—</span>`);
    const action = top
      ? (asg
          ? `<span class="hint">Ya postulado</span>`
          : `<button class="btn small" onclick="postulateRank(${r.rank})">Postular ${r.rank}.°</button>`)
      : "";
    return `<tr class="${top ? "top-rank" : ""}">
      <td class="num">${r.rank}</td>
      <td><b>${esc(r.employee)}</b></td>
      <td>${esc(r.position || "")}</td>
      <td class="num">${r.total}</td>
      <td class="num status-cumple">${r.cumple}</td>
      <td class="num status-medio">${r.medio}</td>
      <td class="num status-no">${r.no_cumple}</td>
      <td class="num"><b>${r.compliance_pct}%</b></td>
      <td class="num">${r.avg_minutes_late}</td>
      <td>${puesto}</td>
      <td>${action}</td>
    </tr>`;
  }).join("");
  if (hint) {
    const top5 = rows.slice(0, 5)
      .map(r => `${r.rank}. ${r.employee} (${r.cumple}/${r.total})`)
      .join(" · ");
    hint.innerHTML = `<b>Top 5:</b> ${esc(top5)}`;
  }
}

async function loadBonusPositions() {
  const period = $("#bonusMonth").value;
  try {
    const rows = await api("/api/bonus-positions?period=" + encodeURIComponent(period || ""));
    state.bonusPositions = rows;
    const tbody = $("#bpTable");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty">No hay puestos asignados en ${esc(period)}.</td></tr>`;
    } else {
      tbody.innerHTML = rows.map(b => `<tr>
        <td>${esc(b.period)}</td>
        <td>${esc(b.full_name)}</td>
        <td class="num">${b.position}.°</td>
        <td class="num">${fmtMoney(b.amount)}</td>
        <td>${esc(b.notes || "")}</td>
        <td><button class="btn small danger" onclick="deleteBonusPosition(${b.id})">Eliminar</button></td>
      </tr>`).join("");
    }
    renderPunctuality();
  } catch (err) { showAlert(err.message, "error"); }
}

async function assignBonusPositionApi(eid, period, position, notes, amount) {
  await api("/api/bonus-positions", {
    method: "POST",
    body: {
      employee_id: Number(eid), period: period, position: Number(position),
      amount: Number(amount || BONUS_AMOUNTS[position] || 0), notes: notes || ""
    }
  });
}

async function postulateRank(rank) {
  const row = (state.punctuality || []).find(r => Number(r.rank) === Number(rank));
  if (!row) return;
  const period = $("#bonusMonth").value;
  if (!period) { showAlert("Selecciona el mes", "error"); return; }
  const amount = BONUS_AMOUNTS[rank] || 0;
  if (!confirm(`¿Postular a ${row.employee} en el puesto ${rank}.° por ${fmtMoney(amount)}?`)) return;
  try {
    await assignBonusPositionApi(row.employee_id, period, rank,
      `Ranking: ${row.cumple}/${row.total} llegadas a tiempo (${row.compliance_pct}%)`, amount);
    showAlert("Puesto asignado", "success");
    await loadBonusPositions();
    await loadDashboard();
  } catch (err) { showAlert(err.message, "error"); }
}

async function autoPostulateTop5() {
  const period = $("#bonusMonth").value;
  if (!period) { showAlert("Selecciona el mes", "error"); return; }
  if (!state.punctuality.length) await loadPunctuality();
  if (!state.punctuality.length) {
    showAlert("No hay llegadas registradas en ese mes", "error");
    return;
  }
  if (!confirm(`Se asignarán los puestos 1.° a 5.° de ${period} según el ranking de puntualidad. Esto reemplaza los puestos ya asignados en ese mes. ¿Continuar?`)) return;
  try {
    const res = await api("/api/bonus-positions/auto", {
      method: "POST", body: { period: period, replace: true }
    });
    showAlert(`Top 5 postulado: ${res.assigned.length} puesto(s)`, "success");
    await loadBonusPositions();
    await loadDashboard();
  } catch (err) { showAlert(err.message, "error"); }
}

async function assignBonusPosition() {
  const eid = $("#bpEmp").value;
  const period = $("#bonusMonth").value;
  const position = Number($("#bpPosition").value);
  const notes = $("#bpNotes").value.trim();
  if (!eid) { showAlert("Selecciona un empleado", "error"); return; }
  if (!period) { showAlert("Selecciona el mes", "error"); return; }
  const sel = $("#bpEmp");
  const name = sel.selectedOptions && sel.selectedOptions[0]
    ? sel.selectedOptions[0].textContent : "el empleado";
  if (!confirm(`¿Asignar el puesto ${position}.° a ${name} en ${period} por ${fmtMoney(BONUS_AMOUNTS[position])}?`)) return;
  try {
    await assignBonusPositionApi(eid, period, position, notes, BONUS_AMOUNTS[position]);
    showAlert("Puesto asignado", "success");
    $("#bpNotes").value = "";
    await loadBonusPositions();
    await loadDashboard();
  } catch (err) { showAlert(err.message, "error"); }
}

async function deleteBonusPosition(id) {
  if (!confirm("¿Eliminar esta asignación de puesto?")) return;
  try {
    await api("/api/bonus-positions/" + id, { method: "DELETE" });
    showAlert("Asignación eliminada", "success");
    await loadBonusPositions();
    await loadDashboard();
  } catch (err) { showAlert(err.message, "error"); }
}

/* ---------------- bonos ---------------- */
async function initBonusesTab() {
  if (!state.activeEmployees) await loadActiveEmployeesForSelects();
  await loadBonusPositions();
  await loadPunctuality();
  await loadBonuses();
}

async function saveBonus() {
  const eid = $("#bonusEmployee").value;
  const amount = Number($("#bonusAmount").value || 0);
  if (!eid) { showAlert("Selecciona un empleado", "error"); return; }
  if (amount <= 0) { showAlert("El monto debe ser mayor a cero", "error"); return; }
  try {
    await api("/api/bonuses", {
      method: "POST",
      body: {
        employee_id: Number(eid),
        bonus_date: $("#bonusDate").value,
        concept: $("#bonusConcept").value.trim(),
        amount: amount,
        authorized_by: $("#bonusAuthorized").value.trim(),
        observation: $("#bonusObservation").value.trim()
      }
    });
    showAlert("Bono registrado", "success");
    $("#bonusAmount").value = 0;
    $("#bonusConcept").value = "";
    $("#bonusObservation").value = "";
    await loadBonuses();
    await loadDashboard();
  } catch (err) { showAlert(err.message, "error"); }
}

async function loadBonuses() {
  const month = $("#bonusMonth").value;
  try {
    const rows = await api("/api/bonuses?month=" + encodeURIComponent(month || ""));
    const tbody = $("#bonusesTable");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty">No hay bonos registrados en ${esc(month)}.</td></tr>`;
      return;
    }
    tbody.innerHTML = rows.map(b => `<tr>
      <td>${esc(b.bonus_date)}</td>
      <td>${esc(b.full_name)}</td>
      <td>${esc(b.concept || "")}</td>
      <td class="num">${fmtMoney(b.amount)}</td>
      <td>${esc(b.authorized_by || "")}</td>
      <td>${esc(b.observation || "")}</td>
      <td><button class="btn small danger" onclick="deleteBonus(${b.id})">Eliminar</button></td>
    </tr>`).join("");
  } catch (err) { showAlert(err.message, "error"); }
}

async function deleteBonus(id) {
  if (!confirm("¿Eliminar este bono?")) return;
  try {
    await api("/api/bonuses/" + id, { method: "DELETE" });
    showAlert("Bono eliminado", "success");
    await loadBonuses();
  } catch (err) { showAlert(err.message, "error"); }
}

/* ---------------- resumen / reportes ---------------- */
function currentQuincena(month) {
  const now = new Date();
  const currentMonth = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
  if (month && month !== currentMonth) return null;
  return now.getDate() <= 15 ? "q1" : "q2";
}

function setReportPeriod(period) {
  state.reportPeriod = period;
  $$("#quincenaSwitch button").forEach(b =>
    b.classList.toggle("active", b.dataset.period === period));
}

function setProbPeriod(period) {
  state.probationPeriod = period;
  $$("#probPeriod button").forEach(b =>
    b.classList.toggle("active", b.dataset.period === period));
}

async function fillPayslipEmployees() {
  if (!state.activeEmployees) await loadActiveEmployeesForSelects();
  const sel = $("#payslipEmployee");
  const current = sel.value;
  sel.innerHTML = (state.activeEmployees || []).map(e =>
    `<option value="${e.id}">${esc(e.full_name)}</option>`).join("");
  if (current) sel.value = current;
}

function openPayslip() {
  const month = $("#sumMonth").value;
  const eid = $("#payslipEmployee").value;
  const period = $("#payslipPeriod").value;
  if (!month || !eid) { showAlert("Selecciona el mes y el empleado", "error"); return; }
  window.open(`/api/payslip?employee_id=${encodeURIComponent(eid)}&month=${encodeURIComponent(month)}&period=${encodeURIComponent(period)}`, "_blank");
}

async function loadSummary() {
  const month = $("#sumMonth").value;
  if (!month) return;
  fillPayslipEmployees();
  if (!state.reportPeriod) setReportPeriod(currentQuincena(month) || "q1");
  const period = state.reportPeriod;
  setReportPeriod(period);
  try {
    const data = await api(`/api/summary?month=${month}&period=${period}&group=planta&pay_rest_day=0`);
    $("#quincenaReports").innerHTML = renderSummaryCard(period, data, "planta", true);
  } catch (err) { showAlert(err.message, "error"); }
}

function renderSummaryCard(period, data, group, showClose) {
  const t = data.totals;
  const title = period === "q1" ? "Primera quincena" : "Segunda quincena";
  const label = period === "q1" ? "1 – 15" : "16 – fin de mes";
  const loanDetailHtml = r => {
    const det = (r.loan_details || []).map(l =>
      `${esc(l.concept || "Préstamo")}${l.number ? ` #${esc(l.number)}` : ""}: ${fmtMoney(l.amount)}`).join("<br>");
    return det ? `<div class="hint" style="margin:0;white-space:normal">${det}</div>` : "";
  };
  const rows = data.rows.map(r => `<tr>
      <td class="num">${r.n}</td>
      <td><b>${esc(r.employee)}</b><div class="hint" style="margin:0">${esc(r.code || "")}${r.sanction_weeks ? ` · ${r.sanction_weeks} sem. con dominical` : ""}</div></td>
      <td><span class="badge ${r.status === "Activo" ? "active" : "inactive"}">${esc(r.status)}</span></td>
      <td class="num">${fmtNum(r.dias_laborados)}</td>
      <td class="num">${fmtNum(r.dias_programados)}</td>
      <td class="num${Number(r.dias_sin_registro) > 0 ? " warn-cell" : ""}">${fmtNum(r.dias_sin_registro)}</td>
      <td class="num">${fmtNum(r.dias_no_laborados_pagados)}</td>
      <td class="num">${fmtNum(r.dias_base)}</td>
      <td class="num" title="Ausencias: ${fmtNum(r.dias_ausencia)} + Dominical semanal: ${fmtNum(r.dominical_extra_dias)}">${fmtNum(r.dias_descontados)}</td>
      <td class="num"><b>${fmtNum(r.dias_pagados)}</b></td>
      <td class="num">${fmtNum(r.worked_hours)}</td>
      <td class="num">${fmtMoney(r.base_salary)}</td>
      <td class="num">${fmtMoney(r.transport_total)}</td>
      <td class="num">${fmtMoney(r.contractual_bonus)}</td>
      <td class="num">${fmtMoney(r.manual_bonus)}</td>
      <td class="num">${fmtMoney(r.festive_bonus)}</td>
      <td class="num"><b>${fmtMoney(r.total_devengado)}</b></td>
      <td class="num">${fmtMoney(r.discount_day)}</td>
      <td class="num">${fmtMoney(r.discount_transport)}</td>
      <td class="num">${fmtMoney(r.discount_bonus)}</td>
      <td class="num">${fmtMoney(r.health_discount + r.pension_discount)}</td>
      <td class="num">${fmtMoney(r.hour_discount)}</td>
      <td class="num">${fmtMoney(r.manual_discount)}</td>
      <td class="num">${fmtMoney(r.loan_discount)}${loanDetailHtml(r)}</td>
      <td class="num"><b>${fmtMoney(r.total_deducciones)}</b></td>
      <td class="num"><b>${fmtMoney(r.net)}</b></td>
    </tr>`).join("");
  const body = rows || `<tr><td colspan="27" class="empty">Sin empleados en esta quincena.</td></tr>`;

  return `<div class="card" data-quincena="${period}" data-group="${group}">
    <h2>${title} <span class="badge gold">${label}</span></h2>
    <div class="hint">
      Periodo: ${data.start} a ${data.end} · Días base: <b>${fmtNum(t.dias_base)}</b>
      · Días descontados: <b>${fmtNum(t.dias_descontados)}</b> · Días a pagar: <b>${fmtNum(t.dias_pagados)}</b><br>
      Devengos: <b>${fmtMoney(t.total_devengado)}</b>
      · Deducciones: <b>−${fmtMoney(t.total_deducciones)}</b>
      (incluye préstamos ${fmtMoney(t.loan_discount)})
      · Neto a pagar: <b>${fmtMoney(t.net)}</b>
    </div>
    <div class="kpi" style="margin-bottom:14px">
      <div class="box"><div class="label">Días base</div><div class="value">${fmtNum(t.dias_base)}</div></div>
      <div class="box"><div class="label">Días descontados</div><div class="value">${fmtNum(t.dias_descontados)}</div></div>
      <div class="box green"><div class="label">Días a pagar</div><div class="value">${fmtNum(t.dias_pagados)}</div></div>
      <div class="box"><div class="label">Horas trabajadas</div><div class="value">${fmtNum(t.worked_hours)} h</div></div>
      <div class="box"><div class="label">Devengos</div><div class="value">${fmtMoney(t.total_devengado)}</div></div>
      <div class="box orange"><div class="label">Deducciones</div><div class="value">${fmtMoney(t.total_deducciones)}</div></div>
      <div class="box orange"><div class="label">Préstamos</div><div class="value">${fmtMoney(t.loan_discount)}</div></div>
      <div class="box brand"><div class="label">Neto a pagar</div><div class="value">${fmtMoney(t.net)}</div></div>
    </div>
    <div class="hint" style="margin-top:-6px">
      <b>D. lab.</b> = días con trabajo registrado (sin domingos/festivos trabajados, que van en Festivo). <b>D. prog.</b> = días que debía laborar según su jornada (L-V o L-S, sin festivos) dentro de la vinculación. <b>D. sin reg.</b> = días programados sin marca ni novedad (revisar). <b>D. no lab.</b> = días no laborados pagados (descanso, vacaciones, remunerado, incapacidad y días no programados). <b>D. base</b> = días de la quincena dentro de la vinculación; <b>D. desc.</b> = ausencias (permisos no remunerados + faltas/suspensiones) + 1 dominical por semana con sanción (solo planta); <b>D. a pagar</b> = base − descontados.<br>
      Puente: <b>D. base = D. lab. + D. no lab. + Ausencias + D. sin reg.</b> (Ausencias = D. desc. − dominical semanal; pase el cursor por D. desc. para ver el detalle). El PDF incluye el anexo de reconciliación de días y el desglose completo de devengos y deducciones.
    </div>
    <div class="table-wrap" style="max-height:60vh">
      <table>
        <thead>
          <tr>
            <th class="num">N</th><th>Empleado</th><th>Estado</th>
            <th class="num">D. lab.</th><th class="num">D. prog.</th><th class="num">D. sin reg.</th><th class="num">D. no lab.</th>
            <th class="num">D. base</th><th class="num" title="Ausencias + dominical semanal">D. desc.</th><th class="num">D. a pagar</th>
            <th class="num">H. trab.</th>
            <th class="num">Sueldo $</th><th class="num">Auxilio $</th><th class="num">Bono $</th>
            <th class="num">Bono adic. $</th><th class="num">Festivo $</th><th class="num">Devengos $</th>
            <th class="num">Desc. día $</th><th class="num">Desc. aux. $</th><th class="num">Desc. bono $</th>
            <th class="num">Ley $</th><th class="num">Horas $</th><th class="num">Otros $</th><th class="num">Préstamos $</th>
            <th class="num">Deducciones $</th><th class="num">Neto $</th>
          </tr>
        </thead>
        <tbody>${body}</tbody>
        <tfoot>
          <tr>
            <td colspan="3">TOTALES</td>
            <td class="num">${fmtNum(t.days_worked)}</td>
            <td class="num">${fmtNum(t.dias_programados)}</td>
            <td class="num">${fmtNum(t.dias_sin_registro)}</td>
            <td class="num">${fmtNum(t.dias_no_laborados_pagados)}</td>
            <td class="num">${fmtNum(t.dias_base)}</td>
            <td class="num" title="Ausencias: ${fmtNum(t.dias_ausencia)} + Dominical semanal: ${fmtNum(t.dominical_extra_dias)}">${fmtNum(t.dias_descontados)}</td>
            <td class="num">${fmtNum(t.dias_pagados)}</td>
            <td class="num">${fmtNum(t.worked_hours)}</td>
            <td class="num">${fmtMoney(t.base_salary)}</td>
            <td class="num">${fmtMoney(t.transport_total)}</td>
            <td class="num">${fmtMoney(t.contractual_bonus)}</td>
            <td class="num">${fmtMoney(t.manual_bonus)}</td>
            <td class="num">${fmtMoney(t.festive_bonus)}</td>
            <td class="num">${fmtMoney(t.total_devengado)}</td>
            <td class="num">${fmtMoney(t.discount_day)}</td>
            <td class="num">${fmtMoney(t.discount_transport)}</td>
            <td class="num">${fmtMoney(t.discount_bonus)}</td>
            <td class="num">${fmtMoney(t.health_discount + t.pension_discount)}</td>
            <td class="num">${fmtMoney(t.hour_discount)}</td>
            <td class="num">${fmtMoney(t.manual_discount)}</td>
            <td class="num">${fmtMoney(t.loan_discount)}</td>
            <td class="num">${fmtMoney(t.total_deducciones)}</td>
            <td class="num">${fmtMoney(t.net)}</td>
          </tr>
        </tfoot>
      </table>
    </div>
    <div class="actions">
      <button class="btn secondary" data-export="csv">CSV</button>
      <button class="btn success" data-export="xlsx">Excel</button>
      <button class="btn danger" data-export="pdf">PDF</button>
      <button class="btn gold" data-export="zip">ZIP + soportes</button>
      ${showClose ? `<button class="btn danger" data-close="1">Cerrar ${title.toLowerCase()}</button>` : ""}
    </div>
  </div>`;
}

function exportSummary(kind, group, monthSelector, period) {
  const month = $(monthSelector).value;
  const base = kind === "zip" ? "/api/export/zip" : `/api/export/summary.${kind}`;
  window.location.href = `${base}?month=${month}&period=${period}&group=${group}&pay_rest_day=0`;
}

function exportQuincena(kind) {
  exportSummary(kind, "planta", "#sumMonth", state.reportPeriod || "q1");
}

async function closeQuincena() {
  const month = $("#sumMonth").value;
  const period = state.reportPeriod || "q1";
  const label = period === "q1" ? "primera quincena (1–15)" : "segunda quincena (16–fin de mes)";
  if (!confirm(`¿Cerrar la ${label} de ${month}? Las novedades "Remunerado" sin soporte pasarán a "Permiso no remunerado".`)) return;
  try {
    const res = await api("/api/close-period", { method: "POST", body: { month: month, period: period } });
    const paidCount = Number(res.loan_installments_paid || 0);
    const loanMsg = paidCount > 0
      ? `${paidCount} cuota(s) de préstamo pagada(s) por nómina (${fmtMoney(res.loan_total_paid || 0)})`
      : "sin cuotas de préstamo pendientes en la quincena";
    showAlert(`Cierre realizado: ${res.reclassified} permiso(s) reclasificado(s) · ${loanMsg}`, "success");
    await loadSummary();
    if (state.currentTab === "loans") await loadLoans();
  } catch (err) { showAlert(err.message, "error"); }
}

/* ---------------- nomina periodo de prueba ---------------- */
async function loadProbationTab() {
  if (!state.probationPeriod) {
    state.probationPeriod = currentQuincena($("#probMonth").value) || state.reportPeriod || "q1";
  }
  setProbPeriod(state.probationPeriod);
  const pm = $("#probMonth").value || state.month;
  ["probPayMonth", "probPayListMonth"].forEach(id => {
    const el = document.getElementById(id);
    if (el && !el.value) el.value = pm;
  });
  const payDate = $("#probPayDate");
  if (payDate && !payDate.value) payDate.value = state.today || localIsoDate();
  await Promise.all([loadProbationSummary(), loadProbationEmployees(), loadProbPayEmployees()]);
  await Promise.all([loadProbCalendar(), loadProbPayments()]);
}

async function loadProbationSummary() {
  const month = $("#probMonth").value;
  if (!month) return;
  const period = state.probationPeriod || "q1";
  try {
    const data = await api(`/api/summary?month=${month}&period=${period}&group=prueba&pay_rest_day=0`);
    $("#probationReports").innerHTML = renderSummaryCard(period, data, "prueba", false);
  } catch (err) { showAlert(err.message, "error"); }
}

async function loadProbationEmployees() {
  try {
    const rows = await api("/api/employees?status=Activo&group=prueba");
    state.probationEmployees = rows;
    const tbody = $("#probationEmployeesTable");
    if (!tbody) return;
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="empty">No hay empleados en periodo de prueba.</td></tr>`;
      return;
    }
    tbody.innerHTML = rows.map(e => `<tr>
      <td><b>${esc(e.full_name)}</b><div class="hint" style="margin:0">${esc(e.code || "")}</div></td>
      <td>${esc(e.position || "")}</td>
      <td class="num">${fmtMoney(e.daily_salary)}</td>
      <td class="num">${e.probation_days != null ? e.probation_days : "—"}</td>
      <td><button class="btn gold small" onclick="promoteProbationEmployee(${e.id})">Pasar a nómina</button></td>
    </tr>`).join("");
  } catch (err) { showAlert(err.message, "error"); }
}

function promoteProbationEmployee(id) {
  const emp = state.probationEmployees.find(e => Number(e.id) === Number(id));
  if (!emp) return;
  const role = probationRoleFor(emp.position);
  const newPosition = role ? PROBATION_ROLES[role].normal : (emp.position || "Auxiliar de Bodega");
  const plant = (state.salaryTable || []).find(r => r.key === "planta_12");
  state.pendingPromotion = { emp, newPosition };
  $("#promoEmployeeId").value = emp.id;
  $("#promoIntro").textContent = `Confirma el cambio de rol de ${emp.full_name}.`;
  $("#promoInfoBody").innerHTML = [
    ["Empleado", emp.full_name],
    ["Cargo actual", emp.position || "—"],
    ["Nuevo cargo", newPosition],
    ["Sueldo actual", fmtMoney2(emp.daily_salary) + "/día"],
    ["Nuevo sueldo", plant
      ? fmtMoney2(plant.daily) + "/día + auxilio + bono no prestacional"
      : "mínimo + auxilio + bono no prestacional"]
  ].map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("");
  $("#promoDate").value = state.today;
  $("#promoNotes").value = "";
  updatePromotionWarning();
  $("#promotionModal").classList.remove("hidden");
  $("#promoDate").focus();
}

function updatePromotionWarning() {
  const warn = $("#promoWarning");
  const d = $("#promoDate").value;
  if (!d) { warn.classList.add("hidden"); return; }
  const day = Number(d.slice(8, 10));
  if (day !== 1 && day !== 16) {
    warn.textContent = `La fecha ${fmtDateShort(d)} no es inicio de quincena: la nómina prorrateará los días de prueba y los de planta.`;
    warn.classList.remove("hidden");
  } else {
    warn.classList.add("hidden");
  }
}

function closePromotion() {
  $("#promotionModal").classList.add("hidden");
  state.pendingPromotion = null;
}

async function confirmPromotion() {
  const pending = state.pendingPromotion;
  if (!pending) return;
  const d = $("#promoDate").value;
  if (!d) { showAlert("Selecciona la fecha efectiva del pase", "error"); return; }
  const btn = $("#promoConfirm");
  btn.disabled = true;
  btn.textContent = "Procesando…";
  try {
    const res = await api("/api/employees/promote-to-planta", {
      method: "POST",
      body: {
        employee_id: pending.emp.id,
        promotion_date: d,
        notes: $("#promoNotes").value.trim()
      }
    });
    closePromotion();
    showAlert(
      `${pending.emp.full_name} pasó a planta como ${res.position} (efectivo ${fmtDateShort(res.promotion_date)})`,
      "success"
    );
    await Promise.all([
      loadProbationSummary(), loadProbationEmployees(), loadEmployees(), loadDashboard()
    ]);
  } catch (err) {
    showAlert(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Confirmar pase";
  }
}

/* ---------------- pagos individuales de periodo de prueba ---------------- */
const PROB_MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
  "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
const PROB_WEEKDAYS = ["L", "M", "M", "J", "V", "S", "D"];

function probMonthText(month) {
  const [y, m] = String(month || "").split("-").map(Number);
  if (!y || !m) return month || "—";
  return `${PROB_MONTHS[m - 1] || m} ${y}`;
}

function shiftProbPayMonth(delta) {
  const el = $("#probPayMonth");
  if (!el || !el.value) return;
  const [y, m] = el.value.split("-").map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  el.value = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
  const listMonth = $("#probPayListMonth");
  if (listMonth) listMonth.value = el.value;
  loadProbCalendar();
  loadProbPayments();
}

async function loadProbPayEmployees() {
  try {
    const [active, all] = await Promise.all([
      api("/api/employees?status=Activo"),
      api("/api/employees?status=all")
    ]);
    const probActive = (active || []).filter(e =>
      (e.pay_group || (probationRoleFor(e.position) ? "prueba" : "planta")) === "prueba"
      || (e.promotion_date && Number(e.promotion_from_daily || 0) > 0)
    );
    probActive.sort((a, b) => String(a.full_name || "").localeCompare(String(b.full_name || "")));
    state.probPayEmployees = probActive;
    const sel = $("#probPayEmployee");
    if (sel) {
      const prev = sel.value;
      sel.innerHTML = `<option value="">Selecciona un empleado</option>` +
        probActive.map(e => `<option value="${e.id}">${esc(e.full_name)} · ${esc(e.position || "")}</option>`).join("");
      if (prev && probActive.some(e => String(e.id) === String(prev))) sel.value = prev;
    }
    const listSel = $("#probPayListEmployee");
    if (listSel) {
      const prev = listSel.value;
      const allSorted = (all || []).slice().sort((a, b) =>
        String(a.full_name || "").localeCompare(String(b.full_name || "")));
      listSel.innerHTML = `<option value="">Todos</option>` +
        allSorted.map(e => `<option value="${e.id}">${esc(e.full_name)}${e.status === "Activo" ? "" : " (inactivo)"}</option>`).join("");
      if (prev && allSorted.some(e => String(e.id) === String(prev))) listSel.value = prev;
    }
  } catch (err) { /* silencioso */ }
}

async function loadProbCalendar() {
  const empId = Number(($("#probPayEmployee") || {}).value || 0);
  const month = (($("#probPayMonth") || {}).value || "").slice(0, 7);
  const wrap = $("#probPayCalendarWrap");
  const hint = $("#probPayEmployeeHint");
  const notice = $("#probPayNotice");
  if (notice) { notice.classList.add("hidden"); notice.textContent = ""; }
  state.probPaySelected = [];
  if (!empId || !month) {
    state.probPayData = null;
    if (wrap) wrap.classList.add("hidden");
    if (hint) hint.textContent = "Elige un empleado y un mes para ver los días trabajados y seleccionar los que vas a pagar.";
    return;
  }
  try {
    const data = await api(`/api/probation/payable-days?employee_id=${empId}&month=${encodeURIComponent(month)}`);
    state.probPayData = data;
    if (wrap) wrap.classList.remove("hidden");
    renderProbCalendar();
  } catch (err) {
    state.probPayData = null;
    if (wrap) wrap.classList.add("hidden");
    if (hint) hint.textContent = err.message;
    showAlert(err.message, "error");
  }
}

function renderProbCalendar() {
  const data = state.probPayData;
  const grid = $("#probCalendar");
  const label = $("#probCalLabel");
  const hint = $("#probPayEmployeeHint");
  if (!data || !grid) return;
  const [y, m] = String(data.month).split("-").map(Number);
  const daysInMonth = new Date(y, m, 0).getDate();
  const firstDow = (new Date(y, m - 1, 1).getDay() + 6) % 7; // lunes = 0
  const dayMap = {};
  (data.days || []).forEach(d => { dayMap[d.date] = d; });
  const emp = data.employee || {};
  const tot = data.totals || {};
  if (label) label.textContent = probMonthText(data.month);
  if (hint) {
    hint.innerHTML = `<b>${esc(emp.full_name || "")}</b> · ${esc(emp.position || "")} · ` +
      `<b>${fmtMoney(emp.daily_rate)}/día</b> · Pendientes del mes: <b>${tot.pending_count || 0}</b> ` +
      `(${fmtMoney(tot.pending_amount || 0)}) · Pagados: <b>${tot.paid_count || 0}</b> (${fmtMoney(tot.paid_amount || 0)})`;
  }
  let html = PROB_WEEKDAYS.map(d => `<div class="pc-dow">${d}</div>`).join("");
  for (let i = 0; i < firstDow; i++) html += `<div class="pc-empty"></div>`;
  for (let d = 1; d <= daysInMonth; d++) {
    const ds = `${data.month}-${String(d).padStart(2, "0")}`;
    const info = dayMap[ds];
    let cls = "pc-day pc-off";
    let disabled = true;
    let sub = "";
    let title = "Sin asistencia pagable";
    if (info) {
      if (info.status === "pagado") {
        cls = "pc-day pc-paid";
        sub = "✓";
        title = `Pagado en el pago #${info.payment_id}${info.paid_payment_date ? " · " + info.paid_payment_date : ""}`;
      } else {
        const selected = state.probPaySelected.includes(ds);
        cls = "pc-day " + (selected ? "pc-sel" : "pc-pend") + (info.kind === "festivo" ? " pc-fest" : "");
        disabled = false;
        sub = info.kind === "festivo" ? "★" : "";
        title = `${info.kind === "festivo" ? "Festivo/domingo trabajado" : "Día trabajado"} · ${fmtMoney(info.daily)}` +
          (Number(info.discount) > 0 ? ` − descuento ${fmtMoney(info.discount)}` : "") +
          ` = ${fmtMoney(info.amount)}`;
      }
    }
    html += `<button type="button" class="${cls}" data-date="${ds}" ${disabled ? "disabled" : ""} title="${esc(title)}">` +
      `<span>${d}</span>${sub ? `<small>${sub}</small>` : ""}</button>`;
  }
  grid.innerHTML = html;
  updateProbPaySummary();
}

function toggleProbPayDate(ds) {
  const data = state.probPayData;
  if (!data) return;
  const info = (data.days || []).find(d => d.date === ds);
  if (!info || info.status !== "pendiente") return;
  const idx = state.probPaySelected.indexOf(ds);
  if (idx >= 0) state.probPaySelected.splice(idx, 1);
  else state.probPaySelected.push(ds);
  state.probPaySelected.sort();
  renderProbCalendar();
}

function probSelectAllPending() {
  const data = state.probPayData;
  if (!data) return;
  state.probPaySelected = (data.days || []).filter(d => d.status === "pendiente").map(d => d.date).sort();
  renderProbCalendar();
}

function probClearSelection() {
  state.probPaySelected = [];
  renderProbCalendar();
}

function updateProbPaySummary() {
  const data = state.probPayData;
  const box = $("#probPaySummary");
  const btn = $("#btnPayProbSelected");
  if (!box || !data) return;
  const dayMap = {};
  (data.days || []).forEach(d => { dayMap[d.date] = d; });
  const sel = state.probPaySelected || [];
  let gross = 0, disc = 0, amount = 0, fest = 0;
  sel.forEach(ds => {
    const info = dayMap[ds];
    if (!info) return;
    gross += Number(info.daily || 0);
    disc += Number(info.discount || 0);
    amount += Number(info.amount || 0);
    if (info.kind === "festivo") fest++;
  });
  if (sel.length) {
    box.innerHTML = `<b>${sel.length}</b> día(s) seleccionado(s)${fest ? ` (${fest} festivo(s)/domingo(s) trabajado(s))` : ""}.<br>` +
      `Valor de los días: <b>${fmtMoney(gross)}</b>` +
      (disc > 0 ? ` − Descuentos: <b>${fmtMoney(disc)}</b>` : "") +
      ` = <b>Total a pagar: ${fmtMoney(amount)}</b>`;
  } else {
    const tot = data.totals || {};
    box.innerHTML = `Sin días seleccionados. Pendientes del mes: <b>${tot.pending_count || 0}</b> por ` +
      `<b>${fmtMoney(tot.pending_amount || 0)}</b> · Pagados: <b>${tot.paid_count || 0}</b> (${fmtMoney(tot.paid_amount || 0)}).`;
  }
  if (btn) btn.disabled = !sel.length;
}

async function registerProbPay() {
  const data = state.probPayData;
  const notice = $("#probPayNotice");
  const fail = (msg) => {
    if (notice) { notice.textContent = msg; notice.classList.remove("hidden"); }
    showAlert(msg, "error");
  };
  if (!data || !data.employee) return fail("Selecciona un empleado y carga el calendario.");
  const dates = (state.probPaySelected || []).slice().sort();
  if (!dates.length) return fail("Selecciona al menos un día en el calendario.");
  if (notice) notice.classList.add("hidden");
  const btn = $("#btnPayProbSelected");
  btn.disabled = true;
  const prevText = btn.textContent;
  btn.textContent = "Registrando…";
  try {
    const res = await api("/api/probation/payments", {
      method: "POST",
      body: {
        employee_id: data.employee.id,
        dates: dates,
        payment_date: ($("#probPayDate") || {}).value || state.today || localIsoDate(),
        notes: (($("#probPayNotes") || {}).value || "").trim()
      }
    });
    showAlert(`Pago registrado: ${dates.length} día(s) · ${fmtMoney(res.payment && res.payment.amount)}`, "success");
    const notes = $("#probPayNotes");
    if (notes) notes.value = "";
    const listMonth = $("#probPayListMonth");
    if (listMonth && data.month) listMonth.value = data.month;
    await Promise.all([loadProbCalendar(), loadProbPayments()]);
  } catch (err) {
    fail(err.message);
  } finally {
    btn.textContent = prevText;
    updateProbPaySummary();
  }
}

async function annulProbPay(id) {
  const p = (state.probPayments || []).find(x => Number(x.id) === Number(id));
  const label = p
    ? `${p.full_name || "Empleado"} · ${p.days_count} día(s) · ${fmtMoney(p.amount)}`
    : `Pago #${id}`;
  const ok = await askConfirm({
    title: "Anular pago de periodo de prueba",
    html: `<p>¿Anular el pago <b>#${id}</b> (${esc(label)})?</p>` +
      `<p>Se elimina el registro del pago y sus días quedan disponibles para volver a seleccionarlos en el calendario. ` +
      `La anulación queda en el historial.</p>`,
    okText: "Sí, anular",
    okClass: "danger"
  });
  if (!ok) return;
  try {
    const res = await api(`/api/probation/payments/${id}`, { method: "DELETE" });
    showAlert(`Pago anulado. ${res.released_days || 0} día(s) disponibles de nuevo.`, "success");
    await Promise.all([loadProbCalendar(), loadProbPayments()]);
  } catch (err) { showAlert(err.message, "error"); }
}

async function loadProbPayments() {
  const month = (($("#probPayListMonth") || {}).value || "").slice(0, 7);
  const empId = ($("#probPayListEmployee") || {}).value || "";
  const qs = [];
  if (month) qs.push("month=" + encodeURIComponent(month));
  if (empId) qs.push("employee_id=" + encodeURIComponent(empId));
  try {
    const rows = await api("/api/probation/payments" + (qs.length ? "?" + qs.join("&") : ""));
    state.probPayments = rows || [];
    renderProbPayments();
  } catch (err) { showAlert(err.message, "error"); }
}

function renderProbPayments() {
  const rows = state.probPayments || [];
  const tbody = $("#probPayTable");
  const hint = $("#probPayHint");
  const month = (($("#probPayListMonth") || {}).value || "").slice(0, 7);
  const total = rows.reduce((s, r) => s + Number(r.amount || 0), 0);
  if (hint) {
    hint.innerHTML = `${month ? probMonthText(month) + " · " : ""}<b>${rows.length}</b> pago(s) · Total pagado: <b>${fmtMoney(total)}</b>`;
  }
  if (!tbody) return;
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="empty">No hay pagos individuales registrados para este filtro.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows.map(p => {
    const days = (p.days || []).map(d =>
      `${esc(fmtDateShort(d.date))}${d.kind === "festivo" ? " ★" : ""}`).join(", ") || "—";
    const legacy = p.legacy ? `<div class="hint" style="margin:0">Pago semanal anterior (migrado)</div>` : "";
    return `<tr>
      <td>${esc(fmtDateShort(p.payment_date))}</td>
      <td><b>${esc(p.full_name || "")}</b>${legacy}<div class="hint" style="margin:0">${esc(p.code || "")}</div></td>
      <td>${esc(p.position || "")}</td>
      <td class="hint" style="white-space:normal;margin:0">${days}${p.notes ? `<div><i>${esc(p.notes)}</i></div>` : ""}</td>
      <td class="num">${esc(String(p.days_count || 0))}</td>
      <td class="num">${fmtMoney(p.gross_amount)}</td>
      <td class="num">${Number(p.discount_amount) > 0 ? "−" + fmtMoney(p.discount_amount) : fmtMoney(0)}</td>
      <td class="num"><b>${fmtMoney(p.amount)}</b></td>
      <td class="hint" style="white-space:normal;margin:0">${esc(p.notes || "")}</td>
      <td><button class="btn small danger" type="button" onclick="annulProbPay(${p.id})">Anular</button></td>
    </tr>`;
  }).join("");
}

function openNewProbationEmployee() {
  activateTab("employees");
  openEmployeeForm(null);
  const pos = $("#empPosition");
  if (pos) pos.value = "Aux. Bodega Antiguo";
  const hire = $("#empHire");
  if (hire && !hire.value) hire.value = state.today || localIsoDate();
  applyRoleSalary();
  const nameEl = $("#empName");
  if (nameEl) { nameEl.focus(); nameEl.scrollIntoView({ behavior: "smooth", block: "center" }); }
}

async function saveFestiveWork() {
  const eid = Number($("#festiveEmployee").value || 0);
  const date = $("#festiveDate").value;
  if (!eid || !date) { showAlert("Selecciona empleado y fecha", "error"); return; }
  const observation = (($("#festiveObservation") || {}).value || "").trim();
  try {
    const res = await apiWithHolidayConfirm("/api/festive-work", {
      method: "POST",
      body: {
        employee_id: eid, date: date,
        entry_time: $("#festiveEntry").value || "07:00",
        exit_time: $("#festiveExit").value || "19:00",
        observation: observation
      }
    });
    showAlert(`Domingo/festivo registrado: pago adicional ${fmtMoney(res.bonus)}`, "success");
    await Promise.all([loadFestiveWorks(), loadProbationSummary(), loadProbPayments(), loadDashboard()]);
  } catch (err) { if (!err.cancelled) showAlert(err.message, "error"); }
}

async function loadFestiveWorks() {
  const monthEl = $("#festiveMonth");
  const month = monthEl ? monthEl.value : "";
  try {
    const rows = await api("/api/festive-works" + (month ? `?month=${encodeURIComponent(month)}` : ""));
    state.festiveWorks = rows || [];
    renderFestiveWorks();
  } catch (err) { showAlert(err.message, "error"); }
}

function renderFestiveWorks() {
  const rows = state.festiveWorks || [];
  const tbody = $("#festiveWorksTable");
  const hint = $("#festiveWorksHint");
  const total = rows.reduce((s, r) => s + Number(r.festive_bonus || 0), 0);
  if (hint && !hint.dataset.locked) {
    hint.innerHTML = `<b>${rows.length}</b> registro(s) en el mes · Pago adicional total: <b>${fmtMoney(total)}</b>`;
  }
  if (!tbody) return;
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="empty">No hay domingos ni festivos trabajados en este mes.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows.map(r => `<tr>
      <td>${esc(fmtDateShort(r.work_date))}</td>
      <td><b>${esc(r.full_name || "")}</b><div class="hint" style="margin:0">${esc(r.code || "")} · ${esc(r.position || "")}</div></td>
      <td>${esc(r.entry_time || "—")}</td>
      <td>${esc(r.exit_time || "—")}</td>
      <td class="num">${fmtNum(r.worked_hours)}</td>
      <td class="num"><b>${fmtMoney(r.festive_bonus)}</b></td>
      <td class="hint" style="white-space:normal;margin:0">${esc(r.observation || "")}</td>
      <td>${r.updated_by_name ? `<b>${esc(r.updated_by_name)}</b>` : `<span class="hint">Sin edición</span>`}${r.edited_at ? `<div class="hint" style="margin:0">${esc(String(r.edited_at).slice(0, 16))}</div>` : ""}</td>
      <td>
        <button class="btn small secondary" type="button" onclick="openFestiveEdit(${r.id})">Editar</button>
        <button class="btn small danger" type="button" onclick="deleteFestiveWork(${r.id})">Eliminar registro</button>
      </td>
    </tr>`).join("");
}

function openFestiveEdit(id) {
  const r = (state.festiveWorks || []).find(x => Number(x.id) === Number(id));
  if (!r) { showAlert("No encontré el registro. Actualiza la tabla e inténtalo de nuevo.", "error"); return; }
  const modal = $("#festiveEditModal");
  if (!modal) return;
  $("#festiveEditId").value = r.id;
  $("#festiveEditIntro").textContent =
    `${r.full_name || "Empleado"} (${r.code || ""}) · ${fmtDateShort(r.work_date)}`;
  $("#festiveEditDate").value = r.work_date || "";
  $("#festiveEditEntry").value = r.entry_time || "07:00";
  $("#festiveEditExit").value = r.exit_time || "19:00";
  $("#festiveEditObservation").value = r.observation || "";
  const notice = $("#festiveEditNotice");
  notice.classList.add("hidden");
  notice.textContent = "";
  modal.classList.remove("hidden");
}

function closeFestiveEdit() {
  const modal = $("#festiveEditModal");
  if (modal) modal.classList.add("hidden");
  const idEl = $("#festiveEditId");
  if (idEl) idEl.value = "";
}

async function saveFestiveEdit() {
  const id = Number($("#festiveEditId").value || 0);
  const notice = $("#festiveEditNotice");
  notice.classList.add("hidden");
  if (!id) return;
  const date = $("#festiveEditDate").value;
  const entry = $("#festiveEditEntry").value;
  const exit = $("#festiveEditExit").value;
  const observation = $("#festiveEditObservation").value.trim();
  if (!date) { notice.textContent = "Selecciona la fecha."; notice.classList.remove("hidden"); return; }
  if (!entry || !exit) { notice.textContent = "Indica hora de entrada y salida."; notice.classList.remove("hidden"); return; }
  const btn = $("#festiveEditSave");
  btn.disabled = true;
  btn.textContent = "Guardando…";
  try {
    const res = await apiWithHolidayConfirm(`/api/festive-works/${id}`, {
      method: "PUT",
      body: { date: date, entry_time: entry, exit_time: exit, observation: observation || undefined }
    });
    closeFestiveEdit();
    showAlert(`Domingo/festivo actualizado: pago adicional ${fmtMoney(res.bonus)}`, "success");
    await Promise.all([loadFestiveWorks(), loadProbationSummary(), loadProbPayments(), loadDashboard()]);
  } catch (err) {
    if (!err.cancelled) {
      notice.textContent = err.message;
      notice.classList.remove("hidden");
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "Guardar cambios";
  }
}

async function deleteFestiveWork(id) {
  const r = (state.festiveWorks || []).find(x => Number(x.id) === Number(id));
  const label = r
    ? `${r.full_name || "Empleado"} · ${fmtDateShort(r.work_date)} · pago adicional ${fmtMoney(r.festive_bonus)}`
    : `Registro #${id}`;
  const ok = await askConfirm({
    title: "Eliminar domingo/festivo trabajado",
    html: `<p>¿Eliminar <b>${esc(label)}</b>?</p><p>Se quita del historial de adicionales y de la nómina. Esta acción no se puede deshacer.</p>`,
    okText: "Sí, eliminar",
    okClass: "danger"
  });
  if (!ok) return;
  try {
    await api(`/api/festive-works/${id}`, { method: "DELETE" });
    showAlert("Registro de domingo/festivo eliminado", "success");
    await Promise.all([loadFestiveWorks(), loadProbationSummary(), loadProbPayments(), loadDashboard()]);
  } catch (err) { showAlert(err.message, "error"); }
}

$("#quincenaSwitch").addEventListener("click", (ev) => {
  const btn = ev.target.closest("button[data-period]");
  if (!btn) return;
  setReportPeriod(btn.dataset.period);
  loadSummary();
});

$("#quincenaReports").addEventListener("click", (ev) => {
  const exportBtn = ev.target.closest("[data-export]");
  if (exportBtn) { exportQuincena(exportBtn.dataset.export); return; }
  if (ev.target.closest("[data-close]")) closeQuincena();
});

$("#probPeriod").addEventListener("click", (ev) => {
  const btn = ev.target.closest("button[data-period]");
  if (!btn) return;
  setProbPeriod(btn.dataset.period);
  loadProbationSummary();
});

$("#probationReports").addEventListener("click", (ev) => {
  const exportBtn = ev.target.closest("[data-export]");
  if (exportBtn) {
    exportSummary(exportBtn.dataset.export, "prueba", "#probMonth", state.probationPeriod || "q1");
  }
});

$("#btnNewProbEmployee").addEventListener("click", openNewProbationEmployee);
$("#btnLoadProbPayments").addEventListener("click", loadProbPayments);
$("#btnLoadProbation").addEventListener("click", loadProbationTab);
$("#probMonth").addEventListener("change", () => {
  const val = $("#probMonth").value;
  const def = currentQuincena(val);
  if (def) setProbPeriod(def);
  ["probPayMonth", "probPayListMonth"].forEach(id => {
    const el = document.getElementById(id);
    if (el && val) el.value = val;
  });
  loadProbationTab();
});
$("#probPayEmployee").addEventListener("change", loadProbCalendar);
$("#probPayMonth").addEventListener("change", () => {
  const m = $("#probPayMonth").value;
  const listMonth = $("#probPayListMonth");
  if (listMonth && m) listMonth.value = m;
  loadProbCalendar();
  loadProbPayments();
});
$("#btnLoadProbCalendar").addEventListener("click", loadProbCalendar);
$("#probCalendar").addEventListener("click", (ev) => {
  const btn = ev.target.closest("button[data-date]");
  if (!btn || btn.disabled) return;
  toggleProbPayDate(btn.dataset.date);
});
$("#btnProbSelectAll").addEventListener("click", probSelectAllPending);
$("#btnProbClearSel").addEventListener("click", probClearSelection);
$("#btnPayProbSelected").addEventListener("click", registerProbPay);
$("#probCalPrev").addEventListener("click", () => shiftProbPayMonth(-1));
$("#probCalNext").addEventListener("click", () => shiftProbPayMonth(1));
$("#probPayListMonth").addEventListener("change", loadProbPayments);
$("#probPayListEmployee").addEventListener("change", loadProbPayments);
$("#btnSaveFestive").addEventListener("click", saveFestiveWork);

/* ---------------- novedades ---------------- */
function setNovPeriod(period) {
  state.novPeriod = period;
  $$("#novPeriod button").forEach(b =>
    b.classList.toggle("active", b.dataset.period === period));
}

async function initNoveltiesTab() {
  if (!state.novPeriod) {
    state.novPeriod = state.reportPeriod || currentQuincena($("#novMonth").value) || "q1";
  }
  setNovPeriod(state.novPeriod);
  await loadNovelties();
}

async function loadNovelties() {
  const month = $("#novMonth").value;
  if (!month) return;
  const include = $("#novIncludeNone").checked ? "1" : "0";
  try {
    const data = await api(`/api/novelties?month=${month}&period=${state.novPeriod}&include_none=${include}`);
    state.novelties = data;
    renderNovelties(data);
  } catch (err) { showAlert(err.message, "error"); }
}

function renderNovelties(data) {
  const t = data.totals;
  const label = data.period === "q1" ? "1.ª quincena" : data.period === "q2" ? "2.ª quincena" : "Mes completo";
  $("#novPeriodInfo").textContent =
    `${label} · ${data.start} a ${data.end} · ${t.novelty_records} novedad(es) · ` +
    `${t.missing_document} sin anexo · sanciones de planta: ${t.suspension_days_total} día(s) ` +
    `(${t.suspension_extra_days} dominical(es) semanal(es), máx. 1 por semana).`;
  $("#novTotal").textContent = t.novelty_records;
  $("#novWithDoc").textContent = t.with_document;
  $("#novMissing").textContent = t.missing_document;
  $("#novEmployees").textContent = data.by_employee.filter(e => e.novelties > 0).length;
  $("#novDiscount").textContent = fmtMoney(t.discount_money);
  $("#novRuleHint").textContent =
    "Requieren anexo: " + data.requires_document.join(", ") + ". " +
    "Las demás novedades se validan por horas o por descuento, sin documento. " +
    "Sanción de planta: 1 día por cada Falta injustificada o Suspensión + 1 dominical por semana (lunes a domingo) con al menos una sanción, " +
    "máximo 1 por semana; el dominical se cobra en la quincena donde cae ese domingo y solo si está dentro de la vinculación. " +
    "Las renuncias y bajas se toman de la fecha de retiro registrada en Empleados.";

  const empRows = data.by_employee.map(e => {
    const c = e.counts || {};
    const susp = (c["Suspension"] || 0) + (e.suspension_extra_days || 0);
    const permits = (c["Remunerado"] || 0) + (c["Permiso no remunerado"] || 0);
    const falls = (c["Falta injustificada"] || 0);
    const late = (c["Retardo"] || 0) + (c["Salida anticipada"] || 0);
    const resignations = (c["Renuncia"] || 0) + (c["Baja"] || 0);
    const badge = e.validation === "Falta anexo" ? "inactive"
      : e.validation === "Con novedades" ? "active" : "neutral";
    const stateBadge = e.status === "Activo" ? "" :
      ` <span class="badge inactive">${esc(e.status)}</span>`;
    return `<tr>
      <td><b>${esc(e.full_name)}</b>${stateBadge}<div class="hint" style="margin:0">${esc(e.code || "")}</div></td>
      <td>${esc(e.position || "")}</td>
      <td class="num">${c["Vacaciones"] || 0}</td>
      <td class="num">${c["Incapacidad"] || 0}</td>
      <td class="num">${susp}</td>
      <td class="num">${permits}</td>
      <td class="num">${falls}</td>
      <td class="num">${late}</td>
      <td class="num">${fmtNum(e.discounted_hours || 0)}</td>
      <td class="num">${resignations}</td>
      <td class="num"><b>${e.novelties}</b></td>
      <td class="num">${e.missing_document ? `<span class="badge inactive">${e.missing_document}</span>` : "0"}</td>
      <td><span class="badge ${badge}">${esc(e.validation)}</span></td>
      <td><button class="btn small secondary" type="button" onclick="openNovEmployeeDetail(${e.employee_id})">Ver detalle</button></td>
    </tr>`;
  }).join("");
  $("#novEmployeeTable").innerHTML = empRows ||
    `<tr><td colspan="14" class="empty">No hay empleados para este periodo.</td></tr>`;

  let details = data.details.slice();
  if ($("#novOnlyIssues").checked) {
    details = details.filter(r => r.status === "Falta anexo");
  }
  const detailRows = details.map(r => {
    const anexo = r.has_document
      ? `<a href="/api/file?path=${encodeURIComponent(r.attachment_path)}" target="_blank" rel="noopener">📎 ${esc(r.attachment_name || "Ver archivo")}</a>`
      : (r.requires_document ? `<span class="badge inactive">Falta</span>` : `<span class="badge neutral">—</span>`);
    const actions = r.id
      ? `<button class="btn small secondary" onclick="openAttendanceEdit(${r.id}, 'permissions')">Editar</button>
         <button class="btn small danger" onclick="deleteAttendance(${r.id})">Eliminar</button>`
      : `<span class="hint">—</span>`;
    return `<tr>
      <td>${esc(r.date)}</td>
      <td><b>${esc(r.full_name)}</b><div class="hint" style="margin:0">${esc(r.code || "")}</div></td>
      <td>${esc(r.type)}</td>
      <td>${esc(r.entry || r.scheduled_entry || "—")}</td>
      <td>${esc(r.exit || "—")}</td>
      <td class="num">${fmtNum(r.discounted_hours)}</td>
      <td class="num">${fmtNum(r.discounted_days)}</td>
      <td class="num">${fmtMoney(r.discount_money)}</td>
      <td>${anexo}</td>
      <td><span class="badge ${r.status_key}">${esc(r.status)}</span></td>
      <td class="hint" style="white-space:normal;margin:0">${esc(r.observation)}</td>
      <td>${r.updated_by_name ? `<b>${esc(r.updated_by_name)}</b>` : `<span class="hint">${r.origin === "Automática" ? "Sistema (automática)" : "Sin edición manual"}</span>`}${r.edited_at ? `<div class="hint" style="margin:0">${esc(String(r.edited_at).slice(0, 16))}</div>` : ""}</td>
      <td>${actions}</td>
    </tr>`;
  }).join("");
  $("#novDetailTable").innerHTML = detailRows ||
    `<tr><td colspan="13" class="empty">No hay novedades con este filtro.</td></tr>`;
}

/* Tarjetas KPI de Novedades: cada una abre el detalle que suma su total. */
function openNoveltyKpi(kind) {
  const data = state.novelties;
  const modal = $("#noveltyKpiModal");
  if (!data || !modal) return;
  const t = data.totals || {};
  // Solo novedades reales: si la tabla incluye filas "Sin novedad", no deben
  // sumarse ni aparecer en el detalle de las tarjetas.
  const details = (data.details || []).filter(r => r.type && r.type !== "Ninguna");
  const head = $("#noveltyKpiHead");
  const body = $("#noveltyKpiBody");
  const title = $("#noveltyKpiTitle");
  const summary = $("#noveltyKpiSummary");
  const periodLabel = data.period === "q1" ? "1.ª quincena" : data.period === "q2" ? "2.ª quincena" : "Mes completo";
  const baseInfo = `${esc(data.month || "")} · ${periodLabel} · ${esc(data.start || "")} a ${esc(data.end || "")}`;
  const stateBadge = r => `<span class="badge ${r.status_key}">${esc(r.status)}</span>`;
  let rowsHtml = "";
  if (kind === "employees") {
    const emps = (data.by_employee || []).filter(e => Number(e.novelties) > 0);
    title.textContent = "Empleados con novedad";
    summary.innerHTML = `<div class="hint" style="margin-bottom:8px">${baseInfo} · ${emps.length} empleado(s) con al menos una novedad.</div>`;
    head.innerHTML = "<th>Empleado</th><th>Cargo</th><th class=\"num\">Total nov.</th><th class=\"num\">Con anexo</th><th class=\"num\">Faltan anexo</th><th class=\"num\">Horas desc.</th><th class=\"num\">Descuento $</th><th>Tipos</th>";
    rowsHtml = emps.map(e => {
      const types = Object.entries(e.counts || {}).map(([k, v]) => `${k}: ${v}`).join(", ");
      return `<tr>
        <td><b>${esc(e.full_name)}</b><div class="hint" style="margin:0">${esc(e.code || "")}</div></td>
        <td>${esc(e.position || "")}</td>
        <td class="num"><b>${e.novelties}</b></td>
        <td class="num">${e.with_document || 0}</td>
        <td class="num">${e.missing_document || 0}</td>
        <td class="num">${fmtNum(e.discounted_hours || 0)}</td>
        <td class="num">${fmtMoney(e.discount_money || 0)}</td>
        <td class="hint" style="white-space:normal;margin:0">${esc(types)}</td>
      </tr>`;
    }).join("");
  } else {
    let list = details.slice();
    let heading = "Novedades registradas";
    let info = `${t.novelty_records || 0} novedad(es) registradas.`;
    if (kind === "withDoc") {
      list = list.filter(r => r.has_document);
      heading = "Novedades con anexo";
      info = `${list.length} novedad(es) con soporte adjunto.`;
    } else if (kind === "missing") {
      list = list.filter(r => r.requires_document && !r.has_document);
      heading = "Novedades que necesitan anexo";
      info = `${list.length} novedad(es) que requieren soporte y aún no lo tienen.`;
    } else if (kind === "discount") {
      list = list.filter(r => Number(r.discount_money || 0) > 0);
      const sum = list.reduce((acc, r) => acc + Number(r.discount_money || 0), 0);
      heading = "Descuentos que suman el total";
      info = `${list.length} novedad(es) con descuento · Total: <b>${fmtMoney(sum)}</b>.`;
    }
    title.textContent = heading;
    summary.innerHTML = `<div class="hint" style="margin-bottom:8px">${baseInfo} · ${info}</div>`;
    head.innerHTML = "<th>Fecha</th><th>Empleado</th><th>Tipo</th><th class=\"num\">Horas desc.</th><th class=\"num\">Días desc.</th><th class=\"num\">Descuento $</th><th>Anexo</th><th>Estado</th>";
    rowsHtml = list.map(r => `<tr>
      <td>${esc(r.date)}</td>
      <td><b>${esc(r.full_name)}</b><div class="hint" style="margin:0">${esc(r.code || "")}</div></td>
      <td>${esc(r.type)}</td>
      <td class="num">${fmtNum(r.discounted_hours)}</td>
      <td class="num">${fmtNum(r.discounted_days)}</td>
      <td class="num">${fmtMoney(r.discount_money)}</td>
      <td>${r.has_document ? `<a href="/api/file?path=${encodeURIComponent(r.attachment_path)}" target="_blank" rel="noopener">📎 ${esc(r.attachment_name || "Ver")}</a>` : (r.requires_document ? '<span class="badge inactive">Falta</span>' : '<span class="badge neutral">—</span>')}</td>
      <td>${stateBadge(r)}</td>
    </tr>`).join("");
  }
  body.innerHTML = rowsHtml || `<tr><td colspan="8" class="empty">No hay registros para este detalle.</td></tr>`;
  modal.classList.remove("hidden");
}

function closeNoveltyKpi() {
  const modal = $("#noveltyKpiModal");
  if (modal) modal.classList.add("hidden");
}

/* Detalle de todas las novedades de un empleado en el periodo (mes o quincena). */
function openNovEmployeeDetail(employeeId) {
  const data = state.novelties;
  const modal = $("#novEmployeeModal");
  if (!data || !modal) return;
  const emp = (data.by_employee || []).find(e => Number(e.employee_id) === Number(employeeId));
  if (!emp) {
    // El empleado pudo quedarse sin novedades tras eliminar la última.
    if (state.novEmployeeOpenId == null) return;
    return renderNovEmployeeModal(Number(employeeId), state.novEmployeeName || "Empleado", "");
  }
  state.novEmployeeOpenId = Number(employeeId);
  state.novEmployeeName = emp.full_name || "Empleado";
  renderNovEmployeeModal(Number(employeeId), state.novEmployeeName, emp.position || "");
}

function renderNovEmployeeModal(employeeId, fullName, position) {
  const data = state.novelties;
  const modal = $("#novEmployeeModal");
  if (!data || !modal) return;
  const periodLabel = data.period === "q1" ? "1.ª quincena" : data.period === "q2" ? "2.ª quincena" : "Mes completo";
  const list = (data.details || []).filter(r => Number(r.employee_id) === Number(employeeId) && r.type && r.type !== "Ninguna");
  $("#novEmployeeTitle").textContent = "Novedades de " + fullName;
  const totalHours = list.reduce((s, r) => s + Number(r.discounted_hours || 0), 0);
  const totalDays = list.reduce((s, r) => s + Number(r.discounted_days || 0), 0);
  const totalMoney = list.reduce((s, r) => s + Number(r.discount_money || 0), 0);
  $("#novEmployeeSummary").innerHTML = `<div class="hint" style="margin-bottom:8px">
    ${esc(data.month || "")} · ${periodLabel} · ${esc(data.start || "")} a ${esc(data.end || "")} ·
    ${esc(position || "")} · ${list.length} novedad(es) · Horas desc.: <b>${fmtNum(Math.round(totalHours * 100) / 100)}</b> ·
    Días desc.: <b>${fmtNum(Math.round(totalDays * 100) / 100)}</b> · Descuento: <b>${fmtMoney(totalMoney)}</b>
  </div>`;
  $("#novEmployeeHead").innerHTML = "<th>Fecha</th><th>Tipo</th><th>Entrada</th><th>Salida</th><th class=\"num\">Horas desc.</th><th class=\"num\">Días desc.</th><th class=\"num\">Descuento $</th><th>Anexo</th><th>Estado</th><th>Observación</th><th>Acciones</th>";
  $("#novEmployeeBody").innerHTML = list.map(r => {
    const anexo = r.has_document
      ? `<a href="/api/file?path=${encodeURIComponent(r.attachment_path)}" target="_blank" rel="noopener">📎 ${esc(r.attachment_name || "Ver archivo")}</a>`
      : (r.requires_document ? '<span class="badge inactive">Falta</span>' : '<span class="badge neutral">—</span>');
    const actions = r.id
      ? `<button class="btn small secondary" type="button" onclick="openAttendanceEdit(${r.id}, 'novelties')">Editar</button>
         <button class="btn small danger" type="button" onclick="deleteAttendance(${r.id})">Eliminar</button>`
      : `<span class="hint">—</span>`;
    return `<tr>
      <td>${esc(r.date)}</td>
      <td><b>${esc(r.type)}</b></td>
      <td>${esc(r.entry || r.scheduled_entry || "—")}</td>
      <td>${esc(r.exit || "—")}</td>
      <td class="num">${fmtNum(r.discounted_hours)}</td>
      <td class="num">${fmtNum(r.discounted_days)}</td>
      <td class="num">${fmtMoney(r.discount_money)}</td>
      <td>${anexo}</td>
      <td><span class="badge ${r.status_key}">${esc(r.status)}</span></td>
      <td class="hint" style="white-space:normal;margin:0">${esc(r.observation || "—")}</td>
      <td>${actions}</td>
    </tr>`;
  }).join("") || `<tr><td colspan="11" class="empty">Sin novedades para este empleado en el periodo.</td></tr>`;
  modal.classList.remove("hidden");
}

function closeNovEmployee() {
  const modal = $("#novEmployeeModal");
  if (modal) modal.classList.add("hidden");
  state.novEmployeeOpenId = null;
  state.novEmployeeName = "";
}

async function refreshNoveltiesAfterChange() {
  try { await loadNovelties(); } catch (e) { return; }
  if (state.novEmployeeOpenId == null) return;
  const emp = ((state.novelties && state.novelties.by_employee) || [])
    .find(e => Number(e.employee_id) === Number(state.novEmployeeOpenId));
  renderNovEmployeeModal(
    state.novEmployeeOpenId,
    (emp && emp.full_name) || state.novEmployeeName || "Empleado",
    (emp && emp.position) || ""
  );
}

async function refreshNovEmployeeModal() {
  await refreshNoveltiesAfterChange();
}

$("#novPeriod").addEventListener("click", (ev) => {
  const btn = ev.target.closest("button[data-period]");
  if (!btn) return;
  setNovPeriod(btn.dataset.period);
  loadNovelties();
});
$("#btnLoadNovelties").addEventListener("click", loadNovelties);
$("#novMonth").addEventListener("change", loadNovelties);
$("#novIncludeNone").addEventListener("change", loadNovelties);
$("#novOnlyIssues").addEventListener("change", () => {
  if (state.novelties) renderNovelties(state.novelties);
});
$("#btnExportNovelties").addEventListener("click", () => {
  const month = $("#novMonth").value;
  window.location.href =
    `/api/export/summary.xlsx?month=${month}&period=${state.novPeriod}&pay_rest_day=0`;
});

/* ---------------- domingos y festivos ---------------- */
const WEEKDAY_NAMES = ["Domingo", "Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado"];

function renderHolidayList() {
  const tbody = $("#holidaysTable");
  if (!tbody) return;
  const rows = (state.holidays || []).slice().sort((a, b) => a.date.localeCompare(b.date));
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="4" class="empty">No hay festivos registrados. Usa "Cargar festivos de Colombia" o agrega uno manualmente.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows.map(h => {
    const wd = new Date(h.date + "T12:00:00").getDay();
    return `<tr>
      <td>${esc(fmtDateShort(h.date))}</td>
      <td>${esc(WEEKDAY_NAMES[wd] || "")}</td>
      <td><b>${esc(h.name || "Festivo")}</b></td>
      <td><button class="btn small danger" type="button" onclick="deleteHoliday('${esc(h.date)}')">Quitar</button></td>
    </tr>`;
  }).join("");
}

async function afterHolidayChange() {
  await loadHolidays();
  renderHolidayList();
  if ($("#holidayDate")) $("#holidayDate").value = "";
  if ($("#holidayName")) $("#holidayName").value = "";
  renderPermCalendar();
  if (state.currentTab === "attendance") await loadAttendanceDay();
}

async function loadColombiaHolidays() {
  try {
    const res = await apiWithConflictConfirm("/api/holidays/load-co", {
      method: "POST", body: {}
    });
    if (res && res.cancelled) return;
    const y1 = res.year_start || "2026";
    const y2 = res.year_end || "2040";
    let msg = `Festivos de Colombia cargados: ${res.added} nuevo(s) de ${res.total} en ${y1}–${y2}.`;
    if (res.removed) msg += ` Se quitaron ${res.removed} fila(s) de vacaciones/falta automática de días festivos.`;
    showAlert(msg, "success");
    await afterHolidayChange();
  } catch (err) { showAlert(err.message, "error"); }
}

async function addHoliday() {
  const date = ($("#holidayDate") && $("#holidayDate").value) || "";
  const name = (($("#holidayName") && $("#holidayName").value) || "").trim();
  if (!date) { showAlert("Selecciona la fecha del festivo", "error"); return; }
  try {
    const res = await apiWithConflictConfirm("/api/holidays", {
      method: "POST", body: { date: date, name: name || "Festivo" }
    });
    if (res && res.cancelled) return;
    let msg = `Festivo ${fmtDateShort(date)} (${res.name}) registrado.`;
    if (res.removed) msg += ` Se quitaron ${res.removed} fila(s) de vacaciones/falta automática de ese día.`;
    showAlert(msg, "success");
    await afterHolidayChange();
  } catch (err) { showAlert(err.message, "error"); }
}

async function deleteHoliday(date) {
  const name = holidayName(date) || "Festivo";
  const ok = await askConfirm({
    title: "Quitar festivo",
    html: `<p>¿Quitar el festivo ${esc(fmtDateShort(date))} (${esc(name)}) del calendario?</p>`,
    okText: "Sí, quitar",
    okClass: "danger"
  });
  if (!ok) return;
  try {
    await api("/api/holidays/" + encodeURIComponent(date), { method: "DELETE" });
    showAlert("Festivo eliminado", "success");
    await afterHolidayChange();
  } catch (err) { showAlert(err.message, "error"); }
}

async function initFestiveTab() {
  if (!state.activeEmployees) await loadActiveEmployeesForSelects();
  const dateEl = $("#festiveDate");
  if (dateEl && !dateEl.value) dateEl.value = state.today;
  const monthEl = $("#festiveMonth");
  if (monthEl && !monthEl.value) monthEl.value = (state.today || localIsoDate()).slice(0, 7);
  await loadHolidays();
  renderHolidayList();
  await loadFestiveWorks();
}

/* ---------------- descuentos ---------------- */
async function initDiscountsTab() {
  if (!state.discountEmployees || !state.discountEmployees.length) await loadDiscountEmployees();
  const dateEl = $("#discDate");
  if (dateEl && !dateEl.value) dateEl.value = state.today;
  await loadDiscounts();
}

async function loadDiscountEmployees() {
  try {
    const all = await api("/api/employees?status=all");
    state.discountEmployees = all;
    const opts = all.map(e => `<option value="${e.id}">${esc(e.full_name)}</option>`).join("");
    const sel = $("#discEmployee");
    sel.innerHTML = `<option value="">Selecciona un empleado</option>` + opts;
    const listSel = $("#discListEmployee");
    const prev = listSel ? listSel.value : "";
    listSel.innerHTML = `<option value="">Todos</option>` + opts;
    if (prev) listSel.value = prev;
  } catch (e) { /* silencioso */ }
}

async function searchDiscountEmployees() {
  const q = ($("#discSearch") || {}).value || "";
  const rows = await api("/api/employees?status=all&search=" + encodeURIComponent(q.trim()));
  const sel = $("#discEmployee");
  const prev = sel.value;
  sel.innerHTML = `<option value="">Selecciona un empleado</option>` +
    (rows || []).map(e => `<option value="${e.id}">${esc(e.full_name)}</option>`).join("");
  const found = (rows || []).find(e => String(e.id) === String(prev));
  if (found) sel.value = found.id;
}

function ensureDiscountLoanDefaults() {
  const today = state.today || localIsoDate();
  const setIfEmpty = (id, val) => {
    const el = document.getElementById(id);
    if (el && !el.value) el.value = val;
  };
  setIfEmpty("loanFirstDate", today);
  setIfEmpty("loanRequestDate", today);
  setIfEmpty("loanStartDate", today);
  const concept = $("#loanConcept");
  if (concept && !concept.value) concept.value = "Préstamo";
  syncLoanInstallmentCalc("#loanAmount", "#loanCount", "#loanInstallment");
  updateDiscountLoanHint();
}

function syncLoanInstallmentCalc(amountId, countId, installmentId) {
  const amountEl = $(amountId);
  const countEl = $(countId);
  const instEl = $(installmentId);
  if (!amountEl || !countEl || !instEl) return;
  const amount = Number(amountEl.value || 0);
  const count = Math.max(1, Math.round(Number(countEl.value || 1)));
  const suggested = amount > 0 ? Math.ceil(amount / count) : 0;
  const current = Number(instEl.value || 0);
  const auto = instEl.dataset.auto !== "manual";
  if (auto || !current) {
    instEl.value = suggested;
    instEl.dataset.auto = "auto";
  }
  instEl.dataset.lastAuto = String(suggested);
}

function loanCalcSummary(amount, frequency, count, cuota, fecha) {
  const parts = [];
  parts.push(frequency === "mensual"
    ? "1 cuota por mes (conserva la quincena de la primera cuota)"
    : "1 cuota por quincena (1–15 y 16–fin de mes)");
  if (cuota > 0 && count > 0) {
    parts.push(`Total programado: ${fmtMoney(Math.round(cuota * count * 100) / 100)} en ${count} cuota(s)`);
  }
  if (amount > 0 && cuota > 0 && count > 0) {
    const total = Math.round(cuota * count * 100) / 100;
    if (amount > total + 0.01) {
      parts.push("⚠ La cuota × número de cuotas no cubre el monto del préstamo.");
    } else if (count > 1 && amount <= Math.round(cuota * (count - 1) * 100) / 100) {
      parts.push("⚠ La cuota es demasiado alta para el número de cuotas indicado.");
    } else {
      parts.push("La última cuota se ajusta para que la suma sea exactamente el monto.");
    }
  }
  if (fecha) parts.push(`Primera cuota: ${fmtDateShort(fecha)}`);
  return parts.join(" · ");
}

function updateDiscountLoanHint() {
  const hint = $("#loanFormHint");
  if (!hint) return;
  hint.style.color = "";
  hint.textContent = loanCalcSummary(
    Number($("#loanAmount").value || 0),
    $("#loanFrequency").value || "quincenal",
    Math.max(1, Math.round(Number($("#loanCount").value || 1))),
    Number($("#loanInstallment").value || 0),
    $("#loanFirstDate").value || ""
  );
}

function updateDiscountCustom() {
  const reason = $("#discReason") ? $("#discReason").value : "";
  const wrap = $("#discCustomRow");
  const input = $("#discCustomReason");
  if (wrap) wrap.style.display = reason === "Otro" ? "" : "none";
  if (input) input.required = reason === "Otro";
  const isLoan = reason === "Préstamos";
  const loanBox = $("#discLoanBox");
  if (loanBox) loanBox.classList.toggle("hidden", !isLoan);
  const amountRow = $("#discAmountRow");
  if (amountRow) amountRow.classList.toggle("hidden", isLoan);
  if (isLoan) ensureDiscountLoanDefaults();
}

function clearDiscountForm() {
  const sel = $("#discEmployee");
  if (sel) sel.value = "";
  const dateEl = $("#discDate");
  if (dateEl) dateEl.value = state.today;
  const reason = $("#discReason");
  if (reason) reason.value = "";
  const custom = $("#discCustomReason");
  if (custom) custom.value = "";
  const amount = $("#discAmount");
  if (amount) amount.value = 0;
  const notes = $("#discNotes");
  if (notes) notes.value = "";
  ["loanAmount", "loanInstallment"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = 0;
  });
  const count = $("#loanCount");
  if (count) count.value = 1;
  const freq = $("#loanFrequency");
  if (freq) freq.value = "quincenal";
  ["loanFirstDate", "loanApprovalDate", "loanRequestDate", "loanStartDate", "loanNotes"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = "";
  });
  const concept = $("#loanConcept");
  if (concept) concept.value = "Préstamo";
  const file = $("#loanFile");
  if (file) file.value = "";
  const inst = $("#loanInstallment");
  if (inst) inst.dataset.auto = "auto";
  updateDiscountCustom();
}

async function saveDiscount() {
  const eid = $("#discEmployee").value;
  const date = $("#discDate").value;
  const reason = $("#discReason").value;
  if (reason === "Préstamos") {
    await saveLoanFromDiscount();
    return;
  }
  const custom = $("#discCustomReason").value.trim();
  const amount = Number($("#discAmount").value || 0);
  const notes = $("#discNotes").value.trim();
  if (!eid) { showAlert("Selecciona un empleado", "error"); return; }
  if (!date) { showAlert("Selecciona la fecha del descuento", "error"); return; }
  if (!reason) { showAlert("Selecciona el motivo del descuento", "error"); return; }
  if (reason === "Otro" && !custom) { showAlert("Especifica el motivo cuando eliges 'Otro'", "error"); return; }
  if (!amount || amount <= 0) { showAlert("El monto a descontar debe ser mayor a cero", "error"); return; }
  try {
    const res = await api("/api/discounts", {
      method: "POST",
      body: { employee_id: Number(eid), work_date: date, reason: reason, custom_reason: custom, amount: amount, notes: notes }
    });
    showAlert(`Descuento registrado: ${reason}${custom ? " (" + custom + ")" : ""} · ${fmtMoney2(amount)}`, "success");
    clearDiscountForm();
    await loadDiscounts();
  } catch (err) { showAlert(err.message, "error"); }
}

async function saveLoanFromDiscount() {
  const eid = Number($("#discEmployee").value || 0);
  const amount = Number($("#loanAmount").value || 0);
  const frequency = $("#loanFrequency").value || "quincenal";
  const count = Math.round(Number($("#loanCount").value || 0));
  const cuota = Number($("#loanInstallment").value || 0);
  const firstDate = $("#loanFirstDate").value;
  const today = state.today || localIsoDate();
  const requestDate = $("#loanRequestDate").value || $("#discDate").value || today;
  const approvalDate = $("#loanApprovalDate").value || null;
  const startDate = $("#loanStartDate").value || requestDate;
  const concept = ($("#loanConcept").value || "").trim() || "Préstamo";
  const notes = ($("#loanNotes").value || "").trim();
  const hint = $("#loanFormHint");
  const fail = (msg) => {
    if (hint) { hint.textContent = "⚠ " + msg; hint.style.color = "#8A1F1B"; }
    showAlert(msg, "error");
  };
  if (!eid) return fail("Selecciona un empleado");
  if (!(amount > 0)) return fail("El monto del préstamo debe ser mayor a cero");
  if (!(count >= 1 && count <= 120)) return fail("El número de cuotas debe estar entre 1 y 120");
  if (!(cuota > 0)) return fail("El valor de la cuota debe ser mayor a cero");
  if (!firstDate) return fail("Selecciona la fecha de la primera cuota");
  if (amount > Math.round(cuota * count * 100) / 100 + 0.01) {
    return fail("El valor de la cuota y el número de cuotas no cubren el monto del préstamo");
  }
  if (count > 1 && amount <= Math.round(cuota * (count - 1) * 100) / 100) {
    return fail("El valor de la cuota es demasiado alto para el número de cuotas indicado");
  }
  const btn = $("#btnSaveDiscountLoan");
  btn.disabled = true;
  btn.textContent = "Guardando…";
  try {
    let attachment_path = null;
    if ($("#loanFile").files && $("#loanFile").files.length) {
      try {
        attachment_path = await uploadIfAny($("#loanFile"), "prestamos", "prestamo_" + eid + "_" + firstDate);
      } catch (e) { throw new Error("No se pudo subir el soporte: " + e.message); }
    }
    await api("/api/loans", {
      method: "POST",
      body: {
        employee_id: eid, concept: concept, disbursed_amount: amount,
        frequency: frequency, installments_count: count, installment_amount: cuota,
        first_payment_date: firstDate, request_date: requestDate, approval_date: approvalDate,
        start_date: startDate, notes: notes, attachment_path: attachment_path
      }
    });
    showAlert(`Préstamo registrado por ${fmtMoney(amount)} en ${count} cuota(s). Adminístralo en la pestaña Préstamos.`, "success");
    clearDiscountForm();
  } catch (err) {
    fail(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Registrar préstamo";
  }
}

async function loadDiscounts() {
  const month = $("#discMonth") ? $("#discMonth").value : "";
  const eid = $("#discListEmployee") ? $("#discListEmployee").value : "";
  const url = `/api/discounts?month=${month || ""}` + (eid ? `&employee_id=${eid}` : "");
  try {
    const rows = await api(url);
    state.discounts = rows;
    const tbody = $("#discountsTable");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="empty">No hay descuentos registrados.</td></tr>`;
      return;
    }
    tbody.innerHTML = rows.map(d => {
      const reason = d.reason + (d.reason === "Otro" && d.custom_reason ? ` (${d.custom_reason})` : "");
      const isLegacyLoan = d.reason === "Préstamos";
      const actions = isLegacyLoan
        ? `<div class="hint" style="margin:0 0 4px">Se administra en la pestaña Préstamos</div>
           <button class="btn small danger" onclick="deleteDiscount(${d.id})">Eliminar</button>`
        : `<button class="btn small secondary" onclick="openDiscountEdit(${d.id})">Editar</button>
           <button class="btn small danger" onclick="deleteDiscount(${d.id})">Eliminar</button>`;
      return `<tr>
        <td>${esc(d.work_date)}</td>
        <td><b>${esc(d.full_name)}</b><div class="hint" style="margin:0">${esc(d.code || "")}</div></td>
        <td>${esc(d.position || "")}</td>
        <td><span class="badge neutral">${esc(d.pay_group || "")}</span></td>
        <td>${esc(reason)}</td>
        <td class="hint" style="white-space:normal;margin:0">${esc(d.notes || "")}</td>
        <td class="num">${fmtMoney2(d.amount)}</td>
        <td>${actions}</td>
      </tr>`;
    }).join("");
  } catch (err) { showAlert(err.message, "error"); }
}

function updateDiscountEditCustom() {
  const sel = $("#discountEditReason");
  const wrap = $("#discountEditCustomWrap");
  if (!sel || !wrap) return;
  wrap.classList.toggle("hidden", sel.value !== "Otro");
}

function openDiscountEdit(id) {
  const d = (state.discounts || []).find(x => Number(x.id) === Number(id));
  if (!d) { showAlert("No encontré el descuento. Actualiza la tabla e inténtalo de nuevo.", "error"); return; }
  if (d.reason === "Préstamos") {
    showAlert("Los descuentos de préstamos se administran desde la pestaña Préstamos.", "error");
    return;
  }
  state.discountEditId = Number(d.id);
  $("#discountEditId").value = d.id;
  $("#discountEditIntro").textContent =
    `${d.full_name || "Empleado"} (${d.code || ""}) · ${d.position || ""} · ${d.pay_group || ""}`;
  $("#discountEditDate").value = d.work_date || "";
  const reasonSel = $("#discountEditReason");
  reasonSel.value = DISCOUNT_REASONS.includes(d.reason) ? d.reason : "Otro";
  $("#discountEditCustom").value = d.custom_reason || "";
  $("#discountEditAmount").value = d.amount || 0;
  $("#discountEditNotes").value = d.notes || "";
  const notice = $("#discountEditNotice");
  notice.classList.add("hidden");
  notice.textContent = "";
  updateDiscountEditCustom();
  $("#discountEditModal").classList.remove("hidden");
}

function closeDiscountEdit() {
  const modal = $("#discountEditModal");
  if (modal) modal.classList.add("hidden");
  state.discountEditId = null;
}

async function saveDiscountEdit() {
  const id = state.discountEditId;
  const notice = $("#discountEditNotice");
  notice.classList.add("hidden");
  if (!id) return;
  const workDate = $("#discountEditDate").value;
  const reason = $("#discountEditReason").value;
  const custom = $("#discountEditCustom").value.trim();
  const amount = Number($("#discountEditAmount").value || 0);
  const notes = $("#discountEditNotes").value.trim();
  const fail = (msg) => { notice.textContent = msg; notice.classList.remove("hidden"); };
  if (!workDate) return fail("Selecciona la fecha del descuento.");
  if (!reason) return fail("Selecciona el motivo del descuento.");
  if (reason === "Otro" && !custom) return fail("Especifica el motivo cuando eliges 'Otro'.");
  if (!(amount > 0)) return fail("El monto a descontar debe ser mayor a cero.");
  const btn = $("#discountEditSave");
  btn.disabled = true;
  btn.textContent = "Guardando…";
  try {
    await api("/api/discounts/" + id, {
      method: "PUT",
      body: { work_date: workDate, reason: reason, custom_reason: custom, amount: amount, notes: notes }
    });
    closeDiscountEdit();
    showAlert("Descuento actualizado", "success");
    await loadDiscounts();
  } catch (err) {
    fail(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Guardar cambios";
  }
}

async function deleteDiscount(id) {
  if (!confirm("¿Eliminar este descuento?")) return;
  try {
    await api("/api/discounts/" + id, { method: "DELETE" });
    showAlert("Descuento eliminado", "success");
    if (state.discountEditId != null && Number(state.discountEditId) === Number(id)) closeDiscountEdit();
    await loadDiscounts();
  } catch (err) { showAlert(err.message, "error"); }
}

/* ---------------- prestamos ---------------- */
const LOAN_STATUS_LABELS = { activo: "Activo", pagado: "Pagado", liquidacion: "Liquidación", anulado: "Anulado" };

function loanStatusBadge(status) {
  const cls = status === "activo" ? "gold" : status === "pagado" ? "active"
    : status === "liquidacion" ? "inactive" : "neutral";
  return `<span class="badge ${cls}">${esc(LOAN_STATUS_LABELS[status] || status || "—")}</span>`;
}

function loanPeriodText(key) {
  if (!key) return "—";
  const m = String(key).match(/^(\d{4})-(\d{2})-Q([12])$/);
  return m ? `${m[2]}/${m[1]} · Q${m[3]}` : String(key);
}

async function initLoansTab() {
  await loadLoanEmployees();
  await loadLoans();
}

async function loadLoanEmployees() {
  try {
    const all = await api("/api/employees?status=Activo");
    state.activeEmployees = all || [];
    const sel = $("#loanModalEmployee");
    if (sel) {
      const prev = sel.value;
      sel.innerHTML = `<option value="">Selecciona un empleado</option>` +
        state.activeEmployees.map(e => `<option value="${e.id}">${esc(e.full_name)}${e.code ? " · " + esc(e.code) : ""}</option>`).join("");
      if (prev) sel.value = prev;
    }
  } catch (e) { /* silencioso */ }
}

async function loadLoans() {
  const status = ($("#loanStatus") || {}).value || "";
  const month = ($("#loanMonth") || {}).value || "";
  const qs = [];
  if (status) qs.push("status=" + encodeURIComponent(status));
  if (month) qs.push("month=" + encodeURIComponent(month));
  try {
    const rows = await api("/api/loans" + (qs.length ? "?" + qs.join("&") : ""));
    state.loans = rows || [];
    renderLoans();
  } catch (err) { showAlert(err.message, "error"); }
}

function renderLoans() {
  const search = (($("#loanSearch") || {}).value || "").trim().toLowerCase();
  const all = state.loans || [];
  const rows = search
    ? all.filter(l => `${l.full_name || ""} ${l.code || ""} ${l.id_number || ""} ${l.concept || ""}`.toLowerCase().includes(search))
    : all;
  const activeLoans = all.filter(l => l.status === "activo");
  const totalBalance = activeLoans.reduce((s, l) => s + Number(l.balance || 0), 0);
  const totalSettled = all.filter(l => l.status === "liquidacion").reduce((s, l) => s + Number(l.balance || 0), 0);
  const summary = $("#loanSummary");
  if (summary) {
    summary.innerHTML = `<b>${rows.length}</b> préstamo(s) mostrado(s) · ` +
      `<b>${activeLoans.length}</b> activo(s) con saldo <b>${fmtMoney(totalBalance)}</b>` +
      (totalSettled > 0 ? ` · Saldo en liquidación: <b>${fmtMoney(totalSettled)}</b>` : "");
  }
  const tbody = $("#loansTable");
  if (!tbody) return;
  if (!rows.length) {
    const filtered = !!(search || ($("#loanStatus") && $("#loanStatus").value) || ($("#loanMonth") && $("#loanMonth").value));
    tbody.innerHTML = `<tr><td colspan="9" class="empty">No hay préstamos${filtered ? " con estos filtros" : " registrados"}.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows.map(l => {
    const insts = l.installments || [];
    const paidInst = insts.filter(i => i.status === "pagada").length;
    const annulledInst = insts.filter(i => i.status === "anulada").length;
    const totalInst = insts.length || l.installments_count || 0;
    const countText = annulledInst ? `${paidInst}/${totalInst} (${annulledInst} anulada(s))` : `${paidInst}/${totalInst}`;
    return `<tr>
      <td><b>${esc(l.full_name)}</b><div class="hint" style="margin:0">${esc(l.code || "")} · ${esc(l.position || "")}</div></td>
      <td>${esc(l.concept || "Préstamo")}<div class="hint" style="margin:0">Inicio: ${esc(l.start_date || "—")} · 1.ª cuota: ${esc(l.first_payment_date || "—")}</div></td>
      <td class="num">${fmtMoney(l.disbursed_amount)}<div class="hint" style="margin:0">Pagado: ${fmtMoney(l.paid_total)}</div></td>
      <td>${esc(l.frequency_label || l.frequency || "")}</td>
      <td class="num">${countText}</td>
      <td class="num">${fmtMoney(l.installment_amount)}</td>
      <td class="num"><b>${fmtMoney(l.balance)}</b>${l.status === "liquidacion" ? `<div class="hint" style="margin:0">A liquidación</div>` : ""}</td>
      <td>${loanStatusBadge(l.status)}</td>
      <td>
        <button class="btn small secondary" type="button" onclick="openLoanDetail(${l.id})">Administrar</button>
        <button class="btn small gold" type="button" onclick="openLoanPdf(${l.id})">PDF</button>
      </td>
    </tr>`;
  }).join("");
}

function openLoanPdf(id) {
  window.open(`/api/loans/${id}/pdf?inline=1`, "_blank");
}

function updateLoanModalHint() {
  const hint = $("#loanModalSchedule");
  if (!hint) return;
  const locked = $("#loanModalAmount") && $("#loanModalAmount").disabled;
  const text = loanCalcSummary(
    Number($("#loanModalAmount").value || 0),
    $("#loanModalFrequency").value || "quincenal",
    Math.max(1, Math.round(Number($("#loanModalCount").value || 1))),
    Number($("#loanModalInstallment").value || 0),
    $("#loanModalFirstDate").value || ""
  );
  hint.textContent = locked
    ? "Monto, frecuencia, cuotas y primera cuota bloqueados porque el préstamo ya tiene pagos registrados."
    : text;
}

async function openLoanModal(loan, reopenDetailId) {
  if (!loan) await loadLoanEmployees();
  else if (!(state.activeEmployees && state.activeEmployees.length)) await loadLoanEmployees();
  const editing = !!loan;
  state.loanModalEditingId = editing ? Number(loan.id) : null;
  state.loanReopenDetailId = reopenDetailId != null ? Number(reopenDetailId) : null;
  const today = state.today || localIsoDate();
  $("#loanModalTitle").textContent = editing ? "Editar préstamo" : "Nuevo préstamo";
  $("#loanModalIntro").textContent = editing
    ? "Ajusta los datos del préstamo. Si ya tiene pagos registrados no se puede reprogramar monto, cuotas ni frecuencia."
    : "Registra las condiciones del préstamo. El sistema programa las cuotas según la frecuencia elegida.";
  $("#loanModalId").value = editing ? loan.id : "";
  const empSel = $("#loanModalEmployee");
  const empWrap = $("#loanModalEmployeeWrap");
  if (empWrap) empWrap.style.display = editing ? "none" : "";
  if (empSel) empSel.value = editing ? String(loan.employee_id) : "";
  const hasPayments = editing && (loan.payments || []).length > 0;
  const setVal = (id, val) => {
    const el = document.getElementById(id);
    if (el) el.value = val == null ? "" : val;
  };
  setVal("loanModalConcept", editing ? (loan.concept || "Préstamo") : "Préstamo");
  setVal("loanModalAmount", editing ? loan.disbursed_amount : 0);
  setVal("loanModalFrequency", editing ? (loan.frequency || "quincenal") : "quincenal");
  setVal("loanModalCount", editing ? (loan.installments_count || 1) : 1);
  setVal("loanModalInstallment", editing ? loan.installment_amount : 0);
  setVal("loanModalFirstDate", editing ? (loan.first_payment_date || "") : today);
  setVal("loanModalRequestDate", editing ? (loan.request_date || "") : today);
  setVal("loanModalApprovalDate", editing ? (loan.approval_date || "") : "");
  setVal("loanModalStartDate", editing ? (loan.start_date || "") : today);
  setVal("loanModalNotes", editing ? (loan.notes || "") : "");
  const fileEl = $("#loanModalFile");
  if (fileEl) fileEl.value = "";
  ["loanModalAmount", "loanModalFrequency", "loanModalCount", "loanModalInstallment", "loanModalFirstDate"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.disabled = hasPayments;
  });
  const instEl = $("#loanModalInstallment");
  if (instEl) instEl.dataset.auto = editing ? "manual" : "auto";
  state.loanModalExistingFile = editing ? (loan.attachment_path || "") : "";
  const cur = $("#loanModalCurrentFile");
  if (cur) {
    cur.textContent = state.loanModalExistingFile
      ? `📎 ${String(state.loanModalExistingFile).split("/").pop()} (deja vacío para conservar)`
      : "Sin soporte cargado";
  }
  const notice = $("#loanModalNotice");
  notice.classList.add("hidden");
  notice.textContent = "";
  if (hasPayments) {
    notice.textContent = "Este préstamo ya tiene pagos: monto, frecuencia, cuotas y primera cuota quedan bloqueados. Puedes editar concepto, fechas, observación y soporte.";
    notice.classList.remove("hidden");
  }
  updateLoanModalHint();
  $("#loanModal").classList.remove("hidden");
}

function hideLoanModal() {
  const modal = $("#loanModal");
  if (modal) modal.classList.add("hidden");
  state.loanModalEditingId = null;
  state.loanReopenDetailId = null;
  state.loanModalExistingFile = "";
}

function closeLoanModal() {
  const reopenId = state.loanReopenDetailId;
  hideLoanModal();
  if (reopenId) openLoanDetail(reopenId);
}

async function saveLoanModal() {
  const editingId = state.loanModalEditingId;
  const reopenDetailId = state.loanReopenDetailId;
  const notice = $("#loanModalNotice");
  const fail = (msg) => {
    notice.textContent = msg;
    notice.classList.remove("hidden");
    showAlert(msg, "error");
  };
  const today = state.today || localIsoDate();
  const eid = editingId ? null : Number($("#loanModalEmployee").value || 0);
  const concept = ($("#loanModalConcept").value || "").trim() || "Préstamo";
  const amount = Number($("#loanModalAmount").value || 0);
  const frequency = $("#loanModalFrequency").value || "quincenal";
  const count = Math.round(Number($("#loanModalCount").value || 0));
  const cuota = Number($("#loanModalInstallment").value || 0);
  const firstDate = $("#loanModalFirstDate").value;
  const requestDate = $("#loanModalRequestDate").value || today;
  const approvalDate = $("#loanModalApprovalDate").value || null;
  const startDate = $("#loanModalStartDate").value || requestDate;
  const notes = $("#loanModalNotes").value.trim();
  const locked = ["loanModalAmount", "loanModalFrequency", "loanModalCount", "loanModalInstallment", "loanModalFirstDate"]
    .some(id => { const el = document.getElementById(id); return el && el.disabled; });
  if (!editingId && !eid) return fail("Selecciona un empleado.");
  if (!locked) {
    if (!(amount > 0)) return fail("El monto desembolsado debe ser mayor a cero.");
    if (!(count >= 1 && count <= 120)) return fail("El número de cuotas debe estar entre 1 y 120.");
    if (!(cuota > 0)) return fail("El valor de la cuota debe ser mayor a cero.");
    if (!firstDate) return fail("Selecciona la fecha de la primera cuota.");
    if (amount > Math.round(cuota * count * 100) / 100 + 0.01) {
      return fail("El valor de la cuota y el número de cuotas no cubren el monto del préstamo.");
    }
    if (count > 1 && amount <= Math.round(cuota * (count - 1) * 100) / 100) {
      return fail("El valor de la cuota es demasiado alto para el número de cuotas indicado.");
    }
  }
  const btn = $("#loanModalSave");
  btn.disabled = true;
  btn.textContent = "Guardando…";
  try {
    let attachment_path = state.loanModalExistingFile || null;
    if ($("#loanModalFile").files && $("#loanModalFile").files.length) {
      try {
        attachment_path = await uploadIfAny($("#loanModalFile"), "prestamos", "prestamo_" + (eid || editingId || "emp") + "_" + (firstDate || today));
      } catch (e) { throw new Error("No se pudo subir el soporte: " + e.message); }
    }
    let savedId = editingId;
    if (editingId) {
      const body = {
        concept: concept, request_date: requestDate, approval_date: approvalDate,
        start_date: startDate, notes: notes, attachment_path: attachment_path
      };
      if (!locked) {
        body.disbursed_amount = amount;
        body.frequency = frequency;
        body.installments_count = count;
        body.installment_amount = cuota;
        body.first_payment_date = firstDate;
      }
      await api("/api/loans/" + editingId, { method: "PUT", body: body });
      showAlert("Préstamo actualizado", "success");
    } else {
      const res = await api("/api/loans", {
        method: "POST",
        body: {
          employee_id: eid, concept: concept, disbursed_amount: amount,
          frequency: frequency, installments_count: count, installment_amount: cuota,
          first_payment_date: firstDate, request_date: requestDate, approval_date: approvalDate,
          start_date: startDate, notes: notes, attachment_path: attachment_path
        }
      });
      savedId = res && res.id;
      showAlert(`Préstamo registrado por ${fmtMoney(amount)} en ${count} cuota(s)`, "success");
    }
    hideLoanModal();
    await loadLoans();
    if (reopenDetailId) await openLoanDetail(reopenDetailId);
    else if (savedId) { /* el listado ya quedó actualizado */ }
  } catch (err) {
    notice.textContent = err.message;
    notice.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "Guardar préstamo";
  }
}

async function openLoanDetail(loanId) {
  let loan;
  try {
    loan = await api("/api/loans/" + loanId);
  } catch (err) { showAlert(err.message, "error"); return; }
  state.loanDetail = loan;
  $("#loanDetailTitle").textContent = `Préstamo #${loan.id} · ${loan.full_name}`;
  const next = loan.next_installment;
  const settleNote = loan.status === "liquidacion"
    ? `<div class="modal-warning" style="margin-top:8px">Préstamo trasladado a <b>liquidación</b> por retiro del empleado. Saldo registrado: <b>${fmtMoney(loan.balance)}</b>. No se descuenta en nómina.</div>`
    : "";
  $("#loanDetailSummary").innerHTML = `
    <table class="modal-info"><tbody>
      <tr><td>Empleado</td><td><b>${esc(loan.full_name)}</b> · ${esc(loan.code || "")} · ${esc(loan.position || "")}</td></tr>
      <tr><td>Concepto / estado</td><td>${esc(loan.concept || "Préstamo")} · ${loanStatusBadge(loan.status)}</td></tr>
      <tr><td>Monto / condiciones</td><td><b>${fmtMoney(loan.disbursed_amount)}</b> · ${esc(loan.frequency_label || loan.frequency || "")} · ${esc(String(loan.installments_count || 0))} cuota(s) de ${fmtMoney(loan.installment_amount)}</td></tr>
      <tr><td>Fechas</td><td>Solicitud: ${esc(loan.request_date || "—")} · Aprobación: ${esc(loan.approval_date || "—")} · Inicio: ${esc(loan.start_date || "—")} · Primera cuota: ${esc(loan.first_payment_date || "—")}</td></tr>
      <tr><td>Pagado / saldo</td><td>Pagado: <b>${fmtMoney(loan.paid_total)}</b> · Saldo pendiente: <b>${fmtMoney(loan.balance)}</b>${next ? ` · Próxima cuota #${esc(String(next.number))} (${esc(loanPeriodText(next.period))}): ${fmtMoney(Math.max(0, Number(next.amount) - Number(next.paid_amount || 0)))}` : ""}</td></tr>
      <tr><td>Soporte</td><td>${loan.attachment_path
        ? `<a href="/api/file?path=${encodeURIComponent(loan.attachment_path)}" target="_blank" rel="noopener">📎 ${esc(String(loan.attachment_path).split("/").pop())}</a>`
        : "Sin soporte cargado"}</td></tr>
      <tr><td>Observación</td><td>${esc(loan.notes || "—")}</td></tr>
    </tbody></table>${settleNote}`;
  $("#loanDetailInstallments").innerHTML = (loan.installments || []).map(i => {
    const saldo = Math.max(0, Number(i.amount) - Number(i.paid_amount || 0));
    const stLabel = i.status === "pagada" ? "Pagada" : i.status === "parcial" ? "Parcial"
      : i.status === "anulada" ? "Anulada" : i.status === "liquidacion" ? "Liquidación" : "Pendiente";
    const stCls = i.status === "pagada" ? "active" : i.status === "parcial" ? "gold"
      : i.status === "anulada" ? "neutral" : "inactive";
    return `<tr>
      <td class="num">${esc(String(i.number))}</td>
      <td>${esc(loanPeriodText(i.period))}</td>
      <td>${esc(i.due_date || "—")}</td>
      <td class="num">${fmtMoney(i.amount)}</td>
      <td class="num">${fmtMoney(i.paid_amount)}</td>
      <td class="num"><b>${fmtMoney(saldo)}</b></td>
      <td><span class="badge ${stCls}">${esc(stLabel)}</span></td>
      <td>${esc(i.payment_origin || "—")}${i.paid_at ? `<div class="hint" style="margin:0">${esc(String(i.paid_at).slice(0, 10))}</div>` : ""}</td>
    </tr>`;
  }).join("") || `<tr><td colspan="8" class="empty">Sin cuotas programadas.</td></tr>`;
  const payLabels = { cuota: "Pago de cuota", extraordinario: "Abono extraordinario", nomina: "Cierre de quincena (nómina)" };
  $("#loanDetailPayments").innerHTML = (loan.payments || []).map(p => `<tr>
      <td>${esc(p.payment_date || "")}</td>
      <td class="num">${p.installment_number != null ? "#" + esc(String(p.installment_number)) : "—"}</td>
      <td>${esc(loanPeriodText(p.period))}</td>
      <td>${esc(payLabels[p.payment_type] || p.payment_type || "")}</td>
      <td class="num"><b>${fmtMoney(p.amount)}</b></td>
      <td>${esc(p.method || "—")}</td>
      <td class="hint" style="white-space:normal;margin:0">${esc(p.notes || "")}</td>
      <td>${p.attachment_path ? `<a href="/api/file?path=${encodeURIComponent(p.attachment_path)}" target="_blank" rel="noopener">📎 Ver</a>` : "—"}</td>
    </tr>`).join("") || `<tr><td colspan="8" class="empty">Sin pagos registrados.</td></tr>`;
  const payBox = $("#loanPaymentBox");
  if (payBox) payBox.classList.toggle("hidden", loan.status !== "activo");
  const nextDue = next ? Math.max(0, Number(next.amount) - Number(next.paid_amount || 0)) : 0;
  const payAmountEl = $("#loanPayAmount");
  if (payAmountEl) payAmountEl.value = nextDue > 0 ? Math.round(nextDue) : 0;
  const payTypeEl = $("#loanPayType");
  if (payTypeEl) payTypeEl.value = "cuota";
  const payDateEl = $("#loanPayDate");
  if (payDateEl) payDateEl.value = state.today || localIsoDate();
  $("#loanPayMethod").value = "";
  $("#loanPayNotes").value = "";
  const payFile = $("#loanPayFile");
  if (payFile) payFile.value = "";
  const editBtn = $("#btnLoanDetailEdit");
  if (editBtn) editBtn.disabled = loan.status !== "activo";
  const cancelBtn = $("#btnLoanDetailCancelDoc");
  if (cancelBtn) cancelBtn.disabled = loan.status !== "activo";
  const delBtn = $("#btnLoanDetailDelete");
  const hasPays = (loan.payments || []).length > 0;
  if (delBtn) {
    delBtn.disabled = hasPays;
    delBtn.title = hasPays ? "Tiene pagos registrados: usa Anular para conservar el historial." : "";
  }
  const notice = $("#loanDetailNotice");
  notice.classList.add("hidden");
  notice.textContent = "";
  $("#loanDetailModal").classList.remove("hidden");
}

function closeLoanDetail() {
  const modal = $("#loanDetailModal");
  if (modal) modal.classList.add("hidden");
  state.loanDetail = null;
}

function syncLoanPayAmount() {
  const loan = state.loanDetail;
  if (!loan) return;
  const type = $("#loanPayType").value;
  const amountEl = $("#loanPayAmount");
  if (type === "extraordinario") {
    amountEl.value = Math.round(Number(loan.balance || 0));
  } else {
    const next = loan.next_installment;
    amountEl.value = next ? Math.round(Math.max(0, Number(next.amount) - Number(next.paid_amount || 0))) : 0;
  }
}

async function registerLoanPayment() {
  const loan = state.loanDetail;
  const notice = $("#loanDetailNotice");
  const fail = (msg) => {
    notice.textContent = msg;
    notice.classList.remove("hidden");
    showAlert(msg, "error");
  };
  if (!loan) return;
  const amount = Number($("#loanPayAmount").value || 0);
  const paymentType = $("#loanPayType").value || "cuota";
  const paymentDate = $("#loanPayDate").value || state.today || localIsoDate();
  const method = $("#loanPayMethod").value.trim();
  const notes = $("#loanPayNotes").value.trim();
  if (!(amount > 0)) return fail("El monto del pago debe ser mayor a cero.");
  if (amount > Number(loan.balance || 0) + 0.01) {
    return fail(`El pago supera el saldo pendiente (${fmtMoney(loan.balance)}).`);
  }
  const btn = $("#btnLoanRegisterPayment");
  btn.disabled = true;
  btn.textContent = "Registrando…";
  try {
    let attachment_path = null;
    if ($("#loanPayFile").files && $("#loanPayFile").files.length) {
      try {
        attachment_path = await uploadIfAny($("#loanPayFile"), "prestamos", "pago_prestamo_" + loan.id + "_" + paymentDate);
      } catch (e) { throw new Error("No se pudo subir el soporte del pago: " + e.message); }
    }
    const res = await api(`/api/loans/${loan.id}/payments`, {
      method: "POST",
      body: {
        amount: amount, payment_type: paymentType, payment_date: paymentDate,
        method: method, notes: notes, attachment_path: attachment_path
      }
    });
    showAlert(`Pago aplicado: ${fmtMoney(res.amount || amount)}`, "success");
    await loadLoans();
    await openLoanDetail(loan.id);
  } catch (err) {
    fail(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Registrar pago";
  }
}

function editLoanFromDetail() {
  const loan = state.loanDetail;
  if (!loan) return;
  $("#loanDetailModal").classList.add("hidden");
  openLoanModal(loan, loan.id);
}

async function cancelLoanFromDetail() {
  const loan = state.loanDetail;
  if (!loan) return;
  const ok = await askConfirm({
    title: "Anular préstamo",
    html: `<p>¿Anular el préstamo <b>#${loan.id}</b> de ${esc(loan.full_name)} por ${fmtMoney(loan.disbursed_amount)}?</p>
           <p>Se anulan las cuotas pendientes y el saldo de <b>${fmtMoney(loan.balance)}</b> se condona. El historial de pagos se conserva.</p>`,
    okText: "Sí, anular",
    okClass: "danger"
  });
  if (!ok) return;
  try {
    const res = await api(`/api/loans/${loan.id}/cancel`, { method: "POST", body: { reason: "Anulado desde el módulo de préstamos" } });
    showAlert(`Préstamo anulado. Saldo cancelado: ${fmtMoney(res.cancelled_balance || 0)}`, "success");
    await loadLoans();
    await openLoanDetail(loan.id);
  } catch (err) {
    const notice = $("#loanDetailNotice");
    notice.textContent = err.message;
    notice.classList.remove("hidden");
  }
}

async function deleteLoanFromDetail() {
  const loan = state.loanDetail;
  if (!loan) return;
  const ok = await askConfirm({
    title: "Eliminar préstamo",
    html: `<p>¿Eliminar definitivamente el préstamo <b>#${loan.id}</b> de ${esc(loan.full_name)}?</p>
           <p>Solo se permite si no tiene pagos registrados. Esta acción no se puede deshacer.</p>`,
    okText: "Sí, eliminar",
    okClass: "danger"
  });
  if (!ok) return;
  try {
    await api(`/api/loans/${loan.id}`, { method: "DELETE" });
    closeLoanDetail();
    showAlert("Préstamo eliminado", "success");
    await loadLoans();
  } catch (err) {
    const notice = $("#loanDetailNotice");
    notice.textContent = err.message;
    notice.classList.remove("hidden");
  }
}

/* ---------------- historial ---------------- */
async function loadHistoryOptions() {
  try {
    const opts = await api("/api/history/options");
    const entSel = $("#histEntity");
    const actSel = $("#histAction");
    if (entSel) {
      const prev = entSel.value;
      entSel.innerHTML = `<option value="">Todos los módulos</option>` +
        (opts.entities || []).map(e => `<option value="${esc(e.value)}">${esc(e.label)} (${e.count})</option>`).join("");
      entSel.value = prev;
    }
    if (actSel) {
      const prev = actSel.value;
      actSel.innerHTML = `<option value="">Todas las acciones</option>` +
        (opts.actions || []).map(a => `<option value="${esc(a.value)}">${esc(a.label)} (${a.count})</option>`).join("");
      actSel.value = prev;
    }
    state.historyOptionsLoaded = true;
  } catch (e) { /* silencioso */ }
}

function historyFiltersQuery() {
  const params = new URLSearchParams();
  params.set("limit", ($("#historyLimit") || {}).value || "100");
  const entity = ($("#histEntity") || {}).value || "";
  const action = ($("#histAction") || {}).value || "";
  const q = (($("#histSearch") || {}).value || "").trim();
  const from = ($("#histFrom") || {}).value || "";
  const to = ($("#histTo") || {}).value || "";
  if (entity) params.set("entity_type", entity);
  if (action) params.set("action", action);
  if (q) params.set("q", q);
  if (from) params.set("date_from", from);
  if (to) params.set("date_to", to);
  return params.toString();
}

async function loadHistory() {
  if (!state.historyOptionsLoaded) await loadHistoryOptions();
  const tbody = $("#historyTable");
  const hint = $("#historyHint");
  try {
    const rows = await api("/api/history?" + historyFiltersQuery());
    state.historyRows = rows || [];
    if (hint) {
      const filters = [];
      const entSel = $("#histEntity");
      const actSel = $("#histAction");
      if (entSel && entSel.value && entSel.selectedOptions[0]) {
        filters.push("módulo: " + entSel.selectedOptions[0].textContent.replace(/\s*\(\d+\)$/, ""));
      }
      if (actSel && actSel.value && actSel.selectedOptions[0]) {
        filters.push("acción: " + actSel.selectedOptions[0].textContent.replace(/\s*\(\d+\)$/, ""));
      }
      if (($("#histSearch") || {}).value.trim()) filters.push(`texto: "${$("#histSearch").value.trim()}"`);
      if (($("#histFrom") || {}).value) filters.push("desde " + $("#histFrom").value);
      if (($("#histTo") || {}).value) filters.push("hasta " + $("#histTo").value);
      hint.innerHTML = `<b>${state.historyRows.length}</b> registro(s) mostrado(s)` +
        (filters.length ? ` · Filtros: ${esc(filters.join(" · "))}` : " · Sin filtros") +
        ` · Últimos ${esc(($("#historyLimit") || {}).value || "100")} en el rango`;
    }
    if (!tbody) return;
    if (!state.historyRows.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty">Sin movimientos con estos filtros.</td></tr>`;
      return;
    }
    tbody.innerHTML = state.historyRows.map(h => {
      const user = h.user_name || h.user_username || "Sistema";
      const parts = (h.details_parts && h.details_parts.length) ? h.details_parts : [h.details || "(sin detalle)"];
      const detailHtml = parts.map((p, i) =>
        i === 0 ? `<div class="hist-main">${esc(p)}</div>` : `<div class="hist-sub">${esc(p)}</div>`).join("");
      const hasEmpName = parts.join(" ").toLowerCase().includes(String(h.employee_name || "").toLowerCase());
      const empChip = (h.employee_name && !hasEmpName)
        ? `<div class="hint" style="margin:0 0 2px">Empleado: <b>${esc(h.employee_name)}</b></div>` : "";
      const edited = h.was_edited
        ? `<span class="badge gold">Editado</span><div class="hint" style="margin:0">${esc(h.editor_name || "—")}<br>${esc(String(h.edited_at || "").slice(0, 16))}</div>`
        : `<span class="hint">Original</span>`;
      const orig = h.original_details
        ? `<details class="hist-orig"><summary>Ver detalle original</summary><div>${esc(h.original_details)}</div></details>` : "";
      return `<tr>
        <td style="white-space:nowrap">${esc(String(h.created_at || "").slice(0, 16))}</td>
        <td>${esc(user)}</td>
        <td><span class="badge neutral">${esc(h.entity_label || h.entity_type || "")}</span></td>
        <td><b>${esc(h.action_label || h.action || "")}</b></td>
        <td class="hist-detail">${empChip}${detailHtml}${orig}</td>
        <td>${edited}</td>
        <td><button class="btn small secondary" type="button" onclick="openHistoryEdit(${h.id})">Editar</button></td>
      </tr>`;
    }).join("");
  } catch (err) { showAlert(err.message, "error"); }
}

function clearHistoryFilters() {
  ["histEntity", "histAction", "histSearch", "histFrom", "histTo"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = "";
  });
  loadHistory();
}

function openHistoryEdit(id) {
  const h = (state.historyRows || []).find(x => Number(x.id) === Number(id));
  if (!h) { showAlert("No encontré el registro. Actualiza el historial e inténtalo de nuevo.", "error"); return; }
  state.historyEditId = Number(h.id);
  $("#historyEditId").value = h.id;
  $("#historyEditIntro").textContent = `Registro #${h.id} · ${h.entity_label || h.entity_type} · ${h.action_label || h.action}`;
  const rows = [
    ["Fecha y hora", String(h.created_at || "").slice(0, 19)],
    ["Usuario", h.user_name || h.user_username || "Sistema"],
    ["Módulo", h.entity_label || h.entity_type || "—"],
    ["Acción", h.action_label || h.action || "—"],
  ];
  if (h.employee_name) rows.push(["Empleado relacionado", h.employee_name]);
  if (h.was_edited) rows.push(["Editado por", `${h.editor_name || "—"} · ${String(h.edited_at || "").slice(0, 16)}`]);
  $("#historyEditMeta").innerHTML = rows.map(([k, v]) =>
    `<tr><td>${esc(k)}</td><td><b>${esc(v)}</b></td></tr>`).join("");
  const origWrap = $("#historyEditOriginalWrap");
  const origText = h.original_details || "";
  if (origWrap) origWrap.classList.toggle("hidden", !origText);
  const origEl = $("#historyEditOriginal");
  if (origEl) origEl.textContent = origText || "—";
  $("#historyEditDetails").value = h.details || "";
  const notice = $("#historyEditNotice");
  notice.classList.add("hidden");
  notice.textContent = "";
  $("#historyEditModal").classList.remove("hidden");
  setTimeout(() => $("#historyEditDetails").focus(), 40);
}

function closeHistoryEdit() {
  const modal = $("#historyEditModal");
  if (modal) modal.classList.add("hidden");
  state.historyEditId = null;
}

async function saveHistoryEdit() {
  const id = state.historyEditId;
  const notice = $("#historyEditNotice");
  notice.classList.add("hidden");
  if (!id) return;
  const details = $("#historyEditDetails").value.trim();
  if (!details) {
    notice.textContent = "El detalle no puede quedar vacío.";
    notice.classList.remove("hidden");
    return;
  }
  const btn = $("#historyEditSave");
  btn.disabled = true;
  btn.textContent = "Guardando…";
  try {
    await api(`/api/history/${id}`, { method: "PUT", body: { details: details } });
    closeHistoryEdit();
    showAlert("Registro del historial actualizado (se conservó el detalle original)", "success");
    state.historyOptionsLoaded = false;
    await loadHistory();
  } catch (err) {
    notice.textContent = err.message;
    notice.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "Guardar cambios";
  }
}

/* ---------------- dashboard ---------------- */
async function loadDashboard() {
  const month = $("#dashMonth").value || state.month;
  try {
    const [all, active, inactive, summary, attMonth, bonusRows] = await Promise.all([
      api("/api/employees?status=all"),
      api("/api/employees?status=Activo"),
      api("/api/employees?status=Inactivo"),
      api(`/api/summary?month=${month}&period=all&group=planta&pay_rest_day=0`),
      api("/api/attendance?month=" + month),
      api("/api/bonuses?month=" + month)
    ]);
    $("#kpiActive").textContent = active.length;
    $("#kpiInactive").textContent = `${inactive.length} inactivo(s) conservado(s)`;
    $("#kpiRecords").textContent = attMonth.length;

    const noSupport = attMonth.filter(a =>
      a.absence_type === "Remunerado" && !a.attachment_path
    ).length;
    $("#kpiNoSupport").textContent = noSupport;

    const bonusTotal = bonusRows.reduce((s, b) => s + Number(b.amount || 0), 0);
    $("#kpiBonuses").textContent = fmtMoney(bonusTotal);
    $("#kpiBonusFoot").textContent = `Bonos manuales de ${month}`;

    $("#dashHours").textContent = fmtNum(summary.totals.worked_hours) + " h";
    $("#dashDiscounts").textContent = fmtMoney(summary.totals.discount_money);
    $("#dashNet").textContent = fmtMoney(summary.totals.net);
    $("#dashPeriodInfo").textContent =
      `Mes ${month} · ${summary.rows.length} empleado(s) en nómina · periodo ${summary.start} a ${summary.end}`;
  } catch (err) {
    showAlert(err.message, "error");
  }
}

/* ---------------- eventos ---------------- */
attachThousandsFormat("empCode");
attachThousandsFormat("empIdNumber");

$("#btnEmpSearch").addEventListener("click", loadEmployees);
$("#btnFilterBlocked").addEventListener("click", () => toggleAccessFilter("bloqueado"));
$("#btnFilterPending").addEventListener("click", () => toggleAccessFilter("pendiente"));
$("#btnFilterAllAccess").addEventListener("click", () => toggleAccessFilter(""));
$("#accessClose").addEventListener("click", () => $("#accessModal").classList.add("hidden"));
$("#accessModal").addEventListener("click", ev => {
  if (ev.target === $("#accessModal")) $("#accessModal").classList.add("hidden");
});
$("#empSearch").addEventListener("keydown", e => { if (e.key === "Enter") loadEmployees(); });
$("#empCargo").addEventListener("change", loadEmployees);
$("#empStatus").addEventListener("change", loadEmployees);
$("#btnNewEmployee").addEventListener("click", () => openEmployeeForm(null));
$("#btnCancelEmployee").addEventListener("click", () => $("#empFormCard").classList.add("hidden"));
$("#btnSaveEmployee").addEventListener("click", saveEmployee);
document.addEventListener("click", (e) => {
  if (!(e.target instanceof Element) ||
      (!e.target.closest("#empRowMenu") && !e.target.closest(".row-menu-btn"))) {
    closeEmployeeMenu();
  }
});
document.addEventListener("scroll", () => closeEmployeeMenu(), true);
window.addEventListener("resize", closeEmployeeMenu);
$("#empPosition").addEventListener("change", applyRoleSalary);
$("#empPosition").addEventListener("input", applyRoleSalary);
$("#empHours").addEventListener("change", applyRoleSalary);
$("#empHire").addEventListener("change", applyRoleSalary);

$("#btnLoadAttendance").addEventListener("click", () => loadAttendanceDay());
$("#btnClearAutoAbsences").addEventListener("click", clearAutoAbsencesForDay);
$("#btnRestDayAll").addEventListener("click", restDayAll);
$("#btnPayslip").addEventListener("click", openPayslip);
$("#attDate").addEventListener("change", async () => {
  if (state.attDirtyRows && state.attDirtyRows.size) {
    const ok = await askConfirm({
      title: "Cambios sin guardar",
      html: "<p>Hay cambios en la asistencia que aún no se han guardado. ¿Cambiar de fecha de todos modos?</p>",
      okText: "Sí, cambiar"
    });
    if (!ok) {
      $("#attDate").value = state.attDateShown || state.today;
      return;
    }
  }
  await loadAttendanceDay();
});
$("#attTolerance").addEventListener("change", () => loadAttendanceDay());
$("#btnSavePermission").addEventListener("click", openPermissionConfirm);
$("#confirmActionOk").addEventListener("click", () => resolveConfirm(true));
$("#confirmActionCancel").addEventListener("click", () => resolveConfirm(false));
$("#confirmActionModal").addEventListener("click", (e) => {
  if (e.target.id === "confirmActionModal") resolveConfirm(false);
});
$("#btnAddHoliday").addEventListener("click", addHoliday);
$("#btnLoadCoHolidays").addEventListener("click", loadColombiaHolidays);
$("#noveltyConfirmCancel").addEventListener("click", closePermissionConfirm);
$("#noveltyConfirmOk").addEventListener("click", confirmPermissionRange);
$("#noveltyConfirmModal").addEventListener("click", (e) => {
  if (e.target.id === "noveltyConfirmModal") closePermissionConfirm();
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (isConfirmOpen()) { resolveConfirm(false); return; }
  if (state.employeeMenuId != null) { closeEmployeeMenu(); return; }
  if (!$("#loanModal").classList.contains("hidden")) { closeLoanModal(); return; }
  if (!$("#loanDetailModal").classList.contains("hidden")) { closeLoanDetail(); return; }
  if (!$("#discountEditModal").classList.contains("hidden")) { closeDiscountEdit(); return; }
  if (!$("#festiveEditModal").classList.contains("hidden")) { closeFestiveEdit(); return; }
  if (!$("#rehireModal").classList.contains("hidden")) { closeRehireModal(); return; }
  if (!$("#attendanceEditModal").classList.contains("hidden")) closeAttendanceEdit();
  if (!$("#payrollValuesModal").classList.contains("hidden")) closePayrollValuesModal();
  if (!$("#payrollApplyModal").classList.contains("hidden")) closePayrollApply();
  if (!$("#attSummaryModal").classList.contains("hidden")) closeAttSummary();
  if (!$("#novEmployeeModal").classList.contains("hidden")) closeNovEmployee();
  if (!$("#complianceDetailModal").classList.contains("hidden")) closeComplianceDetail();
  if (!$("#noveltyKpiModal").classList.contains("hidden")) closeNoveltyKpi();
  if (!$("#promotionModal").classList.contains("hidden")) closePromotion();
  if (!$("#noveltyConfirmModal").classList.contains("hidden")) closePermissionConfirm();
  if (!$("#resetPassModal").classList.contains("hidden")) closeResetAdminModal();
  if (!$("#deactivateModal").classList.contains("hidden")) closeDeactivateModal();
  if (!$("#historyEditModal").classList.contains("hidden")) closeHistoryEdit();
});
$("#permType").addEventListener("change", updatePermTypeHint);
$("#permEmployee").addEventListener("change", () => {
  updatePermHoursHint();
  renderPermCalendar();
});
$("#permStart").addEventListener("change", () => {
  if (!(state.calendarDraft || []).length && $("#permStart").value) {
    state.calendarMonth = $("#permStart").value.slice(0, 7);
    renderPermCalendar();
  }
});
$("#calPrev").addEventListener("click", () => {
  ensureCalendarMonth();
  const [y, m] = state.calendarMonth.split("-").map(Number);
  const d = new Date(y, m - 2, 1);
  state.calendarMonth = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
  renderPermCalendar();
});
$("#calNext").addEventListener("click", () => {
  ensureCalendarMonth();
  const [y, m] = state.calendarMonth.split("-").map(Number);
  const d = new Date(y, m, 1);
  state.calendarMonth = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
  renderPermCalendar();
});
$("#calClear").addEventListener("click", () => {
  state.calendarDraft = [];
  renderPermCalendar();
});
$("#permLateHours").addEventListener("input", () => {
  $("#permDiscountHours").value = $("#permLateHours").value;
  updatePermHoursHint();
});
$("#permDiscountHours").addEventListener("input", updatePermHoursHint);
$("#btnExportAttendance").addEventListener("click", () => {
  window.location.href = "/api/export/attendance.csv?month=" + ($("#attDate").value || "").slice(0, 7);
});

$("#attEditCancel").addEventListener("click", closeAttendanceEdit);
$("#attEditSave").addEventListener("click", saveAttendanceEdit);
$("#attEditType").addEventListener("change", () => {
  updateAttendanceEditTimed();
  syncDriverStartFromType();
});
$("#attEditLateHours").addEventListener("input", () => {
  $("#attEditDiscountHours").value = $("#attEditLateHours").value;
});
$("#attendanceEditModal").addEventListener("click", (e) => {
  if (e.target.id === "attendanceEditModal") closeAttendanceEdit();
});

$("#promoCancel").addEventListener("click", closePromotion);
$("#promoConfirm").addEventListener("click", confirmPromotion);
$("#promoDate").addEventListener("change", updatePromotionWarning);
$("#promotionModal").addEventListener("click", (e) => {
  if (e.target.id === "promotionModal") closePromotion();
});

$("#btnLoadCompliance").addEventListener("click", loadCompliance);
$("#complianceDetailClose").addEventListener("click", closeComplianceDetail);
$("#noveltyKpiClose").addEventListener("click", closeNoveltyKpi);
$("#noveltyKpiModal").addEventListener("click", (e) => {
  if (e.target.id === "noveltyKpiModal") closeNoveltyKpi();
});
$("#attSummaryClose").addEventListener("click", closeAttSummary);
$("#attSummaryModal").addEventListener("click", (e) => {
  if (e.target.id === "attSummaryModal") closeAttSummary();
});
$("#novEmployeeClose").addEventListener("click", closeNovEmployee);
$("#novEmployeeModal").addEventListener("click", (e) => {
  if (e.target.id === "novEmployeeModal") closeNovEmployee();
});
$("#complianceDetailModal").addEventListener("click", (e) => {
  if (e.target.id === "complianceDetailModal") closeComplianceDetail();
});
$("#arrMonth").addEventListener("change", loadCompliance);
$("#btnLoadPermitRecords").addEventListener("click", loadPermitRecords);
$("#permListStart").addEventListener("change", loadPermitRecords);
$("#permListEnd").addEventListener("change", loadPermitRecords);
$("#permListEmployee").addEventListener("change", loadPermitRecords);

$("#btnLoadBonusPositions").addEventListener("click", loadBonusPositions);
$("#btnLoadPunctuality").addEventListener("click", loadPunctuality);
$("#btnAutoPostulate").addEventListener("click", autoPostulateTop5);
$("#btnAssignPosition").addEventListener("click", assignBonusPosition);

$("#btnLoadSummary").addEventListener("click", loadSummary);
const pvOpenBtn = $("#btnPayrollValues");
if (pvOpenBtn) pvOpenBtn.addEventListener("click", openPayrollValuesModal);
$("#payrollValuesClose").addEventListener("click", closePayrollValuesModal);
$("#payrollValuesModal").addEventListener("click", (e) => {
  if (e.target.id === "payrollValuesModal") closePayrollValuesModal();
});
$("#pvYear").addEventListener("change", () => {
  fillPayrollYearForm(Number($("#pvYear").value));
  setPvNotice("");
});
$("#pvReload").addEventListener("click", () => {
  fillPayrollYearForm(Number($("#pvYear").value));
  setPvNotice("");
});
$("#btnSavePayrollValues").addEventListener("click", savePayrollValuesFromForm);
$("#payrollApplyCancel").addEventListener("click", closePayrollApply);
$("#payrollApplyConfirm").addEventListener("click", confirmPayrollApply);
$("#payrollApplyModal").addEventListener("click", (e) => {
  if (e.target.id === "payrollApplyModal") closePayrollApply();
});
$("#sumMonth").addEventListener("change", () => {
  const def = currentQuincena($("#sumMonth").value);
  if (def) setReportPeriod(def);
  loadSummary();
});

$("#btnSaveBonus").addEventListener("click", saveBonus);
$("#btnLoadBonuses").addEventListener("click", loadBonuses);
$("#bonusMonth").addEventListener("change", async () => {
  await loadBonusPositions();
  await loadPunctuality();
  await loadBonuses();
});

$("#btnLoadHistory").addEventListener("click", loadHistory);
$("#historyLimit").addEventListener("change", loadHistory);
$("#histEntity").addEventListener("change", loadHistory);
$("#histAction").addEventListener("change", loadHistory);
$("#histFrom").addEventListener("change", loadHistory);
$("#histTo").addEventListener("change", loadHistory);
$("#histSearch").addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); loadHistory(); }
});
$("#btnHistClear").addEventListener("click", clearHistoryFilters);
$("#historyEditCancel").addEventListener("click", closeHistoryEdit);
$("#historyEditSave").addEventListener("click", saveHistoryEdit);
$("#historyEditModal").addEventListener("click", e => {
  if (e.target.id === "historyEditModal") closeHistoryEdit();
});

$("#btnDashRefresh").addEventListener("click", loadDashboard);
$("#dashMonth").addEventListener("change", loadDashboard);

/* ---------------- descuentos: eventos ---------------- */
$("#btnDiscSearch").addEventListener("click", searchDiscountEmployees);
$("#discSearch").addEventListener("keydown", e => { if (e.key === "Enter") searchDiscountEmployees(); });
$("#discReason").addEventListener("change", updateDiscountCustom);
$("#btnSaveDiscount").addEventListener("click", saveDiscount);
$("#btnDiscClear").addEventListener("click", clearDiscountForm);
$("#btnLoadDiscounts").addEventListener("click", loadDiscounts);
$("#discListEmployee").addEventListener("change", loadDiscounts);
$("#discMonth").addEventListener("change", loadDiscounts);

/* ---------------- descuentos: prestamo y edicion ---------------- */
$("#btnSaveDiscountLoan").addEventListener("click", saveLoanFromDiscount);
["loanAmount", "loanCount"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("input", () => {
    syncLoanInstallmentCalc("#loanAmount", "#loanCount", "#loanInstallment");
    updateDiscountLoanHint();
  });
});
$("#loanInstallment").addEventListener("input", () => {
  $("#loanInstallment").dataset.auto = "manual";
  updateDiscountLoanHint();
});
$("#loanFrequency").addEventListener("change", updateDiscountLoanHint);
$("#loanFirstDate").addEventListener("change", updateDiscountLoanHint);
$("#discountEditReason").addEventListener("change", updateDiscountEditCustom);
$("#discountEditCancel").addEventListener("click", closeDiscountEdit);
$("#discountEditSave").addEventListener("click", saveDiscountEdit);
$("#discountEditModal").addEventListener("click", e => { if (e.target.id === "discountEditModal") closeDiscountEdit(); });

/* ---------------- prestamos: eventos ---------------- */
$("#btnLoadLoans").addEventListener("click", loadLoans);
$("#btnNewLoan").addEventListener("click", () => openLoanModal(null));
$("#btnLoanClearMonth").addEventListener("click", () => {
  const monthEl = $("#loanMonth");
  if (monthEl) monthEl.value = "";
  loadLoans();
});
$("#loanStatus").addEventListener("change", loadLoans);
$("#loanMonth").addEventListener("change", loadLoans);
$("#loanSearch").addEventListener("input", renderLoans);
$("#loanSearch").addEventListener("keydown", e => { if (e.key === "Enter") renderLoans(); });
$("#loanModalCancel").addEventListener("click", closeLoanModal);
$("#loanModalSave").addEventListener("click", saveLoanModal);
$("#loanModal").addEventListener("click", e => { if (e.target.id === "loanModal") closeLoanModal(); });
["loanModalAmount", "loanModalCount"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("input", () => {
    syncLoanInstallmentCalc("#loanModalAmount", "#loanModalCount", "#loanModalInstallment");
    updateLoanModalHint();
  });
});
$("#loanModalInstallment").addEventListener("input", () => {
  $("#loanModalInstallment").dataset.auto = "manual";
  updateLoanModalHint();
});
$("#loanModalFrequency").addEventListener("change", updateLoanModalHint);
$("#loanModalFirstDate").addEventListener("change", updateLoanModalHint);
$("#loanDetailClose").addEventListener("click", closeLoanDetail);
$("#loanDetailModal").addEventListener("click", e => { if (e.target.id === "loanDetailModal") closeLoanDetail(); });
$("#btnLoanRegisterPayment").addEventListener("click", registerLoanPayment);
$("#loanPayType").addEventListener("change", syncLoanPayAmount);
$("#btnLoanDetailEdit").addEventListener("click", editLoanFromDetail);
$("#btnLoanDetailCancelDoc").addEventListener("click", cancelLoanFromDetail);
$("#btnLoanDetailDelete").addEventListener("click", deleteLoanFromDetail);
$("#btnLoanDetailPdf").addEventListener("click", () => {
  if (state.loanDetail) openLoanPdf(state.loanDetail.id);
});

/* ---------------- domingos y festivos trabajados: eventos ---------------- */
$("#btnLoadFestiveWorks").addEventListener("click", loadFestiveWorks);
$("#festiveMonth").addEventListener("change", loadFestiveWorks);
$("#festiveEditCancel").addEventListener("click", closeFestiveEdit);
$("#festiveEditSave").addEventListener("click", saveFestiveEdit);
$("#festiveEditModal").addEventListener("click", e => { if (e.target.id === "festiveEditModal") closeFestiveEdit(); });

/* ---------------- retirados y reincorporacion: eventos ---------------- */
$("#btnRetSearch").addEventListener("click", loadRetired);
$("#btnRetRefresh").addEventListener("click", loadRetired);
$("#retSearch").addEventListener("keydown", e => { if (e.key === "Enter") loadRetired(); });
$("#rehireCancel").addEventListener("click", closeRehireModal);
$("#rehireConfirm").addEventListener("click", confirmRehire);
$("#rehireModal").addEventListener("click", e => { if (e.target.id === "rehireModal") closeRehireModal(); });

/* ---------------- sesion y cuentas de administracion: eventos ---------------- */
$("#loginForm").addEventListener("submit", doLogin);
$("#btnLogout").addEventListener("click", doLogout);
$("#btnCreateAdmin").addEventListener("click", createAdminUser);
$("#admNewPass").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); createAdminUser(); } });
$("#resetPassCancel").addEventListener("click", closeResetAdminModal);
$("#resetPassSave").addEventListener("click", saveResetAdminPassword);
$("#resetPassModal").addEventListener("click", e => { if (e.target.id === "resetPassModal") closeResetAdminModal(); });
$("#resetPassInput").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); saveResetAdminPassword(); } });
$("#deactivateReason").addEventListener("change", updateDeactivateOther);
$("#deactivateCancel").addEventListener("click", closeDeactivateModal);
$("#deactivateConfirm").addEventListener("click", confirmDeactivateEmployee);
$("#deactivateModal").addEventListener("click", e => { if (e.target.id === "deactivateModal") closeDeactivateModal(); });

/* ---------------- cambiar contraseña ---------------- */
function openChangePassword() {
  $("#cpCurrent").value = "";
  $("#cpNew").value = "";
  $("#cpRepeat").value = "";
  $("#cpNotice").classList.add("hidden");
  $("#changePassModal").classList.remove("hidden");
  setTimeout(() => $("#cpCurrent").focus(), 40);
}
function closeChangePassword() {
  $("#changePassModal").classList.add("hidden");
  $("#cpCurrent").value = "";
  $("#cpNew").value = "";
  $("#cpRepeat").value = "";
}
async function saveChangePassword() {
  const notice = $("#cpNotice");
  const current = $("#cpCurrent").value;
  const next = $("#cpNew").value;
  const repeat = $("#cpRepeat").value;
  notice.classList.add("hidden");
  if (!current || !next) {
    notice.textContent = "Completa la contraseña actual y la nueva.";
    notice.classList.remove("hidden");
    return;
  }
  if (next.length < 8) {
    notice.textContent = "La nueva contraseña debe tener al menos 8 caracteres.";
    notice.classList.remove("hidden");
    return;
  }
  if (next !== repeat) {
    notice.textContent = "La nueva contraseña y su repetición no coinciden.";
    notice.classList.remove("hidden");
    return;
  }
  const btn = $("#cpSave");
  btn.disabled = true;
  try {
    await api("/api/auth/change-password", {
      method: "POST",
      body: { current_password: current, new_password: next }
    });
    closeChangePassword();
    showAlert("Contraseña actualizada. Las demás sesiones abiertas se cerraron.", "success");
  } catch (err) {
    notice.textContent = err.message;
    notice.classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
}
$("#btnChangePassword").addEventListener("click", openChangePassword);
$("#cpCancel").addEventListener("click", closeChangePassword);
$("#cpSave").addEventListener("click", saveChangePassword);

/* ---------------- marcaciones QR: eventos ---------------- */
$("#btnWcLocation").addEventListener("click", useMyLocationForCenter);
$("#btnWcSave").addEventListener("click", saveWorkCenter);
$("#btnWcNew").addEventListener("click", newWorkCenter);
$("#btnLoadMarks").addEventListener("click", loadMarks);
$("#marksDate").addEventListener("change", loadMarks);
$("#btnLoadMarkAlerts").addEventListener("click", loadMarkAlerts);

/* ---------------- arranque ---------------- */
(async function init() {
  startClock();
  try {
    const me = await api("/api/auth/me");
    setCurrentUser(me.user);
    hideLogin();
    await startAppData();
  } catch (e) {
    showLogin();
  }
})();
