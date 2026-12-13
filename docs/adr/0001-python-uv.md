# CPython 3.15系とuvを採用する

2026年12月14日採用。[最初のセッションの試作環境](https://github.com/Heislandmine/city-of-night/issues/3)には、既存コードや外部依存による制約がないため、保守期間の長いCPython 3.15系を選んだ。システム既定のPythonを変えずに開発環境を再現できるよう、Pythonの選択と依存管理にはuvを使う。

## 管理対象

| ファイル・ディレクトリ | 役割 |
| --- | --- |
| [`.python-version`](../../.python-version) | uvが選択するPythonを3.15系に指定する。パッチ版の更新は許容する。 |
| [`pyproject.toml`](../../pyproject.toml) | プロジェクトの設定、対応範囲 `>=3.15,<3.16`、直接依存を宣言する。 |
| [`uv.lock`](../../uv.lock) | 解決済みの依存関係を固定する。依存の変更時は設定と一緒にGitで管理する。 |
| `.venv/` | 各開発環境で生成する仮想環境。Gitの管理対象から除外する。 |

## 構築と確認

uvを利用できる環境で、リポジトリのルートから以下を実行する。

```powershell
uv python install 3.15
uv sync --locked
uv run --locked python -c "import platform, sys; print(platform.python_implementation(), platform.python_version(), sys.executable)"
```

CPython 3.15系がインストール済みなら1行目は省略できる。出力が `CPython 3.15.x` で、実行ファイルがプロジェクトの `.venv` 配下にあることを確認する。以後は `uv run` で仮想環境内のコマンドを実行できる。
