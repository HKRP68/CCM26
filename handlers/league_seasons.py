"""/seasons — a competition's seasons, champions and players, for everyone.

* ``/seasons`` — the one competition's card (or a picker when there are
  several): every season newest first — where the running one stands, and
  each finished one's champion, runner-up and caps.
* ``/seasons <competition>`` — that competition.
* ``/seasons <player>`` · ``/seasons <competition> | <player>`` — one player
  season by season, with the total.

Buttons switch between the competition, one season (champion, awards, its top
five batters and bowlers) and the all-time boards (runs, wickets, sixes,
highest score, best figures, average, titles). They belong to whoever asked,
the ``/tournamentstats`` way: the opener's id rides in the callback data.

Every card is a Bot API 10.1 rich message beside its HTML twin, through
``services.rich_message`` — the same pairing ``handlers/tournament.py`` uses,
whose stat formatters this reuses so a player's numbers read the same here as
in ``/statstour``. The data is ``services/league_season_service.py``'s.
"""

import asyncio
import html
import io
import logging
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from database import get_session
from handlers import player_stat_splits as split_cards
from services import league_season_service as LS
from services import player_stat_splits as splits
from services import rich_message as R
from services import league_history as history, statstour_advanced as advanced
from handlers import season_history as HC

logger = logging.getLogger(__name__)

CB = "ls_"
NO_SERIES = ("🏟 No competitions yet — an admin sets them up on the website "
             "(Tournament Panel → League Seasons).")
CATEGORY_LABELS = dict(LS.ALL_TIME_CATEGORIES)


def _e(value):
    return html.escape(str(value if value is not None else ""))


def _award_text(h, key):
    a = h.get(key) or {}
    who = a.get("player") or a.get("team")
    if not who:
        return None
    value = a.get("value") if a.get("player") else None
    return f"{who}" + (f" {value}" if value else "")


def _season_summary(row):
    """``"🏆 Mumbai · 🥈 Chennai · 🟠 Kohli 612 runs · 🟣 Bumrah 24 wkts"`` or
    the stage of a running season."""
    st, h = row["stage"], row["honours"]
    if st["done"] and (h.get("champion") or {}).get("team"):
        bits = [f"🏆 {h['champion']['team']}"]
        for key, icon in (("runner_up", "🥈"), ("orange_cap", "🟠"),
                          ("purple_cap", "🟣")):
            text = _award_text(h, key)
            if text:
                bits.append(f"{icon} {text}")
        return " · ".join(bits)
    label = f"{st['emoji']} {st['label']}"
    if st.get("detail"):
        label += f" ({st['detail']})"
    if row["season"].squad_mode in (LS.MODE_MEGA, LS.MODE_MINI) and not st["done"]:
        label = f"{row['mode']} · {label}"
    return label


# ── Keyboards ────────────────────────────────────────────────────────

def _btn(label, view, series_id, arg, opener):
    return InlineKeyboardButton(label, callback_data=f"{CB}{view}_{series_id}_{arg}_{opener}")


def _close_markup(rows, opener):
    return InlineKeyboardMarkup(list(rows) + [[_btn("✖ Close", "c", 0, 0, opener)]])


def _overview_keyboard(series, rows, opener, page=0):
    buttons = [[_btn("📄 Records file", "d", series.id, "latest", opener)],
               [_btn("📊 All-time", "a", series.id, "runs", opener),
                _btn("👑 Records", "r", series.id, "0-runs", opener)],
               [_btn("Hall of Fame", "l", series.id, 0, opener),
                _btn("Awards", "w", series.id, 0, opener)],
               [_btn("Best XI", "x", series.id, 0, opener),
                _btn("Fielding", "f", series.id, "0-hands", opener)],
               [_btn("Captains", "k", series.id, 0, opener),
                _btn("Owners", "u", series.id, 0, opener)]]
    if len(rows) >= 2:
        buttons.append([_btn("Compare latest seasons", "m", series.id,
                             f"{rows[1]['season'].season_no}-{rows[0]['season'].season_no}", opener)])
    visible = rows[page*8:page*8+8]
    for i in range(0,len(visible),4):
        buttons.append([_btn(f"S{row['season'].season_no}", "s", series.id, row["season"].id, opener)
                        for row in visible[i:i+4]])
    nav=[]
    if page:
        nav.append(_btn("‹ Newer", "o", series.id, page-1, opener))
    if (page+1)*8 < len(rows):
        nav.append(_btn("Older ›", "o", series.id, page+1, opener))
    if nav:
        buttons.append(nav)
    return _close_markup(buttons, opener)


def _back_keyboard(series, opener, extra=None):
    row = [_btn("◀ Seasons", "o", series.id, 0, opener),
           _btn("📊 All-time", "a", series.id, "runs", opener)]
    rows = [row]
    if extra:
        rows.insert(0, extra)
    return _close_markup(rows, opener)


def _alltime_keyboard(series, active, opener):
    rows, line = [], []
    for key, label in LS.ALL_TIME_CATEGORIES:
        mark = "● " if key == active else ""
        line.append(_btn(f"{mark}{label}", "a", series.id, key, opener))
        if len(line) == 2:
            rows.append(line)
            line = []
    if line:
        rows.append(line)
    rows.append([_btn("◀ Seasons", "o", series.id, 0, opener),
                 _btn("👑 Records", "r", series.id, "0-runs", opener)])
    return _close_markup(rows, opener)


def _records_keyboard(series, season, category, opener):
    from services import league_records as records
    sid = season.id if season else 0
    buttons = [_btn(("● " if key == category else "") + label, "r", series.id,
                    f"{sid}-{key}", opener) for key, label, *_ in records.CATEGORIES]
    rows = [buttons[i:i+2] for i in range(0,len(buttons),2)]
    rows.append([_btn("📄 Records file", "d", series.id, sid, opener)])
    rows.append([_btn("👑 Holder GIF", "h", series.id, f"{sid}-{category}", opener)])
    rows.append([_btn("◀ Seasons", "o", series.id, 0, opener),
                 _btn("All-time records", "r", series.id, f"0-{category}", opener)])
    return _close_markup(rows, opener)


def record_card(series, season, board, cfg):
    scope = LS.season_title(season) if season else "All-time"
    head = f"👑 {series.name} · {scope} · {board['label']}"
    items = []
    for row in board['entries'][:15]:
        source = row['source']
        evidence = (f" · S{source['season_no']} · Match #{source['match_id'] or source['fixture_id']}"
                    if source else " · season aggregate")
        items.append(f"{row['rank']}. {row['name']} — {row['display']} {board['unit']}{evidence}")
    note = (f"Rate qualification: {cfg.min_bat_balls} batting balls / {cfg.min_bowl_balls} bowling balls. "
            "Joint ranks are retained. Minimums can be edited in the website's season records centre.") if cfg else "No seasons yet."
    text = f"<b>{_e(head)}</b>\n" + ("\n".join(_e(x) for x in items) if items else "No qualifying performances yet.")
    text += f"\n\n<i>{_e(note)}</i>"
    blocks = [R.heading(head,size=2), R.list_block(items) if items else R.paragraph("No qualifying performances yet."),R.footer(note)]
    return blocks,text


def _picker_keyboard(series_list, opener, records=False):
    return _close_markup([[_btn(f"🏆 {s.name}", "d" if records else "o", s.id, "latest" if records else 0, opener)]
                          for s in series_list[:20]], opener)


# ── Cards: (blocks, html) ────────────────────────────────────────────

def overview_card(session, series, page=0):
    rows = LS.overview(session, series)
    page = max(0, min(page, (len(rows)-1)//8)) if rows else 0
    titles = LS.titles(session, series)
    head = f"🏆 {series.name} · History & Legacy"
    subtitle = f"{len(rows)} seasons · every season"
    html_lines = [f"<b>{_e(head)}</b>", _e(subtitle)]
    blocks = [R.paragraph(R.bold(head)), R.paragraph(subtitle)]
    table_rows = []
    awards = []
    for row in rows[page*8:page*8+8]:
        label = f"S{row['season'].season_no}"
        champion = (row["honours"].get("champion") or {}).get("team")
        value = champion if champion and row["stage"]["done"] else row["stage"]["label"]
        table_rows.append((label, value))
        summary = _season_summary(row)
        awards.append((label, summary))
    if table_rows:
        block,body=HC.table(("Season","Champion / status"),table_rows)
        blocks.append(block);html_lines.append(body)
        entry=HC.detail("Season honours",("Season","Recorded honours"),awards)
        if entry:
            blocks.append(entry[0]);html_lines.append(entry[1])
    else:
        html_lines.append("<i>No seasons yet.</i>")
        blocks.append(R.paragraph(R.italic("No seasons yet.")))
    entry=HC.detail("Championship leaderboard",("Franchise","Titles"),
                    [(t,n) for t,n,_ in titles])
    if entry:
        blocks.append(entry[0]);html_lines.append(entry[1])
    note="Select a season. /seasons <team> | Legacy for franchise history."
    blocks.append(R.footer(note));html_lines.append(f"<i>{_e(note)}</i>")
    return blocks, "\n".join(html_lines), rows


def _top_rows(stats, kind):
    from handlers.tournament import _econ, _figure, _sr
    out = []
    for i, s in enumerate(stats, start=1):
        if kind == "bat":
            out.append((i, s.name, s.team_name, s.bat_runs,
                        f"SR {_sr(s):.1f}"))
        else:
            out.append((i, s.name, s.team_name, s.bowl_wickets,
                        f"Econ {_econ(s):.2f}" + (f" · Best {_figure(s)}"
                                                  if _figure(s) else "")))
    return out


def _rank_table(rows, value_head):
    cells = [[R.cell(R.bold("#"), header=True, align="center"),
              R.cell(R.bold("PLAYER"), header=True),
              R.cell(R.bold(value_head), header=True, align="right"),
              R.cell(R.bold(""), header=True, align="right")]]
    for i, name, team, value, extra in rows:
        who = name if not team else f"{name} ({team})"
        cells.append([R.cell(str(i), align="center"), R.cell(who),
                      R.cell(R.bold(str(value)), align="right"),
                      R.cell(extra, align="right")])
    return R.table(cells, bordered=True, striped=True, compact=True)


def season_card(session, series, season):
    row = next((r for r in LS.overview(session, series)
                if r["season"].id == season.id), None)
    h = LS.honours(season)
    head = f"🏆 {series.name} — {LS.season_title(season)}"
    lines = [f"<b>{_e(head)}</b>", _e(f"Squads: {LS.mode_label(season)}")]
    blocks = [R.paragraph(R.bold(head)),
              R.paragraph(f"Squads: {LS.mode_label(season)}")]
    if row is not None and not row["stage"]["done"]:
        lines.append(_e(_season_summary(row)))
        blocks.append(R.paragraph(_season_summary(row)))
    award_lines = []
    for key, icon, label in (("champion", "🏆", "Champion"),
                             ("runner_up", "🥈", "Runner-up"),
                             ("orange_cap", "🟠", "Orange Cap"),
                             ("purple_cap", "🟣", "Purple Cap"),
                             ("mvp", "⭐", "MVP"),
                             ("emerging_player", "🌟", "Emerging Player")):
        text = _award_text(h, key)
        if text:
            award_lines.append(f"{icon} {label}: {text}")
    if award_lines:
        lines.append("\n" + "\n".join(_e(a) for a in award_lines))
        blocks.append(R.list_block(award_lines))
    official_xi=h.get('best_xi') or {}
    if official_xi.get('players'):
        blocks.append(R.details(R.bold("Official Best XI"),[R.list_block(official_xi['players'])],is_open=False))
        lines.append("\n<b>Official Best XI</b>\n<blockquote expandable>"+'\n'.join(_e(n) for n in official_xi['players'])+"</blockquote>")
    top = LS.season_top(session, season)
    bat, bowl = _top_rows(top["batters"], "bat"), _top_rows(top["bowlers"], "bowl")
    if bat:
        body = "\n".join(_e(f"{i}. {n}" + (f" ({t})" if t else "") + f" — {v} runs · {x}")
                         for i,n,t,v,x in bat)
        lines.append("<b>🏏 Top batters</b>\n<blockquote expandable>"+body+"</blockquote>")
        blocks.append(R.details(R.bold("🏏 Top batters"),[_rank_table(bat,"RUNS")]))
    if bowl:
        body = "\n".join(_e(f"{i}. {n}" + (f" ({t})" if t else "") + f" — {v} wkts · {x}")
                         for i,n,t,v,x in bowl)
        lines.append("<b>🎯 Top bowlers</b>\n<blockquote expandable>"+body+"</blockquote>")
        blocks.append(R.details(R.bold("🎯 Top bowlers"),[_rank_table(bowl,"WKTS")]))
    from services import league_records as LR
    standings = LR.standings_view(session, season)
    for start in range(0,len(standings),15):
        entry=HC.detail("Points table" if start==0 else f"Points table · {start+1} onwards",
            ("#","Team","P","Pts","NRR"),[(i,r.get("name"),r.get("played"),r.get("points"),
             f"{r['nrr']:+.3f}" if isinstance(r.get("nrr"),(int,float)) else None)
             for i,r in enumerate(standings[start:start+15],start+1)])
        if entry:
            blocks.append(entry[0]);lines.append(entry[1])
    snap=history.snapshot(session, season)
    playoffs=[(m.get("stage"),f"{m.get('team1')} vs {m.get('team2')}",
               m.get("winner") or m.get("result")) for m in (snap or {}).get("matches",[])
              if splits.key(m.get("stage")).replace("_"," ") in advanced._KNOCKOUT]
    for start in range(0,len(playoffs),10):
        entry=HC.detail("Playoff results" if start==0 else f"Playoffs · {start+1} onwards",
                        ("Stage","Fixture","Result"),playoffs[start:start+10])
        if entry:
            blocks.append(entry[0]);lines.append(entry[1])
    if not award_lines and not bat and not bowl:
        lines.append("<i>No results or stats yet.</i>")
        blocks.append(R.paragraph(R.italic("No results or stats yet.")))
    return blocks, "\n".join(lines)


def _value_for(category, s):
    from handlers.tournament import _figure
    from services.tournament_service import batting_average
    if category == "wkts":
        return s.bowl_wickets, f"{s.bowl_runs} runs conceded"
    if category == "sixes":
        return s.bat_sixes, f"{s.bat_runs} runs"
    if category == "hs":
        return s.highest_score, f"{s.bat_runs} runs total"
    if category == "fig":
        return _figure(s) or "—", f"{s.bowl_wickets} wkts total"
    if category == "avg":
        avg = batting_average(s)
        return f"{avg:.2f}" if avg is not None else "—", f"{s.bat_runs} runs"
    return s.bat_runs, f"{s.bat_balls}b"


def alltime_card(session, series, category):
    label = CATEGORY_LABELS.get(category, CATEGORY_LABELS["runs"])
    head = f"📊 {series.name} — all-time {label}"
    lines = [f"<b>{_e(head)}</b>"]
    blocks = [R.heading(head, size=2)]
    if category == "titles":
        titles = LS.titles(session, series)
        if not titles:
            lines.append("<i>No champions yet.</i>")
            blocks.append(R.paragraph(R.italic("No champions yet.")))
        items = []
        for i, (team, n, which) in enumerate(titles, start=1):
            text = f"{i}. {team} — {n} title{'' if n == 1 else 's'} ({', '.join(which)})"
            lines.append(_e(text))
            items.append(text)
        if items:
            blocks.append(R.list_block(items))
        return blocks, "\n".join(lines)
    board = LS.all_time_leaders(session, series, category, limit=15)
    if not board:
        lines.append("<i>No stats yet.</i>")
        blocks.append(R.paragraph(R.italic("No stats yet.")))
        return blocks, "\n".join(lines)
    rows = []
    for i, s in enumerate(board, start=1):
        value, extra = _value_for(category, s)
        extra = f"{extra} · {s.seasons} season{'' if s.seasons == 1 else 's'}"
        rows.append((i, s.name, None, value, extra))
        lines.append(_e(f"{i}. {s.name} — {value} · {extra}"))
    blocks.append(_rank_table(rows, label.split(" ", 1)[-1].upper()[:8]))
    blocks.append(R.footer("Every season of the competition added up."))
    return blocks, "\n".join(lines)


def player_card(series, result, insights=None, view="both"):
    from handlers.tournament import _compact_stats, _group_details, _career_detail
    name, total = result["name"], result["total"]
    head = f"{name} · {series.name}"
    stats, body = _compact_stats(total, view)
    blocks = [R.paragraph(R.bold(head)), R.paragraph(f"Career · {total.seasons or 0} seasons"), *stats]
    lines = [f"<b>{_e(head)}</b>", f"Career · {total.seasons or 0} seasons", body]
    cards=[]
    for label, item in reversed(result["breakdown"]):
        detail_blocks, detail_body = _compact_stats(item, view)
        caption = f"{label} · {item.team_name or 'Team not recorded'}"
        cards.append(_career_detail(caption,detail_blocks,detail_body))
    if cards:
        for extra, text in _group_details("Season by season",cards):
            blocks.extend(extra);lines.append(text)
    if insights:
        recent=[f"Match #{p['source']['match_id'] or p['source']['fixture_id']}: {p['line'].get('bat_runs',0)} ({p['line'].get('bat_balls',0)}) · {p['line'].get('bowl_wickets',0)}/{p['line'].get('bowl_runs',0)}" for p in insights['recent']]
        records=[f"{r['label']}: {r['display']} {r['unit']}" for r in insights['records'][:6]]
        awards=[f"{a['season']}: {a['award']}" for a in insights['awards'][:5]]
        for label,items in [('Recent form',recent),('Current all-time records',records),('Awards',awards)]:
            if items:
                blocks.append(R.details(R.bold(label),[R.list_block(items)]))
                lines.append(f"<b>{_e(label)}</b>\n<blockquote expandable>"+'\n'.join(_e(x) for x in items)+"</blockquote>")
    return blocks, "\n".join(lines)


# ── Commands ─────────────────────────────────────────────────────────

async def _send(update, blocks, text, markup=None):
    await R.reply_rich(update.effective_message, blocks, text, reply_markup=markup)


def _records_document(session, series, season):
    from services.league_record_publications import holders_markdown
    return dict(document=holders_markdown(session, series, season).encode('utf-8'),
                filename=f"season-{season.id if season else 'all'}-records.md",
                caption=f"{series.name} — current record holders")


def _prepare_seasons(raw, opener):
    """Build a plain response in a worker, owning the session for its lifetime.

    No ORM objects or open transactions cross back to Telegram's event loop.
    """
    export_records = raw.lower() in ('record', 'records') or raw.lower().startswith(('record ', 'records '))
    if export_records:
        raw = raw.partition(' ')[2].strip()
    session = get_session()
    try:
        active = LS.series_list(session, active_only=True)
        if not active:
            return dict(text=NO_SERIES)
        left, *parts = (part.strip() for part in raw.split("|"))
        series, result = LS.find_series(session, left), None
        query = left
        if series is not None:
            query = parts.pop(0) if parts else ""
        if parts and (not query or export_records):
            return dict(text="Usage: /seasons [competition |] <player> | filters\n" + splits.FILTER_HELP)
        try:
            filters = splits.parse_filters(parts)
        except ValueError as exc:
            return dict(text=f"{exc}\n{splits.FILTER_HELP}")
        if series is None and query:
            matches = []
            for candidate in active:
                if parts and LS.sync_series(session, candidate):
                    session.commit()
                history = LS.player_history(session, candidate, query)
                if history:
                    matches.append((candidate, history))
                    if not parts:
                        break
            if not matches:
                return dict(text=f"❌ No season stats for “{query}”.")
            if len(matches) > 1:
                competitions = ", ".join(candidate.name for candidate, _ in matches[:10])
                return dict(text=f"🏆 Which competition? {competitions}\n"
                                 "Use /seasons <competition> | <player> | filters.")
            series, result = matches[0]
        if series is None:
            if len(active) == 1:
                series = active[0]
            else:
                return dict(text="🏆 Which competition?",
                            markup=_picker_keyboard(active, opener, export_records))
        if LS.sync_series(session, series):
            session.commit()
            result = None  # The sync may have attached a new tournament.
        if export_records:
            seasons = LS.overview(session, series)
            return _records_document(session, series, seasons[0]['season'] if seasons else None)
        if query:
            result = result or LS.player_history(session, series, query)
            if not result:
                return dict(text=f"❌ No season stats for “{query}” in {series.name}.")
            if "choices" in result:
                return dict(text="🔎 Which one? " + ", ".join(result["choices"])
                            + f"\nUse the full name: /seasons {series.name} | <player>")
            if parts:
                name = splits.key(result["name"])
                phases = bool(filters[2])
                report, season_rows = splits.Report(), []
                for season in LS.seasons(session, series):
                    tour = LS.season_tournament(session, season)
                    saved = LS.season_saved(session, season) if not tour else None
                    if tour:
                        matches = splits.live_matches(session, tour.id, phases=phases, name=name)
                    elif saved:
                        matches = splits.saved_matches(session, saved, phases=phases, name=name)
                    else:
                        continue
                    season_rows.append((LS.season_title(season), report.add_season(matches, name, filters)))
                pages = split_cards.pages(series.name, result["name"], filters,
                                          [("Total season stats", report, season_rows)])
                return dict(pages=pages, markup=_back_keyboard(series, opener))
            from services.league_record_insights import player_profile
            blocks, text = player_card(series, result, player_profile(session,series,result['name']))
            return dict(blocks=blocks, text=text, markup=_back_keyboard(series, opener))
        blocks, text, rows = overview_card(session, series)
        return dict(blocks=blocks, text=text, markup=_overview_keyboard(series, rows, opener))
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


async def seasons_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/seasons [competition] [| player], without blocking live scoring."""
    message = update.effective_message
    if message is None:
        return
    opener = update.effective_user.id if update.effective_user else 0
    try:
        response = await asyncio.to_thread(_prepare_seasons, " ".join(context.args or []).strip(), opener)
        if 'document' in response:
            await message.reply_document(document=io.BytesIO(response['document']),
                filename=response['filename'], caption=response['caption'])
        elif 'blocks' in response:
            await _send(update, response['blocks'], response['text'], response.get('markup'))
        elif 'pages' in response:
            await split_cards.reply_pages(message, response['pages'], reply_markup=response['markup'])
        else:
            await message.reply_text(response['text'], reply_markup=response.get('markup'))
    except Exception:
        logger.exception("/seasons failed")
        await message.reply_text("⚠️ Could not load the seasons. Try again.")


def _prepare_callback(view, series_id, arg, opener):
    session = get_session()
    try:
        series = LS.get_series(session, series_id)
        if series is None:
            return dict(alert="That competition no longer exists.")
        if view == "d":
            if arg == "latest":
                seasons = LS.overview(session, series)
                season = seasons[0]['season'] if seasons else None
            else:
                season = LS.get_season(session, series, arg) if arg != '0' else None
                if arg != '0' and season is None:
                    return dict(alert="That season is gone.")
            return _records_document(session, series, season)
        media = None
        if view == "s":
            season = LS.get_season(session, series, arg)
            if season is None:
                return dict(alert="That season is gone.")
            blocks, text = season_card(session, series, season)
            markup = _back_keyboard(series, opener, extra=[
                _btn("👑 Season records", "r", series.id, f"{season.id}-runs", opener)])
        elif view in ("r", "h"):
            from services import league_records as records
            sid, category = arg.split("-", 1)
            season = LS.get_season(session, series, sid) if sid != "0" else None
            if sid != "0" and season is None:
                return dict(alert="That season is gone.")
            if category not in records.LABELS:
                category = "runs"
            data = records.boards(session, series, season)
            board = next(b for b in data['boards'] if b['key'] == category)
            blocks, text = record_card(series, season, board, data['config'])
            markup = _records_keyboard(series, season, category, opener)
            if view == "h" and board['holders']:
                media = dict(player=", ".join(h['name'] for h in board['holders'][:8]),
                             record=board['label'], value=board['holders'][0]['display'],
                             season=LS.season_title(season) if season else "All-time",
                             scope="season" if season else "all-time")
        elif view == "a":
            category = arg if arg in CATEGORY_LABELS else "runs"
            blocks, text = alltime_card(session, series, category)
            markup = _alltime_keyboard(series, category, opener)
        else:
            blocks, text, rows = overview_card(session, series)
            markup = _overview_keyboard(series, rows, opener)
        return dict(blocks=blocks, text=text, markup=markup, media=media)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


async def seasons_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``ls_<view>_<series>_<arg>_<opener>`` — only the opener may switch."""
    query = update.callback_query
    if query is None:
        return
    try:
        view, series_id, arg, opener = (query.data or "")[len(CB):].split("_", 3)
        series_id, opener = int(series_id), int(opener)
    except (ValueError, AttributeError):
        await query.answer("That button is from an older card.", show_alert=True)
        return
    if query.from_user is None or query.from_user.id != opener:
        await query.answer("Only the person who opened this can use these "
                           "buttons — send /seasons for your own.", show_alert=True)
        return
    await query.answer()
    if view == "c":
        await query.edit_message_reply_markup(reply_markup=None)
        return
    try:
        response = await asyncio.to_thread(_prepare_callback, view, series_id, arg, opener)
        if 'alert' in response:
            # The tap was already acknowledged before loading the data.
            await query.message.reply_text(response['alert'])
        elif 'document' in response:
            await query.message.reply_document(document=io.BytesIO(response['document']),
                filename=response['filename'], caption=response['caption'])
        else:
            if response.get('media'):
                from services.event_media_service import fire_record_media
                await fire_record_media(context, query.message.chat_id, "record_holder", fields=response['media'])
            await R.edit_rich(query, response['blocks'], response['text'], reply_markup=response['markup'])
    except Exception:
        logger.exception("/seasons callback failed")
