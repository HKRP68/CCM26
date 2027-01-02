"""Flask integration for Events Studio and the signed Events Hub API."""

from datetime import datetime
import json
from secrets import token_hex

from flask import abort, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError

from database import get_session
from models import ChallengeLeague, Player, User
from models_events import (
    StudioAudit, StudioAwardMedia, StudioCompetition, StudioEnrollment, StudioEntitlement, StudioEvent, StudioFixture,
    StudioGame, StudioGroupNotice, StudioLobbyCard, StudioMatchBroadcast, StudioParticipant, StudioRemovedEvent,
    StudioRevision, StudioStarClaim,
)
from services import event_studio as studio, event_studio_import as imports, event_studio_play as play
from services import event_studio_competition as competitions, event_studio_objectives as goals
from services import event_studio_operations as operations
from services import event_studio_announce as announce, event_studio_deletion as deletion, event_studio_report as reports
from services import event_studio_preview as player_preview, event_studio_rerun as rerun, event_studio_seats as seats
from services import event_studio_series as series, event_studio_switches as switches
from services.economy_transactions import reserve_miniapp_action
from services.event_studio_rules import liability
from services.event_studio_schedule import utc_instant, utc_text

MAX_CONFIG = 300_000


def _decode(value):
    if not value or len(value) > MAX_CONFIG:
        raise ValueError("The event configuration is missing or too large.")
    return studio.normalize(json.loads(value))


def _draft_form(*, normalized=True):
    body = request.form["config"]
    if not body or len(body) > MAX_CONFIG:
        raise ValueError("The event configuration is missing or too large.")
    raw = json.loads(body)
    if not isinstance(raw, dict):
        raise ValueError("Enter a configuration object.")
    for key in ("kind", "format", "timezone", "opens_at", "closes_at", "description"):
        if key in request.form:
            raw[key] = request.form[key].strip()
    return studio.normalize(raw) if normalized else raw


def _actor():
    return str(session.get("admin_username") or "admin")[:100]


def _checklist(db, event, config, problems=None):
    """What still stops this draft, in the order of the steps."""
    titles = operations.STEP_TITLES
    order = list(titles)
    if problems is not None:
        return [{**row, "title": titles[row["step"]]} for row in sorted(problems, key=lambda row: order.index(row["step"]))]
    saved = operations.state(db, event)
    found = [{"step": step, "message": "Finish the fields you saved unfinished on this step."}
             for step in ((saved.incomplete or {}) if saved else {}) if step in titles]
    return _checklist(db, event, config, found + studio.publish_problems(db, config, datetime.utcnow()))


def _screen(db, event=None, config=None, preview=None, error=None, raw=None, problems=None):
    all_events = select(StudioEvent).where(StudioEvent.status != deletion.DELETED).order_by(StudioEvent.id.desc())
    query = (request.args.get("q") or "").strip()[:120]
    status_filter = request.args.get("status") or ""
    if not event and query:
        all_events = all_events.where(or_(StudioEvent.name.icontains(query, autoescape=True),
                                          StudioEvent.slug.icontains(query, autoescape=True)))
    now = datetime.utcnow()
    removed = db.execute(select(StudioEvent, StudioRemovedEvent).join(StudioRemovedEvent)
                         .where(StudioEvent.status == deletion.DELETED)
                         .order_by(StudioRemovedEvent.removed_at.desc(), StudioEvent.id.desc())).all() if not event else []
    events, labels = [], {}
    for item in db.scalars(all_events):
        rev = studio.revision(db, item, published=True) if item.published_number else None
        label = operations.label(item, rev.config if rev else {}, now)
        if event or not status_filter or label == status_filter or (status_filter == "completed" and label == "closing"):
            events.append(item)
            labels[item.id] = operations.STATUS_LABELS[label]
        if len(events) == 100:
            break
    totals = reports.overview(db, [item.id for item in events]) if not event else {}
    periods = {}
    for item in events if not event else ():
        rev = studio.revision(db, item, published=bool(item.published_number))
        zone = rev.config["timezone"]
        try:
            periods[item.id] = [reports.local(value, zone) for value in (
                (item.opens_at, item.closes_at) if item.published_number else
                (rev.config["opens_at"], rev.config["closes_at"])) if value]
        except ValueError:
            periods[item.id] = []  # A draft may still hold dates that can not be read.
        totals[item.id]["limit"] = (seats.limit(seats.current(db, item, rev.config)) if item.published_number else None)
    admin_state = operations.state(db, event) if event else None
    revision = studio.revision(db, event, published=bool(event.published_number)) if event else None
    current = config if config is not None else revision.config if revision else studio.defaults()
    if event and event.published_number:
        current = operations.public_config(db, event, current)
    matches = report = None
    if event and event.published_number:
        view = request.values.get("show")
        if view not in reports.VIEWS:
            stuck = reports.overview(db, [event.id])[event.id]["stuck"]
            view = "stuck" if stuck else "open" if event.status in deletion.ACTIVE else "all"
        matches = reports.matches(db, event, current, view, request.values.get("find"), now)
        if request.args.get("report"):
            report = reports.report(db, event, current)
    step = request.form.get("step") or request.args.get("step") or (
        (admin_state.resume_step or admin_state.last_step) if admin_state else "") or "event"
    incomplete = (admin_state.incomplete or {}).get(step, {}) if admin_state and event.status == "draft" else {}
    impact = operations.impact(db, event) if event and event.published_number else None
    events_activity = None
    history = []
    audit = []
    if event:
        history = db.scalars(select(StudioRevision).filter_by(event_id=event.id)
                             .order_by(StudioRevision.number.desc()).limit(20)).all()
        if event.status != "draft":
            audit = db.scalars(select(StudioAudit).filter_by(event_id=event.id)
                              .order_by(StudioAudit.id.desc()).limit(20)).all()
            entries = select(StudioEnrollment.id).where(StudioEnrollment.event_id == event.id)
            events_activity = {
                "enrolled": db.scalar(select(func.count()).select_from(entries.subquery())),
                "results": db.execute(select(StudioGame.status, func.count()).where(
                    StudioGame.enrollment_id.in_(entries)).group_by(StudioGame.status)).all(),
                "claims": db.execute(select(StudioEntitlement.claimed_at.is_not(None), func.count()).where(
                    StudioEntitlement.enrollment_id.in_(entries)).group_by(
                        StudioEntitlement.claimed_at.is_not(None))).all(),
            }
            if current["kind"] == "live":
                from services.event_studio_participation import active

                users = set(db.scalars(select(StudioParticipant.user_id).where(
                    StudioParticipant.event_id == event.id, StudioParticipant.user_id.is_not(None))))
                users.update(db.scalars(select(StudioEnrollment.user_id).filter_by(event_id=event.id)))
                participants = {user_id: active(db, user_id, datetime.utcnow()) for user_id in users}
                events_activity["active_humans"] = sum(any(row['event_id'] == event.id for row in records)
                                                       for records in participants.values())
                events_activity["participation_conflicts"] = {user_id: records for user_id, records in participants.items()
                                                              if len(records) > 1}
                personal = select(StudioGame.id).where(StudioGame.enrollment_id.in_(entries))
                shared = (select(StudioFixture.id).join(StudioCompetition)
                          .where(StudioCompetition.event_id == event.id))
                events_activity["card_failures"] = db.execute(
                    select(StudioMatchBroadcast.match_kind, StudioMatchBroadcast.match_id,
                           StudioMatchBroadcast.source, StudioMatchBroadcast.failure)
                    .where(StudioMatchBroadcast.failure.is_not(None),
                           or_(and_(StudioMatchBroadcast.match_kind == "campaign",
                                    StudioMatchBroadcast.match_id.in_(personal)),
                               and_(StudioMatchBroadcast.match_kind == "competition",
                                    StudioMatchBroadcast.match_id.in_(shared))))
                    .order_by(StudioMatchBroadcast.id.desc()).limit(20)).all()
                events_activity["lobby_card_failures"] = db.execute(
                    select(StudioLobbyCard.competition_id, StudioLobbyCard.failure).join(StudioCompetition)
                    .where(StudioCompetition.event_id == event.id, StudioLobbyCard.failure.is_not(None))
                    .order_by(StudioLobbyCard.competition_id.desc()).limit(20)).all()
            if goals.tournament(current):
                events_activity["competitions"] = db.execute(
                    select(StudioCompetition, func.count(StudioParticipant.id),
                           func.sum(case((StudioParticipant.user_id.is_not(None), 1), else_=0)),
                           func.coalesce(User.first_name, User.username, "Manager"))
                    .join(User, User.id == StudioCompetition.host_id)
                    .outerjoin(StudioParticipant, StudioParticipant.competition_id == StudioCompetition.id)
                    .where(StudioCompetition.event_id == event.id)
                    .group_by(StudioCompetition.id, User.first_name, User.username)
                    .order_by(StudioCompetition.id.desc()).limit(50)).all()
                events_activity["award_art_ready"] = set(db.scalars(
                    select(StudioAwardMedia.competition_id).join(StudioCompetition)
                    .where(StudioCompetition.event_id == event.id, StudioAwardMedia.generated_at.is_not(None))))
                events_activity["delivery"] = db.scalars(select(StudioGroupNotice).join(StudioCompetition)
                    .where(StudioCompetition.event_id == event.id)
                    .order_by(StudioGroupNotice.id.desc()).limit(30)).all()
                events_activity["star_claims"] = db.execute(
                    select(StudioStarClaim, StudioParticipant.competition_id, StudioParticipant.team_key)
                    .join(StudioParticipant, StudioParticipant.id == StudioStarClaim.participant_id)
                    .where(StudioParticipant.event_id == event.id).order_by(StudioStarClaim.id.desc()).limit(80)).all()
                members = db.scalars(select(StudioParticipant).where(
                    StudioParticipant.event_id == event.id, StudioParticipant.user_id.is_not(None))
                    .order_by(StudioParticipant.id.desc()).limit(40)).all()
                events_activity["objective_progress"] = [(member, competitions._progress(db, member, current, datetime.utcnow()))
                                                          for member in members]
    clean_config = {key: value for key, value in current.items() if key in studio.defaults()}
    if event and event.published_number:
        latest = studio.revision(db, event).config
        proposed = {key: value for key, value in latest.items() if key in studio.defaults()}
        edit_config = operations.public_config(db, event, proposed)
    else:
        edit_config = incomplete.get("config", clean_config) if not preview and not error else clean_config
        if raw is not None:
            # A refused check must not throw away what the operator typed.
            edit_config = raw
    checklist = None
    if event and event.status == "draft":
        checklist = _checklist(db, event, clean_config, problems)
    from services.event_studio_items import liability as inventory_liability
    from services.event_studio_awards import liability as award_liability
    from services.event_studio_star_shop import liability as shop_liability
    from services.pitch_report import WEATHERS
    return render_template("admin_event_studio.html", events=events, event=event, config=current, removed=removed,
                           config_json=json.dumps(edit_config, indent=2, ensure_ascii=False),
                           event_labels=labels, event_query=query, status_filter=status_filter,
                           status_labels=operations.STATUS_LABELS, impact=impact,
                           impact_key=studio.digest(impact) if impact else "",
                           completed_steps=admin_state.completed if admin_state else [],
                           incomplete_fields=incomplete.get("fields", {}),
                           last_step=admin_state.last_step if admin_state else None,
                           saved_fixtures=bool(revision and revision.config.get("fixtures")),
                           squad_cards_json=json.dumps(_squad_cards(db, current), ensure_ascii=False),
                           totals=totals, periods=periods, matches=matches, report=report,
                           fixture_rows=(reports.schedule_rows(current) if event and event.status != "draft" else []),
                           real_rows=([(row, {"match": f'{shown["home"]} v {shown["away"]}', "opens": shown["opens"]})
                                       for row, shown in zip(current["fixtures"], reports.schedule_rows(current))]
                                      if event and event.published_number else []),
                           step=step, checklist=checklist, steps=list(operations.STEP_TITLES.items()),
                           checklist_saved=not (preview or error),
                           leagues=db.scalars(select(ChallengeLeague).order_by(ChallengeLeague.name).limit(200)).all(),
                           history=history, stale=studio.stale(current), preview=preview, error=error,
                           inventory_maximum=inventory_liability(current),
                           shop_maximum=shop_liability(current), award_maximum=award_liability(current),
                           activity=events_activity, audit=audit, maximum=liability(current),
                           launch=announce.view(db, event, current) if event else None, launch_when=announce.WHEN,
                           launch_open=bool(event and event.status in announce.POSTABLE),
                           now=datetime.utcnow(),
                           again=(rerun.suggestion(event, current, datetime.utcnow())
                                  if event and event.published_number else None),
                           seat_limit=seats.limit(current),
                           seats_taken=seats.taken(db, event) if event and event.published_number else 0,
                           pitches=[pitch for pitch in studio.PITCHES if pitch not in studio.LEGACY_PITCHES],
                           weathers=WEATHERS, stadium_countries=_stadium_countries(),
                           publish_enabled=studio.allowed(current["kind"], current["format"]),
                           news_preview=_news_preview(db, event, current),
                           objective_metrics=goals.METRICS, objective_max=goals.max_stars(current),
                           objective_warnings=goals.warnings(current),
                           rollout_missing=switches.turned_off(studio.missing_rollout(current["kind"], current["format"])),
                           switches=switches.rows(),
                           multi_reason=competitions.mode_reason(current, "multi"),
                           multi_enabled=competitions.mode_enabled(current, "multi"))


CARD_SEARCH_LIMIT = 40


def _card_rows(db, ids):
    """The cards a draft's squads name, so the editor can show players not IDs."""
    wanted = {pid for pid in ids if isinstance(pid, int)}
    if not wanted:
        return {}
    rows = db.scalars(select(Player).where(Player.id.in_(wanted))).all()
    return {row.id: _card_view(row) for row in rows}


def _card_view(card):
    return {"id": card.id, "name": card.name, "version": card.version or "Base",
            "rating": card.rating, "category": card.category, "country": card.country,
            "gender": card.gender, "retired": not card.is_active or bool(card.is_career)}


def _squad_cards(db, config):
    return _card_rows(db, [pid for team in config.get("teams", [])
                           if isinstance(team, dict) and isinstance(team.get("players"), list)
                           for pid in team["players"]])


def _news_preview(db, event, config):
    if not event or not event.published_number or not config.get("competition", {}).get("news"):
        return []
    from services import event_studio_insights as newsroom
    rooms = db.scalars(select(StudioCompetition).filter_by(event_id=event.id)
                       .where(StudioCompetition.started_at.is_not(None))
                       .order_by(StudioCompetition.id.desc()).limit(4))
    result = []
    for room in rooms:
        frozen = competitions._table_config(competitions._config(db, room))
        result.extend(newsroom.match_news(frozen, competitions._rows(db, room),
                      newsroom.performances(db, room.id), limit=5)["items"])
    return sorted(result, key=lambda item: item["recorded_at"], reverse=True)


def _stadium_countries():
    """The countries Stadium Data has a ground in, for the venue-country help."""
    from services.tournament_stadiums import all_rows
    return sorted({str(row.get("country")).strip() for row in all_rows() if row.get("country")})


class Unfinished(ValueError):
    """A draft that can not be published, with everything left to fix."""

    def __init__(self, problems, raw=None):
        count = len(problems)
        super().__init__(f"{count} thing{'' if count == 1 else 's'} to fix before this event can be published. "
                         "The list is on the Review step.")
        self.problems, self.raw = problems, raw


def _change(db, event, expected, action):
    if event.status != "draft" or expected != event.draft_number:
        raise studio.Conflict("The draft changed. Reload it before making changes.")
    if action == "publish":
        saved = operations.state(db, event)
        if saved and saved.incomplete:
            raise ValueError("Complete saved fields on " + ", ".join(saved.incomplete) + " before publishing.")
        now = datetime.utcnow()
        found = studio.publish_problems(db, studio.revision(db, event).config, now)
        if found:
            raise Unfinished(found)
        when = request.form.get("announce") or "no"
        if when != "no":
            announce.require_group()
        studio.publish(db, event, expected, _actor(), now)
        if when != "no":
            announce.queue(db, event, when, _actor(), now)
        return None
    if action == "restore":
        old = db.get(StudioRevision, (event.id, int(request.form["restore_number"])))
        if not old:
            raise ValueError("Draft revision was not found.")
        current = studio.revision(db, event).config
        if current["fixtures"] and current["fixtures"] != old.config["fixtures"] and request.form.get("replace_schedule") != "yes":
            raise ValueError("Confirm replacement of the saved schedule before restoring this revision.")
        studio.save(db, event, expected, old.config, _actor(), "restore")
        progress = operations.state(db, event)
        if progress:
            progress.incomplete, progress.completed = {}, []
            progress.last_step = progress.resume_step = None
        return None
    step = request.form.get("step")
    if action in ("save", "save_next") and step in operations.STEPS:
        invalid = json.loads(request.form.get("incomplete_fields", "{}"))
        if not isinstance(invalid, dict) or any(not isinstance(value, str) for value in invalid.values()):
            raise ValueError("Invalid draft field data.")
        working = (studio.revision(db, event).config if "$source" in invalid
                   else _draft_form(normalized=False))
        g.studio_step_issue = operations.save_step(db, event, expected, working, step, _actor(), invalid)
        order = list(operations.STEPS)
        g.studio_next_step = (order[min(order.index(step) + 1, len(order) - 1)]
                              if action == "save_next" and not g.studio_step_issue else step)
        operations.state(db, event).resume_step = g.studio_next_step
        return None
    if action == "validate":
        raw = _draft_form(normalized=False)
        try:
            config = studio.normalize(raw)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            found = operations.step_problems(raw)
            raise Unfinished(found, raw) from exc
        g.studio_config = config
        found = studio.publish_problems(db, config, datetime.utcnow())
        if found:
            raise Unfinished(found)
    else:
        config = _draft_form()
        g.studio_config = config
    if action == "copy":
        league_id = (request.form.get("league_id") or "").strip()
        if not league_id.isdigit():
            raise ValueError("Choose a Challenge League before copying teams and squads.")
        copied = studio.copied_teams(db, int(league_id))
        config.update(copied)
        studio.save(db, event, expected, config, _actor(), "copy_squads")
        g.studio_copied = copied["teams"]
    elif action in ("import_teams", "import_squads"):
        text = request.form.get("import_data", "")
        if not text or len(text) > 100_000:
            raise ValueError("Import between 1 and 100,000 characters.")
        config["teams"] = (imports.teams_import(text, config["teams"]) if action == "import_teams"
                           else imports.squad_import(db, text, config["teams"]))
        config = studio.normalize(config)
        return config, {"key": "import", "old_fixtures": len(config["fixtures"]),
                        "old_max": liability(config)}
    elif action in (*studio.ACTIONS, "all"):
        regenerated = studio.generate(config, action, overwrite=request.form.get("overwrite") == "yes")
        return regenerated, {"key": action, "old_fixtures": len(config["fixtures"]),
                             "old_max": liability(config)}
    elif action == "validate_schedule":
        regenerated = studio.generate(config, "schedule") if (
            config["schedule"]["preset"] == "json" or
            config["schedule"]["playoffs"] == "custom" and config["schedule"]["custom_playoffs"]) else config
        from services.event_studio_schedule import validate
        validate(regenerated, regenerated["fixtures"])
        return regenerated, {"key": "schedule_valid", "old_fixtures": len(config["fixtures"]),
                             "old_max": liability(config)}
    elif action == "validate":
        studio.check_publication_rollout(config)
        frozen, opens, closes, maximum = studio.validate_publish(db, config, datetime.utcnow())
        editions = studio.rotation_editions(frozen, opens, closes, maximum)
        return config, {"key": "validate", "maximum": maximum,
                        "editions": [(utc_text(start), utc_text(end)) for _, start, end in editions]}
    elif action == "save_schedule":
        operations.save_schedule(db, event, expected, config, _actor(), request.form.get("replace_schedule") == "yes")
    elif action in ("save", "apply"):
        if config["fixtures"] != studio.revision(db, event).config["fixtures"]:
            operations.save_schedule(db, event, expected, config, _actor(),
                                     request.form.get("replace_schedule") == "yes", schedule_only=False)
        else:
            studio.save(db, event, expected, config, _actor(), action)
    else:
        raise ValueError("Unknown draft action.")
    return None


def install(app, login_required, csrf_exempt, webapp_auth):
    @app.route("/events/studio", methods=["GET", "POST"])
    @login_required
    def admin_event_studio():
        with get_session() as db:
            if request.method == "GET":
                return _screen(db)
            if request.content_length is not None and request.content_length > MAX_CONFIG * 4:
                abort(413)
            try:
                initial = None
                copy = request.form.get("copy_event")
                imported = request.form.get("import_config")
                if copy:
                    source = db.get(StudioEvent, int(copy))
                    if source is None or source.status == deletion.DELETED:
                        raise ValueError("Source event was not found.")
                    if request.form.get("upgrade_edition"):
                        event = studio.upgraded_edition(db, source, request.form.get("name"),
                                                        request.form.get("slug", ""), _actor())
                        db.commit()
                        flash("Upgraded draft created. Set new dates, generate fixtures and objectives, then validate.", "info")
                        return redirect(url_for("admin_event_studio_detail", event_id=event.id))
                    raw = operations.public_config(db, source, studio.revision(db, source).config)
                    initial = {key: value for key, value in raw.items() if key in studio.defaults()}
                elif imported:
                    initial = _decode(imported)
                event = studio.create(db, request.form.get("name"), request.form.get("slug", ""), _actor(), initial,
                                      command_id=request.form.get("command_id"))
                db.commit()
                return redirect(url_for("admin_event_studio_detail", event_id=event.id))
            except (ValueError, KeyError, TypeError, AttributeError, IntegrityError) as exc:
                db.rollback()
                message = str(exc) if isinstance(exc, ValueError) else "Check the event fields and ensure the slug is unique."
                return _screen(db, error=message), 400

    @app.route("/events/studio/settings", methods=["POST"])
    @login_required
    def admin_event_studio_settings():
        with get_session() as db:
            switches.save(db, set(request.form.getlist("on")), _actor(), datetime.utcnow())
            db.commit()
        switches.reload()
        flash("Settings saved. The bot follows within a few seconds.", "success")
        return redirect(url_for("admin_event_studio") + "#studio-settings")

    @app.route("/events/studio/quick-tour", methods=["POST"])
    @login_required
    def admin_event_quick_tour():
        from services.event_quick_tour import prepare

        if request.content_length and request.content_length > MAX_CONFIG * 4:
            abort(413)
        with get_session() as db:
            try:
                form = request.form
                league = form.get("league", type=int)
                if not league or not 0 < league <= 2147483647:
                    raise ValueError("Select a Challenge League.")
                copied = studio.copied_teams(db, league)
                if len(copied["teams"]) < 2:
                    raise ValueError("Select a league with at least two active teams.")
                if form.get("action") == "teams":
                    return {"teams": [{"key": t["key"], "name": t["name"], "count": len(t["players"])}
                                      for t in copied["teams"]], "snapshot": studio.digest(copied)}
                if form.get("action") != "draft" or form.get("snapshot") != studio.digest(copied):
                    raise ValueError("League data changed. Reload the teams and check their order.")
                cards = _card_rows(db, [pid for t in copied["teams"] for pid in t["players"]])
                try:
                    event_goals = json.loads(form.get("event_missions") or "[]")
                except (json.JSONDecodeError, RecursionError) as exc:
                    raise ValueError("Check the event missions JSON.") from exc
                slug = "tour-" + token_hex(6)
                if form.get("submission"):
                    # The same form sent again means the first answer was lost: open that draft.
                    sent = sorted((key, value) for key, value in form.items(multi=True) if key != "csrf_token")
                    order = form.getlist("order")
                    slug = "tour-" + studio.digest({"form": sent, "order": order, "actor": _actor()})[:20]
                    saved = db.scalar(select(StudioEvent).filter_by(slug=slug))
                    if saved is not None and saved.status != deletion.DELETED:
                        return {"url": url_for("admin_event_studio_detail", event_id=saved.id, step="publish")}
                    if saved is not None:
                        slug = "tour-" + token_hex(6)
                config = prepare(studio.defaults(), copied, form.getlist("order"), form.get("mode"),
                                 form.get("schedule", ""), form.get("format"), difficulty=form.get("difficulty"),
                                 cards=cards, event_goals=event_goals)
                config["notifications"]["enabled"] = True
                config = studio.generate(studio.normalize(config), "schedule")
                if len(json.dumps(config)) > MAX_CONFIG:
                    raise ValueError("Tour exceeds the editor size limit. Try fewer matches.")
                event = studio.create(db, form.get("name"), slug, _actor(), config)
                target = url_for("admin_event_studio_detail", event_id=event.id, step="publish")
                db.commit()
                return {"url": target}
            except (ValueError, IntegrityError) as exc:
                db.rollback()
                return {"error": str(exc) if isinstance(exc, ValueError) else "Could not save this draft."}, 400

    @app.route("/events/studio/series", methods=["POST"])
    @login_required
    def admin_event_series():
        """A real series from its schedule: list the teams, check the schedule, or make the draft."""
        if request.content_length and request.content_length > MAX_CONFIG * 4:
            abort(413)
        form, now = request.form, datetime.utcnow()
        with get_session() as db:
            try:
                league = form.get("league", type=int)
                if not league or not 0 < league <= 2147483647:
                    raise ValueError("Choose the league your teams are in.")
                copied = studio.copied_teams(db, league)
                if len(copied["teams"]) < 2:
                    raise ValueError("This league needs at least two active teams.")
                if form.get("action") == "teams":
                    return {"teams": [{"name": team["name"], "players": len(team["players"])} for team in copied["teams"]]}
                config, rows, notes = series.prepare(
                    copied, form.get("schedule"), form.get("format"), now, first_day=form.get("first_day") or None,
                    prize=form.get("prize", type=int) or 0)
                if len(json.dumps(config)) > MAX_CONFIG:
                    raise ValueError("This schedule is too long for one event. Split it into two.")
                if form.get("action") != "create":
                    off = switches.turned_off(studio.missing_rollout("live", config["format"]) or [
                        key for key in competitions.friend_switches(config) if not studio.flag(key)], operator=True)
                    return {**series.summary(config, rows, notes), "switched_off": off}
                # Sending the same form twice opens the first draft again.
                submission = form.get("submission", "")
                slug = "series-" + (studio.digest({"submission": submission, "actor": _actor()})[:20]
                                    if submission else token_hex(10))
                saved = db.scalar(select(StudioEvent).filter_by(slug=slug))
                if saved is None:
                    saved = studio.create(db, form.get("name"), slug, _actor(), config)
                target = url_for("admin_event_studio_detail", event_id=saved.id, step="publish")
                db.commit()
                return {"url": target}
            except (ValueError, IntegrityError) as exc:
                db.rollback()
                return {"error": str(exc) if isinstance(exc, ValueError) else "Could not save this event. Try again."}, 400

    @app.route("/events/studio/players")
    @login_required
    def admin_event_studio_players():
        """Active master cards matching a name, for the squad editor's picker.

        Read-only and deliberately narrow: it returns the same fields the editor
        renders, never a whole card, and only cards a squad may actually hold.
        """
        term = (request.args.get("q") or "").strip()
        if len(term) < 2:
            return {"players": []}
        with get_session() as db:
            like = f"%{term.lower()}%"
            rows = db.scalars(
                select(Player).where(func.lower(Player.name).like(like),
                                     Player.is_active.is_(True), Player.is_career.is_(False))
                .order_by(Player.rating.desc(), Player.name).limit(CARD_SEARCH_LIMIT)).all()
            return {"players": [_card_view(row) for row in rows]}

    @app.route("/events/studio/<int:event_id>", methods=["GET", "POST"])
    @login_required
    def admin_event_studio_detail(event_id):
        with get_session() as db:
            event = db.get(StudioEvent, event_id)
            if event is None:
                abort(404)
            if request.method == "GET":
                if event.status == deletion.DELETED:
                    return redirect(url_for("admin_event_studio_deletion", event_id=event.id))
                return _screen(db, event)
            if request.content_length is not None and request.content_length > MAX_CONFIG * 4:
                abort(413)
            try:
                event = studio.lock(db, StudioEvent, event_id)
                if event is None or event.status == deletion.DELETED:
                    abort(404)
                action = request.form.get("action")
                if action == "save_presentation":
                    operations.edit_presentation(db, event, int(request.form["revision"]), {
                        "description": request.form.get("description", ""),
                        "banner_url": request.form.get("banner_url", ""),
                        "featured": request.form.get("featured") == "yes",
                    }, request.form.get("name"), _actor(), datetime.utcnow())
                    preview = None
                elif action == "run_again":
                    edition = rerun.run_again(db, event, request.form.get("edition_name"), request.form.get("start"),
                                              _actor(), datetime.utcnow())
                    db.commit()
                    flash("New draft created with every date moved. Check the list, then publish.", "info")
                    return redirect(url_for("admin_event_studio_detail", event_id=edition.id, step="publish"))
                elif action in ("announce_now", "announce_open", "announce_cancel"):
                    if action == "announce_cancel":
                        announce.cancel(db, event, _actor(), datetime.utcnow())
                    else:
                        announce.require_group()
                        announce.queue(db, event, action.removeprefix("announce_"), _actor(), datetime.utcnow())
                    preview = None
                elif action == "real_results":
                    series.save_results(db, event, {key[5:]: value for key, value in request.form.items()
                                                    if key.startswith("real:")}, _actor(), datetime.utcnow())
                    preview = None
                elif action == "player_limit":
                    seats.change(db, event, int(request.form["revision"]), int(request.form["max_users"]),
                                 request.form.get("unlimited") == "yes", _actor(), request.form.get("reason", ""),
                                 datetime.utcnow(), confirmed=request.form.get("confirm") == "yes")
                    preview = None
                elif action in ("propose_revision", "apply_revision"):
                    operations.revise_publication(db, event, int(request.form["revision"]), _draft_form(),
                                                  _actor(), datetime.utcnow(), confirmed=request.form.get("confirm") == "yes",
                                                  reviewed=request.form.get("impact"),
                                                  apply=action == "apply_revision")
                    preview = None
                elif action == "upgrade_edition":
                    edition = studio.upgraded_edition(db, event, request.form.get("edition_name"),
                                                      request.form.get("edition_slug", ""), _actor())
                    db.commit()
                    flash("Upgraded draft created. Set new dates, generate fixtures and objectives, then validate.", "info")
                    return redirect(url_for("admin_event_studio_detail", event_id=edition.id))
                elif action == "edit_fixture_window":
                    operations.edit_fixture_window(
                        db, event, request.form["scope"], int(request.form["target_id"]),
                        int(request.form["fixture_version"]), request.form["opens_at"], request.form["deadline"],
                        _actor(), request.form.get("reason", ""), datetime.utcnow())
                    preview = None
                elif action in ("close_lobby", "retry_fixture", "void_fixture", "extend_fixture"):
                    competitions.administer(db, event_id, _actor(), "extend" if action == "extend_fixture" else action,
                                            int(request.form["target_id"]), request.form.get("reason", ""),
                                            datetime.utcnow(), deadline=request.form.get("deadline"))
                    preview = None
                elif action == "extend":
                    config = studio.revision(db, event, published=True)
                    if config is None:
                        raise ValueError("Publish the draft before extending an official fixture.")
                    deadline = utc_instant(request.form["deadline"], config.config["timezone"])
                    play.extend_deadline(db, event, int(request.form["game_id"]), deadline, _actor(),
                                         request.form.get("reason", ""), datetime.utcnow())
                    preview = None
                elif action == "resolve_failure":
                    play.resolve_technical_failure(db, event, int(request.form["game_id"]), _actor(),
                                                   request.form.get("reason", ""), datetime.utcnow())
                    preview = None
                elif action == "retry_match":
                    play.retry_game(db, event, int(request.form["game_id"]), _actor(),
                                    request.form.get("reason", ""), datetime.utcnow())
                    preview = None
                elif action in ("pause", "resume", "archive", "retry", "cancel", "extend_event"):
                    if action in ("cancel", "archive") and request.form.get("confirm") != "yes":
                        raise ValueError("Confirm this event operation.")
                    if action == "cancel" and request.form.get("impact") != studio.digest(operations.impact(db, event)):
                        raise ValueError("Review the current cancellation impact before confirming.")
                    if request.form.get("revision", type=int) != event.draft_number:
                        raise studio.Conflict("The event changed. Review the deadlines before extending again.")
                    play.operate(db, event, action, _actor(), request.form.get("reason", ""), datetime.utcnow(),
                                 extension_hours=request.form.get("extension_hours", type=int),
                                 expected_impact=request.form.get("impact") if action == "cancel" else None)
                    previous = studio.revision(db, event).config
                    event.draft_number += 1
                    studio._record(db, event, _actor(), action, previous)
                    preview = None
                else:
                    preview = _change(db, event, int(request.form["revision"]), action)
                if preview:
                    config, report = preview
                    db.rollback()
                    return _screen(db, event, config, report)
                db.commit()
                copied = getattr(g, "studio_copied", None)
                if copied is not None:
                    cards = sum(len(team["players"]) for team in copied)
                    flash(f"Copied {len(copied)} team{'' if len(copied) == 1 else 's'} and "
                          f"{cards} card{'' if cards == 1 else 's'} into Team details and Squads.", "info")
                else:
                    flash("Event Studio changes saved.", "info")
                if getattr(g, "studio_step_issue", None):
                    flash(g.studio_step_issue, "info")
                if request.form.get("show"):
                    return redirect(url_for("admin_event_studio_detail", event_id=event_id, _anchor="matches",
                                            show=request.form["show"], find=request.form.get("find") or None))
                step = getattr(g, "studio_next_step", None) or request.form.get("step") or None
                return redirect(url_for("admin_event_studio_detail", event_id=event_id, step=step))
            except studio.Conflict as exc:
                db.rollback()
                return _screen(db, event, error=str(exc)), 409
            except Unfinished as exc:
                db.rollback()
                return _screen(db, event, config=getattr(g, "studio_config", None), error=str(exc),
                               raw=exc.raw, problems=exc.problems), 400
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                db.rollback()
                message = str(exc) if isinstance(exc, ValueError) else "The submitted configuration has invalid or missing fields."
                return _screen(db, event, config=getattr(g, "studio_config", None), error=message), 400

    @app.route("/events/studio/<int:event_id>/deletion", methods=["GET", "POST"])
    @login_required
    def admin_event_studio_deletion(event_id):
        with get_session() as db:
            now = datetime.utcnow()
            event = (studio.lock(db, StudioEvent, event_id) if request.method == "POST" else
                     db.get(StudioEvent, event_id))
            if event is None:
                abort(404)
            error, status = None, 200
            if request.method == "POST":
                if request.content_length is not None and request.content_length > MAX_CONFIG:
                    abort(413)
                try:
                    action = request.form.get("action")
                    expected = request.form.get("revision", type=int)
                    if action == "restore":
                        deletion.restore(db, event, expected, _actor(), now)
                        message, anchor = "Event restored.", None
                    elif action in ("soft", "permanent"):
                        deletion.remove(db, event, action, _actor(), now, expected=expected,
                                        reviewed=request.form.get("impact"), confirmation=request.form.get("confirm"))
                        message = "Event moved to Recently Deleted." if action == "soft" else "Event permanently deleted."
                        anchor = "recently-deleted"
                    else:
                        raise ValueError("Choose a deletion or restore action.")
                    db.commit()
                    flash(message, "info")
                    return redirect(url_for("admin_event_studio", _anchor=anchor))
                except (ValueError, studio.Conflict) as exc:
                    db.rollback()
                    event = db.get(StudioEvent, event_id)
                    if event is None:
                        abort(404)
                    error, status = str(exc), 409 if isinstance(exc, studio.Conflict) else 400
            impact = deletion.review(db, event, now)
            return render_template("admin_event_studio.html", event=event, deletion_review=True, impact=impact,
                                   impact_key=studio.digest(impact), error=error,
                                   active_deletion=event.status in deletion.ACTIVE,
                                   removal=db.get(StudioRemovedEvent, event.id),
                                   status_labels=operations.STATUS_LABELS), status

    @app.get("/events/studio/<int:event_id>/preview")
    @login_required
    def admin_event_studio_preview(event_id):
        with get_session() as db:
            event = db.get(StudioEvent, event_id)
            if not event or event.status == deletion.DELETED:
                abort(404)
            name, draft = event.name, event.status == "draft"
            page = {"event_name": name, "back": url_for("admin_event_studio_detail", event_id=event_id,
                                                         step="publish" if draft else None)}
            problems = _checklist(db, event, studio.revision(db, event).config) if draft else []
            view = None
            if not problems:
                try:
                    view = player_preview.build(db, event, datetime.utcnow())
                except ValueError as exc:
                    problems = [{"title": "Event", "message": str(exc)}]
            note = ("The last saved draft, as a new player sees it right after it opens. Nothing is saved or sent."
                    if draft else "As a player who has not joined sees it now. Nothing is saved or sent.")
            return render_template("event_studio_preview.html", preview=view, problems=problems, note=note, **page)

    @app.get("/events/studio/<int:event_id>/export")
    @login_required
    def admin_event_studio_export(event_id):
        with get_session() as db:
            event = db.get(StudioEvent, event_id)
            if not event or event.status == deletion.DELETED:
                abort(404)
            raw = operations.public_config(db, event, studio.revision(db, event).config)
            export = {key: value for key, value in raw.items() if key in studio.defaults()}
            return export, 200, {"Content-Disposition": f'attachment; filename="{event.slug}.json"'}

    def api(handler, *, write=False):
        from services.event_studio_participation import AlreadyParticipating
        if request.content_length is not None and request.content_length > 8192:
            return {"ok": False, "message": "The event request is too large."}, 413
        auth, _, error = webapp_auth()
        if error:
            return error
        db, user, _ = auth
        with db:
            try:
                now = datetime.utcnow()
                payload = request.get_json(silent=True)
                if payload is None:
                    if request.is_json and request.content_length:
                        return {"ok": False, "message": "Enter valid event request JSON."}, 400
                    payload = {}
                if not isinstance(payload, dict):
                    return {"ok": False, "message": "Enter a valid request."}, 400
                result = handler(db, user, payload, now)
                if write:
                    db.commit()
                return {"ok": True, "server_time": utc_text(now), **result}
            except AlreadyParticipating as exc:
                db.rollback()
                return {"ok": False, "error": "already_participating", "message": str(exc),
                        "participation": exc.current}, 409
            except studio.ExecutionUnavailable as exc:
                db.commit()
                return {"ok": False, "error": "engine_unavailable", "message": str(exc)}, 503
            except studio.Conflict as exc:
                db.rollback()
                return {"ok": False, "error": "conflict", "message": str(exc)}, 409
            except (ValueError, KeyError, TypeError) as exc:
                if not isinstance(exc, ValueError):
                    from flask import current_app
                    current_app.logger.exception("Invalid Events Hub execution")
                db.rollback()
                return {"ok": False, "message": str(exc) if isinstance(exc, ValueError)
                        else "Invalid event request."}, 400

    def limit_action(db, user):
        delay = reserve_miniapp_action(db, user)
        db.commit()
        if delay:
            raise ValueError(f"Try again in {delay}s.")

    from services import competition_sources as universe_sources

    app.jinja_env.globals["competition_universe_enabled"] = universe_sources.enabled
    app.jinja_env.globals["competition_universe_feature"] = universe_sources.flag

    @app.post("/api/webapp/competition-universe")
    @csrf_exempt
    def webapp_competition_universe():
        def dispatch(db, user, body, now):
            from services import competition_analytics, competition_collection, competition_rankings, competition_universe

            if not universe_sources.enabled() or user.is_banned:
                raise ValueError("Competition Universe is unavailable.")
            action = body.get("action", "directory")
            index = body.get("page", 0)
            if action == "directory":
                return competition_universe.directory(db, user, now, source=body.get("source", "all"),
                    status=body.get("status", "all"), fmt=body.get("format"), page=index)
            if action == "rankings":
                return competition_rankings.page(db, user, scope=body.get("scope", "overall"),
                    fmt=body.get("format", "all"), season=body.get("season", 0), index=index)
            if action == "collection":
                return competition_collection.page(db, user, index, source=body.get("source"),
                    mode=body.get("mode"), fmt=body.get("format"), season=body.get("season"))
            if action in ("analytics", "csv"):
                key = body.get("instance")
                if type(key) is not int or key < 1:
                    raise ValueError("Choose a competition instance.")
                result = competition_analytics.build(db, user, body.get("source"), key, body)
                return {"csv": competition_analytics.export(result)} if action == "csv" else result
            raise ValueError("Choose a valid Competition Universe section.")
        return api(dispatch)

    @app.route("/competitions/operations", methods=["GET", "POST"])
    @login_required
    def admin_competition_operations():
        from models import AdminLog, ChallengeLeague, Tournament
        from models_universe import CompetitionCatalogue, CompetitionCatalogueLink
        from services import competition_collection, competition_operations, competition_rankings

        if not universe_sources.enabled():
            abort(404)
        with get_session() as db:
            now = datetime.utcnow()
            report = error = None
            if request.method == "POST":
                try:
                    action = request.form.get("action")
                    if action in ("dry_run", "refresh"):
                        report = {}
                        dry = action == "dry_run"
                        if universe_sources.flag("RANKINGS"):
                            report["Rankings"] = competition_rankings.rebuild(db, now, dry_run=dry, force=True)
                        if universe_sources.flag("COLLECTION"):
                            report["Collection"] = competition_collection.sync(db, now, dry_run=dry)
                        if not dry:
                            db.add(AdminLog(action="competition_projection", detail=f"Refreshed by {_actor()}"))
                    elif action in ("rotation_preview", "rotation_approve"):
                        template_id, weeks, count = (int(request.form.get(key, "")) for key in ("template_id", "weeks", "count"))
                        opening = request.form.get("first", "")
                        if action == "rotation_preview":
                            event, rev, plan = competition_operations.preview(db, template_id, opening, weeks, count, now)
                            report = {"Rotation preview": [{**row, "opens": utc_text(row["opens"]), "close": utc_text(row["close"])}
                                                            for row in plan],
                                      "approval": {"template_id": event.id, "revision": rev.number,
                                                   "first": opening, "weeks": weeks, "count": count}}
                        else:
                            template = studio.lock(db, StudioEvent, template_id)
                            if template is None or template.published_number != int(request.form.get("revision", "0")):
                                raise ValueError("The template changed. Preview the rotation again.")
                            count = competition_operations.queue(db, template_id, opening, weeks, count, _actor(),
                                                                  request.form.get("reason"), now)
                            report = {"Queued or already scheduled": count}
                    elif action == "rotation_retry":
                        reason = (request.form.get("reason") or "").strip()
                        if not 1 <= len(reason) <= 500:
                            raise ValueError("Enter a short retry reason.")
                        job = competition_operations.retry(db, int(request.form.get("job_id", "")), now)
                        db.add(AdminLog(action="competition_rotation_retry", target_type="competition_rotation",
                                        target_id=job.id, detail=f"{_actor()} · {reason}"))
                        report = {"Rotation retry queued": job.id}
                    elif action == "catalogue":
                        if not universe_sources.flag("COLLECTION"):
                            raise ValueError("Collection Book is disabled.")
                        source = request.form.get("source")
                        if not universe_sources.enabled(source) or source not in universe_sources.SCOPES:
                            raise ValueError("Choose an enabled competition source.")
                        family = int(request.form.get("family", ""))
                        model = StudioEvent if source == universe_sources.LIVE else ChallengeLeague
                        parent = studio.lock(db, model, family)
                        if parent is None or source == universe_sources.LIVE and not parent.published_number:
                            raise ValueError("Choose an existing catalogue family.")
                        label = request.form.get("label", "").strip()
                        category = request.form.get("category", "")
                        if not 1 <= len(label) <= 100 or category not in ("domestic", "international", "challenge"):
                            raise ValueError("Enter a label and choose a collection category.")
                        row = db.get(CompetitionCatalogue, (source, family))
                        if not row:
                            row = CompetitionCatalogue(source=source, family_id=family, version=1)
                            db.add(row)
                        else:
                            row.version += 1
                        row.label, row.category = label, category
                        row.retired_at = now if request.form.get("retired") else None
                        db.add(AdminLog(action="competition_catalogue", target_type="competition",
                                        target_id=family, detail=f"{_actor()} · {source} · {label}"))
                    elif action == "catalogue_link":
                        source = request.form.get("source")
                        if (not universe_sources.flag("COLLECTION") or source not in universe_sources.SCOPES
                                or not universe_sources.enabled(source)):
                            raise ValueError("Choose an enabled Collection Book source.")
                        edition, family = (int(request.form.get(key, "")) for key in ("edition", "family"))
                        model = StudioEvent if source == universe_sources.LIVE else Tournament
                        parent = studio.lock(db, model, edition)
                        slot = db.get(CompetitionCatalogue, (source, family))
                        if (slot is None or parent is None
                                or source == universe_sources.LIVE and not parent.published_number
                                or source == universe_sources.CHALLENGE and parent.kind not in (None, source)):
                            raise ValueError("Choose a valid edition and a catalogue slot from the same source.")
                        row = db.get(CompetitionCatalogueLink, (source, edition))
                        before = row.family_id if row else None
                        if row is None:
                            row = CompetitionCatalogueLink(source=source, edition_id=edition)
                            db.add(row)
                        row.family_id = family
                        db.add(AdminLog(action="competition_catalogue_link", target_type="competition",
                                        target_id=edition, detail=f"{_actor()} · {source} · family {before} → {family}"))
                        report = {"Edition assigned to family": family}
                    else:
                        raise ValueError("Choose a valid operations action.")
                    db.commit()
                except (ValueError, TypeError, IntegrityError) as exc:
                    db.rollback()
                    error = str(exc) if isinstance(exc, ValueError) else "Review the requested operation and retry."
            snapshot = competition_operations.monitor(db, now)
            return render_template("admin_competition_operations.html", monitor=snapshot, report=report, error=error), 400 if error else 200

    @app.post("/api/webapp/events-hub")
    @csrf_exempt
    def webapp_event_hub():
        from services.event_studio_manager import trophies
        return api(lambda db, user, body, now: {"events": play.list_events(db, user, now),
                                                "trophies": trophies(db, user)})

    @app.post("/api/webapp/events-hub/<int:event_id>")
    @csrf_exempt
    def webapp_event_detail(event_id):
        def read(db, user, body, now):
            event, config = play._published(db, event_id)
            if goals.tournament(config):
                page = body.get("news_page", 0)
                studio.rules.integer(page, "News page", 0, 100)
                return {"competition": competitions.dashboard(db, user, event_id, now, news_page=page)}
            return {"event": play.detail(db, user, event_id, now)}
        return api(read)

    @app.post("/api/webapp/events-hub/competitions/<int:event_id>")
    @csrf_exempt
    def webapp_event_competition(event_id):
        def dispatch(db, user, body, now):
            action = body.get("action")
            if action in ("create", "claim_stars", "claim_rewards", "buy_star_reward"):
                limit_action(db, user)
            if action == "create":
                competitions.create(db, user, event_id, body.get("mode"), body.get("team"), now, visibility=body.get("visibility"), consent=body.get("consent") is True, clock=datetime.utcnow)
            elif action in ("claim_stars", "claim_rewards"):
                receipt = competitions.claim(db, user, event_id, now, objective_id=body.get("objective_id"),
                                             reward_id=body.get("reward_id"), wallet=action == "claim_rewards", clock=datetime.utcnow)
                return receipt
            elif action == "buy_star_reward":
                return competitions.buy_star_reward(db, user, event_id, body.get("entry_id"), now,
                                                    clock=datetime.utcnow)
            elif action:
                raise ValueError("Unknown competition action.")
            return {"competition": competitions.dashboard(db, user, event_id, now)}
        return api(dispatch, write=True)

    @app.post("/api/webapp/events-hub/lobby")
    @csrf_exempt
    def webapp_event_lobby():
        def dispatch(db, user, body, now):
            invite, room_id = body.get("invite"), body.get("room_id")
            if room_id is not None and (type(room_id) is not int or room_id < 1):
                raise ValueError("Choose a valid lobby.")
            if body.get("action") == "list":
                return {"lobbies": competitions.public_lobbies(db, user, now)}
            if not body.get("action"):
                return {"lobby": competitions.lobby(db, user, room_id, invite=invite, now=now)}
            if body["action"] in ("start", "cancel") and body.get("confirmed") is not True:
                raise ValueError("Confirm the lobby action before continuing.")
            limit_action(db, user)
            if room_id is None:
                room_id = competitions._by_invite(db, invite)
            return {"lobby": competitions.change_lobby(db, user, room_id, body["action"], now,
                       team=body.get("team"), invite=invite, version=body.get("version"), consent=body.get("consent") is True, clock=datetime.utcnow)}
        return api(dispatch, write=True)

    @app.get("/events/studio/<int:event_id>/awards/<int:room_id>/<name>")
    @login_required
    def admin_event_award_art(event_id, room_id, name):
        from base64 import b64decode
        from flask import Response

        with get_session() as db:
            room = db.get(StudioCompetition, room_id)
            media = db.get(StudioAwardMedia, room_id) if room and room.event_id == event_id else None
            if not media or not media.images or name not in media.images:
                abort(404)
            return Response(b64decode(media.images[name]), mimetype="image/png")

    @app.post("/api/webapp/events-hub/honours/<int:event_id>")
    @csrf_exempt
    def webapp_event_honours(event_id):
        def read(db, user, body, now):
            event = competitions._event(db, event_id)
            member = competitions.membership(db, event, user.id)
            if not member or user.is_banned:
                raise ValueError("Your tournament entry is unavailable.")
            media = db.get(StudioAwardMedia, member.competition_id)
            if not media or not media.generated_at:
                raise ValueError("Award graphics are being prepared.")
            return {"images": media.images}
        return api(read)

    @app.post("/api/webapp/events-hub/statistics/<int:event_id>")
    @csrf_exempt
    def webapp_event_statistics(event_id):
        from services import event_studio_stats as stats

        def read(db, user, body, now):
            view = stats.scope(db, user, event_id)
            arguments = {key: body[key] for key in ("category", "team", "stage", "controller", "player", "search")
                         if key in body}
            return {"statistics": stats.stats_view(db, view, **arguments)}
        return api(read)

    @app.post("/api/webapp/events-hub/statistics/<int:event_id>/scorecard/<int:fixture_id>")
    @csrf_exempt
    def webapp_event_fixture_scorecard(event_id, fixture_id):
        from services import event_studio_stats as stats

        return api(lambda db, user, body, now: {"scorecard": stats.fixture_card(
            db, stats.scope(db, user, event_id), fixture_id)})

    @app.post("/api/webapp/events-hub/fixture/<int:fixture_id>")
    @csrf_exempt
    def webapp_event_fixture(fixture_id):
        return api(lambda db, user, body, now: {"setup": competitions.setup(
            db, user, fixture_id, now, action=body.get("action"), version=body.get("version"),
            value=body.get("value"), clock=datetime.utcnow)}, write=True)

    @app.post("/api/webapp/events-hub/fixture-arena/<int:fixture_id>")
    @csrf_exempt
    def webapp_event_fixture_arena(fixture_id):
        def dispatch(db, user, body, now):
            name = body.get("type")
            if name:
                from services.match_webapp_service import APPROACH_ACTION_TYPES, approach_pick_value
                version, value = body.get("version"), body.get("action")
                if name in ("retire_batsman", "live_batting_order", "impact"):
                    if not isinstance(value, dict):
                        raise ValueError("Choose a valid player selection.")
                elif name == "abandon":
                    if body.get("confirmed") is not True:
                        raise ValueError("Confirm forfeiting this fixture.")
                elif name not in ("switch", "resume", "pause", "continue"):
                    name = APPROACH_ACTION_TYPES.get(name)
                    if name not in competitions.picks.PICK_ACTION:
                        raise ValueError("Choose a valid match action.")
                    value = approach_pick_value(name, value)
                try:
                    competitions.action(db, user, fixture_id, version, name, value, now, source="app")
                except studio.Conflict:
                    db.rollback()
                    return {**competitions.arena(db, user, fixture_id, now), "stale": True}
                db.flush()
            return competitions.arena(db, user, fixture_id, now)
        return api(dispatch, write=True)

    @app.post("/api/webapp/events-hub/progression/<int:event_id>")
    @csrf_exempt
    def webapp_event_progression(event_id):
        return api(lambda db, user, body, now: play.progression(db, user, event_id))

    @app.post("/api/webapp/events-hub/scorecard/<int:game_id>")
    @csrf_exempt
    def webapp_event_scorecard(game_id):
        return api(lambda db, user, body, now: {"scorecard": play.scorecard(db, user, game_id)})

    @app.post("/api/webapp/events-hub/arena/<int:game_id>")
    @csrf_exempt
    def webapp_event_arena(game_id):
        def dispatch(db, user, data, now):
            action = data.get("type")
            if action:
                version = data.get("version")
                if type(version) is not int:
                    raise ValueError("Refresh this match before making your selection.")
                if action in ("pause", "resume", "switch"):
                    play.set_play_state(db, user, game_id, version, action, "app")
                elif action in ("retire_batsman", "live_batting_order"):
                    args = data.get("action")
                    if not isinstance(args, dict):
                        raise ValueError("Invalid batting selection.")
                    play.change_batting(db, user, game_id, version, action, args, source="app")
                elif action == "impact":
                    args = data.get("action")
                    if not isinstance(args, dict):
                        raise ValueError("Invalid Impact Player selection.")
                    play.use_impact(db, user, game_id, version, args.get("inRosterId"),
                                    args.get("outRosterId"), args.get("batPosition"), source="app")
                elif action == "abandon" and data.get("confirmed") is True:
                    play.abandon(db, user, game_id, version)
                else:
                    from services.match_webapp_service import APPROACH_ACTION_TYPES, approach_pick_value
                    kind = "continue" if action == "continue" else APPROACH_ACTION_TYPES.get(action)
                    if kind in (None, "concussion"):
                        raise ValueError("Invalid selection.")
                    value = 0 if kind == "continue" else approach_pick_value(kind, data.get("action"))
                    play.submit_pick(db, user, game_id, version, kind, value, source="app")
                db.flush()
            return play.arena(db, user, game_id, now)
        return api(dispatch, write=True)

    @app.post("/api/webapp/events-hub/action")
    @csrf_exempt
    def webapp_event_action():
        def dispatch(db, user, body, now):
            def number(key):
                value = body.get(key)
                if type(value) is not int or not 0 <= value <= 2**31 - 1:
                    raise ValueError(f"Invalid {key}.")
                return value

            action = body.get("action")
            if action == "join":
                play.join(db, user, number("event_id"), body.get("team"), body.get("mode"), now)
            elif action == "setup":
                return {"setup": play.setup_fixture(
                    db, user, number("event_id"), number("game_id"), number("previous_attempt"),
                    now, call=body.get("call"), decision=body.get("decision"),
                    xi=body.get("xi"), edit=body.get("edit") is True)}
            elif action == "start":
                game = play.start_fixture(db, user, number("game_id"), None, source="app",
                                          require_toss=True, require_confirmed=True)
                return {"game_id": game.id}
            elif action == "attempt":
                game = play.start_attempt(db, user, number("event_id"), number("previous_attempt"), source="app",
                                          require_toss=True, require_confirmed=True)
                return {"game_id": game.id}
            elif action == "abandon" and body.get("confirmed") is True:
                play.abandon(db, user, number("game_id"), number("version"))
            elif action == "claim":
                reward = number("reward_id") if body.get("reward_id") is not None else None
                play.claim(db, user, number("event_id"), reward, now)
            else:
                raise ValueError("Unknown event action or confirmation missing.")
            return {}
        return api(dispatch, write=True)
