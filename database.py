"""Database engine, session factory, and initialisation."""

import os
import time

from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DisconnectionError
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from config import DATABASE_URL, LEGACY_TOURNAMENT_SEASON

connect_args = {}
if "sqlite" in DATABASE_URL:
    connect_args["check_same_thread"] = False

# Neon (and most managed Postgres) closes idle TCP connections after ~5 min.
# Settings tuned for low-traffic Telegram bot on Neon's free tier:
#   - pool_recycle: proactively close connections older than 240s so we don't
#     hit the server's idle-kill (saves one "broken pipe" round-trip per kill).
#   - pool_size + max_overflow are environment-tunable so the bot can handle
#     concurrent Telegram updates without creating unbounded connections.
#
# Liveness checking is deliberately NOT pool_pre_ping. That option sends a
# SELECT 1 before *every* checkout, which doubles the round trips of a
# one-query operation. The database is a long way from the app (measured at
# ~100ms per round trip), and most of this codebase opens sessions
# synchronously from async handlers, so each of those extra pings is ~100ms
# with the bot's event loop frozen — i.e. it lands directly on user-visible
# latency. Instead we ping only connections that have actually been sitting
# idle long enough to plausibly be dead (see the checkout hook below), which
# keeps the safety net while making the hot path free.
_is_postgres = ("postgres" in DATABASE_URL.lower() and "sqlite" not in DATABASE_URL.lower())

# Only ping a pooled connection if it has been idle at least this long. Under
# load connections are reused constantly, so this is almost always a no-op.
IDLE_PING_AFTER_SECONDS = float(os.getenv("DB_IDLE_PING_AFTER", "30"))


def _timeout_setting(name, default, floor=0):
    """Read one integer socket-timeout knob from the environment.

    These are host environment variables parsed at import, so a typo must not
    stop the bot booting with a ValueError nobody sees — bad values fall back to
    the default and say so, matching how the card-render knobs are read.
    """
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return max(floor, int(raw))
    except (TypeError, ValueError):
        import logging
        logging.getLogger(__name__).warning(
            "ignoring invalid %s=%r; using %s", name, raw, default)
        return default


def _apply_socket_timeouts(args):
    """Bound how long a dead Postgres socket can block the caller.

    When the peer disappears without a clean close — Neon's idle-kill, a
    failover, a network blip — a connection that is mid-statement leaves us
    parked inside ``recv()``. libpq's default is to ride the kernel's TCP
    retransmit schedule, which is minutes long. That matters far more here than
    in a normal web app: most of this codebase opens sessions *synchronously
    from async Telegram handlers*, so those minutes are not one slow command,
    they are the whole bot. On 2026-08-01 a single such socket froze the event
    loop from 13:46 to 13:51 UTC — five minutes of no commands, no callbacks and
    no scheduler ticks — before the commit finally raised "SSL connection has
    been closed unexpectedly" and five minutes of queued updates landed at once.

    The two options cover different halves of "the peer is gone", and neither
    is a query timeout:

    * ``tcp_user_timeout`` aborts the connection once *transmitted data has
      gone unacknowledged* for that long. That is the case above — we sent a
      commit and the peer stopped answering at the TCP level — and it is the
      one that turns five minutes into ~30 seconds.
    * ``keepalives_*`` cover the other shape, where the peer acknowledged
      everything and then vanished while we waited. Nothing is unacknowledged
      there, so ``tcp_user_timeout`` never fires; the keepalive probes are what
      notice, in roughly ``idle + interval × count`` (~60s by default).

    What neither gives us is a bound on a server that is merely *slow*: an
    acknowledged query that takes a long time to answer is not covered by
    either option. That would need ``statement_timeout``, which is deliberately
    not set here because boot does schema creation and seeding, where a blanket
    statement cap would do more harm than good. The defence against a slow
    query is the same as the defence against everything else in this file —
    keep the blocking call off the asyncio event loop.

    And to be clear about what this does not buy: the statement in flight still
    *fails*, and its transaction with it — nothing here retries a query.
    SQLAlchemy marks the connection invalid and discards the rest of the pool
    generation, so the *next* checkout gets a healthy connection instead of
    another dead one. The win is bounding the failure, so one bad socket costs
    a command rather than the whole bot.
    """
    args.setdefault("connect_timeout", _timeout_setting("DB_CONNECT_TIMEOUT", 10, 1))
    args.setdefault("keepalives", 1)
    args.setdefault("keepalives_idle", _timeout_setting("DB_KEEPALIVES_IDLE", 30, 1))
    args.setdefault("keepalives_interval",
                    _timeout_setting("DB_KEEPALIVES_INTERVAL", 10, 1))
    args.setdefault("keepalives_count", _timeout_setting("DB_KEEPALIVES_COUNT", 3, 1))

    # tcp_user_timeout needs libpq >= 12. Passing it to an older libpq is a hard
    # connection error, so ask before setting it rather than trading one outage
    # for another. 0 disables it.
    timeout_ms = _timeout_setting("DB_TCP_USER_TIMEOUT_MS", 30000)
    if timeout_ms <= 0:
        return args
    try:
        import psycopg2
        supported = psycopg2.extensions.libpq_version() >= 120000
    except Exception as exc:
        # Deliberately broad: if we cannot establish that libpq is new enough,
        # the safe move is to leave the option off rather than risk every
        # connection failing. Log it, though — silently dropping this setting
        # quietly restores the unbounded wait it exists to prevent.
        import logging
        logging.getLogger(__name__).warning(
            "could not determine libpq version (%s); leaving tcp_user_timeout "
            "unset, so a dead socket falls back to the kernel's TCP timeout", exc)
        supported = False
    if supported:
        args.setdefault("tcp_user_timeout", timeout_ms)
    return args


if _is_postgres:
    _apply_socket_timeouts(connect_args)
    # The Telegram application handles multiple updates concurrently, so keep
    # enough database connections available that fast commands do not queue
    # behind one slow DB/image-heavy command. Values can still be tuned from
    # the host environment for small/free database plans.
    pool_size = int(os.getenv("DB_POOL_SIZE", "10"))
    max_overflow = int(os.getenv("DB_MAX_OVERFLOW", "10"))
    pool_timeout = int(os.getenv("DB_POOL_TIMEOUT", "10"))
    engine = create_engine(
        DATABASE_URL,
        echo=False,
        pool_recycle=240,          # < Neon's idle disconnect (~5min)
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        connect_args=connect_args,
    )
else:
    # SQLite (local dev) — keep simple
    engine = create_engine(DATABASE_URL, echo=False, connect_args=connect_args)


@event.listens_for(engine, "checkin")
def _record_idle_start(dbapi_connection, connection_record):
    """Stamp when a connection went back into the pool."""
    connection_record.info["returned_at"] = time.monotonic()


@event.listens_for(engine, "checkout")
def _ping_if_idle(dbapi_connection, connection_record, connection_proxy):
    """Validate a connection only if it has been idle long enough to go stale.

    Raising DisconnectionError here is the same contract pool_pre_ping uses:
    SQLAlchemy discards the connection and transparently retries the checkout
    with a fresh one, so callers never see the failure.
    """
    returned_at = connection_record.info.get("returned_at")
    if returned_at is None:
        return  # brand-new connection, already known good
    if (time.monotonic() - returned_at) < IDLE_PING_AFTER_SECONDS:
        return  # hot connection — skip the round trip
    try:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("SELECT 1")
        finally:
            cursor.close()
    except Exception as exc:
        raise DisconnectionError() from exc

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

# Register on the application's session factory; imports of models stay lazy.
from services import player_catalogue_sync as _catalogue_sync
event.listen(SessionLocal, "before_flush", _catalogue_sync.before_flush)
event.listen(SessionLocal, "after_commit", _catalogue_sync.after_commit)
event.listen(SessionLocal, "after_rollback", _catalogue_sync.after_rollback)


class Base(DeclarativeBase):
    pass


def _create_missing_tables():
    """Inspect the table list once instead of probing every mapped table.

    create_all(checkfirst=True) makes one existence query per table on every
    restart, even on a current shared database. Only new tables need those
    checks. Migrations still run afterwards to update existing tables.
    """
    from sqlalchemy import inspect
    import logging
    try:
        existing = set(inspect(engine).get_table_names())
    except Exception as exc:
        logging.getLogger(__name__).warning(
            'Table inventory unavailable (%s); using normal schema checks', type(exc).__name__)
        Base.metadata.create_all(bind=engine)
        return
    missing = [table for table in Base.metadata.tables.values()
               if table.schema is not None or table.name not in existing]
    if missing:
        # Keep checkfirst enabled for races with another service's migrations.
        Base.metadata.create_all(bind=engine, tables=missing)


def init_db():
    import models_universe  # noqa: F401 — register additive competition tables
    import models_events  # noqa: F401 — register additive Events Studio tables
    import models_cmu_emoji  # noqa: F401 — register per-bot custom emoji registry
    import models_rewind  # noqa: F401 — isolated 2026 year-end event
    import models_world_tour  # noqa: F401 — the solo World Tour
    from models import (  # noqa: F401
        User, UserWarning, Player, UserRoster, UserStats, Trade, ActivityLog,
        PlayerGameStats, Match, AdminLog,
        Trait, PlayerTrait, TraitInventory, TraitMarket, TraitDaily,
        PlayerMarket, BotTeam, BotTeamPlayer,
        MatchState, Quest, UserQuestProgress,
        UserAchievement, PlayerFormHistory, CommentaryEntry, PlayerImage,
        NotificationSchedule, NotificationLog, ClaimRarityTier,
        RatingBlockRule, GameConfig,
        MessageTemplate, Bowlout, BowloutBall,
        UserReport, ShotProbability, BotChat, ChatMember, Broadcast, PendingUndo,
        TeamLogoRequest,
        GlobalPlayerMarket, GlobalTraitMarket, MarketPurchase,
        ChallengeMode, ChallengeLeague, ChallengeTeam, ChallengePlayer, UserTeamLastXI,
        CLTour, CLTourMatch,
        Tournament, TournamentTeam, TournamentMatch, TournamentPlayerStats,
        TournamentTeamDynamicsEvent, CaptainMatchPerformance, CaptainDecisionReview,
        ClubProfile, ClubLedger, TournamentDynamicsConfig,
        FantasyLeague, FantasyMatch, FantasyPlayerScore,
        FantasyEntry, FantasyPick, FantasyLeaguePlayer, FantasyCountryRule,
        FantasyRoleRule, EventMedia,
        Giveaway, GiveawayEntry, MiniappGift,
        StoredAsset,
        PlayerDraft, DraftTeam, DraftPlayer, DraftPick,
        AuctionSeason, AuctionFranchise, AuctionLot, AuctionBid,
        AuctionLedgerEntry, AuctionEvent, AuctionRetentionOffer, AuctionAdmin,
        AuctionTrade, AuctionTradeBlock,
        LeagueSeries, LeagueSeason,
        CommunityProfile, CommunityXPLedger, CommunityDailyCounter,
        CommunityGame, CommunityGameParticipant, CommunityGameStat,
        CommunityLevel, CommunityMilestoneReward, CommunityMilestoneClaim,
        CommunityAchievement, CommunityConfig, CommunitySchedulerState,
        CommunityAuditLog,
    )
    import logging
    import time as _time
    log = logging.getLogger(__name__)

    t0 = _time.perf_counter()
    _create_missing_tables()
    t1 = _time.perf_counter()
    _migrate_add_columns()
    from services.event_studio_commands import backfill as backfill_event_commands
    with get_session() as session:
        backfill_event_commands(session)
        session.commit()
    t2 = _time.perf_counter()
    _seed_traits()
    _seed_competition_templates()
    _seed_community_arena()
    _seed_ispl_league()
    t3 = _time.perf_counter()
    _restore_uploaded_assets()
    t4 = _time.perf_counter()
    # Boot time is the bot's whole downtime on every restart/redeploy, so keep
    # it visible in the logs — a regression here is a regression in uptime.
    log.info(
        "init_db timings: create_all %.1fs | migrate %.1fs | seed %.1fs | "
        "assets %.1fs | total %.1fs",
        t1 - t0, t2 - t1, t3 - t2, t4 - t3, t4 - t0,
    )


def _seed_ispl_league():
    """The one ChallengeLeague row ISPL needs, so /ispltour has a league.

    Everything else about ISPL works without the database — the built-in league
    table resolves /cispl and the franchise squads are assembled from the card
    catalogue — but a tournament hangs off a league ROW and its commands are
    dispatched from that row. Idempotent, and best-effort: a seeding problem
    must never stop the bot booting (everything except ISPL tournaments works
    without it).
    """
    try:
        from services import ispl_league
        with get_session() as session:
            if ispl_league.ensure_league(session) is not None:
                session.commit()
    except Exception:
        log.exception("ISPL league seed skipped (non-fatal)")


def _seed_community_arena():
    """Seed the Community Arena level ladder + milestone reward placeholders.

    Only fills tables that are empty, so administrator edits are never
    overwritten on redeploy. Best-effort: a seeding problem must never stop the
    bot booting or touch core gameplay.
    """
    import logging
    log = logging.getLogger(__name__)
    try:
        from models import CommunityLevel, CommunityMilestoneReward
        session = SessionLocal()
        try:
            if session.query(CommunityLevel.id).first() is None:
                ladder = [
                    (1, "Newcomer", 0), (2, "Rookie", 100), (3, "Cricket Fan", 250),
                    (4, "Regular Member", 500), (5, "Cricket Enthusiast", 1000),
                    (6, "Club Veteran", 2000), (7, "Pro Manager", 3500),
                    (8, "Community Elite", 5000), (9, "Cricket Mastermind", 7500),
                    (10, "Community Star", 10000), (11, "CMU Icon", 15000),
                    (12, "CMU Legend", 25000), (13, "CMU Immortal", 50000),
                    (14, "Hall of Famer", 75000), (15, "CMU GOAT", 100000),
                ]
                for lvl, title, req in ladder:
                    session.add(CommunityLevel(level=lvl, title=title, required_xp=req))
            if session.query(CommunityMilestoneReward.id).first() is None:
                # Cosmetic badge/title per level; monetary rewards start disabled.
                for lvl, title, _req in [
                    (1, "Newcomer", 0), (2, "Rookie", 0), (3, "Cricket Fan", 0),
                    (4, "Regular Member", 0), (5, "Cricket Enthusiast", 0),
                    (6, "Club Veteran", 0), (7, "Pro Manager", 0),
                    (8, "Community Elite", 0), (9, "Cricket Mastermind", 0),
                    (10, "Community Star", 0), (11, "CMU Icon", 0),
                    (12, "CMU Legend", 0), (13, "CMU Immortal", 0),
                    (14, "Hall of Famer", 0), (15, "CMU GOAT", 0),
                ]:
                    session.add(CommunityMilestoneReward(
                        level=lvl, title=title, badge=title, enabled=False))
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
    except Exception:
        log.exception("Community Arena seed skipped (non-fatal)")


def _restore_uploaded_assets():
    """Put the admin's uploaded files back on disk after a redeploy.

    The host rebuilds the container on every deploy, wiping ``data/`` — which
    used to mean re-uploading every card template, font, flag and wizard image
    by hand. They are kept in ``stored_assets`` now, so this refills the disk
    before anything serves a request. Anything already on disk but not yet in
    the database is adopted at the same time, which makes existing deployments
    durable without a single re-upload.

    Best-effort: an asset problem must never stop the bot from booting.
    """
    import logging
    log = logging.getLogger(__name__)
    try:
        from services.asset_store import sync_on_boot
        result = sync_on_boot()
        if result["adopted"] or result["restored"]:
            log.info("uploaded assets: adopted %s, restored %s",
                     result["adopted"], result["restored"])
    except Exception:
        log.exception("could not restore uploaded assets")


def _migrate_tournament_prize_corrections():
    """Keep old receipts while allowing a new recipient row per revision.

    SQLite cannot replace an inline unique constraint, so its payout table is
    rebuilt in one explicitly started write transaction. PostgreSQL replaces
    the constraint under a table lock. Neither path alters historical amounts,
    account balances, receipt IDs or payment timestamps.
    """
    from sqlalchemy import MetaData, inspect
    from sqlalchemy.schema import CreateTable
    from models import (TournamentPrizeCorrection, TournamentPrizePayout,
                        TournamentPrizeRedistribution)

    TournamentPrizeRedistribution.__table__.create(bind=engine, checkfirst=True)
    TournamentPrizeCorrection.__table__.create(bind=engine, checkfirst=True)
    table = TournamentPrizePayout.__table__
    table_name = table.name
    table.create(bind=engine, checkfirst=True)
    old_columns = {"honour_id", "recipient_tg_id"}
    new_columns = {"honour_id", "revision", "recipient_tg_id"}
    new_name = "uq_tournament_prize_revision_recipient"
    with engine.begin() as connection:
        dialect = connection.dialect.name
        if dialect == "sqlite":
            # sqlite3's legacy transaction mode does not begin for DDL. Begin
            # before CREATE/DROP so any failure rolls the entire rebuild back.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        elif dialect == "postgresql":
            connection.exec_driver_sql(
                "LOCK TABLE tournament_prize_payouts IN ACCESS EXCLUSIVE MODE")
        else:
            raise RuntimeError("Tournament prize revisions require SQLite or PostgreSQL.")
        inspector = inspect(connection)
        if not inspector.has_table(table_name):
            table.create(bind=connection, checkfirst=True)
            return
        constraints = inspector.get_unique_constraints(table_name)
        indexes = inspector.get_indexes(table_name)
        old_constraints = [item for item in constraints
                           if set(item["column_names"]) == old_columns]
        old_indexes = [item for item in indexes
                       if item.get("unique") and set(item["column_names"]) == old_columns]
        has_new = any(set(item["column_names"]) == new_columns
                      for item in constraints + [item for item in indexes if item.get("unique")])
        quote = connection.dialect.identifier_preparer.quote
        if dialect == "sqlite" and (old_constraints or old_indexes):
            saved_objects = connection.execute(text(
                "SELECT type, name, sql FROM sqlite_master WHERE tbl_name=:table "
                "AND type IN ('index', 'trigger') AND sql IS NOT NULL"),
                {"table": table_name}).all()
            # Retain custom indexes/triggers, but not a manual old-style unique
            # index that would prohibit creating the replacement receipt.
            old_index_names = {item["name"] for item in old_indexes}
            saved_objects = [item.sql for item in saved_objects
                             if item.type != "index" or item.name not in old_index_names]
            metadata = MetaData()
            for parent in ("users", "tournaments", "tournament_honours",
                           "tournament_prize_corrections"):
                Base.metadata.tables[parent].to_metadata(metadata)
            temporary_name = "_tournament_prize_payouts_revision_upgrade"
            replacement = table.to_metadata(metadata, name=temporary_name)
            connection.execute(CreateTable(replacement))
            columns = ", ".join(quote(column.name) for column in table.columns)
            connection.exec_driver_sql(
                f"INSERT INTO {quote(temporary_name)} ({columns}) "
                f"SELECT {columns} FROM {quote(table_name)}")
            connection.exec_driver_sql(f"DROP TABLE {quote(table_name)}")
            connection.exec_driver_sql(
                f"ALTER TABLE {quote(temporary_name)} RENAME TO {quote(table_name)}")
            for sql in saved_objects:
                connection.exec_driver_sql(sql)
            for index in table.indexes:
                index.create(bind=connection, checkfirst=True)
        elif dialect == "postgresql":
            for item in old_constraints:
                connection.exec_driver_sql(
                    f"ALTER TABLE {quote(table_name)} DROP CONSTRAINT {quote(item['name'])}")
            for item in old_indexes:
                if not item.get("duplicates_constraint"):
                    connection.exec_driver_sql(f"DROP INDEX IF EXISTS {quote(item['name'])}")
            if not has_new:
                connection.exec_driver_sql(
                    f"ALTER TABLE {quote(table_name)} ADD CONSTRAINT {quote(new_name)} "
                    "UNIQUE (honour_id, revision, recipient_tg_id)")
        elif not has_new:
            connection.exec_driver_sql(
                f"CREATE UNIQUE INDEX {quote(new_name)} ON {quote(table_name)} "
                "(honour_id, revision, recipient_tg_id)")


def _same_purse_for_every_club():
    """Tournaments whose clubs hired coaches before every club had the same purse for the season: all of them
    get it now, unless they have begun to play. Safe to run again."""
    from datetime import datetime
    now = datetime.utcnow().isoformat(" ")
    drafts, begun = "tournament_coach_drafts", "SELECT tournament_id FROM tournament_matches WHERE status IN ('live', 'completed')"
    _run_isolated([
        f"UPDATE {drafts} SET season_purse = 30000000 WHERE season_purse IS NULL AND (status <> 'done' OR tournament_id NOT IN ({begun}))",
        f"UPDATE {drafts} SET season_at = '{now}' WHERE season_at IS NULL AND season_purse > 0 AND status = 'done' AND tournament_id NOT IN ({begun})",
    ])


def _seed_competition_templates():
    """Idempotent seed for default competition templates. Only inserts ones
    that don't already exist (by name). Admin can edit or delete these."""
    from models import CompetitionTemplate
    DEFAULTS = [
        {
            "name": "🎁 Weekly Small",
            "description": "7-day invite sprint with modest top prizes",
            "duration_days": 7,
            "prize_top1": 50000, "prize_top2": 25000, "prize_top3": 10000,
            "prize_per_invite": 200, "prize_per_invite_gems": 0,
            "sort_order": 10,
        },
        {
            "name": "🏆 Monthly Standard",
            "description": "30-day standard competition with strong prize pool",
            "duration_days": 30,
            "prize_top1": 200000, "prize_top2": 100000, "prize_top3": 50000,
            "prize_per_invite": 500, "prize_per_invite_gems": 0,
            "sort_order": 20,
        },
        {
            "name": "💎 Premium Sprint",
            "description": "14-day high-stakes contest with gem bonuses",
            "duration_days": 14,
            "prize_top1": 500000, "prize_top2": 250000, "prize_top3": 100000,
            "prize_per_invite": 1000, "prize_per_invite_gems": 5,
            "sort_order": 30,
        },
        {
            "name": "🔥 Per-Invite Only",
            "description": "Pure participation reward — no top prizes",
            "duration_days": 30,
            "prize_top1": 0, "prize_top2": 0, "prize_top3": 0,
            "prize_per_invite": 1000, "prize_per_invite_gems": 0,
            "sort_order": 40,
        },
    ]
    session = SessionLocal()
    try:
        existing = {t.name for t in session.query(CompetitionTemplate).all()}
        added = 0
        for d in DEFAULTS:
            if d["name"] not in existing:
                session.add(CompetitionTemplate(**d))
                added += 1
        if added:
            session.commit()
            import logging
            logging.getLogger("database").info(f"Seeded {added} default competition templates")
    except Exception:
        session.rollback()
        import logging
        logging.getLogger("database").exception("Failed to seed competition templates")
    finally:
        session.close()


def _seed_traits():
    """Idempotent trait seed — inserts new traits and refreshes existing ones.

    Keyed on ``effect_key`` (the thing the engine actually routes on), falling
    back to the name for rows written before this seed existed. Everything the
    catalogue owns — name, category, description, emoji, rarity — is written on
    every boot, so re-tuning a trait in ``services.trait_service`` reaches live
    databases instead of only new ones. ``is_active`` and ``base_price`` are
    deliberately never touched: those belong to the admin, who can disable a
    trait or pin its price from the website without the next deploy undoing it.
    """
    from models import Trait
    from config import trait_rarity_key
    from services.trait_service import TRAIT_DEFINITIONS
    session = SessionLocal()
    try:
        rows = session.query(Trait).all()
        by_effect = {t.effect_key: t for t in rows if t.effect_key}
        by_name = {t.name: t for t in rows}
        added = changed = 0
        for td in TRAIT_DEFINITIONS:
            rarity = trait_rarity_key(td.get("rarity"))
            row = by_effect.get(td["effect_key"]) or by_name.get(td["name"])
            if row is None:
                session.add(Trait(
                    name=td["name"],
                    category=td["category"],
                    description=td["description"],
                    emoji=td["emoji"],
                    effect_key=td["effect_key"],
                    rarity=rarity,
                    is_active=True,
                ))
                added += 1
                continue
            updates = {
                "name": td["name"], "category": td["category"],
                "description": td["description"], "emoji": td["emoji"],
                "effect_key": td["effect_key"], "rarity": rarity,
            }
            dirty = False
            for field, value in updates.items():
                if getattr(row, field, None) != value:
                    setattr(row, field, value)
                    dirty = True
            changed += 1 if dirty else 0
        if added or changed:
            session.commit()
            import logging
            logging.getLogger("database").info(
                "traits seeded: %s new, %s updated", added, changed)
    except Exception:
        session.rollback()
        import logging
        logging.getLogger("database").exception("trait seed failed")
    finally:
        session.close()


def _load_existing_columns():
    """Return {table_name: {column_name, ...}} for the live schema.

    Read in ONE round trip on Postgres. This is what makes a warm start fast:
    ``_try_add`` consults this map and issues no SQL at all for the ~110
    columns that already exist, instead of paying a connect + BEGIN + ALTER +
    COMMIT round trip each. Returns ``None`` if the schema can't be read, in
    which case ``_try_add`` falls back to attempting every ALTER as before.
    """
    import logging
    try:
        if _is_postgres:
            out = {}
            with engine.connect() as conn:
                rows = conn.execute(text(
                    "SELECT table_name, column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema()"
                ))
                for table, col in rows:
                    out.setdefault(table, set()).add(col)
            return out
        # SQLite (local dev): reflect per table. Cheap — it's a local file.
        from sqlalchemy import inspect as _sa_inspect
        insp = _sa_inspect(engine)
        return {
            t: {c["name"] for c in insp.get_columns(t)}
            for t in insp.get_table_names()
        }
    except Exception:
        logging.getLogger(__name__).warning(
            "Could not read existing schema; falling back to blind ALTERs",
            exc_info=True)
        return None


_MIGRATION_STATE_TABLE = "schema_migration_state"


def _migration_signature_matches(key, statements):
    """True if this exact statement list already ran successfully before.

    The stored signature is a hash of the statements themselves, so editing or
    adding a statement automatically invalidates the marker and the batch runs
    again on the next boot. Nothing here is required for correctness — every
    statement is idempotent — it only lets a warm start skip the round trips.
    """
    import hashlib
    sig = hashlib.sha256("\n".join(statements).encode()).hexdigest()
    try:
        with engine.connect() as conn:
            conn.execute(text(
                f"CREATE TABLE IF NOT EXISTS {_MIGRATION_STATE_TABLE} ("
                "key VARCHAR(64) PRIMARY KEY, signature VARCHAR(64) NOT NULL)"
            ))
            conn.commit()
            row = conn.execute(
                text(f"SELECT signature FROM {_MIGRATION_STATE_TABLE} WHERE key = :k"),
                {"k": key},
            ).first()
        return (row is not None and row[0] == sig), sig
    except Exception:
        # Can't read the marker — fall back to just running the statements.
        return False, sig


def _record_migration_signature(key, sig):
    try:
        with engine.connect() as conn:
            updated = conn.execute(
                text(f"UPDATE {_MIGRATION_STATE_TABLE} SET signature = :s WHERE key = :k"),
                {"s": sig, "k": key},
            ).rowcount
            if not updated:
                conn.execute(
                    text(f"INSERT INTO {_MIGRATION_STATE_TABLE} (key, signature) "
                         "VALUES (:k, :s)"),
                    {"k": key, "s": sig},
                )
            conn.commit()
    except Exception:
        # Worst case the batch simply re-runs next boot. Never fail the start.
        pass


def _column_is_floating(table, column):
    """True when ``table.column`` is a real/float type in the live schema.

    For migrations that would silently truncate on an integer column. Returns
    False when the schema can't be read, so a caller skips the write and retries
    on a later boot rather than corrupting data on a guess.
    """
    try:
        from sqlalchemy import inspect as _sa_inspect
        from sqlalchemy.types import Float, Numeric
        for col in _sa_inspect(engine).get_columns(table):
            if col["name"] == column:
                return isinstance(col["type"], (Float, Numeric))
    except Exception:
        import logging
        logging.getLogger(__name__).warning(
            "could not read the type of %s.%s", table, column, exc_info=True)
    return False


def _run_isolated(statements):
    """Run each statement on ONE connection, each inside its own SAVEPOINT.

    Same failure isolation as a transaction-per-statement (a failing statement
    rolls back only to its savepoint, so later ones still run), without paying
    a new connection + round trip per statement. Returns a list of
    (sql, exception) for the failures so callers can decide what to log.
    """
    import logging
    failures = []
    try:
        with engine.connect() as conn:
            for sql in statements:
                try:
                    with conn.begin_nested():
                        conn.execute(text(sql))
                except Exception as e:  # noqa: PERF203 — isolation is the point
                    failures.append((sql, e))
            conn.commit()
    except Exception:
        # Connection-level failure (dropped socket, etc). These statements are
        # all idempotent and re-run on the next boot, so never fail the start.
        logging.getLogger(__name__).warning(
            "Batched migration statements aborted", exc_info=True)
    return failures


def _migrate_scorecard_broadcast_cache():
    """Redraw old photos once for the new base artwork and statistic layout."""
    key = "scorecard_broadcast_v2_photo_cache"
    statements = ["UPDATE match_scorecard_images SET file_id = NULL WHERE file_id IS NOT NULL"]
    done, signature = _migration_signature_matches(key, statements)
    if done:
        return
    try:
        with engine.begin() as conn:
            conn.execute(text(statements[0]))
        _record_migration_signature(key, signature)
    except Exception:
        import logging
        logging.getLogger(__name__).warning("Scorecard photo-cache upgrade deferred", exc_info=True)


def _migrate_add_columns():
    """Add any missing columns in-place. Safe to run every start.

    Columns that already exist are skipped without any SQL (see
    ``_load_existing_columns``), so a warm start costs one schema read rather
    than ~110 network round trips.

    IMPORTANT: each ALTER that *does* run gets its own transaction so a failure
    on one column does NOT abort the whole migration. Without this, Postgres
    rolls back the whole transaction on first error and subsequent columns
    silently never get added.
    """
    existing = _load_existing_columns()
    new_user_cols = {
        "miniapp_economy_next": "TIMESTAMP",
        "vice_captain_roster_id": "INTEGER",
        "matches_played": "INTEGER DEFAULT 0",
        "matches_won": "INTEGER DEFAULT 0",
        "matches_lost": "INTEGER DEFAULT 0",
        "win_streak": "INTEGER DEFAULT 0",
        "best_streak": "INTEGER DEFAULT 0",
        "active_days": "INTEGER DEFAULT 0",
        "last_match_date": "TIMESTAMP",
        "quest_points": "INTEGER DEFAULT 0",
        # Daily allowance of AI matches that may feed quests.
        "bot_quest_matches_today": "INTEGER DEFAULT 0",
        "bot_quest_matches_date": "VARCHAR(10)",
        "is_banned": "BOOLEAN DEFAULT FALSE",
        "ban_reason": "VARCHAR(500)",
        "banned_at": "TIMESTAMP",
        "warning_ban": "BOOLEAN DEFAULT FALSE NOT NULL",
        "tournament_only": "BOOLEAN DEFAULT FALSE NOT NULL",
        "tournament_only_reason": "VARCHAR(500)",
        "tournament_only_at": "TIMESTAMP",
        "tournament_only_by": "BIGINT",
        "tournament_only_fixture_ids_json": "TEXT",
        "tournament_only_starts_at": "TIMESTAMP",
        "last_miniapp_chat_id": "BIGINT",
        "notifications_enabled": "BOOLEAN DEFAULT TRUE",
        "subscription_tier": "VARCHAR(20) DEFAULT 'none'",
        "subscription_expires_at": "TIMESTAMP",
        "subscription_activated_at": "TIMESTAMP",
    }
    new_match_cols = {
        # Third captain for 3-Team Cricket; NULL on every two-sided mode.
        "user3_id": "INTEGER",
        "tournament_season_number": "INTEGER",
        "winner_id": "INTEGER",
        "loser_id": "INTEGER",
        "margin_type": "VARCHAR(20)",
        "margin_value": "INTEGER",
        "result_message_id": "BIGINT",
        "inn1_runs": "INTEGER",
        "inn1_wickets": "INTEGER",
        "inn2_runs": "INTEGER",
        "inn2_wickets": "INTEGER",
        "potm_player_id": "INTEGER",
        "potm_impact": "INTEGER",
        # Mode the match was started in, and how it finished — see
        # services/match_outcome.py.
        "match_type": "VARCHAR(30)",
        "ball_format": "VARCHAR(10)",
        "end_reason": "VARCHAR(30)",
        "ended_by_id": "INTEGER",
    }

    def _try_add(table, col, coltype):
        # Already there? Nothing to do, and — crucially — no round trip.
        if existing is not None and col in existing.get(table, ()):
            return
        # Each attempt is independent — failure on this column doesn't poison others
        for sql in (
            f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {coltype}",
            f"ALTER TABLE {table} ADD COLUMN {col} {coltype}",
        ):
            try:
                with engine.begin() as conn:
                    conn.execute(text(sql))
                if existing is not None:
                    existing.setdefault(table, set()).add(col)
                return  # success
            except Exception:
                continue  # try next form, or just give up

    _try_add("studio_event_enrollments", "match_setup", "JSON")
    _try_add("studio_event_games", "next_pick_at", "TIMESTAMP")
    _try_add("studio_fixtures", "match_number", "INTEGER")
    for table, field, length in (("studio_events", "command_id", 20),
                                 ("studio_competitions", "command_code", 26),
                                 ("studio_fixtures", "telegram_command", 32)):
        _try_add(table, field, f"VARCHAR({length})")
        if existing is None or table in existing:
            with engine.begin() as conn:
                conn.execute(text(f"CREATE UNIQUE INDEX IF NOT EXISTS uq_{table}_{field} ON {table} ({field})"))
    if existing is None or "studio_event_games" in existing:
        with engine.begin() as conn:
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_studio_event_games_next_pick_at "
                              "ON studio_event_games (next_pick_at)"))
    _try_add("game_config", "ai_match_reward_daily_cap", "INTEGER DEFAULT 10 NOT NULL")
    _try_add("activity_log", "operation_id", "VARCHAR(64)")
    _try_add("activity_log", "quest_points_change", "INTEGER DEFAULT 0 NOT NULL")
    _try_add("activity_log", "quest_points_balance_after", "INTEGER")
    _try_add("tournaments", "registration_closes_at", "TIMESTAMP")
    _try_add("user_roster", "sale_locked", "BOOLEAN DEFAULT FALSE NOT NULL")
    _try_add("pack_purchases", "request_id", "VARCHAR(64)")
    _try_add("pack_purchases", "inventory_id", "INTEGER")
    _try_add("pack_purchases", "opening_id", "INTEGER")
    # HitFest 2.0 fact-table columns added after the table first shipped. HitFest
    # tables are otherwise created only by create_all (fresh DBs), so an existing
    # production database that predates these columns needs them ALTERed in. Both
    # are additive with safe defaults; the fact table is re-materialised from
    # committed battle evidence (hitfest_service.backfill) regardless.
    _try_add("hitfest_battles", "progression_pending", "INTEGER DEFAULT 0 NOT NULL")
    _try_add("hitfest_manager_stats", "modified", "INTEGER DEFAULT 0 NOT NULL")   # Topic 35
    _try_add("hitfest_manager_stats", "has_rounds", "INTEGER DEFAULT 1 NOT NULL")  # Topic 44
    if existing is None or "pack_purchases" in existing:
        with engine.begin() as conn:
            conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_pack_order_request "
                              "ON pack_purchases (user_id, request_id)"))

    # Draft clocks and skipped-pick queues survive a restart or upgrade.
    for col, coltype in (
        ("skipped_turns_json", "TEXT"),
        ("pick_minutes", "INTEGER DEFAULT 10"),
        ("pick_deadline_at", "TIMESTAMP"),
        ("paused_seconds_left", "INTEGER"),
        ("started_at", "TIMESTAMP"),
        ("settings_json", "TEXT"),
    ):
        _try_add("franchise_drafts", col, coltype)

    for col, coltype in new_user_cols.items():
        _try_add("users", col, coltype)
    for col, coltype in new_match_cols.items():
        _try_add("matches", col, coltype)
    # Preserve unknown historical balances as NULL; never backfill estimates
    # as though they had been captured when the transaction happened.
    _try_add("activity_log", "coins_balance_after", "INTEGER")
    _try_add("activity_log", "gems_balance_after", "INTEGER")
    _try_add("stats_seasons", "player_duels_json", "TEXT")
    _try_add("stats_seasons", "franchise_results_json", "TEXT")
    _try_add("stats_seasons", "player_match_stats_json", "TEXT")

    # Subscription recurring-drop cooldown timestamps on user_stats.
    _try_add("user_stats", "last_mysterybox", "TIMESTAMP")
    _try_add("user_stats", "last_weekly", "TIMESTAMP")
    _try_add("user_stats", "last_coinchest", "TIMESTAMP")
    _try_add("user_stats", "coinchest_used", "INTEGER DEFAULT 0")

    # Rewarded ads are no longer Adsgram-only — tag each postback with the
    # network that sent it. Legacy rows stay NULL and are read as Adsgram.
    _try_add("adsgram_rewards", "provider", "VARCHAR(20)")
    _try_add("adsgram_rewards", "view_id", "VARCHAR(32)")

    # Giveaways: admin-marked guaranteed winners, set from the Participants tab.
    _try_add("giveaway_entries", "is_priority", "BOOLEAN DEFAULT FALSE")
    _try_add("giveaway_entries", "priority_set_at", "TIMESTAMP")
    # Automatic giveaways (the giveaway_auto_config table comes from create_all).
    _try_add("giveaways", "is_auto", "BOOLEAN DEFAULT FALSE")
    _try_add("giveaways", "auto_winners", "BOOLEAN DEFAULT FALSE")
    _try_add("giveaways", "reminder_sent_at", "TIMESTAMP")

    # Challenge League Tournaments: per-league tournament command + match tagging.
    # (The tournament_* tables themselves are created by create_all above.)
    _try_add("challenge_leagues", "tournament_command", "VARCHAR(60)")
    _try_add("challenge_leagues", "tournament_view_commands_json", "TEXT")
    _try_add("matches", "tournament_id", "INTEGER")
    _try_add("challenge_teams", "broadcast_branding_json", "TEXT")

    _try_add("t20_championships", "playoff_format", "VARCHAR(12) NOT NULL DEFAULT 'none'")
    _try_add("t20_championships", "playoff_deadline", "TIMESTAMP")
    _try_add("t20_championships", "max_matches_per_series", "INTEGER")
    _try_add("t20_championships", "pitch_mode", "VARCHAR(12) NOT NULL DEFAULT 'home'")
    _try_add("t20_championships", "schedule_mode", "VARCHAR(16) NOT NULL DEFAULT 'calendar'")
    _try_add("t20_championships", "league_deadline", "TIMESTAMP")
    _try_add("t20_championship_teams", "home_stadium", "VARCHAR(120)")
    _try_add("t20_championship_teams", "additional_co_owner_ids", "JSON")
    _try_add("t20_championship_series", "semifinal_no", "INTEGER")
    _try_add("t20_championship_fixtures", "random_pitch", "VARCHAR(20)")
    _try_add("t20_championship_fixtures", "last_reminded_at", "TIMESTAMP")

    # League Tournament Structure: league formats, groups, schedule + knockouts.
    # New table ``tournament_groups`` is created by create_all above; these add the
    # new columns on the existing tournament_* tables.
    _try_add("tournaments", "league_format", "VARCHAR(20) DEFAULT 'single_rr'")
    _try_add("tournaments", "league_match_target", "FLOAT")
    _try_add("tournaments", "group_points_mode", "VARCHAR(20) DEFAULT 'separate'")
    _try_add("tournaments", "schedule_generated", "BOOLEAN DEFAULT FALSE")
    _try_add("tournaments", "special_graphics_enabled", "BOOLEAN NOT NULL DEFAULT FALSE")
    _try_add("tournaments", "special_graphics_type", "INTEGER NOT NULL DEFAULT 1")
    _try_add("tournaments", "season_number", f"INTEGER NOT NULL DEFAULT {LEGACY_TOURNAMENT_SEASON}")
    _try_add("tournaments", "knockout_type", "VARCHAR(30)")
    _try_add("tournaments", "knockout_config_json", "TEXT")
    _try_add("tournaments", "knockout_generated", "BOOLEAN DEFAULT FALSE")
    _try_add("tournament_teams", "group_id", "INTEGER")
    _try_add("tournament_stage_memberships", "adjustment_note", "VARCHAR(200)")
    _try_add("tournament_matches", "tournament_stage_id",
             "INTEGER REFERENCES tournament_stages(id) ON DELETE RESTRICT")
    with engine.begin() as conn:
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_tournament_matches_tournament_stage_id "
                          "ON tournament_matches (tournament_stage_id)"))
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_tournament_studio_match_no "
                          "ON tournament_matches (tournament_id, match_no) "
                          "WHERE tournament_stage_id IS NOT NULL"))
    _try_add("tournament_matches", "status", "VARCHAR(20) DEFAULT 'completed'")
    _try_add("tournament_matches", "season_number", "INTEGER")
    _try_add("tournament_matches", "group_id", "INTEGER")
    _try_add("tournament_matches", "round_no", "INTEGER DEFAULT 0")
    _try_add("tournament_matches", "league_phase", "INTEGER")
    _try_add("tournament_matches", "result_type", "VARCHAR(20)")
    _try_add("tournament_matches", "match_no", "INTEGER DEFAULT 0")
    _try_add("tournament_matches", "feeds_winner_to_id", "INTEGER")
    _try_add("tournament_matches", "feeds_loser_to_id", "INTEGER")
    _try_add("tournament_matches", "slot1_label", "VARCHAR(60)")
    _try_add("tournament_matches", "slot2_label", "VARCHAR(60)")

    # Tournament ownership, per-fixture venue and tournament-level overseas
    # rules (the "Challenge League Tournament rules" feature). Every column is
    # nullable or defaulted, so existing tournaments keep their old behaviour
    # until an admin opts in.
    _try_add("tournaments", "min_overseas", "INTEGER")
    _try_add("tournaments", "max_overseas", "INTEGER")
    _try_add("tournaments", "overseas_rule_mode", "VARCHAR(10)")
    if existing is None or "tournaments" in existing:
        with engine.begin() as conn:
            conn.execute(text("""
                UPDATE tournaments
                SET overseas_rule_mode = CASE
                    WHEN min_overseas IS NOT NULL OR max_overseas IS NOT NULL THEN 'custom'
                    ELSE 'inherit' END
                WHERE overseas_rule_mode IS NULL
            """))
    _try_add("tournaments", "enforce_team_owner", "BOOLEAN DEFAULT FALSE")
    _try_add("tournaments", "fixtures_all_at_once", "BOOLEAN DEFAULT FALSE")
    _try_add("tournaments", "fixture_round_window", "INTEGER DEFAULT 1")
    _try_add("tournaments", "fixture_release_mode", "VARCHAR(20) DEFAULT 'rolling'")
    _try_add("tournaments", "fixture_open_through", "INTEGER DEFAULT 0")
    _try_add("tournaments", "fixture_batch_hours", "INTEGER DEFAULT 48")
    _try_add("tournaments", "fixture_next_release_at", "TIMESTAMP")
    _try_add("tournaments", "fixture_initial_round_from", "INTEGER")
    _try_add("tournaments", "fixture_initial_round_to", "INTEGER")
    _try_add("tournaments", "fixture_initial_deadline_at", "TIMESTAMP")
    _try_add("tournaments", "pitch_mode", "VARCHAR(20) DEFAULT 'host'")
    _try_add("tournament_teams", "owner_tg_id", "BIGINT")
    _try_add("tournament_teams", "owner_name", "VARCHAR(120)")
    _try_add("tournament_teams", "co_owner_ids_json", "TEXT")
    _try_add("tournament_teams", "prize_split_json", "TEXT")
    _try_add("tournament_teams", "prize_split_snapshot_json", "TEXT")
    _try_add("tournament_teams", "prize_split_locked_at", "TIMESTAMP")
    _try_add("tournament_teams", "prize_split_reopened_at", "TIMESTAMP")
    # Injury system (the ``tournament_injuries`` table itself comes from
    # create_all above; these are the per-tournament switches).
    _try_add("tournaments", "injuries_enabled", "BOOLEAN DEFAULT FALSE")
    _try_add("tournaments", "injury_chance", "INTEGER DEFAULT 12")
    _try_add("tournaments", "workload_injuries_enabled", "BOOLEAN NOT NULL DEFAULT FALSE")
    _try_add("tournaments", "strict_daily_enabled", "BOOLEAN NOT NULL DEFAULT FALSE")
    _try_add("tournament_strict_days", "decided_by_web", "VARCHAR(150)")
    _try_add("tournament_strict_days", "reminder_sent_at", "TIMESTAMP")
    _try_add("tournament_strict_days", "schedule_sent_at", "TIMESTAMP")
    _try_add("tournament_strict_days", "early_reminder_sent_at", "TIMESTAMP")
    _try_add("tournaments", "injury_max_matches", "INTEGER DEFAULT 3")
    _try_add("tournaments", "mid_match_injury_chance", "INTEGER NOT NULL DEFAULT 5")
    _try_add("tournaments", "match_rounds_per_day", "INTEGER NOT NULL DEFAULT 2")
    _try_add("tournaments", "match_rest_every", "INTEGER NOT NULL DEFAULT 0")
    _try_add("tournaments", "match_carry_days", "INTEGER NOT NULL DEFAULT 1")
    _try_add("tournaments", "match_playoffs_per_day", "INTEGER NOT NULL DEFAULT 1")
    _try_add("tournaments", "match_day_cards", "BOOLEAN NOT NULL DEFAULT TRUE")
    _try_add("tournaments", "match_day_early", "BOOLEAN NOT NULL DEFAULT TRUE")
    _try_add("tournament_match_days", "planned_at", "TIMESTAMP")
    _try_add("tournament_matches", "match_day", "INTEGER")
    _try_add("tournament_matches", "opens_at", "TIMESTAMP")
    _try_add("tournament_strict_days", "target", "INTEGER NOT NULL DEFAULT 1")
    _try_add("tournaments", "injury_gentle", "BOOLEAN NOT NULL DEFAULT FALSE")
    _try_add("tournament_injuries", "served_json", "TEXT")
    _try_add("tournament_teams", "home_pitch", "VARCHAR(20)")
    _try_add("tournament_matches", "pitch_type", "VARCHAR(20)")
    _try_add("tournament_matches", "home_team_id", "INTEGER")
    # A /tsim (deadline) result the two teams may still replay for real.
    _try_add("tournament_matches", "is_simulated", "BOOLEAN DEFAULT FALSE")
    _try_add("tournament_matches", "replay_claimed_at", "TIMESTAMP")
    # A simulated result may swap team1/team2 so the side batting first shows in
    # slot 1; this marks that swap so removing the result restores schedule order.
    _try_add("tournament_matches", "sim_teams_swapped", "BOOLEAN DEFAULT FALSE")
    # Preferred pitches (tournament-wide list or one list per team).
    _try_add("tournaments", "preferred_pitches_json", "TEXT")
    _try_add("tournaments", "preferred_pitch_pct", "INTEGER DEFAULT 80")
    _try_add("tournaments", "preferred_pitch_limit", "INTEGER DEFAULT 4")
    _try_add("tournament_teams", "preferred_pitches_json", "TEXT")
    _try_add("tournament_matches", "venue", "VARCHAR(120)")
    # Round watch, tiebreak, stadiums and prizes (services.tournament_watch).
    _try_add("tournaments", "announce_chat_id", "BIGINT")
    _try_add("tournaments", "news_chat_id", "BIGINT")
    _try_add("tournaments", "round_hours", "INTEGER")
    _try_add("tournaments", "round_deadline_at", "TIMESTAMP")
    _try_add("tournaments", "round_tracked", "INTEGER DEFAULT 0")
    _try_add("tournaments", "round_reminder_stage", "INTEGER DEFAULT 0")
    _try_add("tournaments", "recap_round", "INTEGER DEFAULT 0")
    _try_add("tournaments", "bracket_posted_key", "VARCHAR(80)")
    _try_add("tournaments", "tiebreak", "VARCHAR(10) DEFAULT 'nrr'")
    _try_add("tournaments", "stadiums_json", "TEXT")
    _try_add("tournaments", "playoff_conditions_json", "TEXT")
    _try_add("tournaments", "ceremony_claimed_at", "TIMESTAMP")
    _try_add("tournaments", "channels_json", "TEXT")
    _try_add("tournaments", "best_catch_json", "TEXT")
    _try_add("tournament_matches", "planned_super_overs", "INTEGER NOT NULL DEFAULT 0")
    _try_add("tournament_matches", "planned_winner_team_id", "INTEGER")
    _try_add("tournament_honours", "announced_at", "TIMESTAMP")
    _try_add("tournament_honours", "tournament_team_id", "INTEGER")
    _try_add("tournament_honours", "prize_snapshot_coins", "INTEGER")
    _try_add("tournament_honours", "prize_snapshot_gems", "INTEGER")
    _try_add("tournament_honours", "prize_revision", "INTEGER NOT NULL DEFAULT 0")
    _try_add("tournament_prize_payouts", "revision", "INTEGER NOT NULL DEFAULT 0")
    _try_add("tournament_prize_payouts", "correction_id", "INTEGER")
    _try_add("tournament_prize_payouts", "reversed_at", "TIMESTAMP")
    _try_add("tournament_prize_payouts", "reversal_coins_after", "INTEGER")
    _try_add("tournament_prize_payouts", "reversal_gems_after", "INTEGER")
    _migrate_tournament_prize_corrections()
    _try_add("tournaments", "prizes_json", "TEXT")
    _try_add("tournaments", "awards_given_at", "TIMESTAMP")
    _try_add("tournaments", "awards_announced_at", "TIMESTAMP")
    _try_add("tournament_teams", "home_stadium", "VARCHAR(120)")
    _try_add("tournament_teams", "award_photo_url", "VARCHAR(500)")
    # Public tournament-info command for a league (/iplfixtures & friends).
    _try_add("challenge_leagues", "fixtures_command", "VARCHAR(60)")

    # Lets Play Tournaments: the ``kind`` discriminator on tournaments, and the
    # Telegram-id identity that makes a TournamentTeam a *user* rather than a
    # Challenge League team. Pre-existing rows keep NULL kind, which
    # ``tournament_service`` reads as "challenge".
    _try_add("tournaments", "kind", "VARCHAR(20) DEFAULT 'challenge'")
    _try_add("tournament_teams", "user_tg_id", "BIGINT")

    # Manual points adjustment: a penalty or award an admin applies on top of
    # what the results earned. Kept separate from ``points`` because that column
    # is derived — ``recompute_standings`` rebuilds it from the recorded matches
    # and would wipe any hand-edit, while this is re-applied on every rebuild.
    _try_add("tournament_teams", "points_adjust", "INTEGER DEFAULT 0")
    _try_add("tournament_teams", "points_adjust_note", "VARCHAR(200)")

    # Tournament Dynamics (Team Management System). The new fact tables
    # (tournament_team_dynamics_event, captain_match_performance,
    # captain_decision_review, club_profile, club_ledger) are created by
    # create_all above; these add the per-tournament switch and the derived
    # caches on existing tables. Every column is defaulted so an untouched
    # tournament reads exactly as it did before (dynamics_enabled FALSE).
    _try_add("tournaments", "dynamics_enabled", "BOOLEAN DEFAULT FALSE NOT NULL")
    _try_add("tournaments", "dynamics_strength", "VARCHAR(10) DEFAULT 'light' NOT NULL")
    _try_add("tournaments", "team_sheets_enabled", "BOOLEAN DEFAULT TRUE NOT NULL")
    # Home grounds (the ``tournament_ground_jobs`` table comes from create_all).
    _try_add("tournament_teams", "ground_pitches_json", "TEXT")
    # Clubs and coaches (their three tables come from create_all).
    _try_add("tournament_teams", "club_purse", "BIGINT")
    _try_add("tournament_teams", "coach_wishes_json", "TEXT")
    _try_add("tournament_coach_drafts", "counter_seconds", "INTEGER DEFAULT 20 NOT NULL")
    _try_add("tournament_coach_drafts", "bid_json", "TEXT")
    _try_add("tournament_coach_drafts", "season_purse", "BIGINT")
    _try_add("tournament_coach_drafts", "season_at", "TIMESTAMP")
    _same_purse_for_every_club()
    _try_add("tournament_club_deals", "note", "VARCHAR(40)")
    _try_add("tournament_matches", "ground_slot", "INTEGER")
    _try_add("tournament_matches", "ground_wear", "INTEGER")
    _try_add("tournament_matches", "ground_damp", "BOOLEAN")
    _try_add("tournament_matches", "rivalry", "BOOLEAN")
    _try_add("tournaments", "rivals_json", "TEXT")
    _try_add("tournament_matches", "pitch_shown_at", "TIMESTAMP")
    _try_add("tournament_teams", "morale", "INTEGER DEFAULT 50 NOT NULL")
    _try_add("tournament_teams", "unity", "INTEGER DEFAULT 50 NOT NULL")
    _try_add("tournament_teams", "campaign_momentum", "INTEGER DEFAULT 0 NOT NULL")
    _try_add("tournament_teams", "cpi", "INTEGER DEFAULT 50 NOT NULL")
    _try_add("tournament_teams", "captain_roster_id", "INTEGER")
    _try_add("tournament_teams", "captain_player_id", "INTEGER")

    # Overseas-player rules: league home country + min/max overseas in the XI,
    # and the per-challenge-player overseas flag.
    _try_add("challenge_leagues", "home_country", "VARCHAR(60)")
    _try_add("challenge_leagues", "overseas_rule_mode", "VARCHAR(10) DEFAULT 'custom' NOT NULL")
    _try_add("challenge_leagues", "min_overseas", "INTEGER DEFAULT 0")
    _try_add("challenge_leagues", "max_overseas", "INTEGER DEFAULT 11")
    # Per-league match format: "T20" (20-over) or "The100" (The Hundred, 100 balls).
    _try_add("challenge_leagues", "match_format", "VARCHAR(20) DEFAULT 'T20'")
    _try_add("challenge_players", "is_overseas", "BOOLEAN DEFAULT FALSE")

    # Fantasy league configuration fields added after the original fantasy
    # launch. New eligibility/rule tables are handled by create_all above.
    _try_add("fantasy_leagues", "description", "TEXT")
    _try_add("fantasy_leagues", "broadcast_message", "TEXT")

    # EventMedia: MiniApp display timing and natural-size configuration.
    _try_add("event_media", "duration_ms", "INTEGER DEFAULT 3000")
    _try_add("event_media", "size_mode", "VARCHAR(20) DEFAULT 'original'")
    _try_add("event_media", "original_width", "INTEGER")
    _try_add("event_media", "original_height", "INTEGER")
    _try_add("event_media", "max_mobile_width", "INTEGER DEFAULT 440")
    _try_add("event_media", "media_type", "VARCHAR(10) DEFAULT 'image'")
    _try_add("event_media", "caption", "TEXT")

    # GameConfig: new simulation-tuning columns
    new_gameconfig_cols = {
        "sim_dot_adjust": "FLOAT DEFAULT -10.0",
        "sim_one_adjust": "FLOAT DEFAULT 6.0",
        "sim_two_adjust": "FLOAT DEFAULT 3.0",
        "sim_four_adjust": "FLOAT DEFAULT 0.5",
        "sim_six_adjust": "FLOAT DEFAULT 0.3",
        "sim_wicket_adjust": "FLOAT DEFAULT 0.0",
        "sim_extras_adjust": "FLOAT DEFAULT 0.0",
        "market_min_rating": "INTEGER DEFAULT 87",
        "market_default_slots": "INTEGER DEFAULT 6",
        "market_last_refresh_at": "TIMESTAMP",
        "market_refresh_hour_ist": "INTEGER DEFAULT 0",
        # 24 = the single daily reroll the player market had before it became
        # interval-driven, so an existing install is unchanged by the migration.
        "market_refresh_interval_hours": "INTEGER DEFAULT 24",
        "trait_market_default_slots": "INTEGER DEFAULT 5",
        "trait_market_last_refresh_at": "TIMESTAMP",
        "trait_market_refresh_interval_hours": "INTEGER DEFAULT 24",
        "trait_market_refresh_start_hour_ist": "INTEGER",
        "scorecard_color_inn1": "VARCHAR(9) DEFAULT '#c41e3a'",
        "scorecard_color_inn2": "VARCHAR(9) DEFAULT '#00c9a7'",
        "scorecard_diwali_theme": "BOOLEAN DEFAULT FALSE",
        "scorecard_theme": "VARCHAR(24)",
        "scorecard_text_settings": "TEXT",
        "scorecard_dynamic_flourish": "BOOLEAN DEFAULT FALSE",
        "scorecard_potm_card": "BOOLEAN DEFAULT TRUE",
        "scorecard_potm_card_inline": "BOOLEAN DEFAULT TRUE",
        # Which cards /wpm and /cm post to the lobby chat on completion.
        "wpm_result_cards": "VARCHAR(120) DEFAULT 'summary'",
        "ispl_graphic_card": "BOOLEAN DEFAULT FALSE",
        "threetc_graphic_card": "BOOLEAN DEFAULT TRUE",
        "cipl_graphic_card": "BOOLEAN DEFAULT FALSE",
        "cipl_graphic_chats": "TEXT",
        # Maintenance mode
        "is_maintenance": "BOOLEAN DEFAULT FALSE",
        "maintenance_message": "TEXT",
        "maintenance_until": "TIMESTAMP",
        "maintenance_started_at": "TIMESTAMP",
        "maintenance_bypass_ids": "VARCHAR(500)",
        # Extra reviewers for team logos / CMU News submissions.
        "approval_reviewer_ids": "VARCHAR(500)",
        # Days before the auto-rerolled player market may list a player again.
        "market_repeat_cooldown_days": "INTEGER DEFAULT 4",
        # Telegram IDs allowed to use the Challenge League Tournament command.
        "tournament_allowed_ids": "VARCHAR(500)",
    }
    for col, coltype in new_gameconfig_cols.items():
        _try_add("game_config", col, coltype)

    # Player versions support
    _try_add("players", "parent_player_id", "INTEGER")
    # Optional catalogue gender; existing players remain unset.
    _try_add("players", "gender", "VARCHAR(10)")
    # Persistent generated-card file_id cache (survives restarts; skips re-render)
    _try_add("players", "gen_card_file_id", "VARCHAR(200)")
    # Per-player block on /buypl direct purchase
    _try_add("players", "restricted_from_buypl", "BOOLEAN DEFAULT FALSE")
    # Spin/daily quota system (1 free + N ad uses per 24h cycle)
    _try_add("user_stats", "spin_cycle_started_at", "TIMESTAMP")
    _try_add("user_stats", "spin_free_used", "BOOLEAN DEFAULT FALSE")
    _try_add("user_stats", "spin_ad_count", "INTEGER DEFAULT 0")
    _try_add("user_stats", "daily_cycle_started_at", "TIMESTAMP")
    _try_add("user_stats", "daily_free_used", "BOOLEAN DEFAULT FALSE")
    _try_add("user_stats", "daily_ad_count", "INTEGER DEFAULT 0")
    # Ad slots taken without an ad because the network had no fill
    _try_add("user_stats", "spin_nofill_used", "INTEGER DEFAULT 0")
    _try_add("user_stats", "daily_nofill_used", "INTEGER DEFAULT 0")
    # When the last ad-gated spin/daily was taken — drives the gap between
    # rewarded ads (game_config.ad_reward_gap_minutes).
    _try_add("user_stats", "spin_last_ad_at", "TIMESTAMP")
    _try_add("user_stats", "daily_last_ad_at", "TIMESTAMP")
    # Admin-tunable Mini App quota sizes
    _try_add("game_config", "spin_ad_quota", "INTEGER DEFAULT 5")
    _try_add("game_config", "daily_ad_quota", "INTEGER DEFAULT 5")
    _try_add("game_config", "spin_nofill_grace", "INTEGER DEFAULT 2")
    _try_add("game_config", "ad_reward_gap_minutes", "INTEGER DEFAULT 0")
    # Global gameplay style: preserve the original in-chat bot flow by default.
    _try_add("game_config", "match_style", "VARCHAR(20) DEFAULT 'telegram' NOT NULL")
    _try_add("game_config", "challenge_max_overs", "INTEGER DEFAULT 2 NOT NULL")
    _try_add("game_config", "allow_same_team_challenge", "BOOLEAN DEFAULT FALSE NOT NULL")
    _try_add("game_config", "chemistry_variety_target", "INTEGER DEFAULT 4 NOT NULL")
    _try_add("game_config", "chemistry_variety_versions_json", "TEXT")
    # Challenge Draft (/cdraft) pool. The defaults match the CDRAFT_* env
    # fallbacks, so an existing deployment drafts exactly as it did before the
    # settings were addable. NULL versions means every edition is allowed.
    _try_add("game_config", "cdraft_rating_min", "INTEGER DEFAULT 78 NOT NULL")
    _try_add("game_config", "cdraft_rating_max", "INTEGER DEFAULT 88 NOT NULL")
    _try_add("game_config", "cdraft_versions_json", "TEXT")
    _try_add("game_config", "cdraft_pair_spread", "INTEGER DEFAULT 1 NOT NULL")
    # Rookie mode — the membership gate (services/rookie_gate.py). Defaults to
    # OFF so an existing deployment keeps its open-to-everyone behaviour until
    # an admin turns the gate on from the website.
    _try_add("game_config", "rookie_mode", "BOOLEAN DEFAULT FALSE NOT NULL")
    _try_add("game_config", "rookie_message", "TEXT")
    # Forced Official GC join + retention switches. The gate ships OFF; the
    # onboarding journey and comeback DMs ship ON.
    _try_add("game_config", "force_gc_join", "BOOLEAN DEFAULT FALSE NOT NULL")
    _try_add("game_config", "gc_join_message", "TEXT")
    _try_add("game_config", "onboarding_enabled", "BOOLEAN DEFAULT TRUE NOT NULL")
    _try_add("game_config", "comeback_enabled", "BOOLEAN DEFAULT TRUE NOT NULL")
    _try_add("game_config", "comeback_rewards_json", "TEXT")
    # Player card rendering — alternate admin-uploaded template card style
    _try_add("game_config", "card_style", "VARCHAR(20) DEFAULT 'tier' NOT NULL")
    _try_add("game_config", "card_template_image_path", "VARCHAR(300)")
    _try_add("game_config", "card_template_area_code", "TEXT")
    _try_add("game_config", "card_template_show_portrait", "BOOLEAN DEFAULT TRUE")
    _try_add("game_config", "card_template_font_path", "VARCHAR(300)")
    _try_add("game_config", "card_template_settings", "TEXT")
    # Shared caption for the /CMUshop image gallery
    _try_add("game_config", "cmushop_caption", "TEXT")
    # Telegram channel storage — cache file_ids for player images
    _try_add("player_images", "tg_file_id", "VARCHAR(200)")
    # Referral code + branding (per the invite + branding feature)
    _try_add("users", "referral_code", "VARCHAR(12)")
    _try_add("game_config", "branding_channel_username", "VARCHAR(64)")
    _try_add("game_config", "branding_channel_label", "VARCHAR(80)")
    _try_add("game_config", "branding_group_username", "VARCHAR(64)")
    _try_add("game_config", "branding_group_label", "VARCHAR(80)")
    _try_add("game_config", "branding_tagline", "VARCHAR(200)")
    # Quick Match — separate stat tracking + daily limit (per the
    # "stats not counted, daily limit 5" feature)
    _try_add("users", "quick_matches_played", "INTEGER DEFAULT 0")
    _try_add("users", "quick_matches_won", "INTEGER DEFAULT 0")
    _try_add("users", "quick_matches_lost", "INTEGER DEFAULT 0")
    _try_add("users", "quick_matches_today", "INTEGER DEFAULT 0")
    _try_add("users", "quick_matches_today_date", "VARCHAR(10)")
    _try_add("game_config", "daily_quick_match_limit", "INTEGER DEFAULT 5")
    # /ximage render cooldown (1 hour)
    _try_add("user_stats", "last_ximage", "TIMESTAMP")
    # /sim match-simulation cooldown (4 hours, shared by both sides of a challenge)
    _try_add("user_stats", "last_sim", "TIMESTAMP")
    # Free Pack + cooldown-ready notifications
    _try_add("user_stats", "last_free_pack", "TIMESTAMP")
    _try_add("user_stats", "notified_daily_ready", "BOOLEAN DEFAULT FALSE")
    _try_add("user_stats", "notified_gspin_ready", "BOOLEAN DEFAULT FALSE")
    _try_add("user_stats", "notified_claim_ready", "BOOLEAN DEFAULT FALSE")
    _try_add("user_stats", "notified_free_pack_ready", "BOOLEAN DEFAULT FALSE")
    _try_add("game_config", "free_pack_cooldown_minutes", "INTEGER DEFAULT 60")
    _try_add("game_config", "free_pack_bands_json", "TEXT")
    # Pinned quests (always assigned to every user, e.g. watch N ads daily)
    _try_add("quests", "always_assign", "BOOLEAN DEFAULT FALSE")
    # Login streak ladder
    _try_add("user_stats", "login_streak", "INTEGER DEFAULT 0")
    _try_add("user_stats", "login_best_streak", "INTEGER DEFAULT 0")
    _try_add("user_stats", "last_login_date", "VARCHAR(10)")
    _try_add("user_stats", "login_reward_claimed_date", "VARCHAR(10)")
    # Monthly season
    _try_add("users", "season_points", "INTEGER DEFAULT 0")
    _try_add("users", "season_key", "VARCHAR(7)")
    _try_add("users", "season_wins", "INTEGER DEFAULT 0")
    # Clubs
    _try_add("users", "club_id", "INTEGER")
    _try_add("users", "club_joined_at", "TIMESTAMP")
    _try_add("users", "last_club_leave", "TIMESTAMP")
    # Welcome message toggle per group
    _try_add("bot_chats", "welcome_enabled", "BOOLEAN DEFAULT TRUE")
    # Optional image/document metadata for admin broadcasts
    _try_add("broadcasts", "attachment_type", "VARCHAR(20)")
    _try_add("broadcasts", "attachment_name", "VARCHAR(255)")
    # Official group restriction for buying
    _try_add("game_config", "official_group_id", "BIGINT")
    _try_add("game_config", "official_group_link", "VARCHAR(200)")
    _try_add("game_config", "welcome_message", "TEXT")

    # Pack table additions (versions filtering)
    _try_add("packs", "main_filter_mode", "VARCHAR(10) DEFAULT 'rating'")
    _try_add("packs", "main_versions_json", "VARCHAR(500)")
    # The per-rating odds tables on the pack form write both of these. The
    # bonus column has existed on the model for a long time but nothing ever
    # wrote it, so a database migrated by an early build may not have it.
    _try_add("packs", "main_weights_json", "TEXT")
    _try_add("packs", "bonus_weights_json", "TEXT")
    _try_add("user_quest_progress", "assigned", "BOOLEAN DEFAULT TRUE")
    _try_add("users", "pack_pity_counter", "INTEGER DEFAULT 0")

    # Fantasy league auto-lock time (stored UTC; admin enters IST)
    _try_add("fantasy_leagues", "lock_at", "TIMESTAMP")
    # Generated card Telegram file_id cache — avoids re-uploading unchanged cards
    _try_add("players", "card_file_id", "VARCHAR(200)")

    # Challenge Mode hierarchy/admin UI additions.
    _try_add("challenge_leagues", "same_team_allowed", "BOOLEAN DEFAULT TRUE")
    # /cipl multi — which leagues the Multi League picker offers.
    _try_add("challenge_leagues", "multi_enabled", "BOOLEAN DEFAULT TRUE")
    # /rcpl (Auction League) — which leagues its league picker offers.
    _try_add("challenge_leagues", "auction_enabled", "BOOLEAN DEFAULT TRUE")
    _try_add("challenge_teams", "logo_url", "VARCHAR(500)")
    _try_add("challenge_teams", "primary_color", "VARCHAR(9)")
    _try_add("challenge_teams", "secondary_color", "VARCHAR(9)")
    _try_add("challenge_teams", "is_active", "BOOLEAN DEFAULT TRUE")
    _try_add("challenge_players", "source_player_id", "INTEGER")
    # Custom batting order (/setbo, /sbo, Mini App XI reorder). NULL = the user
    # has never arranged one, so auto-built line-ups sort by batting rating.
    _try_add("users", "batting_order_set_at", "TIMESTAMP")

    # The team crest an admin approved via /setteamlogo. Only an approved logo
    # is here; a pending submission lives in team_logo_requests and changes
    # nothing until it is decided.
    # The Telegram storage channel's copy of a website upload — the tier behind
    # disk and the stored bytes. See services/asset_store.py.
    _try_add("stored_assets", "telegram_file_id", "VARCHAR(200)")

    _try_add("users", "team_logo_asset_key", "VARCHAR(300)")
    _try_add("users", "team_logo_file_id", "VARCHAR(200)")
    _try_add("users", "team_logo_updated_at", "TIMESTAMP")
    # The team's own scorecard colour (/setteamcolour). VARCHAR(9) is the house
    # width for a colour — it fits '#rrggbbaa' — matching challenge_teams above.
    _try_add("users", "team_colour", "VARCHAR(9)")

    # NULL on pre-existing rows means unknown, rather than a fabricated zero.
    # Live seasons can recover these fields from their stored scorecards.
    for _table in ("tournament_player_stats", "stats_season_players"):
        for _field in ("fifties", "hundreds", "ducks", "three_fers", "five_fers",
                       "hattricks", "potm"):
            _try_add(_table, _field, "INTEGER")
        _try_add(_table, "highest_score_not_out", "BOOLEAN")

    # ── Career Player (/cmucareer) ──
    # A career card is a normal players row owned by exactly one user. is_career
    # keeps it out of every shared pool; non_tradable is read dynamically by
    # services/rating_matcher_service to bar it from trades.
    _try_add("players", "is_career", "BOOLEAN DEFAULT FALSE")
    _try_add("players", "career_owner_user_id", "INTEGER")
    _try_add("players", "career_face", "VARCHAR(30)")
    _try_add("players", "non_tradable", "BOOLEAN DEFAULT FALSE")
    for _attr in ("technique", "power", "timing", "footwork", "composure",
                  "pace", "accuracy", "swing", "stamina", "variation"):
        _try_add("players", f"attr_{_attr}", "INTEGER DEFAULT 78")
    # Career weekly-quest streak, judged once per ISO week at quest rollover.
    _try_add("users", "career_weekly_streak", "INTEGER DEFAULT 0")
    _try_add("users", "career_weekly_best_streak", "INTEGER DEFAULT 0")
    _try_add("users", "career_weekly_last_period", "VARCHAR(10)")
    # Retention: DM reachability, last-seen, onboarding journey, comeback
    # nudges. onboarding_started_at stays NULL on existing rows, which is what
    # keeps pre-existing players out of the new-player checklist.
    _try_add("users", "dm_blocked", "BOOLEAN DEFAULT FALSE NOT NULL")
    # Admin "Reset user": the account must /debut again (user_reset_service).
    _try_add("users", "needs_debut", "BOOLEAN DEFAULT FALSE NOT NULL")
    _try_add("users", "last_seen_at", "TIMESTAMP")
    _try_add("users", "onboarding_started_at", "TIMESTAMP")
    _try_add("users", "onboarding_steps", "VARCHAR(300)")
    _try_add("users", "onboarding_done_at", "TIMESTAMP")
    _try_add("users", "comeback_tier", "INTEGER DEFAULT 0 NOT NULL")
    _try_add("users", "comeback_sent_at", "TIMESTAMP")
    _try_add("users", "comeback_claim_tier", "INTEGER")
    # Career-only quests are assigned solely to users who have a career player.
    _try_add("quests", "career_only", "BOOLEAN DEFAULT FALSE")
    # ── Trait rarity ──
    # Rarity drives the market roll odds and the price; base_price is the
    # admin's per-trait override (NULL = derive it from the rarity).
    _try_add("traits", "rarity", "VARCHAR(20) DEFAULT 'common'")
    _try_add("traits", "base_price", "INTEGER")

    _try_add("game_config", "career_quest_gems", "INTEGER DEFAULT 15")
    _try_add("game_config", "career_streak_weeks", "INTEGER DEFAULT 4")
    _try_add("game_config", "career_streak_bonus_gems", "INTEGER DEFAULT 100")

    # ── Career Player name / country changes ──
    # The price ladder is read off career_changes_used, so it has to exist (and
    # be 0) on every card created before this feature shipped — those owners
    # still have their free change. career_free_changes are admin-granted extras.
    _try_add("players", "career_changes_used", "INTEGER DEFAULT 0")
    _try_add("players", "career_free_changes", "INTEGER DEFAULT 0")
    _try_add("game_config", "career_change_price_2", "INTEGER DEFAULT 300")
    _try_add("game_config", "career_change_price_3", "INTEGER DEFAULT 500")
    _try_add("game_config", "career_change_price_step", "INTEGER DEFAULT 250")
    _try_add("game_config", "career_paid_changes_open", "BOOLEAN DEFAULT FALSE")
    _try_add("game_config", "career_custom_names_open", "BOOLEAN DEFAULT TRUE")
    _try_add("game_config", "career_custom_names_need_approval",
             "BOOLEAN DEFAULT TRUE")
    _try_add("game_config", "career_name_blocklist", "TEXT")
    _try_add("game_config", "name_allowlist", "TEXT")

    # ── Elite Signing Bonus (limited-time offer) ──
    # Defaults reproduce the behaviour that shipped hard-coded — on, 96+, 0.1%
    # — so an existing database keeps paying exactly what it paid yesterday
    # until an admin changes it. No window, so it runs until they close it.
    _try_add("game_config", "gem_bonus_enabled", "BOOLEAN DEFAULT TRUE")
    _try_add("game_config", "gem_bonus_min_rating", "INTEGER DEFAULT 96")
    _try_add("game_config", "gem_bonus_bps", "INTEGER DEFAULT 10")
    _try_add("game_config", "gem_bonus_starts_at", "TIMESTAMP")
    _try_add("game_config", "gem_bonus_ends_at", "TIMESTAMP")

    # ── CMU News settings (the news/poll tables come from create_all) ──
    _try_add("game_config", "news_submit_reward_coins", "INTEGER DEFAULT 100")
    _try_add("game_config", "news_auto_publish", "BOOLEAN DEFAULT TRUE")
    _try_add("game_config", "news_auto_kinds", "TEXT")
    _try_add("game_config", "news_auto_announce", "BOOLEAN DEFAULT FALSE")

    # ── Tournament Draft: the auto-pinned latest pick ──
    # The draft tables themselves are created by ``create_all``; these two
    # arrived after that first release, so an existing database needs them
    # added. Pinning defaults to on — a draft group wants the latest pick at
    # the top, and /dpin turns it off.
    _try_add("player_drafts", "pinned_message_id", "BIGINT")
    _try_add("player_drafts", "pin_picks", "BOOLEAN DEFAULT TRUE")

    # ── Tournament Draft: the post-draft trade window (/dtrade) ──
    # ``draft_trades`` and ``draft_squad_edits`` are new tables and are built by
    # ``create_all`` above; this column was added to the existing
    # ``player_drafts``. Open by default — a draft that finished before this
    # shipped should be tradable, and /dtradelock is how an admin closes the
    # window.
    _try_add("player_drafts", "trades_open", "BOOLEAN DEFAULT TRUE")

    # ── Franchise Auction: retention ──
    # The six auction tables are new and ``create_all`` builds them; these
    # columns arrived with phase 2a and land on an ``auction_seasons`` that may
    # already have rows. Every one is nullable or defaulted on purpose, and
    # every reader goes through ``_as_int(..., 0)`` / ``_loads(..., fallback)``,
    # so a season written before retention existed reads as "retention not
    # configured" rather than failing. Note the deliberate absence of a
    # ``retention_enabled`` BOOLEAN: a non-nullable boolean added here reads
    # back NULL-as-falsy on every existing row (the ``trades_open`` lesson
    # above), and ``max_retentions > 0`` carries the same fact for free.
    _try_add("auction_seasons", "min_retentions", "INTEGER DEFAULT 0")
    _try_add("auction_seasons", "retention_max_spend_lakh", "INTEGER")
    _try_add("auction_seasons", "retention_deadline_at", "TIMESTAMP")
    _try_add("auction_seasons", "retention_min_rating", "INTEGER")
    _try_add("auction_seasons", "retention_max_rating", "INTEGER")
    _try_add("auction_seasons", "retention_categories_json", "TEXT")
    _try_add("auction_seasons", "retention_price_rules_json", "TEXT")
    # Which ChallengeLeague this season follows. The retention picker needs it
    # before any lot exists, so it cannot be inferred from the lots themselves.
    _try_add("auction_seasons", "previous_league_id", "INTEGER")
    # Dynamic retention. All nullable: NULL mode reads as ``classic``, and
    # NULL slots / rules read as the presets, so an old season is unchanged.
    _try_add("auction_seasons", "retention_ranges_json", "TEXT")
    _try_add("auction_seasons", "retention_range_max_total", "INTEGER")
    _try_add("auction_seasons", "draft_ranges_json", "TEXT")
    _try_add("auction_seasons", "draft_order_json", "TEXT")
    _try_add("auction_seasons", "draft_pick_seconds", "INTEGER DEFAULT 0")
    _try_add("auction_seasons", "draft_timeout_action", "VARCHAR(12) DEFAULT 'pause'")
    _try_add("auction_seasons", "draft_pick_deadline_at", "TIMESTAMP")
    _try_add("auction_seasons", "draft_clock_turn", "VARCHAR(48)")
    _try_add("auction_seasons", "draft_clock_paused", "INTEGER DEFAULT 0")
    _try_add("auction_seasons", "draft_clock_revision", "INTEGER DEFAULT 0")
    _try_add("auction_seasons", "draft_announced_event_id", "INTEGER DEFAULT 0")
    _try_add("auction_franchises", "draft_shortlist_json", "TEXT")
    _try_add("auction_franchises", "retention_finalized_at", "TIMESTAMP")
    # Team Managers have only their assigned franchise's rights. Existing
    # rows remain unconfigured; no manager authority is inferred or granted.
    _try_add("auction_franchises", "team_manager_ids_json", "TEXT")
    _try_add("auction_seasons", "retention_mode", "VARCHAR(12)")
    _try_add("auction_seasons", "retention_slots_json", "TEXT")
    _try_add("auction_seasons", "retention_rules_json", "TEXT")
    _try_add("auction_lots", "retention_slot", "VARCHAR(24)")
    # True once an admin has hand-set a lot's base price. The bulk base-price
    # recalculation preserves an overridden lot by default. Legacy rows default
    # False — nothing was overridden before the column existed.
    _try_add("auction_lots", "base_price_overridden", "BOOLEAN DEFAULT FALSE NOT NULL")
    # Last season's team, tied by id — survives a franchise being renamed.
    _try_add("auction_franchises", "previous_team_id", "INTEGER")

    # ── Franchise Auction: Right To Match ──
    # Phase 2b. ``rtm_enabled`` shipped WITH auction_seasons, so every row
    # already has a real value for it — the NULL-reads-falsy trap does not
    # apply there. These are all defaulted integers for the same reason it
    # would if they were booleans.
    _try_add("auction_seasons", "rtm_per_team", "INTEGER DEFAULT 0")
    _try_add("auction_seasons", "rtm_window_seconds", "INTEGER DEFAULT 30")
    _try_add("auction_seasons", "rtm_extra_lakh", "INTEGER DEFAULT 0")
    _try_add("auction_lots", "rtm_stage", "VARCHAR(16)")
    _try_add("auction_lots", "rtm_base_bid_lakh", "INTEGER")

    # ── Franchise Auction: one season following another ──
    # ``previous_season_id`` is where the RULES came from; ``previous_league_id``
    # above is where last season's SQUADS live. A season cloned from another has
    # both; one linked to a league by hand has only the second.
    # ``carried_from_id`` is the link that survives a franchise being renamed
    # between seasons, which the team-name match it replaces does not.
    _try_add("auction_seasons", "previous_season_id", "INTEGER")
    _try_add("auction_franchises", "carried_from_id", "INTEGER")

    # ── Franchise Auction: expansion teams ──
    # A side joining a league that already exists has no previous squad, so it
    # retains nobody. These let it sign a few players before the auction opens
    # instead — the IPL 2022 rule for Gujarat and Lucknow. Defaulted integers,
    # 0 meaning "no expansion draft", which is what most seasons want.
    _try_add("auction_seasons", "expansion_picks", "INTEGER DEFAULT 0")
    _try_add("auction_franchises", "draft_picks_total", "INTEGER DEFAULT 0")
    _try_add("auction_franchises", "draft_picks_used", "INTEGER DEFAULT 0")

    # ── Franchise Auction: a fresh pinned board per lot, and the automatic
    # accelerated round ── Integers, not booleans, for the NULL-reads-falsy
    # reason above; an existing season picks the accelerated round up ON.
    _try_add("auction_seasons", "board_lot_id", "INTEGER")
    _try_add("auction_seasons", "auto_accelerated", "INTEGER DEFAULT 1")
    _try_add("auction_seasons", "accelerated_done", "INTEGER DEFAULT 0")

    # ── Franchise Auction: the other end of the role rule ──
    # ``role_minimums_json`` shipped with auction_seasons; the ceiling did not.
    # NULL reads back as "no ceiling on any role", which is exactly how every
    # season written before this behaved, so there is nothing to backfill.
    _try_add("auction_seasons", "role_maximums_json", "TEXT")
    _try_add("auction_seasons", "min_overseas", "INTEGER DEFAULT 0")

    # ── Rating rules: "at least N players rated X or lower" ──
    # NULL is "no rating rule" on both tables, so nothing to backfill.
    _try_add("auction_seasons", "rating_rules_json", "TEXT")
    _try_add("tournaments", "rating_rules_json", "TEXT")
    # Past seasons "Total Season Stats" adds up (services/season_archive.py).
    _try_add("tournaments", "linked_seasons_json", "TEXT")

    # ── Franchise Auction: the hammer countdown, and /arestart ──
    # An integer defaulted to 3 so a running auction picks the countdown up;
    # the opening order is NULL until the next /astart, and /arestart falls
    # back to the current queue order without it.
    _try_add("auction_seasons", "countdown_seconds", "INTEGER DEFAULT 3")

    # ── Auction Intelligence (additive, flag-gated) ──
    # Per-auction module switches as one JSON object; NULL = every module OFF,
    # so an existing season is unchanged. The master switch is a Boolean on
    # game_config defaulting TRUE (framework available; modules still off per
    # auction). Both read-only to existing code until a module is enabled.
    _try_add("auction_seasons", "intel_flags_json", "TEXT")
    _try_add("auction_seasons", "featured_seasons_json", "TEXT")
    _try_add("game_config", "auction_intel_enabled", "BOOLEAN DEFAULT TRUE NOT NULL")
    _try_add("auction_seasons", "opening_order_json", "TEXT")
    # The quiet gap after every bid (see AuctionLot.last_bid_at). Off by
    # default — see the one-shot below and auction_service.bid_gap_seconds.
    _try_add("auction_seasons", "bid_gap_seconds", "INTEGER DEFAULT 0")
    _try_add("auction_lots", "last_bid_at", "TIMESTAMP")
    # The staged lot clock (/atimer 60 40 20 10 5). 0 = the classic clock, so
    # every season that exists keeps running exactly as it did.
    _try_add("auction_seasons", "reset_seconds", "INTEGER DEFAULT 0")
    _try_add("auction_seasons", "warn1_seconds", "INTEGER DEFAULT 0")
    _try_add("auction_seasons", "warn2_seconds", "INTEGER DEFAULT 0")

    # ── Franchise Auction: focus mode ──
    # While an auction is live or paused its group answers auction commands and
    # nothing else (``services/auction_focus.py``). An integer defaulted to 1
    # for the NULL-reads-falsy reason above, so an auction already running when
    # this ships picks the lock up ON — which is the behaviour every room that
    # has run one asked for. ``/afocus off`` is how a room opts out.
    _try_add("auction_seasons", "focus_mode", "INTEGER DEFAULT 1")

    # ── Franchise Auction: direct bids ──
    # Whether ``/bid 12`` (naming your own number) is allowed, or only the next
    # minimum and the board's buttons. Defaulted to 1 for the reason above: an
    # auction that has always allowed jump bids must keep allowing them.
    _try_add("auction_seasons", "direct_bids", "INTEGER DEFAULT 1")

    # ── Franchise Auction: trades ──
    # ``auction_trades`` and ``auction_trade_block`` are new tables built by
    # ``create_all``. The window is OPEN by default (1, for the NULL-reads-
    # falsy reason above); every rule beyond it lives in the JSON column and
    # is defaulted on read.
    _try_add("auction_seasons", "trades_open", "INTEGER DEFAULT 1")
    _try_add("auction_seasons", "trade_rules_json", "TEXT")
    _try_add("auction_seasons", "trade_deadline_at", "TIMESTAMP")
    _try_add("auction_seasons", "trade_deadline_matches", "INTEGER")

    # ── Auction League: Hall of Fame ──
    # Filled when a season finishes, so /alhof ranks careers without reading
    # every save's JSON. NULL on seasons still running (and on older rows).
    _try_add("auction_league_saves", "reward_paid_at", "TIMESTAMP")
    for col, coltype in (("season_no", "INTEGER"), ("finish", "VARCHAR(20)"),
                         ("champion_team", "VARCHAR(120)"), ("completed_at", "TIMESTAMP"),
                         ("wins", "INTEGER"), ("played", "INTEGER"),
                         ("top_buy_name", "VARCHAR(120)"), ("top_buy_lakh", "INTEGER")):
        _try_add("auction_league_saves", col, coltype)

    # Backfill/normalize for Postgres + SQLite: ensure non-null and true by
    # default. All of these share one connection (savepoint per statement) so
    # they stay independently fault-tolerant without a round trip each.
    backfill_sql = [
        # Normalize the legacy milestone key so it remains editable in the dashboard.
        "UPDATE event_media SET event_key = 'century' WHERE event_key = 'hundred'",
        "UPDATE user_quest_progress SET assigned = TRUE WHERE assigned IS NULL",
        # trades_open is non-nullable in the model and a NULL reads back falsy —
        # which would quietly close the /dtrade window on every draft that
        # existed before the column did.
        "UPDATE player_drafts SET trades_open = TRUE WHERE trades_open IS NULL",
        "ALTER TABLE user_quest_progress ALTER COLUMN assigned SET DEFAULT TRUE",
        "ALTER TABLE user_quest_progress ALTER COLUMN assigned SET NOT NULL",
        # match_format is non-nullable in the model; backfill legacy NULLs and
        # enforce the NOT NULL invariant on already-migrated databases too.
        "UPDATE challenge_leagues SET match_format = 'T20' WHERE match_format IS NULL",
        "ALTER TABLE challenge_leagues ALTER COLUMN match_format SET DEFAULT 'T20'",
        "ALTER TABLE challenge_leagues ALTER COLUMN match_format SET NOT NULL",
        # Telegram ids outgrew INTEGER — widen the legacy column so adsgram
        # postbacks stop failing with "integer out of range".
        "ALTER TABLE adsgram_rewards ALTER COLUMN telegram_id TYPE BIGINT",
        # Lucky Card weights are entered as percentages on the website and go
        # down to 0.00001, so an INTEGER column would round every fine-grained
        # probability to a whole number.
        "ALTER TABLE gspin_rewards ALTER COLUMN weight TYPE DOUBLE PRECISION",
        # Pack odds are entered the same way, one weight per rating. A 50-100
        # band at five decimals each runs past VARCHAR(500), and a truncated
        # weight list parses as nothing — which reads back as "uniform", so a
        # carefully tuned pack would pay flat odds with no error anywhere.
        "ALTER TABLE packs ALTER COLUMN main_weights_json TYPE TEXT",
        "ALTER TABLE packs ALTER COLUMN bonus_weights_json TYPE TEXT",
        # Career Player flags are non-nullable in the model. ADD COLUMN with a
        # DEFAULT already backfills existing rows, but a database migrated by an
        # earlier build may still hold NULLs — normalise them so the "is this a
        # career card?" checks never see NULL.
        "UPDATE players SET is_career = FALSE WHERE is_career IS NULL",
        # Fixtures settled by /tsim before is_simulated existed carry the mark
        # only in their result text. A replayed one has lost that text, so this
        # never re-flags a real result.
        "UPDATE tournament_matches SET is_simulated = FALSE WHERE is_simulated IS NULL",
        "UPDATE tournament_matches SET is_simulated = TRUE WHERE status = 'completed' "
        "AND match_id IS NULL AND result_text LIKE '%(simulated)' "
        "AND is_simulated = FALSE",
        "UPDATE tournament_matches SET sim_teams_swapped = FALSE WHERE sim_teams_swapped IS NULL",
        "UPDATE players SET non_tradable = FALSE WHERE non_tradable IS NULL",
        # ``is_active`` is nullable in the model with a default of True, so a row
        # inserted around the ORM holds NULL — and ``is_active == True`` does not
        # match NULL, which quietly hid those cards from every query that filters
        # on it (the auction's pool builder among them). The readers tolerate
        # NULL now; this makes the data say what it means as well.
        "UPDATE players SET is_active = TRUE WHERE is_active IS NULL",
        "UPDATE quests SET career_only = FALSE WHERE career_only IS NULL",
        "UPDATE users SET career_weekly_streak = 0 WHERE career_weekly_streak IS NULL",
        "UPDATE users SET career_weekly_best_streak = 0 "
        "WHERE career_weekly_best_streak IS NULL",
        # The change counters are non-nullable in the model and are read as
        # numbers by the price ladder — a NULL here would price the free change
        # as a crash rather than as free.
        "UPDATE players SET career_changes_used = 0 "
        "WHERE career_changes_used IS NULL",
        "UPDATE players SET career_free_changes = 0 "
        "WHERE career_free_changes IS NULL",
        # Focus mode is non-nullable in the model and a NULL reads back falsy,
        # which would silently unlock every auction group that existed before
        # the column did. ``auction_focus.focus_mode_on`` tolerates NULL as ON
        # for the same reason; this makes the data say it too.
        "UPDATE auction_seasons SET focus_mode = 1 WHERE focus_mode IS NULL",
        "UPDATE auction_seasons SET direct_bids = 1 WHERE direct_bids IS NULL",
    ]
    # ─────────────────────────────────────────────────────────────
    _migrate_scorecard_broadcast_cache()

    # The summary card was redrawn as the light poster, and the saved
    # Scorecard Designer nudges for it are pixel offsets tuned to the old dark
    # layout. Replayed against the new geometry they shove text into the wrong
    # places, which reads as a rendering bug rather than as a stale setting.
    # Clear just the "summary" section once; batting and bowling are untouched.
    _summary_reset_key = "scorecard_summary_text_reset_light_poster"
    _done, _sig = _migration_signature_matches(_summary_reset_key, [_summary_reset_key])
    if not _done:
        try:
            import json as _json
            with engine.connect() as conn:
                rows = conn.execute(text(
                    "SELECT id, scorecard_text_settings FROM game_config "
                    "WHERE scorecard_text_settings IS NOT NULL")).fetchall()
                for row_id, raw in rows:
                    try:
                        data = _json.loads(raw) if isinstance(raw, str) else raw
                    except Exception:
                        continue
                    if not isinstance(data, dict) or "summary" not in data:
                        continue
                    data.pop("summary", None)
                    conn.execute(
                        text("UPDATE game_config SET scorecard_text_settings = :v "
                             "WHERE id = :i"),
                        {"v": _json.dumps(data), "i": row_id})
                conn.commit()
            _record_migration_signature(_summary_reset_key, _sig)
        except Exception:
            # The card still renders on its own defaults; never fail the boot.
            log.warning("summary text-settings reset skipped", exc_info=True)

    # ─────────────────────────────────────────────────────────────
    # Franchise Auction: the room-wide quiet gap after a bid is now OFF by
    # default, so many franchises can bid on the same player at once (spam is
    # stopped per person by services/auction_antispam instead). Seasons still
    # running on the old untouched default of 3 are moved to 0 exactly once;
    # an admin who wants the gap back sets it again with /abidgap.
    _gap_sql = ["UPDATE auction_seasons SET bid_gap_seconds = 0 "
                "WHERE bid_gap_seconds = 3 "
                "AND status IN ('setup', 'live', 'paused')"]
    _gap_done, _gap_sig = _migration_signature_matches(
        "auction_bid_gap_default_off", _gap_sql)
    if not _gap_done:
        if not _run_isolated(_gap_sql):
            _record_migration_signature("auction_bid_gap_default_off", _gap_sig)

    done, sig = _migration_signature_matches("backfill", backfill_sql)
    if not done:
        # SQLite and older schemas may not support ALTER COLUMN forms; safe to
        # ignore those failures (and to keep retrying them on later boots).
        if not _run_isolated(backfill_sql):
            _record_migration_signature("backfill", sig)

    # ─────────────────────────────────────────────────────────────
    # Turn off the hour between rewarded ads on databases that already
    # shipped with it. The column arrived defaulting to 60, which meant a
    # player who watched a full ad was answered "next ad spin in 59m" — the
    # ad was banked, but the experience is exactly "watched an ad, got
    # nothing", and it is the loudest complaint the Mini App has had.
    #
    # Deliberately narrow: only rows still sitting on the shipped 60 are
    # moved. Any other value is an admin's own choice and is left alone.
    # Keyed separately from the backfill batch so it stays a one-shot — the
    # marker is recorded on success and this never runs again, so an admin
    # who sets it back to 60 tomorrow keeps it.
    # ─────────────────────────────────────────────────────────────
    ad_gap_sql = [
        "UPDATE game_config SET ad_reward_gap_minutes = 0 "
        "WHERE ad_reward_gap_minutes = 60",
    ]
    done, sig = _migration_signature_matches("ad_gap_off", ad_gap_sql)
    if not done:
        if not _run_isolated(ad_gap_sql):
            _record_migration_signature("ad_gap_off", sig)

    # ─────────────────────────────────────────────────────────────
    # Both shared markets now carry unlimited stock: quantity 0 means "never
    # sells out" (services.global_market.is_unlimited). Fresh listings are
    # written that way, but a live market is full of rows from the old scheme —
    # one copy per player card, ten per trait — and those would keep selling out
    # under the new rules. Convert them once.
    #
    # A trait row already at its ten-copy cap is included on purpose: it was
    # only ever capped because stock existed, and leaving it sold out would keep
    # a listing on the shelf that nobody can buy.
    #
    # Rarity is backfilled in the same pass so rows that predate the column read
    # as Common rather than NULL, which is what the pricing helpers assume.
    # Keyed as a one-shot: an admin who deliberately sets a limited run tomorrow
    # keeps it.
    # ─────────────────────────────────────────────────────────────
    unlimited_stock_sql = [
        "UPDATE global_player_market SET quantity = 0 WHERE quantity > 0",
        "UPDATE global_trait_market SET quantity = 0 WHERE quantity > 0",
        "UPDATE traits SET rarity = 'common' WHERE rarity IS NULL OR rarity = ''",
    ]
    done, sig = _migration_signature_matches("market_unlimited_stock",
                                             unlimited_stock_sql)
    if not done:
        if not _run_isolated(unlimited_stock_sql):
            _record_migration_signature("market_unlimited_stock", sig)

    # ─────────────────────────────────────────────────────────────
    # /claim pays no coins. The card you pull IS the reward — that has been
    # the intent since the economy rebalance (config.CLAIM_COINS = 0, and the
    # fresh-install seed below writes coin_amount=0), but databases seeded
    # before it still hold the original 500 and keep printing
    # "+500 Coin Added" on every pull. migrate_economy_rebalance.py fixes that
    # too; this does it without anyone having to remember to run a script.
    #
    # Deliberately narrow, and keyed separately so it stays a one-shot: only a
    # row still sitting on the shipped 500 is cleared, and once the marker is
    # recorded an admin who sets claim coins back keeps them.
    # ─────────────────────────────────────────────────────────────
    claim_coins_sql = [
        "UPDATE command_rewards SET coin_amount = 0 "
        "WHERE command_key = 'claim' AND coin_amount = 500",
    ]
    done, sig = _migration_signature_matches("claim_coins_off", claim_coins_sql)
    if not done:
        if not _run_isolated(claim_coins_sql):
            _record_migration_signature("claim_coins_off", sig)

    # ─────────────────────────────────────────────────────────────
    # Lucky Card weights are now shown and edited as percentages on the
    # website. Older databases hold the original relative weights (the seed
    # used 580/240/130/42/8 for what were meant to be 58/24/13/4.2/0.8), which
    # would read as "580%" and fail the 0-100 form validation on the next edit.
    #
    # Rescaling the column so it sums to 100 changes NO probability — the wheel
    # only ever uses each weight's share of the total — it just makes the stored
    # number mean what the page says it means. Idempotent by construction: a
    # column that already sums to 100 is multiplied by 1.
    #
    # Disabled rows are rescaled by the same factor on purpose. They are not in
    # the sum, but they are still on the old scale, and leaving them there would
    # give a wrong share the moment one is switched back on.
    #
    # Guarded on the column actually being floating point. The widening ALTER is
    # in the backfill batch above, where _run_isolated swallows its failure —
    # SQLite rejects ALTER COLUMN outright. Rescaling an INTEGER column would
    # truncate 4.2 to 4 and 0.8 to 1, and the one-shot marker would make that
    # permanent, so skip and retry on a later boot instead.
    # ─────────────────────────────────────────────────────────────
    if _column_is_floating("gspin_rewards", "weight"):
        lucky_card_sql = [
            "UPDATE gspin_rewards SET weight = weight * 100.0 / "
            "(SELECT SUM(weight) FROM gspin_rewards WHERE enabled) "
            "WHERE (SELECT SUM(weight) FROM gspin_rewards WHERE enabled) > 0",
        ]
        done, sig = _migration_signature_matches("lucky_card_pct", lucky_card_sql)
        if not done:
            if not _run_isolated(lucky_card_sql):
                _record_migration_signature("lucky_card_pct", sig)

    # ─────────────────────────────────────────────────────────────
    # Player versioning: name was originally UNIQUE, but with versions
    # multiple rows legitimately share a name (one base + N variants).
    # Migration:
    #   1. Drop any unique index/constraint on players.name
    #   2. Recreate ix_players_name as a non-unique index
    #   3. Ensure (name, version) is unique so we don't dup-create variants
    # Best-effort across Postgres + SQLite. Each statement wrapped in its
    # own transaction so a failure doesn't poison the rest.
    # ─────────────────────────────────────────────────────────────
    migration_sql = [
        # Postgres: drop any legacy named unique constraints
        "ALTER TABLE players DROP CONSTRAINT IF EXISTS players_name_key",
        "ALTER TABLE players DROP CONSTRAINT IF EXISTS uq_players_name",
        # Drop the unique index variant (this is what the error message references)
        "DROP INDEX IF EXISTS ix_players_name",
        # Recreate as a NON-UNIQUE index (kept for query performance on name lookups)
        "CREATE INDEX IF NOT EXISTS ix_players_name ON players (name)",
        # Composite unique on (name, version) — prevents creating two
        # 'Abhishek Sharma' rows with version='IPL 2026' but allows
        # one with version='Base card' and one with version='IPL 2026'.
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_players_name_version "
        "ON players (name, version)",
        # Unique referral code per user (added via migration so we need the
        # index here; existing rows with NULL are OK — NULLs don't conflict)
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_referral_code "
        "ON users (referral_code)",
        # One career card per user. services.career_service.create_career_player
        # checks for an existing card first, but two concurrent /cmucareer taps
        # can both pass that check and both commit — this partial index is what
        # actually stops the second one, and the IntegrityError it raises is
        # converted back into the ordinary "you already have one" reply.
        # Partial so the catalogue rows (is_career FALSE, owner NULL) stay out.
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_players_career_owner "
        "ON players (career_owner_user_id) WHERE is_career",
    ]
    done, sig = _migration_signature_matches("player_name_indexes", migration_sql)
    if not done:
        failures = _run_isolated(migration_sql)
        if not failures:
            _record_migration_signature("player_name_indexes", sig)
        for sql, e in failures:
            # SQLite doesn't support ALTER TABLE DROP CONSTRAINT — that's expected,
            # don't spam the log. Only log unexpected errors.
            err = str(e).lower()
            if "drop constraint" in err or "syntax error" in err:
                continue
            import logging
            logging.getLogger(__name__).warning(
                f"migration step skipped ({sql[:60]}…): {e}"
            )

    # ─────────────────────────────────────────────────────────────
    # /gstats reads every owner's rows for one card, so it filters
    # player_game_stats on player_id alone. The table's existing composite
    # index leads with user_id and cannot serve that predicate, and
    # create_all() never adds an index to a table that already exists — so the
    # index has to be created here or the command scans the whole table.
    # ─────────────────────────────────────────────────────────────
    pgs_index_sql = [
        "CREATE INDEX IF NOT EXISTS ix_pgs_player "
        "ON player_game_stats (player_id)",
    ]
    done, sig = _migration_signature_matches("pgs_player_index", pgs_index_sql)
    if not done:
        failures = _run_isolated(pgs_index_sql)
        if not failures:
            _record_migration_signature("pgs_player_index", sig)
        for sql, e in failures:
            import logging
            logging.getLogger(__name__).warning(
                f"migration step skipped ({sql[:60]}…): {e}")

    # ─────────────────────────────────────────────────────────────
    # The admin Live Matches page filters completed matches by end reason and
    # mode. Both columns were added to an existing table, and create_all()
    # never adds an index to a table that already exists, so the __table_args__
    # entries on Match only cover fresh installs — the filters would scan
    # otherwise.
    # ─────────────────────────────────────────────────────────────
    match_outcome_index_sql = [
        "CREATE INDEX IF NOT EXISTS ix_matches_end_reason "
        "ON matches (end_reason)",
        "CREATE INDEX IF NOT EXISTS ix_matches_match_type "
        "ON matches (match_type)",
    ]
    done, sig = _migration_signature_matches("match_outcome_indexes",
                                             match_outcome_index_sql)
    if not done:
        failures = _run_isolated(match_outcome_index_sql)
        if not failures:
            _record_migration_signature("match_outcome_indexes", sig)
        for sql, e in failures:
            import logging
            logging.getLogger(__name__).warning(
                f"migration step skipped ({sql[:60]}…): {e}")

    # ─────────────────────────────────────────────────────────────
    # Lets Play Tournaments: one participating row per (tournament, Telegram id).
    # ``user_tg_id`` was added to an existing table, so the TournamentTeam
    # __table_args__ index only covers fresh installs — without this, an existing
    # database would let the same user be added to a tournament twice.
    # ─────────────────────────────────────────────────────────────
    lp_tournament_index_sql = [
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_tournament_team_user_unique "
        "ON tournament_teams (tournament_id, user_tg_id)",
        "CREATE INDEX IF NOT EXISTS ix_tournaments_kind ON tournaments (kind)",
    ]
    done, sig = _migration_signature_matches("lp_tournament_indexes",
                                             lp_tournament_index_sql)
    if not done:
        failures = _run_isolated(lp_tournament_index_sql)
        if not failures:
            _record_migration_signature("lp_tournament_indexes", sig)
        for sql, e in failures:
            import logging
            logging.getLogger(__name__).warning(
                f"migration step skipped ({sql[:60]}…): {e}")

    # ─────────────────────────────────────────────────────────────
    # Tournament team ownership: the owner lookup runs on every tournament
    # team-pick, so the column added above needs its index on existing
    # databases too (the model's ``index=True`` only covers fresh installs).
    # ─────────────────────────────────────────────────────────────
    tournament_owner_index_sql = [
        "CREATE INDEX IF NOT EXISTS ix_tournament_teams_owner_tg_id "
        "ON tournament_teams (owner_tg_id)",
        "CREATE INDEX IF NOT EXISTS ix_challenge_leagues_fixtures_command "
        "ON challenge_leagues (fixtures_command)",
    ]
    done, sig = _migration_signature_matches("tournament_owner_indexes",
                                             tournament_owner_index_sql)
    if not done:
        failures = _run_isolated(tournament_owner_index_sql)
        if not failures:
            _record_migration_signature("tournament_owner_indexes", sig)
        for sql, e in failures:
            import logging
            logging.getLogger(__name__).warning(
                f"migration step skipped ({sql[:60]}…): {e}")

    # Seed default packs (idempotent)
    try:
        from services.pack_service import seed_default_packs
        sess = SessionLocal()
        try:
            n = seed_default_packs(sess)
            sess.commit()
            if n:
                import logging
                logging.getLogger(__name__).info(f"Seeded {n} default packs")
        except Exception:
            sess.rollback()
        finally:
            sess.close()
    except Exception:
        import logging
        logging.getLogger(__name__).warning("Pack seed skipped (non-fatal)")

    # Seed the pinned "Watch ads" daily quest (idempotent by event_key)
    try:
        from models import Quest
        sess = SessionLocal()
        try:
            existing = (sess.query(Quest)
                        .filter(Quest.event_key == "ad_watched",
                                Quest.quest_type == "daily").first())
            if not existing:
                sess.add(Quest(
                    name="Ad Enthusiast",
                    description="Watch 5 ads today",
                    quest_type="daily",
                    event_key="ad_watched",
                    target_count=5,
                    reward_points=10,
                    reward_coins=1000,
                    reward_gems=0,
                    is_active=True,
                    emoji="📺",
                    sort_order=1,
                    always_assign=True,  # given to every user daily
                ))
                sess.commit()
                import logging
                logging.getLogger(__name__).info("Seeded pinned 'Watch ads' daily quest")
        except Exception:
            sess.rollback()
        finally:
            sess.close()
    except Exception:
        import logging
        logging.getLogger(__name__).warning("Ad quest seed skipped (non-fatal)")

    # (The fantasy_* tables are registered on Base.metadata via the model
    # imports in init_db, so the create_all up there already builds them. The
    # separate create_all that used to live here was a no-op that still cost a
    # schema reflection round trip on every boot.)

    # Seed default GSpin rewards (idempotent — only if table is empty)
    try:
        from models import GSpinReward
        sess = SessionLocal()
        try:
            if sess.query(GSpinReward).count() == 0:
                # Weights ARE the percentages the website shows, so they sum
                # to 100 (they mirror the legacy config: 58/24/13/4.2/0.8).
                defaults = [
                    dict(label="Coin Stash", emoji="🟥", color="C41E3A", weight=58.0,
                         sort_order=10, reward_type="coins",
                         amount_min=1500, amount_max=3000),
                    dict(label="Common Pull", emoji="🟨", color="FFD93D", weight=24.0,
                         sort_order=20, reward_type="player",
                         player_rating_min=65, player_rating_max=78),
                    dict(label="Gem Drop", emoji="🟦", color="2196F3", weight=13.0,
                         sort_order=30, reward_type="gems",
                         amount_min=3, amount_max=150),
                    dict(label="Rare Pull", emoji="🟩", color="2ECC71", weight=4.2,
                         sort_order=40, reward_type="player",
                         player_rating_min=79, player_rating_max=84),
                    dict(label="Epic Pull", emoji="⭐", color="9B59B6", weight=0.8,
                         sort_order=50, reward_type="player",
                         player_rating_min=85, player_rating_max=90),
                ]
                for d in defaults:
                    sess.add(GSpinReward(**d))
                sess.commit()
                import logging
                logging.getLogger(__name__).info(f"Seeded {len(defaults)} gspin rewards")
        except Exception:
            sess.rollback()
        finally:
            sess.close()
    except Exception:
        import logging
        logging.getLogger(__name__).warning("GSpin reward seed skipped (non-fatal)")

    # Seed default BotCommand + CommandReward rows (idempotent)
    try:
        from models import BotCommand, CommandReward
        sess = SessionLocal()
        try:
            # Default command catalog
            defaults = [
                # (key, name, aliases, description, category, cooldown, sort, rewards-dict)
                ("debut", "/debut", "d",
                 "Sign up for the league. One-time. Grants starter pack.",
                 "onboarding", 0, 10,
                 dict(coin_amount=1500, gem_amount=30, player_count=1,
                      player_rating_min=80, player_rating_max=89)),
                ("claim", "/claim", "c",
                 "Pull a free random player. 1-hour cooldown.",
                 "economy", 3600, 20,
                 dict(coin_amount=0, player_count=1,
                      player_rating_min=50, player_rating_max=100)),
                ("daily", "/daily", "dl",
                 "Daily login bonus. Coins + 2 players + streak rewards.",
                 "economy", 86400, 30,
                 dict(coin_amount=1500, player_count=2,
                      player_rating_min=50, player_rating_max=100,
                      milestone_bonus_coins=3000, milestone_bonus_gems=6,
                      milestone_bonus_player_min=85, milestone_bonus_player_max=100,
                      milestone_every_n=14)),
                ("gspin", "/gspin", "gs",
                 "Spin the wheel. Rewards configured in /gspin-rewards.",
                 "economy", 28800, 40, dict()),
                ("ximage", "/ximage", "xiimg xipic",
                 "Render your Playing XI as an image. 1-hour cooldown.",
                 "utility", 3600, 45, dict()),
                ("testwpm", "/testwpm", "",
                 "Diagnostic: test /wpm and /cm completion summary delivery.",
                 "matches", 0, 90, dict()),
                ("sim", "/sim", "simmatch",
                 "Instant auto-simulated match vs a Sim XI — scorecard, result, "
                 "and ball-by-ball commentary JSON.",
                 "matches", 0, 95, dict()),
                ("gstats", "/gstats", "globalstats",
                 "A player's career record summed over every owner and every "
                 "match type. Read-only.",
                 "utility", 0, 100, dict()),
                ("owners", "/owners", "ownedby whoowns",
                 "Who owns a player in this group, plus how rare the card is "
                 "globally. Read-only; helps players find trades.",
                 "utility", 0, 105, dict()),
            ]
            # Two queries for the whole catalog rather than two per command —
            # every round trip here is downtime on a cold start.
            keys = [d[0] for d in defaults]
            have_cmd = {k for (k,) in sess.query(BotCommand.command_key)
                        .filter(BotCommand.command_key.in_(keys))}
            have_rwd = {k for (k,) in sess.query(CommandReward.command_key)
                        .filter(CommandReward.command_key.in_(keys))}
            n_cmd = 0; n_rwd = 0
            for key, name, aliases, desc, cat, cd, srt, rwd in defaults:
                if key not in have_cmd:
                    sess.add(BotCommand(
                        command_key=key, display_name=name, aliases=aliases,
                        description=desc, category=cat, cooldown_seconds=cd,
                        sort_order=srt, enabled=True))
                    n_cmd += 1
                if key not in have_rwd:
                    sess.add(CommandReward(command_key=key, **rwd))
                    n_rwd += 1
            if n_cmd or n_rwd:
                sess.commit()
                import logging
                logging.getLogger(__name__).info(
                    f"Seeded {n_cmd} commands + {n_rwd} reward rows")
        except Exception:
            sess.rollback()
        finally:
            sess.close()
    except Exception:
        import logging
        logging.getLogger(__name__).warning("Command seed skipped (non-fatal)")

    # Seed default ShotProbability rows from SHOT_MODS (idempotent)
    try:
        from models import ShotProbability
        from services.probability_engine import SHOT_MODS as _SM
        sess = SessionLocal()
        try:
            descriptions = {
                "Drive": "Safe & productive — boundary potential, low risk",
                "Cut": "Off-side scoring shot",
                "Pull": "Cross-bat to short ball — high-risk reward",
                "Leg Glance": "Safest shot — singles & touches",
                "Flick": "Wristy leg-side scoring shot",
                "Sweep": "Spinner-killer — risky against pace",
                "Switch Hit": "All-or-nothing reverse shot",
                "Slog": "Max boundaries, max risk",
                "Loft": "Aerial big hit over the infield",
                "Defend": "Block — burn balls, very safe",
                "Leave": "Let it pass — no runs, very low risk",
            }
            # One query for all shot names instead of one per shot.
            have = {s for (s,) in sess.query(ShotProbability.shot_name)
                    .filter(ShotProbability.shot_name.in_(list(_SM)))}
            n = 0
            for shot, mods in _SM.items():
                if shot in have:
                    continue
                row = ShotProbability(
                    shot_name=shot,
                    mod_dot=float(mods.get("dot", 0)),
                    mod_1=float(mods.get("1", 0)),
                    mod_2=float(mods.get("2", 0)),
                    mod_3=float(mods.get("3", 0)),
                    mod_4=float(mods.get("4", 0)),
                    mod_6=float(mods.get("6", 0)),
                    mod_wicket=float(mods.get("W", 0)),
                    mod_extras=float(mods.get("extras", 0)),
                    description=descriptions.get(shot, ""),
                    enabled=True,
                )
                sess.add(row)
                n += 1
            if n:
                sess.commit()
                import logging
                logging.getLogger(__name__).info(f"Seeded {n} shot probabilities")
        except Exception:
            sess.rollback()
            import logging
            logging.getLogger(__name__).exception("ShotProbability seed failed")
        finally:
            sess.close()
    except Exception:
        import logging
        logging.getLogger(__name__).warning(
            "ShotProbability seed skipped (non-fatal)")


def reset_db():
    """Drop ALL tables and recreate. Destroys all data."""
    from models import User, Player, UserRoster, UserStats, Trade, ActivityLog, PlayerGameStats, Match  # noqa: F401
    from sqlalchemy import text
    tables = ["matches", "player_game_stats", "activity_log", "trades", "user_roster", "user_rosters", "user_stats", "users", "players"]
    with engine.begin() as conn:
        if "postgresql" in DATABASE_URL:
            for t in tables:
                conn.execute(text(f"DROP TABLE IF EXISTS {t} CASCADE"))
        else:
            # SQLite: disable FK checks, drop normally
            conn.execute(text("PRAGMA foreign_keys = OFF"))
            for t in tables:
                conn.execute(text(f"DROP TABLE IF EXISTS {t}"))
            conn.execute(text("PRAGMA foreign_keys = ON"))
    Base.metadata.create_all(bind=engine)


def get_session():
    return SessionLocal()


def measure_round_trip(samples=3):
    """Return the median app→database round trip in milliseconds (or None).

    This is the unit cost of a single query, and it is the number that
    dominates this bot's response time: most handlers run several queries
    synchronously, so a slow link multiplies straight into user-visible
    latency. Worth knowing at a glance — a co-located database answers in
    single-digit milliseconds, a cross-region one in ~100ms.
    """
    timings = []
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))          # warm/validate first
            for _ in range(max(1, samples)):
                started = time.perf_counter()
                conn.execute(text("SELECT 1"))
                timings.append((time.perf_counter() - started) * 1000.0)
    except Exception:
        return None
    if not timings:
        return None
    timings.sort()
    return timings[len(timings) // 2]
