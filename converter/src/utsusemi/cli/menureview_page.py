# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The menu-review page (`cli.menureview`; ruling LR-356): one HTML document with its script, no outside resource.
Each menu screen at the PSP's 480 x 272, twice the size, with a margin past the screen's edge; its buttons drawn where
the offsets put them (the one selected under the cursor's look) with their outlines over them. The owner selects a
button (a click), moves it or the screen's whole group (the mode; G switches it) by dragging or with the arrow keys
(1 px, with Shift 5 px; a column's single button sideways only), resets a screen or all, and saves. The page warns,
as the conversion's check does (`ir.menupos.check`), of a moved button leaving the screen and of two buttons moved
against each other that overlap; Save is refused while a warning stands. Its text is Russian (it is addressed to the
owner), held in `menureview_strings.json` beside this module."""

from __future__ import annotations

import json
from pathlib import Path

STRINGS_FILE = Path(__file__).with_name("menureview_strings.json")  # the page's text, in Russian (the owner reads it)

PAGE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title></title>
<style>
  :root { color-scheme: dark; }
  body { margin: 0; font: 14px/1.4 -apple-system, "Helvetica Neue", sans-serif; background: #1d1f22; color: #dde; }
  header { display: flex; gap: 12px; align-items: center; padding: 8px 14px; background: #26292d;
           border-bottom: 1px solid #333; flex-wrap: wrap; }
  header b { font-size: 15px; }
  main { display: flex; gap: 14px; padding: 12px 14px; align-items: flex-start; }
  nav { display: flex; flex-direction: column; gap: 4px; min-width: 150px; }
  nav button { text-align: left; }
  button { font: inherit; color: #eef; background: #33373c; border: 1px solid #4a4f56; border-radius: 5px;
           padding: 4px 10px; cursor: pointer; }
  button:hover { background: #3c4148; }
  button.on { background: #2f5d8a; border-color: #4d86bd; }
  button.warn { border-color: #c44; }
  button:disabled { opacity: .45; cursor: default; }
  .moved::after { content: " \2022"; color: #fc6; }
  canvas { background: #111; border-radius: 4px; cursor: crosshair; image-rendering: pixelated; outline: none; }
  aside { min-width: 260px; max-width: 340px; }
  .box { background: #26292d; border: 1px solid #333; border-radius: 6px; padding: 8px 10px; margin-bottom: 10px; }
  .muted { color: #99a; }
  #problems li { color: #f88; }
  #status.ok { color: #8d8; } #status.bad { color: #f88; }
  code { color: #fc9; }
  label { margin-right: 10px; }
</style>
</head>
<body>
<header>
  <b data-s="title"></b>
  <span class="muted" id="source"></span>
  <span><span data-s="mode"></span>
    <label><input type="radio" name="mode" value="one" checked> <span data-s="mode_one"></span></label>
    <label><input type="radio" name="mode" value="group"> <span data-s="mode_group"></span></label>
  </span>
  <button id="reset" data-s="reset"></button>
  <button id="resetall" data-s="reset_all"></button>
  <button id="save" data-s="save"></button>
  <span id="status"></span>
</header>
<main>
  <nav id="screens"></nav>
  <div>
    <canvas id="view" tabindex="0"></canvas>
    <div class="muted" data-s="help"></div>
  </div>
  <aside>
    <div class="box" id="info"></div>
    <div class="box" id="removable"></div>
    <div class="box"><b data-s="warnings"></b><ul id="problems"></ul>
      <div class="muted" id="noproblems" data-s="none"></div></div>
    <div class="box muted" id="note"></div>
  </aside>
</main>
<script>
"use strict";
const TOKEN = "__TOKEN__";
const S = __STRINGS__;
const SCALE = 2, MARGIN = 24;
let L = null, W = 480, H = 272, cur = 0, sel = null, state = {}, saved = "{}";
const imgs = new Map();
const cv = document.getElementById("view"), cx = cv.getContext("2d");

function img(id) {
  if (!imgs.has(id)) { const i = new Image(); i.onload = draw; i.src = "/pic/" + id + ".png"; imgs.set(id, i); }
  return imgs.get(id);
}
function scr() { return L.screens[cur]; }
function moves(name) {
  if (!state[name]) state[name] = {group: [0, 0], buttons: {}, removed: []};
  return state[name];
}
function off(name, key) {
  const m = moves(name), b = m.buttons[key] || [0, 0];
  return [m.group[0] + b[0], m.group[1] + b[1]];
}
function placed(s, b) { const o = off(s.name, b.key); return {x: b.x + o[0], y: b.y + o[1], o: o}; }
function shown(s) { const gone = moves(s.name).removed; return s.buttons.filter(b => !gone.includes(b.key)); }
function clean(st) {
  const out = {};
  for (const s of L.screens) {
    const m = st[s.name]; if (!m) continue;
    const e = {};
    if (m.group[0] || m.group[1]) e.group = m.group.slice();
    const bs = {};
    for (const k of Object.keys(m.buttons).sort()) { const v = m.buttons[k]; if (v[0] || v[1]) bs[k] = v.slice(); }
    if (Object.keys(bs).length) e.buttons = bs;
    if (m.removed && m.removed.length) e.removed = m.removed.slice().sort();
    if (Object.keys(e).length) out[s.name] = e;
  }
  return out;
}
// The conversion's check (ir.menupos.check): a moved button inside the screen, buttons moved against each other apart.
function problems(s) {
  const bad = [], set = new Set(), bs = shown(s);
  for (const b of bs) {
    const p = placed(s, b);
    if ((p.o[0] || p.o[1]) && (p.x < 0 || p.y < 0 || p.x + b.w > W || p.y + b.h > H)) {
      bad.push(b.key + " " + S.leaves); set.add(b.key);
    }
  }
  for (let i = 0; i < bs.length; i++) for (let j = i + 1; j < bs.length; j++) {
    const a = bs[i], b = bs[j], pa = placed(s, a), pb = placed(s, b);
    if (pa.o[0] === pb.o[0] && pa.o[1] === pb.o[1]) continue;
    if (!a.box || !b.box) continue;
    const A = [pa.x + a.box[0], pa.y + a.box[1], pa.x + a.box[2], pa.y + a.box[3]];
    const B = [pb.x + b.box[0], pb.y + b.box[1], pb.x + b.box[2], pb.y + b.box[3]];
    if (A[0] < B[2] && B[0] < A[2] && A[1] < B[3] && B[1] < A[3]) {
      bad.push(a.key + " " + S.over + " " + b.key); set.add(a.key); set.add(b.key);
    }
  }
  return {bad, set};
}
function allProblems() {
  let n = 0;
  for (const s of L.screens) n += problems(s).bad.length;
  return n;
}
function blit(id, x, y) {
  const i = img(id);
  if (i.complete && i.naturalWidth) cx.drawImage(i, (MARGIN + x) * SCALE, (MARGIN + y) * SCALE, i.naturalWidth * SCALE,
                                                  i.naturalHeight * SCALE);
}
function draw() {
  if (!L) return;
  const s = scr();
  cx.imageSmoothingEnabled = false;
  cx.fillStyle = "#15171a"; cx.fillRect(0, 0, cv.width, cv.height);
  cx.save();
  cx.beginPath(); cx.rect(MARGIN * SCALE, MARGIN * SCALE, W * SCALE, H * SCALE); cx.clip();
  if (s.dim) {
    const g = cx.createLinearGradient(0, MARGIN * SCALE, 0, (MARGIN + H) * SCALE);
    g.addColorStop(0, "#6b7684"); g.addColorStop(1, "#4a4f45");
    cx.fillStyle = g; cx.fillRect(MARGIN * SCALE, MARGIN * SCALE, W * SCALE, H * SCALE);
    cx.fillStyle = "rgba(0,0,0,0.5)"; cx.fillRect(MARGIN * SCALE, MARGIN * SCALE, W * SCALE, H * SCALE);
  }
  for (const u of s.under) blit(u[0], u[1], u[2]);
  cx.restore();
  for (const b of shown(s)) {
    const p = placed(s, b), ds = (sel === b.key) ? b.cursor : b.shown;
    for (const d of ds) blit(d[0], p.x + d[1], p.y + d[2]);
  }
  if (s.name === "confirm") {  // the question's line above Yes (ui_panel.c ask_art)
    const yes = s.buttons.find(b => b.key === "confirm_yes");
    if (yes) {
      const p = placed(s, yes), y = p.y - L.ask[1] - L.ask[2];
      cx.setLineDash([6, 4]); cx.strokeStyle = "#9ab"; cx.lineWidth = 1;
      cx.strokeRect((MARGIN + L.ask[0]) * SCALE + .5, (MARGIN + y) * SCALE + .5, (W - 2 * L.ask[0]) * SCALE,
                    L.ask[2] * SCALE);
      cx.setLineDash([]); cx.fillStyle = "#9ab"; cx.font = "12px sans-serif";
      cx.fillText(S.question, (MARGIN + L.ask[0]) * SCALE + 6, (MARGIN + y) * SCALE + 14);
    }
  }
  const pr = problems(s);
  for (const b of shown(s)) {
    const p = placed(s, b);
    const bad = pr.set.has(b.key), mine = sel === b.key;
    cx.strokeStyle = bad ? "#ff4040" : mine ? "#ffd84a" : "rgba(120,200,255,0.55)";
    cx.lineWidth = bad || mine ? 2 : 1;
    cx.strokeRect((MARGIN + p.x) * SCALE + .5, (MARGIN + p.y) * SCALE + .5, b.w * SCALE - 1, b.h * SCALE - 1);
  }
  cx.strokeStyle = "#f2f2f2"; cx.lineWidth = 1;
  cx.strokeRect(MARGIN * SCALE - .5, MARGIN * SCALE - .5, W * SCALE + 1, H * SCALE + 1);
  panel(pr);
}
function panel(pr) {
  const s = scr(), m = moves(s.name);
  let t = "<b>" + (S.screens[s.name] || s.name) + "</b>" +
          (s.column ? " <span class='muted'>" + S.column + "</span>" : "") +
          "<br>" + S.group_offset + " <code>" + m.group[0] + ", " + m.group[1] + "</code>";
  if (sel) {
    const b = s.buttons.find(x => x.key === sel);
    if (b) {
      const p = placed(s, b), own = m.buttons[sel] || [0, 0];
      t += "<br><br>" + S.selected + " <code>" + sel + "</code><br>" + S.own_offset + " <code>" + own[0] + ", " +
           own[1] + "</code><br>" + S.at + " <code>" + p.x + ", " + p.y + "</code> (" + b.w + " x " + b.h + "), " +
           S.was + " <code>" + b.x + ", " + b.y + "</code>";
    }
  } else t += "<br><br><span class='muted'>" + S.no_selection + "</span>";
  document.getElementById("info").innerHTML = t;
  const rm = document.getElementById("removable"); rm.innerHTML = "";
  for (const k of s.removable) {
    const lab = document.createElement("label"), cb = document.createElement("input");
    cb.type = "checkbox"; cb.checked = m.removed.includes(k);
    cb.onchange = () => {
      m.removed = cb.checked ? [...m.removed, k] : m.removed.filter(x => x !== k);
      if (sel === k) sel = null;
      status(""); draw();
    };
    lab.appendChild(cb); lab.appendChild(document.createTextNode(" " + S.remove + " " + (S.buttons[k] || k)));
    rm.appendChild(lab);
    const note = document.createElement("div"); note.className = "muted"; note.textContent = S.remove_note;
    rm.appendChild(note);
  }
  rm.style.display = s.removable.length ? "" : "none";
  const ul = document.getElementById("problems"); ul.innerHTML = "";
  for (const s2 of L.screens) for (const w of problems(s2).bad) {
    const li = document.createElement("li"); li.textContent = (S.screens[s2.name] || s2.name) + ": " + w;
    ul.appendChild(li);
  }
  const total = allProblems();
  document.getElementById("noproblems").style.display = total ? "none" : "";
  document.getElementById("note").textContent = s.column ? S.note_column : S.note_free;
  const dirty = JSON.stringify(clean(state)) !== saved;
  const sv = document.getElementById("save");
  sv.disabled = total > 0 || !dirty;
  sv.textContent = dirty ? S.save : S.saved;
  nav();
}
function nav() {
  const n = document.getElementById("screens"); n.innerHTML = "";
  const c = clean(state);
  L.screens.forEach((s, i) => {
    const b = document.createElement("button");
    b.textContent = S.screens[s.name] || s.name;
    b.className = (i === cur ? "on " : "") + (problems(s).bad.length ? "warn " : "") + (c[s.name] ? "moved" : "");
    b.onclick = () => { cur = i; sel = null; draw(); cv.focus(); };
    n.appendChild(b);
  });
}
function mode() { return document.querySelector("input[name=mode]:checked").value; }
function shift(dx, dy) {
  const s = scr(), m = moves(s.name);
  if (mode() === "group") { m.group = [m.group[0] + dx, m.group[1] + dy]; }
  else if (sel) {
    if (s.column) dy = 0;
    const v = m.buttons[sel] || [0, 0];
    m.buttons[sel] = [v[0] + dx, v[1] + dy];
  }
  status("");
  draw();
}
function at(ev) {
  const r = cv.getBoundingClientRect();
  return [Math.floor((ev.clientX - r.left) * (cv.width / r.width) / SCALE) - MARGIN,
          Math.floor((ev.clientY - r.top) * (cv.height / r.height) / SCALE) - MARGIN];
}
function hit(x, y) {
  const s = scr(), bs = shown(s);
  for (let i = bs.length - 1; i >= 0; i--) {
    const b = bs[i], p = placed(s, b);
    if (x >= p.x && y >= p.y && x < p.x + b.w && y < p.y + b.h) return b.key;
  }
  return null;
}
let drag = null;
cv.addEventListener("mousedown", ev => {
  const [x, y] = at(ev), k = hit(x, y);
  if (k) sel = k;
  if (k || mode() === "group") drag = {x, y};
  cv.focus(); draw();
});
window.addEventListener("mousemove", ev => {
  if (!drag) return;
  const [x, y] = at(ev);
  const dx = x - drag.x, dy = y - drag.y;
  if (!dx && !dy) return;
  if (mode() === "one" && !sel) return;
  shift(dx, (mode() === "one" && scr().column) ? 0 : dy);
  drag = {x, y: (mode() === "one" && scr().column) ? drag.y : y};
});
window.addEventListener("mouseup", () => { drag = null; });
cv.addEventListener("keydown", ev => {
  const step = ev.shiftKey ? 5 : 1;
  const d = {ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step]}[ev.key];
  if (d) { ev.preventDefault(); shift(d[0], d[1]); return; }
  if (ev.key === "g" || ev.key === "G") {
    const r = document.querySelector("input[name=mode][value=" + (mode() === "one" ? "group" : "one") + "]");
    r.checked = true; draw();
  }
  if (ev.key === "Escape") { sel = null; draw(); }
});
document.querySelectorAll("input[name=mode]").forEach(r => r.addEventListener("change", () => { draw(); cv.focus(); }));
document.getElementById("reset").onclick = () => {
  const gone = moves(scr().name).removed;
  state[scr().name] = {group: [0, 0], buttons: {}, removed: gone}; status(""); draw();
};
document.getElementById("resetall").onclick = () => {
  for (const name of Object.keys(state)) state[name] = {group: [0, 0], buttons: {}, removed: state[name].removed};
  status(""); draw();
};
document.getElementById("save").onclick = async () => {
  const body = JSON.stringify({screens: clean(state)});
  const r = await fetch("/api/save", {method: "POST", headers: {"Content-Type": "application/json", "X-Token": TOKEN},
                                      body});
  const doc = await r.json();
  if (r.ok) { saved = JSON.stringify(doc.saved); status(S.saved_ok, true); }
  else status(S.refused + doc.error, false);
  draw();
};
function status(t, ok) {
  const e = document.getElementById("status");
  e.textContent = t; e.className = ok === undefined ? "" : ok ? "ok" : "bad";
}
window.addEventListener("beforeunload", ev => {
  if (L && JSON.stringify(clean(state)) !== saved) { ev.preventDefault(); ev.returnValue = ""; }
});
document.title = S.title;
document.querySelectorAll("[data-s]").forEach(e => { e.textContent = S[e.dataset.s]; });
(async () => {
  L = await (await fetch("/api/layout")).json();
  W = L.screen[0]; H = L.screen[1];
  cv.width = (W + 2 * MARGIN) * SCALE; cv.height = (H + 2 * MARGIN) * SCALE;
  for (const [name, m] of Object.entries(L.offsets)) {
    state[name] = {group: (m.group || [0, 0]).slice(), buttons: JSON.parse(JSON.stringify(m.buttons || {})),
                   removed: (m.removed || []).slice()};
  }
  saved = JSON.stringify(clean(state));
  document.getElementById("source").textContent = L.source === "jp" ? S.source_jp : S.source_en;
  draw(); cv.focus();
})();
</script>
</body>
</html>
"""


def strings() -> dict[str, object]:
    """The page's text (Russian: the owner reads it), every key the page names."""
    doc = json.loads(STRINGS_FILE.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or not all(isinstance(v, (str, dict)) for v in doc.values()):
        raise ValueError(f"{STRINGS_FILE.name} is not the page's strings")
    return doc


def render(token: str) -> bytes:
    """The page with the server's token (hex) for its POSTs and its text."""
    if not token.isalnum():
        raise ValueError("a token that is not hex")
    text = json.dumps(strings(), ensure_ascii=True).replace("</", "<\\/")
    return PAGE.replace("__TOKEN__", token).replace("__STRINGS__", text).encode("utf-8")
