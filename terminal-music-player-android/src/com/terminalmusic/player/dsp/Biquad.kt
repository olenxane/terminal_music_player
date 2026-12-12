package com.terminalmusic.player.dsp

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.cosh
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Matched Biquad / RBJ Audio EQ Cookbook 双二阶滤波器 —— 对照 mp/equalizer.py 移植。
 *
 * - Peaking 采用 Vicanek Matched Biquad，消除传统双线性变换在高频的频率挤压；
 * - LowShelf / HighShelf 完整支持用户 Q 值；
 * - 支持 peaking / lowshelf / highshelf / highpass / lowpass / notch / bandpass / allpass；
 * - 内部全程 double 运算，Direct Form II Transposed 与 scipy.signal.sosfilt 一致。
 */
class Biquad(
    val b0: Double, val b1: Double, val b2: Double,
    val a1: Double, val a2: Double
) {
    private var z1 = 0.0
    private var z2 = 0.0

    fun process(x: Double): Double {
        val y = b0 * x + z1
        z1 = b1 * x - a1 * y + z2
        z2 = b2 * x - a2 * y
        return y
    }

    fun reset() {
        z1 = 0.0
        z2 = 0.0
    }

    companion object {
        /** Vicanek Matched Peaking Biquad（对照 python _peaking_sos） */
        fun peaking(freq: Double, gainDb: Double, q: Double, fs: Double): Biquad {
            val qSafe = max(q, 0.05)
            val g = 10.0.pow(gainDb / 20.0)
            if (abs(g - 1.0) < 1e-9) return Biquad(1.0, 0.0, 0.0, 0.0, 0.0)
            val w0 = 2.0 * PI * freq / fs
            if (w0 <= 1e-6 || w0 >= PI - 1e-4) return Biquad(1.0, 0.0, 0.0, 0.0, 0.0)

            val sqrtG = sqrt(g)
            val inv2qg = 1.0 / (2.0 * qSafe * sqrtG)
            val a2 = exp(-w0 / (qSafe * sqrtG))
            val a1 = if (inv2qg <= 1.0) {
                -2.0 * exp(-w0 * inv2qg) * cos(w0 * sqrt(max(0.0, 1.0 - inv2qg * inv2qg)))
            } else {
                -2.0 * exp(-w0 * inv2qg) * cosh(w0 * sqrt(inv2qg * inv2qg - 1.0))
            }

            val halfSin = sin(w0 * 0.5)
            val phi1 = halfSin * halfSin
            val phi0 = 1.0 - phi1
            val phi2 = 4.0 * phi0 * phi1

            val bigA0 = (1.0 + a1 + a2).let { it * it }
            val bigA1 = (1.0 - a1 + a2).let { it * it }
            val bigA2 = -4.0 * a2

            val r1 = (bigA0 * phi0 + bigA1 * phi1 + bigA2 * phi2) * (g * g)
            val bigB0 = bigA0
            val rNyq = PI / w0
            val numNyq = (1.0 - rNyq * rNyq).let { it * it } + (g * rNyq / (qSafe * sqrtG)).let { it * it }
            val denNyq = (1.0 - rNyq * rNyq).let { it * it } + (rNyq / (qSafe * sqrtG)).let { it * it }
            val gNyqSq = if (denNyq > 1e-18) numNyq / denNyq else 1.0
            val bigB1 = bigA1 * gNyqSq
            val bigB2 = (r1 - bigB0 * phi0 - bigB1 * phi1) / max(phi2, 1e-18)

            val sqrtB0 = sqrt(max(bigB0, 0.0))
            val sqrtB1 = sqrt(max(bigB1, 0.0))
            val w = 0.5 * (sqrtB0 + sqrtB1)
            val disc = w * w + bigB2
            if (disc < 0.0) {
                val alpha = sin(w0) / (2.0 * qSafe)
                val cw = cos(w0)
                return normalized(
                    1.0 + alpha * sqrtG, -2.0 * cw, 1.0 - alpha * sqrtG,
                    1.0 + alpha / sqrtG, -2.0 * cw, 1.0 - alpha / sqrtG
                )
            }
            val b0 = 0.5 * (w + sqrt(disc))
            val b2 = 0.5 * (w - sqrt(disc))
            val b1 = 0.5 * (sqrtB0 - sqrtB1)
            return Biquad(b0, b1, b2, a1, a2)
        }

        /** RBJ shelf 公共量：完整使用用户 Q 值（对照 python _shelf_alpha） */
        private fun shelfAlpha(a: Double, w0: Double, q: Double): Pair<Double, Double> {
            val qSafe = max(q, 0.1)
            val alpha = sin(w0) / (2.0 * qSafe)
            return alpha to 2.0 * sqrt(a) * alpha
        }

        /** RBJ low shelf（对照 python _low_shelf_sos） */
        fun lowShelf(freq: Double, gainDb: Double, q: Double, fs: Double): Biquad {
            val a = 10.0.pow(gainDb / 40.0)
            val w0 = 2.0 * PI * freq / fs
            val cw = cos(w0)
            val (_, sa) = shelfAlpha(a, w0, q)
            val b0 = a * ((a + 1) - (a - 1) * cw + sa)
            val b1 = 2 * a * ((a - 1) - (a + 1) * cw)
            val b2 = a * ((a + 1) - (a - 1) * cw - sa)
            val a0 = (a + 1) + (a - 1) * cw + sa
            val a1 = -2 * ((a - 1) + (a + 1) * cw)
            val a2 = (a + 1) + (a - 1) * cw - sa
            return normalized(b0, b1, b2, a0, a1, a2)
        }

        /** RBJ high shelf（对照 python _high_shelf_sos） */
        fun highShelf(freq: Double, gainDb: Double, q: Double, fs: Double): Biquad {
            val a = 10.0.pow(gainDb / 40.0)
            val w0 = 2.0 * PI * freq / fs
            val cw = cos(w0)
            val (_, sa) = shelfAlpha(a, w0, q)
            val b0 = a * ((a + 1) + (a - 1) * cw + sa)
            val b1 = -2 * a * ((a - 1) + (a + 1) * cw)
            val b2 = a * ((a + 1) + (a - 1) * cw - sa)
            val a0 = (a + 1) - (a - 1) * cw + sa
            val a1 = 2 * ((a - 1) - (a + 1) * cw)
            val a2 = (a + 1) - (a - 1) * cw - sa
            return normalized(b0, b1, b2, a0, a1, a2)
        }

        /** RBJ 二阶低通 */
        fun lowpass(freq: Double, q: Double, fs: Double): Biquad {
            val qSafe = max(q, 0.1)
            val w0 = 2.0 * PI * freq / fs
            val cw = cos(w0)
            val alpha = sin(w0) / (2.0 * qSafe)
            return normalized((1 - cw) / 2, 1 - cw, (1 - cw) / 2, 1 + alpha, -2 * cw, 1 - alpha)
        }

        /** RBJ 二阶高通 */
        fun highpass(freq: Double, q: Double, fs: Double): Biquad {
            val qSafe = max(q, 0.1)
            val w0 = 2.0 * PI * freq / fs
            val cw = cos(w0)
            val alpha = sin(w0) / (2.0 * qSafe)
            return normalized((1 + cw) / 2, -(1 + cw), (1 + cw) / 2, 1 + alpha, -2 * cw, 1 - alpha)
        }

        /** RBJ 陷波滤波器（Notch） */
        fun notch(freq: Double, q: Double, fs: Double): Biquad {
            val qSafe = max(q, 0.1)
            val w0 = 2.0 * PI * freq / fs
            val cw = cos(w0)
            val alpha = sin(w0) / (2.0 * qSafe)
            return normalized(1.0, -2.0 * cw, 1.0, 1.0 + alpha, -2.0 * cw, 1.0 - alpha)
        }

        /** RBJ 带通滤波器（0dB 峰值增益） */
        fun bandpass(freq: Double, q: Double, fs: Double): Biquad {
            val qSafe = max(q, 0.1)
            val w0 = 2.0 * PI * freq / fs
            val cw = cos(w0)
            val alpha = sin(w0) / (2.0 * qSafe)
            return normalized(alpha, 0.0, -alpha, 1.0 + alpha, -2.0 * cw, 1.0 - alpha)
        }

        /** RBJ 二阶全通滤波器（Allpass） */
        fun allpass(freq: Double, q: Double, fs: Double): Biquad {
            val qSafe = max(q, 0.1)
            val w0 = 2.0 * PI * freq / fs
            val cw = cos(w0)
            val alpha = sin(w0) / (2.0 * qSafe)
            return normalized(1.0 - alpha, -2.0 * cw, 1.0 + alpha, 1.0 + alpha, -2.0 * cw, 1.0 - alpha)
        }

        private fun normalized(
            b0: Double, b1: Double, b2: Double,
            a0: Double, a1: Double, a2: Double
        ) = Biquad(b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)

        /** 由 scipy SOS 行 [b0,b1,b2,1,a1,a2] 直接构造（黄金向量测试用） */
        fun fromSosRow(row: DoubleArray): Biquad {
            require(row.size == 6)
            return Biquad(row[0], row[1], row[2], row[4], row[5])
        }
    }
}
