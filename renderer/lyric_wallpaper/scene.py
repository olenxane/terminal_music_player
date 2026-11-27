"""场景图：扁平节点表，按 id 索引（对照 scene.rs）。

渲染器按 nodes 顺序遍历（z 序递增）；动画/静态属性分离，
静止时所有 tween 结算进 base，CPU 占用 ≈ 0。
"""
from __future__ import annotations

from .anim import Anims, Ease, Tween, val


class Fill:
    """节点填充类型。"""
    COLOR = 0
    IMAGE = 1          # bytes（jpg/png 原数据），渲染端解码缓存
    IMAGE_BLURRED = 2  # 同图放大模糊背景
    DRAW = 3           # fill=callable(renderer, canvas, x, y, w, h, s, alpha)，逐帧程序化绘制


class TextAlign:
    Left = 0
    Center = 1


class ImageFit:
    Cover = 0
    Contain = 1


class TextSpec:
    __slots__ = ("content", "font_size", "font_family", "color", "align", "weight")

    def __init__(self, content: str, font_size: float, font_family: str,
                 color, align: int, weight: int):
        self.content = content
        self.font_size = font_size
        self.font_family = font_family  # "" = auto
        self.color = color              # [r,g,b,a] 0..1
        self.align = align
        self.weight = weight            # 100..900


class Node:
    __slots__ = ("x", "y", "w", "h", "text", "fill_type", "fill",
                 "corner_radius", "shadow", "image_fit",
                 "base_opacity", "base_offset_y", "base_scale",
                 "anims", "visible")

    def __init__(self):
        self.x = 0.0
        self.y = 0.0
        self.w = 0.0
        self.h = 0.0
        self.text: TextSpec | None = None
        # fill_type=COLOR → fill=[r,g,b,a]；IMAGE → bytes；IMAGE_BLURRED → dict
        self.fill_type = Fill.COLOR
        self.fill = [0.0, 0.0, 0.0, 0.0]
        self.corner_radius = 0.0
        self.shadow = False
        self.image_fit = ImageFit.Cover
        self.base_opacity = 1.0
        self.base_offset_y = 0.0
        self.base_scale = 1.0
        self.anims = Anims()
        self.visible = True

    @classmethod
    def rect(cls, fill_type: int, fill, x: float, y: float,
             w: float, h: float) -> "Node":
        n = cls()
        n.x, n.y, n.w, n.h = x, y, w, h
        n.fill_type = fill_type
        n.fill = fill
        return n

    @classmethod
    def text_node(cls, spec: TextSpec, x: float, y: float,
                  w: float, h: float) -> "Node":
        n = cls()
        n.x, n.y, n.w, n.h = x, y, w, h
        n.text = spec
        n.fill_type = Fill.COLOR
        n.fill = [0.0, 0.0, 0.0, 0.0]
        return n

    def with_opacity(self, v: float) -> "Node":
        self.base_opacity = v
        return self

    def clone(self) -> "Node":
        n = Node()
        n.x, n.y, n.w, n.h = self.x, self.y, self.w, self.h
        n.text = self.text
        n.fill_type = self.fill_type
        n.fill = self.fill
        n.corner_radius = self.corner_radius
        n.shadow = self.shadow
        n.image_fit = self.image_fit
        n.base_opacity = self.base_opacity
        n.base_offset_y = self.base_offset_y
        n.base_scale = self.base_scale
        n.anims = self.anims
        n.visible = self.visible
        return n


class Scene:
    def __init__(self):
        self.nodes: list[Node] = []
        self._index: dict[str, int] = {}
        self.audio = None          # AudioState，由主循环注入
        self.continuous = False    # 动效需要逐帧重画时置 True
        # 动效自绘的顶层覆盖层 callable(canvas, s)，设置后替代全局底部频谱条
        self.overlay = None

    def clear(self):
        self.nodes.clear()
        self._index.clear()
        self.continuous = False
        self.overlay = None

    def set(self, id_: str, node: Node):
        i = self._index.get(id_)
        if i is not None:
            self.nodes[i] = node
        else:
            self._index[id_] = len(self.nodes)
            self.nodes.append(node)

    def get(self, id_: str) -> Node | None:
        i = self._index.get(id_)
        return self.nodes[i] if i is not None else None

    def fade_to(self, id_: str, target: float, dur_ms: float, ease: int):
        n = self.get(id_)
        if n is None:
            return
        cur = val(n.anims.opacity, n.base_opacity)
        n.anims.opacity = Tween(cur, target, dur_ms, ease)

    def slide_to(self, id_: str, target: float, dur_ms: float, ease: int):
        n = self.get(id_)
        if n is None:
            return
        cur = val(n.anims.offset_y, n.base_offset_y)
        n.anims.offset_y = Tween(cur, target, dur_ms, ease)

    def set_opacity(self, id_: str, v: float):
        n = self.get(id_)
        if n is None:
            return
        n.base_opacity = v
        n.anims.opacity = None

    def animating(self) -> bool:
        return self.continuous or any(n.anims.active() for n in self.nodes)

    def tick(self, dt_ms: float):
        """推进所有节点动画。播完的 tween 必须把终值结算进 base 再清理，
        否则 fade 完成瞬间会回落到旧 base（歌词闪没/回旧值）。"""
        for n in self.nodes:
            for attr in ("opacity", "offset_y", "scale"):
                tw = getattr(n.anims, attr)
                if tw is not None:
                    tw.elapsed += dt_ms
                    if tw.elapsed >= tw.dur:
                        setattr(n, f"base_{attr}", tw.to)
                        setattr(n.anims, attr, None)
