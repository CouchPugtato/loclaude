import assert from "node:assert/strict"
import { cycles, canExtend, limits } from "./cycles.js"

const data = new Map()
const hooks = {}
const hook = (name, fn) => { hooks[name] = fn }
const continuations = []
await cycles({
  session: { hook, synthetic: input => continuations.push(input) },
  tool: { hook },
  storage: {
    get: id => structuredClone(data.get(id)),
    set: (id, value) => data.set(id, structuredClone(value)),
    remove: id => data.delete(id),
  },
}, (_, fn) => fn(), agent => limits[agent])

const run = async (name, input = {}) => {
  const event = { sessionID: "test", agent: "build", system: [], messages: [], ...input }
  await hooks[name](event)
  return event
}
const final = { role: "assistant", content: [{ type: "text",
  text: "This is your last step: tools won't run. Reply with what you did, what's left, and what to do next." }] }
for (let cycle = 0; cycle < 2; cycle++) {
  for (let i = 1; i <= 1000; i++) {
    const step = await run("experimental.step", { first: i === 1 })
    assert.equal(step.messages.length, i > 1 && i % 25 === 1 ? 1 : 0)
    if (step.messages.length) assert.equal((await run("experimental.step")).messages.length, 0)
    const request = await run("context", { messages: i === 1000 ? [final] : [] })
    if (i === 995) assert.match(request.system[0].text, /Five/)
    if (i === 989) await run("execute.after", { status: "error", error: { message: "oldString mismatch" } })
    if (i === 990) {
      assert.match(request.system[0].text, /reread/)
      await run("execute.after", { status: "completed", tool: "edit", input: { filePath: "test.js" } })
      assert.match((await run("compaction")).system[0].text, /test.js/)
    }
  }
  const state = data.get("cycles/test")
  for (const patch of [{ blocked: true }, { writes: [] }, { limitReached: false }, { step: 1100 }]) {
    assert.ok(!canExtend({ ...state, ...patch }))
  }
  data.set("supervision/test", { stage: 3 })
  await run("experimental.idle")
  assert.equal(continuations.length, cycle)
  data.delete("supervision/test")
  await run("experimental.idle")
  assert.equal(continuations.length, 1)
}
await run("experimental.step", { first: true })
await run("execute.after", { status: "error", error: { message: "Permission denied" } })
assert.equal(data.get("cycles/test").blocked, true)
assert.equal((await run("context")).system.length, 0)
