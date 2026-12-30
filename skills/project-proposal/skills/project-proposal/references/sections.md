# The ten sections

Every proposal has these ten sections, in this order. The heading form is fixed: two hashes, a two-digit number, a middle dot, the name. Example: `## 01 · Problem & requirements`.

## What every section holds

1. **Today:** what exists now, taken from files you read. Name the file or note each fact came from.
2. **Change:** what this proposal changes in that area.
3. The content listed for the section in the table below.
4. One line `**Takeaway:** <one sentence, at most 20 words>`: what a reviewer should remember from this page.
5. The page brief, as the last block of the section. Its format is in `page-brief.md`.

## What each section must hold

| # | Heading | Must hold | Where the facts come from |
|---|---|---|---|
| 01 | Problem & requirements | The problem and who has it. A requirements table: functional, auth, scale, latency, reliability, security, recovery, as they apply. Constraints. What success looks like. | The request, tickets and notes the user points to, and the answers from the brainstorm. |
| 02 | Architecture & data flow | The boundaries (account, region, network, cluster), the parts, and the main request or event path as numbered steps. What is reused and what is new. | Entry points, infrastructure code and existing diagrams. |
| 03 | Services & decisions | A choice table with the columns choice, picked, over, because. The data model or key design when there is one. | The decisions settled in the brainstorm, and the choices already visible in the code. |
| 04 | Networking & security | Where it runs and what can reach it. The defence layers, in order. One least-privilege example from the real design, in words: who may do which actions on what. Secrets, encryption, audit. | Network and access definitions, permission policies and secrets configuration. |
| 05 | Deployment / build order | A numbered build order. How to try the change once it is deployed. | Existing deploy scripts, the pipeline and the run instructions in the repo. |
| 06 | Infrastructure code & CI/CD | Which tool defines the infrastructure, which files hold it and what each defines, in words. The release flow: canary, approval, rollback. The pipeline stages. | The infrastructure-code files and the CI configuration in the repo. |
| 07 | Testing & observability | A test table (kind, how). A metrics and alarms table (metric, alarm when). Logs, traces, dashboards. | Test folders, the pipeline's test stages, alarm and dashboard definitions. |
| 08 | Scale, HA & DR | A scaling table (part, how it scales, watch out). What is highly available by default and what is not. Critical paths. Recovery targets and how they are met. | Scaling, replica and backup settings in the infrastructure code. |
| 09 | Cost & troubleshooting | A cost table (item, estimate). A troubleshooting table (symptom, likely cause, fix). | Bills or usage exports the user gives you, and public price pages. |
| 10 | Risks, open questions & rollback | Risks, each with what lowers it. Questions for reviewers, each naming the decision it blocks. Rollback and cleanup steps. What approval unlocks. | The brainstorm's open points and the earlier sections. |

## When the project calls a model

A project that uses a prompt, retrieval, tools or an agent holds more than the table above lists. Each section also holds the items below. They come from the AI design brief (`proposal/*-ai-brief.md`, from the AI system design lens of the architect skill) when one exists. The last column gives the brief's section.

| # | Also holds | Brief section |
|---|---|---|
| 01 | What is in scope and out of scope. The human role: which decisions stay with a person. The success measure with its value today. A task table (task, volume, what a wrong result costs). A feasibility table (task, value, data, risk, technology, verdict, why). | 1, 2 |
| 02 | In the numbered path, mark each step that crosses a trust boundary, each call that leaves the network with the data in it, and each human approval. A timing table (task; sync, async or batch; latency it needs). | 4 |
| 03 | One row for each task in the choice table: picked is the pattern (rules, classic ML, one prompt, retrieval, tools, workflow, agent), over is the pattern one step simpler or "nothing simpler exists", because is why. The model rows: hosting, the one path every model call takes, model tier for each task, version pinning, prompt storage. A sources table (kind of fact, source of truth, how it reaches the model, how fresh). What is kept in memory and in caches. | 3, 5, 6 |
| 04 | The system's own identity, who may call it and how that is checked, and whose permissions it acts with. A tool table (tool; class: read, propose or act; credential; approval; safe to repeat). A human-approval table (action, pattern, who approves, expires after). The guardrail layers as the defence layers: input, retrieval, tool, output. What data goes to the model provider and under which terms. What the audit record holds. | 6, 7 |
| 05 | A rollout table (stage, who gets it, what the system does without a person, gate to the next stage). The build order puts the evaluation set first when none exists. | 9 |
| 06 | Where prompts are stored and how they are versioned. The evaluation gate in the release flow: when it runs, what a failure blocks, which failures fail it outright, who approves a release. | 5, 8 |
| 07 | The evaluation set: size, where the cases come from, who labels them, who owns it. The judge: a person, code or a model. A thresholds table (measure, threshold, level) beside the test table. What is checked after release: shadow mode, sampled judging, staff feedback, incidents added as cases. | 8 |
| 08 | The fallback model or the degrade path. The loop bounds: most steps, time and spend for one run. The provider's quota as a capacity item. | 5, 9 |
| 09 | Cost per task today against cost per task with AI, with the staff hours it adds or saves. The budget, its alert and its hard stop. A failure-drill table (drill, symptom, action, how to verify) beside the troubleshooting table. | 9 |
| 10 | The brief's risks and its open questions. The kill switch, in the rollback steps. The named owners. | 7, 9, open questions |

A page still shows at most two tables. Keep every table in the text and put on the page the two a reviewer needs most.

Where the brief leaves one of these out, do not fill it in: write "not recorded" and ask it in section 10.

## Rules for all sections

**Choices nobody made.** A choice that changes what gets built, and that neither the user nor the files settle, is marked `proposed` where it appears and is a question in section 10. Do not write it as decided. When the notes give no alternative or no reason for a decision, write "not recorded" in that cell. Do not make one up.

**The project's own stack.** Name only the cloud, infrastructure-code tool, CI system and languages that the files show. Do not assume any of them. Terraform or OpenTofu, GitHub Actions or CircleCI: write whichever the repo uses, with the file that shows it. If the project has no such tool yet, say so, and make the choice a row in section 03. A file shows what is configured, not what runs: when a file and a note disagree, record both and ask in section 10.

**A section that does not apply.** It still appears, so reviewers see it was considered. Start its text with `Not applicable:` and say why in one paragraph, for example "Not applicable: the service reuses the existing private subnet, so there is no network change." It needs no Today and Change lines. Give it a short brief with layout `list`. Its page may show as few as 10 words.

**No infrastructure code.** The readers are engineers and technology leads deciding whether to build this. They need to know what the infrastructure code defines, not to read it. So a proposal holds no Terraform, OpenTofu, CloudFormation or Bicep excerpt, in the text or on a page: say what the resource is, what it allows and which file defines it, in a sentence, a table or a list. The check fails a block marked `hcl`, `tf`, `terraform`, `tofu`, `cloudformation` or `bicep`.

**Other code.** A command a reviewer would run or an example request or response may be shown: at most 12 code lines on a page. Each excerpt is copied from the project, with the file named, or marked `(proposed)`. Put the excerpt in a fenced block in the section text: every code line in the brief must also be in the text.

**Numbers.** Every number states where it comes from (a file, an export, a measurement with its date) or has the word estimate beside it.

**Costs.** Every cost is an estimate and says so. State the usage it assumes, and the date and source of the prices. Never present a cost as a quote.

**Commands.** Deploy, test and cleanup commands are written in the proposal. Do not run them.

**No filler.** Leave out advice that is not about this project. No slogans, no superlatives, no "best practice" without the reason.

**Plain words.** No internal rule codes or shorthand a reviewer would have to look up. Ticket IDs are fine.
