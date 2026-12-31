"""The full screen: type  ai

It works like Vim on purpose. INSERT is for writing, NORMAL for moving and acting, : for commands.
On the right of each answer is the margin: what it was built from. Colour always means origin:
green your notes, mauve you, blue the library, peach the internet.
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Markdown, OptionList, Static, TextArea
from textual.widgets.option_list import Option

import ai
import brain
import engine
import learn
import online

ORIGIN = {"note": "$success", "correction": "$secondary", "library": "$primary", "web": "$warning"}
HELP = """\
# Keys

Press `Esc` for NORMAL, `i` to write again.

| NORMAL | |
|---|---|
| `j` `k`, `Ctrl-d` `Ctrl-u`, `gg` `G` | scroll |
| `[` `]` | previous or next question |
| `+` `-` | that answer was good, or was not |
| `e` | rewrite the answer in Vim the way you wanted it |
| `o` | open the whole chat in Vim |
| `y` `c` `r` | copy the answer, copy its code, run its code |
| `w` `t` `T` | web, think longer, teach me: on or off |
| `/` `n` | find a chat, new chat |
| `:` `?` `q` | command, this help, quit |

While writing: `Enter` sends, `Ctrl-j` starts a new line, `Ctrl-g` writes the message in Vim, `Ctrl-c` stops an answer.

# Commands

| | |
|---|---|
| `:learn c` | a course in anything; `:learn` continues the last one |
| `:quiz` `:revise c` `:bridge` `:progress` `:lab 1` | practice, weak parts, two fields at once, how far, inside the model |
| `:vim` | Vim drills |
| `:web words` | search with exactly these words; then ask your question |
| `:news topic` `:follow topic` | what is new |
| `:file path` | attach a file or image to the next message |
| `:add path` `:import export.zip` | put files, or your Claude and ChatGPT history, into its knowledge |
| `:fix the correct fact` | correct the last answer for good |
| `:memory` `:approve` `:tune` `:stats` | what it knows about you, and how it adapts |
| `:code` `:review` `:git` `:files` `:edit path` `:sh` | coding agent, review my changes, lazygit, yazi, Vim, a shell |
| `:rename title` `:delete` `:theme name` `:q` | |
"""

# What a study session is asking for, and the choices that answer it: (label, text to send).
DONE = [("Edit in Vim", "\0edit"), ("Check it", "c"), ("Hint", "?"), ("Solution", "/solution"), ("Skip", "/skip")]
REPLIES = [
    (r"c check it.*\n\s*> $", DONE, "Ask about this exercise", lambda t: "q " + t.replace("\n", " ")),
    (r"type or paste your answer.*\n\s*> $", DONE[2:], "Your answer", lambda t: re.sub(r"\n\s*\n", "\n", t) + ("\n" if len(t) < 400 or "\n" in t else "")),
    (r"finish with an empty line\)\n[\s\S]*  > $", [("Hint", "?"), ("Skip", "/skip")], "Your answer", lambda t: re.sub(r"\n\s*\n", "\n", t) + "\n"),
    (r"Enter to accept, 0-3 to overrule, x[^\n]*: $", [("Accept", ""), ("It is 3", "3"), ("It is 2", "2"), ("It is 1", "1"), ("It is 0", "0"), ("Bad question", "x")], "Enter accepts", None),
    (r"Enter to (go on|try again), or 0-3[^\n]*: $", [("Continue", ""), ("Overrule, it is right", "2")], "Enter continues", None),
    (r"Enter when it makes sense[^\n]*: $", [("It makes sense", ""), ("Explain it another way", "again")], "Ask about this lesson, or press Enter", None),
    (r"1 new to it[^\n]*> $", [("New to it", "1"), ("Know some", "2"), ("Use it already", "3")], "", None),
    (r"Enter when ready: $", [("Ready", "")], "Enter when ready", None),
]
CUT = [r" *\(/quit at any prompt; your place is kept\)", r"(?m)^ *(c check it|type or paste your answer) .*\n? *(> )?", r"(?m)^Your file: .*$",
       r"(?m)^ *\(\? hint, /skip.*\n?", r"Enter to accept, 0-3 to overrule, x if the question is bad: ", r"Enter to (go on|try again), or 0-3 to overrule me: ",
       r"Enter when it makes sense, or ask a question.*?: ", r"(?m)^( *> *)+"]
TITLES = r"(APPLY IT|CHECK|WARM-UP|WHAT THIS STAGE LEFT OUT|STAGE FINISHED|COURSE FINISHED|REVISION SHEET|LAB \d+\.)(.*)"


def segments(raw):
    """A session's output as [(kind, text)]: md, me, head, sub, out, plain."""
    raw = raw[raw.rfind("\n" * 20) + 1:].lstrip("\n")          # revision hides its sheet with blank lines
    found = []
    for part in re.split(r"(\x02[^\x03]*\x03?|\x04[^\x05]*\x05)", raw):
        if part.startswith("\x02"):
            found.append(("md", part.strip("\x02\x03")))
        elif part.startswith("\x04"):
            t = part.strip("\x04\x05")
            if t and not re.fullmatch(r"[ce?x0-3]|again|/\w+", t):
                found.append(("me", t.removeprefix("q ")))
        else:
            for c in CUT:
                part = re.sub(c, "", part)
            for line in part.split("\n"):
                kind, text = "plain", re.sub(r"^ {2,4}(?=\S)", "", line)
                if m := re.match(r" *\| ?(.*)", line):
                    kind, text = "out", m[1]
                elif m := re.match(r"=== (.+)", line):
                    kind, text = "head", re.sub(r"^\d+ of \d+: ", "", re.split(r" {3}lesson ", m[1])[-1])
                elif m := re.match(TITLES, line):
                    kind, text = "sub", m[1].capitalize() + m[2]
                elif m := re.match(r"\[([\w/]+)\] (.+)", line):
                    kind, text = "sub", "Question " + m[1].replace("/", " of ") if m[1][0].isdigit() else "Question"
                if kind in ("plain", "out") and found and found[-1][0] == kind:
                    found[-1] = (kind, found[-1][1] + "\n" + text)
                else:
                    found.append((kind, text))
    clean = [(k, re.sub(r"\n\s*\n\s*\n", "\n\n", t).strip("\n") if k != "md" else t) for k, t in found]
    return [(k, t) for k, t in clean if t.strip()]


MATH = {"times": "×", "cdot": "·", "leq": "≤", "geq": "≥", "le": "≤", "ge": "≥", "neq": "≠", "approx": "≈", "infty": "∞", "sum": "∑", "prod": "∏", "int": "∫",
        "partial": "∂", "nabla": "∇", "in": "∈", "to": "→", "rightarrow": "→", "Rightarrow": "⇒", "pm": "±", "forall": "∀", "exists": "∃", "alpha": "α", "beta": "β",
        "gamma": "γ", "delta": "δ", "Delta": "Δ", "epsilon": "ε", "theta": "θ", "lambda": "λ", "mu": "μ", "pi": "π", "rho": "ρ", "sigma": "σ", "Sigma": "Σ", "tau": "τ",
        "phi": "φ", "psi": "ψ", "omega": "ω", "Omega": "Ω", "ldots": "…", "dots": "…", "quad": "  ", "log": "log", "ln": "ln", "sin": "sin", "cos": "cos", "lim": "lim"}
UP, DOWN = str.maketrans("0123456789+-=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ"), str.maketrans("0123456789+-=()aeijnx", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑᵢⱼₙₓ")


def plain_math(text):
    """The model is asked for Unicode maths; this catches the LaTeX it writes out of habit."""
    def one(m):
        t = next(g for g in m.groups() if g is not None)
        t = re.sub(r"\\(?:text|mathrm|mathbf|operatorname)\{([^{}]*)\}", r"\1", t)
        for _ in range(3):
            t = re.sub(r"\\d?frac\{([^{}]*)\}\{([^{}]*)\}", lambda f: "/".join(x if re.fullmatch(r"[\w.]+", x) else f"({x})" for x in f.groups()), t)
        t = re.sub(r"\\sqrt\{([^{}]*)\}", lambda f: "√" + (f[1] if len(f[1]) == 1 else f"({f[1]})"), t)
        t = re.sub(r"\\([A-Za-z]+)", lambda f: MATH.get(f[1], f[1]), t)
        for mark, small in (("^", UP), ("_", DOWN)):
            def shrink(f, small=small, mark=mark):
                x = f[1] or f[2]
                return x.translate(small) if all(ord(c) in small for c in x) else mark + (f"({x})" if len(x) > 1 else x)
            t = re.sub(re.escape(mark) + r"(?:\{([^{}]*)\}|(\w))", shrink, t)
        return re.sub(r"\\[,;! ]", " ", t).replace("{", "").replace("}", "").strip()
    parts = re.split(r"(```[\s\S]*?(?:```|$)|`[^`\n]*`)", text)
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\((.+?)\\\)|(?<![\\$\w])\$(?!\s)([^$\n]*?[^\s\\$])\$(?!\d)", one, parts[i])
    return "".join(parts)


def blocks(text):
    return re.findall(r"^```([\w+#-]*)[^\n]*\n(.*?)^```", text, re.S | re.M)


class Composer(TextArea):
    def on_key(self, e: events.Key):
        if e.key == "enter":
            e.stop(), e.prevent_default()
            self.app.submit()
        elif e.key in ("ctrl+j", "shift+enter"):
            e.stop(), e.prevent_default()
            self.insert("\n")
        elif e.key == "escape":
            e.stop(), e.prevent_default()
            self.app.normal()


class Page(VerticalScroll, can_focus=True):
    """The transcript. When it has the focus, you are in NORMAL mode."""


class Turn(Horizontal):
    def __init__(self, question, files=()):
        super().__init__(classes="turn")
        self.question, self.files, self.text, self.msg, self.verdict = question, files, "", None, None

    def compose(self) -> ComposeResult:
        with Vertical(classes="column"):
            yield Static(Text(self.question or "About these files"), classes="asked")
            if self.files:
                yield Static(Text("  ".join(f.split("-", 1)[-1] for f in self.files)), classes="files")
            yield Static("", classes="status")
            yield Markdown("", classes="answer")
        yield Vertical(classes="margin")

    def status(self, text):
        s = self.query_one(".status", Static)
        s.update(Text(text))
        s.display = bool(text)

    def margin(self, meta):
        box = self.query_one(".margin", Vertical)
        box.remove_children()
        for s in meta.get("sources", []):
            name = "Your correction" if s["kind"] == "correction" else s["name"].removeprefix("library: ")
            box.mount(Static(Text(f"{s['n']} {name}"), classes=f"source {s['kind']}"), Static(Text(" ".join(s["text"].split())[:150]), classes="quote"))
        if meta.get("liked"):
            box.mount(Static(f"Shaped by {meta['liked']} answer{'s' * (meta['liked'] > 1)} you approved", classes="source correction"))
        if meta.get("forgot"):
            box.mount(Static("Earlier messages no longer fit, so the model did not see them", classes="quote"))
        if meta.get("model"):
            box.mount(Static(f"{meta['model']} read {meta['read']:,} tokens in {meta['read_s']} s, wrote {meta['wrote']:,} at {meta['rate']} a second", classes="quote"))

    def judged(self, verdict):
        self.verdict = verdict
        self.status({"good": "You marked this good", "bad": "You marked this not good. Press e to show what you wanted.", "better": "You rewrote this"}.get(verdict, ""))


class Pick(ModalScreen):
    """Type to narrow, Enter to open."""
    BINDINGS = [("escape", "dismiss", "Close")]

    def __init__(self, title, find):
        super().__init__()
        self.title_, self.find = title, find

    def compose(self) -> ComposeResult:
        with Vertical(id="pick"):
            yield Input(placeholder=self.title_)
            yield OptionList()

    def on_mount(self):
        self.fill("")

    def fill(self, q):
        o = self.query_one(OptionList)
        o.clear_options()
        o.add_options([Option(Text(t), id=str(i)) for i, t in self.find(q)])
        if o.option_count:
            o.highlighted = 0

    @on(Input.Changed)
    def typed(self, e):
        self.fill(e.value)

    def on_key(self, e):
        if e.key in ("down", "up", "ctrl+n", "ctrl+p"):
            e.stop()
            o = self.query_one(OptionList)
            (o.action_cursor_down if e.key in ("down", "ctrl+n") else o.action_cursor_up)()

    @on(Input.Submitted)
    def chosen(self, e):
        o = self.query_one(OptionList)
        if o.highlighted is not None:
            self.dismiss(o.get_option_at_index(o.highlighted).id)

    @on(OptionList.OptionSelected)
    def clicked(self, e):
        self.dismiss(e.option.id)


class Show(ModalScreen):
    """One page to read: help, memory, knowledge."""
    BINDINGS = [("escape,q", "dismiss", "Close"), ("j", "down", ""), ("k", "up", "")]

    def __init__(self, text):
        super().__init__()
        self.text = text

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="show"):
            yield Markdown(self.text)

    def on_mount(self):
        self.query_one("#show").focus()

    def action_down(self):
        self.query_one("#show").scroll_relative(y=3, animate=False)

    def action_up(self):
        self.query_one("#show").scroll_relative(y=-3, animate=False)


class Terminal(App):
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { background: $background; }
    Page { padding: 1 3; scrollbar-size-vertical: 1; }
    Page:focus { background: $background; }
    .turn { height: auto; margin-bottom: 2; }
    .column { width: 1fr; max-width: 92; height: auto; }
    .margin { width: 36; height: auto; padding: 0 0 0 4; }
    .narrow .margin { display: none; }
    .asked { text-style: bold; color: $text; margin-bottom: 1; }
    .files { color: $success; margin-bottom: 1; }
    .status { color: $text-muted; }
    .answer { background: $background; padding: 0; margin: 0; }
    .source { text-style: bold; } .note { color: $success; } .correction { color: $secondary; } .library { color: $primary; } .web { color: $warning; }
    .quote { color: $text-muted; margin-bottom: 1; }
    .ran { background: $surface; padding: 1 2; margin: 1 0; height: auto; }
    .hello { text-style: bold; margin: 1 0; } .offer { color: $text; } 
    .me { color: $secondary; margin: 1 0; } .head { text-style: bold; color: $primary; margin: 1 0; } .sub { text-style: bold; margin: 1 0 0 0; } .plain { color: $text; }
    #choices { height: auto; padding: 0 3; color: $primary; } 
    Composer { height: auto; min-height: 3; max-height: 12; margin: 0 2; border: round $surface-lighten-2; background: $background; }
    Composer:focus { border: round $primary; } .online Composer { border: round $warning; }
    #bar { height: 1; padding: 0 1; background: $surface; color: $text-muted; }
    #pick, #show { width: 80%; max-width: 100; height: 70%; background: $surface; padding: 1 2; } Pick, Show { align: center middle; } #pick OptionList { height: 1fr; border: none; background: $surface; }
    """
    BINDINGS = [("ctrl+c", "stop", "Stop"), ("ctrl+g", "write_in_vim", "Vim")]

    def __init__(self):
        super().__init__()
        self.chat, self.session, self.cancel = None, None, None
        self.on_ = {"think": False, "teach": False}
        self.web, self.files, self.hits, self.choices, self.shape, self.first = "", [], [], [], None, ""
        self.note = ""

    def compose(self) -> ComposeResult:
        yield Page()
        yield Static("", id="choices")
        yield Composer("", show_line_numbers=False, soft_wrap=True, compact=False)
        yield Static("", id="bar")

    def on_mount(self):
        name = ai.state().get("theme", "catppuccin-mocha")
        self.theme = name if name in self.available_themes else "tokyo-night"
        self.con = ai.db()
        self.con.executescript(brain.SCHEMA)
        self.new_chat()

    def on_resize(self, e):
        self.query_one(Page).set_class(e.size.width < 118, "narrow")

    # ----- small helpers
    @property
    def page(self):
        return self.query_one(Page)

    @property
    def box(self):
        return self.query_one(Composer)

    def say(self, text):
        self.note = text
        self.bar()

    def bar(self):
        mode = "INSERT" if isinstance(self.focused, Composer) else "NORMAL"
        marks = [k for k, v in self.on_.items() if v] + ([f"web: {self.web}"] if self.web else []) + [f.split("-", 1)[-1] for f in self.files]
        t = Text()
        t.append(f" {mode} ", style="bold reverse")
        t.append("  " + ("study" if self.session else ai.cfg()["model"]))
        if marks:
            t.append("  " + "  ".join(marks), style="bold")
        t.append("   " + (self.note or ("Enter sends, Esc then ? for help" if mode == "INSERT" else "i write   ? help   : command   q quit")))
        self.query_one("#bar", Static).update(t)
        self.set_class(bool(self.web), "online")

    def on_descendant_focus(self, e):
        self.bar()

    def normal(self):
        self.note = ""
        self.page.focus()

    def last(self):
        done = [t for t in self.query(Turn) if t.text]
        return done[-1] if done else None

    def outside(self, *cmd, cwd=None, wait=False):
        """Hand the terminal to another program, then come back."""
        if not shutil.which(cmd[0]) and cmd[0] != sys.executable:
            return self.say(f"{cmd[0]} is not installed")
        with self.suspend():
            r = subprocess.run(cmd, cwd=cwd)
            if wait:
                input("\nPress Enter to go back ")
        self.refresh(layout=True)
        return r.returncode

    def in_vim(self, text, suffix=".md"):
        with tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False) as f:
            f.write(text)
        try:
            self.outside(*shlex.split(os.environ.get("EDITOR") or "vim"), f.name)
            return Path(f.name).read_text()
        finally:
            os.unlink(f.name)

    # ----- chats
    def new_chat(self):
        self.end_session()
        self.chat = None
        self.page.remove_children()
        self.page.mount(Static("What do you want to understand or make?", classes="hello"))
        c = next((c for c in learn.courses() if not c["finished"]), None)
        due = self.con.execute("SELECT count(*) FROM cards WHERE reps>0 AND due<=date('now','localtime')").fetchone()[0]
        waiting = len(json.loads(ai.PENDING.read_text())) if ai.PENDING.exists() else 0
        lab = ai.state().get("lab", 0)
        offers = []
        if c:
            s, x = learn.where(c)
            offers.append((f"Continue {c['name']}: {x['title'] if x else s['title'] if s else ''}", f":learn {c['slug']}", f"{learn.fraction(c):.0%}"))
        if due:
            offers.append((f"Review {due} question{'s' * (due > 1)}", ":quiz", "due today"))
        if waiting:
            offers.append((f"Check {waiting} thing{'s' * (waiting > 1)} it noticed about you", ":approve", "keep or drop"))
        offers.append(("Practise Vim", ":vim", "three short drills"))
        if not c:
            offers.append(("Learn something from the beginning", ":learn ", "any subject"))
        if lab < len(ai.LABS):
            offers.append((f"See inside the model: {ai.LABS[lab][0]}", f":lab {lab + 1}", "live"))
        for text, cmd, small in offers:
            t = Text(f"{text}  ")
            t.append(cmd, style="bold")
            t.append(f"  {small}", style="dim")
            self.page.mount(Static(t, classes="offer"))
        self.box.focus()

    def open_chat(self, chat):
        self.end_session()
        self.chat = int(chat)
        self.page.remove_children()
        good = dict(self.con.execute("SELECT msg,kind FROM feedback WHERE kind IN ('good','bad','better')"))
        turn = None
        for i, role, text, files, meta in self.con.execute("SELECT id,role,text,files,meta FROM msgs WHERE chat=? ORDER BY id", (chat,)).fetchall():
            if role == "user":
                turn = Turn(text, json.loads(files))
                self.page.mount(turn)
            elif turn:
                self.call_after_refresh(self.fill, turn, i, text, json.loads(meta), good.get(i))
        self.call_after_refresh(self.page.scroll_end, animate=False)
        self.box.focus()

    def fill(self, turn, i, text, meta, verdict):
        turn.text, turn.msg = text, i
        turn.query_one(Markdown).update(plain_math(text))
        turn.margin(meta)
        turn.judged(verdict)
        if meta.get("stopped"):
            turn.status("Stopped here")

    def find_chats(self, q):
        like = "%" + re.sub(r"([%_\\])", r"\\\1", q) + "%"
        return self.con.execute("SELECT DISTINCT c.id,c.title FROM chats c LEFT JOIN msgs m ON m.chat=c.id WHERE c.title LIKE ? ESCAPE '\\' "
                                "OR m.text LIKE ? ESCAPE '\\' ORDER BY c.ts DESC LIMIT 60", (like, like)).fetchall()

    # ----- asking
    def submit(self):
        text = self.box.text.strip()
        if text.startswith(":") or re.match(r"/(?!skip|solution|quit)[a-z]+( |$)", text):
            self.box.text = ""
            return self.command(text[1:])
        if self.session:
            if not text and not any(line == "" for _, line in self.choices):
                return
            self.box.text = ""
            return self.reply(self.shape(text) if text and self.shape else text)
        if not text and not self.files:
            return
        if self.cancel:
            return self.say("Still answering. Ctrl-c stops it.")
        self.box.text = ""
        self.ask({"text": text, "files": self.files, "web": self.web, **self.on_})

    def ask(self, req):
        if self.chat is None and not req.get("again"):
            self.page.remove_children()
        if req.get("again"):
            turn = self.query(Turn).last()
            turn.text = ""
            turn.query_one(Markdown).update("")
        else:
            turn = Turn(req["text"], req["files"])
            self.page.mount(turn)
        self.files, self.web, self.note, self.cancel = [], "", "", threading.Event()
        self.bar()
        self.call_after_refresh(self.page.scroll_end, animate=False)
        self.answer(turn, req, self.cancel)

    @work(thread=True)
    def answer(self, turn, req, cancel):
        con, out, thought, drawn = ai.db(), [], [], 0.0

        def draw():
            turn.text = "".join(out)
            low = self.page.scroll_offset.y >= self.page.max_scroll_y - 2
            turn.query_one(Markdown).update(plain_math(turn.text))
            if low:
                self.call_after_refresh(self.page.scroll_end, animate=False)

        def send(e):
            nonlocal drawn
            if cancel.is_set():
                raise ConnectionAbortedError
            if "chat" in e:
                self.chat = e["chat"]
            if "status" in e:
                self.call_from_thread(turn.status, e["status"])
            if "sources" in e:
                self.call_from_thread(turn.margin, e)
            if "thinking" in e:
                thought.append(e["thinking"])
                if time.time() - drawn > 0.3:
                    drawn = time.time()
                    self.call_from_thread(turn.status, "Thinking: " + " ".join("".join(thought).split())[-300:])
            if "text" in e:
                if not out:
                    self.call_from_thread(turn.status, "")
                out.append(e["text"])
                if time.time() - drawn > 0.12:
                    drawn = time.time()
                    self.call_from_thread(draw)
            if "done" in e:
                turn.msg = e["done"]
                self.call_from_thread(turn.margin, e["meta"])
        try:
            engine.answer(con, req | {"chat": self.chat}, send)
            if out:
                self.call_from_thread(draw)
            if cancel.is_set():
                self.call_from_thread(turn.status, "Stopped here")
        except (Exception, SystemExit) as e:                   # noqa: BLE001  shown to you, the screen stays alive
            self.call_from_thread(turn.status, "Stopped here" if cancel.is_set() else str(e) or type(e).__name__)
        finally:
            con.close()
            self.cancel = None
            self.call_from_thread(self.bar)

    def action_stop(self):
        if self.cancel:
            self.cancel.set()
        elif self.session:
            self.new_chat()
        else:
            self.say("Quit with :q")

    # ----- study
    def study(self, args):
        try:
            session = engine.Session(args)
        except ValueError as e:
            return self.say(str(e))
        self.end_session()
        self.session, self.first = session, " ".join(args)
        self.page.remove_children()
        self.box.focus()
        self.watch(session, args)

    def end_session(self):
        if self.session:
            self.session.stop()
        self.session, self.choices, self.shape = None, [], None
        self.query_one("#choices", Static).update("")
        self.box.placeholder = ""

    @work(thread=True)
    def watch(self, s, args):
        seen = None
        while self.session is s:
            over, text = s.over, s.text
            if (over, len(text)) != seen:
                seen = (over, len(text))
                self.call_from_thread(self.draw, s, text, over, args)
            if over:
                return
            time.sleep(0.1)

    def draw(self, s, raw, over, args):
        if self.session is not s:
            return
        if over and "Run this once in an Arch terminal" in raw:   # installing asks for your password
            self.end_session()
            self.outside(sys.executable, str(Path(ai.__file__).resolve()), *args, wait=True)
            return self.new_chat()
        new, old = segments(raw), list(self.page.children)
        for i, (kind, text) in enumerate(new):
            if i < len(old) and old[i].seg == (kind, text):
                continue
            if i < len(old) and old[i].seg[0] == kind:
                old[i].update(plain_math(text) if kind == "md" else Text(text))
                old[i].seg = (kind, text)
                continue
            for w in old[i:]:
                w.remove()
            old = old[:i]
            w = Markdown(plain_math(text), classes="answer") if kind == "md" else Static(Text(text), classes={"out": "ran"}.get(kind, kind))
            w.seg = (kind, text)
            self.page.mount(w)
        for w in old[len(new):]:
            w.remove()
        bare = re.sub(r"\x04[^\x05]*\x05", "", raw)
        hit = None if over else next((r for r in REPLIES if re.search(r[0], bare)), None)
        again = ["learn", *[a for a in args[1:] if a != "--deeper"]] if args[0] == "learn" else args
        self.choices = [("Continue", ("\0again", again)), ("Back", "\0back")] if over else hit[1] if hit else []
        self.shape = hit[3] if hit else None
        self.box.placeholder = hit[2] if hit else ""
        t = Text()
        for n, (label, line) in enumerate(self.choices, 1):
            t.append(f" {n} ", style="reverse")
            t.append(f" {label}   ")
        if self.choices:
            t.append("(Esc, then the number)", style="dim")
        self.query_one("#choices", Static).update(t)
        self.call_after_refresh(self.page.scroll_end, animate=False)

    def reply(self, line):
        if self.session and not self.session.over:
            for part in line.split("\n"):
                self.session.write(part)

    def choose(self, n):
        if n > len(self.choices):
            return
        line = self.choices[n - 1][1]
        if isinstance(line, tuple):
            return self.study(line[1])
        if line == "\0back":
            return self.new_chat()
        if line == "\0edit":
            f = re.findall(r"Your file: (.+)", self.session.text)[-1]
            self.outside(*shlex.split(os.environ.get("EDITOR") or "vim"), f)
            line = "c"                                         # back from Vim: check it at once
        self.reply(line)
        self.box.focus()

    # ----- NORMAL mode
    def on_key(self, e: events.Key):
        if not isinstance(self.focused, Page) or len(self.screen_stack) > 1:
            return
        k, p, turn = e.character or e.key, self.page, self.last()
        two, self.held = getattr(self, "held", "") + k, ""
        if k == "g" and two != "gg":
            self.held = "g"
        elif two == "gg":
            p.scroll_home(animate=False)
        elif k == "G":
            p.scroll_end(animate=False)
        elif k in "jk" and len(k) == 1:
            p.scroll_relative(y=2 if k == "j" else -2, animate=False)
        elif e.key in ("ctrl+d", "ctrl+u"):
            p.scroll_relative(y=p.size.height // 2 * (1 if e.key == "ctrl+d" else -1), animate=False)
        elif k in ("i", "a") or e.key == "enter":
            self.note = ""
            self.box.focus()
        elif k == ":":
            self.box.text = ":"
            self.box.focus()
            self.box.move_cursor((0, 1))
        elif k == "[" or k == "]":
            y, tops = p.scroll_offset.y, [t.virtual_region.y for t in self.query(Turn)]
            to = [t for t in tops if (t > y + 1 if k == "]" else t < y - 1)]
            if to:
                p.scroll_to(y=min(to) if k == "]" else max(to), animate=False)
        elif k.isdigit() and k != "0":
            self.choose(int(k))
        elif k == "?":
            self.push_screen(Show(HELP))
        elif k == "/":
            self.command("chats")
        elif k == "n":
            self.new_chat()
        elif k == "q":
            self.command("q")
        elif k in ("t", "T"):
            self.command("think" if k == "t" else "teach")
        elif k == "w":
            self.command("web" if not self.web else "web off")
        elif k in "+-eoycr" and len(k) == 1:
            if not turn:
                return self.say("No answer here yet")
            self.command({"+": "good", "-": "bad", "e": "rewrite", "o": "open", "y": "copy", "c": "copycode", "r": "run"}[k])
        else:
            return
        e.stop(), e.prevent_default()

    def action_write_in_vim(self):
        text = self.in_vim(self.box.text)
        self.box.text = text.rstrip("\n")
        self.box.focus()

    # ----- commands
    def command(self, line):
        name, _, rest = line.strip().partition(" ")
        rest, turn = rest.strip(), self.last()
        name = {"q!": "q", "quit": "q", "h": "help", "e": "edit", "w": "web", "new": "n", "find": "chats"}.get(name, name)
        me = [sys.executable, str(Path(ai.__file__).resolve())]
        if name == "q":
            self.end_session()
            self.exit()
        elif name == "n":
            self.new_chat()
        elif name == "help":
            self.push_screen(Show(HELP))
        elif name == "chats":
            self.push_screen(Pick("Find a chat", self.find_chats), lambda i: i and self.open_chat(i))
        elif name == "vim":
            self.outside(*me, "vim", *shlex.split(rest), wait=True)
        elif name in ("approve", "review", "code", "leaks", "pull"):
            self.outside(*me, name, *shlex.split(rest), wait=name != "code")
        elif name == "library" and rest:
            self.outside(*me, name, *shlex.split(rest), wait=True)
        elif name in engine.SESSION_COMMANDS and name != "web":
            self.study([name, *shlex.split(rest)])
        elif name == "web":
            if rest == "off":
                self.web = ""
                return self.say("Web off")
            if not rest:
                self.box.text = ":web " + " ".join(self.box.text.split()[:12])
                self.box.focus()
                self.box.move_cursor(self.box.document.end)
                return self.say("Type the words to send to the internet, then Enter. Only these words leave.")
            self.web = rest
            self.box.focus()
            self.say("Now ask. The next message will search for exactly those words.")
        elif name in ("think", "teach"):
            self.on_[name] = not self.on_[name]
            self.say({"think": "Think longer: ", "teach": "Teach me: "}[name] + ("on" if self.on_[name] else "off"))
        elif name == "file":
            try:
                self.files.append(engine.attach(rest))
                self.say("Attached to the next message")
            except (ValueError, OSError) as e:
                self.say(str(e))
            self.box.focus()
        elif name in ("add", "import"):
            p = Path(rest).expanduser()
            if not rest or not p.exists():
                return self.say(f"No such file: {rest}")
            self.say(f"Reading {p.name}. You can go on working.")
            self.take_in(name, p)
        elif name == "follow":
            if rest:
                online.save_followed([n for n in online.followed() if n != rest] + [rest])
            self.say("Following: " + (", ".join(online.followed()) or "nothing yet"))
        elif name == "memory":
            self.outside(*shlex.split(os.environ.get("EDITOR") or "vim"), str(ai.MEMORY))
            ai.commit("memory.md", "memory: edited")
        elif name == "knowledge":
            n, c = (self.con.execute(f"SELECT count(DISTINCT {col}) FROM chunks WHERE kind=?", (kind,)).fetchone()[0] for col, kind in (("src", "note"), ("id", "correction")))
            books = "\n".join(f"- {b.stem}" for b in sorted(ai.LIBRARY.glob("*.zim"))) or "None yet: `:library add textbooks`"
            names = "\n".join(f"- {Path(s).name}" for s, in self.con.execute("SELECT src FROM chunks WHERE kind='note' GROUP BY src ORDER BY max(id) DESC LIMIT 60"))
            self.push_screen(Show(f"# Knowledge\n\n{n} files and {c} corrections, searched before every answer.\n\n## Library\n\n{books}\n\n## Files, newest first\n\n{names or 'None yet: `:add path`'}"))
        elif name in ("git", "files"):
            self.outside("lazygit" if name == "git" else "yazi", cwd=rest or None)
        elif name == "edit":
            self.outside(*shlex.split(os.environ.get("EDITOR") or "vim"), *([rest] if rest else []))
        elif name == "sh":
            self.outside(os.environ.get("SHELL", "bash"))
        elif name == "theme":
            if rest in self.available_themes:
                self.theme = rest
                ai.state(theme=rest)
            self.say(f"Theme {self.theme}. Others: catppuccin-mocha, tokyo-night, gruvbox, nord")
        elif name in ("rename", "delete") and self.chat:
            if name == "rename" and rest:
                self.con.execute("UPDATE chats SET title=? WHERE id=?", (rest[:100], self.chat))
                self.say("Renamed")
            elif name == "delete" and rest != "yes":
                return self.say("This cannot be undone. To go ahead:  :delete yes")
            elif name == "delete":
                self.con.execute("DELETE FROM msgs WHERE chat=?", (self.chat,))
                self.con.execute("DELETE FROM chats WHERE id=?", (self.chat,))
                self.new_chat()
                self.say("Deleted")
            self.con.commit()
        elif name in ("good", "bad", "rewrite", "fix", "copy", "copycode", "run", "open", "retry"):
            if not turn:
                return self.say("No answer here yet")
            self.on_answer(name, rest, turn)
        else:
            self.say(f"No command :{name}. See :help")

    def on_answer(self, name, rest, turn):
        found = blocks(turn.text)
        if name in ("good", "bad"):
            self.judge(turn, name)
        elif name == "rewrite":
            wanted = self.in_vim(turn.text)
            if wanted.strip() and wanted.strip() != turn.text.strip():
                self.judge(turn, "better", wanted)
            else:
                self.say("Unchanged, so nothing was saved")
        elif name == "fix":
            if not rest:
                self.box.text = ":fix "
                self.box.focus()
                self.box.move_cursor((0, 5))
                return
            self.background(lambda con: ai.save_correction(con, turn.question, rest), "Correction saved. It will be used whenever this comes up.")
        elif name == "copy":
            self.copy_to_clipboard(turn.text)
            self.judge(turn, "copied", quiet=True)
            self.say("Copied the answer")
        elif name in ("copycode", "run") and not found:
            self.say("No code in this answer")
        elif name == "copycode":
            n = int(rest) if rest.isdigit() else len(found)
            self.copy_to_clipboard(found[min(n, len(found)) - 1][1])
            self.say(f"Copied code block {n} of {len(found)}")
        elif name == "run":
            able = [(lang.lower(), c) for lang, c in found if lang.lower() in engine.LANGS]
            if not able:
                return self.say("No code here that I can run")
            n = int(rest) if rest.isdigit() else len(able)
            self.say("Running, without network")
            self.run_code(turn, *able[min(n, len(able)) - 1])
        elif name == "open":
            md = "\n\n".join(f"# {t.question}\n\n{t.text}" for t in self.query(Turn))
            self.in_vim(md)
        elif name == "retry" and not self.cancel:
            self.ask({"text": turn.question, "files": [], "again": True, "web": self.web, **self.on_})

    @work(thread=True)
    def background(self, fn, message):
        con = ai.db()
        try:
            got = fn(con)
            con.commit()
            self.call_from_thread(self.say, message.format(got))
        except (Exception, SystemExit) as e:                   # noqa: BLE001
            self.call_from_thread(self.say, f"Failed: {e}")
        finally:
            con.close()

    def judge(self, turn, kind, wanted="", quiet=False):
        if not quiet:
            turn.judged(kind)
        self.background(lambda con: brain.feedback(con, turn.msg, kind, wanted), "Copied the answer" if quiet else
                        "Noted" if kind == "bad" else "Saved. Similar questions will follow this one.")

    def take_in(self, name, p):
        if name == "import":
            self.background(lambda con: brain.import_chats(con, p, lambda m: None), "Imported {0} conversations")
        else:
            self.background(lambda con: ai.index(con, [p], quiet=True), "Read {0} new or changed files from " + p.name.replace("{", "").replace("}", ""))

    @work(thread=True)
    def run_code(self, turn, lang, code):
        con = ai.db()
        try:
            r = engine.run(con, {"lang": lang, "code": code, "chat": self.chat})
            t = Text(r["output"].rstrip() or "It finished and printed nothing.")
            for f in r["files"]:
                t.append(f"\n\n{f}", style="bold")
                if engine.is_image(Path(f)) and shutil.which("chafa"):
                    art = subprocess.run(["chafa", "-f", "symbols", "--animate", "off", "-s", "84x26", f], capture_output=True, text=True).stdout
                    t.append("\n")
                    t.append_text(Text.from_ansi(re.sub(r"\x1b\[\?25[lh]", "", art)))
            self.call_from_thread(self.ran, turn, t)
        except (Exception, SystemExit) as e:                   # noqa: BLE001
            self.call_from_thread(self.say, f"Could not run it: {e}")
        finally:
            con.close()

    def ran(self, turn, text):
        turn.query_one(".column").mount(Static(text, classes="ran"))
        self.say("Done")
        self.call_after_refresh(self.page.scroll_end, animate=False)


def main():
    Terminal().run()
