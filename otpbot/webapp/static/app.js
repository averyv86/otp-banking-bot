const $ = (id) => document.getElementById(id);

const state = {
  status: null,
  codes: [],
  calls: [],
  es: null,
  esOpen: false,
  installPrompt: null,
  refreshTimer: null,
  tickTimer: null,
  pendingRefresh: null,
};

class HttpError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

/* ------------------------------------------------------------------ api */
async function api(path, { method = "GET", body } = {}) {
  const options = { method, credentials: "same-origin", headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    setConn("offline");
    throw new Error("Network unavailable");
  }
  let data = {};
  try {
    data = await response.json();
  } catch {
    /* empty body */
  }
  if (response.status === 401) {
    showLogin();
    throw new HttpError(401, "Please sign in again");
  }
  if (!response.ok) {
    throw new HttpError(response.status, data.error || `HTTP ${response.status}`);
  }
  return data;
}

/* -------------------------------------------------------------- helpers */
function spaced(code) {
  if (!code) return "";
  if (/^\d{6}$/.test(code)) return `${code.slice(0, 3)} ${code.slice(3)}`;
  if (/^\d{4}$/.test(code)) return `${code.slice(0, 2)} ${code.slice(2)}`;
  return code;
}

function ago(iso) {
  if (!iso) return "never";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "—";
  const seconds = Math.round((Date.now() - then) / 1000);
  if (seconds < 15) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

function toast(message) {
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = message;
  $("toasts").append(el);
  setTimeout(() => el.remove(), 3800);
}

function setBusy(button, busy) {
  button.disabled = busy;
  button.classList.toggle("busy", busy);
}

async function copyText(text, button) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  toast(`Copied ${text}`);
  if (button) {
    const original = button.innerHTML;
    button.textContent = "✓";
    setTimeout(() => {
      button.innerHTML = original;
    }, 1200);
  }
}

/* ---------------------------------------------------------------- views */
function showLogin() {
  closeEvents();
  clearInterval(state.tickTimer);
  $("dashboard").hidden = true;
  $("login-view").hidden = false;
  $("login-error").textContent = "";
  const password = $("password");
  password.value = "";
  setTimeout(() => password.focus(), 30);
}

async function openDashboard() {
  $("login-view").hidden = true;
  $("dashboard").hidden = false;
  await refreshAll();
  connectEvents();
  clearInterval(state.tickTimer);
  state.tickTimer = setInterval(() => {
    if (document.hidden) return;
    renderStatus();
    renderCodes();
    refreshCalls();
  }, 30000);
  if (new URLSearchParams(location.search).get("action") === "check") {
    history.replaceState(null, "", location.pathname);
    doCheck();
  }
}

/* --------------------------------------------------------------- status */
function updatePill() {
  const pill = $("status-pill");
  const text = $("status-text");
  pill.classList.remove("live", "paused", "offline");
  if (!navigator.onLine) {
    pill.classList.add("offline");
    text.textContent = "offline";
    return;
  }
  if (state.status?.paused) {
    pill.classList.add("paused");
    text.textContent = "paused";
    return;
  }
  pill.classList.add("live");
  text.textContent = state.esOpen ? "live" : "online";
}

function setConn(kind) {
  const conn = $("conn");
  if (kind === "offline") conn.textContent = "offline — showing cached data";
  else if (kind === "live") conn.textContent = "live";
  else conn.textContent = "reconnecting…";
  updatePill();
}

function renderStatus() {
  const status = state.status;
  if (!status) return;
  updatePill();

  $("stat-codes").textContent = String(status.stats.codes);
  $("stat-scanned").textContent = String(status.stats.scanned);
  $("stat-check").textContent = ago(status.last_check);
  $("stat-check").title = status.last_check || "";

  $("pause-btn").textContent = status.paused ? "Resume" : "Pause";
  $("pause-btn").setAttribute("aria-pressed", status.paused ? "true" : "false");

  $("fact-source").textContent = status.source;
  $("fact-poll").textContent = `every ${status.poll_interval}s`;
  $("fact-telegram").textContent = !status.telegram.configured
    ? "not configured"
    : status.telegram.bound
      ? "bound"
      : "waiting for /start";
  $("fact-delete").textContent = status.delete_after_min
    ? `${status.delete_after_min} min`
    : "off";
  $("fact-ingest").textContent = `${location.origin}${status.ingest.url}`;
  $("fact-ingest-token").textContent = status.ingest.token;
  $("fact-version").textContent = status.version;

  for (const id of ["fact-ingest", "fact-ingest-token"]) {
    const element = $(id);
    element.title = "Tap to copy";
    element.onclick = () => {
      const value = element.textContent;
      if (value && value !== "—") copyText(value, null);
    };
  }

  const textarea = $("allowlist");
  if (document.activeElement !== textarea) {
    textarea.value = status.allowlist.patterns.join(", ");
  }
  $("allowlist-msg").textContent = status.allowlist.custom
    ? "Using a saved allowlist (overrides the environment)."
    : `Using the environment allowlist (${status.allowlist.env.length} pattern(s)).`;

  if ("Notification" in window && Notification.permission === "granted") {
    $("alerts-btn").textContent = "Alerts on";
  }
  const voiceMissing = status.voice.missing.join(", ");
  $("voice-msg").textContent = status.voice.configured
    ? status.voice.tts
      ? `Twilio + ${status.voice.tts} ready`
      : "Twilio voice ready"
    : "Voice not configured";
  $("voice-msg").title = status.voice.configured ? "" : voiceMissing;
  fillSettings(status.settings);
}

const credFields = {
  imap_user: "set-imap_user",
  imap_password: "set-imap_password",
  imap_host: "set-imap_host",
  imap_port: "set-imap_port",
  telegram_token: "set-telegram_token",
  telegram_chat_id: "set-telegram_chat_id",
  twilio_account_sid: "set-twilio_account_sid",
  twilio_auth_token: "set-twilio_auth_token",
  twilio_from_number: "set-twilio_from_number",
  public_base_url: "set-public_base_url",
  tts_provider: "set-tts_provider",
  elevenlabs_api_key: "set-elevenlabs_api_key",
  elevenlabs_voice_id: "set-elevenlabs_voice_id",
  elevenlabs_model: "set-elevenlabs_model",
  azure_speech_key: "set-azure_speech_key",
  azure_speech_region: "set-azure_speech_region",
  azure_voice: "set-azure_voice",
  web_password: "set-web_password",
  ingest_token: "set-ingest_token",
};

function fillSettings(settings) {
  if (!settings) return;
  for (const [key, id] of Object.entries(credFields)) {
    const element = $(id);
    if (document.activeElement === element) continue;
    const value = settings[key];
    element.value = value === null || value === undefined ? "" : String(value);
  }
}

async function saveSettings(event) {
  event.preventDefault();
  const button = $("save-settings");
  const message = $("settings-msg");
  const payload = {};
  for (const [key, id] of Object.entries(credFields)) {
    const raw = $(id).value.trim();
    payload[key] = key === "telegram_chat_id" || key === "imap_port"
      ? raw
      : raw;
  }
  setBusy(button, true);
  message.textContent = "Saving…";
  try {
    await api("/api/settings", { method: "PUT", body: payload });
    message.textContent = "Saved and applied";
    toast("Settings saved and applied");
    await refreshAll();
  } catch (error) {
    message.textContent = error.message;
    toast(error.message);
  } finally {
    setBusy(button, false);
  }
}

function renderCalls() {
  const call = state.calls[0];
  if (!call) {
    $("last-call").textContent = state.status?.voice.configured
      ? "No calls yet."
      : "";
    return;
  }
  const code = call.data?.code ? ` · code ${spaced(call.data.code)}` : "";
  $("last-call").textContent = `Last call: ${call.phone} · ${call.status}${code}`;
}

function renderCodes() {
  const latest = state.codes[0];
  const latestCode = $("latest-code");
  if (latest) {
    latestCode.textContent = spaced(latest.code);
    latestCode.classList.remove("empty");
    $("copy-latest").disabled = false;
    $("copy-latest").dataset.code = latest.code;
    $("latest-meta").textContent = ago(latest.received_at);
    $("latest-meta").title = latest.received_at || "";
    $("latest-bank").textContent = latest.bank || "Unknown sender";
    const chip = $("latest-confidence");
    chip.hidden = latest.confidence === "high";
    chip.textContent = "heuristic match";
  } else {
    latestCode.textContent = "------";
    latestCode.classList.add("empty");
    $("copy-latest").disabled = true;
    delete $("copy-latest").dataset.code;
    $("latest-meta").textContent = "";
    $("latest-bank").textContent = "No codes yet — email, SMS, or phone forwarder";
    $("latest-confidence").hidden = true;
  }

  const list = $("code-list");
  list.replaceChildren();
  $("empty").hidden = state.codes.length > 0;

  for (const item of state.codes) {
    const li = document.createElement("li");
    li.className = "code-item";

    const code = document.createElement("span");
    code.className = "code";
    code.textContent = spaced(item.code);

    const meta = document.createElement("span");
    meta.className = "item-meta";
    const bank = document.createElement("span");
    bank.textContent = item.bank || "Unknown sender";
    const when = document.createElement("span");
    when.textContent = ago(item.received_at);
    when.title = item.received_at || "";
    meta.append(bank, when);

    if (item.confidence !== "high") {
      const tag = document.createElement("span");
      tag.className = "tag warn";
      tag.textContent = "heuristic";
      meta.append(tag);
    }
    if (!item.forwarded_at) {
      const tag = document.createElement("span");
      tag.className = "tag";
      tag.textContent = "not relayed";
      meta.append(tag);
    }
    if (item.subject) li.title = item.subject;

    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "btn ghost copy-icon";
    copy.setAttribute("aria-label", `Copy code ${item.code}`);
    copy.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></svg>';
    copy.addEventListener("click", () => copyText(item.code, copy));

    li.append(code, meta, copy);
    list.append(li);
  }
}

/* ----------------------------------------------------------------- data */
async function refreshAll() {
  try {
    const [status, codes, calls] = await Promise.all([
      api("/api/status"),
      api("/api/codes?limit=30"),
      api("/api/calls?limit=5"),
    ]);
    state.status = status;
    state.codes = codes.codes;
    state.calls = calls.calls;
    renderStatus();
    renderCodes();
    renderCalls();
  } catch (error) {
    if (!(error instanceof HttpError)) toast(error.message);
  }
}

async function refreshCalls() {
  try {
    const data = await api("/api/calls?limit=5");
    state.calls = data.calls;
    renderCalls();
  } catch {
    /* status refresh will surface errors */
  }
}

async function startVoiceCall() {
  const phone = $("call-phone").value.trim();
  if (!phone) {
    toast("Enter a phone number in +country format");
    $("call-phone").focus();
    return;
  }
  const body = {
    kind: $("call-kind").value,
    phone,
    name: $("call-name").value.trim(),
    company: $("call-company").value.trim(),
    digits: Number($("call-digits").value || 6),
    card_type: $("call-card").value.trim() || "Visa",
    last4: $("call-last4").value.trim(),
  };
  const button = $("call-btn");
  setBusy(button, true);
  $("voice-msg").textContent = "Starting call…";
  try {
    await api("/api/call", { method: "POST", body });
    toast(`Calling ${phone}`);
    $("voice-msg").textContent = "Call started";
    setTimeout(refreshCalls, 12000);
    setTimeout(refreshCalls, 30000);
  } catch (error) {
    $("voice-msg").textContent = error.message;
    toast(error.message);
  } finally {
    setBusy(button, false);
  }
}

function scheduleRefresh() {
  clearTimeout(state.pendingRefresh);
  state.pendingRefresh = setTimeout(refreshAll, 400);
}

/* --------------------------------------------------------------- events */
function connectEvents() {
  if (!("EventSource" in window)) {
    setConn("live");
    return;
  }
  closeEvents();
  const source = new EventSource("/api/events");
  state.es = source;
  source.onopen = () => {
    state.esOpen = true;
    setConn("live");
  };
  source.onerror = () => {
    state.esOpen = false;
    setConn("reconnecting");
  };
  source.onmessage = (message) => {
    let event;
    try {
      event = JSON.parse(message.data);
    } catch {
      return;
    }
    if (event.type === "code") {
      toast(`New code ${spaced(event.code)}${event.bank ? ` · ${event.bank}` : ""}`);
      if (navigator.vibrate) navigator.vibrate(60);
      notifyCode(event);
      scheduleRefresh();
    } else if (event.type === "status") {
      scheduleRefresh();
    }
  };
}

function closeEvents() {
  if (state.es) {
    state.es.close();
    state.es = null;
  }
  state.esOpen = false;
}

async function notifyCode(event) {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  if (!document.hidden) return;
  try {
    const registration = await navigator.serviceWorker.getRegistration();
    if (registration) {
      await registration.showNotification(`OTP ${spaced(event.code)}`, {
        body: event.bank || "New bank code",
        tag: `otp-${event.message_id || event.code}`,
        icon: "/static/icon-192.png",
        badge: "/static/icon-192.png",
        vibrate: [60, 40, 60],
      });
    }
  } catch {
    /* notifications are best effort */
  }
}

/* --------------------------------------------------------------- actions */
async function doCheck() {
  const button = $("check-btn");
  const message = $("control-msg");
  setBusy(button, true);
  message.textContent = "Checking mailbox…";
  try {
    const result = await api("/api/check", { method: "POST" });
    const noMailbox = state.status?.source.startsWith("none");
    message.textContent = result.forwarded
      ? `${result.forwarded} new code(s)`
      : noMailbox
        ? "No mailbox configured — use Add code or the phone forwarder"
        : "No new codes";
    toast(
      result.forwarded
        ? `${result.forwarded} new code(s)`
        : noMailbox
          ? "No mailbox configured"
          : "No new codes",
    );
    await refreshAll();
  } catch (error) {
    message.textContent = error.message;
    toast(error.message);
  } finally {
    setBusy(button, false);
  }
}

function openManualDialog() {
  const dialog = $("manual-dialog");
  $("manual-text").value = "";
  if (typeof dialog.showModal === "function") dialog.showModal();
  else dialog.setAttribute("open", "");
  $("manual-text").focus();
}

async function addManualCode() {
  const text = $("manual-text").value.trim();
  if (!text) return;
  try {
    const result = await api("/api/manual", { method: "POST", body: { text } });
    $("manual-dialog").close();
    if (result.code) {
      toast(`Code ${spaced(result.code)} added`);
      await refreshAll();
    } else {
      toast("No code found in that text");
    }
  } catch (error) {
    toast(error.message);
  }
}

async function togglePause() {
  const paused = state.status?.paused;
  try {
    await api(paused ? "/api/resume" : "/api/pause", { method: "POST" });
    toast(paused ? "Forwarding resumed" : "Forwarding paused");
    await refreshAll();
  } catch (error) {
    toast(error.message);
  }
}

async function testTelegram() {
  const button = $("test-btn");
  setBusy(button, true);
  try {
    await api("/api/telegram/test", { method: "POST" });
    toast("Test message sent to Telegram");
  } catch (error) {
    toast(
      error.message.includes("not configured")
        ? "Telegram isn't configured — add TELEGRAM_BOT_TOKEN"
        : error.message,
    );
  } finally {
    setBusy(button, false);
  }
}

async function saveAllowlist() {
  const patterns = $("allowlist").value
    .split(/[\n,]+/)
    .map((value) => value.trim())
    .filter(Boolean);
  try {
    await api("/api/allowlist", { method: "PUT", body: { patterns } });
    toast("Allowlist saved");
    await refreshAll();
  } catch (error) {
    toast(error.message);
  }
}

async function resetAllowlist() {
  try {
    await api("/api/allowlist", { method: "DELETE" });
    toast("Using the environment allowlist");
    await refreshAll();
  } catch (error) {
    toast(error.message);
  }
}

async function enableAlerts() {
  if (!("Notification" in window)) {
    toast("This browser cannot show notifications");
    return;
  }
  let permission = Notification.permission;
  if (permission === "default") permission = await Notification.requestPermission();
  if (permission !== "granted") {
    toast("Notifications are blocked in browser settings");
    return;
  }
  $("alerts-btn").textContent = "Alerts on";
  toast("Device alerts enabled");
  try {
    const registration = await navigator.serviceWorker.getRegistration();
    if (registration) {
      await registration.showNotification("OTP Relay alerts enabled", {
        body: "New codes will pop up while the app is open.",
        icon: "/static/icon-192.png",
        tag: "otp-alerts-enabled",
      });
    }
  } catch {
    /* ignore */
  }
}

/* ---------------------------------------------------------------- install */
function isStandalone() {
  return (
    window.matchMedia("(display-mode: standalone)").matches ||
    navigator.standalone === true
  );
}

function showInstall() {
  if (!isStandalone()) $("install-btn").hidden = false;
}

async function installApp() {
  if (state.installPrompt) {
    state.installPrompt.prompt();
    const choice = await state.installPrompt.userChoice;
    state.installPrompt = null;
    if (choice.outcome === "accepted") {
      $("install-btn").hidden = true;
      toast("Installed");
    }
    return;
  }
  const iOS = /iphone|ipad|ipod/i.test(navigator.userAgent);
  toast(
    iOS
      ? "On iPhone: tap Share, then “Add to Home Screen”"
      : "Use your browser menu → Install app",
  );
}

/* ------------------------------------------------------------------ bind */
function bindEvents() {
  $("login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = $("login-btn");
    const error = $("login-error");
    error.textContent = "";
    setBusy(button, true);
    try {
      await api("/api/login", {
        method: "POST",
        body: { password: $("password").value },
      });
      await openDashboard();
    } catch (exception) {
      if (!(exception instanceof HttpError) || exception.status !== 401) {
        error.textContent = exception.message;
      } else {
        error.textContent = "Wrong password";
      }
      $("password").select();
    } finally {
      setBusy(button, false);
    }
  });

  $("logout-btn").addEventListener("click", async () => {
    try {
      await api("/api/logout", { method: "POST" });
    } catch {
      /* already signed out */
    }
    state.status = null;
    state.codes = [];
    showLogin();
    toast("Signed out");
  });

  $("check-btn").addEventListener("click", doCheck);
  $("pause-btn").addEventListener("click", togglePause);
  $("call-btn").addEventListener("click", startVoiceCall);
  $("call-kind").addEventListener("change", (event) => {
    const defaults = { cvv: 3, pin: 4, ssn: 9 };
    $("call-digits").value = defaults[event.target.value] || 6;
  });
  $("manual-btn").addEventListener("click", openManualDialog);
  $("manual-cancel").addEventListener("click", () => $("manual-dialog").close());
  $("manual-form").addEventListener("submit", (event) => {
    event.preventDefault();
    addManualCode();
  });
  $("credentials-form").addEventListener("submit", saveSettings);
  $("test-btn").addEventListener("click", testTelegram);
  $("refresh-btn").addEventListener("click", refreshAll);
  $("save-allowlist").addEventListener("click", saveAllowlist);
  $("reset-allowlist").addEventListener("click", resetAllowlist);
  $("alerts-btn").addEventListener("click", enableAlerts);
  $("install-btn").addEventListener("click", installApp);
  $("copy-latest").addEventListener("click", (event) => {
    const code = event.currentTarget.dataset.code;
    if (code) copyText(code, event.currentTarget);
  });

  window.addEventListener("online", () => {
    setConn("live");
    scheduleRefresh();
  });
  window.addEventListener("offline", () => setConn("offline"));
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !$("dashboard").hidden) scheduleRefresh();
  });
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    state.installPrompt = event;
    showInstall();
  });
  window.addEventListener("appinstalled", () => {
    $("install-btn").hidden = true;
  });
}

/* ------------------------------------------------------------------- pwa */
async function registerServiceWorker() {
  if (!("serviceWorker" in navigator)) return;
  try {
    await navigator.serviceWorker.register("/sw.js", { scope: "/" });
  } catch (error) {
    console.warn("service worker registration failed", error);
  }
}

/* ------------------------------------------------------------------ boot */
async function boot() {
  bindEvents();
  registerServiceWorker();
  if (/iphone|ipad|ipod/i.test(navigator.userAgent)) showInstall();
  if (!navigator.onLine) setConn("offline");
  try {
    const session = await api("/api/session");
    if (session.authenticated) await openDashboard();
    else showLogin();
  } catch (error) {
    if (!(error instanceof HttpError)) {
      showLogin();
      $("login-error").textContent = "Cannot reach the server";
    }
  }
}

boot();
