# Working agreements for AI agents in CCM26

These apply to every session, not just long ones.

## Session handover — keep `AI_HANDOVER.md` current

A session can hit a usage limit without warning, so `AI_HANDOVER.md` is written
as the session goes, never saved up for the end. **After every significant
implementation step**, update it with:

- **Completed work** and **pending work**, so the next session knows where the
  line is.
- **Modified files** — what changed in each, and why.
- **Known bugs**, including pre-existing failures that are *not* this session's
  fault. Say how they were verified as pre-existing (for example `git stash`).
- **Test results** — the exact commands and their outcomes, including any
  environment setup the tests need that the repo does not declare.
- **The exact next implementation step**, concrete enough to start from cold.

Then **commit and push to the current development branch.** Do not batch several
steps into one push: the point is that an interrupted session leaves usable work
behind.

## Branches

- Commit and push to the session's development branch only.
- **Never push unfinished changes to the production branch** (`main`). No
  exceptions, including "it's only a small fix".

## Testing

- `requirements.txt` does not list `pytest-asyncio`, which the async suites
  need: `pip install "pytest-asyncio<1"`.
- There is no `pytest.ini`, so run with `--asyncio-mode=auto`.
- `pip install -r requirements.txt` needs `--ignore-installed blinker` on a
  Debian-based image.
- Record a **baseline** before changing anything. This repo has pre-existing
  failures and some cross-suite pollution via `tests/_module_swap.py`
  (`tests/test_match_handover.py` passes alone and fails in a combined run), so
  "no new failures" is only meaningful against a baseline you took yourself.
