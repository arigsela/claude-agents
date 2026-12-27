---
title:
slug:
date:
status: draft
author: ""
sources: []
---

# AI design brief: <use case>

Status words: `decided` (name who or which file), `proposed` (a recommendation, also in
Open questions), `assumption` (a value assumed to carry on, also in Open questions).
A row or line with no status word is `proposed`.

This brief settles the AI design only. Cloud services, network, infrastructure code, CI
and recovery targets are settled in the proposal.

## 1 · Scope

- **Problem:**
- **Users:**
- **Today:** the steps, the volume, the time per task and the cost per task, each with its source
- **In scope:**
- **Out of scope:**
- **Success measure and its baseline:**
- **Human role:** which decisions stay with a person
- **Constraints:** deadline, budget, regulation, where data must stay

| Task | Volume | What a wrong result costs |
|---|---|---|

## 2 · Feasibility

Scores are 1 (low) to 5 (high). Verdict: go, go with human review, or not yet.

| Task | Value | Data | Risk | Technology | Verdict | Why |
|---|---|---|---|---|---|---|

## 3 · Pattern

Rungs, lowest first: rules, classic ML, one prompt, retrieval, tools, workflow, agent,
several agents.

| Task | Rung picked | Because | Why not the rung below | Status |
|---|---|---|---|---|

## 4 · Request path

One request as numbered steps. Mark a step with `[boundary]` where it crosses a trust
boundary, `[leaves network: <what data>]`, `[human approval]` and `[logged]`.

1.

| Task | Sync, async or batch | Latency it needs |
|---|---|---|

## 5 · Model strategy

Required rows: hosting, model tier per task, version pinning, fallback or degrade path,
prompt storage and versioning.

| Choice | Picked | Over | Because | Status |
|---|---|---|---|---|

## 6 · Knowledge and tools

| Kind of fact | Source of truth | Reaches the model by | How fresh |
|---|---|---|---|

| Tool | Class (read, propose, act) | Credential it uses | Approval | Safe to repeat |
|---|---|---|---|---|

- **Memory and caches:** what is kept, who can write it, how long, what the key includes

## 7 · Security and governance

- **Agent identity:**
- **Caller identity:** who may call it and how that is checked
- **Acts with whose permissions:**

| Guardrail layer | Rule | Enforced in |
|---|---|---|
| Input | | |
| Retrieval | | |
| Tool | | |
| Output | | |

| Action needing a person | Pattern (approve, edit, sample, escalate) | Who approves | Expires after |
|---|---|---|---|

- **Audit record holds:** request id, human caller, agent, model and version, prompt
  version, sources, tool calls with arguments, guardrail results, output, approver, time.
  Strike out what it will not hold and say why.
- **Audit store and retention:**
- **Data sent to the model provider, and under which terms:**
- **Named owner:**

| Risk | What lowers it |
|---|---|

## 8 · Evaluation

- **Golden set:** size, where the cases come from, who owns it. If none exists: who
  labels how many cases, in how many hours
- **Judge:** a person, code, or a model. For a model: which one, and how it is checked
  against human labels
- **Gate:** when it runs, what a failure blocks, which failures fail it outright, who
  approves a release
- **After release:** shadow mode, sampling, feedback, attack cases added as tests

| Measure | Threshold | Level (component, system, business) |
|---|---|---|

## 9 · Cost and operations

| Cost item | Today | With AI | Source or estimate |
|---|---|---|---|
| **Cost per task** | | | |

- **Budget, alert and hard stop:**
- **Loop bounds:** most steps per run, time limit, spend limit per run
- **Kill switch:** who can use it, how fast it acts, what users see

| Rollout stage | Who gets it | What the system does without a person | Gate to the next stage |
|---|---|---|---|

- **Build order:** numbered. The evaluation set comes first when none exists
- **What approval of the proposal unlocks:**

| Failure drill | Symptom | Action | How to verify |
|---|---|---|---|
| Provider outage | | | |
| Quality drop | | | |
| Cost spike | | | |
| Wrong action taken | | | |

## Open questions

Every `proposed` and `assumption` row above appears here.

| # | Question | Decision it blocks | Recommendation | Who answers |
|---|---|---|---|---|

## Where this lands in the proposal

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
| Open questions | 10 Risks, open questions & rollback |
