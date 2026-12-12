package com.terminalmusic.player.dsp

/**
 * AutoEq 预设解析 —— 对照 mp/autoeq.py 的 parse_parametric_eq_text。
 *
 * 兼容 AutoEq 项目（github.com/jaakkopasanen/AutoEq）生成的 ParametricEQ.txt：
 *   Preamp: -6.1 dB
 *   Filter 1: ON PK Fc 21 Hz Gain -2.0 dB Q 0.70
 *   Filter 2: ON LSC Fc 105 Hz Gain 3.2 dB Q 0.70
 *   Filter 3: ON HP Fc 20 Hz
 *
 * 类型映射：PK→peaking、LSC→lowshelf、HSC→highshelf、HP→highpass、LP→lowpass；
 * NO/BP/AP 引擎不支持，跳过并计入 warnings（与 python 同语义）。
 */
object AutoEqParser {

    data class Band(val freq: Double, val gainDb: Double, val q: Double, val type: String)

    data class Result(val preampDb: Double, val bands: List<Band>, val warnings: List<String>)

    private val TYPE_MAP = mapOf(
        "PK" to "peaking", "LSC" to "lowshelf", "HSC" to "highshelf",
        "HP" to "highpass", "LP" to "lowpass",
        "NO" to "notch", "BP" to "bandpass", "BPQ" to "bandpass", "AP" to "allpass"
    )
    private val SKIP_TYPES = emptySet<String>()

    private val RE_PREAMP = Regex("Preamp\\s*:\\s*(-?\\d+(?:\\.\\d+)?)", RegexOption.IGNORE_CASE)
    // 对照 python _RE_FILTER：Fc/Fs 频率 + 可选 Gain/Q，单位词显式消费
    private val RE_FILTER = Regex(
        "Filter\\s*\\d+\\s*:\\s*ON\\s+([A-Za-z]+)" +
            "(?:\\s+[A-Za-z]{1,2}\\s+(-?\\d+(?:\\.\\d+)?))" +
            "(?:\\s+[A-Za-z]{1,2})?" +
            "(?:\\s+Gain\\s+(-?\\d+(?:\\.\\d+)?))?" +
            "(?:\\s+[A-Za-z]{1,2})?" +
            "(?:\\s+Q\\s+(\\d+(?:\\.\\d+)?))?",
        RegexOption.IGNORE_CASE
    )
    private val RE_FILTER_LIKE = Regex("Filter\\s*\\d+\\s*:", RegexOption.IGNORE_CASE)

    /** 解析 EAPO 文本；无有效滤波段时 bands 为空（调用方按导入失败处理） */
    fun parse(text: String): Result {
        var preamp = 0.0
        val bands = mutableListOf<Band>()
        val warnings = mutableListOf<String>()
        RE_PREAMP.find(text)?.let { m ->
            preamp = m.groupValues[1].toDoubleOrNull() ?: 0.0
        }
        for (line in text.lines()) {
            val m = RE_FILTER.find(line)
            if (m == null) {
                if (RE_FILTER_LIKE.containsMatchIn(line)) {
                    warnings.add("滤波器行无法解析，已跳过: ${line.trim()}")
                }
                continue
            }
            val typeRaw = m.groupValues[1].trim().uppercase()
            val freq = m.groupValues[2].toDoubleOrNull()
            if (freq == null) {
                warnings.add("频率无法解析，已跳过: ${line.trim()}")
                continue
            }
            if (freq <= 0) {
                warnings.add("频率非法，已跳过: ${line.trim()}")
                continue
            }
            if (typeRaw in SKIP_TYPES) {
                warnings.add("滤波器类型 $typeRaw 暂不支持，已跳过: ${line.trim()}")
                continue
            }
            val btype = TYPE_MAP[typeRaw]
            if (btype == null) {
                warnings.add("未知滤波器类型 $typeRaw，已跳过: ${line.trim()}")
                continue
            }
            var gain = m.groupValues[3].toDoubleOrNull() ?: 0.0
            var q = m.groupValues[4].toDoubleOrNull() ?: 0.707
            if (q <= 0) q = 0.707
            // 高通/低通/陷波/带通/全通固定 0dB 增益
            if (btype in setOf("highpass", "lowpass", "notch", "bandpass", "allpass")) gain = 0.0
            bands.add(Band(freq = freq, gainDb = gain, q = q, type = btype))
        }
        return Result(preamp, bands, warnings)
    }
}
