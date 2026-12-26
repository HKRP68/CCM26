/* Stats HQ: recorded evidence, not estimates of missing match data. */
(function () {
  "use strict";
  const { h, get, T, show, select, section, grid, note, empty } = HQ;
  const GROUPS = [
    { group: "Batting and bowling", items: [["positions", "Batting position & XI instability"], ["overs", "Runs & wickets by over"], ["firstball", "First-ball wickets"], ["hands", "Bowlers vs RHB / LHB"], ["dependency", "Player dependency"]] },
    { group: "Players and fielding", items: [["impact", "Impact Players"], ["rating", "Low-rated performers"], ["gender", "Male vs female players"], ["fielding", "Catches, drops & costly chances"], ["fights", "Simulated player exchanges"]] },
    { group: "Auction and draft", items: [["investment", "Investment & player value"]] },
    { group: "Teams and tournament", items: [["toss", "Toss wins & losses"], ["manager", "Manager performance"], ["qual", "Saved qualification forecasts"], ["qualmin", "Lowest odds, still qualified"], ["fairplay", "Fair Play evidence"], ["coverage", "Data coverage"]] }
  ];
  const TITLES = Object.fromEntries(GROUPS.flatMap((g) => g.items));
  const PREFIX = "stats/evidence/";
  const path = (category, ...parts) => T(PREFIX + [category, ...parts].join("/"));
  const fetchReport = (tid, category, filters = {}) => {
    const params = new URLSearchParams({ category });
    for (const [k, v] of Object.entries(filters)) {
      if (Array.isArray(v)) v.forEach((value) => params.append(k, value));
      else if (v !== "" && v != null) params.set(k, v);
    }
    return get(`/api/t/${tid}/evidence?${params}`);
  };
  const filterNumber = (label, value, min, max) => {
    const input = h("input", { type: "number", min, max, step: 1, value, required: true });
    return [h("label", { class: "field" }, h("span", null, label), input), input];
  };

  function result(data) {
    const summary = Object.entries(data.summary || {});
    const coverage = data.covered != null ? h("div", { class: "evidence-coverage panel" },
      h("div", { class: "block-head" }, h("span", null, data.category.startsWith("qual") ? "Computed snapshots" : "Recorded evidence"),
        h("b", null, `${show(data.covered)} / ${show(data.total)}`)),
      h("progress", { max: data.total || 1, value: data.covered, "aria-label": "Evidence coverage" }),
      h("small", { class: "muted" }, data.total ? "Only observed records can contribute to these figures." : "No eligible records yet.")) : null;
    return [
      coverage,
      data.captured_at && note("Captured " + data.captured_at.replace("T", " ").slice(0, 16) + " UTC"),
      summary.length > 0 && h("div", { class: "tiles evidence-summary" }, summary.map(([name, value]) => h("div", { class: "tile" }, h("b", null, show(value)), h("small", null, name)))),
      data.tables.map((t) => section(t.title, null, t.rows.length ? grid(t.columns.map((name, i) => [name, (r) => show(r[i])]), t.rows)
        : empty("No qualifying recorded evidence", "An empty list does not prove that the event never happened."))),
      data.note && note(data.note)
    ];
  }

  /* Keep the last local dependency selection on refresh, but never mix teams
     from different tournaments. A fresh route still defaults to the threshold 30. */
  let dependencyState = null;
  async function dependency(tid, ov) {
    const all = await get(`/api/t/${tid}/players`);
    if (!ov.teams.length) return empty("No teams yet", "Player-dependency analysis needs recorded team scorecards.");
    if (!dependencyState || dependencyState.tid !== tid) dependencyState = { tid, team: String(ov.teams[0].id), names: [], threshold: 30, run: false };
    const state = dependencyState;
    if (!ov.teams.some((t) => String(t.id) === state.team)) { state.team = String(ov.teams[0].id); state.names = []; state.run = false; }
    const choices = h("div", { class: "evidence-players", role: "group", "aria-label": "Players" });
    const output = h("div", { "aria-live": "polite" });
    const [thresholdField, thresholdInput] = filterNumber("Maximum runs per player", state.threshold, 0, 999);
    const button = h("button", { class: "btn", type: "submit" }, "Analyse matches");
    let revision = 0;
    function drawChoices() {
      const names = [...new Set(all.players.filter((p) => String(p.tid) === state.team).map((p) => p.name))].sort((a, b) => a.localeCompare(b));
      state.names = state.names.filter((n) => names.includes(n));
      choices.replaceChildren(...names.map((name) => {
        const input = h("input", { type: "checkbox", checked: state.names.includes(name), onchange: (e) => {
          if (e.target.checked && state.names.length < 11) state.names.push(name);
          else if (e.target.checked) { e.target.checked = false; return; }
          else state.names = state.names.filter((n) => n !== name);
          revision++; state.run = false; button.disabled = !state.names.length;
          output.replaceChildren(note("Select Analyse matches to refresh the results."));
        } });
        return h("label", { class: "evidence-player" }, input, h("span", null, name));
      }));
      if (!names.length) choices.append(note("No players with recorded appearances for this team."));
      button.disabled = !state.names.length;
    }
    async function run() {
      if (!state.names.length) return;
      const mark = ++revision;
      state.run = true;
      state.threshold = +thresholdInput.value;
      output.replaceChildren(note("Loading matching fixtures…"));
      button.disabled = true;
      try {
        const data = await fetchReport(tid, "dependency", { team: state.team, player: state.names, threshold: state.threshold });
        if (mark === revision) output.replaceChildren(h("div", null, result(data)));
      } catch (error) {
        if (mark === revision) output.replaceChildren(note(error.message));
      } finally {
        if (mark === revision) button.disabled = !state.names.length;
      }
    }
    thresholdInput.addEventListener("input", () => {
      revision++; state.run = false; state.threshold = thresholdInput.value;
      button.disabled = !state.names.length;
      output.replaceChildren(note("Select Analyse matches to refresh the results."));
    });
    const form = h("form", { class: "panel evidence-form", onsubmit: (e) => { e.preventDefault(); run(); } },
      h("div", { class: "filters" },
        select("Team", ov.teams.map((t) => [t.id, t.name]), state.team, (v) => {
          revision++; state.team = v; state.names = []; state.run = false; output.replaceChildren(); drawChoices();
        }), thresholdField),
      h("h3", null, "Select players (up to 11)"), choices, h("div", { class: "actions" }, button));
    drawChoices();
    if (state.run && state.names.length) run();
    return [form, output, note("Every selected player must actually bat and finish at or below the threshold. DNB is not a score of zero.")];
  }

  HQ.evidence = async (route, ov) => {
    const [, choice, a, b] = route.args, category = Object.hasOwn(TITLES, choice) ? choice : "positions";
    const tid = ov.tournament.id;
    const nav = h("div", { class: "filters" }, select("Report", GROUPS, category, (v) => HQ.go(path(v), { same: true })));
    const header = [h("h1", null, "Advanced Stats"), nav, h("h2", null, TITLES[category])];
    if (category === "dependency") return h("div", { class: "evidence-report" }, header, await dependency(tid, ov));

    const filters = {}, controls = [];
    if (category === "investment") {
      const modes = [["all", "All acquisitions"], ["auction", "Auction / RTM"], ["draft", "Draft selections"], ["retained", "Retentions"], ["other", "Other"]];
      const source = modes.some(([value]) => value === a) ? a : "all";
      filters.source = source;
      controls.push(h("div", { class: "filters" },
        select("Acquisition", modes, source, (v) => HQ.go(path(category, v), { same: true }))));
    }
    if (category === "rating") {
      const rating = /^\d{1,3}$/.test(a || "") && +a >= 1 && +a <= 100 ? +a : 85;
      filters.rating = rating;
      const [field, input] = filterNumber("Maximum card rating", rating, 1, 100);
      controls.push(h("form", { class: "filters", onsubmit: (e) => { e.preventDefault(); HQ.go(path(category, input.value), { same: true }); } },
        field, h("button", { class: "btn soft", type: "submit" }, "Apply")));
    }
    const model = a === "strength" ? "strength" : "neutral";
    if (category === "qual" || category === "qualmin") {
      filters.model = model;
      if (category === "qual" && /^\d+$/.test(b || "")) filters.fixture = b;
    }
    const data = await fetchReport(tid, category, filters);
    if (category === "qual" || category === "qualmin") {
      controls.push(h("div", { class: "filters" },
        select("Forecast model", [["neutral", "Neutral"], ["strength", "Team strength"]], model,
          (v) => HQ.go(path(category, v, ...(filters.fixture ? [filters.fixture] : [])), { same: true })),
        category === "qual" && select("After fixture", [["", "Latest captured"], ...data.fixtures.map((f) => [f.id, `M${f.number} · fixture #${f.id}`])],
          filters.fixture || "", (v) => HQ.go(path(category, model, ...(v ? [v] : [])), { same: true }))));
    }
    return h("div", { class: "evidence-report" }, header, controls, result(data));
  };
})();
