"""The session that picks itself, the placement test, and the maps you look at.

`ai study` decides what to do from the map (atlas.py): first what is about to fade, as
few questions as cover it, then your cards, then the new topic that opens the most.
"""
import datetime as dt
import json
import os
import re
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

import ai
import atlas
import learn
from learn import Stop, _arr, _obj, _s, say

MARK = {"solid": "●", "guess": "◍", "due": "◐", "ready": "○", "later": "·"}
WORD = {"solid": "you showed it", "guess": "follows from other answers", "due": "fading, comes back soon", "ready": "you can start it now",
        "later": "needs something else first"}
GOALS = Path(__file__).resolve().parent / "maps", ai.HOME / "maps"
MAPPED = _obj(topics=_arr(_obj(title=_s, needs={"type": "array", "maxItems": 4, "items": {"type": "integer"}}), 7))
PROGRAM = _obj(program=_s, prints=_s, why=_s)
SHORT = _obj(question=_s, answer=_s, why=_s)
BLIND = _obj(answer=_s)
CARDS = _obj(cards=_arr(_obj(front=_s, back=_s), 4))


# ---------- one question a program can check ----------
def guessable(ask, answers):
    """Yes or no, or 'this or that': a right answer proves less."""
    first = atlas.tidy(answers[0])
    return first in ("yes", "no", "true", "false") or len(first) > 1 and f" {first}" in f" {atlas.tidy(ask)}" and " or " in ask


def show(ask, kit=""):
    head, _, code = ask.partition("\n")
    ai.rich(head + (f"\n\n```{ {'postgresql': 'sql', 'assembly': 'nasm'}.get(kit, kit) }\n{code}\n```" if code else ""))


def write_question(con, t):
    """A new question whose answer does not come from the model alone: a program is really run,
    anything else has to be answered the same way twice by the model without seeing the answer."""
    m = atlas.atlas().maps[t.subject]
    kit = learn.KITS.get(m.kit) or {}
    old = [t.ask] * bool(t.ask) + [r[0] for r in con.execute("SELECT ask FROM questions WHERE topic=?", (t.id,))]
    for _ in range(2):
        try:
            if kit.get("file") and m.kit not in ("postgresql", "assembly"):
                got = ai.ask_json(
                    f"Subject: {m.name}. Topic: {t.title}.\nWrite one complete program for {kit['file']} of at most 15 lines whose output shows "
                    "whether someone understands this topic. It takes no input, uses no time, no random numbers and no network, and prints one "
                    f"short line. 'prints' is that line. 'why' explains it in one sentence. Do not hint at the output in comments.\nNot like these: {old[-4:]}",
                    PROGRAM, ai.persona(), ai.cfg()["deep"])
                outs = []
                for _ in range(2):
                    with tempfile.TemporaryDirectory(dir=learn.scratch()) as d:
                        Path(d, kit["file"]).write_text(got["program"].strip() + "\n")
                        r = ai.in_sandbox(Path(d), ["bash", "-c", kit["run"]], extra=kit.get("extra", []), capture_output=True, text=True, errors="replace", timeout=40)
                        outs.append((r.returncode, r.stdout.strip()))
                code, out = outs[0]
                if outs[0] != outs[1] or code or not 0 < len(out) <= 70 or "\n" in out:
                    continue
                ask = "What does this print?\n" + got["program"].strip()
                why = got["why"] if atlas.right(got["prints"], [out]) else "This is what it printed when it was run."
                answers = [out]
            else:
                got = ai.ask_json(
                    f"Subject: {m.name}. Topic: {t.title}.\nWrite one question that can only be answered by someone who understands this topic, from an "
                    "everyday situation. The answer must be one number, one word or a very short phrase that can only be written one way. "
                    f"Do not ask for a definition. 'why' explains it in one sentence.\nNot like these: {old[-4:]}", SHORT, ai.persona(), ai.cfg()["deep"])
                ask, answers, why = got["question"].strip(), [got["answer"].strip()], got["why"]
                if not answers[0] or len(answers[0]) > 40:
                    continue
                blind = [ai.ask_json(f"{ask}\n\nWork it out carefully. 'answer' holds only the final answer: one number, word or very short phrase.",
                                     BLIND, "You answer exactly.", ai.cfg()["deep"])["answer"] for _ in range(2)]
                if not all(atlas.right(b, answers) for b in blind):
                    continue
        except (subprocess.SubprocessError, OSError):
            continue
        cur = con.execute("INSERT INTO questions(topic,ask,answers,why,made) VALUES(?,?,?,?,?)", (t.id, ask, json.dumps(answers), why, learn.TODAY()))
        con.commit()
        return dict(id=cur.lastrowid, ask=ask, answers=answers, why=why)
    return None


def question(con, t, write=True):
    """The question on the map first; after that, new ones, so you never just remember an answer."""
    con.executescript(atlas.TABLE)
    used = [r[0] for r in con.execute("SELECT ts FROM evidence WHERE topic=? AND note='map' ORDER BY ts DESC LIMIT 1", (t.id,))]
    if t.ask and (not used or (dt.datetime.now() - dt.datetime.fromisoformat(used[0])).days > 75):
        return dict(id=None, ask=t.ask, answers=t.answers, why=t.why)
    r = con.execute("SELECT id,ask,answers,why FROM questions WHERE topic=? AND used IS NULL ORDER BY id LIMIT 1", (t.id,)).fetchone()
    if r:
        return dict(id=r[0], ask=r[1], answers=json.loads(r[2]), why=r[3])
    if write:
        print("\nwriting a question...", flush=True)
        if (q := write_question(con, t)):
            return q
    return dict(id=None, ask=t.ask, answers=t.answers, why=t.why) if t.ask else None


def ask(con, t, kind, head, explain=True, write=True):
    """Put one checked question. Returns True or False, None when there is none or it was skipped."""
    q = question(con, t, write)
    if not q:
        return None
    print(f"\n[{head}]" + ("" if kind == "place" else f" {t.title}"))
    show(q["ask"], atlas.atlas().maps[t.subject].kit)
    began = time.time()
    a = say("  your answer, or ? if you don't know > ")
    while a == "":
        a = say("  type an answer, or ? > ")
    if a == "/skip":
        return None
    if a == "/enough":
        raise Enough
    ok = a != "?" and atlas.right(a, q["answers"])
    if explain:
        print(("  right. " if ok else f"  it is: {q['answers'][0]}\n  ") + (q["why"] or ""))
        if not ok and a != "?" and say("  Enter to go on, or r if your answer means the same: ").lower() == "r":
            ok = True
    else:
        print("  ✓" if ok else "  –")
    weight = 0.6 if ok and guessable(q["ask"], q["answers"]) else 1.0
    atlas.note(con, t.id, kind, float(ok), weight, "" if q["id"] else "map")
    if q["id"]:
        con.execute("UPDATE questions SET used=? WHERE id=?", (learn.TODAY(), q["id"]))
        con.commit()
    ai.log(con, "checked", t.id, right=ok, seconds=round(time.time() - began), said=a[:200])
    return ok


class Enough(Exception):
    """The learner has had enough of the test; what was answered counts."""


# ---------- the placement test ----------
def placed(con, slug):
    con.executescript(atlas.TABLE)
    return bool(con.execute("SELECT 1 FROM evidence WHERE topic=? AND kind='level' LIMIT 1", (slug,)).fetchone())


def place(con, m, limit=40):
    """Find out what you know in one subject with as few questions as possible."""
    a = atlas.atlas()
    print(f"\n{m.name}: {len(m.topics)} topics. A few questions find out which of them you know.\n"
          "Each answer also says something about the topics around it, so you will not be asked everything.\n"
          "Type ? when you don't know. A guess only misplaces you. /enough stops early.\n")
    level = say("Where are you now?  1 new to it   2 know some   3 use it already  > ")
    level = int(level) if level in ("1", "2", "3") else 2
    con.executescript(atlas.TABLE)
    con.execute("DELETE FROM evidence WHERE topic=? AND kind='level'", (m.slug,))
    atlas.note(con, m.slug, "level", level, 1)
    hand = all(t.ask for t in m.topics.values())
    limit, done, wrong, pool = limit if hand else min(limit, 14), [], [], list(m.topics)
    try:
        while len(done) < limit:
            mind = atlas.mind(con)
            tid = mind.ask_next(pool, done)
            if not tid:
                break
            settled = sum(abs(mind.p(t) - 0.5) > 0.3 for t in pool) / len(pool)
            ok = ask(con, a.topics[tid], "place", f"question {len(done) + 1}, {settled:.0%} of the map is clear", explain=False)
            done.append(tid)
            if ok is False:
                wrong.append(tid)
    except Enough:
        pass
    mind = atlas.mind(con)
    if wrong:
        print("\nWhat you did not know, with the reason:")
        for tid in wrong:
            t = a.topics[tid]
            if t.ask:
                print(f"\n  {t.title}\n    {t.ask.splitlines()[0]}\n    {t.answers[0]}. {t.why}")
    n = sum(mind.p(t) >= 0.5 for t in pool)
    print(f"\nAfter {len(done)} question{'s' * (len(done) != 1)}: you know about {n} of {len(pool)} topics in {m.name}.")
    here = [s for s, ts in m.sections.items() if all(mind.p(t.id) >= 0.5 for t in ts)]
    if here:
        print("  done     " + ", ".join(here))
    nxt, why = mind.next(pool)
    if nxt:
        print(f"  next     {a.topics[nxt].title}, because {why}")
    print(f"See it all:  ai map {m.slug}")
    return mind


# ---------- drawing a map for any other subject ----------
def draw(con, name):
    """The model plans the topics one section at a time. Links may only point back, so there are no circles."""
    key = learn.ALIAS.get(learn.slug(name), learn.slug(name))
    slug = re.sub(r"[^a-z0-9]+", "-", key.replace("+", "p").replace("#", "sharp")).strip("-")
    sections = learn.PATHS.get(key)
    if not sections:
        print(f"\nplanning {name}...", flush=True)
        sections = [s["title"] if isinstance(s, dict) else s for s in ai.ask_json(
            f"Plan a complete course in: {name}\nGive 6 to 9 stage titles from foundations to advanced, each depending only on earlier ones, covering "
            "the whole subject. Be specific: 'Limits and continuity', not 'Advanced topics'.", learn.STAGES, ai.persona(), ai.cfg()["deep"])["stages"]]
    sections = [s for s in sections if not s.lower().startswith("capstone")]
    out, all_, ids = [f"# {name[:1].upper() + name[1:]}", f"about: drawn by {ai.cfg()['deep']} on {learn.TODAY()}; change anything you like",
                      f"kit: {key if key in learn.KITS else 'science' if set(learn.slug(name).split('-')) & learn.SCIENCES else ''}"], [], set()
    for sec in sections:
        print(f"  {sec}", flush=True)
        listed = "\n".join(f"{i}. {t}" for i, (_, t) in enumerate(all_, 1))
        got = ai.ask_json(
            f"Subject: {name}. Sections: {sections}.\n" + (f"Topics so far, numbered:\n{listed}\n\n" if all_ else "")
            + f"List the 3 to 7 topics of the section '{sec}', in the order one learns them. A topic takes about 30 minutes and is one skill or idea, "
              f"named in at most 7 words. The first one here gets number {len(all_) + 1}. 'needs' holds the numbers of the 1 to 3 topics someone must "
              "already know for it, only smaller numbers; empty only for the very first ones.", MAPPED, ai.persona(), ai.cfg()["deep"])
        out.append(f"\n## {sec}")
        first = len(all_)
        for t in got["topics"]:
            title = " ".join(t["title"].replace("|", "/").split())[:80]
            tid = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:32].strip("-") or f"t{len(all_)}"
            if any(title.lower() == x.lower() for _, x in all_):
                continue
            while tid in ids:
                tid += "x"
            needs = [n for n in dict.fromkeys(t["needs"]) if isinstance(n, int) and 0 < n <= len(all_)][:4]
            if not needs and all_:                             # nothing hangs in the air
                needs = [len(all_)] if len(all_) > first else [first]
            out.append(f"{tid} | {title} | {' '.join(all_[n - 1][0] for n in needs)}")
            all_.append((tid, title))
            ids.add(tid)
    if len(all_) < 6:
        return None
    atlas.MINE.mkdir(parents=True, exist_ok=True)
    (atlas.MINE / f"{slug}.map").write_text("\n".join(out) + "\n")
    m = atlas.atlas(fresh=True).maps[slug]
    ai.commit("maps", f"map: {name}")
    print(f"\n{len(m.topics)} topics. A model drew this map, so look it over: {m.path}")
    return m


# ---------- what you are working towards ----------
def goals():
    out = {}
    for d in GOALS:
        for f in sorted(d.glob("*.goal")) if d.exists() else []:
            lines = [x.split("#")[0].strip() for x in f.read_text().splitlines()]
            out[f.stem] = [w for x in lines for w in x.split()]
    return out


def targets(words):
    """'java', 'spring:transactions' or the name of a goal, as topic ids."""
    a, out = atlas.atlas(), []
    for w in words:
        if w in goals():
            out += targets(goals()[w])
        elif w in a.topics:
            out.append(w)
        elif (m := a.find(w)):
            out += m.topics
        elif ":" in w and (m := a.find(w.split(":")[0])) and (sec := [s for s in m.sections if w.split(":", 1)[1].replace("-", " ").lower() in s.lower()]):
            out += [t.id for s in sec for t in m.sections[s]]
        else:
            ai.die(f"no map or goal called '{w}'. Subjects: {', '.join(a.maps)}. Goals: {', '.join(goals())}")
    return list(dict.fromkeys(out))


def aim(con):
    """(name, topics) of what you work towards now: your goal, or the subject you studied last."""
    st = ai.state()
    if st.get("goal"):
        try:
            return " and ".join(atlas.atlas().maps[w].name if w in atlas.atlas().maps else w for w in st["goal"]), targets(st["goal"])
        except SystemExit:
            ai.state(goal=None)
    c = next((c for c in learn.courses() if c.get("map") in atlas.atlas().maps), None)
    return (atlas.atlas().maps[c["map"]].name, list(atlas.atlas().maps[c["map"]].topics)) if c else ("", [])


def minutes_each(con):
    """How long a new topic takes you, from the last ones; half an hour until there are five."""
    got = [json.loads(d).get("minutes") for d, in con.execute("SELECT data FROM events WHERE kind='topic' ORDER BY id DESC LIMIT 15")]
    got = [g for g in got if g]
    return max(5, statistics.median(got)) if len(got) >= 5 else 30


def forecast(con, mind, pool, name=""):
    left = [t for t in pool if mind.p(t) < 0.5]
    if not left:
        return f"Nothing left to learn{' for ' + name if name else ''}. Reviews go on, so that it stays."
    each, st = minutes_each(con), ai.state()
    hours = len(left) * each / 60 * 1.25                      # a quarter on top for reviews
    text = f"{len(left)} topic{'s' * (len(left) > 1)} left, about {hours:.0f} hour{'s' * (round(hours) != 1)} with reviews"
    if st.get("by") and st.get("goal"):
        days = (dt.date.fromisoformat(st["by"]) - dt.date.today()).days
        if days > 0:
            return text + f". To be ready by {st['by']}: {hours * 60 / days:.0f} minutes a day"
        return text + f". The date you set, {st['by']}, has passed"
    a_day = st.get("minutes", 25)
    return text + f". At {a_day} minutes a day: {(dt.date.today() + dt.timedelta(days=round(hours * 60 / a_day))):%-d %B %Y}"


def cmd_goal(con, a):
    if a.words == ["off"]:
        ai.state(goal=None, by=None)
        return print("No goal. A session follows the subject you studied last.")
    if a.by:
        try:
            dt.date.fromisoformat(a.by)
        except ValueError:
            ai.die("a date like 2027-04-01")
    if a.words:
        targets(a.words)                                       # stops here when a word is unknown
        ai.state(goal=a.words, by=a.by)
    elif a.by:
        ai.state(by=a.by)
    name, pool = aim(con)
    if not pool:
        print("No goal yet. Goals that came with this: " + ", ".join(goals()) + f"\nOr name subjects:  ai goal java c\nYour own: a text file in {atlas.MINE}, such as thesis.goal")
        return
    mind = atlas.mind(con)
    want = mind.wanted(pool)
    subjects = {}
    for t in want:
        subjects.setdefault(t.split(":")[0], []).append(t)
    print(f"Goal: {name}")
    for s, ts in sorted(subjects.items(), key=lambda x: -len(x[1])):
        k = sum(mind.p(t) >= 0.5 for t in ts)
        print(f"  {atlas.atlas().maps[s].name:<34} {'#' * round(k / len(ts) * 20):<20} {k} of {len(ts)}" + ("" if placed(con, s) else "   not tested yet"))
    print("\n" + forecast(con, mind, want))


# ---------- looking at the map ----------
def look(con, mind, t):
    """(mark, word) for one topic; what you never answered yourself is marked as concluded."""
    st = mind.state(t)
    return "guess" if st == "solid" and not any(g for _, g, _ in mind.shown.get(t, [])) else st


def cmd_map(con, a):
    at = atlas.atlas()
    words = list(a.subject)
    if a.know or a.forget:
        t = at.topic(words) if words else None
        if not t:
            ai.die("which topic? For example:  ai map java:records --know")
        atlas.note(con, t.id, "said", 1.0 if a.know else 0.0)
        return print(f"{t.title}: " + ("noted. It comes back once, to make sure." if a.know else "back on the list of what to learn."))
    mind = atlas.mind(con)
    if not words:
        print("● known  ◐ fading  ○ ready to start  · needs something first\n")
        for m in sorted(at.maps.values(), key=lambda m: (not placed(con, m.slug), m.name)):
            s, n = mind.summary(m.topics), len(m.topics)
            know = s["solid"] + s["due"]
            if placed(con, m.slug):
                print(f"  {m.name:<34} {'●' * round(s['solid'] / n * 20) + '◐' * round(s['due'] / n * 20):<21} {know:>3} of {n:<3} {s['ready']:>2} ready")
            else:
                print(f"  {m.name:<34} {'not tested yet':<21} {n:>3} topics    ai learn {m.slug}")
        for x in at.trouble:
            print(f"  ! {x}")
        name, pool = aim(con)
        if pool:
            print(f"\nNow: {name}. {forecast(con, mind, mind.wanted(pool))}")
        return print("\nOne subject:  ai map java     one topic:  ai map java streams     any other subject:  ai learn NAME draws a map")
    m = at.find(words) or at.find(words[0])
    if not m:
        t = at.topic(words)
        return about(con, mind, t) if t else ai.die(f"no map or topic like '{' '.join(words)}'. Subjects: {', '.join(at.maps)}")
    rest = words[len(words) if at.find(words) else 1:]
    if a.file:
        return print(own_map(m.slug))
    if rest:
        t = at.topic(rest, m.slug)
        return about(con, mind, t) if t else ai.die(f"no topic like '{' '.join(rest)}' in {m.name}")
    s = mind.summary(m.topics)
    print(f"{m.name}   {s['solid'] + s['due']} of {len(m.topics)}" + ("" if placed(con, m.slug) else "   (not tested yet: ai learn " + m.slug + ")")
          + "\n● you showed it  ◍ follows from other answers  ◐ fading  ○ ready  · needs something first")
    for sec, ts in m.sections.items():
        print(f"\n{sec}")
        for t in ts:
            k = look(con, mind, t.id)
            gap = [at.topics[n].title for n in t.needs if mind.p(n) < 0.5] if k == "later" else []
            print(f"  {MARK[k]} {t.title}" + (f"   needs: {', '.join(gap)}" if gap else ""))
    nxt, why = mind.next(m.topics)
    print(f"\n{forecast(con, mind, m.topics)}" + (f"\nNext: {at.topics[nxt].title}, because {why}   -> ai study" if nxt else ""))


def own_map(slug):
    """Your copy of a map: the one that came with the setup stays as it is."""
    m = atlas.atlas().maps[slug]
    if m.path.parent != atlas.MINE:
        atlas.MINE.mkdir(parents=True, exist_ok=True)
        (atlas.MINE / m.path.name).write_text(m.path.read_text())
        return atlas.MINE / m.path.name
    return m.path


def about(con, mind, t, out=print):
    at, k = atlas.atlas(), look(con, mind, t.id)
    out(f"{t.title}   ({at.maps[t.subject].name}, {t.section})\n{MARK[k]} {WORD[k]}" + (f", {mind.p(t.id):.0%} sure" if t.id not in mind.shown else ""))
    if mind.p(t.id) >= 0.5 and t.id in mind.stable:
        d = mind.due_in(t.id)
        out(f"You still have it with {mind.has(t.id):.0%}. " + (f"Due in {d:.0f} day{'s' * (round(d) != 1)}." if d >= 0.5 else "Due now."))
    for head, ids in (("Rests on", t.needs), ("Opens", at.used_by[t.id])):
        if ids:
            out(f"\n{head}")
            for n in sorted(ids, key=at.order.get)[:12]:
                out(f"  {MARK[look(con, mind, n)]} {at.topics[n].title}" + ("" if at.topics[n].subject == t.subject else f"   ({at.maps[at.topics[n].subject].name})"))
    if t.id in mind.shown:
        out("\nYour answers")
        for when, good, kind in mind.shown[t.id][-6:]:
            out(f"  {when:%-d %b %Y}  {'right' if good else 'not yet'}   {dict(place='placement test', quiz='question', exercise='exercise', review='review', card='Anki card').get(kind, kind)}")
    out(f"\nKnow it already?  ai map {t.id} --know     Not really?  ai map {t.id} --forget")


# ---------- the session ----------
def teach(con, tid):
    """One new topic: a quick check whether you know it after all, the lesson, an exercise, and proof."""
    at, t = atlas.atlas(), atlas.atlas().topics[tid]
    mind = atlas.mind(con)
    if t.id not in mind.shown and t.ask and (mind.p(tid) > 0.2 or not placed(con, t.subject)):
        print("\nMaybe you know this one. If you can answer, we skip it.")
        if ask(con, t, "place", "quick check", write=False) and atlas.mind(con).p(tid) >= 0.5:
            print("  You do. On to the next.")
            return "known"
    c = learn.map_course(con, at.maps[t.subject])
    if not c["setup"] and learn.kit(c):
        learn.setup(con, c)
    s, x = next((s, x) for s in c["stages"] for x in s["lessons"] if x["id"] == tid)
    if x["step"] == "done":                                    # it came back, so it did not hold: a fresh exercise, another angle
        x.update(step="explain", exercise=None, tries=0, again=x.get("again", 0) + 1)
        learn.save(c)
    began = time.time()
    learn.lesson(con, c, s, x)
    ai.log(con, "topic", tid, minutes=min(90, round((time.time() - began) / 60)))
    if atlas.mind(con).p(tid) < 0.5:
        rest_on(con, t, x.get("again", 0) + 1)
        return "again"
    m, mind = at.maps[t.subject], atlas.mind(con)
    print(f"\nYours now: {t.title}. {sum(mind.p(k) >= 0.5 for k in m.topics)} of {len(m.topics)} in {m.name}.")
    return "learned"


def rest_on(con, t, times):
    """You stumbled. Often the hole is one floor down, so look there, but only where you never showed it."""
    mind, at = atlas.mind(con), atlas.atlas()
    doubt = [n for n in sorted(t.needs, key=mind.p) if not any(g for _, g, _ in mind.shown.get(n, [])) and at.topics[n].ask]
    if times < 2 or not doubt:
        return print("\nNot there yet. It comes back next time, explained another way and with a new exercise.")
    if doubt:
        print(f"\nThis did not hold twice. Maybe the trouble is below it: {at.topics[doubt[0]].title}.")
        if ask(con, at.topics[doubt[0]], "place", "one floor down", write=False) is False:
            print("  That is where the hole is. It comes first next time.")


def review(con, tid, also, head):
    at = atlas.atlas()
    t = at.topics[tid]
    if also:
        print(f"\n(this one also refreshes: {', '.join(at.topics[x].title for x in also)})")
    ok = ask(con, t, "review", head)
    if ok is None:                                             # no checked question to be had: an open one, judged by the model and you
        m = at.maps[t.subject]
        g = ai.do_card(con, ai.new_card(con, f"{m.name}: {t.title}", "someone who learned this and should still know it"), head)
        if g == "quit":
            raise Stop
    return ok


def cmd_study(con, a):
    import pile
    at, st = atlas.atlas(), ai.state()
    if a.minutes:
        ai.state(minutes=a.minutes)
    length = (a.minutes or st.get("minutes", 25)) * 60
    began, before, cards, new, seen = time.time(), atlas.mind(con), 0, [], []
    if a.topic:
        return one_topic(con, a.topic)
    name, pool = aim(con)
    try:
        if not pool:
            print("What do you want to study? Any subject. These have a map already:\n  " + ", ".join(m.name for m in at.maps.values())
                  + "\nOr a goal that joins several: " + ", ".join(goals()))
            w = say("\nName one: ")
            if not w:
                return
            if w.lower() in goals():
                ai.state(goal=[w.lower()])
            elif (m := at.find(w) or draw(con, w)):
                ai.state(goal=[m.slug])
            at = atlas.atlas()
            name, pool = aim(con)
        subjects = list(dict.fromkeys(t.split(":")[0] for t in pool))
        untested = [s for s in subjects if not placed(con, s)]
        rest = [t for t in pool if t.split(":")[0] not in untested]
        if untested:
            must = not rest or not before.next(rest)[0]
            more = f" (then {len(untested) - 1} more, another day)" if len(untested) > 1 else ""
            if must or say(f"\nNot tested yet: {at.maps[untested[0]].name}{more}. Enter to find out now what you know in it, n for later: ").lower() != "n":
                place(con, at.maps[untested[0]])
                learn.map_course(con, at.maps[untested[0]])
                untested = untested[1:]
                before = atlas.mind(con)
                if say("\nEnter to learn the first new topic now, or q for today: ").lower() == "q":
                    return
        spent = lambda: time.time() - began  # noqa: E731

        # 1. your Anki cards, at most a third of the time
        if pile.on() and (n := pile.due()):
            print(f"\nCARDS   {n} due in Anki")
            cards = pile.go(con, limit=a.cards, until=began + length / 3)
        # 2. what is about to fade: from everything you ever learned, not only this goal
        mind = atlas.mind(con)
        due = mind.reviews(at.topics, 3)
        if due:
            waiting = sum(mind.state(t) == "due" for t in at.topics)
            print(f"\nREVIEW   {waiting} topic{'s' * (waiting > 1)} fading; {len(due)} question{'s' * (len(due) > 1)} now")
        for i, (t, also) in enumerate(due, 1):
            if spent() > length * 0.6 and i > 1:
                break
            review(con, t, also, f"{i} of {len(due)}")
            seen.append(t)
        # 3. new topics while there is time
        while True:
            mind = atlas.mind(con)
            want = [t for t in mind.wanted([t for t in pool if t.split(":")[0] not in untested]) if t not in new]
            nxt, why = mind.next(want, new[-1] if new else "")
            if not nxt:
                print("\nNothing new is waiting here. " + forecast(con, mind, mind.wanted(pool), name))
                break
            sub = nxt.split(":")[0]
            print(f"\nNEW   {at.topics[nxt].title}   ({at.maps[sub].name})\nChosen because {why}.")
            if teach(con, nxt) != "known":
                new.append(nxt)
            if spent() > length * 0.8:
                break
            if say("\nEnter for the next topic, q for today: ").lower() == "q":
                break
    except (Stop, Enough):
        print("\nSaved.")
    finally:
        pile.done()
    after = atlas.mind(con)
    got = [t for t in at.topics if after.p(t) >= 0.5 > before.p(t)]
    fresh = [t for t in at.topics if t not in seen and t not in got and t in before.stable and after.due_in(t) > before.due_in(t) + 1]
    print(f"\nTODAY   {round((time.time() - began) / 60)} minutes   {cards} card{'s' * (cards != 1)}, {len(seen)} review{'s' * (len(seen) != 1)}, {len(new)} new topic{'s' * (len(new) != 1)}"
          + (f"\n  you now know: {', '.join(at.topics[t].title for t in got[:8])}" + (f" and {len(got) - 8} more" if len(got) > 8 else "") if got else "")
          + (f"\n  kept fresh without a question: {len(fresh)}" if fresh else ""))
    if pool:
        nxt, why = after.next(after.wanted(pool))
        print("  " + forecast(con, after, after.wanted(pool)) + (f"\n  next time: {at.topics[nxt].title}" + ("" if nxt in pool else ", a quick check") if nxt else ""))
    ai.commit("courses", "study session")
    ai.in_background("prepare")


def learn_map(con, m):
    """`ai learn java`: this one subject, whatever the goal is."""
    if not placed(con, m.slug):
        place(con, m)
        learn.map_course(con, m)
        if say("\nEnter to start with the first topic, or q for today: ").lower() == "q":
            return
    c = learn.map_course(con, m)
    mind = atlas.mind(con)
    nxt, why = mind.next(m.topics)
    if not nxt:
        return learn.finish(con, c)
    print(f"\n{m.name}   {learn.fraction(c):.0%} known   (/quit at any prompt; your place is kept)\n\nNEW   {atlas.atlas().topics[nxt].title}\nChosen because {why}.")
    teach(con, nxt)
    mind = atlas.mind(con)
    nxt, _ = mind.next(m.topics)
    print("\n" + forecast(con, mind, m.topics) + (f"\nNext: {atlas.atlas().topics[nxt].title}   -> ai learn {m.slug}" if nxt else ""))
    import pile
    pile.done()
    ai.in_background("prepare")


def prepare(con):
    """Nightly and after a session: write what comes next, so it starts at once."""
    at = atlas.atlas()
    mind = atlas.mind(con)
    _, pool = aim(con)
    if not pool:
        return False
    fading = sorted((t for t in at.topics if mind.p(t) >= 0.5 and t in mind.stable and mind.due_in(t) < 2), key=mind.due_in)[:3]
    for t in fading:                                           # tomorrow's reviews: a fresh question each
        if not con.execute("SELECT 1 FROM questions WHERE topic=? AND used IS NULL", (t,)).fetchone():
            used = con.execute("SELECT 1 FROM evidence WHERE topic=? AND note='map'", (t,)).fetchone()
            if used or not at.topics[t].ask:
                write_question(con, at.topics[t])
    nxt, _ = mind.next([t for t in pool if placed(con, t.split(":")[0])])   # what is borrowed from other subjects only gets a quick check
    if nxt:
        c = learn.map_course(con, at.maps[nxt.split(":")[0]])
        s, x = next((s, x) for s in c["stages"] for x in s["lessons"] if x["id"] == nxt)
        if x["step"] != "done":
            learn.explain(con, c, s, x, show=False)
            if c["setup"] or not learn.kit(c):
                learn.make_exercise(c, s, x)
    return True


def one_topic(con, words):
    """The topic you picked on the map, or the first thing it still needs."""
    import pile
    at = atlas.atlas()
    t = at.topic(words) or ai.die(f"no topic like '{words}'")
    mind = atlas.mind(con)
    first = [n for n in mind.missing(t.id) if n in mind.wanted(at.maps[t.subject].topics)] if mind.state(t.id, mind.wanted(at.maps[t.subject].topics)) == "later" else []
    try:
        if first:
            print(f"{t.title} needs {len(first)} thing{'s' * (len(first) > 1)} first: {', '.join(at.topics[n].title for n in first[:6])}{' ...' if len(first) > 6 else ''}")
            if say("Enter to start with the first topic, or q for today: ").lower() == "q":
                return
        tid = first[0] if first else t.id
        print(f"\nNEW   {at.topics[tid].title}   ({at.maps[t.subject].name})")
        teach(con, tid)
        print("\n" + forecast(con, atlas.mind(con), at.maps[t.subject].topics))
    except (Stop, Enough):
        print("\nSaved.")
    finally:
        pile.done()


def cards_from(con, t, text):
    """After a lesson: small facts worth keeping, for Anki. You choose which."""
    import pile
    if not pile.on():
        return
    print("\nwriting cards...", flush=True)
    got = ai.ask_json(
        f"Lesson: {t.title}\n\n{text[-5000:]}\n\nWrite 2 to 4 flashcards for the facts of this lesson that are easy to forget: names, numbers, rules, traps. "
        "Each asks one thing, can be answered in a few words, and makes sense months later without the lesson. No lists, no yes/no questions.",
        CARDS, ai.persona(), ai.cfg()["deep"])["cards"]
    got = [c for c in got if c["front"].strip() and c["back"].strip()]
    if not got:
        return
    print("\nCARDS FOR ANKI")
    for i, c in enumerate(got, 1):
        print(f"  {i}. {c['front']}\n     {c['back']}")
    a = say("  Enter keeps them all, or type the numbers to keep, 0 for none: ")
    keep = got if not a else [c for i, c in enumerate(got, 1) if str(i) in re.findall(r"\d+", a)]
    if keep:
        n = pile.add([dict(front=c["front"], back=c["back"], topic=t.id) for c in keep], atlas.atlas().maps[t.subject].name)
        print(f"  {n} card{'s' * (n != 1)} in Anki.")


# ---------- learning from how you use the rest ----------
def notice(con):
    """Nightly: questions you asked in a chat that belong to a topic you do not know yet move it up."""
    last = ai.state().get("noticed", 0)
    try:
        msgs = con.execute("SELECT id,text,ts FROM msgs WHERE role='user' AND id>? ORDER BY id LIMIT 200", (last,)).fetchall()
    except Exception:                                          # no chats yet
        return 0
    msgs = [m for m in msgs if 12 < len(m[1]) < 1500]
    if not msgs:
        return 0
    at = atlas.atlas()
    ids = list(at.topics)
    store = ai.HOME / "maps" / ".vectors.json"
    names = [f"{at.maps[at.topics[t].subject].name}: {at.topics[t].title}" for t in ids]
    old = json.loads(store.read_text()) if store.exists() else {}
    if old.get("names") != names or old.get("model") != ai.cfg()["embed"]:
        vecs = [v for i in range(0, len(names), 64) for v in ai.embed(names[i:i + 64])]
        old = dict(names=names, model=ai.cfg()["embed"], vecs=[[round(float(x), 5) for x in v] for v in vecs])
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps(old))
    n, mind = 0, atlas.mind(con)
    for (mid, text, ts), v in zip(msgs, ai.embed([m[1] for m in msgs], query=True)):
        score, best = max((sum(a * b for a, b in zip(v, w)), t) for t, w in zip(ids, old["vecs"]))
        if score >= 0.68 and mind.p(best) < 0.5:
            atlas.note(con, best, "asked", 0, 0, text[:80], dt.datetime.fromisoformat(ts[:19]) if ts else None)
            n += 1
    ai.state(noticed=msgs[-1][0])
    return n


def cmd_notice(con, a):
    """Nightly: what your phone's reviews and your own questions say about the map."""
    import pile
    if pile.on():
        pile.due()                                             # fetches what the phone did
        n = pile.learn_from(con)
        pile.done()
        print(f"{n} card reviews counted for the map")
    print(f"{notice(con)} topics moved up because you asked about them")


def attention(con):
    """For the first screen: [(text, command, small)]"""
    name, pool = aim(con)
    if not pool:
        return [("Find out what you know, and learn what is missing", ":study", "any subject")]
    mind, at = atlas.mind(con), atlas.atlas()
    due = sum(mind.state(t) == "due" for t in at.topics)
    nxt, _ = mind.next(mind.wanted(pool))
    s = pool[0].split(":")[0]
    if not placed(con, s) and not mind.shown:
        return [(f"Find out what you know: {name}", ":study", "placement test")]
    small = ", ".join(x for x in (f"{due} fading" if due else "", f"new: {at.topics[nxt].title}" if nxt else "") if x)
    return [(f"Today's session: {name}", ":study", small or "all known")]
