# Tournament team ownership, fixed pitches & the fixture card

Three rules a Challenge League Tournament — including one published from a
Tournament Draft — can now enforce, plus the read-only card players follow it
with. Every one of them is **opt-in**: a tournament that doesn't turn them on
behaves exactly as it did before.

| Rule | Column | Default |
| --- | --- | --- |
| A team may only be played by the people who run it | `tournaments.enforce_team_owner` | off |
| Each fixture fixes the pitch it is played on | `tournaments.pitch_mode` | `host` (the host picks) |
| Overseas Rule for this tournament | `tournaments.overseas_rule_mode` | `inherit` |

---

## 1. One team, one owner — and any number of co-owners

`TournamentTeam` carries `owner_tg_id` + `owner_name`, plus
`co_owner_ids_json`: a JSON list of extra **Telegram ids** who run the same
team. Telegram ids, for the same reason a Lets Play participant is one: an admin
assigns them from a list, and some of those people have never run `/debut`.

**The owner and its co-owners are equals** for every check the tournament makes
— any of them may pick the team, play its fixtures, and see its remaining
matches under "Your next matches". The owner is distinguished only by being the
name shown on the team. This mirrors `DraftTeam`, which has had co-owners since
the draft's own `/pick` flow.

With **Team ownership** ticked on the tournament's Manage page:

* the tournament command refuses anyone who neither owns nor co-owns a team in
  the field, and refuses a challenge whose *opponent* has none either — checked
  before a picker is even opened, so nobody finds out one tap later;
* the team picker only shows the teams that player may field;
* the pick itself is re-checked when it arrives, so a stale card or a replayed
  button can't get around the hidden keyboard.

A team **nobody runs stays open to everybody**. That is deliberate: a
half-assigned tournament must never lock its own players out of the teams an
admin simply hasn't got to yet. "Nobody runs it" means no owner *and* no
co-owners — so clearing a team's owner leaves its co-owners in charge rather
than handing the team back to the whole chat, and promoting a co-owner to owner
drops them from the co-owner list instead of listing them twice.

Admins set co-owners from the same row as the owner on the Manage page: a
comma-separated box of Telegram ids. Blanks, duplicates, non-numbers and the
owner's own id are all ignored, so the raw box can be pasted straight in.

### Draft tournaments get their owners for free

A Challenge League published from a Tournament Draft already knows who runs each
franchise — `DraftTeam.owner_tg_id` and `DraftTeam.co_owner_ids_json`. Adding a
team to a tournament inherits both, and **👤 Inherit owners from the draft** on
the Manage page back-fills a tournament that was built before them. It never
overwrites an assignment made by hand — a team that already has an owner *or* a
co-owner is left alone entirely.

---

## 2. The pitch is a property of the fixture

`TournamentMatch` carries `pitch_type`, `home_team_id` and `venue`. What fills
them is the tournament's `pitch_mode`:

| Mode | What the generator stamps | What the host sees |
| --- | --- | --- |
| `host` | home side only | the pitch picker, as before |
| `fixture` | a random surface per fixture | the pitch, announced — no picker |
| `home` | the **home team's** `home_pitch`, random where none is declared | the same |
| `ground` | home side only; the pitch is one of the **home team's three**, settled by `services/home_ground.take` just before the toss | the pitch and how worn it is ([rules](stats-bot.md#your-home-ground)) |

In the fixed modes setup skips the pitch step entirely: the surface is
announced with its full Pitch Report and the draft goes straight to Playing XI
selection. The guest keeps their **❌ Deny Match** button — it moves onto the
announcement card, which is where it used to live.

The fixture stays the authority right up to the toss: when the match reserves
its fixture, the surface is re-read from the row actually reserved (and the
weather conditions rebuilt with it), so an admin edit between setup and the toss
can't leave a match played on a pitch the fixture didn't fix.

**What is never rewritten:** a match that has been played. `assign_fixture_venues`
only touches fixtures still `scheduled`; a completed one keeps the surface it was
played on, and `set_fixture_pitch` refuses it outright.

Admins edit both per fixture on the **Schedule** page (🏠 home side, 🌱 pitch),
or re-roll every unplayed pitch at once with **Re-roll pitches**.

### Home teams

The round-robin generator makes slot 1 the home side. The circle method already
mirrors the slots in a double round-robin, so each pair gets one home leg each
with no extra bookkeeping. Swapping a team out of a fixture moves the home flag
with it, so `home_team_id` is always one of the two sides — or `NULL` for a
neutral venue.

---

## 3. Overseas in the XI, per tournament

In **Admin → Tournament → Challenge League → Tournament Settings**, choose how
the tournament applies the Challenge League's overseas rule.

- **Inherit League Rules** uses the league's current mode and limits.
- **No Overseas Rule** disables nationality checks for this tournament's Playing
  XIs and Impact Player substitutions.
- **Custom Overseas Restrictions** applies this tournament's minimum and maximum
  and the IPL-style Impact Player rule. A blank bound uses the league's effective
  bound. A maximum of zero permits only domestic players.

Changing the mode keeps the tournament's saved custom limits. The league's
configuration and the rules of other tournaments are independent.

---

## 4. What players see

Four read-only commands, open to anyone, all showing the **active** Challenge
League Tournament:

| Command | Shows |
| --- | --- |
| `/ctour` (`/ctournament`) | the hub — overview, with tabs for the rest |
| `/cttable` (`/ctpoints`) | points table with net run rate |
| `/ctfixtures` (`/ctfix`) | the schedule |
| `/ctteams` | the field, who owns each team, and how many co-owners (🤝) |
| `/ctinjuries` (`/ctinjury`) | the treatment room — see [tournament-injuries.md](tournament-injuries.md) |
| `/clsd <TEAM NAME>` (`/clschedule`, `/ctsd`) | one team's whole tournament — see §5 |

A league can publish its **own alias** for the hub:
`ChallengeLeague.fixtures_command` (e.g. `/iplfixtures`), set next to the
tournament command on the league's admin page. Unlike the tournament command —
which *starts* a match and is gated to approved players — the fixtures command
is read-only and ungated.

These are deliberately **not** in Telegram's slash menu: both menu scopes
are at Telegram's 100-commands-per-scope ceiling, and pushing one over silently
truncates somebody else's command off the tail. They are advertised in `/help`,
from the hub's own buttons, and by whatever alias a league sets.

### The fixture card

```text
🗓️ Summer Trophy — Fixtures

Your next matches
M3  ⚪ Alpha 🏠 vs Delta · 🌱 Dusty

Full schedule
M1  ✅ A̶l̶p̶h̶a̶ ̶v̶s̶ ̶B̶r̶a̶v̶o̶ — Alpha won by 12 runs
M2  🔴 Charlie 🏠 vs Delta — in progress
M3  ⚪ Alpha 🏠 vs Delta · 🌱 Dusty

🏠 home side · 🌱 the pitch this match must be played on · struck-through matches are done.
```

A completed fixture is **struck through** and carries its result; a live one is
flagged in progress; an unplayed one shows the surface it is pinned to. When the
viewer owns *or co-owns* a team, their own remaining fixtures are pulled out on
top — the thing a team owner actually opens this for.

---

## 5. One team's schedule — `/clsd <TEAM NAME>`

`/ctfixtures` is the competition seen from above: every fixture, in order, with
the viewer's own pulled to the top. That is the wrong shape for the question a
team owner actually opens the bot for — *what do we play next, and how are we
doing?* — because their three remaining matches are scattered through forty
lines belonging to everybody else, and "Your next matches" only exists for
someone an admin has already assigned to a team.

`/clsd` answers that question for one **named** team:

```text
🗓️ Alpha 👈 your team — Summer Trophy
📊 #2 · 5P 3W 2L 0T · 6 pts · NRR +0.412
📈 Form: 🔴 🟢 🟢 🟡 🟢  (oldest → latest)
👤 Ana 🤝 +1
🏟️ Home pitch: 🌱 Green

Next up (2 to play)
M7  ⚪ 🏠 vs Delta · 🌱 Dusty
M11 ⚪ ✈️ at Bravo

Results
M1  ✅ WON 🏠 vs Bravo — Alpha won by 12 runs
M4  ❌ LOST ✈️ at Charlie — Charlie won by 4 wickets

🏠 home · ✈️ away · 🌱 the pitch this match must be played on.
```

Four things about it are deliberate:

* **Every line is written from that team's side.** A completed fixture reads
  `WON` or `LOST`, not "team1 beat team2", and `🏠 vs` / `✈️ at` rather than
  "the home flag is on the left". Both are the same underlying row read from one
  dressing room instead of from above.
* **It takes the name, not ownership.** A captain can scout the side they are
  about to face, and a chat can look up any team without every team in the field
  having been assigned an owner first. Ownership only decides whether the card
  is badged *your team* — and whether a bare `/clsd` (no name) goes straight to
  your own.
* **The name is matched the way people type it.** Case and stray spaces are
  ignored; `MI` finds *Mumbai Indians* through the admin's `short_name` or the
  initials; a prefix resolves when it is unambiguous. When a query genuinely
  could mean two teams it offers buttons rather than guessing — guessing shows
  somebody the wrong schedule and they act on it. Typing a full name that is
  also the prefix of another team still lands on the one that was typed.
* **It reads the Lets Play tournament too.** Both kinds store their teams and
  fixtures in the same two tables, so one card serves both and a player in a
  chat running a Lets Play tournament gets an answer rather than "no tournament
  is active".

Like the other follow-along commands it is read-only, open to anyone, and out of
Telegram's slash menu — both scopes are at the 100-command ceiling.

---

## Tests

* `tests/test_tournament_team_schedule.py` — `/clsd`: finding the team somebody
  typed (case, initials, prefixes, ambiguity), form read from that team's side,
  and the card itself.
* `tests/test_tournament_rules.py` — the rules: ownership and co-ownership,
  draft inheritance, the three pitch modes, overseas inheritance, and the
  rendered card.
* `tests/test_tournament_team_lock.py` — the bot flow: the picker refusing a
  team that isn't yours, and the fixture's surface being found from team names.
