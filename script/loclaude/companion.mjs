import http from "node:http"
import fs from "node:fs/promises"
import path from "node:path"
import { homedir } from "node:os"
import { fileURLToPath } from "node:url"
import { randomUUID } from "node:crypto"

const general = fileURLToPath(new URL("../../../General", import.meta.url))
const settings = JSON.parse(await fs.readFile(new URL("../../../LocalData/companion.json", import.meta.url)))
const base = "http://127.0.0.1:28894"
const folder = path.join(process.env.LOCALAPPDATA, "Loclaude/permissions")
const modes = ["Ask","Safe","Full"]
const csrf = randomUUID()
const esc = text => String(text ?? "").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;")
const select = (name, values, current) => '<select name="'+name+'">'+values.map(v =>
  '<option value="'+esc(v)+'" '+(v === current ? "selected" : "")+'>'+(v === "default" ? "Auto" : esc(v))+'</option>').join("")+'</select>'
async function api(route, body) {
  const {password} = JSON.parse(await fs.readFile(path.join(homedir(),".config/opencode/service.json")))
  const response = await fetch(base+"/api/"+route, {
    method:body ? "POST":"GET", redirect:"error", signal:AbortSignal.timeout(10000),
    headers:{authorization:"Basic "+Buffer.from("opencode:"+password).toString("base64"),"content-type":"application/json"},
    body:body && JSON.stringify(body)
  })
  if (!response.ok) throw Error("OpenCode unavailable")
  if (response.status!==204) return (await response.json()).data
}
async function body(req, limit) {
  const chunks=[]
  let size=0
  for await(const chunk of req) {
    if ((size+=chunk.length)>limit) throw Error("Too large")
    chunks.push(chunk)
  }
  return Buffer.concat(chunks)
}
function fail(res,code) { res.writeHead(code); res.end(http.STATUS_CODES[code]) }

// Only the session route is mounted here. Preserve OpenCode authentication and streaming.
http.createServer(async (req,res)=>{
  try {
    const url = new URL(req.url,base)
    if (!/^\/api\/session(?:\/|$)/.test(url.pathname) || url.origin!==base) return fail(res,404)
    const headers={...req.headers}
    let data
    if (req.method==="POST" && /^\/api\/session\/?$/.test(url.pathname) && !headers["content-encoding"]) {
      const raw=await body(req,4*1024*1024)
      const input=JSON.parse(raw.toString()||"{}")
      if (!input.parentID && (!input.location || (input.location.directory &&
        Object.keys(input.location).length===1 && !path.relative(homedir(),input.location.directory)))) {
        input.location={directory:general}
        input.agent ??= "chat"
      }
      data=Buffer.from(JSON.stringify(input))
      delete headers["transfer-encoding"]
      headers["content-length"]=data.length
    }
    const proxy=http.request(url,{method:req.method,headers},up=>{
      res.writeHead(up.statusCode,up.headers)
      up.on("error",()=>res.destroy()).pipe(res)
    })
    proxy.on("error",()=>res.headersSent ? res.destroy() : fail(res,502))
    res.on("close",()=>proxy.destroy())
    if(data) proxy.end(data)
    else req.pipe(proxy)
  } catch { fail(res,400) }
}).listen(28905,"127.0.0.1")

// List regular documents only. Do not serve workspace configuration or follow junctions.
async function documents(){
  const files=[]
  async function walk(dir){
    for(const entry of await fs.readdir(path.join(general,dir),{withFileTypes:true})){
      if(entry.name.startsWith(".") || entry.isSymbolicLink()) continue
      const rel=path.join(dir,entry.name)
      if(entry.isDirectory()) await walk(rel)
      else if(entry.isFile() && /\.(md|markdown|txt|pdf|docx|xlsx|pptx|csv|rtf|html)$/i.test(rel)){
        const file=path.join(general,rel)
        if(await fs.realpath(file)!==file) continue
        files.push({rel,file,mtime:(await fs.stat(file)).mtimeMs})
      }
    }
  }
  for(const dir of ["Plans","Reports","Documents","Research","Chats"]) await walk(dir)
  return files.sort((a,b)=>b.mtime-a.mtime)
}
async function mode(id){
  try {return await fs.readFile(path.join(folder,id),"utf8")} catch(e){if(e.code==="ENOENT")return "Ask";throw e}
}
const css='body{font:16px system-ui;background:#151618;color:#eee;margin:auto;max-width:720px;padding:22px}h1{font-size:25px}h2{color:#abb4bd;font-size:17px;margin-top:30px}article,a{display:block;background:#24262a;padding:16px;border-radius:12px;margin:9px 0;overflow-wrap:anywhere}a{color:#a7dbff}small{color:#b1bac4;display:block;margin:6px 0 12px}form{display:flex;align-items:end;gap:10px;flex-wrap:wrap}label{font-size:13px;color:#c4cad2}select,button{display:block;margin-top:5px;padding:9px;font:16px system-ui;border:0;border-radius:8px;background:#383d44;color:white}button{background:#b5e5ce;color:#142421}'
http.createServer(async (req,res)=>{
  res.setHeader("Cache-Control","no-store")
  res.setHeader("X-Content-Type-Options","nosniff")
  res.setHeader("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
  try {
    if(req.headers["tailscale-user-login"]!==settings.login || req.headers.host!==settings.host) return fail(res,403)
    const url=new URL(req.url,"https://"+settings.host)
    if(req.method==="GET" && url.pathname==="/file"){
      const doc=(await documents()).find(d=>d.rel===url.searchParams.get("name"))
      if(!doc)return fail(res,404)
      const handle=await fs.open(doc.file,"r")
      res.setHeader("Content-Type","application/octet-stream")
      res.setHeader("Content-Disposition","attachment; filename*=UTF-8''"+encodeURIComponent(path.basename(doc.rel)).replaceAll("'","%27"))
      handle.createReadStream().on("error",()=>res.destroy()).pipe(res)
      return
    }
    if(url.pathname!=="/")return fail(res,404)
    if(req.method==="POST"){
      if(req.headers.origin!=="https://"+settings.host)return fail(res,403)
      const form=new URLSearchParams((await body(req,4096)).toString())
      const id=form.get("session"), next=form.get("mode"), variant=form.get("variant")
      if(form.get("csrf")!==csrf || !/^ses_[\w-]+$/.test(id)||!modes.includes(next))return fail(res,403)
      const session=await api("session/"+id)
      if(session.id!==id || form.get("previous")!==await mode(id) || form.get("model")!==JSON.stringify(session.model??null))return fail(res,409)
      if(variant && variant!==session.model?.variant){
        const model=(await api("model")).find(m=>m.providerID===session.model?.providerID && m.id===session.model.id)
        if(variant!=="default" && !model?.variants?.some(v=>v.id===variant))return fail(res,400)
        await api("session/"+id+"/model",{model:{...session.model,variant}})
      }
      if(next!==form.get("previous")){
        await fs.mkdir(folder,{recursive:true})
        await fs.writeFile(path.join(folder,id),next)
      }
      res.writeHead(303,{Location:"/"});res.end();return
    }
    if(req.method!=="GET")return fail(res,405)
    const [sessions,models,docs]=await Promise.all([api("session?limit=100"),api("model"),documents()])
    let html='<!doctype html><meta charset=utf-8><meta name="viewport" content="width=device-width,initial-scale=1"><title>Loclaude</title><style>'+css+'</style><h1>Loclaude</h1><h2>Documents</h2>'
    html+=docs.map(d=>'<a href="/file?name='+encodeURIComponent(d.rel)+'">'+esc(d.rel)+'</a>').join("")||"No saved documents yet."
    html+='<h2>Recent sessions</h2><small>Changes apply on both devices. Full approves all prompts within agent rules.</small>'
    for(const s of sessions){
      if(s.parentID || s.time?.archived || !/^ses_[\w-]+$/.test(s.id))continue
      const m=models.find(m=>m.providerID===s.model?.providerID && m.id===s.model.id)
      const current=await mode(s.id)
      const hidden=Object.entries({session:s.id,csrf,previous:current,model:JSON.stringify(s.model??null)}).map(([k,v])=>'<input type=hidden name="'+k+'" value="'+esc(v)+'">').join("")
      html+='<article><strong>'+esc(s.title)+'</strong><small>'+esc(path.basename(s.location.directory))+' · '+esc(s.agent?.replace(/^./,c=>c.toUpperCase()))+' · '+esc(m?.name??"Default model")+'</small><form method=post>'+hidden+'<label>Permissions'+select("mode",modes,current)+'</label>'
      if(m?.variants?.length)html+='<label>Thinking'+select("variant",["default",...m.variants.map(v=>v.id)],s.model.variant??"default")+'</label>'
      html+='<button>Save</button></form></article>'
    }
    res.setHeader("Content-Type","text/html; charset=utf-8")
    res.end(html)
  }catch{fail(res,503)}
}).listen(28906,"127.0.0.1")
