"""Read-only POTM boards, independent of MVP impact rankings."""
from collections import defaultdict
from dataclasses import dataclass, field

from models import StatsSeason, StatsSeasonPlayer, Tournament, TournamentMatch, TournamentPlayerStats
from services import season_archive as SA, tournament_service as TS


def key(name):
    return " ".join((name or "").casefold().split())


@dataclass
class Entry:
    name: str
    awards: int = 0
    matches: int = 0
    incomplete: bool = False
    teams: set = field(default_factory=set)
    breakdown: list = field(default_factory=list)

    @property
    def display(self):
        return f"{self.awards}{'+' if self.incomplete else ''}" if self.awards or not self.incomplete else "—"

    @property
    def rate(self):
        return (f"{100 * self.awards / self.matches:.1f}%" +
                ("+" if self.incomplete else "")) if self.matches else "—"


def rank_seasons(seasons):
    """Combine name-normalized rows across seasons, never treat unknown as zero.

    Rows are (name, team, matches, known awards, incomplete).
    Names follow the existing /seasons competition identity convention.
    """
    totals = {}
    for label, rows in seasons:
        grouped = {}
        for name, team, matches, awards, incomplete in rows:
            if not key(name):
                continue
            entry = grouped.setdefault(key(name), Entry(name))
            entry.awards += awards
            entry.matches += matches
            entry.incomplete |= incomplete
            if team:
                entry.teams.add(team)
        for k, s in grouped.items():
            total = totals.setdefault(k, Entry(s.name))
            total.awards += s.awards
            total.matches += s.matches
            total.incomplete |= s.incomplete
            total.teams.update(s.teams)
            total.breakdown.append((label, s.display, s.matches))
    return sorted(totals.values(), key=lambda s: (-s.awards, s.incomplete,
                  s.matches, key(s.name)))


def _live_rows(session, tid):
    rows = session.query(TournamentPlayerStats).filter_by(tournament_id=tid).all()
    # Read match evidence only if some aggregate awards are unknown.
    if not any(r.potm is None for r in rows):
        return _stored_rows(rows)
    cards = list(TS._scorecard_player_lines(
        session.query(TournamentMatch).filter_by(tournament_id=tid, status="completed")))
    summaries = TS._summary_awards(session, cards)
    counts, seen, gaps = defaultdict(int), defaultdict(int), set()
    for mid, lines in cards:
        winner = TS._recorded_potm(lines) or summaries.get(mid)
        ids = {TS.player_identity(l) for l in lines}
        candidates = set()
        if winner:
            candidates = {TS.player_identity(l) for l in lines
                          if key(l.get("name")) == key(winner.get("name"))
                          and (not winner.get("team") or key(l.get("team_name")) == key(winner["team"]))
                          and (winner.get("player_id") is None or
                               str(l.get("player_id")) == str(winner["player_id"]))}
        for ident in ids:
            seen[ident] += 1
        if len(candidates) == 1:
            counts[next(iter(candidates))] += 1
        else:
            gaps.update(ids)
    result = []
    for r in rows:
        ident = TS.player_identity({"roster_id": r.roster_id, "player_id": r.player_id, "name": r.name})
        matches = int(r.matches or 0)
        if r.potm is not None:
            awards, partial = int(r.potm), False
        else:
            awards = counts[ident]
            partial = ident in gaps or seen[ident] != matches
        result.append((r.name, r.team_name, matches, awards, partial))
    return result


def _stored_rows(rows):
    return [(r.name, r.team_name, int(r.matches or 0), int(r.potm or 0),
             r.potm is None) for r in rows]


def _saved_rows(session, sid):
    return _stored_rows(session.query(StatsSeasonPlayer).filter_by(season_id=sid).all())


def tournament_board(session, tour, all_seasons=False):
    seasons = [(tour.name, _live_rows(session, tour.id))]
    seen = {tour.id}
    seen_saved = set()
    if all_seasons:
        # Prefer a surviving live tournament over an archive of the same source.
        refs = [SA._parse_ref(ref) for ref in SA.effective_refs(session, tour)]
        for ref in refs:
            if not ref or ref[0] != "t" or ref[1] in seen:
                continue
            t = session.get(Tournament, ref[1])
            if t:
                seen.add(t.id)
                seasons.append((t.name, _live_rows(session, t.id)))
        for ref in refs:
            if not ref or ref[0] != "s" or ref[1] in seen_saved:
                continue
            s = session.get(StatsSeason, ref[1])
            if s and s.source_tournament_id not in seen:
                seen_saved.add(s.id)
                if s.source_tournament_id is not None:
                    seen.add(s.source_tournament_id)
                seasons.append((s.name, _saved_rows(session, s.id)))
    return rank_seasons(seasons)


def series_board(session, series):
    from services import league_season_service as LS
    entries = []
    seen = set()
    for season in LS.seasons(session, series):
        tour = LS.season_tournament(session, season)
        saved = LS.season_saved(session, season) if tour is None else None
        identity = ("t", tour.id) if tour else (("t", saved.source_tournament_id)
                   if saved and saved.source_tournament_id is not None else
                   ("s", saved.id) if saved else None)
        if identity is None or identity in seen:
            continue
        seen.add(identity)
        rows = _live_rows(session, tour.id) if tour else _saved_rows(session, saved.id)
        entries.append((season.name, rows))
    return rank_seasons(entries)
