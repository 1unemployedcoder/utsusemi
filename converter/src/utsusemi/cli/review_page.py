# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The frame-review page (decision D5 of wave 4, ruling W4-R5): one HTML document with its script, its user-facing
text in Russian (it is addressed to the owner) held in one table, `review_strings.json` beside this module, which the
page reads by key. The page lists the review groups (`/api/shots`: those that need a decision first - faces that do not
fit, text, no face found, event and special CGs before backgrounds -, then the rest for batch approval), shows each
group's key frame (`/frame/<shot>.png`, its first shot's) with the screen's window over it at the camera's offset, lets
the owner move it, choose the mode (fixed, fit, pan with its end and time; crop with scroll for a text-bearing picture)
and approve the group, one of its shots alone, or a selection of groups (`/api/decide`, with the page's token), and
counts the groups and shots decided. Its movies' tab (`/api/movies`; ADR-0035, ruling LR-144) shows each movie's frame
at the moment the owner picks (`/movie/<id>/<ms>.png`, the whole 4:3 frame at 3/8) with the crop band over it and,
beside it, the screen as the PSP will show it; he picks the band's row (the middle by default), a stretch or a fit with
bars and approves it (`/api/movie`)."""

from __future__ import annotations

import json
from pathlib import Path

from ..common import ConverterError


class PageError(ConverterError):
    """The page's strings table is not one."""


STRINGS_FILE = Path(__file__).with_name("review_strings.json")  # the page's text, in Russian (the owner reads it)

PAGE = """<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><title></title>
<style>
body { font: 14px -apple-system, sans-serif; margin: 16px; background: #f4f4f4; color: #222; }
header { position: sticky; top: 0; background: #f4f4f4; padding: 8px 0; z-index: 2; }
.tabs button.on { font-weight: bold; }
.grid { display: flex; flex-wrap: wrap; gap: 16px; }
.card { background: #fff; padding: 8px; width: __CANVAS_W__px; border-radius: 6px; }
.frame { position: relative; width: __CANVAS_W__px; height: __CANVAS_H__px; background: #000; overflow: hidden; }
.frame img { width: __CANVAS_W__px; height: __CANVAS_H__px; display: block; }
.shade { position: absolute; left: 0; width: __CANVAS_W__px; background: rgba(0,0,0,0.55); }
.window { position: absolute; left: 0; width: __WINDOW_W__px; border: 2px solid #ffcc00; }
.panel { position: absolute; left: 0; bottom: 0; width: 100%; background: rgba(40,90,200,0.35); }
.reasons { color: #a33; min-height: 1.2em; }
.done { color: #2a7; }
label { display: block; margin-top: 4px; }
small { color: #666; }
details { margin-top: 4px; }
.mcard { background: #fff; padding: 8px; border-radius: 6px; }
.mrow { display: flex; gap: 12px; align-items: flex-start; }
.mframe { position: relative; background: #000; overflow: hidden; }
.mframe img { display: block; }
.mshade { position: absolute; left: 0; width: 100%; background: rgba(0,0,0,0.55); }
.mband { position: absolute; left: 0; width: 100%; box-sizing: border-box; border: 2px solid #ffcc00; }
canvas.screen { background: #000; display: block; }
</style></head>
<body>
<header>
  <h1 id="title"></h1>
  <div id="progress"></div>
  <div class="tabs"><button id="tab_needs"></button> <button id="tab_rest"></button>
    <button id="tab_movies"></button>
    <label><input type="checkbox" id="only_open" checked> <span id="only_open_label"></span></label></div>
  <div id="paging"><button id="prev"></button> <span id="page"></span> <button id="next"></button>
    <button id="select_page"></button> <button id="approve_selected"></button></div>
  <span id="status"></span>
  <small id="omits"></small>
</header>
<div class="grid" id="grid"></div>
<script>
const S = __STRINGS__;
const TOKEN = __TOKEN__;
const PER = 24, CANVAS_H = __CANVAS_H__, SCREEN_H = __SCREEN_H__, Y_MAX = CANVAS_H - SCREEN_H;
let groups = [], tab = "needs", page = 0;
const t = (k, v) => (S[k] || k).replace(/\\{(\\w+)\\}/g, (_, n) => v[n]);
for (const id of ["title", "tab_needs", "tab_rest", "tab_movies", "prev", "next", "select_page", "approve_selected",
                  "omits"])
  document.getElementById(id).textContent = S[id];
document.title = S.title;
document.getElementById("only_open_label").textContent = S.only_open;
function listed() {
  const open = document.getElementById("only_open").checked;
  return groups.filter(g => (g.needs ? "needs" : "rest") === tab && !(open && decided(g) === g.members.length));
}
async function load() {
  for (const b of document.querySelectorAll(".tabs button")) b.className = b.id === "tab_" + tab ? "on" : "";
  document.getElementById("paging").style.display = tab === "movies" ? "none" : "block";
  document.getElementById("omits").style.display = tab === "movies" ? "none" : "block";
  if (tab === "movies") return movies();
  const r = await fetch("/api/shots"); const d = await r.json(); groups = d.groups; show(d.progress);
}
async function movies() {
  const r = await fetch("/api/movies"); const d = await r.json();
  document.getElementById("progress").textContent = t("movies_progress", {n: d.done, m: d.movies.length});
  const grid = document.getElementById("grid"); grid.innerHTML = "";
  if (!d.movies.length) grid.textContent = S.movies_empty;
  for (const m of d.movies) grid.appendChild(movie(m, d));
}
function movie(m, d) {
  const [pw, ph] = d.preview, [sw, sh] = d.screen, k = pw / d.source[0];
  const c = document.createElement("div"); c.className = "mcard";
  c.innerHTML = `<b>${t("movie_title", {id: m.id})}</b> <span class="mstate"></span>
    <div class="mrow"><div><small>${S.movie_source}</small>
      <div class="mframe" style="width:${pw}px;height:${ph}px"><img width="${pw}" height="${ph}">
      <div class="mshade top"></div><div class="mshade bottom"></div><div class="mband"></div></div></div>
    <div><small>${S.movie_screen}</small><canvas class="screen" width="${sw}" height="${sh}"></canvas></div></div>
    <label>${S.movie_time} <input type="range" class="at" min="0" max="${m.duration_ms}" step="500" value="0">
      <span class="atv"></span></label>
    <label>${S.movie_mode} <select class="aspect"></select></label>
    <label class="bandrow">${S.movie_band} <input type="range" class="band" min="0" max="${d.band_max}" step="2">
      <span class="bandv"></span> <button class="middle">${S.movie_middle}</button></label>
    <button class="save">${S.approve}</button>`;
  const sel = c.querySelector(".aspect");
  for (const a of ["crop", "stretch", "fit"]) {
    const o = document.createElement("option"); o.value = a; o.textContent = S["aspect_" + a]; sel.appendChild(o);
  }
  const chosen = m.decision || {mode: "crop", band: null};
  let middle = chosen.band === null;
  sel.value = chosen.mode; c.querySelector(".band").value = middle ? d.middle : chosen.band;
  c.querySelector(".mstate").innerHTML = m.decision ? `<span class="done">${S.approved}</span>`
    : `<small>${S.movie_default}</small>`;
  const img = c.querySelector("img");
  const draw = () => {
    const mode = sel.value, band = middle ? d.middle : +c.querySelector(".band").value;
    c.querySelector(".bandrow").style.display = mode === "crop" ? "block" : "none";
    c.querySelector(".bandv").textContent = middle ? t("movie_band_middle", {row: band}) : band;
    c.querySelector(".atv").textContent = (+c.querySelector(".at").value / 1000).toFixed(1);
    const top = mode === "crop" ? band * k : 0, h = mode === "crop" ? d.crop_rows * k : ph;
    c.querySelector(".mband").style.cssText = `top:${top}px;height:${h}px`;
    c.querySelector(".mshade.top").style.cssText = `top:0;height:${top}px`;
    c.querySelector(".mshade.bottom").style.cssText = `top:${top + h}px;height:${Math.max(0, ph - top - h)}px`;
    const g = c.querySelector("canvas").getContext("2d");
    g.fillStyle = "#000"; g.fillRect(0, 0, sw, sh);
    if (!img.complete || !img.naturalWidth) return;
    if (mode === "fit") g.drawImage(img, 0, 0, pw, ph, (sw - d.fit_width) / 2, 0, d.fit_width, sh);
    else g.drawImage(img, 0, top, pw, h, 0, 0, sw, sh);
  };
  const frame = () => { img.src = `/movie/${m.id}/${+c.querySelector(".at").value}.png`; };
  img.onload = draw;
  c.querySelector(".at").onchange = frame;
  c.querySelector(".at").oninput = draw;
  sel.onchange = draw;
  c.querySelector(".band").oninput = () => { middle = false; draw(); };
  c.querySelector(".middle").onclick = () => { middle = true; draw(); };
  c.querySelector(".save").onclick = async () => {
    const mode = sel.value;
    const body = {movie: m.id, mode: mode, band: mode === "crop" && !middle ? +c.querySelector(".band").value : null};
    const r = await fetch("/api/movie", {method: "POST",
      headers: {"Content-Type": "application/json", "X-Token": TOKEN}, body: JSON.stringify(body)});
    const reply = await r.json();
    document.getElementById("status").textContent = r.ok ? t("saved", {n: reply.written})
      : t("error", {why: reply.error});
    if (r.ok) await movies();
  };
  frame(); draw();
  return c;
}
function show(p) {
  document.getElementById("progress").textContent = t("progress", p);
  const l = listed(), pages = Math.max(1, Math.ceil(l.length / PER));
  page = Math.min(page, pages - 1);
  document.getElementById("page").textContent = t("page", {n: page + 1, m: pages});
  const grid = document.getElementById("grid"); grid.innerHTML = "";
  if (!l.length) grid.textContent = S.empty;
  for (const g of l.slice(page * PER, page * PER + PER)) grid.appendChild(card(g));
}
function decided(g) { return g.members.filter(m => m.decision).length; }
function camera(g, target) {
  if (target === "") return g.decision || g.hint;
  const m = g.members.find(x => x.name === target);
  return (m && m.decision) || g.decision || g.hint;
}
function card(g) {
  const c = document.createElement("div"); c.className = "card"; c.dataset.group = g.id;
  c.innerHTML = `<div class="frame"><img loading="lazy" src="/frame/${g.shot}.png">
    <div class="shade top"></div><div class="shade bottom"></div>
    <div class="window"><div class="panel"></div></div></div>
    <div class="reasons"></div><div class="state"></div>
    <label><input type="checkbox" class="sel"> ${t("group_size", {n: g.members.length})}</label>
    <label>${S.target} <select class="target"></select></label>
    <label>${S.mode} <select class="mode"></select></label>
    <label>${S.offset} <input type="range" class="y" min="0" max="${Y_MAX}">
      <span class="yv"></span></label>
    <label class="pan">${S.offset_end}
      <input type="range" class="y2" min="0" max="${Y_MAX}"></label>
    <label class="pan">${S.time}
      <input type="number" class="time" min="1" max="600000"></label>
    <small class="bandnote"></small> <button class="one"></button>
    <details><summary>${S.members}</summary><div class="list"></div></details>`;
  const target = c.querySelector(".target");
  const all = document.createElement("option"); all.value = ""; all.textContent = S.target_group;
  target.appendChild(all);
  for (const m of g.members) {
    const o = document.createElement("option"); o.value = m.name;
    o.textContent = t("target_shot", {name: m.name}) + (m.alone ? " (" + S.alone + ")" : "");
    target.appendChild(o);
  }
  const mode = c.querySelector(".mode");
  for (const m of ["fixed", "fit", "pan"]) {
    const o = document.createElement("option"); o.value = m;
    o.textContent = m === "pan" && g.text ? S.mode_scroll : S["mode_" + m]; mode.appendChild(o);
  }
  c.querySelector(".list").textContent = g.members.map(
    m => m.name + ": " + (m.decision ? S.approved : S.hint) + (m.alone ? " (" + S.alone + ")" : "")).join("; ");
  c.querySelector(".reasons").textContent = g.reasons.map(r => S["reason_" + r]).join("; ");
  const n = decided(g);
  c.querySelector(".state").innerHTML = n === g.members.length ? `<span class="done">${S.approved}</span>`
    : n ? `<small>${t("partial", {n: n, m: g.members.length})}</small>` : `<small>${S.hint}</small>`;
  if (g.band < SCREEN_H) c.querySelector(".bandnote").textContent = t("band", {px: SCREEN_H - g.band});
  c.querySelector(".one").textContent = S.approve;
  c.querySelector(".one").onclick = () => decide([c]);
  target.onchange = () => { set(c, camera(g, target.value)); draw(c, g); };
  for (const el of c.querySelectorAll("input, .mode")) el.oninput = () => draw(c, g);
  set(c, camera(g, ""));
  draw(c, g);
  return c;
}
function set(c, cam) {
  c.querySelector(".mode").value = cam.mode;
  c.querySelector(".y").value = cam.y;
  c.querySelector(".y2").value = cam.y2 ?? cam.y;
  c.querySelector(".time").value = cam.time ?? 3000;
}
function draw(c, g) {
  const m = c.querySelector(".mode").value, y = +c.querySelector(".y").value;
  const top = m === "fit" ? 0 : y, h = m === "fit" ? CANVAS_H : SCREEN_H;
  const w = c.querySelector(".window"); w.style.top = top + "px"; w.style.height = (h - 4) + "px";
  c.querySelector(".panel").style.height = Math.round((SCREEN_H - g.band) * h / SCREEN_H) + "px";
  c.querySelector(".shade.top").style.cssText = `top:0;height:${top}px`;
  c.querySelector(".shade.bottom").style.cssText = `top:${top + h}px;height:${Math.max(0, CANVAS_H - top - h)}px`;
  c.querySelector(".yv").textContent = y;
  for (const p of c.querySelectorAll(".pan")) p.style.display = m === "pan" ? "block" : "none";
}
function chosen(c) {
  const m = c.querySelector(".mode").value, target = c.querySelector(".target").value;
  const d = {mode: m, y: m === "fit" ? 0 : +c.querySelector(".y").value,
             y2: m === "pan" ? +c.querySelector(".y2").value : null,
             time: m === "pan" ? +c.querySelector(".time").value : null};
  if (target) d.shot = target; else d.group = c.dataset.group;
  return d;
}
async function decide(cards) {
  const r = await fetch("/api/decide", {method: "POST",
    headers: {"Content-Type": "application/json", "X-Token": TOKEN},
    body: JSON.stringify({decisions: cards.map(chosen)})});
  const d = await r.json();
  document.getElementById("status").textContent = r.ok ? t("saved", {n: d.written}) : t("error", {why: d.error});
  if (r.ok) await load();
}
document.getElementById("tab_needs").onclick = () => { tab = "needs"; page = 0; load(); };
document.getElementById("tab_rest").onclick = () => { tab = "rest"; page = 0; load(); };
document.getElementById("tab_movies").onclick = () => { tab = "movies"; load(); };
document.getElementById("only_open").onchange = () => { page = 0; load(); };
document.getElementById("prev").onclick = () => { page = Math.max(0, page - 1); load(); };
document.getElementById("next").onclick = () => { page += 1; load(); };
document.getElementById("select_page").onclick = () => {
  for (const b of document.querySelectorAll(".sel")) b.checked = true;
};
document.getElementById("approve_selected").onclick =
  () => decide([...document.querySelectorAll(".card")].filter(c => c.querySelector(".sel").checked));
load();
</script></body></html>
"""


def strings() -> dict[str, str]:
    doc = json.loads(STRINGS_FILE.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in doc.items()):
        raise PageError(f"{STRINGS_FILE.name} is not a table of strings")
    return doc


def render(token: str) -> bytes:
    """The page with its strings, its token and the sizes of the canvas and the screen (`spec/bytecode.toml` canvas,
    `spec/vram.toml` `meta.screen`; the window's frame two px of border inside the canvas's width)."""
    from ..gen import ops as g
    from ..gen.vram import SCREEN

    sizes = {"__CANVAS_W__": g.CANVAS["width"], "__CANVAS_H__": g.CANVAS["height"], "__SCREEN_H__": SCREEN[1]}
    page = PAGE.replace("__WINDOW_W__", str(g.CANVAS["width"] - 4))
    for k, v in sizes.items():
        page = page.replace(k, str(v))
    return (
        page.replace("__STRINGS__", json.dumps(strings(), ensure_ascii=False))
        .replace("__TOKEN__", json.dumps(token))
        .encode("utf-8")
    )
