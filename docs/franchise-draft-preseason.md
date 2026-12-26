# CMU S7: Performance Draft & Trade / Retain

Open the existing **Franchise Draft → Trade & Retain** tab. This is a new opt-in
preset, not a second draft engine. Ordinary Franchise Auctions and drafts keep
their existing behavior.

## S7 setup (current season ID 30)

- Source: completed CMU S6 auction 29 / league 24 / tournament 18.
- Current 15 franchise identities and owners are preserved. 20 slots per team,
  120 Cr starting purse. Each previous squad card is an unsigned exclusive
  retention right; no team is charged until it confirms a contract.
- Include all 421 S6 auction cards, including 289 S6 squad cards; add only these 12 existing Special Star catalogue cards. Enter them in the setup's optional
  additional catalogue IDs field:

```text
1465, 1466, 1462, 1581, 1457, 1587, 1482, 1478, 1490, 1491, 1499, 1497
```

- Prior completed CMU main tournaments: 8, 10, 13, 15, 16, 18. Do not select
  qualifier or demo events. Exact catalogue player ID is the performance join;
  do not merge different cards based on names or fill missing data.
- Suggested final roster minima: BAT 4, BOWL 4, AR 2, WK 2; 4 rated <=83.
  Existing explicit admin role/rating rules are preserved.

## Trade and retention

| Overall | Maximum retained | Price |
| --- | ---: | --- |
| 93–96 | 2 | Performance quote |
| 90–92 | 2 | Performance quote |
| 86–89 | 2 | Performance quote |
| 85 or lower | 1 | Free |
| 97+ | 0 | Draft only |

Owners/co-owners can choose an exact previous right, preview its price, retain,
or reverse/refund the contract while the window is open. They may offer a
1-for-1 swap of **unsigned** previous rights to another franchise; a verified
receiving owner/co-owner approves. Neither team pays trade cash; signing the
acquired right still deducts its quoted retention value and occupies the
appropriate band. Retained players must be released before their right can
move. No one can accept their own offer. Unanswered offers expire after two
days or when the single window closes. Rights never change historical squads.

After closing the window, all unsigned cards are available to all franchises.
The existing fixed-price rotating draft starts only then, with the remaining
purses/slots. Bind the real Telegram group before start. Existing readiness,
clock, pick/skip, queue, auto-fill, rules, ledger, publication and undo remain.

## Pricing

Use the recovered November formula: base + 70% last-season adjustment + 30%
overall CMU main-seasons adjustment. For each period:
C = clamp((matches - 3) / 12, 0, 1); metric scores use the agreed linear
normalizations and role-weighted 0–100 scores. Positive/negative caps per
tier (lakh): 93+ 450/300, 89–92 400/250, 85–88 300/200, <=84 200/150.
Prices are rounded to the nearest 50 lakh, with a 50 lakh minimum. Missing
stats or <=3 matches have zero adjustment for that period. Overall includes
S6. A zero-wicket bowling sample is not missing evidence.

96:23, 95:21, 94:19, 93:17, 92:15, 91:13, 90:11, 89:9, 88:8, 87:7, 86:6,
85:5, 84:4, 83:3.5, 82:2.5, 81:2, 80:1.5 Cr. 75–79:1 Cr, <=74:0.5 Cr.
97/98/99:25/27/29 Cr. This is a proposed base ladder, not the final quote.
Performance values are saved in existing per-lot custom prices; never
reprice a signed retained contract. Use performance reprice after adding
players, or the pre-existing rating/custom price controls to make deliberate
admin corrections. The 12 Special Star IDs above all exist in the catalogue; other proposed additions are excluded.

## Review and deployment

The production Neon S7 draft was not modified. A separate Neon review branch
`cmu-s7-draft-review` seeded the preset (433 queued cards, 289 rights, 12 Special Star additions, 15 teams,
unchanged purse). This branch is not production and should not receive live
draft activity. After review and deployment, run the website setup action on
the actual S7 draft, review its price preview and confirm once. Set the initial order below in Draft Settings → Set Initial Rotating Order. No direct SQL
migration or catalogue changes are required.

## S7 opening order (reverse frozen S6 Stage 1 standings)

Kochi Tuskers Kerala | Hastinapur Yodha | Atlético Kolkata Thunderbolts | Guwahati Gladiators | Trichy Titans | Hyderabad Lions | Vindhya Imperials | Los Reyes Jaipur | Tamil Nadu Dragons | Rajasthan Obsidian | Dehradun Blaze | Prayagraj Archers | Lucknow Nawabs | Gujarati Sherrs | Bihar Babuaans

The existing rotating order is staged; an optional squad-size checkpoint / retention-compensation mode is a proposal, not enabled. The review branch withdrew the other 28 additions using the existing unsold pool status. No catalogue or production rows were changed.
