package com.terminalmusic.player.core

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Locale

/**
 * 播放统计（移植自 mp/stats.py）：收听超过 30 秒才计入。
 * 数据按天存于 filesDir/stats.json。
 */
class StatsTracker(private val dataPath: String) {

    companion object {
        private const val FLUSH_INTERVAL_MS = 600_000L

        fun default(context: Context): StatsTracker {
            val f = File(context.filesDir, "stats.json")
            return StatsTracker(f.absolutePath)
        }
    }

    private var data: JSONObject = JSONObject()
    private var dirty = false
    private var lastFlush = 0L

    init {
        load()
    }

    private fun load() {
        val f = File(dataPath)
        try {
            val bytes = AtomicFile(f).readOrNull()
            if (bytes != null) {
                data = JSONObject(String(bytes, Charsets.UTF_8))
                if (!data.has("days")) data = JSONObject()
            }
        } catch (_: Exception) {
            // 损坏文件改名保留，避免下次 flush 把历史记录覆盖掉
            try { f.renameTo(File("$dataPath.corrupt-${System.currentTimeMillis()}")) } catch (_: Exception) {}
            data = JSONObject()
        }
        if (!data.has("days")) {
            data = JSONObject()
            data.put("_version", 2)
            data.put("days", JSONObject())
        }
    }

    private fun todayKey(): String =
        SimpleDateFormat("yyyy-MM-dd", Locale.US).format(Calendar.getInstance().time)

    private fun today(): JSONObject {
        val days = data.optJSONObject("days") ?: JSONObject().also { data.put("days", it) }
        val key = todayKey()
        var day = days.optJSONObject(key)
        if (day == null) {
            day = JSONObject()
            day.put("seconds", 0.0)
            day.put("songs", JSONArray())
            days.put(key, day)
        }
        return day
    }

    fun recordSong(title: String, artist: String?, platform: String = "local") {
        val today = today()
        val songs = today.optJSONArray("songs") ?: JSONArray()
        val item = JSONObject()
        item.put("t", title)
        item.put("a", artist ?: "")
        item.put("ts", SimpleDateFormat("HH:mm", Locale.US).format(Calendar.getInstance().time))
        item.put("p", platform)
        songs.put(item)
        today.put("songs", songs)
        dirty = true
    }

    fun addSeconds(seconds: Double) {
        if (seconds <= 0) return
        val today = today()
        today.put("seconds", today.optDouble("seconds", 0.0) + seconds)
        dirty = true
    }

    fun flush(force: Boolean = false) {
        val now = System.currentTimeMillis()
        if (!dirty) return
        if (!force && now - lastFlush < FLUSH_INTERVAL_MS) return
        try {
            AtomicFile(File(dataPath)).write(data.toString(2).toByteArray(Charsets.UTF_8))
            dirty = false
            lastFlush = now
        } catch (_: Exception) {
        }
    }

    fun todaySummary(): String {
        val today = today()
        val sec = today.optDouble("seconds", 0.0).toInt()
        val songs = today.optJSONArray("songs")?.length() ?: 0
        val h = sec / 3600
        val m = (sec % 3600) / 60
        return "今日听歌 ${h}h${m}m · $songs 首"
    }

    /** 最近播放列表（最新在前），最多 n 条，格式 "[时间] 标题 - 艺人" */
    fun recentSongs(n: Int): List<String> {
        val days = data.optJSONObject("days") ?: return emptyList()
        val out = ArrayList<String>()
        // 按日期降序、歌单尾部优先
        val keys = days.keys().asSequence().toList().sortedDescending()
        for (k in keys) {
            val songs = days.optJSONObject(k)?.optJSONArray("songs") ?: continue
            for (i in songs.length() - 1 downTo 0) {
                val s = songs.optJSONObject(i) ?: continue
                val t = s.optString("t", "")
                val a = s.optString("a", "")
                val ts = s.optString("ts", "")
                if (t.isBlank()) continue
                val artist = if (a.isBlank() || a == "<unknown>") "未知艺人" else a
                out.add("[$ts] $t - $artist")
                if (out.size >= n) return out
            }
        }
        return out
    }
}
