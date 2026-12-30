import { readFile } from "node:fs/promises"
import path from "node:path"

// Only accept whole, simple invocations. Parsed resources alone can omit redirects.
const simple = [
  /^(?:pwd|Get-Location|whoami|rg --files)$/i,
  /^(?:node|bun|python|git|cargo|rustc|rg) --version$/i,
  /^git status(?: --short| -s| -sb| --branch| --porcelain)*$/i,
  /^git (?:branch --show-current|rev-parse (?:HEAD|--show-toplevel)|ls-files)$/i,
  /^git (?:diff|log|show)(?: --stat| --cached| --staged| --name-only| --oneline| --shortstat| --check| -[0-9]+| -n [0-9]+| HEAD)*$/i,
  /^(?:ls|dir|Get-ChildItem)(?: -la| -a| -Force| -Name| -File| -Directory)*$/i,
]
const inspect = /^(?:cat|type|Get-Content|Get-Item|Test-Path|ls|dir|Get-ChildItem|rg --files|rg(?: -n)? [\w.][\w.-]*|git (?:diff|ls-files) --) (?:\.\/)?[\w.][\w.\-/]*$/i
export function routine(command) {
  return typeof command === "string" && !/[\r\n]/.test(command) &&
    (simple.some(rule => rule.test(command)) || (inspect.test(command) && !command.includes("..") &&
      !/(?:^|[ /])(?:\.env|\.ssh|\.aws|\.git\/|credentials|id_rsa)|\.(?:pem|key|pfx)$/i.test(command)))
}

export async function configurePermissions(ctx) {
  if (!process.env.LOCALAPPDATA) return
  const folder = path.join(process.env.LOCALAPPDATA, "Loclaude", "permissions")
  const commands = new Map()
  const key = (session, id) => session + ":" + id
  await ctx.tool.hook("execute.before", event => {
    if (event.tool === "shell") commands.set(key(event.sessionID, event.id), event.input?.command)
  })
  await ctx.tool.hook("execute.after", event => {
    commands.delete(key(event.sessionID, event.id))
  })
  await ctx.permission.hook("evaluate", async event => {
    const { sessionID, action, resources, source } = event
    if (event.effect === "deny" || !/^ses_[\w-]+$/.test(sessionID)) return
    const mode = await readFile(path.join(folder, sessionID), "utf8")
      .catch(error => error.code === "ENOENT" ? "Ask" : null)
    if (mode === "Ask" || mode === "Default") return
    if (mode === "Full") {
      event.effect = "allow"
      return
    }
    if (mode !== "Safe") {
      event.effect = "ask"
      return
    }
    if (action === "shell") {
      const raw = commands.get(key(sessionID, source?.id))
      event.effect = routine(raw) && resources.length === 1 && routine(resources[0]) ? "allow" : "ask"
    } else if (["websearch", "webfetch", "glob", "grep", "list"].includes(action)) {
      event.effect = "allow"
    }
    // Keep configured read, edit, external directory and other tool restrictions.
  })
}
