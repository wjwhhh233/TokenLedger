---
name: agy-tokens
description: >-
  Query and calculate local Antigravity Token usage, Neon-equivalent weekly quota progress (8-10亿),
  and reference cost with exact per-account attribution, Fork/branch-session deduplication, and
  Carbon 4x / Neon 1x / Hydrogen 0.5x weighting by default. Activate this skill whenever the user
  invokes /agy-tokens or asks about local Token usage, remaining weekly quota, current account Token
  consumption, multi-account Token breakdown, Neon-equivalent tokens, or account alias binding in
  Antigravity (e.g. "查 Token", "看下目前的 token 使用情况", "还剩多少额度", "本账号近 7 天 token",
  "各账号 token 统计", "把当前账号备注为...").
---

# TokenLedger — Antigravity Multi-Account Token & Quota Ledger (`agy-tokens`)

Use the bundled Python script in `./scripts/agy_tokens.py` (relative to this `SKILL.md` file) to compute accurate Antigravity Token usage and Neon-equivalent weekly quota consumption on this machine.

## Default Standing Calculation Rules (Built Into the Script)

Unless the user explicitly asks to change them, the script automatically applies these standing rules:
1. **Per-Account Filtering (`--account current`)**: Filters strictly to the currently logged-in Antigravity Google account (`credential-user-scope` matched against `~/.gemini/antigravity/account_tracking/account_switch_log.jsonl`).
2. **Fork / Branch Deduplication (ON by default)**: Deduplicates historical steps copied by native `ForkConversation` / `/branch-session` so branched conversations are never double-counted.
3. **Neon-Equivalent Model Multipliers**:
   - `gemini-4-carbon-*`: **4×** Neon (`--carbon-mult 4`)
   - `gemini-4-neon-*` (and other models): **1×** Neon
   - `gemini-4-hydrogen-*`: **0.5×** Neon (`--hydrogen-mult 0.5`)
4. **Weekly Quota Monitoring (`--quota-min 800 --quota-max 1000`)**: Tracks 7-day Neon-equivalent usage against the **800M–1,000M (8–10 亿)** weekly carpool quota budget and reports remaining capacity in Neon (`1×`), Carbon (`4×`), and Hydrogen (`0.5×`).
5. **Full Log Union**: Combines raw `~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl` steps (including `ERROR`, `CANCELED`, `CHECKPOINT`, and unsynced recent steps) with deleted conversations preserved in `~/.cc-switch/cc-switch.db` (if CC-Switch is installed).

## Execution Instructions

Resolve `<SKILL_DIR>` to the literal absolute directory path containing this `SKILL.md` file (do NOT use `$HOME`, `~`, environment variables, or command substitutions so prefix-based permission approval works cleanly). On macOS/Linux use `python3`; on Windows use `python`:

```bash
python3 <SKILL_DIR>/scripts/agy_tokens.py --chat-md
```

> **Sandbox note**: Per standard sandbox rules, run with `BypassSandbox: false` first. Because reading `~/.gemini/antigravity/brain/` and Antigravity's app support directory requires host file access, if it fails with `PermissionError`, immediately retry the exact same command with `BypassSandbox: true` and the identical `toolSummary`.

### Common Flag Mappings

- **Current account, last 7 calendar days + 8–10 亿 quota check (default)**:
  `python3 <SKILL_DIR>/scripts/agy_tokens.py --chat-md`
- **Current account, today only**:
  `python3 <SKILL_DIR>/scripts/agy_tokens.py --chat-md --today`
- **Compare all accounts (including pre-tracking history bucket)**:
  `python3 <SKILL_DIR>/scripts/agy_tokens.py --chat-md --account all`
- **Query a specific account (by email, alias, or scope prefix)**:
  `python3 <SKILL_DIR>/scripts/agy_tokens.py --chat-md --account user@example.com`
- **Custom day window (e.g. 14 or 30 days) or custom billing-week start time**:
  `python3 <SKILL_DIR>/scripts/agy_tokens.py --chat-md --days 30`
  `python3 <SKILL_DIR>/scripts/agy_tokens.py --chat-md --since 2026-12-09`
- **Raw 1× tokens (disable all model multipliers)**:
  `python3 <SKILL_DIR>/scripts/agy_tokens.py --chat-md --raw`
- **Override multipliers or weekly quota thresholds (in millions)**:
  `python3 <SKILL_DIR>/scripts/agy_tokens.py --chat-md --carbon-mult 4 --hydrogen-mult 0.5 --quota-min 800 --quota-max 1000`
  `python3 <SKILL_DIR>/scripts/agy_tokens.py --chat-md --no-quota`
- **Include pre-tracking historical usage alongside current account**:
  `python3 <SKILL_DIR>/scripts/agy_tokens.py --chat-md --include-untracked`
- **List known accounts & switch timeline**:
  `python3 <SKILL_DIR>/scripts/agy_tokens.py --chat-md --list-accounts`
- **Bind or rename an account alias (e.g. when a new account only shows a `scope` ID)**:
  `python3 <SKILL_DIR>/scripts/agy_tokens.py --set-alias current user@example.com`

## Output Guidelines

- Present the script's `--chat-md` Markdown output directly (dollar signs are already escaped as `\$` for chat rendering).
- Keep commentary concise; highlight any unaliased `scope` ID if one appears so the user knows they can name it.
