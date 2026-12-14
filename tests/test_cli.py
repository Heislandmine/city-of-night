import subprocess
import sys


def test_起動すると初期状態とコマンド名だけの選択肢が表示される():
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "city_of_night"],
        stdin=subprocess.DEVNULL,
        check=False,
        capture_output=True,
        encoding="utf-8",
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    output = result.stdout
    assert "アカリ" in output
    assert "1ターン目" in output
    assert "永続状態" in output
    assert "好感度 30" in output
    assert "経験  B 0  C 0  V 0  A 0  M 0" in output
    assert "アビリティ  B Lv.0  C Lv.0  V Lv.0  A Lv.0  M Lv.0" in output
    assert "セッション状態" in output
    assert "ムード 20" in output
    assert "潤滑 0" in output
    assert "累積快感  B 0  C 0  V 0  A 0  M 0" in output
    assert "行動履歴 なし" in output
    assert "セッション成果" in output
    assert "好感度増減量 0" in output
    assert "獲得経験  B 0  C 0  V 0  A 0  M 0" in output
    assert output.split("【コマンド】")[-1].split() == ["会話", "キス"]
    assert "成功" not in output and "失敗" not in output
