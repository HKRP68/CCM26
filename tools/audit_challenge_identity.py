"""Read-only audit of Challenge Data for cross-league identity hazards.

Part of the cross-league team-identity isolation work. It changes nothing: it
reports records that a name-based resolver could have confused, so an admin can
review them. Nothing here resets, deletes or rebuilds Challenge Data, and no
reference is repaired automatically — ambiguous ownership is reported for manual
review rather than guessed.

What it checks
--------------
1. **Duplicate league keys** — active leagues that share a normalized short_code
   or command. These are the leagues whose *key* was ambiguous; resolution now
   prefers a pinned league id, but the admin may still want to disambiguate.
2. **Cross-league duplicate team names / short names** — informational only.
   This is now *allowed* (the whole point), so it is reported as a count, not a
   problem.
3. **Dangling ChallengePlayer rows** — a ``team_id`` with no team. The FK makes
   this impossible on a healthy schema; reported if the schema was ever loaded
   without the constraint.
4. **Contaminated saved XIs** — ``UserTeamLastXI`` rows whose ``team_id`` is gone
   or whose saved ``player_ids`` include players that do not belong to that
   team. The old name-based path could, in principle, have saved an XI resolved
   against the wrong league's roster; such a row is reported (it degrades
   gracefully at read time — ``_valid_saved_subset`` drops foreign ids — but is
   worth cleaning).
5. **Legacy tournament entries** — ``TournamentTeam`` rows with no
   ``challenge_team_id``. One whose league-scoped name resolves to exactly one
   team can be repaired reliably; an ambiguous one must be reselected and is
   reported for manual review.

Usage::

    python -I tools/audit_challenge_identity.py            # human-readable
    python -I tools/audit_challenge_identity.py --json      # machine-readable

``run_audit(session)`` returns the report dict and is what the tests call.
"""

import json as _json


def _normalize_key(value):
    try:
        from handlers.challenge import normalize_challenge_league
        return normalize_challenge_league(value or "")
    except Exception:
        return " ".join(str(value or "").strip().lower().split())


def run_audit(session):
    from collections import defaultdict
    from models import (ChallengeLeague, ChallengePlayer, ChallengeTeam,
                        TournamentTeam, UserTeamLastXI)
    from services import challenge_squad

    report = {}

    # 1. Duplicate active-league keys (short_code / command).
    dup_keys = defaultdict(list)
    for lg in (session.query(ChallengeLeague)
               .filter(ChallengeLeague.is_active.is_(True))
               .order_by(ChallengeLeague.id).all()):
        for raw in (lg.short_code, lg.command):
            key = _normalize_key(raw)
            if key:
                dup_keys[key].append(lg.id)
    report["duplicate_league_keys"] = {
        key: ids for key, ids in dup_keys.items() if len(set(ids)) > 1}

    # 2. Cross-league duplicate names / short names (allowed — informational).
    name_leagues = defaultdict(set)
    short_leagues = defaultdict(set)
    for t in session.query(ChallengeTeam).all():
        if t.name:
            name_leagues[t.name.strip().lower()].add(t.league_id)
        if t.short_name:
            short_leagues[t.short_name.strip().lower()].add(t.league_id)
    report["shared_team_names_across_leagues"] = sorted(
        n for n, lgs in name_leagues.items() if len(lgs) > 1)
    report["shared_short_names_across_leagues"] = sorted(
        s for s, lgs in short_leagues.items() if len(lgs) > 1)

    # 3. Dangling ChallengePlayer.team_id (should be impossible with the FK).
    team_ids = {tid for (tid,) in session.query(ChallengeTeam.id).all()}
    dangling = [pid for (pid, tid) in
                session.query(ChallengePlayer.id, ChallengePlayer.team_id).all()
                if tid not in team_ids]
    report["dangling_player_rows"] = dangling

    # 4. Contaminated saved XIs.
    contaminated = []
    for row in session.query(UserTeamLastXI).all():
        if row.team_id not in team_ids:
            contaminated.append({"id": row.id, "reason": "team_missing",
                                 "team_id": row.team_id})
            continue
        try:
            saved = {int(x) for x in _json.loads(row.player_ids or "[]")}
        except (TypeError, ValueError):
            contaminated.append({"id": row.id, "reason": "unreadable_player_ids",
                                 "team_id": row.team_id})
            continue
        if not saved:
            continue
        owned = {pid for (pid,) in session.query(ChallengePlayer.id)
                 .filter(ChallengePlayer.team_id == row.team_id).all()}
        foreign = sorted(saved - owned)
        if foreign:
            contaminated.append({"id": row.id, "reason": "foreign_player_ids",
                                 "team_id": row.team_id, "foreign": foreign})
    report["contaminated_saved_xis"] = contaminated

    # 5. Legacy tournament entries without a challenge_team_id.
    repairable, needs_reselection = [], []
    for entry in (session.query(TournamentTeam)
                  .filter(TournamentTeam.challenge_team_id.is_(None)).all()):
        tour = getattr(entry, "tournament", None)
        league_id = getattr(tour, "league_id", None)
        if not league_id:
            needs_reselection.append({"id": entry.id, "name": entry.name,
                                      "reason": "no_league"})
            continue
        candidates = challenge_squad.team_rows(session, league_id)
        found = challenge_squad.matches(
            candidates, entry.name, ("name", "short_name"), partial=False)
        if len(found) == 1:
            repairable.append({"id": entry.id, "name": entry.name,
                               "resolves_to": found[0].id})
        else:
            needs_reselection.append({"id": entry.id, "name": entry.name,
                                      "reason": f"{len(found)} matches in league {league_id}"})
    report["legacy_tournament_entries_repairable"] = repairable
    report["legacy_tournament_entries_need_reselection"] = needs_reselection

    report["ok"] = not (report["duplicate_league_keys"]
                        or report["dangling_player_rows"]
                        or report["contaminated_saved_xis"]
                        or report["legacy_tournament_entries_need_reselection"])
    return report


def _print_human(report):
    def section(title, value):
        print(f"\n== {title} ==")
        if not value:
            print("  (none)")
        elif isinstance(value, dict):
            for k, v in value.items():
                print(f"  {k}: {v}")
        else:
            for item in value:
                print(f"  {item}")

    print("Challenge Data identity audit (read-only — nothing was changed)")
    section("Duplicate active-league keys (review)", report["duplicate_league_keys"])
    print(f"\n== Shared team names across leagues (allowed) ==\n"
          f"  {len(report['shared_team_names_across_leagues'])} name(s), "
          f"{len(report['shared_short_names_across_leagues'])} short name(s)")
    section("Dangling player rows (repair schema)", report["dangling_player_rows"])
    section("Contaminated saved XIs (review)", report["contaminated_saved_xis"])
    section("Legacy tournament entries — reliably repairable",
            report["legacy_tournament_entries_repairable"])
    section("Legacy tournament entries — NEED RESELECTION",
            report["legacy_tournament_entries_need_reselection"])
    print(f"\nResult: {'OK — no action required' if report['ok'] else 'REVIEW NEEDED'}")


def main(argv=None):
    import sys
    argv = sys.argv[1:] if argv is None else argv
    from database import get_session
    session = get_session()
    try:
        report = run_audit(session)
    finally:
        session.close()
    if "--json" in argv:
        print(_json.dumps(report, indent=2, default=str))
    else:
        _print_human(report)
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    import sys
    sys.exit(main())
