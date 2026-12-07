# 第三方运行环境与数据

本包包含 Python 3.12.10 Windows x86-64 embeddable distribution，来源为 Python Software Foundation 官方发行文件：
https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip

Python 许可保留在 `runtime/python/LICENSE.txt`。版本、下载地址与文件哈希记录在 `runtime/runtime_manifest.json`。

NumPy、SciPy、Rasterio、affine、attrs、certifi、click、colorama、pyparsing、packaging 的版本见 `requirements.txt`。各组件的原始许可证和元数据保留在 `runtime/site-packages` 对应包及 `.dist-info` 目录中，二进制依赖保留在对应 `.libs` 目录中。Rasterio 所用 GDAL/PROJ 等第三方内容按其随附许可文件使用。

卫星数据来自 Copernicus Sentinel-2 L2A 公共数据，所用文件为归档裁剪数据，逐景原始地址、反射率参数和校验值见 `data/raw/crops/*.json`：
https://registry.opendata.aws/sentinel-2-l2a-cogs/

高程来自 Copernicus DEM GLO-30，来源与处理记录见 `data/terrain_provenance.json`：
https://registry.opendata.aws/copernicus-dem/

2.0 新增裁片含经处理的 Copernicus Sentinel 数据（2018、2019、2020、2026），以及 NASA HLS v2 L30 和 S30（2023–2025）。每一景元数据保留产品标识、目录、传感器、时间、波段归属和访问来源。

[Copernicus 数据空间](https://dataspace.copernicus.eu/) · [NASA HLS](https://hls.gsfc.nasa.gov/data-products/) · [HLS v2 镜像目录](https://planetarycomputer.microsoft.com/dataset/group/hls2)

项目标志由项目团队提供；清华大学校徽与校名图片来源记录保留在 `web/assets/brand` 中。

## 2.1 西露天矿专题

2021、2025 年春夏秋的局部影像包含经裁剪处理的 Copernicus Sentinel-2 数据，逐波段原始地址、比例尺、偏移与校验值随各景保存。ESA WorldCover 2021 v200（© ESA WorldCover project 2021，基于 Sentinel-1/2）以 CC BY 4.0 提供。WRI 与 Meta 的全球高分辨率冠层高度 v1 同以 CC BY 4.0 提供。本项目裁剪了两份地图，并从高度估计计算 10 米网格均高及高冠层比例，保存了出处与派生方法。[ESA WorldCover](https://esa-worldcover.org/en/data-access) · [WRI / Meta 产品登记](https://registry.opendata.aws/dataforgood-fb-forests/) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
