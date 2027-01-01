---
name: tidy-folder
description: Sort, rename or clean up a messy folder such as Downloads. Use when files should be grouped, renamed or duplicates found.
---
1. List the folder. Do not open files unless their names say nothing.
2. Propose at most six sub-folders that fit what is really there. Leave what you cannot place where it is.
3. Keep names readable: words with dashes, dates as 2026-12-31 in front when the date matters. Keep the ending of the file name.
4. Move everything in one move call, so the person sees one table and can say yes once.
5. Same content twice: compare with `sha256sum`, and put only true copies in the bin, one by one.
6. Never touch hidden files, folders with a .git inside, or files of a running program.

Check at the end: the number of files before and after, bin included, must be the same.
