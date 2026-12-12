package com.terminalmusic.player.core

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.media.AudioAttributes
import android.media.MediaMetadata
import android.media.session.MediaSession
import android.media.session.PlaybackState
import android.os.Build
import android.view.KeyEvent
import android.widget.RemoteViews
import com.terminalmusic.player.R
import com.terminalmusic.player.audio.MediaButtonReceiver
import com.terminalmusic.player.audio.PlaybackService

/**
 * MagicOS「音乐卡片 / 灵动胶囊」适配。
 *
 * 关键修复：
 * 1. MediaSession.setCallback —— 系统媒体控件/胶囊只认 Callback，不认通知按钮 PendingIntent
 * 2. setMediaButtonReceiver —— 耳机键/胶囊媒体键入口
 * 3. PlaybackState action 集合完整 + setSessionActivity
 * 4. MediaStyle token 与 3 个 Action（上一首/播放暂停/下一首）
 */
class MagicOsCapsule(private val context: Context) {

    companion object {
        const val CHANNEL_ID = "tmp_playback"
        const val NOTIFICATION_ID = 8101
        const val ACTION_PLAY_PAUSE = "com.terminalmusic.player.ACTION_PLAY_PAUSE"
        const val ACTION_NEXT = "com.terminalmusic.player.ACTION_NEXT"
        const val ACTION_PREV = "com.terminalmusic.player.ACTION_PREV"

        /** 由 PlaybackService / MainActivity 注入，真正驱动播放器 */
        var commandHandler: ((String) -> Unit)? = null
    }

    var mediaSession: MediaSession? = null
        private set

    private var notificationManager: NotificationManager? = null
    private var honorLiveClass: Class<*>? = null
    private var honorLiveInstance: Any? = null
    private var lastPlaying = false
    private var lastTitle = ""

    fun onCreate() {
        notificationManager =
            context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        createChannel()
        try {
            val session = MediaSession(context, "TerminalMusicPlayer")
            session.setFlags(
                MediaSession.FLAG_HANDLES_MEDIA_BUTTONS or
                    MediaSession.FLAG_HANDLES_TRANSPORT_CONTROLS
            )
            session.setMediaButtonReceiver(
                PendingIntent.getBroadcast(
                    context, 0,
                    Intent(context, MediaButtonReceiver::class.java).setAction(Intent.ACTION_MEDIA_BUTTON),
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                )
            )
            // 音乐卡片 / 灵动胶囊的控制走这套 Callback
            session.setCallback(object : MediaSession.Callback() {
                override fun onPlay() {
                    commandHandler?.invoke("PLAY")
                }

                override fun onPause() {
                    commandHandler?.invoke("PAUSE")
                }

                override fun onPlayFromMediaId(mediaId: String?, extras: android.os.Bundle?) {
                    commandHandler?.invoke("PLAY")
                }

                override fun onSkipToNext() {
                    commandHandler?.invoke(ACTION_NEXT)
                }

                override fun onSkipToPrevious() {
                    commandHandler?.invoke(ACTION_PREV)
                }

                override fun onStop() {
                    commandHandler?.invoke("PAUSE")
                }

                override fun onSeekTo(pos: Long) {
                    commandHandler?.invoke("SEEK:$pos")
                }

                override fun onCustomAction(action: String, extras: android.os.Bundle?) {
                    if (action == "play_pause") commandHandler?.invoke(ACTION_PLAY_PAUSE)
                }

                override fun onMediaButtonEvent(mediaButtonIntent: Intent): Boolean {
                    val ev: KeyEvent? =
                        if (Build.VERSION.SDK_INT >= 33) {
                            mediaButtonIntent.getParcelableExtra(Intent.EXTRA_KEY_EVENT, KeyEvent::class.java)
                        } else {
                            @Suppress("DEPRECATION")
                            mediaButtonIntent.getParcelableExtra(Intent.EXTRA_KEY_EVENT)
                        }
                    if (ev?.action == KeyEvent.ACTION_DOWN) {
                        when (ev.keyCode) {
                            KeyEvent.KEYCODE_MEDIA_PLAY -> {
                                commandHandler?.invoke("PLAY"); return true
                            }
                            KeyEvent.KEYCODE_MEDIA_PAUSE -> {
                                commandHandler?.invoke("PAUSE"); return true
                            }
                            KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE -> {
                                commandHandler?.invoke(ACTION_PLAY_PAUSE); return true
                            }
                            KeyEvent.KEYCODE_MEDIA_NEXT -> {
                                commandHandler?.invoke(ACTION_NEXT); return true
                            }
                            KeyEvent.KEYCODE_MEDIA_PREVIOUS -> {
                                commandHandler?.invoke(ACTION_PREV); return true
                            }
                        }
                    }
                    return super.onMediaButtonEvent(mediaButtonIntent)
                }
            })
            session.isActive = true
            mediaSession = session
        } catch (_: Exception) {
        }
        probeHonorLive()
    }

    private fun createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(
                CHANNEL_ID,
                "正在播放",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "音乐播放 / MagicOS 音乐卡片 · 灵动胶囊"
                setShowBadge(false)
                enableVibration(false)
                setSound(null, null)
            }
            notificationManager?.createNotificationChannel(ch)
        }
    }

    private fun probeHonorLive() {
        val candidates = listOf(
            "com.hihonor.android.magiclive.ability.LiveViewClient",
            "com.hihonor.magicwindow.ability.LiveViewClient",
            "com.hihonor.android.livewidget.LiveView",
            "com.hihonor.systemcore.magiccapsule.CapsuleManager"
        )
        for (name in candidates) {
            try {
                val clazz = Class.forName(name)
                honorLiveClass = clazz
                honorLiveInstance = try {
                    clazz.getDeclaredConstructor(Context::class.java).apply { isAccessible = true }
                        .newInstance(context)
                } catch (_: Exception) {
                    clazz.methods.firstOrNull {
                        it.parameterCount == 1 && (it.name == "getInstance" || it.name == "get")
                    }?.invoke(null, context)
                }
                break
            } catch (_: Exception) {
            }
        }
    }

    /** 更新会话状态并返回媒体通知，由服务负责 startForeground / notify */
    fun updateState(
        playing: Boolean,
        positionMs: Long,
        durationMs: Long,
        trackTitle: String,
        trackArtist: String
    ): Notification {
        lastPlaying = playing
        lastTitle = trackTitle
        try {
            val actions =
                PlaybackState.ACTION_PLAY or
                    PlaybackState.ACTION_PAUSE or
                    PlaybackState.ACTION_PLAY_PAUSE or
                    PlaybackState.ACTION_STOP or
                    PlaybackState.ACTION_SKIP_TO_NEXT or
                    PlaybackState.ACTION_SKIP_TO_PREVIOUS or
                    PlaybackState.ACTION_SEEK_TO or
                    PlaybackState.ACTION_FAST_FORWARD or
                    PlaybackState.ACTION_REWIND

            val state = PlaybackState.Builder()
                .setActions(actions)
                .setState(
                    if (playing) PlaybackState.STATE_PLAYING else PlaybackState.STATE_PAUSED,
                    positionMs,
                    if (playing) 1f else 0f
                )
                // 自定义动作：部分 OEM 卡片会读 custom action
                .addCustomAction("play_pause", "播放/暂停",
                    if (playing) android.R.drawable.ic_media_pause else android.R.drawable.ic_media_play)
                .build()
            mediaSession?.setPlaybackState(state)

            val meta = MediaMetadata.Builder()
                .putString(MediaMetadata.METADATA_KEY_TITLE, trackTitle)
                .putString(MediaMetadata.METADATA_KEY_ARTIST, trackArtist)
                .putString(MediaMetadata.METADATA_KEY_DISPLAY_TITLE, trackTitle)
                .putString(MediaMetadata.METADATA_KEY_DISPLAY_SUBTITLE, trackArtist)
                .putLong(MediaMetadata.METADATA_KEY_DURATION, durationMs)
                .putLong(MediaMetadata.METADATA_KEY_NUM_TRACKS, 1)
                .build()
            mediaSession?.setMetadata(meta)

            // 打开 App 的意图（点击卡片）
            val launch = context.packageManager.getLaunchIntentForPackage(context.packageName)
            if (launch != null) {
                mediaSession?.setSessionActivity(
                    PendingIntent.getActivity(context, 10, launch, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
                )
            }
        } catch (_: Exception) {
        }

        pushHonorCapsule(playing, trackTitle, trackArtist, positionMs, durationMs)
        return buildNotification(playing, trackTitle, trackArtist, positionMs, durationMs)
    }

    fun notify(notification: Notification) {
        try {
            notificationManager?.notify(NOTIFICATION_ID, notification)
        } catch (_: Exception) {
        }
    }

    private fun buildNotification(
        playing: Boolean,
        title: String,
        artist: String,
        positionMs: Long,
        durationMs: Long
    ): Notification {
        val launch = context.packageManager.getLaunchIntentForPackage(context.packageName)
        val openIntent = PendingIntent.getActivity(
            context, 0, launch,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        // 用应用自己的布局替代 android.R.layout.simple_list_item_2：
        // 后者的 TwoLineListItem 在 Android 12+ 已删除，SystemUI inflate 失败
        // 会回抛 BadForegroundServiceNotificationException 杀掉应用（荣耀实测必现）。
        val compact = RemoteViews(context.packageName, R.layout.notification_compact).apply {
            setTextViewText(android.R.id.text1, title)
            setTextViewText(
                android.R.id.text2,
                "$artist · ${LyricsParser.formatTime(positionMs)}/${LyricsParser.formatTime(durationMs)}"
            )
        }

        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(context, CHANNEL_ID)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(context)
        }

        builder
            .setContentTitle(title)
            .setContentText("$artist · ${LyricsParser.formatTime(positionMs)}/${LyricsParser.formatTime(durationMs)}")
            .setSmallIcon(android.R.drawable.ic_media_play)
            .setColor(themePrimary())
            .setContentIntent(openIntent)
            .setOngoing(playing)
            .setShowWhen(false)
            .setCategory(Notification.CATEGORY_TRANSPORT)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setCustomContentView(compact)
            .setPriority(Notification.PRIORITY_LOW)
            .addAction(actionIntent(ACTION_PREV, 2, "◀◀", android.R.drawable.ic_media_previous))
            .addAction(
                actionIntent(
                    ACTION_PLAY_PAUSE, 1,
                    if (playing) "❚❚" else "▶",
                    if (playing) android.R.drawable.ic_media_pause else android.R.drawable.ic_media_play
                )
            )
            .addAction(actionIntent(ACTION_NEXT, 3, "▶▶", android.R.drawable.ic_media_next))

        try {
            val token = mediaSession?.sessionToken
            if (token != null) {
                builder.setStyle(
                    Notification.MediaStyle()
                        .setMediaSession(token)
                        .setShowActionsInCompactView(0, 1, 2)
                )
            }
        } catch (_: Exception) {
        }
        return builder.build()
    }

    /** 通知强调色随当前主题（默认 mint，主题切换后下次通知生效） */
    private fun themePrimary(): Int {
        return try {
            val prefs = context.getSharedPreferences("terminal_music_cfg", Context.MODE_PRIVATE)
            val key = prefs.getString("theme", "mint_soda") ?: "mint_soda"
            ThemeCatalog.get(key).primary
        } catch (_: Exception) {
            Color.parseColor("#35D0A5")
        }
    }

    /** 通知按钮：直接拉起服务指令（与 Callback 双保险） */
    private fun actionIntent(action: String, req: Int, title: String, icon: Int): Notification.Action {
        val intent = Intent(context, PlaybackService::class.java).setAction(action)
        val pi = PendingIntent.getService(
            context, req, intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        return Notification.Action.Builder(icon, title, pi).build()
    }

    private fun pushHonorCapsule(
        playing: Boolean,
        title: String,
        artist: String,
        positionMs: Long,
        durationMs: Long
    ) {
        val clazz = honorLiveClass ?: return
        val instance = honorLiveInstance ?: return
        try {
            val payload = hashMapOf<String, Any>(
                "type" to "music",
                "title" to title,
                "subTitle" to artist,
                "state" to if (playing) "playing" else "paused",
                "progress" to if (durationMs > 0) (positionMs * 100 / durationMs) else 0,
                "packageName" to context.packageName,
                "supportPause" to true,
                "supportNext" to true,
                "supportPrev" to true
            )
            val method = clazz.methods.firstOrNull {
                it.parameterCount >= 1 && (
                    it.name.contains("update", true) ||
                        it.name.contains("show", true) ||
                        it.name.contains("post", true) ||
                        it.name.contains("publish", true)
                    )
            }
            when (method?.parameterCount) {
                1 -> method.invoke(instance, payload)
                2 -> method.invoke(instance, "music", payload)
                else -> method?.invoke(instance, payload)
            }
        } catch (_: Exception) {
        }
    }

    fun onDestroy() {
        try {
            mediaSession?.isActive = false
            mediaSession?.release()
        } catch (_: Exception) {
        }
        mediaSession = null
        try {
            notificationManager?.cancel(NOTIFICATION_ID)
        } catch (_: Exception) {
        }
    }
}
