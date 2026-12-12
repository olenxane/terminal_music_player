package com.terminalmusic.player.dsp

import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow

/**
 * 瞬态整形器（Transient Shaper）—— 对照 mp/transient_shaper.py 移植。
 *
 * 快/慢双包络之差分离起音（Attack）与延音（Sustain）：
 * - 快包络（~1.5ms 起 / ~20ms 释）紧贴瞬态；慢包络（~25ms 起 / ~180ms 释）跟踪音符体；
 * - diff = (fast − slow)/(fast + slow)：>0 起音区施加 attack_db，<0 延音区施加 sustain_db；
 * - 立体声联动包络，增益平滑。
 *
 * 与 python 同样按块处理：包络每 8 帧步进一次再线性插值（块长相关，非逐样本），
 * 增益平滑常数也按步进换算。块边界状态（env/gain）跨块连续。
 */
class TransientShaper(
    fs: Int,
    val channels: Int = 2,
    attackDb: Double = 1.5,
    sustainDb: Double = 0.0
) {
    var enabled = true
    val fs: Int = max(8000, fs)
    val attackDb: Double = attackDb.coerceIn(-6.0, 6.0)
    val sustainDb: Double = sustainDb.coerceIn(-6.0, 6.0)

    private val fastAtk = exp(-1.0 / max(1.0, this.fs * 0.0015))
    private val fastRel = exp(-1.0 / max(1.0, this.fs * 0.020))
    private val slowAtk = exp(-1.0 / max(1.0, this.fs * 0.025))
    private val slowRel = exp(-1.0 / max(1.0, this.fs * 0.180))
    private val gainSmooth = exp(-1.0 / max(1.0, this.fs * 0.003))

    private var envFast = 0.0
    private var envSlow = 0.0
    private var curGain = 1.0

    fun reset() {
        envFast = 0.0
        envSlow = 0.0
        curGain = 1.0
    }

    fun processInPlace(buf: FloatArray, frames: Int) {
        if (!enabled || frames <= 0) return
        if (abs(attackDb) < 1e-3 && abs(sustainDb) < 1e-3) return

        val n = frames
        val ch = channels
        val step = STEP
        val nSub = max(1, (n + step - 1) / step)
        val fa = fastAtk.pow(step)
        val fr = fastRel.pow(step)
        val sa = slowAtk.pow(step)
        val sr = slowRel.pow(step)
        val gs = gainSmooth.pow(step)

        var ef = envFast
        var es = envSlow
        var cg = curGain
        val gainsSub = DoubleArray(nSub)

        for (i in 0 until nSub) {
            // 子块内各帧跨声道最大幅度的最大值（对照 np.max(lvl[i*step:min(n,(i+1)*step)])）
            var p = 0.0
            val f0 = i * step
            val f1 = min(n, (i + 1) * step)
            for (f in f0 until f1) {
                val base = f * ch
                for (c in 0 until ch) {
                    val a = abs(buf[base + c].toDouble())
                    if (a > p) p = a
                }
            }
            val aF = if (p > ef) fa else fr
            ef = aF * ef + (1.0 - aF) * p
            val aS = if (p > es) sa else sr
            es = aS * es + (1.0 - aS) * p

            // 静音底噪区不做放大，避免抬高噪声底
            val targetG = if (max(ef, es) < 1e-4) {
                1.0
            } else {
                val diff = (ef - es) / (ef + es + 1e-6)
                val gDb = if (diff > 0.0) attackDb * min(1.0, diff * 2.2)
                else sustainDb * min(1.0, (-diff) * 2.2)
                10.0.pow(gDb / 20.0)
            }
            cg = gs * cg + (1.0 - gs) * targetG
            gainsSub[i] = cg
        }
        envFast = ef
        envSlow = es
        curGain = cg

        // 增益曲线线性插值到逐帧（np.interp(arange(n), linspace(0,n-1,nSub), gains_sub)）
        val gCurve = interpCurve(gainsSub, n)
        for (f in 0 until n) {
            val g = gCurve[f]
            val base = f * ch
            for (c in 0 until ch) buf[base + c] = (buf[base + c] * g).toFloat()
        }
    }

    companion object {
        private const val STEP = 8

        /** np.interp(arange(n), np.linspace(0, n−1, nSub), vals)；nSub==1 时为常数 */
        fun interpCurve(vals: DoubleArray, n: Int): DoubleArray {
            val nSub = vals.size
            if (nSub == 1) return DoubleArray(n) { vals[0] }
            val out = DoubleArray(n)
            val span = (n - 1).toDouble() / (nSub - 1)
            var j = 0
            for (i in 0 until n) {
                val x = i.toDouble()
                while (j + 1 < nSub - 1 && (j + 1) * span <= x) j++
                val x0 = j * span
                val x1 = (j + 1) * span
                out[i] = if (x >= (nSub - 1) * span) vals[nSub - 1]
                else vals[j] + (vals[j + 1] - vals[j]) * ((x - x0) / (x1 - x0))
            }
            return out
        }
    }
}
