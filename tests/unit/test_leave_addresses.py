"""
「転属・退職メンバーを含む」の対象（leave_addresses）を、表示データと members.yaml から決める部分を守る。

守るもの: 転属・退職 = 表示期間内に行があるのに members.yaml の在籍・休職者（leave != 'leave'）に居ない人。
members.yaml に退職者が載っている必要はない（退職者を MemberSS の members から消しても、
その人の行が入力データにある限りチェックボックスで切り替えられる）。
以前は members.yaml の leave == 'leave' の人だけが対象で、名簿に載っていない退職者は
チェックを外しても消えず、常に表示されていた。
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from modules.member_loader import derive_leave_addresses  # noqa: E402


def _members(rows):
    return pd.DataFrame(rows, columns=["mail_address", "leave"]).fillna("")


ACTIVE = _members([("a@x", ""), ("b@x", "absence"), ("gone@x", "leave")])


def test_person_not_in_member_list_is_leaver():
    """名簿に載っていない人（退職者を members から消した場合）は転属・退職。"""
    assert derive_leave_addresses(["a@x", "nolist@x"], ACTIVE) == {"nolist@x"}


def test_person_marked_leave_in_member_list_is_leaver():
    """名簿に leave で載っている人は従来どおり転属・退職。"""
    assert derive_leave_addresses(["a@x", "gone@x"], ACTIVE) == {"gone@x"}


def test_active_and_absence_members_are_never_leavers():
    """在籍・休職（absence）は、データに行があっても転属・退職にしない。"""
    assert derive_leave_addresses(["a@x", "b@x"], ACTIVE) == set()


def test_only_people_present_in_the_data_are_returned():
    """表示期間内にデータが無い人は含めない（チェックボックスを出す条件に使うため）。"""
    assert derive_leave_addresses(["a@x"], ACTIVE) == set()


def test_rehired_person_listed_active_is_not_leaver():
    """members.yaml 上で在籍に戻っている人は、過去に leave だった履歴があっても対象外。"""
    members = _members([("a@x", ""), ("back@x", "")])
    assert derive_leave_addresses(["back@x"], members) == set()


@pytest.mark.parametrize("member_df", [None, pd.DataFrame(), pd.DataFrame({"x": [1]})])
def test_missing_or_empty_member_list_hides_nobody(member_df):
    """名簿が無い・空・必須列なしなら判定しない（全員が退職者に見えるのを防ぐ）。"""
    assert derive_leave_addresses(["a@x", "b@x"], member_df) == set()


def test_member_list_with_only_leavers_hides_nobody():
    """在籍・休職者が 0 人の名簿でも判定しない（読み込み失敗や生成不備で全員が退職扱いになるのを防ぐ）。"""
    assert derive_leave_addresses(["a@x"], _members([("gone@x", "leave")])) == set()


def test_nan_and_blank_addresses_are_ignored():
    """データ側の NaN・空文字・None のアドレスは無視する。"""
    got = derive_leave_addresses(["nolist@x", np.nan, "", None, float("nan")], ACTIVE)
    assert got == {"nolist@x"}


def test_works_with_pandas_series_input():
    """app.py は DataFrame の列（Series）をそのまま渡す。"""
    s = pd.Series(["a@x", "nolist@x", "nolist@x", None])
    assert derive_leave_addresses(s, ACTIVE) == {"nolist@x"}


def test_member_list_without_leave_column_treats_everyone_as_current():
    """leave 列が無い旧形式の名簿でも動く（全員を在籍扱い）。"""
    members = pd.DataFrame({"mail_address": ["a@x"]})
    assert derive_leave_addresses(["a@x", "nolist@x"], members) == {"nolist@x"}
