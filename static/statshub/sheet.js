/* Stats HQ: naming your team before the match. Tap two players and they change places. */
(function () {
  "use strict";
  const { h, icon, link, T, section, empty, note, choice, pages } = HQ;
  const ROLE = { "Batsman": "Batter", "Wicket Keeper": "Keeper", "All-rounder": "All-rounder", "Bowler": "Bowler" };
  const GROUPS = [["Batters", (p) => !p.keeper && !p.bowler], ["Keepers", (p) => p.keeper], ["All-rounders", (p) => p.bowler && p.role !== "Bowler" && !p.keeper], ["Bowlers", (p) => p.role === "Bowler"]];
  const drafts = {};      /* what is on screen and not saved, for each team and plan */
  const pad = (ids, size) => Array.from({ length: size }, (_, n) => (ids[n] == null ? null : ids[n]));
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

  /* The rules again, so they can be ticked off while choosing. The server has the last word. */
  function checks(board, now) {
    const by = new Map(board.players.map((p) => [p.id, p])), xi = now.xi.map((i) => by.get(i)).filter(Boolean), extra = now.impact.filter((i) => by.has(i)), r = board.rules;
    const count = (test) => xi.filter(test).length, hurt = [...xi, ...extra.map((i) => by.get(i))].filter((p) => p.hurt);
    const abroad = count((p) => p.overseas), out = [[xi.length === 11, `${xi.length} of 11`], [count((p) => p.keeper) > 0, "Keeper"], [count((p) => p.bowler) >= 5, `Bowling ${count((p) => p.bowler)}, needs 5`]];
    if (r.overseas) out.push([abroad >= r.overseas[0] && abroad <= r.overseas[1], `Overseas ${abroad}, ${r.overseas[0] ? `${r.overseas[0]} to ${r.overseas[1]}` : `most ${r.overseas[1]}`}`]);
    for (const x of r.rating) { const have = count((p) => p.rating != null && p.rating <= x.max_rating); out.push([have >= x.min_players, `Rated ${x.max_rating} or less: ${have} of ${x.min_players}`]); }
    if (board.options) out.push([extra.length === board.options, `Impact ${extra.length} of ${board.options}`]);
    if (hurt.length) out.push([false, `Injured: ${hurt.map((p) => p.name).join(", ")}`]);
    return out;
  }
  /* Where two taps lead. A place is ["xi", n], ["impact", n] or ["rest", id]. */
  function swapped(now, a, b) {
    const next = { xi: now.xi.slice(), impact: now.impact.slice() }, at = (p) => p[0] === "rest" ? p[1] : now[p[0]][p[1]], put = (p, id) => { if (p[0] !== "rest") next[p[0]][p[1]] = id; };
    if (a[0] === "rest" && b[0] === "rest") return now;
    put(a, at(b)); put(b, at(a));
    return next;
  }

  function editor(board, team, tour) {
    const key = (plan) => `${team.id}:${plan}`, by = new Map(board.players.map((p) => [p.id, p])), known = (ids) => ids.map((i) => (by.has(i) ? i : null));
    const start = (plan) => { const s = board.saved[plan] || (plan === "bowl" && board.saved.main) || null, from = s || board.best; return { xi: pad(known(from.xi), 11), impact: pad(known(from.impact), board.options) }; };
    let plan = editor.plan && editor.team === team.id ? editor.plan : "main", held = null, busy = false, said = null;
    const box = h("div", { class: "sheet-edit" });
    const now = () => drafts[key(plan)] || start(plan), dirty = () => !board.saved[plan] || !same(now(), start(plan));
    const set = (next) => { if (busy) return; drafts[key(plan)] = next; said = null; held = null; draw(); };

    function tap(place) {
      if (busy) return;
      if (held && same(held, place)) { held = null; return draw(); }
      if (!held) { held = place; return draw(); }
      if (held[0] === "rest" && place[0] === "rest") { held = place; return draw(); }
      set(swapped(now(), held, place));
    }
    function row(place, id, number) {
      const p = by.get(id), on = held && same(held, place), marks = p && [ROLE[p.role] || p.role, p.overseas && "overseas", `bat ${p.bat || "–"}`, `bowl ${p.bowl || "–"}`].filter(Boolean).join(" · ");
      return h("button", { type: "button", class: "man" + (on ? " on" : "") + (!p ? " gap" : p.hurt ? " hurt" : ""), "aria-pressed": String(!!on), "data-at": place.join("-"), onclick: () => tap(place) },
        number != null && h("i", { class: "no" }, number), h("span", { class: "who" }, h("b", null, p ? p.name : "Empty place", p && p.id === board.captain && h("abbr", { class: "cap", title: "Captain" }, "C")), h("small", null, !p ? "Tap here, then a player" : p.hurt ? `Injured, out for ${HQ.plural(p.hurt, "match", "matches")}` : marks)), h("strong", null, p && p.rating != null ? p.rating : ""));
    }
    async function send(body, done) {
      const at = key(plan), sent = drafts[at];
      busy = true; draw();
      try {
        const fresh = await HQ.private(`/api/me/team/${tour.id}/${team.id}`, body);
        for (const k of Object.keys(board)) delete board[k];
        Object.assign(board, fresh); if (drafts[at] === sent) delete drafts[at];
        const own = (HQ.mine || []).find((m) => m.id === team.id); if (own) own.sheet = fresh.state;
        HQ.toast(done); said = null; if (HQ.tg && HQ.tg.HapticFeedback) HQ.tg.HapticFeedback.notificationOccurred("success");
      } catch (e) { said = e.message; }
      busy = false; held = null; draw();
    }
    function draw() {
      const at = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.at : null;
      editor.plan = plan; editor.team = team.id; box.inert = busy;      /* what is being saved stays as it is */
      const mine = now(), rules = checks(board, mine), good = rules.every(([ok]) => ok), saved = board.saved[plan], other = plan === "bowl" && !saved && !drafts[key("bowl")];
      const used = new Set([...mine.xi, ...mine.impact]), rest = board.players.filter((p) => !used.has(p.id));
      const tell = said ? ["bad", said] : saved && saved.problem && !dirty() ? ["bad", saved.problem] : !saved && plan === "main" ? ["", "Not saved yet. This is your best team by rating"] : dirty() && !other ? ["", "Changes not saved"] : saved ? ["good", "Saved. This team plays"] : null;
      box.replaceChildren(...[
        choice(board.plans.map((p) => [p.key, p.name]), plan, (k) => { if (busy) return draw(); plan = k; held = null; said = null; draw(); }, "Which team"),
        tell && h("p", { class: "ribbon " + tell[0], role: "status" }, tell[1]),
        other ? h("div", { class: "panel" }, h("p", null, "Your main team also plays when you bowl first. You can name another eleven for that, for example with one more bowler."),
          h("div", { class: "actions" }, h("button", { type: "button", class: "btn", disabled: !board.saved.main, onclick: () => set(start("bowl")) }, "Name another eleven")), !board.saved.main && note("Save your main team first."))
          : [h("ul", { class: "ticks", "aria-label": "Rules" }, rules.map(([ok, text]) => h("li", { class: ok ? "ok" : "no" }, icon(ok ? "check" : "close"), text))),
            by.has(board.captain) && !mine.xi.includes(board.captain) && h("p", { class: "ribbon", role: "status" }, `Your captain ${by.get(board.captain).name} isn't in this eleven, so nobody gets the captain bonus.`),
            h("p", { class: "note tapping", "aria-live": "polite" }, held ? "Now tap the player to change places with." : "Tap two players and they change places. The order is the batting order."),
            h("div", { class: "cols even picks" },
              h("div", null, section("Playing XI", null, h("div", { class: "men" }, mine.xi.map((id, n) => row(["xi", n], id, n + 1)))),
                board.options > 0 && section("Impact Player options", null, h("div", { class: "men pink" }, mine.impact.map((id, n) => row(["impact", n], id))), note("In the match your Impact Player can only be one of these."))),
              h("div", null, section("Not in the team", null, rest.length ? GROUPS.map(([name, test]) => { const group = rest.filter(test).sort((a, b) => (b.rating || 0) - (a.rating || 0)); return group.length > 0 && [h("p", { class: "day" }, name), h("div", { class: "men" }, group.map((p) => row(["rest", p.id], p.id)))]; }) : note("Everyone is in the team.")))),
            h("div", { class: "save" }, held && h("p", { class: "holding" }, h("b", null, (by.get(held[0] === "rest" ? held[1] : mine[held[0]][held[1]]) || { name: "The empty place" }).name), " swaps with the next one you tap.", h("button", { type: "button", class: "more", onclick: () => { held = null; draw(); } }, "Cancel")), h("button", { type: "button", class: "btn", disabled: busy || !good || !dirty(), onclick: () => send({ plan, xi: now().xi, impact: now().impact }, "Team saved") }, busy ? "Saving…" : dirty() ? "Save team" : "Saved"),
              h("button", { type: "button", class: "btn soft", disabled: busy, onclick: () => set({ xi: pad(board.best.xi, 11), impact: pad(board.best.impact, board.options) }) }, "Best team"),
              drafts[key(plan)] && saved && dirty() && h("button", { type: "button", class: "btn soft", onclick: () => { delete drafts[key(plan)]; set(start(plan)); } }, "Undo"),
              plan === "bowl" && h("button", { type: "button", class: "btn soft", disabled: busy, onclick: () => { if (saved) return send({ plan, clear: true }, "The main team plays"); delete drafts[key(plan)]; held = null; draw(); } }, "Use main team"))],
      ].flat().filter(Boolean));
      if (at) { const again = box.querySelector(`[data-at="${at}"]`); if (again) again.focus({ preventScroll: true }); }
    }
    draw();
    return box;
  }

  pages.xi = async (route, ov) => {
    if (!HQ.initData) return empty("Open this in Telegram", "Only the owner of a team can name it, so I need to know who you are.");
    if (!HQ.mine) return h("div", { class: "sk tall" });
    const own = HQ.mine.filter((m) => m.t === ov.tournament.id), id = +route.args[0] || (own[0] || {}).id;
    if (!own.some((m) => m.id === id)) return empty("This isn't your team", "Only the owner and co-owners of a team can name it.", link(T(""), { class: "btn" }, "Go to the start"));
    const board = await HQ.private(`/api/me/team/${ov.tournament.id}/${id}`), team = HQ.teams[id];
    return [own.length > 1 && h("div", { class: "strip" }, own.map((m) => link(T("xi/" + m.id), { class: "chip" + (m.id === id ? " on" : "") }, m.name))),
      HQ.club.coat(team, "Your team for every match, until you change it"), editor(board, team, ov.tournament),
      note("Right after the toss the bot posts this team by itself. Nobody else can see it before. If someone is injured by then, one of your Impact options takes the place.")];
  };
  /* On My club: is the team named, and the way to it. */
  function reminder(own) {
    if (!own || !own.sheet) return null;
    const { state, words } = own.sheet;
    return h("div", { class: "panel switch team-set " + state }, h("div", null, h("b", null, state === "ready" ? "Your Playing XI is set" : state === "none" ? "Name your Playing XI" : "Your Playing XI needs a change"),
      h("p", null, state === "ready" ? "It plays by itself after the toss, with your Impact options." : state === "none" ? "After the toss nobody picks any more. Name your eleven and the Impact options now." : words)), link(T("xi/" + own.id), { class: "btn" + (state === "ready" ? " soft" : "") }, state === "ready" ? "Change" : "Set team"));
  }
  HQ.sheet = { checks, swapped, reminder };
})();
