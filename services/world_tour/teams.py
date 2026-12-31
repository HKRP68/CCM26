"""The 25 sides of the World Tour, and what each one asks of you.

Every side is an XI from that year's squad, in batting order. A player line is
``name; role; batting; bowling; style; trait``:

* ``*`` after the name is a left-handed batter;
* role is b (batter), w (keeper), a (all-rounder) or l (bowler);
* style is F fast, M medium, O off spin, L leg spin, S slow left arm. ``-`` before
  it is a left arm;
* the trait is an ordinary one (``services.trait_service``). The great sides get
  what a squad with trait cards gets, and no hidden rule.

The numbers in a line only say how the eleven compare with each other.
:func:`build_xi` moves the whole side to the level of its stage, so difficulty
lives in one place: ``Stage.level``.
"""
from dataclasses import dataclass

FORMATS = {
    "t20": {"name": "T20 World Tour", "short": "T20", "icon": "⚡", "overs": 20,
            "cup": "T20 World Cup", "badge": "🏆"},
    "odi": {"name": "ODI World Tour", "short": "ODI", "icon": "🌅", "overs": 50,
            "cup": "ODI World Cup", "badge": "🌍"},
    "test": {"name": "Test World Tour", "short": "Test", "icon": "🏏", "overs": 60,
             "cup": "Test Mace", "badge": "👑"},
}
#: A title can be defended this many times. Each defence lifts every side.
MAX_LEVEL, LEVEL_STEP = 5, 2

_ROLES = {"b": "Batsman", "w": "Wicket Keeper", "a": "All-rounder", "l": "Bowler"}
_STYLES = {"F": "Fast", "M": "Medium Fast", "O": "Off Spinner", "L": "Leg Spinner",
           "S": "Slow Left Arm"}


@dataclass(frozen=True)
class Stage:
    id: str
    fmt: str
    name: str
    code: str
    level: int                  # the average of its best batters and bowlers
    pitch: str
    ground: str                 # a name in data/stadiums.json
    persona: str                # services.bot_captain.PERSONAS
    difficulty: str
    story: str
    stars: tuple                # the second and third star: (kind, number)
    xi: tuple
    boss: bool = False
    heritage: bool = False      # a CMU champion: the ratings are its own and never moved


def _side(text):
    return tuple(tuple(part.strip() for part in line.split(";"))
                 for line in text.strip().splitlines())


STAGES = (
    # ── T20 ──────────────────────────────────────────────────────────
    Stage("t20-ned09", "t20", "Netherlands 2009", "NED", 77, "Green", "Lord's Cricket Ground",
          "maverick", "easy",
          "Beat England off the last ball at Lord's on the opening night of the World T20.",
          (("batter", 50), ("allout", 0)), _side("""
          Darron Reekers; a; 74; 68; M; bat_fast_starter
          Alexei Kervezee; b; 74; 40; M;
          Bas Zuiderent; b; 73; 35; O;
          Tom de Grooth; b; 75; 38; O;
          Ryan ten Doeschate; a; 80; 74; M; bat_finisher
          Peter Borren; a; 71; 70; M;
          Daan van Bunge; a; 69; 66; L;
          Jeroen Smits; w; 60; 20; M;
          Edgar Schiferli; l; 48; 72; M;
          Pieter Seelaar; l; 45; 73; -S;
          Dirk Nannes; l; 35; 80; -F; bowl_powerplay""")),
    Stage("t20-afg16", "t20", "Afghanistan 2016", "AFG", 80, "Dusty", "Sharjah Cricket Stadium",
          "aggressor", "easy",
          "The only side to beat West Indies on their way to the 2016 title, by 6 runs in Nagpur.",
          (("sixes", 6), ("bowler", 3)), _side("""
          Mohammad Shahzad; w; 80; 20; M; bat_power_hitter
          Usman Ghani; b; 72; 35; M;
          Asghar Stanikzai; b; 74; 40; M;
          Gulbadin Naib; a; 71; 70; M;
          Samiullah Shenwari; a; 74; 70; L;
          Mohammad Nabi; a; 78; 77; O;
          Najibullah Zadran*; b; 77; 38; O; bat_finisher
          Rashid Khan; l; 62; 84; L; bowl_middle_squeeze
          Amir Hamza; l; 45; 74; -S;
          Dawlat Zadran; l; 46; 75; F;
          Hamid Hassan; l; 40; 76; F;""")),
    Stage("t20-pak09", "t20", "Pakistan 2009", "PAK", 82, "Dry", "National Stadium Karachi",
          "aggressor", "easy",
          "World champions at Lord's. Shahid Afridi made fifties in the semi-final and the final.",
          (("wkts_lost", 5), ("batter", 60)), _side("""
          Kamran Akmal; w; 80; 20; M; bat_fast_starter
          Shahzaib Hasan; b; 74; 38; O;
          Abdul Razzaq; a; 79; 80; M;
          Shoaib Malik; a; 80; 72; O;
          Younis Khan; b; 79; 45; M;
          Misbah-ul-Haq; b; 80; 25; L;
          Shahid Afridi; a; 82; 86; L; bat_power_hitter
          Fawad Alam*; a; 72; 62; -S;
          Umar Gul; l; 50; 88; F; bowl_yorker
          Mohammad Amir; l; 48; 82; -F; bowl_powerplay
          Saeed Ajmal; l; 42; 86; O;""")),
    Stage("t20-sl14", "t20", "Sri Lanka 2014", "SL", 84, "Dusty", "R. Premadasa Stadium",
          "tactician", "normal",
          "Champions in Mirpur, and a farewell gift for Sangakkara and Jayawardene.",
          (("batter", 60), ("big_win", (25, 5))), _side("""
          Kusal Perera*; b; 79; 25; O; bat_pinch_hitter
          Tillakaratne Dilshan; a; 85; 68; O;
          Mahela Jayawardene; b; 86; 40; M;
          Kumar Sangakkara*; w; 87; 20; O; bat_anchor
          Lahiru Thirimanne*; b; 76; 38; M;
          Angelo Mathews; a; 82; 78; M;
          Thisara Perera*; a; 79; 77; M;
          Nuwan Kulasekara; l; 60; 82; M; bowl_powerplay
          Sachithra Senanayake; l; 52; 82; O;
          Rangana Herath; l; 45; 85; -S;
          Lasith Malinga; l; 42; 92; F; bowl_yorker""")),
    Stage("t20-ind07", "t20", "India 2007", "IND", 86, "Hard", "Wanderers Stadium",
          "maverick", "normal",
          "A young side with nothing to lose. They won the first World T20 by 5 runs at the Wanderers.",
          (("sixes", 9), ("restrict", 185)), _side("""
          Gautam Gambhir*; b; 86; 25; L; bat_anchor
          Yusuf Pathan; a; 80; 70; O; bat_power_hitter
          Robin Uthappa; b; 80; 35; M;
          Yuvraj Singh*; a; 90; 72; -S; bat_power_surge
          MS Dhoni; w; 87; 25; M; bat_finisher
          Rohit Sharma; b; 81; 50; O;
          Irfan Pathan*; a; 74; 86; -M;
          Joginder Sharma; a; 65; 78; M;
          Harbhajan Singh; l; 60; 84; O;
          S Sreesanth; l; 40; 84; F;
          RP Singh; l; 38; 88; -F; bowl_powerplay""")),
    Stage("t20-aus21", "t20", "Australia 2021", "AUS", 87, "Bouncy", "Sydney Cricket Ground",
          "aggressor", "normal",
          "Few gave them a chance. Warner and Marsh took the title with an over to spare.",
          (("bowler", 3), ("wkts_lost", 5)), _side("""
          David Warner*; b; 90; 25; L; bat_pace_destroyer
          Aaron Finch; b; 85; 25; M;
          Mitchell Marsh; a; 88; 74; M; bat_power_surge
          Steven Smith; b; 83; 45; L;
          Glenn Maxwell; a; 87; 78; O;
          Marcus Stoinis; a; 86; 76; M; bat_finisher
          Matthew Wade*; w; 82; 20; M;
          Pat Cummins; l; 58; 88; F;
          Mitchell Starc*; l; 50; 89; -F; bowl_yorker
          Adam Zampa; l; 42; 91; L; bowl_middle_squeeze
          Josh Hazlewood*; l; 36; 90; F; bowl_powerplay""")),
    Stage("t20-wi16", "t20", "West Indies 2016", "WI", 89, "Flat", "Eden Gardens",
          "maverick", "normal",
          "19 needed off the last over. Carlos Brathwaite hit the first four balls for six.",
          (("restrict", 180), ("batter", 80)), _side("""
          Johnson Charles; b; 82; 25; M; bat_fast_starter
          Chris Gayle*; b; 93; 55; O; bat_power_hitter
          Marlon Samuels; b; 89; 62; O; bat_anchor
          Lendl Simmons; b; 86; 35; M;
          Dwayne Bravo; a; 83; 88; M; bowl_death
          Andre Russell; a; 89; 86; F; bat_power_surge
          Darren Sammy; a; 80; 78; M;
          Carlos Brathwaite; a; 80; 83; M; bat_finisher
          Denesh Ramdin; w; 75; 20; M;
          Samuel Badree; l; 42; 91; L; bowl_powerplay
          Sulieman Benn*; l; 44; 84; -S;""")),
    Stage("t20-eng22", "t20", "England 2022", "ENG", 91, "Hard", "Melbourne Cricket Ground",
          "aggressor", "hard",
          "They bat to number ten and never slow down. Sam Curran was player of the tournament.",
          (("allout", 0), ("sixes", 9)), _side("""
          Jos Buttler; w; 94; 20; M; bat_power_surge
          Alex Hales; b; 89; 25; M; bat_pace_destroyer
          Phil Salt; b; 86; 20; M; bat_fast_starter
          Ben Stokes*; a; 89; 84; F; bat_clutch
          Harry Brook; b; 86; 35; M;
          Liam Livingstone; a; 87; 78; L; bat_power_hitter
          Moeen Ali*; a; 85; 81; O;
          Sam Curran*; a; 78; 90; -M; bowl_death
          Chris Woakes; a; 74; 86; F; bowl_powerplay
          Chris Jordan; l; 62; 86; F;
          Adil Rashid; l; 50; 91; L; bowl_middle_squeeze""")),
    Stage("t20-ind24", "t20", "India 2024", "IND", 92, "Even", "Kensington Oval",
          "tactician", "hard",
          "Unbeaten champions. South Africa needed 30 from 30 balls in the final and fell 7 short.",
          (("bowler", 3), ("batter", 75)), _side("""
          Rohit Sharma; b; 92; 25; O; bat_power_surge
          Virat Kohli; b; 93; 30; M; bat_anchor
          Rishabh Pant*; w; 87; 20; M;
          Suryakumar Yadav; b; 92; 25; M; bat_spin_basher
          Shivam Dube*; a; 84; 72; M; bat_power_hitter
          Hardik Pandya; a; 88; 88; F; bowl_death
          Axar Patel*; a; 83; 88; -S;
          Ravindra Jadeja*; a; 83; 87; -S;
          Arshdeep Singh; l; 40; 91; -F; bowl_powerplay
          Kuldeep Yadav*; l; 46; 92; -L; bowl_middle_squeeze
          Jasprit Bumrah; l; 36; 98; F; bowl_yorker""")),
    Stage("t20-all", "t20", "All-Time T20 XI", "ALL", 95, "Even", "Narendra Modi Stadium",
          "tactician", "hard",
          "The last stop of the tour. Six bowlers, and nobody who cannot win a match alone.",
          (("wkts_lost", 6), ("big_win", (30, 5))), _side("""
          Chris Gayle*; b; 96; 55; O; bat_power_hitter
          Jos Buttler; w; 95; 20; M; bat_power_surge
          Virat Kohli; b; 95; 30; M; bat_anchor
          Suryakumar Yadav; b; 94; 25; M; bat_spin_basher
          AB de Villiers; b; 96; 30; M; bat_finisher
          Glenn Maxwell; a; 90; 82; O;
          Andre Russell; a; 92; 87; F; bat_clutch
          Sunil Narine*; a; 82; 94; O; bowl_middle_squeeze
          Rashid Khan; l; 68; 96; L; bowl_wicket_hunter
          Jasprit Bumrah; l; 38; 97; F; bowl_death
          Lasith Malinga; l; 38; 95; F; bowl_yorker""", ), boss=True),

    # ── ODI ──────────────────────────────────────────────────────────
    Stage("odi-ken03", "odi", "Kenya 2003", "KEN", 78, "Dry", "Newlands Cricket Ground",
          "maverick", "easy",
          "Semi-finalists of the World Cup. Collins Obuya took five to beat Sri Lanka in Nairobi.",
          (("batter", 75), ("big_win", (60, 6))), _side("""
          Kennedy Otieno; w; 74; 20; M;
          Ravindu Shah; b; 74; 35; O;
          Brijal Patel; b; 68; 35; O;
          Steve Tikolo; a; 82; 70; O; bat_anchor
          Maurice Odumbe; a; 76; 72; O;
          Hitesh Modi*; b; 71; 40; O;
          Thomas Odoyo; a; 73; 76; M;
          Collins Obuya; a; 66; 78; L; bowl_wicket_hunter
          Tony Suji; a; 62; 71; M;
          Peter Ongondo; l; 50; 73; M;
          Martin Suji; l; 48; 76; M; bowl_powerplay""")),
    Stage("odi-ind83", "odi", "India 1983", "IND", 81, "Green", "Lord's Cricket Ground",
          "tactician", "easy",
          "Bowled out for 183 in the final, then bowled West Indies out for 140.",
          (("batter", 75), ("wkts_lost", 6)), _side("""
          Sunil Gavaskar; b; 84; 30; M; bat_anchor
          Kris Srikkanth; b; 80; 40; O; bat_fast_starter
          Mohinder Amarnath; a; 83; 80; M;
          Yashpal Sharma; b; 79; 40; M;
          Sandeep Patil; b; 79; 50; M;
          Kapil Dev; a; 87; 91; F; bat_power_surge
          Kirti Azad; a; 68; 68; O;
          Roger Binny; a; 70; 84; M; bowl_powerplay
          Madan Lal; a; 64; 83; M; bowl_wicket_hunter
          Syed Kirmani; w; 66; 20; M;
          Balwinder Sandhu; l; 45; 78; M;""")),
    Stage("odi-pak92", "odi", "Pakistan 1992", "PAK", 85, "Hard", "Melbourne Cricket Ground",
          "aggressor", "normal",
          "One win from five, then champions. Wasim Akram bowled two men in two balls to settle the final.",
          (("batter", 100), ("big_win", (60, 6))), _side("""
          Aamer Sohail*; a; 82; 66; -S;
          Rameez Raja; b; 82; 25; L; bat_anchor
          Imran Khan; a; 83; 88; F;
          Javed Miandad; b; 89; 35; L; bat_anchor
          Inzamam-ul-Haq; b; 85; 25; -S; bat_power_surge
          Saleem Malik; b; 82; 50; M;
          Wasim Akram*; a; 75; 95; -F; bowl_yorker
          Ijaz Ahmed; b; 77; 50; -M;
          Moin Khan; w; 72; 20; M;
          Mushtaq Ahmed; l; 45; 87; L; bowl_middle_squeeze
          Aaqib Javed; l; 40; 85; F; bowl_powerplay""")),
    Stage("odi-sl96", "odi", "Sri Lanka 1996", "SL", 87, "Dry", "Galle International Stadium",
          "aggressor", "normal",
          "They hit over the top in the first 15 overs and changed one-day cricket.",
          (("restrict", 200), ("wkts_lost", 6)), _side("""
          Sanath Jayasuriya*; a; 88; 80; -S; bat_pinch_hitter
          Romesh Kaluwitharana; w; 80; 20; M; bat_fast_starter
          Asanka Gurusinha*; b; 82; 50; M; bat_anchor
          Aravinda de Silva; a; 91; 72; O; bat_clutch
          Arjuna Ranatunga*; b; 85; 45; M;
          Hashan Tillakaratne*; b; 81; 30; O;
          Roshan Mahanama; b; 80; 25; M;
          Kumar Dharmasena; a; 68; 82; O;
          Chaminda Vaas*; l; 60; 87; -M; bowl_powerplay
          Muttiah Muralitharan; l; 42; 91; O; bowl_middle_squeeze
          Pramodya Wickramasinghe; l; 38; 79; M;""")),
    Stage("odi-sa99", "odi", "South Africa 1999", "SA", 90, "Bouncy", "Wanderers Stadium",
          "grinder", "normal",
          "The semi-final at Edgbaston was tied. One run from the final, and they never got it.",
          (("bowler", 4), ("batter", 100)), _side("""
          Gary Kirsten*; b; 87; 30; O; bat_anchor
          Herschelle Gibbs; b; 87; 25; M; bat_pinch_hitter
          Daryll Cullinan; b; 86; 40; O;
          Hansie Cronje; a; 84; 76; M;
          Jacques Kallis; a; 88; 85; F;
          Jonty Rhodes; b; 86; 30; M;
          Shaun Pollock; a; 78; 92; F; bowl_powerplay
          Lance Klusener*; a; 89; 88; F; bat_finisher
          Mark Boucher; w; 78; 20; M;
          Steve Elworthy; l; 50; 83; F;
          Allan Donald; l; 38; 94; F; bowl_wicket_hunter""")),
    Stage("odi-eng19", "odi", "England 2019", "ENG", 92, "Even", "The Oval",
          "aggressor", "hard",
          "The final was tied. The Super Over was tied. England won it on boundaries.",
          (("sixes", 5), ("allout", 0)), _side("""
          Jason Roy; b; 89; 25; M; bat_pinch_hitter
          Jonny Bairstow; b; 91; 20; M; bat_pace_destroyer
          Joe Root; b; 92; 62; O; bat_anchor
          Eoin Morgan*; b; 88; 25; M; bat_power_hitter
          Ben Stokes*; a; 90; 84; F; bat_clutch
          Jos Buttler; w; 91; 20; M; bat_finisher
          Chris Woakes; a; 74; 89; F; bowl_powerplay
          Liam Plunkett; l; 62; 87; F; bowl_middle_squeeze
          Jofra Archer; l; 46; 92; F; bowl_death
          Adil Rashid; l; 55; 87; L;
          Mark Wood; l; 40; 89; F; bowl_wicket_hunter""")),
    Stage("odi-aus07", "odi", "Australia 2007", "AUS", 94, "Hard", "Kensington Oval",
          "aggressor", "hard",
          "Eleven matches, eleven wins. Nobody came close to them in the Caribbean.",
          (("batter", 120), ("wkts_lost", 5)), _side("""
          Adam Gilchrist*; w; 94; 20; O; bat_pinch_hitter
          Matthew Hayden*; b; 94; 25; M; bat_power_surge
          Ricky Ponting; b; 95; 30; M; bat_anchor
          Michael Clarke; b; 89; 62; -S;
          Andrew Symonds; a; 89; 78; O; bat_power_hitter
          Michael Hussey*; b; 91; 35; M; bat_finisher
          Shane Watson; a; 85; 84; F;
          Brad Hogg*; l; 60; 89; -L; bowl_middle_squeeze
          Nathan Bracken; l; 42; 91; -M; bowl_powerplay
          Shaun Tait; l; 35; 90; F; bowl_wicket_hunter
          Glenn McGrath; l; 34; 95; F; bowl_economy""")),
    Stage("odi-all", "odi", "All-Time ODI XI", "ALL", 96, "Even", "Eden Gardens",
          "tactician", "hard",
          "The names on the wall of every cricket club in the world.",
          (("bowler", 4), ("big_win", (30, 4))), _side("""
          Sachin Tendulkar; b; 97; 62; L; bat_anchor
          Rohit Sharma; b; 94; 30; O; bat_power_surge
          Virat Kohli; b; 97; 30; M; bat_clutch
          Viv Richards; b; 97; 65; O; bat_power_hitter
          AB de Villiers; b; 96; 30; M; bat_finisher
          Jacques Kallis; a; 91; 85; F;
          MS Dhoni; w; 93; 25; M; bat_finisher
          Wasim Akram*; l; 66; 97; -F; bowl_yorker
          Shane Warne; l; 60; 94; L; bowl_middle_squeeze
          Muttiah Muralitharan; l; 42; 97; O; bowl_wicket_hunter
          Glenn McGrath; l; 34; 96; F; bowl_powerplay"""), boss=True),

    # ── Test ─────────────────────────────────────────────────────────
    Stage("test-zim98", "test", "Zimbabwe 1998", "ZIM", 75, "Dry", "Rawalpindi Cricket Stadium",
          "grinder", "easy",
          "Won a Test series in Pakistan, their first away from home.",
          (("batter", 80), ("day", 4)), _side("""
          Grant Flower; b; 79; 55; -S; bat_anchor
          Gavin Rennie*; b; 71; 30; -S;
          Murray Goodwin; b; 80; 30; L;
          Alistair Campbell*; b; 77; 30; O;
          Andy Flower*; w; 86; 20; O; bat_anchor
          Neil Johnson*; a; 78; 76; F;
          Guy Whittall; a; 74; 72; M;
          Heath Streak; a; 68; 85; F; bowl_wicket_hunter
          Paul Strang; l; 60; 79; L;
          Henry Olonga; l; 40; 77; F;
          Pommie Mbangwa; l; 34; 76; M;""")),
    Stage("test-eng05", "test", "England 2005", "ENG", 79, "Green", "The Oval",
          "aggressor", "normal",
          "Four fast bowlers and Flintoff's summer. The Ashes came home after sixteen years.",
          (("bowler", 6), ("day", 4)), _side("""
          Marcus Trescothick*; b; 86; 25; M; bat_fast_starter
          Andrew Strauss*; b; 85; 20; M; bat_anchor
          Michael Vaughan; b; 86; 40; O;
          Ian Bell; b; 79; 30; M;
          Kevin Pietersen; b; 88; 45; O; bat_power_surge
          Andrew Flintoff; a; 85; 91; F; bowl_wicket_hunter
          Geraint Jones; w; 74; 20; M;
          Ashley Giles; a; 65; 79; -S;
          Matthew Hoggard; l; 45; 86; M; bowl_powerplay
          Steve Harmison; l; 42; 88; F;
          Simon Jones*; l; 38; 87; F; bowl_spell_builder""")),
    Stage("test-sa12", "test", "South Africa 2012", "SA", 84, "Bouncy", "Newlands Cricket Ground",
          "grinder", "normal",
          "Took the number one ranking from England at Lord's. Amla made 311 not out at The Oval.",
          (("batter", 125), ("big_win", (100, 6))), _side("""
          Graeme Smith*; b; 89; 35; O; bat_anchor
          Alviro Petersen; b; 81; 30; M;
          Hashim Amla; b; 93; 25; M; bat_anchor
          Jacques Kallis; a; 92; 84; F;
          AB de Villiers; w; 92; 30; M; bat_clutch
          Jacques Rudolph*; b; 79; 35; L;
          JP Duminy*; a; 80; 66; O;
          Vernon Philander; a; 65; 93; M; bowl_powerplay
          Dale Steyn; l; 42; 96; F; bowl_wicket_hunter
          Morne Morkel*; l; 40; 90; F;
          Imran Tahir; l; 34; 79; L;""")),
    Stage("test-ind21", "test", "India 2021", "IND", 88, "Dusty", "M.A. Chidambaram Stadium",
          "tactician", "hard",
          "Half this side was injured when India ended Australia's 32 years unbeaten at the Gabba. "
          "Today they are all fit.",
          (("bowler", 9), ("day", 4)), _side("""
          Rohit Sharma; b; 89; 30; O;
          Shubman Gill; b; 85; 25; O;
          Cheteshwar Pujara; b; 90; 20; L; bat_anchor
          Virat Kohli; b; 93; 30; M; bat_anchor
          Ajinkya Rahane; b; 86; 20; M;
          Rishabh Pant*; w; 89; 20; M; bat_power_hitter
          Ravindra Jadeja*; a; 84; 92; -S; bowl_economy
          Ravichandran Ashwin; a; 76; 95; O; bowl_wicket_hunter
          Mohammed Shami; l; 42; 91; F;
          Ishant Sharma; l; 38; 88; F;
          Jasprit Bumrah; l; 34; 95; F; bowl_spell_builder""")),
    Stage("test-wi84", "test", "West Indies 1984", "WI", 91, "Bouncy", "Sabina Park",
          "aggressor", "hard",
          "Won 5-0 in England. Greenidge's double hundred chased 342 at Lord's on the last day.",
          (("wkts_lost", 16), ("batter", 150)), _side("""
          Gordon Greenidge; b; 93; 25; M; bat_fast_starter
          Desmond Haynes; b; 89; 20; L; bat_anchor
          Larry Gomes*; b; 86; 50; O; bat_anchor
          Viv Richards; b; 97; 60; O; bat_power_surge
          Clive Lloyd*; b; 91; 30; M;
          Jeff Dujon; w; 85; 20; M;
          Malcolm Marshall; a; 68; 98; F; bowl_wicket_hunter
          Roger Harper; a; 66; 84; O;
          Eldine Baptiste; a; 64; 84; M;
          Michael Holding; l; 46; 94; F; bowl_spell_builder
          Joel Garner; l; 42; 95; F; bowl_economy""")),
    Stage("test-aus01", "test", "Australia 2001", "AUS", 93, "Hard", "Adelaide Oval",
          "aggressor", "hard",
          "Sixteen Test wins in a row. Gilchrist walks in at number seven.",
          (("bowler", 8), ("big_win", (100, 6))), _side("""
          Matthew Hayden*; b; 92; 25; M; bat_power_surge
          Michael Slater; b; 87; 20; M; bat_fast_starter
          Justin Langer*; b; 89; 20; M; bat_anchor
          Mark Waugh; b; 90; 58; O;
          Steve Waugh; a; 93; 74; M; bat_clutch
          Ricky Ponting; b; 92; 30; M;
          Adam Gilchrist*; w; 93; 20; O; bat_power_hitter
          Shane Warne; a; 66; 97; L; bowl_wicket_hunter
          Brett Lee; l; 52; 90; F;
          Jason Gillespie; l; 48; 92; F; bowl_spell_builder
          Glenn McGrath; l; 34; 97; F; bowl_powerplay""")),
    Stage("test-all", "test", "All-Time Test XI", "ALL", 95, "Even", "Lord's Cricket Ground",
          "tactician", "hard",
          "Bradman at three, Sobers at six, Marshall with the new ball. Five days to beat them.",
          (("batter", 100), ("wkts_lost", 17)), _side("""
          Jack Hobbs; b; 95; 35; M; bat_anchor
          Sunil Gavaskar; b; 95; 25; M; bat_anchor
          Don Bradman; b; 99; 30; L; bat_late_bloomer
          Sachin Tendulkar; b; 97; 50; L; bat_anchor
          Brian Lara*; b; 97; 25; L; bat_power_surge
          Garfield Sobers*; a; 96; 88; -F; bat_clutch
          Adam Gilchrist*; w; 93; 20; O; bat_power_hitter
          Malcolm Marshall; l; 64; 98; F; bowl_wicket_hunter
          Shane Warne; l; 62; 98; L; bowl_tail_hunter
          Muttiah Muralitharan; l; 40; 98; O; bowl_wicket_hunter
          Glenn McGrath; l; 32; 97; F; bowl_powerplay"""), boss=True),
)
BY_ID = {s.id: s for s in STAGES}


def ladder(fmt):
    return [s for s in STAGES if s.fmt == fmt]


#: The shirt of each country: the badge and the bar of the drawn scorecard.
COLOURS = {"NED": "#E8641B", "AFG": "#0B4EA2", "PAK": "#0B6B3A", "SL": "#1B3F94", "IND": "#1666C8",
           "AUS": "#C99A06", "WI": "#7A1331", "ENG": "#C2182B", "KEN": "#146B3A", "SA": "#0A7A52",
           "ZIM": "#B3231D", "ALL": "#3B2A6B", "SIX": "#5B1A6E", "FAST": "#7E1D1D",
           "SPIN": "#1F5E63", "LEFT": "#4A2A86", "CAPT": "#23395B", "BEST": "#6B4E0E",
           "PPS": "#0F7A6B", "ATK": "#6D2BE0", "VIM": "#B8142F", "GJS": "#FF6A00"}


def badge(stage):
    """``("IND", "'21")``, ``("ALL", "TIME")`` or ``("GJS", "S6")``."""
    year = stage.name.rsplit(" ", 1)[-1]
    if stage.heritage:
        return stage.code, year
    return stage.code, f"'{year[-2:]}" if year.isdigit() else "TIME" if stage.code == "ALL" else "BOSS"


def strength(stage, level=0):
    """The level a side plays at, after ``level`` title defences."""
    return min(99, stage.level + LEVEL_STEP * level)


def _trait_level(target):
    return max(1, min(5, 1 + (target - 70) // 6))


def build_xi(stage, level=0, base_id=900_000, target=None):
    """The side as engine players, moved to the strength of its stage.

    The best six batters average ``target``, and so do the best five bowlers.
    A tail stays a tail, and a batter who cannot bowl does not learn to.
    """
    from services.bot_xi_builder import trait_dict
    target = target or strength(stage, level)
    rows = [line + ("",) * (6 - len(line)) for line in stage.xi]
    top = lambda i, n: sum(sorted((int(r[i]) for r in rows), reverse=True)[:n]) / n
    up_bat, up_bowl = (0, 0) if stage.heritage else (target - top(2, 6), target - top(3, 5))
    out = []
    for i, (name, role, bat, bowl, style, trait) in enumerate(rows):
        bat, bowl = int(bat), int(bowl)
        bat = bat + up_bat if role != "l" else min(bat, 68)
        bowl = bowl + up_bowl if role in "al" else bowl
        bat, bowl = (max(20, min(99, round(v))) for v in (bat, bowl))
        t = trait_dict(trait, _trait_level(target)) if trait else None
        out.append({
            "roster_id": base_id + i, "player_id": None, "name": name.rstrip("*"),
            "category": _ROLES[role],
            "rating": {"l": bowl, "a": max(bat, bowl)}.get(role, bat),
            "bat_rating": bat, "bowl_rating": bowl,
            "bowl_style": _STYLES[style.lstrip("-")],
            "bowl_hand": "Left" if style.startswith("-") else "Right",
            "bat_hand": "Left" if name.endswith("*") else "Right",
            "traits": [t] if t else [],
        })
    return out


_GOALS = {
    "batter": "One batter makes {n} or more",
    "bowler": "One bowler takes {n} or more wickets",
    "sixes": "Hit {n} or more sixes",
    "allout": "Bowl them all out",
    "restrict": "Keep them to {n} or fewer",
    "wkts_lost": "Lose {n} wickets or fewer",
    "big_win": "Win by {n[0]} runs or {n[1]} wickets",
    "day": "Win inside {n} days",
}


def goal_text(goal):
    kind, n = goal
    return _GOALS[kind].format(n=n)


def goal_met(goal, facts):
    """``facts`` is :func:`services.world_tour.game.facts` of a match you won."""
    kind, n = goal
    if kind == "big_win":
        return facts["by_innings"] or facts["by_runs"] >= n[0] or facts["by_wickets"] >= n[1]
    return {"batter": facts["top_runs"] >= (n or 0), "bowler": facts["top_wickets"] >= (n or 0),
            "sixes": facts["sixes"] >= (n or 0), "allout": facts["bowled_out"],
            "restrict": facts["theirs"] <= (n or 0), "wkts_lost": facts["wickets_lost"] <= (n or 0),
            "day": facts["days"] <= (n or 0)}[kind]


def goal_now(goal, facts):
    """A goal while the match is on: ``(mark, text)``. A cross means it is out of reach."""
    kind, n = goal
    who = lambda key: f" ({facts[key].split()[-1]})" if facts[key] else ""
    if kind == "batter":
        return "★" if facts["top_runs"] >= n else "☆", f"Batter {facts['top_runs']}/{n}{who('top_name')}"
    if kind == "bowler":
        return ("★" if facts["top_wickets"] >= n else "☆",
                f"Bowler {facts['top_wickets']}/{n} wickets{who('best_name')}")
    if kind == "sixes":
        return "★" if facts["sixes"] >= n else "☆", f"Sixes {facts['sixes']}/{n}"
    if kind == "restrict":
        return "✖" if facts["theirs"] > n else "☆", f"Runs given {facts['theirs']}, limit {n}"
    if kind == "wkts_lost":
        return "✖" if facts["wickets_lost"] > n else "☆", f"Wickets lost {facts['wickets_lost']}, limit {n}"
    if kind == "allout":
        return "☆", f"Bowl them out {facts['taken']}/{facts['to_take']}"
    if kind == "day":
        return "✖" if facts["days"] > n else "☆", f"Win inside {n} days, now day {facts['days']}"
    return "☆", goal_text(goal)
