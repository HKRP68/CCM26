"""Durable optimistic transitions; no network I/O inside database transactions."""
import json
import logging
import time
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from database import get_session
from models_hitfest import (
    HitFestBattle, HitFestManagerStat, HitFestManagerProfile, HitFestRankedEvent,
    HitFestAchievement, HitFestChallenge, HitFestPrediction, HitFestChampionship,
)
from services import hitfest_engine as E

logger = logging.getLogger(__name__)

# Distinct from a busy creator (None); only create() returns this sentinel.
TOURNAMENT_SLOT_BUSY = object()


def snapshot(row):
    return dict(id=row.id, chat=row.chat_id, status=row.status, revision=row.revision,
                progression_pending=row.progression_pending,
                deadline=row.deadline, state=json.loads(row.state_json), score=row.score_message,
                control=row.control_message, rendered=row.rendered_revision)


def load(battle_id=None, chat=None):
    s = get_session()
    try:
        row = s.get(HitFestBattle, battle_id) if battle_id is not None else s.query(HitFestBattle).filter_by(active_slot=chat).first()
        return snapshot(row) if row else None
    finally:
        s.close()


def _captain_busy(session, uid):
    from handlers.match import _active_match_for_user
    from services.hitfest_lock import lock_captains
    lock_captains(session, [uid])
    return _active_match_for_user(session, uid, include_events=True,
                                  commit_expiry=False) is not None


def create(chat, owner, creator=None):
    s = get_session()
    try:
        from models_hitsix import HitSixTournament
        from services.hitfest_lock import active_battle_in_chat, lock_chat_slot
        sqlite = s.get_bind().dialect.name == "sqlite"
        if sqlite:
            lock_chat_slot(s, chat)
        # Preserve captain -> chat lock order on PostgreSQL. SQLite takes
        # its database write reservation first, before any admission read.
        if creator and _captain_busy(s, creator["user"]):
            return None
        if not sqlite:
            lock_chat_slot(s, chat)
        occupied = active_battle_in_chat(s, chat)
        if isinstance(occupied, HitSixTournament):
            return TOURNAMENT_SLOT_BUSY
        if occupied is not None:
            return None
        players = [creator] if creator else []
        row = HitFestBattle(chat_id=chat, active_slot=chat, status="setup", revision=0,
                            deadline=int(time.time())+60,
                            state_json=json.dumps(dict(owner=owner, players=players, v=2)))
        s.add(row)
        s.commit()
        return snapshot(row)
    except IntegrityError:
        s.rollback()
        return None
    finally:
        s.close()


def save(b, status=None, deadline=None, *, joining=None):
    s = get_session()
    try:
        # Keep the captain locked from this final conflict check through
        # the registration update, including the auto-start on the last join.
        if joining is not None and _captain_busy(s, joining):
            return False
        status = status or b["status"]
        deadline = b["deadline"] if deadline is None else deadline
        # Topic 17: when a battle first enters a terminal status while its
        # canonical message is still pinned, schedule the pin cleanup by reusing
        # the deadline column (no schema change). Completed battles keep the
        # result pinned for the configured retain window; a cancelled/expired
        # lobby is unpinned promptly. ``due()`` keeps terminal+deadline>0 battles
        # sweepable; the handler's async sweep does the targeted unpin.
        pin = (b["state"] or {}).get("pin")
        if (status in E.TERMINAL and pin and pin.get("pinned")
                and not pin.get("cleaned") and not pin.get("cleanup_at")):
            now = int(time.time())
            retain = 0 if status in ("cancelled", "expired") else int(pin.get("retain") or 0)
            pin["cleanup_at"] = now + retain
            deadline = pin["cleanup_at"] if retain > 0 else now + 1
        values = dict(status=status, revision=b["revision"]+1, deadline=deadline,
                      state_json=json.dumps(b["state"]))
        if status == "completed" and b["status"] in E.ASYNC_TAIL:
            values["progression_pending"] = 1
        # Free the one-live-battle-per-group slot (which gates global match
        # protection) once competitive play is over, so normal CMU / Community
        # Arena can resume while the async reward/award tail still runs by id.
        if status in E.COMPETITIVE_DONE or status in ("cancelled", "expired"):
            values["active_slot"] = None
        count = s.query(HitFestBattle).filter_by(id=b["id"], revision=b["revision"]).update(values, synchronize_session=False)
        s.commit()
        return bool(count)
    finally:
        s.close()


def transition(b, to, deadline=None):
    """Validated, persistent, idempotent lifecycle move. Rejects undeclared
    transitions (returns False without writing); an idempotent self-stay and any
    declared move go through the optimistic revision lock in ``save``."""
    if not E.can_transition(b["status"], to):
        return False
    return save(b, to, deadline)


def message_ids(b, **values):
    s = get_session()
    try:
        count = s.query(HitFestBattle).filter_by(id=b["id"], revision=b["revision"]).update(values, synchronize_session=False)
        s.commit()
        return bool(count)
    finally:
        s.close()


def due():
    s = get_session()
    try:
        from sqlalchemy import or_, and_
        # The async reward/award tail (results → rewarding → awards) must keep
        # being swept after the slot is freed, so match on those statuses too.
        # A terminal battle with a scheduled pin cleanup (deadline > 0, Topic 17)
        # also stays sweepable until its pin is retired.
        return [r[0] for r in s.query(HitFestBattle.id).filter(or_(
            HitFestBattle.active_slot.isnot(None),
            HitFestBattle.rendered_revision < HitFestBattle.revision,
            HitFestBattle.status.in_(E.ASYNC_TAIL),
            HitFestBattle.progression_pending == 1,
            and_(HitFestBattle.status.in_(E.TERMINAL),
                 HitFestBattle.deadline > 0))).all()]
    finally:
        s.close()


def _career_context(chat):
    """HitFest-career tallies from completed battles in this chat: per-manager
    cumulative sixes and personal-best total (keyed by str(tg) for JSON), plus
    the all-time best total. Pure read; isolated to HitFest records."""
    M = HitFestManagerStat
    s = get_session()
    try:
        rows = (s.query(M.tg_id, func.sum(M.sixes), func.max(M.credited_runs))
                .filter_by(chat_id=chat, modified=0).group_by(M.tg_id).all())
        return dict(sixes={str(tg): n for tg, n, _ in rows},
                    best={str(tg): r for tg, _, r in rows},
                    record=max((r for _, _, r in rows), default=0))
    finally:
        s.close()


def record_leaders(chat):
    M = HitFestManagerStat
    s = get_session()
    try:
        wins = func.sum(M.outright_win)
        best = func.max(M.credited_runs)
        rows = (s.query(M.manager_id, wins, func.count(), best)
                .filter_by(chat_id=chat, modified=0).group_by(M.manager_id)
                .order_by(wins.desc(), best.desc(), M.manager_id).limit(3).all())
        names = _latest_names(s, chat, [row[0] for row in rows])
        return [dict(name=names[mid][0], wins=w, played=n, best=r) for mid, w, n, r in rows]
    finally:
        s.close()


def history(chat):
    s = get_session()
    try:
        return [snapshot(r) for r in s.query(HitFestBattle).filter_by(chat_id=chat,status="completed").order_by(HitFestBattle.id.desc()).all()]
    finally:
        s.close()


def latest_completed(chat):
    """The chat's most recent completed battle (one row), for replay — never the
    whole ``history`` scan. ``None`` when the chat has no completed battle."""
    s = get_session()
    try:
        row = (s.query(HitFestBattle).filter_by(chat_id=chat, status="completed")
               .order_by(HitFestBattle.id.desc()).first())
        return snapshot(row) if row else None
    finally:
        s.close()


def release_slot(battle_id):
    """Topic 38: null the global match-protection slot for a battle, but ONLY when
    the battle is provably done (terminal, or in the competitive-done tail where the
    slot should already be free). Never releases an active/live battle's lock.
    Returns True when the slot was (or already is) clear, False when refused."""
    s = get_session()
    try:
        row = s.get(HitFestBattle, battle_id)
        if not row:
            return False
        if row.active_slot is None:
            return True                                   # idempotent
        if row.status in E.TERMINAL or row.status in E.COMPETITIVE_DONE:
            s.query(HitFestBattle).filter_by(id=battle_id).update(
                dict(active_slot=None), synchronize_session=False)
            s.commit()
            return True
        return False                                      # refuse: battle still live
    finally:
        s.close()


def rematch(old, owner_tg, *, deadline, format_key=None, mode=None, overs=None,
            condition=None, ranked=None):
    """Topic 37: open ONE fresh rematch lobby for a completed battle.

    A brand-new battle id in ``registration`` with **no participants** — previous
    players and the tapper must explicitly Join, so no one's match lock is
    auto-acquired. Duplicate lobbies are prevented atomically by the unique
    ``active_slot`` (one live battle per group): a second attempt while any battle
    holds the slot raises ``IntegrityError`` → ``(None, "busy")``. The new row
    back-points to its parent (``state["rematch_of"]``) and the parent is linked
    best-effort (``state["rematch_child"]``) for messaging. Allocation of fresh
    random 92+ elites happens later at the new battle's allocation phase (seeded by
    its own id). Returns ``(snapshot, None)`` or ``(None, reason)``.
    """
    s = get_session()
    try:
        old_row = s.get(HitFestBattle, old["id"])
        if not old_row or old_row.status != "completed":
            return None, "not_final"
        state = dict(owner=owner_tg, players=[], v=2, rematch_of=old["id"])
        if format_key:
            state["format"] = format_key
        if mode:
            state["mode"] = mode
        if overs:
            state["overs"] = overs
        if condition:
            state["condition"] = condition
        if ranked is not None:
            state["ranked"] = bool(ranked)
        row = HitFestBattle(chat_id=old_row.chat_id, active_slot=old_row.chat_id,
                            status="registration", revision=0, deadline=deadline,
                            state_json=json.dumps(state))
        s.add(row)
        s.commit()
        new_id = row.id
    except IntegrityError:
        s.rollback()
        return None, "busy"
    finally:
        s.close()
    from services.hitfest_migration import is_legacy
    if is_legacy(old["state"]):
        return load(battle_id=new_id), None
    # Link the parent for the "already started" message (best-effort, revision-
    # guarded; a lost race is harmless — the slot already prevents a duplicate).
    s2 = get_session()
    try:
        parent = s2.get(HitFestBattle, old["id"])
        if parent and parent.revision == old["revision"]:
            ps = json.loads(parent.state_json)
            if not ps.get("rematch_child"):
                ps["rematch_child"] = new_id
                s2.query(HitFestBattle).filter_by(id=old["id"], revision=old["revision"]).update(
                    dict(state_json=json.dumps(ps)), synchronize_session=False)
                s2.commit()
    except Exception:
        s2.rollback()
    finally:
        s2.close()
    return load(battle_id=new_id), None


def begin(b, now):
    """Close registration and enter the lifecycle (REGISTRATION → REGISTRATION
    CLOSED). The sweeper then drives allocation, ready check, prediction and
    batting order before live play."""
    return transition(b, "reg_closed", now)


def advance(b, now):
    """One live turn resolved. Stay in LIVE BATTLE while turns remain; otherwise
    reach competitive completion (FINAL RESULTS), which frees the global slot."""
    if E.finish_turn(b["state"]):
        return save(b, "active", 0)
    return transition(b, "results", 0)


def next_phase(b, now):
    """Advance one lifecycle phase. Each step does the minimal safe work and
    records it in state; richer behaviour arrives with each phase's own topic.
    Returns True when the phase moved on."""
    st, state = b["status"], b["state"]
    if st == "reg_closed":
        return transition(b, "allocation", now)
    if st == "allocation":
        # Topic 34: choose + persist the battle condition before allocation, so
        # the bowler pick can honour its bias and the record is self-contained.
        # Ranked is controlled (seeded draw from the ranked-safe subset); Casual
        # honours an optional menu pick else a seeded random draw. Chosen once —
        # never re-rolled (guarded by cond_v).
        if not state.get("cond_v"):
            from services import hitfest_conditions as COND
            key = COND.choose(state.get("condition"),
                              ranked=bool(state.get("ranked")), seed=b["id"])
            state["condition"] = key
            state["cond_v"] = COND.CONDITIONS_VERSION
            eff = COND.effects(key)
            if eff.get("pitch"):
                state["pitch"] = eff["pitch"]      # one source of truth for pitch
        # Topic 35: the isolated Arcade power-card ruleset is active only when
        # admin-enabled in config AND the battle is Casual — NEVER in Ranked.
        # Decided once here and frozen on the battle; the engine reads the flag.
        if "power_cards" not in state:
            try:
                from services import community_config_service as _CC
                enabled = bool(_CC.get("hitfest.power_cards_enabled", False))
            except Exception:
                enabled = False
            state["power_cards"] = bool(enabled and not state.get("ranked"))
        E.allocate(state, seed=b["id"])            # real 92+ players only
        if E.alloc_blocked(state):
            # Elite pool can't supply a valid trio-per-manager + bowlers — report
            # the configuration problem and stop, never run below-92 players.
            state["blocked_reason"] = E.shortfall_report(state)
            return transition(b, "cancelled", 0)
        return transition(b, "ready_check", now + E.PHASE_SECONDS["ready_check"])
    if st == "ready_check":
        state["ready"] = True                      # PLACEHOLDER (ready-check topic)
        return transition(b, "prediction", now + E.PHASE_SECONDS["prediction"])
    if st == "prediction":
        state["prediction_closed"] = True          # close voting before play
        return transition(b, "batting_order", now)
    if st == "batting_order":
        E.set_batting_order(state)
        E.freeze(state)                            # freeze participants + ruleset
        # Topic 22: snapshot HitFest-career tallies (per-manager sixes/best + the
        # all-time best total) ONCE, before play, for the live-intelligence lines.
        # HitFest history only — HitFest stays isolated from CMU career data.
        state["career"] = _career_context(b["chat"])
        # Topic 28: snapshot the most-established rivalry among these managers so
        # the live card can show a compact preview. Read-only HitFest history;
        # best-effort (a stats failure must not block the battle starting).
        try:
            state["rivalry_preview"] = rivalry_preview(
                b["chat"], [p["user"] for p in state["players"]])
        except Exception:
            logger.exception("HitFest rivalry preview failed for battle %s", b["id"])
            state["rivalry_preview"] = None
        E.start(state, now)
        return transition(b, "active", 0)
    if st == "results":
        return transition(b, "rewarding", 0)
    if st == "rewarding":
        if not award(b):
            return False
        return transition(b, "awards", 0)
    if st == "awards":
        E.community_awards(state)
        # Topic 25: stamp the completion time (persisted with the final state) so
        # time-window leaderboards have an exact timestamp going forward, then
        # materialise this battle's per-manager stat rows. Materialisation is
        # derived + idempotent and MUST NOT block the lifecycle: a failure here is
        # logged and the lazy backfill catches the battle on the next records view.
        state["completed_at"] = int(time.time())
        ok = transition(b, "completed", 0)
        if ok:
            _post_complete(load(battle_id=b["id"]))
        return ok
    return False


def _post_complete(battle):
    """Retry the idempotent completion pipeline until every step commits.

    The pending flag is committed with the result, independently of message
    rendering and pin deadlines. A crash before clearing it replays the work.
    """
    if not battle or not battle.get("progression_pending"):
        return
    try:
        if not materialise(battle):
            return
        apply_ranked(battle)
        resolve_predictions(battle)
        unlock_achievements(battle)
        advance_challenges(battle, now=battle["state"]["completed_at"])
        message_ids(battle, progression_pending=0)
    except Exception:
        logger.exception("HitFest progression pending for battle %s", battle["id"])


def award(b):
    """Idempotent CXP distribution. Credits each eligible manager once via the
    ledger event key and records the credited amounts in state; does not write
    the battle row itself, so a retry after a revision conflict re-credits
    nothing (the ledger dedupes) and the caller persists the state."""
    from services.community_xp_service import award_xp
    from models import CommunityXPLedger
    rewards = {}
    for user, amount in E.reward_plan(b["state"]).items():
        key = f'hitfest:{b["id"]}:{user}'
        result = award_xp(user, "hitfest", amount, key, chat_id=b["chat"], activity_daily_limit=5)
        if result.get("duplicate"):
            s = get_session()
            try:
                entry = s.query(CommunityXPLedger).filter_by(event_key=key).first()
                rewards[str(user)] = entry.delta if entry else 0
            finally:
                s.close()
        elif result.get("reason") in ("error", "exception"):
            return False
        else:
            rewards[str(user)] = result["credited"]
    b["state"]["rewards"] = rewards
    return True


# ── Manager statistics: materialisation + indexed queries (Topics 25–28) ──────
# The fact table (one row per battle×manager) is derived from completed battles.
# Leaderboards are indexed GROUP BY aggregates with LIMIT/OFFSET — they NEVER
# load battle JSON. Per-manager detail uses the manager_id index to find only
# that manager's battle ids, then loads just those battles.

def materialise(battle):
    """Upsert one completed battle's per-manager stat rows (idempotent). Returns
    the number of rows written, 0 if the battle is not completed/has no players.
    Delete-then-insert so a re-run after a rules/schema change replaces cleanly."""
    from services import hitfest_stats as ST
    if not battle:
        return 0
    rows = ST.extract(battle)
    if not rows:
        return 0
    s = get_session()
    try:
        s.query(HitFestManagerStat).filter_by(battle_id=battle["id"]).delete(synchronize_session=False)
        s.bulk_save_objects([HitFestManagerStat(**r) for r in rows])
        s.commit()
        return len(rows)
    finally:
        s.close()


def _pending_backfill_ids(chat):
    """Completed battle ids for this chat that have no stat rows yet, OR whose
    rows were written by an older extraction schema and must be re-materialised
    (cheap indexed id-only selects). Empty once the chat is caught up, so the
    lazy backfill loads JSON only for genuinely new/legacy/stale battles."""
    from services import hitfest_stats as ST
    s = get_session()
    try:
        done = {bid for (bid,) in s.query(HitFestManagerStat.battle_id).filter_by(chat_id=chat).distinct()}
        completed = {bid for (bid,) in s.query(HitFestBattle.id).filter_by(chat_id=chat, status="completed")}
        # Rows written before the current extraction schema need re-materialising
        # so a rules/measure change (e.g. a new derived measure) is applied to
        # history without corrupting it (delete-then-insert in materialise).
        stale = {bid for (bid,) in s.query(HitFestManagerStat.battle_id)
                 .filter(HitFestManagerStat.chat_id == chat,
                         HitFestManagerStat.v < ST.SCHEMA).distinct()}
        return sorted((completed - done) | (completed & stale))
    finally:
        s.close()


def backfill(chat, limit=None):
    """Materialise completed battles for this chat not yet in the fact table.
    A one-time O(pending) pass (normally zero after the first call, since
    completion materialises going forward); afterwards every query is indexed."""
    ids = _pending_backfill_ids(chat)
    if limit is not None:
        ids = ids[:limit]
    n = 0
    for bid in ids:
        try:
            n += materialise(load(battle_id=bid))
        except Exception:
            logger.exception("HitFest stat backfill failed for battle %s", bid)
    return n


def _window_floor(window, now=None):
    """Epoch floor for a time window, or None for all-time. Reuses the shared
    IST-based day/week/month boundaries so HitFest periods match the rest of the
    bot."""
    if not window or window == "all":
        return None
    import calendar
    from services import community_xp_service as CX
    fn = {"today": CX.day_start_utc, "week": CX.week_start_utc,
          "month": CX.month_start_utc}.get(window)
    if not fn:
        return None
    try:
        # The helpers return NAIVE UTC datetimes; timegm reads them as UTC (a
        # plain .timestamp() would mis-assume local time).
        return int(calendar.timegm(fn(now).utctimetuple()))
    except Exception:
        return None


def _season_keys(now=None):
    """(current, previous) 'YYYY-MM' season keys."""
    from services import season_service as SS
    cur = SS.current_season_key()
    y, m = int(cur[:4]), int(cur[5:7])
    pm, py = (12, y - 1) if m == 1 else (m - 1, y)
    return cur, f"{py:04d}-{pm:02d}"


def _apply_filters(q, *, chat, window=None, mode=None, format=None,
                   ranked=None, manual_only=False, now=None, include_modified=False,
                   requires_rounds=False):
    q = q.filter(HitFestManagerStat.chat_id == chat)
    # Topic 44: a metric derived from ball-by-ball evidence excludes legacy/preview
    # rows (has_rounds == 0), whose per-round batting is unavailable — rather than
    # ranking them on a fabricated zero.
    if requires_rounds:
        q = q.filter(HitFestManagerStat.has_rounds == 1)
    # Topic 35: power-card (MODIFIED) battles are quarantined from standard
    # leaderboards unless a caller explicitly opts into an Arcade view.
    if not include_modified:
        q = q.filter(HitFestManagerStat.modified == 0)
    if window in ("season", "prev_season"):
        cur, prev = _season_keys(now)
        q = q.filter(HitFestManagerStat.season_key == (cur if window == "season" else prev))
    else:
        floor = _window_floor(window, now)
        if floor is not None:
            q = q.filter(HitFestManagerStat.completed_at >= floor)
    if mode:
        q = q.filter(HitFestManagerStat.mode == mode)
    if format:
        q = q.filter(HitFestManagerStat.format == format)
    if ranked is not None:
        q = q.filter(HitFestManagerStat.ranked == int(ranked))
    if manual_only:
        q = q.filter(HitFestManagerStat.manual_ok == 1)
    return q


def _latest_names(session, chat, manager_ids):
    """Most-recent display name per manager (names are stored per battle)."""
    if not manager_ids:
        return {}
    rows = (session.query(HitFestManagerStat.manager_id, HitFestManagerStat.tg_id,
                          HitFestManagerStat.name, HitFestManagerStat.completed_at)
            .filter(HitFestManagerStat.chat_id == chat,
                    HitFestManagerStat.manager_id.in_(list(manager_ids)))
            .order_by(HitFestManagerStat.completed_at.desc(), HitFestManagerStat.battle_id.desc()))
    out = {}
    for mid, tg, name, _ in rows:
        out.setdefault(mid, (name, tg))
    return out


def leaderboard(metric, *, chat, limit=5, offset=0, **filters):
    """Indexed manager leaderboard for a metric. Returns
    ``(rows, has_more)`` where each row is
    ``{manager_id, name, tg_id, value, played}``. Sum/Max metrics paginate in
    SQL; rate/average metrics group then qualify + slice over the (small)
    per-manager result. Never loads battle JSON."""
    from sqlalchemy import func
    from services import hitfest_stats as ST
    spec = ST.METRICS.get(metric)
    if not spec:
        return [], False
    # Topic 44: a ball-evidence metric excludes legacy/preview rows at the query.
    filters.setdefault("requires_rounds", bool(spec.get("requires_rounds")))
    s = get_session()
    try:
        M = HitFestManagerStat
        if spec["agg"] in ("sum", "max"):
            aggf = func.sum if spec["agg"] == "sum" else func.max
            val = aggf(getattr(M, spec["col"])).label("value")
            q = _apply_filters(s.query(M.manager_id, val, func.count().label("played")),
                               chat=chat, **filters)
            q = q.group_by(M.manager_id).having(val > 0).order_by(val.desc(), M.manager_id)
            page = q.limit(limit + 1).offset(offset).all()
            has_more = len(page) > limit
            page = page[:limit]
            names = _latest_names(s, chat, [r[0] for r in page])
            rows = [dict(manager_id=mid, name=names.get(mid, ("?", 0))[0],
                         tg_id=names.get(mid, ("?", 0))[1], value=int(value or 0),
                         played=int(played)) for mid, value, played in page]
            return rows, has_more
        # rate / avg_ratio: group sums, qualify, compute ratio, sort, slice.
        num = func.sum(getattr(M, spec["num"])).label("num")
        den = (func.count() if spec["den"] == "_played"
               else func.sum(getattr(M, spec["den"]))).label("den")
        q = _apply_filters(s.query(M.manager_id, num, den, func.count().label("played")),
                           chat=chat, **filters).group_by(M.manager_id)
        grouped = q.all()
        scale = spec.get("scale", 1.0)
        out = []
        for mid, n, d, played in grouped:
            n, d, played = int(n or 0), int(d or 0), int(played)
            if spec.get("min_den") and d < spec["min_den"]:
                continue
            if spec.get("min_battles") and played < spec["min_battles"]:
                continue
            if spec.get("min_innings") and played < spec["min_innings"]:
                continue
            if spec["agg"] == "avg_ratio":
                value = (n / d) if d else float(n)   # zero dismissals → average = runs
            else:
                value = (n * scale / d) if d else 0.0
            out.append((mid, round(value, 1), played))
        out.sort(key=lambda r: (-r[1], r[0]))
        total = len(out)
        page = out[offset:offset + limit]
        names = _latest_names(s, chat, [r[0] for r in page])
        rows = [dict(manager_id=mid, name=names.get(mid, ("?", 0))[0],
                     tg_id=names.get(mid, ("?", 0))[1], value=value, played=played)
                for mid, value, played in page]
        return rows, (offset + limit) < total
    finally:
        s.close()


def manager_battle_ids(manager_id, chat, limit=None):
    """Battle ids this manager played, newest first (indexed by manager_id).
    Bounds any per-manager detail load to that manager's own battles."""
    s = get_session()
    try:
        q = (s.query(HitFestManagerStat.battle_id)
             .filter_by(manager_id=manager_id, chat_id=chat, modified=0)
             .order_by(HitFestManagerStat.completed_at.desc(), HitFestManagerStat.battle_id.desc()))
        if limit:
            q = q.limit(limit)
        return [bid for (bid,) in q]
    finally:
        s.close()


def format_breakdown(manager_id, chat):
    """Per-format career line for one manager (indexed, no JSON)."""
    from sqlalchemy import func
    M = HitFestManagerStat
    s = get_session()
    try:
        rows = (s.query(M.format, func.count().label("played"),
                        func.sum(M.outright_win), func.sum(M.credited_runs),
                        func.sum(M.podium))
                .filter(M.manager_id == manager_id, M.chat_id == chat, M.modified == 0)
                .group_by(M.format).order_by(func.count().desc()).all())
        return [dict(format=f or "—", played=int(pl), wins=int(w or 0),
                     runs=int(r or 0), podiums=int(pod or 0))
                for f, pl, w, r, pod in rows]
    finally:
        s.close()


def _battle_rows(chat, battle_ids):
    """All stat rows (any manager) for the given battles — used for rivalry /
    rival comparison. Bounded to a manager's own battles by the caller."""
    if not battle_ids:
        return []
    M = HitFestManagerStat
    s = get_session()
    try:
        return [dict(battle_id=r.battle_id, manager_id=r.manager_id, tg_id=r.tg_id,
                     name=r.name, rank=r.rank, credited_runs=r.credited_runs,
                     sixes=r.sixes, fours=r.fours, podium=r.podium,
                     outright_win=r.outright_win, completed_at=r.completed_at)
                for r in s.query(M).filter(M.chat_id == chat,
                                           M.battle_id.in_(list(battle_ids)))]
    finally:
        s.close()


def top_rivals(manager_id, chat, limit=5):
    """Opponents this manager has shared the most battles with, and how often the
    manager finished above / level / below them (finishing position, NOT outright
    battle wins — those are distinct)."""
    mine = manager_battle_ids(manager_id, chat)
    rows = _battle_rows(chat, mine)
    by_battle = {}
    for r in rows:
        by_battle.setdefault(r["battle_id"], []).append(r)
    tally = {}
    for bid, players in by_battle.items():
        me = next((p for p in players if p["manager_id"] == manager_id), None)
        if not me:
            continue
        for p in players:
            if p["manager_id"] == manager_id:
                continue
            t = tally.setdefault(p["manager_id"], dict(manager_id=p["manager_id"],
                     name=p["name"], tg_id=p["tg_id"], shared=0, above=0, level=0, below=0))
            t["name"], t["tg_id"] = p["name"], p["tg_id"]
            t["shared"] += 1
            if me["rank"] < p["rank"]:
                t["above"] += 1
            elif me["rank"] == p["rank"]:
                t["level"] += 1
            else:
                t["below"] += 1
    return sorted(tally.values(), key=lambda t: (-t["shared"], -t["above"]))[:limit]


def head_to_head(a_id, b_id, chat):
    """Rivalry comparison over battles BOTH managers played (Topic 28). Distinguishes
    finishing above the rival from winning the whole battle outright."""
    a_ids = set(manager_battle_ids(a_id, chat))
    b_ids = set(manager_battle_ids(b_id, chat))
    shared = sorted(a_ids & b_ids)
    if not shared:
        return dict(shared=0)
    rows = _battle_rows(chat, shared)
    by_battle = {}
    for r in rows:
        by_battle.setdefault(r["battle_id"], {})[r["manager_id"]] = r
    out = dict(shared=0, a_above=0, b_above=0, level=0, a_wins=0, b_wins=0,
               a_runs=0, b_runs=0, a_sixes=0, b_sixes=0, a_fours=0, b_fours=0,
               a_best=0, b_best=0, a_podiums=0, b_podiums=0, a_pos=0, b_pos=0,
               recent=[], a_name=None, b_name=None, a_tg=None, b_tg=None)
    for bid in shared:
        pair = by_battle.get(bid, {})
        ra, rb = pair.get(a_id), pair.get(b_id)
        if not ra or not rb:
            continue
        out["shared"] += 1
        out["a_name"], out["a_tg"] = ra["name"], ra["tg_id"]
        out["b_name"], out["b_tg"] = rb["name"], rb["tg_id"]
        if ra["rank"] < rb["rank"]:
            out["a_above"] += 1; winner = "a"
        elif rb["rank"] < ra["rank"]:
            out["b_above"] += 1; winner = "b"
        else:
            out["level"] += 1; winner = "="
        out["a_wins"] += int(ra["outright_win"]); out["b_wins"] += int(rb["outright_win"])
        out["a_runs"] += ra["credited_runs"]; out["b_runs"] += rb["credited_runs"]
        out["a_sixes"] += ra["sixes"]; out["b_sixes"] += rb["sixes"]
        out["a_fours"] += ra["fours"]; out["b_fours"] += rb["fours"]
        out["a_best"] = max(out["a_best"], ra["credited_runs"])
        out["b_best"] = max(out["b_best"], rb["credited_runs"])
        out["a_podiums"] += ra["podium"]; out["b_podiums"] += rb["podium"]
        out["a_pos"] += ra["rank"]; out["b_pos"] += rb["rank"]
        out["recent"].append(winner)
    n = out["shared"] or 1
    out["a_avg_pos"] = round(out["a_pos"] / n, 1)
    out["b_avg_pos"] = round(out["b_pos"] / n, 1)
    out["recent"] = out["recent"][-6:]
    return out


def rivalry_preview(chat, manager_ids, min_shared=3):
    """A compact one-line preview for the most-established rivalry among the
    managers entering a battle (Topic 28), or None. Computed ONCE at
    batting_order; read-only, isolated to HitFest, never affects gameplay.
    'Finishes' are finishing-above counts, distinct from outright battle wins."""
    ids = [m for m in dict.fromkeys(manager_ids) if m]
    if len(ids) < 2 or len(ids) > 10:
        return None
    best = None
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            h = head_to_head(ids[i], ids[j], chat)
            if h.get("shared", 0) >= min_shared and (best is None or h["shared"] > best["shared"]):
                best = h
    if not best:
        return None
    return (f'⚔️ Rivalry: {best.get("a_name")} vs {best.get("b_name")} — '
            f'finishes {best["a_above"]}–{best["b_above"]} (level {best["level"]}) '
            f'across {best["shared"]} battles')


def career(manager_id, chat):
    """Aggregate career card for one manager from the indexed fact table (no JSON
    load): headline totals, medals, rates, bests and the recent-form list. Returns
    ``None`` when the manager has no completed battles here."""
    from sqlalchemy import func
    M = HitFestManagerStat
    s = get_session()
    try:
        agg = (s.query(
            func.count().label("played"),
            func.sum(M.outright_win), func.sum(M.shared_top), func.sum(M.podium),
            func.sum(M.credited_runs), func.sum(M.raw_runs), func.sum(M.balls_faced),
            func.sum(M.sixes), func.sum(M.fours), func.sum(M.nines),
            func.sum(M.boundaries), func.sum(M.dismissals), func.max(M.best_over),
            func.sum(M.cxp), func.max(M.victory_margin),
            func.sum(M.over36), func.sum(M.six_sixes_overs),
            func.max(M.longest_six_streak), func.max(M.longest_boundary_streak),
            func.sum(M.over30), func.sum(M.final_ball_win))
            # Topic 35: career is a STANDARD record — exclude power-card battles.
            .filter(M.manager_id == manager_id, M.chat_id == chat, M.modified == 0)).one()
        played = int(agg[0] or 0)
        if not played:
            return None
        golds = int(s.query(func.count()).filter(M.manager_id == manager_id,
                    M.chat_id == chat, M.modified == 0, M.medal == 1).scalar() or 0)
        silvers = int(s.query(func.count()).filter(M.manager_id == manager_id,
                      M.chat_id == chat, M.modified == 0, M.medal == 2).scalar() or 0)
        bronzes = int(s.query(func.count()).filter(M.manager_id == manager_id,
                      M.chat_id == chat, M.modified == 0, M.medal == 3).scalar() or 0)
        # Recent form: last N placements, newest first.
        recent = (s.query(M.rank, M.medal, M.n_players)
                  .filter(M.manager_id == manager_id, M.chat_id == chat, M.modified == 0)
                  .order_by(M.completed_at.desc(), M.battle_id.desc()).limit(8).all())
        name_tg = _latest_names(s, chat, [manager_id]).get(manager_id, ("?", 0))
        wins = int(agg[1] or 0)
        balls, outs = int(agg[6] or 0), int(agg[11] or 0)
        rate_runs, rate_balls, rate_outs = (s.query(
            func.sum(M.raw_runs), func.sum(M.balls_faced), func.sum(M.dismissals))
            .filter_by(manager_id=manager_id, chat_id=chat, modified=0, has_rounds=1).one())
        return dict(
            manager_id=manager_id, name=name_tg[0], tg_id=name_tg[1],
            played=played, wins=wins, shared_tops=int(agg[2] or 0),
            podiums=int(agg[3] or 0), win_rate=round(100.0 * wins / played, 1),
            podium_rate=round(100.0 * int(agg[3] or 0) / played, 1),
            credited_runs=int(agg[4] or 0), raw_runs=rate_runs, balls_faced=balls, rate_balls=rate_balls,
            sixes=int(agg[7] or 0), fours=int(agg[8] or 0), nines=int(agg[9] or 0),
            boundaries=int(agg[10] or 0), dismissals=outs, best_over=int(agg[12] or 0),
            cxp=int(agg[13] or 0), biggest_margin=int(agg[14] or 0),
            over36=int(agg[15] or 0), six_sixes_overs=int(agg[16] or 0),
            longest_six_streak=int(agg[17] or 0), longest_boundary_streak=int(agg[18] or 0),
            over30=int(agg[19] or 0), final_ball_wins=int(agg[20] or 0),
            golds=golds, silvers=silvers, bronzes=bronzes,
            strike_rate=(round(100.0 * rate_runs / rate_balls, 1) if rate_balls else None),
            average=(round(rate_runs / rate_outs, 1) if rate_outs else rate_runs),
            not_out_career=(rate_outs == 0),
            recent=[dict(rank=r, medal=m, n=n) for r, m, n in recent])
    finally:
        s.close()


# ── Ranked HitFest: RP + divisions (Topic 29) ─────────────────────────────────
# RP is an independent HitFest-only rating, driven ONLY by the idempotent
# HitFestRankedEvent ledger. Eligibility gates (standardized Classic format,
# ranked flag, manual participation, ≥2 distinct managers, completed, not already
# processed) and a familiarity damping prevent farming weak/repeat opponents,
# AFK-opponent farming, self-matching and repeated reward processing. Validation
# is long-term behavioural (see tests), not arbitrary fixed deltas.

_RANKED_RECENT_WINDOW = 20          # ranked battles looked back on for familiarity
_FAMILIARITY_WEIGHT = 0.15          # per prior encounter with a current opponent


def _ranked_familiarity(session, manager_id, chat, opponent_ids):
    """Anti-farming damping in (0, 1]: shrinks a manager's gain when their recent
    ranked opponents are the same few people. 1.0 against all-fresh opponents;
    smaller the more often the current opponents recur in the manager's recent
    ranked history."""
    if not opponent_ids:
        return 1.0
    recent = [bid for (bid,) in session.query(HitFestRankedEvent.battle_id)
              .filter_by(manager_id=manager_id, chat_id=chat)
              .order_by(HitFestRankedEvent.created_at.desc(),
                        HitFestRankedEvent.battle_id.desc())
              .limit(_RANKED_RECENT_WINDOW)]
    if not recent:
        return 1.0
    opp = set(opponent_ids)
    rows = (session.query(HitFestManagerStat.manager_id)
            .filter(HitFestManagerStat.chat_id == chat,
                    HitFestManagerStat.battle_id.in_(recent),
                    HitFestManagerStat.manager_id.in_(list(opp))))
    repeat = sum(1 for (_mid,) in rows)
    return 1.0 / (1.0 + _FAMILIARITY_WEIGHT * repeat)


def apply_ranked(battle):
    """Apply ranked RP for one completed battle (idempotent). Returns the number
    of managers rated, 0 if the battle is not ranked-eligible or already in the
    ledger. A ranked battle is eligible only when it is completed, flagged
    ``ranked``, in a standardized Classic format, and has ≥2 DISTINCT managers who
    met the manual-participation bar (AFK / auto-only managers earn no RP and are
    not counted as opponents, so an AFK alt cannot be farmed)."""
    from services import hitfest_ranking as RK
    from services import hitfest_modes as MO
    if not battle or battle.get("status") != "completed":
        return 0
    state = battle.get("state") or {}
    if not state.get("ranked") or not MO.ranked_eligible(state.get("format")):
        return 0
    # Topic 35 defence in depth: a power-card (MODIFIED) battle never earns RP,
    # even if some future path left the ranked flag set.
    from services import hitfest_powercards as _PC
    if _PC.battle_used_any(state):
        return 0
    standings = E.standings(state)
    elig = [(rk, p) for rk, p in standings if E.manual_ok(p)]
    ids = {p["user"] for _, p in elig}
    if len(ids) < 2:
        return 0
    s = get_session()
    try:
        # Idempotency: any ledger row for this battle means it was already rated.
        if s.query(HitFestRankedEvent.id).filter_by(battle_id=battle["id"]).first():
            return 0
        now = int(time.time())
        profiles = {}
        for mid in ids:
            prof = (s.query(HitFestManagerProfile)
                    .filter_by(manager_id=mid, chat_id=battle["chat"]).first())
            if not prof:
                prof = HitFestManagerProfile(
                    manager_id=mid, chat_id=battle["chat"], rp=RK.START_RP,
                    peak_rp=RK.START_RP, ranked_battles=0, provisional=1, updated_at=now)
                s.add(prof)
                s.flush()
            profiles[mid] = prof
        entries = []
        for rk, p in elig:
            mid = p["user"]
            prof = profiles[mid]
            fam = _ranked_familiarity(s, mid, battle["chat"],
                                      [o for o in ids if o != mid])
            entries.append(dict(manager_id=mid, rank=rk, rp=prof.rp,
                                 provisional=bool(prof.provisional), familiarity=fam))
        deltas = RK.rank_deltas(entries)
        for mid, delta in deltas.items():
            prof = profiles[mid]
            new_rp = RK.apply_floor(prof.rp + delta)
            prof.rp = new_rp
            prof.peak_rp = max(int(prof.peak_rp or 0), new_rp)
            prof.ranked_battles = int(prof.ranked_battles or 0) + 1
            prof.provisional = 0 if prof.ranked_battles >= RK.PROVISIONAL_BATTLES else 1
            prof.updated_at = now
            s.add(HitFestRankedEvent(battle_id=battle["id"], manager_id=mid,
                                     chat_id=battle["chat"], delta=delta,
                                     rp_after=new_rp, created_at=now))
        s.commit()
        return len(deltas)
    finally:
        s.close()


def ranked_profile(manager_id, chat):
    """A manager's ranked account: rp, peak, division, provisional, ladder rank,
    equipped title. ``None`` when the manager has no ranked profile yet."""
    from services import hitfest_ranking as RK
    from sqlalchemy import func
    s = get_session()
    try:
        prof = (s.query(HitFestManagerProfile)
                .filter_by(manager_id=manager_id, chat_id=chat).first())
        if not prof or not prof.ranked_battles:
            return None
        ahead = int(s.query(func.count()).filter(
            HitFestManagerProfile.ranked_battles > 0, HitFestManagerProfile.chat_id == chat,
            HitFestManagerProfile.rp > prof.rp).scalar() or 0)
        total = int(s.query(func.count()).filter(
            HitFestManagerProfile.ranked_battles > 0, HitFestManagerProfile.chat_id == chat).scalar() or 0)
        return dict(manager_id=manager_id, rp=int(prof.rp), peak_rp=int(prof.peak_rp),
                    ranked_battles=int(prof.ranked_battles),
                    provisional=bool(prof.provisional),
                    division=RK.division(prof.rp), rank=ahead + 1, total=total,
                    next_floor=RK.next_division_floor(prof.rp),
                    equipped_title=prof.equipped_title)
    finally:
        s.close()


def ranked_leaderboard(chat, limit=10, offset=0):
    """Top ranked managers by RP (established first within equal RP is not
    needed — RP already encodes it). Returns ``(rows, has_more)`` with
    ``{manager_id, name, tg_id, rp, division, provisional}``."""
    from services import hitfest_ranking as RK
    s = get_session()
    try:
        q = (s.query(HitFestManagerProfile)
             .filter_by(chat_id=chat)
             .filter(HitFestManagerProfile.ranked_battles > 0)
             .order_by(HitFestManagerProfile.rp.desc(), HitFestManagerProfile.manager_id)
             .limit(limit + 1).offset(offset))
        page = q.all()
        has_more = len(page) > limit
        page = page[:limit]
        names = _latest_names(s, chat, [p.manager_id for p in page])
        rows = [dict(manager_id=p.manager_id,
                     name=names.get(p.manager_id, ("?", 0))[0],
                     tg_id=names.get(p.manager_id, ("?", 0))[1],
                     rp=int(p.rp), division=RK.division(p.rp),
                     provisional=bool(p.provisional)) for p in page]
        return rows, has_more
    finally:
        s.close()


# ── Achievements & career titles (Topic 30) ───────────────────────────────────
# Permanent cosmetic unlocks derived from committed career evidence; each unlocks
# exactly once (unique (manager_id, key)). Titles are display-only (no gameplay
# advantage) and equipped on the manager's profile. Evaluated at completion AFTER
# the fact rows are materialised, so the career aggregates include this battle.

def _win_streak(session, manager_id, chat):
    """Longest run of consecutive OUTRIGHT wins in chronological order."""
    rows = (session.query(HitFestManagerStat.outright_win)
            .filter(HitFestManagerStat.manager_id == manager_id,
                    HitFestManagerStat.chat_id == chat, HitFestManagerStat.modified == 0)
            .order_by(HitFestManagerStat.completed_at.asc(),
                      HitFestManagerStat.battle_id.asc()))
    best = cur = 0
    for (w,) in rows:
        cur = cur + 1 if w else 0
        best = max(best, cur)
    return best


def _rival_above_max(manager_id, chat):
    """Most times this manager has finished ABOVE a single rival (Rival Slayer)."""
    return max((r["above"] for r in top_rivals(manager_id, chat, limit=50)), default=0)


def _weekly_titles(session, manager_id, chat):
    return int(session.query(func.count()).filter(
        HitFestChampionship.chat_id == chat,
        HitFestChampionship.manager_id == manager_id,
        HitFestChampionship.rank == 1).scalar() or 0)


def _predict_signals(session, tg, chat):
    """As a predictor: resolved predictions, accuracy. As a subject: how often the
    crowd predicted this manager to win (resolved polls only)."""
    resolved = (session.query(HitFestPrediction.correct)
                .filter(HitFestPrediction.chat_id == chat,
                        HitFestPrediction.voter_tg == tg,
                        HitFestPrediction.resolved == 1).all())
    eligible = len(resolved)
    correct = sum(1 for (c,) in resolved if c)
    acc = (100.0 * correct / eligible) if eligible else 0.0
    crowd = int(session.query(func.count()).filter(
        HitFestPrediction.chat_id == chat,
        HitFestPrediction.predicted_tg == tg,
        HitFestPrediction.resolved == 1).scalar() or 0)
    return eligible, acc, correct, crowd


def _achievement_context(session, manager_id, tg, chat):
    """Registered spectators can earn prediction titles before they bat."""
    elig, acc, _correct, crowd = _predict_signals(session, tg, chat)
    card = career(manager_id, chat)
    if not card:
        # Achievement predicates default missing career measures to zero.
        return dict(predict_eligible=elig, predict_accuracy=acc, crowd_votes=crowd)
    return dict(
        played=card["played"], wins=card["wins"], sixes=card["sixes"],
        fours=card["fours"], nines=card["nines"], boundaries=card["boundaries"],
        podiums=card["podiums"], best_over=card["best_over"],
        over36=card["over36"], over30=card.get("over30", 0),
        six_sixes_overs=card["six_sixes_overs"],
        final_ball_wins=card.get("final_ball_wins", 0),
        win_streak=_win_streak(session, manager_id, chat),
        rival_above_max=_rival_above_max(manager_id, chat),
        weekly_titles=_weekly_titles(session, manager_id, chat),
        predict_eligible=elig, predict_accuracy=acc, crowd_votes=crowd)


def _unlock_for_manager(session, manager_id, tg, chat, now):
    """Insert any newly-met achievements for one manager (caller commits).
    Returns the number of NEW unlocks."""
    from services import hitfest_achievements as ACH
    ctx = _achievement_context(session, manager_id, tg, chat)
    if not ctx:
        return 0
    met = ACH.evaluate(ctx)
    if not met:
        return 0
    have = {k for (k,) in session.query(HitFestAchievement.key)
            .filter_by(manager_id=manager_id)}
    n = 0
    for key in met - have:
        session.add(HitFestAchievement(manager_id=manager_id, chat_id=chat,
                                       key=key, unlocked_at=now))
        n += 1
    return n


def unlock_achievements(battle):
    """Insert any newly-met achievement unlocks for each manager in a completed
    battle (idempotent: unique ``(manager_id, key)``; existing keys are skipped).
    Returns the number of NEW unlocks."""
    if not battle or battle.get("status") != "completed":
        return 0
    players = (battle.get("state") or {}).get("players") or []
    if not players:
        return 0
    chat = battle["chat"]
    s = get_session()
    try:
        n = 0
        now = int(time.time())
        from models import User
        voters = (s.query(User.id, User.telegram_id)
                  .join(HitFestPrediction, HitFestPrediction.voter_tg == User.telegram_id)
                  .filter(HitFestPrediction.battle_id == battle["id"],
                          HitFestPrediction.resolved == 1))
        managers = {p.get("user"): p.get("tg") for p in players}
        managers.update(voters.all())
        for mid, tg in managers.items():
            if mid is None:
                continue
            n += _unlock_for_manager(s, mid, tg, chat, now)
        s.commit()
        return n
    finally:
        s.close()


def unlocked_achievements(manager_id, chat=None):
    """The set of achievement keys a manager has unlocked (career-global)."""
    s = get_session()
    try:
        return {k for (k,) in s.query(HitFestAchievement.key)
                .filter_by(manager_id=manager_id)}
    finally:
        s.close()


def get_equipped_title(manager_id, chat):
    """The manager's equipped cosmetic title, or ``None``."""
    s = get_session()
    try:
        prof = (s.query(HitFestManagerProfile)
                .filter_by(manager_id=manager_id, chat_id=chat).first())
        return prof.equipped_title if prof else None
    finally:
        s.close()


def equipped_titles(chat, manager_ids):
    """Equipped titles for several managers at once (one indexed query), for
    decorating leaderboards. ``{manager_id: title}`` for those with one set."""
    ids = [m for m in dict.fromkeys(manager_ids) if m is not None]
    if not ids:
        return {}
    s = get_session()
    try:
        rows = (s.query(HitFestManagerProfile.manager_id,
                        HitFestManagerProfile.equipped_title)
                .filter(HitFestManagerProfile.chat_id == chat,
                        HitFestManagerProfile.manager_id.in_(ids),
                        HitFestManagerProfile.equipped_title.isnot(None)))
        return {mid: t for mid, t in rows if t}
    finally:
        s.close()


def equip_title(manager_id, chat, title):
    """Equip (or clear, with ``title=None``) a cosmetic title. A non-None title
    must correspond to an achievement the manager has unlocked. Creates a profile
    for a manager who earned a title without ever playing ranked. Returns True on
    success, False if the title isn't unlocked. Cosmetic only."""
    from services import hitfest_ranking as RK
    from services import hitfest_achievements as ACH
    s = get_session()
    try:
        if title is not None:
            have = {k for (k,) in s.query(HitFestAchievement.key)
                    .filter_by(manager_id=manager_id)}
            if title not in {ACH.title(k) for k in have}:
                return False
        prof = (s.query(HitFestManagerProfile)
                .filter_by(manager_id=manager_id, chat_id=chat).first())
        now = int(time.time())
        if not prof:
            prof = HitFestManagerProfile(
                manager_id=manager_id, chat_id=chat, rp=RK.START_RP,
                peak_rp=RK.START_RP, ranked_battles=0, provisional=1, updated_at=now)
            s.add(prof)
        prof.equipped_title = title
        prof.updated_at = now
        s.commit()
        return True
    finally:
        s.close()


# ── Daily & weekly challenges (Topic 31) ──────────────────────────────────────
# Progress is driven ONLY by committed battle evidence (the fact row + player
# state); each battle contributes at most once per challenge (the row's
# ``applied_battles`` guard), so re-running the completion hook never
# double-counts. Rewards auto-credit through the capped, idempotent CXP path,
# keyed per (period, challenge, manager); if the daily cap blocks a credit the
# challenge is left unclaimed so it retries later.

_CHALLENGE_XP_DAILY_LIMIT = 10          # per-activity event cap for challenge CXP


def challenge_period_key(kind, now=None):
    from services import community_xp_service as CX
    if isinstance(now, (float, int)):
        from datetime import datetime
        now = datetime.utcfromtimestamp(now)
    if kind == "daily":
        return "d:" + CX.ist_today_str(now)
    return "w:" + CX.week_start_utc(now).strftime("%Y-%m-%d")


def active_challenge_keys(kind, now=None):
    from services import hitfest_challenges as CH
    return CH.current_keys(kind, challenge_period_key(kind, now))


def _credit_challenges(session, mid, chat):
    """Retry earned rewards even when a new battle adds no matching progress."""
    from services import hitfest_challenges as CH
    from services import community_xp_service as CX
    session.flush()
    rows = (session.query(HitFestChallenge)
            .filter_by(manager_id=mid, chat_id=chat, claimed=0)
            .filter(HitFestChallenge.progress >= HitFestChallenge.target)
            .order_by(HitFestChallenge.id).all())
    for row in rows:
        key = f"hitfest-chal:{row.period_key}:{row.challenge_key}:{mid}"
        res = CX.award_xp(mid, "hitfest_challenge", CH.reward(row.challenge_key),
                          key, chat_id=chat, activity_daily_limit=_CHALLENGE_XP_DAILY_LIMIT,
                          session=session)
        if res.get("reason") in ("error", "exception"):
            raise RuntimeError("challenge credit failed")
        if res.get("credited") or res.get("duplicate"):
            row.claimed = 1


def advance_challenges(battle, now=None):
    """Advance each participant's active daily/weekly challenges from one
    completed battle (idempotent per battle). Auto-credits the reward when a
    target is first met. Returns the number of challenge rows advanced."""
    from services import hitfest_challenges as CH
    from services import hitfest_stats as ST
    if not battle or battle.get("status") != "completed":
        return 0
    state = battle.get("state") or {}
    players = state.get("players") or []
    if not players:
        return 0
    chat = battle["chat"]
    bid = battle["id"]
    ts = int(now if now is not None else time.time())
    fact = {r["manager_id"]: r for r in ST.extract(battle)}
    periods = []
    for kind in ("daily", "weekly"):
        pk = challenge_period_key(kind, now)
        periods.append((kind, pk, CH.current_keys(kind, pk)))
    s = get_session()
    try:
        advanced = 0
        for p in players:
            mid, tg = p.get("user"), p.get("tg")
            fr = fact.get(mid)
            if mid is None or not fr:
                continue
            metrics = CH.metrics_from(fr, p)
            for kind, pk, keys in periods:
                for ckey in keys:
                    contrib = CH.measure(ckey, metrics)
                    if contrib <= 0:
                        continue
                    row = (s.query(HitFestChallenge)
                           .filter_by(manager_id=mid, period_key=pk,
                                      challenge_key=ckey).first())
                    if row is None:
                        row = HitFestChallenge(
                            manager_id=mid, chat_id=chat, period_key=pk, kind=kind,
                            challenge_key=ckey, progress=0, target=CH.target(ckey),
                            claimed=0, applied_battles="[]", updated_at=ts)
                        s.add(row)
                        s.flush()
                    applied = json.loads(row.applied_battles or "[]")
                    if bid not in applied:
                        row.progress = min(int(row.target), int(row.progress) + contrib)
                        applied.append(bid)
                        row.applied_battles = json.dumps(applied)
                        row.updated_at = ts
                        advanced += 1
            _credit_challenges(s, mid, chat)
        s.commit()
        return advanced
    finally:
        s.close()


def challenge_board(manager_id, chat, now=None):
    """The requester's active daily + weekly challenges with progress (for
    ``/hitchallenges``). Reads only committed progress rows; shows the active set
    even where the manager has no row yet (progress 0). Returns
    ``[{key, label, kind, progress, target, claimed, reward}]``."""
    from services import hitfest_challenges as CH
    board = []
    s = get_session()
    try:
        _credit_challenges(s, manager_id, chat)
        s.commit()
        for kind in ("daily", "weekly"):
            pk = challenge_period_key(kind, now)
            for ckey in CH.current_keys(kind, pk):
                row = (s.query(HitFestChallenge)
                       .filter_by(manager_id=manager_id, period_key=pk,
                                  challenge_key=ckey).first())
                board.append(dict(
                    key=ckey, label=CH.label(ckey), kind=kind,
                    progress=int(row.progress) if row else 0,
                    target=CH.target(ckey),
                    claimed=bool(row.claimed) if row else False,
                    reward=CH.reward(ckey)))
        return board
    finally:
        s.close()


# ── Weekly championship (Topic 32) ────────────────────────────────────────────
# Lazy, idempotent finalization from the fact table (a read-only pass — career
# statistics are never erased by a weekly reset). Week boundaries use a
# configurable IANA timezone (``hitfest.week_tz``), defaulting to the existing
# IST week. Normalized scoring (hitfest_championship) keeps a longer format from
# dominating; each manager's best N (default 10) performances count.

_IST_OFFSET_SECS = 19800        # +05:30, matching the rest of the bot's IST weeks


def _week_tz():
    from services import community_config_service as C
    try:
        return C.get("hitfest.week_tz", None)
    except Exception:
        return None


def _week_bounds(now_epoch, tz_name):
    """``(start_epoch, week_key, monday_date_str)`` for the week containing
    ``now_epoch``. A configured IANA tz uses local Mondays; otherwise the shared
    IST week (so championship weeks line up with CXP/leaderboard weeks)."""
    import datetime as dt
    if tz_name:
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(tz_name)
            local = dt.datetime.fromtimestamp(now_epoch, tz)
            monday = (local - dt.timedelta(days=local.weekday())).replace(
                hour=0, minute=0, second=0, microsecond=0)
            iso = monday.isocalendar()
            return (int(monday.timestamp()), f"{iso[0]:04d}-W{iso[1]:02d}",
                    monday.strftime("%Y-%m-%d"))
        except Exception:
            pass
    import calendar
    from services import community_xp_service as CX
    nowdt = dt.datetime.utcfromtimestamp(now_epoch)
    start_epoch = int(calendar.timegm(CX.week_start_utc(nowdt).utctimetuple()))
    monday_ist = dt.datetime.utcfromtimestamp(start_epoch + _IST_OFFSET_SECS)
    iso = monday_ist.isocalendar()
    return start_epoch, f"{iso[0]:04d}-W{iso[1]:02d}", monday_ist.strftime("%Y-%m-%d")


def _stat_row_dict(r):
    return dict(manager_id=r.manager_id, tg_id=r.tg_id, name=r.name,
                credited_runs=r.credited_runs, balls_faced=r.balls_faced,
                outright_win=r.outright_win, shared_top=r.shared_top,
                podium=r.podium, sixes=r.sixes, best_over=r.best_over,
                completed_at=r.completed_at, battle_id=r.battle_id)


def _name_for_tg(session, tg):
    from models import User
    row = session.query(User.username, User.first_name).filter_by(telegram_id=tg).first()
    if not row:
        return None
    return ("@" + row[0]) if row[0] else (row[1] or None)


def _week_prediction_awards(session, chat, battle_ids, name_by_tg):
    """(best_predictor, peoples_champion) for a week, from resolved predictions on
    its battles. Both are ``None`` when there's no supporting evidence."""
    if not battle_ids:
        return None, None
    rows = (session.query(HitFestPrediction.voter_tg, HitFestPrediction.predicted_tg,
                          HitFestPrediction.correct)
            .filter(HitFestPrediction.chat_id == chat,
                    HitFestPrediction.resolved == 1,
                    HitFestPrediction.battle_id.in_(list(battle_ids))).all())
    if not rows:
        return None, None
    by_voter, by_pick = {}, {}
    for voter, pick, correct in rows:
        v = by_voter.setdefault(voter, [0, 0])
        v[0] += 1
        v[1] += int(bool(correct))
        by_pick[pick] = by_pick.get(pick, 0) + 1
    best_predictor = None
    rated = [(v, n, c) for v, (n, c) in by_voter.items() if n >= 3]
    if rated:
        v, n, c = max(rated, key=lambda t: (t[2] / t[1], t[1]))
        name = name_by_tg.get(v) or _name_for_tg(session, v) or f"tg:{v}"
        best_predictor = dict(name=name, detail=f'{c}/{n} correct')
    if by_pick:
        pick, votes = max(by_pick.items(), key=lambda kv: kv[1])
        name = name_by_tg.get(pick) or _name_for_tg(session, pick) or f"tg:{pick}"
        peoples_champion = dict(name=name, detail=f'{votes} backers')
        return best_predictor, peoples_champion
    return best_predictor, None


def _championship_facts(session, chat):
    """Match the RP requirement of two distinct eligible opponents in a battle."""
    from services.hitfest_modes import RANKED_FORMATS
    M = HitFestManagerStat
    eligible = (M.chat_id == chat, M.ranked == 1, M.modified == 0,
                M.format.in_(RANKED_FORMATS), M.manual_ok == 1)
    battles = (session.query(M.battle_id).filter(*eligible)
               .group_by(M.battle_id).having(func.count(func.distinct(M.manager_id)) >= 2))
    return session.query(M).filter(*eligible, M.battle_id.in_(battles))


def finalize_week(chat, now=None):
    """Finalize every finished, not-yet-finalized week for this chat from the
    ranked fact rows (idempotent on ``(chat, week_key, manager_id)``). Reads only;
    never touches career statistics. Returns the number of placement rows written."""
    from services import hitfest_championship as CP
    now_epoch = int(now if now is not None else time.time())
    tz = _week_tz()
    cur_start, _cur_key, _cur_mon = _week_bounds(now_epoch, tz)
    backfill(chat)
    incomplete = set()
    for bid in _pending_backfill_ids(chat):
        pending = load(battle_id=bid)
        if pending and pending["state"].get("ranked"):
            ts = pending["state"].get("completed_at")
            if not ts:
                return 0
            incomplete.add(_week_bounds(ts, tz)[1])
    s = get_session()
    try:
        rows = (_championship_facts(s, chat).filter(
            HitFestManagerStat.completed_at > 0,
            HitFestManagerStat.completed_at < cur_start).all())
        if not rows:
            return 0
        existing = {wk for (wk,) in s.query(HitFestChampionship.week_key)
                    .filter_by(chat_id=chat).distinct()}
        groups = {}
        for r in rows:
            _st, wk, _mon = _week_bounds(r.completed_at, tz)
            groups.setdefault(wk, []).append(r)
        written = 0
        for wk, grp in groups.items():
            if wk in existing or wk in incomplete:
                continue
            dicts = [_stat_row_dict(r) for r in grp]
            table = CP.standings(dicts)
            name_by_tg = {d["tg_id"]: d["name"] for d in dicts}
            bp, pc = _week_prediction_awards(
                s, chat, {d["battle_id"] for d in dicts}, name_by_tg)
            awards = CP.category_awards(dicts, best_predictor=bp, peoples_champion=pc)
            for rank, d in enumerate(table, 1):
                s.add(HitFestChampionship(
                    chat_id=chat, week_key=wk, manager_id=d["manager_id"],
                    tg_id=d["tg_id"], name=(d["name"] or "")[:64], score=d["score"],
                    rank=rank, awards_json=(json.dumps(awards) if rank == 1 else "{}"),
                    finalized_at=now_epoch))
                written += 1
            if table:
                s.flush()        # make this week's placements visible to the unlock
                champ = table[0]
                _unlock_for_manager(s, champ["manager_id"], champ["tg_id"], chat, now_epoch)
        s.commit()
        return written
    except IntegrityError:
        s.rollback()
        return 0
    finally:
        s.close()


def current_week_standings(chat, now=None, limit=10):
    """Live standings for the in-progress week (not persisted). Returns
    ``(rows, week_label)``."""
    from services import hitfest_championship as CP
    now_epoch = int(now if now is not None else time.time())
    tz = _week_tz()
    cur_start, _wk, monday = _week_bounds(now_epoch, tz)
    s = get_session()
    try:
        rows = (_championship_facts(s, chat).filter(
            HitFestManagerStat.completed_at >= cur_start).all())
        table = CP.standings([_stat_row_dict(r) for r in rows])[:limit]
        return table, monday
    finally:
        s.close()


def latest_championship(chat):
    """The most recently finalized week: ``(week_key, rows, awards)`` or
    ``(None, [], {})``. ``rows`` are ``{rank, manager_id, name, score}``."""
    s = get_session()
    try:
        latest = (s.query(HitFestChampionship.week_key, HitFestChampionship.finalized_at)
                  .filter_by(chat_id=chat)
                  .order_by(HitFestChampionship.finalized_at.desc(),
                            HitFestChampionship.week_key.desc()).first())
        if not latest:
            return None, [], {}
        wk = latest[0]
        rows = (s.query(HitFestChampionship)
                .filter_by(chat_id=chat, week_key=wk)
                .order_by(HitFestChampionship.rank.asc()).all())
        awards = {}
        for r in rows:
            if r.rank == 1 and r.awards_json:
                try:
                    awards = json.loads(r.awards_json)
                except ValueError:
                    awards = {}
                break
        out = [dict(rank=r.rank, manager_id=r.manager_id, name=r.name,
                    score=r.score) for r in rows]
        return wk, out, awards
    finally:
        s.close()


def hall_of_fame(chat, limit=10):
    """Champions (rank 1) across finalized weeks, newest first:
    ``[{week_key, name, score}]``."""
    s = get_session()
    try:
        rows = (s.query(HitFestChampionship.week_key, HitFestChampionship.name,
                        HitFestChampionship.score, HitFestChampionship.finalized_at)
                .filter_by(chat_id=chat, rank=1)
                .order_by(HitFestChampionship.finalized_at.desc(),
                          HitFestChampionship.week_key.desc()).limit(limit).all())
        return [dict(week_key=wk, name=name, score=score) for wk, name, score, _ in rows]
    finally:
        s.close()


# ── Spectator predictions (Topic 33) ──────────────────────────────────────────
# Per-user winner predictions, recorded from non-anonymous poll_answer updates on
# the HitFest prediction poll (the last vote before close wins; a retraction
# clears it) and resolved at battle completion against the actual champion.
# Cancelled/void battles never reach completion, so their predictions stay
# unresolved and are excluded. No wagering/entry fee anywhere.

def find_prediction_battle(poll_id):
    """The live battle whose OPEN prediction poll is ``poll_id`` (scans the 0–1
    battles holding a group slot), or ``None`` — so the poll-answer handler
    ignores every non-HitFest poll. Returns ``{id, chat, option_tgs}``."""
    if not poll_id:
        return None
    s = get_session()
    try:
        rows = s.query(HitFestBattle).filter(HitFestBattle.active_slot.isnot(None)).all()
        for row in rows:
            try:
                state = json.loads(row.state_json)
            except ValueError:
                continue
            pp = state.get("prediction_poll") or {}
            if (row.status == "prediction" and not state.get("prediction_closed")
                    and (not row.deadline or time.time() < row.deadline)
                    and pp.get("poll_id") == poll_id and not pp.get("closed")):
                return dict(id=row.id, chat=row.chat_id,
                            option_tgs=pp.get("option_tgs") or [])
        return None
    finally:
        s.close()


def record_prediction(poll_id, voter_tg, option_ids):
    """Record (or update/clear) one spectator's prediction from a poll_answer.
    The last vote before close wins; an empty ``option_ids`` (retraction) clears
    it. Returns True when the vote was for a known, open HitFest poll."""
    info = find_prediction_battle(poll_id)
    if not info:
        return False
    option_tgs = info["option_tgs"]
    s = get_session()
    try:
        row = (s.query(HitFestPrediction)
               .filter_by(poll_id=poll_id, voter_tg=voter_tg).first())
        if not option_ids:
            if row:
                s.delete(row)
                s.commit()
            return True
        try:
            idx = int(option_ids[0])
        except (TypeError, ValueError):
            return False
        if idx < 0 or idx >= len(option_tgs):
            return False
        predicted = option_tgs[idx]
        now = int(time.time())
        if row:
            row.predicted_tg = predicted
            row.resolved = 0
            row.correct = 0
            row.unpopular = 0
        else:
            s.add(HitFestPrediction(
                poll_id=poll_id, voter_tg=voter_tg, predicted_tg=predicted,
                battle_id=info["id"], chat_id=info["chat"], created_at=now))
        s.commit()
        return True
    except IntegrityError:
        s.rollback()
        return False
    finally:
        s.close()


def resolve_predictions(battle):
    """At battle completion, mark each recorded prediction correct/incorrect vs
    the actual champion and flag ``unpopular`` when the winner wasn't the crowd
    favourite. Idempotent (only resolves unresolved rows). Returns the count
    resolved."""
    if not battle or battle.get("status") != "completed":
        return 0
    state = battle.get("state") or {}
    winner_tgs = {p["tg"] for rank, p in E.standings(state) if rank == 1}
    if not winner_tgs:
        return 0
    favourite = set(((state.get("prediction_poll") or {}).get("result") or {})
                    .get("winner_tgs") or [])
    unpopular = int(bool(favourite) and not (winner_tgs & favourite))
    s = get_session()
    try:
        rows = (s.query(HitFestPrediction)
                .filter_by(battle_id=battle["id"], resolved=0).all())
        n = 0
        for r in rows:
            r.correct = int(r.predicted_tg in winner_tgs)
            r.unpopular = unpopular
            r.resolved = 1
            n += 1
        s.commit()
        return n
    finally:
        s.close()


def prediction_stats_for(voter_tg, chat):
    """A spectator's prediction statistics (Topic 33), or ``None`` when they have
    no resolved predictions. Adds the most-supported manager's name and the
    voter's weekly/seasonal predictor rankings to the pure stats."""
    from services import hitfest_stats as ST
    s = get_session()
    try:
        rows = (s.query(HitFestPrediction)
                .filter_by(chat_id=chat, voter_tg=voter_tg, resolved=1).all())
        if not rows:
            return None
        data = ST.prediction_stats([
            dict(predicted_tg=r.predicted_tg, correct=r.correct,
                 unpopular=r.unpopular, created_at=r.created_at,
                 battle_id=r.battle_id) for r in rows])
        if data["most_supported_tg"] is not None:
            data["most_supported_name"] = (
                _name_for_tg(s, data["most_supported_tg"]) or
                f'tg:{data["most_supported_tg"]}')
        else:
            data["most_supported_name"] = None
        data["weekly"] = _predictor_rank(s, chat, voter_tg, "week")
        data["seasonal"] = _predictor_rank(s, chat, voter_tg, "month")
        return data
    finally:
        s.close()


def _predictor_rank(session, chat, voter_tg, window):
    """The voter's rank by CORRECT predictions among all predictors in the time
    window (min 3 to be ranked), as ``{rank, total}`` or ``None``."""
    floor = _window_floor(window)
    q = session.query(HitFestPrediction.voter_tg, HitFestPrediction.correct).filter(
        HitFestPrediction.chat_id == chat, HitFestPrediction.resolved == 1)
    if floor is not None:
        q = q.filter(HitFestPrediction.created_at >= floor)
    tally = {}
    for v, c in q:
        t = tally.setdefault(v, [0, 0])
        t[0] += 1
        t[1] += int(bool(c))
    ranked = {v: cor for v, (n, cor) in tally.items() if n >= 3}
    if voter_tg not in ranked:
        return None
    mine = ranked[voter_tg]
    ahead = sum(1 for cor in ranked.values() if cor > mine)
    return dict(rank=ahead + 1, total=len(ranked))
