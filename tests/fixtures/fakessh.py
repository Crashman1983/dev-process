"""A stand-in for `ssh` in the remote-lane tests (v2.117, #488): no real host.

    fakessh.py [ssh options] HOST COMMAND...

runs `sh -c COMMAND` on this machine as the "host", in its home directory: with its own HOME and TMPDIR
(`FAKESSH_HOME`), PATH, and nothing else from the caller's environment — as a login on
another machine would — plus the variables in `FAKESSH_ENV` (JSON: the host's own login
environment). Each call is appended to `FAKESSH_LOG` (JSON lines). `FAKESSH_DROP`: the
connection is cut — the command's stdin closes and this process exits 255 — once its
output shows that text (a lane run only). A lane run's host side runs in its own
session: killing this client reaches it only as the end of its stdin, and the session
ends only when the host side's stdout and stderr close (as with sshd). `FAKESSH_AFTER`: a shell command run on the
"host" after a lane run's own command (tests that tamper with the run's files).
`FAKESSH_CUT` (`BYTES[:RC]`): a fetch (`tar`) delivers only its first BYTES and exits RC
(default 255) — a transfer cut short. `FAKESSH_PUSH_DELAY`: seconds a push stalls.
`FAKESSH_STALL` (v2.118): a call whose command contains this text hangs (a link that never
answers) until killed. `FAKESSH_SLOW` (`TEXT:SECONDS`): such a call starts that late.
`FAKESSH_SLOW_CLONE`: seconds the host's `git clone` takes."""
import json
import os
import subprocess
import sys
import threading
import time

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
stall = os.environ.get("FAKESSH_STALL")
if stall and stall in command:
    time.sleep(3600)
    os._exit(255)
slow = os.environ.get("FAKESSH_SLOW")  # TEXT:SECONDS — a call whose command contains TEXT answers late
if slow and slow.rpartition(":")[0] in command:
    time.sleep(float(slow.rpartition(":")[2]))
if os.environ.get("FAKESSH_SLOW_CLONE"):
    shim = os.path.join(home, ".fakessh-bin")
    os.makedirs(shim, exist_ok=True)
    real = subprocess.run(["sh", "-c", "command -v git"], capture_output=True, text=True, env=env).stdout.strip()
    with open(os.path.join(shim, "git"), "w", encoding="utf-8") as fh:
        fh.write(f"#!/bin/sh\n[ \"$1\" = clone ] && sleep {float(os.environ['FAKESSH_SLOW_CLONE'])}\n"
                 f"exec {real} \"$@\"\n")
    os.chmod(os.path.join(shim, "git"), 0o755)
    env["PATH"] = shim + os.pathsep + env["PATH"]
drop = os.environ.get("FAKESSH_DROP")
if drop and "--remote-dir" in command:
    proc = subprocess.Popen(["sh", "-c", command], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)

    def feed():  # the caller's stdin (the run's nonce, then EOF) reaches the host side
        try:
            while chunk := os.read(0, 65536):
                proc.stdin.write(chunk)
                proc.stdin.flush()
        except (OSError, ValueError):
            return

    threading.Thread(target=feed, daemon=True).start()
    for raw in proc.stdout:
        sys.stdout.buffer.write(raw)
        sys.stdout.flush()
        if drop.encode() in raw:
            proc.stdin.close()
            os._exit(255)
    sys.exit(proc.wait())
if os.environ.get("FAKESSH_PUSH_DELAY") and "git-receive-pack" in command:
    time.sleep(float(os.environ["FAKESSH_PUSH_DELAY"]))
cut = os.environ.get("FAKESSH_CUT")
if cut and "tar " in command:
    size, _, rc = cut.partition(":")
    out = subprocess.run(["sh", "-c", command], env=env, stdin=subprocess.DEVNULL, capture_output=True).stdout
    sys.stdout.buffer.write(out[:int(size)])
    sys.stdout.flush()
    os._exit(int(rc or 255))
if "--remote-dir" in command:
    # as over a real connection: killing this client does not signal the host's side —
    # the host's process sees its stdin close (the caller's end), nothing else
    # and, as sshd, the session ends only when the host side's stdout and stderr close
    proc = subprocess.Popen(["sh", "-c", command], env=env, start_new_session=True, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)

    def pump(src, dst):
        while chunk := os.read(src.fileno(), 65536):
            os.write(dst, chunk)

    pumps = [threading.Thread(target=pump, args=(proc.stdout, 1)), threading.Thread(target=pump, args=(proc.stderr, 2))]
    for t in pumps:
        t.start()
    for t in pumps:
        t.join()
    rc = proc.wait()
    if os.environ.get("FAKESSH_AFTER"):
        subprocess.run(["sh", "-c", os.environ["FAKESSH_AFTER"]], env=env)
    sys.exit(rc)
os.execve("/bin/sh", ["sh", "-c", command], env)
