# Deep Research Agent

> 一个可观测、可评测、可恢复的深度研究 Agent：把开放问题拆成子问题，并行检索、逐条取证、自我反思补漏，输出**每句话都带出处**的报告。

**零依赖**（纯 Python 标准库），克隆下来就能跑；没有 API Key 也能用 mock 模式跑通全流程。

## 前置要求

- **Python 3.10+**（安装时务必勾选 `Add python.exe to PATH`）
- 不需要 `pip install` 任何包——整个项目只用标准库

验证环境：

```bash
python --version
```

> Windows 提示 `'python' 不是内部或外部命令`：说明没装或没加进 PATH。
> 注意 Microsoft Store 版 python 是个"应用执行别名"，`where python` 找得到但执行无效，
> 必须以 `python --version` 能打印出版本为准。

## 30 秒上手

**Windows 用户**：直接双击

| 文件 | 作用 |
|---|---|
| `start.bat` | 命令行跑一次（结果打在窗口里，不开网页） |
| `web.bat` | **网页界面**，自动打开 http://127.0.0.1:8765 |
| `share.bat` | 局域网共享，手机同一 WiFi 可访问 |

**命令行**：

```bash
# 1. 跑一遍 mock（不需要任何 Key）
python run.py --demo

# 2. 要真实效果，填两个 Key 后再跑
copy .env.example .env
python run.py "你的问题"
```

`.env` **只需要一个必填项**：

```
LLM_API_KEY=sk-xxx
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat
TAVILY_API_KEY=tvly-xxx        # 可选，留空自动退到 bing 免 Key 兜底
```

配好后先跑自检，别直接跑任务：

```bash
python run.py --doctor
```

## 它会输出什么

```
[12:01:03] planner   生成 4 个子问题
[12:01:04] search    并行 4 路检索
[12:01:09] fetch     抓取 11 篇，去重后 8 篇
[12:01:15] extract   抽取 34 条证据，全部通过"原文连续片段"校验
[12:01:16] reflect   缺口：缺少 2024 年前对比数据
[12:01:22] write     生成报告，23 处引用
[12:01:24] verify    3 条 claim 无支撑，已删除
──────────────────────────────
耗时 21.4s ｜ 9 次 LLM 调用 ｜ 38.2k tokens ｜ ¥0.18
```

## 架构

```
问题 → Planner（拆子问题）
        ↓
     Executor（并行：search → fetch → extract）
        ↓
     Evidence Store（去重 + 原文校验 + 打分）
        ↓
     Reflector（找缺口，最多补 2 轮，有硬预算）
        ↓
     Writer（只允许看证据，逐句标 [n]）
        ↓
     Verifier（删掉无支撑的句子）
        ↓
     带引用的报告
```

**两条不可退让的约束**（面试重点，见 `docs/design.md`）：

1. **证据必须是原文连续片段**——抽取时校验 `quote in source_text`，改写过的一律丢弃。
2. **Writer 只能看证据库，看不到原始网页**——引用因此天然可控，同时省 token。

## 文件地图（每个文件你都要能讲）

| 文件 | 职责 | 面试常问 |
|---|---|---|
| `src/graph.py` | 状态机、预算、轮次控制 | 怎么防死循环？ |
| `src/planner.py` | 问题拆解 + 结构化输出 | 格式不对怎么办？ |
| `src/executor.py` | 并行工具调用、重试、降级 | 工具失败怎么办？ |
| `src/evidence.py` | 去重、校验、打分 | 引用怎么保证不瞎编？ |
| `src/reflector.py` | 缺口判断 | 怎么知道查够了？ |
| `src/writer.py` | 带引用生成 | 幻觉怎么压？ |
| `src/verifier.py` | 引用校验 | 怎么量化效果？ |
| `src/trace.py` | 全链路 JSONL | 出问题怎么定位？ |
| `eval/run_eval.py` | 一键评测 | 指标怎么算的？ |

## 网页界面

**双击 `web.bat`** 就行，它会启动服务并自动打开浏览器。

或者手动：

```bash
python web.py      # → http://127.0.0.1:8765
```

> 服务器上跑（没有图形界面）时，加 `OPEN_BROWSER=0` 关掉自动开浏览器。

左边实时滚动执行过程（planner / search / fetch / extract / reflect / write / verify），
右边出带引用的报告，底部是轮次、证据、来源、token、成本、耗时。

零依赖实现：`http.server` + SSE，没用 Streamlit——因为要能讲清楚"流式是怎么推的"。

### 两档预算

| 档位 | 用法 | 耗时 | 证据 | 来源 |
|---|---|---|---|---|
| 快速（默认网页） | `Budget.fast()` | **~14s** | 18 条 | 6~8 个 |
| 标准 | `python run.py "..."` | ~25s | 27 条 | 10~12 个 |

快速档的四个旋钮：轮次 2、每问 2 条结果、单轮最多 8 篇、并发 8。
**速度是拿覆盖度换的**——演示用快速档，写报告用标准档。

把 49s 压到 14s 的关键不是调参数，是改了调度方式：原来按"子问题"串行处理，
现在按"页"统一调度，总耗时从 `子问题数 × 每页耗时` 变成 `最慢的一页`。

## 成本控制

一次问答约 **¥0.07**（快速档）/ ¥0.12（标准档）。两个开关：

**① 抽取走便宜模型**

抽取占全部调用的 7 成，但它只需要"照原文摘句子"。在 `.env` 里设：

```
EXTRACT_MODEL=某个更便宜的模型ID
PRICE_IN_EXTRACT=0.5      # 顺手把单价也改对，成本估算才准
PRICE_OUT_EXTRACT=2.0
```

留空则与大模型相同。

**② 每日限额**

```
DAILY_LIMIT=3.0           # 元；0 = 不限制但照常记账
```

超过就拒绝执行并提示改配置，账本在 `runs/spend.json`，按本机日期自动清零。
在任务边界上拦，不会把跑到一半的任务打断。

### 分享给别人用

默认只监听本机。要给别人用，设三个环境变量：

```powershell
$env:HOST="0.0.0.0"          # 允许局域网访问
$env:ACCESS_CODE="mycode"    # 访问码，防止别人白嫖你的 Key
$env:RATE_LIMIT="6"          # 每个 IP 每分钟最多 6 次
python web.py
```

启动后会打印分享链接：

```
本机访问：http://127.0.0.1:8765/?code=mycode
局域网访问：http://192.168.1.7:8765/?code=mycode   ← 发这个给别人
```

首次需要放行防火墙（**管理员** PowerShell）：

```powershell
New-NetFirewallRule -DisplayName "Research Agent" -Direction Inbound -LocalPort 8765 -Protocol TCP -Action Allow
```

**别省访问码。** 服务端没有账号体系，任何人拿到链接都能用你的 API Key 花钱。
日限额 `DAILY_LIMIT` 是最后一道闸。

## 跑评测

```bash
python eval/run_eval.py --dataset eval/golden.jsonl --out eval/results/r1.json
```

指标：`关键点覆盖率`、`证据条数`、`平均耗时`、`单题成本`。

> mock 模式只验证流程，**指标必须在真实 API 下跑**。

## 零成本跑通

不想充值也能跑，只要换一个「OpenAI 兼容 + 有免费额度」的模型，改 `.env` 三行即可，代码不动：

| 平台 | LLM_BASE_URL | 备注 |
|---|---|---|
| DeepSeek | `https://api.deepseek.com/v1` | 按量付费，单任务约 ¥0.1~0.3 |
| 智谱 GLM | `https://open.bigmodel.cn/api/paas/v4` | 有免费档模型 |
| 硅基流动 | `https://api.siliconflow.cn/v1` | 注册送初始额度 |

> 具体免费额度以各官网为准。注意：**结构化输出能力弱的模型会让 Planner 降级成单问题模式**，
> 这不是 bug，是降级策略在工作——跑 `--doctor` 能看到实际返回。

搜索侧最低成本是 Tavily 免费 1000 次/月（够跑 50~80 个任务），不需要信用卡。
**拿不到 Tavily 也能跑**：不填 `TAVILY_API_KEY`，搜索会自动退到 `cn.bing.com` 免 Key 兜底
（只有摘要，正文靠 `fetch_page` 二次抓取，约 2/3 站点可抓，知乎等反爬站点会失败）。
这是应急方案，结构一变就会失效，正式使用请配官方搜索 API。

## 路线图

- [x] D1 工具层 + trace
- [x] D2 Planner + 结构化输出
- [x] D3 Executor + Evidence Store
- [x] D4 Reflector + 预算控制
- [x] D5 Writer + 引用绑定
- [ ] D6 网页界面 + trace 流式展示
- [ ] D7 基准集扩充到 30 题
- [ ] D9~D11 对比实验（单 agent / planner-executor / 多 agent）

## 已知限制

- 搜索依赖 Tavily 免费额度（1000 次/月），超了会降级
- 长文档（>8000 字）会被截断，可能丢信息
- 中文分词未做，BM25 类检索暂时没用上

（失败案例持续记录在 `docs/failures.md`）
