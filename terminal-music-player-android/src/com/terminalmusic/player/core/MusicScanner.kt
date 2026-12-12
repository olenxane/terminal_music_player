package com.terminalmusic.player.core

import android.content.Context
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import com.terminalmusic.player.model.Track
import java.io.File
import java.util.ArrayDeque

/**
 * 仅扫描用户指定的音频目录/文件。
 */
object MusicScanner {

    private val SUPPORTED_EXT = setOf("mp3", "wav", "flac", "ogg", "m4a", "aac", "aiff", "aif", "opus")

    fun isSupportedFile(pathOrName: String): Boolean {
        val ext = pathOrName.substringAfterLast('.', "").lowercase()
        return ext in SUPPORTED_EXT
    }

    /**
     * 启动友好扫描：
     * 1) 有磁盘缓存 → 立即返回缓存（callback onCached）
     * 2) 异步全扫 → 若与缓存相同不写盘；不同则 onUpdated(新列表)
     */
    fun scanWithCachePolicy(
        context: Context,
        paths: List<String>,
        onReady: (tracks: List<Track>, fromCache: Boolean) -> Unit
    ) {
        if (paths.isEmpty()) {
            onReady(emptyList(), false)
            return
        }
        val cached = LibraryCache.loadCache(context)
        if (cached != null && cached.isNotEmpty()) {
            onReady(cached, true)
        }
        Thread {
            val scanned = scanUserPaths(context, paths)
            val fp = LibraryCache.fingerprintOf(context, paths)
            val same = LibraryCache.isSameAsCache(context, scanned)
            if (!same) {
                LibraryCache.saveIfChanged(context, fp, scanned)
            }
            if (cached == null || !LibraryCache.contentEquals(cached, scanned)) {
                // 投递到主线程由调用方 runOnUiThread
                onReady(scanned, false)
            } else if (cached == null || cached.isEmpty()) {
                onReady(scanned, false)
            }
            // 相同且已有缓存：不回调、不写盘
        }.start()
        if (cached == null || cached.isEmpty()) {
            // 无缓存时上面线程会回调；此处不做事
        }
    }

    fun scanUserPathsCached(context: Context, paths: List<String>, force: Boolean = false): List<Track> {
        if (paths.isEmpty()) return emptyList()
        if (!force) {
            // 指纹不符说明目录已改，旧缓存不可用
            LibraryCache.loadIfFingerprint(context, LibraryCache.fingerprintOf(context, paths))
                ?.let { if (it.isNotEmpty()) return it }
        }
        val tracks = scanUserPaths(context, paths)
        LibraryCache.saveIfChanged(context, LibraryCache.fingerprintOf(context, paths), tracks)
        return tracks
    }

    fun scanUserPaths(context: Context, paths: List<String>): List<Track> {
        val result = ArrayList<Track>()
        val seen = HashSet<String>(512)
        for (p in paths) {
            val path = p.trim()
            if (path.isEmpty()) continue
            if (path.startsWith("content://")) {
                scanContent(context, path, result, seen)
            } else {
                scanFilesystem(path, result, seen)
            }
        }
        return result
    }

    private fun addTrack(
        result: ArrayList<Track>,
        seen: HashSet<String>,
        path: String,
        title: String,
        artist: String = "",
        album: String = "",
        durationMs: Long = 0L,
        isContent: Boolean = false
    ) {
        if (!seen.add(path)) return
        result.add(
            Track(
                id = path.hashCode().toLong(),
                path = path,
                title = title,
                artist = artist,
                album = album,
                durationMs = durationMs,
                mimeType = path.substringAfterLast('.', ""),
                isContentUri = isContent
            )
        )
    }

    private fun scanFilesystem(path: String, result: ArrayList<Track>, seen: HashSet<String>) {
        val root = File(path)
        if (root.isFile) {
            if (isSupportedFile(root.name)) {
                addTrack(result, seen, root.absolutePath, root.nameWithoutExtension, album = root.parentFile?.name ?: "")
            }
            return
        }
        if (!root.isDirectory) return
        val stack = ArrayDeque<File>()
        stack.push(root)
        var depthGuard = 0
        while (stack.isNotEmpty() && depthGuard < 50_000) {
            depthGuard++
            val dir = stack.pop()
            val files = dir.listFiles() ?: continue
            for (f in files) {
                if (f.isDirectory) {
                    val n = f.name
                    if (n.startsWith('.') || n == "__pycache__") continue
                    stack.push(f)
                } else if (f.isFile && isSupportedFile(f.name)) {
                    addTrack(
                        result, seen, f.absolutePath, f.nameWithoutExtension,
                        album = f.parentFile?.name ?: ""
                    )
                }
            }
        }
    }

    private fun scanContent(context: Context, uriStr: String, result: ArrayList<Track>, seen: HashSet<String>) {
        try {
            val uri = Uri.parse(uriStr)
            if (uriStr.contains("/tree/") || uriStr.contains("/document/")) {
                walkTreeStack(context, uri, result, seen)
            } else {
                val name = queryDisplayName(context, uri) ?: "audio"
                val real = resolveRealPath(context, uri)
                if (real != null) {
                    addTrack(result, seen, real, File(real).nameWithoutExtension, isContent = false)
                } else {
                    addTrack(result, seen, uriStr, name.substringBeforeLast('.'), isContent = true)
                }
            }
        } catch (_: Exception) {
        }
    }

    /** content URI → 真实文件路径（便于同目录 .lrc 匹配） */
    fun resolveRealPath(context: Context, uri: Uri): String? {
        return try {
            val proj = arrayOf(MediaStore.Audio.Media.DATA)
            context.contentResolver.query(uri, proj, null, null, null)?.use { c ->
                if (c.moveToFirst()) {
                    val idx = c.getColumnIndex(MediaStore.Audio.Media.DATA)
                    if (idx >= 0) c.getString(idx) else null
                } else null
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun walkTreeStack(
        context: Context,
        treeRoot: Uri,
        result: ArrayList<Track>,
        seen: HashSet<String>
    ) {
        val resolver = context.contentResolver
        val stack = ArrayDeque<String>()
        try {
            val rootDocId = if (android.provider.DocumentsContract.isTreeUri(treeRoot) &&
                !android.provider.DocumentsContract.isDocumentUri(context, treeRoot)
            ) {
                android.provider.DocumentsContract.getTreeDocumentId(treeRoot)
            } else {
                android.provider.DocumentsContract.getDocumentId(treeRoot)
            }
            stack.push(rootDocId)
        } catch (_: Exception) {
            return
        }

        var visited = 0
        while (stack.isNotEmpty() && visited < 20_000) {
            visited++
            val docId = stack.pop()
            val childrenUri = try {
                android.provider.DocumentsContract.buildChildDocumentsUriUsingTree(treeRoot, docId)
            } catch (_: Exception) {
                continue
            }
            try {
                resolver.query(
                    childrenUri,
                    arrayOf(
                        android.provider.DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                        android.provider.DocumentsContract.Document.COLUMN_MIME_TYPE,
                        android.provider.DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                        android.provider.DocumentsContract.Document.COLUMN_SIZE
                    ),
                    null, null, null
                )?.use { c ->
                    val idIdx = c.getColumnIndex(android.provider.DocumentsContract.Document.COLUMN_DOCUMENT_ID)
                    val mimeIdx = c.getColumnIndex(android.provider.DocumentsContract.Document.COLUMN_MIME_TYPE)
                    val nameIdx = c.getColumnIndex(android.provider.DocumentsContract.Document.COLUMN_DISPLAY_NAME)
                    if (idIdx < 0) return
                    while (c.moveToNext()) {
                        val childId = c.getString(idIdx) ?: continue
                        val mime = if (mimeIdx >= 0) c.getString(mimeIdx) ?: "" else ""
                        val name = if (nameIdx >= 0) c.getString(nameIdx) ?: childId else childId
                        if (mime == android.provider.DocumentsContract.Document.MIME_TYPE_DIR) {
                            stack.push(childId)
                        } else if (mime.contains("audio", true) || isSupportedFile(name)) {
                            val childUri =
                                android.provider.DocumentsContract.buildDocumentUriUsingTree(treeRoot, childId)
                            // 优先解析真实路径，保证同目录歌词可匹配
                            val real = resolveRealPath(context, childUri)
                            if (real != null && File(real).isFile) {
                                addTrack(result, seen, real, File(real).nameWithoutExtension, isContent = false)
                            } else {
                                addTrack(result, seen, childUri.toString(), name.substringBeforeLast('.'), isContent = true)
                            }
                        }
                    }
                }
            } catch (_: Exception) {
            }
        }
    }

    fun queryDisplayName(context: Context, uri: Uri): String? {
        return try {
            context.contentResolver.query(uri, null, null, null, null)?.use { c ->
                val idx = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
                if (idx >= 0 && c.moveToFirst()) c.getString(idx) else null
            }
        } catch (_: Exception) {
            null
        }
    }

    fun countInPath(context: Context, path: String): Int =
        scanUserPaths(context, listOf(path)).size

    /**
     * 同目录歌词：与歌曲同名的 .lrc（精确）。
     * 支持绝对路径；content:// 先解析真实路径。
     */
    fun findNeighborLrc(context: Context, trackPath: String): String? {
        val fsPath = when {
            trackPath.startsWith("content:") -> resolveRealPath(context, Uri.parse(trackPath)) ?: return null
            else -> trackPath
        }
        val base = fsPath.substringBeforeLast('.')
        val lrc = File("$base.lrc")
        return if (lrc.isFile) lrc.absolutePath else null
    }

    /** 同目录全部 .lrc（模糊匹配用） */
    fun listNeighborLrcs(context: Context, trackPath: String): List<File> {
        val fsPath = when {
            trackPath.startsWith("content:") -> resolveRealPath(context, Uri.parse(trackPath)) ?: return emptyList()
            else -> trackPath
        }
        val dir = File(fsPath).parentFile ?: return emptyList()
        return dir.listFiles()?.filter {
            it.isFile && it.name.endsWith(".lrc", ignoreCase = true)
        } ?: emptyList()
    }
}
