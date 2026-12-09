"""Tournament Director facts and scheduled newsroom integration.

The main bot only schedules optional editorial work after committed lifecycle
events. The existing commentary worker performs periodic discovery and news
publication. All metrics, outcomes and honours come from official services.
"""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import logging
import time

from services import tournament_director as D, commentary_ai as queue

logger = logging.getLogger(__name__)
NEWS_KINDS = {"news": "tournament_digest", "weekly": "tournament_weekly",
              "awards": "tournament_season_awards", "documentary": "tournament_documentary"}


def _confirmed(db, tid):
    from models import TournamentMatch as M
    return (db.query(M).filter(M.tournament_id == tid, M.team1_id.isnot(None),
                               M.team2_id.isnot(None), M.status.in_(("scheduled", "live", "completed")))
            .order_by(M.completed_at, M.id).all())


def _complete(fixtures):
    # A missing completion timestamp cannot establish chronology. Count it
    # for official progress, but do not build a chronological digest from it.
    return sorted((f for f in fixtures if f.status == "completed"),
                  key=lambda f: (f.completed_at.isoformat() if f.completed_at else "", f.id))


def _names(db, tid):
    from models import TournamentTeam
    return {t.id: t.name for t in db.query(TournamentTeam).filter_by(tournament_id=tid)}


def _result(f, names):
    a, b = names.get(f.team1_id, "Unknown team"), names.get(f.team2_id, "Unknown team")
    result = f.result_text
    if not result:
        if f.result_type == "no_result":
            result = "No result"
        elif f.winner_team_id in (f.team1_id, f.team2_id):
            result = names.get(f.winner_team_id, "Winner") + " won"
        elif f.result_type == "tie":
            result = "Tie"
        else:
            result = "Recorded result; margin unavailable"
    return f"{a} v {b}: {result}" + (" (administratively simulated)" if f.is_simulated else "")


def _verified(db, tid, mid, status):
    from models import Match, Tournament, TournamentMatch
    tour = db.get(Tournament, tid)
    match = db.get(Match, mid)
    fixture = db.query(TournamentMatch).filter_by(tournament_id=tid, match_id=mid).one_or_none()
    if (tour is None or match is None or match.tournament_id != tid or fixture is None
            or fixture.status != status or fixture.is_simulated
            or fixture.team1_id is None or fixture.team2_id is None
            or fixture.team1_id == fixture.team2_id):
        return None, None
    return tour, fixture


def _form(fixtures, team):
    rows = [f for f in fixtures if team in (f.team1_id, f.team2_id)
            and f.status == "completed" and not f.is_simulated and f.completed_at is not None][-5:]
    return ["W" if f.winner_team_id == team else
            "L" if f.winner_team_id in (f.team1_id, f.team2_id) else
            "NR" if f.result_type == "no_result" else
            "T" if f.result_type == "tie" else "?" for f in rows]


def preview(tid, mid):
    if not D.enabled():
        return None
    from database import get_session
    from services import franchise_rivalry as rivalry
    db = get_session()
    try:
        tour, fixture = _verified(db, tid, mid, "live")
        status = D.scope_status(tour)
        if status != "active":
            logger.info("Tournament preview skipped: match=%s is not bound to a selected active fixture", mid)
            return None
        # Registry failure must not hide an otherwise valid local preview.
        if not D.remember(tid, status):
            logger.warning("Tournament preview match=%s: AI queue unavailable; using local facts", mid)
        names = _names(db, tid)
        a, b = names.get(fixture.team1_id), names.get(fixture.team2_id)
        if not a or not b:
            return None
        prior = _complete(_confirmed(db, tid))
        facts = [f"{tour.name}: {a} v {b}."]
        for team in (fixture.team1_id, fixture.team2_id):
            form = _form(prior, team)
            if form:
                facts.append(f"{names[team]} — last {len(form)} recorded results, oldest first: {' '.join(form)}.")
        if fixture.venue:
            facts.append(f"Venue: {fixture.venue}.")
        if fixture.pitch_type:
            facts.append(f"Scheduled pitch: {fixture.pitch_type}.")
        try:
            if (tour.kind or "challenge") == "challenge":
                h = rivalry.compare(db, tour, a, b)
                if h["played"]:
                    facts.append(f"Rivalry — {h['team_a']} {h['wins_a']} wins, {h['team_b']} {h['wins_b']} wins; "
                                 f"{h['ties']} ties, {h['no_results']} no results across linked records "
                                 f"({h['simulated']} simulated).")
                    if h["recent"]:
                        m = h["recent"][0]
                        outcome = m.get("winner") or m["result"]
                        facts.append(f"Latest recorded meeting: {m['season']} — {outcome}.")
        except Exception:
            logger.debug("Rivalry evidence unavailable", exc_info=True)
        from services.tournament_editorial_evidence import recent_performers
        # Current stage table is authoritative; avoid re-running qualification scenarios at launch.
        try:
            from services import qualification_race as Q
            data=Q.snapshot(db,tour)
            for row in data.get("table",[]):
                if row["id"] in (fixture.team1_id,fixture.team2_id):
                    facts.append(f"Current {data['stage']} standings: {row['name']} rank {row['rank']}, {row['points']} points, NRR {row['nrr']:.3f}, {row['remaining']} fixtures remaining.")
        except Exception:
            logger.debug("Preview standings unavailable",exc_info=True)
        for team in (fixture.team1_id,fixture.team2_id):
            games=[f for f in prior if team in (f.team1_id,f.team2_id) and not f.is_simulated][-5:]
            # Selected fixtures include opponents, not a private squad or a predicted XI.
            facts.extend(recent_performers(games,max_rows=6))
        return D.article(f"Match preview · {a} v {b}", facts)
    finally:
        db.close()


def review(tid, mid, moments):
    if not D.enabled():
        return None
    from database import get_session
    db = get_session()
    try:
        tour, fixture = _verified(db, tid, mid, "completed")
        status = D.scope_status(tour, known=tid in D.ids())
        if status == "disabled":
            return None
        if not D.remember(tid, status):
            logger.warning("Tournament review match=%s: AI queue unavailable; using local facts", mid)
        facts = [_result(fixture, _names(db, tid))]
        from services.tournament_editorial_evidence import match_facts
        facts.extend(match_facts(fixture))
        if fixture.pitch_type:
            facts.append(f"Recorded pitch: {fixture.pitch_type}.")
        if fixture.venue:
            facts.append(f"Recorded venue: {fixture.venue}.")
        for m in moments[:12]:
            if isinstance(m, dict) and m.get("text"):
                facts.append(f"Innings {m['inn']}, over {m['over']}: {m['text']}")
        return D.article("Post-match analysis · " + tour.name, facts)
    finally:
        db.close()


def checkpoint(count, baseline):
    """Newest five-fixture checkpoint; no historical standings backfill."""
    value = count // 5 * 5
    return value if value > baseline and value >= 5 else None


def baseline(tour_name, count):
    # User's supplied Season 6 checkpoint, not a live-data assertion.
    if " ".join(str(tour_name).upper().split()) == "CMU LEAGUE SEASON 6" and count >= 85:
        return 85
    return count // 5 * 5


def _news_baseline(tid, name, count):
    with closing(queue._connect(queue._path())) as db, db:
        db.execute("INSERT OR IGNORE INTO director_progress(tournament_id,baseline) VALUES(?,?)",
                   (tid, baseline(name, count)))
        return db.execute("SELECT baseline FROM director_progress WHERE tournament_id=?", (tid,)).fetchone()[0]


def qualification_facts(db, tour, count):
    from services import qualification_race as Q
    data = Q.snapshot(db, tour)
    if not data.get("available") or not data.get("cutoffs"):
        return ["Qualification: no supported cutoff is currently published."]
    facts = []
    table = data["table"]
    for label, cut in data["cutoffs"][:2]:
        selected = [r for r in table if max(1, cut-1) <= r["rank"] <= cut+1]
        for team in selected:
            detail = Q.detail(data, team["id"])
            row = next((x for x in detail["cutoffs"] if x["label"] == label), None)
            if row:
                text = (f"Qualification ({data['stage']}, {count} completed) — {team['name']}: {label}: {row['status']}; "
                        f"rank {team['rank']}, {team['points']} points, NRR {team['nrr']:.3f}, {team['remaining']} left")
                if row.get("best") is not None:
                    text += f"; rank bounds {row['best']}–{row['worst']}"
                if row.get("wins") is not None and row["wins"] > 0:
                    text += f"; {row['wins']} wins guarantee cutoff"
                facts.append(text + ".")
    facts.append("Equal points may need official NRR or configured tiebreakers; unknown future scorecards remain unresolved.")
    return facts


def power_facts(completed, names, count):
    # A transparent form index, not a predicted strength or official standings.
    ranked = []
    for tid, name in names.items():
        form = [x for x in _form(completed, tid) if x in ("W", "L", "T")]
        if len(form) >= 3:
            ranked.append((form.count("W") / len(form), name, form))
    ranked.sort(key=lambda x: (-x[0], x[1]))
    facts = []
    for score, name, form in ranked:
        rank = 1 + sum(x[0] > score for x in ranked)
        facts.append(f"Form power ranking at {count} completed — #{rank} {name}: "
                     f"{form.count('W')}/{len(form)} wins in recent recorded decisions "
                     "(up to five, minimum three; no-results excluded).")
    return facts


def weekly_facts(completed, now):
    # Previous closed UTC calendar week, not an arbitrary five-match period.
    today = now.date()
    end = datetime.combine(today - timedelta(days=today.weekday()), datetime.min.time())
    start = end - timedelta(days=7)
    games = [f for f in completed if f.completed_at is not None and not f.is_simulated
             and start <= f.completed_at.replace(tzinfo=None) < end]
    totals = defaultdict(lambda: [0, 0])
    covered = 0
    for f in games:
        try:
            lines = json.loads(f.scorecard_json or "[]")
        except (ValueError, TypeError):
            continue
        if not isinstance(lines, list):
            continue
        seen = set()
        observed = False
        for line in lines:
            if not isinstance(line, dict) or not line.get("name") or not line.get("team_name"):
                continue
            key = (str(line["name"]), str(line["team_name"]))
            if key in seen:
                continue
            seen.add(key)
            for i, metric in enumerate(("bat_runs", "bowl_wickets")):
                n = line.get(metric)
                if type(n) is int and n >= 0:
                    totals[key][i] += n
                    observed = True
        covered += int(observed)
    facts = [f"Week {start.date()} to {(end - timedelta(days=1)).date()} UTC: "
             f"{covered}/{len(games)} recorded match scorecards with usable player evidence."]
    for index, metric in enumerate(("runs", "wickets")):
        best = max((v[index] for v in totals.values()), default=0)
        if best:
            for (name, team), v in sorted(totals.items()):
                if v[index] == best:
                    facts.append(f"Weekly {metric} leader (recorded evidence): {name}, {team} — {best} {metric}.")
    return start.date().isoformat(), facts if len(facts) > 1 else []


def award_facts(db, tour):
    from models import TournamentHonour
    rows = db.query(TournamentHonour).filter_by(tournament_id=tour.id).all()
    facts = []
    for row in sorted(rows, key=lambda x: (x.award, x.player_name or "", x.team_name or "")):
        winner = ", ".join(x for x in (row.player_name, row.team_name) if x)
        if not winner:
            continue
        value = f" — recorded criterion/value: {row.value}" if row.value else " — criterion value unavailable"
        facts.append(f"Official {row.award.replace('_',' ')}: {winner}{value}.")
    return facts


def _already(tid, kind, event):
    with closing(queue._connect(queue._path())) as db:
        return db.execute("SELECT 1 FROM director_jobs WHERE key=?",
                          (D.stable_key(tid, kind, event),)).fetchone() is not None


def _collect(db, tour, enabled_news):
    tid = tour.id
    fixtures = _confirmed(db, tid)
    completed = _complete(fixtures)
    count = len(completed)
    names = _names(db, tid)
    if "tournament_digest" in enabled_news:
        base = _news_baseline(tid, tour.name, count)
        # Recover missed editions chronologically, at most one per scan.
        point = next((p for p in range(base + 5, count + 1, 5)
                      if not _already(tid, "news", p)), None)
        if point and all(f.completed_at is not None for f in completed):
            # Result stories refer to the exact latest completed checkpoint.
            # Qualification and form facts explicitly refer to the current
            # observed revision, not a reconstructed historical table.
            facts = [f"{point} confirmed fixtures completed at this checkpoint; "
                     f"{count} of {len(fixtures)} confirmed fixtures now completed in the tournament."]
            facts.extend(_result(f, names) for f in completed[point-5:point])
            facts.extend(qualification_facts(db, tour, count))
            facts.extend(power_facts(completed, names, count))
            from services.tournament_editorial_evidence import recent_performers
            facts.extend(recent_performers(completed[point-5:point],max_rows=10))
            for f in sorted((f for f in fixtures if f.status=="scheduled"),key=lambda f:(f.match_no,f.id))[:5]:
                facts.append(f"Upcoming confirmed fixture {f.match_no}: {names.get(f.team1_id,'Unknown')} v {names.get(f.team2_id,'Unknown')}.")
            D.enqueue(tid, "news", point, D.article(f"{tour.name} · Fixture {point} newsroom", facts))
    if "tournament_weekly" in enabled_news:
        week, facts = weekly_facts(completed, datetime.now(timezone.utc))
        if facts and not _already(tid, "weekly", week):
            D.enqueue(tid, "weekly", week, D.article(f"{tour.name} · Players of the week", facts))
    if tour.status != "completed":
        return
    awards = award_facts(db, tour)
    # Wait until official awards exist; never decide winners using AI.
    if awards and "tournament_season_awards" in enabled_news and not _already(tid, "awards", "final"):
        D.enqueue(tid, "awards", "final", D.article(f"{tour.name} · Official season awards", awards))
    if awards and "tournament_documentary" in enabled_news and not _already(tid, "documentary", "final"):
        facts = [f"Season finished with {count} confirmed completed fixtures."]
        facts.extend(awards)
        from services.tournament_editorial_evidence import recent_performers
        facts.extend(recent_performers(completed,max_rows=12))
        # Summarize the entire observed season by stage, rather than only sampling
        # isolated highlights. Administrative simulations remain part of results.
        stages=defaultdict(list)
        for f in completed:
            stages[str(f.stage or "league")].append(f)
        for stage,games in stages.items():
            facts.append(f"Season stage {stage}: {len(games)} completed fixtures, {sum(bool(f.is_simulated) for f in games)} administrative simulations.")
            for team,name in names.items():
                played=[f for f in games if team in (f.team1_id,f.team2_id)]
                if played:
                    wins=sum(f.winner_team_id==team for f in played)
                    facts.append(f"{stage} team record: {name}, {wins} wins from {len(played)} completed fixtures.")
        if completed and all(f.completed_at is not None for f in completed):
            # Chronological chapter samples: first, quarter, midpoint, final.
            indices = sorted({0, (count-1)//4, (count-1)//2, 3*(count-1)//4, count-1})
            facts.extend(f"Season chapter {i+1}/{count}: {_result(completed[i], names)}"
                         for i in indices)
        D.enqueue(tid, "documentary", "final", D.article(f"{tour.name} · Season chronicle", facts))


def _publish():
    from database import get_session
    from models import NewsArticle
    from services import news_service as N
    path = queue._path()
    with closing(queue._connect(path)) as local:
        pending = local.execute("""SELECT key,tournament_id,kind,payload,status,selection FROM director_jobs
            WHERE published=0 AND kind IN ('news','weekly','awards','documentary')
            AND status IN ('done','failed','expired') ORDER BY created LIMIT 5""").fetchall()
    for key, tid, kind, raw, status, selection in pending:
        if not D.allowed(tid):
            continue
        payload = json.loads(raw)
        value = json.loads(selection) if selection and status == "done" else None
        if not D.valid_payload(kind, payload):
            continue
        from services import tournament_editorial as E
        generated = E.valid(kind, payload, value)
        label = "AI-written analysis of recorded CMU simulation evidence" if generated else "Recorded statistical summary"
        body = label + "\n\n" + "\n\n".join(D.render(kind, payload, value))
        headline = value["headline"] if generated else payload["title"]
        db = get_session()
        try:
            existing = db.query(NewsArticle.id).filter_by(dedupe_key=key).first()
            if existing is None and NEWS_KINDS[kind] not in N.settings(db)["auto_kinds"]:
                with closing(queue._connect(path)) as local, local:
                    local.execute("UPDATE director_jobs SET published=-1 WHERE key=?", (key,))
                continue
            if existing is None:
                article = N.auto_story(db, NEWS_KINDS[kind], key, headline, body,
                                       kicker="CMU TOURNAMENT INTELLIGENCE")
                if article is None:
                    db.rollback()
                    continue
                db.commit()
            with closing(queue._connect(path)) as local, local:
                local.execute("UPDATE director_jobs SET published=1 WHERE key=?", (key,))
        except Exception:
            db.rollback()
            logger.warning("Director news publication unavailable", exc_info=True)
        finally:
            db.close()


def discover(db):
    """Discover selected active/paused official competitions, plus known finals."""
    from models import Tournament
    from sqlalchemy import and_, or_
    known = D.ids()
    query = db.query(Tournament).filter(or_(
        and_(Tournament.is_active.is_(True), Tournament.status.in_(("active", "paused"))),
        Tournament.id.in_(known)))
    seen = set()
    selected = []
    for tour in query:
        seen.add(tour.id)
        status = D.scope_status(tour, known=tour.id in known)
        if D.remember(tour.id, status):
            selected.append(tour.id)
    for tid in known - seen:
        D.remember(tid, "disabled")
    return sorted(selected)


def scan():
    """Only the existing worker invokes this, never a gameplay handler."""
    if not D.enabled():
        return
    from database import get_session
    from models import Tournament
    from services import news_service as N
    from services import tournament_commentary as T
    db = get_session()
    try:
        selected = discover(db)
    finally:
        db.close()
    with closing(queue._connect(queue._path())) as local:
        can_generate = D.usage(local) + D.RESERVE <= T.budget()
    for tid in selected if can_generate else ():
        db = get_session()
        try:
            tour = db.get(Tournament, tid)
            if tour is not None and D.scope_status(tour, known=True) != "disabled":
                # Once final articles have queued, avoid repeated archived work.
                if tour.status == "completed" and all(_already(tid, kind, "final") for kind in ("awards", "documentary")):
                    continue
                _collect(db, tour, N.settings(db)["auto_kinds"])
        except Exception:
            logger.warning("Director tournament snapshot unavailable", exc_info=True)
        finally:
            db.close()
    _publish()


def latest_qualification(tid):
    """Cache-only last digest insight, explicitly not a fresh forecast."""
    if not D.allowed(tid):
        return []
    try:
        with closing(queue._connect(queue._path())) as db:
            row = db.execute("""SELECT payload,selection FROM director_jobs WHERE tournament_id=?
                AND kind='news' AND status='done' ORDER BY created DESC LIMIT 1""", (tid,)).fetchone()
        if row:
            payload, value = json.loads(row[0]), json.loads(row[1])
            from services import tournament_editorial as E
            if E.valid("news", payload, value):
                facts = [f for f in payload["facts"] if f.startswith(("Qualification", "Equal points"))]
                return ["AI interpretation · latest five-fixture checkpoint", value["sections"][1]["text"], *facts[:5]]
            if D.valid_selection("news", payload, value):
                return [x for x in D.render("news", payload, value)
                        if x.startswith(("Qualification", "Equal points"))][:7]
    except Exception:
        logger.debug("Cached qualification unavailable", exc_info=True)
    return []
