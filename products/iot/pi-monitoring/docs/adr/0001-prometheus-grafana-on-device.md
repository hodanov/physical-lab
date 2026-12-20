# ADR-0001: Prometheus と Grafana を Pi 上に直接入れ、Tailscale Serve で見る

- 状態: 提案
- 日付: 2026-12-20

## 背景

Raspberry Pi 3 Model B+（`my-rpi`、RAM 1GB）の状態を、ブラウザで開ける
ダッシュボードで見たい。この Pi は手持ちの電源すべてで電圧低下
（`vcgencmd get_throttled` が `0x50005`）を出したことがあり、電源・温度・
CPU 制限を常に見える状態にしたい。外部に公開するポートは開けず、リモートからは
Tailscale でだけ入る。後で Air Monitor など、この Pi で動くプロダクトの
メトリクスも同じ場所で見たい。

## 決定

- 業界で標準的な Prometheus（収集・保存・アラートルール）、node_exporter
  （OS のメトリクス）、Grafana（ダッシュボード）を Pi 上で直接動かす。
- Prometheus と node_exporter は Debian trixie のパッケージを使い、
  unattended-upgrades で更新させる。Grafana は Grafana Labs の APT
  リポジトリから入れ、同じく unattended-upgrades の対象に加える。
- Raspberry Pi 固有の値（電圧低下・CPU 制限の各フラグ、コア電圧）は、
  `vcgencmd` を 15 秒ごとに読む小さな Python スクリプトが node_exporter の
  textfile collector に書く。SoC 温度とクロックは node_exporter の標準の値を使う。
- 3 つとも `127.0.0.1` だけで待ち受ける。Grafana は `tailscale serve` で
  tailnet 内にだけ HTTPS で公開し、そのうえで Grafana 自身のパスワードでも
  サインインさせる（入口の絞り込みと本人確認の 2 重）。初回の管理者パスワードは
  導入時に Pi 上で乱数から作り、root だけが読める systemd の環境ファイルに置く。
- 保存期間は 30 日、上限 2GB。設定・ルール・ダッシュボードはすべてコードで管理し、
  Ansible のプレイブックで Mac から入れる。
- アラートは Prometheus のルールとして定義し、Grafana と Prometheus の画面で見る。
  スマホへの通知は、Air Monitor と同じ通知先（ntfy）が決まってから Alertmanager
  を足す。

## 検討した選択肢

- Docker Compose でまとめて動かす: 手順は単純になるが、1GB の Pi で Docker
  デーモンとイメージの分だけメモリと microSD を使い、パッケージの自動セキュリティ
  更新からも外れる。
- Netdata: 入れるだけで多くが見えるが、設定とダッシュボードをコードで管理しにくく、
  他のプロダクトのメトリクスを足す標準的な口（Prometheus 形式）から外れる。
- Grafana Cloud と Grafana Alloy: Pi の負荷は最も軽いが、家の中のメトリクスが
  外部サービスに出て、アカウントと無料枠の管理が増える。
- VictoriaMetrics: Prometheus より省メモリだが、Debian の Prometheus で十分に
  収まる規模で、標準的な構成から外れる理由が弱い。
- Prometheus・Grafana を Mac など別のマシンに置く: Pi は軽くなるが、常時起動の
  マシンがもう 1 台要る。

- Tailscale が付ける本人確認ヘッダー（`Tailscale-User-Login`）で Grafana に
  サインインさせる（auth proxy）: パスワードなしで入れて便利だが、Grafana は
  `127.0.0.1` から来たヘッダーを信じるしかなく、Pi 上のほかのプログラムや、
  そのプログラムを踏み台にした攻撃でも管理者になりすませる。PR のセキュリティ
  スキャンで指摘を受けて採らなかった。
- auth proxy のまま、nftables で `127.0.0.1:3000` への接続を tailscaled と
  Prometheus だけに絞る: パスワードなしを保てるが、「ヘッダーを信じてよいのは
  Tailscale だけ」という前提をファイアウォールで守り続けることになり、設定を
  変えたときに気づかず穴が戻りやすい。

## 影響

- 常駐メモリはおおむね Prometheus 100〜150MB、Grafana 100〜200MB、node_exporter
  20MB ほどの見込み（実測ではない）。ダッシュボードの「監視スタック自身のメモリ」で
  導入後に確かめ、足りなければ保存期間や Grafana の構成を見直す。
- Prometheus は microSD に少しずつ書き続ける。15 秒間隔・数百系列の規模なので
  影響は小さい見込みだが、microSD の読み書きもダッシュボードで見る。
- tailnet で HTTPS 証明書を有効にする必要がある（Tailscale の管理画面）。
- Tailscale 自体もプレイブックが公式の APT リポジトリから入れ、unattended-upgrades
  の対象にする。ログインはブラウザでの認証が要るので手作業のまま残す。
- 初回は Pi で初期パスワードを読んでサインインし、自分のパスワードに変える
  手間がある。ブラウザに覚えさせれば、その後は入力しなくてよい。
- Air Monitor が `/metrics` を出すようになったら、`prometheus/prometheus.yml` に
  ジョブを足すだけで同じダッシュボード基盤に載る。

## 関連資料

- [Pi Monitoring の README](../../README.md)
- [Air Monitor の ADR-0001](../../../air-monitor/docs/adr/0001-go-daemon-sqlite-ntfy.md)（PR #42 でマージ予定）
- [Tailscale Serve](https://tailscale.com/kb/1312/serve)
- [Grafana を Debian に入れる手順](https://grafana.com/docs/grafana/latest/setup-grafana/installation/debian/)
