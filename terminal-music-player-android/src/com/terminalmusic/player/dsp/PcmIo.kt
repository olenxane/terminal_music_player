package com.terminalmusic.player.dsp

import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.roundToInt

/**
 * PCM 转换高性能工具 —— 耗电优化 + TPDF 抖动与一阶噪声整形。
 *
 * 1. asShortBuffer().get(ShortArray) / put(ShortArray) 批量读写，减少 JNI 边界调用；
 * 2. float → PCM16 写入时应用 TPDF 三角抖动 + 一阶误差反馈噪声整形，消除弱信号量化谐波失真。
 */
object PcmIo {

    /** 批量读取 PCM16 → float 交错数组。 */
    fun readPcm16ToFloat(
        buf: ByteBuffer, out: FloatArray, frames: Int, channels: Int,
        shortScratch: ShortArray
    ) {
        val samples = frames * channels
        buf.order(ByteOrder.LITTLE_ENDIAN)
        val sv = buf.asShortBuffer()
        sv.get(shortScratch, 0, samples)
        buf.position(buf.position() + samples * 2)
        val inv = 1.0f / 32768f
        for (i in 0 until samples) {
            out[i] = shortScratch[i] * inv
        }
    }

    /** 批量读取 PCM_FLOAT → float 数组（直通拷贝） */
    fun readPcmFloat(
        buf: ByteBuffer, out: FloatArray, frames: Int, channels: Int
    ) {
        val samples = frames * channels
        buf.order(ByteOrder.LITTLE_ENDIAN)
        val fv = buf.asFloatBuffer()
        fv.get(out, 0, samples)
        buf.position(buf.position() + samples * 4)
    }

    /**
     * float → PCM16 批量写入（带 TPDF 抖动 + 一阶噪声整形）。
     * ditherState 可选：传入 PcmScratch 内的误差反馈状态以保持跨块连续；为 null 时仅本块内整形。
     */
    fun writeFloatToPcm16(
        out: ByteBuffer, data: FloatArray, frames: Int, channels: Int,
        shortScratch: ShortArray,
        ditherState: DitherState? = null
    ) {
        val samples = frames * channels
        val st = ditherState ?: DitherState(channels)
        st.ensureChannels(channels)
        val errArr = st.err
        var rng = st.rngState

        for (f in 0 until frames) {
            val base = f * channels
            for (ch in 0 until channels) {
                val idx = base + ch
                // 快速 xorshift32 生成两个独立均匀随机数，相减得 [-1, 1] TPDF 三角分布
                rng = rng xor (rng shl 13)
                rng = rng xor (rng ushr 17)
                rng = rng xor (rng shl 5)
                val r1 = (rng ushr 8) * (1.0f / 16777216.0f)
                rng = rng xor (rng shl 13)
                rng = rng xor (rng ushr 17)
                rng = rng xor (rng shl 5)
                val r2 = (rng ushr 8) * (1.0f / 16777216.0f)
                val tpdf = r1 - r2

                // 一阶误差反馈噪声整形（将量化噪声推向高频）
                val scaled = data[idx] * 32768.0f + 0.5f * errArr[ch]
                val q = (scaled + tpdf).roundToInt().coerceIn(-32768, 32767)
                errArr[ch] = scaled - q.toFloat()
                shortScratch[idx] = q.toShort()
            }
        }
        st.rngState = if (rng == 0) 0x9E3779B9.toInt() else rng

        out.order(ByteOrder.LITTLE_ENDIAN)
        out.asShortBuffer().put(shortScratch, 0, samples)
        out.position(out.position() + samples * 2)
    }

    /** float → PCM_FLOAT 批量写入 */
    fun writeFloatToPcmFloat(
        out: ByteBuffer, data: FloatArray, frames: Int, channels: Int
    ) {
        val samples = frames * channels
        out.order(ByteOrder.LITTLE_ENDIAN)
        out.asFloatBuffer().put(data, 0, samples)
        out.position(out.position() + samples * 4)
    }
}

/** TPDF 抖动与误差反馈状态（跨块连续） */
class DitherState(channels: Int = 2) {
    var err = FloatArray(channels.coerceAtLeast(1))
    var rngState: Int = 0x12345678

    fun ensureChannels(ch: Int) {
        if (err.size < ch) err = FloatArray(ch)
    }

    fun reset() {
        err.fill(0.0f)
    }
}

/** 复用的 short scratch 持有器——每个处理器实例一份，避免每块分配 */
class PcmScratch {
    var shorts = ShortArray(0)
    val dither = DitherState()
    fun ensure(samples: Int): ShortArray {
        if (shorts.size < samples) shorts = ShortArray(samples)
        return shorts
    }
}
