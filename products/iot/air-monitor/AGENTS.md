# Air Monitor

## Product

A desk-side room air monitor: a Raspberry Pi 3 Model B+ reads CO2,
temperature, and humidity from an M5Stack CO2 Unit (Sensirion SCD40) and tells
the owner when to ventilate.

## Software

- `software/` is a Go module (`airmon`). Keep it standard-library first; add a
  dependency only when it saves real work (see `docs/adr/0001-*`).
- Target `GOOS=linux GOARCH=arm64` (Raspberry Pi OS Lite 64-bit). Code that
  touches `/dev/i2c-*` lives behind the `linux` build tag so the module still
  builds and tests on macOS.
- Keep sensor protocol logic (`internal/scd4x`) testable with a fake bus; do
  not require hardware in tests.
- `airmon -listen` serves the latest reading for Prometheus. Metric names are
  the `metric*` constants in `cmd/airmon/metrics.go`; the pi-monitoring tests
  read them, so keep them as plain string constants. The Pi deployment lives
  in `products/iot/pi-monitoring/ansible/roles/air_monitor`.
- Before finishing a change, run the repo-wide Go tasks from the repository
  root, and check the Pi build in `software/`:

  ```sh
  mise run go:lint
  mise run go:test
  GOOS=linux GOARCH=arm64 go build ./...
  ```

## Design constraints

- Measure with the SCD40 in periodic mode (one reading every 5 seconds).
- Power the M5Stack CO2 Unit from the Pi's 5 V pin (its on-board DC-DC makes
  3.3 V; I2C signals are 3.3 V, so SDA/SCL connect to the Pi directly). I2C
  address `0x62` on bus 1.
- Ventilation alert: CO2 above 1000 ppm for 5 minutes; clear below 800 ppm;
  at most one alert per 30 minutes.
- Never open router ports. Remote access goes through Tailscale only.
- This repository is public. Never commit ntfy topics, Tailscale keys, or
  other secrets; read them from the environment or an ignored `.env` file.
