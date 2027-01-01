"""ai doctor, ai backup, ai restore, ai note: looking after the setup."""
import datetime as dt
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import zlib
import tempfile
import time
import urllib.request
from pathlib import Path

import agent
import ai
import atlas
import pile
import study

SKIP = {"scratch", "overnight", "undo", "bin-of-agents", "__pycache__", "tutor.db", "tutor.db-wal", "tutor.db-shm"}


def out(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


# ---------- is everything working? ----------
def cmd_doctor(con, a):
    """Tests each part by using it. Holds nothing private, so you can paste it when asking for help."""
    bad = []

    def line(good, text, fix=""):
        print(f"  {'ok  ' if good else 'FIX ' if good is False else 'note'} {text}" + (f"\n         {fix}" if fix and not good else ""))
        if good is False:
            bad.append(text)

    print("SYSTEM")
    mem = {k: int(v) / 1048576 for k, v in re.findall(r"^(\w+): +(\d+)", Path("/proc/meminfo").read_text(), re.M)}
    free = shutil.disk_usage(ai.HOME).free / 1e9
    print(f"  Python {out('python3', '-V').split()[-1]}, {mem['MemTotal']:.0f} GB RAM ({mem['MemAvailable']:.0f} free), {os.cpu_count()} threads, kernel {os.uname().release[:24]}")
    line(free > 5, f"{free:.0f} GB disk free", "Remove a model you do not use: ollama rm NAME")
    line(os.geteuid() != 0 or None, "running as a normal user", "You are root. It works, but one wrong command has no safety net.")
    line(shutil.which("ai") is not None, "the ai command is on your PATH", "Open a new terminal, or run: source ~/.bashrc")

    print("MODEL")
    c, up = ai.cfg(), ""
    try:
        up = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(ai.URL + "/api/version", timeout=5).read().decode()
    except OSError:
        pass
    line(bool(up), f"Ollama answers {re.sub(r'[^0-9.]', '', up)}", "sudo systemctl restart ollama     then: journalctl -u ollama -n 30")
    if up:
        for role, m in {"everyday": c["model"], "strong": c["deep"]}.items():
            try:
                ai.chat([{"role": "user", "content": "Count from 1 to 40 in words."}], model=m, options={"num_predict": 80})
                rate = ai.speed()[3]
                line(True if rate >= 5 else None, f"{role} model {m}: {rate:.1f} tokens a second", "Slow. For a smaller one, set \"model\" to qwen3.5:4b in ~/learn/config.json")
            except SystemExit as e:
                line(False, f"{role} model {m}: {str(e)[:120]}", f"ai pull {m}")
        try:
            with ai.post("/api/chat", {"model": c["deep"], "stream": False, "think": False, "options": {"temperature": 0, "num_predict": 200}, "tools": agent.offer(["read", "list"]),
                                       "messages": [{"role": "user", "content": "Read the file notes.txt"}]}) as r:
                used = json.loads(r.read().splitlines()[0]).get("message", {}).get("tool_calls")
            line(bool(used) or None, "the strong model knows how to use tools, so agents work", "It answered in words instead of using a tool. Agents will be clumsy; a larger model does better.")
        except (SystemExit, ValueError) as e:
            line(None, f"tools: {str(e)[:120]}", "agents need a model that supports tools, such as qwen3.5:4b")
        try:
            line(len(ai.embed(["test"])[0]) > 10, f"search model {c['embed']}")
        except SystemExit:
            line(False, f"search model {c['embed']}", f"ai pull {c['embed']}")

    print("SAFETY")
    with tempfile.TemporaryDirectory(dir=ai.HOME) as d:
        d = Path(d)
        r = ai.in_sandbox(d, ["bash", "-c", "echo in > f; echo x > /etc/ai-test; ls ~/learn; (: </dev/tcp/1.1.1.1/443) && echo NET"], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        line((d / "f").exists(), "the sandbox runs programs", f"sudo pacman -S bubblewrap socat     {r.stderr.strip()[:120]}")
        line("NET" not in r.stdout and "notes" not in r.stdout and not Path("/etc/ai-test").exists(), "and keeps them away from the network, your files and the system")
    line(shutil.which("pi") is not None or Path("/opt/pi/node_modules/.bin/pi").exists(), "the coding agent is installed", "run the installer again")
    line(None, "for the full privacy test: ai leaks")

    print("TOOLS")
    line(all(importlib.util.find_spec(x) for x in ("textual", "pyte")), "the full screen", "sudo pacman -S python-textual python-pyte")
    line(bool(agent.roles() and agent.skills()), f"{len(agent.roles())} agents, {len(agent.skills())} skills", "Run the installer again; it puts back the ones that are missing")
    lack = [t for t in ("vim", "zellij", "yazi", "lazygit", "fzf", "rg", "bat", "zoxide", "git", "chafa", "pandoc", "pdftotext") if not shutil.which(t)]
    line(not lack or None, "terminal tools" + (f", but not: {' '.join(lack)}" if lack else ""), "sudo pacman -S NAME for the ones you want")
    line(Path.home().joinpath(".vim/plugin/ai.vim").exists() or None, "ai inside Vim", "run the installer again")

    print("LEARNING")
    n = {k: con.execute(q).fetchone()[0] for k, q in {"notes": "SELECT count(DISTINCT src) FROM chunks WHERE kind='note'", "cards": "SELECT count(*) FROM cards",
                                                      "fixes": "SELECT count(*) FROM chunks WHERE kind='correction'"}.items()}
    print(f"  {n['notes']} files, {n['cards']} questions, {n['fixes']} corrections, {len(list(ai.LIBRARY.glob('*.zim')))} library books")
    line(con.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "its memory file is sound", "ai restore")
    at, tested = atlas.atlas(), 0
    tested = sum(study.placed(con, s) for s in at.maps)
    line(not at.trouble, f"{len(at.maps)} maps with {len(at.topics)} topics, {tested} tested", "; ".join(at.trouble)[:300])
    if not tested:
        line(None, "it does not know yet what you know", "ai study")
    if pile.on():
        try:
            n = pile.call("start", path=str(pile.COL))["cards"] if pile.box() else 0
            line(True, f"Anki: {n} cards" + (", phone connected" if pile.PHONE.exists() else ""))
        except pile.Trouble as e:
            line(False, f"Anki: {e}", "close Anki in the other window, then run ai doctor again")
        pile.done()
    else:
        line(None, "Anki is not set up", "ai anki")
    timer = out("systemctl", "is-active", "ai-nightly.timer")
    night = ai.state().get("nightly")
    line(timer == "active", "the nightly job is on", "sudo systemctl enable --now ai-nightly.timer")
    if not night:
        line(None, "the nightly job has not run yet", "it runs at 22:30, or when this Linux next starts")
    else:
        line(not night["failed"], f"the nightly job of {night['at'][:16].replace('T', ' ')}" + (f": {', '.join(night['failed'])} failed" if night["failed"] else ""), "journalctl -u ai-nightly -n 60")
    kept = backups()
    age = (time.time() - kept[-1].stat().st_mtime) / 86400 if kept else None
    line(age is not None and age < 8, f"last backup {age:.0f} day(s) ago" if kept else "no backup yet", "ai backup")
    print(f"\n{'Everything works.' if not bad else f'{len(bad)} thing(s) to fix; the command is under each.'}")
    raise SystemExit(bool(bad))


# ---------- the nightly job ----------
def cmd_nightly(con, a):
    """Every part runs even if one before it failed; doctor tells you which one did."""
    con.close()
    failed = []
    agent.prune()
    for part in (["reflect"], ["notice"], ["prepare"], ["tune"], ["train", "--night"], ["do", "--night"], ["backup", "--nightly"]):
        print(f"== {part[0]}", flush=True)
        if subprocess.run([sys.executable, ai.__file__, *part], stdin=subprocess.DEVNULL).returncode:
            failed.append(part[0])
    ai.state(nightly={"at": dt.datetime.now().isoformat(timespec="seconds"), "failed": failed})
    raise SystemExit(bool(failed))


# ---------- backup ----------
def where():
    return Path(ai.state()["backup"]) if ai.state().get("backup") else None


def backups():
    d = where()
    return sorted(d.glob("ai-*.tar.gz")) if d and d.exists() else []


def windows_home():
    """Your Windows user folder. OneDrive is avoided on purpose: that would upload your notes."""
    found = [p for p in Path("/mnt/c/Users").glob("*/Documents") if p.parent.name not in ("Public", "Default", "All Users", "Default User")] if Path("/mnt/c/Users").exists() else []
    return found[0].parent / "ai-backups" if len(found) == 1 else None


def cmd_backup(con, a):
    if a.folder:
        d = Path(a.folder).expanduser().resolve()
        if d.is_relative_to(ai.HOME.resolve()):
            ai.die("that is inside what is being backed up; choose another folder")
        ai.state(backup=str(d))
    if not where():
        if a.nightly:
            return
        guess = windows_home() or Path.home() / "ai-backups"
        print("Everything it learns about you is in ~/learn, inside this Linux. If this Linux is deleted, so is that.\n"
              "Choose a folder outside it. Backups are not encrypted, and a OneDrive folder would upload them.")
        if not windows_home():
            print("I could not find one Windows folder to suggest, so the suggestion below is still inside this Linux. Better: /mnt/c/Users/YOU/ai-backups")
        d = Path(input(f"  Folder, or Enter for {guess}: ").strip() or guess).expanduser().resolve()
        ai.state(backup=str(d))
    d = where()
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        ai.die(f"cannot use {d}: {e.strerror}. Choose another: ai backup FOLDER")
    name = d / f"ai-{dt.datetime.now():%Y-%m-%d-%H%M%S}.tar.gz"
    part = name.with_suffix(".part")
    with tempfile.TemporaryDirectory() as t:
        copy = Path(t, "tutor.db")
        with sqlite3.connect(copy) as to:
            con.backup(to)                                     # a consistent copy even while the app is open
        to.close()

        def keep(m):
            bits = Path(m.name).parts[1:]
            if bits and (bits[0] in SKIP or (bits[0] == "bin" and bits[1:] not in ((), ("schedule.py",), ("rules.py",)))):
                return None
            return m
        try:
            with tarfile.open(part, "w:gz", compresslevel=6) as tar:
                tar.add(ai.HOME, "learn", filter=keep)
                tar.add(copy, "learn/tutor.db")
            n = verify(part)
        except (OSError, tarfile.TarError, sqlite3.Error, ValueError) as e:
            part.unlink(missing_ok=True)
            ai.die(f"backup failed, nothing was kept: {e}")
    part.rename(name)
    name.chmod(0o600)
    for old in backups()[:-10]:
        old.unlink()
    print(f"Backed up and tested: {n} files, {name.stat().st_size / 1e6:.1f} MB\n{name}\nThe ten newest are kept." + ("" if a.nightly else " It runs every night from now on."))


def verify(f):
    """Open the archive and read the memory file out of it. A backup nobody has opened is a hope."""
    with tarfile.open(f) as tar, tempfile.TemporaryDirectory() as t:
        names = tar.getnames()
        if any(Path(n).parts[:1] != ("learn",) or ".." in Path(n).parts for n in names):
            raise ValueError("it holds files that do not belong in a backup")
        tar.extract("learn/tutor.db", t, filter="data")
        c = sqlite3.connect(Path(t, "learn/tutor.db"))
        good = c.execute("PRAGMA integrity_check").fetchone()[0]
        c.close()
        if good != "ok":
            raise ValueError("the copy of its memory is damaged")
        return len(names)


def cmd_restore(con, a):
    f = Path(a.file).expanduser() if a.file else (backups() or [None])[-1]
    if not f or not f.exists():
        ai.die("no backup found. Give the file:  ai restore /mnt/c/Users/you/ai-backups/ai-....tar.gz")
    try:
        n = verify(f)
    except (OSError, EOFError, KeyError, ValueError, tarfile.TarError, zlib.error, sqlite3.Error) as e:
        ai.die(f"{f.name} cannot be used ({e}). Nothing was changed. Older backups are in {f.parent}")
    old = ai.HOME.with_name(f"learn-before-{dt.datetime.now():%Y-%m-%d-%H%M%S}")
    print(f"{f.name}: {n} files, readable.\nThis replaces ~/learn. What is there now moves to {old}, so nothing is lost.")
    if input("  Type yes to go on: ").strip().lower() != "yes":
        return
    con.close()
    with tempfile.TemporaryDirectory(dir=ai.HOME.parent) as t:
        with tarfile.open(f) as tar:
            tar.extractall(t, filter="data")
        new = Path(t, "learn")
        own = {n: (new / "bin" / n).read_text() for n in ("schedule.py", "rules.py") if (new / "bin" / n).exists()}
        shutil.copytree(ai.HOME / "bin", new / "bin", dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        for n, text in own.items():
            (new / "bin" / n).write_text(text)
        ai.HOME.rename(old)
        new.rename(ai.HOME)
    print("Restored. If all is well after a few days, delete the old folder yourself.")
    os._exit(0)                                                # this program's own files just moved


# ---------- catching a thought ----------
def cmd_note(con, a):
    f = ai.NOTES / "inbox.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    text = " ".join(a.text)
    if not text:
        print(f.read_text() if f.exists() else "nothing noted yet")
        return
    with f.open("a") as g:
        g.write(f"- {dt.datetime.now():%Y-%m-%d %H:%M} {text}\n")
    print(f"Noted in {f}")
    ai.index(con, [f], quiet=True)
