"""Presentation only: accept both complete and bare margin phrases."""
import re

def result_parts(winner_name, margin, *, headline=None):
    winner = str(winner_name or "—").strip().upper()
    tail = str(margin or "").strip().upper()
    if headline:
        head = str(headline).strip().upper()
    elif winner in {"MATCH TIED", "TIED", "TIE", "NO RESULT", "MATCH DRAWN", "DRAWN"}:
        return winner, "" if tail == winner or tail in {"TIE", "TIED", "MATCH TIED"} else tail
    else:
        head = winner + " WON"
        # Tournament channel recovery can pass a full result with the winner.
        if tail.startswith(winner + " WON"):
            tail = tail[len(winner):].lstrip()
        tail = re.sub(r"^(?:WON\b\s*)+", "", tail).strip()
    if tail.startswith("BY "):
        head, tail = head + " BY", tail[3:]
    return head, tail
