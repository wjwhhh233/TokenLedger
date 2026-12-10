#!/usr/bin/env python3
"""
One-click cross-device installer for TokenLedger / agy-tokens (supports macOS, Linux, Windows).
1. Installs plugin to ~/.gemini/config/plugins/agy-tokens/
2. Initializes ~/.gemini/antigravity/account_tracking/ for the target device's active account
3. Registers lightweight 15-second background account-switch tracker (launchd on macOS, systemd timer on Linux, Task Scheduler on Windows)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path


COPY_IGNORE = shutil.ignore_patterns(
    ".git",
    ".github",
    ".gitignore",
    ".DS_Store",
    "__pycache__",
    "*.pyc",
    "*.pyo",
    "*.zip",
)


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


RECORD_SWITCH_TEMPLATE = """#!/usr/bin/env python3
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path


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
APP_SUPPORT = get_app_support_agy(HOME)
SCOPE_FILE = APP_SUPPORT / "credential-user-scope"
APP_STORAGE_FILE = APP_SUPPORT / "app_storage.json"
TRACK_DIR = HOME / ".gemini" / "antigravity" / "account_tracking"
LAST_FILE = TRACK_DIR / "last_scope"
ALIASES_FILE = TRACK_DIR / "account_aliases.json"
LOG_FILE = TRACK_DIR / "account_switch_log.jsonl"


def atomic_write_text(path: Path, content: str) -> None:
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def main() -> int:
    cur_scope = sys.argv[1].strip() if len(sys.argv) > 1 else ""
    if not cur_scope and SCOPE_FILE.exists():
        cur_scope = SCOPE_FILE.read_text(encoding="utf-8", errors="replace").strip()
    if not cur_scope:
        return 0

    TRACK_DIR.mkdir(parents=True, exist_ok=True)
    prev_scope = None
    if LAST_FILE.exists():
        prev_scope = LAST_FILE.read_text(encoding="utf-8", errors="replace").strip() or None
    if cur_scope == prev_scope:
        return 0

    now_ts = int(time.time())
    try:
        file_mtime = int(SCOPE_FILE.stat().st_mtime)
    except OSError:
        file_mtime = now_ts

    last_logged_ts = 0
    if LOG_FILE.exists():
        try:
            lines = [ln.strip() for ln in LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            if lines:
                last_logged_ts = int(json.loads(lines[-1]).get("ts_unix") or 0)
        except Exception:
            last_logged_ts = 0

    effective_ts = min(file_mtime, now_ts)
    if last_logged_ts and effective_ts < last_logged_ts:
        effective_ts = now_ts

    aliases = {}
    if ALIASES_FILE.exists():
        try:
            aliases = json.loads(ALIASES_FILE.read_text(encoding="utf-8"))
            if not isinstance(aliases, dict):
                aliases = {}
        except Exception:
            aliases = {}

    auto_email = aliases.get(cur_scope)
    if not auto_email and APP_STORAGE_FILE.exists():
        try:
            app_st = APP_STORAGE_FILE.stat()
            app_data = json.loads(APP_STORAGE_FILE.read_text(encoding="utf-8", errors="replace"))
            cand = (app_data.get("agy.onboarding.lastLoginUsername") or "").strip()
            used_lower = {str(v).strip().lower() for k, v in aliases.items() if k != cur_scope and v}
            if cand and cand.lower() not in used_lower and int(app_st.st_mtime) >= (file_mtime - 15):
                aliases[cur_scope] = cand
                auto_email = cand
                atomic_write_text(ALIASES_FILE, json.dumps(aliases, ensure_ascii=False, indent=2) + "\\n")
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
        "source": "background_tracker",
        "auto_email": auto_email,
    }
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\\n")
    atomic_write_text(LAST_FILE, cur_scope + "\\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


def main() -> int:
    home = Path.home()
    src_dir = Path(__file__).resolve().parent
    dest_plugin = home / ".gemini" / "config" / "plugins" / "agy-tokens"
    track_dir = home / ".gemini" / "antigravity" / "account_tracking"
    app_support = get_app_support_agy(home)
    scope_file = app_support / "credential-user-scope"
    app_storage = app_support / "app_storage.json"

    print(f"[1/3] 安装插件到: {dest_plugin}")
    dest_plugin.parent.mkdir(parents=True, exist_ok=True)
    if src_dir.resolve() != dest_plugin.resolve():
        if dest_plugin.exists():
            shutil.rmtree(dest_plugin)
        shutil.copytree(src_dir, dest_plugin, ignore=COPY_IGNORE)

    script_target = dest_plugin / "skills" / "agy-tokens" / "scripts" / "agy_tokens.py"
    if sys.platform != "win32":
        for p in (
            script_target,
            dest_plugin / "install.py",
            dest_plugin / "install.sh",
            dest_plugin / "uninstall.py",
        ):
            if p.exists():
                os.chmod(p, 0o755)

    print(f"[2/3] 初始化本机账号追踪目录: {track_dir}")
    track_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        os.chmod(track_dir, 0o700)

    record_py = track_dir / "record_switch.py"
    record_py.write_text(RECORD_SWITCH_TEMPLATE, encoding="utf-8")
    if sys.platform != "win32":
        os.chmod(record_py, 0o755)

    # Convenience symlink or copy
    convenience_py = track_dir / "agy_tokens.py"
    try:
        if convenience_py.exists() or convenience_py.is_symlink():
            convenience_py.unlink()
        convenience_py.symlink_to(script_target)
    except OSError:
        shutil.copy2(script_target, convenience_py)

    # Seed initial account from current device login if not yet tracked
    aliases_file = track_dir / "account_aliases.json"
    last_file = track_dir / "last_scope"
    log_file = track_dir / "account_switch_log.jsonl"

    cur_scope = scope_file.read_text(encoding="utf-8", errors="replace").strip() if scope_file.exists() else ""
    cur_email = ""
    if app_storage.exists():
        try:
            cur_email = (json.loads(app_storage.read_text(encoding="utf-8", errors="replace")).get("agy.onboarding.lastLoginUsername") or "").strip()
        except Exception:
            cur_email = ""

    aliases = {}
    if aliases_file.exists():
        try:
            aliases = json.loads(aliases_file.read_text(encoding="utf-8"))
        except Exception:
            aliases = {}
    if cur_scope and cur_email and cur_scope not in aliases:
        aliases[cur_scope] = cur_email
    aliases_file.write_text(json.dumps(aliases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if cur_scope and (not log_file.exists() or log_file.stat().st_size == 0):
        now_ts = int(time.time())
        try:
            init_ts = min(int(scope_file.stat().st_mtime), now_ts)
        except OSError:
            init_ts = now_ts
        init_entry = {
            "ts_unix": init_ts,
            "ts_iso": datetime.fromtimestamp(init_ts).astimezone().isoformat(timespec="seconds"),
            "detected_at_iso": datetime.fromtimestamp(now_ts).astimezone().isoformat(timespec="seconds"),
            "scope": cur_scope,
            "prev_scope": None,
            "source": "install_init",
            "auto_email": aliases.get(cur_scope),
        }
        log_file.write_text(json.dumps(init_entry, ensure_ascii=False) + "\n", encoding="utf-8")
        last_file.write_text(cur_scope + "\n", encoding="utf-8")
        print(f"      已识别当前设备登录账号: {aliases.get(cur_scope) or cur_scope}")

    print("[3/3] 配置后台无感切号追踪服务...")
    if sys.platform == "darwin":
        py_bin = sys.executable or "/usr/bin/python3"
        track_sh = track_dir / "track_scope.sh"
        track_sh.write_text(
            f"""#!/bin/sh
SCOPE_FILE="{scope_file}"
TRACK_DIR="{track_dir}"
LAST_FILE="$TRACK_DIR/last_scope"

[ -r "$SCOPE_FILE" ] || exit 0

cur_scope=""
IFS= read -r cur_scope < "$SCOPE_FILE" || true
cur_scope="${{cur_scope#"${{cur_scope%%[![:space:]]*}}"}}"
cur_scope="${{cur_scope%"${{cur_scope##*[![:space:]]}}"}}"
[ -n "$cur_scope" ] || exit 0

last_scope=""
if [ -r "$LAST_FILE" ]; then
    IFS= read -r last_scope < "$LAST_FILE" || true
    last_scope="${{last_scope#"${{last_scope%%[![:space:]]*}}"}}"
    last_scope="${{last_scope%"${{last_scope##*[![:space:]]}}"}}"
fi

[ "$cur_scope" = "$last_scope" ] && exit 0

exec "{py_bin}" "$TRACK_DIR/record_switch.py" "$cur_scope"
""",
            encoding="utf-8",
        )
        os.chmod(track_sh, 0o755)

        launch_agents = home / "Library" / "LaunchAgents"
        launch_agents.mkdir(parents=True, exist_ok=True)
        default_plist = launch_agents / "com.agy-tokens.account-tracker.plist"
        existing_plists = sorted(launch_agents.glob("*.agy-account-tracker.plist"))
        if default_plist.exists():
            label = "com.agy-tokens.account-tracker"
        elif existing_plists:
            label = existing_plists[0].stem
        else:
            label = "com.agy-tokens.account-tracker"
        plist_path = launch_agents / f"{label}.plist"
        plist_path.write_text(
            f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{label}</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/sh</string>
        <string>{track_sh}</string>
    </array>
    <key>StartInterval</key>
    <integer>15</integer>
    <key>RunAtLoad</key>
    <true/>
    <key>ProcessType</key>
    <string>Background</string>
    <key>LowPriorityIO</key>
    <true/>
    <key>Nice</key>
    <integer>10</integer>
    <key>StandardOutPath</key>
    <string>{track_dir / "tracker.log"}</string>
    <key>StandardErrorPath</key>
    <string>{track_dir / "tracker.err.log"}</string>
</dict>
</plist>
""",
            encoding="utf-8",
        )
        uid = os.getuid()
        subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(plist_path)], check=False, capture_output=True)
        subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist_path)], check=True)
        print(f"      macOS launchd 服务已启动 ({label}, 每 15 秒轻量检查)")
    elif sys.platform.startswith("linux"):
        py_bin = sys.executable or "/usr/bin/python3"
        track_sh = track_dir / "track_scope.sh"
        track_sh.write_text(
            f"""#!/bin/sh
SCOPE_FILE="{scope_file}"
TRACK_DIR="{track_dir}"
LAST_FILE="$TRACK_DIR/last_scope"
[ -r "$SCOPE_FILE" ] || exit 0
cur_scope=""
IFS= read -r cur_scope < "$SCOPE_FILE" || true
[ -n "$cur_scope" ] || exit 0
last_scope=""
[ -r "$LAST_FILE" ] && (IFS= read -r last_scope < "$LAST_FILE" || true)
[ "$cur_scope" = "$last_scope" ] && exit 0
exec "{py_bin}" "$TRACK_DIR/record_switch.py" "$cur_scope"
""",
            encoding="utf-8",
        )
        os.chmod(track_sh, 0o755)
        sysd_dir = home / ".config" / "systemd" / "user"
        sysd_dir.mkdir(parents=True, exist_ok=True)
        (sysd_dir / "agy-account-tracker.service").write_text(
            f"[Unit]\nDescription=Antigravity Account Switch Tracker\n\n[Service]\nType=oneshot\nExecStart=/bin/sh {track_sh}\n",
            encoding="utf-8",
        )
        (sysd_dir / "agy-account-tracker.timer").write_text(
            "[Unit]\nDescription=Run Antigravity Account Switch Tracker every 15s\n\n[Timer]\nOnBootSec=10s\nOnUnitActiveSec=15s\nAccuracySec=5s\n\n[Install]\nWantedBy=timers.target\n",
            encoding="utf-8",
        )
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
        subprocess.run(["systemctl", "--user", "enable", "--now", "agy-account-tracker.timer"], check=False)
        print("      Linux systemd --user 定时器已配置 (agy-account-tracker.timer)")
    elif sys.platform == "win32":
        py_bin = sys.executable
        subprocess.run(
            [
                "schtasks", "/Create", "/F",
                "/SC", "MINUTE", "/MO", "1",
                "/TN", "AntigravityAccountTracker",
                "/TR", f'"{py_bin}" "{record_py}"',
            ],
            check=False,
        )
        print("      Windows 计划任务已配置 (AntigravityAccountTracker)，且每次查询时均会自动同步最新账号")

    print("\n安装完成！打开 Antigravity 新对话直接输入 /agy-tokens 即可使用。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
