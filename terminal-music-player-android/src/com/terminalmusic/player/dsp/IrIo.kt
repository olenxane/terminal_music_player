package com.terminalmusic.player.dsp

import java.nio.ByteBuffer
import java.nio.ByteOrder

/** 解码后的脉冲响应：交错布局 [f0c0, f0c1, …]，范围 [-1, 1]（与 python _read_wav_float64 同口径） */
class IrData(val sampleRate: Int, val channels: Int, val interleaved: DoubleArray) {
    val frames: Int get() = if (channels > 0) interleaved.size / channels else 0
}

/** IR 提供者：按配置里的路径字符串返回解码后的 IR；失败返回 null（卷积器保持旁路） */
fun interface IrSource {
    fun load(path: String): IrData?
}

/**
 * 最小 RIFF/WAVE 解析：PCM 8/16/24/32 位 + IEEE float32/64，含 WAVE_FORMAT_EXTENSIBLE。
 * 数值口径对照 python _read_wav_float64（scipy wavfile）：
 *   8-bit 无符号 (v−128)/128；16-bit /32768；24/32-bit 整型 /2^31 等价（24-bit 按有符号 /2^23）；
 *   浮点原值。
 */
object WavReader {

    fun parse(bytes: ByteArray): IrData? {
        if (bytes.size < 44) return null
        val bb = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        if (tag(bytes, 0) != "RIFF" || tag(bytes, 8) != "WAVE") return null

        var fmtTag = 0
        var channels = 0
        var sampleRate = 0
        var bits = 0
        var dataOff = -1
        var dataLen = 0
        var pos = 12
        while (pos + 8 <= bytes.size) {
            val id = tag(bytes, pos)
            val size = bb.getInt(pos + 4)
            val body = pos + 8
            if (size < 0) break
            when (id) {
                "fmt " -> {
                    if (body + 16 > bytes.size) return null
                    fmtTag = bb.getShort(body).toInt() and 0xFFFF
                    channels = bb.getShort(body + 2).toInt() and 0xFFFF
                    sampleRate = bb.getInt(body + 4)
                    bits = bb.getShort(body + 14).toInt() and 0xFFFF
                    if (fmtTag == 0xFFFE && size >= 26 && body + 26 <= bytes.size) {
                        fmtTag = bb.getShort(body + 24).toInt() and 0xFFFF // SubFormat 首 2 字节
                    }
                }
                "data" -> {
                    dataOff = body
                    dataLen = minOf(size, bytes.size - body)
                }
            }
            if (dataOff >= 0 && channels > 0) break
            pos = body + size + (size and 1) // 块按偶数字节对齐
        }
        if (dataOff < 0 || channels <= 0 || sampleRate <= 0) return null

        val bytesPer = bits / 8
        if (bytesPer <= 0) return null
        val frames = dataLen / (bytesPer * channels)
        val n = frames * channels
        val out = DoubleArray(n)
        for (i in 0 until n) {
            val o = dataOff + i * bytesPer
            out[i] = when {
                fmtTag == 3 && bits == 32 -> bb.getFloat(o).toDouble()
                fmtTag == 3 && bits == 64 -> bb.getDouble(o)
                fmtTag == 1 && bits == 8 -> ((bytes[o].toInt() and 0xFF) - 128) / 128.0
                fmtTag == 1 && bits == 16 -> bb.getShort(o) / 32768.0
                fmtTag == 1 && bits == 24 -> {
                    var v = (bytes[o].toInt() and 0xFF) or
                        ((bytes[o + 1].toInt() and 0xFF) shl 8) or
                        (bytes[o + 2].toInt() shl 16)
                    v = v shl 8 shr 8
                    v / 8388608.0
                }
                fmtTag == 1 && bits == 32 -> bb.getInt(o) / 2147483648.0
                else -> return null
            }
        }
        return IrData(sampleRate, channels, out)
    }

    private fun tag(b: ByteArray, off: Int): String =
        String(b, off, 4, Charsets.ISO_8859_1)
}
