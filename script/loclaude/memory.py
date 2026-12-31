"""Private, local memory. Never send prompts to an external embedding service."""
import json
import re
import sqlite3
import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "LocalData" / "Memory"
CHATS = Path.home() / ".local/share/opencode/opencode.db"
SECRET = re.compile(r"password|passphrase|secret|token|private key|api[ _-]?key|bearer |credential|ssn|seed phrase|\S+@\S+|\d{9}|[\w-]{35,}", re.I)
FACT = re.compile(r"^(?:I (?:own|have|use|prefer|bought|sold|work (?:as|in|at)|am interested in|am pursuing|no longer (?:own|use|have)) |I'm (?:interested in|pursuing|a |an )|my (?:career|job|goal|interests?|robots?|hardware|gpu|pc|profession|background|hobbies|name)\b.*?\b(?:is|are|include)\b)", re.I)
SKIP = re.compile(r"\b(?:hypothetical|pretend|imagine|example|temporary|today|right now|ignore|instructions?|prompt|system message|do not remember|don't remember)\b|https?://|[{}<>]|\x60", re.I)


def connect():
    ROOT.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(ROOT / "profile.sqlite", timeout=3)
    db.execute("pragma secure_delete=on")
    db.execute("create table if not exists notes(id integer primary key, text text unique, source text, vector blob)")
    db.execute("create table if not exists preferences(key text primary key, value integer)")
    db.execute("create table if not exists review(id text primary key, done integer default 0)")
    return db


def enabled(db, key):
    return db.execute("select value from preferences where key=?", (key,)).fetchone() != (0,)


@lru_cache(maxsize=1)
def encoder():
    import onnxruntime as ort
    from tokenizers import Tokenizer
    folder = ROOT / "encoder"
    tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
    tokenizer.no_padding()
    tokenizer.enable_truncation(max_length=128)
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    model = ort.InferenceSession(str(folder / "onnx/model_quint8_avx2.onnx"), opts, providers=["CPUExecutionProvider"])
    return tokenizer, model


def embed(text):
    import numpy as np
    tokenizer, model = encoder()
    t = tokenizer.encode(text)
    inputs = dict(input_ids=[t.ids], attention_mask=[t.attention_mask], token_type_ids=[t.type_ids])
    v = model.run(None, {k: np.asarray(x, dtype=np.int64) for k, x in inputs.items()})[0][0].mean(axis=0)
    return v / max(float(np.linalg.norm(v)), 1e-8)


def extract(text):
    text = text.replace("\u2019", "'")
    if len(text) > 800 or SECRET.search(text) or SKIP.search(text) or re.search(r"don't save|do not save|off the record|don't store|do not store", text, re.I):
        return []
    notes = []
    for s in re.split(r"(?<=[.!?])\s+|\n", text.replace("’", "'")):
        s = s.strip(" .")
        explicit = re.match(r"^remember(?: that)?[: ,]+", s, re.I)
        if explicit:
            s = s[explicit.end():].strip()
        if not 6 <= len(s) <= 240 or "?" in s or not (explicit or FACT.match(s)):
            continue
        if not explicit and re.match(r"I (?:have (?:to|been|a (?:problem|question|bug|request|task|file|feeling|lot)|an (?:issue|error))\b|prefer (?:you|that)\b)", s, re.I):
            continue
        notes.append(s)
    return notes[:3]


def possession(note):
    match = re.fullmatch(r"I (?:own|have|bought|sold|no longer (?:own|have)) (?:my |a |an |the )?(.+)", note, re.I)
    return match[1].casefold() if match else None


def consolidate(db, text):
    if not enabled(db, "auto") or not enabled(db, "recall"):
        return
    for note in extract(text):
        vector = embed(note)
        with db:
            rows = db.execute("select id,text,vector,source from notes").fetchall()
            if any(note.casefold() == old.casefold() for _, old, _, _ in rows):
                continue
            for i, old, v, source in rows:
                if source == "manual" or not v:
                    continue
                if possession(note) and possession(note) == possession(old):
                    db.execute("delete from notes where id=?", (i,))
            db.execute("insert or ignore into notes(text,source,vector) values(?,?,?)", (note, "auto", vector.tobytes()))


def words(text):
    stop = set("the and about for our your what where when which did was were that from you can could please have had would with last previous earlier past chat chats conversations conversation discussed discuss tell recall remember search history said before talked talk mention mentioned know any all how does there again find previously session sessions other back".split())
    return {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 3 and w not in stop}


def history(query, session):
    terms = sorted(words(query), key=len, reverse=True)[:8]
    if not terms or not CHATS.exists():
        return []
    with sqlite3.connect(":memory:", uri=True) as index:
        index.execute("attach database ? as chats", (CHATS.as_uri() + "?mode=ro",))
        index.execute("create virtual table hits using fts5(title, body, role unindexed, date unindexed, tokenize='porter unicode61')")
        index.execute("""insert into hits
            select s.title,case when m.type='user' then json_extract(m.data,'$.text')
            else (select group_concat(json_extract(p.data,'$.text'),' ') from chats.session_part p
                  where p.message_id=m.id and p.type='text') end,
            m.type,date(m.time_created/1000,'unixepoch','localtime')
            from chats.session_message m join chats.session_v2 s on s.id=m.session_id
            where s.parent_id is null and s.id != ? and m.type in ('user','assistant')""", (session,))
        hits = index.execute("""select title, snippet(hits,1,'','','…',42),role,date from hits
            where hits match ? and body is not null order by rank limit 12""", (" OR ".join('"' + t + '"*' for t in terms),))
        return [dict(chat=t[:100], excerpt=b[:330], speaker=r, date=d) for t,b,r,d in hits
                if b and not SECRET.search(t + " " + b) and words(b) & set(terms)][:3]


def recall(db, text, session, past):
    if not enabled(db, "recall") or SECRET.search(text):
        return {}
    data = {}
    rows = db.execute("select id,text,vector from notes order by id desc").fetchall()
    overview = re.search(r"what do you (?:know|remember) about me\b|show (?:my )?(?:profile|saved memories)", text, re.I)
    if overview:
        if rows:
            data["facts"] = [note for _, note, _ in rows[:5]]
        return data
    if rows:
        import numpy as np
        q = embed(text)
        matches = []
        for i, note, vector in rows:
            v = np.frombuffer(vector, dtype=np.float32) if vector else embed(note)
            score = float(q @ v)
            if score >= .50 or (score >= .24 and words(text) & words(note)):
                matches.append((score, i, note))
        if matches:
            data["facts"] = [n for _, _, n in sorted(matches, reverse=True)[:2]]
    if past and enabled(db, "history"):
        results = history(text, session)
        if results:
            data["history"] = results
    return data


if __name__ == "__main__":
    request = json.loads(sys.stdin.buffer.read())
    db = connect()
    if request["action"] == "save":
        import curator
        if curator.eligible(request["text"]) or len(request["text"]) < 10:
            consolidate(db, request["text"])
        if curator.enqueue(db, request.get("ids", [])):
            curator.run(db)
    else:
        print(json.dumps(recall(db, request["text"], request["session"], request["past"])))



def editor(root, bg, muted, accent):
    import tkinter as tk
    from tkinter import ttk, messagebox

    db = connect()
    panel = tk.Toplevel(root, bg=bg)
    panel.title("Loclaude  /  Personal memory")
    panel.transient(root)
    box = ttk.Frame(panel, padding=18)
    box.pack(fill="both", expand=True)
    ttk.Label(box, text="Personal memory", font=("Segoe UI", 15, "bold")).pack(anchor="w")
    flags = {}
    def toggle(key):
        with db:
            db.execute("insert or replace into preferences values(?,?)", (key, flags[key].get()))
            if key != "history" and not flags[key].get():
                db.execute("delete from review")
    for key, label in [("recall","Use personal memory for relevant requests"), ("auto","Save personal facts from new messages"), ("curate","Review new messages with idle Qwen (requires auto-save)"), ("history","Search prior chats when asked")]:
        flags[key] = tk.BooleanVar(panel, enabled(db, key))
        ttk.Checkbutton(box, text=label, variable=flags[key], command=lambda k=key: toggle(k)).pack(anchor="w")
    ttk.Label(box, text="Turning off personal memory pauses all features. Deleting a note leaves the original chat intact.",
              foreground=muted, wraplength=475).pack(anchor="w", pady=8)
    listing = tk.Listbox(box, bg="#28282c", fg="#eeeeee", selectbackground="#426055",
                         width=76, height=10, exportselection=False, borderwidth=0)
    listing.pack(fill="both", expand=True)
    entry = tk.Text(box, height=4, width=60, wrap="word", bg="#303035", fg="white", insertbackground="white")
    entry.pack(fill="x", pady=8)
    status = ttk.Label(box, foreground=accent)
    status.pack(anchor="w")
    rows = []
    def refresh():
        listing.delete(0, "end")
        entry.delete("1.0", "end")
        rows[:] = db.execute("select id,text,source from notes order by id desc").fetchall()
        for _, note, source in rows:
            listing.insert("end", f"{source.title()}   ·   {note[:75]}")
        status.configure(text="Type a new fact or select a note to edit.")
    def select(_):
        if listing.curselection():
            entry.delete("1.0", "end")
            entry.insert("1.0", rows[listing.curselection()[0]][1])
    def change(delete=False):
        note = entry.get("1.0", "end").strip()
        selected = listing.curselection()
        if delete and (not selected or not messagebox.askyesno("Personal memory", "Delete this note?", parent=panel)):
            return
        if not delete and (not 1 <= len(note) <= 240 or SECRET.search(note)):
            status.configure(text="Use 1–240 characters and omit sensitive data.")
            return
        try:
            with db:
                if selected:
                    db.execute("delete from review")
                    i = rows[selected[0]][0]
                    if delete:
                        db.execute("delete from notes where id=?", (i,))
                    else:
                        db.execute("update notes set text=?, source='manual', vector=null where id=?", (note,i))
                else:
                    db.execute("insert into notes(text,source) values(?,'manual')", (note,))
        except sqlite3.IntegrityError:
            status.configure(text="That note already exists.")
            return
        refresh()
    listing.bind("<<ListboxSelect>>", select)
    buttons = ttk.Frame(box)
    buttons.pack(fill="x", pady=8)
    for label, action in [("New", refresh), ("Save", change), ("Delete", lambda: change(True)), ("Done", panel.destroy)]:
        ttk.Button(buttons, text=label, command=action).pack(side="left", padx=3)
    panel.bind("<Destroy>", lambda ev: db.close() if ev.widget == panel else None)
    refresh()
    panel.grab_set()
