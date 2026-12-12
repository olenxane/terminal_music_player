package com.terminalmusic.player.dsp

import kotlin.math.log10

/**
 * ITU-R BS.1770-4 响度分析 —— 对照 mp/loudness.py 移植。
 *
 * K-weighting 两级滤波器（pre-filter + RLB）：48kHz 官方系数经"模拟原型
 * 逆映射 → 目标采样率双线性重推"得到任意采样率系数（与 Python/libebur128
 * 相同的路径，复用 IirDesign 的 zpk 基础设施）。
 *
 * 测量流程：400ms 块 / 100ms 步进的均方能量（跨声道求和非平均）→
 * 绝对门限 −70 LUFS → 相对门限（能量域均值 −10 LU）→ 综合响度。
 *
 * 本类只做计量核心（float 块输入），整曲解码驱动在 Android 侧由
 * LoudnessMeasurement（MediaCodec 离线解码）承担。
 */
object LoudnessAnalyzer {

    const val ABS_GATE_LUFS = -70.0
    const val REL_GATE_OFFSET_LU = -10.0
    const val BLOCK_MS = 400.0
    const val STEP_MS = 100.0

    // ITU-R BS.1770-4 官方 48kHz 系数（a0=1 归一）
    private val PRE_B_48K = doubleArrayOf(1.53512485958697, -2.69169618940638, 1.19839281085285)
    private val PRE_A_48K = doubleArrayOf(1.0, -1.69065929318241, 0.73248077421585)
    private val RLB_B_48K = doubleArrayOf(1.0, -1.99004745483398, 0.99007225036621)
    private val RLB_A_48K = doubleArrayOf(1.0, -1.99004745483398, 0.99007225036621)

    private val cache = HashMap<Double, Pair<Pair<DoubleArray, DoubleArray>, Pair<DoubleArray, DoubleArray>>>()

    /** K-weighting 两级系数（带缓存），对照 python _k_weighting_coeffs */
    @Synchronized
    fun kWeightingCoeffs(fs: Double): Pair<Pair<DoubleArray, DoubleArray>, Pair<DoubleArray, DoubleArray>> {
        cache[fs]?.let { return it }
        val pre = redesignAtFs(PRE_B_48K, PRE_A_48K, fs)
        val rlb = redesignAtFs(RLB_B_48K, RLB_A_48K, fs)
        val result = pre to rlb
        cache[fs] = result
        return result
    }

    /** 48kHz 数字系数 → 逆映射模拟原型 → 目标 fs 双线性重推。
     * 对照 python _analog_prototype + _design_at_fs。 */
    private fun redesignAtFs(b48: DoubleArray, a48: DoubleArray, fs: Double): Pair<DoubleArray, DoubleArray> {
        val fs48 = 48000.0
        // 1. tf2zpk：求 b/a 的根（3 阶以内直接数值求解——scipy 用伴随矩阵特征值，
        //    此处为 2 阶系统用求根公式；高阶需扩展）
        val (z, p) = tf2zpk2nd(b48, a48)
        // 2. 逆双线性到 s 平面：s = 2·fs48·(z−1)/(z+1)
        fun inverseBilinear(c: Cx): Cx {
            val num = (c - Cx.ONE).scale(2.0 * fs48)
            val den = c + Cx.ONE
            return num / den
        }
        val zA = z.map(::inverseBilinear)
        val pA = p.map(::inverseBilinear)
        // 3. DC 增益对齐：H_a(0) = H_d(z=1)；k_a = dc·prod(−p_a)/prod(−z_a)
        val dc = b48.sum() / a48.sum()
        val prodP = pA.fold(Cx.ONE) { acc, c -> acc * (-c) }
        val prodZ = zA.fold(Cx.ONE) { acc, c -> acc * (-c) }
        val kA = if (prodZ.abs() > 1e-30) dc * (prodP / prodZ).re else dc * prodP.re
        // 4. 目标 fs 双线性重推（复用 Butterworth.kt 的 bilinearZpk）
        val zpkDigital = IirDesign.bilinearZpk(Zpk(zA, pA, kA), fs)
        // 5. zpk2tf
        return IirDesign.zpk2tf(zpkDigital)
    }

    /** 2 阶传递函数 → 零极点（对照 scipy tf2zpk 在 2 阶下的求根公式路径）。
     * b = [b0,b1,b2]，a = [1,a1,a2]（首一）。返回 (zeros, poles) 复数列表。 */
    private fun tf2zpk2nd(b: DoubleArray, a: DoubleArray): Pair<List<Cx>, List<Cx>> {
        fun roots2(c0: Double, c1: Double, c2: Double): List<Cx> {
            // c0·x² + c1·x + c2 = 0 的根（首一化）
            if (c0 == 0.0) {
                return if (c1 != 0.0) listOf(Cx(-c2 / c1, 0.0)) else emptyList()
            }
            val a0 = c1 / c0
            val a1 = c2 / c0
            val disc = a0 * a0 - 4.0 * a1
            return if (disc >= 0) {
                val sq = kotlin.math.sqrt(disc)
                listOf(Cx((-a0 + sq) / 2.0, 0.0), Cx((-a0 - sq) / 2.0, 0.0))
            } else {
                val sq = kotlin.math.sqrt(-disc)
                listOf(Cx(-a0 / 2.0, sq / 2.0), Cx(-a0 / 2.0, -sq / 2.0))
            }
        }
        return roots2(b[0], b[1], b[2]) to roots2(a[0], a[1], a[2])
    }

    /** 由 400ms 块均方能量序列计算带门限的综合响度（对照 python _integrated_lufs） */
    fun integratedLufs(blockMeans: List<Double>): Double {
        if (blockMeans.isEmpty()) return Double.NEGATIVE_INFINITY
        val gated = blockMeans.filter { ms ->
            ms > 0 && (-0.691 + 10 * log10(ms)) > ABS_GATE_LUFS
        }
        if (gated.isEmpty()) return Double.NEGATIVE_INFINITY
        val meanLufs = -0.691 + 10 * log10(gated.sum() / gated.size)
        val relGate = meanLufs + REL_GATE_OFFSET_LU
        var gated2 = gated.filter { ms -> (-0.691 + 10 * log10(ms)) > relGate }
        if (gated2.isEmpty()) gated2 = gated
        return -0.691 + 10 * log10(gated2.sum() / gated2.size)
    }

    /**
     * 流式测量器：喂入交错块（double 数组），内部完成 K-weighting 滤波、
     * 400ms/100ms 重叠块能量累计。result() 返回综合 LUFS。
     * 对照 python _measure_stream 的干路测量路径。
     */
    class Meter(val fs: Int, val channels: Int) {
        private val coeffs = kWeightingCoeffs(fs.toDouble())
        private val preFilters = Array(channels) { IirFilter(coeffs.first.first, coeffs.first.second) }
        private val rlbFilters = Array(channels) { IirFilter(coeffs.second.first, coeffs.second.second) }

        private val blockSize = (fs * BLOCK_MS / 1000.0).toInt()
        private val stepSize = (fs * STEP_MS / 1000.0).toInt()

        // 重叠缓冲（跨块保留未完成窗口的尾部），行=帧，列=声道
        private var overlap = Array(0) { DoubleArray(channels) }
        val blockMeans = ArrayList<Double>()

        /** 喂入一个交错块（与播放管线布局一致） */
        fun feed(buf: FloatArray, frames: Int) {
            // K-weighting：逐声道滤波
            val weighted = Array(frames) { DoubleArray(channels) }
            for (ch in 0 until channels) {
                val pre = preFilters[ch]
                val rlb = rlbFilters[ch]
                for (f in 0 until frames) {
                    val x = buf[f * channels + ch].toDouble()
                    weighted[f][ch] = rlb.process(pre.process(x))
                }
            }
            // 拼接 overlap 并提取完整 400ms 块的均方能量（对照 python 同名函数）
            val combined = concatRows(overlap, weighted)
            val nBlocks = (combined.size - blockSize) / stepSize + 1
            var used = 0
            for (i in 0 until maxOf(nBlocks, 0)) {
                var ms = 0.0
                val base = i * stepSize
                for (j in 0 until blockSize) {
                    for (ch in 0 until channels) {
                        val v = combined[base + j][ch]
                        ms += v * v
                    }
                }
                ms /= blockSize.toDouble()  // mean over frames per channel, then sum channels
                // 注意：python 是 mean(axis=0).sum()——先对每声道取帧均值再跨声道求和，
                // 等价于 (总能量/帧数)，与上面逐元素累加后除以帧数一致
                blockMeans.add(ms)
                used = (i + 1) * stepSize
            }
            overlap = combined.drop(used).map { it.copyOf() }.toTypedArray()
        }

        fun result(): Double = integratedLufs(blockMeans)

        private fun concatRows(a: Array<DoubleArray>, b: Array<DoubleArray>): Array<DoubleArray> {
            if (a.isEmpty()) return b
            if (b.isEmpty()) return a
            return Array(a.size + b.size) { i -> if (i < a.size) a[i] else b[i - a.size] }
        }
    }
}
