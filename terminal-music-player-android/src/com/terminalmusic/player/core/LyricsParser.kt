package com.terminalmusic.player.core

import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract
import java.io.File

/** LRC 歌词：解析 + 精确/模糊匹配（同目录优先） */
data class LyricLine(val timeMs: Int, val text: String)

data class LyricsData(
    val lines: List<LyricLine>,
    val sourcePath: String?,
    val matchType: String,
    val similarity: Float
) {
    fun isEmpty(): Boolean = lines.isEmpty()

    fun findIndex(positionMs: Int): Int {
        if (lines.isEmpty()) return -1
        var lo = 0
        var hi = lines.size - 1
        var ans = -1
        while (lo <= hi) {
            val mid = (lo + hi) / 2
            if (lines[mid].timeMs <= positionMs) {
                ans = mid
                lo = mid + 1
            } else {
                hi = mid - 1
            }
        }
        return ans
    }

    companion object {
        fun empty() = LyricsData(emptyList(), null, "none", 0f)
    }
}

object LyricsParser {
    private val TIME_RE = Regex("""\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?]""")
    private val OFFSET_RE = Regex("""^\s*\[offset:\s*([+-]?\d+)\s*]""", RegexOption.IGNORE_CASE)

    private data class Candidate(
        val displayName: String,
        val sourcePath: String,
        val readBytes: () -> ByteArray
    )

    fun parseText(text: String): List<LyricLine> {
        val out = ArrayList<LyricLine>()
        var offsetMs = 0
        for (rawLine in text.lineSequence()) {
            OFFSET_RE.find(rawLine)?.let { m ->
                offsetMs = m.groupValues[1].toIntOrNull() ?: 0
            }
            val matches = TIME_RE.findAll(rawLine).toList()
            if (matches.isEmpty()) continue
            val content = TIME_RE.replace(rawLine, "").trim()
            for (m in matches) {
                val minutes = m.groupValues[1].toInt()
                val seconds = m.groupValues[2].toInt()
                val fracRaw = m.groupValues.getOrElse(3) { "0" }.ifBlank { "0" }
                val frac = fracRaw.padEnd(3, '0').take(3)
                val millis = frac.toInt()
                val timeMs = minutes * 60_000 + seconds * 1000 + millis
                out.add(LyricLine(timeMs, content))
            }
        }
        // LRC 约定：正 offset 让歌词提前显示
        if (offsetMs != 0) {
            return out.map { it.copy(timeMs = (it.timeMs - offsetMs).coerceAtLeast(0)) }
                .sortedBy { it.timeMs }
        }
        return out.sortedBy { it.timeMs }
    }

    fun readFile(path: String): List<LyricLine> = try {
        readBytes(File(path).readBytes())
    } catch (_: Exception) {
        emptyList()
    }

    /** 严格解码，避免把 GBK 的乱码 UTF-8 当成成功结果。 */
    fun readBytes(bytes: ByteArray): List<LyricLine> {
        if (bytes.size >= 3 && bytes[0] == 0xEF.toByte() &&
            bytes[1] == 0xBB.toByte() && bytes[2] == 0xBF.toByte()
        ) {
            return parseText(String(bytes, 3, bytes.size - 3, Charsets.UTF_8))
        }
        if (bytes.size >= 2 && bytes[0] == 0xFF.toByte() && bytes[1] == 0xFE.toByte()) {
            return parseText(String(bytes, 2, bytes.size - 2, Charsets.UTF_16LE))
        }
        if (bytes.size >= 2 && bytes[0] == 0xFE.toByte() && bytes[1] == 0xFF.toByte()) {
            return parseText(String(bytes, 2, bytes.size - 2, Charsets.UTF_16BE))
        }
        for (charsetName in listOf("UTF-8", "GBK", "ISO-8859-1")) {
            try {
                val decoder = java.nio.charset.Charset.forName(charsetName).newDecoder()
                    .onMalformedInput(java.nio.charset.CodingErrorAction.REPORT)
                    .onUnmappableCharacter(java.nio.charset.CodingErrorAction.REPORT)
                val text = decoder.decode(java.nio.ByteBuffer.wrap(bytes)).toString()
                val lines = parseText(text.removePrefix("\uFEFF"))
                if (lines.isNotEmpty()) return lines
            } catch (_: Exception) {
            }
        }
        return emptyList()
    }

    fun formatTime(ms: Long): String {
        val totalSec = maxOf(0, (ms / 1000).toInt())
        val m = totalSec / 60
        val s = totalSec % 60
        return "%02d:%02d".format(m, s)
    }

    /** 独立歌词库优先，其后匹配歌曲同目录；文件路径与 SAF 使用同一套规则。 */
    fun load(
        context: Context?,
        songPath: String,
        lyricsDir: String,
        fuzzy: Boolean,
        fuzzyThreshold: Float
    ): LyricsData {
        val cacheKey = "$songPath|$lyricsDir|$fuzzy|$fuzzyThreshold"
        LyricsCache.get(cacheKey)?.let { return it }
        val data = loadUncached(context, songPath, lyricsDir, fuzzy, fuzzyThreshold)
        if (!data.isEmpty()) LyricsCache.put(cacheKey, data)
        return data
    }

    private fun loadUncached(
        context: Context?,
        songPath: String,
        lyricsDir: String,
        fuzzy: Boolean,
        fuzzyThreshold: Float
    ): LyricsData {
        var fsPath = if (songPath.startsWith("content:")) "" else songPath
        var baseName = if (fsPath.isNotBlank()) File(fsPath).nameWithoutExtension else ""
        if (songPath.startsWith("content:")) {
            if (context == null) return LyricsData.empty()
            val uri = Uri.parse(songPath)
            val real = MusicScanner.resolveRealPath(context, uri)
            if (!real.isNullOrBlank()) {
                fsPath = real
                baseName = File(real).nameWithoutExtension
            } else {
                val displayName = MusicScanner.queryDisplayName(context, uri)
                    ?: Uri.decode(songPath.substringAfterLast('/'))
                baseName = displayName.substringBeforeLast('.')
            }
        }
        if (baseName.isBlank()) return LyricsData.empty()

        if (lyricsDir.isNotBlank()) {
            val candidates = if (lyricsDir.startsWith("content:")) {
                if (context == null) emptyList() else safRootLyrics(context, Uri.parse(lyricsDir))
            } else {
                fileLyrics(File(lyricsDir))
            }
            matchCandidates(lyricsDir, candidates, baseName, fuzzy, fuzzyThreshold)?.let { return it }
        }

        if (fsPath.isNotBlank()) {
            val songDir = File(fsPath).parentFile
            if (songDir != null) {
                matchCandidates(
                    songDir.absolutePath, fileLyrics(songDir), baseName, fuzzy, fuzzyThreshold
                )?.let { return it }
            }
        } else if (context != null) {
            val candidates = safSiblingLyrics(context, Uri.parse(songPath))
            matchCandidates(songPath, candidates, baseName, fuzzy, fuzzyThreshold)?.let { return it }
        }
        return LyricsData.empty()
    }

    private fun fileLyrics(dir: File): List<Candidate> {
        if (!dir.isDirectory) return emptyList()
        return dir.listFiles()?.filter {
            it.isFile && it.name.endsWith(".lrc", ignoreCase = true)
        }?.map { file ->
            Candidate(file.name, file.absolutePath) { file.readBytes() }
        } ?: emptyList()
    }

    private fun safRootLyrics(context: Context, root: Uri): List<Candidate> {
        val docId = try {
            if (root.toString().contains("/tree/")) {
                android.provider.DocumentsContract.getTreeDocumentId(root)
            } else {
                android.provider.DocumentsContract.getDocumentId(root)
            }
        } catch (_: Exception) {
            return emptyList()
        }
        return safLyricsInDocument(context, root, docId)
    }

    /** 外部存储 SAF documentId 含父目录路径，可据此列出歌曲同目录歌词。 */
    private fun safSiblingLyrics(context: Context, song: Uri): List<Candidate> {
        if (!song.toString().contains("/tree/")) return emptyList()
        return try {
            val songId = DocumentsContract.getDocumentId(song)
            val parentId = if (songId.contains('/')) {
                songId.substringBeforeLast('/')
            } else {
                DocumentsContract.getTreeDocumentId(song)
            }
            if (parentId.isBlank()) emptyList()
            else safLyricsInDocument(context, song, parentId)
        } catch (_: Exception) {
            emptyList()
        }
    }

    private fun safLyricsInDocument(
        context: Context,
        tree: Uri,
        parentId: String
    ): List<Candidate> {
        val children = try {
            DocumentsContract.buildChildDocumentsUriUsingTree(tree, parentId)
        } catch (_: Exception) {
            return emptyList()
        }
        val out = ArrayList<Candidate>()
        try {
            context.contentResolver.query(
                children,
                arrayOf(
                    DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                    DocumentsContract.Document.COLUMN_DISPLAY_NAME
                ),
                null, null, null
            )?.use { cursor ->
                val idIndex = cursor.getColumnIndex(DocumentsContract.Document.COLUMN_DOCUMENT_ID)
                val nameIndex = cursor.getColumnIndex(DocumentsContract.Document.COLUMN_DISPLAY_NAME)
                if (idIndex < 0 || nameIndex < 0) return emptyList()
                while (cursor.moveToNext()) {
                    val id = cursor.getString(idIndex) ?: continue
                    val name = cursor.getString(nameIndex) ?: continue
                    if (!name.endsWith(".lrc", ignoreCase = true)) continue
                    val lyricUri = DocumentsContract.buildDocumentUriUsingTree(tree, id)
                    out.add(Candidate(name, lyricUri.toString()) {
                        context.contentResolver.openInputStream(lyricUri)?.use { it.readBytes() }
                            ?: throw java.io.FileNotFoundException(name)
                    })
                }
            }
        } catch (_: Exception) {
        }
        return out
    }

    private fun matchCandidates(
        cacheOwner: String,
        candidates: List<Candidate>,
        baseName: String,
        fuzzy: Boolean,
        fuzzyThreshold: Float
    ): LyricsData? {
        if (candidates.isEmpty()) return null
        candidates.firstOrNull {
            it.displayName.substringBeforeLast('.').equals(baseName, ignoreCase = true)
        }?.let { exact ->
            val lines = readCandidate(exact)
            if (lines.isNotEmpty()) return LyricsData(lines, exact.sourcePath, "exact", 1f)
        }
        if (!fuzzy) return null

        val target = normalizeName(baseName)
        if (target.isEmpty()) return null
        LyricsCache.getFuzzy(cacheOwner, baseName)?.let { cached ->
            val candidate = candidates.firstOrNull { it.sourcePath == cached.first }
            if (candidate != null && cached.second >= fuzzyThreshold) {
                val lines = readCandidate(candidate)
                if (lines.isNotEmpty()) {
                    return LyricsData(lines, candidate.sourcePath, "fuzzy", cached.second)
                }
            }
        }

        val ranked = candidates.mapNotNull { candidate ->
            val normalized = normalizeName(candidate.displayName.substringBeforeLast('.'))
            if (!cheapPrefilter(target, normalized)) return@mapNotNull null
            val ratio = similarity(target, normalized)
            if (ratio >= fuzzyThreshold) Triple(candidate, ratio, normalized) else null
        }.sortedByDescending { it.second }
        for ((candidate, ratio, _) in ranked) {
            val lines = readCandidate(candidate)
            if (lines.isNotEmpty()) {
                LyricsCache.putFuzzy(cacheOwner, baseName, candidate.sourcePath to ratio)
                return LyricsData(lines, candidate.sourcePath, "fuzzy", ratio)
            }
        }
        return null
    }

    private fun readCandidate(candidate: Candidate): List<LyricLine> = try {
        readBytes(candidate.readBytes())
    } catch (_: Exception) {
        emptyList()
    }

    private fun normalizeName(s: String): String =
        s.lowercase()
            .replace(Regex("""^\d+[\s._-]+"""), "")
            .replace(Regex("""[^\p{L}\p{N}]+"""), "")

    private fun cheapPrefilter(a: String, b: String): Boolean {
        val la = a.length
        val lb = b.length
        if (la == 0 || lb == 0) return false
        val minL = minOf(la, lb)
        val maxL = maxOf(la, lb)
        if (minL * 3 < maxL) return false
        val setA = a.toHashSet()
        var common = 0
        for (ch in b) if (ch in setA) common++
        return common * 2 >= minL
    }

    fun similarity(a: String, b: String): Float {
        if (a.isEmpty() && b.isEmpty()) return 1f
        if (a.isEmpty() || b.isEmpty()) return 0f
        val m = a.length
        val n = b.length
        if (m * n > 40_000) {
            val setB = b.toHashSet()
            val common = a.count { it in setB }
            return (2f * common / (m + n)).coerceIn(0f, 1f)
        }
        var prev = IntArray(n + 1)
        var cur = IntArray(n + 1)
        for (i in 1..m) {
            val ai = a[i - 1]
            for (j in 1..n) {
                cur[j] = if (ai == b[j - 1]) prev[j - 1] + 1
                else maxOf(prev[j], cur[j - 1])
            }
            val t = prev
            prev = cur
            cur = t
        }
        val lcs = prev[n]
        return (2f * lcs / (m + n)).coerceIn(0f, 1f)
    }
}
