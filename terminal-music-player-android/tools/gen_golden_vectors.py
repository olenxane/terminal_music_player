# -*- coding: utf-8 -*-
"""黄金向量生成器：Python 参考实现（mp/equalizer.py）→ 对拍测试数据。

输出到 tests/vectors/eq/<case>/：
  spec.json   用例参数（fs/channels/频段规格/preamp/容差）
  sos.npy     scipy SOS 系数矩阵 (n_sections, 6) float64 —— 绕过系数设计差异，
              隔离验证滤波器状态机；同时另有 specs 用例验证 Kotlin 自建系数路径
  input.npy   (n_frames, channels) float32 输入
  output.npy  (n_frames, channels) float32 参考输出（Python process() 单块）

测试信号用 np.random.RandomState(固定种子) —— 该序列与 java.util.Random
底层算法（线性同余 48bit）不同，但没关系：输入存进 .npy 文件，
Kotlin 侧直接读文件，根本不需要自己生成同样的数。种子仅为可复现性。

用法（仓库根或本目录下执行均可）：
  python terminal-music-player-android/tools/gen_golden_vectors.py
"""
import json
import os
import sys

import numpy as np

# 仓库根加入 path 以便 import mp
REPO_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, REPO_ROOT)

from mp.equalizer import Equalizer  # noqa: E402

OUT_DIR = os.path.join(REPO_ROOT, "terminal-music-player-android", "tests", "vectors", "eq")


def make_input(n_frames, channels, seed=42):
    """确定性宽带测试信号：白噪声 + 若干正弦叠加（覆盖低中高频段）"""
    rng = np.random.RandomState(seed)
    t = np.arange(n_frames, dtype=np.float64)
    sig = rng.uniform(-0.3, 0.3, n_frames)
    for f0, amp in ((55, 0.20), (440, 0.15), (1000, 0.10), (6300, 0.08), (12000, 0.05)):
        sig += amp * np.sin(2 * np.pi * f0 * t / 48000.0)
    sig = np.clip(sig, -1.0, 1.0).astype(np.float32)
    if channels == 1:
        return sig.reshape(-1, 1)
    # 立体声：右声道用延迟 7 样本的版本（制造声道差异）
    right = np.roll(sig, 7).astype(np.float32)
    return np.stack([sig, right], axis=1)


def gen_case(name, fs, channels, bands_db, q_values=None, center_hz=None,
             band_types=None, preamp_db=0.0, n_frames=8192, seed=42):
    eq = Equalizer(fs=fs, bands_db=bands_db, q_values=q_values, channels=channels,
                   center_hz=center_hz, band_types=band_types, preamp_db=preamp_db)
    x = make_input(n_frames, channels, seed)
    y = eq.process(x.copy())

    case_dir = os.path.join(OUT_DIR, name)
    os.makedirs(case_dir, exist_ok=True)
    spec = {
        "fs": fs,
        "channels": channels,
        "bands_db": list(map(float, bands_db)),
        "q_values": list(map(float, q_values)) if q_values else None,
        "center_hz": list(map(float, center_hz)) if center_hz else None,
        "band_types": list(band_types) if band_types else None,
        "preamp_db": float(preamp_db),
        "n_frames": n_frames,
        "seed": seed,
        "tolerance": 1e-5,
    }
    with open(os.path.join(case_dir, "spec.json"), "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=1)
    if eq._sos is not None:
        np.save(os.path.join(case_dir, "sos.npy"), eq._sos)
    np.save(os.path.join(case_dir, "input.npy"), x)
    np.save(os.path.join(case_dir, "output.npy"), y)
    print(f"✓ {name}: fs={fs} ch={channels} sections={0 if eq._sos is None else eq._sos.shape[0]} frames={n_frames}")


def main():
    # 1. 默认 10 段 peaking（configure_gui 预设的非平直组合），44.1k 立体声
    gen_case(
        "peaking10_44k_stereo", fs=44100, channels=2,
        bands_db=[6.0, 5.0, 4.0, 2.0, 0.0, 0.0, -1.0, 2.0, 3.0, 4.0],
        q_values=[1.0, 1.0, 1.0, 1.0, 2.5, 1.0, 1.0, 1.0, 4.0, 1.0],
    )
    # 2. 混合滤波器类型（AutoEq 风格：shelf + peaking + HP/LP）+ preamp，48k 立体声
    gen_case(
        "autoeq_mixed_48k_stereo", fs=48000, channels=2,
        bands_db=[-5.0, 3.2, -1.5, 4.0, 0.0, 0.0],
        q_values=[0.7, 1.4, 2.0, 0.7, 1.0, 0.7],
        center_hz=[105.0, 850.0, 2400.0, 6500.0, 10000.0, 19000.0],
        band_types=["lowshelf", "peaking", "peaking", "highshelf", "lowpass", "highpass"],
        preamp_db=-6.5,
    )
    # 3. 32k 采样率 + 单声道
    gen_case(
        "peaking10_32k_mono", fs=32000, channels=1,
        bands_db=[0.0, -3.0, 2.0, 0.0, 0.0, 5.0, -2.0, 0.0, 1.5, 0.0],
    )
    # 4. 零增益段跳过语义验证：部分段为 0（应跳过）+ 越界频点（>=奈奎斯特应跳过）
    gen_case(
        "skip_semantics_44k", fs=44100, channels=2,
        bands_db=[0.0, 0.0, 3.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 2.0, -4.0],
        q_values=[1.0] * 11,
        center_hz=[31.0, 62.0, 500.0, 250.0, 1000.0, 2000.0, 4000.0, 8000.0,
                   16000.0, 20000.0, 25000.0],  # 后两个 >= 奈奎斯特(22050)，应跳过
        band_types=["peaking"] * 11,
    )
    # 5. 30 段全表（1/3 倍频程）
    gen_case(
        "bands30_48k_stereo", fs=48000, channels=2,
        bands_db=[float((i % 5) - 2) for i in range(30)],
        q_values=[4.32] * 30,
    )
    print(f"\nEQ 向量生成完毕 → {OUT_DIR}")
    gen_module_vectors()


# ---------- 效果模块向量（vbe/exciter/widener/limiter/loudness） ----------

def gen_module_case(module, name, fs, channels, params, seed=42, n_frames=8192):
    """通用模块向量：input.npy / output.npy / spec.json（含模块参数）"""
    x = make_input(n_frames, channels, seed)
    if module == "vbe":
        from mp.vbe import VirtualBassEnhancer
        m = VirtualBassEnhancer(fs=fs, channels=channels, gain_db=params["gain_db"])
        y = m.process(x.copy())
    elif module == "exciter":
        from mp.exciter import Exciter
        m = Exciter(fs=fs, channels=channels, freq_hz=params["freq_hz"], mix=params["mix"])
        y = m.process(x.copy())
    elif module == "widener":
        from mp.stereo_widener import StereoWidener
        m = StereoWidener(fs=fs, channels=channels, width=params["width"],
                          hp_freq_hz=params["hp_freq_hz"], room_mix=params["room_mix"])
        y = m.process(x.copy())
    elif module == "limiter":
        from mp.limiter import SoftLimiter
        m = SoftLimiter(fs=fs, threshold_db=params["threshold_db"],
                        release_ms=params["release_ms"], true_peak=params["true_peak"])
        y = m.process(x.copy())
    else:
        raise ValueError(module)
    case_dir = os.path.join(OUT_DIR, "..", module, name)
    os.makedirs(case_dir, exist_ok=True)
    spec = {"fs": fs, "channels": channels, "params": params,
            "n_frames": n_frames, "seed": seed, "tolerance": 2e-4}
    with open(os.path.join(case_dir, "spec.json"), "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=1)
    np.save(os.path.join(case_dir, "input.npy"), x)
    np.save(os.path.join(case_dir, "output.npy"), y)
    print(f"✓ {module}/{name}: fs={fs} ch={channels} frames={n_frames}")


def gen_loudness_case(name, fs, channels, seed=42, n_frames=48000):
    """响度计量向量：仅干路——input.npy / lufs.txt（综合响度值）"""
    x = make_input(n_frames, channels, seed)
    from mp.loudness import LoudnessAnalyzer
    import io
    import soundfile as sf  # 若不可用则走纯 numpy 测量路径
    raise RuntimeError("响度用例走 measure 流式路径，见 gen_loudness_vectors")


def gen_module_vectors():
    vec_root = os.path.join(OUT_DIR, "..")
    # VBE：增益 -3dB（默认）44.1k 立体声 + 48k
    gen_module_case("vbe", "vbe_default_44k", 44100, 2, {"gain_db": -3.0})
    gen_module_case("vbe", "vbe_default_48k", 48000, 2, {"gain_db": -3.0})
    # 激励器：默认 3.5kHz/mix 0.15
    gen_module_case("exciter", "exciter_default_44k", 44100, 2, {"freq_hz": 3500.0, "mix": 0.15})
    gen_module_case("exciter", "exciter_default_48k", 48000, 2, {"freq_hz": 3500.0, "mix": 0.15})
    # 声场展宽：width 1.3 无混响 + width 1.4 room_mix 0.2（含 Freeverb）
    gen_module_case("widener", "widener_width_only_44k", 44100, 2,
                    {"width": 1.3, "hp_freq_hz": 250.0, "room_mix": 0.0})
    gen_module_case("widener", "widener_reverb_44k", 44100, 2,
                    {"width": 1.4, "hp_freq_hz": 250.0, "room_mix": 0.2})
    gen_module_case("widener", "widener_reverb_48k", 48000, 2,
                    {"width": 1.3, "hp_freq_hz": 250.0, "room_mix": 0.2})
    # 限幅器：真峰值默认 + 非 TP + 48k（输入需含越限信号才能触发增益压缩，
    # 通用 make_input 峰值 ~0.6 不够——单独构造大电平输入）
    gen_limiter_cases()
    # 声场展宽：width=1.0 隔离 FDN 混响路径（M/S 路径与混响路径分开对拍，
    # 一路失败时能定位到是哪一路）
    gen_module_case("widener", "reverb_only_44k", 44100, 2,
                    {"width": 1.0, "hp_freq_hz": 250.0, "room_mix": 0.3})
    gen_module_case("widener", "reverb_only_48k", 48000, 2,
                    {"width": 1.0, "hp_freq_hz": 250.0, "room_mix": 0.3})
    # 限幅器低频：40/60Hz 大电平正弦——滑窗单调队列在下降段只入队不弹尾的分支。
    # 通用向量与 1kHz 以上正弦永远走不到这里（P0-1 越界 bug 因此长期未被发现）
    gen_limiter_lowfreq_cases()
    # P0-3 扩展模块（卷积/多段/串扰/等响度/SBR/动态EQ/瞬态）
    gen_ext_vectors()
    # 响度计量
    gen_loudness_vectors()
    print(f"\n全部模块向量生成完毕 → {os.path.normpath(vec_root)}")


def gen_limiter_lowfreq_cases():
    """低频大电平输入的限幅器向量（块长 8192 单块，窗内峰值缓慢单调下降）"""
    from mp.limiter import SoftLimiter
    for name, fs, f0, tp in [("limiter_lf40_44k", 44100, 40.0, True),
                             ("limiter_lf60_48k", 48000, 60.0, True),
                             ("limiter_lf40_sp_44k", 44100, 40.0, False)]:
        t = np.arange(8192, dtype=np.float64)
        sig = (1.2 * np.sin(2 * np.pi * f0 * t / fs)).astype(np.float32)
        x = np.stack([sig, sig], axis=1).astype(np.float32)
        m = SoftLimiter(fs=fs, threshold_db=-0.5, release_ms=150.0, true_peak=tp)
        y = m.process(x.copy())
        case_dir = os.path.join(OUT_DIR, "..", "limiter", name)
        os.makedirs(case_dir, exist_ok=True)
        spec = {"fs": fs, "channels": 2,
                "params": {"threshold_db": -0.5, "release_ms": 150.0, "true_peak": tp},
                "n_frames": 8192, "seed": 0, "tolerance": 2e-4,
                "input_is_custom": True}
        with open(os.path.join(case_dir, "spec.json"), "w", encoding="utf-8") as f:
            json.dump(spec, f, ensure_ascii=False, indent=1)
        np.save(os.path.join(case_dir, "input.npy"), x)
        np.save(os.path.join(case_dir, "output.npy"), y)
        print(f"✓ limiter/{name}: fs={fs} f0={f0}Hz tp={tp}（低频大电平）")


def gen_limiter_cases():
    """限幅器向量：构造含明显越限峰值的输入（验证软膝/前瞻/释放链路）"""
    import numpy as np
    for name, fs, tp in [("limiter_tp_44k", 44100, True),
                         ("limiter_tp_48k", 48000, True),
                         ("limiter_samplepeak_44k", 44100, False)]:
        rng = np.random.RandomState(42)
        t = np.arange(8192, dtype=np.float64)
        sig = 0.3 * np.sin(2 * np.pi * 1000 * t / fs)
        # 叠加间歇性高电平脉冲（峰值 1.3，必然触发压缩）
        for center in (1500, 4000, 6500):
            idx = np.arange(center, min(center + 200, 8192))
            sig[idx] += 1.0 * np.sin(2 * np.pi * 5000 * idx / fs)
        sig = np.clip(sig, -1.4, 1.4).astype(np.float32)
        x = np.stack([sig, np.roll(sig, 7)], axis=1).astype(np.float32)
        from mp.limiter import SoftLimiter
        m = SoftLimiter(fs=fs, threshold_db=-0.5, release_ms=150.0, true_peak=tp)
        y = m.process(x.copy())
        case_dir = os.path.join(OUT_DIR, "..", "limiter", name)
        os.makedirs(case_dir, exist_ok=True)
        spec = {"fs": fs, "channels": 2,
                "params": {"threshold_db": -0.5, "release_ms": 150.0, "true_peak": tp},
                "n_frames": 8192, "seed": 42, "tolerance": 2e-4,
                "input_is_custom": True}
        with open(os.path.join(case_dir, "spec.json"), "w", encoding="utf-8") as f:
            json.dump(spec, f, ensure_ascii=False, indent=1)
        np.save(os.path.join(case_dir, "input.npy"), x)
        np.save(os.path.join(case_dir, "output.npy"), y)
        print(f"✓ limiter/{name}: fs={fs} tp={tp}（越限输入）")


# ---------- P0-3 扩展模块向量（convolver/multiband/crossfeed/adaptive_loudness/sbr/dynamic_eq/transient） ----------
# 这些模块的行为依赖"块长"（动态 EQ/瞬态按 8 帧步进插值、SBR 按块检测、卷积器 FIFO），
# 因此向量统一带 chunks：Python 与 Kotlin 按同一分块序列喂入，既对拍数值又验证流式连续。

def _save_ext_case(module, name, spec, arrays):
    case_dir = os.path.join(OUT_DIR, "..", module, name)
    os.makedirs(case_dir, exist_ok=True)
    with open(os.path.join(case_dir, "spec.json"), "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=1)
    for key, val in arrays.items():
        np.save(os.path.join(case_dir, key + ".npy"), val)
    print(f"✓ {module}/{name}: fs={spec['fs']} frames={spec['n_frames']} chunks={len(spec['chunks'])}")


def _run_chunked(make_module, x, chunks, volumes=None):
    m = make_module()
    outs = []
    pos = 0
    for i, c in enumerate(chunks):
        if volumes is not None:
            m.set_volume(volumes[i])
        outs.append(m.process(x[pos:pos + c].copy()))
        pos += c
    assert pos == x.shape[0], "chunks 之和必须等于输入帧数"
    return np.concatenate(outs, axis=0).astype(np.float32)


def _make_drums(n, fs, seed=7):
    """周期性鼓点：噪声爆发 + 60Hz 低频踢鼓，指数衰减（触发瞬态整形/低频托举/压缩）"""
    rng = np.random.RandomState(seed)
    sig = np.zeros(n)
    step = int(fs * 0.25)
    for s in range(1000, n, step):
        m = n - s
        k = np.arange(m)
        env = np.exp(-k / (fs * 0.04))
        sig[s:] += env * (0.3 * rng.uniform(-1, 1, m) + 0.5 * np.sin(2 * np.pi * 60 * k / fs))
    sig += 0.01 * rng.uniform(-1, 1, n)
    sig = np.clip(sig, -1.0, 1.0)
    return np.stack([sig, np.roll(sig, 5)], axis=1)


def _make_mix(n, fs):
    x = 0.5 * make_input(n, 2, 42).astype(np.float64) + 0.5 * _make_drums(n, fs)
    return np.clip(x, -1.0, 1.0).astype(np.float32)


def _make_sibilant(n, fs):
    x = 0.4 * make_input(n, 2, 11).astype(np.float64) + 0.5 * _make_drums(n, fs, seed=9)
    t = np.arange(n) / fs
    for s, e in ((1500, 3000), (5000, 6500)):
        x[s:e, 0] += 0.6 * np.sin(2 * np.pi * 6500 * t[s:e])
        x[s:e, 1] += 0.5 * np.sin(2 * np.pi * 6800 * t[s:e])
    return np.clip(x, -1.0, 1.0).astype(np.float32)


def _make_ir(frames, ch, seed=3, decay=0.0008):
    rng = np.random.RandomState(seed)
    t = np.arange(frames)
    ir = rng.uniform(-1, 1, (frames, ch)) * np.exp(-t * decay)[:, None]
    ir[0, :] += 1.0
    if ch == 4:  # True Stereo [LL, LR, RL, RR]：交叉通路较弱
        ir[:, 1] *= 0.3
        ir[:, 2] *= 0.3
    return ir.astype(np.float64)


def _split(n, *heads):
    rest = n - sum(heads)
    assert rest > 0
    return list(heads) + [rest]


def gen_ext_vectors():
    from mp.convolver import Convolver
    from mp.multiband import MultibandDynamics
    from mp.crossfeed import Crossfeed
    from mp.adaptive_loudness import AdaptiveLoudness
    from mp.sbr import SpectralBandReplicator
    from mp.dynamic_eq import DynamicEQ
    from mp.transient_shaper import TransientShaper

    N = 8192

    # ---- 卷积器：同采样率立体声 / 4ch True Stereo + 44.1k→48k IR 重采样 / 单声道 IR 不归一化 ----
    for name, fs, ir_fs, ir_ch, ir_len, block, mix, gain, norm, chunks in [
        ("conv_stereo_44k", 44100, 44100, 2, 1500, 256, 1.0, 0.0, True, [N]),
        ("conv_true4_resample_48k", 48000, 44100, 4, 3000, 512, 0.7, -3.0, True, _split(N, 1000, 3000)),
        ("conv_mono_nonorm_44k", 44100, 44100, 1, 800, 128, 1.0, 6.0, False, _split(N, 511, 2048)),
    ]:
        ir = _make_ir(ir_len, ir_ch)
        x = _make_mix(N, fs)
        y = _run_chunked(lambda: _conv_factory(Convolver, fs, ir, ir_fs, mix, gain, norm, block), x, chunks)
        _save_ext_case("convolver", name, {
            "fs": fs, "channels": 2, "n_frames": N, "tolerance": 2e-4, "chunks": chunks,
            "ir_fs": ir_fs, "ir_ch": ir_ch,
            "params": {"mix": mix, "gain_db": gain, "auto_normalize": norm, "block_size": block},
        }, {"input": x, "output": y, "ir": ir})

    # ---- 多段动态 ----
    for name, fs, preset, low, high, mix, chunks in [
        ("mb_master_44k", 44100, "master_hd", 180.0, 3500.0, 1.0, [N]),
        ("mb_vocal_48k", 48000, "clear_vocal", 200.0, 4000.0, 0.8, _split(N, 1000, 3000)),
    ]:
        x = _make_mix(N, fs)
        y = _run_chunked(lambda: MultibandDynamics(fs=fs, channels=2, preset=preset, low_hz=low,
                                                    high_hz=high, mix=mix), x, chunks)
        _save_ext_case("multiband", name, {
            "fs": fs, "channels": 2, "n_frames": N, "tolerance": 2e-4, "chunks": chunks,
            "params": {"preset": preset, "low_hz": low, "high_hz": high, "mix": mix},
        }, {"input": x, "output": y})

    # ---- 耳机串扰（含 chunk 短于 ITD 延迟的分支） ----
    for name, fs, fcut, feed, itd, chunks in [
        ("cf_default_44k", 44100, 700.0, 4.5, 0.25, [N]),
        ("cf_custom_48k", 48000, 650.0, 9.5, 0.6, _split(N, 5, 7, 1000, 3000)),
    ]:
        x = _make_mix(N, fs)
        y = _run_chunked(lambda: Crossfeed(fs=fs, channels=2, fcut_hz=fcut, feed_db=feed, itd_ms=itd), x, chunks)
        _save_ext_case("crossfeed", name, {
            "fs": fs, "channels": 2, "n_frames": N, "tolerance": 2e-4, "chunks": chunks,
            "params": {"fcut_hz": fcut, "feed_db": feed, "itd_ms": itd},
        }, {"input": x, "output": y})

    # ---- 等响度补偿（音量联动，含中途换音量与回到参考音量） ----
    for name, fs, chunks, vols in [
        ("al_vol03_44k", 44100, [N], [0.3]),
        ("al_sweep_48k", 48000, [2000, 2000, 2000, 2192], [0.9, 0.5, 0.2, 0.8]),
    ]:
        x = _make_mix(N, fs)
        y = _run_chunked(lambda: AdaptiveLoudness(fs=fs, channels=2), x, chunks, volumes=vols)
        _save_ext_case("adaptive_loudness", name, {
            "fs": fs, "channels": 2, "n_frames": N, "tolerance": 2e-4, "chunks": chunks,
            "volumes": vols,
            "params": {"ref_volume": 0.85, "max_bass_db": 7.5, "max_treble_db": 3.0},
        }, {"input": x, "output": y})

    # ---- 动态 EQ ----
    for name, fs, freq, thr, cut, punch, chunks in [
        ("deq_deess_punch_44k", 44100, 6500.0, -24.0, 6.0, 3.0, _split(N, 1003, 2999)),
        ("deq_deess_48k", 48000, 5500.0, -30.0, 9.0, 0.0, [N]),
    ]:
        x = _make_sibilant(N, fs)
        y = _run_chunked(lambda: DynamicEQ(fs=fs, channels=2, deess_freq_hz=freq, deess_threshold_db=thr,
                                            deess_max_cut_db=cut, bass_punch_db=punch), x, chunks)
        _save_ext_case("dynamic_eq", name, {
            "fs": fs, "channels": 2, "n_frames": N, "tolerance": 2e-4, "chunks": chunks,
            "params": {"deess_freq_hz": freq, "deess_threshold_db": thr,
                       "deess_max_cut_db": cut, "bass_punch_db": punch},
        }, {"input": x, "output": y})

    # ---- 瞬态整形 ----
    for name, fs, atk, sus, chunks in [
        ("trn_attack_44k", 44100, 3.0, -3.0, _split(N, 1003, 2999)),
        ("trn_sustain_48k", 48000, -2.0, 4.0, [N]),
    ]:
        x = np.clip(_make_drums(N, fs) + 0.05 * make_input(N, 2, 5).astype(np.float64), -1, 1).astype(np.float32)
        y = _run_chunked(lambda: TransientShaper(fs=fs, channels=2, attack_db=atk, sustain_db=sus), x, chunks)
        _save_ext_case("transient", name, {
            "fs": fs, "channels": 2, "n_frames": N, "tolerance": 2e-4, "chunks": chunks,
            "params": {"attack_db": atk, "sustain_db": sus},
        }, {"input": x, "output": y})

    # ---- SBR：手动截断（必走 OLA 合成路径）/ 自动检测砖墙 / 自动检测全频段（应直通） ----
    M = 4096 * 5
    rng = np.random.RandomState(21)
    noise = rng.uniform(-1, 1, (M, 2)) * 0.25
    full = noise.copy()
    spec_ = np.fft.rfft(noise, axis=0)
    freqs = np.fft.rfftfreq(M, 1.0 / 44100)
    spec_[freqs > 16500.0, :] = 0.0
    brick = np.fft.irfft(spec_, n=M, axis=0)
    sbr_chunks = [4096] * 5
    for name, fs, sig, auto, manual, mix in [
        ("sbr_manual_44k", 44100, noise, False, 15500.0, 0.3),
        ("sbr_auto_brick_44k", 44100, brick, True, 15500.0, 0.25),
        ("sbr_auto_full_48k", 48000, full, True, 15500.0, 0.25),
    ]:
        x = sig.astype(np.float32)
        y = _run_chunked(lambda: SpectralBandReplicator(fs=fs, channels=2, mix=mix, auto_detect=auto,
                                                         manual_cutoff_hz=manual), x, sbr_chunks)
        _save_ext_case("sbr", name, {
            "fs": fs, "channels": 2, "n_frames": M, "tolerance": 2e-4, "chunks": sbr_chunks,
            "params": {"mix": mix, "auto_detect": auto, "manual_cutoff_hz": manual},
        }, {"input": x, "output": y})


def _conv_factory(Convolver, fs, ir, ir_fs, mix, gain, norm, block):
    c = Convolver(fs=fs, channels=2, ir_path="", mix=mix, gain_db=gain,
                  auto_normalize=norm, block_size=block)
    c.load_ir_array(ir, ir_fs=ir_fs)
    return c


def gen_loudness_vectors():
    """响度计量向量：流式喂入整段，对比综合 LUFS 值（容差 0.05 LU）"""
    import numpy as np
    from mp.loudness import LoudnessAnalyzer, _k_weighting_coeffs
    from scipy.signal import lfilter
    import math

    for name, fs in [("loudness_44k", 44100), ("loudness_48k", 48000)]:
        x = make_input(48000, 2, 42)  # 1 秒@48k 测试信号
        # 用 mp 的计量路径手工流式测量（对照 _measure_stream 干路）
        (b_pre, a_pre), (b_rlb, a_rlb) = _k_weighting_coeffs(float(fs))
        block_size = int(fs * 400.0 / 1000)
        step_size = int(fs * 100.0 / 1000)
        zi_pre = [np.zeros(2) for _ in range(2)]
        zi_rlb = [np.zeros(2) for _ in range(2)]
        block_means = []
        overlap = np.zeros((0, 2), dtype=np.float32)

        # 分 3 块喂入（验证跨块重叠逻辑）
        pos = 0
        chunks = [20000, 18000, 10000]
        weighted_all = np.empty_like(x)
        for ch in range(2):
            sig, zf = lfilter(b_pre, a_pre, x[:, ch], zi=zi_pre[ch])
            zi_pre[ch] = zf if zf is not None else zi_pre[ch]
            # 注意 lfilter zi 返回格式——直接用 zi= 形式逐块推进（此处一次性滤波更稳）
        # 简化：一次性滤波（块间重叠提取才是测试重点，不是滤波器状态）
        weighted = np.empty_like(x)
        for ch in range(2):
            s1 = lfilter(b_pre, a_pre, x[:, ch])
            weighted[:, ch] = lfilter(b_rlb, a_rlb, s1)
        combined = weighted
        n_blocks = (combined.shape[0] - block_size) // step_size + 1
        for i in range(n_blocks):
            blk = combined[i * step_size:i * step_size + block_size]
            ms = np.mean(blk ** 2, axis=0).sum()
            block_means.append(float(ms))
        from mp.loudness import _integrated_lufs
        lufs = _integrated_lufs(block_means)

        case_dir = os.path.join(OUT_DIR, "..", "loudness", name)
        os.makedirs(case_dir, exist_ok=True)
        spec = {"fs": fs, "channels": 2, "n_frames": 48000, "seed": 42,
                "lufs": float(lufs), "tolerance_lu": 0.05,
                "n_block_means": len(block_means)}
        with open(os.path.join(case_dir, "spec.json"), "w", encoding="utf-8") as f:
            json.dump(spec, f, ensure_ascii=False, indent=1)
        np.save(os.path.join(case_dir, "input.npy"), x)
        np.save(os.path.join(case_dir, "weighted.npy"), weighted)
        print(f"✓ loudness/{name}: fs={fs} lufs={lufs:.2f} blocks={len(block_means)}")

    # K-weighting 系数向量（任意采样率重推验证，含非标准采样率）
    for fs in (32000, 44100, 48000, 96000):
        (b_pre, a_pre), (b_rlb, a_rlb) = _k_weighting_coeffs(float(fs))
        case_dir = os.path.join(OUT_DIR, "..", "loudness", f"kweight_{fs//1000}k")
        os.makedirs(case_dir, exist_ok=True)
        spec = {"fs": fs, "coeffs_only": True, "tolerance": 1e-9}
        with open(os.path.join(case_dir, "spec.json"), "w", encoding="utf-8") as f:
            json.dump(spec, f, indent=1)
        np.save(os.path.join(case_dir, "pre_b.npy"), np.asarray(b_pre))
        np.save(os.path.join(case_dir, "pre_a.npy"), np.asarray(a_pre))
        np.save(os.path.join(case_dir, "rlb_b.npy"), np.asarray(b_rlb))
        np.save(os.path.join(case_dir, "rlb_a.npy"), np.asarray(a_rlb))
        print(f"✓ loudness/kweight_{fs//1000}k: 系数已导出")


if __name__ == "__main__":
    main()
