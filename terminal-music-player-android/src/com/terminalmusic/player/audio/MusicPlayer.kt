package com.terminalmusic.player.audio

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import androidx.media3.common.AudioAttributes as M3AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.audio.AudioSink
import androidx.media3.exoplayer.audio.DefaultAudioSink
import com.terminalmusic.player.core.SpectrumAnalyzer
import com.terminalmusic.player.dsp.ChainAudioProcessor
import com.terminalmusic.player.dsp.ExtFxParams
import com.terminalmusic.player.dsp.LoudnessAnalyzer
import com.terminalmusic.player.dsp.VolumeSoftClipProcessor
import com.terminalmusic.player.model.AppConfig
import com.terminalmusic.player.model.Track
import java.io.File

enum class PlayerState {
    STOPPED, PLAYING, PAUSED
}

/**
 * 播放引擎 v2：ExoPlayer + 自研 DSP 链（对齐 Python mp/player.py 架构）。
 *
 * 相对 v1（MediaPlayer + 系统 audiofx 黑盒）的变化：
 * - 解码/播放交给 ExoPlayer：坏文件/畸形文件的兼容性是久经考验的（覆盖
 *   MIUI/MagicOS 的 codec 行为差异），seek/缓冲/音频焦点开箱可用；
 *   音频焦点自动处理（来电 ducking/pause）由 setAudioAttributes(handleFocus=true) 承担
 * - DSP 链为自研 AudioProcessor：EQ 是 RBJ SOS biquad 级联（与 Python 逐位对齐，
 *   黄金向量对拍偏差 ≤6e-8），音量为数字增益（0~150% 全量有效）+ 软削波兜底
 * - 频谱采集从 Visualizer 8bit 波形改为 DSP 链尾的全精度 PCM tap，
 *   不再需要 RECORD_AUDIO 权限
 *
 * 尚未对齐 Python 的（后续阶段）：VBE/激励器/声场展宽、BS.1770 响度分析、
 * 前瞻真峰值限幅、gapless 预热（ExoPlayer 原生 gapless 仅覆盖同列表连续播放，
 * 跨 load() 边界的无缝衔接需要 playlist 化改造）
 *
 * 线程模型：所有 ExoPlayer 操作经由主线程 Handler 执行（ExoPlayer 对线程敏感，
 * 媒体键/胶囊/定时器的回调可能来自任意线程）。公开 API 与 v1 保持一致，
 * 调用方（MainActivity/PlayerSession）无需改动。
 */
class MusicPlayer(private val context: Context) {

    /** 播放状态：不再做镜像状态机，每次从 ExoPlayer 现算（单一事实来源）。
     *
     * 背景：v1 MediaPlayer 状态简单可控，镜像变量可行；ExoPlayer 事件源多
     * （焦点/缓冲/噪音拔出/重新 prepare），镜像必然发散——实测中真实播放
     * 正常但影子 state 卡死在 PAUSED，导致播放键图标错误、频谱走衰减分支
     * 全黑。现成语义：
     *   PLAYING = isPlaying 为 true（ExoPlayer 已综合 playWhenReady+缓冲状态）
     *   PAUSED  = 已加载且未结束，但未在播（含用户暂停/焦点暂失/自动暂停恢复前）
     *   STOPPED = 未加载/已结束/已停止
     */
    val state: PlayerState
        get() {
            return try {
                when {
                    player.isPlaying -> PlayerState.PLAYING
                    player.playbackState == Player.STATE_READY ||
                        player.playbackState == Player.STATE_BUFFERING -> PlayerState.PAUSED
                    else -> PlayerState.STOPPED
                }
            } catch (_: Exception) {
                PlayerState.STOPPED
            }
        }

    /** 供监听器通知 UI 刷新用的当前状态快照（与 state 同语义） */
    private fun currentState(): PlayerState = state

    var onTrackEnd: (() -> Unit)? = null
    var onStateChanged: ((PlayerState) -> Unit)? = null
    var onError: ((String) -> Unit)? = null

    // ---- gapless 编排（对照 python 环形缓冲的跨曲连续流语义）----
    // ExoPlayer 原生 gapless 只作用于"同一时间线内连续 MediaItem"，
    // 因此本类维护时间线不变量：timeline = [当前曲, 下一首候选]。
    // 自动推进时 ExoPlayer 无缝衔接（同一 AudioTrack 不断流），
    // 手动切歌仍走 load() 全量重建（对照 python 手动切歌重开流语义）。
    /** 当前曲目提供者（auto transition 后同步 currentTrack 用） */
    var currentTrackProvider: (() -> Track?)? = null
    /** 下一首候选提供者——必须是非变异窥视（对照 playlist.peekNext(auto=true)） */
    var nextTrackProvider: (() -> Track?)? = null
    /** gapless 自动推进回调：在播放器线程触发。调用方负责歌单簿记推进
     * （pushBuffer/next/统计），但**不得**再调用 load()——流并未中断，
     * 重新 load 反而会制造缝隙。 */
    var onGaplessAdvance: (() -> Unit)? = null

    val spectrum = SpectrumAnalyzer()

    private val mainHandler = Handler(Looper.getMainLooper())
    private val player: ExoPlayer
    private val chainProcessor = ChainAudioProcessor()
    private val volumeProcessor = VolumeSoftClipProcessor()
    private val loudnessCache by lazy { LoudnessCache(context) }
    private val irSource = AndroidIrSource(context)

    // 响度分析编排（对照 python 预处理管线的简化版）：
    // generation 防快速切歌时旧测量结果覆盖新曲增益
    @Volatile
    private var loudnessGeneration = 0
    @Volatile
    private var lastCfg: AppConfig? = null
    private val measurementLock = Object()
    private var measurementThread: Thread? = null

    private var prepared = false
    private var pendingAutoPlay = true
    private var lastErrorAt = 0L
    private var consecutiveErrors = 0
    private val MAX_CONSECUTIVE_ERRORS = 5

    var volume: Float = 0.8f
        set(value) {
            field = value.coerceIn(0f, 1.5f)
            volumeProcessor.volume = field
        }

    /** 频谱喂入门控（耗电优化）：界面可见时 true，息屏/切后台时 false。
     * 由 MainActivity 生命周期驱动。 */
    var spectrumWanted: Boolean
        get() = volumeProcessor.spectrumWanted
        set(value) {
            volumeProcessor.spectrumWanted = value
        }

    var currentTrack: Track? = null
        private set

    /** ExoPlayer 对调用线程敏感：统一投递到主线程（与 setLooper 的线程一致）。
     * 已在主线程时直接执行避免入队延迟。 */
    private inline fun onPlayerThread(crossinline block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            block()
        } else {
            mainHandler.post { block() }
        }
    }

    init {
        // 频谱采集点：DSP 链尾（音量+削波后），对照 Python spectrum.feed(out)
        volumeProcessor.spectrumSink = { mono -> spectrum.feed(mono) }
        // 采样率对齐：频谱的频率映射依赖真实采样率（否则 48k 曲目按 44.1k
        // 映射会整体偏低约 9%）。configure 回调发生在音频线程——
        // SpectrumAnalyzer.reconfigure 只换内部数组引用，读写竞争最坏是
        // 一帧混排数据，无崩溃风险。
        volumeProcessor.onFormatKnown = { sr, _ ->
            spectrum.reconfigure(newSampleRate = sr)
        }

        // 卷积器 IR 来源：内置 assets/ir、绝对路径、content:// 三种（带解码缓存）
        chainProcessor.irSource = irSource
        // 前级统一输出 float，链尾按源位深做唯一一次量化（见两处处理器注释）
        volumeProcessor.sourceEncodingProvider = { chainProcessor.sourceEncoding }
        // 单级异常不再静默：首次出现的 (级, 异常类) 写 logcat，便于现场定位
        chainProcessor.onStageError = { stage, e ->
            android.util.Log.w("ChainDsp", "DSP 级 [$stage] 处理异常，已直通: $e", e)
        }

        // 自定义 RenderersFactory：注入 EQ → 音量/削波 两级 AudioProcessor
        val renderersFactory = object : DefaultRenderersFactory(context) {
            override fun buildAudioSink(
                context: Context,
                enableFloatOutput: Boolean,
                enableAudioTrackPlaybackParams: Boolean
            ): AudioSink {
                return DefaultAudioSink.Builder(context)
                    .setEnableFloatOutput(true)
                    .setAudioProcessors(arrayOf(chainProcessor, volumeProcessor))
                    .build()
            }
        }

        player = ExoPlayer.Builder(context, renderersFactory)
            .setLooper(Looper.getMainLooper())
            .setAudioAttributes(
                M3AudioAttributes.Builder()
                    .setUsage(C.USAGE_MEDIA)
                    .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
                    .build(),
                /* handleAudioFocus= */ true
            )
            .setHandleAudioBecomingNoisy(true)
            .setWakeMode(C.WAKE_MODE_LOCAL)
            .build()

        player.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) {
                when (playbackState) {
                    Player.STATE_READY -> {
                        prepared = true
                        // 注：连错计数在 onMediaItemTransition 里也清零（gapless 自动推进
                        // 不经 READY 回调，否则一次错误后计数永久残留导致后续坏文件不再跳过）
                        consecutiveErrors = 0
                        // autoPlay 语义由 load() 的 playWhenReady 表达，
                        // 此处只需按当前真实状态通知 UI 刷新
                        onStateChanged?.invoke(currentState())
                    }
                    Player.STATE_ENDED -> {
                        onStateChanged?.invoke(PlayerState.STOPPED)
                        onTrackEnd?.invoke()
                    }
                }
            }

            override fun onPlayerError(error: PlaybackException) {
                val wasAutoPlay = pendingAutoPlay || player.isPlaying
                prepared = false
                onStateChanged?.invoke(PlayerState.STOPPED)
                // 去抖：避免连续错误刷屏（对照 v1 行为）
                val now = System.currentTimeMillis()
                if (now - lastErrorAt > 800) {
                    lastErrorAt = now
                    onError?.invoke(humanError(error))
                }
                // 坏文件跳到下一首；连续失败达上限后停下，防止整张歌单空转
                if (wasAutoPlay && consecutiveErrors < MAX_CONSECUTIVE_ERRORS) {
                    consecutiveErrors++
                    mainHandler.post { onTrackEnd?.invoke() }
                }
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                // 状态由 ExoPlayer 现算，任何播放态变化只需通知 UI 刷新。
                // 音频焦点被抢占（来电/其他应用）导致的暂停经此路径自然
                // 反映——playWhenReady 不变但 isPlaying 变 false 时，
                // currentState() 返回 PAUSED；焦点恢复后自动回到 PLAYING。
                onStateChanged?.invoke(currentState())
            }

            override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {
                if (reason != Player.MEDIA_ITEM_TRANSITION_REASON_AUTO) return
                consecutiveErrors = 0
                // gapless 自动推进：流未中断，绝不可走 load()（会重开 AudioTrack
                // 制造缝隙）。全部操作在此按序完成——回调均沿播放器线程派发，
                // 无并发交错：
                //  1. 移除已播完的旧窗口首项（timeline 不变量 [当前, 候选] 的维护）
                //  2. 通知调用方做歌单簿记（playlist.pushBuffer + next）
                //  3. 同步 currentTrack、启动新曲响度分析（滤波器状态刻意不重置：
                //     对照 python gapless 的连续流语义，EQ/限幅器 zi 跨曲延续）
                //  4. 追加新的下一首候选
                try {
                    if (player.mediaItemCount > 1) player.removeMediaItem(0)
                } catch (_: Exception) {
                }
                onGaplessAdvance?.invoke()
                val track = currentTrackProvider?.invoke()
                if (track != null) {
                    currentTrack = track
                    lastCfg?.let { startLoudnessAnalysis(track.path, it) }
                }
                appendGaplessCandidate()
                onStateChanged?.invoke(currentState())
            }
        })
    }

    /** 时间线尾部追加/替换下一首候选（保持 [当前, 候选] 不变量）。
     * 歌单/队列/播放模式变化后由外部调用刷新，否则预热候选会过时。 */
    fun refreshGaplessCandidate() {
        onPlayerThread {
            try {
                // 手动 load 重建期间（prepared=false）时间线本就要被整体替换，无需整理
                if (!prepared && player.mediaItemCount == 0) return@onPlayerThread
                while (player.mediaItemCount > 2) {
                    player.removeMediaItem(player.mediaItemCount - 1)
                }
                if (player.mediaItemCount == 2) player.removeMediaItem(1)
            } catch (_: Exception) {
            }
            appendGaplessCandidate()
        }
    }

    /** 追加下一首候选（调用方需保证已在播放器线程） */
    private fun appendGaplessCandidate() {
        try {
            val next = nextTrackProvider?.invoke() ?: return
            // 已在时间线尾部的候选不重复追加（重复刷新场景）
            if (player.mediaItemCount >= 2) {
                val tail = player.getMediaItemAt(player.mediaItemCount - 1)
                if (tail.localConfiguration?.uri.toString() == trackUri(next).toString()) return
            }
            player.addMediaItem(MediaItem.fromUri(trackUri(next)))
        } catch (_: Exception) {
        }
    }

    private fun trackUri(track: Track): Uri {
        return when {
            track.isContentUri || track.path.startsWith("content://") ->
                Uri.parse(track.path)
            File(track.path).exists() -> Uri.fromFile(File(track.path))
            else -> Uri.parse(track.path)
        }
    }

    fun isReady(): Boolean = prepared

    fun positionMs(): Int {
        // 同 durationMs：不以 prepared 镜像标志做快路径，直接问引擎
        return try {
            player.currentPosition.coerceAtLeast(0L).toInt()
        } catch (_: Exception) {
            0
        }
    }

    fun durationMs(): Int {
        // 引擎时长优先于 prepared 快路径：prepared 是镜像标志，
        // 错误路径复位后真实播放可能已恢复——先问 ExoPlayer 才是单一事实来源
        try {
            val d = player.duration
            if (d > 0 && d != C.TIME_UNSET) return d.toInt()
        } catch (_: Exception) {
        }
        return currentTrack?.durationMs?.toInt() ?: 0
    }

    /**
     * @param autoPlay true=准备完成后自动播放；false=仅加载不播放
     */
    fun load(track: Track, cfg: AppConfig, autoPlay: Boolean = true) {
        pendingAutoPlay = autoPlay
        prepared = false
        applyConfigInternal(cfg)
        lastCfg = cfg.copy()
        currentTrack = track
        chainProcessor.resetFxStates()
        startLoudnessAnalysis(track.path, cfg)

        onPlayerThread {
            // autoPlay 语义用 playWhenReady 表达：ExoPlayer 在 READY 后
            // 自动按此播放/保持暂停，无需监听器里手动 play()
            player.playWhenReady = autoPlay
            // 时间线一次性构建 [当前曲, 下一首候选]：自动推进时 ExoPlayer
            // 无缝衔接（gapless）。手动切歌/随机点歌走此全量重建路径，
            // 重开流的可闻缝隙与 python 手动切歌语义一致
            val items = mutableListOf(MediaItem.fromUri(trackUri(track)))
            nextTrackProvider?.invoke()?.let { items.add(MediaItem.fromUri(trackUri(it))) }
            player.setMediaItems(items)
            player.prepare()
        }
    }

    // ---------- 响度/电平匹配分析（对照 python _start_loudness_analysis） ----------

    private fun fxSignature(cfg: AppConfig): String = LoudnessCache.signature(
        chain = cfg.dspChain,
        eqEnabled = cfg.eqEnabled,
        // AutoEq 接管时签名必须反映预设内容（频点/类型/前级都影响湿路响度），
        // 否则换预设后旧测量结果被误命中——对照 python _fx_signature 的要素完备性
        eqBands = if (cfg.eqAutoEqBands.isNotBlank())
            listOf(cfg.eqAutoEqBands.hashCode().toFloat(), cfg.eqAutoEqPreampDb)
        else cfg.eqBandsDb + cfg.eqPreampDb,
        vbeEnabled = cfg.vbeEnabled, vbeGain = cfg.vbeGainDb,
        exciterEnabled = cfg.exciterEnabled, exciterFreq = cfg.exciterFreqHz, exciterMix = cfg.exciterMix,
        widenerEnabled = cfg.widenerEnabled, widenerWidth = cfg.widenerWidth,
        widenerHp = cfg.widenerHpFreqHz, widenerRoom = cfg.widenerRoomMix,
        limiterEnabled = cfg.limiterEnabled, limiterThr = cfg.limiterThresholdDb,
        limiterRel = cfg.limiterReleaseMs,
        extSignature = ExtFxParams.from(cfg).signature()
    )

    /** 效果链是否有启用模块（决定电平匹配必要性，对照 python _any_fx_enabled） */
    private fun anyFxEnabled(cfg: AppConfig): Boolean {
        val chain = cfg.dspChain
        return ("eq" in chain && cfg.eqEnabled) ||
            ("vbe" in chain && cfg.vbeEnabled) ||
            ("exciter" in chain && cfg.exciterEnabled) ||
            ("widener" in chain && cfg.widenerEnabled) ||
            ("limiter" in chain && cfg.limiterEnabled) ||
            OfflineFxChain.anyExtEnabled(cfg)
    }

    /** 增益换算（对照 python _apply_loudness_result） */
    private fun applyLoudnessResult(dry: Double, wet: Double, cfg: AppConfig) {
        val gainDb = if (cfg.loudnessEnabled) {
            val base = if (wet != Double.NEGATIVE_INFINITY) wet else dry
            if (base == Double.NEGATIVE_INFINITY) return
            (cfg.loudnessTargetLufs - base).toDouble().coerceIn(-12.0, 6.0)
        } else {
            // 电平匹配：抵消效果链引起的响度变化
            if (dry == Double.NEGATIVE_INFINITY || wet == Double.NEGATIVE_INFINITY) return
            (dry - wet).coerceIn(-6.0, 6.0)
        }
        chainProcessor.loudnessGainLinear = Math.pow(10.0, gainDb / 20.0).toFloat()
    }

    private fun startLoudnessAnalysis(path: String, cfg: AppConfig) {
        loudnessGeneration++
        val gen = loudnessGeneration
        // 响度关闭且无效果模块：无需测量（对照 python 入口早退）
        if (!cfg.loudnessEnabled && !anyFxEnabled(cfg)) {
            chainProcessor.loudnessGainLinear = 1.0f
            return
        }
        val sig = fxSignature(cfg)
        val rgMode = cfg.loudnessEnabled &&
            cfg.loudnessSource.equals("replaygain", ignoreCase = true)
        if (!rgMode) {
            // 缓存命中即时应用（对照 python 内存/磁盘缓存路径）。
            // RG 模式下 python 的次序是 tag 优先于缓存（命中即不入队），
            // 且命中时增益直接平滑过渡、不先归零——故 RG 模式跳过此快路径，
            // 由测量线程内按 python 次序执行 tag→缓存→测量
            loudnessCache.get(path, sig)?.let { (dry, wet) ->
                applyLoudnessResult(dry, wet, cfg)
                return
            }
            // 未命中：增益归零起步（对照 python 无缓存路径的初始状态）
            chainProcessor.loudnessGainLinear = 1.0f
        }
        synchronized(measurementLock) {
            val cfgCopy = cfg.copy()
            val t = Thread({
                // RG 模式：tag 优先（对照 python _apply_replaygain_tag）——
                // 命中则直接定增益不入队测量（不先归零，斜坡从上一曲增益
                // 平滑过渡到 tag 增益，与 python"无收敛滞后"语义一致）；
                // 未命中回退下方"缓存→整曲测量"路径
                if (rgMode) {
                    val rgDb = ReplayGainReader.readTrackGain(context, path)
                    if (rgDb != null) {
                        if (gen == loudnessGeneration && currentTrack?.path == path) {
                            // 对照 python：gain = clip(tag + (target - ref), ±24dB)，
                            // 钳位比测量模式宽——tag 无测量误差叠加
                            val offset = cfgCopy.loudnessTargetLufs - cfgCopy.rgReferenceLufs
                            val gainDb = (rgDb + offset).coerceIn(-24.0, 24.0)
                            chainProcessor.loudnessGainLinear =
                                Math.pow(10.0, gainDb / 20.0).toFloat()
                        }
                        return@Thread
                    }
                    // tag 缺失：回退缓存/测量（对照 python 回退分析语义）
                    val cached = loudnessCache.get(path, sig)
                    if (cached != null) {
                        if (gen == loudnessGeneration && currentTrack?.path == path) {
                            applyLoudnessResult(cached.first, cached.second, cfgCopy)
                        }
                        return@Thread
                    }
                    chainProcessor.loudnessGainLinear = 1.0f
                }
                // 效果链离线副本：采样率需按文件实际值，故用工厂回调——
                // LoudnessMeasurement 在解码头几帧确定采样率后回调构建
                var offlineFx: OfflineFxChain? = null
                var fxBuilt = false
                val fx = LoudnessMeasurement.FxProcess { buf, frames ->
                    // 采样率经由声道数无关——fx 构建依赖 fs，此处用测量采样率
                    //（由 measureDual 的 fxSampleRateProvider 机制传入，见下方实现）
                    offlineFx?.process(buf, frames)
                }
                val result = LoudnessMeasurement.measureDual(
                    context, path,
                    fxProcess = if (anyFxEnabled(cfgCopy)) fx else null,
                    onFormatKnown = { fs, ch ->
                        if (!fxBuilt) {
                            fxBuilt = true
                            offlineFx = OfflineFxChain.create(cfgCopy, fs, ch, irSource)
                        }
                    },
                    cancelCheck = { gen != loudnessGeneration }
                )
                if (result.dryLufs == Double.NEGATIVE_INFINITY) return@Thread
                // 无湿路（无效果模块）时 wet≡dry，补足使其可缓存（对照 python 语义）
                val wet = if (result.wetLufs == Double.NEGATIVE_INFINITY && !anyFxEnabled(cfgCopy))
                    result.dryLufs else result.wetLufs
                if (wet != Double.NEGATIVE_INFINITY) {
                    loudnessCache.put(path, sig, result.dryLufs, wet)
                    // 代数校验：快速切歌后旧测量不得覆盖新曲增益
                    if (gen == loudnessGeneration && currentTrack?.path == path) {
                        applyLoudnessResult(result.dryLufs, wet, cfgCopy)
                    }
                }
            }, "loudness-measure")
            t.isDaemon = true
            measurementThread = t
            t.start()
        }
    }

    fun applyConfig(cfg: AppConfig) {
        applyConfigInternal(cfg)
        lastCfg = cfg.copy()
        spectrum.reconfigure(
            newBars = cfg.spectrumBars,
            newFft = cfg.spectrumFftSize,
            newSmoothing = cfg.spectrumSmoothing
        )
        // 电平匹配依赖效果链构成，重新分析当前曲目（对照 python apply_dsp_config）
        currentTrack?.let { startLoudnessAnalysis(it.path, cfg) }
    }

    private fun applyConfigInternal(cfg: AppConfig) {
        volume = cfg.volume
        chainProcessor.userVolume = volume
        // EQ 参数解析对照 python app._eq_params：AutoEq 预设存在时接管
        // 频点/类型/前级，10 段滑块被旁路
        val eqSpec = com.terminalmusic.player.dsp.EqSpecResolver.resolve(cfg)
        chainProcessor.updateConfig(
            ChainAudioProcessor.ChainConfig(
                chain = cfg.dspChain.toList(),
                eqEnabled = cfg.eqEnabled,
                eqBandsDb = eqSpec.bandsDb.map { it.toFloat() },
                eqQValues = eqSpec.qValues.map { it.toFloat() },
                eqCenterHz = eqSpec.centerHz,
                eqBandTypes = eqSpec.bandTypes,
                eqPreampDb = eqSpec.preampDb,
                vbeEnabled = cfg.vbeEnabled,
                vbeGainDb = cfg.vbeGainDb.toDouble(),
                exciterEnabled = cfg.exciterEnabled,
                exciterFreqHz = cfg.exciterFreqHz.toDouble(),
                exciterMix = cfg.exciterMix.toDouble(),
                widenerEnabled = cfg.widenerEnabled,
                widenerWidth = cfg.widenerWidth.toDouble(),
                widenerHpFreqHz = cfg.widenerHpFreqHz.toDouble(),
                widenerRoomMix = cfg.widenerRoomMix.toDouble(),
                limiterEnabled = cfg.limiterEnabled,
                limiterThresholdDb = cfg.limiterThresholdDb.toDouble(),
                limiterReleaseMs = cfg.limiterReleaseMs.toDouble(),
                loudnessEnabled = cfg.loudnessEnabled,
                ext = ExtFxParams.from(cfg)
            )
        )
    }

    private fun humanError(error: PlaybackException): String = when (error.errorCode) {
        PlaybackException.ERROR_CODE_IO_FILE_NOT_FOUND,
        PlaybackException.ERROR_CODE_IO_READ_POSITION_OUT_OF_RANGE -> "文件不存在或无法读取"
        PlaybackException.ERROR_CODE_PARSING_CONTAINER_UNSUPPORTED,
        PlaybackException.ERROR_CODE_PARSING_CONTAINER_MALFORMED -> "音频格式不受支持或文件损坏"
        PlaybackException.ERROR_CODE_DECODER_INIT_FAILED,
        PlaybackException.ERROR_CODE_DECODING_FAILED -> "解码失败（设备 codec 异常）"
        PlaybackException.ERROR_CODE_IO_NO_PERMISSION -> "无权限读取该文件"
        else -> "播放失败 (${error.errorCodeName})"
    }

    fun play() {
        onPlayerThread {
            player.play()
            // 通知必须在 player 命令之后：state 是现算的，先读会拿到旧状态
            onStateChanged?.invoke(currentState())
        }
    }

    fun pause() {
        onPlayerThread {
            player.pause()
            onStateChanged?.invoke(currentState())
        }
        spectrum.silenceDecay()
    }

    fun togglePlayPause() {
        if (!prepared) return
        if (state == PlayerState.PLAYING) pause() else play()
    }

    fun seekTo(ms: Int) {
        if (!prepared) return
        onPlayerThread {
            try {
                player.seekTo(ms.coerceAtLeast(0).toLong())
            } catch (_: Exception) {
            }
        }
    }

    fun skip(msDelta: Int) {
        if (!prepared) return
        val pos = positionMs() + msDelta
        seekTo(pos.coerceIn(0, durationMs().coerceAtLeast(0)))
    }

    fun stop() {
        onPlayerThread {
            try {
                player.stop()
            } catch (_: Exception) {
            }
        }
        prepared = false
        onStateChanged?.invoke(PlayerState.STOPPED)
    }

    fun release() {
        onPlayerThread {
            try {
                player.release()
            } catch (_: Exception) {
            }
        }
        currentTrack = null
    }

    /** 旧版录音权限频谱采集的兼容入口：v2 频谱走 DSP 链尾 PCM，无需权限，此方法为空操作 */
    fun refreshVisualizer() {
        // no-op：频谱数据来自 VolumeSoftClipProcessor 的 PCM tap
    }
}
