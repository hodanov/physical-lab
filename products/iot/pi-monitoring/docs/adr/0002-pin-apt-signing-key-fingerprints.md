# ADR-0002: サードパーティの APT 署名鍵は指紋を固定して確かめる

- 状態: 提案
- 日付: 2026-12-20

## 背景

Grafana と Tailscale は、それぞれの APT リポジトリから入れている（ADR-0001）。
APT はパッケージの署名を確かめるが、その署名を確かめる鍵は、プレイブックが
`deb822_repository` の `signed_by` に URL を渡し、流すたびに配布元から
取ってきていた。配布元のサーバーで鍵がすり替えられると、その鍵をそのまま
信用してしまい、気づく手段がない。

## 決定

- サードパーティの APT 署名鍵は、`verified_apt_key` ロールで入れる。Pi が
  配布元から鍵を一時ディレクトリに取り、`gpg --show-keys` で主鍵の指紋を読み、
  ロールの vars に書いた指紋の集合と完全に一致したときだけ
  `/etc/apt/keyrings/<名前>.asc` に置く。一致しなければプレイブックを止める。
- `deb822_repository` の `signed_by` には、その確認済みのファイルを指定する。
- 指紋は配布元の公式の掲載から取り、出どころを vars のコメントと README に書く。
  公式の掲載がない配布元（Tailscale）は、初回に取った鍵の指紋を固定する
  （TOFU）。
- Grafana は旧鍵と失効証明書も入った `gpg-full.key` ではなく、公式の Debian 手順と
  同じ、現行の鍵だけの `gpg.key` を使う。

## 検討した選択肢

- 鍵ファイルをリポジトリにコミットし、CI で指紋を確かめる: ネットワークに
  頼らず差分で見えるが、配布元が有効期限を延ばすたびにファイルを差し替える
  必要がある（Grafana の鍵は 2027-08-22 に期限が来る）。指紋だけを固定すれば、
  期限の延長は指紋が変わらないので自動で取り込める。
- パッケージや鍵ファイルの SHA-256 を固定する: 期限の延長や署名の追加でも
  ファイルのハッシュが変わり、そのたびに止まる。鍵の同一性を表すのは指紋なので、
  指紋で確かめる。
- 指紋の計算を Mac 側の Python で行う: Pi に `gpg` を入れずに済むが、OpenPGP の
  解析を自前で持つことになる。Debian の `gpg` パッケージは小さく、標準の道具で
  確かめるほうが誤りにくい。

## 影響

- Pi に `gpg` パッケージが入る。鍵の確認は一時ディレクトリで行い、root の鍵束には
  何も加えない。
- 配布元が鍵を入れ替えると、プレイブックが止まる。公式の告知で新しい指紋を
  確かめてから vars を更新する（README の「署名鍵の指紋」）。
- Pi の鍵はプレイブックを流したときだけ更新される。期限の延長を取り込むには、
  期限の前にプレイブックを流す。
- 自動更新（unattended-upgrades）で Grafana と Tailscale を入れる方針は変えない。
  配布元のリポジトリそのものが乗っ取られる場合の対策にはならないが、脆弱性の
  修正をすぐ入れる利点を優先する。

## 関連資料

- [ADR-0001: Prometheus と Grafana を Pi 上に直接入れ、Tailscale Serve で見る](0001-prometheus-grafana-on-device.md)
- [Grafana Labs の APT リポジトリ](https://apt.grafana.com/)
- [Grafana の署名鍵ローテーションの告知](https://grafana.com/blog/2023/08/24/grafana-security-update-gpg-signing-key-rotation)
- [Tailscale のパッケージ](https://pkgs.tailscale.com/stable)
