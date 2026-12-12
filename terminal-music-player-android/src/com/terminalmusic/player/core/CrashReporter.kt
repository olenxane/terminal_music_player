package com.terminalmusic.player.core

import android.content.Context
import android.os.Build
import java.io.File
import java.io.PrintWriter
import java.io.StringWriter
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * 崩溃自报告（诊断期保留）：把未捕获异常完整堆栈写入
 * getExternalFilesDir(null)/crash_report.txt（即 /sdcard/Android/data/包名/files/），
 * 同时记录当时正在播放的曲目与线程名，便于定位"偶发闪退"。
 * 安装幂等，链式调用系统默认处理器，崩溃行为不变。
 */
object CrashReporter {

    @Volatile
    private var installed = false

    fun install(context: Context) {
        if (installed) return
        installed = true
        val appCtx = context.applicationContext
        val previous = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, throwable ->
            try {
                // 优先外置应用目录：/sdcard/Android/data/<pkg>/files/，免 Root/adb 可拉取。
                // 注意：若应用从未触碰外置目录，files/ 父目录链此时还不存在，
                // 不 mkdirs() 直接 appendText 会静默失败（荣耀实测丢证据）。
                val dir = appCtx.getExternalFilesDir(null) ?: appCtx.filesDir
                dir.mkdirs()
                val f = File(dir, "crash_report.txt")
                val sw = StringWriter()
                throwable.printStackTrace(PrintWriter(sw))
                val track = try {
                    PlayerSession.playlist.current()?.let { "${it.title} [${it.path}]" } ?: "none"
                } catch (_: Exception) {
                    "unknown"
                }
                val playing = try {
                    PlayerSession.musicPlayer?.state?.toString() ?: "no-player"
                } catch (_: Exception) {
                    "unknown"
                }
                val stamp = SimpleDateFormat("yyyy-MM-dd HH:mm:ss.SSS", Locale.US).format(Date())
                val report =
                    "\n===== CRASH $stamp =====\n" +
                        "device=${Build.MANUFACTURER}/${Build.MODEL} sdk=${Build.VERSION.SDK_INT} (${Build.VERSION.RELEASE})\n" +
                        "thread=${thread.name} state=$playing track=$track\n" +
                        sw.toString() + "\n"
                f.appendText(report)
                // 写文件之外同步记一份 logcat：文件路径再出问题也能从 crash 缓冲区捞出证据
                android.util.Log.e("CrashReporter", report)
            } catch (writeErr: Exception) {
                // 写文件本身失败也不允许沉默——降级只记 logcat
                try {
                    android.util.Log.e(
                        "CrashReporter",
                        "写崩溃报告失败: $writeErr; 原始崩溃见下行",
                        throwable
                    )
                } catch (_: Exception) {
                }
            }
            previous?.uncaughtException(thread, throwable)
        }
    }
}
