package com.terminalmusic.player.dsp

import kotlin.math.pow
import androidx.media3.common.C
import androidx.media3.common.audio.AudioProcessor
import androidx.media3.common.audio.BaseAudioProcessor
import java.nio.ByteOrder

/**
 * DSP 效果链处理器 —— 对照 mp/player.py 的 _process_chain 编排语义。
 *
 * 链顺序由配置 chain 列表决定（默认同 Windows DEFAULT_DSP_CHAIN 13 级：
 * loudness/eq/convolver/vbe/exciter/sbr/dynamic_eq/transient/multiband/widener/
 * crossfeed/adaptive_loudness/limiter），每级独立开关；loudness 级应用响度/电平匹配增益（块内线性斜坡过渡，
 * 对照 python _apply_loudness_gain）；limiter 级音量感知（阈值随用户音量缩放，
 * 对照 python 的 volume-aware 逻辑，但实际音量倍乘在链尾 VolumeSoftClipProcessor
 * ——因此这里的音量感知阈值 = base/volume 与 Python 同语义）。
 *
 * 单级异常隔离：某级处理失败跳过该级直通（对照 python 逐模块 try 隔离），
 * 绝不让异常逃出音频线程；失败计入 [stageErrors] 并经 [onStageError] 上报，不再静默。
 *
 * 格式约定：
 * - 常驻激活（不覆写 isActive）：media3 管线只在 configure/flush 时读取 isActive，
 *   若按配置动态返回，运行中热开启 EQ 等模块在下次 flush 前不会生效。
 * - 输入 PCM16/FLOAT，内部 float 处理，**统一输出 PCM_FLOAT**：避免本级与链尾
 *   VolumeSoftClipProcessor 对 16-bit 源各量化一次（双重量化）；最终量化只在链尾做一次。
 * - seek/换曲时 media3 会 flush 处理器，onFlush 清空全部流式状态（对照 python
 *   seek 后的 _reset_fx_states）。
 */
class ChainAudioProcessor : BaseAudioProcessor() {

    /** 效果链配置快照（不可变，Volatile 发布热重载） */
    data class ChainConfig(
        val chain: List<String>,
        val eqEnabled: Boolean,
        val eqBandsDb: List<Float>,
        val eqQValues: List<Float>?,
        // AutoEq/前级接管参数（对照 python EqSpec）：centerHz/bandTypes 非空时
        // 按任意频点构建 EQ，否则走默认 10 段表
        val eqCenterHz: List<Double>? = null,
        val eqBandTypes: List<String>? = null,
        val eqPreampDb: Double = 0.0,
        val vbeEnabled: Boolean,
        val vbeGainDb: Double,
        val exciterEnabled: Boolean,
        val exciterFreqHz: Double,
        val exciterMix: Double,
        val widenerEnabled: Boolean,
        val widenerWidth: Double,
        val widenerHpFreqHz: Double,
        val widenerRoomMix: Double,
        val limiterEnabled: Boolean,
        val limiterThresholdDb: Double,
        val limiterReleaseMs: Double,
        val loudnessEnabled: Boolean,
        // P0-3：convolver/sbr/dynamic_eq/transient/multiband/crossfeed/adaptive_loudness
        val ext: ExtFxParams = ExtFxParams()
    )

    /** 卷积器 IR 提供者（由 MusicPlayer 注入，Android 侧读 assets/文件/SAF） */
    @Volatile
    var irSource: IrSource? = null

    @Volatile
    private var pendingConfig: ChainConfig? = null

    /** 响度/电平匹配目标增益（线性），由响度分析完成后写入（Volatile 发布）。
     * 块内线性斜坡过渡到目标值，对照 python _apply_loudness_gain。 */
    @Volatile
    var loudnessGainLinear: Float = 1.0f

    /** 用户音量（限幅器音量感知用；实际音量倍乘在链尾处理器） */
    @Volatile
    var userVolume: Float = 0.8f

    // 模块实例（采样率/声道变化时按配置重建）。@Volatile：主线程 applyConfig 整体换引用，
    // 音频线程读取——引用原子可见，要么旧实例要么完整新实例（对照 python 单引用原子替换）
    @Volatile var equalizer: Equalizer? = null; private set
    @Volatile var vbe: VirtualBassEnhancer? = null; private set
    @Volatile var exciter: Exciter? = null; private set
    @Volatile var widener: StereoWidener? = null; private set
    @Volatile var limiter: SoftLimiter? = null; private set
    @Volatile var ext: ExtFxModules? = null; private set

    @Volatile
    private var config: ChainConfig? = null
    private var currentGain = 1.0f  // 响度斜坡当前值（对照 python _current_gain）
    private var encoding = C.ENCODING_PCM_16BIT
    private var channels = 2
    private var sampleRate = 44100
    private var floatBuf = FloatArray(0)
    private val pcmScratch = PcmScratch()

    /** 源（本级输入）编码：链尾据此决定最终量化位深（16-bit 源量化回 PCM16，浮点源保持浮点） */
    @Volatile
    var sourceEncoding: Int = C.ENCODING_PCM_16BIT
        private set

    /** 单级处理异常累计（对照 python _dsp_process_errors，供诊断） */
    @Volatile
    var stageErrors: Int = 0
        private set

    /** 单级异常上报（stage 名, 异常）。同一级同一类异常只上报一次，避免音频线程刷日志 */
    @Volatile
    var onStageError: ((String, Throwable) -> Unit)? = null
    private val reportedErrors = HashSet<String>()

    /** 热重载入口 */
    fun updateConfig(cfg: ChainConfig) {
        pendingConfig = cfg
        if (sampleRate > 0) applyConfig(cfg, sampleRate, channels)
    }

    private fun reportStageError(name: String, e: Exception) {
        stageErrors++
        val key = name + ":" + e.javaClass.name
        if (reportedErrors.add(key)) {
            try { onStageError?.invoke(name, e) } catch (_: Throwable) {}
        }
    }

    private fun applyConfig(cfg: ChainConfig, fs: Int, ch: Int) {
        config = cfg
        equalizer = if (cfg.chain.contains("eq")) Equalizer(
            fs = fs, bandsDb = cfg.eqBandsDb, qValues = cfg.eqQValues, channels = ch,
            centerHz = cfg.eqCenterHz, bandTypes = cfg.eqBandTypes, preampDb = cfg.eqPreampDb
        ).also { it.enabled = cfg.eqEnabled } else null
        vbe = if (cfg.chain.contains("vbe")) VirtualBassEnhancer(
            fs = fs, channels = ch, gainDb = cfg.vbeGainDb
        ).also { it.enabled = cfg.vbeEnabled } else null
        exciter = if (cfg.chain.contains("exciter")) Exciter(
            fs = fs, channels = ch, freqHz = cfg.exciterFreqHz, mix = cfg.exciterMix
        ).also { it.enabled = cfg.exciterEnabled } else null
        widener = if (cfg.chain.contains("widener")) StereoWidener(
            fs = fs, channels = ch, width = cfg.widenerWidth,
            hpFreqHz = cfg.widenerHpFreqHz, roomMix = cfg.widenerRoomMix
        ).also { it.enabled = cfg.widenerEnabled } else null
        limiter = if (cfg.chain.contains("limiter")) SoftLimiter(
            fs = fs, channels = ch,
            thresholdDb = cfg.limiterThresholdDb, releaseMs = cfg.limiterReleaseMs
        ).also { it.enabled = cfg.limiterEnabled } else null
        // 扩展模块：IR 读盘/解析/重采样/分段 FFT 可能较慢，随配置热重载在调用线程（主线程之外
        // 的配置应用点）构建；构建失败的单个模块返回 null 即旁路，不影响其它级
        ext = try {
            ExtFxModules(cfg.ext, cfg.chain, fs, ch, irSource)
        } catch (e: Exception) {
            reportStageError("ext-build", e)
            null
        }
    }

    override fun onConfigure(
        inputAudioFormat: AudioProcessor.AudioFormat
    ): AudioProcessor.AudioFormat {
        if (inputAudioFormat.encoding != C.ENCODING_PCM_16BIT &&
            inputAudioFormat.encoding != C.ENCODING_PCM_FLOAT
        ) {
            throw AudioProcessor.UnhandledAudioFormatException(inputAudioFormat)
        }
        encoding = inputAudioFormat.encoding
        sourceEncoding = inputAudioFormat.encoding
        channels = inputAudioFormat.channelCount
        sampleRate = inputAudioFormat.sampleRate
        pendingConfig?.let { applyConfig(it, sampleRate, channels) }
        // 统一输出 float：链内不量化，最终量化只在链尾 VolumeSoftClipProcessor 做一次
        return AudioProcessor.AudioFormat(
            inputAudioFormat.sampleRate, inputAudioFormat.channelCount, C.ENCODING_PCM_FLOAT
        )
    }

    override fun queueInput(inputBuffer: java.nio.ByteBuffer) {
        val remaining = inputBuffer.remaining()
        if (remaining == 0) return
        val cfg = config

        val inBytesPerFrame = if (encoding == C.ENCODING_PCM_FLOAT) 4 * channels else 2 * channels
        val frames = remaining / inBytesPerFrame
        val samples = frames * channels
        if (floatBuf.size < samples) floatBuf = FloatArray(samples)

        // 批量转换读入（耗电优化：替代逐样本 JNI 调用，见 PcmIo 注释）
        if (encoding == C.ENCODING_PCM_FLOAT) {
            PcmIo.readPcmFloat(inputBuffer, floatBuf, frames, channels)
        } else {
            PcmIo.readPcm16ToFloat(inputBuffer, floatBuf, frames, channels,
                pcmScratch.ensure(samples))
        }

        // ---- 按 chain 顺序执行（单级异常隔离直通，对照 python _process_chain） ----
        if (cfg != null) {
            for (name in cfg.chain) {
                try {
                    when (name) {
                        "eq" -> equalizer?.takeIf { it.enabled }?.processInPlace(floatBuf, frames)
                        "vbe" -> vbe?.takeIf { it.enabled }?.processInPlace(floatBuf, frames)
                        "exciter" -> exciter?.takeIf { it.enabled }?.processInPlace(floatBuf, frames)
                        "widener" -> widener?.takeIf { it.enabled }?.processInPlace(floatBuf, frames)
                        "convolver", "sbr", "dynamic_eq", "transient", "multiband",
                        "crossfeed", "adaptive_loudness" ->
                            // 等响度补偿按用户音量联动（对照 python set_volume(self.volume)）
                            ext?.process(name, floatBuf, frames, userVolume.toDouble())
                        "loudness" -> applyLoudnessGain(floatBuf, frames)
                        "limiter" -> limiter?.takeIf { it.enabled }?.let { lim ->
                            // 音量感知限幅（对照 python：仅在音量 > 1.0 时下压阈值保天花板；
                            // 音量 ≤ 1.0 不放宽超过基础阈值——否则播放中途调大音量时，
                            // 缓冲里已按放宽阈值处理的数据会瞬间削波）
                            val vol = maxOf(1.0f, userVolume)
                            val base = 10.0.pow(cfg.limiterThresholdDb / 20.0)
                            lim.setThreshold(base / vol)
                            lim.processInPlace(floatBuf, frames)
                        }
                    }
                } catch (e: Exception) {
                    // 单级失败直通（python 同款容错），但计数并上报——不再静默
                    reportStageError(name, e)
                }
            }
        }

        // 统一输出 float（onConfigure 已声明）：量化只在链尾做一次
        val out = replaceOutputBuffer(frames * 4 * channels)
        PcmIo.writeFloatToPcmFloat(out, floatBuf, frames, channels)
        out.flip()
    }

    /** 响度/电平匹配增益，块内线性斜坡（对照 python _apply_loudness_gain） */
    private fun applyLoudnessGain(buf: FloatArray, frames: Int) {
        val target = loudnessGainLinear
        val current = currentGain
        if (target == current) {
            if (target != 1.0f) {
                for (i in 0 until frames * channels) buf[i] *= target
            }
            return
        }
        // 块内从当前增益线性过渡到目标（对照 python np.linspace 斜坡）
        for (f in 0 until frames) {
            val g = current + (target - current) * (f.toFloat() / maxOf(1, frames - 1))
            for (ch in 0 until channels) {
                buf[f * channels + ch] *= g
            }
        }
        currentGain = target
    }

    /** seek / 换曲 / 重新 prepare 时 media3 会 flush 管线：清空全部流式状态，
     * 否则 seek 点前的滤波器残响、限幅器前瞻延迟线、增益包络会漏进新位置
     * （对照 python seek 后 _reset_fx_states） */
    override fun onFlush() {
        resetFxStates()
    }

    override fun onReset() {
        resetFxStates()
        floatBuf = FloatArray(0)
    }

    /** 清空全部流式状态 + 增益斜坡对齐（对照 python _reset_fx_states） */
    fun resetFxStates() {
        equalizer?.reset()
        vbe?.reset()
        exciter?.reset()
        widener?.reset()
        limiter?.reset()
        ext?.reset()
        currentGain = loudnessGainLinear
    }
}
