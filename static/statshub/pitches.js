/* Stats HQ: the pitch draft. Whose turn it is, how many pitches of each type are left, and what every team has. */
(function () {
  "use strict";
  const { h, link, T, crest, section, empty, note, pages } = HQ;
  const time = (s) => s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  const HOW = { pick: "", time: "The time was up", auto: "Picked for them" };

  function screen(board, ov) {
    const box = h("div", { class: "ground" }), tid = ov.tournament.id, name = (id) => (HQ.teams[id] || {}).name || "A team";
    let busy = false, said = null, armed = null, until = 0, drawn = "", reads = 0;
    const own = () => (HQ.mine || []).filter((m) => m.t === tid).map((m) => m.id), sum = () => JSON.stringify({ ...board, left: 0 });
    const take = (fresh) => { board = fresh; until = Date.now() + (board.left || 0) * 1000; }, left = () => Math.max(0, Math.round((until - Date.now()) / 1000));
    const load = async () => { const reply = await fetch(`/api/t/${tid}/pitches`); if (!reply.ok) throw new Error("The draft couldn't be loaded. Try again shortly."); return reply.json(); };
    const myTurn = () => board.turn && own().includes(board.turn.team);
    const soil = (kind) => ({ "--soil": HQ.ground.SOIL[kind] || "#b5a26c" });

    async function pick(kind) {
      if (busy) return;
      busy = true; reads++; draw();
      try {
        await HQ.private(`/api/me/ground/${tid}/${board.turn.team}`, { pick: kind, turn: board.turn.no });
        said = null; HQ.toast(`${kind}: it's yours`);
        if (HQ.tg && HQ.tg.HapticFeedback) HQ.tg.HapticFeedback.notificationOccurred("success");
      } catch (e) { said = e.message; }
      try { take(await load()); } catch (e) { said = said || e.message; }
      busy = false; armed = null; draw();
    }
    function stage() {
      const t = board.turn;
      if (!t) return h("p", { class: "note" }, "The pitch draft is over. Owners choose one of their three pitches for each home match.");
      const who = HQ.teams[t.team] || {}, me = myTurn();
      return h("div", { class: "onclock" + (me ? " me" : ""), style: { "--c": who.colour || "#0f2a6b" } }, crest(who, "l"),
        h("div", null, h("small", null, `Round ${t.round} of 3, pick ${t.pick}`), h("b", null, me ? "Your turn" : who.name), t.next.length > 0 && h("small", null, `Next: ${t.next.map((i) => (HQ.teams[i] || {}).short || name(i)).join(", ")}`)),
        h("strong", { class: "left", role: "timer" }, board.status === "paused" ? "Paused" : time(left())));
    }
    function type(k) {
      const can = board.status === "live" && myTurn() && board.turn.can.includes(k.name), sure = armed === k.name, has = myTurn() && (board.teams.find((x) => x.id === board.turn.team) || { kinds: [] }).kinds.includes(k.name);
      return h("div", { class: "row soil" + (k.left || can ? "" : " gone") }, h("span", { class: "swatch", "aria-hidden": "true", style: soil(k.name) }),
        h("span", { class: "who" }, h("b", null, k.name), h("small", null, `Good for ${k.helps}`)), h("span", { class: "spare" }, h("b", null, k.left), " left"),
        has ? h("small", { class: "muted" }, "You have it") : can && h("button", { type: "button", class: "btn" + (sure ? "" : " soft"), disabled: busy, "data-at": k.name, onclick: () => { if (sure) return pick(k.name); armed = k.name; draw(); } }, sure ? "Sure?" : "Pick"));
    }
    const team = (t) => h("div", { class: "row lot" + (own().includes(t.id) ? " me" : "") }, crest(HQ.teams[t.id], "s"), h("span", { class: "who" }, h("b", null, name(t.id)),
      h("span", { class: "lots" }, [0, 1, 2].map((n) => h("span", { class: t.kinds[n] ? "" : "open", style: t.kinds[n] ? soil(t.kinds[n]) : null }, t.kinds[n] || "–")))));

    function draw() {
      const at = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.at : null, on = board.status !== "done";
      drawn = sum();
      const types = section(on ? myTurn() ? "Pick a pitch" : "Pitches left" : "Spare pitches", null, h("div", { class: "list" }, board.types.map(type)), note(on ? `There are ${board.copies} of each type. Every team gets three different ones. When the time is up, the pick is made for you.` : "A club can lay one of these during the season, for money from its purse. Its old pitch goes back."));
      const teams = section("Every team", null, h("div", { class: "list" }, board.teams.map(team)));
      const last = on && board.last.length > 0 && section("Last picks", null, h("div", { class: "list" }, board.last.map((e) => h("div", { class: "row" }, crest(HQ.teams[e.team], "s"), h("span", { class: "who" }, h("b", null, e.kind), h("small", null, [name(e.team), HOW[e.what]].filter(Boolean).join(" · ")))))));
      box.replaceChildren(...[said && h("p", { class: "ribbon bad", role: "alert" }, said), stage(), on ? [types, last, teams] : [teams, types]].flat(2).filter(Boolean));
      if (at) { const again = box.querySelector(`[data-at="${at}"]`); if (again) again.focus({ preventScroll: true }); }
    }
    take(board); draw();
    let asked = Date.now(), away = 0;
    const beat = setInterval(async () => {
      if (!box.isConnected) { if (++away > 5) clearInterval(beat); return; }
      away = 0;
      const clock = box.querySelector(".left");
      if (clock && board.status === "live") { clock.textContent = time(left()); clock.classList.toggle("soon", left() <= 15); }
      if (busy || document.hidden || Date.now() - asked < (board.status === "live" ? 3000 : board.status === "done" ? 6e4 : 1e4)) return;
      asked = Date.now();
      const read = ++reads;
      try {
        const fresh = await load(), was = myTurn();
        if (busy || read !== reads) return; // a newer answer is on the page, or on its way
        const no = board.turn && board.turn.no;
        take(fresh);
        if (sum() !== drawn) { if (!board.turn || board.turn.no !== no) armed = null; draw(); if (myTurn() && !was) HQ.toast("It's your turn"); }
      } catch (e) { /* the next look tries again */ }
    }, 1000);
    return box;
  }

  pages.pitches = async (route, ov) => {
    if (HQ.initData && !HQ.mine) return h("div", { class: "sk tall" });
    const reply = await fetch(`/api/t/${ov.tournament.id}/pitches`);
    if (reply.status === 404) return empty("No pitch draft here", "The teams of this tournament don't pick their pitches in a draft.", link(T("table"), { class: "btn" }, "See the table"));
    const board = await reply.json();
    if (!reply.ok) throw new Error(board.message || "The draft couldn't be loaded. Try again shortly.");
    return [h("div", { class: "block-head" }, h("h1", null, "Home pitches")), screen(board, ov)];
  };
})();
