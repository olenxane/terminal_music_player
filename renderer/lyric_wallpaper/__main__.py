"""组件入口：cwd 为 renderer/ 时执行

    python -m lyric_wallpaper            # 壁纸渲染器
    python -m lyric_wallpaper --panel    # 独立设置面板
"""
import sys

if __name__ == "__main__":
    if "--panel" in sys.argv:
        from .panel_main import main
    else:
        from .main import main
    sys.exit(main())
