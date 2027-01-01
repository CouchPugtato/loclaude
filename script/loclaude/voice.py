"""Half-duplex Windows speech. No recognition or model request until explicitly started."""
import base64
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time
import tkinter as tk
from tkinter import ttk
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
import uuid

SPEECH = Path(__file__).with_name("speech.ps1")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def send(session, text, message):
    if not re.fullmatch(r"ses_[\w-]+", session):
        raise ValueError("Invalid session")
    password = json.loads((Path.home()/".config/opencode/service.json").read_text(encoding="utf-8-sig"))["password"]
    auth = base64.b64encode(("opencode:"+password).encode()).decode()
    req = Request(f"http://127.0.0.1:28894/api/session/{session}/prompt",
                  data=json.dumps(dict(id=message,text=text)).encode(),
                  headers={"Authorization":"Basic "+auth,"Content-Type":"application/json"})
    with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=10) as response:
        response.read()


def reply(path, session, message):
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=.4)) as db:
        rows=db.execute("""select id,type,data from session_message where session_id=?
            and seq>(select seq from session_message where id=? and session_id=?)
            and type in ('user','assistant','idle') order by seq""",(session,message,session))
        last=None
        for key,kind,data in rows:
            if kind=="user":
                raise ValueError("Another message arrived. Check the conversation.")
            if kind=="assistant":
                last=key
            if kind=="idle":
                if not last or json.loads(data).get("outcome")!="succeeded":
                    raise ValueError("Turn interrupted or failed. Check the conversation.")
                parts=db.execute("""select json_extract(data,'$.text') from session_part
                    where message_id=? and type='text' order by ordinal""",(last,))
                return "\n".join(t for t, in parts if t)
    return None


class Voice:
    def __init__(self,frame,pool,path):
        self.frame,self.pool,self.path=frame,pool,path
        self.proc=None
        self.generation=0
        self.active=False
        self.options={}
        self.auto=tk.BooleanVar(frame)
        self.read=tk.BooleanVar(frame,True)
        ttk.Label(frame,text="Choose a conversation",font=("Segoe UI",13,"bold")).pack(anchor="w",pady=6)
        self.combo=ttk.Combobox(frame,state="readonly",width=75)
        self.combo.pack(fill="x",pady=4)
        ttk.Label(frame,text="Uses this chat’s agent, tools and permissions. Sending may load its model. Windows speech runs locally.",
                  wraplength=760).pack(anchor="w",pady=6)
        self.state=ttk.Label(frame,text="Microphone off",foreground="#93debd")
        self.state.pack(anchor="w",pady=6)
        self.text=tk.Text(frame,bg="#25252a",fg="white",insertbackground="white",font=("Segoe UI",11),height=5,wrap="word")
        self.text.pack(fill="x")
        bar=ttk.Frame(frame)
        bar.pack(fill="x",pady=8)
        self.buttons=[]
        for name,fn in [("Listen",self.listen),("Send",self.submit),("Stop",self.stop)]:
            b=ttk.Button(bar,text=name,command=fn)
            b.pack(side="left",padx=3)
            self.buttons.append(b)
        ttk.Checkbutton(bar,text="Speak replies",variable=self.read).pack(side="left",padx=8)
        ttk.Checkbutton(bar,text="Hands-free · auto-send and repeat",variable=self.auto).pack(side="left")
        ttk.Label(frame,text="Latest reply").pack(anchor="w",pady=4)
        self.output=tk.Text(frame,bg="#222226",fg="#dddddf",font=("Segoe UI",10),height=6,wrap="word",state="disabled")
        self.output.pack(fill="both",expand=True)
        self.stop()

    def sessions(self,rows):
        self.options={f"{r['title'] or 'Untitled'}  ·  {r['agent']}  ·  {r['id'][-8:]}":r for r in rows if not r["parent_id"]}
        if not self.active:
            self.combo.configure(values=list(self.options))

    def busy(self,value,label):
        self.active=value
        self.state.configure(text=label)
        self.combo.configure(state="disabled" if value else "readonly")
        self.text.configure(state="disabled" if value else "normal")
        for b in self.buttons[:2]:
            b.configure(state="disabled" if value else "normal")

    def stop(self,label="Microphone off"):
        self.generation+=1
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        self.proc=None
        self.auto.set(False)
        self.busy(False,label)

    def later(self,fn,ms=150):
        rev=self.generation
        self.frame.after(ms,lambda:fn() if rev==self.generation else None)

    def speech(self,mode,text=""):
        exe=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
        try:
            self.proc=subprocess.Popen([str(exe),"-NoProfile","-NonInteractive","-File",str(SPEECH),mode],
                creationflags=subprocess.CREATE_NO_WINDOW,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        except OSError:
            self.stop("Windows speech unavailable.")
            return
        job=self.pool.submit(self.proc.communicate,base64.b64encode(text.encode()))
        def done():
            if not job.done():
                self.later(done)
                return
            if self.proc.returncode:
                self.stop("Speech failed. Check Windows speech language, microphone access and PowerShell policy.")
                return
            if mode=="Speak":
                self.next()
                return
            transcript=job.result()[0].decode("utf8",errors="replace").strip()
            if not transcript:
                self.stop("No clear speech detected. Try again.")
                return
            self.busy(False,"Review the transcript and press Send.")
            self.text.delete("1.0","end")
            self.text.insert("1.0",transcript)
            if self.auto.get():
                if transcript.lower().strip(".!?") in ("stop listening","stop voice mode"):
                    self.stop()
                else:
                    self.submit()
        self.later(done)

    def listen(self):
        if self.combo.get() not in self.options:
            self.stop("Choose a conversation first.")
            return
        self.busy(True,"Listening…   Say “stop listening” to end hands-free mode.")
        self.speech("Listen")

    def submit(self):
        row=self.options.get(self.combo.get())
        text=self.text.get("1.0","end").strip()
        if not row or not text or row["status"]=="Running":
            self.stop("Choose an idle conversation and enter a message.")
            return
        self.busy(True,"Waiting for reply. Stop ends voice mode only. Handle approvals in Loclaude.")
        session=row["id"]
        message="msg_"+uuid.uuid4().hex
        job=self.pool.submit(send,session,text,message)
        deadline=time.monotonic()+900
        def check():
            if not job.done():
                self.later(check)
                return
            if job.exception():
                self.stop("Could not confirm delivery. Check the local service and chat before retrying.")
                return
            try:
                answer=reply(self.path,session,message)
            except (ValueError,sqlite3.Error) as exc:
                self.stop(str(exc))
                return
            if answer is None:
                if time.monotonic()>deadline:
                    self.stop("Still waiting. Check the chat.")
                else:
                    self.later(check,750)
                return
            self.output.configure(state="normal")
            self.output.delete("1.0","end")
            self.output.insert("1.0",answer)
            self.output.configure(state="disabled")
            self.text.configure(state="normal")
            self.text.delete("1.0","end")
            prose=re.sub(r"\x60{3}[\s\S]*?(?:\x60{3}|$)|https?://\S+","",answer).strip()
            if prose and self.read.get():
                self.busy(True,"Speaking…")
                self.speech("Speak",prose[:6000])
            else:
                self.next()
        self.later(check)

    def next(self):
        if self.auto.get():
            self.later(self.listen,600)
        else:
            self.stop("Reply received · microphone off")
