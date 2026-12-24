#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
日本のジオイド2011 (GSIGEO2011 v2.2) → geoid.bin (ダウンサンプル+量子化) + 検証

注 (2026-12-24): 本ツールの出力 (GSIジオイド2011基) は build_geoid_egm.py
(EGM2008基) に置き換えられた。GSI測量成果の公開配布には測量法第29条/第30条の
申請が必要になるため。参考用に保持 (個人利用ビルドでは出典明示のみで可)。
現行の geoid.bin は build_geoid_egm.py が生成する。

目的:
  アプリ内で GPS楕体高 (Location.getAltitude = WGS84楕円体面からの高さ) を
  正高度 (海抜) に換算するため: 海抜標高 = 楕体高 − ジオイド高 N
  GSIGEO2011 の全屏グリッド (1801×1201 @ 1'×1.5') を 1/4 サンドサンプル (451×301
  @ 4'×6') し int16 (cm) 量子化して同梱する。表示が 1m 単位でジオイドの傾きが緩やか
  (~0.02 m/km) なため、補間誤差は 1m を大きく下回る (本ツールで検証)。

パイプライン:
  1. data/raw/gsigeo2011_ver2_2.zip から gsigeo2011_ver2_2.asc を展開
     (出典: 地理院「日本のジオイド2011 (Ver.2.2)」
      https://www.gsi.go.jp/buturisokuchi/grageo_reference.html → /common/000275008.zip)
  2. グリッド解析: 1801行 (緯度 20→50° @1', 南→北) × 1201列 (経度 120→150° @1.5', 西→東),
     nodata=999.0。補間方式是地理院公式 (gsigeome_asc.for) の二線形補間に準拠
  3. 1/4 ダウンサンプル (step=4 ノードサンプリング。1801,1201 はともに ≡1 mod 4 なので
     端点 (lat20/lon120, lat50/lon150) がちょうど一致しグリッド整列が保たれる)
     + ノード穴埋め (nodata になったサンプルノードで全屏 2x2 近傍に有効データが
     あるものを近傍平均で埋める → 沿岸の補正/非補正 (~36m) ジャンプを防止)
  4. int16 cm 量子化 (nodata=-32768) → "GEOI" バイナリ → app/src/main/assets/geoid.bin
  5. 検証:
     a. ダウンサンプル二線形 vs 全屏二線形の最大誤差 (ランドマーク+全国ランダム有効点)
     b. geoid.bin ラウンドトリップ (バイナリ再読込 → 全屏値との比較)
     c. サイズレポート
  6. レポート → tools/output/geoid_build_report.txt

バイナリ形式 (リトルエンディアン):
  "GEOI" | u32 version(1) | u32 width(列/経度) | u32 height(行/緯度)
  | f64 lonMin | f64 latMin | f64 dLon | f64 dLat
  | i16 ジオイド高(cm) [height][width] row-major (row0=latMin=南, col0=lonMin=西;
    nodata=-32768)

ライセンス注意 (credits.txt にも記載):
  ジオイド・モデルは基本測量の測量成果。研究・調査目的の利用は地理院コンテンツ利用規約に
 基づき出典明示で可能。アプリを配布 (不特定多数が入手できる状態にする/フォーマット変換を
  配布する) する場合は測量法第29条・第30条の申請が必要となる。
  → 個人利用は出典明示のみ。公開配布時は 地理院「ジオイド・モデルの利用手続」を確認のこと。

使い方: .venv/bin/python tools/build_geoid_binary.py
"""

import os
import random
import struct
import sys
import zipfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW_ZIP = os.path.join(ROOT, "data", "raw", "gsigeo2011_ver2_2.zip")
ASC_MEMBER = "gsigeo2011_ver2_2_asc/program/gsigeo2011_ver2_2.asc"
OUT_BIN = os.path.join(ROOT, "app", "src", "main", "assets", "geoid.bin")
REPORT = os.path.join(ROOT, "tools", "output", "geoid_build_report.txt")

NODATA = 999.0
NODATA_I16 = -32768
STEP = 4  # ダウンサンプル係数 (ノードサンプリング)

# 地理院公式値 (gsigeome_asc.for: DX=1.5/60, DY=1/60, XMIN=120, YMIN=20)。
# ヘッダー記載の 0.016667/0.025000 は丸め値のため exact 値を使う。
LON_MIN = 120.0
LAT_MIN = 20.0
DX_FULL = 1.5 / 60.0
DY_FULL = 1.0 / 60.0
NLAT_FULL = 1801
NLON_FULL = 1201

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


def load_full_grid():
    if not os.path.exists(RAW_ZIP):
        sys.exit(
            f"missing {RAW_ZIP}\n"
            "download from https://www.gsi.go.jp/common/000275008.zip "
            "(日本のジオイド2011 Ver.2.2) and place it there."
        )
    with zipfile.ZipFile(RAW_ZIP) as zf:
        raw = zf.read(ASC_MEMBER).decode("ascii", errors="replace")
    lines = raw.splitlines()
    header = lines[0].split()
    tokens = " ".join(lines[1:]).split()
    data = np.array(tokens, dtype=float)
    if data.size != NLAT_FULL * NLON_FULL:
        sys.exit(f"grid size mismatch: {data.size} != {NLAT_FULL * NLON_FULL}")
    return data.reshape(NLAT_FULL, NLON_FULL), header


def bilinear(grid, dx, dy, lon, lat):
    """GSI公式準拠の二線形補間。範囲外/ノータデータ corners は None。"""
    nlat, nlon = grid.shape
    fx = (lon - LON_MIN) / dx
    fy = (lat - LAT_MIN) / dy
    ix = int(fx)
    iy = int(fy)
    if ix < 0 or ix >= nlon - 1 or iy < 0 or iy >= nlat - 1:
        return None
    x = fx - ix
    y = fy - iy
    q = grid[iy:iy + 2, ix:ix + 2]
    if np.any(q == NODATA):
        return None
    return (q[0, 0] * (1 - x) * (1 - y) + q[0, 1] * x * (1 - y)
            + q[1, 0] * (1 - x) * y + q[1, 1] * x * y)


def quantize(grid):
    """m → int16 cm (nodata保持)。量子化誤差 ≤ 0.005m。"""
    out = np.full(grid.shape, NODATA_I16, dtype=np.int16)
    valid = grid != NODATA
    cm = np.round(grid[valid] * 100.0)
    if cm.min() < -32768 or cm.max() > 32767:
        sys.exit(f"geoid height out of int16 cm range: {cm.min()}..{cm.max()}")
    out[valid] = cm.astype(np.int16)
    return out


def parse_bin(path):
    with open(path, "rb") as f:
        blob = f.read()
    magic, version, width, height, lon_min, lat_min, dlon, dlat = \
        struct.unpack_from("<4sIIIdddd", blob, 0)
    if magic != b"GEOI" or version != 1:
        sys.exit(f"bad geoid.bin header: {magic!r} v{version}")
    n = width * height
    offset = struct.calcsize("<4sIIIdddd")
    arr = np.frombuffer(blob[offset:], dtype="<i2", count=n)
    if arr.size != n:
        sys.exit("geoid.bin truncated")
    grid = np.where(arr == NODATA_I16, NODATA, arr.astype(float) / 100.0)
    return grid.reshape(height, width), lon_min, lat_min, dlon, dlat


def main():
    random.seed(42)
    full, header = load_full_grid()
    print(f"header: {header}")

    # --- ダウンサンプル (step=4 ノードサンプリング) ---
    dx_ds = DX_FULL * STEP
    dy_ds = DY_FULL * STEP
    ds = full[::STEP, ::STEP]
    nlat_ds, nlon_ds = ds.shape
    print(f"full grid: {full.shape}  downsampled: {ds.shape} "
          f"(dLon={dx_ds:.6f}, dLat={dy_ds:.6f})")

    # --- ノード穴埋め ---
    # ノードサンプリングで nodata になったサンプルノードのうち、全屏グリッドの
    # 2x2近傍に有効データがあるものは近傍平均で埋める (沿岸部の
    # 「全屏は有効なのに bin がノータ」穴 → 補正/非補正 (~36m) ジャンプ防止)。
    # 全屏近傍も全て nodata のノード (モデル範囲外の深海等) は nodata のまま。
    filled = 0
    for iy, ix in np.argwhere(ds == NODATA):
        fy = int(round(iy * STEP))
        fx = int(round(ix * STEP))
        block = full[fy:fy + 2, fx:fx + 2]
        valid = block[block != NODATA]
        if valid.size:
            ds[iy, ix] = valid.mean()
            filled += 1
    print(f"filled nodata nodes: {filled}")

    # --- 量子化 + バイナリ出力 ---
    q = quantize(ds)
    os.makedirs(os.path.dirname(OUT_BIN), exist_ok=True)
    header_blob = struct.pack(
        "<4sIIIdddd", b"GEOI", 1, nlon_ds, nlat_ds,
        LON_MIN, LAT_MIN, dx_ds, dy_ds,
    )
    with open(OUT_BIN, "wb") as f:
        f.write(header_blob)
        f.write(q.astype("<i2").tobytes())
    size = os.path.getsize(OUT_BIN)
    print(f"wrote {OUT_BIN} ({size:,} bytes)")

    # --- 検証 a: ダウンサンプル二線形 vs 全屏二線形 ---
    rng_points = []
    valid_nodes = np.argwhere(full != NODATA)
    for _ in range(300):
        iy, ix = valid_nodes[random.randrange(len(valid_nodes))]
        # セル内ランダム位置 (0.1〜0.9) に_jitter → 補間値の比較になる
        lon = LON_MIN + (ix + random.uniform(0.1, 0.9)) * DX_FULL
        lat = LAT_MIN + (iy + random.uniform(0.1, 0.9)) * DY_FULL
        rng_points.append((lon, lat))

    worst = (0.0, None)
    for lon, lat in rng_points:
        a = bilinear(full, DX_FULL, DY_FULL, lon, lat)
        b = bilinear(ds, dx_ds, dy_ds, lon, lat)
        if a is None or b is None:
            continue
        err = abs(a - b)
        if err > worst[0]:
            worst = (err, (lon, lat))
    print(f"max downsample interp error: {worst[0]:.4f} m at {worst[1]}")

    # --- 検証 b: geoid.bin ラウンドトリップ (再読込 → 全屏比較) ---
    bin_grid, blon, blat, bdx, bdy = parse_bin(OUT_BIN)
    assert (blon, blat, bdx, bdy) == (LON_MIN, LAT_MIN, dx_ds, dy_ds)
    worst_rt = 0.0
    for lon, lat in rng_points + [(lo, la) for _, lo, la in LANDMARKS]:
        a = bilinear(full, DX_FULL, DY_FULL, lon, lat)
        b = bilinear(bin_grid, bdx, bdy, lon, lat)
        if a is None or b is None:
            continue
        worst_rt = max(worst_rt, abs(a - b))
    print(f"max roundtrip error vs full grid: {worst_rt:.4f} m")

    # --- レポート ---
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write("geoid.bin build report (日本のジオイド2011 Ver.2.2)\n")
        f.write("=" * 60 + "\n\n")
        f.write("source: data/raw/gsigeo2011_ver2_2.zip\n")
        f.write("  (地理院 https://www.gsi.go.jp/common/000275008.zip)\n")
        f.write(f"header: {header}\n\n")
        f.write(f"full grid : {NLAT_FULL}x{NLON_FULL} "
                f"(dLat=1', dLon=1.5', lat 20-50N, lon 120-150E)\n")
        f.write(f"downsample: {nlat_ds}x{nlon_ds} (step={STEP} node sampling, "
                f"dLat={dy_ds:.4f}deg, dLon={dx_ds:.4f}deg)\n")
        f.write(f"nodata fill : {filled} nodes filled from full-grid 2x2 "
                f"neighborhood mean (coastal hole prevention)\n")
        f.write(f"quantize  : int16 cm (nodata={NODATA_I16}, error <= 0.005 m)\n")
        f.write(f"output    : {OUT_BIN} ({size:,} bytes)\n\n")
        f.write("verification:\n")
        f.write(f"  max downsample interp error (300 random pts): "
                f"{worst[0]:.4f} m\n")
        f.write(f"  max roundtrip error vs full grid: {worst_rt:.4f} m\n")
        f.write(f"  (display is 1 m resolution → error budget is ample)\n\n")
        f.write("landmark geoid heights (full-grid bilinear, m):\n")
        for name, lon, lat in LANDMARKS:
            v = bilinear(full, DX_FULL, DY_FULL, lon, lat)
            vs = bilinear(ds, dx_ds, dy_ds, lon, lat)
            f.write(f"  {name:20s} lon={lon:9.4f} lat={lat:8.4f} "
                    f"N={v:+7.2f}  downsampled={vs:+7.2f}\n")
        f.write("\nlicense note:\n")
        f.write("  測量成果 (基本測量)。研究・調査目的は出典明示のみで利用可\n")
        f.write("  (地理院コンテンツ利用規約)。アプリを公開配布する場合は\n")
        f.write("  測量法第29条・第30条の申請が必要 →\n")
        f.write("  https://www.gsi.go.jp/buturisokuchi/grageo_geoidprocedure.html\n")
    print(f"report: {REPORT}")


if __name__ == "__main__":
    main()
