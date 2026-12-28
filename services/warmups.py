"""Warm-up matches: one friendly for every team before the tournament starts.

They are real matches between the tournament's teams, with their saved Playing XI,
captain, coaches and home pitch, and they count for nothing: no points, no stats,
no coins or fines, no injuries, no money, and the pitch isn't worn. To keep it
that way they are in a table of their own, and the match itself isn't marked as a
tournament match, so nothing that adds up the tournament ever sees one.

An admin draws them on the website (Match days). With an odd number of teams one
team plays twice. They are started like a tournament match, with the word warmup after the command (``handlers.warmups``).
"""
from datetime import datetime
from html import escape
import logging
import random

from sqlalchemy import or_

from models import Match, Tournament, TournamentMatch, TournamentTeam, TournamentWarmup as W

logger = logging.getLogger(__name__)
KEY = "warmup"          # on the draft and on the match state
OVER = ("completed", "abandoned", "cancelled", "expired", "forfeit")


class Refused(ValueError):
    """Why it can't be done, in words for whoever asked."""


def rows(session, tour_id):
    return session.query(W).filter_by(tournament_id=int(tour_id)).order_by(W.no, W.id).all()


def teams_of(session, tour_id):
    return {t.id: t for t in session.query(TournamentTeam).filter_by(tournament_id=int(tour_id))}


def heal(session, tour_id=None):
    """A match that ended without a result can be played again. Caller commits."""
    stuck = session.query(W).filter(W.status == "live")
    if tour_id is not None:
        stuck = stuck.filter(W.tournament_id == int(tour_id))
    gone = [w.id for w in stuck for m in [w.match_id and session.get(Match, w.match_id)] if not m or (m.status or "") in OVER]
    if gone:
        session.query(W).filter(W.id.in_(gone), W.status == "live").update({W.status: "scheduled", W.match_id: None}, synchronize_session="fetch")
    return len(gone)


# ── The draw ─────────────────────────────────────────────────────────

def pairs(ids, rng=random):
    """``[(home, away)]``: everybody once, and one of them twice when the number is odd."""
    ids = list(dict.fromkeys(ids))
    if len(ids) < 2:
        raise Refused("At least two teams are needed.")
    rng.shuffle(ids)
    out = list(zip(ids[::2], ids[1::2]))
    if len(ids) % 2:            # the one left over meets a team that played away, so that one is at home now
        out.append((rng.choice([away for _home, away in out]), ids[-1]))
    return out


def draw(session, tour, rng=random):
    """Draw them all again. Not once one has been played or is on. Caller commits."""
    if tour.kind == "letsplay" or not tour.league_id:
        raise Refused("Warm-up matches are for Challenge League tournaments.")
    if tour.status in ("completed", "cancelled"):
        raise Refused(f"This tournament is {tour.status}.")
    session.query(Tournament.id).filter_by(id=tour.id).with_for_update().first()
    heal(session, tour.id)
    if any(w.status != "scheduled" for w in rows(session, tour.id)):
        raise Refused("A warm-up match has started or is finished. Remove the warm-up matches first to draw them again.")
    teams = {i: t for i, t in teams_of(session, tour.id).items() if t.challenge_team_id}
    drawn = pairs(sorted(teams), rng)
    clear(session, tour)
    for no, (home, away) in enumerate(drawn, 1):
        session.add(W(tournament_id=tour.id, no=no, team1_id=home, team2_id=away, home_team_id=home, status="scheduled"))
    session.flush()
    return rows(session, tour.id)


def clear(session, tour):
    """Take them all away. A match that is on goes on, and is then just a friendly. Caller commits."""
    return session.query(W).filter_by(tournament_id=tour.id).delete(synchronize_session="fetch")


def again(session, tour, warmup_id):
    """Take a result back so it can be played once more. Caller commits."""
    w = session.get(W, int(warmup_id or 0))
    if w is None or w.tournament_id != tour.id or w.status != "completed":
        raise Refused("Only a finished warm-up match can be played again.")
    if w.home_team_id == w.team2_id:        # the side that batted first was put in front
        w.team1_id, w.team2_id = w.team2_id, w.team1_id
    w.status, w.match_id, w.winner_team_id, w.result_text, w.completed_at = "scheduled", None, None, None, None
    w.inn1_runs = w.inn1_wickets = w.inn1_balls = w.inn2_runs = w.inn2_wickets = w.inn2_balls = None
    return w


# ── Playing one ──────────────────────────────────────────────────────

def conditions(session, tour, home):
    """``(pitch, ground, stadium)``: one of the home team's own pitches as it is now. Nothing is written down."""
    from services import home_ground as hg, tournament_stadiums as grounds
    from services.league_schedule_service import FIXTURE_PITCHES
    ground = None
    if hg.on(tour) and hg.drafted(session, tour) not in ("live", "paused"):
        ground = hg._as_dict(home, hg.freshest(hg.pitches(session, tour, home)))
    pitch = ground["type"] if ground else home.home_pitch if home.home_pitch in FIXTURE_PITCHES else random.choice(FIXTURE_PITCHES)
    own = grounds.resolve(home.home_stadium) if home.home_stadium else None
    neutral = [n for n in map(grounds.resolve, grounds.tour_stadiums(tour)) if n]
    return pitch, ground, own or (random.choice(neutral) if neutral else None)


def tag_for(session, w):
    """What the draft and the match carry along."""
    tour, teams = session.get(Tournament, w.tournament_id), teams_of(session, w.tournament_id)
    home, away = teams.get(w.home_team_id), teams.get(w.team1_id if w.home_team_id == w.team2_id else w.team2_id)
    if home is None or away is None or not home.challenge_team_id or not away.challenge_team_id:
        raise Refused("One of the teams isn't in the tournament any more.")
    pitch, ground, stadium = conditions(session, tour, home)
    return dict(id=w.id, no=w.no, tournament_id=tour.id, season=tour.season_number, name=f"{tour.name} · Warm-up match {w.no}", pitch=pitch, ground=ground,
                stadium=stadium, day_night=random.choice(("Day", "Night")), sides=[home.id, away.id], names=[home.name, away.name])


def bind(session, tag, match):
    """This match plays it now, in the transaction that makes the match."""
    done = session.query(W).filter(W.id == tag["id"], W.status == "scheduled").update({W.status: "live", W.match_id: match.id}, synchronize_session="fetch")
    if not done:
        raise Refused("This warm-up match has been started, played or removed. See /warmup.")


def release(session, warmup_id, match_id):
    """The match never got going. It can be started again."""
    return session.query(W).filter_by(id=warmup_id, match_id=match_id, status="live").update({W.status: "scheduled", W.match_id: None}, synchronize_session="fetch")


def unrank(state, tag):
    """The match keeps the teams, captains, coaches and look of the tournament, and belongs to none.

    ``stats_disabled`` and ``unranked`` are what every stat, reward and record already obeys.
    """
    state[KEY] = dict(tag)
    state.update(tournament_id=None, reserved_fixture_id=None, tournament_team_by_user={}, stats_disabled=True, unranked=True,
                 mid_match_injury_chance=0, tournament_name=tag["name"])
    state.pop("tournament_season_number", None)
    state.pop("_planned_super_overs", None)
    state.pop("_planned_winner_user_id", None)


def look(state):
    """The tournament whose pictures a match uses: the one it is in, or warms up for."""
    return (state or {}).get("tournament_id") or ((state or {}).get(KEY) or {}).get("tournament_id")


def label(state):
    """"Warm-up 3" for its pictures, or None for any other match."""
    tag = (state or {}).get(KEY) or {}
    return f"Warm-up {tag['no']}" if tag.get("no") else None


def record(session, state, *, winner_user_id=None, super_over=False):
    """Write the score down here, and nowhere else. The row, or None when this match no longer plays it."""
    tag = state.get(KEY) or {}
    w = session.get(W, int(tag.get("id") or 0), with_for_update=True, populate_existing=True)
    if w is None or w.status == "completed" or w.match_id not in (None, state.get("match_id")):
        return None
    from services import cipl_match
    from services.tournament_service import _legal_balls
    by_user = {int(uid): team for uid, team in (tag.get("by_user") or {}).items()}
    first, second = by_user.get(int(state.get("inn1_bat_team_id") or 0)), by_user.get(int(state.get("bat_team_id") or 0))
    if {first, second} == {w.team1_id, w.team2_id}:
        w.team1_id, w.team2_id = first, second
    w.inn1_runs, w.inn1_wickets = int(state.get("inn1_runs") or 0), int(state.get("inn1_wickets") or 0)
    w.inn2_runs, w.inn2_wickets = int(state.get("total_runs") or 0), int(state.get("total_wickets") or 0)
    w.inn1_balls = int(state["inn1_balls"]) if state.get("inn1_balls") is not None else _legal_balls(state.get("inn1_bowl_stats") or state.get("inn1_bat_stats"))
    w.inn2_balls = cipl_match.balls_bowled(state)
    w.winner_team_id = by_user.get(int(winner_user_id)) if winner_user_id else None
    winner = session.get(TournamentTeam, w.winner_team_id) if w.winner_team_id else None
    runs, left = w.inn1_runs - w.inn2_runs, 10 - w.inn2_wickets
    how = ("in a Super Over" if super_over or not runs else f"by {runs} run{'s' if runs != 1 else ''}" if runs > 0 else f"by {left} wicket{'s' if left != 1 else ''}")
    w.result_text = f"{winner.name} won {how}" if winner else "Match tied"
    w.status, w.match_id, w.completed_at = "completed", state.get("match_id"), datetime.utcnow()
    session.flush()
    return w


def news(w):
    return f"🔥 <b>Warm-up match {w.no} is done.</b> Nothing of it counts for the tournament." if w else ""


# ── Showing them ─────────────────────────────────────────────────────

def begun(session, tour_id):
    """The tournament itself is under way, so nobody needs to be told about warm-ups."""
    return session.query(TournamentMatch.id).filter(TournamentMatch.tournament_id == int(tour_id), TournamentMatch.status.in_(("live", "completed"))).first() is not None


def _score(runs, wickets, balls):
    return None if runs is None else f"{runs}/{wickets} ({(balls or 0) // 6}.{(balls or 0) % 6})"


def listing(session, tour):
    """For Stats HQ, which only reads. Empty once the tournament is under way."""
    if begun(session, tour.id):
        return []
    teams = teams_of(session, tour.id)
    return [dict(id=w.id, match_no=w.no, stage="warmup", stage_label=f"Warm-up {w.no}", team1=dict(id=w.team1_id, name=teams[w.team1_id].name), team2=dict(id=w.team2_id, name=teams[w.team2_id].name), home_team_id=w.home_team_id,
                 venue=teams[w.home_team_id].home_stadium if w.home_team_id in teams else None, status=w.status, winner_team_id=w.winner_team_id, result_text=w.result_text,
                 score1=_score(w.inn1_runs, w.inn1_wickets, w.inn1_balls), score2=_score(w.inn2_runs, w.inn2_wickets, w.inn2_balls))
            for w in rows(session, tour.id) if w.team1_id in teams and w.team2_id in teams]


def line(w, teams):
    side = lambda tid: escape(teams[tid].name if tid in teams else "?") + (" 🏠" if tid == w.home_team_id else " ✈️")
    text = f"<b>W{w.no}</b> {side(w.team1_id)} vs {side(w.team2_id)}"
    if w.status == "completed":
        score = lambda r, k: f"{r}/{k}" if k is not None and k < 10 else f"{r}"
        return f"{text}\n     ✅ {score(w.inn1_runs, w.inn1_wickets)} v {score(w.inn2_runs, w.inn2_wickets)}, {escape(w.result_text or '')}"
    return text + ("\n     🔴 being played" if w.status == "live" else "")


RULES = "They count for nothing: no points, no stats, no coins, no injuries, no club money. Play them to try your Playing XI, coaches and pitch."


def words(session, tour):
    teams = teams_of(session, tour.id)
    return (f"🔥 <b>Warm-up matches</b> · {escape(tour.name or 'Tournament')}\n\n" + "\n".join(line(w, teams) for w in rows(session, tour.id))
            + f"\n\n🏠 at home · ✈️ away\n<i>{RULES}</i>")


def picture(session, tour):
    """All of them in the look of the tournament's day pictures, or None."""
    from services.s7 import day
    return day.warmups(session, tour, rows(session, tour.id), teams_of(session, tour.id))


def how(session, tour):
    """What to send as a reply to the other owner."""
    from services.tournament_service import start_command
    command = start_command(session, tour)
    return f"<code>/{command} warmup</code>" if command else "<code>/warmup</code>"


def ask_to_post(session, tour):
    """The bot posts them in the group and writes to the owners within two minutes. Caller commits."""
    if not tour.news_chat:
        raise Refused("Choose the channel or group for the tournament's news first.")
    if not session.query(W).filter_by(tournament_id=tour.id).update({W.post: True}, synchronize_session="fetch"):
        raise Refused("Draw the warm-up matches first.")


def posts(session, tour):
    """What an admin asked to send. ``services.tournament_watch`` sends it; the caller commits."""
    if not session.query(W.id).filter_by(tournament_id=tour.id, post=True).first():
        return []
    from services.tournament_service import team_member_ids
    from services.tournament_watch import Post
    teams, mine, play = teams_of(session, tour.id), {}, how(session, tour)
    for w in rows(session, tour.id):
        w.post = False
        for own, other in ((w.team1_id, w.team2_id), (w.team2_id, w.team1_id)):
            if w.status == "scheduled" and own in teams and other in teams:
                for person in team_member_ids(teams[own]):
                    mine.setdefault(person, []).append(f"<b>{escape(teams[own].name)}</b> v {escape(teams[other].name)}, {'at home 🏠' if own == w.home_team_id else 'away ✈️'}")
    dms = [(person, "🔥 <b>Your warm-up match" + ("es" if len(own) > 1 else "") + f"</b> · {escape(tour.name or '')}\n" + "\n".join(own)
            + f"\n\nIn the tournament group, reply to the other owner with {play}.\n<i>{RULES}</i>") for person, own in mine.items()]
    try:
        drawn = picture(session, tour)
    except Exception:
        logger.exception("The warm-up picture failed for tournament %s", tour.id)
        drawn = None
    words_ = f"To play: in the group, reply to the other owner with {play}."
    text = f"🔥 <b>Warm-up matches</b> · {escape(tour.name or 'Tournament')}\n{words_}\n<i>{RULES}</i>" if drawn else f"{words(session, tour)}\n\n{words_}"
    return [Post(chat_id=tour.news_chat, text=text, photo=drawn, dms=dms, kind="warmups")]


def website(session, tour):
    """What the Match days page shows."""
    if tour.kind == "letsplay" or not tour.league_id:
        return None
    found = rows(session, tour.id)
    return dict(rows=found, count=sum(1 for t in teams_of(session, tour.id).values() if t.challenge_team_id), waiting=any(w.post for w in found),
                fresh=all(w.status == "scheduled" for w in found), begun=begun(session, tour.id), how=how(session, tour))


def is_warmup(session, match_id):
    return bool(match_id and session.query(W.id).filter(W.match_id == int(match_id)).first())


def running(session):
    """Tournaments with warm-up matches, the newest first."""
    return (session.query(Tournament).filter(Tournament.id.in_(session.query(W.tournament_id)), or_(Tournament.status.is_(None), Tournament.status.notin_(("completed", "cancelled"))))
            .order_by(Tournament.id.desc()).all())
