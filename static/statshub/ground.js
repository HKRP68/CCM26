/* Stats HQ: the home ground. Three pitches, worn by every match, and what their owner does with them. */
(function () {
  "use strict";
  const { h, icon, link, T, section, empty, note, plural, pages } = HQ;
  const SOIL = { Dusty: "#c08f4f", Dry: "#cfa873", Green: "#5f9f4b", Hard: "#b99d62", Even: "#a9a968", Bouncy: "#a88b55", Flat: "#d6c38c", Dead: "#c9bda1" };
  const TONE = { Fresh: "g", Used: "", Worn: "p", Crumbling: "p" };
  const buzz = () => { if (HQ.tg && HQ.tg.HapticFeedback) HQ.tg.HapticFeedback.notificationOccurred("success"); };

  /* The pitch from above: its soil, two creases, and more cracks the more it is worn. */
  function art(p) {
    const cracks = Array.from({ length: Math.round(p.wear / 7) }, (_, n) => { const at = (n * 37 + p.slot * 53) % 100, down = (n * 61 + p.slot * 29) % 100;
      return h("i", { style: { left: 17 + at * .42 + "%", top: 8 + down * .78 + "%", width: 10 + (n * 7) % 16 + "px", transform: `rotate(${(n * 47 + p.slot * 31) % 180 - 90}deg)` } }); });
    return h("div", { class: "turf" + (p.damp ? " damp" : ""), "aria-hidden": "true", style: { "--soil": SOIL[p.type] || "#b5a26c" } }, cracks);
  }
  function card(p, under) {
    return h("div", { class: "pitch" + (p.resting ? " resting" : "") }, art(p), h("div", { class: "about" },
      h("h3", null, h("span", null, `Pitch ${p.slot + 1}`), p.type),
      h("div", { class: "meter" }, h("span", null, p.level), h("b", null, p.wear + "%"), h("div", { class: "lane " + TONE[p.level], role: "img", "aria-label": `${p.wear} percent worn` }, h("i", { style: { width: Math.max(2, p.wear) + "%" } }))),
      h("p", null, "Good for ", h("b", null, p.helps), ". ", p.matches ? plural(p.matches, "match", "matches") + " so far." : "No match yet."),
      (p.damp || p.resting) && h("p", { class: "now" }, [p.damp && "Watered: damp for the next match on it.", p.resting && "Resting: not for your next home match."].filter(Boolean).join(" ")), under));
  }
  /* For everyone, on a team's page. */
  const show = (ground) => ground ? section("Home pitches", null, h("div", { class: "pitches" }, ground.pitches.map((p) => card(p))), note("Every match wears the pitch it is played on. A worn pitch helps spinners and makes runs harder, for both teams.")) : null;

  function editor(board, team, tour) {
    const box = h("div", { class: "ground" });
    let busy = false, said = null, armed = null, lay = {}, kinds = board.pitches.map((p) => p.type);
    async function send(body, done) {
      if (busy) return;
      busy = true; draw();
      try {
        const fresh = await HQ.private(`/api/me/ground/${tour.id}/${team.id}`, body);
        for (const k of Object.keys(board)) delete board[k];
        Object.assign(board, fresh); kinds = board.pitches.map((p) => p.type);
        const own = (HQ.mine || []).find((m) => m.id === team.id); if (own) own.ground = fresh.state;
        said = null; HQ.toast(done); buzz();
      } catch (e) { said = e.message; }
      busy = false; armed = null; lay = {}; draw();
    }
    /* A job can't be taken back, so it asks once more. */
    const jobs = (p) => board.job.ready ? h("div", { class: "jobs" }, board.jobs.map((j) => { const key = `${j.key}-${p.slot}`, sure = armed === key;
      return h("button", { type: "button", class: "btn" + (sure ? "" : " soft"), disabled: busy || (j.key === "roll" && !p.wear) || (j.key === "rest" && p.resting), "data-at": key, title: j.about, onclick: () => { if (sure) return send({ job: j.key, slot: p.slot, after: board.job.after }, `${j.name}: done`); armed = key; draw(); } }, sure ? `${j.name} pitch ${p.slot + 1}: sure?` : j.name); })) : null;
    const picker = (p) => h("label", { class: "kind" }, h("span", null, `Pitch ${p.slot + 1}`), h("select", { disabled: busy, "data-at": "kind-" + p.slot, onchange: (e) => { kinds[p.slot] = e.target.value; said = null; draw(); } },
      board.types.map((t) => h("option", { value: t.name, selected: t.name === kinds[p.slot] }, `${t.name}: good for ${t.helps}`))));
    /* A new pitch costs money and can't be taken back, so it asks once more. */
    function relay(n) {
      const slot = lay.slot === undefined ? board.pitches.reduce((a, b) => b.wear > a.wear ? b : a).slot : lay.slot, kind = lay.kind || (n.types[0] || {}).name, sure = armed === "new";
      const choice = (words, at, value, list, set) => h("label", { class: "kind" }, h("span", null, words), h("select", { disabled: busy, "data-at": at, onchange: (e) => { set(e.target.value); armed = null; draw(); } }, list.map(([v, text]) => h("option", { value: v, selected: v === value }, text))));
      return section("Lay a new pitch", null, h("div", { class: "panel" }, h("p", null, n.no || (n.types.length ? `The next one costs ${HQ.coaches.money(n.price)}, from your club's purse (${HQ.coaches.money(n.purse)}). It is fresh, and you can do this ${n.left === 1 ? "once" : "twice"} more this season.` : "No other type is spare now.")),
        !n.no && kind && [h("div", { class: "kinds" }, choice("Replace", "new-slot", slot, board.pitches.map((p) => [p.slot, `Pitch ${p.slot + 1}: ${p.type}, ${p.wear}% worn`]), (v) => { lay.slot = +v; }),
          choice("With", "new-kind", kind, n.types.map((t) => [t.name, t.name + (t.spare == null ? "" : ` (${t.spare} spare)`)]), (v) => { lay.kind = v; })),
          h("div", { class: "actions" }, h("button", { type: "button", class: "btn" + (sure ? "" : " soft"), disabled: busy, "data-at": "new", onclick: () => { if (sure) return send({ new: kind, slot, cost: n.price }, `Pitch ${slot + 1} is ${kind} now`); armed = "new"; draw(); } }, sure ? `${HQ.coaches.money(n.price)}: sure?` : "Lay it"))]));
    }
    function game(m) {
      const mine = m.slot == null ? m.auto : m.slot, pick = (slot, text, small) => h("button", { type: "button", class: "slot" + (slot === m.slot ? " on" : ""), "aria-pressed": String(slot === m.slot), disabled: busy, "data-at": `m${m.id}-${slot}`,
        onclick: () => slot !== m.slot && send({ match: m.id, slot }, slot == null ? "The freshest pitch" : `On pitch ${slot + 1}`) }, h("b", null, text), h("small", null, small));
      return h("div", { class: "panel game" }, h("p", null, h("b", null, `v ${m.vs}`), m.no ? ` · Match ${m.no}` : ""),
        m.fixed ? h("p", { class: "muted" }, `The admin has set a ${m.fixed} pitch.`)
          : m.locked ? h("p", { class: "muted" }, icon("lock"), ` Both captains have been told: pitch ${mine + 1}, ${m.type || board.pitches[mine].type}.`)
            : h("div", { class: "slots", role: "group", "aria-label": `Pitch against ${m.vs}` }, pick(null, "Auto", m.auto == null ? "freshest" : `pitch ${m.auto + 1} now`), board.pitches.map((p) => pick(p.slot, `${p.slot + 1} ${p.type}`, p.resting && m.auto != null ? "resting" : p.level.toLowerCase()))));
    }
    function draw() {
      const at = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.at : null, changed = kinds.some((k, n) => k !== board.pitches[n].type), twice = new Set(kinds).size < 3;
      const job = board.job.first ? "Your groundstaff start after your first match." : board.job.ready ? "One job after each match. Roll takes 10 off the wear. Water takes 5 off and leaves it damp, which helps fast bowlers. Rest takes 20 off, but nobody plays there in your next home match."
        : board.job.done ? `Done: ${board.jobs.find((j) => j.key === board.job.done.job).name.toLowerCase()}, pitch ${board.job.done.slot + 1}. The next job comes after your next match.` : "You have no home match left.";
      box.replaceChildren(...[
        said && h("p", { class: "ribbon bad", role: "alert" }, said),
        board.open && section("Choose your three pitches", null, h("div", { class: "panel" }, h("p", null, "Three different types. You can change them until your first home match."), h("div", { class: "kinds" }, board.pitches.map(picker)),
          h("div", { class: "actions" }, h("button", { type: "button", class: "btn", disabled: busy || twice || (!changed && board.chosen), onclick: () => send({ types: kinds }, "Pitches saved") }, busy ? "Saving…" : twice ? "Choose three different types" : changed || !board.chosen ? "Save pitches" : "Saved")))),
        board.draft && board.draft !== "done" && h("div", { class: "panel switch team-set none" }, h("div", null, h("b", null, "The pitch draft is on"), h("p", null, "Until it is over you see the pitches you had.")), link(T("pitches"), { class: "btn" }, "Open the draft")),
        section("Pitches", null, h("div", { class: "pitches" }, board.pitches.map((p) => card(p, jobs(p))))),
        h("p", { class: "note" }, h("b", null, "Groundstaff. "), job),
        board.new && relay(board.new),
        board.draft === "done" && h("p", { class: "note" }, link(T("pitches"), {}, "Who has which pitches")),
        board.matches.length > 0 && section("Your home matches", null, h("div", { class: "games" }, board.matches.map(game)), note("Your opponent sees your choice. It can't change once both captains are told, before the toss.")),
      ].flat().filter(Boolean));
      if (at) { const again = box.querySelector(`[data-at="${at}"]`); if (again) again.focus({ preventScroll: true }); }
    }
    draw();
    return box;
  }

  pages.ground = async (route, ov) => {
    if (!HQ.initData) return empty("Open this in Telegram", "Only the owner of a team can look after its pitches, so I need to know who you are.");
    if (!HQ.mine) return h("div", { class: "sk tall" });
    const own = HQ.mine.filter((m) => m.t === ov.tournament.id), id = +route.args[0] || (own[0] || {}).id;
    if (!own.some((m) => m.id === id)) return empty("This isn't your ground", "Only the owner and co-owners of a team can look after its pitches.", link(T(""), { class: "btn" }, "Go to the start"));
    const board = await HQ.private(`/api/me/ground/${ov.tournament.id}/${id}`), team = HQ.teams[id];
    return [own.length > 1 && h("div", { class: "strip" }, own.map((m) => link(T("ground/" + m.id), { class: "chip" + (m.id === id ? " on" : "") }, m.name))),
      HQ.club.coat(team, board.stadium || "Home ground"), editor(board, team, ov.tournament)];
  };
  /* On My club: what there is to do at the ground. */
  function reminder(own) {
    if (!own || !own.ground) return null;
    const { state, words } = own.ground, todo = state === "types" || state === "draft" || state === "match";
    return h("div", { class: "panel switch team-set " + (todo ? "none" : "ready") }, h("div", null, h("b", null, { draft: "The pitch draft is on", types: "Choose your home pitches", match: "Choose the pitch for your next home match", job: "Your groundstaff are waiting", ok: "Your home ground" }[state]), h("p", null, words)),
      link(T(state === "draft" ? "pitches" : "ground/" + own.id), { class: "btn" + (todo ? "" : " soft") }, state === "draft" ? "Open the draft" : "Open ground"));
  }
  HQ.ground = { show, reminder, art, SOIL };
})();
