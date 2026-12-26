"""League statistics in the Draft Room: every season, and season by season.

The figures are Stats HQ's own (``services/stats_hub/seasons.py``), so the two
can never disagree. This only chooses the competition a draft belongs to, ties
each player to the draft pool, and packs the rows small enough for a phone.
"""
from services.stats_hub.book import norm

#: One line of figures, in this order. Averages and rates follow from these.
FIELDS = ('m', 'bi', 'r', 'b', 'out', 'hs', 'hsn', 'f50', 'f100', 's4', 's6',
          'wi', 'w', 'rc', 'bb', 'bf', 'w3', 'w5', 'potm')
AWARDS = ('champion', 'runner_up', 'orange_cap', 'purple_cap', 'mvp')


def home_scope(db, season, available):
    """The competition this draft belongs to, else the first one there is."""
    from models import LeagueSeason, Tournament
    from services import franchise_draft_preseason as PS
    from services.stats_hub import records
    keys = [scope['key'] for scope in available]
    for column, value in ((LeagueSeason.auction_season_id, season.id),
                          (LeagueSeason.league_id, season.previous_league_id), (LeagueSeason.league_id, season.league_id)):
        row = db.query(LeagueSeason).filter(column == value).order_by(LeagueSeason.season_no.desc()).first() if value else None
        if row is not None and f's{row.series_id}' in keys:
            return f's{row.series_id}'
    recent = (PS.settings(db, season) or {}).get('recent_id')
    tour = db.get(Tournament, int(recent)) if recent else None
    if tour is not None:
        return records.scope_for(db, tour, available)
    return keys[0] if keys else None


def _pack(row):
    values = [row.get(field) for field in FIELDS]
    values[FIELDS.index('hsn')] = int(bool(row.get('hsn')))
    return values


def table(db, season, scope=None):
    """Seasons, honours and one packed line per player and season."""
    from services import auction_service as A
    from services.stats_hub import records, seasons as S
    available = records.scopes(db)
    if not any(row['key'] == scope for row in available):
        scope = home_scope(db, season, available)
    if scope is None:
        return dict(scopes=[], scope=None, fields=FIELDS, seasons=[], players=[], lots={})
    index, people = S.index(db, scope), (S.people(db, scope) or {}).get('players', [])
    used = {line['ref'] for person in people for line in person['seasons']}
    listed = [dict(ref=row['ref'], no=row['no'], name=row['name'] or (f"Season {row['no']}" if row['no'] else ''), live=row['live'], done=row['done'],
                   stage=row['stage'], stats=row['ref'] in used, runs=row['r'], wickets=row['w'], sixes=row['s6'],
                   min_bat=row['min_bat'], min_bowl=row['min_bowl'],
                   **{award: row[award] for award in AWARDS}) for row in index['seasons']]
    order = {row['ref']: place for place, row in enumerate(listed)}
    by_name, by_id, players = {}, {}, []
    for place, person in enumerate(people):
        by_name.setdefault(norm(person['name']), place)
        if person['pid']:
            by_id.setdefault(person['pid'], place)
        lines = sorted((line for line in person['seasons'] if line['ref'] in order), key=lambda line: order[line['ref']])
        players.append(dict(name=person['name'], team=person['team'] or '', pid=person['pid'] if person['face'] else None, total=_pack(person),
                            seasons=[[line['ref'], line['team'] or '', *_pack(line)] for line in lines]))
    lots = {}
    for lot in A.lots(db, season.id):
        # A new card edition has a new id, so the name is the better match.
        place = by_name.get(norm(lot.name), by_id.get(lot.player_id))
        if place is not None:
            lots[lot.id] = place
    return dict(scopes=[dict(key=row['key'], label=row['label']) for row in available], scope=scope, label=index.get('label', ''),
                titles=index['titles'], fields=FIELDS, seasons=listed, players=players, lots=lots)
