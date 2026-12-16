/* Qubo Camera Studio Frontend Controller */

const state = {
  auth: { authenticated: false },
  cameras: [],
  activeCameraId: null,
  streamStatus: { running: false, state: "idle" },
  playerMode: "mse",
  wsStream: null,
  wsEvents: null,
  mediaSource: null,
  sourceBuffer: null,
  mseQueue: [],
  mseMime: null,
  audioCtx: null,
  analyser: null,
  audioSourceNode: null,
  recInterval: null,
  recStartedAt: null,
};

const $ = (id) => document.getElementById(id);

function toast(msg, kind = "info") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("toastContainer").appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const text = await res.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    throw new Error(data.detail || `HTTP ${res.status}`);
  }
  return data;
}

function activeCamera() {
  return state.cameras.find((c) => c.device_id === state.activeCameraId) || null;
}

/* ==================== MSE Video + Audio Player ==================== */

function disconnectVideoStream() {
  if (state.wsStream) {
    try { state.wsStream.close(); } catch {}
    state.wsStream = null;
  }
  state.mseQueue = [];
  state.sourceBuffer = null;
  state.mediaSource = null;
  state.mseMime = null;

  const video = $("liveVideo");
  video.pause();
  video.removeAttribute("src");
  video.load();
  $("mjpegImg").src = "";
  $("mjpegImg").classList.add("hidden");
  video.classList.remove("hidden");
}

function flushMseQueue() {
  const sb = state.sourceBuffer;
  if (!sb || sb.updating || state.mseQueue.length === 0) return;
  const chunk = state.mseQueue.shift();
  try {
    sb.appendBuffer(chunk);
  } catch (err) {
    console.warn("MSE appendBuffer error:", err);
    // Recover on QuotaExceededError by trimming old buffer
    if (err.name === "QuotaExceededError" && sb.buffered.length > 0) {
      const start = sb.buffered.start(0);
      const end = sb.buffered.end(sb.buffered.length - 1);
      if (end - start > 6) {
        try { sb.remove(start, end - 3); } catch {}
      }
      state.mseQueue.unshift(chunk);
    }
  }
}

function initMediaSource(mime) {
  const video = $("liveVideo");
  if (!("MediaSource" in window) || !MediaSource.isTypeSupported(mime)) {
    // Fallback to direct HTTP fMP4 if browser rejects MSE codec
    $("codecBadge").textContent = "HTTP MP4 fallback";
    video.src = `/api/stream/live.mp4?t=${Date.now()}`;
    video.play().catch(() => {});
    return false;
  }

  state.mseMime = mime;
  state.mseQueue = [];
  const ms = new MediaSource();
  state.mediaSource = ms;
  video.src = URL.createObjectURL(ms);
  $("codecBadge").textContent = mime.replace('video/mp4; codecs="', "").replace('"', "");

  ms.addEventListener("sourceopen", () => {
    try {
      const sb = ms.addSourceBuffer(mime);
      sb.mode = "segments";
      state.sourceBuffer = sb;
      sb.addEventListener("updateend", () => {
        // Keep latency tight by catching up to live edge
        if (video.buffered.length > 0) {
          const end = video.buffered.end(video.buffered.length - 1);
          if (end - video.currentTime > 2.2) {
            video.currentTime = Math.max(0, end - 0.35);
          }
          // Trim buffer older than 20s to keep memory flat
          const start = video.buffered.start(0);
          if (!sb.updating && end - start > 25) {
            try { sb.remove(start, end - 12); return; } catch {}
          }
        }
        flushMseQueue();
      });
      flushMseQueue();
      video.play().catch(() => {});
    } catch (err) {
      console.error("Failed to create SourceBuffer:", err);
      toast(`MSE error: ${err.message}`, "err");
    }
  });
  return true;
}

function connectVideoStream() {
  disconnectVideoStream();
  $("videoPlaceholder").classList.add("hidden");

  if (state.playerMode === "mjpeg") {
    $("liveVideo").classList.add("hidden");
    const img = $("mjpegImg");
    img.classList.remove("hidden");
    img.src = `/api/stream/mjpeg?t=${Date.now()}`;
    $("codecBadge").textContent = "MJPEG";
    return;
  }

  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws/stream`);
  ws.binaryType = "arraybuffer";
  state.wsStream = ws;

  ws.onmessage = (ev) => {
    if (typeof ev.data === "string") {
      const msg = JSON.parse(ev.data);
      if (msg.type === "mime" && msg.mime) {
        if (msg.mime !== state.mseMime) {
          initMediaSource(msg.mime);
        }
      } else if (msg.type === "eof") {
        $("videoPlaceholder").classList.remove("hidden");
      }
      return;
    }
    const buf = new Uint8Array(ev.data);
    if (!state.mediaSource) return;
    if (state.mseQueue.length > 30) {
      state.mseQueue.splice(0, state.mseQueue.length - 10);
    }
    state.mseQueue.push(buf);
    flushMseQueue();
  };

  ws.onclose = () => {
    if (state.wsStream === ws && state.streamStatus.running && state.playerMode === "mse") {
      setTimeout(() => {
        if (state.wsStream === ws && state.streamStatus.running) connectVideoStream();
      }, 1500);
    }
  };
}

/* ==================== Web Audio Level Meter ==================== */

function setupAudioMeter() {
  if (state.audioCtx) return;
  const video = $("liveVideo");
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const src = ctx.createMediaElementSource(video);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 128;
    src.connect(analyser);
    analyser.connect(ctx.destination);
    state.audioCtx = ctx;
    state.analyser = analyser;
    state.audioSourceNode = src;
    drawAudioMeter();
  } catch (err) {
    console.warn("Audio meter unavailable:", err);
  }
}

function drawAudioMeter() {
  const canvas = $("audioMeter");
  const c = canvas.getContext("2d");
  const data = new Uint8Array(state.analyser.frequencyBinCount);

  function frame() {
    requestAnimationFrame(frame);
    c.clearRect(0, 0, canvas.width, canvas.height);
    if (!state.analyser || $("liveVideo").muted || !state.streamStatus.running) {
      c.fillStyle = "#1f2937";
      c.fillRect(0, 0, canvas.width, canvas.height);
      return;
    }
    state.analyser.getByteTimeDomainData(data);
    let peak = 0;
    for (let i = 0; i < data.length; i++) {
      const v = Math.abs(data[i] - 128) / 128;
      if (v > peak) peak = v;
    }
    const level = Math.min(1, peak * 2.4);
    const bars = 20;
    const barW = (canvas.width - (bars - 1) * 2) / bars;
    const activeBars = Math.round(level * bars);
    for (let i = 0; i < bars; i++) {
      c.fillStyle =
        i < activeBars
          ? i > 15 ? "#ef4444" : i > 11 ? "#f59e0b" : "#22c55e"
          : "#1e2636";
      c.fillRect(i * (barW + 2), 3, barW, canvas.height - 6);
    }
  }
  frame();
}

/* ==================== UI Rendering ==================== */

function renderAuth() {
  const auth = state.auth;
  const btn = $("authBtn");
  if (auth.authenticated) {
    btn.textContent = auth.email ? `Account: ${auth.email}` : "Account: Signed In";
    btn.className = "btn btn-secondary";
    $("authSignedInBox").classList.remove("hidden");
    $("authFormsBox").classList.add("hidden");
    const mins = auth.seconds_remaining != null ? `${Math.max(0, Math.round(auth.seconds_remaining / 60))}m left` : "active";
    $("signedInDetails").textContent = `${auth.email || auth.user_uuid} • ${auth.session_type} (${mins})`;
  } else {
    btn.textContent = "Sign In to Qubo";
    btn.className = "btn btn-primary";
    $("authSignedInBox").classList.add("hidden");
    $("authFormsBox").classList.remove("hidden");
  }
}

function renderCameras() {
  const sel = $("cameraSelect");
  sel.innerHTML = "";
  if (state.cameras.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = state.auth.authenticated ? "No Qubo cameras found" : "Sign in to load cameras";
    sel.appendChild(opt);
    state.activeCameraId = null;
  } else {
    for (const cam of state.cameras) {
      const opt = document.createElement("option");
      opt.value = cam.device_id;
      opt.textContent = `${cam.name} (${cam.model})`;
      sel.appendChild(opt);
    }
    if (!state.activeCameraId || !state.cameras.some((c) => c.device_id === state.activeCameraId)) {
      state.activeCameraId = state.cameras[0].device_id;
    }
    sel.value = state.activeCameraId;
  }
  renderActiveCameraDetails();
}

function renderActiveCameraDetails() {
  const cam = activeCamera();
  const enabled = Boolean(cam);

  $("privacyToggle").disabled = !enabled;
  $("trackingToggle").disabled = !enabled;
  $("ledToggle").disabled = !enabled;
  $("flipToggle").disabled = !enabled;
  $("wdrToggle").disabled = !enabled;
  $("osdToggle").disabled = !enabled;
  $("babyAudioToggle").disabled = !enabled;
  $("sirenBtn").disabled = !enabled;
  $("refreshCamBtn").disabled = !enabled;
  $("refreshDiagBtn").disabled = !enabled;
  document.querySelectorAll("#nightModeGroup .seg-btn").forEach((b) => (b.disabled = !enabled));

  if (!cam) {
    $("modelBadge").textContent = "—";
    $("telIp").textContent = "—";
    $("telSsid").textContent = "—";
    $("telRssi").textContent = "—";
    $("telSd").textContent = "—";
    $("servicesContainer").innerHTML = `<div class="empty-state">Sign in to inspect your Qubo camera's live shadow services.</div>`;
    return;
  }

  $("modelBadge").textContent = cam.model || "Qubo";
  $("ptzReadout").textContent = `X: ${cam.ptz.x}, Y: ${cam.ptz.y}`;
  $("ptzXInput").value = cam.ptz.x;
  $("ptzYInput").value = cam.ptz.y;

  $("privacyToggle").checked = Boolean(cam.privacy_mode);
  $("trackingToggle").checked = Boolean(cam.motion_tracking);
  const svcs = cam.services || {};
  $("ledToggle").checked = (svcs.recordingConfig?.LEDState || "enable") === "enable";
  $("flipToggle").checked = String(svcs.videoRotation?.rotation || "0") === "180";
  $("wdrToggle").checked = (svcs.wdrModeState?.state || "enable") === "enable";
  $("osdToggle").checked = (svcs.osdSettings?.state || "enable") === "enable";
  $("babyAudioToggle").checked = (svcs.babyMonitoring?.state || "disable") === "enable";
  const sirenOn =
    svcs.intruderAlarmControl?.intruderAlarm === "enable" || Boolean(cam.siren);
  $("sirenBtn").textContent = sirenOn ? "🚨 Siren: ON" : "🚨 Siren: OFF";
  $("sirenBtn").classList.toggle("active", sirenOn);
  $("sirenBtn").dataset.on = sirenOn ? "1" : "0";

  document.querySelectorAll("#nightModeGroup .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === (cam.night_mode || "auto"));
  });

  $("telIp").textContent = cam.network?.lan_ip || "—";
  $("telSsid").textContent = cam.network?.wifi_ssid || "—";
  $("telRssi").textContent = cam.network?.wifi_rssi != null ? `${cam.network.wifi_rssi} dBm` : "—";
  if (cam.storage?.total_mb) {
    const freeGb = (cam.storage.free_mb / 1024).toFixed(1);
    const totalGb = (cam.storage.total_mb / 1024).toFixed(1);
    $("telSd").textContent = `${freeGb} / ${totalGb} GB free (${cam.storage.sd_status || "ok"})`;
  } else {
    $("telSd").textContent = cam.storage?.sd_status || "—";
  }

  // Render dynamic shadow services (audio/mic/speaker/recording/LED/etc.)
  const svcEl = $("servicesContainer");
  const services = cam.services || {};
  const keys = Object.keys(services).sort();
  if (keys.length === 0) {
    svcEl.innerHTML = `<div class="empty-state">No shadow services reported yet. Click Refresh Shadow.</div>`;
  } else {
    svcEl.innerHTML = keys
      .map((svc) => {
        const attrs = services[svc] || {};
        const rows = Object.entries(attrs)
          .map(
            ([k, v]) =>
              `<div class="service-kv"><span>${escapeHtml(k)}</span><span>${escapeHtml(String(v))}</span></div>`
          )
          .join("");
        return `<div class="service-card"><h4>${escapeHtml(svc)}</h4>${rows || '<span class="small muted">empty</span>'}</div>`;
      })
      .join("");
  }

  loadPresets(cam.device_id);
}

function renderStreamStatus(st) {
  const wasRunning = state.streamStatus.running;
  state.streamStatus = st;

  const dot = $("streamDot");
  dot.className = "brand-dot";
  if (st.state === "streaming") dot.classList.add("live");
  else if (st.state === "starting" || st.state === "reconnecting") dot.classList.add("warn");
  else if (st.state === "error") dot.classList.add("err");

  const label = st.running
    ? `${st.state.toUpperCase()} • ${st.device_name || st.mode} (${st.quality})${st.has_audio ? " • Audio" : ""}`
    : "Idle • Ready";
  $("streamMeta").textContent = st.last_error && st.state !== "streaming" ? `${label} • ${st.last_error}` : label;

  $("stopStreamBtn").disabled = !st.running;
  $("snapshotBtn").disabled = !st.running || !st.has_init;
  $("recordBtn").disabled = !st.running || !st.has_init;

  const mb = (st.total_bytes / (1024 * 1024)).toFixed(2);
  $("telStream").textContent = st.running
    ? `${mb} MB • ${st.total_fragments} frags • ${st.reconnect_count} reconnects • ${st.viewers} viewer(s)`
    : "Stopped";

  if (st.recording) {
    $("recBadge").classList.remove("hidden");
    $("recordBtn").textContent = "⏹ Stop Recording";
    $("recordBtn").classList.add("btn-danger");
    $("recordBtn").classList.remove("btn-secondary");
    const secs = Math.floor(st.recording.duration_seconds || 0);
    const mm = String(Math.floor(secs / 60)).padStart(2, "0");
    const ss = String(secs % 60).padStart(2, "0");
    $("recTimer").textContent = `${mm}:${ss}`;
  } else {
    $("recBadge").classList.add("hidden");
    $("recordBtn").textContent = "⏺ Record MP4";
    $("recordBtn").classList.remove("btn-danger");
    $("recordBtn").classList.add("btn-secondary");
  }

  if (st.running && !wasRunning) {
    connectVideoStream();
  } else if (!st.running && wasRunning) {
    disconnectVideoStream();
    $("videoPlaceholder").classList.remove("hidden");
  }
}

function renderMqttStatus(mqtt) {
  const badge = $("mqttBadge");
  if (mqtt && mqtt.connected) {
    badge.textContent = "MQTT: Connected";
    badge.className = "pill ok";
  } else {
    badge.textContent = "MQTT: Offline";
    badge.className = "pill";
  }
}

function appendEvent(ev) {
  const log = $("eventLog");
  const empty = log.querySelector(".empty-state");
  if (empty) empty.remove();

  const ts = ev.timestamp ? new Date(ev.timestamp * 1000).toLocaleTimeString() : new Date().toLocaleTimeString();
  const title = ev.service ? `[${ev.service}] ${ev.event_name || ""}` : ev.type || "event";
  const body = ev.message || JSON.stringify(ev.parameters || {});

  const item = document.createElement("div");
  item.className = "event-item";
  item.innerHTML = `<div class="ev-head"><span>${escapeHtml(title)}</span><span>${ts}</span></div><div>${escapeHtml(body)}</div>`;
  log.prepend(item);
  while (log.children.length > 80) log.lastChild.remove();
  $("eventCount").textContent = String(log.children.length);
}

async function loadCaptures() {
  try {
    const data = await api("/api/captures");
    const items = data.captures || [];
    $("captureCount").textContent = String(items.length);
    const grid = $("capturesGrid");
    if (items.length === 0) {
      grid.innerHTML = `<div class="empty-state">No snapshots or recordings captured yet.</div>`;
      return;
    }
    grid.innerHTML = items
      .map((c) => {
        const kb = c.size_bytes > 1048576
          ? `${(c.size_bytes / 1048576).toFixed(2)} MB`
          : `${(c.size_bytes / 1024).toFixed(1)} KB`;
        const thumb =
          c.kind === "image"
            ? `<img src="${c.url}" alt="${escapeHtml(c.filename)}" loading="lazy" />`
            : `<div class="video-thumb-badge">▶ MP4</div>`;
        return `
          <div class="capture-item">
            <div class="capture-thumb" data-url="${c.url}" data-kind="${c.kind}" data-name="${escapeHtml(c.filename)}">${thumb}</div>
            <div class="capture-meta">
              <div class="capture-name" title="${escapeHtml(c.filename)}">${escapeHtml(c.filename)}</div>
              <div class="small muted">${kb}</div>
              <div class="capture-actions">
                <a class="btn btn-secondary btn-xs" href="${c.url}" download>Download</a>
                <button class="btn btn-ghost btn-xs del-capture" data-name="${escapeHtml(c.filename)}">Delete</button>
              </div>
            </div>
          </div>`;
      })
      .join("");

    grid.querySelectorAll(".capture-thumb").forEach((el) => {
      el.addEventListener("click", () => openPreview(el.dataset.name, el.dataset.url, el.dataset.kind));
    });
    grid.querySelectorAll(".del-capture").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/captures/${encodeURIComponent(btn.dataset.name)}`, { method: "DELETE" });
        toast("Capture deleted", "ok");
        loadCaptures();
      });
    });
  } catch (err) {
    console.warn("Failed loading captures:", err);
  }
}

function openPreview(name, url, kind) {
  $("previewTitle").textContent = name;
  $("previewDownloadLink").href = url;
  $("previewDownloadLink").download = name;
  const body = $("previewBody");
  body.innerHTML =
    kind === "image"
      ? `<img src="${url}" alt="${escapeHtml(name)}" />`
      : `<video src="${url}" controls autoplay></video>`;
  $("previewModal").classList.remove("hidden");
}

async function loadPresets(deviceId) {
  const list = $("presetsList");
  if (!deviceId) { list.innerHTML = ""; return; }
  try {
    const data = await api(`/api/cameras/${encodeURIComponent(deviceId)}/presets`);
    const presets = data.presets || [];
    list.innerHTML = presets
      .map(
        (p) => `
        <span class="preset-chip">
          <button class="recall" data-x="${p.x}" data-y="${p.y}" title="Move to (${p.x}, ${p.y})">${escapeHtml(p.name)}</button>
          <button class="del" data-name="${escapeHtml(p.name)}" title="Delete preset">×</button>
        </span>`
      )
      .join("");
    list.querySelectorAll(".recall").forEach((btn) => {
      btn.addEventListener("click", () => sendPtz({ x: Number(btn.dataset.x), y: Number(btn.dataset.y) }));
    });
    list.querySelectorAll(".del").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/cameras/${encodeURIComponent(deviceId)}/presets/${encodeURIComponent(btn.dataset.name)}`, {
          method: "DELETE",
        });
        loadPresets(deviceId);
      });
    });
  } catch {}
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/* ==================== Actions ==================== */

async function syncAll() {
  const [auth, devData, stream] = await Promise.all([
    api("/api/auth/status"),
    api("/api/devices"),
    api("/api/stream/status"),
  ]);
  state.auth = auth;
  state.cameras = devData.cameras || [];
  renderAuth();
  renderCameras();
  renderMqttStatus(devData.mqtt);
  renderStreamStatus(stream);
  if (stream.running && !state.wsStream) {
    connectVideoStream();
  }
  await loadCaptures();
}

async function startStream(mode) {
  try {
    if (mode === "live" && !state.auth.authenticated) {
      openAuthModal();
      return;
    }
    const quality = $("qualitySelect").value;
    const payload = { mode, quality };
    if (mode === "live" && state.activeCameraId) {
      payload.device_id = state.activeCameraId;
    }
    const st = await api("/api/stream/start", { method: "POST", body: JSON.stringify(payload) });
    renderStreamStatus(st);
    if (!state.wsStream && state.playerMode === "mse") {
      connectVideoStream();
    }
    toast(mode === "demo" ? "Started synthetic test stream (H.264 + AAC)" : "Starting live Qubo camera stream…", "ok");
  } catch (err) {
    toast(err.message, "err");
  }
}

async function stopStream() {
  try {
    const st = await api("/api/stream/stop", { method: "POST" });
    renderStreamStatus(st);
    toast("Stream stopped");
    loadCaptures();
  } catch (err) {
    toast(err.message, "err");
  }
}

async function sendPtz(payload) {
  const cam = activeCamera();
  if (!cam) {
    toast("Sign in and select a Qubo camera to control position.", "err");
    return;
  }
  try {
    const res = await api(`/api/cameras/${encodeURIComponent(cam.device_id)}/ptz`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    cam.ptz = { x: res.x, y: res.y, raw: `${res.x},${res.y}` };
    $("ptzReadout").textContent = `X: ${res.x}, Y: ${res.y}`;
    $("ptzXInput").value = res.x;
    $("ptzYInput").value = res.y;
  } catch (err) {
    toast(`PTZ failed: ${err.message}`, "err");
  }
}

function openAuthModal() {
  $("authError").classList.add("hidden");
  renderAuth();
  $("authModal").classList.remove("hidden");
}

function closeAuthModal() {
  $("authModal").classList.add("hidden");
}

function connectEventsWs() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws/events`);
  state.wsEvents = ws;
  ws.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "snapshot") {
        renderStreamStatus(msg.stream);
        renderMqttStatus(msg.mqtt);
        (msg.events || []).slice().reverse().forEach(appendEvent);
      } else if (msg.type === "stream_status") {
        renderStreamStatus(msg.data);
      } else {
        appendEvent(msg);
        if (msg.service === "panTiltControl" && msg.parameters?.horizontalVerticalPostion) {
          const [x, y] = String(msg.parameters.horizontalVerticalPostion).split(",").map(Number);
          if (!Number.isNaN(x) && !Number.isNaN(y)) {
            $("ptzReadout").textContent = `X: ${x}, Y: ${y}`;
            $("ptzXInput").value = x;
            $("ptzYInput").value = y;
          }
        }
      }
    } catch {}
  };
  ws.onclose = () => setTimeout(connectEventsWs, 2500);
}

/* ==================== Event Wiring ==================== */

function bindEvents() {
  $("authBtn").addEventListener("click", openAuthModal);
  $("heroSignInBtn").addEventListener("click", openAuthModal);
  $("closeAuthModalBtn").addEventListener("click", closeAuthModal);
  $("closePreviewBtn").addEventListener("click", () => {
    $("previewBody").innerHTML = "";
    $("previewModal").classList.add("hidden");
  });

  $("startLiveBtn").addEventListener("click", () => startStream("live"));
  $("heroStartLiveBtn").addEventListener("click", () => startStream("live"));
  $("startDemoBtn").addEventListener("click", () => startStream("demo"));
  $("heroStartDemoBtn").addEventListener("click", () => startStream("demo"));
  $("stopStreamBtn").addEventListener("click", stopStream);

  $("cameraSelect").addEventListener("change", (e) => {
    state.activeCameraId = e.target.value || null;
    renderActiveCameraDetails();
  });

  $("playerModeSelect").addEventListener("change", (e) => {
    state.playerMode = e.target.value;
    if (state.streamStatus.running) connectVideoStream();
  });

  $("fullscreenBtn").addEventListener("click", () => {
    const wrap = $("videoWrap");
    if (document.fullscreenElement) document.exitFullscreen();
    else wrap.requestFullscreen?.();
  });

  // Audio controls
  $("muteBtn").addEventListener("click", async () => {
    const v = $("liveVideo");
    setupAudioMeter();
    if (state.audioCtx && state.audioCtx.state === "suspended") {
      await state.audioCtx.resume();
    }
    v.muted = !v.muted;
    v.volume = Number($("volumeSlider").value) / 100;
    $("muteBtn").textContent = v.muted ? "🔇 Unmute Audio" : "🔊 Audio Live";
  });

  $("volumeSlider").addEventListener("input", (e) => {
    const val = Number(e.target.value);
    $("liveVideo").volume = val / 100;
    $("volumeLabel").textContent = `${val}%`;
    if (val > 0 && $("liveVideo").muted) {
      setupAudioMeter();
      state.audioCtx?.resume?.();
      $("liveVideo").muted = false;
      $("muteBtn").textContent = "🔊 Audio Live";
    }
  });

  // Snapshot & Recording
  $("snapshotBtn").addEventListener("click", async () => {
    try {
      const cap = await api("/api/capture/snapshot", {
        method: "POST",
        body: JSON.stringify({ label: activeCamera()?.name || "camera" }),
      });
      toast(`Saved snapshot: ${cap.filename}`, "ok");
      loadCaptures();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("recordBtn").addEventListener("click", async () => {
    try {
      if (state.streamStatus.recording) {
        const cap = await api("/api/capture/record/stop", { method: "POST" });
        toast(`Saved recording: ${cap.filename}`, "ok");
        loadCaptures();
      } else {
        await api("/api/capture/record/start", {
          method: "POST",
          body: JSON.stringify({ label: activeCamera()?.name || "camera" }),
        });
        toast("Recording started (video + audio MP4)", "ok");
      }
      renderStreamStatus(await api("/api/stream/status"));
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // PTZ D-pad & direct inputs
  document.querySelectorAll(".dpad-btn[data-dx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const step = Number($("ptzStepSelect").value) || 35;
      sendPtz({ dx: Number(btn.dataset.dx) * step, dy: Number(btn.dataset.dy) * step });
    });
  });
  $("ptzCenterBtn").addEventListener("click", () => sendPtz({ x: 0, y: 0 }));
  $("ptzGoBtn").addEventListener("click", () => {
    sendPtz({ x: Number($("ptzXInput").value) || 0, y: Number($("ptzYInput").value) || 0 });
  });

  document.addEventListener("keydown", (e) => {
    if (!$("ptzKeyboardToggle").checked) return;
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
    const step = Number($("ptzStepSelect").value) || 35;
    if (e.key === "ArrowUp") { e.preventDefault(); sendPtz({ dx: 0, dy: step }); }
    else if (e.key === "ArrowDown") { e.preventDefault(); sendPtz({ dx: 0, dy: -step }); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); sendPtz({ dx: -step, dy: 0 }); }
    else if (e.key === "ArrowRight") { e.preventDefault(); sendPtz({ dx: step, dy: 0 }); }
  });

  $("savePresetBtn").addEventListener("click", async () => {
    const cam = activeCamera();
    const name = $("presetNameInput").value.trim();
    if (!cam || !name) return;
    await api(`/api/cameras/${encodeURIComponent(cam.device_id)}/presets`, {
      method: "POST",
      body: JSON.stringify({ name, x: Number($("ptzXInput").value) || 0, y: Number($("ptzYInput").value) || 0 }),
    });
    $("presetNameInput").value = "";
    loadPresets(cam.device_id);
    toast(`Saved preset "${name}"`, "ok");
  });

  // Camera Vision & Siren Controls
  $("privacyToggle").addEventListener("change", async (e) => {
    const cam = activeCamera();
    if (!cam) return;
    try {
      await api(`/api/cameras/${encodeURIComponent(cam.device_id)}/privacy`, {
        method: "POST",
        body: JSON.stringify({ enabled: e.target.checked }),
      });
      toast(`Privacy mode ${e.target.checked ? "ON" : "OFF"}`, "ok");
    } catch (err) {
      e.target.checked = !e.target.checked;
      toast(err.message, "err");
    }
  });

  $("trackingToggle").addEventListener("change", async (e) => {
    const cam = activeCamera();
    if (!cam) return;
    try {
      await api(`/api/cameras/${encodeURIComponent(cam.device_id)}/motion-tracking`, {
        method: "POST",
        body: JSON.stringify({ enabled: e.target.checked }),
      });
      toast(`Motion tracking ${e.target.checked ? "ON" : "OFF"}`, "ok");
    } catch (err) {
      e.target.checked = !e.target.checked;
      toast(err.message, "err");
    }
  });

  const bindAttrToggle = (id, service, attribute, onVal, offVal, label) => {
    $(id).addEventListener("change", async (e) => {
      const cam = activeCamera();
      if (!cam) return;
      try {
        await api(`/api/cameras/${encodeURIComponent(cam.device_id)}/attribute`, {
          method: "POST",
          body: JSON.stringify({ service, attribute, value: e.target.checked ? onVal : offVal }),
        });
        toast(`${label}: ${e.target.checked ? onVal : offVal}`, "ok");
      } catch (err) {
        e.target.checked = !e.target.checked;
        toast(err.message, "err");
      }
    });
  };
  bindAttrToggle("ledToggle", "recordingConfig", "LEDState", "enable", "disable", "Status LED");
  bindAttrToggle("flipToggle", "videoRotation", "rotation", "180", "0", "Video Rotation");
  bindAttrToggle("wdrToggle", "wdrModeState", "state", "enable", "disable", "WDR");
  bindAttrToggle("osdToggle", "osdSettings", "state", "enable", "disable", "OSD Watermark");
  bindAttrToggle("babyAudioToggle", "babyMonitoring", "state", "enable", "disable", "Audio / Cry Alert");

  document.querySelectorAll("#nightModeGroup .seg-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const cam = activeCamera();
      if (!cam) return;
      try {
        await api(`/api/cameras/${encodeURIComponent(cam.device_id)}/night-mode`, {
          method: "POST",
          body: JSON.stringify({ mode: btn.dataset.mode }),
        });
        cam.night_mode = btn.dataset.mode;
        renderActiveCameraDetails();
        toast(`Night vision set to ${btn.dataset.mode}`, "ok");
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });

  $("sirenBtn").addEventListener("click", async () => {
    const cam = activeCamera();
    if (!cam) return;
    const next = $("sirenBtn").dataset.on !== "1";
    try {
      await api(`/api/cameras/${encodeURIComponent(cam.device_id)}/siren`, {
        method: "POST",
        body: JSON.stringify({ enabled: next }),
      });
      cam.siren = next;
      renderActiveCameraDetails();
      toast(`Siren ${next ? "ACTIVATED" : "OFF"}`, next ? "err" : "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("refreshCamBtn").addEventListener("click", async () => {
    const cam = activeCamera();
    if (!cam) return;
    try {
      const updated = await api(`/api/cameras/${encodeURIComponent(cam.device_id)}/refresh`, { method: "POST" });
      Object.assign(cam, updated);
      renderActiveCameraDetails();
      toast("Camera state synced", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("refreshDiagBtn").addEventListener("click", async () => {
    const cam = activeCamera();
    if (!cam) return;
    try {
      const diag = await api(`/api/cameras/${encodeURIComponent(cam.device_id)}/diagnostics`);
      if (diag.camera) Object.assign(cam, diag.camera);
      $("telRtsp").textContent = diag.rtsp_info?.is_supported
        ? diag.rtsp_info.stream_url || "Supported"
        : "Not exposed (Cloud RTSPS)";
      renderActiveCameraDetails();
      toast("Diagnostics refreshed", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("customAttrForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const cam = activeCamera();
    if (!cam) { toast("Select a signed-in camera first", "err"); return; }
    try {
      await api(`/api/cameras/${encodeURIComponent(cam.device_id)}/attribute`, {
        method: "POST",
        body: JSON.stringify({
          service: $("attrService").value.trim(),
          attribute: $("attrKey").value.trim(),
          value: $("attrValue").value.trim(),
        }),
      });
      toast("Shadow attribute updated", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Dock tabs
  document.querySelectorAll(".dock-tabs .tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".dock-tabs .tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".dock-card .tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`tab-${btn.dataset.tab}`).classList.add("active");
    });
  });

  // Auth modal tabs & forms
  document.querySelectorAll("[data-auth-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-auth-tab]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const isEmail = btn.dataset.authTab === "email";
      $("emailLoginForm").classList.toggle("hidden", !isEmail);
      $("phoneRequestForm").classList.toggle("hidden", isEmail);
      $("phoneVerifyForm").classList.add("hidden");
    });
  });

  $("emailLoginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("authError").classList.add("hidden");
    try {
      await api("/api/auth/login/email", {
        method: "POST",
        body: JSON.stringify({
          email: $("loginEmail").value,
          password: $("loginPassword").value,
        }),
      });
      $("loginPassword").value = "";
      closeAuthModal();
      await syncAll();
      toast("Signed in to Qubo Cloud!", "ok");
    } catch (err) {
      $("authError").textContent = err.message;
      $("authError").classList.remove("hidden");
    }
  });

  $("phoneRequestForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("authError").classList.add("hidden");
    try {
      await api("/api/auth/login/phone/request", {
        method: "POST",
        body: JSON.stringify({
          isd_code: $("loginIsd").value,
          phone: $("loginPhone").value,
        }),
      });
      $("phoneVerifyForm").classList.remove("hidden");
      toast("SMS OTP sent!", "ok");
    } catch (err) {
      $("authError").textContent = err.message;
      $("authError").classList.remove("hidden");
    }
  });

  $("phoneVerifyForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("authError").classList.add("hidden");
    try {
      const pickerVisible = !$("profilePicker").classList.contains("hidden");
      const payload = {
        otp: $("loginOtp").value,
        phone: $("loginPhone").value,
        isd_code: $("loginIsd").value,
      };
      if (pickerVisible) payload.profile_index = Number($("profileSelect").value);

      const res = await api("/api/auth/login/phone/verify", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (res.needs_profile_selection) {
        $("profileSelect").innerHTML = res.profiles
          .map((p) => `<option value="${p.index}">${escapeHtml(p.name)} (${escapeHtml(p.email || p.uuid)})</option>`)
          .join("");
        $("profilePicker").classList.remove("hidden");
        toast("Select a Qubo profile and click Verify again");
        return;
      }
      closeAuthModal();
      await syncAll();
      toast("Signed in via Phone OTP!", "ok");
    } catch (err) {
      $("authError").textContent = err.message;
      $("authError").classList.remove("hidden");
    }
  });

  const reloadHandler = async () => {
    $("authError").classList.add("hidden");
    try {
      await api("/api/auth/reload", { method: "POST" });
      closeAuthModal();
      await syncAll();
      toast("Reloaded ~/.qubopy_session.json", "ok");
    } catch (err) {
      $("authError").textContent = err.message;
      $("authError").classList.remove("hidden");
    }
  };
  $("reloadSessionBtn").addEventListener("click", reloadHandler);
  $("reloadCliBtn").addEventListener("click", reloadHandler);

  $("logoutBtn").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST" });
    closeAuthModal();
    await syncAll();
    toast("Signed out");
  });
}

// Periodic status refresh for recording timer & byte counters
setInterval(async () => {
  if (!state.streamStatus.running) return;
  try {
    renderStreamStatus(await api("/api/stream/status"));
  } catch {}
}, 1500);

bindEvents();
connectEventsWs();
syncAll().catch((err) => toast(`Init error: ${err.message}`, "err"));
