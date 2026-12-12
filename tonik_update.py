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
        if subprocess.run(cmd, check=False).returncode:
            if "tonik " not in subprocess.check_output(["uv", "tool", "list"], text=True):
                subprocess.run([*cmd[:-1], cmd[-1].split("@")[0] + "@v" + version], check=True)
            return 1
        return 0
    finally:
        if running and restart:
            subprocess.run(["tonik", "serve"], check=True)


if __name__ == "__main__":
    sys.exit(install(sys.argv[3:], sys.argv[1] == "1", sys.argv[2]))
