![swarmboard](docs/banner.gif)

# swarmboard

One board that many coding agents work from. An agent takes a task, works in its own git worktree, and the task closes only when its check passes on the merged code. Works with any agent that has a command line.

A swarm is many workers on the board. A workflow is a board whose tasks wait for each other. It is the same machinery, one SQLite file and about 500 lines of Python.

## Install

Ubuntu and Debian refuse `pip install` outside a virtual environment. There, first run `sudo apt install git python3-venv && python3 -m venv .venv && . .venv/bin/activate`.

```
pip install git+https://github.com/decentralizeallengineering/swarmboard
```

Linux, Python 3.11 or newer, git. Not tested on macOS; it does not run on Windows. As a Claude Code plugin it brings two skills: writing a plan, and [choosing a design](skills/choose-design/SKILL.md) (when to use a swarm, a pipeline, one agent, and when to change):

```
/plugin marketplace add decentralizeallengineering/swarmboard
/plugin install swarmboard@swarmboard
```

## Example

Try it in any git repository with at least one commit. The agent here is a plain shell command, so this needs no model:

```
echo '{"tasks": [{"id": "hello", "goal": "Write hello.txt.", "check": "grep -q hello hello.txt"}]}' > plan.json
swarmboard plan plan.json
swarmboard run --agent "echo hello > hello.txt"
git show swarm/board:hello.txt
```

The finished work is on the branch `swarm/board`. Your own checkout is not touched, except for the folder `.swarmboard/`; add it to `.gitignore`. With real agents, from cheap to strong:

```
swarmboard run --agent "claude -p --permission-mode acceptEdits --model haiku" --agent "claude -p --permission-mode acceptEdits --model opus" --agents 8
```

## A larger plan

`make test` and `tools/has_docstring.py` stand for commands of your own project.

```json
{"protect": ["tests/*"],
 "final": "make test",
 "tasks": [
  {"id": "list", "goal": "Print a JSON list of the modules in src/ without a docstring. Print only the list."},
  {"id": "write", "each": "list", "goal": "Write the module docstring of {item}.", "check": "python tools/has_docstring.py {item}"},
  {"id": "sum", "needs": ["write"], "goal": "Print a two-line summary for the change log."}]}
```

- `check` is a command that fails now and exits 0 when the task is done. A task without one delivers what the agent prints.
- `needs` waits for other tasks. `each` makes one task per item of a list another task printed. `{result:ID}` puts another task's result into the goal.
- `protect` names files no agent may change. `final` runs once, when everything is done.

## Rules it learned the hard way

Each of these went wrong for us while running agents. Each has a test.

| What went wrong | What the board does |
|---|---|
| agents repeated a failure all night | the same failure twice moves the task to the next stronger agent; at the top it stops and says why |
| landing was slower than building | a landing reruns only that task's check; the full suite runs once at the end |
| work passed alone and broke beside other work | the check runs again on the merged code, and the branch moves only when it passes |
| a check passed without any work | a check that passes before the agent starts is refused |
| an agent edited the test instead of the code | protected files cannot land |
| an outage used up every task's tries | an outage costs no try, and the whole swarm waits once instead of each agent alone |
| git's background clean-up let two working copies share one index, and landed work was deleted again | every working copy has its own name in git, and the swarm's git commands no longer start that clean-up |
| a killed run lost or repeated finished work | every claim has a lease; finished tasks are never run again, also when the kill came between merging and recording; the next start removes the working copies of killed runs |
| the swarm ran on and on | a time limit always, and a limit on runs if you set `--max-runs` |

## A bad night in a minute

In a clone of this repository, `python3 bench/night.py` runs 200 tasks on 40 stand-in agents that take 1 to 3 seconds each. One task in eight is too hard for the weak agent, the model service fails, and halfway the whole swarm is killed with SIGKILL and started again:

```
killed after 17 s with 100 of 200 landed; starting again
200 of 200 results are on the branch and right; 0 finished tasks were done twice; 41 s in all; exit 0
```

Measured on 8 processor cores. The automatic tests run it ten times. This proves the machinery. It says nothing about how good your agents are.

## Limits

- One machine. The board is a local file.
- Agents run with the rights you give them. A worktree is not a sandbox.
- `swarmboard status` says what was true when each task landed. Later work can still undo it; `final` checks the whole.
- The checks decide. A weak check lets weak work through.

## Neighbours

For independent commands that need no checks, retries or git, use GNU parallel. [supra-orchestrator](https://github.com/decentralizeallengineering/supra-orchestrator) keeps track of sessions a person talks to; swarmboard hands tasks to agents nobody talks to. [landbot](https://github.com/decentralizeallengineering/landbot) is a merge queue for branches that already exist. [escalator](https://github.com/decentralizeallengineering/escalator) is for models that can only answer with text: it applies their patch for them. swarmboard needs agents that edit files themselves. [decaying-context-marketplace](https://github.com/decentralizeallengineering/decaying-context-marketplace) keeps facts across boards.
