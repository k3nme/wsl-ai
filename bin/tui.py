"""The full screen: type  ai

Files and work on the left, tabs in the middle, details on the right. A tab is a chat, an agent
at work, a lesson, or a real program such as Vim or a shell.

It works like Vim: INSERT is for writing, NORMAL for moving and acting, : for commands, and
Space opens a menu of keys. Everything can also be clicked.
"""
import asyncio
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

from rich.color import Color
from rich.style import Style
from rich.terminal_theme import TerminalTheme
from rich.text import Span, Text
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.color import Color as Shade
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DirectoryTree, Input, Markdown, OptionList, Static, TextArea
from textual.widgets.option_list import Option
from textual.widgets.text_area import Selection

import agent
import ai
import atlas
import brain
import engine
import flow
import learn
import online
import pile
import study
from shape import REPLIES, blocks, plain_math, segments, words
from term import PALETTES, Term
from vi import Vi

MODES = {"chat": ("chat", "Answers, changes nothing"), "look": ("agent, only looks", "Reads this folder and ends with a plan"),
         "ask": ("agent, asks first", "Shows you every change before it makes it"), "auto": ("agent, works freely", "Changes this folder by itself; undo with :undo")}
STATES = {"run": ("•", "$accent"), "ok": ("✓", "$success"), "fail": ("✗", "$error"), "no": ("–", "$warning")}

COMMANDS = {
    "Get things done": {
        "do": ("goal", "from idea to finished: plan, steps, checks, review"),
        "mode": ("chat|look|ask|auto", "how much it may do by itself; Shift-Tab steps through them"),
        "agents": ("", "the agents you have; start one with  @name task"),
        "skills": ("", "the skills you have; use one with  /name task"),
        "skill": ("new|add|learn", "write a skill, add one from a folder or zip, or make one from the last agent run"),
        "undo": ("", "put back what the last agent run changed"),
        "diff": ("", "what the last agent run changed"),
        "allow": ("folder", "let agents work in one more folder"),
        "why": ("", "explain what the last terminal tab shows"),
        "note": ("a thought", "catch it now, find it later"),
    },
    "Files and programs": {
        "e": ("file", "open in Vim, here in a tab"),
        "find": ("", "find a file by name"),
        "grep": ("text", "search inside files"),
        "cd": ("folder", "work in another folder"),
        "sh": ("", "a shell"),
        "!": ("command", "run one command in a tab"),
        "git": ("", "lazygit"),
        "yazi": ("", "the yazi file manager"),
        "code": ("", "the Pi coding agent, sandboxed"),
        "review": ("", "have your own changes reviewed"),
    },
    "Learn": {
        "study": ("minutes", "today's session: what is fading, your cards, the next new topic"),
        "map": ("subject", "what you know and what is missing, topic by topic"),
        "goal": ("interview --by 2027-04-01", "what to work towards"),
        "anki": ("review|import|phone", "your Anki cards, here and on your phone"),
        "learn": ("subject", "a course in anything; alone it goes on with the last one"),
        "quiz": ("topic", "review what is due"),
        "revise": ("subject", "go over the weak parts"),
        "bridge": ("two fields", "connect two things you know"),
        "progress": ("subject", "how far you are"),
        "lab": ("1 to 8", "look inside the model"),
        "vim": ("", "three short Vim drills"),
    },
    "Look things up": {
        "web": ("words", "send exactly these words, then ask your question"),
        "news": ("topic", "what is new"),
        "follow": ("topic", "follow a topic"),
        "file": ("path", "attach a file or picture to the next message"),
        "chats": ("", "find an earlier chat"),
        "new": ("", "a new chat in its own tab"),
    },
    "What it knows": {
        "add": ("path", "put files into its knowledge"),
        "import": ("export.zip", "your Claude or ChatGPT history"),
        "library": ("add textbooks", "offline books"),
        "knowledge": ("", "what it has"),
        "memory": ("", "what it knows about you"),
        "approve": ("", "keep or drop what it noticed"),
        "fix": ("the correct fact", "correct the last answer for good"),
        "tune": ("", "try one better setting"),
        "train": ("", "fine-tune the model itself on answers you approved"),
        "stats": ("", "how it is used"),
    },
    "This answer": {
        "good": ("", "more like this"),
        "bad": ("", "not like this"),
        "rewrite": ("", "show it how you wanted it, in Vim"),
        "copy": ("", "copy the answer"),
        "copycode": ("n", "copy its code"),
        "run": ("n", "run its code, without network"),
        "retry": ("", "try again"),
        "open": ("", "the whole chat in Vim"),
    },
    "Screen": {
        "think": ("", "think longer before answering, on or off"),
        "teach": ("", "make me think first, on or off"),
        "tab": ("number", "go to a tab"),
        "q": ("", "close this tab; the last one quits"),
        "qa": ("", "quit"),
        "files": ("", "show or hide the files"),
        "details": ("", "show or hide the details"),
        "zen": ("", "hide both"),
        "theme": ("name", "change the colours"),
        "rename": ("title", "rename this chat"),
        "delete": ("", "delete this chat"),
        "doctor": ("", "is everything healthy"),
        "backup": ("", "save everything"),
        "leaks": ("", "is it private"),
        "help": ("", "this page"),
    },
}
ALL = {name: (group, *rest) for group, some in COMMANDS.items() for name, rest in some.items()}
SHORT = {"q!": "qa", "qa!": "qa", "quit": "q", "h": "help", "edit": "e", "w": "web", "n": "new", "chat": "new", "terminal": "sh", "term": "sh", "agent": "agents", "lazygit": "git", "tree": "files", "u": "undo", "b": "tab"}

LEADER = {
    "space": ("find a file", "find"), "/": ("search in files", "grep"), "n": ("new chat", "new"), "c": ("earlier chats", "chats"), "x": ("close this tab", "q"),
    "a": ("agent", {"a": ("chat only", "mode chat"), "l": ("only look", "mode look"), "k": ("ask first", "mode ask"), "f": ("work freely", "mode auto"),
                    "g": ("agents", "agents"), "s": ("skills", "skills"), "L": ("learn a skill from this", "skill learn"), "d": ("what changed", "diff"), "u": ("undo it", "undo"), "w": ("why did that fail", "why")}),
    "o": ("open", {"t": ("shell", "sh"), "g": ("lazygit", "git"), "y": ("yazi", "yazi"), "p": ("Pi agent", "code"), "v": ("this chat in Vim", "open"), "m": ("memory", "memory")}),
    "l": ("learn", {"s": ("today's session", "study"), "m": ("the map", "map"), "a": ("Anki cards", "anki"), "g": ("goal", "goal"), "l": ("this subject", "learn"), "q": ("quiz", "quiz"), "r": ("revise", "revise"), "b": ("bridge", "bridge"), "p": ("progress", "progress"), "v": ("Vim drills", "vim")}),
    "p": ("projects", {"p": ("go on", "do"), "l": ("list", "do --list"), "e": ("change the plan", "do --plan"), "n": ("note", "note ")}),
    "r": ("this answer", {"g": ("good", "good"), "b": ("not good", "bad"), "e": ("rewrite", "rewrite"), "r": ("run its code", "run"), "y": ("copy", "copy"), "c": ("copy code", "copycode"), "a": ("try again", "retry")}),
    "w": ("windows", {"f": ("files", "files"), "d": ("details", "details"), "z": ("only this", "zen"), "c": ("close tab", "q")}),
    "t": ("switches", {"t": ("think longer", "think"), "m": ("make me think", "teach"), "w": ("web", "web"), "c": ("colours", "theme")}),
    "k": ("knowledge", {"k": ("what it has", "knowledge"), "a": ("approve", "approve"), "t": ("tune", "tune"), "f": ("fine-tune", "train"), "s": ("statistics", "stats"), "d": ("doctor", "doctor")}),
    "?": ("help", "help"),
}

KEYS = """\
# Keys

`Esc` for NORMAL, `i` to write again. `Space` shows a menu. Everything can also be clicked, and the lines between panes can be dragged.

| Anywhere | |
|---|---|
| `Alt-h` `Alt-j` `Alt-k` `Alt-l` | go to the pane on that side; also `Ctrl-w` and the letter |
| `Alt-1` to `Alt-9`, `gt` `gT` | go to a tab |
| `Alt-z` | only the middle pane, and back |
| `Ctrl-\\` | out of a program in a tab |
| `Shift-Tab` | chat, only look, ask first, work freely |
| `F1` | this page |

| Writing | |
|---|---|
| `Enter` `Ctrl-j` | send, new line |
| `:` `/` `@` | commands, skills, agents and files: they complete with `Tab` |
| `Esc` | Vim keys on your text: `ciw` `dd` `f,` `.` `u` and the rest; `Esc` again to the page above |
| `Ctrl-g` | write it in Vim itself |
| `Ctrl-c` | copy what is selected, or stop |

| Reading | |
|---|---|
| `j` `k` `Ctrl-d` `Ctrl-u` `gg` `G` | scroll |
| `[` `]` | previous, next question |
| `/` then `n` `N` | search on this page |
| `+` `-` `e` | good, not good, rewrite it |
| `y` `c` `r` `R` | copy, copy code, run code, try again |
| `o` | the chat in Vim, for every motion there is |

| Files | |
|---|---|
| `l` `Enter`, `h` | open, close |
| `a` `r` `d` `u` | add, rename, bin, undo |
| `x` `p` | cut, and put in this folder |
| `y` `@` | copy the path, mention it in your message |
| `t` `C` `-` `.` | shell here, work here, folder up, hidden files |

When an agent asks: `y` or `Enter` yes, `n` no, `a` stop asking, or `i` and write what it should do instead.
"""


def help_page():
    rows = [f"\n## {group}\n\n| | |\n|---|---|\n" + "\n".join(f"| `:{n}{' ' + a if a else ''}` | {t} |".replace("chat|look|ask|auto", "chat, look, ask, auto").replace("new|add|learn", "new, add, learn")
                                                                 for n, (a, t) in some.items()) for group, some in COMMANDS.items()]
    return KEYS + "\n# Commands\n" + "\n".join(rows)


def fuzzy(q, items, n=80):
    """Items holding the letters of q in order. Best: together, at the start of a word, in the file's own name."""
    if not q:
        return items[:n]

    def score(low):
        at, got, last = -1, 0, -2
        for c in q:
            at = low.find(c, at + 1)
            if at < 0:
                return None
            got += 3 if at == last + 1 else 2 if at == 0 or low[at - 1] in "/_-. " else 0
            got += 3 if at == 0 else 0
            last = at
        return got - len(low) / 100
    out, q = [], q.lower().replace(" ", "")
    for i, x in enumerate(items):
        low = str(x).lower()
        own, whole = score(low.rsplit("/", 1)[-1]), score(low)
        if whole is not None:
            out.append((-max(whole, own + 8 if own is not None else -99), i, x))
    return [x for *_, x in sorted(out)[:n]]


def tinted(diff):
    """A diff in colour."""
    t = Text()
    for line in diff.split("\n"):
        style = {"+": "green", "-": "red", "@": "cyan dim"}.get(line[:1], "") if not line.startswith(("--- ", "+++ ")) else "bold"
        t.append(line + "\n", style=style)
    t.rstrip()
    return t


def body_widget(text, classes=""):
    m = re.fullmatch(r"```diff\n(.*?)\n?```\n?", text, re.S)
    return Static(tinted(m[1]), classes=f"diff {classes}") if m else Markdown(text, classes=f"answer {classes}")


def editor():
    return shlex.split(os.environ.get("EDITOR") or "vim")


class Now:
    """Take the focus at once. Textual does it a moment later, and a fast typist's next key would go to the old place."""

    def focus(self, scroll_visible=True, **kw):
        if not self.is_attached or not self.display:
            return super().focus(scroll_visible, **kw)
        self.screen.set_focus(self, scroll_visible)
        return self

    def pass_on(self, e):
        """A key meant for where the focus has gone meanwhile: hand it on, in order. Fast typing depends on it."""
        top = self.app.screen
        to = self.app.focused if top is self.screen else top.focused or top
        if to is self or to is None:
            return False
        e.stop(), e.prevent_default()
        to.post_message(events.Key(e.key, e.character))
        return True


# ---------- small parts ----------
class Choice(Static):
    """Something to click that also has a key."""
    ALLOW_SELECT = False

    def __init__(self, label, do, key=""):
        t = Text()
        if key:
            t.append(f" {key} ", style="bold reverse")
            t.append(" ")
        t.append(label)
        super().__init__(t, classes="choice")
        self.do = do

    def on_click(self, e):
        e.stop()
        self.do()


class Seg(Static):
    """One clickable part of the bottom line."""
    ALLOW_SELECT = False

    def __init__(self, do=None, **kw):
        super().__init__("", **kw)
        self.do = do

    def on_click(self):
        if self.do:
            self.app.command(self.do) if isinstance(self.do, str) else self.do()


class Grip(Static):
    """The line between two panes. Drag it."""
    ALLOW_SELECT = False

    def __init__(self, target, way):
        super().__init__("")
        self.target, self.way, self.from_ = target, way, None

    def on_mouse_down(self, e):
        self.from_ = e.screen_x, self.app.query_one(self.target).size.width
        self.capture_mouse()

    def on_mouse_move(self, e):
        if self.from_:
            self.app.widen(self.target, self.from_[1] + self.way * (e.screen_x - self.from_[0]))

    def on_mouse_up(self, e):
        self.from_ = None
        self.release_mouse()
        ai.state(panes={n: self.app.query_one(n).styles.width.value for n in ("#side", "#detail")})


class Program(Now, Term):
    """A real program in a tab."""

    def on_key(self, e):
        self.pass_on(e)                                           # if not late, Term gets it next


class Tab(Static):
    ALLOW_SELECT = False

    def __init__(self, pane):
        super().__init__("")
        self.pane = pane

    def on_click(self, e):
        close = e.button == 2 or e.x >= self.size.width - 2
        self.app.close(self.pane) if close else self.app.go(self.pane)


class Pick(ModalScreen):
    """Type to narrow, Enter to open. With `look`, the right half shows what you are about to open."""
    BINDINGS = [("escape", "dismiss", "Close")]

    def __init__(self, title, find, look=None, start=""):
        super().__init__()
        self.title_, self.find, self.look, self.first = title, find, look, start

    def compose(self) -> ComposeResult:
        with Vertical(id="pick", classes="wide" if self.look else ""):
            yield Input(self.first, placeholder=self.title_)
            with Horizontal():
                yield OptionList()
                if self.look:
                    yield VerticalScroll(Static("", id="look"), can_focus=False)

    def on_mount(self):
        self.query_one(Input).focus()
        self.search(self.first)

    @work(thread=True, exclusive=True)
    def search(self, q):
        try:
            found = [(str(i), t) for i, t in self.find(q)]
        except Exception as e:                                 # noqa: BLE001
            found = [("", f"{e}")]
        self.app.call_from_thread(self.fill, q, found)

    def fill(self, q, found):
        if not self.is_attached or q != self.query_one(Input).value:
            return
        o = self.query_one(OptionList)
        o.clear_options()
        seen = set()
        o.add_options([Option(Text(t) if isinstance(t, str) else t, id=i) for i, t in found if i not in seen and not seen.add(i)])
        if o.option_count:
            o.highlighted = 0

    @on(Input.Changed)
    def typed(self, e):
        self.search(e.value)

    @on(OptionList.OptionHighlighted)
    def moved(self, e):
        if self.look:
            self.query_one("#look", Static).update(self.look(e.option.id))

    def on_key(self, e):
        if e.key in ("down", "up", "ctrl+n", "ctrl+p", "ctrl+j", "ctrl+k", "tab", "shift+tab"):
            e.stop(), e.prevent_default()
            o = self.query_one(OptionList)
            (o.action_cursor_down if e.key in ("down", "ctrl+n", "ctrl+j", "tab") else o.action_cursor_up)()

    @on(Input.Submitted)
    def chosen(self, e):
        o = self.query_one(OptionList)
        if o.highlighted is not None:
            self.dismiss(o.get_option_at_index(o.highlighted).id)

    @on(OptionList.OptionSelected)
    def clicked(self, e):
        self.dismiss(e.option.id)

    def on_click(self, e):
        if e.widget is self:
            self.dismiss(None)


class Line(ModalScreen):
    """Ask for one line, such as a file name."""
    BINDINGS = [("escape", "dismiss", "Close")]

    def __init__(self, title, value=""):
        super().__init__()
        self.title_, self.value = title, value

    def compose(self) -> ComposeResult:
        with Vertical(id="line"):
            yield Static(Text(self.title_))
            yield Input(self.value)

    def on_mount(self):
        i = self.query_one(Input)
        i.focus()
        i.cursor_position = len(self.value)

    @on(Input.Submitted)
    def chosen(self, e):
        self.dismiss(e.value.strip() or None)


class Menu(ModalScreen):
    """A right-click menu, where you clicked."""
    BINDINGS = [("escape,q", "dismiss", "Close"), ("j", "move(1)", ""), ("k", "move(-1)", "")]

    def __init__(self, x, y, entries):
        super().__init__()
        self.at, self.entries = (x, y), entries

    def compose(self) -> ComposeResult:
        yield OptionList(*[Option(label, id=str(i)) for i, (label, _) in enumerate(self.entries)], id="menu")

    def on_mount(self):
        m = self.query_one("#menu")
        m.styles.offset = (min(self.at[0], self.size.width - 34), min(self.at[1], max(0, self.size.height - len(self.entries) - 2)))
        m.focus()

    def action_move(self, n):
        o = self.query_one(OptionList)
        (o.action_cursor_down if n > 0 else o.action_cursor_up)()

    @on(OptionList.OptionSelected)
    def chosen(self, e):
        self.dismiss(self.entries[int(e.option.id)][1])

    def on_click(self, e):
        if e.widget is self:
            self.dismiss(None)


class Keys(ModalScreen):
    """The Space menu: each key, and what it does."""

    def __init__(self, tree, title="Space"):
        super().__init__()
        self.entries, self.title_, self.over = tree, title, False

    def compose(self) -> ComposeResult:
        with Vertical(id="keys"):
            yield Static(self.title_, classes="title")
            with Horizontal(classes="cells"):
                for k, (label, do) in self.entries.items():
                    t = Text()
                    t.append(f" {'Space' if k == 'space' else k} ", style="bold reverse")
                    t.append(f" {label}" + (" …" if isinstance(do, dict) else ""))
                    c = Choice("", lambda k=k: self.pick(k))
                    c.update(t)
                    c.add_class("cell")
                    yield c

    def pick(self, k):
        label, do = self.entries[k]
        if isinstance(do, dict):                               # a menu below: same screen, so keys typed ahead are not lost
            self.entries, self.title_ = do, f"{self.title_} {label}"
            self.refresh(recompose=True)
        else:
            self.leave(do)

    def leave(self, do=None):
        self.over = True
        self.dismiss(do)

    def on_key(self, e):
        e.stop(), e.prevent_default()
        k = "space" if e.key == "space" else e.character or e.key
        if self.over:
            self.app.call_later(lambda: (self.app.focused or self.app.screen).post_message(events.Key(e.key, e.character)))
        elif k in self.entries:
            self.pick(k)
        else:
            self.leave()

    def on_click(self, e):
        if e.widget is self:
            self.leave()


# ---------- the left side ----------
class Files(Now, DirectoryTree):
    ALLOW_SELECT = False
    ICON_NODE, ICON_NODE_EXPANDED, ICON_FILE = "▸ ", "▾ ", "  "

    def __init__(self, path, **kw):
        self.hidden, self.marks, self.cut, self.held = False, {}, None, ""
        super().__init__(path, **kw)
        self.show_root, self.show_guides, self.guide_depth = False, False, 2

    def filter_paths(self, paths):
        return [p for p in paths if (self.hidden or not p.name.startswith(".")) and p.name != "__pycache__"]

    def render_label(self, node, base_style, style):
        t = super().render_label(node, base_style, style)
        mark = self.marks.get(str(node.data.path)) if node.data else None
        if mark:
            t.append(f" {mark}", style={"M": "yellow", "A": "green", "?": "green", "D": "red"}.get(mark, "blue"))
        return t

    def here(self):
        """(the path under the cursor, the folder it is in)"""
        n = self.cursor_node
        p = Path(n.data.path) if n and n.data else Path(self.path)
        return p, p if p.is_dir() else p.parent

    async def fresh(self, goto=None):
        """Read the folders again, with the cursor on the same file, or its nearest neighbour, never on a folder by accident."""
        n = self.cursor_node
        around = [] if not n else [n, *[x for x in (n.next_sibling, n.previous_sibling) if x]]
        wanted = [str(goto)] if goto else []
        wanted += [str(x.data.path) for x in around if x.data]
        await self.reload()
        every = {}

        def walk(node):
            for c in node.children:
                if c.data:
                    every[str(c.data.path)] = c
                walk(c)
        walk(self.root)
        if found := next((every[p] for p in wanted if p in every), None):
            self.move_cursor(found)

    def marked(self, folder):
        """Git's view of what changed, folders included."""
        r = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.quotepath=false", "status", "--porcelain", "--untracked-files=normal"], cwd=folder, capture_output=True, text=True, errors="replace", timeout=10)
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=folder, capture_output=True, text=True, timeout=5).stdout.strip()
        marks = {}
        for line in r.stdout.splitlines() if r.returncode == 0 else []:
            p = Path(top, line[3:].split(" -> ")[-1].strip('"').rstrip("/"))
            if p.name == "__pycache__":
                continue
            marks[str(p)] = line[:2].strip()[:1] or "M"
            for up in p.parents:
                if not up.is_relative_to(folder) or up == folder:
                    break
                marks.setdefault(str(up), "·")
        return marks

    def on_directory_tree_file_selected(self, e):
        self.app.preview(e.path)

    def on_tree_node_highlighted(self, e):
        if self.has_focus and e.node.data and Path(e.node.data.path).is_file():
            self.app.preview(e.node.data.path)

    def on_click(self, e):
        if e.button == 3:
            self.menu(e)
        elif e.chain == 2 and self.here()[0].is_file():
            self.app.open_file(self.here()[0])

    def menu(self, e):
        p, d = self.here()
        do = self.app.command
        rel = shlex.quote(str(p))
        entries = [("Open", lambda: self.app.open_file(p) if p.is_file() else self.cursor_node.toggle()), ("Mention it in a message", lambda: self.app.mention(p)),
                   ("Ask an agent about it", lambda: self.app.mention(p, "ask")), ("Rename", lambda: self.press("r")), ("Put in the bin", lambda: self.press("d")),
                   ("New file or folder here", lambda: self.press("a")), ("Copy the path", lambda: self.press("y")), ("Shell here", lambda: self.press("t")),
                   ("Work in this folder", lambda: do(f"cd {shlex.quote(str(d))}")), ("Put it into its knowledge", lambda: do(f"add {rel}"))]
        self.app.push_screen(Menu(e.screen_x, e.screen_y, entries), lambda f: f and f())

    def press(self, k):
        p, d = self.here()
        app = self.app
        if k in ("l", "o", "enter", "right"):
            if p.is_file():
                app.open_file(p)
            elif self.cursor_node and not (k in "l" and self.cursor_node.is_expanded):
                self.cursor_node.toggle()
        elif k in ("h", "left"):
            n = self.cursor_node
            if n and n.is_expanded:
                n.collapse()
            elif n and n.parent and n.parent is not self.root:
                self.move_cursor(n.parent)
        elif k == "j":
            self.action_cursor_down()
        elif k == "k":
            self.action_cursor_up()
        elif k == "G":
            self.action_scroll_end()
            self.cursor_line = self.last_line
        elif k == "gg":
            self.cursor_line = 0
        elif k in ("ctrl+d", "ctrl+u"):
            self.cursor_line = max(0, min(self.last_line, self.cursor_line + (10 if k == "ctrl+d" else -10)))
        elif k == ".":
            self.hidden = not self.hidden
            self.reload()
        elif k == "-":
            app.command(f"cd {shlex.quote(str(Path(self.path).resolve().parent))}")
        elif k == "C":
            app.command(f"cd {shlex.quote(str(d))}")
        elif k == "t":
            app.run_in_tab([os.environ.get("SHELL", "bash")], f"sh {d.name}", cwd=d)
        elif k == "y":
            app.copy_to_clipboard(str(p))
            app.say(f"Copied {p}")
        elif k == "@":
            app.mention(p)
        elif k == "u":
            app.command("undo")
        elif k == "x":
            self.cut = p
            app.say(f"Cut {p.name}. p puts it in the folder under the cursor")
        elif k == "p" and self.cut:
            app.file_change(f"move {self.cut.name}", self.cut, d / self.cut.name)
            self.cut = None
        elif k == "a":
            app.push_screen(Line(f"New in {d.name}/  (end with / for a folder)"), lambda name: name and app.new_file(d / name, name.endswith("/")))
        elif k == "r":
            app.push_screen(Line(f"Rename {p.name}", p.name), lambda name: name and name != p.name and app.file_change(f"rename {p.name}", p, p.parent / name))
        elif k == "d":
            inside = sum(1 for _ in p.rglob("*")) if p.is_dir() and not p.is_symlink() else 0
            if inside:
                r = self.region
                app.push_screen(Menu(r.x + 4, r.y + 2, [("Keep it", None), (f"Bin {p.name} and {inside} inside", True)]), lambda yes: yes and app.file_change(f"bin {p.name}", p, None))
            else:
                app.file_change(f"bin {p.name}", p, None)
        elif k == "R":
            app.refresh_files()
        else:
            return False
        return True

    def on_key(self, e):
        if self.pass_on(e):
            return
        if self.app.window_key(e):
            return
        k = e.character if e.character and len(e.key) == 1 or e.key in ("minus", "full_stop", "at") else e.key
        k, self.held = self.held + k, ""
        if k == "g":
            self.held = "g"
        elif not self.press(k):
            return
        e.stop(), e.prevent_default()


class Work(Now, OptionList):
    """What is going on and what is waiting: one click away."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.todo = []

    def fill(self, rows):
        at = self.highlighted
        self.todo = [do for _, _, do in rows]
        self.clear_options()
        for text, small, do in rows:
            t = Text(text, no_wrap=True, overflow="ellipsis", style="" if do else "bold")
            if small:
                t.append(f"  {small}", style="dim")
            self.add_option(Option(t, disabled=not do))
        if at is not None and at < self.option_count:
            self.highlighted = at

    def on_option_list_option_selected(self, e):
        do = self.todo[e.option_index]
        do() if callable(do) else self.app.command(do)

    def on_key(self, e):
        if self.pass_on(e):
            return
        if self.app.window_key(e):
            return
        if e.key in ("j", "k", "l"):
            e.stop()
            {"j": self.action_cursor_down, "k": self.action_cursor_up, "l": self.action_select}[e.key]()


class Detail(Now, VerticalScroll, can_focus=True):
    """The right pane: where an answer came from, what a step did, what a file holds."""

    def show(self, title, *widgets):
        self.app.query_one("#detail-title", Static).update(Text(title, no_wrap=True, overflow="ellipsis"))
        self.remove_children()
        self.mount(*widgets)
        self.scroll_home(animate=False)

    def on_key(self, e):
        if self.pass_on(e):
            return
        self.app.window_key(e) or self.app.scroll_key(e, self)


# ---------- the middle: writing ----------
class Composer(Now, TextArea):
    """The message box, with Vim's keys on Esc."""

    def __init__(self, talk):
        super().__init__("", show_line_numbers=False, soft_wrap=True, compact=False)
        self.talk, self.vi, self.begun = talk, Vi(), ("", 0)
        self.vi.mode = "insert"

    # positions: TextArea counts (row, column), Vi counts characters
    def offset(self, loc=None):
        r, c = loc or self.cursor_location
        return sum(len(x) + 1 for x in self.text.split("\n")[:r]) + c

    def place(self, at):
        before = self.text[:at]
        return before.count("\n"), at - (before.rfind("\n") + 1)

    def put(self, text, end=True):
        self.text = text
        self.vi.mode = "insert"
        self.move_cursor(self.document.end if end else (0, 0))
        self.begin()

    def begin(self):
        """INSERT starts here: remember where, so that u and . know what you typed."""
        self.vi.mode, self.vi.keys = "insert", ""
        self.begun = self.text, self.offset()
        self.look()

    def look(self):
        self.set_class(self.vi.mode != "insert", "normal")
        self.cursor_blink = self.vi.mode == "insert"
        self.app.bar()

    def leave(self):
        v, (old, at) = self.vi, self.begun
        v.text, v.at, now = self.text, self.offset(), self.offset()
        same = v.text[:at] == old[:at] and v.text[now:] == old[at:]
        if v.text != old and (not v.past or v.past[-1][0] != old):
            v.past.append((old, at))
        v.typed = v.text[at:now] if same else None
        v.leave()
        self.sync()

    def sync(self):
        v = self.vi
        if v.text != self.text:
            self.text = v.text
        at = self.place(v.at)
        if v.mode in ("visual", "lines"):
            a, b = v.span()
            if v.mode == "lines":
                a, b = v.head(a), v.tail(max(a, b - 1))
            self.selection = Selection(self.place(a), self.place(b)) if v.at >= v.anchor else Selection(self.place(b), self.place(a))
        else:
            self.move_cursor(at)
        self.look()

    def on_key(self, e: events.Key):
        if self.pass_on(e):
            return
        app, k = self.app, e.key
        if app.window_key(e, writing=self.vi.mode == "insert"):
            return
        if self.vi.mode == "insert":
            sug = self.talk.suggest
            if sug.display and k in ("tab", "down", "up", "ctrl+n", "ctrl+p"):
                (sug.action_cursor_up if k in ("up", "ctrl+p") else sug.action_cursor_down)() if k != "tab" else self.talk.complete()
            elif k == "enter":
                if not (sug.display and self.talk.complete(only_if_needed=True)):
                    self.talk.submit()
            elif k in ("ctrl+j", "shift+enter"):
                self.insert("\n")
            elif k == "tab":
                self.insert("    ")
            elif k == "escape":
                if sug.display:
                    sug.display = False
                if self.text.strip():
                    self.leave()
                else:
                    self.talk.page.focus()
            else:
                return
            return e.stop(), e.prevent_default()
        v = self.vi
        v.text, v.at = self.text, self.offset() if v.mode == "normal" else v.at
        key = e.character if e.character and e.character.isprintable() and k != "space" else " " if k == "space" else k
        if k == "enter":
            self.talk.submit()
        elif k == "escape" and not v.keys and v.mode == "normal" or key == "k" and not v.keys and v.mode == "normal" and v.row() == 0:
            self.talk.page.focus()
        elif key in (" ", ":", "?") and not v.keys and v.mode == "normal":
            {" ": app.leader, ":": lambda: self.put(":" if not self.text.strip() else self.text), "?": lambda: app.command("help")}[key]()
        else:
            was = v.reg
            v.press(key)
            if v.said == "yank" and v.reg != was:
                app.copy_to_clipboard(v.reg)
            entered = v.mode == "insert"
            self.sync()
            if entered:
                self.begin()
        e.stop(), e.prevent_default()

    def on_text_area_changed(self, e):
        self.talk.suggestions()

    def on_focus(self):
        if self.vi.mode == "insert":
            self.begin()


class Suggest(OptionList, can_focus=False):
    """Completions above the message box."""

    def on_option_list_option_selected(self, e):
        e.stop()
        self.highlighted = e.option_index
        self.parent.complete()


# ---------- the middle: reading ----------
class Page(Now, VerticalScroll, can_focus=True):
    """The conversation. When it has the focus, you are in NORMAL mode."""

    def on_key(self, e):
        if self.pass_on(e):
            return
        app, talk = self.app, self.parent
        if app.window_key(e):
            return
        k = e.character or e.key
        if card := talk.card:
            return card.on_key(e)
        if k in ("i", "a") or e.key == "enter":
            talk.box.begin()
            talk.box.focus()
        elif k in ("[", "]"):
            talk.step(1 if k == "]" else -1)
        elif k.isdigit() and k != "0":
            talk.choose(int(k))
        elif k == "/":
            app.push_screen(Line("Search on this page"), lambda q: q and talk.search(q, 1))
        elif k in ("n", "N") and talk.sought:
            talk.search(talk.sought, 1 if k == "n" else -1)
        elif k == "y" and self.screen.get_selected_text():
            app.action_copy_or_stop()
        elif k in "+-eoycrR" and len(k) == 1:
            app.command({"+": "good", "-": "bad", "e": "rewrite", "o": "open", "y": "copy", "c": "copycode", "r": "run", "R": "retry"}[k])
        elif k == "u":
            app.command("undo")
        else:
            return app.scroll_key(e, self)
        e.stop(), e.prevent_default()


class Step(Static):
    """One thing an agent did. Click it to see what came out."""

    def __init__(self, title, state="run", detail=""):
        super().__init__("", classes="step")
        self.set(title, state, detail)

    def set(self, title, state, detail):
        self.title_, self.state, self.detail, self.live = title, state, detail, ""
        mark, colour = STATES[state]
        c = self.app.theme_variables.get(colour[1:], "white") if self.is_attached else "white"
        tool, _, rest = title.partition(" ")
        t = Text(no_wrap=True, overflow="ellipsis")
        t.append(f"{mark} ", style=c)
        t.append(tool, style="bold")
        t.append(f" {rest}", style="" if state != "run" else "italic")
        self.update(t)

    def on_mount(self):
        self.set(self.title_, self.state, self.detail)

    def on_click(self):
        text = self.detail or self.live or "Still running"
        diff = text.partition(":\n") if self.title_.split()[-2:-1] == ["edit"] or self.title_.startswith("edit ") else None
        self.app.detail(self.title_, Static(tinted(diff[2]) if diff and diff[2] else Text(text), classes="diff"))


class Turn(Vertical):
    """One question and its answer."""

    def __init__(self, question, files=()):
        super().__init__(classes="turn")
        self.question, self.files, self.text, self.msg, self.verdict, self.meta, self.steps = question, files, "", None, None, {}, {}

    def compose(self) -> ComposeResult:
        yield Markdown(self.question, classes="asked answer") if "```" in self.question else Static(Text(self.question or "About these files"), classes="asked")
        if self.files:
            yield Static(Text("  ".join(f.split("-", 1)[-1] for f in self.files)), classes="files")
        yield Vertical(classes="steps none")
        yield Static("", classes="status")
        yield Markdown("", classes="answer")
        yield Horizontal(classes="foot")

    def status(self, text):
        s = self.query_one(".status", Static)
        s.update(Text(text))
        s.display = bool(text)

    def step(self, e):
        w = self.steps.get(e["step"])
        if w:
            w.set(e["title"], e["state"], e["detail"])
        else:
            self.steps[e["step"]] = w = Step(e["title"], e["state"], e["detail"])
            self.query_one(".steps").remove_class("none").mount(w)
        self.now = w

    def finish(self, meta):
        """The line under a finished answer: what it changed, and what you can do with it."""
        self.meta = meta
        foot, do = self.query_one(".foot"), self.act
        foot.remove_children()
        if meta.get("steps") and not self.steps:
            self.query_one(".steps").remove_class("none").mount(*[Step(*s) for s in meta["steps"]])
        if meta.get("changed"):
            n, plus, minus = len(meta["changed"]), sum(c[2] for c in meta["changed"]), sum(c[3] for c in meta["changed"])
            foot.mount(Choice(f"{n} file{'s' * (n > 1)} changed  +{plus} -{minus}", do("diff")), Choice("undo", do("undo")))
        foot.mount(Choice("good", do("good")), Choice("not good", do("bad")), Choice("rewrite", do("rewrite")), Choice("copy", do("copy")))
        if any(lang.lower() in engine.LANGS for lang, _ in blocks(self.text)):
            foot.mount(Choice("run", do("run")))

    def act(self, name):
        def go():
            self.app.talk.select(self)
            self.app.command(name)
        return go

    def judged(self, verdict):
        self.verdict = verdict
        self.status({"good": "You marked this good", "bad": "You marked this not good. Press e to show what you wanted.", "better": "You rewrote this"}.get(verdict, ""))

    def on_click(self, e):
        self.app.talk.select(self)


class Card(Now, Vertical, can_focus=True):
    """An agent needs your word."""

    def __init__(self, title, text, options, answer):
        super().__init__(classes="card")
        self.title_, self.text, self.options, self.answer, self.at = title, text, options, answer, time.time()

    def compose(self) -> ComposeResult:
        yield Static(Text(self.title_), classes="sub")
        with VerticalScroll(can_focus=False):
            yield body_widget(self.text)
        with Horizontal(classes="foot"):
            for label, k in self.options:
                yield Choice(label, lambda k=k: self.say(k), k)
            yield Choice("write instead", lambda: self.app.talk.box.focus(), "i")

    def say(self, k):
        if self.answer:
            answer, self.answer = self.answer, None
            answer(k)

    def on_key(self, e):
        if self.pass_on(e):
            return
        k = e.character or e.key
        if self.app.window_key(e):
            return
        if k in [x for _, x in self.options]:
            self.say(k)
        elif e.key == "enter" and time.time() - self.at > 0.7:  # an Enter already on its way is not a yes
            self.say(self.options[0][1])
        elif k == "i":
            self.app.talk.box.begin()
            self.app.talk.box.focus()
        else:
            return self.app.scroll_key(e, self.query_one(VerticalScroll))
        e.stop(), e.prevent_default()


class Talk(Vertical):
    """One tab of conversation: a chat, an agent at work, or a study session."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.chat = self.session = self.cancel = self.card = self.shape = self.picked = None
        self.web, self.files, self.choices, self.first, self.waiting = "", [], [], "", False
        self.sought, self.found, self.name_, self.draft = "", -1, "chat", ""

    def compose(self) -> ComposeResult:
        yield Page()
        yield Horizontal(classes="choices")
        yield Suggest(classes="suggest")
        yield Composer(self)

    def on_mount(self):
        self.query_one(Suggest).display = self.query_one(".choices").display = False
        self.home()

    @property
    def page(self):
        return self.query_one(Page)

    @property
    def box(self):
        return self.query_one(Composer)

    @property
    def suggest(self):
        return self.query_one(Suggest)

    @property
    def busy(self):
        return self.cancel is not None

    def title(self):
        lead = "! " if self.card else "• " if self.busy or self.session and not self.session.over else ""
        return lead + self.name_

    def rename(self, name):
        name = " ".join(name.split()) or "chat"
        self.name_ = name if len(name) < 26 else name[:24].rstrip() + "…"
        self.app.tabs()

    # ----- completing
    def suggestions(self):
        text, at = self.box.text, self.box.offset()
        before, found = text[:at], []
        if m := re.fullmatch(r":([\w!]*)", before):
            found = [(f":{n} ", f":{n}", f"{a}  {t}" if a else t) for n, (_, a, t) in ALL.items() if n.startswith(m[1])] or \
                    [(f":{n} ", f":{n}", t) for n, (_, a, t) in ALL.items() if m[1] and m[1] in n + t]
        elif (m := re.fullmatch(r"/([\w-]*)", before)) and not self.session:
            found = [(f"/{s['name']} ", f"/{s['name']}", s["description"][:90]) for s in agent.skills() if m[1] in s["name"]]
        elif (m := re.search(r"(?:^|\s)@([\w./-]*)$", before)) and not self.session:
            head = before[:m.start(1) - 1]
            found = [(f"{head}@{x['name']} ", f"@{x['name']}", x["description"][:90]) for x in agent.roles() if not head.strip() and x["name"].startswith(m[1])]
            found += [(f"{head}@{p} ", f"@{p}", "") for p in fuzzy(m[1], self.app.file_list(), 12)] if m[1] or not found else []
        elif m := re.fullmatch(r":(theme|e|file|add|cd|allow|do|learn|map|goal) +(\S*)", before):
            names = {"theme": sorted(self.app.available_themes), "learn": list(dict.fromkeys([c["slug"] for c in learn.courses()] + list(atlas.atlas().maps))), "map": list(atlas.atlas().maps), "goal": list(study.goals()) + list(atlas.atlas().maps), "do": [p["slug"] for p in flow.projects()],
                     "cd": self.app.folders(m[2]), "allow": self.app.folders(m[2])}.get(m[1]) or self.app.file_list()
            found = [(f":{m[1]} {x}", str(x), "") for x in (names if m[1] in ("cd", "allow") else fuzzy(m[2], names, 12)) if str(x) != m[2]]
        s = self.suggest
        self.offered = [f[0] for f in found[:60]]
        s.clear_options()
        for _, name, small in found[:60]:
            t = Text(no_wrap=True, overflow="ellipsis")
            t.append(f"{name:<14} ", style="bold")
            t.append(small, style="dim")
            s.add_option(Option(t))
        s.display = bool(found)
        if found:
            s.highlighted = 0

    def complete(self, only_if_needed=False):
        """Take the highlighted completion. On Enter only while the word is unfinished."""
        s, text = self.suggest, self.box.text
        if s.highlighted is None or not self.offered:
            return False
        new = self.offered[s.highlighted]
        if only_if_needed:
            word = text.strip().lstrip(":")
            if text.startswith(":") and (word.split(" ")[0] in ALL | SHORT) or not text.startswith((":", "/")) and s.highlighted == 0 or new.strip() == text.strip():
                s.display = False
                return False
        done = text.startswith(":") and only_if_needed and not ALL.get(new.strip()[1:], ("", "x"))[1]
        rest = text[self.box.offset():]
        self.box.put(new + rest.lstrip() if rest.strip() else new)
        if done:                                               # nothing more to fill in, so Enter also runs it
            self.submit()
        return True

    # ----- the first screen
    def home(self):
        self.end_session()
        self.chat = self.picked = None
        self.files, self.web = [], ""
        self.page.remove_children()
        self.rename("chat")
        self.page.mount(Static("What do you want to understand or make?", classes="hello"))
        for text, cmd, small in self.app.offers():
            t = Text()
            t.append(f"{text}\n")
            t.append(f"{cmd.strip()}", style="bold")
            t.append(f"  {small}", style="dim")
            c = Choice("", lambda cmd=cmd: self.app.command(cmd[1:]) if not cmd.endswith(" ") else (self.box.put(cmd), self.box.focus()))
            c.update(t)
            c.add_class("offer")
            self.page.mount(c)
        self.box.focus()

    def open_chat(self, chat):
        self.end_session()
        self.chat = int(chat)
        self.page.remove_children()
        con = self.app.con
        row = con.execute("SELECT title FROM chats WHERE id=?", (chat,)).fetchone()
        self.rename(row[0] if row else "chat")
        good = dict(con.execute("SELECT msg,kind FROM feedback WHERE kind IN ('good','bad','better')"))
        turn = None
        for i, role, text, files, meta in con.execute("SELECT id,role,text,files,meta FROM msgs WHERE chat=? ORDER BY id", (chat,)).fetchall():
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
        turn.finish(meta)
        turn.judged(verdict)
        if meta.get("stopped"):
            turn.status("Stopped here")
        self.select(turn)

    # ----- choosing a turn
    def turns(self):
        return [t for t in self.query(Turn) if t.text]

    def last(self):
        done = self.turns()
        return self.picked if self.picked in done else done[-1] if done else None

    def select(self, turn):
        self.picked = turn
        for t in self.query(Turn):
            t.set_class(t is turn and len(self.query(Turn)) > 1, "picked")
        if self.app.talk is self:
            self.app.about(turn)

    def step(self, way):
        done = list(self.query(Turn))
        if done:
            at = done.index(self.picked) if self.picked in done else len(done) - (way < 0)
            at = max(0, min(len(done) - 1, at + way))
            self.select(done[at])
            self.page.scroll_to_widget(done[at], top=True, animate=False)

    def search(self, q, way):
        """Jump to the next place on this page that has these words."""
        parts = [w for w in self.page.query("MarkdownBlock, Static") if not w.query("MarkdownBlock") and q.lower() in str(getattr(w, "source", "") or w.render()).lower()]
        if not parts:
            self.sought = ""
            return self.app.say(f"Not on this page: {q}")
        self.found = (self.found + way) % len(parts) if q == self.sought else 0
        self.sought = q
        self.query(".found").remove_class("found")
        parts[self.found].add_class("found")
        self.page.scroll_to_widget(parts[self.found], center=True, animate=False)
        self.app.say(f"{self.found + 1} of {len(parts)} for {q}")

    # ----- asking
    def submit(self):
        text = self.box.text.strip()
        app = self.app
        if self.card and text and not text.startswith(":"):
            self.box.put("")
            return self.card.say(text)
        if text.startswith(":") or text.startswith("!") and len(text) > 1:
            self.box.put("")
            return app.command(text[1:] if text[0] == ":" else text)
        if self.session:
            if self.session.over or not self.waiting:          # an early Enter must never answer the next question
                return app.say("Finished. Esc then 1 goes on" if self.session.over else "Still working. It will ask when it needs you.")
            if not text and self.choices and not any(line == "" for _, line in self.choices):
                return
            self.box.put("")
            return self.reply(self.shape(text) if text and self.shape else text)
        if not text and not self.files:
            return
        if self.busy:
            return app.say("Still working. Ctrl-c stops it, or :new for another tab.")
        m = re.match(r"@([\w-]+)\s", text + " ")
        named = m and m[1] in [x["name"] for x in agent.roles()] or re.match(r"/[\w-]+( |$)", text) and text.split()[0][1:] in [s["name"] for s in agent.skills()]
        mode = app.mode if app.mode != "chat" else "ask" if named else "chat"
        for name in re.findall(r"(?:^|\s)@(\S+)", text) if mode == "chat" else []:
            p = (app.folder / name).expanduser()
            if p.is_file():
                try:
                    self.files.append(engine.attach(p))
                except (ValueError, OSError) as e:
                    return app.say(str(e))
        self.box.put("")
        self.ask({"text": text, "files": self.files, "web": self.web, "mode": mode, "folder": str(app.folder), **app.on_})

    def ask(self, req):
        if self.chat is None and not req.get("again"):
            self.page.remove_children()
            self.rename(req["text"])
        if req.get("again"):
            turn = self.query(Turn).last()
            turn.text = ""
            turn.query_one(Markdown).update("")
            turn.query_one(".foot").remove_children()
        else:
            turn = Turn(req["text"], req["files"])
            self.page.mount(turn)
        self.files, self.web, self.cancel = [], "", threading.Event()
        self.select(turn)
        self.app.say("")
        self.app.tabs()
        self.call_after_refresh(self.page.scroll_end, animate=False)
        self.answer(turn, req, self.cancel)

    @work(thread=True)
    def answer(self, turn, req, cancel):
        con, out, thought, drawn = ai.db(), [], [], 0.0
        app = self.app
        call = app.call_from_thread
        low = lambda: self.page.scroll_offset.y >= self.page.max_scroll_y - 3      # noqa: E731

        def down(was):
            if was:
                self.call_after_refresh(self.page.scroll_end, animate=False)

        def draw():
            turn.text, was = "".join(out), low()
            turn.query_one(Markdown).update(plain_math(turn.text))
            down(was)

        def step(e):
            was = low()
            if out and e["state"] == "run":                    # what it said before acting is a remark, not the answer
                turn.query_one(".steps").mount(Static(Text("".join(out).strip()), classes="remark"))
                out.clear()
                draw()
            turn.status("")
            turn.step(e)
            down(was)

        def send(e):
            nonlocal drawn
            if cancel.is_set() and "done" not in e:
                raise ConnectionAbortedError
            if "chat" in e:
                self.chat = e["chat"]
            if "status" in e:
                call(turn.status, e["status"])
            if "sources" in e:
                turn.meta = e
                call(app.about, turn)
            if "context" in e:
                app.context = e["context"]
                call(app.bar)
            if "step" in e:
                call(step, e)
            if "output" in e and getattr(turn, "now", None):
                turn.now.live = (turn.now.live + e["output"])[-6000:]
                if time.time() - drawn > 0.25:
                    drawn = time.time()
                    call(turn.status, e["output"].rstrip()[-160:])
            if "touched" in e:
                call(app.files_soon)
            if "thinking" in e:
                thought.append(e["thinking"])
                if time.time() - drawn > 0.3:
                    drawn = time.time()
                    call(turn.status, "Thinking: " + " ".join("".join(thought).split())[-300:])
            if "text" in e:
                if not out:
                    call(turn.status, "")
                out.append(e["text"])
                if time.time() - drawn > 0.12:
                    drawn = time.time()
                    call(draw)
            if "final" in e and "".join(out).strip() != e["final"].strip():
                out[:] = [e["final"]]
            if "done" in e:
                turn.msg = e["done"]
                call(draw)
                call(turn.finish, e["meta"])
                call(app.about, turn)
        try:
            if req.get("mode", "chat") == "chat":
                engine.answer(con, req | {"chat": self.chat}, send)
            else:
                call(turn.status, "Reading")
                agent.work(con, req | {"chat": self.chat}, send, self.permission(cancel), cancel)
                call(turn.status, "")
            if out:
                call(draw)
            if cancel.is_set():
                call(turn.status, "Stopped here")
        except (Exception, SystemExit) as e:                   # noqa: BLE001  shown to you, the screen stays alive
            call(turn.status, "Stopped here" if cancel.is_set() else str(e) or type(e).__name__)
        finally:
            con.close()
            self.cancel = None
            call(self.ended)

    def ended(self):
        self.app.tabs()
        self.app.bar()
        self.app.refresh_work()
        if self.app.talk is not self or self.app.here is not self:
            self.app.say(f"Finished: {self.name_}")

    def permission(self, cancel):
        """What the agent thread calls when it needs your word. It waits here until you answer or stop it."""
        def ask(title, text, options):
            got, ready = [], threading.Event()
            self.app.call_from_thread(self.open_card, title, text, options, lambda k: (got.append(k), ready.set()))
            while not ready.wait(0.1):
                if cancel.is_set() or not self.is_attached:
                    break
            self.app.call_from_thread(self.close_card, got[0] if got else "stopped")
            return got[0] if got else None
        return ask

    def open_card(self, title, text, options, answer):
        self.card = Card(title, text, options, answer)
        self.page.mount(self.card)
        self.draft = self.box.text if self.box.text.strip() else ""
        self.box.placeholder = "Say what it should do instead, or press Esc and choose"
        self.call_after_refresh(self.page.scroll_end, animate=False)
        app = self.app
        app.tabs()
        app.refresh_work()
        if app.here is self and not self.draft and (app.focused is self.box or app.focused is self.page):
            self.card.focus()
        elif app.here is not self:
            app.bell()
            app.say(f"{self.name_} needs your word: Alt-{app.panes.index(self) + 1}")
        else:
            app.say("It needs your word: Esc, then choose")

    def close_card(self, k):
        if not self.card:
            return
        card, self.card = self.card, None
        label = next((x for x, key in card.options if key == k), f"You said: {k}")
        had = card.has_focus or self.app.focused is None
        turn = self.query(Turn).last()
        if k not in ("y", "a", "p", "stopped"):
            turn.query_one(".steps").mount(Static(Text(f"{card.title_} {label}"), classes="remark"))
        card.remove()
        self.box.placeholder = ""
        self.app.tabs()
        self.app.refresh_work()
        if had or self.app.here is self and self.app.focused is self.page:
            self.box.focus()

    # ----- study and project sessions
    def study(self, args):
        try:
            session = engine.Session(args)
        except ValueError as e:
            return self.app.say(str(e))
        self.end_session()
        self.session, self.first, self.waiting, self.chat = session, " ".join(args), False, None
        self.page.remove_children()
        self.rename(self.first)
        self.box.put("")
        self.box.focus()
        self.watch(session, args)

    def end_session(self):
        if self.session:
            self.session.stop()
        self.session, self.shape = None, None
        self.offer_choices([])
        self.box.placeholder = ""

    def offer_choices(self, choices):
        self.choices = choices
        row = self.query_one(".choices")
        row.remove_children()
        row.mount(*[Choice(label, lambda n=n: self.choose(n), str(n)) for n, (label, _) in enumerate(choices, 1)])
        row.display = bool(choices)

    @work(thread=True)
    def watch(self, s, args):
        seen = None
        while self.session is s:
            over, text = s.over, s.text
            if (over, len(text)) != seen:
                seen = (over, len(text))
                self.app.call_from_thread(self.draw, s, text, over, args)
            if over:
                return
            time.sleep(0.1)

    def draw(self, s, raw, over, args):
        if self.session is not s:
            return
        if over and "Run this once in an Arch terminal" in raw:   # installing asks for your password
            self.end_session()
            self.app.run_ai(*args)
            return self.home()
        new, old = segments(raw), [w for w in self.page.children if hasattr(w, "seg")]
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
        self.waiting = not over and raw.rfind("\x02") <= raw.rfind("\x03") and bool(re.search(r"[:?>] \Z", bare))
        if self.waiting and self.app.note.startswith("Still working"):
            self.app.say("")
        hit = None if over or not self.waiting else next((r for r in REPLIES if re.search(r[0], bare)), None)
        again = {"learn": ["learn", *[a for a in args[1:] if a != "--deeper"]], "do": ["do"]}.get(args[0], args)
        self.shape = hit[3] if hit else None
        self.offer_choices([("Continue", ("\0again", again)), ("Back", "\0back")] if over else hit[1] if hit else [])
        self.box.placeholder = hit[2] if hit else ""
        self.call_after_refresh(self.page.scroll_end, animate=False)
        if over:
            self.app.tabs()

    def reply(self, line):
        if self.session and not self.session.over and self.waiting:
            self.waiting = False
            for part in line.split("\n"):
                self.session.write(part)

    def choose(self, n):
        if n > len(self.choices):
            return
        line = self.choices[n - 1][1]
        if isinstance(line, tuple):
            return self.study(line[1])
        if line == "\0back":
            return self.home()
        if line.startswith("\0edit"):                          # back from Vim: check it, or show it again
            f = re.findall(r"Your file: (.+)", self.session.text)[-1]
            s = self.session
            return self.app.run_in_tab([*editor(), f], Path(f).name, then=lambda _: self.session is s and self.reply(line.partition(":")[2]))
        self.reply(line)
        self.box.focus()


class View(Now, VerticalScroll, can_focus=True):
    """A tab that only shows something: a diff, help, a list."""

    def __init__(self, name, *widgets, **kw):
        super().__init__(*widgets, **kw)
        self.name_ = name

    def title(self):
        return self.name_

    def on_key(self, e):
        if self.pass_on(e):
            return
        self.app.window_key(e) or self.app.scroll_key(e, self)


class MapView(Now, OptionList):
    """What you know, topic by topic. j and k move, the right pane explains, Enter learns it."""
    TONE = {"solid": ("success", 0), "guess": ("success", 0.45), "due": ("warning", 0), "ready": ("primary", 0), "later": ("", 0)}

    def __init__(self, slug=""):
        super().__init__()
        self.slug, self.ids, self.g = slug, [], False

    def title(self):
        return f"map {self.slug}".strip()

    def on_mount(self):
        self.draw()

    def draw(self, keep=None):
        at, mind = atlas.atlas(), atlas.mind(self.app.con)
        look, back = self.app.theme_variables, Shade.parse(self.app.theme_variables.get("background", "#000000"))
        tones = {k: Style(color=Shade.parse(look[v]).blend(back, f).rich_color) if v else Style(dim=True) for k, (v, f) in self.TONE.items()}
        self.clear_options()
        self.ids, rows = [], []

        def row(tid, *parts, off=False):
            self.ids.append(tid)
            rows.append(Option(Text.assemble(*parts, no_wrap=True, overflow="ellipsis"), disabled=off))
        if not self.slug:
            row(None, ("What you know", "bold"), off=True)
            row(None, ("Enter opens a subject. A new one:  :learn NAME", "dim"), off=True)
            row(None, "", off=True)
            for m in sorted(at.maps.values(), key=lambda m: (not study.placed(self.app.con, m.slug), m.name)):
                s, n = mind.summary(m.topics), len(m.topics)
                k = s["solid"] + s["due"]
                if study.placed(self.app.con, m.slug):
                    a, b = round(s["solid"] / n * 24), round(s["due"] / n * 24)
                    row(m.slug, f"{m.name:<34}", ("━" * a, tones["solid"]), ("━" * b, tones["due"]), ("─" * (24 - a - b), "dim"), f"  {k:>2} of {n:<2}", (f"   {s['ready']:>2} ready", tones["ready"]))
                else:
                    row(m.slug, (f"{m.name:<34}", ""), ("─" * 24, "dim"), (f"  {n} topics, not tested", "dim"))
        else:
            m = at.maps[self.slug]
            s = mind.summary(m.topics)
            row(None, (m.name, "bold"), f"   {s['solid'] + s['due']} of {len(m.topics)}", off=True)
            row(None, (study.forecast(self.app.con, mind, m.topics), "dim"), off=True)
            row(None, ("● shown  ", tones["solid"]), ("◍ concluded  ", tones["guess"]), ("◐ fading  ", tones["due"]), ("○ ready  ", tones["ready"]), ("· needs more first", "dim"), off=True)
            nxt, _ = mind.next(m.topics)
            for sec, ts in m.sections.items():
                row(None, "", off=True)
                row(None, (sec, "bold"), (f"   {sum(mind.p(t.id) >= 0.5 for t in ts)} of {len(ts)}", "dim"), off=True)
                for t in ts:
                    k = study.look(self.app.con, mind, t.id)
                    row(t.id, (f"  {study.MARK[k]} ", tones[k]), (t.title, "dim" if k == "later" else "bold" if t.id == nxt else ""), ("   next" if t.id == nxt else "", tones["ready"]))
            keep = keep or nxt
        self.add_options(rows)
        self.highlighted = self.ids.index(keep) if keep and keep in self.ids else next((i for i, x in enumerate(self.ids) if x), None)
        at = self.highlighted or 0
        self.call_after_refresh(lambda: self.scroll_to(y=at - self.size.height // 3, animate=False))      # some of both sides in view
        self.app.tabs()

    def now(self):
        return self.ids[self.highlighted] if self.highlighted is not None and self.highlighted < len(self.ids) else None

    @on(OptionList.OptionHighlighted)
    def moved(self, e):
        e.stop()
        if not (tid := self.now()) or self.app.here is not self:
            return
        out, con, mind = [], self.app.con, atlas.mind(self.app.con)
        if self.slug:
            study.about(con, mind, atlas.atlas().topics[tid], out.append)
            out[0] = out[0].split("\n", 1)[1]              # the pane has the title already
            out[-1] = "\nEnter  learn it now\n+      I know this\n-      I don't, whatever it thinks\ne      change the map\nh      all subjects"
        else:
            m = atlas.atlas().maps[tid]
            out = [m.about, "", *[f"{sum(mind.p(t.id) >= 0.5 for t in ts):>2} of {len(ts):<3} {sec}" for sec, ts in m.sections.items()]]
        self.app.detail(atlas.atlas().topics[tid].title if self.slug else atlas.atlas().maps[tid].name, Static(Text("\n".join(out))))

    @on(OptionList.OptionSelected)
    def chosen(self, e):
        e.stop()
        tid = self.ids[e.option_index]
        if self.slug:
            self.app.command(f"study --topic {tid}")
        elif study.placed(self.app.con, tid):
            self.slug = tid
            self.draw()
        else:
            self.app.command(f"learn {tid}")

    def on_key(self, e):
        if self.pass_on(e) or self.app.window_key(e):
            return
        c, g, self.g = e.character or "", self.g, False
        do = {"j": self.action_cursor_down, "k": self.action_cursor_up, "l": self.action_select, "G": self.action_last}.get(c)
        if e.key in ("ctrl+d", "ctrl+u"):
            do = self.action_page_down if e.key == "ctrl+d" else self.action_page_up
        elif c == "g":
            self.g, do = not g, self.action_first if g else (lambda: None)
        elif c in ("h", "u") or e.key in ("escape", "backspace"):
            do = self.up
        elif c in ("+", "-") and self.slug and self.now():
            do = lambda: self.mark(c)  # noqa: E731
        elif c == "e" and self.slug:
            do = lambda: self.app.open_file(study.own_map(self.slug))  # noqa: E731
        if do:
            e.stop(), e.prevent_default()
            do()

    def mark(self, sign):
        t = self.now()
        atlas.note(self.app.con, t, "said", float(sign == "+"))
        self.draw(t)
        self.app.say("Noted. It comes back once, to make sure" if sign == "+" else "Back on the list of what to learn")

    def up(self):
        if self.slug:
            old, self.slug = self.slug, ""
            self.draw(old)


# ---------- all of it ----------
class Terminal(App):
    ENABLE_COMMAND_PALETTE = False
    AUTO_FOCUS = None
    CSS = """
    Screen { background: $background; }
    #main { height: 1fr; }
    #side { width: 32; background: $background; }
    #detail-pane { height: 1fr; padding: 0 1; } #detail { width: 40; background: $background; }
    .title { height: 1; padding: 0 1; color: $text-muted; }
    .title.active { color: $primary; text-style: bold; }
    #files { height: 1fr; background: transparent; padding: 0 1; scrollbar-size-vertical: 1; }
    #work-pane { height: auto; max-height: 45%; padding-top: 1; } #work { height: auto; max-height: 100%; background: transparent; border: none; padding: 0 1; text-wrap: nowrap; text-overflow: ellipsis; scrollbar-size-vertical: 1; }
    Tree > .tree--cursor { background: $surface; color: $text; text-style: none; } Tree:focus > .tree--cursor { background: $primary 30%; color: $text; text-style: bold; }
    Tree > .tree--highlight-line { background: $surface 50%; } DirectoryTree > .directory-tree--folder { text-style: none; color: $primary; } DirectoryTree > .directory-tree--extension { text-style: none; }
    OptionList > .option-list--option-highlighted { background: $surface; color: $text; text-style: none; } OptionList:focus > .option-list--option-highlighted { background: $primary 30%; text-style: bold; }
    OptionList > .option-list--option-disabled { color: $text-muted; }
    Grip { width: 1; height: 1fr; background: $background; border-left: vkey $surface 50%; } Grip:hover { border-left: vkey $primary; }
    #middle { width: 1fr; background: $background; } #tabs { height: 1; background: $background; } #deck { height: 1fr; background: $surface 24%; }
    Tab { width: auto; max-width: 34; padding: 0 1; color: $text-muted; } Tab:hover { color: $text; } Tab.on { background: $surface 24%; color: $text; text-style: bold; } Tab.asks { color: $warning; }
    #deck > * { display: none; } #deck > .shown { display: block; }
    MapView { background: transparent; border: none; padding: 1 1 1 3; scrollbar-size-vertical: 1; text-wrap: nowrap; text-overflow: ellipsis; } MapView > .option-list--option-disabled { color: $text; }
    Page, View { padding: 1 1 1 3; scrollbar-size-vertical: 1; background: transparent; } Term { background: transparent; padding: 0; }
    .turn { height: auto; margin-bottom: 1; max-width: 106; padding: 0 2 0 1; border-left: blank; } .turn.picked { border-left: outer $primary 60%; }
    .asked { text-style: bold; color: $text; margin-bottom: 1; } .files { color: $success; margin-bottom: 1; } .steps { height: auto; margin-bottom: 1; } .steps.none { margin: 0; } .step { height: 1; color: $text-muted; text-wrap: nowrap; text-overflow: ellipsis; } .step:hover { background: $surface; color: $text; }
    .remark { color: $text-muted; margin: 0 0 1 0; } .status { color: $text-muted; } .answer { background: transparent; padding: 0; margin: 0; }
    .foot { height: 1; margin-bottom: 1; } .foot > Choice { color: $text-muted; }
    .choice { width: auto; height: 1; padding: 0 2 0 0; } .choice:hover { color: $primary; text-style: underline; }
    .choices { height: 1; padding: 0 3; } .suggest { height: auto; max-height: 10; margin: 0 2; background: $surface; border: none; text-wrap: nowrap; text-overflow: ellipsis; }
    .card { height: auto; max-width: 104; margin: 1 0; padding: 1 2; background: $surface; border-left: outer $warning; } .card:focus { border-left: outer $primary; } .card VerticalScroll { height: auto; max-height: 22; } .card .foot { margin: 1 0 0 0; } .card .foot > Choice { color: $text; }
    .source { text-style: bold; } .source:hover { text-style: bold underline; } .note { color: $success; } .correction { color: $secondary; } .library { color: $primary; } .web { color: $warning; } .quote { color: $text-muted; margin-bottom: 1; }
    .ran { background: $surface; padding: 1 2; margin: 1 0; height: auto; } .diff { height: auto; width: auto; } .found { background: $warning 25%; }
    .hello { text-style: bold; margin: 1 0 2 0; } .offer { height: 2; margin-bottom: 1; } .offer:hover { text-style: none; background: $surface; }
    .me { color: $secondary; margin: 1 0; } .head { text-style: bold; color: $primary; margin: 1 0; } .sub { text-style: bold; margin: 1 0 0 0; } .card .sub { margin: 0 0 1 0; } .plain { color: $text; }
    MarkdownH1, MarkdownH2, MarkdownH3 { content-align: left middle; text-style: bold; color: $primary; background: transparent; margin: 1 0; border: none; } MarkdownH3 { color: $text; }
    Composer { height: auto; min-height: 3; max-height: 14; margin: 0 1; border: round $surface-lighten-2; background: transparent; border-title-color: $text-muted; border-subtitle-color: $text-muted; }
    Composer:focus { border: round $primary; } Composer.look:focus { border: round $primary; border-title-color: $primary; } Composer.ask:focus { border: round $success; border-title-color: $success; } Composer.auto:focus { border: round $warning; border-title-color: $warning; } Composer.online:focus { border: round $error; border-title-color: $error; }
    Composer .text-area--cursor { text-style: underline; background: $surface-lighten-2; color: $text; } Composer.normal .text-area--cursor { background: $foreground; color: $background; text-style: none; }
    #bar { height: 1; background: $surface; } Seg { width: auto; padding: 0 1; color: $text-muted; text-wrap: nowrap; text-overflow: ellipsis; } Seg:hover { color: $text; background: $surface-lighten-1; } #s-mode { text-style: bold; background: $primary; color: $background; } #s-mode.insert { background: $success; } #s-mode.program { background: $secondary; } #s-note { width: 1fr; color: $text; }
    #pick { width: 80%; max-width: 100; height: 70%; background: $surface; padding: 1 2; } #pick.wide { width: 92%; max-width: 190; height: 82%; } #pick OptionList { width: 1fr; height: 1fr; border: none; background: $surface; } #pick VerticalScroll { width: 1.3fr; height: 1fr; padding: 0 0 0 2; background: $background; }
    Pick, Line { align: center middle; background: $background 60%; } #pick OptionList { text-wrap: nowrap; text-overflow: ellipsis; } #line { width: 70; height: auto; background: $surface; padding: 1 2; } #menu { width: 32; height: auto; background: $surface; border: none; padding: 1; } Menu { background: transparent; }
    Keys { align: center bottom; background: transparent; } #keys { height: auto; background: $surface; padding: 0 2 1 2; } #keys .title { color: $primary; text-style: bold; padding: 0; margin: 1 0; } .cells { height: auto; layout: grid; grid-size: 5; grid-gutter: 0 2; } .cell { width: 1fr; }
    """
    BINDINGS = [Binding("ctrl+c", "copy_or_stop", "Stop", priority=False), Binding("ctrl+g", "write_in_vim", "Vim"), Binding("f1", "help", "Help"), Binding("ctrl+q", "nothing", "", show=False, priority=False)]

    def __init__(self):
        super().__init__()
        st = ai.state()
        self.on_, self.mode = {"think": False, "teach": False}, st.get("mode", "chat")
        self.note, self.context, self.held, self.panes, self.here, self.talk = "", 0, "", [], None, None
        self.one_at_a_time, self.soon = asyncio.Lock(), None
        self.folder, self.listed, self.zen, self.wide = Path.cwd().resolve(), (0, []), False, {}
        if self.folder == ai.HOME.resolve():
            self.folder = Path.home()

    def compose(self) -> ComposeResult:
        with Horizontal(id="main"):
            with Vertical(id="side"):
                yield Static("", id="files-title", classes="title")
                yield Files(self.folder, id="files")
                with Vertical(id="work-pane"):
                    yield Static("work", id="work-title", classes="title")
                    yield Work(id="work")
            yield Grip("#side", 1)
            with Vertical(id="middle"):
                yield Horizontal(id="tabs")
                yield Vertical(id="deck")
            yield Grip("#detail", -1)
            with Vertical(id="detail"):
                yield Static("details", id="detail-title", classes="title")
                yield Detail(id="detail-pane")
        with Horizontal(id="bar"):
            yield Seg(id="s-mode")
            yield Seg(lambda: self.command("find"), id="s-folder")
            yield Seg(lambda: self.next_mode(), id="s-agent")
            yield Seg(lambda: self.command("stats"), id="s-model")
            yield Seg(id="s-note")
            yield Seg(lambda: self.command("help"), id="s-help")

    def on_mount(self):
        name = ai.state().get("theme", "catppuccin-mocha")
        self.theme = name if name in self.available_themes else "tokyo-night"
        self.con = ai.db()
        self.con.executescript(brain.SCHEMA)
        for pane, w in ai.state().get("panes", {}).items():
            self.query_one(pane).styles.width = max(16, min(w, 90))
        self.query_one("#s-help", Seg).update("? help")
        self.add(Talk())
        self.refresh_files()
        self.set_interval(20, self.refresh_files)

    def on_resize(self, e):
        self.fit(e.size.width)

    def fit(self, width=None):
        """On a narrow screen the side panes step aside, unless you asked for them."""
        width = width or self.size.width
        for pane, need in (("#side", 96), ("#detail", 132)):
            show = not self.zen and self.wide.get(pane, width >= need)
            self.query_one(pane).display = show
        for g in self.query(Grip):
            g.display = self.query_one(g.target).display

    def widen(self, pane, width):
        self.query_one(pane).styles.width = max(16, min(width, self.size.width // 2))

    def watch_theme(self, name):
        """The sixteen named colours follow the theme too: code, diffs and pictures use them."""
        dark, light = ([Color.parse(f"#{x}").triplet for x in row.split()] for row in PALETTES.get(name, PALETTES["catppuccin-mocha"]))
        self.ansi_theme_dark = TerminalTheme((30, 30, 46), (205, 214, 244), dark, light)

    # ----- for the tests and the older names
    @property
    def page(self):
        return self.talk.page

    @property
    def box(self):
        return self.talk.box

    @property
    def session(self):
        return self.talk.session

    @property
    def choices(self):
        return self.talk.choices

    @property
    def cancel(self):
        return self.talk.cancel

    @property
    def web(self):
        return self.talk.web

    def last(self):
        return self.talk.last()

    def submit(self):
        self.talk.submit()

    # ----- tabs
    def add(self, pane):
        pane.add_class("shown")
        self.panes.append(pane)
        self.query_one("#deck").mount(pane)
        self.go(pane)
        return pane

    def go(self, pane):
        if pane not in self.panes:
            return
        self.here = pane
        for p in self.panes:
            p.set_class(p is pane, "shown")
        if isinstance(pane, Talk):
            self.talk = pane
        self.tabs()
        self.call_after_refresh(self.enter, pane)

    def enter(self, pane):
        if self.here is pane and pane.is_attached and len(self.screen_stack) == 1:
            target = pane if not isinstance(pane, Talk) else pane.card or pane.box
            target.focus()
            if isinstance(pane, Talk):
                self.about(pane.last())

    def tabs(self):
        row = self.query_one("#tabs")
        have = {t.pane: t for t in row.query(Tab)}
        for pane, t in have.items():
            if pane not in self.panes:
                t.remove()
        for n, pane in enumerate(self.panes, 1):
            t = have.get(pane)
            if not t:
                t = Tab(pane)
                row.mount(t)
            label = Text(f"{n} {pane.title()}"[:29], no_wrap=True)
            label.append(" ×", style="dim")
            t.update(label)
            t.set_class(pane is self.here, "on")
            t.set_class(pane.title().startswith("!"), "asks")
        self.bar()

    def close(self, pane=None, sure=False):
        pane = pane or self.here
        if isinstance(pane, Talk) and pane.busy and not sure:
            return self.say("It is still working. Ctrl-c stops it.")
        if isinstance(pane, Term) and pane.running and not sure:
            pane.stop()
        if len(self.panes) == 1:
            if isinstance(pane, Talk) and (pane.chat or pane.session):
                return pane.home()                             # closing the last chat gives you the first screen; again quits
            return self.leave()
        at = self.panes.index(pane)
        if isinstance(pane, Talk):
            pane.end_session()
        self.panes.remove(pane)
        pane.remove()
        if self.talk is pane:
            self.talk = next((p for p in self.panes if isinstance(p, Talk)), None) or self.add(Talk())
        if self.here is pane:
            back = getattr(pane, "from_", None)
            self.go(back if back in self.panes else self.panes[max(0, at - 1)])
        self.tabs()

    def leave(self, sure=False):
        busy = [p for p in self.panes if isinstance(p, Talk) and p.busy]
        if busy and not sure:
            return self.say(f"{busy[0].name_} is still working. :qa! quits anyway.")
        for p in self.panes:
            if isinstance(p, Talk):
                if p.cancel:
                    p.cancel.set()
                p.end_session()
        self.exit()

    def run_in_tab(self, cmd, name, cwd=None, then=None, hold=False, env=None):
        """A real program in a tab. With hold, its output stays until you press Enter."""
        if not shutil.which(cmd[0]) and cmd[0] != sys.executable:
            return self.say(f"{cmd[0]} is not installed")
        if hold:
            cmd = ["bash", "-c", '"$@"; code=$?; printf "\\n"; [[ $code = 0 ]] || printf "(it ended with code %s)  " $code; read -rp "Enter closes this tab "', "hold", *cmd]
        t = Program(cmd, cwd=str(cwd or self.folder), env=env)
        t.name_, t.then, t.from_ = name, then, self.here
        t.title = lambda: t.name_
        return self.add(t)

    def run_ai(self, *args, hold=True):
        return self.run_in_tab([sys.executable, str(Path(ai.__file__).resolve()), *args], " ".join(args)[:28], hold=hold)

    def on_term_over(self, e):
        t = e.term
        if t in self.panes:
            self.close(t, sure=True)
            if t.then:
                t.then(e.code)
        if e.code == 127:
            self.say(f"{t.cmd[0]} could not start")
        self.refresh_files()

    def on_term_copied(self, e):
        self.copy_to_clipboard(e.text)

    def in_vim(self, text, then, suffix=".md", name="write"):
        """Edit some text in Vim; `then` gets the new text when you close it."""
        with tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False) as f:
            f.write(text)

        def done(_):
            new = Path(f.name).read_text()
            os.unlink(f.name)
            then(new)
        self.run_in_tab([*editor(), f.name], name, then=done)

    # ----- keys that work everywhere
    def from_terminal(self, e):
        """Inside a program every key is the program's, except the few that take you out."""
        return self.window_key(e, writing=True, program=True)

    def window_key(self, e, writing=False, program=False):
        k = e.key
        used = True
        if k in ("alt+h", "alt+j", "alt+k", "alt+l"):
            self.side_step(k[-1])
        elif re.fullmatch(r"alt\+[1-9]", k):
            n = int(k[-1])
            self.go(self.panes[n - 1]) if n <= len(self.panes) else None
        elif k == "alt+z":
            self.command("zen")
        elif k == "ctrl+backslash":
            self.go(self.talk) if self.here is not self.talk else self.talk.page.focus()
        elif program:
            return False
        elif k == "shift+tab":
            self.next_mode()
        elif writing:
            return False
        elif self.held == "ctrl+w":
            self.held = ""
            c = e.character or k
            if c in "hjkl" or k in ("left", "down", "up", "right"):
                self.side_step({"left": "h", "down": "j", "up": "k", "right": "l"}.get(k, c))
            elif c in ("c", "q"):
                self.close()
            elif c == "o":
                self.command("zen")
            elif c in "<>":
                pane = "#side" if self.query_one("#side").has_focus_within else "#detail"
                self.widen(pane, self.query_one(pane).size.width + (4 if c == ">" else -4))
            elif c == "w" or k == "ctrl+w":
                self.side_step("l" if not self.query_one("#detail").has_focus_within else "h", around=True)
        elif k == "ctrl+w":
            self.held = "ctrl+w"
        elif self.held == "g" and (e.character in ("t", "T")):
            self.held = ""
            self.go(self.panes[(self.panes.index(self.here) + (1 if e.character == "t" else -1)) % len(self.panes)])
        elif k == "space":
            self.leader()
        elif e.character == ":":
            self.go(self.talk)
            self.talk.box.put(":")
            self.talk.box.focus()
        elif e.character == "?":
            self.command("help")
        else:
            return False
        if used:
            e.stop(), e.prevent_default()
        return True

    def scroll_key(self, e, w):
        """The scrolling keys every reading pane shares."""
        k, held, self.held = e.character or e.key, self.held, ""
        half = max(3, w.size.height // 2)
        if k == "g" and held != "g":
            self.held = "g"
        elif k == "g":
            w.scroll_home(animate=False)
        elif k == "G":
            w.scroll_end(animate=False)
        elif k in ("j", "k") or e.key in ("down", "up"):
            w.scroll_relative(y=2 if k == "j" or e.key == "down" else -2, animate=False)
        elif e.key in ("ctrl+d", "ctrl+u", "ctrl+f", "ctrl+b", "pagedown", "pageup"):
            w.scroll_relative(y=half * (1 if e.key in ("ctrl+d", "ctrl+f", "pagedown") else -1) * (1 if e.key in ("ctrl+d", "ctrl+u") else 2), animate=False)
        elif k == "q" and not isinstance(self.here, Talk):
            self.close()
        else:
            return
        e.stop(), e.prevent_default()

    def side_step(self, way, around=False):
        """Focus the pane on that side."""
        side, detail = self.query_one("#side"), self.query_one("#detail")
        files, todo, pane = self.query_one("#files"), self.query_one("#work"), self.query_one("#detail-pane")
        middle = lambda: self.enter(self.here)                 # noqa: E731
        if side.has_focus_within:
            {"l": middle, "j": todo.focus, "k": files.focus}.get(way, lambda: None)()
        elif detail.has_focus_within:
            {"h": middle}.get(way, files.focus if around and side.display else middle if around else lambda: None)()
        elif way == "h" and side.display:
            files.focus()
        elif way == "l" and detail.display:
            pane.focus()
        elif isinstance(self.here, Talk) and way in "jk":
            (self.here.box if way == "j" else self.here.card or self.here.page).focus()

    def leader(self):
        def chosen(do):
            if do and do.endswith(" "):
                self.go(self.talk)
                self.talk.box.put(f":{do}")
                self.talk.box.focus()
            elif do:
                self.command(do)
        self.push_screen(Keys(LEADER), chosen)

    def next_mode(self):
        names = list(MODES)
        self.command(f"mode {names[(names.index(self.mode) + 1) % len(names)]}")

    def action_nothing(self):
        self.say("Quit with :q")

    def action_help(self):
        self.command("help")

    def action_copy_or_stop(self):
        if text := self.screen.get_selected_text():
            self.copy_to_clipboard(text)
            self.screen.clear_selection()
            return self.say("Copied")
        t = self.talk
        if t.cancel:
            t.cancel.set()
        elif t.session:
            t.home()
        else:
            self.say("Quit with :q")

    def action_write_in_vim(self):
        box = self.talk.box
        self.in_vim(box.text, lambda new: (box.put(new.rstrip("\n")), box.focus()), name="message")

    # ----- the bottom line
    def say(self, text):
        self.note = " ".join(str(text).split())
        self.bar()

    def bar(self):
        if not self.is_mounted or not self.talk or not self.talk.is_mounted:
            return
        f, box = self.focused, self.talk.box
        for name, pane in (("#files-title", "#files"), ("#work-title", "#work"), ("#detail-title", "#detail-pane")):
            self.query_one(name).set_class(f is self.query_one(pane), "active")
        program = isinstance(f, Term)
        mode = "PROGRAM" if program else {"insert": "INSERT", "visual": "VISUAL", "lines": "V-LINE"}.get(box.vi.mode, "NORMAL") if f is box else "NORMAL"
        s = self.query_one("#s-mode", Seg)
        s.update(f"{mode:<7}")
        s.set_class(mode == "INSERT", "insert")
        s.set_class(program, "program")
        home = str(self.folder).replace(str(Path.home()), "~", 1)
        self.query_one("#s-folder", Seg).update(Text(home if len(home) < 32 else "…" + home[-30:]))
        self.query_one("#s-agent", Seg).update(MODES[self.mode][0])
        full = f"  {min(99, self.context * 100 // max(1, ai.cfg().get('ctx', 8192)))}% full" if self.context else ""
        self.query_one("#s-model", Seg).update(Text(ai.cfg()["model" if self.mode == "chat" and not self.on_["think"] else "deep"] + full))
        hint = "Ctrl-\\ back to the chat" if program else "" if mode == "INSERT" else "i write  Space menu  : command"
        self.query_one("#s-note", Seg).update(Text(self.note or hint, no_wrap=True, overflow="ellipsis"))
        marks = [{"think": "thinks longer", "teach": "makes you think"}[k] for k, v in self.on_.items() if v] + ([f"will search the web for: {self.talk.web}"] if self.talk.web else []) + [x.split("-", 1)[-1] for x in self.talk.files]
        for m in MODES:
            box.set_class(self.mode == m, m)
        box.set_class(bool(self.talk.web), "online")
        box.border_title = ", ".join([MODES[self.mode][0], *marks])
        box.border_subtitle = "" if box.vi.mode == "insert" else "NORMAL  Enter sends  i writes"

    def on_descendant_focus(self, e):
        self.bar()

    # ----- side panes
    def files_soon(self):
        """An agent may touch fifty files in a second; look once."""
        if self.soon:
            self.soon.stop()
        self.soon = self.set_timer(0.4, self.refresh_files)

    @work(thread=True, exclusive=True, group="files")
    def refresh_files(self, goto=None):
        files = self.query_one("#files", Files)
        try:
            marks = files.marked(self.folder)
        except (OSError, subprocess.SubprocessError):
            marks = {}
        self.listed = (0, [])
        self.call_from_thread(self.show_files, marks, goto)

    async def show_files(self, marks, goto=None):
        files = self.query_one("#files", Files)
        files.marks = marks
        async with self.one_at_a_time:                         # two reloads at once would forget which folders were open
            await files.fresh(goto)
        n = sum(m != "·" for m in marks.values())
        self.query_one("#files-title", Static).update(Text(f"files  {self.folder.name or '/'}" + (f"  {n} changed" if n else ""), no_wrap=True, overflow="ellipsis"))
        self.refresh_work()

    def refresh_work(self):
        rows = []
        going = [p for p in self.panes if isinstance(p, Talk) and (p.busy or p.card)]
        for p in going:
            rows.append(("needs your word" if p.card else "working", p.name_, lambda p=p: self.go(p)))
        rows += [(text, small, cmd[1:]) for text, cmd, small in self.offers()[:6]]
        recent = self.con.execute("SELECT id,title FROM chats ORDER BY ts DESC LIMIT 6").fetchall()
        if recent:
            rows.append(("recent", "", None))
            rows += [(title, "", lambda i=i: self.show_chat(i)) for i, title in recent]
        self.query_one("#work", Work).fill(rows)

    def offers(self):
        """What makes sense to do next: [(text, :command, small)]"""
        c = next((c for c in learn.courses() if not c["finished"] and not c.get("map")), None)
        out = study.attention(self.con) + flow.attention()
        due = self.con.execute("SELECT count(*) FROM cards WHERE reps>0 AND due<=date('now','localtime')").fetchone()[0]
        waiting = len(json.loads(ai.PENDING.read_text())) if ai.PENDING.exists() else 0
        lab = ai.state().get("lab", 0)
        if len(out) < 2:
            out.append(("Get something done", ":do ", "start to finish"))
        if c:
            s, x = learn.where(c)
            out.append((f"{c['name']}: {x['title'] if x else s['title'] if s else ''}", f":learn {c['slug']}", f"{learn.fraction(c):.0%}"))
        if due:
            out.append((f"Review {due} question{'s' * (due > 1)}", ":quiz", "due today"))
        if waiting:
            out.append((f"{waiting} thing{'s' * (waiting > 1)} it noticed about you", ":approve", "keep or drop"))
        st = ai.state()
        if st.get("gpu") and (n := self.con.execute("SELECT count(*) FROM feedback WHERE wanted<>''").fetchone()[0]) - st.get("trained_on", 0) >= 50:
            out.append((f"Fine-tune on {n} answers you approved", ":train", "kept only if it wins"))
        out.append(("Practise Vim", ":vim", "three drills"))
        if study.aim(self.con)[1]:
            out.append(("See what you know", ":map", "topic by topic"))
        if lab < len(ai.LABS):
            out.append((f"See inside the model: {ai.LABS[lab][0]}", f":lab {lab + 1}", "live"))
        return out

    def detail(self, title, *widgets):
        self.query_one("#detail-pane", Detail).show(title, *widgets)

    def about(self, turn):
        """Where the chosen answer came from."""
        if not turn:
            t = Text()
            for k, what in (("Space", "a menu of everything"), (":", "commands"), ("@", "an agent, or a file"), ("/", "a skill"), ("Shift-Tab", "how much it may do"), ("Alt-h", "the files, Alt-l comes back"),
                            ("Alt-z", "only the middle"), ("Esc", "Vim keys, i writes again"), ("F1", "all keys")):
                t.append(f"{k:<10}", style="bold")
                t.append(f"{what}\n", style="dim")
            return self.detail("first keys", Static(t))
        if not turn.meta or turn is not self.talk.picked and self.talk.picked:
            return
        meta, box = turn.meta, []
        for p, what, plus, minus in meta.get("changed") or []:
            c = Choice(f"{agent.short(p, meta.get('folder', '/'))}  {what or f'+{plus} -{minus}'}", lambda p=p: self.show_diff(turn.meta["run"], p))
            box.append(c)
        if box:
            box.append(Static(""))
        for s in meta.get("sources", []):
            name = "Your correction" if s["kind"] == "correction" else s["name"].removeprefix("library: ")
            w = Static(Text(f"{s['n']} {name}"), classes=f"source {s['kind']}")
            w.on_click = lambda e, s=s: self.open_source(s)
            box += [w, Static(Text(" ".join(s["text"].split())[:260]), classes="quote")]
        if meta.get("liked"):
            box.append(Static(f"Shaped by {meta['liked']} answer{'s' * (meta['liked'] > 1)} you approved", classes="source correction"))
        if meta.get("forgot"):
            box.append(Static("Earlier messages no longer fit, so the model did not see them", classes="quote"))
        if meta.get("model"):
            speed = f"{meta['model']} read {meta['read']:,} tokens" + (f" in {meta['read_s']} s" if meta.get("read_s") else "") + f", wrote {meta['wrote']:,}" + (f" at {meta['rate']} a second" if meta.get("rate") else "")
            box.append(Static(speed, classes="quote"))
        self.detail("changed and used" if meta.get("changed") else "built from" if meta.get("sources") else "about this answer", *(box or [Static("Nothing from your notes or library fitted, so this is from the model's memory.", classes="quote")]))

    def open_source(self, s):
        if s["kind"] == "web":
            self.copy_to_clipboard(s["url"])
            return self.say(f"Copied {s['url']}")
        row = self.con.execute("SELECT src FROM chunks WHERE substr(text,1,300)=substr(?,1,300) LIMIT 1", (s["text"],)).fetchone()
        if row and Path(row[0]).is_file():
            line = next((n for n, x in enumerate(Path(row[0]).read_text(errors="replace").splitlines(), 1) if x.strip() and x.strip() in s["text"]), 1)
            return self.open_file(row[0], line)
        self.detail(s["name"], Static(Text(s["text"])))

    # ----- files
    def file_list(self):
        """Every file under this folder, remembered for a while."""
        at, names = self.listed
        if time.time() - at > 30:
            try:
                r = subprocess.run(["rg", "--files", "--hidden", "--no-config", "-g", "!.git", "."], cwd=self.folder, capture_output=True, text=True, errors="replace", timeout=4) if self.folder != Path.home() else \
                    subprocess.run(["rg", "--files", "--no-config", "--max-depth", "4", "."], cwd=self.folder, capture_output=True, text=True, errors="replace", timeout=4)
                names = sorted(x.removeprefix("./") for x in r.stdout.splitlines())[:20000]
            except (OSError, subprocess.SubprocessError):
                names = []
            self.listed = time.time(), names
        return names

    def folders(self, start):
        p = Path(start or "~/").expanduser()
        base, lead = (p, "") if start.endswith("/") or not start else (p.parent, p.name)
        try:
            return [str(x).replace(str(Path.home()), "~", 1) + "/" for x in sorted(base.iterdir()) if x.is_dir() and x.name.startswith(lead) and (lead.startswith(".") or not x.name.startswith("."))][:40]
        except OSError:
            return []

    def glance(self, path, around=0):
        """The start of a file in colour, or the part around a line."""
        from rich.syntax import Syntax
        p = Path(path)
        try:
            if engine.is_image(p):
                if not shutil.which("chafa"):
                    return Text("A picture. chafa shows pictures here: sudo pacman -S chafa")
                art = subprocess.run(["chafa", "-f", "symbols", "--animate", "off", "-s", f"{max(20, self.query_one('#detail').size.width - 4)}x40", str(p)], capture_output=True, text=True, timeout=10).stdout
                return Text.from_ansi(re.sub(r"\x1b\[\?25[lh]", "", art))
            if p.suffix.lower() in (".pdf", ".docx"):
                return Text(ai.read_text(p)[:4000])
            with p.open("rb") as f:
                raw = f.read(200_000)
            if b"\0" in raw[:4000]:
                return Text(f"{p.stat().st_size:,} bytes, not text")
            text, first = raw.decode(errors="replace"), max(1, around - 12)
            part = "\n".join(text.splitlines()[first - 1:first + 120])
            code = Syntax("", Syntax.guess_lexer(str(p), part), theme="ansi_dark").highlight(part)
            code.spans = [Span(x.start, x.end, Style(color=x.style.color, bold=x.style.bold, italic=x.style.italic)) for x in code.spans if isinstance(x.style, Style)]
            code.style, out = "", Text(no_wrap=True)
            for n, line in enumerate(code.split("\n", allow_blank=True), first):
                out.append(f"{n:>4} ", style="bold reverse" if n == around else "dim").append_text(line).append("\n")
            return out
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            return Text(str(e))

    def preview(self, path):
        if self.query_one("#detail").display:
            p = Path(path)
            self.detail(p.name, Static(self.glance(p), classes="diff"))

    def open_file(self, path, line=0):
        p = Path(path).expanduser()
        p = p if p.is_absolute() else self.folder / p
        if p.is_dir():
            return self.command(f"cd {shlex.quote(str(p))}")
        open_ = next((t for t in self.panes if isinstance(t, Term) and getattr(t, "file", None) == str(p)), None)
        if open_:
            return self.go(open_)
        if engine.is_image(p) or p.suffix.lower() in (".pdf", ".docx"):
            self.wide["#detail"] = True
            self.fit()
            return self.preview(p)
        t = self.run_in_tab([*editor(), *([f"+{line}"] if line else []), str(p)], p.name, cwd=p.parent if p.parent.exists() else None)
        if t:
            t.file = str(p)

    def mention(self, p, mode=None):
        self.go(self.talk)
        box, rel = self.talk.box, agent.short(p, self.folder)
        box.put((box.text.rstrip() + " " if box.text.strip() else "") + f"@{rel} ")
        if mode and self.mode == "chat":
            self.command(f"mode {mode}")
        box.focus()

    def file_change(self, title, a, b):
        """Your own rename, move or bin: written down like an agent's, so :undo works the same."""
        j = agent.Journal(title, self.folder)
        bin_ = b is None
        b = b or ai.HOME / "bin-of-agents" / j.id / a.name
        try:
            if os.path.lexists(b):
                return self.say(f"There is already a {b.name}")
            if b.is_relative_to(a):
                return self.say("It cannot go inside itself")
            b.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(a, b)
        except OSError as e:
            return self.say(e.strerror or str(e))
        j.add(op="move", **{"from": str(a), "to": str(b)})
        self.say(f"{a.name} is in the bin. u brings it back" if bin_ else f"Now {agent.short(b, self.folder)}")
        self.refresh_files(None if bin_ else b)

    def new_file(self, p, folder):
        try:
            if folder:
                p.mkdir(parents=True)
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.open("x").close()
                j = agent.Journal(f"new file {p.name}", self.folder)
                j.add(op="file", path=str(p), before=None, after=agent.keep(b""))
        except OSError as e:
            return self.say(e.strerror or str(e))
        self.refresh_files()
        if not folder:
            self.open_file(p)

    def show_diff(self, run=None, path=None):
        run = run or next((t.meta["run"] for t in reversed(self.talk.turns()) if t.meta.get("changed")), None) if self.talk else run
        j = next((j for j in agent.journals() if not run or j["id"] == run), None)
        if not j or not j["done"]:
            return self.say("No agent has changed anything yet")
        a = agent.Agent(self.con, j["folder"])
        a.journal = agent.Journal(j["title"], j["folder"])
        a.journal.done = [e for e in j["done"] if not path or path in (e.get("path"), e.get("to"), e.get("from"))]
        self.add(View("changes", Static(tinted(a.diff()), classes="diff"))).from_ = self.talk

    def show_chat(self, i):
        open_ = next((p for p in self.panes if isinstance(p, Talk) and p.chat == int(i)), None)
        if open_:
            return self.go(open_)
        self.fresh_talk()
        self.call_after_refresh(self.talk.open_chat, i)

    def fresh_talk(self):
        """A chat tab with nothing in it: this one if it is empty, else a new one."""
        t = self.talk
        if t.busy or t.chat or t.session:
            t = self.add(Talk())
        else:
            self.go(t)
        return t

    def find_chats(self, q):
        like = "%" + re.sub(r"([%_\\])", r"\\\1", q) + "%"
        con = ai.db()
        try:
            return con.execute("SELECT DISTINCT c.id,c.title FROM chats c LEFT JOIN msgs m ON m.chat=c.id WHERE c.title LIKE ? ESCAPE '\\' "
                               "OR m.text LIKE ? ESCAPE '\\' ORDER BY c.ts DESC LIMIT 60", (like, like)).fetchall()
        finally:
            con.close()

    def grep(self, q):
        if len(q) < 2:
            return []
        r = subprocess.run(["rg", "--line-number", "--no-heading", "--smart-case", "--no-config", "--max-columns", "160", "--max-count", "30", "--sort", "path", "-e", q, "."], cwd=self.folder, capture_output=True, text=True, errors="replace", timeout=8)
        out = []
        for x in r.stdout.splitlines()[:200]:
            f, line, text = (x.removeprefix("./").split(":", 2) + ["", ""])[:3]
            t = Text(no_wrap=True, overflow="ellipsis")
            t.append(f"{f}:{line} ", style="bold")
            t.append(text.strip(), style="dim")
            out.append((f"{f}:{line}", t))
        return out

    # ----- commands
    def command(self, line):
        """One bad command must never close the screen."""
        try:
            self.obey(line)
        except (Exception, SystemExit) as e:                   # noqa: BLE001
            self.say(str(e) or type(e).__name__)

    def obey(self, line):
        line = line.strip()
        if line.startswith("!"):
            return self.run_in_tab(["bash", "-c", line[1:]], line[:28], hold=True)
        name, _, rest = line.partition(" ")
        rest, talk, sure = rest.strip(), self.talk, name.endswith("!")
        name = SHORT.get(name, name)
        if name.isdigit():
            name, rest = "tab", name
        one = name if name in ALL else next((n for n in ALL if n.startswith(name) and name), "") if sum(n.startswith(name) for n in ALL) == 1 else ""
        name = one or name
        if name == "q":
            self.close(sure=sure)
        elif name == "qa":
            self.leave(sure)
        elif name == "new":
            self.fresh_talk()
        elif name == "tab" and rest.isdigit() and 0 < int(rest) <= len(self.panes):
            self.go(self.panes[int(rest) - 1])
        elif name == "help":
            self.add(View("help", Markdown(help_page(), classes="answer"))).from_ = self.here
        elif name == "chats":
            self.push_screen(Pick("Find a chat", self.find_chats), lambda i: i and self.show_chat(i))
        elif name == "mode":
            if rest not in MODES:
                return self.say(f"One of: {', '.join(MODES)}")
            self.mode = rest
            ai.state(mode=rest)
            self.say(MODES[rest][1])
        elif name == "agents":
            found = agent.roles()
            look = lambda n: Text(next(x["path"].read_text() for x in found if x["name"] == n))      # noqa: E731
            self.push_screen(Pick("Which agent?", lambda q: [(x["name"], Text.assemble((x["name"], "bold"), "  ", (x["description"], "dim"))) for x in found if q in x["name"] + x["description"]], look),
                             lambda n: n and (self.go(talk), talk.box.put(f"@{n} "), talk.box.focus()))
        elif name == "map":
            m = atlas.atlas(fresh=True).find(rest) if rest else None
            if rest and not m:
                return self.say(f"No map called {rest}.  :learn {rest}  draws one")
            self.add(MapView(m.slug if m else "")).from_ = self.here
        elif name == "anki":
            if pile.on() and rest in ("", "review", "status"):
                self.fresh_talk().call_after_refresh(self.talk.study, ["anki", *words(rest)])
            else:
                self.run_ai("anki", *words(rest))
        elif name == "skills":
            found = agent.skills()
            look = lambda n: Text(next(x["path"].read_text() for x in found if x["name"] == n))      # noqa: E731
            self.push_screen(Pick("Which skill?", lambda q: [(x["name"], Text.assemble((x["name"], "bold"), "  ", (x["description"], "dim"))) for x in found if q in x["name"] + x["description"]], look),
                             lambda n: n and (self.go(talk), talk.box.put(f"/{n} "), talk.box.focus()))
        elif name == "skill":
            what, _, more = rest.partition(" ")
            if what == "new" and more:
                self.open_file(agent.new_skill(more))
            elif what == "add" and more:
                self.say("Added: " + ", ".join(agent.add_skill(more)))
            elif what == "learn":
                run = next((t.meta.get("run") for t in reversed(talk.turns()) if t.meta.get("run")), None)
                self.say("Writing down what worked")
                self.background(lambda con: agent.learn_skill(con, run), "A new skill: {0}. Read it before you rely on it.", self.open_file)
            elif what and (agent.SKILLS / what / "SKILL.md").exists():
                self.open_file(agent.SKILLS / what / "SKILL.md")
            else:
                self.say(":skill new NAME, :skill add FOLDER-or-ZIP, :skill learn, or :skill NAME to change one")
        elif name == "undo":
            j = next((j for j in agent.journals() if not j.get("undone")), None)
            if not j:
                return self.say("Nothing to undo")
            said = agent.undo(j)
            self.detail("put back", Static(Text(f"{j['title']}\n\n" + "\n".join(said))))
            left = sum(x.startswith("LEFT") for x in said)
            self.say(f"Put back: {j['title'][:60]}" + (f". {left} left alone, see details" if left else ""))
            self.refresh_files(j["done"][0].get("from") or j["done"][0].get("path"))
        elif name == "diff":
            t = talk.last()
            self.show_diff(t.meta["run"] if t and t.meta.get("changed") else None)
        elif name == "allow":
            now = ai.state().get("folders", [])
            if rest:
                p = Path(rest).expanduser().resolve()
                if not p.is_dir() or p == Path("/"):
                    return self.say(f"No such folder: {rest}" if p != Path("/") else "Not the whole computer. Name a folder.")
                now = [x for x in now if x != str(p)] if str(p) in now else [*now, str(p)]
                ai.state(folders=now)
            self.say("Agents may also work in: " + (", ".join(now) or "nothing else") + ("  (the same command again takes it back)" if now else ""))
        elif name == "why":
            t = next((p for p in reversed(self.panes) if isinstance(p, Term) and p.grid), None)
            if not t:
                return self.say("No terminal tab is open. Start one with :sh")
            self.go(talk)
            talk.ask({"text": f"Explain what went wrong here and what to do about it:\n\n```\n{t.everything(120)[-6000:]}\n```", "files": [], "web": "", "mode": "chat", "folder": str(self.folder), **self.on_}) if not talk.busy else self.say("Still answering")
        elif name == "e":
            if rest:
                f, _, n = rest.partition(":")
                self.open_file(f if n.isdigit() else rest, int(n) if n.isdigit() else 0)
            else:
                self.run_in_tab(editor(), "vim")
        elif name == "find":
            self.push_screen(Pick("Find a file", lambda q: [(x, x) for x in fuzzy(q, self.file_list())], lambda f: self.glance(self.folder / f)), lambda f: f and self.open_file(f))
        elif name == "grep":
            self.push_screen(Pick("Search in files", self.grep, lambda f: self.glance(self.folder / f.rpartition(":")[0], int(f.rpartition(":")[2] or 0)), rest),
                             lambda f: f and self.open_file(f.rpartition(":")[0], int(f.rpartition(":")[2] or 0)))
        elif name == "cd":
            p = (self.folder / Path(words(rest)[0] if rest else "~").expanduser()).resolve()
            if not p.is_dir():
                return self.say(f"No such folder: {rest}")
            self.folder = p
            self.query_one("#files", Files).path = p
            self.refresh_files()
            self.say(f"Working in {p}")
        elif name == "sh":
            self.run_in_tab([os.environ.get("SHELL", "bash")], "shell")
        elif name == "git":
            self.run_in_tab(["lazygit"], "lazygit")
        elif name == "yazi":
            self.run_in_tab(["yazi"], "yazi")
        elif name == "vim":
            self.run_ai("vim", *words(rest))
        elif name in ("files", "details", "zen"):
            if name == "zen":
                self.zen = not self.zen
            else:
                pane = "#side" if name == "files" else "#detail"
                self.zen, self.wide[pane] = False, not self.query_one(pane).display
            self.fit()
        elif name in ("do", "note") and "'" in rest and not rest.startswith("--"):
            self.fresh_talk().call_after_refresh(self.talk.study, [name, rest])
        elif name in ("approve", "review", "code", "leaks", "pull", "doctor", "backup", "restore", "train"):
            self.run_ai(name, *words(rest), hold=name != "code")
        elif name == "library" and rest:
            self.run_ai(name, *words(rest))
        elif name in engine.SESSION_COMMANDS and name != "web":
            self.fresh_talk().call_after_refresh(self.talk.study, [name, *words(rest)])
        elif name == "web":
            if rest == "off":
                talk.web = ""
                return self.say("Web off")
            self.go(talk)
            if not rest:
                talk.box.put(":web " + " ".join(talk.box.text.split()[:12]))
                return self.say("Type the words to send to the internet, then Enter. Only these words leave.")
            talk.web = rest
            self.say("Now ask. The next message will search for exactly those words.")
        elif name in ("think", "teach"):
            self.on_[name] = not self.on_[name]
            self.say({"think": "Think longer: ", "teach": "Make me think first: "}[name] + ("on" if self.on_[name] else "off"))
        elif name == "file":
            talk.files.append(engine.attach(self.folder / Path(rest).expanduser()))
            self.say("Attached to the next message")
        elif name in ("add", "import"):
            p = self.folder / Path(words(rest)[0] if rest else "").expanduser()
            if not rest or not p.exists():
                return self.say(f"No such file: {rest}")
            self.say(f"Reading {p.name}. You can go on working.")
            self.take_in(name, p)
        elif name == "follow":
            if rest:
                online.save_followed([n for n in online.followed() if n != rest] + [rest])
            self.say("Following: " + (", ".join(online.followed()) or "nothing yet"))
        elif name == "memory":
            self.run_in_tab([*editor(), str(ai.MEMORY)], "memory", then=lambda _: ai.commit("memory.md", "memory: edited"))
        elif name == "knowledge":
            n, c = (self.con.execute(f"SELECT count(DISTINCT {col}) FROM chunks WHERE kind=?", (kind,)).fetchone()[0] for col, kind in (("src", "note"), ("id", "correction")))
            books = "\n".join(f"- {b.stem}" for b in sorted(ai.LIBRARY.glob("*.zim"))) or "None yet: `:library add textbooks`"
            names = "\n".join(f"- {Path(s).name}" for s, in self.con.execute("SELECT src FROM chunks WHERE kind='note' GROUP BY src ORDER BY max(id) DESC LIMIT 60"))
            self.add(View("knowledge", Markdown(f"# Knowledge\n\n{n} files and {c} corrections, searched before every answer.\n\n## Library\n\n{books}\n\n## Files, newest first\n\n{names or 'None yet: `:add path`'}", classes="answer")))
        elif name == "theme":
            if rest in self.available_themes:
                self.theme = rest
                ai.state(theme=rest)
                return self.say(f"Theme {rest}")
            self.push_screen(Pick("Which colours?", lambda q: [(t, t) for t in sorted(self.available_themes) if q in t]), lambda t: t and self.command(f"theme {t}"))
        elif name in ("rename", "delete") and talk.chat:
            if name == "rename" and rest:
                self.con.execute("UPDATE chats SET title=? WHERE id=?", (rest[:100], talk.chat))
                talk.rename(rest)
                self.say("Renamed")
            elif name == "delete" and rest != "yes":
                return self.say("This cannot be undone. To go ahead:  :delete yes")
            elif name == "delete":
                self.con.execute("DELETE FROM msgs WHERE chat=?", (talk.chat,))
                self.con.execute("DELETE FROM chats WHERE id=?", (talk.chat,))
                talk.home()
                self.say("Deleted")
            self.con.commit()
            self.refresh_work()
        elif name in ALL and ALL[name][0] == "This answer" or name == "fix":
            turn = talk.last()
            if not turn:
                return self.say("No answer here yet")
            self.on_answer(name, rest, turn)
        else:
            self.say(f"No command :{name}. See :help")

    def on_answer(self, name, rest, turn):
        found, talk = blocks(turn.text), self.talk
        if name in ("good", "bad"):
            self.judge(turn, name)
        elif name == "rewrite":
            def done(wanted):
                if wanted.strip() and wanted.strip() != turn.text.strip():
                    self.judge(turn, "better", wanted)
                else:
                    self.say("Unchanged, so nothing was saved")
            self.in_vim(turn.text, done, name="rewrite")
        elif name == "fix":
            if not rest:
                talk.box.put(":fix ")
                return talk.box.focus()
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
            md = "\n\n".join(f"# {t.question}\n\n{t.text}" for t in talk.query(Turn))
            self.in_vim(md, lambda _: None, name="chat in Vim")
        elif name == "retry" and not talk.busy:
            if turn.meta.get("run"):
                return self.say("That was an agent. Undo what it did with :undo, then ask again.")
            talk.ask({"text": turn.question, "files": [], "again": True, "web": talk.web, "mode": "chat", **self.on_})

    @work(thread=True)
    def background(self, fn, message, then=None):
        con = ai.db()
        try:
            got = fn(con)
            con.commit()
            self.call_from_thread(self.say, message.format(got.parent.name if isinstance(got, Path) else got))
            if then:
                self.call_from_thread(then, got)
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
            r = engine.run(con, {"lang": lang, "code": code, "chat": self.talk.chat})
            t = Text(r["output"].rstrip() or "It finished and printed nothing.")
            for f in r["files"]:
                t.append(f"\n\n{f}", style="bold")
                if engine.is_image(Path(f)) and shutil.which("chafa"):
                    t.append("\n")
                    t.append_text(self.glance(f))
            self.call_from_thread(self.ran, turn, t)
        except (Exception, SystemExit) as e:                   # noqa: BLE001
            self.call_from_thread(self.say, f"Could not run it: {e}")
        finally:
            con.close()

    def ran(self, turn, text):
        turn.mount(Static(text, classes="ran"))
        self.say("Done")
        self.call_after_refresh(self.talk.page.scroll_end, animate=False)


def alt_digits():
    """Textual reads Alt-2 as the sign a Mac would type. Here it means Alt-2, and a typed pound sign stays one."""
    try:
        from types import SimpleNamespace
        from textual._ansi_sequences import ANSI_SEQUENCES_KEYS
        for n in "123456789":
            ANSI_SEQUENCES_KEYS[f"\x1b{n}"] = (SimpleNamespace(value=f"alt+{n}"),)
    except ImportError:
        pass                                                   # gt and gT still go through the tabs


def main():
    alt_digits()
    Terminal().run()
