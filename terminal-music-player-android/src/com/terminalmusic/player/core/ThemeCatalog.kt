package com.terminalmusic.player.core

import android.graphics.Color
import com.terminalmusic.player.model.ThemeColors

/** 内置主题目录，移植自原项目 config.yaml 的 themes 段 */
object ThemeCatalog {

    val themes: LinkedHashMap<String, ThemeColors> = linkedMapOf(
        "mint_soda" to build(
            "mint_soda", "薄荷汽水",
            "#35d0a5", "#1d7a5f", "#4bdbfa",
            "#eafff7", "#5f7d74", "#0f221d", "#0a1814", "#132a23",
            listOf("#9ef01a", "#35d0a5", "#0aa1a1"),
            "#74fc69", "#7ba79a"
        ),
        "neon" to build(
            "neon", "霓虹夜",
            "#ff2ec4", "#7b2ff7", "#ffe600",
            "#e8e8e8", "#5a5a6e", "#241b2f", "#120a18", "#2a2036",
            listOf("#00e5ff", "#7b2ff7", "#ff2ec4"),
            "#ffe600", "#8888a0"
        ),
        "sunset" to build(
            "sunset", "日落余晖",
            "#ff6b35", "#f7c59f", "#ffd23f",
            "#fff1e6", "#8c6a5a", "#3d2b2b", "#1f1212", "#4a3232",
            listOf("#ffd23f", "#ff6b35", "#c81d25"),
            "#ffd23f", "#a08070"
        ),
        "forest" to build(
            "forest", "森林绿意",
            "#4caf50", "#8bc34a", "#cddc39",
            "#e8f5e9", "#5c6b5c", "#1b2b1e", "#0e1610", "#243528",
            listOf("#cddc39", "#8bc34a", "#2e7d32"),
            "#cddc39", "#6e8a6e"
        ),
        "ocean" to build(
            "ocean", "深海蓝调",
            "#0077b6", "#00b4d8", "#90e0ef",
            "#caf0f8", "#4a6a78", "#03045e", "#02032a", "#0a1a4a",
            listOf("#90e0ef", "#00b4d8", "#0077b6"),
            "#90e0ef", "#5a8a9a"
        ),
        "cyber_sakura" to build(
            "cyber_sakura", "樱夜霓虹",
            "#ff7ab8", "#7afcff", "#fff3a6",
            "#f9f2ff", "#7d6a86", "#241426", "#140816", "#321a36",
            listOf("#7afcff", "#ff7ab8", "#b45bff"),
            "#fff3a6", "#9d88a8"
        ),
        "starfield" to build(
            "starfield", "星河漫游",
            "#8ec5ff", "#b18cff", "#ffd97a",
            "#eaf2ff", "#5c6b8f", "#0c1022", "#070a16", "#141a30",
            listOf("#8ec5ff", "#b18cff", "#5b6cff"),
            "#ffd97a", "#7d8ab0"
        ),
        "mono" to build(
            "mono", "极简黑白",
            "#ffffff", "#bdbdbd", "#ffffff",
            "#e0e0e0", "#666666", "#1a1a1a", "#0d0d0d", "#222222",
            listOf("#666666", "#bdbdbd", "#ffffff"),
            "#ffffff", "#777777"
        ),
        "violet_night" to build(
            "violet_night", "紫雾夜航",
            "#a855f7", "#6366f1", "#f0abfc",
            "#f4efff", "#6f6690", "#180f24", "#0c0814", "#241830",
            listOf("#f0abfc", "#a855f7", "#4f46e5"),
            "#f0abfc", "#8f84ad"
        ),
        "lava_fm" to build(
            "lava_fm", "熔岩电台",
            "#ff5e3a", "#ff9f1c", "#ffd166",
            "#fff0e6", "#8a5a4a", "#24100c", "#140806", "#321810",
            listOf("#ffd166", "#ff9f1c", "#d7263d"),
            "#ffd166", "#a87b6b"
        ),
        "amber_radio" to build(
            "amber_radio", "琥珀收音机",
            "#ffb454", "#ff7d54", "#ffe3a3",
            "#fff6e8", "#8d6f52", "#22140a", "#120a05", "#301c10",
            listOf("#ffe3a3", "#ffb454", "#ff5d3a"),
            "#ffe3a3", "#a3866a"
        ),
        "glacier_echo" to build(
            "glacier_echo", "冰川回声",
            "#9be7ff", "#5aa9e6", "#e0fbfc",
            "#f0fbff", "#5f7e93", "#081b2b", "#040e18", "#0e2838",
            listOf("#e0fbfc", "#9be7ff", "#3d7ea6"),
            "#e0fbfc", "#7fa3b8"
        ),
        "retro_arcade" to build(
            "retro_arcade", "复古街机",
            "#00ff88", "#00c3ff", "#ffee32",
            "#f2fff9", "#4e7a6a", "#0b0f14", "#06080b", "#121820",
            listOf("#00ff88", "#00c3ff", "#ff2079"),
            "#ffee32", "#729c8d"
        ),
        "tea_paper" to build(
            "tea_paper", "暖茶纸页",
            "#b08968", "#ddb892", "#e6ccb2",
            "#faf5ef", "#8a7364", "#2a211b", "#1a1410", "#3a2e26",
            listOf("#e6ccb2", "#ddb892", "#b08968"),
            "#e6ccb2", "#a08b7b"
        )
    )

    fun get(key: String): ThemeColors = themes[key] ?: themes["mint_soda"]!!

    fun keys(): List<String> = themes.keys.toList()

    fun names(): List<String> = themes.values.map { it.name }

    private fun build(
        key: String, name: String,
        primary: String, secondary: String, accent: String,
        text: String, dim: String, bgBar: String, bg: String, panel: String,
        gradient: List<String>, lyricCur: String, lyricCtx: String
    ): ThemeColors = ThemeColors(
        key = key,
        name = name,
        primary = parse(primary),
        secondary = parse(secondary),
        accent = parse(accent),
        text = parse(text),
        dim = parse(dim),
        bgBar = parse(bgBar),
        background = parse(bg),
        panel = parse(panel),
        spectrumGradient = gradient.map { parse(it) },
        lyricCurrent = parse(lyricCur),
        lyricContext = parse(lyricCtx)
    )

    private fun parse(hex: String): Int = ThemeColors.parseColor(hex)
}
