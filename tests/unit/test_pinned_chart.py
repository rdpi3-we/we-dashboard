"""グラフを画面上部に固定するオプション（render_chart / pinned_chart_css）のテスト。

守るもの:
- sticky は key 付き container そのものではなく、それを包む stLayoutWrapper にかける
  （内側にかけると Streamlit が同じ高さのラッパーで包むため固定されない。2026-12-04 に
  試作で「固定にならない」ことを実機で確認した不具合の再発防止）
- 固定 OFF のときはグラフの高さを変えない／ON のときだけ PINNED_CHART_HEIGHT にする
- グラフは固定の ON/OFF によらず同じ key の container で囲む（ウィジェットツリーを変えない）
"""

import plotly.graph_objects as go
import pytest

from modules import components
from modules.config import (
    PINNED_CHART_HEIGHT, PINNED_CHART_KEY_PREFIX, PLOTLY_CHART_KWARGS, RADAR_CHART_CONFIG,
)


def _fig(height=480):
    fig = go.Figure(go.Scatter(x=[1, 2], y=[3, 4]))
    fig.update_layout(height=height)
    return fig


@pytest.fixture
def calls(monkeypatch):
    """st.container / st.plotly_chart の呼び出しを記録する。"""
    log = {"container_keys": [], "plotly": []}

    class _Ctx:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(components.st, "container",
                        lambda key=None, **kw: (log["container_keys"].append(key), _Ctx())[1])
    monkeypatch.setattr(components.st, "plotly_chart",
                        lambda fig, **kw: log["plotly"].append((fig, kw)))
    return log


# ── pinned_chart_css ─────────────────────────────────────────────

def test_css_targets_layout_wrapper_not_the_keyed_container():
    css = components.pinned_chart_css("light")
    assert 'stLayoutWrapper' in css
    assert f':has(> [class*="st-key-{PINNED_CHART_KEY_PREFIX}"])' in css
    # 内側の箱（.st-key-… そのもの）をセレクタの主語にしない
    selector = css.split("{")[0].strip().removeprefix("<style>").strip()
    assert selector.startswith('[data-testid="stLayoutWrapper"]')
    assert "position: sticky" in css
    assert "top: 3.75rem" in css


@pytest.mark.parametrize("theme, background", [
    ("light", "#ffffff"),
    ("dark", "#0e1117"),
    (None, "#ffffff"),
    ("unknown", "#ffffff"),
])
def test_css_background_follows_theme(theme, background):
    assert f"background-color: {background}" in components.pinned_chart_css(theme)


def test_css_does_not_depend_on_third_party_internals():
    # CLAUDE.md「よくある落とし穴」: data-baseweb 等の内部実装属性は使わない
    assert "data-baseweb" not in components.pinned_chart_css("light")


# ── render_chart ─────────────────────────────────────────────────

def test_not_pinned_keeps_height(calls):
    fig = _fig(480)
    components.render_chart(fig, "ts", pinned=False)
    assert fig.layout.height == 480


def test_pinned_shrinks_height(calls):
    fig = _fig(500)
    components.render_chart(fig, "ts", pinned=True)
    assert fig.layout.height == PINNED_CHART_HEIGHT == 432


@pytest.mark.parametrize("pinned", [False, True])
def test_chart_is_always_wrapped_in_the_same_keyed_container(calls, pinned):
    components.render_chart(_fig(), "gc_grouped", pinned=pinned)
    assert calls["container_keys"] == [f"{PINNED_CHART_KEY_PREFIX}gc_grouped"]


def test_default_plotly_kwargs(calls):
    components.render_chart(_fig(), "ts")
    assert calls["plotly"][0][1] == PLOTLY_CHART_KWARGS


def test_radar_kwargs_are_passed_through(calls):
    components.render_chart(_fig(), "eval_radar_no_group", True,
                            width="stretch", config=RADAR_CHART_CONFIG)
    assert calls["plotly"][0][1] == {"width": "stretch", "config": RADAR_CHART_CONFIG}


@pytest.mark.parametrize("pinned", [False, True])
def test_footer_is_drawn_inside_the_container_after_the_chart(monkeypatch, pinned):
    """footer（個人タブの基準月スライダー）はグラフと同じ container の内側・グラフの後で呼ばれる。

    外側で呼ぶと固定（sticky）の対象から外れ、固定中にスライダーだけ流れてしまう。
    """
    events = []

    class _Ctx:
        def __enter__(self):
            events.append("enter")
            return self

        def __exit__(self, *exc):
            events.append("exit")
            return False

    monkeypatch.setattr(components.st, "container", lambda key=None, **kw: _Ctx())
    monkeypatch.setattr(components.st, "plotly_chart", lambda fig, **kw: events.append("chart"))

    components.render_chart(_fig(), "individual", pinned, footer=lambda: events.append("footer"))
    assert events == ["enter", "chart", "footer", "exit"]


def test_no_footer_draws_only_the_chart(monkeypatch):
    """footer 省略時（他タブの既存呼び出し）はグラフだけを描く。"""
    events = []

    class _Ctx:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(components.st, "container", lambda key=None, **kw: _Ctx())
    monkeypatch.setattr(components.st, "plotly_chart", lambda fig, **kw: events.append("chart"))
    components.render_chart(_fig(), "ts")
    assert events == ["chart"]
