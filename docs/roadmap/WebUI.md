# Web UIへの段階的移行

[正式仕様](../spec/WebUI.md) ｜ [依頼の進行計画](./依頼の受注から精算まで.md) ｜ [検証手順](../開発ツール.md#web-ui導入後の検証方針)

**計画段階**。[#35](https://github.com/Heislandmine/city-of-night/issues/35) の工程5（[#40](https://github.com/Heislandmine/city-of-night/issues/40)）を以下の工程1〜8で実現する。工程8の完了後に既存の [#41](https://github.com/Heislandmine/city-of-night/issues/41) で3人・9件の調整に進む。工程9のPi配置は別に進める。TUI廃止は通しプレイ後に判断する。

各工程で公開インターフェースと検証範囲を合意してからTDDで進める。コード修正後は毎回ブラウザテストを含む全体検証を行う。表示変更時には2ブラウザ×4サイズのスクリーンショットを確認し、問題を直したら再確認する。

## 1. Web版を起動し、ブラウザでタイトルを検証する（[#46](https://github.com/Heislandmine/city-of-night/issues/46)）

前提工程：なし

- [x] uvでCPython 3.15と採用ライブラリの互換性を確認し、Uvicorn・FastAPI・Jinja2でタイトルを表示する。HTMXの部分更新と素のJS・CSSを使い、Node.jsを必須にしない。
- [x] Playwrightの導入・ブラウザ準備・起動手順を開発ツールに記録し、pytestでHTTP応答と2エンジン×4画面の表示を検証する。既存CLI・TUIの起動を維持する。

## 2. タイトルから拠点に入り、端末をまたいで保存・再開する（[#47](https://github.com/Heislandmine/city-of-night/issues/47)）

前提工程：[#46](https://github.com/Heislandmine/city-of-night/issues/46)

- [x] 新規開始、拠点の常時表示、手動10枠への保存、タイトルと拠点からのロードをつなぐ。旧save.jsonは保持する。
- [x] サーバー上のGameを共有し、再読込・別ブラウザで同じ状態に戻る。操作権や更新番号の制限は設けない。再起動時は自動保存から復元し、保存なしでも開始できる。

## 3. 拠点で依頼を選び、受注後に育成目標を確認する（[#48](https://github.com/Heislandmine/city-of-night/issues/48)）

前提工程：[#47](https://github.com/Heislandmine/city-of-night/issues/47)

- [x] 初期3候補から詳細を開いて1件を受注する。再登場を含め受注前の非公開情報をHTMLや応答に含めない。
- [x] 契約後の体力、好感度、能力、残り日数と達成状況を表示する。重複受注の拒否、自動保存、保存失敗時の復旧を確認する。

## 4. 固定番号と一覧からコマンドを実行し、セッションを終える（[#49](https://github.com/Heislandmine/city-of-night/issues/49)）

前提工程：[#48](https://github.com/Heislandmine/city-of-night/issues/48)

- [x] カテゴリ別の一覧、固定番号、対になる操作の番号共有、入力欄の自動表示・強調・訂正・取消・Enter確定、矢印操作、クリック・タップを実装する。実行失敗と実行不可を区別する。
- [x] 行動後に状態を部分更新し別端末でも同じターンに戻れる。任意終了の確認、行動なしの終了、体力切れ時の強制終了、保存失敗の再試行、成果表示と拠点復帰を確認する。

## 5. 口上を順に送り、スキップした反応もログで読み返す（[#50](https://github.com/Heislandmine/city-of-night/issues/50)）

前提工程：[#49](https://github.com/Heislandmine/city-of-night/issues/49)

- [ ] 自動実行から選択行動まで口上を一つずつ送り、即時表示と速度調整可能なタイプライター表示、全文表示、ターン単位のスキップを実装する。
- [ ] ログに成否・口上・増減を残し、判定や補正はデバッグ表示で確認する。送りやスキップでターンが進まず、設定がブラウザごとに保持される。

## 6. 拠点で翌日へ進み、精算から次の依頼と試作終了へつなぐ（[#51](https://github.com/Heislandmine/city-of-night/issues/51)）

前提工程：[#49](https://github.com/Heislandmine/city-of-night/issues/49)

- [ ] 翌日の回復、任意精算の確認、期限満了時の自動精算、目標別の結果・報酬と後続依頼の解放を表示する。
- [ ] 未達成を含む候補の枯渇で試作終了を表示する。保存失敗からの再試行と再起動後に報酬・回復が重複しないことを確認する。

## 7. PCと縦画面のスマートフォンで状態表示と操作を整える（[#52](https://github.com/Heislandmine/city-of-night/issues/52)）

前提工程：[#50](https://github.com/Heislandmine/city-of-night/issues/50)、[#51](https://github.com/Heislandmine/city-of-night/issues/51)

- [ ] 濃いグレーの等幅表示、主要なゲージと数値、詳細欄、文字サイズ3段階を全画面で整える。立ち絵の枠は設けない。横画面でも操作を妨げない。
- [ ] ブラウザ間でUI設定が独立しゲーム進行は共有される。長文、最大文字サイズ、メニュー、確認画面を含め、8通りでスクリーンショットを確認する。

## 8. Web版を3種類の入力方法で通しプレイする（[#53](https://github.com/Heislandmine/city-of-night/issues/53)）

前提工程：[#52](https://github.com/Heislandmine/city-of-night/issues/52)

- [ ] 新規開始から受注、育成、精算、再開、試作終了までをキーボードのみ・マウスのみ・タッチのみで検証する。既存のブラウザテストを補い、再接続・口上送り・スキップも確認する。
- [ ] ChromiumとFirefoxの各4サイズで全体検証・表示確認の結果と未検証範囲を記録する。実機は不要。TUI廃止の判断材料を残し、数値調整は#41に引き継ぐ。

## 9. Raspberry PiでWeb版を起動・更新し、Tailscale経由で確認する（[#54](https://github.com/Heislandmine/city-of-night/issues/54)）

前提工程：[#46](https://github.com/Heislandmine/city-of-night/issues/46)、[#52](https://github.com/Heislandmine/city-of-night/issues/52)

- [ ] uvとsystemdで自動起動・異常終了時の再起動を設定し、本人の端末だけにTailscale経由で接続を許可する。直接公開や追加ログインは行わない。
- [ ] 保存先を配置先から分離する。手動スクリプトで取得・依存同期・再起動・起動確認を行い、未確定成果の消失を案内する。Piでの互換性、許可端末からの接続と保存維持を確認し手順を記録する。バックアップは将来対応。

## 検証記録

工程8で対象コミット、ブラウザと表示領域、入力方法、プレイ経路、全体検証と表示確認の結果を追記する。実機固有の挙動と操作感は未確認と明記する。工程9のPi上での検証結果はブラウザのエミュレーションと分けて記録する。
