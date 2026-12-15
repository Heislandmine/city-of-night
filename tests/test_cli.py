import subprocess
import sys
from io import StringIO
from pathlib import Path

import pytest

from city_of_night.__main__ import main

from .content import SAMPLE


@pytest.fixture(autouse=True)
def isolated_save(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1]))
    monkeypatch.chdir(tmp_path)


def test_起動すると初期状態とコマンド名だけの選択肢が表示される():
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "city_of_night", "--cli"]
        + ["--content-dir", str(SAMPLE)],
        stdin=subprocess.DEVNULL,
        check=False,
        capture_output=True,
        encoding="utf-8",
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert not Path("save.json").exists()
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
        [sys.executable, "-X", "utf8", "-m", "city_of_night", "--cli"]
        + ["--content-dir", str(SAMPLE)],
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


def test_終了すると変化した項目だけを表示しゲーム終了後も引き継ぐ():
    output = run_cli("キス\n会話\nキス\n終了\nゲーム終了\n会話\n")
    assert "【操作】終了" not in output.split("キス 失敗")[0]
    assert output.count("【操作】終了") == 3
    assert output.split("【終了結果】")[-1].strip().splitlines() == [
        "項目  開始時  増減  確定後",
        "好感度  30  +15  45",
        "M経験  0  +5.5  5.5",
        "【操作】再開始  ゲーム終了",
    ]
    restarted = run_cli("")
    assert "好感度 45" in restarted
    assert "経験  B 0  C 0  V 0  A 0  M 5.5" in restarted


def test_再開始後に入力が途絶えたら確定済みの成果だけが残る():
    output = run_cli("終了\n会話\n終了\n会話\n再開始\n会話\n")
    assert "1ターン目の応答後から終了できます" in output
    assert output.count("1ターン目\n") == 2
    restarted = output.rsplit("アカリ  1ターン目", 1)[1]
    assert "好感度 35" in restarted
    assert "行動履歴 なし" in restarted
    assert "好感度増減量 +5" in restarted
    assert "好感度 35" in run_cli("")


def test_失敗だけで終了すると変更がないことを示す():
    output = run_cli("キス\n終了\nゲーム終了\n再開始\n")
    assert output.split("【終了結果】")[-1].strip().splitlines() == [
        "変更なし",
        "【操作】再開始  ゲーム終了",
    ]


def test_装着と環境の切り替えで自動の口上を選択した応答の前に表示する():
    output = run_cli("香水装着\nBGMオン\nデバッグ\nキス\n香水解除\nBGMオフ\n会話\n")
    for expected in (
        "【装着・環境】香水装着  アクセサリー装着  照明オン  BGMオン",
        "香水装着 成功",
        "【装着・環境】香水解除",
        "BGMオン 成功",
        "デバッグ表示 オン",
        "【自動】香水\n「いい香りだね」\nムード 40",
        "【自動】BGM\n「この曲、好きだな」\nムード 45",
        "キス 失敗",
        "コマンド実行力 30 ",
        "行動履歴 香水装着 成功 → BGMオン 成功 → キス 失敗\n",
        "香水解除 成功",
        "BGMオフ 成功",
    ):
        assert expected in output
        output = output.split(expected, 1)[1]
    assert "【自動】" not in output
    assert "会話 成功" in output


def test_デバッグで好感度80のキスの成功条件と拒絶感を表示する():
    output = run_cli("会話\n" * 10 + "終了\n再開始\nデバッグ\nキス\n")
    assert "成功条件 ムード20以上かつ好感度80以上" in output
    assert "コマンド実行力 20  実行難度 20" in output
    assert "拒絶感 4\n" in output
    assert "ムード・拒絶感 0.66" in output


def test_必要ムードだけが下がるときはレベルを表示しない():
    output = run_cli("会話\nキス\nキス\n終了\n")
    result = output.split("【終了結果】")[-1]
    assert "Mアビリティ" not in result
    assert "キスの必要ムード  50  -15  35" in result


def test_複数段階成長するとレベルと必要ムードの開始時からの変化を表示する():
    output = run_cli("会話\n" + "キス\n" * 11 + "終了\n")
    result = output.split("【終了結果】")[-1]
    assert "Mアビリティ  Lv.0  +2  Lv.2\nキスの必要ムード  50  -30  20" in result


def test_レベルだけが上がるときは必要ムードを表示しない():
    run_cli("会話\n" * 10 + "終了\n")
    output = run_cli("キス\n" * 7 + "終了\n")
    result = output.split("【終了結果】")[-1]
    assert "Mアビリティ  Lv.0  +1  Lv.1" in result
    assert "キスの必要ムード" not in result


def test_保存先の置換に失敗したら終了結果を表示しない(monkeypatch, capsys):
    def interrupt(source, destination):
        raise PermissionError("置換失敗")

    monkeypatch.setattr("os.replace", interrupt)
    monkeypatch.setattr(sys, "stdin", StringIO("会話\n" + "キス\n" * 5 + "終了\n"))
    with pytest.raises(PermissionError, match="置換失敗"):
        main(["--content-dir", str(SAMPLE), "--cli"])
    output = capsys.readouterr().out
    assert "【終了結果】" not in output
    assert "【操作】再開始" not in output
