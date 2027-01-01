---
name: chapter-exercises
description: Make hands-on exercises for a chapter of a book or course, with hints and solutions kept out of sight. Use when someone wants to practise what a chapter teaches.
---
Ask which chapter and which chapters came before, if you do not know. Read the chapter if it is here as a file. List every single component it teaches; each one must appear in an exercise.

Write these files in `exercises/<chapter>/`:
1. `1-this-chapter.md`: exercises that cover every component inside and out, built on the most common everyday uses.
2. `2-with-earlier-chapters.md`: exercises that combine this chapter with all the earlier ones.
3. `3-senior.md`: exercises at the level of a senior engineer: limits, failure, load, design choices, reading someone else's mistake.
4. `4-what-the-chapter-leaves-out.md`: what a senior engineer would miss in the chapter, each explained.
5. `hints/` and `solutions/`: one file per exercise. Never mention a solution in the exercise itself.

Each exercise has: the situation, the task, how to check it alone, and an empty "My answer" part. Each hints file has three steps, from a nudge to almost there, under separate headings. A solution file starts with "Did you write your own answer first?" and then explains why, not only what.

Check at the end: go through the list of components and name the exercise for each. Run every solution that is code.
