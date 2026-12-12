package com.terminalmusic.player.audio

import android.content.Context
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.net.Uri
import com.terminalmusic.player.dsp.LoudnessAnalyzer
import java.io.File
import java.nio.ByteOrder

/**
 * 响度离线测量 —— 对照 mp/loudness.py 的 measure_dual 语义。
 *
 * MediaCodec 一次性整曲解码（比实时快得多，且不占音频输出），PCM 同时喂入：
 *   - 干路 Meter（原始信号 BS.1770 测量）
 *   - 湿路 Meter（过效果链离线副本后的信号——实现"开关音效响度不变"
 *     的电平匹配，与 Python 干湿双测同语义）
 *
 * 解码格式：codec 输出 PCM16（API 21+ 事实标准），转 float 喂计量。
 * 测量采样率 = 文件实际采样率（对照 python：K-weighting 口径与实际播放一致；
 * Android 侧输出由 AudioTrack 系统混音器统一重采样，测量按源率进行即可）。
 */
object LoudnessMeasurement {

    data class Result(val dryLufs: Double, val wetLufs: Double)

    /** 效果链离线副本接口：块处理（与 ChainAudioProcessor 相同布局） */
    fun interface FxProcess {
        fun process(buf: FloatArray, frames: Int)
    }

    /**
     * 测量整曲干湿响度。fxProcess 为 null 时只测干路（wet 返回 -inf）。
     * onFormatKnown 在解码头帧确定采样率/声道后回调一次（湿路效果链副本
     * 需要按文件实际采样率构建——滤波器系数依赖 fs）。
     * cancelCheck 返回 true 时中止（返回双 -inf）。
     */
    fun measureDual(
        context: Context, path: String,
        fxProcess: FxProcess? = null,
        onFormatKnown: (sampleRate: Int, channels: Int) -> Unit = { _, _ -> },
        cancelCheck: () -> Boolean = { false }
    ): Result {
        val extractor = MediaExtractor()
        var codec: MediaCodec? = null
        try {
            val uri = when {
                path.startsWith("content://") -> Uri.parse(path)
                else -> Uri.fromFile(File(path))
            }
            extractor.setDataSource(context, uri, null)
            var trackIndex = -1
            var format: MediaFormat? = null
            for (i in 0 until extractor.trackCount) {
                val f = extractor.getTrackFormat(i)
                val mime = f.getString(MediaFormat.KEY_MIME) ?: continue
                if (mime.startsWith("audio/")) {
                    trackIndex = i
                    format = f
                    break
                }
            }
            if (trackIndex < 0 || format == null) return Result(Double.NEGATIVE_INFINITY, Double.NEGATIVE_INFINITY)
            extractor.selectTrack(trackIndex)
            val mime = format.getString(MediaFormat.KEY_MIME)!!
            codec = MediaCodec.createDecoderByType(mime)
            codec.configure(format, null, null, 0)
            codec.start()

            val sampleRate = format.getInteger(MediaFormat.KEY_SAMPLE_RATE)
            val channels = format.getInteger(MediaFormat.KEY_CHANNEL_COUNT).coerceIn(1, 2)
            onFormatKnown(sampleRate, channels)
            val dryMeter = LoudnessAnalyzer.Meter(sampleRate, channels)
            val wetMeter = if (fxProcess != null) LoudnessAnalyzer.Meter(sampleRate, channels) else null

            val info = MediaCodec.BufferInfo()
            var inputDone = false
            var outputDone = false
            // 计量缓冲（双声道交错 float）
            var fxBuf = FloatArray(0)
            var fxBufWet = FloatArray(0)

            while (!outputDone) {
                if (cancelCheck()) return Result(Double.NEGATIVE_INFINITY, Double.NEGATIVE_INFINITY)
                if (!inputDone) {
                    val inIdx = codec.dequeueInputBuffer(10_000)
                    if (inIdx >= 0) {
                        val buf = codec.getInputBuffer(inIdx)!!
                        val size = extractor.readSampleData(buf, 0)
                        if (size < 0) {
                            codec.queueInputBuffer(inIdx, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            inputDone = true
                        } else {
                            codec.queueInputBuffer(inIdx, 0, size, extractor.sampleTime, 0)
                            extractor.advance()
                        }
                    }
                }
                val outIdx = codec.dequeueOutputBuffer(info, 10_000)
                when {
                    outIdx >= 0 -> {
                        if (info.size > 0) {
                            val buf = codec.getOutputBuffer(outIdx)!!
                            buf.order(ByteOrder.LITTLE_ENDIAN)
                            buf.position(info.offset)
                            buf.limit(info.offset + info.size)
                            val frames = info.size / (2 * channels)
                            val samples = frames * channels
                            if (fxBuf.size < samples) fxBuf = FloatArray(samples)
                            for (i in 0 until samples) {
                                fxBuf[i] = buf.getShort() / 32768f
                            }
                            dryMeter.feed(fxBuf, frames)
                            if (fxProcess != null && wetMeter != null) {
                                if (fxBufWet.size < samples) fxBufWet = FloatArray(samples)
                                System.arraycopy(fxBuf, 0, fxBufWet, 0, samples)
                                try {
                                    fxProcess.process(fxBufWet, frames)
                                    wetMeter.feed(fxBufWet, frames)
                                } catch (_: Exception) {
                                    // 湿路失败不影响干路（对照 python fx_failed 语义）
                                }
                            }
                        }
                        codec.releaseOutputBuffer(outIdx, false)
                        if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) outputDone = true
                    }
                    outIdx == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                        // 格式中途变更（罕见）：采样率变化会破环计量一致性，
                        // 直接中止比测错更好
                        val nf = codec.outputFormat
                        if (nf.getInteger(MediaFormat.KEY_SAMPLE_RATE) != sampleRate) {
                            return Result(Double.NEGATIVE_INFINITY, Double.NEGATIVE_INFINITY)
                        }
                    }
                }
            }
            val dry = dryMeter.result()
            val wet = wetMeter?.result() ?: Double.NEGATIVE_INFINITY
            return Result(dry, wet)
        } catch (_: Exception) {
            return Result(Double.NEGATIVE_INFINITY, Double.NEGATIVE_INFINITY)
        } finally {
            try { codec?.stop() } catch (_: Exception) {}
            try { codec?.release() } catch (_: Exception) {}
            try { extractor.release() } catch (_: Exception) {}
        }
    }
}
