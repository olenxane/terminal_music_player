package com.terminalmusic.player.core

/**
 * 标题跑马灯（移植自 mp/ui.py 的 _TitleScroller）。
 * 超长歌名先截断停留 holdSecs，再按 stepInterval 滚动，循环间隙 gapCols。
 */
class MarqueeScroller(
    var enabled: Boolean = true,
    var holdSecs: Float = 5f,
    var stepInterval: Float = 0.3f,
    var gapCols: Int = 4
) {
    private var text = ""
    private var visibleCols = 0
    private var offset = 0
    private var startTime = System.nanoTime()

    fun update(newText: String, availableCols: Int) {
        if (newText != text || availableCols != visibleCols) {
            text = newText
            visibleCols = availableCols
            offset = 0
            startTime = System.nanoTime()
        }
    }

    fun currentText(): String {
        if (!enabled || text.isEmpty() || visibleCols <= 0) {
            return if (text.length > visibleCols && visibleCols > 0) text.take(visibleCols - 1) + "…" else text
        }
        if (text.length <= visibleCols) return text

        val holdNanos = (holdSecs * 1e9).toLong()
        val stepNanos = (stepInterval * 1e9).toLong()
        val elapsed = System.nanoTime() - startTime
        val cycleCols = text.length + gapCols
        val holdPart = holdNanos
        val scrollPart = stepNanos * cycleCols
        val total = holdPart + scrollPart
        if (total <= 0) return text.take(visibleCols)

        val t = elapsed % total
        if (t < holdPart) {
            return text.take(visibleCols - 1) + "…"
        }
        val step = ((t - holdPart) / stepNanos).toInt() % cycleCols
        offset = step
        val view = StringBuilder()
        for (i in 0 until visibleCols) {
            val idx = (offset + i) % cycleCols
            if (idx < text.length) view.append(text[idx])
            else view.append(' ')
        }
        return view.toString()
    }
}
