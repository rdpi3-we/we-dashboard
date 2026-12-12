"""
Reusable UI components for the WE-Dashboard.

This module consolidates duplicated patterns from app.py into reusable functions:
- Comment section rendering (幹部職に伝えたいこと, 気になった出来事や気づき)
- Action candidates rendering (アクション対象候補)
- Comment data preparation
- Chart rendering with optional pinning to the top of the viewport (render_chart)
"""

import streamlit as st
import pandas as pd
from typing import Optional, List, Dict, Any

from modules.signal_processing import get_signal_data, render_signal_table, render_signal_popovers
from modules.config import (
    SIGNAL_TABLE_COLUMNS, ORG_FILTER_COLUMNS,
    PLOTLY_CHART_KWARGS, PINNED_CHART_HEIGHT, PINNED_CHART_KEY_PREFIX,
)
from modules.privilege_manager import filter_dataframe_by_scope
from modules.utils import GROUP_ORDER_MAP, shift_asof_month
import sys
if sys.platform in ("darwin", "win32"):
    from modules.response_manager_local import (
        load_responses, post_response, get_responses_for_comment, make_comment_key
    )
else:
    from modules.response_manager_cloud import (
        load_responses, post_response, get_responses_for_comment, make_comment_key
    )
from modules.auth import get_current_user, get_current_display_name


def pinned_chart_css(theme_type: Optional[str] = None) -> str:
    """グラフを画面上部に固定する <style> ブロックを返す（純関数）。

    sticky は ``st.container(key=...)`` の箱そのものではなく、それを包む
    ``stLayoutWrapper`` にかける。Streamlit は key 付きの箱を同じ高さの
    stLayoutWrapper で包むため、内側にかけると親の中で動ける余地がなく固定されない。
    ``data-testid`` は Streamlit 自身が付与する属性（data-baseweb 等の内部実装には頼らない）。

    ``top`` は Streamlit のヘッダー（固定・高さ 60px）の下端に合わせる。
    背景色は固定中に下の表が透けないよう不透明にする（theme_type が "dark" 以外は
    ``.streamlit/config.toml`` の backgroundColor と同じ白）。
    """
    background = "#0e1117" if theme_type == "dark" else "#ffffff"
    return f"""<style>
[data-testid="stLayoutWrapper"]:has(> [class*="st-key-{PINNED_CHART_KEY_PREFIX}"]) {{
    position: sticky;
    top: 3.75rem;
    z-index: 5;
    background-color: {background};
    border-bottom: 1px solid rgba(128, 128, 128, 0.35);
    padding-bottom: 4px;
}}
</style>"""


def render_chart(fig, key: str, pinned: bool = False, footer=None, **plotly_kwargs) -> None:
    """Plotly グラフを描く。``pinned`` のとき画面上部に固定できるよう高さを縮める。

    グラフは常に ``st.container(key="pinned_chart_<key>")`` で囲む（固定の ON/OFF で
    ウィジェットツリーの形を変えない）。固定するかどうかは ``pinned_chart_css()`` の
    注入で決まる。``key`` は同一実行内で一意にすること。``plotly_kwargs`` を省略すると
    ``PLOTLY_CHART_KWARGS``。

    ``footer`` は引数なしの callable。同じ container の内側・グラフの下で呼ばれるので、
    固定中もグラフと一緒に画面上部に残る（個人タブの基準月スライダー）。
    footer 内のウィジェットの key に ``pinned_chart_`` を含めないこと（CSS セレクタに誤ヒットする）。
    """
    if pinned:
        fig.update_layout(height=PINNED_CHART_HEIGHT)
    with st.container(key=f"{PINNED_CHART_KEY_PREFIX}{key}"):
        st.plotly_chart(fig, **(plotly_kwargs or PLOTLY_CHART_KWARGS))
        if footer is not None:
            footer()


ASOF_MONTH_KEY = "individual_asof_month"


def _shift_asof_month_cb(options, step):
    """◀ ▶ ボタンの on_click。ウィジェット生成前に走るのでスライダーのキーへ書き込める。"""
    st.session_state[ASOF_MONTH_KEY] = shift_asof_month(
        options, st.session_state.get(ASOF_MONTH_KEY), step
    )


def render_asof_month_selector(options) -> None:
    """個人タブの基準月（スライダー＋前後ボタン）。値は ``individual_asof_month`` に入る。

    ``options`` は ``asof_month_options()`` の結果。呼び出し側がウィジェット生成前に
    ``resolve_asof_month()`` で session_state を確定させておくこと。
    """
    if not options:
        return
    if len(options) == 1:
        st.caption(f"基準月: {options[0]}")
        return
    current = st.session_state.get(ASOF_MONTH_KEY, options[-1])
    col_prev, col_slider, col_next = st.columns([1, 12, 1], vertical_alignment="bottom")
    with col_prev:
        st.button("◀", key="individual_asof_prev", on_click=_shift_asof_month_cb,
                  args=(options, -1), disabled=current == options[0])
    with col_slider:
        st.select_slider("基準月", options=options, key=ASOF_MONTH_KEY)
    with col_next:
        st.button("▶", key="individual_asof_next", on_click=_shift_asof_month_cb,
                  args=(options, 1), disabled=current == options[-1])


def filter_signal_by_selection(
    signal_df: pd.DataFrame,
    main_df: pd.DataFrame,
    dept_choice: str,
    section_choice: str
) -> pd.DataFrame:
    """
    Filter signal DataFrame by department/section selections.

    Args:
        signal_df: Signal DataFrame to filter
        main_df: Main DataFrame (already filtered by dept/section)
        dept_choice: Selected department ('すべて' for all)
        section_choice: Selected section ('すべて' for all)

    Returns:
        Filtered signal DataFrame
    """
    result = signal_df.copy()

    if dept_choice != 'すべて':
        result = result[result['department'] == dept_choice]

    if section_choice != 'すべて':
        result = result[result['section'] == section_choice]

    return result


def prepare_comment_data(
    comment_df: pd.DataFrame,
    start_dt: pd.Timestamp,
    end_dt: pd.Timestamp,
    scope: Optional[List[str]] = None
) -> pd.DataFrame:
    """
    Prepare comment data for display by mapping org columns and applying scope filter.

    Comment data has its own organization columns (current_section, etc.) and should
    NOT be joined with main data. This function:
    1. Filters by date range
    2. Maps current_* columns to standard names (section, department, division)
    3. Applies scope filtering using filter_dataframe_by_scope (checks all org columns)

    Args:
        comment_df: Raw comment DataFrame with current_* columns
        start_dt: Start date for filtering
        end_dt: End date for filtering
        scope: Organization scope values (may contain dept/division names, not just sections)

    Returns:
        Prepared and filtered comment DataFrame
    """
    # Filter by date range
    graph_comments = comment_df[
        (comment_df['year_month_dt'] >= start_dt) &
        (comment_df['year_month_dt'] <= end_dt)
    ].copy()

    # Map current_* columns to standard names for filtering and display
    # section NaN means department_head level (no sub-section) → display as '部門長'
    if 'current_section' in graph_comments.columns:
        graph_comments['section'] = graph_comments['current_section'].fillna('部門長')
    if 'current_department' in graph_comments.columns:
        graph_comments['department'] = graph_comments['current_department'].fillna('未設定')
    if 'current_division' in graph_comments.columns:
        graph_comments['division'] = graph_comments['current_division'].fillna('未設定')

    # Ensure no NaN remains in org columns regardless of which source columns exist
    for col in ['department', 'division']:
        if col in graph_comments.columns:
            graph_comments[col] = graph_comments[col].fillna('未設定')
    if 'section' in graph_comments.columns:
        graph_comments['section'] = graph_comments['section'].fillna('部門長')

    # Apply section scope filtering using comment's own organization columns.
    # comment_df is mapped from current_* just above (not toggled by 組織・職位
    # の基準 — comment always shows current, see docs/ORG_BASIS_TOGGLE.md) and
    # has no *_current pinned columns, so this is the one caller that must
    # override filter_dataframe_by_scope()'s default (SCOPE_ORG_COLUMNS) with
    # the plain division/department/section column names.
    graph_comments = filter_dataframe_by_scope(graph_comments, scope, org_columns=ORG_FILTER_COLUMNS)

    return graph_comments


def _sort_by_section_order(df: pd.DataFrame, section_order: List[str]) -> pd.DataFrame:
    """Sort DataFrame by section order, then name, then year_month (descending)."""
    if section_order:
        section_order_map = {name: idx for idx, name in enumerate(section_order)}
        df['_section_order'] = df['section'].apply(
            lambda x: section_order_map.get(x, len(section_order))
        )
        df = df.sort_values(['_section_order', 'name', 'year_month'], ascending=[True, True, False])
    else:
        df = df.sort_values(['section', 'name', 'year_month'], ascending=[True, True, False])
    return df


def _request_individual_jump():
    """「個人表示」ボタンの on_click。app.py がこのフラグを消費して個人タブへ切り替える。"""
    st.session_state["_jump_individual"] = True


def render_action_candidates(
    signal_df: pd.DataFrame,
    main_df: pd.DataFrame,
    end_dt: pd.Timestamp,
    privilege_mgr,
    current_privilege: str,
    key_prefix: str = "default"
) -> None:
    """
    Render the アクション対象候補 section.

    Args:
        signal_df: Signal DataFrame (already filtered by tab scope)
        main_df: Main DataFrame for the current view
        end_dt: End date for signal data
        privilege_mgr: PrivilegeManager instance
        current_privilege: Current user's privilege
        key_prefix: Unique prefix for widget keys (must differ across tabs)
    """
    # Apply section scope filtering for アクション対象候補
    action_scope = privilege_mgr.get_section_scope(current_privilege, "アクション対象候補")
    action_signal_df = filter_dataframe_by_scope(signal_df, action_scope)

    if action_scope is None or len(action_scope) > 0:
        st.subheader("アクション対象候補")

        try:
            signals = get_signal_data(action_signal_df, main_df, end_dt)
        except Exception as e:
            st.error(f"シグナルデータの取得に失敗しました: {e}")
            return

        # 介入必要度 = pos − neg の符号でネガティブ / ポジティブに分ける
        for side_label, side_signals, side_key in [
            ("ネガティブ・メンバー", signals[signals['intervention_priority'] < 0] if not signals.empty else signals, "neg"),
            ("ポジティブ・メンバー", signals[signals['intervention_priority'] > 0] if not signals.empty else signals, "pos"),
        ]:
            # subheader(h3) より少し小さいボールドのタイトル
            st.markdown(f"#### {side_label}")

            selected_name = render_signal_table(
                side_signals, SIGNAL_TABLE_COLUMNS,
                key=f"{key_prefix}_signal_table_{side_key}",
            )

            # Use a per-table key to detect selection changes. A shared key would be
            # overwritten by tables with no selection (e.g. gc_no_group after ts),
            # making every rerun look like a new selection.
            selection_changed = False
            last_key = f"_last_{key_prefix}_{side_key}_selection"
            if selected_name != st.session_state.get(last_key):
                st.session_state[last_key] = selected_name
                if selected_name:
                    # Write to a non-widget intermediate key; the 個人 tab transfers
                    # it to individual_selector just before the widget is created.
                    st.session_state["_nav_individual"] = selected_name
                    selection_changed = True

            if selected_name:
                msg_col, btn_col = st.columns([4, 1], vertical_alignment="center")
                with msg_col:
                    st.info(f"「個人」タブを選択することで **{selected_name}** さんの詳細を確認できます。")
                with btn_col:
                    # ボタンクリックの再実行では _clear_action_selection により
                    # テーブル選択がリセットされ、このボタン自体が描画されなくなる。
                    # そのため戻り値ではなく on_click コールバック（描画より先に実行
                    # される）でフラグを立て、app.py 側が JS でタブを切り替える。
                    st.button(
                        "個人表示",
                        key=f"{key_prefix}_{side_key}_goto_individual",
                        on_click=_request_individual_jump,
                    )

                # 選択直後の再実行でのみ、メッセージ＋ボタン位置までスクロールする。
                # テーブルが長いとメッセージに気づきにくいための対応。
                # st.html(unsafe_allow_javascript=True) はスクリプトを iframe ではなく
                # アプリ本体の document で、この要素自身のコンテナ内に挿入して実行する。
                # そのコンテナ（currentScript の親）はメッセージ行の直下にあるので、
                # それを scrollIntoView すればよい。currentScript は同期実行中しか
                # 取れないため、setTimeout の前に捕まえておく。
                # script 要素自体は display:none で scrollIntoView が効かないので親を使う。
                if selection_changed:
                    st.html(
                        """
                        <script>
                        (() => {  // 本体 document で動くため const の再宣言エラーを避ける
                            const anchor = document.currentScript && document.currentScript.parentElement;
                            setTimeout(() => {
                                if (anchor) {
                                    anchor.scrollIntoView({behavior: "smooth", block: "center"});
                                }
                            }, 100);
                        })();
                        </script>
                        """,
                        unsafe_allow_javascript=True,
                    )

        render_signal_popovers()


def render_concern_section(
    comment_data: pd.DataFrame,
    end_dt: pd.Timestamp,
    key_prefix: str,
    privilege_mgr,
    current_privilege: str
) -> None:
    """
    Render the 気になった出来事や気づき section.

    Args:
        comment_data: Prepared comment DataFrame (from prepare_comment_data)
        end_dt: End date for "直近1ヶ月" filtering
        key_prefix: Unique key prefix for Streamlit widgets
        privilege_mgr: PrivilegeManager instance
        current_privilege: Current user's privilege
    """
    if not privilege_mgr.has_feature_access(current_privilege, "気になった出来事や気づき"):
        return

    if comment_data.empty:
        return

    st.subheader("コメント")
    section_order = GROUP_ORDER_MAP.get('section', [])

    with st.expander("気になった出来事や気づき", expanded=False):
        concern_period = st.radio(
            "表示期間",
            ["全期間", "直近1ヶ月"],
            index=1,
            horizontal=True,
            key=f"{key_prefix}_concern_period"
        )
        concern_data = comment_data[comment_data['concern'].notna()].copy()
        if concern_period == "直近1ヶ月":
            concern_data = concern_data[concern_data['year_month_dt'] == end_dt]

        if not concern_data.empty:
            concern_data = _sort_by_section_order(concern_data, section_order)

            # Display nested: section -> name -> content
            sections = concern_data['section'].unique()
            for section in sections:
                section_data = concern_data[concern_data['section'] == section]
                with st.expander(f"{section}", expanded=False):
                    names = section_data['name'].unique()
                    for name in names:
                        name_data = section_data[section_data['name'] == name]
                        with st.expander(f"{name}", expanded=True):
                            for _, row in name_data.iterrows():
                                st.markdown(f"**{row['year_month']}**")
                                st.text(row['concern'])
                                st.divider()
        else:
            st.info("データがありません")


def _render_responses(responses_df: pd.DataFrame, year_month: str, member_email: str, comment: str) -> None:
    """Display existing responses for a comment."""
    comment_responses = get_responses_for_comment(responses_df, year_month, member_email, comment)
    if comment_responses.empty:
        return
    for _, resp in comment_responses.iterrows():
        resp_date = resp.get("responded_at", "")[:10] if resp.get("responded_at") else ""
        resp_name = resp.get("responder_name", "")
        resp_text = resp.get("response_text", "")
        st.markdown(
            f'<div style="border-left: 3px solid #4CAF50; padding-left: 12px; margin: 4px 0 8px 0;">'
            f'<span style="font-size: 0.85em; color: #888;">{resp_name} ({resp_date})</span><br>'
            f'{resp_text}</div>',
            unsafe_allow_html=True,
        )


def _render_response_input(
    key_prefix: str,
    comment_key: str,
    year_month: str,
    member_email: str,
    comment: str,
) -> None:
    """Render inline response input form with confirmation step."""
    toggle_key = f"{key_prefix}_resp_toggle_{comment_key}"
    text_key = f"{key_prefix}_resp_text_{comment_key}"
    saved_text_key = f"{key_prefix}_resp_saved_{comment_key}"
    confirm_key = f"{key_prefix}_resp_confirm_{comment_key}"

    if st.session_state.get(confirm_key):
        # Confirmation step: show preview
        # Use saved_text_key (non-widget key) since text_area is not rendered here
        preview_text = st.session_state.get(saved_text_key, "")
        st.markdown(
            f'<div style="border-left: 3px solid #FF9800; padding-left: 12px; margin: 4px 0 8px 0;">'
            f'<span style="font-size: 0.85em; color: #888;">プレビュー</span><br>'
            f'{preview_text}</div>',
            unsafe_allow_html=True,
        )
        col1, col2 = st.columns(2)
        with col1:
            if st.button("送信する", key=f"{key_prefix}_resp_send_{comment_key}"):
                responder_account = get_current_user() or ""
                responder_name = get_current_display_name() or responder_account
                success = post_response(
                    year_month, member_email, comment,
                    responder_account, responder_name, preview_text
                )
                if success:
                    st.session_state[confirm_key] = False
                    st.session_state[toggle_key] = False
                    st.session_state.pop(saved_text_key, None)
                    st.rerun()
        with col2:
            if st.button("戻る", key=f"{key_prefix}_resp_back_{comment_key}"):
                # Restore saved text to widget key so text_area shows it
                st.session_state[text_key] = st.session_state.get(saved_text_key, "")
                st.session_state[confirm_key] = False
                st.rerun()

    elif st.session_state.get(toggle_key):
        # Input step
        st.text_area("返信を入力", key=text_key, height=100, label_visibility="collapsed")
        col1, col2 = st.columns(2)
        with col1:
            if st.button("送信確認", key=f"{key_prefix}_resp_cfm_{comment_key}"):
                entered_text = st.session_state.get(text_key, "").strip()
                if entered_text:
                    # Save text to a non-widget key so it survives rerun
                    st.session_state[saved_text_key] = entered_text
                    st.session_state[confirm_key] = True
                    st.rerun()
                else:
                    st.warning("返信を入力してください")
        with col2:
            if st.button("キャンセル", key=f"{key_prefix}_resp_cancel_{comment_key}"):
                st.session_state[toggle_key] = False
                st.session_state.pop(text_key, None)
                st.session_state.pop(saved_text_key, None)
                st.rerun()
    else:
        if st.button("💬 返信する", key=f"{key_prefix}_resp_btn_{comment_key}", type="secondary"):
            st.session_state[toggle_key] = True
            st.rerun()


def render_comment_section(
    comment_data: pd.DataFrame,
    end_dt: pd.Timestamp,
    key_prefix: str,
    privilege_mgr,
    current_privilege: str,
    share_scope: Optional[List[str]] = None,
    latest_year_month: Optional[pd.Timestamp] = None
) -> None:
    """
    Render the 幹部職に伝えたいこと section with optional anonymization and response support.

    Args:
        comment_data: Prepared comment DataFrame (from prepare_comment_data)
        end_dt: End date for "直近1ヶ月" filtering
        key_prefix: Unique key prefix for Streamlit widgets
        privilege_mgr: PrivilegeManager instance
        current_privilege: Current user's privilege
        share_scope: Section scope for 幹部職に伝えたいこと (used to check access)
        latest_year_month: Latest year_month_dt in the full comment dataset (for response eligibility)
    """
    if not privilege_mgr.has_feature_access(current_privilege, "幹部職に伝えたいこと"):
        return

    # Check if scope allows access
    if share_scope is not None and len(share_scope) == 0:
        return

    if comment_data.empty:
        return

    section_order = GROUP_ORDER_MAP.get('section', [])

    with st.expander("幹部職に伝えたいこと", expanded=False):
        share_period = st.radio(
            "表示期間",
            ["全期間", "直近1ヶ月"],
            index=1,
            horizontal=True,
            key=f"{key_prefix}_share_period"
        )
        share_data = comment_data[comment_data['comment'].notna()].copy()
        if share_period == "直近1ヶ月":
            share_data = share_data[share_data['year_month_dt'] == end_dt]

        if not share_data.empty:
            # Check if names should be anonymized
            anonymize_names = privilege_mgr.should_anonymize_section(current_privilege, "幹部職に伝えたいこと")
            # Can respond only when names are visible AND response is enabled for this privilege
            can_respond = not anonymize_names and privilege_mgr.is_response_enabled(current_privilege, "幹部職に伝えたいこと")

            # Load responses once for all comments in this section
            responses_df = load_responses()

            share_data = _sort_by_section_order(share_data, section_order)

            # Display nested: section -> (year_month or name) -> content
            sections = share_data['section'].unique()
            for section in sections:
                section_data = share_data[share_data['section'] == section]
                with st.expander(f"{section}", expanded=False):
                    if anonymize_names:
                        # Show comments grouped by year_month (without names)
                        year_months = section_data['year_month'].unique()
                        for ym in year_months:
                            ym_data = section_data[section_data['year_month'] == ym]
                            with st.expander(f"{ym}", expanded=True):
                                for _, row in ym_data.iterrows():
                                    st.text(row['comment'])
                                    # Display responses (read-only for anonymized users)
                                    if 'mail_address' in row.index:
                                        _render_responses(
                                            responses_df, row['year_month'],
                                            row.get('mail_address', ''), row['comment']
                                        )
                                    st.divider()
                    else:
                        # Show comments with names
                        names = section_data['name'].unique()
                        for name in names:
                            name_data = section_data[section_data['name'] == name]
                            with st.expander(f"{name}", expanded=True):
                                for _, row in name_data.iterrows():
                                    st.markdown(f"**{row['year_month']}**")
                                    st.text(row['comment'])
                                    member_email = row.get('mail_address', '') if 'mail_address' in row.index else ''
                                    # Display existing responses
                                    _render_responses(
                                        responses_df, row['year_month'],
                                        member_email, row['comment']
                                    )
                                    # Response input for latest month only
                                    if (can_respond and latest_year_month is not None
                                            and row['year_month_dt'] == latest_year_month):
                                        comment_key = make_comment_key(
                                            row['year_month'], member_email, row['comment']
                                        )
                                        _render_response_input(
                                            key_prefix, comment_key,
                                            row['year_month'], member_email, row['comment']
                                        )
                                    st.divider()
        else:
            st.info("データがありません")


# Sidebar axes that must narrow the 未記入者 list, paired with the members.yaml
# column they map to.  Every axis the sidebar offers has to appear here: a
# missing one does not raise, it silently widens the list to people the user
# already filtered out (team did exactly that until 2026-09 — selecting
# チーム=Management listed every non-Management member instead).
_MEMBER_FILTER_COLUMNS = [
    ('division', 'division'),
    ('department', 'department'),
    ('section', 'section'),
    ('team', 'team'),
    ('project', 'project'),
    ('grade', 'grade'),
]


def _as_sidebar_vocabulary(series: pd.Series) -> pd.Series:
    """Render a members.yaml column the way the sidebar labels the same value.

    filter_helpers.get_filter_options() keeps '未設定' as a selectable option for
    section/team/project/grade, but members.yaml stores those as empty strings.
    Comparing the two directly makes '未設定' match nothing.
    """
    return series.fillna('').astype(str).str.strip().replace('', '未設定')


def apply_member_filters(
    members: pd.DataFrame,
    selected_filters: Optional[dict]
) -> pd.DataFrame:
    """Narrow a members.yaml-derived frame by the sidebar filter selections."""
    if not selected_filters or members.empty:
        return members

    filtered = members
    for key, col in _MEMBER_FILTER_COLUMNS:
        val = selected_filters.get(key, 'すべて')
        if not val or val == 'すべて' or col not in filtered.columns:
            continue
        filtered = filtered[_as_sidebar_vocabulary(filtered[col]) == val]

    individual = selected_filters.get('individual', 'すべて')
    if individual and individual != 'すべて' and 'member_name' in filtered.columns:
        filtered = filtered[filtered['member_name'] == individual]

    return filtered


def render_non_respondents(
    member_df: pd.DataFrame,
    df: pd.DataFrame,
    end_dt: pd.Timestamp,
    privilege_mgr,
    current_privilege: str,
    selected_filters: Optional[dict] = None
) -> None:
    """
    Render the 未記入者 (non-respondents) section.

    Shows members who have no engagement data for the latest period (end_dt).
    Only visible to admin, department_head, and section_manager privileges.
    Members are matched by mail_address.

    Args:
        member_df: Active member list from member_loader.load_members()
        df: Engagement DataFrame (tab-scoped, used to determine submitted members)
        end_dt: Selected end date — defines the latest period to check
        privilege_mgr: PrivilegeManager instance
        current_privilege: Current user's privilege
        selected_filters: Sidebar filter selections dict (from render_unified_sidebar_filters)
    """
    if not privilege_mgr.has_feature_access(current_privilege, '未記入者'):
        return
    if member_df is None or member_df.empty:
        return

    # Exclude leave (retired/transferred) members — they are not expected to respond
    if 'leave' in member_df.columns:
        member_df = member_df[member_df['leave'] != 'leave'].copy()

    latest_ym = end_dt.strftime('%Y-%m')

    # Mail addresses of members who submitted data in the latest period
    submitted = set(df[df['year_month'] == latest_ym]['mail_address'].dropna().unique())

    # List A: divisions present in the uploaded data file. 未記入者 is unaffected
    # by the 組織・職位 toggle (members.yaml only knows the current org), so pin
    # to division_current — df['division'] may hold an at-survey label.
    division_col = 'division_current' if 'division_current' in df.columns else 'division'
    data_divisions = set(df[division_col].dropna().unique())

    # List B: members in members.yaml whose division is in List A
    list_b = member_df[member_df['division'].isin(data_divisions)].copy()

    # List C: members in members.yaml matching the same scope as アクション対象候補
    scope = privilege_mgr.get_section_scope(current_privilege, "アクション対象候補")
    if scope is not None and len(scope) == 0:
        return  # No access
    if scope is not None:
        mask = (
            list_b['division'].isin(scope) |
            list_b['department'].isin(scope) |
            list_b['section'].isin(scope)
        )
        scoped_members = list_b[mask].copy()
    else:
        scoped_members = list_b.copy()  # admin: no restriction

    # Apply sidebar filter selections to member list
    scoped_members = apply_member_filters(scoped_members, selected_filters)

    # Find non-respondents
    non_respondents = scoped_members[~scoped_members['mail_address'].isin(submitted)].copy()
    if non_respondents.empty:
        return

    # Sort: department order → section order → member_name ascending
    dept_order = GROUP_ORDER_MAP.get('department', [])
    sect_order = GROUP_ORDER_MAP.get('section', [])
    dept_order_map = {name: idx for idx, name in enumerate(dept_order)}
    sect_order_map = {name: idx for idx, name in enumerate(sect_order)}

    non_respondents['_dept_order'] = non_respondents['department'].apply(
        lambda x: dept_order_map.get(x, len(dept_order))
    )
    non_respondents['_sect_order'] = non_respondents['section'].apply(
        lambda x: sect_order_map.get(x, len(sect_order))
    )
    non_respondents = non_respondents.sort_values(
        ['_dept_order', '_sect_order', 'member_name'],
        ascending=[True, True, True]
    )

    st.subheader("未記入者")
    display_cols = ['division', 'department', 'section']
    col_config = {
        'division':    st.column_config.TextColumn('部門'),
        'department':  st.column_config.TextColumn('部署'),
        'section':     st.column_config.TextColumn('課'),
    }
    for col, label in [('team', 'チーム'), ('project', 'プロジェクト'), ('grade', '職位')]:
        if col in non_respondents.columns:
            display_cols.append(col)
            col_config[col] = st.column_config.TextColumn(label)
    display_cols.append('member_name')
    col_config['member_name'] = st.column_config.TextColumn('氏名')

    st.dataframe(
        non_respondents[display_cols].reset_index(drop=True),
        hide_index=True,
        width='stretch',
        column_config=col_config,
    )


def render_comments_and_signals(
    signal_df: pd.DataFrame,
    main_df: pd.DataFrame,
    comment_df: pd.DataFrame,
    start_dt: pd.Timestamp,
    end_dt: pd.Timestamp,
    key_prefix: str,
    privilege_mgr,
    current_privilege: str,
    is_authenticated: bool,
    latest_year_month: Optional[pd.Timestamp] = None,
    member_df: Optional[pd.DataFrame] = None,
    selected_filters: Optional[dict] = None
) -> None:
    """
    Render the complete comments and signals section for a tab.

    This is a convenience function that combines:
    - アクション対象候補 (action candidates)
    - 気になった出来事や気づき (concerns)
    - 幹部職に伝えたいこと (comments)

    Args:
        signal_df: Signal DataFrame (already filtered by tab/grouping scope)
        main_df: Main DataFrame for the current view
        comment_df: Raw comment DataFrame (will be prepared internally)
        start_dt: Start date
        end_dt: End date
        key_prefix: Unique key prefix for Streamlit widgets
        privilege_mgr: PrivilegeManager instance
        current_privilege: Current user's privilege
        is_authenticated: Whether user is authenticated
        latest_year_month: Latest year_month_dt in full comment dataset (for response eligibility)
        member_df: Active member list for 未記入者 section (optional; section skipped if None)
        selected_filters: Sidebar filter selections dict (passed to render_non_respondents)
    """
    if not is_authenticated:
        return

    # Render action candidates
    render_action_candidates(signal_df, main_df, end_dt, privilege_mgr, current_privilege, key_prefix=key_prefix)

    # Get comment scope and prepare comment data
    share_scope = privilege_mgr.get_section_scope(current_privilege, "幹部職に伝えたいこと")
    graph_comments = prepare_comment_data(comment_df, start_dt, end_dt, share_scope)

    # For section_manager and department_head: also include '部門長' comments
    # (department_head members have section=NaN, which maps to '部門長'.
    #  Their rows match department-level scope so department_head already sees them.
    #  section_manager's scope is section-only, so '部門長' rows are excluded by
    #  filter_dataframe_by_scope. We fetch them separately using the broader 計測値 scope.)
    base_class = privilege_mgr.get_privilege_base_class(current_privilege)
    if base_class == 'section_manager':
        broader_scope = privilege_mgr.get_section_scope(current_privilege, "計測値")
        if broader_scope is not None and len(broader_scope) > 0:
            dept_head_comments = prepare_comment_data(comment_df, start_dt, end_dt, broader_scope)
            dept_head_comments = dept_head_comments[dept_head_comments['section'] == '部門長']
            if not dept_head_comments.empty:
                graph_comments = pd.concat([graph_comments, dept_head_comments], ignore_index=True).drop_duplicates()

    if not graph_comments.empty:
        # Render concern section
        render_concern_section(
            graph_comments, end_dt, key_prefix,
            privilege_mgr, current_privilege
        )

        # Render comment section
        render_comment_section(
            graph_comments, end_dt, key_prefix,
            privilege_mgr, current_privilege, share_scope,
            latest_year_month
        )

    # Render non-respondents section (managers only)
    render_non_respondents(member_df, main_df, end_dt, privilege_mgr, current_privilege, selected_filters)


def apply_grouping_filters(
    df: pd.DataFrame,
    signal_df: Optional[pd.DataFrame],
    privilege_mgr,
    current_privilege: str,
    grouping_choice: str,
    tab_name: str,
    selected_filters: dict = None
) -> tuple:
    """
    Apply grouping-specific filters to DataFrames.

    This applies the following layers in order:
    1. Grouping scope - restricts data based on privilege's grouping_scope config
       (uses grouping_scope_filtered when a specific dimension value is selected)
    2. Grade filtering - applies only when grouping by 'grade'
    3. Section aliases - renames section values for aggregation/privacy

    Args:
        df: Main DataFrame
        signal_df: Signal DataFrame (can be None if not needed)
        privilege_mgr: PrivilegeManager instance
        current_privilege: Current user's privilege
        grouping_choice: Selected grouping option
        tab_name: Current tab name (for aliases)
        selected_filters: Sidebar filter selections (used to detect dimension ≠ すべて)

    Returns:
        Tuple of (filtered_df, filtered_signal_df)
    """
    from modules.privilege_manager import (
        filter_dataframe_by_scope, filter_dataframe_by_grade,
        apply_section_aliases
    )

    if not current_privilege or not grouping_choice:
        return df, signal_df

    # Determine if a specific dimension value is selected (≠ すべて)
    dimension_filtered = (
        selected_filters is not None and
        selected_filters.get('dimension_value', 'すべて') != 'すべて'
    )

    # Layer 1: Grouping scope (restricts data based on grouping type)
    grouping_scope = privilege_mgr.get_grouping_scope(current_privilege, grouping_choice, dimension_filtered)
    df = filter_dataframe_by_scope(df, grouping_scope)
    if signal_df is not None:
        signal_df = filter_dataframe_by_scope(signal_df, grouping_scope)

    # Layer 2: Grade filtering (only for grade grouping)
    if grouping_choice == 'grade':
        grade_filter = privilege_mgr.get_grade_filter_for_grouping(current_privilege, grouping_choice, dimension_filtered)
        if grade_filter:
            df = filter_dataframe_by_grade(df, grade_filter)
            if signal_df is not None:
                signal_df = filter_dataframe_by_grade(signal_df, grade_filter)

    # Layer 3: Section aliases (only for section grouping)
    if grouping_choice == 'section':
        alias_mapping = privilege_mgr.get_section_aliases(current_privilege, tab_name)
        if alias_mapping:
            df = apply_section_aliases(df, alias_mapping)
            if signal_df is not None:
                signal_df = apply_section_aliases(signal_df, alias_mapping)

    return df, signal_df
