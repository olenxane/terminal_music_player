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
