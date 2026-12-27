# architect

One Claude Code skill for architecture consulting. It replaces four separate plugins:
`aws-well-architected`, `cloud-design-patterns`, `devops-architect` and
`platform-engineering-architect`. It also adds lenses for system design, agentic
platforms and AI system design.

```bash
/plugin install architect@claude-agents-marketplace
```

## Lenses

| Lens | Covers | Files |
|---|---|---|
| System design | Designing from requirements: capacity estimates, load balancing, caching, data stores and sharding, consistency, queues, APIs, rate limiting, and worked designs (chat, feed, notifications, checkout, file sync and more) | `references/system-design/` |
| Well-Architected | AWS pillar reviews, trade-offs, remediation roadmaps | `references/well-architected/` |
| Cloud design patterns | Strangler fig, sagas, outbox, pub-sub, circuit breaker, CQRS, BFF, sidecar, queue-based load leveling, priority queue, API routing | `references/cloud-patterns/` |
| DevOps | 12-Factor compliance and the DevOps maturity journey, scored | `references/devops/` |
| Platform engineering | IDP design with CNPA, Microsoft, Team Topologies, DORA; SRE: SLIs, error budget policy, burn-rate alerting, incident response | `references/platform-engineering/` |
| Agentic platform | Agent infrastructure and governance: identity, tools and approvals, sandboxes, evals, model gateway, autonomy levels | `references/agentic-platform.md` |
| AI system design | One AI, LLM, RAG or agent use case in nine steps: scope, feasibility, pattern (rules to agent), request path, model strategy, knowledge and tools, security and governance, evaluation, cost and operations. Ends in an AI design brief | `references/ai-system-design/` |

`SKILL.md` holds the shared consulting workflow and a table for picking the lens. When the
`codex` skill is installed, the workflow can send a finished draft to Codex (consult mode)
for an adversarial review before delivery; it skips that step otherwise. Each
lens's `workflow.md` and deeper files load only when a question needs them, so the
skill's always-loaded description stays one entry instead of four.

## From an AI use case to a proposal

The AI system design lens walks one use case through nine steps, one step per message,
and writes the confirmed decisions to `<project folder>/proposal/<slug>-ai-brief.md`.
Each choice in the brief is marked `decided`, `proposed` or `assumption`, and every
`proposed` or `assumption` row is also an open question that names the decision it
blocks. The `project-proposal` skill then reads the brief as its notes and writes the
ten-section proposal. The whole path is in
[`docs/ai-architect-workflow.md`](../../docs/ai-architect-workflow.md).

`checks.md` in the lens holds field checks: controls that looked done on a running agent
platform and were not, each with the evidence that settles it.

For a scored client maturity assessment with Excel and Word deliverables, use the
`infra-maturity-assessment` skill. Its optional AI & Agent Platform tab uses the same
model as the agentic platform lens.

## Migrating from the old plugins

```bash
/plugin uninstall aws-well-architected@claude-agents-marketplace
/plugin uninstall platform-engineering-architect@claude-agents-marketplace
/plugin install architect@claude-agents-marketplace
```

`cloud-design-patterns` and `devops-architect` were never listed as installed plugins
here. If you copied them into `~/.claude/skills/`, delete those copies.
