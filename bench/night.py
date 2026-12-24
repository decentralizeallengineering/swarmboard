"""python3 bench/night.py [TASKS] [AGENTS]: a bad night in a minute, with stand-in agents and no model.

Each stand-in works 1 to 3 seconds. One in eight tasks beats the weak agent. The model service fails for a moment twice. Halfway the whole
swarm is killed with SIGKILL and started again. Then every task's file is looked for on the swarm's branch, and every run is counted."""
import json
import os
import random
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
tasks, agents = int(sys.argv[1]) if len(sys.argv) > 1 else 200, int(sys.argv[2]) if len(sys.argv) > 2 else 40
room = Path(tempfile.mkdtemp())
repo, home = room / "repo", room / ".swarmboard"
repo.mkdir()
git = lambda *a: subprocess.run(["git", "-c", "user.name=b", "-c", "user.email=b@example.com", *a], cwd=repo, check=True, capture_output=True, text=True).stdout
git("init", "-q", "-b", "main"), git("commit", "-q", "--allow-empty", "-m", "start")
random.seed(1)
plan = {"tasks": [{"id": f"t{n}", "goal": ("hard: " if n % 8 == 0 else "") + f"sleep {random.uniform(1, 3):.1f} write out/{n}.txt done{n}", "check": f"grep -q done{n} out/{n}.txt"} for n in range(tasks)]}
(room / "plan.json").write_text(json.dumps(plan))
env = {**os.environ, "PYTHONPATH": str(HERE / "src"), "SWARMBOARD_DB": str(home / "board.db")}
board = lambda *a, **k: subprocess.Popen([sys.executable, "-m", "swarmboard", *a], cwd=repo, env=env, text=True, **k)
board("plan", str(room / "plan.json"), stdout=subprocess.DEVNULL).wait()
agent = f'"{sys.executable}" "{HERE / "tests/agent.py"}"'
run = ["run", "--agent", agent + " weak", "--agent", agent + " strong", "--agents", str(agents), "--pause", "2"]
began = time.time()
landed = lambda: len(git("ls-tree", "-r", "--name-only", "swarm/board").split()) if (home / "trunk").exists() else 0
first = board(*run, stdout=subprocess.DEVNULL, start_new_session=True)
while landed() < tasks // 4:
    time.sleep(0.2)
(home / "outage").touch()
while landed() < tasks // 2:
    time.sleep(0.2)
os.killpg(first.pid, signal.SIGKILL)
first.wait()
kept = landed()
print(f"killed after {time.time() - began:.0f} s with {kept} of {tasks} landed; starting again")
(home / "outage").touch()
code = board(*run, stdout=subprocess.DEVNULL).wait()
there = {path: git("show", f"swarm/board:{path}").strip() for path in git("ls-tree", "-r", "--name-only", "swarm/board").split()}
wrong = [n for n in range(tasks) if there.get(f"out/{n}.txt") != f"done{n}"]
right = tasks - len(wrong)
board("status").wait()
twice = sqlite3.connect(home / "board.db").execute("select count(*) from (select task from runs where outcome='done' group by task having count(*) > 1)").fetchone()[0]
print(f"{right} of {tasks} results are on the branch and right; {twice} finished tasks were done twice; {time.time() - began:.0f} s in all; exit {code}")
for n in wrong:  # who wrote or removed it, and what the board believes
    print(f"MISSING t{n}:", *sqlite3.connect(home / "board.db").execute("select state, result, why from tasks where id=?", (f"t{n}",)).fetchone())
    print(git("log", "--format=%h %cd %s", "--date=iso", "--name-status", "swarm/board", "--", f"out/{n}.txt"))
shutil.rmtree(room)
sys.exit(code or right != tasks or twice)
