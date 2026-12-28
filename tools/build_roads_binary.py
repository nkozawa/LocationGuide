#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
道路データ (OSM) → roads.bin + 検証

モード:
  (デフォルト) 四国: data/raw/shikoku_roads_overpass.json (Overpass PoCキャッシュ)
  --national: 全国: data/raw/japan_roads.geojson (Geofabrik PBF → osmium変換)

全国モードの準備 (data/raw/japan-latest.osm.pbf = Geofabrik 2.4GB が必要):
  osmium tags-filter data/raw/japan-latest.osm.pbf \\
      w/highway=motorway w/highway=trunk w/highway=primary w/highway=secondary \\
      -o data/raw/japan_roads.osm.pbf
  osmium export data/raw/japan_roads.osm.pbf --format=geojson \\
      -o data/raw/japan_roads.geojson
  → ijsonでストリーム読込 (全国way数万件・数百MB JSONをメモリに展開しない)

パイプライン:
  1. 入力読込 (四国=Overpass JSON / 全国=geojsonストリーム)
  2. highway=motorway|trunk|primary|secondary フィルタ
  3. Douglas-Peucker簡素化 (tol=0.0005°≈55m) + 量子化 (1e-5度≈1m, 隣接重複除去)
  4. バイナリ出力 → app/src/main/assets/roads.bin
  5. 検証:
     a. ラウンドトリップ: 香川CSV (kagawa_roads.csv) のway中点 → roads.binマッチ → 同一ref/name
     b. ランドマーク: 名前付き道路 (高速など) の中点 → 名称一致
        (全国モードでは道央〜沖縄の高速名称でカバー範囲を確認)
     c. Nominatim reverse spot check (3点, 1req/s)
     d. 県庁所在地 (情報: 閾値内の最寄道路。全国モードでは47全部道県)
     e. サイズレポート
  6. レポート → tools/output/roads_build_report.txt

バイナリ形式 (リトルエンディアン):
  Header: "ROAD" | u32 version(1) | u32 roadCount | u32 segmentCount | u32 totalVertices
  道路毎: u8 class (0=motorway,1=trunk,2=primary,3=secondary)
          u16 refLen | ref(UTF-8) | u16 nameLen | name(UTF-8)
          u32 vertexCount | vertex × (i32 lonE5, i32 latE5)
  segmentCount = Σ(vertexCount - 1)

使い方: .venv/bin/python tools/build_roads_binary.py [--tol 0.0005] [--refresh]
        .venv/bin/python tools/build_roads_binary.py --national
"""

import argparse
import csv
import math
import os
import struct
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from poc_road_match import (DATA_RAW, KM_LAT, KM_LON, build_shikoku_query,
                            fetch_overpass, nominatim_road)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "tools", "output")
OUT_BIN = os.path.join(ROOT, "app", "src", "main", "assets", "roads.bin")
REPORT = os.path.join(OUT_DIR, "roads_build_report.txt")
CAPITALS_CSV = os.path.join(ROOT, "tools", "reference", "prefectural_capitals.csv")
KAGAWA_CSV = os.path.join(ROOT, "data", "processed", "kagawa_roads.csv")

SHIKOKU_PREFS = ("徳島県", "香川県", "愛媛県", "高知県")
NATIONAL_GEOJSON = os.path.join(DATA_RAW, "japan_roads.geojson")
CLASS_MAP = {"motorway": 0, "trunk": 1, "primary": 2, "secondary": 3}
CLASS_NAMES = {0: "motorway", 1: "trunk", 2: "primary", 3: "secondary"}
QUANT = 100000.0  # 1e-5度
THRESHOLD_KM = 0.12  # マッチング閾値 (簡素化tol≈55m + 余裕)

LANDMARK_TARGETS = [
    "松山自動車道", "高知自動車道", "徳島環状線",
    "国道55号", "国道11号", "桂浜宝永線",
]

# 全国モード用: 北海道〜沖縄をカバーする高速名称 (nameタグが安定した way)
NATIONAL_LANDMARKS = [
    "道央自動車道", "東北自動車道", "東北中央自動車道",
    "中央自動車道", "東名高速道路", "中国自動車道",
    "四国自動車道", "松山自動車道", "九州自動車道", "沖縄自動車道",
]


def iter_national_elements():
    """全国geojsonをijsonでストリーム読込 → Overpass要素形に正規化して返す。

    全国wayは数十万件・JSON数GBになるため、全体をメモリに展開せず1要素ずつ処理する。
    """
    import ijson
    if not os.path.exists(NATIONAL_GEOJSON):
        sys.exit(
            f"missing {NATIONAL_GEOJSON}\n"
            "prepare with (see module docstring):\n"
            "  osmium tags-filter data/raw/japan-latest.osm.pbf "
            "w/highway=motorway w/highway=trunk w/highway=primary "
            "w/highway=secondary -o data/raw/japan_roads.osm.pbf\n"
            "  osmium export data/raw/japan_roads.osm.pbf "
            "--format=geojson -o data/raw/japan_roads.geojson"
        )
    with open(NATIONAL_GEOJSON, "rb") as f:
        # use_float=True: Decimalのままだと float (QUANT等) と混算してTypeErrorになる
        for feat in ijson.items(f, "features.item", use_float=True):
            geom = feat.get("geometry") or {}
            if geom.get("type") != "LineString":
                continue
            coords = geom.get("coordinates") or []
            if len(coords) < 2:
                continue
            yield {
                "tags": feat.get("properties") or {},
                "geometry": [{"lon": c[0], "lat": c[1]} for c in coords],
            }


def quantize_line(coords):
    """[(lon,lat),...] → 重複除去済み [lonE5, latE5, ...] (build_national_binary と同ルール)"""
    out = []
    prev = None
    for x, y in coords:
        qx = int(round(x * QUANT))
        qy = int(round(y * QUANT))
        if prev is not None and (qx, qy) == prev:
            continue
        out.extend((qx, qy))
        prev = (qx, qy)
    return out if len(out) >= 4 else None  # 2頂点 (1セグメント) 以上


def load_source(refresh):
    cache = os.path.join(DATA_RAW, "shikoku_roads_overpass.json")
    result = fetch_overpass(build_shikoku_query(), cache, refresh)
    return [e for e in result.get("elements", [])
            if e.get("type") == "way" and "geometry" in e]


def build_roads(elements, tol):
    from shapely.geometry import LineString
    roads = []
    stats = {hw: {"ways": 0, "raw_v": 0, "simp_v": 0} for hw in CLASS_MAP}
    degenerate = 0
    for el in elements:
        tags = el.get("tags", {})
        hw = tags.get("highway")
        if hw not in CLASS_MAP:
            continue
        nodes = [(g["lon"], g["lat"]) for g in el["geometry"]
                 if "lon" in g and "lat" in g]
        if len(nodes) < 2:
            continue
        st = stats[hw]
        st["ways"] += 1
        st["raw_v"] += len(nodes)
        try:
            coords = list(LineString(nodes).simplify(tol).coords)
        except Exception:
            coords = nodes
        q = quantize_line(coords)
        if q is None:
            degenerate += 1
            continue
        st["simp_v"] += len(q) // 2
        roads.append({
            "class": CLASS_MAP[hw],
            "ref": tags.get("ref") or "",
            "name": tags.get("name") or "",
            "pts": q,
            "n": len(q) // 2,
        })
    return roads, stats, degenerate


def write_binary(roads, path):
    segment_count = sum(r["n"] - 1 for r in roads)
    total_vertices = sum(r["n"] for r in roads)
    out = bytearray()
    out += struct.pack("<4sIIII", b"ROAD", 1, len(roads), segment_count, total_vertices)
    for r in roads:
        ref = r["ref"].encode("utf-8")
        name = r["name"].encode("utf-8")
        out += struct.pack("<B", r["class"])
        out += struct.pack("<H", len(ref)) + ref
        out += struct.pack("<H", len(name)) + name
        out += struct.pack("<I", r["n"])
        out += struct.pack("<" + "i" * (r["n"] * 2), *r["pts"])
    with open(path, "wb") as f:
        f.write(bytes(out))
    return segment_count, total_vertices


def parse_binary(path):
    """検証用パーサ (RoadMatcher.kt と同じレイアウトを読む)"""
    with open(path, "rb") as f:
        data = f.read()
    off = 0
    magic, version, road_count, seg_count, total_v = struct.unpack_from("<4sIIII", data, off)
    off += 20
    assert magic == b"ROAD" and version == 1, "invalid header"
    roads = []
    seg_sum = 0
    for _ in range(road_count):
        cls = data[off]
        off += 1
        (ref_len,) = struct.unpack_from("<H", data, off)
        off += 2
        ref = data[off:off + ref_len].decode("utf-8")
        off += ref_len
        (name_len,) = struct.unpack_from("<H", data, off)
        off += 2
        name = data[off:off + name_len].decode("utf-8")
        off += name_len
        (nv,) = struct.unpack_from("<I", data, off)
        off += 4
        pts = struct.unpack_from("<" + "i" * (nv * 2), data, off)
        off += nv * 8
        seg_sum += nv - 1
        lons = pts[0::2]
        lats = pts[1::2]
        roads.append({
            "class": cls, "ref": ref, "name": name, "pts": pts, "n": nv,
            "bbox": (min(lons) / QUANT, min(lats) / QUANT,
                     max(lons) / QUANT, max(lats) / QUANT),
        })
    assert off == len(data), f"parse offset {off} != file size {len(data)}"
    assert seg_sum == seg_count, f"segment count mismatch {seg_sum} != {seg_count}"
    return roads


def match_point(roads, lon, lat, threshold_km=THRESHOLD_KM):
    """ roads.bin 相当データに対する点-線分距離マッチ (RoadMatcher.kt と同方式) """
    dlat = threshold_km / KM_LAT
    dlon = threshold_km / (KM_LON * math.cos(math.radians(lat)))
    coslat = math.cos(math.radians(lat))
    best = None
    best_d = float("inf")
    for r in roads:
        b = r["bbox"]
        if lon < b[0] - dlon or lon > b[2] + dlon:
            continue
        if lat < b[1] - dlat or lat > b[3] + dlat:
            continue
        pts = r["pts"]
        for i in range(r["n"] - 1):
            ax = (pts[2 * i] / QUANT - lon) * KM_LON * coslat
            ay = (pts[2 * i + 1] / QUANT - lat) * KM_LAT
            bx = (pts[2 * i + 2] / QUANT - lon) * KM_LON * coslat
            by = (pts[2 * i + 3] / QUANT - lat) * KM_LAT
            dx, dy = bx - ax, by - ay
            if dx == 0.0 and dy == 0.0:
                d = math.hypot(ax, ay)
            else:
                t = max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
                d = math.hypot(ax + t * dx, ay + t * dy)
            if d < best_d:
                best_d = d
                best = r
    if best is None or best_d > threshold_km:
        return None
    return (best, best_d)


def same_road(matched, src_ref, src_name):
    """別way由来でも同一道路ならPASS (name優先, なければref)"""
    if src_name and matched["name"]:
        return matched["name"] == src_name
    if src_ref and matched["ref"]:
        return matched["ref"] == src_ref
    return False


def roundtrip_test(roads, sample_per_class=15):
    by_class = defaultdict(list)
    with open(KAGAWA_CSV, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            by_class[row["highway"]].append(row)
    n_pass = n_fail = 0
    fails = []
    for hw, rs in by_class.items():
        rs_sorted = sorted(rs, key=lambda r: -float(r["length_km"]))
        for row in rs_sorted[:sample_per_class]:
            pts = [tuple(map(float, p.split(","))) for p in row["geom"].split(";")]
            lon, lat = pts[len(pts) // 2]
            res = match_point(roads, lon, lat)
            if res is not None and same_road(res[0], row["ref"], row["name"]):
                n_pass += 1
            else:
                n_fail += 1
                if res is not None:
                    why = (f"matched ref={res[0]['ref']!r} name={res[0]['name']!r} "
                           f"d={res[1] * 1000:.0f}m")
                else:
                    why = "match=None"
                fails.append((hw, row["id"], row["ref"], row["name"], why))
    return n_pass, n_fail, fails


def landmark_test(elements, roads, targets=None):
    targets = targets or LANDMARK_TARGETS
    best = {}
    for el in elements:
        tags = el.get("tags", {})
        nm = tags.get("name")
        if nm in targets:
            geom = el.get("geometry", [])
            if len(geom) >= 2 and (nm not in best or len(geom) > len(best[nm])):
                best[nm] = geom
    results = []
    for nm in targets:
        geom = best.get(nm)
        if geom is None:
            results.append((nm, "SKIP (データ未検出)", None))
            continue
        g = geom[len(geom) // 2]
        res = match_point(roads, g["lon"], g["lat"])
        if res is not None and res[0]["name"] == nm:
            results.append((nm, f"PASS (d={res[1] * 1000:.0f}m)", (g["lon"], g["lat"])))
        elif res is not None:
            results.append((nm, f"FAIL (got {res[0]['name']!r})", (g["lon"], g["lat"])))
        else:
            results.append((nm, "FAIL (match=None)", (g["lon"], g["lat"])))
    return results


def capital_test(roads, prefs=SHIKOKU_PREFS):
    out = []
    with open(CAPITALS_CSV, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if prefs is not None and row["nam_ja"] not in prefs:
                continue
            lat = float(row["lat"])
            lon = float(row["lon"])
            res = match_point(roads, lon, lat, threshold_km=0.3)
            if res is None:
                out.append((row["nam_ja"], "300m以内の道路なし"))
            else:
                m, d = res
                label = m["name"] or m["ref"] or f"class{m['class']}"
                out.append((row["nam_ja"], f"{label} ({d * 1000:.0f}m)"))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tol", type=float, default=0.0005)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--national", action="store_true",
                    help="全国モード: data/raw/japan_roads.geojson (osmium変換) を使う")
    args = ap.parse_args()

    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(OUT_BIN), exist_ok=True)
    lines = []

    def report(msg=""):
        print(msg, flush=True)
        lines.append(msg)

    national = args.national
    targets = NATIONAL_LANDMARKS if national else LANDMARK_TARGETS
    report("=" * 70)
    report(f"roads.bin ビルド ({'全国' if national else '四国'}, tol={args.tol}°, "
           f"閾値{THRESHOLD_KM * 1000:.0f}m)")
    report("=" * 70)

    if national:
        elements_factory = iter_national_elements
        input_note = "japan_roads.geojson (ijsonストリーム)"
    else:
        elements = load_source(args.refresh)
        elements_factory = lambda: iter(elements)
        input_note = f"shikoku_roads_overpass.json ({len(elements)} ways)"
    report(f"\n## 入力: {input_note}")

    roads, stats, degenerate = build_roads(elements_factory(), args.tol)
    for hw in ("motorway", "trunk", "primary", "secondary"):
        st = stats[hw]
        report(f"  {hw:10s}: {st['ways']:5d} way / 頂点 {st['raw_v']}→{st['simp_v']} "
               f"({100 * (1 - st['simp_v'] / st['raw_v']):.0f}%減)" if st["raw_v"] else f"  {hw}: 0")
    report(f"  退化way (頂点<2): {degenerate}")

    seg_count, total_v = write_binary(roads, OUT_BIN)
    size_mb = os.path.getsize(OUT_BIN) / 1e6
    report(f"\n## 出力: {OUT_BIN}")
    report(f"  roads {len(roads)} / segments {seg_count} / vertices {total_v} / {size_mb:.2f} MB")

    parsed = parse_binary(OUT_BIN)
    report(f"  パース往復OK (roads {len(parsed)})")

    report("\n## 検証a) ラウンドトリップ (香川CSV way中点 → roads.binマッチ)")
    n_pass, n_fail, fails = roundtrip_test(parsed)
    total = n_pass + n_fail
    report(f"  PASS {n_pass}/{total} / FAIL {n_fail}")
    for hw, wid, ref, name, why in fails[:10]:
        report(f"    FAIL: {hw} way{wid} ref={ref!r} name={name!r} → {why}")

    report("\n## 検証b) ランドマーク (名前付き道路の中点)")
    lm_results = landmark_test(elements_factory(), parsed, targets=targets)
    for nm, status, _pt in lm_results:
        report(f"  {nm}: {status}")

    report("\n## 検証c) Nominatim spot check (ランドマーク地点3件)")
    spot_points = [(nm, pt) for nm, status, pt in lm_results
                   if status.startswith("PASS") and pt is not None][:3]
    for nm, (lon, lat) in spot_points:
        time.sleep(1.2)
        road_name = nominatim_road(lat, lon)
        ok = road_name and not road_name.startswith("<error") and nm in road_name
        report(f"  {nm} @({lat:.5f},{lon:.5f}): nominatim={road_name!r} "
               f"{'PASS' if ok else 'CHECK'}")

    report("\n## 検証d) 県庁所在地 (情報: 300m以内の最寄道路)")
    for pref, info in capital_test(parsed, prefs=None if national else SHIKOKU_PREFS):
        report(f"  {pref}: {info}")

    report("\n## 結論")
    report(f"  roads.bin: {size_mb:.2f} MB / {len(roads)} roads / {seg_count} segments")
    report(f"  ラウンドトリップ: {n_pass}/{total} PASS")
    lm_pass = sum(1 for _, s, _ in lm_results if s.startswith("PASS"))
    report(f"  ランドマーク: {lm_pass}/{len(lm_results)} PASS")
    report("  → Android: RoadMatcher.kt がこの形式を読み、ヒステリシス付きマッチングで道路名表示")

    with open(REPORT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"\nレポート保存: {REPORT}")


if __name__ == "__main__":
    main()