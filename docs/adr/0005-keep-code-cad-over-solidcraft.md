# ADR-0005: SolidCraft を採用せず、コード CAD の路線を続ける

- 状態: 承認
- 日付: 2026-12-01

## 背景

[SolidCraft](https://solidcraft.io/) は Rust 製の OSS パラメトリック CAD で、
2026 年秋から注目を集めている。GUI でフィーチャー履歴を編集でき、MCP サーバーを
内蔵しているため、AI エージェントがスケッチ、押し出し、測定、エクスポートを
直接操作できる。

このリポジトリは [ADR-0003](0003-code-cad-source-of-truth.md) で build123d の
コード CAD を正本にし、FreeCAD を図面、アセンブリ確認、FEM に使うと決めている。
SolidCraft に置き換えるか、または併用するかを判断する必要がある。

2026-12-01 時点（v0.53.0）の SolidCraft の状況は次のとおり。

- 形状カーネルは自前の SolidCore（NVIDIA SMLib の Rust 移植）で、移植は途中。
  OpenCASCADE（OCCT）ではない。
- 寸法入り図面の機能がない。2D 出力は板金の展開図（DXF）だけ。
- 正本はフィーチャー履歴を持つ JSON ファイル。git 連携や、差分レビューを前提にした
  形式の記述はない。Python API はなく、自動化は JSON コマンドスクリプトと MCP で行う。
- バージョンは 0.x で、アップグレード前にバックアップを取るよう案内されている。
  Windows 版は未署名で、macOS 版の公証は準備中。

## 決定

SolidCraft は採用せず、ADR-0003 と ADR-0004 の路線（build123d を正本にし、
FreeCAD を後工程に使う）を続ける。

- 形状の正本は引き続き `cad/source/` の Python コードとする。SolidCraft のファイルを
  正本や製造データに使わない。
- 将来、複雑な機構や曲面が中心のプロダクトを設計する場合も、リポジトリ全体の方針は
  変えない。別のツールが必要なら、そのプロダクトの ADR で判断する。
- AI が大部分を作り、人が一部を調整する運用でも、人が触る対象はパラメータとコードに
  する。パラメータを集約して調整箇所を明確にし、エッジを選ぶ必要がある修正は人が
  ビューアで指示して、AI がコードに落とす。
- SolidCraft の動向は注視し、次の条件がそろったら採用を再評価する。
  - 1.0 に到達し、カーネルとファイル形式が安定する。
  - 寸法入り図面を作れる。
  - 正本を差分レビューしやすいテキスト形式で持てるか、フィーチャーツリーを
    テストで検証できる。

## 検討した選択肢

- SolidCraft に置き換える: GUI が扱いやすく、AI（MCP）と人が同じフィーチャー
  ツリーを編集できるので、AI の出力を人が GUI で調整する運用と相性がよい。
  ただし、差分レビュー、型チェック、テスト、CI での形状検証を失い、図面も作れない。
  カーネルが OCCT と異なるため、FreeCAD との STEP の受け渡しで誤差の扱いが変わる
  おそれもある。
- SolidCraft を併用する（初期検討や確認用の GUI として使う）: 形状のアイデア出しや
  STEP の閲覧には使える。ただし、成果物を正本に戻す経路がなく、正本が二重になる。
  個人が試すのは妨げないが、リポジトリの運用には組み込まない。
- 今の路線を続ける: 正本がコードなので、AI の変更も人の変更も diff、テスト、CI で
  同じように検証できる。build123d と FreeCAD はどちらも OCCT ベースで、STEP を
  劣化なく受け渡せる。自由曲面や、エッジを選ぶ操作、見ながら形を詰める作業は
  GUI CAD より手間がかかる。

## 影響

- 既存の構成、CI、ドキュメントの変更は不要。
- 自由曲面が中心の形状や、見た目で詰める作業はコード CAD では手間がかかる。必要に
  なったらプロダクト単位の ADR で別ツールを検討する。
- 人の調整をパラメータで受けられるよう、各プロダクトでパラメータを集約しておく
  ことが重要になる。
- 再評価の条件がそろったら、この ADR を置き換える新しい ADR で判断する。

## 関連資料

- [ADR-0003: コード CAD を正本にし、FreeCAD を図面・解析に使う](0003-code-cad-source-of-truth.md)
- [ADR-0004: TechDraw の図面をスクリプトで生成する](0004-scripted-techdraw-drawings.md)
- [SolidCraft](https://solidcraft.io/)
- [SolidCraft のソースコード（tangency-labs/solidcraft）](https://github.com/tangency-labs/solidcraft)
- [Hackaday: SolidCraft Is Parametric, Automation-friendly CAD For Desktop And Browser](https://hackaday.com/2026/10/17/solidcraft-is-parametric-automation-friendly-cad-for-desktop-and-browser/)
