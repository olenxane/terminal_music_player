package com.terminalmusic.player.audio

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.view.KeyEvent
import com.terminalmusic.player.core.PlayerSession

/**
 * 系统媒体键 / MagicOS 胶囊控制入口。
 * Notification.MediaStyle 与「音乐卡片」会走 MediaSession 的媒体键广播。
 */
class MediaButtonReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        if (intent == null) return
        val action = intent.action ?: return
        var cmd: String? = null
        if (Intent.ACTION_MEDIA_BUTTON == action) {
            val ev: KeyEvent? =
                if (Build.VERSION.SDK_INT >= 33) {
                    intent.getParcelableExtra(Intent.EXTRA_KEY_EVENT, KeyEvent::class.java)
                } else {
                    @Suppress("DEPRECATION")
                    intent.getParcelableExtra(Intent.EXTRA_KEY_EVENT)
                }
            if (ev?.action == KeyEvent.ACTION_DOWN) {
                cmd = when (ev.keyCode) {
                    KeyEvent.KEYCODE_MEDIA_PLAY -> "PLAY"
                    KeyEvent.KEYCODE_MEDIA_PAUSE -> "PAUSE"
                    KeyEvent.KEYCODE_MEDIA_STOP -> "PAUSE"
                    KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE,
                    KeyEvent.KEYCODE_HEADSETHOOK -> PlaybackService.ACTION_PLAY_PAUSE
                    KeyEvent.KEYCODE_MEDIA_NEXT -> PlaybackService.ACTION_NEXT
                    KeyEvent.KEYCODE_MEDIA_PREVIOUS -> PlaybackService.ACTION_PREV
                    else -> null
                }
            }
        } else if (action.startsWith("com.terminalmusic.player.ACTION_")) {
            cmd = action
        }
        if (cmd == null) return
        // 后台无法合法 startForegroundService，播放器存活时直接在主线程分发
        if (PlayerSession.musicPlayer != null) {
            PlayerSession.handleCommand(cmd)
        }
    }
}
