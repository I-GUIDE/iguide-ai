// dsh plugin: registers I-GUIDE's tools on dsh's tool registry and forwards every call to the
// Python tool server (dsh_proof/tool_server.py), which runs the real agent_runtime tools.
//
// Plain ESM with no imports on purpose: a dsh tool is a plain object ({name, description,
// parameters, output, execute}), so the bridge needs nothing from dsh's packages and loads from
// an absolute path in a patch row without a build step.
//
// Why not dsh's own MCP client: its server config is fixed at boot (command/env or url/headers)
// and an MCP call carries no session. This bridge sends `exec.agent.id` — the dsh session id —
// with every call, and the tool server maps that id to the user and conversation the GATEWAY
// registered. The runtime's token can call tools; it cannot say who it is calling them for.

export const name = 'iguide-bridge'
export const inject = ['tools']

export async function apply(ctx, config) {
  const base = String(config?.toolServer || '').replace(/\/+$/, '')
  if (!base) throw new Error('iguide-bridge: config.toolServer is required')
  const token = process.env[config?.tokenEnv || 'DSH_PROOF_RUNTIME_TOKEN']
  if (!token) throw new Error('iguide-bridge: runtime token variable is empty')

  const request = async (path, body, signal) => {
    const res = await fetch(base + path, {
      method: body === undefined ? 'GET' : 'POST',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    })
    const payload = await res.json().catch(() => ({}))
    if (!res.ok) {
      const err = new Error(`tool server ${res.status}: ${payload.error || res.statusText}`)
      err.code = 'IGUIDE_TOOL_SERVER'
      throw err
    }
    return payload
  }

  // Awaited, so the loader's readiness — and therefore the SDK's `initialize` — waits for the
  // catalog: the first prompt already sees every tool. A tool server that is down fails the
  // boot loudly, unlike a dead MCP server, which dsh drops without a word.
  const { tools } = await request('/tools')
  for (const tool of tools) {
    ctx.tools.register({
      name: tool.name,
      description: tool.description,
      parameters: tool.parameters,
      output: {
        schema: {
          type: 'object',
          properties: { content: { type: 'string' }, ok: { type: 'boolean' } },
          required: ['content', 'ok'],
          additionalProperties: false,
        },
        // The model sees exactly what the LangChain peers see today: the tool's own result
        // text. Map layers stay on the server side, where the gateway collects them.
        render: (_args, value) => [{ type: 'text', text: value.content }],
      },
      async execute(args, exec) {
        const sessionId = exec.agent?.id
        if (!sessionId) throw new Error(`${tool.name}: no agent session on this call`)
        const result = await request(`/call/${encodeURIComponent(tool.name)}`, {
          session_id: sessionId, call_id: exec.callId, arguments: args ?? {},
        }, exec.signal)
        // A tool that returned {"ok": false, ...} is an ANSWER the model should read and act
        // on (errors name the alternatives), not a transport failure, so it is not thrown.
        return { content: String(result.content ?? ''), ok: Boolean(result.ok) }
      },
    })
  }
  ctx.logger?.info?.(`iguide-bridge: registered ${tools.length} tools from ${base}`)
}
