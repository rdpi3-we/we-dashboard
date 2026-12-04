"""
Member list loader for WE-Dashboard.

Loads the member list from config/members.yaml, which is generated
by tools/generate_member_yaml.py from Member.xlsx.

The YAML contains ALL members (active, absence, leave) with their
leave status. Filtering by status is done at display time.
"""

import yaml
import pandas as pd
import streamlit as st
from pathlib import Path

_MEMBERS_YAML = Path(__file__).resolve().parent.parent / 'config' / 'members.yaml'


def _get_yaml_mtime():
    """Get members.yaml modification time for cache invalidation."""
    if _MEMBERS_YAML.exists():
        return _MEMBERS_YAML.stat().st_mtime
    return None


@st.cache_data
def _load_members_impl(mtime):
    """Load members from YAML. Cached by file modification time."""
    if not _MEMBERS_YAML.exists():
        return pd.DataFrame()

    with open(_MEMBERS_YAML, encoding='utf-8') as f:
        data = yaml.safe_load(f)

    members = data.get('members', [])
    if not members:
        return pd.DataFrame()

    return pd.DataFrame(members).fillna('')


def load_members() -> pd.DataFrame:
    """
    Load members from config/members.yaml.

    Returns:
        DataFrame with all members and their attributes including leave status.
        Returns an empty DataFrame if the file is missing.
    """
    return _load_members_impl(_get_yaml_mtime())


def derive_leave_addresses(data_addresses, member_df) -> set:
    """
    Mail addresses to treat as 転属・退職 for the "転属・退職メンバーを含む" toggle.

    A person is 転属・退職 when they have rows in the displayed data
    (data_addresses) but are not an active/absence member in members.yaml
    (leave != 'leave'). members.yaml therefore does not need to list leavers:
    whoever is in the input data and no longer in the member list is one.

    Returns an empty set — i.e. nobody is hidden and the toggle is not offered —
    when members.yaml has no active/absence member at all (file missing or
    empty), because every respondent would otherwise look like a leaver.

    Args:
        data_addresses: Iterable of mail addresses present in the period-filtered
            data (NaN / empty values are ignored).
        member_df: DataFrame from load_members(); may be empty.
    """
    if member_df is None or member_df.empty or 'mail_address' not in member_df.columns:
        return set()
    if 'leave' in member_df.columns:
        current = member_df[member_df['leave'] != 'leave']
    else:
        current = member_df
    current_addresses = {a for a in current['mail_address'] if isinstance(a, str) and a}
    if not current_addresses:
        return set()
    return {a for a in data_addresses if isinstance(a, str) and a and a not in current_addresses}
