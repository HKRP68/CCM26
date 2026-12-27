"""Keeps Stats HQ inside the memory its server gives it.

A small server has 512 MB. A process that asks for more is stopped at once and
started again, and until then every screen of the Mini App fails. So:

* ``heavy`` lets one big piece of reading run at a time; the others wait.
* ``settle`` tells the C library to give freed memory back.
* ``Guard`` looks every few seconds. Past ``HIGH`` it lets go of what can be
  worked out again, the least missed first, until ``LOW`` is reached.
"""
import ctypes
import gc
import logging
import os
import sys
import threading
import time

logger = logging.getLogger(__name__)

DEFAULT_MB = 512          # what the free and the smallest paid plan have
HIGH, LOW = 0.66, 0.58    # shares of the limit; the rest is room for one heavy screen
TIGHT = 0.80
LOOK_SECONDS, REST_SECONDS = 1.0, 20.0

#: Held while a tournament or a season is read. Whoever holds it must not wait
#: for anything another reader could be holding.
heavy = threading.RLock()


def limit(given=None):
    """The memory we may use, in bytes: ``STATS_MEMORY_MB``, or the container's own limit."""
    given = os.getenv("STATS_MEMORY_MB", "") if given is None else given
    if str(given).strip().isdigit() and int(given) >= 128:
        return int(given) << 20
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            with open(path) as file:
                found = file.read().strip()
        except OSError:
            continue
        if found.isdigit() and 128 << 20 <= int(found) < 64 << 30:
            return int(found)
    return DEFAULT_MB << 20


def used():
    """The memory this process has, in bytes, or 0 where that can't be seen."""
    try:
        with open("/proc/self/statm") as file:
            return int(file.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return 0


def _library():
    if not sys.platform.startswith("linux"):
        return None
    try:
        library = ctypes.CDLL("libc.so.6")
        return library if hasattr(library, "malloc_trim") and hasattr(library, "mallopt") else None
    except OSError:
        return None


def settle():
    """Few separate heaps, and long texts straight back to the system when freed."""
    library = _library()
    if library is not None:
        library.mallopt(-8, 2)          # M_ARENA_MAX: otherwise each thread may keep its own
        library.mallopt(-3, 128 << 10)  # M_MMAP_THRESHOLD: fixed, or it grows and texts stay


def give_back():
    gc.collect()
    library = _library()
    if library is not None:
        library.malloc_trim(0)


def _steps():
    """What can be let go, the least missed first."""
    from services import scorecard_lines
    from services.stats_hub import archive, book, dbcache, facts, graphics, media
    memory = dbcache.ACTIVE
    return [("unpacked deliveries", book.Balls.close), ("artwork", graphics.forget_artwork), ("older questions' figures", lambda: facts.forget(1)),
            ("pictures", media.clear), ("league matches", archive.forget_matches)]


def _last_steps():
    """Small beside what it costs to read again, so only when it is really tight."""
    from services import scorecard_lines
    from services.stats_hub import book, dbcache, facts
    memory = dbcache.ACTIVE
    return [("figures", lambda: (facts.forget(0), book.forget(1))), ("ready answers", dbcache.forget_results),
            ("everything", lambda: (book.forget(0), scorecard_lines.clear(), memory.forget() if memory else None))]


class Guard:
    def __init__(self, most=None, look=used, steps=_steps, last_steps=_last_steps, tidy=give_back):
        self.most, self.look, self.steps, self.last_steps, self.tidy = most or limit(), look, steps, last_steps, tidy
        self.closed, self.last = threading.Event(), None

    def check(self, now=None):
        """Let go of what is too much. Returns the names of what went."""
        now, high, low, tight = time.monotonic() if now is None else now, self.most * HIGH, self.most * LOW, self.most * TIGHT
        size = self.look()
        # Letting go costs time to read again: not over and over, unless it is getting tight.
        if size <= high or self.last is not None and now - self.last < REST_SECONDS and size < tight:
            return []
        self.last, gone = now, []
        self.tidy()
        for steps, above in ((self.steps, high), (self.last_steps, tight)):
            for name, drop in steps() if self.look() > above else ():
                drop()
                self.tidy()
                gone.append(name)
                if self.look() <= low:
                    break
        if gone:
            logger.info("Memory was %s MB of %s; now %s MB without %s.", size >> 20, self.most >> 20, self.look() >> 20, ", ".join(gone))
        return gone

    def _loop(self):
        while not self.closed.wait(LOOK_SECONDS):
            try:
                self.check()
            except Exception:
                logger.exception("the memory could not be looked after")

    def start(self):
        threading.Thread(target=self._loop, name="stats-hq-room", daemon=True).start()
        return self

    def close(self):
        self.closed.set()
