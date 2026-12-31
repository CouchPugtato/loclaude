import { limits } from "./cycles.js"
import { readFileSync, writeFileSync, copyFileSync } from "node:fs"
import { homedir } from "node:os"
import { join } from "node:path"

const config = join(homedir(), ".config", "opencode", "opencode.json")
const main = JSON.parse(readFileSync(config, "utf8").replace(/^\uFEFF/, ""))
for (const [agent, steps] of Object.entries(limits)) main.agents[agent].steps = steps
main.compaction = { ...main.compaction, auto: true }
copyFileSync(config, config + ".before-cycles-" + Date.now())
writeFileSync(config, JSON.stringify(main, null, 2) + "\n")
