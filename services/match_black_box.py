"""Read-only, multi-source tournament match evidence. Never settles matches."""
import hashlib
import json
import logging
import zlib
from datetime import datetime

logger = logging.getLogger(__name__)
MAX_RAW = 12 * 1024 * 1024
MAX_COMPRESSED = 2 * 1024 * 1024


def _json(raw):
    try:
        value = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        return value
    except (ValueError, TypeError):
        return None


def _state(raw, mid):
    value = _json(raw)
    if (isinstance(value, dict) and value.get("mode") == "cipl_approach"
            and value.get("tournament_id") and str(value.get("match_id")) == str(mid)
            and value.get("innings") in (1, 2)):
        return value
    return None


def _progress(state):
    return (state.get("innings"), state.get("current_over"), state.get("current_ball"),
            state.get("total_runs"), state.get("total_wickets"),
            len(state.get("record_deliveries") or []), state.get("target"))


def capture(session, mid, raw, version, previous=None):
    """Piggyback on committed state writes. Only scored progress, not prompt edits.

    Isolate recorder errors in a savepoint. Never lose a valid game save
    because an optional backup could not be written. The same DB is not a
    disaster-independent backup.
    """
    if not isinstance(raw, str) or "cipl_approach" not in raw or "tournament_id" not in raw:
        return
    state = _state(raw, mid)
    if state is None:
        return
    old = _state(previous, mid)
    # Separate savepoint: a Black Box failure must not suppress the mirror.
    from services.match_recorder import capture_over
    capture_over(session, mid, state, old)
    # Retain changes to actual player selections and the resume pointer too.
    # A same-score Impact substitution or captain handover is not cosmetic.
    meaningful = ("_na", "current_bowler", "batting_approach", "bowling_approach",
                  "bat_xi", "bowl_xi", "batting_order", "striker_idx", "non_striker_idx",
                  "captain_controllers", "bat_user_tg", "bowl_user_tg")
    if (old is not None and _progress(state) == _progress(old)
            and all(state.get(k) == old.get(k) for k in meaningful)):
        return
    try:
        data = raw.encode("utf-8")
        if len(data) > MAX_RAW:
            raise ValueError("Black Box checkpoint exceeds size limit")
        payload = zlib.compress(data, level=1)
        if len(payload) > MAX_COMPRESSED:
            raise ValueError("Compressed checkpoint exceeds size limit")
        from models import MatchBlackBoxCheckpoint as Checkpoint
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert
        dialect = session.get_bind().dialect.name
        insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}.get(dialect)
        if insert is None:
            return
        with session.begin_nested():
            session.execute(insert(Checkpoint).values(
                match_id=mid, digest=hashlib.sha256(data).hexdigest(),
                captured_at=datetime.utcnow(), innings=state["innings"],
                delivery_count=len(state.get("record_deliveries") or []),
                state_version=version, payload=payload
            ).on_conflict_do_nothing(index_elements=["match_id", "digest"]))
    except Exception:
        logger.warning("Black Box checkpoint not stored for match %s", mid, exc_info=True)


def _decode(row, mid):
    try:
        obj = zlib.decompressobj()
        raw = obj.decompress(row.payload, MAX_RAW + 1)
        if len(raw) > MAX_RAW or obj.unconsumed_tail or not obj.eof:
            return None
        if hashlib.sha256(raw).hexdigest() != row.digest:
            return None
        return _state(raw, mid)
    except Exception:
        return None


def latest_states(session, mid):
    """Recent intact snapshots, without throwing if the optional table is absent."""
    from models import MatchBlackBoxCheckpoint as Checkpoint
    try:
        with session.begin_nested():
            rows = (session.query(Checkpoint).filter_by(match_id=mid)
                    .order_by(Checkpoint.captured_at.desc(), Checkpoint.state_version.desc())
                    .limit(8).all())
            return [state for row in rows if (state := _decode(row, mid)) is not None]
    except Exception:
        logger.warning("Black Box lookup unavailable for %s", mid, exc_info=True)
        return []


def _score(state):
    if not state:
        return None
    if state["innings"] == 2:
        return (state.get("inn1_runs"), state.get("inn1_wickets"),
                state.get("total_runs"), state.get("total_wickets"))
    return (state.get("total_runs"), state.get("total_wickets"), None, None)


def _rank(state):
    # Compare gameplay progression, not wall time or a reset version number.
    return (state["innings"], int(state.get("current_over") or 0),
            int(state.get("current_ball") or 0), len(state.get("record_deliveries") or []),
            int(state.get("total_runs") or 0), int(state.get("total_wickets") or 0))


def _known(v):
    return "Unavailable" if v is None or v == "" else str(v)


def _line(label, value):
    return f"{label}: {_known(value)}"


def _public_rows(rows, fields):
    for row in rows or []:
        if isinstance(row, dict):
            yield " | ".join(f"{key}={_known(row[key])}" for key in fields if key in row)


BAT = ("name", "runs", "balls", "fours", "sixes", "out", "how_out", "sr")
BOWL = ("name", "overs", "maidens", "runs", "wickets", "econ")
DELIVERY = ("seq", "innings", "phase", "batter", "bowler", "legal", "team_runs",
            "bat_runs", "extra_type", "wicket", "how", "fielder", "dropped_catch", "drop_fielder")
PLAYER = ("name", "team_name", "batted", "bat_runs", "bat_balls", "bat_fours",
          "bat_sixes", "bat_out", "bowled", "bowl_wickets", "bowl_runs", "bowl_balls",
          "hattricks")


def _innings_report(innings):
    lines = []
    for inn in innings or []:
        if not isinstance(inn, dict):
            continue
        lines += ["", f"INNINGS {_known(inn.get('number'))} — {_known(inn.get('bat_team'))}",
                  f"{_known(inn.get('runs'))}/{_known(inn.get('wickets'))} ({_known(inn.get('overs'))})",
                  _line("Extras", inn.get("extras")), "Batting:"]
        lines += list(_public_rows(inn.get("batting"), BAT)) or ["Unavailable"]
        lines += ["Bowling:"] + (list(_public_rows(inn.get("bowling"), BOWL)) or ["Unavailable"])
    return lines


def inspect(mid, tg_id, chat_id, admin=False, *, debug=False):
    """Read persisted evidence only. Participants in original chat/DM or bot admin.

    Never dump raw state, hidden tactics, RNG seeds, credentials or exception
    stack traces. Return a public report and archive receipts for authorized users.
    """
    from database import get_session
    from models import (Match, MatchState, SavedMatch, MatchScorecard, TournamentMatch,
                        TournamentTeam, MatchScorecardImage, MatchEvidenceArchive, User)
    from services.match_webapp_service import approach_scorecard
    from services import cipl_match
    session = get_session()
    try:
        match = session.get(Match, mid)
        if not match:
            if not admin:
                raise ValueError("Tournament match not found. Use the internal Match ID, not fixture number.")
            return {"text": f"CMU MATCH EVIDENCE REPORT\nMatch #{mid}\nNO MATCH ROW FOUND\n"
                    "The internal match ID may be incorrect or the match may have been deleted. "
                    "Try the tournament/fixture number or search external backups and original chat artifacts.\n"
                    "No match data was inferred.\n", "status": "NO MATCH ROW FOUND",
                    "source": "None", "match_status": None, "fixture_status": None,
                    "archives": {}, "warnings": ["Verify the internal match ID."]}
        if not match.tournament_id:
            raise ValueError("This is not a recorded tournament match.")
        participants = {u.telegram_id for u in session.query(User).filter(User.id.in_([match.user1_id, match.user2_id]))}
        if not admin and (tg_id not in participants or (chat_id != tg_id and chat_id != match.chat_id)):
            raise PermissionError("Only match participants or bot admins can inspect this match.")
        if debug and not admin:
            raise PermissionError("Technical diagnostics are bot-admin only.")
        live = session.query(MatchState).filter_by(match_id=mid).first()
        saved = session.query(SavedMatch).filter_by(match_id=mid).first()
        final = session.query(MatchScorecard).filter_by(match_id=mid).first()
        card = _json(final.scorecard_json) if final else None
        card = card if isinstance(card, dict) else {}
        fixtures = session.query(TournamentMatch).filter_by(match_id=mid, tournament_id=match.tournament_id).all()
        fixture = fixtures[0] if len(fixtures) == 1 else None
        images = session.query(MatchScorecardImage).filter_by(match_id=mid).all()
        box = latest_states(session, mid)
        candidates = [("Final scorecard state", _state(card.get("arena_state"), mid)),
                      ("Live state", _state(live.state_json, mid) if live else None),
                      ("Saved match", _state(saved.state_json, mid) if saved else None)]
        candidates += [("Black Box", state) for state in box]
        # Never let an old snapshot from another tournament or fixture enter the report.
        candidates = [(src, st) for src, st in candidates if st and
                      str(st.get("tournament_id")) == str(match.tournament_id) and
                      (not fixture or not st.get("reserved_fixture_id") or
                       str(st["reserved_fixture_id"]) == str(fixture.id))]
        candidates.sort(key=lambda pair: _rank(pair[1]), reverse=True)
        source, state = candidates[0] if candidates else ("None", None)
        warnings = []
        if len(fixtures) > 1:
            warnings.append("Multiple linked fixtures — official accounting ambiguous.")
        official = (fixture.inn1_runs, fixture.inn1_wickets, fixture.inn2_runs, fixture.inn2_wickets) if fixture and fixture.status == "completed" else None
        if state and official and _score(state) != official:
            warnings.append("Latest state differs from official fixture; shown separately, never merged.")
        if len(candidates) > 1:
            terminal_scores = {_score(st) for _, st in candidates
                if st.get("innings") == 2 and cipl_match.is_innings_over(st)}
            if len(terminal_scores) > 1:
                warnings.append("Conflicting finished checkpoints — manual review required.")
        try:
            with session.begin_nested():
                receipts = {a.kind: a.file_id for a in session.query(MatchEvidenceArchive).filter_by(match_id=mid)}
        except Exception:
            receipts = {}
        lines = ["CMU MATCH EVIDENCE REPORT", f"Match #{mid} | Tournament #{match.tournament_id}",
                 _line("Match status", match.status), _line("End reason", match.end_reason),
                 _line("Fixture number", fixture.match_no if fixture else None),
                 _line("Fixture status", fixture.status if fixture else None),
                 _line("Checkpoint source", source),
                 f"Black Box intact recent checkpoints: {len(box)}",
                 f"Live state: {'present' if live else 'absent'} | Saved match: {'present' if saved else 'absent'}",
                 f"Final scorecard: {'present' if card else 'absent'} | Archived cards: {len(images)}",
                 f"Indexed storage files: {len(receipts)}"]
        evidence = bool(state or card.get("innings"))
        lines += ["", "OFFICIAL ACCOUNTING (stored rows, not inferred)"]
        if fixture:
            for n, team_id in ((1, fixture.team1_id), (2, fixture.team2_id)):
                team = session.get(TournamentTeam, team_id) if team_id else None
                lines.append(f"Innings {n} / team slot: {_known(team.name if team else None)} | "
                    f"{_known(getattr(fixture, f'inn{n}_runs'))}/{_known(getattr(fixture, f'inn{n}_wickets'))} | "
                    f"Legal balls: {_known(getattr(fixture, f'inn{n}_balls'))}")
            lines.append(_line("Recorded result", fixture.result_text))
            evidence |= any(getattr(fixture, f"inn{n}_runs") is not None for n in (1, 2))
        if any(v is not None for v in (match.inn1_runs, match.inn2_runs)):
            evidence = True
            lines.append(f"Match row scores: {_known(match.inn1_runs)}/{_known(match.inn1_wickets)}; "
                         f"{_known(match.inn2_runs)}/{_known(match.inn2_wickets)}")
        if card.get("innings"):
            lines += ["", "PERSISTED FINAL SCORECARD", _line("Recorded result", final.result_text)]
            lines += _innings_report(card["innings"])
            if card.get("super_over"):
                lines += ["Super Over (stored summary):", json.dumps(card["super_over"], ensure_ascii=False, default=str)]
        if state:
            lines += ["", "LATEST RECOVERABLE GAMEPLAY SNAPSHOT — " + source,
                      _line("Innings", state.get("innings")), _line("Pitch", state.get("pitch_type")),
                      _line("Stadium", state.get("stadium")), _line("Target", state.get("target")),
                      _line("Current extras", state.get("extras_total")),
                      "This is recorded progress, not proof of official settlement."]
            try:
                snap = approach_scorecard(state)
                lines += _innings_report(snap.get("innings"))
            except Exception:
                warnings.append("Snapshot scorecard could not be rendered; raw recorded totals shown.")
                lines.append(_line("Score totals", _score(state)))
            for key in ("inn1_bat_xi", "inn1_bowl_xi", "bat_xi", "bowl_xi"):
                if key in state:
                    lines += [key + ": " + ", ".join(str(p.get("name", "?")) for p in state[key] if isinstance(p, dict))]
            events = state.get("record_deliveries") or []
            lines += ["", "BALL-BY-BALL EVIDENCE (observed deliveries only)",
                      _line("Coverage", state.get("record_innings_starts"))]
            lines += list(_public_rows(events, DELIVERY)) or ["Unavailable"]
            for key, label, fields in (
                ("inn1_partnership_history", "First innings partnerships", ("wicket","batsman1","batsman2","runs","balls")),
                ("partnership_history", "Current innings partnerships", ("wicket","batsman1","batsman2","runs","balls")),
                ("commentary_log", "Retained commentary (bounded history)", ("over","score","text")),
            ):
                rows = list(_public_rows(state.get(key), fields))
                if rows:
                    lines += ["", label.upper(), *rows]
            # Do not expose hidden approach choices during a live/paused match.
            if match.status == "completed" and official and _score(state) == official:
                for key in ("inn1_approach_log", "approach_log"):
                    rows = list(_public_rows(state.get(key), ("innings","over","phase","bat","bowl","bowler","runs","wickets","balls")))
                    if rows:
                        lines += ["", "RECORDED COMPLETED OVER APPROACHES", *rows]
        elif fixture:
            raw = _json(fixture.scorecard_json)
            if isinstance(raw, list) and raw:
                evidence = True
                lines += ["", "TOURNAMENT RECORDED PLAYER LINES"]
                lines += list(_public_rows(raw, PLAYER))
                detail = next((p.get("record_detail") for p in raw if isinstance(p, dict) and isinstance(p.get("record_detail"), dict)), {})
                lines += ["", "BALL-BY-BALL EVIDENCE (observed deliveries only)",
                          _line("Coverage", detail.get("innings_starts"))]
                lines += list(_public_rows(detail.get("deliveries"), DELIVERY)) or ["Unavailable"]
        for image in images:
            payload = _json(image.payload_json)
            if not isinstance(payload, dict):
                continue
            if payload.get("broadcast_match_id") not in (None, mid, str(mid)):
                warnings.append("Archived image identity mismatch; excluded.")
                continue
            if image.card_type in ("batting", "bowling"):
                fields = ("team_name", "total_runs", "total_wickets", "overs_str")
                lines += ["", f"ARCHIVED {image.card_type.upper()} CARD · innings {image.innings}"]
                lines += [_line(key, payload[key]) for key in fields if key in payload]
                rows = payload.get("batsmen_rows" if image.card_type == "batting" else "bowlers_rows") or []
                rows = list(_public_rows(rows, ("name","player_name","status","runs","balls","fours","sixes",
                                               "dismissal","overs","maidens","runs_conceded","wickets")))
                lines += rows or ["Player rows unavailable"]
                evidence |= bool(rows or any(payload.get(k) is not None for k in ("total_runs","total_wickets")))
                continue
            if image.card_type != "summary":
                continue
            evidence |= any(payload.get(k) is not None for k in ("inn1_runs","inn2_runs"))
            lines += ["", "ARCHIVED SUMMARY — partial presentation evidence, not settlement proof"]
            for field in ("inn1_team","inn1_runs","inn1_wickets","inn1_overs","inn2_team","inn2_runs",
                          "inn2_wickets","inn2_overs","winner_name","win_margin_text","potm_name","potm_stats"):
                if field in payload:
                    lines.append(_line(field, payload[field]))
            top = payload.get("top_per_team")
            for side, figures in (top if isinstance(top, dict) else {}).items():
                if isinstance(figures, dict):
                    lines += [str(side), *list(_public_rows(figures.get("batters"), BAT)),
                              *list(_public_rows(figures.get("bowlers"), BOWL))]
        if debug:
            lines += ["", "ADMIN DIAGNOSTICS",
                      _line("Live version", live.version if live else None),
                      _line("Live action", live.next_action if live else None),
                      _line("Live last modified UTC", live.last_modified if live else None),
                      _line("Saved reason", saved.reason if saved else None),
                      _line("Saved status", saved.status if saved else None)]
        status = "RECOVERABLE EVIDENCE" if evidence else ("ARCHIVE ONLY — retrieve original file" if receipts else "NO RECOVERABLE MATCH DATA")
        lines.insert(1, status)
        lines += ["", "LIMITATIONS", *warnings,
                  "Missing fields are unknown, not zero. No result or player statistics were changed.",
                  "Unindexed Telegram files and external database backups require operator retrieval."]
        return {"text": "\n".join(lines)+"\n", "status": status, "source": source,
                "match_status": match.status, "fixture_status": fixture.status if fixture else None,
                "archives": receipts, "warnings": warnings}
    finally:
        session.close()


def fixture_report(tid, number, tg_id, chat_id, admin, *, debug=False):
    """Exact fixture lookup. If its match link is missing, never guess a match."""
    from database import get_session
    from models import TournamentMatch, TournamentTeam
    if not admin:
        # Linked fixtures may be read by participants, but an unlinked fixture
        # has no match-user authorization to trust.
        from handlers.tournament_recovery import _fixture_match_id, RecoveryError
        try:
            mid = _fixture_match_id(tid, number)
        except RecoveryError as exc:
            raise PermissionError("An admin must inspect an unlinked or ambiguous fixture.") from exc
        return mid, inspect(mid, tg_id, chat_id, admin, debug=debug)
    session = get_session()
    try:
        rows = session.query(TournamentMatch).filter_by(tournament_id=tid, match_no=number).all()
        if len(rows) != 1:
            raise ValueError("Fixture missing or ambiguous in this tournament.")
        fx = rows[0]
        mid = fx.match_id
        lines = ["CMU FIXTURE EVIDENCE REPORT", f"Tournament #{tid} | Fixture {number} (row {fx.id})",
                 _line("Fixture status", fx.status), _line("Linked match ID", mid)]
        for n, team_id in ((1, fx.team1_id), (2, fx.team2_id)):
            team = session.get(TournamentTeam, team_id) if team_id else None
            lines += [f"Innings {n} / team slot: {_known(team.name if team else None)}",
                      _line("Runs", getattr(fx,f"inn{n}_runs")), _line("Wickets",getattr(fx,f"inn{n}_wickets")),
                      _line("Legal balls",getattr(fx,f"inn{n}_balls"))]
        lines += [_line("Recorded result",fx.result_text)]
        raw = _json(fx.scorecard_json)
        if isinstance(raw, list):
            lines += ["", "RECORDED PLAYER LINES", *list(_public_rows(raw, PLAYER))]
            detail = next((p.get("record_detail") for p in raw if isinstance(p, dict) and isinstance(p.get("record_detail"), dict)), {})
            lines += ["", "RECORDED DELIVERIES", _line("Coverage",detail.get("innings_starts")),
                      *list(_public_rows(detail.get("deliveries"), DELIVERY))]
        evidence = fx.inn1_runs is not None or fx.inn2_runs is not None or bool(raw)
        status = "FIXTURE EVIDENCE ONLY" if evidence else "NO RECOVERABLE MATCH DATA"
        lines += ["", "No original match was uniquely linked. No match ID or score was inferred.",
                  "Use a verified internal match ID, original archive or database backup. No accounting changes."]
        partial = {"text": "\n".join(lines)+"\n", "status": status, "source": "Tournament fixture",
                   "match_status": None, "fixture_status": fx.status, "archives": {},
                   "warnings": ["Original match link unavailable."]}
    finally:
        session.close()
    if mid is None:
        from handlers.tournament_recovery import _fixture_match_id, RecoveryError
        try:
            mid = _fixture_match_id(tid, number)
        except RecoveryError:
            pass
    if mid is not None:
        report = inspect(mid, tg_id, chat_id, admin, debug=debug)
        if report["status"] != "NO MATCH ROW FOUND":
            return mid, report
    return None, partial
