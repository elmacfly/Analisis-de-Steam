"""Dashboard de Steam en Shiny para Python."""
import asyncio
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from time import monotonic

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
from shiny import App, reactive, render, ui
from shinywidgets import output_widget, render_plotly
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

from player_history import read_history, record_snapshot
from steam_data import GAMES, SENTIMENTS, fetch_reviews, player_snapshot, score_reviews

VOTES = ["Recomienda", "No recomienda"]
LIMITS = [25, 50, 100, 200, 300]
BLUE = "#60A5FA"
COLORS = {"Positivo": "#34D399", "Neutral": "#FBBF24", "Negativo": "#FB7185"}
REVIEW_ERRORS = (requests.RequestException, ValueError, KeyError, TypeError)
GAME_CHOICES = {str(key): name for key, name in GAMES.items()}
ANALYZER = SentimentIntensityAnalyzer()


def game_select(id_, label, selected, multiple=False, maximum=None):
    options = {"maxItems": maximum} if maximum else {}
    return ui.input_selectize(
        id_, label, GAME_CHOICES, selected=selected, multiple=multiple, options=options,
    )


def filters(page, title, *controls):
    return ui.panel_conditional(f"input.section === '{page}'", ui.h2(title), *controls)


def graph_card(title, plot_id, *controls):
    return ui.card(ui.card_header(title), *controls, output_widget(plot_id))


def page(name, value, *contents):
    return ui.nav_panel(name, ui.div(*contents, class_="page-content"), value=value)


app_ui = ui.page_fluid(
    ui.include_css(Path(__file__).with_name("dashboard.css")),
    ui.tags.header(
        ui.h1("Análisis de Steam"),
        ui.p("Actividad de jugadores y análisis de reseñas de videojuegos"),
        class_="dashboard-heading",
    ),
    ui.layout_sidebar(
        ui.sidebar(
            filters("ranking", "Filtros del ranking",
                    game_select("games", "Juegos del catálogo", list(GAME_CHOICES), True),
                    ui.input_action_button("refresh", "Actualizar conteos")),
            filters("history", "Filtros del histórico",
                    ui.input_select("days", "Periodo", {"1": "1 día", "7": "7 días", "30": "30 días"}, selected="7"),
                    game_select("history_games", "Comparar hasta 3 juegos", list(GAME_CHOICES)[:3], True, 3)),
            filters("reviews", "Filtros de reseñas",
                    game_select("review_game", "Juego", "730"),
                    ui.input_select("review_limit", "Máximo de reseñas recientes", LIMITS, selected=100),
                    ui.input_select("sentiment", "Sentimiento VADER", ["Todos", *SENTIMENTS]),
                    ui.input_select("vote", "Voto de Steam", ["Todos", *VOTES]),
                    ui.input_action_button("retry_reviews", "Volver a consultar")),
            filters("compare", "Filtros de comparación",
                    game_select("compare_games", "Juegos para comparar", list(GAME_CHOICES)[:2], True, 3),
                    ui.input_select("compare_limit", "Máximo por juego", LIMITS, selected=50),
                    ui.input_action_button("compare", "Comparar", class_="btn-primary")),
            width=275,
        ),
        ui.navset_tab(
            page("Ranking", "ranking", ui.h2("Jugadores simultáneos"),
                 ui.output_ui("ranking_status"), ui.output_ui("ranking_metrics"),
                 graph_card("Ranking actual", "rank_chart")),
            page("Histórico", "history", ui.h2("Histórico de jugadores"),
                 graph_card("Evolución de jugadores", "history_chart"),
                 ui.output_text("history_note"),
                 ui.card(ui.card_header(ui.div(ui.span("Resumen del periodo"),
                         ui.download_button("history_csv", "Descargar histórico CSV"), class_="table-heading")),
                         ui.output_data_frame("history_table"))),
            page("Reseñas", "reviews", ui.h2("Sentimiento de las reseñas"),
                 ui.output_ui("review_heading"), ui.output_ui("review_metrics"),
                 ui.layout_columns(
                     graph_card("Distribución del puntaje VADER", "histogram",
                                ui.p("Umbrales en −0.05 y +0.05", class_="muted")),
                     graph_card("Sentimiento por voto en Steam", "vote_chart",
                                ui.input_radio_buttons("scale", "Escala", ["Conteo", "Porcentaje"], inline=True)),
                 ),
                 ui.card(ui.card_header(ui.div(ui.span("Explorar reseñas"),
                         ui.download_button("review_csv", "Descargar reseñas filtradas"), class_="table-heading")),
                         ui.output_text("review_count"), ui.output_data_frame("review_table")),
                 ui.tags.details(ui.tags.summary("Cómo se interpreta VADER"),
                                 ui.p("El puntaje compound va de −1 a +1. Es negativo hasta −0.05 "
                                      "y positivo desde +0.05. Los valores intermedios son neutros. "
                                      "El sarcasmo y la jerga pueden afectar la clasificación."))),
            page("Comparar juegos", "compare", ui.h2("Comparar juegos"),
                 ui.p("Reseñas recientes en inglés con el mismo límite por juego.", class_="muted"),
                 ui.output_ui("comparison_status"), graph_card("Sentimiento y recomendación", "comparison_chart")),
            id="section", selected="ranking",
        ),
    ),
    title="Análisis de Steam",
)


def metric(label, value):
    return ui.div(ui.div(label, class_="muted"), ui.strong(value), class_="metric")


def figure_style(figure, height=380):
    figure.update_layout(
        template="plotly_dark", paper_bgcolor="#1E2938", plot_bgcolor="#1E2938",
        font_color="#E7EBF1", height=height, margin=dict(l=12, r=24, t=35, b=15),
        legend=dict(orientation="h", y=1.08),
    )
    figure.update_xaxes(gridcolor="#344154", automargin=True)
    figure.update_yaxes(gridcolor="#344154", automargin=True)
    return figure


def empty_figure(message):
    figure = go.Figure()
    figure.add_annotation(text=message, x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False)
    figure.update_xaxes(visible=False)
    figure.update_yaxes(visible=False)
    return figure_style(figure, height=210)


def capture_games(app_ids):
    rows, captured = player_snapshot(app_ids)
    try:
        record_snapshot(rows, captured)
        return rows, captured, True
    except sqlite3.Error:
        return rows, captured, False


def server(input, output, session):
    snapshot = reactive.Value(None)
    reviews_result = reactive.Value(None)
    comparison = reactive.Value(None)
    review_cache = {}

    async def get_reviews(app_id, limit):
        key = (app_id, limit)
        cached = review_cache.get(key)
        if cached and monotonic() - cached[0] < 600:
            return cached[1]
        raw = await asyncio.to_thread(fetch_reviews, app_id, limit)
        data = pd.DataFrame(
            score_reviews(raw, ANALYZER), columns=["Reseña", "VADER", "Compound", "Voto Steam"],
        )
        review_cache[key] = (monotonic(), data)
        return data

    @reactive.effect
    async def capture():
        reactive.invalidate_later(1800)
        input.refresh()
        games = tuple(map(int, input.games() or ()))
        if not games:
            snapshot.set(None)
            return
        snapshot.set(await asyncio.to_thread(capture_games, games))

    @reactive.calc
    def ranked():
        result = snapshot()
        if result is None:
            return pd.DataFrame(columns=["Juego", "Jugadores"])
        return pd.DataFrame(result[0]).dropna().astype({"Jugadores": int}).sort_values("Jugadores", ascending=False)

    @render.ui
    def ranking_status():
        result = snapshot()
        if result is None:
            return ui.p("Selecciona al menos un juego para consultar el ranking.", class_="muted")
        rows, captured, saved = result
        missing = [row["Juego"] for row in rows if row["Jugadores"] is None]
        return ui.TagList(
            ui.p(f"Última consulta · {captured:%d/%m/%Y %H:%M:%S} UTC", class_="muted"),
            ui.p("Sin datos de Steam para " + ", ".join(missing), class_="notice") if missing else None,
            ui.p("La captura no se pudo guardar.", class_="notice") if not saved else None,
        )

    @render.ui
    def ranking_metrics():
        data = ranked()
        if data.empty:
            return None
        top = data.iloc[0]
        return ui.layout_columns(
            ui.div(ui.div(ui.div("Líder del ranking", class_="muted"), ui.strong(top["Juego"])),
                   ui.input_action_button("leader", "Ver reseñas del líder", class_="btn-primary"),
                   class_="metric leader"),
            metric("Jugadores del líder", f"{top['Jugadores']:,}"),
            metric("Juegos con datos", f"{len(data)} de {len(snapshot()[0])}"),
            col_widths=(6, 3, 3),
        )

    @reactive.effect
    @reactive.event(input.leader)
    def show_leader():
        data = ranked()
        if data.empty:
            return
        app_id = next(key for key, name in GAME_CHOICES.items() if name == data.iloc[0]["Juego"])
        ui.update_selectize("review_game", selected=app_id)
        ui.update_navset("section", selected="reviews")

    @render_plotly
    def rank_chart():
        data = ranked()
        if data.empty:
            return empty_figure("No hay conteos disponibles.")
        figure = px.bar(data, x="Jugadores", y="Juego", orientation="h", text="Jugadores")
        figure.update_traces(marker_color=["#2DD4BF"] + [BLUE] * (len(data) - 1),
                             textposition="outside", texttemplate="%{x:,d}", cliponaxis=False)
        figure.update_xaxes(range=[0, max(1, data["Jugadores"].max() * 1.22)])
        figure.update_yaxes(autorange="reversed", title=None)
        return figure_style(figure, max(370, 36 * len(data)))

    @reactive.calc
    def history_data():
        snapshot()
        games = [GAMES[int(key)] for key in input.history_games() or ()]
        try:
            data = pd.DataFrame(read_history(int(input.days())), columns=["Captura", "Juego", "Jugadores"])
        except sqlite3.Error:
            return None
        data = data[data["Juego"].isin(games)].copy()
        data["Captura"] = pd.to_datetime(data["Captura"], format="mixed", utc=True)
        return data.sort_values("Captura")

    @render_plotly
    def history_chart():
        data = history_data()
        if data is None or data.empty:
            return empty_figure("Sin capturas para los juegos y el periodo seleccionados.")
        figure = px.line(data, x="Captura", y="Jugadores", color="Juego", markers=True,
                         labels={"Captura": "Hora de captura (UTC)", "Jugadores": "Jugadores simultáneos"},
                         color_discrete_sequence=[BLUE, "#FBBF24", "#B794F6"])
        return figure_style(figure, 440)

    @render.text
    def history_note():
        data = history_data()
        if data is None:
            return "No se pudo leer el histórico local."
        if not data.empty and data.groupby("Juego").size().max() == 1:
            return "Hay una captura por juego. Actualiza el ranking para añadir otro punto."
        return "Las horas están en UTC. Las estadísticas se calculan con las capturas disponibles."

    @render.data_frame
    def history_table():
        data = history_data()
        if data is None:
            data = pd.DataFrame(columns=["Juego", "Jugadores"])
        summary = data.groupby("Juego", sort=False)["Jugadores"].agg(
            Promedio="mean", Máximo="max", Capturas="size",
        ).round({"Promedio": 1}).reset_index()
        return render.DataGrid(summary, width="100%")

    @render.download(filename="historico_jugadores.csv")
    def history_csv():
        data = history_data()
        if data is None:
            data = pd.DataFrame(columns=["Captura", "Juego", "Jugadores"])
        yield data.to_csv(index=False).encode("utf-8-sig")

    @reactive.effect
    async def load_reviews():
        if input.section() != "reviews":
            return
        input.retry_reviews()
        app_id, limit = int(input.review_game()), int(input.review_limit())
        try:
            data = await get_reviews(app_id, limit)
        except REVIEW_ERRORS:
            data = None
        reviews_result.set((app_id, limit, data))

    @reactive.calc
    def current_reviews():
        result = reviews_result()
        if result and result[:2] == (int(input.review_game()), int(input.review_limit())):
            return result[2]
        return None

    @render.ui
    def review_heading():
        app_id = int(input.review_game())
        data = current_reviews()
        result = reviews_result()
        if data is not None:
            text = f"Muestra de {len(data)} reseñas recientes en inglés" if len(data) else "Steam no devolvió reseñas en inglés."
        elif result and result[:2] == (app_id, int(input.review_limit())):
            text = "No se pudieron consultar las reseñas de Steam."
        else:
            text = "Consultando reseñas de Steam…"
        return ui.div(
            ui.img(src=f"https://cdn.cloudflare.steamstatic.com/steam/apps/{app_id}/header.jpg",
                   alt=f"Portada de {GAMES[app_id]}"),
            ui.div(ui.h3(GAMES[app_id]), ui.p(text, class_="muted")),
            class_="metric game-heading",
        )

    @render.ui
    def review_metrics():
        data = current_reviews()
        if data is None or data.empty:
            return None
        return ui.layout_columns(
            metric("Textos positivos según VADER", f"{data['VADER'].eq('Positivo').mean():.1%}"),
            metric("Recomiendan en Steam", f"{data['Voto Steam'].eq('Recomienda').mean():.1%}"),
        )

    @render_plotly
    def histogram():
        data = current_reviews()
        if data is None or data.empty:
            return empty_figure("Sin reseñas para analizar.")
        figure = px.histogram(data, x="Compound", color="VADER", barmode="stack",
                              category_orders={"VADER": SENTIMENTS}, color_discrete_map=COLORS)
        figure.update_traces(xbins=dict(start=-1, end=1.01, size=0.1))
        figure.update_xaxes(range=[-1.01, 1.01], title="Puntaje compound")
        figure.update_yaxes(title="Reseñas")
        for threshold in (-0.05, 0.05):
            figure.add_vline(x=threshold, line_dash="dot", line_color="#D7DFE9")
        return figure_style(figure)

    @render_plotly
    def vote_chart():
        data = current_reviews()
        if data is None or data.empty:
            return empty_figure("Sin reseñas para analizar.")
        counts = Counter(zip(data["Voto Steam"], data["VADER"]))
        sizes = data["Voto Steam"].value_counts().reindex(VOTES, fill_value=0)
        rows = [
            {"Voto": vote, "Sentimiento": sentiment, "Reseñas": counts[vote, sentiment],
             "Porcentaje": counts[vote, sentiment] / max(1, sizes[vote])}
            for vote in VOTES for sentiment in SENTIMENTS
        ]
        percentage = input.scale() == "Porcentaje"
        figure = px.bar(pd.DataFrame(rows), x="Voto", y="Porcentaje" if percentage else "Reseñas",
                        color="Sentimiento", barmode="stack", color_discrete_map=COLORS,
                        hover_data={"Reseñas": True, "Porcentaje": ":.1%"})
        figure.update_xaxes(title=None, tickmode="array", tickvals=VOTES,
                            ticktext=[f"{vote}<br>n = {sizes[vote]}" for vote in VOTES])
        if percentage:
            figure.update_yaxes(tickformat=".0%", range=[0, 1])
        return figure_style(figure)

    @reactive.calc
    def filtered_reviews():
        data = current_reviews()
        if data is None:
            return pd.DataFrame(columns=["Reseña", "VADER", "Compound", "Voto Steam"])
        if input.sentiment() != "Todos":
            data = data[data["VADER"].eq(input.sentiment())]
        if input.vote() != "Todos":
            data = data[data["Voto Steam"].eq(input.vote())]
        return data.reset_index(drop=True)

    @render.text
    def review_count():
        data = current_reviews()
        return f"{len(filtered_reviews())} de {len(data)} reseñas" if data is not None else ""

    @render.data_frame
    def review_table():
        data = filtered_reviews()
        styles = [
            {"rows": data.index[data["VADER"].eq(label)].tolist(), "cols": [1], "style": {"color": color, "font-weight": "600"}}
            for label, color in COLORS.items() if data["VADER"].eq(label).any()
        ]
        return render.DataGrid(data, width="100%", height="420px", styles=styles)

    @render.download(filename="resenas.csv")
    def review_csv():
        data = filtered_reviews().copy()
        data["Reseña"] = data["Reseña"].map(
            lambda text: "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text,
        )
        yield data.to_csv(index=False).encode("utf-8-sig")

    @reactive.effect
    @reactive.event(input.compare)
    async def load_comparison():
        games = tuple(map(int, input.compare_games() or ()))
        limit = int(input.compare_limit())
        if len(games) < 2:
            comparison.set(None)
            return
        results = await asyncio.gather(*(get_reviews(game, limit) for game in games), return_exceptions=True)
        rows, missing = [], []
        for game, data in zip(games, results):
            if isinstance(data, REVIEW_ERRORS) or isinstance(data, pd.DataFrame) and data.empty:
                missing.append(GAMES[game])
                continue
            if isinstance(data, BaseException):
                raise data
            rows.append({
                "Muestra": f"{GAMES[game]}<br>n = {len(data)}",
                "Reseñas": len(data),
                "Textos positivos (VADER)": data["VADER"].eq("Positivo").mean(),
                "Recomiendan (Steam)": data["Voto Steam"].eq("Recomienda").mean(),
            })
        comparison.set((rows, missing))

    @render.ui
    def comparison_status():
        result = comparison()
        if result is None:
            return ui.p("Elige dos o tres juegos y pulsa Comparar.", class_="muted")
        _, missing = result
        if missing:
            return ui.p("Sin reseñas disponibles para " + ", ".join(missing), class_="notice")
        return None

    @render_plotly
    def comparison_chart():
        result = comparison()
        if result is None or len(result[0]) < 2:
            return empty_figure("Se necesitan datos de dos juegos para comparar.")
        data = pd.DataFrame(result[0])
        measures = ["Textos positivos (VADER)", "Recomiendan (Steam)"]
        figure = px.bar(
            data.melt(id_vars=["Muestra", "Reseñas"], value_vars=measures,
                      var_name="Métrica", value_name="Proporción"),
            x="Proporción", y="Muestra", color="Métrica", barmode="group", orientation="h",
            text="Proporción", hover_data={"Reseñas": True, "Proporción": ":.1%"},
            category_orders={"Muestra": data["Muestra"].tolist()},
            color_discrete_sequence=[COLORS["Positivo"], BLUE],
        )
        figure.update_traces(textposition="outside", texttemplate="%{x:.1%}", cliponaxis=False)
        figure.update_xaxes(title=None, range=[0, 1.18], tickformat=".0%",
                            tickvals=[0, 0.25, 0.5, 0.75, 1])
        figure.update_yaxes(title=None, autorange="reversed")
        return figure_style(figure)


app = App(app_ui, server)
