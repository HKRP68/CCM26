"""Compact presentation for the History & Legacy Centre."""
import html
from services import league_history as H, league_season_service as LS
from services import rich_message as R


def e(value):
    return html.escape(str(value if value is not None else "—"))


# Keep each expandable section comfortably inside one Telegram message so the
# HTML fallback (rich_message.html_parts) can split between whole sections and
# never has to cut a <blockquote> open — which would leave unbalanced tags.
_SECTION_BUDGET = 3400


def _quote_sections(label, items, *, sep=" · "):
    """Pack ``items`` into one or more self-contained expandable blockquotes."""
    chunks, current, size = [], [], 0
    for item in items:
        piece = e(item)
        extra = len(piece) + (len(sep) if current else 0)
        if current and size + extra > _SECTION_BUDGET:
            chunks.append(current)
            current, size = [], 0
        current.append(piece)
        size += extra
    if current:
        chunks.append(current)
    sections = []
    for i, chunk in enumerate(chunks):
        head = e(label) + ("" if i == 0 else f" (cont. {i + 1})")
        sections.append(f"<b>{head}</b>\n<blockquote expandable>"
                        + sep.join(chunk) + "</blockquote>")
    return sections


def table(head, rows):
    cells = [[R.cell(R.bold(str(h)), header=True) for h in head]]
    cells += [[R.cell(str(v if v is not None else "—")) for v in row] for row in rows]
    body = "\n".join(" · ".join(e(v) for v in row) for row in rows)
    return R.table(cells, bordered=True, compact=True), body


def detail(label, head, rows):
    if not rows:
        return None
    block, body = table(head, rows)
    return R.details(R.bold(label), [block]), f"<b>{e(label)}</b>\n<blockquote expandable>{body}</blockquote>"


def detail_sections(label, head, rows):
    """``detail`` split into size-bounded blockquotes so an unbounded table (a
    full-history leaderboard, say) never forces ``html_parts`` to cut a
    ``<blockquote>`` open. Returns ``(blocks, html_lines)``; every row is kept.
    """
    chunks, current, size = [], [], 0
    for row in rows:
        extra = len(" · ".join(e(v) for v in row)) + (1 if current else 0)
        if current and size + extra > _SECTION_BUDGET:
            chunks.append(current)
            current, size = [], 0
        current.append(row)
        size += extra
    if current:
        chunks.append(current)
    blocks, lines = [], []
    for i, chunk in enumerate(chunks):
        head_label = label if i == 0 else f"{label} (cont. {i + 1})"
        block, body = table(head, chunk)
        blocks.append(R.details(R.bold(head_label), [block]))
        lines.append(f"<b>{e(head_label)}</b>\n<blockquote expandable>{body}</blockquote>")
    return blocks, lines


def card(title, head, rows, note="", *, limit=10):
    blocks = [R.paragraph(R.bold(title))]
    lines = [f"<b>{e(title)}</b>"]
    if not rows:
        blocks.append(R.paragraph("No recorded evidence available."))
        lines.append("No recorded evidence available.")
    else:
        block, body = table(head, rows[:limit])
        blocks.append(block)
        lines.append(body)
        for start in range(limit, len(rows), 10):
            entry = detail(f"More · {start+1}–{min(start+10,len(rows))}", head, rows[start:start+10])
            if entry:
                blocks.append(entry[0])
                lines.append(entry[1])
    if note:
        blocks.append(R.footer(note))
        lines.append(f"<i>{e(note)}</i>")
    # Blank lines between sections keep the HTML fallback splittable at whole
    # sections rather than inside a blockquote.
    return blocks, "\n\n".join(lines)


def compare_card(session, series, numbers):
    by_no = {s.season_no:s for s in LS.seasons(session, series)}
    if any(n not in by_no for n in numbers) or len(numbers) != 2 or numbers[0] == numbers[1]:
        raise ValueError("Choose two different season numbers in this competition.")
    a,b = [H.season_metrics(session, by_no[n]) for n in numbers]
    def fmt(v):
        return f"{v:.2f}" if isinstance(v,float) else str(v) if v is not None else "—"
    rows = [(label, fmt(a[k]), fmt(b[k])) for label,k in [
        ("Franchises","teams"),("Completed results","matches"),("Simulated results","simulated"),
        ("Super Overs","super_overs"),("Observed innings","innings"),("Avg innings score","avg"),
        ("Runs / 6 legal balls","rr"),("4/6 scoring balls %","boundary"),
        ("Wickets / innings","wickets"),("Wickets / match","match_wickets"),("Full matches observed","complete_matches"),("Recorded drops","drops"),("Drop-covered innings","drop_innings")]]
    rows.append(("Successful chases", *(f"{v['chase_won']}/{v['chase_known']}" if v["chase_known"] else "—" for v in (a,b))))
    return card(f"{series.name} · S{numbers[0]} vs S{numbers[1]}",
                ("Metric", f"S{numbers[0]}", f"S{numbers[1]}"), rows,
                "Result counts may include simulated matches. Delivery metrics use reconciled, fully observed main innings from non-simulated scorecards; unequal coverage can affect comparison. — = unavailable.", limit=14)


def legacy_card(session, series, name, other=None):
    manifest = H.manifests(session, series)
    a = H.franchise_history(session, manifest, name)
    def val(v,k):
        value=v[k]
        if k == "win_rate":
            return f"{value:.1f}%" if value is not None else "—"
        if k in ("runs","wickets"):
            return f"{value[0][0]} ({value[0][1]})" if value else "—"
        if k == "qualified":
            return f"{value}/{v['playoff_known']}" if v["playoff_known"] else "—"
        if k in ("played","wins","losses","ties","nr") and not v["results_covered"]:
            return "—"
        return str(value) if value is not None else "—"
    metrics=[("Seasons","seasons"),("Titles","titles"),("Recorded finals","finals"),("Matches","played"),
             ("Wins","wins"),("Losses","losses"),("Win %","win_rate"),("Playoff seasons / observed","qualified"),
             ("Leading run scorer","runs"),("Leading wicket taker","wickets"),("Longest recorded win streak","streak"),("Result-covered seasons","results_covered")]
    if other:
        b=H.franchise_history(session, manifest, other)
        rows=[(label,val(a,k),val(b,k)) for label,k in metrics]
        h2h=H.meetings(manifest,name,other)
        # Show — when no season's fixture snapshot covers both franchises: zero
        # recorded meetings there is unknown, not a confirmed "never met".
        if h2h["covered"]:
            rows.extend([("H2H wins",h2h["wins_a"],h2h["wins_b"]),("H2H meetings",h2h["played"],h2h["played"])])
        else:
            rows.extend([("H2H wins","—","—"),("H2H meetings","—","—")])
        return card(f"{series.name} · Franchise comparison",("Metric",a["name"],b["name"]),rows,
                    "Recorded results and honours only. Franchise names are not automatically merged across renames.",limit=14)
    blocks,body=card(f"{a['name']} · Franchise Legacy",("Metric","Value"),
                     [(label,val(a,k)) for label,k in metrics],
                     "Recorded results only; win rate includes ties/no results in the denominator. Missing archives may affect totals.",limit=12)
    history=[(f"S{h['season']}", "Champion" if h["title"] else "Finalist" if h["final"] else h["rank"],
              h["wins"],h["losses"]) for h in reversed(a["history"])]
    # Add historical placements without treating missing ranks as last place.
    ranks=[h for h in a["history"] if h["rank"] is not None]
    if ranks:
        best=min(ranks,key=lambda h:h["rank"])
        worst=max(ranks,key=lambda h:h["rank"])
        note=f"Best recorded table finish: S{best['season']} #{best['rank']} · Lowest: S{worst['season']} #{worst['rank']}"
        blocks.append(R.paragraph(note));body+="\n\n"+e(note)
    for i in range(0,len(history),10):
        entry=detail("Season journey" if i==0 else f"Season journey · {i+1}–{min(i+10,len(history))}",
                     ("Season","Finish","W","L"),history[i:i+10])
        if entry:
            blocks.append(entry[0]);body+="\n\n"+entry[1]
    captain_rows=H.captains(session,series,a["name"])
    entry=detail("Recorded captains",("Captain","M","W"),captain_rows[:15])
    if entry:
        blocks.append(entry[0]);body+="\n\n"+entry[1]
    # Player participation is a recorded appearance list, not a complete auction squad.
    for h in reversed(a["history"]):
        if h["players"]:
            label=f"S{h['season']} · Recorded players ({len(h['players'])})"
            blocks.append(R.details(R.bold(label),[R.list_block(h["players"])]))
            for section in _quote_sections(label,h["players"]):
                body+="\n\n"+section
    return blocks,body


def awards_card(session,series):
    return card(f"{series.name} · Season awards",("Season","Award","Winner","Value"),H.awards(session,series),
                "Official saved honours; absent awards are not inferred.")


def xi_card(session,series):
    rows=H.best_xi(session,series)
    blocks=[R.paragraph(R.bold(f"{series.name} · Official Best XI"))]
    body=f"<b>{e(series.name)} · Official Best XI</b>"
    for label, names in rows:
        blocks.append(R.details(R.bold(label),[R.list_block(names)]))
        for section in _quote_sections(label,names,sep="\n"):
            body+="\n\n"+section
    if rows:
        from collections import Counter
        appearances=Counter(n for _,names in rows for n in set(names))
        entry=detail("Most official XI selections",("Player","Selections"),appearances.most_common(15))
        if entry:
            blocks.append(entry[0]);body+="\n\n"+entry[1]
    if not rows:
        blocks.append(R.paragraph("No official Best XI has been recorded."))
        body+="\n\nNo official Best XI has been recorded."
    return blocks,body


def hall_card(session,series):
    titles=LS.titles(session,series)
    blocks,body=card(f"{series.name} · Hall of Fame",("Franchise","Titles"),
                     [(name,n) for name,n,_ in titles],"Official honours and recorded career leaders.")
    for label, category in (("Career runs","runs"),("Career wickets","wkts")):
        leaders=LS.all_time_leaders(session,series,category,limit=5)
        entry=detail(label,("Player","Value"),[(p.name,p.bat_runs if category=="runs" else p.bowl_wickets) for p in leaders])
        if entry:
            blocks.append(entry[0]);body+="\n\n"+entry[1]
    return blocks,body


def captains_card(session,series):
    rows=H.captains(session,series)
    return card(f"{series.name} · Player captains",("Captain","M","W","Win %"),
                [(n,p,w,f"{100*w/p:.1f}%") for n,p,w in rows],
                "Recorded match captaincy only; excludes unknown captain evidence and does not infer a captain from today's squad.")


def owners_card(session,series):
    return card(f"{series.name} · Ownership register",("Season","Franchise","Owner","Source"),
                H.ownership(session,series),
                "Stored per-season owner display names, not an immutable transfer log. Missing historical assignments are omitted; Telegram IDs are not exposed.")
