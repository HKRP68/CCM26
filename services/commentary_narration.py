"""Verified expressive composition; an LLM proposes wording, never facts."""
import os

STYLES = {
    "broadcast": ("Here is the latest.", "A moment to note.", "Back to the action."),
    "energetic": ("What a moment!", "Listen to this!", "Here we go!"),
    "analyst": ("Consider the evidence.", "Here is the picture.", "The key detail:"),
    "storytelling": ("Remember this moment.", "The story continues.", "Look back for a moment."),
    "hinglish": ("Dekhiye!", "Yeh raha match ka haal.", "Ab dekhiye!"),
}
BRIDGES = {
    "broadcast": ("Earlier in this innings:", "Looking back:"),
    "energetic": ("And remember:", "Before this:"),
    "analyst": ("Earlier recorded context:", "For comparison:"),
    "storytelling": ("The earlier chapter:", "Previously:"),
    "hinglish": ("Isse pehle:", "Pehle ka haal:"),
}


def active():
    return os.getenv("CMU_AI_NARRATION", "").strip().lower() in ("1", "true", "yes")


def style():
    value = os.getenv("CMU_COMMENTARY_STYLE", "broadcast").strip().lower()
    return value if value in STYLES else "broadcast"


def valid(plan, earlier, selected_style):
    if not isinstance(selected_style, str) or selected_style not in STYLES or not isinstance(plan, dict):
        return False
    if set(plan) != {"opening", "bridge", "order"}:
        return False
    if plan["opening"] not in ("", *STYLES[selected_style]):
        return False
    if plan["bridge"] not in BRIDGES[selected_style]:
        return False
    return (plan["order"] == "focus_first" or
            (plan["order"] == "history_first" and earlier is not None))


def render(focus, history, plan):
    main = focus
    if history is not None:
        previous = plan["bridge"] + " " + history
        main = previous + " " + focus if plan["order"] == "history_first" else focus + " " + previous
    return (plan["opening"] + " " + main).strip()
