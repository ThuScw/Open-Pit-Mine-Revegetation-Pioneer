"""Portable local launcher. No installed Python or Codex required."""
import argparse,hashlib,json,os,signal,socket,subprocess,sys,time,urllib.request,webbrowser
import secrets
from urllib.error import HTTPError
from pathlib import Path
from version import VERSION

ROOT=Path(__file__).resolve().parent
OPENER=urllib.request.build_opener(urllib.request.ProxyHandler({}))

def snapshot(port):
 try:
  with OPENER.open(f'http://127.0.0.1:{port}/api/snapshot',timeout=2) as r:return json.load(r)
 except (OSError,ValueError):return {}

def own(snapshot,state):
 return snapshot.get('instance_id')==hashlib.sha256(str(state.resolve()).encode('utf-8')).hexdigest()[:20]

def start(state,preferred,no_browser):
 state.mkdir(exist_ok=True)
 record=state/'service.json'
 saved=json.loads(record.read_text(encoding='utf-8')) if record.exists() else {}
 port=saved.get('port',preferred)
 running=snapshot(port)
 if own(running,state) and running.get('version')!=VERSION and record.exists():
  stop(state)
  running={}
 if not own(running,state) or running.get('version')!=VERSION:
  for port in range(preferred,preferred+40):
   candidate=snapshot(port)
   if own(candidate,state) and candidate.get('version')==VERSION:break
   probe=socket.socket()
   try:
    probe.bind(('127.0.0.1',port))
   except OSError:
    continue
   finally:probe.close()
   stop_key=secrets.token_hex(32)
   with (state/'server.log').open('ab') as out,(state/'server_error.log').open('ab') as err:
    p=subprocess.Popen([sys.executable,'-X','utf8',str(ROOT/'server.py'),'--port',str(port),'--state',str(state)],cwd=ROOT,stdin=subprocess.DEVNULL,stdout=out,stderr=err,env={**os.environ,'MINEGREEN_STOP_KEY':stop_key},creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
   for _ in range(60):
    if p.poll() is not None:break
    if own(snapshot(port),state):
     record.write_text(json.dumps({'pid':p.pid,'port':port,'stop_key':stop_key}),encoding='utf-8')
     break
    time.sleep(.25)
   else:raise RuntimeError('启动超时，请查看 '+str(state/'server_error.log'))
   if own(snapshot(port),state):break
   if p.poll() is not None:raise RuntimeError('服务启动失败，请查看 '+str(state/'server_error.log'))
  else:raise RuntimeError('没有可用的本机端口，请关闭重复启动的程序后重试。')
 url=f'http://127.0.0.1:{port}/'+('?demo=1#brief' if state.name=='state_presentation' else '#brief')
 (state/'当前访问地址.txt').write_text(url,encoding='utf-8')
 print('矿绿先锋已启动：'+url)
 if not no_browser:webbrowser.open(url)

def stop(state):
 record=state/'service.json'
 if not record.exists():print('本目录没有运行中的服务记录。');return
 saved=json.loads(record.read_text(encoding='utf-8'));pid=int(saved['pid']);port=int(saved['port'])
 snap=snapshot(port)
 if not own(snap,state):print('本目录的服务已停止。');return
 if any(j['status']=='running' for j in snap.get('jobs',[])):raise RuntimeError('影像分析正在进行，请完成后再停止。')
 if saved.get('stop_key'):
  request=urllib.request.Request(f'http://127.0.0.1:{port}/api/local/stop',method='POST',
                                headers={'X-Minegreen-Stop':saved['stop_key']})
  try:
   with OPENER.open(request,timeout=5) as response:json.load(response)
  except HTTPError as error:
   raise RuntimeError(json.load(error).get('error','服务停止请求失败')) from error
  for _ in range(30):
   if not own(snapshot(port),state):break
   time.sleep(.1)
  else:raise RuntimeError('服务正在停止，请稍后再试。')
  if record.exists() and json.loads(record.read_text(encoding='utf-8'))==saved:record.unlink()
  print('本目录的矿绿先锋服务已停止。')
  return
 command="[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); Get-CimInstance Win32_Process -Filter 'ProcessId="+str(pid)+"' | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"
 reply=subprocess.run(['powershell.exe','-NoProfile','-Command',command],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=20,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
 if reply.returncode or not reply.stdout.strip():raise RuntimeError('无法读取服务进程，请关闭对应的本机服务进程。')
 process=json.loads(reply.stdout)
 expected=str(ROOT/'server.py').replace('\\','/').casefold()
 if process.get('ProcessId')!=pid or expected not in (process.get('CommandLine') or '').replace('\\','/').casefold():raise RuntimeError('进程路径与本目录不匹配。')
 os.kill(pid,signal.SIGTERM)
 record.unlink(missing_ok=True)
 print('本目录的矿绿先锋服务已停止。')

if __name__=='__main__':
 parser=argparse.ArgumentParser()
 parser.add_argument('--demo',action='store_true');parser.add_argument('--stop',action='store_true');parser.add_argument('--no-browser',action='store_true');parser.add_argument('--port',type=int)
 args=parser.parse_args();state=ROOT/('state_presentation' if args.demo else 'state')
 try:stop(state) if args.stop else start(state,args.port or (8768 if args.demo else 8766),args.no_browser)
 except Exception as e:print(str(e),file=sys.stderr);sys.exit(1)
