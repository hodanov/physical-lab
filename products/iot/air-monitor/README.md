# Air Monitor

部屋の CO2・温度・湿度を測って、空気がこもってきたらスマホに「換気して」と
知らせる卓上モニター。眠っていた Raspberry Pi 3 Model B+ を使う。

## Status

2026-12-23 に SCD40 を Pi につなぎ、`airmon` で CO2・室温・湿度が 5 秒ごとに
読めることを確かめた（M1）。Pi で常に動かして Prometheus と Grafana に出す仕組み
（M2・M3）は `air_monitor_enabled: true` でプレイブックから入る。スマホへの通知はまだ。

## 仕様

- 本体: Raspberry Pi 3 Model B+（RAM 1GB）+ Raspberry Pi OS Lite (64-bit, trixie)
- センサー: M5Stack の CO2 ユニット（Sensirion SCD40、光音響 NDIR）。CO2・温度・湿度を I2C で読む
  （部品は [BOM](bom/parts.md)）
- ソフトウェア: Go の常駐プログラム `airmon`。5 秒ごとに読み取り、最新の値を
  `127.0.0.1:9101/metrics` で出す
- 記録と表示: Pi で動いている pi-monitoring の Prometheus に取り込み、Grafana の
  「部屋の空気」ダッシュボードで外の天気と並べて見る。Tailscale 経由でだけ見る
  （[ADR-0002](docs/adr/0002-reuse-pi-monitoring-prometheus-grafana.md)）
- 換気の合図: CO2 が 1000 ppm 以上のまま 5 分たつとアラート「RoomCo2High」が出る。
  スマホへの通知は pi-monitoring に Alertmanager と ntfy を足すときに入れる
- 机の上の信号機: CO2 をフルカラー LED 1 個の色（青→緑→黄→赤）で見せる。部品・配線・作り方は
  [CO2 信号機](docs/co2-signal.md)

## 配線

M5Stack の CO2 ユニット（SCD40）を、HY2.0-4P（Grove 互換）- デュポン変換
ケーブルのメス側で Pi の GPIO ヘッダへつなぐ。ユニットは 5 V を受けて内蔵の
DC-DC で 3.3 V に下げ、I2C の信号は 3.3 V で動く。そのため電源は Pi の 5 V
ピンからとり、SDA と SCL はそのまま Pi の I2C ピンへつなぐ。

| ユニット側（ケーブル色） | Pi 3B+ のピン     |
| ------------------------ | ----------------- |
| GND（黒）                | 6（GND）          |
| 5V（赤）                 | 2（5V）           |
| SDA（黄）                | 3（GPIO2 / SDA1） |
| SCL（白）                | 5（GPIO3 / SCL1） |

I2C アドレスは `0x62`。赤を 3.3 V ピンにつながないこと（内蔵 DC-DC が想定する
入力より低い）。センサーは Pi 本体の熱を拾うので、ケーブルの長さぶん（20 cm）は
離して置く。

Pi 本体の電源が弱いと低電圧になり（`vcgencmd get_throttled` が `0x50005` など）、
動作が不安定になる。3B+ 用の 5V/3A アダプターを使う。

## ケース

Pi は市販のアルミケースに入れ、センサーとフルカラー LED は 3D プリントした
ケースに入れる。センサーケースの発注データ（STL・STEP）と素材、組み立てに使う
ネジは [manufacturing/dmm-make/rev-a](manufacturing/dmm-make/rev-a/notes.md) にある。

## セットアップ

1. Raspberry Pi Imager で Raspberry Pi OS Lite (64-bit) を書き込む。カスタマイズで
   ホスト名、ユーザー、Wi-Fi、タイムゾーン（Asia/Tokyo）を設定し、SSH は公開鍵
   認証のみにする。
2. 起動後に更新し、I2C を有効にする。

   ```sh
   sudo apt update && sudo apt full-upgrade -y
   sudo apt install -y i2c-tools
   sudo raspi-config nonint do_i2c 0
   sudo reboot
   ```

3. センサーが見えることを確かめる。表に `62` が出れば OK。

   ```sh
   i2cdetect -y 1
   ```

4. ルーターのポートは開けない。外から見るときは Pi に Tailscale を入れる。

## M1: 値を表示する

Mac でクロスコンパイルして Pi へ送る。

```sh
cd software
GOOS=linux GOARCH=arm64 go build -o airmon ./cmd/airmon
scp airmon <user>@<pi-host>:~/
ssh <user>@<pi-host> ./airmon
```

起動から最初の値が出るまで約 5 秒かかる。`Ctrl-C` で止めると、センサーの
周期測定も止める。

## テスト

```sh
cd software
go test -race -cover ./...
```

カバレッジは全体で 80% 以上を保つ。センサーとのやりとり（`internal/scd4x`）は
偽のバスで、測定ループ（`cmd/airmon` の `monitor`）は偽のセンサーで確かめる。
次の部分は実機がないと意味のあるテストにならないので、ユニットテストの対象に
しない。

- `main` と、`run` が I2C バスを開けたあとの処理: 本物の `/dev/i2c-1` が要る
- `i2c.Open` が成功する経路と、書き込みが途中で切れる経路: 本物の i2c-dev が要る

これらは Pi に SCD40 をつないで `airmon` を動かして確かめる。

## Pi で常に動かす

Pi への導入は pi-monitoring のプレイブックがする（[Pi Monitoring の README](../pi-monitoring/README.md)
の「部屋の空気」）。`airmon` を systemd のサービスとして動かし、`127.0.0.1:9101/metrics`
の値を Prometheus が取り込み、Grafana の「部屋の空気」ダッシュボードに出す。
CO2 が 1000 ppm 以上のまま 5 分たつと、アラート「RoomCo2High」が出る。

```sh
airmon -bus /dev/i2c-1 -listen 127.0.0.1:9101 -print=false
```

## 部品が届いた日のチェックリスト

1. Pi をシャットダウンする（`sudo shutdown -h now`）。新しい 5V/3A アダプターに
   差し替える。
2. 電源を抜いたまま、上の「配線」のとおり 4 本つなぐ。赤は 2 番（5V）。
3. テスターがあれば、ユニットだけに 5V をつないだ状態で SDA（黄）と GND（黒）の間が
   約 3.3 V なのを確かめる。5 V 近く出たら Pi につながない。
4. 起動して、電圧不足が消えたかを見る。`vcgencmd get_throttled` が `throttled=0x0`
   なら OK。Grafana の「Raspberry Pi」でも電源が緑になる。
5. I2C を有効にして（下の「セットアップ」2）、`i2cdetect -y 1` に `62` が出るのを見る。
6. `ssh my-rpi ./airmon` で値が 5 秒ごとに出るのを見る（M1 の手順）。息を
   吹きかけると CO2 が上がる。
7. `ansible/group_vars/pi_monitoring.yml` の `air_monitor_enabled` を `true` にして
   プレイブックを流す。Grafana の「部屋の空気」に値が入れば完了。

## マイルストーン

1. M1: センサーの値をターミナルに表示する（2026-12-23 に実機で確認）
2. M2: systemd で常駐させ、Prometheus に取り込む。CO2 が高いとアラートを出す
   （作成済み、実機未確認）。スマホへの通知は pi-monitoring の Alertmanager で足す
3. M3: Grafana の「部屋の空気」ダッシュボードで、外の天気と並べて見る（作成済み）

## 勉強用の資料

作る予定はなく、仕組みを知るための設計。

- [PWM を使わずに LED の明るさを変える回路](docs/studies/led-constant-current/README.md)

## 秘密情報

このリポジトリは公開している。ntfy のトピック名（知っていれば誰でも通知を
読める）や Tailscale の認証キーはコミットせず、`.env` か環境変数で渡す。
