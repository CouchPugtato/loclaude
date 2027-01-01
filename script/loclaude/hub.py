"""Loclaude control panel. Reading telemetry never starts the backend."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tkinter as tk
from tkinter import ttk
import psutil

import extensions
import voice

ROOT = Path(os.environ["LOCALAPPDATA"]) / "Loclaude"
DB = Path.home() / ".local/share/opencode/opencode.db"


def sessions():
    if not DB.exists():
        return []
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""select id,parent_id,title,agent,time_updated,
          case when coalesce(time_busy,0)>coalesce(time_idle,0) then 'Running'
          else coalesce(idle_outcome,'Idle') end as status,
          coalesce(tokens_input,0)+coalesce(tokens_output,0) as tokens,
          json_extract(model,'$.id') as model,
          (select json_extract(p.data,'$.name') from session_message m join session_part p
           on p.message_id=m.id where m.session_id=s.id and p.type='tool'
           order by m.seq desc,p.ordinal desc limit 1) as tool
          from session_v2 s where time_archived is null order by status='Running' desc,time_updated desc limit 150""")
        return [dict(r) for r in rows]


def hardware(sample=None):
    ram = psutil.virtual_memory()
    lines = [f"CPU   {psutil.cpu_percent(interval=sample):.0f}%      RAM   {(ram.total-ram.available)/2**30:.1f} / {ram.total/2**30:.0f} GB"]
    try:
        result = subprocess.check_output(["nvidia-smi","--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
            "--format=csv,noheader,nounits"], creationflags=subprocess.CREATE_NO_WINDOW, timeout=3, text=True)
        for line in result.splitlines():
            name,load,used,total,temp,power = line.split(", ")
            lines.append(f"{name}    {load}%     VRAM   {used} / {total} MiB     {temp} °C     {power} W")
    except (OSError, ValueError, subprocess.SubprocessError):
        lines.append("NVIDIA telemetry unavailable")
    for label, folder in [("Primary",ROOT),("Worker",ROOT/"worker")]:
        model = "Unloaded"
        try:
            state = json.loads((folder/"server.json").read_text())
            if state and psutil.Process(state["pid"]).create_time() == state["born"]:
                model = state["model"]
                if state.get("pending"):
                    model += "   ·   Unloading when idle"
                elif state.get("loading"):
                    model += "   ·   Loading"
                else:
                    with (folder/"server.log").open("rb") as log:
                        log.seek(max(0,os.fstat(log.fileno()).st_size-32768))
                        speeds = re.findall(rb"tg =\s*([\d.]+) t/s",log.read())
                        if speeds:
                            model += "   ·   Last generation   " + speeds[-1].decode() + " tokens/s"
        except (OSError, ValueError, KeyError, psutil.Error):
            pass
        lines.append(label+"   "+model)
    return "\n".join(lines)


def panel(root):
    root.title("Loclaude  /  Control panel")
    root.geometry("940x670")
    root.minsize(810,550)
    bg,fg,accent = "#171719","#f1f1f2","#93debd"
    root.configure(bg=bg)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=bg, foreground=fg, font=("Segoe UI",10), fieldbackground="#29292e",
                    bordercolor="#36363b", darkcolor=bg, lightcolor=bg, insertcolor=fg)
    for widget in ["TButton","TNotebook.Tab","Treeview.Heading"]:
        style.configure(widget, background="#303036", padding=(12,7))
        style.map(widget, background=[("selected","#375348"),("active","#424249")], foreground=[("selected",accent)])
    style.configure("Treeview", background="#222226",rowheight=30)
    style.map("Treeview",background=[("selected","#375348")])
    style.map("TCheckbutton",background=[("active",bg)])
    style.map("TCombobox",fieldbackground=[("readonly","#303036")],foreground=[("readonly",fg)])
    ttk.Label(root,text="Loclaude",font=("Segoe UI",18,"bold")).pack(anchor="w",padx=22,pady=12)
    book=ttk.Notebook(root)
    book.pack(fill="both",expand=True,padx=18,pady=(0,16))
    dashboard,ext,speech=[ttk.Frame(book,padding=14) for _ in range(3)]
    for tab,title in [(dashboard,"Dashboard"),(ext,"Extensions"),(speech,"Voice mode")]:
        book.add(tab,text=title)
    stats=ttk.Label(dashboard,text="Reading local telemetry…",foreground=accent,justify="left",font=("Segoe UI",11))
    stats.pack(anchor="w",pady=6)
    summary=ttk.Label(dashboard,text="Agents and subagents")
    summary.pack(anchor="w",pady=8)
    tree=ttk.Treeview(dashboard,columns=("agent","state","tool","tokens","updated"))
    for key,title,width in [("#0","Session",270),("agent","Agent",88),("state","State",100),("tool","Last tool",110),("tokens","In + out",90),("updated","Updated",100)]:
        tree.heading(key,text=title)
        tree.column(key,width=width,stretch=key=="#0")
    tree.tag_configure("Running",foreground=accent)
    scroll=ttk.Scrollbar(dashboard,command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right",fill="y")
    tree.pack(fill="both",expand=True)
    extensions.panel(ext)
    pool=ThreadPoolExecutor(max_workers=2)
    voice_control=voice.Voice(speech,pool,DB)
    def tab_changed(_):
        if book.select() != str(speech) and (voice_control.active or voice_control.auto.get()):
            voice_control.stop("Voice mode stopped when you left the tab.")
    book.bind("<<NotebookTabChanged>>",tab_changed)
    detail=ttk.Label(dashboard,text="Select an agent for its model and latest activity.",foreground="#b0b0bb",wraplength=740)
    detail.pack(side="bottom",before=tree,anchor="w",pady=8)
    current={}
    def selected(_=None):
        ids=tree.selection()
        if ids and ids[0] in current:
            r=current[ids[0]]
            parent=current.get(r["parent_id"])
            name=parent["title"] if parent else "Parent outside recent sessions" if r["parent_id"] else "Main session"
            detail.configure(text=f"{name}   ·   {r['model'] or 'Default model'}   ·   {r['title']}")
    tree.bind("<<TreeviewSelect>>",selected)
    def draw(rows):
        current.clear()
        current.update((r["id"], r) for r in rows)
        ids={r["id"] for r in rows}
        children=sum(bool(r["parent_id"]) for r in rows)
        active=sum(r["status"]=="Running" for r in rows)
        summary.configure(text=f"{active} running    ·    {children} subagents    ·    {len(rows)} recent sessions and tasks")
        pending={r["id"]:r for r in rows}
        def show(i):
            r=pending.pop(i)
            parent=r["parent_id"] if r["parent_id"] in ids else ""
            if parent in pending:
                show(parent)
            if not tree.exists(i):
                tree.insert(parent,"end",iid=i,open=True)
            else:
                tree.move(i,parent,"end")
            tree.item(i,text=r["title"] or "Untitled",tags=(r["status"],),values=(r["agent"] or "—",r["status"],
                r["tool"] or "—",f"{r['tokens']:,}",datetime.fromtimestamp(r["time_updated"]/1000).strftime("%m/%d %H:%M")))
        for i in list(pending):
            if i in pending:
                show(i)
        def prune(parent):
            for child in tree.get_children(parent):
                if child in ids:
                    prune(child)
                else:
                    tree.delete(child)
        prune("")
        selected()
        voice_control.sessions(rows)
    def poll(job=None):
        if job is None:
            job=pool.submit(lambda:(sessions(),hardware()))
        if not job.done():
            root.after(150,lambda:poll(job))
            return
        try:
            rows,text=job.result()
            stats.configure(text=text)
            draw(rows)
        except (OSError,sqlite3.Error,ValueError) as exc:
            summary.configure(text=str(exc))
        root.after(3500,poll)
    def close():
        voice_control.stop()
        pool.shutdown(wait=False,cancel_futures=True)
        root.destroy()
    root.protocol("WM_DELETE_WINDOW",close)
    poll()


if __name__=="__main__":
    app=tk.Tk()
    panel(app)
    app.mainloop()
