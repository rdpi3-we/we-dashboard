"""個人タブの基準月（asof_month_options / resolve_asof_month / shift_asof_month）のテスト。

守るもの:
- 選べる月はサイドバー期間内の年月だけ（期間外の月は選べない）
- 既定値は期間の終了月＝未操作なら従来（end_dt 基準）と同じ表示
- 期間変更・リセット・選択肢に無い保存値では終了月へ戻り、範囲内の保存値は保持される
- ◀ ▶ は両端で止まる（範囲外へ出ない）
"""

import pandas as pd
import pytest

from modules.utils import asof_month_options, resolve_asof_month, shift_asof_month

MONTHS = pd.to_datetime(["2026-05-01", "2026-06-01", "2026-07-01", "2026-08-01", "2026-09-01"])


@pytest.mark.parametrize("start, end, expected", [
    ("2026-06-01", "2026-08-01", ["2026-06", "2026-07", "2026-08"]),   # 期間内だけ
    ("2026-05-01", "2026-09-01", ["2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]),
    ("2026-09-01", "2026-09-01", ["2026-09"]),                         # 1 か月だけ
    ("2027-01-01", "2027-02-01", []),                                  # 該当なし
])
def test_options_are_months_inside_sidebar_period(start, end, expected):
    assert asof_month_options(MONTHS, pd.Timestamp(start), pd.Timestamp(end)) == expected


OPTS = ["2026-06", "2026-07", "2026-08"]
PERIOD = ("2026-06", "2026-08")


@pytest.mark.parametrize("stored, last_period, reset, expected", [
    (None, None, False, "2026-08"),                    # 初回＝終了月
    ("2026-07", PERIOD, False, "2026-07"),             # 範囲内の保存値は保持（人を切り替えても同じ月）
    ("2026-07", ("2026-05", "2026-08"), False, "2026-08"),  # 期間変更＝終了月へ
    ("2026-07", PERIOD, True, "2026-08"),              # reset_local_filters＝終了月へ
    ("2026-04", PERIOD, False, "2026-08"),             # 選択肢に無い保存値＝終了月へ
])
def test_resolve_asof_month(stored, last_period, reset, expected):
    assert resolve_asof_month(OPTS, stored, PERIOD, last_period, reset) == expected


def test_resolve_with_no_options_returns_none():
    assert resolve_asof_month([], "2026-07", PERIOD, PERIOD, False) is None


@pytest.mark.parametrize("current, step, expected", [
    ("2026-07", -1, "2026-06"),
    ("2026-07", 1, "2026-08"),
    ("2026-06", -1, "2026-06"),   # 開始月で止まる
    ("2026-08", 1, "2026-08"),    # 終了月で止まる
    ("2026-01", 1, "2026-08"),    # 不正な現在値は終了月へ
])
def test_shift_stops_at_both_ends(current, step, expected):
    assert shift_asof_month(OPTS, current, step) == expected
