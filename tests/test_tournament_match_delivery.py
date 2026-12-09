from services.tournament_match_delivery import KINDS, MAX_ATTEMPTS

def test_independent_core_delivery_kinds():
    assert len(set(KINDS)) == len(KINDS)
    assert {"result", "summary", "txt", "html", "archive_txt", "archive_html"} <= set(KINDS)
    assert MAX_ATTEMPTS > 1


def test_outbox_commit_claim_and_independent_retry(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from models import Base, Match, User, TournamentMatchDelivery as Job
    from services import tournament_match_delivery as delivery
    from services import tg_storage_service
    engine = create_engine(f"sqlite:///{tmp_path / 'outbox.sqlite'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(delivery, "get_session", sessions)
    monkeypatch.setattr(tg_storage_service, "is_configured", lambda: False)
    try:
        with sessions() as session:
            user1, user2 = User(telegram_id=101), User(telegram_id=102)
            session.add_all([user1, user2])
            session.flush()
            match = Match(user1_id=user1.id, user2_id=user2.id, status="completed", chat_id=-100)
            session.add(match)
            session.flush()
            mid = match.id
            delivery.enqueue(session, mid, -100)
            delivery.enqueue(session, mid, -100)
            session.commit()
        job = delivery._claim(("summary",))
        assert job[0:2] == (mid, "summary")
        assert delivery._claim(("summary",)) is None
        delivery._finish(job, error="network")
        html = delivery._claim(("html",))
        assert html[0:2] == (mid, "html")
        delivery._finish(html, message_id=42)
        with sessions() as session:
            assert session.get(Job, (mid, "summary")).status == "pending"
            assert session.get(Job, (mid, "html")).sent_message_id == 42
    finally:
        engine.dispose()
