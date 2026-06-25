"use strict";

const S = {
  projects: [], project: null, defaults: null, adapters: [],
  characters: [], equipment: [],
  genEquip: new Set(), expEquip: new Set(),
};

// --- tiny helpers -----------------------------------------------------------
const $ = (s) => document.querySelector(s);
const el = (t, props = {}, kids = []) => {
  const e = document.createElement(t);
  Object.entries(props).forEach(([k, v]) => {
    if (k === "class") e.className = v;
    else if (k === "html") e.innerHTML = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  });
  (Array.isArray(kids) ? kids : [kids]).forEach((c) =>
    e.appendChild(typeof c === "string" ? document.createTextNode(c) : c));
  return e;
};
function toast(msg, ok = true) {
  const t = $("#toast");
  t.textContent = msg;
  t.style.borderColor = ok ? "var(--line)" : "var(--bad)";
  t.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("show"), 3000);
}
async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch (e) {}
    throw new Error(detail);
  }
  return res.status === 204 ? null : res.json();
}

// --- tabs -------------------------------------------------------------------
document.querySelectorAll("#tabs button").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll("#tabs button").forEach((x) => x.classList.remove("active"));
    document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    $("#tab-" + b.dataset.tab).classList.add("active");
  }));

// --- bootstrap --------------------------------------------------------------
async function boot() {
  S.defaults = await api("/api/defaults");
  S.adapters = await api("/api/adapters");
  await refreshProjects();
  bindGlobal();
}

async function refreshProjects() {
  S.projects = await api("/api/projects");
  const sel = $("#projectSelect");
  sel.innerHTML = "";
  if (!S.projects.length) {
    sel.appendChild(el("option", { value: "" }, "（プロジェクト未作成）"));
  }
  S.projects.forEach((p) =>
    sel.appendChild(el("option", { value: p.id }, `#${p.id} ${p.name}`)));
  if (S.projects.length) {
    sel.value = S.project ? S.project.id : S.projects[S.projects.length - 1].id;
    await selectProject(parseInt(sel.value));
  }
}

async function selectProject(pid) {
  S.project = await api("/api/projects/" + pid);
  S.characters = await api(`/api/projects/${pid}/characters`);
  S.equipment = await api(`/api/projects/${pid}/equipment`);
  S.genEquip.clear(); S.expEquip.clear();
  renderAll();
}

function bindGlobal() {
  $("#projectSelect").addEventListener("change", (e) => {
    if (e.target.value) selectProject(parseInt(e.target.value));
  });
  $("#createProjectBtn").addEventListener("click", async () => {
    const name = $("#newProjectName").value.trim();
    if (!name) return toast("プロジェクト名を入力", false);
    const p = await api("/api/projects", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    $("#newProjectName").value = "";
    S.project = p;
    await refreshProjects();
    toast(`プロジェクト「${name}」を作成`);
  });
  $("#createCharBtn").addEventListener("click", createCharacter);
  $("#createEquipBtn").addEventListener("click", createEquipment);
  $("#generateBtn").addEventListener("click", doGenerate);
  $("#contactBtn").addEventListener("click", showContactSheet);
  $("#exportBtn").addEventListener("click", doExport);
  $("#equipSlot").addEventListener("change", () => {
    $("#equipCatField").style.display =
      $("#equipSlot").value === "weapon" ? "" : "none";
  });
}

// --- render -----------------------------------------------------------------
function renderAll() {
  renderSpec(); renderStyle(); renderChars(); renderEquipForm();
  renderEquipList(); renderGenerate(); renderExport();
}

function renderSpec() {
  const c = $("#specCard");
  if (!S.project) { c.innerHTML = '<div class="empty">プロジェクトを作成/選択してください</div>'; return; }
  const sp = S.project.spec;
  c.innerHTML = "";
  c.appendChild(el("div", { class: "kv" }, [
    el("div", {}, "解像度/グリッド"), el("div", {}, `${sp.base.cell_size}px 四方`),
    el("div", {}, "方向"), el("div", {}, sp.base.directions.join(" / ")),
    el("div", {}, "命名規則"), el("div", { class: "muted" }, sp.base.naming_pattern),
    el("div", {}, "装備スロット"), el("div", {}, sp.slots.slots.join(", ")),
    el("div", {}, "レイヤー順序"), el("div", {}, sp.layers.base_order.join(" → ")),
    el("div", {}, "武器カテゴリ"), el("div", {}, sp.weapon_categories.map((w) => w.name).join(" / ")),
    el("div", {}, "アニメ template"), el("div", {}, Object.keys(sp.animations).join(", ")),
  ]));
  const pal = el("div", { class: "palette", style: "margin-top:12px" },
    sp.base.palette.map((h) => el("div", { class: "sw", style: `background:${h}`, title: h })));
  c.appendChild(el("label", { style: "margin-top:14px" }, "確定パレット"));
  c.appendChild(pal);
}

function renderStyle() {
  const c = $("#styleCard");
  if (!S.project) { c.innerHTML = '<div class="empty">—</div>'; return; }
  const st = S.project.spec.style;
  c.innerHTML = "";
  c.appendChild(el("div", { class: "kv" }, [
    el("div", {}, "スタイル名"), el("div", {}, st.name),
    el("div", {}, "陰影"), el("div", {}, st.shading),
    el("div", {}, "線の太さ"), el("div", {}, String(st.line_weight)),
    el("div", {}, "FIX状態"),
    el("div", {}, el("span", { class: "badge " + (st.locked ? "approved" : "pending") },
      st.locked ? "FIX済み" : "未FIX")),
  ]));
  const btn = el("button", { class: "btn sm", style: "margin-top:12px",
    onclick: toggleStyleLock }, st.locked ? "FIXを解除" : "スタイルをFIX");
  c.appendChild(btn);
}

async function toggleStyleLock() {
  const spec = JSON.parse(JSON.stringify(S.project.spec));
  spec.style.locked = !spec.style.locked;
  S.project = await api(`/api/projects/${S.project.id}/spec`, {
    method: "PUT", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ spec }),
  });
  renderStyle();
  toast(spec.style.locked ? "スタイルをFIXしました" : "FIXを解除");
}

function renderChars() {
  const wrap = $("#charList");
  wrap.innerHTML = "";
  if (!S.characters.length) {
    wrap.appendChild(el("div", { class: "card" }, el("div", { class: "empty" }, "キャラ未登録")));
    return;
  }
  S.characters.forEach((ch) => {
    const card = el("div", { class: "card" });
    const head = el("div", { class: "row" }, [
      el("strong", {}, ch.name),
      el("span", { class: "tag" }, `#${ch.id}`),
      el("span", { class: "badge " + (ch.canonical_path ? "approved" : "pending") },
        ch.canonical_path ? "同一性ロック済み" : "正典未設定"),
    ]);
    card.appendChild(head);
    const id = ch.identity || {};
    const kv = el("div", { class: "kv", style: "margin-top:10px" }, [
      el("div", {}, "identity seed"), el("div", {}, String(id.seed)),
      el("div", {}, "主要色"),
      el("div", {}, el("div", { class: "palette" },
        (id.dominant_colors || []).map((h) =>
          el("div", { class: "sw", style: `background:${h}`, title: h })))),
    ]);
    card.appendChild(kv);
    if (ch.canonical_url) {
      card.appendChild(el("img", { src: ch.canonical_url, style:
        "max-width:96px;margin-top:10px;border:1px solid var(--line);border-radius:6px;image-rendering:pixelated" }));
    }
    const up = el("div", { class: "row", style: "margin-top:10px" });
    const file = el("input", { type: "file", accept: "image/*" });
    up.appendChild(el("label", {}, "正典(正面1枚)をアップロード→同一性ロック"));
    up.appendChild(file);
    up.appendChild(el("button", { class: "btn sm", onclick: () => uploadCanonical(ch.id, file) }, "ロック"));
    card.appendChild(up);
    wrap.appendChild(card);
  });
}

async function createCharacter() {
  if (!S.project) return toast("先にプロジェクトを作成", false);
  const name = $("#charName").value.trim();
  if (!name) return toast("キャラ名を入力", false);
  await api(`/api/projects/${S.project.id}/characters`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  $("#charName").value = "";
  S.characters = await api(`/api/projects/${S.project.id}/characters`);
  renderChars(); renderGenerate(); renderExport();
  toast(`キャラ「${name}」を追加`);
}

async function uploadCanonical(cid, fileInput) {
  if (!fileInput.files.length) return toast("画像を選択", false);
  const fd = new FormData();
  fd.append("file", fileInput.files[0]);
  await api(`/api/characters/${cid}/canonical`, { method: "POST", body: fd });
  S.characters = await api(`/api/projects/${S.project.id}/characters`);
  renderChars();
  toast("同一性ロック完了（identity descriptor を抽出）");
}

function renderEquipForm() {
  if (!S.project) return;
  const slots = S.project.spec.slots.slots;
  const ss = $("#equipSlot");
  ss.innerHTML = "";
  slots.forEach((s) => ss.appendChild(el("option", { value: s }, s)));
  const cs = $("#equipCat");
  cs.innerHTML = "";
  S.project.spec.weapon_categories.forEach((w) =>
    cs.appendChild(el("option", { value: w.id }, w.name)));
  $("#equipCatField").style.display = ss.value === "weapon" ? "" : "none";
}

async function createEquipment() {
  if (!S.project) return toast("先にプロジェクトを作成", false);
  const slot = $("#equipSlot").value;
  const name = $("#equipName").value.trim();
  if (!name) return toast("装備名を入力", false);
  const body = { slot, name, color: $("#equipColor").value };
  if (slot === "weapon") body.category = $("#equipCat").value;
  await api(`/api/projects/${S.project.id}/equipment`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  $("#equipName").value = "";
  S.equipment = await api(`/api/projects/${S.project.id}/equipment`);
  renderEquipList(); renderGenerate(); renderExport();
  toast(`装備「${name}」を追加`);
}

function renderEquipList() {
  const c = $("#equipList");
  if (!S.equipment.length) { c.innerHTML = '<div class="empty">装備未登録</div>'; return; }
  c.innerHTML = "";
  const tbl = el("table", {}, [
    el("tr", {}, [el("th", {}, "ID"), el("th", {}, "スロット"), el("th", {}, "名前"),
      el("th", {}, "武器カテゴリ"), el("th", {}, "色")]),
  ]);
  S.equipment.forEach((e) => tbl.appendChild(el("tr", {}, [
    el("td", {}, "#" + e.id), el("td", {}, e.slot), el("td", {}, e.name),
    el("td", {}, e.category || "—"),
    el("td", {}, el("span", { class: "sw", style: `background:${e.color || "#888"};display:inline-block` })),
  ])));
  c.appendChild(tbl);
}

// --- generate ---------------------------------------------------------------
function renderGenerate() {
  if (!S.project) return;
  fillCharSelect($("#genChar"));
  const ad = $("#genAdapter");
  const prev = ad.value;
  ad.innerHTML = "";
  S.adapters.forEach((a) => {
    const o = el("option", { value: a.name }, a.label + (a.available ? "" : "（利用不可）"));
    if (!a.available) o.disabled = true;
    ad.appendChild(o);
  });
  // default to the previously chosen, else the first *available* backend
  const firstAvail = S.adapters.find((a) => a.available);
  ad.value = (prev && S.adapters.find((a) => a.name === prev && a.available))
    ? prev : (firstAvail ? firstAvail.name : S.adapters[0].name);
  ad.onchange = updateAdapterNote; updateAdapterNote();
  const wc = $("#genWeapon");
  wc.innerHTML = "";
  S.project.spec.weapon_categories.forEach((w) =>
    wc.appendChild(el("option", { value: w.id }, w.name)));
  const an = $("#genAnim");
  an.innerHTML = "";
  an.appendChild(el("option", { value: "STATIC" }, "STATIC（静止画・8方向）"));
  Object.keys(S.project.spec.animations).forEach((k) =>
    an.appendChild(el("option", { value: k }, k)));
  renderEquipPills($("#genEquipPills"), S.genEquip, renderGenerate);
  renderGenResults();
}

function updateAdapterNote() {
  const a = S.adapters.find((x) => x.name === $("#genAdapter").value);
  const note = $("#genAdapterNote");
  if (!a) { note.textContent = ""; return; }
  if (a.name === "codex") note.textContent = a.available
    ? "→ ChatGPTサブスク課金枠で gpt-image 生成（API課金なし）。"
    : "→ codex CLI 未検出。`codex login` 後に利用可。";
  else if (a.name === "openai") note.textContent = a.available
    ? "→ OpenAI画像APIで生成（API従量課金）。"
    : "→ OPENAI_API_KEY が必要です。";
  else if (a.async_human) note.textContent = "→ handoffパケットを書き出し、生成後に各セルで取込。";
  else note.textContent = "→ テスト用ダミー画像（本番絵ではない）。";
}

function fillCharSelect(sel) {
  const cur = sel.value;
  sel.innerHTML = "";
  S.characters.forEach((c) => sel.appendChild(el("option", { value: c.id }, c.name)));
  if (cur) sel.value = cur;
}

function renderEquipPills(container, set, rerender) {
  container.innerHTML = "";
  if (!S.equipment.length) {
    container.appendChild(el("span", { class: "muted" }, "装備未登録（装備なし＝ベース体）"));
    return;
  }
  S.equipment.forEach((e) => {
    const sel = set.has(e.id);
    container.appendChild(el("span", {
      class: "pill" + (sel ? " sel" : ""),
      onclick: () => { sel ? set.delete(e.id) : set.add(e.id); rerender(); },
    }, `${e.slot}:${e.name}`));
  });
}

async function doGenerate() {
  if (!S.characters.length) return toast("先にキャラを追加", false);
  const body = {
    character_id: parseInt($("#genChar").value),
    adapter: $("#genAdapter").value,
    equipment_ids: [...S.genEquip],
    weapon_category: $("#genWeapon").value,
    anim: $("#genAnim").value,
    mirror: $("#genMirror").checked,
  };
  $("#generateBtn").disabled = true;
  $("#generateBtn").textContent = "生成中…";
  try {
    await api(`/api/projects/${S.project.id}/generate`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    await renderGenResults();
    toast("生成完了。各フレームをレビューしてください。");
  } catch (e) { toast("生成失敗: " + e.message, false); }
  finally {
    $("#generateBtn").disabled = false;
    $("#generateBtn").textContent = "8方向を生成";
  }
}

async function renderGenResults() {
  const wrap = $("#genResults");
  const cid = parseInt($("#genChar").value);
  if (!cid) { wrap.innerHTML = ""; return; }
  const gens = await api(`/api/projects/${S.project.id}/generations?character_id=${cid}`);
  const active = gens.filter((g) => g.status !== "rejected");
  if (!active.length) { wrap.innerHTML = '<div class="empty">まだ生成がありません</div>'; return; }
  // group by anim+equip
  const groups = {};
  active.forEach((g) => {
    const key = `${g.anim} / ${g.equip_set.length ? "equip[" + g.equip_set.join(",") + "]" : "ベース体"}`;
    (groups[key] = groups[key] || []).push(g);
  });
  wrap.innerHTML = "";
  Object.entries(groups).forEach(([key, list]) => {
    const card = el("div", { class: "card" });
    card.appendChild(el("h2", {}, key));
    const grid = el("div", { class: "grid8" });
    list.sort((a, b) => a.direction.localeCompare(b.direction) || a.frame - b.frame);
    list.forEach((g) => grid.appendChild(genCell(g)));
    card.appendChild(grid);
    wrap.appendChild(card);
  });
}

function genCell(g) {
  const cell = el("div", { class: "sprite-cell" });
  if (g.url) cell.appendChild(el("img", { src: g.url + "?t=" + Date.now() }));
  else cell.appendChild(el("div", { class: "empty", style: "height:96px;display:flex;align-items:center;justify-content:center" }, "未生成"));
  const mirrored = g.adapter === "mirror" || (g.params && g.params.mirrored_from);
  cell.appendChild(el("div", { class: "dir" },
    `${g.direction}${g.anim !== "STATIC" ? " f" + g.frame : ""}${mirrored ? " ↔反転" : ""}`));
  cell.appendChild(el("span", { class: "badge " + g.status }, statusLabel(g.status)));
  const acts = el("div", { class: "row", style: "justify-content:center;margin-top:6px" });
  if (g.status === "awaiting_upload") {
    const file = el("input", { type: "file", accept: "image/*", style: "max-width:130px" });
    acts.appendChild(file);
    acts.appendChild(el("button", { class: "btn sm", onclick: () => uploadGen(g.id, file) }, "取込"));
  } else {
    acts.appendChild(el("button", { class: "btn sm ok", onclick: () => review(g.id, "approved") }, "承認"));
    acts.appendChild(el("button", { class: "btn sm bad", onclick: () => review(g.id, "rejected") }, "却下"));
    acts.appendChild(el("button", { class: "btn sm ghost", onclick: () => retry(g.id) }, "再生成"));
  }
  cell.appendChild(acts);
  return cell;
}

function statusLabel(s) {
  return { pending: "未レビュー", approved: "承認", rejected: "却下", awaiting_upload: "取込待ち" }[s] || s;
}

async function review(gid, decision) {
  await api(`/api/generations/${gid}/review`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision }),
  });
  await renderGenResults();
}
async function retry(gid) {
  await api(`/api/generations/${gid}/retry`, { method: "POST" });
  await renderGenResults();
  toast("再生成しました（履歴は retry_of で追跡）");
}
async function uploadGen(gid, fileInput) {
  if (!fileInput.files.length) return toast("画像を選択", false);
  const fd = new FormData();
  fd.append("file", fileInput.files[0]);
  await api(`/api/generations/${gid}/upload`, { method: "POST", body: fd });
  await renderGenResults();
  toast("取り込み完了");
}

async function showContactSheet() {
  const cid = parseInt($("#genChar").value);
  if (!cid) return toast("先にキャラを選択", false);
  const wrap = $("#contactWrap");
  wrap.innerHTML = '<div class="card"><div class="empty">生成中…</div></div>';
  try {
    const r = await api(`/api/projects/${S.project.id}/contact_sheet?character_id=${cid}`);
    wrap.innerHTML = "";
    const card = el("div", { class: "card" }, [
      el("h2", {}, "コンタクトシート（同一性の目視チェック用）"),
      el("p", { class: "hint" }, "列＝方向、行＝アニメ/装備セット。行をまたいで“別人化”していないか一括で確認。"),
      el("img", { src: r.url + "?t=" + Date.now(),
        style: "max-width:100%;background:#1c1c28;border:1px solid var(--line);border-radius:8px;image-rendering:pixelated" }),
    ]);
    wrap.appendChild(card);
  } catch (e) {
    wrap.innerHTML = "";
    toast("コンタクトシート失敗: " + e.message, false);
  }
}

// --- export -----------------------------------------------------------------
function renderExport() {
  if (!S.project) return;
  fillCharSelect($("#expChar"));
  renderEquipPills($("#expEquipPills"), S.expEquip, renderExport);
}

async function doExport() {
  if (!S.characters.length) return toast("先にキャラを追加", false);
  const body = {
    character_id: parseInt($("#expChar").value),
    equipment_ids: [...S.expEquip],
  };
  const c = $("#exportResult");
  c.innerHTML = '<div class="empty">エクスポート中…</div>';
  try {
    const res = await api(`/api/projects/${S.project.id}/export`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    c.innerHTML = "";
    c.appendChild(el("div", { class: "kv" }, [
      el("div", {}, "行数(方向×アニメ)"), el("div", {}, String(res.rows)),
      el("div", {}, "総フレーム"), el("div", {}, String(res.frames)),
    ]));
    c.appendChild(el("div", { class: "row", style: "margin:12px 0" }, [
      el("a", { class: "dl", href: res.sheet_url, download: "" }, "⬇ sheet.png"),
      el("a", { class: "dl", href: res.atlas_url, download: "" }, "⬇ atlas.json"),
      el("a", { class: "dl", href: res.tres_url, download: "" }, "⬇ sprite_frames.tres (Godot)"),
    ]));
    c.appendChild(el("img", { src: res.sheet_url + "?t=" + Date.now(),
      style: "max-width:100%;background:#222;border:1px solid var(--line);border-radius:8px;image-rendering:pixelated" }));
    toast("エクスポート完了");
  } catch (e) {
    c.innerHTML = "";
    c.appendChild(el("div", { class: "empty" }, "失敗: " + e.message));
    toast("エクスポート失敗: " + e.message, false);
  }
}

boot().catch((e) => toast("初期化失敗: " + e.message, false));
