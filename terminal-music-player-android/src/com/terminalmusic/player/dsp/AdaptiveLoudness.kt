package com.terminalmusic.player.dsp

import kotlin.math.abs
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * ISO 226 等响度动态补偿（Adaptive Loudness Compensation）。
 * 对照 mp/adaptive_loudness.py 移植。
 */
class AdaptiveLoudness(
    val fs: Int,
    val channels: Int = 2,
    refVolume: Double = 0.85,
    maxBassDb: Double = 7.5,
    maxTrebleDb: Double = 3.0,
    val bassHz: Double = 90.0,
    val trebleHz: Double = 9000.0
) {
    var enabled = true
    private val refVol = refVolume.coerceIn(0.2, 1.0)
    private val maxBass = maxBassDb.coerceIn(0.0, 12.0)
    private val maxTreble = maxTrebleDb.coerceIn(0.0, 6.0)

    private var curBassDb = 0.0
    private var curTrebleDb = 0.0
    private var curFilters: Array<List<Biquad>>? = null
    private var prevFilters: Array<List<Biquad>>? = null
    private val xfadeTotal = max(1, (fs * 0.020).roundToInt())
    private var xfadePos = 0

    fun setVolume(volume: Double) {
        val v = max(volume, 1e-4)
        val targetBass: Double
        val targetTreble: Double
        if (v >= refVol) {
            targetBass = 0.0
            targetTreble = 0.0
        } else {
            val attenDb = min(30.0, 20.0 * log10(refVol / v))
            val ratio = attenDb / 30.0
            targetBass = maxBass * ratio
            targetTreble = maxTreble * ratio
        }
        if (abs(targetBass - curBassDb) < 0.15 && abs(targetTreble - curTrebleDb) < 0.15) return
        curBassDb = targetBass
        curTrebleDb = targetTreble
        rebuild()
    }

    private fun rebuild() {
        val nyq = fs / 2.0
        val proto = ArrayList<Biquad>(2)
        if (curBassDb >= 0.1 && bassHz < nyq) {
            proto.add(Biquad.lowShelf(bassHz, curBassDb, 0.707, fs.toDouble()))
        }
        if (curTrebleDb >= 0.1 && trebleHz < nyq) {
            proto.add(Biquad.highShelf(trebleHz, curTrebleDb, 0.707, fs.toDouble()))
        }
        prevFilters = curFilters
        xfadePos = 0
        curFilters = if (proto.isEmpty()) null else Array(channels) {
            proto.map { Biquad(it.b0, it.b1, it.b2, it.a1, it.a2) }
        }
    }

    fun reset() {
        curFilters?.forEach { ch -> ch.forEach { it.reset() } }
        prevFilters = null
        xfadePos = 0
    }

    fun processInPlace(buf: FloatArray, frames: Int) {
        if (!enabled || frames <= 0) return
        val cur = curFilters
        val old = prevFilters
        if (cur == null && old == null) return

        for (f in 0 until frames) {
            val base = f * channels
            val doFade = old != null && xfadePos < xfadeTotal
            val t = if (doFade) (xfadePos + 1).toDouble() / xfadeTotal.toDouble() else 1.0
            val invT = 1.0 - t
            for (ch in 0 until channels) {
                val idx = base + ch
                val x = buf[idx].toDouble()
                var yNew = x
                if (cur != null) {
                    for (s in cur[ch]) yNew = s.process(yNew)
                }
                if (doFade && old != null) {
                    var yOld = x
                    for (s in old[ch]) yOld = s.process(yOld)
                    buf[idx] = (yOld * invT + yNew * t).toFloat()
                } else {
                    buf[idx] = yNew.toFloat()
                }
            }
            if (doFade) {
                xfadePos++
                if (xfadePos >= xfadeTotal) {
                    prevFilters = null
                    xfadePos = 0
                }
            }
        }
    }
}
