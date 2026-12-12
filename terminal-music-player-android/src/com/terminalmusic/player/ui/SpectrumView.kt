package com.terminalmusic.player.ui

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.util.AttributeSet
import android.view.View
import com.terminalmusic.player.core.ColorUtils
import com.terminalmusic.player.model.ThemeColors

/**
 * 频谱柱状图自定义 View，视觉对应 TUI 的渐变色块频谱。
 */
class SpectrumView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    var levels: FloatArray = FloatArray(0)
        set(value) {
            field = value
            invalidate()
        }

    var theme: ThemeColors? = null
        set(value) {
            field = value
            invalidate()
        }

    private val barPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val trackPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val bgRect = RectF()

    init {
        trackPaint.style = Paint.Style.FILL
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val th = theme ?: return
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0 || h <= 0) return

        bgRect.set(0f, 0f, w, h)
        trackPaint.color = th.bgBar
        canvas.drawRoundRect(bgRect, 16f, 16f, trackPaint)

        val n = levels.size
        if (n == 0) return
        val pad = 8f * resources.displayMetrics.density
        val gap = 3f * resources.displayMetrics.density
        val usable = w - pad * 2
        val barW = ((usable - gap * (n - 1)) / n).coerceAtLeast(2f)
        val maxH = h - pad * 2
        val radius = barW / 2f

        for (i in 0 until n) {
            val t = if (n == 1) 0.5f else i.toFloat() / (n - 1)
            val color = ColorUtils.gradient(th.spectrumGradient, t)
            barPaint.color = color
            val bh = (levels[i].coerceIn(0f, 1f) * maxH).coerceAtLeast(2f)
            val left = pad + i * (barW + gap)
            val top = pad + (maxH - bh)
            canvas.drawRoundRect(RectF(left, top, left + barW, pad + maxH), radius, radius, barPaint)
        }
    }
}
