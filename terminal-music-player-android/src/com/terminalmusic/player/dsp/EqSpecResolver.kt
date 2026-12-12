package com.terminalmusic.player.dsp

import com.terminalmusic.player.model.AppConfig

/**
 * EQ 参数解析 —— 对照 mp/app.py 的 _eq_params 语义：
 * AutoEq 预设存在时由预设接管频点/类型/前级（10 段滑块被旁路），
 * 否则走默认 10 段 peaking 路径。
 *
 * 播放链（ChainAudioProcessor）与离线测量链（OfflineFxChain）必须经同一
 * 入口解析，保证干湿测量口径与实听一致。
 */
object EqSpecResolver {

    data class Spec(
        val bandsDb: List<Double>,
        val qValues: List<Double>,
        val centerHz: List<Double>?,   // null = 默认 10 段表
        val bandTypes: List<String>?,  // null = 全 peaking
        val preampDb: Double
    )

    /** 序列化格式 "freq,gain,q,type;freq,gain,q,type;..." 的解码（与配置存储对应） */
    fun decodeBands(serialized: String): List<AutoEqParser.Band> {
        if (serialized.isBlank()) return emptyList()
        val out = mutableListOf<AutoEqParser.Band>()
        for (part in serialized.split(";")) {
            val fields = part.split(",")
            if (fields.size != 4) continue
            val freq = fields[0].toDoubleOrNull() ?: continue
            val gain = fields[1].toDoubleOrNull() ?: continue
            val q = fields[2].toDoubleOrNull() ?: continue
            val type = fields[3]
            out.add(AutoEqParser.Band(freq, gain, q, type))
        }
        return out
    }

    fun encodeBands(bands: List<AutoEqParser.Band>): String =
        bands.joinToString(";") { "${it.freq},${it.gainDb},${it.q},${it.type}" }

    fun resolve(cfg: AppConfig): Spec {
        val autoeq = decodeBands(cfg.eqAutoEqBands)
        if (autoeq.isNotEmpty()) {
            return Spec(
                bandsDb = autoeq.map { it.gainDb },
                qValues = autoeq.map { it.q },
                centerHz = autoeq.map { it.freq },
                bandTypes = autoeq.map { it.type },
                preampDb = cfg.eqAutoEqPreampDb.toDouble()
            )
        }
        return Spec(
            bandsDb = cfg.eqBandsDb.map { it.toDouble() },
            qValues = cfg.eqQValues.map { it.toDouble() },
            centerHz = null,
            bandTypes = null,
            preampDb = cfg.eqPreampDb.toDouble()
        )
    }
}
