package com.terminalmusic.player.model

/** 播放模式：顺序 / 随机 / 单曲 / 列表循环（对应 TUI 按键 m） */
enum class PlayMode(val label: String) {
    SEQUENTIAL("顺序"),
    SHUFFLE("随机"),
    REPEAT_ONE("单曲"),
    REPEAT_ALL("列表");

    fun next(): PlayMode = when (this) {
        SEQUENTIAL -> SHUFFLE
        SHUFFLE -> REPEAT_ONE
        REPEAT_ONE -> REPEAT_ALL
        REPEAT_ALL -> SEQUENTIAL
    }

    fun shortLabel(): String = when (this) {
        SEQUENTIAL -> "[顺序]"
        SHUFFLE -> "[随机]"
        REPEAT_ONE -> "[单曲]"
        REPEAT_ALL -> "[列表]"
    }

    companion object {
        fun fromName(name: String?): PlayMode = when (name?.lowercase()) {
            "shuffle" -> SHUFFLE
            "repeat_one" -> REPEAT_ONE
            "repeat_all" -> REPEAT_ALL
            else -> SEQUENTIAL
        }
    }
}
