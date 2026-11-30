"""The egress proxy (gateway G2): the only way out of a code run that has network.

Squid, configured by ``policy.py`` and run from ``image/`` (an off-the-shelf forward proxy rather
than one of ours: a forward proxy is easy to get subtly wrong, plan "Where the gateway runs").
A run container joins an internal Docker network whose only other member is this proxy, so it has
no route anywhere else; the proxy then allows only the level's hosts, only on public addresses,
within per-run caps, and logs every request with its run and turn (``log.py``).

Flag: ``AGENT_CODE_EXEC_EGRESS`` (off by default). Stage G2 in docs/agent-architecture-changes.md.
"""
