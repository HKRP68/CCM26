"""HitFest 2.0 admin dashboard (Topic 38).

Registered onto the main admin Flask app by :func:`register_hitfest_admin`
(called from ``admin.py`` alongside the Community Arena section). Kept in its own
module so ``admin.py`` doesn't grow another feature inline.

The dashboard has three areas — **Configuration** (reads/writes the ``hitfest.*``
config block through ``community_config_service``), **Monitoring** (live battles,
pending display updates, queued/recent admin actions), and **Admin actions**.
Every sensitive action is ``login_required``, authorised, audited via the shared
``log_admin`` helper, and — critically — **only enqueues** a ``HitFestAdminAction``
row. The website never calls Telegram and never releases an active match lock
itself: the bot sweeper is the exclusive executor of the Telegram side, so the
web process can never compete with the bot's render loop. The mandatory 92+ OVR
requirement is shown read-only and is not editable. Config edits never touch an
ongoing battle's committed ruleset (live battles run from their frozen snapshot).
"""

from __future__ import annotations

import json
import logging
import time

from flask import render_template, request, redirect, url_for, flash

logger = logging.getLogger(__name__)

_CONFIG_FIELDS = (
    ("registration_seconds", int), ("max_participants", int),
    ("shot_seconds", int), ("message_mode", str),
    ("afk_misses", int), ("afk_seconds", int), ("pin_retain_seconds", int),
    ("week_tz", str),
)
_CONFIG_FLAGS = ("graphic_card", "post_poll", "event_gifs", "podium_image", "power_cards_enabled")
_ACTIONS = ("rebuild", "close_poll", "recover", "cancel", "reconcile_lock")


def register_hitfest_admin(app, *, login_required, get_session, webapp_auth=None,
                           csrf_exempt=None, log_admin=None, admin_telegram_id=None):
    """Attach the HitFest admin routes to ``app``."""
    from services import community_config_service as C
    from services import hitfest_service as S
    from services import hitfest_admin as ADM

    def _exempt(view):
        return csrf_exempt(view) if csrf_exempt else view

    def _admin_tg_id():
        if admin_telegram_id:
            try:
                return admin_telegram_id()
            except Exception:
                return None
        return None

    def _audit(action, **kw):
        if not log_admin:
            return
        session = get_session()
        try:
            log_admin(session, action, target_type="hitfest", **kw)
            session.commit()
        except Exception:
            logger.exception("hitfest admin audit failed")
        finally:
            session.close()

    def _live_battles():
        from models_hitfest import HitFestBattle
        session = get_session()
        try:
            rows = (session.query(HitFestBattle)
                    .filter(HitFestBattle.active_slot.isnot(None))
                    .order_by(HitFestBattle.id.desc()).all())
            out = []
            for r in rows:
                st = json.loads(r.state_json or "{}")
                out.append(dict(
                    id=r.id, chat_id=r.chat_id, status=r.status, revision=r.revision,
                    deadline=r.deadline, rendered=r.rendered_revision,
                    pending_render=(r.rendered_revision != r.revision),
                    players=len(st.get("players") or []),
                    owner=st.get("owner"), mode=st.get("mode"),
                    format=st.get("format"), ranked=bool(st.get("ranked")),
                    condition=st.get("condition"),
                    poll=bool((st.get("prediction_poll") or {}).get("poll_id")),
                    pin=bool((st.get("pin") or {}).get("pinned"))))
            return out
        finally:
            session.close()

    def _recent_completed(limit=10):
        from models_hitfest import HitFestBattle
        session = get_session()
        try:
            rows = (session.query(HitFestBattle)
                    .filter(HitFestBattle.status.in_(("completed", "cancelled", "expired")))
                    .order_by(HitFestBattle.id.desc()).limit(limit).all())
            return [dict(id=r.id, chat_id=r.chat_id, status=r.status) for r in rows]
        finally:
            session.close()

    # ── Dashboard (Configuration + Monitoring) ───────────────────────────
    @app.route("/hitfest-admin")
    @login_required
    def admin_hitfest():
        cfg = C.get_config(fresh=True).get("hitfest", {})
        return render_template(
            "admin_hitfest.html",
            cfg=cfg, config_fields=[f for f, _ in _CONFIG_FIELDS],
            config_flags=_CONFIG_FLAGS, actions=_ACTIONS,
            live=_live_battles(), recent=_recent_completed(),
            pending=ADM.pending(), action_log=ADM.recent(limit=25))

    # ── Configuration save ───────────────────────────────────────────────
    @app.route("/hitfest-admin/config", methods=["POST"])
    @login_required
    def admin_hitfest_config():
        updates = {}
        for field, cast in _CONFIG_FIELDS:
            raw = request.form.get(field)
            if raw is None or raw == "":
                continue
            try:
                updates[field] = cast(raw)
                if field == "shot_seconds" and not 10 <= updates[field] <= 60:
                    raise ValueError("shot_seconds must be 10–60")
                if field == "message_mode" and updates[field] not in ("live", "compact", "minimal"):
                    raise ValueError("message_mode must be live, compact or minimal")
            except (TypeError, ValueError):
                flash(f"Invalid value for {field}.", "error")
                return redirect(url_for("admin_hitfest"))
        for flag in _CONFIG_FLAGS:
            updates[flag] = bool(request.form.get(flag))
        session = get_session()
        try:
            C.save(session, settings_updates={"hitfest": updates},
                   updated_by=_admin_tg_id())
            C.invalidate()
            flash("HitFest settings saved. Live battles keep their frozen ruleset.",
                  "success")
        except Exception:
            logger.exception("hitfest config save failed")
            flash("Could not save HitFest settings.", "error")
        finally:
            session.close()
        _audit("hitfest_config_save", detail=json.dumps(updates)[:400])
        return redirect(url_for("admin_hitfest"))

    # ── Admin action (ENQUEUE only — the bot executes) ───────────────────
    @app.route("/hitfest-admin/action", methods=["POST"])
    @login_required
    def admin_hitfest_action():
        action = (request.form.get("action") or "").strip()
        try:
            battle_id = int(request.form.get("battle_id"))
        except (TypeError, ValueError):
            flash("A valid battle id is required.", "error")
            return redirect(url_for("admin_hitfest"))
        if action not in _ACTIONS:
            flash("Unknown action.", "error")
            return redirect(url_for("admin_hitfest"))
        b = S.load(battle_id=battle_id)
        if not b:
            flash(f"Battle #{battle_id} not found.", "error")
            return redirect(url_for("admin_hitfest"))
        params = {}
        poll_msg = request.form.get("poll_msg")
        if poll_msg:
            try:
                params["poll_msg"] = int(poll_msg)
            except (TypeError, ValueError):
                pass
        aid = ADM.enqueue(b["chat"], battle_id, action, params=params,
                          revision=b["revision"], requested_by=_admin_tg_id() or 0)
        if aid:
            flash(f"Queued {action} for battle #{battle_id} (the bot will execute it).",
                  "success")
            _audit("hitfest_action_enqueue", target_id=battle_id,
                   detail=f"{action} rev={b['revision']} id={aid}")
        else:
            flash("Could not queue that action.", "error")
        return redirect(url_for("admin_hitfest"))

    # ── Read-only committed delivery evidence ────────────────────────────
    @app.route("/hitfest-admin/evidence/<int:battle_id>")
    @login_required
    def admin_hitfest_evidence(battle_id):
        from services import hitfest_highlights as HL
        b = S.load(battle_id=battle_id)
        if not b:
            flash(f"Battle #{battle_id} not found.", "error")
            return redirect(url_for("admin_hitfest"))
        rows = HL.replay_balls(b["state"])
        return render_template("admin_hitfest.html",
                               cfg=C.get_config(fresh=True).get("hitfest", {}),
                               config_fields=[f for f, _ in _CONFIG_FIELDS],
                               config_flags=_CONFIG_FLAGS, actions=_ACTIONS,
                               live=_live_battles(), recent=_recent_completed(),
                               pending=ADM.pending(), action_log=ADM.recent(limit=25),
                               evidence=dict(battle_id=battle_id, rows=rows,
                                             lines=[HL.ball_line(r) for r in rows]))

    logger.info("HitFest admin routes registered")
