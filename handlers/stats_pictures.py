"""Stats HQ: an owner's own picture for a player, and the admin's answer to it.

/playerphoto Aiden Markram as a reply to a PNG file, or as the file's caption.
"""
import asyncio
import io
import logging
from html import escape

from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup as Keys, InputMediaPhoto
from telegram.error import BadRequest, Forbidden
from telegram.ext import CallbackQueryHandler, CommandHandler, MessageHandler, filters

from handlers import stats_bot as S

logger = logging.getLogger(__name__)
NAME = "playerphoto"
PRESSED = r"^pp:[dpux]:\d{1,9}$"
EVERY = 20

HOW = ("1. Get a PNG with no background: only the head, or the player down to the waist.\n"
       "2. Send it here as a File, not as a photo.\n"
       "3. Reply to it with the command and the name: /playerphoto Aiden Markram",
       "You see it on a card first. An admin checks it, then it is on every card of your team.",
       "To bring the usual picture back: /playerphoto Aiden Markram remove")
AS_PHOTO = ("That was sent as a photo, and Telegram removes its clear background. Send the same picture as a <b>File</b> "
            "(📎 → File, on iPhone Document), then reply to it with the command again.")
ASK = ("<b>{name}</b>: what is this picture?\n\n🎨 <b>Drawing</b>: a drawn head. The bot puts your team's jersey on it.\n"
       "📷 <b>Photo</b>: a real photo. It is shown just as it is.")
LOOK = "<b>{name}</b> on a card, sent as a {kind}. Shall I send it to the admin?"


def _kinds(picture_id):
    return Keys([[Button("🎨 Drawing", callback_data=f"pp:d:{picture_id}"), Button("📷 Photo", callback_data=f"pp:p:{picture_id}")],
                 [Button("✖️ Cancel", callback_data=f"pp:x:{picture_id}")]])


def _use(picture_id, kind):
    other = ("📷 It is a photo", "p") if kind == "drawing" else ("🎨 It is a drawing", "d")
    return Keys([[Button("✅ Use it", callback_data=f"pp:u:{picture_id}"), Button("✖️ Cancel", callback_data=f"pp:x:{picture_id}")],
                 [Button(other[0], callback_data=f"pp:{other[1]}:{picture_id}")]])


def _place(session, person, name, held):
    """``(tournament, team, player)`` the owner means. ``Refused`` in words when that isn't clear."""
    from services import team_captain
    from services.own_pictures import Refused
    from services.s7 import brand, link
    from services.stats_hub import club
    own = [(tour, team) for tour, team in club.mine(session, person) if tour.status != "completed"]
    if not own:
        raise Refused("You don't run a team in a tournament that is on. This is for the owner and co-owners.")
    # The tournament this chat last asked about comes first.
    here = sorted((row for row in own if link.enabled(row[0]) and brand.franchise(row[1].name)), key=lambda row: row[0].id != held)
    if not here:
        raise Refused("Own pictures work only for the teams of a tournament with the Season 7 graphics.")
    close = []
    for tour, team in here:
        men = team_captain.find(session, tour, team, name)
        if len(men) == 1:
            return tour, team, men[0]
        close += [p.name for p in men]
    if close:
        raise Refused("Which one? Write the whole name: " + ", ".join(dict.fromkeys(close[:8])) + ".")
    raise Refused(f"Nobody in your squad is called {name[:40]}.")


async def _how(update, context):
    person = update.effective_user.id

    def build(session):
        from services import shirts
        from services.stats_hub import club
        here = next(((tour, team) for tour, team in club.mine(session, person) if tour.status != "completed" and shirts.on(session, tour)), None)
        card = S.Card("Your own picture for a player", f"/t/{here[0].id}/shirts/{here[1].id}" if here else "/", button="Choose it in Stats HQ" if here else "Open Stats HQ")
        for words in HOW:
            card.text(words)
        return card, ()
    await S._answer(update, context, build)


async def playerphoto(update, context):
    message, user = update.effective_message, update.effective_user
    if message is None or user is None:
        return
    if update.effective_chat.type != "private":
        return await message.reply_text("Send me the picture in a private chat. The group sees it when it is on the cards.")
    words = (message.text or message.caption).split()[1:]
    away = len(words) > 1 and words[-1].lower() == "remove"
    name, held = " ".join(words[:-1] if away else words)[:80], context.chat_data.get("tournament")
    if not name:
        return await _how(update, context)
    given = message.reply_to_message if message.text else message       # the command can also be the text under the file
    file = given.document if given is not None else None
    if not away and file is None and not (given is not None and given.photo):
        return await _how(update, context)
    if not away and file is None:
        return await message.reply_text(AS_PHOTO, parse_mode="HTML")
    from services import own_pictures as P
    if not away and (file.file_size or 0) > P.MOST_BYTES:
        return await message.reply_text(f"⚠️ The file is too large. The most is {P.MOST_BYTES // 1024 // 1024} MB.")
    try:
        if away:
            who = await S._read(lambda session: (lambda tour, team, man: P.take_off(session, tour, team, man.id, by=user.id))(*_place(session, user.id, name, held)))
            return await message.reply_text(f"✅ {who} has the usual picture again. The cards change within a minute or two.")
        await S._read(lambda session: _place(session, user.id, name, held)[2].id)       # a wrong name is said before the download
        data = bytes(await (await context.bot.get_file(file.file_id)).download_as_bytearray())

        def keep(session):
            tour, team, man = _place(session, user.id, name, held)
            return P.start(session, tour, team, man.id, data, by=user.id, name=user.full_name), man.name
        picture_id, who = await S._read(keep)
    except P.Refused as no:
        return await message.reply_text(f"⚠️ {no}")
    except Exception:
        logger.exception("a player's picture could not be kept")
        return await message.reply_text(S.SORRY)
    await message.reply_text(ASK.format(name=escape(who)), parse_mode="HTML", reply_markup=_kinds(picture_id))


async def pressed(update, context):
    from services import own_pictures as P
    query = update.callback_query
    _, act, picture_id = query.data.split(":")
    picture_id, person = int(picture_id), query.from_user.id
    try:
        if act == "x":
            done = await asyncio.to_thread(P.cancel, picture_id, by=person)
            await query.answer("Nothing was changed." if done else "That picture isn't here any more.")
            return await query.edit_message_reply_markup(None)
        if act == "u":
            who = await asyncio.to_thread(P.send, picture_id, by=person)
            await query.answer("Sent to the admin.")
            return await query.edit_message_caption(f"✅ <b>{escape(who)}</b>: the picture is with the admin. I tell you here when it is decided. Until then the cards stay as they are.", parse_mode="HTML")
        kind = "drawing" if act == "d" else "photo"
        await asyncio.to_thread(P.turn, picture_id, kind, by=person)
        await query.answer("Drawing the card…")

        def draw(session):
            from models import TeamPlayerPicture
            return P.preview(session, picture_id), session.get(TeamPlayerPicture, picture_id).player_name
        card, who = await S._read(draw)
        if card is None:
            raise P.Refused("That picture isn't here any more. Send it again.")
        words, keys = LOOK.format(name=escape(who), kind=kind), _use(picture_id, kind)
        if query.message.photo:
            return await query.edit_message_media(InputMediaPhoto(io.BytesIO(card), caption=words, parse_mode="HTML"), reply_markup=keys)
        await query.message.reply_photo(io.BytesIO(card), caption=words, parse_mode="HTML", reply_markup=keys)
        await query.edit_message_reply_markup(None)
    except P.Refused as no:
        with S.suppress(Exception):         # answered already when the card was being drawn
            await query.answer(str(no)[:190], show_alert=True)
    except BadRequest as exc:
        if "not modified" not in str(exc).lower():
            logger.warning("a player's picture could not be shown (%s)", exc)
    except Exception:
        logger.exception("a button under a player's picture failed")
        with S.suppress(Exception):
            await query.answer(S.SORRY, show_alert=True)


def _decided(session):
    from services import own_pictures as P
    return [row for status in (P.LIVE, P.REFUSED) for row in P.listed(session, status, untold=True)]


async def tell(context):
    """The job: owners hear what the admin decided."""
    from services import own_pictures as P
    try:
        rows = await S._read(_decided)
    except Exception as exc:
        logger.warning("The decided pictures could not be looked up (%s).", type(exc).__name__)
        return
    for row in rows:
        if row.status == P.LIVE:
            words = f"🎉 <b>{escape(row.player_name)}</b>: your picture is approved. It is on the cards of {escape(row.team or 'your team')} from now on."
        else:
            words = f"❌ <b>{escape(row.player_name)}</b>: the admin did not take your picture.\n{escape(row.reason or '')}\n\nThe usual picture stays. You can send another one."
        try:
            await context.bot.send_message(row.sent_by, words, parse_mode="HTML")
        except (Forbidden, BadRequest):
            pass                            # they left the bot: nobody to tell
        except Exception as exc:
            logger.info("the owner could not be told about a picture (%s)", type(exc).__name__)
            continue
        await asyncio.to_thread(P.mark, row.id, "told")


def register(application):
    application.add_handler(CommandHandler(NAME, playerphoto))
    application.add_handler(MessageHandler((filters.Document.ALL | filters.PHOTO) & filters.CaptionRegex(rf"(?i)^/{NAME}(@\w+)?(\s|$)"), playerphoto))
    application.add_handler(CallbackQueryHandler(pressed, pattern=PRESSED))
