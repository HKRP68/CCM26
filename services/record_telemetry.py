"""Delivery evidence for future records, captured alongside official scoring.

A versioned JSON stream survives normal state saves and is embedded once in the
first real player scorecard line. Legacy/partially observed innings stay labelled.
"""
from collections import defaultdict


def phase(state):
    # Personal campaigns are official events without a match key of their own.
    if state.get("event_match_key") or state.get("official_event"):
        from services.cipl_match import approach_phase
        return approach_phase(state)
    total = max(1, int(state.get('overs') or 20))
    unit = max(1, int(state.get('current_over') or 1))
    hundred = state.get('ball_format') == 'The100'
    pp = (5 if hundred else 6) if total >= 20 else max(1, round(total * .3))
    death = (4 if hundred else 5) if total >= 20 else max(1, round(total * .2))
    return 'powerplay' if unit <= pp else 'death' if unit > total-death else 'middle'


def card_facts(player):
    """Match-local card metadata, never a lookup against today's ratings."""
    return dict(rating=player.get("card_rating", player.get("rating")),
                bat_rating=player.get("card_bat_rating", player.get("bat_rating")),
                bowl_rating=player.get("card_bowl_rating", player.get("bowl_rating")),
                bat_hand=player.get("bat_hand"), bowl_hand=player.get("bowl_hand"),
                gender=player.get("gender"), role=player.get("category") or player.get("role"))


def register_arrivals(state, players):
    """Record first entry in batting order; do not guess on a partial resume."""
    innings = str(state.get("innings") or 1)
    all_positions = state.setdefault("record_batting_positions", {})
    positions = all_positions.get(innings)
    if positions is None:
        # Without the whole prefix, a new batter has an unknown absolute position.
        prior = (state.get("record_innings_starts") or {}).get(innings)
        if prior or state.get("total_runs") or state.get("total_wickets") or any(
                st.get("balls") for st in (state.get("bowl_stats") or {}).values()):
            return {}
        positions = all_positions[innings] = {}
    for p in players:
        rid = p.get("roster_id")
        if rid is not None:
            positions.setdefault(str(rid), len(positions) + 1)
    return positions


def snapshot(state, striker, bowler):
    rid, bid = str(striker['roster_id']), str(bowler['roster_id'])
    bat = (state.get('bat_stats') or {}).get(rid, {})
    bowl = (state.get('bowl_stats') or {}).get(bid, {})
    order = state.get('batting_order') or state.get('bat_xi') or []
    pair = [striker]
    idx = state.get('non_striker_idx')
    if idx is not None and 0 <= idx < len(order):
        pair.append(order[idx])
    # When the openers are first observed, prefer their selected order, not
    # who happened to face first. Subsequent entrants retain their first slot
    # even when strike rotates or a temporarily retired batter returns.
    pair_ids = {str(p.get("roster_id")) for p in pair}
    positions = register_arrivals(state, [p for p in order if str(p.get("roster_id")) in pair_ids] or pair)
    return dict(innings=int(state.get('innings') or 1),phase=phase(state),
                team=state.get('bat_team_name'),opponent=state.get('bowl_team_name'),
                runs=int(state.get('total_runs') or 0),wickets=int(state.get('total_wickets') or 0),
                legal=sum(int(s.get('balls') or 0) for s in (state.get('bowl_stats') or {}).values()),
                bat_runs=int(bat.get('runs') or 0),bat_balls=int(bat.get('balls') or 0),
                bowl_runs=int(bowl.get('runs') or 0),bowl_wickets=int(bowl.get('wickets') or 0),
                batter=striker.get('name'),batter_id=striker.get('player_id'),rid=rid,
                bowler=bowler.get('name'),bowler_id=bowler.get('player_id'),bid=bid,
                bowler_style=bowler.get('bowl_style'),
                batter_hand=striker.get("bat_hand"), bowler_hand=bowler.get("bowl_hand"),
                batter_rating=card_facts(striker)["rating"], bowler_rating=card_facts(bowler)["rating"],
                batting_position=positions.get(rid),
                over=state.get("current_over"), legal_before=sum(int(s.get('balls') or 0) for s in (state.get('bowl_stats') or {}).values()),
                bowler_balls_before=int(bowl.get("balls") or 0),
                pair=[dict(name=p.get('name'),rid=p.get('roster_id'),
                           position=positions.get(str(p.get("roster_id")))) for p in pair])


def capture(state, before, outcome, *, dismissed=None):
    """One call per applied delivery; replayed states retain the same stream."""
    bat = (state.get('bat_stats') or {}).get(before['rid'], {})
    bowl = (state.get('bowl_stats') or {}).get(before['bid'], {})
    kind = str(outcome.get('extra_type') or outcome.get('type') or '').lower().replace(' ', '')
    illegal = kind in ('wide','noball')
    wicket = int(state.get('total_wickets') or 0) > before['wickets']
    dismissed_rid = str(dismissed['roster_id']) if dismissed else before['rid']
    dismissal = bat if dismissed_rid == before['rid'] else (state.get('bat_stats') or {}).get(dismissed_rid, {})
    how = str(dismissal.get('how_out') or outcome.get('wicket_type') or outcome.get('how') or '').lower().replace('runout','run out')
    fielder = dismissal.get('fielder') or outcome.get('fielder')
    if wicket and how in ('caught and bowled','caught & bowled','c&b','c & b'):
        fielder = before['bowler']
        dismissal['fielder'] = fielder
    if wicket and not fielder and ('stump' in how or how == 'caught behind'):
        from services.impact_player import active_players
        selected_keeper = next((p for p in active_players(state.get('bowl_xi') or []) if str(p.get('category') or '').lower().replace(' ','') == 'wicketkeeper'),None)
        if selected_keeper:
            fielder = selected_keeper.get('name')
            dismissal['fielder'] = fielder
    keeper = False
    for player in state.get('bowl_xi') or []:
        if player.get('name') == fielder:
            keeper = str(player.get('category') or player.get('role') or '').lower().replace(' ', '') in ('wicketkeeper','wk','keeper')
            break
    stream = state.setdefault('record_deliveries', [])
    starts = state.setdefault('record_innings_starts', {})
    starts.setdefault(str(before['innings']),dict(complete=before['runs']==0 and before['wickets']==0 and before['legal']==0,
                                                  legal=before['legal'],runs=before['runs']))
    row = {k:before[k] for k in ('innings','phase','team','opponent','batter','batter_id','rid','bowler','bowler_id','bid','pair')}
    for field in ("bowler_style", "batter_hand", "bowler_hand", "batter_rating",
                  "bowler_rating", "batting_position", "over", "legal_before", "bowler_balls_before"):
        row[field] = before.get(field)
    if illegal:
        row['extra_type'] = kind
    row.update(seq=len(stream)+1,legal=not illegal,
               team_runs=int(state.get('total_runs') or 0)-before['runs'],
               bat_runs=int(bat.get('runs') or 0)-before['bat_runs'],
               faced=int(bat.get('balls') or 0)-before['bat_balls'],
               conceded=int(bowl.get('runs') or 0)-before['bowl_runs'],
               wicket=wicket,bowler_wicket=int(bowl.get('wickets') or 0)>before['bowl_wickets'],
               wicket_number=before['wickets']+1,how=how if wicket else None,
               fielder=fielder if wicket else None,keeper=keeper,
               direct_hit=outcome.get('direct_hit') if wicket and 'run out' in how else None,
               assists=outcome.get('assists') or [] if wicket and 'run out' in how else [])
    # Explicit False means observed, unlike a missing legacy field.
    row["dropped_catch"] = bool(outcome.get("dropped_catch"))
    if row["dropped_catch"]:
        row["drop_fielder"] = outcome.get("drop_fielder")
        row["drop_fielder_rid"] = outcome.get("drop_fielder_rid")
        row["drop_fielder_id"] = outcome.get("drop_fielder_id")
        row["dropped_on"] = before.get("bat_runs")
    if wicket and fielder:
        candidates = [p for p in state.get("bowl_xi") or [] if p.get("name") == fielder]
        if len(candidates) == 1:
            row["fielder_rid"] = candidates[0].get("roster_id")
            row["fielder_id"] = candidates[0].get("player_id")
    if wicket and dismissed_rid != before['rid']:
        row['dismissed_batter'] = dismissed.get('name')
        # Carry the roster id too, so reconciliation can credit the out by id
        # even when two players share a display name.
        row['dismissed_rid'] = dismissed_rid
    # Six-ball formats: a bowler's spell continues if they bowl again within
    # their next ordinary bowling turn (two overs apart). A gap greater than
    # two overs starts a new spell. Do not apply this to The Hundred's sets.
    over = before.get("over")
    if (state.get("record_evidence_version") == 1 and state.get("ball_format") != "The100"
            and starts[str(before["innings"])]["complete"] and isinstance(over, int)):
        by_innings = state.setdefault("record_bowling_spells", {}).setdefault(str(before["innings"]), {})
        spell = by_innings.get(before["bid"])
        if spell is None or over > spell["last_over"] + 2:
            spell = {"number": 1 if spell is None else spell["number"] + 1,
                     "last_over": over, "had_legal": False}
            by_innings[before["bid"]] = spell
        spell["last_over"] = over
        row["bowling_spell"] = spell["number"]
        row["spell_first_legal_ball"] = bool(row["legal"] and not spell["had_legal"])
        if row["legal"]:
            spell["had_legal"] = True
    stream.append(row)


def batting_appearances(state):
    """The recorded order batters reached the crease, including zero-ball innings."""
    order = defaultdict(dict)
    for ball in state.get("record_deliveries") or ():
        innings = order[ball["innings"]]
        for batter in ball.get("pair") or ():
            if batter.get("rid") is not None:
                innings.setdefault(str(batter["rid"]), len(innings))
    return order


def detail(state):
    if 'record_deliveries' not in state:
        return None
    return dict(version=1,deliveries=state['record_deliveries'],
                innings_starts=state.get('record_innings_starts') or {},
                ball_format=state.get('ball_format') or 'T20',overs=state.get('overs') or 20,
                batting_positions=state.get("record_batting_positions") or {})


def analyse(detail, lines=None):
    """Partnerships, phase figures and fielding credits from explicit evidence."""
    if not isinstance(detail, dict) or detail.get('version') != 1:
        return dict(partnerships=[],phases=[],fielding=[],deliveries=[],coverage={})
    events = detail.get('deliveries') or []
    # An aggregate-only scorecard correction cannot silently leave old phase,
    # partnership or fielding evidence official. Require event totals to agree
    # whenever the innings were observed from the start.
    if lines is not None and events and all(x.get('complete') for x in (detail.get('innings_starts') or {}).values()):
        # Reconcile by roster id when every delivery and scorecard line carries
        # one (simulated innings, and real innings once ids are recorded), so two
        # opposing players who share a display name are not merged into a single
        # bucket — which would flag a false mismatch and discard the evidence.
        # Older evidence without ids keeps name-based reconciliation.
        def _nz(v):
            return v not in (None, "")
        use_ids = (all(_nz(e.get('rid')) and _nz(e.get('bid')) for e in events)
                   and all(_nz(e.get('dismissed_rid')) for e in events if e.get('dismissed_batter'))
                   and all(_nz(line.get('roster_id')) for line in lines))
        def _bat_key(e):
            return str(e.get('rid')) if use_ids else e.get('batter')
        def _bowl_key(e):
            return str(e.get('bid')) if use_ids else e.get('bowler')
        def _out_key(e):
            if use_ids:
                return str(e.get('dismissed_rid') or e.get('rid'))
            return e.get('dismissed_batter') or e.get('batter')
        def _line_key(line):
            return str(line.get('roster_id')) if use_ids else line.get('name')
        totals = defaultdict(lambda:dict(bat_runs=0,bat_balls=0,bowl_runs=0,bowl_balls=0,bowl_wickets=0,outs=0))
        for event in events:
            b=totals[_bat_key(event)]
            b['bat_runs']+=event['bat_runs'];b['bat_balls']+=event['faced']
            if event['wicket']:
                totals[_out_key(event)]['outs'] += 1
            b=totals[_bowl_key(event)]
            b['bowl_runs']+=event['conceded'];b['bowl_balls']+=int(event['legal']);b['bowl_wickets']+=int(event['bowler_wicket'])
        for line in lines:
            counts=totals.get(_line_key(line))
            if counts is None:
                continue
            mismatch=any(counts[k]!=int(line.get(k) or 0) for k in ('bat_runs','bat_balls','bowl_runs','bowl_balls','bowl_wickets'))
            mismatch=mismatch or bool(counts['outs'])!=bool(line.get('bat_out'))
            if mismatch:
                return dict(partnerships=[],phases=[],fielding=[],deliveries=events,coverage={},invalid_reason='Scorecard totals differ from saved deliveries; update event evidence before using advanced records.')
    stands, phases, fielders = {}, {}, {}
    for e in events:
        if not isinstance(e,dict):
            continue
        pair = e.get('pair') or []
        names = sorted(p.get('name') or 'Unknown' for p in pair)
        key = (e['innings'], e['wicket_number'], tuple(names))
        stand = stands.setdefault(key,dict(innings=e['innings'],wicket=e['wicket_number'],
            team=e.get('team'),names=names,runs=0,balls=0,contributions={},milestones={},closed=False,
            complete=(detail.get('innings_starts') or {}).get(str(e['innings']),{}).get('complete',False)))
        old = stand['runs']
        stand['runs'] += e['team_runs'];stand['balls'] += int(e['legal'])
        who = e.get('batter') or 'Unknown'
        stand['contributions'][who] = stand['contributions'].get(who,0)+e['bat_runs']
        for n in (50,100,150,200):
            if old < n <= stand['runs']:
                stand['milestones'].setdefault(str(n),stand['balls'])
        stand['closed'] = stand['closed'] or e['wicket']
        for side, name, team in [('bat',e.get('batter'),e.get('team')),('bowl',e.get('bowler'),e.get('opponent'))]:
            # Key on the team too: two opposing players can share a display name,
            # and (now that same-name evidence is no longer discarded) merging
            # them here would credit one side with both players' figures.
            p = phases.setdefault((side,name,team,e['phase']),dict(side=side,name=name,team=team,phase=e['phase'],runs=0,balls=0,wickets=0))
            p['runs'] += e['bat_runs'] if side=='bat' else e['conceded']
            p['balls'] += e['faced'] if side=='bat' else int(e['legal'])
            p['wickets'] += int(e['bowler_wicket']) if side=='bowl' else 0
        if e['wicket'] and e.get('fielder'):
            f = fielders.setdefault((e['fielder'],e.get('opponent')),dict(name=e['fielder'],team=e.get('opponent'),catches=0,keeper_catches=0,stumpings=0,direct_runouts=0,assisted_runouts=0,unclassified_runouts=0))
            how = e.get('how') or ''
            if 'caught' in how or how in ('c&b','c & b'):
                f['keeper_catches' if e.get('keeper') else 'catches'] += 1
            elif 'stump' in how:
                f['stumpings'] += 1
            elif 'run out' in how:
                field = 'direct_runouts' if e.get('direct_hit') is True else 'assisted_runouts' if e.get('direct_hit') is False else 'unclassified_runouts'
                f[field] += 1
                for name in set(e.get('assists') or [])-{e['fielder']}:
                    helper=fielders.setdefault((name,e.get('opponent')),dict(name=name,team=e.get('opponent'),catches=0,keeper_catches=0,stumpings=0,direct_runouts=0,assisted_runouts=0,unclassified_runouts=0))
                    helper['assisted_runouts'] += 1
    return dict(partnerships=list(stands.values()),phases=list(phases.values()),fielding=list(fielders.values()),
                deliveries=events,coverage=detail.get('innings_starts') or {})
