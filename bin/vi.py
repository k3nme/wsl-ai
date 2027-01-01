"""Vim's editing keys for the message box: motions, operators, text objects, visual mode, counts, dot and undo.

No screen code here: a Vi holds a text and a cursor, press() feeds it one key. That makes it
possible to check it against the real Vim, which is how it was tested.
"""
import re

PAIRS = {"(": "()", ")": "()", "b": "()", "{": "{}", "}": "{}", "B": "{}", "[": "[]", "]": "[]", "<": "<>", ">": "<>"}


def kind(c, big=False):
    return 0 if c.isspace() else 1 if big or c.isalnum() or c == "_" else 2


class Vi:
    def __init__(self, text="", at=0):
        self.text, self.at, self.mode, self.want = text, at, "normal", None
        self.keys, self.reg, self.line, self.anchor = "", "", False, 0
        self.past, self.future, self.last, self.found, self.said, self.typed = [], [], "", None, "", None

    # ----- lines
    def lines(self):
        return self.text.split("\n")

    def row(self, at=None):
        return self.text.count("\n", 0, self.at if at is None else at)

    def head(self, at=None):
        return self.text.rfind("\n", 0, self.at if at is None else at) + 1

    def tail(self, at=None):
        i = self.text.find("\n", self.at if at is None else at)
        return len(self.text) if i < 0 else i

    def start(self, row):
        return sum(len(x) + 1 for x in self.lines()[:row])

    def first(self, at=None):
        h = self.head(at)
        return min(h + len(self.text[h:self.tail(h)]) - len(self.text[h:self.tail(h)].lstrip(" \t")), max(h, self.tail(h) - 1))

    def clamp(self):
        self.at = max(0, min(self.at, len(self.text)))
        if self.mode == "normal" and self.at == self.tail() and self.at > self.head():
            self.at -= 1

    # ----- motions: (where it lands, how it counts: ex, in, line) or None
    def cls(self, i, big):
        return kind(self.text[i], big) if i < len(self.text) else 0

    def empty(self, i):
        return self.head(i) == i == self.tail(i)

    def word(self, n, big, op=False):
        """w: past this word, then past the blanks; an empty line counts as a word."""
        i, end = self.at, len(self.text)
        for left in range(n - 1, -1, -1):
            k, last = self.cls(i, big), self.tail(i) == end
            if i >= end or self.text[i] == "\n" and last:
                return end
            over = self.text[i] == "\n"
            i += 1
            if over and op and not left:
                return i
            while k and self.cls(i, big) == k:
                i += 1
            if op and not left and i == self.tail(i) and not self.empty(i):
                return i                                       # dw at the end of a line stays on the line
            while i < end and not self.cls(i, big) and not self.empty(i):
                if op and not left and self.text[i] == "\n":
                    return i if i > self.at else i + 1
                i += 1
        return i

    def ending(self, n, big, stop=False):
        i, end = self.at, len(self.text)
        for _ in range(n):
            k = self.cls(i, big)
            i += 1
            if i > end:
                return max(end - 1, 0)
            if k and self.cls(i, big) == k:
                while self.cls(i, big) == k:
                    i += 1
            elif not stop or not k:
                while not self.cls(i, big):
                    i += 1
                    if i > end:
                        return max(end - 1, 0)
                k = self.cls(i, big)
                while self.cls(i, big) == k:
                    i += 1
            i -= 1
            stop = False
        return i

    def back(self, n, big, end=False):
        i = self.at
        for _ in range(n):
            k = self.cls(i, big)
            i -= 1
            if i < 0:
                return 0
            if end:                                            # ge
                while k and i >= 0 and self.cls(i, big) == k:
                    i -= 1
            while i >= 0 and not self.cls(i, big) and not self.empty(i):
                i -= 1
            if i < 0:
                return 0
            if end or self.empty(i):
                continue
            k = self.cls(i, big)
            while i > 0 and self.cls(i - 1, big) == k:
                i -= 1
        return i

    def para(self, n, way):
        rows, r = self.lines(), self.row()
        for left in range(n - 1, -1, -1):
            text, first = False, True
            while True:
                text = text or rows[r] != ""
                if not first and text and rows[r] == "":
                    break
                first = False
                if not 0 <= r + way < len(rows):
                    if left:
                        return None
                    break
                r += way
        if r == len(rows) - 1 and way > 0 and rows[r]:
            return self.start(r) + len(rows[r]) - 1, "in"
        return self.start(r), "ex"

    def seek(self, key, c, n, again=False):
        t, i = self.text, self.at
        way = 1 if key in "ft" else -1
        lo, hi = self.head(), self.tail()
        if again and key in "tT" and n == 1 and lo <= i + way < hi and t[i + way] == c:
            i += way
        for _ in range(n):
            i = t.find(c, i + 1, hi) if way > 0 else t.rfind(c, lo, i)
            if i < 0:
                return None
        return (i, "in" if way > 0 else "ex") if key in "fF" else (i - way, "in" if way > 0 else "ex")

    def match(self):
        t, i = self.text, self.at
        while i < self.tail() and t[i] not in "()[]{}":
            i += 1
        if i >= self.tail():
            return None
        c = t[i]
        a, b = next(p for p in ("()", "[]", "{}") if c in p)
        way, depth = (1 if c == a else -1), 0
        while 0 <= i < len(t):
            depth += (t[i] == c) - (t[i] == (b if c == a else a))
            if depth == 0:
                return i, "in"
            i += way
        return None

    def motion(self, k, n, given, op=""):
        if k in ("h", "left", "backspace"):
            return (max(self.head(), self.at - n), "ex") if self.at > self.head() or op else None
        if k in ("l", "right", " "):
            return min(self.tail(), self.at + n), "ex"
        if k in ("j", "k", "down", "up", "+", "-", "_", "enter"):
            r = self.row() + (n if k in "jdown+enter" and k != "k" else -n if k in ("k", "up", "-") else n - 1)
            if k in ("j", "down", "k", "up") and not op and r != self.row():      # 20j goes as far as it can
                far = max(0, min(r, len(self.lines()) - 1))
                r = far if far != self.row() else r
            if not 0 <= r < len(self.lines()):
                return None
            at = self.start(r)
            col = self.want if self.want is not None else self.at - self.head()
            if k in "+-_" or k == "enter":
                return self.first(at), "line"
            self.keep = col
            return min(at + col, self.tail(at) if op or self.mode != "normal" else max(at, self.tail(at) - 1)), "line"
        if k in ("w", "W"):
            if op == "c" and self.at < len(self.text) and not self.text[self.at].isspace():
                return self.ending(n, k == "W", stop=True), "in"    # cw changes to the end of the word
            return self.word(n, k == "W", op=bool(op)), "ex"
        if k in ("e", "E"):
            return self.ending(n, k == "E"), "in"
        if k in ("b", "B"):
            return (self.back(n, k == "B"), "ex") if self.at else None
        if k in ("ge", "gE"):
            return (self.back(n, k == "gE", end=True), "in") if self.at else None
        if k in ("0", "home"):
            return self.head(), "ex"
        if k == "^":
            return self.first(), "ex"
        if k in ("$", "end"):
            r = self.row() + n - 1
            if r >= len(self.lines()):
                return None
            self.keep = 10 ** 9
            e = self.tail(self.start(r))
            return max(self.start(r), e - 1), "in"
        if k in ("gg", "G"):
            r = min(n, len(self.lines())) - 1 if given else 0 if k == "gg" else len(self.lines()) - 1
            return self.first(self.start(r)), "line"
        if k in ("{", "}"):
            return self.para(n, 1 if k == "}" else -1)
        if k == "%":
            if given:                                          # 50% is halfway down
                return (self.first(self.start((n * len(self.lines()) + 99) // 100 - 1)), "line") if n <= 100 else None
            return self.match()
        if k[0] in "fFtT" and len(k) == 2:
            self.found = k
            return self.seek(k[0], k[1], n)
        if k in (";", ",") and self.found:
            key = self.found[0] if k == ";" else self.found[0].swapcase()
            return self.seek(key, self.found[1], n, again=True)
        return None

    # ----- text objects: (from, to) half open
    def thing(self, k, n=1):
        t, i, around, c = self.text, self.at, k[0] == "a", k[1]
        if not t:
            return None
        if c in "wW":
            a = b = min(i, len(t) - 1)
            if t[a] == "\n":
                return None
            same = lambda x, y: x != "\n" and y != "\n" and kind(x, c == "W") == kind(y, c == "W")   # noqa: E731
            while a > 0 and same(t[a - 1], t[a]):
                a -= 1
            while b + 1 < len(t) and same(t[b + 1], t[b]):
                b += 1
            for _ in range((n - 1) * (2 if around else 1)):    # 2aw is a word, its blank, and the next word
                if b + 1 >= self.tail(i):
                    return None
                b += 1
                while b + 1 < len(t) and same(t[b + 1], t[b]):
                    b += 1
            b += 1
            if around:
                gap = t[a].isspace()
                if gap:
                    while b < len(t) and not t[b].isspace() and (b == 0 or t[b - 1].isspace() or same(t[b], t[b - 1])):
                        b += 1
                elif b < len(t) and t[b] in " \t":
                    while b < len(t) and t[b] in " \t":
                        b += 1
                else:
                    while a > self.head() and t[a - 1] in " \t":
                        a -= 1
                    if a == self.head():
                        while t[a] in " \t":
                            a += 1
            return a, b
        if c in "\"'`":
            lo, hi = self.head(), self.tail()
            marks = [x for x in range(lo, hi) if t[x] == c and (x == lo or t[x - 1] != "\\")]
            pair = next(((a, b) for a, b in zip(marks[::2], marks[1::2]) if a <= i <= b or i < a), None)
            if not pair:
                return None
            a, b = pair
            if not around:
                return a + 1, b
            b += 1
            if b < hi and t[b] in " \t":
                while b < hi and t[b] in " \t":
                    b += 1
            else:
                while a > lo and t[a - 1] in " \t":
                    a -= 1
            return a, b
        if c in PAIRS:
            x, y = PAIRS[c]
            a, depth = i, 0
            while a >= 0 and not (t[a:a + 1] == x and depth == 0):
                depth += (t[a:a + 1] == y and a != i) - (t[a:a + 1] == x)
                a -= 1
            if a < 0:                                          # not inside one: the next one
                a = t.find(x, i)
                if a < 0:
                    return None
            b, depth = a + 1, 0
            while b < len(t) and not (t[b] == y and depth == 0):
                depth += (t[b] == x) - (t[b] == y)
                b += 1
            if b >= len(t):
                return None
            return (a, b + 1) if around else (a + 1, b)
        if c == "p":
            rows, r = self.lines(), self.row()
            blank = rows[r].strip() == ""
            a = b = r
            while a > 0 and (rows[a - 1].strip() == "") == blank:
                a -= 1
            while b + 1 < len(rows) and (rows[b + 1].strip() == "") == blank:
                b += 1
            if around:
                had = b
                while b + 1 < len(rows) and (rows[b + 1].strip() == "") != blank:
                    b += 1
                if b == had and not blank:
                    while a > 0 and rows[a - 1].strip() == "":
                        a -= 1
            return self.start(a), self.start(b) + len(rows[b]), "line"
        return None

    # ----- changing
    def save(self):
        self.past.append((self.text, self.at))
        self.future.clear()

    def cut(self, a, b, line):
        """Take text out, remembering it. Whole lines take their line end with them."""
        self.reg, self.line = self.text[a:b], line
        if line:
            if b < len(self.text):
                b += 1
            elif a > 0:
                a -= 1
        self.text = self.text[:a] + self.text[b:]
        return a

    def operate(self, op, a, b, line, at=None):
        self.said = ""
        if op == "y":
            self.reg, self.line, self.said = self.text[a:b], line, "yank"
            self.at = self.at if line and at is None else a
            if line and self.start(self.row(a)) < self.head():
                self.at = min(a + (self.at - self.head()), max(a, self.tail(a) - 1))
            return
        self.save()
        if op in ("gu", "gU", "g~"):
            part = self.text[a:b]
            self.text = self.text[:a] + {"gu": part.lower(), "gU": part.upper(), "g~": part.swapcase()}[op] + self.text[b:]
            self.at = a if not line else a
        elif op in (">", "<"):
            r0, r1 = self.row(a), self.row(max(a, b - (not line and b > a)))
            rows = self.lines()
            for r in range(r0, r1 + 1):
                body = rows[r].lstrip(" \t")
                wide = len(rows[r][:len(rows[r]) - len(body)].expandtabs(8))
                rows[r] = " " * max(0, wide + (4 if op == ">" else -4)) + body if rows[r] else ""
            self.text = "\n".join(rows)
            self.at = self.first(self.start(r0))
        elif op == "c" and line:
            self.reg, self.line = self.text[a:b], True
            pad = re.match(r"[ \t]*", self.text[a:b])[0] if self.indent else ""
            self.text = self.text[:a] + pad + self.text[b:]
            self.at = a + len(pad)
            self.insert()
        else:
            self.at = min(self.cut(a, b, line), len(self.text))
            if op == "c":
                self.insert()
            elif line:
                self.at = self.first(self.start(min(self.row(min(a, len(self.text))), len(self.lines()) - 1)))
        self.clamp()

    indent = False

    def insert(self):
        self.mode, self.typed = "insert", ""

    def put(self, n, after):
        if not self.reg and not self.line:
            return
        self.save()
        if self.line:
            body = "\n".join([self.reg] * n)
            if after:
                e = self.tail()
                self.text = self.text[:e] + "\n" + body + self.text[e:]
                self.at = self.first(e + 1)
            else:
                h = self.head()
                self.text = self.text[:h] + body + "\n" + self.text[h:]
                self.at = self.first(h)
        else:
            i = self.at + 1 if after and self.at < self.tail() else self.at
            body = self.reg * n
            self.text = self.text[:i] + body + self.text[i:]
            self.at = i if "\n" in self.reg else i + len(body) - 1

    # ----- keys
    def press(self, key):
        """One key in NORMAL or VISUAL. Returns False if it means nothing here."""
        self.said, self.keep = "", None
        if key == "escape":
            had = bool(self.keys) or self.mode != "normal"
            self.keys = ""
            if self.mode in ("visual", "lines"):
                self.mode = "normal"
                self.clamp()
            return had
        self.keys += key if len(key) == 1 else f"<{key}>"
        done = self.act(self.keys)
        if done is None:                                       # not a whole command yet
            return True
        self.keys = ""
        if done and self.mode != "insert":
            self.want = self.keep
        self.clamp()
        return done

    def act(self, keys):
        m = re.fullmatch(r"(?:\"[+*a-z])?([1-9]\d*)?(.*)", keys, re.S)
        if re.fullmatch(r"\"[+*a-z]?", keys):
            return None
        n, rest = int(m[1] or 1), m[2]
        given = bool(m[1])
        if not rest:
            return None
        if self.mode in ("visual", "lines"):
            return self.visual(rest, n, given)
        o = re.fullmatch(r"(d|c|y|>|<|gu|gU|g~)([1-9]\d*)?(.*)", rest, re.S)
        if o:
            op, count, move = o[1], o[2], o[3]
            if not move:
                return None
            n *= int(count or 1)
            given = given or bool(count)
            if move == op[-1] or op[0] == "g" and move == op:
                r = min(self.row() + n - 1, len(self.lines()) - 1)
                if self.row() + n - 1 > r and op != ">" and n > 1 and self.row() == r:
                    return False
                a = self.head()
                self.note(keys, op)
                at = self.at
                self.operate(op, a, self.tail(self.start(r)), True)
                if op == "y":
                    self.at = at
                return True
            move = self.whole(move)
            if move is None:
                return None
            if re.fullmatch(r"[ia].", move, re.S):
                t = self.thing(move, n)
                if not t:
                    return False
                self.note(keys, op)
                self.operate(op, t[0], t[1], len(t) == 3)
                if op == "y":
                    self.at = t[0]
                return True
            got = self.motion(move, n, given, op)
            if not got:
                return False
            to, how = got
            a, b = sorted((self.at, to))
            if how == "line":
                a, b = self.head(a), self.tail(b)
            elif how == "in":
                b = min(b + 1, len(self.text))
                if move in ("$", "<end>", "end") and self.head() == self.tail():
                    b = a
            elif b > a and move not in ("h", "l", " ") and b == self.head(b) and self.row(b) > self.row(a):   # Vim's rule for motions ending in column 0
                if self.text[self.head(a):a].strip() == "" and move not in ("w", "W"):
                    a, b, how = self.head(a), b - 1, "line"
                elif move not in ("w", "W"):
                    b -= 1
            if op == "d" and how != "line":
                a, b, how = self.special(a, b, how)
            if a == b and op not in "c<>" and how != "line":
                return op == "y" or False
            self.note(keys, op)
            self.operate(op, a, b, how == "line")
            return True
        if rest[0] in "fFtTrg\"" and len(rest) < 2:
            return None
        self.note(keys, "") if rest[0] in "xXsSDCJrpPiaIAoO~" and rest[:2] != "ge" else None
        k = rest
        if k in ("x", "<delete>") or k in ("X", "D", "C", "s", "S", "Y"):
            if k == "Y":
                return self.act((str(n) if given else "") + "yy")
            if k == "S":
                return self.act((str(n) if given else "") + "cc")
            a, b = self.at, self.at
            if k in ("x", "<delete>", "s"):
                b = min(self.tail(), a + n)
            elif k == "X":
                a = max(self.head(), a - n)
            elif self.row() + n > len(self.lines()):
                return False
            else:
                b = self.tail(self.start(self.row() + n - 1))
            if a == b and k not in "sC":
                return False
            how = self.special(a, b, "in") if k == "D" else (a, b, "in")
            self.operate("c" if k in "sC" else "d", how[0], how[1], how[2] == "line")
            return True
        if k[0] == "r":
            c = "\n" if k[1:] == "<enter>" else k[1:]
            if len(c) != 1 or self.at + n > self.tail():
                return False if len(c) == 1 or not c.startswith("<") or c.endswith(">") else None
            self.save()
            self.text = self.text[:self.at] + c * n + self.text[self.at + n:]
            self.at += n - 1
            return True
        if k == "~":
            if self.at >= self.tail():
                return False
            self.save()
            b = min(self.tail(), self.at + n)
            self.text, self.at = self.text[:self.at] + self.text[self.at:b].swapcase() + self.text[b:], b
            return True
        if k == "J":
            if self.row() + 1 >= len(self.lines()):
                return False
            self.save()
            for _ in range(max(1, n - 1)):
                e = self.tail()
                if e >= len(self.text):
                    break
                rest_ = self.text[e + 1:].lstrip(" \t")
                gap = "" if e == self.head() or self.text[e - 1] in " \t" or rest_[:1] in (")", "\n", "") else " "
                self.text, self.at = self.text[:e] + gap + rest_, e if gap or not rest_[:1].strip() or e == self.head() else e
                if not gap and rest_[:1] in ("\n", "") and e > self.head():
                    self.at = e - 1
            return True
        if k in ("p", "P"):
            self.put(n, k == "p")
            return True
        if k == "u":
            if not self.past:
                return False
            self.future.append((self.text, self.at))
            self.text, self.at = self.past.pop()
            return True
        if k == "<ctrl+r>":
            if not self.future:
                return False
            self.past.append((self.text, self.at))
            self.text, self.at = self.future.pop()
            return True
        if k in ("i", "a", "I", "A", "o", "O", "<insert>"):
            self.save()
            if k == "a" and self.at < self.tail():
                self.at += 1
            elif k == "I":
                h = self.head()
                self.at = h + len(self.text[h:self.tail()]) - len(self.text[h:self.tail()].lstrip(" \t"))
            elif k == "A":
                self.at = self.tail()
            elif k in "oO":
                i = self.tail() if k == "o" else self.head()
                self.text = self.text[:i] + "\n" + self.text[i:]
                self.at = i + 1 if k == "o" else i
            self.insert()
            return True
        if k in ("v", "V"):
            self.mode, self.anchor = "visual" if k == "v" else "lines", self.at
            return True
        if k == ".":
            if not self.last:
                return False
            keys, typed = self.last
            self.replay(keys, typed)
            return True
        move = self.whole(k)
        if move is None:
            return None
        got = self.motion(move, n, given)
        if not got:
            return False
        self.at = got[0]
        return True

    def whole(self, k):
        """A finished motion, None while keys are missing."""
        if k in ("g", "i", "a", "f", "F", "t", "T") or k.startswith("<") and not k.endswith(">"):
            return None
        return k[1:-1] if k.startswith("<") and k.endswith(">") and len(k) > 2 else k

    def visual(self, k, n, given):
        if k in ("v", "V"):
            new = "visual" if k == "v" else "lines"
            self.mode = "normal" if self.mode == new else new
            return True
        if k == "o":
            self.anchor, self.at = self.at, self.anchor
            return True
        if k in ("d", "x", "c", "s", "y", ">", "<", "u", "U", "~", "J", "D", "p") or k == "<delete>":
            a, b = self.span()
            line = self.mode == "lines" or k == "D"
            if line:
                a, b = self.head(a), self.tail(max(a, b - 1) if b > a else a)
            self.mode = "normal"
            op = {"x": "d", "D": "d", "s": "c", "u": "gu", "U": "gU", "~": "g~", "<delete>": "d"}.get(k, k)
            if op == "J":
                self.at = a
                return self.act(f"{self.row(max(a, b - 1)) - self.row(a) + 1}J")
            if op == "p":
                new, whole = self.reg, self.line
                self.save()
                self.at = self.cut(a, b, line)
                self.text = self.text[:self.at] + (new + "\n" if whole and line else new) + self.text[self.at:]
                return True
            self.at = a
            self.operate(op, a, b, line, at=a)
            return True
        if k[0] in "ia" and len(k) == 1 or k in ("g", "f", "F", "t", "T"):
            return None
        if re.fullmatch(r"[ia].", k):
            if t := self.thing(k, n):
                self.anchor, self.at = t[0], max(t[0], t[1] - 1)
                return True
            return False
        move = self.whole(k)
        got = move and self.motion(move, n, given)
        if move is None:
            return None
        if not got:
            return False
        self.at = min(got[0], max(0, len(self.text) - 1))
        return True

    def span(self):
        a, b = sorted((self.anchor, self.at))
        return a, min(b + 1, len(self.text))

    def special(self, a, b, how):
        """:help d-special  Deleting from the first word to the end of a later line takes whole lines."""
        if self.row(b) > self.row(a) and not self.text[self.head(a):a].strip() and not self.text[b:self.tail(b)].strip():
            return self.head(a), self.tail(b), "line"
        return a, b, how

    def note(self, keys, op):
        if op != "y" and self.mode == "normal":
            self.last = (keys, None)

    def type(self, text):
        """Text typed in INSERT, for undo and dot."""
        self.text = self.text[:self.at] + text + self.text[self.at:]
        self.at += len(text)
        self.typed = (self.typed or "") + text

    def leave(self):
        """Esc in INSERT."""
        if self.last and self.typed is not None:
            m = re.match(r"([1-9]\d*)?([iaIA]$)", self.last[0])
            if m and m[1] and self.typed:                      # 3ix gives xxx
                self.type(self.typed * (int(m[1]) - 1))
                self.typed = self.typed[:len(self.typed) // int(m[1])]
            self.last = (self.last[0], self.typed)
        self.mode = "normal"
        if self.at > self.head():
            self.at -= 1
        self.want = None
        self.clamp()

    def replay(self, keys, typed):
        self.keys = ""
        self.act(keys)
        if self.mode == "insert":
            self.type(typed or "")
            self.leave()
        self.last = (keys, typed)
