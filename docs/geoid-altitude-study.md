# 標高表示 (海抜高度換算) スタディ + 実装

作成日: 2026-12-17

## 問題

標高の表示が他の携帯電話のアプリより常に30〜40mほど高く表示される。

## 原因: 高度基準面の違い (不具合ではない)

- Android の `Location.getAltitude()` は **WGS84楕体高** (WGS84楕円体面からの高さ)。
  公式ドキュメント: *"The altitude of this location in meters above the WGS84
  reference ellipsoid"*。GNSSレシーバが報告するheightは楕体高そのもの。
- Google Maps等のアプリの「標高」は **正高度 (海抜高度)**。
- 変換関係: **正高度 (海抜) = 楕体高 (GPS) − ジオイド高 N**
  (ジオイド面 = 平均海面の等力位面。日本ではジオイド面が楕円体面より高い側にある)

### 地理院公式データによる検証

日本のジオイド2011 (GSIGEO2011 v2.2、地理院サイトから取得) を地理院公式
アルゴリズム (gsigeome_asc.for) 準拠の二線形補間で計算:

| 地点 | ジオイド高 N |
|---|---|
| 宇多津 (テストエリア) | +36.19 m |
| 高松市役所 | +36.69 m |
| 丸亀 | +36.31 m |
| 四国全体 | +29.97 〜 +38.95 m (平均 +35.06) |
| 東京駅 | +36.66 m |
| 札幌 | +31.98 m |
| 那覇 | +31.46 m |
| 富士山頂 | +42.51 m |

→ 観測された「常に30〜40mほど高い」と完全に一致。バグではなく基準面の違い。

## 実装 (2026-12-17)

- **データ**: GSIGEO2011 v2.2 (地理院 https://www.gsi.go.jp/common/000275008.zip
  → `data/raw/gsigeo2011_ver2_2.zip`, gitignore済み)
  - `tools/build_geoid_binary.py`: 1/4ダウンサンプル (451×301 @ 4'×6',
    step=4ノードサンプリング。1801,1201はともに≡1 mod 4でグリッド整列保つ)
    + int16 cm量子化 (nodata=-32768)
  - `assets/geoid.bin` **271,550 bytes**。形式 "GEOI" (リトルエンディアン):
    magic | u32 ver | u32 width | u32 height | f64 lonMin/latMin/dLon/dLat
    | i16 ジオイド高(cm) row-major (row0=南, col0=西)
  - 検証: ダウンサンプル補間最大誤差 **0.089m** / ラウンドトリップ **0.090m**
    (全国ランダム300点。表示は1m単位なので誤差予算は余裕)。
    レポート: `tools/output/geoid_build_report.txt`
- **`GeoidLookup.kt`**: 二線形補間 (地理院公式準拠)。範囲外/ノータデータcorners
  → null (非補正フォールバック用)
- **`LocationGuideCache`**: geoidState / geoidLookup / onGeoidReady +
  executorの4番目の読込タスク (municipalities/stations/roads と同パターン)
- **`MainActivity.renderDriveInfo`**: 標高 = `location.altitude − N` 表示。
  ジオイド読込中は "--"、読込失敗・データ範囲外は非補正値 (楕体高) にフォールバック。
  `onGeoidReady` → 走行情報の再レンダ (フィックスが読込完了より先でも即反映)

## ライセンス (地理院)

- ジオイド・モデルは **基本測量の測量成果**。
- 研究・調査を目的とした利用は **出典明示のみ** で可能 (地理院コンテンツ利用規約)。
- 本アプリを **公開配布** する場合 (不特定多数が入手できる状態にする /
  フォーマット変換を配布する) は **測量法第29条・第30条の申請が必要**:
  https://www.gsi.go.jp/buturisokuchi/grageo_geoidprocedure.html
- 個人利用 (このアプリの現状) は出典明示 (credits.txt 記載) で充足。

## 備考・残り課題

- より新しい「ジオイド2024」(JGD2024用) もあるが GSIGEO2011 との差は cm オーダー →
  1m単位表示では無関係。
- 楕体高そのもの (GPS高度) は検証用途で有用だが、現在は非表示 (切替UIは未実装)。
- 他の標高アプリが気圧センサー (ベースラインキャリブレーション要) の場合もあるが、
  本アプリは純GPS (楕体高→ジオイド補正) のため天候影響なし。
