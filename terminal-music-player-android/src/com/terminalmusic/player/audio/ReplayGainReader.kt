package com.terminalmusic.player.audio

import android.content.Context
import android.net.Uri
import java.io.File
import java.io.RandomAccessFile

/**
 * ReplayGain 标签读取 —— 对照 mp/ffmpeg_decoder.py 的 replaygain_track_db 提取语义。
 *
 * Python 端由 ffprobe 统一提取（全容器）；Android 无 ffprobe，media3 1.11.1
 * 又无公开的 MetadataRetriever，故手动解析两种主流载体：
 *   - MP3/AAC 等：ID3v2.3/2.4 的 TXXX 帧（description=replaygain_track_gain）
 *   - FLAC：METADATA_BLOCK_VORBIS_COMMENT 中的 REPLAYGAIN_TRACK_GAIN= 条目
 *
 * 两者都只需读取文件头部几十 KB（ID3 在文件头、vorbis comment 在 FLAC 的
 * 前几个 metadata block），成本远低于 MediaCodec 整曲测量。其他容器
 * （ogg/mp4/apev2）未覆盖——缺失返回 null，由调用方回退整曲测量路径，
 * 语义与 python "tag 缺失回退分析"一致。
 *
 * 数值解析对照 python _parse_rg_gain：正则取首个浮点数（容忍 '-7.20 dB' 后缀）。
 */
object ReplayGainReader {

    /** 读取文件的 ReplayGain track gain（dB），缺失/解析失败返回 null */
    fun readTrackGain(context: Context, path: String): Double? {
        return try {
            val head = readHead(context, path, 256 * 1024) ?: return null
            parseHead(head)
        } catch (_: Exception) {
            null
        }
    }

    /** 解析文件头部字节（IO 与解析分离，便于脱离 Android 环境单测）。
     * 公开但仅供测试/内部使用——internal 会因模块名后缀导致 JVM 测试反射不到 */
    fun parseHead(head: ByteArray): Double? {
        return when {
            head.size >= 4 && head[0] == 'f'.code.toByte() && head[1] == 'L'.code.toByte() &&
                head[2] == 'a'.code.toByte() && head[3] == 'C'.code.toByte() ->
                parseFlacVorbisComment(head)
            head.size >= 3 && head[0] == 'I'.code.toByte() && head[1] == 'D'.code.toByte() &&
                head[2] == '3'.code.toByte() ->
                parseId3v2(head)
            else -> null
        }
    }

    /** 读取文件头部最多 maxBytes 字节（file:// 与 content:// 双通道） */
    private fun readHead(context: Context, path: String, maxBytes: Int): ByteArray? {
        return if (path.startsWith("content://")) {
            context.contentResolver.openInputStream(Uri.parse(path))?.use { ins ->
                val buf = ByteArray(maxBytes)
                var total = 0
                while (total < maxBytes) {
                    val n = ins.read(buf, total, maxBytes - total)
                    if (n <= 0) break
                    total += n
                }
                if (total > 0) buf.copyOf(total) else null
            }
        } else {
            val f = File(path)
            if (!f.exists()) return null
            RandomAccessFile(f, "r").use { raf ->
                val len = minOf(raf.length(), maxBytes.toLong()).toInt()
                val buf = ByteArray(len)
                raf.readFully(buf)
                buf
            }
        }
    }

    // ---------- FLAC: Vorbis Comment ----------

    private fun parseFlacVorbisComment(head: ByteArray): Double? {
        // 跳过 'fLaC'，遍历 metadata block：header = 1字节类型(+last标志) + 3字节长度
        var pos = 4
        while (pos + 4 <= head.size) {
            val type = head[pos].toInt() and 0x7F
            val len = (head[pos + 1].toInt() and 0xFF shl 16) or
                (head[pos + 2].toInt() and 0xFF shl 8) or
                (head[pos + 3].toInt() and 0xFF)
            val bodyStart = pos + 4
            if (bodyStart + len > head.size) return null // comment 体超出已读头部
            if (type == 4) { // VORBIS_COMMENT
                return parseVorbisCommentBody(head, bodyStart, len)
            }
            pos = bodyStart + len
        }
        return null
    }

    private fun parseVorbisCommentBody(buf: ByteArray, start: Int, len: Int): Double? {
        var pos = start
        val end = start + len
        fun u32(): Int {
            if (pos + 4 > end) return -1
            val v = (buf[pos].toInt() and 0xFF) or
                (buf[pos + 1].toInt() and 0xFF shl 8) or
                (buf[pos + 2].toInt() and 0xFF shl 16) or
                (buf[pos + 3].toInt() and 0xFF shl 24)
            pos += 4
            return v
        }
        val vendorLen = u32()
        if (vendorLen < 0) return null
        pos += vendorLen
        val count = u32()
        if (count < 0) return null
        for (i in 0 until count) {
            val clen = u32()
            if (clen < 0 || pos + clen > end) return null
            val entry = String(buf, pos, clen, Charsets.UTF_8)
            pos += clen
            val eq = entry.indexOf('=')
            if (eq <= 0) continue
            if (entry.substring(0, eq).equals("REPLAYGAIN_TRACK_GAIN", ignoreCase = true)) {
                return parseGainValue(entry.substring(eq + 1))
            }
        }
        return null
    }

    // ---------- MP3: ID3v2 TXXX ----------

    private fun parseId3v2(head: ByteArray): Double? {
        if (head.size < 10) return null
        val major = head[3].toInt() and 0xFF
        if (major < 3 || major > 4) return null
        // syncsafe 尺寸（每字节最高位恒 0）
        fun syncsafe(o: Int): Int =
            (head[o].toInt() and 0x7F shl 21) or (head[o + 1].toInt() and 0x7F shl 14) or
                (head[o + 2].toInt() and 0x7F shl 7) or (head[o + 3].toInt() and 0x7F)
        val tagSize = syncsafe(6)
        val tagEnd = minOf(10 + tagSize, head.size)
        var pos = 10
        // 扩展头跳过（v2.3/v2.4 都可能存在）
        if (head[5].toInt() and 0x40 != 0) {
            if (pos + 4 > tagEnd) return null
            val extSize = if (major == 4) syncsafe(pos) else
                (head[pos].toInt() and 0xFF shl 24) or (head[pos + 1].toInt() and 0xFF shl 16) or
                    (head[pos + 2].toInt() and 0xFF shl 8) or (head[pos + 3].toInt() and 0xFF)
            pos += if (major == 4) extSize else extSize + 4
        }
        while (pos + 10 <= tagEnd) {
            val id = String(head, pos, 4, Charsets.ISO_8859_1)
            if (id[0] == '\u0000') break // padding
            val frameSize = if (major == 4) syncsafe(pos + 4) else
                (head[pos + 4].toInt() and 0xFF shl 24) or
                    (head[pos + 5].toInt() and 0xFF shl 16) or
                    (head[pos + 6].toInt() and 0xFF shl 8) or (head[pos + 7].toInt() and 0xFF)
            if (frameSize <= 0 || pos + 10 + frameSize > tagEnd) break
            if (id == "TXXX") {
                val body = pos + 10
                val enc = head[body].toInt() and 0xFF
                // TXXX 体 = encoding(1) + description + 分隔符 + value
                val charset = when (enc) {
                    1 -> Charsets.UTF_16
                    2 -> Charsets.UTF_16BE
                    3 -> Charsets.UTF_8
                    else -> Charsets.ISO_8859_1
                }
                val termLen = if (enc == 1 || enc == 2) 2 else 1
                // 找 description 结束（编码对应的 NUL 终止符）
                var descEnd = body + 1
                while (descEnd + termLen <= body + frameSize) {
                    var isTerm = true
                    for (k in 0 until termLen) {
                        if (head[descEnd + k].toInt() != 0) { isTerm = false; break }
                    }
                    // UTF-16 按 2 字节对齐扫描
                    if (isTerm) break
                    descEnd += termLen
                }
                val desc = try {
                    String(head, body + 1, descEnd - body - 1, charset)
                } catch (_: Exception) { "" }
                if (desc.equals("replaygain_track_gain", ignoreCase = true)) {
                    val valStart = descEnd + termLen
                    if (valStart < body + frameSize) {
                        val value = try {
                            String(head, valStart, body + frameSize - valStart, charset).trim('\u0000', ' ')
                        } catch (_: Exception) { return null }
                        return parseGainValue(value)
                    }
                }
            }
            pos += 10 + frameSize
        }
        return null
    }

    // ---------- 共用 ----------

    /** 对照 python _parse_rg_gain：正则取首个浮点数，容忍 ' dB' 后缀 */
    private val GAIN_RE = Regex("[-+]?\\d+(?:\\.\\d+)?")

    private fun parseGainValue(value: String): Double? {
        val m = GAIN_RE.find(value) ?: return null
        return m.value.toDoubleOrNull()
    }
}
