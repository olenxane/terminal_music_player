package com.terminalmusic.player.core

import java.util.concurrent.ConcurrentHashMap

/**
 * 歌词加载缓存（P1）：songPath → LyricsData，以及模糊匹配中间结果。
 * 避免切歌时重复目录遍历 + DP 相似度计算。
 */
object LyricsCache {

    private val bySong = ConcurrentHashMap<String, LyricsData>()
    private val fuzzyPair = ConcurrentHashMap<String, Pair<String, Float>>()
    private val maxSize = 64

    fun get(songPath: String): LyricsData? = bySong[songPath]

    fun put(songPath: String, data: LyricsData) {
        if (bySong.size >= maxSize) {
            // 简单淘汰：清一半
            val keys = bySong.keys().toList().take(maxSize / 2)
            keys.forEach { bySong.remove(it) }
        }
        bySong[songPath] = data
    }

    fun getFuzzy(dir: String, baseName: String): Pair<String, Float>? =
        fuzzyPair["$dir|$baseName"]

    fun putFuzzy(dir: String, baseName: String, hit: Pair<String, Float>) {
        if (fuzzyPair.size >= 128) {
            fuzzyPair.keys().toList().take(32).forEach { fuzzyPair.remove(it) }
        }
        fuzzyPair["$dir|$baseName"] = hit
    }

    fun clear() {
        bySong.clear()
        fuzzyPair.clear()
    }
}
