"""Broadcast prose over reconciled cricket evidence, with no simulation changes.

The model writes one short original editorial reaction per recorded delivery.
Numbers and named score facts are appended locally, never trusted from prose.
The validator is deliberately conservative; it cannot prove the truth of all
natural-language opinions, so generated text remains explicitly AI-assisted.
"""
import re

FIELDS = ("bat_runs", "bat_balls", "bowl_wickets", "bowl_runs", "bowl_balls",
          "stand", "recent_runs", "recent_wickets", "recent_balls", "dot_streak",
          "over_runs", "over_dots", "over_balls", "before_runs", "before_balls",
          "matchup_runs", "matchup_balls", "matchup_dots")
TOPICS = {"routine", "five_for", "collapse", "stand_broken", "milestone", "drop",
          "partnership", "response", "boundary_streak", "dot_pressure", "target_reached", "chase"}
MAX_REACTION = 340
MAX_WORDS = 55


def context(line):
    if len(line.broadcast) != len(FIELDS):
        return None
    return dict(zip(FIELDS, line.broadcast))


def valid_context(row):
    return (isinstance(row, list) and len(row) == len(FIELDS)
            and all(v is None or (type(v) is int and 0 <= v <= 20000) for v in row)
            and all(row[i] is not None for i in (0,2,4,6,7,8,9,10,11,12,13,14,15,16,17)))


def _eq(runs, balls, target, quota):
    if type(target) is not int or target <= 0 or type(quota) is not int or quota <= 0:
        return None
    left, need = quota - balls, max(0, target-runs)
    if left < 0:
        return None
    return need, left, (6*need/left if left else None)


def facts_for(line, *, target=None, quota=None, index=0):
    """Choose one or two precise context sentences from this ball's past only."""
    c = context(line)
    if not c:
        return ""
    facts = []
    batter, sep, remainder = line.heading.partition(" to ")
    name = remainder.rsplit(" — ", 1)[0] if sep else "The batter"
    bowler = batter if sep else "The bowler"
    outcome = line.outcome
    # Prefer contextual facts, not a second restatement of the outcome.
    if outcome == "dot" and c["dot_streak"] >= 2:
        facts.append(f"{c['dot_streak']} consecutive scoreless legal deliveries.")
    elif outcome == "wicket":
        facts.append(f"The score is {line.runs}/{line.wickets}.")
    elif c["over_balls"] >= 5:
        facts.append(f"{c['over_runs']} runs and {c['over_dots']} dots so far in this over.")
    elif outcome in ("four", "six") or index % 3 == 1:
        balls = c["bat_balls"]
        facts.append(f"{name} has {c['bat_runs']}" + (f" off {balls} balls." if balls is not None else " runs."))
    elif index % 3 == 0 and c["bowl_runs"] is not None:
        facts.append(f"{bowler}'s figures: {c['bowl_wickets']}/{c['bowl_runs']}.")
    elif c["stand"] is not None:
        facts.append(f"The recorded stand is worth {c['stand']} runs.")
    else:
        facts.append(f"The score moves to {line.runs}/{line.wickets}.")
    eq = _eq(line.runs, line.legal_balls, target, quota) if line.innings == 2 else None
    if eq:
        need, left, rate = eq
        if need == 0:
            facts.append("Target reached.")
        elif left:
            before = _eq(c["before_runs"], c["before_balls"], target, quota)
            delta = ""
            if before and before[2] is not None and rate is not None:
                diff = rate-before[2]
                if abs(diff) >= .05:
                    delta = " RRR " + ("rises" if diff > 0 else "falls") + f" to {rate:.2f}."
            facts.append(f"{need} needed from {left} balls." + delta)
        else:
            facts.append(f"{need} still needed at the scheduled limit.")
    elif c["recent_balls"] >= 12 and index % 2 == 0:
        facts.append(f"Last 12 legal-ball positions: {c['recent_runs']} runs, {c['recent_wickets']} wickets.")
    elif c["matchup_balls"] >= 3 and index % 2:
        facts.append(f"This matchup: {c['matchup_runs']} bat runs from {c['matchup_balls']} legal balls.")
    return " ".join(facts)


def reaction(line, index):
    """Expressive immediate fallback, selected only using observed outcomes."""
    c = context(line) or {}
    options = {
        "dot": ("The bowling side keeps the pressure on.", "No scoring release on that delivery.",
                "The batting side has another chance to respond."),
        "four": ("A boundary gives the innings a lift.", "A welcome scoring shot for the batting side.",
                 "That is a useful injection of runs."),
        "six": ("A big scoring moment in the closing stretch.", "That maximum changes the scoring equation.",
                "The batting side makes full use of the boundary."),
        "runs": ("The innings keeps moving.", "Useful running keeps the total ticking.",
                 "The batting side adds to its position."),
        "wicket": ("A breakthrough interrupts the innings.", "The bowling side has another opening.",
                   "A significant setback for the batting side."),
        "drop": ("The fielding side will rue that missed opportunity.", "The batter has another chance.",
                 "An opportunity goes begging for the bowling side."),
        "extra": ("The bowling side gives away additional runs.", "The batting side takes the extra runs.",
                  "The delivery has to be made up."),
    }
    if line.outcome == "dot" and c.get("dot_streak", 0) >= 3:
        return "The scoreless sequence is building pressure."
    if line.outcome in ("four", "six") and line.topic == "response":
        return "An immediate scoring response to the setback."
    if line.topic == "boundary_streak":
        return "The boundaries are coming in succession."
    return options.get(line.outcome, ("The innings continues.",))[index % len(options.get(line.outcome, ("",)))]


def local_text(line, *, target=None, quota=None, index=0, generated=None):
    if not context(line):
        return line.text
    # Keep authoritative outcome, milestones and dismissal context intact.
    detail = facts_for(line, target=target, quota=quota, index=index)
    extra = generated or reaction(line, index)
    official = line.text if not generated or line.topic != "routine" or line.outcome in ("wicket", "drop", "extra") else ""
    return " ".join(x for x in (official, extra, detail) if x)


def valid_reaction(text, outcome, topic, notes=None):
    if not isinstance(text, str) or not 100 <= len(text) <= MAX_REACTION:
        return False
    if text != text.strip() or len(text.split()) > MAX_WORDS or len(text.split()) < 18:
        return False
    # Allow actual names and exact figures supplied for this delivery.
    # A numerical subset check cannot prove semantic accuracy.
    from services.tournament_editorial import numeric_tokens
    if not text[0].isalpha() or text[-1] not in ".!?" or any(ord(ch)<32 for ch in text):
        return False
    if re.search(r"[<>]|https?://|www\.",text,re.I):
        return False
    if numeric_tokens(text)-numeric_tokens(notes or ""):
        return False
    if re.search(r"\b(?:yorker|bouncer|slower|swing|seam|googly|cover drive|pull shot|sweep|edge|crowd|stadium|weather|injur\w*|umpire|review|lbw|stump\w*|caught|run.out|bowled|guarantee\w*|champion\w*|record.break\w*|won the match|will win|has won)\b", text, re.I):
        return False
    # A batter can need a boundary after a dot or a single. Only reject
    # explicit contradictions, not discussion of the next delivery.
    if outcome not in ("four","six") and re.search(r"\b(?:hits|strikes|smashes) (?:a |the )?(?:boundary|maximum|six|four)\b",text,re.I):
        return False
    if outcome != "wicket" and re.search(r"\b(?:breakthrough|dismiss\w*|wicket falls|wicket taken)\b", text, re.I):
        return False
    if outcome != "drop" and re.search(r"\b(?:dropped catch|missed catch|chance goes begging)\b", text, re.I):
        return False
    if outcome != "dot" and re.search(r"\b(?:dot ball|scoreless delivery|no run)\b", text, re.I):
        return False
    if outcome != "extra" and re.search(r"\b(?:wide ball|no.ball|illegal delivery)\b", text, re.I):
        return False
    # Don't allow a generated reaction to assert statistical milestones.
    if re.search(r"\b(?:century|hundred|fifty|half.century|five.for|hat.trick)\b", text, re.I):
        return False
    return True


def valid_lines(batch, value):
    if not isinstance(value, dict) or set(value) != {"lines"}:
        return False
    rows, ctx, topics = batch.get("facts"), batch.get("context"), batch.get("topics")
    out = value["lines"]
    return (isinstance(rows, list) and isinstance(ctx, list) and isinstance(topics, list)
            and isinstance(out, list) and 1 <= len(rows) == len(ctx) == len(topics) == len(out)
            and all(valid_context(x) for x in ctx)
            and all(t in TOPICS for t in topics)
            and any(isinstance(t,str) for t in out)
            and all(t is None or valid_reaction(t,row[0],topic,note) for t,row,topic,note in
                    zip(out,rows,topics,batch.get("notes") or [None]*len(rows)))
            and len({t.casefold() for t in out if isinstance(t,str)}) == sum(isinstance(t,str) for t in out))


def normalize_lines(batch,value):
    """Keep good generated deliveries, use local fallback for individual bad ones.

    Never shift an output to a different delivery if array lengths disagree.
    No extra provider calls or retry after a rejected row.
    """
    if not isinstance(value,dict) or set(value)!={"lines"}:
        return None
    rows=batch.get("facts") or []
    texts=value["lines"]
    if not isinstance(texts,list) or len(texts)!=len(rows):
        return None
    topics=batch.get("topics") or []
    notes=batch.get("notes") or [None]*len(rows)
    if len(topics)!=len(rows) or len(notes)!=len(rows):
        return None
    result=[]
    seen=set()
    for text,row,topic,note in zip(texts,rows,topics,notes):
        clean=" ".join(text.split()) if isinstance(text,str) else None
        if clean is not None and valid_reaction(clean,row[0],topic,note) and clean.casefold() not in seen:
            result.append(clean)
            seen.add(clean.casefold())
        else:
            result.append(None)
    normalized={"lines":result}
    return normalized if valid_lines(batch,normalized) else None
