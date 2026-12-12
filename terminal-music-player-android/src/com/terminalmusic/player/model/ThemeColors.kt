package com.terminalmusic.player.model

import android.graphics.Color

/** 主题色（对应 config.yaml → themes） */
data class ThemeColors(
    val key: String,
    val name: String,
    val primary: Int,
    val secondary: Int,
    val accent: Int,
    val text: Int,
    val dim: Int,
    val bgBar: Int,
    val background: Int,
    val panel: Int,
    val spectrumGradient: List<Int>,
    val lyricCurrent: Int,
    val lyricContext: Int
) {
    companion object {
        fun parseColor(hex: String): Int {
            val h = hex.removePrefix("#").removePrefix("bold ").trim()
            val full = when (h.length) {
                3 -> h.map { "$it$it" }.joinToString("")
                6 -> h
                8 -> h.substring(2)
                else -> "FFFFFF"
            }
            return try {
                Color.parseColor("#$full")
            } catch (_: Exception) {
                Color.WHITE
            }
        }

        fun darken(color: Int, factor: Float = 0.35f): Int {
            val a = Color.alpha(color)
            val r = (Color.red(color) * factor).toInt()
            val g = (Color.green(color) * factor).toInt()
            val b = (Color.blue(color) * factor).toInt()
            return Color.argb(a, r, g, b)
        }
    }
}
