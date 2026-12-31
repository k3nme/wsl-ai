"""When should a card come back? This file is yours to change.

ai.py calls next_interval() after every graded answer. The version below is a
plain working baseline, so nothing is blocked if you leave it alone.

TODO(you): replace the body with a rule you believe in (5-10 lines). Decide:
  - Does a lapse (grade 0) reset to day 1, or keep part of the old interval?
  - Should a card you have failed many times grow more slowly?
  - Should there be a ceiling, so nothing vanishes for a year before interviews?
Then run:  ai stats   (retention should sit near 85-90%.
Much higher means you review too often; much lower means too rarely.)
"""


def next_interval(days: float, grade: int, reps: int, lapses: int) -> float:
    """Return days until the next review.

    days   : the interval that just ended (0 for a new card)
    grade  : 0 wrong, 1 partial, 2 right, 3 right and complete
    reps   : reviews so far, this one included
    lapses : times this card has been graded 0, this one included
    """
    if grade == 0:
        return 1
    growth = {1: 1.2, 2: 2.2, 3: 3.0}[grade]
    return max(1, days * growth)
