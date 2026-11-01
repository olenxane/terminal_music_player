"""兼容入口：组件已并入 renderer/lyric_wallpaper，这里只做转发。

新用法：cd renderer && python -m lyric_wallpaper
"""
import os
import sys

RENDERER_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "renderer")
sys.path.insert(0, RENDERER_DIR)

from lyric_wallpaper.main import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
