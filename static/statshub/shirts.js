/* Stats HQ: the owner chooses the shirt numbers. */
(function () {
  "use strict";
  const { h, link, T, section, empty, note, avatar, pages } = HQ;

  function editor(board, team, tour) {
    const box = h("div", { class: "sheet-edit" });
    let held = null, busy = false, said = null, typed = "";
    async function save(p, number) {
      busy = true; draw();
      try {
        Object.assign(board, await HQ.private(`/api/me/shirts/${tour.id}/${team.id}`, { player: p.id, number }));
        held = null; said = null; typed = "";
        HQ.toast(`${p.name} wears number ${number}`); if (HQ.tg && HQ.tg.HapticFeedback) HQ.tg.HapticFeedback.notificationOccurred("success");
      } catch (e) { said = e.message; }
      busy = false; draw();
    }
    const row = (p) => h("button", { type: "button", class: "man" + (held === p.id ? " on" : ""), "aria-pressed": String(held === p.id), "data-at": "n" + p.id, onclick: () => { if (busy) return; held = held === p.id ? null : p.id; said = null; typed = ""; draw("number"); } },
      h("i", { class: "no" }, p.number), p.face && avatar(Object.assign({ tid: team.id }, p)), h("span", { class: "who" }, h("b", null, p.name), h("small", null, p.chosen ? `${p.role} · you chose this number` : p.role)));
    function draw(focus) {
      const at = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.at : null, next = board.players.find((p) => p.id === held);
      const number = /^\d{1,3}$/.test(typed) ? +typed : null, fits = number != null && number >= board.least && number <= board.most, other = fits && board.players.find((p) => p.number === number && p.id !== held);
      const button = next && h("button", { type: "submit", class: "btn", disabled: busy || !fits || number === (next.chosen ? next.number : null) || !!(other && other.chosen), "data-at": "save" }, busy ? "Saving…" : "Save number");
      box.replaceChildren(...[
        said && h("p", { class: "ribbon bad", role: "alert" }, said),
        section("Shirt numbers", null, h("div", { class: "men" }, board.players.map(row))),
        next && h("form", { class: "save", onsubmit: (e) => { e.preventDefault(); if (!busy && !button.disabled) save(next, number); } },
          h("label", { class: "field shirt-no" }, h("span", null, `Number for ${next.name}`), h("input", { type: "number", inputmode: "numeric", min: board.least, max: board.most, value: typed, placeholder: String(next.number), "data-at": "number", oninput: (e) => { typed = e.currentTarget.value; draw("number"); } })),
          other && h("p", { class: "holding", role: "status" }, other.chosen ? `${other.name} wears ${number}. Give ${other.name} another number first.` : `${other.name} has ${number} now and gets another one.`), button,
          h("button", { type: "button", class: "btn soft", disabled: busy, onclick: () => { held = null; draw(); } }, "Cancel")),
      ].flat().filter(Boolean));
      const again = box.querySelector(`[data-at="${focus || at}"]`); if (again) again.focus({ preventScroll: true });
    }
    draw();
    return box;
  }

  pages.shirts = async (route, ov) => {
    if (!HQ.initData) return empty("Open this in Telegram", "Only the owner of a team can choose its shirt numbers, so I need to know who you are.");
    if (!HQ.mine) return h("div", { class: "sk tall" });
    const own = HQ.mine.filter((m) => m.t === ov.tournament.id), id = +route.args[0] || (own[0] || {}).id;
    if (!own.some((m) => m.id === id)) return empty("This isn't your team", "Only the owner and co-owners of a team can choose its shirt numbers.", link(T(""), { class: "btn" }, "Go to the start"));
    const board = await HQ.private(`/api/me/shirts/${ov.tournament.id}/${id}`), team = HQ.teams[id];
    return [own.length > 1 && h("div", { class: "strip" }, own.map((m) => link(T("shirts/" + m.id), { class: "chip" + (m.id === id ? " on" : "") }, m.name))),
      HQ.club.coat(team, "Shirt numbers"), editor(board, team, ov.tournament),
      note("Tap a player to change the number. It is on the jersey in every picture. Players you leave alone keep the number the bot gave them.")];
  };
  HQ.shirts = { editor };
})();
