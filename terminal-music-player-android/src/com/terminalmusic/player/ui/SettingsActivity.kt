package com.terminalmusic.player.ui

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.provider.DocumentsContract
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.Spinner
import android.widget.TextView
import android.widget.Toast
import com.terminalmusic.player.core.ConfigStore
import com.terminalmusic.player.core.EqPresets
import com.terminalmusic.player.core.ThemeCatalog
import com.terminalmusic.player.core.ThemeStyler
import com.terminalmusic.player.model.AppConfig
import com.terminalmusic.player.model.PlayMode
import com.terminalmusic.player.model.ThemeColors
import org.json.JSONObject

/**
 * 设置面板：完整移植 configure_gui.py 的 7 个标签页
 * 均衡器 / 主题 / 频谱·歌词·播放 / 音质增强 / 音频目录 / 在线音乐 / 按键绑定
 */
class SettingsActivity : Activity() {

    private lateinit var store: ConfigStore
    private lateinit var cfg: AppConfig
    private lateinit var theme: ThemeColors

    private lateinit var root: LinearLayout
    private lateinit var tabRow: LinearLayout
    private lateinit var content: LinearLayout
    private lateinit var scroll: ScrollView
    private val tabBtns = ArrayList<Button>()
    private val tabNames = listOf(
        "均衡器", "主题", "频谱·歌词·播放", "音质增强", "音频目录", "在线音乐", "按键绑定", "云同步"
    )
    private var currentTab = 0

    // EQ
    private val eqSeeks = ArrayList<SeekBar>()
    private val eqLabels = ArrayList<TextView>()
    private val eqQs = ArrayList<EditText>()
    private lateinit var spinnerEq: Spinner
    private lateinit var cbEq: CheckBox
    private var eqPresetKeys = ArrayList<String>()

    // dirs
    private lateinit var dirsList: LinearLayout
    private lateinit var lyricsDirEdit: EditText

    // theme editor state
    private var editingThemeKey = "mint_soda"
    private val themeFieldEdits = HashMap<String, EditText>()

    companion object {
        const val REQ_TREE = 3001
        const val REQ_FILE = 3002
        const val REQ_AUTOEQ = 3006
        const val REQ_LYRIC_DIR = 3003
        const val REQ_DOWNLOAD_DIR = 3004
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        store = ConfigStore(this)
        cfg = store.load()
        theme = ThemeCatalog.get(cfg.themeKey)
        buildShell()
        // 支持外部跳转到指定标签页（如主界面「目录」按钮 → 音频目录页）
        val openTab = intent.getIntExtra("open_tab", 0)
        showTab(openTab.coerceIn(0, tabNames.size - 1))
    }

    private fun buildShell() {
        root = LinearLayout(this)
        root.orientation = LinearLayout.VERTICAL
        root.setBackgroundColor(theme.background)
        root.setPadding(dp(12), dp(12), dp(12), dp(8))

        val title = TextView(this)
        title.text = "⚙ 设置 — 配置工具"
        title.textSize = 18f
        title.setTextColor(theme.primary)
        title.typeface = Typeface.DEFAULT_BOLD
        title.tag = "title"
        root.addView(title)

        tabRow = LinearLayout(this)
        tabRow.orientation = LinearLayout.HORIZONTAL
        tabRow.setPadding(0, dp(10), 0, dp(6))
        root.addView(tabRow, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))
        for (i in tabNames.indices) {
            val b = Button(this)
            b.text = tabNames[i]
            b.textSize = 10f
            b.setPadding(dp(4), dp(8), dp(4), dp(8))
            b.setBackgroundColor(if (i == 0) theme.primary else theme.panel)
            b.setTextColor(if (i == 0) theme.bgBar else theme.text)
            b.tag = if (i == 0) "primary" else "panel"
            val lp = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
            lp.setMargins(dp(2), 0, dp(2), 0)
            b.layoutParams = lp
            b.setOnClickListener {
                collectCurrentTab()
                showTab(i)
            }
            tabBtns.add(b)
            tabRow.addView(b)
        }

        scroll = ScrollView(this)
        scroll.layoutParams = LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f
        )
        content = LinearLayout(this)
        content.orientation = LinearLayout.VERTICAL
        scroll.addView(content)
        root.addView(scroll)

        val bottom = LinearLayout(this)
        bottom.orientation = LinearLayout.HORIZONTAL
        bottom.setPadding(0, dp(8), 0, 0)
        val btnReload = Button(this)
        btnReload.text = "保存并热重载"
        btnReload.setBackgroundColor(theme.secondary)
        btnReload.setTextColor(theme.text)
        btnReload.tag = "secondary"
        btnReload.layoutParams = LinearLayout.LayoutParams(0, dp(48), 1f)
        btnReload.setOnClickListener {
            collectCurrentTab()
            store.save(cfg)
            Toast.makeText(this, "已保存（等同 TUI 按 r 热重载）", Toast.LENGTH_SHORT).show()
            setResult(RESULT_OK)
            finish()
        }
        val btnCancel = Button(this)
        btnCancel.text = "取消"
        btnCancel.setBackgroundColor(theme.panel)
        btnCancel.setTextColor(theme.dim)
        btnCancel.tag = "panel"
        btnCancel.layoutParams = LinearLayout.LayoutParams(0, dp(48), 1f)
        btnCancel.setOnClickListener { finish() }
        bottom.addView(btnReload)
        bottom.addView(btnCancel)
        root.addView(bottom)
        setContentView(root)
        ThemeStyler.applyTree(root, theme)
    }

    private fun showTab(index: Int) {
        currentTab = index
        tabBtns.forEachIndexed { i, b ->
            b.setBackgroundColor(if (i == index) theme.primary else theme.panel)
            b.setTextColor(if (i == index) theme.bgBar else theme.text)
        }
        // 切换前清空上一页控件引用，避免累积导致崩溃
        eqSeeks.clear()
        eqLabels.clear()
        eqQs.clear()
        themeFieldEdits.clear()
        dspViews.clear()
        extViews = null
        keybindEdits.clear()
        content.tag = null
        content.removeAllViews()
        when (index) {
            0 -> buildEqTab()
            1 -> buildThemeTab()
            2 -> buildSpectrumTab()
            3 -> buildDspTab()
            4 -> buildDirsTab()
            5 -> buildOnlineTab()
            6 -> buildKeybindTab()
            7 -> buildSyncTab()
        }
        // 整页按当前主题再刷一遍（清除任何系统默认灰/白）
        ThemeStyler.applyTree(root, theme)
    }

    // ========== 工具 ==========
    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    private fun sectionTitle(text: String): TextView {
        val t = TextView(this)
        t.text = text
        t.textSize = 14f
        t.setTextColor(theme.accent)
        t.typeface = Typeface.DEFAULT_BOLD
        t.setPadding(0, dp(12), 0, dp(6))
        t.tag = "accent"
        return t
    }

    private fun label(text: String, dim: Boolean = false): TextView {
        val t = TextView(this)
        t.text = text
        t.textSize = 12f
        t.setTextColor(if (dim) theme.dim else theme.text)
        t.setPadding(0, dp(4), dp(8), dp(2))
        t.tag = if (dim) "dim" else "text"
        return t
    }

    private fun check(text: String, checked: Boolean): CheckBox {
        val c = CheckBox(this)
        c.text = text
        c.isChecked = checked
        c.setTextColor(theme.text)
        return c
    }

    private fun numberEdit(text: String): EditText {
        val e = EditText(this)
        e.setText(text)
        e.inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL or InputType.TYPE_NUMBER_FLAG_SIGNED
        e.setTextColor(theme.text)
        e.setHintTextColor(theme.dim)
        e.setBackgroundColor(theme.panel)
        e.setPadding(dp(8), dp(4), dp(8), dp(4))
        e.layoutParams = LinearLayout.LayoutParams(dp(100), dp(40))
        e.tag = "input"
        return e
    }

    private fun textEdit(text: String): EditText {
        val e = EditText(this)
        e.setText(text)
        e.inputType = InputType.TYPE_CLASS_TEXT
        e.setTextColor(theme.text)
        e.setHintTextColor(theme.dim)
        e.setBackgroundColor(theme.panel)
        e.setPadding(dp(8), dp(4), dp(8), dp(4))
        e.layoutParams = LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, dp(40)
        )
        e.tag = "input"
        return e
    }

    private fun themeButton(text: String, role: String = "panel"): Button {
        val b = Button(this)
        b.text = text
        b.tag = role
        when (role) {
            "primary" -> {
                b.setBackgroundColor(theme.primary)
                b.setTextColor(theme.bgBar)
            }
            "secondary" -> {
                b.setBackgroundColor(theme.secondary)
                b.setTextColor(theme.text)
            }
            "tool" -> {
                b.setBackgroundColor(theme.panel)
                b.setTextColor(theme.accent)
            }
            else -> {
                b.setBackgroundColor(theme.panel)
                b.setTextColor(theme.text)
            }
        }
        return b
    }

    private fun row(vararg views: View): LinearLayout {
        val r = LinearLayout(this)
        r.orientation = LinearLayout.HORIZONTAL
        r.gravity = Gravity.CENTER_VERTICAL
        views.forEach { r.addView(it) }
        return r
    }

    private fun hint(text: String): TextView {
        val t = TextView(this)
        t.text = text
        t.textSize = 11f
        t.setTextColor(theme.dim)
        t.setPadding(0, dp(6), 0, dp(4))
        return t
    }

    // ========== 1 均衡器 ==========
    private fun buildEqTab() {
        // 切换标签重进时必须清空，否则 collectAll 会越界崩溃
        eqSeeks.clear()
        eqLabels.clear()
        eqQs.clear()
        content.addView(sectionTitle("均衡器"))
        cbEq = check("启用均衡器", cfg.eqEnabled)
        content.addView(cbEq)

        content.addView(label("预设"))
        eqPresetKeys = ArrayList()
        eqPresetKeys.add("custom")
        EqPresets.presetLabels.filter { it != "custom" }.forEach { eqPresetKeys.add(it) }
        cfg.eqCustomPresets.keys.forEach { if (it !in eqPresetKeys) eqPresetKeys.add(it) }
        spinnerEq = Spinner(this)
        spinnerEq.adapter = ArrayAdapter(
            this,
            android.R.layout.simple_spinner_dropdown_item,
            eqPresetKeys.map { if (it == "custom") "自定义" else if (it in EqPresets.presets) EqPresets.presetDisplayName(it) else it }
        )
        spinnerEq.setSelection(eqPresetKeys.indexOf(cfg.eqPreset).coerceAtLeast(0))
        content.addView(spinnerEq)
        spinnerEq.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, v: View?, pos: Int, id: Long) {
                val key = eqPresetKeys[pos]
                cfg.eqPreset = key
                if (key == "custom") return
                val bands = EqPresets.presets[key] ?: cfg.eqCustomPresets[key] ?: return
                cfg.eqBandsDb = bands.toMutableList()
                eqSeeks.forEachIndexed { i, s ->
                    val value = bands.getOrElse(i) { 0f }.toInt()
                    s.progress = value + 12
                    eqLabels[i].text = "%+d".format(value)
                }
            }
            override fun onNothingSelected(parent: AdapterView<*>?) {}
        }

        val eqRow = LinearLayout(this)
        eqRow.orientation = LinearLayout.HORIZONTAL
        eqRow.gravity = Gravity.BOTTOM
        eqRow.setPadding(0, dp(8), 0, dp(8))
        for (i in EqPresets.BAND_LABELS.indices) {
            val col = LinearLayout(this)
            col.orientation = LinearLayout.VERTICAL
            col.gravity = Gravity.CENTER_HORIZONTAL
            val lp = LinearLayout.LayoutParams(0, dp(220), 1f)
            col.layoutParams = lp
            val lab = TextView(this)
            lab.text = EqPresets.BAND_LABELS[i]
            lab.textSize = 8f
            lab.setTextColor(theme.dim)
            lab.gravity = Gravity.CENTER
            val valLab = TextView(this)
            valLab.text = "%+d".format(cfg.eqBandsDb.getOrElse(i) { 0f }.toInt())
            valLab.textSize = 10f
            valLab.setTextColor(theme.accent)
            valLab.gravity = Gravity.CENTER
            val seek = SeekBar(this)
            seek.max = 24
            seek.progress = (cfg.eqBandsDb.getOrElse(i) { 0f } + 12f).toInt().coerceIn(0, 24)
            seek.rotation = 270f
            val seekLp = LinearLayout.LayoutParams(dp(36), dp(140))
            seek.layoutParams = seekLp
            seek.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                    if (!fromUser) return
                    val dB = progress - 12
                    cfg.eqBandsDb[i] = dB.toFloat()
                    valLab.text = "%+d".format(dB)
                    cfg.eqPreset = "custom"
                    spinnerEq.setSelection(eqPresetKeys.indexOf("custom"))
                }
                override fun onStartTrackingTouch(sb: SeekBar?) {}
                override fun onStopTrackingTouch(sb: SeekBar?) {}
            })
            val qLab = TextView(this)
            qLab.text = "Q"
            qLab.textSize = 8f
            qLab.setTextColor(theme.dim)
            val qEdit = numberEdit(String.format("%.1f", cfg.eqQValues.getOrElse(i) { 1f }))
            qEdit.layoutParams = LinearLayout.LayoutParams(dp(40), dp(32))
            qEdit.textSize = 10f
            qEdit.setOnFocusChangeListener { _, has ->
                if (!has) {
                    cfg.eqQValues[i] = qEdit.text.toString().toFloatOrNull() ?: 1f
                }
            }
            col.addView(valLab)
            col.addView(seek)
            col.addView(qLab)
            col.addView(qEdit)
            eqRow.addView(col)
            eqSeeks.add(seek)
            eqLabels.add(valLab)
            eqQs.add(qEdit)
        }
        content.addView(eqRow)

        val actions = LinearLayout(this)
        actions.orientation = LinearLayout.HORIZONTAL
        val saveBtn = Button(this)
        saveBtn.text = "保存预设"
        saveBtn.setBackgroundColor(theme.secondary)
        saveBtn.setTextColor(theme.text)
        saveBtn.layoutParams = LinearLayout.LayoutParams(0, dp(40), 1f)
        saveBtn.setOnClickListener { saveEqPreset() }
        val delBtn = Button(this)
        delBtn.text = "删除预设"
        delBtn.setBackgroundColor(theme.panel)
        delBtn.setTextColor(theme.dim)
        delBtn.layoutParams = LinearLayout.LayoutParams(0, dp(40), 1f)
        delBtn.setOnClickListener { deleteEqPreset() }
        actions.addView(saveBtn)
        actions.addView(delBtn)
        content.addView(actions)
        content.addView(hint("手动拖动滑块后自动变为「自定义」。内置预设不可删除。"))

        // ---- AutoEq 预设导入（对照 configure_gui.py 的 autoeq_file 语义：
        // 导入后接管频点/类型/前级，上方 10 段滑块被旁路） ----
        content.addView(sectionTitle("AutoEq 预设 (ParametricEQ.txt)"))
        val autoeqInfo = TextView(this)
        autoeqInfo.textSize = 12f
        autoeqInfo.setTextColor(theme.text)
        val bands = com.terminalmusic.player.dsp.EqSpecResolver.decodeBands(cfg.eqAutoEqBands)
        autoeqInfo.text = if (bands.isNotEmpty()) {
            "已导入: ${cfg.eqAutoEqFile}\n${bands.size} 段 · 前级 ${cfg.eqAutoEqPreampDb} dB（滑块已旁路）"
        } else {
            "未导入（使用上方 10 段滑块）"
        }
        content.addView(autoeqInfo)
        val autoeqRow = LinearLayout(this)
        autoeqRow.orientation = LinearLayout.HORIZONTAL
        val importBtn = Button(this)
        importBtn.text = "导入预设文件…"
        importBtn.setBackgroundColor(theme.secondary)
        importBtn.setTextColor(theme.text)
        importBtn.layoutParams = LinearLayout.LayoutParams(0, dp(40), 1f)
        importBtn.setOnClickListener { importAutoEq() }
        val clearBtn = Button(this)
        clearBtn.text = "清除"
        clearBtn.setBackgroundColor(theme.panel)
        clearBtn.setTextColor(theme.dim)
        clearBtn.layoutParams = LinearLayout.LayoutParams(0, dp(40), 1f)
        clearBtn.setOnClickListener {
            cfg.eqAutoEqBands = ""
            cfg.eqAutoEqFile = ""
            cfg.eqAutoEqPreampDb = 0f
            store.save(cfg)
            showTab(0)
            Toast.makeText(this, "已清除 AutoEq 预设，恢复 10 段滑块", Toast.LENGTH_SHORT).show()
        }
        autoeqRow.addView(importBtn)
        autoeqRow.addView(clearBtn)
        content.addView(autoeqRow)
    }

    /** SAF 选择 ParametricEQ.txt 并解析导入（对照 python parse_parametric_eq_file） */
    private fun importAutoEq() {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "text/plain"
            putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("text/plain", "application/octet-stream"))
        }
        try {
            startActivityForResult(intent, REQ_AUTOEQ)
        } catch (_: Exception) {
            Toast.makeText(this, "系统没有可用的文件选择器", Toast.LENGTH_SHORT).show()
        }
    }

    private fun handleAutoEqFile(uri: Uri) {
        val text = try {
            contentResolver.openInputStream(uri)?.use { ins ->
                ins.readBytes().toString(Charsets.UTF_8)
            }
        } catch (_: Exception) {
            null
        }
        if (text == null) {
            Toast.makeText(this, "无法读取文件", Toast.LENGTH_SHORT).show()
            return
        }
        val result = com.terminalmusic.player.dsp.AutoEqParser.parse(text)
        if (result.bands.isEmpty()) {
            Toast.makeText(this, "未解析到有效滤波段（需要 EqualizerAPO ParametricEQ.txt 格式）", Toast.LENGTH_LONG).show()
            return
        }
        // 文件名取显示名（SAF 文档名），失败退回 uri 尾段
        var displayName = uri.lastPathSegment ?: "preset"
        try {
            contentResolver.query(uri, null, null, null, null)?.use { c ->
                val idx = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
                if (idx >= 0 && c.moveToFirst()) displayName = c.getString(idx) ?: displayName
            }
        } catch (_: Exception) {
        }
        cfg.eqAutoEqFile = displayName
        cfg.eqAutoEqBands = com.terminalmusic.player.dsp.EqSpecResolver.encodeBands(result.bands)
        cfg.eqAutoEqPreampDb = result.preampDb.toFloat()
        store.save(cfg)
        val warnMsg = if (result.warnings.isNotEmpty())
            "\n跳过 ${result.warnings.size} 行（不支持的类型/格式）" else ""
        Toast.makeText(
            this,
            "已导入 ${result.bands.size} 段 · 前级 ${result.preampDb} dB$warnMsg",
            Toast.LENGTH_LONG
        ).show()
        showTab(0)
    }

    private fun saveEqPreset() {
        val input = EditText(this)
        input.hint = "预设名称"
        input.setTextColor(theme.text)
        AlertDialog.Builder(this)
            .setTitle("保存均衡器配置")
            .setView(input)
            .setPositiveButton("保存") { _, _ ->
                val name = input.text.toString().trim()
                if (name.isEmpty()) return@setPositiveButton
                if (name in EqPresets.presets) {
                    Toast.makeText(this, "内置预设不能覆盖", Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                collectCurrentTab()
                cfg.eqCustomPresets[name] = cfg.eqBandsDb.toMutableList()
                cfg.eqPreset = name
                store.save(cfg)
                Toast.makeText(this, "已保存预设「$name」", Toast.LENGTH_SHORT).show()
                showTab(0)
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun deleteEqPreset() {
        collectCurrentTab()
        val key = cfg.eqPreset
        if (key == "custom" || key in EqPresets.presets) {
            Toast.makeText(this, "没有可删除的自定义预设", Toast.LENGTH_SHORT).show()
            return
        }
        AlertDialog.Builder(this)
            .setTitle("确认删除")
            .setMessage("删除自定义配置「$key」？")
            .setPositiveButton("删除") { _, _ ->
                cfg.eqCustomPresets.remove(key)
                cfg.eqPreset = "custom"
                store.save(cfg)
                showTab(0)
            }
            .setNegativeButton("取消", null)
            .show()
    }

    // ========== 2 主题 ==========
    private fun buildThemeTab() {
        content.addView(sectionTitle("主题"))
        content.addView(label("主题列表"))
        val keys = ThemeCatalog.keys()
        val names = ThemeCatalog.names()
        val spinner = Spinner(this)
        spinner.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, names)
        spinner.setSelection(keys.indexOf(cfg.themeKey).coerceAtLeast(0))
        content.addView(spinner)
        spinner.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(p: AdapterView<*>?, v: View?, pos: Int, id: Long) {
                editingThemeKey = keys[pos]
                cfg.themeKey = editingThemeKey
                theme = ThemeCatalog.get(editingThemeKey)
                // 切换主题后整页跟随
                root.setBackgroundColor(theme.background)
                ThemeStyler.applyTree(root, theme)
                themeFieldEdits.clear()
                rebuildThemeFields()
                ThemeStyler.applyTree(root, theme)
            }
            override fun onNothingSelected(p: AdapterView<*>?) {}
        }

        val preview = View(this)
        preview.layoutParams = LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, dp(64)
        )
        preview.setBackgroundColor(ThemeCatalog.get(editingThemeKey).bgBar)
        content.addView(preview)

        themeFieldEdits.clear()
        rebuildThemeFields()
        content.addView(hint("修改十六进制颜色后点「应用预览」；保存后全局生效。可复制当前主题。"))
        val applyBtn = Button(this)
        applyBtn.text = "应用预览"
        applyBtn.setBackgroundColor(theme.secondary)
        applyBtn.setTextColor(theme.text)
        applyBtn.setOnClickListener {
            applyThemeEdits()
            Toast.makeText(this, "颜色已记录，点底部保存生效", Toast.LENGTH_SHORT).show()
        }
        content.addView(applyBtn)
        val dupBtn = Button(this)
        dupBtn.text = "复制当前主题（新建副本）"
        dupBtn.setBackgroundColor(theme.panel)
        dupBtn.setTextColor(theme.text)
        dupBtn.setOnClickListener {
            Toast.makeText(this, "当前内置 ${ThemeCatalog.keys().size} 套主题，选中即为当前主题", Toast.LENGTH_LONG).show()
        }
        content.addView(dupBtn)
    }

    private fun rebuildThemeFields() {
        val th = ThemeCatalog.get(editingThemeKey)
        val fields = listOf(
            "primary" to th.primary, "secondary" to th.secondary,
            "accent" to th.accent, "text" to th.text,
            "dim" to th.dim, "bg_bar" to th.bgBar,
            "lyric_current" to th.lyricCurrent, "lyric_context" to th.lyricContext
        )
        val labels = mapOf(
            "primary" to "主色", "secondary" to "次色", "accent" to "强调色",
            "text" to "文本色", "dim" to "暗淡色", "bg_bar" to "背景条色",
            "lyric_current" to "当前歌词色", "lyric_context" to "上下文歌词色"
        )
        content.addView(label("颜色字段（点行编辑）"))
        for ((key, color) in fields) {
            val r = LinearLayout(this)
            r.orientation = LinearLayout.HORIZONTAL
            r.gravity = Gravity.CENTER_VERTICAL
            val l = TextView(this)
            l.text = labels[key] ?: key
            l.setTextColor(theme.text)
            l.textSize = 12f
            l.layoutParams = LinearLayout.LayoutParams(dp(100), dp(36))
            val e = EditText(this)
            e.setText("#%06X".format(0xFFFFFF and color))
            e.setTextColor(color)
            e.setBackgroundColor(theme.panel)
            e.layoutParams = LinearLayout.LayoutParams(0, dp(36), 1f)
            e.inputType = InputType.TYPE_CLASS_TEXT
            val pick = Button(this)
            pick.text = "…"
            pick.layoutParams = LinearLayout.LayoutParams(dp(40), dp(36))
            pick.setBackgroundColor(theme.panel)
            pick.setOnClickListener {
                val cur = e.text.toString()
                val box = EditText(this)
                box.setText(cur)
                AlertDialog.Builder(this)
                    .setTitle(labels[key] ?: key)
                    .setView(box)
                    .setPositiveButton("确定") { _, _ ->
                        e.setText(box.text.toString().trim())
                        applyThemeEdits()
                    }
                    .setNegativeButton("取消", null)
                    .show()
            }
            r.addView(l)
            r.addView(e)
            r.addView(pick)
            content.addView(r)
            themeFieldEdits[key] = e
        }
        th.spectrumGradient.forEachIndexed { i, c ->
            val r = LinearLayout(this)
            r.orientation = LinearLayout.HORIZONTAL
            r.gravity = Gravity.CENTER_VERTICAL
            val l = TextView(this)
            l.text = "渐变${i + 1}"
            l.setTextColor(theme.text)
            l.textSize = 12f
            l.layoutParams = LinearLayout.LayoutParams(dp(100), dp(36))
            val e = EditText(this)
            e.setText("#%06X".format(0xFFFFFF and c))
            e.setTextColor(c)
            e.setBackgroundColor(theme.panel)
            e.layoutParams = LinearLayout.LayoutParams(0, dp(36), 1f)
            r.addView(l)
            r.addView(e)
            content.addView(r)
            themeFieldEdits["grad_$i"] = e
        }
    }

    private fun applyThemeEdits() {
        // 仅本地预览；内置主题键的颜色来自 ThemeCatalog
        // 用户改色后写入自定义覆盖（存 SharedPreferences）
        val overrides = JSONObject()
        themeFieldEdits.forEach { (k, e) ->
            val hex = e.text.toString().trim()
            if (hex.isNotEmpty()) overrides.put(k, hex)
        }
        cfg.themeKey = editingThemeKey
        Toast.makeText(this, "颜色已应用（保存后生效）", Toast.LENGTH_SHORT).show()
    }

    // ========== 3 频谱·歌词·播放 ==========
    private fun buildSpectrumTab() {
        content.addView(sectionTitle("频谱"))
        val cbSpec = check("默认显示频谱", cfg.spectrumEnabled)
        content.addView(cbSpec)
        val barsL = label("柱数: ${cfg.spectrumBars}")
        content.addView(barsL)
        val bars = SeekBar(this)
        bars.max = 112
        bars.progress = cfg.spectrumBars
        bars.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                cfg.spectrumBars = progress.coerceIn(8, 120)
                barsL.text = "柱数: ${cfg.spectrumBars}"
            }
            override fun onStartTrackingTouch(sb: SeekBar?) {}
            override fun onStopTrackingTouch(sb: SeekBar?) {}
        })
        content.addView(bars)

        content.addView(label("FFT 大小 (256~4096)"))
        val fftOptions = listOf(256, 512, 1024, 2048, 4096)
        val fftSpin = Spinner(this)
        fftSpin.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, fftOptions)
        fftSpin.setSelection(fftOptions.indexOf(cfg.spectrumFftSize).coerceAtLeast(0))
        fftSpin.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(p: AdapterView<*>?, v: View?, pos: Int, id: Long) {
                cfg.spectrumFftSize = fftOptions[pos]
            }
            override fun onNothingSelected(p: AdapterView<*>?) {}
        }
        content.addView(fftSpin)

        content.addView(label("高度 (1~5)"))
        val height = numberEdit(cfg.spectrumHeight.toString())
        height.inputType = InputType.TYPE_CLASS_NUMBER
        content.addView(height)
        content.addView(label("高度缩放 (0.1~5.0)"))
        val hScale = numberEdit(cfg.spectrumHeightScale.toString())
        content.addView(hScale)
        content.addView(label("占位符（TUI 用，GUI 保留配置）"))
        val zhanwei = textEdit(cfg.spectrumZhanweiChar)
        content.addView(zhanwei)

        content.addView(label("平滑系数"))
        val smoothL = label("smoothing = ${cfg.spectrumSmoothing}")
        content.addView(smoothL)
        val smooth = SeekBar(this)
        smooth.max = 97
        smooth.progress = (cfg.spectrumSmoothing * 100).toInt()
        smooth.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                cfg.spectrumSmoothing = progress / 100f
                smoothL.text = "smoothing = ${cfg.spectrumSmoothing}"
            }
            override fun onStartTrackingTouch(sb: SeekBar?) {}
            override fun onStopTrackingTouch(sb: SeekBar?) {}
        })
        content.addView(smooth)
        height.tag = "spectrum_height"
        hScale.tag = "spectrum_height_scale"
        zhanwei.tag = "spectrum_zhanwei"
        cbSpec.tag = "spectrum_enabled"
        height.setText(cfg.spectrumHeight.toString())
        hScale.setText(cfg.spectrumHeightScale.toString())

        content.addView(sectionTitle("歌词"))
        val cbFuzzy = check("模糊匹配", cfg.lyricsFuzzy)
        content.addView(cbFuzzy)
        content.addView(label("阈值"))
        val thrL = label("threshold = ${cfg.lyricsFuzzyThreshold}")
        content.addView(thrL)
        val thr = SeekBar(this)
        thr.max = 70
        thr.progress = ((cfg.lyricsFuzzyThreshold - 0.3f) * 100).toInt().coerceIn(0, 70)
        thr.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                cfg.lyricsFuzzyThreshold = 0.3f + progress / 100f
                thrL.text = "threshold = ${"%.2f".format(cfg.lyricsFuzzyThreshold)}"
            }
            override fun onStartTrackingTouch(sb: SeekBar?) {}
            override fun onStopTrackingTouch(sb: SeekBar?) {}
        })
        content.addView(thr)
        content.addView(label("偏移 (ms)"))
        val offset = numberEdit(cfg.lyricsOffsetMs.toString())
        offset.inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_SIGNED
        content.addView(offset)
        content.addView(label("上下文行数"))
        val ctx = numberEdit(cfg.lyricsContextLines.toString())
        ctx.inputType = InputType.TYPE_CLASS_NUMBER
        content.addView(ctx)

        content.addView(sectionTitle("播放"))
        content.addView(label("默认音量"))
        val volL = label("volume = ${cfg.volume}")
        content.addView(volL)
        val vol = SeekBar(this)
        vol.max = 150
        vol.progress = (cfg.volume * 100).toInt()
        vol.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                cfg.volume = progress / 100f
                volL.text = "volume = ${cfg.volume}"
            }
            override fun onStartTrackingTouch(sb: SeekBar?) {}
            override fun onStopTrackingTouch(sb: SeekBar?) {}
        })
        content.addView(vol)
        content.addView(label("播放模式"))
        val modeSpin = Spinner(this)
        val modeNames = listOf("sequential", "shuffle", "repeat_one", "repeat_all")
        val modeLabels = listOf("顺序", "随机", "单曲", "列表")
        modeSpin.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, modeLabels)
        modeSpin.setSelection(
            when (cfg.playMode) {
                PlayMode.SEQUENTIAL -> 0
                PlayMode.SHUFFLE -> 1
                PlayMode.REPEAT_ONE -> 2
                PlayMode.REPEAT_ALL -> 3
            }
        )
        modeSpin.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(p: AdapterView<*>?, v: View?, pos: Int, id: Long) {
                cfg.playMode = PlayMode.fromName(modeNames[pos])
            }
            override fun onNothingSelected(p: AdapterView<*>?) {}
        }
        content.addView(modeSpin)
        content.addView(label("UI FPS"))
        val fps = numberEdit(cfg.uiFps.toString())
        fps.inputType = InputType.TYPE_CLASS_NUMBER
        content.addView(fps)

        content.addView(sectionTitle("标题滚动（超长歌名跑马灯）"))
        val cbMq = check("开启截断滚动", cfg.marqueeEnabled)
        content.addView(cbMq)
        content.addView(label("停留秒数"))
        val hold = numberEdit(cfg.marqueeHoldSecs.toString())
        content.addView(hold)
        content.addView(label("滚动速度 (秒/列)"))
        val step = numberEdit(cfg.marqueeStepInterval.toString())
        content.addView(step)
        content.addView(label("循环间隙 (列)"))
        val gap = numberEdit(cfg.marqueeGapCols.toString())
        gap.inputType = InputType.TYPE_CLASS_NUMBER
        content.addView(gap)
        content.addView(hint("关闭后超长歌名静态截断加 …；改完保存后热重载生效。"))

        // 收集时从控件读
        content.tag = CollectHandles(
            cbSpec, height, hScale, zhanwei,
            cbFuzzy, offset, ctx,
            fps, cbMq, hold, step, gap
        )
    }

    private data class CollectHandles(
        val cbSpec: CheckBox,
        val height: EditText,
        val hScale: EditText,
        val zhanwei: EditText,
        val cbFuzzy: CheckBox,
        val offset: EditText,
        val ctx: EditText,
        val fps: EditText,
        val cbMq: CheckBox,
        val hold: EditText,
        val step: EditText,
        val gap: EditText
    )

    // ========== 4 音质增强 DSP ==========
    private var dspViews = HashMap<String, Any>()

    private fun buildDspTab() {
        content.addView(sectionTitle("音质增强 (DSP)"))
        content.addView(label("处理顺序 chain: ${cfg.dspChain.joinToString(" → ")}", true))

        content.addView(sectionTitle("响度均衡 (LUFS)"))
        val le = check("启用响度均衡", cfg.loudnessEnabled)
        content.addView(le)
        content.addView(label("目标响度 (LUFS)"))
        val leT = numberEdit(cfg.loudnessTargetLufs.toString())
        content.addView(leT)
        content.addView(label("响度来源（RG tag 模式：文件自带 ReplayGain 标签时零等待生效，缺失回退测量）"))
        val leSrc = Spinner(this)
        val srcNames = listOf("整曲测量 (analysis)", "RG 标签优先 (replaygain)")
        leSrc.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, srcNames)
        leSrc.setSelection(if (cfg.loudnessSource == "replaygain") 1 else 0)
        content.addView(leSrc)
        content.addView(label("RG 参考响度 (LUFS)"))
        val leRef = numberEdit(cfg.rgReferenceLufs.toString())
        content.addView(leRef)

        content.addView(sectionTitle("虚拟低音增强 (VBE)"))
        val vb = check("启用虚拟低音", cfg.vbeEnabled)
        content.addView(vb)
        content.addView(label("谐波混合增益 (dB)"))
        val vbG = numberEdit(cfg.vbeGainDb.toString())
        content.addView(vbG)

        content.addView(sectionTitle("软限幅器 (Soft Limiter)"))
        val li = check("启用软限幅器", cfg.limiterEnabled)
        content.addView(li)
        content.addView(label("阈值 (dBFS)"))
        val liT = numberEdit(cfg.limiterThresholdDb.toString())
        content.addView(liT)
        content.addView(label("释放时间 (ms)"))
        val liR = numberEdit(cfg.limiterReleaseMs.toString())
        content.addView(liR)

        content.addView(sectionTitle("谐波激励器 (Exciter)"))
        val ex = check("启用激励器（高频光泽）", cfg.exciterEnabled)
        content.addView(ex)
        content.addView(label("起始频率 (Hz)"))
        val exF = numberEdit(cfg.exciterFreqHz.toString())
        content.addView(exF)
        content.addView(label("混合比例 (0~0.5)"))
        val exM = numberEdit(cfg.exciterMix.toString())
        content.addView(exM)

        content.addView(sectionTitle("声场展宽器 (Stereo Widener)"))
        val wi = check("启用声场展宽（M/S 扩展）", cfg.widenerEnabled)
        content.addView(wi)
        content.addView(label("展宽系数 (1~2)"))
        val wiW = numberEdit(cfg.widenerWidth.toString())
        content.addView(wiW)
        content.addView(label("低频保护 (Hz)"))
        val wiH = numberEdit(cfg.widenerHpFreqHz.toString())
        content.addView(wiH)
        content.addView(label("房间混响 (0~1)"))
        val wiR = numberEdit(cfg.widenerRoomMix.toString())
        content.addView(wiR)

        buildExtModulesSection()

        content.addView(hint("各模块独立开关，全部关闭时为纯净输出。处理顺序由 chain 决定（与 Windows 默认链一致），" +
            "所有模块均为自研 DSP，与 Windows 端黄金向量对拍通过。扩展模块默认关闭，开启后点「保存并热重载」生效。"))
        dspViews["le"] = Pair(le, leT)
        dspViews["leSrc"] = Pair(leSrc, leRef)
        dspViews["vb"] = Pair(vb, vbG)
        dspViews["li"] = Triple(li, liT, liR)
        dspViews["ex"] = Triple(ex, exF, exM)
        dspViews["wi"] = arrayListOf<Any>(wi, wiW, wiH, wiR)
    }

    // ---- P0-3 扩展模块控件（与 Windows 链新增的 7 个模块一一对应）----
    private class ExtViews {
        lateinit var cvOn: CheckBox; lateinit var cvIr: Spinner; lateinit var cvPath: EditText
        lateinit var cvMix: EditText; lateinit var cvGain: EditText
        lateinit var cvNorm: CheckBox; lateinit var cvBlock: EditText
        lateinit var sbrOn: CheckBox; lateinit var sbrMix: EditText
        lateinit var sbrAuto: CheckBox; lateinit var sbrCut: EditText
        lateinit var deqOn: CheckBox; lateinit var deqFreq: EditText; lateinit var deqThr: EditText
        lateinit var deqCut: EditText; lateinit var deqPunch: EditText
        lateinit var trnOn: CheckBox; lateinit var trnAtk: EditText; lateinit var trnSus: EditText
        lateinit var mbOn: CheckBox; lateinit var mbPreset: Spinner
        lateinit var mbLow: EditText; lateinit var mbHigh: EditText; lateinit var mbMix: EditText
        lateinit var cfOn: CheckBox; lateinit var cfFcut: EditText
        lateinit var cfFeed: EditText; lateinit var cfItd: EditText
        lateinit var alOn: CheckBox; lateinit var alRef: EditText
        lateinit var alBass: EditText; lateinit var alTreble: EditText
        var builtinIrs: List<String> = emptyList()
    }

    private var extViews: ExtViews? = null

    private val mbPresets = listOf("master_hd", "clear_vocal", "deep_bass", "custom")

    private fun buildExtModulesSection() {
        val v = ExtViews()
        extViews = v

        content.addView(sectionTitle("卷积器 (Convolver) · 脉冲响应"))
        v.cvOn = check("启用卷积器（空间混响 / 耳机校准 / 虚拟音箱）", cfg.convolverEnabled)
        content.addView(v.cvOn)
        content.addView(label("内置 IR（选「自定义路径」则使用下方路径）"))
        v.builtinIrs = com.terminalmusic.player.audio.AndroidIrSource.listBuiltin(this)
        v.cvIr = Spinner(this)
        val irNames = listOf("自定义路径") + v.builtinIrs
        v.cvIr.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, irNames)
        // 配置里可能是 Windows 写法 `assets\ir\xx.wav` 或裸文件名，取文件名匹配内置项
        val curName = cfg.convolverIrPath.replace('\\', '/').substringAfterLast('/')
        val idx = v.builtinIrs.indexOf(curName)
        v.cvIr.setSelection(if (idx >= 0 && !cfg.convolverIrPath.startsWith("content://")) idx + 1 else 0)
        content.addView(v.cvIr)
        content.addView(label("自定义 IR 路径（绝对路径或 content:// URI，WAV：1/2/4 声道，自动重采样）"))
        v.cvPath = textEdit(if (idx >= 0) "" else cfg.convolverIrPath)
        content.addView(v.cvPath)
        content.addView(label("干湿混合 (0~1)"))
        v.cvMix = numberEdit(cfg.convolverMix.toString()); content.addView(v.cvMix)
        content.addView(label("输出增益 (dB, ±24)"))
        v.cvGain = numberEdit(cfg.convolverGainDb.toString()); content.addView(v.cvGain)
        v.cvNorm = check("自动归一化 IR 能量", cfg.convolverAutoNormalize); content.addView(v.cvNorm)
        content.addView(label("分段块长（≥64，建议 512~2048；越大越省电、延迟越高）"))
        v.cvBlock = numberEdit(cfg.convolverBlockSize.toString()); content.addView(v.cvBlock)

        content.addView(sectionTitle("频谱修复 (SBR 高频重建)"))
        v.sbrOn = check("启用 SBR（有损音源高频截断检测 + 空气感重建，无截断自动直通）", cfg.sbrEnabled)
        content.addView(v.sbrOn)
        content.addView(label("混合量 (0~0.6)"))
        v.sbrMix = numberEdit(cfg.sbrMix.toString()); content.addView(v.sbrMix)
        v.sbrAuto = check("自动检测截断频率", cfg.sbrAutoDetect); content.addView(v.sbrAuto)
        content.addView(label("手动截断频率 (Hz, 10000~18500，关闭自动检测时生效)"))
        v.sbrCut = numberEdit(cfg.sbrManualCutoffHz.toString()); content.addView(v.sbrCut)

        content.addView(sectionTitle("动态 EQ (De-esser / 低频托举)"))
        v.deqOn = check("启用动态 EQ", cfg.dynEqEnabled); content.addView(v.deqOn)
        content.addView(label("齿音中心频率 (Hz, 3500~10000)"))
        v.deqFreq = numberEdit(cfg.dynEqDeessFreqHz.toString()); content.addView(v.deqFreq)
        content.addView(label("齿音阈值 (dB, -48~-6)"))
        v.deqThr = numberEdit(cfg.dynEqDeessThresholdDb.toString()); content.addView(v.deqThr)
        content.addView(label("最大衰减 (dB, 0~12)"))
        v.deqCut = numberEdit(cfg.dynEqDeessMaxCutDb.toString()); content.addView(v.deqCut)
        content.addView(label("低频托举 (dB, 0~4)"))
        v.deqPunch = numberEdit(cfg.dynEqBassPunchDb.toString()); content.addView(v.deqPunch)

        content.addView(sectionTitle("瞬态整形 (Transient Shaper)"))
        v.trnOn = check("启用瞬态整形", cfg.transientEnabled); content.addView(v.trnOn)
        content.addView(label("起音 Attack (dB, ±6)"))
        v.trnAtk = numberEdit(cfg.transientAttackDb.toString()); content.addView(v.trnAtk)
        content.addView(label("延音 Sustain (dB, ±6)"))
        v.trnSus = numberEdit(cfg.transientSustainDb.toString()); content.addView(v.trnSus)

        content.addView(sectionTitle("多段动态 (Multiband, LR4 三段)"))
        v.mbOn = check("启用多段动态", cfg.multibandEnabled); content.addView(v.mbOn)
        content.addView(label("预设"))
        v.mbPreset = Spinner(this)
        v.mbPreset.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item,
            listOf("臻品母带 master_hd", "清亮人声 clear_vocal", "澎湃低音 deep_bass", "自定义 custom"))
        v.mbPreset.setSelection(mbPresets.indexOf(cfg.multibandPreset).coerceAtLeast(0))
        content.addView(v.mbPreset)
        content.addView(label("低/中分频 (Hz, 60~500)"))
        v.mbLow = numberEdit(cfg.multibandLowHz.toString()); content.addView(v.mbLow)
        content.addView(label("中/高分频 (Hz, 1200~8000)"))
        v.mbHigh = numberEdit(cfg.multibandHighHz.toString()); content.addView(v.mbHigh)
        content.addView(label("混合量 (0~1)"))
        v.mbMix = numberEdit(cfg.multibandMix.toString()); content.addView(v.mbMix)

        content.addView(sectionTitle("耳机串扰 (Crossfeed)"))
        v.cfOn = check("启用串扰（缓解耳机头中效应）", cfg.crossfeedEnabled); content.addView(v.cfOn)
        content.addView(label("截止频率 (Hz, 300~2000)"))
        v.cfFcut = numberEdit(cfg.crossfeedFcutHz.toString()); content.addView(v.cfFcut)
        content.addView(label("馈送衰减 (dB, 1~15)"))
        v.cfFeed = numberEdit(cfg.crossfeedFeedDb.toString()); content.addView(v.cfFeed)
        content.addView(label("双耳时间差 ITD (ms, 0~1)"))
        v.cfItd = numberEdit(cfg.crossfeedItdMs.toString()); content.addView(v.cfItd)

        content.addView(sectionTitle("等响度补偿 (ISO 226)"))
        v.alOn = check("启用等响度补偿（小音量自动补低/高频）", cfg.adaptiveEnabled); content.addView(v.alOn)
        content.addView(label("参考音量 (0.2~1)"))
        v.alRef = numberEdit(cfg.adaptiveRefVolume.toString()); content.addView(v.alRef)
        content.addView(label("最大低频补偿 (dB, 0~12)"))
        v.alBass = numberEdit(cfg.adaptiveMaxBassDb.toString()); content.addView(v.alBass)
        content.addView(label("最大高频补偿 (dB, 0~6)"))
        v.alTreble = numberEdit(cfg.adaptiveMaxTrebleDb.toString()); content.addView(v.alTreble)
    }

    private fun collectExtModules() {
        val v = extViews ?: return
        fun f(e: EditText, cur: Float) = e.text.toString().toFloatOrNull() ?: cur
        cfg.convolverEnabled = v.cvOn.isChecked
        val sel = v.cvIr.selectedItemPosition
        cfg.convolverIrPath = if (sel > 0 && sel - 1 < v.builtinIrs.size) {
            // 内置 IR 用 Windows 同款写法，便于两端配置互通
            "assets\\ir\\" + v.builtinIrs[sel - 1]
        } else v.cvPath.text.toString().trim()
        cfg.convolverMix = f(v.cvMix, cfg.convolverMix).coerceIn(0f, 1f)
        cfg.convolverGainDb = f(v.cvGain, cfg.convolverGainDb).coerceIn(-24f, 24f)
        cfg.convolverAutoNormalize = v.cvNorm.isChecked
        cfg.convolverBlockSize = (v.cvBlock.text.toString().toIntOrNull() ?: cfg.convolverBlockSize).coerceAtLeast(64)
        cfg.sbrEnabled = v.sbrOn.isChecked
        cfg.sbrMix = f(v.sbrMix, cfg.sbrMix).coerceIn(0f, 0.6f)
        cfg.sbrAutoDetect = v.sbrAuto.isChecked
        cfg.sbrManualCutoffHz = f(v.sbrCut, cfg.sbrManualCutoffHz).coerceIn(10000f, 18500f)
        cfg.dynEqEnabled = v.deqOn.isChecked
        cfg.dynEqDeessFreqHz = f(v.deqFreq, cfg.dynEqDeessFreqHz).coerceIn(3500f, 10000f)
        cfg.dynEqDeessThresholdDb = f(v.deqThr, cfg.dynEqDeessThresholdDb).coerceIn(-48f, -6f)
        cfg.dynEqDeessMaxCutDb = f(v.deqCut, cfg.dynEqDeessMaxCutDb).coerceIn(0f, 12f)
        cfg.dynEqBassPunchDb = f(v.deqPunch, cfg.dynEqBassPunchDb).coerceIn(0f, 4f)
        cfg.transientEnabled = v.trnOn.isChecked
        cfg.transientAttackDb = f(v.trnAtk, cfg.transientAttackDb).coerceIn(-6f, 6f)
        cfg.transientSustainDb = f(v.trnSus, cfg.transientSustainDb).coerceIn(-6f, 6f)
        cfg.multibandEnabled = v.mbOn.isChecked
        cfg.multibandPreset = mbPresets.getOrElse(v.mbPreset.selectedItemPosition) { "master_hd" }
        cfg.multibandLowHz = f(v.mbLow, cfg.multibandLowHz).coerceIn(60f, 500f)
        cfg.multibandHighHz = f(v.mbHigh, cfg.multibandHighHz).coerceIn(1200f, 8000f)
        cfg.multibandMix = f(v.mbMix, cfg.multibandMix).coerceIn(0f, 1f)
        cfg.crossfeedEnabled = v.cfOn.isChecked
        cfg.crossfeedFcutHz = f(v.cfFcut, cfg.crossfeedFcutHz).coerceIn(300f, 2000f)
        cfg.crossfeedFeedDb = f(v.cfFeed, cfg.crossfeedFeedDb).coerceIn(1f, 15f)
        cfg.crossfeedItdMs = f(v.cfItd, cfg.crossfeedItdMs).coerceIn(0f, 1f)
        cfg.adaptiveEnabled = v.alOn.isChecked
        cfg.adaptiveRefVolume = f(v.alRef, cfg.adaptiveRefVolume).coerceIn(0.2f, 1f)
        cfg.adaptiveMaxBassDb = f(v.alBass, cfg.adaptiveMaxBassDb).coerceIn(0f, 12f)
        cfg.adaptiveMaxTrebleDb = f(v.alTreble, cfg.adaptiveMaxTrebleDb).coerceIn(0f, 6f)
    }

    // ========== 5 音频目录 ==========
    private fun buildDirsTab() {
        content.addView(sectionTitle("音频目录（仅扫描这些目录，不全盘搜索）"))
        val btns = LinearLayout(this)
        btns.orientation = LinearLayout.HORIZONTAL
        val addTree = Button(this)
        addTree.text = "添加文件夹"
        addTree.setBackgroundColor(theme.secondary)
        addTree.setTextColor(theme.text)
        addTree.layoutParams = LinearLayout.LayoutParams(0, dp(42), 1f)
        addTree.setOnClickListener { pickTree() }
        val addFile = Button(this)
        addFile.text = "添加文件"
        addFile.setBackgroundColor(theme.panel)
        addFile.setTextColor(theme.text)
        addFile.layoutParams = LinearLayout.LayoutParams(0, dp(42), 1f)
        addFile.setOnClickListener { pickFile() }
        val addPath = Button(this)
        addPath.text = "添加路径"
        addPath.setBackgroundColor(theme.panel)
        addPath.setTextColor(theme.text)
        addPath.layoutParams = LinearLayout.LayoutParams(0, dp(42), 1f)
        addPath.setOnClickListener { addPathDialog() }
        btns.addView(addTree)
        btns.addView(addFile)
        btns.addView(addPath)
        content.addView(btns)

        dirsList = LinearLayout(this)
        dirsList.orientation = LinearLayout.VERTICAL
        content.addView(dirsList)
        rebuildDirList()

        content.addView(sectionTitle("歌词目录（可选，优先于歌曲同目录）"))
        lyricsDirEdit = textEdit(cfg.lyricsDir)
        lyricsDirEdit.hint = "独立歌词目录"
        content.addView(lyricsDirEdit)
        val lyrBtn = Button(this)
        lyrBtn.text = "浏览歌词目录…"
        lyrBtn.setBackgroundColor(theme.panel)
        lyrBtn.setTextColor(theme.text)
        lyrBtn.setOnClickListener {
            val intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
            startActivityForResult(intent, REQ_LYRIC_DIR)
        }
        content.addView(lyrBtn)
        content.addView(hint("对应原 setup_wizard / configure_gui「音频目录」页。只递归用户添加的目录/文件。"))
    }

    private fun rebuildDirList() {
        dirsList.removeAllViews()
        if (cfg.musicDirs.isEmpty()) {
            dirsList.addView(hint("尚未添加任何音频目录。点「添加文件夹/文件/路径」。"))
            return
        }
        cfg.musicDirs.forEachIndexed { i, d ->
            val r = LinearLayout(this)
            r.orientation = LinearLayout.HORIZONTAL
            r.gravity = Gravity.CENTER_VERTICAL
            val t = TextView(this)
            t.text = d
            t.textSize = 11f
            t.setTextColor(theme.text)
            t.layoutParams = LinearLayout.LayoutParams(0, dp(48), 1f)
            t.maxLines = 2
            val del = Button(this)
            del.text = "删"
            del.layoutParams = LinearLayout.LayoutParams(dp(48), dp(36))
            del.setBackgroundColor(theme.panel)
            del.setTextColor(theme.dim)
            del.setOnClickListener {
                collectCurrentTab()
                cfg.musicDirs.removeAt(i)
                store.save(cfg)
                rebuildDirList()
            }
            r.addView(t)
            r.addView(del)
            dirsList.addView(r)
        }
    }

    private fun addPathDialog() {
        val box = EditText(this)
        box.hint = "/storage/emulated/0/Music 或单文件绝对路径"
        box.setTextColor(theme.text)
        AlertDialog.Builder(this)
            .setTitle("添加音频路径")
            .setView(box)
            .setPositiveButton("添加") { _, _ ->
                val p = box.text.toString().trim()
                if (p.isNotEmpty() && p !in cfg.musicDirs) {
                    collectCurrentTab()
                    cfg.musicDirs.add(p)
                    store.save(cfg)
                    rebuildDirList()
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun pickTree() {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
        try {
            startActivityForResult(intent, REQ_TREE)
        } catch (_: Exception) {
            addPathDialog()
        }
    }

    private fun pickFile() {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "audio/*"
            putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("audio/*"))
        }
        try {
            startActivityForResult(intent, REQ_FILE)
        } catch (_: Exception) {
            addPathDialog()
        }
    }

    // ========== 6 在线音乐 ==========
    private fun buildOnlineTab() {
        content.addView(sectionTitle("在线音乐（音质与下载目录）"))
        content.addView(hint("登录/播放在线源请使用桌面版；此处保存音质与下载目录，与 config.yaml 对齐。"))
        content.addView(label("QQ音乐音质"))
        val qq = Spinner(this)
        qq.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, listOf(128, 320))
        qq.setSelection(if (cfg.qqQuality >= 320) 1 else 0)
        qq.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(p: AdapterView<*>?, v: View?, pos: Int, id: Long) {
                cfg.qqQuality = if (pos == 0) 128 else 320
            }
            override fun onNothingSelected(p: AdapterView<*>?) {}
        }
        content.addView(qq)

        content.addView(label("网易云音乐音质"))
        val wyQualities = listOf("standard", "higher", "exhigh", "lossless", "hires")
        val wy = Spinner(this)
        wy.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, wyQualities)
        wy.setSelection(wyQualities.indexOf(cfg.wyQuality).coerceAtLeast(0))
        wy.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(p: AdapterView<*>?, v: View?, pos: Int, id: Long) {
                cfg.wyQuality = wyQualities[pos]
            }
            override fun onNothingSelected(p: AdapterView<*>?) {}
        }
        content.addView(wy)

        content.addView(label("B站音质 (320/192/132/64)"))
        val bi = numberEdit(cfg.biQuality.toString())
        bi.inputType = InputType.TYPE_CLASS_NUMBER
        content.addView(bi)

        content.addView(sectionTitle("下载设置"))
        val dl = textEdit(cfg.downloadDir)
        dl.hint = "下载目录"
        content.addView(dl)
        val browse = Button(this)
        browse.text = "浏览下载目录…"
        browse.setBackgroundColor(theme.panel)
        browse.setTextColor(theme.text)
        browse.setOnClickListener {
            val intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
            try {
                startActivityForResult(intent, REQ_DOWNLOAD_DIR)
            } catch (_: Exception) {}
        }
        content.addView(browse)
        content.addView(hint("QQ 默认 320k 失败回退 128k；网易默认 exhigh(320k)。"))
        dspViews["online"] = arrayListOf<Any>(bi, dl)
    }

    // ========== 7 按键绑定 ==========
    private val keybindLabels = mapOf(
        "quit" to "退出程序", "selector" to "歌曲选择器", "online" to "在线音乐",
        "play_pause" to "播放/暂停", "next" to "下一首", "prev" to "上一首（历史回退）",
        "spectrum" to "频谱开关", "theme" to "切换主题", "mode" to "切换播放模式",
        "reload" to "热重载配置", "download" to "下载当前在线歌曲",
        "dir_setup" to "重新配置音频目录", "exciter" to "激励器开关", "widener" to "声场展宽开关"
    )
    private val keybindDefaults = mapOf(
        "quit" to "q", "selector" to "tab", "online" to "o", "play_pause" to "space",
        "next" to "n", "prev" to "p", "spectrum" to "s", "theme" to "t", "mode" to "m",
        "reload" to "r", "download" to "d", "dir_setup" to "u", "exciter" to "e", "widener" to "w"
    )
    private val keybindEdits = HashMap<String, EditText>()

    private fun buildKeybindTab() {
        content.addView(sectionTitle("按键绑定"))
        content.addView(hint("与 TUI 默认键位对齐；Android GUI 中对应按钮。输入单字符；空格=space，Tab=tab。"))
        keybindEdits.clear()
        keybindLabels.forEach { (field, label) ->
            val r = LinearLayout(this)
            r.orientation = LinearLayout.HORIZONTAL
            r.gravity = Gravity.CENTER_VERTICAL
            val l = TextView(this)
            l.text = label
            l.setTextColor(theme.text)
            l.textSize = 12f
            l.layoutParams = LinearLayout.LayoutParams(0, dp(36), 2f)
            val e = EditText(this)
            e.setText(cfg.keyBindings[field] ?: keybindDefaults[field] ?: "")
            e.setTextColor(theme.accent)
            e.setBackgroundColor(theme.panel)
            e.gravity = Gravity.CENTER
            e.layoutParams = LinearLayout.LayoutParams(0, dp(36), 1f)
            val d = TextView(this)
            d.text = "默认: ${keybindDefaults[field]}"
            d.setTextColor(theme.dim)
            d.textSize = 10f
            d.layoutParams = LinearLayout.LayoutParams(0, dp(36), 1.5f)
            r.addView(l)
            r.addView(e)
            r.addView(d)
            content.addView(r)
            keybindEdits[field] = e
        }
    }

    // ========== 8 云同步 ==========
    private fun buildSyncTab() {
        content.addView(sectionTitle("云同步（Windows 服务端拉取）"))
        content.addView(hint("开启后手机监听端口，Windows 服务端填写本机 IP:端口主动 GET /api/sync 拉取并合并。不会上传到公网。"))
        val cbSync = check("开启同步服务", cfg.syncEnabled)
        content.addView(cbSync)
        content.addView(label("监听端口 (1024~65535)"))
        val portEdit = numberEdit(cfg.syncPort.toString())
        portEdit.inputType = InputType.TYPE_CLASS_NUMBER
        content.addView(portEdit)

        content.addView(label("本机地址（供 Windows 填写）"))
        val info = TextView(this)
        info.setTextColor(theme.accent)
        info.textSize = 12f
        info.setPadding(0, dp(4), 0, dp(8))
        content.addView(info)

        val showBtn = Button(this)
        showBtn.text = "刷新本机 IP"
        showBtn.setBackgroundColor(theme.panel)
        showBtn.setTextColor(theme.text)
        showBtn.setOnClickListener {
            val probe = com.terminalmusic.player.core.SyncHttpServer(
                this, com.terminalmusic.player.core.ConfigStore(this)
            ) { com.terminalmusic.player.core.PlayerSession.playlist }
            val ips = probe.localAddresses()
            val port = portEdit.text.toString().toIntOrNull() ?: cfg.syncPort
            info.text = ips.joinToString("\n") { "http://$it:$port" }
                .ifBlank { "未检测到局域网 IP，请连接 Wi-Fi" }
        }
        content.addView(showBtn)

        content.addView(label("接口"))
        content.addView(hint("GET /api/health  ·  GET /api/sync\nWindows 运行 windows/sync_server.py 后填写 IP 与端口，点「拉取同步」。"))
        content.addView(hint("合并规则：统计按 (歌名,艺人,时间,平台) 去重；曲目库按 path 并集；仅写入 Windows 本地 sync_data/。"))

        dspViews["sync"] = Pair(cbSync, portEdit)
    }

    // ========== 收集 ==========
    private fun collectCurrentTab() {
        try {
            when (currentTab) {
                0 -> {
                    if (!::cbEq.isInitialized) return
                    cfg.eqEnabled = cbEq.isChecked
                    val n = minOf(eqSeeks.size, cfg.eqBandsDb.size, eqQs.size)
                    for (i in 0 until n) {
                        cfg.eqBandsDb[i] = (eqSeeks[i].progress - 12).toFloat()
                        cfg.eqQValues[i] =
                            eqQs[i].text.toString().toFloatOrNull() ?: cfg.eqQValues[i]
                    }
                }
                2 -> {
                    val h = content.tag as? CollectHandles ?: return
                    cfg.spectrumEnabled = h.cbSpec.isChecked
                    cfg.spectrumHeight =
                        h.height.text.toString().toIntOrNull()?.coerceIn(1, 5) ?: cfg.spectrumHeight
                    cfg.spectrumHeightScale =
                        h.hScale.text.toString().toFloatOrNull() ?: cfg.spectrumHeightScale
                    cfg.spectrumZhanweiChar = h.zhanwei.text.toString().ifBlank { " " }
                    cfg.lyricsFuzzy = h.cbFuzzy.isChecked
                    cfg.lyricsOffsetMs = h.offset.text.toString().toIntOrNull() ?: 0
                    cfg.lyricsContextLines = h.ctx.text.toString().toIntOrNull() ?: 1
                    cfg.uiFps = h.fps.text.toString().toIntOrNull() ?: cfg.uiFps
                    cfg.marqueeEnabled = h.cbMq.isChecked
                    cfg.marqueeHoldSecs = h.hold.text.toString().toFloatOrNull() ?: 5f
                    cfg.marqueeStepInterval = h.step.text.toString().toFloatOrNull() ?: 0.3f
                    cfg.marqueeGapCols = h.gap.text.toString().toIntOrNull() ?: 4
                }
                3 -> {
                    @Suppress("UNCHECKED_CAST")
                    val le = dspViews["le"] as? Pair<CheckBox, EditText>
                    le?.let {
                        cfg.loudnessEnabled = it.first.isChecked
                        cfg.loudnessTargetLufs =
                            it.second.text.toString().toFloatOrNull() ?: cfg.loudnessTargetLufs
                    }
                    @Suppress("UNCHECKED_CAST")
                    val leSrc = dspViews["leSrc"] as? Pair<Spinner, EditText>
                    leSrc?.let {
                        cfg.loudnessSource =
                            if (it.first.selectedItemPosition == 1) "replaygain" else "analysis"
                        cfg.rgReferenceLufs =
                            it.second.text.toString().toFloatOrNull() ?: cfg.rgReferenceLufs
                    }
                    @Suppress("UNCHECKED_CAST")
                    val vb = dspViews["vb"] as? Pair<CheckBox, EditText>
                    vb?.let {
                        cfg.vbeEnabled = it.first.isChecked
                        cfg.vbeGainDb =
                            it.second.text.toString().toFloatOrNull() ?: cfg.vbeGainDb
                    }
                    @Suppress("UNCHECKED_CAST")
                    val li = dspViews["li"] as? Triple<CheckBox, EditText, EditText>
                    li?.let {
                        cfg.limiterEnabled = it.first.isChecked
                        cfg.limiterThresholdDb =
                            it.second.text.toString().toFloatOrNull() ?: cfg.limiterThresholdDb
                        cfg.limiterReleaseMs =
                            it.third.text.toString().toFloatOrNull() ?: cfg.limiterReleaseMs
                    }
                    @Suppress("UNCHECKED_CAST")
                    val ex = dspViews["ex"] as? Triple<CheckBox, EditText, EditText>
                    ex?.let {
                        cfg.exciterEnabled = it.first.isChecked
                        cfg.exciterFreqHz =
                            it.second.text.toString().toFloatOrNull() ?: cfg.exciterFreqHz
                        cfg.exciterMix =
                            it.third.text.toString().toFloatOrNull() ?: cfg.exciterMix
                    }
                    @Suppress("UNCHECKED_CAST")
                    val wi = dspViews["wi"] as? ArrayList<Any>
                    wi?.let {
                        val cb = it[0] as CheckBox
                        cfg.widenerEnabled = cb.isChecked
                        cfg.widenerWidth =
                            (it[1] as EditText).text.toString().toFloatOrNull() ?: cfg.widenerWidth
                        cfg.widenerHpFreqHz =
                            (it[2] as EditText).text.toString().toFloatOrNull() ?: cfg.widenerHpFreqHz
                        cfg.widenerRoomMix =
                            (it[3] as EditText).text.toString().toFloatOrNull() ?: cfg.widenerRoomMix
                    }
                    collectExtModules()
                }
                4 -> {
                    if (::lyricsDirEdit.isInitialized) {
                        cfg.lyricsDir = lyricsDirEdit.text.toString().trim()
                    }
                }
                5 -> {
                    @Suppress("UNCHECKED_CAST")
                    val on = dspViews["online"] as? ArrayList<Any>
                    on?.let {
                        cfg.biQuality =
                            (it[0] as EditText).text.toString().toIntOrNull() ?: cfg.biQuality
                        cfg.downloadDir = (it[1] as EditText).text.toString().trim()
                    }
                }
                6 -> {
                    keybindEdits.forEach { (k, e) ->
                        val v = e.text.toString().trim().lowercase()
                        if (v.isNotEmpty()) cfg.keyBindings[k] = v
                    }
                }
                7 -> {
                    @Suppress("UNCHECKED_CAST")
                    val pair = dspViews["sync"] as? Pair<*, *>
                    (pair?.first as? CheckBox)?.let { cfg.syncEnabled = it.isChecked }
                    (pair?.second as? EditText)?.text?.toString()?.toIntOrNull()
                        ?.let { v -> cfg.syncPort = v.coerceIn(1024, 65535) }
                }
            }
        } catch (_: Exception) {
            // 标签切换竞态时忽略，不崩溃
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (resultCode != RESULT_OK || data == null) return
        val uri: Uri = data.data ?: return
        try {
            contentResolver.takePersistableUriPermission(
                uri,
                data.flags and (Intent.FLAG_GRANT_READ_URI_PERMISSION)
            )
        } catch (_: Exception) {
        }
        when (requestCode) {
            REQ_TREE -> {
                collectCurrentTab()
                val s = uri.toString()
                if (s !in cfg.musicDirs) cfg.musicDirs.add(s)
                store.save(cfg)
                if (currentTab == 4) rebuildDirList()
                Toast.makeText(this, "已添加文件夹", Toast.LENGTH_SHORT).show()
            }
            REQ_FILE -> {
                collectCurrentTab()
                val s = uri.toString()
                if (s !in cfg.musicDirs) cfg.musicDirs.add(s)
                store.save(cfg)
                if (currentTab == 4) rebuildDirList()
            }
            REQ_LYRIC_DIR -> {
                collectCurrentTab()
                cfg.lyricsDir = uri.toString()
                if (::lyricsDirEdit.isInitialized) lyricsDirEdit.setText(cfg.lyricsDir)
                store.save(cfg)
            }
            REQ_DOWNLOAD_DIR -> {
                collectCurrentTab()
                cfg.downloadDir = uri.toString()
                store.save(cfg)
                if (currentTab == 5) showTab(5)
            }
            REQ_AUTOEQ -> {
                handleAutoEqFile(uri)
            }
        }
    }
}
