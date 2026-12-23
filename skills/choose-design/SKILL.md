---
name: choose-design
description: Choose how to organise agents for a goal - alone, a few workers, a swarm, a pipeline, a loop with a fresh lead - and when to change it. Use before starting work that needs more than one agent or more than a few hours.
---

# Choose a design

The lead's own seat is part of the choice. Pick what fits the goal, even when that makes your role smaller, and write down why.

## 1. Answer eight questions

How long will it run? Is a person around? Does it split into independent parts? Can a command check the result? Can every step be undone? Does it touch real machines? Does it read text from strangers? What may it cost?

## 2. Rules that end the discussion

- Longer than a day, or nobody around: all state lives in files or on a board, and each cycle starts a fresh lead. A long session forgets.
- No command can check it: write that check first. Until then, no swarm and no cheap-to-strong ladder.
- A step that cannot be undone: a person decides, at that step only.
- It touches real machines: requests go through a gate written in code. A prompt is not a gate.
- One focused goal: no swarm.
- At most two layers of agents under the lead. The lowest layer (timers, limits, locks) is code.
- Every process has a planned end, a limit on runs, and stops by itself.

## 3. Pick

| Design | Pick it when | What it costs you |
|---|---|---|
| alone | small scope, a few hours | endurance |
| lead with workers | two to four independent parts | summaries lose detail |
| fan-out | five or more parts that do not touch each other | needs clean splits |
| plan, do, check | milestones a command can check | planning again when one fails |
| board with fresh leads | days or weeks, many kinds of work | harder to trace; needs claims |
| swarm on a board | a large pile of similar, checkable tasks | steering |
| pipeline | the same steps every time | flexibility |
| jury | a decision that cannot be undone | money and time |

Then add: cheap agent first and a stronger one on failure, if results can be checked. A verifier that never saw the work being made, if they cannot.

## 4. Change it when

- the same failure appears twice: more of the same will not help
- a cycle ends with nothing landed, or checking takes more commits than building: remove a layer
- workers wait for the lead a third of the time: give up the seat, use a board
- over half of one kind of task needs the stronger agent: start that kind there
- landing is slower than building: test less per task and everything once at the end; more agents make this worse

Do not change on a feeling. Give a design three cycles unless a rule in step 2 is broken.

These are judgements from running agents for months, not benchmark results.
