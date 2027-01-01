---
name: fix-a-bug
description: Find and fix a failure, a crash, a failing test or a wrong result. Use when something does not work and the cause is not known.
---
1. Make it happen again with one command. Without that, everything after is guessing. If you cannot, say what you need.
2. Read the whole error, from the first line. Find the first line that is about this project's code.
3. Write down one guess about the cause and the one observation that would prove it wrong. Make that observation.
4. When a guess is wrong, say so and drop it. Do not leave its changes behind.
5. Fix the cause, not the place where it shows. Make the smallest change that does it.
6. Turn step 1 into a test if the project has tests.
7. Search for the same mistake elsewhere and report it; do not change it.

Check at the end: the command of step 1 now works, and all the tests still do.
