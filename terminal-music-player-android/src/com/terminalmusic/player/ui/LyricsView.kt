package com.terminalmusic.player.ui

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Typeface
import android.util.AttributeSet
import android.view.View
import com.terminalmusic.player.core.LyricsData
import com.terminalmusic.player.model.ThemeColors

/**
 * 歌词滚动视图：当前句高亮 + 上下文行，对应 TUI 歌词行/多行上下文。
 */
class LyricsView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    var data: LyricsData? = null
        set(value) {
            field = value
            invalidate()
        }

    var theme: ThemeColors? = null
        set(value) {
            field = value
            invalidate()
        }

    var positionMs: Int = 0
        set(value) {
            field = value
            val idx = data?.findIndex(value + offsetMs) ?: -1
            if (idx != lastIndex) {
                lastIndex = idx
                invalidate()
            }
        }

    var offsetMs: Int = 0
    var contextLines: Int = 1

    private var lastIndex = -2

    private val currentPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        textAlign = Paint.Align.CENTER
        typeface = Typeface.DEFAULT_BOLD
    }
    private val contextPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        textAlign = Paint.Align.CENTER
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val th = theme ?: return
        val d = data
        val w = width / 2f
        val h = height.toFloat()
        val density = resources.displayMetrics.density
        val curSize = 18f * density
        val ctxSize = 13f * density
        currentPaint.textSize = curSize
        contextPaint.textSize = ctxSize

        if (d == null || d.isEmpty()) {
            currentPaint.color = th.lyricContext
            canvas.drawText("♪ 暂无歌词", w, h / 2 + curSize / 3, currentPaint)
            return
        }

        val idx = lastIndex
        if (idx < 0) {
            contextPaint.color = th.lyricContext
            canvas.drawText("…", w, h / 2, contextPaint)
            return
        }

        val lineH = 28f * density
        val centerY = h / 2f

        // 上下文
        for (k in 1..contextLines) {
            val up = idx - k
            val down = idx + k
            val alphaUp = 1f - k * 0.35f
            if (up >= 0) {
                contextPaint.color = th.lyricContext
                contextPaint.alpha = (255 * alphaUp).toInt().coerceIn(0, 255)
                canvas.drawText(clip(d.lines[up].text), w, centerY - lineH * k, contextPaint)
            }
            if (down < d.lines.size) {
                contextPaint.color = th.lyricContext
                contextPaint.alpha = (255 * alphaUp).toInt().coerceIn(0, 255)
                canvas.drawText(clip(d.lines[down].text), w, centerY + lineH * k, contextPaint)
            }
        }

        currentPaint.color = th.lyricCurrent
        currentPaint.alpha = 255
        canvas.drawText(clip(d.lines[idx].text), w, centerY, currentPaint)
    }

    private fun clip(s: String): String {
        if (s.length <= 28) return s
        return s.take(27) + "…"
    }
}
