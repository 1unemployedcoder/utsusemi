# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Generates every synthetic test medium of the Stage 0 A/V and system benches.

    gen_media.py <out dir>

Nothing here comes from the game: tones, chirps, noise and a test-pattern video are
synthesised, then encoded with the Mac's lame and x264 at their pinned versions (the
converter's tool runner, utsusemi.common.run, refuses any other). The PSP side reads the
facts it needs (sample positions, periods, frame counts) from
<out>/params.txt, so this file is the single source of truth for them.

Audio (44.1 kHz stereo, both channels equal, LAME CBR 128 kbit/s with its Info tag):
  loop.mp3      silence, a chirp marker at MARKER_POS (decoder-delay calibration), silence,
                then the loop tone (441 Hz sine, period 100 samples, 3 Hz amplitude
                modulation) from LOOP_S - LOOP_LEAD on; [LOOP_S, LOOP_E) holds whole periods
                of both, so playing E-1 -> S is seamless in the source.
  loop_marker.raw  the chirp itself, int16 mono, for cross-correlation on the PSP.
  mp3loop.mp3   exactly 3 s of the same loop tone: looped as a whole file.
  bgm_a.mp3 / bgm_b.mp3  441 Hz / 551.25 Hz sines (periods 100 / 80) for the crossfade.
  voice_mono.mp3  the synthetic voice (2 s) as the converter writes a mono stream: LAME with the stream encoder's own
                fixed arguments (utsusemi.psp.mp3.lame_args, mono), its Info tag checked (ruling LR-50: the mono MP3
                probe needs no package).
SAS (raw VAG ADPCM blocks with a VAGp header): voice.vag (2 s synthetic voice), se_click.vag,
  se_chirp.vag, sasloop.vag (441 Hz, loop of 7000 samples = 70 periods = 250 blocks).
Video (the converter's movie encoder, utsusemi.psp.movie: H.264 Main@2.1, 480x272, no B-frames, ref 1, AUD,
SPS/PPS per IDR, NAL HRD):
  movNN.pmf  PSMF (path A), movNN.nal raw-NAL container (path B), movNN.mp3 its audio track,
  NN = 30 (29.97 fps) and 25. Each frame shows its index as 16 binary cells in the top band
  (12-bit index MSB first, then the complement of the XOR of its three nibbles), big digits, a moving bar,
  a scrolling noise texture plus a band of fresh noise (so the bitrate is near 1 Mbit/s)
  and a white box on beep frames; the audio has a 1 kHz beep starting on those frames.
After encoding, every PSMF is parsed back and its AU tables checked, and ffmpeg decodes
every movie so the frame index of each decoded frame is verified.
"""

from __future__ import annotations

import hashlib
import math
import random
import shutil
import struct
import sys
import wave
from pathlib import Path
from typing import NoReturn

from utsusemi import common
from utsusemi.gen.tests import CHECK_T_HW_MEDIA_PMF as HW_MEDIA_PMF
from utsusemi.gen.tests import CHECK_T_HW_MEDIA_PMF_MD5 as HW_MEDIA_PMF_MD5
from utsusemi.psp import h264, movie, mp3, psmf, vag

Params = dict[str, int | str]

SR = 44100
AMP = 8192
MARKER_POS = 11025
MARKER_LEN = 4096
LOOP_S = 44877  # deliberately not on an MP3 frame boundary
LOOP_PERIOD = 100  # 441 Hz
LOOP_E = LOOP_S + 1323 * LOOP_PERIOD  # 3.0 s of loop
LOOP_TAIL = 22050  # the sine continues past E so the frame holding E decodes cleanly
LOOP_LEAD = 22050  # ... and starts this long before S
AM_HZ, AM_DEPTH = 3, 0.2  # loop tone modulation (see loop_tone)
MP3LOOP_LEN = 1323 * LOOP_PERIOD
BGM_A_PERIOD, BGM_A_LEN = 100, 4410 * 100
BGM_B_PERIOD, BGM_B_LEN = 80, 5513 * 80
SASLOOP_LEN = 7000
DECODER_DELAY = 529  # ISO MP3 synthesis delay that LAME's delay field excludes

W, H = movie.W, movie.H  # the screen
CELLS, CELL_W, CELL_Y0, CELL_Y1 = 16, 30, 4, 28
MOVIES = (  # name, fps_num, fps_den, frames, beep every N frames
    ("mov30", 30000, 1001, 900, 30),
    ("mov25", 25, 1, 750, 25),
)


def die(msg: str) -> NoReturn:
    print("gen_media: FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def run(tool: str, args: list[str]) -> common.CompletedBytes:
    """`tool` at its pin (common.run) with `args`; a missing or unpinned tool, or a failure, stops here."""
    try:
        r = common.run(tool, args)
    except common.ConverterError as e:
        die(str(e))
    if r.returncode != 0:
        die(f"{tool} failed ({r.returncode}): {r.stderr.decode(errors='replace')[-800:]}")
    return r


# ---------------------------------------------------------------------------------------
# Audio


def sine(n: int, period: float, amp: int = AMP, phase0: int = 0) -> list[int]:
    return [round(amp * math.sin(2 * math.pi * (i + phase0) / period)) for i in range(n)]


def loop_tone(n: int, phase0: int = 0) -> list[int]:
    """The loop test tone: the 441 Hz sine with a 3 Hz, 20 % amplitude modulation. Both
    repeat exactly every LOOP_E - LOOP_S samples (1323 and 9 periods), so the loop seam is
    seamless in the source; the modulation makes every 100-sample period different, so a
    seek that lands a whole sine period off cannot pass the PSP's sample comparison. It is
    slow enough to leave the pure-tone seam residual unchanged."""
    out = []
    for i in range(n):
        t = i + phase0
        a = AMP * (1.0 + AM_DEPTH * math.sin(2 * math.pi * AM_HZ * t / SR))
        out.append(round(a * math.sin(2 * math.pi * t / LOOP_PERIOD)))
    return out


def chirp(n: int, f0: float, f1: float, amp: int) -> list[int]:
    out = []
    for i in range(n):
        t = i / SR
        dur = n / SR
        ph = 2 * math.pi * (f0 * t + (f1 - f0) * t * t / (2 * dur))
        w = 0.5 - 0.5 * math.cos(2 * math.pi * i / (n - 1))
        out.append(round(amp * w * math.sin(ph)))
    return out


def write_wav(path: Path, mono: list[int]) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"".join(struct.pack("<hh", s, s) for s in mono))


def lame(tmp: Path, name: str, mono: list[int], out_dir: Path) -> Path:
    wav = tmp / (name + ".wav")
    write_wav(wav, mono)
    mp3 = out_dir / (name + ".mp3")
    run("lame", ["--quiet", "--cbr", "-b", "128", "-q", "2", "-m", "j", str(wav), str(mp3)])
    return mp3


def gen_audio(out: Path, tmp: Path, params: Params) -> None:
    marker = chirp(MARKER_LEN, 300.0, 6000.0, 16384)
    (out / "loop_marker.raw").write_bytes(b"".join(struct.pack("<h", s) for s in marker))
    # The tone starts LOOP_LEAD samples before S, phase-continuous, so the encoder sees the
    # same steady tone around S as around E (real music also leads into its loop start).
    loop = [0] * MARKER_POS + marker
    loop += [0] * (LOOP_S - LOOP_LEAD - len(loop))
    loop += loop_tone(LOOP_E + LOOP_TAIL - (LOOP_S - LOOP_LEAD), phase0=-LOOP_LEAD)
    if (LOOP_E - LOOP_S) % LOOP_PERIOD or (LOOP_E - LOOP_S) * AM_HZ % SR or MP3LOOP_LEN * AM_HZ % SR:
        die("loop lengths must hold whole sine and modulation periods")
    files = {
        "loop": loop,
        "mp3loop": loop_tone(MP3LOOP_LEN),
        "bgm_a": sine(BGM_A_LEN, BGM_A_PERIOD),
        "bgm_b": sine(BGM_B_LEN, BGM_B_PERIOD),
    }
    for name, mono in files.items():
        data = lame(tmp, name, mono, out).read_bytes()
        try:  # the one MP3 parser: the stream encoder's (ruling LR-2)
            frames = mp3.frames(data)
            delay, padding = mp3.info_tag(data, frames[0])
        except mp3.Mp3Error as e:
            die(f"{name}: {e}")
        audio_frames = len(frames) - 1
        if audio_frames * 1152 != delay + len(mono) + padding:
            die(f"{name}: LAME tag delay {delay} + {len(mono)} samples + padding {padding} != {audio_frames} frames")
        params[name + ".file"] = name + ".mp3"
        params[name + ".samples"] = len(mono)
        params[name + ".enc_delay"] = delay
        params[name + ".enc_padding"] = padding
        params[name + ".frames"] = audio_frames
    params["loop.marker_pos"] = MARKER_POS
    params["loop.marker_len"] = MARKER_LEN
    params["loop.marker_file"] = "loop_marker.raw"
    params["loop.s"] = LOOP_S
    params["loop.e"] = LOOP_E
    params["loop.period"] = LOOP_PERIOD
    params["mp3loop.period"] = LOOP_PERIOD
    params["bgm_a.period"] = BGM_A_PERIOD
    params["bgm_b.period"] = BGM_B_PERIOD
    params["amp"] = AMP
    params["decoder_delay_assumed"] = DECODER_DELAY
    gen_mono(out, synthetic_voice(), params)

    atrac = shutil.which("atracdenc")
    params["atrac3plus"] = (
        f"skipped: atracdenc found at {atrac}, but the ATRAC3plus test is not implemented"
        if atrac
        else "skipped: no ATRAC3plus encoder on the Mac (atracdenc not on PATH)"
    )


def gen_mono(out: Path, pcm: list[int], params: Params) -> None:
    """voice_mono.mp3: `pcm` (mono, 44.1 kHz) through the stream encoder's own LAME arguments (see the module text);
    every audio frame mono, the Info tag's delay and padding holding the samples."""
    path = out / "voice_mono.mp3"
    raw = b"".join(struct.pack("<h", s) for s in pcm)
    try:
        r = common.run("lame", mp3.lame_args(1, path), input=raw)
    except common.ConverterError as e:
        die(str(e))
    if r.returncode != 0 or not path.is_file():
        die(f"lame failed ({r.returncode}): {r.stderr.decode(errors='replace')[-800:]}")
    data = path.read_bytes()
    try:
        frames = mp3.frames(data)
        delay, padding = mp3.info_tag(data, frames[0])
    except mp3.Mp3Error as e:
        die(f"voice_mono: {e}")
    audio = frames[1:]
    if len(audio) * 1152 != delay + len(pcm) + padding or not all(f.mono for f in audio):
        die(f"voice_mono: {len(audio)} frames, delay {delay}, padding {padding}: not {len(pcm)} mono samples")
    params["voice_mono.file"] = path.name
    params["voice_mono.samples"] = len(pcm)
    params["voice_mono.enc_delay"] = delay
    params["voice_mono.enc_padding"] = padding
    params["voice_mono.frames"] = len(audio)


def synthetic_voice() -> list[int]:
    """Synthetic "voice": 4 syllables, gliding fundamental, decaying harmonics."""
    voice = []
    n = 2 * SR
    ph = 0.0
    for i in range(n):
        t = i / SR
        f0 = 160 + 70 * t / 2.0
        ph += 2 * math.pi * f0 / SR
        syl = (t % 0.5) / 0.5
        env = math.sin(math.pi * min(syl / 0.8, 1.0)) if syl < 0.8 else 0.0
        s = sum(math.sin(k * ph) / k * (1.0 if k in (2, 3) else 0.6) for k in range(1, 9))
        voice.append(round(5000 * env * s))
    return voice


def click_noise() -> list[int]:
    noise = []
    st = 0x1234567
    for i in range(SR // 10):
        st = (st * 1103515245 + 12345) & 0x7FFFFFFF
        noise.append(int(((st >> 8) % 24001 - 12000) * math.exp(-i / 800.0)))
    return noise


def gen_sas(out: Path, params: Params) -> None:
    items = {  # name: (pcm, looped, minimum ADPCM SNR in dB; white noise is the worst case)
        "voice": (synthetic_voice(), False, 25),
        "se_click": (click_noise(), False, 12),
        "se_chirp": (chirp(int(0.35 * SR), 600.0, 2400.0, 10000), False, 25),
        "sasloop": (sine(SASLOOP_LEN, LOOP_PERIOD), True, 30),
    }
    for name, (pcm, looped, min_snr) in items.items():
        adpcm = vag.encode(pcm, loop_start_block=0 if looped else None, loop=looped)
        if looped:
            passes = vag.loop_passes(adpcm, 0, 2)
            if passes[0] != passes[1]:
                die(f"VAG {name}: loop passes differ")
        dec = vag.decode(adpcm)[: len(pcm)]
        sig = sum(a * a for a in pcm)
        err = sum((a - b) * (a - b) for a, b in zip(pcm, dec, strict=True)) or 1
        snr = 10 * math.log10(sig / err)
        if snr < min_snr:
            die(f"VAG {name}: SNR {snr:.1f} dB < {min_snr} dB")
        (out / (name + ".vag")).write_bytes(vag.vag_file(adpcm, SR, name))
        params[f"sas.{name}.file"] = name + ".vag"
        params[f"sas.{name}.samples"] = len(pcm)
        params[f"sas.{name}.blocks"] = len(adpcm) // 16
        params[f"sas.{name}.snr_db"] = f"{snr:.1f}"
    params["sas.sasloop.period"] = LOOP_PERIOD


# ---------------------------------------------------------------------------------------
# Video

SEG = {  # 7-segment digits: a b c d e f g
    0: "abcdef",
    1: "bc",
    2: "abdeg",
    3: "abcdg",
    4: "bcfg",
    5: "acdfg",
    6: "acdefg",
    7: "abc",
    8: "abcdefg",
    9: "abcdfg",
}


class Frame:
    def __init__(self, base_y: bytes | bytearray, base_u: bytes | bytearray, base_v: bytes | bytearray) -> None:
        self.y = bytearray(base_y)
        self.u = bytearray(base_u)
        self.v = bytearray(base_v)

    def fill_y(self, x0: int, y0: int, x1: int, y1: int, val: int) -> None:
        row = bytes([val]) * (x1 - x0)
        for yy in range(y0, y1):
            o = yy * W
            self.y[o + x0 : o + x1] = row

    def fill_uv(self, x0: int, y0: int, x1: int, y1: int, uv: tuple[int, int]) -> None:
        cw = W // 2
        ru = bytes([uv[0]]) * ((x1 - x0) // 2)
        rv = bytes([uv[1]]) * ((x1 - x0) // 2)
        for yy in range(y0 // 2, y1 // 2):
            o = yy * cw
            self.u[o + x0 // 2 : o + x1 // 2] = ru
            self.v[o + x0 // 2 : o + x1 // 2] = rv

    def bytes(self) -> bytes:
        return bytes(self.y) + bytes(self.u) + bytes(self.v)


def cell_check(index: int) -> int:
    return ~((index >> 8) ^ (index >> 4) ^ index) & 0xF


def cell_bits(index: int) -> list[int]:
    chk = cell_check(index)
    return [(index >> (11 - k)) & 1 for k in range(12)] + [(chk >> (3 - k)) & 1 for k in range(4)]


def base_frame() -> Frame:
    f = Frame(bytes([40]) * (W * H), bytes([128]) * (W * H // 4), bytes([128]) * (W * H // 4))
    f.fill_y(0, 0, W, 32, 16)
    f.fill_y(0, 256, W, H, 16)
    return f


def texture() -> bytes:
    """A 2W-wide, 224-line low-contrast noise texture (values 30..93), scrolled behind the
    picture so the encoder spends a realistic bitrate on motion-compensated detail."""
    rng = random.Random(0x5B5B)
    lut = bytes(30 + (v >> 2) for v in range(256))
    return rng.randbytes(2 * W * 224).translate(lut)


def overlay_static(f: Frame) -> None:
    for i, (yv, uv, vv) in enumerate(((81, 90, 240), (145, 54, 34), (41, 240, 110))):
        x0 = 8 + 56 * i
        f.fill_y(x0, 204, x0 + 48, 248, yv)
        f.fill_uv(x0, 204, x0 + 48, 248, (uv, vv))


def draw_digit(f: Frame, d: int, x0: int, y0: int) -> None:
    w, h, t, val = 48, 96, 12, 200
    s = SEG[d]
    mid = y0 + h // 2 - t // 2
    if "a" in s:
        f.fill_y(x0, y0, x0 + w, y0 + t, val)
    if "g" in s:
        f.fill_y(x0, mid, x0 + w, mid + t, val)
    if "d" in s:
        f.fill_y(x0, y0 + h - t, x0 + w, y0 + h, val)
    if "f" in s:
        f.fill_y(x0, y0, x0 + t, mid + t, val)
    if "b" in s:
        f.fill_y(x0 + w - t, y0, x0 + w, mid + t, val)
    if "e" in s:
        f.fill_y(x0, mid, x0 + t, y0 + h, val)
    if "c" in s:
        f.fill_y(x0 + w - t, mid, x0 + w, y0 + h, val)


def render(base: Frame, tex: bytes, index: int, beep_every: int) -> Frame:
    f = Frame(base.y, base.u, base.v)
    sx = (index * 2) % W
    for yy in range(224):
        o = yy * 2 * W + sx
        f.y[(32 + yy) * W : (33 + yy) * W] = tex[o : o + W]
    # A band of fresh noise every frame: detail motion compensation cannot predict.
    band = random.Random(index).randbytes(W * 16).translate(bytes(40 + (v * 160 >> 8) for v in range(256)))
    f.y[180 * W : 196 * W] = band
    overlay_static(f)
    for k, bit in enumerate(cell_bits(index)):
        x0 = k * CELL_W
        f.fill_y(x0 + 4, CELL_Y0, x0 + CELL_W - 4, CELL_Y1, 235 if bit else 16)
    for i, ch in enumerate(f"{index:05d}"):
        draw_digit(f, int(ch), 100 + i * 60, 72)
    bx = (index * 8) % W
    f.fill_y(bx, 32, min(W, bx + 8), 256, 180)
    if index % beep_every < 3:
        f.fill_y(360, 196, 460, 250, 235)
    return f


def read_cells(gray: bytes) -> int:
    bits = []
    for k in range(CELLS):
        x = k * CELL_W + CELL_W // 2
        y = (CELL_Y0 + CELL_Y1) // 2
        v = (gray[y * W + x] + gray[y * W + x - 2] + gray[y * W + x + 2]) // 3
        bits.append(1 if v >= 128 else 0)
    idx = 0
    for b in bits[:12]:
        idx = (idx << 1) | b
    chk = 0
    for b in bits[12:]:
        chk = (chk << 1) | b
    return idx if chk == cell_check(idx) else -1


def movie_audio(movie: tuple[str, int, int, int, int]) -> tuple[list[int], int]:
    """Audio track: quiet 220 Hz bed, 1 kHz beep (100 ms, 2 ms ramps) on beep frames.
    Returns the samples and the number of beeps."""
    _, fps_num, fps_den, frames, beep_every = movie
    n = frames * fps_den * SR // fps_num
    pcm = sine(n, SR / 220.0, 1000)
    beeps = 0
    for k in range(0, frames, beep_every):
        s0 = (k * fps_den * SR + fps_num // 2) // fps_num
        beeps += 1
        for i in range(4410):
            if s0 + i >= n:
                break
            r = min(1.0, i / 88.0, (4409 - i) / 88.0)
            env = 0.5 - 0.5 * math.cos(math.pi * r)
            pcm[s0 + i] += round(16384 * env * math.sin(2 * math.pi * 1000 * i / SR))
    return pcm, beeps


def check_decode(name: str, pmf: Path, frames: int) -> None:
    """Independent decode check: ffmpeg demuxes the PSMF as MPEG-PS and decodes it; every
    frame must show its own index in the cells."""
    ffmpeg = ["-hide_banner", "-loglevel", "error", "-skip_initial_bytes", str(psmf.HEADER_SIZE)]
    raw = run("ffmpeg", [*ffmpeg, "-f", "mpeg", "-i", str(pmf), "-f", "rawvideo", "-pix_fmt", "gray", "-"]).stdout
    nf = len(raw) // (W * H)
    bad = [i for i in range(nf) if read_cells(raw[i * W * H : (i + 1) * W * H]) != i]
    if nf != frames or bad:
        die(f"{name}: ffmpeg decoded {nf} frames, cell index wrong on {len(bad)} (first {bad[:5]})")


def check_hardware_bytes(pmf: str, data: bytes) -> None:
    """T-HW-MEDIA (docs/design/testing.md): a Stage 0 movie the PSP decoded must regenerate byte for byte; a
    different MD5 means the muxer or a pinned encoder changed what the hardware verified."""
    expected = dict(zip(HW_MEDIA_PMF, HW_MEDIA_PMF_MD5, strict=True))
    if pmf in expected and hashlib.md5(data).hexdigest() != expected[pmf]:
        die(f"{pmf}: MD5 {hashlib.md5(data).hexdigest()}, the PSP decoded {expected[pmf]} (T-HW-MEDIA)")


def gen_movies(out: Path, tmp: Path, params: Params) -> None:
    base = base_frame()
    tex = texture()
    for spec in MOVIES:
        name, fps_num, fps_den, frames, beep_every = spec
        y4m = tmp / (name + ".y4m")  # the one movie encoder: the converter's (psp.movie, ruling LR-7)
        movie.y4m(y4m, (render(base, tex, i, beep_every).bytes() for i in range(frames)), (fps_num, fps_den))
        try:
            mv = movie.encode(y4m, (fps_num, fps_den), frames)
        except common.ConverterError as e:
            die(f"{name}: {e}")
        y4m.unlink()
        data, facts, sizes = mv.psmf, mv.facts, mv.sizes
        (out / (name + ".pmf")).write_bytes(data)
        check_hardware_bytes(name + ".pmf", data)
        (out / (name + ".nal")).write_bytes(h264.nalpack(list(mv.aus), mv.sps_nal, mv.pps_nal, fps_num, fps_den, W, H))
        pcm, beeps = movie_audio(spec)
        mdata = lame(tmp, name, pcm, out).read_bytes()
        delay, _ = mp3.info_tag(mdata, mp3.frames(mdata)[0])
        check_decode(name, out / (name + ".pmf"), frames)

        p = name + "."
        params[p + "pmf"] = name + ".pmf"
        params[p + "nal"] = name + ".nal"
        params[p + "mp3"] = name + ".mp3"
        params[p + "frames"] = frames
        params[p + "fps_num"] = fps_num
        params[p + "fps_den"] = fps_den
        params[p + "frame_ticks"] = facts.frame_ticks
        params[p + "beep_every"] = beep_every
        params[p + "beeps"] = beeps
        params[p + "gops"] = len(facts.gop_first_pack)
        params[p + "packs"] = facts.packs
        params[p + "max_au"] = max(sizes)
        params[p + "mp3_enc_delay"] = delay
        params[p + "mp3_samples"] = len(pcm)
    params["pattern.cells"] = CELLS
    params["pattern.cell_w"] = CELL_W
    params["pattern.cell_y"] = (CELL_Y0 + CELL_Y1) // 2


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[1])
    tmp = out / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    params: Params = {"format": "subahibi-media/1", "sr": SR}
    gen_audio(out, tmp, params)
    gen_sas(out, params)
    gen_movies(out, tmp, params)
    shutil.rmtree(tmp)
    with (out / "params.txt").open("w") as f:
        for k, v in params.items():
            f.write(f"{k}={v}\n")
    files = sorted(out.iterdir())
    total = sum(x.stat().st_size for x in files)
    print(f"gen_media: {len(files)} files, {total} bytes in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
