package com.terminalmusic.player.dsp

import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.pow

/**
 * 前瞻软限幅器（真峰值检测版）—— 对照 mp/limiter.py 的结构镜像移植。
 *
 * 处理模型与 Python 完全一致：
 *   ext = 滚动历史(histLen) + 当前块 → 延迟输出/前瞻检测/历史更新全部从
 *   ext 读取（非就地修改，输入不被覆写，无快照 hack）。
 *   - 延迟输出：ext[off + i]，off = histLen − line
 *   - 真峰值：ext 经 upfirdn 4× 过采样（每声道独立后取跨声道最大），
 *     前向滑动窗 [c, c+delay) 在 4× 网格上取 winSize=delay×4 跨度，
 *     按 idx=(off+i)×4+40 相位对齐抽取（对照 python maximum_filter1d
 *     origin=-win//2 的前向窗语义 + (arange+off)*4+40 抽取）
 *   - 软膝 → 一极释放平滑（min(目标, 平滑) 瞬时攻击）
 *   - 历史更新：ext 末尾 histLen 个输入样本
 *
 * 块间位级一致性依赖与 Python 相同的滚动历史宽度（line+10）。
 */
class SoftLimiter(
    val fs: Int,
    val channels: Int = 2,
    thresholdDb: Double = -0.5,
    releaseMs: Double = 150.0,
    kneeDb: Double = 3.0,
    val truePeak: Boolean = true
) {
    var threshold = 10.0.pow(thresholdDb / 20.0)
        private set
    var enabled = true
    private val knee = kneeDb
    private val releaseCoeff = exp(-1.0 / (fs * releaseMs / 1000.0))

    private val delay = max(1, (fs * 0.005).toInt())
    private val line = delay + (if (truePeak) EXTRA_DELAY else 0)
    private val winSize = delay * (if (truePeak) TP_UP else 1)
    private val histLen = line + FIR_HALF_IN

    // 滚动输入历史：扁平数组行主布局 [行*channels+列]（行=样本 idx，列=声道）。
    // 初始为全零且"填满"——对照 python _hist = zeros((hist_len, n_ch))：
    // 流起点的静音前缀正是前瞻延迟引入的 5.5ms 静音。
    // 扁平化+池化（耗电优化）：整句播放期内零分配，替代原版每块创建
    // extLen 个 DoubleArray 行对象（4096 帧块约 5MB/秒的 GC 压力）
    private var histFlat = DoubleArray(histLen * channels)

    // 释放一极滤波器状态（scipy lfilter zi 语义）
    private var ziRelease = 0.0

    // ---- 池化工作区（全部按需要扩容后复用；生命周期=模块实例） ----
    private var extFlat = DoubleArray(0)     // ext 拼接区（histLen+frames 行）
    private var xsBuf = DoubleArray(0)       // 单声道抽取
    private var signedBuf = DoubleArray(0)   // 过采样卷积输出
    private var peaksBuf = DoubleArray(0)    // 跨声道最大峰值
    private var gainBuf = DoubleArray(0)     // 逐帧增益
    private var spPeaksBuf = DoubleArray(0)  // 采样峰值检测用
    // 滑窗最大值单调队列：环形缓冲（dqHead/dqTail 只增不减，按 dqBuf.size 取模）。
    // 存活元素下标都落在 [lo, hi]，入队后弹出窗外元素前最多 winSize+步进 个；
    // 容量取 winSize+TP_UP+4 留足余量。旧实现把它当线性数组用——下降段只入队不弹尾，
    // dqTail 单调增长，累计 push 数一超过容量就 ArrayIndexOutOfBounds（低频内容必现）。
    private val dqBuf = IntArray(winSize + TP_UP + 4)

    fun setThreshold(linear: Double) {
        threshold = max(1e-3, linear)
    }

    fun reset() {
        histFlat.fill(0.0)
        ziRelease = 0.0
    }

    private fun ensureCapacity(frames: Int) {
        val extLen = histLen + frames
        val osLen = (extLen - 1) * TP_UP + FIR_TAPS
        if (extFlat.size < extLen * channels) extFlat = DoubleArray(extLen * channels)
        if (xsBuf.size < extLen) xsBuf = DoubleArray(extLen)
        if (signedBuf.size < osLen) signedBuf = DoubleArray(osLen)
        if (peaksBuf.size < osLen) peaksBuf = DoubleArray(osLen)
        if (spPeaksBuf.size < extLen) spPeaksBuf = DoubleArray(extLen)
        if (gainBuf.size < frames) gainBuf = DoubleArray(frames)
    }

    /**
     * 处理交错块。input: 交错布局 [L0,R0,…]；
     * 处理结果写入 input 原位（调用方语义同 EQ：就地）。
     * 全部工作区池化复用，稳态零分配（耗电优化）。
     */
    fun processInPlace(input: FloatArray, frames: Int) {
        if (!enabled || frames <= 0) return
        ensureCapacity(frames)

        // 1. 构建 ext（histLen + frames 行 × channels 列，扁平行主布局）
        val extLen = histLen + frames
        System.arraycopy(histFlat, 0, extFlat, 0, histLen * channels)
        for (i in 0 until frames) {
            val dstBase = (histLen + i) * channels
            val srcBase = i * channels
            for (ch in 0 until channels) {
                extFlat[dstBase + ch] = input[srcBase + ch].toDouble()
            }
        }
        val off = histLen - line

        // 2. 前瞻峰值序列（写入池化 gainBuf）
        val gain = gainBuf
        if (truePeak) {
            // upfirdn 全卷积：y[n] = Σ_k x[k]·h[n−4k]，长度 = (extLen−1)×4 + FIR_TAPS
            val osLen = (extLen - 1) * TP_UP + FIR_TAPS
            peaksBuf.fill(0.0, 0, osLen)
            val peaks = peaksBuf
            for (ch in 0 until channels) {
                // 该声道的 ext 序列（列抽取——扁平布局按步长取）
                val xs = xsBuf
                for (j in 0 until extLen) xs[j] = extFlat[j * channels + ch]
                // 带符号完整卷积后取绝对值（对照 python upfirdn→np.abs）；
                // 逐抽头取 abs 再 max 是错的——正负抽头的抵消信息会丢失
                signedBuf.fill(0.0, 0, osLen)
                val signed = signedBuf
                for (k in 0 until extLen) {
                    val xk = xs[k]
                    if (xk == 0.0) continue  // 零样本无贡献（流起点大段静音的免费加速）
                    val base = k * TP_UP
                    val end = minOf(FIR_TAPS, osLen - base)
                    for (t in 0 until end) {
                        signed[base + t] += xk * TP_FIR[t]
                    }
                }
                for (n2 in 0 until osLen) {
                    val a = abs(signed[n2])
                    if (a > peaks[n2]) peaks[n2] = a
                }
            }
            // 前向滑动窗最大值 + 相位对齐抽取
            // maximum_filter1d size=W(偶) origin=-W//2 实证为半开 [i, i+W) 前向窗；
            // idx=(off+i)*4+40 逐帧步进 4 个网格点。窗口下标随 i 单调前移——
            // 用单调队列求滑窗最大值（摊还 O(1)/元素，与逐点暴力扫描数学严格相等）。
            // nearest 边界：端点重复计入而 max 幂等，截断窗口结果相同。
            val cap = dqBuf.size
            var dqHead = 0
            var dqTail = 0
            // 首帧窗口起点之前的网格点永远落在窗外，直接跳过不入队（结果相同，
            // 且保证首轮入队量 ≤ winSize，队列容量有确定上界）
            var fedUpTo = off * TP_UP + TP_CENTER - 1  // 已入队到的网格下标（含）
            for (i in 0 until frames) {
                val idx = (off + i) * TP_UP + TP_CENTER
                val lo = idx
                val hi = minOf(idx + winSize - 1, osLen - 1)  // 闭区间入队上界
                // 入队 [fedUpTo+1, hi]（网格下标单调递增）
                var j = maxOf(fedUpTo + 1, 0)
                while (j <= hi) {
                    while (dqTail > dqHead && peaks[dqBuf[(dqTail - 1) % cap]] <= peaks[j]) dqTail--
                    dqBuf[dqTail % cap] = j
                    dqTail++
                    j++
                }
                fedUpTo = maxOf(fedUpTo, hi)
                // 弹出窗口外（< lo）
                while (dqTail > dqHead && dqBuf[dqHead % cap] < lo) dqHead++
                val m = if (dqTail > dqHead) peaks[dqBuf[dqHead % cap]] else 0.0
                gain[i] = softKneeGain(m, threshold, knee)
            }
        } else {
            // 采样峰值检测（ext 位置逐点取跨声道最大，前向窗）
            val peaks = spPeaksBuf
            for (j in 0 until extLen) {
                var m = 0.0
                val base = j * channels
                for (ch in 0 until channels) {
                    val a = abs(extFlat[base + ch])
                    if (a > m) m = a
                }
                peaks[j] = m
            }
            // 窗口随 i 逐样本单步前移——同样用单调队列（环形，见 dqBuf 注释）
            val cap = dqBuf.size
            var dqHead = 0
            var dqTail = 0
            var fedUpTo = off - 1
            for (i in 0 until frames) {
                val lo = off + i
                val hi = minOf(lo + winSize - 1, extLen - 1)
                var j = maxOf(fedUpTo + 1, 0)
                while (j <= hi) {
                    while (dqTail > dqHead && peaks[dqBuf[(dqTail - 1) % cap]] <= peaks[j]) dqTail--
                    dqBuf[dqTail % cap] = j
                    dqTail++
                    j++
                }
                fedUpTo = maxOf(fedUpTo, hi)
                while (dqTail > dqHead && dqBuf[dqHead % cap] < lo) dqHead++
                val m = if (dqTail > dqHead) peaks[dqBuf[dqHead % cap]] else 0.0
                gain[i] = softKneeGain(m, threshold, knee)
            }
        }

        // 3. 瞬时攻击 + 平滑释放：min(目标, 释放平滑)
        //    scipy lfilter([1-rc],[1,-rc], zi) DF2T 严格语义：
        //    y[n] = (1-rc)·x[n] + z；z' = -a1·y[n] = rc·y[n]
        //    （展开后等价 y[n] = (1-rc)·x[n] + rc·y[n-1]，但 zi 初值/跨块
        //    语义必须按 DF2T 维护——ziRelease 存的是 rc·y 而非 y 本身）
        for (i in 0 until frames) {
            val smoothed = (1.0 - releaseCoeff) * gain[i] + ziRelease
            ziRelease = releaseCoeff * smoothed
            if (smoothed < gain[i]) gain[i] = smoothed
        }

        // 4. 延迟输出 × 增益（写回 input 原位）
        for (i in 0 until frames) {
            val srcBase = (off + i) * channels  // ext 行基址
            val g = gain[i].toFloat()
            val dstBase = i * channels
            for (ch in 0 until channels) {
                input[dstBase + ch] = (extFlat[srcBase + ch] * g).toFloat()
            }
        }

        // 5. 滚动历史更新：ext 末尾 histLen 个输入样本
        System.arraycopy(extFlat, (extLen - histLen) * channels, histFlat, 0, histLen * channels)
    }

    companion object {
        private const val FIR_HALF_IN = 10
        private const val EXTRA_DELAY = 20
        private const val TP_UP = 4
        private const val TP_CENTER = 40
        private const val FIR_TAPS = 81

        /** scipy firwin(81, 1/4, kaiser β=5)×4 —— 离线生成嵌入（与采样率无关） */
        val TP_FIR = doubleArrayOf(
            -1.43196462078769568e-18, -1.13059757918446179e-03, -2.10316786171787585e-03, -1.90166793489277139e-03,
            3.70904109402389534e-18, 2.92651410896188754e-03, 5.01853092347182093e-03, 4.25231906685510572e-03,
            -6.98912230436160018e-18, -5.93205184378371546e-03, -9.79083397119889093e-03, -8.02612546126549309e-03,
            1.12142370289974226e-17, 1.06050900768054537e-02, 1.71151550289761131e-02, 1.37539590706317553e-02,
            -1.61839523823630361e-17, -1.75791652511574428e-02, -2.79832770109581137e-02, -2.22198855676997604e-02,
            2.15648306475030201e-17, 2.78669163595208769e-02, 4.40514840998362661e-02, 3.47952547503611181e-02,
            -2.69225591345881895e-17, -4.34230864421148374e-02, -6.86885349856813793e-02, -5.44254910687825069e-02,
            3.17729829459831803e-17, 6.89723387981749786e-02, 1.10589730072925455e-01, 8.92833485320461556e-02,
            -3.56446565576478195e-17, -1.20134350154546904e-01, -2.01884422823055326e-01, -1.73977742971540505e-01,
            3.81431334242211893e-17, 2.96542819604375174e-01, 6.33476086879873335e-01, 8.99632571010208548e-01,
            1.00063656508911181e+00, 8.99632571010208548e-01, 6.33476086879873335e-01, 2.96542819604375174e-01,
            3.81431334242211893e-17, -1.73977742971540505e-01, -2.01884422823055326e-01, -1.20134350154546904e-01,
            -3.56446565576478195e-17, 8.92833485320461556e-02, 1.10589730072925455e-01, 6.89723387981749786e-02,
            3.17729829459831803e-17, -5.44254910687825069e-02, -6.86885349856813793e-02, -4.34230864421148374e-02,
            -2.69225591345881895e-17, 3.47952547503611181e-02, 4.40514840998362661e-02, 2.78669163595208769e-02,
            2.15648306475030201e-17, -2.22198855676997604e-02, -2.79832770109581137e-02, -1.75791652511574428e-02,
            -1.61839523823630361e-17, 1.37539590706317553e-02, 1.71151550289761131e-02, 1.06050900768054537e-02,
            1.12142370289974226e-17, -8.02612546126549309e-03, -9.79083397119889093e-03, -5.93205184378371546e-03,
            -6.98912230436160018e-18, 4.25231906685510572e-03, 5.01853092347182093e-03, 2.92651410896188754e-03,
            3.70904109402389534e-18, -1.90166793489277139e-03, -2.10316786171787585e-03, -1.13059757918446179e-03,
            -1.43196462078769568e-18
        )

        /**
         * 下置软膝目标增益（≤1），对照 python _soft_knee_gain 的单样本形式：
         * - peak ≤ knee_lower(= threshold·10^(−knee/20))：直通
         * - knee_lower < peak < threshold：对数域二次压限 gr = −(x+W)²/(4W)
         * - peak ≥ threshold：指数渐近段，输出严格不超过 threshold
         */
        fun softKneeGain(peak: Double, threshold: Double, kneeDb: Double): Double {
            if (kneeDb <= 0.0) {
                return if (peak > threshold) threshold / peak else 1.0
            }
            val kneeLower = threshold * 10.0.pow(-kneeDb / 20.0)
            if (peak <= kneeLower) return 1.0
            val xDb = 20.0 * log10(peak / threshold)
            return if (peak < threshold) {
                val grDb = -((xDb + kneeDb) * (xDb + kneeDb)) / (4.0 * kneeDb)
                10.0.pow(grDb / 20.0)
            } else {
                val yDb = -(kneeDb * 0.25) * exp(-2.0 * xDb / kneeDb)
                10.0.pow((yDb - xDb) / 20.0)
            }
        }
    }
}
