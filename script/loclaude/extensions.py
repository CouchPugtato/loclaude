"""Manage global extensions without starting a server or executing extension code."""
import json
import os
import re
import shutil
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from urllib.parse import urlparse

CONFIG = Path.home() / ".config/opencode/opencode.json"
CORE = Path(__file__).resolve().parent
OFF = CONFIG.parent / "loclaude-disabled.json"


def read(file=CONFIG):
    return json.loads(file.read_text(encoding="utf-8-sig"))


def write(file, value):
    temp = file.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temp, file)


def package(entry):
    return entry if isinstance(entry, str) else entry["package"]


def extensions():
    cfg = read()
    for name, item in cfg.get("mcp", {}).get("servers", {}).items():
        yield "MCP", name, "Off" if item.get("disabled") else "On", item
    active = {package(x): x for x in cfg.get("plugins", [])}
    for name, entry in active.items():
        yield "Plugin", name, "Core" if Path(name).resolve() == CORE else "On", entry
    for name, entry in (read(OFF) if OFF.exists() else {}).items():
        if name not in active:
            yield "Plugin", name, "Off", entry
    for folder in sorted((CONFIG.parent / "skills").glob("*")):
        for file, state in [("SKILL.md", "On"), ("SKILL.md.disabled", "Off")]:
            if (folder / file).is_file():
                yield "Skill", folder.name, state, folder / file


def update(kind, name, state, item, replacement=None):
    if state == "Core":
        raise ValueError("Loclaude requires this plugin.")
    if kind == "Skill":
        item.rename(item.with_name("SKILL.md.disabled" if state == "On" else "SKILL.md"))
        return
    cfg = read()
    if kind == "MCP":
        servers = cfg.setdefault("mcp", {}).setdefault("servers", {})
        if servers.get(name) != item:
            raise ValueError("Server changed. Refresh and try again.")
        if replacement is not None:
            if not isinstance(replacement, dict):
                raise ValueError("Expected a JSON object.")
            cmd = replacement.get("command")
            url = urlparse(str(replacement.get("url", "")))
            if replacement.get("type") == "local":
                if not isinstance(cmd, list) or not cmd or not all(isinstance(s, str) and s for s in cmd):
                    raise ValueError("Local servers need a command array.")
            elif replacement.get("type") != "remote" or url.scheme not in ("http","https") or not url.hostname:
                raise ValueError("Expected a local command or remote HTTP(S) URL.")
            replacement["disabled"] = state != "On"
            servers[name] = replacement
        else:
            servers[name]["disabled"] = state == "On"
    else:
        plugins = cfg.setdefault("plugins", [])
        if state == "On":
            disabled = read(OFF) if OFF.exists() else {}
            disabled[name] = item
            plugins.remove(item)
            write(OFF, disabled)
        elif not any(package(p) == name for p in plugins):
            plugins.append(item)
    shutil.copy2(CONFIG, CONFIG.with_suffix(".before-extensions.json"))
    write(CONFIG, cfg)


def panel(frame):
    bar = ttk.Frame(frame)
    bar.pack(fill="x", pady=8)
    query = tk.StringVar(frame)
    ttk.Label(bar, text="Filter").pack(side="left")
    ttk.Entry(bar, textvariable=query, width=28).pack(side="left", padx=8)
    table = ttk.Treeview(frame, columns=("kind","name","state"), show="headings", selectmode="browse")
    for k, label, width in [("kind","Type",95),("name","Global extension",470),("state","Status",85)]:
        table.heading(k, text=label)
        table.column(k, width=width, stretch=k=="name")
    scroll = ttk.Scrollbar(frame, command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    actions = ttk.Frame(frame)
    ttk.Label(frame, text="Use trusted sources only. Enabled code can run with your Windows permissions. Changes may require a service restart.",
              wraplength=710, foreground="#b0b0bb").pack(side="bottom", anchor="w", pady=8)
    actions.pack(side="bottom", fill="x", pady=6)
    scroll.pack(side="right", fill="y")
    table.pack(fill="both", expand=True)
    items = {}

    def refresh(*_):
        table.delete(*table.get_children())
        items.clear()
        for row in extensions():
            if query.get().lower() in " ".join(row[:3]).lower():
                items[table.insert("", "end", values=row[:3])] = row

    def selected():
        if not table.selection():
            raise ValueError("Select an extension first.")
        return items[table.selection()[0]]

    def toggle():
        row = selected()
        if row[2] == "Off" and not messagebox.askyesno("Enable extension", f"Trust and enable {row[1]}?", parent=frame):
            return
        update(*row)

    def configure(row=None):
        if row:
            kind, name, state, item = row
            if kind == "Skill":
                os.startfile(str(item.parent))
                return
            if kind == "Plugin":
                messagebox.showinfo("Plugin source", name, parent=frame)
                return
        else:
            name = simpledialog.askstring("Add MCP", "Server name", parent=frame)
            if not name:
                return
            if not re.fullmatch(r"[\w.-]+", name):
                raise ValueError("Use letters, numbers, dots, dashes or underscores.")
            state, item = "Off", None
        dialog = tk.Toplevel(frame)
        dialog.title("MCP configuration  /  " + name)
        dialog.transient(frame.winfo_toplevel())
        editor = tk.Text(dialog, bg="#242428", fg="white", insertbackground="white", width=72, height=20)
        editor.pack(fill="both", expand=True)
        editor.insert("1.0", json.dumps(item or {"type":"local","command":["python","server.py"]}, indent=2))
        def save():
            try:
                update("MCP",name,state,item,json.loads(editor.get("1.0","end")))
                dialog.destroy()
                refresh()
            except (OSError, ValueError) as exc:
                messagebox.showerror("MCP", str(exc), parent=dialog)
        ttk.Button(dialog, text="Save" if item else "Save disabled", command=save).pack(fill="x")
        dialog.grab_set()

    def install(skill):
        source = filedialog.askdirectory(parent=frame, title="Select skill folder" if skill else "Select local backend plugin folder")
        if not source:
            return
        folder = Path(source)
        if not messagebox.askyesno("Install extension", f"Trust and enable this folder?\n{folder}", parent=frame):
            return
        if skill:
            if not (folder / "SKILL.md").is_file():
                raise ValueError("Select a folder containing SKILL.md.")
            dest = CONFIG.parent / "skills" / folder.name
            if dest.is_relative_to(folder) or dest.exists():
                raise ValueError("Choose a separate folder with a new skill name.")
            shutil.copytree(folder,dest,symlinks=True)
        else:
            if not any((folder / f).is_file() for f in ("index.js","index.ts","package.json")):
                raise ValueError("Select a backend plugin with an entry point.")
            update("Plugin",folder.as_posix(),"Off",folder.as_posix())

    def invoke(fn):
        try:
            fn()
            refresh()
        except (OSError, ValueError, KeyError) as exc:
            messagebox.showerror("Extensions",str(exc),parent=frame)
    for title, fn in [("Enable / disable",toggle),("Details / edit",lambda:configure(selected())),
                      ("Add MCP",configure),("Link plugin",lambda:install(False)),("Install skill",lambda:install(True)),("Refresh",refresh)]:
        ttk.Button(actions,text=title,command=lambda f=fn:invoke(f)).pack(side="left",padx=3)
    query.trace_add("write",refresh)
    refresh()
