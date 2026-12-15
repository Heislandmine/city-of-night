#!/usr/bin/env bash
# Web版を最新のコードに更新し、サーバーを再起動して起動を確認する。
set -euo pipefail

service="city-of-night@$(id -un).service"
url="http://127.0.0.1:8000/"
cd "$(dirname "$0")/.."

echo "サーバーを再起動すると、進行中のセッションの未確定の成果（セッション終了前の行動）が失われます。"
echo "自動枠と手動枠に保存済みのデータは残ります。"
read -r -p "更新を続けますか？ [y/N] " answer
if [[ "$answer" != [yY] ]]; then
    echo "更新を中止しました。"
    exit 0
fi

echo "最新のコードを取得します。"
git pull --ff-only
echo "依存関係を同期します。"
uv sync --locked --no-dev
echo "サーバーを再起動します。"
sudo systemctl restart "$service"
echo "起動を確認します。"
for _ in $(seq 30); do
    if curl --silent --fail --output /dev/null "$url"; then
        echo "更新が完了しました。"
        exit 0
    fi
    sleep 1
done
echo "30秒以内にサーバーが応答しませんでした。直近のログを表示します。" >&2
journalctl --unit "$service" --lines 30 --no-pager >&2
exit 1
