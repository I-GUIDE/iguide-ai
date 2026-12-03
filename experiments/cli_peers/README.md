# Agentic CLI code peers (detached)

`opencode_peer.py` and `claude_peer.py` ran an agentic coding CLI (opencode, Claude Code) in a
hardened container in place of the agent's code peer, selected by `AGENT_CODE_PEER` or a
request's `codePeer`. Admin mode's first engine (stage 168) was opencode.

They were experiments and backup plans, and were detached from the agent in stage 171
(`docs/agent-architecture-changes.md`, decided by the maintainer on 2026-12-03). Nothing in
`agent_runtime/`, `api/` or `gateway/` imports this directory, and the test suites do not run
its tests. The code here still imports agent internals as they were at detachment, so it is a
record and a starting point, not something kept working. Do not wire it back into the agent.

- `Dockerfile.opencode`, `Dockerfile.claude`: the sandbox images they launched.
- `tests/`: their tests, as they were; several drive wiring that no longer exists.
