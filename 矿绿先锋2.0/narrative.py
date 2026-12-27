"""Opt-in, evidence-bound briefing prose. No model has access to the HTML renderer."""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
import os
import re
import socket
import subprocess
import threading
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, Request, ProxyHandler, HTTPRedirectHandler

ROOT = Path(__file__).resolve().parent
LOCAL = ROOT/'runtime/local-llm'
MODEL = 'Qwen3-1.7B-Q8_0'
LOCK = threading.Lock()
VERSION = 5


class Direct(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def config():
    external = os.getenv('MINEGREEN_LLM_BASE_URL','').strip().rstrip('/')
    if external:
        url = urlsplit(external)
        loopback = url.hostname in ('localhost','127.0.0.1','::1')
        if not url.hostname or url.username or url.password or url.query or url.fragment or not (
                url.scheme=='https' or (loopback and url.scheme=='http')):
            raise ValueError('解读服务连接异常，请检查服务地址和安全连接。')
        model = os.getenv('MINEGREEN_LLM_MODEL','').strip()
        if not model:
            raise ValueError('请先选择用于生成简报的模型。')
        return external,model,'本机 API' if loopback else '外部 API'
    return '',MODEL,'本机推理'


@contextmanager
def service(url, model):
    if url:
        yield url,os.getenv('MINEGREEN_LLM_API_KEY','')
        return
    binary, weights = LOCAL/'llama-server.exe', LOCAL/'qwen3.gguf'
    if not binary.exists() or not weights.exists():
        raise ValueError('请先安装本机简报模型。')
    with socket.socket() as probe:
        probe.bind(('127.0.0.1',0))
        port = str(probe.getsockname()[1])
    base = 'http://127.0.0.1:'+port
    command = [str(binary),'-m',str(weights),'--host','127.0.0.1','--port',port,'-a',model,
               '-c','2048','-t','3','-np','1','--jinja','--no-webui','--no-warmup']
    proc = subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
                            env={k:v for k,v in os.environ.items() if k not in ('MINEGREEN_LLM_API_KEY','EARTHDATA_TOKEN')})
    try:
        opener = build_opener(ProxyHandler({}),Direct())
        deadline = time.monotonic()+180
        while time.monotonic()<deadline:
            if proc.poll() is not None:
                raise RuntimeError('本机模型未能启动')
            try:
                with opener.open(base+'/health',timeout=2) as res:
                    if res.status==200:
                        break
            except OSError:
                pass
            time.sleep(.25)
        else:
            raise TimeoutError()
        yield base+'/v1',''
    finally:
        proc.terminate()
        try:
            proc.wait(6)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def facts(report):
    # Never send field notes, unit names, exact geometry, account data, or attachment paths.
    snap = ((report['optical'] or {}).get('methods',{}).get('snap') or {})
    delta = (snap.get('delta') or {}).get('mean')
    support = report['unit_inspection'] or report['inspection_period'] or {}
    direction = '无配对盖度' if delta is None else '均值上升' if delta>0 else '均值下降' if delta<0 else '均值持平'
    return {'分区':report['settings']['zone_id'],'范围':'监测单元' if report['settings']['unit_id'] else '参考分区',
            '基期':report['before'],'评估期':report['after'],'盖度判断':direction,
            '均值变化百分点':delta,'配对公顷':snap.get('common_ha'),'缺测公顷':snap.get('missing_ha'),
            '盛夏逐像元中位数复算变化':(report.get('seasonal') or {}).get('snap',{}).get('delta',{}).get('mean'),
            '增加区公顷':snap.get('gain_ha'),'减少区公顷':snap.get('loss_ha'),
            '减弱候选公顷':support.get('decrease_candidate_ha'),
            '同期样方记录数':len(report['field_observations']),'复核记录数':len(report['checks'])}


def infer(url,model,token,pack):
    direction = pack['盖度判断']
    priority = '减少区' if pack['减少区公顷'] and direction=='均值上升' else (
        '增加区' if pack['增加区公顷'] and direction=='均值下降' else '配对范围')
    system = ('为矿区现场人员写简报。以“'+direction+'，”开头，用一句话概括本期盖度变化或增减区域的分布。'
              '再用一句话建议怎样在'+priority+'布设样方或对比同期影像，写清要核实的内容。'
              '直接写结果与现场行动，省去来源落款、免责声明、技术实现和写作说明。每句不超过三十字，只用中文，禁用数字、显著、因果推论和长期趋势。')
    prompt = dict(pack)
    for k in ('基期','评估期'):
        dates = pack[k]
        if len(dates)>2:
            prompt[k]=[dates[0],dates[-1]]
    body = {'model':model,'temperature':.35,'max_tokens':124,
            'messages':[{'role':'system','content':system},{'role':'user','content':json.dumps(prompt,ensure_ascii=False)}]}
    local = urlsplit(url).hostname in ('localhost','127.0.0.1','::1')
    if local and model==MODEL:
        # Grammar anchors the measured direction and the inspection priority in the local completion.
        # Only factual interpretations supported by the current evidence can be selected.
        choices = []
        if pack['减少区公顷'] and pack['增加区公顷']:
            choices += ['局部增减并存','局部有增有减']
        if (pack['缺测公顷'] or 0) > pack['配对公顷']*.5:
            choices += ['缺测区需补充观测']
        seasonal=pack.get('盛夏逐像元中位数复算变化')
        if seasonal is not None and seasonal*pack['均值变化百分点']<0:
            choices = ['盛夏多景对照则呈相反方向']
        if seasonal is not None and seasonal*pack['均值变化百分点']>0:
            choices += ['盛夏多景对照也呈相同方向']
        if not pack['同期样方记录数']:
            choices += ['可结合样方复测核对变化']
        if abs(pack['均值变化百分点'])<1:
            choices += ['变化幅度较小']
        if not choices:
            choices.append('统计范围为共同观测区')
        grammar = ('root ::= "'+direction+'，" ('+' | '.join(json.dumps(v,ensure_ascii=False) for v in choices)
                   +') "。建议优先核查'+priority+'，" ("结合" | "通过" | "对照" | "现场" | "按" | "逐" | "复测") words "。"\n'
                   'words ::= [一-龥，、]{5,52}')
        body.update(chat_template_kwargs={'enable_thinking':False},seed=42,grammar=grammar)
    headers = {'Content-Type':'application/json'}
    if token:
        headers['Authorization']='Bearer '+token
    req = Request(url+'/chat/completions',data=json.dumps(body).encode(),headers=headers)
    opener = build_opener(ProxyHandler({}),Direct()) if local else build_opener(Direct())
    with opener.open(req,timeout=360 if local else 90) as response:
        return json.loads(response.read(65536))['choices'][0]['message']['content']


def validate(value,pack):
    if not isinstance(value,str):
        raise ValueError('模型未返回正文')
    text = value.strip().replace('\n','').replace(' ','')
    if (not 16<=len(text)<=180 or not text.startswith(pack['盖度判断']) or
        not re.fullmatch(r'[\u3400-\u9fff，。、；：]+',text) or
        re.search(r'百分|公顷|百分点|[零〇一二三四五六七八九十百千万亿两]+[成倍年亩米个]|达标|验收|导致|显著|证明|必然|已完成|成活|来源|因果|图表|树种|污染|治理效果|面积扩大|面积缩小|仅供|仅作|只供|仅用作|仅用于|供参考|以.{1,12}为准|不构成|免责声明|不代表|不能作为|不作为|不等同|不替代|不能替代|无法判断|证据局限|作为模型|程序生成|接口调用|开发者|项目组提供|特别声明|请注意|需要说明|需要指出',text) or
        '建议' not in text or not text.endswith('。')):
        raise ValueError('模型输出未通过正文约束')
    tail = text[len(pack['盖度判断']):]
    words = re.sub('一致|统一|同一|逐一|进一步|第一步|一般|两期|两景|两者|两年','',tail)
    if re.search('[零〇一二三四五六七八九十百千万亿两]',words):
        raise ValueError('正文不允许自行增加数值')
    if re.search('均值|全面|持续|明显|全部|均有|总量|或观测。|，。|、。|或。|及。',tail):
        raise ValueError('模型添加了未核实的趋势')
    if (('均值上升'==pack['盖度判断'] and re.search('(整体|总体|平均).{0,5}(下降|减少|降低)',tail)) or
        ('均值下降'==pack['盖度判断'] and re.search('(整体|总体|平均).{0,5}(上升|增加|提高)',tail))):
        raise ValueError('结论方向冲突')
    if not pack['减少区公顷'] and re.search('局部减少|减少区|下降区域|退化区',tail):
        raise ValueError('缺少减少区依据')
    if not pack['增加区公顷'] and re.search('局部增加|增加区|上升区域',tail):
        raise ValueError('缺少增加区依据')
    return text


def resolve(app,report,generate=False):
    pack = facts(report)
    try:
        url,model,channel = config()
    except ValueError as e:
        return {'status':'unavailable','message':str(e)}
    identity = [VERSION,model,url,report['settings'],report['mode'],pack,report['scope']['geometry'],
                report.get('coverage',{}).get('ledger_sha256'),
                [r.get('raster_sha256') for r in report['scene_evidence']],report['thresholds']]
    fingerprint = hashlib.sha256(json.dumps(identity,sort_keys=True,allow_nan=False).encode()).hexdigest()
    meta = {'model':model,'channel':channel,'fingerprint':fingerprint}
    if pack['均值变化百分点'] is None or not pack['配对公顷']:
        return dict(meta,status='unsupported',message='选择两期都有盖度观测的时段后，即可生成解读。')
    dest = app.state/'narratives'/(fingerprint+'.json')
    for file in (dest,app.root/'data/coverage/briefs'/(fingerprint+'.json')):
        if file.exists() and not generate:
            try:
                cached = json.loads(file.read_text(encoding='utf8'))
                if cached['fingerprint']==fingerprint:
                    return dict(meta,status='ready',text=validate(cached['text'],pack))
            except (OSError,KeyError,ValueError):
                pass
    if not generate:
        return dict(meta,status='idle')
    if not LOCK.acquire(blocking=False):
        return dict(meta,status='busy',message='另一个简报正在生成，请稍后再试。')
    try:
        with service(url,model) as (base,token):
            value = infer(base,model,token,pack)
            text = validate(value,pack)
        result = dict(meta,status='ready',text=text)
        dest.parent.mkdir(exist_ok=True,parents=True)
        tmp = dest.with_suffix('.part')
        tmp.write_text(json.dumps(result,ensure_ascii=False),encoding='utf8')
        tmp.replace(dest)
        return result
    except (OSError,RuntimeError,ValueError,TypeError,IndexError,KeyError) as e:
        message = '解读生成失败，请稍后重试。'
        if isinstance(e,ValueError):
            message = '解读与观测数据不符，请重新生成。'
        return dict(meta,status='failed',message=message)
    finally:
        LOCK.release()
