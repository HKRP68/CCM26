"""CMU draft performance valuation (whole lakh, immutable signing quotes)."""
from decimal import Decimal, ROUND_HALF_UP

# Restricted S7 pool: keep the 96 OVR anchor, but budget 300 of 301
# cards against 15 * 120 Cr with meaningful room for different selections.
BASE_LAKH = {96:2300, 95:2000, 94:1800, 93:1600, 92:1300, 91:1100,
             90:950, 89:800, 88:650, 87:550, 86:450, 85:350, 84:250,
             83:200, 82:150, 81:100, 80:50, 97:2500, 98:2700, 99:2900,
             100:3100}
FIELDS = ('matches','bat_innings','bat_runs','bat_balls','bat_outs','bat_fours',
          'bat_sixes','fifties','hundreds','ducks','bowl_innings','bowl_wickets',
          'bowl_runs','bowl_balls','three_fers','five_fers')


def base_price(rating):
    return BASE_LAKH.get(rating,50 if rating<80 else 3100)


def aggregate(rows):
    return {key: sum(int(getattr(row, key, 0) or 0) for row in rows) for key in FIELDS}


def _point(value, low, high):
    # Reversed endpoints naturally handle economy, ducks and bowling SR.
    if value is None:
        return 50.0
    return min(100.0, max(0.0, (value-low)/(high-low)*100))


def _ratio(n, d, factor=1):
    return n*factor/d if d else None


def performance(stats, role):
    s = {k: int(stats.get(k, 0) or 0) for k in FIELDS}
    ri, runs, balls = s['bat_innings'], s['bat_runs'], s['bat_balls']
    wi, wickets, bowl_balls = s['bowl_innings'], s['bowl_wickets'], s['bowl_balls']
    bat = 50.0
    if ri:
        # A not-out-only sample has no defined batting average, not zero.
        bat = sum(weight*_point(value, low, high) for weight,value,low,high in (
            (.30,_ratio(runs,ri),10,50), (.25,_ratio(runs,balls,100),100,200),
            (.20,_ratio(runs,s['bat_outs']),15,70),
            (.15,_ratio(s['fifties']+2*s['hundreds'],ri),0,.50),
            (.05,_ratio(s['ducks'],ri),.25,0),
            (.05,_ratio(4*s['bat_fours']+6*s['bat_sixes'],runs),.45,.75)))
    bowl = 50.0
    if wi:
        # Zero wickets in a real bowling sample is poor wicket-taking, not
        # an undefined neutral wicket average/strike rate.
        bowl = sum(weight*_point(value, low, high) for weight,value,low,high in (
            (.35,_ratio(wickets,wi),.30,1.70), (.25,_ratio(s['bowl_runs'],bowl_balls,6),13,6),
            (.20,_ratio(bowl_balls,wickets) if wickets else 36,36,14),
            (.10,_ratio(s['bowl_runs'],wickets) if wickets else 60,60,15),
            (.10,_ratio(s['three_fers']+2*s['five_fers'],wi),0,.25)))
    role = (role or '').lower()
    if 'all' in role or role == 'ar':
        return .65*max(bat,bowl)+.35*min(bat,bowl)
    return bowl if 'bowl' in role else bat


def swing(score, matches, rating):
    """Lakh a performance score adds to or takes off the base price at full weight."""
    confidence = min(1.0, max(0.0, (int(matches or 0)-3)/12))
    up, down = ((450,300) if rating>=93 else (400,250) if rating>=89
                else (300,200) if rating>=85 else (200,150))
    return confidence*(score-50)/50*(up if score>=50 else down)


def adjustment(stats, rating, role):
    return swing(performance(stats, role), stats.get('matches',0), rating)


def quote(rating, role, recent, overall):
    """70% prior season + 30% all CMU main seasons; missing samples are neutral."""
    base = base_price(rating)
    recent_delta, overall_delta = adjustment(recent,rating,role), adjustment(overall,rating,role)
    adjusted = Decimal(str(base + .7*recent_delta + .3*overall_delta))
    price = max(50, int((adjusted/50).quantize(Decimal('1'),rounding=ROUND_HALF_UP))*50)
    return dict(base_lakh=base,price_lakh=price,recent_score=round(performance(recent,role),2),
                overall_score=round(performance(overall,role),2),
                recent_matches=int(recent.get('matches',0)),overall_matches=int(overall.get('matches',0)))
