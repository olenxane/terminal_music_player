package com.terminalmusic.player.dsp

import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow

/**
 * 动态 EQ（De-esser 齿音动态抑制 + 可选低频动态托举）—— 对照 mp/dynamic_eq.py 移植。
 *
 * - 齿音带通（默认 ~4.7~8.6kHz）立体声联动侧链包络，超过阈值按 3:1 软比例衰减，
 *   仅把被衰减的齿音分量减掉，其余频段 100% 保持原样；
 * - 低频托举：55~115Hz 带通快/慢包络之差触发，鼓点瞬态时温和提升。
 *
 * 与 python 同样按块处理：包络每 8 帧步进再线性插值，块边界状态跨块连续。
 * 带通用 butter(2, band) 的 4 阶 b/a 形式（python 为 sos 形式，数学等价，
 * 双精度下差异 ~1e-9，远低于对拍容差）。
 */
class DynamicEq(
    fs: Int,
    val channels: Int = 2,
    deessFreqHz: Double = 6500.0,
    deessThresholdDb: Double = -24.0,
    deessMaxCutDb: Double = 6.0,
    bassPunchDb: Double = 0.0,
    attackMs: Double = 2.0,
    releaseMs: Double = 45.0
) {
    var enabled = true
    val fs: Int = max(8000, fs)
    val deessFreqHz: Double = deessFreqHz.coerceIn(3500.0, 10000.0)
    val deessThresholdDb: Double = deessThresholdDb.coerceIn(-48.0, -6.0)
    val deessMaxCutDb: Double = deessMaxCutDb.coerceIn(0.0, 12.0)
    val bassPunchDb: Double = bassPunchDb.coerceIn(0.0, 4.0)

    private val threshLin = 10.0.pow(this.deessThresholdDb / 20.0)
    private val minGain = 10.0.pow(-this.deessMaxCutDb / 20.0)
    private val atkA = exp(-1.0 / max(1.0, this.fs * max(0.5, attackMs) / 1000.0))
    private val relA = exp(-1.0 / max(1.0, this.fs * max(5.0, releaseMs) / 1000.0))
    private val bassFastA = exp(-1.0 / max(1.0, this.fs * 0.004))
    private val bassSlowA = exp(-1.0 / max(1.0, this.fs * 0.080))

    private val sibBa: Pair<DoubleArray, DoubleArray>?
    private val bassBa: Pair<DoubleArray, DoubleArray>?

    private var sibFilters: Array<IirFilter>? = null
    private var bassFilters: Array<IirFilter>? = null
    private var envSib = 0.0
    private var envBassFast = 0.0
    private var envBassSlow = 0.0

    init {
        val nyq = this.fs * 0.5
        val lo = max(2500.0, this.deessFreqHz * 0.72)
        val hi = min(nyq * 0.92, this.deessFreqHz * 1.32)
        sibBa = if (hi > lo + 200.0) IirDesign.butter(2, doubleArrayOf(lo / nyq, hi / nyq), "band") else null
        val bLo = max(35.0, 55.0)
        val bHi = min(nyq * 0.45, 115.0)
        bassBa = if (bHi > bLo + 10.0) IirDesign.butter(2, doubleArrayOf(bLo / nyq, bHi / nyq), "band") else null
        reset()
    }

    fun reset() {
        envSib = 0.0
        envBassFast = 0.0
        envBassSlow = 0.0
        sibFilters = sibBa?.let { ba -> Array(channels) { IirFilter(ba.first, ba.second) } }
        bassFilters = bassBa?.let { ba -> Array(channels) { IirFilter(ba.first, ba.second) } }
    }

    fun processInPlace(buf: FloatArray, frames: Int) {
        if (!enabled || frames <= 0) return
        if (deessMaxCutDb <= 0.01 && bassPunchDb <= 0.01) return
        val n = frames
        val ch = channels
        val step = STEP
        val nSub = max(1, (n + step - 1) / step)

        // 输入快照：各声道原始信号（侧链与托举都以未处理的输入为准，对照 python inp / out 分离）
        val inp = Array(ch) { c -> DoubleArray(n) { f -> buf[f * ch + c].toDouble() } }
        val out = Array(ch) { c -> inp[c].copyOf() }

        // ---- 1. 动态齿音抑制 ----
        val sf = sibFilters
        if (sf != null && deessMaxCutDb > 0.01) {
            val sib = Array(ch) { c -> DoubleArray(n) { f -> sf[c].process(inp[c][f]) } }
            val peak = DoubleArray(n) { f ->
                var m = 0.0
                for (c in 0 until ch) { val a = abs(sib[c][f]); if (a > m) m = a }
                m
            }
            val atk = atkA.pow(step)
            val rel = relA.pow(step)
            val envSub = DoubleArray(nSub)
            var e = envSib
            for (i in 0 until nSub) {
                val p = maxOver(peak, i * step, min(n, (i + 1) * step))
                val a = if (p > e) atk else rel
                e = a * e + (1.0 - a) * p
                envSub[i] = e
            }
            envSib = e
            val env = TransientShaper.interpCurve(envSub, n)
            for (f in 0 until n) {
                var gain = 1.0
                if (env[f] > threshLin) {
                    // 3:1 压缩映射：gain = ratio^(-2/3)，钳制在 min_gain
                    gain = max((env[f] / threshLin).pow(-2.0 / 3.0), minGain)
                }
                val cut = 1.0 - gain
                if (cut != 0.0) for (c in 0 until ch) out[c][f] -= sib[c][f] * cut
            }
        }

        // ---- 2. 可选低频动态托举 ----
        val bf = bassFilters
        if (bf != null && bassPunchDb > 0.01) {
            val bass = Array(ch) { c -> DoubleArray(n) { f -> bf[c].process(inp[c][f]) } }
            val bPeak = DoubleArray(n) { f ->
                var m = 0.0
                for (c in 0 until ch) { val a = abs(bass[c][f]); if (a > m) m = a }
                m
            }
            val af = bassFastA.pow(step)
            val aSlow = bassSlowA.pow(step)
            val boostSub = DoubleArray(nSub)
            var ef = envBassFast
            var es = envBassSlow
            val maxAdd = 10.0.pow(bassPunchDb / 20.0) - 1.0
            for (i in 0 until nSub) {
                val p = maxOver(bPeak, i * step, min(n, (i + 1) * step))
                ef = af * ef + (1.0 - af) * p
                es = aSlow * es + (1.0 - aSlow) * p
                if (ef > es + 1e-4) {
                    val ratio = min(1.0, (ef - es) / (es + 0.05))
                    boostSub[i] = maxAdd * ratio
                }
            }
            envBassFast = ef
            envBassSlow = es
            val boost = TransientShaper.interpCurve(boostSub, n)
            for (c in 0 until ch) for (f in 0 until n) out[c][f] += bass[c][f] * boost[f]
        }

        for (f in 0 until n) for (c in 0 until ch) buf[f * ch + c] = out[c][f].toFloat()
    }

    private fun maxOver(a: DoubleArray, from: Int, to: Int): Double {
        var m = a[from]
        for (i in from + 1 until to) if (a[i] > m) m = a[i]
        return m
    }

    companion object {
        private const val STEP = 8
    }
}
