package com.terminalmusic.player.core

import android.content.Context
import com.terminalmusic.player.audio.MusicPlayer

/**
 * 全局播放会话：Main / Playlist / Service / 胶囊 控制共享。
 * Player 放在会话中，避免 Activity 销毁后胶囊按钮找不到播放器。
 */
object PlayerSession {
    const val CMD_PLAY_PAUSE = "com.terminalmusic.player.ACTION_PLAY_PAUSE"
    const val CMD_NEXT = "com.terminalmusic.player.ACTION_NEXT"
    const val CMD_PREV = "com.terminalmusic.player.ACTION_PREV"

    val playlist = Playlist()

    @Volatile
    var musicPlayer: MusicPlayer? = null

    /** 无界面时加载曲目所需的 Application Context */
    var appContext: Context? = null

    // ---- 收听统计（Activity 与 headless 共用）----
    // 此前 listenedMs / StatsTracker 是 MainActivity 私有：界面销毁后台继续播放时
    // 既不累计收听时长也不记统计，长时间后台听歌完全不计入。上收到会话层统一维护。
    @Volatile
    private var statsTracker: StatsTracker? = null
    private var listenedMs = 0L
    private var lastListenTick = 0L

    /** 取（必要时创建）统计器；需要 appContext */
    @Synchronized
    fun stats(context: Context? = null): StatsTracker? {
        statsTracker?.let { return it }
        val ctx = (context ?: appContext)?.applicationContext ?: return null
        return StatsTracker.default(ctx).also { statsTracker = it }
    }

    /** 周期调用（UI tick 或服务 ticker）：按真实间隔累计收听时长，仅播放态累计 */
    @Synchronized
    fun tickListening(playing: Boolean) {
        val now = System.currentTimeMillis()
        if (lastListenTick != 0L && playing) {
            // 单次间隔上限 5s：进程被冻结/休眠唤醒后的大间隔不能当作"听了这么久"
            listenedMs += (now - lastListenTick).coerceIn(0L, 5_000L)
        }
        lastListenTick = now
    }

    /** 换曲（手动/自动/headless）时清零当前曲的收听计时 */
    @Synchronized
    fun resetListening() {
        listenedMs = 0L
        lastListenTick = System.currentTimeMillis()
    }

    /** 当前曲播够 30 秒才计入统计（对照 python：≥30s），之后清零。返回是否已记录 */
    @Synchronized
    fun recordListenedIfQualified(track: com.terminalmusic.player.model.Track?): Boolean {
        if (track == null || listenedMs < 30_000) return false
        val s = stats() ?: return false
        s.recordSong(track.title, track.displayArtist(), "local")
        if (track.durationMs > 0) s.addSeconds(track.durationMs / 1000.0)
        else s.addSeconds(listenedMs / 1000.0)
        s.flush(force = true)
        listenedMs = 0L
        return true
    }

    /** 索引变化后由 Activity 加载曲目；Activity 不在时走 loadCurrentHeadless */
    var onTrackIndexChanged: (() -> Unit)? = null

    /** 定时关闭时结束仍存活的界面。 */
    var onAppCloseRequested: (() -> Unit)? = null

    /** 胶囊/媒体键 → 播放器 */
    fun handleCommand(cmd: String) {
        val player = musicPlayer ?: return
        when {
            cmd == "PLAY" -> player.play()
            cmd == "PAUSE" -> player.pause()
            cmd == CMD_PLAY_PAUSE || cmd.endsWith("ACTION_PLAY_PAUSE") -> player.togglePlayPause()
            cmd == CMD_NEXT || cmd.endsWith("ACTION_NEXT") -> {
                playlist.pushBufferFromCurrent()
                if (playlist.next(false) != null) trackIndexChanged()
            }
            cmd == CMD_PREV || cmd.endsWith("ACTION_PREV") -> {
                if (playlist.prev() != null) trackIndexChanged()
            }
            cmd.startsWith("SEEK:") -> {
                val ms = cmd.removePrefix("SEEK:").toLongOrNull() ?: return
                player.seekTo(ms.toInt())
            }
        }
    }

    private fun trackIndexChanged() {
        val cb = onTrackIndexChanged
        if (cb != null) cb() else loadCurrentHeadless()
    }

    /** Activity 已销毁时的自动续播（时间线耗尽——顺序模式播完场景） */
    fun onTrackEndHeadless() {
        recordListenedIfQualified(playlist.current())
        playlist.pushBufferFromCurrent()
        if (playlist.next(auto = true) != null) loadCurrentHeadless()
    }

    /** Activity 已销毁时的 gapless 自动推进簿记：流未中断，只做歌单推进
     * 与持久化，绝不调用 load（会重开 AudioTrack 制造缝隙） */
    fun onGaplessAdvanceHeadless() {
        recordListenedIfQualified(playlist.current())
        playlist.pushBufferFromCurrent()
        if (playlist.next(auto = true) != null) {
            resetListening()
            val ctx = appContext ?: return
            val track = playlist.current() ?: return
            val store = ConfigStore(ctx)
            val cfg = store.load()
            cfg.lastTrackPath = track.path
            cfg.lastIndex = playlist.index
            store.save(cfg)
        }
    }

    /** 绑定 gapless 所需的曲目提供者（幂等，播放器创建后调用一次） */
    fun bindGaplessProviders(player: com.terminalmusic.player.audio.MusicPlayer) {
        player.currentTrackProvider = { playlist.current() }
        player.nextTrackProvider = { playlist.peekNext(auto = true) }
    }

    fun loadCurrentHeadless() {
        val ctx = appContext ?: return
        val player = musicPlayer ?: return
        val track = playlist.current() ?: return
        val store = ConfigStore(ctx)
        val cfg = store.load()
        cfg.lastTrackPath = track.path
        cfg.lastIndex = playlist.index
        store.save(cfg)
        resetListening()
        player.load(track, cfg, autoPlay = true)
    }
}
