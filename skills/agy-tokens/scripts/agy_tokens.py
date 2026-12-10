#!/usr/bin/env python3
"""
TokenLedger / Antigravity Local Multi-Account Token Usage Aggregator (Cross-Platform: macOS / Windows / Linux).
Defaults:
  - Account filter: current logged-in account (via credential-user-scope switch timeline)
  - Window: last 7 calendar days (local timezone)
  - Fork deduplication: enabled
  - Neon-equivalent multipliers: Carbon 4x, Neon 1x, Hydrogen 0.5x
  - Weekly quota budget: 800M - 1,000M (8-10 亿) Neon-equivalent tokens
"""
from __future__ import annotations

import argparse
import bisect
import json
import os
import sqlite3
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any


def get_app_support_agy(home: Path) -> Path:
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Antigravity"
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else (home / "AppData" / "Roaming")
        return base / "Antigravity"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (home / ".config")
    return base / "Antigravity"


HOME = Path.home()
AGY_DIR = HOME / ".gemini" / "antigravity"
BRAIN_DIR = AGY_DIR / "brain"
SUMMARIES_DB = AGY_DIR / "conversation_summaries.db"
TRACK_DIR = AGY_DIR / "account_tracking"
LAST_SCOPE_FILE = TRACK_DIR / "last_scope"
ALIASES_FILE = TRACK_DIR / "account_aliases.json"
SWITCH_LOG_FILE = TRACK_DIR / "account_switch_log.jsonl"
RECORD_SWITCH_SCRIPT = TRACK_DIR / "record_switch.py"

APP_SUPPORT_AGY = get_app_support_agy(HOME)
SCOPE_FILE = APP_SUPPORT_AGY / "credential-user-scope"
APP_STORAGE_FILE = APP_SUPPORT_AGY / "app_storage.json"
CC_SWITCH_DB = HOME / ".cc-switch" / "cc-switch.db"

PRE_TRACKING_KEY = "__pre_tracking__"

DEFAULT_CARBON_MULT = 4.0
DEFAULT_HYDROGEN_MULT = 0.5
DEFAULT_QUOTA_MIN_M = 800.0
DEFAULT_QUOTA_MAX_M = 1000.0

DEFAULT_PRICING: dict[str, tuple[float, float, float]] = {
    "gemini-4-carbon": (4.0, 0.20, 20.0),
    "gemini-4-neon": (3.0, 0.15, 15.0),
    "gemini-4-hydrogen": (1.5, 0.075, 7.5),
    "gemini-4-argon": (2.0, 0.10, 10.0),
    "gemini-3.8-flash": (0.75, 0.075, 3.75),
    "gemini-3.5-flash": (1.50, 0.15, 9.00),
    "gemini-3.1-pro-preview": (2.0, 0.20, 12.0),
    "gemini-2.5-pro": (1.25, 0.125, 10.0),
    "gemini-2.5-flash": (0.30, 0.03, 2.50),
}


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def load_aliases() -> dict[str, str]:
    if not ALIASES_FILE.exists():
        return {}
    try:
        data = json.loads(ALIASES_FILE.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_aliases(aliases: dict[str, str]) -> None:
    atomic_write_text(ALIASES_FILE, json.dumps(aliases, ensure_ascii=False, indent=2) + "\n")


def read_live_scope() -> str | None:
    try:
        if SCOPE_FILE.exists():
            val = SCOPE_FILE.read_text(encoding="utf-8", errors="replace").strip()
            if val:
                return val
    except PermissionError:
        raise
    except Exception:
        pass
    try:
        if LAST_SCOPE_FILE.exists():
            val = LAST_SCOPE_FILE.read_text(encoding="utf-8", errors="replace").strip()
            if val:
                return val
    except Exception:
        pass
    return None


def record_switch_in_process(cur_scope: str) -> None:
    """Self-contained switch recorder (works even if background service wasn't installed yet)."""
    TRACK_DIR.mkdir(parents=True, exist_ok=True)
    prev_scope = None
    if LAST_SCOPE_FILE.exists():
        try:
            prev_scope = LAST_SCOPE_FILE.read_text(encoding="utf-8", errors="replace").strip() or None
        except Exception:
            prev_scope = None
    if cur_scope == prev_scope and SWITCH_LOG_FILE.exists() and SWITCH_LOG_FILE.stat().st_size > 0:
        return

    now_ts = int(datetime.now().timestamp())
    try:
        file_mtime = int(SCOPE_FILE.stat().st_mtime)
    except OSError:
        file_mtime = now_ts

    last_logged_ts = 0
    if SWITCH_LOG_FILE.exists():
        try:
            lines = [ln.strip() for ln in SWITCH_LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            if lines:
                last_logged_ts = int(json.loads(lines[-1]).get("ts_unix") or 0)
        except Exception:
            last_logged_ts = 0

    effective_ts = min(file_mtime, now_ts)
    if last_logged_ts and effective_ts < last_logged_ts:
        effective_ts = now_ts

    aliases = load_aliases()
    auto_email = aliases.get(cur_scope)
    if not auto_email and APP_STORAGE_FILE.exists():
        try:
            app_data = json.loads(APP_STORAGE_FILE.read_text(encoding="utf-8", errors="replace"))
            cand = (app_data.get("agy.onboarding.lastLoginUsername") or "").strip()
            used_lower = {v.strip().lower() for k, v in aliases.items() if k != cur_scope and v}
            if cand and cand.lower() not in used_lower:
                aliases[cur_scope] = cand
                auto_email = cand
                save_aliases(aliases)
        except Exception:
            pass

    eff_dt = datetime.fromtimestamp(effective_ts).astimezone()
    det_dt = datetime.fromtimestamp(now_ts).astimezone()
    entry = {
        "ts_unix": effective_ts,
        "ts_iso": eff_dt.isoformat(timespec="seconds"),
        "detected_at_iso": det_dt.isoformat(timespec="seconds"),
        "scope": cur_scope,
        "prev_scope": prev_scope,
        "source": "live_sync",
        "auto_email": auto_email,
    }
    with open(SWITCH_LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    atomic_write_text(LAST_SCOPE_FILE, cur_scope + "\n")


def sync_live_scope() -> str | None:
    """Ensure any brand-new account switch (<15s old) or first-run device init is recorded immediately."""
    cur_scope = read_live_scope()
    if not cur_scope:
        return None
    last_scope = None
    if LAST_SCOPE_FILE.exists():
        try:
            last_scope = LAST_SCOPE_FILE.read_text(encoding="utf-8", errors="replace").strip() or None
        except Exception:
            last_scope = None
    if cur_scope != last_scope or not SWITCH_LOG_FILE.exists() or SWITCH_LOG_FILE.stat().st_size == 0:
        if RECORD_SWITCH_SCRIPT.exists() and SWITCH_LOG_FILE.exists() and SWITCH_LOG_FILE.stat().st_size > 0:
            try:
                subprocess.run([sys.executable, str(RECORD_SWITCH_SCRIPT), cur_scope], check=False, timeout=5)
            except Exception:
                record_switch_in_process(cur_scope)
        else:
            record_switch_in_process(cur_scope)

    aliases = load_aliases()
    if cur_scope not in aliases and APP_STORAGE_FILE.exists():
        try:
            app_data = json.loads(APP_STORAGE_FILE.read_text(encoding="utf-8", errors="replace"))
            cand = (app_data.get("agy.onboarding.lastLoginUsername") or "").strip()
            used_lower = {v.strip().lower() for k, v in aliases.items() if k != cur_scope and v}
            if cand and cand.lower() not in used_lower:
                aliases[cur_scope] = cand
                save_aliases(aliases)
        except Exception:
            pass
    return cur_scope


def load_switch_timeline() -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    if SWITCH_LOG_FILE.exists():
        for line in SWITCH_LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if obj.get("scope") and obj.get("ts_unix") is not None:
                    events.append(obj)
            except Exception:
                continue
    events.sort(key=lambda x: int(x["ts_unix"]))
    return events


def format_account_label(scope: str, aliases: dict[str, str]) -> str:
    if scope == PRE_TRACKING_KEY:
        return "未标记历史 (切号追踪启用前)"
    alias = aliases.get(scope)
    if alias:
        return f"{alias} ({scope[:8]}…)"
    return f"未命名账号 ({scope})"


def resolve_account_filter(
    flt: str,
    cur_scope: str | None,
    aliases: dict[str, str],
    known_scopes: set[str],
) -> tuple[str, set[str] | None]:
    raw = flt.strip()
    low = raw.lower()
    if low in ("all", "全部", "所有", "*"):
        return ("all", None)
    if low in ("current", "本账号", "当前", "当前账号"):
        if not cur_scope:
            raise SystemExit("当前未检测到已登录的 Antigravity 账号（credential-user-scope 为空）；请使用 --account all 查看全部。")
        return ("current", {cur_scope})
    if low in ("untracked", "pre", "history", "未标记"):
        return ("untracked", {PRE_TRACKING_KEY})

    matched: set[str] = set()
    for sc in known_scopes | set(aliases.keys()):
        if sc == PRE_TRACKING_KEY:
            continue
        al = aliases.get(sc, "")
        if low == sc.lower() or low == al.lower() or sc.lower().startswith(low) or (al and low in al.lower()):
            matched.add(sc)
    if not matched:
        raise SystemExit(
            f"未找到匹配的账号: {raw!r}。可用 --list-accounts 查看已知账号，或用 --set-alias 绑定备注名。"
        )
    return ("custom", matched)


def load_cc_switch_data(start_unix: int) -> tuple[dict[str, tuple[Any, ...]], dict[str, tuple[float, float, float]], int | None]:
    db_rows: dict[str, tuple[Any, ...]] = {}
    pricing = dict(DEFAULT_PRICING)
    max_ts: int | None = None
    if not CC_SWITCH_DB.exists():
        return db_rows, pricing, max_ts
    try:
        con = sqlite3.connect(f"file:{CC_SWITCH_DB}?mode=ro", uri=True)
        for mid, inp_c, out_c, cr_c in con.execute(
            "SELECT model_id, input_cost_per_million, output_cost_per_million, cache_read_cost_per_million FROM model_pricing"
        ):
            try:
                pricing[str(mid)] = (float(inp_c or 0), float(cr_c or 0), float(out_c or 0))
            except ValueError:
                pass
        for r in con.execute(
            """
            SELECT request_id, session_id, model, input_tokens, cache_read_tokens, output_tokens,
                   CAST(total_cost_usd AS REAL), created_at
            FROM proxy_request_logs
            WHERE app_type = 'agy' AND created_at >= ?
            """,
            (start_unix,),
        ):
            db_rows[str(r[0])] = r
        row_max = con.execute("SELECT MAX(created_at) FROM proxy_request_logs WHERE app_type='agy'").fetchone()
        if row_max and row_max[0]:
            max_ts = int(row_max[0])
        con.close()
    except Exception:
        pass
    return db_rows, pricing, max_ts


def estimate_step_cost_1x(model: str, uncached_in: int, cache_r: int, out: int, pricing: dict[str, tuple[float, float, float]]) -> float:
    m = model.lower().strip()
    rates = pricing.get(m)
    if rates is None:
        best_key = ""
        for k in pricing:
            kl = k.lower()
            if (m == kl or m.startswith(kl + "-")) and len(kl) > len(best_key):
                best_key = k
        if best_key:
            rates = pricing[best_key]
    if not rates:
        return 0.0
    in_rate, cr_rate, out_rate = rates
    return (uncached_in * in_rate + cache_r * cr_rate + out * out_rate) / 1_000_000.0


def load_conversation_titles() -> dict[str, str]:
    titles: dict[str, str] = {}
    if not SUMMARIES_DB.exists():
        return titles
    try:
        con = sqlite3.connect(f"file:{SUMMARIES_DB}?mode=ro", uri=True)
        for cid, title in con.execute("SELECT conversation_id, title FROM conversation_summaries"):
            if cid and title:
                titles[str(cid)] = str(title).strip()
        con.close()
    except Exception:
        pass
    return titles


def is_carbon(model: str) -> bool:
    return "carbon" in model.lower()


def is_hydrogen(model: str) -> bool:
    return "hydrogen" in model.lower()


def get_token_mult(model: str, carbon_mult: float, hydrogen_mult: float) -> float:
    if is_carbon(model):
        return carbon_mult
    if is_hydrogen(model):
        return hydrogen_mult
    return 1.0


def get_cost_mult(model: str, carbon_mult: float) -> float:
    # Hydrogen list price in DEFAULT_PRICING is already 0.5x of Neon ($1.5 vs $3.0),
    # so only Carbon applies the quota multiplier to USD reference cost.
    return carbon_mult if is_carbon(model) else 1.0


def fmt_mult(val: float) -> str:
    return f"{int(val)}x" if val == int(val) else f"{val:g}x"


def fmt_tokens_m(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:,.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:,.1f}K"
    return f"{n:,d}"


def fmt_tokens_cn(n: int) -> str:
    if n >= 100_000_000:
        return f"{n / 100_000_000:.2f} 亿"
    if n >= 1_000_000:
        return f"{n / 10_000:,.0f} 万"
    if n >= 10_000:
        return f"{n / 10_000:.1f} 万"
    return f"{n:,d}"


def fmt_usd(val: float, escape_dollar: bool) -> str:
    prefix = "\\$" if escape_dollar else "$"
    return f"{prefix}{val:,.2f}"


def aggregate_records(
    recs: list[dict[str, Any]],
    carbon_mult: float,
    hydrogen_mult: float,
) -> dict[str, Any]:
    u = sum(r["uncached_in"] for r in recs)
    cr = sum(r["cache_r"] for r in recs)
    o = sum(r["out"] for r in recs)
    raw_1x = u + cr + o

    wu = 0.0
    wcr = 0.0
    wo = 0.0
    c_1x = 0
    h_1x = 0
    est_1x = 0.0
    est_mx = 0.0
    sync_1x = 0.0
    sync_mx = 0.0

    for r in recs:
        m = r["model"]
        tm = get_token_mult(m, carbon_mult, hydrogen_mult)
        cm = get_cost_mult(m, carbon_mult)
        ru, rcr, ro = r["uncached_in"], r["cache_r"], r["out"]
        wu += ru * tm
        wcr += rcr * tm
        wo += ro * tm
        if is_carbon(m):
            c_1x += ru + rcr + ro
        elif is_hydrogen(m):
            h_1x += ru + rcr + ro
        e1 = r["est_cost_1x"]
        s1 = r["synced_cost_1x"]
        est_1x += e1
        est_mx += e1 * cm
        sync_1x += s1
        sync_mx += s1 * cm

    weighted_u = int(round(wu))
    weighted_cr = int(round(wcr))
    weighted_o = int(round(wo))
    weighted_total = int(round(wu + wcr + wo))

    hit_rate = (cr / (u + cr) * 100.0) if (u + cr) > 0 else 0.0
    return {
        "reqs": len(recs),
        "sessions": len({r["session_id"] for r in recs}),
        "uncached_in_1x": u,
        "cache_read_1x": cr,
        "out_1x": o,
        "total_1x": raw_1x,
        "carbon_1x": c_1x,
        "carbon_mx": int(round(c_1x * carbon_mult)),
        "hydrogen_1x": h_1x,
        "hydrogen_mx": int(round(h_1x * hydrogen_mult)),
        "uncached_in_mx": weighted_u,
        "cache_read_mx": weighted_cr,
        "out_mx": weighted_o,
        "total_mx": weighted_total,
        "cache_hit_pct": round(hit_rate, 2),
        "est_cost_1x": round(est_1x, 4),
        "est_cost_mx": round(est_mx, 4),
        "synced_cost_1x": round(sync_1x, 4),
        "synced_cost_mx": round(sync_mx, 4),
    }


def build_quota_info(
    used_tokens: int,
    quota_min_m: float,
    quota_max_m: float,
    carbon_mult: float,
    hydrogen_mult: float,
) -> dict[str, Any] | None:
    if quota_min_m <= 0 and quota_max_m <= 0:
        return None
    q_min = int(round(quota_min_m * 1_000_000)) if quota_min_m > 0 else 0
    q_max = int(round(quota_max_m * 1_000_000)) if quota_max_m > 0 else 0
    if q_min > 0 and q_max > 0 and q_min > q_max:
        q_min, q_max = q_max, q_min

    tiers: list[dict[str, Any]] = []
    if q_min > 0 and q_max > 0 and q_min != q_max:
        spec = [("保守线", q_min), ("上限线", q_max)]
    elif q_max > 0:
        spec = [("周目标", q_max)]
    else:
        spec = [("周目标", q_min)]

    for label, target in spec:
        pct = (used_tokens / target * 100.0) if target > 0 else 0.0
        rem = target - used_tokens
        tiers.append({
            "label": label,
            "target_tokens": target,
            "used_pct": round(pct, 2),
            "remaining_tokens": rem,
            "remaining_neon": max(0, rem),
            "remaining_carbon": int(round(max(0, rem) / carbon_mult)) if carbon_mult > 0 else 0,
            "remaining_hydrogen": int(round(max(0, rem) / hydrogen_mult)) if hydrogen_mult > 0 else 0,
        })

    if q_max > 0 and used_tokens > q_max:
        status_code = "over_max"
        status_badge = "🔴"
        status_text = "已超出上限线（请控制用量，避免影响同车成员）"
    elif q_min > 0 and used_tokens >= q_min:
        status_code = "between_min_max"
        status_badge = "🟠"
        status_text = "已超保守线（仍在上限内，建议切换 Neon / Hydrogen）"
    elif q_min > 0 and used_tokens >= int(q_min * 0.75):
        status_code = "near_min"
        status_badge = "🟡"
        status_text = "接近保守线（注意控制 Carbon 用量）"
    elif q_max > 0 and q_min == 0 and used_tokens >= int(q_max * 0.75):
        status_code = "near_max"
        status_badge = "🟡"
        status_text = "已过目标 75%（注意控制 Carbon 用量）"
    else:
        status_code = "ok"
        status_badge = "🟢"
        status_text = "正常范围内"

    return {
        "used_neon_eq": used_tokens,
        "quota_min_tokens": q_min,
        "quota_max_tokens": q_max,
        "status_code": status_code,
        "status_badge": status_badge,
        "status_text": status_text,
        "tiers": tiers,
    }


def fmt_quota_range_label(q_min: int, q_max: int) -> str:
    if q_min > 0 and q_max > 0 and q_min != q_max:
        return f"{fmt_tokens_cn(q_min)}–{fmt_tokens_cn(q_max)}"
    return fmt_tokens_cn(q_max or q_min)


def fmt_account_quota_cell(q: dict[str, Any] | None) -> str:
    if not q or not q["tiers"]:
        return "—"
    tiers = q["tiers"]
    if len(tiers) == 2:
        # tiers[0] is min (higher %), tiers[1] is max (lower %)
        return f"{tiers[1]['used_pct']:.1f}%~{tiers[0]['used_pct']:.1f}% {q['status_badge']}"
    return f"{tiers[0]['used_pct']:.1f}% {q['status_badge']}"


def cmd_list_accounts(cur_scope: str | None, aliases: dict[str, str], timeline: list[dict[str, Any]], chat_md: bool) -> int:
    print("### Antigravity 已知账号与切号时间轴\n")
    all_scopes: list[str] = []
    for ev in timeline:
        sc = ev["scope"]
        if sc not in all_scopes:
            all_scopes.append(sc)
    for sc in aliases:
        if sc not in all_scopes:
            all_scopes.append(sc)
    if cur_scope and cur_scope not in all_scopes:
        all_scopes.append(cur_scope)

    print("| 状态 | 账号备注 / 邮箱 | 内部标识 (`scope`) |")
    print("| :--- | :--- | :--- |")
    for sc in all_scopes:
        st = "当前登录" if sc == cur_scope else "历史记录"
        al = aliases.get(sc) or "*(未绑定备注)*"
        print(f"| {st} | {al} | `{sc}` |")

    print("\n#### 切号记录 (`account_switch_log.jsonl`)")
    if not timeline:
        print("- *(暂无切号记录)*")
    else:
        for ev in timeline[-15:]:
            sc = ev["scope"]
            al = aliases.get(sc) or ev.get("auto_email") or "未命名"
            print(f"- `{ev.get('ts_iso')}` → **{al}** (`{sc}`, 来源: `{ev.get('source', 'tracker')}`)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="TokenLedger — Antigravity 多账号 Token 与等效 Neon 额度精确统计工具")
    parser.add_argument("--account", default="current", help="current (默认，仅当前登录账号) | all (全部账号对比) | 邮箱/备注/scope前缀")
    parser.add_argument("--days", type=int, default=7, help="统计最近 N 个自然日，含今天 (默认: 7)")
    parser.add_argument("--today", action="store_true", help="仅统计今天 (等价于 --days 1)")
    parser.add_argument("--since", type=str, default=None, help="自定义起始时间，例如 '2026-12-09' 或 '2026-12-09 09:00'")
    parser.add_argument("--carbon-mult", type=float, default=DEFAULT_CARBON_MULT, help=f"Carbon 模型等效 Neon 倍率 (默认: {DEFAULT_CARBON_MULT:g})")
    parser.add_argument("--hydrogen-mult", type=float, default=DEFAULT_HYDROGEN_MULT, help=f"Hydrogen 模型等效 Neon 倍率 (默认: {DEFAULT_HYDROGEN_MULT:g})")
    parser.add_argument("--raw", action="store_true", help="关闭所有模型折算，按原始 1x 统计 (等价于 --carbon-mult 1 --hydrogen-mult 1)")
    parser.add_argument("--quota-min", type=float, default=None, help=f"周额度保守线，单位 M (百万) 等效 Neon (默认: {DEFAULT_QUOTA_MIN_M:g}，即 8 亿；设 0 可关闭)")
    parser.add_argument("--quota-max", type=float, default=None, help=f"周额度上限线，单位 M (百万) 等效 Neon (默认: {DEFAULT_QUOTA_MAX_M:g}，即 10 亿；设 0 可关闭)")
    parser.add_argument("--no-quota", action="store_true", help="隐藏周额度监控板块")
    parser.add_argument("--no-dedup-forks", action="store_true", help="关闭 Fork 分支对话重复步骤去重")
    parser.add_argument("--include-untracked", action="store_true", help="查询特定账号时，同时展示切号追踪启用前的未标记历史汇总")
    parser.add_argument("--list-accounts", action="store_true", help="列出所有已识别账号及切号时间轴")
    parser.add_argument("--set-alias", nargs=2, metavar=("SCOPE_OR_CURRENT", "ALIAS"), help="为账号绑定邮箱或备注名，例如 --set-alias current work@gmail.com")
    parser.add_argument("--chat-md", action="store_true", help="输出适合 Antigravity 聊天窗口渲染的 Markdown (自动转义 \\$)")
    parser.add_argument("--format", choices=["markdown", "json"], default="markdown", help="输出格式: markdown (默认) 或 json")
    args = parser.parse_args()

    carbon_mult = 1.0 if args.raw else args.carbon_mult
    hydrogen_mult = 1.0 if args.raw else args.hydrogen_mult
    if carbon_mult <= 0 or hydrogen_mult <= 0:
        raise SystemExit("模型倍率必须大于 0。")

    explicit_quota = (args.quota_min is not None) or (args.quota_max is not None)
    quota_min_m = DEFAULT_QUOTA_MIN_M if args.quota_min is None else args.quota_min
    quota_max_m = DEFAULT_QUOTA_MAX_M if args.quota_max is None else args.quota_max
    if quota_min_m < 0 or quota_max_m < 0:
        raise SystemExit("周额度目标不能为负数（设为 0 表示关闭）。")

    if not os.access(BRAIN_DIR, os.R_OK):
        raise PermissionError(f"无法读取 {BRAIN_DIR}（若在 Antigravity 沙盒中运行，请以沙盒外权限重试该命令）")

    cur_scope = sync_live_scope()
    aliases = load_aliases()

    if args.set_alias:
        target_key, new_alias = args.set_alias[0].strip(), args.set_alias[1].strip()
        if target_key.lower() in ("current", "当前", "本账号"):
            if not cur_scope:
                raise SystemExit("当前未检测到登录账号，请直接指定 scope ID。")
            target_key = cur_scope
        aliases[target_key] = new_alias
        save_aliases(aliases)
        print(f"已绑定账号备注: `{target_key}` → **{new_alias}**")
        return 0

    timeline = load_switch_timeline()
    if args.list_accounts:
        return cmd_list_accounts(cur_scope, aliases, timeline, args.chat_md)

    now = datetime.now().astimezone()
    tz = now.tzinfo
    if args.since:
        s = args.since.strip()
        if len(s) == 10:
            start_dt = datetime.fromisoformat(s + "T00:00:00").replace(tzinfo=tz)
        else:
            parsed = datetime.fromisoformat(s.replace("Z", "+00:00"))
            start_dt = parsed.astimezone(tz) if parsed.tzinfo else parsed.replace(tzinfo=tz)
    elif args.today:
        start_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        days = max(1, args.days)
        start_dt = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)

    start_unix = int(start_dt.timestamp())
    db_rows, pricing, _ = load_cc_switch_data(start_unix)
    titles = load_conversation_titles()
    has_cc = CC_SWITCH_DB.exists()

    raw_steps: list[dict[str, Any]] = []
    seen_req_ids: set[str] = set()

    for cdir in sorted(BRAIN_DIR.iterdir()):
        tp = cdir / ".system_generated" / "logs" / "transcript.jsonl"
        if not tp.exists():
            continue
        cid = cdir.name
        try:
            with open(tp, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if '"input_tokens"' not in line and '"output_tokens"' not in line and '"cache_read_tokens"' not in line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    inp = int(obj.get("input_tokens") or 0)
                    cr = int(obj.get("cache_read_tokens") or 0)
                    out = int(obj.get("output_tokens") or 0)
                    if inp == 0 and cr == 0 and out == 0:
                        continue
                    ts_str = obj.get("created_at")
                    if not ts_str:
                        continue
                    dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00")).astimezone(tz)
                    ts_u = int(dt.timestamp())
                    if ts_u < start_unix:
                        continue
                    step_idx = obj.get("step_index")
                    req_id = f"agy:{cid}:{step_idx}"
                    seen_req_ids.add(req_id)
                    model = str(obj.get("model") or "(checkpoint/system)")
                    in_db = req_id in db_rows
                    synced_cost = float(db_rows[req_id][6]) if in_db else 0.0
                    est_cost = synced_cost if (in_db and synced_cost > 0) else estimate_step_cost_1x(model, inp, cr, out, pricing)
                    raw_steps.append({
                        "req_id": req_id,
                        "session_id": cid,
                        "step_index": step_idx if isinstance(step_idx, int) else -1,
                        "ts_unix": ts_u,
                        "ts_iso": dt.isoformat(timespec="seconds"),
                        "day": dt.strftime("%Y-%m-%d"),
                        "model": model,
                        "status": str(obj.get("status") or "UNKNOWN"),
                        "type": str(obj.get("type") or "UNKNOWN"),
                        "uncached_in": inp,
                        "cache_r": cr,
                        "out": out,
                        "est_cost_1x": est_cost,
                        "synced_cost_1x": synced_cost,
                        "in_db": in_db,
                    })
        except OSError:
            continue

    for req_id, r in db_rows.items():
        if req_id not in seen_req_ids:
            _, sid, model, inp, cr, out, cost, ts_u = r
            dt = datetime.fromtimestamp(int(ts_u), tz)
            model_s = str(model or "unknown")
            cost_f = float(cost or 0.0)
            est_c = cost_f if cost_f > 0 else estimate_step_cost_1x(model_s, int(inp), int(cr), int(out), pricing)
            try:
                s_idx = int(str(req_id).rsplit(":", 1)[-1])
            except ValueError:
                s_idx = -1
            raw_steps.append({
                "req_id": req_id,
                "session_id": str(sid),
                "step_index": s_idx,
                "ts_unix": int(ts_u),
                "ts_iso": dt.isoformat(timespec="seconds"),
                "day": dt.strftime("%Y-%m-%d"),
                "model": model_s,
                "status": "DONE",
                "type": "PLANNER_RESPONSE",
                "uncached_in": int(inp),
                "cache_r": int(cr),
                "out": int(out),
                "est_cost_1x": est_c,
                "synced_cost_1x": cost_f,
                "in_db": True,
            })

    dup_removed_reqs = 0
    dup_removed_mx_float = 0.0
    if args.no_dedup_forks:
        steps = raw_steps
    else:
        by_sig: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
        for st in raw_steps:
            sig = (st["ts_unix"], st["model"], st["uncached_in"], st["cache_r"], st["out"], st["type"], st["status"])
            by_sig[sig].append(st)
        steps = []
        for _, grp in by_sig.items():
            grp_sorted = sorted(grp, key=lambda x: (not x["in_db"], x["session_id"], x["step_index"]))
            steps.append(grp_sorted[0])
            for extra in grp_sorted[1:]:
                dup_removed_reqs += 1
                t1 = extra["uncached_in"] + extra["cache_r"] + extra["out"]
                tm = get_token_mult(extra["model"], carbon_mult, hydrogen_mult)
                dup_removed_mx_float += t1 * tm
    dup_removed_mx = int(round(dup_removed_mx_float))

    sw_times = [int(ev["ts_unix"]) for ev in timeline]
    sw_scopes = [str(ev["scope"]) for ev in timeline]
    first_track_ts = sw_times[0] if sw_times else None
    first_track_iso = timeline[0]["ts_iso"] if timeline else None

    for st in steps:
        if not sw_times or st["ts_unix"] < sw_times[0]:
            st["account_scope"] = PRE_TRACKING_KEY
        else:
            idx = bisect.bisect_right(sw_times, st["ts_unix"]) - 1
            st["account_scope"] = sw_scopes[idx]

    known_scopes = {st["account_scope"] for st in steps} | set(sw_scopes)
    mode, allowed_scopes = resolve_account_filter(args.account, cur_scope, aliases, known_scopes)
    if allowed_scopes is not None and args.include_untracked:
        allowed_scopes = set(allowed_scopes) | {PRE_TRACKING_KEY}

    filtered_steps = steps if allowed_scopes is None else [s for s in steps if s["account_scope"] in allowed_scopes]
    pre_track_steps = [s for s in steps if s["account_scope"] == PRE_TRACKING_KEY]

    is_raw_mode = (carbon_mult == 1.0 and hydrogen_mult == 1.0)
    esc = args.chat_md
    show_quota = (
        not args.no_quota
        and not is_raw_mode
        and (quota_min_m > 0 or quota_max_m > 0)
        and (explicit_quota or args.today or bool(args.since) or args.days <= 7)
    )

    tot = aggregate_records(filtered_steps, carbon_mult, hydrogen_mult)
    tot_quota = build_quota_info(tot["total_mx"], quota_min_m, quota_max_m, carbon_mult, hydrogen_mult) if show_quota else None

    if args.format == "json":
        by_acc_json = {}
        for sc in sorted({s["account_scope"] for s in filtered_steps}):
            acc_sum = aggregate_records([s for s in filtered_steps if s["account_scope"] == sc], carbon_mult, hydrogen_mult)
            acc_q = (
                build_quota_info(acc_sum["total_mx"], quota_min_m, quota_max_m, carbon_mult, hydrogen_mult)
                if (show_quota and sc != PRE_TRACKING_KEY)
                else None
            )
            by_acc_json[sc] = {
                "label": format_account_label(sc, aliases),
                "summary": acc_sum,
                "quota": acc_q,
            }
        out_obj = {
            "generated_at": now.isoformat(timespec="seconds"),
            "window_start": start_dt.isoformat(timespec="seconds"),
            "current_scope": cur_scope,
            "current_alias": aliases.get(cur_scope or "", None),
            "mode": mode,
            "raw_mode": is_raw_mode,
            "carbon_multiplier": carbon_mult,
            "hydrogen_multiplier": hydrogen_mult,
            "fork_dedup": not args.no_dedup_forks,
            "fork_duplicates_removed_reqs": dup_removed_reqs,
            "fork_duplicates_removed_tokens_mx": dup_removed_mx,
            "first_tracked_at": first_track_iso,
            "summary": tot,
            "quota": tot_quota,
            "by_account": by_acc_json,
        }
        print(json.dumps(out_obj, ensure_ascii=False, indent=2))
        return 0

    if mode == "current" and cur_scope:
        acc_title = format_account_label(cur_scope, aliases)
    elif mode == "all":
        acc_title = "全部账号对比"
    else:
        acc_title = ", ".join(format_account_label(sc, aliases) for sc in sorted(allowed_scopes or []))

    dedup_tag = f"已去重 Fork ({dup_removed_reqs} 步 / {fmt_tokens_m(dup_removed_mx)})" if not args.no_dedup_forks else "未去重 Fork"
    if is_raw_mode:
        weight_tag = "原始 1x 口径"
        weighted_col = "总计 (1x)"
        cost_col = "参考费用 (1x)"
    else:
        weight_tag = f"等效 Neon（Carbon {fmt_mult(carbon_mult)} / Neon 1x / Hydrogen {fmt_mult(hydrogen_mult)}）"
        weighted_col = "等效 Neon"
        cost_col = "参考费用 (折算)"

    print(f"### Antigravity Token 用量统计 — {acc_title}")
    print(
        f"- **统计窗口**：`{start_dt.strftime('%Y-%m-%d %H:%M')}` ~ `{now.strftime('%Y-%m-%d %H:%M')}`"
        f" ｜ **口径**：{weight_tag}，{dedup_tag}"
    )
    if mode == "current" and first_track_iso and start_unix < (first_track_ts or 0):
        print(f"- **精确归属起点**：`{first_track_iso}` 起（此前未标记历史已自动隔离，避免混入其它账号）")
    print()

    present_scopes = sorted(
        {s["account_scope"] for s in filtered_steps},
        key=lambda sc: (
            sc == PRE_TRACKING_KEY,
            -aggregate_records([x for x in filtered_steps if x["account_scope"] == sc], carbon_mult, hydrogen_mult)["total_mx"],
        ),
    )

    sec = 1
    is_multi_account_table = (mode == "all" or len(present_scopes) > 1)
    if is_multi_account_table:
        q_range = fmt_quota_range_label(
            int(round(quota_min_m * 1_000_000)),
            int(round(quota_max_m * 1_000_000)),
        ) if show_quota else ""
        print(f"#### {sec}. 分账号汇总")
        if show_quota:
            print(f"| 账号 | 请求数 | 会话数 | 原始 Token (1x) | {weighted_col} | 周额度 ({q_range}) | 缓存命中率 | {cost_col} |")
            print("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        else:
            print(f"| 账号 | 请求数 | 会话数 | 原始 Token (1x) | {weighted_col} | 缓存命中率 | {cost_col} |")
            print("| :--- | ---: | ---: | ---: | ---: | ---: | ---: |")
        for sc in present_scopes:
            a = aggregate_records([s for s in filtered_steps if s["account_scope"] == sc], carbon_mult, hydrogen_mult)
            cur_badge = " *(当前)*" if sc == cur_scope else ""
            if show_quota:
                aq = build_quota_info(a["total_mx"], quota_min_m, quota_max_m, carbon_mult, hydrogen_mult) if sc != PRE_TRACKING_KEY else None
                q_cell = fmt_account_quota_cell(aq)
                print(
                    f"| {format_account_label(sc, aliases)}{cur_badge} | {a['reqs']:,d} | {a['sessions']:,d} | "
                    f"{fmt_tokens_m(a['total_1x'])} | **{fmt_tokens_m(a['total_mx'])}** ({fmt_tokens_cn(a['total_mx'])}) | "
                    f"{q_cell} | {a['cache_hit_pct']:.2f}% | **{fmt_usd(a['est_cost_mx'], esc)}** |"
                )
            else:
                print(
                    f"| {format_account_label(sc, aliases)}{cur_badge} | {a['reqs']:,d} | {a['sessions']:,d} | "
                    f"{fmt_tokens_m(a['total_1x'])} | **{fmt_tokens_m(a['total_mx'])}** | {a['cache_hit_pct']:.2f}% | "
                    f"**{fmt_usd(a['est_cost_mx'], esc)}** |"
                )
        if show_quota:
            print(
                f"| **合计** | **{tot['reqs']:,d}** | **{tot['sessions']:,d}** | "
                f"**{fmt_tokens_m(tot['total_1x'])}** | **{fmt_tokens_m(tot['total_mx'])}** ({fmt_tokens_cn(tot['total_mx'])}) | "
                f"— | **{tot['cache_hit_pct']:.2f}%** | **{fmt_usd(tot['est_cost_mx'], esc)}** |"
            )
        else:
            print(
                f"| **合计** | **{tot['reqs']:,d}** | **{tot['sessions']:,d}** | "
                f"**{fmt_tokens_m(tot['total_1x'])}** | **{fmt_tokens_m(tot['total_mx'])}** | **{tot['cache_hit_pct']:.2f}%** | "
                f"**{fmt_usd(tot['est_cost_mx'], esc)}** |"
            )
        print()
    else:
        print(f"#### {sec}. 核心总览")
        print(f"| 指标 | 原始 (1x) | {weighted_col} |")
        print("| :--- | ---: | ---: |")
        print(f"| 请求步数 / 涉及会话 | {tot['reqs']:,d} 步 / {tot['sessions']:,d} 个会话 | {tot['reqs']:,d} 步 / {tot['sessions']:,d} 个会话 |")
        print(f"| 新增输入 (Uncached Input) | {tot['uncached_in_1x']:,d} ({fmt_tokens_m(tot['uncached_in_1x'])}) | {tot['uncached_in_mx']:,d} ({fmt_tokens_m(tot['uncached_in_mx'])}) |")
        print(f"| 缓存读取 (Cache Read, 命中率 {tot['cache_hit_pct']:.2f}%) | {tot['cache_read_1x']:,d} ({fmt_tokens_m(tot['cache_read_1x'])}) | {tot['cache_read_mx']:,d} ({fmt_tokens_m(tot['cache_read_mx'])}) |")
        print(f"| 输出 (Output) | {tot['out_1x']:,d} ({fmt_tokens_m(tot['out_1x'])}) | {tot['out_mx']:,d} ({fmt_tokens_m(tot['out_mx'])}) |")
        print(
            f"| **总计 Token** | **{tot['total_1x']:,d} ({fmt_tokens_m(tot['total_1x'])})** | "
            f"**{tot['total_mx']:,d} ({fmt_tokens_m(tot['total_mx'])} / {fmt_tokens_cn(tot['total_mx'])})** |"
        )
        if has_cc:
            print(f"| 参考费用 (全量估算 / CC-Switch 已同步) | {fmt_usd(tot['est_cost_1x'], esc)} / {fmt_usd(tot['synced_cost_1x'], esc)} | **{fmt_usd(tot['est_cost_mx'], esc)}** / {fmt_usd(tot['synced_cost_mx'], esc)} |")
        else:
            print(f"| 参考费用 (全量估算) | {fmt_usd(tot['est_cost_1x'], esc)} | **{fmt_usd(tot['est_cost_mx'], esc)}** |")
        print()

    if tot_quota and not is_multi_account_table:
        q_range = fmt_quota_range_label(tot_quota["quota_min_tokens"], tot_quota["quota_max_tokens"])
        if args.today:
            pct_str = " / ".join(f"{t['label']} {t['used_pct']:.2f}%" for t in tot_quota["tiers"])
            print(
                f"> **今日周额度参考**：今日消耗 **{fmt_tokens_cn(tot_quota['used_neon_eq'])}** (`{fmt_tokens_m(tot_quota['used_neon_eq'])}`)，"
                f"占周目标（{q_range}等效 Neon）的 **{pct_str}**；查看完整周剩余额度请使用默认 7 天统计或 `--since <周起始日>`。\n"
            )
        else:
            sec += 1
            print(f"#### {sec}. 周额度监控（目标 {q_range}等效 Neon）")
            print(
                f"- **当前状态**：{tot_quota['status_badge']} {tot_quota['status_text']}"
                f" ｜ **当前已用**：**{fmt_tokens_cn(tot_quota['used_neon_eq'])}** (`{fmt_tokens_m(tot_quota['used_neon_eq'])}`)"
            )
            print()
            c_tag = fmt_mult(carbon_mult)
            h_tag = fmt_mult(hydrogen_mult)
            print(f"| 目标档位 | 已用进度 | 剩余 / 超出 | 约可用纯 Neon (`1x`) | 约可用纯 Carbon (`{c_tag}`) | 约可用纯 Hydrogen (`{h_tag}`) |")
            print("| :--- | ---: | ---: | ---: | ---: | ---: |")
            for tier in tot_quota["tiers"]:
                t_lbl = f"{tier['label']} (**{fmt_tokens_cn(tier['target_tokens'])}**)"
                rem = tier["remaining_tokens"]
                if rem >= 0:
                    rem_cell = f"剩 **{fmt_tokens_cn(rem)}** (`{fmt_tokens_m(rem)}`)"
                    n_cell = fmt_tokens_cn(tier["remaining_neon"])
                    c_cell = fmt_tokens_cn(tier["remaining_carbon"])
                    h_cell = fmt_tokens_cn(tier["remaining_hydrogen"])
                else:
                    over = -rem
                    rem_cell = f"超 **{fmt_tokens_cn(over)}** (`{fmt_tokens_m(over)}`)"
                    n_cell = "—"
                    c_cell = "—"
                    h_cell = "—"
                print(f"| {t_lbl} | {tier['used_pct']:.2f}% | {rem_cell} | {n_cell} | {c_cell} | {h_cell} |")
            print()

    if not filtered_steps:
        print("> 当前筛选区间内暂无已记录的模型 Token 消耗。")
    else:
        sec += 1
        print(f"#### {sec}. 分模型明细")
        print(f"| 模型 | 倍率 | 请求数 | 原始 Token (1x) | {weighted_col} | 占比 | 缓存命中率 | {cost_col} |")
        print("| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        models = sorted(
            {s["model"] for s in filtered_steps},
            key=lambda m: -aggregate_records([x for x in filtered_steps if x["model"] == m], carbon_mult, hydrogen_mult)["total_mx"],
        )
        for m in models:
            a = aggregate_records([s for s in filtered_steps if s["model"] == m], carbon_mult, hydrogen_mult)
            m_tag = fmt_mult(get_token_mult(m, carbon_mult, hydrogen_mult))
            share_pct = (a["total_mx"] / tot["total_mx"] * 100.0) if tot["total_mx"] > 0 else 0.0
            print(
                f"| `{m}` | {m_tag} | {a['reqs']:,d} | {fmt_tokens_m(a['total_1x'])} | "
                f"**{fmt_tokens_m(a['total_mx'])}** | {share_pct:.1f}% | {a['cache_hit_pct']:.2f}% | {fmt_usd(a['est_cost_mx'], esc)} |"
            )
        print()

        sec += 1
        print(f"#### {sec}. 分日期明细")
        print(f"| 日期 | 请求数 | 原始 Token (1x) | {weighted_col} | {cost_col} |")
        print("| :--- | ---: | ---: | ---: | ---: |")
        for day in sorted({s["day"] for s in filtered_steps}):
            a = aggregate_records([s for s in filtered_steps if s["day"] == day], carbon_mult, hydrogen_mult)
            print(
                f"| `{day}` | {a['reqs']:,d} | {fmt_tokens_m(a['total_1x'])} | "
                f"**{fmt_tokens_m(a['total_mx'])}** ({fmt_tokens_cn(a['total_mx'])}) | {fmt_usd(a['est_cost_mx'], esc)} |"
            )
        print()

        by_cid: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for s in filtered_steps:
            by_cid[s["session_id"]].append(s)
        top_cids = sorted(
            by_cid.items(),
            key=lambda kv: -aggregate_records(kv[1], carbon_mult, hydrogen_mult)["total_mx"],
        )[:5]
        if top_cids:
            sec += 1
            print(f"#### {sec}. Top 5 高消耗会话")
            print(f"| 会话 | 请求数 | 原始 Token (1x) | {weighted_col} | {cost_col} |")
            print("| :--- | ---: | ---: | ---: | ---: |")
            for cid, c_steps in top_cids:
                a = aggregate_records(c_steps, carbon_mult, hydrogen_mult)
                t = (titles.get(cid) or "无标题会话").replace("|", "\\|")
                if len(t) > 34:
                    t = t[:33] + "…"
                print(
                    f"| `{cid[:8]}` {t} | {a['reqs']:,d} | {fmt_tokens_m(a['total_1x'])} | "
                    f"**{fmt_tokens_m(a['total_mx'])}** | {fmt_usd(a['est_cost_mx'], esc)} |"
                )
            print()

    unaliased = [sc for sc in present_scopes if sc != PRE_TRACKING_KEY and sc not in aliases]
    if unaliased:
        print(f"> **提示**：检测到未命名账号标识 `{unaliased[0]}`，可运行 `--set-alias {unaliased[0]} 你的邮箱` 绑定备注名。")

    if mode == "current" and not args.include_untracked and pre_track_steps:
        pa = aggregate_records(pre_track_steps, carbon_mult, hydrogen_mult)
        lbl = "1x" if is_raw_mode else "等效 Neon"
        print(
            f"> **注**：所选时间窗口内另有切号追踪启用前（`{first_track_iso}` 之前）的未标记历史记录 "
            f"**{pa['reqs']:,d} 步 / {fmt_tokens_m(pa['total_mx'])} ({lbl}) / {fmt_usd(pa['est_cost_mx'], esc)}** 未计入当前账号；"
            f"如需一并查看可加 `--account all` 或 `--include-untracked`。"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
