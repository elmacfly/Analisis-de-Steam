from datetime import datetime, timezone
import sqlite3
from time import monotonic

import pandas as pd
import plotly.express as px
import requests
import streamlit as st
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

from player_history import read_history, record_snapshot
from steam_data import GAMES, SENTIMENTS, fetch_reviews, player_snapshot, score_reviews

VOTES = ["Recomienda", "No recomienda"]
REVIEW_LIMITS = [25, 50, 100, 200, 300]
REVIEW_ERRORS = (requests.RequestException, ValueError, KeyError, TypeError)
CHART_BLUE = "#60A5FA"
SENTIMENT_COLORS = {"Positivo": "#34D399", "Neutral": "#FBBF24", "Negativo": "#FB7185"}

st.set_page_config(page_title="Análisis de Steam", layout="wide")
st.title("Análisis de Steam")
st.caption("Actividad de jugadores y análisis de reseñas de videojuegos")
if "leader_review_app" in st.session_state:
    st.session_state.review_app = st.session_state.pop("leader_review_app")
    st.session_state.section = "Reseñas"
st.session_state.setdefault("section", "Ranking")
page = st.segmented_control(
    "Sección", ["Ranking", "Histórico", "Reseñas", "Comparar juegos"], selection_mode="single",
    required=True, key="section", label_visibility="collapsed",
)


@st.cache_data(ttl=180)
def cached_ranking(app_ids):
    rows, captured = player_snapshot(app_ids)
    try:
        record_snapshot(rows, captured)
    except sqlite3.Error:
        return rows, captured, False
    return rows, captured, True


@st.cache_data(ttl=600)
def cached_reviews(app_id, limit):
    return fetch_reviews(app_id, limit)


@st.cache_resource
def vader():
    return SentimentIntensityAnalyzer()


def chart(fig):
    fig.update_layout(margin=dict(l=8, r=16, t=20, b=8))
    fig.update_xaxes(gridcolor="#2C394A", zerolinecolor="#3A495C")
    fig.update_yaxes(gridcolor="#2C394A", zerolinecolor="#3A495C")
    st.plotly_chart(fig, width="stretch")


def player_trends():
    st.header("Histórico de jugadores")
    st.sidebar.subheader("Filtros del histórico")
    days = st.sidebar.radio("Periodo", [1, 7, 30], index=1, format_func=lambda n: f"{n} días")
    try:
        records = read_history(days)
    except sqlite3.Error:
        st.warning("No se pudo leer el histórico local.")
        return
    if not records:
        st.info("El histórico aparecerá cuando Steam devuelva la primera captura.")
        return
    history = pd.DataFrame(records, columns=["Captura", "Juego", "Jugadores"])
    available = set(history["Juego"])
    options = [game for game in GAMES.values() if game in available]
    previous = st.session_state.get("trend_selection", options[:3])
    games = st.sidebar.multiselect(
        "Comparar hasta 3 juegos", options, default=[game for game in previous if game in options],
        max_selections=3,
    )
    st.session_state.trend_selection = games
    if not games:
        st.caption("Selecciona un juego para ver sus capturas.")
        return
    history = history[history["Juego"].isin(games)].copy()
    history["Captura"] = pd.to_datetime(history["Captura"], format="mixed", utc=True)
    history = history.sort_values("Captura")
    figure = px.line(
        history, x="Captura", y="Jugadores", color="Juego", markers=True,
        labels={"Captura": "Hora de captura (UTC)", "Jugadores": "Jugadores simultáneos"},
        category_orders={"Juego": games}, color_discrete_sequence=[CHART_BLUE, "#FBBF24", "#B794F6"],
    )
    figure.update_layout(legend=dict(orientation="h", y=1.12), height=440)
    chart(figure)
    if history.groupby("Juego").size().max() == 1:
        st.caption("Hay una captura por juego. Actualiza el ranking para añadir otro punto.")
    st.caption("Las horas están en UTC. El promedio y el máximo se calculan con las capturas disponibles.")
    summary, download = st.columns([3, 1], vertical_alignment="center")
    summary.subheader("Resumen del periodo")
    download.download_button(
        "Descargar histórico CSV", history.to_csv(index=False).encode("utf-8-sig"),
        "historico_jugadores.csv", "text/csv",
    )
    stats = history.groupby("Juego", sort=False)["Jugadores"].agg(
        Promedio="mean", Máximo="max", Capturas="size"
    ).reindex(games)
    st.dataframe(
        stats.round({"Promedio": 1}), width="stretch",
        column_config={
            "Promedio": st.column_config.NumberColumn("Promedio observado", format="%.1f"),
            "Máximo": "Máximo observado",
        },
    )


@st.fragment(run_every="1m")
def periodic_capture(active_page):
    selected = st.session_state.get("ranking_selection", list(GAMES))
    if selected and monotonic() - st.session_state.get("capture_clock", float("-inf")) >= 1800:
        cached_ranking(tuple(selected))
        st.session_state.capture_clock = monotonic()
        if active_page in ("Ranking", "Histórico"):
            st.rerun()


def ranking():
    st.header("Jugadores simultáneos")
    st.caption("Ranking de los juegos seleccionados. Cada conteo se consulta por separado.")
    st.sidebar.subheader("Filtros del ranking")
    selected = st.sidebar.multiselect(
        "Juegos del catálogo", list(GAMES), default=st.session_state.get("ranking_selection", list(GAMES)),
        format_func=GAMES.get, key="ranking_games",
    )
    st.session_state.ranking_selection = selected
    if not selected:
        st.info("Selecciona al menos un juego para consultar el ranking.")
        return
    metrics = st.container()
    if st.sidebar.button("Actualizar conteos"):
        cached_ranking.clear(tuple(selected))
    status = st.empty()
    with st.spinner("Consultando jugadores activos…"):
        rows, captured, saved = cached_ranking(tuple(selected))
    age = (datetime.now(timezone.utc) - captured).total_seconds()
    st.session_state.capture_clock = monotonic() - age
    status.caption(f"Última consulta · {captured:%d/%m/%Y %H:%M:%S} UTC")
    if not saved:
        st.warning("Steam respondió, pero no se pudo guardar la captura.")
    data = pd.DataFrame(rows)
    missing = data.loc[data["Jugadores"].isna(), "Juego"].tolist()
    if missing:
        st.warning("Sin datos de Steam para " + ", ".join(missing))
    data = data.dropna().sort_values("Jugadores", ascending=False)
    if data.empty:
        st.info("Pulsa Actualizar conteos para volver a consultar Steam.")
        return
    data["Jugadores"] = data["Jugadores"].astype(int)
    top_game = data.iloc[0]
    leader_id = next(app_id for app_id in selected if GAMES[app_id] == top_game["Juego"])
    with metrics:
        leader, active, coverage = st.columns([2, 1, 1])
        with leader.container(border=True):
            st.caption("Líder del ranking")
            name, action = st.columns([1, 1], vertical_alignment="center")
            name.markdown(f"**{top_game['Juego']}**")
            if action.button("Ver reseñas del líder", type="primary"):
                st.session_state.leader_review_app = leader_id
                st.rerun()
        active.metric("Jugadores del líder", f"{top_game['Jugadores']:,}", border=True)
        coverage.metric("Juegos con datos", f"{len(data)} de {len(selected)}", border=True)
    st.subheader("Ranking actual")
    colors = ["#2DD4BF"] + [CHART_BLUE] * (len(data) - 1)
    figure = px.bar(data, x="Jugadores", y="Juego", orientation="h", text="Jugadores")
    figure.update_traces(marker_color=colors, textposition="outside", texttemplate="%{x:,d}", cliponaxis=False)
    figure.update_xaxes(range=[0, max(1, top_game["Jugadores"] * 1.22)])
    figure.update_yaxes(autorange="reversed", title=None)
    figure.update_layout(height=max(370, 36 * len(data)))
    chart(figure)


def reviews_view():
    st.header("Sentimiento de las reseñas")
    st.caption("VADER clasifica el texto en inglés. El voto de Steam lo elige quien escribe la reseña.")
    st.sidebar.subheader("Filtros de reseñas")
    app_id = st.sidebar.selectbox(
        "Juego", list(GAMES), index=list(GAMES).index(st.session_state.get("review_app", next(iter(GAMES)))),
        format_func=GAMES.get, key="review_game",
    )
    st.session_state.review_app = app_id
    limit = st.sidebar.select_slider(
        "Máximo de reseñas recientes", REVIEW_LIMITS, value=100
    )
    sentiment = st.sidebar.selectbox("Sentimiento VADER", ["Todos", *SENTIMENTS])
    vote = st.sidebar.selectbox("Voto de Steam", ["Todos", *VOTES])
    with st.container(border=True):
        cover, heading = st.columns([1, 3], vertical_alignment="center")
        cover_url = f"https://cdn.cloudflare.steamstatic.com/steam/apps/{app_id}/header.jpg"
        cover.image(cover_url, width=220)
        heading.subheader(GAMES[app_id])
        sample = heading.empty()
    try:
        with st.spinner("Preparando la muestra…"):
            reviews = cached_reviews(app_id, limit)
    except REVIEW_ERRORS:
        st.error("No se pudieron consultar las reseñas de Steam.")
        if st.button("Reintentar"):
            st.rerun()
        return
    if not reviews:
        st.info("Steam no devolvió reseñas en inglés para esta consulta.")
        return

    sample.caption(f"Muestra de {len(reviews)} reseñas recientes en inglés")
    data = pd.DataFrame(score_reviews(reviews, vader()))
    totals = data["VADER"].value_counts().reindex(SENTIMENTS, fill_value=0)
    positive, recommends = st.columns(2)
    positive.metric("Textos positivos según VADER", f"{totals['Positivo'] / len(data):.1%}", border=True)
    recommends.metric("Recomiendan en Steam", f"{data['Voto Steam'].eq('Recomienda').mean():.1%}", border=True)

    left, right = st.columns(2)
    with left:
        st.subheader("Distribución del puntaje VADER")
        st.caption("Los umbrales de clasificación se marcan en −0.05 y +0.05.")
        figure = px.histogram(
            data, x="Compound", color="VADER", barmode="stack",
            category_orders={"VADER": SENTIMENTS}, color_discrete_map=SENTIMENT_COLORS,
        )
        figure.update_traces(xbins=dict(start=-1, end=1.01, size=0.1))
        figure.update_xaxes(range=[-1.01, 1.01], title="Puntaje compound")
        figure.update_yaxes(title="Reseñas")
        for threshold in (-0.05, 0.05):
            figure.add_vline(x=threshold, line_dash="dot", line_color="#D7DFE9")
        figure.update_layout(showlegend=False, bargap=0.08)
        chart(figure)
    with right:
        st.subheader("Sentimiento por voto en Steam")
        scale = st.radio("Escala", ["Conteo", "Porcentaje"], horizontal=True, label_visibility="collapsed")
        cross = pd.crosstab(data["Voto Steam"], data["VADER"])
        cross = cross.reindex(index=VOTES, columns=SENTIMENTS, fill_value=0)
        counts = cross.rename_axis(index="Voto Steam", columns="Sentimiento").stack().rename("Reseñas").reset_index()
        vote_sizes = cross.sum(axis=1)
        counts["Total del grupo"] = counts["Voto Steam"].map(vote_sizes)
        counts["Porcentaje"] = counts["Reseñas"].div(counts["Total del grupo"].replace(0, float("nan"))).fillna(0)
        figure = px.bar(
            counts, x="Voto Steam", y="Porcentaje" if scale == "Porcentaje" else "Reseñas",
            color="Sentimiento", barmode="stack",
            category_orders={"Sentimiento": SENTIMENTS, "Voto Steam": VOTES},
            color_discrete_map=SENTIMENT_COLORS,
            hover_data={"Reseñas": True, "Total del grupo": True, "Porcentaje": ":.1%"},
        )
        figure.update_xaxes(
            title=None, tickmode="array", tickvals=VOTES,
            ticktext=[f"{vote}<br>n = {vote_sizes[vote]}" for vote in VOTES],
        )
        if scale == "Porcentaje":
            figure.update_yaxes(tickformat=".0%", range=[0, 1])
        figure.update_layout(legend=dict(orientation="h", y=-0.2))
        chart(figure)
    st.subheader("Explorar reseñas")
    visible = data
    if sentiment != "Todos":
        visible = visible[visible["VADER"].eq(sentiment)]
    if vote != "Todos":
        visible = visible[visible["Voto Steam"].eq(vote)]
    st.caption(f"{len(visible)} de {len(data)} reseñas")
    styled = visible.style.map(
        lambda sentiment: f"color: {SENTIMENT_COLORS[sentiment]}; font-weight: 600",
        subset=["VADER"],
    )
    st.dataframe(styled, hide_index=True, width="stretch")
    # Evita que un texto de terceros se interprete como fórmula al abrir el CSV.
    export = visible.copy()
    export["Reseña"] = export["Reseña"].map(
        lambda value: "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value
    )
    st.download_button("Descargar reseñas filtradas", export.to_csv(index=False).encode("utf-8-sig"),
                       "resenas.csv", "text/csv")
    with st.expander("Cómo se interpreta VADER"):
        st.write(
            "Compound va de −1 a +1. Una reseña es positiva desde 0.05 y negativa "
            "hasta −0.05. Entre ambos umbrales se clasifica como neutral. "
            "El sarcasmo y la jerga pueden afectar la clasificación. "
            "La muestra contiene reseñas recientes en inglés y puede cambiar entre consultas."
        )


def compare_games():
    st.header("Comparar juegos")
    st.caption("Reseñas recientes en inglés con el mismo límite de muestra por juego.")
    st.sidebar.subheader("Filtros de comparación")
    with st.sidebar.form("comparison"):
        selected = st.multiselect(
            "Juegos para comparar", list(GAMES), default=list(GAMES)[:2],
            format_func=GAMES.get, max_selections=3,
        )
        limit = st.select_slider("Máximo por juego", REVIEW_LIMITS, value=50)
        submitted = st.form_submit_button("Comparar", type="primary")
    if submitted:
        st.session_state.comparison_query = (selected, limit)
    query = st.session_state.get("comparison_query")
    if not query or len(query[0]) < 2:
        st.info("Elige dos o tres juegos en la barra lateral y pulsa Comparar.")
        return

    selected, limit = query
    rows, unavailable = [], []
    with st.spinner("Preparando la comparación…"):
        for app_id in selected:
            try:
                reviews = cached_reviews(app_id, limit)
                scores = pd.DataFrame(score_reviews(reviews, vader()))
            except REVIEW_ERRORS:
                unavailable.append(GAMES[app_id])
                continue
            if scores.empty:
                unavailable.append(GAMES[app_id])
                continue
            rows.append({
                "Juego": GAMES[app_id],
                "Reseñas": len(scores),
                "Textos positivos (VADER)": scores["VADER"].eq("Positivo").mean(),
                "Recomiendan (Steam)": scores["Voto Steam"].eq("Recomienda").mean(),
            })
    if unavailable:
        st.warning("Sin reseñas disponibles para " + ", ".join(unavailable))
    if len(rows) < 2:
        st.info("Se necesitan datos de al menos dos juegos para mostrar la comparación.")
        return
    data = pd.DataFrame(rows)
    data["Muestra"] = data["Juego"] + "<br>n = " + data["Reseñas"].astype(str)
    measures = ["Textos positivos (VADER)", "Recomiendan (Steam)"]
    figure = px.bar(
        data.melt(id_vars=["Muestra", "Reseñas"], value_vars=measures, var_name="Métrica", value_name="Proporción"),
        x="Proporción", y="Muestra", color="Métrica", barmode="group", orientation="h",
        text="Proporción", hover_data={"Reseñas": True, "Proporción": ":.1%"},
        category_orders={"Muestra": data["Muestra"].tolist()},
        color_discrete_sequence=[SENTIMENT_COLORS["Positivo"], CHART_BLUE],
    )
    figure.update_traces(textposition="outside", texttemplate="%{x:.1%}", cliponaxis=False)
    figure.update_xaxes(
        title=None, range=[0, 1.18], tickformat=".0%", tickmode="array",
        tickvals=[0, 0.25, 0.5, 0.75, 1],
    )
    figure.update_yaxes(title=None, autorange="reversed", automargin=True)
    figure.update_layout(legend=dict(orientation="h", y=1.12))
    chart(figure)


views = {
    "Ranking": ranking, "Histórico": player_trends,
    "Reseñas": reviews_view, "Comparar juegos": compare_games,
}
views[page]()
periodic_capture(page)
