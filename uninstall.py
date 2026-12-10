#!/usr/bin/env python3
"""Uninstaller for TokenLedger / agy-tokens background service and plugin (preserves account_switch_log.jsonl unless --purge)."""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--purge", action="store_true", help="同时删除 ~/.gemini/antigravity/account_tracking 历史切号记录")
    args = parser.parse_args()

    home = Path.home()
    if sys.platform == "darwin":
        uid = os.getuid()
        launch_agents = home / "Library" / "LaunchAgents"
        plists = set(launch_agents.glob("*.agy-account-tracker.plist"))
        default_plist = launch_agents / "com.agy-tokens.account-tracker.plist"
        if default_plist.exists():
            plists.add(default_plist)
        for plist in sorted(plists):
            label = plist.stem
            subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(plist)], check=False)
            plist.unlink()
            print(f"已移除 launchd 服务: {label}")
    elif sys.platform.startswith("linux"):
        subprocess.run(["systemctl", "--user", "disable", "--now", "agy-account-tracker.timer"], check=False)
    elif sys.platform == "win32":
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", "AntigravityAccountTracker"], check=False)

    plugin_dir = home / ".gemini" / "config" / "plugins" / "agy-tokens"
    if plugin_dir.exists():
        shutil.rmtree(plugin_dir)
        print(f"已卸载插件目录: {plugin_dir}")

    if args.purge:
        track_dir = home / ".gemini" / "antigravity" / "account_tracking"
        if track_dir.exists():
            shutil.rmtree(track_dir)
            print(f"已清理账号追踪记录: {track_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
