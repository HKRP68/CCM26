"""Remembers what was read from the database until it changes.

The database is a long way from the app, about a tenth of a second for each
question, and one screen can ask a hundred. Stats HQ only ever reads, so an
answer can be kept as long as its tables haven't been written to. PostgreSQL
counts every table's writes; one small query every few seconds fetches those
counts, and an answer is used again only while the counts of all its tables
are the ones it was read under.

``install`` gives the app's sessions a connection that reads through this
memory. The rest of the code, and the main bot's handlers, notice nothing.
What this process writes itself counts at once (``wrote``), so an owner who saves
something sees it saved.

A statement that is not a plain ``SELECT`` gets a real connection and its own
transaction, and everything after it in that session uses the same one, so a
handler still sees its own unsaved tidying.
"""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
import logging
import re
import sys
import threading
import time
import weakref
import zlib

logger = logging.getLogger(__name__)

CHECK_SECONDS = 4       # how often the write counts are looked up while in use
IDLE_SECONDS = 90       # without a reader for this long, the lookups stop
MAX_AGE = 6 * 3600      # nothing is kept longer, whatever the counts say
# Written to all the time for reasons that rarely show in an answer.
SOFT = {"users": 120}
# Live scores: PostgreSQL may report a write a few seconds late.
LIVE = {"match_state": 4}
MAX_BYTES, MAX_ENTRY = 32 << 20, 16 << 20
MAX_PICTURE = 256 << 10  # pictures have their own cache
HOT_SECONDS, HOT_ENTRIES = 600, 300
# Columns of a hundred kilobytes and more. An answer holds a marker in their
# place, and the text is fetched once for each version of its row. One finished
# match then costs one scorecard, not every scorecard of the tournament again.
BIG = {"tournament_matches.scorecard_json": "id", "league_record_configs.archive_json": "season_id",
       "stats_seasons.player_match_stats_json": "id"}
# They are held compressed, at about a fifteenth of their size: enough for some
# thousand matches, which would otherwise be fetched again and again.
MAX_TEXT = 28 << 20
TEXTS_AT_ONCE = 25

_VOLATILE = re.compile(r"\b((?:insert|update|delete)\b|now\(|current_timestamp|random\(|nextval|current_date|for share|set_config|version\(|pg_\w+|advisory\w*)", re.I)
_SEEN = ContextVar("stats_tables_read", default=None)
COUNTS = ("SELECT relname, n_tup_ins + n_tup_upd + n_tup_del, extract(epoch from pg_postmaster_start_time()) "
          "FROM pg_stat_user_tables")


@contextmanager
def watching():
    """Collect the tables read inside the block: ``with watching() as tables``."""
    tables, outer = set(), _SEEN.get()
    token = _SEEN.set(tables)
    try:
        yield tables
    finally:
        _SEEN.reset(token)
        if outer is not None:
            outer.update(tables)


@lru_cache(maxsize=4096)
def _plain(statement):
    head = statement.lstrip()[:6].upper()
    return head.startswith(("SELECT", "WITH")) and not _VOLATILE.search(statement)


_BIG = re.compile(r"\b(" + "|".join(map(re.escape, BIG)) + r") AS (\w+)")
_WHOLE = re.compile(r"\b(?:distinct|union|intersect|except|group by|\(\s*select)\b", re.I)


@lru_cache(maxsize=4096)
def _marked(statement):
    """``(statement asking for markers, {column label: big column})``."""
    if _WHOLE.search(statement):
        return statement, {}
    head, where, rest = statement.partition(" \nFROM ")
    found = {label: column for column, label in _BIG.findall(head)}
    if not where or not found:
        return statement, {}

    def marker(match):
        column, label = match.groups()
        table = column.split(".")[0]
        return f"CASE WHEN {column} IS NULL THEN NULL ELSE {table}.{BIG[column]}::text || ':' || {table}.xmin::text END AS {label}"
    return _BIG.sub(marker, head) + where + rest, found


@lru_cache(maxsize=4096)
def _words(statement):
    return frozenset(re.findall(r"[a-z_][a-z0-9_]*", statement.lower()))


def _pack(text):
    return b"" if text is None else zlib.compress(text.encode("utf-8", "surrogatepass"), 1)


def _unpack(small):
    return zlib.decompress(small).decode("utf-8", "surrogatepass") if small else None


def _weigh(rows):
    total = pictures = 0
    for row in rows:
        for value in row:
            if isinstance(value, (bytes, memoryview, bytearray)):
                pictures += len(value)
            elif isinstance(value, str):
                total += len(value)
        total += 60 * len(row)
    return total + pictures, pictures


def keep(session, *rows):
    """Hold on to rows, so looking one up again later costs no question.

    A session forgets a row nobody holds, and many of the shared helpers look
    up one team or player at a time.
    """
    session.info.setdefault("stats_kept", []).extend(rows)


EVERY = weakref.WeakSet()  # every Kept there is


def forget_results():
    for kept in list(EVERY):
        with kept.lock:
            kept.items.clear()  # not the gates: someone may be building behind one


class Kept:
    """Worked-out results, used again while the tables behind them are unchanged.

    ``seconds`` limits how long that may be. Without a :class:`Memory`, as in a
    test or on another kind of database, ``alone`` seconds is all there is.
    """

    def __init__(self, most, seconds=300, alone=0):
        self.most, self.seconds, self.alone = most, seconds, alone
        self.lock, self.items, self.making = threading.Lock(), OrderedDict(), {}
        EVERY.add(self)

    def _held(self, key, memory, seconds, alone):
        with self.lock:
            held = self.items.get(key)
            if held is None:
                return None
            _value, tables, tag, made = held
            age = time.monotonic() - made
            if age > (seconds if memory else alone) or memory and not memory.valid(tables, tag, made):
                return None
            self.items.move_to_end(key)
        seen = _SEEN.get()
        if seen is not None:
            seen.update(tables)
        return held

    def get(self, key, build, seconds=None, alone=None):
        memory = ACTIVE
        if memory is not None:
            memory.current()
        limits = (self.seconds if seconds is None else seconds, self.alone if alone is None else alone)
        held = self._held(key, memory, *limits)
        if held:
            return held[0]
        with self.lock:
            gate = self.making.setdefault(key, threading.Lock())
        with gate:  # one builder; the others get what it made
            held = self._held(key, memory, *limits)
            if held:
                return held[0]
            before, made = memory.tables if memory else {}, time.monotonic()
            with watching() as tables:
                value = build()
            names = tuple(sorted(tables))
            with self.lock:
                self.items[key] = (value, names, memory.tag(names, before) if memory else (), made)
                while len(self.items) > self.most:
                    self.making.pop(self.items.popitem(last=False)[0], None)
        return value

    def clear(self):
        with self.lock:
            self.items.clear()
            self.making.clear()


#: The :class:`Memory` this process reads through, once ``install`` has run.
ACTIVE = None


class _Answer:
    __slots__ = ("rows", "description", "tables", "tag", "made", "used", "size", "ask", "big")


class Memory:
    """The answers, the write counts, and the connections that fetch both."""

    def __init__(self, reads, counts=None):
        self.reads, self._ask_counts = reads, counts or self._postgres_counts
        self.lock, self.checking = threading.RLock(), threading.Lock()
        self.answers, self.size = OrderedDict(), 0
        self.texts, self.text_size = OrderedDict(), 0
        self.versions = reads.dialect.name == "postgresql"  # a row there tells which version it is
        self.tables, self.known, self.checked, self.read_at = {}, frozenset(), 0.0, 0.0
        self.trips = self.hits = 0
        self.awake, self.closed, self.thread = threading.Event(), False, None
        self.listeners = []
        self.mine = {}  # how often this process wrote to a table

    # ── Asking the database ──────────────────────────────────────────
    def fetch(self, statement, args):
        """Run one statement in no transaction: one trip, nothing to undo."""
        for attempt in (0, 1):
            held = self.reads.raw_connection()
            try:
                cursor = held.cursor()
                try:
                    cursor.execute(statement, *args)
                    self.trips += 1
                    return cursor.fetchall(), cursor.description
                finally:
                    cursor.close()
            except Exception as exc:
                gone = self.reads.dialect.is_disconnect(exc, held.dbapi_connection, None)
                if gone:
                    held.invalidate(exc)
                if attempt or not gone:
                    raise
            finally:
                held.close()

    def _with_texts(self, held):
        """The rows with the long texts where their markers are."""
        if not held.big:
            return held.rows
        found, packed, wanted = {}, {}, {}
        with self.lock:
            for at, column in held.big.items():
                for row in held.rows:
                    if row[at] is None or (column, row[at]) in packed:
                        continue
                    ident, _colon, version = row[at].partition(":")
                    text = self.texts.get((column, ident))
                    if text is not None and text[0] == version:
                        self.texts.move_to_end((column, ident))
                        packed[column, row[at]] = text[1]
                    else:
                        wanted.setdefault(column, {})[ident] = row[at]
        for at in list(packed):
            found[at] = _unpack(packed.pop(at))
        for column, idents in wanted.items():
            table, key, every = column.split(".")[0], BIG[column], list(idents)
            for start in range(0, len(every), TEXTS_AT_ONCE):
                rows, _what = self.fetch(f"SELECT {key}::text, xmin::text, {column} FROM {table} WHERE {key} = ANY(%s)", (([int(i) for i in every[start:start + TEXTS_AT_ONCE]],),))
                for ident, version, text in rows:
                    if idents[ident] == f"{ident}:{version}":
                        found[column, idents[ident]] = text
                    small = _pack(text)
                    with self.lock:
                        old = self.texts.pop((column, ident), None)
                        self.texts[column, ident] = (version, small)
                        self.text_size += len(small) - (len(old[1]) if old else 0)
                        while self.text_size > MAX_TEXT and len(self.texts) > 1:
                            self.text_size -= len(self.texts.popitem(last=False)[1][1])
            if any((column, marker) not in found for marker in idents.values()):
                # A row was written or deleted in between. Its other fields are the
                # old ones, so ask for all of it at once, and afresh the next time.
                statement, args = held.ask
                with self.lock:
                    if self.answers.get((statement, repr(args))) is held:
                        self.size -= self.answers.pop((statement, repr(args))).size
                return self.fetch(statement, args)[0]
        rows = []
        for row in held.rows:
            row = list(row)
            for at, column in held.big.items():
                if row[at] is not None:
                    row[at] = found[column, row[at]]
            rows.append(tuple(row))
        return rows

    def _postgres_counts(self):
        rows, _what = self.fetch(COUNTS, ())
        found = {}
        for name, writes, started in rows:
            count, _start = found.get(name, (0, 0))
            found[name] = (count + int(writes or 0), started)
        return found

    # ── Has anything changed? ────────────────────────────────────────
    def check(self, since=None):
        """Look the write counts up. Returns the tables that changed."""
        with self.checking:
            if since is not None and self.checked != since:
                return set()  # someone else just did
            try:
                now = self._ask_counts()
            except Exception as exc:
                # What is held stays in use for its few minutes; a new question fails by itself.
                logger.warning("Write counts not available (%s).", type(exc).__name__)
                self.checked = time.monotonic()
                return set()
            with self.lock:
                now = {name: (count, self.mine[name]) if name in self.mine else count for name, count in now.items()}
                changed = {name for name in now.keys() | self.tables.keys() if now.get(name) != self.tables.get(name)}
                self.tables, self.known, self.checked = now, frozenset(now), time.monotonic()
            return changed

    def wrote(self, names):
        """This process has written to these tables: nothing read from them before counts any more.
        The database's own count of it can come seconds later."""
        with self.lock:
            tables = dict(self.tables)
            for name in names:
                was = tables.get(name)
                self.mine[name] = self.mine.get(name, 0) + 1
                tables[name] = (was[0] if isinstance(was, tuple) else was, self.mine[name])
            self.tables = tables
        if not self.known:
            self.forget()

    def current(self):
        """Make sure the counts are recent enough to answer by."""
        self.read_at, last = time.monotonic(), self.checked
        if not last or self.read_at - last > CHECK_SECONDS * (3 if self.thread else 1):
            self.check(last)
        self.awake.set()

    def tag(self, tables, counts=None):
        # Without counts (a database that keeps none) an answer lasts ten seconds.
        counts = self.tables if counts is None else counts
        return tuple(counts.get(t) for t in tables) if self.known else int(time.monotonic() // 10)

    def valid(self, tables, tag, made):
        age = time.monotonic() - made
        if age > min((LIVE[t] for t in tables if t in LIVE), default=MAX_AGE):
            return False
        if not self.known or not isinstance(tag, tuple):
            return tag == self.tag(tables)
        return all(self.tables.get(t) == old or age < SOFT.get(t, 0) for t, old in zip(tables, tag))

    # ── Answering ────────────────────────────────────────────────────
    def read(self, statement, args):
        self.current()
        key = (statement, repr(args))
        with self.lock:
            held = self.answers.get(key)
            if held is not None and self.valid(held.tables, held.tag, held.made):
                self.answers.move_to_end(key)
                held.used = time.monotonic()
                self.hits += 1
            else:
                held = None
        if held is None:
            held = self.ask(key, statement, args)
        seen = _SEEN.get()
        if seen is not None:
            seen.update(held.tables)
        return held

    def ask(self, key, statement, args, used=None):
        with self.lock:  # the counts from before the reading, so a write in between shows
            known = self.known
            tables = tuple(sorted(_words(statement) & (known or _names())))
            tag = self.tag(tables)
        made = _Answer()
        made.tables, made.tag, made.made, made.ask = tables, tag, time.monotonic(), (statement, args)
        asked, big = _marked(statement) if self.versions else (statement, {})
        made.rows, made.description = self.fetch(asked, args)
        made.big = {at: big[column[0]] for at, column in enumerate(made.description) if column[0] in big} if big else None
        made.used = used or time.monotonic()
        made.size, pictures = _weigh(made.rows)
        if made.size <= MAX_ENTRY and pictures <= MAX_PICTURE:
            with self.lock:
                old = self.answers.pop(key, None)
                self.size += made.size - (old.size if old else 0)
                self.answers[key] = made
                while self.size > MAX_BYTES and len(self.answers) > 1:
                    self.size -= self.answers.popitem(last=False)[1].size
        return made

    def forget_texts(self):
        with self.lock:
            self.texts.clear()
            self.text_size = 0

    def forget(self):
        self.forget_texts()
        with self.lock:
            self.answers.clear()
            self.size = 0

    # ── Keeping it ready ─────────────────────────────────────────────
    def refresh(self):
        """Read again what changed and was wanted lately, before anyone waits for it."""
        now = time.monotonic()
        with self.lock:
            for key in [k for k, a in self.answers.items() if now - a.made > MAX_AGE and now - a.used > HOT_SECONDS]:
                self.size -= self.answers.pop(key).size
            stale = [(k, a) for k, a in reversed(self.answers.items())
                     if now - a.used < HOT_SECONDS and not any(t in LIVE for t in a.tables) and not self.valid(a.tables, a.tag, a.made)][:HOT_ENTRIES]
        if not stale:
            return 0

        def again(item):
            key, held = item
            try:
                self.ask(key, *held.ask, used=held.used)
            except Exception as exc:
                logger.debug("not refreshed (%s)", type(exc).__name__)
        with ThreadPoolExecutor(3, "stats-hq-refresh") as pool:
            list(pool.map(again, stale))
        return len(stale)

    def _loop(self):
        while not self.closed:
            if time.monotonic() - self.read_at > IDLE_SECONDS:
                self.awake.clear()
                self.awake.wait()
                if self.closed:
                    return
            time.sleep(CHECK_SECONDS)
            try:
                changed = self.check()
                self.refresh()
                if changed:
                    for listener in self.listeners:
                        listener(changed)
            except Exception:
                logger.exception("the memory could not be refreshed")

    def start(self):
        self.thread = threading.Thread(target=self._loop, name="stats-hq-memory", daemon=True)
        self.thread.start()
        return self

    def close(self):
        self.closed = True
        self.awake.set()


def _names():
    from database import Base
    return frozenset(Base.metadata.tables)


# ── The connection the sessions get ──────────────────────────────────

class _Cursor:
    """One statement's cursor: rows from memory, or a real cursor behind it."""
    arraysize, itersize = 100, 2000

    def __init__(self, connection):
        self.connection, self.description, self.rowcount = connection, None, -1
        self._rows, self._at, self._real = (), 0, None

    def execute(self, statement, *args):
        link = self.connection
        if link.real is None and _plain(statement):
            held = link.memory.read(statement, args)
            self._rows, self._at, self._real = link.memory._with_texts(held), 0, None
            self.description, self.rowcount = held.description, len(held.rows)
            return
        self._write().execute(statement, *args)
        self._copy()

    def executemany(self, statement, args):
        self._write().executemany(statement, args)
        self._copy()

    def _write(self):
        if self._real is None:
            self._real = self.connection.open().cursor()
        return self._real

    def _copy(self):
        self.description, self.rowcount = self._real.description, self._real.rowcount

    def fetchone(self):
        if self._real is not None:
            return self._real.fetchone()
        if self._at >= len(self._rows):
            return None
        self._at += 1
        return self._rows[self._at - 1]

    def fetchmany(self, size=None):
        if self._real is not None:
            return self._real.fetchmany(size or self.arraysize)
        start, self._at = self._at, min(len(self._rows), self._at + (size or self.arraysize))
        return list(self._rows[start:self._at])

    def fetchall(self):
        if self._real is not None:
            return self._real.fetchall()
        start, self._at = self._at, len(self._rows)
        return list(self._rows[start:])

    def __iter__(self):
        return iter(self.fetchone, None)

    def close(self):
        if self._real is not None:
            self._real.close()

    def __getattr__(self, name):
        if name.startswith("_") or self.__dict__.get("_real") is None:
            raise AttributeError(name)
        return getattr(self._real, name)


class _Connection:
    """Costs nothing until something has to be written."""
    notices, closed, autocommit = (), 0, False

    def __init__(self, memory, writes):
        self.memory, self.writes, self.real = memory, writes, None

    def cursor(self, *_args, **_named):
        return _Cursor(self)

    def open(self):
        if self.real is None:
            self.real = self.writes.raw_connection()
        return self.real

    def _finish(self, how):
        real, self.real = self.real, None
        if real is not None:
            try:
                getattr(real, how)()
            finally:
                real.close()

    def commit(self):
        self._finish("commit")

    def rollback(self):
        self._finish("rollback")

    def close(self):
        self._finish("rollback")


def install(engine, factory, counts=None, reads=None):
    """Make ``factory``'s sessions read through a :class:`Memory`, and return it."""
    global ACTIVE
    from sqlalchemy import create_engine
    from sqlalchemy.dialects import registry
    from sqlalchemy.pool import NullPool
    if reads is None:
        reads = create_engine(engine.url, isolation_level="AUTOCOMMIT", pool_reset_on_return=None, pool_use_lifo=True,
                              pool_size=4, max_overflow=4, pool_recycle=1800, connect_args=_connect_args())
    memory = Memory(reads, counts)

    class Dialect(type(engine.dialect)):
        """The same SQL; each real connection has already been set up by its own engine."""
        supports_statement_cache = True

        def on_connect(self):
            return None

        def on_connect_url(self, _url):
            return None

        def initialize(self, connection):
            for name, value in vars(engine.dialect).items():
                if name.startswith(("_backslash", "_supports", "supports_", "server_", "default_", "insert_", "update_", "delete_", "max_", "_has")):
                    setattr(self, name, value)
    with engine.connect():  # so the real dialect knows its server
        pass
    sys.modules[__name__].Dialect = Dialect
    registry.register("statshq.reads", __name__, "Dialect")
    front = create_engine(engine.url.set(drivername="statshq+reads"), poolclass=NullPool,
                          creator=lambda: _Connection(memory, engine))
    factory.configure(bind=front)
    _tell(engine, memory)
    ACTIVE = memory
    return memory


_WRITES = re.compile(r'\s*(?:insert\s+into|update|delete\s+from)\s+"?(\w+)', re.I)


def _tell(engine, memory):
    """What is written through ``engine`` counts as soon as it is kept."""
    from sqlalchemy import event

    @event.listens_for(engine, "after_cursor_execute")
    def noted(connection, _cursor, statement, *_rest):
        found = _WRITES.match(statement)
        if found:
            connection.info.setdefault("stats_wrote", set()).add(found[1].lower())

    @event.listens_for(engine, "commit")
    def kept(connection):       # this comes just before the database keeps it
        names = connection.info.pop("stats_wrote", None)
        if names:
            connection.info.setdefault("stats_kept", set()).update(names)
            memory.wrote(names)

    @event.listens_for(engine, "checkin")
    def over(_connection, record):      # and this after it: whoever read in between saw the old rows
        names = record.info.pop("stats_kept", None)
        if names:
            memory.wrote(names)

    @event.listens_for(engine, "rollback")
    def dropped(connection):
        connection.info.pop("stats_wrote", None)


def _connect_args():
    import database
    return dict(database.connect_args)
