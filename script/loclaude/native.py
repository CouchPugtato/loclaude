"""Allowlisted operations for the native desktop plugin. One JSON request per process."""
import json
import re
import shutil
import sys
import uuid
from pathlib import Path

import extensions as ext
import hub
import manager as lm
import memory
import voice

HERE = Path(__file__).resolve().parent
FLAGS = ("recall", "auto", "curate", "history")


def dashboard():
    rows = hub.sessions()
    active = {r["id"] for r in rows if r["status"] == "Running"}
    parents = {r["parent_id"] for r in rows if r["id"] in active}
    selected = [r for r in rows if r["id"] in active | parents or r["parent_id"] in active]
    for row in rows:
        if len(selected) >= 32:
            break
        if row not in selected:
            selected.append(row)
    # A fresh helper has no previous CPU sample.
    return dict(rows=selected, hardware=hub.hardware(.12), running=len(active))


def settings():
    cfg = lm.settings()
    try:
        gpus = {str(k): v[1] for k,v in lm.gpus().items()}
    except (lm.sp.SubprocessError, OSError):
        gpus = {}
    defaults = lm.read("cycle-defaults.json", HERE)
    agents = ext.read()["agents"]
    return dict(cfg=cfg, gpus=gpus, models={k:v[0] for k,v in lm.MODELS.items()},
                defaults=defaults, limits={k:agents[k].get("steps",v) for k,v in defaults.items()})


def configure(req):
    key, value = req["key"], req["value"]
    if key not in lm.DEFAULTS or type(value) is not type(lm.DEFAULTS[key]):
        raise ValueError("Invalid setting")
    if key in ("gpu","worker_gpu") and value not in lm.gpus():
        raise ValueError("GPU unavailable")
    if key=="idle" and value not in (*range(11),15,30,60,120):
        raise ValueError("Invalid idle interval")
    if key=="model" and value not in lm.MODELS:
        raise ValueError("Invalid model")
    if key=="worker_model" and value not in ("qwen3-vl-4b-instruct","qwen3.5-9b"):
        raise ValueError("Invalid worker model")
    with lm.lock():
        cfg = lm.settings()
        cfg[key] = value
        if cfg["worker"] and cfg["gpu"] == cfg["worker_gpu"]:
            raise ValueError("Select separate GPUs before enabling the worker.")
        lm.save("settings.json",cfg)
    return settings()


def notes(req):
    db = memory.connect()
    with db:
        if "flag" in req:
            key = req["flag"]
            if key not in FLAGS or type(req["value"]) is not bool:
                raise ValueError("Invalid memory setting")
            db.execute("insert or replace into preferences values(?,?)",(key,req["value"]))
            if key != "history" and not req["value"]:
                db.execute("delete from review")
        if "note" in req:
            note = req["note"]
            text = req.get("text","").strip()
            if not req.get("delete") and (not 1 <= len(text) <= 240 or memory.SECRET.search(text)):
                raise ValueError("Use 1–240 characters and omit sensitive data.")
            if note:
                db.execute("delete from review")
                result = db.execute("delete from notes where id=? and text=?",(note,req["original"])) if req.get("delete") else db.execute(
                    "update notes set text=?, source='manual', vector=null where id=? and text=?",(text,note,req["original"]))
                if result.rowcount != 1:
                    raise ValueError("Note changed. Refresh first.")
            elif not req.get("delete"):
                db.execute("insert into notes(text,source) values(?,'manual')",(text,))
    return dict(flags={k:memory.enabled(db,k) for k in FLAGS},
                rows=db.execute("select id,text,source from notes order by id desc").fetchall())


def extensions(req):
    action = req.get("action")
    if action in ("toggle","edit","details"):
        row = next((r for r in ext.extensions() if list(r[:3])==req["row"]),None)
        if not row:
            raise ValueError("Extension changed. Refresh first.")
        if action=="details":
            return row[3] if row[0]=="MCP" else str(row[3])
        if action=="toggle":
            ext.update(*row)
        elif row[0]=="MCP":
            ext.update(*row,json.loads(req["config"]))
    elif action=="add":
        if not re.fullmatch(r"[\w.-]+",req["name"]):
            raise ValueError("Invalid server name")
        ext.update("MCP",req["name"],"Off",None,json.loads(req["config"]))
    elif action in ("Skill","Plugin"):
        folder=Path(req["folder"]).resolve(strict=True)
        if action=="Skill":
            dest=ext.CONFIG.parent/"skills"/folder.name
            if not (folder/"SKILL.md").is_file() or dest.is_relative_to(folder) or dest.exists():
                raise ValueError("Choose a new skill folder containing SKILL.md.")
            shutil.copytree(folder,dest,symlinks=True)
        else:
            if not any((folder / f).is_file() for f in ("index.js","index.ts","package.json")):
                raise ValueError("Select a backend plugin with an entry point.")
            ext.update("Plugin",folder.as_posix(),"Off",folder.as_posix())
    return [r[:3] for r in ext.extensions()]


def handle(req):
    op=req["op"]
    if op=="speech-path":
        return str(voice.SPEECH)
    if op=="dashboard":
        return dashboard()
    if op=="memory":
        return notes(req)
    if op=="extensions":
        return extensions(req)
    if op=="settings":
        return configure(req) if "key" in req else settings()
    if op=="limits":
        lm.save_limits(req["limits"])
        return settings()
    if op=="load":
        lm.load(lm.settings()["model"],manual=True)
    elif op=="unload":
        with lm.lock():
            lm.stop(lm.read("server.json"))
    elif op=="voice-send":
        sid=req["session"]
        if not any(r["id"]==sid and r["status"]!="Running" and not r["parent_id"] for r in hub.sessions()):
            raise ValueError("Select an idle local conversation first.")
        mid="msg_"+uuid.uuid4().hex
        voice.send(sid,req["text"],mid)
        return mid
    elif op=="reply":
        return voice.reply(hub.DB,req["session"],req["message"])
    else:
        raise ValueError("Unknown panel action")
    return dashboard()


if __name__=="__main__":
    try:
        print(json.dumps({"result":handle(json.loads(sys.stdin.buffer.read()))}))
    except Exception as error:
        print(json.dumps({"error":str(error)[:250]}))

