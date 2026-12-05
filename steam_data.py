"""Consulta y transforma datos públicos de Steam."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from json import dumps

import requests

GAMES = {
    730: "Counter-Strike 2",
    570: "Dota 2",
    578080: "PUBG: BATTLEGROUNDS",
    440: "Team Fortress 2",
    252490: "Rust",
    1172470: "Apex Legends",
    1086940: "Baldur's Gate 3",
    413150: "Stardew Valley",
    1245620: "ELDEN RING",
    105600: "Terraria",
    271590: "Grand Theft Auto V Legacy",
    359550: "Tom Clancy's Rainbow Six Siege",
}
PLAYERS_URL = "https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/"
REVIEWS_URL = "https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/"
SENTIMENTS = ["Positivo", "Neutral", "Negativo"]


def get_json(url, **params):
    response = requests.get(url, params=params, timeout=(4, 10))
    response.raise_for_status()
    return response.json()


def current_players(app_id):
    result = get_json(PLAYERS_URL, appid=app_id)["response"]
    count = result.get("player_count")
    if result.get("result") != 1 or type(count) is not int or count < 0:
        raise ValueError("Steam no devolvió un conteo válido")
    return count


def player_snapshot(app_ids):
    def fetch(app_id):
        try:
            return {"Juego": GAMES[app_id], "Jugadores": current_players(app_id)}
        except (requests.RequestException, ValueError, KeyError, TypeError):
            return {"Juego": GAMES[app_id], "Jugadores": None}

    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(fetch, app_ids)), datetime.now(timezone.utc)


def fetch_reviews(app_id, limit):
    reviews = {}
    cursor = "*"
    # Límite adicional para evitar bucles si Steam repite resultados.
    for _ in range(12):
        filters = {
            "appid": app_id,
            "filter": 1,  # Recent
            "languages": ["english"],
            "purchase_type": 1,  # All
            "num_per_page": min(100, limit - len(reviews)),
            "cursor": cursor,
        }
        page = get_json(REVIEWS_URL, input_json=dumps(filters))["response"]
        for review in page.get("reviews", []):
            if review.get("language") == "english" and review.get("review", "").strip():
                reviews[review["recommendationid"]] = review
            if len(reviews) == limit:
                return list(reviews.values())
        next_cursor = page.get("cursor")
        if not page.get("reviews") or not next_cursor or next_cursor == cursor:
            break
        cursor = next_cursor
    return list(reviews.values())


def sentiment_label(compound):
    if compound >= 0.05:
        return "Positivo"
    if compound <= -0.05:
        return "Negativo"
    return "Neutral"


def score_reviews(reviews, analyzer):
    rows = []
    for review in reviews:
        # VADER usa signos y mayúsculas como señales, así que se conserva el texto.
        review_text = review["review"]
        compound = analyzer.polarity_scores(review_text)["compound"]
        rows.append({
            "Reseña": review_text,
            "VADER": sentiment_label(compound),
            "Compound": compound,
            "Voto Steam": "Recomienda" if review["voted_up"] else "No recomienda",
        })
    return rows
