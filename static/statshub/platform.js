/* Stats HQ: the named reports, Statsguru, "What happens when" and comparing any two. */
(function () {
  "use strict";
  const { h, s, icon, get, show, link, T, section, more, empty, note, select, choice, grid, asTable } = HQ;
  const C = HQ.charts;
  const api = (rest) => `/api/t/${HQ.tid}/${rest}`;
  const query = (pairs) => new URLSearchParams(pairs.filter(([, v]) => v !== "" && v != null)).toString();
  const FEW = 6, open = { guru: false };

  /* ── Parts of a report ─────────────────────────────────────────── */
  function cell(value) {
    if (!value || typeof value !== "object") return typeof value === "string" && /^[WLTN]{2,5}$/.test(value) ? HQ.form([...value]) : show(value);
    const at = `/t/${value.t || HQ.tid}/`, to = value.p ? at + "p/" + value.p : value.m ? at + "m/" + value.m : value.team ? at + "team/" + value.team : value.u ? at + "stats/manager/" + value.u : null;
    return h("span", null, to ? link(to, { class: "cell-link" }, show(value.v)) : show(value.v), value.g ? h("small", { class: "game-id" }, `#${value.g}`) : null);
  }
  const wordy = (rows, i) => { const seen = rows.map((r) => r[i]).map((v) => (v && typeof v === "object" ? v.v : v)).filter((v) => v != null); return seen.length > 0 && seen.every((v) => typeof v === "string" && !/^[-+]?\d/.test(v)); };
  function figures(part, columns, all) {
    const cols = columns.map((name, i) => [i === part.sort ? h("b", null, name) : String(name), (r) => (i === part.sort ? h("b", null, cell(r[i])) : cell(r[i])), i && wordy(part.rows, i) ? "l" : null]);
    const box = h("div"), size = all ? part.rows.length : FEW;
    const draw = (n) => box.replaceChildren(grid(cols, part.rows.slice(0, n)), ...(part.rows.length > n ? [h("div", { class: "actions" }, h("button", { type: "button", class: "btn soft", onclick: () => draw(part.rows.length) }, `Show all ${part.rows.length}`))] : []));
    draw(part.rows.length <= FEW + 2 ? part.rows.length : size);
    return box;
  }
  /* One hue, stronger for a bigger figure; every square also says its number. */
  function heat(part) {
    const all = part.cells.flat().filter((v) => v != null), top = Math.max(...all, 1), floor = Math.min(...all, top);
    const depth = (v) => { const at = top === floor ? 0.5 : (v - floor) / (top - floor); return Math.round(8 + 62 * (part.low ? 1 - at : at)); };
    return h("div", { class: "scroll" }, h("table", { class: "grid heat" }, h("thead", null, h("tr", null, h("th", { scope: "col" }, ""), part.x.map((x) => h("th", { scope: "col" }, x)))),
      h("tbody", null, part.cells.map((row, i) => h("tr", null, h("th", { scope: "row" }, part.y[i]), row.map((v, j) => h("td", { style: v == null ? null : { "--heat": depth(v) + "%" }, class: v == null ? null : "hot", title: v == null ? null : `${part.y[i]}, ${part.x[j]}: ${v}${part.unit ? " " + part.unit : ""}` }, v == null ? "" : show(v))))))));
  }
  function dots(part) {
    if (part.points.length < 3) return note("Too few players to plot.");
    const mx = part.points.reduce((a, p) => a + p.x, 0) / part.points.length, my = part.points.reduce((a, p) => a + p.y, 0) / part.points.length;
    const points = part.points.map((p) => ({ x: p.x, y: p.y, name: p.name, last: p.name.split(/\s+/).at(-1), on: false, edge: Math.abs(p.x - mx) / (mx || 1) + Math.abs(p.y - my) / (my || 1), lines: [p.note, `${part.x}: ${show(p.x)}`, `${part.y}: ${show(p.y)}`].filter(Boolean), p: p.p, t: p.t }));
    return h("div", { class: "panel" }, h("p", { class: "muted axis-name" }, part.y + " ↑"), C.scatter(points, { xLabel: part.x, yLabel: part.y, open: (p) => p.p && HQ.go(`/t/${p.t || HQ.tid}/p/${p.p}`) }),
      asTable([["Name", (p) => p.name, "l"], [part.x, (p) => show(p.x)], [part.y, (p) => show(p.y)]], part.points));
  }
  /* Many teams on one plot: one is followed, the others stay quiet. */
  function trend(part) {
    const names = part.series.map((x) => x.name);
    let on = (HQ.mine || []).map((m) => m.name).find((n) => names.includes(n)) || names[0];
    const plot = C.lines(part, () => on);
    return h("div", { class: "panel" }, names.length > 1 && h("div", { class: "filters" }, select("Follow", names.map((n) => [n, n]), on, (v) => { on = v; plot.redraw(); })), plot,
      asTable([["", (r) => r.name, "l"], ...part.x.map((x, i) => [x, (r) => show(r.values[i])])], part.series));
  }
  const DRAW = { heat, scatter: dots, line: trend };
  function draw(part, all) {
    const filled = part.type === "table" ? part.rows.length : part.type === "heat" ? part.y.length : part.type === "scatter" ? part.points.length : part.series.length;
    const body = !filled ? h("p", { class: "note missing" }, part.note || "Nothing recorded here yet.") : part.type === "table" ? figures(part, part.columns, all) : DRAW[part.type](part);
    return section(part.title, part.ask && part.total > part.rows.length ? more(T("stats/guru/" + pack(part.ask)), `All ${show(part.total)}`) : null, body, filled && part.note ? note(part.note) : null);
  }

  /* ── A question in the address: name_value_name_value ──────────── */
  const pack = (ask) => Object.entries(ask).flatMap(([k, v]) => String(v).split(",").filter(Boolean).map((x) => `${k}_${x.replace(/[^A-Za-z0-9]/g, "")}`)).join("_") || "kind_bat";
  function unpack(text) {
    const bits = String(text || "").split("_"), out = {};
    for (let i = 0; i + 1 < bits.length; i += 2) if (/^[a-z]+$/.test(bits[i]) && bits[i + 1]) out[bits[i]] = out[bits[i]] ? out[bits[i]] + "," + bits[i + 1] : bits[i + 1];
    return out;
  }
  HQ.packQuestion = pack;
  const tools = (title, path, file) => h("div", { class: "actions" }, h("button", { type: "button", class: "btn soft", onclick: () => HQ.share(path, title) }, icon("share"), "Share"), file && h("button", { type: "button", class: "btn soft", onclick: () => HQ.save(file) }, "Download CSV"));

  /* ── The list of reports ───────────────────────────────────────── */
  async function hub(ov) {
    const d = await get(api("reports")), out = h("div");
    const list = (rows) => h("div", { class: "list" }, rows.map((r) => link(T("stats/r/" + r.key), { class: "row" }, h("span", { class: "who" }, h("b", null, r.title), r.in && h("small", null, r.in)), icon("right"))));
    const fold = (words) => {
      const q = words.trim().toLowerCase();
      if (q) {
        const hits = d.sections.flatMap((x) => x.reports.filter((r) => (r.title + " " + x.title + " " + r.how).toLowerCase().includes(q)).map((r) => ({ ...r, in: x.title }))).sort((a, b) => b.title.toLowerCase().includes(q) - a.title.toLowerCase().includes(q));
        return out.replaceChildren(hits.length ? list(hits) : empty("No report by that name", "Try a shorter word, or ask your own question in Statsguru."));
      }
      out.replaceChildren(h("div", { class: "report-groups" }, d.sections.map((x) => h("details", { class: "panel fold", open: open[x.key], ontoggle: (e) => { open[x.key] = e.target.open; } }, h("summary", null, h("b", null, x.title), h("small", { class: "muted" }, HQ.plural(x.reports.length, "report"))), list(x.reports)))));
    };
    fold("");
    return [h("h1", null, "Reports"), h("nav", { class: "doors tools-row", "aria-label": "Tools" }, link(T("stats/guru"), null, h("b", null, "Statsguru"), h("small", null, "Ask your own question with filters")), link(T("stats/whatif"), null, h("b", null, "What happens when…"), h("small", null, "How a team does when something happens")), link(T("stats/versus"), null, h("b", null, "Compare any two"), h("small", null, "Players, teams or managers"))),
      h("div", { class: "search" }, h("input", { type: "search", placeholder: "Find a report", "aria-label": "Find a report", oninput: (e) => fold(e.target.value) })), out];
  }

  async function report(ov, key, args) {
    const list = await get(api("reports")), group = list.sections.find((x) => x.reports.some((r) => r.key === key));
    if (!group) return empty("No such report", "It may have been renamed.", h("div", { class: "actions", style: { "justify-content": "center" } }, link(T("stats/r"), { class: "btn" }, "All reports")));
    const span = args[0] === "all" ? "all" : "this", stage = ["league", "knockouts"].includes(args[1]) ? args[1] : "", team = /^\d+$/.test(args[2] || "") && args[2] !== "0" ? args[2] : "";
    const path = (k, a, b, c) => { const rest = [a, b || "any", c || "0"]; if (rest[2] === "0") { rest.pop(); if (rest[1] === "any") { rest.pop(); if (rest[0] === "this") rest.pop(); } } return T(["stats/r", k, ...rest].join("/")); };
    const q = query([["span", span === "all" ? "all" : ""], ["stage", stage], ["team", team]]), d = await get(api(`report/${key}${q ? "?" + q : ""}`)), swap = (p) => HQ.go(p, { same: true });
    return [link(T("stats/r"), { class: "more back" }, "All reports"), h("h1", null, d.title), h("p", { class: "note" }, d.how),
      h("div", { class: "filters many" }, select("Report", list.sections.map((x) => ({ group: x.title, items: x.reports.map((r) => [r.key, r.title]) })), key, (v) => swap(path(v, span, stage, team))),
        select("Seasons", [["this", "This tournament"], ["all", "All seasons"]], span, (v) => swap(path(key, v, stage, team))), select("Stage", [["", "All matches"], ["league", "League stage"], ["knockouts", "Knockouts"]], stage, (v) => swap(path(key, span, v, team))),
        select("Team", [["", "All teams"], ...ov.teams.map((t) => [t.id, t.name])], team, (v) => swap(path(key, span, stage, v)))),
      h("p", { class: "note" }, `From ${HQ.plural(d.matches, "match", "matches")}${d.seasons.length > 1 ? ` in ${d.seasons.length} seasons` : ""}. ${d.notes.join(" ")}`), d.parts.map((p) => draw(p)), tools(`${d.title}, ${ov.tournament.name}`, HQ.route.path, `/sheet/${HQ.tid}/${key}.csv${q ? "?" + q : ""}`)];
  }

  /* ── Statsguru ─────────────────────────────────────────────────── */
  const TEXTS = { from: "date", to: "date" };
  async function guru(ov, text) {
    const ask = Object.assign({ kind: "bat" }, unpack(text)), known = await get(api("guru/options" + (ask.span === "all" ? "?span=all" : "")));
    if (!known.kinds.some(([k]) => k === ask.kind)) ask.kind = "bat";
    const go = (change) => { const next = Object.assign({}, ask, { page: "" }, change); for (const k in next) if (!next[k]) delete next[k]; HQ.go(T("stats/guru/" + pack(next)), { same: true }); };
    const dims = known.dims.filter((d) => d.kinds.includes(ask.kind)), by = (ask.by || (ask.kind === "team" ? "team" : "player")).split(","), figures = known.figures[ask.kind];
    const kind = (k) => { const keep = {}; for (const d of known.dims) if (ask[d.key] && d.kinds.includes(k)) keep[d.key] = ask[d.key]; const only = by.filter((b) => (known.dims.find((d) => d.key === b) || { kinds: [] }).kinds.includes(k)); HQ.go(T("stats/guru/" + pack(Object.assign(keep, { kind: k, by: only.join(",") }, ask.span && { span: ask.span }))), { same: true }); };
    const filled = dims.filter((d) => d.values.length > 1 || ask[d.key]), adding = filled.filter((d) => !ask[d.key]), chips = [];
    for (const d of dims) if (ask[d.key]) for (const slug of ask[d.key].split(",")) chips.push([d.key, slug, `${d.label}: ${(d.values.find(([k]) => k === slug) || [0, slug])[1]}`]);
    for (const [k, label] of known.ranges) if (ask[k]) chips.push([k, ask[k], `${label}: ${TEXTS[k] ? ask[k].replace(/^(\d{4})-?(\d\d)-?(\d\d)$/, "$1-$2-$3") : ask[k]}`]);
    const drop = ([k, slug]) => go({ [k]: ask[k].split(",").filter((x) => x !== slug).join(",") });
    const value = h("div", { class: "field" });
    const offer = (key) => {
      const d = adding.find((x) => x.key === key), range = known.ranges.find(([k]) => k === key);
      if (d) return value.replaceChildren(select("Is", [["", "Choose…"], ...d.values], "", (v) => v && go({ [key]: v })));
      if (!range) return value.replaceChildren();
      const input = h("input", { type: TEXTS[key] || "number", min: 0, max: 999999, inputmode: "numeric" });
      value.replaceChildren(h("form", { class: "one-value", onsubmit: (e) => { e.preventDefault(); if (input.value) go({ [key]: input.value.replace(/\D/g, "") }); } }, h("label", { class: "field" }, h("span", null, range[1]), input), h("button", { class: "btn soft", type: "submit" }, "Add")));
    };
    const extra = known.ranges.filter(([k]) => !ask[k] && !(ask.kind === "team" && !["from", "to", "minm"].includes(k)) && !(ask.kind === "field" && k === "minb"));
    const q = query(Object.entries(ask)), title = h("h1", null, "Statsguru");
    let d;
    const basics = () => [h("div", { class: "filters many guru-main" }, select("For each", dims.map((d) => [d.key, d.label]), by[0], (v) => go({ by: [v, by[1] === v ? "" : by[1]].filter(Boolean).join(",") })),
        select("And for each", [["", "Nothing else"], ...dims.filter((d) => d.key !== by[0]).map((d) => [d.key, d.label])], by[1] || "", (v) => go({ by: [by[0], v].filter(Boolean).join(",") })),
        select("Ranked by", figures, d ? d.sort : ask.sort || "", (v) => go({ sort: v, dir: "" })),
        h("div", { class: "field" }, h("span", null, "Everything else"), h("button", { type: "button", class: "btn soft", "aria-expanded": String(open.guru), onclick: (e) => { open.guru = !open.guru; e.currentTarget.setAttribute("aria-expanded", String(open.guru)); e.currentTarget.closest(".panel").querySelector(".guru-more").hidden = !open.guru; } }, "Order, seasons…"))),
      h("div", { class: "filters many guru-more", hidden: !open.guru }, select("Order", [["", "Best first"], ["desc", "Highest first"], ["asc", "Lowest first"]], ask.dir || "", (v) => go({ dir: v })),
        select("Seasons", [["", "This tournament"], ["all", "All seasons"]], ask.span || "", (v) => go({ span: v })), select("Show", [["", "Totals"], ["innings", "Single matches"]], ask.view || "", (v) => go({ view: v })),
        select("Simulated matches", [["", "Included"], ["real", "Left out"], ["sim", "Only these"]], ask.sims || "", (v) => go({ sims: v })))];
    const controls = () => h("div", { class: "panel" }, choice(known.kinds, ask.kind, kind, "Kind of figures"), basics(),
      h("div", { class: "filters add-filter" }, select("Add a filter", [["", "Choose…"], ...adding.map((d) => [d.key, d.label]), ...extra], "", offer), value),
      chips.length > 0 && h("div", { class: "chips" }, chips.map((c) => h("button", { type: "button", class: "chip", onclick: () => drop(c), "aria-label": `Remove ${c[2]}` }, c[2], h("span", { "aria-hidden": "true" }, " ×"))), h("button", { type: "button", class: "chip", onclick: () => HQ.go(T("stats/guru/kind_" + ask.kind), { same: true }) }, "Clear all")));
    try { d = await get(api("guru?" + q)); } catch (e) { if (e.status !== 400) throw e; return [title, controls(), empty("That question can't be asked", e.message)]; }
    const head = [...d.by.map((b) => b[1]), ...d.columns.map((c) => c[1]), ...(d.single ? ["Match", "Against", "Result"] : [])];
    const rows = d.rows.map((r) => [...r.names.map((n, i) => (r.links[i] ? Object.assign({ v: n }, r.links[i]) : n)), ...d.columns.map(([k]) => r.value[k]), ...(d.single ? [{ v: r.match.no ? "M" + r.match.no : "Match", m: r.match.id, t: r.match.t, g: r.match.game }, r.match.against, { W: "Won", L: "Lost", T: "Tied" }[r.match.res]] : [])]);
    const pages = Math.ceil(d.total / d.size), cols = head.map((name, i) => [i === d.by.length ? h("b", null, name) : name, (r) => (i === d.by.length ? h("b", null, cell(r[i])) : cell(r[i])), i && wordy(rows, i) ? "l" : null]);
    const page = (n, text) => h("button", { type: "button", class: "btn soft", disabled: n < 1 || n > pages, onclick: () => go({ page: String(n) }) }, text);
    return [title, controls(), h("div", { class: "block-head", style: { "margin-top": "22px" } }, h("h2", null, `${d.sorted_by}, ${d.down ? "highest" : "lowest"} first`), h("span", { class: "muted" }, HQ.plural(d.total, "row"))),
      rows.length ? grid(cols, rows) : empty("Nothing matches", "Take a filter away or lower a minimum."),
      pages > 1 && h("div", { class: "actions pager-row" }, page(d.page - 1, "Previous"), h("span", { class: "muted" }, `Page ${d.page} of ${pages}`), page(d.page + 1, "Next")),
      note(`From ${d.coverage.used} of ${HQ.plural(d.coverage.matches, "finished match", "finished matches")}${d.coverage.seasons > 1 ? ` in ${d.coverage.seasons} seasons` : ""}. ${d.notes.join(" ")}`), tools(`Statsguru, ${ov.tournament.name}`, HQ.route.path, `/sheet/${HQ.tid}/statsguru.csv?${q}`)];
  }

  /* ── What happens when ─────────────────────────────────────────── */
  async function whatif(ov, args) {
    const o = await get(api("whatif/options"));
    if (!o.teams.length) return empty("No matches yet", "This needs finished matches with scorecards.");
    const team = o.teams.find((t) => String(t.id) === args[0]) || o.teams[0], asked = args.slice(1).filter(Boolean), kinds = Object.fromEntries(o.conditions.map((c) => [c.key, c])), names = Object.fromEntries(team.players);
    const go = (id, list) => HQ.go(T(["stats/whatif", id, ...list].join("/")), { same: true });
    const words = (text) => { const [k, ...rest] = text.split("_"), c = kinds[k]; return c ? [names[rest[0]] ? c.label.replace("Player", names[rest[0]]) : c.label, c.needs.includes("number") && rest.at(-1)].filter(Boolean).join(": ") : text; };
    const form = h("form", { class: "panel" }), fields = h("div", { class: "filters" });
    let pick = o.conditions[0].key, who = (team.players[0] || [""])[0], number = "30";
    const fill = () => { const c = kinds[pick]; fields.replaceChildren(...[c.needs.includes("player") && select("Player", team.players, who, (v) => { who = v; }), c.needs.includes("number") && h("label", { class: "field" }, h("span", null, "Number"), h("input", { type: "number", min: 0, max: 999, value: number, required: true, oninput: (e) => { number = e.target.value; } }))].filter(Boolean)); };
    form.addEventListener("submit", (e) => { e.preventDefault(); const c = kinds[pick]; go(team.id, [...asked, [pick, ...c.needs.map((n) => (n === "player" ? who : String(+number)))].join("_")]); });
    fill();
    form.append(h("div", { class: "filters" }, select("Team", o.teams.map((t) => [t.id, t.name]), team.id, (v) => go(v, []))), h("div", { class: "filters" }, select("When this happens", o.conditions.map((c) => [c.key, c.label]), pick, (v) => { pick = v; number = { early: "3", takes: "3", captain: "50", total: "180", under: "140", concedes: "150" }[v] || "30"; fill(); })), fields,
      h("div", { class: "actions" }, h("button", { class: "btn", type: "submit", disabled: asked.length >= o.most }, asked.length ? "Add this condition" : "Show the record")));
    const out = [link(T("stats/r"), { class: "more back" }, "All reports"), h("h1", null, "What happens when…"), h("p", { class: "note" }, "Pick a team and one or more conditions. Not batting, being left out and scoring nought are treated as three different things."), form,
      asked.length > 0 && h("div", { class: "chips asked" }, asked.map((a, i) => h("button", { type: "button", class: "chip", onclick: () => go(team.id, asked.filter((_, j) => j !== i)), "aria-label": `Remove ${words(a)}` }, words(a), h("span", { "aria-hidden": "true" }, " ×"))))];
    if (!asked.length) return out;
    try {
      const d = await get(api(`whatif?team=${team.id}&` + asked.map((a) => "if=" + encodeURIComponent(a.replace(/_/g, ":"))).join("&")));
      return [...out, d.parts.map((p) => draw(p, true)), d.notes.map((n) => note(n)), tools(`What happens when: ${d.team}`, HQ.route.path)];
    } catch (e) { if (e.status !== 400) throw e; return [...out, empty("That can't be asked", e.message)]; }
  }

  /* ── Any two ───────────────────────────────────────────────────── */
  async function versus(ov, args) {
    const what = ["player", "team", "manager"].includes(args[0]) ? args[0] : "team", span = args[3] === "all" ? "all" : "this", o = await get(api("versus/options" + (span === "all" ? "?span=all" : ""))), list = o[what];
    const go = (w, a, b, sp) => HQ.go(T(["stats/versus", w, a || "0", b || "0", sp].join("/")), { same: true }), head = [link(T("stats/r"), { class: "more back" }, "All reports"), h("h1", null, "Compare any two")];
    const kinds = h("div", { style: { margin: "14px 0" } }, choice([["team", "Teams"], ["manager", "Managers"], ["player", "Players"]], what, (w) => go(w, "", "", span), "What to compare"));
    if (list.length < 2) return [...head, kinds, empty("Not enough to compare", what === "manager" ? "Managers are known only for matches people played themselves." : "This needs finished matches.")];
    const a = list.some(([k]) => k === args[1]) ? args[1] : list[0][0], b = list.some(([k]) => k === args[2]) && args[2] !== a ? args[2] : list.find(([k]) => k !== a)[0];
    const d = await get(api("versus?" + query([["what", what], ["a", a], ["b", b], ["span", span]])));
    return [...head, kinds, h("div", { class: "filters many" }, select("First", list, a, (v) => go(what, v, b, span)), select("Second", list, b, (v) => go(what, a, v, span)), select("Seasons", [["this", "This tournament"], ["all", "All seasons"]], span, (v) => go(what, a, b, v))),
      d.parts.map((p) => (p.better ? section(p.title, null, sides(p)) : draw(p, true))), tools(d.names.join(" and "), HQ.route.path)];
  }
  /* The better figure is bold, and only where better means something. */
  function sides(part) {
    const value = (v) => parseFloat(v), wins = (row, i) => { const way = part.better[part.rows.indexOf(row)], x = value(row[i]), y = value(row[3 - i]); return way && !Number.isNaN(x) && !Number.isNaN(y) && x !== y && way * x > way * y; };
    return grid([[part.columns[0], (r) => r[0]], ...[1, 2].map((i) => [part.columns[i], (r) => h(wins(r, i) ? "b" : "span", null, show(r[i]))])], part.rows);
  }

  async function manager(ov, args) {
    const span = args[1] === "this" ? "this" : "all", d = await get(api(`manager/${args[0]}?span=${span}`));
    return [link(T("stats/r/managers"), { class: "more back" }, "All managers"), h("h1", null, d.name), h("p", { class: "form-line" }, HQ.form([...d.form]), h("span", { class: "muted" }, "Latest first")),
      h("div", { style: { margin: "14px 0" } }, choice([["all", "All seasons"], ["this", "This tournament"]], span, (v) => HQ.go(T(`stats/manager/${args[0]}${v === "this" ? "/this" : ""}`), { same: true }), "Seasons")),
      h("dl", { class: "facts" }, d.tiles.map(([name, value]) => h("div", null, h("dt", null, name), h("dd", null, show(value))))), note(d.notes[0]), d.parts.map((p) => draw(p)),
      tools(d.name, HQ.route.path)];
  }

  HQ.platform = { manager, r: (ov, args) => (args[0] ? report(ov, args[0], args.slice(1)) : hub(ov)), guru: (ov, args) => guru(ov, args[0]), whatif, versus };
})();
