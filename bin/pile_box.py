"""Runs inside Anki's own Python (~/.local/share/ai/anki) and does what pile.py asks, one JSON line each.

It uses the library Anki itself is built on, so cards, history, scheduling and sync are
the real thing, and your collection stays a normal Anki collection.
"""
import json
import os
import re
import sys
from html import unescape

from anki.collection import Collection, ImportAnkiPackageOptions, ImportAnkiPackageRequest
from anki.scheduler.v3 import CardAnswer, QueuedCards

RATING = {1: CardAnswer.AGAIN, 2: CardAnswer.HARD, 3: CardAnswer.GOOD, 4: CardAnswer.EASY}
col, shown = None, {}


def plain(html):
    """A card's page as text for a terminal, and the pictures and sounds on it."""
    html = re.sub(r"(?is)<(style|script)\b.*?</\1>", "", html)
    media = [unescape(x) for x in re.findall(r"""<img[^>]*?src=["']?([^"'>]+)""", html)] + re.findall(r"\[anki:play:[^\]]*\]", html)
    html = re.sub(r"(?i)<img[^>]*>", " [picture] ", html)
    html = re.sub(r"\[anki:play:[^\]]*\]", " [sound] ", html)
    html = re.sub(r"(?is)<pre[^>]*>(.*?)</pre>", lambda m: "\n```\n" + re.sub(r"(?i)<br\s*/?>", "\n", m[1]) + "\n```\n", html)
    html = re.sub(r"(?i)</?code[^>]*>", "`", html)
    html = re.sub(r"(?i)<li[^>]*>", "\n- ", html)
    html = re.sub(r"(?i)<br\s*/?>|</(div|p|tr|h\d|ul|ol)>", "\n", html)
    html = re.sub(r"(?i)</?(b|strong)>", "**", html)
    text = unescape(re.sub(r"<[^>]+>", "", html)).replace("\xa0", " ")
    text = re.sub(r"\*\*(\s*)\*\*", r"\1", text)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip(), [m for m in media if not m.startswith("[")]


def start(path):
    global col
    if col is None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        col = Collection(path)
        if not col.card_count() and not col.get_config("fsrs"):  # a new pile gets the newer scheduler; an old one keeps your settings
            col.set_config("fsrs", True)
    return dict(cards=col.card_count(), decks=len(col.decks.all_names_and_ids()))


def tree():
    return [d for d in col.sched.deck_due_tree().children]


def due():
    return dict(decks=[dict(id=d.deck_id, name=d.name, new=d.new_count, learn=d.learn_count, review=d.review_count) for d in tree()])


def next_card(new=True):
    """Reviews first, over all decks; then new cards."""
    decks = sorted(tree(), key=lambda d: -(d.review_count + d.learn_count))
    for d in decks:
        if d.review_count + d.learn_count + (d.new_count if new else 0) == 0:
            continue
        col.decks.select(d.deck_id)
        q = col.sched.get_queued_cards(fetch_limit=1)
        if not q.cards:
            continue
        c = q.cards[0]
        if not new and c.queue == QueuedCards.NEW:
            continue
        card = col.get_card(c.card.id)
        card.start_timer()
        front, m1 = plain(card.question())
        whole = card.answer()
        back = whole.split("<hr id=answer>", 1)[1] if "<hr id=answer>" in whole else whole
        back, m2 = plain(back)
        shown[card.id] = (card, c.states)
        return dict(id=card.id, front=front, back=back, media=[os.path.join(col.media.dir(), m) for m in dict.fromkeys(m1 + m2)],
                    deck=col.decks.name(card.did), new=c.queue == QueuedCards.NEW, topic=mapped(card.note().tags),
                    waits=[re.sub(r"[\u2066-\u2069]", "", x) for x in col.sched.describe_next_states(c.states)])
    return dict(id=None)


def answer(id, rating):  # noqa: A002
    card, states = shown.pop(id)
    col.sched.answer_card(col.sched.build_answer(card=card, states=states, rating=RATING[rating]))
    return {}


def mapped(tags):
    """'map::java::records' is the topic java:records"""
    return next((":".join(t.split("::")[1:3]) for t in tags if t.startswith("map::") and t.count("::") >= 2), "")


def add(cards, deck):
    model, did, n = col.models.by_name("Basic") or col.models.all()[0], col.decks.id(deck), 0
    first, second = [f["name"] for f in model["flds"]][:2]
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")  # noqa: E731
    for c in cards:
        note = col.new_note(model)
        note[first], note[second] = esc(c["front"]), esc(c["back"])
        if note.fields_check() != 0:                           # empty, or the same front is there already
            continue
        note.tags = ["map::" + c["topic"].replace(":", "::")] if c.get("topic") else []
        col.add_note(note, did)
        n += 1
    return dict(added=n)


def bring(path):
    """A shared deck (.apkg), with its history. A whole collection (.colpkg, .anki2) is taken over by pile.py."""
    before = col.card_count()
    o = ImportAnkiPackageOptions(merge_notetypes=False, with_scheduling=True, with_deck_configs=True)
    col.import_anki_package(ImportAnkiPackageRequest(package_path=path, options=o))
    return dict(added=col.card_count() - before)


def history(after=0):
    """Reviews since `after`, wherever they were done, for cards that belong to a topic."""
    out = []
    for rid, cid, ease in col.db.execute("select id, cid, ease from revlog where id > ? and ease > 0 and type < 4 order by id limit 5000", after):
        try:
            t = mapped(col.get_card(cid).note().tags)
        except Exception:                                      # the card was deleted since
            t = ""
        out.append([rid, t, ease])
    return dict(reviews=out)


def notes(deck, days=21, limit=400):
    """What you know well in one deck, for matching it to topics."""
    ids = col.find_cards(f'"deck:{deck}" prop:ivl>={days} -tag:map::*')[:limit]
    out = {}
    for cid in ids:
        c = col.get_card(cid)
        if c.nid not in out:
            out[c.nid] = " / ".join(plain(f)[0] for f in c.note().fields if f)[:220]
    return dict(notes=[[k, v] for k, v in out.items()])


def tag(pairs):
    for nid, topic in pairs:
        n = col.get_note(nid)
        n.add_tag("map::" + topic.replace(":", "::"))
        col.update_note(n)
    return {}


def sync(url, user, password, first=""):
    """With the server on this machine. `first` says which side wins when the two cannot be merged: up or down."""
    global col
    auth = col.sync_login(user, password, url)
    out = col.sync_collection(auth, sync_media=False)
    if out.new_endpoint:
        auth.endpoint = out.new_endpoint
    need = out.required
    if need == out.NO_CHANGES or need == out.NORMAL_SYNC:
        done = "ok"
    else:
        side = {out.FULL_UPLOAD: "up", out.FULL_DOWNLOAD: "down"}.get(need) or first
        if not side:
            return dict(state="choose")
        col.close_for_full_sync()
        col.full_upload_or_download(auth=auth, server_usn=out.server_media_usn, upload=side == "up")
        col.reopen(after_full_sync=True)
        done = side
    try:
        col.sync_media(auth)
        for _ in range(600):
            if not col.media_sync_status().active:
                break
            __import__("time").sleep(0.1)
    except Exception as e:                                     # noqa: BLE001  cards are in; pictures can follow
        return dict(state=done, media=str(e))
    return dict(state=done)


def save(path):
    global col
    col.export_collection_package(path, include_media=True, legacy=False)
    col = None
    return dict(path=path)


def stop():
    global col
    if col:
        col.close()
        col = None
    return {}


DO = dict(start=start, due=due, next=next_card, answer=answer, add=add, bring=bring, history=history, notes=notes, tag=tag, sync=sync, save=save, stop=stop)
if __name__ == "__main__":
    out = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)                                              # anything the library prints must not look like an answer
    for line in sys.stdin:
        ask = json.loads(line)
        name = ask.pop("do")
        try:
            got = dict(ok=True) | DO[name](**ask)
        except Exception as e:                                 # noqa: BLE001
            got = dict(ok=False, error=f"{type(e).__name__}: {e}"[:400])
        out.write(json.dumps(got) + "\n")
        out.flush()
        if name in ("stop", "save"):
            break
    if col:
        col.close()
