import path from "node:path"
import { homedir } from "node:os"
import { fileURLToPath } from "node:url"
import { existsSync } from "node:fs"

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

function destination(file, agent, cwd, creating) {
  const absolute = path.resolve(cwd, file.replace(/^~[\\/]/, home + path.sep))
  const parent = path.dirname(absolute)
  const name = path.basename(absolute)
  if (!isDocument(name)) return file
  if (!path.relative(oldPlan, parent)) return path.join(plans, name)
  const fromHome = ["", "Documents", "Desktop", "Downloads", ".local/share/opencode/files/docs"].some(dir =>
    !path.relative(path.join(home, dir), parent))
  if (agent === "plan") {
    if (fromHome || (!path.isAbsolute(file) && creating)) return path.join(plans, name)
    return file
  }
  if (!creating || existsSync(absolute)) return file
  if (!fromHome && path.relative(cwd, parent)) return file
  if (/^(readme|agents|license|changelog|contributing|security|claude|code_of_conduct|index|requirements)\./i.test(name)) return file
  if (/(^|[-_ .])plans?([-_ .]|$)/i.test(name)) return path.join(plans, name)
  if (/(^|[-_ .])(reports?|research|audit)([-_ .]|$)/i.test(name)) return path.join(reports, name)
  return fromHome ? path.join(documents, name) : file
}

export async function configureDocuments(ctx) {
  if (!existsSync(general)) return
  const cwd = ctx.location.directory
  const instructions = event => {
    for (const part of event.system) {
      if (typeof part.text === "string") part.text = redirect(part.text)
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
    for (const key of ["path", "filePath", "directory", "cwd", "workdir"]) {
      if (typeof input[key] === "string") input[key] = redirect(input[key])
    }
    if (tool === "patch" && typeof input.patchText === "string") {
      input.patchText = input.patchText.replace(/^\*\*\* (?:Add File|Update File|Delete File|Move to): [^\r\n]+/gm,
        line => redirect(line))
    }
    if (!["plan", "build", "developer"].includes(event.agent)) return
    if (["write", "edit", "read"].includes(tool) && typeof input.path === "string") {
      input.path = destination(input.path, event.agent, cwd, tool === "write")
    } else if (tool === "patch" && typeof input.patchText === "string") {
      input.patchText = input.patchText.replace(/^(\*\*\* (?:Add File|Update File): )([^\r\n]+)/gm,
        (_, prefix, file) => prefix + slash(destination(file.trim(), event.agent, cwd, prefix.includes("Add File"))))
    }
  })
}
