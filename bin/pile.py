"""Anki, inside. One pile of cards: reviewed here in the terminal, and on your phone if you like.

The cards are a normal Anki collection in ~/learn/anki, scheduled by Anki's own library.
Facts live on cards; skills live on the map. A card made in a lesson carries its topic, so
answering it, here or on the phone, also tells the map something.
"""
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import ai
import atlas

ROOT = Path(os.environ.get("AI_ANKI", Path.home() / ".local/share/ai/anki"))
PY = ROOT / "bin" / "python"
VERSION = "26.11"
DIR = ai.HOME / "anki"
COL = DIR / "collection.anki2"
PHONE = DIR / "phone.json"
PORT = 27701
UNIT = Path("/etc/systemd/system/ai-anki.service")
_box = None


class Trouble(Exception):
    pass


def ready():
    return PY.exists()


def on():
    return ready() and COL.exists()


def box():
    global _box
    if _box is None or _box.poll() is not None:
        _box = subprocess.Popen([str(PY), "-I", str(Path(__file__).with_name("pile_box.py"))], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, start_new_session=True)
        call("start", path=str(COL))
    return _box


def call(do, **kw):
    global _box
    b = _box if do == "start" else box()
    try:
        b.stdin.write(json.dumps(dict(do=do, **kw)) + "\n")
        b.stdin.flush()
        line = b.stdout.readline()
    except BrokenPipeError:
        line = ""
    if not line:
        _box = None
        raise Trouble("Anki's library stopped. Is the collection open in another window?")
    got = json.loads(line)
    if not got.pop("ok"):
        if "locked" in got["error"].lower() or "already open" in got["error"].lower():
            _box = None
            raise Trouble("your cards are open in another window; close it there first")
        raise Trouble(got["error"])
    return got


def done():
    """Close the collection. When a phone is connected, hand the changes to the server first."""
    global _box
    if _box is None:
        return
    try:
        if PHONE.exists():
            sync(quiet=True)
        call("stop")
        _box.wait(20)
    except (Trouble, subprocess.TimeoutExpired):
        pass
    finally:
        if _box and _box.poll() is None:
            _box.kill()
        _box = None


def due():
    """How many cards wait now."""
    try:
        if PHONE.exists():
            sync(quiet=True)
        return sum(d["learn"] + d["review"] + d["new"] for d in call("due")["decks"])
    except Trouble as e:
        print(f"(Anki: {e})")
        return 0


# ---------- reviewing ----------
def go(con, limit=20, until=None):
    """Your due cards, one after the other. Answers in your head, or typed; then you grade yourself, as in Anki."""
    n = 0
    print("Say the answer to yourself, or type it. Then grade yourself; Enter means good. q stops.")
    while n < limit and (until is None or time.time() < until or n < 5):
        try:
            c = call("next")
        except Trouble as e:
            print(f"(Anki: {e})")
            break
        if c["id"] is None:
            print("\nNo more cards today.")
            break
        n += 1
        print(f"\n[card {n}, {c['deck']}{', new' if c['new'] else ''}]")
        ai.rich(c["front"])
        for m in c["media"]:
            print(f"  picture: {m}")
        a = ask("  Enter shows the answer > ")
        if a == "q":
            n -= 1
            break
        print()
        ai.rich(c["back"])
        w = c["waits"]
        while (g := ask(f"  1 again {w[0]}   2 hard {w[1]}   3 good {w[2]}   4 easy {w[3]} > ") or "3") not in ("1", "2", "3", "4", "q"):
            pass
        if g == "q":
            n -= 1
            break
        call("answer", id=c["id"], rating=int(g))
    learn_from(con)
    return n


def ask(prompt):
    try:
        a = input(prompt).strip()
    except EOFError:
        return "q"
    return "q" if a == "/quit" else a


def learn_from(con):
    """What your cards say about the map: every review since the last look, also those done on the phone."""
    try:
        got = call("history", after=ai.state().get("anki_seen", 0))["reviews"]
    except Trouble:
        return 0
    at, n = atlas.atlas(), 0
    for rid, topic, ease in got:
        if topic in at.topics:                                 # one card is one fact, not the whole skill
            import datetime as dt
            atlas.note(con, topic, "card", 1.0 if ease >= 2 else 0.0, 0.25, "anki", dt.datetime.fromtimestamp(rid / 1000))
            n += 1
    if got:
        ai.state(anki_seen=got[-1][0])
    return n


def add(cards, subject):
    try:
        return call("add", cards=cards, deck=f"AI::{subject}")["added"]
    except Trouble as e:
        print(f"(Anki: {e})")
        return 0


# ---------- setting it up ----------
def install():
    print("Installing Anki's library (about 50 MB, from PyPI, once)...")
    ROOT.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("uv"):
        steps = [["uv", "venv", "-q", "--allow-existing", str(ROOT)], ["uv", "pip", "install", "-q", "--python", str(PY), f"anki=={VERSION}"]]
    else:
        steps = [[sys.executable, "-m", "venv", str(ROOT)], [str(PY), "-m", "pip", "install", "-q", f"anki=={VERSION}"]]
    for s in steps:
        if subprocess.run(s).returncode:
            shutil.rmtree(ROOT, ignore_errors=True)
            ai.die("that did not work. Are you online? Run  ai anki  again")


def on_windows():
    """Collections of an Anki for Windows, newest first."""
    found = [p for p in Path("/mnt/c/Users").glob("*/AppData/Roaming/Anki2/*/collection.anki2") if os.access(p, os.R_OK)] if Path("/mnt/c/Users").exists() else []
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def take_over(path):
    """A whole collection becomes yours here: a .colpkg you exported, or a copy of the file Anki uses."""
    path = Path(path).expanduser()
    done()
    DIR.mkdir(parents=True, exist_ok=True)
    if COL.exists():
        kept = DIR / f"before-{time.strftime('%Y%m%d-%H%M%S')}.anki2"
        shutil.copy2(COL, kept)
        print(f"  the cards that were here are kept in {kept}")
    if path.suffix == ".colpkg":
        box_new = subprocess.run([str(PY), "-I", "-c", RESTORE, str(path), str(COL)], capture_output=True, text=True)
        if box_new.returncode:
            ai.die("this file could not be read: " + box_new.stderr.strip()[-300:])
    else:
        if Path(str(path) + "-wal").exists() and Path(str(path) + "-wal").stat().st_size:
            ai.die("Anki on Windows is still open. Close it, then run this again")
        for end in ("-wal", "-shm"):
            Path(str(COL) + end).unlink(missing_ok=True)
        shutil.copy2(path, COL)
        media = path.with_name("collection.media")
        if media.exists():
            print("  copying pictures and sounds...")
            shutil.copytree(media, DIR / "collection.media", dirs_exist_ok=True)
    n = call("start", path=str(COL))["cards"] if _box else (box() and call("start", path=str(COL))["cards"])
    print(f"  {n} cards, with their whole history")


RESTORE = """
import sys, os
from anki._backend import RustBackend
from anki.collection import Collection
src, dst = sys.argv[1:]
media, db = os.path.join(os.path.dirname(dst), "collection.media"), os.path.join(os.path.dirname(dst), "collection.media.db2")
os.makedirs(media, exist_ok=True)
for end in ("", "-wal", "-shm"):
    if os.path.exists(dst + end): os.unlink(dst + end)
RustBackend().import_collection_package(col_path=dst, backup_path=src, media_folder=media, media_db=db)
Collection(dst).close()
"""


def cmd_anki(con, a):
    try:
        what, rest = (a.what or [""])[0], (a.what or [])[1:]
        if what == "off":
            return ai.die("nothing to switch off: without due cards a session skips them. For the phone:  ai anki phone off")
        if not ready():
            install()
        if not COL.exists():
            first(con)
        elif what in ("", "review"):
            if not due() and not what:
                status(con)
            else:
                go(con, limit=1000 if what else 50)
        if what == "import":
            if not rest:
                ai.die("which file?  ai anki import ~/Downloads/deck.apkg")
            bring(con, " ".join(rest))
        elif what == "status":
            status(con)
        elif what == "link":
            link(con, rest)
        elif what == "phone":
            phone(rest[0] if rest else "on")
        elif what == "sync":
            sync()
        elif what == "export":
            done()
            out = Path(rest[0] if rest else "~/anki.colpkg").expanduser()
            print(f"written: {call('save', path=str(out))['path']}   open it in any Anki, on any device")
        elif what not in ("", "review"):
            ai.die("ai anki   review | status | import FILE | link DECK SUBJECT | phone on|off | sync | export")
    except Trouble as e:
        ai.die(f"Anki: {e}")
    finally:
        done()


def first(con):
    """Bring in what you already have. This decides what the phone gets later, so it comes first."""
    print("Do you use Anki already? Then bring your cards, so that their history counts.\n")
    win = on_windows()
    for i, p in enumerate(win, 1):
        print(f"  {i}. Anki on Windows, profile '{p.parent.name}', last used {time.strftime('%-d %b %Y', time.localtime(p.stat().st_mtime))}")
    print("  or the path of a .colpkg file (AnkiDroid: menu, Export, whole collection)\n  Enter starts with no cards")
    if win:
        print("If your phone is newer than Windows, sync them first, or use the phone's export.")
    w = ask("> ")
    if w == "q":
        return
    if w.isdigit() and 0 < int(w) <= len(win):
        take_over(win[int(w) - 1])
    elif w:
        p = Path(w.strip("'\"")).expanduser()
        if not p.exists():
            ai.die(f"there is no file {p}")
        bring(con, str(p))
    else:
        DIR.mkdir(parents=True, exist_ok=True)
        box()
        print("Ready. Every lesson now offers you cards, and  ai study  brings them back.")
    ai.state(anki_seen=int(time.time() * 1000) if not w else ai.state().get("anki_seen", 0))


def bring(con, path):
    p = Path(path.strip("'\"")).expanduser()
    if not p.exists():
        ai.die(f"there is no file {p}")
    if p.suffix in (".colpkg", ".anki2"):
        return take_over(p)
    if p.suffix != ".apkg" or not zipfile.is_zipfile(p):
        ai.die("a deck is an .apkg file, a whole collection a .colpkg file")
    print(f"  {call('bring', path=str(p))['added']} new cards")


def status(con):
    ds = [d for d in call("due")["decks"]]
    print(f"{call('start', path=str(COL))['cards']} cards in {COL}\n")
    for d in ds:
        print(f"  {d['name'][:40]:<40} {d['review'] + d['learn']:>4} due  {d['new']:>4} new")
    print("\nPhone: " + (f"connected through this computer, {address()}" if PHONE.exists() else "not connected.  ai anki phone"))
    loose = [d["name"] for d in ds if d["name"] not in ("AI", "Default")]
    if loose:
        print(f"Let the map learn from a deck of yours:  ai anki link \"{loose[0]}\" java")


# ---------- your old decks tell the map something ----------
PAIRS = {"type": "object", "required": ["pairs"], "properties": {"pairs": {"type": "array", "maxItems": 12, "items": {
    "type": "object", "required": ["card", "topic"], "properties": {"card": {"type": "integer"}, "topic": {"type": "integer"}}}}}}


def link(con, rest):
    """Match the cards of a deck you know well to topics. The model matches; what it is unsure of stays out."""
    if len(rest) < 2 or not (m := atlas.atlas().find(rest[-1])):
        ai.die(f'for example:  ai anki link "My deck" java     subjects: {", ".join(atlas.atlas().maps)}')
    deck = " ".join(rest[:-1])
    got = call("notes", deck=deck)["notes"]
    if not got:
        ai.die(f"no cards in '{deck}' that you have known for three weeks or more")
    topics = list(m.topics.values())
    listed = "\n".join(f"{i}. {t.title}" for i, t in enumerate(topics, 1))
    pairs = []
    for i in range(0, len(got), 10):
        part = got[i:i + 10]
        print(f"  {i + len(part)} of {len(got)}", flush=True)
        ans = ai.ask_json(f"Topics of {m.name}:\n{listed}\n\nFlashcards:\n" + "\n".join(f"{j}. {t}" for j, (_, t) in enumerate(part, 1))
                          + "\n\nFor each flashcard give the number of the topic it tests. Use 0 when none fits well.", PAIRS, "You sort carefully.")
        pairs += [(part[p["card"] - 1][0], topics[p["topic"] - 1].id) for p in ans["pairs"] if 0 < p["card"] <= len(part) and 0 < p["topic"] <= len(topics)]
    if not pairs:
        return print("None of these cards fits a topic of this map.")
    count = {}
    for _, t in pairs:
        count[t] = count.get(t, 0) + 1
    print(f"\n{len(pairs)} cards fit {len(count)} topics:")
    for t, n in sorted(count.items(), key=lambda x: -x[1])[:15]:
        print(f"  {n:>3}  {m.topics[t].title}")
    if ask("\nUse this? Enter for yes, n for no: ") not in ("", "y"):
        return
    call("tag", pairs=pairs)
    for t, n in count.items():
        atlas.note(con, t, "card", 1.0, min(0.6, 0.15 * n), f"{n} known cards in {deck}")
    print(f"Done. From now on these cards keep the map up to date.  ai map {m.slug}")


# ---------- the phone, without a company in between ----------
def mode():
    try:
        return subprocess.run(["wslinfo", "--networking-mode"], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def address():
    """This computer's address on your home network, as the phone sees it."""
    if mode() == "mirrored" or not Path("/mnt/c/Windows").exists():
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:
                s.connect(("192.0.2.1", 9))                    # sends nothing; only asks which address would be used
                return f"http://{s.getsockname()[0]}:{PORT}/"
            except OSError:
                return f"http://THIS-COMPUTER:{PORT}/"
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                            "(Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' }).IPv4Address.IPAddress"],
                           capture_output=True, text=True, timeout=20)
        found = re.findall(r"\d+\.\d+\.\d+\.\d+", r.stdout)
    except (OSError, subprocess.TimeoutExpired):
        found = []
    return f"http://{found[0] if found else 'THIS-COMPUTER'}:{PORT}/"


SERVICE = """[Unit]
Description=Private Anki sync server for your phone, on your home network only
After=network.target

[Service]
User={user}
EnvironmentFile={env}
ExecStart={py} -I -m anki.syncserver
Restart=on-failure
IPAddressDeny=any
IPAddressAllow=localhost 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths={dir}
PrivateTmp=yes
PrivateDevices=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX

[Install]
WantedBy=multi-user.target
"""


def sudo(*cmd, text=None):
    return subprocess.run([*([] if os.geteuid() == 0 else ["sudo"]), *cmd], input=text, text=True, stdout=subprocess.DEVNULL).returncode == 0


def phone(what):
    if what == "off":
        if PHONE.exists():
            sync(quiet=True)
        sudo("systemctl", "disable", "--now", UNIT.name)
        sudo("rm", "-f", str(UNIT))
        PHONE.unlink(missing_ok=True)
        print("The phone server is gone. Your cards are all here.\nOn Windows, in a PowerShell opened as administrator, take back the opening:\n"
              f"  Remove-NetFirewallRule -DisplayName 'ai anki'; netsh interface portproxy delete v4tov4 listenport={PORT} listenaddress=0.0.0.0\n"
              "  Remove-NetFirewallHyperVRule -Name ai-anki")
        return
    if not PHONE.exists():
        import getpass
        login = dict(user="ai", password=secrets.token_urlsafe(9))
        server = DIR / "server"
        server.mkdir(parents=True, exist_ok=True)
        env = DIR / "server.env"
        env.touch(0o600)
        env.write_text(f"SYNC_USER1={login['user']}:{login['password']}\nSYNC_BASE={server}\nSYNC_HOST=0.0.0.0\nSYNC_PORT={PORT}\n")
        if not sudo("tee", str(UNIT), text=SERVICE.format(user=getpass.getuser(), env=env, py=PY, dir=server)):
            ai.die("could not write the service")
        sudo("systemctl", "daemon-reload")
        if not sudo("systemctl", "enable", "--now", UNIT.name):
            ai.die(f"the server did not start:  journalctl -u {UNIT.stem} -n 20")
        PHONE.touch(0o600)
        PHONE.write_text(json.dumps(login))
        for _ in range(40):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", PORT)) == 0:
                    break
            time.sleep(0.25)
        sync(first="up")
    login = json.loads(PHONE.read_text())
    nat = mode() != "mirrored" and Path("/mnt/c/Windows").exists()
    print(f"""
YOUR PHONE   the cards go from this computer to the phone over your own Wi-Fi, and nowhere else

1. Let the phone in. On Windows open PowerShell as administrator and paste:
""" + (f"""     netsh interface portproxy add v4tov4 listenport={PORT} listenaddress=0.0.0.0 connectport={PORT} connectaddress=$((wsl hostname -I).Split(' ')[0])
     New-NetFirewallRule -DisplayName 'ai anki' -Direction Inbound -Protocol TCP -LocalPort {PORT} -Action Allow -Profile Private
   The first line has to be repeated after each restart of Windows, because Linux then gets a new address.""" if nat else
           f"""     New-NetFirewallHyperVRule -Name ai-anki -DisplayName 'ai anki' -Direction Inbound -VMCreatorId '{{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}}' -Protocol TCP -LocalPorts {PORT}""")
          + f"""

2. In AnkiDroid: Settings, Sync, Custom sync server. Address: {address()}
   Then sync, and sign in with   {login['user']}   {login['password']}

3. The first time it asks which side to keep. Choose the server ("download").
   That replaces the cards on the phone. If the phone has cards that are not here yet, stop:
   export them there as .colpkg and run   ai anki import FILE   first.

The connection is not encrypted, so sync at home and not in a cafe. To end it:  ai anki phone off""")


def sync(quiet=False, first=""):
    if not PHONE.exists():
        ai.die("no phone is connected:  ai anki phone")
    p = json.loads(PHONE.read_text())
    try:
        got = call("sync", url=f"http://127.0.0.1:{PORT}/", user=p["user"], password=p["password"], first=first)
    except Trouble as e:
        if not quiet:
            raise
        print(f"(the phone server does not answer: {e})")
        return
    if got["state"] == "choose":
        if quiet:
            return print("(your phone and this computer went different ways; run  ai anki sync)")
        w = ask("The cards here and on the server cannot be merged. Keep which? here, server, or Enter to leave it: ")
        if w in ("here", "server"):
            return sync(first="up" if w == "here" else "down")
    elif not quiet:
        print("Synced." + (f" Pictures did not all go through: {got['media']}" if got.get("media") else ""))
