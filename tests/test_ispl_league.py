"""The ISPL franchise league: six squads with no database rows behind them.

``/cispl`` is the ordinary Challenge League flow with two differences — ten
overs under the street rules, and squads assembled from the master card
catalogue instead of seeded by an operator. Both are easy to break silently:
a squad draw that shares players between franchises, or a league key that stops
switching the street rules on, leaves a match that still plays, just not the
one it says it is. These tests pin both, plus the tennis-ball rating layer.
"""

import random
import unittest

from services import ispl_league as L
from services import ispl_rules


def _catalogue(n_bat=120, n_bowl=90, n_ar=60, n_wk=30, seed=1):
    """A stand-in for ``player_cache.get_all_active()``."""
    rng = random.Random(seed)
    roles = ([L.ROLE_BATSMAN] * n_bat + [L.ROLE_BOWLER] * n_bowl
             + [L.ROLE_ALLROUNDER] * n_ar + [L.ROLE_KEEPER] * n_wk)
    return [{"id": i, "name": f"P{i}", "country": "India", "category": role,
             "rating": rng.randint(55, 95),
             "bat_rating": rng.randint(40, 95),
             "bowl_rating": rng.randint(30, 92),
             "bat_hand": "Right", "bowl_hand": "Right",
             "bowl_style": rng.choice(["Fast", "Off spin", "Leg break",
                                       "Medium", ""]),
             "is_active": True}
            for i, role in enumerate(roles, start=1)]


class SquadDrawTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = _catalogue()
        cls.squads = L.build_squads(pool=cls.pool)

    def test_every_franchise_gets_a_full_squad(self):
        self.assertEqual(sorted(self.squads), sorted(L.TEAM_NAMES))
        for team, cards in self.squads.items():
            self.assertEqual(len(cards), L.SQUAD_SIZE, team)

    def test_a_squad_can_field_a_legal_street_xi(self):
        """Eleven, a keeper, and five bowling options for ten overs (§30)."""
        for team, cards in self.squads.items():
            roles = {}
            for card in cards:
                roles[card["category"]] = roles.get(card["category"], 0) + 1
            self.assertGreaterEqual(roles.get(L.ROLE_KEEPER, 0), 1, team)
            bowling = (roles.get(L.ROLE_BOWLER, 0)
                       + roles.get(L.ROLE_ALLROUNDER, 0))
            self.assertGreaterEqual(bowling, 5, team)
            self.assertGreaterEqual(len(cards), 11, team)

    def test_no_player_turns_out_for_two_franchises(self):
        seen = {}
        for team, cards in self.squads.items():
            for card in cards:
                self.assertNotIn(card["id"], seen,
                                 f"{card['name']} is in {seen.get(card['id'])} "
                                 f"and {team}")
                seen[card["id"]] = team
        self.assertEqual(len(seen), L.SQUAD_SIZE * len(L.TEAM_NAMES))

    def test_the_same_catalogue_always_draws_the_same_squads(self):
        again = L.build_squads(pool=self.pool)
        for team in L.TEAM_NAMES:
            self.assertEqual([c["id"] for c in self.squads[team]],
                             [c["id"] for c in again[team]], team)

    def test_adding_a_franchise_does_not_reshuffle_the_others(self):
        extended = L.build_squads(pool=self.pool,
                                  teams=L.TEAM_NAMES + ["Pune Lanes"])
        for team in L.TEAM_NAMES[:-1]:
            # Only the last drawn squad can lose players to a new team taking
            # from the same pool, so every earlier one must be identical.
            self.assertEqual([c["id"] for c in self.squads[team]],
                             [c["id"] for c in extended[team]], team)

    def test_the_franchises_are_of_comparable_strength(self):
        averages = [sum(c["rating"] for c in cards) / len(cards)
                    for cards in self.squads.values()]
        # Banded picking means nobody takes the top eleven and nobody is left
        # the dregs: the spread between best and worst squad stays small.
        self.assertLess(max(averages) - min(averages), 6.0)

    def test_only_the_best_edition_of_a_cricketer_is_picked(self):
        """The catalogue holds several editions; a squad must field one."""
        pool = _catalogue(n_bat=40, n_bowl=40, n_ar=30, n_wk=20)
        for entry in list(pool[:20]):
            pool.append({**entry, "id": entry["id"] + 10_000,
                         "rating": entry["rating"] - 5})
        squads = L.build_squads(pool=pool)
        names = [c["name"] for cards in squads.values() for c in cards]
        self.assertEqual(len(names), len(set(names)))

    def test_a_short_catalogue_still_yields_full_squads(self):
        """Fewer keepers than the league needs must not shorten a squad."""
        pool = _catalogue(n_bat=60, n_bowl=40, n_ar=20, n_wk=3)
        squads = L.build_squads(pool=pool)
        for team, cards in squads.items():
            self.assertEqual(len(cards), L.SQUAD_SIZE, team)

    def test_unrated_and_inactive_cards_are_never_drawn(self):
        pool = _catalogue(n_bat=40, n_bowl=40, n_ar=20, n_wk=20)
        pool.append({"id": 99_001, "name": "Unrated", "category": L.ROLE_BATSMAN,
                     "rating": 0, "is_active": True})
        pool.append({"id": 99_002, "name": "Retired", "category": L.ROLE_BATSMAN,
                     "rating": 90, "is_active": False})
        drawn = {c["id"] for cards in L.build_squads(pool=pool).values()
                 for c in cards}
        self.assertNotIn(99_001, drawn)
        self.assertNotIn(99_002, drawn)


class SquadCardTests(unittest.TestCase):
    """The shim has to wear a ``ChallengePlayer``'s surface exactly."""

    def setUp(self):
        self.card = L.SquadCard(
            {"id": 7, "name": "Street Kid", "category": L.ROLE_ALLROUNDER,
             "rating": 82, "bat_rating": 80, "bowl_rating": 78,
             "bat_hand": "Left", "bowl_hand": "Right", "bowl_style": "Fast"},
            sort_order=3)

    def test_the_xi_rulebook_reads_it_like_any_squad_member(self):
        from services import xi_rules
        self.assertEqual(xi_rules.challenge_player_category(self.card),
                         L.ROLE_ALLROUNDER)
        self.assertEqual(xi_rules.challenge_rating_or_none(self.card), 82)
        self.assertTrue(xi_rules.challenge_is_bowling_option(self.card))

    def test_it_points_at_the_master_card_so_stats_are_recorded(self):
        self.assertEqual(self.card.id, 7)
        self.assertEqual(self.card.source_player_id, 7)

    def test_street_cricket_has_no_overseas_players(self):
        self.assertFalse(self.card.is_overseas)

    def test_the_engine_conversion_keeps_the_ratings(self):
        from services.cipl_match import cp_to_player_dict
        player = cp_to_player_dict(self.card)
        self.assertEqual(player["name"], "Street Kid")
        self.assertEqual(player["bat_rating"], 80)
        self.assertEqual(player["bowl_rating"], 78)
        self.assertEqual(player["roster_id"], 7)


class BrandingTests(unittest.TestCase):
    def test_every_franchise_has_a_code_and_an_emoji(self):
        for team in L.TEAM_NAMES:
            self.assertIn(team, L.TEAM_META)
            code, emoji = L.TEAM_META[team]
            self.assertTrue(2 <= len(code) <= 4, f"{team}: {code!r}")
            self.assertTrue(emoji)
        codes = [c for c, _e in L.TEAM_META.values()]
        self.assertEqual(len(codes), len(set(codes)), "two franchises share a code")

    def test_the_challenge_flow_uses_the_franchise_branding(self):
        from handlers import challenge as ch
        for team in L.TEAM_NAMES:
            self.assertEqual(ch._team_short_code(team), L.team_code(team))
            self.assertEqual(ch._team_emoji(team), L.team_emoji(team))
        # Existing league branding is untouched.
        self.assertEqual(ch._team_short_code("Mumbai Indians"), "MI")


class LeagueWiringTests(unittest.TestCase):
    def test_cispl_resolves_to_the_ispl_league(self):
        from handlers import challenge as ch
        self.assertEqual(ch._league_key_from_command("cispl"), L.LEAGUE_KEY)
        self.assertEqual(ch._league_key_from_command("challengeispl"), L.LEAGUE_KEY)
        self.assertIn(L.LEAGUE_KEY, ch.BUILT_IN_CHALLENGE_LEAGUES)
        self.assertEqual(ch.BUILT_IN_CHALLENGE_TEAMS[L.LEAGUE_KEY], L.TEAM_NAMES)

    def test_ispl_does_not_collide_with_the_plain_ispl_command(self):
        """``/ispl`` is the own-roster command, not a league command."""
        from handlers import challenge as ch
        self.assertIsNone(ch._league_key_from_command("ispl"))

    def test_the_street_rules_switch_on_for_an_ispl_draft(self):
        from handlers.challenge import is_street_draft
        self.assertTrue(is_street_draft({"league_key": L.LEAGUE_KEY}))
        self.assertTrue(is_street_draft({"host_league_key": L.LEAGUE_KEY,
                                         "target_league_key": L.LEAGUE_KEY}))

    def test_a_mixed_league_match_is_not_street_cricket(self):
        """There is no single rulebook to play a mixed match under."""
        from handlers.challenge import is_street_draft
        self.assertFalse(is_street_draft({"host_league_key": L.LEAGUE_KEY,
                                          "target_league_key": "ipl"}))
        self.assertFalse(is_street_draft({"league_key": "ipl"}))
        self.assertFalse(is_street_draft({}))

    def test_the_squads_reach_the_xi_picker(self):
        from handlers.challenge import inline_squad_cards
        draft = {"league_key": L.LEAGUE_KEY,
                 "host_team": L.TEAM_NAMES[0],
                 "ispl_squads": L.build_squads(pool=_catalogue())}
        players = inline_squad_cards(draft, "host")
        self.assertEqual(len(players), L.SQUAD_SIZE)
        self.assertTrue(all(isinstance(p, L.SquadCard) for p in players))

    def test_an_unknown_franchise_yields_no_players(self):
        from handlers.challenge import inline_squad_cards
        draft = {"league_key": L.LEAGUE_KEY, "host_team": "Nowhere United",
                 "ispl_squads": L.build_squads(pool=_catalogue())}
        self.assertEqual(inline_squad_cards(draft, "host"), [])

    def test_the_squads_are_drawn_once_and_cached_on_the_draft(self):
        draft = {"league_key": L.LEAGUE_KEY,
                 "ispl_squads": {"Mumbai Gullies": [{"id": 1, "name": "Only"}]}}
        self.assertEqual(L.squads_for_draft(draft),
                         {"Mumbai Gullies": [{"id": 1, "name": "Only"}]})

    def test_the_ai_opponent_sees_full_franchise_squads(self):
        """Without this the bot reads every franchise as empty."""
        from handlers.challenge import _league_squad_sizes
        draft = {"league_key": L.LEAGUE_KEY,
                 "ispl_squads": L.build_squads(pool=_catalogue())}
        sizes = _league_squad_sizes(None, draft)
        self.assertEqual(set(sizes), set(L.TEAM_NAMES))
        for team, size in sizes.items():
            self.assertGreaterEqual(size, 11, team)


class TennisBallRatingTests(unittest.TestCase):
    """The street game rewards different skills — by a little, not a lot."""

    def test_pace_gains_and_spin_loses_on_a_tape_ball(self):
        self.assertGreater(ispl_rules.street_bowl_delta({"bowl_style": "Fast"}), 0)
        self.assertGreater(ispl_rules.street_bowl_delta({"bowl_style": "Medium"}), 0)
        self.assertLess(ispl_rules.street_bowl_delta({"bowl_style": "Off spin"}), 0)
        self.assertLess(ispl_rules.street_bowl_delta({"bowl_style": "Leg break"}), 0)
        self.assertEqual(ispl_rules.street_bowl_delta({"bowl_style": ""}), 0.0)
        self.assertEqual(ispl_rules.street_bowl_delta({}), 0.0)

    def test_power_gains_and_pure_timing_loses(self):
        self.assertGreater(ispl_rules.street_bat_delta({"bat_rating": 90}), 0)
        self.assertLess(ispl_rules.street_bat_delta({"bat_rating": 50}), 0)
        self.assertEqual(ispl_rules.street_bat_delta({"bat_rating": 70}), 0.0)
        self.assertEqual(ispl_rules.street_bat_delta({}), 0.0)

    def test_nothing_moves_by_more_than_the_cap(self):
        for player in ({"bowl_style": "Fast", "bat_rating": 99},
                       {"bowl_style": "Off spin", "bat_rating": 1}):
            self.assertLessEqual(abs(ispl_rules.street_bat_delta(player)),
                                 ispl_rules.STREET_MAX_DELTA)
            self.assertLessEqual(abs(ispl_rules.street_bowl_delta(player)),
                                 ispl_rules.STREET_MAX_DELTA)

    def test_the_printed_card_rating_is_never_changed(self):
        xi = [{"bat_rating": 90, "bowl_rating": 80, "bowl_style": "Fast"}]
        ispl_rules.apply_street_ratings(xi)
        self.assertEqual(xi[0]["card_bat_rating"], 90)
        self.assertEqual(xi[0]["card_bowl_rating"], 80)
        self.assertGreater(xi[0]["bat_rating"], 90)
        self.assertGreater(xi[0]["bowl_rating"], 80)

    def test_both_engines_rating_fields_move_together(self):
        """The two engines read two names for the same number."""
        xi = [{"bat_rating": 90, "batting_rating": 90.0,
               "bowl_rating": 80, "bowling_rating": 80.0, "bowl_style": "Fast"}]
        ispl_rules.apply_street_ratings(xi)
        self.assertEqual(xi[0]["bat_rating"], xi[0]["batting_rating"])
        self.assertEqual(xi[0]["bowl_rating"], xi[0]["bowling_rating"])

    def test_applying_it_twice_changes_nothing(self):
        """A resumed match must not be adjusted a second time."""
        xi = [{"bat_rating": 90, "bowl_rating": 80, "bowl_style": "Fast"}]
        self.assertEqual(ispl_rules.apply_street_ratings(xi), 2)
        once = dict(xi[0])
        self.assertEqual(ispl_rules.apply_street_ratings(xi), 0)
        self.assertEqual(xi[0], once)

    def test_a_rating_never_falls_below_one(self):
        xi = [{"bat_rating": 1, "bowl_rating": 1, "bowl_style": "Off spin"}]
        ispl_rules.apply_street_ratings(xi)
        self.assertGreaterEqual(xi[0]["bat_rating"], 1.0)
        self.assertGreaterEqual(xi[0]["bowl_rating"], 1.0)

    def test_the_profile_says_how_a_player_suits_the_street_game(self):
        self.assertIn("street game", ispl_rules.street_profile(
            {"bowl_style": "Fast", "bat_rating": 90}))
        self.assertIn("Tape-ball", ispl_rules.street_profile(
            {"bowl_style": "Fast", "bat_rating": 50}))
        self.assertIn("Power", ispl_rules.street_profile(
            {"bowl_style": "Leg break", "bat_rating": 90}))
        self.assertEqual(ispl_rules.street_profile({"bat_rating": 70}), "")


class RatingsInTheMatchTests(unittest.TestCase):
    """The layer has to reach what the engines actually read."""

    def _xi(self, offset):
        from tests.test_bot_match_flow import _make_xi
        return _make_xi(80, offset)

    def test_an_ispl_match_state_is_street_rated(self):
        from services import cipl_match
        state = cipl_match.build_cipl_state(
            match_id=1, overs=10, bat_user_id=1, bowl_user_id=2,
            bat_user_tg=1, bowl_user_tg=2, bat_xi=self._xi(0),
            bowl_xi=self._xi(5000), bat_team_name="A", bowl_team_name="B",
            chat_id=1, pitch_type="Hard", ispl=True)
        adjusted = [p for p in state["bowl_xi"] if "card_bowl_rating" in p]
        self.assertTrue(adjusted, "no bowler was street-rated")
        for player in adjusted:
            self.assertNotEqual(player["bowl_rating"], player["card_bowl_rating"])

    def test_an_ordinary_match_state_is_untouched(self):
        from services import cipl_match
        state = cipl_match.build_cipl_state(
            match_id=1, overs=20, bat_user_id=1, bowl_user_id=2,
            bat_user_tg=1, bowl_user_tg=2, bat_xi=self._xi(0),
            bowl_xi=self._xi(5000), bat_team_name="A", bowl_team_name="B",
            chat_id=1, pitch_type="Hard")
        for player in state["bowl_xi"] + state["bat_xi"]:
            self.assertNotIn("card_bowl_rating", player)
            self.assertNotIn("street_rated", player)

    def test_the_sim_applies_it_to_what_its_engine_reads(self):
        from services import sim_match
        from services.match_formats import FORMATS
        random.seed(4)
        match = sim_match.simulate_match(
            self._xi(0), self._xi(5000), 10, "Flat", "A", "B",
            fmt=FORMATS["ISPL"])
        pace = [p for p in match["innings1"]["bowl_plan"]
                if ispl_rules.bowling_family(p) == "pace"]
        self.assertTrue(pace, "no pace bowler bowled")
        for player in pace:
            self.assertGreater(player["bowling_rating"],
                               player["card_bowl_rating"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
