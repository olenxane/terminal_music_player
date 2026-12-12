package com.terminalmusic.player.dsp

import kotlin.math.PI
import kotlin.math.max
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * scipy.signal.resample_poly 移植（默认窗 kaiser β=5）—— 供卷积器 IR 重采样到播放采样率。
 *
 * 严格镜像 scipy：firwin(2·half_len+1, 1/max(up,down), kaiser 5.0) 设计线性相位 FIR，
 * h *= up，前置零填充使输出采样点落在滤波器中心，再 upfirdn 取 [n_pre_remove, +n_out) 段。
 * 数值验证由卷积器黄金向量兜底（含 44.1k→48k 的 WAV 内置 IR 用例）。
 */
object Resample {

    /** 第一类修正贝塞尔函数 I0（幂级数，足够收敛至双精度） */
    fun i0(x: Double): Double {
        val q = x * x / 4.0
        var term = 1.0
        var sum = 1.0
        var k = 1
        while (k < 500) {
            term *= q / (k.toDouble() * k)
            sum += term
            if (term < sum * 1e-17) break
            k++
        }
        return sum
    }

    /** 对称 Kaiser 窗（等价 numpy.kaiser / scipy get_window(('kaiser',β), fftbins=False)） */
    fun kaiser(m: Int, beta: Double): DoubleArray {
        if (m == 1) return doubleArrayOf(1.0)
        val alpha = (m - 1) / 2.0
        val d = i0(beta)
        return DoubleArray(m) { n ->
            val r = (n - alpha) / alpha
            i0(beta * sqrt(max(0.0, 1.0 - r * r))) / d
        }
    }

    private fun sinc(x: Double): Double =
        if (x == 0.0) 1.0 else sin(PI * x) / (PI * x)

    /**
     * scipy.signal.firwin(numtaps, cutoff, window=('kaiser', beta)) 的低通情形：
     * cutoff 相对奈奎斯特归一化；scale=True（DC 增益归一为 1）。
     */
    fun firwinLowpassKaiser(numtaps: Int, cutoff: Double, beta: Double): DoubleArray {
        val alpha = 0.5 * (numtaps - 1)
        val win = kaiser(numtaps, beta)
        val h = DoubleArray(numtaps) { n ->
            val m = n - alpha
            cutoff * sinc(cutoff * m) * win[n]
        }
        val s = h.sum()
        for (i in h.indices) h[i] /= s
        return h
    }

    private fun gcd(a: Int, b: Int): Int {
        var x = a
        var y = b
        while (y != 0) {
            val t = x % y
            x = y
            y = t
        }
        return x
    }

    /** 对单列信号做 up/down 有理重采样（等价 resample_poly(x, up, down)，零填充边界） */
    fun resamplePoly(x: DoubleArray, upIn: Int, downIn: Int): DoubleArray {
        val g = gcd(upIn, downIn)
        val up = upIn / g
        val down = downIn / g
        if (up == down) return x.copyOf()
        val nIn = x.size
        val prod = nIn.toLong() * up
        val nOut = (prod / down + (if (prod % down != 0L) 1 else 0)).toInt()

        val maxRate = max(up, down)
        val halfLen = 10 * maxRate
        val h = firwinLowpassKaiser(2 * halfLen + 1, 1.0 / maxRate, 5.0)
        for (i in h.indices) h[i] *= up

        val nPrePad = down - halfLen % down
        val nPreRemove = (halfLen + nPrePad) / down
        val hpLen = nPrePad + h.size

        val y = DoubleArray(nOut)
        for (m in 0 until nOut) {
            val base = (m + nPreRemove).toLong() * down
            // upfirdn：y[m] = Σ_k x[k]·hp[base − k·up]，hp 下标有效范围 [0, hpLen)
            var kLo = Math.floorDiv(base - (hpLen - 1) + up - 1, up.toLong())
            var kHi = Math.floorDiv(base, up.toLong())
            if (kLo < 0) kLo = 0
            if (kHi > nIn - 1) kHi = (nIn - 1).toLong()
            var acc = 0.0
            var k = kLo
            while (k <= kHi) {
                val j = (base - k * up).toInt()
                if (j >= nPrePad) acc += x[k.toInt()] * h[j - nPrePad]
                k++
            }
            y[m] = acc
        }
        return y
    }
}
