# ADR-0005: AdGuard Home を Pi に入れ、tailnet の DNS としてだけ使う

- 状態: 提案
- 日付: 2026-12-22
- 一部置換: 更新のやり方（バージョンの固定と手動の更新）は
  [ADR-0006](0006-adguard-home-auto-update.md) に置き換えた。ほかの決定は有効

## 背景

広告とトラッカーを DNS で止めたい。ただし家のネットワーク全体（ルーターの DNS）は
変えず、Tailscale につないだ自分のデバイスにだけ効かせたい。外出先でも同じように
効いてほしい。Pi（`my-rpi`、RAM 1GB）にはすでに Tailscale、Prometheus、Grafana が
入っていて、メモリには余裕が大きくない（ADR-0001 の実測で監視一式が約 350MiB）。

## 決定

- AdGuard Home を Pi で直接動かす（コンテナは使わない）。Debian にパッケージが
  ないので、GitHub の公式リリースから固定したバージョン（`roles/adguard_home/vars`）
  を取り、同梱の署名（`AdGuardHome.sig`）を AdGuard のリリース鍵で確かめてから
  入れる。鍵は keys.openpgp.org から指紋で取り、ADR-0002 と同じように主鍵の指紋が
  固定値と一致したときだけ使う。署名が合わなければ入れずに止まる。
- 更新は PR でバージョンを上げてプレイブックを流す。AdGuard Home 自身の更新機能は
  `--no-check-update` で止め、バイナリは root の持ち物にしてサービスから書き換え
  られないようにする。
- DNS は `127.0.0.1` と Pi の Tailscale のアドレス（IPv4・IPv6）だけで待ち受ける。
  LAN のアドレスと `0.0.0.0` では待ち受けない。管理画面は `127.0.0.1:3080` で待ち受け、
  `tailscale serve` で tailnet にだけ HTTPS（ポート 8443）で出す。
- デバイスへの配り方は Tailscale の管理画面の DNS 設定。グローバルネームサーバーに
  Pi の Tailscale IPv4 を 1 つだけ入れ、「Override DNS servers」を有効にする。
- 上流は Quad9 の DNS-over-HTTPS（既知の悪性ドメインのブロックと DNSSEC 検証つき）。
  Quad9 に届かないときだけ Cloudflare の DoH に聞く（`fallback_dns`）。
- 管理者のパスワードは Grafana と同じく、導入時に Pi 上で乱数から作り、root だけが
  読めるファイルに置く。設定ファイルには bcrypt のハッシュだけを書く。リポジトリには
  どちらも入れない。
- 設定ファイル（`AdGuardHome.yaml`）は最初の 1 回だけプレイブックが書く。以後は
  管理画面が持ち主で、プレイブックは待ち受けアドレス・ポート・ユーザーの有無だけを
  確かめ、外れていたら止まる。
- Pi 自身は tailnet の DNS を使わない（`tailscale set --accept-dns=false`）。
  AdGuard Home が止まっても、Pi は更新や天気の取得を続けられる。
- 問い合わせログは 24 時間、統計は 7 日だけ残す。閲覧の履歴を長く持たず、microSD への
  書き込みも減らす。
- メモリは Go の `GOMEMLIMIT=100MiB` と systemd の `MemoryHigh=150M`・`MemoryMax=200M`
  で抑え、Prometheus と Grafana を押し出さないようにする。
- Prometheus のメトリクスは今は取らない。AdGuard Home に Prometheus 形式の出口がなく、
  取るには管理 API の認証情報を収集スクリプトに持たせる必要がある。件数やブロック率は
  AdGuard Home の管理画面で見る。

## 検討した選択肢

- ルーターの DNS を Pi に向ける: 家中に効くが、望んだ範囲より広い。Pi が止まると
  家の全員の名前解決が止まる。
- Mac など各デバイスの DNS を手で Pi に向ける: tailnet の設定は要らないが、外出先では
  Pi の LAN アドレスに届かない。デバイスごとの手間もある。
- Pi-hole: 定番で、v6 から Web サーバーも内蔵になった。ただ上流に DoH を使うには
  cloudflared などをもう 1 つ常駐させる必要がある。AdGuard Home は 1 つのバイナリで
  DoH の上流と端末ごとの設定まで持つ。
- 公式のインストールスクリプト（`curl ... | sh`）: 手早いが、取ってきたものを確かめずに
  root で動かす。自分で更新するので、ほかのロールと同じ「確かめてから入れる」に揃わない。
- Docker イメージ: ADR-0001 と同じ理由（デーモンのメモリ、自動セキュリティ更新から外れる）。
- tailnet のネームサーバーに公開リゾルバーも並べて、Pi が止まったときの予備にする:
  Tailscale は複数のネームサーバーに同時に聞いて一番速い答えを使うので、公開リゾルバーの
  答えが勝つとブロックが効かない。予備は置かない。
- NextDNS など外部の DNS フィルターを tailnet に設定する: Pi は要らないが、問い合わせが
  外部サービスに集まり、無料枠の件数制限もある。

## 影響

- メモリの見込み: AdGuard Home は既定のフィルター 1 本で 50〜100MiB 程度と見ている
  （実測はまだ）。ADR-0001 の実測では使用中が約 560MiB だったので、入れたあとも
  使えるメモリは 200MiB 前後以上残る見込み。導入後に「監視スタック自身のメモリ」と
  `node_memory_MemAvailable_bytes` を見て、ADR-0001 の「見直しの条件」に当たらないか
  確かめる。フィルターを増やすとメモリも増えるので、足すときは様子を見ながら 1 本ずつ。
- Pi が止まると、tailnet の DNS を Pi に向けているデバイスは名前解決ができなくなる。
  そのときはデバイスの Tailscale を切るか、管理画面で「Override DNS servers」を
  オフにすれば、デバイスはもとの DNS に戻る。スマホの Tailscale を切っている間は
  ブロックも効かない。
- Android のプライベート DNS（DNS over TLS）や、ブラウザの「セキュア DNS」を
  使っているデバイスでは、それが Tailscale の DNS より優先されてブロックが効かない。
- AdGuard Home の更新は自動では入らない。セキュリティ修正のリリースが出たら、
  `adguard_home_version` を上げる PR を出してプレイブックを流す。
- Pi の Tailscale のアドレスが変わると（デバイスを登録し直したときなど）、プレイブックが
  止まって知らせる。設定ファイルの `dns.bind_hosts` を直し、tailnet の DNS 設定の IP も
  替える。
- 管理画面のポート 8443 は tailnet の中だけ。Tailscale Funnel は使わない。

## 関連資料

- [ADR-0001: Prometheus と Grafana を Pi 上に直接入れ、Tailscale Serve で見る](0001-prometheus-grafana-on-device.md)
- [ADR-0002: サードパーティの APT 署名鍵は指紋を固定して確かめる](0002-pin-apt-signing-key-fingerprints.md)
- [AdGuard Home のリリースの確かめ方（Verify Releases）](https://github.com/AdguardTeam/AdGuardHome/wiki/Verify-Releases)
- [AdGuard Home の設定ファイル（Configuration）](https://github.com/AdguardTeam/AdGuardHome/wiki/Configuration)
- [DNS in Tailscale](https://tailscale.com/kb/1054/dns)
- [Tailscale Serve](https://tailscale.com/kb/1312/serve)
