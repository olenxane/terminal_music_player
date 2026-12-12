package com.terminalmusic.player.tests

import com.terminalmusic.player.core.AtomicFile
import com.terminalmusic.player.core.LyricsCache
import com.terminalmusic.player.core.LyricsParser
import com.terminalmusic.player.core.Playlist
import com.terminalmusic.player.model.PlayMode
import com.terminalmusic.player.model.Track
import java.io.File

private fun track(title: String) = Track(
    id = title.hashCode().toLong(),
    path = "/music/$title.mp3",
    title = title,
    artist = "",
    album = "",
    durationMs = 1000L
)

private fun testPreviousRoundTrip() {
    val playlist = Playlist()
    playlist.replaceAll(listOf(track("A"), track("B"), track("C")))
    playlist.changeMode(PlayMode.SEQUENTIAL)
    playlist.jumpTo(0)

    playlist.pushBufferFromCurrent()
    check(playlist.next(false)?.title == "B")
    check(playlist.prev()?.title == "A") { "上一首没有回到历史曲目" }
    check(playlist.queueLen() == 1) { "回退后没有把当前曲插回队首" }
    check(playlist.next(false)?.title == "B") { "回退后再次下一首没有返回原曲" }
}

private fun testTimestampParsing() {
    val lines = LyricsParser.parseText("[00:01.5]第一句\n[00:02.25][00:03.250]第二句")
    check(lines.map { it.timeMs } == listOf(1500, 2250, 3250))
    check(lines.all { it.text.endsWith("句") })
}

private fun testEncodings() {
    val text = "[00:01.20]中文歌词"
    val gbk = LyricsParser.readBytes(text.toByteArray(charset("GBK")))
    check(gbk.single().text == "中文歌词") { "GBK 歌词解码失败" }
    check(gbk.single().timeMs == 1200)

    val utf16 = byteArrayOf(0xFF.toByte(), 0xFE.toByte()) + text.toByteArray(Charsets.UTF_16LE)
    check(LyricsParser.readBytes(utf16).single().text == "中文歌词") { "UTF-16 歌词解码失败" }

    val utf8Bom = byteArrayOf(0xEF.toByte(), 0xBB.toByte(), 0xBF.toByte()) +
        text.toByteArray(Charsets.UTF_8)
    check(LyricsParser.readBytes(utf8Bom).single().text == "中文歌词") { "UTF-8 BOM 解码失败" }
}

private fun testFileMatching(root: File) {
    val song = File(root, "Song.mp3").apply { writeBytes(ByteArray(0)) }
    File(root, "song.LRC").writeText("[00:01.00]精确歌词", Charsets.UTF_8)
    LyricsCache.clear()
    val exact = LyricsParser.load(null, song.absolutePath, root.absolutePath, false, 0.55f)
    check(exact.matchType == "exact") { "同名歌词未忽略大小写" }
    check(exact.lines.single().text == "精确歌词")

    check(File(root, "song.LRC").delete())
    File(root, "Artist - Song.lrc").writeText("[00:02.00]模糊歌词", Charsets.UTF_8)
    LyricsCache.clear()
    val fuzzy = LyricsParser.load(null, song.absolutePath, root.absolutePath, true, 0.5f)
    check(fuzzy.matchType == "fuzzy") { "模糊歌词匹配失败" }
    check(fuzzy.lines.single().text == "模糊歌词")
}

private fun testSequentialStopsAtEnd() {
    val playlist = Playlist()
    playlist.replaceAll(listOf(track("A"), track("B")))
    playlist.changeMode(PlayMode.SEQUENTIAL)
    playlist.jumpTo(1)
    playlist.pushBufferFromCurrent()
    check(playlist.next(auto = true) == null) { "顺序模式末尾仍在重复最后一首" }
    check(playlist.current()?.title == "B")
    check(playlist.prev()?.title == "A") { "末尾停播后上一首原地不动" }

    playlist.changeMode(PlayMode.REPEAT_ALL)
    playlist.jumpTo(1)
    check(playlist.next(auto = true)?.title == "A") { "列表循环未回到开头" }
}

private fun testHistorySurvivesRescan() {
    val playlist = Playlist()
    playlist.replaceAll(listOf(track("A"), track("B"), track("C")))
    playlist.jumpTo(0)
    playlist.pushBufferFromCurrent()
    playlist.jumpTo(2)
    // 重扫后新增曲目插到最前，旧下标全部偏移
    playlist.replaceAll(listOf(track("New"), track("A"), track("B"), track("C")), keepIndex = true)
    check(playlist.current()?.title == "C")
    check(playlist.prev()?.title == "A") { "重扫后历史栈指向了错误曲目" }
}

private fun testHistoryCapped() {
    val playlist = Playlist()
    playlist.replaceAll(listOf(track("A"), track("B")))
    repeat(Playlist.MAX_HISTORY + 50) { playlist.pushBufferFromCurrent() }
    // 每次从历史栈回退都会把当前曲插回队首，队列增长次数即历史条数
    var popped = 0
    repeat(Playlist.MAX_HISTORY + 50) {
        val before = playlist.queueLen()
        playlist.prev()
        if (playlist.queueLen() > before) popped++
    }
    check(popped == Playlist.MAX_HISTORY) { "历史栈未设上限: $popped" }
}

private fun testOffsetAndLongTimestamps() {
    val earlier = LyricsParser.parseText("[offset:+500]\n[00:02.00]句")
    check(earlier.single().timeMs == 1500) { "正 offset 应让歌词提前" }
    val later = LyricsParser.parseText("[offset:-300]\n[00:02.00]句")
    check(later.single().timeMs == 2300)
    val clamped = LyricsParser.parseText("[offset:5000]\n[00:01.00]句")
    check(clamped.single().timeMs == 0)
    val long = LyricsParser.parseText("[100:00.00]长曲目")
    check(long.single().timeMs == 6_000_000) { "三位分钟时间戳被丢弃" }
}

/**
 * peekNext 非变异窥视回归（gapless 预热的正确性前提）：
 * 必须与 next(auto) 同语义，且调用后歌单状态零变化。
 */
private fun testPeekNextMirrorsNext() {
    val playlist = Playlist()
    playlist.replaceAll(listOf(track("A"), track("B"), track("C")))

    // 顺序模式：中间有下一首，末尾 auto 无下一首
    playlist.changeMode(PlayMode.SEQUENTIAL)
    playlist.jumpTo(0)
    check(playlist.peekNext(auto = true)?.title == "B")
    playlist.jumpTo(2)
    check(playlist.peekNext(auto = true) == null) { "顺序模式末尾不应有 auto 候选" }
    // 手动语义下末尾回绕（对照 next(auto=false) 的 raw>=size 分支）
    check(playlist.peekNext(auto = false)?.title == "A")

    // 列表循环：末尾 auto 回绕到开头
    playlist.changeMode(PlayMode.REPEAT_ALL)
    playlist.jumpTo(2)
    check(playlist.peekNext(auto = true)?.title == "A") { "列表循环候选未回绕" }

    // 单曲循环：auto 候选是自己
    playlist.changeMode(PlayMode.REPEAT_ONE)
    playlist.jumpTo(1)
    check(playlist.peekNext(auto = true)?.title == "B") { "单曲循环候选应为当前曲" }

    // 随机模式：候选是 shuffleOrder 中的后继
    playlist.changeMode(PlayMode.SHUFFLE)
    playlist.jumpTo(1)
    val peeked = playlist.peekNext(auto = true)
    check(peeked != null) { "随机模式候选缺失" }
    // 与真实推进比对：next(auto=true) 的结果必须与刚才窥视的一致
    val advanced = playlist.next(auto = true)
    check(advanced?.title == peeked?.title) {
        "窥视与真实推进不一致: peek=${peeked?.title} next=${advanced?.title}"
    }

    // 队列优先：队首即候选
    val pl2 = Playlist()
    pl2.replaceAll(listOf(track("A"), track("B"), track("C")))
    pl2.changeMode(PlayMode.SEQUENTIAL)
    pl2.jumpTo(0)
    pl2.addToQueue(2)
    check(pl2.peekNext(auto = true)?.title == "C") { "队首未优先为候选" }

    // 非变异性：窥视前后 index/队列长度不变
    val pl3 = Playlist()
    pl3.replaceAll(listOf(track("A"), track("B"), track("C")))
    pl3.jumpTo(0)
    pl3.addToQueue(2)
    val idxBefore = pl3.index
    val qlenBefore = pl3.queueLen()
    repeat(5) { pl3.peekNext(auto = true) }
    check(pl3.index == idxBefore && pl3.queueLen() == qlenBefore) { "peekNext 产生了状态变异" }
}

/**
 * AutoEq 解析回归（对照 python mp/autoeq.py 语义）：
 * 类型映射、HP/LP 增益归零、不支持类型跳过、序列化往返。
 */
private fun testAutoEqParsing() {
    val text = """
        Preamp: -6.1 dB
        Filter 1: ON PK Fc 21 Hz Gain -2.0 dB Q 0.70
        Filter 2: ON LSC Fc 105 Hz Gain 3.2 dB Q 0.70
        Filter 3: ON HP Fc 20 Hz
        Filter 4: ON HSC Fc 10000 Hz Gain -1.5 dB Q 0.70
        Filter 5: ON LP Fc 18000 Hz Q 0.7
        Filter 6: ON NO Fc 500 Hz Gain -3.0 dB Q 2.0
        Filter 7: OFF PK Fc 1000 Hz Gain 1.0 dB Q 1.0
    """.trimIndent()
    val r = com.terminalmusic.player.dsp.AutoEqParser.parse(text)
    check(kotlin.math.abs(r.preampDb - (-6.1)) < 1e-9) { "preamp 解析失败: ${r.preampDb}" }
    // 引擎已支持 notch/bandpass/allpass（对照 python _TYPE_MAP，_SKIP_TYPES 为空）：
    // NO 保留为 notch；仅 OFF 行被忽略并计入 warnings。
    check(r.bands.size == 6) { "应有 6 段（NO 保留为 notch、OFF 忽略），实际 ${r.bands.size}" }
    check(r.bands[0].type == "peaking" && r.bands[0].freq == 21.0 && r.bands[0].gainDb == -2.0)
    check(r.bands[1].type == "lowshelf")
    check(r.bands[2].type == "highpass" && r.bands[2].gainDb == 0.0) { "HP 增益应归零" }
    check(r.bands[3].type == "highshelf")
    check(r.bands[4].type == "lowpass" && r.bands[4].gainDb == 0.0) { "LP 增益应归零" }
    check(r.bands[5].type == "notch" && r.bands[5].gainDb == 0.0) { "NO 应为 notch 且增益归零" }
    // OFF 行形如 Filter N: 但不匹配 ON 模式 → 计入 warnings，而不是静默丢弃
    check(r.warnings.any { it.contains("OFF") }) { "OFF 行未计入 warnings: ${r.warnings}" }

    // 序列化往返
    val encoded = com.terminalmusic.player.dsp.EqSpecResolver.encodeBands(r.bands)
    val decoded = com.terminalmusic.player.dsp.EqSpecResolver.decodeBands(encoded)
    check(decoded.size == r.bands.size) { "序列化往返段数不一致" }
    check(decoded.zip(r.bands).all { (a, b) ->
        a.freq == b.freq && a.gainDb == b.gainDb && a.q == b.q && a.type == b.type
    }) { "序列化往返内容不一致" }

    // 缺省 Q 回退 0.707
    val noQ = com.terminalmusic.player.dsp.AutoEqParser.parse("Filter 1: ON PK Fc 1000 Hz Gain 2.0 dB")
    check(noQ.bands.single().q == 0.707) { "缺省 Q 未回退: ${noQ.bands.single().q}" }

    // 空文本 → 无段
    check(com.terminalmusic.player.dsp.AutoEqParser.parse("nothing here").bands.isEmpty())
}

/**
 * 限幅器低频回归（P0-1）：单调队列容量曾只有 winSize+2 且当线性数组用，
 * 低频纯音（窗内峰值缓慢下降 → 只入队不弹尾）下 dqTail 单调增长，累计入队数一超容量就
 * ArrayIndexOutOfBounds，被 ChainAudioProcessor 的异常隔离吞掉 = 限幅器静默失效。
 * 此前测试向量只含宽带噪声和 1kHz 以上正弦，永远走不到这个分支。
 */
private fun testLimiterLowFrequencyStable() {
    val twoPi = 2.0 * Math.PI
    for (fs in listOf(44100, 48000)) {
        for (truePeak in listOf(true, false)) {
            for (f in listOf(20.0, 40.0, 60.0, 80.0)) {
                for (blk in listOf(512, 1024, 4096, 8192)) {
                    val lim = com.terminalmusic.player.dsp.SoftLimiter(
                        fs = fs, channels = 2, thresholdDb = -0.5, releaseMs = 150.0, truePeak = truePeak
                    )
                    val buf = FloatArray(blk * 2)
                    var n0 = 0
                    for (b in 0 until 40) {
                        for (i in 0 until blk) {
                            val v = (1.2 * Math.sin(twoPi * f * (n0 + i) / fs)).toFloat()
                            buf[2 * i] = v
                            buf[2 * i + 1] = v
                        }
                        n0 += blk
                        // 不得抛异常（越界会让限幅器静默失效）
                        lim.processInPlace(buf, blk)
                        // 前瞻软限幅：稳态输出不得越过天花板（-0.5dB ≈ 0.944）；
                        // 起始 2 块含前瞻延迟线冲刷与释放收敛，从第 3 块起检查
                        if (b >= 2) {
                            var mx = 0f
                            for (s in buf) mx = maxOf(mx, Math.abs(s))
                            check(mx <= 0.944f + 1e-3f) {
                                "限幅器输出越过天花板: fs=$fs tp=$truePeak f=${f}Hz blk=$blk peak=$mx"
                            }
                        }
                    }
                }
            }
        }
    }
}

/**
 * 限幅器软膝增益（P0-2）：与 python _soft_knee_gain 同口径——
 * 直通区 / 对数域二次膝 / 指数渐近段，全段单调且 C¹ 连续，输出严格不超过 threshold。
 */
private fun testSoftKneeGain() {
    val th = 0.9440608762859234 // -0.5 dB
    val knee = 3.0
    val kneeLower = th * Math.pow(10.0, -knee / 20.0)
    val g = { p: Double -> com.terminalmusic.player.dsp.SoftLimiter.softKneeGain(p, th, knee) }
    check(g(kneeLower * 0.99) == 1.0) { "膝下应直通" }
    check(g(kneeLower) == 1.0) { "膝下边界应直通" }
    // 单调不增 + 输出不超阈值
    var prev = 1.0
    var p = kneeLower
    while (p < 6.0) {
        val gain = g(p)
        check(gain <= prev + 1e-12) { "增益非单调: peak=$p gain=$gain prev=$prev" }
        check(p * gain <= th + 1e-9) { "输出越过阈值: peak=$p out=${p * gain}" }
        prev = gain
        p *= 1.003
    }
    // 阈值处两侧连续
    val below = g(th * (1 - 1e-9))
    val above = g(th * (1 + 1e-9))
    check(Math.abs(below - above) < 1e-6) { "阈值处不连续: $below vs $above" }
    // 与 python mp.limiter._soft_knee_gain 逐点对拍（numpy 现算，th=-0.5dB, knee=3）：
    // 覆盖膝下 / 对数二次膝 / 指数渐近三段
    val ref = listOf(
        0.7 to 0.9984510575377342,
        0.8 to 0.9768695892840139,
        0.944 to 0.917305508609622,
        1.0 to 0.8874217645708126,
        2.0 to 0.4715031266597629
    )
    for ((peak, want) in ref) {
        val got = g(peak)
        check(Math.abs(got - want) < 1e-12) { "peak=$peak 增益偏离 python: got=$got want=$want" }
    }
}

/** Host 头 IP 校验（含 IPv6 字面量、带/不带端口） */
private fun testSyncHostCheck() {
    val ok = listOf("192.168.1.5", "192.168.1.5:8765", "localhost", "localhost:8765", "[::1]", "[::1]:8765",
        "[fe80::1]:8765")
    val bad = listOf("example.com", "example.com:8765", "::1", "fe80::1:8765", "[::1", "", "1.2.3", "evil.com:80:1")
    for (h in ok) check(com.terminalmusic.player.core.SyncHttpServer.isIpHostValue(h)) { "应放行: $h" }
    for (h in bad) check(!com.terminalmusic.player.core.SyncHttpServer.isIpHostValue(h)) { "应拦截: $h" }
}

private fun testAtomicFile(root: File) {
    val f = File(root, "stats.json")
    val af = AtomicFile(f)
    check(af.readOrNull() == null)
    af.write("{\"a\":1}".toByteArray())
    af.write("{\"a\":2}".toByteArray())
    check(String(af.readOrNull()!!) == "{\"a\":2}")
    check(!File(root, "stats.json.tmp").exists()) { "临时文件未清理" }
}

/**
 * 音量块内斜坡回归（对照 python player 回调的 vol_ramp 语义）：
 *  1. 音量不变时增益恒定（无斜坡伪影）
 *  2. 音量阶跃变更后，第一个块内增益从旧值向目标值单调爬升，
 *     且块首不跳变（首帧增益≈旧值，避免 zipper noise 的源头跳变）
 *  3. 经过 VOL_RAMP_MS 时长的总帧数后增益收敛到目标
 */
private fun testVolumeRamp() {
    val proc = com.terminalmusic.player.dsp.VolumeSoftClipProcessor()
    val fmt = androidx.media3.common.audio.AudioProcessor.AudioFormat(
        44100, 1, androidx.media3.common.C.ENCODING_PCM_16BIT
    )
    proc.configure(fmt)
    // 初始音量即处理器默认 0.8：让初始斜坡状态落定（首个块即恒定增益）
    proc.volume = 0.8f

    fun feedAndRead(frames: Int, amp: Float): FloatArray {
        val inBuf = java.nio.ByteBuffer.allocateDirect(frames * 2)
            .order(java.nio.ByteOrder.LITTLE_ENDIAN)
        val v = (amp * 32767).toInt().toShort()
        repeat(frames) { inBuf.putShort(v) }
        inBuf.flip()
        proc.queueInput(inBuf)
        val out = proc.getOutput().order(java.nio.ByteOrder.LITTLE_ENDIAN)
        val res = FloatArray(frames)
        for (i in 0 until frames) res[i] = out.getShort() / 32768f
        return res
    }

    // 稳态：连续两块增益恒定且等于音量 0.8（软削波直通区内 0.5 幅度无损）
    val a = feedAndRead(512, 0.5f)
    val gainA = a[0] / 0.5f
    check(kotlin.math.abs(gainA - 0.8f) < 0.01f) { "稳态增益异常: $gainA" }
    val b = feedAndRead(512, 0.5f)
    check(kotlin.math.abs(b[0] - b[511]) < 1e-4f) { "音量未变时块内出现斜坡" }

    // 阶跃 0.8 → 1.2：150ms@44100 = 6615 帧收敛。块长 512 时首块应为斜坡
    proc.volume = 1.2f
    val c = feedAndRead(512, 0.5f)
    val g0 = c[0] / 0.5f
    val gLast = c[511] / 0.5f
    check(kotlin.math.abs(g0 - 0.8f) < 0.01f) { "块首增益应从旧值起步: $g0" }
    check(gLast > g0 + 0.01f) { "块内增益未爬升: $g0 -> $gLast" }
    for (i in 1 until 512) {
        check(c[i] >= c[i - 1] - 1e-6f) { "增益非单调: idx=$i" }
    }
    // 继续喂满收敛所需帧数（含首块已走的 512）
    var fed = 512
    while (fed < 7000) {
        feedAndRead(512, 0.5f)
        fed += 512
    }
    val d = feedAndRead(512, 0.5f)
    val gd = d[0] / 0.5f
    check(kotlin.math.abs(gd - 1.2f) < 0.01f) { "收敛后增益应达目标: $gd" }
    proc.flush()
}

/**
 * ReplayGain 标签解析回归（对照 python _parse_rg_gain/ffmpeg 提取语义）：
 * 构造最小 ID3v2 TXXX（MP3 路径）与 FLAC vorbis comment 头部夹具，
 * 验证 tag 提取、大小写键名、dB 后缀容忍、缺失返回 null。
 */
private fun testReplayGainParsing(root: File) {
    // ---- ID3v2.3 TXXX（ISO-8859-1 编码，description=replaygain_track_gain）----
    fun buildId3(desc: String, value: String): ByteArray {
        val enc = byteArrayOf(0) // ISO-8859-1
        val body = enc + desc.toByteArray(Charsets.ISO_8859_1) + byteArrayOf(0) +
            value.toByteArray(Charsets.ISO_8859_1)
        val frameHeader = "TXXX".toByteArray(Charsets.ISO_8859_1) +
            byteArrayOf(
                (body.size shr 24).toByte(), (body.size shr 16).toByte(),
                (body.size shr 8).toByte(), body.size.toByte()
            ) + byteArrayOf(0, 0) // flags
        val frames = frameHeader + body
        // syncsafe 尺寸
        val sz = frames.size
        val header = byteArrayOf(
            'I'.code.toByte(), 'D'.code.toByte(), '3'.code.toByte(),
            3, 0, 0,
            ((sz shr 21) and 0x7F).toByte(), ((sz shr 14) and 0x7F).toByte(),
            ((sz shr 7) and 0x7F).toByte(), (sz and 0x7F).toByte()
        )
        return header + frames + ByteArray(64) // 尾部填充点音频数据
    }

    val mp3File = File(root, "rg_test.mp3")
    mp3File.writeBytes(buildId3("replaygain_track_gain", "-7.20 dB"))
    val v1 = parseRg(mp3File)
    check(v1 != null && kotlin.math.abs(v1 - (-7.20)) < 1e-9) { "ID3 TXXX 解析失败: $v1" }

    // 大写 description + 无 dB 后缀
    mp3File.writeBytes(buildId3("REPLAYGAIN_TRACK_GAIN", "+3.5"))
    val v2 = parseRg(mp3File)
    check(v2 != null && kotlin.math.abs(v2 - 3.5) < 1e-9) { "大写/无后缀解析失败: $v2" }

    // 不含 RG 帧 → null
    mp3File.writeBytes(buildId3("title", "some song"))
    check(parseRg(mp3File) == null) { "无 RG 帧应返回 null" }

    // ---- FLAC vorbis comment ----
    fun buildFlac(gainEntry: String?): ByteArray {
        val vendor = "test".toByteArray(Charsets.UTF_8)
        val entries = mutableListOf<String>()
        entries.add("TITLE=x")
        if (gainEntry != null) entries.add(gainEntry)
        val body = java.io.ByteArrayOutputStream()
        fun u32le(v: Int) {
            body.write(byteArrayOf(
                v.toByte(), (v shr 8).toByte(), (v shr 16).toByte(), (v shr 24).toByte()
            ))
        }
        u32le(vendor.size); body.write(vendor)
        u32le(entries.size)
        for (e in entries) {
            val eb = e.toByteArray(Charsets.UTF_8)
            u32le(eb.size); body.write(eb)
        }
        val vc = body.toByteArray()
        // metadata block header: type=4 (vorbis comment) + 24bit 长度；STREAMINFO 省略
        // （parser 从 pos=4 直接遍历 block——首个 block 就作为 vorbis comment 即可）
        val bh = byteArrayOf(
            4, (vc.size shr 16).toByte(), (vc.size shr 8).toByte(), vc.size.toByte()
        )
        return "fLaC".toByteArray(Charsets.ISO_8859_1) + bh + vc
    }

    val flacFile = File(root, "rg_test.flac")
    flacFile.writeBytes(buildFlac("REPLAYGAIN_TRACK_GAIN=-5.43 dB"))
    val v3 = parseRg(flacFile)
    check(v3 != null && kotlin.math.abs(v3 - (-5.43)) < 1e-9) { "FLAC vorbis 解析失败: $v3" }

    flacFile.writeBytes(buildFlac(null))
    check(parseRg(flacFile) == null) { "无 RG 条目应返回 null" }

    // 未知格式 → null
    File(root, "rg_test.bin").writeBytes(ByteArray(128) { 0x55 })
    check(parseRg(File(root, "rg_test.bin")) == null) { "未知格式应返回 null" }
}

/** 读文件头并走 ReplayGainReader 的解析入口（IO 与解析分离后可直接 JVM 单测） */
private fun parseRg(file: File): Double? =
    com.terminalmusic.player.audio.ReplayGainReader.parseHead(file.readBytes())

fun main() {
    testPreviousRoundTrip()
    testSequentialStopsAtEnd()
    testHistorySurvivesRescan()
    testHistoryCapped()
    testPeekNextMirrorsNext()
    testAutoEqParsing()
    testOffsetAndLongTimestamps()
    testTimestampParsing()
    testEncodings()
    testVolumeRamp()
    testLimiterLowFrequencyStable()
    testSoftKneeGain()
    testSyncHostCheck()
    val temp = File(System.getProperty("java.io.tmpdir"), "tmp-lyrics-regression")
    if (temp.exists()) temp.deleteRecursively()
    check(temp.mkdirs())
    try {
        testFileMatching(temp)
        testAtomicFile(temp)
        testReplayGainParsing(temp)
    } finally {
        temp.deleteRecursively()
    }
    println("PASS: 17 组回归测试")
}
