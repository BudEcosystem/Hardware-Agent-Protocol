(() => {
  "use strict";

  const PRESETS = {
    pickup: {
      monitor: "Alert me when someone picks up the bag from the sofa while the door stays closed.",
      action: "Show the estimated pickup and the two supporting frames for review.",
    },
    son: {
      monitor: "When my little son is in the room",
      action: "Verify visually that it is really him, capture a clear snapshot, and send me a WhatsApp alert immediately.",
    },
    moved: {
      monitor: "When anything in the room is moved or rearranged",
      action: "Compare the before and after snapshots, identify exactly what item was moved, and send me a WhatsApp alert.",
    },
    night: {
      monitor: "When it gets dark at night in the room",
      action: "Turn on camera night vision automatically using the zero-LLM BHMS Program (and return to auto in daylight).",
    },
    anomaly: {
      monitor: "When there is an unusual anomaly, stranger, or unexpected object in the room",
      action: "Take control of the camera PTZ, pan gently to inspect the room, restore original position, and send me a text on WhatsApp if there is something specific I should know.",
    },
    package: {
      monitor: "When someone leaves a cardboard box, parcel, or backpack in the room",
      action: "Capture a fresh frame to confirm the item, check if anyone is still nearby, and notify me on WhatsApp.",
    },
  };

  const RULE_BADGES = {
    open_vocab_detect: { label: "Object detection", cls: "badge-cyan" },
    object_moved: { label: "Object Movement", cls: "badge-amber" },
    luminance_automation: { label: "Zero-LLM BHMS Program", cls: "badge-emerald" },
    anomaly_watch: { label: "Anomaly Escalation", cls: "badge-red" },
    conditional_pickup: { label: "Conditional Pickup", cls: "badge-cyan" },
  };

  const state = {
    status: null,
    rules: [],
    lastRulesJson: "",
    testingRuleIds: new Set(),
    alerts: [],
    activity: [],
    ws: null,
    overlay: true,
    busy: false,
  };

  const $ = (id) => document.getElementById(id);

  function fmtTime(ts) {
    if (!ts) return "--:--:--";
    const d = new Date(ts * 1000);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function inlineMd(escaped) {
    return escaped
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
  }

  function renderMarkdown(raw) {
    const lines = escapeHtml(raw).split(/\r?\n/);
    const out = [];
    let inList = false;
    let tableRows = [];

    const flushList = () => {
      if (inList) { out.push("</ul>"); inList = false; }
    };
    const flushTable = () => {
      if (!tableRows.length) return;
      const rows = tableRows.filter((r) => !/^\|?[\s:-]+(\|[\s:-]+)*\|?$/.test(r));
      if (rows.length) {
        out.push("<table>");
        rows.forEach((row, idx) => {
          const cells = row.replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => inlineMd(c.trim()));
          const tag = idx === 0 ? "th" : "td";
          out.push(`<tr>${cells.map((c) => `<${tag}>${c}</${tag}>`).join("")}</tr>`);
        });
        out.push("</table>");
      }
      tableRows = [];
    };

    for (const line of lines) {
      const trimmed = line.trim();
      if (/^\|.+\|$/.test(trimmed)) {
        flushList();
        tableRows.push(trimmed);
        continue;
      }
      flushTable();
      if (!trimmed) {
        flushList();
        continue;
      }
      if (/^-{3,}$/.test(trimmed)) {
        flushList();
        out.push("<hr />");
      } else if (trimmed.startsWith("### ")) {
        flushList();
        out.push(`<h4>${inlineMd(trimmed.slice(4))}</h4>`);
      } else if (trimmed.startsWith("## ") || trimmed.startsWith("# ")) {
        flushList();
        out.push(`<h3>${inlineMd(trimmed.replace(/^#+\s+/, ""))}</h3>`);
      } else if (trimmed.startsWith("&gt; ")) {
        flushList();
        out.push(`<blockquote>${inlineMd(trimmed.slice(5))}</blockquote>`);
      } else if (/^[-*•]\s+/.test(trimmed)) {
        if (!inList) { out.push("<ul>"); inList = true; }
        out.push(`<li>${inlineMd(trimmed.replace(/^[-*•]\s+/, ""))}</li>`);
      } else {
        flushList();
        out.push(`<p>${inlineMd(trimmed)}</p>`);
      }
    }
    flushList();
    flushTable();
    return `<div class="md-body">${out.join("")}</div>`;
  }

  function syncTopbarHeight() {
    const tb = document.querySelector(".topbar");
    if (tb) {
      document.documentElement.style.setProperty("--topbar-h", `${tb.offsetHeight}px`);
    }
  }

  function toast(msg, kind = "ok") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    $("toast-container").appendChild(el);
    setTimeout(() => el.remove(), 4500);
  }

  async function api(path, opts = {}) {
    const resp = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const text = await resp.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { raw: text }; }
    if (!resp.ok) {
      throw new Error(data.detail || data.message || `HTTP ${resp.status}`);
    }
    return data;
  }

  let preparingPickup = false;
  let survey = null;
  let searching = false;

  function selectedView(monitor) {
    if (searching) throw new Error("Wait for the camera search to finish.");
    if (!survey) return {};
    if (!survey.view || monitor !== survey.monitor) {
      throw new Error("Find a view for this pickup request or discard the previous search.");
    }
    return {expected_view_id: survey.view};
  }

  function resetSurvey() {
    survey = null;
    $("survey-clear").hidden = true;
    $("survey-result").textContent = "";
  }

  async function searchViews() {
    const monitor = $("monitor-input").value.trim();
    const result = $("survey-result");
    const input = $("survey-positions");
    if (!monitor) {
      result.textContent = "Enter a pickup condition under Monitor first.";
      return;
    }
    const positions = [];
    for (const row of input.value.split(/\r?\n/)) {
      if (!row.trim()) continue;
      if (!/^\s*-?\d+\s*,\s*-?\d+\s*$/.test(row)) {
        result.textContent = "Enter two whole numbers separated by a comma on each line.";
        return;
      }
      positions.push(row.split(",").map(Number));
    }
    searching = true;
    survey = {monitor, view: null};
    $("survey-start").disabled = $("survey-clear").disabled = input.disabled = true;
    $("survey-clear").hidden = false;
    result.textContent = "Checking the camera and searching for the object, support and door…";
    try {
      const response = await api("/api/vision/survey", {
        method: "POST", body: JSON.stringify({monitor, positions}),
      });
      const checks = response.views.map(v => `(${v.position.join(", ")}) ${v.result.replaceAll("_", " ")}`);
      if (response.selected) {
        survey.view = response.finalViewId;
        const needsLabels = state.status?.gpuVision?.readiness?.backend !== "fast_cv";
        $("pickup-setup").open = needsLabels;
        result.textContent = checks.join(" · ") + ". Review the feed. Keep this view and "
          + (needsLabels ? "label both door states before deploying." : "deploy when ready.");
      } else {
        result.textContent = checks.join(" · ") + ". No suitable view found. Camera at ("
          + response.finalPosition.join(", ") + ").";
      }
    } catch (error) {
      result.textContent = error.message + " Check camera position before retrying.";
    } finally {
      searching = false;
      $("survey-start").disabled = $("survey-clear").disabled = input.disabled = false;
    }
  }

  function renderPickup(ready) {
    const panel = $("pickup-setup");
    panel.hidden = !ready || ready.backend === "fast_cv";
    if (panel.hidden) return;
    const labels = ready.references;
    const profile = ready.pickupProfile;
    const timings = (ready.profileTrials || []).map(trial => {
      const ms = trial.pickupMs ?? trial.detectionMs ?? trial.referenceMs;
      const stage = trial.pickupMs != null ? "pickup" : trial.detectionMs != null ? "detection" : "label";
      const pair = trial.twoFrameEstimateMs == null ? ""
        : ` · two-frame estimate ${Math.round(trial.twoFrameEstimateMs)} ms`
          + (trial.twoFrameOverBudget ? " (short pickups may expire)" : "");
      const refresh = trial.refreshAfterMs == null ? "" : ` · resting check after ${trial.refreshAfterMs} ms`;
      return `${trial.name} ${stage} ${Math.round(ms)} ms${trial.fits ? "" : " (over budget)"}` + pair + refresh;
    });
    const settings = profile
      ? `${profile.name} · label ${profile.referenceMaxSide} px · detection ${profile.detectionMaxSide} px · mask ${profile.maskSide} px`
      : "No active pickup profile";
    $("pickup-profile").textContent = [
      (ready.device || "unloaded").toUpperCase() + (ready.cpuAttention === "sdpa" ? " (SDPA)" : ""),
      ...Object.keys(ready.activeModels || {}), settings, ...timings,
      `${ready.streamDrops || 0} frames dropped by camera queue`,
      `${ready.framesCoalesced || 0} frames skipped before inference`,
      `${ready.quietRefreshes || 0} unchanged pickup checks skipped`,
      ...(ready.device === "cpu" ? [`${ready.yieldedRefreshes || 0} resting checks yielded to motion`] : []),
    ].join(" · ");
    $("pickup-status").textContent = ready.setupError || (!ready.segmentationLoaded ? "Models needed"
      : !ready.cameraFresh ? "Waiting for a stationary view"
      : !ready.pickupConfigured ? "Label " + ["closed", "open"].filter(x => !labels.includes(x)).join(" and ")
      : "Both labels saved · last estimate " + ready.lastDoorState);
    const references = ready.expiredReferences || 0;
    const evaluations = ready.expiredEvaluations || 0;
    const total = references + evaluations;
    const gaps = ready.observationGaps || 0;
    $("pickup-expiry-count").textContent = (total ? ` · ${total} expired since startup` : "")
      + (gaps ? ` · ${gaps} coverage gap${gaps === 1 ? "" : "s"}` : "");
    const detail = $("pickup-expiry-detail");
    const expiry = total
      ? `The 3-second limit was reached during ${references} label attempt${references === 1 ? "" : "s"} `
        + `and ${evaluations} frame evaluation${evaluations === 1 ? "" : "s"}. `
        + (evaluations ? "The watcher may have missed activity. " : "")
        + "If the count keeps rising, check compute load."
      : "";
    const causes = {
      watcher_restarted: "The watcher restarted.",
      stream_drops: "A frame was missed in the camera stream.",
      door_calibration_cleared: "The door labels were cleared.",
      door_calibration_changed: "A door label changed.",
      camera_view_changed: "The camera moved. Set up the pickup view again.",
    };
    const lastGap = causes[ready.lastGapReason] || "Video was interrupted.";
    const nextStep = ready.observationInterrupted ? "Waiting for fresh video."
      : ready.segmentationLoaded && !ready.pickupConfigured ? "Pickup rules are waiting for both labels." : "";
    const interruption = gaps ? [lastGap, nextStep, "Activity during the gap may have been missed."]
      .filter(Boolean).join(" ") : "";
    const warning = [interruption, expiry].filter(Boolean).join(" ");
    if (detail.textContent !== warning) detail.textContent = warning;
    panel.querySelectorAll("[data-label]").forEach(btn => {
      const job = btn.dataset.label;
      if (job === "detect") {
        btn.hidden = !Object.values(ready.pendingRules).includes("detector");
        btn.disabled = preparingPickup;
        return;
      }
      btn.disabled = preparingPickup || (job === "prepare" ? ready.segmentationLoaded
        : job === "clear" ? !labels.length : !ready.segmentationLoaded || !ready.cameraFresh);
    });
  }

  // ---- Render Telemetry & Camera Status ----
  function renderStatus(st) {
    if (!st) return;
    state.status = st;
    const cam = st.camera || {};
    const gpu = st.gpuVision || {};
    $("pickup-sim").hidden = st.mode !== "sim";
    renderPickup(gpu.readiness);
    const ag = st.agent || {};

    $("conn-dot").classList.toggle("offline", !cam.online);
    const modeTxt = st.mode === "live" ? `LIVE · ${cam.name || "Cam360"}` : `SIM · ${cam.name || "Room Sim"}`;
    $("pill-mode").textContent = modeTxt;
    $("stat-gpu").textContent = `${Number(gpu.inferenceMs || 0).toFixed(0)} ms`;
    $("stat-vram").textContent = `${Number(gpu.vramMb || 0).toFixed(0)} MiB`;
    $("stat-frames").textContent = String(gpu.framesProcessed || 0);
    $("stat-llm").textContent = String(ag.llmCallsTotal || 0);
    $("stat-luma").textContent = cam.ambientLuma != null ? Number(cam.ambientLuma).toFixed(0) : "--";
    $("stat-wifi").textContent = cam.wifiRssiDbm != null ? `${Number(cam.wifiRssiDbm).toFixed(0)} dBm` : "--";

    $("compiler-badge").textContent = ag.hasApiKey ? `${ag.model || "claude-sonnet-5-5"}` : "Local NL Fallback";
    const msel = $("model-select");
    if (msel && ag.model && msel.value !== ag.model) {
      if (![...msel.options].some((o) => o.value === ag.model)) {
        const opt = document.createElement("option");
        opt.value = ag.model;
        opt.textContent = ag.model;
        msel.appendChild(opt);
      }
      msel.value = ag.model;
    }
    $("gpu-model-name").textContent = `${gpu.model || "grounding-dino-tiny"} (${gpu.device || "cuda"})`;
    $("prog-runs-label").textContent = String(gpu.autonomousProgramRuns || 0);
    $("wa-channel-label").textContent = ag.whatsappChannel || "local_whatsapp_outbox";

    const ageS = cam.frameAgeSeconds;
    const isStale = cam.streamActive && ageS != null && ageS > 6.0;
    const hudBadge = $("hud-stream-badge");
    if (!cam.streamActive) {
      hudBadge.textContent = "○ IDLE";
      hudBadge.style.color = "var(--muted)";
    } else if (isStale) {
      hudBadge.textContent = `⚠ STALE (${ageS.toFixed(0)}s) · RECONNECTING`;
      hudBadge.style.color = "var(--amber)";
    } else {
      hudBadge.textContent = ageS != null ? `● LIVE · ${ageS.toFixed(1)}s` : "● LIVE";
      hudBadge.style.color = "var(--emerald)";
    }
    $("cam-meta").textContent = `${cam.frameWidth || 0}×${cam.frameHeight || 0} · ${isStale ? "reconnecting…" : (cam.streamActive ? "streaming" : "idle")}${cam.reconnects ? ` · reconn ${cam.reconnects}` : ""}`;
    $("hud-fps").textContent = `${Number(cam.streamFps || 0).toFixed(1)} FPS`;
    $("hud-ptz").textContent = `PTZ ${Number(cam.panDeg || 0).toFixed(0)}°, ${Number(cam.tiltDeg || 0).toFixed(0)}°`;

    // Live detections bar
    const dets = gpu.latestDetections || [];
    const bar = $("live-detections-bar");
    if (dets.length > 0) {
      bar.innerHTML = dets
        .slice(0, 6)
        .map((d) => `<span class="prompt-tag">${escapeHtml(d.label)} ${(d.score * 100).toFixed(0)}%</span>`)
        .join("");
    } else {
      bar.innerHTML = `<span class="muted">Local watcher · ${gpu.framesProcessed || 0} frames · change ${Number(gpu.latestChangedPct || 0).toFixed(1)}%</span>`;
    }

    // Hardware toggle states
    document.querySelectorAll("#nv-group .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.nv === cam.nightVisionMode);
    });
    $("btn-led").classList.toggle("on", !!cam.ledEnabled);
    $("btn-wdr").classList.toggle("on", !!cam.wdrEnabled);
    $("btn-track").classList.toggle("on", !!cam.motionTracking);
    $("btn-baby").classList.toggle("on", !!cam.babyAudioAlert);

    if (Array.isArray(gpu.activeRules)) {
      const nextJson = JSON.stringify([gpu.activeRules, gpu.readiness?.pendingRules]);
      if (nextJson !== state.lastRulesJson) {
        state.rules = gpu.activeRules;
        state.lastRulesJson = nextJson;
        renderRules();
      }
    }
  }

  // ---- Render Active Rules Deck ----
  function renderRules() {
    const list = $("rules-list");
    $("rules-count").textContent = String(state.rules.length);
    if (!state.rules.length) {
      list.innerHTML = `<div class="empty-state">No rules deployed yet. Type what you want to monitor above or pick a starter template!</div>`;
      return;
    }

    list.innerHTML = state.rules
      .map((r) => {
        const waiting = state.status?.gpuVision?.readiness?.pendingRules?.[r.ruleId];
        const meta = RULE_BADGES[r.ruleType] || { label: r.ruleType, cls: "badge-cyan" };
        const promptsHtml = (r.prompts || [])
          .map((p) => `<span class="prompt-tag">${escapeHtml(p)}</span>`)
          .join("");
        const extraMeta =
          r.ruleType === "object_moved"
            ? `<span class="prompt-tag">Δ ≥ ${r.minChangePct}%</span>`
            : r.ruleType === "luminance_automation"
            ? `<span class="prompt-tag">dark ≤ ${r.darkThreshold} · bright ≥ ${r.brightThreshold}</span>`
            : "";

        return `
          <div class="rule-item ${r.enabled ? "" : "paused"}" data-rule-id="${escapeHtml(r.ruleId)}">
            <div class="rule-top">
              <div class="rule-title-wrap">
                <span class="badge ${meta.cls}">${escapeHtml(meta.label)}</span>
                <span class="rule-id">${escapeHtml(r.ruleId)}</span>
                <span class="badge badge-violet">Hits: ${r.triggerCount || 0}</span>
              </div>
              <div class="rule-actions">
                <button type="button" class="btn btn-sm btn-ghost btn-rule-test" data-id="${escapeHtml(r.ruleId)}" ${state.testingRuleIds.has(r.ruleId) ? "disabled" : ""} title="Trigger this rule right now on the live frame">
                  ${state.testingRuleIds.has(r.ruleId) ? "⏳ Running…" : "⚡ Test"}
                </button>
                <button type="button" class="btn btn-sm ${r.enabled ? "btn-toggle on" : "btn-ghost"} btn-rule-toggle" data-id="${escapeHtml(r.ruleId)}" data-next="${!r.enabled}">
                  ${!r.enabled ? "Paused" : waiting ? "Needs " + escapeHtml(waiting) : "Active"}
                </button>
                <button type="button" class="btn btn-sm btn-danger btn-rule-del" data-id="${escapeHtml(r.ruleId)}" title="Delete rule">
                  ✕
                </button>
              </div>
            </div>
            <div class="rule-body">
              <div class="rule-box">
                <div class="rule-box-label">When camera monitors</div>
                <div class="rule-box-text">${escapeHtml(r.description)}</div>
                <div class="rule-prompts">${promptsHtml}${extraMeta}</div>
              </div>
              <div class="rule-box">
                <div class="rule-box-label">Agent does (${escapeHtml(r.actionMode)})</div>
                <div class="rule-box-text">${escapeHtml(r.agentAction || "Verify visually and notify on WhatsApp if genuine.")}</div>
              </div>
            </div>
          </div>`;
      })
      .join("");

    list.querySelectorAll(".btn-rule-toggle").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.id;
        const enabled = btn.dataset.next === "true";
        try {
          await api(`/api/rules/${encodeURIComponent(id)}/toggle`, {
            method: "POST",
            body: JSON.stringify({ enabled }),
          });
          toast(`Rule "${id}" ${enabled ? "enabled" : "paused"}`);
          await refreshInitial();
        } catch (err) {
          toast(`Toggle failed: ${err.message}`, "err");
        }
      });
    });

    list.querySelectorAll(".btn-rule-del").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.id;
        try {
          await api(`/api/rules/${encodeURIComponent(id)}`, { method: "DELETE" });
          toast(`Deleted rule "${id}"`);
          await refreshInitial();
        } catch (err) {
          toast(`Delete failed: ${err.message}`, "err");
        }
      });
    });

    list.querySelectorAll(".btn-rule-test").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.id;
        state.testingRuleIds.add(id);
        renderRules();
        toast(`Testing rule "${id}" on live camera frame…`);
        try {
          await api(`/api/rules/${encodeURIComponent(id)}/test`, {
            method: "POST",
            body: JSON.stringify({ run_agent: true }),
          });
          toast(`Rule "${id}" test completed!`);
          await refreshAlertsAndActivity();
        } catch (err) {
          toast(`Rule test failed: ${err.message}`, "err");
        } finally {
          state.testingRuleIds.delete(id);
          state.lastRulesJson = "";
          renderRules();
        }
      });
    });
  }

  // ---- Render Activity & WhatsApp Feeds ----
  function renderActivity() {
    const feed = $("activity-feed");
    if (!state.activity.length) {
      feed.innerHTML = `<div class="empty-state">Waiting for activity, vision triggers, or agent runs…</div>`;
      return;
    }
    feed.innerHTML = state.activity
      .slice(0, 80)
      .map((ev) => {
        const d = ev.data || {};
        const t = fmtTime(ev.timestamp);
        if (ev.type === "trigger_fired") {
          const img = d.snapshotUrl
            ? `<img class="event-thumb" src="${escapeHtml(d.snapshotUrl)}" data-title="${escapeHtml(d.summary || d.ruleId)}" alt="Trigger snapshot" />`
            : "";
          return `
            <div class="event-card ev-trigger">
              <div class="event-head">
                <span class="badge badge-amber">TRIGGER · ${escapeHtml(d.ruleId)}</span>
                <span class="event-time">${t}</span>
              </div>
              <div class="event-text">${escapeHtml(d.summary)}</div>
              ${d.agentAction ? `<div class="muted">Action: ${escapeHtml(d.agentAction)}</div>` : ""}
              ${img}
            </div>`;
        }
        if (ev.type === "agent_tool_call") {
          return `
            <div class="event-card ev-tool">
              <div class="event-head">
                <span>🔧 ${escapeHtml(d.tool)} ${escapeHtml(d.deviceId || "")} ${escapeHtml(d.action || "")}</span>
                <span class="event-time">${t}</span>
              </div>
              <div class="muted">${escapeHtml(d.summary || "")}</div>
            </div>`;
        }
        if (ev.type === "agent_start") {
          return `
            <div class="event-card ev-agent">
              <div class="event-head">
                <span class="badge badge-violet">AGENT WAKE · ${escapeHtml(d.source || "user")}</span>
                <span class="event-time">${t}</span>
              </div>
              <div class="event-text">${escapeHtml(d.label || "Running…")}</div>
            </div>`;
        }
        if (ev.type === "agent_done") {
          return `
            <div class="event-card ev-agent">
              <div class="event-head">
                <span class="badge badge-emerald">AGENT DONE · ${d.turns || 0} turns · ${d.durationS || 0}s</span>
                <span class="event-time">${t}</span>
              </div>
              ${renderMarkdown(d.finalText || "Completed.")}
            </div>`;
        }
        if (ev.type === "alert_dispatched") {
          const img = d.snapshotUrl
            ? `<img class="event-thumb" src="${escapeHtml(d.snapshotUrl)}" data-title="WhatsApp Alert ${escapeHtml(d.alertId)}" alt="Alert snapshot" />`
            : "";
          return `
            <div class="event-card ev-alert">
              <div class="event-head">
                <span class="badge badge-emerald">WHATSAPP · ${escapeHtml(d.ruleId)}</span>
                <span class="event-time">${t}</span>
              </div>
              ${renderMarkdown(d.message)}
              ${img}
            </div>`;
        }
        return `
          <div class="event-card">
            <div class="event-head">
              <span class="badge badge-cyan">${escapeHtml(ev.type)}</span>
              <span class="event-time">${t}</span>
            </div>
            <div class="event-text">${escapeHtml(d.message || JSON.stringify(d))}</div>
          </div>`;
      })
      .join("");

    feed.querySelectorAll(".event-thumb").forEach((img) => {
      img.addEventListener("click", () => openLightbox(img.src, img.dataset.title || "Snapshot"));
    });
  }

  function renderAlerts() {
    const feed = $("alerts-feed");
    $("alerts-badge").textContent = String(state.alerts.length);
    if (!state.alerts.length) {
      feed.innerHTML = `<div class="empty-state">No WhatsApp alerts dispatched yet.</div>`;
      return;
    }
    feed.innerHTML = state.alerts
      .map((a) => {
        const sevCls = a.severity === "critical" ? "badge-red" : a.severity === "warning" ? "badge-amber" : "badge-emerald";
        const img = a.snapshotUrl
          ? `<img class="event-thumb" src="${escapeHtml(a.snapshotUrl)}" data-title="${escapeHtml(a.alertId)}" alt="Alert snapshot" />`
          : "";
        return `
          <div class="event-card ev-alert">
            <div class="event-head">
              <span class="badge ${sevCls}">${escapeHtml((a.severity || "info").toUpperCase())} · ${escapeHtml(a.ruleId)}</span>
              <span class="event-time">${fmtTime(a.timestamp)}</span>
            </div>
            ${renderMarkdown(a.message)}
            <div class="muted">via ${escapeHtml(a.channel)} (${escapeHtml(a.status)})</div>
            ${img}
          </div>`;
      })
      .join("");

    feed.querySelectorAll(".event-thumb").forEach((img) => {
      img.addEventListener("click", () => openLightbox(img.src, img.dataset.title || "Alert Snapshot"));
    });
  }

  // ---- BHMS Protocol & Agent Manual Inspector ----
  async function loadBhmsInspector() {
    try {
      const [devs, man] = await Promise.all([
        api("/api/bhms/devices"),
        api(`/api/bhms/manual?device_id=${encodeURIComponent($("manual-device-select").value)}`),
      ]);
      $("bhms-summary").innerHTML = `
        <div><strong>Protocol:</strong> <code>BHMS ${escapeHtml(devs.protocolVersion)}</code> · <strong>Devices:</strong> ${(devs.devices || []).map((d) => `<code>${escapeHtml(d.deviceId)}</code>`).join(", ")}</div>
        <div><strong>Registered BHMS Programs:</strong> ${(devs.programs || []).map((p) => `<code>${escapeHtml(p.name)}</code>`).join(", ") || "none"} · <strong>Active Leases:</strong> ${(devs.leases?.leases || []).length}</div>
      `;
      const secs = man.manual?.sections || [];
      $("bhms-manual-content").textContent = secs
        .map((s) => `=== ${s.id.toUpperCase()} (${s.source || "authored"}) ===\n${s.content}`)
        .join("\n\n");
    } catch (err) {
      $("bhms-manual-content").textContent = `Error loading BHMS metadata: ${err.message}`;
    }
  }

  // ---- Lightbox ----
  function openLightbox(src, title) {
    $("lightbox-img").src = src;
    $("lightbox-title").textContent = title;
    $("lightbox-modal").classList.remove("hidden");
  }
  function closeLightbox() {
    $("lightbox-modal").classList.add("hidden");
    $("lightbox-img").src = "";
  }

  // ---- WebSocket Live Event Bus ----
  function connectWs() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws/live`);
    state.ws = ws;
    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === "status") {
          renderStatus(msg.data);
        } else if (msg.type === "rules_changed") {
          state.rules = msg.data?.rules || [];
          state.lastRulesJson = JSON.stringify(state.rules);
          renderRules();
        } else {
          state.activity.unshift(msg);
          if (state.activity.length > 100) state.activity.length = 100;
          renderActivity();
          if (msg.type === "alert_dispatched") {
            state.alerts.unshift(msg.data);
            renderAlerts();
            toast(`WhatsApp alert dispatched (${msg.data?.ruleId})`);
          }
        }
      } catch { /* ignore malformed frame */ }
    };
    ws.onclose = () => {
      $("conn-dot").classList.add("offline");
      setTimeout(connectWs, 2500);
    };
  }

  async function refreshAlertsAndActivity() {
    const [al, ac] = await Promise.all([api("/api/alerts"), api("/api/activity")]);
    state.alerts = al.alerts || [];
    state.activity = ac.events || [];
    renderAlerts();
    renderActivity();
  }

  async function refreshInitial() {
    const [st, ru] = await Promise.all([api("/api/status"), api("/api/rules")]);
    state.rules = ru.rules || [];
    renderStatus(st);
    renderRules();
    await refreshAlertsAndActivity();
  }

  function updateStreamUrl() {
    const ov = $("chk-overlay").checked ? 1 : 0;
    $("live-stream").src = `/api/stream.mjpeg?overlay=${ov}&fps=3&t=${Date.now()}`;
  }

  // ---- Event Wiring ----
  function bindEvents() {
    document.querySelectorAll("[data-room]").forEach(btn => {
      btn.addEventListener("click", async () => {
        try {
          await api("/api/sim/pickup", { method: "POST", body: JSON.stringify({scene: btn.dataset.room}) });
        } catch (err) {
          toast(err.message, "err");
        }
      });
    });
    $("survey-start").addEventListener("click", searchViews);
    $("survey-clear").addEventListener("click", resetSurvey);
    $("survey-positions").addEventListener("input", (event) => {
      $("survey-start").textContent = event.target.value.trim() ? "Search with camera moves" : "Check current view";
    });
    document.querySelectorAll("#pickup-setup [data-label]").forEach(btn => {
      btn.addEventListener("click", async () => {
        const job = btn.dataset.label;
        const result = $("pickup-result");
        preparingPickup = true;
        renderPickup(state.status.gpuVision.readiness);
        const preparing = job === "prepare" || job === "detect";
        result.textContent = preparing ? "Verifying and loading local models…" : "Updating labels…";
        try {
          if (preparing) {
            const task = job === "prepare" ? "pickup" : "detect";
            await api("/api/vision/prepare?task=" + task, { method: "POST" });
            result.textContent = "Models ready.";
          } else {
            const view = job === "clear" ? {} : selectedView($("monitor-input").value.trim());
            await api("/api/vision/door-reference", { method: "POST", body: JSON.stringify({state: job, ...view}) });
            result.textContent = job === "clear" ? "Labels cleared." : "Saved the " + job + " view.";
          }
          renderStatus(await api("/api/status"));
        } catch (err) {
          result.textContent = err.message;
        } finally {
          preparingPickup = false;
          renderPickup(state.status.gpuVision.readiness);
        }
      });
    });
    // Starter template chips
    document.querySelectorAll(".chip[data-preset]").forEach((chip) => {
      chip.addEventListener("click", () => {
        const p = PRESETS[chip.dataset.preset];
        if (!p) return;
        if (chip.dataset.preset === "pickup") {
          $("pickup-setup").open = true;
          $("pickup-sim").open = true;
        }
        $("monitor-input").value = p.monitor;
        $("action-input").value = p.action;
        $("monitor-input").focus();
      });
    });

    $("btn-clear-form").addEventListener("click", () => {
      $("monitor-input").value = "";
      $("action-input").value = "";
      $("composer-status").textContent = "Cleared — ready for a new natural-language rule.";
    });

    // Compile & Deploy Natural Language Rule
    $("nl-rule-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const monitor = $("monitor-input").value.trim();
      const action = $("action-input").value.trim();
      if (!monitor) return;

      $("btn-deploy-rule").disabled = true;
      $("deploy-spinner").classList.remove("hidden");
      $("deploy-label").textContent = "Compiling with Agent…";
      $("composer-status").textContent = "Checking the local vision setup and compiling your rule…";
      try {
        const res = await api("/api/rules/nl", {
          method: "POST",
          body: JSON.stringify({ monitor, action, use_llm: true, ...selectedView(monitor) }),
        });
        resetSurvey();
        state.rules = res.rules || state.rules;
        renderRules();
        const ids = (res.createdRuleIds || []).join(", ");
        $("composer-status").textContent = `Deployed via ${res.compiler} · ${ids || "updated"}`;
        toast(`Deployed rule(s): ${ids || "OK"}`);
        $("monitor-input").value = "";
        $("action-input").value = "";
        await refreshAlertsAndActivity();
      } catch (err) {
        $("composer-status").textContent = `Error: ${err.message}`;
        toast(`Deploy failed: ${err.message}`, "err");
      } finally {
        $("btn-deploy-rule").disabled = false;
        $("deploy-spinner").classList.add("hidden");
        $("deploy-label").textContent = "✨ Compile & Deploy Rule";
      }
    });

    // Free-form Chat / Ask Camera
    $("chat-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const prompt = $("chat-input").value.trim();
      if (!prompt) return;
      $("chat-input").value = "";
      $("btn-chat-send").disabled = true;
      $("btn-chat-send").textContent = "…";
      try {
        await api("/api/command", { method: "POST", body: JSON.stringify({ prompt }) });
        await refreshInitial();
      } catch (err) {
        toast(`Agent command failed: ${err.message}`, "err");
      } finally {
        $("btn-chat-send").disabled = false;
        $("btn-chat-send").textContent = "Ask";
      }
    });

    // Live stream controls
    $("chk-overlay").addEventListener("change", updateStreamUrl);
    $("btn-reload-stream").addEventListener("click", async () => {
      try {
        await api("/api/camera/control", { method: "POST", body: JSON.stringify({ action: "reconnect_stream" }) });
        toast("Re-minting fresh Qubo RTSPS stream…");
      } catch (err) {
        toast(`Reconnect error: ${err.message}`, "err");
      }
      updateStreamUrl();
    });
    $("btn-snap").addEventListener("click", () => {
      const ov = $("chk-overlay").checked ? 1 : 0;
      openLightbox(`/api/snapshot.jpg?overlay=${ov}&t=${Date.now()}`, "Live Room Snapshot");
    });
    $("btn-reset-baseline").addEventListener("click", async () => {
      try {
        await api("/api/camera/control", { method: "POST", body: JSON.stringify({ action: "reset_baseline" }) });
        toast("Movement baseline captured from current room view!");
      } catch (err) {
        toast(`Baseline reset failed: ${err.message}`, "err");
      }
    });

    // PTZ D-Pad (real BHMS lease acquire -> move -> release)
    document.querySelectorAll(".dpad-btn[data-dx], .dpad-btn[data-dy]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const dx = Number(btn.dataset.dx || 0);
        const dy = Number(btn.dataset.dy || 0);
        try {
          const r = await api("/api/camera/ptz", { method: "POST", body: JSON.stringify({ dx, dy }) });
          toast(`PTZ moved to (${r.result?.panDeg}°, ${r.result?.tiltDeg}°)`);
        } catch (err) {
          toast(`PTZ failed: ${err.message}`, "err");
        }
      });
    });
    $("btn-ptz-save-home").addEventListener("click", async () => {
      try {
        const r = await api("/api/camera/ptz", { method: "POST", body: JSON.stringify({ save_preset: "home" }) });
        toast(`Saved current position (${r.result?.panDeg}°, ${r.result?.tiltDeg}°) as 'home' preset`);
      } catch (err) {
        toast(`Save preset failed: ${err.message}`, "err");
      }
    });

    // Night Vision Segmented Buttons
    document.querySelectorAll("#nv-group .seg-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api("/api/camera/control", {
            method: "POST",
            body: JSON.stringify({ action: "night_vision", value: btn.dataset.nv }),
          });
          toast(`Night vision set to ${btn.dataset.nv}`);
        } catch (err) {
          toast(`Night vision error: ${err.message}`, "err");
        }
      });
    });

    // Toggle Buttons
    document.querySelectorAll(".btn-toggle[data-ctrl]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const next = !btn.classList.contains("on");
        try {
          await api("/api/camera/control", {
            method: "POST",
            body: JSON.stringify({ action: btn.dataset.ctrl, value: next }),
          });
          btn.classList.toggle("on", next);
          toast(`${btn.textContent} ${next ? "enabled" : "disabled"}`);
        } catch (err) {
          toast(`Control error: ${err.message}`, "err");
        }
      });
    });

    // Dry-run Siren Safety Check
    $("btn-siren-dry").addEventListener("click", async () => {
      try {
        const r = await api("/api/camera/control", { method: "POST", body: JSON.stringify({ action: "siren_dry_run" }) });
        toast(`BHMS dryRun siren preflight: admitted=${r.result?.admitted} (0 physical sound)`);
      } catch (err) {
        toast(`Dry-run failed: ${err.message}`, "err");
      }
    });

    // A completed HTTP request can still contain unconfirmed device outcomes.
    $("btn-estop").addEventListener("click", async () => {
      try {
        const r = await api("/api/stop", { method: "POST" });
        toast(r.message || "Software stop status unknown", r.confirmed === true ? "ok" : "err");
      } catch (err) {
        toast(`Software stop unconfirmed. ${err.message}`, "err");
      }
    });

    // Tabs
    document.querySelectorAll(".tab").forEach((t) => {
      t.addEventListener("click", () => {
        document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
        document.querySelectorAll(".tab-panel").forEach((x) => x.classList.remove("active"));
        t.classList.add("active");
        $(`panel-${t.dataset.tab}`).classList.add("active");
        if (t.dataset.tab === "bhms") loadBhmsInspector();
      });
    });
    $("manual-device-select").addEventListener("change", loadBhmsInspector);
    $("btn-refresh-bhms").addEventListener("click", loadBhmsInspector);

    // Live Claude model switcher
    $("model-select").addEventListener("change", async () => {
      const model = $("model-select").value;
      try {
        const r = await api("/api/agent/model", { method: "POST", body: JSON.stringify({ model }) });
        toast(`Switched active agent model to ${r.model}`);
      } catch (err) {
        toast(`Model switch failed: ${err.message}`, "err");
      }
    });

    // Lightbox close
    $("lightbox-close").addEventListener("click", closeLightbox);
    $("lightbox-close-bg").addEventListener("click", closeLightbox);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeLightbox();
    });
  }

  // Boot
  bindEvents();
  syncTopbarHeight();
  window.addEventListener("resize", syncTopbarHeight);
  refreshInitial().catch((e) => toast(`Init error: ${e.message}`, "err"));
  connectWs();
})();
