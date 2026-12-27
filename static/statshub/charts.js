/* Stats HQ charts: plain SVG, redrawn to the width they are given. */
(function () {
  "use strict";
  const { h, s } = HQ;
  const tip = document.getElementById("tip");

  function hideTip() { tip.hidden = true; }
  function showTip(x, y, title, lines) {
    tip.replaceChildren(h("b", null, title), ...(lines || []).map((l) => h("div", null, l)));
    tip.hidden = false;
    const box = tip.getBoundingClientRect();
    tip.style.transform = `translate(${Math.round(Math.min(Math.max(8, x - box.width / 2), innerWidth - box.width - 8))}px,${Math.round(y - box.height - 14 < 8 ? y + 18 : y - box.height - 14)}px)`;
  }
  addEventListener("scroll", hideTip, { passive: true, capture: true });

  /* draw(width) returns an <svg>; it runs again when the width changes. */
  function chart(label, draw) {
    const host = h("div", { class: "chart", role: "img", "aria-label": label });
    let last = 0;
    const paint = (w) => { w = Math.round(w); if (w > 40 && Math.abs(w - last) > 1) { last = w; host.replaceChildren(draw(w)); } };
    new ResizeObserver((e) => paint(e[0].contentRect.width)).observe(host);
    host.redraw = () => { const w = last; last = 0; paint(w); };
    host.addEventListener("pointerleave", hideTip);
    return host;
  }
  function ticks(max, count) {
    const raw = (max || 1) / (count || 4), base = 10 ** Math.floor(Math.log10(raw));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * base).find((v) => v >= raw);
    const out = [];
    for (let v = 0; v <= max + step * 0.001; v += step) out.push(+v.toFixed(6));
    return out;
  }
  const svg = (w, ht, ...kids) => s("svg", { viewBox: `0 0 ${w} ${ht}`, height: ht, "aria-hidden": "true" }, ...kids);
  const text = (x, y, value, anchor, cls) => s("text", { x, y, "text-anchor": anchor || "start", class: cls }, value);
  const bar = (x, y, w, ht, cls) => { const r = Math.min(4, w / 2, ht); return ht <= 0 ? null : s("path", { class: cls, d: `M${x} ${y + ht}v${-(ht - r)}q0 ${-r} ${r} ${-r}h${w - 2 * r}q${r} 0 ${r} ${r}v${ht - r}z` }); };
  /* One wide target for the whole plot: the nearest column answers. */
  function track(area, w, count, x0, step, onto, mark) {
    const hit = s("rect", { x: 0, y: 0, width: w, height: area, fill: "transparent" });
    const move = (e) => {
      const box = hit.getBoundingClientRect(), i = Math.max(0, Math.min(count - 1, Math.round(((e.clientX - box.left) * (w / box.width) - x0) / step)));
      const [title, lines] = onto(i);
      if (mark) { mark.setAttribute("x1", x0 + i * step); mark.setAttribute("x2", x0 + i * step); mark.setAttribute("visibility", "visible"); }
      showTip(box.left + (x0 + i * step) * (box.width / w), Math.max(box.top, e.clientY), title, lines);
    };
    hit.addEventListener("pointermove", move); hit.addEventListener("pointerdown", move);
    hit.addEventListener("pointerleave", () => mark && mark.setAttribute("visibility", "hidden"));
    return hit;
  }
  const legend = (items) => h("div", { class: "legend" }, items.map(([name, n, dot]) => h("span", null, h("i", { class: dot ? "dot" : null, style: { "--c": n === "m" ? "var(--mute)" : `var(--c${n})` } }), name)));

  /* Runs through the innings: one line a side, a dot for each wicket. */
  function worm(innings, unit) {
    const count = Math.max(...innings.map((i) => i.overs.length)), top = Math.max(...innings.map((i) => (i.overs.at(-1) || { t: 0 }).t), 10);
    return chart(`Runs after each over: ${innings.map((i) => `${i.team} ${(i.overs.at(-1) || { t: 0 }).t}`).join(", ")}`, (w) => {
      const H = 230, L = 32, B = 24, R = 10, y = (v) => H - B - (v / (top * 1.05)) * (H - B - 10), step = (w - L - R) / count;
      const cross = s("line", { class: "cross", y1: 10, y2: H - B, visibility: "hidden" });
      return svg(w, H, ticks(top, 4).map((v) => [s("line", { class: v ? "gridline" : "axis", x1: L, x2: w - R, y1: y(v), y2: y(v) }), text(L - 6, y(v) + 4, v, "end")]),
        Array.from({ length: count + 1 }, (_, i) => i).filter((i) => i && i % (count > 12 ? 5 : 1) === 0).map((i) => text(L + i * step, H - 6, i, "middle")), cross,
        innings.map((inn, n) => [s("path", { class: `ln k${n + 1}`, d: `M${L} ${y(0)}` + inn.overs.map((o, i) => `L${L + (i + 1) * step} ${y(o.t)}`).join("") }),
          inn.overs.map((o, i) => o.w ? s("circle", { class: `g${n + 1} ring`, cx: L + (i + 1) * step, cy: y(o.t), r: 5 }) : null)]),
        track(H, w, count, L + step, step, (i) => [`After ${i + 1} ${unit === 6 ? "overs" : "sets"}`, innings.map((inn) => inn.overs[i] ? `${inn.short}: ${inn.overs[i].t}/${inn.overs[i].wt}` : null).filter(Boolean)], cross));
    });
  }
  /* Runs in each over, one innings to a chart so bars stay readable. */
  function overBars(inn, n, top) {
    return chart(`Runs in each over by ${inn.team}`, (w) => {
      const H = 132, L = 24, B = 22, step = (w - L) / Math.max(inn.overs.length, inn.of), bw = Math.min(24, step - 2), y = (v) => H - B - (v / top) * (H - B - 16);
      return svg(w, H, ticks(top, 2).map((v) => [s("line", { class: v ? "gridline" : "axis", x1: L, x2: w, y1: y(v), y2: y(v) }), text(L - 6, y(v) + 4, v, "end")]),
        inn.overs.map((o, i) => { const x = L + i * step + (step - bw) / 2; return [bar(x, y(o.r), bw, H - B - y(o.r), `g${n}`),
          Array.from({ length: Math.min(3, o.w) }, (_, k) => s("circle", { class: "ring", style: { fill: "var(--ink)" }, cx: x + bw / 2, cy: y(o.r) - 7 - k * 9, r: 4 })),
          (i + 1) % 5 === 0 || inn.of <= 10 ? text(x + bw / 2, H - 6, i + 1, "middle") : null]; }),
        track(H, w, inn.overs.length, L + step / 2, step, (i) => [`Over ${i + 1}`, [HQ.plural(inn.overs[i].r, "run"), inn.overs[i].w ? HQ.plural(inn.overs[i].w, "wicket") : null].filter(Boolean)]));
    });
  }
  /* Places in the table after each round. One side is followed, the rest stay quiet. */
  function race(data, chosen, pick) {
    const teams = data.teams.filter((t) => t.places.length), rounds = data.rounds.length;
    return chart("Table position after each round", (w) => {
      const row = 30, H = teams.length * row + 30, L = 24, R = 52, x = (i) => L + 6 + (rounds > 1 ? i * ((w - L - R - 12) / (rounds - 1)) : 0), y = (p) => 14 + (p - 1) * row;
      const order = teams.slice().sort((a, b) => (a.id === chosen) - (b.id === chosen));
      return svg(w, H, teams.map((_, i) => [s("line", { class: "gridline", x1: L, x2: w - R, y1: y(i + 1), y2: y(i + 1) }), text(L - 8, y(i + 1) + 4, i + 1, "end")]),
        data.rounds.map((r, i) => rounds < 12 || i % 2 === 0 ? text(x(i), H - 4, r, "middle") : null),
        order.map((t) => { const on = t.id === chosen, pts = t.places.map((p, i) => [x(i), y(p.pos)]), end = pts.at(-1);
          const g = s("g", { style: { cursor: "pointer" }, onclick: () => pick(t.id), onpointermove: (e) => {
            const box = g.ownerSVGElement.getBoundingClientRect(), i = Math.max(0, Math.min(pts.length - 1, Math.round((e.clientX - box.left - x(0)) / Math.max(1, x(1) - x(0))))), p = t.places[i];
            showTip(e.clientX, e.clientY, t.name, [`After round ${data.rounds[i]}: ${HQ.ordinal(p.pos)}, ${p.pts} pts`]); }, onpointerleave: hideTip },
          s("path", { d: "M" + pts.map((p) => p.join(" ")).join("L"), fill: "none", stroke: "transparent", "stroke-width": 22 }),
          s("path", { class: `ln ${on ? "k2" : "km"}`, d: "M" + pts.map((p) => p.join(" ")).join("L"), "stroke-width": on ? 3 : 2 }),
          pts.map((p) => s("circle", { class: `ring ${on ? "g2" : "gm"}`, cx: p[0], cy: p[1], r: on ? 6 : 4 })),
          text(end[0] + 12, end[1] + 4, t.short, "start", on ? "strong" : null));
          return g; }));
    });
  }
  /* A player's innings in order. */
  function innings(list, value, tell, given) {
    const top = Math.max(...list.map((r) => r[value] || 0), given.floor || 10);
    return chart(given.label, (w) => {
      const H = 140, L = 26, B = 22, step = (w - L) / list.length, bw = Math.min(24, step - 3), y = (v) => H - B - (v / top) * (H - B - 18);
      return svg(w, H, ticks(top, 3).map((v) => Number.isInteger(v) && [s("line", { class: v ? "gridline" : "axis", x1: L, x2: w, y1: y(v), y2: y(v) }), text(L - 6, y(v) + 4, v, "end")]),
        list.map((r, i) => { const x = L + i * step + (step - bw) / 2, v = r[value] || 0, peak = v && v === Math.max(...list.map((q) => q[value] || 0));
          return [bar(x, y(v), bw, H - B - y(v), "g" + (given.tone || 1)), peak || list.length <= 8 ? text(x + bw / 2, y(v) - 5, given.text ? given.text(r) : v, "middle", "strong") : null,
            list.length <= 12 ? text(x + bw / 2, H - 6, r.opp ? (r.opp.short || "").slice(0, 3) : i + 1, "middle") : null]; }),
        track(H, w, list.length, L + step / 2, step, (i) => tell(list[i])));
    });
  }
  /* Any stat against any other. */
  function scatter(points, given) {
    const range = (key) => { const v = points.map((p) => p[key]), lo = Math.min(...v), hi = Math.max(...v), pad = (hi - lo || Math.abs(hi) || 1) * 0.06; return [lo - pad, hi + pad]; };
    const [x0, x1] = range("x"), [y0, y1] = range("y"), step = (a, b) => { const raw = (b - a) / 4, base = 10 ** Math.floor(Math.log10(raw)); return [1, 2, 2.5, 5, 10].map((m) => m * base).find((v) => v >= raw); };
    const marks = (a, b) => { const st = step(a, b), out = []; for (let v = Math.ceil(a / st) * st; v <= b; v += st) out.push(+v.toFixed(4)); return out; };
    return chart(`${given.yLabel} against ${given.xLabel} for ${points.length} players`, (w) => {
      const H = Math.min(440, Math.max(300, w * 0.7)), L = 44, B = 40, X = (v) => L + ((v - x0) / (x1 - x0)) * (w - L - 12), Y = (v) => H - B - ((v - y0) / (y1 - y0)) * (H - B - 14);
      const named = [], spots = points.map((p) => ({ p, x: X(p.x), y: Y(p.y) }));
      const rank = spots.slice().sort((a, b) => (b.p.on - a.p.on) || b.p.edge - a.p.edge);
      for (const c of rank) {
        if (named.length >= (w > 640 ? 12 : 6)) break;
        const wide = c.p.last.length * 6.8 + 12, left = c.x + wide > w - 4, a = left ? c.x - wide : c.x, z = left ? c.x : c.x + wide;
        if (named.some((n) => a < n.z && z > n.a && Math.abs(n.y - c.y) < 15)) continue;
        if (spots.some((o) => o !== c && o.x > a - 5 && o.x < z + 5 && Math.abs(o.y - c.y) < 12 && (left ? o.x < c.x : o.x > c.x))) continue;
        named.push({ a, z, y: c.y, x: c.x, left, p: c.p });
      }
      const node = svg(w, H, marks(y0, y1).map((v) => [s("line", { class: "gridline", x1: L, x2: w - 8, y1: Y(v), y2: Y(v) }), text(L - 6, Y(v) + 4, v, "end")]),
        marks(x0, x1).map((v) => text(X(v), H - 22, v, "middle")), s("line", { class: "axis", x1: L, x2: w - 8, y1: H - B, y2: H - B }),
        text(w - 8, H - 3, given.xLabel + " →", "end", "strong"),
        spots.slice().sort((a, b) => a.p.on - b.p.on).map((c) => s("circle", { class: `ring ${c.p.on ? "g1" : "gm"}`, cx: c.x, cy: c.y, r: c.p.on ? 6 : 5 })),
        named.map((n) => text(n.x + (n.left ? -10 : 10), n.y + 4, n.p.last, n.left ? "end" : "start", n.p.on ? "strong" : null)));
      const near = (e) => { const box = node.getBoundingClientRect(), k = w / box.width, mx = (e.clientX - box.left) * k, my = (e.clientY - box.top) * k; let hit = null, d = 26; for (const c of spots) { const q = Math.hypot(c.x - mx, c.y - my); if (q < d) { d = q; hit = c; } } return hit && [hit, box, k]; };
      const move = (e) => { const f = near(e); node.style.cursor = f ? "pointer" : ""; if (!f) return hideTip(); showTip(f[1].left + f[0].x / f[2], f[1].top + f[0].y / f[2], f[0].p.name, f[0].p.lines); };
      node.addEventListener("pointermove", move); node.addEventListener("pointerdown", move);
      node.addEventListener("click", (e) => { const f = near(e); if (f && e.pointerType === "mouse") given.open(f[0].p); });
      return node;
    });
  }
  /* A simple line across rounds. */
  function line(rows, key, given) {
    const top = Math.max(...rows.map((r) => r[key] || 0)) * 1.12;
    return chart(given.label, (w) => {
      const H = 170, L = 34, B = 24, R = 14, step = rows.length > 1 ? (w - L - R - 8) / (rows.length - 1) : 1, x = (i) => L + 8 + i * step, y = (v) => H - B - (v / top) * (H - B - 12);
      const cross = s("line", { class: "cross", y1: 10, y2: H - B, visibility: "hidden" }), good = rows.map((r, i) => [i, r[key]]).filter((r) => r[1] != null);
      return svg(w, H, ticks(top, 5).map((v) => [s("line", { class: v ? "gridline" : "axis", x1: L, x2: w - R, y1: y(v), y2: y(v) }), text(L - 6, y(v) + 4, v, "end")]), cross,
        rows.map((r, i) => rows.length < 12 || i % 2 === 0 ? text(x(i), H - 6, r.round, "middle") : null),
        s("path", { class: "ln k1", d: "M" + good.map(([i, v]) => `${x(i)} ${y(v)}`).join("L") }), good.map(([i, v]) => s("circle", { class: "g1 ring", cx: x(i), cy: y(v), r: 5 })),
        track(H, w, rows.length, x(0), step, (i) => [`Round ${rows[i].round}`, [given.tell(rows[i])]], cross));
    });
  }
  /* Several sides across matches or rounds. The one being followed stands out. */
  function lines(part, chosen) {
    const all = part.series.flatMap((x) => x.values).filter((v) => v != null), low = part.unit === "%" ? 0 : Math.min(0, ...all), high = part.unit === "%" ? 100 : Math.max(0, ...all), pad = part.unit === "%" ? 0 : (high - low || 1) * 0.06, count = part.x.length;
    return chart(`${part.title}: ${part.series.map((x) => x.name).join(", ")}`, (w) => {
      const H = 240, L = 40, B = 24, R = 14, lo = low - pad, hi = high + pad, x = (i) => L + 8 + (count > 1 ? (i * (w - L - R - 8)) / (count - 1) : 0), y = (v) => H - B - ((v - lo) / (hi - lo || 1)) * (H - B - 12), on = chosen();
      const step = part.unit === "%" ? 25 : [0.1, 0.25, 0.5, 1, 2, 2.5, 5, 10, 25, 50, 100].find((q) => (hi - lo) / q <= 6) || (hi - lo) / 5, marks = [];
      for (let v = Math.ceil(lo / step) * step; v <= hi + step * 0.001; v += step) marks.push(+v.toFixed(3));
      const cross = s("line", { class: "cross", y1: 10, y2: H - B, visibility: "hidden" }), every = Math.ceil(count / Math.max(3, Math.floor(w / 56)));
      const path = (values) => { let d = "", open = false; values.forEach((v, i) => { if (v == null) open = false; else { d += `${open ? "L" : "M"}${x(i)} ${y(v)}`; open = true; } }); return d; };
      return svg(w, H, marks.map((v) => [s("line", { class: v ? "gridline" : "axis", x1: L, x2: w - R, y1: y(v), y2: y(v) }), text(L - 6, y(v) + 4, v + (part.unit || ""), "end")]), (part.short || part.x).map((name, i) => i % every === 0 ? text(x(i), H - 6, name, "middle") : null), cross,
        part.series.slice().sort((a, b) => (a.name === on) - (b.name === on)).map((t) => [s("path", { class: `ln ${t.k ? "k" + t.k : t.name === on ? part.colour ? "k" + part.colour : "k2" : "km"}`, d: path(t.values), "stroke-width": t.name === on || t.k ? 3 : 1.5 }), (t.name === on || t.k) && count <= 24 ? t.values.map((v, i) => v == null ? null : s("circle", { class: `g${t.k || 2} ring`, cx: x(i), cy: y(v), r: 4 })) : null]),
        track(H, w, count, x(0), count > 1 ? x(1) - x(0) : 1, (i) => [part.x[i], part.series.filter((t) => t.values[i] != null).sort((a, b) => b.values[i] - a.values[i]).slice(0, 10).map((t) => `${t.name === on ? "● " : ""}${t.name}: ${t.values[i]}${part.unit || ""}`)], cross));
    });
  }
  HQ.charts = { chart, lines, worm, overBars, race, innings, scatter, line, legend, hideTip };
})();
