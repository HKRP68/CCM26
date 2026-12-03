"""Prepare and create a batch of franchises for an auction in setup."""

import re
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import func

from models import AuctionSeason, User
from services import auction_service as A


@dataclass(frozen=True)
class Contact:
    token: str
    telegram_id: int
    first_name: str | None = None


@dataclass(frozen=True)
class Entry:
    name: str
    contacts: tuple[Contact, ...]


class SetupError(A.AuctionError):
    """The target cannot accept new auction teams."""


def require_setup(db, season):
    if A.franchise_draft_config(db, season) is not None:
        raise SetupError(f'“{season.name}” is a Franchise Draft. Use /dteam to add draft teams.')
    if season.status != A.STATUS_SETUP:
        raise SetupError(f'“{season.name}” is {season.status}. Choose an auction in setup to add teams.')


def _validate_field(db, season, entries):
    names = {team.name.strip().casefold() for team in A.franchises(db, season.id)}
    for entry in entries:
        if entry.name.casefold() in names:
            raise A.AuctionError(f'“{entry.name}” is already in this auction.')
        assigned = set()
        for contact in entry.contacts:
            if contact.telegram_id in assigned:
                raise A.AuctionError(f'“{entry.name}” lists {contact.token} more than once.')
            assigned.add(contact.telegram_id)


def prepare(db, season, raw, observed):
    """Resolve an exact handle or a Telegram ID for every contact in the paste."""
    parsed = []
    seen = set()
    handles = set()
    for number, row in enumerate(filter(str.strip, re.split(r'[|\n]', raw)), start=1):
        match = re.fullmatch(r'(.+)\s+[-–—]\s+(.+)', row.strip())
        if match is None:
            raise A.AuctionError(f'Team row {number} needs the format Team name - @owner, @co_owner.')
        name, contacts = (part.strip() for part in match.groups())
        if not 1 <= len(name) <= 120:
            raise A.AuctionError(f'Team row {number} needs a name of 1–120 characters.')
        if name.casefold() in seen:
            raise A.AuctionError(f'“{name}” appears twice in your list.')
        seen.add(name.casefold())
        tokens = re.split(r'[,\s]+', contacts)
        if len(tokens) > 31:
            raise A.AuctionError(f'“{name}” can have one owner and up to 30 co-owners.')
        for token in tokens:
            if re.fullmatch(r'@[a-zA-Z0-9_]{1,32}', token):
                handles.add(token[1:].lower())
            elif not re.fullmatch(r'[0-9]{1,17}', token) or not 1 <= int(token) <= 10**16:
                raise A.AuctionError(f'“{name}” needs a Telegram @username or positive user ID for each owner or co-owner.')
        parsed.append((name, tokens))
    if not parsed:
        raise A.AuctionError('Send at least one team with its owner.')

    known = defaultdict(set)
    missing = handles - observed.keys()
    if missing:
        for username, telegram_id, first_name in db.query(User.username, User.telegram_id, User.first_name).filter(
            func.lower(User.username).in_(missing), User.telegram_id.between(1, 10**16)
        ):
            known[username.lower()].add((telegram_id, first_name))
    known.update(observed)

    entries = []
    problems = []
    for name, tokens in parsed:
        contacts = []
        for token in tokens:
            if not token.startswith('@'):
                contacts.append(Contact(token, int(token)))
                continue
            matches = known[token[1:].lower()]
            if len(matches) == 1:
                contacts.append(Contact(token, *next(iter(matches))))
            else:
                reason = 'unknown' if not matches else 'ambiguous'
                problems.append(f'{name} · {token} ({reason})')
        entries.append(Entry(name, tuple(contacts)))
    if problems:
        raise A.AuctionError('Use the numeric Telegram ID for these handles. /id can identify a user from a reply.\n'
                             + '\n'.join(problems))

    _validate_field(db, season, entries)
    return entries


def add(db, season, actor, chat_id, entries):
    """Revalidate the preview and create its franchises in one transaction."""
    # A write lock also serializes concurrent confirmations on SQLite.
    query = db.query(AuctionSeason).filter_by(id=season.id)
    if chat_id < 0:
        query = query.filter_by(chat_id=chat_id)
    locked = query.update({AuctionSeason.updated_at: AuctionSeason.updated_at}, synchronize_session=False)
    if not locked:
        raise A.AuctionError('This auction is no longer available here. Open /auction to continue.')
    db.refresh(season)
    A.require_auction_manager(db, actor)
    require_setup(db, season)
    _validate_field(db, season, entries)
    for entry in entries:
        owner, *co_owners = entry.contacts
        franchise = A.create_franchise(db, season, entry.name, quiet=True,
                                       owner_tg_id=owner.telegram_id, owner_name=owner.first_name)
        A.set_co_owners(db, franchise, [person.telegram_id for person in co_owners])
    count = len(entries)
    summary = f'Added {count} {"franchise" if count == 1 else "franchises"}'
    A.log_event(db, season, 'franchises_added', f'🏛 {summary}.',
                detail={'franchises': [entry.name for entry in entries]}, by_tg_id=actor, by_admin=True)
    return {'message': f'{summary} to {season.name}.'}
