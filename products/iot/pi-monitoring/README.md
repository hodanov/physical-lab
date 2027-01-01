# Pi Monitoring

Raspberry Pi 3 Model B+（`my-rpi`）の状態を、ブラウザで開くダッシュボードで
見るための監視一式。電源の電圧低下、SoC 温度、CPU 制限、メモリ、microSD、
ネットワークをひと目で見られて、異常があればアラートとして出る。外の天気
（気温・湿度・気圧・風）と、Air Monitor が測る部屋の CO2・室温・湿度も取り込み、
並べて見られる。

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
 │ SCD40 ─I2C▶ airmon 127.0.0.1:9101（5秒ごと）─┐                  │
 │                                ▼             ▼                  │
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

- いまの状態: 電源（電圧低下）、起動後の電圧低下の有無、自動更新が前回成功してからの時間、
  SoC 温度、CPU、メモリ、発火中のアラート数
- 電源とファームウェア: 電圧低下・CPU 制限・温度制限のタイムライン、コア電圧
- CPU と温度: SoC 温度、CPU 使用率、CPU クロック、ロードアベレージ
- メモリとストレージ: メモリ、監視スタック自身のメモリ、microSD の使用率と読み書き、
  ネットワーク
- サービスとアラート: 稼働時間、監視対象の UP/DOWN、発火中のアラート一覧

「外の天気」ダッシュボード（天気の位置を設定したときだけ値が入る）:

- 外のいま: 気温、湿度、絶対湿度、天気、風、データの古さ
- 外の天気の推移: 気温・体感温度・露点、相対湿度、絶対湿度、気圧、風、降水量、雲量

「部屋の空気」ダッシュボード（Air Monitor を有効にしたときだけ値が入る）:

- 部屋のいま: CO2、室温、湿度、絶対湿度、データの古さ
- 部屋の空気の推移: CO2（1000 ppm の線つき）、室温と外の気温、部屋と外の絶対湿度、相対湿度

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
| HostAutomaticUpdatesStale           | 自動更新が 7 日成功していない        | warning            |
| HostClockNotSynchronised            | 時刻同期が 15 分止まった             | warning            |
| ScrapeTargetDown                    | 監視対象に 2 分届かない              | critical           |
| OutdoorWeatherStale                 | 外の天気が 1 時間取れていない        | warning            |
| RoomCo2High                         | 部屋の CO2 1000 ppm 以上が 5 分      | warning            |
| AirMonitorStale                     | 部屋の空気が 2 分読めていない        | warning            |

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
（すでに Pi に入っている設定はそのまま動き続ける。ただし `textfile_directory` を
変えた回だけは、位置を入れて流さないと天気が古い場所に書かれ続ける）。位置を
変えるときは、新しい値を入れてプレイブックを流し直す。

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
cat /run/pi-monitoring-textfile/rpi_vcgencmd.prom
cat /run/pi-monitoring-textfile/apt_periodic.prom
systemctl status outdoor-weather-textfile.timer
cat /run/pi-monitoring-textfile/outdoor_weather.prom
tailscale serve status
```

## 部屋の空気（Air Monitor）

同じプレイブックで、Air Monitor の `airmon` を Pi に入れて常に動かす
（`group_vars` の `air_monitor_enabled`、SCD40 をつないだ 2026-12-23 から `true`）。
センサーを外すときは `false` にする。つないでいないまま有効にすると、`airmon` が
再起動を繰り返して「監視対象に届かない」アラートが出る。

- `airmon` はプレイブックを流す Mac で Go からビルドして Pi に送る（Mac に
  `mise install` で Go が入っていること）。
- I2C がオフなら `raspi-config` でオンにする（再起動は要らない）。
- `airmon` は systemd のサービス `air-monitor` として、毎回ちがう一時ユーザーで動く。
  触れるデバイスは I2C バスだけで、`127.0.0.1:9101/metrics` でしか待ち受けない。
- Prometheus のジョブは `scrape.d/air-monitor.yml` として、有効にしたときだけ置く。

配線と、部品が届いた日の手順は [Air Monitor の README](../air-monitor/README.md) にある。

動作確認（Pi 上）:

```sh
systemctl status air-monitor
curl -s http://127.0.0.1:9101/metrics
```

外す: `sudo systemctl disable --now air-monitor` のあと
`/etc/systemd/system/air-monitor.service`、`/usr/local/libexec/pi-monitoring/airmon`、
`/etc/prometheus/pi-monitoring/scrape.d/air-monitor.yml` を消し、`sudo systemctl restart prometheus`。
`air_monitor_enabled` を `false` に戻す。

## 広告ブロック（AdGuard Home）

同じプレイブックで AdGuard Home も入る（`group_vars` の `adguard_home_enabled`）。
Tailscale につないだデバイスだけが、Pi を DNS として使って広告とトラッカーを
ブロックする。家のルーターや LAN のほかの機器には影響しない。決定の理由は
[ADR-0005](docs/adr/0005-adguard-home-over-tailscale.md)。

- DNS は `127.0.0.1` と Pi の Tailscale のアドレスだけで待ち受ける。LAN には出ない。
- 管理画面は `https://my-rpi.<tailnet名>.ts.net:8443/`（tailnet の中だけ）。
- バイナリは GitHub の公式リリースを取り、AdGuard の署名を確かめてから入れる。
  そのあとは Pi のタイマーが毎朝、新しい安定版を確かめて自動で上げる
  （下の「自動更新」）。
- 上流は Quad9 の DoH、届かないときだけ Cloudflare の DoH。管理画面の
  「設定 → DNS 設定」で変えられる（プレイブックは最初の 1 回しか設定を書かない）。
- Pi 自身は tailnet の DNS を使わず、LAN の DNS のまま（AdGuard Home が止まっても
  Pi の更新は止まらない）。

### 初回のサインイン

1. Pi で `sudo cat /etc/adguard-home/initial-admin-password` を実行して控える。
   乱数で作った長いパスワードなので、そのままパスワードマネージャーに保存して使ってよい。
2. 管理画面にユーザー名 `admin` とそのパスワードでサインインする。
3. 保存できたら、Pi で `sudo rm /etc/adguard-home/initial-admin-password` を実行して消す
   （次にプレイブックを流すと新しいファイルが置かれるが、設定ファイルがあるあいだは
   使われない）。

パスワードを替えたい・忘れたときは、Pi で次を実行する（AdGuard Home は動いている
あいだ設定ファイルを書き戻すので、必ず止めてから編集する）。

```sh
sudo systemctl stop adguard-home
htpasswd -nBC 10 admin            # 新しいパスワードを 2 回入れ、: のうしろを控える
sudo nano /var/lib/adguard-home/AdGuardHome.yaml   # users の password を置き換える
sudo systemctl start adguard-home
```

### まず 1 台で試す

tailnet 全体に配る前に、Mac 1 台で確かめる。Pi の Tailscale IPv4 はプレイブックの
最後に表示される（Pi で `tailscale ip -4` でも出る）。

```sh
dig @<PiのTailscale IPv4> example.com          # 普通に答えが返る
dig @<PiのTailscale IPv4> doubleclick.net      # 0.0.0.0 が返ればブロックできている
```

続けて Mac の「システム設定 → ネットワーク → Wi-Fi → 詳細 → DNS」で DNS サーバーを
Pi の Tailscale IPv4 だけにし、しばらくブラウズする。管理画面の「クエリログ」に
Mac の Tailscale のアドレスから問い合わせが並び、困ることがなければ次へ進む。
試したあとは Mac の DNS 設定をもとに戻す（次の Tailscale の設定で配られる）。

### tailnet に配る（Tailscale の管理画面）

1. Tailscale の管理画面の **DNS** ページを開く。MagicDNS はオンのまま。
2. **Nameservers** の **Add nameserver** から **Custom** を選び、Pi の Tailscale
   IPv4（`100.` で始まるもの）を入れて保存する。ほかのグローバルネームサーバーは
   置かない（Tailscale は複数に同時に聞いて速い答えを使うので、公開リゾルバーが
   あるとブロックが効かない）。
3. **Override DNS servers** をオンにする。これで tailnet のデバイスは、家でも外でも
   Pi に聞くようになる。
4. アクセス制御（ACL）を絞っているときは、デバイスから Pi の 53 番（UDP/TCP）に
   届くようにする。既定のポリシーならそのままでよい。

Mac の Tailscale アプリでは「Use Tailscale DNS settings」がオンになっていること。
スマホは Tailscale をオンにしている間だけ効く。

### 自動更新

毎朝 5:00〜5:30 に `adguard-home-update.timer` が動き、新しい安定版があれば入れる。
決定の理由は [ADR-0006](docs/adr/0006-adguard-home-auto-update.md)。

| 新しい版                   | いつ入るか                           |
| -------------------------- | ------------------------------------ |
| パッチ（1.0.3 → 1.0.4）    | 公開から 3 日たった次の朝            |
| マイナー（1.0.x → 1.1.0）  | 公開から 14 日たった次の朝           |
| メジャー（1.x → 2.0.0）    | 入れない。公開から 14 日後に知らせる |
| ベータ版・リリース候補など | 入れない                             |

- AdGuard の署名が合ったものだけを入れ、切り替えたあと DNS が答えるかを確かめる。
  2 分たっても答えなければ、設定ファイルごと前の版に戻し、その版は飛ばして次の
  リリースを待つ。切り替えのあいだ DNS は数秒、戻すときは 2〜3 分止まる。
- 人の確認が要るとき（前の版に戻した、署名が合わない、メジャー版が出た、更新の前から
  DNS が答えない、GitHub に届かない状態が続く）は `adguard-home-update.service` が
  failed になり、`HostSystemdServiceFailed` のアラートが出る。理由はログに書いてある。
- プレイブックを流しても版は変わらない。`adguard_home_initial_version` を使うのは
  最初に入れるときだけ。

いますぐ確かめる（入れるべき版があればそのまま更新する）:

```sh
sudo systemctl start adguard-home-update
journalctl -u adguard-home-update -n 20 --no-pager
readlink /opt/adguard-home/current          # 使っている版
systemctl list-timers adguard-home-update   # 次に動く時刻
```

待たずに入れる、またはリリースノートを読んでメジャー版に上げる（署名と DNS の確認、
だめなら戻すところは同じ）:

```sh
sudo /usr/local/libexec/pi-monitoring/adguard_home_update.py @/etc/adguard-home/update.args --to v2.0.0
```

DNS は答えるのに使っていて困る版から、手で 1 つ前に戻す（例は 1.0.4 → 1.0.3。
`held-version` に書いた版は飛ばし、次のリリースから自動更新に戻る。それまでは更新の
サービスが failed になり、飛ばしていることを知らせる）:

```sh
sudo systemctl stop adguard-home
sudo install -o adguardhome -g adguardhome -m 600 \
  /opt/adguard-home/v1.0.3/AdGuardHome.yaml /var/lib/adguard-home/AdGuardHome.yaml
sudo ln -sfn /opt/adguard-home/v1.0.3 /opt/adguard-home/current
echo v1.0.4 | sudo tee /opt/adguard-home/held-version
sudo systemctl start adguard-home
```

自動更新を止める: `sudo systemctl disable --now adguard-home-update.timer`（プレイブックを
流すとまた有効になる）。

### 困ったとき

- Pi が止まって名前解決ができない: デバイスの Tailscale を切るか、管理画面で
  **Override DNS servers** をオフにする。デバイスはもとの DNS に戻る。
- 特定のサイトが壊れる: 管理画面の「クエリログ」でブロックされたドメインを探し、
  「ブロック解除」を押す。
- 状態の確認（Pi 上）: `systemctl status adguard-home`、`journalctl -u adguard-home`。
- 更新が失敗したと出た: `journalctl -u adguard-home-update -n 20` に理由が出る。署名鍵の
  期限切れなら、プレイブックを流すと新しい期限の鍵に入れ替わる。
- 外す: `sudo tailscale serve --https=8443 off`、
  `sudo systemctl disable --now adguard-home-update.timer adguard-home`、
  `/etc/systemd/system/adguard-home.service`、`/etc/systemd/system/adguard-home-update.*`、
  `/usr/local/libexec/pi-monitoring/adguard_home_update.py`、`/opt/adguard-home/`、
  `/var/lib/adguard-home/`、`/etc/adguard-home/` を削除し、`group_vars` の
  `adguard_home_enabled` を `false` にする。Tailscale の管理画面のネームサーバーも外す。

## 自動更新の見張り

見張るのは apt で入れたもの（OS、Grafana、Tailscale など）の自動更新。AdGuard Home は
別の仕組みで更新し、失敗すると `HostSystemdServiceFailed` のアラートが出る
（上の「広告ブロック（AdGuard Home）」）。

Debian の自動更新は、失敗してもサービスが成功扱いで終わるので、failed のサービスを
見るアラートには出ない。代わりに、成功したときだけ OS が付ける印（`/var/lib/apt/periodic/`
のファイルの日時）を 1 時間ごとに読み、前回の成功からの時間をダッシュボードに出す。

| 表示 | step      | 印              | 意味                                                           |
| ---- | --------- | --------------- | -------------------------------------------------------------- |
| 確認 | `update`  | `update-stamp`  | 更新があるかを、全部の配布元に聞けた                           |
| 適用 | `upgrade` | `upgrade-stamp` | 更新を入れる処理が最後まで成功した（入れるものがない日も含む） |

どちらも 1 日 1 回は動く。2 日を超えるとパネルがオレンジ、7 日を超えると赤になって
アラートが出る。印がまだないときは「記録なし」と出て、1 時間続くとアラートになる。

apt は、配布元に届かないときや署名鍵が期限切れのときも、手元に前回の一覧があれば
警告だけで成功扱いにする。これだと「確認」が止まったことに気づけないので、
`apt-daily.service` にだけ `APT::Update::Error-Mode "any"` を渡し、配布元が 1 つでも
だめなら失敗にしている。ほかの配布元の更新はそのまま続く。システム全体に入れないのは、
期限切れの鍵を直すためのプレイブックまで止まるから。

アラートが出たら、Pi で原因を見る。

```sh
sudo apt update  # 確認: 失敗した配布元と理由が出る
sudo tail -n 40 /var/log/unattended-upgrades/unattended-upgrades.log  # 適用
systemctl list-timers 'apt-daily*'
```

`EXPKEYSIG` が出たら下の「署名鍵の指紋」のとおりプレイブックを流し直す。直したあと
すぐ表示に反映するには、Pi で次を実行する（待っていても次の自動更新で消える）。

```sh
sudo systemctl start apt-daily.service && sudo systemctl start apt-daily-upgrade.service
sudo systemctl start apt-periodic-textfile.service
```

- 出ないもの: 設定ファイルの確認待ちや hold で特定のパッケージだけ見送られている、
  配布元の登録や許可（`Origins-Pattern`）が外れている、配布元が新しい版を出していない。
  どれも自動更新の処理としては成功する。
- 1 週間以上電源を切っていたあとは、最初の更新が終わるまで（長くて半日ほど）アラートが出る。

## 運用メモ

- 保存期間は 30 日、上限 2GB（`ansible/group_vars/pi_monitoring.yml`）。
- 収集スクリプトが書く `.prom` ファイルは、microSD ではなくメモリ上の
  `/run/pi-monitoring-textfile/` に置く（15 秒ごとに書き直すため）。再起動で消えるが、
  ディレクトリは起動のたびに `/etc/tmpfiles.d/pi-monitoring.conf` が作り直し、電源と
  温度は十数秒、外の天気は 3 分ほどで次の値が入る。過去の値は Prometheus が持っている。
- 管理者のパスワードを忘れたら、Pi で
  `sudo grafana cli --homepath /usr/share/grafana --config /etc/grafana/grafana.ini admin reset-admin-password <新しいパスワード>`
  を実行する。
- 外す: `sudo tailscale serve reset` のあと
  `sudo apt purge grafana prometheus prometheus-node-exporter`、
  `/etc/systemd/system/rpi-vcgencmd-textfile.*`、`/etc/systemd/system/outdoor-weather-textfile.*`、
  `/etc/systemd/system/apt-periodic-textfile.*`、`/etc/systemd/system/apt-daily.service.d/pi-monitoring.conf`、
  `/etc/tmpfiles.d/pi-monitoring.conf`、`/etc/pi-monitoring/` と各 `.service.d/pi-monitoring.conf` を削除。
- 外の天気だけ止める: `sudo systemctl disable --now outdoor-weather-textfile.timer` のあと
  `/run/pi-monitoring-textfile/outdoor_weather.prom` と `/etc/pi-monitoring/outdoor-weather.env` を消す。

## 部屋の液晶（任意）

机の上の 16 文字 × 2 行の液晶に、CO2・室温・湿度と Pi の温度を出す（`group_vars` の
`room_display_enabled`、初期値は `false`）。Air Monitor が有効なことが前提。配線、試す順番、
設定、外し方は [部屋の液晶](docs/room-display.md) にある。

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

- スマホ通知: Alertmanager を足し、RoomCo2High（換気して）などを ntfy に送る。

## 開発

- 収集スクリプトのテスト、ダッシュボードとルールの整合チェックは pytest
  （リポジトリの CI の `test` ジョブ）で走る。
- `promtool check config`・`promtool test rules`・`ansible-lint` は
  `.github/workflows/ci-pi-monitoring.yml` で走る。
