"use strict";
const el = (id) => document.getElementById(id);
const state = {
  runs: [],
  run: null,
  events: [],
  frames: [],
  selected: null,
  follow: true,
  result: null,
  focusPlanes: new Map(),
  gaugeFrames: new Map(),
  specimenMarks: new Map(),
  pulseRows: new Map(),
  focusCommand: null,
  generation: 0,
};
const states = {
  running: "Running",
  complete: "Complete",
  cancelled: "Stopped",
  failed: "Failed",
  interrupted: "Interrupted",
  inconclusive: "Inconclusive",
};
const kinds = {
  frame: "Capture",
  move: "Motion",
  turret: "Objective indexing",
  decision: "Decision",
  status: "Instrument",
  measurement: "Measurement",
  observation: "Observation",
  calibration: "Calibration",
  annotation: "Specimen points",
  handwheel: "Handwheel",
  summary: "Agent summary",
};
const fmtDate = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium" });
const node = (tag, value, cls) => {
  const n = document.createElement(tag);
  if (value != null) n.textContent = value;
  if (cls) n.className = cls;
  return n;
};
const elapsed = (start, end) => {
  const sec = Math.max(0, (Date.parse(end) - Date.parse(start)) / 1000);
  return Math.floor(sec / 60) + "m " + (Math.floor(sec) % 60) + "s";
};
function alertUser(text) {
  el("notice").textContent = text || "";
  el("notice").hidden = !text;
}
async function request(url, body) {
  const response = await fetch(
    url,
    body == null
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
  );
  const data = await response.json();
  if (!response.ok && !(response.status === 409 && data.run))
    throw new Error(data.error || "Request failed.");
  return data;
}
function imageURL(frame) {
  return (
    "/api/runs/" + state.run.id + "/image/" + frame.split("/").map(encodeURIComponent).join("/")
  );
}
function showTab() {
  const historyTab = location.hash === "#history";
  el("history").hidden = !historyTab;
  el("acquisition").hidden = historyTab;
  for (const [id, active] of [
    ["history", historyTab],
    ["acquisition", !historyTab],
  ]) {
    if (active) el("nav-" + id).setAttribute("aria-current", "page");
    else el("nav-" + id).removeAttribute("aria-current");
  }
  if (historyTab) {
    refreshList().catch((e) => alertUser(e.message));
  } else if (location.hash.startsWith("#run/")) {
    const id = location.hash.slice(5);
    if (state.run?.id !== id)
      refreshList()
        .then(() => {
          if (location.hash !== "#run/" + id) return;
          const run = state.runs.find((r) => r.id === id);
          if (run) selectRun(run);
          else alertUser("This run could not be found.");
        })
        .catch((e) => alertUser(e.message));
  }
}
function paintHistory() {
  const list = el("history-list");
  list.replaceChildren();
  if (!state.runs.length) list.append(node("p", "No surveys recorded yet.", "empty"));
  for (const run of state.runs) {
    const button = node("button", null, "history-row");
    const title = node("span");
    title.append(node("strong", run.title), node("small", run.id + (run.backend === "installed" ? " · " + run.stand : " · Seed " + run.seed)));
    const when = node("time", fmtDate.format(new Date(run.started)));
    when.dateTime = run.started;
    const status = node("span", states[run.status] || run.status, "status");
    status.dataset.status = run.status;
    button.append(title, when, status, node("span", "↗"));
    button.onclick = () => {
      location.hash = "run/" + run.id;
      selectRun(run);
    };
    list.append(button);
  }
}
async function refreshList() {
  const data = await request("/api/runs");
  state.runs = data.runs;
  paintHistory();
}
function updateRun() {
  const run = state.run;
  el("run-status").textContent = run ? states[run.status] || run.status : "Idle";
  el("run-status").dataset.status = run?.status || "idle";
  const active = run?.status === "running";
  el("stop").hidden = !active;
  el("start").hidden = active;
  el("source-label").hidden = active;
  el("trace").hidden = !state.events.length;
  if (run) el("trace").href = "/api/runs/" + run.id + "/trace";
  if (run) el("trace").download = run.id + ".jsonl";
  const lastTime = state.events.at(-1)?.at || run?.started;
  el("run-time").textContent = run
    ? (run.ended ? "Duration " : "Elapsed ") + elapsed(run.started, run.ended || lastTime)
    : "No run selected";
  el("run-detail").hidden = !run?.detail || active;
  el("run-detail").textContent = run?.detail || "";
}
function scaleBar() {
  const s = el("scale"),
    image = el("frame-image"),
    overlay = el("annotation"),
    toggle = el("dimensions");
  const gauge = state.gaugeFrames.get(state.selected?.frame);
  if (gauge && image.complete && image.naturalWidth) {
    const obs = gauge.observation;
    const [[x1, y1], [x2, y2]] = obs.rings_px;
    toggle.hidden = false;
    s.hidden = true;
    overlay.toggleAttribute("hidden", toggle.getAttribute("aria-pressed") !== "true");
    overlay.setAttribute("viewBox", "0 0 " + state.selected.width + " " + state.selected.height);
    const r = Math.max(3, Math.min(state.selected.width, state.selected.height) / 100);
    el("dimension-path").setAttribute("d", `M${x1} ${y1} L${x2} ${y2} M${x1} ${y1-r}v${2*r} M${x2} ${y2-r}v${2*r}`);
    const label = el("dimension-label");
    label.setAttribute("x", (x1+x2)/2);
    label.setAttribute("y", (y1+y2)/2 - 2*r);
    label.textContent = gauge.spacing.toFixed(2) + " µm axial";
    return;
  }
  const sameFrame = state.result && state.selected && state.selected.frame === state.result.frame;
  toggle.hidden = !sameFrame;
  overlay.setAttribute("hidden", "");
  if (!sameFrame || !image.complete || !image.naturalWidth || !state.result.um_per_px) {
    s.hidden = true;
    return;
  }
  if (toggle.getAttribute("aria-pressed") === "true") {
    const [[x1, y1], [x2, y2]] = state.result.rings_px;
    const y = Math.max(y1, y2) + 20;
    overlay.setAttribute("viewBox", "0 0 " + image.naturalWidth + " " + image.naturalHeight);
    el("dimension-path").setAttribute(
      "d",
      `M${x1} ${y1 + 9} V${y + 2} M${x2} ${y2 + 9} V${y + 2} M${x1} ${y} H${x2}`,
    );
    const label = el("dimension-label");
    label.setAttribute("x", (x1 + x2) / 2);
    label.setAttribute("y", y + 9);
    label.textContent = state.result.value.toFixed(2) + " µm";
    overlay.removeAttribute("hidden");
  }
  const px =
    (10 / state.result.um_per_px) *
    Math.min(image.clientWidth / image.naturalWidth, image.clientHeight / image.naturalHeight);
  if (!px) {
    s.hidden = true;
    return;
  }
  s.querySelector("i").style.width = px + "px";
  s.hidden = false;
}
// The optical preview may be reduced and letterboxed. All coordinates and counts
// shown in the inspector belong to the accepted native sensor acquisition.
const photosites = (() => {
  const toggle = el("photosites"),
    panel = el("photosite-panel"),
    main = el("frame-image");
  const image = el("photosite-image"),
    outline = el("photosite-outline"),
    result = el("photosite-result");
  const status = el("photosite-status"),
    download = el("photosite-download"),
    zoom = el("photosite-zoom");
  const inputs = ["x", "y", "width", "height"].map((name) => el("photosite-" + name));
  let source = null,
    box = null,
    request = null,
    revision = 0,
    blobURL = null;

  const labels = el("specimen-labels"),
    previewMarks = el("specimen-marks"),
    detailMarks = el("photosite-marks");
  const ns = "http://www.w3.org/2000/svg";
  function markerElement(name, fields) {
    const e = document.createElementNS(ns, name);
    for (const [key, value] of Object.entries(fields)) e.setAttribute(key, value);
    return e;
  }
  function paintMarks(layer, points, rect, w, h) {
    layer.replaceChildren();
    if (!(w > 0 && h > 0)) {
      layer.setAttribute("hidden", "");
      return;
    }
    const [x0, y0, width, height] = rect;
    const visible = points.filter(
      (p) => p.x + 0.5 >= x0 && p.y + 0.5 >= y0 && p.x + 0.5 < x0 + width && p.y + 0.5 < y0 + height,
    );
    if (!visible.length) {
      layer.setAttribute("hidden", "");
      return;
    }
    layer.removeAttribute("hidden");
    layer.setAttribute("viewBox", "0 0 " + w + " " + h);
    layer.setAttribute("aria-label", visible.map((p) => p.label + " (" + p.x + ", " + p.y + ")").join("; "));
    for (const point of visible) {
      const x = ((point.x + 0.5 - x0) * w) / width,
        y = ((point.y + 0.5 - y0) * h) / height;
      const g = markerElement("g", { "data-x": point.x, "data-y": point.y });
      const dot = markerElement("circle", { cx: x, cy: y, r: 4.5 });
      const title = markerElement("title", {});
      title.textContent = point.label + " · X " + point.x + ", Y " + point.y;
      const t = markerElement("text", {});
      t.textContent = point.label;
      g.append(title, dot, t);
      layer.append(g);
      let tw = t.getComputedTextLength();
      if (tw > w - 8) {
        let end = t.textContent.length;
        while (end > 1 && tw > w - 8) {
          end--;
          t.textContent = point.label.slice(0, end) + "…";
          tw = t.getComputedTextLength();
        }
        if (tw > w - 8) t.textContent = "";
      }
      const tx = Math.max(4, Math.min(x + 9 + tw <= w - 2 ? x + 9 : x - 9 - tw, w - tw - 4));
      const ty = Math.max(12, Math.min(y - 6, h - 4));
      t.setAttribute("x", tx);
      t.setAttribute("y", ty);
    }
  }
  function drawMarks() {
    const points = source ? state.specimenMarks.get(source.id) || [] : [];
    labels.hidden = !points.length;
    const area = previewBounds();
    if (!points.length || labels.getAttribute("aria-pressed") !== "true" || !area) {
      for (const layer of [previewMarks, detailMarks]) {
        layer.replaceChildren();
        layer.setAttribute("hidden", "");
      }
      return;
    }
    const parent = el("view").getBoundingClientRect();
    Object.assign(previewMarks.style, {
      left: area.x - parent.left + "px",
      top: area.y - parent.top + "px",
      width: area.w + "px",
      height: area.h + "px",
    });
    paintMarks(previewMarks, points, [0, 0, source.width, source.height], area.w, area.h);
    if (!panel.hidden && !image.hidden && blobURL) {
      const detail = image.getBoundingClientRect();
      paintMarks(detailMarks, points, box, detail.width, detail.height);
    } else {
      detailMarks.replaceChildren();
      detailMarks.setAttribute("hidden", "");
    }
  }
  labels.onclick = () => {
    labels.setAttribute("aria-pressed", String(labels.getAttribute("aria-pressed") !== "true"));
    drawMarks();
  };

  function clear() {
    revision++;
    request?.abort();
    request = null;
    image.hidden = result.hidden = true;
    detailMarks.setAttribute("hidden", "");
    detailMarks.replaceChildren();
    image.removeAttribute("src");
    download.removeAttribute("href");
    if (blobURL) URL.revokeObjectURL(blobURL);
    blobURL = null;
    status.textContent = "";
  }
  function close() {
    clear();
    panel.hidden = outline.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    toggle.textContent = "Inspect photosites";
    el("view").removeAttribute("data-inspecting");
  }
  function previewBounds() {
    if (!source || !main.complete || !main.naturalWidth || !main.naturalHeight) return null;
    const r = main.getBoundingClientRect();
    const scale = Math.min(r.width / main.naturalWidth, r.height / main.naturalHeight);
    const w = scale * main.naturalWidth,
      h = scale * main.naturalHeight;
    return { x: r.left + (r.width - w) / 2, y: r.top + (r.height - h) / 2, w, h };
  }
  function drawOutline() {
    const preview = previewBounds();
    drawMarks();
    outline.hidden = panel.hidden || !preview || !box;
    if (outline.hidden) return;
    const view = el("view").getBoundingClientRect();
    const sx = preview.w / source.width,
      sy = preview.h / source.height;
    Object.assign(outline.style, {
      left: preview.x - view.left + box[0] * sx + "px",
      top: preview.y - view.top + box[1] * sy + "px",
      width: box[2] * sx + "px",
      height: box[3] * sy + "px",
    });
  }
  function setBox(x, y, w, h) {
    x = Math.max(0, Math.min(source.width - 1, x));
    y = Math.max(0, Math.min(source.height - 1, y));
    box = [x, y, Math.min(1024, w, source.width - x), Math.min(1024, h, source.height - y)];
    inputs.forEach((input, i) => {
      input.value = box[i];
    });
    drawOutline();
  }
  function centre(x, y, w, h) {
    w = Math.min(source.width, w);
    h = Math.min(source.height, h);
    setBox(
      Math.min(Math.floor(x - w / 2), source.width - w),
      Math.min(Math.floor(y - h / 2), source.height - h),
      w,
      h,
    );
  }
  function resizeTile() {
    if (!box) return;
    image.style.width = box[2] * Number(zoom.value) + "px";
    image.style.height = box[3] * Number(zoom.value) + "px";
    drawMarks();
    const window = el("photosite-window");
    window.scrollLeft = Math.max(0, (window.scrollWidth - window.clientWidth) / 2);
    window.scrollTop = Math.max(0, (window.scrollHeight - window.clientHeight) / 2);
  }
  async function inspect() {
    clear();
    if (panel.hidden || !source || !box) return;
    const expected = source,
      area = box.slice(),
      generation = revision;
    const controller = new AbortController();
    request = controller;
    status.textContent = "Reading original photosites…";
    let tempURL;
    try {
      const query = new URLSearchParams(
        Object.fromEntries(["x", "y", "width", "height"].map((k, i) => [k, area[i]])),
      );
      const path =
        "/api/runs/" + source.run + "/specimen-region/" + source.id + "/" + source.digest + "?" + query;
      const response = await fetch(path, { signal: controller.signal, cache: "no-store" });
      const packet = await response.json();
      if (!response.ok) throw new Error(packet.error || "The server could not read this exposure.");
      const r = packet.region;
      if (
        !r ||
        r.frame_id !== expected.id ||
        r.source_sha256 !== expected.digest ||
        r.operation_id !== expected.operation ||
        r.source_event !== expected.seq ||
        String(r.box_xywh) !== String(area) ||
        String(r.source_size_xy) !== String([expected.width, expected.height])
      ) {
        throw new Error("The source exposure or requested coordinates changed.");
      }
      const pixels = Uint8Array.from(atob(packet.png_base64), (c) => c.charCodeAt(0));
      const digest = await crypto.subtle.digest("SHA-256", pixels);
      const hex = Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
      if (hex !== r.png_sha256) throw new Error("The region PNG failed its digest check.");
      tempURL = URL.createObjectURL(new Blob([pixels], { type: "image/png" }));
      const decoded = new Image();
      decoded.src = tempURL;
      await decoded.decode();
      if (decoded.naturalWidth !== area[2] || decoded.naturalHeight !== area[3])
        throw new Error("The region dimensions changed in transit.");
      if (revision !== generation) return;
      blobURL = tempURL;
      tempURL = null;
      image.src = blobURL;
      image.alt =
        "Native photosites from frame " +
        expected.number +
        " at X " +
        area[0] +
        ", Y " +
        area[1] +
        ", " +
        area[2] +
        " by " +
        area[3] +
        ".";
      image.hidden = result.hidden = false;
      resizeTile();
      status.textContent = "Frame " + expected.number + " · " + area[2] + " × " + area[3] + " photosites";
      el("photosite-range").textContent = r.min_count.toLocaleString() + "–" + r.max_count.toLocaleString();
      el("photosite-mean").textContent = r.mean_count.toLocaleString(undefined, { maximumFractionDigits: 2 });
      el("photosite-format").textContent =
        r.valid_bits +
        "-bit ADC · " +
        r.region_fourcc +
        " · " +
        (r.exposure_us / 1000).toLocaleString() +
        " ms";
      el("photosite-encoding").textContent =
        r.png_bits + "-bit PNG" + (r.png_left_shift ? " · counts × " + 2 ** r.png_left_shift : "");
      download.href = blobURL;
      download.download = expected.id + "-" + area.join("-") + ".png";
      download.title =
        r.png_bits +
        "-bit PNG. Right shift by " +
        r.png_left_shift +
        " to recover native counts. SHA-256 " +
        hex;
    } catch (error) {
      if (revision === generation && !controller.signal.aborted)
        status.textContent = "Region unavailable. " + error.message + " Select Inspect to retry.";
    } finally {
      if (tempURL) URL.revokeObjectURL(tempURL);
    }
  }
  function select(run, frame, number) {
    const m = frame?.sensor,
      fid = frame?.frame_id,
      digest = frame?.pixel_sha256;
    const eligible =
      run?.backend === "installed" &&
      /^[a-f0-9]{32}$/.test(fid) &&
      /^[a-f0-9]{64}$/.test(digest) &&
      m?.frame_id === fid &&
      m.sha256 === digest &&
      m.operation_id &&
      m.operation_id === frame.operation?.id &&
      frame.frame === "frames/" + fid + ".png" &&
      frame.raw_frame === "raw/" + fid + ".npy" &&
      Number.isInteger(m.width) &&
      Number.isInteger(m.height) &&
      m.width > 0 &&
      m.height > 0;
    toggle.hidden = !eligible;
    if (!eligible) {
      if (source) close();
      source = box = null;
      return;
    }
    if (source?.id === fid && source.digest === digest && source.run === run.id) return;
    if (source && source.run !== run.id) close();
    clear();
    source = {
      run: run.id,
      id: fid,
      digest,
      width: m.width,
      height: m.height,
      number,
      operation: m.operation_id,
      seq: frame.seq,
    };
    inputs.forEach((v, i) => {
      v.max = [m.width - 1, m.height - 1, Math.min(1024, m.width), Math.min(1024, m.height)][i];
    });
    if (box) setBox(...box);
    else centre(Math.floor(m.width / 2), Math.floor(m.height / 2), 80, 80);
    if (!panel.hidden) inspect();
  }
  toggle.onclick = () => {
    if (!panel.hidden) {
      close();
      return;
    }
    panel.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    toggle.textContent = "Close inspector";
    el("view").setAttribute("data-inspecting", "");
    // Pin the frame while a live run continues recording.
    showFrame(state.selected, false);
    drawOutline();
    inspect();
  };
  el("photosite-form").onsubmit = (event) => {
    event.preventDefault();
    setBox(...inputs.map((input) => input.valueAsNumber));
    inspect();
  };
  main.addEventListener("click", (event) => {
    if (panel.hidden) return;
    const p = previewBounds();
    if (!p || !p.w || !p.h) return;
    const u = (event.clientX - p.x) / p.w,
      v = (event.clientY - p.y) / p.h;
    if (u < 0 || u >= 1 || v < 0 || v >= 1) return;
    centre(Math.floor(u * source.width), Math.floor(v * source.height), box[2], box[3]);
    inspect();
  });
  zoom.onchange = resizeTile;
  main.addEventListener("load", drawOutline);
  new ResizeObserver(drawOutline).observe(el("view"));
  return { select, drawMarks };
})();

function showFrame(frame, follow) {
  state.follow = follow;
  state.selected = frame;
  el("latest").hidden = follow || !frame || frame === state.frames.at(-1);
  el("standby").hidden = !!frame;
  const raw = el("raw");
  raw.hidden = !frame?.raw_frame;
  if (frame?.raw_frame) {
    const name = frame.raw_frame.split("/").at(-1);
    raw.href = "/api/runs/" + state.run.id + "/raw/" + encodeURIComponent(name);
    raw.download = name;
  }
  const image = el("frame-image");
  image.hidden = !frame;
  if (frame) {
    const url = imageURL(frame.frame);
    if (image.getAttribute("src") !== url) {
      el("scale").hidden = true;
      image.src = url;
    }
    image.alt = frame.message + " Frame " + (state.frames.indexOf(frame) + 1) + ".";
  } else {
    image.removeAttribute("src");
    el("scale").hidden = true;
  }
  const idx = frame ? state.frames.indexOf(frame) : -1;
  photosites.select(state.run,frame,idx+1);
  photosites.drawMarks();
  el("view-tag").textContent = frame
    ? "Frame " + String(idx + 1).padStart(2, "0") + "  ·  " + frame.width + " × " + frame.height
    : "Standby";
  if (frame?.sensor?.exposure_trial) {
    const m = frame.sensor;
    el("view-tag").textContent += "  ·  " + (m.exposure_us / 1000).toLocaleString() + " ms exposure";
    el("view-tag").title = "Requested " + m.requested_exposure_us + " µs · restored " + m.restored_exposure_us + " µs";
  } else {
    el("view-tag").removeAttribute("title");
  }
  const pose = frame?.state || state.events.at(-1)?.state || {};
  const lens = pose.objective ?? pose.referenced_settings?.objective;
  el("objective").textContent = lens != null ? lens + "×" : "—";
  const spindleFor = { x: "AX03", y: "AX04", z: "AX01" };
  for (const axis of ["x", "y", "z"]) {
    const position = pose[axis + "_um"];
    const spindle = pose.spindles?.[spindleFor[axis]];
    el(axis).textContent = spindle ? spindle.encoder_edges + " edges" + (spindle.reference_valid === false ? " · unreferenced" : "") : Number.isFinite(position) ? position.toFixed(1) + " µm" : "—";
    el(axis).title = spindle ? spindleFor[axis] + " output spindle encoder" : "";
  }
  [...el("strip").children].forEach((button, i) => button.setAttribute("aria-pressed", i === idx));
  if (follow && frame) el("strip").scrollLeft = el("strip").scrollWidth;
  scaleBar();
}
function thumb(frame) {
  const i = state.frames.length;
  state.frames.push(frame);
  const button = node("button", null, "thumb");
  button.title = "Frame " + (i + 1) + " · " + frame.message;
  button.setAttribute("aria-label", button.title);
  const image = node("img");
  image.alt = "";
  image.src = imageURL(frame.frame);
  button.append(image);
  button.onclick = () => showFrame(frame, false);
  el("strip").append(button);
}
function readerValue(reading) {
  if (!Number.isFinite(reading.position) || !Number.isFinite(reading.uncertainty) || reading.uncertainty <= 0) return "";
  const angle = reading.unit === "deg";
  const decimals = Math.min(6, Math.max(angle ? 2 : 3, 1 - Math.floor(Math.log10(reading.uncertainty))));
  const centre = Number(reading.position.toFixed(decimals));
  const factor = 10 ** decimals;
  // The displayed interval must still cover the measured interval after rounding the centre.
  const bound = Math.ceil((reading.uncertainty + Math.abs(centre - reading.position)) * factor) / factor;
  return centre.toFixed(decimals) + " ± " + bound.toFixed(decimals) + (angle ? "°" : " mm");
}
function releasedPulse(event, fragment) {
  const p = event.control_progress;
  const iris = p.control === "iris_pct";
  let row = state.pulseRows.get(p.group);
  if (!row) {
    const entry = node("article", null, "event");
    entry.dataset.kind = "control_progress";
    const body = node("div"), top = node("div", null, "event-top");
    const time = node("time");
    top.append(node("strong", p.axis + " · " + (iris ? "Iris" : "Beam selector")), time);
    const value = node("p", null, "pulse-value");
    const count = node("small");
    const details = node("details"), proof = node("pre");
    details.append(node("summary", "Latest pulse evidence"), proof);
    body.append(top, node("p", event.reason || "Seek " + p.target + (iris ? "%" : "")), value, count, details);
    entry.append(node("i", null, "event-dot"), body);
    fragment.prepend(entry);
    row = {time, value, count, proof};
    state.pulseRows.set(p.group, row);
  }
  row.time.dateTime = event.at;
  row.time.textContent = "+" + elapsed(state.run.started, event.at);
  const pct = iris && Number.isFinite(p.observed_pct) ? " · " + p.observed_pct.toFixed(1) + "%" : "";
  row.value.textContent = readerValue(p) + pct;
  row.count.textContent = p.released_count + (p.released_count === 1 ? " pulse released" : " pulses released") +
    " · " + p.vm_off_mv + " mV after release";
  row.proof.textContent = JSON.stringify(p, null, 2);
}
function carriagePhotos(body, exposures) {
  const photos = node("div", null, "carriage-photos");
  for (const [label, digest, member] of exposures) {
    if (!/^[0-9a-f]{64}$/.test(digest) || !["first.jpg","second.jpg"].includes(member)) continue;
    const link = node("a", label, "frame-link");
    link.href = "/api/runs/" + state.run.id + "/stage-datum/" + digest + "/" + member;
    link.target = "_blank";
    link.rel = "noopener";
    photos.append(link);
  }
  if (photos.childElementCount) body.append(photos);
}

function activity(event) {
  const entry = node("article", null, "event");
  entry.dataset.kind = event.kind;
  const body = node("div"),
    top = node("div", null, "event-top");
  const time = node("time", "+" + elapsed(state.run.started, event.at));
  time.dateTime = event.at;
  const label = kinds[event.kind] || event.kind;
  const pod = event.operation?.pod_axis || event.pod_axis;
  top.append(node("strong", pod ? label + " · " + pod : label), time);
  body.append(top, node("p", event.message));
  if (event.loader?.power?.topology === "separate" && (event.loader_phase || event.operation?.action === "transfer_slide")) {
    const power = event.loader.power;
    const live = power.glass_supply_ok && power.condenser_supply_ok ? "Both motor supplies present"
      : power.glass_supply_ok ? "Slide loader powered"
      : power.condenser_supply_ok ? "Condenser supply present" : "Both motor supplies off";
    body.append(node("small", live, "transfer-observation"));
  }
  const handoff = event.loader_phase;
  if (handoff?.gate && handoff.jaw && handoff.glass) {
    const parts = ["Gate " + handoff.gate, "jaw " + handoff.jaw, "glass " + handoff.glass];
    if (handoff.clip) parts.push("stage clip " + handoff.clip);
    body.append(node("small", parts.join(" · "), "transfer-observation"));
  }
  if (event.handwheel_sample) {
    const s = event.handwheel_sample;
    body.append(node("small", "Clutch event " + s.clutch_epoch + " · motor " + (s.motor_permit ? "permitted" : "inhibited") + " · " + s.vm_mv + " mV"));
  }
  if (event.passive_location) {
    const p = event.passive_location, [x, y] = p.field_offset_xy_px;
    body.append(node("p", "Field displacement · X " + x.toFixed(2) + " px · Y " + y.toFixed(2) + " px", "pulse-value"));
  }
  if (event.stage_datum) {
    const d = event.stage_datum;
    body.append(node("p", "Stage carriage · X " + d.x_mm.toFixed(3) + " mm · Y " + d.y_mm.toFixed(3) + " mm", "pulse-value"));
    const phase = d.axis ? " · " + d.axis + " motor phase " + d.phase_index : "";
    body.append(node("small", "Radial uncertainty " + d.uncertainty_mm.toFixed(3) + " mm" + phase));
    const digest = d.stage.sample_sha256;
    carriagePhotos(body, [["First exposure", digest, "first.jpg"], ["Second exposure", digest, "second.jpg"]]);
  }
  if (event.stage_step) {
    const s = event.stage_step;
    body.append(node("small", s.pulses + " motor pulses · " + s.mode));
    carriagePhotos(body, [["Before movement", s.before_sha256, "second.jpg"], ["After release", s.after_sha256, "second.jpg"]]);
  }
  if (event.stage_position) {
    const p = event.stage_position;
    body.append(node("p", "Target · X " + p.target_mm[0].toFixed(3) + " mm · Y " + p.target_mm[1].toFixed(3) + " mm", "pulse-value"));
    body.append(node("p", "Measured · X " + p.measured_xy_mm[0].toFixed(3) + " mm · Y " + p.measured_xy_mm[1].toFixed(3) + " mm"));
    body.append(node("small", "Distance from target " + p.error_mm.toFixed(3) + " mm · uncertainty " + p.uncertainty_mm.toFixed(3) + " mm"));
    carriagePhotos(body, [["Initial position", p.initial.sample_sha256, "second.jpg"], ["Final position", p.final.sample_sha256, "second.jpg"]]);
  }
  if (event.carriage_location) {
    const p = event.carriage_location;
    body.append(node("p", "Specimen at X " + p.after.xy_mm[0].toFixed(3) + " mm · Y " + p.after.xy_mm[1].toFixed(3) + " mm", "pulse-value"));
    carriagePhotos(body, [["Before specimen exposure", p.before.stage.sample_sha256, "second.jpg"],
      ["After specimen exposure", p.after.stage.sample_sha256, "second.jpg"]]);
  }
  if (event.metric_field) {
    const f = event.metric_field;
    body.append(node("small", f.reason || (f.status === "reobserved"
      ? "Strongest mark matched in the return field."
      : f.marks.length + " repeatable compact dark marks.")));
  }
  if (event.focus_park_receipt) {
    const p = event.focus_park_receipt;
    body.append(node("small", "Park contact and loader clearance verified · " + p.park_axis_position + " focus pulses"));
  }
  if (event.handwheel) {
    const h = event.handwheel;
    body.append(node("p", h.final.reference_valid ? "Commissioned position valid" : "Position requires a fresh reference", "pulse-value"));
    body.append(node("small", h.samples.length + " samples · " + h.initial.encoder_edges + " → " + h.final.encoder_edges + " encoder edges · clutch event " + h.initial.clutch_epoch + " → " + h.final.clutch_epoch));
  }
  const photo = event.control_image;
  if (photo && /^[0-9a-f]{64}\.jpg$/.test(photo.file)) {
    const link = node("a", null, "control-photo");
    link.href = "/api/runs/" + state.run.id + "/control-images/" + photo.file;
    link.target = "_blank";
    link.rel = "noopener";
    const img = node("img");
    img.src = link.href;
    img.loading = "lazy";
    img.alt = photo.control === "iris_pct" ? "Iris lever and its fixed marks" : "Selector rod and its fixed marks";
    link.append(img, node("span", img.alt + " · " + photo.width + " × " + photo.height));
    body.append(link);
  }
  if (event.kind === "status" && event.status !== "refused" && event.state?.distal_reader) {
    for (const [control, reading] of Object.entries(event.state.distal_reader)) {
      if (!reading.status) continue;
      const name = control === "iris_pct" ? "Iris lever" : "Beam selector";
      const value = readerValue(reading);
      const mark = reading.registered_setting;
      const setting = reading.eligible && mark != null
        ? String(mark) + (control === "iris_pct" ? "%" : "") : "";
      const line = node("div", null, "reader-report");
      line.dataset.eligible = String(reading.eligible);
      line.append(node("strong", name), node("span", [value, setting].filter(Boolean).join(" · ")));
      if (!reading.eligible || reading.status === "reconciled") {
        line.append(node("small", reading.reason || reading.status.replaceAll("_", " ")));
      }
      body.append(line);
    }
  }
  const distal = event.operation?.distal_setting;
  if ((pod === "AX07" || pod === "AX08") && Number.isFinite(distal?.position) &&
      Number.isFinite(distal.uncertainty)) {
    const iris = pod === "AX07";
    const label = iris ? "Iris lever" : "Selector rod";
    const setting = iris && Number.isFinite(distal.observed_pct)
      ? distal.observed_pct.toFixed(1) + "%" : distal.observed;
    body.append(node("small", label + " " + readerValue(distal) + " · " + setting));
  }
  const setting = event.operation?.linkage_setting || event.operation?.beam_reference;
  if (pod === "AX07" && Number.isFinite(setting?.observed) && Number.isFinite(setting.requested)) {
    body.append(node("small", "Iris readback " + setting.observed.toFixed(2) +
      "% · requested " + setting.requested + "%"));
  } else if (pod === "AX08" && ["camera", "ocular"].includes(setting?.observed)) {
    body.append(node("small", "Observed beam position · " + setting.observed));
  }
  const height = event.operation?.condenser_setting;
  if (pod === "AX09" && height?.quality === "valid" &&
      Number.isFinite(height.observed_mm) && Number.isFinite(height.requested_mm)) {
    body.append(node("small", "Height readback " + height.observed_mm.toFixed(2) +
      " mm · requested " + height.requested_mm + " mm"));
  }
  if (
    event.kind === "turret" || event.operation || event.handwheel || event.handwheel_sample || event.passive_location || event.stage_datum || event.stage_step || event.stage_position || event.carriage_location || photo || event.focus_home_step || event.focus_home_receipt || event.autofocus_receipt ||
    event.stage_registration || event.stage_location || event.stage_plan || event.stage_result || event.evidence || event.illumination || event.illumination_sample ||
    event.gauge_measurement || event.gauge_interruption || event.gauge_sample || event.metric_field || event.stage_workspace || event.focus_park_receipt ||
    event.field_optics || event.field_optics_position || event.field_optics_sample || event.field_optics_interruption ||
    event.beam_path_check || event.beam_path_sample || event.beam_path_interruption ||
    event.objective_identity || event.uncertainty_model ||
    event.positions_um ||
    event.observation ||
    event.observations ||
    event.loader
  ) {
    const details = node("details"),
      values = {};
    if (event.kind === "turret") {
      for (const field of ["position", "pulses", "encoder_edges", "rail_mv", "observed", "observation_id", "operation_id"]) values[field] = event[field];
    }
    if (event.operation) {
      values.operation = event.operation;
      values.observed_pose = event.state;
    }
    if (event.command_key) values.command_key = event.command_key;
    if (event.handwheel || event.handwheel_sample) values.handwheel = event.handwheel || event.handwheel_sample;
    if (event.passive_location) values.passive_location = event.passive_location;
    if (event.stage_datum) values.stage_datum = event.stage_datum;
    if (event.stage_drive) values.stage_drive = event.stage_drive;
    if (event.stage_position) values.stage_position = event.stage_position;
    if (event.carriage_location) values.carriage_location = event.carriage_location;
    if (event.metric_field) values.field = event.metric_field;
    if (event.stage_workspace) values.stage_workspace = event.stage_workspace;
    if (event.focus_park_receipt) values.focus_park = event.focus_park_receipt;
    if (photo) values.control_image = photo;
    if (event.pixel_sha256) values.pixel_sha256 = event.pixel_sha256;
    if (event.evidence) values.evidence = event.evidence;
    if (event.kind === "status" && event.state?.distal_reader)
      values.control_readings = event.state.distal_reader;
    if (event.sensor?.exposure_trial) values.exposure_trial = event.sensor.exposure_trial;
    if (event.objective_identity) values.objective_identity = event.objective_identity;
    if (event.loader) values.loader = event.loader;
    if (event.loader_phase) values.loader_phase = event.loader_phase;
    if (event.observation) values.saved_observation = event.observation;
    if (event.observations) values.recalled_observations = event.observations;
    if (event.focus_home_step) values.focus_step = event.focus_home_step;
    if (event.focus_home_receipt) values.focus_reference = event.focus_home_receipt;
    if (event.autofocus_receipt) values.image_focus = event.autofocus_receipt;
    if (event.park_survey) values.park_survey = event.park_survey;
    if (event.gauge_measurement || event.gauge_sample || event.gauge_interruption)
      values.gauge = event.gauge_measurement || event.gauge_sample || event.gauge_interruption;
    if (event.beam_path_check || event.beam_path_sample || event.beam_path_interruption)
      values.beam_path_check = event.beam_path_check || event.beam_path_sample || event.beam_path_interruption;
    if (event.stage_reference) values.stage_reference = event.stage_reference;
    if (event.stage_registration) values.stage_registration = event.stage_registration;
    if (event.stage_location) values.stage_location = event.stage_location;
    if (event.stage_plan) values.stage_plan = event.stage_plan;
    if (event.stage_result) values.stage_result = event.stage_result;
    if (event.field_optics || event.field_optics_sample || event.field_optics_position || event.field_optics_interruption)
      values.field_optics = event.field_optics || event.field_optics_sample || event.field_optics_position || event.field_optics_interruption;
    if (event.illumination || event.illumination_sample) values.illumination = event.illumination || event.illumination_sample;
    if (event.positions_um) values.sample_planes_um = event.positions_um;
    if (event.uncertainty_model) values.uncertainty_model = event.uncertainty_model;
    details.append(node("summary", "Evidence"), node("pre", JSON.stringify(values, null, 2)));
    body.append(details);
  }
  if (event.slide_identity) {
    for (const [index, source] of event.slide_identity.source_images.entries()) {
      const link = node("a", "Label exposure " + (index + 1), "frame-link");
      link.href = imageURL(source.frame);
      link.target = "_blank";
      link.rel = "noopener";
      body.append(link);
    }
  }
  const annotated = event.kind==="annotation" ? event.specimen_annotation : null;
  const annotatedFrame = annotated && markedFrame(annotated);
  if (annotatedFrame) entry.dataset.sourceEvent = annotatedFrame.seq;
  const linkedFrame = annotated ? annotatedFrame?.frame : event.frame || event.selected_frame;
  if (linkedFrame) {
    const button = node("button", annotatedFrame ? "View marked frame" : "View frame", "frame-link");
    button.onclick = () => {
      const frame = state.frames.find((f) => f.frame === linkedFrame);
      if (frame) {
        showFrame(frame, false);
        el("view").scrollIntoView({ block: "nearest" });
      }
    };
    body.append(button);
  }
  entry.append(node("i", null, "event-dot"), body);
  return entry;
}
function paintResult(event) {
  el("measured-frame").hidden = false;
  el("measure").textContent =
    event.value.toFixed(2) + " ± " + event.uncertainty.toFixed(2) + " " + event.unit;
  el("pixel").textContent = event.um_per_px.toFixed(3) + " µm/px";
  const objective = state.frames.find((frame) => frame.frame === event.frame)?.state?.objective;
  el("measure-objective").textContent = objective ? objective + "× objective" : "";
  el("measure-note").textContent =
    event.replicates_um.length +
    " captures · " +
    event.observed_divisions +
    " reference divisions · ±1 standard uncertainty";
}
function paintFocus(event) {
  const receipt = event.autofocus_receipt;
  const sample = event.focus_sample;
  if (!receipt && sample?.phase !== "scan") return;
  if (event.command_key !== state.focusCommand) {
    state.gaugeFrames.clear();
  state.specimenMarks.clear();
  el("gauge-result").hidden = true;
  el("gauge-attempts").replaceChildren();
  el("gauge-comparison").textContent = "";
  el("gauge-progress").textContent = "";
  state.focusPlanes.clear();
    state.focusCommand = event.command_key;
  }
  if (sample) state.focusPlanes.set(sample.position_pulses, sample);
  const planes = [...state.focusPlanes.values()].sort((a,b) => a.position_pulses-b.position_pulses);
  if (!planes.length) return;
  const peak = Math.max(...planes.map(p => p.score));
  el("focus-plot").hidden = false;
  el("result-heading").textContent = "Image focus";
  el("focus-caption").textContent = receipt?.status === "focused"
    ? "Confirmed at " + receipt.best_position_pulses + " pulses · " + receipt.repeat_frames.length + " repeat images"
    : receipt ? "Focus unconfirmed" : planes.length + " of 5 focus planes";
  if (receipt?.objective) el("measure-objective").textContent = receipt.objective + "×";
  el("focus-planes").replaceChildren(...planes.map(p => {
    const button = node("button", null, "focus-plane");
    button.type = "button";
    const name = "View focus image at " + p.position_pulses + " pulses, score " + p.score.toPrecision(4);
    button.title = name;
    button.setAttribute("aria-label", name);
    button.classList.toggle("best", receipt?.best_position_pulses === p.position_pulses);
    const bar = node("span", null, "focus-bar");
    bar.style.height = Math.max(2, peak > 0 ? 43 * p.score / peak : 0) + "px";
    button.append(bar, node("span", String(p.position_pulses)));
    button.onclick = () => {
      const frame = state.frames.find(f => f.frame === p.frame);
      if (frame) showFrame(frame, false);
    };
    return button;
  }));
}
function paintStage(event) {
  const model = event.stage_registration, plan = event.stage_plan;
  const location = event.passive_location || event.stage_location || plan?.specimen_recovery;
  el("stage-map").hidden = false;
  el("result-heading").textContent = "Instrument results";
  if (model) {
    el("stage-prediction").hidden = true;
    el("stage-fit").textContent = "Two-axis check · " + model.validation_error_px.toFixed(2) + " px from prediction";
    const roles = { x_probe: "X probe", y_probe: "Y probe", combined: "Two-axis check" };
    el("stage-probes").replaceChildren(...model.samples.filter(s => roles[s.role]).map(s => {
      const button = node("button", roles[s.role], "frame-link");
      button.onclick = () => {
        const f = state.frames.find(item => item.frame === s.frame);
        if (f) showFrame(f, false);
      };
      return button;
    }));
  }
  if (location?.field_offset_xy_px) {
    const [x, y] = location.field_offset_xy_px;
    el("stage-fit").textContent = "Slide mark " + location.landmark.marker_id +
      " · field offset X " + x.toFixed(2) + " px, Y " + y.toFixed(2) + " px";
  }
  if (event.passive_location) {
    el("stage-prediction").hidden = false;
    const difference = location.repeat_difference_px;
    el("stage-prediction").textContent = "Two camera exposures · repeat difference " + (difference < 0.01 ? "<0.01" : difference.toFixed(2)) + " px";
    el("stage-probes").replaceChildren(...location.samples.map((s,i) => {
      const button = node("button", "Exposure " + (i+1), "frame-link");
      const frame = state.frames.find(f => f.sensor?.frame_id === s.frame_id && f.sensor?.sha256 === s.sha256);
      button.disabled = !frame;
      if (frame) button.onclick = () => showFrame(frame, false);
      return button;
    }));
  }
  if (plan || location) {
    const source = el("stage-source");
    source.hidden = event.registration_run === state.run.id || !/^\d{8}T\d{6}Z-[a-f0-9]{8}$/.test(event.registration_run);
    if (!source.hidden) source.href = "#run/" + event.registration_run;
  }
  if (plan) {
    el("stage-prediction").hidden = false;
    el("stage-prediction").textContent = "Planned shift · X " + plan.relative_pulses[0] + " pulses · Y " + plan.relative_pulses[1] + " pulses";
  }
  if (event.stage_result) {
    const result = event.stage_result;
    el("stage-prediction").hidden = false;
    el("stage-prediction").textContent = "Measured shift · " + result.shift_xy_px.map(v => v.toFixed(2)).join(", ")
      + " px · " + result.error_px.toFixed(2) + " px from request · " + result.status;
  }
}

function paintFieldOptics(event) {
  const result = event.field_optics;
  const previous = state.events.filter(e => e.command_key === event.command_key && e.field_optics_position);
  const rows = result
    ? [...result.positions, ...[result.confirmation, result.restored].filter(Boolean)]
    : previous.map(e => e.field_optics_position);
  const mark = (value, pulses, suffix) => {
    if (value == null) return pulses + " pulses";
    return /^[-+]?(?:\d+\.?\d*|\.\d+)$/.test(value) ? value + suffix : value;
  };
  const iris = row => mark(row.iris_setting, row.iris_pulses, "%");
  const condenser = row => mark(row.condenser_setting, row.condenser_pulses, " mm");
  el("optics-result").hidden = false;
  el("result-heading").textContent = "Instrument results";
  el("optics-reading").textContent = event.field_optics_interruption
    ? "Interrupted · " + event.field_optics_interruption.detail
    : result?.selected
      ? "Confirmed · iris " + iris(result.selected) + " · condenser " + condenser(result.selected)
      : result?.detail || "Comparing registered settings from repeated exposures.";
  const peak = Math.max(0, ...rows.filter(r => r.assessment.accepted).map(r => r.assessment.score));
  const table = node("table");
  table.setAttribute("aria-label", "Reference target scores and source exposures");
  const head = table.createTHead().insertRow();
  for (const label of ["Iris dial", "Condenser", "Edge score", "Exposures"]) head.append(node("th", label));
  const body = table.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    const setting = tr.insertCell();
    setting.append(node("span", iris(row)));
    if (row.phase !== "sweep") {
      setting.append(node("small", row.phase === "confirmation" ? "Return check" : "Restored"));
      tr.className = "optics-return";
    }
    tr.insertCell().textContent = condenser(row);
    const score = tr.insertCell();
    if (row.assessment.accepted) {
      score.append(node("span", row.assessment.score.toPrecision(3) + " ± " + row.assessment.uncertainty.toPrecision(1)));
      const bar = node("span", null, "optics-score");
      bar.setAttribute("aria-hidden", "true");
      bar.style.width = (100 * row.assessment.score / peak) + "%";
      score.append(bar);
    } else {
      score.textContent = "Unusable";
    }
    score.title = row.assessment.reason || "";
    const frames = tr.insertCell();
    row.frames.forEach((path, i) => {
      const button = node("button", String(i + 1), "frame-link");
      button.setAttribute("aria-label", "Show " + row.phase + " exposure " + (i + 1) + " at iris " + iris(row) + ", condenser " + condenser(row));
      button.onclick = () => {
        const frame = state.frames.find(item => item.frame === path);
        if (frame) showFrame(frame, false);
      };
      frames.append(button);
    });
  }
  el("optics-positions").replaceChildren(table);
}

function paintGauge(event) {
  const g = event.gauge_measurement, fit = g.assessment;
  el("result-heading").textContent = "Instrument results";
  el("gauge-result").hidden = false;
  const row = node("article");
  row.append(node("strong", g.label.slide_uid + " · " + g.objective + "×"));
  const reason = fit.reason?.replace(/^An exposure was inconclusive: /i, "");
  row.append(node("small", fit.accepted
    ? fit.spacing_um.toFixed(2) + " ± " + fit.uncertainty_um.toPrecision(2) + " µm (standard uncertainty)"
    : "Inconclusive · " + reason));
  for (const [i, sample] of g.samples.entries()) {
    if (fit.accepted && sample.observation.accepted)
      state.gaugeFrames.set(sample.frame, {observation: sample.observation, spacing: fit.spacing_um});
    const button = node("button", "Frame " + (i+1), "frame-link");
    button.onclick = () => {
      const frame = state.frames.find(f => f.frame === sample.frame);
      if (frame) showFrame(frame, false);
    };
    row.append(button);
  }
  el("gauge-attempts").append(row);
}

function paintIllumination(event) {
  const result = event.illumination, sample = event.illumination_sample || result.samples.at(-1);
  el("lamp-result").hidden = false;
  el("result-heading").textContent = "Instrument results";
  const level = (sample.median_fraction * 100).toFixed(1) + "% of sensor range";
  el("lamp-reading").textContent = result
    ? level + " · target " + (result.target_fraction * 100).toFixed(1) + "% · " + (result.detail || result.status)
    : level + " · lamp dial " + sample.brightness_pct + "%";
  const samples = result ? result.samples : state.events
    .filter(e => e.command_key === event.command_key && e.illumination_sample)
    .map(e => e.illumination_sample);
  el("lamp-images").replaceChildren(...samples.map((s, i) => {
    const button = node("button", "Exposure " + (i + 1) + " · lamp " + s.brightness_pct + "%", "frame-link");
    button.onclick = () => {
      const frame = state.frames.find(f => f.frame === s.frame);
      if (frame) showFrame(frame, false);
    };
    return button;
  }));
}

function markedFrame(mark) {
  if (!mark || !Array.isArray(mark.points) || !Array.isArray(mark.source_size_xy)) return null;
  const f = state.frames.find((frame) => frame.seq === mark.source_event);
  if (
    !f ||
    !f.sensor ||
    mark.source_size_xy.length !== 2 ||
    mark.frame_id !== f.frame_id ||
    mark.source_sha256 !== f.pixel_sha256 ||
    f.sensor.sha256 !== mark.source_sha256 ||
    f.sensor.frame_id !== mark.frame_id ||
    mark.frame !== f.frame ||
    f.frame !== "frames/" + f.frame_id + ".png" ||
    f.sensor.width !== mark.source_size_xy[0] ||
    f.sensor.height !== mark.source_size_xy[1]
  )
    return null;
  const points = mark.points;
  if (
    !points.length ||
    points.length > 64 ||
    !points.every(
      (p) =>
        p &&
        Number.isFinite(p.x) &&
        Number.isFinite(p.y) &&
        p.x >= 0 &&
        p.x <= f.sensor.width - 1 &&
        p.y >= 0 &&
        p.y <= f.sensor.height - 1 &&
        typeof p.label === "string" &&
        p.label.trim() &&
        Array.from(p.label.trim()).length <= 64,
    )
  )
    return null;
  return f;
}
function archiveSpecimenMarks(mark) {
  const f = markedFrame(mark);
  if (!f) return;
  const known = state.specimenMarks.get(f.frame_id) || [];
  for (const p of mark.points)
    if (!known.some((q) => q.x === p.x && q.y === p.y && q.label === p.label)) known.push(p);
  state.specimenMarks.set(f.frame_id, known);
}

function showSurveyField(field) {
  el("field-survey").hidden = false;
  el("result-heading").textContent = "Field inspection";
  const row = node("tr");
  const xy = node("td", field.xy_mm.map(v => v.toFixed(3)).join(", "));
  xy.append(node("small", "±" + field.uncertainty_mm.toFixed(3) + " mm radial"));
  if (field.reference_sources) xy.append(node("small", "Return visit"));
  const score = Number.isFinite(field.score) && field.marks.length ? (100 * field.score).toFixed(1) + "%" : "—";
  const images = node("td");
  for (const [index, source] of field.sources.entries()) {
    const button = node("button", String(index + 1), "frame-link");
    button.setAttribute("aria-label", "Open specimen exposure " + (index + 1) + " at " + field.xy_mm.map(v => v.toFixed(3)).join(", ") + " mm");
    button.onclick = () => {
      const f = state.frames.find(item => item.frame_id === source.frame_id && item.pixel_sha256 === source.pixel_sha256);
      if (f) { showFrame(f, false); el("view").scrollIntoView({block: "nearest"}); }
    };
    images.append(button);
  }
  row.append(xy, node("td", field.status === "unresolved" ? "Unresolved" : String(field.marks.length)),
    node("td", score), images);
  el("field-visits").append(row);
}

function appendEvents(batch) {
  const fragment = document.createDocumentFragment();
  for (const event of batch) {
    if (event.seq <= state.events.length) continue;
    state.events.push(event);
    if (event.kind === "control_progress" && event.control_progress) {
      releasedPulse(event, fragment);
      continue;
    }
    if (event.kind === "frame" && event.frame) thumb(event);
    if (event.kind === "annotation") archiveSpecimenMarks(event.specimen_annotation);
    if (event.focus_sample || event.autofocus_receipt) paintFocus(event);
    if (event.metric_field) showSurveyField(event.metric_field);
    if (event.observation?.topic === "survey.result") el("field-conclusion").textContent = event.observation.note;
    if (event.gauge_sample || event.gauge_interruption) {
      el("gauge-result").hidden = false;
      const count = state.events.filter(e => e.command_key === event.command_key && e.gauge_sample).length;
      el("gauge-progress").textContent = event.gauge_interruption
        ? "Interrupted · " + event.gauge_interruption.detail : "Inspected " + count + " of 3 source frames.";
    }
    if (event.gauge_measurement) {
      el("gauge-progress").textContent = "";
      paintGauge(event);
    }
    if (event.observation?.topic === "gauge.comparison") el("gauge-comparison").textContent = event.observation.note;
    if (event.field_optics_position || event.field_optics || event.field_optics_interruption) paintFieldOptics(event);
    if (event.illumination || event.illumination_sample) paintIllumination(event);
    if (event.stage_registration || event.stage_location || event.passive_location || event.stage_plan || event.stage_result) paintStage(event);
    if (event.kind === "measurement") {
      state.result = event;
      paintResult(event);
    }
    if (event.loader?.slots) {
      const inventory = event.loader;
      const slide = event.slide_id || inventory.stage || inventory.gripper ||
        (inventory.gauge_owner ? "gauge" : inventory.registered_slots?.find(Boolean)) || "Slide";
      const index = inventory.slots.indexOf(slide);
      const slotNumber = event.slot_number || (index >= 0 ? index + 1 : state.run.slot_number || 4);
      const slot = String(slotNumber).padStart(2, "0");
      const home = "cassette_slot_" + slot;
      const location = inventory.stage === slide ? "microscope_stage"
        : inventory.gripper === slide ? "loader_gripper" : index >= 0 ? home : "";
      el("custody").hidden = false;
      el("cursor").textContent = inventory.sensor_evidence
        ? slide + (inventory.uncertain ? " · Custody unconfirmed" : " · Registered")
        : slide + (inventory.format === 2
        ? " · Step " + inventory.tick : " · Frame " + inventory.frame);
      el("custody-slot").textContent = "Slot " + slot;
      el("custody-slot").dataset.location = home;
      for (const item of el("custody").querySelectorAll("[data-location]")) {
        const current = !inventory.uncertain && item.dataset.location === location;
        item.classList.toggle("current", current);
        if (current) item.setAttribute("aria-current", "location");
        else item.removeAttribute("aria-current");
      }
    }
    if (event.kind === "summary") el("measure-note").textContent = event.message;
    fragment.prepend(activity(event));
  }
  if (fragment.childNodes.length) {
    el("timeline").querySelector(".empty")?.remove();
    el("timeline").prepend(fragment);
  }
  el("event-count").textContent =
    state.events.length + (state.events.length === 1 ? " event" : " events");
  el("frame-counter").textContent =
    state.frames.length + (state.frames.length === 1 ? " frame" : " frames");
  showFrame((state.follow ? state.frames.at(-1) : state.selected) || null, state.follow);
}
async function poll(generation) {
  while (generation === state.generation && state.run) {
    let data;
    try {
      data = await request(
        "/api/runs/" + state.run.id + "/events?after=" + state.events.length + "&wait=10",
      );
      if (generation !== state.generation) return;
      alertUser("");
    } catch (error) {
      if (generation !== state.generation) return;
      alertUser("Connection interrupted. Reconnecting to the local console.");
      await new Promise((resolve) => setTimeout(resolve, 1500));
      continue;
    }
    state.run = data.run;
    appendEvents(data.events);
    updateRun();
    if (data.run.status !== "running") {
      await refreshList().catch((e) => alertUser(e.message));
      return;
    }
  }
}
function selectRun(run) {
  const generation = ++state.generation;
  Object.assign(state, { run, events: [], frames: [], selected: null, follow: true, result: null });
  state.pulseRows.clear();
  el("strip").replaceChildren();
  el("timeline").replaceChildren(
    node(
      "p",
      run
        ? "Waiting for instrument activity."
        : "Start a survey to see actions and camera evidence.",
      "empty",
    ),
  );
  const agent = run?.source === "agent";
  const firmware = run?.backend === "firmware";
  el("run-mode").textContent = run?.mode === "installed" ? "Installed instrument" : run?.mode === "test_fixture" ? "Interface test" : "Simulation";
  el("title").textContent = agent ? run.title : "Stage micrometer survey";
  el("task-description").textContent = agent
    ? (run.backend === "installed" ? run.stand + " · Agent-controlled instrument services."
      : run.cassette ? "Agent-controlled microscope with six registered cassette slides."
      : firmware ? "Agent-controlled session with nine simulated serial pods." : "Agent-controlled session on the simulated reference microscope.")
    : run?.source === "gemko"
      ? "Use the 4× survey, 10× alignment and 40× detail objectives on the simulated Gemko."
      : ["rack-cassette","cassette"].includes(run?.source)
      ? `Retrieve the gauge from slot ${String(run.slot_number || 4).padStart(2, "0")}, measure the etched rings and return the slide.`
      : firmware ? "Drive nine simulated pods to illuminate, focus and measure the etched rings."
      : "Locate two etched rings, bring them into focus and measure their spacing.";
  const slot = run?.slot_number || 4;
  el("source").value = ["rack-cassette","cassette"].includes(run?.source)
    ? (slot === 4 ? "rack-cassette" : "slot-" + slot)
    : firmware ? "gemko" : "stage";
  el("result-heading").textContent = agent ? "Agent result" : "Measurement";
  el("measurements").hidden = agent;
  state.gaugeFrames.clear();
  state.specimenMarks.clear();
  el("gauge-result").hidden = true;
  el("gauge-attempts").replaceChildren();
  el("field-survey").hidden = true;
  el("field-visits").replaceChildren();
  el("field-conclusion").textContent = "";
  el("gauge-comparison").textContent = "";
  el("gauge-progress").textContent = "";
  state.focusPlanes.clear();
  state.focusCommand = null;
  el("focus-plot").hidden = true;
  el("focus-planes").replaceChildren();
  el("stage-map").hidden = true;
  el("lamp-result").hidden = true;
  el("optics-result").hidden = true;
  el("lamp-images").replaceChildren();
  el("stage-fit").textContent = "";
  el("stage-probes").replaceChildren();
  el("stage-source").hidden = true;
  el("stage-source").removeAttribute("href");
  el("stage-prediction").hidden = true;
  el("measured-frame").hidden = true;
  el("custody").hidden = true;
  el("measure").textContent = el("pixel").textContent = "—";
  el("measure-note").textContent = agent
    ? "Awaiting the agent’s result."
    : "Awaiting a calibrated observation.";
  el("measure-objective").textContent = "";
  el("stop").disabled = false;
  el("stop").innerHTML = '<span aria-hidden="true">■</span> Stop run';
  appendEvents([]);
  updateRun();
  if (run) poll(generation);
}
el("start").onclick = async () => {
  el("start").disabled = true;
  try {
    const seed = crypto.getRandomValues(new Uint32Array(1))[0];
    const choice = el("source").value;
    const body = choice.startsWith("slot-")
      ? { seed, source: "rack-cassette", slot_number: Number(choice.slice(5)) }
      : { seed, source: choice };
    const { run } = await request("/api/runs", body);
    location.hash = "run/" + run.id;
    selectRun(run);
    await refreshList();
  } catch (error) {
    alertUser(error.message);
  } finally {
    el("start").disabled = false;
  }
};
el("stop").onclick = async () => {
  el("stop").disabled = true;
  try {
    await request("/api/runs/" + state.run.id + "/stop", {});
    el("stop").textContent = "Stopping…";
  } catch (error) {
    alertUser(error.message);
    el("stop").disabled = false;
  }
};
el("measured-frame").onclick = () => {
  const frame = state.frames.find((f) => f.frame === state.result?.frame);
  if (frame) {
    showFrame(frame, false);
    el("view").scrollIntoView({ block: "nearest" });
  }
};
el("dimensions").onclick = () => {
  el("dimensions").setAttribute(
    "aria-pressed",
    String(el("dimensions").getAttribute("aria-pressed") !== "true"),
  );
  scaleBar();
};
el("latest").onclick = () => showFrame(state.frames.at(-1), true);
el("frame-image").onload = scaleBar;
el("expand").onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await el("view").requestFullscreen();
  } catch (error) {
    alertUser("This browser could not expand the optical view.");
  }
};
document.addEventListener("fullscreenchange", () => {
  el("expand").setAttribute(
    "aria-label",
    document.fullscreenElement ? "Exit expanded optical view" : "Expand optical view",
  );
  scaleBar();
});
new ResizeObserver(scaleBar).observe(el("view"));
window.addEventListener("hashchange", showTab);
async function initialize() {
  await refreshList();
  const target = location.hash.startsWith("#run/") ? location.hash.slice(5) : null;
  selectRun((target && state.runs.find((r) => r.id === target)) || state.runs[0] || null);
  showTab();
}
initialize().catch((error) => alertUser(error.message));
setInterval(() => {
  if (location.hash === "#history" && !document.hidden)
    refreshList().catch((error) => alertUser(error.message));
}, 4000);
