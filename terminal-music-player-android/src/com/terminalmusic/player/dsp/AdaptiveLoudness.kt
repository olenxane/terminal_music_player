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
    private var fadePending = false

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
        // 对照 python _rebuild_filters：无论旧滤波器是否存在，重建后都从旧输出
        // （旧为空即直通）20ms 淡入到新输出。旧实现用 old != null 判定淡入，
        // 首次降低音量（旧为空）时跳过淡入，会在新滤波器启用瞬间产生阶跃。
        fadePending = true
        xfadePos = 0
        curFilters = if (proto.isEmpty()) null else Array(channels) {
            proto.map { Biquad(it.b0, it.b1, it.b2, it.a1, it.a2) }
        }
    }

    fun reset() {
        curFilters?.forEach { ch -> ch.forEach { it.reset() } }
        prevFilters = null
        fadePending = false
        xfadePos = 0
    }

    fun processInPlace(buf: FloatArray, frames: Int) {
        if (!enabled || frames <= 0) return
        val cur = curFilters
        val old = prevFilters
        // 对照 python：新旧滤波器都为空才直通（fadePending 单独存在时旧=新=空，同样直通）
        if (cur == null && old == null) return

        for (f in 0 until frames) {
            val base = f * channels
            val doFade = fadePending && xfadePos < xfadeTotal
            val t = if (doFade) (xfadePos + 1).toDouble() / xfadeTotal.toDouble() else 1.0
            val invT = 1.0 - t
            for (ch in 0 until channels) {
                val idx = base + ch
                val x = buf[idx].toDouble()
                var yNew = x
                if (cur != null) {
                    for (s in cur[ch]) yNew = s.process(yNew)
                }
                if (doFade) {
                    var yOld = x
                    if (old != null) for (s in old[ch]) yOld = s.process(yOld)
                    buf[idx] = (yOld * invT + yNew * t).toFloat()
                } else {
                    buf[idx] = yNew.toFloat()
                }
            }
            if (doFade) {
                xfadePos++
                if (xfadePos >= xfadeTotal) {
                    prevFilters = null
                    fadePending = false
                    xfadePos = 0
                }
            }
        }
    }
}
