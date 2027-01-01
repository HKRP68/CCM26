"""The Event Studio admin screen renders its wizard and keeps every bound field."""

import re
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


class StudioWizardScreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import admin
        cls.admin = admin

    def setUp(self):
        from database import Base
        from services import event_studio as studio
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        self.db = self.sessions()
        config = studio.defaults()
        config.update(kind="live", objective_scope="tournament",
                      opens_at="2026-12-01T09:00", closes_at="2026-12-24T07:00",
                      teams=[{"key": f"team-{n}", "name": f"Team {n}", "players": []}
                             for n in range(4)])
        self.event = studio.create(self.db, "Summer Cup", "summer-cup", "operator", config)
        self.db.commit()
        self.patches = [
            patch("services.event_studio_admin.get_session", self.sessions),
            patch.object(self.admin, "get_session", self.sessions),
            patch.dict(self.admin.app.config, TESTING=True, WTF_CSRF_ENABLED=False),
        ]
        for item in self.patches:
            item.start()
        self.client = self.admin.app.test_client()
        with self.client.session_transaction() as session:
            session["admin"] = True

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.db.close()
        self.engine.dispose()

    def page(self):
        response = self.client.get(f"/events/studio/{self.event.id}")
        self.assertEqual(response.status_code, 200, response.data[:4000])
        return response.get_data(as_text=True)

    def test_the_event_list_and_the_draft_screen_both_render(self):
        listing = self.client.get("/events/studio")
        self.assertEqual(listing.status_code, 200, listing.data[:4000])
        self.assertIn("Summer Cup", listing.get_data(as_text=True))
        self.assertIn("Summer Cup", self.page())

    def checklist(self, page):
        import re
        block = page.split("data-studio-checklist>")[1].split("</section>")[0]
        return re.findall(r"<strong>(.*?)</strong> · (.*?)</span>", block, re.S)

    def test_review_lists_every_problem_with_its_step(self):
        from services import event_studio as studio
        blank = studio.create(self.db, "Blank Cup", "blank-cup", "operator")
        self.db.commit()
        page = self.client.get(f"/events/studio/{blank.id}").get_data(as_text=True)
        found = dict(self.checklist(page))
        self.assertIn("start date and time", found["Dates"])
        self.assertIn("at least two teams", found["Event &amp; league"])
        self.assertIn("no fixtures yet", found["Schedule"])
        self.assertIn('data-step-to="timing" aria-label="Fix on Dates"', page)
        # Publishing says the same, and changes nothing.
        refused = self.client.post(f"/events/studio/{blank.id}", data={"action": "publish", "revision": "1",
                                                                       "step": "publish"})
        self.assertEqual(refused.status_code, 400)
        self.assertIn("to fix before this event can be published", refused.get_data(as_text=True))
        self.assertEqual(self.checklist(refused.get_data(as_text=True)), self.checklist(page))

    def test_validate_lists_fields_that_can_not_be_saved_and_keeps_them(self):
        import json
        from services import event_studio as studio
        config = {key: value for key, value in studio.revision(self.db, self.event).config.items()}
        config.update(claim_days=90, pitch="Trampoline")
        config["schedule"] = {**config["schedule"], "games": 99}
        answer = self.client.post(f"/events/studio/{self.event.id}", data={
            "action": "validate", "revision": "1", "step": "publish", "config": json.dumps(config)})
        self.assertEqual(answer.status_code, 400)
        page = answer.get_data(as_text=True)
        steps = [step for step, _ in self.checklist(page)]
        self.assertEqual(len(steps), 3, steps)
        self.assertIn("Dates", steps)
        self.assertIn("Schedule", steps)
        self.assertIn("Trampoline", page)  # The typed value is still in the editor.

    def test_awards_do_not_complain_about_a_feature_that_is_on(self):
        from services import event_studio as studio, event_studio_operations as operations
        config = studio.defaults()
        config["objective_scope"] = "tournament"
        config["competition"]["honour_board"] = True
        config["awards"] = {"champion": {"free": {"coins": 5}, "diamond": {"coins": 5}}}
        studio.normalize(config)
        self.assertEqual(operations.step_problems({**config, "claim_days": 99}),
                         [{"step": "timing", "message": "claim_days must be a whole number from 1 to 60."}])

    def test_the_draft_is_laid_out_as_numbered_wizard_steps(self):
        page = self.page()
        steps = re.findall(r'data-step="([a-z-]+)"', page)
        # Every step the creation flow names, in its order, with a nav entry each.
        self.assertEqual(steps[: len(STEPS)], STEPS)
        for step in STEPS:
            self.assertIn(f'data-step-to="{step}"', page)

    def test_every_configuration_field_the_screen_had_is_still_bound(self):
        bound = set(re.findall(r'data-config-path="([^"]+)"', self.page()))
        missing = sorted(field for field in PREVIOUSLY_BOUND if field not in bound)
        self.assertEqual(missing, [], f"fields dropped from the screen: {missing}")

    def test_the_wizard_binds_the_settings_the_json_only_fields_used_to_hide(self):
        bound = set(re.findall(r'data-config-path="([^"]+)"', self.page()))
        missing = sorted(field for field in NEWLY_BOUND if field not in bound)
        self.assertEqual(missing, [], f"settings still unreachable from the form: {missing}")


    def test_a_quick_tour_sent_twice_opens_the_draft_already_saved(self):
        from models_events import StudioEvent
        teams = {"teams": [{"key": key, "name": key.upper(), "players": []} for key in ("mi", "csk")],
                 "home_country": "", "min_overseas": 0, "max_overseas": 11}
        with patch("services.event_studio.copied_teams", lambda db, league: teams):
            url = "/events/studio/quick-tour"
            snapshot = self.client.post(url, data={"action": "teams", "league": 1}).json["snapshot"]
            form = {"action": "draft", "league": 1, "snapshot": snapshot, "name": "Tour", "mode": "single",
                    "format": "T20", "difficulty": "easy", "order": ["mi", "csk"], "submission": "a" * 24}
            first = self.client.post(url, data=form).json["url"]
            self.assertEqual(self.client.post(url, data=form).json["url"], first)
            # A change to the form, or a new page, is a new tour.
            for change in ({"name": "Other"}, {"order": ["csk", "mi"]}, {"submission": "b" * 24}):
                self.assertNotEqual(self.client.post(url, data={**form, **change}).json["url"], first)
        self.assertEqual(self.db.query(StudioEvent).filter(StudioEvent.slug.like("tour-%")).count(), 4)

    def test_permanent_deletion_requires_admin_confirmation_and_current_impact(self):
        from models import AdminLog
        from models_events import StudioEvent

        event_id = self.event.id
        url = f"/events/studio/{event_id}/deletion"
        page = self.client.get(url).get_data(as_text=True)
        impact = re.search(r'name="impact" value="([^"]+)"', page)[1]
        request = {"action": "permanent", "revision": self.event.draft_number, "impact": impact}
        anonymous = self.admin.app.test_client()
        self.assertEqual(anonymous.post(url, data={**request, "confirm": "DELETE"}).status_code, 302)
        self.assertEqual(self.client.post(url, data=request).status_code, 400)
        self.assertEqual(self.client.post(url, data={**request, "confirm": "yes"}).status_code, 400)
        stale = {**request, "confirm": "DELETE", "impact": "stale"}
        self.assertEqual(self.client.post(url, data=stale).status_code, 409)
        self.assertEqual(self.client.post(url, data={**request, "confirm": "DELETE"}).status_code, 302)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, data={**request, "confirm": "DELETE"}).status_code, 404)
        self.db.expire_all()
        self.assertIsNone(self.db.get(StudioEvent, event_id))
        self.assertEqual(self.db.query(AdminLog).filter_by(action="event_studio_delete_permanent",
                                                          target_id=event_id).count(), 1)

    def test_soft_deleted_draft_only_appears_in_recently_deleted_until_restored(self):
        event_id = self.event.id
        url = f"/events/studio/{event_id}/deletion"
        review = self.client.get(url).get_data(as_text=True)
        impact = re.search(r'name="impact" value="([^"]+)"', review)[1]
        revision = self.event.draft_number
        result = self.client.post(url, data={"action": "soft", "revision": revision,
                                            "impact": impact, "confirm": "yes"}, follow_redirects=True)
        dashboard = result.get_data(as_text=True)
        current, deleted = dashboard.split('id="recently-deleted"', 1)
        self.assertNotIn("Summer Cup", current)
        self.assertIn("Summer Cup", deleted)
        self.assertEqual(self.client.get(f"/events/studio/{event_id}/export").status_code, 404)
        self.assertEqual(self.client.post(url, data={"action": "restore", "revision": revision}).status_code, 409)
        self.assertEqual(self.client.post(url, data={"action": "restore", "revision": revision + 1}).status_code, 302)
        self.assertIn("Summer Cup", self.client.get("/events/studio").get_data(as_text=True).split('id="recently-deleted"')[0])


# The creation flow from the specification, in order.
STEPS = ["event", "timing", "schedule", "participation", "match",
         "objectives", "rewards", "features", "advanced", "publish"]

# Everything the pre-wizard screen bound, so a restructure cannot silently drop one.
PREVIOUSLY_BOUND = [
    "ai_managers.allowlist", "ai_managers.blend", "ai_managers.enabled", "ai_managers.franchises",
    "attempts", "banner_url", "challenge_style", "chapter.min_stars", "chapter.name",
    "chapter.position", "chapter.prerequisite_slug", "closes_at", "community.boss_goal",
    "community.completion_xp", "community.daily_limit", "competition.auto_start_full",
    "competition.double_no_show_points", "competition.early_start", "competition.management_cap",
    "competition.management_weights", "competition.manager_xp_cap", "competition.manager_xp_weights",
    "competition.match_rewards", "competition.min_humans", "competition.modes",
    "competition.news_upset_gap", "competition.predictor_samples", "competition.rating_k",
    "competition.registration_minutes", "description", "difficulty", "featured",
    "fixture_overrides", "fixtures", "format", "impact_player", "kind", "ladder_generator",
    "max_users", "unlimited_players", "notifications.claim_hours", "milestones", "mode", "moment.checkpoint", "moment.goal", "moment.goal_type",
    "moment.objective_baseline", "moment.overs", "moment.seed", "moment.side", "moment.start_over",
    "notifications.enabled", "notifications.reminders_hours", "objective_ladders",
    "objective_preset", "objective_scope", "objectives", "objectives_locked", "opens_at",
    "pass_inventory.auto_diamond", "pass_inventory.auto_free", "pass_inventory.cards",
    "pass_inventory.packs", "rewards", "rotation.cadence", "rotation.periods",
    "rotation.series_budget", "schedule.grace", "schedule.grand_final_reset", "schedule.groups",
    "schedule.legs", "schedule.playoffs", "schedule.preset", "schedule.previous_event_id",
    "schedule.rest_minutes", "schedule.seed", "schedule.template", "schedule.tour",
    "schedule.venue_countries", "schedule.window_hours", "teams", "timezone",
    "tournament_objectives",
]

# Settings the configuration always had but only raw JSON could reach.
NEWLY_BOUND = [
    "claim_days", "gender", "home_country", "max_overseas", "min_overseas",
    "points.loss", "points.no_result", "points.tie", "points.win",
    "schedule.blackouts", "schedule.fixtures_per_day", "schedule.games",
    "schedule.match_target", "schedule.min_rest_minutes", "schedule.playing_days",
    "schedule.qualify_per_group", "schedule.round_spacing_days", "schedule.third_place",
]
