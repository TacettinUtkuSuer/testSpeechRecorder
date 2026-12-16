/* Test Loglayıcı — tek sayfalık arayüz (bağımlılıksız, saf JavaScript) */
"use strict";

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pad = (n) => String(n).padStart(2, "0");
const fmtDur = (sec) => { sec = Math.max(0, Math.floor(sec || 0)); return `${pad(Math.floor(sec / 3600))}:${pad(Math.floor(sec % 3600 / 60))}:${pad(sec % 60)}`; };
const fmtClock = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
const fmtDate = (iso) => { if (!iso) return ""; const d = new Date(iso); return `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()} ${pad(d.getHours())}:${pad(d.getMinutes())}`; };
const fmtBytes = (b) => b > 1e9 ? (b / 1e9).toFixed(1) + " GB" : (b / 1e6).toFixed(0) + " MB";
const STATUS_TR = { recording: "Kayıtta", recorded: "Analiz sırasında bekliyor", analyzing: "Analiz ediliyor", done: "Tamamlandı", error: "Hata" };
const STAGE_TR = { starting: "Başlatılıyor", prepare: "Hazırlanıyor", download: "Model indiriliyor", load: "Model yükleniyor", transcribe: "Metne dönüştürülüyor", diarize: "Konuşmacılar ayrıştırılıyor", export: "Dosyalar yazılıyor", compress: "Ses sıkıştırılıyor", done: "Tamamlandı", error: "Hata" };

const S = {
  view: "record",
  state: null,
  config: null,
  info: null,
  reviewId: null,
  review: null,
  reviewTimer: null,
  levels: [],
  wasRecording: false,
};

// ---------------------------------------------------------------- yardımcılar
async function api(path, opts = {}) {
  const o = { method: "GET", headers: {}, ...opts };
  if (o.body !== undefined && typeof o.body !== "string") {
    o.body = JSON.stringify(o.body);
    o.headers["Content-Type"] = "application/json";
  }
  const r = await fetch(path, o);
  let data = null;
  try { data = await r.json(); } catch (_) { /* boş yanıt */ }
  if (!r.ok) throw new Error((data && (data.error || data.detail)) || `Sunucu hatası (${r.status})`);
  return data;
}

function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), kind === "err" ? 7000 : 3500);
}

function modal(html, onReady) {
  $("#modalBox").innerHTML = html;
  $("#modal").classList.remove("hidden");
  if (onReady) onReady($("#modalBox"));
}
function closeModal() { $("#modal").classList.add("hidden"); }
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });

function confirmBox(text, okText = "Evet", danger = false) {
  return new Promise((resolve) => {
    modal(`<h3>${esc(text)}</h3><div class="row" style="justify-content:flex-end;margin-top:18px">
      <button class="btn" data-a="no">Vazgeç</button><button class="btn ${danger ? "danger" : "primary"}" data-a="yes">${esc(okText)}</button></div>`,
      (box) => box.querySelectorAll("button").forEach((b) => b.onclick = () => { closeModal(); resolve(b.dataset.a === "yes"); }));
  });
}

// ---------------------------------------------------------------- gezinme & tema
function show(view) {
  S.view = view;
  $$("#nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $$("section.view").forEach((s) => s.classList.toggle("active", s.id === `view-${view}`));
  if (view === "history") loadHistory();
  if (view === "profiles") loadProfiles();
  if (view === "settings") loadSettings();
  if (view === "review" && S.reviewId) loadReview(S.reviewId);
}
$$("#nav button").forEach((b) => b.onclick = () => show(b.dataset.view));
document.addEventListener("click", (e) => { const a = e.target.closest("[data-goto]"); if (a) { e.preventDefault(); show(a.dataset.goto); } });

$("#btnTheme").onclick = () => {
  const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = t;
  localStorage.setItem("theme", t);
  drawTimeline();
};

$("#btnNetwork").onclick = async () => {
  try {
    const info = await api("/api/info");
    const urls = info.urls.length ? info.urls.map((u) => `<div style="font-family:var(--mono);font-size:18px;margin:4px 0"><a href="${esc(u)}" target="_blank">${esc(u)}</a></div>`).join("")
      : `<div class="muted">Ağ bağlantısı bulunamadı.</div>`;
    modal(`<h3>Tablet / Telefondan Bağlan</h3>
      <p class="muted">Aynı ağdaki bir cihazın tarayıcısına aşağıdaki adresi yazın veya QR kodu okutun.</p>
      ${urls}<div class="qr" style="text-align:center;margin-top:12px">${info.qr || ""}</div>
      <p class="muted small">Bu bilgisayarda: <b>http://localhost:${location.port || 80}</b></p>
      <div style="text-align:right"><button class="btn" onclick="closeModal()">Kapat</button></div>`);
  } catch (e) { toast(e.message, "err"); }
};

// ---------------------------------------------------------------- saat
function tickClock() {
  const t = fmtClock(new Date());
  $("#headerClock").textContent = t;
  $("#idleClock").textContent = t;
  $("#liveClock").textContent = t;
}
setInterval(tickClock, 250);
tickClock();

// ---------------------------------------------------------------- canlı durum (SSE)
function connectEvents() {
  const es = new EventSource("/api/events");
  es.onmessage = (ev) => {
    try { onState(JSON.parse(ev.data)); } catch (_) { /* yoksay */ }
  };
  es.onerror = () => { /* EventSource otomatik yeniden bağlanır */ };
}

function onState(st) {
  if (!st || st.error) return;
  const prev = S.state;
  S.state = st;
  const rec = st.recording;
  $("#navRecDot").classList.toggle("off", !rec);
  $("#recIdle").classList.toggle("hidden", !!rec);
  $("#recLive").classList.toggle("hidden", !rec);
  if (rec) renderLive(rec);
  if (S.wasRecording && !rec) {
    // Kayıt bitti (kullanıcı veya disk/kapanış) → inceleme ekranına geç
    const id = prev && prev.recording ? prev.recording.test_id : st.last_test_id;
    S.levels = [];
    if (id) { S.reviewId = id; show("review"); }
  }
  S.wasRecording = !!rec;

  const a = st.analysis;
  $("#idleAnalysisInfo").textContent = a ? `Analiz sürüyor: ${a.name || a.test_id} — %${Math.round((a.progress || 0) * 100)}` : "";
  renderDownload(st.download);
}

function renderLive(r) {
  $("#liveName").textContent = r.name;
  $("#liveElapsed").textContent = fmtDur(r.elapsed);
  const reconnecting = r.state === "reconnecting";
  $("#livePill").className = `status-pill ${reconnecting ? "warn" : "rec"}`;
  $("#liveState").textContent = reconnecting ? "MİKROFON BEKLENİYOR" : (r.state === "stopping" ? "DURDURULUYOR" : "KAYIT");
  $("#liveWarning").classList.toggle("hidden", !r.warning);
  $("#liveWarning").textContent = r.warning || "";
  $("#liveDevice").textContent = r.device || "";
  $("#liveBm").textContent = r.bookmarks;
  $("#liveParts").textContent = r.parts;
  $("#liveDisk").textContent = r.disk_free ? `${fmtBytes(r.disk_free)} (~${r.disk_hours_left} saat)` : "";
  const pct = Math.max(0, Math.min(100, (r.level_db + 60) / 60 * 100));
  const ppk = Math.max(0, Math.min(100, (r.peak_db + 60) / 60 * 100));
  $("#vuBar").style.width = pct + "%";
  $("#vuPeak").style.left = `calc(${ppk}% - 3px)`;
  $("#vuDb").textContent = r.level_db <= -89 ? "-∞ dB" : `${r.level_db.toFixed(0)} dB`;
  S.levels.push(Math.max(0, Math.min(1, (r.peak_db + 60) / 60)));
  if (S.levels.length > 600) S.levels.splice(0, S.levels.length - 600);
  drawWave();
}

function drawWave() {
  const c = $("#wave");
  const w = c.clientWidth, h = c.clientHeight;
  if (!w) return;
  const dpr = window.devicePixelRatio || 1;
  if (c.width !== w * dpr) { c.width = w * dpr; c.height = h * dpr; }
  const g = c.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const n = Math.min(S.levels.length, Math.floor(w / 3));
  const css = getComputedStyle(document.documentElement);
  g.fillStyle = css.getPropertyValue("--ok").trim() || "#2ed47a";
  for (let i = 0; i < n; i++) {
    const v = S.levels[S.levels.length - n + i];
    const bh = Math.max(1, v * (h - 6));
    g.fillRect(w - (n - i) * 3, (h - bh) / 2, 2, bh);
  }
}

// ---------------------------------------------------------------- kayıt kontrolü
async function loadDevices() {
  try {
    const d = await api("/api/devices");
    const opts = [`<option value="">${esc(d.default_label)}</option>`]
      .concat(d.devices.map((x) => `<option value="${esc(x.name)}">${esc(x.name)}${x.is_default ? " (varsayılan)" : ""}</option>`));
    for (const sel of [$("#deviceSelect"), $("#enrollDevice")]) {
      sel.innerHTML = opts.join("");
      if (d.selected && d.devices.some((x) => x.name === d.selected)) sel.value = d.selected;
    }
    if (!d.devices.length) toast("Hiç mikrofon bulunamadı. Mikrofonu takıp ⟳ ile yenileyin.", "err");
  } catch (e) { toast("Mikrofonlar listelenemedi: " + e.message, "err"); }
}
$("#btnRefreshDevices").onclick = loadDevices;

async function loadConfigAndModels() {
  S.config = await api("/api/config");
  S.info = await api("/api/info");
  const sel = $("#modelSelect");
  sel.innerHTML = Object.entries(S.info.model_choices).map(([k, v]) => {
    return `<option value="${k}">${esc(v)}</option>`;
  }).join("");
  sel.value = S.config.model || "large-v3-turbo";
  updateModelHint();
}

function updateModelHint() {
  if (!S.info) return;
  const k = $("#modelSelect").value;
  const hw = S.info.hardware || {};
  const dev = hw.gpu ? `GPU: ${hw.name}` : "CPU modunda çalışır";
  $("#modelHint").textContent = S.info.models.whisper[k] ? dev : `${dev} · ilk analizde indirilecek`;
}
$("#modelSelect").addEventListener("change", updateModelHint);

$("#btnStart").onclick = async () => {
  const name = $("#testName").value.trim();
  if (!name) { toast("Lütfen bir Test Adı girin.", "err"); $("#testName").focus(); return; }
  const btn = $("#btnStart");
  btn.disabled = true; btn.textContent = "Başlatılıyor...";
  try {
    await api("/api/recording/start", { method: "POST", body: {
      name, device: $("#deviceSelect").value || null, model: $("#modelSelect").value,
      num_speakers: $("#numSpeakers").value || null,
    } });
    S.levels = [];
    toast("Kayıt başladı", "ok");
  } catch (e) { toast(e.message, "err"); }
  finally { btn.disabled = false; btn.textContent = "● BAŞLAT"; }
};
$("#testName").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#btnStart").click(); });

$("#btnStop").onclick = async () => {
  if (!(await confirmBox("Kaydı durdurmak istediğinize emin misiniz? Durdurulunca analiz otomatik başlar.", "Durdur", true))) return;
  const btn = $("#btnStop");
  btn.disabled = true;
  try {
    const r = await api("/api/recording/stop", { method: "POST" });
    S.reviewId = r.test_id;
    toast("Kayıt durduruldu, analiz başlıyor", "ok");
  } catch (e) { toast(e.message, "err"); }
  finally { btn.disabled = false; }
};

async function addBookmark() {
  try {
    const bm = await api("/api/recording/bookmark", { method: "POST", body: {} });
    const b = $("#btnBookmark");
    b.classList.remove("flash"); void b.offsetWidth; b.classList.add("flash");
    toast(`İşaretçi #${bm.index} bırakıldı (${bm.clock})`, "ok");
  } catch (e) { toast(e.message, "err"); }
}
$("#btnBookmark").onclick = addBookmark;

document.addEventListener("keydown", (e) => {
  if (e.code !== "Space" || e.repeat) return;
  const t = e.target;
  if (t && (t.closest("input, textarea, select, button, audio, [contenteditable]"))) return;
  if (!S.state || !S.state.recording) return;
  e.preventDefault();
  addBookmark();
});

// ---------------------------------------------------------------- inceleme
async function loadReview(id, quiet = false) {
  clearTimeout(S.reviewTimer);
  S.reviewId = id;
  let d;
  try { d = await api(`/api/tests/${encodeURIComponent(id)}`); }
  catch (e) { if (!quiet) toast(e.message, "err"); return; }
  if (S.reviewId !== id) return;
  const prevStatus = S.review && S.review.test.id === id ? S.review.test.status : null;
  S.review = d;
  $("#reviewEmpty").classList.add("hidden");
  $("#reviewBody").classList.remove("hidden");
  const t = d.test, sm = d.summary;
  $("#rvName").textContent = t.name;
  $("#rvMeta").textContent = `${fmtDate(t.start_wall)} · Süre ${fmtDur(sm.duration)} · ${STATUS_TR[t.status] || t.status}`
    + (d.analysis ? ` · Model: ${d.analysis.model}${d.analysis.device ? " (" + d.analysis.device + ")" : ""}` : "");
  $("#rvRecovered").classList.toggle("hidden", !t.crash_recovered);
  $("#btnReanalyze").disabled = ["recording", "analyzing"].includes(t.status);

  const busy = ["recorded", "analyzing"].includes(t.status);
  $("#rvProgress").classList.toggle("hidden", !busy);
  if (busy) {
    const p = d.progress || {};
    const pct = t.status === "recorded" ? 0 : Math.round((p.progress || 0) * 100);
    $("#rvBar").style.width = pct + "%";
    $("#rvStage").textContent = t.status === "recorded" ? "Analiz sırası bekleniyor..." : `%${pct} · ${p.message || STAGE_TR[p.stage] || ""}`;
    $("#rvEta").textContent = (p.eta_seconds ? `Kalan tahmini süre: ${fmtDur(p.eta_seconds)}` : "") + (p.device ? ` · ${p.device}` : "");
    S.reviewTimer = setTimeout(() => S.view === "review" && loadReview(id, true), 1500);
  }
  $("#rvError").classList.toggle("hidden", t.status !== "error");
  if (t.status === "error") $("#rvError").textContent = "Analiz hatası: " + (t.error || "bilinmeyen hata") + " — 'Yeniden Analiz' ile tekrar deneyebilirsiniz.";

  const done = t.status === "done" && d.analysis;
  $("#rvResults").classList.toggle("hidden", !done);
  if (done && (prevStatus !== "done" || !$("#speakers").children.length || quiet === false)) renderResults(d);
  if (prevStatus && prevStatus !== "done" && t.status === "done") toast("Analiz tamamlandı", "ok");
}

function speakerMap() {
  const m = {};
  (S.review.analysis.speakers || []).forEach((s) => m[s.id] = s);
  return m;
}

function renderResults(d) {
  const a = d.analysis;
  const player = $("#player");
  if (d.audio_url && !player.src.endsWith(d.audio_url)) player.src = d.audio_url;

  $("#speakers").innerHTML = a.speakers.map((s) => `
    <div class="spk" style="--c:${esc(s.color)}" data-id="${esc(s.id)}">
      <div class="top"><span class="chip" style="--c:${esc(s.color)}">${esc(s.name || s.id)}</span>
        <span class="sid">${esc(s.id)} · ${s.segments} satır · ${fmtDur(s.total_seconds)}</span></div>
      ${s.auto_named ? `<div class="auto">✓ Ses profilinden otomatik tanındı (benzerlik %${Math.round((s.similarity || 0) * 100)})</div>` : ""}
      <input type="text" placeholder="İsim yazın (örn: Ahmet)" value="${esc(s.name || "")}" maxlength="60">
      <div class="row">
        <button class="btn sm" data-sample="${esc(s.id)}" ${s.sample ? "" : "disabled"}>▶ 3 sn Örnek Dinle</button>
        <label class="check small"><input type="checkbox" data-profile> Ses profili olarak kaydet</label>
      </div>
    </div>`).join("") || `<div class="muted">Bu kayıtta konuşma algılanmadı.</div>`;
  $$("#speakers [data-sample]").forEach((b) => b.onclick = () => playSample(b.dataset.sample));

  const opts = [`<option value="">Tüm konuşmacılar</option>`].concat(a.speakers.map((s) => `<option value="${esc(s.id)}">${esc(s.name || s.id)}</option>`));
  $("#txSpeaker").innerHTML = opts.join("");
  renderTranscript();
  drawTimeline();
}

let sampleStop = null;
function playSample(id) {
  const s = speakerMap()[id];
  if (!s || !s.sample) return;
  const p = $("#player");
  p.currentTime = s.sample.audio_offset;
  p.play().catch(() => toast("Ses çalınamadı", "err"));
  clearTimeout(sampleStop);
  sampleStop = setTimeout(() => p.pause(), (s.sample.duration || 3) * 1000);
}

function rowsForTable() {
  const a = S.review.analysis;
  const q = $("#txSearch").value.trim().toLocaleLowerCase("tr");
  const sp = $("#txSpeaker").value;
  let rows = a.segments.map((s, i) => ({ kind: "seg", i, ...s }));
  if (!sp) {
    const bms = (S.review.test.bookmarks || []).map((b, i) => ({ kind: "bm", i, start_elapsed: b.elapsed, clock: b.clock,
      elapsed_str: fmtDur(b.elapsed), text: `İşaretçi #${i + 1}${b.note ? " - " + b.note : ""}`, audio_offset: elapsedToAudio(b.elapsed) }));
    rows = rows.concat(bms).sort((x, y) => x.start_elapsed - y.start_elapsed);
  } else rows = rows.filter((r) => r.speaker === sp);
  if (q) rows = rows.filter((r) => r.text.toLocaleLowerCase("tr").includes(q));
  return rows;
}

function elapsedToAudio(el) {
  // Geçen süreyi (kopma boşlukları dahil) birleşik ses dosyasındaki saniyeye çevir
  const parts = S.review.test.parts || [];
  let acc = 0;
  for (let i = 0; i < parts.length; i++) {
    const p = parts[i], dur = p.frames / 16000;
    if (el < p.start_elapsed) return acc;
    if (el <= p.start_elapsed + dur || i === parts.length - 1) return acc + Math.min(dur, el - p.start_elapsed);
    acc += dur;
  }
  return acc;
}

function renderTranscript() {
  const m = speakerMap();
  const rows = rowsForTable();
  const LIMIT = 3000;
  const html = rows.slice(0, LIMIT).map((r) => {
    if (r.kind === "bm") return `<tr class="bmrow" data-off="${r.audio_offset}"><td class="t">${esc(r.clock)}</td><td class="t">${esc(r.elapsed_str)}</td><td><span class="chip bm">İŞARETÇİ</span></td><td>${esc(r.text)}</td></tr>`;
    const s = m[r.speaker] || {};
    return `<tr data-off="${r.audio_offset}" data-end="${r.audio_end}" data-i="${r.i}"><td class="t">${esc(r.clock)}</td><td class="t">${esc(r.elapsed_str)}</td>
      <td><span class="chip" style="--c:${esc(s.color)}">${esc(s.name || r.speaker)}</span></td><td>${esc(r.text)}</td></tr>`;
  }).join("");
  $("#txBody").innerHTML = html || `<tr><td colspan="4" class="empty">Kayıt yok</td></tr>`;
  if (rows.length > LIMIT) $("#txBody").insertAdjacentHTML("beforeend", `<tr><td colspan="4" class="muted">İlk ${LIMIT} satır gösteriliyor; aramayı daraltın. Tümü CSV dosyalarındadır.</td></tr>`);
}
$("#txSearch").addEventListener("input", () => S.review && renderTranscript());
$("#txSpeaker").addEventListener("change", () => S.review && renderTranscript());
$("#txBody").addEventListener("click", (e) => {
  const tr = e.target.closest("tr[data-off]");
  if (!tr) return;
  const p = $("#player");
  clearTimeout(sampleStop);
  p.currentTime = Math.max(0, parseFloat(tr.dataset.off) - 0.2);
  p.play().catch(() => toast("Ses çalınamadı", "err"));
});

$("#player").addEventListener("timeupdate", () => {
  const t = $("#player").currentTime;
  let cur = null;
  $$("#txBody tr[data-i]").forEach((tr) => {
    const on = t >= parseFloat(tr.dataset.off) && t < parseFloat(tr.dataset.end);
    tr.classList.toggle("playing", on);
    if (on) cur = tr;
  });
  drawTimeline();
});

function drawTimeline() {
  const c = $("#timeline");
  if (!S.review || !S.review.analysis || !c.clientWidth) return;
  const a = S.review.analysis, m = speakerMap();
  const w = c.clientWidth, h = c.clientHeight, dpr = window.devicePixelRatio || 1;
  if (c.width !== w * dpr) { c.width = w * dpr; c.height = h * dpr; }
  const g = c.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const total = a.audio_seconds || 1;
  const n = Math.max(1, a.speakers.length);
  const laneH = (h - 16) / n;
  a.speakers.forEach((s, k) => {
    g.fillStyle = s.color;
    a.segments.forEach((seg) => {
      if (seg.speaker !== s.id) return;
      const x = seg.audio_offset / total * w, x2 = seg.audio_end / total * w;
      g.fillRect(x, 4 + k * laneH, Math.max(1, x2 - x), Math.max(2, laneH - 2));
    });
  });
  const css = getComputedStyle(document.documentElement);
  g.fillStyle = css.getPropertyValue("--warn").trim();
  (S.review.test.bookmarks || []).forEach((b) => { const x = elapsedToAudio(b.elapsed) / total * w; g.fillRect(x - 1, 0, 2, h); });
  const p = $("#player");
  if (p && !isNaN(p.currentTime)) {
    g.fillStyle = css.getPropertyValue("--text").trim();
    g.fillRect(p.currentTime / total * w - 1, 0, 2, h);
  }
  // zaman etiketleri
  g.fillStyle = css.getPropertyValue("--muted").trim();
  g.font = "11px sans-serif";
  g.fillText("00:00:00", 4, h - 2);
  const end = fmtDur(total);
  g.fillText(end, w - g.measureText(end).width - 4, h - 2);
}
$("#timeline").addEventListener("click", (e) => {
  if (!S.review || !S.review.analysis) return;
  const r = e.target.getBoundingClientRect();
  const p = $("#player");
  p.currentTime = (e.clientX - r.left) / r.width * (S.review.analysis.audio_seconds || 0);
  p.play().catch(() => {});
});
window.addEventListener("resize", () => { drawTimeline(); drawWave(); });

$("#btnSaveNames").onclick = async () => {
  const payload = {};
  $$("#speakers .spk").forEach((el) => {
    payload[el.dataset.id] = { name: el.querySelector("input[type=text]").value.trim(), save_profile: el.querySelector("[data-profile]").checked };
  });
  const btn = $("#btnSaveNames");
  btn.disabled = true;
  try {
    const r = await api(`/api/tests/${encodeURIComponent(S.reviewId)}/speakers`, { method: "PUT", body: { speakers: payload } });
    toast(`İsimler kaydedildi. CSV dosyaları güncellendi (${r.csv_files.length} dosya).` + (r.profiles_saved.length ? ` Profil: ${r.profiles_saved.join(", ")}` : ""), "ok");
    await loadReview(S.reviewId);
  } catch (e) { toast(e.message, "err"); }
  finally { btn.disabled = false; }
};

$("#btnOpenFolder").onclick = () => api(`/api/tests/${encodeURIComponent(S.reviewId)}/open-folder`, { method: "POST" })
  .then(() => toast("Klasör bilgisayarda açıldı", "ok")).catch((e) => toast(e.message, "err"));

$("#btnReanalyze").onclick = async () => {
  const models = S.info ? S.info.model_choices : {};
  const cur = (S.review.analysis && S.review.analysis.model) || S.review.test.model;
  modal(`<h3>Yeniden Analiz</h3>
    <p class="muted">Kayıt güncel sözlük ve ayarlarla yeniden işlenir. Konuşmacı isimleri ses profillerinden yeniden atanır.</p>
    <label class="field">Model <select id="raModel">${Object.entries(models).map(([k, v]) => `<option value="${k}" ${k === cur ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
    <div style="height:10px"></div>
    <label class="field">Konuşmacı sayısı <input type="number" id="raN" min="0" max="20" placeholder="Otomatik" value="${S.review.test.num_speakers || ""}"></label>
    <div class="row" style="justify-content:flex-end;margin-top:18px"><button class="btn" onclick="closeModal()">Vazgeç</button><button class="btn primary" id="raGo">Başlat</button></div>`,
  (box) => box.querySelector("#raGo").onclick = async () => {
    try {
      await api(`/api/tests/${encodeURIComponent(S.reviewId)}/reanalyze`, { method: "POST", body: { model: $("#raModel").value, num_speakers: parseInt($("#raN").value || "0", 10) } });
      closeModal(); toast("Analiz kuyruğa alındı", "ok"); loadReview(S.reviewId);
    } catch (e) { toast(e.message, "err"); }
  });
};

// ---------------------------------------------------------------- geçmiş
async function loadHistory() {
  try {
    const d = await api("/api/tests");
    $("#histDir").textContent = d.record_dir;
    $("#histBody").innerHTML = d.tests.map((t) => `
      <tr class="click" data-id="${esc(t.id)}">
        <td>${esc(fmtDate(t.start_wall))}</td>
        <td><b>${esc(t.name)}</b>${t.crash_recovered ? ' <span class="muted small">(kurtarıldı)</span>' : ""}</td>
        <td style="font-family:var(--mono)">${fmtDur(t.duration)}</td>
        <td>${t.speakers.map((s) => `<span class="chip" style="--c:${esc(s.color)}">${esc(s.name || s.id)}</span>`).join(" ")}</td>
        <td><span class="badge ${esc(t.status)}">${esc(STATUS_TR[t.status] || t.status)}</span></td>
      </tr>`).join("") || `<tr><td colspan="5" class="empty">Henüz kayıt yok</td></tr>`;
    $$("#histBody tr[data-id]").forEach((tr) => tr.onclick = () => { S.reviewId = tr.dataset.id; show("review"); });
  } catch (e) { toast(e.message, "err"); }
}
$("#btnOpenRoot").onclick = () => api("/api/open-record-dir", { method: "POST" }).catch((e) => toast(e.message, "err"));

// ---------------------------------------------------------------- ses profilleri
async function loadProfiles() {
  try {
    const d = await api("/api/profiles");
    $("#profBody").innerHTML = d.profiles.map((p) => `<tr><td><b>${esc(p.name)}</b></td><td class="muted small">${esc(fmtDate(p.updated))}</td>
      <td style="text-align:right"><button class="btn sm" data-del="${esc(p.name)}">Sil</button></td></tr>`).join("")
      || `<tr><td colspan="3" class="empty">Kayıtlı profil yok</td></tr>`;
    $$("#profBody [data-del]").forEach((b) => b.onclick = async () => {
      if (!(await confirmBox(`'${b.dataset.del}' profili silinsin mi?`, "Sil", true))) return;
      await api(`/api/profiles/${encodeURIComponent(b.dataset.del)}`, { method: "DELETE" });
      loadProfiles();
    });
  } catch (e) { toast(e.message, "err"); }
}

$("#btnEnroll").onclick = async () => {
  const name = $("#enrollName").value.trim();
  if (!name) { toast("İsim girin", "err"); return; }
  const btn = $("#btnEnroll"), st = $("#enrollStatus");
  btn.disabled = true;
  let n = 5;
  st.textContent = `Konuşun... ${n}`;
  const iv = setInterval(() => { n--; st.textContent = n > 0 ? `Konuşun... ${n}` : "Ses profili oluşturuluyor..."; if (n <= 0) clearInterval(iv); }, 1000);
  try {
    await api("/api/profiles/enroll", { method: "POST", body: { name, device: $("#enrollDevice").value || null } });
    st.textContent = `✓ '${name}' profili kaydedildi.`;
    $("#enrollName").value = "";
    loadProfiles();
  } catch (e) { st.textContent = ""; toast(e.message, "err"); }
  finally { clearInterval(iv); btn.disabled = false; }
};

// ---------------------------------------------------------------- ayarlar
async function loadSettings() {
  try {
    await loadConfigAndModels();
    const c = S.config, info = S.info;
    const hw = info.hardware || {};
    $("#hwInfo").textContent = hw.reason ? `Donanım: ${hw.reason}${hw.gpu ? " — GPU hızlandırma (float16) kullanılacak" : " — CPU (int8) modu"}` : "";
    $("#modelList").innerHTML = Object.entries(info.model_choices).map(([k, v]) => `
      <div class="model-item"><input type="radio" name="defModel" value="${k}" ${c.model === k ? "checked" : ""}>
        <span class="name">${esc(v)}</span>
        ${info.models.whisper[k] ? '<span class="badge done">İndirildi</span>' : `<button class="btn sm" data-dl="${k}">İndir</button>`}
      </div>`).join("");
    $$("#modelList [data-dl]").forEach((b) => b.onclick = async () => {
      try { await api(`/api/models/${b.dataset.dl}/download`, { method: "POST" }); toast("İndirme başladı", "ok"); }
      catch (e) { toast(e.message, "err"); }
    });
    $("#glossary").value = (c.glossary || []).join(", ");
    updateGlossaryCount();
    $("#threshold").value = c.diarization_threshold;
    $("#thresholdVal").textContent = Number(c.diarization_threshold).toFixed(2);
    $("#recordDir").value = c.record_dir;
    $("#openBrowser").checked = !!c.open_browser_on_start;
  } catch (e) { toast(e.message, "err"); }
}
function updateGlossaryCount() {
  const len = $("#glossary").value.split(/[,\n]/).map((x) => x.trim()).filter(Boolean).join(", ").length;
  $("#glossaryCount").textContent = len > 300 ? `⚠ ${len}/300 karakter — sınırı aşan (sondaki) terimler Whisper'a verilmez. En önemli terimleri başa yazın.` : `${len}/300 karakter`;
}
$("#glossary").addEventListener("input", updateGlossaryCount);
$("#threshold").addEventListener("input", () => $("#thresholdVal").textContent = Number($("#threshold").value).toFixed(2));

$("#btnSaveSettings").onclick = async () => {
  const sel = document.querySelector("input[name=defModel]:checked");
  try {
    S.config = await api("/api/config", { method: "PUT", body: {
      model: sel ? sel.value : undefined,
      glossary: $("#glossary").value,
      diarization_threshold: parseFloat($("#threshold").value),
      record_dir: $("#recordDir").value.trim(),
      open_browser_on_start: $("#openBrowser").checked,
    } });
    toast("Ayarlar kaydedildi", "ok");
    loadConfigAndModels();
  } catch (e) { toast(e.message, "err"); }
};

let lastDlRunning = false;
function renderDownload(dl) {
  const box = $("#dlProgress");
  if (!dl) { box.classList.add("hidden"); return; }
  box.classList.toggle("hidden", !dl.running && !dl.error);
  const pct = dl.total ? Math.round(dl.done / dl.total * 100) : 0;
  $("#dlBar").style.width = (dl.running ? pct : 100) + "%";
  $("#dlMsg").textContent = dl.error ? `Hata: ${dl.error}` : `${dl.message || ""} %${pct}`;
  if (lastDlRunning && !dl.running) {
    if (dl.error) toast("Model indirilemedi: " + dl.error, "err");
    else { toast("Model indirildi", "ok"); if (S.view === "settings") loadSettings(); else loadConfigAndModels(); }
  }
  lastDlRunning = dl.running;
}

// ---------------------------------------------------------------- başlangıç
(async function init() {
  connectEvents();
  try { await loadConfigAndModels(); } catch (e) { toast(e.message, "err"); }
  loadDevices();
  try {
    const st = await api("/api/state");
    onState(st);
    if (!st.recording && st.last_test_id) S.reviewId = st.last_test_id;
    if (!S.reviewId) {
      const h = await api("/api/tests");
      if (h.tests.length) S.reviewId = h.tests[0].id;
    }
  } catch (_) { /* SSE güncelleyecek */ }
})();
