# Air Monitor のアーキテクチャ決定記録

このディレクトリには、Air Monitor だけに適用する長期的な決定を置く。

[リポジトリ全体の ADR 規約](../../../../../docs/adr/README.md) に従い、この
ディレクトリでは `0001` から連番を振る。

## ADR一覧

- [ADR-0001: Go の常駐プログラムで測り、SQLite に保存し、ntfy で通知する](0001-go-daemon-sqlite-ntfy.md)（置換）
- [ADR-0002: 記録と表示は pi-monitoring の Prometheus と Grafana に載せる](0002-reuse-pi-monitoring-prometheus-grafana.md)
- [ADR-0003: CO2 信号機の LED は今の PWM のまま 3,125 Hz で光らせる](0003-led-dimming-pwm-3125hz.md)
