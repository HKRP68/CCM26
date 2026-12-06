"""Admin-only persistence helpers for tournament dynamics switches.

The caller owns authentication, CSRF, the transaction and cache invalidation.
Numeric settings_json is deliberately preserved.
"""
from services import tournament_dynamics_config as config_service

FLAGS = ("enabled", "match_power_enabled", "reputation_enabled",
         "fans_enabled", "decision_review_enabled", "letsplay_rep_fans_enabled")


def _switch(form, name):
    value = form.get(name)
    if value not in ("0", "1"):
        raise ValueError(f"Invalid or missing switch: {name}")
    return value == "1"


def save_switches(db, tournament, action, form):
    from models import Tournament, TournamentMatch, TournamentDynamicsConfig

    if action == "save_dynamics_global":
        values = {name: _switch(form, name) for name in FLAGS}
        # Serialize first-time singleton creation and concurrent global edits
        # on production PostgreSQL.
        if db.get_bind().dialect.name == "postgresql":
            from sqlalchemy import text
            db.execute(text("LOCK TABLE tournament_dynamics_config IN SHARE ROW EXCLUSIVE MODE"))
        current = config_service.get_config(db)
        if any(values[key] != current[key] for key in FLAGS):
            live = (db.query(TournamentMatch.id)
                    .join(Tournament, Tournament.id == TournamentMatch.tournament_id)
                    .filter(Tournament.dynamics_enabled.is_(True),
                            TournamentMatch.status == "live").first())
            if live:
                raise ValueError("Finish live matches in opted-in tournaments before changing global settings.")
        row = (db.query(TournamentDynamicsConfig)
               .order_by(TournamentDynamicsConfig.id).first())
        if row is None:
            row = TournamentDynamicsConfig()
            db.add(row)
        for key, value in values.items():
            setattr(row, key, value)
    elif action == "save_dynamics_tournament":
        enabled = _switch(form, "dynamics_enabled")
        if enabled != tournament.dynamics_enabled and db.query(TournamentMatch.id).filter_by(
                tournament_id=tournament.id, status="live").first():
            raise ValueError("Finish this tournament's live matches before changing team management.")
        tournament.dynamics_enabled = enabled
    else:
        raise ValueError("Unknown dynamics settings action.")
