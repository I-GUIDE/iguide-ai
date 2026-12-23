"""An agent per signed-in user, started and reclaimed by the gateway (plan, Phase 4 stage 2; stage 277).

With ``AGENT_GATEWAY_AGENT_PER_USER=1`` the front sends each signed-in user's turns and forwarded
routes to that user's own agent process instead of the one shared agent. A caller the front could
not name (a service key, nobody in dev mode, a refused token) still goes to the shared agent at
``AGENT_GATEWAY_AGENT_URL``, so its answer is the one it gets today.

What the pool does:

- **Start on demand.** A user's first request takes a warm agent if one is waiting, or starts one
  and waits for its ``/health``. Measured on the VM (stage 276), a cold start is a median 10.19 s,
  so ``AGENT_POOL_WARM`` agents (default 1) are kept started and unassigned.
- **One agent per user, for as long as they are active.** The user's id maps to the agent in the
  gateway's memory only. Container names are random, never derived from the user.
- **Idle reclaim.** An agent with no turn in flight and no request for ``AGENT_POOL_IDLE_S``
  seconds (default 900) is stopped. A sweep runs on every request and once a minute.
- **A cap.** ``AGENT_POOL_MAX`` agents at most, warm ones included (default 40, under the 57 to 72
  that fit the VM's RAM on two tiny turns, stage 276). At the cap the least recently used idle agent
  is reclaimed; when every agent has a turn in flight, the request is refused with a message.

What it does not do yet: every agent gets the same mounts the shared agent has, so files, the
conversation log and the code workspaces are still on shared volumes, and "one user's sandbox cannot
reach another's volume" is not met. Docker cannot add a mount to a running container, so a per-user
volume and a warm pool need the stores to move first.

**The launcher builds every ``docker run`` itself**, as the code execution service does. Values of
the environment variables it passes are given to the docker CLI's own environment and named in the
argv (``-e NAME``), so no secret appears in a process listing. The runtime is ``AGENT_POOL_RUNTIME``,
default ``runsc`` (gVisor). A host without gVisor names ``runc`` explicitly, which isolates no more
than the container.
"""
from __future__ import annotations

import logging
import os
import secrets
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional

logger = logging.getLogger("gateway.agent_pool")

ENV = "AGENT_GATEWAY_AGENT_PER_USER"
DEFAULT_MAX = 40
DEFAULT_IDLE_S = 900
DEFAULT_WARM = 1
DEFAULT_START_TIMEOUT_S = 90
DEFAULT_PORT = 5002
NAME_PREFIX = "iguide-agent-u-"
SWEEP_EVERY_S = 60
#: What each agent is told, whether ``AGENT_POOL_ENV`` lists it or not: without one of these it would allow what
#: the deployment does not, and nothing would say so (stages 365 and 379).
ALWAYS = ("AGENT_PROFILE", "AGENT_MODE", "AGENT_PLUGINS_DISABLED", "AGENT_RULES_FILE")


def enabled() -> bool:
    return (os.getenv(ENV) or "").strip().lower() in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int, low: int = 0) -> int:
    try:
        return max(low, int(os.getenv(name) or default))
    except ValueError:
        return default


class PoolFull(RuntimeError):
    """Every agent has a turn in flight and the cap is reached."""


class StartFailed(RuntimeError):
    """An agent could not be started or did not become healthy."""


@dataclass
class Agent:
    name: str
    url: str
    user: Optional[str] = None          # None while warm
    inflight: int = 0
    last_used: float = 0.0
    ready: threading.Event = field(default_factory=threading.Event)
    error: Optional[str] = None


class DockerLauncher:
    """Starts and stops agent containers with the docker CLI."""

    def __init__(self, *, image: str, network: str, runtime: str = "runsc",
                 env_names: Optional[List[str]] = None, mounts: Optional[List[str]] = None,
                 memory: str = "2g", cpus: str = "2", port: int = DEFAULT_PORT,
                 run: Optional[Callable[..., Any]] = None):
        if not image or not network:
            raise ValueError("an agent image and an internal network are required")
        self.image, self.network, self.runtime = image, network, runtime
        self.env_names = [n for n in (env_names or []) if n]
        self.mounts = [m for m in (mounts or []) if m]
        self.memory, self.cpus, self.port = memory, cpus, port
        self._run = run

    @classmethod
    def from_env(cls) -> "DockerLauncher":
        def names(var: str) -> List[str]:
            return [x.strip() for x in (os.getenv(var) or "").split(",") if x.strip()]

        return cls(image=os.getenv("AGENT_POOL_IMAGE") or "", network=os.getenv("AGENT_POOL_NETWORK") or "",
                   runtime=(os.getenv("AGENT_POOL_RUNTIME") or "runsc").strip(),
                   env_names=list(dict.fromkeys([*names("AGENT_POOL_ENV"), *ALWAYS])),
                   mounts=names("AGENT_POOL_MOUNTS"),
                   memory=os.getenv("AGENT_POOL_MEMORY") or "2g", cpus=os.getenv("AGENT_POOL_CPUS") or "2",
                   port=_int_env("AGENT_POOL_PORT", DEFAULT_PORT, 1))

    def _runner(self) -> Callable[..., Any]:
        if self._run is not None:
            return self._run
        from agent_runtime import fork_safe

        return fork_safe.run

    def argv(self, name: str) -> List[str]:
        argv = ["docker", "run", "-d", "--rm", "--name", name, "--network", self.network,
                "--runtime", self.runtime, "--memory", self.memory, "--cpus", self.cpus,
                "--security-opt", "no-new-privileges", "--cap-drop", "ALL"]
        for env_name in self.env_names:
            argv += ["-e", env_name]                # the value comes from the CLI's environment
        argv += ["-e", f"PORT={self.port}"]
        for mount in self.mounts:
            argv += ["-v", mount]
        return argv + [self.image]

    def start(self, name: str) -> str:
        env = {k: v for k, v in os.environ.items() if k in self.env_names or k in ("PATH", "HOME",
                                                                                    "DOCKER_HOST")}
        try:
            proc = self._runner()(self.argv(name), capture_output=True, text=True, timeout=60, env=env)
        except Exception as exc:  # noqa: BLE001 - a launcher failure is the request's answer
            raise StartFailed(f"docker could not be run ({type(exc).__name__})") from None
        if proc.returncode != 0:
            detail = (proc.stderr or "").strip().splitlines()[-1:] or [""]
            raise StartFailed(f"docker run failed (runtime {self.runtime}): {detail[0][:200]}")
        return f"http://{name}:{self.port}"

    def stop(self, name: str) -> None:
        try:
            self._runner()(["docker", "rm", "-f", name], capture_output=True, text=True, timeout=60)
        except Exception as exc:  # noqa: BLE001 - a container that will not stop is logged
            logger.warning("agent %s could not be stopped: %s", name, type(exc).__name__)


def http_healthy(url: str) -> bool:
    import requests

    s = requests.Session()
    s.trust_env = False
    try:
        return s.get(f"{url}/health", timeout=2).status_code == 200
    except requests.RequestException:
        return False


class Pool:
    def __init__(self, launcher: Any, *, max_agents: int = DEFAULT_MAX, idle_s: float = DEFAULT_IDLE_S,
                 warm: int = DEFAULT_WARM, start_timeout_s: float = DEFAULT_START_TIMEOUT_S,
                 healthy: Callable[[str], bool] = http_healthy, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, refill_async: bool = True):
        self.launcher, self.max_agents, self.idle_s = launcher, max(1, max_agents), idle_s
        self.warm_target = max(0, min(warm, self.max_agents))
        self.start_timeout_s, self.healthy, self.clock, self.sleep = start_timeout_s, healthy, clock, sleep
        self.refill_async = refill_async
        self._lock = threading.Lock()
        self._agents: Dict[str, Agent] = {}        # by container name
        self._by_user: Dict[str, str] = {}         # user id -> container name

    @classmethod
    def from_env(cls) -> "Pool":
        return cls(DockerLauncher.from_env(), max_agents=_int_env("AGENT_POOL_MAX", DEFAULT_MAX, 1),
                   idle_s=_int_env("AGENT_POOL_IDLE_S", DEFAULT_IDLE_S, 1),
                   warm=_int_env("AGENT_POOL_WARM", DEFAULT_WARM),
                   start_timeout_s=_int_env("AGENT_POOL_START_TIMEOUT_S", DEFAULT_START_TIMEOUT_S, 1))

    # --- what the front calls -------------------------------------------------------------------

    @contextmanager
    def lease(self, user_id: str) -> Iterator[str]:
        """The user's agent's URL, counted in flight until the block ends: a turn being relayed."""
        agent = self._agent_for(user_id, inflight=True)
        try:
            yield agent.url
        finally:
            with self._lock:
                agent.inflight = max(0, agent.inflight - 1)
                agent.last_used = self.clock()

    def url_for(self, user_id: str) -> str:
        """The user's agent's URL for a request that is not a turn (it is not counted in flight)."""
        return self._agent_for(user_id, inflight=False).url

    def stats(self) -> Dict[str, int]:
        with self._lock:
            agents = list(self._agents.values())
        return {"agents": len(agents), "assigned": sum(1 for a in agents if a.user),
                # "warm" counts an agent still booting (a claim waits for it, stage 279);
                # "warm_ready" only those answering /health, which a caller can use at once (287).
                "warm": sum(1 for a in agents if not a.user),
                "warm_ready": sum(1 for a in agents if not a.user and a.ready.is_set() and not a.error),
                "busy": sum(1 for a in agents if a.inflight),
                "max": self.max_agents}

    def sweep(self) -> List[str]:
        """Stop the agents idle past ``idle_s`` with no turn in flight. Returns their names."""
        now = self.clock()
        with self._lock:
            idle = [a for a in self._agents.values()
                    if a.user and a.ready.is_set() and not a.inflight and now - a.last_used >= self.idle_s]
            for a in idle:
                self._forget(a)
        for a in idle:
            logger.info("agent %s reclaimed after %d s idle", a.name, int(now - a.last_used))
            self.launcher.stop(a.name)
        return [a.name for a in idle]

    def fill(self) -> None:
        """Start warm agents up to the target, within the cap."""
        while True:
            with self._lock:
                warm = sum(1 for a in self._agents.values() if not a.user)
                if warm >= self.warm_target or len(self._agents) >= self.max_agents:
                    return
                agent = self._reserve(user=None)
            if not self._boot(agent):
                return

    def close(self) -> None:
        with self._lock:
            agents = list(self._agents.values())
            self._agents.clear()
            self._by_user.clear()
        for a in agents:
            self.launcher.stop(a.name)

    # --- inside -----------------------------------------------------------------------------------

    def _agent_for(self, user_id: str, *, inflight: bool) -> Agent:
        self.sweep()
        key = str(user_id)
        victim: Optional[Agent] = None
        boot = claimed_warm = False
        with self._lock:
            agent = self._agents.get(self._by_user.get(key, ""))
            if agent is None:
                # A ready warm agent first, then one still booting (stage 279): waiting for that
                # boot beats starting another, and at the cap it beats evicting someone.
                warm = (next((a for a in self._agents.values() if not a.user and a.ready.is_set()), None)
                        or next((a for a in self._agents.values() if not a.user and not a.error), None))
                if warm is not None:
                    agent, claimed_warm = warm, True
                else:
                    if len(self._agents) >= self.max_agents:
                        victim = self._least_recent_idle()
                        if victim is None:
                            raise PoolFull("every agent is busy")
                        self._forget(victim)
                        logger.info("agent %s stopped for a new user: the pool is at its cap of %d",
                                    victim.name, self.max_agents)
                    # This request boots it; a second request for the same user, arriving while
                    # it boots, finds it here and waits instead of starting another.
                    agent, boot = self._reserve(user=None), True
                agent.user = key
                self._by_user[key] = agent.name
            if inflight:
                agent.inflight += 1
            agent.last_used = self.clock()
        if victim is not None:
            self.launcher.stop(victim.name)
        if boot:
            self._boot(agent)
        else:
            agent.ready.wait(self.start_timeout_s + 5)
        if agent.error or not agent.ready.is_set():
            with self._lock:
                if inflight:
                    agent.inflight = max(0, agent.inflight - 1)
            raise StartFailed(agent.error or "the agent did not become ready")
        if claimed_warm:
            self._refill()
        return agent

    def _reserve(self, *, user: Optional[str]) -> Agent:
        name = NAME_PREFIX + secrets.token_hex(6)
        agent = Agent(name=name, url="", user=user, last_used=self.clock())
        self._agents[name] = agent
        return agent

    def _boot(self, agent: Agent) -> bool:
        """Start the container and wait for its health. Records the failure on the agent."""
        try:
            began = self.clock()
            url = self.launcher.start(agent.name)
            deadline = self.clock() + self.start_timeout_s
            while not self.healthy(url):
                if self.clock() >= deadline:
                    raise StartFailed(f"the agent did not answer /health within {int(self.start_timeout_s)} s")
                self.sleep(0.5)
            agent.url = url
            agent.ready.set()
            logger.info("agent %s started in %.1f s", agent.name, self.clock() - began)
            return True
        except StartFailed as exc:
            agent.error = str(exc)
        except Exception as exc:  # noqa: BLE001
            agent.error = f"the agent could not be started ({type(exc).__name__})"
        logger.warning("agent %s failed to start: %s", agent.name, agent.error)
        with self._lock:
            self._forget(agent)
        self.launcher.stop(agent.name)
        agent.ready.set()
        return False

    def _refill(self) -> None:
        if self.refill_async:
            threading.Thread(target=self.fill, name="agent-pool-fill", daemon=True).start()
        else:
            self.fill()

    def _least_recent_idle(self) -> Optional[Agent]:
        idle = [a for a in self._agents.values() if a.user and a.ready.is_set() and not a.inflight]
        return min(idle, key=lambda a: a.last_used) if idle else None

    def _forget(self, agent: Agent) -> None:
        self._agents.pop(agent.name, None)
        if agent.user and self._by_user.get(agent.user) == agent.name:
            self._by_user.pop(agent.user, None)


_POOL: Optional[Pool] = None
_POOL_LOCK = threading.Lock()


def pool() -> Pool:
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            _POOL = Pool.from_env()
        return _POOL


def set_pool(value: Optional[Pool]) -> None:
    """For tests and for ``main``: the pool the front uses."""
    global _POOL
    with _POOL_LOCK:
        _POOL = value


def start_sweeper(p: Pool, every_s: float = SWEEP_EVERY_S) -> threading.Thread:
    def loop() -> None:
        while True:
            time.sleep(every_s)
            try:
                p.sweep()
                p.fill()
            except Exception as exc:  # noqa: BLE001 - the sweeper must outlive one failure
                logger.warning("agent pool sweep failed: %s", exc)

    thread = threading.Thread(target=loop, name="agent-pool-sweeper", daemon=True)
    thread.start()
    return thread


__all__ = ["Agent", "DockerLauncher", "ENV", "Pool", "PoolFull", "StartFailed", "enabled", "pool",
           "set_pool", "start_sweeper"]
