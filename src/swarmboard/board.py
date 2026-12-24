"""The blackboard: one SQLite file that holds all state. Agents come and go; nothing they finished is ever done twice."""
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
create table if not exists tasks(id text primary key, goal text not null, "check" text, needs text not null default '[]', each text, state text not null default 'open',
  step integer not null default 0, tries integer not null default 0, lease real not null default 0, worker text, result text, signature text, why text, place integer);
create table if not exists runs(n integer primary key, task text, worker text, step integer, began real, seconds real, outcome text, note text);
create table if not exists facts(n integer primary key, at real, task text, fact text unique);
create table if not exists settings(name text primary key, value text);
"""
RESULT = re.compile(r"\{result:([\w./-]+)\}")
FIELDS = {"id", "goal", "check", "needs", "each"}


class BoardError(Exception):
    """A plan or request the caller can correct."""


class Board:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.open() as db:
            db.execute("pragma journal_mode=wal")
            db.executescript(SCHEMA)

    @contextmanager
    def open(self, write=False):
        db = sqlite3.connect(self.path, timeout=60, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute("begin immediate")  # one writer at a time: two workers can never claim one task
            yield db
            if write:
                db.execute("commit")
        except BaseException:
            if write and db.in_transaction:
                db.execute("rollback")
            raise
        finally:
            db.close()

    # planning
    def load(self, plan):
        """Put a plan on the board. Loading it again adds what is new and leaves finished tasks alone."""
        tasks = plan["tasks"]
        ids = [t.get("id") for t in tasks]
        with self.open(write=True) as db:
            known = {r["id"] for r in db.execute("select id from tasks")} | set(ids)
            for task in tasks:
                extra, needs = set(task) - FIELDS, task.get("needs", [])
                if extra or not task.get("id") or not task.get("goal"):
                    raise BoardError(f"task {task.get('id')!r}: needs an id and a goal" + (f", and does not know {sorted(extra)}" if extra else ""))
                if not re.fullmatch(r"[\w.-]+", task["id"]) or ids.count(task["id"]) > 1:
                    raise BoardError(f"task id {task['id']!r}: letters, digits, dot, dash and underscore only, and each id once")
                needs = list(dict.fromkeys(needs + RESULT.findall(task["goal"]) + ([task["each"]] if task.get("each") else [])))
                missing = [n for n in needs if n not in known]
                if missing:
                    raise BoardError(f"task {task['id']!r} waits for {missing}, which is not on the board")
                task["needs"] = needs
            self._no_circles({t["id"]: t["needs"] for t in tasks})
            for task in tasks:
                db.execute('insert into tasks(id, goal, "check", needs, each, place) values(?,?,?,?,?,(select count(*) from tasks)) on conflict(id) do update set '
                           'goal=excluded.goal, "check"=excluded."check", needs=excluded.needs, each=excluded.each where state != \'done\'',
                           (task["id"], task["goal"], task.get("check"), json.dumps(task["needs"]), task.get("each")))
            for name in ("protect", "final"):
                if name in plan:
                    db.execute("insert or replace into settings values(?,?)", (name, json.dumps(plan[name])))

    @staticmethod
    def _no_circles(needs):
        left = dict(needs)
        while left:
            free = [i for i, n in left.items() if not any(x in left for x in n)]
            if not free:
                raise BoardError(f"these tasks wait for each other: {sorted(left)}")
            for i in free:
                del left[i]

    def setting(self, name, default=None):
        with self.open() as db:
            row = db.execute("select value from settings where name=?", (name,)).fetchone()
        return json.loads(row["value"]) if row else default

    # working
    def claim(self, worker, lease):
        """The next task that can start, or None. A task whose worker went silent past its lease is free again."""
        now = time.time()
        with self.open(write=True) as db:
            self._fan_out(db)
            row = db.execute("""select * from tasks t where (state='open' or (state='running' and lease < ?))
                and not exists (select 1 from json_each(t.needs) n join tasks d on d.id = n.value where d.state != 'done')
                order by (select count(*) from tasks o, json_each(o.needs) n where n.value = t.id) desc, tries, place limit 1""", (now,)).fetchone()
            if not row:
                return None
            db.execute("update tasks set state='running', worker=?, lease=? where id=?", (worker, now + lease, row["id"]))
            task = dict(row)
            task["goal"] = RESULT.sub(lambda m: db.execute("select result from tasks where id=?", (m[1],)).fetchone()["result"] or "", task["goal"])
            return task

    def _fan_out(self, db):
        """A task with each: ID becomes one task per item once ID has delivered its JSON list."""
        for row in db.execute("select t.*, d.result as listed from tasks t join tasks d on d.id = t.each where t.each is not null and t.state='open' and d.state='done'").fetchall():
            try:
                items = json.loads(re.search(r"\[.*\]", row["listed"], re.S)[0])  # agents like to wrap a list in a code fence
                assert isinstance(items, list)
            except (ValueError, TypeError, AssertionError):
                db.execute("update tasks set state='stuck', why=? where id=?", (f"{row['each']} did not deliver a JSON list", row["id"]))
                continue
            parts = []
            for n, item in enumerate(items, 1):
                word = item if isinstance(item, str) else json.dumps(item)
                parts.append(f"{row['id']}.{n}")
                db.execute('insert or ignore into tasks(id, goal, "check", needs, place) values(?,?,?,?,?)',
                           (parts[-1], row["goal"].replace("{item}", word), row["check"] and row["check"].replace("{item}", word), json.dumps([n for n in json.loads(row["needs"]) if n != row["each"]]), row["place"]))
            db.execute("update tasks set state='gather', needs=? where id=?", (json.dumps(parts), row["id"]))
        for row in db.execute("select id, needs from tasks where state='gather'").fetchall():
            parts = [db.execute("select state, result from tasks where id=?", (p,)).fetchone() for p in json.loads(row["needs"])]
            if all(p["state"] == "done" for p in parts):
                db.execute("update tasks set state='done', result=? where id=?", (json.dumps([p["result"] for p in parts]), row["id"]))

    def free_dead(self, host, alive):
        """Give back claims of workers of this machine whose process is gone, instead of waiting for their lease to end."""
        with self.open(write=True) as db:
            for row in db.execute("select id, worker from tasks where state='running'").fetchall():
                name, pid, _ = row["worker"].rsplit("-", 2) if row["worker"].count("-") > 1 else ("", "0", "")
                if name == host and not alive(int(pid)):
                    db.execute("update tasks set state='open', worker=null, lease=0 where id=?", (row["id"],))

    def beat(self, task, worker, lease, commit=None):
        """Keep the claim, and note the commit about to be merged. False means another worker has it now, and this one must stop."""
        with self.open(write=True) as db:
            return db.execute("update tasks set lease=?, result=coalesce(?, result) where id=? and worker=? and state='running'", (time.time() + lease, commit, task, worker)).rowcount == 1

    def finish(self, task, worker, step, began, outcome, note="", result=None, signature=None, steps=1, tries=3):
        """Record one run and decide what happens next. Outcomes: done, failed, conflict, hollow, fault, stopped."""
        with self.open(write=True) as db:
            db.execute("insert into runs(task, worker, step, began, seconds, outcome, note) values(?,?,?,?,?,?,?)", (task, worker, step, began, time.time() - began, outcome, note[-2000:]))
            row = db.execute("select * from tasks where id=? and worker=? and state='running'", (task, worker)).fetchone()
            if not row:
                return "lost"
            state, tried, why = "open", row["tries"], None
            if outcome == "done":
                state = "done"
            elif outcome == "failed":
                tried += 1
                if signature == row["signature"] or tried >= tries:  # the same failure twice: more of the same will not help
                    if step + 1 < steps:
                        step, tried, signature = step + 1, 0, None
                    else:
                        state, why = "stuck", note[-400:]
            elif outcome == "hollow":
                state, why = "stuck", note
            elif outcome == "conflict" and db.execute("select count(*) c from runs where task=? and outcome='conflict'", (task,)).fetchone()["c"] >= 5:
                state, why = "stuck", "conflicts with other work five times: split it or make it wait with needs"
            db.execute("update tasks set state=?, step=?, tries=?, result=coalesce(?, result), signature=?, why=?, lease=0, worker=null where id=?",
                       (state, step, tried, result, signature if outcome == "failed" else row["signature"], why, task))
            return state

    def reopen(self, ids):
        with self.open(write=True) as db:
            return sum(db.execute("update tasks set state='open', step=0, tries=0, signature=null, why=null where id=? and state='stuck'", (i,)).rowcount for i in ids)

    # sharing
    def note(self, fact, task=None):
        with self.open(write=True) as db:
            db.execute("insert or ignore into facts(at, task, fact) values(?,?,?)", (time.time(), task, " ".join(fact.split())[:300]))

    def facts(self, most=20):
        with self.open() as db:
            return [r["fact"] for r in db.execute("select fact from facts order by n desc limit ?", (most,))][::-1]

    def is_new(self, task):
        with self.open() as db:
            return not db.execute("select 1 from runs where task=?", (task,)).fetchone()

    def failures(self, task, most=2):
        with self.open() as db:
            return [r["note"] for r in db.execute("select note from runs where task=? and outcome in ('failed','conflict') order by n desc limit ?", (task, most))]

    # reading
    def counts(self):
        with self.open() as db:
            return {r["state"]: r["c"] for r in db.execute("select state, count(*) c from tasks group by state")}

    def waiting(self):
        """Tasks that can still become done: a task behind a stuck one cannot."""
        with self.open() as db:
            rows = {r["id"]: r for r in db.execute("select id, state, needs from tasks")}
        dead = {i for i, r in rows.items() if r["state"] == "stuck"}
        while True:
            more = {i for i, r in rows.items() if i not in dead and r["state"] != "done" and dead & set(json.loads(r["needs"]))}
            if not more:
                return [i for i, r in rows.items() if r["state"] != "done" and i not in dead]
            dead |= more

    def figures(self):
        with self.open() as db:
            one = lambda q: db.execute(q).fetchone()[0] or 0
            runs = one("select count(*) from runs")
            return {"done": one("select count(*) from tasks where state='done' and id in (select task from runs)"), "runs": runs,
                    "first_try": one("select count(*) from tasks t where state='done' and (select count(*) from runs r where r.task=t.id and outcome in ('done','failed'))=1"),
                    "outcomes": {r[0]: r[1] for r in db.execute("select outcome, count(*) from runs group by outcome")},
                    "work_seconds": one("select sum(seconds) from runs"), "wall_seconds": one("select max(began+seconds)-min(began) from runs"),
                    "stuck": [dict(r) for r in db.execute("select id, why from tasks where state='stuck'")]}
