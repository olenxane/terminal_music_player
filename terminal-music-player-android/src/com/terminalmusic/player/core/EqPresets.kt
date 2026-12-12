package com.terminalmusic.player.core

import com.terminalmusic.player.model.ThemeColors

/** 10 段 EQ 中心频率与预设（移植自 mp/config.py） */
object EqPresets {
    val BAND_LABELS = listOf(
        "31Hz", "62Hz", "125Hz", "250Hz", "500Hz",
        "1kHz", "2kHz", "4kHz", "8kHz", "16kHz"
    )

    val BAND_HZ = intArrayOf(31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)

    /** 内置预设对齐 configure_gui.py 的 EQ_PRESETS */
    val presets: LinkedHashMap<String, List<Float>> = linkedMapOf(
        "flat" to listOf(0f, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 0f, 0f),
        "bass_boost" to listOf(6f, 5f, 4f, 2f, 0f, 0f, 0f, 0f, 0f, 0f),
        "vocal_boost" to listOf(-2f, -2f, 0f, 2f, 4f, 4f, 3f, 1f, 0f, -1f),
        "treble_boost" to listOf(0f, 0f, 0f, 0f, 0f, 1f, 3f, 5f, 6f, 6f),
        "rock" to listOf(4f, 3f, 0f, -2f, -3f, 0f, 2f, 3f, 4f, 5f),
        "pop" to listOf(-1f, 1f, 3f, 3f, 0f, -1f, -1f, 0f, 1f, 2f)
    )

    val presetLabels: List<String> = listOf(
        "custom", "flat", "bass_boost", "vocal_boost", "treble_boost", "rock", "pop"
    )

    fun presetDisplayName(key: String): String = when (key) {
        "custom" -> "自定义"
        "flat" -> "平直"
        "bass_boost" -> "低音增强"
        "vocal_boost" -> "人声增强"
        "treble_boost" -> "高音增强"
        "rock" -> "摇滚"
        "pop" -> "流行"
        else -> key
    }

    fun bandsFor(presetKey: String): List<Float> {
        if (presetKey == "custom") return List(10) { 0f }
        return presets[presetKey] ?: List(10) { 0f }
    }
}

/** 简单的主题色工具，供自定义 View 使用 */
object ColorUtils {
    fun lerp(a: Int, b: Int, t: Float): Int {
        val u = t.coerceIn(0f, 1f)
        val ar = (a shr 16) and 0xFF
        val ag = (a shr 8) and 0xFF
        val ab = a and 0xFF
        val br = (b shr 16) and 0xFF
        val bg = (b shr 8) and 0xFF
        val bb = b and 0xFF
        val r = (ar + (br - ar) * u).toInt()
        val g = (ag + (bg - ag) * u).toInt()
        val bl = (ab + (bb - ab) * u).toInt()
        return (0xFF shl 24) or (r shl 16) or (g shl 8) or bl
    }

    fun gradient(colors: List<Int>, t: Float): Int {
        if (colors.isEmpty()) return 0xFFFFFFFF.toInt()
        if (colors.size == 1) return colors[0]
        val u = t.coerceIn(0f, 1f) * (colors.size - 1)
        val i = u.toInt().coerceIn(0, colors.size - 2)
        val f = u - i
        return lerp(colors[i], colors[i + 1], f)
    }

    fun applyThemeBackground(view: android.view.View, theme: ThemeColors) {
        view.setBackgroundColor(theme.background)
    }
}
