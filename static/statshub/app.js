/* Stats HQ: addresses, frame, Telegram and start-up. */
(function () {
  "use strict";
  const { h, icon, get, link, T, crest, avatar, empty, plural, store, pages } = HQ;
  const main = document.getElementById("main"), top = document.getElementById("top"), tabs = document.getElementById("tabs"), sheet = document.getElementById("sheet");
  const TABS = [["", "Home", "home"], ["table", "Table", "table"], ["matches", "Matches", "matches"], ["stats", "Stats", "stats"], ["media", "Media", "media"]];
  /* Inside a league the bar at the bottom is about all of its seasons, or the one picked. */
  const LEAGUE_TABS = [["", "Overview", "home"], ["stats", "Stats", "stats"], ["players", "Players", "person"], ["teams", "Teams", "table"], ["seasons", "Seasons", "matches"]];
  const CLUB = ["club", "My club", "shield"];
  const OWNER = { m: "matches", p: "stats", team: "table", guide: "", xi: "club", ground: "club", coaches: "club", pitches: "club", captain: "club", shirts: "club", coachstats: "stats", rivals: "matches" };
  const hash = location.hash, launch = new URLSearchParams(hash.slice(1));
  HQ.initData = launch.get("tgWebAppData") || "";
  let home = null, depth = 0, turn = 0, timer = 0, touched = false, redraw = 0, early = 0, gone = false;

  /* ── Addresses ─────────────────────────────────────────────────── */
  function read(path) {
    const parts = String(path || "").split("/").filter(Boolean);
    if (parts[0] === "news" && parts[1]) return { name: "article", args: parts.slice(1), path };
    if (parts[0] === "l" && /^([sl]\d+|challenge|letsplay)$/.test(parts[1] || "")) return { name: "league", scope: parts[1], season: parts[2] || "all", args: parts.slice(3).map(decodeURIComponent), path };
    if (parts[0] !== "t" || !/^\d+$/.test(parts[1] || "")) return { name: "", args: [], path: "" };
    const name = parts[2] || "home";
    return { name: Object.hasOwn(pages, name) ? name : "home", tid: +parts[1], args: parts.slice(3), path };
  }
  /* t12-p-r55 in a Telegram link is /t/12/p/r55 here. */
  const fromToken = (token) => { const m = /^t(\d+)(?:-([A-Za-z0-9_-]+))?$/.exec(token || ""); if (m) return `/t/${m[1]}${m[2] ? "/" + m[2].replace(/-/g, "/") : ""}`; const n = /^news-(\d+)$/.exec(token || ""), l = /^l-([a-z0-9A-Z-]+)$/.exec(token || ""); return n ? "/news/" + n[1] : l ? "/l/" + l[1].replace(/-/g, "/") : null; };
  /* Telegram passes on 64 characters at most; a longer question keeps its web address. */
  const toToken = (path) => path.replace(/^\/t\//, "t").replace(/^\//, "").replace(/\//g, "-");
  const query = new URLSearchParams(location.search);
  const first = () => query.get("p") || fromToken(launch.get("tgWebAppStartParam") || query.get("tgWebAppStartParam") || query.get("start"));

  HQ.go = (path, given) => {
    given = given || {};
    if (path === HQ.route.path) return scrollTo({ top: 0, behavior: "smooth" });
    history.replaceState(Object.assign({}, history.state, { y: scrollY }), "");
    if (given.replace) history.replaceState({ depth }, "", "?p=" + encodeURI(path) + hash);
    else history.pushState({ depth: ++depth }, "", "?p=" + encodeURI(path) + hash);
    render(path, given.same ? "stay" : 0);
  };
  addEventListener("popstate", (e) => { depth = (e.state && e.state.depth) || 0; close(true); render(new URLSearchParams(location.search).get("p"), (e.state && e.state.y) || 0); });
  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[data-go]");
    if (!a || e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault(); close(); HQ.go(a.dataset.go, { same: a.hasAttribute("data-same") });
  });
  history.scrollRestoration = "manual";

  /* ── Drawing a screen ──────────────────────────────────────────── */
  const waiting = () => h("div", { "aria-label": "Loading", role: "status" }, h("div", { class: "sk tall" }), h("div", { class: "sk" }), h("div", { class: "sk" }));
  /* quiet: true asks for everything again; "soft" draws what has already arrived. */
  async function render(path, y, quiet) {
    const mark = ++turn, route = read(path || "");
    if (!quiet) { HQ.used.clear(); touched = false; }
    HQ.charts.hideTip();
    let slow = 0;
    try {
      if (!home) { slow = setTimeout(() => main.replaceChildren(waiting()), 80); home = await get("/api/home"); }
      /* The league screens follow the website: a league added while the app is open must open too. */
      else if (!route.name || route.name === "league") { if (!slow && !quiet && y !== "stay") slow = setTimeout(() => mark === turn && main.replaceChildren(waiting()), 160); home = await get("/api/home", quiet === true).catch(() => home); }
      /* Someone may have moved on while that was loading; what follows is shared by every screen. */
      if (mark !== turn) return clearTimeout(slow);
      if (!route.name && home.leagues.some((l) => l.series)) route.name = "hub", route.path = "/";
      if (!route.name) {
        const known = home.tournaments.find((t) => String(t.id) === store.get("t")) || home.tournaments[0];
        if (!known) { clearTimeout(slow); HQ.route = { name: "none", args: [], path: "/" }; frame(null); return main.replaceChildren(await pages.none()); }
        clearTimeout(slow);
        return render("/t/" + known.id, y);
      }
      if (route.name === "article") route.tid = HQ.tid || (home.tournaments[0] || {}).id;
      HQ.home = home; HQ.tid = route.tid; HQ.route = route;
      if (!slow && !quiet && y !== "stay") slow = setTimeout(() => mark === turn && main.replaceChildren(waiting()), 160);
      const ov = route.tid ? await get("/api/t/" + route.tid, quiet === true) : null;
      if (mark !== turn) return clearTimeout(slow);
      if (ov) { HQ.teams = Object.fromEntries(ov.teams.map((t) => [t.id, t])); if (route.name !== "article") store.set("t", route.tid); }
      frame(ov);
      HQ.refresh = quiet === true;
      const body = await pages[route.name](route, ov);
      HQ.refresh = false;
      clearTimeout(slow);
      if (mark !== turn) return;
      if (quiet === "soft" && touched) return schedule();
      const page = h("div", { class: "page" }, body), keep = scrollY;
      if (home.art_credit && page.querySelector(".avatar img")) page.append(h("p", { class: "note" }, home.art_credit));
      main.replaceChildren(page);
      const title = main.querySelector("h1");
      document.title = [title && title.textContent, ov && ov.tournament.name, "Stats HQ"].filter(Boolean).join(" · ");
      if (quiet) scrollTo(0, keep); else if (y === "stay") scrollTo(0, Math.min(keep, 0 + keep)); else scrollTo(0, y || 0);
      if (!quiet && y !== "stay" && depth) main.focus({ preventScroll: true });
    } catch (error) {
      clearTimeout(slow); HQ.refresh = false;
      if (mark !== turn || (quiet && error.status !== 404)) return;
      if (!error.message) throw error;
      if (!error.status && !/connection/.test(error.message)) console.error(error);
      frame(null);
      const missing = error.status === 404;
      main.replaceChildren(empty(missing ? "Page not found" : "Something went wrong", missing ? "This tournament, player or match isn't available any more." : error.status || /connection/.test(error.message) ? error.message : "This page couldn't be drawn. Try again.",
        h("div", { class: "actions", style: { "justify-content": "center" } }, missing ? h("a", { class: "btn", href: "/", onclick: (e) => { e.preventDefault(); store.set("t", ""); HQ.go("/"); } }, "Go to the start") : h("button", { type: "button", class: "btn", onclick: () => { turn++; render(path, y); } }, "Try again"))));
    }
    back();
    schedule();
    /* The next thing most people open, fetched while they read this one. */
    if (HQ.tid && early !== HQ.tid) { early = HQ.tid; (window.requestIdleCallback || setTimeout)(() => HQ.ahead(T("stats"))); }
  }
  /* Newer figures arrived for something on screen. Nothing jumps if it is in use. */
  HQ.changed = (path, data) => {
    if (data && path === "/api/home") home = data;
    if (!HQ.used.has(path)) return;
    clearTimeout(redraw);
    gone = gone || !data; /* a page taken away wins over other news arriving with it */
    redraw = setTimeout(() => { const away = gone; gone = false; if (away) render(HQ.route.path, 0); else if (!touched && !sheet.firstChild) render(HQ.route.path, 0, "soft"); }, 60);
  };
  for (const kind of ["click", "input"]) main.addEventListener(kind, (e) => { if (!e.target.closest("a[data-go]")) touched = true; });

  function frame(ov) {
    const r = HQ.route, t = ov && ov.tournament, league = r.name === "league" && home && home.leagues.find((l) => l.key === r.scope), hub = home && home.leagues.some((l) => l.series), many = home && (home.tournaments.length > 1 || hub);
    const name = t ? t.name : league ? league.label : "Stats HQ";
    top.replaceChildren(h("div", { class: "top-in" },
      hub && r.name !== "hub" && link("/", { class: "tool first", "aria-label": "All leagues" }, icon("grid")),
      h("button", { type: "button", class: "pick", onclick: picker, disabled: !home || !home.tournaments.length, "aria-label": t || league ? `${name}. Change league or tournament` : "Stats HQ" }, h("b", null, name), many ? icon("down") : null),
      h("button", { type: "button", class: "tool", "aria-label": "Search", onclick: search }, icon("search")),
      HQ.tid && link(T("guide"), { class: "tool", "aria-label": "Help" }, icon("help"))));
    if (league) {
      const at = r.args[0] === "player" ? "players" : r.args[0] === "captains" || r.args[0] === "versus" ? "teams" : ["explore", "records", "grounds", "ground", "download"].includes(r.args[0]) ? "stats" : r.args[0] === "matches" || r.args[0] === "trades" ? "seasons" : r.args[0] || "", list = LEAGUE_TABS.filter(([k]) => league.series || k !== "teams");
      tabs.replaceChildren(...list.map(([key, text, ic]) => link(`/l/${r.scope}/${r.season}${key ? "/" + key : ""}`, { class: "tab" + (key === at ? " on" : ""), "aria-current": key === at ? "page" : null }, icon(ic), text)));
      tabs.style.gridTemplateColumns = `repeat(${list.length},1fr)`; tabs.hidden = false;
      return;
    }
    row();
  }
  function row() {
    /* Someone who runs a team here has their club beside the start page. */
    const r = HQ.route, now = r.name === "home" ? "" : r.name in OWNER ? OWNER[r.name] : r.name, own = (HQ.mine || []).some((m) => m.t === HQ.tid), list = own ? [TABS[0], CLUB, ...TABS.slice(1)] : TABS;
    tabs.style.gridTemplateColumns = own ? `repeat(${list.length},1fr)` : "";
    tabs.replaceChildren(...(HQ.tid ? list.map(([key, text, ic]) => link(T(key), { class: "tab" + (key === now && r.name !== "guide" ? " on" : ""), "aria-current": key === now && r.name !== "guide" ? "page" : null }, icon(ic), text)) : []));
    tabs.hidden = !HQ.tid;
  }

  /* ── Live scores ───────────────────────────────────────────────── */
  function schedule() {
    clearTimeout(timer);
    const on = main.querySelector(".live-slot .live-board"), r = HQ.route, open = r.name === "m" && main.querySelector(".live-slot");
    if (on || open) timer = setTimeout(tick, on ? 8000 : 25000);
    else if (r.name === "hub" && home && home.tournaments.some((t) => t.status === "active")) timer = setTimeout(tick, main.querySelector(".live") ? 30000 : 60000);
    else if (["home", "table", "matches"].includes(r.name) && home && home.tournaments.some((t) => t.id === HQ.tid && t.status === "active")) timer = setTimeout(tick, 60000);
  }
  async function tick() {
    if (document.hidden) return schedule();
    const slot = main.querySelector(".live-slot"), at = HQ.route.path;
    try {
      const data = await get("/api/live", true);
      if (at !== HQ.route.path) return;
      const mine = data.matches.filter((m) => m.tournament_id === HQ.tid), held = HQ.cached("/api/home"), id = slot && slot.dataset.m;
      if (held) held.live = data;
      const m = id ? mine.find((x) => String(x.fixture) === id) : mine.find((x) => x.fixture), shown = slot && slot.querySelector(".live-board");
      if (slot && m && shown) {
        const old = [...shown.querySelectorAll(".plates")].map((p) => p.textContent), board = HQ.liveBoard(m);
        board.querySelectorAll(".plates").forEach((p, i) => { if (p.textContent !== old[i]) p.classList.add("flip"); });
        slot.replaceChildren(board);
        const cards = main.querySelector(".live-cards"); if (cards) cards.replaceChildren(HQ.liveCards(m));
      } else if (!sheet.firstChild) return render(at, 0, true);
    } catch (e) { /* the next tick tries again */ }
    schedule();
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden && timer) { clearTimeout(timer); tick(); } });

  /* ── Sheets ────────────────────────────────────────────────────── */
  let before = null;
  function open(title, ...kids) {
    before = document.activeElement;
    const box = h("div", { class: "sheet", role: "dialog", "aria-modal": "true", "aria-label": title }, h("div", { class: "sheet-head" }, h("h2", null, title), h("button", { type: "button", class: "tool", "aria-label": "Close", onclick: () => close() }, icon("close"))), ...kids);
    sheet.replaceChildren(h("div", { class: "veil", onclick: (e) => { if (e.target.classList.contains("veil")) close(); } }, box));
    document.body.style.overflow = "hidden";
    (box.querySelector("input") || box.querySelector("button")).focus();
    back();
  }
  function close(silent) {
    if (!sheet.firstChild) return;
    sheet.replaceChildren(); document.body.style.overflow = "";
    if (!silent && before && before.isConnected) before.focus({ preventScroll: true });
    back();
  }
  addEventListener("keydown", (e) => {
    if (e.key === "Escape") return close();
    if (e.key === "/" && !/INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) { e.preventDefault(); search(); }
    if (e.key === "Tab" && sheet.firstChild) { const all = [...sheet.querySelectorAll("a,button,input,select")], end = e.shiftKey ? all[0] : all.at(-1); if (document.activeElement === end) { e.preventDefault(); (e.shiftKey ? all.at(-1) : all[0]).focus(); } }
  });
  function picker() {
    const group = (title, rows) => rows.length > 0 && [h("p", { class: "day" }, title), h("div", { class: "list" }, rows.map((t) => link("/t/" + t.id, { class: "row", "aria-current": t.id === HQ.tid ? "page" : null }, h("span", { class: "who" }, h("b", null, t.name), h("small", null, t.champion ? `Won by ${t.champion.name}` : [t.kind_label, t.total ? `${t.played} of ${t.total} played` : null].filter(Boolean).join(", "))), t.live && h("em", { class: "live" }, "Live"), t.id === HQ.tid && icon("check"))))];
    const season = (l, x) => link(x.t && x.t !== HQ.tid && HQ.tid ? "/t/" + x.t : `/l/${l.key}/${x.ref}`, { class: "chip" + (x.live ? " on-now" : "") }, x.no ? "S" + x.no : x.name);
    const leagues = (q) => { const rows = home.leagues.filter((l) => l.series && (l.label + " " + l.seasons.map((x) => x.name).join(" ")).toLowerCase().includes(q)); return rows.length > 0 && [h("p", { class: "day" }, "Leagues"), h("div", { class: "list" }, rows.map((l) => h("div", { class: "row league-row" }, link("/l/" + l.key, { class: "who" }, h("b", null, l.label), h("small", null, `All-time stats, ${plural(l.seasons.length, "season")}`)), h("span", { class: "chips" }, l.seasons.slice(0, 6).map((x) => season(l, x))))))]; };
    const all = home.tournaments, list = h("div"), draw = (text) => { const q = text.trim().toLowerCase(), rows = all.filter((t) => t.name.toLowerCase().includes(q)); list.replaceChildren(...[leagues(q), group("On now", rows.filter((t) => t.status !== "completed")), group("Finished", rows.filter((t) => t.status === "completed"))].flat().filter(Boolean)); if (!list.firstChild) list.append(empty("No tournament by that name")); };
    draw("");
    open(home.leagues.some((l) => l.series) ? "Leagues and tournaments" : "Tournaments", all.length > 8 && h("div", { class: "search" }, h("input", { type: "search", placeholder: "Find a tournament", "aria-label": "Find a league or tournament", oninput: (e) => draw(e.target.value) })), list);
  }
  function search() {
    const out = h("div", { "aria-live": "polite" }, h("p", { class: "note" }, "Players, teams and tournaments, past and present.")); let wait = 0, last = "";
    const run = async (text) => {
      last = text;
      if (text.length < 2) return out.replaceChildren(h("p", { class: "note" }, "Type at least two letters."));
      try {
        const r = await get("/api/search?q=" + encodeURIComponent(text));
        if (last !== text) return;
        const block = (title, rows, draw) => rows.length > 0 && [h("p", { class: "day" }, title), h("div", { class: "list" }, rows.map(draw))];
        const parts = [block("Players", r.players, (p) => link(`/t/${p.t}/p/${p.key}`, { class: "row" }, avatar(p), h("span", { class: "who" }, h("b", null, p.name), h("small", null, `${p.team}, ${p.tournament}`)), h("span", { class: "muted" }, [p.r ? plural(p.r, "run") : null, p.w ? `${p.w} wkts` : null].filter(Boolean).join(", ")))),
          block("Teams", r.teams, (t) => link(`/t/${t.t}/team/${t.id}`, { class: "row" }, crest(t), h("span", { class: "who" }, h("b", null, t.name), h("small", null, t.tournament)))),
          block("Tournaments", r.tournaments, (t) => link("/t/" + t.id, { class: "row" }, h("b", null, t.name)))].flat().filter(Boolean);
        out.replaceChildren(...(parts.length ? parts : [empty("Nothing found", `No player, team or tournament matches “${text}”.`)]));
      } catch (e) { if (last === text) out.replaceChildren(h("p", { class: "note" }, e.message)); }
    };
    open("Search", h("div", { class: "search" }, h("input", { type: "search", placeholder: "Name of a player or team", "aria-label": "Search", autocomplete: "off", oninput: (e) => { clearTimeout(wait); const v = e.target.value.trim(); wait = setTimeout(() => run(v), 220); } })), out);
  }
  HQ.view = (url, title, path) => open(title.length > 60 ? "Picture" : title, h("div", { class: "view" }, HQ.picture(url, title)), h("div", { class: "actions" }, h("a", { class: "btn soft", href: url, target: "_blank", rel: "noopener" }, "Open full size"), path && h("button", { type: "button", class: "btn soft", onclick: () => sendPicture(url, title, path) }, icon("share"), "Share picture")));
  /* The picture itself where the phone allows it, its link where it doesn't. */
  async function sendPicture(url, title, path) {
    try {
      const file = new File([await (await fetch(url)).blob()], "stats.jpg", { type: "image/jpeg" });
      if (navigator.canShare && navigator.canShare({ files: [file] })) return await navigator.share({ files: [file], text: title });
    } catch (e) { if (e.name === "AbortError") return; }
    HQ.share(path, title);
  }

  /* ── Sharing ───────────────────────────────────────────────────── */
  HQ.share = async (path, text) => {
    const bot = (home || {}).bot, url = bot && bot.name && /^[A-Za-z0-9_-]{1,64}$/.test(toToken(path)) ? `https://t.me/${bot.name}?${bot.app ? "startapp" : "start"}=${toToken(path)}` : `${location.origin}/?p=${path}`;
    const tg = HQ.tg;
    if (tg && tg.openTelegramLink) return tg.openTelegramLink(`https://t.me/share/url?url=${encodeURIComponent(url)}&text=${encodeURIComponent(text)}`);
    try { if (navigator.share) return await navigator.share({ url, text }); await navigator.clipboard.writeText(url); toast("Link copied"); } catch (e) { if (e.name !== "AbortError") toast("The link couldn't be copied"); }
  };
  HQ.copy = async (text, said) => {
    try { await navigator.clipboard.writeText(text); return toast(said); } catch (e) { /* older phones: copy from a hidden field */ }
    const field = h("textarea", { class: "sr", readonly: true }, text);
    document.body.append(field); field.select();
    const done = document.execCommand && document.execCommand("copy"); field.remove();
    toast(done ? said : text);
  };
  HQ.toast = (text) => toast(text);
  /* This app writes what an owner decides: news about the team, its Playing XI and captain, its pitches, and its coaches and money. */
  HQ.choose = async (value) => (await HQ.private("/api/me/news?to=" + value, {})).news;
  /* Only for the person who asks, so never kept. With a body it is saved. */
  HQ.private = (path, body) => mine(path, body && JSON.stringify(body), "application/json");
  HQ.upload = (path, file) => mine(path, file, "application/octet-stream");
  const mine = async (path, body, kind) => {
    const headers = { Authorization: "tma " + HQ.initData }; if (body) headers["Content-Type"] = kind;
    let answer;
    try { answer = await fetch(path, body ? { method: "POST", headers, body } : { headers }); }
    catch (e) { throw new Error("No connection. Check your internet and try again."); }
    const data = await answer.json().catch(() => ({}));
    if (!answer.ok) throw Object.assign(new Error(data.message || "That didn't work. Try again shortly."), { status: answer.status });
    return data;
  };
  let starting = null;
  HQ.starting = (on) => {
    if (starting) { starting.remove(); starting = null; }
    if (on) document.body.append(starting = h("div", { class: "tip starting", role: "status", style: { left: "50%", top: "auto", bottom: "90px", transform: "translateX(-50%)" } }, "Stats HQ is starting. This screen opens by itself in a moment."));
  };
  function toast(text) { const box = h("div", { class: "tip", role: "status", style: { left: "50%", top: "auto", bottom: "90px", transform: "translateX(-50%)" } }, text); document.body.append(box); setTimeout(() => box.remove(), 2200); }

  /* ── Colours and Telegram ──────────────────────────────────────── */
  function paint() {
    const kept = store.get("theme"), tg = HQ.tg, scheme = kept !== "auto" ? kept || "dark" : tg ? tg.colorScheme : hashScheme() || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
    document.documentElement.dataset.theme = scheme === "light" ? "light" : "dark";
    document.querySelector('meta[name="theme-color"]').content = "#020320";
    if (tg && tg.isVersionAtLeast && tg.isVersionAtLeast("6.1")) { try { tg.setHeaderColor(tg.isVersionAtLeast("6.9") ? "#0068de" : "secondary_bg_color"); tg.setBackgroundColor(scheme === "light" ? "#dcebfa" : "#020320"); } catch (e) { /* older app */ } }
  }
  /* Telegram puts its colours in the address, so the first paint is right. */
  function hashScheme() { try { const c = JSON.parse(launch.get("tgWebAppThemeParams") || "null"); return c && c.bg_color ? (HQ.inkOn(c.bg_color) === "#fff" ? "dark" : "light") : null; } catch (e) { return null; } }
  HQ.setTheme = (key) => { store.set("theme", key); paint(); };
  matchMedia("(prefers-color-scheme: light)").addEventListener("change", paint);
  function back() {
    const b = HQ.tg && HQ.tg.BackButton;
    if (!b || !HQ.tg.isVersionAtLeast("6.1")) return;
    const r = HQ.route; if (sheet.firstChild || depth > 0 || (r.name && !["home", "none", "hub"].includes(r.name))) b.show(); else b.hide();
  }
  function telegram() {
    const script = h("script", { src: "https://telegram.org/js/telegram-web-app.js", async: true });
    script.addEventListener("load", () => {
      const tg = window.Telegram && window.Telegram.WebApp;
      if (!tg || !tg.platform || tg.platform === "unknown") return;
      HQ.tg = tg; tg.ready(); tg.expand();
      HQ.initData = tg.initData || HQ.initData;
      tg.onEvent("themeChanged", paint);
      tg.BackButton.onClick(() => { if (sheet.firstChild) close(); else if (depth > 0) history.back(); else HQ.go(HQ.tid && HQ.route.name !== "home" ? T() : "/", { replace: true }); });
      paint(); back();
    });
    document.head.append(script);
  }

  /* ── Start ─────────────────────────────────────────────────────── */
  paint();
  history.replaceState({ depth: 0 }, "", (first() ? "?p=" + encodeURI(first()) : location.pathname) + hash);
  render(first());
  if (HQ.initData) get("/api/me").then((me) => { HQ.mine = me.teams; HQ.news = me.news; if (["club", "xi", "captain", "shirts", "ground", "coaches", "pitches"].includes(HQ.route.name) || (me.teams.length && ["home", "table"].includes(HQ.route.name) && scrollY < 40)) render(HQ.route.path, 0, true); else if (HQ.route.name !== "league") row(); }).catch(() => { const waited = !HQ.mine; HQ.mine = HQ.mine || []; if (waited && ["pitches", "coaches"].includes(HQ.route.name)) render(HQ.route.path, 0, true); /* anyone can see these */ });
  if (launch.has("tgWebAppData") || launch.has("tgWebAppVersion")) telegram();
})();
