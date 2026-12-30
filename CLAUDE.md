# CLAUDE.md

This file provides guidance for Claude Code when working with this repository.

## Repository Overview

**AI Agent Learning Lab** - A collection of production-ready AI agents demonstrating different Anthropic integration patterns for Kubernetes automation.

## Projects

| Project | Architecture | Key Features |
|---------|--------------|--------------|
| **cluster-scanner/** | Ralph Orchestrator (3 hats) | Scans via oncall-agent-api, severity analysis, Slack alerts |
| **k8s-monitor/** | Multi-Agent + Claude SDK | Long-context monitoring, trend detection, Slack alerts |
| **oncall-agent-api/** | FastAPI + Anthropic API | HTTP API, Slack /oncall, GitOps PRs, incident memory |
| **youtube-mcp/** | MCP Server | YouTube transcript extraction and summarization |
| **pr-triage/** | GitHub composite action + Anthropic API + Jev | Labels PRs review:skip/skim/read from policy rules; calibration CLI |
| **skills/explainer/**, **skills/review-retro/** | Claude Code plugin skills | GitOps and Terraform/OpenTofu PR explainer (Artifact), with service, ticket and plan (one-pager) explainers sharing its scripts; retro of /code-review sessions |
| **bug-investigator/** | GitHub composite action + claude-code-action + mcp-grafana | Investigates a `bug` issue (docs, code, PRs, deploy timeline, Loki/Prometheus scoped to one namespace); a script verifies every evidence link before one comment is posted; `n8n` baseline mode |
| **skills/readiness/** | Claude Code plugin skill | `/production-readiness <repo>`: scripted facts and rule checks over app repo, deploy folder, Backstage, cluster and GitHub; model judgments checked by `verify.py`; terminal report, or with `--html` an interactive HTML page (Artifact) |
| **skills/blog-diagrams/** | Claude Code plugin skill | Animated architecture, flow and approval diagrams for blog posts: a JSON spec in one house look, a layout check, and a 2x PNG, GIF and MP4 rendered by headless Chrome over the DevTools protocol |
| **skills/architect/** | Claude Code plugin skill | Architecture consulting in seven lenses. The AI system design lens walks one AI or agent use case through nine steps and writes an AI design brief, which the `project-proposal` skill turns into a proposal (`docs/ai-architect-workflow.md`) |
| **skills/project-proposal/** | Claude Code plugin skill | A proposal in ten fixed sections that engineers can review without asking: every fact from a file or the user, open choices marked `proposed`, `check_proposal.py` as the validator, and `render_pages.py` building twelve pages (HTML and PDF) with draw.io diagrams. Needs `superpowers:brainstorming`; reads an AI design brief from `architect` |
| **skills/tmux-orchestrator/** | Claude Code skill (manual install, symlinked to `~/.claude/skills/`) | One Claude Code session runs agent sessions as tmux panes through `scripts/agents.sh`; hooks record each pane's state for the borders and status bar; README walks through the macOS setup |

## Quick Commands

```bash
# Cluster Scanner (replaces k8s-monitor)
cd cluster-scanner && ./test-local.sh  # Local test (needs port-forwarded oncall-api)

# K8s Monitor (legacy)
cd k8s-monitor && ./run_once.sh       # Single monitoring cycle
cd k8s-monitor && ./start.sh          # Continuous monitoring

# OnCall Agent API
cd oncall-agent-api && source venv/bin/activate && uvicorn src.api.api_server:app --reload --port 8000
curl http://localhost:8000/docs       # Interactive docs

# PR Triage (needs TYPESAFE_API_KEY and ANTHROPIC_API_KEY)
uv run --project pr-triage python -m pr_triage features --repo arigsela/kubernetes --pr 650
uv run --project pr-triage python -m pr_triage run --repo arigsela/kubernetes --pr 650 --dry-run
uv run --project pr-triage python -m pr_triage calibrate --repo arigsela/kubernetes --limit 200 --out pr-triage/calibration/<name>.md

# Tests
pytest tests/ -v                      # Run tests
```

## Architecture Patterns Demonstrated

1. **Multi-Agent Orchestration** (k8s-monitor)
   - Subagents defined in `.claude/agents/*.md`
   - Long-context session management with smart pruning
   - MCP servers for Kubernetes and Slack

2. **Stateless API** (oncall-agent-api)
   - Direct Anthropic API + custom tools
   - Session-based conversations (30-min TTL)
   - Service catalog embedded in system prompt
   - GitOps PR creation, Slack integration

3. **Ralph Orchestrator** (cluster-scanner)
   - 3-hat event flow: scanner → analyzer → notifier
   - Queries oncall-agent-api instead of direct kubectl
   - Ralph memories for trend detection across cycles

4. **MCP Server Development** (youtube-mcp)
   - Custom MCP server implementations

5. **Risk-Based PR Triage** (pr-triage, pr-explainer, review-retro)
   - Deterministic policy rules first, then Jev for a calibrated decision, then Claude only when Jev is unsure
   - The policy is read at the PR's base commit; every failure falls back to `review:read`
   - Skills produce grounded facts with scripts; the model only writes text that is verified before use
   - The workflow in arigsela/kubernetes pins the action by commit SHA, so bump it after changing `pr-triage/`

## Code Quality

```bash
black src/                # Format
ruff check src/           # Lint
pytest tests/ -v          # Test
```

## Key Files

- `*/README.md` - Project documentation
- `*/.claude/agents/*.md` - Subagent definitions
- `*/src/` - Source code
- `*/tests/` - Test suites
- `docs/ai-architect-workflow.md` - AI architecture consulting path: `architect` (AI system design lens) to an AI design brief, then `project-proposal`
- `pr-triage/calibration/*.md` - Triage calibration reports (re-run after changing thresholds, questions or the Jev model)
- `docs/superpowers/specs/2026-09-30-pr-review-toolkit-design.md` - PR review toolkit design, with its plan under `docs/superpowers/plans/`
- `docs/superpowers/specs/2026-10-15-explainer-plugin-design.md` - explainer plugin (pr, service, ticket) design and plan
- `docs/superpowers/specs/2026-10-25-production-readiness-plugin-design.md` - readiness plugin design, with its plans `docs/superpowers/plans/2026-10-25-readiness-plugin.md` and `docs/superpowers/plans/2026-10-25-portal-scorecard.md` (Backstage scorecard)
