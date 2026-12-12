package com.terminalmusic.player.audio

import com.terminalmusic.player.dsp.Equalizer
import com.terminalmusic.player.dsp.Exciter
import com.terminalmusic.player.dsp.ExtFxModules
import com.terminalmusic.player.dsp.ExtFxParams
import com.terminalmusic.player.dsp.IrSource
import com.terminalmusic.player.dsp.SoftLimiter
import com.terminalmusic.player.dsp.StereoWidener
import com.terminalmusic.player.dsp.VirtualBassEnhancer
import com.terminalmusic.player.model.AppConfig

/**
 * 效果链离线副本 —— 对照 mp/player.py 的 _make_offline_fx。
 *
 * 用于响度分析的湿路测量：独立于播放链的 fresh 实例（状态隔离）。
 * 模块滤波器系数依赖采样率，而离线测量按文件实际采样率进行——
 * 因此采用"首次使用时按指定采样率构建"的工厂模式（测量启动时
 * 已知源率，由 LoudnessMeasurement 驱动方传入）。
 *
 * 不含响度补偿本身（与 python 一致：湿路测的是"过效果链"的信号）。
 * 扩展模块（P0-3）经与播放链同一个 [ExtFxModules] 构建，保证干湿口径等于实听。
 */
class OfflineFxChain private constructor(
    private val cfg: AppConfig,
    private val fs: Int,
    private val channels: Int,
    irSource: IrSource?
) {
    private val eq: Equalizer?
    private val vbe: VirtualBassEnhancer?
    private val exciter: Exciter?
    private val widener: StereoWidener?
    private val limiter: SoftLimiter?
    private val ext: ExtFxModules

    init {
        val chain = cfg.dspChain
        // 与播放链同一解析入口（AutoEq 接管语义一致——干湿测量口径必须等于实听）
        val eqSpec = com.terminalmusic.player.dsp.EqSpecResolver.resolve(cfg)
        eq = if ("eq" in chain && cfg.eqEnabled) Equalizer(
            fs = fs,
            bandsDb = eqSpec.bandsDb.map { it.toFloat() },
            qValues = eqSpec.qValues.map { it.toFloat() },
            channels = channels,
            centerHz = eqSpec.centerHz, bandTypes = eqSpec.bandTypes,
            preampDb = eqSpec.preampDb
        ) else null
        vbe = if ("vbe" in chain && cfg.vbeEnabled) VirtualBassEnhancer(
            fs = fs, channels = channels, gainDb = cfg.vbeGainDb.toDouble()
        ) else null
        exciter = if ("exciter" in chain && cfg.exciterEnabled) Exciter(
            fs = fs, channels = channels,
            freqHz = cfg.exciterFreqHz.toDouble(), mix = cfg.exciterMix.toDouble()
        ) else null
        widener = if ("widener" in chain && cfg.widenerEnabled) StereoWidener(
            fs = fs, channels = channels, width = cfg.widenerWidth.toDouble(),
            hpFreqHz = cfg.widenerHpFreqHz.toDouble(), roomMix = cfg.widenerRoomMix.toDouble()
        ) else null
        limiter = if ("limiter" in chain && cfg.limiterEnabled) SoftLimiter(
            fs = fs, channels = channels,
            thresholdDb = cfg.limiterThresholdDb.toDouble(),
            releaseMs = cfg.limiterReleaseMs.toDouble()
        ) else null
        ext = ExtFxModules(ExtFxParams.from(cfg), chain, fs, channels, irSource)
    }

    /** 按配置链顺序处理（对照 python fx_process 闭包内的顺序执行） */
    fun process(buf: FloatArray, frames: Int) {
        for (name in cfg.dspChain) {
            when (name) {
                "eq" -> eq?.processInPlace(buf, frames)
                "vbe" -> vbe?.processInPlace(buf, frames)
                "exciter" -> exciter?.processInPlace(buf, frames)
                "widener" -> widener?.processInPlace(buf, frames)
                // 等响度补偿的音量：对照 python _make_offline_fx，离线链用当前用户音量
                "convolver", "sbr", "dynamic_eq", "transient", "multiband",
                "crossfeed", "adaptive_loudness" ->
                    ext.process(name, buf, frames, cfg.volume.toDouble())
                "limiter" -> limiter?.processInPlace(buf, frames)
                // loudness 不参与湿路测量（对照 python）
            }
        }
    }

    companion object {
        /** 按文件实际采样率构建离线副本；无启用效果模块时返回 null */
        fun create(cfg: AppConfig, fs: Int, channels: Int, irSource: IrSource? = null): OfflineFxChain? {
            val chain = cfg.dspChain
            val any = ("eq" in chain && cfg.eqEnabled) ||
                ("vbe" in chain && cfg.vbeEnabled) ||
                ("exciter" in chain && cfg.exciterEnabled) ||
                ("widener" in chain && cfg.widenerEnabled) ||
                ("limiter" in chain && cfg.limiterEnabled) ||
                anyExtEnabled(cfg)
            return if (any) OfflineFxChain(cfg, fs, channels, irSource) else null
        }

        /** 扩展模块是否有任一在链中且启用（卷积器还需配置了 IR 路径，对照 python 构造条件） */
        fun anyExtEnabled(cfg: AppConfig): Boolean {
            val chain = cfg.dspChain
            return ("convolver" in chain && cfg.convolverEnabled && cfg.convolverIrPath.isNotBlank()) ||
                ("sbr" in chain && cfg.sbrEnabled) ||
                ("dynamic_eq" in chain && cfg.dynEqEnabled) ||
                ("transient" in chain && cfg.transientEnabled) ||
                ("multiband" in chain && cfg.multibandEnabled) ||
                ("crossfeed" in chain && cfg.crossfeedEnabled) ||
                ("adaptive_loudness" in chain && cfg.adaptiveEnabled)
        }
    }
}
