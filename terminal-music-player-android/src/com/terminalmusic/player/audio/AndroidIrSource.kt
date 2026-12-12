package com.terminalmusic.player.audio

import android.content.Context
import android.net.Uri
import com.terminalmusic.player.dsp.IrData
import com.terminalmusic.player.dsp.IrSource
import com.terminalmusic.player.dsp.WavReader
import java.io.File
import java.util.concurrent.ConcurrentHashMap

/**
 * 卷积器脉冲响应来源（对照 mp/convolver.py resolve_ir_path 的三种解析）：
 *  1. `content://` SAF/MediaStore URI
 *  2. 内置 IR：APK assets/ir/ 下的 WAV——配置里写 `assets\ir\01_crystal_clear.wav`
 *     （Windows 写法，反斜杠也认）或直接写文件名都会命中
 *  3. 绝对文件路径
 *
 * 解码结果按路径缓存（IR 只读且不大）：热重载配置时不重复读盘/解析。
 */
class AndroidIrSource(context: Context) : IrSource {
    private val appContext = context.applicationContext
    private val cache = ConcurrentHashMap<String, IrData>()

    override fun load(path: String): IrData? {
        val key = path.trim()
        if (key.isEmpty()) return null
        cache[key]?.let { return it }
        val bytes = readBytes(key) ?: return null
        val data = WavReader.parse(bytes) ?: return null
        cache[key] = data
        return data
    }

    private fun readBytes(path: String): ByteArray? {
        try {
            if (path.startsWith("content://")) {
                return appContext.contentResolver.openInputStream(Uri.parse(path))?.use { it.readBytes() }
            }
            val norm = path.replace('\\', '/')
            // 内置 IR：assets/ir/<name> 或裸文件名
            val name = if (norm.contains("assets/ir/")) norm.substringAfterLast("assets/ir/")
            else if (!norm.contains('/')) norm else null
            if (name != null) {
                try {
                    return appContext.assets.open("ir/$name").use { it.readBytes() }
                } catch (_: Exception) {
                    // 不是内置名，继续尝试文件路径
                }
            }
            val f = File(path)
            if (f.isFile) return f.readBytes()
        } catch (_: Exception) {
        }
        return null
    }

    companion object {
        /** 列出 APK 内置 IR 文件名（设置页下拉用） */
        fun listBuiltin(context: Context): List<String> = try {
            context.applicationContext.assets.list("ir")?.filter { it.endsWith(".wav", ignoreCase = true) }
                ?.sorted() ?: emptyList()
        } catch (_: Exception) {
            emptyList()
        }
    }
}
