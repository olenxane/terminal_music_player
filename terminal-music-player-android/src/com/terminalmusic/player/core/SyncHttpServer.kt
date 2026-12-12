package com.terminalmusic.player.core

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import android.os.Handler
import android.os.Looper
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.InputStream
import java.io.OutputStream
import java.net.Inet4Address
import java.net.NetworkInterface
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/**
 * 嵌入式同步接口（手机端数据源）。
 *
 * 协议（Windows 服务端主动拉取）：
 *   GET  /api/health   → {"ok":true,"name":"...","device":"..."}
 *   GET  /api/sync     → 同步包 JSON（stats / library / config 摘要 / queue）
 *   GET  /             → 简易状态页
 *
 * 仅监听局域网；由设置页控制开关与端口。
 */
class SyncHttpServer(
    private val context: Context,
    private val configStore: ConfigStore,
    private val playlistProvider: () -> com.terminalmusic.player.core.Playlist
) {

    companion object {
        private const val MAX_HEADER_BYTES = 8 * 1024
        private const val JSON_TYPE = "application/json; charset=utf-8"
        private val IPV4_RE = Regex("""\d{1,3}(\.\d{1,3}){3}""")

        /**
         * 只接受用 IP 直连的请求，拦截 DNS 重绑定后网页借用户浏览器读取数据。
         * Host 头形态：`a.b.c.d` / `a.b.c.d:port` / `localhost[:port]` / `[v6]` / `[v6]:port`。
         * 旧实现一律 substringBeforeLast(':')，无端口的 IPv6 字面量会被截坏。
         * 纯函数，便于 JVM 单测。
         */
        fun isIpHostValue(host: String?): Boolean {
            if (host.isNullOrBlank()) return false
            val raw = host.trim()
            if (raw.startsWith("[")) {
                // IPv6 字面量：方括号内是地址，端口（若有）在 ']' 之后
                val end = raw.indexOf(']')
                if (end < 0) return false
                val inner = raw.substring(1, end)
                val tail = raw.substring(end + 1)
                val tailOk = tail.isEmpty() || (tail.startsWith(":") && tail.length > 1 && tail.drop(1).all { it.isDigit() })
                return tailOk && inner.contains(':') &&
                    inner.all { it.isDigit() || it in 'a'..'f' || it in 'A'..'F' || it == ':' || it == '.' }
            }
            // 无方括号：至多一个 ':'（host:port）；多个说明是未加括号的 IPv6，按非法处理
            if (raw.count { it == ':' } > 1) return false
            val h = raw.substringBefore(':')
            return h == "localhost" || IPV4_RE.matches(h)
        }
    }

    private var serverSocket: ServerSocket? = null
    private val running = AtomicBoolean(false)
    private var acceptThread: Thread? = null
    private val mainHandler = Handler(Looper.getMainLooper())

    // 线程池随每次 start() 重建：stop() 里 shutdownNow() 之后的池不可复用，
    // 同一实例再 start() 若沿用旧池，所有请求都会被 RejectedExecutionException 丢弃
    @Volatile
    private var workers: ThreadPoolExecutor = newWorkers()

    private fun newWorkers() = ThreadPoolExecutor(
        2, 2, 30, TimeUnit.SECONDS, ArrayBlockingQueue(8),
        { r -> Thread(r, "sync-req").apply { isDaemon = true } },
        ThreadPoolExecutor.AbortPolicy()
    )

    @Volatile
    var port: Int = 8765
        private set

    fun isRunning(): Boolean = running.get()

    @Synchronized
    fun start(listenPort: Int = port): Boolean {
        if (running.get()) return true
        return try {
            if (workers.isShutdown) workers = newWorkers()
            val ss = ServerSocket(listenPort)
            serverSocket = ss
            port = listenPort
            running.set(true)
            acceptThread = Thread({ acceptLoop(ss) }, "sync-http").apply {
                isDaemon = true
                start()
            }
            true
        } catch (_: Exception) {
            running.set(false)
            false
        }
    }

    @Synchronized
    fun stop() {
        running.set(false)
        try {
            serverSocket?.close()
        } catch (_: Exception) {
        }
        serverSocket = null
        acceptThread = null
        workers.shutdownNow()
    }

    fun localAddresses(): List<String> {
        val out = ArrayList<String>()
        try {
            val enums = NetworkInterface.getNetworkInterfaces()
            while (enums.hasMoreElements()) {
                val nif = enums.nextElement()
                val addrs = nif.inetAddresses
                while (addrs.hasMoreElements()) {
                    val a = addrs.nextElement()
                    if (a is Inet4Address && !a.isLoopbackAddress) {
                        out.add(a.hostAddress ?: continue)
                    }
                }
            }
        } catch (_: Exception) {
        }
        return out
    }

    private fun acceptLoop(ss: ServerSocket) {
        while (running.get()) {
            try {
                val client: Socket = ss.accept() ?: continue
                try {
                    workers.execute { handle(client) }
                } catch (_: Exception) {
                    try { client.close() } catch (_: Exception) {}
                }
            } catch (_: Exception) {
                if (!running.get()) break
            }
        }
    }

    /** 读请求头，总长超过上限返回 null，防止慢速/超长请求耗尽内存 */
    private fun readHeaderLines(input: InputStream): List<String>? {
        val buf = ByteArrayOutputStream()
        var total = 0
        var last4 = 0
        while (true) {
            val b = input.read()
            if (b < 0) break
            if (++total > MAX_HEADER_BYTES) return null
            buf.write(b)
            last4 = (last4 shl 8) or b
            if (last4 == 0x0D0A0D0A) break
        }
        return String(buf.toByteArray(), Charsets.ISO_8859_1)
            .split("\r\n").filter { it.isNotEmpty() }
    }

    private fun isIpHost(host: String?): Boolean = isIpHostValue(host)

    private fun handle(socket: Socket) {
        try {
            socket.soTimeout = 8000
            val lines = readHeaderLines(socket.getInputStream())
            if (lines == null) {
                writeResponse(socket, "431 Request Header Fields Too Large", """{"ok":false}""", JSON_TYPE)
                return
            }
            val requestLine = lines.firstOrNull() ?: ""
            val parts = requestLine.split(" ")
            if (parts.getOrNull(0) != "GET") {
                writeResponse(socket, "405 Method Not Allowed", """{"ok":false}""", JSON_TYPE)
                return
            }
            val host = lines.drop(1).firstOrNull { it.startsWith("Host:", ignoreCase = true) }
                ?.substringAfter(':')
            if (!isIpHost(host)) {
                writeResponse(socket, "403 Forbidden", """{"ok":false,"error":"use ip address"}""", JSON_TYPE)
                return
            }
            val path = parts.getOrNull(1) ?: "/"
            val body: String
            val status: String
            val contentType: String
            when {
                path.startsWith("/api/health") -> {
                    status = "200 OK"
                    contentType = "application/json; charset=utf-8"
                    body = JSONObject().apply {
                        put("ok", true)
                        put("name", "TerminalMusicPlayer")
                        put("device", android.os.Build.MODEL ?: "unknown")
                        put("app", "1.0.0")
                    }.toString()
                }
                path.startsWith("/api/sync") -> {
                    status = "200 OK"
                    contentType = "application/json; charset=utf-8"
                    body = buildSyncPayload().toString()
                }
                path == "/" || path.startsWith("/index") -> {
                    status = "200 OK"
                    contentType = "text/html; charset=utf-8"
                    body = buildStatusHtml()
                }
                else -> {
                    status = "404 Not Found"
                    contentType = "application/json; charset=utf-8"
                    body = """{"ok":false,"error":"not found"}"""
                }
            }
            writeResponse(socket, status, body, contentType)
        } catch (_: Exception) {
        } finally {
            try {
                socket.close()
            } catch (_: Exception) {
            }
        }
    }

    private fun writeResponse(socket: Socket, status: String, body: String, contentType: String) {
        val bytes = body.toByteArray(Charsets.UTF_8)
        val header = buildString {
            append("HTTP/1.1 ").append(status).append("\r\n")
            append("Content-Type: ").append(contentType).append("\r\n")
            append("Content-Length: ").append(bytes.size).append("\r\n")
            append("Connection: close\r\n")
            append("\r\n")
        }
        val out: OutputStream = socket.getOutputStream()
        out.write(header.toByteArray(Charsets.UTF_8))
        out.write(bytes)
        out.flush()
    }

    private class PlaylistSnapshot(
        val tracks: List<com.terminalmusic.player.model.Track>,
        val queue: Set<Int>,
        val index: Int,
        val mode: com.terminalmusic.player.model.PlayMode
    )

    /** Playlist 只在主线程修改，这里切回主线程拷贝一份，避免并发修改异常 */
    private fun snapshotPlaylist(): PlaylistSnapshot {
        val take = {
            val p = playlistProvider()
            PlaylistSnapshot(p.tracks.toList(), p.queuedIndices(), p.index, p.mode)
        }
        if (Looper.myLooper() == Looper.getMainLooper()) return take()
        val ref = AtomicReference<PlaylistSnapshot?>(null)
        val latch = CountDownLatch(1)
        mainHandler.post {
            try { ref.set(take()) } finally { latch.countDown() }
        }
        latch.await(3, TimeUnit.SECONDS)
        return ref.get() ?: throw IllegalStateException("playlist snapshot timeout")
    }

    /** 同步包：Windows 服务端拉取后与本地合并 */
    fun buildSyncPayload(): JSONObject {
        val cfg = configStore.load()
        val statsFile = File(context.filesDir, "stats.json")
        val statsJson = try {
            if (statsFile.isFile) JSONObject(statsFile.readText(Charsets.UTF_8))
            else JSONObject()
        } catch (_: Exception) {
            JSONObject()
        }

        val snap = snapshotPlaylist()
        val tracksArr = JSONArray()
        snap.tracks.forEach { t ->
            tracksArr.put(JSONObject().apply {
                put("path", t.path)
                put("title", t.title)
                put("artist", t.artist)
                put("album", t.album)
                put("durationMs", t.durationMs)
            })
        }
        val queueArr = JSONArray()
        snap.queue.forEach { queueArr.put(it) }

        return JSONObject().apply {
            put("schema", 1)
            put("type", "terminal-music-player.sync")
            put("deviceId", android.os.Build.FINGERPRINT ?: "unknown")
            put("deviceModel", android.os.Build.MODEL ?: "")
            put("exportedAt", System.currentTimeMillis())
            put("stats", statsJson)
            put("library", tracksArr)
            put("queue", queueArr)
            put("currentIndex", snap.index)
            put("playMode", snap.mode.name)
            put("config", JSONObject().apply {
                put("themeKey", cfg.themeKey)
                put("volume", cfg.volume)
                put("eqEnabled", cfg.eqEnabled)
                put("eqPreset", cfg.eqPreset)
                put("eqBandsDb", JSONArray(cfg.eqBandsDb.map { it.toDouble() }))
                put("lyricsOffsetMs", cfg.lyricsOffsetMs)
                put("musicDirs", JSONArray(cfg.musicDirs))
                put("lyricsDir", cfg.lyricsDir)
            })
        }
    }

    private fun buildStatusHtml(): String {
        val ips = localAddresses().joinToString(", ").ifBlank { "未获取到局域网 IP" }
        return """
            <!DOCTYPE html>
            <html lang="zh-CN"><head><meta charset="utf-8">
            <meta name="viewport" content="width=device-width,initial-scale=1">
            <title>终端音乐 · 同步接口</title>
            <style>
            body{font-family:system-ui,sans-serif;background:#0A1814;color:#EAFFF7;padding:24px}
            h1{color:#35D0A5;font-size:20px}
            code{background:#132A23;padding:2px 6px;border-radius:4px}
            .box{background:#0F221D;border:1px solid #1D7A5F;border-radius:12px;padding:16px;margin:12px 0}
            a{color:#4BDBFA}
            </style></head><body>
            <h1>♪ 终端音乐播放器 · 同步服务</h1>
            <div class="box">本机地址：<code>$ips:$port</code></div>
            <div class="box">Windows 服务端请填写上述 IP 与端口，点击「拉取同步」。</div>
            <div class="box">
              <a href="/api/health">/api/health</a><br>
              <a href="/api/sync">/api/sync</a> — 完整同步包
            </div>
            </body></html>
        """.trimIndent()
    }
}
