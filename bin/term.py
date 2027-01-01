"""A pane that runs a real program: Vim, a shell, lazygit, yazi.

The program believes it has a terminal of its own (a "pty"). What it prints is drawn onto a
grid by pyte, and this widget paints that grid. Your keys and mouse travel the other way.
"""
import array
import asyncio
import collections
import copy
import errno
import fcntl
import itertools
import os
import pty
import re
import shutil
import subprocess
import termios

import pyte
from rich.segment import Segment
from rich.style import Style
from textual import events
from textual.message import Message
from textual.selection import Selection
from textual.strip import Strip
from textual.widget import Widget

NAMES = ("black", "red", "green", "brown", "blue", "magenta", "cyan", "white")
PALETTES = {
    "catppuccin-mocha": ("45475a f38ba8 a6e3a1 f9e2af 89b4fa f5c2e7 94e2d5 bac2de", "585b70 f38ba8 a6e3a1 f9e2af 89b4fa f5c2e7 94e2d5 a6adc8"),
    "tokyo-night": ("15161e f7768e 9ece6a e0af68 7aa2f7 bb9af7 7dcfff a9b1d6", "414868 f7768e 9ece6a e0af68 7aa2f7 bb9af7 7dcfff c0caf5"),
}
KEYS = {"up": "A", "down": "B", "right": "C", "left": "D", "home": "H", "end": "F"}
TILDE = {"insert": 2, "delete": 3, "pageup": 5, "pagedown": 6, "f5": 15, "f6": 17, "f7": 18, "f8": 19, "f9": 20, "f10": 21, "f11": 23, "f12": 24}
PLAIN = {"enter": "\r", "escape": "\x1b", "tab": "\t", "shift+tab": "\x1b[Z", "backspace": "\x7f", "ctrl+backspace": "\x17", "ctrl+@": "\0", "ctrl+space": "\0",
         "ctrl+backslash": "\x1c", "ctrl+right_square_bracket": "\x1d", "ctrl+circumflex_accent": "\x1e", "ctrl+underscore": "\x1f", "ctrl+slash": "\x1f", "shift+enter": "\r", "ctrl+enter": "\r"}
# What pyte does not know, taken out before it sees it: strings for the terminal itself, private replies, cursor shapes, coloured underlines.
SPECIAL = re.compile(rb"\x1bP.*?\x1b\\|\x1b\](?P<osc>[^\x07\x1b]*)(?:\x07|\x1b\\)|\x1b\[(?P<private>[<>=][0-9;]*[ -/]*[@-~])|\x1b\[\?[0-9;]*(?:\$p|[um])"
                     rb"|\x1b\[(?P<shape>[0-9]*) q|\x1b\[[0-9;]*t|\x1b\[(?P<sgr>[0-9;:]*(?::|58)[0-9;:]*)m", re.S)
HALF = re.compile(rb"\x1b(?:|P[^\x1b]*\x1b?|\][^\x07\x1b]*\x1b?|\[[0-9;:<>=?]*[ -/]*)$", re.S)


def plain_sgr(codes):
    """Colons and underline colours, rewritten the older way."""
    out, parts = [], codes.replace(b"4:0", b"24").split(b";")
    i = 0
    while i < len(parts):
        p = parts[i].split(b":")
        if p[0] == b"58":                                      # the colour of an underline: not drawn here
            i += 1 if len(p) > 1 else {b"2": 5, b"5": 3}.get(parts[i + 1] if i + 1 < len(parts) else b"", 1)
            continue
        if p[0] in (b"38", b"48") and len(p) > 1:
            out += [p[0], p[1], *[x for x in p[2:] if x][-(3 if p[1] == b"2" else 1):]]
        else:
            out.append(p[0])
        i += 1
    return b";".join(out)


class Stream(pyte.ByteStream):
    csi = pyte.ByteStream.csi | {"S": "scroll_up", "T": "scroll_down", "b": "repeat"}
    events = frozenset(itertools.chain(pyte.ByteStream.events, ("scroll_up", "scroll_down", "repeat")))


class Grid(pyte.Screen):
    """pyte's screen, plus what full-screen programs also use."""

    def __init__(self, columns, lines, reply):
        self.reply, self.main, self.drawn = reply, None, " "
        self.past = collections.deque(maxlen=4000)             # lines that scrolled off the top
        super().__init__(columns, lines)

    def write_process_input(self, data):
        self.reply(data)

    def set_mode(self, *modes, **kw):
        if kw.get("private") and {47, 1047, 1049} & set(modes) and self.main is None:
            self.main = self.buffer, copy.copy(self.cursor), self.margins
            self.buffer = collections.defaultdict(self.main[0].default_factory)
            self.margins = None
            self.dirty.update(range(self.lines))
        super().set_mode(*modes, **kw)

    def reset_mode(self, *modes, **kw):
        super().reset_mode(*modes, **kw)
        if kw.get("private") and {47, 1047, 1049} & set(modes) and self.main:
            self.buffer, self.cursor, self.margins = self.main
            self.main = None
            self.cursor.y, self.cursor.x = min(self.cursor.y, self.lines - 1), min(self.cursor.x, self.columns - 1)
            self.dirty.update(range(self.lines))

    def on(self, mode):
        return mode << 5 in self.mode

    def tint(self, rows):
        """Cleared cells keep the current background; pyte only does that where text had been."""
        if self.cursor.attrs.bg != "default":
            for y in rows:
                line = self.buffer[y]
                for x in range(self.columns):
                    line.setdefault(x, self.cursor.attrs)

    def index(self):
        if self.main is None and not self.margins and self.cursor.y == self.lines - 1:
            self.past.append(dict(self.buffer[0]))
        super().index()
        self.tint([self.cursor.y] if self.cursor.y == (self.margins or (0, self.lines - 1))[1] else [])

    def reverse_index(self):
        super().reverse_index()
        self.tint([self.cursor.y] if self.cursor.y == (self.margins or (0, self.lines - 1))[0] else [])

    def erase_in_display(self, how=0, *a, **kw):
        super().erase_in_display(how, *a, **kw)
        self.tint({0: range(self.cursor.y + 1, self.lines), 1: range(self.cursor.y)}.get(how, range(self.lines)))

    def insert_lines(self, n=None):
        super().insert_lines(n)
        self.tint(range(self.cursor.y, self.lines))

    def delete_lines(self, n=None):
        super().delete_lines(n)
        self.tint(range(self.cursor.y, self.lines))

    def draw(self, data):
        self.drawn = data[-1:] or self.drawn
        super().draw(data)

    def repeat(self, n=None):
        self.draw(self.drawn * (n or 1))

    def scroll_up(self, n=None):
        top, bottom = self.margins or (0, self.lines - 1)
        y, self.cursor.y = self.cursor.y, bottom
        for _ in range(min(n or 1, bottom - top + 1)):
            self.index()
        self.cursor.y = y

    def scroll_down(self, n=None):
        top, bottom = self.margins or (0, self.lines - 1)
        y, self.cursor.y = self.cursor.y, top
        for _ in range(min(n or 1, bottom - top + 1)):
            self.reverse_index()
        self.cursor.y = y


class Term(Widget, can_focus=True):
    DEFAULT_CSS = "Term { height: 1fr; width: 1fr; }"

    class Over(Message):
        def __init__(self, term, code):
            super().__init__()
            self.term, self.code = term, code

    class Copied(Message):
        def __init__(self, text):
            super().__init__()
            self.text = text

    def __init__(self, cmd, cwd=None, env=None, **kw):
        super().__init__(**kw)
        self.cmd, self.cwd, self.env = list(cmd), cwd, env or {}
        self.fd = self.p = self.grid = None
        self.half, self.shape, self.back, self.late, self.strips, self.held = b"", 0, 0, False, {}, None

    # ----- the program
    def on_mount(self):
        self.call_after_refresh(self.start)

    def start(self):
        if self.p or not self.is_attached:
            return
        w, h = max(self.size.width, 20), max(self.size.height, 5)
        self.grid = Grid(w, h, self.send)
        self.stream = Stream(self.grid)
        self.fd, child = pty.openpty()
        self.window(w, h)
        env = {k: v for k, v in os.environ.items() if k not in ("LINES", "COLUMNS", "TERM_PROGRAM", "VTE_VERSION", "KITTY_WINDOW_ID")}
        # setsid -c gives the program its own controlling terminal, so Ctrl-C reaches it and not us.
        lead = ["setsid", "-c"] if shutil.which("setsid") else []
        try:
            self.p = subprocess.Popen([*lead, *self.cmd], stdin=child, stdout=child, stderr=child, cwd=self.cwd,
                                      env=env | {"TERM": "xterm-256color", "COLORTERM": "truecolor", "AI_PANE": "1"} | self.env)
        except OSError as e:
            os.close(self.fd)
            self.fd = None
            self.app.say(f"Could not start {self.cmd[0]}: {e.strerror}")
            self.post_message(self.Over(self, 127))
            return
        finally:
            os.close(child)
        os.set_blocking(self.fd, False)
        asyncio.get_running_loop().add_reader(self.fd, self.read)

    def window(self, w, h):
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, array.array("H", [h, w, 0, 0]))

    def read(self):
        try:
            data = os.read(self.fd, 32768)
        except OSError as e:
            if e.errno == errno.EAGAIN:
                return
            data = b""
        if not data:
            return self.end()
        self.feed(data)

    def feed(self, data):
        data = self.half + data
        cut = HALF.search(data[-4096:])
        self.half = b""
        if cut and len(cut[0]) < 4096:
            data, self.half = data[:len(data) - len(cut[0])], cut[0]
        try:
            self.stream.feed(SPECIAL.sub(self.special, data))
        except (TypeError, ValueError, IndexError):            # a sequence nobody here knows: skip it, keep the program
            self.stream = Stream(self.grid)
        self.back = 0
        if not self.late:                                      # paint at most 40 times a second, however much arrives
            self.late = True
            self.set_timer(0.025, self.paint)

    def special(self, m):
        if (osc := m["osc"]) is not None:
            kind, _, text = osc.partition(b";")
            if kind in (b"10", b"11") and text == b"?":
                c = (self.styles.base.color if kind == b"10" else self.background_colors[1])
                self.send(f"\x1b]{kind.decode()};rgb:{c.r:02x}{c.r:02x}/{c.g:02x}{c.g:02x}/{c.b:02x}{c.b:02x}\x1b\\")
            elif kind == b"52" and not text.endswith(b"?"):    # the program copies: Vim's "+y, lazygit
                import base64
                try:
                    self.post_message(self.Copied(base64.b64decode(text.rpartition(b";")[2]).decode(errors="replace")))
                except ValueError:
                    pass
        elif m["private"] == b">c" or m["private"] == b">0c":
            self.send("\x1b[>41;300;0c")
        elif m["shape"] is not None:
            self.shape = int(m["shape"] or 0)
        elif m["sgr"] is not None:
            return b"\x1b[" + plain_sgr(m["sgr"]) + b"m"
        return b""

    def paint(self):
        self.late = False
        if self.grid:
            for y in self.grid.dirty:
                self.strips.pop(y, None)
            self.grid.dirty.clear()
            self.refresh()

    def send(self, text):
        if self.fd is not None:
            data = text.encode() if isinstance(text, str) else text
            try:
                while data:
                    data = data[os.write(self.fd, data[:4096]):]
            except BlockingIOError:                            # it is not reading; keep the rest for later
                self.set_timer(0.05, lambda d=data: self.send(d))
            except OSError:
                pass

    def end(self):
        if self.fd is None:
            return
        asyncio.get_running_loop().remove_reader(self.fd)
        os.close(self.fd)
        self.fd = None
        self.run_worker(self.reap, thread=True, exit_on_error=False)

    def reap(self):
        try:
            code = self.p.wait(5)
        except subprocess.TimeoutExpired:
            code = -1
        self.app.call_from_thread(self.post_message, self.Over(self, code))

    @property
    def running(self):
        return self.p is not None and self.p.poll() is None

    def stop(self):
        if self.running:
            self.p.terminate()

    def on_unmount(self):
        if self.fd is not None:
            asyncio.get_running_loop().remove_reader(self.fd)
            os.close(self.fd)                                  # it gets "hangup", like a closed window
            self.fd = None

    def on_resize(self, e):
        if self.fd is not None and e.size.width > 1 and e.size.height > 1 and (e.size.width, e.size.height) != (self.grid.columns, self.grid.lines):
            self.grid.resize(e.size.height, e.size.width)
            self.grid.dirty.update(range(self.grid.lines))
            self.strips.clear()
            self.window(e.size.width, e.size.height)

    # ----- drawing
    def colours(self):
        dark, light = PALETTES.get(self.app.theme, PALETTES["catppuccin-mocha"])
        return dict(zip(NAMES, dark.split())) | dict(zip((f"bright{n}" for n in NAMES), light.split())) | {"bfightmagenta": light.split()[5]}

    def notify_style_update(self):
        self.strips.clear()
        super().notify_style_update()

    def row(self, y):
        g = self.grid
        if self.back:
            n = len(g.past) - self.back + y
            return g.past[n] if 0 <= n < len(g.past) else g.buffer[n - len(g.past)] if n >= len(g.past) else {}
        return g.buffer[y]

    def render_line(self, y):
        base = self.rich_style
        if not self.grid or y >= self.grid.lines:
            return Strip.blank(self.size.width, base)
        cursor = y == self.grid.cursor.y and not self.back and not self.grid.cursor.hidden and self.fd is not None
        span = self.text_selection.get_span(y) if self.text_selection else None
        if not cursor and not self.back and span is None and y in self.strips:
            return self.strips[y]
        names, row, blank = self.colours(), self.row(y), self.grid.default_char
        fg0, bg0 = base.color, base.bgcolor
        out, run, last = [], [], None
        for x in range(self.grid.columns):
            c = row.get(x, blank)
            if c.data == "":                                   # the second half of a wide character
                continue
            look = c[1:]
            here = cursor and x == min(self.grid.cursor.x, self.grid.columns - 1)
            if span and span[0] <= x and (span[1] == -1 or x < span[1]):
                here = "picked"
            if (look, here) != last:
                if run:
                    out.append(Segment("".join(run), style))   # noqa: F821  set on the first pass
                run, last = [], (look, here)
                fg = f"#{names.get(c.fg, c.fg)}" if c.fg != "default" else fg0
                bg = f"#{names.get(c.bg, c.bg)}" if c.bg != "default" else bg0
                if c.reverse:
                    fg, bg = bg, fg
                if here == "picked":
                    bg = self.app.theme_variables.get("surface-lighten-2", "#585b70")
                elif here:
                    if not self.has_focus or self.shape in (3, 4, 5, 6):
                        bg = self.app.theme_variables.get("primary-darken-2" if self.has_focus else "surface-lighten-2", "#585b70")
                    else:
                        fg, bg = bg, fg
                style = Style(color=fg, bgcolor=bg, bold=c.bold or None, italic=c.italics or None, underline=c.underscore or None, strike=c.strikethrough or None)
            run.append(c.data)
        if run:
            out.append(Segment("".join(run), style))
        strip = Strip(out).adjust_cell_length(self.size.width, base).apply_offsets(0, y)
        if not cursor and not self.back and span is None:
            self.strips[y] = strip
        return strip

    def get_selection(self, selection: Selection):
        text = "\n".join("".join(self.row(y).get(x, self.grid.default_char).data for x in range(self.grid.columns)).rstrip() for y in range(self.grid.lines))
        return selection.extract(text), "\n"

    def selection_updated(self, selection):
        self.strips.clear()
        self.refresh()

    def text(self):
        """What is on the screen now, for tests and for asking about it."""
        return "\n".join(line.rstrip() for line in self.grid.display) if self.grid else ""

    def everything(self, lines=200):
        """The screen and what scrolled away above it."""
        g = self.grid
        rows = [*list(g.past)[-lines:], *(g.buffer[y] for y in range(g.lines))]
        return "\n".join("".join(r.get(x, g.default_char).data for x in range(g.columns)).rstrip() for r in rows).strip("\n")

    # ----- keys and mouse
    def encode(self, e):
        key = e.key
        if key in PLAIN:
            return PLAIN[key]
        *mods, name = key.split("+") if key != "+" else ["+"]
        code = 1 + ("shift" in mods) + 2 * ("alt" in mods) + 4 * ("ctrl" in mods)
        if name in KEYS:
            return f"\x1b[1;{code}{KEYS[name]}" if code > 1 else ("\x1bO" if self.grid.on(1) else "\x1b[") + KEYS[name]
        if name in TILDE:
            return f"\x1b[{TILDE[name]};{code}~" if code > 1 else f"\x1b[{TILDE[name]}~"
        if name in ("f1", "f2", "f3", "f4"):
            return "\x1bO" + "PQRS"[int(name[1]) - 1]
        if "ctrl" in mods and len(name) == 1 and name.isalpha():
            return ("\x1b" if "alt" in mods else "") + chr(ord(name.lower()) & 31)
        if "alt" in mods:
            tail = PLAIN.get(name) or (e.character if e.character else name if len(name) == 1 else "")
            return "\x1b" + tail if tail else ""
        return e.character or ""

    def on_key(self, e: events.Key):
        if self.fd is None or self.app.from_terminal(e):       # the few keys that belong to the window around it
            return
        e.stop(), e.prevent_default()
        self.back = 0
        if data := self.encode(e):
            self.send(data)

    def on_paste(self, e: events.Paste):
        e.stop(), e.prevent_default()
        text = e.text.replace("\r\n", "\r").replace("\n", "\r")
        self.send(f"\x1b[200~{text}\x1b[201~" if self.grid and self.grid.on(2004) else text)

    def mouse(self, e, button, up=False):
        """Tell the program about the mouse, if it asked to know."""
        g = self.grid
        if self.fd is None or e.shift or not (g.on(1000) or g.on(1002) or g.on(1003)):
            return False
        e.stop(), e.prevent_default()
        x, y = int(e.x) + 1, int(e.y) + 1
        button += 8 * e.meta + 16 * e.ctrl
        if g.on(1006):
            self.send(f"\x1b[<{button};{x};{y}{'m' if up else 'M'}")
        elif x < 224 and y < 224:
            self.send(b"\x1b[M" + bytes([32 + (3 if up else button), 32 + x, 32 + y]))
        return True

    def on_mouse_down(self, e):
        self.focus()
        if self.mouse(e, e.button - 1):
            self.held = e.button - 1
            self.capture_mouse()

    def on_mouse_up(self, e):
        if self.held is not None:
            self.mouse(e, self.held, up=True)
            self.held = None
            self.release_mouse()

    def on_mouse_move(self, e):
        if self.held is not None and (self.grid.on(1002) or self.grid.on(1003)):
            self.mouse(e, 32 + self.held)

    def wheel(self, e, up):
        if not self.grid or self.mouse(e, 64 if up else 65):
            return
        e.stop(), e.prevent_default()
        if self.grid.main:                                     # a pager without mouse support: arrow keys instead
            return self.send((("\x1bO" if self.grid.on(1) else "\x1b[") + ("A" if up else "B")) * 3)
        self.back = max(0, min(len(self.grid.past), self.back + (3 if up else -3)))
        self.strips.clear()
        self.refresh()

    def on_mouse_scroll_up(self, e):
        self.wheel(e, True)

    def on_mouse_scroll_down(self, e):
        self.wheel(e, False)
