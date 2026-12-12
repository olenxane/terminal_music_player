package com.terminalmusic.player.audio

import android.content.Context
import org.json.JSONObject
import java.io.File

/**
 * 响度测量结果缓存（对照 mp/loudness_cache.py 的简化版）。
 *
 * key = path|sig（效果链签名）；存 dry/wet 原始 LUFS，增益由播放侧
 * 按当前配置现算（与 Python 同语义——target_lufs 不入 key）。
 * 文件级 JSON，写盘用临时文件改名（对齐 AtomicFile 的语义防写坏）。
 */
class LoudnessCache(context: Context) {

    private val file = File(context.filesDir, "loudness_cache.json")
    private val data = HashMap<String, Pair<Double, Double>>()
    private var loaded = false

    @Synchronized
    private fun ensureLoaded() {
        if (loaded) return
        loaded = true
        try {
            if (!file.exists()) return
            val json = JSONObject(file.readText())
            for (key in json.keys()) {
                val arr = json.getJSONArray(key)
                data[key] = arr.getDouble(0) to arr.getDouble(1)
            }
        } catch (_: Exception) {
        }
    }

    @Synchronized
    fun get(path: String, sig: String): Pair<Double, Double>? {
        ensureLoaded()
        return data["$path|$sig"]
    }

    @Synchronized
    fun put(path: String, sig: String, dry: Double, wet: Double) {
        if (dry == Double.NEGATIVE_INFINITY || wet == Double.NEGATIVE_INFINITY) return
        ensureLoaded()
        data["$path|$sig"] = dry to wet
        save()
    }

    private fun save() {
        try {
            val json = JSONObject()
            for ((k, v) in data) {
                json.put(k, org.json.JSONArray().put(v.first).put(v.second))
            }
            val tmp = File(file.parent, file.name + ".tmp")
            tmp.writeText(json.toString())
            if (!tmp.renameTo(file)) {
                file.delete()
                tmp.renameTo(file)
            }
        } catch (_: Exception) {
        }
    }

    /** 效果链签名（对照 python _fx_signature 的要素：链构成/各模块参数/EQ/重采样） */
    companion object {
        fun signature(
            chain: List<String>, eqEnabled: Boolean, eqBands: List<Float>,
            vbeEnabled: Boolean, vbeGain: Float,
            exciterEnabled: Boolean, exciterFreq: Float, exciterMix: Float,
            widenerEnabled: Boolean, widenerWidth: Float, widenerHp: Float, widenerRoom: Float,
            limiterEnabled: Boolean, limiterThr: Float, limiterRel: Float,
            // P0-3 扩展模块签名段（ExtFxParams.signature()）：任一参数变化即换 key，
            // 避免热重载后命中旧链路测得的过期 wet 响度
            extSignature: String = ""
        ): String {
            return buildString {
                append(chain.joinToString(","))
                append("|eq=${if (eqEnabled) 1 else 0}:${eqBands.joinToString(",")}")
                append("|vbe=${if (vbeEnabled) 1 else 0}:$vbeGain")
                append("|exc=${if (exciterEnabled) 1 else 0}:$exciterFreq:$exciterMix")
                append("|wid=${if (widenerEnabled) 1 else 0}:$widenerWidth:$widenerHp:$widenerRoom")
                append("|lim=${if (limiterEnabled) 1 else 0}:$limiterThr:$limiterRel")
                append(extSignature)
            }
        }
    }
}
