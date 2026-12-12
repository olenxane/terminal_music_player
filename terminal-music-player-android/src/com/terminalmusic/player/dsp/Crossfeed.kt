package com.terminalmusic.player.dsp

import kotlin.math.PI
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.pow
import kotlin.math.roundToInt

/**
 * 耳机交叉馈送（Headphone Crossfeed）：BS2B 互补网络 + ITD 微延迟。
 * 对照 mp/crossfeed.py 移植。
 */
class Crossfeed(
    val fs: Int,
    val channels: Int = 2,
    fcutHz: Double = 700.0,
    feedDb: Double = 4.5,
    itdMs: Double = 0.25
) {
    var enabled = true
    private val fcut = fcutHz.coerceIn(300.0, 2000.0)
    private val feed = feedDb.coerceIn(1.0, 15.0)
    private val itd = itdMs.coerceIn(0.0, 1.0)

    private val xLp = exp(-2.0 * PI * fcut / fs)
    private val bLp0: Double
    private val bHs0: Double
    private val bHs1: Double
    private val delaySamples = max(0, (fs * itd / 1000.0).roundToInt())

    // 一阶滤波器 DF2T 状态
    private var ziLpL = 0.0
    private var ziLpR = 0.0
    private var ziHsL = 0.0
    private var ziHsR = 0.0
    private val delayBufL = DoubleArray(max(1, delaySamples))
    private val delayBufR = DoubleArray(max(1, delaySamples))
    private var delayPos = 0

    init {
        val feedLin = 10.0.pow(-feed / 20.0)
        val crossDc = feedLin / (1.0 + feedLin)
        val directDc = 1.0 / (1.0 + feedLin)
        bLp0 = crossDc * (1.0 - xLp)
        bHs0 = directDc + (1.0 - directDc) * xLp
        bHs1 = -xLp
    }

    fun reset() {
        ziLpL = 0.0; ziLpR = 0.0
        ziHsL = 0.0; ziHsR = 0.0
        delayBufL.fill(0.0)
        delayBufR.fill(0.0)
        delayPos = 0
    }

    fun processInPlace(buf: FloatArray, frames: Int) {
        if (!enabled || channels != 2 || frames <= 0) return
        val d = delaySamples
        for (f in 0 until frames) {
            val idx = f * 2
            val lIn = buf[idx].toDouble()
            val rIn = buf[idx + 1].toDouble()

            // 直通高频搁架（DF2T: y = b0*x + z; z = b1*x + xLp*y）
            val lDir = bHs0 * lIn + ziHsL
            ziHsL = bHs1 * lIn + xLp * lDir
            val rDir = bHs0 * rIn + ziHsR
            ziHsR = bHs1 * rIn + xLp * rDir

            // 交叉低通（DF2T: y = b0*x + z; z = xLp*y）
            var lCross = bLp0 * lIn + ziLpL
            ziLpL = xLp * lCross
            var rCross = bLp0 * rIn + ziLpR
            ziLpR = xLp * rCross

            if (d > 0) {
                val dl = delayBufL[delayPos]
                val dr = delayBufR[delayPos]
                delayBufL[delayPos] = lCross
                delayBufR[delayPos] = rCross
                lCross = dl
                rCross = dr
                delayPos = if (delayPos + 1 >= d) 0 else delayPos + 1
            }

            buf[idx] = (lDir + rCross).toFloat()
            buf[idx + 1] = (rDir + lCross).toFloat()
        }
    }
}
