"""Captain Decision Review — a deterministic, rule-based tactical review of the
HUMAN manager who actually controlled a side in a tournament match (including
through an accepted handover).

Two halves:

* ``capture_decision(state, kind, selected, actor_tg)`` is called live from the
  single human-pick choke point (``handlers.cipl_play.submit_pick``) and appends
  a compact, situational fact to ``state["decision_log"]``. Bot picks never flow
  through that choke point, so they are naturally excluded — the review only ever
  judges human choices, and each fact is tagged with the telegram id of whoever
  actually tapped (the handover controller when control was handed over).

* ``persist_reviews(session, state, tm)`` is called once from the post-match hook
  to score each side's manager and write one
  :class:`models.CaptainDecisionReview` row per side. With ball-by-ball figures the
  review tells what happened (``services.match_review``); without them it judges the
  captured log alone (``build_review``). The score and prose are a
  fixed function of the recorded evidence — NO LLM — so a seeded replay reproduces
  them byte-for-byte, and the review never reads or changes the match result
  beyond quoting it. ``persist_reviews_unavailable`` records the "no evidence"
  state for results settled without ball-by-ball play (admin manual / ``/tsim``).

The row is keyed on the same ``source_match_id`` sentinel the rest of the
dynamics uses (real ``match_id``; else ``-tm.id``), so the existing
``tournament_dynamics.reverse_match_dynamics`` clears it on a replay/correction.
"""

from __future__ import annotations

import json
import logging
from collections import Counter

logger = logging.getLogger(__name__)

# Approach vocabularies (see services.bot_captain / services.cipl_picks). Grouped
# only by how aggressive the intent is, which is all the rubric needs.
_AGGRO = {"aggressive", "ultra", "attack", "attacking"}
_DEFENSIVE = {"defensive", "rotate", "block", "anchor"}

# Pick kinds, mirrored from services.cipl_picks (imported lazily to avoid a hard
# dependency at import time).
_K_BOWLER = "bowler"
_K_BOWL_APPROACH = "bowl_approach"
_K_BAT_APPROACH = "bat_approach"


# ════════════════════════════════════════════════════════════════════════
# LIVE CAPTURE
# ════════════════════════════════════════════════════════════════════════

def capture_decision(state, kind, selected, actor_tg):
    """Append one human decision to ``state["decision_log"]``. Defensive and
    silent: a capture failure must never disturb the live match."""
    try:
        if not isinstance(state, dict) or not state.get("tournament_id"):
            return
        from services import cipl_match
        innings = int(state.get("innings") or 1)
        over = int(state.get("current_over") or 1)
        try:
            phase = cipl_match.approach_phase(state)
        except Exception:
            phase = None
        entry = {
            "kind": kind,
            "actor_tg": actor_tg,
            "innings": innings,
            "over": over,
            "phase": phase,
            "wickets": int(state.get("total_wickets") or 0),
        }
        try:
            c = cipl_match.chase(state)
        except Exception:
            c = None
        if c:
            entry["rrr"] = round(float(c["rrr"]), 2)
            entry["balls_remaining"] = int(c["balls_remaining"])
        if kind == _K_BOWLER:
            b = selected if isinstance(selected, dict) else (state.get("current_bowler") or {})
            entry["side"] = "bowl"
            entry["team_name"] = state.get("bowl_team_name")
            entry["bowler_rating"] = float(b.get("bowl_rating") or b.get("rating") or 0)
            entry["bowler_category"] = b.get("category")
            entry["bowler_name"] = b.get("name")
        elif kind == _K_BOWL_APPROACH:
            entry["side"] = "bowl"
            entry["team_name"] = state.get("bowl_team_name")
            entry["approach"] = _approach_str(selected, state.get("bowling_approach"))
        elif kind == _K_BAT_APPROACH:
            entry["side"] = "bat"
            entry["team_name"] = state.get("bat_team_name")
            entry["approach"] = _approach_str(selected, state.get("batting_approach"))
        else:
            return
        state.setdefault("decision_log", []).append(entry)
    except Exception:
        logger.debug("capture_decision failed", exc_info=True)


def _approach_str(selected, fallback):
    if isinstance(selected, str):
        return selected
    if isinstance(selected, dict):
        for k in ("approach", "name", "key", "value"):
            if selected.get(k):
                return str(selected[k])
    return str(fallback) if fallback is not None else None


# ════════════════════════════════════════════════════════════════════════
# POST-MATCH PERSISTENCE
# ════════════════════════════════════════════════════════════════════════

def _source_key(tm):
    mid = getattr(tm, "match_id", None)
    return int(mid) if mid else -int(tm.id)


def _review_enabled(session, tid):
    from services.tournament_dynamics import is_enabled
    from services.tournament_dynamics_config import get_config
    if not is_enabled(session, tid):
        return False
    return bool(get_config(session).get("decision_review_enabled", True))


def persist_reviews(session, state, tm):
    """Score and store the decision review for both sides of a ball-by-ball
    fixture. Idempotent (upsert on the UNIQUE key); a no-op when the system or
    the sub-flag is off. Never raises out."""
    try:
        tid = getattr(tm, "tournament_id", None)
        if not tid:
            return
        # One OUTER savepoint around ALL of this optional analytics work,
        # including the enablement check, config load and the per-team lookups:
        # a DB error in any of those (which on PostgreSQL would otherwise leave
        # the outer post-match transaction unusable) rolls back only to here,
        # never the surrounding transaction that commits the match result.
        with session.begin_nested():
            if not _review_enabled(session, tid):
                return
            from services.tournament_dynamics_config import get_config
            cfg = get_config(session)["decision_review"]
            from models import TournamentTeam
            log = (state or {}).get("decision_log") or []
            for team_id in (tm.team1_id, tm.team2_id):
                if not team_id:
                    continue
                tt = session.get(TournamentTeam, team_id)
                if tt is None:
                    continue
                decisions = [d for d in log if d.get("team_name") == tt.name]
                # A further savepoint per side so one side's write (or its
                # _resolve_manager user lookup) failing does not lose the other
                # side's review.
                try:
                    with session.begin_nested():
                        if decisions:
                            review = _from_the_match(session, tm, tt, decisions, cfg) or build_review(decisions, tm, cfg)
                            review["manager_user_id"], review["manager_name"] = \
                                _resolve_manager(session, state, decisions)
                        else:
                            review = build_review_unavailable("ai_controlled")
                        _upsert(session, tm, tt, review)
                except Exception:
                    logger.exception("captain review write failed for team %s in "
                                     "fixture %s", team_id, getattr(tm, "id", None))
    except Exception:
        logger.exception("persist_reviews failed for fixture %s",
                         getattr(tm, "id", None))


def _from_the_match(session, tm, tt, decisions, cfg):
    """The review told from what happened, ball by ball (``services.match_review``).
    None when the match has no such figures: then only the calls are judged."""
    from services import match_review
    from services.stats_hub.book import _match
    from models import CaptainDecisionReview as Review, TournamentTeam
    if tm.winner_team_id is None and tm.status != "completed":
        return None
    teams = {t.id: {"id": t.id, "name": t.name} for t in
             session.query(TournamentTeam).filter(TournamentTeam.id.in_((tm.team1_id, tm.team2_id)))}
    try:
        match = _match(tm, teams)
        last = (session.query(Review).filter(Review.tournament_team_id == tt.id, Review.source_match_id != _source_key(tm),
                                             Review.evidence_available.is_(True)).order_by(Review.id.desc()).first())
        told = lambda raw: tuple(r.get("key") for r in json.loads(raw or "[]")[:1])
        won = None if tm.winner_team_id is None else tm.winner_team_id == tt.id
        made = match_review.review(match, tt.name, won, _call_points(decisions, cfg),
                                   told(last.best_json) if last else (), told(last.improve_json) if last else ())
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, ZeroDivisionError):
        logger.warning("The match behind review of fixture %s could not be read", tm.id, exc_info=True)
        return None
    if made is None:
        return None
    return {**made, "context": _context(decisions, tm), "evidence_available": True, "unavailable_reason": None,
            "manager_user_id": None, "manager_name": None}


def _call_points(decisions, cfg):
    """The two things only the calls themselves show, worth a few runs each."""
    from services.match_review import Point
    out = []
    chase = _chase_intent_score(decisions, cfg)
    if chase is not None and sum(1 for d in decisions if d.get("innings") == 2 and d.get("kind") == _K_BAT_APPROACH) >= 3:
        if chase >= 75:
            out.append(Point("intent", "Chase intent", 6, "the batting plan followed the required rate all through the chase"))
        elif chase <= 35:
            out.append(Point("intent", "Chase intent", -8, "the batting plan did not follow the required rate", "Attack when the rate goes above nine, settle when it is below"))
    safe = _wicket_preservation_score(decisions, cfg)
    if safe is not None and safe <= 35:
        out.append(Point("reckless", "Attacking with few wickets", -7, "the batters kept attacking after six wickets were down", "Play for the full overs once six are out"))
    return out


def persist_reviews_unavailable(session, tm, reason):
    """Record the review as unavailable for both sides (settled without
    ball-by-ball play). Idempotent; no-op when off."""
    try:
        tid = getattr(tm, "tournament_id", None)
        if not tid:
            return
        # Outer savepoint: see persist_reviews — isolate the enablement check and
        # team lookups too, so a failed query there cannot poison the outer
        # post-match transaction on PostgreSQL.
        with session.begin_nested():
            if not _review_enabled(session, tid):
                return
            from models import TournamentTeam
            for team_id in (tm.team1_id, tm.team2_id):
                if not team_id:
                    continue
                tt = session.get(TournamentTeam, team_id)
                if tt is None:
                    continue
                try:
                    with session.begin_nested():
                        _upsert(session, tm, tt, build_review_unavailable(reason))
                except Exception:
                    logger.exception("captain review write failed for team %s in "
                                     "fixture %s", team_id, getattr(tm, "id", None))
    except Exception:
        logger.exception("persist_reviews_unavailable failed for fixture %s",
                         getattr(tm, "id", None))


def _resolve_manager(session, state, decisions):
    """The dominant human controller of a side: the telegram id that made the
    most of its decisions, resolved to a User."""
    counts = Counter(d.get("actor_tg") for d in decisions if d.get("actor_tg") is not None)
    if not counts:
        return None, None
    actor_tg = counts.most_common(1)[0][0]
    name = None
    names = (state or {}).get("user_names") or {}
    if str(actor_tg) in names:
        name = names[str(actor_tg)]
    # No try/except here: a DB error in this lookup must propagate to the
    # caller's per-side savepoint so it rolls back cleanly. Swallowing it would
    # hide a poisoned transaction (on PostgreSQL) behind a later flush failure.
    from models import User
    u = session.query(User).filter_by(telegram_id=actor_tg).first()
    if u is not None:
        return u.id, (name or u.username or getattr(u, "first_name", None))
    return None, name


def _upsert(session, tm, tt, review):
    from models import CaptainDecisionReview
    key = _source_key(tm)
    row = (session.query(CaptainDecisionReview)
           .filter_by(source_match_id=key, tournament_team_id=tt.id).first())
    if row is None:
        row = CaptainDecisionReview(tournament_id=tm.tournament_id,
                                    tournament_team_id=tt.id, source_match_id=key)
        session.add(row)
    row.manager_user_id = review.get("manager_user_id")
    row.manager_name = review.get("manager_name")
    row.score = review.get("score")
    row.best_json = json.dumps(review.get("best") or [])
    row.improve_json = json.dumps(review.get("improve") or [])
    row.context_json = json.dumps(review.get("context") or {})
    row.summary_text = review.get("summary")
    row.evidence_available = bool(review.get("evidence_available", True))
    row.unavailable_reason = review.get("unavailable_reason")
    session.flush()
    return row


# ════════════════════════════════════════════════════════════════════════
# RULE-BASED SCORER (pure)
# ════════════════════════════════════════════════════════════════════════

def build_review_unavailable(reason):
    return {
        "score": None, "best": [], "improve": [], "context": {},
        "summary": "No tactical review — this result was recorded without "
                   "ball-by-ball captaincy evidence.",
        "evidence_available": False, "unavailable_reason": reason,
        "manager_user_id": None, "manager_name": None,
    }


def build_review(decisions, tm, cfg):
    """A deterministic 0..100 review from one side's captured decisions. Pure:
    no DB, no RNG, no result mutation."""
    subs = []  # (key, label, score, weight)
    ds = _death_bowling_score(decisions, cfg)
    if ds is not None:
        subs.append(("death_bowling", "Death-overs bowling", ds,
                     cfg["death_bowling_weight"]))
    ps = _powerplay_bowling_score(decisions, cfg)
    if ps is not None:
        subs.append(("powerplay_bowling", "Powerplay bowling", ps,
                     cfg["powerplay_bowling_weight"]))
    ci = _chase_intent_score(decisions, cfg)
    if ci is not None:
        subs.append(("chase_intent", "Chase intent", ci, cfg["chase_intent_weight"]))
    wp = _wicket_preservation_score(decisions, cfg)
    if wp is not None:
        subs.append(("wicket_preservation", "Wicket preservation", wp,
                     cfg["wicket_preservation_weight"]))

    if not subs:
        # The manager made human picks, but none of them land on a scored rule
        # (e.g. only neutral middle-overs choices). Treat as par, with evidence.
        return {
            "score": 50, "best": [], "improve": [],
            "context": _context(decisions, tm),
            "summary": "A steady, low-event stint in the dugout — no decision "
                       "stood out either way.",
            "evidence_available": True, "unavailable_reason": None,
            "manager_user_id": None, "manager_name": None,
        }

    total_w = sum(w for _k, _l, _s, w in subs) or 1.0
    overall = sum(s * w for _k, _l, s, w in subs) / total_w
    score = int(round(_clamp(overall, 0.0, 100.0)))

    best = [{"title": lbl, "detail": _detail(k, s, True)}
            for k, lbl, s, _w in sorted(subs, key=lambda x: -x[2]) if s >= cfg["band_good"]]
    improve = [{"title": lbl, "detail": _detail(k, s, False)}
               for k, lbl, s, _w in sorted(subs, key=lambda x: x[2]) if s < cfg["band_fair"]]
    return {
        "score": score, "best": best[:3], "improve": improve[:3],
        "context": _context(decisions, tm),
        "summary": _summary(score, best, improve, cfg),
        "evidence_available": True, "unavailable_reason": None,
        "manager_user_id": None, "manager_name": None,
    }


def _is_frontline(entry, cfg):
    if entry.get("bowler_category") == "Bowler":
        return True
    return float(entry.get("bowler_rating") or 0) >= cfg["frontline_rating"]


def _death_bowling_score(decisions, cfg):
    picks = [d for d in decisions if d.get("kind") == _K_BOWLER and d.get("phase") == "death"]
    if not picks:
        return None
    frac = sum(1 for d in picks if _is_frontline(d, cfg)) / len(picks)
    return 100.0 * frac


def _powerplay_bowling_score(decisions, cfg):
    picks = [d for d in decisions if d.get("kind") == _K_BOWLER and d.get("phase") == "powerplay"]
    if not picks:
        return None
    frac = sum(1 for d in picks if _is_frontline(d, cfg)) / len(picks)
    return 100.0 * frac


def _chase_intent_score(decisions, cfg):
    """In a chase (innings 2 batting decisions), aggression should rise with the
    required rate while wickets are in hand, and ease off once they are not."""
    picks = [d for d in decisions
             if d.get("kind") == _K_BAT_APPROACH and d.get("innings") == 2
             and d.get("rrr") is not None]
    if not picks:
        return None
    good = 0
    for d in picks:
        appr = (d.get("approach") or "").lower()
        high = d["rrr"] >= cfg["high_rrr"]
        in_hand = d.get("wickets", 0) < cfg["wickets_in_hand_max"]
        if high and in_hand:
            good += 1 if appr in _AGGRO else 0
        elif not in_hand:
            good += 1 if appr in _DEFENSIVE or appr not in _AGGRO else 0
        else:
            good += 1 if appr not in _AGGRO else 0   # no need to over-attack
    return 100.0 * good / len(picks)


def _wicket_preservation_score(decisions, cfg):
    """Going ultra-aggressive with a cluster of wickets already down is reckless;
    reward restraint in that spot. Scored across both innings' batting picks."""
    picks = [d for d in decisions
             if d.get("kind") == _K_BAT_APPROACH and d.get("wickets", 0) >= cfg["wickets_in_hand_max"]]
    if not picks:
        return None
    safe = sum(1 for d in picks if (d.get("approach") or "").lower() not in _AGGRO)
    return 100.0 * safe / len(picks)


def _context(decisions, tm):
    kinds = Counter(d.get("kind") for d in decisions)
    return {
        "decisions": len(decisions),
        "bowler_changes": kinds.get(_K_BOWLER, 0),
        "bowl_approaches": kinds.get(_K_BOWL_APPROACH, 0),
        "bat_approaches": kinds.get(_K_BAT_APPROACH, 0),
        "result_type": getattr(tm, "result_type", None),
        "stage": getattr(tm, "stage", None),
    }


_DETAIL = {
    "death_bowling": ("Trusted your frontline bowlers at the death.",
                      "Part-timers bowled too many death overs."),
    "powerplay_bowling": ("Attacked with your best bowlers up front.",
                          "The new ball went to weaker options in the powerplay."),
    "chase_intent": ("Matched your batting intent to the required rate.",
                     "The run chase intent drifted out of step with the ask."),
    "wicket_preservation": ("Reined it in once wickets fell.",
                            "Kept swinging after losing a cluster of wickets."),
}


def _detail(key, score, positive):
    pair = _DETAIL.get(key)
    if not pair:
        return ""
    return pair[0] if positive else pair[1]


def _summary(score, best, improve, cfg):
    if score >= cfg["band_excellent"]:
        band = "An excellent tactical performance"
    elif score >= cfg["band_good"]:
        band = "A strong set of calls"
    elif score >= cfg["band_fair"]:
        band = "A fair effort in the dugout"
    else:
        band = "A tough day of decisions"
    tail = ""
    if best:
        tail = f" Best: {best[0]['title'].lower()}."
    elif improve:
        tail = f" To work on: {improve[0]['title'].lower()}."
    return f"{band} — {score}/100.{tail}"


def _clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x
