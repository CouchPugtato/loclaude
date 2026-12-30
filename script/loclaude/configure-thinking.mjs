// Run with Node after registering the local-lm models in OpenCode.
import { readFileSync, writeFileSync, copyFileSync } from "node:fs"
import { homedir } from "node:os"
import { join } from "node:path"
import { fileURLToPath } from "node:url"

const config = join(homedir(), ".config", "opencode", "opencode.json")
const general = fileURLToPath(new URL("../../../General/opencode.json", import.meta.url))
const read = file => JSON.parse(readFileSync(file, "utf8").replace(/^\uFEFF/, ""))
const main = read(config)
const workspace = read(general)
const models = main.providers["local-lm"].models
const qwen = "local-lm/qwen4-35b-a3b"
const effort = id => ({ id, body: { reasoning_effort: id } })

delete models["qwen4-35b-a3b"].body?.reasoning_effort
models["qwen4-35b-a3b"].variants = ["off", "low", "high", "xhigh"].map(effort)
models["gpt-oss-20b"].variants = ["low", "medium", "high"].map(effort)
models["qwen3.5-9b"].variants = ["off", "on"].map(id => ({
  id, body: { chat_template_kwargs: { enable_thinking: id === "on" } },
}))
models["qwen3-vl-4b-instruct"].capabilities.reasoning = { supported: false }
models["qwen3-vl-4b-instruct"].variants = []

for (const [name, level] of Object.entries({
  chat: "low", research: "high", build: "high", plan: "xhigh", debugger: "xhigh",
  reviewer: "high", developer: "high", researcher: "high",
})) {
  const agent = name === "chat" || name === "research" ? workspace.agents[name] : main.agents[name]
  if (agent && (!agent.model || agent.model.split("#")[0] === qwen)) agent.model = qwen + "#" + level
}
const stamp = Date.now()
for (const [file, value] of [[config, main], [general, workspace]]) {
  const next = JSON.stringify(value, null, 2) + "\n"
  if (readFileSync(file, "utf8") === next) continue
  copyFileSync(file, file + ".before-thinking-" + stamp)
  writeFileSync(file, next)
}
