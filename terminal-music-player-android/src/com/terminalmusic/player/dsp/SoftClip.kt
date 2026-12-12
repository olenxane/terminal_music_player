package com.terminalmusic.player.dsp

import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.sign

/**
 * 软削波兜底 —— 对照 mp/player.py 的 _soft_clip_inplace 移植。
 *
 * 传递函数（x > knee）：y = 1 − (1−knee)·e^(−(x−knee)/(1−knee))，
 * x=knee 处函数值与一阶导数都与直通段连续（C¹ 平滑），渐近 ±1 而永不达到。
 * 未越限时一次全块比较即返回（零参与）。
 */
object SoftClip {

    /**
     * 就地处理交错 float 块。knee 取值应等于限幅器天花板（未接入限幅器时
     * 用默认 -0.5dB ≈ 0.891），音量>1.0 的越限信号在此被饱和塑形而非硬削。
     */
    fun processInPlace(buf: FloatArray, count: Int, knee: Float = DEFAULT_KNEE) {
        val k = knee.coerceIn(0.5f, 0.999f).toDouble()
        var mx = 0.0
        for (i in 0 until count) {
            val a = abs(buf[i].toDouble())
            if (a > mx) mx = a
        }
        if (mx <= k) return
        val span = 1.0 - k
        for (i in 0 until count) {
            val x = buf[i].toDouble()
            val ax = abs(x)
            if (ax > k) {
                buf[i] = (sign(x) * (1.0 - span * exp(-(ax - k) / span))).toFloat()
            }
        }
    }

    /** 对照 python _DEFAULT_CLIP_KNEE = 10^(-0.5/20) */
    val DEFAULT_KNEE: Float = Math.pow(10.0, -0.5 / 20.0).toFloat()
}
