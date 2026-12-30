# LocationGuide

Android向けの**オフライン走行ガイド**アプリ。データ通信なしで、GPS位置から市町村名・道路名・道の駅・海抜標高・進行方角を表示する。

![スクリーンショット](img/LocationGuide.jpg)

## 機能

- **市町村名 + 都道府県** — 国土数値情報「行政区域」ポリゴンの point-in-polygon 判定 (境界から500m以内は最寄りを「近似」として表示)
- **道路名** — OSM道路データとの点-線分マッチング (高速・国道・主要地方道など、ヒステリシス付き)
- **道の駅 (先3駅)** — 最寄り / 進行方向 (コリード±45°) の手動切替、進行方向距離と方角矢印
- **海抜標高** — GPS楕体高 − ジオイド高 (EGM2008) + 平滑化・1mデッドバンド
- **進行方角** — GPS bearing平滑化 + コンパス表示
- **GPS状態** — 精度・プロバイダ・測位時刻、昼夜表示切替

データはすべて端末内に同梱 (assets)。ネットワーク通信は行わない。

## 動作環境

- Android 12以降 (minSdk 31)
- 位置情報.permission (ACCESS_FINE_LOCATION / ACCESS_COARSE_LOCATION)
- Google Play Services 不要 (`LocationManager` のみ)

## インストール

[GitHub Releases](https://github.com/nkozawa/LocationGuide/releases) からAPKをダウンロードしてインストール (提供元不明のアプリのインストールを許可が必要)。

## データ出典とライセンス

| データ | 出典 | ライセンス |
|---|---|---|
| 行政区域 (`municipalities.bin`) | 国土数値情報「行政区域」N03-2026 全国版 (国土交通省 / 原典: 国土地理院「地球地図日本」) | CC BY 4.0 |
| 道の駅 (`michinoeki.csv`) | Wikidata Q1187691「道の駅」+ P625座標 | CC0 |
| 道路 (`roads.bin`) | OpenStreetMap contributors (Geofabrik extract) | **ODbL** (下記) |
| ジオイド高 (`geoid.bin`) | EGM2008 (全米地理空間情報局、パブリックドメイン) + GeographicLib `egm2008-5` グリッド | PD / MIT |

詳細は [credits.txt](app/src/main/assets/credits.txt) (アプリ内「i」ボタンからも表示)。

### ODbLNotice (道路データ)

`roads.bin` は OpenStreetMap (ODbL) の派生データベースです。ODbLの条件に従い、
**このリポジトリで `roads.bin` と再生成パイプラインを公開しています** (SharedUnder ODbL)。

再生成手順 (`tools/build_roads_binary.py --national`):

1. Geofabrik から日本エクスポートをダウンロード:
   <https://download.geofabrik.de/asia/japan.html> (`japan-latest.osm.pbf`, 約2.6GB) → `data/raw/`
2. 道路wayをフィルタ・GeoJSON変換:
   ```sh
   osmium tags-filter data/raw/japan-latest.osm.pbf \
       w/highway=motorway w/highway=trunk w/highway=primary w/highway=secondary \
       -o data/raw/japan_roads.osm.pbf
   osmium export data/raw/japan_roads.osm.pbf --format=geojson \
       -o data/raw/japan_roads.geojson
   ```
3. ビルド: `.venv/bin/python tools/build_roads_binary.py --national`
   → `app/src/main/assets/roads.bin` + 検証レポート (`tools/output/roads_build_report.txt`)

## ビルド

```sh
# CLIビルドは Android Studio 同梱 JBR (JVM 17+) が必要
JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home" ./gradlew assembleDebug
```

リリース署名ビルド (GitHub Releases配布用):

1. 鍵ストアを生成して `key.properties` を作成 (リポジトリには含めない):
   ```sh
   keytool -genkeypair -v -keystore locationguide.jks \
       -alias locationguide -keyalg RSA -keysize 2048 -validity 10000
   ```
   ```properties
   # key.properties (gitignore済み)
   storeFile=../locationguide.jks
   storePassword=<パスワード>
   keyAlias=locationguide
   keyPassword=<パスワード>
   ```
2. `./gradlew assembleRelease` → `app/build/outputs/apk/release/app-release.apk`

## データ前処理パイプライン

| ツール | 出力 |
|---|---|
| `tools/build_national_binary.py` | `municipalities.bin` (N03 GeoJSON → 簡素化+量子化) |
| `tools/export_michinoeki_assets.py` | `michinoeki.csv` (Wikidata XML → クリーンCSV) |
| `tools/build_roads_binary.py` | `roads.bin` (OSM → DP簡素化+量子化、四国/全国モード) |
| `tools/build_geoid_egm.py` | `geoid.bin` (EGM2008 → 4'×6'グリッド+int16cm量子化) |

検証レポートは `tools/output/`、スタディ記録は `docs/` を参照。

## ライセンス

- **アプリコード**: MIT — [LICENSE](LICENSE)
- **データ**: 各データの出典ライセンスに従う (上記表)。 roads.bin は ODbL。
