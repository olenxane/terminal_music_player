package com.terminalmusic.player.core

import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.ListView
import android.widget.SeekBar
import android.widget.Spinner
import android.widget.TextView
import com.terminalmusic.player.model.ThemeColors

/**
 * 运行时主题上色（替代 XML/@color 固定薄荷汽水色）。
 *
 * 控件用 android:tag 标明角色，未标记则按类型默认：
 *  title / text / dim / accent / secondary / primary
 *  panel / tool / input / progress / progress2 / list / surface
 */
object ThemeStyler {

    fun applyBackground(root: View, theme: ThemeColors) {
        root.setBackgroundColor(theme.background)
    }

    fun applyTree(root: View?, theme: ThemeColors) {
        if (root == null) return
        applyView(root, theme)
        if (root is ViewGroup) {
            for (i in 0 until root.childCount) {
                applyTree(root.getChildAt(i), theme)
            }
        }
    }

    /** 一键：背景 + 全树 */
    fun applyAll(root: View?, theme: ThemeColors) {
        root?.setBackgroundColor(theme.background)
        applyTree(root, theme)
    }

    private fun role(v: View): String = (v.tag as? String) ?: ""

    private fun applyView(v: View, theme: ThemeColors) {
        val r = role(v)
        when (v) {
            is Button -> applyButton(v, r, theme)
            is TextView -> applyTextView(v, r, theme)
            is EditText -> {
                v.setTextColor(theme.text)
                v.setHintTextColor(theme.dim)
                v.setBackgroundColor(theme.panel)
            }
            is CheckBox -> {
                v.setTextColor(theme.text)
                v.buttonTintList = ColorStateList.valueOf(theme.primary)
            }
            is SeekBar -> applySeek(v, r, theme)
            is Spinner -> {
                v.setBackgroundColor(theme.panel)
                try {
                    v.backgroundTintList = ColorStateList.valueOf(theme.secondary)
                } catch (_: Exception) {}
            }
            is ListView -> {
                v.setBackgroundColor(theme.background)
                v.divider = GradientDrawable().apply {
                    setColor(theme.panel)
                    setSize(0, 1)
                }
                v.dividerHeight = 1
                v.selector = GradientDrawable().apply { setColor(theme.bgBar) }
            }
            else -> {
                if (v is ViewGroup && r == "surface") {
                    v.setBackgroundColor(theme.panel)
                }
            }
        }
    }

    private fun applyButton(v: Button, r: String, theme: ThemeColors) {
        when (r) {
            "primary" -> {
                v.setTextColor(theme.bgBar)
                v.setBackgroundColor(theme.primary)
            }
            "secondary" -> {
                v.setTextColor(theme.text)
                v.setBackgroundColor(theme.secondary)
            }
            "tool" -> {
                v.setTextColor(theme.accent)
                v.setBackgroundColor(theme.panel)
            }
            "accent" -> {
                v.setTextColor(theme.bgBar)
                v.setBackgroundColor(theme.accent)
            }
            "danger" -> {
                v.setTextColor(theme.text)
                v.setBackgroundColor(theme.dim)
            }
            else -> {
                // panel / 默认
                v.setTextColor(theme.text)
                v.setBackgroundColor(theme.panel)
            }
        }
    }

    private fun applyTextView(v: TextView, r: String, theme: ThemeColors) {
        when (r) {
            "title" -> v.setTextColor(theme.primary)
            "accent" -> v.setTextColor(theme.accent)
            "secondary" -> v.setTextColor(theme.secondary)
            "dim" -> v.setTextColor(theme.dim)
            "lyric" -> v.setTextColor(theme.lyricCurrent)
            "lyric_ctx" -> v.setTextColor(theme.lyricContext)
            "primary" -> v.setTextColor(theme.primary)
            else -> v.setTextColor(theme.text)
        }
    }

    private fun applySeek(v: SeekBar, r: String, theme: ThemeColors) {
        val trackColor = when (r) {
            "progress2" -> theme.secondary
            "progress_accent" -> theme.accent
            else -> theme.primary
        }
        val thumbColor = when (r) {
            "progress2" -> theme.primary
            else -> theme.accent
        }
        try {
            v.progressTintList = ColorStateList.valueOf(trackColor)
            v.thumbTintList = ColorStateList.valueOf(thumbColor)
        } catch (_: Exception) {}
    }

    /** 工具：主题色 → 通知等场景 */
    fun notificationColor(theme: ThemeColors): Int = theme.primary

    fun parseHexSafe(hex: String, fallback: Int): Int = try {
        Color.parseColor(hex)
    } catch (_: Exception) {
        fallback
    }
}
