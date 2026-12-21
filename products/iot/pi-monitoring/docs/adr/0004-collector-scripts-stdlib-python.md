# ADR-0004: Pi で動く収集スクリプトは標準ライブラリだけの Python にし、外部ライブラリが要るものは Go にする

- 状態: 提案
- 日付: 2026-12-21

## 背景

Pi Monitoring では、Prometheus の textfile collector に値を書く小さなスクリプトを
Pi 上で動かしている。`rpi_vcgencmd.py`（ファームウェアの状態、15 秒ごと）と、
PR #54 で足す `outdoor_weather.py`（外の天気、15 分ごと）で、どちらも systemd の
タイマーで起動して数秒で終わる oneshot のサービスになっている。

Pi は Raspberry Pi 3 Model B+（RAM 1GB）で、OS は Raspberry Pi OS trixie。
システムの Python は Debian の 3.13 で、unattended-upgrades がセキュリティ更新を
自動で入れている。

収集スクリプトを増やしたり書き直したりするたびに、「Go に書き直すべきか」
「このライブラリを足してよいか」を毎回考え直さなくて済むよう、方針を決めておく。

## 決定

- Pi 上で動く収集スクリプトは、Debian のシステム Python（trixie では 3.13）で
  動く、標準ライブラリだけの Python で書く。
- Pi のシステム Python を上げたり、別の Python 処理系を入れたりしない。
- Pi に Python の外部ライブラリ（pip、apt の `python3-*`、venv）を足さない。
  外部ライブラリが要る機能が出てきたら、その収集スクリプトは Go で書き、
  単一バイナリで配る（Air Monitor の `airmon` と同じやり方）。

## 検討した選択肢

- すべて Go で書く: 起動が速く、15 秒ごとの収集で毎回かかる Python の起動分の
  CPU がほぼなくなる。一方、今のスクリプトは標準ライブラリで足りていて、
  Ansible からファイルを置くだけで配れる。Go にするとクロスコンパイルと
  バイナリの配布の手順が増える。oneshot なので常駐メモリの差はなく、Pi の
  メモリを主に使うのは Prometheus と Grafana のほう。
- Python の外部ライブラリを apt の `python3-*` で入れる: unattended-upgrades で
  更新される。一方、バージョンは Debian の安定版に固定され古めになる。
- Python の外部ライブラリを専用の venv に入れて Ansible で配る: 好きな
  バージョンを使える。一方、更新はプレイブックを流し直す手間になり、自動の
  セキュリティ更新から外れる。ARM 向けの wheel がないライブラリは Pi 上での
  ビルドになることもある。Debian はシステムへの直接の `pip install` を止めて
  いる（externally managed）ので、pip を直に使う選択肢はない。
- Pi に Python 3.14 などを別に入れる: CI のバージョンとそろう。一方、その
  処理系は unattended-upgrades の対象にならず、自分で更新し続ける必要がある。

## 影響

- 収集スクリプトは Ansible でファイルを置くだけで配れ、Pi 側にビルドも依存の
  管理も要らない。Python 本体の更新は unattended-upgrades に任せられる。
- 15 秒ごとの `rpi_vcgencmd.py` は、起動のたびに Python の起動分の CPU を使う。
  Pi の CPU が厳しくなったら、まずこれを Go に移す。
- 既知のずれ: CI の mypy と pytest は Python 3.14 で動き、Pi は 3.13 で動かす。
  ruff は `per-file-target-version` で収集スクリプトを py313 として見ているが、
  3.13 で実際に動かす確認は CI にない。今はこのままにする。
- 見直すとき: 収集スクリプトに標準ライブラリ以外が要るようになったとき、
  Pi の CPU やメモリが足りなくなったとき、リポジトリとして Go にそろえると
  決めたとき。

## 関連資料

- [ADR-0001: Prometheus と Grafana を Pi 上に直接入れ、Tailscale Serve で見る](0001-prometheus-grafana-on-device.md)
- [Air Monitor の ADR-0001: Go の常駐プログラムで測り、SQLite に保存し、ntfy で通知する](../../../air-monitor/docs/adr/0001-go-daemon-sqlite-ntfy.md)
- [PEP 668: Python 環境を外部管理として印を付ける](https://peps.python.org/pep-0668/)
