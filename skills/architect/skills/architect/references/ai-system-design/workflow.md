# AI System Design

> AI system design lens of the `architect` skill. The other files in this folder are
> `checks.md` (the questions, options and field checks for each step) and
> `brief-template.md` (the AI design brief: copy it and fill it in).

Use this lens to take one AI use case from a business request to a design that can be
proposed and built. A use case here is any system that calls a model: a single prompt,
retrieval, tools, a workflow with model steps, or an agent.

The result is an **AI design brief**: one markdown file of settled decisions and open
questions. The `project-proposal` skill reads it as its notes and writes the proposal
from it.

This lens designs one use case. The platform many agents share (identity, gateway, audit
and autonomy levels across an organisation) is the agentic platform lens,
`../agentic-platform.md`. Use both when the use case is the first agent on a new platform.

## Workflow

Nine steps, in order. Each step fills one numbered section of the brief.

| Step | Settles | Proposal section it feeds |
|---|---|---|
| 1. Scope | The problem, the users, what happens today and what it costs, the task list, the success measure and its baseline, the human's role, what is out of scope | 01 |
| 2. Feasibility | A score for value, data, risk and technology, and a verdict: go, go with human review, or not yet | 01 |
| 3. Pattern | For each task, the lowest rung that does the job: rules, classic ML, one prompt, retrieval, tools, a workflow, an agent | 02, 03 |
| 4. Request path | One request as numbered steps: trust boundaries, calls that leave the network, human approval points, where logs are taken | 02 |
| 5. Model strategy | Hosting, a model tier per task, version pinning, the fallback, how prompts are stored | 03, 06, 08 |
| 6. Knowledge and tools | Where each kind of fact comes from and how fresh it is; each tool with its class, credential and approval | 03, 04 |
| 7. Security and governance | Agent and caller identity, guardrail layers, human approvals, the audit record, what data goes to the provider, the owner, the risks | 04, 10 |
| 8. Evaluation | The golden set, the measures and thresholds, the judge, what a failed gate blocks | 06, 07 |
| 9. Cost and operations | Cost per task against today, budgets, loop bounds, the kill switch, rollout stages with the autonomy at each, the build order, failure drills | 05, 08, 09, 10 |

Read the matching section of `checks.md` when you start each step, not all of it at once.

## How to run the walk

**When the user is in the conversation,** take one step per message:

1. Say which step this is and what it settles, in one line.
2. Ask the step's questions that the request and the files have not answered: at most
   five in one message, one line each, the ones that block this step's decisions first.
   "Unknown" is an answer. It becomes an open question and the walk goes on.
3. When the answers are in, play the step's decisions back in the brief's table form and
   ask the user to confirm or change them.
4. Write the confirmed section to the brief, then start the next step.

Do not draft later steps while an earlier one is unconfirmed. A model choice made before
the pattern is known gets remade.

**When the user cannot be asked,** fill every step from the request and the files, and go
on to the end. Nothing is `decided` in that run except what the request or a file states.

**Status of every choice.** Each choice in the brief carries one of three words:

- `decided`: the user said so, or a file shows it. Name which.
- `proposed`: your recommendation. It also goes in the brief's open questions, with the
  decision it blocks.
- `assumption`: a value you had to assume to carry on. It also goes in the open questions.

A row or line with no status word reads as `proposed`.

**Two early exits.** Both are complete results, not failures.

- Step 2 verdict is "not yet": the brief ends after section 2 with what must change first
  (the data to collect, the risk to lower).
- Step 3 finds no task that needs a model: the brief records that, and the design goes to
  the system design lens (`../system-design/workflow.md`).

## The brief

Copy `brief-template.md` to `<project folder>/proposal/<slug>-ai-brief.md`. The project
folder is the one the user names; with none named, use the current directory and say so.

The brief is tables and short lists. Each step fills its own section of the template and
adds no other headings. A section holds its tables and at most five lines of text. A
finished brief is 150 to 300 lines. The design narrative, the diagrams and the build
commands belong to the proposal, which is written from the brief.

The brief settles the AI design only. It does not choose cloud services, network layout,
infrastructure code, CI or recovery targets: the proposal settles those from the
project's files, with the system design lens when they are open.

Every number names its source (a file, an export, the user's words) or has the word
estimate beside it. A fact nobody gave is an open question, not a guess.

When the brief is complete, give the user its path, the count of `proposed` and
`assumption` rows, and this next step: run the `project-proposal` skill and name the brief
as the notes that hold the decisions.

## Anti-patterns

- **An agent where a rule would do.** A model on a step whose logic is fixed and known is
  slower, dearer and less consistent than code.
- **One giant agent for everything.** Small scoped tasks, each on its own rung.
- **A date promised from a demo.** A demo has five friendly users and clean data.
- **A model picked from a leaderboard.** Pick it on the use case's own evaluation set.
- **A fallback nobody tested.** A fallback model counts only when it passes the same set.
- **Evaluation after release.** A gate that reports after the change is live blocks nothing.
- **Approval nobody reads.** Approving everything is approving nothing.
- **One shared credential for every agent and tool.**
- **A brief written as a proposal.** Prose, diagrams and a second outline hide the
  decisions the proposal needs.

## Sources

- Tech Fusionist, "AI Architect From Scratch to Production" (visual playbook): the scope,
  feasibility, pattern ladder, model strategy, evaluation and readiness practices.
- OWASP Top 10 for LLM Applications:
  https://owasp.org/www-project-top-10-for-large-language-model-applications/
- Field checks: findings from an audit of a running agent platform against those practices.
