# Field settings

In `/cipl` and `/letsplay` the bowling captain sets a field for the over. Each
phase has its own set, plus ⚖️ Standard, which changes nothing.

| Phase | Field | Good against | Weak against |
|---|---|---|---|
| ⚡ Powerplay | 🎯 Slip Cordon | Defensive, Balanced | Ultra |
| | 🔒 Tight Ring | Rotate | Balanced, Aggressive |
| | 🏃 Two Sweepers | Aggressive, Ultra | Defensive, Rotate |
| 🌀 Middle | 🪤 Catching Trap | Defensive, Balanced | Ultra |
| | 🕸 Choke Ring | Rotate | Aggressive, Ultra |
| | 🌊 Spread Field | Aggressive, Ultra | Defensive, Rotate |
| 🔥 Death | 🛡 Boundary Riders | Ultra | Balanced, Rotate |
| | 🎳 Yorker Field | Aggressive, Balanced | No clear weakness |
| | 🎲 Ring Gamble | Defensive, Rotate | Ultra |

## How it is played

* The field buttons are on the bowling-plan card, above the plans. A tap ticks
  the field and redraws the ground picture. It is not a turn: the plan is still
  to be picked and the two-minute clock keeps running.
* The field stays until it is changed or the phase ends, then it is Standard
  again. The other side starts the second innings on Standard.
* **The batting captain sees the field, never the plan.** Their card carries the
  same picture and words.
* The over summary names a field other than Standard and says how it did, from
  the score alone.
* In the Mini App both plan sheets draw the ground; the bowling captain's has the
  buttons.
* The bot sets a field by scoring the over each one leads to
  (`bot_captain.pick_field`), and it bats knowing the field.

T20 and The Hundred only. ODI, Test, ISPL, 3TC and event matches have rules of
their own, and a match already running when this was deployed finishes without
fields.

## Where it lives

| | |
|---|---|
| Fields, effects, positions | `engine/field_settings.py` |
| Applied to a ball | last gameplay hook in `cipl_match.simulate_over` |
| Buttons and cards | `handlers/cipl_play.py`: `submit_field`, `_bowl_approach_card` |
| Picture | `services/field_card_image.py`, sent like the ISPL board |
| Mini App | `mountField` in `static/cricket/approach.js`, data from `crickidex_arena._field_payload` |

`CC_FIELD_SETTINGS=0` turns it off, for live matches too.

## Balance

`python tools/field_balance.py` prints what every field is worth. Run it after
touching a number. `tests/test_field_settings.py` fails if one field becomes the
answer to everything, or if a card claims a match-up that is not true.
