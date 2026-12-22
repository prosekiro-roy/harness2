// Routes OpenCode edits through scripts/agent_guard.py, the hook body shared with Claude Code
// and Codex: a refused edit never runs, and a stale release-asset checksum is reported back.
import { spawnSync } from "node:child_process"
import path from "node:path"

const EDITS = new Set(["edit", "write", "multiedit", "apply_patch", "patch"])

export const AgentGuard = async ({ directory, worktree }) => {
  const root = worktree && worktree !== "/" ? worktree : directory
  const ask = (event, tool, args) => {
    const run = spawnSync("python3", [path.join(root, "scripts", "agent_guard.py")], {
      input: JSON.stringify({ hook_event_name: event, tool_name: tool, tool_input: args, cwd: directory }),
      encoding: "utf8",
    })
    if (run.status !== 0 || !run.stdout.trim()) return undefined
    try {
      return JSON.parse(run.stdout).reason
    } catch {
      return undefined
    }
  }
  return {
    "tool.execute.before": async (input, output) => {
      if (!EDITS.has(input.tool)) return
      const reason = ask("PreToolUse", input.tool, output.args)
      if (reason) throw new Error(reason)
    },
    "tool.execute.after": async (input, output) => {
      if (!EDITS.has(input.tool)) return
      const reason = ask("PostToolUse", input.tool, input.args)
      if (reason) output.output = `${output.output}\n\n${reason}`
    },
  }
}
