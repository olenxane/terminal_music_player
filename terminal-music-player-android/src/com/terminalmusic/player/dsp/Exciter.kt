package com.terminalmusic.player.dsp

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.math.tanh

/**
 * 谐波激励器 —— 对照 mp/exciter.py 移植。
 *
 * HPF 提取高频 → 4× 过采样非对称软饱和（奇+偶次谐波，消除混叠失真）→
 * 抗混叠降采样 → LPF 限带 → 与延迟对齐的干声低比例混回。
 * 流式：每声道独立保存滤波器与延迟线状态，分块连续；reset() 清空（seek 语义）。
 *
 * 输入为交错多声道块（就地处理）。
 */
class Exciter(
    val fs: Int,
    val channels: Int = 2,
    freqHz: Double = 3500.0,
    mix: Double = 0.15,
    drive: Double = 2.0,
    lpfHz: Double = 16000.0,
    oversample: Int = 4,
    evenBias: Double = 0.08
) {
    var enabled = true
    var mix = mix.coerceIn(0.0, 0.5)
    private var curMix = this.mix
    private val drive = drive
    private val evenBias = evenBias.coerceIn(0.0, 0.5)
    private val osFactor = if (oversample in intArrayOf(1, 2, 4)) oversample else 4

    private val nyq = fs / 2.0
    private val hpFc = min(max(freqHz, 1000.0), nyq * 0.45)
    private val lpFc = min(lpfHz, nyq * 0.9)

    private val baHpf = IirDesign.butter(2, doubleArrayOf(hpFc / nyq), "high")
    private val baLpf = IirDesign.butter(2, doubleArrayOf(lpFc / nyq), "low")

    private val firUp: DoubleArray?
    private val firDn: DoubleArray?
    private val dryDelay: Int

    private val ziHpf = Array(channels) { IirFilter(baHpf.first, baHpf.second) }
    private val ziLpf = Array(channels) { IirFilter(baLpf.first, baLpf.second) }
    private val firUpHist: Array<DoubleArray>?
    private val firDnHist: Array<DoubleArray>?
    private val firUpPos: IntArray?
    private val firDnPos: IntArray?
    private val dryRing: Array<DoubleArray>?
    private val dryPos: IntArray?

    init {
        if (osFactor > 1) {
            val taps = 8 * osFactor + 1
            val cutoff = 0.85 / osFactor
            val base = kaiserLpf(taps, cutoff, 5.0)
            firUp = DoubleArray(taps) { base[it] * osFactor }
            firDn = base
            dryDelay = (taps - 1) / osFactor
            firUpHist = Array(channels) { DoubleArray(taps) }
            firDnHist = Array(channels) { DoubleArray(taps) }
            firUpPos = IntArray(channels)
            firDnPos = IntArray(channels)
            dryRing = Array(channels) { DoubleArray(max(1, dryDelay)) }
            dryPos = IntArray(channels)
        } else {
            firUp = null
            firDn = null
            dryDelay = 0
            firUpHist = null
            firDnHist = null
            firUpPos = null
            firDnPos = null
            dryRing = null
            dryPos = null
        }
    }

    fun reset() {
        ziHpf.forEach { it.reset() }
        ziLpf.forEach { it.reset() }
        firUpHist?.forEach { it.fill(0.0) }
        firDnHist?.forEach { it.fill(0.0) }
        firUpPos?.fill(0)
        firDnPos?.fill(0)
        dryRing?.forEach { it.fill(0.0) }
        dryPos?.fill(0)
        curMix = mix.coerceIn(0.0, 0.5)
    }

    private fun saturate(v: Double): Double {
        return if (evenBias > 0.0) {
            val dc = tanh(drive * evenBias)
            (tanh(drive * (v + evenBias)) - dc) / drive - v
        } else {
            tanh(drive * v) / drive - v
        }
    }

    private fun firStep(
        sample: Double,
        coeffs: DoubleArray,
        hist: DoubleArray,
        posArr: IntArray,
        ch: Int
    ): Double {
        val len = coeffs.size
        val p = posArr[ch]
        hist[p] = sample
        var acc = 0.0
        var idx = p
        for (k in 0 until len) {
            acc += coeffs[k] * hist[idx]
            idx--
            if (idx < 0) idx = len - 1
        }
        posArr[ch] = if (p + 1 >= len) 0 else p + 1
        return acc
    }

    fun processInPlace(buf: FloatArray, frames: Int) {
        if (!enabled || frames <= 0) return
        val targetMix = mix.coerceIn(0.0, 0.5)
        if (targetMix <= 0.0 && curMix <= 0.0) return

        val ramp = abs(targetMix - curMix) > 1e-6
        val mixStart = curMix
        val mixStep = if (ramp && frames > 1) (targetMix - mixStart) / (frames - 1) else 0.0
        curMix = targetMix

        val upC = firUp
        val dnC = firDn
        val upH = firUpHist
        val dnH = firDnHist
        val upP = firUpPos
        val dnP = firDnPos
        val dRing = dryRing
        val dPos = dryPos

        for (ch in 0 until min(channels, this.channels)) {
            val hpf = ziHpf[ch]
            val lpf = ziLpf[ch]
            for (f in 0 until frames) {
                val idx = f * channels + ch
                val x = buf[idx].toDouble()
                val band = hpf.process(x)
                val xAligned: Double
                val harm: Double

                if (osFactor > 1 && upC != null && dnC != null && upH != null && dnH != null
                    && upP != null && dnP != null && dRing != null && dPos != null
                ) {
                    if (dryDelay > 0) {
                        val ring = dRing[ch]
                        val dp = dPos[ch]
                        xAligned = ring[dp]
                        ring[dp] = x
                        dPos[ch] = if (dp + 1 >= dryDelay) 0 else dp + 1
                    } else {
                        xAligned = x
                    }

                    var decimated = 0.0
                    for (sub in 0 until osFactor) {
                        val upIn = if (sub == 0) band else 0.0
                        val upVal = firStep(upIn, upC, upH[ch], upP, ch)
                        val satVal = saturate(upVal)
                        val dnVal = firStep(satVal, dnC, dnH[ch], dnP, ch)
                        if (sub == 0) decimated = dnVal
                    }
                    harm = decimated
                } else {
                    xAligned = x
                    harm = saturate(band)
                }

                val harmLimited = lpf.process(harm)
                val m = if (ramp) mixStart + mixStep * f else targetMix
                buf[idx] = (xAligned + harmLimited * m).toFloat()
            }
        }
    }

    companion object {
        private fun besselI0(x: Double): Double {
            var sum = 1.0
            var term = 1.0
            val halfX = x * 0.5
            for (k in 1..25) {
                term *= (halfX / k) * (halfX / k)
                sum += term
                if (term < 1e-12 * sum) break
            }
            return sum
        }

        private fun kaiserLpf(numtaps: Int, cutoff: Double, beta: Double): DoubleArray {
            val h = DoubleArray(numtaps)
            val mid = (numtaps - 1) / 2.0
            val denom = besselI0(beta)
            var sum = 0.0
            for (i in 0 until numtaps) {
                val n = i - mid
                val sinc = if (abs(n) < 1e-12) 1.0 else sin(PI * cutoff * n) / (PI * cutoff * n)
                val ratio = if (mid > 0.0) (i - mid) / mid else 0.0
                val arg = 1.0 - ratio * ratio
                val win = if (arg > 0.0) besselI0(beta * sqrt(arg)) / denom else 0.0
                val v = sinc * win
                h[i] = v
                sum += v
            }
            if (sum != 0.0) {
                for (i in 0 until numtaps) h[i] /= sum
            }
            return h
        }
    }
}
