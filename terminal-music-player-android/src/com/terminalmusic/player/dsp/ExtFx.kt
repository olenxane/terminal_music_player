package com.terminalmusic.player.dsp

import com.terminalmusic.player.model.AppConfig

/**
 * 链内"扩展模块"参数（P0-3 对齐 Windows 链新增的 7 个模块）：
 * convolver / sbr / dynamic_eq / transient / multiband / crossfeed / adaptive_loudness。
 *
 * 不可变快照，供播放链（ChainAudioProcessor）与离线响度测量链（OfflineFxChain）
 * 共用——两条链必须用同一份参数、同一套构建逻辑，否则干湿测量口径与实听不一致。
 * 默认值与 mp/config.py 各 *Config dataclass 一致（全部默认关闭）。
 */
data class ExtFxParams(
    val convolverEnabled: Boolean = false,
    val convolverIrPath: String = "",
    val convolverMix: Double = 1.0,
    val convolverGainDb: Double = 0.0,
    val convolverAutoNormalize: Boolean = true,
    val convolverBlockSize: Int = 1024,

    val sbrEnabled: Boolean = false,
    val sbrMix: Double = 0.25,
    val sbrAutoDetect: Boolean = true,
    val sbrManualCutoffHz: Double = 15500.0,

    val dynEqEnabled: Boolean = false,
    val dynEqDeessFreqHz: Double = 6500.0,
    val dynEqDeessThresholdDb: Double = -24.0,
    val dynEqDeessMaxCutDb: Double = 6.0,
    val dynEqBassPunchDb: Double = 0.0,

    val transientEnabled: Boolean = false,
    val transientAttackDb: Double = 1.5,
    val transientSustainDb: Double = 0.0,

    val multibandEnabled: Boolean = false,
    val multibandPreset: String = "master_hd",
    val multibandLowHz: Double = 180.0,
    val multibandHighHz: Double = 3500.0,
    val multibandMix: Double = 1.0,

    val crossfeedEnabled: Boolean = false,
    val crossfeedFcutHz: Double = 700.0,
    val crossfeedFeedDb: Double = 4.5,
    val crossfeedItdMs: Double = 0.25,

    val adaptiveEnabled: Boolean = false,
    val adaptiveRefVolume: Double = 0.85,
    val adaptiveMaxBassDb: Double = 7.5,
    val adaptiveMaxTrebleDb: Double = 3.0
) {
    /** 影响湿路响度的全部要素，拼进响度缓存 key（对照 python _fx_signature 的 mb/cv/cf/al 段） */
    fun signature(): String = buildString {
        fun b(v: Boolean) = if (v) 1 else 0
        append("|cv=${b(convolverEnabled)}:$convolverIrPath:$convolverMix:$convolverGainDb:${b(convolverAutoNormalize)}:$convolverBlockSize")
        append("|sbr=${b(sbrEnabled)}:$sbrMix:${b(sbrAutoDetect)}:$sbrManualCutoffHz")
        append("|deq=${b(dynEqEnabled)}:$dynEqDeessFreqHz:$dynEqDeessThresholdDb:$dynEqDeessMaxCutDb:$dynEqBassPunchDb")
        append("|trn=${b(transientEnabled)}:$transientAttackDb:$transientSustainDb")
        append("|mb=${b(multibandEnabled)}:$multibandPreset:$multibandLowHz:$multibandHighHz:$multibandMix")
        append("|cf=${b(crossfeedEnabled)}:$crossfeedFcutHz:$crossfeedFeedDb:$crossfeedItdMs")
        append("|al=${b(adaptiveEnabled)}:$adaptiveRefVolume:$adaptiveMaxBassDb:$adaptiveMaxTrebleDb")
    }

    companion object {
        /** 扩展模块名集合（chain 中出现这些名字才有处理） */
        val NAMES = setOf(
            "convolver", "sbr", "dynamic_eq", "transient",
            "multiband", "crossfeed", "adaptive_loudness"
        )

        /** Windows 链默认顺序（mp/config.py DEFAULT_DSP_CHAIN） */
        val DEFAULT_CHAIN = listOf(
            "loudness", "eq", "convolver", "vbe", "exciter", "sbr",
            "dynamic_eq", "transient", "multiband", "widener", "crossfeed",
            "adaptive_loudness", "limiter"
        )

        /** 升级前 Android 的默认链：存档里恰为它时迁移到新默认，用户自定义链不动 */
        val LEGACY_CHAIN = listOf("eq", "vbe", "exciter", "widener", "loudness", "limiter")

        fun from(cfg: AppConfig) = ExtFxParams(
            convolverEnabled = cfg.convolverEnabled,
            convolverIrPath = cfg.convolverIrPath,
            convolverMix = cfg.convolverMix.toDouble().coerceIn(0.0, 1.0),
            convolverGainDb = cfg.convolverGainDb.toDouble().coerceIn(-24.0, 24.0),
            convolverAutoNormalize = cfg.convolverAutoNormalize,
            convolverBlockSize = cfg.convolverBlockSize.coerceAtLeast(64),
            sbrEnabled = cfg.sbrEnabled,
            sbrMix = cfg.sbrMix.toDouble().coerceIn(0.0, 0.6),
            sbrAutoDetect = cfg.sbrAutoDetect,
            sbrManualCutoffHz = cfg.sbrManualCutoffHz.toDouble().coerceIn(10000.0, 18500.0),
            dynEqEnabled = cfg.dynEqEnabled,
            dynEqDeessFreqHz = cfg.dynEqDeessFreqHz.toDouble().coerceIn(3500.0, 10000.0),
            dynEqDeessThresholdDb = cfg.dynEqDeessThresholdDb.toDouble().coerceIn(-48.0, -6.0),
            dynEqDeessMaxCutDb = cfg.dynEqDeessMaxCutDb.toDouble().coerceIn(0.0, 12.0),
            dynEqBassPunchDb = cfg.dynEqBassPunchDb.toDouble().coerceIn(0.0, 4.0),
            transientEnabled = cfg.transientEnabled,
            transientAttackDb = cfg.transientAttackDb.toDouble().coerceIn(-6.0, 6.0),
            transientSustainDb = cfg.transientSustainDb.toDouble().coerceIn(-6.0, 6.0),
            multibandEnabled = cfg.multibandEnabled,
            multibandPreset = cfg.multibandPreset,
            multibandLowHz = cfg.multibandLowHz.toDouble().coerceIn(60.0, 500.0),
            multibandHighHz = cfg.multibandHighHz.toDouble().coerceIn(1200.0, 8000.0),
            multibandMix = cfg.multibandMix.toDouble().coerceIn(0.0, 1.0),
            crossfeedEnabled = cfg.crossfeedEnabled,
            crossfeedFcutHz = cfg.crossfeedFcutHz.toDouble().coerceIn(300.0, 2000.0),
            crossfeedFeedDb = cfg.crossfeedFeedDb.toDouble().coerceIn(1.0, 15.0),
            crossfeedItdMs = cfg.crossfeedItdMs.toDouble().coerceIn(0.0, 1.0),
            adaptiveEnabled = cfg.adaptiveEnabled,
            adaptiveRefVolume = cfg.adaptiveRefVolume.toDouble().coerceIn(0.2, 1.0),
            adaptiveMaxBassDb = cfg.adaptiveMaxBassDb.toDouble().coerceIn(0.0, 12.0),
            adaptiveMaxTrebleDb = cfg.adaptiveMaxTrebleDb.toDouble().coerceIn(0.0, 6.0)
        )
    }
}

/**
 * 扩展模块实例集合：按 (参数, 采样率, 声道数) 构建，播放链与离线测量链各持一份独立实例
 * （流式状态不可共享）。模块只在 chain 含其名字且参数启用时才构建。
 */
class ExtFxModules(
    private val p: ExtFxParams,
    chain: List<String>,
    fs: Int,
    ch: Int,
    irSource: IrSource?
) {
    val convolver: Convolver? = if ("convolver" in chain && p.convolverEnabled && p.convolverIrPath.isNotBlank()) {
        buildConvolver(fs, ch, irSource)
    } else null

    val sbr: SpectralBandReplicator? = if ("sbr" in chain && p.sbrEnabled) {
        SpectralBandReplicator(fs, ch, p.sbrMix, p.sbrAutoDetect, p.sbrManualCutoffHz)
    } else null

    val dynamicEq: DynamicEq? = if ("dynamic_eq" in chain && p.dynEqEnabled) {
        DynamicEq(fs, ch, p.dynEqDeessFreqHz, p.dynEqDeessThresholdDb, p.dynEqDeessMaxCutDb, p.dynEqBassPunchDb)
    } else null

    val transient: TransientShaper? = if ("transient" in chain && p.transientEnabled) {
        TransientShaper(fs, ch, p.transientAttackDb, p.transientSustainDb)
    } else null

    val multiband: MultibandDynamics? = if ("multiband" in chain && p.multibandEnabled) {
        MultibandDynamics(
            fs = fs, channels = ch, preset = p.multibandPreset,
            lowHz = p.multibandLowHz, highHz = p.multibandHighHz, mix = p.multibandMix
        )
    } else null

    val crossfeed: Crossfeed? = if ("crossfeed" in chain && p.crossfeedEnabled) {
        Crossfeed(fs, ch, p.crossfeedFcutHz, p.crossfeedFeedDb, p.crossfeedItdMs)
    } else null

    val adaptive: AdaptiveLoudness? = if ("adaptive_loudness" in chain && p.adaptiveEnabled) {
        AdaptiveLoudness(fs, ch, p.adaptiveRefVolume, p.adaptiveMaxBassDb, p.adaptiveMaxTrebleDb)
    } else null

    private fun buildConvolver(fs: Int, ch: Int, src: IrSource?): Convolver? {
        val ir = try { src?.load(p.convolverIrPath) } catch (_: Exception) { null } ?: return null
        return Convolver(
            fs = fs, channels = ch, mix = p.convolverMix, gainDb = p.convolverGainDb,
            autoNormalize = p.convolverAutoNormalize, blockSize = p.convolverBlockSize
        ).also { it.loadIrData(ir) }
    }

    /** 是否有任一扩展模块实际启用（决定电平匹配分析必要性） */
    fun anyActive(): Boolean =
        convolver != null || sbr != null || dynamicEq != null || transient != null ||
            multiband != null || crossfeed != null || adaptive != null

    /** 处理名为 name 的扩展模块；非扩展名/未构建返回 false。volume 供等响度补偿联动 */
    fun process(name: String, buf: FloatArray, frames: Int, volume: Double): Boolean {
        when (name) {
            "convolver" -> convolver?.takeIf { it.enabled }?.processInPlace(buf, frames)
            "sbr" -> sbr?.takeIf { it.enabled }?.processInPlace(buf, frames)
            "dynamic_eq" -> dynamicEq?.takeIf { it.enabled }?.processInPlace(buf, frames)
            "transient" -> transient?.takeIf { it.enabled }?.processInPlace(buf, frames)
            "multiband" -> multiband?.takeIf { it.enabled }?.processInPlace(buf, frames)
            "crossfeed" -> crossfeed?.takeIf { it.enabled }?.processInPlace(buf, frames)
            "adaptive_loudness" -> adaptive?.takeIf { it.enabled }?.let {
                it.setVolume(volume)
                it.processInPlace(buf, frames)
            }
            else -> return false
        }
        return true
    }

    fun reset() {
        convolver?.reset()
        sbr?.reset()
        dynamicEq?.reset()
        transient?.reset()
        multiband?.reset()
        crossfeed?.reset()
        adaptive?.reset()
    }
}
