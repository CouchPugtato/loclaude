const plugin = require("@opencode/plugin");
const ui = require("@opencode/ui");

// Resolve the installed backend from global configuration, never the current repository.
const bootstrap = [
    "from pathlib import Path",
    "import json,sys,runpy,site",
    "sys.path.append(site.getusersitepackages())",
    "cfg=json.loads((Path.home()/'.config/opencode/opencode.json').read_text(encoding='utf-8-sig'))",
    "folder=next(Path(p) for p in cfg['plugins'] if isinstance(p,str) and Path(p).is_absolute() and Path(p).name=='loclaude' and (Path(p)/'native.py').is_file())",
    "sys.path.insert(0,str(folder))",
    "runpy.run_path(str(folder/'native.py'),run_name='__main__')"
].join("\n");

module.exports = plugin.defineWindow((ctx) => {
    if (ctx.GetService("App").Platform !== "windows") return;
    const proc = ctx.GetService("Process");
    const sessions = ctx.GetService("Sessions");
    const layout = ctx.GetService("Layout");
    const dialog = ctx.GetService("Dialog");
    const audio = ctx.GetService("Audio");
    const rev = ctx.CreateSignal();
    const data = {}, busy = {}, errors = {};
    const fire = () => rev.Fire();
    const text = (s, muted=false) => ui.text(String(s), {size:13, color:muted?"text-muted":"text-base", wrap:true, shrink:true});
    const heading = s => ui.text(s, {size:14, weight:"semibold", color:"text-strong"});
    const col = children => ui.col({w:"full", gap:8}, children);
    const row = children => ui.row({w:"full",gap:6,align:"center"},children);
    const fill = () => ui.row({grow:1},[]);
    /** @param {ButtonVariant} [variant] */
    const button = (key,title,onPress,icon=undefined,variant="neutral",disabled=false) =>
        ui.button({key,text:title,onPress,icon,variant,disabled,size:"small"});
    const toggle = (key,title,value,fn) => row([text(title),fill(),ui.switch({key,checked:!!value,onChange:e=>fn(e.checked)})]);
    const card = children => ui.col({w:"full",gap:8,pad:12,radius:8,fill:"surface-1"},children);
    const scroll = (key,children) => ui.col({key,w:"full",h:"full",minH:0,scrollY:true,pad:14,gap:14},children);
    const confirm = (title,body) => dialog.ConfirmAsync({title,body});
    const graphs = {};
    async function call(op,args={}) {
        const out = await proc.RunAsync({program:"python.exe",args:["-I","-B","-c",bootstrap],
            stdin:JSON.stringify({op,...args}),timeout:op==="load"?410:20});
        if (!out.ok) throw Error(out.timedOut?"Request timed out":"Check the Loclaude installation and Python environment.");
        const parsed = JSON.parse(out.stdout);
        if (parsed.error) throw Error(parsed.error);
        return parsed.result;
    }
    async function refresh(id, args={}, op=id) {
        if (busy[id]) return;
        busy[id]=true;
        errors[id]="";
        if (op!==id || Object.keys(args).length) fire();
        try {
            data[id]=await call(op,args);
            if (id==="dashboard") {
                for (const line of data.dashboard.hardware.split("\n")) {
                    const match=/^(.+?)\s+(\d+(?:\.\d+)?)%/.exec(line);
                    if (!match) continue;
                    const key=match[1];
                    graphs[key]=((graphs[key]||"")+"▁▂▃▄▅▆▇█"[Math.min(7,Math.floor(Number(match[2])/12.5))]).slice(-28);
                }
            }
        } catch(e) { errors[id]=String(e); }
        busy[id]=false;
        fire();
    }
    function content(id,render) {
        if (!data[id] && !busy[id] && !errors[id]) setTimeout(()=>refresh(id),0);
        const nodes=[];
        if (errors[id]) nodes.push(text(errors[id]),button("retry-"+id,"Retry",()=>refresh(id),"refresh"));
        if (!data[id] && !errors[id]) nodes.push(text("Loading…",true));
        if (data[id]) nodes.push(...render(data[id]));
        return nodes;
    }

    function modelControls() {
        return row([button("load","Load model",()=>refresh("dashboard",{},"load"),"plus","neutral",!!busy.dashboard),
            button("unload","Unload",()=>refresh("dashboard",{},"unload"),undefined,"neutral",!!busy.dashboard)]);
    }
    function dashboard(d) {
        const nodes=[row([heading("Hardware"),fill(),button("models","Models",()=>layout.OpenSettings("models"),"models")])];
        for (const line of d.hardware.split("\n")) {
            const name=Object.keys(graphs).find(k=>line.startsWith(k));
            if (name) nodes.push(card([heading(name),text(line.slice(name.length).trim()),text(graphs[name],true)]));
            else nodes.push(text(line));
        }
        nodes.push(modelControls());
        const session=sessions.Routed();
        if (session && session.usage) {
            const u=session.usage;
            const used=u.input+u.cacheRead+u.cacheWrite+u.output;
            const model=session.usageProviderId && session.usageModelId && ctx.GetService("Models").Get(session.usageProviderId,session.usageModelId);
            nodes.push(text("Last step  ·  "+used+" tokens"+(model && model.contextLimit?"  /  "+model.contextLimit+" context":"")));
        }
        nodes.push(row([heading("Agents  ·  "+d.running+" running"),fill(),button("agents","Limits",()=>layout.OpenSettings("agents"))]));
        const seen=new Set();
        function append(r,depth) {
            if (seen.has(r.id)) return;
            seen.add(r.id);
            nodes.push(ui.col({key:r.id,pl:Math.min(depth,3)*14,gap:4,w:"full"},[
                row([heading((r.parent_id?"↳ ":"")+(r.agent||"Session")),text(r.status,true),fill(),
                    button("open-"+r.id,"Open",()=>ctx.GetService("Tabs").Open({sessionId:r.id,server:"local",focus:true}),undefined,"ghost")]),
                text(r.title||"Untitled"),text([r.model,r.tool?"Last tool  "+r.tool:"",r.tokens+" tokens"].filter(Boolean).join("   ·   "),true)
            ]));
            for (const child of d.rows) if (child.parent_id===r.id) append(child,depth+1);
        }
        for (const r of d.rows) if (!r.parent_id) append(r,0);
        for (const r of d.rows) append(r,0);
        return nodes;
    }

    const flags={recall:"Use relevant personal memories",auto:"Save facts from new messages",curate:"Review with idle Qwen",history:"Search history when asked"};
    async function editNote(id,original) {
        const value=await dialog.PromptAsync({title:id?"Edit memory":"New memory",initial:original,body:"Keep it short and omit sensitive data."});
        if (value) await refresh("memory",{note:id,original,text:value});
    }
    function memory(d) {
        const nodes=[row([heading("Personal memory"),fill(),button("note-new","Add",()=>editNote(0,""),"plus")]),
            card(Object.keys(flags).map(k=>toggle("memory-"+k,flags[k],d.flags[k],value=>refresh("memory",{flag:k,value}))))];
        if (!d.rows.length) nodes.push(text("No saved memories yet.",true));
        for (const [id,note,source] of d.rows) nodes.push(card([text(note),row([text(source,true),fill(),
            button("edit-"+id,"Edit",()=>editNote(id,note)),button("remove-"+id,"Delete",async()=>{
                if (await confirm("Delete memory?","The original conversation will remain.")) await refresh("memory",{note:id,original:note,delete:true});
            },undefined,"ghost")])]));
        return nodes;
    }

    let kind="MCP", draft=null;
    const config=ctx.CreateEditor("");
    async function add() {
        if (kind==="MCP") {
            const name=await dialog.PromptAsync({title:"New MCP server",placeholder:"Server name"});
            if (!name) return;
            draft={action:"add",name};
            config.SetText(JSON.stringify({type:"local",command:["python","server.py"]},null,2));
            fire();
            return;
        }
        const action=kind;
        const folder=await ctx.GetService("Workspace").PickDirectoryAsync();
        if (folder && await confirm("Trust and enable "+action+"?",folder+"\nCode can run with your Windows permissions."))
            await refresh("extensions",{action,folder});
    }
    function extensions(rows) {
        if (draft) return [heading(draft.name||draft.row[1]),text("MCP configuration · JSON",true),
            ui.field({key:"server-config",editor:config,multiline:true,h:260,w:"full"}),
            row([button("save-config",draft.name?"Save disabled":"Save",async()=>{
                await refresh("extensions",{...draft,config:config.Text()});
                if (!errors.extensions) { draft=null; config.SetText(""); fire(); }
            }),button("cancel-config","Cancel",()=>{draft=null;config.SetText("");fire();})])];
        const nodes=[ui.segmented({key:"kinds",items:["MCP","Plugin","Skill"].map(k=>({id:k,label:k==="MCP"?k:k+"s"})),
            value:kind,onChange:e=>{kind=e.value;fire();}}),
            row([heading(kind==="Plugin"?"Backend plugins":kind==="MCP"?"MCP servers":"Global skills"),fill(),
                button("install",kind==="Plugin"?"Link":"Add",add,"plus")]),
            text("Changes may require a service restart. Only enable sources you trust.",true)];
        for (const r of rows) {
            if (r[0]!==kind) continue;
            const key=kind+"-"+r[1];
            const controls=[text(r[2],true),fill()];
            if (kind==="MCP") controls.push(button(key+"-edit","Edit",async()=>{
                try {
                    const item=await call("extensions",{action:"details",row:r});
                    draft={action:"edit",row:r};
                    config.SetText(JSON.stringify(item,null,2));
                    fire();
                } catch(e) {errors.extensions=String(e);fire();}
            }));
            if (r[2]!=="Core") controls.push(ui.switch({key,checked:r[2]==="On",disabled:!!busy.extensions,onChange:async e=>{
                if (!e.checked || await confirm("Enable extension?",r[1]+" can run with your Windows permissions."))
                    await refresh("extensions",{action:"toggle",row:r});
            }}));
            nodes.push(card([text(r[1]),row(controls)]));
        }
        return nodes;
    }

    const modelFlags={startup:"Load on desktop startup",demand:"Load on demand, including mobile",switch:"Switch models automatically",
        keep:"Keep loaded while idle",exit:"Unload on desktop exit"};
    const agentFlags={supervisor:"Pause repeated tool loops",worker_review:"Review suspected loops",worker_research:"Route research and exploration",worker_code_review:"Route code review"};
    function settings(d,agents) {
        function change(key,value) { return refresh("settings",{key,value}); }
        function select(key,title,items) {
            const value=String(d.cfg[key]);
            return ui.settingsRow({id:key,title},ui.select({key,label:title,value,
                options:Object.keys(items).map(k=>({value:k,label:items[k]})),disabled:!!busy.settings,
                onChange:e=>change(key,typeof d.cfg[key]==="number"?Number(e.value):e.value)}));
        }
        function switches(flags) {
            return Object.keys(flags).map(key=>ui.settingsRow({id:key,title:flags[key]},
                ui.switch({key,checked:d.cfg[key],disabled:!!busy.settings,onChange:e=>change(key,e.checked)})));
        }
        if (!agents) {
            const idle={0:"Never"};
            for (const n of [1,2,3,4,5,6,7,8,9,10,15,30,60,120]) idle[n]=n+" min";
            const workers={};
            for (const k of ["qwen3-vl-4b-instruct","qwen3.5-9b"]) workers[k]=d.models[k];
            const rows=[select("model","Model",d.models)];
            if (Object.keys(d.gpus).length) rows.push(select("gpu","Primary GPU",d.gpus));
            rows.push(select("idle","Idle unload",idle),...switches(modelFlags));
            if (Object.keys(d.gpus).length>1) rows.push(select("worker_gpu","Secondary GPU",d.gpus));
            rows.push(select("worker_model","Worker model",workers),
                ui.settingsRow({id:"worker",title:"Secondary GPU",description:"Choose a different GPU. Enable only when the power supply is ready."},
                    ui.switch({key:"worker",checked:d.cfg.worker,onChange:async e=>{
                        if (!e.checked || await confirm("Enable secondary GPU?","Confirm the power supply is ready for both cards."))
                            await change("worker",e.checked);
                    }})));
            return [modelControls(),...(errors.dashboard?[text(errors.dashboard)]:[]),
                ...(data.dashboard?[text(data.dashboard.hardware.split("\n").slice(-2).join("\n"),true)]:[]),
                ui.settingsList({key:"model-options"},rows)];
        }
        const rows=switches(agentFlags);
        for (const key of Object.keys(d.limits)) {
            const title=key==="build"?"Coding":key[0].toUpperCase()+key.slice(1);
            rows.push(ui.settingsRow({id:"limit-"+key,title:title+" steps"},
                button("steps-"+key,String(d.limits[key]),async()=>{
                    const input=await dialog.PromptAsync({title:title+" steps",body:"Maximum model steps per cycle",initial:String(d.limits[key])});
                    if (input===null || input===undefined) return;
                    if (!/^[1-9][0-9]*$/.test(input) || Number(input)>2147483647) {
                        await dialog.AlertAsync({title:"Enter a positive whole number"}); return;
                    }
                    const limits={...d.limits};
                    limits[key]=Number(input);
                    await refresh("settings",{limits},"limits");
                })));
        }
        rows.push(ui.settingsRow({id:"restore",title:"Step limits"},button("restore","Restore defaults",async()=>{
            if (await confirm("Restore all step limits?","Replaces your custom agent limits."))
                await refresh("settings",{limits:d.defaults},"limits");
        })));
        return [ui.settingsList({key:"agent-options"},rows)];
    }

    const transcript=ctx.CreateEditor("");
    let voiceSession="", generation=0, recording=null, auto=false, speak=true, phase="", reply="";
    function stop() {
        generation++;
        if (recording) recording.Kill();
        recording=null;
        if (phase==="Speaking") audio.StopSpeaking();
        phase="";
        auto=false;
        fire();
    }
    function current(id) {
        const s=sessions.Routed();
        return s && s.id===id && s.serverId==="local" && layout.PanelState("voice",id)==="visible";
    }
    function fail(e) {
        stop();
        ctx.GetService("Toast").Error("Voice mode",String(e));
    }
    async function listen(id) {
        if (!current(id) || phase) return;
        const run=++generation;
        phase="Listening…";
        fire();
        try {
            const file=await call("speech-path");
            if (run!==generation || !current(id)) return;
            const handle=proc.Spawn({program:"powershell.exe",args:["-NoProfile","-NonInteractive","-File",file,"Listen"],timeout:60});
            recording=handle;
            let words="";
            handle.Output.Connect((stream,chunk)=>{if (stream==="stdout") words+=chunk;});
            const exit=await handle.WaitAsync();
            if (run!==generation) return;
            recording=null;
            phase="";
            if (!current(id)) return stop();
            if (exit.code!==0) throw Error("Check Windows speech language and microphone access.");
            if (!words.trim()) throw Error("No clear speech detected.");
            transcript.SetText(words.trim());
            fire();
            if (auto && /^stop (listening|voice mode)[.!?]?$/i.test(words.trim())) return stop();
            if (auto) await send(id);
        } catch(e) { if (run===generation) fail(e); }
    }
    async function send(id) {
        const words=transcript.Text().trim();
        if (!words || phase || !current(id)) return;
        const run=++generation;
        phase="Waiting for reply…";
        fire();
        try {
            const message=await call("voice-send",{session:id,text:words});
            if (run!==generation) return;
            transcript.SetText("");
            fire();
            async function check(attempt) {
                if (run!==generation) return;
                if (!current(id)) return stop();
                try {
                    const answer=await call("reply",{session:id,message});
                    if (run!==generation) return;
                    if (!current(id)) return stop();
                    if (answer===null && attempt<600) {
                        setTimeout(()=>check(attempt+1),1500);
                        return;
                    }
                    if (!answer) throw Error("Check the conversation for more details.");
                    reply=answer;
                    const prose=answer.replace(/\x60{3}[\s\S]*?(?:\x60{3}|$)|https?:\/\/\S+/g,"").trim().slice(0,6000);
                    if (speak && prose) {
                        phase="Speaking";
                        fire();
                        if (!await audio.SpeakAsync(prose) && run===generation) return stop();
                    }
                    if (run!==generation) return;
                    phase="";
                    fire();
                    if (auto) setTimeout(()=>{if (run===generation && auto) listen(id);},650);
                } catch(e) { if (run===generation) fail(e); }
            }
            setTimeout(()=>check(0),750);
        } catch(e) { if (run===generation) fail(e); }
    }
    function voice(id) {
        const s=sessions.Routed();
        if (!s || s.id!==id || s.serverId!=="local" || s.parentId) return [text("Open a local main conversation to use voice mode.")];
        return [heading(s.title||"Voice mode"),text(phase||"Microphone off",true),
            ui.field({key:"transcript",editor:transcript,multiline:true,h:112,w:"full",disabled:!!phase,placeholder:"Listen, review and send"}),
            row([button("listen","Listen",()=>listen(id),"waveform","neutral",!!phase||s.busy),
                button("send","Send",()=>send(id),undefined,"primary",!!phase||s.busy),
                button("stop","Stop",stop)]),
            toggle("speak","Speak replies",speak,v=>{speak=v;fire();}),
            toggle("handsfree","Hands-free",auto,async v=>{
                if (v && !await confirm("Enable hands-free sending?","After Listen, recognized speech goes directly to this chat with its existing permissions. Say “stop listening” or select Stop.")) return;
                auto=v && current(id);fire();
            }),
            text("Sending can load the selected model. Stop ends voice mode only. Handle approvals in the conversation.",true),
            ...(reply?[heading("Latest reply"),text(reply)]:[])];
    }
    /** @type {[string,string,IconName,(arg:any)=>UiNode[]][]} */
    const panels=[
        ["dashboard","Dashboard","monitor",dashboard],["extensions","Extensions","extensions",extensions],
        ["memory","Memory","brain",memory],["voice","Voice mode","waveform",voice]
    ];
    function open(id) {
        if (!sessions.Routed()) {
            ctx.GetService("Toast").Info("Open a conversation","Side panels attach to a session.");
            return;
        }
        layout.TogglePanel(id,{pane:"side"});
    }
    for (const [id,title,icon,render] of panels) {
        ctx.AddPanel({
            id,title,icon,width:420,pane:"side",
            onClose:()=>{
                if (id==="voice") stop();
                if (id==="extensions") {draft=null;config.SetText("");}
                if (id==="memory") delete data.memory;
            },
            render(view,p) {
                if (id==="voice" && p.active && voiceSession!==p.sessionId) {
                    voiceSession=p.sessionId;reply="";transcript.SetText("");
                }
                return view.Memo("loclaude-"+id,[rev.Version(),p.sessionId,p.active,transcript.Version(),config.Version()].join("/"),()=>{
                    if (!p.active) return null;
                    if (id==="voice") return scroll(id,voice(p.sessionId));
                    return scroll(id,[row([heading(title),fill(),button(id+"-reload","Refresh",()=>refresh(id),"refresh","ghost",!!busy[id])]),...content(id,render)]);
                });
            }
        });
    }
    ctx.AddSlot({id:"tools",at:"sidebar.section",render:view=>{
        const selected=panels.map(([id])=>layout.PanelState(id)==="visible");
        return view.Memo("loclaude-tools",selected.join("/"),()=>ui.col({w:"full",gap:2},
            panels.map(([id,title,icon],i)=>ui.row({
                key:"nav-"+id,role:"button",label:title,w:"full",minH:30,px:10,gap:9,align:"center",
                radius:6,hover:"surface-hover",selected:selected[i],onPress:()=>open(id)
            },[ui.icon(icon,{size:16,color:"icon-base"}),text(title)]))));
    }});
    ctx.AddSlot({id:"voice-button",at:"composer.toolbar",render:(view,p)=>p.sessionId?
        ui.iconButton({key:"loclaude-voice",icon:"voice-mic",variant:"ghost-muted",label:"Voice mode",help:"Voice mode",size:"small",onPress:()=>open("voice")}):null});
    for (const [id,title,icon] of [["models","Models","models"],["agents","Agents","brain"]]) {
        ctx.AddSettingsPage({id,title,icon,description:id==="models"?"Local models, GPU allocation and automatic loading.":"Agent step limits and loop supervision.",
            render:view=>view.Memo("settings-"+id,rev.Version(),()=>col(content("settings",d=>settings(d,id==="agents"))))});
    }
    sessions.RoutedChanged.Connect(()=>{
        stop();voiceSession="";transcript.SetText("");reply="";
    });
    setInterval(()=>{
        if ((phase || auto) && !current(voiceSession)) stop();
    },400);
    setInterval(()=>{
        if (layout.PanelState("dashboard")==="visible" && !busy.dashboard) refresh("dashboard");
    },4000);
});


