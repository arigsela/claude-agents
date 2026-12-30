# AI architecture consulting: from a client request to a proposal

How I take an AI or agent project from a client's first request to a proposal engineers
can review. Two skills do the work, with one file handed between them.

| Stage | Skill | Reads | Writes |
|---|---|---|---|
| 1. Walk the design | `architect`, AI system design lens | The client's request, the project's files, my answers | `<project folder>/proposal/<slug>-ai-brief.md` |
| 2. Write the proposal | `project-proposal` | The brief and the project's files | `<project folder>/proposal/<slug>-proposal.md`, then twelve pages as HTML and PDF |

To review an agent system that already runs, see [Reviewing a running system](#reviewing-a-running-system).

## Where the skills live

- **`architect`** is a plugin in this repo: `skills/architect/`. The lens is
  `skills/architect/skills/architect/references/ai-system-design/` (`workflow.md`,
  `checks.md`, `brief-template.md`).
- **`project-proposal`** is a plugin in this repo: `skills/project-proposal/`. The skill is
  `skills/project-proposal/skills/project-proposal/` (`SKILL.md`, `references/`, `assets/`,
  `scripts/`).

## Stage 1: walk the design

Start a session in the client's project folder and describe the use case:

```text
Walk me through the AI architecture for <use case> so I can propose it.
The project folder is <path>.
```

The lens runs nine steps, one per message. Each step asks at most five questions, plays
its decisions back as a table, and writes the section to the brief once I confirm it.
"Unknown" is a valid answer: it becomes an open question and the walk goes on.

| Step | Settles |
|---|---|
| 1. Scope | The problem, the users, what happens today and what it costs, the task list, the success measure, the human's role, what is out of scope |
| 2. Feasibility | A score for value, data, risk and technology per task, and a verdict: go, go with human review, or not yet |
| 3. Pattern | For each task, the simplest pattern that does the job: rules, classic ML, one prompt, retrieval, tools, a workflow, an agent |
| 4. Request path | One request as numbered steps, with trust boundaries, calls that leave the network and human approval points |
| 5. Model strategy | Hosting, a model tier per task, version pinning, the fallback, how prompts are stored |
| 6. Knowledge and tools | Where each kind of fact comes from; each tool with its class, credential and approval |
| 7. Security and governance | Identity, guardrail layers, human approvals, the audit record, data sent to the provider, the owner, the risks |
| 8. Evaluation | The evaluation set, the measures and thresholds, the judge, what a failed gate blocks |
| 9. Cost and operations | Cost per task against today, budgets, loop bounds, the kill switch, rollout stages, the build order, failure drills |

The walk can end early, and both endings are results I can take to the client:

- Step 2 says "not yet". The brief names what must change first, such as the data to collect.
- Step 3 finds that no task needs a model. The design goes to the system design lens.

### What the brief holds

The brief is tables and short lists, 150 to 300 lines. Every choice carries one status:

- `decided`: I said so, or a file shows it. The brief names which.
- `proposed`: the skill's recommendation, not yet agreed.
- `assumption`: a value assumed in order to carry on.

Every `proposed` and `assumption` row is also an open question that names the decision it
blocks. The brief settles the AI design only. Cloud services, network, infrastructure
code, CI and recovery targets are settled in the proposal.

When I cannot answer during a session, the lens fills every step from the request and the
files and marks nothing `decided` that the client did not state.

## Stage 2: write the proposal

```text
Write the proposal for <project>. The project folder is <path>.
```

`project-proposal` finds `proposal/*-ai-brief.md` in the project folder and treats it as
the notes that hold the decisions:

- `decided` rows are settled and are not asked again.
- `proposed` and `assumption` rows are written as `proposed` and asked in section 10.
- The brief's open questions move to section 10.
- Its part "When the project calls a model" (`references/sections.md`) says where each
  brief section lands in the ten proposal sections.

If the project calls a model and no brief exists, `project-proposal` says so and asks
whether to run the lens first.

| Brief section | Proposal sections |
|---|---|
| 1 Scope, 2 Feasibility | 01 Problem & requirements |
| 3 Pattern | 02 Architecture & data flow, 03 Services & decisions |
| 4 Request path | 02 Architecture & data flow |
| 5 Model strategy | 03 Services & decisions, 06 Infrastructure code & CI/CD, 08 Scale, HA & DR |
| 6 Knowledge and tools | 03 Services & decisions, 04 Networking & security |
| 7 Security and governance | 04 Networking & security, 10 Risks, open questions & rollback |
| 8 Evaluation | 06 Infrastructure code & CI/CD, 07 Testing & observability |
| 9 Cost and operations | 05 Deployment / build order, 08 Scale, HA & DR, 09 Cost & troubleshooting, 10 Risks, open questions & rollback |

## Reviewing a running system

For a system that already runs, ask for the lens's field checks:

```text
Review <system> against the AI system design field checks.
```

`checks.md` lists controls that looked done on a running agent platform and were not.
Each one names the evidence that settles it. Examples: an evaluation gate that runs after
deployment and blocks nothing, a tool server that never checks its caller, an audit
record with no human caller or approver. For the platform many agents share (identity,
gateway, autonomy levels), add the agentic platform lens.

## How the lens was tested

The lens was written test-first: the same client scenario was run with and without it.

| Run | Brief length | Outline | Feasibility verdict per task | Pattern chosen per task |
|---|---|---|---|---|
| Without the lens, two runs | 513 and 549 lines | Two different outlines, 15 and 17 sections | Absent in both | Absent in both; one run put a model on every task |
| With the lens, three runs | 264, 265 and 300 lines | The template's, identical | Present in all | Present in all; half the tasks use no model |

In a live conversation the lens stops after step 1, asks five questions, and writes
nothing before the answers are confirmed (three runs, two scenarios).

The hand-off was tested the same way, by running `project-proposal` on a brief with
nobody to ask.

| | Before the change | After the change |
|---|---|---|
| Validator | Passed on the third run | Passed on the first run |
| Brief items with no proper place in the ten sections | 16, among them feasibility, approvals, rollout stages, the evaluation set and failure drills | 8 small ones, such as the monthly budget stop and the checks after release |
| Worked out by the proposal run itself | The risks, the build order, who approves a release, and the infrastructure | The infrastructure only, which the brief leaves to the proposal |

The 8 that remained were then given a place too. That last edit was checked against the
validator and the skill's own tests, not with another full run.

## Sources

- Tech Fusionist, "AI Architect From Scratch to Production" (visual playbook).
- OWASP Top 10 for LLM Applications:
  https://owasp.org/www-project-top-10-for-large-language-model-applications/
- Field checks: findings from an audit of a running agent platform against those practices.
