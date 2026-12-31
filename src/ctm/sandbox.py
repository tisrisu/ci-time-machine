"""Run a command in a container that has no network, no secrets and almost no rights.

For tests written by a model. Linux with Docker only; the environment has to be installed
before, because installing needs the network.
"""

import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

# ubuntu:24.04, like the runner that builds the environments, so that their Pythons work in it.
IMAGE = "ubuntu@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09"

Wrap = Callable[[Sequence[str]], list[str]]


def in_container(
    slot: Path, tree: Path, venv: Path, pythons: Path, env: Mapping[str, str], timeout: int
) -> Wrap:
    """Turns a command into one that runs it in a new container.

    `slot` holds the work tree and the test report and can be written; the command starts in
    `tree`. `venv` and `pythons`, the folder with uv's interpreters, can only be read. Paths are
    the same as outside.
    """
    uid, gid = (os.getuid(), os.getgid()) if os.name == "posix" else (1000, 1000)
    options = ["--rm", "--init", "--network", "none", "--read-only", "--tmpfs", "/tmp:exec"]
    options += ["--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
    options += ["--pids-limit", "512", "--memory", "6g", "--user", f"{uid}:{gid}"]
    # An endless loop that prints or writes must not fill the disk: 100 MB per file, no log.
    options += ["--ulimit", "fsize=100000000", "--log-driver", "none"]
    for folder, mode in ((slot, ""), (venv, ":ro"), (pythons, ":ro")):
        options += ["--volume", f"{folder}:{folder}{mode}"]
    for name, value in {"HOME": "/tmp", "LANG": "C.UTF-8", **env}.items():
        options += ["--env", f"{name}={value}"]
    # Killing `docker run` leaves the container running, so the limit is set inside as well.
    limit = ["timeout", "--signal=KILL", str(timeout)]
    # Only the end of what it prints comes out.
    tail = ["sh", "-c", '"$@" 2>&1 | tail -c 100000', "sh"]

    def wrap(cmd: Sequence[str]) -> list[str]:
        return ["docker", "run", *options, "--workdir", str(tree), IMAGE, *limit, *tail, *cmd]

    return wrap
