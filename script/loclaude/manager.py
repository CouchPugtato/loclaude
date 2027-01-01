"""Loclaude's Windows llama.cpp lifecycle. Only the recorded child may be stopped."""
import json
import msvcrt
import os
import subprocess as sp
import sys
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from urllib.request import build_opener, ProxyHandler
import psutil

ROOT = Path(os.environ["LOCALAPPDATA"]) / "Loclaude"
WORKER = "--worker" in sys.argv[3:]
HOME = ROOT / "worker" if WORKER else ROOT
HOME.mkdir(exist_ok=True)
LM = Path.home() / ".lmstudio"
BACKENDS = LM / "extensions/backends"
RUNTIME = BACKENDS / "llama.cpp-win-x86_64-nvidia-cuda12-avx2-2.89.0"
EXE = RUNTIME / "llama-server.exe"
PORT = 18275 if WORKER else 18274
QWEN = "qwen4-35b-a3b"
PROJECTORS = {
    QWEN: "mmproj-Qwen4-35B-A3B-BF16.gguf",
    "qwen3.5-9b": "mmproj-Qwen3.5-9B-BF16.gguf",
    "qwen3-vl-4b-instruct": "mmproj-Qwen3-VL-4B-Instruct-F16.gguf",
}
MODELS = {
    QWEN: ("Qwen4 35B A3B", "Qwen4-35B-A3B-Q4_K_M.gguf", 49152),
    "qwen3.5-9b": ("Qwen3.5 9B", "Qwen3.5-9B-Q4_K_M.gguf", 32768),
    "qwen3-vl-4b-instruct": ("Qwen3 VL 4B", "Qwen3-VL-4B-Instruct-Q4_K_M.gguf", 16384),
    "gpt-oss-20b": ("GPT OSS 20B", "gpt-oss-20b-MXFP4.gguf", 32768),
}
DEFAULTS = dict(startup=False, demand=True, idle=15, exit=True, switch=True,
                keep=False, gpu=0, model=QWEN, supervisor=True, worker=False,
                worker_gpu=1, worker_model="qwen3-vl-4b-instruct",
                worker_review=True, worker_research=False, worker_code_review=False)
http = build_opener(ProxyHandler({}))


def read(name, directory=HOME):
    try:
        return json.loads((directory / name).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}


def save(name, data):
    tmp = HOME / f"{name}.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, HOME / name)


def settings():
    cfg = DEFAULTS | read("settings.json", ROOT)
    if WORKER:
        cfg.update(primary_gpu=cfg["gpu"], gpu=cfg["worker_gpu"], model=cfg["worker_model"])
    return cfg


@contextmanager
def lock():
    with (HOME / "server.lock").open("a+b") as f:
        until = time.monotonic() + 210
        while True:
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() > until:
                    raise RuntimeError("Another model operation is still running.")
                time.sleep(.25)
        try:
            yield
        finally:
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def api(route):
    with http.open(f"http://127.0.0.1:{PORT}/{route}", timeout=2) as r:
        return json.load(r)


def serving():
    if not any(conn.laddr.port == PORT and conn.status == psutil.CONN_LISTEN
               for conn in psutil.net_connections(kind="tcp4")):
        return None
    try:
        return api("v1/models")["data"][0]["id"]
    except OSError as e:
        if getattr(getattr(e, "reason", None), "winerror", None) == 10061:
            return None
        raise


def owned(state):
    if not state:
        return None
    try:
        proc = psutil.Process(state["pid"])
        if (proc.create_time() == state["born"] and Path(proc.exe()) == EXE
                and proc.cmdline()[1:] == state["args"]):
            return proc
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass
    return None


def activity(state):
    slots = api("slots")
    if not slots:
        raise RuntimeError("Cannot confirm server activity.")
    tasks = [slot.get("id_task") for slot in slots]
    busy = any(slot["is_processing"] for slot in slots)
    if busy or tasks != state.get("tasks"):
        state.update(tasks=tasks, used=time.time())
        save("server.json", state)
    return busy


def stop(state):
    proc = owned(state)
    if not proc:
        raise RuntimeError("This server is not managed by Loclaude.")
    if activity(state):
        raise RuntimeError("Generation in progress. Try again after it finishes.")
    proc.terminate()
    proc.wait(10)
    save("server.json", {})


def gpus():
    result = sp.check_output(["nvidia-smi", "--query-gpu=index,uuid,name,memory.used,memory.total",
                              "--format=csv,noheader,nounits"], creationflags=sp.CREATE_NO_WINDOW,
                             timeout=5, text=True)
    return {int(i): (uuid, name, used, total)
            for i, uuid, name, used, total in (line.split(", ") for line in result.splitlines())}


def load(model, manual=False):
    with lock():
        cfg = settings()
        state = read("server.json")
        if WORKER:
            if not cfg["worker"] or model != cfg["model"] or cfg["gpu"] == cfg["primary_gpu"]:
                raise RuntimeError("Secondary GPU disabled or allocation changed.")
            if model not in ("qwen3-vl-4b-instruct", "qwen3.5-9b"):
                raise RuntimeError("Unsupported worker model.")
        if WORKER or cfg["worker"]:
            other = read("server.json", ROOT if WORKER else ROOT / "worker")
            if owned(other) and other["gpu"] == gpus()[cfg["gpu"]][1]:
                raise RuntimeError("The other model already uses that GPU. Choose another GPU.")
        current = serving()
        if WORKER and current and not owned(state):
            raise RuntimeError("Worker port already in use by another server.")
        needs_projector = model in PROJECTORS and "--mmproj" not in state.get("args", [])
        if WORKER and current and state.get("uuid") != gpus()[cfg["gpu"]][0]:
            raise RuntimeError("Waiting for the previous worker to unload.")
        if current == model and not needs_projector:
            if owned(state):
                # A follow-up tool step can arrive after the GUI has exited.
                # It must not cancel the pending unload.
                state.update(used=time.time(), requested=time.time())
                if manual:
                    state["pending"] = False
                save("server.json", state)
            return
        if not manual and not cfg["demand"]:
            raise RuntimeError("Load the model in Model Management or enable on-demand loading.")
        if current and current != model and not cfg["switch"]:
            raise RuntimeError("Unload the current model first or enable model switching.")
        name, filename, ctx = MODELS[model]
        weights = next((LM / "models").glob("*/*/" + filename), None)
        if not weights or not EXE.exists():
            raise RuntimeError(f"Missing weights or runtime for {name}.")
        uuid, gpu, used, total = gpus()[cfg["gpu"]]
        if WORKER:
            ctx = min(ctx, 16384)
            minimum = 4500 if model == "qwen3-vl-4b-instruct" else 6200
            if not current and int(total) - int(used) < minimum:
                raise RuntimeError("Insufficient free VRAM for the background model.")
        env = os.environ.copy()
        env["CUDA_VISIBLE_DEVICES"] = uuid
        env["PATH"] = f"{RUNTIME};{BACKENDS / 'vendor/win-llama-cuda12-vendor-v2'};{env['PATH']}"
        args = ["-m", str(weights), "--alias", model, "--host", "127.0.0.1", "--port", str(PORT),
                "-c", str(ctx), "-np", "1", "-t", "12", "--fit", "on", "--fit-target", "1500",
                "--device", "CUDA0", "--jinja", "--no-webui", "-ngl", "99"]
        if model in PROJECTORS:
            projector = weights.with_name(PROJECTORS[model])
            if not projector.is_file():
                raise RuntimeError(f"Missing vision projector: {projector}")
            args += ["--mmproj", str(projector)]
        if model == QWEN:
            args += ["--override-tensor", ".*ngram.*=CPU", "--n-cpu-moe", "18"]
        if current:
            stop(state)
        with (HOME / "server.log").open("wb") as log:
            child = sp.Popen([str(EXE), *args], cwd=RUNTIME, env=env, stdin=sp.DEVNULL,
                             stdout=log, stderr=log, creationflags=sp.CREATE_NO_WINDOW)
        try:
            state = dict(pid=child.pid, born=psutil.Process(child.pid).create_time(),
                         args=args, model=model, gpu=gpu, uuid=uuid, used=time.time(), loading=True)
            save("server.json", state)
            until = time.monotonic() + 180
            while child.poll() is None and time.monotonic() < until:
                time.sleep(.5)
                try:
                    if serving() == model and child.poll() is None:
                        state.update(loading=False, used=time.time())
                        save("server.json", state)
                        monitor_child(child.pid)
                        return
                except OSError:
                    pass
            raise RuntimeError(f"{name} failed to load. See {HOME / 'server.log'}")
        except BaseException:
            if child.poll() is None:
                child.terminate()
            save("server.json", {})
            raise


def monitor_child(pid):
    sp.Popen([sys.executable, __file__, "monitor", str(pid)] + (["--worker"] if WORKER else []), stdin=sp.DEVNULL,
             stdout=sp.DEVNULL, stderr=sp.DEVNULL, creationflags=sp.CREATE_NO_WINDOW)


def desktop_running():
    # PID and creation time distinguish a reopened GUI from a recycled PID.
    gui = read("desktop.json", ROOT)
    if not gui:
        return False
    try:
        return psutil.Process(gui["pid"]).create_time() == gui["born"]
    except psutil.NoSuchProcess:
        return False


def retire_on_exit(state):
    """Called under the server lock. Never terminate a busy or unowned server."""
    if not settings()["exit"] or not owned(state):
        return
    state["pending"] = True
    save("server.json", state)
    try:
        if time.time() - state.get("requested", 0) >= 3 and not activity(state):
            stop(state)
    except (OSError, RuntimeError, ValueError, KeyError):
        pass  # The monitor retries when the slots endpoint becomes available.


def monitor(pid):
    # The desktop's watcher can die with its Windows job. Also watch from
    # the independently managed server, but leave phone-only starts alone.
    seen = desktop_running()
    while True:
        time.sleep(5)
        with lock():
            state = read("server.json")
            if state.get("pid") != pid or not owned(state):
                return
            cfg = settings()
            try:
                running = desktop_running()
                if seen and not running and cfg["exit"]:
                    state["pending"] = True
                    save("server.json", state)
                if running and not seen and state.get("pending"):
                    state["pending"] = False
                    save("server.json", state)
                seen = running
                if activity(state):
                    continue
                if time.time() - state.get("requested", 0) < 3:
                    continue
                expired = cfg["idle"] and time.time() - state["used"] >= cfg["idle"] * 60
                retire = WORKER and (not cfg["worker"] or cfg["gpu"] == cfg["primary_gpu"]
                                     or state["model"] != cfg["model"] or state.get("uuid") != gpus()[cfg["gpu"]][0])
                if retire or state.get("pending") or (expired and not cfg["keep"]):
                    stop(state)
                    return
            except (OSError, RuntimeError, ValueError, KeyError):
                continue  # Never infer inactivity from an unavailable slots endpoint.


def desktop(pid):
    app = psutil.Process(pid)
    save("desktop.json", dict(pid=pid, born=app.create_time()))
    cfg = settings()
    if cfg["startup"]:
        try:
            load(cfg["model"], manual=True)
        except Exception:
            log_error()
    app.wait()
    if desktop_running():
        return
    if settings()["exit"] and (ROOT / "worker/server.json").exists():
        sp.run([sys.executable, __file__, "retire", "idle", "--worker"], creationflags=sp.CREATE_NO_WINDOW)
    with lock():
        retire_on_exit(read("server.json"))


def log_error():
    with (HOME / "manager.log").open("a", encoding="utf8") as log:
        traceback.print_exc(file=log)


CONFIG = Path.home() / ".config/opencode/opencode.json"


def save_limits(values):
    config = CONFIG
    defaults = read("cycle-defaults.json", Path(__file__).parent)
    if values.keys() != defaults.keys() or any(type(n) is not int or not 1 <= n <= 2147483647 for n in values.values()):
        raise ValueError("Enter a positive whole number for every agent.")
    data = read(config.name, config.parent)
    for agent, steps in values.items():
        data["agents"][agent]["steps"] = steps
    tmp = config.with_suffix(f".{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, config)
    finally:
        tmp.unlink(missing_ok=True)


def edit_limits(root, bg, muted, accent):
    import tkinter as tk
    from tkinter import ttk, messagebox

    try:
        defaults = read("cycle-defaults.json", Path(__file__).parent)
        agents = read(CONFIG.name, CONFIG.parent)["agents"]
    except (OSError, ValueError, KeyError):
        messagebox.showerror("Agent step limits", "Could not load " + str(CONFIG), parent=root)
        return
    panel = tk.Toplevel(root, bg=bg)
    panel.title("Loclaude  /  Agent step limits")
    panel.transient(root)
    panel.resizable(False, False)
    box = ttk.Frame(panel, padding=20)
    box.pack()
    ttk.Label(box, text="Agent step limits", foreground=accent, font=("Segoe UI", 14, "bold")).grid(row=0, columnspan=2, sticky="w")
    ttk.Label(box, text="Maximum model steps per cycle · desktop and phone",
              foreground=muted).grid(row=1, columnspan=2, sticky="w", pady=(3, 12))
    fields = {}
    for row, (agent, default) in enumerate(defaults.items(), 2):
        title = "Coding" if agent == "build" else agent.title()
        ttk.Label(box, text=title).grid(row=row, column=0, sticky="w")
        value = tk.StringVar(panel, str(agents.get(agent, {}).get("steps", default)))
        fields[agent] = value
        ttk.Entry(box, textvariable=value, width=12, justify="right", foreground="#171719").grid(
            row=row, column=1, sticky="e", pady=4, ipady=3)
    ttk.Label(box, text="Coding can run one extra cycle when making progress. Changes apply to new runs.",
              wraplength=365, foreground=muted).grid(row=10, columnspan=2, sticky="w", pady=10)
    error = ttk.Label(box, foreground="#ffaaaa", wraplength=365)
    error.grid(row=11, columnspan=2, sticky="w")

    def reset():
        for agent, value in fields.items():
            value.set(str(defaults[agent]))
        error.configure(text="")

    def apply():
        try:
            save_limits({agent: int(value.get()) for agent, value in fields.items()})
        except ValueError:
            error.configure(text="Use whole numbers from 1 to 2,147,483,647.")
            return
        except (KeyError, OSError, TypeError):
            error.configure(text="Could not update opencode.json. Check the agent configuration.")
            return
        panel.destroy()

    actions = ttk.Frame(box)
    actions.grid(row=12, columnspan=2, sticky="ew", pady=(8, 0))
    ttk.Button(actions, text="Restore defaults", command=reset).pack(side="left")
    ttk.Button(actions, text="Save", command=apply).pack(side="right")
    ttk.Button(actions, text="Cancel", command=panel.destroy).pack(side="right", padx=6)
    panel.bind("<Escape>", lambda _: panel.destroy())
    panel.bind("<Return>", lambda _: apply())
    panel.grab_set()


def window():
    import tkinter as tk
    from tkinter import ttk
    from concurrent.futures import ThreadPoolExecutor

    root = tk.Tk()
    root.title("Loclaude  /  Model Management")
    root.configure(bg="#171719")
    root.resizable(False, False)
    root.tk.call("tk", "scaling", max(float(root.tk.call("tk", "scaling")), 1.35))
    style = ttk.Style(root)
    style.theme_use("clam")
    bg, fg, muted, accent = "#171719", "#f1f1f2", "#adadb5", "#93debd"
    style.configure(".", font=("Segoe UI", 10), background=bg, foreground=fg)
    style.configure("TButton", padding=(12, 7), background="#343438", borderwidth=0)
    style.map("TButton", background=[("active", "#45454b")], foreground=[("disabled", "#84848c")])
    style.configure("TCheckbutton", indicatorbackground="#303035", padding=(0, 4))
    style.map("TCheckbutton", background=[("active", bg)], indicatorbackground=[("selected", accent)])
    style.configure("TCombobox", arrowsize=14, padding=5, arrowcolor=fg)
    style.map("TCombobox", fieldbackground=[("readonly", "#303035")], background=[("readonly", "#303035")],
              foreground=[("readonly", fg)], selectbackground=[("readonly", "#303035")])
    frame = ttk.Frame(root, padding=(24, 18))
    frame.pack(fill="both", expand=True)
    cfg = settings()
    pool = ThreadPoolExecutor(max_workers=2)

    def label(value, size=10, color=fg, bold=False):
        item = ttk.Label(frame, text=value, foreground=color, wraplength=450,
                         font=("Segoe UI", size, "bold" if bold else "normal"))
        item.pack(anchor="w", pady=3)
        return item

    heading = ttk.Frame(frame)
    heading.pack(fill="x")
    ttk.Label(heading, text="Model Management", font=("Segoe UI", 16, "bold")).pack(side="left")
    def open_panel():
        sp.Popen([sys.executable, "-B", str(Path(__file__).with_name("hub.py"))],
                 creationflags=sp.CREATE_NO_WINDOW)
    ttk.Button(heading, text="Control panel", command=open_panel).pack(side="right", padx=(6, 0))
    ttk.Button(heading, text="Agent step limits", command=lambda: edit_limits(root, bg, muted, accent)).pack(side="right")
    status = label("Checking local server…", 11, accent, True)
    detail = label("", color=muted)
    usage = label("", color=muted)
    def change(key, value):
        cfg[key] = value
        save("settings.json", cfg)

    def choice(title, key, values):
        line = ttk.Frame(frame)
        line.pack(fill="x", pady=5)
        ttk.Label(line, text=title).pack(side="left")
        combo = ttk.Combobox(line, state="readonly", width=30, values=list(values.values()))
        combo.current(list(values).index(cfg[key]) if cfg[key] in values else 0)
        combo.bind("<<ComboboxSelected>>", lambda e: change(key, list(values)[combo.current()]))
        combo.pack(side="right")
        return combo

    choice("Load model", "model", {key: spec[0] for key, spec in MODELS.items()})
    choice("GPU for next load", "gpu", {i: spec[1] for i, spec in gpus().items()})
    buttons = ttk.Frame(frame)
    buttons.pack(fill="x", pady=8)
    operation = None
    def run(action):
        nonlocal operation
        if operation is not None:
            return
        note.configure(text="Loading…" if action == "load" else "Unloading…", foreground=muted)
        def perform():
            if action == "load":
                load(cfg["model"], manual=True)
            else:
                with lock():
                    stop(read("server.json"))
        operation = pool.submit(perform)
        for button in (load_btn, unload_btn):
            button.state(["disabled"])

    load_btn = ttk.Button(buttons, text="Load model", command=lambda: run("load"))
    unload_btn = ttk.Button(buttons, text="Unload", command=lambda: run("unload"))
    load_btn.pack(side="left")
    unload_btn.pack(side="left", padx=8)
    note = label("Select the same model in the chat picker to use it.", 9, muted)
    ttk.Separator(frame).pack(fill="x", pady=12)
    label("Automatic loading", 11, bold=True)
    intervals = {1: "1 minute", **{n: f"{n} minutes" for n in (*range(2, 11), 15, 30, 60, 120)}, 0: "Never"}
    choice("Idle unload", "idle", intervals)
    for key, title in [("startup","Load selected model when Loclaude starts"),
                       ("demand","Load on demand, including mobile requests"),
                       ("switch","Unload previous model when switching"),
                       ("keep","Keep loaded while idle"),
                       ("exit","Unload on desktop exit after generation finishes")]:
        var = tk.BooleanVar(value=cfg[key])
        ttk.Checkbutton(frame, text=title, variable=var, command=lambda k=key,v=var: change(k,v.get())).pack(anchor="w")
    def allocation():
        panel = tk.Toplevel(root)
        panel.title("Loclaude  /  Supervision")
        panel.configure(bg=bg)
        box = ttk.Frame(panel, padding=20)
        box.pack(fill="both")
        def check(key, title):
            v = tk.BooleanVar(value=cfg[key])
            ttk.Checkbutton(box, text=title, variable=v, command=lambda: change(key, v.get())).pack(anchor="w")
        check("supervisor", "Detect loops and pause stalled sessions (CPU)")
        ttk.Separator(box).pack(fill="x", pady=10)
        ttk.Label(box, text="Secondary GPU · on demand only", foreground=accent).pack(anchor="w")
        def select(key, options):
            field = ttk.Combobox(box, state="readonly", width=40, values=list(options.values()))
            field.pack(fill="x", pady=5)
            if cfg[key] in options:
                field.current(list(options).index(cfg[key]))
            field.bind("<<ComboboxSelected>>", lambda e: change(key, list(options)[field.current()]))
        select("worker_gpu", {i: f"GPU {i} · {spec[1]}" for i, spec in gpus().items()})
        select("worker_model", {k: MODELS[k][0] for k in ("qwen3-vl-4b-instruct", "qwen3.5-9b")})
        check("worker_review", "Assess suspected loops and summarize progress")
        check("worker_research", "Route researcher and explorer subagents")
        check("worker_code_review", "Route reviewer subagents")
        ttk.Label(box, text="Enable only after the PSU upgrade. Choose a different GPU from the primary model.",
                  wraplength=340, foreground=muted).pack(anchor="w", pady=8)
        check("worker", "Enable secondary GPU")
        worker_status = ttk.Label(box, foreground=muted)
        worker_status.pack(anchor="w")
        def update_worker():
            if not panel.winfo_exists():
                return
            worker = read("server.json", ROOT / "worker")
            if owned(worker):
                text = MODELS[worker["model"]][0] + " on " + worker["gpu"]
            else:
                text = "Waiting for work" if cfg["worker"] else "Off"
            worker_status.configure(text=text)
            panel.after(2500, update_worker)
        update_worker()
        ttk.Button(box, text="Done", command=panel.destroy).pack(anchor="e", pady=6)
    from memory import editor
    controls = ttk.Frame(frame)
    controls.pack(fill="x", pady=5)
    ttk.Button(controls, text="Supervision and secondary GPU", command=allocation).pack(side="left", expand=True, fill="x")
    ttk.Button(controls, text="Personal memory", command=lambda: editor(root, bg, muted, accent)).pack(side="right", padx=(6, 0))
    label("For phone access after quitting, enable Keep running in the background in desktop Settings. Closing to the tray is not quitting.", 9, muted)

    def snapshot():
        state = read("server.json")
        managed = bool(owned(state))
        devices = gpus()
        gpu = devices[cfg["gpu"]]
        if managed:
            gpu = next((v for v in devices.values() if v[1] == state["gpu"]), gpu)
        memory = f"{gpu[1]}   ·   {int(gpu[2])/1024:.1f} / {int(gpu[3])/1024:.1f} GB VRAM (total usage)"
        if managed and state.get("loading"):
            return "Loading…", state["model"], memory, False
        model = serving()
        if not model:
            return "Unloaded", "Ready for a local request", memory, False
        if not managed:
            return model, "External server · Loclaude will leave it running", memory, False
        busy = any(slot["is_processing"] for slot in api("slots"))
        left = max(0, int(cfg["idle"] * 60 - time.time() + state["used"]))
        timer = "Keep loaded" if cfg["keep"] or not cfg["idle"] else f"Idle unload in {left//60}:{left%60:02}"
        name, _, ctx = MODELS[model]
        return name + ("  ·  Generating" if busy else "  ·  Loaded"), f"{ctx:,} context   ·   " + ("Active" if busy else timer), memory, not busy

    def refresh(future):
        nonlocal operation
        if operation and operation.done():
            error = operation.exception()
            note.configure(text=str(error) if error else "Done", foreground="#ffb398" if error else accent)
            operation = None
        if not future.done():
            root.after(150, refresh, future)
            return
        try:
            title, info, memory, can_stop = future.result()
            status.configure(text=title)
            detail.configure(text=info)
            usage.configure(text=memory)
        except Exception as error:
            status.configure(text="Checking server…")
            detail.configure(text=str(error))
            can_stop = False
        load_btn.state(["disabled" if operation else "!disabled"])
        unload_btn.state(["!disabled" if can_stop and not operation else "disabled"])
        root.after(1500, lambda: refresh(pool.submit(snapshot)))

    refresh(pool.submit(snapshot))
    root.mainloop()
    pool.shutdown(wait=False)


if __name__ == "__main__":
    try:
        action = sys.argv[1]
        if action == "window":
            window()
        elif action == "desktop":
            desktop(int(sys.argv[2]))
        elif action == "monitor":
            monitor(int(sys.argv[2]))
        elif action == "retire" and WORKER:
            with lock():
                retire_on_exit(read("server.json"))
        elif action == "ensure":
            load(sys.argv[2])
    except Exception:
        log_error()
        raise

