"""Rating-band retention for the exact cards in the selected tournament's linked squad."""
import re

from models import AuctionFranchise, ChallengePlayer, Player, Tournament, TournamentTeam
from services import auction_service as A, franchise_draft as D

OWNER_ACTIONS = {'owner_retain', 'owner_unretain'}


def options(db, season):
    return D._loads(D.get_draft(db, season).settings_json, {})


def parse_bands(raw, rounds):
    bands = []
    used = set()
    for line in str(raw).splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r'\s*(\d{1,3})\s*-\s*(\d{1,3})\s*\|\s*(\d{1,3})\s*\|\s*(.+?)\s*', line)
        if not match:
            raise A.AuctionError('Use one band per line: 91-96 | 2 | 23cr.')
        low, high, cap = map(int, match.groups()[:3])
        ratings = set(range(low, high+1))
        if not 1 <= low <= high <= 100 or not 1 <= cap <= rounds or used & ratings:
            raise A.AuctionError('Use non-overlapping rating bands from 1–100 with positive limits.')
        used.update(ratings)
        bands.append(dict(low=low, high=high, cap=cap, price=D.parse_money(match[4])))
    if not bands or sum(b['cap'] for b in bands) > rounds:
        raise A.AuctionError('Configure at least one band; the combined retention limit must fit the maximum squad size.')
    return sorted(bands, key=lambda b: -b['high'])


def source(db, season, tournament_id):
    if not str(tournament_id).isdigit():
        raise A.AuctionError('Select the previous tournament ID.')
    tour = db.get(Tournament, int(tournament_id))
    if tour is None or tour.status != 'completed' or not tour.league_id or tour.league_id != season.previous_league_id:
        raise A.AuctionError('Import teams from that completed Challenge League tournament first.')
    return tour


def configure(db, season, payload):
    if D.started(db, season):
        raise A.AuctionError('Retention settings lock when the draft launches.')
    draft = D.get_draft(db, season)
    opts = options(db, season)
    mode = str(payload.get('mode', 'configure')).lower()
    if mode in ('open', 'close'):
        if not opts.get('retention_bands'):
            raise A.AuctionError('Configure rating bands first.')
        opts['retention_open'] = mode == 'open'
    elif mode == 'configure':
        tour = source(db, season, payload.get('tournament_id'))
        bands = parse_bands(payload.get('text', ''), draft.rounds)
        if any(t.retained_count for t in A.franchises(db, season.id)):
            raise A.AuctionError('Refund existing retained contracts before changing rating bands or tournament.')
        opts.update(retention_bands=bands, retention_tournament_id=tour.id,
                    retention_max=sum(b['cap'] for b in bands), retention_open=True)
    else:
        raise A.AuctionError('Choose configure, open or close.')
    draft.settings_json = D._dump(opts)
    if mode == 'configure':
        ids = set()
        for team in A.franchises(db, season.id):
            ids.update(eligible_ids(db, season, team, opts))
        if ids:
            players = db.query(Player).filter(Player.id.in_(ids), Player.is_active.is_(True), Player.is_career.is_(False)).all()
            A.add_players_to_pool(db, season, [p for p in players if band_for(bands, p.rating)])


def owner_team(db, season, actor, team_id):
    if not str(team_id).isdigit():
        raise A.AuctionError('Choose your franchise.')
    team = db.get(AuctionFranchise, int(team_id))
    if team is None or team.season_id != season.id or actor not in D.owner_ids(team):
        raise A.AuctionError('Only the assigned franchise owner or co-owner can retain its players.')
    return team


def require_owner_action(db, season, actor, payload, trusted_admin=False):
    if trusted_admin:
        raise A.AuctionError('Sign in with the franchise owner’s Telegram account.')
    owner_team(db, season, actor, payload.get('team_id'))
    opts = options(db, season)
    if D.started(db, season) or not opts.get('retention_bands') or not opts.get('retention_open'):
        raise A.AuctionError('The owner retention window is closed.')


def eligible_ids(db, season, team, opts):
    tour = source(db, season, opts.get('retention_tournament_id'))
    links = A.previous_team_links(db, season, tour.league_id)
    link = links.get(team.id)
    if not link:
        return set()
    prior = link[1]
    if not db.query(TournamentTeam.id).filter_by(tournament_id=tour.id, challenge_team_id=prior.id).first():
        return set()
    # The ChallengePlayer roster is the authoritative squad for a Challenge League tournament.
    return {pid for (pid,) in db.query(ChallengePlayer.source_player_id)
            .filter(ChallengePlayer.team_id == prior.id, ChallengePlayer.source_player_id.isnot(None)).all()}


def band_for(bands, rating):
    return next((b for b in bands if b['low'] <= int(rating) <= b['high']), None)


def band_price(db, season, team, lot):
    opts = options(db, season)
    bands = opts.get('retention_bands')
    if not bands:
        return None
    if lot.player_id not in eligible_ids(db, season, team, opts):
        raise A.AuctionError('This exact card is not in your selected previous tournament squad.')
    band = band_for(bands, lot.rating)
    if band is None:
        raise A.AuctionError('This player rating is outside the configured retention bands.')
    used = sum(p.acquisition == A.ACQ_RETAINED and band_for(bands, p.rating) == band
               for p in A.squad(db, team.id))
    if used >= band['cap']:
        raise A.AuctionError(f'Retention limit reached for {band["low"]}–{band["high"]} OVR.')
    return band['price']


def room(db, season, actor):
    opts = options(db, season)
    bands = opts.get('retention_bands', [])
    opened = bool(bands and opts.get('retention_open') and not D.started(db, season))
    teams = []
    for team in A.franchises(db, season.id):
        if actor not in D.owner_ids(team):
            continue
        ids = eligible_ids(db, season, team, opts) if bands else set()
        retained = [p for p in A.squad(db, team.id) if p.acquisition == A.ACQ_RETAINED]
        rows = []
        for lot in A.lots(db, season.id):
            if lot.player_id not in ids:
                continue
            band = band_for(bands, lot.rating)
            if band is None:
                continue
            signed = lot.sold_to_id == team.id and lot.acquisition == A.ACQ_RETAINED
            if not signed and lot.status != A.LOT_QUEUED:
                continue
            used = sum(band_for(bands, p.rating) == band for p in retained)
            rows.append(dict(id=lot.id, player_id=lot.player_id, name=lot.name, version=lot.version or 'Base',
                             rating=lot.rating, price=lot.sold_price_lakh if signed else band['price'],
                             retained=signed, allowed=opened and (signed or used < band['cap'])))
        teams.append(dict(id=team.id, name=team.name, purse=team.purse_remaining_lakh,
                          players=sorted(rows, key=lambda p: (-p['rating'], p['name'], p['id']))))
    return dict(open=opened, bands=bands, teams=teams)
