"""The swarm: many workers on one board. Each run gets its own git worktree, and only a passing check closes a task."""
import fcntl
import fnmatch
import hashlib
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

OUTAGE = re.compile(r"\b(429|50[0234]|529)\b|rate.?limit|overloaded|temporarily unavailable|connection (?:error|refused|reset)|usage limit", re.I)
PROMPT = """{goal}
{check}{facts}{failures}
Rules: work only in the current folder. Do not weaken or edit a test to pass it{protect}. Do not commit; that is done for you when the check passes.
If you learn a fact that other agents on this project need, run: swarmboard note "FACT"
"""


def signature(text):
    """What a failure looks like without its numbers, times and paths, so the same failure is recognised."""
    lines = [re.sub(r"0x[0-9a-f]+|\d+(\.\d+)?|/[\w./-]+", "#", line).strip() for line in text.splitlines() if line.strip()]
    return hashlib.sha1("\n".join(lines[-8:]).encode()).hexdigest()[:12]


class Swarm:
    """ladder: agent commands from cheap to strong. A task climbs when it fails the same way twice."""

    def __init__(self, board, repo, ladder, agents=4, minutes=480, max_runs=None, timeout=1800, check_timeout=600, tries=3, lease=60, pause=30, say=print):
        self.board, self.repo, self.ladder, self.agents, self.tries, self.lease, self.pause, self.say = board, Path(repo).resolve(), ladder, agents, tries, lease, pause, say
        self.end, self.max_runs, self.timeout, self.check_timeout = time.time() + minutes * 60, max_runs, timeout, check_timeout
        self.home = board.path.resolve().parent
        self.branch, self.trunk = "swarm/" + (self.home.name if self.home.name != ".swarmboard" else "board"), self.home / "trunk"
        self.stop, self.count, self.guard = threading.Event(), 0, threading.Lock()
        self.calm_at, self.outages, self.held, self.lock = 0.0, 0, {}, None

    # shell and git
    def git(self, *args, at=None, check=True):
        settings = ("user.name=swarmboard", "user.email=swarmboard@localhost", "core.hooksPath=/dev/null", "maintenance.auto=false")  # its clean-up races with new worktrees
        held = (self.lock,) if at == self.trunk else ()  # a git that outlives a killed swarm keeps the next start waiting until it is done
        done = subprocess.run(["git", *(a for s in settings for a in ("-c", s)), *args], cwd=at or self.repo, capture_output=True, text=True, pass_fds=held)
        if check and done.returncode:
            raise RuntimeError(f"git {' '.join(args[:3])}: {(done.stderr or done.stdout).strip()[-300:]}")
        return done

    def shell(self, command, at, timeout, stdin="", alive=None):
        """(exit code, output). Ends the whole process group at the time limit, or when the claim is lost."""
        env = {**os.environ, "SWARMBOARD_DB": str(self.board.path.resolve())}
        with tempfile.TemporaryFile("w+", errors="replace") as out, tempfile.TemporaryFile("w+") as said:
            said.write(stdin)
            said.seek(0)
            process = subprocess.Popen(command, shell=True, cwd=at, stdin=said, stdout=out, stderr=subprocess.STDOUT, env=env, start_new_session=True, pass_fds=self.held.get(at, ()))
            end, code = time.time() + timeout, None
            while code is None:
                try:
                    code = process.wait(min(5, self.lease / 3))
                except subprocess.TimeoutExpired:
                    if time.time() > end or self.stop.is_set() or (alive and not alive()):
                        code = -1
            try:
                os.killpg(process.pid, signal.SIGKILL)  # also what the agent left running
            except (ProcessLookupError, PermissionError):
                pass
            process.wait()
            out.seek(0)
            return code, out.read()

    @contextmanager
    def landing(self):
        with open(self.home / "land.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.lock = lock.fileno()
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)  # also when something git started still has the file open

    @staticmethod
    def alive(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
        return True

    def sweep(self):
        """Remove the working copies of killed runs. A run and its agent hold the lock in their folder; the system frees it when both are gone."""
        for path in self.home.glob("run-*/lock"):
            try:
                with open(path) as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    for work in path.parent.glob("work*"):
                        with self.guard:
                            self.git("worktree", "unlock", str(work), check=False)  # a killed "worktree add" leaves it locked
                        shutil.rmtree(work)
                    path.unlink()
                    path.parent.rmdir()
            except (BlockingIOError, FileNotFoundError):  # at work, or just finished
                continue
            except OSError as error:
                self.say(f"cannot remove an old working copy: {error}")
        with self.guard:
            self.git("worktree", "prune")

    def prepare(self):
        self.board.free_dead(os.uname().nodename, self.alive)
        self.sweep()
        with self.landing():  # nobody merges now, so a git lock on our branch or worktree was left by a killed git
            shared = Path(self.git("rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
            (shared / "refs/heads" / f"{self.branch}.lock").unlink(missing_ok=True)
            if self.git("rev-parse", "-q", "--verify", self.branch, check=False).returncode:
                self.git("branch", self.branch, "HEAD")
            if not (self.trunk / ".git").exists():
                self.git("worktree", "add", "-q", "--force", str(self.trunk), self.branch)
            for lock in Path(self.git("rev-parse", "--absolute-git-dir", at=self.trunk).stdout.strip()).glob("*.lock"):
                lock.unlink(missing_ok=True)
            self.back()

    def back(self):
        """The trunk shows the branch again, whatever a merge or a check left there."""
        self.git("checkout", "-qf", "--ignore-other-worktrees", self.branch, at=self.trunk)  # somebody may be looking at the branch
        self.git("clean", "-qfd", at=self.trunk)

    @contextmanager
    def worktree(self):
        room = Path(tempfile.mkdtemp(prefix="run-", dir=self.home))
        work = room / f"work-{room.name[4:]}"  # git lists it by this name. A name used twice could share one index with an older copy, and undo landed work
        with open(room / "new", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            os.rename(room / "new", room / "lock")  # seen by sweep only once it is held
            self.held[work] = (lock.fileno(),)
            try:
                with self.guard:  # git edits one shared list of worktrees
                    self.git("worktree", "add", "-q", "--detach", str(work), self.branch)
                yield work
            finally:
                del self.held[work]
                with self.guard:
                    self.git("worktree", "remove", "--force", str(work), check=False)
                if not work.exists():
                    (room / "lock").unlink()
                    room.rmdir() if not any(room.iterdir()) else None

    # one run
    def prompt(self, task, protect):
        block = lambda title, rows: f"\n{title}\n" + "\n".join(f"- {r}" for r in rows) + "\n" if rows else ""
        return PROMPT.format(goal=task["goal"], check=f"\nYou are done when this command exits 0: {task['check']}\n" if task["check"] else "\nYour last output is the result that other tasks read. Print only the result.\n",
                             facts=block("Facts other agents confirmed:", self.board.facts()), failures=block("Earlier attempts at this task ended like this. Do something different:", [f[-600:] for f in self.board.failures(task["id"])]),
                             protect=", and leave these files alone: " + ", ".join(protect) if protect else "")

    def attempt(self, task, worker):
        """(outcome, note, result) of one run."""
        protect, step = self.board.setting("protect", []), min(task["step"], len(self.ladder) - 1)
        alive = lambda commit=None: self.board.beat(task["id"], worker, self.lease, commit)
        with self.worktree() as work:
            # a worker killed after merging and before recording left its commit on the branch
            landed = task["result"] and self.git("merge-base", "--is-ancestor", task["result"], self.branch, check=False).returncode == 0
            if task["check"] and (landed or self.board.is_new(task["id"])):
                code, _ = self.shell(task["check"], work, self.check_timeout, alive=alive)
                if code == 0 and landed:
                    return "done", "", task["result"]
                if code == 0:
                    return "hollow", "the check already passes before any work, so it proves nothing: write a check that fails first", None
            code, said = self.shell(self.ladder[step], work, self.timeout, self.prompt(task, protect), alive)
            if self.stop.is_set():
                return "stopped", "the swarm was stopped", None
            if code == 75 or (code and OUTAGE.search(said[-3000:])):
                return "fault", said[-600:], None
            if not task["check"]:
                return ("done", "", said.strip()) if code == 0 and said.strip() else ("failed", f"exit code {code}: {said[-600:]}", None)
            self.git("add", "-A", at=work)
            changed = self.git("diff", "--cached", "--name-only", self.branch, at=work).stdout.split("\n")[:-1]
            bent = [f for f in changed if any(fnmatch.fnmatch(f, p) for p in protect)]
            if bent:
                return "failed", f"changed protected files: {', '.join(bent[:5])}", None
            code, told = self.shell(task["check"], work, self.check_timeout, alive=alive)
            if code:
                return "failed", f"{task['check']} exits {code}: {told[-1500:] or 'no output'}", None
            if not alive():
                return "stopped", "the claim was lost", None
            self.git("add", "-A", at=work)
            self.git("commit", "-q", "--allow-empty", "-m", f"{task['id']}: {task['goal'].splitlines()[0][:70]}", at=work)
            return self.land(task, self.git("rev-parse", "HEAD", at=work).stdout.strip(), alive)

    def land(self, task, commit, alive):
        """Merge, then run this task's own check on the merged tree. The full suite runs once, at the end."""
        with self.landing():
            if not alive(commit):
                return "stopped", "the claim was lost", None
            moved = self.git("rev-parse", f"{commit}^").stdout != self.git("rev-parse", self.branch).stdout
            self.git("checkout", "-q", "--detach", at=self.trunk)  # the branch moves only when the check has passed: a kill before that leaves nothing on it
            try:
                merged = self.git("merge", "-q", "--no-edit", "-m", f"land {task['id']}", commit, at=self.trunk, check=False)
                if merged.returncode:
                    return "conflict", merged.stdout[-600:], ""
                if moved:
                    code, told = self.shell(task["check"], self.trunk, self.check_timeout, alive=alive)
                    if code:
                        return "conflict", f"passes alone, fails beside the newest work: {told[-800:]}", ""
                self.git("update-ref", f"refs/heads/{self.branch}", "HEAD", at=self.trunk)
            finally:
                self.back()
            return "done", "", commit

    # the crowd
    def work(self, name):
        while not self.stop.is_set() and time.time() < self.end:
            if time.time() < self.calm_at:
                self.stop.wait(min(1, self.calm_at - time.time()))
                continue
            with self.guard:
                if self.max_runs and self.count >= self.max_runs:
                    return
                task = self.board.claim(name, self.lease)
                self.count += bool(task)
            if not task:
                if not self.board.waiting():
                    return
                self.stop.wait(0.2)
                continue
            began = time.time()
            try:
                outcome, note, result = self.attempt(task, name)
            except Exception as error:  # ours, not the agent's: it must not use up a try
                outcome, note, result = "fault", f"{type(error).__name__}: {error}", None
            state = self.board.finish(task["id"], name, task["step"], began, outcome, note, result, signature(note), len(self.ladder), self.tries)
            self.say(f"{outcome:8} {task['id']} ({time.time() - began:.0f} s, step {task['step'] + 1})" + (f" now {state}" if state == "stuck" else ""))
            with self.guard:
                if outcome == "fault":  # one pause for the whole swarm, longer each time, instead of a pause per agent
                    if time.time() >= self.calm_at:
                        self.outages += 1
                        self.calm_at = time.time() + min(self.pause * 2 ** (self.outages - 1), 900)
                        self.say(f"outage: everyone waits {self.calm_at - time.time():.0f} s. {note.strip()[-160:]}")
                elif outcome != "stopped":
                    self.outages = 0

    def run(self):
        """Works until the board is finished, stuck, or out of time or runs. Returns True when everything is done and the final check passes."""
        self.prepare()
        crowd = [threading.Thread(target=self.work, args=(f"{os.uname().nodename}-{os.getpid()}-{n}",), daemon=True) for n in range(self.agents)]
        for one in crowd:
            one.start()
        try:
            for one in crowd:
                while one.is_alive():
                    one.join(0.5)
        except KeyboardInterrupt:
            self.say("stopping; finished work is kept")
            self.stop.set()
            for one in crowd:
                one.join(30)
            return False
        self.sweep()  # also what agents of a killed swarm still held at the start
        if set(self.board.counts()) - {"done"}:
            return False
        final = self.board.setting("final")
        if final:
            code, told = self.shell(final, self.trunk, self.check_timeout * 6)
            self.say(f"final check {'passes' if code == 0 else 'FAILS: ' + told[-1500:]}")
            return code == 0
        return True
