package com.terminalmusic.player.core

import android.content.Context
import android.os.PowerManager

/** 普通应用无系统关机权限；仅系统签名或 Root 设备能真正执行。 */
object DeviceShutdown {
    fun request(context: Context): Boolean {
        try {
            val power = context.getSystemService(Context.POWER_SERVICE) as PowerManager
            // 隐藏 API 签名为 shutdown(confirm, reason, wait)
            power.javaClass.getMethod(
                "shutdown",
                Boolean::class.javaPrimitiveType,
                String::class.java,
                Boolean::class.javaPrimitiveType
            ).invoke(power, false, null, false)
            return true
        } catch (_: Exception) {
        }
        return try {
            val proc = Runtime.getRuntime().exec(arrayOf("su", "-c", "reboot -p"))
            // 用户拒绝 Root 时 su 返回非 0，不能当成功
            val done = proc.waitFor(5, java.util.concurrent.TimeUnit.SECONDS)
            val ok = done && proc.exitValue() == 0
            if (!done) proc.destroy()
            ok
        } catch (_: Exception) {
            false
        }
    }
}
