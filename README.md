# Symmetry-Constrained and Physics-Informed Agent for Topological Materials

**对称性约束与物理反馈驱动的拓扑材料搜索智能体**（[report.html](report.html)）

[input.json](input.json) 是本次提交的生成坐标文件。它是一个 JSON 数组，按生成顺序保存 1,000 个有效结构，每项采用 `pymatgen.core.structure.Structure.as_dict()` 格式。新实验默认将同格式的坐标写入 `runs/stage_a_YYYYmmdd_HHMMSS/input.json`。

- [result.json](result.json) 汇总本次生成和终评结果。
- [evidence/relaxation/results.json](evidence/relaxation/results.json) 是未修改的公开 V5 评估器原始输出。
- [candidates_summary.csv](candidates_summary.csv) 提供逐结构明细，可按编号关联[弛豫末态 CIF](evidence/relaxation/final_cifs/)、[原胞与惯用胞双表示结果](evidence/topology/dual_cells.json)和[逐结构物理检查](evidence/experiments/rep10_candidate_audit.json)。

公开 V5 普通 S.U.N. 命中 688 个。本项目独立计算的严格拓扑 S.U.N. 命中 655 个（375 个 TSM、280 个 TI/TCI）。其中 287 个通过高置信拓扑筛选，106 个在原胞与惯用胞双表示下均判为 TI/TCI。

打开[离线报告](report.html)可筛选候选、查看归档实验记录与各层物理筛选计数。[方法与复现](docs/methods.md)给出阈值与计数口径。

## 运行

```sh
bash generate.sh --help
bash generate.sh
bash generate.sh --verify
bash generate.sh --setup
bash generate.sh --check-env
bash generate.sh --API setup
bash generate.sh --smoke-test --run-dir /tmp/crystal-smoke
bash generate.sh --run --run-dir /tmp/crystal-live
bash generate.sh --resume /tmp/crystal-live
bash generate.sh --evaluate input.json
```

本包直接支持 Debian、Ubuntu 和 macOS。Windows 请在 WSL2 的 Ubuntu 或 Debian 中运行。全量 MP 相图重评建议预留至少 12 GB 可用内存。

无参数执行 `bash generate.sh` 时，脚本先读取环境变量和本地 API 配置。服务地址、模型和凭据齐全时开始生成，默认目标为 1,000 个有效结构。配置不全时显示归档坐标位置与使用说明后正常退出。显式执行 `--run` 需要三项配置齐全。

可用 `--run-dir` 指定新目录，或用 `OUTPUT_DIR` 指定默认父目录。物理结算完成后会打印生成的 `input.json` 路径和评估计数。`--output PATH`（`OUTPUT_JSON`）可另存一份相同的 JSON，请选择新的文件路径。包根目录的 `input.json` 是本次归档提交。

| 参数 | 环境变量 | 输入与默认值 |
| --- | --- | --- |
| `--seeds PATH` | `SEED_PATH` | 默认使用包内 400 个种子。外部 CSV 需含 `structure` 列，可附 `mbid` 或 `id` 及 `e_hull_distance`。JSON 支持结构数组、带 `id` 和 `structure` 的记录数组，以及含 `seeds` 数组的对象。 |
| `--reference PATH` | `DATASET_PATH` | 生成、离线冒烟测试和 `--evaluate` 共用的新颖性参考库。可传含 `structure` 列的 CSV 或结构 JSON 数组。默认使用公开的 5,000 条参考结构。 |
| `--target-exports N` | `TARGET_EXPORTS` | 正式生成的目标有效结构数，默认 1,000。离线冒烟测试固定为 2。请求、时间及其他预算仍适用。 |

例如，`bash generate.sh --run --seeds seeds.json --reference reference.csv --target-exports 20 --output generated.json` 会使用指定种子与参考库。外部种子须为 62 元素域内的三维周期有序结构，且至少有一个可替位轨道。加载时报告可用数。若候选在物理预筛中全部淘汰，运行会以非零状态退出，`result.json` 记录实际生成数和停止原因。命令行参数优先于同名用途的环境变量。恢复时使用 `--resume` 和原运行目录。

归档运行使用 8 路并行排序和 4 个常驻物理计算进程，实际发起 482 次排序请求，消耗 565,003 tokens。总墙钟用时 35.3 分钟，已包含终评的 589.15 秒。默认运行预算上限为 36,000 秒（10 小时）、900 次请求和 800 万 tokens。

首次安装需要网络，推荐 Python 3.11 或 3.12。已安装 uv 时，脚本优先使用系统的 3.11 或 3.12，其他情况由 uv 选择 3.12。无 uv 时需已有 Python 3.11 或更高版本及 venv。可通过 `PYTHON_BIN` 指定解释器。若此前安装失败并留下了 3.13 环境，先将包内的 `.venv` 移至备份目录，再重新安装。

用 `--verify` 离线核对提交包。`--setup` 创建或复用包内的 `.venv`、安装依赖并从三个公开源下载资源。公开 V5 评估代码 `matllmsearch_evaluator`、拓扑分类代码 `xbert_topology_screening`、MP 相图与模型权重均使用上游原文件。脚本按[资源清单](runtime/resources/manifest.json)逐一校验 21 个文件的 SHA-256。已有科学环境时可单独运行 `bash generate.sh --setup-resources`。三个下载源均无需密钥，已匹配的文件会跳过。Linux 缺少系统 venv 支持时可使用已安装的 uv，也可安装对应版本的 python3-venv。

科学计算默认在可用 CUDA 上执行，macOS 或无 CUDA 时使用 CPU。可用 `DEVICE=cpu` 或 `DEVICE=cuda` 明确选择。GPU 模式需要驱动及支持该设备的 PyTorch 安装。校验与 HTML 阅读均可离线。科学计算需要已安装的运行环境、权重与上游参考库。用 `C4_PYTHON` 指定 Python，用 `C4_RESOURCE_ROOT` 指定已安装且哈希匹配的科学资源。离线冒烟测试按确定性规则选择动作编号。

正式运行前，可通过 `bash generate.sh --API setup`（别名 `--setup-api`）交互式配置并保存本地 `.api.env`（`0600` 权限且已加入 `.gitignore`，支持 `--show`、`--test`、`--clear`、`--from-env`），或直接设置 `API_BASE_URL`（服务地址）、`MODEL`（模型标识）和 `API_KEY`（凭据）。环境变量优先级高于 `.api.env`。新实验支持任意兼容服务地址、模型与外部种子及参考库。断点恢复时程序核对同一运行目录的服务配置与输入一致性。

## 接口协议与运行限制

- **API 协议要求**：须兼容 Responses 接口（Bearer 鉴权、`POST <API_BASE_URL>/responses`、严格 `text.format` `json_schema`、`reasoning.effort="medium"`、`store=false`，正式请求 `max_output_tokens=8192`）；返回须为 HTTP 200、`status="completed"`，在 `output` 文本中返回合法不重复动作编号、模型名匹配（允许日期后缀），且 `usage` 中非负整数 `input_tokens`、`output_tokens` 之和等于 `total_tokens`。仅支持 `/chat/completions` 的服务不能直接接入。手动导出环境变量时请填写基础地址（如 `https://host/v1`），勿重复拼接 `/responses`。`--API setup --test` 仅作轻量探测（`max_output_tokens=1024`，不校验 `usage` 加和），正式运行须满足完整响应格式。
- **外部输入与物理边界**：CSV 解析采用 Python 默认单字段长度上限（131,072 字符），超大晶胞序列化后若超限请改用结构 JSON 数组输入。外部参考 CSV 仅以 `mbid` 作匹配标识（缺失时按行号记），且外部参考仅替换新颖性数据库，热力学凸包仍相对 154,718 条 MP 参考相计算。62 元素域排除 Cr、Mn 及 Ce–Yb 等 12 种镧系元素；受物理预筛、预算和每匿名骨架最多 5 个结构的上限约束，过小的种子集不保证产出 1,000 个有效结构。
- **环境与并发资源**：即使使用外部参考库，运行前仍会核验通过 `--setup` 安装的全部 21 个公开科学资源（首次部署需联网）。搜索期通过 `Popen` 启动 4 个独立常驻物理进程，各自加载 CHGNet、拓扑模型与参考库，不会按显存自动降并发（单进程初始化上限 180 秒、单任务上限 150 秒；物理结算的末态磁矩复核固定在 CPU 上运行）。12 GB 内存为全量相图重评建议值，实际需求随参考库与结构规模变化。

[终版物理汇总](evidence/experiments/rep10_physics.json)给出联合凸包、末态磁矩与能量上移敏感性检查（+24.5 meV/atom）的逐层计数。
