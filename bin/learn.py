"""ai learn: a guided course in any subject, one small step at a time.

Each course is a folder you can read: ~/learn/courses/<name>/
  course.json    where you are          lessons/    every explanation, saved
  work/          your exercises         summary.md  written when you finish
Every step is saved as soon as it is done, so you can stop at any prompt.
"""
import argparse
import datetime as dt
import json
import os
import re
import shlex
import shutil
import subprocess

import ai
import atlas

COURSES = ai.HOME / "courses"
TODAY = lambda: dt.date.today().isoformat()  # noqa: E731

# How to install, check and run each language. Written by hand, because commands are the
# one thing a small model must not invent. {d} is a scratch folder inside the sandbox.
PG = "/var/lib/postgres/data"
KITS = {
    "c": dict(pkgs="gcc gdb make valgrind man-pages", check="cc --version", file="main.c",
              run="cc -std=c2x -Wall -Wextra -g -fsanitize=address,undefined *.c -o /tmp/a.out -lm && /tmp/a.out"),
    "c++": dict(pkgs="gcc gdb make", check="c++ --version", file="main.cpp",
                run="c++ -std=c++23 -Wall -Wextra -g -fsanitize=address,undefined *.cpp -o /tmp/a.out && /tmp/a.out"),
    "java": dict(pkgs="jdk21-openjdk", check="javac -version", file="Main.java",
                 run="javac -Xlint:all -d /tmp/out *.java && java -cp /tmp/out Main"),
    "python": dict(pkgs="python", check="python3 --version", file="main.py", run="python3 main.py"),
    "javascript": dict(pkgs="nodejs", check="node --version", file="main.js", run="node main.js"),
    "typescript": dict(pkgs="nodejs", check="node --version", file="main.ts", run="node main.ts"),
    "go": dict(pkgs="go", check="go version", file="main.go", run="go run main.go"),
    "rust": dict(pkgs="rust", check="rustc --version", file="main.rs",
                 run="rustc --edition 2021 main.rs -o /tmp/a.out && /tmp/a.out"),
    "zig": dict(pkgs="zig", check="zig version", file="main.zig", run="zig run main.zig"),
    "haskell": dict(pkgs="ghc", check="ghc --version", file="main.hs", run="runghc main.hs"),
    "assembly": dict(pkgs="nasm gdb binutils", check="nasm -v", file="main.asm",
                     run="nasm -felf64 main.asm -o /tmp/m.o && ld /tmp/m.o -o /tmp/m && { /tmp/m; echo exit code $?; }"),
    "vim": dict(pkgs="vim", check="vim --version | head -1", note="Use standard Vim keys, no plugins."),
    "linux": dict(pkgs="man-db man-pages strace lsof", check="uname -r"),
    "bash": dict(pkgs="bash shellcheck", check="bash --version", file="main.sh", run="bash main.sh"),
    "git": dict(pkgs="git", check="git --version", file="main.sh",
                run="git config --global user.name me; git config --global user.email me@localhost; cd /tmp && bash \"$OLDPWD/main.sh\"",
                note="Work in throwaway repositories that your script creates under /tmp."),
    "sqlite": dict(pkgs="sqlite", check="sqlite3 --version", file="main.sql", run="sqlite3 -box /tmp/x.db < main.sql"),
    "postgresql": dict(
        pkgs="postgresql", check="PAGER=cat psql -d learn -c 'select version()'", file="main.sql",
        run="psql -X -v ON_ERROR_STOP=1 -d learn -f main.sql",
        note="Scripts run again and again, so begin with: drop table if exists ...",
        # The learner's role is not a superuser: a superuser can run programs outside the sandbox.
        extra=["--ro-bind-try", "/run/postgresql", "/run/postgresql"],
        steps=[("Create the data directory. A PostgreSQL 'cluster' is one folder that holds every database. 'peer' means your "
                "Linux user name is your login; the default, 'trust', would let any program here log in as anyone.",
                f"sudo test -f {PG}/PG_VERSION || sudo -iu postgres initdb --auth-local=peer --auth-host=scram-sha-256 --locale=C.UTF-8 --encoding=UTF8 -D {PG}"),
               ("Start the server now and at every boot. It listens only on this machine.",
                "sudo systemctl enable --now postgresql"),
               ("Make a role with your Linux name, so psql logs you in without a password (peer authentication).",
                "sudo -iu postgres psql -tAc \"select 1 from pg_roles where rolname='$(id -un)'\" | grep -q 1"
                " || sudo -iu postgres createuser --createdb \"$(id -un)\""),
               ("Make a practice database called learn.",
                "psql -d postgres -tAc \"select 1 from pg_database where datname='learn'\" | grep -q 1 || createdb learn")]),
}
SCIENCE = dict(pkgs="python python-numpy python-sympy python-matplotlib", check="python3 -c 'import sympy, numpy'",
               file="main.py", run="python3 main.py", note="Use Python to simulate or to check work done by hand.")
ALIAS = {"cpp": "c++", "postgres": "postgresql", "psql": "postgresql", "sql": "postgresql", "js": "javascript",
         "node": "javascript", "ts": "typescript", "golang": "go", "asm": "assembly", "shell": "bash", "py": "python"}
SCIENCES = {"math", "maths", "mathematics", "physics", "statistics", "probability", "calculus", "algebra"}

PATHS = {   # stages written by hand; every other subject is planned by the model, then shown to you
    "postgresql": ["Tables, types and constraints", "Reading data: SELECT, joins, grouping", "Changing data and transactions",
                   "Schema design and normalisation", "Subqueries, CTEs and window functions", "Indexes: B-tree, GIN, partial, covering",
                   "EXPLAIN and the query planner", "MVCC, isolation levels and locking", "Vacuum, bloat and write-ahead log",
                   "JSONB, full-text search and extensions", "Roles, backups and replication", "Capstone: a small production-style schema"],
    "git": ["Snapshots: blobs, trees, commits", "Branches, HEAD and the index", "Merging and conflicts", "Rebase and rewriting history",
            "Remotes and collaboration", "Undoing anything: reset, revert, reflog", "Bisect, worktrees and hooks", "Capstone: rescue a broken repository"],
    "vim": ["Modes, and why Vim has them", "Moving: words, lines, find, search", "The grammar: operator + motion", "Text objects", "Repeat: dot, counts, macros",
            "Registers, marks and jumps", "Search, substitute and global", "Windows, buffers and quickfix", "Your own .vimrc", "Capstone: a real refactoring without the arrow keys"],
    "linux": ["Files, paths and permissions", "Pipes, redirection and filters", "Processes, signals and jobs", "Shell scripting that survives errors", "systemd: services, timers, logs",
              "Networking from the shell", "Disks, mounts and WSL specifics", "Looking inside: strace, lsof, /proc", "Capstone: package a tool as a service"],
    "docker": ["What a container is: namespaces and cgroups", "Images and layers", "Writing good Dockerfiles", "Volumes and networks",
               "Compose for several services", "Security: users, capabilities, secrets", "Capstone: package an app with a database"],
    "java": ["Values, references and the type system", "Classes, records, interfaces and sealed types", "Generics and wildcards", "Collections and their internals",
             "Lambdas, streams and Optional", "Exceptions, I/O and java.time", "Threads, locks and the memory model", "Executors, CompletableFuture and virtual threads",
             "The JVM: class loading, JIT, garbage collection", "Testing, modules and builds", "Capstone: a concurrent service with tests"],
    "python": ["Values, names and mutability", "Functions, scope and closures", "Collections and comprehensions", "Classes and the data model",
               "Iterators, generators and context managers", "Errors, typing and tests", "Concurrency: threads, processes, asyncio", "Capstone: a tested command-line tool"],
    "rust": ["Values, types and matching", "Ownership and moves", "Borrowing and lifetimes", "Structs, enums and traits", "Errors: Option and Result",
             "Generics and iterators", "Smart pointers and interior mutability", "Threads, Send and Sync", "Capstone: a small concurrent tool"],
    "go": ["Types, slices and maps", "Functions, errors and defer", "Structs, methods and interfaces", "Goroutines and channels",
           "Context, select and cancellation", "Testing, profiling and modules", "Capstone: a small HTTP service"],
}

_s = {"type": "string"}
def _obj(**p): return {"type": "object", "required": list(p), "properties": p}  # noqa: E302,E704
def _arr(item, n): return {"type": "array", "maxItems": n, "items": item}       # noqa: E302,E704


STAGES = _obj(stages=_arr(_s, 10))
LESSONS = _obj(lessons=_arr(_obj(title=_s, outcome=_s), 6))
SETUP = _obj(packages=_arr(_s, 6), steps=_arr(_obj(why=_s, command=_s), 5), check=_s)
MARK = _obj(grade={"type": "integer", "minimum": 0, "maximum": 3}, good=_s, problem=_s, next_step=_s)


def exercise_schema(kinds):
    return _obj(kind={"type": "string", "enum": kinds}, task=_s, starter=_s, expected=_s, hints=_arr(_s, 3), solution=_s)


class Stop(Exception):
    """The learner wants to leave; everything finished so far is already saved."""


def say(prompt):
    try:
        text = input(prompt).strip()
    except EOFError:
        raise Stop from None
    if text == "/quit":
        raise Stop
    return text


# ---------- course files ----------
def slug(text):
    return re.sub(r"[^a-z0-9+#]+", "-", text.lower()).strip("-") or "course"


def folder(c):
    return COURSES / c["slug"]


def save(c):
    folder(c).mkdir(parents=True, exist_ok=True)
    c["touched"] = dt.datetime.now().isoformat(timespec="seconds")
    tmp = folder(c) / "course.json.tmp"
    tmp.write_text(json.dumps(c, indent=1, ensure_ascii=False))
    tmp.replace(folder(c) / "course.json")


def courses():
    found = [json.loads(p.read_text()) for p in COURSES.glob("*/course.json")]
    return sorted(found, key=lambda c: c["touched"], reverse=True)


def find(words):
    want = slug(" ".join(words))
    want = {want, ALIAS.get(want, want)}
    return next((c for c in courses() if c["slug"] in want), None)


def kit(c):
    return {**KITS, "science": SCIENCE}.get(c["kit"] or "", {})


def topic(c, lesson):
    return f"{c['name']}: {lesson['title']}"


def scratch():
    d = ai.HOME / "runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def know():
    """(the maps, what you know now); read anew each time, because answers come from everywhere"""
    con = ai.db()
    try:
        return atlas.atlas(), atlas.mind(con)
    finally:
        con.close()


def map_course(con, m):
    """The course behind a map: its folder holds the pages and exercises, the map says what comes next."""
    c = next((c for c in courses() if c.get("map") == m.slug), None)
    old = {x["id"]: x for s in c["stages"] for x in s["lessons"]} if c else {}
    if not c:
        c = dict(name=m.name, slug=m.slug, map=m.slug, goal="understand it from first principles and use it well", level="knows some of it",
                 started=TODAY(), finished="", setup=False, kit=m.kit or None, stages=[])
        if folder(c).exists():                                # a course from before there were maps: kept beside it
            folder(c).rename(folder(c).with_name(f"{m.slug}-before-map-{dt.datetime.now():%H%M%S}"))
    level = con.execute("SELECT score FROM evidence WHERE topic=? AND kind='level'", (m.slug,)).fetchone()
    if level:
        c["level"] = {1: "new to this subject", 2: "knows some of it", 3: "already uses it and wants depth"}[int(level[0])]
    done = {s["title"]: s for s in c["stages"]}
    c["name"] = m.name
    c["stages"] = [dict(title=sec, done=done.get(sec, {}).get("done", ""), known=False, score=done.get(sec, {}).get("score"), lessons=[
        old.get(t.id) or dict(id=t.id, title=t.title, outcome=f"use and explain: {t.title}", step="explain", score=None, tries=0, done="") for t in ts])
        for sec, ts in m.sections.items()]
    save(c)
    return c


def where(c):
    """The first unfinished (stage, lesson); lesson is None when the stage needs planning or its checkpoint."""
    if c.get("map") in atlas.atlas().maps:
        at, mind = know()
        t, _ = mind.next(at.maps[c["map"]].topics)
        return next(((s, x) for s in c["stages"] for x in s["lessons"] if x["id"] == t), (None, None))
    for s in c["stages"]:
        if not s["done"]:
            return s, next((x for x in s["lessons"] if x["step"] != "done"), None)
    return None, None


# ---------- starting ----------
def seed(name):
    """Stages from your curriculum track, a hand-written path, or the model, in that order."""
    words = set(slug(name).split("-"))
    if words & {"math", "maths"}:
        words.add("mathematics")
    for track, items in ai.tracks().items():
        if words == {slug(track)} or (slug(track) in words and len(words) <= 2):
            return [dict(title=t, done=TODAY() if d else "", known=d, lessons=[], score=None) for _, d, t in items], f"your '{track}' track"
    key = ALIAS.get(slug(name), slug(name))
    if key in PATHS:
        return [dict(title=t, done="", known=False, lessons=[], score=None) for t in PATHS[key]], "a hand-written path"
    return None, "the model"


def new_course(con, name):
    print(f"New course: {name}\n")
    goal = say("What do you want to be able to do with it? > ") or "understand it from first principles and use it well"
    level = say("Where are you now?  1 new to it   2 know some   3 use it already  > ")
    level = {"2": "knows some of it", "3": "already uses it and wants depth"}.get(level, "new to this subject")
    key = ALIAS.get(slug(name), slug(name))
    c = dict(name=name, slug=key, goal=goal, level=level, started=TODAY(), finished="", setup=False,
             kit=key if key in KITS else "science" if set(slug(name).split("-")) & SCIENCES else None, stages=[])
    c["stages"], source = seed(name)
    if c["stages"] is None:
        print("\nplanning the route...")
        hits = ai.search(con, name, k=2) + ai.library(name)
        got = ai.ask_json(
            (f"Reference:\n{ai.context(hits)}\n\n" if hits else "")
            + f"Plan a complete course in: {name}\nLearner's goal: {goal}\nLearner: {level}\n"
              "Give 6 to 9 stage titles from foundations to advanced, each depending only on earlier ones, covering the "
              "whole subject. Be specific: 'Limits and continuity', not 'Advanced topics'. End with a capstone project.",
            STAGES, ai.persona(), ai.cfg()["deep"])
        c["stages"] = [dict(title=t, done="", known=False, lessons=[], score=None) for t in got["stages"]]
    print(f"\nThe route (from {source}):")
    for i, s in enumerate(c["stages"], 1):
        print(f"  {i:>2}. {s['title']}{'   (you already did this)' if s['known'] else ''}")
    print(f"You can edit it any time: {folder(c)}/course.json")
    if "new" not in c["level"]:
        skip = say("\nNumbers you believe you already know (I will check with one question each), or Enter: ")
        for n in {int(x) for x in re.findall(r"\d+", skip)}:
            if 1 <= n <= len(c["stages"]) and not c["stages"][n - 1]["done"]:
                s = c["stages"][n - 1]
                print("\nwriting a question...")
                g = ai.do_card(con, ai.new_card(con, f"{c['name']}: {s['title']}", "competent practitioner"), "check")
                if g == "quit":
                    raise Stop
                if g is not None and g >= 2:
                    s |= dict(done=TODAY(), known=True, score=g / 3)
                else:
                    print("  Then it stays on the route.")
    save(c)
    return c


def real_packages(names):
    """Keep only names that exist in Arch's repositories; a model can invent plausible ones."""
    names = [n for n in names if re.fullmatch(r"[a-z0-9][a-z0-9@._+-]*", n)]
    return [n for n in names if subprocess.run(["pacman", "-Si", n], capture_output=True).returncode == 0]


def shell(command):
    return subprocess.run(["bash", "-c", command]).returncode == 0


def setup(con, c):
    k = kit(c)
    check, steps, trusted = k.get("check"), list(k.get("steps", [])), True
    if check and subprocess.run(["bash", "-c", check], capture_output=True).returncode == 0:
        print("Setup: everything is already installed.")
        c["setup"] = True
        save(c)
        return
    if k:
        steps.insert(0, ("Install the tools: " + k["pkgs"], f"sudo pacman -S --needed {k['pkgs']}"))
    else:
        got = ai.ask_json(
            f"A learner on Arch Linux (WSL) starts a course in: {c['name']}. If the subject needs no software, "
            "return empty lists and an empty check. Otherwise list official Arch package names, any setup commands after "
            "installing, and one harmless command that proves it works.", SETUP, model=ai.cfg()["deep"])
        trusted, check = False, got["check"].strip()
        pkgs = real_packages(got["packages"])
        if bad := [p for p in got["packages"] if p not in pkgs]:
            print(f"Ignored, because Arch has no such package: {', '.join(bad)}")
        steps = [("Install: " + " ".join(pkgs), "sudo pacman -S --needed " + " ".join(pkgs))] if pkgs else []
        steps += [(s["why"], s["command"]) for s in got["steps"] if s["command"].strip()]
    if steps and os.environ.get("AI_RICH"):
        print(f"This subject needs software installed, which asks for your password.\nRun this once in an Arch terminal, then come back:\n\n    ai learn {c['name']}")
        raise Stop
    if steps:
        print("SETUP" + ("" if trusted else "   These commands were written by the model. Read each before you accept it."))
    for i, (why, command) in enumerate(steps, 1):
        print(f"\n{i}/{len(steps)} {why}\n    {command}")
        while True:
            a = say("  y run it, s I did it myself or skip, w explain it: ").lower()
            if a == "w":
                ai.chat([{"role": "user", "content": f"Explain each part of this command in under 100 words, and any risk: {command}"}], show=True)
            elif a == "y":
                if shell(command):
                    break
                print("  That failed. Read the message above; try again, or skip.")
            elif a == "s":
                break
    if check and trusted:
        if not shell(check):
            print("\nThe check did not pass yet. Fix it, then run the same command again.")
            raise Stop
        print("\nSetup works.")
    elif check:
        print(f"\nTo check it yourself: {check}")
    c["setup"] = True
    save(c)


# ---------- one lesson ----------
def plan_stage(con, c, s):
    hits = ai.search(con, f"{c['name']} {s['title']}", k=2) + ai.library(f"{c['name']} {s['title']}")
    got = ai.ask_json(
        (f"Reference:\n{ai.context(hits)}\n\n" if hits else "")
        + f"Course: {c['name']}. Learner: {c['level']}. Goal: {c['goal']}\nStages: {[x['title'] for x in c['stages']]}\n"
          f"Break the stage '{s['title']}' into 3 to 6 lessons of about 15 minutes. Together they must cover every "
          "component of the stage, in an order where each needs only the ones before. 'outcome' says what the learner "
          "can do afterwards.", LESSONS, ai.persona(), ai.cfg()["deep"])
    s["lessons"] = [dict(title=x["title"], outcome=x["outcome"], step="explain", score=None, tries=0, done="")
                    for x in got["lessons"]]
    if not s["lessons"]:
        ai.die("the model returned no lessons; run the command again")
    save(c)


def page(c, s, x):
    n = c["stages"].index(s) + 1, s["lessons"].index(x) + 1
    return folder(c) / "lessons" / f"{n[0]:02}-{n[1]:02}-{slug(x['title'])[:50]}.md"


def explain(con, c, s, x, show=True, angle=""):
    f = page(c, s, x)
    if f.exists() and not angle:
        return f.read_text()
    again = bool(angle)
    q = f"{c['name']} {x['title']}"
    hits = ai.search(con, q, k=3) + ai.library(q)
    before = [y["title"] for y in s["lessons"][:s["lessons"].index(x)]]
    t = atlas.atlas().topics.get(x.get("id"))
    if t:
        at, mind = know()
        before = [at.topics[n].title for n in sorted(t.needs, key=at.order.get) if mind.p(n) >= 0.5]
        if t.why:
            angle += f"\nChecked by hand, so it must agree with the lesson: {t.ask.splitlines()[0]} Answer: {t.answers[0]}. {t.why} Teach what is behind it, but do not use this same example."
    text = ai.chat([
        {"role": "system", "content": ai.persona()},
        {"role": "user", "content": (f"Reference:\n{ai.context(hits)}\n\n" if hits else "")
         + f"Teach one lesson. Course: {c['name']}. Stage: {s['title']}. Lesson: {x['title']}. Outcome: {x['outcome']}. "
           f"Already covered in this stage: {before or 'nothing'}. Learner: {c['level']}.\n{angle}\n"
           "Use these headings, in Markdown, 400 to 600 words in all:\n## In one sentence\n## Why it exists\n"
           "## How it works underneath\n## Worked example\n## When not to use it\n## The common mistake\n"
           "Define every new term when it first appears. Use an everyday example. Do not set an exercise."}],
        show=show, model=ai.cfg()["deep"])
    if hits:
        text += "\n\nReferences offered to the model: " + ", ".join(dict.fromkeys(ai.label(h[1], h[2]) for h in hits)) + "\n"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text((f.read_text() + f"\n\n---\nAnother angle, {TODAY()}\n\n" if f.exists() and again else f"# {x['title']}\n\n") + text)
    return text


def make_exercise(c, s, x):
    if x.get("exercise"):
        return
    k = kit(c)
    kinds = ["code", "written"] if k.get("file") else ["do", "written"]
    x["exercise"] = ai.ask_json(
        f"Course: {c['name']}. Lesson: {x['title']}. Outcome: {x['outcome']}. Learner: {c['level']}.\n"
        "Write one exercise that applies this lesson in a common everyday situation and uses every part of it. "
        + (f"kind 'code': the learner edits one file, {k['file']}, which is run with: {k['run']} . 'starter' is a file "
           "that already runs but leaves the interesting part as a TODO; never include the answer. " if k.get("file") else
           "kind 'do': the learner does something in the real tool and pastes what happened. ")
        + k.get("note", "") + " kind 'written': worked out on paper or explained; leave 'starter' empty. "
          "'expected' says how to tell it is right. 'hints' has 3, from a nudge to nearly the answer.",
        exercise_schema(kinds), ai.persona(), ai.cfg()["deep"])
    save(c)


def workdir(c, s, x):
    return folder(c) / "work" / page(c, s, x).stem


def run_code(c, d):
    k = kit(c)
    try:
        r = ai.in_sandbox(d, ["bash", "-c", k["run"]], extra=k.get("extra", []), capture_output=True, text=True,
                          errors="replace", timeout=60)
        return f"{(r.stdout + r.stderr)[-3000:].strip()}\n[exit code {r.returncode}]"
    except subprocess.TimeoutExpired:
        return "[stopped after 60 seconds: probably an endless loop or waiting for input]"


def apply(con, c, s, x):
    if not x.get("exercise"):
        print("\nwriting an exercise...")
        make_exercise(c, s, x)
    e, k, hint = x["exercise"], kit(c), 0
    print("\nAPPLY IT")
    ai.rich(f"{e['task']}\n\nRight when: {e['expected']}")
    d = workdir(c, s, x)
    code = e["kind"] == "code"
    if code:
        d.mkdir(parents=True, exist_ok=True)
        f = d / k["file"]
        if not f.exists():
            f.write_text(e["starter"].rstrip() + "\n")
        print(f"\nYour file: {f}")
    while True:
        a = say("\n  " + ("c check it   e edit   " if code else "type or paste your answer   ")
                + "? hint   q ask something   /solution   /skip   /quit\n  > ")
        if a == "?":
            print(f"  hint: {e['hints'][hint]}" if hint < len(e["hints"]) else "  no hints left")
            hint += 1
        elif a == "q" or a.startswith("q "):
            q = a[2:].strip() or say("  question: ")
            ai.chat([{"role": "system", "content": ai.persona()},
                     {"role": "user", "content": f"I am doing this exercise: {e['task']}\nMy question: {q}\n"
                      "Help me think. Do not give the solution."}], show=True)
        elif a == "/solution":
            if x["tries"] == 0:
                print("  After one honest try. It teaches more that way.")
            else:
                print(e["solution"])
                hint = 3
        elif a == "/skip":
            return None
        elif code and a == "e":
            ed = os.environ.get("EDITOR") or next((p for p in ("helix", "hx", "nvim", "vim", "nano", "vi") if shutil.which(p)), None)
            if not ed:
                print("  No editor found. Set EDITOR, or edit the file in another window.")
                continue
            subprocess.run([*shlex.split(ed), str(d / k["file"])])
        elif code and a != "c":
            print("  c, e, ?, q, /solution, /skip or /quit")
        elif a:
            if code:
                out = run_code(c, d)
                print("  | " + "\n  | ".join(out.splitlines()[-25:]))
                answer = f"File:\n{(d / k['file']).read_text(errors='replace')[:8000]}\n\nReal output when run:\n{out}"
            else:
                if len(a) < 400:                              # allow several lines
                    while (more := say("  (more, or Enter to submit) > ")):
                        a += "\n" + more
                answer = f"Learner's answer:\n{a}"
            x["tries"] += 1
            m = ai.ask_json(f"Exercise: {e['task']}\nRight when: {e['expected']}\nOne correct solution: {e['solution']}\n\n"
                            f"{answer}\n\nGrade 0 wrong, 1 partly, 2 right, 3 right and clean. Trust the real output over your "
                            "own guess. Other correct approaches count. In 'next_step' nudge; never give the solution.",
                            MARK, "You mark strictly and kindly.", ai.cfg()["deep"])
            g = min(max(0, min(3, int(m["grade"]))), 2 if hint else 3, 1 if hint > 2 else 3)
            print(f"\n  grade {g}/3\n  good: {m['good']}" + (f"\n  problem: {m['problem']}" if m["problem"] else ""))
            save(c)
            if g < 2:
                print(f"  next: {m['next_step']}")
            o = say("  Enter to " + ("go on" if g >= 2 else "try again") + ", or 0-3 to overrule me: ")
            by = "you" if o in ("0", "1", "2", "3") else "model"
            g = int(o) if by == "you" else g
            if g >= 2 or hint > 2:
                ai.log(con, "exercise", topic(c, x), grade=g, tries=x["tries"], gap=m["problem"], hints=hint, by=by)
                return g


def lesson(con, c, s, x):
    i, n = s["lessons"].index(x) + 1, len(s["lessons"])
    print(f"\n=== {s['title']}   lesson {i} of {n}: {x['title']}\n    Afterwards you can: {x['outcome']}\n")
    if x["step"] == "explain":
        f = page(c, s, x)
        if x.get("again") and x.get("shown") != x["again"]:   # it did not hold last time
            x["shown"] = x["again"]
            explain(con, c, s, x, angle="It did not hold last time. Use a different analogy, a smaller example, and name the mistake people make.")
        elif f.exists():
            ai.rich(f.read_text())
        else:
            explain(con, c, s, x)
        while (a := say("\n  Enter when it makes sense, or ask a question, or type 'again' for another angle: ")):
            if a == "again":
                explain(con, c, s, x, angle="The first explanation did not land. Use a different analogy and a smaller example.")
            else:
                ai.chat([{"role": "system", "content": ai.persona()},
                         {"role": "user", "content": f"Lesson just read:\n{page(c, s, x).read_text()[-6000:]}\n\nMy question: {a}"}], show=True)
                ai.log(con, "ask", topic(c, x), question=a)
        x["step"] = "apply"
        save(c)
    if x["step"] == "apply":
        x["did"] = apply(con, c, s, x)
        x["step"] = "check"
        save(c)
    print("\nCHECK: two questions. They come back later on their own, so you keep it.")
    grades = [x["did"]] if x.get("did") is not None else []
    t = atlas.atlas().topics.get(x.get("id"))
    if t and x.get("checked") != x.get("again", 0):
        ok = study.ask(con, t, "quiz", "1/2")                 # this one is judged by a program, not by the model
        x["checked"] = x.get("again", 0)
        if ok is not None:
            grades.append(2.5 * ok)
        save(c)
    have = [r[0] for r in con.execute("SELECT id FROM cards WHERE topic=? AND reps=0 LIMIT 2", (topic(c, x),))]
    asked = con.execute("SELECT count(*) FROM cards WHERE topic=? AND reps>0", (topic(c, x),)).fetchone()[0]
    for j in range(1 if t else 0, max(2 if t else 0, 2 - asked)):
        j -= bool(t)
        if j >= len(have):
            print("\nwriting a question...")
        g = ai.do_card(con, have[j] if j < len(have) else ai.new_card(con, topic(c, x), c["level"], library_query=f"{c['name']} {x['title']}"),
                       f"{j + 1 + bool(t)}/2")
        if g == "quit":
            raise Stop
        if g is not None:
            grades.append(g)
    x |= dict(step="done", done=TODAY(), score=sum(grades) / len(grades) / 3 if grades else None)
    save(c)
    ai.commit("courses", f"learned: {topic(c, x)}")
    if x["score"] is not None and x["score"] < 0.6:
        print(f"\nDone, but shaky ({x['score']:.0%})." + ("" if t else f" It is on your weak list:  ai revise {c['slug']}"))
    elif not t:
        print("\nLesson done.")
    if t and page(c, s, x).exists():
        study.cards_from(con, t, page(c, s, x).read_text())
        if not s["done"] and sum(y["step"] == "done" for y in s["lessons"]) >= 2:
            mind = know()[1]
            if all(mind.p(y["id"]) >= 0.5 for y in s["lessons"]) and say("\nThat was the last topic of this section. A harder question over all of it? Enter for yes, n for later: ").lower() != "n":
                checkpoint(con, c, s)


def checkpoint(con, c, s):
    """End of a stage: one deeper question, two that need earlier stages, and what was left out."""
    print(f"\n=== CHECKPOINT: {s['title']}\nHarder on purpose. One question at senior level, then the stage combined with earlier ones.")
    name = f"{c['name']}: {s['title']}"
    earlier = [y["title"] for y in c["stages"] if y["done"]][-2:]
    grades = []
    for b in [None, *earlier]:
        print("\nwriting a question...")
        g = ai.do_card(con, ai.new_card(con, name, "senior practitioner", bridge=f"{c['name']}: {b}" if b else None,
                                        model=ai.cfg()["deep"]), "checkpoint")
        if g == "quit":
            raise Stop
        if g is not None:
            grades.append(g)
    print("\nWHAT THIS STAGE LEFT OUT")
    gaps = ai.chat([{"role": "system", "content": ai.persona()},
                    {"role": "user", "content": f"Stage '{s['title']}' of a course in {c['name']} had these lessons: "
                     f"{[x['title'] for x in s['lessons']]}. Name up to 3 ideas an expert would expect here that the lessons "
                     "missed, and explain each in two or three sentences."}], show=True, model=ai.cfg()["deep"])
    f = folder(c) / "lessons" / f"{c['stages'].index(s) + 1:02}-99-what-was-left-out.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"# What '{s['title']}' left out\n\n{gaps}\n")
    scores = [x["score"] for x in s["lessons"] if x["score"] is not None] + [g / 3 for g in grades]
    s |= dict(done=TODAY(), score=sum(scores) / len(scores) if scores else None)
    save(c)
    ai.commit("courses", f"stage finished: {name}")
    print(f"\nSTAGE FINISHED: {s['title']}" + (f"   mastery {s['score']:.0%}" if s["score"] is not None else ""))


def finish(con, c):
    if not c["finished"]:
        c["finished"] = TODAY()
        save(c)
        days = (dt.date.today() - dt.date.fromisoformat(c["started"])).days + 1
        (folder(c) / "summary.md").write_text(
            f"# {c['name']}: finished {c['finished']}\n\nGoal: {c['goal']}\nTook: {days} day(s)\n\n" + "\n".join(
                f"- {s['title']}: " + ("already known" if s["known"] else f"{s['score'] or 0:.0%}") for s in c["stages"])
            + "\n\nWeakest: " + (", ".join(t for t, *_ in weak(con, c)) or "nothing stands out") + "\n")
        ai.commit("courses", f"course finished: {c['name']}")
    print(f"""COURSE FINISHED: {c['name']} on {c['finished']}.
Finishing is not keeping. The questions go on coming back in  ai quiz , at growing intervals.
  ai revise {c['slug']}            go over the weakest parts now
  ai learn {c['slug']} --deeper    add a more advanced stage""")


# ---------- how far, how good ----------
def weak(con, c=None, n=5):
    """[(topic, average grade, lapses)] worst first, from what you actually answered."""
    like = f"{c['name']}: %" if c else "%"
    rows = {}
    for t, d in con.execute("SELECT topic,data FROM events WHERE kind IN ('quiz','exercise') AND topic LIKE ? ORDER BY id", (like,)):
        rows.setdefault(t, []).append(json.loads(d)["grade"])
    out = [(t, sum(g[-3:]) / len(g[-3:]), sum(x == 0 for x in g)) for t, g in rows.items()]
    return sorted((x for x in out if x[1] < 2.2 or x[2]), key=lambda x: (x[1], -x[2]))[:n]


def fraction(c):
    if c.get("map") in atlas.atlas().maps:
        at, mind = know()
        ts = at.maps[c["map"]].topics
        return sum(mind.p(t) >= 0.5 for t in ts) / len(ts)
    part = 0
    for s in c["stages"]:
        part += 1 if s["done"] else 0.9 * sum(x["step"] == "done" for x in s["lessons"]) / max(len(s["lessons"]), 1)
    return part / len(c["stages"])


def retention(con, c):
    got = [json.loads(d) for d, in con.execute("SELECT data FROM events WHERE kind='quiz' AND topic LIKE ?", (f"{c['name']}: %",))]
    got = [d["grade"] >= 2 for d in got if not d["first"]]
    return sum(got) / len(got) if got else None, len(got)


def cmd_progress(con, a):
    m = atlas.atlas().find(a.subject) if a.subject else None
    if m and any(c.get("map") == m.slug for c in courses()):
        return study.cmd_map(con, argparse.Namespace(subject=[m.slug], know=False, forget=False, file=False))
    cs = [find(a.subject)] if a.subject else courses()
    if not cs or not cs[0]:
        ai.die("no such course yet. Start one:  ai learn postgresql")
    for c in cs:
        s, x = where(c)
        p, (keep, n) = fraction(c), retention(con, c)
        print(f"\n{c['name']}   {'#' * round(p * 24):<24} {p:.0%}" + (f"   finished {c['finished']}" if c["finished"] else ""))
        if c.get("map"):
            at, mind = know()
            pool = at.maps[c["map"]].topics
            print("  " + study.forecast(con, mind, pool) + (f"\n  next: {x['title']}" if x else "") + f"   -> ai map {c['slug']}")
            continue
        if s:
            print(f"  now: {s['title']}" + (f" > {x['title']} ({x['step']})" if x else ""))
        month = (dt.date.today() - dt.timedelta(days=14)).isoformat()
        lessons = [y for z in c["stages"] for y in z["lessons"] if y["step"] == "done"]
        recent = sum(y["done"] >= month for y in lessons)
        planned = [len(z["lessons"]) for z in c["stages"] if z["lessons"]]
        left = sum((sum(y["step"] != "done" for y in z["lessons"]) if z["lessons"] else sum(planned) / len(planned) if planned else 4)
                   for z in c["stages"] if not z["done"])
        if left and recent:
            print(f"  pace: {recent} lesson(s) in 14 days; about {left:.0f} left, so roughly {max(1, round(left / recent * 2))} week(s)")
        if keep is not None:
            print(f"  kept: {keep:.0%} of {n} later review(s)" + ("   mastered" if keep >= 0.85 and n >= 10 and c["finished"] else ""))
        if a.subject:
            for i, z in enumerate(c["stages"], 1):
                state = "known" if z["known"] else "done " if z["done"] else "now  " if z is s else "     "
                print(f"   {state} {i:>2}. {z['title']}" + (f"  {z['score']:.0%}" if z["score"] is not None else ""))
        bad = weak(con, c, 3)
        if bad:
            print("  to get better: " + "; ".join(f"{t.split(': ', 1)[1]} ({g:.1f}/3)" for t, g, _ in bad) + f"   -> ai revise {c['slug']}")


def cmd_revise(con, a):
    c = find(a.subject[:1]) or find(a.subject) if a.subject else (courses() or [None])[0]
    if not c:
        ai.die("no such course. See: ai progress")
    words = " ".join(a.subject[1:]).lower() if slug(" ".join(a.subject)) != c["slug"] else ""
    if words:                                                 # re-read one lesson
        for s in c["stages"]:
            for x in s["lessons"]:
                if words in x["title"].lower() and page(c, s, x).exists():
                    print(page(c, s, x).read_text())
    topics = [t for t, *_ in weak(con, c)]
    ids = [r[0] for r in con.execute(
        "SELECT id,topic FROM cards WHERE topic LIKE ? AND lower(topic) LIKE ? AND reps>0 ORDER BY lapses DESC, days, due",
        (f"{c['name']}: %", f"%{words}%"))]
    ids.sort(key=lambda i: con.execute("SELECT topic FROM cards WHERE id=?", (i,)).fetchone()[0] not in topics)
    ids = ids[:5]
    if not ids:
        print("Nothing answered here yet, so there is nothing to revise.")
        return
    print(f"REVISION SHEET: {c['name']}   read it, look away, then answer from memory\n")
    for i in ids:
        concept, ideal = con.execute("SELECT concept,ideal FROM cards WHERE id=?", (i,)).fetchone()
        print(f"* {concept}\n    {ideal}\n")
    try:
        say("Enter when ready: ")
        print("\n" * 40)
        for j, i in enumerate(ids, 1):
            if ai.do_card(con, i, f"{j}/{len(ids)}") == "quit":
                break
    except Stop:
        pass


# ---------- commands ----------
def prepare(con):
    """Nightly: write the next explanation, exercise and questions, so tomorrow starts at once."""
    if study.prepare(con):
        return
    for c in courses()[:1]:
        s, x = where(c)
        if not s or not c["setup"]:
            return
        if not s["lessons"]:
            plan_stage(con, c, s)
            x = s["lessons"][0]
        if x:
            explain(con, c, s, x, show=False)
            make_exercise(c, s, x)
            n = con.execute("SELECT count(*) FROM cards WHERE topic=?", (topic(c, x),)).fetchone()[0]
            for _ in range(2 - n):
                ai.new_card(con, topic(c, x), c["level"], model=ai.cfg()["deep"], library_query=f"{c['name']} {x['title']}")


def cmd_learn(con, a):
    try:
        c = find(a.subject) if a.subject else (courses() or [None])[0]
        if a.subject and (not c or c.get("map") or atlas.atlas().find(a.subject)):
            m = atlas.atlas().find(a.subject) or study.draw(con, " ".join(a.subject))
            if m:
                return study.learn_map(con, m)
        elif c and c.get("map") in atlas.atlas().maps:
            return study.learn_map(con, atlas.atlas().maps[c["map"]])
        if not c:
            if not a.subject:
                ai.die("name anything:  ai learn c    ai learn postgresql    ai learn linear algebra")
            c = new_course(con, " ".join(a.subject))
        save(c)
        if a.deeper:
            got = ai.ask_json(f"A learner finished a course in {c['name']} with stages {[s['title'] for s in c['stages']]}. "
                              "Give 1 more advanced stage title that builds on them.", STAGES, ai.persona(), ai.cfg()["deep"])
            c["stages"] += [dict(title=t, done="", known=False, lessons=[], score=None) for t in got["stages"][:1]]
            c["finished"] = ""
            save(c)
        if not c["setup"]:
            setup(con, c)
        s, x = where(c)
        if not s:
            finish(con, c)
            return
        done = sum(bool(z["done"]) for z in c["stages"])
        print(f"\n{c['name']}   stage {done + 1} of {len(c['stages'])}   {fraction(c):.0%}   (/quit at any prompt; your place is kept)")
        due = [r[0] for r in con.execute("SELECT id FROM cards WHERE reps>0 AND due<=? AND topic LIKE ? ORDER BY due LIMIT 3",
                                         (TODAY(), f"{c['name']}: %"))]
        if due:
            print("\nWARM-UP: from earlier lessons")
        for i, cid in enumerate(due, 1):
            if ai.do_card(con, cid, f"{i}/{len(due)}") == "quit":
                raise Stop
        if not s["lessons"]:
            print(f"\nplanning the stage: {s['title']}...")
            plan_stage(con, c, s)
            x = s["lessons"][0]
            for i, y in enumerate(s["lessons"], 1):
                print(f"  {i}. {y['title']}")
        if x:
            lesson(con, c, s, x)
            _, x = where(c)
        if not x:
            checkpoint(con, c, s)
        s, x = where(c)
        if not s:
            finish(con, c)
        else:
            print(f"Next: {x['title'] if x else s['title']}   -> ai learn")
        ai.in_background("prepare")
    except (Stop, study.Enough):
        print("\nSaved. Continue with:  ai learn")


import study  # noqa: E402  study.py needs the names above
