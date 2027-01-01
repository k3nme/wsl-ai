"""What you know, topic by topic, in every subject.

A map is a text file: topics, what each one rests on, and a question whose answer a
program can check. Your answers are kept as evidence. Everything else here is worked
out from the two, fresh every time, so you can change a map or a rule and lose nothing.

  right answer   you know this, so you very likely know what it rests on
  wrong answer   you don't know this, so probably not what is built on it either
  time passing   what you knew fades; using it in something harder refreshes it too
"""
import ast
import datetime as dt
import math
import random
import re
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from pathlib import Path

import ai

SHIPPED, MINE = Path(__file__).resolve().parent / "maps", ai.HOME / "maps"
TABLE = """CREATE TABLE IF NOT EXISTS evidence(id INTEGER PRIMARY KEY, ts TEXT, topic TEXT, kind TEXT, score REAL, weight REAL, note TEXT);
CREATE INDEX IF NOT EXISTS evidence_topic ON evidence(topic);
CREATE TABLE IF NOT EXISTS questions(id INTEGER PRIMARY KEY, topic TEXT, ask TEXT, answers TEXT, why TEXT, made TEXT, used TEXT);"""
KEEP = 0.9                    # a topic is due when the chance that you still have it falls to this


# ---------- maps ----------
@dataclass
class Topic:
    id: str
    title: str
    section: str
    needs: dict                                       # id -> how much of it you practise here: 1, 0.5 or 0
    ask: str = ""
    answers: list = field(default_factory=list)
    why: str = ""
    test: str = ""                                    # used by the author's own checks only

    @property
    def subject(self): return self.id.split(":")[0]  # noqa: E704


@dataclass
class Map:
    slug: str
    name: str
    about: str = ""
    kit: str = ""
    topics: dict = field(default_factory=dict)
    path: Path | None = None

    @cached_property
    def sections(self):
        out = {}
        for t in self.topics.values():
            out.setdefault(t.section, []).append(t)
        return out


def parse(text, slug):
    """'id | title | needs' starts a topic; ? question, = answer || another, ! why."""
    m, section, t, last = Map(slug, slug.replace("-", " ").capitalize()), "", None, ""
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("## "):
            section, last = line[3:].strip(), ""
        elif line.startswith("# "):
            m.name = line[2:].strip()
        elif line[:2] in ("? ", "= ", "! ", "% ") and t:
            last, body = line[0], line[2:]
            if last == "?":
                t.ask = body
            elif last == "=":
                t.answers = [x.strip() for x in body.split(" || ")]
            elif last == "!":
                t.why = body.strip()
            else:
                t.test = body.strip()
        elif line.startswith("  ") and t and last == "?":
            t.ask += "\n" + line[2:]
        elif line.count("|") >= 1 and not line.startswith(" ") and section:
            tid, title, *rest = [x.strip() for x in line.split("|")]
            needs = {}
            for word in rest[0].split() if rest else []:
                mark, name = (word[0], word[1:]) if word[0] in "*-" else ("", word)
                needs[name if ":" in name else f"{slug}:{name}"] = {"*": 1.0, "-": 0.0}.get(mark, 0.5)
            t = Topic(f"{slug}:{tid}", title, section, needs)
            if t.id in m.topics:
                raise ValueError(f"{t.id} is there twice")
            m.topics[t.id], last = t, ""
        elif (k := re.match(r"(about|kit): (.+)", line)):
            setattr(m, k[1], k[2].strip())
    return m


class Atlas:
    """Every map together, with the links between subjects."""

    def __init__(self, folders=None):
        self.maps, self.trouble = {}, []
        for d in folders or (SHIPPED, MINE):              # a map of yours takes the place of one that came with the setup
            for f in sorted(d.glob("*.map")) if d.exists() else []:
                try:
                    self.maps[f.stem] = m = parse(f.read_text(), f.stem)
                    m.path = f
                except (ValueError, OSError) as e:
                    self.trouble.append(f"{f}: {e}")
        self.topics = {k: t for m in self.maps.values() for k, t in m.topics.items()}
        for t in self.topics.values():
            for n in [n for n in t.needs if n not in self.topics]:
                if n.split(":")[0] in self.maps:          # a whole subject may simply be missing; a wrong name is a mistake
                    self.trouble.append(f"{t.id} needs {n}, which does not exist")
                del t.needs[n]
        self.order = self._order()
        self.used_by = {k: {} for k in self.topics}
        for t in self.topics.values():
            for n, w in t.needs.items():
                self.used_by[n][t.id] = w
        self.titles = {f"{self.maps[t.subject].name}: {t.title}".lower(): k for k, t in self.topics.items()}
        self._below, self._above, self._credit = {}, {}, {}

    def _order(self):
        """Every topic after what it needs. A circle is cut at the link that closes it."""
        out, state = [], {}

        def visit(k):
            state[k] = 1
            for n in list(self.topics[k].needs):
                if state.get(n) == 1:
                    self.trouble.append(f"{k} and {n} need each other")
                    del self.topics[k].needs[n]
                elif n not in state:
                    visit(n)
            state[k] = 2
            out.append(k)
        import sys
        sys.setrecursionlimit(max(sys.getrecursionlimit(), 5000))
        for k in self.topics:
            if k not in state:
                visit(k)
        return {k: i for i, k in enumerate(out)}

    def _reach(self, k, step, fade):
        """{topic: strength} over the best path; `fade` turns a link into a factor."""
        best, todo = {}, [(k, 1.0)]
        while todo:
            x, s = todo.pop()
            for n, w in step(x).items():
                v = s * fade(w)
                if v > best.get(n, 0.02):
                    best[n] = v
                    todo.append((n, v))
        return best

    def below(self, k):
        """What `k` rests on, nearest strongest."""
        if k not in self._below:
            self._below[k] = self._reach(k, lambda x: self.topics[x].needs, lambda w: 0.9)
        return self._below[k]

    def above(self, k):
        """What is built on `k`."""
        if k not in self._above:
            self._above[k] = self._reach(k, lambda x: self.used_by[x], lambda w: 0.9)
        return self._above[k]

    def credit(self, k):
        """How much practising `k` also practises what it rests on."""
        if k not in self._credit:
            self._credit[k] = {n: v for n, v in self._reach(k, lambda x: self.topics[x].needs, lambda w: w).items() if v >= 0.12}
        return self._credit[k]

    def find(self, words):
        """A subject by its name, its file name or the start of either."""
        w = " ".join(words) if isinstance(words, (list, tuple)) else words
        w = re.sub(r"[^a-z0-9+#]+", "-", w.lower()).strip("-")
        w = {"math": "maths", "mathematics": "maths", "algorithms": "dsa", "data-structures": "dsa", "sql": "databases",
             "operating-systems": "systems", "networking": "systems", "networks": "systems", "javascript": "web", "html": "web",
             "assembly": "machine", "computer-architecture": "machine", "hld": "design", "lld": "design",
             "system-design": "design"}.get(w, w)
        if w in self.maps:
            return self.maps[w]
        return next((m for m in self.maps.values() if w and re.sub(r"[^a-z0-9+#]+", "-", m.name.lower()) == w), None)

    def topic(self, words, subject=None):
        """A topic by id, or by a few of its words."""
        w = " ".join(words).lower() if isinstance(words, (list, tuple)) else words.lower()
        if w in self.topics:
            return self.topics[w]
        pool = [t for t in self.topics.values() if not subject or t.subject == subject]
        for test in (lambda t: t.id.split(":")[1] == w, lambda t: t.title.lower() == w, lambda t: w in t.title.lower(),
                     lambda t: all(x in f"{t.id} {t.title}".lower() for x in w.split())):
            if (hit := [t for t in pool if test(t)]):
                return hit[0]
        return None


_atlas = None


def atlas(fresh=False):
    global _atlas
    if _atlas is None or fresh:
        _atlas = Atlas()
    return _atlas


# ---------- is this answer right? No model involved ----------
def tidy(s):
    s = s.lower().replace("−", "-").replace("×", "*").replace("·", "*").replace("√", "sqrt").replace("π", "pi").replace("²", "^2").replace("³", "^3")
    s = re.sub(r"[`'\"“”‘’]", "", s)
    s = re.sub(r"[,;]\s*|\s+", " ", s).strip().rstrip(".!?")
    return re.sub(r"^(the|a|an) ", "", s)


SAFE = {"sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan, "ln": math.log, "log": math.log10, "exp": math.exp,
        "abs": abs, "pi": math.pi, "e": math.e}


@lru_cache(4000)
def compile_formula(s):
    """'3x^2 + sin(2x)' as something Python can work out; None if it is not a plain formula."""
    s = tidy(s).replace("^", "**").replace("%", "/100")
    names = sorted(SAFE, key=len, reverse=True)
    s = re.sub(r"\b(\d+(?:\.\d+)?)e([-+]?\d+)\b", r"(\1*10**\2)", s)
    s = re.sub(r"(\d)\s*(?=[a-z(])", r"\1*", s)
    s = re.sub(r"\b(pi|[a-z])\s+(?=[a-z])", r"\1*", s)
    s = re.sub(rf"(\d|\)|\b[a-z])\s*(?=(?:{'|'.join(names)})\b|\()", lambda m: m[1] + "*" if not re.search(r"[a-z]{2}$", m[1]) else m[1], s)
    s = re.sub(r"\)\s*(?=[a-z0-9(])", ")*", s)
    try:
        tree = ast.parse(s, mode="eval")
    except (SyntaxError, ValueError, MemoryError, RecursionError):
        return None
    ok = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load, ast.Call, ast.Add, ast.Sub, ast.Mult, ast.Div,
          ast.Pow, ast.USub, ast.UAdd)
    names = set()
    for n in ast.walk(tree):
        if not isinstance(n, ok) or isinstance(n, ast.Constant) and not isinstance(n.value, (int, float)):
            return None
        if isinstance(n, ast.Call) and not (isinstance(n.func, ast.Name) and callable(SAFE.get(n.func.id))):
            return None
        if isinstance(n, ast.Name):
            if n.id not in SAFE and len(n.id) > 1:
                return None
            names.add(n.id)
    return compile(tree, "formula", "eval"), frozenset(names - SAFE.keys())


def value(s, at=None):
    f = compile_formula(s)
    if not f or f[1] - set(at or {}):
        return None
    if re.search(r"\*\*\s*\(?\s*\d{4,}|\*\*[^+\-]*\*\*[^+\-]*\*\*", tidy(s).replace("^", "**")):
        return None                                        # not going to work out 9^9^9^9
    try:
        v = eval(f[0], {"__builtins__": {}}, {**SAFE, **(at or {})})
        return float(v) if isinstance(v, (int, float)) else None
    except (ArithmeticError, ValueError, TypeError):
        return None


def close(a, b, loose=0.011):
    return a is not None and b is not None and abs(a - b) <= max(1e-9, loose * abs(b))


def right(given, answers):
    """True when `given` is one of `answers`: the same words, the same number, or the same formula."""
    g = tidy(given)
    if not g:
        return False
    for a in answers:
        w = tidy(a)
        if g == w or g.replace(" ", "") == w.replace(" ", ""):
            return True
        if w.endswith("%") and g == w[:-1].strip():        # asked for a percentage, typed the number
            return True
        exact = value(w)
        if exact is not None:                              # a number: 0.5, 1/2 and 50% are the same
            whole = exact == int(exact) and abs(exact) < 1e15
            mine = value(g)
            if mine is None and (m := re.fullmatch(r"(?:[a-z]\s*=\s*)?([-+]?[\d.,/^*() e+-]*\d)\s*([a-zµ°/^*0-9 -]{1,14})", g)):
                mine = value(m[1])                         # a unit behind it: '20 m/s'
            if mine is not None and close(mine, exact, 0 if whole and abs(exact) < 1000 else 0.011):
                return True
            continue
        f = compile_formula(w)
        if f and f[1]:                                     # a formula: compare at a few points
            h = compile_formula(re.sub(r"^[a-z](\([a-z]\))?\s*=\s*", "", g))
            if h and h[1] <= f[1]:
                rnd, same = random.Random(7), 0
                for _ in range(12):
                    at = {n: rnd.uniform(0.3, 3) for n in f[1]}
                    x, y = value(w, at), value(re.sub(r"^[a-z](\([a-z]\))?\s*=\s*", "", g), at)
                    if x is None or y is None:
                        continue
                    if not close(y, x, 1e-6):
                        same = -99
                    same += 1
                if same >= 6:
                    return True
    return False


# ---------- what you know ----------
def fade(days, stable):
    """The chance that you still have it after `days`, if it lasts `stable` days. Memory falls fast, then slowly."""
    return (1 + 19 / 81 * max(0.0, days) / stable) ** -0.5


def wait(stable, keep):
    """The other way round: after how many days the chance has fallen to `keep`."""
    return stable * 81 / 19 * (keep ** -2 - 1)


def sure(odds):
    return 1 / (1 + math.exp(-max(-30, min(30, odds))))


# How long something lasts the first time it is shown, in days. What you knew before a test has lasted already.
FIRST = {"place": 90, "said": 30, "lesson": 4, "quiz": 4, "exercise": 4, "review": 8, "card": 3}


class Mind:
    """Your answers laid over the map. Built from the evidence each time; nothing here is stored."""

    def __init__(self, rows, at, now=None):
        self.a, self.now = at, now or dt.datetime.now()
        self.start = dict.fromkeys(at.topics, -1.1)       # before any answer: probably not
        self.own, self.weight = {}, {}                     # what your answers say about the very topic they were about
        self.stable, self.when = {}, {}
        self.shown, self.tries, self.asked = {}, {}, {}
        self.hits = {}                                     # subject -> [expected, happened], to see how fast you forget
        for ts, topic, kind, score, weight, _ in rows:
            if topic in at.topics or topic in at.maps:
                self.take(topic, kind, score, weight, dt.datetime.fromisoformat(ts))
        self.odds = self.settle()

    def pace(self, subject):
        """How your memory compares with the rule: 1 as expected, more when you keep things longer."""
        seen = self.hits.get(subject, [])[-40:]
        if len(seen) < 8:
            return 1.0
        return max(0.6, min(1.6, 1 + 3 * sum(h - e for e, h in seen) / len(seen)))

    def take(self, topic, kind, score, weight, when):
        """One answer. Here only the topic itself and the memory of it; settle() works out the neighbours."""
        if kind == "level":                                # 'I am new to it', 'I use it': where to begin, never proof
            for t in self.a.maps[topic].topics if topic in self.a.maps else ():
                depth = len(self.a.below(t)) / max(1, len(self.a.maps[topic].topics))
                self.start[t] = {1: -1.5, 2: 0.3 - 2 * depth, 3: 1.4 - 2 * depth}[int(score)]
            return
        if topic not in self.a.topics:
            return
        if kind == "asked":                                # a question of yours in a chat: worth teaching sooner
            self.asked[topic] = when
            return
        if kind == "said":                                 # your word, or taking it back: earlier answers no longer matter
            self.own[topic], self.weight[topic] = (3.4 if score >= 0.5 else -2.5), 0.7
            if score >= 0.5:
                self.keep(topic, FIRST["said"], when)
            else:
                self.stable.pop(topic, None)
            return
        good, known = score >= 0.6, topic in self.stable
        if known and kind in ("review", "quiz", "card"):
            self.hits.setdefault(topic.split(":")[0], []).append((self.has(topic, when), float(good)))
        self.tries[topic] = 0 if good else self.tries.get(topic, 0) + 1
        self.shown.setdefault(topic, []).append((when, good, kind))
        self.weight[topic] = max(weight, self.weight.get(topic, 0) * 0.8)
        self.own[topic] = max(-5, min(6, self.own.get(topic, 0) + (2.9 * weight * score if good else -2.5 * weight)))
        if good:
            self.refresh(topic, weight, 1, when, kind, known)
            for n, v in self.a.credit(topic).items():
                self.refresh(n, weight * v, v, when, kind, n in self.stable)
            return
        for n in self.a.above(topic):                      # shaky ground makes what stands on it due sooner
            if n in self.stable:
                self.stable[n] = max(2, self.stable[n] * (1 - 0.4 * weight * self.a.topics[n].needs.get(topic, 0)))
        if known:
            self.stable[topic] = max(2, self.stable[topic] * (1 - 0.65 * weight))
            self.when[topic] = when - dt.timedelta(days=wait(self.stable[topic], KEEP) * 0.7)

    def settle(self):
        """Let the answers speak about each other's topics, until they agree.

        A wrong answer counts against what is built on it only as far as we still believe it after hearing the others:
        someone who gets three hard things right and slips on their basis has slipped."""
        base = {t: self.start[t] + self.own.get(t, 0) for t in self.a.topics}
        odds, links = dict(base), []
        for s in self.own:
            w, t = self.weight[s], self.a.topics[s]
            linked = self.a.below(s).keys() | self.a.above(s).keys()
            beside = [n.id for n in self.a.maps[t.subject].sections[t.section] if n.id != s and n.id not in linked and n.id not in self.own]
            links.append((s, [(n, v * w) for n, v in self.a.below(s).items()], [(n, v * w) for n, v in self.a.above(s).items()], beside, w))
        for _ in range(6 if links else 0):
            hear, near = dict.fromkeys(base, 0.0), dict.fromkeys(base, 0.0)
            for s, below, above, beside, w in links:
                p = sure(odds[s])
                for n, v in below:
                    hear[n] += v * (2.4 * p - 0.25 * (1 - p))
                for n, v in above:
                    hear[n] -= v * 2.2 * (1 - p)
                for n in beside:
                    near[n] += w * (0.22 * p - 0.18 * (1 - p))
            for t in odds:
                new = base[t] + max(-3.5, min(3.0, hear[t])) + max(-1.2, min(1.2, near[t]))
                odds[t] = (odds[t] + new) / 2
        return odds

    def keep(self, t, days, when):
        self.stable[t] = max(days, self.stable.get(t, 0))
        self.when[t] = when

    def refresh(self, t, credit, share, when, kind, known):
        if not known:
            days = FIRST.get(kind, 4)
            self.stable[t], self.when[t] = (days if share == 1 else days * 0.7), when
            return
        r = self.has(t, when)                              # nearly forgotten and still there counts most; an hour later, hardly
        self.stable[t] = min(400, self.stable[t] * (1 + 1.7 * self.pace(t.split(":")[0]) * credit * min(1.6, (1 - r) / (1 - KEEP))))
        after = r + share * (1 - r)
        self.when[t] = when - dt.timedelta(days=wait(self.stable[t], after))

    def has(self, t, when=None):
        """The chance that you still have it now, once you had it."""
        if t not in self.stable:
            return 1.0
        return fade(((when or self.now) - self.when[t]).total_seconds() / 86400, self.stable[t])

    def p(self, t):
        return sure(self.odds[t])

    def state(self, t, pool=None):
        """solid, due, ready (you can start it) or later (something is missing first). With a pool, only what is in it can be missing."""
        if self.p(t) >= 0.5:
            return "due" if self.has(t) < KEEP else "solid"
        return "ready" if all(self.p(n) >= 0.5 or pool is not None and n not in pool for n in self.a.topics[t].needs) else "later"

    def due_in(self, t):
        return wait(self.stable[t], KEEP) - (self.now - self.when[t]).total_seconds() / 86400 if t in self.stable else 60.0

    def missing(self, t):
        """What to learn before `t`, in order."""
        return sorted((n for n in self.a.below(t) if self.p(n) < 0.5), key=self.a.order.get)

    def wanted(self, targets):
        """The targets and what they rest on. From other subjects only the nearest floor, taken as known until an
        answer says otherwise: nobody preparing for Java interviews should start at 'what is a number'."""
        out, home, todo = set(targets), {t.split(":")[0] for t in targets}, list(targets)
        while todo:
            t = todo.pop()
            for n in self.a.topics[t].needs if t.split(":")[0] in home or self.tries.get(t) else ():
                if n not in out:
                    out.add(n)
                    todo.append(n)
        return out

    # ----- what to do next -----
    def reviews(self, pool, n=3):
        """[(topic, the other due topics it refreshes too)], as few as cover what is due."""
        due = {t for t in pool if self.state(t) == "due" and t in self.stable}
        out = []
        while due and len(out) < n:
            def worth(t):
                return sum(self.a.credit(t).get(d, 0) for d in due) + (1.2 + (KEEP - self.has(t)) * 2)
            best = max(sorted(due), key=worth)
            also = [d for d in due if self.a.credit(best).get(d, 0) >= 0.45]
            out.append((best, also))
            due -= {best, *also}
        return out

    def next(self, pool, last=""):
        """(topic, reason) of the most useful thing you can start now, or (None, '')"""
        pool = set(pool)
        ready = [t for t in pool if self.state(t, pool) == "ready"]
        if not ready:
            return None, ""
        rank = {t: i for i, t in enumerate(sorted(ready, key=self.a.order.get))}
        section = lambda t: (t.split(":")[0], self.a.topics[t].section)  # noqa: E731
        soon = {t for t in pool if self.p(t) >= 0.5 and self.due_in(t) < 5}

        def opens(t):
            return [x for x in self.a.above(t) if x in pool and self.p(x) < 0.5]

        def worth(t):
            recent = t in self.asked and (self.now - self.asked[t]).days < 21
            return (len(opens(t)) / max(1, len(pool)) * 2 + 0.25 * sum(self.a.credit(t).get(s, 0) for s in soon)
                    + 0.8 * recent + 0.5 * self.p(t) - 0.05 * rank[t] - (0.15 if last and section(t) == section(last) else 0))
        best = max(ready, key=worth)
        n, also = len(opens(best)), [s for s in soon if self.a.credit(best).get(s, 0) >= 0.45]
        why = []
        if best in self.asked and (self.now - self.asked[best]).days < 21:
            why.append(f"you asked about it on {self.asked[best]:%-d %b}")
        if n:
            why.append(f"it opens the way to {n} more")
        if also:
            why.append(f"it also refreshes {len(also)} you already know")
        return best, " and ".join(why) or "it is next on the map"

    # ----- the placement test -----
    def ask_next(self, pool, done=()):
        """The topic whose answer would settle the most, whichever way it goes. None when enough is settled."""
        open_ = {t: 4 * self.p(t) * (1 - self.p(t)) for t in pool}
        if len(done) >= min(8, len(pool) // 3) and sum(open_.values()) / max(1, len(pool)) < 0.16:
            return None

        def gain(t):
            p = self.p(t)
            return (open_[t] + p * sum(v * open_.get(n, 0) for n, v in self.a.below(t).items())
                    + (1 - p) * sum(v * open_.get(n, 0) for n, v in self.a.above(t).items()))
        pick = [t for t in pool if t not in done and t not in self.shown]
        return max(sorted(pick, key=self.a.order.get), key=gain, default=None)

    def summary(self, pool):
        got = {"solid": 0, "due": 0, "ready": 0, "later": 0}
        for t in pool:
            got[self.state(t)] += 1
        return got


# ---------- evidence ----------
def rows(con):
    con.executescript(TABLE)
    return con.execute("SELECT ts,topic,kind,score,weight,note FROM evidence ORDER BY ts,id").fetchall()


def mind(con, now=None):
    return Mind(rows(con), atlas(), now)


def note(con, topic, kind, score, weight=1.0, text="", when=None):
    con.executescript(TABLE)
    con.execute("INSERT INTO evidence(ts,topic,kind,score,weight,note) VALUES(?,?,?,?,?,?)",
                ((when or dt.datetime.now()).isoformat(timespec="seconds"), topic, kind, score, weight, text))
    con.commit()


def heard(con, kind, topic, data):
    """Called for every graded answer anywhere in the setup: does it say something about a topic on a map?"""
    t = atlas().titles.get(topic.split(" + ")[0].lower())
    if not t or kind not in ("quiz", "exercise") or data.get("grade") is None:
        return
    try:
        from rules import proof
        w = float(proof(kind, data["grade"], data.get("hints", 0) or 0, data.get("by", "model")))
    except Exception:                                      # a mistake in a rule of yours must not lose an answer
        w = 0.6
    note(con, t, kind, data["grade"] / 3, max(0.0, min(1.0, w)), data.get("gap", "") or "")
