/* Stats HQ: the owner names the captain. */
(function () {
  "use strict";
  const { h, link, T, section, empty, note, plural, pages } = HQ;
  const GROUPS = [["Batters and keepers", ["Batsman", "Wicket Keeper"]], ["All-rounders", ["All-rounder"]], ["Bowlers", ["Bowler"]]];

  function editor(board, team, tour) {
    const box = h("div", { class: "sheet-edit" });
    let held = null, busy = false, said = null;
    const about = (p) => p.hurt ? `Injured, out for ${plural(p.hurt, "match", "matches")}` : p.playing === false ? "Not in your saved Playing XI" : p.playing ? "In your Playing XI" : null;
    const row = (p) => h("button", { type: "button", class: "man" + (held === p.id ? " on" : "") + (p.hurt ? " hurt" : ""), "aria-pressed": String(held === p.id), "data-at": "c" + p.id, onclick: () => { if (busy) return; held = held === p.id || p.id === board.captain ? null : p.id; said = null; draw(); } },
      h("span", { class: "who" }, h("b", null, p.name, p.id === board.captain && h("abbr", { class: "cap", title: "Captain" }, "C")), about(p) && h("small", null, about(p))), h("strong", null, p.rating == null ? "" : p.rating));
    async function save(p) {
      busy = true; draw();
      try {
        const fresh = await HQ.private(`/api/me/captain/${tour.id}/${team.id}`, { captain: p.id });
        for (const k of Object.keys(board)) delete board[k];
        Object.assign(board, fresh); held = null; said = null;
        const own = (HQ.mine || []).find((m) => m.id === team.id); if (own) own.captain = fresh.state;
        HQ.get(`/api/t/${tour.id}/team/${team.id}`, true).catch(() => {});      /* My club shows it at once */
        HQ.toast(`${p.name} is your captain`); if (HQ.tg && HQ.tg.HapticFeedback) HQ.tg.HapticFeedback.notificationOccurred("success");
      } catch (e) { said = e.message; }
      busy = false; draw();
    }
    function draw() {
      const at = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.at : null;
      const now = board.players.find((p) => p.id === board.captain), next = board.players.find((p) => p.id === held), wrong = board.state && board.state.words;
      const costs = next && board.cost > 0 && next.id !== board.last;
      box.replaceChildren(...[
        said ? h("p", { class: "ribbon bad", role: "alert" }, said) : wrong ? h("p", { class: "ribbon bad", role: "status" }, wrong) : now && h("p", { class: "ribbon good", role: "status" }, `${now.name} is your captain`),
        GROUPS.map(([name, roles]) => { const men = board.players.filter((p) => roles.includes(p.role) || (name === GROUPS[0][0] && !GROUPS.some((g) => g[1].includes(p.role))));
          return men.length > 0 && section(name, null, men[0].bonus && h("p", { class: "note" }, `A captain from here gives ${men[0].bonus}.`), h("div", { class: "men" }, men.map(row))); }),
        next && h("div", { class: "save" }, h("p", { class: "holding" }, next.hurt ? `${next.name} is injured, so there is no bonus until the injury is over.` : next.playing === false ? `${next.name} isn't in your saved Playing XI. Put them in, or there is no bonus.` : `Counts from your next match.`,
          costs && ` A new captain costs your team ${board.cost} unity, once.`),
          h("button", { type: "button", class: "btn", disabled: busy, "data-at": "save", onclick: () => save(next) }, busy ? "Saving…" : `Make ${next.name} captain`),
          h("button", { type: "button", class: "btn soft", disabled: busy, onclick: () => { held = null; draw(); } }, "Cancel")),
      ].flat().filter(Boolean));
      if (at) { const again = box.querySelector(`[data-at="${at}"]`); if (again) again.focus({ preventScroll: true }); }
    }
    draw();
    return box;
  }

  pages.captain = async (route, ov) => {
    if (!HQ.initData) return empty("Open this in Telegram", "Only the owner of a team can name its captain, so I need to know who you are.");
    if (!HQ.mine) return h("div", { class: "sk tall" });
    const own = HQ.mine.filter((m) => m.t === ov.tournament.id), id = +route.args[0] || (own[0] || {}).id;
    if (!own.some((m) => m.id === id)) return empty("This isn't your team", "Only the owner and co-owners of a team can name its captain.", link(T(""), { class: "btn" }, "Go to the start"));
    const board = await HQ.private(`/api/me/captain/${ov.tournament.id}/${id}`), team = HQ.teams[id];
    return [own.length > 1 && h("div", { class: "strip" }, own.map((m) => link(T("captain/" + m.id), { class: "chip" + (m.id === id ? " on" : "") }, m.name))),
      HQ.club.coat(team, "Your captain"), editor(board, team, ov.tournament),
      note("Your captain leads every match until you change it. The bonus counts only when he is in the starting eleven.")];
  };
  /* On My club, when something is wrong with the captain, or when there is no dressing room to show him in. */
  function reminder(own, room) {
    if (!own || !own.captain || (room && !own.captain.words)) return null;
    const { name, words } = own.captain;
    return h("div", { class: "panel switch team-set " + (words ? "none" : "ready") }, h("div", null, h("b", null, !name ? "Name your captain" : words ? "Your captain needs a look" : `Captain: ${name}`), h("p", null, words || "Leads your team in every match.")),
      link(T("captain/" + own.id), { class: "btn" + (words ? "" : " soft") }, name ? "Change" : "Choose"));
  }
  HQ.captain = { editor, reminder };
})();
