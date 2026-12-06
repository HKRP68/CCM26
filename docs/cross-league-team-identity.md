# Cross-league team identity isolation

Fixes the Challenge Data bug where teams in **different leagues** that share a
name or short name could resolve to the **same** squad, branding or team-specific
data. Identity is now the immutable `ChallengeTeam.id`, scoped by
`ChallengeLeague.id`; a team name or short name is never used as a global
identifier.

## Root cause

The data model was already sound. `ChallengeTeam` names are unique only *within*
a league (`ix_challenge_team_league_name` on `(league_id, name)`), `short_name`
is not unique at all, `ChallengePlayer.team_id` is a hard FK, and
`UserTeamLastXI` is keyed by `(user_tg_id, team_id)`. Nothing in storage could
confuse two leagues' teams.

The bug lived in the **resolution logic**. The challenge/match flow tracked each
side by its team **name** and re-resolved the `ChallengeTeam` row on every read:

```
name  ──► ChallengeTeam WHERE name = ? AND league_id = (re-resolve league key)
```

The league id came from re-resolving a league **key** (short code / command /
name). Two failure modes followed:

1. **League resolution returns `None`.** The code then *dropped* the `league_id`
   filter and ran an unscoped, global `WHERE name = ?` `.first()`, handing back
   whichever same-named team was entered last — its roster, logo, colour and
   short code, from a different league. This was the live cross-contamination.
2. **Ambiguous league key.** Two active leagues sharing a short_code/command
   could resolve to the wrong one.

Affected resolvers:

| Location | Symptom |
|---|---|
| `handlers/challenge.py` `_query_team_players` | wrong squad loaded for a side |
| `handlers/challenge.py` `_team_short_code` | wrong short code / branding |
| `handlers/challenge.py` `_resolve_team_id` / `_league_squad_sizes` | saved-XI + bot-pick keyed across leagues |
| `handlers/cipl_play.py` `_resolve_challenge_team_id` / `_resolve_team_identity` | wrong scorecard code / colour |
| `services/card_identity.py` `_challenge_team` | wrong crest / colour on cards |
| `services/bot_xi_builder.py` `build_league_team_xi` | wrong squad for an /lpmulti league team when no league id |

## The fix

### 1. A single strict resolver — `services/challenge_identity.py`

`resolve_team(session, *, team_id, team_name, league_id, league_key)`:

- **`team_id` is authoritative.** If a league is also known, the team must
  belong to it or the result is `None` — a team id is never honoured against the
  wrong league (requirement: *validate that the selected team belongs to the
  expected league*).
- **League-scoped name** is the only fallback, and only when a concrete league
  resolves. The `(league_id, name)` unique index makes it exact.
- **Never an unscoped, cross-league name scan.** No league ⇒ `None`, so the
  caller shows an empty roster / requires reselection instead of borrowing
  another league's team (requirement: *never fall back to an unscoped team-name
  lookup when league resolution fails*).

Plus `resolve_league`, `team_in_league`, `resolve_team_id`.

### 2. Persist ids from the moment a team is selected

`handlers/challenge.py` `_pin_team_identity` stores `{side}_team_id` and
`{side}_league_id` on the draft the instant a team is chosen — in the
interactive picker callback, the vs-bot path, and the CL-Tour / championship
launch builders. `/cmulti` already pinned `{side}_league_id` per side; the team
id now joins it. `_side_team_id` reads it back.

Every later step prefers the pinned id: `_resolve_team_id`, `_query_team_players`,
`_team_short_code`, `_league_squad_sizes`, and the cipl_play scorecard identity
resolvers. Saved XIs (`UserTeamLastXI`) were already keyed by `team_id`; the
pinned id makes the lookup exact.

### 3. Match state serialization / restoration

At toss, `handlers/cipl_play.py` writes `challenge_team_by_user`
(`user_id → ChallengeTeam.id`) onto the match state for **all** league matches,
not just tournaments. It is JSON-serialized with the state and read back on
resume, so scorecards, crests, colours and statistics resolve by id across a
restart. `_cipl_challenge_team_id` consults it (after the tournament mapping),
and it feeds `inn1/inn2_challenge_team_id` into `card_identity.summary_visuals`,
which already resolves crest/colour id-first.

### 4. Admin Challenge Data

- **Copy** (`admin.py`, action `copy_teams`) already created a fresh
  `ChallengeTeam` (new id) and fresh `ChallengePlayer` rows (new assignment ids)
  while carrying `source_player_id` forward — so the mutable league squad is
  independent but the master Player card is shared. Verified, unchanged.
- **Edit / add / remove / import** are all scoped by both `league_id` and
  `team_id` (`_get_team_or_404`, `team_id == team.id`). Verified, unchanged.
- **Debug fields:** the team-detail page now shows the league name, league id
  and team id, with a note that edits/imports/copies affect that Team ID only.

### 5. Legacy references

A draft or tournament entry without a pinned/stored id is resolved only through
an exact, unambiguous, league-scoped name lookup (`challenge_squad.tournament_team`
and the strict resolver). If that cannot single out one team, resolution returns
`None` and the team must be reselected — never a global guess.

## Data integrity audit

`tools/audit_challenge_identity.py` is **read-only** and repairs nothing. It
reports, for manual review:

1. Active leagues sharing a normalized short_code/command (ambiguous keys).
2. Team names / short names shared across leagues (now *allowed* —
   informational count).
3. Dangling `ChallengePlayer.team_id` (FK makes this impossible on a healthy
   schema).
4. **Contaminated saved XIs** — `UserTeamLastXI` rows whose `team_id` is gone or
   whose saved `player_ids` include players not on that team. These degrade
   gracefully at read time (`_valid_saved_subset` drops foreign ids) but are
   flagged for cleanup.
5. Legacy `TournamentTeam` entries without `challenge_team_id`: split into
   *reliably repairable* (exactly one league-scoped name match) and *needs
   reselection* (zero or several).

Run: `python tools/audit_challenge_identity.py` (add `--json` for machine output).

No stored Challenge Data is reset, deleted or rebuilt. Existing primary keys and
foreign keys are reused. Because `ChallengePlayer.team_id` and
`UserTeamLastXI.team_id` are already id-based FKs, no data migration is required;
the contamination was in transient resolution, not in stored rows.

## Canonical reference (human-readable, id is the truth)

A readable address for a squad whose **ids** — not names — are what resolve it.

```
IPL#7/SRH#42
└─┬─┘ └─┬─┘
 label  real ChallengeLeague.id / ChallengeTeam.id
```

Implemented in `services/challenge_identity.py`:

- `canonical_ref(team, league=None)` → `"IPL#7/SRH#42"` (short name/name are a
  label; `#<id>` is the identity). Falls back to `"SRH#42"` with no league.
- `parse_ref(text)` → `{"league_id", "team_id"}`, reading only the `#<digits>`
  (or pure-integer) tokens. Accepts `IPL#7/SRH#42`, `SRH#42`, `#42`, `7/42`,
  `42`. A bare name returns `None`.
- `resolve_ref(session, text, expected_league_id=None)` → strict `ChallengeTeam`
  resolution; `expected_league_id` (when given) is enforced, so a reference to a
  team in another league is rejected rather than retargeted.
- `looks_like_ref(text)` → only input containing `#` or `/` is treated as a
  reference, so ordinary name input is untouched.

Because the reference carries the ids, it is **rename-proof** (a renamed team
keeps the same `#id`) and **collision-proof** (two leagues both called "IPL" are
told apart by `#7` vs `#9`).

Wired in:

- **Admin team search** (`services/challenge_squad.matches`) accepts a reference
  and resolves by team id.
- **Squad import** (`TEAM NAME | PLAYER | VERSION`): a `TEAM NAME` cell that is a
  reference targets that exact existing team *in the current league*. The import
  never creates a team from a reference, and a reference pointing at another
  league's team is reported, not retargeted.
- **Admin team-detail page** shows the reference (copy-paste ready) alongside the
  league id / team id debug fields.

## Requirement checklist

| Requirement | Status |
|---|---|
| Identical names / short names across leagues allowed | ✅ unchanged DB + strict id resolution |
| Names/abbreviations never global identifiers | ✅ `challenge_identity` never scans across leagues |
| `ChallengeTeam.id` authoritative | ✅ pinned at selection, preferred everywhere |
| Validate team belongs to expected league | ✅ `resolve_team` / `team_in_league` |
| No unscoped fallback when league resolution fails | ✅ returns `None` instead |
| Persist host/target team & league ids from selection | ✅ `_pin_team_identity` |
| Propagate ids through match flow + state serialize/restore | ✅ `challenge_team_by_user` |
| `/cmulti` identically named teams can play each other | ✅ (regression-tested) |
| Copy → independent team + player ids, shared master card | ✅ verified |
| Admin edit/import/remove affect selected team id only | ✅ verified |
| Admin team detail shows league name / id / team id | ✅ added |
| Do not reset/delete/rebuild; reuse PKs/FKs | ✅ no migration |
| Report ambiguous records for manual review | ✅ audit tool |

## Tests

Extended `tests/test_cipl_multi_league.py` (`StrictTeamIdentityTests`) and
`tests/test_challenge_data_import.py` with cross-league regression and
failure-path cases: same full name, same short name, same full+short name,
empty-squad non-inheritance, invalid/mismatched league (no global lookup),
duplicate league codes vs pinned ids, rename-preserves-squad, pinned-id driven
queries, copy independence + shared master card, and squad-edit isolation.

Baseline (pre-change) on the identity suite: `1 failed, 184 passed` — the one
failure (`test_picker_blocks_tick_the_rules_the_text_ticks`) is pre-existing and
unrelated. After the fix the same one failure remains and all new tests pass.
