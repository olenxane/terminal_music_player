package com.terminalmusic.player.dsp

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * FFT 分段卷积引擎（Uniformly Partitioned Overlap-Save, UPOLS）—— 对照 mp/convolver.py 移植。
 *
 * 支持 1ch（Mono）、2ch（Stereo）、4ch（True Stereo: LL/LR/RL/RR）脉冲响应（IR），
 * 内置轻量原地 Radix-2 FFT，零外部依赖。
 */
class Convolver(
    val fs: Int,
    val channels: Int = 2,
    mix: Double = 1.0,
    gainDb: Double = 0.0,
    val autoNormalize: Boolean = true,
    blockSize: Int = 1024
) {
    var enabled = true
    var mix: Double = mix.coerceIn(0.0, 1.0)
    private var curMix: Double = this.mix
    val gainDb: Double = gainDb.coerceIn(-24.0, 24.0)
    val blockSize: Int = nextPow2(max(64, blockSize))

    var irChannels: Int = 0
        private set
    var irLength: Int = 0
        private set

    private var firLL: PartitionedFir? = null
    private var firLR: PartitionedFir? = null
    private var firRL: PartitionedFir? = null
    private var firRR: PartitionedFir? = null

    private var inBufL = DoubleArray(this.blockSize)
    private var inBufR = DoubleArray(this.blockSize)
    private var inCount = 0

    private var outQueueL = DoubleArray(0)
    private var outQueueR = DoubleArray(0)
    private var dryQueueL = DoubleArray(0)
    private var dryQueueR = DoubleArray(0)

    /** 加载已解码的 IR（WAV 解析产物）：先重采样到播放采样率，再归一化/分段 */
    fun loadIrData(d: IrData) = loadIr(d.interleaved, d.channels, d.sampleRate)

    /**
     * 加载脉冲响应：ir 为交错数组，irCh 为声道数（1 / 2 / 4；其它取前 2 路），
     * irFs 为 IR 自身采样率——与播放采样率不同时先 resample_poly（对照 python
     * load_ir_array：归一化与分段都在目标采样率上进行）。
     */
    fun loadIr(ir: DoubleArray, irCh: Int, irFs: Int = fs) {
        val srcFrames = if (irCh > 0) ir.size / irCh else 0
        if (srcFrames <= 0) {
            clearIr()
            return
        }
        val useCh = if (irCh in intArrayOf(1, 2, 4)) irCh else 2
        val rawCols = Array(useCh) { c -> DoubleArray(srcFrames) { f -> ir[f * irCh + c] } }
        val cols = if (irFs > 0 && irFs != fs) {
            Array(useCh) { c -> Resample.resamplePoly(rawCols[c], fs, irFs) }
        } else rawCols
        val frames = cols[0].size
        if (frames <= 0) {
            clearIr()
            return
        }

        if (autoNormalize) {
            // 能量与频域峰值联合归一化（对照 python：防长混响 IR 响度剧变、窄带共振峰过载）
            val nFft = 1 shl max(10, 32 - Integer.numberOfLeadingZeros(frames - 1))
            val norm = if (useCh == 4) {
                var eL = 0.0
                var eR = 0.0
                for (i in 0 until frames) {
                    eL += cols[0][i] * cols[0][i] + cols[2][i] * cols[2][i]
                    eR += cols[1][i] * cols[1][i] + cols[3][i] * cols[3][i]
                }
                val eNorm = sqrt(max(max(eL, eR), 1e-18))
                val hLL = spectrumMag(cols[0], nFft)
                val hLR = spectrumMag(cols[1], nFft)
                val hRL = spectrumMag(cols[2], nFft)
                val hRR = spectrumMag(cols[3], nFft)
                var peak = 1e-18
                for (k in hLL.indices) {
                    peak = max(peak, max(hLL[k] + hRL[k], hLR[k] + hRR[k]))
                }
                // 混响 IR 允许有限峰均比（+6 dB），超出部分压回
                max(eNorm, peak * 0.5)
            } else {
                var eMax = 0.0
                var peak = 1e-18
                for (c in 0 until useCh) {
                    var e = 0.0
                    for (i in 0 until frames) e += cols[c][i] * cols[c][i]
                    if (e > eMax) eMax = e
                    for (m in spectrumMag(cols[c], nFft)) if (m > peak) peak = m
                }
                max(sqrt(max(eMax, 1e-18)), peak * 0.5)
            }
            for (c in 0 until useCh) {
                for (i in 0 until frames) cols[c][i] /= norm
            }
        }

        val gainLin = 10.0.pow(gainDb / 20.0)
        if (gainLin != 1.0) {
            for (c in 0 until useCh) {
                for (i in 0 until frames) cols[c][i] *= gainLin
            }
        }

        irChannels = useCh
        irLength = frames
        when (useCh) {
            1 -> {
                firLL = PartitionedFir(cols[0], blockSize)
                firRR = PartitionedFir(cols[0], blockSize)
                firLR = null
                firRL = null
            }
            2 -> {
                firLL = PartitionedFir(cols[0], blockSize)
                firRR = PartitionedFir(cols[1], blockSize)
                firLR = null
                firRL = null
            }
            else -> {
                firLL = PartitionedFir(cols[0], blockSize)
                firLR = PartitionedFir(cols[1], blockSize)
                firRL = PartitionedFir(cols[2], blockSize)
                firRR = PartitionedFir(cols[3], blockSize)
            }
        }
        reset()
    }

    private fun clearIr() {
        firLL = null; firLR = null; firRL = null; firRR = null
        irChannels = 0
        irLength = 0
        reset()
    }

    fun reset() {
        firLL?.reset(); firLR?.reset(); firRL?.reset(); firRR?.reset()
        inCount = 0
        outQueueL = DoubleArray(blockSize)
        outQueueR = DoubleArray(blockSize)
        dryQueueL = DoubleArray(blockSize)
        dryQueueR = DoubleArray(blockSize)
        curMix = mix.coerceIn(0.0, 1.0)
    }

    fun processInPlace(buf: FloatArray, frames: Int) {
        if (!enabled || firLL == null || frames <= 0) return
        val targetMix = mix.coerceIn(0.0, 1.0)
        if (targetMix <= 0.0 && curMix <= 0.0) return

        val inL = DoubleArray(frames)
        val inR = DoubleArray(frames)
        if (channels >= 2) {
            for (f in 0 until frames) {
                inL[f] = buf[f * channels].toDouble()
                inR[f] = buf[f * channels + 1].toDouble()
            }
        } else {
            for (f in 0 until frames) {
                val v = buf[f].toDouble()
                inL[f] = v
                inR[f] = v
            }
        }

        dryQueueL = concat(dryQueueL, inL)
        dryQueueR = concat(dryQueueR, inR)

        var pos = 0
        while (pos < frames) {
            val take = minOf(blockSize - inCount, frames - pos)
            System.arraycopy(inL, pos, inBufL, inCount, take)
            System.arraycopy(inR, pos, inBufR, inCount, take)
            inCount += take
            pos += take
            if (inCount == blockSize) {
                val wetL: DoubleArray
                val wetR: DoubleArray
                if (irChannels == 4) {
                    val ll = firLL!!.processBlock(inBufL)
                    val rl = firRL!!.processBlock(inBufR)
                    val lr = firLR!!.processBlock(inBufL)
                    val rr = firRR!!.processBlock(inBufR)
                    wetL = DoubleArray(blockSize) { ll[it] + rl[it] }
                    wetR = DoubleArray(blockSize) { lr[it] + rr[it] }
                } else {
                    wetL = firLL!!.processBlock(inBufL)
                    wetR = firRR!!.processBlock(inBufR)
                }
                outQueueL = concat(outQueueL, wetL)
                outQueueR = concat(outQueueR, wetR)
                inCount = 0
            }
        }

        if (outQueueL.size < frames) {
            val pad = frames - outQueueL.size
            outQueueL = concat(DoubleArray(pad), outQueueL)
            outQueueR = concat(DoubleArray(pad), outQueueR)
            dryQueueL = concat(DoubleArray(pad), dryQueueL)
            dryQueueR = concat(DoubleArray(pad), dryQueueR)
        }

        val ramp = abs(targetMix - curMix) > 1e-6
        val mStart = curMix
        val mStep = if (ramp && frames > 1) (targetMix - mStart) / (frames - 1) else 0.0
        curMix = targetMix

        for (f in 0 until frames) {
            val m = if (ramp) mStart + mStep * f else targetMix
            val invM = 1.0 - m
            val yL = dryQueueL[f] * invM + outQueueL[f] * m
            val yR = dryQueueR[f] * invM + outQueueR[f] * m
            if (channels >= 2) {
                buf[f * channels] = yL.toFloat()
                buf[f * channels + 1] = yR.toFloat()
            } else {
                buf[f] = yL.toFloat()
            }
        }

        outQueueL = outQueueL.copyOfRange(frames, outQueueL.size)
        outQueueR = outQueueR.copyOfRange(frames, outQueueR.size)
        dryQueueL = dryQueueL.copyOfRange(frames, dryQueueL.size)
        dryQueueR = dryQueueR.copyOfRange(frames, dryQueueR.size)
    }

    private class PartitionedFir(ir: DoubleArray, val blockSize: Int) {
        val fftSize = blockSize * 2
        val nParts = max(1, ceil(ir.size.toDouble() / blockSize).toInt())
        private val hRe = Array(nParts) { DoubleArray(fftSize) }
        private val hIm = Array(nParts) { DoubleArray(fftSize) }
        private val fdlRe = Array(nParts) { DoubleArray(fftSize) }
        private val fdlIm = Array(nParts) { DoubleArray(fftSize) }
        private var fdlPos = 0
        private val prevIn = DoubleArray(blockSize)

        init {
            for (p in 0 until nParts) {
                val re = hRe[p]
                val im = hIm[p]
                val start = p * blockSize
                val end = minOf(start + blockSize, ir.size)
                for (i in start until end) re[i - start] = ir[i]
                fftInPlace(re, im, inverse = false)
            }
        }

        fun reset() {
            for (p in 0 until nParts) {
                fdlRe[p].fill(0.0)
                fdlIm[p].fill(0.0)
            }
            fdlPos = 0
            prevIn.fill(0.0)
        }

        fun processBlock(x: DoubleArray): DoubleArray {
            val re = fdlRe[fdlPos]
            val im = fdlIm[fdlPos]
            System.arraycopy(prevIn, 0, re, 0, blockSize)
            System.arraycopy(x, 0, re, blockSize, blockSize)
            System.arraycopy(x, 0, prevIn, 0, blockSize)
            im.fill(0.0)
            fftInPlace(re, im, inverse = false)

            val yRe = DoubleArray(fftSize)
            val yIm = DoubleArray(fftSize)
            var idx = fdlPos
            for (p in 0 until nParts) {
                val xR = fdlRe[idx]
                val xI = fdlIm[idx]
                val hr = hRe[p]
                val hi = hIm[p]
                for (k in 0 until fftSize) {
                    yRe[k] += xR[k] * hr[k] - xI[k] * hi[k]
                    yIm[k] += xR[k] * hi[k] + xI[k] * hr[k]
                }
                idx--
                if (idx < 0) idx = nParts - 1
            }

            fdlPos = (fdlPos + 1) % nParts
            fftInPlace(yRe, yIm, inverse = true)
            return yRe.copyOfRange(blockSize, fftSize)
        }
    }

    companion object {
        /** rfft 幅度谱（等价 np.abs(np.fft.rfft(col, n=nFft))，nFft 为 2 的幂且 ≥ col.size） */
        private fun spectrumMag(col: DoubleArray, nFft: Int): DoubleArray {
            val re = DoubleArray(nFft)
            val im = DoubleArray(nFft)
            System.arraycopy(col, 0, re, 0, minOf(col.size, nFft))
            fftInPlace(re, im, inverse = false)
            return DoubleArray(nFft / 2 + 1) { sqrt(re[it] * re[it] + im[it] * im[it]) }
        }

        private fun nextPow2(v: Int): Int {
            var p = 1
            while (p < v) p = p shl 1
            return p
        }

        private fun concat(a: DoubleArray, b: DoubleArray): DoubleArray {
            val out = DoubleArray(a.size + b.size)
            System.arraycopy(a, 0, out, 0, a.size)
            System.arraycopy(b, 0, out, a.size, b.size)
            return out
        }

        /** 原地 Radix-2 Cooley-Tukey FFT（inverse=true 时自动除以 N）。 */
        fun fftInPlace(re: DoubleArray, im: DoubleArray, inverse: Boolean) {
            val n = re.size
            var j = 0
            for (i in 1 until n) {
                var bit = n shr 1
                while (j and bit != 0) {
                    j = j xor bit
                    bit = bit shr 1
                }
                j = j xor bit
                if (i < j) {
                    val tr = re[i]; re[i] = re[j]; re[j] = tr
                    val ti = im[i]; im[i] = im[j]; im[j] = ti
                }
            }
            val sign = if (inverse) 1.0 else -1.0
            var len = 2
            while (len <= n) {
                val ang = sign * 2.0 * PI / len
                val wLenR = cos(ang)
                val wLenI = sin(ang)
                val half = len shr 1
                var i = 0
                while (i < n) {
                    var wR = 1.0
                    var wI = 0.0
                    for (k in 0 until half) {
                        val uR = re[i + k]
                        val uI = im[i + k]
                        val vR = re[i + k + half] * wR - im[i + k + half] * wI
                        val vI = re[i + k + half] * wI + im[i + k + half] * wR
                        re[i + k] = uR + vR
                        im[i + k] = uI + vI
                        re[i + k + half] = uR - vR
                        im[i + k + half] = uI - vI
                        val nextR = wR * wLenR - wI * wLenI
                        wI = wR * wLenI + wI * wLenR
                        wR = nextR
                    }
                    i += len
                }
                len = len shl 1
            }
            if (inverse) {
                val invN = 1.0 / n
                for (i in 0 until n) {
                    re[i] *= invN
                    im[i] *= invN
                }
            }
        }
    }
}
