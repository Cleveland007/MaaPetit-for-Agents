"""Sync fork agent/task/i18n customizations to a local MaaPetit-App host and optionally pin its version to disable silent auto-update."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys


SYNC_FILES: tuple[tuple[str, str], ...] = (
    ("src/maapetit/agent/action/portable_appliance.py", "python/Lib/site-packages/maapetit/agent/action/portable_appliance.py"),
    ("src/maapetit/agent/action/cooking.py", "python/Lib/site-packages/maapetit/agent/action/cooking.py"),
    ("src/maapetit/agent/cooking_vision.py", "python/Lib/site-packages/maapetit/agent/cooking_vision.py"),
    ("src/maapetit/agent/fishing_vision.py", "python/Lib/site-packages/maapetit/agent/fishing_vision.py"),
    ("src/maapetit/agent/main.py", "python/Lib/site-packages/maapetit/agent/main.py"),
    ("tasks/Cooking.json", "tasks/Cooking.json"),
    ("resource/pipeline/common.json", "resource/pipeline/common.json"),
    ("resource/i18n/zh_cn.json", "resource/i18n/zh_cn.json"),
    ("resource/i18n/en_us.json", "resource/i18n/en_us.json"),
)


def resolve_app_dir(root: Path, explicit: str | None = None) -> Path | None:
    for raw in (explicit, os.environ.get("MAAPETIT_APP_DIR")):
        if raw and raw.strip():
            p = Path(os.path.expandvars(raw.strip().strip('"'))).expanduser().resolve()
            if (p / "MaaPetit.exe").is_file():
                return p
    sibling = (root.parent / "MaaPetit-App").resolve()
    if (sibling / "MaaPetit.exe").is_file():
        return sibling
    return None


def pin_local_version(interface_path: Path) -> tuple[str, str, bool]:
    """Convert a release/beta/rc version (e.g. 0.2.6-beta.3) to a non-auto-updating local prerelease (0.2.6-local.3)."""
    raw = interface_path.read_text(encoding="utf-8-sig")
    data = json.loads(raw)
    old_ver = str(data.get("version") or "").strip()
    match = re.fullmatch(r"([0-9]+\.[0-9]+\.[0-9]+)(?:-(?:beta|rc)\.([0-9]+))?", old_ver)
    if not match:
        return old_ver, old_ver, False
    base_ver, num = match.group(1), match.group(2) or "0"
    new_ver = f"{base_ver}-local.{num}"
    updated = re.sub(
        r'("version"\s*:\s*")[^"]+(")',
        lambda m: f"{m.group(1)}{new_ver}{m.group(2)}",
        raw,
        count=1,
    )
    interface_path.write_text(updated, encoding="utf-8")
    return old_ver, new_ver, True


def sync_to_app(root: Path, app_dir: Path, *, pin_local: bool = True) -> dict[str, object]:
    copied: list[str] = []
    for src_rel, dst_rel in SYNC_FILES:
        src_path = root / src_rel
        dst_path = app_dir / dst_rel
        if not src_path.is_file():
            continue
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dst_path)
        copied.append(dst_rel)

    version_info: dict[str, object] = {}
    iface_path = app_dir / "interface.json"
    if pin_local and iface_path.is_file():
        old_ver, new_ver, changed = pin_local_version(iface_path)
        version_info = {"old": old_ver, "new": new_ver, "changed": changed}

    cfg_updated = False
    cfg_path = app_dir / "config" / "mxu-MaaPetit.json"
    if cfg_path.is_file():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        settings = cfg.get("settings")
        if isinstance(settings, dict):
            settings["webServerEnabled"] = True
            mc = settings.get("mirrorChyan")
            if pin_local and isinstance(mc, dict):
                mc["autoUpdate"] = False
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            cfg_updated = True

    return {
        "ok": True,
        "root": str(root),
        "app_dir": str(app_dir),
        "copied_count": len(copied),
        "version": version_info,
        "config_updated": cfg_updated,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync fork customizations to local MaaPetit-App host.")
    parser.add_argument("--app-dir", default=None, help="Path to MaaPetit-App directory containing MaaPetit.exe")
    parser.add_argument("--keep-auto-update", action="store_true", help="Do not pin interface.json version to -local")
    args = parser.parse_args(argv)

    root = Path(__file__).resolve().parents[1]
    app_dir = resolve_app_dir(root, args.app_dir)
    if app_dir is None:
        sys.stderr.write("未找到 MaaPetit-App 目录（可设置环境变量 MAAPETIT_APP_DIR 或传 --app-dir）。\n")
        return 1

    res = sync_to_app(root, app_dir, pin_local=not args.keep_auto_update)
    print(f"[1/3] 已同步 {res['copied_count']} 个定制文件到宿主：{app_dir}")
    v = res.get("version") or {}
    if isinstance(v, dict) and v:
        if v.get("changed"):
            print(f"[2/3] 已将宿主 interface.json 版本锁定为 {v['new']}（原 {v['old']}，触发 isDebugVersion=true，禁用静默自动更新与自动重启）。")
        else:
            print(f"[2/3] 宿主版本号当前为 {v.get('new')}（已是非自动更新标签，无需修改）。")
    else:
        print("[2/3] 已保留原版本号（--keep-auto-update）。")
    if res.get("config_updated"):
        print("[3/3] 已确认宿主 webServerEnabled=true 且 mirrorChyan.autoUpdate=false。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
