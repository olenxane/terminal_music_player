# 终端音乐播放器 · Android 原生版

将原 Python 终端 TUI 音乐播放器重构为 **Kotlin 原生 Android GUI** 应用。

## 三点核心约束

1. **尽可能还原现有功能**（播放/歌词/频谱/EQ/主题/队列/统计/DSP/跑马灯等）
2. **`configure_gui.py` 全部配置项移入设置面板**（7 个标签页一一对应）
3. **仅扫描用户指定目录**（`music_dirs`），禁止全盘 MediaStore 扫描

## TUI / 配置工具 → Android GUI

| 原 Python | Android Kotlin |
|---|---|
| `mp/player.py` | `audio/MusicPlayer.kt` ExoPlayer+自研 DSP 链（`dsp/` 包） |
| `mp/ui.py` 紧凑界面 | `MainActivity` 频谱/歌词/进度/控制 + 跑马灯标题 |
| `mp/ui.py` 歌曲选择 | `PlaylistActivity` 搜索列表（长按加入队列） |
| `configure_gui.py` 七页 | `SettingsActivity` 七标签 |
| `mp/setup_wizard.py` | 设置 →「音频目录」添加文件夹/文件/路径 |
| `mp/playlist.py` scan_music_dir | `MusicScanner.scanUserPaths`（仅用户目录） |
| `mp/lyrics.py` | `LyricsParser` 精确+模糊+偏移+上下文 |
| `mp/spectrum.py` | `SpectrumAnalyzer` + `SpectrumView` |
| `mp/stats.py` | `StatsTracker`（≥30s 计入） |
| `mp/config.py` themes/eq/dsp | `ConfigStore` + `ThemeCatalog` + `EqPresets` |

## 设置面板（= configure_gui.py）

| 标签 | 内容 |
|---|---|
| **均衡器** | 启用、预设、10 段滑杆 + Q、保存/删除自定义预设 |
| **主题** | 主题列表、8 色 + 频谱渐变、十六进制编辑 |
| **频谱·歌词·播放** | 柱数/FFT/平滑/高度/占位符；模糊匹配/阈值/偏移/上下文；音量/模式/FPS；标题跑马灯（停留/速度/间隙） |
| **音质增强** | LUFS 响度、VBE 虚拟低音、软限幅器、谐波激励器、声场展宽（参数完整保存） |
| **音频目录** | **添加文件夹 / 文件 / 绝对路径**，可删；独立歌词目录 |
| **在线音乐** | QQ/网易/B站音质 + 下载目录 |
| **按键绑定** | 与 TUI 默认键位对齐的 14 项 |

## 功能还原说明

- **本地播放**：播放/暂停/上下首/±5s/拖动进度/音量（0~150%，对齐 TUI 放大能力）
- **播放模式**：顺序 / 随机 / 单曲 / 列表
- **队列**：歌单长按加入队列，FIFO 优先；主界面/歌单页顶部显示队列数
- **歌词**：LRC 精确（忽略大小写）→ 模糊匹配，独立歌词库目录优先；支持 SAF `content://` 目录、歌曲同目录及 UTF-8 / GBK / UTF-16 编码
- **定时关闭**：主界面「定时」设置 1~1440 分钟，系统闹钟后台触发，可取消并显示剩余时间；可选「关闭并关机」（真正关机需要系统签名或 Root，无权限时仅关闭应用）
- **频谱**：DSP 链尾全精度 PCM tap → FFT → 对数渐变柱（无需录音权限）
- **EQ**：10 段 + 内置/自定义预设（数值与 configure_gui.py 一致）
- **主题**：14 套，一键循环切换（TUI `t`）
- **跑马灯**：超长歌名截断滚动（TUI 标题滚动）
- **统计**：收听 ≥30s 计入 `stats.json`（按天），主界面「统计」按钮查看今日概览+最近播放
- **热重载**：设置保存后立即生效（TUI `r`）
- **DSP**：ExoPlayer AudioProcessor 链自研实现。EQ 为 RBJ SOS biquad 级联（与 Python mp/equalizer.py 逐位对齐，黄金向量对拍偏差 ≤6e-8，支持 shelf/HP/LP/任意频点/preamp 的完整规格）；音量为数字增益（0~150% 全量有效）+ 软削波兜底（对齐 Python _soft_clip_inplace）。VBE/激励器/声场展宽/BS.1770 响度/真峰值限幅待后续阶段移植（配置参数已完整持久化）
- **主界面快捷开关**（对齐 TUI 按键）：
  - `频谱` → `s` · `主题` → `t` · `模式` → `m`
  - `激励` → `e`（谐波激励器）· `声场` → `w`（声场展宽）
  - `统计` → 今日概览弹窗 · `目录` → `u`（跳设置音频目录页）
  - `歌单` → `Tab` · `±5s` → `←`/`→` · `音量条` → `↑`/`↓`（上限 150%）

> 在线音乐播放依赖复杂 Python 网络栈，Android 版先对齐音质/下载配置；播放源可后续扩展。

## 音频目录（重要）

**不会扫描设备全部歌曲。** 启动后若 `music_dirs` 为空，会提示到设置添加：

1. **添加文件夹**：系统目录选择器（SAF Tree）
2. **添加文件**：单文件选择
3. **添加路径**：手动输入绝对路径（如 `/storage/emulated/0/Music`）

仅递归上述目录/文件（深度 ≤12），性能可控。

## 性能（P1 已落地）

- **扫描缓存** `LibraryCache`：目录 mtime 指纹命中则复用，不重复 IO 全扫
- **歌词缓存** `LyricsCache` + 模糊匹配预筛（长度/共享字符）+ 滚动 LCS
- **脏标记**：仅 `music_dirs` 变更时清缓存并重扫；从歌单/设置返回不再盲目全扫
- **SAF/目录遍历**：迭代栈 DFS + 扩展名预筛，跳过隐藏/噪音目录
- **队列保护**：打开歌单重载列表时按 path 映射保留队列

## MagicOS 灵动岛 / 灵动胶囊

- `PlaybackService` 前台服务（`foregroundServiceType=mediaPlayback`）
- `MediaSession` + **MediaStyle** 通知（系统媒体会话 → MagicOS 音乐胶囊）
- 紧凑 RemoteViews 摘要（标题/艺人/进度）
- `MagicOsCapsule` 反射探测荣耀 LiveView/Capsule API，存在则额外推送摘要（无 SDK 时静默降级）
- 通知操作：上一首 / 播放暂停 / 下一首

## 云同步（Windows 服务端拉取）

```
┌──────────────┐  GET /api/sync   ┌─────────────────────┐
│ Windows 服务端 │ ───────────────► │ 手机 App（同步接口）   │
│ sync_server.py│ ◄─────────────── │ :8765 嵌入式 HTTP    │
│ 填 IP:端口拉取 │     JSON 同步包   │ 设置→云同步 开关       │
└──────┬───────┘                  └─────────────────────┘
       │ 合并新增
       ▼
  sync_data/stats.json + library.json
```

1. 手机：设置 → 云同步 → 开启，记下 `http://IP:端口`
2. Windows：`python windows\sync_server.py`
3. 填 IP/端口 →「检测连通」→「拉取同步」

合并：统计按 `(歌名,艺人,时间,平台)` 去重追加；曲目库按 `path` 并集。**只拉不推**，不会改手机数据。

## Android 8 / MIUI 12 兼容

- 最低版本 **Android 8.0（API 26）**，构建 DEX 同样使用 `--min-api 26`。
- 前台服务在 `onStartCommand()` 立即调用 `startForeground()`，避免 MIUI 后台限制造成启动超时。
- 定时关闭使用 `setExactAndAllowWhileIdle`；Android 12+ 未授予精确闹钟权限时自动降级并提示。
- Android 13+ 通知权限可单独拒绝，不会阻断音频读取与本地扫描。
- 普通 Android 应用没有系统关机权限；「关闭并关机」只在系统签名或 Root 环境可用。

## 构建

```bat
tools\build.bat
```

产物：`dist\TerminalMusicPlayer-v1.0.apk`  
（构建时暂存到 `F:\env\tmp_tplayer_build`，规避 aapt2 中文路径问题）

```bat
F:\env\android-sdk\platform-tools\adb install -r F:\env\TerminalMusicPlayer-v1.0.apk
```

## 回归测试

`tests/RegressionTests.kt` 为独立 JVM 测试入口，覆盖上一首历史往返、LRC 多时间戳、UTF-8 BOM / GBK / UTF-16 解码、同名大小写与模糊文件匹配。

## 工程结构

```
terminal-music-player-android/
  AndroidManifest.xml
  tools/build.bat
  tools/gen_icon.py
  res/
  src/com/terminalmusic/player/
    model/   Track, ThemeColors, PlayMode, AppConfig
    core/    Playlist, LyricsParser, SpectrumAnalyzer, MusicScanner,
             ThemeCatalog, EqPresets, ConfigStore, StatsTracker, MarqueeScroller
    audio/   MusicPlayer
    ui/      MainActivity, PlaylistActivity, SettingsActivity,
             SpectrumView, LyricsView, TrackAdapter
  dist/TerminalMusicPlayer-v1.0.apk
```
