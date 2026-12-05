# 矿安哨兵动态预测与巡查平台 · UI 0.4 / 服务 0.2

基于最新“动态预测与巡查平台”路径，融合数据质量、指标物理定义、统计基线、版本追溯与报告留档。公开影像进入系统后，形成指标、预测、巡查任务和追加回传记录。

## 直接启动

Windows 双击“启动工作台.cmd”。地址为 http://127.0.0.1:8765/ 。查看已有成果、三维矿坑和保存记录只需要 Python 标准库，已生成的模型结果可以离线浏览。启动脚本优先使用本机 Codex Python，其他电脑使用 PATH 中的 Python；建议 Python 3.12。

“停止工作台.cmd”调用停止脚本，只停止本目录启动并记录的服务进程。后台计算完成后再停止。

五个入口：
1. 运行总览：82景影像、5款模型、6个统计网格、真实DSM三维地形。
2. 动态预测：7/14/30/90/365天档位、G1/G2网格、时间窗口及分位区间。
3. 巡查任务：加入计划、回传记录、按状态筛选和导出。
4. 数据资产：影像搜索、观测导出、质量支持与来源链接。
5. 程序管理：五模型预测、完整分析、数据校验、日志与发布版本。

三维支持拖动、滚轮、方向键、俯视、重置和垂直比例；可切换蓝色地形与卫星纹理。总览中的网格标记、预测窗口和趋势图联动。纹理为2025-07-11 Sentinel-2真彩色；几何来自Copernicus GLO-30静态数字表面模型，2021发布版。来源年代、空间支持及哈希见data/terrain/provenance.json。

## 当前结果

公开案例范围为抚顺西露天矿一处固定样区：82景影像，492条网格记录，199条有效NDVI、142条有效水体统计。2025年30天窗口共有20个候选目标，14个可观测目标，来自8个起报日期。Chronos-2 MAE为0.0321，名义80%区间覆盖率为78.6%；季节谐波MAE为0.0449。详细口径与局限见完整版研究报告。

五模型都已在CPU上运行成功：Kalman、SARIMA、Chronos-2、TiRex-2、FlowState r1.1。Chronos-2复用15天网格的冻结回测；其余四款完成周频公开输入的功能实跑，尚无本案例独立精度回测。两套时间网格的输出不是五模型精度排名。

90天档位用13个周窗口覆盖至第91天；365天档位用53个周窗口覆盖至第371天。页面按请求天数选中所属原生窗口，详情保留真实起止日期。周频深度模型输入约79%—81%为仅据过去资料拟合的谐波补值。地表形变与温度图层保留独立接入状态；现场设备、飞行与现场结论由后续试点补齐。

## 文件结构

- data/raw：冻结STAC目录、82景样区裁剪、逐景来源及SHA-256。
- data/terrain：DSM派生栅格与三维来源记录。
- results：首次完整回测、预测、评价、任务及科研图件。
- results/model_suite：五模型输入、输出、日志、权重版本与62项实际发布检查记录。
- verification：浏览器截图、验收记录及反馈导出。
- runs：管理台创建的新计算版本。
- state/workbench.sqlite3：本机任务、反馈、作业与审计。截图中的“流程测试”是软件验收记录。
- web：无外部前端依赖的HTML/CSS/JavaScript及本地地形资源。

三维与指标由公开数据计算，未使用生成图替代观测。

## 重新计算与迁移

已有成果浏览不需要下列模型依赖。重新计算时，创建任务专用环境，不修改系统Python。

主环境：
~~~powershell
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements.txt
./.venv/Scripts/python.exe -X utf8 download_model.py
./.venv/Scripts/python.exe -X utf8 download_additional_models.py
~~~

FlowState使用独立环境，匹配IBM包对torch版本的要求：
~~~powershell
python -m venv .venv-flowstate
./.venv-flowstate/Scripts/python.exe -m pip install -r requirements-flowstate.txt
$env:MINEGUARD_FLOWSTATE_PYTHON = (Resolve-Path './.venv-flowstate/Scripts/python.exe').Path
$env:MINEGUARD_MODEL = (Resolve-Path './models/chronos-2').Path
$env:MINEGUARD_CHRONOS2_MODEL = $env:MINEGUARD_MODEL
$env:MINEGUARD_TIREX2_MODEL = (Resolve-Path './models/tirex-2').Path
$env:MINEGUARD_FLOWSTATE_MODEL = (Resolve-Path './models/flowstate-r1.1').Path
./.venv/Scripts/python.exe -X utf8 run_model_suite.py
./.venv/Scripts/python.exe -X utf8 verify_models.py
~~~

本工作区已经安装任务专用环境和三个冻结模型，程序会自动识别tmp中的目录。权重约882MB，不重复放入案例压缩包；下载脚本固定提交与SHA-256。模型许可证及引用请保留官方文件与研究报告说明。

完整光学分析：
~~~powershell
./.venv/Scripts/python.exe -X utf8 verify_case.py
./.venv/Scripts/python.exe -X utf8 analyze.py
./.venv/Scripts/python.exe -X utf8 test_system.py
~~~

analyze.py默认在已有首次结果时写入runs/manual_时间。管理台分析成功且结果完整后才切换当前版本。模型套件独立关联tasks.json哈希，基础发布改变时需重新运行五模型，避免混用版本。命令行run_model_suite.py默认更新results/model_suite，需保留既有结果时设置MINEGUARD_RESULTS为新的目录。

## 数据与评价口径

NDVI统计SCL=4/5，网格有效陆地覆盖至少85%；水体候选允许SCL=6，整体有效覆盖至少95%。Chronos采用固定15天分箱，30天档对应[起报+15天,起报+30天)的观测窗口统计。2024校准基线区间，2025为本地留出评价。采用当前归档与后发布模型，属于事后历史回放。缺测目标不插补成评价真值。网格相邻、起报日期相关，14条目标不等同于14个独立矿区实验。

流程测试与现场记录分别存储。现场记录需记录人和证据编号，保存后进入待复核。引用路径不会自动上传或读取照片。

## 本地API与程序管理

GET /api/snapshot、/api/models、/api/datasets、/api/cells、/api/observability、/api/audit、/api/feedback、/api/map。
POST /api/jobs 接受verify、analyze、models；POST /api/tasks/{id}接受plan、feedback。写入使用同源/api/session取得的X-MineGuard-Token。
服务监听127.0.0.1，适用于单机工作空间。生产级多人权限、外部系统联调与远程调度详见报告中的后续建设范围。

UI采用awesome-design-md的Linear规范并按工业运行场景调整，详见UI设计说明.md。

