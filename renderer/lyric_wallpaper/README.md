# lyric-wallpaper

动态歌词桌面壁纸渲染器，terminal-music-player 的配套组件。
**Python 重写版**（原 Rust 实现见 `D:\Windows11\桌面\code\lyric-wallpaper`）：
ctypes 直调 Win32（WorkerW 挂载 + DIB/BitBlt 呈现）+ PIL 合成 + GDI+ 文本光栅化，
通过 TCP/NDJSON 从播放器（`mp/lyrics_bridge.py`，本项目已内置）接收播放状态。

手动启动，不参与播放器生命周期；渲染器常驻但按需渲染，静止时近似零开销。

方案文档：`D:/Windows11/桌面/code/百亿补贴/lyric-wallpaper-实现方案.md`

## 架构

```
terminal-music-player (Python, mp/lyrics_bridge.py, TCP server :29717)
        │  NDJSON: snapshot / pos / line / heartbeat / stop
        ▼
renderer/lyric_wallpaper → main.py (python -m lyric_wallpaper, TCP client)
   control.py 单实例互斥量 + WM_CLOSE 控制窗，供两个托盘共用
   ipc.py → Queue + Win32 event → 主循环
   state.py 进度外推 / 心跳超时 / 行索引
   effects::cover_fade → scene.py 节点树 → anim.py 补间
   render.py PIL 离屏合成 → DIBSection → GetDC+BitBlt
   desktop.py WorkerW 挂载（经典/raised 双分支，照搬 Lively）
   window.py WS_EX_LAYERED|NOACTIVATE 窗口 + 托盘退出菜单
   settings.py 原生 Win32 配置面板（托盘「设置」）
   text.py GDI+ 文本光栅化（Bitmap+PARGB，字体回退链）
```

- **按需渲染**：无动画且停播时主循环 500ms 空转，CPU 接近零占用。
- **热重载**：`lyrics_theme.json` mtime 轮询（1s），改了立即生效。
- **端口发现**：server 绑定时把实际端口写入 `%TEMP%/tmp_lyrics_port`，client 读取，失败回退 29717。

## 依赖

- **Pillow**（必需）：离屏合成/模糊/缩放/图像解码。
- 其余全部 ctypes 直调 Win32/GDI+，无 pywin32/Qt 依赖。

## 运行

```bash
# 1. 先起 server 端：terminal-music-player（config.yaml 里
#    lyrics_wallpaper_enabled: true 即自动启动 bridge）
# 2. 再渲染器（cwd 为 renderer/）：
python -m lyric_wallpaper
# 旧命令 python lyric-wallpaper/run.py 仍可用，只做转发
```

本组件已并入 `renderer/`，**按需加载**：Qt 窗口渲染器托盘「歌词壁纸」、
播放器托盘、或 `renderer/config.json` 的 `wallpaper.autostart: true`
都会以独立进程拉起它；未启用时 Qt 进程不导入 PIL/GDI+。

**单实例与关闭**：启动时创建命名互斥量 `Local\TerminalMusicPlayer.LyricWallpaper`，
重复启动直接退出；关闭方向其 message-only 控制窗口 `LyricWallpaperCtl`
投递 `WM_CLOSE`，主循环走正常清理。两个托盘共用 `control.py` 的这套逻辑，
不再依赖可能残留的 PID 文件。旧式独立托盘仅在显式加 `--tray` 参数时启用。

## 配置面板

零依赖原生 Win32 面板（`settings.py`），从**主程序托盘 → 打开壁纸
设置面板**拉起（也可独立运行 `python -m lyric_wallpaper --panel`）。左列：
动效方案 / 全局 / 封面 / 背景；右列：当前动效的歌词参数
（`list_scroll` 额外有「曲目信息」组）。「保存并应用」直接写
`lyrics_theme.json`，靠 mtime 热重载 ≤1s 生效；
切换动效方案保存后面板会原地重建成新方案的字段。

## 内置动效（effect）

| 值 | 效果 |
|---|---|
| `cover_fade`（默认） | 封面居中 + 模糊背景 + 歌词淡入淡出（布局见下表） |
| `list_scroll` | **播放器式滚动列表**：左栏封面 + 曲目信息三行，右栏纵向歌词列表。当前行居中放大加粗，上下行按距离渐隐；换行整列向上滑动 `scroll_ms`，\|Δ\|>`max_slide`（seek）改走交叉淡入淡出 |
| `stack_flip` | **歌词卡片堆叠**：模糊封面背景上，每句歌词生成一张圆角卡片，绕上角甩入后回弹，以小角度落在离最近几张卡最远的位置。旧卡逐层变暗，超过 `card.max_cards` 淡出；seek/倒退时整堆清空重来 |
| `aurora_wave` | **极光波带**：深色渐变底上几条模糊的正弦波带，振幅分别跟随低/中/高频，颜色取封面主色及色相偏移。下方当前句 + 下一句，暂停时波带缓停 |
| `starfield` | **星空穿梭**：星点从中心向外飞散，速度随能量提升、节拍时冲刺并拉出拖尾；中心星云取封面主色、亮度随低频起伏。歌词居中两行，暂停时减速漂浮 |
| `beat_pulse` | **纯歌词节奏**：深色底 + 两团跟随封面主色的光斑，亮度随低频起伏。当前句逐字弹出（按本句时长均分），新字带强调色余温；低频命中节拍时整句轻跳。上一句上浮淡出，下一句小字预览 |
| `vinyl_spectrum` | **频谱黑胶场景**：模糊封面背景上居中旋转黑胶，封面作圆形标签；外圈环形频谱，节拍时唱片微放大并扩散光环。下方当前句 + 下一句交叉淡入淡出，暂停时唱片缓停 |

`beat_pulse`、`vinyl_spectrum`、`aurora_wave`、`starfield` 依赖播放器推送的
频谱（见下节）；没有频谱时仍能显示歌词，只是可视化部分静止或低速。
`vinyl_spectrum` / `aurora_wave` / `starfield` 的两行歌词共用
`effects/_lyric_pair.py`。

## 频谱数据与底部频谱条

播放器 UI 帧（默认 `ui_fps` 20）通过 bridge 推送
`{"type":"spectrum","bands":[0..100 × 32]}`，仅在有渲染器连接且正在播放、
或频谱尚未衰减完时发送。渲染端 `audio.py` 做快升慢降平滑，300ms
收不到新帧即回落到 0，并按低频能量做简单节拍检测。

底部频谱条是全局开关，对所有动效生效（`global.spectrum_bar`）：

| 键 | 默认 | 说明 |
|---|---|---|
| `enabled` | `false` | 是否显示 |
| `height` | 70 | 最大高度 px |
| `bars` | 64 | 柱数 |
| `gap` | 0.35 | 柱间隙占比 |
| `opacity` | 0.75 | 不透明度 |
| `bottom_margin` | 0 | 距屏幕底部 px |
| `mirror` | `true` | 左右镜像、低频居中 |
| `color_low` / `color_high` | `#FFFFFF` / `#8CBFFF` | 中心与两端颜色，逐柱插值 |

设置面板「底部频谱条」组可改开关、高度、不透明度和颜色。开启后只要有
频谱数据就按 `fps_cap` 逐帧重画；关闭且动效不用频谱时保持原来的按需渲染。

离屏冒烟测试：`python -m lyric_wallpaper.test_effects [输出目录]`（cwd 为
`renderer/`），逐个动效渲染 90 帧、存截图并打印每帧耗时。

`list_scroll` 常用参数（`lyrics_theme.json` → `list_scroll` 块）：
`lyric.gap` 行距、`lyric.rows_above`/`rows_below` 上下可见行数、
`lyric.center_y` 当前行高度、`lyric.cur_scale`/`dim_step` 当前行缩放与
每行透明度衰减、`lyric.list_x`/`list_w` 列表区域、`info.*` 曲目信息样式。
无歌词时中央显示 `lyric.empty_text`（默认「纯音乐 · 请欣赏」）。

## 歌词布局（lyric.layout）

| 值 | 效果 |
|---|---|
| `dual`（默认） | **乒乓双槽**：`cur_pos`=左槽、`next_pos`=右槽（屏幕比例，中心锚点）。当前行高亮显示在一侧、下一句预览在另一侧；预览句唱到时**就地**高亮（文本不动、不重复），唱完的一侧淡出旧句并淡入新预览——侧别逐行交替 |
| `split` | 底部上下两行 |
| `joined` | 底部单行（当前行 + separator + 下一行） |

换行行为：当前行持续显示直到时间轴越过它。dual 只在退休侧做 ghost
交叉淡入淡出；`advance_ms`（默认 0）>0 时提前换行。

### 用 mock 测试（无播放器）

```bash
python -u renderer/lyric_wallpaper/test_sender.py "D:/path/to/一首歌.mp3"   # 读真实封面+同名 .lrc
# 或不带参数 → 内置默认封面 + 生成测试歌词
```

## 资源占用

- 常驻内存 ~60MB：PIL + 一张 surf 尺寸 DIB + 模糊背景缓存。
  要再压：`global.surface_scale: 0.5`（渲染 960×540 再放大）。
- CPU：动画期间按 `global.fps_cap`（默认 30）逐帧合成（PIL 软件渲染）；
  静止/停播时主循环 500ms 空转，近似零开销。

## 与 Rust 实现的差异

| 项 | Rust 版 | Python 版 | 原因 |
|---|---|---|---|
| 文本排版 | DirectWrite（系统级字体回退） | GDI+（显式候选字体链） | GDI+ 无自动回退，weight≥600 按 Bold 近似 |
| 位图解码 | WIC | PIL | PIL 支持格式更广；webp/gif 也直接解 |
| 颜色矩阵/暗角 | D2D1 效果链 | PIL ImageEval/radial_gradient | 数学等价，逐帧缓存 |
| 模糊背景 | GPU 效果链 | PIL GaussianBlur（1/4 分辨率提速） | 视觉差异可忽略 |
| `surface_scale` | D2D 缩放 | PIL resize 后 StretchBlt | 同上 |

## 已知待办

- [ ] 真实播放器端到端联调（目前跑过 `test_sender.py` mock 连接 + 热重载切换全部新动效，未接真实播放器）
- [ ] 托盘菜单实机点过一次，但未完整交互验证
- [ ] `list_scroll` 信息行字号偏小可调 `info.scale`
