"""swarmboard: one board for swarms and workflows of coding agents.

  swarmboard plan plan.json                       put tasks on the board; again later adds only what is new
  swarmboard run --agent "claude -p" [--agent "claude -p --model opus"] [--agents 8]
  swarmboard status                               what is done, stuck and why, and what each result cost in runs
  swarmboard note "FACT"                          tell every later agent something
  swarmboard result TASK                          print what a task delivered
  swarmboard reopen TASK [TASK...]                try a stuck task again

Exit 0 when every task is done and the final check passes, 1 when not, 2 when a request cannot be read."""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from .board import Board, BoardError
from .swarm import Swarm


def report(board):
    counts, f = board.counts(), board.figures()
    print(", ".join(f"{n} {'waiting on parts' if s == 'gather' else s}" for s, n in sorted(counts.items())) or "the board is empty")
    if f["runs"]:
        print(f"{f['runs']} runs for {f['done']} done: {f['runs'] / max(f['done'], 1):.1f} runs each, {f['first_try']} at the first try. " + ", ".join(f"{n} {o}" for o, n in sorted(f["outcomes"].items())))
        print(f"{f['work_seconds'] / max(f['wall_seconds'], .001):.1f} agents busy on average over {f['wall_seconds'] / 60:.1f} minutes")
    for task in f["stuck"]:
        print(f"STUCK {task['id']}: {' '.join((task['why'] or '').split())[-300:]}")


def main(argv=None):
    ask = argparse.ArgumentParser(prog="swarmboard", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("--board", default=os.environ.get("SWARMBOARD_DB", ".swarmboard/board.db"))
    do = ask.add_subparsers(dest="do", required=True)
    do.add_parser("plan").add_argument("file")
    do.add_parser("status")
    do.add_parser("note").add_argument("fact")
    do.add_parser("result").add_argument("task")
    do.add_parser("reopen").add_argument("task", nargs="+")
    run = do.add_parser("run")
    run.add_argument("--agent", action="append", required=True, help="command that reads a prompt on stdin; repeat it from cheap to strong")
    run.add_argument("--agents", type=int, default=4, help="how many work at once")
    run.add_argument("--minutes", type=float, default=480, help="planned end")
    run.add_argument("--max-runs", type=int, help="spending limit, in agent runs")
    run.add_argument("--timeout", type=float, default=1800, help="seconds one run may take")
    run.add_argument("--check-timeout", type=float, default=600)
    run.add_argument("--tries", type=int, default=3, help="different failures before the next stronger agent")
    run.add_argument("--pause", type=float, default=30, help="first wait of the whole swarm in an outage, seconds")
    run.add_argument("--repo", default=".")
    a = ask.parse_args(argv)
    try:
        board = Board(a.board)
        if a.do == "plan":
            board.load(json.loads(Path(a.file).read_text("utf-8")))
            report(board)
        elif a.do == "status":
            report(board)
        elif a.do == "note":
            board.note(a.fact)
        elif a.do == "result":
            with board.open() as db:
                row = db.execute("select result from tasks where id=?", (a.task,)).fetchone()
            if not row:
                raise BoardError(f"no task {a.task!r}")
            print(row["result"] or "")
        elif a.do == "reopen":
            print(f"{board.reopen(a.task)} reopened")
        else:
            swarm = Swarm(board, a.repo, a.agent, a.agents, a.minutes, a.max_runs, a.timeout, a.check_timeout, a.tries, pause=a.pause, say=lambda s: print(s, flush=True))
            whole = swarm.run()
            report(board)
            print(f"the work is on branch {swarm.branch}; your own checkout was not touched")
            return 0 if whole else 1
        return 0
    except (BoardError, ValueError, KeyError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
