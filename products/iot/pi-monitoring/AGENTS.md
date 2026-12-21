# Pi Monitoring

## Product

Host monitoring for the Raspberry Pi 3 Model B+ (`my-rpi`, 1 GB RAM, Raspberry
Pi OS trixie): Prometheus, node_exporter, and Grafana run on the Pi, and a
small textfile collector adds firmware health (under-voltage, throttling, core
voltage). The dashboard is reached in a browser over Tailscale only.

## Layout

- `prometheus/` — scrape configuration, alert rules, and `promtool` rule tests.
- `grafana/` — provisioned datasource, dashboard provider, and dashboard JSON.
- `collector/` — `rpi_vcgencmd.py`, run by a systemd timer as the
  `prometheus` user. Standard library only; it runs on the Pi's Python 3.13.
- `ansible/` — the playbook that installs and configures everything,
  Tailscale included. Signing in to Tailscale (`tailscale up`) stays manual.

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
- Keep memory in mind: the Pi has 1 GB. Do not add containers or a second time
  series database without an ADR.
- Every `rpi_*` metric in the dashboard and rules must come from the
  collector; `tests/test_monitoring_config.py` checks this.
- This repository is public. Never commit tailnet names, Tailscale keys, or
  notification topics.
- Before finishing a change, run from the repository root:

  ```sh
  uv run ruff format --check . && uv run ruff check . && uv run mypy && uv run pytest
  ```

  and, when `promtool` is available:

  ```sh
  (cd products/iot/pi-monitoring/prometheus && promtool check config prometheus.yml && promtool test rules tests/*.yml)
  (cd products/iot/pi-monitoring/ansible && uvx --from ansible-lint ansible-lint --offline site.yml)
  ```
