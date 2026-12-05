"""monthly_update.py の対象月指定（--month）と、検証前に入力を上書きしない挙動。

守るもの:
- 対象月は rating2 / comment の両方に行があり、かつ rating2 の最新月であること。
  split_by_division() の12か月の窓は rating2 の最新月で決まるため、指定月より新しい月が
  あると、指定と違う窓で部門別ファイルができてしまう（--month 省略時にも適用）。
- Drive からのエクスポートは一時ファイルに書き、検証に通ってから Engagement Master.xlsx を
  置き換える。検証 NG のとき、WE-Report が読む Engagement Master.xlsx は前回のまま残る。
- 実データ・Drive・GitHub には触れない（export と push と split は差し替える）。
"""

import argparse
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "tools"))
import monthly_update as mu  # noqa: E402


def _write_master(path: Path, rating2_months, comment_months=None):
    comment_months = rating2_months if comment_months is None else comment_months
    with pd.ExcelWriter(path) as w:
        pd.DataFrame(rating2_months, columns=["year", "month"]).to_excel(
            w, sheet_name="rating2", index=False)
        pd.DataFrame(comment_months, columns=["year", "month"]).to_excel(
            w, sheet_name="comment", index=False)


class TestParseMonth:
    @pytest.mark.parametrize("text,expected", [
        ("2026-12", (2026, 12)),
        ("2027-01", (2027, 1)),
    ])
    def test_valid(self, text, expected):
        assert mu._parse_month(text) == expected

    @pytest.mark.parametrize("text", ["2026-13", "2026-00", "202612", "2026-1", "26-12", ""])
    def test_invalid(self, text):
        with pytest.raises(argparse.ArgumentTypeError):
            mu._parse_month(text)


class TestExpectedMonth:
    @pytest.mark.parametrize("today,expected", [
        (date(2027, 1, 15), (2026, 12)),
        (date(2026, 12, 20), (2026, 11)),
    ])
    def test_previous_month(self, today, expected):
        assert mu._expected_year_month(today) == expected


class TestValidateLatestMonth:
    """組み合わせ表: (指定あり/省略) × (最新月 / より新しい月あり / 対象月なし)。"""

    def test_target_is_newest_passes(self, tmp_path):
        f = tmp_path / "m.xlsx"
        _write_master(f, [(2026, 11), (2026, 12)])
        mu.validate_latest_month(f, target=(2026, 12))

    def test_default_target_is_previous_month_and_newest(self, tmp_path):
        f = tmp_path / "m.xlsx"
        _write_master(f, [(2026, 11), (2026, 12)])
        mu.validate_latest_month(f, today=date(2027, 1, 12))

    def test_newer_month_exists_stops_even_if_target_present(self, tmp_path):
        f = tmp_path / "m.xlsx"
        _write_master(f, [(2026, 11), (2026, 12)])
        with pytest.raises(ValueError, match="最新月ではありません"):
            mu.validate_latest_month(f, target=(2026, 11))

    def test_default_target_with_newer_month_stops(self, tmp_path):
        # 省略時にも最新月判定が効く（従来は通っていた）
        f = tmp_path / "m.xlsx"
        _write_master(f, [(2026, 11), (2026, 12)])
        with pytest.raises(ValueError, match="最新月ではありません"):
            mu.validate_latest_month(f, today=date(2026, 12, 20))

    def test_target_missing_stops(self, tmp_path):
        f = tmp_path / "m.xlsx"
        _write_master(f, [(2026, 10), (2026, 11)])
        with pytest.raises(ValueError, match="rating2 シートに 2026-12"):
            mu.validate_latest_month(f, target=(2026, 12))

    def test_comment_missing_target_stops(self, tmp_path):
        f = tmp_path / "m.xlsx"
        _write_master(f, [(2026, 12)], comment_months=[(2026, 11)])
        with pytest.raises(ValueError, match="comment シートに 2026-12"):
            mu.validate_latest_month(f, target=(2026, 12))


class TestMainKeepsMasterOnFailure:
    """main() は検証 NG のとき Engagement Master.xlsx を変えず、一時ファイルも残さない。"""

    @pytest.fixture
    def env(self, tmp_path, monkeypatch):
        out = tmp_path / "Engagement Master.xlsx"
        _write_master(out, [(2026, 10), (2026, 11)])      # 前回のエクスポート
        monkeypatch.setattr(mu, "OUTPUT_FILE", out)
        monkeypatch.setattr(mu, "_load_secrets", lambda: {"ENGAGEMENT_MASTER_SHEET_ID": "x"})
        calls = []
        monkeypatch.setattr(mu, "split_by_division", lambda: calls.append("split"))
        monkeypatch.setattr(mu, "push_quality_assurance_division", lambda: calls.append("push"))
        return out, calls

    def _fake_export(self, monkeypatch, months):
        def fake(spreadsheet_id, out_path):
            _write_master(out_path, months)
        monkeypatch.setattr(mu, "export_engagement_master", fake)

    def test_failure_leaves_master_untouched(self, env, monkeypatch):
        out, calls = env
        before = out.read_bytes()
        self._fake_export(monkeypatch, [(2026, 10), (2026, 11)])   # 12月分が無い
        with pytest.raises(ValueError):
            mu.main(["--month", "2026-12"])
        assert out.read_bytes() == before
        assert not list(out.parent.glob(".Engagement Master.export*"))
        assert calls == []                                          # 分割も push もしない

    def test_success_replaces_master_and_continues(self, env, monkeypatch):
        out, calls = env
        self._fake_export(monkeypatch, [(2026, 11), (2026, 12)])
        mu.main(["--month", "2026-12"])
        df = pd.read_excel(out, sheet_name="rating2")
        assert (df["year"].astype(int) * 100 + df["month"].astype(int)).max() == 202612
        assert not list(out.parent.glob(".Engagement Master.export*"))
        assert calls == ["split", "push"]

    def test_invalid_month_exits_before_export(self, env, monkeypatch):
        out, calls = env
        called = []
        monkeypatch.setattr(mu, "export_engagement_master", lambda *a, **k: called.append(1))
        with pytest.raises(SystemExit) as e:
            mu.main(["--month", "2026-13"])
        assert e.value.code == 2
        assert called == []
