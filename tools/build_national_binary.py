#!/usr/bin/env python3
"""N03 全国行政区域 Shapefile → 軽量バイナリ + 検証レポート

パイプライン:
  1. 市町村レベル shp をストリーム読込 → 市町村コードでグループ化
  2. 簡素化 (shapely simplify) + 座標量子化 (1e-5度 ≈ 1m) → 独自バイナリ
  3. 検証:
     a. 県庁所在地 47 点テスト (県コード一致 + 市町村名)
     b. 県別面積チェック (tools/reference/prefecture_areas.csv と比較)
     c. 都道府県ポリゴン内サンプリング → 市町村データ未カバー点をクラスタ検出
        (丸亀市欠損のような「クラスタ化する未カバー点」をデータ不具合として検出)
  4. バイナリ出力 (apps/src/main/assets/municipalities.bin) + パッチ表

バイナリ形式 (リトルエンディアン):
  Header: "MUN1" | uint32 muniCount | uint32 patchCount | uint32 totalVertices
  市町村 (code順):
    int32 code (先頭ゼロ落としてもread側で%05d) | uint16 nameLen | name(UTF-8)
    uint32 polyCount
    polygon毎: uint16 ringCount | ring毎: uint32 vertexCount | vertex×(int32 lonE5, int32 latE5)
  パッチ (後置):
    uint32 count × (int32 minLonE5, minLatE5, maxLonE5, maxLatE5, int32 code)

使い方: python3 tools/build_national_binary.py [--tol 0.0005] [--out ...] [--report ...]
"""
import argparse
import csv
import math
import os
import random
import struct
import sys
import time
from collections import defaultdict

import shapefile
from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.prepared import prep

QUANT = 100000.0  # 1e-5度
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 既知データ欠損パッチ (minLon, minLat, maxLon, maxLat, code)
# 香川県・丸亀市北部中心部: N03 2024-2026全版本で欠落 (2026-12-14 調査,
# Nominatim/OSMで丸亀市所属確認。docs/offline-municipality-study.md 参照)
PATCHES = [
    (133.72, 34.295, 133.83, 34.375, "37202"),
]


def quantize_ring(ring):
    """[(lon,lat),...] → 重複除去済み [lonE5, latE5, ...] int配列"""
    out = []
    prev = None
    for x, y in ring:
        qx = int(round(x * QUANT))
        qy = int(round(y * QUANT))
        if prev is not None and qx == prev[0] and qy == prev[1]:
            continue
        out.append(qx)
        out.append(qy)
        prev = (qx, qy)
    if len(out) < 6:  # 三角以下は捨てる
        return None
    return out


def ring_area_km2(ring):
    """符号付き面積 (deg2) → cos補正付き km2 (絶対値)"""
    s = 0.0
    n = len(ring)
    for i in range(n - 1):
        x1, y1 = ring[i]
        x2, y2 = ring[i + 1]
        s += x1 * y2 - x2 * y1
    lat0 = sum(p[1] for p in ring) / n
    return abs(s) / 2 * 111.32 * math.cos(math.radians(lat0)) * 110.57


class MuniIndex:
    """簡素化済み int座標データでの bboxフィルタ + レイキャスティング"""

    def __init__(self, munis):
        # munis: code -> {"name": str, "polys": [[ring(int配列), ...], ...]}
        self.by_code = munis
        self.entries = []
        for code, m in munis.items():
            minx = miny = math.inf
            maxx = maxy = -math.inf
            for poly in m["polys"]:
                ring = poly[0]
                for i in range(0, len(ring), 2):
                    x = ring[i] / QUANT
                    y = ring[i + 1] / QUANT
                    if x < minx: minx = x
                    if x > maxx: maxx = x
                    if y < miny: miny = y
                    if y > maxy: maxy = y
            self.entries.append((minx, miny, maxx, maxy, code))

    def lookup(self, lon, lat):
        for minx, miny, maxx, maxy, code in self.entries:
            if lon < minx or lon > maxx or lat < miny or lat > maxy:
                continue
            for poly in self.by_code[code]["polys"]:
                if self._pip(lon, lat, poly[0]) and not any(
                        self._pip(lon, lat, r) for r in poly[1:]):
                    return code, self.by_code[code]["name"]
        for minx, miny, maxx, maxy, code in PATCHES:
            if minx <= lon <= maxx and miny <= lat <= maxy:
                return code, self.by_code.get(code, {}).get("name", code)
        return None, None

    @staticmethod
    def _pip(lon, lat, ring):
        inside = False
        n = len(ring) // 2
        i = 0
        while i < n - 1:
            x1 = ring[2 * i] / QUANT; y1 = ring[2 * i + 1] / QUANT
            x2 = ring[2 * (i + 1)] / QUANT; y2 = ring[2 * (i + 1) + 1] / QUANT
            if (y1 > lat) != (y2 > lat):
                xc = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
                if lon < xc:
                    inside = not inside
            i += 1
        return inside


def shp_rings(shape):
    parts = shape.parts
    pts = shape.points
    return [pts[parts[i]:(parts[i + 1] if i + 1 < len(parts) else len(pts))]
            for i in range(len(parts))]


def ring_signed_area(ring):
    s = 0.0
    n = len(ring)
    for i in range(n - 1):
        x1, y1 = ring[i]
        x2, y2 = ring[i + 1]
        s += x1 * y2 - x2 * y1
    return s / 2


def group_rings(rings):
    """リングを巻き方向 (CW=外周, CCW=穴) で [(outer, [holes...]), ...] にグループ化。
    複数外周リング (1レコード内複数ポリゴン) にも対応。"""
    polys = []
    for ring in rings:
        if len(ring) < 4:
            continue
        if ring_signed_area(ring) < 0:  # CW → 外周
            polys.append((ring, []))
        elif polys:
            polys[-1][1].append(ring)
        else:
            polys.append((ring, []))  # 先頭リングがCCWの場合の安全策
    return polys


def stage1_load(shp_path, log):
    t0 = time.time()
    sf = shapefile.Reader(shp_path)
    if "POLYGON" not in sf.shapeTypeName.upper():
        raise SystemExit(f"unexpected shape type: {sf.shapeTypeName}")
    munis = defaultdict(lambda: {"name": None, "polys_raw": []})
    n_rec = 0
    n_vert_raw = 0
    for sr in sf.shapeRecords():
        rec = sr.record
        code = str(rec["N03_007"]).strip()
        if not code or code == "None":
            continue
        name = rec["N03_004"]
        rings = shp_rings(sr.shape)
        n_vert_raw += sum(len(r) for r in rings)
        m = munis[code]
        if m["name"] is None and name:
            m["name"] = name
        m["polys_raw"].append(group_rings(rings))
        n_rec += 1
        if n_rec % 2000 == 0:
            log(f"  ...{n_rec} records / {len(munis)} munis / {time.time()-t0:.0f}s")
    log(f"stage1: {n_rec} records / {len(munis)} munis / {n_vert_raw:,} vertices / {time.time()-t0:.0f}s")
    return dict(munis), n_vert_raw


def stage2_simplify(munis, tol, log):
    t0 = time.time()
    out = {}
    n_poly_in = n_poly_out = n_poly_drop = n_fallback = 0
    n_vert_out = 0
    for code in sorted(munis):
        m = munis[code]
        polys = []
        for rings in m["polys_raw"]:
            for outer, holes in rings:
                n_poly_in += 1
                try:
                    poly = Polygon(outer, holes)
                    sp = poly.simplify(tol, preserve_topology=False)
                    geoms = list(getattr(sp, "geoms", [sp]))
                    kept = [g for g in geoms if getattr(g, "geom_type", None) == "Polygon"
                            and (not g.is_empty) and g.area > 1e-6]
                    if not kept:
                        # 簡素化で消えた → 元データで量子化 (フォールバック)
                        n_fallback += 1
                        kept_polys = [poly]
                    else:
                        kept_polys = kept
                        if sum(g.area for g in kept) < 0.5 * poly.area:
                            n_fallback += 1
                            kept_polys = [poly]
                    q_polys = []
                    for g in kept_polys:
                        rings_q = []
                        ring_list = [list(g.exterior.coords)] + [list(r.coords) for r in g.interiors]
                        for ring in ring_list:
                            qr = quantize_ring(ring)
                            if qr is not None:
                                rings_q.append(qr)
                        if rings_q and len(rings_q[0]) >= 6:
                            q_polys.append(rings_q)
                            n_vert_out += sum(len(r) // 2 for r in rings_q)
                    if q_polys:
                        polys.extend(q_polys)
                        n_poly_out += 1
                    else:
                        n_poly_drop += 1
                except Exception as e:
                    n_poly_drop += 1
                    log(f"  warn: {code} polygon failed: {e}")
        if polys:
            out[code] = {"name": m["name"] or code, "polys": polys}
        else:
            log(f"  warn: {code} ({m['name']}) 全polygon破棄 — 元データ維持")
            # フォールバック: 元データをそのまま量子化
            polys_fb = []
            for rings in m["polys_raw"]:
                for outer, holes in rings:
                    all_q = [quantize_ring(outer)] + [quantize_ring(h) for h in holes]
                    rings_q = [q for q in all_q if q is not None]
                    if rings_q:
                        polys_fb.append(rings_q)
            if polys_fb:
                out[code] = {"name": m["name"] or code, "polys": polys_fb}
    log(f"stage2: tol={tol} polygons {n_poly_in}→{n_poly_out} (drop {n_poly_drop}, fallback {n_fallback})"
        f" / vertices {n_vert_out:,} / {time.time()-t0:.0f}s")
    return out, n_vert_out


def stage3_validate(index, log, report, samples=1500, seed=42):
    rng = random.Random(seed)
    pref_dir = os.path.join(ROOT, "data/raw/national")

    # a. 県庁所在地テスト
    log("stage3a: 県庁所在地テスト")
    cap_path = os.path.join(ROOT, "tools/reference/prefectural_capitals.csv")
    cap_fail = 0
    with open(cap_path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            pcode = f"{int(row['id']):02d}"
            lon, lat = float(row["lon"]), float(row["lat"])
            code, name = index.lookup(lon, lat)
            ok = code is not None and code[:2] == pcode
            if not ok:
                cap_fail += 1
                report.append(f"  [NG] {row['nam_ja']} ({lon},{lat}) -> {code} {name}")
    report.append(f"  県庁所在地: {47 - cap_fail}/47 PASS")
    log(f"stage3a: {47 - cap_fail}/47 PASS")

    # b. 県別面積チェック
    log("stage3b: 面積チェック")
    area_path = os.path.join(ROOT, "tools/reference/prefecture_areas.csv")
    ref_areas = {}
    with open(area_path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            ref_areas[row["code"]] = (row["nam_ja"], float(row["area_km2"]))
    pref_area = defaultdict(float)
    for code, m in index.by_code.items():
        pcode = code[:2]
        total = 0.0
        for poly in m["polys"]:
            for ri, ring in enumerate(poly):
                pts = [(ring[i] / QUANT, ring[i + 1] / QUANT) for i in range(0, len(ring), 2)]
                a = ring_area_km2(pts)
                total += a if ri == 0 else -a
        pref_area[pcode] += abs(total)
    worst = []
    for pcode in sorted(ref_areas):
        nam, ref = ref_areas[pcode]
        got = pref_area.get(pcode, 0.0)
        dev = (got - ref) / ref * 100
        flag = "  <<< 要確認" if abs(dev) > 1.5 else ""
        if abs(dev) > 0.8 or flag:
            worst.append(f"  [{'!!' if flag else ' ~'}] {pcode} {nam}: data {got:.0f} vs ref {ref:.0f} km2 ({dev:+.2f}%){flag}")
    report.append("面積チェック (|dev|>1.5% を要確認として表示):")
    report.extend(worst if worst else ["  全県 |dev| <= 0.8%"])
    big = [w for w in worst if "!!" in w]
    log(f"stage3b: 要確認 {len(big)} 県")

    # c. 都道府県ポリゴン内サンプリング → 未カバー点クラスタ検出
    log("stage3c: カバレッジサンプリング (県ポリゴン内・1km浸食)")
    pref_shp = os.path.join(pref_dir, "N03-20260101_prefecture.shp")
    sf = shapefile.Reader(pref_shp)
    pref_geoms = defaultdict(list)
    for sr in sf.shapeRecords():
        code = str(sr.record["N03_007"]).strip()
        pcode = code[:2]
        for outer, holes in group_rings(shp_rings(sr.shape)):
            pref_geoms[pcode].append(Polygon(outer, holes))
    total_miss = 0
    clusters_found = 0
    for pcode in sorted(pref_geoms):
        polys = pref_geoms[pcode]
        geom = MultiPolygon(polys) if len(polys) > 1 else polys[0]
        eroded = geom.buffer(-0.009, join_style=2)
        if eroded.is_empty or eroded.area <= 0:
            report.append(f"  [skip] {pcode}: 浸食後にgeometry空")
            continue
        eroded = eroded if eroded.geom_type == "MultiPolygon" else MultiPolygon([eroded])
        preg = prep(eroded)
        minx, miny, maxx, maxy = eroded.bounds
        misses = []
        got_pts = 0
        attempts = 0
        while got_pts < samples and attempts < samples * 40:
            attempts += 1
            lon = rng.uniform(minx, maxx)
            lat = rng.uniform(miny, maxy)
            if not preg.contains(Point(lon, lat)):
                continue
            got_pts += 1
            code, _ = index.lookup(lon, lat)
            if code is None:
                misses.append((lon, lat))
        total_miss += len(misses)
        # 0.02度ビンでクラスタ化
        bins = defaultdict(list)
        for lon, lat in misses:
            bins[(int(lon / 0.02), int(lat / 0.02))].append((lon, lat))
        hot = {k: v for k, v in bins.items() if len(v) >= 3}
        if hot:
            clusters_found += len(hot)
            nam = ref_areas.get(pcode, ("?", 0))[0]
            report.append(f"  [CLUSTER] {pcode} {nam}: miss {len(misses)}/{got_pts}点, hot bins {len(hot)}:")
            for (bx, by), pts in sorted(hot.items())[:8]:
                lons = [p[0] for p in pts]; lats = [p[1] for p in pts]
                report.append(f"      bbox lon {min(lons):.3f}-{max(lons):.3f} lat {min(lats):.3f}-{max(lats):.3f} ({len(pts)}点)")
        report.append(f"  {pcode}: samples={got_pts} misses={len(misses)} ({len(misses)/max(got_pts,1)*100:.2f}%)")
        log(f"stage3c: {pcode} miss {len(misses)}/{got_pts}")
    report.append(f"カバレッジサマリ: 総miss {total_miss} / hot clusters {clusters_found}")
    log(f"stage3c: done, total misses {total_miss}, clusters {clusters_found}")


def stage4_write_binary(munis, patches, out_path, log):
    t0 = time.time()
    total_vertices = 0
    body = bytearray()
    muni_records = []
    for code in sorted(munis):
        m = munis[code]
        name_bytes = m["name"].encode("utf-8")
        rec = bytearray()
        rec += struct.pack("<i", int(code))
        rec += struct.pack("<H", len(name_bytes))
        rec += name_bytes
        rec += struct.pack("<I", len(m["polys"]))
        for poly in m["polys"]:
            rec += struct.pack("<H", len(poly))
            for ring in poly:
                rec += struct.pack("<I", len(ring) // 2)
                rec += struct.pack(f"<{len(ring)}i", *ring)
                total_vertices += len(ring) // 2
        muni_records.append(bytes(rec))
    body += b"".join(muni_records)

    patch_bytes = bytearray()
    for minx, miny, maxx, maxy, code in patches:
        patch_bytes += struct.pack("<iiiii",
                                   int(round(minx * QUANT)), int(round(miny * QUANT)),
                                   int(round(maxx * QUANT)), int(round(maxy * QUANT)),
                                   int(code))
    header = struct.pack("<4sIII", b"MUN1", len(munis), len(patches), total_vertices)
    with open(out_path, "wb") as f:
        f.write(header)
        f.write(b"".join(muni_records))
        f.write(bytes(patch_bytes))
    size_mb = os.path.getsize(out_path) / 1024 / 1024
    log(f"stage4: {out_path} ({size_mb:.2f} MB, {total_vertices:,} vertices, {time.time()-t0:.1f}s)")
    return total_vertices, size_mb


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shp", default=os.path.join(ROOT, "data/raw/national/N03-20260101.shp"))
    ap.add_argument("--tol", type=float, default=0.0005)
    ap.add_argument("--out", default=os.path.join(ROOT, "app/src/main/assets/municipalities.bin"))
    ap.add_argument("--report", default=os.path.join(ROOT, "tools/output/validation_report.txt"))
    ap.add_argument("--samples", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--skip-validate", action="store_true")
    args = ap.parse_args()

    report = []
    def log(msg):
        print(msg, flush=True)
        report.append(msg)

    log(f"=== N03 全国バイナリ構築 start ({time.strftime('%Y-%m-%d %H:%M:%S')}) ===")
    munis, n_vert_raw = stage1_load(args.shp, log)
    out_munis, n_vert_out = stage2_simplify(munis, args.tol, log)
    index = MuniIndex(out_munis)

    if not args.skip_validate:
        os.makedirs(os.path.dirname(args.report), exist_ok=True)
        stage3_validate(index, log, report, samples=args.samples, seed=args.seed)

    n_v, size_mb = stage4_write_binary(out_munis, PATCHES, args.out, log)
    log(f"=== 完了: {len(out_munis)}市町村 / {n_v:,}頂点 / {size_mb:.2f}MB ===")

    os.makedirs(os.path.dirname(args.report), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")
    print(f"report: {args.report}", flush=True)


if __name__ == "__main__":
    main()
