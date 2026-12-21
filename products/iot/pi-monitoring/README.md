# Pi Monitoring

Raspberry Pi 3 Model B+（`my-rpi`）の状態を、ブラウザで開くダッシュボードで
見るための監視一式。電源の電圧低下、SoC 温度、CPU 制限、メモリ、microSD、
ネットワークをひと目で見られて、異常があればアラートとして出る。外の天気
（気温・湿度・気圧・風）も取り込み、Air Monitor の部屋の空気と並べられるようにする。

## Status

設定・ダッシュボード・導入用の Ansible プレイブックを作成済み。Pi への導入と
実機での確認はまだ。スマホへの通知は未着手（下の「この先」）。

## 構成

```
                         Pi（my-rpi）
 ┌───────────────────────────────────────────────────────────────┐
 │ vcgencmd ─▶ rpi_vcgencmd.py（15秒ごと）─▶ textfile ─┐          │
 │ Open-Meteo ─▶ outdoor_weather.py（15分ごと）─▶ textfile ┤      │
 │                                                    ▼          │
 │                     node_exporter 127.0.0.1:9100 ◀─ OS の値    │
 │                                │                               │
 │                                ▼                               │
 │      Prometheus 127.0.0.1:9090（30日保存・アラートルール）      │
 │                                │                               │
 │                                ▼                               │
 │           Grafana 127.0.0.1:3000（ダッシュボード）              │
 │                                ▲                               │
 │                 tailscale serve（HTTPS、tailnet 内だけ）        │
 └────────────────────────────────┼──────────────────────────────┘
                                  │
             Mac / スマホのブラウザ（Tailscale につないだ端末）
```

- どのサービスも `127.0.0.1` でしか待ち受けない。外からは Tailscale 経由の
  HTTPS だけで、ルーターのポートは開けない。
- 鍵は 2 重。Tailscale で入口を tailnet に絞ったうえで、Grafana 自身のパスワードでも
  サインインする。Pi 上のほかのプログラムが `127.0.0.1:3000` に届いても、パスワードが
  なければ入れない。
- 外の天気は Pi から Open-Meteo に HTTPS で取りに行く（出ていく通信だけ）。
- 決定の理由は [ADR-0001](docs/adr/0001-prometheus-grafana-on-device.md) と
  [ADR-0003](docs/adr/0003-outdoor-weather-from-open-meteo.md)。

## ダッシュボード

ホームに「Raspberry Pi」ダッシュボードが出る。

- いまの状態: 電源（電圧低下）、起動後の電圧低下の有無、SoC 温度、CPU、メモリ、
  発火中のアラート数
- 電源とファームウェア: 電圧低下・CPU 制限・温度制限のタイムライン、コア電圧
- CPU と温度: SoC 温度、CPU 使用率、CPU クロック、ロードアベレージ
- メモリとストレージ: メモリ、監視スタック自身のメモリ、microSD の使用率と読み書き、
  ネットワーク
- サービスとアラート: 稼働時間、監視対象の UP/DOWN、発火中のアラート一覧

「外の天気」ダッシュボード（天気の位置を設定したときだけ値が入る）:

- 外のいま: 気温、湿度、絶対湿度、天気、風、データの古さ
- 外の天気の推移: 気温・体感温度・露点、相対湿度、絶対湿度、気圧、風、降水量、雲量

部屋と外の湿り気は、相対湿度ではなく絶対湿度（g/m³）で比べる。外のほうが低ければ、
換気すると部屋が乾く。天気データは [Open-Meteo](https://open-meteo.com/)
（CC BY 4.0、日本では気象庁 MSM を元にしたモデル値）。

## アラート

| アラート                            | 条件                                 | 重要度             |
| ----------------------------------- | ------------------------------------ | ------------------ |
| RaspberryPiUnderVoltage             | 直近 5 分に電圧低下があった          | critical           |
| RaspberryPiUnderVoltageSinceBoot    | 起動後に 1 回でも電圧低下があった    | warning            |
| RaspberryPiThrottled                | CPU の制限が 5 分続いた              | warning            |
| RaspberryPiSocHot / SocCritical     | SoC が 70℃ 超を 5 分 / 80℃ 超を 1 分 | warning / critical |
| RaspberryPiCollectorStale / Missing | 電源・温度の収集が止まった           | warning            |
| HostMemoryLow                       | 使えるメモリ 10% 未満が 10 分        | warning            |
| HostRootFilesystemFull              | microSD の空き 15% 未満              | warning            |
| HostRootFilesystemReadOnly          | microSD が読み取り専用になった       | critical           |
| HostSystemdServiceFailed            | failed のサービスが 5 分             | warning            |
| HostClockNotSynchronised            | 時刻同期が 15 分止まった             | warning            |
| ScrapeTargetDown                    | 監視対象に 2 分届かない              | critical           |
| OutdoorWeatherStale                 | 外の天気が 1 時間取れていない        | warning            |

電源を交換したら Pi を再起動すると、起動後の電圧低下のアラートが消える。

## 導入

### 事前に一度だけ

1. Mac から `ssh my-rpi` で Pi に入れること。
2. Mac に uv があること（Ansible は `uvx` で一時的に動かす）。
3. Tailscale の管理画面の DNS ページで、MagicDNS と HTTPS Certificates を
   有効にする（`tailscale serve` の HTTPS に必要）。

### 外の天気の位置（任意）

外の天気を取るときだけ、プレイブックを流す前に Mac のシェルで位置を環境変数に入れる。
位置はこのリポジトリのどのファイルにも書かない。値は大まかで十分（送るときに小数第 1 位、
約 10 km に丸める）。

```sh
export PI_MONITORING_WEATHER_LATITUDE=<緯度>
export PI_MONITORING_WEATHER_LONGITUDE=<経度>
```

公開している dotfiles（`.zshrc` など）には書かず、コミットされない場所に置く。
環境変数がなければ、プレイブックは天気のロールを飛ばし、最後にそう表示する
（すでに Pi に入っている設定はそのまま動き続ける）。位置を変えるときは、新しい値を
入れてプレイブックを流し直す。

### 実行

Mac で、このリポジトリのルートから:

```sh
cd products/iot/pi-monitoring/ansible
uvx --from ansible-core ansible-playbook site.yml --ask-become-pass
```

`BECOME password` には Pi の sudo パスワードを入れる。

Pi に Tailscale がなければ、プレイブックが Tailscale 公式の APT リポジトリから
入れる（以後は unattended-upgrades で更新される）。署名鍵は指紋を確かめてから
使う（下の「署名鍵の指紋」）。Tailscale へのログインだけは手作業なので、初回は
ログインしていないと言って止まる。そのときは Pi で次を実行し、
表示された URL を開いて Mac と同じ Tailscale アカウントでログインしてから、
同じプレイブックをもう一度流す。

```sh
ssh my-rpi
sudo tailscale up
```

tailnet の HTTPS Certificates がオフのときも、その旨を出して止まる。

最後に表示される `https://my-rpi.<tailnet名>.ts.net/` を、Tailscale につないだ
Mac やスマホで開く。同じコマンドは何度流しても同じ状態になる（設定を変えたときも
これで反映する）。

### 初回のサインイン

1. Pi で `sudo cat /etc/grafana/initial-admin-password.env` を実行し、`GF_SECURITY_ADMIN_PASSWORD=` のうしろの文字列を控える。
2. ブラウザで、ユーザー名 `admin` とそのパスワードでサインインする。
3. 右上のプロフィール → Change password で自分のパスワードに変え、ブラウザか
   パスワードマネージャーに保存する。
4. Pi で `sudo rm /etc/grafana/initial-admin-password.env` を実行して消す
   （次にプレイブックを流すと新しいファイルが置かれるが、Grafana はデータベースを作るときにしか使わないので影響しない）。

### 動作確認（Pi 上）

```sh
systemctl status prometheus prometheus-node-exporter grafana-server rpi-vcgencmd-textfile.timer
cat /var/lib/prometheus/node-exporter/rpi_vcgencmd.prom
systemctl status outdoor-weather-textfile.timer
cat /var/lib/prometheus/node-exporter/outdoor_weather.prom
tailscale serve status
```

## 運用メモ

- 保存期間は 30 日、上限 2GB（`ansible/group_vars/pi_monitoring.yml`）。
- 管理者のパスワードを忘れたら、Pi で
  `sudo grafana cli --homepath /usr/share/grafana --config /etc/grafana/grafana.ini admin reset-admin-password <新しいパスワード>`
  を実行する。
- 外す: `sudo tailscale serve reset` のあと
  `sudo apt purge grafana prometheus prometheus-node-exporter`、
  `/etc/systemd/system/rpi-vcgencmd-textfile.*`、`/etc/systemd/system/outdoor-weather-textfile.*`、
  `/etc/pi-monitoring/` と各 `.service.d/pi-monitoring.conf` を削除。
- 外の天気だけ止める: `sudo systemctl disable --now outdoor-weather-textfile.timer` のあと
  `/var/lib/prometheus/node-exporter/outdoor_weather.prom` と `/etc/pi-monitoring/outdoor-weather.env` を消す。

## 署名鍵の指紋

Grafana と Tailscale の APT リポジトリの署名鍵は、プレイブックを流すたびに
Pi が配布元から取り直し、`gpg` で主鍵の指紋を読んで、決めておいた指紋と
完全に一致したときだけ `/etc/apt/keyrings/` に置く。一致しなければ鍵を置かずに
止まる。配布元で鍵がすり替えられても、黙って信用することはない（決定の理由は
[ADR-0002](docs/adr/0002-pin-apt-signing-key-fingerprints.md)）。

| 鍵        | 指紋                                       | 指紋の出どころ                                                                |
| --------- | ------------------------------------------ | ----------------------------------------------------------------------------- |
| Grafana   | `B53AE77BADB630A683046005963FA27710458545` | `https://apt.grafana.com/` と Grafana の鍵ローテーションの告知（2023-08-24）  |
| Tailscale | `2596A99EAAB33821893C0A79458CA832957F5868` | 公式の掲載なし。2026-12-20 に `pkgs.tailscale.com` から取った鍵を固定（TOFU） |

指紋は `ansible/roles/grafana/vars/main.yml` と
`ansible/roles/tailscale/vars/main.yml` にある。

- 有効期限の延長: Grafana の鍵は 2027-08-22 に期限が来る。Grafana は同じ鍵の
  期限を延ばして配り直す（指紋は変わらない）ので、指紋の変更は要らない。Pi の鍵は
  プレイブックを流したときだけ更新されるので、期限が近づいたら（または
  `apt update` が `EXPKEYSIG` を出したら）プレイブックをもう一度流す。
- 鍵の入れ替え（ローテーション）: プレイブックが指紋の不一致で止まったら、まず
  配布元の公式の告知で新しい鍵の指紋を確かめる。告知が見つからないときは、
  すり替えを疑って流さない。確かめられたら vars の指紋を新しいものに替え、PR で
  変更する。配布元が新旧の鍵を 1 つのファイルで配る移行期間は、両方の指紋を
  並べる。

## この先

- スマホ通知: Alertmanager を足し、Air Monitor と同じ ntfy に送る。
- Air Monitor が `/metrics` を出したら、`prometheus/prometheus.yml` にジョブを足し、
  CO2 のパネルを加える。「外の天気」ダッシュボードに、部屋と外の気温・絶対湿度を
  重ねたパネルを足す。

## 開発

- 収集スクリプトのテスト、ダッシュボードとルールの整合チェックは pytest
  （リポジトリの CI の `test` ジョブ）で走る。
- `promtool check config`・`promtool test rules`・`ansible-lint` は
  `.github/workflows/ci-pi-monitoring.yml` で走る。
