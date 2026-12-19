# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The picture-review page (`cli.picreview`; ADR-0088): one HTML document with its script, no outside resource. Tabs by
group, the important ones first; in each, the series of pictures one at a time (the JP and the EN picture side by side
as the PSP shows them, the two blinking in one place, and where they differ in red) or as a grid of pairs, a page at a
time. A choice goes for the whole series shown (or one picture of it), by a button or a key; the suggestion of the
owner's policy can be taken for a series, a page of the grid or a whole group at once. Every action is saved as it is
made and can be undone; the page counts what is left and says when all is decided. The pictures no choice changes have
a tab of their own, to look at only. Its text is Russian (it is addressed to the owner), held in
`picreview_strings.json` beside this module."""

from __future__ import annotations

import json
from pathlib import Path

from ..common import ConverterError
from ..gen.vram import SCREEN


class PageError(ConverterError):
    """The page's strings table is not one."""


STRINGS_FILE = Path(__file__).with_name("picreview_strings.json")  # the page's text, in Russian (the owner reads it)

PAGE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title></title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; font: 14px/1.4 -apple-system, "Helvetica Neue", sans-serif; background: #1d1f22; color: #dde; }
  header { position: sticky; top: 0; z-index: 3; padding: 8px 14px; background: #26292d;
           border-bottom: 1px solid #333; }
  .line { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
  .line + .line { margin-top: 8px; }
  header b { font-size: 15px; }
  .grow { flex: 1; }
  #bar { width: 220px; height: 8px; border-radius: 4px; background: #3a3f45; overflow: hidden; }
  #bar div { height: 100%; width: 0; background: #4d9a5f; }
  button { font: inherit; color: #eef; background: #33373c; border: 1px solid #4a4f56; border-radius: 5px;
           padding: 4px 10px; cursor: pointer; }
  button:hover { background: #3c4148; }
  button.on { background: #2f5d8a; border-color: #4d86bd; }
  button.main { background: #2d6b3f; border-color: #4d9a5f; }
  button:disabled { opacity: .45; cursor: default; }
  button.all { color: #8d8; }
  main { padding: 10px 14px 30px; }
  .muted { color: #99a; }
  #status.ok { color: #8d8; } #status.bad { color: #f88; }
  #stage { display: grid; gap: 8px; justify-content: center;
           --w: min(calc((100vw - 40px) / 2), calc((100vh - 400px) / 2 * __SCREEN_W__ / __SCREEN_H__), 720px);
           --one: max(var(--w), 300px); grid-template-columns: var(--one) var(--one); }
  figure { margin: 0; }
  figcaption { font-size: 13px; color: #bbc; padding-bottom: 2px; }
  figure img { width: 100%; display: block; background: #606060; border-radius: 3px; }
  figure.mine img { outline: 3px solid #4d9a5f; }
  figure.pick { cursor: pointer; }
  .facts { text-align: center; margin: 8px 0; }
  .facts .badge { color: #8d8; }
  .actions { display: flex; gap: 8px; justify-content: center; flex-wrap: wrap; margin: 8px 0; }
  .strip { display: flex; gap: 6px; justify-content: center; flex-wrap: wrap; margin: 8px 0; }
  .strip img { width: 110px; border-radius: 3px; border: 2px solid transparent; cursor: pointer; display: block; }
  .strip img.on { border-color: #4d86bd; }
  .strip img.mine { border-bottom-color: #4d9a5f; }
  .grid { display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(500px, 1fr)); }
  .card { background: #26292d; border: 1px solid #333; border-radius: 6px; padding: 8px; }
  .card.done { border-color: #4d9a5f; }
  .pair { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
  .card .line { margin-top: 6px; }
  #done { max-width: 620px; margin: 40px auto; text-align: center; background: #26392c; border: 1px solid #4d9a5f;
          border-radius: 8px; padding: 18px; }
  #done h2 { margin: 0 0 8px; }
  details { margin: 10px 0; background: #26292d; border: 1px solid #333; border-radius: 6px; padding: 8px 10px; }
  summary { cursor: pointer; }
  #whole { position: fixed; inset: 0; z-index: 5; background: rgba(0,0,0,.92); display: none; padding: 14px;
           gap: 10px; }
  #whole.on { display: flex; }
  #whole figure { flex: 1; min-width: 0; text-align: center; }
  #whole img { max-width: 100%; max-height: calc(100vh - 60px); width: auto; margin: 0 auto; }
</style>
</head>
<body>
<header>
  <div class="line">
    <b id="title"></b>
    <div id="bar"><div></div></div>
    <span id="progress"></span>
    <span class="grow"></span>
    <button id="mode"></button>
    <button id="undo"></button>
    <span id="status"></span>
  </div>
  <div class="line" id="tabs"></div>
</header>
<main>
  <div id="content"></div>
  <p class="muted" id="keys" style="text-align:center"></p>
</main>
<div id="whole"></div>
<script>
"use strict";
const TOKEN = "__TOKEN__";
const S = __STRINGS__;
const PER = 12, BLINK_MS = 700;
let L = null, tab = null, mode = "one", at = 0, member = 0, solo = false, page = 0, onlyOpen = true, blinkEn = false;
let busy = false;
const undo = [];
const $ = id => document.getElementById(id);
const t = (k, v) => k.replace(/\{(\w+)\}/g, (_, n) => v[n]);
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function button(text, cls, fn) {
  const b = el("button", cls, text);
  b.onclick = () => { b.blur(); fn(); };
  return b;
}
const view = (id, which) => "/view/" + id + "/" + which + ".png";
const series = g => L.series.filter(s => s.group === g);
const open = s => s.members.some(m => !m.choice);
const left = list => list.reduce((n, s) => n + s.members.filter(m => !m.choice).length, 0);
function choice(members) {  // the copy all of them have, "" when none has one, "mixed" otherwise
  const c = new Set(members.map(m => m.choice || ""));
  return c.size === 1 ? [...c][0] : "mixed";
}
function current() { return series(tab)[at]; }
function targets() { const s = current(); return solo ? [s.members[member]] : s.members; }

// ---- saving ---------------------------------------------------------------------------------------------------------
async function send(choices) {
  try {
    const r = await fetch("/api/decide", {method: "POST",
      headers: {"Content-Type": "application/json", "X-Token": TOKEN}, body: JSON.stringify({choices: choices})});
    const d = await r.json();
    if (!r.ok) { status(t(S.refused, {why: d.error}), false); return false; }
    for (const s of L.series) for (const m of s.members) if (m.id in choices) m.choice = choices[m.id];
    L.progress = d.progress;
    return true;
  } catch (e) { status(S.offline, false); return false; }
}
async function decide(pairs, advance) {  // pairs: [member, copy or null]
  if (busy || !pairs.length) return;
  busy = true;
  const before = {}, after = {};
  for (const [m, c] of pairs) { before[m.id] = m.choice; after[m.id] = c; }
  const where = {tab: tab, at: at, member: member, solo: solo, mode: mode, page: page};
  if (await send(after)) {
    undo.push({choices: before, where: where});
    status(S.saved, true);
    if (advance) forward();
  }
  busy = false;
  draw();
}
async function undoLast() {
  if (busy) return;
  const u = undo.pop();
  if (!u) return status(S.nothing_to_undo);
  busy = true;
  if (await send(u.choices)) {
    ({tab, at, member, solo, mode, page} = u.where);
    status(S.undone, true);
  } else undo.push(u);
  busy = false;
  draw();
}
function take(copy) { if (current()) decide(targets().map(m => [m, copy]), copy !== null); }
function suggested(list, openOnly) {
  const out = [];
  for (const s of list) for (const m of s.members) if (!openOnly || !m.choice) out.push([m, s.suggestion]);
  return out;
}
function forward() {  // to the next open picture: of the series taken one by one, of the group, of the next group
  const s = current();
  if (!s) return;
  if (solo) {
    const k = s.members.findIndex((m, i) => i > member && !m.choice);
    if (k >= 0) { member = k; return; }
  }
  const list = series(tab);
  for (let k = 1; k <= list.length; k++) {
    const n = (at + k) % list.length;
    if (open(list[n])) return go(n);
  }
  const g = L.groups.find(x => series(x).some(open));
  if (g) pick(g);
  else { tab = "done"; }
}
function go(n) { at = n; member = 0; solo = false; }
function pick(g) {
  tab = g; page = 0; member = 0; solo = false;
  mode = g === "same" ? "grid" : "one";
  const k = series(g).findIndex(open);
  at = k < 0 ? 0 : k;
}
function status(text, ok) {
  const e = $("status");
  e.textContent = text; e.className = ok === undefined ? "" : ok ? "ok" : "bad";
}

// ---- drawing --------------------------------------------------------------------------------------------------------
function draw() {
  const p = L.progress;
  $("progress").textContent = t(S.progress, p) + " (" + t(S.progress_by, p) + ")";
  $("bar").firstElementChild.style.width = (p.total ? 100 * p.done / p.total : 100) + "%";
  $("mode").textContent = mode === "one" ? S.view_grid : S.view_one;
  $("mode").style.display = L.groups.includes(tab) ? "" : "none";
  $("undo").disabled = !undo.length;
  const tabs = $("tabs"); tabs.replaceChildren();
  for (const g of L.groups) {
    const list = series(g);
    if (!list.length) continue;
    const n = list.reduce((k, s) => k + s.members.length, 0), done = n - left(list);
    const b = button(S.group[g] + " " + done + "/" + n, (g === tab ? "on " : "") + (done === n ? "all" : ""),
                     () => { pick(g); draw(); });
    tabs.appendChild(b);
  }
  if (p.done === p.total)
    tabs.appendChild(button(S.done_title, "main", () => { tab = "done"; draw(); }));
  const asides = L.aside.reduce((n, x) => n + x.pictures.length, 0);
  if (asides) tabs.appendChild(button(S.aside + " " + asides, tab === "aside" ? "on" : "muted",
                                      () => { tab = "aside"; draw(); }));
  const c = $("content"); c.replaceChildren();
  $("keys").style.display = L.groups.includes(tab) ? "" : "none";
  if (tab === "done") c.appendChild(finished());
  else if (tab === "aside") drawAside(c);
  else {
    c.appendChild(el("p", "muted", S.about[tab]));
    if (mode === "one") drawOne(c); else drawGrid(c);
  }
}
function finished() {
  const d = el("div"); d.id = "done";
  d.appendChild(el("h2", "", S.done_title));
  d.appendChild(el("p", "", t(S.done, L.progress)));
  d.appendChild(el("p", "muted", S.done_again));
  return d;
}
function shot(src, caption, cls) {
  const f = el("figure", cls || "");
  if (caption !== null) f.appendChild(el("figcaption", "", caption));
  const i = new Image(); i.src = src; f.appendChild(i);
  return f;
}
function facts(m) {
  const share = m.cut ? S.cut : m.same ? S.share_none : m.share < 0.1 ? S.share_small
    : t(S.share, {share: String(m.share).replace(".", ",")});
  const out = [S.category[m.category] || m.category, share];
  if (m.scenes > 1) out.push(t(S.scenes, {n: m.scenes}));
  if (m.fit) out.push(S.pan);
  return out.join(" · ");
}
function state(members) {
  const c = choice(members);
  return c === "" ? S.not_chosen : c === "mixed" ? S.mixed : t(S.chosen, {which: S[c]});
}
function drawOne(c) {
  const list = series(tab), s = list[at];
  if (!s) return c.appendChild(el("p", "", S.empty));
  const m = s.members[member], chosen = choice(targets());
  const stage = el("div"); stage.id = "stage";
  for (const copy of ["jp", "en"]) {
    const f = shot(view(m.id, copy), S[copy], "pick" + (chosen === copy ? " mine" : ""));
    f.onclick = () => take(copy);
    stage.appendChild(f);
  }
  const b = el("figure"), cap = el("figcaption"), jp = new Image(), en = new Image();
  cap.id = "blinkcap"; jp.src = view(m.id, "jp"); en.src = view(m.id, "en");
  jp.className = "blink jp"; en.className = "blink en";
  b.append(cap, jp, en); stage.appendChild(b);
  stage.appendChild(shot(view(m.id, "diff"), S.diff));
  c.appendChild(stage);
  blink();
  const f = el("div", "facts");
  f.appendChild(el("div", "", t(S.position, {n: at + 1, m: list.length}) + " · " + facts(m)));
  f.appendChild(el("div", "muted", S.why[m.review]));
  f.appendChild(el("div", "", t(S.suggested, {which: S[s.suggestion].toLowerCase()}) + " " + S.because[s.because]));
  f.appendChild(el("div", "muted", S.suggested_note));
  f.appendChild(el("div", chosen ? "badge" : "muted", state(targets())));
  c.appendChild(f);
  const a = el("div", "actions");
  a.append(button(S.prev, "", () => step(-1)), button(S.take_jp, chosen === "jp" ? "on" : "", () => take("jp")),
           button(S.take_en, chosen === "en" ? "on" : "", () => take("en")),
           button(S.take_suggested, "main", () => take(s.suggestion)),
           button(S.clear, "", () => take(null)), button(S.whole, "", whole), button(S.next, "", () => step(1)));
  c.appendChild(a);
  if (s.members.length > 1) {
    c.appendChild(el("div", "facts muted", solo ? S.solo_on : t(S.series, {n: s.members.length})));
    const strip = el("div", "strip");
    s.members.forEach((x, k) => {
      const i = new Image(); i.src = view(x.id, "jp");
      i.className = (k === member ? "on " : "") + (x.choice ? "mine" : "");
      i.onclick = () => { member = k; draw(); };
      strip.appendChild(i);
    });
    c.appendChild(strip);
    const d = el("div", "actions");
    d.appendChild(button(S.solo, solo ? "on" : "", () => { solo = !solo; draw(); }));
    c.appendChild(d);
  }
  const rest = left(list);
  if (rest > 1) {
    const d = el("div", "actions");
    d.appendChild(button(t(S.all_group, {n: rest}), "", () => decide(suggested(list, true), true)));
    c.appendChild(d);
  }
  const n = list[at + 1];  // the next series' pictures, ready before the owner gets there
  if (n) for (const w of ["jp", "en", "diff"]) new Image().src = view(n.members[0].id, w);
}
function drawGrid(c) {
  const all = series(tab), list = onlyOpen ? all.filter(open) : all;
  const pages = Math.max(1, Math.ceil(list.length / PER));
  page = Math.min(page, pages - 1);
  const here = list.slice(page * PER, page * PER + PER), rest = left(all), mine = left(here);
  const bar = el("div", "line");
  if (tab === "same" && rest)
    bar.appendChild(button(t(S.all_same, {n: rest}), "main", () => decide(suggested(all, true), true)));
  else {
    if (mine) bar.appendChild(button(t(S.all_page, {n: mine}), "main", () => decide(suggested(here, true), false)));
    if (rest) bar.appendChild(button(t(S.all_group, {n: rest}), "", () => decide(suggested(all, true), true)));
  }
  const lab = el("label"), cb = el("input"); cb.type = "checkbox"; cb.checked = onlyOpen;
  cb.onchange = () => { onlyOpen = cb.checked; page = 0; draw(); };
  lab.append(cb, " " + S.only_open);
  bar.append(lab, el("span", "grow"), button(S.prev, "", () => step(-1)),
             el("span", "", t(S.page, {n: page + 1, m: pages})), button(S.next, "", () => step(1)));
  c.appendChild(bar);
  if (!here.length) return c.appendChild(el("p", "", S.empty));
  const grid = el("div", "grid"); grid.style.marginTop = "10px";
  for (const s of here) {
    const m = s.members[0], chosen = choice(s.members), card = el("div", "card" + (open(s) ? "" : " done"));
    const pair = el("div", "pair");
    for (const copy of ["jp", "en"]) {
      const f = shot(view(m.id, copy), S[copy], "pick" + (chosen === copy ? " mine" : ""));
      f.onclick = () => decide(s.members.map(x => [x, copy]), false);
      pair.appendChild(f);
    }
    card.appendChild(pair);
    card.appendChild(el("div", "muted", facts(m)));
    const row = el("div", "line");
    row.appendChild(el("span", "", t(S.suggested, {which: S[s.suggestion].toLowerCase()})));
    if (s.members.length > 1) row.appendChild(el("span", "muted", t(S.series_short, {n: s.members.length})));
    row.append(el("span", "grow"), button(S.open, "", () => { mode = "one"; go(all.indexOf(s)); draw(); }));
    card.append(row, el("div", chosen ? "facts badge" : "facts muted", state(s.members)));
    grid.appendChild(card);
  }
  c.appendChild(grid);
}
function drawAside(c) {
  c.appendChild(el("p", "muted", S.aside_about));
  for (const {why: why, pictures: items} of L.aside) {
    if (!items.length) continue;
    const d = el("details"), s = el("summary", "", S.aside_group[why] + " (" + items.length + ")");
    d.appendChild(s);
    d.ontoggle = () => {
      if (!d.open || d.dataset.full) return;
      d.dataset.full = "1";
      const grid = el("div", "grid"); grid.style.marginTop = "10px";
      for (const m of items) {
        const card = el("div", "card"), pair = el("div", "pair");
        for (const copy of ["jp", "en"]) {
          const f = shot("", S[copy]), i = f.querySelector("img");
          i.loading = "lazy"; i.src = "/whole/" + m.id + "/" + copy + ".png";
          pair.appendChild(f);
        }
        card.append(pair, el("div", "muted", S.category[m.category] || m.category));
        grid.appendChild(card);
      }
      d.appendChild(grid);
    };
    c.appendChild(d);
  }
}
function blink() {
  const cap = $("blinkcap");
  if (!cap) return;
  cap.textContent = t(S.blink, {which: S[blinkEn ? "en" : "jp"].toLowerCase()});
  document.querySelector(".blink.jp").style.display = blinkEn ? "none" : "block";
  document.querySelector(".blink.en").style.display = blinkEn ? "block" : "none";
}
setInterval(() => { blinkEn = !blinkEn; blink(); }, BLINK_MS);
function whole() {
  const w = $("whole"), s = L.groups.includes(tab) && mode === "one" ? current() : null;
  if (w.classList.contains("on") || !s) { w.className = ""; w.replaceChildren(); return; }
  const id = s.members[member].id;
  w.replaceChildren(shot("/whole/" + id + "/jp.png", S.jp), shot("/whole/" + id + "/en.png", S.en));
  w.className = "on";
}
$("whole").onclick = whole;
function step(d) {
  if (mode === "grid") { page = Math.max(0, page + d); return draw(); }
  const n = at + d;
  if (n >= 0 && n < series(tab).length) go(n);
  draw();
}
function swap() { mode = mode === "one" ? "grid" : "one"; page = 0; draw(); }
$("mode").onclick = () => { $("mode").blur(); swap(); };
$("undo").onclick = () => { $("undo").blur(); undoLast(); };
// the keys by their place on the keyboard (`code`), so a Russian layout works too
const KEYS = {
  Digit1: () => take("jp"), Numpad1: () => take("jp"), Digit2: () => take("en"), Numpad2: () => take("en"),
  Digit0: () => take(null), Numpad0: () => take(null), Enter: () => take(current().suggestion),
  NumpadEnter: () => take(current().suggestion), KeyW: whole,
  KeyS: () => { if (current().members.length > 1) { solo = !solo; draw(); } },
  ArrowUp: () => { member = Math.max(0, member - 1); draw(); },
  ArrowDown: () => { member = Math.min(current().members.length - 1, member + 1); draw(); },
};
document.addEventListener("keydown", ev => {
  if (!L || ev.metaKey || ev.ctrlKey || ev.altKey) return;
  if ($("whole").classList.contains("on")) { if (["Escape", "KeyW"].includes(ev.code)) whole(); return; }
  if (ev.code === "KeyZ") { ev.preventDefault(); return undoLast(); }
  if (!L.groups.includes(tab)) return;
  if (ev.code === "KeyG") return swap();
  if (ev.code === "ArrowLeft" || ev.code === "ArrowRight") return step(ev.code === "ArrowLeft" ? -1 : 1);
  if (mode === "one" && current() && KEYS[ev.code]) { ev.preventDefault(); KEYS[ev.code](); }
});
(async () => {
  document.title = S.title;
  $("title").textContent = S.title; $("undo").textContent = S.undo; $("keys").textContent = S.keys;
  L = await (await fetch("/api/list")).json();
  const g = L.groups.find(x => series(x).some(open));
  if (g) pick(g); else tab = L.series.length ? "done" : "aside";
  draw();
})();
</script>
</body>
</html>
"""


def strings() -> dict[str, str | dict[str, str]]:
    """The page's text (Russian: the owner reads it): strings, and tables of strings by a word of `cli.picreview`'s."""
    doc: dict[str, str | dict[str, str]] = json.loads(STRINGS_FILE.read_text(encoding="utf-8"))
    texts = [w for v in doc.values() for w in (v.values() if isinstance(v, dict) else (v,))]
    if not all(isinstance(w, str) for w in texts):
        raise PageError(f"{STRINGS_FILE.name} is not the page's strings")
    return doc


def render(token: str) -> bytes:
    """The page with the server's token (hex) for its POSTs, its text and the screen's size."""
    if not token.isalnum():
        raise PageError("a token that is not hex")
    text = json.dumps(strings(), ensure_ascii=True).replace("</", "<\\/")
    page = PAGE.replace("__SCREEN_W__", str(SCREEN[0])).replace("__SCREEN_H__", str(SCREEN[1]))
    return page.replace("__TOKEN__", token).replace("__STRINGS__", text).encode("utf-8")
