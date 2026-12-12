package com.terminalmusic.player.core

import kotlin.math.cos
import kotlin.math.log10
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * 频谱分析：滚动缓冲 + Hann 窗 + 真实 FFT + 对数频段分箱 + 平滑
 * 移植自 mp/spectrum.py。输入为 Visualizer 的 8bit PCM 或 float 音频块。
 */
class SpectrumAnalyzer(
    var sampleRate: Int = 44100,
    var bars: Int = 36,
    fftSize: Int = 1024,
    var smoothing: Float = 0.65f,
    var minDb: Float = -60f,
    var maxDb: Float = 0f,
    minFreq: Float = 40f,
    maxFreq: Float = 16000f
) {
    var fftSize: Int = fftSize
        private set

    private var window = FloatArray(fftSize)
    private var levels = FloatArray(bars)
    private var buffer = FloatArray(fftSize)
    private var edges = FloatArray(bars + 1)
    private var binToBar: IntArray = IntArray(fftSize / 2 + 1)

    private val minFreqHz = minFreq
    private var maxFreqHz = maxFreq

    init {
        rebuild()
    }

    fun reconfigure(
        newBars: Int = bars,
        newFft: Int = fftSize,
        newSmoothing: Float = smoothing,
        newSampleRate: Int = sampleRate
    ) {
        bars = newBars.coerceIn(8, 64)
        // FFT 位反转要求 2 的幂
        fftSize = Integer.highestOneBit(newFft.coerceIn(256, 4096))
        smoothing = newSmoothing.coerceIn(0f, 0.95f)
        sampleRate = newSampleRate
        rebuild()
    }

    private fun rebuild() {
        window = FloatArray(fftSize) { i ->
            (0.5 * (1 - cos(2.0 * Math.PI * i / (fftSize - 1)))).toFloat()
        }
        levels = FloatArray(bars)
        buffer = FloatArray(fftSize)
        maxFreqHz = minOf(maxFreqHz, sampleRate / 2f - 50f)
        edges = makeLogBins(minFreqHz, maxFreqHz, bars + 1)
        binToBar = IntArray(fftSize / 2 + 1)
        for (k in binToBar.indices) {
            val freq = k * sampleRate.toFloat() / fftSize
            var bar = 0
            while (bar < bars && freq >= edges[bar + 1]) bar++
            if (bar >= bars) bar = bars - 1
            if (freq < edges[0]) bar = 0
            binToBar[k] = bar
        }
    }

    private fun makeLogBins(fmin: Float, fmax: Float, count: Int): FloatArray {
        val out = FloatArray(count)
        val l0 = log10(fmin.toDouble())
        val l1 = log10(maxOf(fmax, fmin + 1f).toDouble())
        for (i in 0 until count) {
            val t = i.toFloat() / (count - 1)
            out[i] = 10.0.pow(l0 + (l1 - l0) * t).toFloat()
        }
        return out
    }

    /** 喂入单声道 float PCM [-1,1] */
    fun feed(mono: FloatArray, length: Int = mono.size) {
        val n = minOf(length, mono.size)
        if (n <= 0) return
        if (n >= fftSize) {
            System.arraycopy(mono, n - fftSize, buffer, 0, fftSize)
        } else {
            System.arraycopy(buffer, n, buffer, 0, fftSize - n)
            System.arraycopy(mono, 0, buffer, fftSize - n, n)
        }
    }

    /** 从 Visualizer 8bit 波形喂入（-128..127） */
    fun feedWaveform8(wave: ByteArray) {
        val n = wave.size
        if (n == 0) return
        val mono = FloatArray(n)
        for (i in 0 until n) {
            mono[i] = wave[i] / 128f
        }
        feed(mono)
    }

    /** 返回长度为 bars 的 0~1 电平 */
    fun compute(): FloatArray {
        val n = fftSize
        val re = DoubleArray(n)
        val im = DoubleArray(n)
        for (i in 0 until n) {
            re[i] = buffer[i] * window[i].toDouble()
        }
        fft(re, im)

        val raw = FloatArray(bars)
        val maxBin = n / 2
        for (k in 1..maxBin) {
            val mag = sqrt(re[k] * re[k] + im[k] * im[k]) / n
            val bar = binToBar[k]
            if (mag > raw[bar]) raw[bar] = mag.toFloat()
        }

        // 空 bar 线性插值
        val filled = BooleanArray(bars) { raw[it] > 0f }
        if (filled.any { !it } && filled.any { it }) {
            for (i in 0 until bars) {
                if (!filled[i]) {
                    var left = i
                    var right = i
                    while (left >= 0 && !filled[left]) left--
                    while (right < bars && !filled[right]) right++
                    val lv = if (left >= 0) raw[left] else 0f
                    val rv = if (right < bars) raw[right] else 0f
                    raw[i] = if (left < 0) rv else if (right >= bars) lv else (lv + rv) / 2f
                }
            }
        }

        val span = (maxDb - minDb).coerceAtLeast(1f)
        for (i in 0 until bars) {
            val db = 20f * log10(maxOf(raw[i], 1e-9f).toDouble()).toFloat()
            val norm = ((db - minDb) / span).coerceIn(0f, 1f)
            levels[i] = smoothing * levels[i] + (1f - smoothing) * norm
        }
        return levels.copyOf()
    }

    fun silenceDecay(): FloatArray {
        for (i in levels.indices) levels[i] *= 0.85f
        return levels.copyOf()
    }

    fun currentLevels(): FloatArray = levels.copyOf()

    companion object {
        /** 原地 radix-2 FFT（长度需为 2 的幂） */
        fun fft(re: DoubleArray, im: DoubleArray) {
            val n = re.size
            if (n <= 1) return
            var j = 0
            for (i in 0 until n - 1) {
                if (i < j) {
                    var t = re[i]; re[i] = re[j]; re[j] = t
                    t = im[i]; im[i] = im[j]; im[j] = t
                }
                var m = n shr 1
                while (m in 1..j) {
                    j -= m
                    m = m shr 1
                }
                j += m
            }
            var len = 2
            while (len <= n) {
                val ang = -2.0 * Math.PI / len
                val wRe = cos(ang)
                val wIm = sin(ang)
                var i = 0
                while (i < n) {
                    var curRe = 1.0
                    var curIm = 0.0
                    for (k in 0 until len / 2) {
                        val uRe = re[i + k]
                        val uIm = im[i + k]
                        val vRe = re[i + k + len / 2] * curRe - im[i + k + len / 2] * curIm
                        val vIm = re[i + k + len / 2] * curIm + im[i + k + len / 2] * curRe
                        re[i + k] = uRe + vRe
                        im[i + k] = uIm + vIm
                        re[i + k + len / 2] = uRe - vRe
                        im[i + k + len / 2] = uIm - vIm
                        val nRe = curRe * wRe - curIm * wIm
                        curIm = curRe * wIm + curIm * wRe
                        curRe = nRe
                    }
                    i += len
                }
                len = len shl 1
            }
        }
    }
}
