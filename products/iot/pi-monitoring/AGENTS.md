# Pi Monitoring

## Product

Host monitoring for the Raspberry Pi 3 Model B+ (`my-rpi`, 1 GB RAM, Raspberry
Pi OS trixie): Prometheus, node_exporter, and Grafana run on the Pi, and a
small textfile collector adds firmware health (under-voltage, throttling, core
voltage). The dashboard is reached in a browser over Tailscale only. The same playbook also
runs AdGuard Home as the DNS ad and tracker filter for devices on the tailnet
(ADR-0005).

## Layout

- `prometheus/` — scrape configuration, alert rules, and `promtool` rule tests.
- `grafana/` — provisioned datasource, dashboard provider, and dashboard JSON.
- `collector/` — `rpi_vcgencmd.py` (firmware health, every 15 s),
  `outdoor_weather.py` (Open-Meteo current conditions, every 15 min), and
  `apt_periodic.py` (age of the automatic updates, every hour), each run by a
  systemd timer as the `prometheus` user and writing through
  `textfile.py`. Standard library only; they run on the Pi's Python 3.13.
- `collector/room_display.py` — a long-running service, not a collector: it shows
  airmon's reading and the SoC temperature on a 16x2 LCD (`docs/room-display.md`).
  The `room_display` role installs it when `room_display_enabled` is true and
  gives the LCD its own software I2C bus; keep it off the SCD40's bus.
- `collector/adguard_home_update.py` — not a collector either: a daily timer runs it
  as root to update AdGuard Home and to go back when a release does not answer DNS
  (ADR-0006).
- `ansible/` — the playbook that installs and configures everything,
  Tailscale included. Signing in to Tailscale (`tailscale up`) stays manual.
  The `air_monitor` role builds and runs `airmon` from
  `products/iot/air-monitor/software` when `air_monitor_enabled` is true.
- `prometheus/scrape.d/` — scrape jobs for optional products; a role installs
  its own file only when that product is on, so an off product never shows as
  a down target.

## Design constraints

- Everything listens on `127.0.0.1`. Grafana is published to the tailnet with
  `tailscale serve` (HTTPS); never open router ports or use Tailscale Funnel.
- Grafana keeps its own password login on top of Tailscale. Do not trust
  identity headers (auth proxy): anything on the Pi can reach `127.0.0.1:3000`
  and set them. Keep basic auth and sign-up off.
- Use Debian's `prometheus` and `prometheus-node-exporter` packages so
  unattended-upgrades keeps them patched. Configure them with systemd drop-ins,
  not by editing their conffiles.
- Collectors that run on the Pi use only the Python standard library on the
  system Python. Never add pip, venv, or `python3-*` dependencies; a collector
  that needs a third-party library is written in Go instead (ADR-0004).
- AdGuard Home answers DNS only on `127.0.0.1` and the Pi's Tailscale
  addresses, never on the LAN or `0.0.0.0`; its web UI listens on
  `127.0.0.1:3080` and is published with `tailscale serve` on port 8443. Never commit
  its password or hash.
- Only `adguard_home_update.py` installs AdGuard Home releases, on the first install
  too, and only when the signature checks out against the pinned AdGuard release key.
  Keep AdGuard Home's self-update off, and never let the playbook change the version
  of an existing install (ADR-0006).
- Collectors write their `.prom` files to `textfile_directory`, which stays on a
  tmpfs under `/run`. Never point it at the microSD: they are replaced every 15 s.
- Keep memory in mind: the Pi has 1 GB. Do not add containers or a second time
  series database without an ADR.
- Every `rpi_*`, `outdoor_*`, and `air_*` metric in the dashboards and rules
  must come from a collector or from the `metric*` constants in
  `air-monitor/software/cmd/airmon/metrics.go`;
  `tests/test_monitoring_config.py` checks this.
- The weather location comes only from the `PI_MONITORING_WEATHER_*`
  environment variables when the playbook runs. Never commit coordinates,
  place names, or examples near a real home, and never put them in metric
  labels; use placeholders in docs and arbitrary values in tests.
- This repository is public. Never commit tailnet names, Tailscale keys,
  notification topics, or the home location.
- Before finishing a change, run from the repository root:

  ```sh
  uv run ruff format --check . && uv run ruff check . && uv run mypy && uv run pytest
  ```

  and, when `promtool` is available:

  ```sh
  (cd products/iot/pi-monitoring/prometheus && promtool check config prometheus.yml && promtool test rules tests/*.yml)
  (cd products/iot/pi-monitoring/ansible && uvx --from ansible-lint ansible-lint --offline site.yml)
  ```
