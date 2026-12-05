# Data profile: D:\WPSDrive\1635090553\WPS企业云盘\清华大学\我的企业文档\科研\辽望杯\output\矿安哨兵研究与案例_20261126\案例包\runs\20261127_132916_9a996e\predictions.csv

**Shape:** 192 rows × 16 cols

## Columns

| Column | Type | n | missing | summary |
|---|---|---|---|---|
| `cell_id` | unknown | 192 | 0 |  |
| `origin` | unknown | 192 | 0 |  |
| `target_start` | unknown | 192 | 0 |  |
| `target_end` | unknown | 192 | 0 |  |
| `horizon_days` | ordinal | 192 | 0 | 2 levels: 15(96), 30(96); min_group_n=96 |
| `method` | unknown | 192 | 0 |  |
| `prediction` | continuous | 192 | 0 | mean=0.33, sd=0.261, range=[0.019, 0.757], skew=0.18 (approximately symmetric) |
| `q10` | continuous | 192 | 0 | mean=0.261, sd=0.257, range=[-0.116, 0.683], skew=0.17 (approximately symmetric) |
| `q90` | continuous | 192 | 0 | mean=0.398, sd=0.268, range=[0.0368, 0.893], skew=0.16 (approximately symmetric) |
| `actual` | continuous | 126 | 66 (34%) | mean=0.313, sd=0.266, range=[0.019, 0.757], skew=0.28 (approximately symmetric) |
| `latest_age_days` | ordinal | 192 | 0 | 6 levels: 3(96), 13(30), 8(30), 18(18), 1(12) +1 more; min_group_n=6 |
| `truth_scenes` | unknown | 192 | 0 |  |
| `target_scene_count` | ordinal | 192 | 0 | 5 levels: 1(84), 0(66), 2(18), 4(12), 3(12); min_group_n=12 |
| `history_observed_bins` | continuous | 192 | 0 | mean=30.8, sd=5.73, range=[20, 41], skew=-0.15 (approximately symmetric) |
| `history_total_bins` | continuous | 192 | 0 | mean=101, sd=13, range=[82, 115], skew=-0.43 (approximately symmetric) |
| `input_fill_fraction` | continuous | 192 | 0 | mean=0.694, sd=0.0413, range=[0.643, 0.825], skew=1.73 (highly skewed); outliers=12 (IQR) |

## Group structure
- Grouped by: `method`, `horizon_days`
- Number of groups: 6
- Group size: min=32, median=32, max=32

## Correlations (Pearson, sorted by |r|)
- `prediction` ↔ `q90` : r = 0.991 (very strong)
- `prediction` ↔ `q10` : r = 0.989 (very strong)
- `prediction` ↔ `actual` : r = 0.964 (very strong)
- `q90` ↔ `actual` : r = 0.961 (very strong)
- `q10` ↔ `q90` : r = 0.961 (very strong)
- `q10` ↔ `actual` : r = 0.947 (very strong)
- `history_observed_bins` ↔ `history_total_bins` : r = 0.890 (very strong)
- `prediction` ↔ `input_fill_fraction` : r = -0.879 (very strong)
- `q90` ↔ `input_fill_fraction` : r = -0.874 (very strong)
- `q10` ↔ `input_fill_fraction` : r = -0.867 (very strong)
- ... +11 more pairs

## Warnings
- 列 'actual' 缺失率 34% — 画图前考虑是否填补、剔除、或在图注中交代。
- 列 'latest_age_days' 至少有一个类别 n<10 — 小样本必须展示原始数据点，不要只画均值柱状图。

## Chart suggestions (preliminary)
- 分类 vs 连续，样本量充足 → 箱线图 / 小提琴图，或带误差棒的柱状图（误差棒说明 SD/SEM/CI）
- ≥3 个连续变量 → 相关性热力图（['prediction', 'q10', 'q90', 'actual', 'history_observed_bins']）或 pairplot 散点矩阵
- 分类维度组合数 = 60（horizon_days, latest_age_days, target_scene_count 全交叉），**一张图塞不下**——建议按某一维拆成多面板，或选择子集。
- input_fill_fraction 高度偏态（skew=1.73）→ 考虑对数变换或小提琴图代替均值柱图

> 这是基于数据形态的**初步建议**。最终图型选择必须结合**论证目标**（你想说什么）—— 详见 `references/chart_selection.md`。