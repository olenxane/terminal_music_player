package com.terminalmusic.player.core

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/**
 * Windows 同步服务端（局域网管理端）。
 * - 图形界面：设置手机 IP / 端口，一键「拉取同步」
 * - 拉取 GET http://IP:PORT/api/sync
 * - 与本地 sync_data/ 合并：stats 按天累加曲目（去重），library 并集
 *
 * 依赖：Python 3 标准库（tkinter + urllib），无第三方包。
 */
// 本文件为 Android 侧注释文档锚点；Windows 实现见
// terminal-music-player-android/windows/sync_server.py
class SyncProtocol {
    companion object {
        const val SCHEMA = 1
        const val ENDPOINT_SYNC = "/api/sync"
        const val ENDPOINT_HEALTH = "/api/health"
    }
}

/**
 * 将 Windows 拉回的同步包与本地合并（手机侧也可用于回灌测试）。
 */
object SyncMerger {
    /**
     * 合并规则：
     * 1. stats.days[date].songs：按 (t,a,ts,p) 去重后追加，seconds 取 max（同天不双计）
     * 2. library：按 path 并集，保留标题/艺人更完整的一条
     * 3. config：仅保留作快照，不覆盖本地
     */
    fun merge(local: JSONObject, remote: JSONObject): JSONObject {
        val out = JSONObject()
        out.put("schema", SyncProtocol.SCHEMA)
        out.put("mergedAt", System.currentTimeMillis())

        // ---- stats ----
        val localDays = local.optJSONObject("stats")?.optJSONObject("days")
            ?: JSONObject()
        val remoteDays = remote.optJSONObject("stats")?.optJSONObject("days")
            ?: JSONObject()
        val daysOut = JSONObject()
        val dayKeys = HashSet<String>()
        localDays.keys().forEach { dayKeys.add(it) }
        remoteDays.keys().forEach { dayKeys.add(it) }
        for (day in dayKeys) {
            val lDay = localDays.optJSONObject(day)
            val rDay = remoteDays.optJSONObject(day)
            val songs = ArrayList<JSONObject>()
            val seen = HashSet<String>()
            fun absorb(dayObj: JSONObject?) {
                if (dayObj == null) return
                val arr = dayObj.optJSONArray("songs") ?: return
                for (i in 0 until arr.length()) {
                    val s = arr.optJSONObject(i) ?: continue
                    val key = "${s.optString("t")}|${s.optString("a")}|${s.optString("ts")}|${s.optString("p")}"
                    if (seen.add(key)) songs.add(s)
                }
            }
            absorb(lDay)
            absorb(rDay)
            val seconds = maxOf(
                lDay?.optDouble("seconds", 0.0) ?: 0.0,
                rDay?.optDouble("seconds", 0.0) ?: 0.0
            )
            val songsArr = JSONArray()
            songs.forEach { songsArr.put(it) }
            daysOut.put(day, JSONObject().apply {
                put("seconds", seconds)
                put("songs", songsArr)
            })
        }
        out.put("stats", JSONObject().apply {
            put("_version", 2)
            put("days", daysOut)
        })

        // ---- library 并集 ----
        val libMap = LinkedHashMap<String, JSONObject>()
        fun absorbLib(arr: JSONArray?) {
            if (arr == null) return
            for (i in 0 until arr.length()) {
                val t = arr.optJSONObject(i) ?: continue
                val path = t.optString("path")
                if (path.isBlank()) continue
                val old = libMap[path]
                if (old == null || t.optString("title").length > old.optString("title").length) {
                    libMap[path] = t
                }
            }
        }
        absorbLib(local.optJSONArray("library"))
        absorbLib(remote.optJSONArray("library"))
        val libArr = JSONArray()
        libMap.values.forEach { libArr.put(it) }
        out.put("library", libArr)

        out.put("sources", JSONObject().apply {
            put("localExportedAt", local.optLong("exportedAt", 0L))
            put("remoteExportedAt", remote.optLong("exportedAt", 0L))
            put("remoteDevice", remote.optString("deviceModel"))
        })
        return out
    }
}
