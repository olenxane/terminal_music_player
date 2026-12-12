package com.terminalmusic.player.audio

import android.app.Service
import android.content.Intent
import android.os.Binder
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import com.terminalmusic.player.core.MagicOsCapsule
import com.terminalmusic.player.core.PlayerSession
import com.terminalmusic.player.model.Track

/**
 * 前台播放服务：MediaSession + MagicOS 胶囊控制转发到 PlayerSession。
 */
class PlaybackService : Service() {

    companion object {
        const val ACTION_PLAY_PAUSE = MagicOsCapsule.ACTION_PLAY_PAUSE
        const val ACTION_NEXT = MagicOsCapsule.ACTION_NEXT
        const val ACTION_PREV = MagicOsCapsule.ACTION_PREV
        var isRunning = false
            private set
    }

    data class CapsuleSnapshot(
        val playing: Boolean,
        val positionMs: Long,
        val durationMs: Long,
        val title: String,
        val artist: String
    )

    inner class LocalBinder : Binder() {
        val service: PlaybackService get() = this@PlaybackService
    }

    private val binder = LocalBinder()
    private var capsule: MagicOsCapsule? = null
    private val handler = Handler(Looper.getMainLooper())
    private var ticker: Runnable? = null
    private var inForeground = false

    override fun onBind(intent: Intent?): IBinder = binder

    override fun onCreate() {
        super.onCreate()
        com.terminalmusic.player.core.CrashReporter.install(this)
        isRunning = true
        // 胶囊 / 媒体键 → 全局 PlayerSession（不依赖 Activity）
        MagicOsCapsule.commandHandler = { cmd -> PlayerSession.handleCommand(cmd) }
        capsule = MagicOsCapsule(this).also { it.onCreate() }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // Android 8+ 必须在 startForegroundService 后立刻进入前台，不能等绑定回调。
        if (!startAsForeground()) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (PlayerSession.musicPlayer == null) {
            stopSelf()
            return START_NOT_STICKY
        }
        val action = intent?.action
        if (!action.isNullOrBlank()) {
            MagicOsCapsule.commandHandler?.invoke(action)
        }
        return START_NOT_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        if (PlayerSession.musicPlayer?.state != PlayerState.PLAYING) stopSelf()
        super.onTaskRemoved(rootIntent)
    }

    fun startAsForeground(): Boolean {
        if (inForeground) return true
        val player = PlayerSession.musicPlayer
        val track = player?.currentTrack ?: PlayerSession.playlist.current()
        val notification = capsule?.updateState(
            playing = player?.state == PlayerState.PLAYING,
            positionMs = player?.positionMs()?.toLong() ?: 0L,
            durationMs = player?.durationMs()?.toLong() ?: 0L,
            trackTitle = track?.title ?: "终端音乐播放器",
            trackArtist = track?.displayArtist() ?: "准备中…"
        ) ?: return false
        return try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(
                    MagicOsCapsule.NOTIFICATION_ID,
                    notification,
                    android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
                )
            } else {
                startForeground(MagicOsCapsule.NOTIFICATION_ID, notification)
            }
            inForeground = true
            true
        } catch (e: Exception) {
            android.util.Log.w("PlaybackService", "startForeground 失败", e)
            false
        }
    }

    fun syncState(
        playing: Boolean,
        positionMs: Long,
        durationMs: Long,
        title: String,
        artist: String
    ) {
        val notification = capsule?.updateState(playing, positionMs, durationMs, title, artist) ?: return
        if (inForeground) capsule?.notify(notification)
    }

    fun syncTrack(track: Track?, playing: Boolean, positionMs: Long, durationMs: Long) {
        syncState(
            playing,
            positionMs,
            durationMs,
            track?.title ?: "未在播放",
            track?.displayArtist() ?: ""
        )
    }

    fun startPositionSync(provider: () -> CapsuleSnapshot?) {
        stopPositionSync()
        val r = object : Runnable {
            override fun run() {
                provider()?.let { s ->
                    syncState(s.playing, s.positionMs, s.durationMs, s.title, s.artist)
                    // 界面销毁后后台继续播放时 MainActivity 的 uiTick 已停，
                    // 由本 1s ticker 接力累计收听时长；两者同时存在时会话层按真实
                    // 间隔计时，重复调用不会重复计时（每次只加距上次调用的间隔）
                    PlayerSession.tickListening(s.playing)
                }
                handler.postDelayed(this, 1000L)
            }
        }
        ticker = r
        handler.post(r)
    }

    fun stopPositionSync() {
        ticker?.let { handler.removeCallbacks(it) }
        ticker = null
    }

    override fun onDestroy() {
        stopPositionSync()
        MagicOsCapsule.commandHandler = null
        capsule?.onDestroy()
        capsule = null
        inForeground = false
        isRunning = false
        super.onDestroy()
    }
}
