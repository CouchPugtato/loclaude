import path from "node:path"
import { homedir, tmpdir } from "node:os"
import { fileURLToPath } from "node:url"
import { existsSync, mkdirSync } from "node:fs"

const general = fileURLToPath(new URL("../../../General/", import.meta.url))
const home = homedir()
const oldPlan = path.join(home, ".opencode", "plan")
const local = fileURLToPath(new URL("../../../LocalData", import.meta.url))
const plans = path.join(general, "Plans")
const reports = path.join(general, "Reports")
const documents = path.join(general, "Documents")
const extensions = ["md", "txt", "markdown", "html", "pdf", "docx", "rtf", "csv", "xlsx", "pptx"]
const slash = file => file.replaceAll("\\", "/")
const isDocument = file => extensions.includes(path.extname(file).slice(1).toLowerCase())

// Match home aliases only. A project's own .opencode belongs to that project.
const homePattern = slash(home).replace(/[.*+?^$()|[\]{}\\]/g, "\\$&").replaceAll("/", "[\\\\/]+")
const legacy = new RegExp(
  "(?<![\\w./\\\\-])(?:" + homePattern + "|~|%USERPROFILE%|%HOME%|\\$env:USERPROFILE|\\$HOME|\\$\\{HOME\\})" +
  "[\\\\/]+\\.opencode(?:[\\\\/]+(plans?))?(?![\\w.-])", "gi")
function redirect(text) {
  return text.replace(legacy, (_, plan) => plan ? plans : local)
}

const scratch = path.join(general, "Scratch")
const serverTemp = path.join(tmpdir(), "opencode")
const personal = ["Documents", "Desktop", "Downloads", "Pictures", "Videos", "Music", ".local/share/opencode/files/docs"]
const homeAlias = /^(?:~|%USERPROFILE%|%HOME%|\$env:USERPROFILE|\$env:HOME|\$HOME|\$\{HOME\}|\$\{env:USERPROFILE\})(?=[\\/]|$)/i
const tempAlias = /^(?:%TE?MP%|\$env:TE?MP)(?=[\\/]|$)/i

function within(root, file) {
  const rel = path.relative(root, file)
  return !path.isAbsolute(rel) && rel !== ".." && !rel.startsWith(".." + path.sep)
}

function destination(file, agent, cwd, creating) {
  const absolute = path.resolve(cwd, file.replace(homeAlias, home).replace(tempAlias, tmpdir()))
  const parent = path.dirname(absolute)
  const name = path.basename(absolute)
  if (within(path.join(home, ".opencode"), absolute)) return redirect(absolute)
  // Never divert a real attachment, an explicitly named existing file or an active project.
  if (within(home, cwd) && within(cwd, absolute) && path.relative(home, cwd)) return file
  if (within(serverTemp, absolute)) {
    const rel = path.relative(serverTemp, absolute)
    if (/^uploads[\\/]/i.test(rel) || (rel && existsSync(absolute))) return file
    return path.join(scratch, rel)
  }
  const root = personal.map(dir => path.join(home, dir)).find(dir => within(dir, absolute))
  const fromHome = root || (!path.relative(home, parent) && !name.startsWith("."))
  if (!path.relative(home, absolute)) return general
  if (fromHome && existsSync(absolute) && (!root || path.relative(root, absolute))) return file
  if (["chat", "research"].includes(agent) && within(general, cwd)) {
    if (!fromHome) return file
    return path.join(cwd, root ? path.relative(root, absolute) : name)
  }
  if (!fromHome && (!isDocument(name) || !creating)) return file
  if (agent === "plan" && isDocument(name) && (fromHome || !path.isAbsolute(file))) return path.join(plans, name)
  if (!fromHome && (existsSync(absolute) || path.relative(cwd, parent))) return file
  if (!fromHome && /^(readme|agents|license|changelog|contributing|security|claude|code_of_conduct|index|requirements)\./i.test(name)) return file
  if (isDocument(name) && /(^|[-_ .])plans?([-_ .]|$)/i.test(name)) return path.join(plans, name)
  if (isDocument(name) && /(^|[-_ .])(reports?|research|audit)([-_ .]|$)/i.test(name)) return path.join(reports, name)
  return fromHome ? path.join(documents, root ? path.relative(root, absolute) : name) : file
}

export async function configureDocuments(ctx) {
  if (!existsSync(general)) return
  const cwd = ctx.location.directory
  mkdirSync(scratch, { recursive: true })
  const instructions = event => {
    for (const part of event.system) {
      if (typeof part.text !== "string") continue
      part.text = redirect(part.text).replace(
        /^Prefer (.+?) over generic system temporary directories.*$/gm,
        (line, dir) => path.relative(serverTemp, dir) ? line :
          `Use ${scratch} for temporary files, screenshots and validation output, including in shell commands. Use ${general} instead of the Windows user profile for standalone work. Keep project files in the project. Read attachments at their supplied paths.`)

    }
  }
  for (const hook of ["context", "generate", "compaction", "title"]) {
    await ctx.session.hook(hook, instructions)
  }
  await ctx.tool.hook("execute.after", event => {
    if (event.status === "error" && typeof event.error?.message === "string") {
      event.error.message = redirect(event.error.message)
    }
  })
  await ctx.agent.transform(editor => {
    for (const id of ["plan", "build", "developer"]) {
      editor.update(id, agent => {
        if (id === "plan") {
          agent.instructions.selected = redirect(agent.instructions.selected)
          agent.permissions = agent.permissions.filter(rule => rule.resource !== path.join(oldPlan, "*"))
          agent.permissions.push({ action: "edit", resource: "*", effect: "deny" })
        } else {
          const note = `Default to these absolute paths for standalone deliverables, regardless of the current project: plans in ${plans}, reports and research in ${reports}, other documents in ${documents}. Use descriptive, project-specific filenames and avoid overwriting unrelated work. Use the built-in write tool. Keep source code, project documentation and explicitly requested project paths in the project.`
          if (typeof agent.instructions === "object" && agent.instructions) agent.instructions.selected += "\n" + note
          else agent.instructions = [agent.instructions, note].filter(Boolean).join("\n")
        }
      })
    }
  })
  await ctx.tool.hook("execute.before", event => {
    const { input, tool } = event
    if (!input || typeof input !== "object") return
    const route = (file, creating = false) => destination(redirect(file), event.agent, cwd, creating)
    for (const key of ["path", "filePath", "directory", "cwd", "workdir"]) {
      if (typeof input[key] === "string" && input[key] && !input[key].includes("://")) {
        input[key] = route(input[key], tool === "write")
      }
    }
    if (["patch", "apply_patch"].includes(tool) && typeof input.patchText === "string") {
      input.patchText = input.patchText.replace(/^(\*\*\* (?:Add File|Update File|Delete File|Move to): )([^\r\n]+)/gm,
        (_, prefix, file) => prefix + slash(prefix.includes("Delete File") || prefix.includes("Move to")
          ? redirect(file.trim()) : route(file.trim(), prefix.includes("Add File"))))
    }
  })
}
