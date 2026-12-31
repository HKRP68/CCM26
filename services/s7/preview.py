"""Every Season 7 card with made-up scores, for the admin page and the samples."""

import base64
import html

from services.s7 import award, board, brand as B, caps, club_report, coach, day, eleven, lineups, matchday, milestone, pitch, playoffs, rivalry, summary


def _sides(sides):
    return (list(sides) + [B.franchise("Kochi Tuskers Kerala"), B.franchise("Atlético Kolkata Thunderbolts")])[:2]


def summary_view(sides=(), tournament="CMU Season 7"):
    a, b = _sides(sides)
    bat = lambda name, runs, balls, out=True, **more: dict(name=name, runs=runs, balls=balls, out=out, **more)
    bowl = lambda name, wickets, runs, overs="4.0", **more: dict(name=name, wickets=wickets, runs=runs, overs=overs, **more)
    view = summary.from_payload(None, dict(
        inn1_team="One", inn1_runs=186, inn1_wickets=6, inn1_overs="20.0", inn2_team="Two", inn2_runs=172, inn2_wickets=8, inn2_overs="20.0",
        winner_name=a.name, win_margin_text="won by 14 runs", match_no=24, stadium="Sample Stadium", pitch_type="Green",
        overs_total=20, over_by_over={"inn1": [[6, 9, 8, 11, 5, 13, 7, 9, 8, 10, 12, 6, 9, 11, 8, 12, 10, 14, 9, 9], [0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 1, 0, 0, 1, 1, 0]],
                                      "inn2": [[7, 12, 5, 14, 9, 11, 6, 8, 10, 4, 12, 9, 8, 13, 3, 17, 6, 9, 5, 4], [0, 0, 1, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 1, 0, 1, 0, 1, 1]]},
        tournament_name=tournament, potm_name="Sanju Samson", potm_team="One", potm_stats="74* (41)",
        top_per_team={
            "inn1": {"batters": [bat("Sanju Samson", 74, 41, False), bat("Jos Buttler", 46, 29), bat("Shimron Hetmyer", 31, 16), bat("Axar Patel", 18, 11, impact=True)],
                     "bowlers": [bowl("Varun Chakaravarthy", 2, 24), bowl("Mitchell Starc", 2, 41), bowl("Sunil Narine", 1, 29), bowl("Harshit Rana", 1, 38)]},
            "inn2": {"batters": [bat("Phil Salt", 58, 34), bat("Shreyas Iyer", 39, 31), bat("Andre Russell", 33, 15), bat("Rinku Singh", 21, 14, False)],
                     "bowlers": [bowl("Trent Boult", 3, 28), bowl("Yuzvendra Chahal", 2, 31), bowl("Avesh Khan", 2, 36), bowl("Axar Patel", 1, 30, impact=True)]}}))
    a, b = B.apart(a, b)
    view["innings"][0].update(who=a, other=b)
    view["innings"][1].update(who=b, other=a)
    view["star"]["who"] = view["won"] = a
    return view


def board_view(sides=()):
    a, b = _sides(sides)
    player = lambda name, runs, balls, fours, sixes, rating: {"n": name, "r": runs, "b": balls, "4": fours, "6": sixes, "rt": rating}
    bowler = lambda name, wickets, runs, balls, dots, rating, style: {
        "n": name, "w": wickets, "r": runs, "b": balls, "d": dots, "rt": rating, "st": style, "m": 0}
    return {"i": 2, "t": "", "turn": board.BAT, "o": 15, "ov": "14.0", "n": 20, "a": [b.code, b.name], "b": [a.code, a.name], "s": [128, 4], "tag": "",
            "bat": [player("Shreyas Iyer", 39, 28, 3, 2, 88), player("Andre Russell", 12, 6, 0, 1, 86)], "ps": [31, 17],
            "bowl": [bowler("Trent Boult", 2, 17, 12, 7, 89, "Left-arm Fast"), bowler("Yuzvendra Chahal", 1, 31, 24, 8, 87, "Right-arm Leg Spin")], "now": True,
            "pitch": "Green", "x": 5, "l": ["1", "4", "0", "6", "W", "2"], "crr": "9.14", "w": 46, "p": None, "par": 171,
            "or": [7, 12, 5, 14, 9, 11, 6, 8, 10, 4, 12, 9, 8, 13], "ow": [0, 0, 1, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1],
            "gor": [6, 9, 8, 11, 5, 13, 7, 9, 8, 10, 12, 6, 9, 11, 8, 12, 10, 14, 9, 9], "inn1": [186, 6, "20"],
            "out": ["Phil Salt", "119/4", "13.5"], "c": {"need": 59, "balls": 36, "rrr": "9.83", "target": 187, "then": [124, 3]}}


def matchday_view(sides=(), tournament="CMU Season 7", final=False):
    a, b = _sides(sides)
    return dict(a=a, b=b, final=final, title=("PLAYOFFS", "FINAL") if final else ("MATCH DAY", "ROUND 6"), right=("MATCH 24", "20 OVERS"),
                rows=(dict(place="2ND", line="12 points  ·  6 won, 2 lost  ·  NRR +0.84"), dict(place="11TH", line="6 points  ·  3 won, 5 lost  ·  NRR -0.31")),
                form=(list("LWWLW"), list("LLWTW")), met=(4, 2, 1), spirit=((78, 66), (41, 58)), spirit_note="DRESSING ROOM", foot=f"{B.latin(tournament)}  ·  Sample Stadium  ·  Dusty pitch")


def lineups_view(sides=(), tournament="CMU Season 7"):
    a, b = _sides(sides)
    bat, keep, both, bowl = "Batsman", "Wicket Keeper", "All-rounder", "Bowler"
    man = lambda name, role, rating, marks="": dict(name=name, role=role, rating=rating, overseas="o" in marks, captain="c" in marks)
    first = [man("Phil Salt", keep, 89, "o"), man("Virat Kohli", bat, 94), man("Devdutt Padikkal", bat, 84), man("Rajat Patidar", bat, 88, "c"), man("Jitesh Sharma", keep, 83), man("Tim David", bat, 87, "o"),
             man("Krunal Pandya", both, 85), man("Romario Shepherd", both, 84, "o"), man("Bhuvneshwar Kumar", bowl, 87), man("Josh Hazlewood", bowl, 91, "o"), man("Yash Dayal", bowl, 83)]
    second = [man("Priyansh Arya", bat, 82), man("Prabhsimran Singh", keep, 84), man("Shreyas Iyer", bat, 91, "c"), man("Nehal Wadhera", bat, 80), man("Shashank Singh", bat, 83), man("Marcus Stoinis", both, 87, "o"),
              man("Azmatullah Omarzai", both, 85, "o"), man("Marco Jansen", both, 86, "o"), man("Arshdeep Singh", bowl, 90), man("Yuzvendra Chahal", bowl, 86), man("Lockie Ferguson", bowl, 87, "o")]
    impact = ([man("Suyash Sharma", bowl, 80), man("Rasikh Salam", bowl, 77), man("Swapnil Singh", both, 76), man("Jacob Bethell", both, 81, "o"), man("Manoj Bhandage", both, 74)],
              [man("Harpreet Brar", both, 80), man("Vijaykumar Vyshak", bowl, 79), man("Musheer Khan", both, 74), man("Vishnu Vinod", keep, 75), man("Kyle Jamieson", bowl, 82, "o")])
    return dict(a=a, b=b, mark=True, tournament=B.latin(tournament, "CMU Season 7").upper(), match="MATCH 24", toss=f"{B.latin(b.name)} won the toss and chose to bowl".upper(), xi=(first, second), impact=impact,
                foot="  ·  ".join((B.latin(tournament), "Sample Stadium", "Green pitch")))


def pitch_view(sides=(), tournament="CMU Season 7", wear=62):
    from services.home_ground import level
    a, b = _sides(sides)
    return dict(a=a, b=b, mark=True, tournament=B.latin(tournament, "CMU Season 7").upper(), match="MATCH 24", home=f"{B.latin(a.name)} at home".upper(),
                ground=dict(slot=1, type="Dry", wear=wear, damp=False, level=level(wear)), foot="  ·  ".join((B.latin(tournament), "Sample Stadium", "same pitch for both teams")),
                facts=[("GOOD FOR", "SPINNERS"), ("WHAT TO EXPECT", "MORE TURN, FEWER BOUNDARIES, HARDER CHASE"), ("CONDITIONS", "HOT AND DRY  ·  36°C  ·  NIGHT MATCH")])


def day_view(sides=(), tournament="CMU Season 7", done=False):
    a, b = _sides(sides)
    c, d = (list(sides)[2:4] + [B.franchise("Bihar Babuaans"), B.franchise("Gujarati Sherrs")])[:2]
    def match(number, one, two, first, second, words):
        ahead = int(first.split("/")[0]) > int(second.split("/")[0])
        sides = [(who, "", (runs, "20.0 OVERS") if done else None, ("won" if won else "lost") if done else "open", None if done else who is one)
                 for who, runs, won in ((one, first, ahead), (two, second, not ahead))]
        return dict(sides=sides, place=f"MATCH {number}  ·  ROUND {3 if number < 7 else 4}", open=False,
                    words=words if done else "V", under="" if done else "GREEN PITCH  ·  SAMPLE STADIUM")
    row = lambda who, place, *values: (who, place, values)
    return dict(day=2, days=7, outcome=done, rounds="ROUNDS 3–4", said="DAY COMPLETE" if done else "4 MATCHES", opens="12 JAN, 10:00", closes="13 JAN, 10:00",
                matches=[match(5, a, b, "186/6", "172/8", "WON BY 14 RUNS"), match(6, c, d, "143/9", "144/4", "WON BY 6 WICKETS"),
                         match(7, d, a, "158/7", "159/5", "WON BY 5 WICKETS"), match(8, b, c, "201/5", "188/7", "WON BY 13 RUNS")],
                more="", foot=f"{B.latin(tournament)}  ·  ALL TIMES IST".upper(),
                star=dict(name="SANJU SAMSON", who=a, points="112", line="84 (47) & 1/12", face=None) if done else None,
                notes=[] if done else [("INJURED  ·  MATCHES STILL TO MISS", [([a], "", "Trent Boult (2)"), ([c], "", "Arshdeep Singh (1)")])],
                tables=[("POINTS TABLE", [row(a, "1", "4", "4", "0", "+1.12", "8"), row(b, "2", "4", "2", "2", "+0.31", "4"),
                                          row(d, "3", "4", "1", "3", "-0.44", "2"), row(c, "4", "4", "1", "3", "-0.98", "2")])] if done else [])


def bracket_view(sides=(), tournament="CMU Season 7"):
    a, b = _sides(sides)
    more = list(sides)[2:4]
    c, d = more if len(more) == 2 else (B.franchise("Bihar Babuaans"), B.franchise("Gujarati Sherrs"))
    match = lambda key, label, one, two: {"id": key, "label": label, "sides": [one, two], "done": True, "final": key == 4}
    return dict(champion=a, title=B.latin(tournament).upper(), lines=[(1, 4, 0, True, False), (1, 3, 0, True, True), (2, 3, 1, True, False), (3, 4, 1, True, False)], rounds=[
        [match(1, "QUALIFIER 1", (a, "", "186/6", True), (b, "", "172/8", False)), match(2, "ELIMINATOR", (c, "", "143/10", False), (d, "", "144/4", True))],
        [match(3, "QUALIFIER 2", (b, "", "201/5", True), (d, "", "188/7", False))], [match(4, "FINAL", (a, "", "186/6", True), (b, "", "172/8", False))]])


def champions_view(sides=()):
    a, b = _sides(sides)
    return dict(who=a, final=[(a.code, "186/6"), (b.code, "172/8")], result=f"{B.latin(a.name)} WON BY 14 RUNS".upper(), tiles=[
        ("THIS SEASON", "16 played", "12 WON, 4 LOST"), ("MOST RUNS", "Sanju Samson", "612 RUNS"), ("MOST WICKETS", "Trent Boult", "27 WICKETS")])


def award_view(sides=()):
    a, b = _sides(sides)
    view = award.view_of(None, dict(inn1_bat_team=a.name, bat_team_name=b.name, stadium="Sample Stadium", match_id=None, tournament_id=None),
                         dict(tie=False, winner=a.name, margin=14, margin_type="runs"),
                         dict(name="Sanju Samson", team=a.name, bat=dict(runs=101, balls=54, fours=9, sixes=6, out=False), bowl={}))
    view["who"] = a
    return view


def caps_view(cap="orange", sides=(), tournament="CMU Season 7"):
    a, b = _sides(sides)
    c, d = (list(sides)[2:4] + [B.franchise("Bihar Babuaans"), B.franchise("Gujarati Sherrs")])[:2]
    title, what, colour, _, unit, heads, _ = caps.CAPS[cap]
    people = {"orange": [("Sanju Samson", a, 412, 9, "104*", "58.9", "158.5"), ("Phil Salt", b, 388, 9, "91", "43.1", "171.2"), ("Abhishek Sharma", d, 371, 8, "101*", "53.0", "186.4"),
                         ("Rajat Patidar", c, 340, 9, "78", "42.5", "149.8"), ("Shreyas Iyer", b, 322, 9, "84*", "46.0", "141.9")],
              "purple": [("Arshdeep Singh", c, 19, 9, "4/14", "7.41", "13.3"), ("Varun Chakaravarthy", b, 17, 9, "5/19", "6.82", "14.4"), ("Trent Boult", a, 16, 8, "4/28", "7.90", "15.1"),
                         ("Rashid Khan", d, 15, 9, "3/12", "6.55", "15.7"), ("Mitchell Starc", b, 14, 8, "4/33", "8.83", "18.9")]}[cap]
    return dict(title=title, what=what, colour=colour, heads=heads, unit=unit, value=lambda p: p["figure"], face=None, where=f"{B.latin(tournament)}  ·  after Match 24".upper(),
                rows=[dict(name=name, who=who, figure=figure, cells=cells) for name, who, figure, *cells in people])


def rivalry_view(sides=(), tournament="CMU Season 7"):
    a, b = _sides(sides)
    man = lambda name, kind, line, more, against: dict(name=name, kind=kind, line=line, more=more, against=against, face=None)
    return dict(a=a, b=b, match="MATCH 24", met="9 MATCHES BEFORE", lead=f"{a.name} LEAD 5-4".upper(), won=(5, 4), form=[1, 0, 0, 1, 0],
                watch=([man("SANJU SAMSON", "bat", "312 RUNS IN 6 INNINGS", "STRIKE RATE 158, OUT 5 TIMES", "V RAHUL"), man("SHIMRON HETMYER", "bat", "184 RUNS IN 5 INNINGS", "STRIKE RATE 171, OUT 3 TIMES", "V RAHUL"),
                        man("TRENT BOULT", "bowl", "11 WICKETS IN 6 MATCHES", "ECONOMY 7.1", "V RAHUL")],
                       [man("PHIL SALT", "bat", "268 RUNS IN 7 INNINGS", "STRIKE RATE 149, OUT 6 TIMES", "V VIKRAM"), man("SHREYAS IYER", "bat", "201 RUNS IN 6 INNINGS", "STRIKE RATE 138, OUT 4 TIMES", "V VIKRAM"),
                        man("VARUN CHAKARAVARTHY", "bowl", "9 WICKETS IN 7 MATCHES", "ECONOMY 6.8", "V VIKRAM")]),
                battles=[dict(side=0, bat="SANJU SAMSON", bowl="VARUN CHAKARAVARTHY", line="54 RUNS OFF 38 BALLS, OUT 3 TIMES"), dict(side=1, bat="PHIL SALT", bowl="TRENT BOULT", line="41 RUNS OFF 22 BALLS, OUT TWICE")],
                foot=f"{B.latin(tournament)}  ·  Sample Stadium  ·  Bigger crowd, extra fans for the winner")


def eleven_view(sides=(), tournament="CMU Season 7"):
    a, b = _sides(sides)
    c, d = (list(sides)[2:4] + [B.franchise("Bihar Babuaans"), B.franchise("Gujarati Sherrs")])[:2]
    men = [dict(name=name.upper(), who=who, role=role, points=points, line=line, face=None) for name, who, role, points, line in (
        ("Sanju Samson", a, "wk", "168", ["101* (54)"]), ("Phil Salt", b, "bat", "121", ["84 (47)"]), ("Abhishek Sharma", d, "bat", "109", ["72 (31)"]), ("Rajat Patidar", c, "bat", "98", ["66 (40)", "12 (9)"]),
        ("Shreyas Iyer", b, "bat", "91", ["61 (38)"]), ("Hardik Pandya", d, "ar", "117", ["41 (22)", "2/24"]), ("Axar Patel", c, "ar", "104", ["28 (17)", "3/21"]), ("Arshdeep Singh", c, "bowl", "124", ["4/14"]),
        ("Varun Chakaravarthy", b, "bowl", "111", ["3/19", "1/28"]), ("Trent Boult", a, "bowl", "97", ["3/27"]), ("Rashid Khan", d, "bowl", "92", ["2/12"]))]
    return dict(day="DAY 2", said=B.latin(tournament).upper(), captain=men[0], men=men[1:])


def cards(sides=(), tournament="CMU Season 7"):
    a, b = _sides(sides)
    yield "The day's fixtures", day.draw(day_view(sides, tournament))
    yield "The day's results", day.draw(day_view(sides, tournament, done=True))
    yield "Team of the Day, after the results", eleven.draw(eleven_view(sides, tournament))
    yield "Rivalry match, when its day opens", rivalry.draw(rivalry_view(sides, tournament))
    yield "Match day", matchday.draw(matchday_view(sides, tournament))
    yield "Pitch report, with home grounds", pitch.draw(pitch_view(sides, tournament))
    yield "Playing XIs, after the toss", lineups.draw(lineups_view(sides, tournament))
    yield "The final", matchday.draw(matchday_view(sides, tournament, final=True))
    yield "Match summary", summary.draw(summary_view(sides, tournament))
    yield "Milestone", milestone.draw(milestone.moment("century", dict(
        player="Sanju Samson", runs=101, balls=48, fours=9, sixes=7, score="186/3", overs="18.4", opponent=b.name, venue="Sample Stadium"), a))
    yield "Tournament milestone", milestone.draw_season(dict(
        who=a, number="500", unit="RUNS", name="SANJU SAMSON", tag="FIRST THIS SEASON", foot=f"{B.latin(tournament)}  ·  MOST RUNS: 1ST".upper(),
        tiles=[("INNINGS", 11), ("AVERAGE", "62.5"), ("STRIKE RATE", "158"), ("BEST", "104*")]))
    yield "Match Approach board", board.draw_live(board_view(sides), b, a)
    yield "Player of the Match", award.draw(award_view(sides))
    yield "Orange Cap", caps.draw(caps_view("orange", sides, tournament))
    yield "Purple Cap", caps.draw(caps_view("purple", sides, tournament))
    yield "Coach signed, with clubs and coaches", coach.signed_card(dict(
        who=a, name="Stephen Fleming", kind="Head Coach", stars=3, under=f"{B.latin(tournament)}  ·  COACH DRAFT".upper(), right="ROUND 1, PICK 3",
        facts=[("PRICE", "4 CR", ""), ("FEE, HOME MATCH", "21 L", ""), ("PURSE LEFT", "7.5 CR", ""), ("COACHES", "1 / 6", "")]))
    frame = lambda words, right: dict(under=f"{B.latin(tournament)}  ·  {words}".upper(), right=right)
    yield "Season report, after the final", club_report.report_card(dict(frame(a.name, "2ND OF 15"), who=a, done=["WIN THREE IN A ROW", "REACH THE PLAYOFFS"],
        people=[("MOST RUNS", "Virat Kohli", "512 RUNS", "SR 148"), ("MOST WICKETS", "Jasprit Bumrah", "21 WKTS", "ECON 6.85"), ("HEAD COACH", "Stephen Fleming", "3 STARS", "4 IN THE STAFF")],
        facts=[("WON, LOST", "9 - 5", ""), ("POINTS", 18, ""), ("HIGHEST TOTAL", 231, ""), ("AVERAGE CROWD", "26,400", "")],
        money=[("EARNED", "3.4 CR", ""), ("SPENT", "7.9 CR", ""), ("PURSE", "6.5 CR", ""), ("CLUB VALUE", "18.2 CR", "1st of 15")]))
    yield "Club values, after the final", club_report.value_card(dict(frame("THE RICHEST CLUBS", "15 CLUBS"),
        facts=[("ALL CLUBS TOGETHER", "192 CR", ""), ("BIGGEST CROWD", "31,200", a.name), ("TARGETS REACHED", 24, "")],
        rows=[dict(who=who, won=won, fans=fans, purse=purse, value=worth) for who, won, fans, purse, worth in ((a, 9, "26,400", "6.5 CR", "18.2 CR"), (b, 7, "25,100", "4.2 CR", "14.6 CR"))]))
    yield "Playoffs", playoffs.draw(bracket_view(sides, tournament))
    yield "Champions", playoffs.draw_champions(champions_view(sides))


def summary_picture(sides, tournament):
    return B.jpeg(summary.draw(summary_view(sides, tournament)))


def page(sides, tournament):
    """All of them on one page, pictures included, so a sandboxed frame can show it."""
    shown = "".join(f"<h2>{html.escape(name)}</h2><img alt='{html.escape(name)}' src='data:image/jpeg;base64,"
                    f"{base64.b64encode(B.jpeg(image.reduce(2), 84)).decode()}'>" for name, image in cards(sides, tournament))
    return ("<!DOCTYPE html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
            "<title>CMU Season 7 graphics</title><style>body{margin:0;padding:16px;background:#020320;color:#fff;"
            "font:600 16px system-ui,sans-serif}h2{font-size:18px;margin:20px 0 8px;color:#7af3fd}img{width:100%;height:auto;display:block}"
            f"</style><p>Sample scores and players.</p>{shown}</html>")
