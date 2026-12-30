import { configurePermissions } from "./permissions.js"
import { execFile } from "node:child_process"
import { promisify } from "node:util"
import { fileURLToPath } from "node:url"
import { configureDocuments } from "./documents.js"

const manager = fileURLToPath(new URL("./manager.py", import.meta.url))
const run = promisify(execFile)

export default {
  id: "loclaude.model-manager",
  async setup(ctx) {
    await configureDocuments(ctx)
    await configurePermissions(ctx)
    await ctx.session.hook("model.request", async ({ model }) => {
      if (model.providerID !== "local-lm") return
      await run("python.exe", ["-B", manager, "ensure", model.id], {
        windowsHide: true, timeout: 410000
      })
    })
  }
}
