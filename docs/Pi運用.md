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

[`deploy/update.sh`](../deploy/update.sh) は、未確定の成果が失われることを表示して確認を求める。`y` で承認すると、`main` の最新コードの取得（fast-forwardのみ）、依存関係の同期、サービスの再起動、`http://127.0.0.1:8000/` の応答確認を順に行う。途中で失敗したらその時点で止まる。30秒以内に応答がなければ、直近のログを表示して終了コード1で終わる。`sudo` のパスワードを求められることがある。

本番コンテンツ（`content/`）はコードと同じリポジトリで管理するため、更新で最新の内容に入れ替わる。セーブデータと台詞の下書きはコードの外にあるため、更新しても残る。サービスのユニットファイルに `--draft-dir` を追加したため、この版への更新時は[ユニットファイルを再度コピー](#サービスの登録)して `daemon-reload` と `restart` を実行する。再起動後は自動枠から再開する。バックアップは試作段階では導入しない。

Web版の「ゲームに反映」は `content/` のファイルをPi上で書き換え、コミットしない（[設計判断](./adr/0009-apply-drafts.md)）。反映済みの未公開の変更がある状態で、同じファイルが `main` でも変わっていると、更新の `git pull --ff-only` が止まる。その場合は `git -C ~/city-of-night status` と `git -C ~/city-of-night diff content/` で反映済みの変更を確認してから対処する。

## GitHubへの公開

公開前の確認画面の「公開する」で、Piから確認済みの差分だけをコミットし、`main` の upstream（`origin`）へ送る（[設計判断](./adr/0015-publish.md)）。Web版は認証情報を扱わないため、Piのログインユーザーで `git push` が通るように、GitHubへの認証（SSH鍵、またはHTTPSの認証情報ヘルパー）を事前に設定しておく。サービスは同じユーザーで動くため、その設定を使う。

- 送信に失敗した場合は、コミットと編集がPiに残り、画面に「コミット済み・未送信」と再送信ボタンが出る。通信や認証を直してから再送信する。
- PCなどから `main` に押したコードの変更がある場合、公開は取り消され、編集は未公開差分に戻る。上の手順で更新してから公開し直す。
- Piで直接コミットした未送信のコミットがあると公開できない。`git -C ~/city-of-night log @{upstream}..HEAD` で確認し、送るか取り消してから公開する。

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
