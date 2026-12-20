# AGENTS.md

## Repository

This repository is a monorepo for physical products
designed, prototyped, and manufactured by the owner.

## Structure

- `products/` — individual physical products
- `libraries/` — reusable CAD/electronics assets
- `tools/` — development and manufacturing tools
- `docs/` — general documentation

## Product structure

Each product should keep:

- CAD source files under `cad/source/`
- Manufacturing exports under `cad/export/`
- Technical drawings under `drawings/`
- BOM under `bom/`
- Manufacturing-specific files under `manufacturing/`

## CAD

- Model parts in Python with build123d. The parameters and modeling scripts
  under `cad/source/` are the source of truth (see `docs/adr/0003-*`).
- Use FreeCAD downstream for dimensioned drawings (TechDraw), assembly checks,
  and analysis. It imports the generated STEP files.
- Generate TechDraw drawings with scripts under each product's `drawings/`;
  commit only PDFs exported at milestones, not `.FCStd` files (see
  `docs/adr/0004-*`). FreeCAD scripts run on FreeCAD's bundled Python 3.11.
- STEP is the primary neutral CAD exchange format.
- STL is a manufacturing/3D-print export format.
- Generated exports under `cad/export/` are not committed; CI publishes them as
  artifacts.
- Units are millimeters unless explicitly specified otherwise.

## Toolchain and CI

- `mise.toml` pins every non-Python tool (uv, actionlint, zizmor, gitleaks, Go,
  golangci-lint, govulncheck, hadolint, Node.js, prettier, yamllint,
  ansible-lint);
  `mise.lock` holds their checksums. Run `mise install` once. To add or change
  a tool, edit `mise.toml` and run `mise lock` (see `docs/adr/0006-*`).
- Keep GitHub Actions workflows hardened: pin actions by full commit SHA with a
  version comment, set least-privilege `permissions`, use
  `persist-credentials: false` on checkout, and pass `${{ }}` values to `run:`
  through `env:`. Install tools through `.github/actions/setup-mise`.
- When you change a workflow, run `mise run lint:actions` and
  `mise run lint:zizmor`.
- Go modules may live anywhere under `products/`; `mise run go:lint`,
  `mise run go:test`, and `mise run go:vuln` cover every tracked `go.mod`.
  Shared golangci-lint settings are in `.golangci.yml`.
- Lint Dockerfiles with `mise run lint:docker`.
- YAML, JSON, and Markdown are formatted with prettier (`mise run fmt`) and
  checked in CI with `mise run lint:format` and `mise run lint:yaml`
  (yamllint, settings in `.yamllint.yml`).
- Ansible lives in `products/<category>/<product>/ansible/`. Lint it with
  `mise run lint:ansible` (ansible-lint, `production` profile, settings in
  `.ansible-lint`); CI runs it when Ansible files change.

## Python tooling

- Manage dependencies with uv (`pyproject.toml`, `uv.lock`). Python is pinned
  to 3.14.
- Format and lint with ruff, type-check with mypy (strict), test with pytest.
- Follow the design and comment rules in `.claude/rules/python-code-design.md`
  and `.claude/rules/python-code-comments.md` for code you write or change.
- Before finishing a change, run:

  ```sh
  uv run ruff format --check .
  uv run ruff check .
  uv run mypy
  uv run pytest
  ```

## AI workflow

AI agents may modify CAD source scripts and
associated tooling, but must preserve the design constraints
documented in each product's `AGENTS.md`.

## Architecture decisions

- Record repository-wide, long-lived decisions in `docs/adr/`.
- Record product-specific, long-lived decisions in each product's `docs/adr/`.
- Follow the ADR conventions in `docs/adr/README.md` when creating or replacing
  a decision.
