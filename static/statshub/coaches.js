/* Stats HQ: clubs with a purse. The coach draft, every club's coaches, and what an owner does with the money. */
(function () {
  "use strict";
  const { h, icon, link, T, crest, section, empty, note, grid, plural, choice, more, pages, DASH } = HQ;
  const CR = 1e7, LAKH = 1e5, trim = (n) => n.toFixed(2).replace(/\.?0+$/, "");
  /* "4 Cr", "24.6 lakh" */
  const money = (v) => (v < 0 ? "−" : "") + (Math.abs(v) >= CR ? trim(Math.abs(v) / CR) + " Cr" : trim(Math.abs(v) / LAKH) + " lakh");
  const stars = (n) => h("span", { class: "stars", role: "img", "aria-label": plural(n, "star") }, "★".repeat(n), h("i", null, "★".repeat(3 - n)));
  const time = (s) => s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  const buzz = () => { if (HQ.tg && HQ.tg.HapticFeedback) HQ.tg.HapticFeedback.notificationOccurred("success"); };
  const SAID = { counter: "won with a counter", sign: "signed", list: "signed from their list", pass: "passed", time: "ran out of time", skip: "couldn't pick", ai: "finished the draft" };
  const BOOK = { sign: "Signed", go: "Let go", pay: "Paid what was owed", seats: "New stand", pitch: "New pitch", tickets: "Tickets", tv: "TV money", sponsor: "Shirt sponsor", target: "Target reached", stock: "New to earn with", shop: "Club shop", ground: "Around the stadium", fans: "More fans", physio: "Physio hired", care: "Physio's fee", fee: "Match fees", season: "Start of the season" };
  /* Crore typed by hand, in rupees. NaN when that isn't a price of whole lakhs. */
  const whole = (text) => { const said = String(text).trim().replace(",", "."); return /^\d{1,5}(\.\d{1,2})?$/.test(said) ? Math.round(+said * 100) * LAKH : NaN; };
  const face = (kind) => h("span", { class: "kind-mark", "aria-hidden": "true" }, { head: "HC", bat: "BAT", pace: "PACE", spin: "SPIN", field: "FLD", mental: "MIND" }[kind]);

  /* For everyone, on a team's page. */
  const show = (staff) => staff ? section("Coaches", more(T("stats/coaches"), "Coach stats"), staff.length ? h("div", { class: "list" }, staff.map((s) => link(T("coachstats/" + s.id), { class: "row coach" }, face(s.kind), h("span", { class: "who" }, h("b", null, s.name), h("small", null, s.about, s.won || s.lost ? ` · ${s.won} won, ${s.lost} lost` : "", s.unhappy ? " · unpaid and angry" : "")), stars(s.stars)))) : h("div", { class: "panel" }, "No coach yet.")) : null;

  /* The whole page. `board` is replaced whenever the server says something new. */
  function screen(board, team, ov) {
    const box = h("div", { class: "coaches" }), tid = ov.tournament.id, name = (id) => (HQ.teams[id] || {}).name || "A club";
    let busy = false, said = null, armed = null, own = {}, kind = null, until = 0, drawn = "", wants = board.mine ? board.mine.wishes.slice() : null, all = false, browse = false, view = "club", every = false, reads = 0;
    const mine = () => board.mine, sum = () => JSON.stringify({ ...board, left: 0, state: 0 }); // all but the clock
    const take = (fresh) => { board = fresh; until = Date.now() + (board.left || 0) * 1000; if (fresh.mine && !dirty()) { wants = fresh.mine.wishes.slice(); saved = JSON.stringify(wants); } if (fresh.state) { const own = (HQ.mine || []).find((m) => m.id === team.id); if (own) own.coaches = fresh.state; } };
    let saved = JSON.stringify(wants);
    const dirty = () => JSON.stringify(wants) !== saved;
    const address = team ? `/api/me/coaches/${tid}/${team.id}` : `/api/t/${tid}/coaches`;
    const load = async () => team ? HQ.private(address) : (await fetch(address)).json();

    async function send(body, done) {
      if (busy) return;
      if ("price" in body && Number.isNaN(body.price)) { said = "Give the price in crore, for example 5 or 5.25."; draw(); return; }
      busy = true; reads++; draw();
      try { const fresh = await HQ.private(address, body); if (body.do === "list") saved = JSON.stringify(body.coaches); take(fresh); said = null; HQ.toast(done); buzz(); }
      catch (e) { said = e.message; try { take(await load()); } catch (x) { /* the next look tries again */ } }
      busy = false; armed = null; own = {}; draw();
    }
    /* A price in crore, typed by the owner. It stays while the page is drawn again. */
    const price = (key, start, words) => h("input", { type: "text", inputmode: "decimal", class: "price", "data-at": key, "aria-label": words, value: own[key] === undefined ? trim(start / CR) : own[key], oninput: (e) => { own[key] = e.target.value; } });
    const typed = (key, start) => own[key] === undefined ? start : whole(own[key]);
    /* What costs money asks once more. */
    const sure = (key, text, again, go, given) => { const on = armed === key;
      return h("button", Object.assign({ type: "button", class: "btn" + (on ? "" : " soft"), "data-at": key, disabled: busy, onclick: () => { if (on) return go(); armed = key; draw(); } }, given), on ? again : text); };

    const terms = (o) => [`${money(o.match)} a match`, o.win && `${money(o.win)} more for a win`, o.playoff && `${money(o.playoff)} for the playoffs`].filter(Boolean).join(", ") + ".";
    const report = (id, title) => h("button", { type: "button", class: "btn soft", onclick: () => HQ.view(`/media/report/${tid}/${id}.jpg`, title, T(id ? `coaches/${id}` : "coaches")) }, title);
    const left = () => Math.max(0, Math.round((until - Date.now()) / 1000));
    function stage() {
      const t = board.turn;
      if (board.status === "setup") return h("div", { class: "panel" }, h("p", null, h("b", null, "The coach draft hasn't started. "), `Every club has what was left of its purse, and ${money(board.grant)} on top. The smallest purse picks first.${board.start ? ` When the draft is over, every club starts the season with ${money(board.start)}.` : ""}`),
        mine() && mine().staff.length > 0 && h("p", null, "Your coaches from last season stay with you. The draft fills the places that are free."),
        mine() && h("p", { class: "muted" }, "Make your list now: tap the hearts below. When you are away, the draft picks from your list, best first."));
      if (!t) return null;
      if (board.bid) return table();
      const me = mine() && t.team === mine().team, who = HQ.teams[t.team] || {};
      return h("div", { class: "onclock" + (me ? " me" : ""), style: { "--c": who.colour || "#0f2a6b" } }, crest(who, "l"),
        h("div", null, h("small", null, `Round ${t.round} of ${board.rounds}, pick ${t.pick}`), h("b", null, me ? "Your turn" : who.name), h("small", null, board.next.length ? "Next: " + board.next.slice(0, 3).map((i) => (HQ.teams[i] || {}).short || name(i)).join(", ") : "The last pick")),
        h("strong", { class: "left", role: "timer" }, board.status === "paused" ? "Paused" : time(left())));
    }
    /* A coach on the table: who offers what, and the way to offer more. */
    function table() {
      const b = board.bid, c = board.coaches.find((x) => x.id === b.coach), m = mine(), who = HQ.teams[b.team] || {}, me = m && b.team === m.team, mayI = m && m.counter && !m.counter.no;
      const go = (v) => send({ do: "counter", price: v, n: b.n }, `You offer ${money(v)}`);
      return [h("div", { class: "onclock" + (me ? " me" : ""), style: { "--c": who.colour || "#0f2a6b" } }, crest(who, "l"),
        h("div", null, h("small", null, me ? "Your offer is the highest" : who.name), h("b", null, `${money(b.price)} for ${c.name}`), h("small", null, b.team !== b.by ? `Picked by ${name(b.by)}` : "Other clubs can offer more now")),
        h("strong", { class: "left", role: "timer" }, board.status === "paused" ? "Paused" : time(left()))),
        mayI ? h("div", { class: "panel bid" }, h("p", null, h("b", null, "Offer more. "), `At least ${money(b.least)}, you have ${money(m.purse)}.`),
          h("div", { class: "actions" }, [0, 5e6, 1e7].map((x) => b.least + x).filter((v) => v <= m.purse).map((v) => h("button", { type: "button", class: "btn", disabled: busy, "data-at": "c" + v, onclick: () => go(v) }, money(v)))),
          h("div", { class: "actions" }, price("bid" + b.n, b.least, "Your offer in crore"), h("span", { class: "muted" }, "Cr"), h("button", { type: "button", class: "btn soft", disabled: busy, "data-at": "cown", onclick: () => go(typed("bid" + b.n, b.least)) }, "Offer this")),
          m.counter.out ? h("p", { class: "muted" }, "You said you don't want him. You can still change your mind.") : h("div", { class: "actions" }, h("button", { type: "button", class: "btn soft", disabled: busy, "data-at": "cout", onclick: () => send({ do: "decline", n: b.n }, "OK, not for you") }, "Not for us")),
          b.by !== m.team && h("p", { class: "muted" }, `You can counter ${plural(m.counter.left, "more pick")} of other clubs in this draft.`))
          : m && m.counter && !me && h("p", { class: "note" }, m.counter.no)];
    }
    const turnNo = () => board.turn ? board.turn.n : undefined;
    function row(c) {
      const m = mine(), can = m && m.can.includes(c.id), up = can && !board.bid && (board.status === "done" || (board.status === "live" && board.turn && board.turn.team === m.team)), place = wants ? wants.indexOf(c.id) : -1;
      const fight = up && board.status === "live" && board.counter > 0, key = "p" + c.id, open = fight && armed === "s" + c.id;
      return h("div", { class: "row coach" + (open ? " open" : "") + (c.team ? " gone" : "") + (up ? " can" : "") }, h("span", { class: "who" }, h("b", null, c.name, " ", stars(c.stars)), h("small", null, c.team ? name(c.team) : `${money(c.price)} · ${money(c.fee)} a home match`)),
        !c.team && m && !m.over && board.status !== "done" && h("button", { type: "button", class: "wish" + (place >= 0 ? " on" : ""), "data-at": "w" + c.id, "aria-pressed": String(place >= 0), "aria-label": place >= 0 ? `${c.name}: number ${place + 1} on your list` : `Put ${c.name} on your list`, onclick: () => { if (place >= 0) wants.splice(place, 1); else wants.push(c.id); draw(); } }, place >= 0 ? `♥ ${place + 1}` : "♡"),
        open && h("span", { class: "own" }, price(key, c.price, `Your price for ${c.name}, in crore`), h("small", null, "Cr. Offer more to keep others away.")),
        up && sure("s" + c.id, "Sign", fight ? "Offer this" : `${money(c.price)}: sure?`, () => send({ do: "sign", coach: c.id, price: fight ? typed(key, c.price) : undefined, turn: board.status === "live" ? turnNo() : undefined }, fight ? `Your offer for ${c.name} is in` : `${c.name} signed`)));
    }
    function market() {
      const m = mine(), done = board.status === "done", lacks = done && m ? board.kinds.filter((k) => !m.staff.some((s) => s.kind === k.key)) : [];
      /* After the draft: only for a club that misses someone, or that asks who is free. */
      if (done && (!m || m.over || !lacks.length && !browse)) return null;
      const kinds = done && !browse ? lacks : board.kinds, now = kinds.some((k) => k.key === kind) && kind || (m && m.can.length ? board.coaches.find((c) => m.can.includes(c.id)).kind : kinds[0].key), about = kinds.find((k) => k.key === now), list = board.coaches.filter((c) => c.kind === now), free = list.filter((c) => !c.team), gone = list.filter((c) => c.team);
      const me = m && !board.bid && board.status === "live" && board.turn && board.turn.team === m.team;
      return section(done ? "Free coaches" : "Choose a coach", null, choice(kinds.map((k) => [k.key, k.name.replace(" Coach", "")]), now, (k) => { kind = k; armed = null; draw(); }, "Kind of coach"),
        h("p", { class: "note about" }, about.about), h("div", { class: "list" }, free.map(row), !done && gone.map(row)), done && !free.length && note("Nobody of this kind is free."),
        me && h("div", { class: "actions" }, sure("pass", "Pass this round", "Pass: sure?", () => send({ do: "pass", turn: turnNo() }, "You passed"))));
    }
    function saver() {
      if (!mine() || !dirty()) return null;
      const names = wants.slice(0, 3).map((i) => (board.coaches.find((c) => c.id === i) || {}).name);
      return h("div", { class: "save" }, h("p", { class: "holding" }, h("b", null, `Your list: ${wants.length}`), names.length ? ` · ${names.join(", ")}${wants.length > 3 ? "…" : ""}` : ""),
        h("button", { type: "button", class: "btn", disabled: busy, onclick: () => send({ do: "list", coaches: wants }, "List saved") }, busy ? "Saving…" : "Save my list"));
    }
    function club() {
      const m = mine(); if (!m) return null;
      const tile = (label, value) => h("div", { class: "tile" }, h("small", null, label), h("b", { class: "word" }, value)), g = m.gate, over = ["setup", "done"].includes(board.status) && !m.over;
      return [section("Your club", null, h("div", { class: "tiles four" }, tile("Purse", money(m.purse)), tile("Coaches, a home match", money(m.fees)), tile("Last home crowd", g ? g.crowd.toLocaleString("en") : DASH), tile("Ticket money", g ? money(g.income) : DASH)), m.played > 0 && h("div", { class: "actions" }, report(m.team, "Season report"))),
        m.staff.length > 0 && section("Your coaches", null, h("div", { class: "list" }, m.staff.map((s) => h("div", { class: "row coach" + (s.owed ? " angry" : "") }, face(s.kind), h("span", { class: "who" }, h("b", null, s.name, " ", stars(s.stars)), h("small", null, s.owed ? `😡 You owe ${money(s.owed)}` : `${money(s.fee)} a home match` + (s.kept ? " · stayed from last season" : ""))),
          over && s.owed > 0 && sure("p" + s.id, "Pay", `${money(s.owed)}: sure?`, () => send({ do: "pay", coach: s.id }, "Paid"), s.owed > m.purse ? { disabled: true, title: "Your purse is too small" } : null),
          over && sure("r" + s.id, "Let go", `Costs ${money(s.owed || s.fee)}: sure?`, () => send({ do: "release", coach: s.id }, `${s.name} has left`), (s.owed || s.fee) > m.purse ? { disabled: true, title: "Your purse is too small" } : null)))),
          board.status === "done" && !m.over && m.staff.length >= board.kinds.length && h("div", { class: "actions" }, h("button", { type: "button", class: "btn soft", "data-at": "browse", onclick: () => { browse = !browse; draw(); } }, browse ? "Hide free coaches" : "See free coaches")),
          !m.over && note("A coach you can't pay gets angry: no help, a slightly weaker team, lower morale. If the next fee can't be paid either, the coach leaves.")),
        board.status === "done" && market(),
        (m.sponsor || !m.over) && section("Shirt sponsor", null, [m.sponsor && h("div", { class: "panel" }, h("p", null, h("b", null, m.sponsor.name), " is on your shirt this season."), h("p", { class: "muted" }, terms(m.sponsor))),
          m.offers.length > 0 && [m.sponsor && note("Your sponsor stayed from last season. Until your first match you can still change to one of these."), h("div", { class: "offers" }, m.offers.map((o) => h("div", { class: "panel offer" }, h("small", null, o.title), h("b", null, o.name), h("p", null, terms(o)), h("p", { class: "muted" }, o.about), sure("o" + o.key, "Take this offer", "For the season: sure?", () => send({ do: "sponsor", sponsor: o.key }, `${o.name} is your sponsor`))))), note("One sponsor for the whole season. It pays for every match after you sign.")]]),
        section("Targets", null, h("div", { class: "list" }, m.targets.map((t) => h("div", { class: "row" + (t.done ? " reached" : "") }, h("span", { class: "who" }, h("b", null, t.title), h("small", null, t.done ? "Reached" : t.need > 1 ? `${t.now.toLocaleString("en")} of ${t.need.toLocaleString("en")}` : "Not yet")), h("span", { class: t.done ? "up" : "muted" }, `${t.done ? "✓ " : ""}+${money(t.bonus)}`))))),
        !m.over && section("Ticket price", null, h("div", { class: "panel" }, h("div", { class: "slots tickets", role: "group", "aria-label": "Ticket price" }, m.tickets.map((p) => h("button", { type: "button", class: "slot" + (p === m.ticket ? " on" : ""), "aria-pressed": String(p === m.ticket), disabled: busy, "data-at": "t" + p, onclick: () => p !== m.ticket && send({ do: "ticket", price: p }, `A ticket costs ${p}`) }, h("b", null, p)))),
          h("p", { class: "muted", style: { "margin-top": "10px" } }, `Your ground has ${m.seats.now.toLocaleString("en")} seats. A higher price brings more for each fan, but fewer come. Winning fills the ground, and a playoff at home is nearly full.`))),
        !m.over && section("Stadium", null, h("div", { class: "panel" }, h("p", null, h("b", null, `${m.seats.now.toLocaleString("en")} seats`), m.seats.now >= m.seats.most ? ": as big as it can be." : ""),
          m.seats.now < m.seats.most && [h("p", { class: "muted" }, `${m.seats.more.toLocaleString("en")} more seats cost ${money(m.seats.price)}. They bring about ${money(Math.round(m.seats.brings / LAKH) * LAKH)} more a home match at your ticket price, and they stay for the next season.`),
            h("div", { class: "actions" }, over || board.status === "setup" ? sure("seats", "Build a stand", `${money(m.seats.price)}: sure?`, () => send({ do: "seats", seats: m.seats.now }, "Your stand is built"), m.seats.price > m.purse ? { disabled: true, title: "Your purse is too small" } : null) : h("span", { class: "muted" }, "You can build after the draft."))])),
        m.book.length > 0 && section("Money", null, h("div", { class: "list" }, (all ? m.book : m.book.slice(0, 8)).map((b) => h("div", { class: "row" }, h("span", { class: "who" }, h("b", null, BOOK[b.what]), h("small", null, [b.name, b.coaches > 1 ? plural(b.coaches, "coach", "coaches") : b.coach, b.crowd && `${b.crowd.toLocaleString("en")} fans at ${b.ticket}`, HQ.when(b.at)].filter(Boolean).join(" · "))), b.what === "season" ? h("span", { class: "muted" }, "Every club") : h("span", { class: b.amount < 0 ? "down" : "up" }, (b.amount > 0 ? "+" : "") + money(b.amount)), h("small", { class: "muted purse" }, money(b.purse))))),
          !all && m.book.length > 8 && h("div", { class: "actions" }, h("button", { type: "button", class: "btn soft", onclick: () => { all = true; draw(); } }, `All ${m.book.length}`)))];
    }
    /* What an owner can add to earn more, and the fans who buy it. */
    function earn() {
      const m = mine(), n = (v) => v.toLocaleString("en"), next = m.fans.steps.find((s) => !s.done);
      const line = (i) => { const far = i.need > m.fans.now, poor = i.price > m.purse, by = i.only_win ? `about ${money(i.high)} after a win` : i.low === i.high ? `${money(i.low)} ${i.home ? "a home match" : "a match"}` : i.home ? `about ${money(i.low)} a home match` : `about ${money(i.low)} a match, ${money(i.high)} after a win`;
        return h("div", { class: "row coach item" + (i.have ? " have" : "") }, h("span", { class: "who" }, h("b", null, i.title), h("small", null, i.about), h("small", { class: "brings" }, i.have ? `✓ Yours. Earned ${money(i.earned)} so far, now ${by}.` : `Brings ${by}${i.by_fans ? ` with your ${n(m.fans.now)} fans` : ""}.`), !i.have && far && h("small", null, `Opens at ${n(i.need)} fans.`)),
          !i.have && !m.over && sure("i" + i.key, i.price ? money(i.price) : "Free", i.price ? "Buy: sure?" : "Take it: sure?", () => send({ do: "buy", item: i.key }, `${i.title}: yours`), far || poor ? { disabled: true, title: far ? `You need ${n(i.need)} fans` : "Your purse is too small" } : null)); };
      const list = (kind) => h("div", { class: "list" }, m.shop.filter((i) => i.kind === kind).map(line)), total = m.shop.reduce((s, i) => s + i.earned, 0);
      return [section("Fans", null, h("div", { class: "tiles" }, h("div", { class: "tile" }, h("small", null, "Fans"), h("b", null, n(m.fans.now))), h("div", { class: "tile" }, h("small", null, "Purse"), h("b", { class: "word" }, money(m.purse))), h("div", { class: "tile" }, h("small", null, "Shop and stadium"), h("b", { class: "word" }, money(total)))),
          h("div", { class: "list" }, m.fans.steps.map((s) => h("div", { class: "row" + (s.done ? " reached" : "") }, h("span", { class: "who" }, h("b", null, `${n(s.need)} fans`), h("small", null, s.done ? "Reached" : s === next ? `${n(Math.max(0, s.need - m.fans.now))} to go` : "Later")), h("span", { class: s.done ? "up" : "muted" }, `${s.done ? "✓ " : ""}+${money(s.bonus)}`)))),
          note("Every team starts the season with 40,000 fans. Wins, winning runs and the playoffs bring more. Defeats cost some.")),
        section("Club shop", null, list("shop"), note("Pay once, earn after every match until the season ends. Fans buy half as much again after a win, and in the playoffs.")),
        section("Around the stadium", null, list("ground"), note("These stay with your club for the next season."))];
    }
    function physio() {
      const p = mine().physio, m = mine(), own = p.mine, words = (x) => `${x.fewer}% fewer injuries${x.shorter ? ", long ones a match shorter" : ""}`;
      const row = (x) => h("div", { class: "row coach" + (x.team && x.team !== m.team ? " gone" : "") }, h("span", { class: "who" }, h("b", null, x.name, " ", stars(x.stars)), h("small", null, x.team ? name(x.team) : `${money(x.price)} · ${money(x.fee)} a home match`), h("small", null, words(x))),
        !x.team && !m.over && sure("h" + x.name, "Hire", `${money(x.price)}: sure?`, () => send({ do: "physio", name: x.name }, `${x.name} is your physio`), x.price > m.purse ? { disabled: true, title: "Your purse is too small" } : null));
      const others = p.all.filter((x) => !own || x.name !== own.name), free = others.filter((x) => !x.team), gone = others.filter((x) => x.team);
      return [section("Your physio", null, own ? [h("div", { class: "list" }, h("div", { class: "row coach" }, h("span", { class: "kind-mark", "aria-hidden": "true" }, "FIT"), h("span", { class: "who" }, h("b", null, own.name, " ", stars(own.stars)), h("small", null, `${money(own.fee)} a home match`), h("small", null, words(own))), !m.over && sure("nophysio", "Let go", "Let go: sure?", () => send({ do: "nophysio" }, `${own.name} has left`)))), note("A physio you can't pay after a home match leaves at once.")]
          : h("div", { class: "panel" }, p.walked ? h("p", null, h("b", null, `${p.walked} has left. `), "The fee after your last home match couldn't be paid.") : h("p", null, h("b", null, "You have no physio. "), "Your players get hurt more often than they need to."))),
        section(own ? "Change your physio" : "Hire a physio", null, h("div", { class: "list" }, free.concat(every ? gone : []).map(row)), gone.length > 0 && h("div", { class: "actions" }, h("button", { type: "button", class: "btn soft", "data-at": "every", onclick: () => { every = !every; draw(); } }, every ? "Only who is free" : `Show ${gone.length} with other clubs`)), note("One physio for each club, first come, first served."))];
    }
    const clubs = () => section("Every club", null, grid([["Club", (r) => link(T("team/" + r.team), { class: "cell" }, crest(HQ.teams[r.team], "s"), h("span", null, h("span", { class: "name" }, name(r.team)), h("abbr", { class: "abbr", title: name(r.team), style: { "text-decoration": "none" } }, (HQ.teams[r.team] || {}).short || name(r.team))))],
      ["Purse", (r) => h("b", null, money(r.purse))], ["Head Coach", (r) => { const c = r.staff.find((s) => s.kind === "head"); return c ? `${c.name}${c.unhappy ? " 😡" : ""}` : DASH; }, "l"], ["Coaches", (r) => r.staff.length], ["Stars", (r) => r.staff.reduce((n, s) => n + s.stars, 0)], ["Value", (r) => h("b", null, money(r.value)), null, "Purse, coaches, fans, wins and a title"]],
      board.clubs.slice().sort((a, b) => b.value - a.value).map((r) => Object.assign({ $: mine() && r.team === mine().team ? "mine" : null }, r)), { class: "grid standings" }),
      note("Value is the purse, what the coaches cost, the fans at home matches, every win and the title."), board.played && h("div", { class: "actions" }, link(T("stats/coaches"), { class: "btn soft" }, "Coach stats"), report(0, "The richest clubs")));
    const story = () => { const steps = board.log.filter((e) => e.what !== "skip").slice(-8).reverse(); return steps.length > 0 && section("Last picks", null, h("div", { class: "list" }, steps.map((e) => { const c = board.coaches.find((x) => x.id === e.coach);
      if (e.what === "ai") return h("div", { class: "row" }, h("span", { class: "who" }, h("b", null, "🤖 The AI finished the draft"), h("small", null, `${plural(e.count, "coach", "coaches")} signed, by need and purse`)));
      return h("div", { class: "row" }, crest(HQ.teams[e.team], "s"), h("span", { class: "who" }, h("b", null, c ? c.name : name(e.team)), h("small", null, c ? `${name(e.team)} ${SAID[e.what]} · ${money(e.price)}` : SAID[e.what])), c && stars(c.stars)); }))); };

    const tabs = () => mine() && mine().shop && choice([["club", "Club"], ["earn", "Earn more"], mine().physio && ["physio", "Physio"]].filter(Boolean), view, (v) => { view = v; armed = null; draw(); }, "What to see");
    function draw() {
      const at = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.at : null, live = board.status === "live" || board.status === "paused";
      drawn = sum();
      box.replaceChildren(...[said && h("p", { class: "ribbon bad", role: "alert" }, said), stage(), live || board.status === "setup" ? [market(), club(), story(), clubs()] : board.status === "done" ? [tabs(), view === "earn" && mine() && mine().shop ? earn() : view === "physio" && mine() && mine().physio ? physio() : [club(), clubs()]] : [club(), market(), clubs(), story()], saver()].flat(3).filter(Boolean));
      if (at) { const again = box.querySelector(`[data-at="${at}"]`); if (again) again.focus({ preventScroll: true }); }
    }
    take(board); draw();
    /* The clock runs here; the server is asked every few seconds while the draft is on. */
    let asked = Date.now(), away = 0;
    const beat = setInterval(async () => {
      if (!box.isConnected) { if (++away > 5) clearInterval(beat); return; }
      away = 0;
      const clock = box.querySelector(".left");
      if (clock && board.status === "live") { clock.textContent = time(left()); clock.classList.toggle("soon", left() <= 15); }
      if (busy || document.hidden || Date.now() - asked < (board.status === "live" ? 3000 : board.status === "done" ? 6e4 : 1e4)) return;
      asked = Date.now();
      const read = ++reads; try { const fresh = await load(); if (busy || read !== reads || fresh.error) return; const was = board.turn && board.turn.team, pick = turnNo(); if (!board.bid !== !fresh.bid || fresh.bid && fresh.bid.n !== board.bid.n) own = {}; take(fresh); if (sum() !== drawn) { if (turnNo() !== pick || !board.turn || !mine() || board.turn.team !== mine().team) armed = null; draw(); if (mine() && board.turn && board.turn.team === mine().team && was !== mine().team) { buzz(); HQ.toast("It's your turn"); } } } catch (e) { /* the next look tries again */ }
    }, 1000);
    return box;
  }

  pages.coaches = async (route, ov) => {
    if (HQ.initData && !HQ.mine) return h("div", { class: "sk tall" });
    const own = (HQ.mine || []).filter((m) => m.t === ov.tournament.id && m.coaches), id = +route.args[0] || (own[0] || {}).id, mine = own.find((m) => m.id === id), tid = ov.tournament.id;
    let board;
    if (mine) board = await HQ.private(`/api/me/coaches/${tid}/${id}`);
    else {
      const answer = await fetch(`/api/t/${tid}/coaches`);
      if (answer.status === 404) return empty("No coaches here", "Clubs have no purse and no coaches in this tournament.", link(T("table"), { class: "btn" }, "See the table"));
      board = await answer.json();
      if (!answer.ok) throw new Error(board.message || "The draft couldn't be loaded. Try again shortly.");
    }
    return [own.length > 1 && h("div", { class: "strip" }, own.map((m) => link(T("coaches/" + m.id), { class: "chip" + (m.id === id ? " on" : "") }, m.name))),
      mine ? HQ.club.coat(HQ.teams[id], "Club and coaches") : h("div", { class: "block-head" }, h("h1", null, "Clubs and coaches")), screen(board, mine ? HQ.teams[id] : null, ov)];
  };
  /* On My club: only what there is to do. */
  function reminder(own) {
    if (!own || !own.coaches) return null;
    const { state, words } = own.coaches, todo = ["pick", "unpaid", "hire", "setup", "sponsor"].includes(state);
    if (state === "ok" || state === "over") return null;
    return h("div", { class: "panel switch team-set " + (todo ? "none" : "ready") }, h("div", null, h("b", null, { setup: "The coach draft is coming", pick: "Your turn in the coach draft", draft: "The coach draft", unpaid: "A coach is angry", hire: "You have no Head Coach", sponsor: "Choose your shirt sponsor" }[state]), h("p", null, words)),
      link(T("coaches/" + own.id), { class: "btn" + (todo ? "" : " soft") }, "Open"));
  }
  HQ.coaches = { show, reminder, money, screen, face, stars };
})();
