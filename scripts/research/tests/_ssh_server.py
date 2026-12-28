"""Stand-in for `ssh git@github.com`: serves local repositories, optionally stalling mid-transfer.

Git runs this through GIT_SSH_COMMAND, so clones and fetches use the real git protocol, including
partial-clone filters. FAKE_SSH_ROOT holds the served repositories as `<owner>/<repo>.git`, and each
connection adds its PID to FAKE_SSH_LOG. After FAKE_SSH_STALL_AFTER bytes the transfer stops without
closing, like a connection too slow to finish; only the first FAKE_SSH_STALLS such transfers do.
"""

import os
import shlex
import subprocess
import sys
import time
from pathlib import Path


def _claim_stall(root: Path) -> bool:
    for number in range(int(os.environ["FAKE_SSH_STALLS"])):
        try:
            (root / f"stall-{number}").touch(exist_ok=False)
        except FileExistsError:
            continue
        return True
    return False


def main() -> None:
    root = Path(os.environ["FAKE_SSH_ROOT"])
    stall_after = int(os.environ["FAKE_SSH_STALL_AFTER"])
    with open(os.environ["FAKE_SSH_LOG"], "a") as log:
        log.write(f"{os.getpid()}\n")
    _, repo = shlex.split(sys.argv[-1])
    server = subprocess.Popen(
        [
            "git",
            *("-c", "uploadpack.allowFilter=true"),
            *("-c", "uploadpack.allowAnySHA1InWant=true"),
            "upload-pack",
            str(root / repo),
        ],
        stdout=subprocess.PIPE,
    )
    sent = 0
    while chunk := server.stdout.read1(65536):
        sys.stdout.buffer.write(chunk)
        sys.stdout.buffer.flush()
        sent += len(chunk)
        if sent > stall_after and _claim_stall(root):
            time.sleep(60)
    sys.exit(server.wait())


main()
