"""Windows uv tool update helper. The parent launcher must exit first."""

import subprocess
import sys
import time


def schedule(cmd, restart, version):
    subprocess.Popen(
        [sys._base_executable, __file__, str(int(restart)), version, *cmd],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def replace_tool(cmd, version):
    source, tag = cmd[-1].rsplit("@", 1)
    try:
        subprocess.run(cmd, check=True)
        installed = subprocess.check_output(["tonik", "version"], text=True, timeout=30)
        if installed.strip() != "tonik " + tag.removeprefix("v"):
            raise RuntimeError("Unexpected installed version")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        subprocess.run([*cmd[:-1], source + "@v" + version], check=True)
        raise


def install(cmd, restart, version):
    time.sleep(2)
    status = subprocess.check_output(["tonik", "status"], text=True)
    running = "State: idle" in status
    if not running and "State: off" not in status:
        return 1
    if running:
        subprocess.run(["tonik", "stop", "--only-idle"], check=True)
    try:
        if running and "State: off" not in subprocess.check_output(["tonik", "status"], text=True):
            return 1
        replace_tool(cmd, version)
        return 0
    finally:
        if running and restart:
            subprocess.run(["tonik", "serve"], check=True)


if __name__ == "__main__":
    sys.exit(install(sys.argv[3:], sys.argv[1] == "1", sys.argv[2]))
