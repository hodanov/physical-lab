# ADR-0002: 記録と表示は pi-monitoring の Prometheus と Grafana に載せる

- 状態: 提案
- 日付: 2026-12-23

## 背景

[ADR-0001](0001-go-daemon-sqlite-ntfy.md) では、`airmon` が測定値を Pi 上の SQLite に
保存し、自前の小さな Web ダッシュボードで表示し、ntfy に直接通知するとしていた。
その後、同じ Pi に pi-monitoring（Prometheus、node_exporter、Grafana、Tailscale Serve）
が入り、外の天気も Grafana で見られるようになった。Pi の RAM は 1GB しかない。

## 決定

- 測定は ADR-0001 のとおり、Go の常駐プログラム `airmon` が SCD40 から 5 秒ごとに読む。
  外部ライブラリは使わない。
- `airmon` は最新の値を `127.0.0.1:9101/metrics`（Prometheus のテキスト形式）で出すだけに
  する。保存は pi-monitoring の Prometheus（30 日）に任せ、SQLite は使わない。
- 表示は Grafana の「部屋の空気」ダッシュボードにする。外の天気と同じ式で絶対湿度を出し、
  部屋と外を並べる。
- 換気の合図は Prometheus のアラートルール（CO2 1000 ppm 以上が 5 分）にする。スマホへの
  通知は、pi-monitoring が Alertmanager と ntfy を足すときに、ほかのアラートと一緒に送る。
- Pi への導入は pi-monitoring の Ansible プレイブックの `air_monitor` ロールでする。

## 検討した選択肢

- ADR-0001 のまま SQLite と自前のダッシュボード: `airmon` だけで完結する。一方、Pi に
  時系列データベースと Web 画面が 2 組になり、メモリを食い、グラフや認証を作り直すことになる。
- textfile コレクターに書く（ほかの収集スクリプトと同じ）: ポートを増やさずに済む。一方、
  5 秒ごとに microSD へ書くことになり、`airmon` が止まったときに古い値が残る。
- `/metrics` を出して Prometheus が取りに来る: 書き込みが増えず、`airmon` が止まれば
  既存の「監視対象に届かない」アラートで気づける。これを選ぶ。

## 影響

- `airmon` に HTTP サーバーが入る。待ち受けは `127.0.0.1` だけで、外には Tailscale 経由の
  Grafana しか出さない。
- Air Monitor の値は pi-monitoring が動いていないと残らない。
- 通知は pi-monitoring の Alertmanager 待ちになる。それまでは Grafana でアラートを見る。

## 関連資料

- [ADR-0001](0001-go-daemon-sqlite-ntfy.md)
- [Air Monitor の概要](../../README.md)
- [Pi Monitoring の概要](../../../pi-monitoring/README.md)
