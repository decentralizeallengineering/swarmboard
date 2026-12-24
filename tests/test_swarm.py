"""What a person relies on when they leave a swarm alone for a night. Agents are stand-ins, git and SQLite are real."""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from swarmboard.board import Board, BoardError
from swarmboard.swarm import Swarm, signature

AGENT = f'"{sys.executable}" "{Path(__file__).with_name("agent.py")}"'


@pytest.fixture
def lab(tmp_path):
    class Lab:
        repo, board, said = tmp_path / "repo", None, []

        def git(self, *args):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout

        def swarm(self, ladder=(AGENT,), **more):
            return Swarm(self.board, self.repo, list(ladder), **{"pause": 0.2, "say": self.said.append, "minutes": 1, **more})

        def run(self, *tasks, ladder=(AGENT,), plan=None, **more):
            self.board.load({"tasks": list(tasks), **(plan or {})})
            return self.swarm(ladder, **more).run()

        def shipped(self, name):
            return self.git("show", f"swarm/board:{name}").strip()

        def prompts(self):
            return (tmp_path / ".swarmboard/prompts.log").read_text().split("\n=====\n")
    lab = Lab()
    lab.said = []
    lab.repo.mkdir()
    lab.git("init", "-q", "-b", "main")
    (lab.repo / "read.me").write_text("start\n")
    lab.git("add", "."), lab.git("commit", "-q", "-m", "start")
    lab.board = Board(tmp_path / ".swarmboard/board.db")
    return lab


def process(lab, *ladder, patch="", **env):
    """A swarm of its own, so that it can be killed."""
    code = f"import os, signal, sys; from swarmboard.board import Board; from swarmboard.swarm import Swarm\n{patch}\nSwarm(Board(sys.argv[1]), sys.argv[2], sys.argv[3:]).run()"
    return subprocess.Popen([sys.executable, "-c", code, str(lab.board.path), str(lab.repo), *ladder], env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[1] / "src"), **env})


def write(name, text="x", **more):
    return {"id": name.replace("/", "-"), "goal": f"write {name} {text}", "check": f"grep -q {text} {name}", **more}


def test_many_agents_land_everything_and_leave_your_checkout_alone(lab):
    assert lab.run(*[write(f"f{n}.txt") for n in range(20)], agents=8)
    assert all(lab.shipped(f"f{n}.txt") == "x" for n in range(20))
    assert lab.git("status", "--short") == "" and not (lab.repo / "f1.txt").exists()
    assert lab.board.figures()["runs"] == 20


def test_two_workers_never_claim_one_task_and_a_silent_one_loses_it(lab):
    lab.board.load({"tasks": [write("a")]})
    assert lab.board.claim("one", lease=0.3)["id"] == "a" and lab.board.claim("two", lease=9) is None
    time.sleep(0.4)
    assert lab.board.claim("two", lease=9)["id"] == "a"
    assert not lab.board.beat("a", "one", 9) and lab.board.finish("a", "one", 0, time.time(), "done") == "lost"


def test_a_restart_frees_the_claims_of_a_killed_swarm_at_once(lab):
    gone = subprocess.Popen(["true"])
    gone.wait()
    lab.board.load({"tasks": [write("a")]})
    lab.board.claim(f"{os.uname().nodename}-{gone.pid}-0", lease=3600)
    assert lab.run(write("a"), minutes=0.1)


@pytest.mark.parametrize("ladder, runs", [((AGENT,), 1), ((AGENT + " weak", AGENT + " strong"), 3)])
def test_a_kill_between_merging_and_recording_keeps_the_work(lab, ladder, runs):
    task = write("a", goal="hard: write a x")
    lab.board.load({"tasks": [task]})
    patch = """record = Board.finish
def finish(self, task, worker, step, began, outcome, *rest):
    if outcome == "done":
        os.kill(os.getpid(), signal.SIGKILL)
    return record(self, task, worker, step, began, outcome, *rest)
Board.finish = finish"""
    assert process(lab, *ladder, patch=patch).wait(60) == -signal.SIGKILL
    assert lab.shipped("a") == "x" and lab.board.counts() == {"running": 1}
    assert lab.run(task, ladder=ladder, minutes=0.2), lab.said
    assert len(lab.prompts()) - 1 == runs  # the agent was not asked again


@pytest.mark.parametrize("left", [".git/worktrees/trunk/index.lock", ".git/worktrees/trunk/ORIG_HEAD.lock", ".git/refs/heads/swarm/board.lock", "../.swarmboard/trunk/b"])
def test_what_a_killed_merge_leaves_behind_does_not_block_the_next_run(lab, left):
    assert lab.run(write("a"))
    (lab.repo / left).write_text("")
    assert lab.run(write("a"), write("b"), minutes=0.2), lab.said
    assert lab.shipped("b") == "x"


def test_a_kill_while_the_merged_code_is_checked_leaves_nothing_unproven_on_the_branch(lab):
    two = {"id": "two", "goal": "write two x sleep 1", "check": 'test -f two && { ! test -f b || { mkdir "$SWARMBOARD_DB.killed" && kill -9 $PPID; false; }; }'}
    lab.board.load({"tasks": [two, write("b")]})
    assert process(lab, AGENT).wait(60) == -signal.SIGKILL
    assert lab.shipped("b") == "x" and "two" not in lab.git("ls-tree", "--name-only", "swarm/board").split()


def test_the_next_start_waits_for_a_git_that_outlived_its_swarm(lab, tmp_path):
    (tmp_path / "bin").mkdir()
    slow = tmp_path / "bin/git"
    slow.write_text(f'#!/bin/sh\ncase "$*" in *" merge -q "*) kill -9 $PPID; sleep 1; "{shutil.which("git")}" "$@"; touch "{tmp_path}/merged"; exit;; esac\nexec "{shutil.which("git")}" "$@"\n')
    slow.chmod(0o755)
    lab.board.load({"tasks": [write("a")]})
    assert process(lab, AGENT, PATH=f"{slow.parent}:{os.environ['PATH']}").wait(60) == -signal.SIGKILL
    lab.swarm().prepare()
    assert (tmp_path / "merged").exists()
    assert lab.run(write("a")) and lab.shipped("a") == "x"


def test_a_working_copy_whose_entry_git_removed_cannot_undo_what_others_landed(lab):
    """git tidies its list of worktrees in the background. A moment late, it removes the entry of a new working copy that got the name of an old one."""
    late = f'P=$(cat); case "$P" in *"write a "*) mkdir ../../late && rm -r "$(git rev-parse --absolute-git-dir)";; esac; echo "$P" | {AGENT}'
    lab.run(write("a", goal="write a x sleep 2.5"), write("b", goal="write b x sleep 1"), *[write(n, goal=f"write {n} x sleep 3", needs=["b"]) for n in "cd"], ladder=[late])
    assert lab.board.counts() == {"done": 4}, lab.said
    assert set("abcd") <= set(lab.git("ls-tree", "--name-only", "swarm/board").split())


def test_somebody_who_looks_at_the_branch_does_not_stop_the_next_landing(lab):
    assert lab.run(write("a"))
    lab.git("checkout", "-q", "--ignore-other-worktrees", "swarm/board")
    assert lab.run(write("b")), lab.said
    assert lab.shipped("b") == "x"


def copies(lab):
    return sorted(p.name for p in lab.board.path.parent.glob("run-*")), lab.git("worktree", "list").count("/run-")


def killed_at_work(lab, goal):
    """A swarm killed while its agent works. The agent lives on."""
    lab.board.load({"tasks": [write("a", goal=goal)]})
    one = process(lab, AGENT)
    log, end = lab.board.path.parent / "prompts.log", time.time() + 30
    log.unlink(missing_ok=True)
    while not log.exists() and time.time() < end:
        time.sleep(0.05)
    one.kill()
    one.wait()


def test_the_next_start_removes_the_working_copies_of_killed_runs(lab):
    for _ in range(3):
        killed_at_work(lab, "write a x sleep 1")
        time.sleep(1.5)
    assert copies(lab)[1]
    assert lab.run(write("a")), lab.said
    assert copies(lab) == ([], 0)


def test_a_working_copy_stays_while_its_agent_or_its_swarm_lives_and_so_does_a_folder_of_yours(lab):
    yours = lab.board.path.parent / "run-notes/work"
    yours.mkdir(parents=True)
    killed_at_work(lab, "write a x sleep 4")
    lab.swarm().sweep()
    assert copies(lab)[1] == 1  # the agent outlived its swarm
    time.sleep(4.5)
    with lab.swarm().worktree() as work:
        lab.swarm().sweep()
        assert copies(lab)[1] == 1 and (work / "read.me").exists()
    assert copies(lab) == (["run-notes"], 0) and yours.exists()


def test_finished_work_survives_a_stop(lab):
    tasks = [write(f"f{n}") for n in range(6)]
    assert not lab.run(*tasks, max_runs=3)
    assert lab.board.counts() == {"done": 3, "open": 3}
    assert lab.run(*tasks) and lab.board.figures()["runs"] == 6


def test_same_failure_twice_calls_the_stronger_agent(lab):
    assert lab.run({**write("a"), "goal": "hard: write a x"}, ladder=(AGENT + " weak", AGENT + " strong"))
    assert lab.board.figures()["outcomes"] == {"failed": 2, "done": 1}
    assert "Do something different" in lab.prompts()[1]


def test_nobody_stronger_left_means_stuck_with_the_reason(lab):
    assert not lab.run({"id": "a", "goal": "nothing", "check": "echo no such luck; exit 1"}, write("b", needs=["a"]), write("c"))
    assert lab.board.counts() == {"stuck": 1, "open": 1, "done": 1}
    assert "no such luck" in lab.board.figures()["stuck"][0]["why"] and lab.board.figures()["runs"] == 3


def test_an_outage_costs_no_try_and_pauses_everyone_once(lab):
    (lab.board.path.parent / "outage").touch()
    assert lab.run(write("a"), write("b"), tries=1)
    assert lab.board.figures()["outcomes"] == {"fault": 1, "done": 2} and sum("everyone waits" in s for s in lab.said) == 1


def test_a_check_that_passes_before_the_work_is_refused(lab):
    assert not lab.run({"id": "a", "goal": "write a x", "check": "true"})
    assert "proves nothing" in lab.board.figures()["stuck"][0]["why"]


def test_an_agent_that_edits_a_protected_test_is_refused(lab):
    assert not lab.run(write("tests/a.py"), plan={"protect": ["tests/*"]})
    assert "changed protected files: tests/a.py" in lab.board.figures()["stuck"][0]["why"]


def test_work_that_passes_alone_but_breaks_beside_other_work_does_not_land(lab):
    one = {"id": "one", "goal": "write a x sleep 0.1", "check": "test -f a && ! test -f b"}
    two = {"id": "two", "goal": "write b x sleep 1.5", "check": "test -f b && ! test -f a"}
    assert not lab.run(one, two, agents=2, minutes=0.1)
    assert lab.shipped("a") == "x" and "b" not in lab.git("ls-tree", "--name-only", "swarm/board").split()
    assert lab.board.figures()["outcomes"]["conflict"] == 1


def test_a_workflow_fans_out_gathers_and_passes_results_on(lab):
    assert lab.run({"id": "list", "goal": 'say ["red", "blue"]'}, {"id": "paint", "each": "list", "goal": "say dark {item}"}, {"id": "sum", "goal": "say all: {result:paint}"})
    with lab.board.open() as db:
        got = {r["id"]: r["result"] for r in db.execute("select id, result from tasks")}
    assert json.loads(got["paint"]) == ["dark red", "dark blue"] and got["sum"] == 'all: ["dark red", "dark blue"]'


def test_a_fact_reaches_later_agents(lab):
    lab.board.note("port 5433 must be free")
    lab.run(write("a"))
    assert "port 5433 must be free" in lab.prompts()[0]


def test_final_check_decides(lab):
    assert not lab.run(write("a"), plan={"final": "test -f missing"}) and any("final check FAILS" in s for s in lab.said)


@pytest.mark.parametrize("tasks, words", [([{"id": "a", "goal": "x", "needs": ["b"]}], "not on the board"), ([{"id": "a", "goal": "x", "needs": ["b"]}, {"id": "b", "goal": "x", "needs": ["a"]}], "wait for each other"),
                                          ([{"id": "a", "goal": "x", "chekc": "y"}], "does not know")])
def test_a_bad_plan_is_refused_whole(lab, tasks, words):
    with pytest.raises(BoardError, match=words):
        lab.board.load({"tasks": tasks})
    assert lab.board.counts() == {}


def test_signature_ignores_times_numbers_and_paths():
    assert signature("at 10:42 /tmp/a1/x.py line 7: boom") == signature("at 11:03 /tmp/b2/x.py line 9: boom") != signature("other")
