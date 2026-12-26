"""Tournament evidence boards shared by the main bot and read-only Stats HQ."""
import asyncio
import json
import logging
from collections import Counter

from database import get_session
from services import qualification_history as Q, tournament_stats_evidence as E
from services import tournament_service as TS
from services.stats_hub import book, evidence

logger = logging.getLogger(__name__)
HELP = (
    "CMU · Tournament evidence\n"
    "/tourevidence [#tournament] category\n\n"
    "positions — runs at each batting position and team XI instability\n"
    "impact — actual Impact Player runs, wickets, wins and POTM\n"
    "fights — simulated escalated verbal exchanges\n"
    "rating [max OVR] — lower-rated performers (default ≤85)\n"
    "gender — recorded male/female runs, wickets and batting SR\n"
    "hands — bowlers vs right/left-handed batters\n"
    "overs — most runs and wickets by over\n"
    "firstball — first legal ball of match, bowler's innings and spell\n"
    "toss — toss wins and losses\n"
    "manager — manager runs, wickets and wins (2+ matches, no shared-control matches)\n"
    "qualmin [neutral/strength] — lowest saved odds among eventual qualifiers\n"
    "qual [fixture ID] — saved qualification forecast\n"
    "fairplay — verified discipline, not an automatic award\n"
    "dependency Team | Player 1, Player 2 | 30 — scores at or below threshold\n"
    "investment [all/auction/draft/retained/other] — contract prices and returns\n"
    "coverage — recorded vs unknown data\n\n"
    "Use /fieldingstats for catches, drops, catch rate and costliest drop."
)
BOARD = evidence.BOARD


def _pick(session, selector):
    if selector is not None:
        return book.visible(session, selector)
    running = TS.get_active_tournaments(session)
    if len(running) == 1:
        return running[0]
    if len(running) > 1:
        raise ValueError("Choose a tournament with #ID: " + ", ".join(
            f"#{t.id} {t.name}" for t in running))
    from models import Tournament
    return book.visible_query(session).order_by(Tournament.id.desc()).first()


def render_board(data, category, total):
    rows = data["groups"]
    counts = data["counts"]
    lines = [f"Evidence: {data['covered']}/{total} eligible completed matches; missing data is not zero."]
    def ranking(title, group, metric, suffix, *, min_value=1, min_matches=0):
        listed = [r for r in rows.get(group, []) if r[metric] >= min_value and r["matches"] >= min_matches]
        lines.append("\n" + title)
        if not listed:
            lines.append("No qualifying recorded evidence.")
        for i, row in enumerate(E._figures(listed, metric), 1):
            lines.append(f"{i}. {row['name']} — {row[metric]} {suffix}")
    if category == "positions":
        for position, players in sorted(rows.items()):
            winner = E._figures(players, "runs", 1)[0]
            lines.append(f"No. {position}: {winner['name']} — {winner['runs']} runs")
        if counts:
            lines.append("\nDistinct batters tried by team (position: count)")
            for team, positions in sorted(counts.items()):
                tally = Counter(pos for pos, _ in positions)
                lines.append(f"{team}: " + " · ".join(f"{p}:{n}" for p, n in sorted(tally.items())))
    elif category == "impact":
        ranking("Runs as Impact Player", "impact", "runs", "runs")
        ranking("Wickets as Impact Player", "impact", "wickets", "wickets")
        ranking("Wins after entering as Impact Player", "impact", "wins", "wins")
        ranking("POTM as Impact Player", "impact", "potm", "awards")
        lines.append("Each ranking counts only a recorded substitute, not normal XI appearances.")
    elif category == "rating":
        ranking("Most runs", "rating", "runs", "runs")
        ranking("Most wickets", "rating", "wickets", "wickets")
    elif category == "gender":
        for row in rows.get("gender", []):
            sr = f"{100 * row['runs'] / row['balls']:.1f}" if row["balls"] else "n/a"
            lines.append(f"{row['name']}: {row['matches']} player appearances · {row['runs']} runs · {row['wickets']} wickets · SR {sr}")
        lines.append("Only explicitly catalogued male/female information; unknown entries excluded.")
    elif category == "fights":
        ranking("Most repeated simulated escalated exchanges", "fights", "matches", "exchanges")
        if counts["players"]:
            lines.append("\nMost involved cards")
            for (team, _, name), n in counts["players"].most_common(10):
                lines.append(f"{name} ({team}) — {n}")
        lines.append("These are fictional CMU gameplay incidents, not real-world player behaviour.")
    elif category == "hands":
        for group in ("RHB", "LHB"):
            ranking(f"Most wickets against {group}", group, "wickets", "wickets")
    elif category == "overs":
        numbers = sorted({int(k.split()[1]) for k in rows})
        for over in numbers:
            a = E._figures(rows.get(f"bat {over}", []), "runs", 1)
            b = E._figures(rows.get(f"bowl {over}", []), "wickets", 1)
            lines.append(f"Over {over}: " + (f"{a[0]['name']} {a[0]['runs']}r" if a else "—")
                         + " | " + (f"{b[0]['name']} {b[0]['wickets']}w" if b else "—"))
    elif category == "firstball":
        ranking("First legal ball of the match", "match", "wickets", "wickets")
        ranking("First legal ball bowled by player in an innings", "bowler", "wickets", "wickets")
        ranking("First legal ball of every bowling spell", "spell", "wickets", "wickets")
        lines.append("A new six-ball-format spell starts after a bowler skips their next ordinary bowling turn; wides/no-balls do not consume the first legal ball.")
    elif category == "toss":
        for row in E._figures(rows.get("toss", []), "wins", 40):
            lines.append(f"{row['name']} — {row['wins']} won / {row['matches']-row['wins']} lost")
    elif category == "manager":
        eligible = [r for r in rows.get("manager", []) if r["matches"] >= 2]
        for metric in ("runs", "wickets"):
            if eligible:
                best = max(eligible, key=lambda r: r[metric])
                worst = min(eligible, key=lambda r: r[metric])
                lines.append(f"{metric.title()} — highest: {best['name']} {best[metric]} ({best['matches']} matches); lowest: {worst['name']} {worst[metric]} ({worst['matches']} matches)")
        for row in E._figures(eligible, "wins", 30):
            lines.append(f"{row['name']} — {row['wins']}/{row['matches']} wins · {row['runs']}r · {row['wickets']}w")
        lines.append("Totals, not ability ratings; matches with recorded handovers are excluded for that side.")
    elif category == "coverage":
        for field in ("match_evidence", "record_detail", "match_potm", "sledging",
                      "impact", "batting_positions", "toss"):
            lines.append(f"{field.replace('_', ' ').title()}: {counts['coverage'][field]}/{total}")
    if len(lines) == 1:
        lines.append("No recorded evidence for this category.")
    return "\n".join(lines)


def _qual(session, tour, category, argument):
    if category == "qualmin":
        model = argument or "neutral"
        if model not in ("neutral", "strength"):
            raise ValueError("Choose neutral or strength.")
        rows, computed, recorded = Q.minimum_qualified(session, tour, model)
        lines = [f"Lowest saved {model} qualification estimate among eventual qualifiers",
                 f"Computed snapshots: {computed}/{recorded}. Only published qualification counts."]
        for row in rows[:30]:
            lines.append(f"{row['team']} · {row['stage']}: {row['chance']:.1f}% after M{row['fixture']} "
                         f"(range {row['lower']:.1f}–{row['upper']:.1f}%, {row['proof']})")
        if not rows:
            lines.append("No computed snapshots with a published receiving stage yet.")
        lines.append("Forecast estimates, not NRR probabilities; 0% sampled is not proof of elimination.")
        return "\n".join(lines)
    if argument and not argument.isdigit():
        raise ValueError("Supply the numeric tournament fixture ID.")
    snap = evidence.qualification_snapshot(session, tour, int(argument) if argument else None)
    if not snap:
        return "No captured forecast for this fixture/tournament. Historic odds are not invented."
    if snap.computed_at is None:
        return "Forecast inputs saved; the background worker has not calculated the estimates yet."
    data = json.loads(snap.forecast_json or "{}")
    if not data.get("available"):
        return "Uncalculated: " + str(data.get("reason") or "historical model unavailable")
    lines = [f"{data['stage']} · after fixture #{snap.fixture_id} (M{snap.fixture_no or snap.fixture_id}) · {snap.captured_at:%Y-%m-%d %H:%M} UTC",
             f"Neutral forecast · {data['samples']:,} samples"]
    forecast = data["models"]["neutral"]
    for row in sorted(forecast["teams"], key=lambda t: -t["cutoffs"][0]["chance"]):
        entries = " · ".join(f"{entry['label']}: {entry['chance']:.1f}%" for entry in row["cutoffs"])
        lines.append(f"{data['teams'].get(str(row['id']))}: {entries}")
    lines.append(forecast["nrr_note"])
    return "\n".join(lines)


def _fairplay(session, tour):
    rows = evidence.fairplay_rows(session, tour)
    if not rows:
        return "No recorded daily discipline obligations. No automatic Fair Play award can be inferred."
    lines = ["Fair Play · Verified daily discipline", "Confirmed breaches / recorded days; unresolved days not counted as breaches."]
    for team, c in rows:
        lines.append(f"{team} — {c['confirmed']}/{c['recorded']} · completed {c['completed']} · excused {c['excused']} · other {c['other']}")
    lines.append("Not an automatic award: a fair-play scoring policy and administrator approval are required.")
    return "\n".join(lines)


def report(selector, category, argument):
    with get_session() as session:
        tour = _pick(session, selector)
        if not tour:
            return "No visible tournament. Specify #ID."
        title = f"{tour.name} · #{tour.id}\n\n"
        if category in ("qual", "qualmin"):
            return title + _qual(session, tour, category, argument)
        if category == "fairplay":
            return title + _fairplay(session, tour)
        if category == "investment":
            data = evidence.report(session, tour, category, source=argument.lower() or "all")
            rows = ["Auction & draft investment · " + data["source"].title()]
            if "covered" in data:
                rows.append(f"Scorecards: {data['covered']}/{data['total']} eligible matches")
            rows.extend(f"{k}: {v}" for k, v in data.get("summary", {}).items())
            for table in data["tables"]:
                rows.append("\n" + table["title"])
                if not table["rows"]:
                    rows.append("No qualifying recorded evidence.")
                    continue
                rows.append(" | ".join(table["columns"]))
                for row in table["rows"][:5]:
                    rows.append(" | ".join("—" if value is None else str(value) for value in row))
            rows += ["", data["note"], "Open Stats HQ for the full leaderboards (up to 30 entries)."]
            return title + "\n".join(rows)
        cards, total = evidence.cards(session, tour, category)
        if category == "dependency":
            parts = [p.strip() for p in argument.split("|")]
            if len(parts) != 3 or not parts[2].isdigit():
                raise ValueError("Use dependency Team | Player 1, Player 2 | 30")
            from models import TournamentTeam
            teams = [t.name for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)
                     if E._key(parts[0]) in (E._key(t.name), E._key(t.short_name))]
            if len(teams) != 1:
                raise ValueError("Select one exact team name or short code.")
            names = [name.strip() for name in parts[1].split(",") if name.strip()]
            if len(names) < 1:
                raise ValueError("Name at least one player.")
            wins, losses, ties, unknown = E.dependency(cards, teams[0], names, int(parts[2]))
            lines = [f"{teams[0]} when all of {', '.join(names)} scored {parts[2]} or less",
                     f"{len(wins)} wins / {len(losses)} losses / {len(ties)} ties; {unknown} matches without matching batting evidence.",
                     "Scores follow the player order above."]
            for label, results in (("Win", wins), ("Loss", losses), ("Tie", ties)):
                for number, runs in results:
                    lines.append(f"M{number} · {label} · " + " / ".join(str(r) for r in runs))
            return title + "\n".join(lines)
        if category not in BOARD:
            return HELP
        if category == "rating" and argument and (not argument.isdigit() or not 1 <= int(argument) <= 100):
            raise ValueError("Rating limit must be 1–100.")
        data = E.summarize(cards, category, rating_limit=int(argument) if category == "rating" and argument else 85)
        return title + render_board(data, category, total)


async def tourevidence_handler(update, context):
    from services.stats_hub.delivery import current_button
    from telegram import InlineKeyboardMarkup
    button = current_button()
    markup = InlineKeyboardMarkup([[button]]) if button else None
    args = list(context.args or [])
    selector = None
    if args and args[0].startswith("#"):
        raw = args.pop(0)[1:]
        if not raw.isdigit():
            await update.effective_message.reply_text("Use a numerical tournament #ID.")
            return
        selector = int(raw)
    if not args:
        await update.effective_message.reply_text(HELP, reply_markup=markup)
        return
    try:
        text = await asyncio.to_thread(report, selector, args[0].lower(), " ".join(args[1:]))
    except ValueError as exc:
        text = str(exc)
    except Exception:
        logger.exception("Tournament evidence report failed")
        text = "Could not read the recorded evidence. Please try again."
    # Plain text, with bounded Telegram message chunks.
    chunk = ""
    for line in text.splitlines():
        if len(chunk) + len(line) > 3800:
            await update.effective_message.reply_text(chunk)
            chunk = ""
        chunk += line + "\n"
    if chunk:
        await update.effective_message.reply_text(chunk, reply_markup=markup)
