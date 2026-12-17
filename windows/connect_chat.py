"""Connect an individual owner's local queue to an existing dedicated private tunnel."""
import contextlib
import getpass
import hashlib
import http.client
import io
import zipfile
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import sys
import tempfile
import time
import warnings


ROOT = Path(__file__).resolve().parent
LOOPBACK = "127.0.0.1"
KEY_ENV = "CONTROL_PLANE_API_KEY"
TUNNEL_ENV = "CONTROL_PLANE_TUNNEL_ID"
MCP_ENV = "MCP_COMMAND"
SYSTEM_ENV = {
    "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "SYSTEMDRIVE", "APPDATA", "LOCALAPPDATA",
    "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL", "HOME",
}
INTEGRITY = {
    "Install.cmd": "230a93fa2f2d4a972179173d2820dda89559e52f44104545c07d880b2d96ec80",
    "Start.cmd": "230a93fa2f2d4a972179173d2820dda89559e52f44104545c07d880b2d96ec80",
    "TinyOps-Bridge-0.3.0-cli-preview-source.zip": "2ba43f9bd0fc488f35fcd301769fb3ca3fa05b6d62223eeb5d576100773ae62d",
    "Windows.txt": "5cef6323e4e767ce111efa47bf57a4dc49a7c8e73dd72d8b6cafb43c4f1492ac",
    "check_mcp.py": "608e6f16bd0ba7ca32dc42b20356ae9bac785398c714960e6ac7914dbbe40e8d",
    "deploy.py": "902744e77c8d154eefd78adfaa1f23c106cbb1cfcdb068c6bee7d0f724e7fe4f",
    "Chat.txt": "8fe24c91d9692a30f5f56a5cc9fdb2fac6b6d4eac05a12585d5109e36ee3e46f"
}
# The official client inherits the environment into its stdio subprocess.
# Remove tunnel-only values before loading TinyOps or any application imports.
CHILD = b"""import os
for k in ("CONTROL_PLANE_API_KEY", "CONTROL_PLANE_TUNNEL_ID", "MCP_COMMAND"):
    os.environ.pop(k, None)
import runpy
import sys
from pathlib import Path
entry = Path(__file__).resolve().parent / "TinyOps-Bridge-0.3.0-cli-preview" / "bridge.py"
sys.argv = [str(entry), "mcp"]
runpy.run_path(str(entry), run_name="__main__")
"""


class Stop(Exception):
    pass


def installer():
    for name, expected in INTEGRITY.items():
        if digest(ROOT / name) != expected:
            raise Stop("文件与原包不一致，请完整解压后重试。")
    spec = importlib.util.spec_from_file_location("tinyops_setup", ROOT / "deploy.py")
    setup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(setup)
    return setup


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def console_only():
    if (not sys.stdin.isatty() or not sys.stdout.isatty() or not sys.stderr.isatty()
            or sys.stdin is not sys.__stdin__ or sys.stderr is not sys.__stderr__):
        raise Stop("需要使用本机交互窗口。请双击 Connect-Chat.cmd，勿重定向输入输出。")


# ZIP hashes published by OpenAI for the standard Windows client, not the exe.
RELEASE = "0.0.23"
ARCHIVES = {
    "amd64": "9a6916c05318ec1eca4caeb2b1706e6f888560476633784aa93b887519bc5e36",
    "arm64": "29e8c117560d0ec4b81c0ae4ce99d9469a4070a6c842ce18af8f46a0c7270ba1",
}


def ordinary(path):
    if not path.is_absolute() or path.drive.startswith("\\\\"):
        raise Stop("只接受本机的绝对路径。")
    for part in (path, *path.parents):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise Stop("路径含有链接，请改用普通本地目录。")


def from_zip(path, setup, arch):
    ordinary(path)
    with path.open("rb") as source:
        data = source.read(35_000_001)
    if len(data) > 35_000_000 or hashlib.sha256(data).hexdigest() != ARCHIVES[arch]:
        raise Stop("官方 ZIP 校验未通过。请检查版本和处理器架构，不要使用不匹配的文件。")
    with zipfile.ZipFile(io.BytesIO(data)) as bundle:
        body = bundle.read("tunnel-client.exe")
    directory = setup.BASE / ("official-" + RELEASE + "-" + arch)
    path = directory / "tunnel-client.exe"
    ordinary(path)
    directory.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open("xb") as target:
            target.write(body)
    if digest(path) != hashlib.sha256(body).hexdigest():
        raise Stop("已安装的客户端与校验结果不符，已停止且未覆盖。")
    print("官方客户端 ZIP 和程序校验通过。")
    return path


def choose_executable():
    print("需要 OpenAI 官方 Windows 隧道客户端。官方下载入口")
    print("https://platform.openai.com/settings/organization/tunnels")
    arch = "arm64" if any(os.environ.get(k, "").upper() == "ARM64" for k in
                           ("PROCESSOR_ARCHITEW6432", "PROCESSOR_ARCHITECTURE")) else "amd64"
    name = f"tunnel-client-v{RELEASE}-windows-{arch}.zip"
    print("推荐把", name, "原样保存在下载目录或本程序旁。无需解压。")
    exact = next((p / name for p in (ROOT, ROOT.parent, Path.home() / "Downloads")
                  if (p / name).is_file()), None)
    if exact:
        path = exact
    else:
        raw = input("拖入官方客户端原始 ZIP 或已自行核验的官方 exe，按回车 > ").strip()
        path = Path(raw.removeprefix('"').removesuffix('"'))
    if path.suffix.lower() == ".zip":
        path = from_zip(path, installer(), arch)
    if (not path.is_absolute() or path.drive.startswith("\\\\") or
            not re.fullmatch(r"tunnel-client(?:-windows-(?:amd64|arm64))?\.exe",
                             path.name, re.IGNORECASE) or not path.is_file()):
        raise Stop("请选择本机官方 tunnel-client.exe 的绝对路径。")
    for part in (path, *path.parents):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise Stop("客户端路径含有链接，请改用普通本地目录。")
    signature = digest(path)
    print("已选择", path)
    print("本机文件 SHA-256", signature)
    print("只使用你本人专用的隧道，确保没有其他客户端连接该 ID。")
    print("获准连接的用户能派发任务、使用模型额度、读取回执和会话编号。不要共享插件。")
    if input("确认客户端来源与完整性已核实，且确认仅限个人使用，请输入 Y > ").strip().upper() != "Y":
        raise Stop("已取消，未启动隧道。")
    return path, signature


def private_input(prompt):
    console_only()
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(prompt)


def command(setup):
    child = setup.BASE / "chat-stdio.py"
    setup.real(child)
    if not child.exists():
        with child.open("xb") as stream:
            stream.write(CHILD)
    if child.read_bytes() != CHILD:
        raise Stop("本地 MCP 启动文件与安装包不一致，未修改原文件。")
    python = "mcp-env/Scripts/python.exe" if os.name == "nt" else "mcp-env/bin/python"
    if not (setup.BASE / python).is_file():
        raise Stop("未找到本机 MCP 运行环境。")
    # The tunnel client's command lexer treats backslashes as escapes.
    return python + " -I -B -Xutf8 chat-stdio.py"


@contextlib.contextmanager
def exclusive(setup):
    path = setup.BASE / "chat-tunnel.lock"
    setup.real(path)
    with path.open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Stop("本机连接已运行或无法取得独占锁。请勿重复启动。") from None
        yield


def launch(setup, path, signature, health_file):
    env = {k: v for k, v in os.environ.items() if k.upper() in SYSTEM_ENV}
    env[MCP_ENV] = command(setup)
    identity = private_input("专用隧道 ID（输入隐藏） > ").strip()
    if not re.fullmatch(r"tunnel_(?:[a-z0-9]{4}_)?[a-z0-9]{32}", identity):
        raise Stop("隧道 ID 格式不正确，请核对 Platform 页面上的完整 ID。")
    env[TUNNEL_ENV] = identity
    print("仅用具有 Tunnels Read 和 Use 权限的受限运行密钥。请勿使用管理员密钥。")
    value = private_input("运行密钥（输入隐藏，本程序不写入磁盘） > ").strip()
    if not value.isascii() or not value.isprintable() or " " in value or not 12 <= len(value) <= 4096:
        raise Stop("输入异常，未启动客户端。")
    if digest(path) != signature:
        raise Stop("客户端内容发生变化，已停止。")
    env[KEY_ENV] = value
    try:
        return sp.Popen([str(path), "run", "--health.listen-addr", LOOPBACK + ":0",
                         "--health.url-file", str(health_file)], cwd=setup.BASE,
                        env=env, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL,
                        shell=False, close_fds=True)
    finally:
        env.clear()


def health_port(file):
    try:
        value = file.read_text("ascii").strip()
    except FileNotFoundError:
        return None
    if not value:
        return None
    # Only a local ephemeral port is accepted. Never follow a redirect or use a proxy.
    match = re.fullmatch(r"http://"+re.escape(LOOPBACK)+r":([0-9]{1,5})(?:/(?:readyz|healthz)?)?", value)
    if not match or not 0 < int(match[1]) <= 65535:
        raise Stop("健康检查地址不在本机回环接口，已停止。")
    return int(match[1])


def healthy(port, endpoint="/readyz"):
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=2)
    try:
        connection.request("GET", endpoint)
        with connection.getresponse() as response:
            if response.status != 200:
                return False
            if endpoint == "/readyz":
                return True
            record = json.loads(response.read(64 * 1024))
            return (record.get("component") == "control-plane" and record.get("status") == "ok"
                    and record.get("state") != "stopped"
                    and bool((record.get("details") or {}).get("last_success")))
    except (OSError, http.client.HTTPException, ValueError, AttributeError, RecursionError):
        return False
    finally:
        connection.close()


def monitor(process, file):
    print("正在等待官方客户端启动。按 Ctrl+C 关闭隧道。", flush=True)
    deadline = time.monotonic() + 90
    was_ready = None
    was_polling = None
    while process.poll() is None:
        port = health_port(file)
        if port and healthy(port):
            if was_ready is None:
                print("本机客户端已准备好。尚未证明远程 Chat 收发成功。", flush=True)
                print("请在 ChatGPT 网页插件页继续添加自定义 MCP，选择 Tunnel，使用同一 ID。")
                print("在普通聊天中调用 tinyops_status，再向两个接收端分别提交 list 并查询结果。")
                print("保留本窗口和两个接收窗口。按 Ctrl+C 断开隧道。", flush=True)
            if was_ready is False:
                print("本机客户端已重新就绪。", flush=True)
            was_ready = True
            polling = healthy(port, "/health/control-plane")
            if polling != was_polling:
                print("已观察到客户端成功轮询。请用普通 Chat 的任务回执验证。" if polling else
                      "尚未验证轮询成功。若持续无响应，请核对 ID、运行权限和网络。", flush=True)
                was_polling = polling
        elif was_ready:
            print("本机客户端暂未就绪。请保留原任务编号，避免重发。", flush=True)
            was_ready = False
            was_polling = None
        elif was_ready is None and time.monotonic() > deadline:
            raise Stop("客户端尚未就绪。请检查版本、ID、权限和网络，核对本机后再试。")
        time.sleep(0.4 if was_ready is None else 2)
    code = process.wait()
    if code:
        raise Stop("客户端异常退出。请检查官方版本、运行密钥、隧道权限和网络。")
    print("客户端已停止。")


def stop(process):
    if process.poll() is None:
        # Ctrl+C reaches the foreground client as well. Allow a graceful shutdown.
        try:
            process.wait(timeout=4)
        except sp.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=4)
            except sp.TimeoutExpired:
                process.kill()
                process.wait()


def main():
    console_only()
    setup = installer()
    path, signature = choose_executable()
    for name in (KEY_ENV, TUNNEL_ENV, MCP_ENV):
        os.environ.pop(name, None)
    try:
        setup.unpack()
        with exclusive(setup):
            if setup.main("install") != 0:
                raise Stop("本机双通道 MCP 自检未通过，未连接隧道。")
            with tempfile.TemporaryDirectory(dir=setup.BASE) as work:
                health_file = Path(work) / "health-url"
                process = launch(setup, path, signature, health_file)
                try:
                    monitor(process, health_file)
                finally:
                    stop(process)
    except setup.Stop as exc:
        raise Stop(str(exc)) from None


if __name__ == "__main__":
    if os.name != "nt" or sys.version_info < (3, 10):
        sys.exit("Windows and Python 3.10+ required.")
    try:
        main()
    except Stop as exc:
        sys.exit(str(exc))
    except (KeyboardInterrupt, EOFError):
        sys.exit("已停止本次连接。接收端可在各自窗口中按 Ctrl+C 停止。")
    except Exception as exc:
        sys.exit("未完成连接，请检查本机环境。错误类型 " + type(exc).__name__)
