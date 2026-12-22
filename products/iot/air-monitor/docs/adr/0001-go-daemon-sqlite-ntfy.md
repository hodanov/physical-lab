# ADR-0001: Go の常駐プログラムで測り、SQLite に保存し、ntfy で通知する

- 状態: 置換（[ADR-0002](0002-reuse-pi-monitoring-prometheus-grafana.md)）
- 日付: 2026-12-19

## 背景

Raspberry Pi 3 Model B+（RAM 1GB）で SCD40 から CO2・温度・湿度を読み、
記録して、換気が必要なときにスマホへ知らせたい。Pi 3B+ は非力なので、常駐
させるものは軽くしたい。開発は Mac で行う。

## 決定

- Go で単一バイナリの常駐プログラム `airmon` を書き、systemd で動かす。Mac で
  `GOOS=linux GOARCH=arm64` にクロスコンパイルして Pi へ送る。
- I2C は `/dev/i2c-1` を標準ライブラリの ioctl で直接扱い、SCD4x のコマンドは
  自前で実装する。外部ライブラリは使わない。
- 測定値は Pi 上の SQLite に 1 分平均で保存する。cgo を使わない SQLite
  ドライバを使い、クロスコンパイルを単純に保つ（M2）。
- 通知は ntfy に HTTP POST する。トピック名は環境変数で渡し、コミットしない（M2）。
- 表示は `airmon` が持つ小さな Web ダッシュボードにし、Tailscale 経由でだけ
  見る（M3）。

## 検討した選択肢

- Python + Adafruit のライブラリ: 部品の例が多く書きやすい。一方、仮想環境と
  依存の管理が Pi 側に必要になり、常駐時のメモリも Go より大きい。
- 既存の I2C ライブラリ（periph.io など）: 汎用的に作れる。一方、SCD4x で使う
  コマンドは 4 つほどで、依存を増やすほどの量がない。
- Home Assistant や InfluxDB + Grafana: 表示も通知も揃う。一方、Pi 3B+ には重く、
  この用途には大きすぎる。
- 通知に Slack や Discord の Webhook: 既存のアプリで受けられる。一方、スマホの
  プッシュ通知として受けるには ntfy の方が単純。

## 影響

- このリポジトリで初めての Go コードになる。Go の lint・テスト・脆弱性チェックは
  リポジトリ共通の mise タスクと CI（`ci-go.yml`）で走る（リポジトリの ADR-0006）。
- I2C の扱いを自前で持つので、センサーを増やすときはドライバも書く必要がある。
- ntfy の公開サーバーはトピック名を知っていれば誰でも読めるので、推測されにくい
  名前にする。

## 関連資料

- [Air Monitor の概要](../../README.md)
- [部品表](../../bom/parts.md)
- [リポジトリ全体の ADR 規約](../../../../../docs/adr/README.md)
