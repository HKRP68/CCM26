# Players in their team's jersey

With the CMU Season 7 graphics, the cards show every player as a drawn head in the team's own jersey.

## Turn it on

1. Website → the tournament → **Players and jerseys**.
2. Upload the ZIP with the artwork. Each picture is a head with a transparent background, called `p` and the player's ID: `p1340.webp` or `p1340_Virat_Kohli.png`, in any folder. A `players.json` in the ZIP is used to check that every picture goes to the right player; one whose name doesn't match is left out and named in the message.
3. Look at **See the squad** for each team.

One new player later: upload only that picture. **Remove all artwork** brings back photos and team logos.

The artwork belongs to whoever drew it. It is kept in the bot's database (`stored_assets`, keys `data/player_art/…`) and is never written to disk or to this repository, which is public. The line about the artist ("Artwork by CREX") is under every picture that shows it, and at the foot of the Stats HQ pages with faces; it can be changed on the same page.

## Where the jerseys show

- Playing XI, Player of the Match, match summary, milestones, Orange and Purple Cap, player of the day, Team of the Day, rivalry matches, trades, and the tables Stats HQ sends.
- Faces in Stats HQ. In a tournament with the Season 7 graphics they wear the jersey; elsewhere only the head is shown.

What a card shows for a player, in this order: the picture the team's owner chose (below), the drawn head in the jersey, the player's uploaded photo, the back of the jersey with name and number. Teams that are not one of the 15 franchises keep photos and logos.

## Shirt numbers

Everybody has a number from 1 to 99 that no team-mate has. Owners change them in Stats HQ → My club → **Shirts and pictures**. A number an owner chose is kept until the player leaves; one the bot gave can move when an owner wants it for someone else.

## An owner's own picture

The owner or a co-owner can use another picture for a player of their squad.

- **In the Stats HQ bot, in private:** send the PNG as a **File**, then reply to it with `/playerphoto Aiden Markram`. The command can also be the text under the file. `/playerphoto Aiden Markram remove` brings the usual picture back.
- **In Stats HQ:** My club → **Shirts and pictures** → tap a player → **Choose a picture**.

The owner says whether it is a **drawing** (a head; the bot cuts off the shoulders and puts the team's jersey on it) or a **photo** (shown as it is; no jersey is ever put on a real photo), sees it on a card and presses **Use it**.

Then an admin decides. The main bot sends the card to the bot admins and approval reviewers with **Approve**, **Reject** and, for a drawing, **It is a real photo: approve without jersey**. The same is on the website under Players and jerseys → Pictures from team owners, where a picture can also be taken off later. Stats HQ tells the owner, with the reason when it was rejected. Until then the cards stay as they are; after it they change within about a minute.

A picture needs a clear background, 200 to 4500 pixels a side and at most 8 MB. One waits for each player at a time, and one person can send 25 a day. It belongs to the franchise: when the player moves, it doesn't go with them. The artist's line is not shown for it.

## Posts in the channel

- An owner names a new captain: the captain's card is posted by itself, once for each captain of a team.
- On Players and jerseys: **Post all captains**, **Post squad**, **Post signing**.

They go to the tournament's channels and to the news channel chosen on Match days. The main bot sends them.

## For developers

- `services/player_art.py`: upload, index (remembered for a minute), credit line.
- `services/shirts.py`: numbers; chosen ones are in the franchise's `broadcast_branding_json` under `shirts`, so no new column is needed.
- `services/s7/kit.py`: head and jersey put together. `services/s7/players.py`: captain, signing, squad and captains cards, and the channel queue.
- `services/own_pictures.py`: owners' pictures, in the table `team_player_pictures` (made by the main bot at its start). `handlers/stats_pictures.py` is the command and the news to the owner in Stats HQ, `handlers/own_pictures.py` the admins' buttons in the main bot.
- `tools/build_s7_kits.cjs` draws the 45 files in `assets/cmu_s7/kits`. Run it after changing a design.
- Tests: `tests/test_player_jerseys.py`, `tests/test_own_pictures.py`, `tests/statshub_shirts_ui_test.cjs`.
