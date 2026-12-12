package com.terminalmusic.player.dsp

import androidx.media3.common.C
import androidx.media3.common.audio.AudioProcessor
import androidx.media3.common.audio.BaseAudioProcessor
import java.nio.ByteOrder

/**
 * 音量数字增益 + 软削波兜底 + 频谱采集点 —— 对照 Python 端回调末端的语义：
 *   DSP 链 → 音量倍乘（0~1.5，允许超过 1.0 的数字增益）→ 软削波 → 输出
 *
 * Python 端用 AudioTrack 之前的 float 管线做这件事；media3 体系中
 * player.setVolume() 是框架后端的音量（且超过 1.0 无效），无法表达
 * "数字增益+防削波"的组合语义，因此实现为链尾 AudioProcessor：
 * player 音量恒为 1.0，用户音量由本处理器承担。
 *
 * 频谱采集：Python 端 spectrum.feed 的是音量/削波后的输出信号，
 * 此处同样在链尾把处理后的 mono 信号喂给 SpectrumAnalyzer 回调
 * （替代旧实现的 Visualizer 8bit 波形——精度更高且无需录音权限）。
 */
class VolumeSoftClipProcessor : BaseAudioProcessor() {

    /** 用户音量（0~1.5），Volatile 发布给音频线程 */
    @Volatile
    var volume: Float = 0.8f

    /** 频谱喂入回调（mono float 块）；由 MusicPlayer 挂接 SpectrumAnalyzer */
    @Volatile
    var spectrumSink: ((FloatArray) -> Unit)? = null

    /** 频谱需求门控：false 时跳过 mono 混合与喂入（耗电优化）。
     * 息屏/切后台后频谱无人观看，喂入计算是纯浪费——由 MainActivity
     * 生命周期驱动（onResume=true / onPause=false）。
     * 注意恢复后 levels 平滑链会短暂低位爬升，视觉上是自然的回升动画。 */
    @Volatile
    var spectrumWanted: Boolean = true

    /** 格式确定回调（sampleRate, channels）：频谱分析的频率映射依赖真实采样率，
     * 而采样率只有 configure 时才知道——经此通知 MusicPlayer 更新频谱配置 */
    @Volatile
    var onFormatKnown: ((Int, Int) -> Unit)? = null

    /** 源（解码输出）位深提供者：前级 ChainAudioProcessor 统一输出 float，
     * 最终是否量化回 PCM16 取决于源——16-bit 源保持 16-bit 输出（带 TPDF 抖动，
     * 状态跨块连续），浮点源保持浮点。链内因此只有这一处量化。 */
    @Volatile
    var sourceEncodingProvider: (() -> Int)? = null

    private var encoding = C.ENCODING_PCM_16BIT
    private var outEncoding = C.ENCODING_PCM_16BIT
    private var channels = 2
    private var sampleRate = 44100
    private var floatBuf = FloatArray(0)
    private var monoBuf = FloatArray(0)
    private val pcmScratch = PcmScratch()

    // 音量斜坡当前值（对照 python player._vol_applied）：跨块保持，
    // 每次音量变更在斜坡时长内线性收敛到目标，消除 zipper noise
    private var volApplied = 0.8f

    override fun onConfigure(
        inputAudioFormat: AudioProcessor.AudioFormat
    ): AudioProcessor.AudioFormat {
        if (inputAudioFormat.encoding != C.ENCODING_PCM_16BIT &&
            inputAudioFormat.encoding != C.ENCODING_PCM_FLOAT
        ) {
            throw AudioProcessor.UnhandledAudioFormatException(inputAudioFormat)
        }
        encoding = inputAudioFormat.encoding
        channels = inputAudioFormat.channelCount
        sampleRate = inputAudioFormat.sampleRate
        onFormatKnown?.invoke(inputAudioFormat.sampleRate, channels)
        // 输出位深：源为 16-bit 且上游把它升成了 float → 量化回 16-bit（只量化这一次）
        outEncoding = if (encoding == C.ENCODING_PCM_FLOAT &&
            sourceEncodingProvider?.invoke() == C.ENCODING_PCM_16BIT
        ) C.ENCODING_PCM_16BIT else encoding
        pcmScratch.dither.reset()
        return AudioProcessor.AudioFormat(inputAudioFormat.sampleRate, channels, outEncoding)
    }

    override fun isActive(): Boolean = true // 常驻：音量+削波+频谱采集都需要它

    override fun queueInput(inputBuffer: java.nio.ByteBuffer) {
        val remaining = inputBuffer.remaining()
        if (remaining == 0) return
        val bytesPerFrame = if (encoding == C.ENCODING_PCM_FLOAT) 4 * channels else 2 * channels
        val frames = remaining / bytesPerFrame
        val samples = frames * channels
        if (floatBuf.size < samples) floatBuf = FloatArray(samples)

        // 批量转换读入（耗电优化：替代逐样本 JNI 调用）
        if (encoding == C.ENCODING_PCM_FLOAT) {
            PcmIo.readPcmFloat(inputBuffer, floatBuf, frames, channels)
        } else {
            PcmIo.readPcm16ToFloat(inputBuffer, floatBuf, frames, channels,
                pcmScratch.ensure(samples))
        }

        // 音量块内线性斜坡（对照 python vol_ramp = linspace(vol, vol_end, frames)：
        // 目标音量变更时在 VOL_RAMP_MS 内步进收敛，块内逐帧插值，消除
        // zipper noise。门控 gate 部分由 ExoPlayer 暂停语义承担——AudioProcessor
        // 停喂即无声，无需独立实现）
        val volTarget = volume
        val step = 1.0f / maxOf(1.0f, sampleRate * VOL_RAMP_MS / 1000.0f)
        var volCur = volApplied
        val dv = volTarget - volCur
        val nsteps = frames * step
        val volEnd = if (dv != 0f) {
            volCur + Math.signum(dv).toFloat() * minOf(Math.abs(dv).toFloat(), nsteps)
        } else volCur
        if (volEnd == volCur) {
            // 斜坡已收敛：恒定增益快路径——g=1 时整块零操作（耗电优化：
            // 音量不变的常态下省掉每块 frames×channels 次乘法）
            if (volCur != 1.0f) {
                for (i in 0 until samples) floatBuf[i] *= volCur
            }
        } else {
            for (f in 0 until frames) {
                val t = if (frames > 1) f.toFloat() / (frames - 1) else 1f
                val g = volCur + (volEnd - volCur) * t
                val base = f * channels
                for (ch in 0 until channels) floatBuf[base + ch] *= g
            }
        }
        volApplied = volEnd
        // 软削波兜底（对齐 python _soft_clip_inplace：正常播放零参与，
        // 仅音量>1.0 或后续限幅未接入时的越限信号进入饱和段）
        SoftClip.processInPlace(floatBuf, samples)

        // 频谱采集：mono 混合（对照 python out.mean(axis=1)）
        // 注意：monoBuf 复用不拷贝——sink 实现（SpectrumAnalyzer.feed）在调用内
        // 同步消费完毕，跨块复用不会串数据（省电优化：去掉每块 copyOf 分配）
        // spectrumWanted=false（息屏/后台）时整块跳过：无人观看的计算不做
        val sink = if (spectrumWanted) spectrumSink else null
        sink?.let { sink ->
            if (monoBuf.size < frames) monoBuf = FloatArray(frames)
            if (channels >= 2) {
                for (f in 0 until frames) {
                    var acc = 0f
                    for (ch in 0 until channels) acc += floatBuf[f * channels + ch]
                    monoBuf[f] = acc / channels
                }
            } else {
                for (f in 0 until frames) monoBuf[f] = floatBuf[f]
            }
            sink(monoBuf)
        }

        val outBytesPerFrame = if (outEncoding == C.ENCODING_PCM_FLOAT) 4 * channels else 2 * channels
        val out = replaceOutputBuffer(frames * outBytesPerFrame)
        if (outEncoding == C.ENCODING_PCM_FLOAT) {
            PcmIo.writeFloatToPcmFloat(out, floatBuf, frames, channels)
        } else {
            // 抖动/噪声整形状态用实例持有的 DitherState：误差反馈跨块连续
            // （此前每块 new DitherState，一阶整形的误差项每块清零，等于没整形）
            PcmIo.writeFloatToPcm16(out, floatBuf, frames, channels,
                pcmScratch.ensure(samples), pcmScratch.dither)
        }
        out.flip()
    }

    override fun onFlush() {
        // seek/换曲：整形误差项归零，避免旧位置的量化误差带进新位置
        pcmScratch.dither.reset()
    }

    override fun onReset() {
        floatBuf = FloatArray(0)
        monoBuf = FloatArray(0)
    }

    companion object {
        /** 音量斜坡时长 ms，对照 python fade_ms 默认 150 */
        const val VOL_RAMP_MS = 150f
    }
}
