#!/usr/bin/env bash
# Web版を最新のコードに更新し、サーバーを再起動して起動を確認する。
# Piの未公開の編集や未送信のコミットと取り込む変更がぶつかる場合は、何も書き換えずに止める。
set -euo pipefail

service="city-of-night@$(id -un).service"
url="http://127.0.0.1:8000/"
backup_root="${CITY_OF_NIGHT_BACKUP_DIR:-$HOME/.local/share/city-of-night/backups}"
cd "$(dirname "$0")/.."

echo "サーバーを再起動すると、進行中のセッションの未確定の成果（セッション終了前の行動）が失われます。"
echo "自動枠と手動枠に保存済みのデータは残ります。"
read -r -p "更新を続けますか？ [y/N] " answer
if [[ "$answer" != [yY] ]]; then
    echo "更新を中止しました。"
    exit 0
fi

echo "最新のコードを取得します。"
git fetch --quiet
ahead=$(git rev-list --count '@{upstream}..HEAD')
behind=$(git rev-list --count 'HEAD..@{upstream}')
if ((ahead > 0)); then
    echo "Piに未送信のコミットが ${ahead} 件あります（git log @{upstream}..HEAD で確認できます）。"
    if ((behind > 0)); then
        echo "取り込む変更と分岐しているため、何も変えずに中止しました。" >&2
        echo "Web版の公開前の確認画面で「再送信」を押し、未送信のコミットを送るか、編集を未公開差分に戻してから、もう一度実行してください。" >&2
        exit 1
    fi
fi

# 取り込む変更と重なるPiの変更（変更・削除したファイルと、Gitに未登録の新規ファイル）
mapfile -t incoming < <(git -c core.quotePath=false diff --name-only HEAD '@{upstream}')
mapfile -t modified < <(git -c core.quotePath=false diff --name-only HEAD)
mapfile -t untracked < <(git -c core.quotePath=false ls-files --others --exclude-standard)
declare -A wanted=()
for path in "${incoming[@]}"; do
    wanted["$path"]=1
done
overlap_modified=()
for path in "${modified[@]}"; do
    [[ -n "${wanted[$path]:-}" ]] && overlap_modified+=("$path")
done
overlap_untracked=()
for path in "${untracked[@]}"; do
    [[ -n "${wanted[$path]:-}" ]] && overlap_untracked+=("$path")
done

if ((${#overlap_modified[@]} + ${#overlap_untracked[@]} > 0)); then
    backup="$backup_root/$(date +%Y%m%d-%H%M%S)"
    mkdir -p "$backup"
    for path in "${overlap_modified[@]}" "${overlap_untracked[@]}"; do
        if [[ -e "$path" ]]; then
            mkdir -p "$backup/$(dirname "$path")"
            cp -p "$path" "$backup/$path"
        fi
    done
    {
        if ((${#overlap_modified[@]} > 0)); then
            git -c core.quotePath=false diff HEAD -- "${overlap_modified[@]}"
        fi
        for path in "${overlap_untracked[@]}"; do
            git -c core.quotePath=false diff --no-index -- /dev/null "$path" || true
        done
    } >"$backup/changes.diff"
    {
        echo "Piで変更したファイルが、取り込む変更と重なっています。何も変えずに中止しました。"
        for path in "${overlap_modified[@]}" "${overlap_untracked[@]}"; do
            echo "  $path"
        done
        echo "Piの変更を退避しました：$backup"
        echo "  差分：$backup/changes.diff"
        echo "次の手順で取り込んでください。"
        echo "  1. 退避した差分を確認する：less \"$backup/changes.diff\""
        if ((${#overlap_modified[@]} > 0)); then
            echo "  2. 重なるファイルを最新の公開版に戻す：git restore -- ${overlap_modified[*]}"
        fi
        if ((${#overlap_untracked[@]} > 0)); then
            echo "  2. 重なる新規ファイルを消す：rm -- ${overlap_untracked[*]}"
        fi
        echo "  3. deploy/update.sh をもう一度実行する"
        echo "  4. 退避した差分を見ながら、Webエディターで下書きを作り直してゲームに反映する"
    } >&2
    exit 1
fi

git merge --ff-only --quiet '@{upstream}'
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
