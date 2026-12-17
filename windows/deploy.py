"""Per-user local setup. No system services, remote registration or browser changes."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess as sp
import sys
import tempfile
import time
from zipfile import ZipFile


SOURCE = Path(__file__).resolve().parent
VERSION = '0.3.0-cli-preview'
NAME = "TinyOps-Bridge-" + VERSION
SHA = "2ba43f9bd0fc488f35fcd301769fb3ca3fa05b6d62223eeb5d576100773ae62d"
ZIP = NAME + "-source.zip"
HOME = Path.home()
BASE = Path(os.environ.get("LOCALAPPDATA", HOME)) / "TinyOps-Bridge" / VERSION
APP = BASE / NAME
STATE = HOME / ".tinyops-bridge-cli-preview"
PY = [sys.executable, "-I", "-B", "-X", "utf8"]
BRIDGE = [*PY, str(APP / "bridge.py")]
LANES = ("codex", "claude-cli")
EXTRAS = ("Install.cmd", "Start.cmd", "check_mcp.py", "deploy.py", ZIP, "Windows.txt")


class Stop(Exception):
    pass


def real(path):
    """Reject symlinks and Windows directory junctions in managed locations."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise Stop("安装目录含有链接，请换用当前用户的普通本地目录。")


def unpack():
    raw = (SOURCE / ZIP).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA:
        raise Stop("程序包校验失败，请重新解压原始安装包。")
    if not BASE.is_absolute():
        raise Stop("找不到当前用户的本地应用目录。")
    for p in (BASE.parent, BASE, APP, STATE):
        real(p)
    BASE.mkdir(parents=True, exist_ok=True)
    with ZipFile(io.BytesIO(raw)) as archive:
        if not APP.exists():
            with tempfile.TemporaryDirectory(dir=BASE) as stage:
                archive.extractall(stage)
                (Path(stage) / NAME).rename(APP)
        expected = {Path(m.filename).relative_to(NAME): archive.read(m) for m in archive.infolist()}
        for path in APP.rglob("*"):
            real(path)
            if path.is_file() and path.parent.name == "__pycache__" and path.suffix == ".pyc":
                continue
            if not path.is_dir() and path.relative_to(APP) not in expected:
                raise Stop("目标程序目录有其他文件，已保留原文件并停止。")
        for path, data in expected.items():
            if not (APP / path).is_file() or (APP / path).read_bytes() != data:
                raise Stop("已安装程序和原包不一致，已停止，未覆盖程序。")
    for name in EXTRAS:
        dest = BASE / name
        real(dest)
        data = (SOURCE / name).read_bytes()
        if dest.exists():
            if dest.read_bytes() != data:
                raise Stop("安装器版本冲突，请保留本机已有文件并核对。")
        else:
            with dest.open("xb") as file:
                file.write(data)
    print("程序包和本地副本校验通过。", flush=True)


def run(command, timeout=30):
    return sp.run(command, cwd=BASE, stdin=sp.DEVNULL, stdout=sp.PIPE,
                  stderr=sp.DEVNULL, timeout=timeout, check=True).stdout.decode("utf-8")


def bridge(*args):
    return run([*BRIDGE, *args])


def local_probe(lane, kind="list", seconds=10):
    ticket = bridge("submit", kind, "--lane", lane)
    match = re.search(r"result " + re.escape(lane) + r" ([0-9a-f]{32})\s*$", ticket)
    if not match:
        raise Stop("未能取得任务编号，请检查本机队列，避免重复投递。")
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = json.loads(bridge("result", lane, match[1]))
        if result["state"] not in {"waiting", "claimed"}:
            return result
        time.sleep(0.6 if kind == "list" else 2)
    if kind == "selftest":
        print("本机查询原单，请勿重复提交。")
        print(sp.list2cmdline([*BRIDGE, "result", lane, match[1]]))
    return {"state": "pending"}


def check_paths():
    for path in [STATE / "config.json", STATE / "queue.sqlite3", STATE / "state"]:
        real(path)
    for lane in LANES:
        path = STATE / "state" / lane
        real(path)
        for name in ("active.json", "worker.lock", "work", "sessions.json", "threads.json"):
            real(path / name)


def check_queue():
    for lane in LANES:
        path = STATE / "state" / lane
        if (path / "active.json").exists():
            raise Stop("新版有进行中或待恢复的任务。请先检查任务，安装器不会代为恢复。")
    bridge("init")
    with sqlite3.connect((STATE / "queue.sqlite3").as_uri() + "?mode=ro", uri=True) as db:
        if db.execute("SELECT 1 FROM jobs WHERE lane IN (?,?) AND results IS NULL LIMIT 1", LANES).fetchone():
            raise Stop("新版队列还有未结任务。请先核对原任务，再从已安装目录启动对应接收端。")


def active(lane):
    # Probe the same exclusive lock as the foreground worker, without taking a job.
    path = STATE / "state" / lane / "worker.lock"
    real(path)
    if not path.exists():
        return False
    with path.open("r+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
    return False


def start_worker(lane):
    if not active(lane):
        child = sp.Popen([*BRIDGE, "run", "--lane", lane], cwd=APP,
                         creationflags=getattr(sp, "CREATE_NEW_CONSOLE", 0))
        for _ in range(60):
            if active(lane):
                break
            if child.poll() is not None:
                break
            time.sleep(0.1)
    if not active(lane):
        raise Stop(lane + " 接收端未启动，请查看窗口。")
    value = local_probe(lane)
    field = "threads" if lane == "codex" else "sessions"
    if value.get("state") != "done" or not isinstance(value.get(field), list):
        raise Stop(lane + " 本机查询未返回有效回执，请检查接收窗口。")
    print(lane, "本机收发通过。", flush=True)


def sdk_available(cmd):
    try:
        run([*cmd, "-c", "from importlib.metadata import version; import mcp; "
             "raise SystemExit(version('mcp') != '1.29.0')"])
        return True
    except (OSError, sp.SubprocessError):
        return False


def prepare_sdk(install):
    env = BASE / "mcp-env"
    real(env)
    binary = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    cmd = [str(binary), "-I", "-B", "-X", "utf8"]
    if binary.is_file() and sdk_available(cmd):
        return cmd
    if not install:
        return None
    print("正在创建独立 Python 环境并安装 MCP 依赖，需要联网。", flush=True)
    if not binary.is_file():
        run([*PY, "-m", "venv", str(env)], 90)
    run([*cmd, "-m", "pip", "--isolated", "--disable-pip-version-check", "--no-input",
         "--retries", "1", "--timeout", "15", "install", "--only-binary=:all:",
         "-r", str(APP / "requirements-mcp.txt")], 240)
    return cmd if sdk_available(cmd) else None


def save_summary(name, data):
    body = json.dumps(data, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(dir=BASE, delete=False, mode="w", encoding="ascii") as f:
        f.write(body)
    path = BASE / name
    os.replace(f.name, path)
    print("本地检查记录", path)


def main(mode):
    unpack()
    check_paths()
    result = dict(version=VERSION, payload_sha256=SHA, queue={}, mcp={}, cli_found={},
                  remote="not_tested", model="not_tested")
    try:
        bridge("demo")
        check_queue()
        os.chdir(APP)
        for lane in LANES:
            start_worker(lane)
            result["queue"][lane] = "pass"
            name = "codex" if lane == "codex" else ("claude.exe" if os.name == "nt" else "claude")
            result["cli_found"][lane] = bool(shutil.which(name))
            if not result["cli_found"][lane]:
                print("未找到", name, "，本机收发可用，真实对话需要单独安装并登录该客户端。")
        print("请保留两个接收窗口。可在任务结束后分别按 Ctrl+C 停止。")
        print("下次启动", BASE / "Start.cmd", flush=True)
        try:
            cmd = prepare_sdk(mode == "install")
            if cmd:
                proc = sp.run([*cmd, str(BASE / "check_mcp.py"), str(APP / "bridge.py")],
                              cwd=BASE, stdout=sp.PIPE, stdin=sp.DEVNULL, stderr=sp.DEVNULL, timeout=45)
                values = json.loads(proc.stdout)
                if isinstance(values, dict):
                    result["mcp"] = {k: "pass" if values.get(k) == "pass" else "fail" for k in LANES}
                if proc.returncode == 0 and all(result["mcp"].get(k) == "pass" for k in LANES):
                    print("本机 MCP 双通道收发通过。远程 ChatGPT 连接尚未验证。")
                    print("本机 MCP 启动命令", sp.list2cmdline([*cmd, str(APP / "bridge.py"), "mcp"]))
                    print("远程连接说明", APP / "docs" / "queue.md")
                    return 0
        except (OSError, sp.SubprocessError, ValueError):
            pass
        print("本机收发已就绪。MCP 依赖或自检未通过，请检查网络和 Python 环境后重跑 Install.cmd。")
        return 2
    finally:
        save_summary("setup-check.json", result)


if __name__ == "__main__":
    if os.name != "nt" or sys.version_info < (3, 10):
        sys.exit("This launcher requires Windows and Python 3.10+.")
    if len(sys.argv) != 2 or sys.argv[1] not in {"install", "start"}:
        sys.exit("Use Install.cmd, Start.cmd.")
    try:
        sys.exit(main(sys.argv[1]))
    except Stop as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        sys.exit("操作中断。已启动的接收端可在各自窗口停止。")
    except Exception as exc:
        sys.exit("操作未完成。请检查是否已完整解压、目录权限和 Python 环境。错误类型 " + type(exc).__name__)
