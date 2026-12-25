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
from hashlib import sha256

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from database import get_session
from handlers import player_stat_splits as split_cards
from services import league_season_service as LS
from services import player_stat_splits as splits
from services import rich_message as R
from services import league_history as LH, statstour_advanced as advanced
from handlers import season_history as HC

logger = logging.getLogger(__name__)

# Cards whose opener tapped Close. Close is non-destructive (it only strips the
# keyboard), so a navigation that began before Close and finishes after it must
# not redraw the card and restore its buttons. Bounded to avoid growth.
_CLOSED_CARDS = set()
_CLOSED_LIMIT = 4096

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
                _btn("Franchises", "g", series.id, 0, opener)],
               [_btn("Awards", "w", series.id, 0, opener)],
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
    # The leaderboard spans every title-winning franchise, so bound its HTML
    # fallback into section-sized blockquotes rather than one that html_parts
    # might split open.
    tblocks,tlines=HC.detail_sections("Championship leaderboard",("Franchise","Titles"),
                                      [(t,n) for t,n,_ in titles])
    blocks.extend(tblocks);html_lines.extend(tlines)
    note="Select a season. /seasons <team> | Legacy for franchise history."
    blocks.append(R.footer(note));html_lines.append(f"<i>{_e(note)}</i>")
    # Blank lines between sections keep the HTML fallback splittable at whole
    # sections rather than inside a blockquote.
    return blocks, "\n\n".join(html_lines), rows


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
    snap=LH.snapshot(session, season)
    playoffs=[(m.get("stage"),f"{m.get('team1')} vs {m.get('team2')}",
               m.get("winner") or m.get("result")) for m in (snap or {}).get("matches",[])
              if splits.key(m.get("stage")).replace("_"," ") in advanced._KNOCKOUT]
    for start in range(0,len(playoffs),10):
        entry=HC.detail("Playoff results" if start==0 else f"Playoffs · {start+1} onwards",
                        ("Stage","Fixture","Result"),playoffs[start:start+10])
        if entry:
            blocks.append(entry[0]);lines.append(entry[1])
    if not (award_lines or bat or bowl or standings or playoffs or official_xi.get('players')):
        lines.append("<i>No results or stats yet.</i>")
        blocks.append(R.paragraph(R.italic("No results or stats yet.")))
    # Blank lines between the expandable sections keep the HTML fallback
    # splittable at whole sections, never inside a blockquote.
    return blocks, "\n\n".join(lines)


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
    if category == "potm":
        from types import SimpleNamespace
        from services.potm_leaderboards import series_board
        from handlers.tournament import _potm_rows, _leaderboard_blocks, _render
        subject = SimpleNamespace(name=series.name)
        rows = _potm_rows(series_board(session, series))
        return (_leaderboard_blocks(subject, "potmall", rows),
                _render(subject, "potmall", rows))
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
    # Blank lines between sections keep each bounded detail group a whole unit,
    # so the HTML fallback splitter never cuts a blockquote open.
    return blocks, "\n\n".join(lines)


# ── Commands ─────────────────────────────────────────────────────────

async def _send(update, blocks, text, markup=None):
    await R.reply_rich(update.effective_message, blocks, text, reply_markup=markup)


def _records_document(session, series, season):
    from services.league_record_publications import holders_markdown
    return dict(document=holders_markdown(session, series, season).encode('utf-8'),
                filename=f"season-{season.id if season else 'all'}-records.md",
                caption=f"{series.name} — current record holders")


_HISTORY_VIEWS = {"hall of fame":"l", "awards":"w", "best xi":"x",
                  "fielding":"f", "captains":"k", "owners":"u",
                  "records centre":"r", "records center":"r", "records":"r", "all-time":"a", "franchises":"g"}


def _season_keyboard(session,series,season,opener):
    seasons=LS.seasons(session,series)
    pos=next(i for i,s in enumerate(seasons) if s.id==season.id)
    rows=[[_btn("👑 Season records","r",series.id,f"{season.id}-runs",opener),
           _btn("Fielding","f",series.id,f"{season.season_no}-hands",opener)]]
    nav=[]
    if pos:
        nav.append(_btn("‹ Previous","s",series.id,seasons[pos-1].id,opener))
    if pos+1<len(seasons):
        nav.append(_btn("Next ›","s",series.id,seasons[pos+1].id,opener))
    if nav:
        rows.append(nav)
    rows.append([_btn("◀ Seasons","o",series.id,0,opener),
                 _btn("📄 Records file","d",series.id,season.id,opener)])
    return _close_markup(rows,opener)


def _history_response(session,series,view,arg,opener):
    """Build new views inside the same worker/session as legacy navigation."""
    markup=_back_keyboard(series,opener)
    if view in ("g","j"):
        manifest=LH.manifests(session,series)
        # Deduplicate by the same normalized key the resolver uses, so case
        # variants (e.g. "Mumbai"/"MUMBAI") collapse to one button and token.
        by_key={}
        for entry in manifest:
            for t in entry["teams"]:
                name=t.get("name")
                if name:
                    by_key.setdefault(splits.key(name),name)
        names=sorted(by_key.values(),key=str.casefold)
        def token(name):
            return sha256(splits.key(name).encode()).hexdigest()[:16]
        if view=="j":
            matches=[name for name in names if token(name)==arg]
            if len(matches)!=1:
                raise ValueError("Franchise selection changed; open Franchises again.")
            blocks,text=HC.legacy_card(session,series,matches[0])
            markup=_back_keyboard(series,opener,extra=[_btn("‹ Franchises","g",series.id,0,opener)])
        else:
            page=max(0,min(int(arg),(len(names)-1)//8)) if names else 0
            visible=names[page*8:page*8+8]
            blocks=[R.paragraph(R.bold(f"{series.name} · Franchise Legacy")),
                    R.paragraph("Choose a franchise to see recorded history.")]
            text=f"<b>{_e(series.name)} · Franchise Legacy</b>\nChoose a franchise to see recorded history."
            buttons=[[_btn(name,"j",series.id,token(name),opener)] for name in visible]
            nav=[]
            if page:
                nav.append(_btn("‹ Previous","g",series.id,page-1,opener))
            if (page+1)*8<len(names):
                nav.append(_btn("Next ›","g",series.id,page+1,opener))
            if nav:
                buttons.append(nav)
            buttons.append([_btn("◀ Seasons","o",series.id,0,opener)])
            markup=_close_markup(buttons,opener)
    elif view=="l":
        blocks,text=HC.hall_card(session,series)
    elif view=="w":
        blocks,text=HC.awards_card(session,series)
    elif view=="x":
        blocks,text=HC.xi_card(session,series)
    elif view=="k":
        blocks,text=HC.captains_card(session,series)
    elif view=="u":
        blocks,text=HC.owners_card(session,series)
    elif view=="m":
        blocks,text=HC.compare_card(session,series,tuple(map(int,arg.split("-"))))
    elif view=="f":
        from services import statstour_fielding as F
        from handlers.tournament import _field_board_pages
        # arg is "<number>-<category>" and may carry a trailing "-<page>".
        bits=arg.split("-")
        number=int(bits[0]); category=bits[1]
        page=int(bits[2]) if len(bits)>2 else 0
        if category not in F.BOARDS:
            raise ValueError("Unknown fielding category.")
        if number and not any(s.season_no==number for s in LS.seasons(session,series)):
            raise ValueError("Season not found.")
        boards,coverage=LH.fielding(session,series,number or None)
        scope=f"{series.name} · "+(f"S{number}" if number else "All seasons")
        pages=_field_board_pages(scope,category,boards[category],coverage)
        page=max(0,min(page,len(pages)-1))
        blocks,text=pages[page]
        buttons=[_btn(("● " if key==category else "")+label,"f",series.id,f"{number}-{key}",opener)
                 for key,(label,_,_) in F.BOARDS.items()]
        rows=[buttons[i:i+2] for i in range(0,len(buttons),2)]
        # Keep every additional rank reachable within the selected competition,
        # season and board, instead of sending users to /fieldingstats.
        nav=[]
        if page:
            nav.append(_btn("‹ Prev ranks","f",series.id,f"{number}-{category}-{page-1}",opener))
        if page+1<len(pages):
            nav.append(_btn("More ranks ›","f",series.id,f"{number}-{category}-{page+1}",opener))
        if nav:
            rows.append(nav)
        rows.append([_btn("◀ Seasons","o",series.id,0,opener),
                     _btn("All seasons","f",series.id,f"0-{category}",opener)])
        markup=_close_markup(rows,opener)
    else:
        raise ValueError("Unknown history view.")
    return dict(blocks=blocks,text=text,markup=markup)


def _history_selector(session,series,query,parts,opener):
    """Return a direct history view, or None to continue player lookup."""
    token=splits.key(query)
    season=re.fullmatch(r"(?:s|season\s*)(\d+)(?:\s+vs\s+(?:s|season\s*)(\d+))?",token)
    if season and not parts:
        first,second=season.groups()
        if second:
            return _history_response(session,series,"m",f"{first}-{second}",opener)
        row=next((s for s in LS.seasons(session,series) if s.season_no==int(first)),None)
        if not row:
            raise ValueError("That season is not recorded in this competition.")
        blocks,text=season_card(session,series,row)
        return dict(blocks=blocks,text=text,markup=_season_keyboard(session,series,row,opener))
    if token in _HISTORY_VIEWS and (not parts or token=="fielding"):
        view=_HISTORY_VIEWS[token]
        if view=="f":
            from services import statstour_fielding as F
            number,category=0,"hands"
            for part in parts:
                t=splits.key(part)
                if re.fullmatch(r"s\d+",t):
                    number=int(t[1:])
                elif t in F.ALIASES or t in F.BOARDS:
                    category=F.ALIASES.get(t,t)
                else:
                    raise ValueError("Fielding accepts a season number and board name.")
            return _history_response(session,series,view,f"{number}-{category}",opener)
        if view in ("r","a"):
            if view=="a":
                blocks,text=alltime_card(session,series,"runs")
                return dict(blocks=blocks,text=text,markup=_alltime_keyboard(series,"runs",opener))
            from services import league_records as records
            data=records.boards(session,series,source=records.short_evidence)
            board=next(b for b in data["boards"] if b["key"]=="runs")
            blocks,text=record_card(series,None,board,data["config"])
            return dict(blocks=blocks,text=text,markup=_records_keyboard(series,None,"runs",opener))
        return _history_response(session,series,view,"0",opener)
    if len(parts)==1 and splits.key(parts[0])=="legacy":
        blocks,text=HC.legacy_card(session,series,query)
        return dict(blocks=blocks,text=text,markup=_back_keyboard(series,opener))
    # A two-name request becomes a franchise comparison only if both names
    # resolve as franchises. Existing player filters keep their precedence.
    if len(parts)==1:
        # Avoid scanning franchise manifests for ordinary player filters.
        from handlers.tournament import _VIEW_ALIASES
        token2=splits.key(parts[0])
        extra, rest=advanced.parse(parts)
        if extra.active or token2 in _VIEW_ALIASES or token2.startswith("vs "):
            return None
        try:
            splits.parse_filters(rest)
        except ValueError:
            pass
        else:
            return None
        try:
            manifest=LH.manifests(session,series)
            LH.resolver(manifest,query);LH.resolver(manifest,parts[0])
        except ValueError:
            pass
        else:
            blocks,text=HC.legacy_card(session,series,query,parts[0])
            return dict(blocks=blocks,text=text,markup=_back_keyboard(series,opener))
    return None


def _advanced_player_response(session,series,result,extra,filters,opponent,view,opener):
    from handlers.tournament import _advanced_pages
    from types import SimpleNamespace
    # Resolve the player's identity and franchise aliases within the requested
    # seasons only, so an ID or alias that exists solely in an unrequested season
    # neither triggers a false ambiguity nor empties the aggregate query.
    scoped=[s for s in LS.seasons(session,series) if not extra.seasons or s.season_no in extra.seasons]
    candidates=[r for season in scoped for r in LS.season_rows(session,season)
                if splits.key(r.name)==splits.key(result["name"])]
    ids={r.player_id for r in candidates if r.player_id is not None}
    if len(ids)>1:
        raise ValueError("Multiple player identities share this name; use a season-specific StatsTour query.")
    row=next((r for r in candidates if r.player_id is not None),None)
    row=row or SimpleNamespace(name=result["name"],player_id=None)
    sources=LH.sources(session,series)
    manifest=[entry for entry in LH.manifests(session,series)
              if not extra.seasons or entry["season"].season_no in extra.seasons]
    snapshots=[dict(snapshot={"teams":entry["teams"]}) for entry in manifest] if extra.team or opponent else []
    selections=advanced.report(session,None,row,extra,filters,opponent,
                               source_override=sources,snapshot_override=snapshots)
    tags=[]
    if extra.seasons:
        tags.append(" vs ".join(f"S{n}" for n in extra.seasons))
    tags.extend(value for value in (extra.team and "For "+extra.team, opponent and "Vs "+opponent,
        extra.family and "Vs "+extra.family.title(), extra.venue,extra.innings,
        "Form" if extra.form else "", "Playoffs" if extra.playoffs else "", "Captain" if extra.captain else "") if value)
    tags.extend(", ".join(sorted(values)) for values in filters if values)
    scope=series.name+" · "+" | ".join(tags)
    pages=_advanced_pages(result["name"],scope,selections,view)
    return dict(pages=pages,markup=_back_keyboard(series,opener))


def _synced(session, series):
    """Refresh a competition before a direct history view.

    The ordinary overview runs ``sync_series`` before rendering; the direct
    history commands return earlier, so they must sync too or a newly attached
    tournament and refreshed honours would be missing from the card.
    """
    LS.preload(session, series)
    if LS.sync_series(session, series):
        session.commit()
    return series


def _prepare_seasons(raw, opener):
    """Build a plain response in a worker, owning the session for its lifetime.

    No ORM objects or open transactions cross back to Telegram's event loop.
    """
    # Preserve the existing /seasons record(s) download contract.
    lower=raw.lower()
    export_records = (lower not in ("records centre","records center") and
                      (lower in ("record","records","records file") or lower.startswith(("record ","records "))))
    if export_records:
        raw = raw.partition(" ")[2].strip()
    session = get_session()
    try:
        active = LS.series_list(session, active_only=True)
        if not active:
            return dict(text=NO_SERIES)
        left, *parts = (part.strip() for part in raw.split("|"))
        # Historical "records file" alias: only strip the "file" keyword when it
        # is not itself the start of a real competition name (e.g. "File League").
        if (export_records and left[:4].lower() == "file" and left[4:5] in ("", " ")
                and LS.find_series(session, left) is None):
            left = left[4:].strip()
            raw = left
        series, result = LS.find_series(session, left), None
        query = left
        if series is not None:
            query = parts.pop(0) if parts else ""
        if parts and (not query or export_records):
            return dict(text="Usage: /seasons [competition |] <player> | filters\n" + splits.FILTER_HELP)
        # Resolve explicit history commands before treating terms as players.
        direct = bool(re.fullmatch(r"(?:s|season\s*)\d+(?:\s+vs\s+(?:s|season\s*)\d+)?",splits.key(query))) or splits.key(query) in _HISTORY_VIEWS or (len(parts)==1 and splits.key(parts[0])=="legacy")
        if direct and not export_records:
            if series is None and len(active)!=1:
                return dict(text="Choose a competition: /seasons <competition> | "+raw)
            series=_synced(session,series or active[0])
            response=_history_selector(session,series,query,parts,opener)
            if response:
                return response
        # Explicit competition also permits a franchise-vs-franchise query.
        if series is not None and query and parts and not export_records:
            response=_history_selector(session,_synced(session,series),query,parts,opener)
            if response:
                return response
        elif query and len(parts)==1 and len(active)==1 and not export_records:
            response=_history_selector(session,_synced(session,active[0]),query,parts,opener)
            if response:
                return response
        from handlers.tournament import _parse_player_view
        extra, ordinary=advanced.parse(parts)
        opponent=None
        remaining=[]
        for part in ordinary:
            if splits.key(part).startswith("vs "):
                if opponent:
                    raise ValueError("Choose only one opponent.")
                opponent=part[3:].strip()
            else:
                remaining.append(part)
        view, remaining=_parse_player_view(remaining)
        if extra.family and view not in (None,"bat"):
            raise ValueError("Pace/spin matchups are batting-only.")
        filters=splits.parse_filters(remaining)
        if series is None and query:
            matches = []
            for candidate in active:
                if parts and LS.sync_series(session, candidate):
                    session.commit()
                history = LS.player_history(session, candidate, query)
                if history:
                    matches.append((candidate, history))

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
        LS.preload(session, series)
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
            from handlers.tournament import _player_role, _role_view
            from types import SimpleNamespace
            candidates=[r for season in LS.seasons(session,series) for r in LS.season_rows(session,season)
                        if splits.key(r.name)==splits.key(result["name"])]
            latest=candidates[-1] if candidates else SimpleNamespace()
            view="bat" if extra.family else view or _role_view(_player_role(session,latest))
            if extra.active or opponent:
                return _advanced_player_response(session,series,result,extra,filters,opponent,view,opener)
            if remaining:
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
                                          [("Total season stats", report, season_rows)],view=view)
                return dict(pages=pages, markup=_back_keyboard(series, opener))
            from services.league_record_insights import player_profile
            blocks, text = player_card(series, result, player_profile(session,series,result['name']),view=view)
            return dict(blocks=blocks, text=text, markup=_back_keyboard(series, opener))
        blocks, text, rows = overview_card(session, series)
        return dict(blocks=blocks, text=text, markup=_overview_keyboard(series, rows, opener))
    except ValueError as exc:
        return dict(text=str(exc))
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
        LS.preload(session, series)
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
            markup = _season_keyboard(session,series,season,opener)
        elif view in ("l","w","x","k","u","m","f","g","j"):
            return _history_response(session,series,view,arg,opener)
        elif view in ("r", "h"):
            from services import league_records as records
            sid, category = arg.split("-", 1)
            season = LS.get_season(session, series, sid) if sid != "0" else None
            if sid != "0" and season is None:
                return dict(alert="That season is gone.")
            if category not in records.LABELS:
                category = "runs"
            data = records.boards(session, series, season, source=records.short_evidence)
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
            page=max(0,int(arg)) if str(arg).isdigit() else 0
            blocks, text, rows = overview_card(session, series,page)
            page=min(page,max(0,(len(rows)-1)//8))
            markup = _overview_keyboard(series, rows, opener,page)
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
        # The opener comes last, and a records key like "death_runs" has a "_" too.
        view, series_id, rest = (query.data or "")[len(CB):].split("_", 2)
        arg, opener = rest.rsplit("_", 1)
        series_id, opener = int(series_id), int(opener)
    except (ValueError, AttributeError):
        await query.answer("That button is from an older card.", show_alert=True)
        return
    if query.from_user is None or query.from_user.id != opener:
        await query.answer("Only the person who opened this can use these "
                           "buttons — send /seasons for your own.", show_alert=True)
        return
    await query.answer()
    message = query.message
    card_id = (message.chat_id, message.message_id) if message is not None else None
    if view == "c":
        try:
            await query.edit_message_reply_markup(reply_markup=None)
            if card_id is not None:
                if len(_CLOSED_CARDS) >= _CLOSED_LIMIT:
                    _CLOSED_CARDS.clear()
                _CLOSED_CARDS.add(card_id)
        except Exception:
            logger.debug("Season keyboard removal failed",exc_info=True)
        return
    try:
        response = await asyncio.to_thread(_prepare_callback, view, series_id, arg, opener)
        if card_id in _CLOSED_CARDS:
            # A Close won the race against this navigation: leave the closed card
            # as it is rather than redrawing it and restoring its keyboard.
            return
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
            drawn = await R.edit_rich(query, response['blocks'], response['text'], reply_markup=response['markup'])
            # Close may have been tapped while the edit was on its way.
            if not drawn and message is not None and card_id not in _CLOSED_CARDS:
                await _send(update, response['blocks'], response['text'], response['markup'])
    except Exception:
        logger.exception("/seasons callback failed")
        if message is not None:
            try:
                await message.reply_text("⚠️ That couldn't be loaded. Try the button again.")
            except Exception:
                logger.debug("/seasons failure notice not sent", exc_info=True)
