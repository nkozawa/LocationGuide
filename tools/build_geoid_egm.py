#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EGM2008 (GeographicLib grid) → geoid.bin (リサンプル+量子化) + 検証

目的:
  アプリ内で GPS楕体高 (Location.getAltitude = WGS84楕円体面からの高さ) を
  正高度 (海抜) に換算するため: 海抜標高 = 楕体高 − ジオイド高 N
  2026-12-24 にデータ源を GSI「日本のジオイド2011」から EGM2008 へ変更した。
  理由: GSIジオイド・モデルは基本測量の測量成果であり、公開配布 (不特定多数への
  提供/フォーマット変換配布) には測量法第29条・第30条の申請が必要になる
  (https://www.gsi.go.jp/buturisokuchi/grageo_geoidprocedure.html)。
  EGM2008 は米国政府公開ドメインなので申請不要 → 公開配布にも適する。

データ chain (全リンク許容的ライセンス):
  EGM2008係数 (NGA, U.S. Government public domain; Pavlis et al. 2012)
    → GeographicLib "egm2008-5" グリッド (5'格子, **WGS84楕円体基準**,
      GeographicLibはMITライセンス © Charles Karney)
      https://sourceforge.net/projects/geographiclib/files/geoids-distrib/egm2008-5.zip
    → 本ツール: 二線形リサンプル (4'×6'格子) + int16 cm量子化
  グリッド精度 (GeographicLib計, 全屏EGM2008比): bilinear RMS 0.012m / max 0.478m
  → 表示は1m単位なので誤差予算は十分。

PGM形式 (GeographicLib):
  P5 binary, 16bit big-endian (maxval 65535), コメントヘッダに Offset/Scale。
  ノード格子: lon = i・360/width (i=0..width-1, 0..360範囲), lat = 90 − j・180/(height-1)
  値 (m): N = Offset + Scale・v  (egm2008-5: Offset=-108, Scale=0.003 → 3mm量子化)
  egm2008-5: width=4320, height=2161 (ノードは5'刻み, 両極含む)

バイナリ形式 "GEOI" (リトルエンディアン) — GeoidLookup.kt と互換 (旧GSI版と同一geometry):
  "GEOI" | u32 version(1) | u32 width(列/経度) | u32 height(行/緯度)
  | f64 lonMin | f64 latMin | f64 dLon | f64 dLat
  | i16 ジオイド高(cm) [height][width] row-major
    (row0=latMin=緯度20°南端, col0=lonMin=経度120°西端 — 南→北, 西→東)
    nodata=-32768 (EGM2008は全球カバーのため実質発生しない)

検証:
  data/raw/gsigeo2011_ver2_2.zip (GSIジオイド2011, 検証専用) が在れば
  日本全域/四国の差統計 (bias/mean|diff|/p95/max) とランドマーク表を出力。
  レポート → tools/output/geoid_build_report.txt

使い方: .venv/bin/python tools/build_geoid_egm.py
"""

import os
import re
import struct
import sys
import zipfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW_ZIP = os.path.join(ROOT, "data", "raw", "egm2008-5.zip")
PGM_MEMBER = "geoids/egm2008-5.pgm"
GSIGEO_ZIP = os.path.join(ROOT, "data", "raw", "gsigeo2011_ver2_2.zip")
GSIGEO_ASC = "gsigeo2011_ver2_2_asc/program/gsigeo2011_ver2_2.asc"
OUT_BIN = os.path.join(ROOT, "app", "src", "main", "assets", "geoid.bin")
REPORT = os.path.join(ROOT, "tools", "output", "geoid_build_report.txt")

# 目標グリッド (旧GSI版 geoid.bin と同一 geometry — GeoidLookup.kt 無変更でよい)
LON_MIN, LAT_MIN = 120.0, 20.0
D_LON = 0.1          # 6'
D_LAT = 4.0 / 60.0   # 4'
NLON = 301
NLAT = 451

NODATA_I16 = -32768

LANDMARKS = [
    ("高松市役所", 134.0442, 34.3403),
    ("宇多津 (テストエリア)", 133.7756, 34.3272),
    ("丸亀", 133.7960, 34.2900),
    ("松山", 132.7667, 33.8392),
    ("高知", 133.4527, 33.5669),
    ("徳島", 134.5471, 34.0703),
    ("東京駅", 139.7671, 35.6812),
    ("名古屋", 136.9066, 35.1815),
    ("大阪", 135.5023, 34.6937),
    ("札幌", 141.3500, 43.0600),
    ("那覇", 127.6800, 26.2100),
    ("富士山頂", 138.7274, 35.3606),
]


def read_pgm(path_or_bytes):
    """GeographicLib PGM (P5, 16bit BE) → (grid[m], offset, scale, width, height)。"""
    if isinstance(path_or_bytes, str):
        data = open(path_or_bytes, "rb").read()
    else:
        data = path_or_bytes
    pos = 0
    if data[pos:pos + 2] != b"P5":
        sys.exit("not a P5 PGM")
    pos += 2
    offset = scale = None
    tokens = []
    while len(tokens) < 3:
        eol = data.index(b"\n", pos)
        line = data[pos:eol]
        pos = eol + 1
        if line.startswith(b"#"):
            m = re.match(rb"#\s*(\S+)\s+(.*)", line)
            if m:
                key = m.group(1).decode()
                if key == "Offset":
                    offset = float(m.group(2))
                elif key == "Scale":
                    scale = float(m.group(2))
            continue
        tokens.extend(line.split())
    width, height, maxval = (int(t) for t in tokens[:3])
    if maxval != 65535:
        sys.exit(f"expected 16-bit PGM, got maxval={maxval}")
    if offset is None or scale is None:
        sys.exit("Offset/Scale missing in PGM header comments")
    grid = np.frombuffer(data[pos:], dtype=">u2", count=width * height)
    if grid.size != width * height:
        sys.exit("PGM data truncated")
    return grid.reshape(height, width).astype(float) * scale + offset, offset, scale, width, height


def resample(src, width, height):
    """源格子 (lon=i・360/w, lat=90−j・180/(h-1)) → 目標格子へ二線形リサンプル。"""
    lats = LAT_MIN + np.arange(NLAT) * D_LAT          # 20..50 (南→北)
    lons = LON_MIN + np.arange(NLON) * D_LON          # 120..150
    fy = (90.0 - lats) * (height - 1) / 180.0
    fx = np.mod(lons, 360.0) * width / 360.0
    iy = np.clip(np.floor(fy).astype(int), 0, height - 2)
    ix = np.floor(fx).astype(int) % width
    y = (fy - np.floor(fy))[:, None]
    x = (fx - np.floor(fx))[None, :]
    iy2 = iy[:, None]
    ix2 = ix[None, :]
    q00 = src[iy2, ix2]
    q01 = src[iy2, (ix2 + 1) % width]
    q10 = src[iy2 + 1, ix2]
    q11 = src[iy2 + 1, (ix2 + 1) % width]
    return (q00 * (1 - x) * (1 - y) + q01 * x * (1 - y)
            + q10 * (1 - x) * y + q11 * x * y)


def gsigeo_grid():
    """検証専用: GSIジオイド2011全屏グリッド (1801×1201, 南→北/西→東)。"""
    if not os.path.exists(GSIGEO_ZIP):
        return None
    with zipfile.ZipFile(GSIGEO_ZIP) as zf:
        raw = zf.read(GSIGEO_ASC).decode("ascii", errors="replace")
    lines = raw.splitlines()
    tokens = " ".join(lines[1:]).split()
    full = np.array(tokens, dtype=float)
    if full.size != 1801 * 1201:
        sys.exit("gsigeo grid size mismatch")
    return full.reshape(1801, 1201)


def gsigeo_bilinear(full, lon, lat):
    DX, DY, XMIN, YMIN = 1.5 / 60.0, 1.0 / 60.0, 120.0, 20.0
    fx = (lon - XMIN) / DX
    fy = (lat - YMIN) / DY
    ix = int(fx)
    iy = int(fy)
    if ix < 0 or ix >= 1200 or iy < 0 or iy >= 1800:
        return None
    x = fx - ix
    y = fy - iy
    q = full[iy:iy + 2, ix:ix + 2]
    if np.any(q == 999.0):
        return None
    return (q[0, 0] * (1 - x) * (1 - y) + q[0, 1] * x * (1 - y)
            + q[1, 0] * (1 - x) * y + q[1, 1] * x * y)


def main():
    if not os.path.exists(RAW_ZIP):
        sys.exit(
            f"missing {RAW_ZIP}\n"
            "download from:\n"
            "  https://sourceforge.net/projects/geographiclib/files/geoids-distrib/egm2008-5.zip/download\n"
            "(GeographicLib egm2008-5 grid, WGS84 ellipsoid; place the zip in data/raw/)"
        )
    with zipfile.ZipFile(RAW_ZIP) as zf:
        pgm_bytes = zf.read(PGM_MEMBER)
    src, offset, scale, width, height = read_pgm(pgm_bytes)
    print(f"source grid: {width}x{height} offset={offset} scale={scale} "
          f"N range [{src.min():.2f}, {src.max():.2f}] m")

    grid = resample(src, width, height)
    print(f"target grid : {NLAT}x{NLON} (lat {LAT_MIN}-{LAT_MIN + (NLAT - 1) * D_LAT:.4f}, "
          f"lon {LON_MIN}-{LON_MIN + (NLON - 1) * D_LON:.4f})")

    # --- 量子化 + バイナリ出力 (GEOI, 旧GSI版と同一形式) ---
    cm = np.round(grid * 100.0)
    if cm.min() < -32768 or cm.max() > 32767:
        sys.exit(f"geoid height out of int16 cm range: {cm.min()}..{cm.max()}")
    q = cm.astype(np.int16)
    os.makedirs(os.path.dirname(OUT_BIN), exist_ok=True)
    header_blob = struct.pack(
        "<4sIIIdddd", b"GEOI", 1, NLON, NLAT, LON_MIN, LAT_MIN, D_LON, D_LAT,
    )
    with open(OUT_BIN, "wb") as f:
        f.write(header_blob)
        f.write(q.astype("<i2").tobytes())
    size = os.path.getsize(OUT_BIN)
    print(f"wrote {OUT_BIN} ({size:,} bytes)")

    # --- 検証: GSIジオイド2011との差 (モデル差の目安; 出力には使わない) ---
    full = gsigeo_grid()
    stats = {}
    landmark_rows = []
    if full is not None:
        def diff_stats(lon0, lon1, lat0, lat1, step):
            lons = np.arange(lon0, lon1, step)
            lats = np.arange(lat0, lat1, step)
            diffs = []
            for lat in lats:
                for lon in lons:
                    g = gsigeo_bilinear(full, lon, lat)
                    if g is None:
                        continue
                    # 目標グリッドの二線形値 (リサンプル後) を近傍から
                    e = bilinear_target(grid, lon, lat)
                    diffs.append(e - g)
            d = np.array(diffs)
            if d.size == 0:
                return None
            return dict(n=d.size, bias=d.mean(), mean_abs=np.abs(d).mean(),
                        p95=np.percentile(np.abs(d), 95), max=np.abs(d).max())

        stats["japan"] = diff_stats(129.0, 146.0, 30.0, 46.0, 0.25)
        stats["shikoku"] = diff_stats(132.0, 135.0, 32.7, 34.5, 0.1)
        for name, lon, lat in LANDMARKS:
            g = gsigeo_bilinear(full, lon, lat)
            e = bilinear_target(grid, lon, lat)
            landmark_rows.append((name, lon, lat, g, e, (e - g) if g is not None else None))
    else:
        print("note: gsigeo2011 zip not found — skipping validation vs GSI")

    # --- レポート ---
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write("geoid.bin build report (EGM2008 / GeographicLib egm2008-5)\n")
        f.write("=" * 60 + "\n\n")
        f.write("source: data/raw/egm2008-5.zip\n")
        f.write("  GeographicLib 'egm2008-5' (5' grid, WGS84 ellipsoid)\n")
        f.write("  https://sourceforge.net/projects/geographiclib/files/geoids-distrib/egm2008-5.zip\n")
        f.write("  underlying: EGM2008 (NGA, U.S. Government public domain; Pavlis et al. 2012)\n")
        f.write(f"  grid: {width}x{height}, N = {offset} + {scale}*v (m), "
                f"range [{src.min():.2f}, {src.max():.2f}] m\n")
        f.write(f"  grid accuracy vs full EGM2008 (GeographicLib): bilinear RMS 0.012 m / max 0.478 m\n\n")
        f.write(f"target  : {NLAT}x{NLON} (dLat=4', dLon=6', lat {LAT_MIN}-50, lon 120-150)\n")
        f.write(f"quantize: int16 cm (nodata={NODATA_I16}, error <= 0.005 m)\n")
        f.write(f"output  : {OUT_BIN} ({size:,} bytes)\n\n")
        f.write("license: EGM2008 public domain + GeographicLib (MIT) →\n")
        f.write("  測量法申請不要 (GSI測量成果ではない) → 公開配布 OK\n\n")
        if full is not None:
            f.write("validation vs GSI ジオイド2011 (model difference; NOT used in output):\n")
            for key in ("japan", "shikoku"):
                s = stats.get(key)
                if s:
                    f.write(f"  {key:8s}: n={s['n']:6d} bias={s['bias']:+.3f} m "
                            f"mean|d|={s['mean_abs']:.3f} p95={s['p95']:.3f} max={s['max']:.3f}\n")
            f.write("\nlandmarks (N_EGM vs N_GSI2011, m):\n")
            for name, lon, lat, g, e, d in landmark_rows:
                gs = f"{g:+7.2f}" if g is not None else "   n/a"
                ds = f"{d:+6.2f}" if d is not None else "   n/a"
                f.write(f"  {name:20s} lon={lon:9.4f} lat={lat:8.4f} "
                        f"EGM={e:+7.2f}  GSI={gs}  diff={ds}\n")
        f.write("\nnote: 2026-12-24 に GSIジオイド2011 → EGM2008 へ変更。\n")
        f.write("  公開配布時の測量法第29条/第30条申請 (GSI測量成果) を回避するため。\n")
    print(f"report: {REPORT}")


def bilinear_target(grid, lon, lat):
    """目標グリッド (grid) 上の二線形値 — 検証用地。"""
    fx = (lon - LON_MIN) / D_LON
    fy = (lat - LAT_MIN) / D_LAT
    ix = int(fx)
    iy = int(fy)
    ix = min(max(ix, 0), NLON - 2)
    iy = min(max(iy, 0), NLAT - 2)
    x = fx - ix
    y = fy - iy
    return (grid[iy, ix] * (1 - x) * (1 - y) + grid[iy, ix + 1] * x * (1 - y)
            + grid[iy + 1, ix] * (1 - x) * y + grid[iy + 1, ix + 1] * x * y)


if __name__ == "__main__":
    main()
