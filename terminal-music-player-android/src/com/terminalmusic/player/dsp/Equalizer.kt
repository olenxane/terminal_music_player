package com.terminalmusic.player.dsp

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.pow
import kotlin.math.roundToInt

/**
 * 多段级联 EQ —— 对照 mp/equalizer.py 移植。
 *
 * 支持：
 * - Matched Biquad Peaking + Shelf Q 值 + notch / bandpass / allpass；
 * - 声道作用域（lr / left / right / mid / side）；
 * - 双缓冲 Crossfade 无爆音热切换（默认 20ms）；
 * - 内部全程 double 运算。
 */
class Equalizer(
    val fs: Int,
    bandsDb: List<Float>? = null,
    qValues: List<Float>? = null,
    val channels: Int = 2,
    centerHz: List<Double>? = null,
    bandTypes: List<String>? = null,
    preampDb: Double = 0.0,
    bandScopes: List<String>? = null,
    crossfadeMs: Double = 20.0
) {
    var enabled = true

    var bandsDb: MutableList<Double> =
        (bandsDb?.map { it.toDouble() } ?: List(10) { 0.0 }).toMutableList()
        private set
    var qValues: MutableList<Double> =
        (qValues?.map { it.toDouble() } ?: List(this.bandsDb.size) { 1.0 }).toMutableList()
        private set
    var centerHz: MutableList<Double>
    var bandTypes: MutableList<String>
    var bandScopes: MutableList<String>
    var preampDb: Double = preampDb.coerceIn(-24.0, 24.0)
        set(value) {
            field = value.coerceIn(-24.0, 24.0)
            preampLinear = 10.0.pow(field / 20.0)
            bank.preampLinear = preampLinear
        }
    private var preampLinear = 10.0.pow(this.preampDb / 20.0)

    private val xfadeTotal = max(0, (fs * crossfadeMs / 1000.0).roundToInt())
    private var xfadePos = 0
    private var prevBank: EqBank? = null
    private var bank: EqBank = EqBank(channels, preampLinear)

    private class EqBank(
        val channels: Int,
        var preampLinear: Double,
        val secLr: Array<List<Biquad>> = Array(channels) { emptyList() },
        val secLeft: List<Biquad> = emptyList(),
        val secRight: List<Biquad> = emptyList(),
        val secMid: List<Biquad> = emptyList(),
        val secSide: List<Biquad> = emptyList()
    ) {
        fun reset() {
            for (ch in secLr) for (s in ch) s.reset()
            for (s in secLeft) s.reset()
            for (s in secRight) s.reset()
            for (s in secMid) s.reset()
            for (s in secSide) s.reset()
        }

        fun processFrame(frame: DoubleArray) {
            val nCh = frame.size
            if (preampLinear != 1.0) {
                for (ch in 0 until nCh) frame[ch] *= preampLinear
            }
            for (ch in 0 until minOf(nCh, channels)) {
                var v = frame[ch]
                for (s in secLr[ch]) v = s.process(v)
                frame[ch] = v
            }
            if (nCh >= 2) {
                if (secLeft.isNotEmpty()) {
                    var v = frame[0]
                    for (s in secLeft) v = s.process(v)
                    frame[0] = v
                }
                if (secRight.isNotEmpty()) {
                    var v = frame[1]
                    for (s in secRight) v = s.process(v)
                    frame[1] = v
                }
                if (secMid.isNotEmpty() || secSide.isNotEmpty()) {
                    var mid = (frame[0] + frame[1]) * 0.5
                    var side = (frame[0] - frame[1]) * 0.5
                    for (s in secMid) mid = s.process(mid)
                    for (s in secSide) side = s.process(side)
                    frame[0] = mid + side
                    frame[1] = mid - side
                }
            } else if (nCh == 1) {
                if (secLeft.isNotEmpty()) {
                    var v = frame[0]
                    for (s in secLeft) v = s.process(v)
                    frame[0] = v
                }
                if (secMid.isNotEmpty()) {
                    var v = frame[0]
                    for (s in secMid) v = s.process(v)
                    frame[0] = v
                }
            }
        }
    }

    init {
        val n = this.bandsDb.size
        this.centerHz = when {
            centerHz != null -> centerHz.toMutableList()
            n == BAND_CENTER_HZ_30.size -> BAND_CENTER_HZ_30.toMutableList()
            else -> BAND_CENTER_HZ.toMutableList()
        }
        this.bandTypes = (bandTypes?.map { if (it in SUPPORTED_BAND_TYPES) it else "peaking" }
            ?: List(this.centerHz.size) { "peaking" }).toMutableList()
        this.bandScopes = (bandScopes?.map { if (it in SUPPORTED_SCOPES) it else "lr" }
            ?: List(this.centerHz.size) { "lr" }).toMutableList()
        this.centerHz = (this.centerHz + List(n) { 1000.0 }).take(n).toMutableList()
        this.bandTypes = (this.bandTypes + List(n) { "peaking" }).take(n).toMutableList()
        this.bandScopes = (this.bandScopes + List(n) { "lr" }).take(n).toMutableList()
        if (this.qValues.size < n) {
            this.qValues = (this.qValues + List(n - this.qValues.size) { 1.0 }).toMutableList()
        }
        rebuild(crossfade = false)
    }

    private fun buildBiquad(type: String, freq: Double, gain: Double, q: Double): Biquad =
        when (type) {
            "lowshelf" -> Biquad.lowShelf(freq, gain, q, fs.toDouble())
            "highshelf" -> Biquad.highShelf(freq, gain, q, fs.toDouble())
            "highpass" -> Biquad.highpass(freq, q, fs.toDouble())
            "lowpass" -> Biquad.lowpass(freq, q, fs.toDouble())
            "notch" -> Biquad.notch(freq, q, fs.toDouble())
            "bandpass" -> Biquad.bandpass(freq, q, fs.toDouble())
            "allpass" -> Biquad.allpass(freq, q, fs.toDouble())
            else -> Biquad.peaking(freq, gain, q, fs.toDouble())
        }

    private fun rebuild(crossfade: Boolean = true) {
        val nyq = fs / 2.0
        val lrRows = ArrayList<Biquad>()
        val lRows = ArrayList<Biquad>()
        val rRows = ArrayList<Biquad>()
        val mRows = ArrayList<Biquad>()
        val sRows = ArrayList<Biquad>()

        for (i in bandsDb.indices) {
            val freq = centerHz[i]
            val gain = bandsDb[i]
            val q = qValues[i]
            val type = bandTypes[i]
            val scope = if (i < bandScopes.size) bandScopes[i] else "lr"
            if (freq <= 0.0 || freq >= nyq) continue
            if (type in GAIN_BAND_TYPES && abs(gain) < 1e-9) continue
            val bq = buildBiquad(type, freq, gain, q)
            when (scope) {
                "left" -> lRows.add(bq)
                "right" -> rRows.add(bq)
                "mid" -> mRows.add(bq)
                "side" -> sRows.add(bq)
                else -> lrRows.add(bq)
            }
        }

        val newBank = EqBank(
            channels = channels,
            preampLinear = preampLinear,
            secLr = Array(channels) { lrRows.map { Biquad(it.b0, it.b1, it.b2, it.a1, it.a2) } },
            secLeft = lRows,
            secRight = rRows,
            secMid = mRows,
            secSide = sRows
        )
        if (crossfade && xfadeTotal > 0) {
            prevBank = bank
            xfadePos = 0
        } else {
            prevBank = null
            xfadePos = 0
        }
        bank = newBank
    }

    fun reset() {
        bank.reset()
        prevBank = null
        xfadePos = 0
    }

    fun setSpec(
        centerHz: List<Double>, bandTypes: List<String>,
        bandsDb: List<Double>, qValues: List<Double>? = null,
        preampDb: Double? = null, bandScopes: List<String>? = null
    ) {
        this.centerHz = centerHz.toMutableList()
        this.bandTypes = bandTypes.map { if (it in SUPPORTED_BAND_TYPES) it else "peaking" }.toMutableList()
        this.bandsDb = bandsDb.toMutableList()
        if (qValues != null) this.qValues = qValues.toMutableList()
        this.bandScopes = (bandScopes?.map { if (it in SUPPORTED_SCOPES) it else "lr" }
            ?: List(this.bandsDb.size) { "lr" }).toMutableList()
        if (preampDb != null) this.preampDb = preampDb
        val n = this.bandsDb.size
        this.centerHz = (this.centerHz + List(n) { 1000.0 }).take(n).toMutableList()
        this.bandTypes = (this.bandTypes + List(n) { "peaking" }).take(n).toMutableList()
        this.bandScopes = (this.bandScopes + List(n) { "lr" }).take(n).toMutableList()
        if (this.qValues.size < n) {
            this.qValues = (this.qValues + List(n - this.qValues.size) { 1.0 }).toMutableList()
        }
        rebuild(crossfade = true)
    }

    fun setBands(bandsDb: List<Double>, qValues: List<Double>? = null) {
        this.bandsDb = bandsDb.toMutableList()
        if (qValues != null) this.qValues = qValues.toMutableList()
        if (this.bandsDb.size != centerHz.size || this.bandsDb.size != bandTypes.size) {
            centerHz = (if (this.bandsDb.size == BAND_CENTER_HZ_30.size) BAND_CENTER_HZ_30
            else BAND_CENTER_HZ).toMutableList()
            bandTypes = List(this.bandsDb.size) { "peaking" }.toMutableList()
            bandScopes = List(this.bandsDb.size) { "lr" }.toMutableList()
        }
        if (this.qValues.size < this.bandsDb.size) {
            this.qValues = (this.qValues + List(this.bandsDb.size - this.qValues.size) { 1.0 }).toMutableList()
        }
        rebuild(crossfade = true)
    }

    fun setBand(index: Int, gainDb: Double, q: Double? = null) {
        if (index !in bandsDb.indices) return
        bandsDb[index] = gainDb
        if (q != null && index in this.qValues.indices) this.qValues[index] = q
        rebuild(crossfade = true)
    }

    fun process(input: FloatArray, output: FloatArray, frames: Int) {
        if (input === output) {
            processInPlace(input, frames)
            return
        }
        System.arraycopy(input, 0, output, 0, frames * channels)
        processInPlace(output, frames)
    }

    fun processInPlace(buf: FloatArray, frames: Int) {
        if (!enabled || frames <= 0) return
        val cur = bank
        val old = prevBank
        val frameNew = DoubleArray(channels)
        val frameOld = if (old != null) DoubleArray(channels) else null

        for (f in 0 until frames) {
            val base = f * channels
            for (ch in 0 until channels) {
                val v = buf[base + ch].toDouble()
                frameNew[ch] = v
                if (frameOld != null) frameOld[ch] = v
            }
            cur.processFrame(frameNew)
            if (old != null && frameOld != null && xfadeTotal > 0 && xfadePos < xfadeTotal) {
                old.processFrame(frameOld)
                val t = (xfadePos + 1).toDouble() / xfadeTotal.toDouble()
                val invT = 1.0 - t
                for (ch in 0 until channels) {
                    buf[base + ch] = (frameOld[ch] * invT + frameNew[ch] * t).toFloat()
                }
                xfadePos++
                if (xfadePos >= xfadeTotal) {
                    prevBank = null
                    xfadePos = 0
                }
            } else {
                for (ch in 0 until channels) {
                    buf[base + ch] = frameNew[ch].toFloat()
                }
            }
        }
    }

    fun processMonoDouble(x: DoubleArray, channel: Int = 0): DoubleArray {
        val out = DoubleArray(x.size)
        val secs = bank.secLr[channel.coerceIn(0, channels - 1)]
        for (i in x.indices) {
            var v = x[i]
            if (preampLinear != 1.0) v *= preampLinear
            for (s in secs) v = s.process(v)
            out[i] = v
        }
        return out
    }

    companion object {
        val SUPPORTED_BAND_TYPES = setOf(
            "peaking", "lowshelf", "highshelf", "highpass", "lowpass",
            "notch", "bandpass", "allpass"
        )
        val SUPPORTED_SCOPES = setOf("lr", "left", "right", "mid", "side")
        private val GAIN_BAND_TYPES = setOf("peaking", "lowshelf", "highshelf")

        val BAND_CENTER_HZ = listOf(
            31.0, 62.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0
        )

        val BAND_CENTER_HZ_30 = listOf(
            20.0, 25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0,
            200.0, 250.0, 315.0, 400.0, 500.0, 630.0, 800.0, 1000.0, 1250.0, 1600.0,
            2000.0, 2500.0, 3150.0, 4000.0, 5000.0, 6300.0, 8000.0, 10000.0, 12500.0, 16000.0
        )
    }
}
