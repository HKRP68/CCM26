"""The Mini App's web server: one page, a read-only JSON API and pictures.

Every address is GET but four, all for a signed-in viewer: ``/api/me/news`` turns
the bot's private messages on or off, ``/api/me/team/T/TEAM`` saves the Playing XI
of a team they run and ``/api/me/ground/T/TEAM`` looks after its pitches and
``/api/me/coaches/T/TEAM`` its coaches and money. The figures are public, like ``/stats`` on the main
website, so a shared link opens in any browser. Telegram's signed ``initData``
is only used to say which teams are yours.
"""
import base64
from collections import OrderedDict
from functools import lru_cache
import gzip
import hashlib
import json
import logging
import mimetypes
import re
import time
from pathlib import Path

from flask import Flask, Response, abort, request, send_from_directory

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "static" / "statshub"
#: The app's scripts, sent as one file in this order.
SCRIPTS = ("core", "charts", "pages", "stats", "evidence", "platform", "archive", "league", "club", "sheet", "captain", "shirts", "ground", "pitches", "coaches", "coachstats", "rivals", "detail", "app")
KEY = re.compile(r"[rpn][0-9a-f]{1,24}")
CSP = ("default-src 'self'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
       "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org")


def _version():
    """One stamp for the page's own files, so an update is never half cached."""
    mark = hashlib.sha1()
    for path in sorted(ASSETS.glob("*.*")):
        mark.update(path.read_bytes())
    return mark.hexdigest()[:10]


def create_app(token=None, health=None, bot=None):
    """``token`` checks Mini App sign-ins; ``health()`` reports on the bot.

    ``bot()`` gives ``{"name": username, "app": opens from a link}``, so shared
    links lead back into Telegram.
    """
    app = Flask("stats_hub", static_folder=None)
    app.json.sort_keys = False
    version = _version()
    page = (ASSETS / "index.html").read_text(encoding="utf-8").replace("{{v}}", version)
    from services.stats_hub import dbcache
    kept = dbcache.Kept(160, seconds=240)  # answers ready to send; see dbcache
    wanted = OrderedDict()  # what people opened lately, so it can be made ready again

    @lru_cache(maxsize=32)
    def file(name):
        """One of the page's own files, and the same compressed."""
        if name == "all.js":
            body = b"\n".join((ASSETS / f"{part}.js").read_bytes() for part in SCRIPTS)
        else:
            body = (ASSETS / name).read_bytes()
            if name.endswith(".css"):
                body = body.replace(b"{{v}}", version.encode())
        return body, gzip.compress(body, 9), mimetypes.guess_type(name)[0] or "application/octet-stream"

    # ── Plumbing ─────────────────────────────────────────────────────
    def packed(data):
        body = json.dumps(data, separators=(",", ":"), ensure_ascii=False, default=str).encode()
        tag = hashlib.sha1(body).hexdigest()[:20]
        return (None, tag, gzip.compress(body, 5)) if len(body) > 1400 else (body, tag, None)  # kept once, small

    def reply(data, status=200, seconds=0):
        return sent(packed(data), status, seconds)

    def sent(pack, status=200, seconds=0):
        body, tag, small = pack
        short = small is not None and "gzip" in request.headers.get("Accept-Encoding", "")
        response = Response(small if short else gzip.decompress(small) if small else body, status=status, mimetype="application/json")
        response.headers["Cache-Control"] = f"public, max-age={seconds}" if seconds else "no-cache"
        response.set_etag(tag)
        if status == 200 and request.if_none_match.contains_weak(tag):
            return response.make_conditional(request)
        if short:
            response.headers["Content-Encoding"] = "gzip"
            # The same figures in another encoding: a weak tag says so.
            response.set_etag(tag, weak=True)
        response.headers["Vary"] = "Accept-Encoding"
        return response

    def database(view):
        """Run ``view(session)`` and always give the session back unwritten."""
        from database import get_session
        session = get_session()
        try:
            return view(session)
        finally:
            session.rollback()
            session.close()

    def answer(view, seconds=0, personal=False):
        def build():
            data = database(view)
            return None if data is None else packed(data)
        if personal:
            pack = build()
        else:
            path = request.full_path
            pack = kept.get((path, repr(bot() if bot else None)), build)
            if pack is not None:
                wanted[path] = time.monotonic()
                wanted.move_to_end(path)
                while len(wanted) > 24:
                    wanted.popitem(last=False)
        if pack is None:
            return reply(dict(error="not_found", message="That page isn't available."), 404)
        return sent(pack, seconds=seconds)

    def warm(changed=None):
        """Make the main pages ready before anyone asks: at the start, and again
        after ``changed`` tables, for what was opened in the last ten minutes."""
        client = app.test_client()
        if changed is None:
            ready = client.get("/api/home").get_json() or {}
            paths = ["/api/seasons?scope=" + league["key"] for league in ready.get("leagues", ())[:1]]
            for tour in ready.get("tournaments", ())[:2]:
                paths += [f"/api/t/{tour['id']}", f"/api/t/{tour['id']}/players", f"/api/t/{tour['id']}/media"]
        else:
            now = time.monotonic()
            paths = [path for path, at in reversed(list(wanted.items())) if now - at < 600][:8]
        held = dict(wanted)
        for path in paths:
            client.get(path)
        wanted.clear()  # being made ready doesn't count as being opened
        wanted.update(held)
    app.warm = warm

    def scoped(tournament_id, view, seconds=0):
        """The same, for one tournament that may be shown."""
        from services.stats_hub import book

        def run(session):
            tour = book.visible(session, tournament_id)
            return None if tour is None else view(session, tour)
        return answer(run, seconds)

    def picture(build, seconds=3600):
        from services.stats_hub import media
        try:
            found = database(build)
        except media.Busy:
            return Response("Drawing other pictures. Try again shortly.", 503, {"Retry-After": "3"})
        if not found:
            # Remembered briefly so a list of faceless players stays quiet.
            return Response(status=404, headers={"Cache-Control": "public, max-age=300"})
        response = Response(found[0], mimetype=found[1])
        response.headers["Cache-Control"] = f"public, max-age={seconds}"
        response.set_etag(hashlib.sha1(found[0]).hexdigest())
        return response.make_conditional(request)

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = CSP
        return response

    @app.errorhandler(404)
    def missing(_error):
        return reply(dict(error="not_found", message="That page isn't available."), 404)

    @app.errorhandler(500)
    def broken(_error):
        return reply(dict(error="unavailable", message="The figures couldn't be loaded. Try again shortly."), 500)

    # ── The page ─────────────────────────────────────────────────────
    @app.get("/")
    @app.get("/app")
    def index():
        return Response(page, mimetype="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/assets/<path:name>")
    def asset(name):
        if name == "all.js" or name.endswith((".js", ".css", ".svg")) and "/" not in name and (ASSETS / name).is_file():
            body, small, kind = file(name)
            short = "gzip" in request.headers.get("Accept-Encoding", "")
            response = Response(small if short else body, mimetype=kind, headers={"Vary": "Accept-Encoding"})
            if short:
                response.headers["Content-Encoding"] = "gzip"
        else:
            folder = ROOT / "static" / "fonts" if name.endswith(".woff2") and not (ASSETS / name).is_file() else ASSETS
            response = send_from_directory(folder, name)
        response.headers["Cache-Control"] = ("public, max-age=31536000, immutable"
                                             if request.args.get("v") == version or name.endswith(".woff2") else "no-cache")
        return response

    @app.get("/livez")
    def livez():
        return dict(service="stats-hq", status="alive")

    @app.get("/healthz")
    def healthz():
        state = health() if health else dict(ready=True, status="ready")
        return dict(service="stats-hq", **state), 200 if state["ready"] else 503

    # ── Figures ──────────────────────────────────────────────────────
    from services.stats_hub import archive, media, records, seasons, views

    @app.get("/api/home")
    def home():
        return answer(lambda s: dict(views.home(s), bot=bot() if bot else None))

    @app.get("/api/live")
    def live():
        return answer(views.live)

    @app.get("/api/search")
    def search():
        return answer(lambda s: views.search(s, request.args.get("q", "")))

    @app.get("/api/news/<int:article_id>")
    def article(article_id):
        return answer(lambda s: views.article(s, article_id))

    @app.get("/api/records")
    def all_time():
        return answer(lambda s: records.all_time(s, request.args.get("scope", "")[:20]))

    @app.get("/api/seasons")
    def all_seasons():
        return answer(lambda s: seasons.index(s, request.args.get("scope", "")[:20], request.args.get("t", type=int)))

    @app.get("/api/seasons/<scope>/players")
    def season_players(scope):
        return answer(lambda s: seasons.people(s, scope[:20]))

    @app.get("/api/seasons/<scope>/history")
    def season_history(scope):
        return answer(lambda s: seasons.history(s, scope[:20]))

    @app.get("/api/seasons/<scope>/<ref>/<kind>")
    def league(scope, ref, kind):
        given, where = request.args, (scope[:20], ref[:20])
        views_of = dict(
            matches=lambda s: archive.matches(s, *where), explore=lambda s: archive.explore(s, *where, given), records=lambda s: archive.record_book(s, *where, given),
            grounds=lambda s: archive.ground(s, *where, given["name"]) if given.get("name") else archive.grounds(s, *where),
            person=lambda s: archive.person(s, *where, given.get("name", "")), versus=lambda s: archive.versus(s, *where, given), trades=lambda s: archive.trades(s, *where))
        return answer(views_of.get(kind, lambda _s: None))

    @app.get("/download/<scope>/<ref>.<kind>")
    def download(scope, ref, kind):
        found = database(lambda s: archive.download(s, scope[:20], ref[:20], kind, request.args.get("layout", "totals")))
        if found is None:
            return reply(dict(error="not_found", message="That file isn't available."), 404)
        # Telegram saves a file only if its own web page may read it too.
        return Response(found[0], mimetype=archive.KINDS[kind], headers={"Content-Disposition": f'attachment; filename="{found[1]}"', "Access-Control-Allow-Origin": "https://web.telegram.org",
                                                                          "Cache-Control": "private, max-age=60"})

    def viewer():
        """Who asks, by Telegram's signature. It is in a header other sites can't send, so the request is theirs."""
        from services.webapp_auth import get_user_id, verify_init_data
        raw = request.headers.get("Authorization", "").removeprefix("tma ")
        return get_user_id(verify_init_data(raw, token)) if raw and token else None

    def private(data, status=200):
        response = reply(data, status)
        response.headers["Cache-Control"] = "private, no-store"
        return response
    signed_out = dict(error="signed_out", message="Open this from the bot in Telegram.")

    @app.get("/api/me")
    def me():
        user = viewer()
        if user is None:
            return reply(dict(teams=[]))
        from services.stats_hub import club, owner_news

        def own(session):
            teams = views.my_teams(session, user)
            for row in teams:
                row["sheet"], row["ground"] = club.sheet(session, row["t"], row["id"]), club.ground(session, row["t"], row["id"])
                row["shirts"] = club.shirts(session, row["t"], row["id"])
                row["coaches"], row["captain"] = club.coaches(session, row["t"], row["id"]), club.captain(session, row["t"], row["id"])
            try:
                return dict(teams=teams, news=owner_news.wants(user) if teams else None)
            except Exception:
                logger.warning("team news could not be read", exc_info=True)
                return dict(teams=teams, news=None)
        response = answer(own, personal=True)
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.post("/api/me/news")
    def my_news():
        from services.stats_hub import owner_news
        user, value = viewer(), request.args.get("to")
        if user is None:
            return reply(signed_out, 403)
        if value not in (owner_news.ON, owner_news.OFF):
            return reply(dict(error="invalid", message="Choose on or off."), 400)
        owner_news.choose(user, value)
        return private(dict(news=value))

    def owned(tid, team_id, change, show, after=False):
        """An editor of a team the viewer runs. ``change(session, tour, team, asked, user)`` saves, ``show(session, tour, team)`` answers.
        ``after``: it can still be read when the tournament is over."""
        from services.stats_hub import book, club
        from services.team_sheet import Refused
        user = viewer()
        if user is None:
            return private(signed_out, 403)
        asked = request.get_json(silent=True) if request.method == "POST" and (request.content_length or 0) < 4000 else {}

        def run(session):
            tour = book.visible(session, tid)
            team = next((t for t in club.run_by(session, tour, user) if t.id == team_id), None) if tour else None
            if team is None:
                return dict(error="not_yours", message="Only the owner and co-owners of a team can set it."), 403
            if tour.status == "completed" and (request.method == "POST" or not after):
                return dict(error="not_used", message="This tournament is over."), 404
            if request.method == "POST":
                if not isinstance(asked, dict):
                    return dict(error="invalid", message="That could not be read. Open the page again."), 400
                try:
                    change(session, tour, team, asked, user)
                except Refused as no:
                    return dict(error="refused", message=str(no)), 400
                session.expire_all()
            board = show(session, tour, team)
            if board is None:
                return dict(error="not_used", message="This tournament doesn't use that."), 404
            return board, 200
        return private(*database(run))

    @app.route("/api/me/team/<int:tid>/<int:team_id>", methods=["GET", "POST"])
    def my_sheet(tid, team_id):
        """The Playing XI and Impact options of a team the viewer runs."""
        from services import team_sheet
        from services.stats_hub import club

        def change(session, tour, team, asked, user):
            if asked.get("clear"):
                team_sheet.clear(team.id, team_sheet.BOWL, only=user)
            else:
                team_sheet.save(session, tour, team, asked.get("xi") or [], asked.get("impact") or [], plan=asked.get("plan"), by=user, only=user)

        def show(session, tour, team):
            board = team_sheet.board(session, tour, team)
            return board and dict(board, state=club.sheet(session, tour.id, team.id))
        return owned(tid, team_id, change, show)

    @app.get("/api/me/ready/<int:tid>/<int:team_id>")
    def my_ready(tid, team_id):
        """What a team the viewer runs still needs before its next matches."""
        from services import match_ready
        return owned(tid, team_id, None, lambda session, tour, team: dict(ready=match_ready.board(session, tour, team, scout=True)), after=True)

    @app.route("/api/me/captain/<int:tid>/<int:team_id>", methods=["GET", "POST"])
    def my_captain(tid, team_id):
        """The captain of a team the viewer runs, and what each player would give."""
        from services import team_captain
        from services.stats_hub import club

        def show(session, tour, team):
            board = team_captain.board(session, tour, team)
            return board and dict(board, state=club.captain(session, tour.id, team.id))
        return owned(tid, team_id, lambda session, tour, team, asked, user: team_captain.choose(session, tour, team, asked.get("captain"), only=user), show)

    @app.route("/api/me/shirts/<int:tid>/<int:team_id>", methods=["GET", "POST"])
    def my_shirts(tid, team_id):
        """The shirt numbers of a team the viewer runs."""
        from services import shirts
        return owned(tid, team_id, lambda session, tour, team, asked, user: shirts.choose(session, tour, team, asked.get("player"), asked.get("number"), only=user), shirts.board)

    @app.post("/api/me/picture/<int:tid>/<int:team_id>/<int:player>/<kind>")
    def my_picture(tid, team_id, player, kind):
        """An owner's own picture for a player, as the file's bytes. Answers with the card it would make."""
        from services import own_pictures as P
        from services.stats_hub import book, club, room
        user = viewer()
        if user is None:
            return private(signed_out, 403)
        if not 0 < (request.content_length or 0) <= P.MOST_BYTES:
            return private(dict(error="refused", message=f"Choose a PNG of up to {P.MOST_BYTES // 1024 // 1024} MB."), 400)

        def run(session):
            tour = book.visible(session, tid)
            team = next((t for t in club.run_by(session, tour, user) if t.id == team_id), None) if tour else None
            if team is None:
                return dict(error="not_yours", message="Only the owner and co-owners of a team can set it."), 403
            try:
                from models import User
                named = session.query(User.first_name).filter_by(telegram_id=user).scalar()
                with room.heavy:
                    kept = P.start(session, tour, team, player, request.get_data(), by=user, name=named, kind=kind)
                    session.expire_all()
                    card = P.preview(session, kept)
            except P.Refused as no:
                return dict(error="refused", message=str(no)), 400
            return dict(id=kept, kind=kind, card="data:image/jpeg;base64," + base64.b64encode(card).decode()), 200
        return private(*database(run))

    @app.post("/api/me/picture/<int:tid>/<int:team_id>")
    def my_picture_done(tid, team_id):
        """Use the picture just shown, or take a player's own picture off."""
        from services import own_pictures as P, shirts

        def change(session, tour, team, asked, user):
            number = lambda key: asked[key] if type(asked.get(key)) is int else 0
            if asked.get("do") == "send":
                P.send(number("id"), by=user)
            elif asked.get("do") == "remove":
                P.take_off(session, tour, team, number("player"), by=user)
            else:
                raise P.Refused("That could not be read. Open the page again.")
        return owned(tid, team_id, change, shirts.board)

    @app.route("/api/me/ground/<int:tid>/<int:team_id>", methods=["GET", "POST"])
    def my_ground(tid, team_id):
        """The three pitches of a team the viewer runs: their types, the next matches and the groundstaff."""
        from services import home_ground, pitch_draft
        from services.stats_hub import club

        def change(session, tour, team, asked, user):
            if "types" in asked:
                home_ground.set_types(session, tour, team, asked["types"], only=user)
            elif "pick" in asked:
                pitch_draft.pick(tour, team.id, asked["pick"], only=user, turn=asked.get("turn"))
            elif "new" in asked:
                pitch_draft.relay(tour, team.id, asked.get("slot"), asked["new"], by=user, only=user, cost=asked.get("cost"))
            elif "job" in asked:
                home_ground.work(session, tour, team, asked.get("slot"), asked["job"], by=user, only=user, after=asked.get("after"))
            else:
                home_ground.choose(session, tour, team, asked.get("match"), asked.get("slot"), only=user)

        def show(session, tour, team):
            board = home_ground.board(session, tour, team)
            return board and dict(board, state=club.ground(session, tour.id, team.id))
        return owned(tid, team_id, change, show)

    @app.route("/api/me/coaches/<int:tid>/<int:team_id>", methods=["GET", "POST"])
    def my_coaches(tid, team_id):
        """The coaches and the money of a club the viewer runs, and their part in the draft."""
        from services import club_coaches as C
        from services.stats_hub import club

        def change(session, tour, team, asked, user):
            what, coach, turn = asked.get("do"), asked.get("coach"), asked.get("turn")
            if what == "sign":
                C.pick(tour, team.id, coach, price=asked.get("price"), by=user, only=user, turn=turn)
            elif what == "counter":
                C.counter(tour, team.id, asked.get("price"), by=user, only=user, n=asked.get("n"))
            elif what == "decline":
                C.decline(tour, team.id, only=user, n=asked.get("n"))
            elif what == "pass":
                C.skip(tour, team.id, only=user, turn=turn)
            elif what == "list":
                C.wish(tour, team.id, asked.get("coaches"), only=user)
            elif what == "pay":
                C.pay(tour, team.id, coach, by=user, only=user)
            elif what == "release":
                C.let_go(tour, team.id, coach, by=user, only=user)
            elif what == "sponsor":
                C.sign_sponsor(tour, team.id, asked.get("sponsor"), by=user, only=user)
            elif what == "seats":
                C.add_seats(tour, team.id, by=user, only=user, seats=asked.get("seats"))
            elif what == "buy":
                C.buy(tour, team.id, asked.get("item"), by=user, only=user)
            elif what == "physio":
                C.hire_physio(tour, team.id, asked.get("name"), by=user, only=user)
            elif what == "nophysio":
                C.drop_physio(tour, team.id, by=user, only=user)
            elif what == "ticket":
                C.set_ticket(tour, team.id, asked.get("price"), by=user, only=user)
            else:
                raise C.Refused("That could not be read. Open the page again.")

        def show(session, tour, team):
            board = C.desk(session, tour, team)
            return board and dict(board, state=club.coaches(session, tour.id, team.id))
        return owned(tid, team_id, change, show, after=True)

    @app.get("/api/t/<int:tid>/coaches")
    def coaches(tid):
        """The draft and every club's coaches. Never kept: the clock of a pick is in it."""
        from services import club_coaches
        from services.stats_hub import book
        return answer(lambda session: club_coaches.board(session, book.visible(session, tid)), personal=True)

    @app.get("/api/t/<int:tid>/coachstats")
    def coach_table(tid):
        from services.stats_hub import coach_stats
        return scoped(tid, coach_stats.table)

    @app.get("/api/t/<int:tid>/coachstats/<int:coach_id>")
    def coach_page(tid, coach_id):
        from services.stats_hub import coach_stats
        return scoped(tid, lambda s, t: coach_stats.one(s, t, coach_id))

    @app.get("/api/t/<int:tid>/pitches")
    def pitches(tid):
        """The pitch draft. Never kept, as above."""
        from services import pitch_draft
        from services.stats_hub import book
        return answer(lambda session: pitch_draft.board(session, book.visible(session, tid)), personal=True)

    @app.get("/api/t/<int:tid>")
    def overview(tid):
        return scoped(tid, views.overview)

    @app.get("/api/t/<int:tid>/players")
    def players(tid):
        return scoped(tid, views.players)

    @app.get("/api/t/<int:tid>/player/<key>")
    def player(tid, key):
        if not KEY.fullmatch(key):
            abort(404)
        return scoped(tid, lambda s, t: views.player(s, t, key))

    @app.get("/api/t/<int:tid>/evidence")
    def evidence_report(tid):
        from services.stats_hub import evidence
        from services.tournament_stats_evidence import _key
        args = request.args
        category = args.get("category", "positions")
        if category not in evidence.CATEGORIES:
            return reply(dict(error="invalid_filter", message="Unknown evidence category."), 400)
        try:
            def integer(name, default, low, high):
                raw = args.get(name)
                if raw is None:
                    return default
                if not re.fullmatch(r"[0-9]{1,10}", raw) or not low <= int(raw) <= high:
                    raise ValueError(f"{name.title()} must be between {low} and {high}.")
                return int(raw)
            rating_limit = integer("rating", 85, 1, 100)
            threshold = integer("threshold", 30, 0, 999)
            team = integer("team", None, 1, 2147483647)
            fixture = integer("fixture", None, 1, 2147483647)
            model = args.get("model", "neutral")
            if model not in ("neutral", "strength"):
                raise ValueError("Choose the neutral or strength model.")
            players = [name.strip() for name in args.getlist("player")]
            if len(players) > 11 or any(not name or len(name) > 150 for name in players) or len({_key(n) for n in players}) != len(players):
                raise ValueError("Choose up to 11 distinct players.")
            source = args.get("source", "all")
            if category == "investment":
                from services.stats_hub.investment import SOURCES
                if source not in SOURCES:
                    raise ValueError("Choose all, auction, draft, retained or other.")
            return scoped(tid, lambda s, t: evidence.report(s, t, category, rating_limit=rating_limit,
                                                            model=model, fixture=fixture, team=team,
                                                            players=players, threshold=threshold, source=source))
        except ValueError as exc:
            return reply(dict(error="invalid_filter", message=str(exc)), 400)

    # ── Named reports, Statsguru, "what happens when" and head to head ──
    def questions(tid, view):
        """``view`` for one tournament; a question that can't be asked says why."""
        from services.stats_hub.guru import Wrong
        try:
            return scoped(tid, view)
        except Wrong as exc:
            return reply(dict(error="invalid_filter", message=str(exc)), 400)

    @app.get("/api/t/<int:tid>/reports")
    def report_list(tid):
        from services.stats_hub import reports
        return scoped(tid, lambda s, t: dict(sections=reports.catalogue()), seconds=300)

    def one_report(session, tour, key):
        from services.stats_hub import reports
        args = request.args
        return reports.run(session, tour, key[:40], span=args.get("span") or "this", stage=args.get("stage", ""), team=args.get("team", type=int))

    @app.get("/api/t/<int:tid>/report/<key>")
    def named_report(tid, key):
        return questions(tid, lambda s, t: one_report(s, t, key))

    @app.get("/api/t/<int:tid>/guru")
    def guru_answer(tid):
        from services.stats_hub import guru
        return questions(tid, lambda s, t: guru.answer(s, t, request.args))

    @app.get("/api/t/<int:tid>/guru/options")
    def guru_options(tid):
        from services.stats_hub import guru
        return questions(tid, lambda s, t: guru.choices(s, t, request.args.get("span", "this")))

    @app.get("/api/t/<int:tid>/whatif")
    def what_if(tid):
        from services.stats_hub import whatif
        return questions(tid, lambda s, t: whatif.report(s, t, request.args.get("team", type=int), request.args.getlist("if")[:20]))

    @app.get("/api/t/<int:tid>/whatif/options")
    def what_if_options(tid):
        from services.stats_hub import whatif
        return scoped(tid, whatif.options)

    @app.get("/api/t/<int:tid>/versus")
    def side_by_side(tid):
        from services.stats_hub import versus
        args = request.args
        return questions(tid, lambda s, t: versus.report(s, t, args.get("what", "player"), args.get("a", "")[:60], args.get("b", "")[:60], args.get("span") or "this"))

    @app.get("/api/t/<int:tid>/manager/<slug>")
    def manager_page(tid, slug):
        from services.stats_hub import versus
        return questions(tid, lambda s, t: versus.manager(s, t, slug[:60], request.args.get("span") or "all"))

    @app.get("/api/t/<int:tid>/versus/options")
    def side_by_side_options(tid):
        from services.stats_hub import versus
        return questions(tid, lambda s, t: versus.people(s, t, request.args.get("span", "this")))

    @app.get("/sheet/<int:tid>/<name>.csv")
    def sheet(tid, name):
        """A report's tables, or a whole Statsguru answer, as a CSV file."""
        from services.stats_hub import book, guru, reports

        def rows(session):
            tour = book.visible(session, tid)
            if tour is None:
                return None
            if name == "statsguru":
                return guru.sheet(session, tour, request.args)
            found = one_report(session, tour, name)
            return reports.rows_of(found) if found else None
        try:
            found = database(rows)
        except guru.Wrong as exc:
            return reply(dict(error="invalid_filter", message=str(exc)), 400)
        if found is None:
            return reply(dict(error="not_found", message="That file isn't available."), 404)
        return Response(reports.csv_bytes(found), mimetype="text/csv; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="{re.sub(r"[^a-z0-9]+", "-", name)}-{tid}.csv"', "Access-Control-Allow-Origin": "https://web.telegram.org", "Cache-Control": "private, max-age=60"})

    @app.get("/api/t/<int:tid>/explore")
    def explore(tid):
        return scoped(tid, lambda s, t: seasons.explore(s, t, request.args))

    @app.get("/api/t/<int:tid>/duel")
    def duel(tid):
        left, right = request.args.get("a", ""), request.args.get("b", "")
        if not KEY.fullmatch(left) or not KEY.fullmatch(right) or left == right:
            abort(404)
        return scoped(tid, lambda s, t: views.duel(s, t, left, right))

    @app.get("/api/t/<int:tid>/team/<int:team_id>")
    def team(tid, team_id):
        return scoped(tid, lambda s, t: views.team(s, t, team_id))

    @app.get("/api/t/<int:tid>/rivalry")
    def rivalry(tid):
        left, right = request.args.get("a", type=int), request.args.get("b", type=int)
        if not left or not right:
            abort(404)
        return scoped(tid, lambda s, t: records.rivalry(s, t, left, right))

    @app.get("/api/t/<int:tid>/rivals")
    def rivals_board(tid):
        from services import rivals
        return scoped(tid, rivals.board)

    @app.get("/api/t/<int:tid>/rivals/<int:one>/<int:two>")
    def rivals_page(tid, one, two):
        """Any two teams of the tournament: how they stand, and whom to watch out for."""
        def view(session, tour):
            from models import TournamentTeam
            from services import rivals
            a, b = (session.query(TournamentTeam).filter_by(id=i, tournament_id=tour.id).first() for i in (one, two))
            return rivals.view(session, tour, a, b) if a and b and a.id != b.id else None
        return scoped(tid, view)

    @app.get("/api/t/<int:tid>/match/<int:match_id>")
    def match(tid, match_id):
        return scoped(tid, lambda s, t: views.match(s, t, match_id))

    @app.get("/api/t/<int:tid>/media")
    def gallery(tid):
        return scoped(tid, media.gallery)

    @app.get("/api/t/<int:tid>/guide")
    def guide(tid):
        return scoped(tid, views.guide)

    # ── Pictures ─────────────────────────────────────────────────────
    @app.get("/media/team/<int:team_id>.png")
    def team_logo(team_id):
        return picture(lambda s: media.team_logo(s, team_id))

    @app.get("/media/face/<int:player_id>")
    def face(player_id):
        return picture(lambda s: media.face(s, player_id, request.args.get("t", type=int)))

    @app.get("/media/card/<int:player_id>")
    def card(player_id):
        return picture(lambda s: media.player_card(s, player_id))

    @app.get("/media/report/<int:tid>/<int:team_id>.jpg")
    def season_report(tid, team_id):
        """A club's season so far on one picture; team 0 is every club by its value."""
        def build(session):
            from services.stats_hub import book, season_report as R
            tour = book.visible(session, tid)
            made = R.report(session, tour, team_id) if team_id else R.values(session, tour)
            return made and (made[0], "image/jpeg")
        return picture(build, seconds=60)

    @app.get("/media/news/<int:article_id>.jpg")
    def news_image(article_id):
        return picture(lambda s: media.news_image(s, article_id))

    @app.get("/media/scorecard/<int:card_id>")
    def scorecard(card_id):
        return picture(lambda s: media.scorecard(s, card_id))

    @app.get("/media/post/<int:post_id>")
    def post(post_id):
        return picture(lambda s: media.post(s, post_id))

    @app.get("/media/xi/<int:tid>")
    def xi(tid):
        return picture(lambda s: media.team_photo(s, tid), seconds=300)

    @app.get("/media/board/<int:tid>/<name>.jpg")
    def board(tid, name):
        return picture(lambda s: media.board(s, tid, name), seconds=120)

    return app


class Server:
    """The app on a background thread, beside the bot's event loop."""

    def __init__(self, app, port, host="0.0.0.0"):
        import threading
        from werkzeug.serving import WSGIRequestHandler, make_server

        class Quiet(WSGIRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 20

            def log_request(self, *_args):
                return
        self.server = make_server(host, port, app, threaded=True, request_handler=Quiet)
        self.server.daemon_threads = True
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, name="stats-hq-web", daemon=True)

    def start(self):
        self.thread.start()
        return self

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


__all__ = ["create_app", "Server"]
