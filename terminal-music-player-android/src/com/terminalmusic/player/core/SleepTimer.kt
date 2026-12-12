package com.terminalmusic.player.core

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import com.terminalmusic.player.audio.SleepTimerReceiver

/** 使用系统闹钟保存定时关闭状态，应用退到后台后仍能触发。 */
object SleepTimer {
    const val ACTION_FIRE = "com.terminalmusic.player.ACTION_SLEEP_TIMER"
    private const val PREFS = "terminal_music_sleep_timer"
    private const val KEY_END_AT = "end_at"
    private const val KEY_SHUTDOWN = "shutdown"
    private const val REQUEST_CODE = 8201

    fun schedule(context: Context, minutes: Int, shutdown: Boolean): Boolean {
        val endAt = System.currentTimeMillis() + minutes.coerceIn(1, 1440) * 60_000L
        prefs(context).edit()
            .putLong(KEY_END_AT, endAt)
            .putBoolean(KEY_SHUTDOWN, shutdown)
            .apply()
        return scheduleAt(context, endAt)
    }

    fun restore(context: Context) {
        val endAt = endAt(context)
        if (endAt > System.currentTimeMillis()) scheduleAt(context, endAt)
        else cancel(context)
    }

    fun cancel(context: Context) {
        val manager = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        manager.cancel(alarmIntent(context))
        prefs(context).edit().clear().apply()
    }

    fun consumeShutdownOption(context: Context): Boolean {
        val shutdown = prefs(context).getBoolean(KEY_SHUTDOWN, false)
        prefs(context).edit().clear().apply()
        return shutdown
    }

    fun remainingMs(context: Context): Long =
        (endAt(context) - System.currentTimeMillis()).coerceAtLeast(0L)

    fun shouldShutdown(context: Context): Boolean =
        remainingMs(context) > 0L && prefs(context).getBoolean(KEY_SHUTDOWN, false)

    private fun endAt(context: Context): Long = prefs(context).getLong(KEY_END_AT, 0L)

    private fun prefs(context: Context) =
        context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    private fun alarmIntent(context: Context): PendingIntent {
        val intent = Intent(context, SleepTimerReceiver::class.java).setAction(ACTION_FIRE)
        return PendingIntent.getBroadcast(
            context,
            REQUEST_CODE,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
    }

    /** @return false 表示 OEM/系统未授权精确闹钟，已降级为允许 Doze 的非精确闹钟。 */
    private fun scheduleAt(context: Context, endAt: Long): Boolean {
        val manager = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        val alarm = alarmIntent(context)
        val canBeExact = Build.VERSION.SDK_INT < 31 || try {
            manager.canScheduleExactAlarms()
        } catch (_: Exception) {
            false
        }
        return try {
            if (canBeExact) {
                manager.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, endAt, alarm)
            } else {
                manager.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, endAt, alarm)
            }
            canBeExact
        } catch (_: SecurityException) {
            manager.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, endAt, alarm)
            false
        }
    }
}
