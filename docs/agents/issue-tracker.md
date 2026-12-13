# 課題管理

Heislandmine/city-of-night の GitHub Issues を使う。
各セッションで最初に課題を作る前に `gh repo view --json nameWithOwner` で対象を確認する。
一致しなければユーザーに確認する。

- 課題や仕様案の公開には `gh issue create`、取得には `gh issue view <番号> --comments`、一覧には `gh issue list` を使う。
- ラベルは `gh issue edit` で変更する。終了時は `gh issue comment` で理由を記録してから `gh issue close` を使う。
- 親子関係と依存関係は GitHub の標準機能を使う。利用できない場合は本文先頭に `Part of #番号` や `Blocked by: #番号` を記す。依存先がすべて閉じたら着手できる。
- wayfinder では `wayfinder:map` の親課題に子課題を紐づける。未完了・未担当・依存解消済みの先頭の課題を自分に割り当て、完了後に結論とリンクを親課題に残す。

**PRs as a request surface: no.**
