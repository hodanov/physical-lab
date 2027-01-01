# Pi Monitoring のアーキテクチャ決定記録

このディレクトリには、Pi Monitoring だけに適用する長期的な決定を置く。

[リポジトリ全体の ADR 規約](../../../../../docs/adr/README.md) に従い、この
ディレクトリでは `0001` から連番を振る。

## ADR一覧

- [ADR-0001: Prometheus と Grafana を Pi 上に直接入れ、Tailscale Serve で見る](0001-prometheus-grafana-on-device.md)
- [ADR-0002: サードパーティの APT 署名鍵は指紋を固定して確かめる](0002-pin-apt-signing-key-fingerprints.md)
- [ADR-0003: 外の天気は Open-Meteo から textfile collector で取る](0003-outdoor-weather-from-open-meteo.md)
- [ADR-0004: Pi で動く収集スクリプトは標準ライブラリだけの Python にし、外部ライブラリが要るものは Go にする](0004-collector-scripts-stdlib-python.md)
- [ADR-0005: AdGuard Home を Pi に入れ、tailnet の DNS としてだけ使う](0005-adguard-home-over-tailscale.md)（更新のやり方は ADR-0006 で置換）
- [ADR-0006: AdGuard Home を Pi のタイマーで自動更新し、DNS が答えなければ戻す](0006-adguard-home-auto-update.md)
