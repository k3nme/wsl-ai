"""How much does one answer prove? This file is yours to change.

The map calls proof() after every answer that a model judged, or you did. The number
decides how far that answer moves the topic, everything it rests on, and everything
built on it. Answers a program can check do not come through here: they count in full.

TODO(you): replace the body with a rule you believe in (5-10 lines). Decide:
  - A small model can misjudge. How much less is its word worth than your own?
  - Is a right answer after two hints still a right answer?
  - An exercise you built and ran: worth more than an answer you only wrote down?
Too generous, and you skip things you only half know. Too strict, and you are asked
again and again about what you know. `ai map java` shows what it did.
"""


def proof(kind: str, grade: int, hints: int, by: str) -> float:
    """Return 0 (proves nothing) to 1 (proves it).

    kind  : "exercise" (you made something) or "quiz" (you answered a question)
    grade : 0 wrong, 1 partly, 2 right, 3 right and complete
    hints : how many hints you looked at
    by    : "model" graded it, or "you" overruled the grade
    """
    return 0.6
