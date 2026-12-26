"""``/dco`` and ``/downer``: who may act for a team, from any chat.

People are named by @username, Telegram ID, a tapped name, or by replying to
their message. The draft is found without the group it is bound to, and both
bots may be in the room: whichever sees the command first answers it.
"""
from dataclasses import dataclass, field
from html import escape
import re

from services import auction_service as A, franchise_draft as D

ADD, REMOVE, CLEAR = 'add', 'remove', 'clear'
VERBS = {'add': ADD, '+': ADD, 'remove': REMOVE, 'rem': REMOVE, 'del': REMOVE, 'delete': REMOVE, 'kick': REMOVE, '-': REMOVE,
         'clear': CLEAR, 'none': CLEAR}
OPEN = (A.STATUS_SETUP, A.STATUS_LIVE, A.STATUS_PAUSED)
USAGE = ('Add: <code>/dco Team @user</code>\nRemove: <code>/dco remove @user</code>\n'
         'A Telegram ID works too, or reply to their message with <code>/dco Team</code>.')


@dataclass
class Seen:
    """People Telegram itself identified in the message."""
    replied: tuple = None                         # (id, name)
    tapped: list = field(default_factory=list)    # (id, name, the words that were tapped, how often they stand before that)
    handles: dict = field(default_factory=dict)   # username -> (id, name)


def _called(user):
    return f'@{user.username}' if getattr(user, 'username', None) else getattr(user, 'first_name', None) or str(user.id)


def seen(update):
    """What the message knows about people. Usernames alone have to be looked up."""
    message, found = getattr(update, 'effective_message', None), Seen()
    reply = getattr(message, 'reply_to_message', None)
    # In a topic every message "replies" to the one that opened the topic.
    author = None if reply is None or getattr(reply, 'forum_topic_created', None) else getattr(reply, 'from_user', None)
    people = [getattr(update, 'effective_user', None), author]
    if author is not None and not getattr(author, 'is_bot', False):
        found.replied = (int(author.id), _called(author))
    # Telegram counts UTF-16 units.
    units = (getattr(message, 'text', None) or '').encode('utf-16-le')
    for entity in getattr(message, 'entities', None) or ():
        user = getattr(entity, 'user', None)
        if user is not None and not getattr(user, 'is_bot', False):
            people.append(user)
            start, end = entity.offset * 2, (entity.offset + entity.length) * 2
            words = ' '.join(units[start:end].decode('utf-16-le').split())
            before = ' '.join(units[:start].decode('utf-16-le').split()[1:])       # without the command itself
            found.tapped.append((int(user.id), _called(user), words, before.count(words) if words else 0))
    for user in people:
        if getattr(user, 'username', None) and not getattr(user, 'is_bot', False):
            found.handles[user.username.casefold()] = (int(user.id), _called(user))
    return found


def _lookup(db, handle, known):
    from sqlalchemy import func
    from models import User
    if handle.casefold() in known.handles:
        return known.handles[handle.casefold()]
    rows = {int(tg) for tg, in db.query(User.telegram_id).filter(func.lower(User.username) == handle.lower(), User.telegram_id > 0)}
    if len(rows) == 1:
        return rows.pop(), '@' + handle
    if rows:
        raise A.AuctionError(f'More than one account has used @{handle}: {", ".join(map(str, sorted(rows)))}. Send the right ID instead.')
    raise A.AuctionError(f'I don’t know @{handle} yet. They can send /start to the main bot once, or you reply to one of their '
                         'messages with /dco Team, or use their Telegram ID.')


# ── Reading the command ──────────────────────────────────────────────

def _strip_verb(text):
    match = re.match(r'\s*(\+|-|[A-Za-z]+)(?=[\s@\d]|$)', text)
    verb = VERBS.get(match[1].casefold()) if match else None
    return (verb, text[match.end():]) if verb else (None, text)


def _verb(text, *, clear):
    """``add Team`` reads as an instruction, also when written after the team."""
    verb, rest = _strip_verb(text)
    if verb is None:
        words = text.split()
        if len(words) > 1 and VERBS.get(words[-1].casefold()):
            verb, rest = VERBS[words[-1].casefold()], ' '.join(words[:-1])
    if verb == CLEAR and not clear:
        raise A.AuctionError('Use clear without naming a person: /dco Team | clear')
    return verb, rest.strip()


def parse(db, raw, known):
    """``(verb, team words, [(id, name)], season number)``"""
    text, people = ' ' + (raw or '') + ' ', []
    number = re.search(r'\s#(\d{1,9})(?=\s)', text)
    if number:
        text = text[:number.start()] + ' ' + text[number.end():]
    if known.tapped:
        text = ' ' + ' '.join(text.split()) + ' '
    # The last one first, so that the earlier ones keep their place.
    for tg_id, name, words, earlier in reversed(known.tapped):
        places = [match.start() for match in re.finditer(re.escape(words), text)] if words else []
        if earlier < len(places):
            people.insert(0, (tg_id, name))
            text = text[:places[earlier]] + ' ' + text[places[earlier] + len(words):]
    left, bar, right = text.partition('|')
    # After a bar every number is a person. Before it, or without one, a short number can be a team.
    digits = re.compile(r'(?<![\w@])\d{5,16}(?!\w)')
    after = re.compile(r'(?<![\w@])\d{1,16}(?!\w)')
    names = []
    for part, ids in ((left, digits), (right, after)):
        for token in re.findall(r'@\w+|' + ids.pattern, part):
            person = _lookup(db, token[1:], known) if token[0] == '@' else (int(token), token)
            if not 0 < person[0] < 10**16:
                raise A.AuctionError('A Telegram ID is a positive number.')
            people.append(person)
        names.append(re.sub(r'\s+', ' ', re.sub(r'[,;|]', ' ', ids.sub(' ', re.sub(r'@\w+', ' ', part)))).strip())
    first, team = _verb(names[0], clear=not people)
    second, rest = _verb(names[1], clear=not people) if names[1] else (None, '')
    if rest:
        raise A.AuctionError(f'I can’t read “{rest}”. Use an @username or a Telegram ID.')
    verb = first or second or ADD
    if not people and verb != CLEAR and known.replied and (team or first):
        people = [known.replied]
    return verb, team, list(dict(people).items()), int(number[1]) if number else None


# ── Finding the draft and the team ───────────────────────────────────

def _match(teams, words):
    wanted = words.casefold()
    for test in (lambda t: str(t.id) == wanted, lambda t: t.name.casefold() == wanted, lambda t: (t.short_name or '').casefold() == wanted,
                 lambda t: t.name.casefold().startswith(wanted), lambda t: wanted in t.name.casefold()):
        found = [team for team in teams if test(team)]
        if found:
            return found
    return []


def _drafts(db):
    from models import AuctionSeason, FranchiseDraft
    return (db.query(AuctionSeason).join(FranchiseDraft, FranchiseDraft.season_id == AuctionSeason.id)
            .filter(AuctionSeason.status != A.STATUS_CANCELLED).order_by(AuctionSeason.id.desc()).all())


def find_season(db, chat_id, selected, number, words):
    """This group's draft, else the one that is open, else the one the team is in."""
    rows = _drafts(db)
    if number:
        season = next((s for s in rows if s.id == number), None)
        if season is None:
            raise A.AuctionError(f'There is no draft #{number}.')
        return season
    here = next((s for s in rows if chat_id < 0 and s.chat_id == chat_id), None)
    if here:
        return here
    going = [s for s in rows if s.status in OPEN] or rows[:1]
    if not going:
        raise A.AuctionError('There is no franchise draft yet. Create one with /dnew Season name.')
    if len(going) > 1 and words:
        going = [s for s in going if _match(A.franchises(db, s.id), words)] or going
    if len(going) > 1:
        chosen = next((s for s in going if s.id == selected), None)
        if chosen:
            return chosen
        raise A.AuctionError('Several drafts are open. Add the number of yours, for example #' + str(going[0].id) + ':\n'
                             + '\n'.join(f'#{s.id} {s.name}' for s in going[:8]))
    return going[0]


def find_team(db, season, words):
    teams = A.franchises(db, season.id)
    found = _match(teams, words)
    if len(found) == 1:
        return found[0]
    if found:
        raise A.AuctionError(f'“{words}” fits {", ".join(t.name for t in found[:6])}. Write more of the name.')
    raise A.AuctionError(f'No team called “{words}” in {season.name}. Teams: ' + ', '.join(t.name for t in teams[:20]))


# ── The commands ─────────────────────────────────────────────────────

def _tag(db, tg_id, name=None):
    return A.person_tag(db, tg_id, name or str(tg_id))


def _roster(db, team):
    owner = _tag(db, team.owner_tg_id, team.owner_name) if team.owner_tg_id else 'nobody'
    others = ', '.join(f'{_tag(db, uid)} <code>{uid}</code>' for uid in A.co_owner_ids(team))
    return f'👤 Owner: {owner}\n👥 Co-owners: {others or "none"}'


def _list(db, season):
    lines = [f'👥 <b>Owners and co-owners</b>\n{escape(season.name)}']
    for team in A.franchises(db, season.id):
        lines.append(f'<b>{escape(team.name)}</b>\n{_roster(db, team)}')
    return '\n\n'.join(lines + [USAGE])


def run(db, actor, chat_id, selected, command, raw, known=None):
    """Returns ``(season, html)``. The caller owns the transaction."""
    D.require_draft_admin(db, actor)
    verb, words, people, number = parse(db, raw, known or Seen())
    season = find_season(db, chat_id, selected, number, words)
    # The draft's revision first, then the teams: whoever changes a team after
    # this makes the claim fail instead of being overwritten. The claim compares
    # with this very row, so it is handed on (the session alone would drop it).
    draft = D._draft(db, season)
    db.refresh(draft)
    for team in A.franchises(db, season.id):
        db.refresh(team)
    if command == 'downer':
        return season, _owner(db, season, draft, actor, words, people)
    if not words and not people:
        if verb != ADD:
            raise A.AuctionError('Name the team, for example: /dco Team | clear' if verb == CLEAR else 'Say who to remove: /dco remove @user')
        return season, _list(db, season)
    if words:
        teams = [find_team(db, season, words)]
    elif verb == REMOVE:
        ids = {uid for uid, _name in people}
        teams = [t for t in A.franchises(db, season.id) if ids & set(D.owner_ids(t))]
        if not teams:
            raise A.AuctionError('They are not in any team of this draft.')
    else:
        raise A.AuctionError('Name the team too: /dco Team @user')
    if not people and verb != CLEAR:
        return season, f'🏷 <b>{escape(teams[0].name)}</b>\n{_roster(db, teams[0])}\n\n{USAGE}'
    return season, '\n\n'.join(_change(db, season, draft, team, verb, people, actor) for team in teams)


def _change(db, season, draft, team, verb, people, actor):
    before, notes = A.co_owner_ids(team), []
    if verb == CLEAR:
        after, moved = [], [(uid, None) for uid in before]
    elif verb == REMOVE:
        if team.owner_tg_id in dict(people):
            raise A.AuctionError(f'{dict(people)[team.owner_tg_id]} is the owner of {team.name}. Give the team a new owner: /downer {team.name} @user')
        moved = [person for person in people if person[0] in before]
        after = [uid for uid in before if uid not in dict(moved)]
        if len(moved) < len(people) and not moved:
            raise A.AuctionError(f'{", ".join(name for _uid, name in people)} is not a co-owner of {team.name}.')
    else:
        if team.owner_tg_id in dict(people):
            raise A.AuctionError(f'{dict(people)[team.owner_tg_id]} already owns {team.name}.')
        moved = [person for person in people if person[0] not in before]
        after = before + [uid for uid, _name in moved]
        for uid, name in moved:
            other = next((t for t in A.franchises(db, season.id) if t.id != team.id and uid in D.owner_ids(t)), None)
            if other:
                notes.append(f'⚠️ {_tag(db, uid, name)} is also in {escape(other.name)}. To take them out: <code>/dco {escape(other.name)} | remove {uid}</code>')
    if moved:
        who = ', '.join(_tag(db, uid, name) for uid, name in moved)
        said = f'➕ {who} can now pick and trade for this team.' if verb == ADD else f'➖ {who} can no longer act for this team.'
        D.update_team_roles(db, season, team, co_owners=after, by_tg_id=actor, said=said, draft=draft)
        head = f'✅ <b>{escape(team.name)}</b>\n{said}'
    else:
        head = f'🏷 <b>{escape(team.name)}</b>\nNothing to change.'
    return '\n'.join([head, _roster(db, team), *notes, *_published(season)])


def _owner(db, season, draft, actor, words, people):
    if not words or len(people) != 1:
        raise A.AuctionError('Name one team and one person: /downer Team @user')
    team, (uid, name) = find_team(db, season, words), people[0]
    old = team.owner_tg_id
    if uid == old:
        raise A.AuctionError(f'{name} already owns {team.name}.')
    D.update_team_roles(db, season, team, owner_tg_id=uid, co_owners=[i for i in A.co_owner_ids(team) if i != uid], by_tg_id=actor,
                        said=f'👤 {_tag(db, uid, name)} is the new owner.', draft=draft)
    keep = f'\nThe previous owner is out. To keep them as co-owner: <code>/dco {escape(team.name)} | {old}</code>' if old else ''
    return '\n'.join([f'✅ <b>{escape(team.name)}</b>', _roster(db, team) + keep, *_published(season)])


def _published(season):
    return ['ℹ️ These squads are already published, so the tournament keeps its own owners.'] if season.published_at else []


def tournament_draft_here(db, chat_id, raw):
    """The main bot's own unfinished draft of this group, which then owns ``/dco``.

    Both bots ask this, so they never change two different drafts. A group with
    an open franchise draft, or a ``#number``, always means the franchise draft.
    """
    from services import draft_service as ds
    draft = ds.draft_for_chat(db, chat_id)
    if draft is None or draft.status in (ds.STATUS_COMPLETED, ds.STATUS_CANCELLED) or re.search(r'(^|\s)#\d', raw or ''):
        return None
    return None if any(s.chat_id == chat_id and s.status in OPEN for s in _drafts(db)) else draft


def first_to_answer(db, chat, message):
    """With both bots in one group, only one of them acts on a command.

    Message numbers are shared in supergroups only. In a basic group each bot
    answers; the second one then finds nothing left to change.
    """
    if getattr(chat, 'type', None) != 'supergroup' or getattr(message, 'message_id', None) is None:
        return True
    season = next(iter(_drafts(db)), None)
    if season is None:
        return True
    from services.franchise_draft_launch import _mark
    return _mark(db, season.id, f'cmd:{chat.id}:{message.message_id}')
