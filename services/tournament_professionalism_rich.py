"""Native Telegram cards and lossless HTML twins for professionalism commands.

Render detached values only; database access, authorization and disciplinary
mutations stay in the command handler. No interactive callback or new rights.
"""
from collections import Counter
from dataclasses import dataclass
from html import escape

from services import rich_message as R


@dataclass(frozen=True)
class Card:
    blocks: list
    html: str


STATUS = {
    "pending": "🕒 Pending",
    "completed": "✅ Completed",
    "review": "⚠️ Review",
    "excused": "🛡 Excused",
    "bye": "— Bye",
    "missed": "❌ Missed",
    "protected": "🛡 Protected",
}
CARDS = {
    "none": "—",
    "yellow": "🟨 Yellow",
    "final_warning": "🟨 Final warning",
    "tournament_only": "🟥 Tournament only",
    "admin_review": "⚠️ Admin review",
}


def _header(*labels):
    return [R.cell(R.bold(label), header=True) for label in labels]


def _table(header, rows):
    return R.table([header, *rows], bordered=True, compact=True)


def activity_card(name, day, entries, deadlines=()):
    counts = Counter(status for _, status, _ in entries)
    summary = (f"{counts['completed']} completed · {counts['pending']} pending · "
               f"{counts['review']} review · {counts['missed']} missed")
    exemptions = (f"{counts['bye']} bye · {counts['excused']} excused · "
                  f"{counts['protected']} protected")
    title = f"🏏 {name} · DAILY ACTIVITY"
    blocks = [R.heading(title, size=2), R.paragraph(f"{day} · IST"),
              R.paragraph(R.bold(summary)), R.paragraph(exemptions)]
    html = [f"<b>{escape(title)}</b>", f"{escape(day)} · IST",
            f"<b>{escape(summary)}</b>", escape(exemptions)]
    blocks.extend(R.paragraph(line) for line in deadlines)
    html.extend(escape(line) for line in deadlines)
    rows = []
    for team, status, card in entries:
        label = STATUS.get(status, status)
        discipline = CARDS.get(card, card)
        rows.append([R.cell(R.bold(team)), R.cell(label), R.cell(discipline)])
        html.append(f"<b>{escape(team)}</b> · {escape(label)} · {escape(discipline)}")
    if rows:
        blocks.append(_table(_header("TEAM", "STATUS", "CARD"), rows))
    footer = "Daily target: 1 released fixture. Discipline requires verified responsibility."
    blocks.append(R.footer(footer))
    html.append(f"<i>{escape(footer)}</i>")
    return Card(blocks, "\n".join(html))


def fitness_card(name, entries):
    title = f"🩺 {name} · SQUAD FITNESS"
    blocks = [R.heading(title, size=2),
              R.paragraph("Fitness · Energy · Match sharpness / 100")]
    html = [f"<b>{escape(title)}</b>", "Fitness · Energy · Match sharpness / 100"]
    rows, loads = [], []
    load_html = ["<b>Workload · 1h / 24h / 72h / 7d</b>"]
    counts = Counter()
    for player, f, injured, evidence in entries:
        if injured:
            symbol, condition = "🚑", "Unavailable"
        elif not evidence:
            symbol, condition = "⚪", "No recorded workload"
        elif f.fitness < 65:
            symbol, condition = "🔴", "High fatigue"
        elif f.fitness < 80:
            symbol, condition = "🟡", "Tired"
        else:
            symbol, condition = "🟢", "Fit"
        counts[condition] += 1
        label = f"{symbol} {player}"
        values = (f.fitness, f.energy, f.sharpness)
        display = tuple(str(v) if evidence else "—" for v in values)
        rows.append([R.cell(label), *[R.cell(v, align="right") for v in display]])
        html.append(f"<b>{escape(label)}</b> · {' / '.join(display)}")
        if evidence:
            windows = (f.load_1h, f.load_24h, f.load_72h, f.load_7d)
            load_text = " / ".join(str(v) for v in windows)
            loads.append([R.cell(player), R.cell(load_text, align="right")])
        else:
            load_text = "No recorded workload"
            loads.append([R.cell(player), R.cell("—")])
        load_html.append(f"{escape(player)} · {escape(load_text)}")
    summary = (f"{counts['Fit']} fit · {counts['Tired']} tired · "
               f"{counts['High fatigue']} high fatigue · {counts['Unavailable']} unavailable · "
               f"{counts['No recorded workload']} no evidence")
    blocks.append(R.paragraph(R.bold(summary)))
    html.insert(2, f"<b>{escape(summary)}</b>")
    blocks.append(_table(_header("PLAYER", "FIT", "ENG", "SHP"), rows))
    blocks.append(R.details("📈 Workload · 1h / 24h / 72h / 7d",
                            [_table(_header("PLAYER", "WORKLOAD"), loads)]))
    legend = ("🚑 unavailable · 🔴 high fatigue · 🟡 tired · 🟢 fit · ⚪ no evidence. "
              "Workload = balls faced + 2 × balls bowled. Missing evidence is not a measured fitness score.")
    blocks.append(R.footer(legend))
    html.extend(["", *load_html, "", f"<i>{escape(legend)}</i>"])
    return Card(blocks, "\n".join(html))


def strict_help_card():
    title = "🛡 Strict daily discipline"
    commands = [
        ("/ctstrict teams #TOUR", "List franchise IDs"),
        ("/ctstrict confirm #TOUR YYYY-MM-DD TEAM_ID TELEGRAM_ID evidence",
         "Confirm verified responsibility"),
        ("/ctstrict excuse #TOUR YYYY-MM-DD TEAM_ID reason", "Record an exemption"),
    ]
    blocks = [R.heading(title, size=2),
              R.paragraph("Bot admins only · verify responsibility before taking action."),
              _table(_header("OFFENCE", "ACTION"), [
                  [R.cell("1"), R.cell(CARDS["yellow"])],
                  [R.cell("2"), R.cell(CARDS["final_warning"])],
                  [R.cell("3"), R.cell(CARDS["tournament_only"])],
                  [R.cell("4+"), R.cell(CARDS["admin_review"])],
              ])]
    html = [f"<b>{title}</b>", "Bot admins only · verify responsibility before taking action.",
            "1 · 🟨 Yellow", "2 · 🟨 Final warning", "3 · 🟥 Tournament only",
            "4+ · ⚠️ Admin review", ""]
    commands_blocks = []
    for command, purpose in commands:
        commands_blocks.extend([R.paragraph(R.bold(purpose)), R.paragraph(R.code(command))])
        html.extend([f"<b>{escape(purpose)}</b>", f"<code>{escape(command)}</code>"])
    blocks.append(R.details("⌨️ Admin commands", commands_blocks, is_open=True))
    footer = "A missed deadline alone does not establish fault. No automatic points deductions."
    blocks.append(R.footer(footer))
    html.append(f"<i>{escape(footer)}</i>")
    return Card(blocks, "\n".join(html))


def teams_card(name, entries):
    title = f"👥 {name} · FRANCHISE IDs"
    rows = [[R.cell(str(team_id), align="right"), R.cell(team)]
            for team_id, team in entries]
    blocks = [R.heading(title, size=2)]
    if rows:
        blocks.append(_table(_header("ID", "TEAM"), rows))
    html = [f"<b>{escape(title)}</b>"]
    html.extend(f"<code>{team_id}</code> · {escape(team)}" for team_id, team in entries)
    return Card(blocks, "\n".join(html))


def decision_card(name, day, team_id, status, card):
    title = f"🛡 {name} · DECISION RECORDED"
    fields = [("Matchday", f"{day} · IST"), ("Team ID", str(team_id)),
              ("Status", STATUS.get(status, status)), ("Card", CARDS.get(card, card))]
    blocks = [R.heading(title, size=2),
              _table(_header("FIELD", "DECISION"),
                     [[R.cell(key), R.cell(value)] for key, value in fields]),
              R.footer("Decision recorded in the admin audit log.")]
    html = [f"<b>{escape(title)}</b>"]
    html.extend(f"<b>{escape(key)}</b>: {escape(value)}" for key, value in fields)
    html.append("<i>Decision recorded in the admin audit log.</i>")
    return Card(blocks, "\n".join(html))
