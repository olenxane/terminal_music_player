package com.terminalmusic.player.dsp

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.min

/**
 * 频谱截断检测 + 轻量级 SBR（Spectral Band Replication）高频重建 —— 对照 mp/sbr.py 移植。
 *
 * - 自动检测有损音源在 10~18kHz 处被编码器一刀切的频谱断崖；无截断的音源零干预直通；
 * - 检测到截断时，用 50% 重叠 Hann 窗 STFT-OLA 把 [fc/2, fc] 的高频谱包络按自然滚降
 *   复制到 [fc, min(fc·1.45, nyq·0.94)]，只叠加新增的高频（原 [0, fc] 零改动）。
 *
 * 与 python 的唯一行为差异（Android 平台适配）：python 的检测以解码块（4096 帧）为单位，
 * 而 media3/MediaCodec 常以 1024 帧小块送入，单块不足 2048 帧时 python 的检测恒返回 0，
 * 3 次投票全 0 后会把"无截断"永久锁死——SBR 在 Android 上将永不生效。
 * 因此检测前先累积到 [DETECT_MIN_FRAMES]（=python 解码块长）再投票；
 * 块长 ≥ 该值时与 python 逐位一致（黄金向量即在此条件下对拍）。
 */
class SpectralBandReplicator(
    fs: Int,
    val channels: Int = 2,
    mix: Double = 0.25,
    val autoDetect: Boolean = true,
    manualCutoffHz: Double = 15500.0,
    val fftSize: Int = 1024
) {
    var enabled = true
    val fs: Int = max(8000, fs)
    val mix: Double = mix.coerceIn(0.0, 0.6)
    val manualCutoffHz: Double = manualCutoffHz.coerceIn(10000.0, 18500.0)

    var detectedCutoffHz = 0.0
        private set

    private val hop = fftSize / 2
    private val win = DoubleArray(fftSize) { 0.5 - 0.5 * cos(2.0 * PI * it / (fftSize - 1)) }
    private val nBins = fftSize / 2 + 1

    private val detectVotes = ArrayList<Double>()
    private var detectLocked = false
    private var detectBuf = Array(channels) { DoubleArray(0) }
    private var detectLen = 0

    private val inQ = FrameQueue(channels)
    private val outQ = FrameQueue(channels)
    private val ola = Array(channels) { DoubleArray(fftSize) }

    // 复用工作区
    private val re = DoubleArray(fftSize)
    private val im = DoubleArray(fftSize)
    private val frame = Array(channels) { DoubleArray(fftSize) }

    init { reset() }

    fun reset() {
        inQ.clear(); outQ.clear()
        for (c in 0 until channels) ola[c].fill(0.0)
        detectVotes.clear()
        detectLocked = false
        detectedCutoffHz = 0.0
        detectBuf = Array(channels) { DoubleArray(0) }
        detectLen = 0
    }

    fun processInPlace(buf: FloatArray, frames: Int) {
        if (!enabled || frames <= 0 || fs < 32000) return
        if (mix <= 1e-4) return
        val ch = channels
        val n = frames

        val inp = Array(ch) { c -> DoubleArray(n) { f -> buf[f * ch + c].toDouble() } }
        val fc = activeCutoff(inp, n)
        if (fc <= 0.0) return

        inQ.append(inp, n)
        val N = fftSize
        val H = hop
        while (inQ.len >= N) {
            for (c in 0 until ch) System.arraycopy(inQ.data[c], 0, frame[c], 0, N)
            inQ.drop(H)
            for (c in 0 until ch) {
                val added = synthesizeAdded(frame[c], fc)
                if (added != null) {
                    val o = ola[c]
                    for (i in 0 until N) o[i] += added[i] * win[i]
                }
            }
            // 输出 ola 前 H 点，再左移
            outQ.appendFrom(ola, H)
            for (c in 0 until ch) {
                val o = ola[c]
                System.arraycopy(o, H, o, 0, N - H)
                java.util.Arrays.fill(o, N - H, N, 0.0)
            }
        }

        // 与当前输入块等长输出新增高频，叠加回原输入
        val avail = outQ.len
        if (avail >= n) {
            for (f in 0 until n) for (c in 0 until ch) buf[f * ch + c] = (inp[c][f] + outQ.data[c][f]).toFloat()
            outQ.drop(n)
        } else if (avail > 0) {
            val pad = n - avail
            for (f in 0 until n) for (c in 0 until ch) {
                val hf = if (f < pad) 0.0 else outQ.data[c][f - pad]
                buf[f * ch + c] = (inp[c][f] + hf).toFloat()
            }
            outQ.clear()
        }
        // avail == 0：无新增高频，buf 保持不变
    }

    /** 对应 python _active_cutoff：未锁定时累积检测块并投票 */
    private fun activeCutoff(inp: Array<DoubleArray>, n: Int): Double {
        if (!autoDetect) return manualCutoffHz
        if (detectLocked) return detectedCutoffHz

        // 累积检测缓冲
        val newLen = detectLen + n
        if (detectBuf[0].size < newLen) {
            detectBuf = Array(channels) { c -> detectBuf[c].copyOf(max(newLen, 4096 + n)) }
        }
        for (c in 0 until channels) System.arraycopy(inp[c], 0, detectBuf[c], detectLen, n)
        detectLen = newLen
        if (detectLen < DETECT_MIN_FRAMES) return detectedCutoffHz

        val fcDet = detectSpectralCutoff(detectBuf, detectLen, fs)
        var energy = 0.0
        for (c in 0 until channels) for (i in 0 until detectLen) {
            val v = detectBuf[c][i]; energy += v * v
        }
        energy /= (detectLen.toDouble() * channels)
        detectLen = 0
        if (energy > 1e-6) {
            detectVotes.add(fcDet)
            if (detectVotes.size >= 3) {
                val pos = detectVotes.filter { it > 0.0 }.sorted()
                detectedCutoffHz = if (pos.size >= 2) median(pos) else 0.0
                detectLocked = true
            } else if (fcDet > 0.0) {
                detectedCutoffHz = fcDet
            }
        }
        return detectedCutoffHz
    }

    /** 单声道帧的新增高频时域信号（hf_time），无需合成时返回 null */
    private fun synthesizeAdded(frame: DoubleArray, fc: Double): DoubleArray? {
        val nyq = fs * 0.5
        val targetHi = min(fc * 1.45, nyq * 0.94)
        if (targetHi <= fc + 400.0) return null

        val binHz = fs.toDouble() / fftSize
        val dstLo = Math.rint(fc / binHz).toInt()
        val dstHi = Math.rint(targetHi / binHz).toInt()
        val width = dstHi - dstLo
        val srcLo = max(1, dstLo - width)
        val srcHi = srcLo + width
        if (width <= 2 || dstHi >= nBins || srcLo < 1) return null

        // 自然高频滚降包络 + 拼接边界 4-bin 淡入淡出
        val taper = DoubleArray(width) { 1.0 + (0.25 - 1.0) * it / (width - 1) }
        val fadeN = min(4, width / 2)
        for (i in 0 until fadeN) {
            taper[i] *= if (fadeN == 1) 0.0 else i.toDouble() / (fadeN - 1)
        }
        for (i in 0 until fadeN) {
            // linspace(1, 0, fadeN) 对应 taper[-fadeN:]
            taper[width - fadeN + i] *= if (fadeN == 1) 1.0 else 1.0 - i.toDouble() / (fadeN - 1)
        }

        // rfft(frame * win)
        for (i in 0 until fftSize) { re[i] = frame[i] * win[i]; im[i] = 0.0 }
        Convolver.fftInPlace(re, im, inverse = false)

        // 复制 [srcLo, srcHi) → [dstLo, dstHi)，其余清零；Hermitian 对称展开后逆变换取实部
        val outRe = DoubleArray(fftSize)
        val outIm = DoubleArray(fftSize)
        for (k in 0 until width) {
            val g = taper[k] * mix
            val sr = re[srcLo + k] * g
            val si = im[srcLo + k] * g
            val d = dstLo + k
            outRe[d] = sr; outIm[d] = si
            outRe[fftSize - d] = sr; outIm[fftSize - d] = -si
        }
        Convolver.fftInPlace(outRe, outIm, inverse = true)
        return outRe
    }

    /** 按列存储的定长增长队列（每声道一条） */
    private class FrameQueue(val ch: Int) {
        var data = Array(ch) { DoubleArray(4096) }
        var len = 0

        fun clear() { len = 0 }

        private fun ensure(extra: Int) {
            val need = len + extra
            if (data[0].size < need) {
                val cap = max(need, data[0].size * 2)
                data = Array(ch) { c -> data[c].copyOf(cap) }
            }
        }

        fun append(src: Array<DoubleArray>, count: Int) {
            ensure(count)
            for (c in 0 until ch) System.arraycopy(src[c], 0, data[c], len, count)
            len += count
        }

        fun appendFrom(src: Array<DoubleArray>, count: Int) = append(src, count)

        fun drop(k: Int) {
            val keep = len - k
            if (keep > 0) for (c in 0 until ch) System.arraycopy(data[c], k, data[c], 0, keep)
            len = max(0, keep)
        }
    }

    companion object {
        /** python 解码块长（_DECODE_CHUNK）：检测至少累积这么多帧再投票 */
        const val DETECT_MIN_FRAMES = 4096

        private fun median(sorted: List<Double>): Double {
            val m = sorted.size
            return if (m % 2 == 1) sorted[m / 2] else (sorted[m / 2 - 1] + sorted[m / 2]) / 2.0
        }

        /**
         * 检测有损编码高频截断，返回截断频率（Hz）；无明显截断返回 0.0。
         * data 按声道分列，有效帧数 n。对照 python detect_spectral_cutoff。
         */
        fun detectSpectralCutoff(data: Array<DoubleArray>, n: Int, fs: Int, fftSize: Int = 2048): Double {
            if (n <= 0 || fs < 32000) return 0.0
            if (n < fftSize) return 0.0
            val chs = data.size

            val step = if (n > fftSize) max(fftSize / 2, (n - fftSize) / 3) else fftSize
            val win = DoubleArray(fftSize) { 0.5 - 0.5 * cos(2.0 * PI * it / (fftSize - 1)) }
            val half = fftSize / 2 + 1
            val psd = DoubleArray(half)
            var frames = 0
            val re = DoubleArray(fftSize)
            val im = DoubleArray(fftSize)
            var start = 0
            val stride = max(1, step)
            while (start <= n - fftSize) {
                if (frames >= 4) break
                var ms = 0.0
                for (c in 0 until chs) for (i in 0 until fftSize) {
                    val v = data[c][start + i]; ms += v * v
                }
                ms /= (fftSize.toDouble() * chs)
                if (ms < 1e-7) { start += stride; continue }
                for (c in 0 until chs) {
                    for (i in 0 until fftSize) { re[i] = data[c][start + i] * win[i]; im[i] = 0.0 }
                    Convolver.fftInPlace(re, im, inverse = false)
                    for (k in 0 until half) psd[k] += re[k] * re[k] + im[k] * im[k]
                }
                frames++
                start += stride
            }
            if (frames == 0) return 0.0
            for (k in 0 until half) psd[k] /= frames

            // 频率轴口径逐位对齐 numpy.fft.rfftfreq(n, 1/fs)：k · (1/(n·d))，d=1/fs。
            // 直接用 k·fs/n 在整数倍频率边界（如 48k 的 10500Hz）会与 numpy 差 1ulp，
            // 使边界 bin 归属不同的频带。
            val binHz = 1.0 / (fftSize * (1.0 / fs))
            // 基准中高频参考带：4kHz ~ 9kHz（含端点）
            var refSum = 0.0
            var refCnt = 0
            for (k in 0 until half) {
                val f = k * binHz
                if (f >= 4000.0 && f <= 9000.0) { refSum += psd[k]; refCnt++ }
            }
            val refE = if (refCnt > 0) refSum / refCnt else 0.0
            if (refE < 1e-10) return 0.0
            val refDb = 10.0 * log10(refE + 1e-18)

            val nyq = fs * 0.5
            val maxScan = min(18000.0, nyq - 1000.0)
            if (maxScan <= 11500.0) return 0.0

            val bandFreqs = ArrayList<Double>()
            run {
                var i = 0
                while (true) {
                    val f = 10000.0 + 500.0 * i
                    if (f >= maxScan + 1.0) break
                    bandFreqs.add(f); i++
                }
            }
            val bandDbs = DoubleArray(bandFreqs.size) { idx ->
                val f0 = bandFreqs[idx]
                var s = 0.0
                var cnt = 0
                for (k in 0 until half) {
                    val f = k * binHz
                    if (f >= f0 && f < f0 + 500.0) { s += psd[k]; cnt++ }
                }
                val e = if (cnt > 0) s / cnt else 1e-18
                10.0 * log10(e + 1e-18)
            }

            // 从低往高扫描：某频点以上平均能量比参考带低 ≥34dB，且紧邻下方比上方高 ≥18dB → 截断
            for (i in 1 until bandFreqs.size - 2) {
                var below = 0.0
                val bLo = max(0, i - 2)
                for (j in bLo until i) below += bandDbs[j]
                below /= (i - bLo)
                var above = 0.0
                for (j in i + 1 until bandFreqs.size) above += bandDbs[j]
                above /= (bandFreqs.size - i - 1)
                if ((refDb - above) >= 34.0 && (below - above) >= 18.0) return bandFreqs[i]
            }
            return 0.0
        }
    }
}
