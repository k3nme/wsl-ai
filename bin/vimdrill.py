"""ai vim: learn Vim by editing. Each drill is a small real file, a target, and the fewest keys known.

Everything here is checked by comparing files and counting keys. No model is involved.
Drills use plain Vim, so what you learn works on every server; --mine uses your config.
"""
import datetime as dt
import difflib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import ai

ESC, CR = "\x1b", "\r"
# id, level, what it teaches, before, after, one good answer. test_drills() replays every answer in Vim.
DRILLS = [
    ("x", 1, "x deletes the character under the cursor; w jumps a word forward", "int countt = 0;\n", "int count = 0;\n", "wex"),
    ("i", 1, "i inserts before the cursor, a after it; Esc goes back to normal mode", "retun total;\n", "return total;\n", "tnar" + ESC),
    ("A", 1, "A appends at the end of the line, from anywhere", "int total = 0\n", "int total = 0;\n", "A;" + ESC),
    ("o", 1, "o opens a new line below, O above", "start\nstop\n", "start\nwait\nstop\n", "owait" + ESC),
    ("dd", 1, "dd deletes a line", "keep\ndebug\nkeep too\n", "keep\nkeep too\n", "jdd"),
    ("u", 1, "p puts back what you deleted: dd then p moves a line", "second\nfirst\n", "first\nsecond\n", "ddp"),
    ("dw", 2, "operator + motion: d deletes, w is a word, so dw deletes a word", "public static final int MAX;\n", "public final int MAX;\n", "wdw"),
    ("cw", 2, "c changes: it deletes, then leaves you typing", "String name = getTitle();\n", "String title = getTitle();\n", "wcwtitle" + ESC),
    ("D", 2, "D deletes to the end of the line", "run(); // remove this note\n", "run();\n", "f;lD"),
    ("f", 2, "f jumps to a character on the line; t stops just before it", "log(user, password, time);\n", "log(user, time);\n", "f,d2w"),
    ("count", 2, "a number repeats the next command: 3dd deletes three lines", "a\nb\nc\nd\n", "d\n", "3dd"),
    ("yyp", 2, "yy copies a line, p pastes it", "row\nend\n", "row\nrow\nend\n", "yyp"),
    ("ciquote", 3, "text objects: ci\" changes inside quotes, wherever the cursor is in them", 'url = "http://old.example";\n', 'url = "https://new.example";\n', 'ci"https://new.example' + ESC),
    ("diparen", 3, "di( empties the parentheses", "call(first, second, third);\n", "call();\n", "f(di("),
    ("cibrace", 3, "ci{ changes a whole block", "void f() {\n    old();\n    older();\n}\n", "void f() {\n    done();\n}\n", "jci{    done();" + ESC),
    ("dap", 3, "dap deletes a paragraph and the blank line after it", "one\none\n\ntwo\ntwo\n\nthree\n", "one\none\n\nthree\n", "4Gdap"),
    ("daw", 3, "daw deletes a word with its space, from the middle of the word", "this is really very good\n", "this is very good\n", "wwdaw"),
    ("dot", 4, "dot repeats the last change; that is why small, complete changes pay off", "a = 1\nb = 2\nc = 3\n", "a = 1;\nb = 2;\nc = 3;\n", "A;" + ESC + "j.j."),
    ("dotn", 4, "* or / finds the next match, cgn changes it, and dot does the rest", "cat dog\ncat cow\ncat hen\n", "fox dog\nfox cow\nfox hen\n", "cwfox" + ESC + "j0.j0."),
    ("macro", 4, "qa records keys into register a, q stops, @a replays them", "x\ny\nz\n", '"x",\n"y",\n"z",\n', 'qaI"' + ESC + 'A",' + ESC + "jq2@a"),
    ("block", 4, "Ctrl-V selects a column; I inserts before all of it", "one\ntwo\nsix\n", "# one\n# two\n# six\n", "\x162jI# " + ESC),
    ("J", 4, "J joins the next line onto this one", "list = [\n1,\n2]\n", "list = [ 1, 2]\n", "3J"),
    ("sub", 5, ":%s/old/new/g replaces everywhere in the file", "foo(bar)\nbar(foo)\nfoo(foo)\n", "baz(bar)\nbar(baz)\nbaz(baz)\n", ":%s/foo/baz/g" + CR),
    ("g", 5, ":g/pattern/d deletes every line that matches", "run\nDEBUG a\nstop\nDEBUG b\n", "run\nstop\n", ":g/DEBUG/d" + CR),
    ("swap", 5, "capture groups swap parts: \\( \\) in the pattern, \\1 \\2 in the result", "key=one\nid=two\n", "one=key\ntwo=id\n", ":%s/\\(.*\\)=\\(.*\\)/\\2=\\1" + CR),
    ("sort", 5, "! sends lines through a shell command and keeps the result", "pear\napple\nfig\n", "apple\nfig\npear\n", ":%!sort" + CR),
    ("indent", 5, ">ip indents a paragraph by one step", "if x:\n\ny = 1\nz = 2\n", "if x:\n\n\ty = 1\n\tz = 2\n", "jj>ip"),
    ("reg0", 5, 'register 0 keeps your last copy even after a delete: "0p', "good\nbad\nbad\n", "good\ngood\ngood\n", "yyjVpjV" + '"0p'),
]
LEVELS = {1: "Survive", 2: "Speak the grammar", 3: "Text objects", 4: "Repeat yourself less", 5: "Whole files at once"}


def keys(raw):
    """Keys pressed, from Vim's own log. A special key is three bytes there; how you quit is not counted."""
    raw = re.sub(rb"\x80\xfd.", b"", raw, flags=re.S)          # events that are not key presses
    raw = re.sub(rb"(\x80..)", b"\x01", raw, flags=re.S)
    raw = re.sub(rb"(:(wq|x|w|q|wqa|xa)!?\r|ZZ)+$", b"", raw)
    return len(raw.decode(errors="replace"))


def play(start, script=None, mine=False):
    """Open Vim on a small file; returns (the file afterwards, keys used)."""
    with tempfile.TemporaryDirectory() as d:
        f, log = Path(d, "drill.txt"), Path(d, "keys")
        f.write_text(start)
        cmd = ["vim"] + ([] if mine else ["-u", "DEFAULTS"]) + ["-i", "NONE", "-n", "-W", str(log), str(f)]
        if script is not None:
            Path(d, "script").write_text(script + ":wq" + CR)
            cmd[1:1] = ["-s", str(Path(d, "script"))]
        subprocess.run(cmd, **({} if script is None else {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL, "timeout": 20}))
        return f.read_text(), keys(log.read_bytes()) if log.exists() else 0


def readable(k):
    return k.replace(ESC, "<Esc>").replace(CR, "<Enter>").replace("\x16", "<Ctrl-V>")


def table(con):
    con.execute("CREATE TABLE IF NOT EXISTS vim(id TEXT PRIMARY KEY, days REAL, reps INTEGER, lapses INTEGER, due TEXT, best INTEGER, last INTEGER)")
    return {r[0]: r for r in con.execute("SELECT id,days,reps,lapses,due,best,last FROM vim")}


def cmd_vim(con, a):
    if not shutil.which("vim"):
        ai.die("Vim is not installed: sudo pacman -S vim")
    if a.tutor:
        subprocess.run(["vimtutor"])
        return
    seen, today = table(con), dt.date.today().isoformat()
    if a.list:
        for n, name in LEVELS.items():
            print(f"\n{n}. {name}")
            for i, lv, what, *_, best in DRILLS:
                if lv == n:
                    s = seen.get(i)
                    print(f"  {'x' if s and s[6] and s[6] >= 2 else ' '} {what}" + (f"   best {s[5]} keys, known answer {len(best)}" if s and s[5] else ""))
        return
    due = [d for d in DRILLS if d[0] in seen and seen[d[0]][4] <= today]
    due += [d for d in DRILLS if d[0] not in seen]
    if not seen:
        print("New to Vim? Do its own lesson first, about 30 minutes:  ai vim --tutor\n")
    if not due:
        print("Nothing due today. See all drills:  ai vim --list")
        return
    for n, (i, level, what, start, goal, best) in enumerate(due[:a.n], 1):
        print(f"\n[{n}/{min(a.n, len(due))}] {LEVELS[level]}: {what}\n")
        for line in difflib.ndiff(start.splitlines(), goal.splitlines()):
            if line[0] != "?":
                print(f"    {line}")
        try:
            c = input(f"\n  Turn the - lines into the + lines. Known answer: {len(best)} keys. Enter to open Vim, s to skip, q to stop: ").strip()
        except EOFError:
            return
        if c == "q":
            return
        if c == "s":
            continue
        got, used = play(start, mine=a.mine)
        if got == goal:
            grade = 3 if used <= len(best) + 1 else 2 if used <= 2 * len(best) + 4 else 1
            print(f"  Right, in {used} keys." + (" As short as it gets." if grade == 3 else f" One shorter way ({len(best)}): {readable(best)}"))
        else:
            grade = 0
            print(f"  Not the target yet. One way: {readable(best)}\n  You had:\n" + "\n".join("    " + x for x in got.splitlines()[:12]))
        _, days, reps, lapses, _, record, _ = seen.get(i) or (i, 0, 0, 0, "", None, None)
        reps, lapses = reps + 1, lapses + (grade == 0)
        days = max(1.0, float(ai.next_interval(days, grade, reps, lapses)))
        con.execute("INSERT OR REPLACE INTO vim VALUES(?,?,?,?,?,?,?)", (
            i, days, reps, lapses, (dt.date.today() + dt.timedelta(round(days))).isoformat(), min(x for x in (record, used) if x) if got == goal and used else record, grade))
        con.commit()
        print(f"  Back in {round(days)} day(s).")


def test_drills():
    bad = []
    for i, _, _, start, goal, best in DRILLS:
        got, used = play(start, best)
        if got != goal:
            bad.append((i, got, goal))
        elif used != len(best):
            bad.append((i, f"counted {used}, wrote {len(best)}", ""))
    return bad
