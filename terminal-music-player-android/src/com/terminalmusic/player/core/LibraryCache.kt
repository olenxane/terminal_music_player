package com.terminalmusic.player.core

import android.content.Context
import com.terminalmusic.player.model.Track
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * 用户目录扫描结果磁盘缓存（P1 增强）。
 *
 * 启动策略：
 *  1) 优先读缓存立即展示
 *  2) 后台异步全扫
 *  3) 扫描结果与缓存内容相同 → 不写盘
 *  4) 不同 → 采用扫描结果并覆盖缓存
 */
object LibraryCache {

    private const val CACHE_NAME = "library_cache.json"

    fun loadCache(context: Context): List<Track>? {
        return try {
            val file = File(context.filesDir, CACHE_NAME)
            if (!file.isFile) return null
            val obj = JSONObject(file.readText(Charsets.UTF_8))
            val arr = obj.optJSONArray("tracks") ?: return null
            parseTracks(arr)
        } catch (_: Exception) {
            null
        }
    }

    fun loadIfFingerprint(context: Context, fingerprint: String): List<Track>? {
        return try {
            val file = File(context.filesDir, CACHE_NAME)
            if (!file.isFile) return null
            val obj = JSONObject(file.readText(Charsets.UTF_8))
            if (obj.optString("fp") != fingerprint) return null
            val arr = obj.optJSONArray("tracks") ?: return null
            parseTracks(arr)
        } catch (_: Exception) {
            null
        }
    }

    private fun parseTracks(arr: JSONArray): List<Track> {
        val out = ArrayList<Track>(arr.length())
        for (i in 0 until arr.length()) {
            val t = arr.optJSONObject(i) ?: continue
            out.add(
                Track(
                    id = t.optLong("id"),
                    path = t.optString("path"),
                    title = t.optString("title"),
                    artist = t.optString("artist"),
                    album = t.optString("album"),
                    durationMs = t.optLong("dur"),
                    mimeType = t.optString("mime"),
                    isContentUri = t.optBoolean("content", false)
                )
            )
        }
        return out
    }

    /** 与现缓存内容是否等价（path 列表 + 标题），相同则禁止重写 */
    fun isSameAsCache(context: Context, tracks: List<Track>): Boolean {
        val cached = loadCache(context) ?: return false
        return contentEquals(cached, tracks)
    }

    fun contentEquals(a: List<Track>, b: List<Track>): Boolean {
        if (a.size != b.size) return false
        for (i in a.indices) {
            val x = a[i]
            val y = b[i]
            if (x.path != y.path || x.title != y.title || x.artist != y.artist) return false
        }
        return true
    }

    fun fingerprintOf(context: Context, paths: List<String>): String {
        val sb = StringBuilder()
        sb.append(paths.size).append('|')
        for (p in paths.sorted()) {
            sb.append(p).append('§')
            if (!p.startsWith("content://")) {
                val f = File(p)
                if (f.isDirectory) {
                    var sum = 0L
                    var n = 0
                    f.listFiles()?.forEach { child ->
                        sum += child.lastModified() + child.length()
                        n++
                        if (n > 256) return@forEach
                    }
                    sb.append(f.lastModified()).append(',').append(n).append(',').append(sum)
                } else if (f.isFile) {
                    sb.append(f.lastModified()).append(',').append(f.length())
                } else {
                    sb.append("missing")
                }
            } else {
                sb.append(p.hashCode())
            }
            sb.append('#')
        }
        return sb.toString().hashCode().toULong().toString(16)
    }

    /**
     * 仅当内容与缓存不同时才写入。
     * @return true=写入了新缓存；false=与缓存相同未写 / 或写入失败
     */
    @Synchronized
    fun saveIfChanged(context: Context, fingerprint: String, tracks: List<Track>): Boolean {
        if (isSameAsCache(context, tracks)) return false
        return try {
            val arr = JSONArray()
            tracks.forEach { t ->
                val o = JSONObject()
                o.put("id", t.id)
                o.put("path", t.path)
                o.put("title", t.title)
                o.put("artist", t.artist)
                o.put("album", t.album)
                o.put("dur", t.durationMs)
                o.put("mime", t.mimeType)
                o.put("content", t.isContentUri)
                arr.put(o)
            }
            val obj = JSONObject()
            obj.put("fp", fingerprint)
            obj.put("updatedAt", System.currentTimeMillis())
            obj.put("tracks", arr)
            AtomicFile(File(context.filesDir, CACHE_NAME)).write(obj.toString().toByteArray(Charsets.UTF_8))
            true
        } catch (_: Exception) {
            false
        }
    }

    fun clear(context: Context) {
        try {
            File(context.filesDir, CACHE_NAME).delete()
        } catch (_: Exception) {
        }
    }
}
