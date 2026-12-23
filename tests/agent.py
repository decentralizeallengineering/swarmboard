"""A stand-in agent: no model. It reads the prompt and obeys the words in it. Arguments: strength (weak or strong)."""
import os
import re
import sys
import time
from pathlib import Path

goal = sys.stdin.read()
Path(os.environ["SWARMBOARD_DB"]).parent.joinpath("prompts.log").open("a").write(goal + "\n=====\n")
if (m := re.search(r"sleep ([\d.]+)", goal)):
    time.sleep(float(m[1]))
flag = Path(os.environ["SWARMBOARD_DB"]).parent / "outage"
if flag.exists():
    flag.unlink()
    sys.exit("API Error: 529 overloaded")
if "hard" in goal and sys.argv[1:] == ["weak"]:
    sys.exit("I tried 1 thing at 10:42 and it failed")
if (m := re.search(r"say (.+)", goal)):
    print(m[1])
for name, text in re.findall(r"write (\S+) (\S+)", goal):
    Path(name).parent.mkdir(parents=True, exist_ok=True)
    Path(name).write_text(text + "\n")
