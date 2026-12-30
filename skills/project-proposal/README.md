# project-proposal

A Claude Code skill that writes a project proposal a reviewing engineer can check without
asking. The proposal is one markdown file with ten fixed sections. Each section says what
exists today and what changes, and ends with a page brief. From the briefs the skill builds
twelve pages: a cover, a contents page and one page per section, as one HTML file and a PDF.

```bash
/plugin marketplace add arigsela/claude-agents
/plugin install project-proposal@claude-agents-marketplace
```

## What it holds to

- Every fact comes from a file the skill read or from you. Each source is listed in the
  front matter.
- A choice that changes what gets built, and that neither settles, is marked `proposed`
  where it appears and asked in section 10 with the decision it blocks. It is never
  written as decided.
- The outline is fixed. A section with little to say stays, starting `Not applicable:`
  with the reason.
- `scripts/check_proposal.py` validates the file. The skill fixes the proposal, never the
  check.

## The ten sections

| # | Section |
|---|---|
| 01 | Problem & requirements |
| 02 | Architecture & data flow |
| 03 | Services & decisions |
| 04 | Networking & security |
| 05 | Deployment / build order |
| 06 | Infrastructure code & CI/CD |
| 07 | Testing & observability |
| 08 | Scale, HA & DR |
| 09 | Cost & troubleshooting |
| 10 | Risks, open questions & rollback |

## How a run goes

1. It reads the project: code, infrastructure code, CI configuration, notes and the
   tickets you point to.
2. It settles the why and the decisions with you, using `superpowers:brainstorming` for
   the conversation only.
3. It writes `<project folder>/proposal/<slug>-proposal.md` from the template and runs the
   validator until it passes.
4. A builder check reads the proposal as the engineer who must build it. You approve the
   result.
5. It draws a draw.io diagram for each page that needs one, compares each with its brief,
   and builds `proposal/pages/index.html` and the PDF.

When reviewers answer the open questions, bring the proposal back. The skill edits only
the sections the answers affect, raises `version`, records the change, and tells you which
pages changed.

The skill works on local files only. It does not publish or send the proposal, and it does
not run the deploy, test or cleanup commands it writes.

## AI and agent projects

When the project calls a model, the skill looks for an AI design brief at
`proposal/*-ai-brief.md`, written with the AI system design lens of the `architect`
plugin. Rows the brief marks `decided` are settled; the rest stay `proposed`. The whole
path is in [`docs/ai-architect-workflow.md`](../../docs/ai-architect-workflow.md).

## Requirements

| Needs | For |
|---|---|
| The `superpowers` plugin | `superpowers:brainstorming` and its builder check (required) |
| Python 3 with PyYAML | The validator and the page build |
| The draw.io desktop app | Pages that carry a diagram. Without it those pages cannot be built |
| Google Chrome or Chromium | The PDF and the check that every page fits. Set `PROPOSAL_BROWSER` to another browser's path |

Optional: the `architect` plugin (AI design briefs, trade-off lenses) and the
`aws-architecture-diagram` skill (AWS icons in the diagrams).

## Files

| File | Use |
|---|---|
| `skills/project-proposal/SKILL.md` | The steps, the front matter and the bounds |
| `skills/project-proposal/assets/proposal-template.md` | The empty proposal |
| `skills/project-proposal/references/sections.md` | What each section must hold |
| `skills/project-proposal/references/page-brief.md` | The page brief format |
| `skills/project-proposal/references/pages.md` | How to draw the diagrams and build the pages |
| `skills/project-proposal/scripts/check_proposal.py` | The validator |
| `skills/project-proposal/scripts/render_pages.py` | Builds the pages and the PDF |

## Tests

From the repo root:

```bash
python3 -m pytest tests/project_proposal -q
```

## Moving from a personal copy

If you installed this skill by hand at `~/.claude/skills/project-proposal/`, delete that
folder after installing the plugin, so the two copies do not drift.
