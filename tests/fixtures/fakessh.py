"""A stand-in for `ssh` in the remote-lane tests (v2.117, #488): no real host.

    fakessh.py [ssh options] HOST COMMAND...

runs `sh -c COMMAND` on this machine as the "host", in its home directory: with its own HOME and TMPDIR
(`FAKESSH_HOME`), PATH, and nothing else from the caller's environment — as a login on
another machine would — plus the variables in `FAKESSH_ENV` (JSON: the host's own login
environment). Each call is appended to `FAKESSH_LOG` (JSON lines). `FAKESSH_DROP`: the
connection is cut — the command's stdin closes and this process exits 255 — once its
output shows that text (a lane run only)."""
import json
import os
import subprocess
import sys

args = sys.argv[1:]
i = 0
while i < len(args) and args[i].startswith("-"):
    i += 2 if args[i] in ("-o", "-p", "-i", "-l", "-F", "-E", "-J") else 1
host, command = args[i], " ".join(args[i + 1:])
home = os.environ["FAKESSH_HOME"]
if os.environ.get("FAKESSH_LOG"):
    with open(os.environ["FAKESSH_LOG"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"host": host, "command": command}) + "\n")
env = {"HOME": home, "PATH": os.environ["PATH"], "TMPDIR": os.path.join(home, "tmp"), "LANG": "C.UTF-8"}
env.update(json.loads(os.environ.get("FAKESSH_ENV") or "{}"))
os.chdir(home)  # a login lands in its home directory
drop = os.environ.get("FAKESSH_DROP")
if drop and "--remote-dir" in command:
    proc = subprocess.Popen(["sh", "-c", command], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    for raw in proc.stdout:
        sys.stdout.buffer.write(raw)
        sys.stdout.flush()
        if drop.encode() in raw:
            proc.stdin.close()
            os._exit(255)
    sys.exit(proc.wait())
os.execve("/bin/sh", ["sh", "-c", command], env)
