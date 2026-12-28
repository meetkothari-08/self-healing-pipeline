"""Chart style in one place, so every page looks the same."""

import plotly.graph_objects as go
import streamlit as st

BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"  # fixed order, safe for color blindness
INK, MUTED, GRID, SURFACE = "#191919", "#666666", "#ececec", "#ffffff"
BLUES = [[0, "#ffffff"], [0.001, "#cce3fd"], [0.5, "#519ced"], [1, "#0f4a96"]]

# Status is always shown with an icon and a word, never by color alone.
STATUS_ICON = {"pass": "✅ pass", "fail": "❌ fail", "warn": "⚠️ warn", "error": "🚫 error"}


def show(figure: go.Figure, height: int = 300, key: str | None = None) -> None:
    figure.update_layout(
        height=height,
        margin={"l": 8, "r": 8, "t": 8, "b": 8},
        plot_bgcolor=SURFACE,
        paper_bgcolor=SURFACE,
        font={"color": INK, "size": 13},
        hoverlabel={"bgcolor": SURFACE, "font": {"color": INK}},
        legend={"orientation": "h", "y": 1.02, "yanchor": "bottom", "x": 0},
        bargap=0.35,
        bargroupgap=0.08,
    )
    figure.update_xaxes(gridcolor=GRID, zeroline=False, tickfont={"color": MUTED}, automargin=True)
    figure.update_yaxes(gridcolor=GRID, zeroline=False, tickfont={"color": MUTED}, automargin=True)
    st.plotly_chart(figure, width="stretch", key=key, config={"displayModeBar": False}, theme=None)


def line(x, y, unit: str, color: str = BLUE) -> go.Figure:
    figure = go.Figure(
        go.Scatter(
            x=x, y=y, mode="lines", line={"color": color, "width": 2},
            hovertemplate=f"%{{y:,.4~g}} {unit}<extra></extra>",
        )
    )  # fmt: skip
    figure.update_layout(hovermode="x unified")
    figure.update_yaxes(rangemode="tozero")
    return figure
