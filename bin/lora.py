"""Fine-tuning itself. `ai train` runs this in its own Python, without a network connection.

A model is billions of fixed numbers. LoRA leaves them all alone and adds two thin matrices
beside some of them; only those are trained. For each example we ask: how surprised is the model
by the answer you wanted? (that is the loss) and nudge the thin matrices to make it less so.
Every tenth example is never trained on. When the surprise on those stops falling, we stop:
from then on it would be learning your examples by heart, not learning you.
"""
import json
import math
import random
import re
import sys
import time
from pathlib import Path


def tell(**what):
    print(json.dumps(what), flush=True)


def pieces(tok, example, most):
    """[(token ids, how many of them are the question)] for each answer in one conversation."""
    msgs, out = example["messages"], []
    extra = {"tools": example["tools"]} if example.get("tools") else {}
    for i, m in enumerate(msgs):
        if m["role"] != "assistant":
            continue
        # The question exactly as the model sees it when you chat with thinking off, then the answer.
        ask = tok.apply_chat_template(msgs[:i], tokenize=False, add_generation_prompt=True, enable_thinking=False, **extra)
        if m.get("tool_calls"):
            whole = tok.apply_chat_template(msgs[:i + 1], tokenize=False, enable_thinking=False, **extra)
            answer = re.sub(r"^<think>.*?</think>\s*", "", whole.rpartition("<|im_start|>assistant\n")[2], flags=re.S).rstrip("\n")
        else:
            answer = m["content"].strip() + tok.eos_token
        a, b = (tok(t, add_special_tokens=False)["input_ids"] for t in (ask, answer))
        b = b[:most * 3 // 4]
        a = a[-(most - len(b)):]                               # a long question loses its beginning, never the answer
        out.append((a + b, len(a)))
    return out


def main(job):
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer
    random.seed(7)
    torch.manual_seed(7)
    where = "cuda" if torch.cuda.is_available() and not job.get("cpu") else "cpu"
    kind = torch.bfloat16 if where == "cuda" else torch.float32
    tok = AutoTokenizer.from_pretrained(job["base"])
    read = lambda name: [p for line in Path(job["data"], name).read_text().splitlines() if line.strip() for p in pieces(tok, json.loads(line), job.get("most", 2048))]  # noqa: E731
    train, held = read("train.jsonl"), read("test.jsonl")
    tell(say=f"{len(train)} answers to learn from, {len(held)} kept aside")
    model = AutoModelForCausalLM.from_pretrained(job["base"], dtype=kind, device_map=where if where == "cuda" else None)
    every = sum(p.numel() for p in model.parameters())
    model.config.use_cache = False
    names = {n.split(".")[-1] for n, _ in model.named_modules()}
    model = get_peft_model(model, LoraConfig(r=job.get("rank", 16), lora_alpha=job.get("rank", 16), lora_dropout=0.0, bias="none", task_type="CAUSAL_LM",
                                             target_modules=[n for n in ("q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj") if n in names]))
    model.enable_input_require_grads()
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})   # slower, far less memory
    thin = [p for p in model.parameters() if p.requires_grad]
    for p in thin:
        p.data = p.data.float()                                # the small part in full precision: tiny steps get lost otherwise
    tell(say=f"training {sum(p.numel() for p in thin):,} numbers next to {every:,} that stay as they are")

    def surprise(ids, asked):
        """Average loss over the answer only."""
        x = torch.tensor([ids], device=model.device)
        y = x.clone()
        y[0, :asked] = -100
        with torch.autocast(where, dtype=kind, enabled=where == "cuda"):
            return model(input_ids=x, labels=y).loss

    def on_held():
        model.eval()
        with torch.no_grad():
            got = [surprise(*p).item() for p in held]
        model.train()
        return sum(got) / len(got)

    step_of = torch.optim.AdamW(thin, lr=job.get("rate", 1e-4), weight_decay=0.01)
    gather, rounds = 4, job.get("rounds", 4)
    total = max(1, rounds * math.ceil(len(train) / gather))
    pace = torch.optim.lr_scheduler.LambdaLR(step_of, lambda s: min(1, (s + 1) / max(1, total * 0.05)) * (0.1 + 0.9 * 0.5 * (1 + math.cos(math.pi * min(1, s / total)))))
    first = best = on_held()
    tell(held=first, round=0)
    out, kept, began = Path(job["out"]), 0, time.time()
    for r in range(1, rounds + 1):
        random.shuffle(train)
        model.train()
        seen = 0.0
        for i, p in enumerate(train, 1):
            loss = surprise(*p)
            (loss / gather).backward()
            seen += loss.item()
            if i % gather == 0 or i == len(train):
                torch.nn.utils.clip_grad_norm_(thin, 1.0)
                step_of.step()
                pace.step()
                step_of.zero_grad(set_to_none=True)
            if i % max(1, len(train) // 10) == 0:
                done = (r - 1) * len(train) + i
                tell(round=r, part=round(i / len(train), 2), train=seen / i, left=round((time.time() - began) / done * (rounds * len(train) - done)))
        now = on_held()
        tell(held=now, round=r, train=seen / len(train))
        if now < best - 1e-3:
            best, kept = now, r
            model.save_pretrained(out / "adapter")
        else:
            tell(say="the answers kept aside stopped getting easier for it, so I stop here")
            break
    if not kept:
        return tell(result="nothing learned", first=first, best=best)
    del step_of, model
    if where == "cuda":
        torch.cuda.empty_cache()
    from peft import PeftModel
    tell(say="folding what it learned into a full copy of the model")
    whole = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(job["base"], dtype=torch.bfloat16), out / "adapter").merge_and_unload()
    whole.save_pretrained(out / "merged")
    tok.save_pretrained(out / "merged")
    tell(result="learned", first=first, best=best, round=kept)


if __name__ == "__main__":
    main(json.loads(sys.argv[1]))
