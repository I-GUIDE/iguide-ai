// dsh plugin: the supervisor's structural map check, run where dsh lets a turn be refused.
//
// `agent/turn-stopping` fires when the model owes nothing more (no tool calls, no steering).
// The listener asks the tool server whether this turn asked for a map — or the answer claims
// one — without any layer having reached it. If so, it steers the agent with the server's
// observation, and dsh runs another step instead of closing the turn: the current supervisor's
// one corrective retry (supervisor/graph.py, _MAP_NOT_DELIVERED_OBSERVATION), done natively.
// The decision itself stays in Python, imported from the supervisor, so there is one check.

import { randomUUID } from 'node:crypto'

export const name = 'iguide-verifier'

const SOURCE_KIND = 'iguide-verifier'

function textOf(data) {
  const blocks = data?.message?.content ?? data?.content ?? []
  return Array.isArray(blocks)
    ? blocks.filter(b => b?.type === 'text').map(b => b.text).join('')
    : ''
}

export function apply(ctx, config) {
  const base = String(config?.toolServer || '').replace(/\/+$/, '')
  const token = process.env[config?.tokenEnv || 'DSH_PROOF_RUNTIME_TOKEN']
  if (!base || !token) throw new Error('iguide-verifier: toolServer and a runtime token are required')

  // The answer the turn would ship: the last assistant text committed in the session.
  const lastText = new Map()
  ctx.on('session/event', (session, event) => {
    if (event?.type !== 'assistant/message') return
    const text = textOf(event.data)
    if (text) lastText.set(session.id, text)
  })

  ctx.on('agent/turn-stopping', async ({ agent, signal }) => {
    let verdict
    try {
      const res = await fetch(`${base}/sessions/${encodeURIComponent(agent.id)}/verify`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ answer: lastText.get(agent.id) ?? '' }),
        signal,
      })
      verdict = await res.json()
    } catch (err) {
      // A verifier that cannot be reached must not wedge the turn; the answer ships unchecked
      // and the gateway's record shows no verdict.
      ctx.logger?.warn?.(`iguide-verifier: verify failed: ${err}`)
      return
    }
    if (!verdict?.steer) return
    agent.steer(Object.freeze({
      id: randomUUID(),
      role: 'user',
      content: [{ type: 'text', text: verdict.steer }],
      source: { kind: SOURCE_KIND },
    }))
  })
}
