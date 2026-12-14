#!/usr/bin/env python3
"""PoC: 香川県 N03 GeoJSON からの point-in-polygon 市町村判定テスト

機能:
  1. 名所テスト (既知座標 → 期待市町村)
  2. 往復テスト (各市町村の内部点をサンプリングして全球検索で自己一致)
  3. 既知データ欠損のパッチ表による補完 (Nominatim/OSM で実地確認済み)
  4. 海上点テスト (None のままになること)
  5. パフォーマンステスト

使い方: python3 tools/poc_kagawa_lookup.py [geojsonパス]
"""
import json
import os
import random
import sys
import time

DEFAULT_GEOJSON = "data/raw/N03-20260101_37_GML/N03-20260101_37.geojson"

# (lon, lat, 期待コード, ラベル)
LANDMARKS = [
    (134.0431, 34.3499, "37201", "高松駅附近"),
    (133.8002, 34.2862, "37202", "丸亀城 (Wikipedia座標)"),
    (134.0466, 34.3379, "37201", "栗林公園附近"),
    (133.9958, 34.4606, "37364", "直島・宮島浦附近"),
]

# N03 2024-2026年版の既知欠損 (丸亀市北部中心部)。
# Nominatim/OSM で該当地点は丸亀市所属を確認済み (2026-12-14 調査)。
# 自動検出 (フラッドフィル) は欠損帯が西側 (多度津町方面) の欠損と海に
# 连通しており分離不能なため、手動パッチ表使用的。
KNOWN_GAPS = [
    # (min_lon, min_lat, max_lon, max_lat, code, note)
    (133.72, 34.295, 133.83, 34.375, "37202", "丸亀市北部中心部の欠損 (2024-2026年版共通)"),
]

# (lon, lat, ラベル) — PIPもパッチも None のままになること
SEA_POINTS = [
    (134.10, 34.60, "小豆島北の瀬戸内海"),
    (134.35, 34.55, "小豆島東北方の瀬戸内海"),
]


def point_in_ring(lon, lat, ring):
    inside = False
    for i in range(len(ring) - 1):
        x1, y1 = ring[i]
        x2, y2 = ring[i + 1]
        if (y1 > lat) != (y2 > lat):
            x_cross = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
            if lon < x_cross:
                inside = not inside
    return inside


def point_in_polygon(lon, lat, geom):
    t = geom["type"]
    polys = [geom["coordinates"]] if t == "Polygon" else geom["coordinates"] if t == "MultiPolygon" else []
    for poly in polys:
        if point_in_ring(lon, lat, poly[0]):
            if not any(point_in_ring(lon, lat, hole) for hole in poly[1:]):
                return True
    return False


def rings_of(ft):
    g = ft["geometry"]
    if g["type"] == "Polygon":
        return g["coordinates"]
    return [poly for mp in g["coordinates"] for poly in mp]


class MunicipalityIndex:
    def __init__(self, geojson):
        self.by_code = {}
        self.entries = []
        for ft in geojson["features"]:
            code = ft["properties"]["N03_007"]
            entry = self.by_code.setdefault(
                code, {"name": ft["properties"]["N03_004"], "features": []})
            entry["features"].append(ft)
            xs = [p[0] for ring in rings_of(ft) for p in ring]
            ys = [p[1] for ring in rings_of(ft) for p in ring]
            self.entries.append((min(xs), min(ys), max(xs), max(ys), ft))

    def lookup(self, lon, lat):
        """exact PIP。ヒットしなければ None"""
        for minx, miny, maxx, maxy, ft in self.entries:
            if minx <= lon <= maxx and miny <= lat <= maxy:
                if point_in_polygon(lon, lat, ft["geometry"]):
                    return ft["properties"]["N03_007"], ft["properties"]["N03_004"]
        return None, None

    def lookup_patched(self, lon, lat):
        """exact PIP → 既知欠損パッチ → None。 (code, name, exact_flag)"""
        code, name = self.lookup(lon, lat)
        if code:
            return code, name, True
        for minx, miny, maxx, maxy, gcode, _note in KNOWN_GAPS:
            if minx <= lon <= maxx and miny <= lat <= maxy:
                gname = self.by_code.get(gcode, {}).get("name", "?")
                return gcode, gname, False
        return None, None, False


def count_vertices(geojson):
    return sum(len(ring) for ft in geojson["features"] for ring in rings_of(ft))


def roundtrip_test(index, geojson, seed=42):
    rng = random.Random(seed)
    results = {}
    for code in sorted(index.by_code):
        name = index.by_code[code]["name"]
        best, best_area = None, -1.0
        for ft in index.by_code[code]["features"]:
            xs = [p[0] for ring in rings_of(ft) for p in ring]
            ys = [p[1] for ring in rings_of(ft) for p in ring]
            area = (max(xs) - min(xs)) * (max(ys) - min(ys))
            if area > best_area:
                best_area, best = area, (min(xs), min(ys), max(xs), max(ys))
        minx, miny, maxx, maxy = best
        found = tries = 0
        while found < 3 and tries < 2000:
            lon, lat = rng.uniform(minx, maxx), rng.uniform(miny, maxy)
            tries += 1
            if index.lookup(lon, lat)[0] == code:
                found += 1
        results[code] = (name, found >= 3, tries)
    return results


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_GEOJSON
    with open(path) as f:
        geojson = json.load(f)

    size_mb = os.path.getsize(path) / 1024 / 1024
    t0 = time.time()
    index = MunicipalityIndex(geojson)
    build_s = time.time() - t0

    print("=== データ概要 ===")
    print(f"ファイル: {path} ({size_mb:.1f} MB)")
    print(f"feature数: {len(geojson['features'])} / 市町村数: {len(index.by_code)}")
    print(f"総頂点数: {count_vertices(geojson):,}")
    print(f"インデックス構築: {build_s*1000:.0f} ms")

    print("\n=== 名所テスト (exact PIP) ===")
    ok_landmarks = True
    for lon, lat, expected, label in LANDMARKS:
        code, name = index.lookup(lon, lat)
        ok = code == expected
        ok_landmarks &= ok
        print(f"  [{'OK' if ok else 'NG'}] {label}: {code} {name} (期待 {expected})")

    print("\n=== 欠損パッチテスト ===")
    for minx, miny, maxx, maxy, gcode, note in KNOWN_GAPS:
        print(f"  patch: lon {minx}-{maxx}, lat {miny}-{maxy} -> {gcode} {note}")
    gap_points = [
        (133.77, 34.33, "37202"),
        (133.75, 34.31, "37202"),
        (133.79, 34.35, "37202"),
        (133.73, 34.34, "37202"),
        (133.80, 34.36, "37202"),
    ]
    ok_gap = True
    for lon, lat, expected in gap_points:
        pip_code, _ = index.lookup(lon, lat)
        code, name, exact = index.lookup_patched(lon, lat)
        ok = pip_code is None and code == expected and not exact
        ok_gap &= ok
        print(f"  [{'OK' if ok else 'NG'}] ({lon},{lat}): PIP={pip_code}, patched={code} {name} (期待 {expected})")

    print("\n=== 海上テスト (None期待) ===")
    ok_sea = True
    for lon, lat, label in SEA_POINTS:
        pip_code, _ = index.lookup(lon, lat)
        code, _, _ = index.lookup_patched(lon, lat)
        ok = pip_code is None and code is None
        ok_sea &= ok
        print(f"  [{'OK' if ok else 'NG'}] {label} ({lon},{lat}): PIP={pip_code}, patched={code}")

    print("\n=== 往復テスト (各市町村3点一致) ===")
    rt = roundtrip_test(index, geojson)
    for code, (name, ok, tries) in sorted(rt.items()):
        print(f"  [{'OK' if ok else 'NG'}] {code} {name} (試行{tries}回)")
    rt_ok = all(ok for _, ok, _ in rt.values())

    print("\n=== パフォーマンステスト (1万点) ===")
    minx = min(e[0] for e in index.entries); maxx = max(e[2] for e in index.entries)
    miny = min(e[1] for e in index.entries); maxy = max(e[3] for e in index.entries)
    rng = random.Random(0)
    pts = [(rng.uniform(minx, maxx), rng.uniform(miny, maxy)) for _ in range(10000)]
    t0 = time.time()
    hits = sum(1 for lon, lat in pts if index.lookup(lon, lat)[0] is not None)
    dt = time.time() - t0
    print(f"  10,000点 lookup: {dt*1000:.0f} ms ({dt/10000*1000:.3f} ms/点), 陸地ヒット {hits}点")

    print("\n=== 結論 ===")
    print(f"名所: {'PASS' if ok_landmarks else 'FAIL'} / 欠損パッチ: {'PASS' if ok_gap else 'FAIL'}"
          f" / 海上: {'PASS' if ok_sea else 'FAIL'} / 往復: {'PASS' if rt_ok else 'FAIL'}")
    return 0 if (ok_landmarks and ok_gap and ok_sea and rt_ok) else 1


if __name__ == "__main__":
    sys.exit(main())
