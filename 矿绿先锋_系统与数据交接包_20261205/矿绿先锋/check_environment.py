from pathlib import Path
import hashlib,json,platform,sys
ROOT=Path(__file__).resolve().parent
try:
 import numpy,rasterio,scipy,sqlite3
 print('Python:',sys.version.split()[0],platform.machine())
 print('numpy:',numpy.__version__,'rasterio:',rasterio.__version__,'scipy:',scipy.__version__)
 files=list((ROOT/'data/raw/crops').glob('*.tif'))
 assert len(files)==82,f'应有82景影像，当前为{len(files)}景'
 for f in files:
  meta=json.loads(f.with_suffix('.json').read_text(encoding='utf-8'))
  assert hashlib.sha256(f.read_bytes()).hexdigest()==meta['crop_sha256'],f.name+' 校验失败'
 with rasterio.open(files[0]) as ds:print('栅格读取:',ds.width,ds.height,ds.count,'波段')
 assert (ROOT/'web/assets/terrain.json').exists()
 print('检查通过：运行环境、82景影像及地图资源齐全。')
except Exception as e:
 print('检查未通过：',e);sys.exit(1)
