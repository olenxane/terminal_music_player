package com.terminalmusic.player.dsp

import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow

/**
 * 3 段 Linkwitz-Riley 4 阶（LR4）多段动态处理器 —— 对照 mp/multiband.py 移植。
 *
 * - 相位对齐 LR4 三段分频（Low 支路带二阶全通补偿，三路相加平坦无相位抵消）；
 * - 低频慢启动压缩保留鼓点弹性、中频居中人声托举、高频快启动动态压制齿音。
 */
class MultibandDynamics(
    val fs: Int,
    val channels: Int = 2,
    preset: String = "master_hd",
    lowHz: Double = 180.0,
    highHz: Double = 3500.0,
    lowThreshDb: Double? = null,
    lowRatio: Double? = null,
    lowGainDb: Double? = null,
    midThreshDb: Double? = null,
    midRatio: Double? = null,
    midGainDb: Double? = null,
    vocalBoostDb: Double? = null,
    highThreshDb: Double? = null,
    highRatio: Double? = null,
    highGainDb: Double? = null,
    mix: Double = 1.0
) {
    var enabled = true
    var mix = mix.coerceIn(0.0, 1.0)
    private var curMix = this.mix

    private val nyq = fs / 2.0
    private val fLow = lowHz.coerceIn(60.0, min(500.0, nyq * 0.2))
    private val fHigh = highHz.coerceIn(max(fLow * 2.0, 1200.0), min(8000.0, nyq * 0.6))
    private val vocalBoostLin: Double

    // LR4 = 两个级联 Q=0.7071 的二阶巴特沃斯滤波器
    private val lp1 = Array(channels) { Pair(Biquad.lowpass(fLow, Q_BUTTER, fs.toDouble()), Biquad.lowpass(fLow, Q_BUTTER, fs.toDouble())) }
    private val hp1 = Array(channels) { Pair(Biquad.highpass(fLow, Q_BUTTER, fs.toDouble()), Biquad.highpass(fLow, Q_BUTTER, fs.toDouble())) }
    private val lp2 = Array(channels) { Pair(Biquad.lowpass(fHigh, Q_BUTTER, fs.toDouble()), Biquad.lowpass(fHigh, Q_BUTTER, fs.toDouble())) }
    private val hp2 = Array(channels) { Pair(Biquad.highpass(fHigh, Q_BUTTER, fs.toDouble()), Biquad.highpass(fHigh, Q_BUTTER, fs.toDouble())) }
    private val ap2 = Array(channels) { Biquad.allpass(fHigh, Q_BUTTER, fs.toDouble()) }

    private val compLow: BandComp
    private val compMid: BandComp
    private val compHigh: BandComp

    init {
        val base = PRESETS[preset] ?: PRESETS["master_hd"]!!
        compLow = BandComp(
            fs, lowThreshDb ?: base.lowThresh, lowRatio ?: base.lowRatio,
            attackMs = 25.0, releaseMs = 120.0, makeupDb = lowGainDb ?: base.lowGain
        )
        compMid = BandComp(
            fs, midThreshDb ?: base.midThresh, midRatio ?: base.midRatio,
            attackMs = 12.0, releaseMs = 90.0, makeupDb = midGainDb ?: base.midGain
        )
        compHigh = BandComp(
            fs, highThreshDb ?: base.highThresh, highRatio ?: base.highRatio,
            attackMs = 4.0, releaseMs = 60.0, makeupDb = highGainDb ?: base.highGain
        )
        val vDb = (vocalBoostDb ?: base.vocalBoost).coerceIn(-6.0, 6.0)
        vocalBoostLin = 10.0.pow(vDb / 20.0)
    }

    fun reset() {
        for (ch in 0 until channels) {
            lp1[ch].first.reset(); lp1[ch].second.reset()
            hp1[ch].first.reset(); hp1[ch].second.reset()
            lp2[ch].first.reset(); lp2[ch].second.reset()
            hp2[ch].first.reset(); hp2[ch].second.reset()
            ap2[ch].reset()
        }
        compLow.reset(); compMid.reset(); compHigh.reset()
        curMix = mix.coerceIn(0.0, 1.0)
    }

    fun processInPlace(buf: FloatArray, frames: Int) {
        if (!enabled || frames <= 0) return
        val targetMix = mix.coerceIn(0.0, 1.0)
        if (targetMix <= 0.0 && curMix <= 0.0) return

        val ramp = abs(targetMix - curMix) > 1e-6
        val mStart = curMix
        val mStep = if (ramp && frames > 1) (targetMix - mStart) / (frames - 1) else 0.0
        curMix = targetMix

        val lo = DoubleArray(channels)
        val md = DoubleArray(channels)
        val hi = DoubleArray(channels)

        for (f in 0 until frames) {
            val base = f * channels
            for (ch in 0 until channels) {
                val x = buf[base + ch].toDouble()
                val l1 = lp1[ch].second.process(lp1[ch].first.process(x))
                lo[ch] = ap2[ch].process(l1)
                val mh = hp1[ch].second.process(hp1[ch].first.process(x))
                md[ch] = lp2[ch].second.process(lp2[ch].first.process(mh))
                hi[ch] = hp2[ch].second.process(hp2[ch].first.process(mh))
            }

            if (channels == 2 && abs(vocalBoostLin - 1.0) > 1e-6) {
                val mSig = (md[0] + md[1]) * 0.5 * vocalBoostLin
                val sSig = (md[0] - md[1]) * 0.5
                md[0] = mSig + sSig
                md[1] = mSig - sSig
            }

            val gLo = compLow.gainForFrame(lo)
            val gMd = compMid.gainForFrame(md)
            val gHi = compHigh.gainForFrame(hi)

            val m = if (ramp) mStart + mStep * f else targetMix
            val invM = 1.0 - m
            for (ch in 0 until channels) {
                val idx = base + ch
                val wet = lo[ch] * gLo + md[ch] * gMd + hi[ch] * gHi
                buf[idx] = (buf[idx].toDouble() * invM + wet * m).toFloat()
            }
        }
    }

    private class BandComp(
        fs: Int,
        private val threshDb: Double,
        ratio: Double,
        attackMs: Double,
        releaseMs: Double,
        makeupDb: Double,
        private val kneeDb: Double = 6.0
    ) {
        private val invR = 1.0 - 1.0 / max(ratio, 1.0)
        private val makeupLin = 10.0.pow(makeupDb / 20.0)
        private val att = exp(-1.0 / max(1.0, fs * attackMs / 1000.0))
        private val rel = exp(-1.0 / max(1.0, fs * releaseMs / 1000.0))
        private var env = 0.0

        fun reset() { env = 0.0 }

        fun gainForFrame(frame: DoubleArray): Double {
            var p = 0.0
            for (v in frame) {
                val a = abs(v)
                if (a > p) p = a
            }
            env = if (p > env) att * env + (1.0 - att) * p else rel * env + (1.0 - rel) * p
            val levelDb = 20.0 * log10(max(env, 1e-9))
            val over = levelDb - threshDb
            val halfK = kneeDb * 0.5
            val grDb = when {
                kneeDb <= 1e-6 -> if (over > 0.0) -over * invR else 0.0
                over <= -halfK -> 0.0
                over >= halfK -> -over * invR
                else -> -invR * (over + halfK) * (over + halfK) / (2.0 * kneeDb)
            }
            return 10.0.pow(grDb / 20.0) * makeupLin
        }
    }

    data class PresetParams(
        val lowThresh: Double, val lowRatio: Double, val lowGain: Double,
        val midThresh: Double, val midRatio: Double, val midGain: Double, val vocalBoost: Double,
        val highThresh: Double, val highRatio: Double, val highGain: Double
    )

    companion object {
        private const val Q_BUTTER = 0.7071067811865476
        val PRESETS = mapOf(
            "master_hd" to PresetParams(-18.0, 2.4, 2.2, -16.0, 1.8, 0.6, 1.4, -15.0, 2.8, 2.0),
            "clear_vocal" to PresetParams(-16.0, 2.0, 0.8, -18.0, 2.2, 1.2, 2.4, -14.0, 3.0, 2.5),
            "deep_bass" to PresetParams(-20.0, 3.0, 3.8, -15.0, 1.6, 0.0, 0.8, -15.0, 2.5, 1.5)
        )
    }
}
