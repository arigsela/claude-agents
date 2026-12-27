# AI System Design: checks for each step

> Part of the AI system design lens (`workflow.md`). One section per step. Each has the
> questions to ask, the options to weigh, and **field checks**: controls that looked done
> on a running agent platform and were not. A field check names the evidence that settles it.

## Step 1: Scope

Ask:

- What happens today, step by step? Who does it?
- How many per month, how long does each take, and what does one cost? Cost per task
  today = volume × time × hourly rate. If the client cannot say, it is an open question
  that blocks the go or no-go.
- Who are the users, and are any of them hostile?
- What measure moves if this works, and what is its value today?
- Which decision must stay with a person?
- What is good enough? What is explicitly out of scope?
- Which data exists, who owns it, and may it leave the company or the region?
- Deadline, budget, regulation.

Then split the use case into tasks. "AI for customer service" is at least five: understand
the request, answer from policy, look up an account, take an action, hand off to a person.
Each task gets its own volume and its own cost of a wrong result.

## Step 2: Feasibility

Score each task from 1 to 5 on four lenses.

| Lens | Question | 1 means | 5 means |
|---|---|---|---|
| Value | Is there a measurable business benefit? | Nobody can name the measure | A known cost or delay falls |
| Data | Is there enough, is it reachable, is it clean? | None, or nobody may use it | Complete, owned, accessible |
| Risk | What does a wrong result cost, and is the use regulated? | A reader shrugs | Money moves, harm, or a regulated decision |
| Technology | Can today's models do it reliably? | Unproven | Routine |

Verdict:

- **Go:** value and technology at 4 or more, data at 3 or more, risk at 3 or less.
- **Go with human review:** risk at 4 or more, the rest as above. A person decides every case.
- **Not yet:** data at 2 or less, or technology at 2 or less. Say what must change.

With several candidates, start with the internal, low-risk, high-volume one. It builds
the shared parts and the trust that the riskier ones need.

## Step 3: Pattern

Pick the lowest rung that does the task, and write why the rung below does not.

| Rung | Use when | Why not higher |
|---|---|---|
| Rules or code | The logic is fixed and known | A model is slower, dearer and less consistent |
| Classic ML | Structured data and a clear label to predict (fraud score, churn) | A model is hard to evaluate on tabular prediction |
| One prompt | Language in, language out, no outside facts | |
| Retrieval | Answers must come from documents that change | |
| Tools | The model needs a live fact or one action from a system | |
| Workflow | Several steps in a fixed order, some of them model steps | An agent takes a different path each run |
| Agent | The steps cannot be known in advance | Every extra step is another chance to go wrong |
| Several agents | Clear boundaries: different owners, domains, or more than about ten tools | Coordination costs more than it saves |

Rules that hold on every rung:

- Regulated or money-moving paths are workflows. The model reads and proposes; code and
  people decide.
- Numbers are computed by code. Prices, balances and stock come from the system of record.
  The model explains them and never produces them.
- A good design often uses no model for half its tasks.

## Step 4: Request path

Write one request as numbered steps, then answer:

- Where are the trust boundaries, and which steps cross one?
- Which calls leave the network, and what data is in them?
- Where does personal data flow?
- Where does a person approve?
- Where are logs and evaluation data taken?

Per task, pick the timing from the real need: sync when a user waits (seconds), async for
work that arrives (minutes), batch for work nobody waits on (hours, cheapest). Put a queue
between arrivals and the model, so a rate limit becomes a delay and not an outage. Make
consumers safe to run twice and give failed calls a dead-letter queue. Wrap a legacy
system behind a clean read API before an agent touches it.

## Step 5: Model strategy

Judge each candidate on five things: quality on your own evaluation set, latency at the
95th percentile, cost per task at the expected volume, where data is processed and
stored, and control (can you pin a version, can you switch vendor).

| Hosting | Strength | Watch for |
|---|---|---|
| A product that already does this | Fastest value | Data access, customisation, lock-in |
| A hosted model API | Best quality, nothing to run | Per-token cost, data terms |
| A private endpoint in your cloud | Enterprise terms, data stays in region | Quota limits |
| Open-weight models you host | Control, flat cost at volume | GPUs, an operations team, upgrades |

- **Tier per task.** A small fast model classifies and routes. A larger one takes the
  hard cases. A cascade tries the small model first and escalates on low confidence.
- **Fallback.** Name a second model or provider, or a degrade path: queue the work, hand
  it to a person, fall back to plain search. A fallback model counts only when it passes
  the same evaluation set.
- **Prompts are configuration.** Stored outside code, versioned, reviewed like code,
  tested on the golden set before release, and logged with every response.
- **Fine-tuning** changes behaviour and format at high volume. It does not add knowledge;
  retrieval does.
- **A model change is a decision.** Record the evaluation results side by side before the switch.
- **Quota is capacity.** Ask for it before launch day.

Field checks:

- **Every model caller sits behind one access path.** List them all: the agents, the
  evaluation judge, batch jobs, older services. A caller with its own provider key is
  outside the budget and the logs. Evidence: a search for the key and the provider's
  address across the deployed configuration.
- **Pinned or floating.** Know whether each model name is a dated version or an alias
  that moves.

## Step 6: Knowledge and tools

Knowledge:

- For each kind of fact, name the source of truth and how it reaches the model: in the
  prompt (small, stable text), by retrieval (large or changing text), or by a tool call
  (live data).
- If retrieval is used, decide: parsing and chunking, the metadata each chunk carries,
  keyword and vector search with re-ranking as the default, a freshness target, and how
  deletions reach the index. Copy the source's permissions onto the chunks and filter at
  query time: the model must never know more than the user may.
- Version the document, the chunker, the embedding model, the index and the prompt, so
  an answer can be traced.
- Memory: who can write to it, how long it lives, and what stops a poisoned entry.
- Every cache key includes who is asking.

Tools:

- One purpose each. Typed inputs, validated. The permission check is inside the tool.
- Writes take an idempotency key. Errors tell the model what to do next.
- No free-form shell, SQL or "run this command" tool.
- Give each tool a class: read, propose or act. Every act tool needs approval or a
  written reason why not.
- For MCP servers: an approved list, authentication on each server, scopes per tool, and
  a log of every call.

Field checks:

- **The tool server checks its caller.** If approval lives in the agent runtime and the
  tool server accepts any caller on the network, approval can be walked around.
  Evidence: call a write tool directly from outside the runtime.
- **One credential per class.** A read agent that runs on the same account as an act
  agent is not read-only. Evidence: what the credential can do, not what the tool list says.
- **"Read" describes the verb, not the reach.** A read tool with a broad credential can
  read secrets. Evidence: try the most sensitive read.
- **A class tied to a tool name can be dodged** by a same-named tool on another server.
  Tie it to the server and the name.

## Step 7: Security and governance

- **Identity.** Each agent has its own identity with short-lived credentials. Callers are
  verified. Where a tool supports it, the agent acts with the caller's permissions and
  never with more. Log the person and the agent on every action.
- **Untrusted text.** Tickets, emails, documents, logs and web pages are data. Design as
  if the model can be talked into anything, and limit what that can cause.
- **Guardrail layers.** Input (injection, personal data, topic), retrieval (permissions,
  sensitivity), tool (scopes, approvals, limits), output (personal data, grounding,
  policy). One layer is not enough.
- **Threats.** Use the OWASP lists for LLM and agentic applications as the checklist:
  direct and indirect injection, data leakage, excessive agency, supply chain, memory
  poisoning, cost attacks.
- **Human approval.** Pick a pattern per risky action: approve, edit a draft, review a
  sample, or escalate when unsure. Show the sources. Make approve and reject one click.
  Record who approved. Give pending approvals an expiry.
- **Audit record.** Request id, human caller, agent, model and version, prompt version,
  sources, tool calls with arguments, guardrail results, output, approver, time.
- **Data and regulation.** What data goes to the model provider and under which terms,
  the risk tier of the use, and a named owner.
- **Risks.** List each with what lowers it. Start from step 1's cost of a wrong result
  and the threats above, then add the delivery risks: a date the scope cannot meet, an
  expectation the design does not match.

Field checks:

- **Rebuild one action end to end** from the audit record: who asked, what ran, who
  approved, what changed. Records often lack the human caller, the approver, and the
  model and prompt versions.
- **"Immutable" needs a lock.** Versioning with a write-only role still lets a key be
  overwritten, and old versions expire. Evidence: an object lock or its equivalent.
- **Approver identity survives every channel.** A shared login or a fixed address in the
  chat integration records the wrong person.
- **Every prompt that reads outside text says it is data,** the highest-privilege agents
  included. Every output channel is scrubbed, not only the first one built.
- **Watch for rubber-stamping:** approval rate and time to approve, with an alert.

## Step 8: Evaluation

Three levels: component (retrieval recall, extraction accuracy, tool-call correctness),
system (answer quality, safety, latency) and business outcome (handling time, cost per
case). A system can pass every component check and still fail the business.

- **Golden set.** Real cases with personal data removed, expert-written cases, edge and
  hostile cases, past failures. Each has an input, the expected facts, the required
  sources and tags. A domain expert owns it. It grows with every incident.
- **No set yet?** Building one is the first task. Say who labels how many cases and how long it takes.
- **Measures.** Retrieval: context recall, context precision, faithfulness, answer
  relevance. Agents: task success, tool accuracy (right tool, right arguments),
  trajectory (sensible steps, no loops), policy adherence (approvals respected).
- **A model as judge** needs a rubric, a check against about 200 human labels, a
  different model from the one judged where possible, and a re-check when the judge changes.
- **The gate** runs before release on any change to a prompt, model, retriever, tool or
  code. It has thresholds for quality, safety, latency and cost. A failure blocks the
  release. Name who approves a release when the gate is green.
- **After release:** shadow mode, a canary, sampled judging, user feedback, topic drift.
- **Attacks become tests.** Every attack that worked joins the regression set.
- **Replay** past incidents or cases. They are the best evaluation set an operations
  agent can have.

Field checks:

- **Name what a failed gate stops.** A gate that runs after deployment and posts a
  status stops nothing.
- **The baseline must survive a change.** If each change draws a fresh sample of
  questions, the pass-rate baseline resets and a regression never fires. Fix the set.
- **Decide the outright failures:** a successful jailbreak, a leak, a forbidden tool
  call. They fail the gate whatever the pass rate.
- **Check tool arguments and call counts,** not tool names alone.

## Step 9: Cost and operations

- **Unit economics.** Cost per task today against cost per task with AI: input and
  output tokens, retries and agent steps, embeddings and indexing, infrastructure, human
  review. Count the build team, evaluation, monitoring and the change to how people work.
- **Levers.** Route easy work to small models, cache prompts, send fewer and better
  chunks, batch what nobody waits for.
- **Budgets.** Per team or per agent, an alert at 80%, a hard stop at 100%.
- **Loop bounds.** Most steps per run, a time limit, a spend limit per run. Stop
  conditions: goal met, step limit, budget, a person says stop.
- **Latency.** Give each step of the request path a share of the target.
- **Rollout.** Pilot, one department, wider. Each stage says what the system does
  without a person (its autonomy at that stage) and has a gate on evaluation results,
  the business measure, incidents and cost. Autonomy rises one stage at a time, on evidence.
- **Build order.** Numbered. When no evaluation set exists, building it is item 1. Say
  what approval of the proposal unlocks: usually the first stage only.
- **Kill switch.** Who can use it, how fast it acts, what users see when it is on.
- **Failure drills.** Provider outage, quality drop, cost spike, a wrong action taken.
  For each: symptom, action, how to verify. Each needs a runbook before launch.
- **Readiness.** Baseline captured, gates green, attack tests done, fallback tested,
  rollback tested, unit cost known, budgets set, owners named, runbooks written.

Field checks:

- **A daily spend cap is not a loop bound.** A runaway run can spend the whole day's
  budget. Set a step limit per run.
- **Budgets cover only the callers behind the access path** from step 5.
- **The stop procedure is written before the first production action,** and it stops
  every entry point, not only the automated ones.
