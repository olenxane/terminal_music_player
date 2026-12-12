package com.terminalmusic.player.ui

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.text.Editable
import android.text.TextWatcher
import android.view.View
import android.widget.AdapterView
import android.widget.Button
import android.widget.EditText
import android.widget.ListView
import android.widget.TextView
import android.widget.Toast
import com.terminalmusic.player.R
import com.terminalmusic.player.core.ConfigStore
import com.terminalmusic.player.core.MusicScanner
import com.terminalmusic.player.core.PlayerSession
import com.terminalmusic.player.core.ThemeCatalog
import com.terminalmusic.player.core.ThemeStyler
import com.terminalmusic.player.model.ThemeColors
import com.terminalmusic.player.model.Track

/** 歌曲选择器：共享 PlayerSession；显示顺序随播放模式 */
class PlaylistActivity : Activity() {

    companion object {
        const val RESULT_PLAY = 2001
        const val RESULT_QUEUE = 2002
    }

    private lateinit var configStore: ConfigStore
    private lateinit var theme: ThemeColors
    private val playlist get() = PlayerSession.playlist
    private var allTracks: List<Track> = emptyList()
    private var filtered: List<Pair<Int, Track>> = emptyList()
    private lateinit var adapter: TrackAdapter
    private lateinit var etSearch: EditText
    private lateinit var listTracks: ListView
    private lateinit var tvEmpty: TextView
    private lateinit var tvQueueCount: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_playlist)

        configStore = ConfigStore(this)
        val cfg = configStore.load()
        theme = ThemeCatalog.get(cfg.themeKey)

        etSearch = findViewById(R.id.etSearch)
        listTracks = findViewById(R.id.listTracks)
        tvEmpty = findViewById(R.id.tvEmpty)
        tvQueueCount = findViewById(R.id.tvQueueCount)
        ThemeStyler.applyAll(findViewById(android.R.id.content), theme)

        adapter = TrackAdapter(this, emptyList(), theme)
        listTracks.adapter = adapter

        wireEvents()
        loadTracks()
    }

    private fun wireEvents() {
        findViewById<Button>(R.id.btnClose).setOnClickListener {
            setResult(if (playlist.hasQueue()) RESULT_QUEUE else RESULT_CANCELED)
            finish()
        }
        findViewById<Button>(R.id.btnRefresh).setOnClickListener { loadTracks() }

        etSearch.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) {
                applyFilter(s?.toString() ?: "")
            }
        })

        listTracks.onItemClickListener = AdapterView.OnItemClickListener { _, _, position, _ ->
            val item = filtered.getOrNull(position) ?: return@OnItemClickListener
            val intent = Intent()
            intent.putExtra("track_index", item.first)
            setResult(RESULT_PLAY, intent)
            finish()
        }

        listTracks.onItemLongClickListener =
            AdapterView.OnItemLongClickListener { _, _, position, _ ->
                val item = filtered.getOrNull(position) ?: return@OnItemLongClickListener true
                val added = playlist.addToQueue(item.first)
                refreshMarks()
                Toast.makeText(
                    this,
                    if (added) "已加入队列（${playlist.queueLen()}）: ${item.second.title}"
                    else "已在队列中",
                    Toast.LENGTH_SHORT
                ).show()
                setResult(RESULT_QUEUE)
                true
            }
    }

    private fun loadTracks() {
        val needPerm = if (Build.VERSION.SDK_INT >= 33) {
            checkSelfPermission(Manifest.permission.READ_MEDIA_AUDIO) != PackageManager.PERMISSION_GRANTED
        } else {
            checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED
        }
        val cfg = configStore.load()
        // SAF 授权的 content:// 目录不依赖存储权限
        if (needPerm && !cfg.musicDirs.all { it.startsWith("content://") }) {
            tvEmpty.visibility = View.VISIBLE
            tvEmpty.text = "请先授予音频读取权限"
            return
        }
        if (cfg.musicDirs.isEmpty()) {
            allTracks = emptyList()
            filtered = emptyList()
            adapter.update(emptyList(), theme)
            tvEmpty.visibility = View.VISIBLE
            tvEmpty.text = "尚未指定音频目录\n请到 设置 → 音频目录 添加"
            return
        }
        Thread {
            val tracks = MusicScanner.scanUserPathsCached(this, cfg.musicDirs, force = false)
            runOnUiThread {
                allTracks = tracks
                playlist.replaceAll(tracks, keepIndex = true)
                playlist.changeMode(cfg.playMode)
                applyFilter(etSearch.text?.toString() ?: "")
                tvEmpty.visibility = if (tracks.isEmpty()) View.VISIBLE else View.GONE
            }
        }.start()
    }

    private fun applyFilter(q: String) {
        val query = q.trim().lowercase()
        val order = playlist.displayOrder()
        filtered = order.mapNotNull { idx ->
            val track = playlist.tracks.getOrNull(idx) ?: return@mapNotNull null
            if (query.isEmpty()) {
                idx to track
            } else {
                val hay = "${track.title} ${track.displayArtist()} ${track.displayAlbum()} ${track.fileNameBase()}"
                    .lowercase()
                if (hay.contains(query)) idx to track else null
            }
        }
        if (filtered.isEmpty() && allTracks.isNotEmpty() && playlist.isEmpty()) {
            filtered = allTracks.mapIndexed { i, t ->
                if (query.isEmpty() || "${t.title} ${t.displayArtist()}".lowercase().contains(query)) i to t
                else null
            }.filterNotNull()
        }
        adapter.update(filtered.map { it.second }, theme)
        refreshMarks()
        tvEmpty.visibility = if (filtered.isEmpty()) View.VISIBLE else View.GONE
    }

    private fun refreshMarks() {
        val playingDisplayIdx = filtered.indexOfFirst { it.first == playlist.index }
        val queuedDisplay = HashSet<Int>()
        val q = playlist.queuedIndices()
        filtered.forEachIndexed { displayIdx, pair ->
            if (pair.first in q) queuedDisplay.add(displayIdx)
        }
        adapter.setMarks(playingDisplayIdx, queuedDisplay)
        // 顶部队列数指示（对应 TUI 状态栏"队列 N"）
        val n = playlist.queueLen()
        if (n > 0) {
            tvQueueCount.text = "队列$n"
            tvQueueCount.visibility = View.VISIBLE
        } else {
            tvQueueCount.visibility = View.GONE
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        setResult(if (playlist.hasQueue()) RESULT_QUEUE else RESULT_CANCELED)
        super.onBackPressed()
    }
}
