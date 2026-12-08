"""Check the portable runtime and the local observation inventory."""
from pathlib import Path
import platform
import sys

ROOT = Path(__file__).resolve().parent


def main():
    import numpy
    import rasterio
    import scipy
    from verify_v2 import check_sources

    print(f'Python {sys.version.split()[0]} ({platform.machine()})')
    print(f'NumPy {numpy.__version__}, rasterio {rasterio.__version__}, SciPy {scipy.__version__}')
    archive, imported, counts = check_sources(ROOT)
    for file in ('web/assets/terrain.json', 'web/greening.js', 'web/greening.css',
                 'web/xilutian.js', 'web/xilutian.css', 'data/xilutian21/assessment.json',
                 'data/xilutian21/fcover/comparison.json', 'data/xilutian21/design_zones.geojson',
                 'runtime/runtime_manifest.json', 'assessment_report.py','web/brief.js',
                 'web/engineering23.js','web/inspection23.js','web/remote23.js',
                 'data/engineering23/public.json','data/inspection23/catalog.json','data/remote23/dsm.tif'):
        if not (ROOT / file).is_file():
            raise ValueError(f'缺少运行资源 {file}')
    with rasterio.open(next((ROOT / 'data/raw/crops').glob('*.tif'))) as raster:
        print(f'归档栅格读取成功，宽 {raster.width}、高 {raster.height}、{raster.count} 个波段')
    print(f'校验通过。归档 {len(archive)} 景，新增 {len(imported)} 景，分产品计数 {counts}')
    print('分区产品与政府评估入口已就绪。双击“验证矿绿先锋2.2.cmd”复核原生影像、斑块和简报。')


if __name__ == '__main__':
    try:
        main()
    except (ImportError, OSError, ValueError, KeyError) as error:
        sys.exit(f'检查未通过。{error}')
