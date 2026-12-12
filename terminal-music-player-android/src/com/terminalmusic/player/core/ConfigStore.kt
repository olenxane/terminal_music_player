package com.terminalmusic.player.core

import android.content.Context
import android.content.SharedPreferences
import com.terminalmusic.player.model.AppConfig
import com.terminalmusic.player.model.PlayMode
import org.json.JSONObject

/** SharedPreferences 配置仓库，对齐原 config.yaml + configure_gui.py 全部字段 */
class ConfigStore(context: Context) {
    private val prefs: SharedPreferences =
        context.applicationContext.getSharedPreferences("terminal_music_cfg", Context.MODE_PRIVATE)

    fun load(): AppConfig {
        val cfg = AppConfig()
        cfg.musicDirs = prefs.getStringSet("music_dirs", emptySet())
            ?.toMutableList()?.toMutableList() ?: mutableListOf()
        // SharedPreferences StringSet 无序，改用 JSON 数组保序
        val dirsJson = prefs.getString("music_dirs_json", null)
        if (!dirsJson.isNullOrBlank()) {
            try {
                val arr = org.json.JSONArray(dirsJson)
                val list = ArrayList<String>()
                for (i in 0 until arr.length()) {
                    val v = arr.optString(i)
                    if (v.isNotBlank()) list.add(v)
                }
                if (list.isNotEmpty()) cfg.musicDirs = list
            } catch (_: Exception) {
            }
        }
        cfg.lyricsDir = prefs.getString("lyrics_dir", "") ?: ""
        cfg.themeKey = prefs.getString("theme", "mint_soda") ?: "mint_soda"
        cfg.lyricsFuzzy = prefs.getBoolean("lyrics_fuzzy", true)
        cfg.lyricsFuzzyThreshold = prefs.getFloat("lyrics_fuzzy_threshold", 0.55f)
        cfg.lyricsOffsetMs = prefs.getInt("lyrics_offset_ms", 0)
        cfg.lyricsContextLines = prefs.getInt("lyrics_context_lines", 1)
        cfg.spectrumEnabled = prefs.getBoolean("spectrum_enabled", true)
        cfg.spectrumBars = prefs.getInt("spectrum_bars", 48)
        cfg.spectrumFftSize = prefs.getInt("spectrum_fft", 1024)
        cfg.spectrumHeight = prefs.getInt("spectrum_height", 4)
        cfg.spectrumHeightScale = prefs.getFloat("spectrum_height_scale", 1.2f)
        cfg.spectrumSmoothing = prefs.getFloat("spectrum_smoothing", 0.6f)
        cfg.spectrumZhanweiChar = prefs.getString("spectrum_zhanwei", " ") ?: " "
        cfg.volume = prefs.getFloat("volume", 0.8f)
        cfg.playMode = PlayMode.fromName(prefs.getString("playlist_mode", "shuffle"))
        cfg.uiFps = prefs.getInt("ui_fps", 24)
        cfg.uiWidth = prefs.getInt("ui_width", 50)
        cfg.marqueeEnabled = prefs.getBoolean("marquee_enabled", true)
        cfg.marqueeHoldSecs = prefs.getFloat("marquee_hold", 5f)
        cfg.marqueeStepInterval = prefs.getFloat("marquee_step", 0.3f)
        cfg.marqueeGapCols = prefs.getInt("marquee_gap", 4)
        cfg.eqEnabled = prefs.getBoolean("eq_enabled", true)
        cfg.eqPreset = prefs.getString("eq_preset", "custom") ?: "custom"
        cfg.eqBandsDb = loadFloatList("eq_bands", List(10) { 0f }, requiredSize = 10)
        cfg.eqQValues = loadFloatList(
            "eq_q", listOf(1f, 1f, 1f, 1f, 2.5f, 1f, 1f, 1f, 4f, 1f), requiredSize = 10
        )
        cfg.eqCustomPresets = loadPresetMap()
        cfg.eqAutoEqFile = prefs.getString("eq_autoeq_file", "") ?: ""
        cfg.eqAutoEqBands = prefs.getString("eq_autoeq_bands", "") ?: ""
        cfg.eqAutoEqPreampDb = prefs.getFloat("eq_autoeq_preamp", 0f)
        cfg.eqPreampDb = prefs.getFloat("eq_preamp", 0f)
        // 链：存档恰为升级前的旧默认链时迁移到 Windows 同款 13 级默认链
        // （扩展模块默认全关，迁移后行为不变）；用户自定义的链原样保留
        val storedChain = loadStringList("dsp_chain", com.terminalmusic.player.dsp.ExtFxParams.DEFAULT_CHAIN)
        cfg.dspChain = if (storedChain == com.terminalmusic.player.dsp.ExtFxParams.LEGACY_CHAIN)
            com.terminalmusic.player.dsp.ExtFxParams.DEFAULT_CHAIN.toMutableList()
        else storedChain
        cfg.convolverEnabled = prefs.getBoolean("cv_enabled", false)
        cfg.convolverIrPath = prefs.getString("cv_ir_path", "") ?: ""
        cfg.convolverMix = prefs.getFloat("cv_mix", 1f)
        cfg.convolverGainDb = prefs.getFloat("cv_gain", 0f)
        cfg.convolverAutoNormalize = prefs.getBoolean("cv_auto_norm", true)
        cfg.convolverBlockSize = prefs.getInt("cv_block", 1024)
        cfg.sbrEnabled = prefs.getBoolean("sbr_enabled", false)
        cfg.sbrMix = prefs.getFloat("sbr_mix", 0.25f)
        cfg.sbrAutoDetect = prefs.getBoolean("sbr_auto", true)
        cfg.sbrManualCutoffHz = prefs.getFloat("sbr_cutoff", 15500f)
        cfg.dynEqEnabled = prefs.getBoolean("deq_enabled", false)
        cfg.dynEqDeessFreqHz = prefs.getFloat("deq_freq", 6500f)
        cfg.dynEqDeessThresholdDb = prefs.getFloat("deq_thresh", -24f)
        cfg.dynEqDeessMaxCutDb = prefs.getFloat("deq_maxcut", 6f)
        cfg.dynEqBassPunchDb = prefs.getFloat("deq_punch", 0f)
        cfg.transientEnabled = prefs.getBoolean("trn_enabled", false)
        cfg.transientAttackDb = prefs.getFloat("trn_attack", 1.5f)
        cfg.transientSustainDb = prefs.getFloat("trn_sustain", 0f)
        cfg.multibandEnabled = prefs.getBoolean("mb_enabled", false)
        cfg.multibandPreset = prefs.getString("mb_preset", "master_hd") ?: "master_hd"
        cfg.multibandLowHz = prefs.getFloat("mb_low", 180f)
        cfg.multibandHighHz = prefs.getFloat("mb_high", 3500f)
        cfg.multibandMix = prefs.getFloat("mb_mix", 1f)
        cfg.crossfeedEnabled = prefs.getBoolean("cf_enabled", false)
        cfg.crossfeedFcutHz = prefs.getFloat("cf_fcut", 700f)
        cfg.crossfeedFeedDb = prefs.getFloat("cf_feed", 4.5f)
        cfg.crossfeedItdMs = prefs.getFloat("cf_itd", 0.25f)
        cfg.adaptiveEnabled = prefs.getBoolean("al_enabled", false)
        cfg.adaptiveRefVolume = prefs.getFloat("al_ref", 0.85f)
        cfg.adaptiveMaxBassDb = prefs.getFloat("al_bass", 7.5f)
        cfg.adaptiveMaxTrebleDb = prefs.getFloat("al_treble", 3f)
        cfg.loudnessEnabled = prefs.getBoolean("loudness_enabled", false)
        cfg.loudnessTargetLufs = prefs.getFloat("loudness_target", -16f)
        cfg.loudnessSource = prefs.getString("loudness_source", "analysis") ?: "analysis"
        cfg.rgReferenceLufs = prefs.getFloat("rg_reference_lufs", -18f)
        cfg.vbeEnabled = prefs.getBoolean("vbe_enabled", true)
        cfg.vbeGainDb = prefs.getFloat("vbe_gain", -3f)
        cfg.limiterEnabled = prefs.getBoolean("limiter_enabled", true)
        cfg.limiterThresholdDb = prefs.getFloat("limiter_threshold", -0.5f)
        cfg.limiterReleaseMs = prefs.getFloat("limiter_release", 150f)
        cfg.exciterEnabled = prefs.getBoolean("exciter_enabled", true)
        cfg.exciterFreqHz = prefs.getFloat("exciter_freq", 3500f)
        cfg.exciterMix = prefs.getFloat("exciter_mix", 0.15f)
        cfg.widenerEnabled = prefs.getBoolean("widener_enabled", true)
        cfg.widenerWidth = prefs.getFloat("widener_width", 1.3f)
        cfg.widenerHpFreqHz = prefs.getFloat("widener_hp", 250f)
        cfg.widenerRoomMix = prefs.getFloat("widener_room", 0f)
        cfg.qqQuality = prefs.getInt("qq_quality", 320)
        cfg.wyQuality = prefs.getString("wy_quality", "exhigh") ?: "exhigh"
        cfg.biQuality = prefs.getInt("bi_quality", 320)
        cfg.downloadDir = prefs.getString("download_dir", "download_musics") ?: "download_musics"
        cfg.syncEnabled = prefs.getBoolean("sync_enabled", false)
        cfg.syncPort = prefs.getInt("sync_port", 8765)
        val kbJson = prefs.getString("keybindings_json", null)
        if (!kbJson.isNullOrBlank()) {
            try {
                val obj = JSONObject(kbJson)
                val map = mutableMapOf<String, String>()
                obj.keys().forEach { k -> map[k] = obj.optString(k) }
                if (map.isNotEmpty()) cfg.keyBindings = map
            } catch (_: Exception) {
            }
        }
        cfg.lastTrackPath = prefs.getString("last_track_path", "") ?: ""
        cfg.lastIndex = prefs.getInt("last_index", 0)
        return cfg
    }

    fun save(cfg: AppConfig) {
        val dirsArr = org.json.JSONArray()
        cfg.musicDirs.forEach { dirsArr.put(it) }
        val kb = JSONObject()
        cfg.keyBindings.forEach { (k, v) -> kb.put(k, v) }
        prefs.edit()
            .putString("music_dirs_json", dirsArr.toString())
            .putStringSet("music_dirs", cfg.musicDirs.toSet())
            .putString("lyrics_dir", cfg.lyricsDir)
            .putString("theme", cfg.themeKey)
            .putBoolean("lyrics_fuzzy", cfg.lyricsFuzzy)
            .putFloat("lyrics_fuzzy_threshold", cfg.lyricsFuzzyThreshold)
            .putInt("lyrics_offset_ms", cfg.lyricsOffsetMs)
            .putInt("lyrics_context_lines", cfg.lyricsContextLines)
            .putBoolean("spectrum_enabled", cfg.spectrumEnabled)
            .putInt("spectrum_bars", cfg.spectrumBars)
            .putInt("spectrum_fft", cfg.spectrumFftSize)
            .putInt("spectrum_height", cfg.spectrumHeight)
            .putFloat("spectrum_height_scale", cfg.spectrumHeightScale)
            .putFloat("spectrum_smoothing", cfg.spectrumSmoothing)
            .putString("spectrum_zhanwei", cfg.spectrumZhanweiChar)
            .putFloat("volume", cfg.volume)
            .putString("playlist_mode", modeName(cfg.playMode))
            .putInt("ui_fps", cfg.uiFps)
            .putInt("ui_width", cfg.uiWidth)
            .putBoolean("marquee_enabled", cfg.marqueeEnabled)
            .putFloat("marquee_hold", cfg.marqueeHoldSecs)
            .putFloat("marquee_step", cfg.marqueeStepInterval)
            .putInt("marquee_gap", cfg.marqueeGapCols)
            .putBoolean("eq_enabled", cfg.eqEnabled)
            .putString("eq_preset", cfg.eqPreset)
            .putString("eq_bands", cfg.eqBandsDb.joinToString(","))
            .putString("eq_q", cfg.eqQValues.joinToString(","))
            .putString("eq_custom_presets", savePresetMap(cfg.eqCustomPresets))
            .putString("eq_autoeq_file", cfg.eqAutoEqFile)
            .putString("eq_autoeq_bands", cfg.eqAutoEqBands)
            .putFloat("eq_autoeq_preamp", cfg.eqAutoEqPreampDb)
            .putFloat("eq_preamp", cfg.eqPreampDb)
            .putString("dsp_chain", cfg.dspChain.joinToString(","))
            .putBoolean("cv_enabled", cfg.convolverEnabled)
            .putString("cv_ir_path", cfg.convolverIrPath)
            .putFloat("cv_mix", cfg.convolverMix)
            .putFloat("cv_gain", cfg.convolverGainDb)
            .putBoolean("cv_auto_norm", cfg.convolverAutoNormalize)
            .putInt("cv_block", cfg.convolverBlockSize)
            .putBoolean("sbr_enabled", cfg.sbrEnabled)
            .putFloat("sbr_mix", cfg.sbrMix)
            .putBoolean("sbr_auto", cfg.sbrAutoDetect)
            .putFloat("sbr_cutoff", cfg.sbrManualCutoffHz)
            .putBoolean("deq_enabled", cfg.dynEqEnabled)
            .putFloat("deq_freq", cfg.dynEqDeessFreqHz)
            .putFloat("deq_thresh", cfg.dynEqDeessThresholdDb)
            .putFloat("deq_maxcut", cfg.dynEqDeessMaxCutDb)
            .putFloat("deq_punch", cfg.dynEqBassPunchDb)
            .putBoolean("trn_enabled", cfg.transientEnabled)
            .putFloat("trn_attack", cfg.transientAttackDb)
            .putFloat("trn_sustain", cfg.transientSustainDb)
            .putBoolean("mb_enabled", cfg.multibandEnabled)
            .putString("mb_preset", cfg.multibandPreset)
            .putFloat("mb_low", cfg.multibandLowHz)
            .putFloat("mb_high", cfg.multibandHighHz)
            .putFloat("mb_mix", cfg.multibandMix)
            .putBoolean("cf_enabled", cfg.crossfeedEnabled)
            .putFloat("cf_fcut", cfg.crossfeedFcutHz)
            .putFloat("cf_feed", cfg.crossfeedFeedDb)
            .putFloat("cf_itd", cfg.crossfeedItdMs)
            .putBoolean("al_enabled", cfg.adaptiveEnabled)
            .putFloat("al_ref", cfg.adaptiveRefVolume)
            .putFloat("al_bass", cfg.adaptiveMaxBassDb)
            .putFloat("al_treble", cfg.adaptiveMaxTrebleDb)
            .putBoolean("loudness_enabled", cfg.loudnessEnabled)
            .putFloat("loudness_target", cfg.loudnessTargetLufs)
            .putString("loudness_source", cfg.loudnessSource)
            .putFloat("rg_reference_lufs", cfg.rgReferenceLufs)
            .putBoolean("vbe_enabled", cfg.vbeEnabled)
            .putFloat("vbe_gain", cfg.vbeGainDb)
            .putBoolean("limiter_enabled", cfg.limiterEnabled)
            .putFloat("limiter_threshold", cfg.limiterThresholdDb)
            .putFloat("limiter_release", cfg.limiterReleaseMs)
            .putBoolean("exciter_enabled", cfg.exciterEnabled)
            .putFloat("exciter_freq", cfg.exciterFreqHz)
            .putFloat("exciter_mix", cfg.exciterMix)
            .putBoolean("widener_enabled", cfg.widenerEnabled)
            .putFloat("widener_width", cfg.widenerWidth)
            .putFloat("widener_hp", cfg.widenerHpFreqHz)
            .putFloat("widener_room", cfg.widenerRoomMix)
            .putInt("qq_quality", cfg.qqQuality)
            .putString("wy_quality", cfg.wyQuality)
            .putInt("bi_quality", cfg.biQuality)
            .putString("download_dir", cfg.downloadDir)
            .putBoolean("sync_enabled", cfg.syncEnabled)
            .putInt("sync_port", cfg.syncPort)
            .putString("keybindings_json", kb.toString())
            .putString("last_track_path", cfg.lastTrackPath)
            .putInt("last_index", cfg.lastIndex)
            .apply()
    }

    private fun modeName(m: PlayMode): String = when (m) {
        PlayMode.SHUFFLE -> "shuffle"
        PlayMode.REPEAT_ONE -> "repeat_one"
        PlayMode.REPEAT_ALL -> "repeat_all"
        else -> "sequential"
    }

    private fun loadFloatList(key: String, defaults: List<Float>, requiredSize: Int = -1): MutableList<Float> {
        val raw = prefs.getString(key, null)
        if (raw.isNullOrBlank()) return defaults.toMutableList()
        return try {
            val list = raw.split(',').map { it.trim().toFloat() }.toMutableList()
            // 设置页按 10 段下标访问，长度不符视为损坏
            if (requiredSize >= 0 && list.size != requiredSize) defaults.toMutableList() else list
        } catch (_: Exception) {
            defaults.toMutableList()
        }
    }

    private fun loadStringList(key: String, defaults: List<String>): MutableList<String> {
        val raw = prefs.getString(key, null)
        if (raw.isNullOrBlank()) return defaults.toMutableList()
        return raw.split(',').map { it.trim() }.filter { it.isNotEmpty() }.toMutableList()
    }

    private fun loadPresetMap(): MutableMap<String, MutableList<Float>> {
        val raw = prefs.getString("eq_custom_presets", null) ?: return linkedMapOf()
        return try {
            val obj = JSONObject(raw)
            val out = linkedMapOf<String, MutableList<Float>>()
            obj.keys().forEach { k ->
                val arr = obj.getJSONArray(k)
                val list = ArrayList<Float>()
                for (i in 0 until arr.length()) list.add(arr.getDouble(i).toFloat())
                out[k] = list
            }
            out
        } catch (_: Exception) {
            linkedMapOf()
        }
    }

    private fun savePresetMap(map: Map<String, List<Float>>): String {
        val obj = JSONObject()
        map.forEach { (k, v) ->
            val arr = org.json.JSONArray()
            v.forEach { arr.put(it.toDouble()) }
            obj.put(k, arr)
        }
        return obj.toString()
    }
}
