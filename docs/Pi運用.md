# Pi運用

[Piでの運用方針](./adr/0006-tailscale.md)に従い、Raspberry Pi上でWeb版を常駐させ、本人の端末からTailscale経由で接続する手順を示す。ゲームサーバーは `127.0.0.1:8000` だけで待ち受け、`tailscale serve` がtailnetからのHTTPS接続のうち `/city-of-night` 配下を中継する。Piの `/` と `/gallery` は別のサービスが使っているため、Web版は `--root-path /city-of-night` で起動し、画面のリンクや転送先に接頭辞を付ける。LANやインターネットには直接公開せず、ゲーム独自のログインも設けない。

| 項目 | 配置先 |
| --- | --- |
| コード | `~/city-of-night`（`git clone` したもの） |
| コンテンツ | `~/city-of-night/content`（`--content-dir content` で指定。[設計判断](./adr/0007-content-dirs.md)） |
| セーブデータ | `~/.local/share/city-of-night/saves`（`auto.json` と `slot1.json`〜`slot10.json`） |
| 台詞の下書き | `~/.local/share/city-of-night/drafts`（`--draft-dir` で指定。コンテンツごとに分けて保存する。[設計判断](./adr/0008-dialogue-drafts.md)） |
| サービス | `city-of-night@<ユーザー名>.service`（ログインユーザーで実行） |
| 接続先 | `https://<Piのマシン名>.<tailnet名>.ts.net/city-of-night/` |

以下のコマンドはPi上のログインユーザーで実行する。`sudo` を使う箇所以外は管理者権限を使わない。

## 初回の準備

64ビット版のRaspberry Pi OSを前提とする。uvが管理するCPython 3.15は64ビットのARM（aarch64）向けを使う。

```bash
sudo apt install git curl
curl -LsSf https://astral.sh/uv/install.sh | sh
git clone https://github.com/Heislandmine/city-of-night.git ~/city-of-night
cd ~/city-of-night
uv python install 3.15
uv sync --locked --no-dev
```

uvのインストール後に `uv` が見つからない場合は、ログインし直して `~/.local/bin` をPATHに含める。Pi上ではテストを実行しないため、開発用依存（Playwrightなど）は入れない。

## サービスの登録

[`deploy/city-of-night@.service`](../deploy/city-of-night@.service) を登録し、Pi起動時の自動起動と異常終了時の再起動（5秒後）を有効にする。インスタンス名にはログインユーザー名を指定する。

```bash
sudo cp ~/city-of-night/deploy/city-of-night@.service /etc/systemd/system/
sudo systemd-analyze verify "/etc/systemd/system/city-of-night@$(id -un).service"
sudo systemctl daemon-reload
sudo systemctl enable "city-of-night@$(id -un).service"
sudo systemctl restart "city-of-night@$(id -un).service"
curl --fail http://127.0.0.1:8000/city-of-night/
```

最後のコマンドでタイトル画面のHTMLが返れば起動している。状態は `systemctl status "city-of-night@$(id -un).service"`、ログは `journalctl --unit "city-of-night@$(id -un).service"` で確認する。`enable --now` はすでに動いているサービスを再起動せず、古いコードや設定のまま動き続けるため、登録をやり直すときも含めて必ず `restart` を実行する。起動中のコマンドラインは `systemctl status` の `CGroup` で確認できる。ユニットファイルを更新したときは、再度コピーして `daemon-reload` と `restart` を実行する。

## Tailscaleでの接続

1. PiにTailscaleをインストールし、`sudo tailscale up` で本人のtailnetに参加させる。
2. Tailscaleの管理画面で、MagicDNSとHTTPS証明書を有効にする。
3. Piで `sudo tailscale serve --bg --set-path /city-of-night 8000` を実行し、`/city-of-night` 配下へのHTTPS接続を `127.0.0.1:8000` へ中継する。Tailscaleは接頭辞を除いて中継し、Web版は接頭辞の有無にかかわらず受け付ける。既存の `/` と `/gallery` の設定は残る。設定は再起動後も残り、`tailscale serve status` で確認できる。
4. 本人の端末をtailnetに参加させ、`https://<Piのマシン名>.<tailnet名>.ts.net/city-of-night/` を開く。

接続できる端末を本人のものに限定するため、次を守る。

- tailnetには本人の端末だけを参加させる。Piのマシンを他のユーザーに共有（Share）しない。
- `tailscale funnel` は使わない。Funnelはインターネットに公開するため、[運用方針](./adr/0006-tailscale.md)に反する。
- tailnetに他のユーザーがいる場合は、管理画面のアクセス制御で、Piへの接続元を本人のアカウントだけに制限する。

## 更新

更新は手動で行う。再起動すると進行中のセッションの未確定の成果が失われるため、セッションを終えてから実行する。

```bash
~/city-of-night/deploy/update.sh
```

[`deploy/update.sh`](../deploy/update.sh) は、未確定の成果が失われることを表示して確認を求める。`n` や空欄で取り消すと何も変えない。`y` で承認すると、upstream（`origin/main`）の取得（`git fetch`）、[Piの編集とぶつからないかの検査](#更新が止まった場合)、fast-forwardだけでの取り込み（`git merge --ff-only`）、依存関係の同期、サービスの再起動、`http://127.0.0.1:8000/` の応答確認を順に行う。途中で失敗したらその時点で止まる。30秒以内に応答がなければ、直近のログを表示して終了コード1で終わる。`sudo` のパスワードを求められることがある。

本番コンテンツ（`content/`）はコードと同じリポジトリで管理するため、更新で最新の公開版を取り込む。セーブデータと下書きはコードの外にあるため、更新しても残る。サービスのユニットファイルに `--draft-dir` を追加したため、この版への更新時は[ユニットファイルを再度コピー](#サービスの登録)して `daemon-reload` と `restart` を実行する。再起動後は自動枠から再開する。定期的なバックアップは試作段階では導入しない。

コマンドをコンテンツで定義する版（#107）からは、`content/commands.json` がないと起動しない（[設計判断](./adr/0017-commands.md)）。この版では今の6コマンドと同じ内容の `content/commands.json` を公開版に含めるため、更新で取り込まれる。更新後に起動しない場合は `journalctl --unit "city-of-night@$(id -un).service"` で「コマンドの定義がありません」が出ていないか確かめ、[コマンドの定義の形式](./開発ツール.md#コマンドの定義の形式)の例を `~/city-of-night/content/commands.json` として保存して `sudo systemctl restart "city-of-night@$(id -un).service"` を実行する。

### Piの編集と更新の関係

Web版の「ゲームに反映」は `content/` のファイルをPi上で書き換え、コミットしない（[設計判断](./adr/0009-apply-drafts.md)）。Piの編集は次の3つの形で残り、更新との関係が違う。

| 状態 | 置き場所 | 更新との関係 |
| --- | --- | --- |
| 下書き | `~/.local/share/city-of-night/drafts`（コードの外） | 影響を受けない |
| 反映済み（未公開） | `~/city-of-night/content/` の作業ツリー（コミットしない変更） | 取り込む変更と別のファイルなら、そのまま残って更新できる。同じファイルなら更新が止まる |
| コミット済み・未送信 | `~/city-of-night` のコミット（公開の送信に失敗したもの） | `main` が進んでいなければ警告して更新を続ける。進んでいれば更新が止まる |

### 更新が止まった場合

どちらの場合も、`update.sh` はブランチ・作業ツリーを変えず、サービスも再起動せずに終了コード1で止まる。ゲームはそれまでの内容で動き続ける。

**未送信のコミットがあり、`main` も進んでいる場合**は「Piに未送信のコミットが N 件あります」「取り込む変更と分岐しているため、何も変えずに中止しました。」と表示する。Web版の公開前の確認画面（`/editor/publish`）で「再送信」を押す。リモートの新しい変更がコンテンツの中だけで公開するファイルと重ならなければ、送信されてPiのブランチも進む。重なる場合やコードの変更がある場合は、公開のコミットが取り消されて編集は未公開差分に戻る（[設計判断](./adr/0015-publish.md)）。どちらの後も `update.sh` をもう一度実行する。未送信のコミットは `git -C ~/city-of-night log @{upstream}..HEAD` で確認できる。

**反映済み（未公開）のファイルを `main` でも変えている場合**（Gitに未登録の新規ファイルを `main` でも追加している場合を含む）は、重なるファイルの一覧を表示し、Piの変更を `~/.local/share/city-of-night/backups/<日時>/` に退避してから止まる。退避先には、重なるファイルの今の全文をリポジトリと同じ相対パスで、差分を `changes.diff` に保存する。退避先は環境変数 `CITY_OF_NIGHT_BACKUP_DIR` で変えられる。表示される手順に従って、次のように復旧する。

1. 退避した差分を確認する：`less ~/.local/share/city-of-night/backups/<日時>/changes.diff`
2. 重なるファイルを最新の公開版に戻す：`git -C ~/city-of-night restore -- <ファイル>`（新規ファイルは `rm -- <ファイル>`）。重ならない未公開の編集はそのまま残す。
3. `~/city-of-night/deploy/update.sh` をもう一度実行して取り込む。
4. 退避した差分を見ながら、Webエディターで下書きを作り直して「ゲームに反映」する。反映の記録と内容が一致するため、公開前の確認から公開できる。

Gitで手動マージ（`git stash` と `git stash pop` など）はしない。マージしたファイルは反映の記録と内容が合わず、「ゲームへの反映以外の変更があります」として公開できなくなる（[設計判断](./adr/0014-unpublished-changes.md)）。作り直さずに戻したファイルの「反映済み（未公開）」の記録は、次に公開に成功したときに消える。退避先のファイルは自動では消さないため、作り直した後に不要なら手で消す。

## GitHubへの公開

公開前の確認画面の「公開する」で、Piから確認済みの差分だけをコミットし、`main` の upstream（`origin`）へ送る（[設計判断](./adr/0015-publish.md)）。

公開に必要な設定は次のとおり。Web版は認証情報を扱わず、サービスは同じログインユーザーで動くため、Piのログインユーザーの設定を使う。鍵・トークン・パスワードはリポジトリや文書に書かない。

- Piのログインユーザーで `git push` が通るように、GitHubへの認証（SSH鍵、またはHTTPSの認証情報ヘルパー）を設定する。`git -C ~/city-of-night push --dry-run` で確かめられる。
- コミットの作者として `git -C ~/city-of-night config user.name` と `user.email` を設定する。
- `~/city-of-night` が `main` にいて、upstream が `origin/main` であること（`git clone` した状態のまま）。`git -C ~/city-of-night status -sb` で `## main...origin/main` と表示される。

公開範囲は次のとおり。送り先はGitHubの `main` で、誰が見られるかはGitHubのリポジトリの公開設定に従う。

- 送るのは、選択中のコンテンツディレクトリ（`content/`）の中でゲームに反映した未公開差分のうち、確認画面で確かめたものだけ。
- 下書き、セーブ、反映の記録、退避したファイル（いずれも `~/.local/share/city-of-night` の下）、コード、ステージ済みの作業は送らない。反映以外で `content/` に紛れ込んだファイルがあると公開できない。

- 送信に失敗した場合は、コミットと編集がPiに残り、画面に「コミット済み・未送信」と再送信ボタンが出る。通信や認証を直してから再送信する。
- PCなどから `main` に押したコードの変更や、公開するファイルと重なる変更がある場合、公開は取り消され、編集は未公開差分に戻る。[更新](#更新)してから公開し直す。更新が止まった場合は[復旧の手順](#更新が止まった場合)に従う。
- Piで直接コミットした未送信のコミットがあると公開できない。`git -C ~/city-of-night log @{upstream}..HEAD` で確認し、送るか取り消してから公開する。

## 本番データに触れない通し確認

開発者がPi上で、本番コンテンツ・本番のセーブ・下書き・GitHubに触れずに、スマホから下書きから公開までを確かめる手順。サンプルの複製をコミットした一時的なGitリポジトリをコンテンツに、一時的なbareリポジトリを公開先に使い、常駐サービスとは別のポートと接頭辞で起動する。

```bash
work=$(mktemp -d)
git init -q --bare -b main "$work/origin.git"
mkdir "$work/repo"
cp -r ~/city-of-night/sample_content "$work/repo/content"
git -C "$work/repo" init -q -b main
git -C "$work/repo" config user.name 試験
git -C "$work/repo" config user.email test@example.invalid
git -C "$work/repo" add .
git -C "$work/repo" commit -q -m 試験用
git -C "$work/repo" remote add origin "$work/origin.git"
git -C "$work/repo" push -q -u origin main
sudo tailscale serve --bg --set-path /city-of-night-test 8001
cd ~/city-of-night
uv run --no-sync python -m city_of_night --web --port 8001 --root-path /city-of-night-test \
    --content-dir "$work/repo/content" --save-dir "$work/saves" --draft-dir "$work/drafts"
```

本人のスマホで `https://<Piのマシン名>.<tailnet名>.ts.net/city-of-night-test/` を開き、次を確認する。

- 画面のリンク・送信・転送が `/city-of-night-test` の下で動き、常駐サービス（`/city-of-night/`）の進行や保存枠が変わらないこと。
- 台詞・人物・依頼をそれぞれ日本語で入力して下書き保存できること。変換・確定中に誤送信せず、ソフトキーボードの表示中も入力欄と保存ボタンに届くこと。
- 再読み込みや別の端末で下書きを再開でき、プレビューで見た目を確かめられること。
- 「ゲームに反映」した内容がゲーム内（新規開始やセッション）に現れること。
- サーバーを Ctrl+C で止めて同じコマンドで起動し直しても、下書き・反映済み（未公開）・進行が残ること。
- 公開前の確認画面に反映した分だけがまとまり、「公開する」で `git -C "$work/origin.git" log --stat -1` にそのファイルだけのコミットが届くこと。
- 送信の失敗：`printf '#!/bin/sh\nexit 1\n' > "$work/origin.git/hooks/pre-receive"` と `chmod +x` で拒否させて公開すると「コミット済み・未送信」と再送信ボタンが出ること。フックを消して「再送信」すると届き、コミットが増えないこと。

終わったら Ctrl+C で止め、`sudo tailscale serve --set-path /city-of-night-test off` で中継を消し、`rm -rf "$work"` で一時ファイルを消す。`tailscale serve status` で `/`、`/gallery`、`/city-of-night` の中継が残っていることを確かめる。結果は[ロードマップの検証記録](./roadmap/WebUI.md#検証記録)に、端末・ブラウザとともに記録する。

`deploy/update.sh` の退避と復旧は、同じように一時リポジトリで自動テスト（`tests/test_update_script.py`）が確かめる。Pi上の `~/city-of-night` で試さない。

## Piでの確認項目

初回の配置時と、運用方法を変えたときに次を確認し、結果を[ロードマップの検証記録](./roadmap/WebUI.md#検証記録)にブラウザのエミュレーションとは分けて記録する。

- Piの機種とOS、uvとCPython、対象コミット
- `uv sync --locked --no-dev` が成功し、Web版がPi上で起動すること（依存ライブラリのaarch64での互換性）
- Piの再起動後にサービスが自動で起動すること
- サーバーのプロセスを強制終了（`sudo systemctl kill --signal=SIGKILL "city-of-night@$(id -un).service"`）すると、5秒後に再起動すること
- `tailscale serve status` で `/` と `/gallery` の既存の中継が残っていること
- tailnetに参加した本人の端末（PCとスマートフォン）から `/city-of-night/` に接続でき、新規開始から受注、セッション、保存まで操作できること
- tailnetに参加していない端末やLAN内の別の端末から、Piの8000番ポートに接続できないこと
- `deploy/update.sh` で取消すると何も変わらず、承認すると更新と起動確認が完了し、保存済みのデータで再開できること
