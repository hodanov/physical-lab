# ADR-0006: mise でツールを管理し、CI にセキュリティチェックを入れる

- 状態: 承認
- 日付: 2026-12-20

## 背景

これまでのツールは Python の CAD 環境だけを前提にしていた。uv は CI で
`astral-sh/setup-uv` の最新版を使い、actionlint、zizmor、gitleaks は
pre-commit の `rev` にだけ固定され、CI では実行していなかった。

air-monitor（PR #42）のように Go で書くプロダクトが入り、今後は Docker も使う見込みがある。
言語が増えてもツールのバージョンを1か所で管理し、GitHub Actions やコンテナへの
サプライチェーン攻撃に備えたチェックを常に CI で回したい。

## 決定

- リポジトリ直下の `mise.toml` を、Python 以外のツール（uv、actionlint、zizmor、
  gitleaks、Go、golangci-lint、govulncheck、hadolint、Node.js、prettier、
  yamllint）のバージョンの正本にする。
  `mise.lock` にプラットフォームごとのチェックサムを記録し、
  `minimum_release_age = "14d"` で公開から14日未満のリリースを使わない。
- Python の処理系と依存は引き続き uv が管理する（`.python-version`、
  `pyproject.toml`、`uv.lock`）。mise は uv 本体だけを固定する。
- CI と pre-commit は `mise.toml` のツールを使う。CI は共通アクション
  `.github/actions/setup-mise` で必要なツールだけを入れる。
- CI に次のチェックを置く。
  - Actions Lint: 全 PR で actionlint と zizmor を実行する。
  - Secret Scan: 全 PR で、追加したコミットを gitleaks で走査する。
  - Go: Go のファイルを変えた PR だけで、全モジュールに gofmt、go vet、
    golangci-lint（gosec を含む）、`go test -race`、govulncheck を実行する。
    govulncheck は週1回の定期実行もする。
  - Docker: Dockerfile を変えた PR だけで hadolint を実行する。
  - Format: 全 PR で YAML、JSON、Markdown を prettier で、YAML を yamllint で
    確認する。yamllint は prettier と重ならない規則（重複キーなど）を中心に、
    `.yamllint.yml` で緩めて使う。
- ワークフローは、アクションを SHA で固定し、`permissions` を最小にし、
  checkout では `persist-credentials: false` を使う。
- 依存の更新は Dependabot（GitHub Actions、uv、`products/` 配下の gomod、
  docker、docker-compose）と、`mise.toml` を週1回上げるワークフローで行う。
  後者は GitHub App のトークンで PR を作り、その PR でも CI を回す。

## 検討した選択肢

- 言語ごとのセットアップアクション（setup-uv、setup-go など）を使う:
  導入は簡単だが、バージョンがワークフローと pre-commit に散らばり、
  ローカルと CI がずれる。
- asdf を使う: 考え方は mise と同じだが、ロックファイル、チェックサム検証、
  タスク実行、リリース待機期間がなく、hodanov/my-pde とも揃わない。
- mise で Python も管理する: uv と二重管理になるので、Python は uv に任せる。
- Renovate で `mise.toml` を更新する: mise に対応しているが、別の App と設定が
  増える。my-pde と同じ定期ワークフローに揃える。
- yamllint を uv の dev 依存に入れる: Dependabot で更新できるが、Python 以外の
  ツールを `pyproject.toml` に混ぜることになる。mise に揃える。
- ansible-lint を今入れる: ansible-core ごと入るので重い。Ansible を使う
  プロダクトが入ってから、その変更時だけ実行する形で追加する。
- イメージの脆弱性スキャン（Trivy など）を今入れる: CI でイメージをまだビルド
  しないので見送る。イメージをビルドまたは配布するプロダクトが出たときに追加する。

## 影響

- ローカルでは `mise install` を1回実行すれば、CI と同じツールが揃う。
  `mise run lint` で Python と Actions のチェックをまとめて回せる。
- 新しい Go モジュールや Dockerfile は、置くだけで CI とタスクの対象になる。
- ツールを追加するときは `mise.toml` に追記して `mise lock` を実行する。
- 週次のツール更新を動かすには、GitHub App をこのリポジトリに入れ、
  `BUMP_APP_CLIENT_ID` と `BUMP_APP_PRIVATE_KEY` をリポジトリシークレットに
  登録する。未登録の間、そのワークフローは何もせずに終わる。

## 関連資料

- [リポジトリルール](../../AGENTS.md)
- [mise.toml](../../mise.toml)
- [ADR-0001: 物理プロダクトのモノレポ構成](0001-physical-product-monorepo.md)
