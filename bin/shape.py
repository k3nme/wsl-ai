"""Turning what sessions print and what the model writes into something pleasant to read."""
import re
import shlex

# What a study session is asking for, and the choices that answer it: (label, text to send).
DONE = [("Edit in Vim", "\0edit:c"), ("Check it", "c"), ("Hint", "?"), ("Solution", "/solution"), ("Skip", "/skip")]
REPLIES = [
    (r"Enter to accept [^\n]*, e to edit it[^\n]*: $", [("Accept", ""), ("Edit in Vim", "\0edit:r")], "Enter accepts, or say what to change", None),
    (r"Enter to let the agent do it[^\n]*: $", [("Let the agent do it", ""), ("I will do it", "m"), ("Skip", "s")], "Enter lets the agent do it, or add an instruction", None),
    (r"Enter when you have done it, a to give[^\n]*: $", [("Done, check it", ""), ("Give it to the agent", "a"), ("Help", "h"), ("Skip", "s")], "Work in another pane, :sh or :edit, then Enter", None),
    (r"Enter to keep it, d to see the diff[^\n]*: $", [("Keep and commit", ""), ("See the diff", "d"), ("Undo it", "u")], "Enter keeps it, or say what to fix", None),
    (r"Enter to merge it, d to see[^\n]*: $", [("Merge", ""), ("See the diff", "d"), ("Drop it", "u")], "Enter merges", None),
    (r"y run it, s I did it[^\n]*: $", [("Run it", "y"), ("Skip, or done already", "s"), ("Explain it", "w")], "Read the command above first", None),
    (r"y to run it, Enter to skip: $", [("Run it", "y"), ("Skip", "")], "Read the command above first", None),
    (r"y to keep it anyway: $", [("Go back", ""), ("Keep it anyway", "y")], "", None),
    (r"Search the internet for exactly[^\n]*: $", [("Yes, send those words", "y"), ("No", "n")], "Or type other words to send", None),
    (r"Enter when it is done, h for help[^\n]*: $", [("Done", ""), ("Help me with it", "h"), ("Skip", "s")], "Enter when done, or type a note", None),
    (r"Enter if that is right, or type one of[^\n]*: $", [("Right", ""), ("Build", "build"), ("Research", "research"), ("Write", "write"), ("Decide", "decide"), ("Plan", "plan")], "", None),
    (r"(?:Y/n|y/N): $", [("Yes", "y"), ("No", "n")], "y or n", None),
    (r"c check it.*\n\s*> $", DONE, "Ask about this exercise", lambda t: "q " + t.replace("\n", " ")),
    (r"type or paste your answer.*\n\s*> $", DONE[2:], "Your answer", lambda t: re.sub(r"\n\s*\n", "\n", t) + ("\n" if len(t) < 400 or "\n" in t else "")),
    (r"finish with an empty line\)\n[\s\S]*  > $", [("Hint", "?"), ("Skip", "/skip")], "Your answer", lambda t: re.sub(r"\n\s*\n", "\n", t) + "\n"),
    (r"Enter to accept, 0-3 to overrule, x[^\n]*: $", [("Accept", ""), ("It is 3", "3"), ("It is 2", "2"), ("It is 1", "1"), ("It is 0", "0"), ("Bad question", "x")], "Enter accepts", None),
    (r"Enter to (go on|try again), or 0-3[^\n]*: $", [("Continue", ""), ("Overrule, it is right", "2")], "Enter continues", None),
    (r"Enter when it makes sense[^\n]*: $", [("It makes sense", ""), ("Explain it another way", "again")], "Ask about this lesson, or press Enter", None),
    (r"of the map is clear\](?:(?!\n\[)[\s\S])*(?:your answer, or|type an answer, or) \?[^\n]*> $", [("I don't know", "?"), ("Skip", "/skip"), ("End the test", "/enough")], "Your answer", None),
    (r"(?:your answer, or|type an answer, or) \?[^\n]*> $", [("I don't know", "?"), ("Skip", "/skip")], "Your answer", None),
    (r"Enter to go on, or r if your answer[^\n]*: $", [("Go on", ""), ("My answer means the same", "r")], "Enter goes on", None),
    (r"Enter shows the answer > $", [("Show the answer", ""), ("Stop", "q")], "Say it to yourself, or type it, then Enter", None),
    (r"1 again [^\n]*4 easy[^\n]*> $", [("Again", "1"), ("Hard", "2"), ("Good", "3"), ("Easy", "4")], "Enter means good", None),
    (r"Enter for the next topic, q for today: $", [("Next topic", ""), ("Enough for today", "q")], "Enter goes on", None),
    (r"Enter to (?:learn the first new topic now|start with the first topic), or q[^\n]*: $", [("Start", ""), ("Enough for today", "q")], "Enter starts", None),
    (r"Enter to find out now[^\n]*n for later: $", [("Test me now", ""), ("Later", "n")], "Enter starts the test", None),
    (r"Enter for yes, n for (?:later|no): $", [("Yes", ""), ("No", "n")], "Enter means yes", None),
    (r"Enter keeps them all[^\n]*: $", [("Keep them all", ""), ("Keep none", "0")], "Enter keeps all, or the numbers to keep", None),
    (r"Name one: $", [("Java", "java"), ("C", "c"), ("Mathematics", "maths"), ("Goal: interview", "interview")], "Any subject", None),
    (r"1 new to it[^\n]*> $", [("New to it", "1"), ("Know some", "2"), ("Use it already", "3")], "", None),
    (r"Enter when ready: $", [("Ready", "")], "Enter when ready", None),
    (r"\bEnter\b[^\n]*: $", [("Enter", "")], "Enter, or type an answer to the line above", None),
]
CUT = [r" *(Enter to accept [^\n]*, e to edit it[^\n]*|Enter to let the agent do it[^\n]*|Enter when you have done it, a to give[^\n]*|Enter to keep it, d to see[^\n]*|Enter to merge it, d to see[^\n]*|Enter when it is done, h for help[^\n]*): ",
       r" *\(/quit at any prompt; your place is kept\)", r"(?m)^ *(c check it|type or paste your answer) .*\n? *(> )?", r"(?m)^Your file: .*$",
       r"(?m)^ *\(\? hint, /skip.*\n?", r"Enter to accept, 0-3 to overrule, x if the question is bad: ", r"Enter to (go on|try again), or 0-3 to overrule me: ",
       r"Enter when it makes sense, or ask a question.*?: ", r" *(?:your answer, or|type an answer, or) \?[^\n]*?> ", r" *Enter to go on, or r if your answer means the same: ", r" *Enter shows the answer > ",
       r"Enter for the next topic, q for today: ", r"Enter to (?:learn the first new topic now|start with the first topic), or q for today: ", r" *Enter keeps them all, or type[^\n]*?: ", r"(?m)^( *> *)+"]
TITLES = r"(NEW(?= {3})|REVIEW(?= {3})|CARDS FOR ANKI|CARDS(?= {3})|TODAY(?= {3})|YOUR PHONE|APPLY IT|CHECK|WARM-UP|WHAT THIS STAGE LEFT OUT|STAGE FINISHED|COURSE FINISHED|REVISION SHEET|LAB \d+\.|CHECK PASSED|CHECK FAILED|NOT CHECKED|FINAL CHECKS|DONE WHEN|DONE OVERNIGHT|REVIEW of the whole change|CHECK THESE YOURSELF|STILL TO FILL IN|RESULT|LOOK BACK|PROJECT FINISHED|SETUP)(.*)"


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
                    kind, text = "head", re.sub(r"^\d+ of \d+: ", "", re.split(r" {3}(?:lesson|step) ", m[1])[-1])
                elif m := re.match(TITLES, line):
                    kind, text = "sub", m[1].capitalize() + m[2]
                elif m := re.match(r"\[(question \d+, \d+% of the map is clear|\d+ of \d+|card \d+[^\]]*|quick check|one floor down)\](.*)", line):
                    kind, text = "sub", m[1][:1].upper() + m[1][1:] + ("  " + m[2].strip() if m[2].strip() else "")
                elif m := re.match(r"\[([\w/]+)\] (.+)", line):
                    kind, text = "sub", "Question " + m[1].replace("/", " of ") if m[1][0].isdigit() else "Question"
                if kind in ("plain", "out") and found and found[-1][0] == kind:
                    found[-1] = (kind, found[-1][1] + "\n" + text)
                else:
                    found.append((kind, text))
    found = [(k, re.sub(r"\n {6}(check|run|search|note): ", r"  \n\1: ", t) if k == "md" else t) for k, t in found]      # a plan's details on their own line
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


def words(text):
    """Split like a shell, but an apostrophe in plain English is only an apostrophe."""
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def blocks(text):
    return re.findall(r"^```([\w+#-]*)[^\n]*\n(.*?)^```", text, re.S | re.M)
