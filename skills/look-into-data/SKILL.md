---
name: look-into-data
description: Answer a question from a CSV or JSON file, or clean one up. Use for bank exports, logs, measurements and lists.
---
1. Look at the first lines, the number of rows, and which columns have gaps.
2. Write a small Python script with the standard library (csv, json, statistics). Do not work numbers out yourself.
3. Watch for: day and month swapped, comma or point in numbers, the same row twice, totals mixed in with rows.
4. Never change the original. Write a cleaned copy beside it, and say how many rows were changed and why.
5. Answer first, then how it was counted, then the odd rows.

Check at the end: work out one number a second way, for example a sum by month and a sum over everything.
