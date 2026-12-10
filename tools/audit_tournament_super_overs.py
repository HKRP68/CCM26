"""Read-only, evidence-first Super Over audit for an existing CCM26 database.

Run from repository root with the usual database environment:
  python -m tools.audit_tournament_super_overs --season 6 --match 25112 24958
Optional --tournament-id limits comparison to a particular league edition.
No DB initialization, migrations, gameplay simulation or writes.
"""
import argparse
from collections import defaultdict
import json
from statistics import mean

# Historical card summaries and Mini App innings may carry the same delivery
# log. Only use one representation per round/innings and report disagreements.
PVP_TYPES = {"cipl", "challenge", "letsplay"}
FIELDS = ("index", "round", "innings", "ball", "legal", "legalBalls",
          "runs", "outcome", "extra", "wicket", "wicketType", "freeHit",
          "batter", "bowler", "shot", "variation", "length", "pitch",
          "batterRating", "bowlerRating", "bowlerStyle", "bowlerHand",
          "scoreRuns", "scoreWickets", "symbol", "commentary")


def _int(value):
    return value if type(value) is int and value >= 0 else None


def legal_count(row):
    overs = str(row.get("overs", ""))
    parts = overs.split(".")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        return None
    balls = int(parts[0]) * 6 + int(parts[1])
    return balls if int(parts[1]) < 6 and balls <= 6 else None


def card_rows(card):
    if not isinstance(card, dict):
        return []
    rows = [r for r in card.get("innings") or []
            if isinstance(r, dict) and r.get("super_over")]
    if not rows:
        rows = (card.get("super_over") or {}).get("innings") or [] if isinstance(card.get("super_over"), dict) else []
    counts = defaultdict(int)
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        rnd = _int(r.get("round"))
        if not rnd:
            continue  # no guessed round for old unmarked evidence
        counts[rnd] += 1
        if counts[rnd] > 2:
            continue
        out.append(dict(round=rnd, innings=counts[rnd], team=r.get("bat_team") or r.get("team"),
                        runs=_int(r.get("runs")), wickets=_int(r.get("wickets")),
                        legal=legal_count(r),
                        deliveries=[{k:b[k] for k in FIELDS if k in b}
                                    for b in r.get("deliveries") or [] if isinstance(b,dict)]))
    return out


def merge_evidence(sources):
    rows, conflicts = {}, set()
    for source, card in sources:
        for r in card_rows(card):
            key = (r["round"], r["innings"])
            old = rows.get(key)
            if old:
                if any(old[k] != r[k] for k in ("team","runs","wickets","legal")
                       if old[k] is not None and r[k] is not None):
                    conflicts.add(key)
                    continue
                old_log, log = old["deliveries"], r["deliveries"]
                if old_log and log and old_log != log:
                    conflicts.add(key)
                    continue
                if not old_log and log:
                    old["deliveries"] = log
                    old["delivery_source"] = source
                continue
            rows[key] = dict(r, source=source, delivery_source=source if r["deliveries"] else None)
    for key in conflicts:
        rows.pop(key, None)
    return [rows[k] for k in sorted(rows)], sorted(conflicts)


def check_balls(row, expected_pitch):
    from services.bowling_service import AVAILABLE_SHOTS, get_delivery_options
    from engine.pitch_registry import normalise
    last_runs = last_wickets = legal = 0
    issues = []
    missing = defaultdict(int)
    dots = 0
    for i,b in enumerate(row["deliveries"], 1):
        for field in ("shot","variation","pitch","bowlerStyle","bowlerHand"):
            if not b.get(field):
                missing[field] += 1
        if b.get("shot") and b["shot"] not in AVAILABLE_SHOTS:
            issues.append([i,"shot not in current registered repertoire"])
        if b.get("variation") and b.get("bowlerStyle") and b.get("bowlerHand"):
            opts = get_delivery_options(b["bowlerStyle"], b["bowlerHand"])
            if b["variation"] not in opts.get("deliveries" if opts["is_spinner"] else "variations", []):
                issues.append([i,"variation not in current bowler repertoire"])
            if not opts["is_spinner"]:
                if not b.get("length"):
                    missing["length"] += 1
                elif b["length"] not in opts["lengths"]:
                    issues.append([i,"length not in current bowler repertoire"])
        if expected_pitch and b.get("pitch") and normalise(b["pitch"]) != normalise(expected_pitch):
            issues.append([i,"logged pitch differs from match pitch"])
        sr, sw = _int(b.get("scoreRuns")), _int(b.get("scoreWickets"))
        flag = b.get("legal")
        if type(flag) is not bool or sr is None or sw is None or last_runs is None or last_wickets is None:
            missing["score_or_legality"] += 1
        else:
            legal += int(flag)
            if sr < last_runs or sw < last_wickets or sw-last_wickets != int(bool(b.get("wicket"))):
                issues.append([i,"score progression inconsistent"])
            if b.get("extra") in ("Wide","No Ball") and flag:
                issues.append([i,"illegal extra counted as legal"])
            if b.get("legalBalls") is not None and b["legalBalls"] != legal:
                issues.append([i,"legal-ball count inconsistent"])
            if flag and sr == last_runs and sw == last_wickets:
                dots += 1
        last_runs,last_wickets = sr,sw
    if row["deliveries"] and not missing["score_or_legality"]:
        if (last_runs,last_wickets,legal) != (row["runs"],row["wickets"],row["legal"]):
            issues.append(["end","delivery totals disagree with innings"])
    complete = bool(row["deliveries"]) and not missing["score_or_legality"] and not issues
    return dict(deliveries=len(row["deliveries"]), issues=issues, missing=dict(missing),
                wicketless_dots=dots if complete else None,
                registered_inputs_complete=complete and not any(missing.values()))


def complete_rows(rows):
    # A chase that reaches its target early is not a low-scoring failed over.
    first = {r["round"]:r for r in rows if r["innings"] == 1}
    out = []
    for r in rows:
        if any(r[k] is None for k in ("runs","wickets","legal")) or r["wickets"]>2:
            continue
        setting = first.get(r["round"])
        won = (r["innings"]==2 and setting is not None and setting["runs"] is not None
               and r["runs"] > setting["runs"])
        if r["legal"] == 6 or r["wickets"] == 2 or won:
            out.append(dict(r, chase_won=won))
    return out


def summarize(rows, threshold):
    result = {}
    for inn,label in ((1,"setting"),(2,"chasing")):
        subset = [r for r in rows if r["innings"]==inn]
        low = [r for r in subset if r["runs"]<=threshold]
        result[label] = dict(n=len(subset), average=mean(r["runs"] for r in subset) if subset else None,
            scores_20_plus=sum(r["runs"]>=20 for r in subset),
            low_zero_wickets_full_six=sum(r["wickets"]==0 and r["legal"]==6 and not r["chase_won"] for r in low),
            low_zero_wickets_successful_chases=sum(r["wickets"]==0 and r["chase_won"] for r in low),
            low_two_wicket_collapses=sum(r["wickets"]==2 and not r["chase_won"] for r in low),
            two_wicket_innings=sum(r["wickets"]==2 for r in subset),
            ended_before_six=sum(r["legal"]<6 for r in subset),
            short_successful_chases=sum(r["legal"]<6 and r["chase_won"] for r in subset),
            short_two_wicket_collapses=sum(r["legal"]<6 and r["wickets"]==2 and not r["chase_won"] for r in subset))
    return result


def read_match(session, match, fixture):
    from models import MatchScorecard, MatchRecorderJob
    from services.match_recorder import decode
    sources, warnings = [], []
    card = session.query(MatchScorecard).filter_by(match_id=match.id).first()
    if card:
        try:
            sources.append(("final scorecard",json.loads(card.scorecard_json)))
        except (ValueError,TypeError):
            warnings.append("invalid final scorecard JSON")
    try:
        # Optional recorder table may not exist on an older deployment.
        with session.begin_nested():
            jobs = session.query(MatchRecorderJob).filter(MatchRecorderJob.match_id==match.id,
                MatchRecorderJob.kind.in_(("final","super_over"))).all()
        for job in jobs:
            try:
                sources.append(("recorder "+job.event_key,decode(job.payload,job.digest).get("card")))
            except (ValueError,TypeError):
                warnings.append("unreadable recorder "+job.event_key)
    except Exception:
        warnings.append("recorder source unavailable")
    rows, conflicts = merge_evidence(sources)
    pitch = match.pitch_type or (fixture.pitch_type if fixture else None)
    for r in rows:
        r["audit"] = check_balls(r,pitch)
    return dict(match_id=match.id, match_type=match.match_type, status=match.status,
                pitch=pitch, pitch_source="match" if match.pitch_type else "fixture" if pitch else None,
                tournament_id=match.tournament_id,
                season=match.tournament_season_number,
                super_over_marker=str(match.margin_type or "").replace("_"," ").lower()=="super over",
                warnings=warnings, conflicting_round_innings=conflicts, innings=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season", type=int, default=6)
    parser.add_argument("--tournament-id", type=int)
    parser.add_argument("--match", nargs="+", type=int, default=[25112,24958])
    parser.add_argument("--low-max", type=int, default=6)
    args = parser.parse_args()
    from database import get_session
    from models import Match, TournamentMatch as Fixture
    from sqlalchemy import or_
    session = get_session()
    try:
        if session.get_bind().dialect.name=="postgresql":
            from sqlalchemy import text
            session.execute(text("SET TRANSACTION READ ONLY"))
        query = session.query(Match,Fixture).join(Fixture,Fixture.match_id==Match.id).filter(
            Fixture.status=="completed", Fixture.is_simulated.is_(False),
            Match.status=="completed", Match.match_type.in_(PVP_TYPES),
            Match.user1_id!=Match.user2_id,
            or_(Match.end_reason=="completed", Match.end_reason.is_(None)),
            or_(Fixture.season_number==args.season, Match.tournament_season_number==args.season))
        if args.tournament_id is not None:
            query=query.filter(Fixture.tournament_id==args.tournament_id)
        seen, all_rows, details, missing, excluded = set(), [], {}, [], []
        for m,fx in query.order_by(Match.id):
            if m.id in seen:
                continue
            seen.add(m.id)
            if (m.tournament_id!=fx.tournament_id or
                any(s is not None and s!=args.season for s in (fx.season_number,m.tournament_season_number))):
                excluded.append(m.id)
                continue
            # A regulation tie or explicit SO marker is a candidate. Also
            # inspect final stored SO evidence even if the historical marker is missing.
            report=read_match(session,m,fx)
            expected=report["super_over_marker"] or "super over" in str(fx.result_text or "").lower()
            if report["innings"] or expected:
                details[m.id]=report
                finished=complete_rows(report["innings"])
                all_rows.extend(dict(r,match_id=m.id) for r in finished)
                if not finished or report["conflicting_round_innings"]:
                    missing.append(m.id)
        targets={}
        for mid in args.match:
            if mid in details:
                targets[mid]=details[mid]
                continue
            m=session.get(Match,mid)
            fx=session.query(Fixture).filter_by(match_id=mid).first()
            targets[mid]=read_match(session,m,fx) if m else {"match_id":mid,"status":"match row unavailable"}
        print(json.dumps(dict(season=args.season,tournament_id=args.tournament_id,
            low_score_max=args.low_max, eligible_completed_matches=len(seen)-len(excluded),
            excluded_conflicting_identity=excluded, evidenced_or_marked_super_over_matches=len(details),
            missing_or_conflicting_evidence=missing,
            complete_innings=len(all_rows), averages=summarize(all_rows,args.low_max),
            matches=details, requested_matches=targets,
            notes=["Only confirmed completed PvP fixture rows with a surviving Match are included in aggregates.",
                   "Missing, conflicting, incomplete and historical unregistered choices are not reconstructed.",
                   "Current registered shot/bowling options are checked, not assumed to be historical engine settings.",
                   "Telegram-only evidence is not fetched by this command."]),
            ensure_ascii=False,indent=2,default=str))
    finally:
        session.rollback()
        session.close()


if __name__=="__main__":
    main()
