# TopoMatAgent

TopoMatAgent 在晶体对称性约束下枚举元素替位，用弛豫、稳定性和拓扑分类结果筛选候选材料。

## 核心结果

| 归档实验指标 | 结果 |
| --- | --- |
| 公开 V5 普通 S.U.N. | 688 / 1,000 个有效结构 |
| 项目严格拓扑 S.U.N. | 655 个，其中 375 个拓扑半金属（TSM），280 个拓扑绝缘体或拓扑晶体绝缘体（TI/TCI） |
| 严格命中中的高置信拓扑候选 | 287 个，其中 106 个在原胞和惯用胞下均判为 TI/TCI |
| 严格命中中位于联合凸包且末态最大位点磁矩 < 0.10 μB | 536 个配方 |
| 归档运行（含终评） | 墙钟 35.3 分钟，482 次排序请求，565,003 tokens |

## 报告与文件

| 入口 | 用途 |
| --- | --- |
| [离线报告](report.html) | 在本地用浏览器打开，筛选候选并查看各层物理筛选计数 |
| [input.json](input.json) | 按生成顺序保存的 1,000 个晶体结构，可直接用于重评 |
| [result.json](result.json) · [物理汇总](evidence/experiments/rep10_physics.json) | 核对命中数、运行开销、联合凸包与能量偏移敏感性 |
| [candidates_summary.csv](candidates_summary.csv) · [evidence/](evidence/) | 按候选编号从明细表查找末态 CIF、双表示分类和物理检查记录 |
| [方法与计数口径](docs/methods.md) · [运行指南](docs/usage.md) | 查阅筛选阈值与复算范围，或配置环境、使用外部输入和恢复运行 |

## 快速开始

在仓库根目录执行。支持 Debian、Ubuntu 和 macOS，Windows 可用 WSL2 中的 Ubuntu 或 Debian。推荐 Python 3.11 或 3.12，全量相图重评建议预留至少 12 GB 可用内存。

| 任务 | 命令 |
| --- | --- |
| 离线核验归档（仅需 Python 标准库） | `bash generate.sh --verify` |
| 安装科学环境和资源（首次需联网） | `bash generate.sh --setup` |
| 安装后离线试跑 2 个结构 | `bash generate.sh --smoke-test` |
| 安装后重评归档坐标 | `bash generate.sh --evaluate input.json` |
| 配置正式生成所用的 API | `bash generate.sh --API setup` |
| 开始正式生成（默认目标 1,000 个结构） | `bash generate.sh --run` |
