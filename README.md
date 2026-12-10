# TokenLedger (`agy-tokens`)

按账号精确统计本机 Antigravity Token 用量、**等效 Neon 周额度消耗**与参考费用（跨平台支持 **macOS / Windows / Linux**）。

## 核心特性与默认统计口径

- **账号精确归属**：默认仅统计**当前登录账号**（基于 `credential-user-scope` 后台切号时间轴精确切分，多号切换不串账）
- **等效 Neon 折算口径**（适配拼车额度规则）：
  - **Gemini 4 Carbon** (`gemini-4-carbon-*`)：按 **4×** Neon 折算
  - **Gemini 4 Neon** (`gemini-4-neon-*`) 及其他模型：按 **1×** Neon 折算
  - **Gemini 4 Hydrogen** (`gemini-4-hydrogen-*`)：按 **0.5×** Neon 折算
- **周额度实时监控**：默认对标每人每周 **8–10 亿（800M–1,000M）等效 Neon** 预算，自动计算已用进度、预警状态，以及剩余额度折合纯 Neon / Carbon / Hydrogen 的可用量
- **Fork 分支自动去重**：默认剔除 `ForkConversation` / `/branch-session` 复制的重复历史步骤，绝不重复计费
- **全量日志合并**：合并 `~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl` 原始步骤与 `~/.cc-switch/cc-switch.db`（若已安装 CC-Switch）

## 一键安装

克隆仓库后运行安装脚本：

```bash
git clone https://github.com/wjwhhh233/TokenLedger.git
cd TokenLedger
```

- **macOS / Linux**：
  ```bash
  bash install.sh
  ```
- **Windows (PowerShell / CMD)**：
  ```powershell
  python install.py
  ```

安装脚本会自动完成：
1. 将插件安装到 `~/.gemini/config/plugins/agy-tokens/`（Antigravity 自动发现并注册 `/agy-tokens` 斜杠命令）
2. 自动识别当前登录的 Antigravity 账号，初始化 `~/.gemini/antigravity/account_tracking/`（升级安装时自动保留历史切号记录与账号备注）
3. 注册系统级轻量后台切号监听服务（macOS `launchd` 每 15 秒 / Linux `systemd --user` / Windows 计划任务）

## 日常使用

### Antigravity 对话内
- 直接输入 `/agy-tokens`：查看当前账号近 7 天等效 Neon 用量与 **8–10 亿周额度进度**
- 输入 `/agy-tokens 今天`、`/agy-tokens 全部账号`，或直接提问 `查一下本账号近 7 天 Token`、`还剩多少额度`
- 绑定账号备注：`把当前账号备注为 xxx@gmail.com`

### 终端直接运行
```bash
# 默认：当前账号近 7 天 + 等效 Neon (Carbon 4x / Hydrogen 0.5x) + 8-10 亿周额度监控
python3 ~/.gemini/antigravity/account_tracking/agy_tokens.py

# 仅看今日
python3 ~/.gemini/antigravity/account_tracking/agy_tokens.py --today

# 按指定周起点统计（例如本周一 / 额度重置日）
python3 ~/.gemini/antigravity/account_tracking/agy_tokens.py --since 2026-12-09

# 全部账号对比
python3 ~/.gemini/antigravity/account_tracking/agy_tokens.py --account all

# 查看原始 1x Token（关闭倍率折算）
python3 ~/.gemini/antigravity/account_tracking/agy_tokens.py --raw

# 自定义倍率与周额度上下限（单位：M 百万）
python3 ~/.gemini/antigravity/account_tracking/agy_tokens.py \
  --carbon-mult 4 --hydrogen-mult 0.5 --quota-min 800 --quota-max 1000

# 导出 JSON 供二次处理
python3 ~/.gemini/antigravity/account_tracking/agy_tokens.py --format json
```

## 卸载

```bash
python3 ~/.gemini/config/plugins/agy-tokens/uninstall.py
# 如需一并删除历史切号日志，加 --purge
python3 ~/.gemini/config/plugins/agy-tokens/uninstall.py --purge
```
