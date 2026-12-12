# 终端音乐播放器 · Windows 同步服务端

主动从手机拉取同步数据，并与本地 `sync_data/` 合并。

## 使用

1. 手机端：设置 → 云同步 → 打开同步服务，记下 **IP:端口**（默认 8765）
2. Windows：运行

```bat
python windows\sync_server.py
```

3. 填入手机 IP 与端口 →「检测连通」→「拉取同步」

## 说明

- 方向：**Windows → 手机** 主动 GET `/api/sync`（手机只读提供数据，不回写手机）
- 合并：播放统计按天按 `(歌名,艺人,时间,平台)` 去重追加，seconds 取当天较大值；曲目库按 `path` 并集
- 本地结果：
  - `sync_data/stats.json` — 合并后听歌统计
  - `sync_data/library.json` — 合并后曲目列表
  - `sync_data/merged_latest.json` — 最近一次完整合并包

仅需 Python 3 标准库（tkinter / urllib）。
