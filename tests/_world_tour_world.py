"""A small database for the World Tour tests: captains with an XI, and a pack shop."""
import shutil

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
import models_world_tour  # noqa: F401
from models import Pack, Player, User, UserRoster
from services.world_tour import store as S

ROLES = ["Batsman"] * 5 + ["Wicket Keeper"] + ["All-rounder"] * 2 + ["Bowler"] * 4
STYLES = ["Fast", "Off Spinner", "Medium Fast", "Leg Spinner"]


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    path = tmp_path_factory.mktemp("tour") / "template.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine).begin() as db:
        for i, role in enumerate(ROLES, 1):
            bat = 40 if role == "Bowler" else 90
            db.add(Player(id=i, name=f"Player {i}", category=role, rating=90, country="India",
                          version="Base", bat_hand="Right", bowl_hand="Right",
                          bowl_style=STYLES[i % 4], bat_rating=bat,
                          bowl_rating=90 if role in ("Bowler", "All-rounder") else 30,
                          is_active=True))
        for uid in (1, 2, 3):
            db.add(User(id=uid, telegram_id=uid * 100, username=f"user{uid}",
                        team_name=f"Team {uid}", total_coins=0, total_gems=0))
        db.flush()
        for uid in (1, 2):
            for i in range(1, 13):
                db.add(UserRoster(user_id=uid, player_id=i, order_position=i))
        for n, name in enumerate(("Bronze Pack", "Silver Pack", "Star Pack"), 1):
            db.add(Pack(slot_number=n, name=name, is_active=True))
    engine.dispose()
    return path


@pytest.fixture()
def world(template, tmp_path, monkeypatch):
    path = tmp_path / "tour.db"
    shutil.copy(template, path)
    engine = create_engine(f"sqlite:///{path}", connect_args={"timeout": 20})
    sessions = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(S, "get_session", sessions)
    yield sessions
    engine.dispose()
