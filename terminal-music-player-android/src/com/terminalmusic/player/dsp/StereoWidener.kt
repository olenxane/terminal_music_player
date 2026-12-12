package com.terminalmusic.player.dsp

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * 立体声场展宽器 —— 对照 mp/stereo_widener.py 移植。
 *
 * M/S 展宽 + 侧通道低频单声道保护（LR4 高通，Mid 路 LR4 相位对齐）+
 * 8×8 Hadamard FDN 立体声空间混响（含 150Hz 输入高通、Pre-delay、早期反射与环内高频阻尼）。
 */
class StereoWidener(
    val fs: Int,
    val channels: Int = 2,
    width: Double = 1.3,
    hpFreqHz: Double = 250.0,
    roomMix: Double = 0.0,
    roomPredelayMs: Double = 18.0,
    roomDecay: Double = 0.45,
    roomDamping: Double = 0.5
) {
    var enabled = true
    var width = width.coerceIn(1.0, 2.0)
    private var curWidth = this.width
    var roomMix = roomMix.coerceIn(0.0, 1.0)
    private var curRoomMix = this.roomMix

    private val nyq = fs / 2.0
    private val hpFc = min(hpFreqHz.coerceIn(80.0, 500.0), nyq * 0.45)

    // LR4 互补分频（两级 2 阶 Butterworth 串联，对照 python _sos_hp/_sos_lp）：
    // 侧通道走 HP；Mid 走 LP+HP 求和——幅频 0dB 平直且与侧通道高通相位完全对齐，
    // 消除分频点相位染色。每个滤波器 = 两个相同的 2 阶节串联。
    private class Lr4(b: DoubleArray, a: DoubleArray) {
        private val s1 = IirFilter(b, a)
        private val s2 = IirFilter(b, a)
        fun process(x: Double): Double = s2.process(s1.process(x))
        fun reset() { s1.reset(); s2.reset() }
    }

    private val sideHp: Lr4 = run {
        val (b, a) = IirDesign.butter(2, doubleArrayOf(hpFc / nyq), "high")
        Lr4(b, a)
    }
    private val midLp: Lr4 = run {
        val (b, a) = IirDesign.butter(2, doubleArrayOf(hpFc / nyq), "low")
        Lr4(b, a)
    }
    private val midHp: Lr4 = run {
        val (b, a) = IirDesign.butter(2, doubleArrayOf(hpFc / nyq), "high")
        Lr4(b, a)
    }
    // Mid 相位对齐滤波器是否已有非零状态：python 以 np.any(zi != 0) 判定，
    // 此处用"曾启用过补偿路径"的粘性标志近似——状态一旦非零，输入变回单声道后
    // 仍会持续衰减，期间必须继续走补偿路径；衰减到精确 0 需要极长时间，实际等价
    private var midPathLive = false

    private val reverb: FdnReverb? = if (channels == 2) {
        FdnReverb(fs, roomPredelayMs, roomDecay, roomDamping)
    } else null

    fun reset() {
        sideHp.reset()
        midLp.reset()
        midHp.reset()
        midPathLive = false
        reverb?.reset()
        curWidth = width.coerceIn(1.0, 2.0)
        curRoomMix = roomMix.coerceIn(0.0, 1.0)
    }

    fun processInPlace(buf: FloatArray, frames: Int) {
        if (!enabled || channels != 2 || frames <= 0) return
        val targetW = width.coerceIn(1.0, 2.0)
        val targetR = roomMix.coerceIn(0.0, 1.0)
        if (targetW <= 1.001 && curWidth <= 1.001 && targetR <= 0.0 && curRoomMix <= 0.0) return

        val rampW = abs(targetW - curWidth) > 1e-6
        val wStart = curWidth
        val wStep = if (rampW && frames > 1) (targetW - wStart) / (frames - 1) else 0.0
        curWidth = targetW

        val rampR = abs(targetR - curRoomMix) > 1e-6
        val rStart = curRoomMix
        val rStep = if (rampR && frames > 1) (targetR - rStart) / (frames - 1) else 0.0
        curRoomMix = targetR

        val doWidth = targetW > 1.001 || rampW
        val doRev = (targetR > 0.0 || rampR) && reverb != null

        // 整块侧信号预扫描（对照 python np.any(side != 0.0)，float64 口径）
        var blockHasSide = false
        if (doWidth && !midPathLive) {
            for (f in 0 until frames) {
                if ((buf[f * 2].toDouble() - buf[f * 2 + 1].toDouble()) * 0.5 != 0.0) {
                    blockHasSide = true
                    break
                }
            }
        }

        for (f in 0 until frames) {
            val idx = f * 2
            var l = buf[idx].toDouble()
            var r = buf[idx + 1].toDouble()

            if (doWidth) {
                var mid = (l + r) * 0.5
                val sideRaw = (l - r) * 0.5
                val sideHpOut = sideHp.process(sideRaw)
                // Mid LR4 相位对齐：整块存在侧信号，或补偿滤波仍有残留状态时启用
                // （纯单声道输入直通零改动）。注意 LR4 的 LP+HP 之和是二阶全通而非
                // 恒等，所以必须与 python 一样按整块判定（blockHasSide 在循环前预扫描），
                // 不能逐样本判定，否则块内首个非零侧样本之前的 Mid 会少走一次全通
                if (midPathLive || blockHasSide) {
                    midPathLive = true
                    mid = midLp.process(mid) + midHp.process(mid)
                }
                val side = sideHpOut * (if (rampW) wStart + wStep * f else targetW)
                l = mid + side
                r = mid - side
            }

            if (doRev && reverb != null) {
                val rm = if (rampR) rStart + rStep * f else targetR
                val wet = reverb.processSample(l, r)
                l += wet.first * rm
                r += wet.second * rm
            }

            buf[idx] = l.toFloat()
            buf[idx + 1] = r.toFloat()
        }
    }

    private class FdnReverb(
        fs: Int,
        predelayMs: Double,
        decay: Double,
        damping: Double
    ) {
        private val scale = fs / 44100.0
        private val preLen = max(1, (fs * predelayMs.coerceIn(0.0, 80.0) / 1000.0).roundToInt())
        private val feedback = 0.65 + 0.29 * decay.coerceIn(0.0, 1.0)
        private val damp = damping.coerceIn(0.05, 0.92)
        private val hpA = exp(-2.0 * PI * min(150.0, fs * 0.2) / fs)
        private val hpG = 0.5 * (1.0 + hpA)

        private val delays = IntArray(8) { max(16, (BASE_DELAYS[it] * scale).roundToInt()) }
        private val erL = ER_L_BASE.map { max(1, (it.first * scale).roundToInt()) to it.second }
        private val erR = ER_R_BASE.map { max(1, (it.first * scale).roundToInt()) to it.second }
        private val erMax = max(erL.maxOf { it.first }, erR.maxOf { it.first }) + 1

        private var hxL = 0.0; private var hyL = 0.0
        private var hxR = 0.0; private var hyR = 0.0
        private val preL = DoubleArray(preLen)
        private val preR = DoubleArray(preLen)
        private var prePos = 0

        private val erBufL = DoubleArray(erMax)
        private val erBufR = DoubleArray(erMax)
        private var erPos = 0

        private val lines = Array(8) { DoubleArray(delays[it]) }
        private val pos = IntArray(8)
        private val lp = DoubleArray(8)

        fun reset() {
            hxL = 0.0; hyL = 0.0; hxR = 0.0; hyR = 0.0
            preL.fill(0.0); preR.fill(0.0); prePos = 0
            erBufL.fill(0.0); erBufR.fill(0.0); erPos = 0
            lines.forEach { it.fill(0.0) }
            pos.fill(0)
            lp.fill(0.0)
        }

        fun processSample(xl: Double, xr: Double): Pair<Double, Double> {
            val yl = hpG * (xl - hxL) + hpA * hyL; hxL = xl; hyL = yl
            val yr = hpG * (xr - hxR) + hpA * hyR; hxR = xr; hyR = yr

            val inL = preL[prePos]; val inR = preR[prePos]
            preL[prePos] = yl; preR[prePos] = yr
            prePos = if (prePos + 1 >= preLen) 0 else prePos + 1

            erBufL[erPos] = inL; erBufR[erPos] = inR
            var erOutL = 0.0
            for ((d, g) in erL) {
                var idx = erPos - d; if (idx < 0) idx += erMax
                erOutL += erBufL[idx] * g
            }
            var erOutR = 0.0
            for ((d, g) in erR) {
                var idx = erPos - d; if (idx < 0) idx += erMax
                erOutR += erBufR[idx] * g
            }
            erPos = if (erPos + 1 >= erMax) 0 else erPos + 1

            val d1 = damp; val d2 = 1.0 - d1
            val x = DoubleArray(8)
            for (k in 0 until 8) {
                val s = lines[k][pos[k]]
                lp[k] = s * d2 + lp[k] * d1
                x[k] = lp[k]
            }

            // 8x8 Fast Walsh-Hadamard 正交矩阵
            val a0 = x[0] + x[1]; val a1 = x[0] - x[1]; val a2 = x[2] + x[3]; val a3 = x[2] - x[3]
            val a4 = x[4] + x[5]; val a5 = x[4] - x[5]; val a6 = x[6] + x[7]; val a7 = x[6] - x[7]
            val b0 = a0 + a2; val b1 = a1 + a3; val b2 = a0 - a2; val b3 = a1 - a3
            val b4 = a4 + a6; val b5 = a5 + a7; val b6 = a4 - a6; val b7 = a5 - a7
            val invS8 = 0.35355339059327373
            val h = doubleArrayOf(
                (b0 + b4) * invS8, (b1 + b5) * invS8, (b2 + b6) * invS8, (b3 + b7) * invS8,
                (b0 - b4) * invS8, (b1 - b5) * invS8, (b2 - b6) * invS8, (b3 - b7) * invS8
            )

            val injL = inL * 0.5; val injR = inR * 0.5
            for (k in 0 until 8) {
                lines[k][pos[k]] = (if (k % 2 == 0) injL else injR) + h[k] * feedback
                pos[k] = if (pos[k] + 1 >= delays[k]) 0 else pos[k] + 1
            }

            val lateL = (x[0] + x[2] - x[4] + x[6]) * 0.5
            val lateR = (x[1] - x[3] + x[5] - x[7]) * 0.5
            return (erOutL * 0.35 + lateL * 0.65) to (erOutR * 0.35 + lateR * 0.65)
        }

        companion object {
            private val BASE_DELAYS = intArrayOf(977, 1181, 1367, 1559, 1783, 2017, 2269, 2591)
            private val ER_L_BASE = listOf(223 to 0.35, 467 to -0.28, 881 to 0.22, 1321 to -0.16)
            private val ER_R_BASE = listOf(271 to 0.35, 541 to -0.28, 953 to 0.22, 1487 to -0.16)
        }
    }
}
