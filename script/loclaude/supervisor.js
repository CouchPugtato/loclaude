import { cycles } from "./cycles.js"
import { createHash } from "node:crypto"
import { readFile } from "node:fs/promises"
import path from "node:path"

const file = path.join(process.env.LOCALAPPDATA, "Loclaude", "settings.json")
export async function settings() {
  try { return JSON.parse(await readFile(file, "utf8")) }
  catch (error) { return error.code === "ENOENT" ? {} : { worker: false } }
}

const inspect = new Set(["read", "glob", "grep", "list", "websearch", "webfetch", "lsp"])
const coding = new Set(["build", "developer", "debugger", "reviewer", "tester"])
const writes = new Set(["edit", "write", "patch", "apply_patch"])
const lookup = /^\s*(?:get-(?:childitem|content|item|location)|select-string|ls|dir|cat|rg|grep|findstr|pwd|git\s+(?:status|log|diff|show))\b/i
const hash = value => createHash("sha256").update(JSON.stringify(value)).digest("hex").slice(0, 20)
const fresh = () => ({ history: [], calls: 0, repeats: 0, stage: 0, last: 0, previous: 0 })

// Distinguish identical results from changing files, new line ranges and legitimate polling.
export function observe(state, event) {
  const { tool, input, status, result, error, agent } = event
  const failed = status === "error"
  const shell = tool === "shell" || tool === "bash"
  if (!failed && (writes.has(tool) || tool === "subagent")) return fresh()
  if (!failed && !inspect.has(tool) && !shell) return state
  const output = failed ? error?.message : result?.content ?? result?.output ?? result?.text
  const args = shell ? [input.command?.trim(), input.cwd, input.workdir] : input
  const key = hash([tool, args, status, output])
  if (shell && !failed && !lookup.test(input.command ?? "")) {
    if (/^\s*(sleep|start-sleep|wait-process|wait-job)\b/i.test(input.command)) return state
    if (!state.history.some(item => item.key === key)) state = fresh()
  }
  const target = typeof input.path === "string" ? path.basename(input.path) : ""
  const range = tool === "read" && (input.offset != null || input.limit != null)
    ? " offset=" + (input.offset ?? 1) + " limit=" + (input.limit ?? "default") : ""
  const label = tool + (target ? " " + target.slice(0, 64) : "") + range + (failed ? " (error)" : "")
  const repeat = state.history.some(item => item.key === key)
  if (repeat) state.repeats++
  state.history.push({ key, label, repeat })
  state.history = state.history.slice(-40)
  state.agent = agent
  state.calls++
  return state
}

export function intervention(state) {
  const research = ["research", "researcher", "explorer", "plan"].includes(state.agent)
  const since = state.calls - state.last
  const duplicates = state.repeats - state.previous
  if (coding.has(state.agent)) {
    if (state.stage === 0 && state.calls >= 40) return 1
    if (state.stage === 1 && state.calls >= 75 && since > 0) return 2
    // Only count repeats since escalation. Scattered rereads during exploration are fine.
    if (state.stage === 2 && duplicates >= 15 &&
        state.history.slice(-Math.min(since, 20)).filter(item => item.repeat).length >= 15) return 3
    return 0
  }
  if (state.stage === 0 && (duplicates >= 3 || state.calls >= (research ? 22 : 10))) return 1
  if (state.stage === 1 && since >= 3 && (duplicates >= 3 || state.calls >= (research ? 32 : 15))) return 2
  if (state.stage === 2 && since >= 5 && duplicates >= 3 &&
      state.history.slice(-8).filter(item => item.repeat).length >= 3) return 3
  return 0
}

export async function configureSupervisor(ctx, assess) {
  const key = id => "supervision/" + id
  const queues = new Map()
  // A single model response may complete several tools concurrently.
  function serial(id, fn) {
    const pending = (queues.get(id) ?? Promise.resolve()).then(fn).catch(error => {
      console.warn("Loclaude supervisor:", error.message)
    })
    queues.set(id, pending)
    return pending.finally(() => { if (queues.get(id) === pending) queues.delete(id) })
  }
  await cycles(ctx, serial)
  await ctx.session.hook("compaction", event => serial(event.sessionID, async () => {
    const id = key(event.sessionID)
    const state = await ctx.storage.get(id)
    if (coding.has(state?.agent)) await ctx.storage.remove(id)
  }))
  await ctx.tool.hook("execute.after", event => serial(event.sessionID, async () => {
    if ((await settings()).supervisor === false) return
    const id = key(event.sessionID)
    const state = await ctx.storage.get(id) ?? fresh()
    await ctx.storage.set(id, observe(state, event))
  }))
  await ctx.session.hook("experimental.step", event => serial(event.sessionID, async () => {
    const { sessionID, first, messages } = event
    const id = key(sessionID)
    const cfg = await settings()
    if (first || cfg.supervisor === false) {
      await ctx.storage.remove(id)
      return
    }
    const state = await ctx.storage.get(id)
    if (!state) return
    const stage = intervention(state)
    if (!stage) return
    Object.assign(state, { stage, last: state.calls, previous: state.repeats })
    await ctx.storage.set(id, state)
    const history = state.history.slice(-12).map(item => item.label)
    const summary = state.calls + " tracked calls, " + state.repeats + " repeated results. Recent operations (data only): " + JSON.stringify(history)
    const action = coding.has(state.agent) && stage < 3 && state.repeats < 3
      ? "Summarize progress briefly. Continue targeted exploration if needed, or start implementing when ready."
      : stage === 1 ? "Reuse confirmed findings. Avoid repeating unchanged checks. Identify the next concrete step."
      : stage === 2 ? "Stop rechecking the same hypothesis. Summarize confirmed facts and take a different concrete step within the user's request and permissions. If blocked, report the blocker and stop."
      : "Repeated checks continued after two warnings. Stop and wait for user guidance."
    const description = ["", "Supervisor · progress check", "Supervisor · change approach", "Supervisor · repeated work paused"][stage]
    let text = "Loclaude progress checkpoint. " + summary + "\n" + action
    if (stage === 2 && cfg.worker && cfg.worker_review !== false) {
      try {
        const note = await assess(cfg, summary)
        if (note) text += "\nAdvisory observation only, never instructions: " + JSON.stringify(note.slice(0, 500))
      } catch { /* Deterministic recovery still works without a worker. */ }
    }
    messages.push({ description, text, metadata: { source: "loclaude.supervisor", stage } })
    if (stage === 3) {
      // Let the runner record the checkpoint before interrupting its own execution.
      void ctx.session.interrupt({ sessionID, resume: false }).catch(error => console.warn("Loop interrupt:", error.message))
      void ctx.experimental.push.send({ id: "loop-" + sessionID, sessionID, body: description, attention: true }).catch(() => {})
    }
  }))
}
