# -*- coding: utf-8 -*-
"""
终端音乐播放器 · Windows 数据同步服务端

用户在界面中填写手机端 IP 与端口，点击「拉取同步」：
  手机端 GET http://IP:PORT/api/sync  →  与本地 sync_data/ 合并新增

仅标准库，无需 pip 安装。Python 3.8+
运行:  python sync_server.py
"""
from __future__ import annotations

import json
import os
import socket
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from datetime import datetime
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(APP_DIR, "sync_data")
LOCAL_STATS = os.path.join(DATA_DIR, "stats.json")
LOCAL_LIBRARY = os.path.join(DATA_DIR, "library.json")
LOCAL_MERGED = os.path.join(DATA_DIR, "merged_latest.json")
CONFIG_PATH = os.path.join(DATA_DIR, "server_config.json")

DEFAULT_PORT = 8765


def ensure_dirs():
    os.makedirs(DATA_DIR, exist_ok=True)


def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def merge_payload(local_stats, local_library, remote: dict) -> dict:
    """与 Android SyncMerger.merge 相同的合并规则。"""
    local_days = (local_stats or {}).get("days", {})
    remote_days = ((remote.get("stats") or {}).get("days", {}))
    days_out = {}
    for day in sorted(set(list(local_days.keys()) + list(remote_days.keys()))):
        l_day = local_days.get(day) or {}
        r_day = remote_days.get(day) or {}
        songs = []
        seen = set()

        def absorb(day_obj):
            for s in (day_obj.get("songs") or []):
                if not isinstance(s, dict):
                    continue
                key = (s.get("t"), s.get("a"), s.get("ts"), s.get("p"))
                if key in seen:
                    continue
                seen.add(key)
                songs.append(s)

        absorb(l_day)
        absorb(r_day)
        seconds = max(float(l_day.get("seconds") or 0), float(r_day.get("seconds") or 0))
        days_out[day] = {"seconds": seconds, "songs": songs}

    stats_merged = {"_version": 2, "days": days_out}

    lib_map = {}

    def absorb_lib(arr):
        for t in (arr or []):
            if not isinstance(t, dict):
                continue
            path = t.get("path") or ""
            if not path:
                continue
            old = lib_map.get(path)
            if old is None or len(str(t.get("title") or "")) > len(str(old.get("title") or "")):
                lib_map[path] = t

    absorb_lib(local_library)
    absorb_lib(remote.get("library"))
    library_merged = list(lib_map.values())

    return {
        "schema": 1,
        "mergedAt": int(datetime.now().timestamp() * 1000),
        "stats": stats_merged,
        "library": library_merged,
        "sources": {
            "remoteDevice": remote.get("deviceModel") or "",
            "remoteExportedAt": remote.get("exportedAt"),
            "remoteDeviceId": remote.get("deviceId"),
        },
    }


def http_get_json(host: str, port: int, path: str = "/api/sync", timeout: float = 8.0):
    url = f"http://{host}:{port}{path}"
    req = Request(url, headers={"User-Agent": "TerminalMusic-SyncServer/1.0"})
    with urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return json.loads(raw.decode("utf-8"))


class SyncApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("终端音乐播放器 — 同步服务端")
        root.geometry("560x480")
        root.configure(bg="#0A1814")

        cfg = load_json(CONFIG_PATH, {})
        self.ip_var = tk.StringVar(value=cfg.get("phone_ip", ""))
        self.port_var = tk.StringVar(value=str(cfg.get("phone_port", DEFAULT_PORT)))
        self.status_var = tk.StringVar(value="就绪。填写手机 IP/端口后点击「拉取同步」。手机端需开启同步服务。")

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        self._build_ui()

    def _build_ui(self):
        pad = {"padx": 12, "pady": 6}

        title = tk.Label(
            self.root,
            text="云端同步 · Windows 服务端",
            bg="#0A1814",
            fg="#35D0A5",
            font=("", 16, "bold"),
        )
        title.pack(anchor="w", **pad)

        hint = tk.Label(
            self.root,
            text="本端主动向手机拉取 /api/sync，并与本地 sync_data/ 合并新增（不回传手机）。",
            bg="#0A1814",
            fg="#5F7D74",
            font=("", 10),
            wraplength=520,
            justify="left",
        )
        hint.pack(anchor="w", **pad)

        frm = tk.Frame(self.root, bg="#0F221D", highlightbackground="#1D7A5F", highlightthickness=1)
        frm.pack(fill="x", **pad)

        tk.Label(frm, text="手机 IP 地址", bg="#0F221D", fg="#EAFFF7").grid(row=0, column=0, sticky="w", padx=8, pady=8)
        tk.Entry(frm, textvariable=self.ip_var, width=22, bg="#132A23", fg="#EAFFF7", insertbackground="#EAFFF7").grid(
            row=0, column=1, padx=8, pady=8
        )
        tk.Label(frm, text="端口", bg="#0F221D", fg="#EAFFF7").grid(row=0, column=2, sticky="w", padx=4)
        tk.Entry(frm, textvariable=self.port_var, width=8, bg="#132A23", fg="#EAFFF7", insertbackground="#EAFFF7").grid(
            row=0, column=3, padx=8, pady=8
        )

        btns = tk.Frame(self.root, bg="#0A1814")
        btns.pack(fill="x", **pad)

        self.btn_pull = tk.Button(
            btns,
            text="拉取同步",
            bg="#35D0A5",
            fg="#0A1814",
            font=("", 11, "bold"),
            command=self.on_pull,
            width=14,
        )
        self.btn_pull.pack(side="left", padx=4)

        tk.Button(
            btns,
            text="检测连通",
            bg="#132A23",
            fg="#EAFFF7",
            command=self.on_ping,
            width=12,
        ).pack(side="left", padx=4)

        tk.Button(
            btns,
            text="打开数据目录",
            bg="#132A23",
            fg="#EAFFF7",
            command=self.open_data_dir,
            width=12,
        ).pack(side="left", padx=4)

        self.log = tk.Text(
            self.root,
            height=16,
            bg="#0F221D",
            fg="#EAFFF7",
            insertbackground="#EAFFF7",
            font=("Consolas", 10),
        )
        self.log.pack(fill="both", expand=True, **pad)

        status = tk.Label(
            self.root,
            textvariable=self.status_var,
            bg="#0A1814",
            fg="#4BDBFA",
            font=("", 10),
            anchor="w",
        )
        status.pack(fill="x", padx=12, pady=(0, 8))

        self.log_line("本地数据目录: " + DATA_DIR)

    def log_line(self, msg: str):
        self.log.insert("end", datetime.now().strftime("%H:%M:%S ") + msg + "\n")
        self.log.see("end")

    def save_cfg(self):
        try:
            port = int(self.port_var.get().strip() or DEFAULT_PORT)
        except ValueError:
            port = DEFAULT_PORT
        save_json(CONFIG_PATH, {"phone_ip": self.ip_var.get().strip(), "phone_port": port})

    def open_data_dir(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        os.startfile(DATA_DIR)  # noqa: S606  Windows only

    def on_ping(self):
        host = self.ip_var.get().strip()
        try:
            port = int(self.port_var.get().strip() or DEFAULT_PORT)
        except ValueError:
            messagebox.showerror("错误", "端口必须是整数")
            return
        if not host:
            messagebox.showwarning("提示", "请填写手机 IP")
            return
        self.save_cfg()

        def work():
            try:
                data = http_get_json(host, port, "/api/health")
                self.root.after(0, lambda: self.log_line(f"连通成功: {data}"))
                self.root.after(0, lambda: self.status_var.set(f"已连接 {host}:{port}"))
            except Exception as e:
                # except 结束后 e 会被删除，lambda 延迟执行前须先绑定
                err = str(e)
                self.root.after(0, lambda: self.log_line(f"连通失败: {err}"))
                self.root.after(0, lambda: self.status_var.set("连接失败，请确认手机同步服务已开启"))

        threading.Thread(target=work, daemon=True).start()

    def on_pull(self):
        host = self.ip_var.get().strip()
        try:
            port = int(self.port_var.get().strip() or DEFAULT_PORT)
        except ValueError:
            messagebox.showerror("错误", "端口必须是整数")
            return
        if not host:
            messagebox.showwarning("提示", "请填写手机 IP（设置页可查看）")
            return
        self.save_cfg()
        self.btn_pull.config(state="disabled")
        self.status_var.set("正在拉取…")
        self.log_line(f"GET http://{host}:{port}/api/sync")

        def work():
            try:
                remote = http_get_json(host, port, "/api/sync")
                ensure_dirs()
                local_stats = load_json(LOCAL_STATS, {"_version": 2, "days": {}})
                local_library = load_json(LOCAL_LIBRARY, [])
                if isinstance(local_library, dict):
                    local_library = local_library.get("library") or []

                # remote.stats 可能是完整 stats 对象
                remote_for_merge = {
                    "stats": remote.get("stats") or {},
                    "library": remote.get("library") or [],
                    "exportedAt": remote.get("exportedAt"),
                    "deviceModel": remote.get("deviceModel") or "",
                    "deviceId": remote.get("deviceId") or "",
                }
                merged = merge_payload(local_stats, local_library, remote_for_merge)
                save_json(LOCAL_STATS, merged["stats"])
                save_json(LOCAL_LIBRARY, merged["library"])
                save_json(LOCAL_MERGED, merged)

                n_songs = sum(len(d.get("songs") or []) for d in merged["stats"]["days"].values())
                n_lib = len(merged["library"])
                n_days = len(merged["stats"]["days"])
                msg = f"合并完成：{n_days} 天 · {n_songs} 条播放记录 · {n_lib} 首曲目"
                self.root.after(0, lambda: self.log_line(msg))
                self.root.after(0, lambda: self.log_line(f"已写入 {LOCAL_STATS}"))
                self.root.after(0, lambda: self.log_line(f"已写入 {LOCAL_LIBRARY}"))
                self.root.after(0, lambda: self.status_var.set(msg))
            except HTTPError as e:
                code = e.code
                self.root.after(0, lambda: self.log_line(f"HTTP 错误: {code}"))
                self.root.after(0, lambda: self.status_var.set("拉取失败（HTTP）"))
            except URLError as e:
                err = str(e)
                self.root.after(0, lambda: self.log_line(f"网络错误: {err}"))
                self.root.after(0, lambda: self.status_var.set("拉取失败（网络）"))
            except Exception as e:
                err = str(e)
                self.root.after(0, lambda: self.log_line(f"错误: {err}"))
                self.root.after(0, lambda: self.status_var.set("拉取失败"))
            finally:
                self.root.after(0, lambda: self.btn_pull.config(state="normal"))

        threading.Thread(target=work, daemon=True).start()


def main():
    ensure_dirs()
    root = tk.Tk()
    SyncApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
