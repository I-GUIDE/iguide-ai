"""The gateway: the trusted services between the frontend and the agent.

Built in slices beside Phase 2 (docs/plugin-system-plan.md, "Order of work"). Each slice is behind
a flag that is off by default, and with it off the agent behaves exactly as before.

* ``gateway.model_proxy`` (G1): an OpenAI-compatible endpoint the agent's model clients call. It
  holds the provider keys, charges every call to its user's daily credit limit as it passes,
  refuses calls after the turn's deadline, and records which model answered each call.
  Flag: ``AGENT_MODEL_PROXY_URL`` on the agent.
* ``gateway.egress`` and ``gateway.code_exec`` (G2): the egress proxy that is a networked code
  run's only way out, and the service that starts code containers so the agent no longer holds
  the Docker socket.

This package runs only code from this repository. It has no hook points for user plugins, and it
does not contain the agent's loop (plan, "What the gateway must not contain").
"""
