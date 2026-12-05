"""Start/stop the local workbench without changing PowerShell execution policy."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent
URL = 'http://127.0.0.1:8765'
STATE = ROOT / 'state'
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def running():
    try:
        with OPENER.open(URL + '/api/snapshot', timeout=2) as reply:
            return json.load(reply).get('app') == '矿安哨兵运行中心'
    except (OSError, ValueError):
        return False


def start(no_browser=False):
    if not running():
        STATE.mkdir(exist_ok=True)
        with (STATE / 'server.log').open('ab') as out, (STATE / 'server_error.log').open('ab') as err:
            process = subprocess.Popen(
                [sys.executable, '-X', 'utf8', str(ROOT / 'server.py')],
                cwd=ROOT, stdout=out, stderr=err, stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        (STATE / 'server.pid').write_text(str(process.pid), encoding='ascii')
        for _ in range(40):
            if process.poll() is not None:
                raise RuntimeError('服务启动失败，请查看 state/server_error.log。')
            if running():
                break
            time.sleep(.25)
        else:
            raise RuntimeError('服务尚未就绪，请查看 state/server_error.log。')
    if not no_browser:
        webbrowser.open(URL + '/#overview')
    print(URL + '/#overview')


def stop():
    pid_file = STATE / 'server.pid'
    if not pid_file.exists():
        print('本目录没有已记录的服务进程。')
        return
    pid = int(pid_file.read_text(encoding='utf-8-sig').strip())
    if os.name != 'nt':
        raise RuntimeError('此停止入口用于 Windows。其他系统请结束对应服务进程。')
    # Read-only identity query. No script execution policy is modified.
    command = ("[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); Get-CimInstance Win32_Process -Filter 'ProcessId=" + str(pid)
               + "' | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress")
    reply = subprocess.run(['powershell.exe', '-NoProfile', '-Command', command],
                           capture_output=True, text=True, encoding='utf-8', errors='replace',
                           timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if reply.returncode:
        raise RuntimeError('无法核对服务进程，已保留当前进程。')
    if not reply.stdout.strip():
        print('原工作台进程已退出。')
        return
    process = json.loads(reply.stdout)
    expected = str(ROOT / 'server.py').replace('\\', '/').casefold()
    actual = (process.get('CommandLine') or '').replace('\\', '/').casefold()
    if process.get('ProcessId') != pid or expected not in actual:
        raise RuntimeError('进程与本目录的服务不匹配，已保留当前进程。')
    with OPENER.open(URL + '/api/snapshot', timeout=2) as response:
        state = json.load(response)
    if any(job['status'] in ('queued', 'running') for job in state.get('jobs', [])):
        raise RuntimeError('当前作业尚未结束，请完成后再停止服务。')
    os.kill(pid, signal.SIGTERM)
    print('工作台已停止。')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--stop', action='store_true')
    parser.add_argument('--no-browser', '-NoBrowser', action='store_true')
    args = parser.parse_args()
    try:
        stop() if args.stop else start(args.no_browser)
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
