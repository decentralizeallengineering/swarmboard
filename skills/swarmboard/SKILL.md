---
name: swarmboard
description: Write a plan for swarmboard and run many agents on it. Use when a job splits into five or more parts that a command can check, or when steps depend on each other's results.
---

# Swarmboard

1. Write `plan.json`. Each task has an `id`, a `goal` a stranger could follow, and a `check`: a command that fails now and exits 0 when the task is done.
2. `swarmboard plan plan.json`. A bad plan is refused whole.
3. `swarmboard run --agent "CHEAP AGENT" --agent "STRONG AGENT" --agents 8`. Set `--max-runs` to what you are willing to spend.
4. `swarmboard status`. For a stuck task read the reason, repair the goal or the check, `plan` again, then `reopen`.
5. The result is on the branch `swarm/board`. Review it and merge it yourself.

```json
{"protect": ["tests/*"],
 "final": "make test",
 "tasks": [
  {"id": "list", "goal": "Print a JSON list of the modules in src/ that have no docstring. Print only the list."},
  {"id": "write", "each": "list", "goal": "Write the module docstring of {item}.", "check": "python tools/has_docstring.py {item}"},
  {"id": "sum", "needs": ["write"], "goal": "Print a two-line summary for the change log."}]}
```

- Independent tasks: leave `needs` out. They run side by side.
- `each` makes one task per item of a list that another task printed. `{result:ID}` puts what another task delivered into the goal.
- Two tasks that edit the same file: make one wait with `needs`, or join them.
- Name in `protect` the tests that judge the work.
- Pin the command, the file and the limit in the goal. An agent that sees only its task cannot ask.
