/* Stats HQ: the owner chooses the shirt numbers, and a picture of their own for a player. */
(function () {
  "use strict";
  const { h, link, T, section, empty, note, avatar, pages } = HQ;

  function editor(board, team, tour) {
    const box = h("div", { class: "sheet-edit" });
    let held = null, busy = false, said = null, typed = "", file = null, shown = null;
    const at = `/api/me/picture/${tour.id}/${team.id}`, clear = () => { file = null; shown = null; said = null; };
    async function work(job) { busy = true; said = null; draw(); try { await job(); } catch (e) { said = e.message; } busy = false; draw(); }
    const look = (p, kind) => work(async () => { shown = null; shown = await HQ.upload(`${at}/${p.id}/${kind}`, file); });
    const use = (p, body, words) => work(async () => { Object.assign(board, await HQ.private(at, body)); clear(); HQ.toast(words); });
    /* Choose a file, say what it is, see the card, send it. */
    const own = (p) => h("div", { class: "own-pic" }, h("b", null, "Picture"),
      h("p", null, p.own === "waiting" ? "Your picture is with the admin. The bot tells you when it is decided." : p.own === "live" ? "Your own picture is on the cards." : "Use a picture of your own: a PNG with no background."),
      shown ? [h("img", { src: shown.card, alt: `${p.name} on a card` }), h("p", null, "An admin checks it first. Until then the cards stay as they are."),
        h("button", { type: "button", class: "btn", disabled: busy, "data-at": "use", onclick: () => use(p, { do: "send", id: shown.id }, "Sent to the admin") }, busy ? "Sending…" : "Use it")] : null,
      file && h("div", { class: "actions" }, [["drawing", "It is a drawing"], ["photo", "It is a photo"]].map(([kind, words]) => h("button", { type: "button", class: "btn soft", disabled: busy || !!(shown && shown.kind === kind), "data-at": kind, onclick: () => look(p, kind) }, words))),
      file && !shown && h("p", null, busy ? "Drawing the card…" : "A drawn head gets your team's jersey. A real photo is shown just as it is."),
      h("div", { class: "actions" }, h("label", { class: "btn soft file" }, file || p.own ? "Choose another picture" : "Choose a picture", h("input", { type: "file", accept: "image/png,image/webp", disabled: busy, "data-at": "file", onchange: (e) => { const f = e.currentTarget.files[0]; if (!f) return; clear(); file = f; draw(); } })),
        p.own && !file && h("button", { type: "button", class: "btn soft", disabled: busy, "data-at": "remove", onclick: () => use(p, { do: "remove", player: p.id }, `${p.name} has the usual picture again`) }, "Remove my picture")));
    async function save(p, number) {
      busy = true; draw();
      try {
        Object.assign(board, await HQ.private(`/api/me/shirts/${tour.id}/${team.id}`, { player: p.id, number }));
        held = null; said = null; typed = "";
        HQ.toast(`${p.name} wears number ${number}`); if (HQ.tg && HQ.tg.HapticFeedback) HQ.tg.HapticFeedback.notificationOccurred("success");
      } catch (e) { said = e.message; }
      busy = false; draw();
    }
    const row = (p) => h("button", { type: "button", class: "man" + (held === p.id ? " on" : ""), "aria-pressed": String(held === p.id), "data-at": "n" + p.id, onclick: () => { if (busy) return; held = held === p.id ? null : p.id; typed = ""; clear(); draw(); } },
      h("i", { class: "no" }, p.number), p.face && avatar(Object.assign({ tid: team.id }, p)), h("span", { class: "who" }, h("b", null, p.name), h("small", null, [p.role, p.chosen && "you chose this number", p.own === "waiting" ? "picture not approved yet" : p.own && "your own picture"].filter(Boolean).join(" · "))));
    function draw(focus) {
      const at = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.at : null, next = board.players.find((p) => p.id === held);
      const number = /^\d{1,3}$/.test(typed) ? +typed : null, fits = number != null && number >= board.least && number <= board.most, other = fits && board.players.find((p) => p.number === number && p.id !== held);
      const button = next && h("button", { type: "submit", class: "btn", disabled: busy || !fits || number === (next.chosen ? next.number : null) || !!(other && other.chosen), "data-at": "save" }, busy ? "Saving…" : "Save number");
      /* The tapped player opens right there, under the name. */
      const open = next && h("div", { class: "open" }, said && h("p", { class: "holding", role: "alert" }, said),
        h("form", { onsubmit: (e) => { e.preventDefault(); if (!busy && !button.disabled) save(next, number); } },
          h("label", { class: "field shirt-no" }, h("span", null, `Number for ${next.name}`), h("input", { type: "number", inputmode: "numeric", min: board.least, max: board.most, value: typed, placeholder: String(next.number), "data-at": "number", oninput: (e) => { typed = e.currentTarget.value; draw("number"); } })),
          other && h("p", { class: "holding", role: "status" }, other.chosen ? `${other.name} wears ${number}. Give ${other.name} another number first.` : `${other.name} has ${number} now and gets another one.`), button), own(next));
      box.replaceChildren(section("Your players", null, h("div", { class: "men" }, board.players.map((p) => [row(p), p.id === held && open]))));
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
      HQ.club.coat(team, "Shirts and pictures"), editor(board, team, ov.tournament),
      note("Tap a player to change the number or the picture. Players you leave alone keep the number the bot gave them.")];
  };
  HQ.shirts = { editor };
})();
