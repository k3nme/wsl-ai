"""One answer, one code run, one study session: what the terminal interface is built on."""
import base64
import datetime as dt
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import ai
import brain
import learn
import online

UPLOADS = ai.HOME / "uploads"
SESSION_COMMANDS = {"study", "goal", "anki", "learn", "quiz", "revise", "bridge", "lab", "news", "progress", "stats", "tune", "reflect", "prepare", "xray", "track", "today", "web", "library", "do", "note"}
SESSION_FLAGS = {"--topic", "--by", "--know", "--forget", "--deeper", "--all", "--export", "--undo", "--list", "--plan", "--close", "--again"}
GENERATING = threading.Lock()


# ---------- files ----------
def attach(path):
    """Keep a copy of a file you attach, so the chat still works if the original moves."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise ValueError(f"no such file: {p}")
    if not is_image(p) and not ai.read_text(p).strip():
        raise ValueError(f"no readable text in {p.name}")
    UPLOADS.mkdir(exist_ok=True)
    to = UPLOADS / f"{secrets.token_hex(4)}-{p.name}"
    shutil.copy(p, to)
    return to.name


def upload_path(name):
    p = UPLOADS / name
    if not p.exists():
        raise ValueError(f"the attached file {name.split('-', 1)[-1]} is gone")
    return p


def is_image(p):
    return p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif")


def shown_name(p):
    return p.name.split("-", 1)[1]


# ---------- one answer ----------
def stream(body):
    with ai.post("/api/chat", body) as r:
        for line in r:
            part = json.loads(line)
            if part.get("error"):
                raise ValueError(part["error"])
            yield part


def answer(con, req, send):
    text, chat = req["text"].strip(), req.get("chat")
    names = [upload_path(f) for f in req.get("files", [])]
    if req.get("again"):                                       # another try at the last answer
        last = con.execute("SELECT id FROM msgs WHERE chat=? AND role='assistant' ORDER BY id DESC LIMIT 1", (chat,)).fetchone()
        if last:
            brain.feedback(con, last[0], "again")
            con.execute("DELETE FROM msgs WHERE id=?", last)
        q = con.execute("SELECT id,text,files FROM msgs WHERE chat=? AND role='user' ORDER BY id DESC LIMIT 1", (chat,)).fetchone()
        if not q:
            raise ValueError("nothing to try again")
        user, text, names = q[0], q[1], [upload_path(f) for f in json.loads(q[2])]
    else:
        if not chat:
            chat = con.execute("INSERT INTO chats(title,ts) VALUES(?,?)", (text[:70] or "Files", brain.now())).lastrowid
        user = con.execute("INSERT INTO msgs(chat,role,text,files,ts) VALUES(?,'user',?,?,?)",
                           (chat, text, json.dumps([p.name for p in names]), brain.now())).lastrowid
    con.execute("UPDATE chats SET ts=? WHERE id=?", (brain.now(), chat))
    con.commit()
    send({"chat": chat, "user": user})
    settings, sources, hits = brain.tuned(), [], []
    if req.get("web"):
        send({"status": f"Searching the web for: {req['web']}"})
        for url, passage in online.lookup(req["web"]):
            hits.append((1.0, url, "web", passage))
    elif not req.get("bare"):
        send({"status": "Looking through your notes and library"})
        hits = ai.search(con, text[:2000]) + ai.library(text[:400])
    for i, (_, src, kind, passage) in enumerate(hits, 1):
        sources.append({"n": i, "kind": kind, "name": ai.label(src, kind), "text": passage[:400], "url": src if kind == "web" else ""})
    docs, images = [], []
    for p in names:
        if is_image(p):
            images.append(base64.b64encode(p.read_bytes()).decode())
        else:
            docs.append((shown_name(p), brain.passages(ai.read_text(p), text or "summary")))
    history = con.execute("SELECT role,text FROM msgs WHERE chat=? AND id<? ORDER BY id", (chat, user)).fetchall()
    msgs, liked, forgot = brain.compose(con, text or "Describe the attached files.", history, hits, docs, settings, req.get("teach"))
    if images:
        msgs[-1]["images"] = images
    model = ai.cfg().get("eyes") or ai.cfg()["deep"] if images else ai.cfg()["deep"] if req.get("think") else brain.model_for(settings)
    send({"sources": sources, "liked": liked, "forgot": forgot})
    send({"status": "Waiting for the model" if GENERATING.locked() else "Reading"})
    out, thought, final, stopped = [], 0, {}, False
    with GENERATING:
        try:
            for part in stream({"model": model, "messages": msgs, "stream": True, "think": bool(req.get("think")),
                                "options": {"temperature": settings["temperature"] + (0.3 if req.get("again") else 0)}}):
                m = part.get("message", {})
                if m.get("thinking"):
                    thought += 1
                    send({"thinking": m["thinking"]})
                if m.get("content"):
                    out.append(m["content"])
                    send({"text": m["content"]})
                if part.get("done"):
                    final = part
        except OSError:                                        # you pressed Stop, or closed the page
            stopped = True
    sec = lambda k: final.get(k, 0) / 1e9  # noqa: E731
    meta = {"sources": sources, "liked": liked, "forgot": forgot, "model": model, "read": final.get("prompt_eval_count", 0),
            "read_s": round(sec("prompt_eval_duration"), 1), "wrote": final.get("eval_count", 0),
            "rate": round(final.get("eval_count", 0) / sec("eval_duration"), 1) if final.get("eval_duration") else 0, "stopped": stopped}
    if out:
        mid = con.execute("INSERT INTO msgs(chat,role,text,meta,ts) VALUES(?,'assistant',?,?,?)",
                          (chat, "".join(out), json.dumps(meta), brain.now())).lastrowid
        ai.log(con, "ask", text[:80], question=text[-600:], answer="".join(out)[:1500])
        if not stopped:
            send({"done": mid, "meta": meta})


# ---------- running code ----------
LANGS = {"python": "python", "py": "python", "javascript": "javascript", "js": "javascript", "typescript": "typescript", "ts": "typescript",
         "bash": "bash", "sh": "bash", "c": "c", "cpp": "c++", "c++": "c++", "java": "java", "go": "go", "rust": "rust", "sql": "sqlite"}


def run(con, req):
    k = learn.KITS[LANGS[req["lang"].lower()]]
    (ai.HOME / "scratch").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ai.HOME / "scratch") as d:
        d = Path(d)
        for (files,) in con.execute("SELECT files FROM msgs WHERE chat=?", (req.get("chat"),)):
            for f in json.loads(files):                        # the chat's own attachments, under their own names
                p = upload_path(f)
                shutil.copy(p, d / shown_name(p))
        (d / k["file"]).write_text(req["code"])
        before = {p.name for p in d.iterdir()}
        try:
            r = ai.in_sandbox(d, ["bash", "-c", "export MPLBACKEND=Agg MPLCONFIGDIR=/tmp; " + k["run"]], capture_output=True, text=True,
                              errors="replace", timeout=60)
            text, code = (r.stdout + r.stderr)[-20000:], r.returncode
        except subprocess.TimeoutExpired:
            text, code = "Stopped after 60 seconds.", 124
        made = [p for p in sorted(d.iterdir()) if p.name not in before and p.is_file() and not p.is_symlink()]
        out = ai.HOME / "made" / f"{dt.datetime.now():%Y-%m-%d-%H%M%S}"
        if made:
            out.mkdir(parents=True, exist_ok=True)
        files = [str(shutil.copy(p, out / p.name)) for p in made[:20]]
        return {"output": text, "code": code, "files": files}


# ---------- study sessions: the same commands as in the terminal ----------
class Session:
    def __init__(self, args):
        if not args or args[0] not in SESSION_COMMANDS or any(a.startswith("-") and a not in SESSION_FLAGS for a in args[1:]):
            raise ValueError("that command only runs in a terminal")
        self.text, self.touched, self.over = "", time.time(), False
        self.p = subprocess.Popen([sys.executable, "-u", str(Path(ai.__file__).resolve()), *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, env=os.environ | {"AI_RICH": "1", "PYTHONIOENCODING": "utf-8"})
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        import codecs
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        while chunk := self.p.stdout.read1(4096):
            self.text += dec.decode(chunk)
        self.p.wait()
        self.over = True

    def write(self, line):
        self.touched = time.time()
        self.text += f"\x04{line}\x05\n"
        self.p.stdin.write((line + "\n").encode())
        self.p.stdin.flush()

    def stop(self):
        if self.p.poll() is None:
            self.p.terminate()
