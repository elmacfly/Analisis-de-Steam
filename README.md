# Análisis de Steam

Proyecto de Programación de Ciencia de Datos. Explora qué títulos de una selección de Steam tienen más jugadores simultáneos y cómo se relaciona el sentimiento de sus reseñas con el voto de recomendación.

## Ejecutar en Windows y macOS

Usa Python 3.12, la versión con la que se verificó el proyecto, y conexión a internet para instalar las dependencias y consultar Steam.

En Windows, abre PowerShell en esta carpeta.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m shiny run --port 8501 app.py
```

En macOS, abre Terminal en esta carpeta.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m shiny run --port 8501 app.py
```

Abre la dirección local que imprime Shiny. Las consultas usan endpoints públicos de Steam y no requieren una clave en la app. La barra lateral muestra los controles de la pestaña activa.

Si ya existe la carpeta `.venv` con las dependencias instaladas, ejecuta directamente el último comando. Si `py` no detecta Python, usa la ruta completa al ejecutable de tu instalación de Python 3.12 en el primer comando.

## Metodología

El histórico de jugadores se guarda en una base SQLite local. Consulta los juegos seleccionados en **Ranking** cada 30 minutos mientras una sesión siga activa. Una actualización manual también añade una captura. En **Histórico** puedes comparar hasta tres juegos en periodos de 1, 7 o 30 días, ver el promedio y el máximo observados y descargar sus capturas en CSV. Las horas se muestran en UTC.

En **Reseñas**, el histograma incluye los umbrales de VADER. La comparación por voto permite alternar entre conteos y porcentajes. Cada porcentaje usa como denominador el número de reseñas de su propio grupo de voto.

**Comparar juegos** muestra el porcentaje de textos positivos y de recomendaciones en Steam para dos o tres juegos. El mismo límite se aplica a cada juego y la gráfica indica cuántas reseñas se analizaron por título.

- **Ranking.** El programa consulta los identificadores de 12 juegos en paralelo y ordena los conteos de mayor a menor. Son jugadores conectados en el momento de la consulta. El ranking cubre los juegos seleccionados del catálogo. Se muestra la cobertura de la consulta y se excluyen los conteos ausentes.
- **Reseñas.** Se solicita una muestra de reseñas recientes en inglés, con paginación y deduplicación por identificador. Puede haber menos reseñas que el máximo solicitado. Se conserva el texto original porque VADER usa señales como la puntuación y las mayúsculas.
- **Sentimiento.** Se clasifica el puntaje `compound` como positivo si es ≥ 0.05, negativo si es ≤ −0.05 y neutral entre ambos umbrales. La tabla cruzada compara esa clasificación con el voto de la persona que publicó la reseña. El voto sirve como referencia descriptiva y VADER puede equivocarse con sarcasmo o jerga. La muestra reciente en inglés representa únicamente las reseñas recuperadas.
- **Programación.** `steam_data.py` contiene las consultas HTTP y la transformación. `player_history.py` guarda las capturas en SQLite. `app.py` usa pandas para la agregación, Plotly para las gráficas y Shiny para la interfaz reactiva y la exportación CSV. `dashboard.css` define el tema visual.

## Preguntas para la exposición

1. ¿Qué juegos lideran entre los títulos seleccionados en el momento de la consulta?
2. ¿Cuántas reseñas con voto «Recomienda» tienen sentimiento neutral o negativo? ¿Qué muestran sus textos?
3. ¿Cómo cambia la distribución al aumentar el tamaño de la muestra de un juego?

## Fuentes

- [Steamworks, jugadores simultáneos](https://partner.steamgames.com/doc/webapi/ISteamUserStats#GetNumberOfCurrentPlayers)
- [Steamworks, endpoint de reseñas](https://partner.steamgames.com/doc/webapi/IUserReviewsService#GetAppReviews)
- [VADER, metodología y umbrales](https://github.com/cjhutto/vaderSentiment#about-the-scoring)
