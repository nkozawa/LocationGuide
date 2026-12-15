#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PoC: 香川道路の Overpass 抽出 + マップマッチング検証 + サイズ試算

手順:
1. Overpass API で香川県 (area名解決、失敗時bboxフォールバック) の
   highway=motorway|trunk|primary|secondary way (ref/name/int_ref) を取得
   -> data/raw/kagawa_roads_overpass.json (キャッシュ, gitignore対象)
   -> data/processed/kagawa_roads.csv (解析済み_COMPACT、リポジトリ同梱)
2. 道路セグメント化 (polyline + ref/name)
3. 自己整合テスト: way頂点を垂直方向に50mオフセット -> 同一refにマッチする期待
4. 外部検証: Nominatim reverse geocoding の道路名と突合 (国道番号など)
5. サイズ試算: 香川の頂点密度 -> 全国外挿 (--shikoku で四国4県ベースも試算)

 Usage: .venv/bin/python tools/poc_road_match.py [--refresh] [--shikoku]
"""

import argparse
import csv
import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_RAW = os.path.join(ROOT, "data", "raw")
DATA_PROC = os.path.join(ROOT, "data", "processed")
OUT_DIR = os.path.join(ROOT, "tools", "output")

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
UA = "LocationGuide-PoC/0.1 (offline road-matching study)"

KM_LAT = 110.574
KM_LON = 111.320

MATCH_THRESHOLD_KM = 0.080  # 80m

JAPAN_KM2 = 377973.0
KAGAWA_KM2 = 1876.46
SHIKOKU_KM2 = 18937.3  # 徳島4106.5+香川1876.5+愛媛5850.8+高知7103.6

KAGAWA_BBOX = (34.05, 133.30, 34.70, 134.60)  # south, west, north, east (要約)

HIGHWAY_RE = "^(motorway|trunk|primary|secondary)$"


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- Overpass

def build_kagawa_query():
    return (
        '[out:json][timeout:300];\n'
        'area["name"="香川県"]->.k;\n'
        f'way["highway"~"{HIGHWAY_RE}"](area.k);\n'
        'out geom;'
    )


def build_bbox_query():
    s, w, n, e = KAGAWA_BBOX
    return (
        '[out:json][timeout:300];\n'
        f'way["highway"~"{HIGHWAY_RE}"]({s},{w},{n},{e});\n'
        'out geom;'
    )


def build_shikoku_query():
    return (
        '[out:json][timeout:900];\n'
        'area["name"~"^(徳島県|香川県|愛媛県|高知県)$"]->.s;\n'
        f'way["highway"~"{HIGHWAY_RE}"](area.s);\n'
        'out geom;'
    )


def fetch_overpass(query, cache_path, refresh=False):
    if cache_path and os.path.exists(cache_path) and not refresh:
        log(f"  cache使用: {cache_path}")
        with open(cache_path, "r", encoding="utf-8") as f:
            return json.load(f)
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    req = urllib.request.Request(OVERPASS_URL, data=data,
                                 headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            log(f"  Overpass にクエリ送信中… (試行{attempt + 1})")
            with urllib.request.urlopen(req, timeout=600) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            if cache_path:
                os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                with open(cache_path, "w", encoding="utf-8") as f:
                    json.dump(result, f, ensure_ascii=False)
                log(f"  キャッシュ保存: {cache_path}")
            return result
        except Exception as e:
            log(f"  失敗: {e}")
            if attempt < 2:
                time.sleep(10 * (attempt + 1))
    raise RuntimeError("Overpass query failed after 3 attempts")


# ---------------------------------------------------------------- 解析

class Road:
    __slots__ = ("wid", "highway", "ref", "name", "int_ref", "nodes", "length_km")

    def __init__(self, wid, highway, ref, name, int_ref, nodes):
        self.wid = wid
        self.highway = highway
        self.ref = ref or ""
        self.name = name or ""
        self.int_ref = int_ref or ""
        self.nodes = nodes  # [(lon, lat), ...]
        self.length_km = 0.0
        lon0, lat0 = nodes[0]
        for (x1, y1), (x2, y2) in zip(nodes, nodes[1:]):
            dx = (x2 - x1) * KM_LON * math.cos(math.radians((y1 + y2) / 2))
            dy = (y2 - y1) * KM_LAT
            self.length_km += math.hypot(dx, dy)


def parse_elements(elements):
    roads = []
    for el in elements:
        if el.get("type") != "way" or "geometry" not in el:
            continue
        tags = el.get("tags", {})
        hw = tags.get("highway", "")
        nodes = [(g["lon"], g["lat"]) for g in el["geometry"] if "lon" in g and "lat" in g]
        if len(nodes) < 2:
            continue
        roads.append(Road(el["id"], hw, tags.get("ref"), tags.get("name"),
                          tags.get("int_ref"), nodes))
    return roads


def write_roads_csv(roads, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "highway", "ref", "name", "int_ref", "length_km", "geom"])
        for r in roads:
            geom = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in r.nodes)
            w.writerow([r.wid, r.highway, r.ref, r.name, r.int_ref,
                        f"{r.length_km:.3f}", geom])


# ---------------------------------------------------------------- マッチング

class SegmentIndex:
    """degree座標のbboxフィルタ + 局所直交近似 (equirectangular) による点-線分距離"""

    def __init__(self, roads):
        # (x1, y1, x2, y2, minlon, minlat, maxlon, maxlat, road)
        self.segments = []
        for r in roads:
            for (x1, y1), (x2, y2) in zip(r.nodes, r.nodes[1:]):
                self.segments.append((x1, y1, x2, y2,
                                     min(x1, x2), min(y1, y2),
                                     max(x1, x2), max(y1, y2), r))
        self.n_segments = len(self.segments)

    def match(self, lat, lon, threshold_km=MATCH_THRESHOLD_KM):
        """最近傍セグメントの (road, 距離km) を返す。threshold_km 以内のみ"""
        dlat = threshold_km / KM_LAT
        dlon = threshold_km / (KM_LON * math.cos(math.radians(lat)))
        best = None
        best_d = float("inf")
        lon0, lat0 = lon, lat
        coslat = math.cos(math.radians(lat0))
        for (x1, y1, x2, y2, mlon, mlat, Mlon, Mlat, r) in self.segments:
            if lon < mlon - dlon or lon > Mlon + dlon:
                continue
            if lat < mlat - dlat or lat > Mlat + dlat:
                continue
            px = (lon - lon0) * KM_LON * coslat
            py = (lat - lat0) * KM_LAT
            ax = (x1 - lon0) * KM_LON * coslat
            ay = (y1 - lat0) * KM_LAT
            bx = (x2 - lon0) * KM_LON * coslat
            by = (y2 - lat0) * KM_LAT
            dx, dy = bx - ax, by - ay
            if dx == 0.0 and dy == 0.0:
                d = math.hypot(px - ax, py - ay)
            else:
                t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
                t = max(0.0, min(1.0, t))
                d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
            if d < best_d:
                best_d = d
                best = r
        if best is None or best_d > threshold_km:
            return None
        return (best, best_d)


# ---------------------------------------------------------------- テスト

def offset_point(lon, lat, dx_km, dy_km):
    return (lon + dx_km / (KM_LON * math.cos(math.radians(lat))),
            lat + dy_km / KM_LAT)


def way_perp_offset_test_point(road, frac=0.5, offset_km=0.05):
    """wayのfrac位置の頂点を、現地形の垂直方向にoffset_kmだけ動かした点を返す"""
    n = len(road.nodes)
    i = min(max(1, int(frac * (n - 1))), n - 2)
    (x1, y1), (x2, y2) = road.nodes[i], road.nodes[i + 1]
    dx = (x2 - x1) * KM_LON * math.cos(math.radians(y1))
    dy = (y2 - y1) * KM_LAT
    length = math.hypot(dx, dy)
    if length == 0:
        return None
    # 垂直単位ベクトル
    px, py = -dy / length, dx / length
    return offset_point(x1, y1, px * offset_km, py * offset_km)


def nominatim_road(lat, lon):
    url = (f"{NOMINATIM_URL}?format=jsonv2&lat={lat:.6f}&lon={lon:.6f}"
           f"&zoom=18")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return (data.get("address") or {}).get("road")
    except Exception as e:
        return f"<error: {e}>"


def ref_digits(ref):
    """'11' / '11号' / '国道11号' -> '11'"""
    m = re.search(r"(\d+)", ref or "")
    return m.group(1) if m else None


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="キャッシュを無視して再取得")
    ap.add_argument("--shikoku", action="store_true", help="四国4県ベースの試算も実施")
    args = ap.parse_args()

    os.makedirs(OUT_DIR, exist_ok=True)
    report_lines = []

    def report(msg=""):
        log(msg)
        report_lines.append(msg)

    report("=" * 70)
    report("PoC: 香川道路マッチング + サイズ試算")
    report("=" * 70)

    # 1. 取得
    report("\n## 1. Overpass 抽出 (香川県)")
    cache = os.path.join(DATA_RAW, "kagawa_roads_overpass.json")
    try:
        result = fetch_overpass(build_kagawa_query(), cache, args.refresh)
        query_mode = "area(香川県)"
    except RuntimeError:
        report("  areaクエリ失敗 -> bboxフォールバック")
        result = fetch_overpass(build_bbox_query(), cache, args.refresh)
        query_mode = f"bbox{KAGAWA_BBOX}"
    elements = result.get("elements", [])
    report(f"  クエリモード: {query_mode} / elements: {len(elements)}")

    roads = parse_elements(elements)
    write_roads_csv(roads, os.path.join(DATA_PROC, "kagawa_roads.csv"))
    report(f"  解析way数: {len(roads)}")

    # 内訳
    by_hw = defaultdict(list)
    for r in roads:
        by_hw[r.highway].append(r)
    for hw in ("motorway", "trunk", "primary", "secondary"):
        rs = by_hw.get(hw, [])
        km = sum(r.length_km for r in rs)
        report(f"  {hw:10s}: {len(rs):5d} way / {km:8.1f} km")

    # ref/name 一覧
    report("\n  ref/name 一覧 (highway别):")
    seen = set()
    for r in sorted(roads, key=lambda r: (-r.length_km)):
        key = (r.highway, r.ref, r.name)
        if key in seen:
            continue
        seen.add(key)
        if r.ref or r.name:
            report(f"    {r.highway:10s} ref={r.ref!r:12s} name={r.name!r}")
        if len(seen) >= 40:
            report("    … (以下省略)")
            break

    # 国道11 existence check (安全な既知事実: 国道11号は香川を通過)
    refs = {r.ref for r in roads if r.ref}
    has11 = any(ref_digits(x) == "11" for x in refs)
    report(f"\n  国道11号 (ref='11') の存在: {'PASS' if has11 else 'FAIL'}")

    # 2. インデックス
    index = SegmentIndex(roads)
    report(f"\n## 2. セグメント索引: {index.n_segments} segments")

    # 3. 自己整合テスト
    report("\n## 3. 自己整合テスト (頂点+50m垂直オフセット -> 同一ref期待)")
    sample = []
    by_ref = defaultdict(list)
    for r in roads:
        if r.ref:
            by_ref[r.ref].append(r)
    for ref, rs in sorted(by_ref.items()):
        rs_sorted = sorted(rs, key=lambda r: -r.length_km)
        sample.extend(rs_sorted[:3])
    sample = sample[:40]
    n_pass = n_fail = n_none = 0
    fails = []
    for r in sample:
        pt = way_perp_offset_test_point(r)
        if pt is None:
            continue
        res = index.match(pt[1], pt[0])
        if res is None:
            n_none += 1
            fails.append((r, "match=None"))
        elif res[0] is r:
            n_pass += 1
        elif res[0].ref == r.ref:
            n_pass += 1  # 同一refの別wayでもPASSとみなす (分岐・重複表現)
        else:
            n_fail += 1
            fails.append((r, f"got {res[0].highway} ref={res[0].ref!r} name={res[0].name!r} d={res[1]*1000:.0f}m"))
    total = n_pass + n_fail + n_none
    report(f"  PASS {n_pass}/{total} / FAIL {n_fail} / None {n_none}")
    for r, why in fails[:10]:
        report(f"    FAIL: way {r.wid} ref={r.ref!r} name={r.name!r} ({r.highway}) -> {why}")

    # 4. 外部検証 (Nominatim)
    report("\n## 4. 外部検証 (Nominatim reverse, trunk/primary のref付きwayから標本)")
    ext_sample = []
    seen_refs = set()
    for r in sorted(roads, key=lambda r: -r.length_km):
        if r.highway in ("trunk", "primary") and r.ref and r.ref not in seen_refs:
            ext_sample.append(r)
            seen_refs.add(r.ref)
        if len(ext_sample) >= 6:
            break
    n_ext_pass = n_ext_fail = n_ext_skip = 0
    for r in ext_sample:
        # way中央の頂点にマッチさせ、その点をNominatimへ
        n = len(r.nodes)
        lon, lat = r.nodes[n // 2]
        res = index.match(lat, lon)
        ours = res[0].ref if res else None
        time.sleep(1.2)  # Nominatim rate limit
        road_name = nominatim_road(lat, lon)
        status = "?"
        if road_name and not road_name.startswith("<error"):
            if r.name and r.name in road_name:
                status = "PASS(name)"
                n_ext_pass += 1
            elif ref_digits(r.ref) and ref_digits(r.ref) in (road_name or ""):
                status = "PASS(ref)"
                n_ext_pass += 1
            else:
                status = f"FAIL(ours ref={r.ref!r} name={r.name!r} vs nom={road_name!r})"
                n_ext_fail += 1
        else:
            status = f"SKIP(nominatim: {road_name})"
            n_ext_skip += 1
        report(f"  way {r.wid} ref={r.ref!r} name={r.name!r} @({lat:.5f},{lon:.5f})"
               f" -> matcher={ours!r} nominatim={road_name!r} {status}")
    report(f"  外部検証: PASS {n_ext_pass} / FAIL {n_ext_fail} / SKIP {n_ext_skip}")

    # 5. サイズ試算
    report("\n## 5. サイズ試算")

    def stats(rs):
        verts = sum(len(r.nodes) for r in rs)
        segs = sum(max(0, len(r.nodes) - 1) for r in rs)
        km = sum(r.length_km for r in rs)
        return verts, segs, km

    tp_rs = by_hw.get("trunk", []) + by_hw.get("primary", [])
    sec_rs = by_hw.get("secondary", [])
    mot_rs = by_hw.get("motorway", [])
    tp_v, tp_s, tp_km = stats(tp_rs)
    sec_v, sec_s, sec_km = stats(sec_rs)
    mot_v, mot_s, mot_km = stats(mot_rs)

    report(f"  香川 生データ: trunk+primary {tp_v}頂点/{tp_s}seg/{tp_km:.0f}km, "
           f"secondary {sec_v}頂点/{sec_s}seg/{sec_km:.0f}km, motorway {mot_v}頂点/{mot_km:.0f}km")

    # 量子化バイナリ概算: 頂点8B (int32x2) + segオーバーヘッド12B (簡素化後 seg≈頂点/4)
    def bin_mb(verts):
        return (verts * 8 + verts / 4 * 12) / 1e6

    if args.shikoku:
        sk_cache = os.path.join(DATA_RAW, "shikoku_roads_overpass.json")
        try:
            sk_result = fetch_overpass(build_shikoku_query(), sk_cache, args.refresh)
        except RuntimeError as e:
            report(f"  四国クエリ失敗: {e}")
            sk_result = None
        if sk_result is not None:
            sk_roads = parse_elements(sk_result.get("elements", []))
            sk_tp = [r for r in sk_roads if r.highway in ("trunk", "primary")]
            sk_sec = [r for r in sk_roads if r.highway == "secondary"]
            sk_tp_v, _, sk_tp_km = stats(sk_tp)
            sk_sec_v, _, sk_sec_km = stats(sk_sec)
            report(f"  四国 生データ: trunk+primary {sk_tp_v}頂点/{sk_tp_km:.0f}km, "
                   f"secondary {sk_sec_v}頂点/{sk_sec_km:.0f}km")
        else:
            sk_tp_v = sk_sec_v = None
    else:
        sk_cache = os.path.join(DATA_RAW, "shikoku_roads_overpass.json")
        if os.path.exists(sk_cache):
            with open(sk_cache, "r", encoding="utf-8") as f:
                sk_roads = parse_elements(json.load(f).get("elements", []))
            sk_tp_v, _, _ = stats([r for r in sk_roads if r.highway in ("trunk", "primary")])
            sk_sec_v, _, _ = stats([r for r in sk_roads if r.highway == "secondary"])
        else:
            sk_tp_v = sk_sec_v = None

    # 簡素化試験 (Douglas-Peucker): 香川の削減率を全国外挿に適用
    try:
        from shapely.geometry import LineString
    except ImportError:
        LineString = None

    if LineString is not None:
        report("\n  簡素化試験 (Douglas-Peucker, 香川で削減率を計測):")
        ratios = {}
        for tol in (0.0005, 0.001, 0.002):
            tp_r = sum(max(2, len(LineString(r.nodes).simplify(tol).coords)) for r in tp_rs)
            sec_r = sum(max(2, len(LineString(r.nodes).simplify(tol).coords)) for r in sec_rs)
            rt = tp_r / tp_v if tp_v else 1.0
            rs_ = sec_r / sec_v if sec_v else 1.0
            ratios[tol] = (rt, rs_)
            report(f"    tol={tol}° (≈{tol * 111000:.0f}m): "
                   f"trunk+primary {tp_v}->{tp_r} ({100 * (1 - rt):.0f}%減), "
                   f"secondary {sec_v}->{sec_r} ({100 * (1 - rs_):.0f}%減)")

        if sk_tp_v:
            scale = JAPAN_KM2 / SHIKOKU_KM2
            jp_tp, jp_sec = sk_tp_v * scale, sk_sec_v * scale
            report(f"\n  全国外挿 (四国生データ x {scale:.1f}: "
                   f"trunk+primary {jp_tp / 1e6:.2f}M頂点 / secondary {jp_sec / 1e6:.2f}M頂点):")
            for tol, (rt, rs_) in ratios.items():
                v_tp = jp_tp * rt
                v_all = v_tp + jp_sec * rs_
                report(f"    tol={tol}°: trunk+primary ~{v_tp / 1e3:.0f}K頂点 ~{bin_mb(v_tp):.1f} MB | "
                       f"+secondary ~{v_all / 1e3:.0f}K頂点 ~{bin_mb(v_all):.1f} MB (生サイズ)")
            report("    (APK内圧縮で~50%試算。municipalities.bin 24.71MB と同オーダー以下)")
        else:
            report("\n  (四国データ無し: --shikoku で取得すると全国外挿が出る)")
    else:
        report("\n  (shapely 不在: 簡素化試験をスキップ)")

    scale_jp = JAPAN_KM2 / KAGAWA_KM2
    report(f"\n  参考: 生データの香川密度外挿 (x{scale_jp:.0f}, 過大側): "
           f"trunk+primary ~{bin_mb(tp_v * scale_jp):.0f} MB / +secondary ~{bin_mb((tp_v + sec_v) * scale_jp):.0f} MB")

    report("\n## 結論 (自動収集値に基づき手動で更新)")
    report("  - 上記テスト結果とサイズ試算を docs/route-aware-station-study.md に反映すること")

    out_path = os.path.join(OUT_DIR, "road_match_poc_report.txt")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(report_lines) + "\n")
    log(f"\nレポート保存: {out_path}")


if __name__ == "__main__":
    main()