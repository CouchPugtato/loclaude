import assert from "node:assert/strict"
import { configureSupervisor } from "./supervisor.js"
const data = new Map(), hooks = {}
let stops = 0
const hook = (name, fn) => (hooks[name] ??= []).push(fn)
await configureSupervisor({
  storage: { get: k => data.get(k), set: (k,v) => data.set(k,v), remove: k => data.delete(k) },
  session: { hook, interrupt: async () => { stops++ } },
  tool: { hook }, experimental: { push: { send: async () => {} } }
}, async () => "")
async function run(name, extra = {}) {
  const event = { sessionID: "test", agent: "build", system: [], messages: [], ...extra }
  for (const fn of hooks[name]) await fn(event)
  return event.messages
}
const read = offset => run("execute.after", { tool:"read", status:"completed", input:{path:"schema.py",offset}, result:{text:"same"} })
for (let i = 1; i <= 90; i++) {
  await read(Math.min(i,75))
  const messages = await run("experimental.step")
  assert.equal(messages[0]?.metadata.stage, ({40:1,75:2,90:3})[i])
}
assert.equal(stops,1)
await run("compaction")
assert.ok(!data.has("supervision/test"))
for (let i = 0; i < 110; i++) await read(i)
assert.equal(data.get("supervision/test").repeats,0)
await run("execute.after",{tool:"edit",status:"completed",input:{path:"schema.py"}})
assert.equal(data.get("supervision/test").calls,0)
