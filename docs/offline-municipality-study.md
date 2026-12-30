# オフライン市町村名表示スタディ

作成日: 2026-12-14 / 更新: 2026-12-14 (香川県 PoC 結果反映)

## 目的と制約

- 走行中にGPS位置から**市町村名**をオフラインで表示する (AGENTS.md の最初の目標)
- 端末: OPPO A53 5G (PECM30) / **Android 12 (API 31)** → minSdk 31, compileSdk 37 で作成済み
- **データ通信を使わない** → データは端末内に同梱するか、Wi-Fi で一度だけ取得してキャッシュする
- GPS精度は街レベル (10〜50m) 程度を想定。市町村のスケール (数km〜) には十分

## 候補データの比較

| 候補 | 内容 | サイズ | ライセンス | 精度 | 実装コスト |
|---|---|---|---|---|---|
| **A. 国土数値情報「行政区域」(N03)** | 都道府県+市区町村+政令指定都市の行政区のポリゴン、全国地方公共団体コード付き | 全国 GML 766MB / 県別 1〜123MB | CC BY 4.0 (出典明記) | ◎ ポリゴン判定で正確 | 中 |
| B. GeoNames 都市点 + 最近傍 | 都市点 (~185,000件) の最近傍を求める | cities500.zip 13MB (+日本語名 alternateNamesV2 196MBからja抽出) | CC BY 4.0 | △ 境界・農村部で誤表示あり | 低 |
| C. OpenStreetMap (Geofabrik+osmium) | admin_level ポリゴンを抽出 | 日本 pbf 〜GB級 | ODbL (継承義務) | ○ | 高 |
| D. 国土地理院「標準行政区域」 | 海岸線等高詳細な境界 | 更大 | CC BY 4.0 同等 | ◎ | 中 (N03で充足) |

### A の詳細 (採用)

- **出典**: 国土数値情報 (N03, 原典は国土地理院「地球地図日本」)
- **最新版**: 2026年版 (2026年1月1日時点)。毎年4月頃更新
- **内容**: 都道府県名 / 北海道振興局名 / 郡名 / **市区町村名** / 政令指定都市の行政区名 / 全国地方公共団体コード (N03_007, 5桁)
- **座標系**: 世界測地系 (JGD2011) 経緯度 → GPS生値 (WGS84) とそのまま比較可能
- **形式**: ダウンロードzipには **GeoJSON と Shapefile が同梱** (GML変換不要!)
- **ダウンロード**: <https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N03-2026.html>
  - 対象の都道府県をクリック。直リンク例: `https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2026/N03-20260101_37_GML.zip` (香川 5MB)
- **注意**: 一部市区町村で境界未確定 (暫定境界線一覧 PDF が公式に公開あり)

## PoC 結果 (香川県, 2026-12-14)

**スクリプト**: `tools/poc_kagawa_lookup.py` / **データ**: `data/raw/N03-20260101_37_GML/`

| 項目 | 結果 |
|---|---|
| データ | GeoJSON 6.1MB / 736 features / 17市町村 / 180,682頂点 |
| インデックス構築 | 8 ms |
| 名所テスト | **4/4 PASS** (高松駅→高松市, 丸亀城→丸亀市, 栗林公園→高松市, 直島→直島町) |
| 往復テスト (各市町村3点一致) | **17/17 PASS** |
| 海上テスト | **2/2 PASS** (None のまま) |
| 欠損パッチテスト | **5/5 PASS** (下記欠損をパッチ表で丸亀市に補完) |
| パフォーマンス | **0.277 ms/点** (1万点, bboxフィルタ+レイキャスティング) — GPS 1Hz で余裕 |
| 面積検証 | データ総面積 ≈1,867 km² vs 公式 1,876.46 km² (差 ~9 km² = 0.5%) |

### 発見: N03 香川データの欠損 (2024/2025/2026 全版本共通)

**丸亀市北部中心部 (lon 133.72–133.83 × lat 34.295–34.375, 約9 km²) にポリゴンが欠落。**

- 根拠:
  - PIP判定が None (Shapefile・GeoJSON 両方、3年版とも同一)
  - Nominatim/OSM (admin_level=6) は該当地点を**丸亀市** (西部一部は多度津町) に帰属
  - Overpass で該当地点に大型水体なし (湖では説明不能)
  - 面積不足 ~9 km² と概ね一致
- 特徴: 全featureが単一リング (holeなし)、全outer ringが clockwise (Shapefile由来 export)
- 自動hole検出 (フラッドフィル) は**不可**: 欠損帯が西側 (多度津町方面) の欠損を介して海と連結し、海と分離できないため
- **対応**:
  1. マニュアルパッチ表 (`KNOWN_GAPS`) で補完 → PoC では全テスト PASS
  2. 本番のデータ前処理では同じくパッチ表方式、または OSM 境界で穴を埋める
  3. 国土数値情報への不具合報告も検討 (国民の利益に反する欠損)

### 結論

**方式A (N03 + point-in-polygon) で実現可能と確認。** 変換工程も不要 (GeoJSON同梱)。
残作業は「全国データの前処理 (簡素化・量子化・欠損パッチ)」と「Android組込み」。

## 全国展開結果 (2026-12-14)

**パイプライン**: `tools/build_national_binary.py` (venv: `.venv`, 依存: `tools/requirements.txt`)
**入力**: N03-2026 全国版 Shapefile (`data/raw/national/N03-20260101.shp`)
**出力**: `app/src/main/assets/municipalities.bin` (独自バイナリ形式 — 詳細はスクリプト docstring)

| 項目 | 結果 |
|---|---|
| レコード数 / 市町村コード | 125,130 records / 1,905コード (市町村1,718 + 政令都市・特別区の区レベルコード) |
| 生頂点 → 簡素化後 | 15,722,602 → 3,140,490 (80%削減, tol=0.0005度 ≈ 55m) |
| バイナリサイズ | 24.71 MB (APK内圧縮 ~12MB、APK合計 19.7MB) |
| 県庁所在地テスト | **47/47 PASS** (`tools/reference/prefectural_capitals.csv`) |
| 県別面積チェック | **要確認 0県** (全県 |dev| ≤ 0.8%、参照: `tools/reference/prefecture_areas.csv`) |
| カバレッジサンプリング | 約7万点 (県毎1500点・1km浸食) → miss 22点 / **クラスタ 0** (境界のレンズ状隙み散点のみ) |
| 香川欠損パッチ | 有効 (丸亀ギャップ点 → 37202 丸亀市・近似表示) |
| lookup性能 | Python 1.26 ms/点 (GPS 1Hz で十分。Kotlin実機はより高速のはず) |

### 検証に関する知見

- `_prefecture` ファイル (123,025レコード) は同一詳細ジオメトリの**都道府県帰属版**で独立データセットではない
  → カバレッジサンプリングは丸亀市型の**原典欠損を検出できない** (欠損域は県ポリゴンにも同一に存在)。
  原典欠損の検出は面積チェック + マニュアルパッチ + (将来) POIクロスチェックに頼る
- **テスト座標は必ず外部検証すること**: 展開中に2回、記憶による想定が外れた
  (丸亀城の初期座標は4.5kmずれ / (134.10, 34.60)「海上」想定だったが実際は岡山市域 — Nominatimで確認)
- 小型ポリゴンの97%が簡素化で退化 → 元データ維持のフォールバック (カバレッジ優先)。サイズ最適化は未決事項

### 再現手順

```bash
python3 -m venv .venv && .venv/bin/pip install -r tools/requirements.txt
# 全国版DL (未入手時): https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2026/N03-20260101_GML.zip
#   → data/raw/national/ に N03-20260101.shp (+ .dbf/.shx) と N03-20260101_prefecture.shp を展開
.venv/bin/python tools/build_national_binary.py
# → app/src/main/assets/municipalities.bin + tools/output/validation_report.txt
```

## 実装アーキテクチャ

```
[Mac (前処理)]                          [Android (実機)]
N03 県別/全国 zip をダウンロード         GPS更新 (LocationManager)
  → GeoJSON同梱を確認 (変換不要)          → bboxフィルタ + レイキャスティング PIP
  → 簡素化 (mapshaper等, 頂点〜5-10%)      → ヒット: 市町村名+コード (exact)
  → 欠損検出・パッチ (KNOWN_GAPS方式)      → ミス: パッチ表→近似表示 or 「不明」
  → 量子化 (1e-5度≈1m整数化) + 圧縮        → 1万点0.28ms → 実機ではさらに高速化見込み
  → APK assets/ 同梱 (or Wi-Fiで1回DL)
```

- **サイズ目標**: 香川1県 6.1MB GeoJSON → 簡素化+量子化後 ~1-2MB 見込み。全国でも 20-40MB 程度と試算 (要実測)
- **空間インデックス**: PoCのbboxフィルタだけで十分速い (0.28ms/点)。Androidでも同方式で開始、足りなければグリッド
- **境界近傍**: GPS誤差は市町村スケールでは基本無害。複数ヒットは第一个 (bboxフィルタ順)
- **近傍フォールバック (2026-12-28)**: ポリゴン外&パッチ外でも境界から500m以内なら
  最寄りの市町村を「近似」として表示 (`MunicipalityLookup.nearestWithinMargin`,
  点-polyline最小距離, RoadMatcherと同じequirectangular近似)。
  理由: 県外の走行テストで、半島の先端など隣接市町村が無い (海側) 海辺の道路を走行中に
  時々「データ範囲外」になる事象を観測。ポリゴンの沿岸簡素化+GPS誤差への余裕。
- **道の駅・道路** (後の目標): 点データは別データセットを同梱する想定。市町村ポリゴンとは独立に追加可能

## Androidプロジェクト状況

- `AGP 9.5.3` / `Gradle 9.9.4` / **AGP内蔵Kotlin** (9.0+は `org.jetbrains.kotlin.android` プラグイン不要)
- minSdk 31 / targetSdk 37 / compileSdk 37 / package `com.nkozawa.locationguide`
  (2026-12-30 に `com.example.locationguide` から変更 — 公開準備)
- `LocationManager` 使用 (Google Play Services 不要 — 端末のGMS有無に依存しないため)
- 画面: GPSプロバイダ状態 + 経緯度/精度/標高/速度/時刻 + **市町村名表示** のリアルタイム表示
- 市町村判定: 全国バイナリ `municipalities.bin` (assets同梱) + 既知欠損パッチ表 → `MunicipalityLookup.kt`
- パス: `MainActivity.kt`, `MunicipalityLookup.kt`, `activity_main.xml`, マニフェストに ACCESS_FINE/COARSE_LOCATION
- **実機検証 (2026-12-14, OPPO A53 5G)**: 高松市 (34.3372, 134.0446) → **「市町村: 高松市 (37201)」表示成功** / 全国バイナリ読み込み成功 / 実機デバッグで `ByteBuffer.asIntBuffer().get()` が位置を元bufに反映しないバグを発見・修正 (コードコメント参照)
- 既知の制限: 屋内では network プロバイダのフィックスのみで GPS 測位は遅い (車載走行時は屋外で GPS が正常動作する想定)

## 未決事項

- [x] PoC 対象県 → 香川県 (完了, 全テストPASS)
- [x] 変換ツール選定 → 不要 (GeoJSON同梱)
- [x] 全国データの前処理 → 完了 (tol=0.0005度, 24.71MB, 「全国展開結果」参照)
- [x] 全国規模の欠損検証 → 面積チェック要確認0県 / カバレッジクラスタ0 (丸亀欠損はパッチ済)
- [ ] サイズ最適化 (小型ポリゴンのフォールバック97% → 攻撃的簡素化or小ポリゴン除去で削減可能)
- [ ] 国土数値情報への丸亀市欠損報告 (任意)
- [ ] データ更新の運用 (年次更新をアプリ内ダウンロードでさばくか)
- [ ] 道の駅データの出典・形式 (次のスタディ)
- [ ] 原典欠損のQA手段 (道の駅/POIクロスチェック — カバレッジサンプリングでは検出不能なため)

## 参考リンク

- N03 2026年版: <https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N03-2026.html>
- 香川県データ直リンク: <https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2026/N03-20260101_37_GML.zip>
- 暫定境界線一覧: <https://nlftp.mlit.go.jp/ksj/gml/datalist/N03_Boundary_undetermined.pdf>
- AGP 9 内蔵Kotlin: <https://kotl.in/gradle/agp-built-in-kotlin>
