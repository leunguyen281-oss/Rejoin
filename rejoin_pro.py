import os
import re
import sys
import glob
import time
import json
import math
import shutil
import secrets
import sqlite3
import subprocess
from datetime import datetime
import requests
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.live import Live
from rich import box

console = Console()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "rejoin_pro_config.json")
PROFILES_DIR = os.path.join(BASE_DIR, "roblox_profiles")
SCREENSHOT_PATH = os.path.join(BASE_DIR, "webhook_screen.png")

ROBLOX_USERS_API = "https://users.roblox.com/v1/usernames/users"
ROBLOX_PRESENCE_API = "https://presence.roblox.com/v1/presence/users"

PRESET_GAMES = {
    "1": ("Blox Fruits", "2753915549"),
    "2": ("Anime Adventures", "8304191830"),
    "3": ("King Legacy", "4520749081"),
    "4": ("Bee Swarm Simulator", "1537690962"),
    "5": ("Pet Simulator 99", "8737899170"),
    "6": ("Project Slayers / Slayers 2", "16205713724"),
    "7": ("Murder Mystery 2", "142823291"),
    "8": ("Fisch", "16732694052"),
}

PRESENCE_TEXT = {
    0: "[red]Offline[/red]",
    1: "[yellow]Online (Menu)[/yellow]",
    2: "[green]In-Game[/green]",
    3: "[cyan]InStudio[/cyan]",
}

ASCII_BANNER = r"""[bold cyan]
  ██████╗ ███████╗     ██╗ ██████╗ ██╗███╗   ██╗
  ██╔══██╗██╔════╝     ██║██╔═══██╗██║████╗  ██║
  ██████╔╝█████╗       ██║██║   ██║██║██╔██╗ ██║
  ██╔══██╗██╔══╝  ██   ██║██║   ██║██║██║╚██╗██║
  ██║  ██║███████╗╚█████╔╝╚██████╔╝██║██║ ╚████║
  ╚═╝  ╚═╝╚══════╝ ╚════╝  ╚═════╝ ╚═╝╚═╝  ╚═══╝[/bold cyan]"""

# Biến toàn cục phục vụ tính CPU% từ /proc/stat
_prev_cpu = (0, 0)


# ==============================================================================
# 1. CẤU HÌNH & TIỆN ÍCH HỆ THỐNG ROOT
# ==============================================================================

def check_root() -> None:
    """Kiểm tra quyền Root UID=0."""
    if os.geteuid() != 0:
        console.print("[bold red]LỖI:[/bold red] Tool yêu cầu quyền Root (su -c).")
        console.print(
            '[cyan]su -c "export PATH=$PATH:/data/data/com.termux/files/usr/bin '
            '&& export TERM=xterm-256color && cd /sdcard/Download && python rejoin_pro.py"[/cyan]'
        )
        sys.exit(1)


def default_config() -> dict:
    return {
        "selected_packages": [],
        "package_configs": {},      # {pkg: {"game_url": "...", "user_id": int, "username": str}}
        "check_method": "online",   # "online" hoặc "heartbeat"
        "rejoin_interval_min": 120,
        "rest_after_interval_min": 0,
        "check_interval_sec": 15,
        "max_retries": 3,
        "retry_delay_sec": 30,
        "delay_open_tab_sec": 15,
        "launch_timeout_sec": 120,
        "heartbeat_timeout_sec": 120,
        "auto_clear_cache": True,
        "sequential_join": True,
        "auto_sort_tab": False,
        "auto_change_acc": False,
        "mask_username": True,
        "webhook": {
            "enabled": False,
            "url": "",
            "device_name": "UgPhone-01",
            "interval_min": 15,
            "send_screenshot": True,
        },
        "autoexec_dirs": [
            "/sdcard/Delta/Autoexecute",
            "/sdcard/Codex/Autoexec",
            "/sdcard/Arceus X/Autoexec",
        ],
    }


def load_config() -> dict:
    cfg = default_config()
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            for k, v in loaded.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> None:
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=4, ensure_ascii=False)


def run_cmd(cmd: list, timeout: int = 15) -> str:
    try:
        res = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=timeout
        )
        return res.stdout.strip()
    except Exception:
        return ""


def get_cpu_ram_stats() -> tuple:
    """Đọc % CPU và RAM (GB) trực tiếp từ /proc/stat và /proc/meminfo."""
    global _prev_cpu
    cpu_pct = 0.0
    try:
        with open("/proc/stat", "r", encoding="utf-8") as f:
            parts = [int(x) for x in f.readline().split()[1:9]]
        idle = parts[3] + parts[4]
        total = sum(parts)
        prev_idle, prev_total = _prev_cpu
        if prev_total > 0 and total > prev_total:
            cpu_pct = 100.0 * (1.0 - (idle - prev_idle) / (total - prev_total))
        _prev_cpu = (idle, total)
    except Exception:
        pass

    used_gb, total_gb = 0.0, 0.0
    try:
        mem = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                k, v = line.split(":", 1)
                mem[k.strip()] = int(v.strip().split()[0])
        t_kb = mem.get("MemTotal", 1)
        a_kb = mem.get("MemAvailable", mem.get("MemFree", 0))
        total_gb = t_kb / (1024 * 1024)
        used_gb = max(0, t_kb - a_kb) / (1024 * 1024)
    except Exception:
        pass

    return max(0.0, min(100.0, cpu_pct)), used_gb, total_gb


def mask_name(name: str, enabled: bool) -> str:
    if not enabled or not name or len(name) <= 4:
        return name
    return f"{name[:2]}***{name[-2:]}"


def fix_pkg_owner(pkg: str, target_path: str) -> None:
    """Khôi phục đúng UID/GID của ứng dụng Android sau khi Root ghi file vào /data/data."""
    try:
        st = os.stat(f"/data/data/{pkg}")
        os.chown(target_path, st.st_uid, st.st_gid)
    except Exception:
        pass


def print_header(cfg: dict) -> None:
    console.clear()
    console.print(ASCII_BANNER)
    method = "[yellow]ONLINE METHOD[/yellow]" if cfg["check_method"] == "online" else "[cyan]HEARTBEAT METHOD[/cyan]"
    wh = "[green]Enable[/green]" if cfg["webhook"]["enabled"] else "[red]Disable[/red]"
    sort_tab = "[green]Enable[/green]" if cfg["auto_sort_tab"] else "[red]Disable[/red]"
    chg_acc = "[green]Enable[/green]" if cfg["auto_change_acc"] else "[red]Disable[/red]"
    clr_cache = "[green]Enable[/green]" if cfg["auto_clear_cache"] else "[red]Disable[/red]"

    console.print("  [dim]>> Root Termux Pro | Full Automation <<[/dim]")
    console.print(f"  [bold]CHECK METHOD:[/bold] {method}")
    console.print(f"  [bold]WEBHOOK:[/bold] {wh} | [bold]AUTO CLEAR CACHE:[/bold] {clr_cache}")
    console.print(f"  [bold]AUTO SORT TAB:[/bold] {sort_tab} | [bold]AUTO CHANGE ACC:[/bold] {chg_acc}")
    console.print()


# ==============================================================================
# 2. QUÉT PACKAGE & NHẬN DIỆN ROBLOX CLONE
# ==============================================================================

def list_third_party_packages() -> list:
    out = run_cmd(["pm", "list", "packages", "-3"])
    pkgs = []
    for line in out.splitlines():
        if line.startswith("package:"):
            pkgs.append(line.replace("package:", "").strip())
    return sorted(pkgs)


def is_roblox_clone(pkg: str) -> bool:
    """Nhận diện Roblox gốc & các bản Clone bị đổi tên ngẫu nhiên (vd: aya.igenv9da)."""
    if "roblox" in pkg.lower():
        return True
    if os.path.exists(f"/data/data/{pkg}/files/appData/LocalStorage/appStorage.json"):
        return True
    # Kiểm tra thư viện native libroblox.so trong thư mục cài đặt APK
    apk_out = run_cmd(["pm", "path", pkg], timeout=5)
    for line in apk_out.splitlines():
        if line.startswith("package:"):
            apk_dir = os.path.dirname(line.replace("package:", "").strip())
            if glob.glob(os.path.join(apk_dir, "lib", "*", "libroblox.so")):
                return True
    return False


def read_account_info(pkg: str) -> tuple:
    """Đọc (user_id, username) từ appStorage.json của gói Roblox."""
    path = f"/data/data/{pkg}/files/appData/LocalStorage/appStorage.json"
    if not os.path.exists(path):
        return None, "Unknown"
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            data = json.load(f)
        uid_raw = str(data.get("UserId", "")).strip()
        uname = str(data.get("Username", "")).strip() or "Unknown"
        if uid_raw.isdigit() and int(uid_raw) > 0:
            return int(uid_raw), uname
    except Exception:
        pass
    return None, "Unknown"


def setup_packages_menu(cfg: dict) -> None:
    """Menu chọn package giống hệt trong video (Toggle số, A tự chọn, 0 lưu)."""
    all_pkgs = list_third_party_packages()
    selected = set(cfg.get("selected_packages", []))

    while True:
        print_header(cfg)
        console.print("[bold cyan]----------------- SETUP PACKAGE -----------------[/bold cyan]")
        for idx, pkg in enumerate(all_pkgs, 1):
            badge = "[bold green][ SELECTED ][/bold green]" if pkg in selected else "[red][   NONE   ][/red]"
            console.print(f"  {idx:>2} | {pkg:<32} {badge}")
        console.print(f"\n[*] {len(selected)} package(s) selected")
        console.print("[0] Save and exit")
        console.print("[A] Auto select Roblox / Clone packages")

        inp = console.input("\n[?] Enter index to toggle (0 = save & exit, A = auto): ").strip()
        if inp == "0":
            cfg["selected_packages"] = sorted(list(selected))
            for pkg in cfg["selected_packages"]:
                uid, uname = read_account_info(pkg)
                p_cfg = cfg["package_configs"].setdefault(pkg, {"game_url": "roblox://placeId=2753915549"})
                if uid:
                    p_cfg["user_id"] = uid
                    p_cfg["username"] = uname
            save_config(cfg)
            console.print(f"[green][+] Saved {len(selected)} package(s) to config![/green]")
            console.input("Enter to back...")
            break
        elif inp.lower() == "a":
            console.print("[yellow][*] Đang quét tìm Roblox & bản Clone (kể cả tên ngẫu nhiên)...[/yellow]")
            selected.clear()
            for pkg in all_pkgs:
                if is_roblox_clone(pkg):
                    selected.add(pkg)
            console.print(f"[green][+] Đã tự động chọn {len(selected)} gói Roblox![/green]")
            time.sleep(1.2)
        elif inp.isdigit():
            i = int(inp)
            if 1 <= i <= len(all_pkgs):
                pkg = all_pkgs[i - 1]
                if pkg in selected:
                    selected.remove(pkg)
                else:
                    selected.add(pkg)


# ==============================================================================
# 3. CẤU HÌNH GAME / PRIVATE SERVER
# ==============================================================================

def normalize_game_input(raw: str) -> str:
    raw = raw.strip()
    if raw.isdigit():
        return f"roblox://placeId={raw}"
    return raw


def prompt_game_selection(label: str) -> str:
    console.print("\n[bold cyan]---------------- SELECT GAMES ----------------[/bold cyan]")
    for k, (name, pid) in PRESET_GAMES.items():
        console.print(f"  [{k}] {name} ({pid})")
    console.print("  [0] Other game ID or private server link")

    ch = console.input(f"\nEnter your game for {label}: ").strip()
    if ch in PRESET_GAMES:
        return f"roblox://placeId={PRESET_GAMES[ch][1]}"
    raw = console.input("Enter your Place ID or Private Server link: ").strip()
    return normalize_game_input(raw)


def setup_game_menu(cfg: dict) -> None:
    pkgs = cfg.get("selected_packages", [])
    if not pkgs:
        console.print("[red]Chưa có package nào được chọn! Hãy vào mục [02] trước.[/red]")
        time.sleep(1.5)
        return

    console.print("\n[1] Set ID/link for each package")
    console.print("[2] Set ID/link for all packages")
    method = console.input("[?] Choose method (1/2): ").strip()

    if method == "2":
        url = prompt_game_selection("all packages")
        if url:
            for pkg in pkgs:
                cfg["package_configs"].setdefault(pkg, {})["game_url"] = url
            save_config(cfg)
            console.print(f"[green][+] Set {url} for all packages![/green]")
    elif method == "1":
        for pkg in pkgs:
            url = prompt_game_selection(pkg)
            if url:
                cfg["package_configs"].setdefault(pkg, {})["game_url"] = url
        save_config(cfg)
        console.print("[green][+] Saved game config for each package![/green]")

    console.input("Enter to back...")


# ==============================================================================
# 4. CỬA SỔ NỔI FREEFORM & AUTO SORT TAB (ANDROID ROOT)
# ==============================================================================

def get_screen_size() -> tuple:
    """Lấy độ phân giải thực tế của màn hình Android."""
    out = run_cmd(["wm", "size"])
    # Ưu tiên Override size nếu có, ngược lại lấy Physical size
    matches = re.findall(r"(\d+)x(\d+)", out)
    if matches:
        w, h = int(matches[-1][0]), int(matches[-1][1])
        return w, h
    return 1080, 1920


def enable_freeform_mode() -> None:
    """Bật tính năng cửa sổ nổi Freeform trên hệ thống Android."""
    run_cmd(["settings", "put", "global", "enable_freeform_support", "1"])
    run_cmd(["settings", "put", "global", "force_resizable_activities", "1"])


def find_task_id(pkg: str) -> str:
    """Tìm Task ID đang chạy của gói ứng dụng để resize vị trí cửa sổ."""
    for cmd in (["am", "stack", "list"], ["dumpsys", "activity", "activities"]):
        out = run_cmd(cmd, timeout=6)
        if not out:
            continue
        for line in out.splitlines():
            if pkg in line:
                m = re.search(r"taskId=(\d+)|#(\d+)\s+A=|id=(\d+)", line)
                if m:
                    for g in m.groups():
                        if g:
                            return g
    return ""


def compute_grid_bounds(index: int, total: int, sw: int, sh: int) -> tuple:
    """Tính tọa độ (left, top, right, bottom) chia lưới đều cho N cửa sổ."""
    cols = max(1, math.ceil(math.sqrt(total)))
    rows = max(1, math.ceil(total / cols))
    r = index // cols
    c = index % cols
    # Chừa viền trên 60px tránh thanh trạng thái Android
    top_margin = 60
    usable_h = max(200, sh - top_margin)
    cell_w = sw // cols
    cell_h = usable_h // rows
    left = c * cell_w
    top = top_margin + r * cell_h
    right = left + cell_w
    bottom = top + cell_h
    return left, top, right, bottom


def clear_cache(pkg: str) -> None:
    for sub in ("cache", "code_cache"):
        d = f"/data/data/{pkg}/{sub}"
        if os.path.isdir(d):
            for entry in os.listdir(d):
                p = os.path.join(d, entry)
                try:
                    if os.path.isdir(p):
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        os.remove(p)
                except Exception:
                    pass


def close_package(pkg: str) -> None:
    run_cmd(["am", "force-stop", pkg])


def launch_package(pkg: str, game_url: str, cfg: dict, tab_index: int = 0, total_tabs: int = 1) -> None:
    """Đóng sạch, dọn cache (nếu bật), mở app vào đúng map và xếp cửa sổ nổi (nếu bật Auto Sort Tab)."""
    close_package(pkg)
    time.sleep(1.0)
    if cfg.get("auto_clear_cache", True):
        clear_cache(pkg)

    cmd = ["am", "start"]
    if cfg.get("auto_sort_tab", False):
        enable_freeform_mode()
        cmd += ["--windowingMode", "5"]

    cmd += ["-a", "android.intent.action.VIEW", "-d", game_url, "-p", pkg]
    run_cmd(cmd, timeout=15)

    # Nếu bật Auto Sort Tab, đợi app lên Task rồi căn chỉnh vào đúng ô lưới
    if cfg.get("auto_sort_tab", False):
        time.sleep(2.5)
        tid = find_task_id(pkg)
        if tid:
            sw, sh = get_screen_size()
            l, t, r, b = compute_grid_bounds(tab_index, total_tabs, sw, sh)
            run_cmd(["am", "task", "resize", tid, str(l), str(t), str(r), str(b)])


# ==============================================================================
# 5. DISCORD WEBHOOK & CHỤP ẢNH MÀN HÌNH
# ==============================================================================

def send_webhook_report(cfg: dict, runtime: dict, uptime_str: str) -> None:
    wh = cfg.get("webhook", {})
    url = wh.get("url", "").strip()
    if not wh.get("enabled") or not url:
        return

    cpu_pct, used_gb, total_gb = get_cpu_ram_stats()
    lines = []
    for pkg, st in runtime.items():
        clean_status = re.sub(r"\[/?[^\]]+\]", "", st.get("status", ""))
        lines.append(f"• `{pkg}` | **{st.get('username')}** -> {clean_status} (Rejoins: {st.get('rejoins', 0)})")

    payload = {
        "embeds": [
            {
                "title": f"Auto Rejoin Report - {wh.get('device_name', 'Android')}",
                "color": 3066993,
                "description": "\n".join(lines) if lines else "Không có gói nào.",
                "fields": [
                    {"name": "CPU", "value": f"{cpu_pct:.1f}%", "inline": True},
                    {"name": "RAM", "value": f"{used_gb:.2f} / {total_gb:.2f} GB", "inline": True},
                    {"name": "Uptime", "value": uptime_str, "inline": True},
                ],
                "timestamp": datetime.utcnow().isoformat() + "Z",
            }
        ]
    }

    try:
        if wh.get("send_screenshot", True):
            run_cmd(["screencap", "-p", SCREENSHOT_PATH], timeout=10)
            if os.path.exists(SCREENSHOT_PATH):
                payload["embeds"][0]["image"] = {"url": "attachment://screen.png"}
                with open(SCREENSHOT_PATH, "rb") as img:
                    requests.post(
                        url,
                        data={"payload_json": json.dumps(payload)},
                        files={"file": ("screen.png", img, "image/png")},
                        timeout=20,
                    )
                return
        requests.post(url, json=payload, timeout=15)
    except Exception:
        pass


def setup_webhook_menu(cfg: dict) -> None:
    wh = cfg["webhook"]
    print_header(cfg)
    console.print("[bold cyan]--- SETUP DISCORD WEBHOOK ---[/bold cyan]")
    console.print(f"1. Bật/Tắt Webhook (Hiện tại: {wh['enabled']})")
    console.print(f"2. Đặt Webhook URL")
    console.print(f"3. Tên thiết bị ({wh['device_name']})")
    console.print(f"4. Chu kỳ gửi phút ({wh['interval_min']}m)")
    console.print(f"5. Bật/Tắt gửi ảnh màn hình ({wh['send_screenshot']})")
    console.print("6. Gửi thử Webhook ngay")
    console.print("0. Quay lại")

    ch = console.input("\nChọn: ").strip()
    if ch == "1":
        wh["enabled"] = not wh["enabled"]
    elif ch == "2":
        wh["url"] = console.input("Dán Discord Webhook URL: ").strip()
    elif ch == "3":
        name = console.input("Nhập tên máy: ").strip()
        if name:
            wh["device_name"] = name
    elif ch == "4":
        v = console.input("Chu kỳ gửi (phút): ").strip()
        if v.isdigit():
            wh["interval_min"] = max(1, int(v))
    elif ch == "5":
        wh["send_screenshot"] = not wh["send_screenshot"]
    elif ch == "6":
        send_webhook_report(cfg, {}, "00:00:00")
        console.print("[green]Đã gửi thử Webhook![/green]")
        time.sleep(1.2)
    save_config(cfg)


# ==============================================================================
# 6. QUẢN LÝ COOKIE / PROFILE / ĐĂNG XUẤT / AUTO CHANGE ACCOUNT
# ==============================================================================

def get_cookie_db_path(pkg: str) -> str:
    return f"/data/data/{pkg}/app_webview/Default/Cookies"


def read_roblosecurity_cookie(pkg: str) -> str:
    db = get_cookie_db_path(pkg)
    if not os.path.exists(db):
        return ""
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        cur = conn.cursor()
        cur.execute("SELECT value FROM cookies WHERE name='.ROBLOSECURITY' LIMIT 1")
        row = cur.fetchone()
        conn.close()
        return row[0] if row and row[0] else ""
    except Exception:
        return ""


def inject_roblosecurity_cookie(pkg: str, cookie_val: str) -> bool:
    """Chèn cookie .ROBLOSECURITY trực tiếp vào SQLite WebView của gói Roblox."""
    close_package(pkg)
    time.sleep(1)
    db = get_cookie_db_path(pkg)
    if not os.path.exists(db):
        console.print(f"[red]Không tìm thấy DB Cookies của {pkg} (hãy mở app ít nhất 1 lần trước).[/red]")
        return False
    try:
        conn = sqlite3.connect(db)
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(cookies)")
        cols = [r[1] for r in cur.fetchall()]

        cur.execute("DELETE FROM cookies WHERE name='.ROBLOSECURITY'")
        now_chrome = int((time.time() + 11644473600) * 1_000_000)
        exp_chrome = now_chrome + (365 * 24 * 3600 * 1_000_000)

        defaults = {
            "creation_utc": now_chrome,
            "host_key": ".roblox.com",
            "top_frame_site_key": "",
            "name": ".ROBLOSECURITY",
            "value": cookie_val.strip(),
            "encrypted_value": b"",
            "path": "/",
            "expires_utc": exp_chrome,
            "is_secure": 1,
            "is_httponly": 1,
            "last_access_utc": now_chrome,
            "has_expires": 1,
            "is_persistent": 1,
            "priority": 1,
            "samesite": -1,
            "source_scheme": 2,
            "source_port": 443,
            "is_same_party": 0,
            "last_update_utc": now_chrome,
        }
        insert_cols = [c for c in cols if c in defaults]
        placeholders = ",".join(["?"] * len(insert_cols))
        values = [defaults[c] for c in insert_cols]

        cur.execute(f"INSERT INTO cookies ({','.join(insert_cols)}) VALUES ({placeholders})", values)
        conn.commit()
        conn.close()
        fix_pkg_owner(pkg, db)
        return True
    except Exception as e:
        console.print(f"[red]Lỗi inject cookie: {e}[/red]")
        return False


def logout_package(pkg: str) -> None:
    """Đăng xuất hoàn toàn tài khoản khỏi gói Roblox."""
    close_package(pkg)
    time.sleep(0.5)
    targets = [
        f"/data/data/{pkg}/app_webview/Default/Cookies",
        f"/data/data/{pkg}/app_webview/Default/Cookies-journal",
        f"/data/data/{pkg}/files/appData/LocalStorage/appStorage.json",
    ]
    for t in targets:
        if os.path.exists(t):
            try:
                os.remove(t)
            except Exception:
                pass


def backup_account_profile(pkg: str, profile_name: str) -> bool:
    """Sao lưu nguyên bộ Cookies + appStorage.json để dùng cho Auto Change Account."""
    close_package(pkg)
    time.sleep(0.5)
    dest = os.path.join(PROFILES_DIR, profile_name)
    os.makedirs(dest, exist_ok=True)
    ok = False
    c_src = get_cookie_db_path(pkg)
    s_src = f"/data/data/{pkg}/files/appData/LocalStorage/appStorage.json"
    if os.path.exists(c_src):
        shutil.copy2(c_src, os.path.join(dest, "Cookies"))
        ok = True
    if os.path.exists(s_src):
        shutil.copy2(s_src, os.path.join(dest, "appStorage.json"))
        ok = True
    return ok


def restore_account_profile(pkg: str, profile_name: str) -> bool:
    """Khôi phục Profile tài khoản đã lưu vào gói Roblox và căn chỉnh đúng quyền UID."""
    close_package(pkg)
    time.sleep(0.5)
    src = os.path.join(PROFILES_DIR, profile_name)
    if not os.path.isdir(src):
        return False
    c_bak = os.path.join(src, "Cookies")
    s_bak = os.path.join(src, "appStorage.json")
    if os.path.exists(c_bak):
        c_dst = get_cookie_db_path(pkg)
        os.makedirs(os.path.dirname(c_dst), exist_ok=True)
        shutil.copy2(c_bak, c_dst)
        fix_pkg_owner(pkg, c_dst)
    if os.path.exists(s_bak):
        s_dst = f"/data/data/{pkg}/files/appData/LocalStorage/appStorage.json"
        os.makedirs(os.path.dirname(s_dst), exist_ok=True)
        shutil.copy2(s_bak, s_dst)
        fix_pkg_owner(pkg, s_dst)
    return True


def account_manager_menu(cfg: dict) -> None:
    pkgs = cfg.get("selected_packages", [])
    print_header(cfg)
    console.print("[bold cyan]--- QUẢN LÝ COOKIE & TÀI KHOẢN ---[/bold cyan]")
    console.print("1. Lấy & xuất Cookie (.ROBLOSECURITY) của các gói đã chọn")
    console.print("2. Đăng nhập bằng Cookie (.ROBLOSECURITY)")
    console.print("3. Lưu Profile hiện tại (dùng cho Auto Change Account)")
    console.print("4. Đăng xuất (Log out) 1 gói hoặc tất cả gói")
    console.print("0. Quay lại")

    ch = console.input("\nChọn: ").strip()
    if ch == "1":
        out_path = os.path.join(BASE_DIR, "exported_cookies.txt")
        lines = []
        for pkg in pkgs:
            _, uname = read_account_info(pkg)
            ck = read_roblosecurity_cookie(pkg)
            status = "OK" if ck else "Không đọc được (có thể đã mã hóa Keystore)"
            console.print(f"  {pkg} ({uname}): {status}")
            if ck:
                lines.append(f"{pkg}|{uname}|{ck}")
        if lines:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            console.print(f"[green]Đã xuất ra {out_path}[/green]")
        console.input("Enter to back...")
    elif ch == "2":
        for i, pkg in enumerate(pkgs, 1):
            console.print(f"  [{i}] {pkg}")
        sel = console.input("Chọn số thứ tự gói: ").strip()
        if sel.isdigit() and 1 <= int(sel) <= len(pkgs):
            pkg = pkgs[int(sel) - 1]
            ck = console.input("Dán chuỗi cookie (_|WARNING:-DO-NOT-SHARE...): ").strip()
            if ck and inject_roblosecurity_cookie(pkg, ck):
                console.print(f"[green]Đã chèn cookie thành công vào {pkg}![/green]")
        console.input("Enter to back...")
    elif ch == "3":
        for i, pkg in enumerate(pkgs, 1):
            _, uname = read_account_info(pkg)
            console.print(f"  [{i}] {pkg} ({uname})")
        sel = console.input("Chọn gói cần lưu Profile: ").strip()
        if sel.isdigit() and 1 <= int(sel) <= len(pkgs):
            pkg = pkgs[int(sel) - 1]
            _, uname = read_account_info(pkg)
            pname = console.input(f"Đặt tên Profile [{uname}]: ").strip() or uname
            if backup_account_profile(pkg, pname):
                console.print(f"[green]Đã lưu Profile '{pname}' vào {PROFILES_DIR}[/green]")
        console.input("Enter to back...")
    elif ch == "4":
        confirm = console.input("Đăng xuất TẤT CẢ các gói đã chọn? (y/n): ").strip().lower()
        if confirm == "y":
            for pkg in pkgs:
                logout_package(pkg)
                console.print(f"[yellow]Đã đăng xuất {pkg}[/yellow]")
        console.input("Enter to back...")


# ==============================================================================
# 7. AUTOEXECUTE SYNC, ANDROID ID & TẢI GOFILE
# ==============================================================================

def setup_autoexecute_menu(cfg: dict) -> None:
    print_header(cfg)
    console.print("[bold cyan]--- SETUP AUTOEXECUTE SCRIPT ---[/bold cyan]")
    console.print("Thư mục đích hiện có:")
    for d in cfg["autoexec_dirs"]:
        console.print(f"  • {d}")
    console.print("\n1. Copy file .lua từ /sdcard/Download vào toàn bộ thư mục Autoexec")
    console.print("2. Tạo trực tiếp file script.lua bằng cách dán nội dung / URL")
    console.print("3. Thêm đường dẫn thư mục Autoexec mới")
    console.print("0. Quay lại")

    ch = console.input("\nChọn: ").strip()
    if ch == "1":
        src = console.input("Nhập tên file trong /sdcard/Download (vd: farm.lua): ").strip()
        src_path = os.path.join(BASE_DIR, src) if not os.path.isabs(src) else src
        if os.path.exists(src_path):
            for d in cfg["autoexec_dirs"]:
                os.makedirs(d, exist_ok=True)
                shutil.copy2(src_path, os.path.join(d, os.path.basename(src_path)))
            console.print("[green]Đã đồng bộ file script thành công![/green]")
        else:
            console.print("[red]Không tìm thấy file nguồn![/red]")
        time.sleep(1.5)
    elif ch == "2":
        fname = console.input("Đặt tên file (vd: auto.lua): ").strip() or "auto.lua"
        content = console.input("Nhập nội dung 1 dòng (vd: loadstring(game:HttpGet('...'))()): ").strip()
        if content:
            for d in cfg["autoexec_dirs"]:
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, fname), "w", encoding="utf-8") as f:
                    f.write(content + "\n")
            console.print("[green]Đã ghi script vào toàn bộ thư mục Autoexec![/green]")
        time.sleep(1.5)
    elif ch == "3":
        new_d = console.input("Nhập đường dẫn thư mục: ").strip()
        if new_d and new_d not in cfg["autoexec_dirs"]:
            cfg["autoexec_dirs"].append(new_d)
            save_config(cfg)


def change_android_id() -> None:
    old_id = run_cmd(["settings", "get", "secure", "android_id"])
    new_id = secrets.token_hex(8)
    run_cmd(["settings", "put", "secure", "android_id", new_id])
    console.print(f"[yellow]Android ID cũ:[/yellow] {old_id}")
    console.print(f"[green]Android ID mới:[/green] {new_id}")
    console.input("Enter to back...")


def download_from_gofile_or_url() -> None:
    """Tự động lấy link tải từ GoFile API v2 hoặc tải trực tiếp bất kỳ URL nào về /sdcard/Download."""
    url = console.input("\nDán link GoFile (https://gofile.io/d/xxxx) hoặc link tải trực tiếp: ").strip()
    if not url:
        return

    try:
        if "gofile.io/d/" in url:
            content_id = url.split("gofile.io/d/")[1].split("/")[0].split("?")[0]
            console.print(f"[yellow][*] Đang lấy Guest Token GoFile cho ID: {content_id}...[/yellow]")
            acc_res = requests.post("https://api.gofile.io/accounts", timeout=15).json()
            token = acc_res["data"]["token"]

            headers = {"Authorization": f"Bearer {token}", "Cookie": f"accountToken={token}"}
            info = requests.get(
                f"https://api.gofile.io/contents/{content_id}?wt=4fd6sg89d7s6",
                headers=headers,
                timeout=15,
            ).json()

            children = info.get("data", {}).get("children", {})
            if not children:
                console.print("[red]Không tìm thấy file nào trong link GoFile này.[/red]")
                console.input("Enter to back...")
                return

            for item in children.values():
                if item.get("type") == "file":
                    fname = item.get("name", "downloaded.bin")
                    dlink = item.get("link")
                    out_path = os.path.join(BASE_DIR, fname)
                    console.print(f"[cyan]Đang tải: {fname}...[/cyan]")
                    with requests.get(dlink, headers=headers, stream=True, timeout=60) as r:
                        r.raise_for_status()
                        with open(out_path, "wb") as f:
                            for chunk in r.iter_content(chunk_size=65536):
                                if chunk:
                                    f.write(chunk)
                    console.print(f"[green][+] Đã tải xong: {out_path}[/green]")
        else:
            fname = url.split("/")[-1].split("?")[0] or "download.bin"
            out_path = os.path.join(BASE_DIR, fname)
            console.print(f"[cyan]Đang tải trực tiếp: {fname}...[/cyan]")
            with requests.get(url, stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(out_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
            console.print(f"[green][+] Đã tải xong: {out_path}[/green]")
    except Exception as e:
        console.print(f"[red]Lỗi tải file: {e}[/red]")
    console.input("Enter to back...")


# ==============================================================================
# 8. BẢNG SET CONFIG TOOL & CHỌN PHƯƠNG THỨC CHECK
# ==============================================================================

def set_config_tool_menu(cfg: dict) -> None:
    while True:
        print_header(cfg)
        console.print("[bold cyan]---------------- SET CONFIG TOOL ----------------[/bold cyan]")
        console.print(f"  [1]  Rejoin interval        : [yellow]{cfg['rejoin_interval_min']} minutes[/yellow]")
        console.print(f"  [2]  Resting after interval : [yellow]{cfg['rest_after_interval_min']} minutes[/yellow]")
        console.print(f"  [3]  Check interval         : [yellow]{cfg['check_interval_sec']} seconds[/yellow]")
        console.print(f"  [4]  Max retries            : [yellow]{cfg['max_retries']}[/yellow]")
        console.print(f"  [5]  Retry delay            : [yellow]{cfg['retry_delay_sec']} seconds[/yellow]")
        console.print(f"  [6]  Delay open tab         : [yellow]{cfg['delay_open_tab_sec']} seconds[/yellow]")
        console.print(f"  [7]  Launch timeout         : [yellow]{cfg['launch_timeout_sec']} seconds[/yellow]")
        console.print(f"  [8]  Heartbeat timeout      : [yellow]{cfg['heartbeat_timeout_sec']} seconds[/yellow]")
        console.print(f"  [9]  Auto clear cache       : [{'green' if cfg['auto_clear_cache'] else 'red'}]{cfg['auto_clear_cache']}[/]")
        console.print(f"  [10] Sequential Join        : [{'green' if cfg['sequential_join'] else 'red'}]{cfg['sequential_join']}[/]")
        console.print(f"  [11] Mask Username (ka***10): [{'green' if cfg['mask_username'] else 'red'}]{cfg['mask_username']}[/]")
        console.print("  [0]  Save and exit")

        ch = console.input("\nEnter choice: ").strip()
        if ch == "0":
            save_config(cfg)
            console.print("[green][+] Config saved![/green]")
            console.input("Enter to back...")
            break
        elif ch == "1":
            v = console.input("Rejoin interval (minutes, 0 = tắt): ").strip()
            if v.isdigit():
                cfg["rejoin_interval_min"] = int(v)
        elif ch == "2":
            v = console.input("Resting minutes sau mỗi chu kỳ: ").strip()
            if v.isdigit():
                cfg["rest_after_interval_min"] = int(v)
        elif ch == "3":
            v = console.input("Check interval (giây): ").strip()
            if v.isdigit():
                cfg["check_interval_sec"] = max(5, int(v))
        elif ch == "4":
            v = console.input("Max retries: ").strip()
            if v.isdigit():
                cfg["max_retries"] = max(1, int(v))
        elif ch == "5":
            v = console.input("Retry delay (giây): ").strip()
            if v.isdigit():
                cfg["retry_delay_sec"] = max(5, int(v))
        elif ch == "6":
            v = console.input("Delay open tab (giây): ").strip()
            if v.isdigit():
                cfg["delay_open_tab_sec"] = max(2, int(v))
        elif ch == "7":
            v = console.input("Launch timeout (giây): ").strip()
            if v.isdigit():
                cfg["launch_timeout_sec"] = max(30, int(v))
        elif ch == "8":
            v = console.input("Heartbeat timeout (giây): ").strip()
            if v.isdigit():
                cfg["heartbeat_timeout_sec"] = max(30, int(v))
        elif ch == "9":
            cfg["auto_clear_cache"] = not cfg["auto_clear_cache"]
        elif ch == "10":
            cfg["sequential_join"] = not cfg["sequential_join"]
        elif ch == "11":
            cfg["mask_username"] = not cfg["mask_username"]


def select_check_method_menu(cfg: dict) -> None:
    console.print("\n[1] Online Method (Roblox Presence API + PID)")
    console.print("[2] Heartbeat File Method (Kiểm tra file /sdcard/Download/hb_<package>.txt)")
    ch = console.input("Chọn phương thức (1/2): ").strip()
    if ch == "1":
        cfg["check_method"] = "online"
    elif ch == "2":
        cfg["check_method"] = "heartbeat"
    save_config(cfg)


# ==============================================================================
# 9. VÒNG LẶP CHÍNH AUTO REJOIN + LIVE DASHBOARD
# ==============================================================================

def fetch_presences(user_ids: list) -> dict:
    if not user_ids:
        return {}
    try:
        resp = requests.post(ROBLOX_PRESENCE_API, json={"userIds": user_ids}, timeout=12)
        resp.raise_for_status()
        return {
            int(item["userId"]): int(item.get("userPresenceType", 0))
            for item in resp.json().get("userPresences", [])
        }
    except Exception:
        return {}


def is_pid_alive(pkg: str) -> bool:
    return bool(run_cmd(["pidof", pkg], timeout=4))


def is_heartbeat_alive(pkg: str, timeout_sec: int) -> bool:
    hb_file = os.path.join(BASE_DIR, f"hb_{pkg}.txt")
    if not os.path.exists(hb_file):
        return False
    return (time.time() - os.path.getmtime(hb_file)) <= timeout_sec


def fmt_uptime(start_ts: float) -> str:
    s = int(time.time() - start_ts)
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def build_live_view(cfg: dict, runtime: dict, start_ts: float, log_line: str) -> Panel:
    cpu_pct, used_gb, total_gb = get_cpu_ram_stats()
    table = Table(box=box.MINIMAL_DOUBLE_HEAD, expand=True, border_style="bright_blue")
    table.add_column("No", justify="center", width=3)
    table.add_column("Username", style="bold white")
    table.add_column("Package", style="cyan")
    table.add_column("Status", justify="center")
    table.add_column("Game", style="dim", overflow="ellipsis")

    for idx, pkg in enumerate(cfg["selected_packages"], 1):
        st = runtime[pkg]
        uname = mask_name(st["username"], cfg.get("mask_username", True))
        table.add_row(str(idx), uname, pkg, st["status"], st["game_url"][:26])

    top_info = (
        f"[bold green]CPU Usage:[/bold green] {cpu_pct:.1f}%  |  "
        f"[bold magenta]Ram Usage:[/bold magenta] {used_gb:.2f} / {total_gb:.2f} GB  |  "
        f"[bold yellow]Uptime:[/bold yellow] {fmt_uptime(start_ts)}"
    )
    return Panel(
        table,
        title=top_info,
        subtitle=f"[cyan]{log_line}[/cyan]",
        border_style="green",
    )


def rotate_profiles_if_enabled(cfg: dict, profile_cursor: int) -> int:
    if not cfg.get("auto_change_acc") or not os.path.isdir(PROFILES_DIR):
        return profile_cursor
    profiles = sorted([d for d in os.listdir(PROFILES_DIR) if os.path.isdir(os.path.join(PROFILES_DIR, d))])
    if not profiles:
        return profile_cursor
    for pkg in cfg["selected_packages"]:
        chosen = profiles[profile_cursor % len(profiles)]
        restore_account_profile(pkg, chosen)
        uid, uname = read_account_info(pkg)
        cfg["package_configs"].setdefault(pkg, {})["user_id"] = uid
        cfg["package_configs"][pkg]["username"] = uname
        profile_cursor += 1
    return profile_cursor


def start_auto_rejoin(cfg: dict) -> None:
    pkgs = cfg.get("selected_packages", [])
    if not pkgs:
        console.print("[red]Chưa chọn gói Roblox nào! Vào mục [02] để chọn trước.[/red]")
        time.sleep(1.5)
        return

    default_iv = cfg.get("rejoin_interval_min", 120)
    inp = console.input(f"\n[*] Default: {default_iv} minutes\n[?] Enter rejoin interval (minutes): ").strip()
    if inp.isdigit():
        cfg["rejoin_interval_min"] = int(inp)
        save_config(cfg)

    rejoin_iv_sec = cfg["rejoin_interval_min"] * 60
    rest_sec = cfg["rest_after_interval_min"] * 60
    check_iv = cfg["check_interval_sec"]
    max_retries = cfg["max_retries"]
    retry_delay = cfg["retry_delay_sec"]
    open_delay = cfg["delay_open_tab_sec"]
    launch_timeout = cfg["launch_timeout_sec"]
    hb_timeout = cfg["heartbeat_timeout_sec"]

    # Đóng tất cả các tab cũ trước khi khởi chạy phiên mới (y hệt video)
    for pkg in pkgs:
        close_package(pkg)
        console.print(f"[green]Closed successfully {pkg}[/green]")
    time.sleep(1)

    runtime = {}
    for pkg in pkgs:
        uid, uname = read_account_info(pkg)
        pcfg = cfg["package_configs"].setdefault(pkg, {})
        if uid:
            pcfg["user_id"] = uid
            pcfg["username"] = uname
        runtime[pkg] = {
            "user_id": pcfg.get("user_id"),
            "username": pcfg.get("username", "Unknown"),
            "game_url": pcfg.get("game_url", "roblox://placeId=2753915549"),
            "status": "[yellow]Pending[/yellow]",
            "retries": 0,
            "rejoins": 0,
            "last_launch": 0.0,
        }

    start_ts = time.time()
    last_full_rejoin = start_ts
    last_webhook_ts = start_ts
    profile_cursor = 0
    log_line = "Initializing Auto Rejoin..."

    try:
        with Live(build_live_view(cfg, runtime, start_ts, log_line), console=console, refresh_per_second=2) as live:
            # Khởi chạy toàn bộ tab lần đầu
            total_tabs = len(pkgs)
            for idx, pkg in enumerate(pkgs):
                runtime[pkg]["status"] = "[bold cyan]Launching[/bold cyan]"
                log_line = f"Launching game for package {pkg}, delay {open_delay}s"
                live.update(build_live_view(cfg, runtime, start_ts, log_line))

                launch_package(pkg, runtime[pkg]["game_url"], cfg, idx, total_tabs)
                runtime[pkg]["last_launch"] = time.time()
                runtime[pkg]["status"] = "[green]Running[/green]"
                live.update(build_live_view(cfg, runtime, start_ts, log_line))

                if cfg.get("sequential_join", True) and idx < total_tabs - 1:
                    for remain in range(open_delay, 0, -1):
                        log_line = f"Launching {pkg} done | Next tab in {remain}s..."
                        live.update(build_live_view(cfg, runtime, start_ts, log_line))
                        time.sleep(1)

            # Vòng lặp theo dõi liên tục
            while True:
                now = time.time()

                # Kiểm tra chu kỳ Rejoin Interval định kỳ (chống tràn RAM / xoay tài khoản)
                if rejoin_iv_sec > 0 and (now - last_full_rejoin) >= rejoin_iv_sec:
                    log_line = "Reached Rejoin Interval -> Restarting all tabs..."
                    live.update(build_live_view(cfg, runtime, start_ts, log_line))
                    for pkg in pkgs:
                        close_package(pkg)
                        runtime[pkg]["status"] = "[yellow]Resting[/yellow]"
                    if rest_sec > 0:
                        for r in range(rest_sec, 0, -1):
                            log_line = f"Resting device before relaunch: {r}s..."
                            live.update(build_live_view(cfg, runtime, start_ts, log_line))
                            time.sleep(1)
                    profile_cursor = rotate_profiles_if_enabled(cfg, profile_cursor)
                    for idx, pkg in enumerate(pkgs):
                        uid, uname = read_account_info(pkg)
                        if uid:
                            runtime[pkg]["user_id"] = uid
                            runtime[pkg]["username"] = uname
                        runtime[pkg]["status"] = "[bold cyan]Relaunching[/bold cyan]"
                        live.update(build_live_view(cfg, runtime, start_ts, log_line))
                        launch_package(pkg, runtime[pkg]["game_url"], cfg, idx, total_tabs)
                        runtime[pkg]["last_launch"] = time.time()
                        runtime[pkg]["rejoins"] += 1
                        runtime[pkg]["retries"] = 0
                        if idx < total_tabs - 1:
                            time.sleep(open_delay)
                    last_full_rejoin = time.time()
                    continue

                # Kiểm tra trạng thái từng gói theo phương thức đã chọn
                presences = {}
                if cfg["check_method"] == "online":
                    uids = [st["user_id"] for st in runtime.values() if st.get("user_id")]
                    presences = fetch_presences(uids)

                for idx, pkg in enumerate(pkgs):
                    st = runtime[pkg]
                    alive_pid = is_pid_alive(pkg)
                    in_grace = (now - st["last_launch"]) < launch_timeout

                    if not alive_pid:
                        st["status"] = "[bold red]Crashed/Closed[/bold red]"
                        st["retries"] += 1
                    elif in_grace:
                        st["status"] = "[cyan]Loading Game[/cyan]"
                        st["retries"] = 0
                    elif cfg["check_method"] == "heartbeat":
                        if is_heartbeat_alive(pkg, hb_timeout):
                            st["status"] = "[green]In-Game (HB OK)[/green]"
                            st["retries"] = 0
                        else:
                            st["status"] = "[red]Frozen (No HB)[/red]"
                            st["retries"] += 1
                    else:
                        uid = st.get("user_id")
                        if uid and uid in presences:
                            code = presences[uid]
                            st["status"] = PRESENCE_TEXT.get(code, f"Code {code}")
                            if code == 2:
                                st["retries"] = 0
                            else:
                                st["retries"] += 1
                        elif not uid:
                            st["status"] = "[green]Running (PID OK)[/green]"
                            st["retries"] = 0
                        else:
                            st["status"] = "[yellow]API Timeout[/yellow]"

                    # Thực hiện Rejoin khi vượt số lần retry hoặc app bị crash
                    if (not alive_pid) or (st["retries"] >= max_retries):
                        log_line = f"Rejoining {pkg} ({st['username']})..."
                        st["status"] = "[bold cyan]Rejoining[/bold cyan]"
                        live.update(build_live_view(cfg, runtime, start_ts, log_line))

                        launch_package(pkg, st["game_url"], cfg, idx, total_tabs)
                        st["last_launch"] = time.time()
                        st["rejoins"] += 1
                        st["retries"] = 0
                        log_line = f"Rejoined {pkg} | Cooldown {retry_delay}s"
                        live.update(build_live_view(cfg, runtime, start_ts, log_line))
                        time.sleep(min(open_delay, retry_delay))

                    live.update(build_live_view(cfg, runtime, start_ts, log_line))

                # Gửi Webhook định kỳ nếu bật
                wh_iv = cfg["webhook"].get("interval_min", 15) * 60
                if cfg["webhook"].get("enabled") and (time.time() - last_webhook_ts) >= wh_iv:
                    log_line = "Sending Discord Webhook report..."
                    live.update(build_live_view(cfg, runtime, start_ts, log_line))
                    send_webhook_report(cfg, runtime, fmt_uptime(start_ts))
                    last_webhook_ts = time.time()

                for r in range(check_iv, 0, -1):
                    log_line = f"Monitoring {len(pkgs)} tab(s) | Next check in {r}s (Ctrl+C to stop)"
                    live.update(build_live_view(cfg, runtime, start_ts, log_line))
                    time.sleep(1)

    except KeyboardInterrupt:
        console.print("\n[yellow]Đã dừng Auto Rejoin. Quay lại Menu chính...[/yellow]")
        time.sleep(1)


# ==============================================================================
# 10. MENU CHÍNH
# ==============================================================================

def main() -> None:
    check_root()
    cfg = load_config()

    while True:
        print_header(cfg)
        menu = Table(box=box.ROUNDED, border_style="green", title="[bold red]Command[/bold red]")
        menu.add_column("ID", justify="center", style="bold cyan", width=4)
        menu.add_column("Chức năng", style="white")

        items = [
            ("01", "Start auto rejoin"),
            ("02", "Setup package to run (Auto nhận diện Clone)"),
            ("03", "Setup game and private sv"),
            ("04", "Setup webhook (Discord + Screenshot)"),
            ("05", "Setup autoexecute"),
            ("06", "Account Manager (Get/Login Cookie, Profile, Log out)"),
            ("07", "Set config tool"),
            ("08", "Open all tab Roblox"),
            ("09", "Close all tab Roblox"),
            ("10", "Change Android ID"),
            ("11", "Toggle auto sort tab (Freeform Multi-Window)"),
            ("12", "Toggle auto change account"),
            ("13", "Select account check method (Online / Heartbeat)"),
            ("14", "Auto download file from GoFile / URL"),
            ("00", "Exit"),
        ]
        for k, v in items:
            menu.add_row(k, v)

        console.print(menu)
        opt = console.input("\n[?] Enter your option: ").strip()

        if opt in ("1", "01"):
            start_auto_rejoin(cfg)
        elif opt in ("2", "02"):
            setup_packages_menu(cfg)
        elif opt in ("3", "03"):
            setup_game_menu(cfg)
        elif opt in ("4", "04"):
            setup_webhook_menu(cfg)
        elif opt in ("5", "05"):
            setup_autoexecute_menu(cfg)
        elif opt in ("6", "06"):
            account_manager_menu(cfg)
        elif opt in ("7", "07"):
            set_config_tool_menu(cfg)
        elif opt in ("8", "08"):
            pkgs = cfg.get("selected_packages", [])
            for idx, pkg in enumerate(pkgs):
                url = cfg["package_configs"].get(pkg, {}).get("game_url", "roblox://placeId=2753915549")
                console.print(f"[cyan]Opening {pkg}...[/cyan]")
                launch_package(pkg, url, cfg, idx, len(pkgs))
                time.sleep(cfg.get("delay_open_tab_sec", 10))
        elif opt in ("9", "09"):
            for pkg in cfg.get("selected_packages", []):
                close_package(pkg)
                console.print(f"[green]Closed {pkg}[/green]")
            time.sleep(1.2)
        elif opt == "10":
            change_android_id()
        elif opt == "11":
            cfg["auto_sort_tab"] = not cfg["auto_sort_tab"]
            save_config(cfg)
        elif opt == "12":
            cfg["auto_change_acc"] = not cfg["auto_change_acc"]
            save_config(cfg)
        elif opt == "13":
            select_check_method_menu(cfg)
        elif opt == "14":
            download_from_gofile_or_url()
        elif opt in ("0", "00"):
            console.print("[yellow]Thoát tool.[/yellow]")
            break


if __name__ == "__main__":
    main()
