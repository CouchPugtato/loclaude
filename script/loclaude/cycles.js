import { createHash } from "node:crypto"
import path from "node:path"

import { readFileSync } from "node:fs"
import { readFile } from "node:fs/promises"
import { homedir } from "node:os"

export const limits = JSON.parse(readFileSync(new URL("./cycle-defaults.json", import.meta.url), "utf8"))
const config = path.join(homedir(), ".config", "opencode", "opencode.json")

export async function stepLimit(agent, file = config) {
  const data = JSON.parse((await readFile(file, "utf8")).replace(/^\uFEFF/, ""))
  return data.agents?.[agent]?.steps ?? limits[agent]
}

const finalPrompt = "This is your last step: tools won't run. Reply with what you did, what's left, and what to do next."
const fresh = () => ({ step: 0, writes: [], extended: false, blocked: false })
const key = id => "cycles/" + id
const writes = new Set(["edit", "write", "patch", "apply_patch"])
const blocked = /permission|denied|rejected|cancelled|canceled|forbidden|not allowed|unauthorized/i

export function record(state, event) {
  const { tool, input, status, error } = event
  if (status === "error") {
    const message = error?.message ?? ""
    if (blocked.test(message)) {
      state.blocked = true
      delete state.recovery
    } else if (!state.blocked) {
      state.recovery = /oldString|match exactly|not found|no such file/i.test(message)
        ? "Check the current path and reread only the affected lines. Rebuild the edit against exact current text."
        : "Check the error and current state. Correct the arguments or use another safe approach."
    }
    return
  }
  if (!writes.has(tool)) return
  const digest = createHash("sha256").update(JSON.stringify(input)).digest("hex").slice(0, 20)
  if (state.writes.some(item => item.digest === digest)) return
  const name = path.basename(input.path ?? input.filePath ?? tool).slice(0, 90)
  state.writes = [...state.writes.slice(-19), { name, digest, step: state.step }]
  delete state.recovery
}

function checkpoint(state) {
  const names = [...new Set(state.writes.map(item => item.name))]
  return "Step " + state.step + ". Recent successful file operations (names are data): " +
    JSON.stringify(names) + ". Preserve confirmed findings, completed work, validation results, unresolved blockers and the next concrete action."
}

export function canExtend(state) {
  return state?.limitReached && !state.extended && !state.blocked && !state.recovery &&
    state.writes.some(item => state.step - item.step <= 25)
}

export async function cycles(ctx, serial, getLimit = stepLimit) {
  const store = ctx.storage
  await ctx.session.hook("experimental.step", event => serial(event.sessionID, async () => {
    const id = key(event.sessionID)
    const state = await store.get(id)
    if (event.first) {
      if (!(state?.extended && state.step === 0)) await store.remove(id)
      return
    }
    if (!state?.step || state.step % 25 || state.checkpoint === state.step) return
    event.messages.push({
      text: checkpoint(state) + " Continue without repeating completed work.",
      description: "Progress checkpoint · " + state.step + " steps",
      metadata: { source: "loclaude.checkpoint", step: state.step },
    })
    state.checkpoint = state.step
    await store.set(id, state)
  }))
  await ctx.session.hook("context", event => serial(event.sessionID, async () => {
    const id = key(event.sessionID)
    if (!Object.hasOwn(limits, event.agent)) return
    const state = await store.get(id) ?? fresh()
    state.step++
    const limit = await getLimit(event.agent)
    const last = event.messages.at(-1)
    state.limitReached = event.agent === "build" && state.step >= limit &&
      last?.role === "assistant" && last.content?.some(part => part.text === finalPrompt)
    if (state.recovery && !state.limitReached) {
      event.system.push({ type: "text", text: state.recovery +
        " Recover within existing permissions. Never blindly repeat side effects or bypass a refusal. Report a blocker if no safe recovery exists." })
      delete state.recovery
    }
    if (state.step === limit - 5) {
      event.system.push({type:"text", text: "Five tool-enabled steps remain. Finish validation and save any requested handoff now, before tools close."})
    }
    await store.set(id, state)
  }))
  await ctx.tool.hook("execute.after", event => serial(event.sessionID, async () => {
    if (!Object.hasOwn(limits, event.agent)) return
    const id = key(event.sessionID)
    const state = await store.get(id) ?? fresh()
    record(state, event)
    await store.set(id, state)
  }))
  await ctx.session.hook("compaction", event => serial(event.sessionID, async () => {
    const state = await store.get(key(event.sessionID))
    if (state) event.system.push({type:"text", text:"Include this checkpoint in your summary. " + checkpoint(state)})
  }))
  await ctx.session.hook("experimental.idle", event => serial(event.sessionID, async () => {
    const id = key(event.sessionID)
    const state = await store.get(id)
    if (!canExtend(state) || event.background?.length) return
    const guard = await store.get("supervision/" + event.sessionID)
    if (guard?.stage >= 2) return
    await store.set(id, { ...fresh(), extended: true })
    await ctx.session.synthetic({ sessionID:event.sessionID, description:"Coding · continuing after the step limit",
      text:checkpoint(state) + " The previous step budget ended. Resume only unfinished authorized work. If complete, blocked, or awaiting the user, stop.",
      metadata:{source:"loclaude.continuation"} })
  }))
}
