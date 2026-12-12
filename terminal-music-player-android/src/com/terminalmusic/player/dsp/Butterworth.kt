package com.terminalmusic.player.dsp

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.math.tan

/**
 * scipy.signal.butter 设计管线移植（zpk 路径）。
 *
 * 为什么不能用 RBJ 公式凑：scipy butter 走"模拟巴特沃斯原型 → prewarping →
 * lp2xx 频变 → 双线性变换"的 zpk 路径，与 RBJ cookbook 的数字公式在截止频率
 * 定义上不同（scipy 的 fc 是 -3dB 点经预畸变对齐），两者系数系统性偏差。
 * 与 Python 参考实现对齐的唯一正确路径是原样移植 scipy 的设计流程。
 *
 * 移植范围（Python 端全部用例）：butter(order=2, low/high/bandpass)。
 * 数值验证由黄金向量对拍兜底。
 */

internal data class Cx(val re: Double, val im: Double) {
    operator fun plus(o: Cx) = Cx(re + o.re, im + o.im)
    operator fun minus(o: Cx) = Cx(re - o.re, im - o.im)
    operator fun times(o: Cx) = Cx(re * o.re - im * o.im, re * o.im + im * o.re)
    operator fun div(o: Cx): Cx {
        val d = o.re * o.re + o.im * o.im
        return Cx((re * o.re + im * o.im) / d, (im * o.re - re * o.im) / d)
    }
    operator fun unaryMinus() = Cx(-re, -im)
    fun scale(s: Double) = Cx(re * s, im * s)
    fun abs2() = re * re + im * im
    fun abs() = sqrt(abs2())

    companion object {
        val ZERO = Cx(0.0, 0.0)
        val ONE = Cx(1.0, 0.0)
        val J = Cx(0.0, 1.0)
        fun of(re: Double) = Cx(re, 0.0)
    }
}

internal data class Zpk(val z: List<Cx>, val p: List<Cx>, val k: Double)

internal object IirDesign {

    /** scipy buttap：N 阶巴特沃斯模拟原型极点（无零点，k=1）。
     * p_m = −sin(π(2m+1)/(2n)) + j·cos(π(2m+1)/(2n))，m = 0..n−1（左半平面单位圆）。
     * 对照 scipy.signal.filter_design.buttap */
    fun butterPrototype(n: Int): Zpk {
        val ps = (0 until n).map { m ->
            val ang = PI * (2.0 * m + 1.0) / (2.0 * n)
            Cx(-sin(ang), cos(ang))
        }
        return Zpk(emptyList(), ps, 1.0)
    }

    /** lp2lp/lp2hp/lp2bp 频变（对照 scipy zpk 版本） */
    fun lp2hp(zpk: Zpk, wo: Double): Zpk {
        val degree = zpk.p.size - zpk.z.size
        // z_i' = wo / z_i（复数除法）；p_i' = wo / p_i
        val z2 = zpk.z.map { Cx(wo, 0.0) / it }
        val p2 = zpk.p.map { Cx(wo, 0.0) / it }
        // 补充 degree 个零点在原点
        val zFull = z2 + List(degree) { Cx.ZERO }
        // k' = k · real(prod(-z)/prod(-p))
        val num = zpk.z.fold(Cx.ONE) { acc, z -> acc * (-z) }
        val den = zpk.p.fold(Cx.ONE) { acc, p -> acc * (-p) }
        val k2 = zpk.k * (num / den).re
        return Zpk(zFull, p2, k2)
    }

    fun lp2lp(zpk: Zpk, wo: Double): Zpk {
        val z2 = zpk.z.map { it.scale(wo) }
        val p2 = zpk.p.map { it.scale(wo) }
        val k2 = zpk.k * wo.pow(zpk.p.size - zpk.z.size)
        return Zpk(z2, p2, k2)
    }

    fun lp2bp(zpk: Zpk, wo: Double, bw: Double): Zpk {
        val degree = zpk.p.size - zpk.z.size
        val zLp = mutableListOf<Cx>()
        val pLp = mutableListOf<Cx>()
        // z' = (bw/2)·z ± sqrt((bw/2·z)^2 − wo^2)
        fun shift(c: Cx): Pair<Cx, Cx> {
            val t = c.scale(bw / 2.0)
            val inner = t * t - Cx(wo * wo, 0.0)
            val sq = csqrt(inner)
            return (t + sq) to (t - sq)
        }
        for (z in zpk.z) {
            val (a, b) = shift(z)
            zLp.add(a); zLp.add(b)
        }
        for (p in zpk.p) {
            val (a, b) = shift(p)
            pLp.add(a); pLp.add(b)
        }
        // 补充 degree 对零点在原点
        repeat(degree) { zLp.add(Cx.ZERO) }
        val k2 = zpk.k * bw.pow(degree)
        return Zpk(zLp, pLp, k2)
    }

    /** 双线性变换 zpk（对照 scipy bilinear_zpk，fs 为采样率） */
    fun bilinearZpk(zpk: Zpk, fs: Double): Zpk {
        val degree = zpk.p.size - zpk.z.size
        val fs2 = 2.0 * fs
        // z' = (fs2 + z)/(fs2 − z)
        fun map(c: Cx): Cx = (Cx(fs2, 0.0) + c) / (Cx(fs2, 0.0) - c)
        val z2 = zpk.z.map(::map)
        val p2 = zpk.p.map(::map)
        // 补充 degree 个零点在 z = -1
        val zFull = z2 + List(degree) { Cx(-1.0, 0.0) }
        // k' = k · real(prod(fs2 − z)/prod(fs2 − p))
        val num = zpk.z.fold(Cx.ONE) { acc, z -> acc * (Cx(fs2, 0.0) - z) }
        val den = zpk.p.fold(Cx.ONE) { acc, p -> acc * (Cx(fs2, 0.0) - p) }
        val k2 = zpk.k * (num / den).re
        return Zpk(zFull, p2, k2)
    }

    /** zpk → (b, a) 多项式系数（对照 scipy zpk2tf：poly 乘法 + 增益）。
     * 返回的虚部应为浮点残差量级，取实部（同 Python 端做法）。 */
    fun zpk2tf(zpk: Zpk): Pair<DoubleArray, DoubleArray> {
        val b = polyMulCx(zpk.z).map { (it * Cx(zpk.k, 0.0)).re }.toDoubleArray()
        val a = polyMulCx(zpk.p).map { it.re }.toDoubleArray()
        return b to a
    }

    /** scipy butter 完整设计（对照 butter() 内部 iirfilter 流程）。
     * bandpass 时 wn 为 [low, high]（归一化到 nyq=1，与 scipy 一致）。
     * 注意 scipy 内部 warped = 2·fs·tan(pi·wn/(fs/2)/2) 在 nyq=1 的归一体系下
     * 等价于 tan(pi·wn/2)，此处 fs 固定取 2.0（与 scipy 相同）。 */
    fun butter(order: Int, wn: DoubleArray, btype: String): Pair<DoubleArray, DoubleArray> {
        val fs = 2.0 // scipy 归一化设计固定采样率
        // 1. 模拟原型
        var zpk = butterPrototype(order)
        // 2. prewarping：warped = 2·fs·tan(pi·wn/fs)
        val warped = wn.map { 2.0 * fs * tan(PI * it / fs) }
        // 3. 频变
        zpk = when (btype) {
            "low" -> lp2lp(zpk, warped[0])
            "high" -> lp2hp(zpk, warped[0])
            "band" -> {
                val bw = warped[1] - warped[0]
                val wo = sqrt(warped[0] * warped[1])
                lp2bp(zpk, wo, bw)
            }
            else -> throw IllegalArgumentException("不支持的类型: $btype")
        }
        // 4. 双线性变换
        zpk = bilinearZpk(zpk, fs)
        // 5. zpk2tf
        return zpk2tf(zpk)
    }

    private fun csqrt(c: Cx): Cx {
        val r = c.abs()
        val re = sqrt((r + c.re) / 2.0)
        val im = if (c.im >= 0) sqrt((r - c.re) / 2.0) else -sqrt((r - c.re) / 2.0)
        return Cx(re, im)
    }

    /** poly(根列表)：由零点展开多项式系数（首一），对照 numpy.poly 的复数乘法 */
    private fun polyMulCx(roots: List<Cx>): List<Cx> {
        var coeffs = listOf(Cx.ONE)
        for (r in roots) {
            val next = MutableList(coeffs.size + 1) { Cx.ZERO }
            for (i in coeffs.indices) {
                next[i] = next[i] + coeffs[i]
                next[i + 1] = next[i + 1] - coeffs[i] * r
            }
            coeffs = next
        }
        return coeffs
    }
}

/**
 * 通用 IIR 滤波器（b/a 直接形式，DF2T 状态机），对标 scipy lfilter 的
 * 逐样本递推语义。供 butter 系数的各模块使用；单声道状态。
 */
class IirFilter(b: DoubleArray, a: DoubleArray) {
    private val b = b.copyOf()
    private val a = a.copyOf()
    private val len = maxOf(b.size, a.size)
    // DF2T 状态（scipy zi 语义：z_i 长度 = max(len(a), len(b)) - 1）
    private val z = DoubleArray(len - 1)

    fun process(x: Double): Double {
        // DF2T：y = b0·x + z0；z_i 逐级推进（scipy lfilter 的转置二型实现）
        val xn = x / a[0]  // a0 归一（scipy 的 a[0] 恒为 1 或已归一；防御性保留）
        val y = b[0] * xn + z[0]
        for (i in 0 until len - 2) {
            val bi = if (i + 1 < b.size) b[i + 1] else 0.0
            val ai = if (i + 1 < a.size) a[i + 1] else 0.0
            z[i] = bi * xn - ai * y + z[i + 1]
        }
        val bl = if (len - 1 < b.size) b[len - 1] else 0.0
        val al = if (len - 1 < a.size) a[len - 1] else 0.0
        z[len - 2] = bl * xn - al * y
        return y
    }

    fun reset() = z.fill(0.0)
}
