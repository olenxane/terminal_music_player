package com.terminalmusic.player.ui

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.SeekBar
import android.widget.TextView
import android.widget.Toast
import com.terminalmusic.player.R
import com.terminalmusic.player.audio.MusicPlayer
import com.terminalmusic.player.audio.PlaybackService
import com.terminalmusic.player.audio.PlayerState
import com.terminalmusic.player.core.ConfigStore
import com.terminalmusic.player.core.CrashReporter
import com.terminalmusic.player.core.LyricsCache
import com.terminalmusic.player.core.LyricsData
import com.terminalmusic.player.core.LyricsParser
import com.terminalmusic.player.core.LibraryCache
import com.terminalmusic.player.core.MarqueeScroller
import com.terminalmusic.player.core.MusicScanner
import com.terminalmusic.player.core.PlayerSession
import com.terminalmusic.player.core.SleepTimer
import com.terminalmusic.player.core.StatsTracker
import com.terminalmusic.player.core.SyncHttpServer
import com.terminalmusic.player.core.ThemeCatalog
import com.terminalmusic.player.core.ThemeStyler
import com.terminalmusic.player.model.AppConfig
import com.terminalmusic.player.model.ThemeColors

/**
 * 主播放界面。
 * 启动：磁盘缓存立即可用 + 异步扫描比对后决定是否更新。
 */
class MainActivity : Activity() {

    companion object {
        const val REQ_PERMS = 1001
        const val REQ_PICK = 1002
    }

    private lateinit var configStore: ConfigStore
    private lateinit var cfg: AppConfig
    private lateinit var player: MusicPlayer
    private lateinit var stats: StatsTracker
    private val playlist get() = PlayerSession.playlist
    private val marquee = MarqueeScroller()

    private var theme: ThemeColors = ThemeCatalog.get("mint_soda")
    private var lyricsData: LyricsData = LyricsData.empty()
    private var seekingUser = false
    private var playbackService: PlaybackService? = null
    private var serviceBound = false
    private var syncServer: SyncHttpServer? = null

    private lateinit var spectrumView: SpectrumView
    private lateinit var lyricsView: LyricsView
    private lateinit var tvTitle: TextView
    private lateinit var tvArtist: TextView
    private lateinit var tvTime: TextView
    private lateinit var tvMode: TextView
    private lateinit var tvVolume: TextView
    private lateinit var tvStatus: TextView
    private lateinit var tvThemeName: TextView
    private lateinit var tvQueue: TextView
    private lateinit var seekProgress: SeekBar
    private lateinit var seekVolume: SeekBar
    private lateinit var btnPlay: Button
    private lateinit var btnTimer: Button
    private lateinit var btnExciter: Button
    private lateinit var btnWidener: Button

    private val handler = Handler(Looper.getMainLooper())
    private var lastTick = System.currentTimeMillis()
    private var uiVisible = false
    private val uiTick = object : Runnable {
        override fun run() {
            lastTick = System.currentTimeMillis()
            // 收听时长由会话层累计（界面销毁后由服务 ticker 接力），≥30s 才计入统计
            PlayerSession.tickListening(player.state == PlayerState.PLAYING)
            // 不可见时只累计收听时长
            if (!uiVisible) {
                handler.postDelayed(this, 1000L)
                return
            }
            refreshProgressUi()
            refreshSpectrum()
            refreshTitleMarquee()
            tickQueueIndicator()
            refreshTimerButton()
            lyricsView.positionMs = player.positionMs()
            handler.postDelayed(this, (1000L / cfg.uiFps.coerceIn(5, 60)).toLong())
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        CrashReporter.install(this)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        setContentView(R.layout.activity_main)

        configStore = ConfigStore(this)
        cfg = configStore.load()
        theme = ThemeCatalog.get(cfg.themeKey)
        PlayerSession.appContext = applicationContext
        // 重新打开界面时复用仍在后台播放的播放器，避免出现两个 MediaPlayer
        player = PlayerSession.musicPlayer ?: MusicPlayer(applicationContext)
        PlayerSession.musicPlayer = player
        PlayerSession.bindGaplessProviders(player)
        player.volume = cfg.volume
        stats = PlayerSession.stats(applicationContext) ?: StatsTracker.default(this)
        applyMarqueeConfig()

        bindViews()
        applyTheme()
        wireEvents()

        player.onTrackEnd = {
            runOnUiThread {
                playlist.pushBufferFromCurrent()
                recordStatsIfPlayed()
                playNext(auto = true)
            }
        }
        // gapless 自动推进：流未中断，绝不能走 loadCurrent（load 会重开
        // AudioTrack 制造缝隙）——只做歌单簿记、统计与 UI 同步。
        // 时间线维护（移除旧曲/追加新候选）由 MusicPlayer 内部完成。
        player.onGaplessAdvance = {
            runOnUiThread {
                playlist.pushBufferFromCurrent()
                recordStatsIfPlayed()
                if (playlist.next(auto = true) != null) {
                    syncTrackUiAfterAdvance()
                }
            }
        }
        player.onStateChanged = { runOnUiThread {
            syncPlayButton()
            syncCapsule()
        } }
        player.onError = { msg ->
            runOnUiThread { tvStatus.text = msg }
        }

        PlayerSession.onTrackIndexChanged = {
            runOnUiThread { loadCurrent(autoPlay = true) }
        }
        PlayerSession.onAppCloseRequested = {
            runOnUiThread { finishAffinity() }
        }
        SleepTimer.restore(this)

        player.currentTrack?.let { track ->
            reloadLyrics()
            tvArtist.text = "${track.displayArtist()} · ${track.displayAlbum()}"
            syncPlayButton()
        }

        ensurePermissionsAndScan()
        bindPlaybackService()
        applySyncServer()
        handler.post(uiTick)
    }

    override fun onStart() {
        super.onStart()
        uiVisible = true
    }

    override fun onResume() {
        super.onResume()
        // 频谱喂入恢复（耗电优化：界面回到前台才开始链尾 mono 混合计算）
        player.spectrumWanted = true
    }

    override fun onPause() {
        // 息屏/切后台/被覆盖都会走这里——频谱无人观看，关闭喂入计算。
        // 音频播放本身不受影响（走 PlaybackService 前台服务通道）
        player.spectrumWanted = false
        super.onPause()
    }

    override fun onStop() {
        uiVisible = false
        super.onStop()
    }

    private val serviceConnection = object : android.content.ServiceConnection {
        override fun onServiceConnected(name: android.content.ComponentName?, service: android.os.IBinder?) {
            val binder = service as? PlaybackService.LocalBinder ?: return
            playbackService = binder.service
            serviceBound = true
            playbackService?.startAsForeground()
            // 只引用会话对象，界面销毁后服务仍能刷新通知
            playbackService?.startPositionSync {
                val p = PlayerSession.musicPlayer ?: return@startPositionSync null
                val track = PlayerSession.playlist.current()
                PlaybackService.CapsuleSnapshot(
                    playing = p.state == PlayerState.PLAYING,
                    positionMs = p.positionMs().toLong(),
                    durationMs = p.durationMs().toLong(),
                    title = track?.title ?: "未在播放",
                    artist = track?.displayArtist() ?: ""
                )
            }
            syncCapsule()
        }

        override fun onServiceDisconnected(name: android.content.ComponentName?) {
            serviceBound = false
            playbackService = null
        }
    }

    private fun bindPlaybackService() {
        val intent = Intent(this, PlaybackService::class.java)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            startForegroundService(intent)
        } else {
            startService(intent)
        }
        bindService(intent, serviceConnection, android.content.Context.BIND_AUTO_CREATE)
    }

    private fun applySyncServer() {
        try {
            syncServer?.stop()
        } catch (_: Exception) {}
        syncServer = null
        if (!cfg.syncEnabled) return
        val server = SyncHttpServer(this, configStore) { playlist }
        val ok = server.start(cfg.syncPort)
        syncServer = if (ok) server else null
        if (ok) {
            val ips = server.localAddresses().joinToString(" / ").ifBlank { "（无局域网 IP）" }
            tvStatus.text = "同步服务已开 :${cfg.syncPort} → $ips"
        } else {
            tvStatus.text = "同步服务启动失败，端口 ${cfg.syncPort} 可能被占用"
        }
    }

    private fun syncCapsule() {
        val track = playlist.current()
        playbackService?.syncState(
            player.state == PlayerState.PLAYING,
            player.positionMs().toLong(),
            player.durationMs().toLong(),
            track?.title ?: "未在播放",
            track?.displayArtist() ?: ""
        )
    }

    private fun applyMarqueeConfig() {
        marquee.enabled = cfg.marqueeEnabled
        marquee.holdSecs = cfg.marqueeHoldSecs
        marquee.stepInterval = cfg.marqueeStepInterval
        marquee.gapCols = cfg.marqueeGapCols
    }

    private fun bindViews() {
        spectrumView = findViewById(R.id.spectrumView)
        lyricsView = findViewById(R.id.lyricsView)
        tvTitle = findViewById(R.id.tvTitle)
        tvArtist = findViewById(R.id.tvArtist)
        tvTime = findViewById(R.id.tvTime)
        tvMode = findViewById(R.id.tvMode)
        tvVolume = findViewById(R.id.tvVolume)
        tvStatus = findViewById(R.id.tvStatus)
        tvThemeName = findViewById(R.id.tvThemeName)
        tvQueue = findViewById(R.id.tvQueue)
        seekProgress = findViewById(R.id.seekProgress)
        seekVolume = findViewById(R.id.seekVolume)
        btnPlay = findViewById(R.id.btnPlay)
        btnTimer = findViewById(R.id.btnTimer)
        btnExciter = findViewById(R.id.btnExciter)
        btnWidener = findViewById(R.id.btnWidener)
    }

    /** 全部 UI 随主题上色（无 XML 固定色） */
    private fun applyTheme() {
        val contentRoot = findViewById<View>(android.R.id.content)
        ThemeStyler.applyAll(contentRoot, theme)
        spectrumView.theme = theme
        lyricsView.theme = theme
        lyricsView.offsetMs = cfg.lyricsOffsetMs
        lyricsView.contextLines = cfg.lyricsContextLines
        tvThemeName.text = "♪ ${theme.name}"
        tvMode.text = playlist.mode.shortLabel()
        seekVolume.max = 150
        seekVolume.progress = (cfg.volume.coerceIn(0f, 1.5f) * 100).toInt()
        tvVolume.text = "${(cfg.volume * 100).toInt()}%"
        spectrumView.visibility = if (cfg.spectrumEnabled) View.VISIBLE else View.GONE
        findViewById<Button>(R.id.btnSpectrum)?.setTextColor(if (cfg.spectrumEnabled) theme.accent else theme.dim)
        syncDspButtons()
        refreshQueueIndicator()
    }

    private fun wireEvents() {
        findViewById<Button>(R.id.btnPlaylist).setOnClickListener {
            startActivityForResult(Intent(this, PlaylistActivity::class.java), REQ_PICK)
        }
        findViewById<Button>(R.id.btnSettings).setOnClickListener {
            startActivityForResult(Intent(this, SettingsActivity::class.java), REQ_PICK)
        }
        btnPlay.setOnClickListener {
            player.togglePlayPause(); syncPlayButton(); syncCapsule()
        }
        findViewById<Button>(R.id.btnPrev).setOnClickListener {
            playPrev()
        }
        findViewById<Button>(R.id.btnNext).setOnClickListener {
            playlist.pushBufferFromCurrent()
            playNext(auto = false)
        }
        findViewById<Button>(R.id.btnRewind).setOnClickListener { player.skip(-5000) }
        findViewById<Button>(R.id.btnForward).setOnClickListener { player.skip(5000) }

        findViewById<Button>(R.id.btnSpectrum).setOnClickListener { btn ->
            cfg.spectrumEnabled = !cfg.spectrumEnabled
            spectrumView.visibility = if (cfg.spectrumEnabled) View.VISIBLE else View.GONE
            (btn as Button).setTextColor(if (cfg.spectrumEnabled) theme.accent else theme.dim)
            configStore.save(cfg)
        }
        findViewById<Button>(R.id.btnMode).setOnClickListener {
            playlist.changeMode(playlist.mode.next())
            cfg.playMode = playlist.mode
            tvMode.text = playlist.mode.shortLabel()
            configStore.save(cfg)
            // 模式影响下一首候选（单曲循环/随机序列），预热项需同步刷新
            player.refreshGaplessCandidate()
            toast("播放模式: ${playlist.mode.label}")
        }
        findViewById<Button>(R.id.btnTheme).setOnClickListener {
            val keys = ThemeCatalog.keys()
            val i = keys.indexOf(cfg.themeKey).let { idx -> if (idx < 0) 0 else idx }
            val nextKey = keys[(i + 1) % keys.size]
            cfg.themeKey = nextKey
            theme = ThemeCatalog.get(nextKey)
            applyTheme()
            configStore.save(cfg)
            toast("主题: ${theme.name}")
        }

        // 激励器 / 声场展宽 快捷开关（对应 TUI 按键 e / w）
        btnExciter.setOnClickListener {
            cfg.exciterEnabled = !cfg.exciterEnabled
            player.applyConfig(cfg)
            configStore.save(cfg)
            syncDspButtons()
            toast("谐波激励器: ${if (cfg.exciterEnabled) "开" else "关"}")
        }
        btnWidener.setOnClickListener {
            cfg.widenerEnabled = !cfg.widenerEnabled
            player.applyConfig(cfg)
            configStore.save(cfg)
            syncDspButtons()
            toast("声场展宽: ${if (cfg.widenerEnabled) "开" else "关"}")
        }

        findViewById<Button>(R.id.btnStats).setOnClickListener { showStatsDialog() }
        btnTimer.setOnClickListener { showSleepTimerDialog() }
        findViewById<Button>(R.id.btnDirs).setOnClickListener {
            // 跳到设置 → 音频目录（对应 TUI 按键 u）
            val intent = Intent(this, SettingsActivity::class.java)
            intent.putExtra("open_tab", 4)
            startActivityForResult(intent, REQ_PICK)
        }

        seekProgress.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                if (fromUser && seekingUser && player.isReady()) {
                    player.seekTo(progress.coerceIn(0, player.durationMs().coerceAtLeast(0)))
                }
            }
            override fun onStartTrackingTouch(sb: SeekBar?) {
                seekingUser = true
            }
            override fun onStopTrackingTouch(sb: SeekBar?) {
                seekingUser = false
            }
        })

        seekVolume.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                if (!fromUser) return
                cfg.volume = (progress / 100f).coerceIn(0f, 1.5f)
                player.volume = cfg.volume
                tvVolume.text = "${progress}%"
            }
            override fun onStartTrackingTouch(sb: SeekBar?) {}
            override fun onStopTrackingTouch(sb: SeekBar?) {
                configStore.save(cfg)
            }
        })
    }

    private fun ensurePermissionsAndScan() {
        val need = ArrayList<String>()
        if (Build.VERSION.SDK_INT >= 33) {
            if (checkSelfPermission(Manifest.permission.READ_MEDIA_AUDIO) != PackageManager.PERMISSION_GRANTED)
                need.add(Manifest.permission.READ_MEDIA_AUDIO)
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
                need.add(Manifest.permission.POST_NOTIFICATIONS)
        } else {
            if (checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED)
                need.add(Manifest.permission.READ_EXTERNAL_STORAGE)
        }
        if (need.isNotEmpty()) requestPermissions(need.toTypedArray(), REQ_PERMS)
        else rescanUserDirs()
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQ_PERMS) {
            // 频谱自 v2 起走 DSP 链尾 PCM 不再需要麦克风权限；
            // 通知只用于媒体卡片，被拒不应阻断本地播放
            val readPerm = if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_AUDIO
            else Manifest.permission.READ_EXTERNAL_STORAGE
            val playbackPermissionsGranted =
                checkSelfPermission(readPerm) == PackageManager.PERMISSION_GRANTED ||
                    cfg.musicDirs.all { it.startsWith("content://") }
            if (playbackPermissionsGranted) {
                rescanUserDirs()
                if (permissions.contains(Manifest.permission.POST_NOTIFICATIONS) &&
                    checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
                ) {
                    toast("未授予通知权限，不影响本地播放")
                }
            } else {
                tvStatus.text = "需要读取音频权限"
                toast("需要读取音频权限才能播放本地歌曲")
            }
        }
    }

    /**
     * 需求 1：缓存优先 + 异步扫描比对
     * - 有缓存：立即用缓存
     * - 后台扫描：相同 → 不写盘不刷新；不同 → 用新列表并更新缓存
     */
    private fun rescanUserDirs() {
        if (cfg.musicDirs.isEmpty()) {
            tvStatus.text = "请先在设置中添加音频目录（不会全盘扫描）"
            tvTitle.text = "未在播放"
            tvArtist.text = "设置 → 音频目录 → 添加文件夹/文件/路径"
            return
        }
        val dirs = cfg.musicDirs.toList()
        val context = this.applicationContext
        MusicScanner.scanWithCachePolicy(context, dirs) { tracks, fromCache ->
            runOnUiThread {
                if (fromCache) {
                    applyTracks(tracks, fromCache = true)
                    tvStatus.text = "已载入缓存 ${tracks.size} 首 · 后台校验中…"
                } else {
                    applyTracks(tracks, fromCache = false)
                    tvStatus.text = "扫描完成 ${tracks.size} 首（目录有变更已更新缓存）"
                }
                syncCapsule()
            }
        }
    }

    private fun applyTracks(tracks: List<com.terminalmusic.player.model.Track>, fromCache: Boolean) {
        val oldPath = playlist.current()?.path
        playlist.replaceAll(tracks, keepIndex = true)
        if (oldPath != null) {
            val idx = tracks.indexOfFirst { it.path == oldPath }
            if (idx >= 0) playlist.jumpTo(idx)
        }
        playlist.changeMode(cfg.playMode)
        tvMode.text = playlist.mode.shortLabel()
        if (playlist.isEmpty()) {
            tvTitle.text = "未在播放"
            tvArtist.text = "请检查设置中的音频目录"
        } else if (!player.isReady() && playlist.current() != null) {
            val idx = tracks.indexOfFirst { it.path == cfg.lastTrackPath }
                .let { if (it >= 0) it else cfg.lastIndex.coerceIn(0, tracks.size - 1) }
            playlist.jumpTo(idx)
            loadCurrent(autoPlay = false)
        }
        if (!fromCache && !playlist.isEmpty()) {
            // 扫描结果替换后刷新一次当前曲信息
            tvStatus.text = "共 ${playlist.size()} 首 · 队列 ${playlist.queueLen()}"
        }
        // 曲库替换后候选曲目可能已变化（增删曲目/队列重映射）
        player.refreshGaplessCandidate()
    }

    private fun loadCurrent(autoPlay: Boolean) {
        val track = playlist.current() ?: return
        reloadLyrics()
        tvTitle.text = track.title
        tvArtist.text = "${track.displayArtist()} · ${track.displayAlbum()}"
        cfg.lastTrackPath = track.path
        cfg.lastIndex = playlist.index
        configStore.save(cfg)
        PlayerSession.resetListening()
        player.load(track, cfg, autoPlay = autoPlay)
        syncPlayButton()
        syncCapsule()
    }

    /** gapless 自动推进后的 UI 同步：与 loadCurrent 相同的界面/持久化职责，
     * 但不触碰播放器（流是连续的，重新 load 会制造缝隙） */
    private fun syncTrackUiAfterAdvance() {
        val track = playlist.current() ?: return
        reloadLyrics()
        tvTitle.text = track.title
        tvArtist.text = "${track.displayArtist()} · ${track.displayAlbum()}"
        cfg.lastTrackPath = track.path
        cfg.lastIndex = playlist.index
        configStore.save(cfg)
        PlayerSession.resetListening()
        syncPlayButton()
        syncCapsule()
    }

    private fun reloadLyrics() {
        val track = playlist.current() ?: return
        lyricsData = LyricsParser.load(
            context = this,
            songPath = track.path,
            lyricsDir = cfg.lyricsDir,
            fuzzy = cfg.lyricsFuzzy,
            fuzzyThreshold = cfg.lyricsFuzzyThreshold
        )
        lyricsView.data = lyricsData
        lyricsView.positionMs = player.positionMs()
    }

    private fun recordStatsIfPlayed() {
        val track = player.currentTrack ?: playlist.current() ?: return
        PlayerSession.recordListenedIfQualified(track)
    }

    private fun playNext(auto: Boolean) {
        if (playlist.isEmpty()) return
        val t = playlist.next(auto)
        if (t != null) loadCurrent(autoPlay = true)
    }

    private fun playPrev() {
        if (playlist.isEmpty()) return
        val t = playlist.prev()
        if (t != null) loadCurrent(autoPlay = true)
    }

    private fun syncPlayButton() {
        btnPlay.text = if (player.state == PlayerState.PLAYING) "❚❚" else "▶"
    }

    /** 激励器/声场展宽按钮颜色随开关变化（对应 TUI 按键 e/w 状态指示） */
    private fun syncDspButtons() {
        btnExciter.setTextColor(if (cfg.exciterEnabled) theme.accent else theme.dim)
        btnWidener.setTextColor(if (cfg.widenerEnabled) theme.accent else theme.dim)
    }

    /** 队列指示（对应 TUI 状态栏"队列 N"） */
    private fun refreshQueueIndicator() {
        val n = playlist.queueLen()
        if (n > 0) {
            tvQueue.text = "队列$n"
            tvQueue.visibility = View.VISIBLE
        } else {
            tvQueue.visibility = View.GONE
        }
    }

    /** 队列指示随播放进度刷新（检测队列被消耗后） */
    private fun tickQueueIndicator() {
        refreshQueueIndicator()
    }

    private fun showSleepTimerDialog() {
        val remaining = SleepTimer.remainingMs(this)
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(8), dp(24), 0)
        }
        val prompt = TextView(this).apply {
            text = if (remaining > 0) "剩余 ${formatCountdown(remaining)}，可修改后重新定时"
            else "多少分钟后停止播放并关闭应用？"
            setTextColor(theme.text)
        }
        val minutesEdit = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_NUMBER
            setText(if (remaining > 0) ((remaining + 59_999) / 60_000).toString() else "30")
            setSelectAllOnFocus(true)
            hint = "分钟（1~1440）"
            gravity = Gravity.CENTER
        }
        val shutdownCheck = CheckBox(this).apply {
            text = "关闭并关机（需 Root/系统权限）"
            isChecked = SleepTimer.shouldShutdown(this@MainActivity)
        }
        val note = TextView(this).apply {
            text = "普通 Android 不允许第三方应用直接关机；无权限时仍会停止播放并关闭应用。"
            textSize = 12f
            setTextColor(theme.dim)
        }
        container.addView(prompt)
        container.addView(minutesEdit)
        container.addView(shutdownCheck)
        container.addView(note)

        android.app.AlertDialog.Builder(this)
            .setTitle("定时关闭")
            .setView(container)
            .setPositiveButton("启动") { _, _ ->
                val minutes = (minutesEdit.text.toString().toIntOrNull() ?: 30).coerceIn(1, 1440)
                val exact = SleepTimer.schedule(this, minutes, shutdownCheck.isChecked)
                refreshTimerButton()
                toast(
                    if (exact) "将在 $minutes 分钟后关闭"
                    else "已设置 $minutes 分钟；系统未授权精确闹钟，时间可能略有延迟"
                )
            }
            .setNeutralButton("取消定时") { _, _ ->
                SleepTimer.cancel(this)
                refreshTimerButton()
                toast("已取消定时")
            }
            .setNegativeButton("返回", null)
            .show()
    }

    private fun refreshTimerButton() {
        val remaining = SleepTimer.remainingMs(this)
        val totalMinutes = (remaining + 59_999) / 60_000
        val text = when {
            remaining <= 0 -> "定时"
            totalMinutes >= 60 -> "${totalMinutes / 60}h${totalMinutes % 60}m"
            else -> formatCountdown(remaining)
        }
        if (btnTimer.text.toString() != text) btnTimer.text = text
        btnTimer.setTextColor(if (remaining > 0) theme.accent else theme.text)
    }

    private fun formatCountdown(ms: Long): String {
        val seconds = (ms + 999) / 1000
        val hours = seconds / 3600
        val minutes = (seconds % 3600) / 60
        val secs = seconds % 60
        return if (hours > 0) "%02d:%02d:%02d".format(hours, minutes, secs)
        else "%02d:%02d".format(minutes, secs)
    }

    /** 听歌统计弹窗（对应 Windows report/server.py 的"今日概览"） */
    private fun showStatsDialog() {
        val text = buildString {
            append(stats.todaySummary()).append('\n')
            append("— 最近播放 —")
            val recent = stats.recentSongs(8)
            if (recent.isEmpty()) {
                append("\n暂无记录（收听≥30秒计入）")
            } else {
                recent.forEach { s -> append("\n$s") }
            }
        }
        android.app.AlertDialog.Builder(this)
            .setTitle("听歌统计")
            .setMessage(text)
            .setPositiveButton("关闭", null)
            .show()
    }

    private fun refreshProgressUi() {
        val dur = player.durationMs().coerceAtLeast(0)
        // 时长未知（0）时不得把位置也钳到 0——部分流媒体/缺时长扫描条目
        // 播放中 dur 长期为 0，钳位会让进度永远显示 00:00/00:00
        val pos = if (dur > 0) player.positionMs().coerceIn(0, dur)
        else player.positionMs().coerceAtLeast(0)
        if (!seekingUser) {
            seekProgress.max = dur
            seekProgress.progress = pos
        }
        tvTime.text = "${LyricsParser.formatTime(pos.toLong())} / ${LyricsParser.formatTime(dur.toLong())}"
    }

    private fun refreshTitleMarquee() {
        val track = playlist.current()
        val full = track?.title ?: "未在播放"
        val cols = ((resources.displayMetrics.widthPixels - dp(32)) / (10 * resources.displayMetrics.density))
            .toInt().coerceAtLeast(12)
        marquee.update(full, cols)
        val shown = marquee.currentText()
        if (tvTitle.text.toString() != shown) tvTitle.text = shown
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    private fun refreshSpectrum() {
        if (!cfg.spectrumEnabled) return
        val levels = if (player.state == PlayerState.PLAYING) player.spectrum.compute()
        else player.spectrum.silenceDecay()
        spectrumView.levels = levels
    }

    private fun toast(msg: String) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != REQ_PICK) return
        val oldDirs = cfg.musicDirs.joinToString("|")
        val oldLyricsSettings = listOf(
            cfg.lyricsDir, cfg.lyricsFuzzy.toString(), cfg.lyricsFuzzyThreshold.toString()
        ).joinToString("|")
        cfg = configStore.load()
        val lyricsSettingsChanged = oldLyricsSettings != listOf(
            cfg.lyricsDir, cfg.lyricsFuzzy.toString(), cfg.lyricsFuzzyThreshold.toString()
        ).joinToString("|")
        theme = ThemeCatalog.get(cfg.themeKey)
        playlist.changeMode(cfg.playMode)
        applyMarqueeConfig()
        applyTheme()
        player.applyConfig(cfg)
        applySyncServer()
        lyricsView.offsetMs = cfg.lyricsOffsetMs
        lyricsView.contextLines = cfg.lyricsContextLines
        if (lyricsSettingsChanged) {
            LyricsCache.clear()
            reloadLyrics()
        }

        when (resultCode) {
            PlaylistActivity.RESULT_PLAY -> {
                val idx = data?.getIntExtra("track_index", -1) ?: -1
                if (idx >= 0) {
                    playlist.pushBufferFromCurrent()
                    playlist.jumpTo(idx)
                    loadCurrent(autoPlay = true)
                }
            }
            PlaylistActivity.RESULT_QUEUE -> {
                refreshQueueIndicator()
                tvStatus.text = "队列 ${playlist.queueLen()} 首"
                toast("已加入队列，共 ${playlist.queueLen()} 首")
                // 队列优先于模式——预热候选需按新队列头刷新
                player.refreshGaplessCandidate()
            }
            RESULT_OK -> {
                if (cfg.musicDirs.joinToString("|") != oldDirs) {
                    LibraryCache.clear(this)
                    LyricsCache.clear()
                }
                rescanUserDirs()
            }
        }
    }

    override fun onDestroy() {
        handler.removeCallbacks(uiTick)
        recordStatsIfPlayed()
        stats.flush(force = true)
        try {
            syncServer?.stop()
        } catch (_: Exception) {}
        PlayerSession.onTrackIndexChanged = null
        PlayerSession.onAppCloseRequested = null
        val keepPlaying = player.state == PlayerState.PLAYING && PlaybackService.isRunning
        try {
            if (serviceBound) unbindService(serviceConnection)
        } catch (_: Exception) {}
        serviceBound = false
        if (keepPlaying) {
            // 后台继续播放：回调交给会话，不再引用已销毁的界面
            player.onTrackEnd = { PlayerSession.onTrackEndHeadless() }
            player.onGaplessAdvance = { PlayerSession.onGaplessAdvanceHeadless() }
            player.onStateChanged = null
            player.onError = null
        } else {
            try { playbackService?.stopPositionSync() } catch (_: Exception) {}
            player.onTrackEnd = null
            player.onGaplessAdvance = null
            player.onStateChanged = null
            player.onError = null
            player.release()
            PlayerSession.musicPlayer = null
            try { stopService(Intent(this, PlaybackService::class.java)) } catch (_: Exception) {}
        }
        super.onDestroy()
    }
}
