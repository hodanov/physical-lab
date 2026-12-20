# Air Monitor

部屋の CO2・温度・湿度を測って、空気がこもってきたらスマホに「換気して」と
知らせる卓上モニター。眠っていた Raspberry Pi 3 Model B+ を使う。

## Status

部品を注文済み（2026-12-19、スイッチサイエンス）。最初のマイルストーン（M1）として、センサーの
値をターミナルに表示する Go の CLI（`software/`）を作成済み。実機での動作確認、
データ保存、通知、ダッシュボードは未着手。

## 仕様

- 本体: Raspberry Pi 3 Model B+（RAM 1GB）+ Raspberry Pi OS Lite (64-bit, trixie)
- センサー: M5Stack の CO2 ユニット（Sensirion SCD40、光音響 NDIR）。CO2・温度・湿度を I2C で読む
  （部品は [BOM](bom/parts.md)）
- ソフトウェア: Go の常駐プログラム `airmon`。5 秒ごとに読み取る
  （[ADR-0001](docs/adr/0001-go-daemon-sqlite-ntfy.md)）
- 通知: CO2 が 1000 ppm を 5 分続けて超えたら ntfy でスマホへ通知し、800 ppm を
  下回ったら解除する。同じ通知は 30 分に 1 回まで（M2）
- 表示: Pi 上の小さな Web ダッシュボード。Tailscale 経由でだけ見る（M3）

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

## マイルストーン

1. M1: センサーの値をターミナルに表示する（作成済み、実機未確認）
2. M2: SQLite に 1 分平均を保存し、ntfy で通知する。systemd で常駐させる
3. M3: Web ダッシュボードでグラフを見る。Tailscale から接続する

## 秘密情報

このリポジトリは公開している。ntfy のトピック名（知っていれば誰でも通知を
読める）や Tailscale の認証キーはコミットせず、`.env` か環境変数で渡す。
