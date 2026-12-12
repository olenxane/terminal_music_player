package com.terminalmusic.player.core

import com.terminalmusic.player.model.PlayMode
import com.terminalmusic.player.model.Track

/**
 * 播放列表管理（移植自 mp/playlist.py）。
 * 提供 displayOrder()：按当前播放模式给出应展示的曲目顺序。
 */
class Playlist {
    companion object {
        const val MAX_HISTORY = 200
    }

    var tracks: MutableList<Track> = ArrayList()
        private set
    var index: Int = 0
    var mode: PlayMode = PlayMode.SEQUENTIAL

    private var shuffleOrder: MutableList<Int> = ArrayList()
    private val queue: MutableList<Int> = ArrayList()
    private val bufferStack: MutableList<Int> = ArrayList()

    fun replaceAll(list: List<Track>, keepIndex: Boolean = false) {
        val oldPath = current()?.path
        val oldQueuePaths = queue.mapNotNull { tracks.getOrNull(it)?.path }
        val oldBufferPaths = bufferStack.mapNotNull { tracks.getOrNull(it)?.path }
        tracks = list.toMutableList()
        if (keepIndex && oldPath != null) {
            val idx = tracks.indexOfFirst { it.path == oldPath }
            index = if (idx >= 0) idx else 0
        } else if (!keepIndex || index >= tracks.size) {
            index = 0
        }
        rebuildShuffle()
        // keepIndex 时尽量保留队列（按 path 重新映射），避免打开歌单把队列清掉
        if (keepIndex && oldQueuePaths.isNotEmpty()) {
            queue.clear()
            for (p in oldQueuePaths) {
                val ni = tracks.indexOfFirst { it.path == p }
                if (ni >= 0 && ni !in queue) queue.add(ni)
            }
        } else {
            queue.clear()
        }
        bufferStack.clear()
        if (keepIndex && oldBufferPaths.isNotEmpty()) {
            val pathToIndex = HashMap<String, Int>(tracks.size)
            tracks.forEachIndexed { i, t -> pathToIndex.putIfAbsent(t.path, i) }
            oldBufferPaths.mapNotNullTo(bufferStack) { pathToIndex[it] }
        }
    }

    fun rebuildShuffle() {
        shuffleOrder = tracks.indices.toMutableList()
        shuffleOrder.shuffle()
    }

    fun changeMode(newMode: PlayMode) {
        mode = newMode
        if (newMode == PlayMode.SHUFFLE) rebuildShuffle()
    }

    fun size(): Int = tracks.size

    fun isEmpty(): Boolean = tracks.isEmpty()

    fun current(): Track? = tracks.getOrNull(index)

    /**
     * 按播放模式返回展示顺序（track 下标列表）。
     * shuffle → 随机序列；其余 → 原始列表顺序。
     */
    fun displayOrder(): List<Int> {
        if (tracks.isEmpty()) return emptyList()
        return when (mode) {
            PlayMode.SHUFFLE -> {
                if (shuffleOrder.size != tracks.size) rebuildShuffle()
                shuffleOrder.toList()
            }
            else -> tracks.indices.toList()
        }
    }

    fun next(auto: Boolean = false): Track? {
        if (tracks.isEmpty()) return null
        if (queue.isNotEmpty()) {
            val idx = queue.removeAt(0)
            if (idx in tracks.indices) {
                index = idx
                return current()
            }
        }
        if (mode == PlayMode.REPEAT_ONE && auto) {
            return current()
        }
        if (mode == PlayMode.SHUFFLE) {
            if (shuffleOrder.size != tracks.size) rebuildShuffle()
            val pos = shuffleOrder.indexOf(index).let { if (it < 0) 0 else it }
            val nextPos = (pos + 1) % shuffleOrder.size
            index = shuffleOrder[nextPos]
        } else {
            val raw = index + 1
            if (raw >= tracks.size) {
                if (mode == PlayMode.REPEAT_ALL || !auto) {
                    index = 0
                } else {
                    // 顺序模式播完最后一首即停止；调用方已把当前曲压栈，撤回以免上一首原地不动
                    if (bufferStack.lastOrNull() == index) bufferStack.removeAt(bufferStack.size - 1)
                    return null
                }
            } else {
                index = raw
            }
        }
        return current()
    }

    /**
     * 非变异窥视下一首（gapless 预热用）：与 next(auto) 完全同语义但
     * 不推进任何状态——ExoPlayer 时间线需要提前知道下一首才能无缝衔接，
     * 而真正的簿记推进发生在 auto transition 回调里。
     * 返回曲目下标；无下一首（顺序模式播完）返回 null。
     */
    fun peekNextIndex(auto: Boolean = false): Int? {
        if (tracks.isEmpty()) return null
        if (queue.isNotEmpty()) {
            val idx = queue.first()
            if (idx in tracks.indices) return idx
        }
        if (mode == PlayMode.REPEAT_ONE && auto) return index
        if (mode == PlayMode.SHUFFLE) {
            if (shuffleOrder.size != tracks.size) return null
            val pos = shuffleOrder.indexOf(index).let { if (it < 0) 0 else it }
            return shuffleOrder[(pos + 1) % shuffleOrder.size]
        }
        val raw = index + 1
        if (raw >= tracks.size) {
            return if (mode == PlayMode.REPEAT_ALL || !auto) 0 else null
        }
        return raw
    }

    fun peekNext(auto: Boolean = false): Track? = peekNextIndex(auto)?.let { tracks.getOrNull(it) }

    fun prev(): Track? {
        if (tracks.isEmpty()) return null
        if (bufferStack.isNotEmpty()) {
            val idx = bufferStack.removeAt(bufferStack.size - 1)
            if (idx in tracks.indices) {
                // 回退：当前曲目插回队首，保证 n/p 对称
                if (index in tracks.indices) queue.add(0, index)
                index = idx
                return current()
            }
        }
        if (mode == PlayMode.SHUFFLE && shuffleOrder.isNotEmpty()) {
            val pos = shuffleOrder.indexOf(index).let { if (it < 0) 0 else it }
            val prevPos = if (pos - 1 < 0) shuffleOrder.size - 1 else pos - 1
            index = shuffleOrder[prevPos]
        } else {
            index = if (index - 1 < 0) tracks.size - 1 else index - 1
        }
        return current()
    }

    fun jumpTo(i: Int): Track? {
        if (i in tracks.indices) index = i
        return current()
    }

    /** 切走当前曲目前压入历史栈（前进方向） */
    fun pushBufferFromCurrent() {
        if (index in tracks.indices) {
            bufferStack.add(index)
            if (bufferStack.size > MAX_HISTORY) bufferStack.removeAt(0)
        }
    }

    fun addToQueue(trackIndex: Int): Boolean {
        if (trackIndex in tracks.indices && trackIndex !in queue) {
            queue.add(trackIndex)
            return true
        }
        return false
    }

    fun hasQueue(): Boolean = queue.isNotEmpty()

    fun queueLen(): Int = queue.size

    fun isQueued(i: Int): Boolean = i in queue

    fun queuedIndices(): Set<Int> = queue.toSet()

    fun clearQueue() {
        queue.clear()
    }
}
