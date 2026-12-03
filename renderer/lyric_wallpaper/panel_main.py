"""独立运行的壁纸设置面板

托盘「打开壁纸设置面板」拉起：python -m lyric_wallpaper --panel
直接读写 lyrics_theme.json，渲染器靠热重载拿到改动。
单实例与 DPI 感知在 settings_tk.run_panel 内处理。
"""

from .config import ThemeFile
from .settings_tk import run_panel


def main() -> int:
    theme = ThemeFile(ThemeFile.default_path())
    return run_panel(theme)
