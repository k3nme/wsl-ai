"""Real fine-tuning: change the model itself, a little, towards the answers you approved.

What it learns from: answers you marked good or rewrote, your corrections, agent runs you marked good.
What decides: a contest. The new model replaces the old one only if it does clearly better on answers
it never trained on, and has not become worse at ordinary questions. `ai train --undo` goes back.

It goes online twice, once each, and asks first: for the training tools and for the original weights.
The training itself runs with no network at all. It needs an NVIDIA card; `ai tune` does not.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import agent
import ai
import brain

SHOP = Path.home() / ".cache/ai/train"
PYTHON, LLAMA = SHOP / "venv/bin/python", SHOP / "llama.cpp"
TAG = "yours"
SIZES = {"qwen3.5:9b": ("Qwen/Qwen3.5-9B", 19), "qwen3.5:4b": ("Qwen/Qwen3.5-4B", 9), "qwen3.5:2b": ("Qwen/Qwen3.5-2B", 5), "qwen3.5:0.8b": ("Qwen/Qwen3.5-0.8B", 2)}   # GB to download
FEW, GOOD = 50, 200
# Things every version must still be able to do.
ORDINARY = [("What is 17 * 23? Only the number.", r"\b391\b"), ("What is the capital of Australia? One word.", r"Canberra"), ("Which is larger, 9.11 or 9.9? Only the number.", r"^\W*9\.9\b"),
            ("Write a Python function add(a, b) that returns their sum. Only code.", r"def add\([\s\S]*return a \+ b"), ("Translate to French: good morning", r"(?i)bonjour"),
            ("In Java, which keyword stops a class from being extended? One word.", r"(?i)final"), ("What does HTTP status 404 mean? Short.", r"(?i)not found"),
            ("Give JSON with the key a set to 1. Only JSON.", r"\{\s*\"a\"\s*:\s*1\s*\}"), ("What is the derivative of x squared? Only the result.", r"2\s*\*?\s*x"),
            ("Write SQL that counts the rows of table t. Only the query.", r"(?i)select\s+count\s*\(")]


def examples(con):
    """[(kind, id, conversation)] from everything you approved."""
    head, out = {"role": "system", "content": brain.system(brain.tuned() | {"style": ""})}, []
    con.executescript(brain.SCHEMA)
    runs = {}
    for i, meta in con.execute("SELECT id,meta FROM msgs WHERE role='assistant' AND meta LIKE '%\"run\"%'"):
        runs[i] = json.loads(meta).get("run")
    for i, msg, question, wanted in con.execute("SELECT id,msg,question,wanted FROM feedback WHERE wanted<>'' ORDER BY id"):
        f = agent.RUNS / f"{runs.get(msg)}.json"
        if runs.get(msg) and f.exists():
            msgs = json.loads(f.read_text())["messages"]
            for m in msgs:                                     # what old results were cut to is no example of anything
                m.pop("thinking", None)
            if not any("[cut" in (m.get("content") or "") for m in msgs):
                out.append(("agent run", i, {"messages": [*msgs[:-1], {"role": "assistant", "content": wanted}], "tools": agent.offer(list(agent.TOOLS))}))
        else:
            out.append(("answer", i, {"messages": [head, {"role": "user", "content": question}, {"role": "assistant", "content": wanted}]}))
    for i, t in con.execute("SELECT id,text FROM chunks WHERE kind='correction'"):
        if "\nCorrect: " in t:
            q, c = t.split("\nCorrect: ", 1)
            out.append(("correction", 10 ** 6 + i, {"messages": [head, {"role": "user", "content": q.replace("Question: ", "")}, {"role": "assistant", "content": c}]}))
    return out


def held(i):
    """Every tenth stays out of training, always the same ones."""
    return i % 10 == 0


def write(rows, folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name, part in (("test", [x for _, i, x in rows if held(i)]), ("train", [x for _, i, x in rows if not held(i)])):
        (folder / f"{name}.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in part))


def yes(question):
    try:
        return input(f"{question} Y/n: ").strip().lower() not in ("n", "no")
    except EOFError:
        return False


def set_up(model, quiet=False):
    """The tools and the original weights, once."""
    repo, gb = SIZES[model]
    base = SHOP / "base" / repo.split("/")[1]
    todo = []
    if not (SHOP / "tools-ready").exists():
        todo.append(("training tools (PyTorch and others, from pypi.org and github.com)", 6))
    if not (base / "ready").exists():
        todo.append((f"the original weights of {model}, from huggingface.co", gb))
    if todo:
        free = shutil.disk_usage(Path.home()).free // 10 ** 9
        need = sum(n for _, n in todo) + gb * 2
        print("ONLINE, once. Nothing of yours is sent:\n" + "\n".join(f"  about {n} GB  {what}" for what, n in todo))
        print(f"  disk: {need} GB needed while training, {free} GB free")
        if free < need + 5:
            ai.die("not enough disk space")
        if quiet or not yes("Download now?"):
            ai.die("nothing was downloaded")
        SHOP.mkdir(parents=True, exist_ok=True)
        if not (SHOP / "tools-ready").exists():
            for cmd in (["uv", "venv", "-q", "--allow-existing", "-p", "3.12", str(SHOP / "venv")],
                        ["uv", "pip", "install", "-p", str(SHOP / "venv"), "torch", "transformers>=5", "peft", "safetensors", "gguf", "sentencepiece", "protobuf"],
                        *([] if LLAMA.exists() else [["git", "clone", "-q", "--depth", "1", "https://github.com/ggml-org/llama.cpp", str(LLAMA)]])):
                if subprocess.run(cmd).returncode:
                    ai.die(f"this failed: {' '.join(cmd)[:100]}. Run ai train again to go on from here.")
            (SHOP / "tools-ready").touch()
        if not (base / "ready").exists():
            code = f"from huggingface_hub import snapshot_download as d; d({repo!r}, local_dir={str(base)!r}, allow_patterns=['*.safetensors','*.json','*.jinja','*.txt'])"
            if subprocess.run([str(PYTHON), "-c", code], env=os.environ | {"HF_HUB_DISABLE_TELEMETRY": "1"}).returncode:
                ai.die("the download stopped. Run ai train again; it goes on where it was.")
            (base / "ready").touch()
    return base


def offline(cmd):
    """No network for the training: not even a bug in someone's library can send your answers anywhere."""
    return ["bwrap", "--dev-bind", "/", "/", "--unshare-net", "--die-with-parent", *cmd]


def learn(job):
    """Run lora.py and show how it goes. Returns its last word."""
    env = os.environ | {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True", "TOKENIZERS_PARALLELISM": "false"}
    p = subprocess.Popen(offline([str(PYTHON), "-W", "ignore", str(Path(__file__).with_name("lora.py")), json.dumps(job)]), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    import threading
    noise, last = [], {}
    threading.Thread(target=lambda: noise.extend(p.stderr), daemon=True).start()
    for line in p.stdout:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if "say" in e:
            print("  " + e["say"], flush=True)
        elif "held" in e:
            print(f"  {'before training' if not e['round'] else 'after round ' + str(e['round'])}: surprise {e['held']:.3f} on the answers kept aside" + (f", {e['train']:.3f} on the ones it studied" if "train" in e else ""), flush=True)
        elif "part" in e and e["part"] >= 0.5 and not last.get("told") == e["round"]:
            print(f"    round {e['round']} is halfway, at most {e['left'] // 60 + 1} min left", flush=True)
            last["told"] = e["round"]
        elif "result" in e:
            last |= e
    p.wait()
    if p.returncode or "result" not in last:
        text = "".join(noise)
        return {"result": "no room" if "out of memory" in text.lower() else "failed", "why": text.strip()[-600:]}
    return last


def package(merged, base_name, name):
    """The trained weights as one file Ollama can load, with the same chat format as the original."""
    gguf = merged.parent / "model.gguf"
    r = subprocess.run(offline([str(PYTHON), "-W", "ignore", str(LLAMA / "convert_hf_to_gguf.py"), str(merged), "--outfile", str(gguf), "--outtype", "q8_0", "--no-mtp"]), capture_output=True, text=True)
    if r.returncode or not gguf.exists():
        ai.die(f"converting failed: {(r.stdout + r.stderr).strip()[-500:]}")
    family = [base_name, *(ai.cfg()[k] for k in ("deep", "model") if ai.cfg()[k].startswith((base_name.split(":")[0], TAG)))]
    shown = next((t for b in family if (t := subprocess.run(["ollama", "show", "--modelfile", b], capture_output=True, text=True).stdout.strip())), "")
    if not shown:
        ai.die(f"I need the chat format of {base_name} from Ollama:  ai pull {base_name}")
    rest = re.sub(r'(?ms)^LICENSE """.*?"""\s*|^LICENSE .*?$|^FROM .*?$|^#.*?$', "", shown).strip()
    (merged.parent / "Modelfile").write_text(f"FROM {gguf}\n{rest}\n")
    r = subprocess.run(["ollama", "create", name, "-f", str(merged.parent / "Modelfile")], capture_output=True, text=True)
    if r.returncode:
        ai.die(f"Ollama could not take it in: {(r.stderr or r.stdout).strip()[-400:]}")
    gguf.unlink()                                              # Ollama has its own copy now


def free_memory():
    """Ask Ollama to let go of the graphics card."""
    for m in {ai.cfg()["model"], ai.cfg()["deep"], ai.cfg()["embed"]}:
        try:
            ai.post("/api/generate", {"model": m, "keep_alive": 0}).read()
        except SystemExit:
            pass
    time.sleep(2)


def ordinary(model):
    """How many ordinary things it still gets right, one of them being the use of a tool."""
    right = sum(bool(re.search(pattern, ai.chat([{"role": "user", "content": q}], model=model, options={"temperature": 0, "num_predict": 200}).strip())) for q, pattern in ORDINARY)
    called = []
    with ai.post("/api/chat", {"model": model, "stream": False, "think": False, "options": {"temperature": 0, "num_predict": 200}, "tools": agent.offer(["read", "list"]),
                               "messages": [{"role": "user", "content": "Read the file notes.txt"}]}) as r:
        called = json.loads(r.read().splitlines()[0]).get("message", {}).get("tool_calls") or []
    return right + bool(called and called[0]["function"]["name"] == "read")


def contest(con, old, new):
    """Old against new on the answers kept aside. Returns (wins, losses, old ordinary, new ordinary)."""
    items = [(i, q, w) for i, q, w, msg in con.execute("SELECT id,question,wanted,msg FROM feedback WHERE wanted<>'' ORDER BY id") if held(i)][-40:]
    settings, asked, got = brain.tuned(), [], {}
    for i, q, _ in items:
        asked.append(brain.compose(con, q, settings=settings, skip=i)[0])
    for model in (old, new):                                   # one model at a time, so it is loaded once
        got[model] = [ai.chat(m, model=model, options={"temperature": 0.2, "seed": i, "num_predict": 900}) for m, (i, *_) in zip(asked, items)]
        got[model, "ordinary"] = ordinary(model)
    wins = losses = 0
    for n, (_, q, w) in enumerate(items):
        a, b = brain.closeness(got[old][n], w), brain.closeness(got[new][n], w)
        wins, losses = wins + (b > a + 0.005), losses + (b < a - 0.005)
        print(f"  {n + 1:>2}. now {a:.2f}   trained {b:.2f}   {' '.join(q.split())[:60]}")
    return wins, losses, got[old, "ordinary"], got[new, "ordinary"]


def set_config(**new):
    c = json.loads(ai.CONFIG.read_text()) if ai.CONFIG.exists() else {}
    ai.CONFIG.write_text(json.dumps(c | new, indent=1) + "\n")


def cmd_train(con, a):
    st = ai.state()
    if a.undo:
        was = st.get("trained") or ai.die("the model in use was not trained here")
        set_config(**was["before"])
        ai.state(trained=None)
        return print(f"Back to {was['before']['model']}. The trained one stays in Ollama as {was['name']}; remove it with: ollama rm {was['name']}")
    if a.auto:
        ai.state(train_auto=a.auto == "on")
        return print("The nightly job will train again after every 50 new examples, and keep the result only if it wins." if a.auto == "on" else "Only when you ask.")
    rows = examples(con)
    _, gb, fits = brain.readiness(con)
    model = a.model or fits
    ai.state(gpu=bool(fits))
    kinds = {k: sum(x[0] == k for x in rows) for k in ("answer", "agent run", "correction")}
    if a.night and not (st.get("train_auto") and fits and len(rows) >= 100 and len(rows) - st.get("trained_on", 0) >= 50):
        return
    print(f"To learn from: {len(rows)} examples ({', '.join(f'{n} {k}{chr(115) * (n != 1)}' for k, n in kinds.items())})")
    print(f"Graphics card: {gb} GB" if gb else "Graphics card: none that I can use (it takes an NVIDIA card)")
    write(rows, ai.HOME / "training")
    if a.data:
        return print(f"Written to {ai.HOME / 'training'}, for training elsewhere. It holds your questions and answers as plain text.")
    if not model:
        return print("\nToo little to change the model itself here; the smallest useful size needs 5 GB of graphics memory.\nWhat already adapts without it: your corrections, the answers you marked good, memory.md, and  ai tune.")
    if model not in SIZES:
        ai.die(f"I can train: {', '.join(SIZES)}")
    if len(rows) < FEW and not a.force:
        return print(f"\n{FEW} is the least that can teach it anything, {GOOD} is where it starts to pay off. Go on marking answers with + and rewriting with e.\nTo try anyway:  ai train --force")
    old = ai.cfg()["model"]
    print(f"\nI will train {model} on them and let it compete with {old}. The card is busy meanwhile, so chat waits.")
    if not a.night and not yes("Start?"):
        return
    base = set_up(model, quiet=a.night)
    run = SHOP / "runs" / time.strftime("%Y%m%d-%H%M%S")
    write(rows, run / "data")
    if not any(held(i) for _, i, _ in rows):
        ai.die("none of the examples could be kept aside to test with; a few more are needed")
    free_memory()
    job = {"base": str(base), "data": str(run / "data"), "out": str(run), "most": 2048, "cpu": not gb}
    got = learn(job)
    if got["result"] == "no room":
        print("  too long for this card, trying again with shorter examples")
        got = learn(job | {"most": 1024})
    ai.state(trained_on=len(rows))
    if got["result"] != "learned":
        shutil.rmtree(run)
        ai.die({"no room": f"{model} does not fit on this card. Try a smaller one: ai train --model qwen3.5:2b", "nothing learned": "it found nothing in these examples that it could learn, so nothing changed"}.get(
            got["result"], f"training failed: {got.get('why', '')}"))
    n = int(re.search(r"\d+$", st["trained"]["name"])[0]) + 1 if st.get("trained") else 1
    while subprocess.run(["ollama", "show", f"{TAG}:{n}"], capture_output=True).returncode == 0:
        n += 1
    name = f"{TAG}:{n}"
    print("  making it ready for Ollama")
    package(run / "merged", model, name)
    shutil.rmtree(run / "merged")
    print(f"\nThe contest: {old} against {name}, on answers neither was trained on")
    wins, losses, was, now = contest(con, old, name)
    luck = brain.luck(wins, losses)
    better = luck <= 0.05 and now >= was - 1
    print(f"\nTrained won {wins}, lost {losses}. Chance of that by luck: {luck:.0%}. Ordinary questions right: {was} before, {now} now, of {len(ORDINARY) + 1}.")
    ai.log(con, "train", name, examples=len(rows), wins=wins, losses=losses, ordinary=[was, now], kept=better)
    if not better:
        subprocess.run(["ollama", "rm", name], capture_output=True)
        return print("Not clearly better, so nothing changed and I removed it. More examples help more than more rounds.")
    c = ai.cfg()
    before = {k: c.get(k) for k in ("model", "deep")} | {"eyes": c.get("eyes", "")}
    set_config(model=name, deep=name if c["deep"] == old else c["deep"], eyes=c.get("eyes") or c["deep"])
    ai.state(trained={"name": name, "before": before})
    print(f"KEPT. {name} is now the model you talk to. Pictures still go to {c.get('eyes') or c['deep']}, because the trained one only reads text.\nBack to the old one at any time:  ai train --undo")


if __name__ == "__main__":
    sys.exit("run:  ai train")
