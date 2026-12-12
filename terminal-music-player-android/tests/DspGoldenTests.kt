package com.terminalmusic.player.tests

import com.terminalmusic.player.dsp.Biquad
import com.terminalmusic.player.dsp.Equalizer
import java.io.File
import kotlin.math.abs

/**
 * 黄金向量对拍测试：Kotlin DSP 实现 vs Python 参考实现（mp/equalizer.py）输出。
 *
 * 向量由 tools/gen_golden_vectors.py 生成，存于 tests/vectors/eq/<case>/。
 * 每个用例做三层验证：
 *  1. 系数路径：Kotlin 自建 RBJ 系数 vs scipy SOS 系数（sos.npy）——隔离滤波器设计差异
 *  2. 单块处理：Kotlin Equalizer 单块输出 vs Python process() 输出
 *  3. 流式分块：同输入按不规则块大小分块喂入，输出必须与单块一致（zi 状态推进验证）
 */

// ---------- .npy 读取（v1.0, little-endian float32/float64, C-order） ----------
private class Npy(val shape: IntArray, val isF8: Boolean, val data: DoubleArray)

private fun readNpy(file: File): Npy {
    val bytes = file.readBytes()
    require(bytes.size > 10 && bytes[0] == 0x93.toByte() && bytes[1] == 'N'.code.toByte()) {
        "非 npy 文件: $file"
    }
    val major = bytes[6].toInt()
    var pos: Int
    val headerLen: Int
    if (major == 1) {
        headerLen = (bytes[8].toInt() and 0xFF) or ((bytes[9].toInt() and 0xFF) shl 8)
        pos = 10
    } else {
        headerLen = (bytes[8].toInt() and 0xFF) or ((bytes[9].toInt() and 0xFF) shl 8) or
            ((bytes[10].toInt() and 0xFF) shl 16) or ((bytes[11].toInt() and 0xFF) shl 24)
        pos = 12
    }
    val header = String(bytes, pos, headerLen, Charsets.UTF_8)
    pos += headerLen
    val descr = Regex("'descr'\\s*:\\s*'([^']+)'").find(header)!!.groupValues[1]
    val shapeStr = Regex("'shape'\\s*:\\s*\\(([^)]*)\\)").find(header)!!.groupValues[1]
    val shape = shapeStr.split(",").mapNotNull { it.trim().toIntOrNull() }.toIntArray()
    check(!Regex("'fortran_order'\\s*:\\s*True").containsMatchIn(header)) { "不支持 fortran order" }
    val count = shape.reduceOrNull { a, b -> a * b } ?: 0
    val isF8 = descr == "<f8"
    check(descr == "<f8" || descr == "<f4") { "不支持的 dtype: $descr" }
    val data = DoubleArray(count)
    val itemSize = if (isF8) 8 else 4
    val buf = java.nio.ByteBuffer.wrap(bytes, pos, count * itemSize)
        .order(java.nio.ByteOrder.LITTLE_ENDIAN)
    for (i in 0 until count) {
        data[i] = if (isF8) buf.getDouble() else buf.getFloat().toDouble()
    }
    return Npy(shape, isF8, data)
}

// ---------- 极简 spec.json 字段提取（扁平结构专用） ----------
private fun jsonNumbers(text: String, key: String): List<Double>? {
    val m = Regex("\"$key\"\\s*:\\s*\\[([^]]*)\\]").find(text) ?: return null
    val body = m.groupValues[1].trim()
    if (body.isEmpty()) return emptyList()
    return body.split(",").map { it.trim().toDouble() }
}

private fun jsonStrings(text: String, key: String): List<String>? {
    val m = Regex("\"$key\"\\s*:\\s*\\[([^]]*)\\]").find(text) ?: return null
    return Regex("\"([^\"]*)\"").findAll(m.groupValues[1]).map { it.groupValues[1] }.toList()
}

private fun jsonNumber(text: String, key: String): Double? {
    val m = Regex("\"$key\"\\s*:\\s*(-?[0-9.eE+-]+)").find(text) ?: return null
    return m.groupValues[1].toDouble()
}

// ---------- 对拍核心 ----------
private class CaseResult(val name: String, val maxDiffSingle: Double, val maxDiffChunk: Double, val maxDiffCoeff: Double)

private fun runCase(dir: File): CaseResult {
    val specText = File(dir, "spec.json").readText(Charsets.UTF_8)
    val fs = jsonNumber(specText, "fs")!!.toInt()
    val channels = jsonNumber(specText, "channels")!!.toInt()
    val bandsDb = jsonNumbers(specText, "bands_db")!!
    val qValues = jsonNumbers(specText, "q_values")
    val centerHz = jsonNumbers(specText, "center_hz")
    val bandTypes = jsonStrings(specText, "band_types")
    val preampDb = jsonNumber(specText, "preamp_db") ?: 0.0
    val tolerance = jsonNumber(specText, "tolerance") ?: 1e-5

    val input = readNpy(File(dir, "input.npy"))
    val expected = readNpy(File(dir, "output.npy"))
    val nFrames = input.shape[0]
    check(input.shape[1] == channels) { "${dir.name}: 输入声道数与 spec 不符" }
    check(expected.shape[0] == nFrames)

    // (n, ch) 行主序 → 交错布局（行主序本身就是交错：frame0 ch0, frame0 ch1, …）
    val inInterleaved = FloatArray(input.data.size) { input.data[it].toFloat() }

    // ---- 1. 系数路径对拍：Kotlin 自建系数 vs scipy sos.npy ----
    var maxDiffCoeff = 0.0
    val sosFile = File(dir, "sos.npy")
    if (sosFile.exists()) {
        val sos = readNpy(sosFile)
        // 用 Kotlin 系数构造同规格 EQ，逐节比较频率响应替代直接比系数：
        // 更稳的做法是直接比冲激响应——构造 delta 输入过两条链
        val probe = DoubleArray(512).also { it[0] = 1.0 }
        // scipy 系数链（手工逐节）
        val rows = sos.shape[0]
        val refOut = probe.copyOf()
        // 手工逐节滤波（与 Kotlin Biquad 相同的 DF2T）
        for (r in 0 until rows) {
            val bq = Biquad.fromSosRow(DoubleArray(6) { sos.data[r * 6 + it] })
            for (i in refOut.indices) refOut[i] = bq.process(refOut[i])
        }
        // Kotlin 自建系数链
        val ktEq = Equalizer(
            fs = fs, bandsDb = bandsDb.map { it.toFloat() },
            qValues = qValues?.map { it.toFloat() }, channels = 1,
            centerHz = centerHz, bandTypes = bandTypes, preampDb = 0.0
        )
        val ktOut = ktEq.processMonoDouble(probe.copyOf())
        // preamp 不参与系数比较（属于增益级而非滤波器），上面 preampDb=0.0 已排除
        val len = minOf(refOut.size, ktOut.size)
        for (i in 0 until len) maxDiffCoeff = maxOf(maxDiffCoeff, abs(refOut[i] - ktOut[i]))
    }

    // ---- 2. 单块处理对拍 ----
    val eq = Equalizer(
        fs = fs, bandsDb = bandsDb.map { it.toFloat() },
        qValues = qValues?.map { it.toFloat() }, channels = channels,
        centerHz = centerHz, bandTypes = bandTypes, preampDb = preampDb
    )
    val out = inInterleaved.copyOf()
    eq.processInPlace(out, nFrames)
    var maxDiffSingle = 0.0
    var maxDiffIdx = -1
    var nBad = 0
    for (i in out.indices) {
        val d = abs(out[i].toDouble() - expected.data[i])
        if (d > maxDiffSingle) { maxDiffSingle = d; maxDiffIdx = i }
        if (d > tolerance) nBad++
    }
    if (maxDiffSingle > tolerance) {
        val f = if (maxDiffIdx >= 0) maxDiffIdx / channels else -1
        val c = if (maxDiffIdx >= 0) maxDiffIdx % channels else -1
        println("  [diag] ${dir.name}: 超差样本 $nBad/${out.size}，首峰位于 frame=$f ch=$c " +
            "kt=${if (maxDiffIdx>=0) out[maxDiffIdx] else 0} py=${if (maxDiffIdx>=0) expected.data[maxDiffIdx] else 0}")
        // 前若干样本对比（看趋势：从一开始就错还是发散）
        val probeN = minOf(6, nFrames)
        for (pf in 0 until probeN) {
            val i0 = pf * channels
            println(String.format("  [diag] f=%d kt=%.8f/%.8f py=%.8f/%.8f",
                pf, out[i0], if (channels>1) out[i0+1] else 0f,
                expected.data[i0], if (channels>1) expected.data[i0+1] else 0.0))
        }
    }

    // ---- 3. 流式分块一致性：不规则块大小（1000/3000/余量），结果须与单块一致 ----
    val eq2 = Equalizer(
        fs = fs, bandsDb = bandsDb.map { it.toFloat() },
        qValues = qValues?.map { it.toFloat() }, channels = channels,
        centerHz = centerHz, bandTypes = bandTypes, preampDb = preampDb
    )
    val outChunk = inInterleaved.copyOf()
    var posFrames = 0
    val chunkSizes = listOf(1000, 3000)
    var ci = 0
    while (posFrames < nFrames) {
        val n = if (ci < chunkSizes.size) chunkSizes[ci] else nFrames - posFrames
        val take = minOf(n, nFrames - posFrames)
        // 就地处理子区间：拷贝-处理-写回（processInPlace 处理整数组，
        // 子块用临时数组模拟管线中的独立缓冲）
        val tmp = FloatArray(take * channels)
        System.arraycopy(outChunk, posFrames * channels, tmp, 0, tmp.size)
        eq2.processInPlace(tmp, take)
        System.arraycopy(tmp, 0, outChunk, posFrames * channels, tmp.size)
        posFrames += take
        ci++
    }
    var maxDiffChunk = 0.0
    for (i in out.indices) {
        maxDiffChunk = maxOf(maxDiffChunk, abs(outChunk[i].toDouble() - expected.data[i]))
    }

    return CaseResult(dir.name, maxDiffSingle, maxDiffChunk, maxDiffCoeff).also {
        check(maxDiffSingle <= tolerance) {
            "${dir.name}: 单块输出偏差 $maxDiffSingle 超过容差 $tolerance"
        }
        check(maxDiffChunk <= tolerance) {
            "${dir.name}: 分块流式偏差 $maxDiffChunk 超过容差 $tolerance"
        }
        check(maxDiffCoeff <= tolerance) {
            "${dir.name}: 自建系数冲激响应偏差 $maxDiffCoeff 超过容差 $tolerance"
        }
    }
}

fun main(args: Array<String>) {
    val root = if (args.isNotEmpty()) File(args[0]) else File("tests/vectors")
    testDspGolden(root)
    testModuleGolden(root)
    testExtModuleGolden(root)
    testLoudnessGolden(root)
    println("PASS: DSP 黄金向量对拍全部通过")
}

// ---------- 效果模块对拍（vbe/exciter/widener/limiter） ----------

private fun testModuleGolden(vectorsRoot: File) {
    println("效果模块对拍：")
    for (module in listOf("vbe", "exciter", "widener", "limiter")) {
        val modRoot = File(vectorsRoot, module)
        if (!modRoot.isDirectory) continue
        val cases = modRoot.listFiles { f -> f.isDirectory }?.sortedBy { it.name } ?: continue
        for (dir in cases) {
            runModuleCase(module, dir)
        }
    }
}

private fun runModuleCase(module: String, dir: File) {
    val specText = File(dir, "spec.json").readText(Charsets.UTF_8)
    val fs = jsonNumber(specText, "fs")!!.toInt()
    val channels = jsonNumber(specText, "channels")!!.toInt()
    val tolerance = jsonNumber(specText, "tolerance") ?: 2e-4
    val input = readNpy(File(dir, "input.npy"))
    val expected = readNpy(File(dir, "output.npy"))
    val nFrames = input.shape[0]
    val buf = FloatArray(input.data.size) { input.data[it].toFloat() }

    fun param(name: String, def: Double): Double =
        jsonNumber(specText, name) ?: def

    // 参数在 spec.params 对象内（嵌套一层）——用宽匹配提取
    fun nestedParam(name: String, def: Double): Double {
        val pm = Regex("\"params\"\\s*:\\s*\\{([^}]*)\\}").find(specText) ?: return def
        return jsonNumber(pm.groupValues[1], name) ?: def
    }

    when (module) {
        "vbe" -> {
            val m = com.terminalmusic.player.dsp.VirtualBassEnhancer(
                fs = fs, channels = channels, gainDb = nestedParam("gain_db", -3.0))
            m.processInPlace(buf, nFrames)
        }
        "exciter" -> {
            val m = com.terminalmusic.player.dsp.Exciter(
                fs = fs, channels = channels,
                freqHz = nestedParam("freq_hz", 3500.0), mix = nestedParam("mix", 0.15))
            m.processInPlace(buf, nFrames)
        }
        "widener" -> {
            val m = com.terminalmusic.player.dsp.StereoWidener(
                fs = fs, channels = channels,
                width = nestedParam("width", 1.3),
                hpFreqHz = nestedParam("hp_freq_hz", 250.0),
                roomMix = nestedParam("room_mix", 0.0))
            m.processInPlace(buf, nFrames)
        }
        "limiter" -> {
            val tpText = Regex("\"true_peak\"\\s*:\\s*(true|false)").find(specText)?.groupValues?.get(1)
            val m = com.terminalmusic.player.dsp.SoftLimiter(
                fs = fs, channels = channels,
                thresholdDb = nestedParam("threshold_db", -0.5),
                releaseMs = nestedParam("release_ms", 150.0),
                truePeak = tpText != "false")
            m.processInPlace(buf, nFrames)
        }
    }

    var maxDiff = 0.0
    var maxIdx = -1
    for (i in buf.indices) {
        val d = abs(buf[i].toDouble() - expected.data[i])
        if (d > maxDiff) { maxDiff = d; maxIdx = i }
    }
    val pass = maxDiff <= tolerance
    println(String.format("  %s %-28s 最大偏差=%.2e (容差 %.0e)",
        if (pass) "✓" else "✗", "$module/${dir.name}", maxDiff, tolerance))
    if (!pass) {
        val f = if (maxIdx >= 0) maxIdx / channels else -1
        val c = if (maxIdx >= 0) maxIdx % channels else -1
        println("    首峰 frame=$f ch=$c kt=${buf[maxIdx]} py=${expected.data[maxIdx]}")
        check(pass) { "$module/${dir.name}: 偏差 $maxDiff 超过容差" }
    }
}

// ---------- P0-3 扩展模块对拍（convolver/multiband/crossfeed/adaptive_loudness/sbr/dynamic_eq/transient） ----------
// 这些模块行为依赖块长（8 帧步进插值、SBR 检测累积、卷积 FIFO），向量统一带 chunks，
// Kotlin 按同一分块序列喂入——既对拍数值，也验证跨块流式连续。

private fun testExtModuleGolden(vectorsRoot: File) {
    println("扩展模块对拍（P0-3）：")
    val modules = listOf("convolver", "multiband", "crossfeed", "adaptive_loudness",
        "dynamic_eq", "transient", "sbr")
    for (module in modules) {
        val modRoot = File(vectorsRoot, module)
        if (!modRoot.isDirectory) continue
        val cases = modRoot.listFiles { f -> f.isDirectory }?.sortedBy { it.name } ?: continue
        for (dir in cases) runExtCase(module, dir)
    }
}

private fun runExtCase(module: String, dir: File) {
    val specText = File(dir, "spec.json").readText(Charsets.UTF_8)
    val fs = jsonNumber(specText, "fs")!!.toInt()
    val channels = jsonNumber(specText, "channels")!!.toInt()
    val tolerance = jsonNumber(specText, "tolerance") ?: 2e-4
    val chunks = jsonNumbers(specText, "chunks")!!.map { it.toInt() }
    val volumes = jsonNumbers(specText, "volumes")
    val input = readNpy(File(dir, "input.npy"))
    val expected = readNpy(File(dir, "output.npy"))
    val nFrames = input.shape[0]
    check(chunks.sum() == nFrames) { "${dir.name}: chunks 之和 ${chunks.sum()} ≠ 帧数 $nFrames" }
    val buf = FloatArray(input.data.size) { input.data[it].toFloat() }

    val pm = Regex("\"params\"\\s*:\\s*\\{([^}]*)\\}").find(specText)?.groupValues?.get(1) ?: ""
    fun p(name: String, def: Double): Double = jsonNumber(pm, name) ?: def
    fun pb(name: String, def: Boolean): Boolean =
        Regex("\"$name\"\\s*:\\s*(true|false)").find(pm)?.groupValues?.get(1)?.let { it == "true" } ?: def
    fun ps(name: String, def: String): String =
        Regex("\"$name\"\\s*:\\s*\"([^\"]*)\"").find(pm)?.groupValues?.get(1) ?: def

    // 每个用例构造一个"按块处理 + 可选音量"的闭包
    val process: (FloatArray, Int, Int) -> Unit = when (module) {
        "convolver" -> {
            val irFs = jsonNumber(specText, "ir_fs")!!.toInt()
            val irCh = jsonNumber(specText, "ir_ch")!!.toInt()
            val ir = readNpy(File(dir, "ir.npy"))
            val c = com.terminalmusic.player.dsp.Convolver(
                fs = fs, channels = channels, mix = p("mix", 1.0), gainDb = p("gain_db", 0.0),
                autoNormalize = pb("auto_normalize", true), blockSize = p("block_size", 1024.0).toInt()
            )
            c.loadIr(ir.data, irCh, irFs)
            ({ b, n, _ -> c.processInPlace(b, n) })
        }
        "multiband" -> {
            val m = com.terminalmusic.player.dsp.MultibandDynamics(
                fs = fs, channels = channels, preset = ps("preset", "master_hd"),
                lowHz = p("low_hz", 180.0), highHz = p("high_hz", 3500.0), mix = p("mix", 1.0)
            )
            ({ b, n, _ -> m.processInPlace(b, n) })
        }
        "crossfeed" -> {
            val m = com.terminalmusic.player.dsp.Crossfeed(
                fs = fs, channels = channels, fcutHz = p("fcut_hz", 700.0),
                feedDb = p("feed_db", 4.5), itdMs = p("itd_ms", 0.25)
            )
            ({ b, n, _ -> m.processInPlace(b, n) })
        }
        "adaptive_loudness" -> {
            val m = com.terminalmusic.player.dsp.AdaptiveLoudness(
                fs = fs, channels = channels, refVolume = p("ref_volume", 0.85),
                maxBassDb = p("max_bass_db", 7.5), maxTrebleDb = p("max_treble_db", 3.0)
            )
            ({ b, n, ci ->
                volumes?.let { m.setVolume(it[ci]) }
                m.processInPlace(b, n)
            })
        }
        "dynamic_eq" -> {
            val m = com.terminalmusic.player.dsp.DynamicEq(
                fs = fs, channels = channels, deessFreqHz = p("deess_freq_hz", 6500.0),
                deessThresholdDb = p("deess_threshold_db", -24.0),
                deessMaxCutDb = p("deess_max_cut_db", 6.0), bassPunchDb = p("bass_punch_db", 0.0)
            )
            ({ b, n, _ -> m.processInPlace(b, n) })
        }
        "transient" -> {
            val m = com.terminalmusic.player.dsp.TransientShaper(
                fs = fs, channels = channels, attackDb = p("attack_db", 1.5), sustainDb = p("sustain_db", 0.0)
            )
            ({ b, n, _ -> m.processInPlace(b, n) })
        }
        "sbr" -> {
            val m = com.terminalmusic.player.dsp.SpectralBandReplicator(
                fs = fs, channels = channels, mix = p("mix", 0.25),
                autoDetect = pb("auto_detect", true), manualCutoffHz = p("manual_cutoff_hz", 15500.0)
            )
            ({ b, n, _ -> m.processInPlace(b, n) })
        }
        else -> error("未知扩展模块: $module")
    }

    var pos = 0
    for ((ci, take) in chunks.withIndex()) {
        val sub = FloatArray(take * channels)
        System.arraycopy(buf, pos * channels, sub, 0, sub.size)
        process(sub, take, ci)
        System.arraycopy(sub, 0, buf, pos * channels, sub.size)
        pos += take
    }

    var maxDiff = 0.0
    var maxIdx = -1
    for (i in buf.indices) {
        val d = abs(buf[i].toDouble() - expected.data[i])
        if (d > maxDiff) { maxDiff = d; maxIdx = i }
    }
    val pass = maxDiff <= tolerance
    println(String.format("  %s %-34s 最大偏差=%.2e (容差 %.0e)",
        if (pass) "✓" else "✗", "$module/${dir.name}", maxDiff, tolerance))
    if (!pass) {
        val f = if (maxIdx >= 0) maxIdx / channels else -1
        println("    首峰 frame=$f kt=${buf[maxIdx]} py=${expected.data[maxIdx]}")
        check(pass) { "$module/${dir.name}: 偏差 $maxDiff 超过容差 $tolerance" }
    }
}

// ---------- 响度计量对拍 ----------

private fun testLoudnessGolden(vectorsRoot: File) {
    val root = File(vectorsRoot, "loudness")
    if (!root.isDirectory) return
    println("响度计量对拍：")
    val cases = root.listFiles { f -> f.isDirectory }?.sortedBy { it.name } ?: return
    for (dir in cases) {
        val specText = File(dir, "spec.json").readText(Charsets.UTF_8)
        if (specText.contains("\"coeffs_only\"")) {
            runKWeightCase(dir, specText)
        } else {
            runLoudnessCase(dir, specText)
        }
    }
}

private fun runKWeightCase(dir: File, specText: String) {
    val fs = jsonNumber(specText, "fs")!!
    val tol = jsonNumber(specText, "tolerance") ?: 1e-9
    val (pre, rlb) = com.terminalmusic.player.dsp.LoudnessAnalyzer.kWeightingCoeffs(fs)
    var maxDiff = 0.0
    fun cmp(file: String, actual: DoubleArray) {
        val ref = readNpy(File(dir, file))
        for (i in ref.data.indices) {
            maxDiff = maxOf(maxDiff, abs(actual[i] - ref.data[i]))
        }
    }
    cmp("pre_b.npy", pre.first); cmp("pre_a.npy", pre.second)
    cmp("rlb_b.npy", rlb.first); cmp("rlb_a.npy", rlb.second)
    val pass = maxDiff <= tol
    println(String.format("  %s %-28s 系数最大偏差=%.2e (容差 %.0e)",
        if (pass) "✓" else "✗", "loudness/${dir.name}", maxDiff, tol))
    check(pass) { "${dir.name}: K-weighting 系数偏差 $maxDiff 超容差" }
}

private fun runLoudnessCase(dir: File, specText: String) {
    val fs = jsonNumber(specText, "fs")!!.toInt()
    val channels = jsonNumber(specText, "channels")!!.toInt()
    val expectedLufs = jsonNumber(specText, "lufs")!!
    val tolLu = jsonNumber(specText, "tolerance_lu") ?: 0.05
    val expectedBlocks = jsonNumber(specText, "n_block_means")!!.toInt()
    val input = readNpy(File(dir, "input.npy"))
    val nFrames = input.shape[0]
    val buf = FloatArray(input.data.size) { input.data[it].toFloat() }

    // 分 3 块喂入（20000/18000/余量——对照 python 生成端注释的跨块验证意图）
    val meter = com.terminalmusic.player.dsp.LoudnessAnalyzer.Meter(fs, channels)
    var pos = 0
    for (take in listOf(20000, 18000, nFrames - 38000)) {
        if (take <= 0) continue
        val sub = FloatArray(take * channels)
        System.arraycopy(buf, pos * channels, sub, 0, sub.size)
        meter.feed(sub, take)
        pos += take
    }
    val lufs = meter.result()
    val diff = abs(lufs - expectedLufs)
    val blockOk = meter.blockMeans.size == expectedBlocks
    val pass = diff <= tolLu && blockOk
    println(String.format("  %s %-28s lufs=%.2f vs %.2f 差=%.3fLU blocks=%d/%d",
        if (pass) "✓" else "✗", "loudness/${dir.name}", lufs, expectedLufs, diff,
        meter.blockMeans.size, expectedBlocks))
    check(pass) { "${dir.name}: 响度偏差 $diff LU / 块数不符" }

    // K-weighting 滤波逐样本验证：weighted.npy 对比（验证滤波器实现而非仅终值）
    val wf = File(dir, "weighted.npy")
    if (wf.exists()) {
        val weightedRef = readNpy(wf)
        // 用独立 Meter 的滤波器手动重测——经 Meter 无法取中间值，这里用 K-weighting
        // 系数直接构造 IirFilter 过滤输入，逐样本对比
        val (pre, rlb) = com.terminalmusic.player.dsp.LoudnessAnalyzer.kWeightingCoeffs(fs.toDouble())
        var maxSampleDiff = 0.0
        for (ch in 0 until channels) {
            val preF = com.terminalmusic.player.dsp.IirFilter(pre.first, pre.second)
            val rlbF = com.terminalmusic.player.dsp.IirFilter(rlb.first, rlb.second)
            for (f in 0 until nFrames) {
                val x = input.data[f * channels + ch]
                val y = rlbF.process(preF.process(x))
                maxSampleDiff = maxOf(maxSampleDiff, abs(y - weightedRef.data[f * channels + ch]))
            }
        }
        val samplePass = maxSampleDiff <= 2e-6
        println(String.format("  %s %-28s K-weighting 逐样本偏差=%.2e",
            if (samplePass) "✓" else "✗", "loudness/${dir.name}-weighted", maxSampleDiff))
        check(samplePass) { "${dir.name}: K-weighting 滤波偏差 $maxSampleDiff" }
    }
}

fun testDspGolden(vectorsRoot: File) {
    val eqRoot = File(vectorsRoot, "eq")
    check(eqRoot.isDirectory) { "向量目录不存在: ${eqRoot.absolutePath}（先运行 tools/gen_golden_vectors.py）" }
    val cases = eqRoot.listFiles { f -> f.isDirectory }?.sortedBy { it.name } ?: emptyList()
    check(cases.isNotEmpty()) { "向量目录为空" }
    println("DSP 黄金向量对拍（${cases.size} 个用例）：")
    for (dir in cases) {
        val r = runCase(dir)
        println(String.format(
            "  ✓ %-26s 单块偏差=%.2e 分块偏差=%.2e 系数偏差=%.2e",
            r.name, r.maxDiffSingle, r.maxDiffChunk, r.maxDiffCoeff
        ))
    }
}
