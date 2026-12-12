package com.terminalmusic.player.dsp

import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.tanh

/**
 * 虚拟低音增强 v2 —— 对照 mp/vbe.py 移植。
 *
 * HPF→LPF 提取 30-120Hz 低频 → 奇次谐波（tanh 软饱和后 x³）+ 偶次谐波（tanh 后平方
 * → 60-240Hz 带通）双路径 → 包络跟随调制强度 → cut-then-boost 混回
 * （混回前对原信号 80Hz 挖 -1.5dB）。
 *
 * 流式：所有 IIR/包络状态逐声道独立；reset() 清空（seek 语义）。
 * 输入为交错多声道块（就地处理）。
 */
class VirtualBassEnhancer(
    val fs: Int,
    val channels: Int = 2,
    gainDb: Double = -3.0,
    hpfFc: Double = 30.0,
    lpfFc: Double = 120.0,
    bpfLow: Double = 125.0,
    bpfHigh: Double = 275.0
) {
    var enabled = true
    private val gain = 10.0.pow(gainDb / 20.0)

    private val nyq = fs / 2.0

    // butter 系数（scipy 设计路径）
    private val baHpf = IirDesign.butter(2, doubleArrayOf(hpfFc / nyq), "high")
    private val baLpf = IirDesign.butter(2, doubleArrayOf(lpfFc / nyq), "low")
    private val baBpf = IirDesign.butter(2, doubleArrayOf(bpfLow / nyq, bpfHigh / nyq), "band")
    private val baEv = IirDesign.butter(2, doubleArrayOf(60.0 / nyq, 240.0 / nyq), "band")
    // cut-then-boost：80Hz -1.5dB peaking（RBJ——与 python _peaking_eq 一致）
    private val dipBiquad = Biquad.peaking(80.0, -1.5, 1.0, fs.toDouble())

    // 包络参数
    private val envAttackWin = max(1, (fs * 0.020).toInt())  // 20ms 峰值窗
    private val envReleaseA = exp(-1.0 / (fs * 0.150))       // 150ms 释放
    private val peakReleaseA = exp(-1.0 / (fs * 2.0))        // 2s 慢峰值跟踪

    private class ChannelState(
        baHpf: Pair<DoubleArray, DoubleArray>,
        baLpf: Pair<DoubleArray, DoubleArray>,
        baBpf: Pair<DoubleArray, DoubleArray>,
        baEv: Pair<DoubleArray, DoubleArray>,
        dip: Biquad
    ) {
        val hpf = IirFilter(baHpf.first, baHpf.second)
        val lpf = IirFilter(baLpf.first, baLpf.second)
        val bpf = IirFilter(baBpf.first, baBpf.second)
        val ev = IirFilter(baEv.first, baEv.second)
        val dipEq = Biquad(dip.b0, dip.b1, dip.b2, dip.a1, dip.a2)
        var ziEnv = 0.0   // 一极包络状态（DF2T: z = a·y）
        var ziPeak = 0.0  // 慢峰值跟踪状态
        fun reset() {
            hpf.reset(); lpf.reset(); bpf.reset(); ev.reset(); dipEq.reset()
            ziEnv = 0.0; ziPeak = 0.0
        }
    }

    private val states = Array(channels) { ChannelState(baHpf, baLpf, baBpf, baEv, dipBiquad) }

    fun reset() = states.forEach { it.reset() }

    fun processInPlace(buf: FloatArray, frames: Int) {
        if (!enabled || frames <= 0) return
        for (ch in 0 until min(channels, this.channels)) {
            val st = states[ch]
            // 先过 HPF+LPF 提取 bass 序列（包络需要滑窗——按块缓存 bass/rect 序列）
            val bass = DoubleArray(frames)
            for (f in 0 until frames) {
                val x = buf[f * channels + ch].toDouble()
                bass[f] = st.lpf.process(st.hpf.process(x))
            }
            // 包络：滑动峰值 + 一极平滑 + 慢峰值归一
            // maximum_filter1d(rect, W) origin=0 的实证语义为窗口 [i+2-W, i+1] 闭区间。
            // 性能：滑窗最大值用单调队列实现（摊还 O(1)/帧）——结果与逐点暴力
            // 扫描数学上严格相等（max 运算与求法无关），不存在近似误差问题。
            // 边界：nearest 钳制重复计入端点，而 max 幂等，故截断窗口结果相同。
            val w = envAttackWin
            val rect = DoubleArray(frames) { abs(bass[it]) }
            val harmOut = DoubleArray(frames)
            // 单调递减队列（存下标，队首即窗口最大值下标）
            val deque = IntArray(frames + 2)
            var dqHead = 0
            var dqTail = 0
            var prevHi = -1
            var prevLo = 0
            for (f in 0 until frames) {
                val lo = maxOf(f + 2 - w, 0)
                val hi = minOf(f + 1, frames - 1)
                // 入队新下标（hi 单调递增）
                for (j in maxOf(hi, prevHi + 1 - 1).coerceAtLeast(prevHi + 1)..hi) {
                    if (j in 0 until frames) {
                        while (dqTail > dqHead && rect[deque[dqTail - 1]] <= rect[j]) dqTail--
                        deque[dqTail++] = j
                    }
                }
                prevHi = maxOf(prevHi, hi)
                // 弹出窗口外下标
                while (dqTail > dqHead && deque[dqHead] < lo) dqHead++
                prevLo = lo
                val peak = if (dqTail > dqHead) rect[deque[dqHead]] else 0.0
                // 一极释放平滑（DF2T: y = (1-a)·x + z; z = a·y）
                val env = (1.0 - envReleaseA) * peak + st.ziEnv
                st.ziEnv = envReleaseA * env
                // 慢峰值跟踪
                val slow = (1.0 - peakReleaseA) * env + st.ziPeak
                st.ziPeak = peakReleaseA * slow
                val mod = (env / (slow + 1e-6)).coerceIn(0.0, 1.0)
                val modGain = 0.35 + 0.65 * mod

                // 奇次谐波路径：tanh 软饱和（对照 python np.tanh，替代硬削避免大低频失真）
                val b = tanh(bass[f])
                val harmOddRaw = -(b * b * b) / 3.0
                val harmOdd = st.bpf.process(harmOddRaw)
                // 偶次谐波路径：平滑平方 b² → 带通（替代全波整流，降低高阶混叠谐波）
                val harmEven = st.ev.process(b * b)
                harmOut[f] = (harmOdd + 0.6 * harmEven) * (gain * modGain)
            }
            // cut-then-boost 混回（damped 为挖槽后的原信号）
            for (f in 0 until frames) {
                val idx = f * channels + ch
                val x = buf[idx].toDouble()
                val damped = st.dipEq.process(x)
                buf[idx] = (damped + harmOut[f]).toFloat()
            }
        }
    }
}
