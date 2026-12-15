#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
道の駅データのエクスポート: data/processed/michinoeki_clean.csv
  -> app/src/main/assets/michinoeki.csv (name,lon,lat)

処理:
- 日本域フィルタ (lon 122-146, lat 20-46)
- 座標ベース重複排除 2段:
  1. 小数4桁丸め (≈11m) のキー一致
  2. 50m proximity merge (宇多津ペア等の丸め境界をまたぐ同一駅対策。
     実際の別駅が50m以内にある例は想定されない)
  どちらも長い名称を優先
- 名称内のカンマを「、」に置換 (アプリ側は素の split(",") で読むため)
- 名称順でソートして決定論的な出力

Usage: .venv/bin/python tools/export_michinoeki_assets.py
"""

import csv
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "data", "processed", "michinoeki_clean.csv")
DST = os.path.join(ROOT, "app", "src", "main", "assets", "michinoeki.csv")

LON_MIN, LON_MAX = 122.0, 146.0
LAT_MIN, LAT_MAX = 20.0, 46.0


def main():
    rows = []
    skipped = 0
    with open(SRC, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                lon = float(r["lon"])
                lat = float(r["lat"])
            except (TypeError, ValueError):
                skipped += 1
                continue
            if not (LON_MIN <= lon <= LON_MAX and LAT_MIN <= lat <= LAT_MAX):
                skipped += 1
                continue
            name = (r.get("name") or "").strip().replace(",", "、")
            if not name:
                skipped += 1
                continue
            rows.append((name, lon, lat))

    # 段1: 小数4桁丸めキーで重複排除 (長い名称を優先)
    best = {}
    dups = []
    for name, lon, lat in rows:
        key = (round(lon, 4), round(lat, 4))
        if key in best:
            dups.append((best[key], name, lon, lat))
            if len(name) > len(best[key]):
                best[key] = name
        else:
            best[key] = name

    # 段2: ~50m proximity merge (丸め境界をまたぐ同一駅、例: 宇多津ペア ~4.5m)
    merged = []  # [lon, lat, name]
    for (lon, lat), name in ((k, n) for k, n in best.items()):
        hit = None
        for m in merged:
            if abs(m[0] - lon) <= 0.0005 and abs(m[1] - lat) <= 0.0005:
                hit = m
                break
        if hit is None:
            merged.append([lon, lat, name])
        else:
            dups.append((hit[2], name, lon, lat))
            if len(name) > len(hit[2]):
                hit[2] = name

    out = sorted(((n, lon, lat) for lon, lat, n in merged), key=lambda x: x[0])
    os.makedirs(os.path.dirname(DST), exist_ok=True)
    with open(DST, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["name", "lon", "lat"])
        for name, lon, lat in out:
            w.writerow([name, f"{lon:.6f}", f"{lat:.6f}"])

    print(f"入力: {len(rows)} 行 (スキップ {skipped})")
    print(f"重複排除: {len(dups)} 件")
    for kept, dropped, lon, lat in dups:
        print(f"  ({lon:.4f},{lat:.4f}) 残={kept!r} 削={dropped!r}")
    print(f"出力: {len(out)} 駅 -> {DST}")
    print(f"サイズ: {os.path.getsize(DST) / 1024:.1f} KB")

    # 香川の駅数サンプル (sanity check)
    kagawa = [n for n, lon, lat in out if 133.4 <= lon <= 134.5 and 34.1 <= lat <= 34.6]
    print(f"香川域 (bbox概算): {len(kagawa)} 駅")


if __name__ == "__main__":
    main()