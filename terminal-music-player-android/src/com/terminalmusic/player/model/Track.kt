package com.terminalmusic.player.model

/** 本地/扫描得到的曲目信息（对应 Python mp/metadata.py 的 TrackInfo） */
data class Track(
    val id: Long,
    val path: String,
    val title: String,
    val artist: String,
    val album: String,
    val durationMs: Long,
    val mimeType: String = "",
    val isContentUri: Boolean = false
) {
    fun displayArtist(): String =
        if (artist.isBlank() || artist == "<unknown>") "未知艺人" else artist

    fun displayAlbum(): String =
        if (album.isBlank() || album == "<unknown>") "未知专辑" else album

    fun fileNameBase(): String {
        val name = path.substringAfterLast('/').substringBeforeLast('.')
        return name.ifBlank { title }
    }
}
