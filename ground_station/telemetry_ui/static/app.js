"use strict";

const MAX_POINTS = 120;
const MAX_GPS_POINTS = 150;
const MAX_LOGS = 250;
const DEFAULT_COORDS = [50.0042, 36.2304];

/* ---- Zero-GC TypedArray Circular Ring Buffer ---- */
class TypedRingBuffer {
  constructor(capacity, channels) {
    this.cap = capacity;
    this.channels = channels;
    this.data = new Float64Array(capacity * channels);
    this.head = 0;
    this.size = 0;
    this.lastTs = 0;
  }

  clear() {
    this.head = 0;
    this.size = 0;
    this.lastTs = 0;
  }

  push2(a, b) {
    const base = this.head * this.channels;
    this.data[base] = a;
    this.data[base + 1] = b;
    this._advance(b);
  }

  push3(a, b, c) {
    const base = this.head * this.channels;
    this.data[base] = a;
    this.data[base + 1] = b;
    this.data[base + 2] = c;
    this._advance(c);
  }

  push4(a, b, c, d) {
    const base = this.head * this.channels;
    this.data[base] = a;
    this.data[base + 1] = b;
    this.data[base + 2] = c;
    this.data[base + 3] = d;
    this._advance(d);
  }

  _advance(ts) {
    this.lastTs = ts;
    this.head = (this.head + 1) % this.cap;
    if (this.size < this.cap) this.size += 1;
  }

  at(logicalIdx, ch) {
    const start = this.size < this.cap ? 0 : this.head;
    const phys = (start + logicalIdx) % this.cap;
    return this.data[phys * this.channels + ch];
  }
}

/* ---- DOM Diff-Caching (eliminates redundant layout/style recalcs) ---- */
const _textCache = new WeakMap();
const _classCache = new WeakMap();
let _domWrites = 0;
let _domSkips = 0;

function setText(el, value) {
  if (!el) return;
  const s = String(value);
  if (_textCache.get(el) === s) {
    _domSkips += 1;
    return;
  }
  _textCache.set(el, s);
  el.textContent = s;
  _domWrites += 1;
}

function setClass(el, cls) {
  if (!el) return;
  if (_classCache.get(el) === cls) {
    _domSkips += 1;
    return;
  }
  _classCache.set(el, cls);
  el.className = cls;
  _domWrites += 1;
}

/* ---- Resize-Only HiDPI Canvas Backing Store Cache ---- */
class CanvasSlot {
  constructor(canvas, minW = 120, minH = 60) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d", { alpha: true });
    this.minW = minW;
    this.minH = minH;
    this.w = 0;
    this.h = 0;
    this.dpr = 1;
    this.syncSize();
  }

  syncSize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(this.minW, this.canvas.clientWidth || this.minW);
    const h = Math.max(this.minH, this.canvas.clientHeight || this.minH);
    const pw = Math.round(w * dpr);
    const ph = Math.round(h * dpr);
    if (this.canvas.width !== pw || this.canvas.height !== ph || this.dpr !== dpr) {
      this.canvas.width = pw;
      this.canvas.height = ph;
      this.w = w;
      this.h = h;
      this.dpr = dpr;
    }
    this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
  }

  clear() {
    if (!this.w || !this.h) this.syncSize();
    this.ctx.clearRect(0, 0, this.w, this.h);
  }
}

/* ---- Cached DOM References ---- */
const els = {
  workspace: document.getElementById("workspace"),
  statusDot: document.getElementById("status-dot"),
  rfbpFsmChip: document.getElementById("rfbp-fsm-chip"),
  postBanner: document.getElementById("post-banner"),
  modeSelect: document.getElementById("mode-select"),
  serialControls: document.getElementById("serial-controls"),
  udpControls: document.getElementById("udp-controls"),
  portSelect: document.getElementById("port-select"),
  baudSelect: document.getElementById("baud-select"),
  udpPortInput: document.getElementById("udp-port-input"),
  refreshPortsBtn: document.getElementById("refresh-ports-btn"),
  connectBtn: document.getElementById("connect-btn"),
  disconnectBtn: document.getElementById("disconnect-btn"),
  recBtn: document.getElementById("rec-btn"),
  recLabel: document.getElementById("rec-label"),
  devicesOpenBtn: document.getElementById("devices-open-btn"),
  devBadgeCnt: document.getElementById("dev-badge-cnt"),
  missionOpenBtn: document.getElementById("mission-open-btn"),
  missionWindow: document.getElementById("mission-window"),
  missionCloseBtn: document.getElementById("mission-close-btn"),
  missionList: document.getElementById("mission-list"),
  mwLoraChip: document.getElementById("mw-lora-chip"),
  mwRpiChip: document.getElementById("mw-rpi-chip"),
  mwDropChip: document.getElementById("mw-drop-chip"),
  mwRthBtn: document.getElementById("mw-rth-btn"),
  mwRunBtn: document.getElementById("mw-run-btn"),
  mwHoldBtn: document.getElementById("mw-hold-btn"),
  mwExportBtn: document.getElementById("mw-export-btn"),
  mwClearBtn: document.getElementById("mw-clear-btn"),
  errorBanner: document.getElementById("error-banner"),
  alertStrip: document.getElementById("alert-strip"),
  alertList: document.getElementById("alert-list"),
  alertMuteBtn: document.getElementById("alert-mute-btn"),
  linkMode: document.getElementById("link-mode"),
  rfLossVal: document.getElementById("rf-loss-val"),
  pktCount: document.getElementById("pkt-count"),
  pktAge: document.getElementById("pkt-age"),
  // Camera Video, HUD, BBox Overlay & Horizon
  cameraViewport: document.getElementById("camera-viewport"),
  camSpecMeta: document.getElementById("cam-spec-meta"),
  camBboxBtn: document.getElementById("cam-bbox-btn"),
  camCfgBtn: document.getElementById("cam-cfg-btn"),
  camToggleBtn: document.getElementById("cam-toggle-btn"),
  videoStatusBadge: document.getElementById("video-status-badge"),
  camCfgBar: document.getElementById("cam-cfg-bar"),
  camModeSelect: document.getElementById("cam-mode-select"),
  camPortInput: document.getElementById("cam-port-input"),
  camUrlInput: document.getElementById("cam-url-input"),
  camMetaPortInput: document.getElementById("cam-meta-port-input"),
  camApplyBtn: document.getElementById("cam-apply-btn"),
  camCfgDiag: document.getElementById("cam-cfg-diag"),
  videoStreamImg: document.getElementById("video-stream-img"),
  camBboxCanvas: document.getElementById("cam-bbox-canvas"),
  camDepthReticle: document.getElementById("cam-depth-reticle"),
  hudDepthVal: document.getElementById("hud-depth-val"),
  camStandby: document.getElementById("cam-standby"),
  camStandbyMain: document.getElementById("cam-standby-main"),
  camStandbySub: document.getElementById("cam-standby-sub"),
  camTracksBar: document.getElementById("cam-tracks-bar"),
  hudVidFps: document.getElementById("hud-vid-fps"),
  hudVidKbps: document.getElementById("hud-vid-kbps"),
  hudAiInfo: document.getElementById("hud-ai-info"),
  horizonBar: document.getElementById("horizon-bar"),
  hudRoll: document.getElementById("hud-roll"),
  hudPitch: document.getElementById("hud-pitch"),
  hudMode: document.getElementById("hud-mode"),
  hudOdo: document.getElementById("hud-odo"),
  hudRssi: document.getElementById("hud-rssi"),
  hudSnr: document.getElementById("hud-snr"),
  hudLat: document.getElementById("hud-lat"),
  hudSpd: document.getElementById("hud-spd"),
  hudPwr: document.getElementById("hud-pwr"),
  hudHome: document.getElementById("hud-home"),
  hudTgt: document.getElementById("hud-tgt"),
  hudPwm: document.getElementById("hud-pwm"),
  // Sensors & Plots
  sensorsStack: document.getElementById("sensors-stack"),
  axVal: document.getElementById("ax-val"),
  ayVal: document.getElementById("ay-val"),
  azVal: document.getElementById("az-val"),
  amagVal: document.getElementById("amag-val"),
  imuChart: document.getElementById("imu-chart"),
  imuDetrendBtn: document.getElementById("imu-detrend-btn"),
  imuHover: document.getElementById("imu-hover"),
  rfChart: document.getElementById("rf-chart"),
  rfRssiVal: document.getElementById("rf-rssi-val"),
  rfSnrVal: document.getElementById("rf-snr-val"),
  latChart: document.getElementById("lat-chart"),
  latCurVal: document.getElementById("lat-cur-val"),
  latAvgVal: document.getElementById("lat-avg-val"),
  latMaxVal: document.getElementById("lat-max-val"),
  radioJitter: document.getElementById("radio-jitter"),
  // Map
  osmMap: document.getElementById("osm-map"),
  mapRfHeatBtn: document.getElementById("map-rfheat-btn"),
  mapGeoBtn: document.getElementById("map-geo-btn"),
  mapRulerBtn: document.getElementById("map-ruler-btn"),
  rulerHud: document.getElementById("ruler-hud"),
  rulerReadout: document.getElementById("ruler-readout"),
  rulerClearBtn: document.getElementById("ruler-clear-btn"),
  mapCtxMenu: document.getElementById("map-ctx-menu"),
  ctxCoords: document.getElementById("ctx-coords"),
  setHomeBtn: document.getElementById("set-home-btn"),
  headingBox: document.getElementById("heading-box"),
  hdgBoxArrow: document.getElementById("hdg-box-arrow"),
  hdgSrcTag: document.getElementById("hdg-src-tag"),
  hdgBoxVal: document.getElementById("hdg-box-val"),
  targetHud: document.getElementById("target-hud"),
  tgtStatus: document.getElementById("tgt-status"),
  tgtDist: document.getElementById("tgt-dist"),
  tgtBrg: document.getElementById("tgt-brg"),
  tgtErr: document.getElementById("tgt-err"),
  estHdg: document.getElementById("est-hdg"),
  mapThemeBtn: document.getElementById("map-theme-btn"),
  mapFollowBtn: document.getElementById("map-follow-btn"),
  mapCenterBtn: document.getElementById("map-center-btn"),
  gpsFixBadge: document.getElementById("gps-fix-badge"),
  gpsLat: document.getElementById("gps-lat"),
  gpsLon: document.getElementById("gps-lon"),
  gpsSpeed: document.getElementById("gps-speed"),
  homeDist: document.getElementById("home-dist"),
  gpsSats: document.getElementById("gps-sats"),
  gpsUtc: document.getElementById("gps-utc"),
  // Helm & Drive Feedback
  gamepadChip: document.getElementById("gamepad-chip"),
  drvManualBtn: document.getElementById("drv-manual-btn"),
  drvRouteBtn: document.getElementById("drv-route-btn"),
  manualPanel: document.getElementById("manual-panel"),
  routePanel: document.getElementById("route-panel"),
  manualStopBtn: document.getElementById("manual-stop-btn"),
  cmdSticks: document.getElementById("cmd-sticks"),
  cmdPwm: document.getElementById("cmd-pwm"),
  encSpd: document.getElementById("enc-spd"),
  encOdo: document.getElementById("enc-odo"),
  encStall: document.getElementById("enc-stall"),
  rpPickBtn: document.getElementById("rp-pick-btn"),
  rpPlannerBtn: document.getElementById("rp-planner-btn"),
  rpRthBtn: document.getElementById("rp-rth-btn"),
  rpStartBtn: document.getElementById("rp-start-btn"),
  rpStopBtn: document.getElementById("rp-stop-btn"),
  rpClearBtn: document.getElementById("rp-clear-btn"),
  rpState: document.getElementById("rp-state"),
  rpWp: document.getElementById("rp-wp"),
  rpSticks: document.getElementById("rp-sticks"),
  rpPwm: document.getElementById("rp-pwm"),
  radarStatus: document.getElementById("radar-status"),
  radarPkts: document.getElementById("radar-pkts"),
  powerSimBadge: document.getElementById("power-sim-badge"),
  powerVolt: document.getElementById("power-volt"),
  powerCurr: document.getElementById("power-curr"),
  powerMah: document.getElementById("power-mah"),
  powerPct: document.getElementById("power-pct"),
  tiltRp: document.getElementById("tilt-rp"),
  demoFaultRow: document.getElementById("demo-fault-row"),
  faultSimSelect: document.getElementById("fault-sim-select"),
  // Logs
  logToolbar: document.getElementById("log-toolbar"),
  logFilters: document.getElementById("log-filters"),
  logSearch: document.getElementById("log-search"),
  logVisCount: document.getElementById("log-vis-count"),
  filtersAllBtn: document.getElementById("filters-all-btn"),
  filtersNoneBtn: document.getElementById("filters-none-btn"),
  pauseLogBtn: document.getElementById("pause-log-btn"),
  clearLogBtn: document.getElementById("clear-log-btn"),
  logConsole: document.getElementById("log-console"),
  // Dedicated Device & System Status Window
  devicesWindow: document.getElementById("devices-window"),
  devicesCloseBtn: document.getElementById("devices-close-btn"),
  dmStmChip: document.getElementById("dm-stm-chip"),
  dmRpiChip: document.getElementById("dm-rpi-chip"),
  dmCppChip: document.getElementById("dm-cpp-chip"),
  devVidState: document.getElementById("dev-vid-state"),
  devVidTransport: document.getElementById("dev-vid-transport"),
  devVidRate: document.getElementById("dev-vid-rate"),
  devVidSender: document.getElementById("dev-vid-sender"),
  devStereoCfg: document.getElementById("dev-stereo-cfg"),
  devStereoFps: document.getElementById("dev-stereo-fps"),
  devHailoTask: document.getElementById("dev-hailo-task"),
  devHailoPerf: document.getElementById("dev-hailo-perf"),
  devIpcMtx: document.getElementById("dev-ipc-mtx"),
  devNetAudit: document.getElementById("dev-net-audit"),
  devMetaAudit: document.getElementById("dev-meta-audit"),
  subsysCount: document.getElementById("subsys-count"),
  devPostSummary: document.getElementById("dev-post-summary"),
  devImuInfo: document.getElementById("dev-imu-info"),
  devPwrInfo: document.getElementById("dev-pwr-info"),
  devEncInfo: document.getElementById("dev-enc-info"),
  devGnssRadar: document.getElementById("dev-gnss-radar"),
  devRfInfo: document.getElementById("dev-rf-info"),
  devHwBus: document.getElementById("dev-hw-bus"),
  subsysGrid: document.getElementById("subsystems-grid"),
  devCoreBadge: document.getElementById("dev-core-badge"),
  devCoreVer: document.getElementById("dev-core-ver"),
  devCoreLib: document.getElementById("dev-core-lib"),
  devCoreCalls: document.getElementById("dev-core-calls"),
  devCoreLat: document.getElementById("dev-core-lat"),
  devFfmpegSt: document.getElementById("dev-ffmpeg-st"),
  devPadSt: document.getElementById("dev-pad-st"),
  devRecSt: document.getElementById("dev-rec-st"),
  devJsPerf: document.getElementById("dev-js-perf"),
};

const TAG_LIST = ["ALERT", "MISSION", "POST", "ACCEL", "GPS", "RADIO", "ENC", "CMD", "RADAR", "JSON", "INFO", "BIN"];
const cntEls = {};
const logCounts = {};
for (const t of TAG_LIST) {
  cntEls[t] = document.getElementById(`cnt-${t}`);
  logCounts[t] = 0;
}

/* ---- Typed Ring Buffers & Cached Canvases ---- */
const imuRing = new TypedRingBuffer(MAX_POINTS, 4); // x, y, z, ts
const rfRing = new TypedRingBuffer(MAX_POINTS, 3);  // rssi, snr, ts
const latRing = new TypedRingBuffer(MAX_POINTS, 2); // val, ts

const imuSlot = new CanvasSlot(els.imuChart, 120, 60);
const rfSlot = new CanvasSlot(els.rfChart, 100, 50);
const latSlot = new CanvasSlot(els.latChart, 100, 50);
const bboxSlot = new CanvasSlot(els.camBboxCanvas, 160, 90);

/* ---- Coalesced rAF Scheduler ---- */
const DIRTY_STATE = 1;
const DIRTY_CHARTS = 2;
const DIRTY_LOGS_INC = 4;
const DIRTY_LOGS_FULL = 8;
const DIRTY_BBOX = 16;
const DIRTY_DEVICES = 32;

let dirtyMask = 0;
let rafPending = false;
let latestState = null;
let pendingLogQueue = [];
let allLogs = [];
let visibleLogCount = 0;
let enabledFilters = new Set(["ALERT", "MISSION", "POST", "ACCEL", "GPS", "RADIO", "ENC", "CMD", "RADAR", "JSON", "INFO"]);
let searchQuery = "";
let searchQueryLower = "";
let logsPaused = false;
let detrendImu = true;
let lastRxTs = 0;

let gpsTrack = [];
let osmMap = null;
let ugvMarker = null;
let homeMarker = null;
let geofenceCircle = null;
let ugvTrackLine = null;
let rfHeatGroup = null;
let targetVectorLine = null;
let rulerLine = null;
let rulerMarkers = [];
let poiGroup = null;
let wpMarkers = [];
let followUgv = true;
let darkMap = true;
let rfHeatMode = false;
let rulerMode = false;
let rulerPoints = [];
let ctxLatLng = null;
let lastKnownPos = null;
let latestRssi = null;
let latestSnr = null;
const GEOFENCE_PRESETS = [500, 1000, 300, 0];
let geofenceIdx = 0;
let lastGamepadSent = { fwd: 0, turn: 0, ts: 0, connected: false, id: "" };
let driveMode = "manual";
let pickOnMap = true;
let recordingActive = false;
let beepEnabled = false;
let prevCritCodes = new Set();
let renderedHeadingDeg = null;
let latestMilestones = [];
let lastMilestonesSig = "";
let lastSubsysSig = "";
let lastWpSig = "";
let lastAlertsSig = "";
let lastTracksSig = "";

let attachedVideoSession = null;
let videoConfigHydrated = false;
let latestVideoRunning = false;
let latestSenderIp = "";
let bboxOverlayEnabled = false;
let lastDrawnBboxFrame = -1;
let devicesOpen = false;
const activeKeys = new Set();

const ACTION_SPECS = [
  { id: "LORA_ON", label: "LORA ON" },
  { id: "LORA_SILENT", label: "SILENT" },
  { id: "RPI_CAM_ON", label: "RPi+CAM ON" },
  { id: "RPI_CAM_OFF", label: "RPi+CAM OFF" },
  { id: "PAYLOAD_DROP", label: "TIM2 DROP" },
  { id: "REC_START", label: "REC ON" },
  { id: "REC_STOP", label: "REC OFF" },
  { id: "RTH_BACKTRACK", label: "RTH BACK" },
];

function scheduleRender(bits) {
  dirtyMask |= bits;
  if (!rafPending) {
    rafPending = true;
    requestAnimationFrame(flushFrame);
  }
}

function flushFrame() {
  rafPending = false;
  const mask = dirtyMask;
  dirtyMask = 0;

  if ((mask & DIRTY_STATE) && latestState) {
    renderState(latestState);
  }
  if (mask & DIRTY_CHARTS) {
    drawAllCharts();
  }
  if (mask & DIRTY_BBOX) {
    drawBboxOverlay();
  }
  if ((mask & DIRTY_DEVICES) && devicesOpen && latestState) {
    renderDevicesWindow(latestState);
  }
  if (mask & DIRTY_LOGS_FULL) {
    pendingLogQueue.length = 0;
    if (!logsPaused) rebuildLogs();
  } else if ((mask & DIRTY_LOGS_INC) && pendingLogQueue.length) {
    const batch = pendingLogQueue;
    pendingLogQueue = [];
    if (!logsPaused) appendLogsIncremental(batch);
  }
}

function playCritBeep() {
  if (!beepEnabled) return;
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "square";
    osc.frequency.value = 880;
    gain.gain.value = 0.06;
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.14);
  } catch {
    // Ignore autoplay restrictions
  }
}

/* ---- Tactical OpenStreetMap ---- */
function initOsmMap() {
  if (typeof window.L === "undefined") {
    const fallback = document.createElement("div");
    fallback.className = "osm-offline-fallback";
    fallback.textContent = "OpenStreetMap tiles unavailable offline — GPS coordinates active below.";
    els.osmMap.appendChild(fallback);
    return;
  }

  els.osmMap.classList.add("dark-tiles");
  osmMap = L.map("osm-map", {
    center: DEFAULT_COORDS,
    zoom: 17,
    attributionControl: true,
  });

  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OSM",
  }).addTo(osmMap);

  const arrowIcon = L.divIcon({
    className: "",
    html:
      '<div class="ugv-arrow-wrap"><svg class="ugv-arrow no-fix" id="ugv-arrow-el" viewBox="0 0 24 24">' +
      '<polygon points="12,2 20,21 12,16 4,21" /></svg></div>',
    iconSize: [24, 24],
    iconAnchor: [12, 12],
  });

  ugvMarker = L.marker(DEFAULT_COORDS, { icon: arrowIcon }).addTo(osmMap);
  ugvTrackLine = L.polyline([], { color: "#e0524c", weight: 2.5, opacity: 0.92 }).addTo(osmMap);
  rfHeatGroup = L.layerGroup().addTo(osmMap);
  poiGroup = L.layerGroup().addTo(osmMap);
  targetVectorLine = L.polyline([], { color: "#5499e0", weight: 1.8, dashArray: "5,5", opacity: 0.9 }).addTo(osmMap);
  rulerLine = L.polyline([], { color: "#d89b2b", weight: 2, dashArray: "6,4", opacity: 0.95 }).addTo(osmMap);

  osmMap.on("dragstart", () => {
    followUgv = false;
    els.mapFollowBtn.classList.remove("active");
    hideMapCtxMenu();
  });

  osmMap.on("click", (ev) => {
    hideMapCtxMenu();
    const lat = Number(ev.latlng.lat.toFixed(6));
    const lon = Number(ev.latlng.lng.toFixed(6));
    if (rulerMode) {
      addRulerPoint(lat, lon);
      return;
    }
    if (driveMode !== "route_plan" || !pickOnMap) return;
    sendControl({ action: "add_waypoint", lat, lon });
  });

  osmMap.on("contextmenu", (ev) => {
    ev.originalEvent.preventDefault();
    ctxLatLng = [Number(ev.latlng.lat.toFixed(6)), Number(ev.latlng.lng.toFixed(6))];
    setText(els.ctxCoords, `${ctxLatLng[0].toFixed(5)}, ${ctxLatLng[1].toFixed(5)}`);
    const wrapRect = els.osmMap.getBoundingClientRect();
    const x = Math.min(wrapRect.width - 155, Math.max(6, ev.containerPoint.x));
    const y = Math.min(wrapRect.height - 150, Math.max(6, ev.containerPoint.y));
    els.mapCtxMenu.style.left = `${x}px`;
    els.mapCtxMenu.style.top = `${y}px`;
    els.mapCtxMenu.classList.remove("hidden");
  });

  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => {
      if (osmMap) osmMap.invalidateSize();
    }).observe(els.osmMap);
  }
  setTimeout(() => osmMap.invalidateSize(), 150);
}

function updateHomeMarker(home) {
  if (!home || !home.set || home.lat === null || home.lon === null) {
    setText(els.homeDist, "--");
    setText(els.hudHome, "--");
    return;
  }
  const d = Number(home.dist_m || 0);
  const dStr = d >= 1000 ? `${(d / 1000).toFixed(2)}km` : `${d.toFixed(0)}m`;
  setText(els.homeDist, `${dStr} ${Math.round(home.bearing_deg || 0)}°`);
  setText(els.hudHome, `${dStr} @ ${Math.round(home.bearing_deg || 0)}°`);

  if (!osmMap) return;
  const pos = [home.lat, home.lon];
  if (!homeMarker) {
    const icon = L.divIcon({
      className: "",
      html: '<div class="home-pin" title="HOME">H</div>',
      iconSize: [18, 18],
      iconAnchor: [9, 9],
    });
    homeMarker = L.marker(pos, { icon }).addTo(osmMap);
  } else {
    homeMarker.setLatLng(pos);
  }

  const fenceM = Number(home.geofence_m || 0);
  setText(
    els.mapGeoBtn,
    fenceM > 0 ? (fenceM >= 1000 ? `GEO:${(fenceM / 1000).toFixed(0)}km` : `GEO:${Math.round(fenceM)}m`) : "GEO:OFF"
  );
  els.mapGeoBtn.classList.toggle("active", fenceM > 0);
  const breached = fenceM > 0 && d > fenceM;

  if (fenceM > 0) {
    const style = {
      color: breached ? "#e0524c" : "#5499e0",
      weight: breached ? 2 : 1.3,
      dashArray: "6,6",
      fillColor: breached ? "#e0524c" : "#5499e0",
      fillOpacity: breached ? 0.08 : 0.03,
      interactive: false,
    };
    if (!geofenceCircle) {
      geofenceCircle = L.circle(pos, { radius: fenceM, ...style }).addTo(osmMap);
    } else {
      geofenceCircle.setLatLng(pos);
      geofenceCircle.setRadius(fenceM);
      geofenceCircle.setStyle(style);
    }
  } else if (geofenceCircle) {
    osmMap.removeLayer(geofenceCircle);
    geofenceCircle = null;
  }
}

function rfSegmentColor(rssi, snr) {
  if ((rssi !== null && rssi < -100) || (snr !== null && snr < -3)) return "#e0524c";
  if ((rssi !== null && rssi < -85) || (snr !== null && snr < 3)) return "#d89b2b";
  return "#4cc36b";
}

function renderTrackOverlay() {
  if (!osmMap || !ugvTrackLine || !rfHeatGroup) return;
  rfHeatGroup.clearLayers();
  if (!rfHeatMode) {
    ugvTrackLine.setLatLngs(gpsTrack.map((p) => [p.lat, p.lon]));
    return;
  }
  ugvTrackLine.setLatLngs([]);
  for (let i = 1; i < gpsTrack.length; i++) {
    const prev = gpsTrack[i - 1];
    const cur = gpsTrack[i];
    L.polyline(
      [
        [prev.lat, prev.lon],
        [cur.lat, cur.lon],
      ],
      { color: rfSegmentColor(cur.rssi, cur.snr), weight: 3, opacity: 0.92 }
    ).addTo(rfHeatGroup);
  }
}

function haversineAndBearing(lat1, lon1, lat2, lon2) {
  const R = 6371000;
  const toRad = (d) => (d * Math.PI) / 180;
  const p1 = toRad(lat1), p2 = toRad(lat2);
  const dp = toRad(lat2 - lat1), dl = toRad(lon2 - lon1);
  const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
  const dist = 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  const y = Math.sin(dl) * Math.cos(p2);
  const x = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dl);
  const brg = ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
  return { dist, brg };
}

function clearRuler() {
  rulerPoints = [];
  if (rulerLine) rulerLine.setLatLngs([]);
  rulerMarkers.forEach((m) => osmMap && osmMap.removeLayer(m));
  rulerMarkers = [];
  setText(els.rulerReadout, "Click point A on map");
}

function addRulerPoint(lat, lon) {
  if (!osmMap) return;
  if (rulerPoints.length >= 2) clearRuler();
  rulerPoints.push([lat, lon]);
  const m = L.circleMarker([lat, lon], { radius: 4, color: "#d89b2b", fillColor: "#d89b2b", fillOpacity: 1 }).addTo(osmMap);
  rulerMarkers.push(m);
  if (rulerPoints.length === 1) {
    setText(els.rulerReadout, `A: ${lat.toFixed(5)}, ${lon.toFixed(5)} -> click B`);
  } else {
    rulerLine.setLatLngs(rulerPoints);
    const { dist, brg } = haversineAndBearing(rulerPoints[0][0], rulerPoints[0][1], rulerPoints[1][0], rulerPoints[1][1]);
    const dTxt = dist >= 1000 ? `${(dist / 1000).toFixed(2)} km` : `${dist.toFixed(1)} m`;
    setText(els.rulerReadout, `${dTxt} · BRG ${brg.toFixed(1)}°`);
  }
}

function hideMapCtxMenu() {
  els.mapCtxMenu.classList.add("hidden");
}

function addPoiMarker(kind, lat, lon) {
  if (!osmMap || !poiGroup) return;
  const icon = L.divIcon({
    className: "",
    html: `<div class="poi-pin poi-pin-${kind}">${kind}</div>`,
    iconSize: [34, 16],
    iconAnchor: [17, 8],
  });
  const m = L.marker([lat, lon], { icon })
    .bindTooltip(`${kind} (${lat.toFixed(5)}, ${lon.toFixed(5)})`, { direction: "top" })
    .addTo(poiGroup);
  m.on("contextmenu", (ev) => {
    ev.originalEvent.preventDefault();
    poiGroup.removeLayer(m);
  });
  enqueueLogs([{ tag: "INFO", text: `[POI] ${kind} marked at ${lat.toFixed(5)}, ${lon.toFixed(5)}`, ts: String(Date.now() / 1000) }]);
}

/* ---- Alerts ---- */
function renderAlerts(alerts) {
  const list = alerts || [];
  const sig = list.map((a) => `${a.severity}:${a.code}:${a.message}`).join("|");
  if (sig === lastAlertsSig) return;
  lastAlertsSig = sig;

  els.alertList.textContent = "";
  if (!list.length) {
    els.alertStrip.classList.add("hidden");
    els.alertStrip.classList.remove("has-crit");
    prevCritCodes.clear();
    return;
  }

  let hasCrit = false;
  const curCrit = new Set();
  const frag = document.createDocumentFragment();
  for (const a of list) {
    const isCrit = a.severity === "CRIT";
    if (isCrit) {
      hasCrit = true;
      curCrit.add(a.code);
      if (!prevCritCodes.has(a.code)) playCritBeep();
    }
    const pill = document.createElement("span");
    pill.className = `alert-pill ${isCrit ? "crit" : ""}`;
    pill.textContent = `[${a.severity}] ${a.code}: ${a.message}`;
    frag.appendChild(pill);
  }
  els.alertList.appendChild(frag);
  prevCritCodes = curCrit;
  els.alertStrip.classList.toggle("has-crit", hasCrit);
  els.alertStrip.classList.remove("hidden");
}

async function sendControl(payload) {
  try {
    const res = await fetch("/api/control", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      showError(data.error || "Control command failed");
    }
  } catch (err) {
    showError(`Control error: ${err}`);
  }
}

async function toggleRec() {
  try {
    const res = await fetch("/api/record", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ active: !recordingActive }),
    });
    const data = await res.json();
    if (data.ok && data.recorder) updateRecorderUi(data.recorder);
  } catch (err) {
    showError(`Recorder error: ${err}`);
  }
}

function updateRecorderUi(rec) {
  if (!rec) return;
  recordingActive = Boolean(rec.active);
  els.recBtn.classList.toggle("recording", recordingActive);
  setText(els.recLabel, recordingActive ? `REC (${rec.records || 0})` : "REC");
  els.recBtn.title = recordingActive
    ? `Recording to recordings/${rec.file} — click to stop`
    : "Record black-box JSONL telemetry session";
}

function updateGuidanceUi(g) {
  if (!g) return;
  driveMode = g.mode || "manual";
  els.drvManualBtn.classList.toggle("active", driveMode === "manual");
  els.drvRouteBtn.classList.toggle("active", driveMode === "route_plan");
  els.manualPanel.classList.toggle("hidden", driveMode !== "manual");
  els.routePanel.classList.toggle("hidden", driveMode !== "route_plan");
  els.osmMap.classList.toggle("route-cursor", rulerMode || (driveMode === "route_plan" && pickOnMap));

  const sticksText = `${g.cmd_ry ?? 64} / ${g.cmd_rx ?? 64}`;
  const pwmText = `${g.pwm_left ?? 0} / ${g.pwm_right ?? 0}`;
  setText(els.cmdSticks, sticksText);
  setText(els.cmdPwm, pwmText);
  setText(els.rpSticks, sticksText);
  setText(els.rpPwm, pwmText);
  setText(els.rpState, g.status_text || "STANDBY");

  setText(els.hudMode, g.auto_running ? "AUTO-NAV" : driveMode.toUpperCase());
  setText(els.hudPwm, pwmText);
  if (els.faultSimSelect && g.sim_fault !== undefined && els.faultSimSelect.value !== g.sim_fault) {
    els.faultSimSelect.value = g.sim_fault;
  }

  const wps = g.waypoints || [];
  setText(els.rpWp, `${wps.length} pts`);
  renderMissionPlanner(g);

  if (osmMap) {
    const wpSig = JSON.stringify(wps);
    if (wpSig !== lastWpSig) {
      lastWpSig = wpSig;
      wpMarkers.forEach((m) => osmMap.removeLayer(m));
      wpMarkers = [];
      wps.forEach((wp, idx) => {
        const icon = L.divIcon({
          className: "",
          html: `<div class="wpt-pin">${idx + 1}</div>`,
          iconSize: [18, 18],
          iconAnchor: [9, 9],
        });
        wpMarkers.push(L.marker(wp, { icon }).addTo(osmMap));
      });
    }

    const curPos = lastKnownPos || DEFAULT_COORDS;
    if (wps.length) {
      targetVectorLine.setLatLngs([curPos, ...wps.slice(g.active_wp_idx || 0)]);
    } else {
      targetVectorLine.setLatLngs([]);
    }
  }

  if (driveMode === "route_plan" && wps.length) {
    els.targetHud.classList.remove("hidden");
    setText(els.tgtStatus, g.auto_running ? "AUTO RUN" : "TARGET");
    const dText = g.target_dist_m !== null && g.target_dist_m !== undefined ? `${g.target_dist_m}m` : "--";
    const bText = g.target_bearing_deg !== null && g.target_bearing_deg !== undefined ? `${g.target_bearing_deg}°` : "--";
    setText(els.tgtDist, dText);
    setText(els.tgtBrg, bText);
    setText(els.tgtErr, g.heading_error_deg !== null && g.heading_error_deg !== undefined ? `${g.heading_error_deg}°` : "--");
    setText(els.estHdg, g.heading_locked ? `${g.est_heading_deg}°` : "UNALIGNED");
    setText(els.hudTgt, `${dText} @ ${bText}`);
  } else {
    els.targetHud.classList.add("hidden");
    setText(els.hudTgt, "NONE");
  }
}

function renderMissionPlanner(g) {
  const hw = g.subsystems_state || {};
  const loraOn = hw.lora_tx !== false;
  setText(els.mwLoraChip, loraOn ? "LORA: ON" : "LORA: SILENT");
  setClass(els.mwLoraChip, `state-chip ${loraOn ? "chip-ok" : "chip-warn"}`);

  const rpiOn = Boolean(hw.rpi_cam);
  setText(els.mwRpiChip, rpiOn ? "RPi5+CAM: ON" : "RPi5+CAM: OFF");
  setClass(els.mwRpiChip, `state-chip ${rpiOn ? "chip-ok" : "chip-warn"}`);

  const dropped = Boolean(hw.payload_dropped);
  setText(els.mwDropChip, dropped ? "TIM2: DROPPED" : "TIM2: READY");
  setClass(els.mwDropChip, `state-chip ${dropped ? "chip-err" : "chip-ok"}`);

  const msList = g.milestones || [];
  latestMilestones = msList;
  const sig = JSON.stringify({ ms: msList, active: g.active_wp_idx, run: g.auto_running });
  if (sig === lastMilestonesSig) return;
  lastMilestonesSig = sig;

  if (els.missionList.contains(document.activeElement) && document.activeElement.tagName === "INPUT") {
    return;
  }

  els.missionList.textContent = "";
  if (!msList.length) {
    const note = document.createElement("div");
    note.className = "empty-note";
    note.textContent = "Click anywhere on TAC-MAP (in ROUTE PLAN mode) to add milestones.";
    els.missionList.appendChild(note);
    return;
  }

  const frag = document.createDocumentFragment();
  msList.forEach((ms, idx) => {
    const card = document.createElement("div");
    card.className = "ms-card";
    if (ms.reached) card.classList.add("reached-ms");
    else if (g.auto_running && idx === g.active_wp_idx) card.classList.add("active-ms");

    const top = document.createElement("div");
    top.className = "ms-top";

    const idxSpan = document.createElement("span");
    idxSpan.className = "ms-idx";
    idxSpan.textContent = `#${idx + 1}`;

    const nameIn = document.createElement("input");
    nameIn.className = "ms-name";
    nameIn.value = ms.name || `MS-${idx + 1}`;
    nameIn.addEventListener("change", () => sendControl({ action: "update_milestone", index: idx, name: nameIn.value }));

    const spdLbl = document.createElement("label");
    spdLbl.className = "ms-num-lbl";
    spdLbl.textContent = "KM/H ";
    const spdIn = document.createElement("input");
    spdIn.type = "number";
    spdIn.className = "ms-num";
    spdIn.min = "5";
    spdIn.max = "200";
    spdIn.value = String(ms.speed_kmh ?? 80);
    spdIn.addEventListener("change", () => sendControl({ action: "update_milestone", index: idx, speed_kmh: Number(spdIn.value) }));
    spdLbl.appendChild(spdIn);

    const holdLbl = document.createElement("label");
    holdLbl.className = "ms-num-lbl";
    holdLbl.textContent = "HOLD(s) ";
    const holdIn = document.createElement("input");
    holdIn.type = "number";
    holdIn.className = "ms-num";
    holdIn.min = "0";
    holdIn.max = "300";
    holdIn.value = String(ms.hold_s ?? 0);
    holdIn.addEventListener("change", () => sendControl({ action: "update_milestone", index: idx, hold_s: Number(holdIn.value) }));
    holdLbl.appendChild(holdIn);

    const coords = document.createElement("span");
    coords.className = "ms-coords";
    coords.textContent = `${ms.lat.toFixed(5)}, ${ms.lon.toFixed(5)}`;

    const delBtn = document.createElement("button");
    delBtn.className = "btn-mini";
    delBtn.textContent = "×";
    delBtn.title = "Delete milestone";
    delBtn.addEventListener("click", () => sendControl({ action: "delete_milestone", index: idx }));

    top.append(idxSpan, nameIn, spdLbl, holdLbl, coords, delBtn);

    const acts = document.createElement("div");
    acts.className = "ms-actions";
    const curSet = new Set(ms.actions || []);
    for (const spec of ACTION_SPECS) {
      const chip = document.createElement("button");
      chip.className = `act-chip ${curSet.has(spec.id) ? "on" : ""}`;
      chip.textContent = spec.label;
      chip.addEventListener("click", () => {
        const next = new Set(ms.actions || []);
        if (next.has(spec.id)) next.delete(spec.id);
        else next.add(spec.id);
        sendControl({ action: "update_milestone", index: idx, actions: Array.from(next) });
      });
      acts.appendChild(chip);
    }

    card.append(top, acts);
    frag.appendChild(card);
  });
  els.missionList.appendChild(frag);
}

function updateOsmPosition(lat, lon, hasFix, headingDeg, headingLocked, headingSource) {
  const normDeg = ((headingDeg % 360) + 360) % 360;
  if (renderedHeadingDeg === null) {
    renderedHeadingDeg = normDeg;
  } else {
    const curMod = ((renderedHeadingDeg % 360) + 360) % 360;
    const shortestDelta = ((normDeg - curMod + 540) % 360) - 180;
    renderedHeadingDeg += shortestDelta;
  }

  const rotStr = `rotate(${renderedHeadingDeg.toFixed(1)}deg)`;
  const arrowEl = document.getElementById("ugv-arrow-el");
  if (arrowEl) {
    arrowEl.classList.toggle("no-fix", !hasFix);
    if (arrowEl.style.transform !== rotStr) arrowEl.style.transform = rotStr;
  }
  if (els.hdgBoxArrow && els.hdgBoxVal && els.headingBox && els.hdgSrcTag) {
    if (els.hdgBoxArrow.style.transform !== rotStr) els.hdgBoxArrow.style.transform = rotStr;
    setText(els.hdgBoxVal, `${String(Math.round(normDeg) % 360).padStart(3, "0")}°`);
    els.headingBox.classList.toggle("locked", headingLocked);
    setText(els.hdgSrcTag, headingSource);
  }

  if (!osmMap || !ugvMarker || !ugvTrackLine) return;
  if (lat === null || lat === undefined || lon === null || lon === undefined) return;

  lastKnownPos = [lat, lon];
  ugvMarker.setLatLng(lastKnownPos);

  const last = gpsTrack[gpsTrack.length - 1];
  if (!last || last.lat !== lat || last.lon !== lon) {
    gpsTrack.push({ lat, lon, rssi: latestRssi, snr: latestSnr });
    if (gpsTrack.length > MAX_GPS_POINTS) gpsTrack.shift();
    renderTrackOverlay();
  }

  if (followUgv) {
    osmMap.panTo(lastKnownPos, { animate: true, duration: 0.25 });
  }
}

function resetMapTrack() {
  gpsTrack = [];
  lastKnownPos = null;
  renderedHeadingDeg = null;
  lastMilestonesSig = "";
  lastWpSig = "";
  if (ugvTrackLine) ugvTrackLine.setLatLngs([]);
  if (rfHeatGroup) rfHeatGroup.clearLayers();
  if (homeMarker && osmMap) {
    osmMap.removeLayer(homeMarker);
    homeMarker = null;
  }
  if (geofenceCircle && osmMap) {
    osmMap.removeLayer(geofenceCircle);
    geofenceCircle = null;
  }
}

function showError(msg) {
  if (!msg) {
    els.errorBanner.classList.add("hidden");
    setText(els.errorBanner, "");
    return;
  }
  setText(els.errorBanner, msg);
  els.errorBanner.classList.remove("hidden");
}

function updateModeControls() {
  const mode = els.modeSelect.value;
  els.serialControls.classList.toggle("hidden", mode !== "serial");
  els.udpControls.classList.toggle("hidden", mode !== "udp");
}

async function loadPorts() {
  try {
    const res = await fetch("/api/ports");
    const data = await res.json();
    els.portSelect.textContent = "";
    if (!data.pyserial) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "pyserial missing";
      els.portSelect.appendChild(opt);
      return;
    }
    if (!data.ports.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No serial ports";
      els.portSelect.appendChild(opt);
      return;
    }
    for (const p of data.ports) {
      const opt = document.createElement("option");
      opt.value = p.device;
      opt.textContent = p.description ? `${p.device} (${p.description})` : p.device;
      els.portSelect.appendChild(opt);
    }
  } catch (err) {
    showError(`Failed to query ports: ${err}`);
  }
}

async function connectSource() {
  showError("");
  const mode = els.modeSelect.value;
  const payload = { mode };
  if (mode === "serial") {
    payload.port = els.portSelect.value;
    payload.baudrate = Number(els.baudSelect.value);
  } else if (mode === "udp") {
    payload.udp_port = Number(els.udpPortInput.value);
  }

  imuRing.clear();
  rfRing.clear();
  latRing.clear();
  allLogs = [];
  pendingLogQueue = [];
  for (const t of TAG_LIST) logCounts[t] = 0;
  updateFilterCounters();
  resetMapTrack();
  scheduleRender(DIRTY_LOGS_FULL | DIRTY_CHARTS);

  const res = await fetch("/api/connect", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok || !data.ok) {
    showError(data.error || "Connection failed");
  }
}

async function disconnectSource() {
  showError("");
  await fetch("/api/disconnect", { method: "POST" });
}

/* ---- Main Coalesced State Renderer ---- */
function ingestStateSamples(s) {
  if (!s) return;
  if (s.accel?.updated_ts && s.accel.updated_ts !== imuRing.lastTs) {
    imuRing.push4(s.accel.x ?? 0, s.accel.y ?? 0, s.accel.z ?? 0, s.accel.updated_ts);
    dirtyMask |= DIRTY_CHARTS;
  }
  const r = s.radio || {};
  if (r.updated_ts) {
    if (r.rssi_dbm !== null && r.rssi_dbm !== undefined && r.updated_ts !== rfRing.lastTs) {
      rfRing.push3(Number(r.rssi_dbm), Number(r.snr_db ?? 0), r.updated_ts);
      dirtyMask |= DIRTY_CHARTS;
    }
    if (r.latency_ms !== null && r.latency_ms !== undefined && r.updated_ts !== latRing.lastTs) {
      latRing.push2(Number(r.latency_ms), r.updated_ts);
      dirtyMask |= DIRTY_CHARTS;
    }
  }
  if (bboxOverlayEnabled && s.video?.meta?.frame_id !== lastDrawnBboxFrame) {
    dirtyMask |= DIRTY_BBOX;
  }
}

function renderState(s) {
  let dotCls = "status-led";
  if (s.connected) dotCls += s.source === "demo" ? " demo" : " online";
  setClass(els.statusDot, dotCls);
  els.disconnectBtn.disabled = !s.connected;
  els.demoFaultRow.classList.toggle("hidden", s.source !== "demo");
  setText(els.postBanner, s.post_status || "POST: WAITING");
  setText(els.linkMode, (s.radio && s.radio.link_mode) || s.source.toUpperCase());
  setText(els.pktCount, String(s.packets_rx || 0));
  lastRxTs = s.last_rx_ts || 0;

  // Compact topbar device counter badge
  const subs = s.subsystems || {};
  const subKeys = Object.keys(subs);
  let okCount = 0;
  for (let i = 0; i < subKeys.length; i++) {
    if (subs[subKeys[i]].status === "OK") okCount += 1;
  }
  setText(els.devBadgeCnt, `${okCount}/${subKeys.length}`);

  // RFBP FSM badge & Loss %
  const r = s.radio || {};
  const fsm = r.fsm || "IDLE";
  setText(els.rfbpFsmChip, fsm);
  setClass(
    els.rfbpFsmChip,
    "state-chip " + (fsm === "ACTIVE" ? "chip-ok" : fsm === "FAILSAFE" || fsm === "ERROR" ? "chip-err" : "chip-warn")
  );
  setText(els.rfLossVal, `${Number(r.packet_loss_pct || 0).toFixed(1)}%`);

  // IMU & Horizon (Roll/Pitch)
  const ax = s.accel?.x ?? 0;
  const ay = s.accel?.y ?? 0;
  const az = s.accel?.z ?? 0;
  const roll = Number(s.accel?.roll_deg ?? 0);
  const pitch = Number(s.accel?.pitch_deg ?? 0);
  setText(els.axVal, ax);
  setText(els.ayVal, ay);
  setText(els.azVal, az);
  setText(els.amagVal, Math.round(Math.hypot(ax, ay, az)));
  const rStr = `${roll >= 0 ? "+" : ""}${roll.toFixed(1)}°`;
  const pStr = `${pitch >= 0 ? "+" : ""}${pitch.toFixed(1)}°`;
  setText(els.hudRoll, rStr);
  setText(els.hudPitch, pStr);
  setText(els.tiltRp, `${rStr} / ${pStr}`);

  const pitchShift = Math.max(-18, Math.min(18, pitch * 0.6));
  const hzTf = `translate(60,${(35 + pitchShift).toFixed(1)}) rotate(${(-roll).toFixed(1)})`;
  if (els.horizonBar.getAttribute("transform") !== hzTf) {
    els.horizonBar.setAttribute("transform", hzTf);
  }
  const hzWrap = els.horizonBar.closest(".horizon-wrap");
  if (hzWrap) hzWrap.classList.toggle("warn-tilt", Math.abs(roll) > 25 || Math.abs(pitch) > 25);

  // RF & Latency
  latestRssi = r.rssi_dbm !== null && r.rssi_dbm !== undefined ? Number(r.rssi_dbm) : null;
  latestSnr = r.snr_db !== null && r.snr_db !== undefined ? Number(r.snr_db) : null;
  const rssiTxt = latestRssi !== null ? latestRssi.toFixed(1) : "--";
  const snrTxt = latestSnr !== null ? latestSnr.toFixed(1) : "--";
  setText(els.rfRssiVal, rssiTxt);
  setText(els.rfSnrVal, snrTxt);
  setText(els.hudRssi, rssiTxt);
  setText(els.hudSnr, snrTxt);
  setText(
    els.radioJitter,
    r.jitter_ms !== null && r.jitter_ms !== undefined ? `J:${Number(r.jitter_ms).toFixed(1)}ms` : "J:--"
  );

  if (latRing.size > 0) {
    let sum = 0;
    let maxV = 0;
    let lastV = 0;
    for (let i = 0; i < latRing.size; i++) {
      const v = latRing.at(i, 0);
      sum += v;
      if (v > maxV) maxV = v;
      lastV = v;
    }
    const cur = lastV.toFixed(0);
    setText(els.latCurVal, cur);
    setText(els.hudLat, cur);
    setText(els.latAvgVal, (sum / latRing.size).toFixed(0));
    setText(els.latMaxVal, maxV.toFixed(0));
  } else {
    setText(els.latCurVal, "--");
    setText(els.hudLat, "--");
    setText(els.latAvgVal, "--");
    setText(els.latMaxVal, "--");
  }

  // GPS & HOME
  const g = s.gps || {};
  const hasFix = g.fix === "A";
  setText(els.gpsFixBadge, hasFix ? "FIX" : "NO FIX");
  setClass(els.gpsFixBadge, `state-chip ${hasFix ? "chip-ok" : "chip-warn"}`);
  setText(els.gpsLat, g.lat !== null && g.lat !== undefined ? g.lat.toFixed(6) : "--");
  setText(els.gpsLon, g.lon !== null && g.lon !== undefined ? g.lon.toFixed(6) : "--");
  const spdStr = Number(g.speed_kmh || 0).toFixed(1);
  setText(els.gpsSpeed, `${spdStr} km/h`);
  setText(els.hudSpd, spdStr);
  const altStr = g.altitude_m !== null && g.altitude_m !== undefined ? `${g.altitude_m}m` : "--";
  setText(els.gpsSats, `${g.satellites || 0} / ${altStr}`);
  setText(els.gpsUtc, g.utc || "--");

  const headingDeg =
    s.source === "demo"
      ? (s.guidance?.est_heading_deg ?? 0)
      : (hasFix && g.speed_kmh > 0.5 ? (g.course_deg ?? 0) : (s.guidance?.est_heading_deg ?? 0));
  const headingLocked = s.source === "demo" ? Boolean(s.guidance?.heading_locked) : Boolean(hasFix && g.speed_kmh > 0.5);
  const headingSource = s.source === "demo" ? (headingLocked ? "EST" : "UNAL") : (headingLocked ? "COG" : "UNAL");
  updateOsmPosition(hasFix ? g.lat : null, hasFix ? g.lon : null, hasFix, headingDeg, headingLocked, headingSource);
  updateHomeMarker(s.home);

  // Encoders & Odometer
  const drv = s.drive || {};
  const odo = Number(drv.odometer_m || 0);
  const odoStr = odo >= 1000 ? `${(odo / 1000).toFixed(2)}km` : `${odo.toFixed(1)}m`;
  setText(els.encSpd, `${Number(drv.left_kmh || 0).toFixed(1)} / ${Number(drv.right_kmh || 0).toFixed(1)} km/h`);
  setText(els.encOdo, odoStr);
  setText(els.hudOdo, odoStr);
  const isStall = Boolean(drv.stall_left || drv.stall_right);
  setText(els.encStall, isStall ? "STALL!" : "OK");
  setClass(els.encStall, isStall ? "err-txt" : "ok-txt");

  // Radar & Power
  const radarCount = s.radar?.packets ?? 0;
  setText(els.radarStatus, radarCount > 0 ? `${s.radar.last_bytes}B` : "OFF");
  setText(els.radarPkts, String(radarCount));

  const pw = s.power || {};
  els.powerSimBadge.classList.toggle("hidden", !pw.simulated);
  const vText = pw.voltage_v !== null && pw.voltage_v !== undefined ? `${pw.voltage_v.toFixed(1)}V` : "--V";
  const aText = pw.current_a !== null && pw.current_a !== undefined ? `${pw.current_a.toFixed(1)}A` : "--A";
  const pctText = pw.pct_est !== null && pw.pct_est !== undefined ? `${Math.round(pw.pct_est)}%` : "--%";
  const mahText = `${Math.round(Number(pw.mah_used || 0))}mAh`;
  setText(els.powerVolt, vText);
  setText(els.powerCurr, aText);
  setText(els.powerMah, mahText);
  setText(els.powerPct, pctText);
  setText(els.hudPwr, `${vText} ${aText} (${pctText})`);

  updateGuidanceUi(s.guidance);
  updateRecorderUi(s.recorder);
  renderVideoState(s.video);
  renderAlerts(s.alerts);
  if (devicesOpen) {
    renderDevicesWindow(s);
  }
}

/* ---- Video & Hailo-8 Vision Pipeline Controls ---- */
function updateCamModeInputs() {
  const mode = els.camModeSelect.value;
  els.camPortInput.classList.toggle("hidden", mode !== "udp");
  els.camUrlInput.classList.toggle("hidden", mode !== "url");
}

async function connectVideo(overridePayload = null) {
  showError("");
  const payload = overridePayload || {
    mode: els.camModeSelect.value || "udp",
    port: Number(els.camPortInput.value || 1221),
    url: els.camUrlInput.value.trim(),
    meta_port: Number(els.camMetaPortInput.value || 1222),
  };
  const res = await fetch("/api/video/connect", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok || !data.ok) {
    showError(data.error || "Video connection failed");
  }
  if (data.video) {
    if (latestState) latestState.video = data.video;
    renderVideoState(data.video);
    if (devicesOpen && latestState) renderDevicesWindow(latestState);
  }
}

async function disconnectVideo() {
  showError("");
  const res = await fetch("/api/video/disconnect", { method: "POST" });
  const data = await res.json();
  if (data.video) {
    if (latestState) latestState.video = data.video;
    renderVideoState(data.video);
    if (devicesOpen && latestState) renderDevicesWindow(latestState);
  }
}

function renderVideoState(v) {
  if (!v) return;
  latestVideoRunning = Boolean(v.running);
  if (v.sender_ip) latestSenderIp = v.sender_ip;
  const rc = v.repo_config || {};
  const net = rc.network || {};
  const vid = rc.video || {};
  const m = v.meta || {};

  if (!videoConfigHydrated && net.port) {
    videoConfigHydrated = true;
    els.camPortInput.value = String(v.listen_port || net.port || 1221);
    els.camMetaPortInput.value = String(v.meta_port || (rc.metadata && rc.metadata.port) || 1222);
    if (net.output_url) els.camUrlInput.value = net.output_url;
    if (v.mode === "url" || v.mode === "test" || v.mode === "udp") {
      els.camModeSelect.value = v.mode;
      updateCamModeInputs();
    }
  }

  const rawSt = v.status || "STANDBY";
  const isDaemonFallback = rawSt === "LIVE" && m.active && m.stream_active === false;
  const badgeTxt = isDaemonFallback ? "FALLBACK" : rawSt;
  setText(els.videoStatusBadge, badgeTxt);
  setClass(
    els.videoStatusBadge,
    "state-chip " + (rawSt === "LIVE" && !isDaemonFallback ? "chip-ok" : rawSt === "ERROR" ? "chip-err" : "chip-warn")
  );

  setText(els.camToggleBtn, v.running ? "STOP" : "LINK");
  setClass(els.camToggleBtn, `btn-mini ${v.running ? "btn-halt" : "btn-go"}`);

  const w = v.width || vid.width || 640;
  const h = v.height || vid.height || 360;
  const tfps = v.target_fps || vid.fps || 30;
  if (rawSt === "LIVE") {
    const fpsStr = Number(v.fps_rx || 0).toFixed(1);
    const kbpsStr = String(Math.round(Number(v.kbps_rx || 0)));
    setText(
      els.camSpecMeta,
      `${w}x${h} · ${fpsStr}fps${v.kbps_rx ? ` · ${kbpsStr}kbps` : ""}${v.sender_ip ? ` · ${v.sender_ip}` : ""}`
    );
    setText(els.hudVidFps, fpsStr);
    setText(els.hudVidKbps, v.kbps_rx ? kbpsStr : "--");
  } else {
    const protoLabel = v.mode === "url" ? "RTSP/SRT" : v.mode === "test" ? "TEST" : `H.264/TS · :${v.listen_port || 1221}`;
    setText(els.camSpecMeta, `${w}x${h}@${tfps} · ${protoLabel}`);
    setText(els.hudVidFps, "--");
    setText(els.hudVidKbps, "--");
  }

  const localIp = rc.local_ip || "127.0.0.1";
  const cfgTarget = net.output_url || `${net.ip || "?"}:${net.port || 1221}`;
  setText(
    els.camCfgDiag,
    rc.ip_mismatch ? `IP MISMATCH! MAC: ${localIp} | RPi5 config.json: ${cfgTarget}` : `MAC: ${localIp} | REPO: ${cfgTarget}`
  );
  els.camCfgDiag.classList.toggle("warn", Boolean(rc.ip_mismatch));

  // Center-depth rangefinder reticle & Hailo-8 HUD info
  if (m.active) {
    if (m.center_depth !== null && m.center_depth !== undefined && m.stream_active !== false) {
      setText(els.hudDepthVal, `${Number(m.center_depth).toFixed(2)}m`);
      els.camDepthReticle.classList.remove("hidden");
    } else {
      els.camDepthReticle.classList.add("hidden");
    }

    if (m.stream_active === false) {
      setText(els.hudAiInfo, "NO CAM (FALLBACK)");
    } else {
      const task = (m.task || "AI").toUpperCase();
      const inf = m.infer_ms !== null && m.infer_ms !== undefined ? `${m.infer_ms}ms` : "--";
      const dep = m.center_depth !== null && m.center_depth !== undefined ? ` · D:${m.center_depth}m` : "";
      const trkLen = Array.isArray(m.tracks) ? m.tracks.length : 0;
      setText(els.hudAiInfo, `${task} ${inf}${dep} · TRK:${trkLen}`);
    }

    const tracks = Array.isArray(m.tracks) ? m.tracks : [];
    const trkSig = tracks.slice(0, 6).map((t) => `${t.id}:${t.label}:${t.conf}:${t.depth}`).join("|");
    if (tracks.length > 0 && rawSt === "LIVE") {
      if (trkSig !== lastTracksSig) {
        lastTracksSig = trkSig;
        els.camTracksBar.textContent = "";
        const frag = document.createDocumentFragment();
        for (const t of tracks.slice(0, 6)) {
          const chip = document.createElement("span");
          chip.className = "cam-track-chip";
          const confPct = Math.round(Number(t.conf || 0) * 100);
          const dTxt = t.depth !== null && t.depth !== undefined ? ` ${t.depth}m` : "";
          chip.textContent = `#${t.id ?? "?"} ${t.label} ${confPct}%${dTxt}`;
          frag.appendChild(chip);
        }
        els.camTracksBar.appendChild(frag);
      }
      els.camTracksBar.classList.remove("hidden");
    } else {
      lastTracksSig = "";
      els.camTracksBar.classList.add("hidden");
    }
  } else {
    setText(els.hudAiInfo, `NO META :${v.meta_port || 1222}`);
    els.camDepthReticle.classList.add("hidden");
    els.camTracksBar.classList.add("hidden");
    lastTracksSig = "";
  }

  if (rawSt === "LIVE") {
    if (attachedVideoSession !== v.session_id) {
      attachedVideoSession = v.session_id;
      els.videoStreamImg.src = `/api/video?s=${v.session_id}&t=${Date.now()}`;
    }
    els.videoStreamImg.classList.remove("hidden");
    els.camStandby.classList.add("hidden");
  } else {
    els.videoStreamImg.classList.add("hidden");
    if (!v.running && attachedVideoSession !== null) {
      attachedVideoSession = null;
      els.videoStreamImg.removeAttribute("src");
    }
    els.camStandby.classList.remove("hidden");
    let mainTxt = `EO CHANNEL STANDBY — UDP :${v.listen_port || 1221} (${w}x${h}@${tfps})`;
    let subTxt = "Click LINK to listen for RPi5 H.264/MPEG-TS, or SRC -> TEST";
    let subWarn = false;

    if (rawSt === "WAITING") {
      mainTxt = `LISTENING ${v.source_url} — WAITING FOR RPi5 FRAMES...`;
      if (rc.ip_mismatch && v.mode === "udp") {
        subTxt = `WARN: vision_system/config.json -> ${cfgTarget}, this Mac is ${localIp} (set RPi5 --output udp://${localIp}:${v.listen_port})`;
        subWarn = true;
      } else if (v.mode === "udp") {
        subTxt = `RPi5 cmd: ./build/streamer --daemon --output udp://${localIp}:${v.listen_port}?pkt_size=1316`;
      } else {
        subTxt = `Connecting FFmpeg to ${v.source_url}...`;
      }
    } else if (rawSt === "STALE") {
      mainTxt = `EO SIGNAL LOST (${v.sender_ip || v.source_url}) — RECONNECTING...`;
      subTxt = `Decoded ${v.frames_rx || 0} frames before drop. Listening on ${v.source_url}`;
      subWarn = true;
    } else if (rawSt === "ERROR") {
      mainTxt = "VIDEO BRIDGE ERROR";
      subTxt = v.last_error || "Failed to initialize video receiver";
      subWarn = true;
    }

    setText(els.camStandbyMain, mainTxt);
    setText(els.camStandbySub, subTxt);
    els.camStandbySub.classList.toggle("hidden", !subTxt);
    els.camStandbySub.classList.toggle("warn", subWarn);
  }
}

function drawBboxOverlay() {
  bboxSlot.clear();
  if (!bboxOverlayEnabled || !latestState?.video) return;
  const v = latestState.video;
  const m = v.meta;
  if (!m || !m.active || !Array.isArray(m.tracks) || !m.tracks.length) return;
  lastDrawnBboxFrame = m.frame_id ?? -1;

  const srcW = v.width || 640;
  const srcH = v.height || 360;
  const cw = bboxSlot.w;
  const ch = bboxSlot.h;
  const scale = Math.min(cw / srcW, ch / srcH);
  const ox = (cw - srcW * scale) * 0.5;
  const oy = (ch - srcH * scale) * 0.5;

  const ctx = bboxSlot.ctx;
  ctx.lineWidth = 1.5;
  ctx.font = "10px monospace";

  for (const t of m.tracks) {
    if (!Array.isArray(t.bbox) || t.bbox.length !== 4) continue;
    const x1 = ox + t.bbox[0] * scale;
    const y1 = oy + t.bbox[1] * scale;
    const bw = Math.max(4, (t.bbox[2] - t.bbox[0]) * scale);
    const bh = Math.max(4, (t.bbox[3] - t.bbox[1]) * scale);

    ctx.strokeStyle = t.has_mask ? "#4cc36b" : "#5499e0";
    ctx.strokeRect(x1, y1, bw, bh);

    const lbl = `#${t.id ?? "?"} ${t.label} ${Math.round((t.conf || 0) * 100)}%${t.depth !== null && t.depth !== undefined ? ` ${t.depth}m` : ""}`;
    const tw = ctx.measureText(lbl).width + 8;
    const ly = Math.max(13, y1 - 3);
    ctx.fillStyle = "rgba(9, 10, 12, 0.85)";
    ctx.fillRect(x1, ly - 11, tw, 13);
    ctx.fillStyle = "#e6ebf3";
    ctx.fillText(lbl, x1 + 4, ly - 1);
  }
}

/* ---- Dedicated Tactical Device & System Status Window ---- */
function toggleDevicesWindow(open) {
  devicesOpen = open;
  els.devicesWindow.classList.toggle("hidden", !open);
  els.devicesOpenBtn.classList.toggle("active", open);
  if (open && latestState) {
    renderDevicesWindow(latestState);
  }
}

function renderDevicesWindow(s) {
  const v = s.video || {};
  const rc = v.repo_config || {};
  const net = rc.network || {};
  const st = rc.stereo || {};
  const yl = rc.yolo || {};
  const mtx = rc.mediamtx || {};
  const m = v.meta || {};
  const eng = s.engine || {};

  // Header status pills
  const subs = s.subsystems || {};
  const names = Object.keys(subs);
  let okCnt = 0;
  let failCnt = 0;
  for (const k of names) {
    if (subs[k].status === "OK") okCnt += 1;
    else if (subs[k].status === "FAIL") failCnt += 1;
  }
  setText(els.dmStmChip, `STM32: ${okCnt}/${names.length}`);
  setClass(els.dmStmChip, `state-chip ${failCnt > 0 ? "chip-err" : okCnt > 0 ? "chip-ok" : "chip-warn"}`);

  const vState = v.status === "LIVE" && m.active && m.stream_active === false ? "FALLBACK" : (v.status || "STANDBY");
  setText(els.dmRpiChip, `RPi5: ${vState}`);
  setClass(els.dmRpiChip, `state-chip ${vState === "LIVE" ? "chip-ok" : vState === "ERROR" ? "chip-err" : "chip-warn"}`);
  setText(els.devVidState, vState);
  setClass(els.devVidState, `state-chip ${vState === "LIVE" ? "chip-ok" : vState === "ERROR" ? "chip-err" : "chip-warn"}`);

  setText(els.dmCppChip, eng.native_cpp ? "C++20 CORE" : "PY FALLBACK");
  setClass(els.dmCppChip, `state-chip ${eng.native_cpp ? "chip-ok" : "chip-warn"}`);

  // Column 1: RPi5 Vision Pipeline
  setText(els.devVidTransport, `${(v.mode || "off").toUpperCase()} · ${v.source_url || "--"}`);
  setText(els.devVidRate, `${Number(v.fps_rx || 0).toFixed(1)} / ${v.target_fps || 30} fps · ${Math.round(v.kbps_rx || 0)} kbps`);
  setText(els.devVidSender, `${v.sender_ip || "--"} (${v.udp_packets || 0} pkts / ${v.frames_rx || 0} f)`);
  setText(
    els.devStereoCfg,
    `${st.enabled ? "ON" : "OFF"} · EYE: ${(st.stream_eye || "left").toUpperCase()} (:${st.port0 || 5000}/:${st.port1 || 5001})`
  );
  const c0 = m.cam0_fps !== null && m.cam0_fps !== undefined ? `${m.cam0_fps}fps` : "--";
  const c1 = m.cam1_fps !== null && m.cam1_fps !== undefined ? `${m.cam1_fps}fps` : "--";
  setText(els.devStereoFps, `CAM0 ${c0} · CAM1 ${c1}`);
  setText(els.devHailoTask, `${m.backend || yl.backend || "auto"} · ${(m.task || yl.task || "seg").toUpperCase()}`);
  const dVal = m.center_depth !== null && m.center_depth !== undefined ? `${m.center_depth}m` : (yl.enable_depth ? "WAIT" : "OFF");
  const infVal = m.infer_ms !== null && m.infer_ms !== undefined ? `${m.infer_ms}ms` : "--";
  setText(els.devHailoPerf, `INF ${infVal} · D:${dVal} · TRK:${Array.isArray(m.tracks) ? m.tracks.length : 0}`);
  setText(
    els.devIpcMtx,
    `3-Slot SHM · MTX ${mtx.present ? `RTSP:${mtx.rtsp_port} SRT:${mtx.srt_port}` : "NONE"}`
  );
  setText(els.devNetAudit, `${rc.local_ip || "?"} vs ${net.ip || "?"}:${net.port || 1221}${rc.ip_mismatch ? " (MISMATCH)" : " (OK)"}`);
  els.devNetAudit.classList.toggle("warn-txt", Boolean(rc.ip_mismatch));
  setText(
    els.devMetaAudit,
    m.active
      ? `LIVE (${m.sender_ip || "?"} · ${m.packets} pkts)`
      : `WAIT :${v.meta_port || 1222}${rc.meta_ip_local_only ? " (RPi5 cfg=127.0.0.1)" : ""}`
  );
  els.devMetaAudit.classList.toggle("warn-txt", !m.active && Boolean(rc.meta_ip_local_only));

  // Column 2: STM32H562 Bus + POST Grid
  setText(els.subsysCount, String(names.length));
  setText(els.devPostSummary, s.post_status || "POST: WAITING");
  setClass(els.devPostSummary, `state-chip ${failCnt > 0 ? "chip-err" : okCnt > 0 ? "chip-ok" : "chip-warn"}`);

  const ac = s.accel || {};
  setText(els.devImuInfo, `${ac.chip_addr || "0x6A"}/${ac.chip_id || "0x6C"} · R:${ac.roll_deg ?? 0}° P:${ac.pitch_deg ?? 0}°`);
  const pw = s.power || {};
  setText(
    els.devPwrInfo,
    `${pw.voltage_v !== null && pw.voltage_v !== undefined ? pw.voltage_v.toFixed(1) + "V" : "--"} ${pw.current_a !== null && pw.current_a !== undefined ? pw.current_a.toFixed(1) + "A" : "--"} · ${Math.round(pw.mah_used || 0)}mAh (${pw.pct_est ?? "--"}%)`
  );
  const drv = s.drive || {};
  setText(
    els.devEncInfo,
    `L:${drv.left_kmh ?? 0} R:${drv.right_kmh ?? 0} km/h · ODO ${drv.odometer_m ?? 0}m${drv.stall_left || drv.stall_right ? " STALL!" : ""}`
  );
  const g = s.gps || {};
  setText(els.devGnssRadar, `GNSS ${g.fix || "V"} (${g.satellites || 0}sat ${g.baud || "--"}) · RADAR ${s.radar?.packets || 0}pkts`);
  const r = s.radio || {};
  setText(
    els.devRfInfo,
    `${r.fsm || "IDLE"} · ${r.rssi_dbm ?? "--"}dBm / ${r.snr_db ?? "--"}dB · LOSS ${Number(r.packet_loss_pct || 0).toFixed(1)}%`
  );
  const hw = s.guidance?.subsystems_state || {};
  setText(
    els.devHwBus,
    `LORA:${hw.lora_tx !== false ? "ON" : "SILENT"} · RPi5:${hw.rpi_cam ? "ON" : "OFF"} · DROP:${hw.payload_dropped ? "DONE" : "RDY"}`
  );

  renderSubsystemsList(subs);

  // Column 3: Ground Control Station & C++20 Core
  setText(els.devCoreBadge, eng.native_cpp ? "C++20 ACTIVE" : "PYTHON");
  setClass(els.devCoreBadge, `state-chip ${eng.native_cpp ? "chip-ok" : "chip-warn"}`);
  setText(els.devCoreVer, eng.version || "Python Fallback");
  setText(els.devCoreLib, eng.library || "not compiled");
  setText(els.devCoreCalls, `${eng.calls_parse || 0} / ${eng.calls_guidance || 0} / ${eng.calls_alerts || 0}`);
  setText(els.devCoreLat, `${eng.parse_us ?? 0} µs / ${eng.guidance_us ?? 0} µs`);
  setText(els.devFfmpegSt, v.ffmpeg_available ? `READY (${v.mode || "off"}, ${v.frames_rx || 0} frames)` : "MISSING");
  setText(els.devPadSt, lastGamepadSent.connected ? `ON (${lastGamepadSent.id.slice(0, 26)})` : "OFF");
  const rec = s.recorder || {};
  setText(els.devRecSt, rec.active ? `REC ${rec.file} (${rec.records || 0})` : "IDLE");
  const totalOps = _domWrites + _domSkips;
  const skipPct = totalOps > 0 ? Math.round((_domSkips / totalOps) * 100) : 0;
  setText(els.devJsPerf, `rAF + TypedRing · DOM skip ${skipPct}%`);
}

function renderSubsystemsList(subsystems) {
  const sig = JSON.stringify(subsystems);
  if (sig === lastSubsysSig) return;
  lastSubsysSig = sig;

  const names = Object.keys(subsystems);
  els.subsysGrid.textContent = "";
  if (!names.length) {
    const note = document.createElement("div");
    note.className = "empty-note";
    note.textContent = "Waiting for STM32 POST diagnostics...";
    els.subsysGrid.appendChild(note);
    return;
  }

  const frag = document.createDocumentFragment();
  for (const name of names) {
    const info = subsystems[name];
    const row = document.createElement("div");
    row.className = "subsys-item";

    const left = document.createElement("span");
    left.textContent = name;

    const detail = document.createElement("span");
    detail.className = "subsys-detail";
    detail.title = info.detail;
    detail.textContent = info.detail;

    const badge = document.createElement("span");
    const st = info.status;
    badge.className = "state-chip " + (st === "OK" ? "chip-ok" : st === "WARN" ? "chip-warn" : "chip-err");
    badge.textContent = st;

    row.append(left, detail, badge);
    frag.appendChild(row);
  }
  els.subsysGrid.appendChild(frag);
}

/* ---- Incremental High-Speed Comms Log Console ---- */
function updateFilterCounters() {
  for (let i = 0; i < TAG_LIST.length; i++) {
    const tag = TAG_LIST[i];
    if (cntEls[tag]) setText(cntEls[tag], String(logCounts[tag]));
  }
}

function entryMatchesFilter(entry) {
  if (!enabledFilters.has(entry.tag)) return false;
  if (searchQueryLower) {
    return entry.text.toLowerCase().includes(searchQueryLower) || entry.tag.toLowerCase().includes(searchQueryLower);
  }
  return true;
}

function makeLogNode(entry) {
  const row = document.createElement("div");
  row.className = "log-line";
  const tagSpan = document.createElement("span");
  tagSpan.className = `log-tag log-tag-${entry.tag}`;
  tagSpan.textContent = `[${entry.tag}]`;
  const msgSpan = document.createElement("span");
  msgSpan.textContent = entry.text;
  row.append(tagSpan, msgSpan);
  return row;
}

function enqueueLogs(entries) {
  if (!entries || !entries.length) return;
  for (let i = 0; i < entries.length; i++) {
    const entry = entries[i];
    allLogs.push(entry);
    if (Object.prototype.hasOwnProperty.call(logCounts, entry.tag)) {
      logCounts[entry.tag] += 1;
    }
    if (allLogs.length > MAX_LOGS) allLogs.shift();
    pendingLogQueue.push(entry);
  }
  updateFilterCounters();
  scheduleRender(DIRTY_LOGS_INC);
}

function appendLogsIncremental(batch) {
  const frag = document.createDocumentFragment();
  let added = 0;
  for (let i = 0; i < batch.length; i++) {
    const entry = batch[i];
    if (!entryMatchesFilter(entry)) continue;
    frag.appendChild(makeLogNode(entry));
    added += 1;
  }
  if (!added) return;
  const consoleEl = els.logConsole;
  consoleEl.appendChild(frag);
  while (consoleEl.childElementCount > MAX_LOGS) {
    consoleEl.firstChild.remove();
  }
  visibleLogCount = consoleEl.childElementCount;
  setText(els.logVisCount, String(visibleLogCount));
  consoleEl.scrollTop = consoleEl.scrollHeight;
}

function rebuildLogs() {
  const consoleEl = els.logConsole;
  consoleEl.textContent = "";
  const frag = document.createDocumentFragment();
  let visible = 0;
  for (let i = 0; i < allLogs.length; i++) {
    const entry = allLogs[i];
    if (!entryMatchesFilter(entry)) continue;
    frag.appendChild(makeLogNode(entry));
    visible += 1;
  }
  visibleLogCount = visible;
  setText(els.logVisCount, String(visible));
  consoleEl.appendChild(frag);
  consoleEl.scrollTop = consoleEl.scrollHeight;
}

/* ---- Zero-Allocation Oscilloscope Charts ---- */
function drawGrid(ctx, w, h, rows = 4, cols = 6) {
  ctx.strokeStyle = "#181b21";
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let i = 1; i < rows; i++) {
    const y = Math.round((h / rows) * i) + 0.5;
    ctx.moveTo(0, y);
    ctx.lineTo(w, y);
  }
  for (let i = 1; i < cols; i++) {
    const x = Math.round((w / cols) * i) + 0.5;
    ctx.moveTo(x, 0);
    ctx.lineTo(x, h);
  }
  ctx.stroke();
}

function drawAxisLabels(ctx, w, h, topLabel, midLabel, botLabel) {
  ctx.fillStyle = "rgba(124, 133, 150, 0.85)";
  ctx.font = "9px monospace";
  ctx.textAlign = "left";
  ctx.fillText(topLabel, 4, 10);
  if (midLabel) ctx.fillText(midLabel, 4, Math.round(h / 2) + 3);
  ctx.fillText(botLabel, 4, h - 4);
}

function drawImuChart() {
  imuSlot.clear();
  const { ctx, w, h } = imuSlot;
  drawGrid(ctx, w, h, 4, 6);
  const n = imuRing.size;
  if (n < 2) {
    drawAxisLabels(ctx, w, h, detrendImu ? "Δ +MAX" : "+MAX", "0", detrendImu ? "Δ -MIN" : "-MIN");
    return;
  }

  let mx = 0, my = 0, mz = 0;
  if (detrendImu) {
    for (let i = 0; i < n; i++) {
      mx += imuRing.at(i, 0);
      my += imuRing.at(i, 1);
      mz += imuRing.at(i, 2);
    }
    mx /= n;
    my /= n;
    mz /= n;
  }

  let maxAbs = detrendImu ? 120 : 18000;
  for (let i = 0; i < n; i++) {
    const ax = Math.abs(imuRing.at(i, 0) - mx);
    const ay = Math.abs(imuRing.at(i, 1) - my);
    const az = Math.abs(imuRing.at(i, 2) - mz);
    if (ax > maxAbs) maxAbs = ax;
    if (ay > maxAbs) maxAbs = ay;
    if (az > maxAbs) maxAbs = az;
  }
  maxAbs *= 1.15;

  const mid = h * 0.5;
  const scaleY = (h * 0.44) / maxAbs;
  const stepX = w / (MAX_POINTS - 1);
  const colors = ["#e0524c", "#4cc36b", "#5499e0"];
  const means = [mx, my, mz];

  ctx.lineWidth = 1.4;
  for (let ch = 0; ch < 3; ch++) {
    ctx.strokeStyle = colors[ch];
    ctx.beginPath();
    const mean = means[ch];
    for (let i = 0; i < n; i++) {
      const px = i * stepX;
      const py = mid - (imuRing.at(i, ch) - mean) * scaleY;
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.stroke();
  }

  const lim = Math.round(maxAbs);
  drawAxisLabels(ctx, w, h, detrendImu ? `Δ+${lim}` : `+${lim}`, "0", detrendImu ? `Δ-${lim}` : `-${lim}`);
}

function drawRfChart() {
  rfSlot.clear();
  const { ctx, w, h } = rfSlot;
  drawGrid(ctx, w, h, 3, 4);

  const n = rfRing.size;
  const stepX = w / (MAX_POINTS - 1);
  if (n >= 2) {
    ctx.strokeStyle = "#d89b2b";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    for (let i = 0; i < n; i++) {
      const px = i * stepX;
      const norm = Math.max(0, Math.min(1, (rfRing.at(i, 0) + 120) / 80));
      const py = h - norm * (h - 10) - 5;
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.stroke();

    ctx.strokeStyle = "#4cc36b";
    ctx.lineWidth = 1.3;
    ctx.beginPath();
    for (let i = 0; i < n; i++) {
      const px = i * stepX;
      const norm = Math.max(0, Math.min(1, (rfRing.at(i, 1) + 15) / 30));
      const py = h - norm * (h - 10) - 5;
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.stroke();
  }

  drawAxisLabels(ctx, w, h, "-40 / +15", "", "-120 / -15");
}

function drawLatChart() {
  latSlot.clear();
  const { ctx, w, h } = latSlot;
  drawGrid(ctx, w, h, 3, 4);

  const n = latRing.size;
  let maxY = 300;
  for (let i = 0; i < n; i++) {
    const v = latRing.at(i, 0) * 1.15;
    if (v > maxY) maxY = v;
  }

  const warnY = h - (250 / maxY) * (h - 10) - 5;
  ctx.strokeStyle = "rgba(216, 155, 43, 0.4)";
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  ctx.moveTo(0, warnY);
  ctx.lineTo(w, warnY);
  ctx.stroke();
  ctx.setLineDash([]);

  if (n >= 2) {
    const stepX = w / (MAX_POINTS - 1);
    ctx.strokeStyle = "#5499e0";
    ctx.fillStyle = "rgba(84, 153, 224, 0.12)";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    let lastX = 0;
    for (let i = 0; i < n; i++) {
      const px = i * stepX;
      const py = h - (latRing.at(i, 0) / maxY) * (h - 10) - 5;
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
      lastX = px;
    }
    ctx.stroke();
    ctx.lineTo(lastX, h);
    ctx.lineTo(0, h);
    ctx.closePath();
    ctx.fill();
  }

  drawAxisLabels(ctx, w, h, `${Math.round(maxY)} ms`, "", "0 ms");
}

function drawAllCharts() {
  drawImuChart();
  drawRfChart();
  drawLatChart();
}

/* ---- SSE Stream Ingestion ---- */
function connectEventStream() {
  const es = new EventSource("/api/events");
  es.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "init") {
      allLogs = [];
      pendingLogQueue = [];
      for (const t of TAG_LIST) logCounts[t] = 0;
      const logs = msg.logs || [];
      for (let i = 0; i < logs.length; i++) {
        allLogs.push(logs[i]);
        if (Object.prototype.hasOwnProperty.call(logCounts, logs[i].tag)) {
          logCounts[logs[i].tag] += 1;
        }
      }
      updateFilterCounters();
      latestState = msg.state;
      ingestStateSamples(latestState);
      scheduleRender(DIRTY_STATE | DIRTY_CHARTS | DIRTY_LOGS_FULL | (devicesOpen ? DIRTY_DEVICES : 0));
    } else if (msg.type === "tick") {
      latestState = msg.state;
      ingestStateSamples(latestState);
      if (msg.logs && msg.logs.length) enqueueLogs(msg.logs);
      scheduleRender(DIRTY_STATE | (devicesOpen ? DIRTY_DEVICES : 0));
    } else if (msg.type === "state") {
      latestState = msg.state;
      ingestStateSamples(latestState);
      scheduleRender(DIRTY_STATE | (devicesOpen ? DIRTY_DEVICES : 0));
    }
  };
}

/* ---- UI Event Wiring ---- */
document.querySelectorAll("[data-layout]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("[data-layout]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    els.workspace.dataset.layout = btn.dataset.layout;
    setTimeout(() => {
      if (osmMap) osmMap.invalidateSize();
      imuSlot.syncSize();
      rfSlot.syncSize();
      latSlot.syncSize();
      bboxSlot.syncSize();
      scheduleRender(DIRTY_CHARTS | DIRTY_BBOX);
    }, 170);
  });
});

document.querySelectorAll("[data-chart-view]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("[data-chart-view]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    els.sensorsStack.dataset.view = btn.dataset.chartView;
    requestAnimationFrame(() => {
      imuSlot.syncSize();
      rfSlot.syncSize();
      latSlot.syncSize();
      scheduleRender(DIRTY_CHARTS);
    });
  });
});

// Device Status Window triggers
els.devicesOpenBtn.addEventListener("click", () => toggleDevicesWindow(!devicesOpen));
els.postBanner.addEventListener("click", () => toggleDevicesWindow(true));
els.devicesCloseBtn.addEventListener("click", () => toggleDevicesWindow(false));
els.devicesWindow.addEventListener("click", (e) => {
  if (e.target === els.devicesWindow) toggleDevicesWindow(false);
});

// Drive Sim & Keyboard Controls
function syncKeyboardDrive() {
  let fwd = 0;
  let turn = 0;
  if (activeKeys.has("ArrowUp") || activeKeys.has("KeyW")) fwd += 1;
  if (activeKeys.has("ArrowDown") || activeKeys.has("KeyS")) fwd -= 1;
  if (activeKeys.has("ArrowRight") || activeKeys.has("KeyD")) turn += 1;
  if (activeKeys.has("ArrowLeft") || activeKeys.has("KeyA")) turn -= 1;
  sendControl({ action: "manual_drive", fwd, turn });
}

document.querySelectorAll(".dpad-btn[data-fwd]").forEach((btn) => {
  const startDrive = (e) => {
    e.preventDefault();
    btn.classList.add("pressed");
    sendControl({
      action: "manual_drive",
      fwd: Number(btn.dataset.fwd),
      turn: Number(btn.dataset.turn),
    });
  };
  const stopDrive = () => {
    btn.classList.remove("pressed");
    sendControl({ action: "manual_drive", fwd: 0, turn: 0 });
  };
  btn.addEventListener("mousedown", startDrive);
  btn.addEventListener("touchstart", startDrive, { passive: false });
  btn.addEventListener("mouseup", stopDrive);
  btn.addEventListener("mouseleave", () => {
    if (btn.classList.contains("pressed")) stopDrive();
  });
  btn.addEventListener("touchend", stopDrive);
});

els.manualStopBtn.addEventListener("click", () => {
  activeKeys.clear();
  sendControl({ action: "auto_stop" });
});

window.addEventListener("keydown", (e) => {
  if (e.code === "Escape" && devicesOpen) {
    toggleDevicesWindow(false);
    return;
  }
  if (document.activeElement && ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
  if (driveMode !== "manual" || devicesOpen) return;
  if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "KeyW", "KeyA", "KeyS", "KeyD"].includes(e.code)) {
    e.preventDefault();
    if (!activeKeys.has(e.code)) {
      activeKeys.add(e.code);
      syncKeyboardDrive();
    }
  } else if (e.code === "Space") {
    e.preventDefault();
    activeKeys.clear();
    sendControl({ action: "auto_stop" });
  }
});

window.addEventListener("keyup", (e) => {
  if (activeKeys.has(e.code)) {
    activeKeys.delete(e.code);
    if (driveMode === "manual") syncKeyboardDrive();
  }
});

els.drvManualBtn.addEventListener("click", () => sendControl({ action: "set_mode", mode: "manual" }));
els.drvRouteBtn.addEventListener("click", () => sendControl({ action: "set_mode", mode: "route_plan" }));
els.rpPickBtn.addEventListener("click", () => {
  pickOnMap = !pickOnMap;
  els.rpPickBtn.classList.toggle("active", pickOnMap);
  els.osmMap.classList.toggle("route-cursor", driveMode === "route_plan" && pickOnMap);
});

function openMissionWindow(open) {
  els.missionWindow.classList.toggle("hidden", !open);
  if (open && driveMode !== "route_plan") {
    sendControl({ action: "set_mode", mode: "route_plan" });
  }
}

els.missionOpenBtn.addEventListener("click", () => openMissionWindow(els.missionWindow.classList.contains("hidden")));
els.rpPlannerBtn.addEventListener("click", () => openMissionWindow(true));
els.missionCloseBtn.addEventListener("click", () => openMissionWindow(false));
els.mwRthBtn.addEventListener("click", () => sendControl({ action: "append_rth_backtrack" }));
els.rpRthBtn.addEventListener("click", () => sendControl({ action: "append_rth_backtrack" }));
els.mwRunBtn.addEventListener("click", () => sendControl({ action: "auto_start" }));
els.mwHoldBtn.addEventListener("click", () => sendControl({ action: "auto_stop" }));
els.mwClearBtn.addEventListener("click", () => sendControl({ action: "clear_waypoints" }));
els.mwExportBtn.addEventListener("click", () => {
  const blob = new Blob([JSON.stringify({ milestones: latestMilestones }, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "ugv_mission.json";
  a.click();
  URL.revokeObjectURL(url);
});

els.rpStartBtn.addEventListener("click", () => sendControl({ action: "auto_start" }));
els.rpStopBtn.addEventListener("click", () => sendControl({ action: "auto_stop" }));
els.rpClearBtn.addEventListener("click", () => sendControl({ action: "clear_waypoints" }));
els.setHomeBtn.addEventListener("click", () => sendControl({ action: "set_home" }));
els.faultSimSelect.addEventListener("change", () => sendControl({ action: "sim_fault", fault: els.faultSimSelect.value }));

els.recBtn.addEventListener("click", toggleRec);
els.alertMuteBtn.addEventListener("click", () => {
  beepEnabled = !beepEnabled;
  setText(els.alertMuteBtn, beepEnabled ? "BEEP: ON" : "BEEP: OFF");
  els.alertMuteBtn.classList.toggle("active", beepEnabled);
});

els.modeSelect.addEventListener("change", updateModeControls);
els.refreshPortsBtn.addEventListener("click", loadPorts);
els.connectBtn.addEventListener("click", connectSource);
els.disconnectBtn.addEventListener("click", disconnectSource);

// CAM0 Video Controls & MediaMTX Presets
els.camBboxBtn.addEventListener("click", () => {
  bboxOverlayEnabled = !bboxOverlayEnabled;
  els.camBboxBtn.classList.toggle("active", bboxOverlayEnabled);
  els.camBboxCanvas.classList.toggle("hidden", !bboxOverlayEnabled);
  if (bboxOverlayEnabled) {
    bboxSlot.syncSize();
    lastDrawnBboxFrame = -1;
    scheduleRender(DIRTY_BBOX);
  } else {
    bboxSlot.clear();
  }
});

els.camCfgBtn.addEventListener("click", () => {
  els.camCfgBar.classList.toggle("hidden");
  els.camCfgBtn.classList.toggle("active", !els.camCfgBar.classList.contains("hidden"));
});
els.camModeSelect.addEventListener("change", updateCamModeInputs);
els.camApplyBtn.addEventListener("click", () => connectVideo());
els.camToggleBtn.addEventListener("click", () => {
  if (latestVideoRunning) disconnectVideo();
  else connectVideo();
});
els.videoStreamImg.addEventListener("error", () => {
  attachedVideoSession = null;
});

document.querySelectorAll("[data-cam-preset]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const preset = btn.dataset.camPreset;
    const rpiHost = latestSenderIp || "192.168.1.50";
    if (preset === "udp") {
      els.camModeSelect.value = "udp";
      els.camPortInput.value = "1221";
      updateCamModeInputs();
      connectVideo({ mode: "udp", port: 1221, meta_port: Number(els.camMetaPortInput.value || 1222) });
    } else if (preset === "rtsp") {
      els.camModeSelect.value = "url";
      els.camUrlInput.value = `rtsp://${rpiHost}:8554/rpi5`;
      updateCamModeInputs();
    } else if (preset === "srt") {
      els.camModeSelect.value = "url";
      els.camUrlInput.value = `srt://${rpiHost}:8890?streamid=read:rpi5`;
      updateCamModeInputs();
    } else if (preset === "test") {
      els.camModeSelect.value = "test";
      updateCamModeInputs();
      connectVideo({ mode: "test", meta_port: Number(els.camMetaPortInput.value || 1222) });
    }
  });
});

els.imuDetrendBtn.addEventListener("click", () => {
  detrendImu = !detrendImu;
  els.imuDetrendBtn.classList.toggle("active", detrendImu);
  setText(els.imuDetrendBtn, detrendImu ? "Δ" : "RAW");
  scheduleRender(DIRTY_CHARTS);
});

els.imuChart.addEventListener("mousemove", (ev) => {
  if (!imuRing.size) return;
  const rect = els.imuChart.getBoundingClientRect();
  const ratio = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
  const idx = Math.min(imuRing.size - 1, Math.round(ratio * (MAX_POINTS - 1)));
  if (idx < imuRing.size) {
    setText(els.imuHover, `X:${imuRing.at(idx, 0)} Y:${imuRing.at(idx, 1)} Z:${imuRing.at(idx, 2)}`);
    els.imuHover.classList.remove("hidden");
  }
});
els.imuChart.addEventListener("mouseleave", () => els.imuHover.classList.add("hidden"));

els.mapThemeBtn.addEventListener("click", () => {
  darkMap = !darkMap;
  els.osmMap.classList.toggle("dark-tiles", darkMap);
  setText(els.mapThemeBtn, darkMap ? "DARK" : "LIGHT");
});

els.mapFollowBtn.addEventListener("click", () => {
  followUgv = !followUgv;
  els.mapFollowBtn.classList.toggle("active", followUgv);
  if (followUgv && osmMap && lastKnownPos) osmMap.panTo(lastKnownPos, { animate: true });
});

els.mapCenterBtn.addEventListener("click", () => {
  if (!osmMap) return;
  osmMap.setView(lastKnownPos || DEFAULT_COORDS, 17, { animate: true });
});

els.logFilters.addEventListener("click", (e) => {
  const chip = e.target.closest(".fchip");
  if (!chip) return;
  const tag = chip.dataset.tag;
  if (enabledFilters.has(tag)) {
    enabledFilters.delete(tag);
    chip.classList.remove("on");
  } else {
    enabledFilters.add(tag);
    chip.classList.add("on");
  }
  scheduleRender(DIRTY_LOGS_FULL);
});

els.filtersAllBtn.addEventListener("click", () => {
  els.logFilters.querySelectorAll(".fchip").forEach((chip) => {
    enabledFilters.add(chip.dataset.tag);
    chip.classList.add("on");
  });
  scheduleRender(DIRTY_LOGS_FULL);
});

els.filtersNoneBtn.addEventListener("click", () => {
  enabledFilters.clear();
  els.logFilters.querySelectorAll(".fchip").forEach((chip) => chip.classList.remove("on"));
  scheduleRender(DIRTY_LOGS_FULL);
});

els.logSearch.addEventListener("input", () => {
  searchQuery = els.logSearch.value;
  searchQueryLower = searchQuery.trim().toLowerCase();
  scheduleRender(DIRTY_LOGS_FULL);
});

els.pauseLogBtn.addEventListener("click", () => {
  logsPaused = !logsPaused;
  setText(els.pauseLogBtn, logsPaused ? "RESUME" : "PAUSE");
  if (!logsPaused) scheduleRender(DIRTY_LOGS_FULL);
});

els.clearLogBtn.addEventListener("click", () => {
  allLogs = [];
  pendingLogQueue = [];
  for (const t of TAG_LIST) logCounts[t] = 0;
  updateFilterCounters();
  scheduleRender(DIRTY_LOGS_FULL);
});

if (typeof ResizeObserver !== "undefined") {
  const chartRo = new ResizeObserver(() => {
    imuSlot.syncSize();
    rfSlot.syncSize();
    latSlot.syncSize();
    scheduleRender(DIRTY_CHARTS);
  });
  [els.imuChart, els.rfChart, els.latChart].forEach((c) => chartRo.observe(c));

  const camRo = new ResizeObserver(() => {
    bboxSlot.syncSize();
    if (bboxOverlayEnabled) scheduleRender(DIRTY_BBOX);
  });
  camRo.observe(els.cameraViewport);
}

window.addEventListener("resize", () => {
  if (osmMap) osmMap.invalidateSize();
  imuSlot.syncSize();
  rfSlot.syncSize();
  latSlot.syncSize();
  bboxSlot.syncSize();
  scheduleRender(DIRTY_CHARTS | DIRTY_BBOX);
}, { passive: true });

setInterval(() => {
  if (!lastRxTs) {
    setText(els.pktAge, "--");
    return;
  }
  const ageMs = Math.max(0, Math.round((Date.now() / 1000 - lastRxTs) * 1000));
  setText(els.pktAge, ageMs < 1000 ? `${ageMs}ms` : `${(ageMs / 1000).toFixed(1)}s`);
}, 250);

// RF Heatmap, Geofence, Ruler & Tactical POI Context Menu
els.mapRfHeatBtn.addEventListener("click", () => {
  rfHeatMode = !rfHeatMode;
  els.mapRfHeatBtn.classList.toggle("active", rfHeatMode);
  renderTrackOverlay();
});

els.mapGeoBtn.addEventListener("click", () => {
  geofenceIdx = (geofenceIdx + 1) % GEOFENCE_PRESETS.length;
  sendControl({ action: "set_geofence", radius_m: GEOFENCE_PRESETS[geofenceIdx] });
});

els.mapRulerBtn.addEventListener("click", () => {
  rulerMode = !rulerMode;
  els.mapRulerBtn.classList.toggle("active", rulerMode);
  els.rulerHud.classList.toggle("hidden", !rulerMode);
  els.osmMap.classList.toggle("route-cursor", rulerMode || (driveMode === "route_plan" && pickOnMap));
  if (!rulerMode) clearRuler();
});

els.rulerClearBtn.addEventListener("click", () => {
  rulerMode = false;
  els.mapRulerBtn.classList.remove("active");
  els.rulerHud.classList.add("hidden");
  clearRuler();
});

els.mapCtxMenu.addEventListener("click", (e) => {
  const item = e.target.closest(".ctx-item");
  if (!item) return;
  const kind = item.dataset.poi;
  hideMapCtxMenu();
  if (kind === "CLEAR") {
    if (poiGroup) poiGroup.clearLayers();
    return;
  }
  if (ctxLatLng) addPoiMarker(kind, ctxLatLng[0], ctxLatLng[1]);
});

document.addEventListener("click", (e) => {
  if (!els.mapCtxMenu.contains(e.target)) hideMapCtxMenu();
});

// HTML5 Browser Gamepad API (DualSense / Xbox / Generic)
function pollBrowserGamepad() {
  if (!navigator.getGamepads) return;
  const pads = Array.from(navigator.getGamepads()).filter(Boolean);
  const pad = pads[0] || null;
  const connected = Boolean(pad);

  if (connected !== lastGamepadSent.connected) {
    lastGamepadSent.connected = connected;
    lastGamepadSent.id = pad ? pad.id : "";
    setText(els.gamepadChip, connected ? "PAD: ON" : "PAD: OFF");
    setClass(els.gamepadChip, `state-chip ${connected ? "chip-ok" : "chip-muted"}`);
    els.gamepadChip.title = connected ? `Gamepad: ${pad.id}` : "Browser Gamepad API (DualSense / Xbox)";
    if (devicesOpen) scheduleRender(DIRTY_DEVICES);
    if (!connected && (lastGamepadSent.fwd !== 0 || lastGamepadSent.turn !== 0)) {
      lastGamepadSent.fwd = 0;
      lastGamepadSent.turn = 0;
      sendControl({ action: "manual_drive", fwd: 0, turn: 0 });
    }
  }

  if (!pad) return;

  if (pad.buttons[1]?.pressed) {
    sendControl({ action: "auto_stop" });
    lastGamepadSent.fwd = 0;
    lastGamepadSent.turn = 0;
    return;
  }

  const dz = 0.18;
  const applyDz = (v) => (Math.abs(v) <= dz ? 0 : Math.max(-1, Math.min(1, v)));
  let rawTurn = applyDz(pad.axes[2] ?? 0);
  let rawFwd = applyDz(-(pad.axes[3] ?? 0));
  if (rawTurn === 0 && rawFwd === 0) {
    rawTurn = applyDz(pad.axes[0] ?? 0);
    rawFwd = applyDz(-(pad.axes[1] ?? 0));
  }

  const fwd = Math.round(rawFwd * 10) / 10;
  const turn = Math.round(rawTurn * 10) / 10;
  const now = performance.now();

  if ((fwd !== lastGamepadSent.fwd || turn !== lastGamepadSent.turn) && now - lastGamepadSent.ts >= 100) {
    lastGamepadSent.fwd = fwd;
    lastGamepadSent.turn = turn;
    lastGamepadSent.ts = now;
    sendControl({ action: "manual_drive", fwd, turn });
  }
}
setInterval(pollBrowserGamepad, 80);

initOsmMap();
updateModeControls();
loadPorts();
scheduleRender(DIRTY_CHARTS);
connectEventStream();
