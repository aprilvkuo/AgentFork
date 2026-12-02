# AgentFork

[English](README.md) | **简体中文**

**面向 `agy`、`claude`、`codex`、`pi` 的「大脑 / 执行分离（Brain / Worker）」异构编排与上下文护栏工具——把单会话压在 200k 以内，全程保持 1× 标准费率。**

---

## 为什么需要 AgentFork？

长时间使用 AI 编程 CLI 时，真正把额度烧穿的通常不是某一次问答，而是两个叠加效应：
1. **单会话上下文滚雪球（突破 200k 台阶）**：在同一个会话里连续读大文件、翻报错日志、跑 30 轮改代码+跑测试，上下文很快飙到 300k–450k；后续每一轮都在高上下文里重复付费，推理质量也会下降。
2. **自定义 Agent 的 4× 计费陷阱**：在 Antigravity CLI（`agy >= 1.5.17`）中，使用自定义 agent（`.agents/agents/*`、`~/.gemini/config/agents/*`、`--agent <custom>`、`define_subagent`）会按 **4× Gemini 额度**扣费；只有默认 agent 与内置 subagent 保持 **1× 标准费率**。

**AgentFork** 借鉴 Unix `fork()` 的思想，把工作流拆成三层：
- **Brain（大脑 / 指挥官）**：始终保持轻量上下文，只负责拆解目标、选角色、审阅简短交接摘要；
- **Workers（短命异构执行体）**：按阶段 fork 出独立进程，可按角色自由混编 CLI 与模型（例如 `scout -> agy:flash`、`coder -> codex`、`verifier -> agy:flash` 或 `claude:haiku`），每批次交接文件严格隔离在 `.agentfork/runs/<run_id>/handoffs/` 下，验证失败时自动起**全新短命 worker** 修复并复验；
- **零 Token 运行时护栏**：
  - **180k / 260k 上下文刹车**：主会话内联零 token 提醒 `/compact`，子会话自动注入收口 handoff 指令，`/compact` 降回 140k 以下自动重置；
  - **4× 自定义 Agent 硬拦截**：`agy` `PreToolUse` 自动挡住 `define_subagent`、自定义 `TypeName` 和 `agy --agent <custom>`；
  - **跨 CLI 零 Token 审计与监控**：统一解析 `agy / claude / codex / pi` 本地日志，区分「日志/数据裸读」与「源码分段翻读」，支持冷却去重与飞书告警。

---

## 这样真的省 Token 吗？（实话实说）

**分场景：小任务不省（甚至略贵），中大任务省非常多。**

- **什么时候不省？**
  - 每次 fork 新进程都有一笔固定冷启动开销（系统提示 + 工具定义约 **20k–30k tokens**）。
  - 如果只是改几行代码、问个小问题、10 轮以内就能结束，留在同一个会话里吃 90%+ Prompt Cache 是最省的，**不要为了拆而拆**。
- **什么时候省得非常明显？**
  1. **防上下文滚雪球（省 50%–70% 总 token）**：在单会话里改 4000 行大文件并反复跑测试，很容易像真实案例一样 94 轮飙到 400k 上下文、累计烧掉 **20M+ tokens**；拆成 `Scout (flash) -> Implement -> Verify (flash)` 三个短命进程后，每个进程都在 150k 以内结束，总消耗通常只有 **5M–7M tokens**，且 **0 轮**跨过 200k 高价台阶。
  2. **模型分层（省 5×–10× 实际额度/费用）**：把重度检索、读日志、跑测试交给 `flash` / `haiku`，旗舰模型只干核心编码与疑难调试。
  3. **避开 4× 自定义 Agent 陷阱（立省 75% Gemini 额度）**：`agy` 侧强制走内置 agent / 无 `--agent` 的 `agy -p`，直接避免 4× 扣费。
- **实用小技巧**：常规重构/修 Bug 跑 `agentfork goal` 时，可以加 `--no-brain-plan` 跳过 Brain 规划那一轮 LLM 调用，直接进入确定的 `Scout -> Implement -> Verify` 三段闭环，进一步省掉一次冷启动。

---

## 快速开始

零第三方 Python 依赖（仅需 Python 3.10+ 标准库）：

```bash
cd ~/Projects/AgentFork
chmod +x install.sh
./install.sh --targets agy,claude,codex,pi --full
```

`--full`（等价于 `--wire-hooks --wire-rules`）会自动安装 CLI、软链 Skill、接好各家原生 Hook/扩展，并把 `Small / Medium / Large` 自动分流规则幂等写入 `agy` / `claude` / `codex` / `pi` 的全局规则文件——之后正常聊天直接生效，无需额外指令。如需同时开启 5 分钟零 token `systemd --user` 后台巡检，加上 `--enable-timer`。

### 1. 自动按任务大小分流（`agentfork auto`，推荐默认入口）

零 LLM token、毫秒级本地打分，自动识别任务体量（是否涉及 >800 行大文件、多文件重构、测试闭环等）并选择最省的路线：
- **Small（小任务）**：直接单 worker 执行，**不拆多阶段**，避免多余冷启动开销；
- **Medium（中等任务）**：跳过 Brain 规划调用，直接跑 `Scout (flash) -> Coder -> Verifier (flash)` + 失败自动重试；
- **Large（大型任务 / 巨型文件重构）**：启动完整 **Brain 规划 → 多阶段异构 DAG → 自动重试闭环**。

```bash
agentfork auto "修复 README 里的拼写错误" --dry-run
agentfork auto "修复分页边界 bug 并补单测" --verify "pytest -q" --dry-run
agentfork auto "重构 team_runner_v5.py 并跑全套测试" --verify "pytest -q"
```

### 2. 显式全自动闭环（`agentfork goal`）

只描述目标，自动完成 **Brain 规划 → Scout 侦察 → Coder 修改 → Verifier 验收 → 失败自动开新 Worker 修复复验**：

```bash
agentfork goal "重构 auth middleware 并补齐单元测试" --verify "pytest -q" --max-retries 2
agentfork goal "修复分页边界 bug" --no-brain-plan --cwd /path/to/repo --dry-run
```

每次运行的计划、交接文件与汇总均隔离保存在 `.agentfork/runs/<run_id>/` 下。

### 2. 跨 CLI 实时审计与零 Token 监控

```bash
agentfork audit                       # 汇总今日 agy / claude / codex / pi 全部消耗
agentfork audit --targets agy,codex   # 只看指定 CLI
agentfork audit --json                # 输出结构化 JSON
agentfork watch --dry-run             # 预览零 token 告警卡片
```

### 3. 单阶段 Fork 与自定义 DAG 工作流

在 `~/.config/agentfork/config.json` 中配置各角色的默认 CLI 与模型：

```json
"roles": {
  "brain":    { "cli": "agy",   "model": "pro" },
  "scout":    { "cli": "agy",   "model": "flash" },
  "coder":    { "cli": "codex", "model": "" },
  "verifier": { "cli": "agy",   "model": "flash" }
}
```

按角色单次 fork 或按 JSON 依赖图运行：

```bash
agentfork fork --role scout "定位 scripts/runner.py 的核心入口与行号"
agentfork run config/workflow.example.json --cwd /path/to/repo
```

### 4. 模型档位预设与项目级配置（`economy` / `balanced` / `quality`）

支持按当前额度情况一键切换档位，并支持项目级 `.agentfork/config.json` 覆盖全局 `~/.config/agentfork/config.json`：

| 档位 | `auto_route_flash`（AGY Hook 自动降级） | 默认角色模型（`brain` / `scout` / `coder` / `verifier`） | 适用场景 |
|---|---|---|---|
| `economy` | `true` | `pro` / `flash_lite` / `flash` / `flash_lite` | 极致省额度 |
| `balanced`（默认） | `true` | `pro` / `flash` / `codex` / `flash` | 均衡：探索/验证用 flash，实现用旗舰 |
| `quality` | `false` | `pro` / `pro` / `codex` / `pro` | 额度充裕：不把 subagent 自动降级为 flash（仍保留 1× 内置与 <200k 护栏） |

```bash
agentfork profile show                       # 查看当前生效档位与角色路由
agentfork profile list                       # 列出内置档位
agentfork profile set quality                # 全局切换为质量优先并同步已托管的 CLI 规则块
agentfork profile set quality --local        # 仅对当前仓库生效（写入 .agentfork/config.json）
./install.sh --full --profile quality        # 安装时直接指定档位
```

---

## 仓库结构

```text
AgentFork/
├── README.md / README_CN.md         # 中英文文档
├── install.sh                       # 一键安装（支持 --wire-hooks / --enable-timer）
├── src/agentfork/
│   ├── cli.py                       # 统一入口：goal | run | fork | audit | watch | hook
│   ├── core/
│   │   ├── config.py                # 统一配置与角色路由表
│   │   ├── schema.py                # 统一数据模型
│   │   ├── auditor.py               # 跨 CLI 审计、日志/源码分流告警与冷却去重
│   │   ├── context_guard.py         # 180k/260k 状态机（支持 /compact 重置）
│   │   └── orchestrator.py          # 批次隔离 DAG 执行器 + Brain 规划 + 自动重试闭环
│   ├── adapters/
│   │   ├── agy.py                   # AGY 日志解析 + 4×拦截 + flash路由 + 180k护栏 + agy -p
│   │   ├── claude.py                # Claude 日志解析 + Stop Hook + claude -p
│   │   ├── codex.py                 # Codex 日志解析（去重）+ codex exec
│   │   └── pi.py                    # Pi 日志解析 + pi -p
│   └── extensions/pi/
│       └── agentfork-guard.ts       # Pi 原生 turn_end 180k/260k 扩展
├── rules/brain-worker.md            # 通用 Brain/Worker 规则真源
├── skills/agentfork/SKILL.md        # 通用 Skill
├── config/                          # 配置与 DAG 工作流示例
├── systemd/                         # 5 分钟定时巡检模板
└── tests/                           # pytest 自动化测试
```

## 运行测试

```bash
PYTHONPATH=src pytest -q
```
