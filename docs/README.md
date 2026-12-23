# docs

**How it is now**

| Document | What it is |
|---|---|
| [system-components.md](system-components.md) | The parts of the running system, and why the gateway was split from the agent |
| [user-guide.md](user-guide.md) | For the people who use the agent: files, notebooks, the Tools tab, skills, create mode |
| [persistent-state.md](persistent-state.md) | Where each kind of data is kept, who owns it and what deletes it |
| [DEPLOYMENT.md](DEPLOYMENT.md) | How to deploy: order, settings, the gateway, JupyterHub, the GitHub App, a release's rules |
| [spatial-toolkit.html](spatial-toolkit.html) | The tools of the deployed agent, as a page for readers ([below](#the-capability-atlas)) |
| [review-map.md](review-map.md) | The way through the difference between `dsh` and `dev`, for its reviewers |

The rules for working on the code are in [AGENTS.md](../AGENTS.md).

**Why it is so**

| Document | What it is |
|---|---|
| [agent-architecture-changes.md](agent-architecture-changes.md) | Every architectural change with its reason and its measurement, a section for each stage. To look things up in |
| [DEVLOG.md](DEVLOG.md) | The same for the extraction work |
| [plugin-system-plan.md](plugin-system-plan.md) | The plan that plugins, create mode, admin mode and the gateway were built from |
| [frontend-layout-redesign.md](frontend-layout-redesign.md) | The brief for the page's layout |
| [design-review-2026-10.md](design-review-2026-10.md) | Why the agent kept getting correct answers wrong, in October 2026 |
| [deepseek-harness-evaluation.md](deepseek-harness-evaluation.md) | Whether DeepSeek Harness could replace the agent's core (no). `deepseek-harness-spike/` is what was tried |
| [jwt-user-scoping-plan.md](jwt-user-scoping-plan.md) | The plan of September 2026 for owned files and conversations. Built since; `AGENTS.md` says how |
| [case-studies/](case-studies/) | What happened when a user asked the agent for a new panel |

**Open**

| Document | What it is |
|---|---|
| [to-be-tested.md](to-be-tested.md) | Changes that the maintainer means to try, most of them through admin mode |

`agent-notes/` holds findings about *how to work on this system* rather than about the code: how a provider behaves, and lessons that cost a
deploy to learn. They are copies of an agent's own working notes. This repository is public, so only notes without operational detail are
copied here.

## The capability atlas

`spatial-toolkit.html` is the source of the **capability atlas** — the deployed agent's tool
inventory, enumerated from the running `agent-api` container rather than written from
documentation. It is published as a private Claude artifact and updated **in place at the same
URL** whenever the tool surface, the delivery contract or the stated limits change; keeping the
source here means the published page is no longer only recoverable from a scratch directory.

To update it: re-enumerate from the running container (do not edit the list from memory — a
regex that assumed every tool name contains an underscore silently missed `regionalize` once),
edit this file, and republish to the existing artifact URL. The family counts in each
`<h2>…<span class="n">N tools</span>` header must match the number of `.tool` entries beneath
it; the standfirst and footer totals exclude `execute_code`.
