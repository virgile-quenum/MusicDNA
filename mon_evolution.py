"""mon_evolution.py : tes goûts année par année (musique, podcasts, artistes)."""

from html import escape

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

PALETTE = ["#A78BFA", "#1DB954", "#f59e0b", "#60a5fa", "#f87171"]


def hours_by_year(df):
    if df is None or df.empty:
        return pd.Series(dtype=float)
    return df.groupby('year')['ms'].sum() / 3_600_000


def top_by_year(dfm, n=3):
    """{année: [(artiste, heures, nouveau ?)]} ; nouveau = jamais écouté avant cette année."""
    h = dfm.groupby(['year', 'artistName'])['ms'].sum() / 3_600_000
    first = dfm.groupby('artistName')['year'].min()
    start = int(dfm['year'].min())
    return {int(y): [(a, float(v), int(first[a]) == y and y != start)
                     for (_, a), v in g.nlargest(n).items()]
            for y, g in h.groupby(level=0)}


def _style(fig):
    fig.update_layout(plot_bgcolor="#0f0f0f", paper_bgcolor="#0f0f0f", font_color="#bbb", height=320,
                      margin=dict(l=0, r=0, t=10, b=0), legend=dict(orientation="h", y=-0.15),
                      xaxis=dict(type="category"), yaxis=dict(gridcolor="#222", ticksuffix="h"))
    return fig


def render(dfm, dfp):
    st.title("Année par année")
    music, pods = hours_by_year(dfm), hours_by_year(dfp)
    years = [int(y) for y in range(int(dfm['year'].min()), int(dfm['year'].max()) + 1)]

    st.markdown("**Heures de musique et de podcasts**")
    fig = go.Figure()
    fig.add_bar(x=years, y=[music.get(y, 0) for y in years], name="Musique", marker_color=PALETTE[0])
    if not pods.empty:
        fig.add_bar(x=years, y=[pods.get(y, 0) for y in years], name="Podcasts", marker_color=PALETTE[1])
    fig.update_traces(hovertemplate="%{x} : %{y:.0f}h")
    st.plotly_chart(_style(fig), use_container_width=True)
    st.caption("La première et la dernière année peuvent être incomplètes : l'export va du %s au %s." % (
        dfm['ts'].min().strftime('%d/%m/%Y'), dfm['ts'].max().strftime('%d/%m/%Y')))

    st.markdown("**Suivre des artistes dans le temps**")
    order = dfm.groupby('artistName')['ms'].sum().sort_values(ascending=False).index
    chosen = st.multiselect("Artistes", order[:1500].tolist(), default=order[:3].tolist(), max_selections=5,
                            label_visibility="collapsed", placeholder="Choisis jusqu'à 5 artistes")
    if chosen:
        fig = go.Figure()
        for color, a in zip(PALETTE, chosen):
            h = hours_by_year(dfm[dfm['artistName'] == a])
            fig.add_scatter(x=years, y=[h.get(y, 0) for y in years], name=a, mode="lines+markers",
                            line=dict(color=color, width=2), hovertemplate="%{x} : %{y:.1f}h")
        st.plotly_chart(_style(fig), use_container_width=True)

    st.markdown("**Ton trio de chaque année**")
    for year, tops in sorted(top_by_year(dfm).items(), reverse=True):
        names = ", ".join("<b>%s</b> (%s%s)" % (escape(a), "%dh" % round(h) if h >= 1 else "moins d'1h",
                                                ", découverte" if new else "") for a, h, new in tops)
        st.markdown("<div style='padding:8px 0;border-bottom:1px solid #1e1e1e;color:#ddd;'>"
                    "<span style='color:#A78BFA;font-weight:700;margin-right:10px;'>%d</span>%s</div>" % (year, names),
                    unsafe_allow_html=True)
