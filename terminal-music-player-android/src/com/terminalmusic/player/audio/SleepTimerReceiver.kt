package com.terminalmusic.player.audio

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.widget.Toast
import com.terminalmusic.player.core.DeviceShutdown
import com.terminalmusic.player.core.PlayerSession
import com.terminalmusic.player.core.SleepTimer

class SleepTimerReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        if (intent?.action != SleepTimer.ACTION_FIRE) return
        val shutdown = SleepTimer.consumeShutdownOption(context)

        PlayerSession.musicPlayer?.let { player ->
            try { player.stop() } catch (_: Exception) {}
            try { player.release() } catch (_: Exception) {}
        }
        PlayerSession.musicPlayer = null
        try { PlayerSession.onAppCloseRequested?.invoke() } catch (_: Exception) {}
        try { context.stopService(Intent(context, PlaybackService::class.java)) } catch (_: Exception) {}

        if (shutdown && !DeviceShutdown.request(context)) {
            Toast.makeText(
                context,
                "已关闭播放器；此设备未授予系统/Root 关机权限",
                Toast.LENGTH_LONG
            ).show()
        }
    }
}
