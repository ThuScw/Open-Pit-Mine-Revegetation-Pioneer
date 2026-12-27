"""Install checked, pinned local model files in the ignored application runtime."""
from pathlib import Path
import hashlib
import io
import os
import shutil
import ssl
import zipfile
from urllib.request import urlopen
import certifi

OUT = Path(__file__).resolve().parents[1]/'runtime/local-llm'
BASE = 'https://github.com/ggml-org/llama.cpp/releases/download/b13718/llama-b13718-bin-win-cpu-'
RELEASES = {'arm64':'6497a5d62c2417701ce5d7ec1080df771ca4f9cb6acee4f2d6c2785d67832ed9',
            'x64':'ca89c205048e38ec40f2408b8b9d1b5092db20c12e1ad4c71596c2c6f96a5c78'}
WEIGHTS = 'https://huggingface.co/Qwen/Qwen3-1.7B-GGUF/resolve/90862c4b9d2787eaed51d12237eafdfe7c5f6077/Qwen3-1.7B-Q8_0.gguf'
CHECKSUM = '061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a'


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def main():
    tls=ssl.create_default_context()
    tls.load_verify_locations(certifi.where())
    arch=(os.environ.get('PROCESSOR_ARCHITEW6432') or os.environ.get('PROCESSOR_ARCHITECTURE','')).lower()
    if arch=='amd64':
        arch='x64'
    if arch not in RELEASES:
        raise ValueError('请选择 Windows x64 或 ARM64 环境')
    OUT.mkdir(exist_ok=True,parents=True)
    with urlopen(BASE+arch+'.zip',timeout=120,context=tls) as r:
        package=r.read()
    if hashlib.sha256(package).hexdigest()!=RELEASES[arch]:
        raise ValueError('llama.cpp 下载校验失败')
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        for name in z.namelist():
            if name.endswith(('.dll','llama-server.exe')) or 'LICENSE' in name:
                (OUT/Path(name).name).write_bytes(z.read(name))
    weights=OUT/'qwen3.gguf'
    if not weights.is_file() or digest(weights)!=CHECKSUM:
        tmp=OUT/'qwen3.gguf.part'
        with urlopen(WEIGHTS,timeout=120,context=tls) as r,tmp.open('wb') as f:
            shutil.copyfileobj(r,f,1024*1024)
        if digest(tmp)!=CHECKSUM:
            raise ValueError('Qwen3 权重校验失败')
        tmp.replace(weights)
    print('本机模型已安装',arch)


if __name__=='__main__':
    main()
