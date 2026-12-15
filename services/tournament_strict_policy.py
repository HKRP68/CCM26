"""Pure rules for a future persisted daily-obligation coordinator.

No user restriction or points mutation is performed by this module. The caller
must persist the fixture snapshot, verified attendance evidence and decisions.
A late fixture release must not retroactively change an existing obligation.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class DailyDecision:
    status: str
    remaining: int
    disciplinary_card: str = "none"


def evaluate_day(*, due_ids, completed_ids, verified_excused_ids=(),
                 confirmed_fault_ids=(), closed=False, prior_offences=0,
                 target=1, technical_hold=False):
    """Decide one team's daily obligation; prior offences excludes this day.

    An unavailable opponent, approved leave or verified technical failure is
    an explicit exemption. Lack of proof is review, never automatic guilt.
    """
    due = set(due_ids)
    completed = due & set(completed_ids)
    excused = (due & set(verified_excused_ids)) - completed
    actionable = due - completed - excused
    required = min(max(0, int(target)), len(due - excused))
    remaining = max(0, required - len(completed))
    if not due:
        return DailyDecision("bye", 0)
    if not remaining:
        return DailyDecision("completed" if completed else "excused", 0)
    if technical_hold:
        return DailyDecision("protected", remaining)
    if not closed:
        return DailyDecision("pending", remaining)
    if not actionable or not actionable <= set(confirmed_fault_ids):
        return DailyDecision("review", remaining)
    offence = max(0, int(prior_offences)) + 1
    card = ("yellow" if offence == 1 else "final_warning" if offence == 2
            else "tournament_only" if offence == 3 else "admin_review")
    return DailyDecision("missed", remaining, card)
