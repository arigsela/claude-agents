---
name: project-proposal
description: Use when the user wants a proposal, design write-up or "explain the decisions" document for a project that engineers will review, asks for a proposal in the ten-section or notebook format, or brings back a reviewed proposal to revise. Not for implementation plans, PR bodies, incident reports or executive one-pagers.
---

# Project proposal

One markdown file that lets a reviewing engineer check every decision without asking. It has ten fixed sections. Each says what exists today and what changes, and ends with a page brief. From the briefs the skill then builds twelve pages: one HTML file and a PDF.

**Core rule:** every fact comes from a file you read or from the user. A choice that changes what gets built, and that neither settles, is marked `proposed` where it appears and asked in section 10 with the decision it blocks. It is never written as decided, also when the user says to make the call yourself. Names, file paths and other details a builder could settle either way are yours to choose, with no question.

## Files in this skill

| File | Use |
|---|---|
| `assets/proposal-template.md` | The empty proposal. Copy it; do not invent an outline. |
| `references/sections.md` | What each section must hold, and the rules for code, numbers and costs. Read before writing. |
| `references/pages.md` | How to draw the diagrams and the cover and build the pages. Read before step 7. |
| `references/page-brief.md` | The page brief format, its limits, one example. Read before writing the first brief. |
| `scripts/check_proposal.py` | The validator. |
| `scripts/render_pages.py` | Builds the pages and the PDF from the briefs. |
| `assets/diagram-example.drawio` | A finished diagram for a made-up project, to copy cell styles from. |

These paths start at this skill's directory, the base directory shown when the skill loads. `<base>` in the commands below is that directory.

## Steps

1. **Find the project.** Take from the request, or ask for, the project's working folder and the repos it touches. Read what exists: code, infrastructure code, CI configuration, notes, and the tickets the user points to. Record the stack (cloud, infrastructure-code tool, CI system, languages), each item from a file that shows it.

   Look for an AI design brief: `proposal/*-ai-brief.md` in the project folder, written with the AI system design lens of architect:architect. When one exists, read it whole and list it in `sources`. It is the notes that hold the AI decisions.

2. **Settle the why and the decisions.** **REQUIRED SUB-SKILL:** use superpowers:brainstorming, for its conversation only: intent, goals, approaches, the key choices, and its playbacks. The proposal replaces brainstorming's design doc, and the user's request for a proposal outranks brainstorming's default steps:
   - write no separate design doc, and nothing under `docs/superpowers/specs/`;
   - commit nothing to any repo;
   - do not go on to superpowers:writing-plans.

   If the user says the decisions are already in their notes, read the notes first. Brainstorming then asks only what they leave open.

   An AI design brief counts as such notes, whether or not the user names it:
   - a row it marks `decided` is settled, with the brief as its source;
   - a row it marks `proposed` or `assumption`, or leaves with no status word, follows the core rule. Write all three as `proposed`;
   - its open questions go to section 10, with their section numbers changed to the proposal's;
   - it settles the AI design only. The cloud services, network, infrastructure code, CI and recovery targets still come from the files or the brainstorm.

   If the project calls a model (a prompt, retrieval, tools or an agent) and no brief exists: tell the user that the AI system design lens of architect:architect produces one, and ask whether to run it first. If the user cannot be asked, go on without it and say in section 10 that no AI design brief exists.

   If the user cannot be asked at all (they said so, or the run has nobody to answer): there is no conversation to hold, so do not invoke brainstorming. Answer the questions it would ask only from what the notes or the request record, name where each answer came from, and present none of them as new. What they leave open follows the core rule. Step 6 still uses brainstorming's builder check.

3. **Weigh the trade-offs.** For each decision in section 03, record what was picked, what it was picked over, and why. For an architectural choice you may use architect:architect for the lens. It is optional.

4. **Write the proposal.** Copy `assets/proposal-template.md` to `<project folder>/proposal/<slug>-proposal.md`. The project folder is the one the user names. With none named, use the current directory and say so. Fill the front matter (below), then write the ten sections in order, following `references/sections.md`. When the project calls a model, its part "When the project calls a model" says what each section also holds. End each with its page brief, following `references/page-brief.md`.

5. **Check it.** Run this until it exits 0:

   ```bash
   python3 -I <base>/scripts/check_proposal.py "<proposal.md>"
   ```

   Fix the proposal, never the check. If `~/.claude/skills/implement-task/scripts/ai_tells.py` exists, also run `python3 -I` on it with the proposal's path, and fix the words and phrases it flags. Ignore its `over two lines` findings: that limit is for pull request bodies, and a proposal's paragraphs are not split to meet it. It need not exit 0. If the file does not exist, skip this without comment.

6. **Review and approval.** Once the validator passes, run brainstorming's builder check on the proposal (a fresh subagent with `builder-check-prompt.md` from the brainstorming skill's folder; without a subagent tool, read it as that builder yourself). Sort its questions as brainstorming says: answered already (put the answer in the proposal), minor (settle it and mark it as your call), the user's (bring them in one message; if the user cannot be asked, they become section 10 questions). Update the proposal and rerun the validator. Give the user the path and the list of calls you made. When the user approves the proposal, set `status: approved` and rerun the validator. Until the user approves, it stays `draft`.

7. **Build the pages.** Follow `references/pages.md`: draw a draw.io diagram for each brief that has a `diagram` block, compare each with its brief and accept it, add a cover illustration if one suits, then run:

   ```bash
   python3 -I <base>/scripts/render_pages.py "<proposal.md>"
   ```

   Give the user the full paths of the proposal, `proposal/pages/index.html` and the PDF, and name any page the build drew smaller to fit. Build pages for a draft only when the user asks to see them: its cover and footers then carry the word draft, and you say so on hand-over.

## Revising a reviewed proposal

When the user brings back a proposal with reviewers' answers:

1. Read the proposal and the answers. Run the validator with `--json` and keep its output: it holds one hash for each page.
2. Edit only the sections the answers affect, their briefs included. A section an answer only cites is not affected. A reviewer's answer is a source like a note: name it beside the fact it changed, and add it to `sources`. Do not rerun brainstorming or its builder check unless a decision in section 03 changes.
3. In the front matter: raise `version` by one, add one line to `changes` (version, date, what changed, which sections), such as `"Version 2, 2026-12-21: the worker moves to two zones, from the review of 2026-12-18. Sections 03 and 08."`, and set `status: draft`. Leave `title`, `date` and `problem` as they are unless the answers change them: the `changes` line carries the revision's date.
4. Run step 5 again, the wording check included. Run the validator with `--json` again and tell the user which pages changed their hash.
5. Ask the user to approve this version, then do step 7 again: the build redraws every page, and it refuses a diagram whose `diagram` block changed until you redraw and accept it. If the user cannot be asked, the status stays `draft`.

A page shows only what its brief holds. When a fact shown on a page changes, change it in the text and in the brief.

## Front matter

| Key | Holds |
|---|---|
| `title`, `slug`, `date` | The project's name, its file-name form, the date written. |
| `status` | `draft`, then `approved` when the user approves. |
| `author` | The user's name as they give it, or `""`. |
| `problem` | One line. It goes on the cover, so write it as a reader will see it. |
| `stack` | What step 1 found, as a short list. |
| `sources` | Every file and link you read. When decisions came from notes or from the request, say so here. |
| `version`, `changes` | `1` and `[]` at first. One `changes` line per later version. |

## Bounds

- Local files only. Do not publish, share or send the proposal anywhere. Reading public pages (price lists, product documentation) is fine; put no project detail in a request.
- Commands in the proposal (deploy, test, cleanup) are written, never run.
- Stop at the approved proposal and its pages. An implementation plan is a separate request.

## Common mistakes

| Mistake | Do this |
|---|---|
| Your own outline (Summary, Design, Cost) | The template's ten headings, all ten, in order. |
| Dropping a section that has little to say | Keep it, starting `Not applicable:` with the reason. |
| Settling an open choice as "my call" | Mark it `proposed` in place, and ask it in section 10: the question, the decision it blocks, your recommendation. |
| A sentence added only to list the brief's labels | Write the flow step in the words its arrow carries. |
| A target or price nobody gave | Put the word estimate beside it; for a price, give the usage assumed and the date and source. |
| Rewording a label until the check passes | Add the missing fact to the text with its source, or take it out of the brief. |
| A Terraform or other infrastructure-code excerpt | Say in words what it defines and allows, and name the file. Commands and example requests may be shown. |
| A diagram accepted without looking at it | Export a PNG and compare every arrow with the brief before `--stamp`. The script checks words, not arrows. |
| Naming a tool by habit | Name the tool the repo's files show, with the file. |
| An AI project's evaluation set, approvals, rollout stages or failure drills squeezed into a loose paragraph | Give each the table that `references/sections.md` lists under "When the project calls a model". |
| Asking again what the AI design brief already settles | Take its `decided` rows as settled. Ask only its open questions and what it leaves out. |
