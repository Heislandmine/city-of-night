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


def run_cli(commands: str) -> str:
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "city_of_night"],
        input=commands,
        check=True,
        capture_output=True,
        encoding="utf-8",
        timeout=10,
    ).stdout


def test_連続入力で応答の後に次ターンの状態と履歴を表示する():
    output = run_cli("不明\nキス\n会話\nキス\n")
    for expected in (
        "1ターン目",
        "未対応",
        "キス 失敗",
        "「……まだ、そういう気分じゃないの」",
        "2ターン目",
        "会話 成功",
        "「ふふっ、そうなんだ」",
        "3ターン目",
        "キス 成功",
        "「……ちょっと照れるね」",
        "4ターン目",
        "好感度 30",
        "ムード 71.1  潤滑 0.0275",
        "累積快感  B 0  C 0  V 0  A 0  M 0.055",
        "行動履歴 キス 失敗 → 会話 成功 → キス 成功",
        "好感度増減量 +15",
        "獲得経験  B 0  C 0  V 0  A 0  M 5.5",
    ):
        assert expected in output
        output = output.split(expected, 1)[1]


def test_表示時のみ四捨五入する():
    output = run_cli("会話\nキス\nキス\nキス\n")
    assert "ムード 82.31  潤滑 0.0578\n" in output
    assert "M 0.1156\n" in output
    assert "M 11.56\n" in output
    assert "ムード 93.63  潤滑 0.0909\n" in output


def test_デバッグはターンを進めず切り替えられ失敗と成功の拒絶感を区別する():
    output = run_cli("デバッグ\nキス\n会話\nキス\nデバッグ\n会話\n")
    assert "未対応" not in output
    assert output.count("【判定と効果】") == 3
    assert "5ターン目" in output and "6ターン目" not in output
    assert "成功条件 ムード50以上かつ好感度30以上" in output
    assert "コマンド実行力 20  実行難度 50" in output
    assert "拒絶感 発生なし" in output
    assert output.count("拒絶感 0\n") == 2
    assert "基本効果量  B 0  C 0  V 0  A 0  M 0.05" in output
    assert "ムード・拒絶感 1.1" in output
    assert "経験補正" in output
    assert "ムード 直接 10  間接 1.1" in output
    assert "好感度 直接 10  間接 0" in output
