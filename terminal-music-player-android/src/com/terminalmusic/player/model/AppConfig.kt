package com.terminalmusic.player.model

/** 运行时配置（对应 Python AppConfig + configure_gui.py 全部字段） */
data class AppConfig(
    // 音乐库（用户指定，禁止全盘扫描）
    var musicDirs: MutableList<String> = mutableListOf(),
    var lyricsDir: String = "",
    // 主题
    var themeKey: String = "mint_soda",
    // 歌词
    var lyricsFuzzy: Boolean = true,
    var lyricsFuzzyThreshold: Float = 0.55f,
    var lyricsOffsetMs: Int = 0,
    var lyricsContextLines: Int = 1,
    // 频谱
    var spectrumEnabled: Boolean = true,
    var spectrumBars: Int = 48,
    var spectrumFftSize: Int = 1024,
    var spectrumHeight: Int = 4,
    var spectrumHeightScale: Float = 1.2f,
    var spectrumSmoothing: Float = 0.6f,
    var spectrumZhanweiChar: String = " ",
    // 播放
    var volume: Float = 0.8f,
    var playMode: PlayMode = PlayMode.SHUFFLE,
    var uiFps: Int = 24,
    var uiWidth: Int = 50,
    // 标题跑马灯
    var marqueeEnabled: Boolean = true,
    var marqueeHoldSecs: Float = 5f,
    var marqueeStepInterval: Float = 0.3f,
    var marqueeGapCols: Int = 4,
    // 均衡器
    var eqEnabled: Boolean = true,
    var eqPreset: String = "custom",
    var eqBandsDb: MutableList<Float> = MutableList(10) { 0f },
    // EQ 前级增益 ±24dB，给大增益频段留动态余量（对照 python equalizer.preamp_db）
    var eqPreampDb: Float = 0f,
    var eqQValues: MutableList<Float> = mutableListOf(
        1f, 1f, 1f, 1f, 2.5f, 1f, 1f, 1f, 4f, 1f
    ),
    var eqCustomPresets: MutableMap<String, MutableList<Float>> = linkedMapOf(),
    // AutoEq 预设（EqualizerAPO ParametricEQ.txt 导入）：非空时接管 EQ 的
    // 频点/类型/前级——对照 python app._eq_params 的语义，10 段滑块被旁路。
    // 序列化格式 "freq,gain,q,type;..."（type ∈ peaking/lowshelf/highshelf/highpass/lowpass）
    var eqAutoEqFile: String = "",
    var eqAutoEqBands: String = "",
    var eqAutoEqPreampDb: Float = 0f,
    // DSP 音质增强
    var dspChain: MutableList<String> = mutableListOf(
        "eq", "vbe", "exciter", "widener", "loudness", "limiter"
    ),
    var loudnessEnabled: Boolean = false,
    var loudnessTargetLufs: Float = -16f,
    // 响度来源：analysis=整曲实时测量 / replaygain=优先读文件 RG tag，缺失回退测量
    //（对照 python loudness.source）
    var loudnessSource: String = "analysis",
    // ReplayGain tag 的参考响度（RG 标准 89dB SPL ≈ -18 LUFS，对照 python rg_reference_lufs）
    var rgReferenceLufs: Float = -18f,
    var vbeEnabled: Boolean = true,
    var vbeGainDb: Float = -3f,
    var limiterEnabled: Boolean = true,
    var limiterThresholdDb: Float = -0.5f,
    var limiterReleaseMs: Float = 150f,
    var exciterEnabled: Boolean = true,
    var exciterFreqHz: Float = 3500f,
    var exciterMix: Float = 0.15f,
    var widenerEnabled: Boolean = true,
    var widenerWidth: Float = 1.3f,
    var widenerHpFreqHz: Float = 250f,
    var widenerRoomMix: Float = 0f,
    // 在线音乐（仅配置项，播放能力后续扩展）
    var qqQuality: Int = 320,
    var wyQuality: String = "exhigh",
    var biQuality: Int = 320,
    var downloadDir: String = "download_musics",
    // 按键绑定（与 TUI 对齐的默认映射，GUI 中按钮/手势对应）
    var keyBindings: MutableMap<String, String> = mutableMapOf(
        "quit" to "q", "selector" to "tab", "online" to "o",
        "play_pause" to "space", "next" to "n", "prev" to "p",
        "spectrum" to "s", "theme" to "t", "mode" to "m",
        "reload" to "r", "download" to "d", "dir_setup" to "u",
        "exciter" to "e", "widener" to "w"
    ),
    // 云同步（Windows 服务端主动拉取手机 /api/sync）
    var syncEnabled: Boolean = false,
    var syncPort: Int = 8765,
    // 状态恢复
    var lastTrackPath: String = "",
    var lastIndex: Int = 0
)
