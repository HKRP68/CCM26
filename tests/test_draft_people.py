"""/dco and /downer: by @username, ID or reply, from any chat, through either bot."""
from types import SimpleNamespace

import pytest
from test_franchise_draft_handlers import (  # noqa: F401
    room, run, update, context, live, ADMIN, OWNER, COOWNER, OTHER, CHAT)
from services import franchise_draft_people as P

ELSEWHERE, RAHUL, MEERA = -100777001, 884601, 884602


@pytest.fixture
def people(room, monkeypatch):  # noqa: F811
    from models import User
    room.db.add_all([User(telegram_id=RAHUL, username='Rahul_K', first_name='Rahul'), User(telegram_id=MEERA, username='meera', first_name='Meera')])
    room.db.commit()
    room.number = 100

    def say(text, *, chat=ELSEWHERE, actor=ADMIN, kind='supergroup', reply=None, handler=None, number=None):
        event = update(actor, text, chat=chat)
        event.effective_chat = SimpleNamespace(id=chat, type=kind)
        room.number += 1
        event.effective_message.message_id = number or room.number
        event.effective_message.reply_to_message = reply and SimpleNamespace(from_user=reply, document=None)
        ctx = context()
        ctx.args = text.split()[1:]
        run((handler or room.H.command_handler)(event, ctx))
        room.db.expire_all()
        return event.effective_message.replies[-1][0] if event.effective_message.replies else None
    room.say, room.co = say, lambda team=None: room.A.co_owner_ids(team or room.one)
    return room


def user(tg_id, username=None, name='Zoya', bot=False):
    return SimpleNamespace(id=tg_id, username=username, first_name=name, is_bot=bot)


def test_add_and_remove_from_a_group_the_draft_is_not_bound_to(people):
    start = people.co()
    assert 'can now pick and trade' in people.say('/dco Team One @rahul_k')
    assert people.co() == [*start, RAHUL]                           # added, nobody replaced
    people.say(f'/dco team one | {MEERA}, 884603')
    assert people.co() == [*start, RAHUL, MEERA, 884603]
    assert 'no longer act' in people.say('/dco remove @Rahul_K')
    people.say(f'/dco remove Team One {MEERA}')
    people.say('/dco Team One | remove 884603')
    assert people.co() == start
    assert 'not in any team' in people.say('/dco remove @rahul_k')
    people.say('/dco Team One | clear')
    assert people.co() == []


@pytest.mark.parametrize('chat, kind', [(CHAT, 'supergroup'), (ELSEWHERE, 'group'), (ADMIN, 'private')])
def test_it_works_in_every_kind_of_chat_and_while_the_draft_is_live(people, chat, kind):
    live(people)
    people.db.commit()
    people.say('/dco Team Two @meera', chat=chat, kind=kind)
    assert MEERA in people.co(people.two) and people.season.status == 'live'


def test_a_reply_names_the_person(people):
    people.say('/dco Team One', reply=user(884610))
    assert 884610 in people.co()
    people.say('/dco remove', reply=user(884610))
    assert 884610 not in people.co()
    before = people.co()
    assert 'Owner' in people.say('/dco Team One', reply=user(884611, bot=True)) and people.co() == before
    assert people.say('/dco Team One @zoya', reply=user(884612, 'Zoya')) and 884612 in people.co()       # seen, not in the database


def test_what_it_says_when_it_cannot(people):
    for text, words in [('/dco Team One @nobody_here', 'don’t know @nobody_here'), ('/dco Team @meera', 'fits Team One, Team Two'),
                        ('/dco Mumbai @meera', 'No team called'), ('/dco @meera', 'Name the team'),
                        (f'/dco Team One {OWNER}', 'already owns'), (f'/dco remove {OWNER}', 'new owner'), ('/dco remove', 'Say who'),
                        ('/dco Team One | rahul', 'can’t read')]:
        assert words in people.say(text), text
    assert 'Only Draft Admins' in people.say('/dco Team One @meera', actor=OWNER) and MEERA not in people.co()
    listing = people.say('/dco')
    assert 'Team One' in listing and 'Team Two' in listing and str(OWNER) in listing


def test_a_person_in_two_teams_is_pointed_out(people):
    people.say('/dco Team One @meera')
    assert 'is also in Team One' in people.say('/dco Team Two @meera')


def test_new_owner_by_username(people):
    people.say('/dco Team One @meera')
    said = people.say('/downer Team One @meera')
    assert people.one.owner_tg_id == MEERA and MEERA not in people.co() and f'| {OWNER}' in said


def test_several_drafts_ask_which_one(people):
    second = people.A.create_season(people.db, 'Second draft')
    people.D.enable(people.db, second)
    people.A.create_franchise(people.db, second, 'Delhi', owner_tg_id=884700)
    people.db.commit()
    assert 'can now pick' in people.say('/dco Delhi @meera')        # only one of them has that team
    assert 'Several drafts are open' in people.say('/dco', actor=ADMIN)
    assert 'Second draft' in people.say(f'/dco #{second.id}')
    assert 'Team One' in people.say('/dco', chat=CHAT)              # the group's own draft comes first


def test_the_main_bot_answers_too_but_only_one_bot_acts(people, monkeypatch):
    from handlers import draft as main
    monkeypatch.setattr(main, 'get_session', people.sessions)
    assert 'can now pick' in people.say('/dco Team One @meera', handler=main.dco_handler)
    assert people.say('/dco Team Two @rahul_k', number=900) and people.say('/dco Team Two @rahul_k', number=900, handler=main.dco_handler) is None
    assert people.co(people.two).count(RAHUL) == 1
    assert 'Only Draft Admins' in people.say('/dco Team One @rahul_k', actor=OWNER, handler=main.dco_handler)
