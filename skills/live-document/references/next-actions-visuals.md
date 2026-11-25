# `next-actions-visuals.md` - pictures for a Next Actions page

Read this with `next-actions-template.md` whenever a Next Actions page carries a decision, a status or numbers.
The owner asked for "more and more visuals to make decisions more easily" and approved the first test page
(2026-11-25). Every snippet here is plain HTML, CSS and inline SVG: no scripts, no CDN, no images, so the page still
opens offline by double-click. Charts drawn from data also follow the `dataviz` skill (form, colours, labels).

## The rule: one smallest view per question

- Each question the page asks the reader gets ONE picture, the smallest that makes the point. No picture for a
  question a sentence answers.
- Typical questions and their view: "how far are we?" -> status bar; "what changes?" -> before / now / after;
  "which option?" -> option cards; "how does it flow?" -> inline SVG flow; "how many, where?" -> mini bars.
- The picture sits under a short title that IS the question ("Picture 2 - where can the key still be found?") and
  one lead line that says how to read it (what red / amber / green mean).
- Every number in a picture also appears as text (a legend line or label), so it can be copied and checked.
- Render the page at desktop width (1280) and phone width (390) and look at both before the hand-over.

## Colour tokens (add to the template's `:root` and its dark-mode block)

```css
:root { --warn:#b26a00; --warn-soft:#fdf1dc; --bad:#c0392b; --bad-soft:#fbe6e3; --idle:#c9d3de; }
@media (prefers-color-scheme: dark) {
  :root { --warn:#f0b35a; --warn-soft:#3a2c14; --bad:#f07b6e; --bad-soft:#3d1f1c; --idle:#3a4a5e; } }
```

Green (`--ok`) = done or clean, amber (`--warn`) = left or hidden, red (`--bad`) = the problem, dashed grey
(`--idle`) = gone. Use the same meaning on the whole page.

## 1. Stacked status bar (how far are we?)

One segment per part, numbered, with a legend list under it that says each part in a whole sentence.

```html
<div class="sbar" role="img" aria-label="5 of 6 parts done, 1 left">
  <div class="done">1</div><div class="done">2</div><div class="left">3</div>
</div>
<ul class="legend"><li><span class="n done">1</span><span>What part 1 is.</span></li></ul>
<style>
.sbar{display:flex;gap:3px;height:26px;border-radius:8px;overflow:hidden}
.sbar div{flex:1;display:flex;align-items:center;justify-content:center;font-size:.78rem;font-weight:700;color:#fff}
.sbar .done{background:var(--ok)} .sbar .left{background:var(--warn)}
ul.legend{list-style:none;margin:0;padding:0} ul.legend li{display:flex;gap:10px;padding:3px 0}
ul.legend .n{flex:none;width:22px;height:22px;border-radius:50%;font-size:.75rem;font-weight:700;display:flex;
  align-items:center;justify-content:center;color:#fff} .n.done{background:var(--ok)} .n.left{background:var(--warn)}
</style>
```

For a batch with counts (bugs, items), size the segments by count (`style="flex:12"`) and put the count in the
legend with its share ("12 of 40, 30%").

## 2. Before / now / after side by side (what changes?)

Three panels in a grid (`grid-template-columns:repeat(3,1fr)`, one column under 640 px). Each panel: a bold title
("Before 16:13 today", "Now", "After GitHub Support"), one plain sub-line, and the same small diagram drawn three
times, so only the changed boxes differ. Two panels (before / after) are enough when there is no middle state.

## 3. Inline SVG flow (how does it flow?)

Boxes and lines in one `<svg viewBox="0 0 220 152">` per panel; text 10-11 px in the viewBox, centred with
`text-anchor="middle"`; colours through classes so dark mode works:

```css
svg text{font-family:"Segoe UI",system-ui,sans-serif;fill:var(--ink)}
.bx-ok{fill:var(--ok-soft);stroke:var(--ok)} .bx-bad{fill:var(--bad-soft);stroke:var(--bad)}
.bx-warn{fill:var(--warn-soft);stroke:var(--warn)} .bx-plain{fill:var(--card);stroke:var(--muted)}
.bx-gone{fill:none;stroke:var(--idle);stroke-dasharray:4 3}
.ln{stroke:var(--muted);stroke-width:1.6;fill:none}
.ln-gone{stroke:var(--idle);stroke-width:1.6;stroke-dasharray:4 3;fill:none}
```

```html
<svg viewBox="0 0 220 152" role="img" aria-label="say the whole picture in one sentence">
  <rect class="bx-plain" x="6" y="14" width="88" height="40" rx="7"/>
  <text x="50" y="31" font-size="11" text-anchor="middle">3 branches</text>
  <line class="ln" x1="94" y1="34" x2="124" y2="34"/>
  <rect class="bx-ok" x="124" y="14" width="90" height="40" rx="7"/>
  <text x="169" y="31" font-size="11" text-anchor="middle">clean history</text>
</svg>
```

For a longer process (4+ steps), draw one row of boxes left to right with arrows, and wrap to a second row rather
than shrinking the text. Process diagrams follow the `artifact-diagramming` skill.

## 4. Option cards (which option?)

One card per option in a grid (three columns, one under 640 px), the recommended one first with a blue border and a
"Recommended" tag. Each card: the option name as a heading, then three labelled lines: **Effort** (whose time, how
long), **Result** (what the reader gets), **Risk** with a pill `low` / `medium` / `high` and the reason. The same
options and the same order as the decision pop-up.

```css
.opts{display:grid;grid-template-columns:repeat(3,1fr);gap:10px} @media(max-width:640px){.opts{grid-template-columns:1fr}}
.opt{border:1px solid var(--border);border-radius:10px;padding:12px} .opt.rec{border:2px solid var(--accent)}
.opt .tag{display:inline-block;background:var(--accent);color:#fff;font-size:.72rem;font-weight:700;border-radius:999px;padding:1px 9px}
.pill{display:inline-block;border-radius:999px;padding:0 8px;font-size:.75rem;font-weight:700}
.p-low{background:var(--ok-soft);color:var(--ok)} .p-med{background:var(--warn-soft);color:var(--warn)}
.p-high{background:var(--bad-soft);color:var(--bad)}
```

## 5. Mini bars by platform and version (how many, where?)

A small horizontal bar per row (platform, app version, product), sorted biggest first, each row with its count, its
base and its share as text ("412 of 1,950 users, 21%"). Bars share one scale. Keep a wrong value visible and say
where it comes from (never mask it).

```html
<div class="mbar"><span class="lbl">iOS 1.5.0</span><span class="trk"><span style="width:21%"></span></span>
  <span class="val">412 of 1,950 (21%)</span></div>
<style>
.mbar{display:grid;grid-template-columns:110px 1fr auto;gap:10px;align-items:center;font-size:.88rem;margin:4px 0}
.mbar .trk{height:12px;background:var(--border);border-radius:999px;overflow:hidden;display:block}
.mbar .trk span{display:block;height:100%;background:var(--accent)} .mbar .val{color:var(--muted);white-space:nowrap}
</style>
```
