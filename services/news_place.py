"""The channel (or group) where a tournament's pictures and news are posted.

``Tournament.announce_chat_id`` is the group people play in: where the first match was played or where
``/tsetchat`` was sent. ``news_chat_id`` is a channel an admin chose for the posts; ``Tournament.news_chat`` is the one that counts.
"""
import re
from html import escape

HOW = "Use @channelname, the link of any post in it, or its ID, which starts with -100."


def read(text):
    """What an admin typed, as Telegram takes it: ``@name`` or a number."""
    text = (text or "").strip()
    link = re.fullmatch(r"(?:https?://)?(?:t|telegram)\.me/(.+)", text, re.I)
    if link:
        parts = [p for p in link[1].split("?")[0].split("/") if p]
        if parts[:1] == ["c"] and len(parts) > 1 and parts[1].isdigit():       # a private channel's post
            return int("-100" + parts[1])
        if parts[:1] == ["s"]:
            parts = parts[1:]
        text = "@" + parts[0] if parts and not parts[0].startswith("+") else ""
        if not text:
            raise ValueError("An invite link doesn't tell the bot which channel it is. Copy the link of a post in the channel.")
    if re.fullmatch(r"-100\d{5,}", text):
        return int(text)
    if re.fullmatch(r"@?[A-Za-z][A-Za-z0-9_]{3,31}", text):
        return "@" + text.lstrip("@")
    raise ValueError("That is not a channel. " + HOW)


def refused(place, why=""):
    return ValueError(f"The bot can't post in {place}{f' ({why})' if why else ''}. Add the main bot to the channel as an admin who may post messages, then try again.")


def hello(name):
    return f"📣 The daily pictures and news of <b>{escape(name)}</b> will be posted here."


def found(call, text, name):
    """The chat as a dict (id, title, type), once the bot has really posted there. ``call(method, **body)`` asks Telegram."""
    place = read(text)
    answer = call("getChat", chat_id=place) or {}
    chat = answer.get("result") or {}
    if not answer.get("ok") or not chat.get("id"):
        raise refused(place, answer.get("description"))
    if chat.get("type") == "private":
        raise ValueError("That is a person, not a channel. " + HOW)
    said = call("sendMessage", chat_id=chat["id"], text=hello(name), parse_mode="HTML") or {}
    if not said.get("ok"):
        raise refused(place, said.get("description"))
    return dict(id=int(chat["id"]), title=chat.get("title") or str(place), type=chat.get("type"), username=chat.get("username"))


def use(session, tour, chat):
    """Caller commits."""
    from models import BotChat
    tour.news_chat_id = chat["id"]
    row = session.query(BotChat).filter_by(chat_id=chat["id"]).first()
    if row is None:
        session.add(BotChat(chat_id=chat["id"], chat_type=chat["type"], title=chat["title"], username=chat.get("username")))
    else:
        row.username = chat.get("username") or row.username
        row.title, row.is_active = chat["title"], True


def name(session, tour):
    """What the website calls the place the posts go to now, or None."""
    from models import BotChat
    if not tour.news_chat:
        return None
    row = session.query(BotChat).filter_by(chat_id=tour.news_chat).first()
    return row.title if row is not None and row.title else str(tour.news_chat)
