# Registro de fuentes de datos

Registro de pruebas reales sobre cada fuente: qué funciona, qué falla, limitaciones y alternativas.
Cada entrada lleva fecha. No se registra nada como "funciona" sin haberlo probado.

Estados: ✅ probado y funciona · ⚠️ funciona con limitaciones · ❌ falla / no utilizable · ⏳ pendiente de probar

---

## 2026-12-10 — Entorno

- Windows 11, PowerShell, VS Code.
- Python del sistema: 3.14.8 (no se usa: riesgo de incompatibilidad con librerías de scraping).
- Entorno virtual `.venv` con **Python 3.12.14** (Astral/CPython).
- Fue necesario `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` para activar el venv.

## 2026-12-10 — LanusStats 2.1.13 (inventario)

Instalación e import: ✅

Dependencias relevantes: `curl_cffi` (imita navegador), `nodriver`, `undetected-chromedriver`,
`pydoll-python` (controlan Chrome real → algunas fuentes probablemente requieren Chrome).

Páginas soportadas (`get_available_pages()`): Fbref, Sofascore, 365Scores, Fotmob, Transfermarkt, DataFactory.

Métodos candidatos (por nombre, **no probados aún**):

| Necesidad | Clase | Método | Firma |
|---|---|---|---|
| Estadísticas de liga por jugador | SofaScore | `scrape_league_stats` | `(league, season, save_csv=False, accumulation='total', selected_positions=[...])` |
| Estadísticas de liga por jugador | FotMob | `get_players_stats_season` | `(league, season, stat)` |
| Plantillas / valores | Transfermarkt | `scrape_players_for_teams` | `(team_name, team_id, season)` |
| Valoración de equipos de una liga | Transfermarkt | `get_league_teams_valuations` | `(league, season)` |
| Minutos de un jugador | Transfermarkt | `get_player_played_data` | `(player_name, played_id)` |
| Historial de valor | Transfermarkt | `get_player_market_value` | `(player_id)` |

### Cobertura de ligas según LanusStats (`get_available_leagues`)

| Requisito | Sofascore | Fotmob | Transfermarkt |
|---|---|---|---|
| Argentina | ✅ | ✅ | ✅ |
| Resto 1ª CONMEBOL | Bol, Chi, Col, Ecu, Per, Uru, Ven, Bra · **falta Paraguay** | Col, Chi, Per, Bra | solo Chi, Bra |
| Liga MX | ✅ (Apertura/Clausura) | ❌ | ❌ |
| MLS | ✅ | ❌ | ❌ |
| Europa 1er orden | Big 5 | Big 5 | solo España |
| Europa 2º orden | solo La Liga 2 | solo La Liga 2 | ❌ |

Conclusiones preliminares:
- **SofaScore** es la mejor candidata para estadísticas de rendimiento.
- **Transfermarkt vía LanusStats no alcanza** (8 competiciones). Alternativa a evaluar: scraping propio
  con requests + BeautifulSoup, o datasets/APIs de terceros.
- La lista de ligas es la de la librería, no la de la fuente: ligas faltantes podrían agregarse por ID (a investigar).
- Fbref: reportes de que perdió estadísticas avanzadas (fin del acuerdo con Opta) — **a verificar** antes de usarla.

## 2026-12-10 — Pctile (https://pctile.com)

Decisión: **solo consulta y validación manual. No se integra a la base.**

- Términos de uso (https://pctile.com/terms, actualizados 2026-12-10) prohíben copiar estadísticas
  "in bulk, by scraping or any other automated means, or reassemble them into a database, feed or download",
  y la licencia de datos no permite redistribuirlos. Permite uso para investigación/scouting propio y citar con crédito.
- Sin exportación CSV, API ni IDs de jugador públicos.
- Proveedor: "BSD" (no identificado). Actualización diaria.
- 18 ligas: Brasileirão, Bundesliga, Championship, Superliga danesa, Eliteserien, Eredivisie, La Liga,
  Liga Portugal, Liga Profesional (ARG), Ligue 1, MLS, Premier League, Pro League (BEL), Saudi Pro League,
  Scottish Premiership, Serie A, Super League (GRE), Süper Lig (TUR).
- Ventanas: 365 días, 180 días, temporadas. Mínimo 300 minutos para entrar al pool.
- **Percentiles calculados contra las 5 grandes ligas europeas**, por grupo de posición (GK, CB, FB, CM, AM,
  WINGER, STRIKER), sin ajuste por nivel de liga. No comparables con percentiles calculados contra otro pool.

Usos previstos: verificar a mano minutos/métricas de candidatos; referencia metodológica (ventanas, mínimos de minutos).

---

## 2026-12-11 — SofaScore vía LanusStats: `scrape_league_stats` ✅

- Chrome instalado (C:\Program Files\Google\Chrome).
- `get_available_season_for_leagues` devuelve `{'id': <torneo>, 'seasons': {<nombre>: <id temporada>}}`.
  - Argentina Liga Profesional: torneo 155, temporada "2026" = 87913. (2025 dividido en "2025-Apertura"/"2025-Clausura".)
  - Brasileirão Série A: torneo 325, temporada "2026" = 87678.
- Argentina 2026, accumulation=total: **1035 filas, 55 columnas, 16.5 s**, sin bloqueos.
  - Incluye `minutesPlayed`, `appearances`, IDs SofaScore de jugador (`id`) y equipo (`team_id`), ~50 métricas.
  - **No incluye** posición, nacionalidad, edad. Posición: posible vía `selected_positions` (descarga por grupo).
  - Porcentajes con 0 intentos se reportan como 0.00 (debería ser indefinido) → tratar al procesar.
  - `expectedGoals`: 324 NaN. Hipótesis "son jugadores sin remates" **refutada**: 132 jugadores con
    `totalShots > 0` tienen xG NaN → **NaN de xG = faltante real, nunca imputar 0**.
  - IDs de jugador únicos (1035/1035). Di Lollo: id SofaScore 1217939, Boca (team_id 3202), 2682 min, 30 PJ.
  - 461 jugadores con > 900 min en la temporada 2026.
- Brasileirão 2026: **749 filas, 55 columnas, 11.7 s**. Mismo esquema. 132 NaN en xG.
  - `rating` es propietario de SofaScore: no comparable con otras fuentes.
  - Son totales de temporada: no sirven por sí solos para "últimos 365 días".

## 2026-12-11 — SofaScore: posición por grupo ✅ y ficha de jugador ✅

- Script con `selected_positions` por grupo + validación contra descarga sin filtro:
  - Argentina 2026: 1035 filas (GK 70, DEF 333, MID 403, FWD 229), 30.9 s. Sin faltantes, sin duplicados entre grupos.
  - Brasileirão 2026: 749 filas (GK 51, DEF 249, MID 296, FWD 153), 22.2 s. Ídem.
- Ficha de jugador: `SofaScore.sofascore_request('api/v1/player/<id>')` ✅ (probado con Di Lollo, 1217939). Campos útiles:
  `position` ("D"), `positionsDetailed` (["DC"] → distingue central de lateral), `height` (189), `dateOfBirth`,
  `preferredFoot`, `country` (alpha2/alpha3/name), `contractUntilTimestamp`, `proposedMarketValue` + moneda (EUR).
  - `proposedMarketValue` es **estimación propia de SofaScore** (Di Lollo: 7.200.000 EUR); no equivale al valor de Transfermarkt.
  - **Solo una nacionalidad** (`country`). No hay doble nacionalidad → no alcanza para excluir brasileños con doble pasaporte.
    Alternativa a evaluar: Wikidata (ciudadanías múltiples, licencia CC0, IDs externos) / FotMob.
- Términos de uso de SofaScore (revisión 2026-12-11):
  - https://www.sofascore.com/terms-and-conditions: el texto no se carga sin navegador (solo menú y pie). **No leídos** → pendiente lectura manual.
  - https://corporate.sofascore.com/legal-information: solo datos de la empresa (Sofa IT d.o.o., Zagreb) y privacidad del sitio corporativo.
  - robots.txt: `/api/` **no** bloqueado para `User-agent: *`. Bloquea /standings/ y rutas por año. Bloqueo total solo a Bytespider.
    Sin línea de licencia ni declaración anti-IA (a diferencia de Transfermarkt). Sin Crawl-delay.
  - Sin producto oficial de API/licencia de datos visible (solo widgets gratuitos por iframe).
- Observaciones de las fichas (prueba con 5 defensores):
  - `team` de la ficha = **club actual** a la fecha de extracción; el `team` del CSV de estadísticas = club donde jugó esos minutos
    (ej. Jherson Mosquera: Newell's en estadísticas, Deportes Tolima en ficha). Conservar ambos por separado.
  - `positionsDetailed` puede traer varias (ej. "DC|DL"). No está comprobado que la primera sea la principal.

## 2026-12-11 — SofaScore: fichas de todos los defensores del piloto ✅

`scripts/02_sofascore_player_profiles.py`, 0 fallos, incremental verificado (5 y 4 fichas reutilizadas de la prueba).

| | Argentina 2026 | Brasileirão 2026 |
|---|---|---|
| Fichas | 333/333 | 249/249 |
| Sin `market_value` | 18 | 25 |
| Sin `contract_until` | 31 | 25 |
| Sin `positions_detailed` | 9 | 6 |
| Sin `height_cm` / `preferred_foot` | 8 / 6 | 1 / 1 |
| DC puro / con DC | 141 / ~175 | 91 / ~125 |

- Hay jugadores del grupo "Defenders" (estadísticas) cuya posición detallada es solo de mediocampo (ej. "ML", "MC"):
  el grupo de la tabla y la posición detallada de la ficha no siempre coinciden.
- El orden en `positionsDetailed` varía ("DL|ML" y "ML|DL"), lo que sugiere que codifica la posición principal (no comprobado).
- Países poco esperables (ARG: SYR 2, CHE 1) sugieren que SofaScore elige **una** nacionalidad entre varias → confirma
  que no sirve para detectar doble nacionalidad.
- CONMEBOL no brasileños en defensores del Brasileirão: ARG 19, URY 11, PRY 5, COL 5, ECU 4, CHL 2, VEN 1.

## 2026-12-11 — Primer CSV combinado (estadísticas + fichas SofaScore) ✅

`scripts/03_build_pilot_csv.py` → `exports/defensores_arg_bra_2026_piloto.csv`: 582 filas, 79 columnas.
- Cruce por ID de SofaScore: 0 estadísticas sin ficha, 0 fichas sin estadísticas.
- **104 jugadores con club actual ≠ club de las estadísticas** (59 ARG, 45 BRA). Revisados: son reales
  (traspasos durante 2026 a Europa, Liga MX, MLS, Golfo; pases entre ligas), más casos de
  equipos reserva/juveniles como club actual ("Boca Juniors Reserve", "Talleres U18": IDs de equipo distintos al primer equipo)
  y 6 "No team" (libres).
- **4 jugadores con estadísticas en las dos ligas** (Gabriel Rojas Racing→Cruzeiro 1290+886 min; Matías Viña, Fabricio Bustos,
  Braian Cufré). → **Los minutos para filtros deben sumarse por jugador entre ligas**, no por fila.
- Di Lollo: fila completa y coherente (DC, 22.8 años, 189 cm, 7.2 M€ estimado SofaScore, contrato 2029-12-31, 2682 min).

## 2026-12-11 — Wikidata (SPARQL) ✅ segunda fuente, cruce por ID

`scripts/04_test_wikidata.py`. Licencia CC0. Endpoint https://query.wikidata.org/sparql (usar **POST**: con cientos de IDs, GET da 414).
- Propiedades: **P12302 Sofascore player ID**, P13897 Sofascore team ID, P14699 SofaScore tournament ID,
  P2446 Transfermarkt player ID, P7223 Transfermarkt team ID. Otras: P27 ciudadanía, P569 nacimiento, P298 ISO alpha-3.
- Cobertura sobre 578 defensores únicos: **414 (72%)** — ARG 241/333, BRA 173/245. 0 IDs duplicados en ningún sentido.
- Fecha de nacimiento: coincide 377, **difiere 37** (≈27 por 1-2 días, ≈10 por más: meses distintos, día/mes invertidos).
  Verificado que no es error de conversión (texto y timestamp de SofaScore coinciden). Ninguna fuente es "la verdad":
  conservar ambas y marcar conflicto.
- **Doble nacionalidad: funciona, pero incompleta.**
  - Confirma los casos sospechosos: Emiliano Amor ARG|SYR, Lucas Blondel CHE|ARG (SofaScore eligió la no argentina).
  - Brasileños ocultos en SofaScore: Rafael Tolói ITA|BRA, Lucas Piton (SofaScore ITA, Wikidata solo BRA).
  - Otros: Catalán CHL|ARG, David Martínez ARG|PRY, Federico Ricca URY|ITA, Thiago Silva FRA|BRA.
  - Muchas fichas sin ciudadanía cargada (ej. Ignacio Abraham) → ausencia en Wikidata ≠ "no tiene otra nacionalidad".
- Regla propuesta para "excluir brasileños": excluir si **cualquier** fuente indica BRA; si no hay dato de Wikidata,
  marcar nacionalidad como "verificación incompleta" (no asumir que no es brasileño).

## 2026-12-12 — LanusStats: catálogo de temporadas desactualizado ⚠️

- Las temporadas e IDs de SofaScore están **escritos a mano** en `LanusStats/functions.py` (2.1.13).
- Últimas disponibles (al 2026-12-12): europeas **25/26** (falta 26/27 en curso), Colombia Clausura **2025**
  (falta 2026), México Apertura **2025** (falta 2026). El resto de CONMEBOL y MLS llegan a 2026.
- `SofaScore.scrape_league_stats` toma el ID de temporada de esa lista → **no puede descargar temporadas no listadas**.
- Internamente usa `api/v1/unique-tournament/{tid}/season/{sid}/statistics?limit=100&offset=...&accumulation=...&fields=...&filters=position.in.{G~D~M~F}`
  (máx. 20 páginas = 2000 jugadores). Se puede llamar igual con `sofascore_request` y IDs obtenidos de SofaScore.
- Plan: obtener temporadas de SofaScore directamente (endpoint de temporadas del torneo, a probar) y usar un recolector propio
  del endpoint de estadísticas. También habilitaría ligas ausentes en LanusStats (Paraguay, Portugal, Championship...).

## 2026-12-12 — SofaScore: temporadas pedidas a la fuente (`scripts/07_sofascore_collect.py --list-seasons`) ✅

- Endpoint `api/v1/unique-tournament/{tid}/seasons` devuelve `name`, `year`, `id`, de la más nueva a la más vieja.
- Elegidas (más recientes): CONMEBOL y MLS "2026"; Liga MX Apertura 2026 (96191) y Clausura 2026 (87699);
  Big 5 26/27 + 25/26 (PL 96668/76986, LaLiga 97268/77559, Bundesliga 97464/77333, Serie A 95836/76457, Ligue 1 96127/77356).
- **`year` no es confiable**: Liga MX Clausura 2026 → `year: "25/26"`; Apertura 2025 → "25/26"; Apertura 2026 → "2026".
  No elegir temporadas por etiqueta: usar ID + nombre. A futuro: cargar fechas de inicio/fin de temporada.
- Colombia: el torneo "Apertura" (11539) figura como "Liga DIMAYOR 2026" → **verificado: año completo**
  (máx. 4050 min y 47 PJ vs ~1900 min / 22 PJ de un torneo corto como Liga MX). La Clausura queda deshabilitada a propósito.

## 2026-12-12 — Descarga en lote con `scripts/07_sofascore_collect.py` ✅

24 ligas/temporadas, 0 errores, validación de posiciones OK en todas: CONMEBOL 9 (sin Paraguay), MLS, Liga MX Apertura 2026 +
Clausura 2026, Big 5 + LaLiga 2 en 25/26 y 26/27. Entre 35 y 82 s por temporada (con pausas de 1.5-2.5 s entre páginas).
26/27 a diciembre: máx. 1080-1440 min (12-16 PJ).

## 2026-12-11 — SofaScore: bloqueo por volumen en la descarga de fichas ⚠️

- `02 --all --position-group Defenders --min-minutes 300`: 2.820 jugadores únicos, 451 en caché, 2.369 a pedir.
- Tras ~1.660 fichas sin fallos (pausa 1,5–2,5 s), **todas las siguientes fallaron**: 707 × `403 {'reason': 'challenge'}`
  (defensa anti-bots). Ese día ya se habían hecho ~2.100 pedidos de fichas + la descarga en lote de estadísticas.
- No se perdió nada: 2.113 fichas en el CSV; las 707 se reintentan con el modo incremental.
- Problema del script: siguió pidiendo ~25 min estando bloqueado. **Corrección**: corte automático tras
  `--max-blocked` (default 5) bloqueos seguidos y `--max-requests` para repartir descargas grandes en tandas.
- Umbral exacto y duración del bloqueo: **no conocidos**. Pendiente medir cuándo vuelve a responder.

## 2026-12-11 — Wikidata: 502 Bad Gateway en consultas por lotes ⚠️

- Consulta de 2.240 fichas en lotes de 500: lotes 1 y 2 OK (667 con ficha en Wikidata), lote 3 → `502 Bad Gateway`
  (error temporal del servicio SPARQL público). El script abortaba ante el primer error.
- **Corrección**: lotes de 250, reintentos ante 429/500/502/503/504/timeout (esperas 5, 15, 30, 60 s) y,
  si un lote sigue fallando, se informa y se continúa con los demás (resultado marcado como PARCIAL).

## 2026-12-11 — Transfermarkt vía LanusStats ⚠️ (no apto como base)

- `get_available_season_for_leagues`: Argentina `{'slug': 'superliga', 'id': 'AR1N'}`, Brasil `{'slug': 'campeonato-brasileiro-serie-a', 'id': 'BRA1'}`, `seasons: None`.
- Regla de temporada (código fuente, `get_season_id`): "2026" → `saison_id=2025`; "25/26" → `saison_id=25`.
- `get_league_teams_valuations('Primera Division Argentina','2026')` ✅ responde (Club, plantel, edad media, extranjeros, valor),
  pero **descarta los enlaces → sin IDs de equipo**.
- `scrape_players_for_teams` (revisión de código, no ejecutado): **no conserva ID de jugador**, parseo por posiciones
  fijas de columnas/filas → frágil, puede corromper datos sin error.
- Decisión: no usar LanusStats para Transfermarkt; evaluar scraper propio (requests + BS4) o dataset alternativo.
- Términos de uso: **no pudieron leerse desde la herramienta de Claude** (fetch bloqueado). Pendiente revisión manual.
- robots.txt (leído desde la máquina local, 2026-12-11): `User-agent: *` solo bloquea /ceapi, /quickselect, /jumplist,
  /navigation/getSubNavigation, /schnellsuche. **Bloqueo total** a crawlers de IA (ClaudeBot, GPTBot, PerplexityBot...),
  Scrapy y wget. Crawl-delay 3 s para bingbot.
- **Licencia RSL** (https://www.transfermarkt.de/license.xml): `<prohibits type="usage">ai-all</prohibits>` sobre todo el sitio
  → Transfermarkt declara que prohíbe todo uso de su contenido por IA. Choca con el objetivo de pasar CSV a ChatGPT/Claude/Codex.

## 2026-12-11 — transfermarkt-datasets (github.com/dcaribou/transfermarkt-datasets) ⏳

- Licencia del repositorio CC0-1.0 (no cubre los términos de Transfermarkt sobre los datos de origen).
- 12 tablas: players, player_valuations, appearances, games, clubs, competitions, transfers, etc. Incluye `player_id` de Transfermarkt.
- Competiciones incluyen ARG1, BRA1, MLS1, MEX1 (cobertura real de partidos no verificada).
- **Actualizaciones pausadas: datos hasta 2026-07-06** (valoraciones hasta 2026-06-12). Sin fecha de reanudación.
- Uso posible: respaldo / histórico / tabla de IDs de Transfermarkt. No sirve como fuente de valores actuales.

## 2026-12-11 — FotMob ⚠️ útil como validación, no como fuente principal (por ahora)

- **LanusStats → FotMob desactualizado**: catálogo fijo hasta 2025 (Argentina id 112, Brasil id 268), y el
  endpoint `api/leagueseasondeepstats` que usa `get_players_stats_season` **ya no existe** (falla con 2025 y 2026;
  la respuesta es la página de error de Chrome, aunque la librería lo informe como "bloqueo"). Además usa un
  navegador (nodriver). `api/leagues?id=112` sí respondió.
- **Temporadas reales** (`leagues?id=112` → `stats.seasonStatLinks`): 2026 = TournamentId **1000000477**, dividido en
  grupos `Apertura` y `Clausura` (mismo ID). SofaScore trata 2026 como una sola temporada.
- **JSON estáticos sin navegador** (`requests`, 200, application/json):
  - `https://data.fotmob.com/stats/112/season/1000000477/<Grupo>/topstats.json` → 71 estadísticas, solo top 3 cada una.
  - `.../<Grupo>/<stat>.json` → lista completa (ej. Clausura `mins_played` 842 filas, `interception` 419).
  - Campos por fila: `ParticiantId` (ID de jugador, con la errata de la fuente), `ParticipantName`, `TeamId`,
    `TeamName`, `StatValue`, `SubStatValue`, `MinutesPlayed`, `MatchesPlayed`, `Positions` (códigos numéricos).
- **Minutos compatibles con SofaScore**: Di Lollo (FotMob ID **1385954**) Apertura 1.200 + Clausura 1.482 = **2.682**,
  idéntico a SofaScore 2026. Año completo = suma de grupos.
- **`<stat>.json` sin grupo**: Di Lollo 2.112 min / 24 PJ → no coincide con ningún grupo ni con la suma.
  **Ventana desconocida: no usar.**
- **Métricas por 90, redondeadas a 1 decimal** (ej. intercepciones Di Lollo 1,0 y 0,9): los totales no se recuperan
  exactos (≈28 reconstruido vs 27 en SofaScore). Las listas incluyen valores 0,0 pero solo ~400 de ~830 jugadores:
  probable **mínimo de minutos para figurar** (no verificado). **Ausente = faltante, nunca 0.**
- Métricas útiles para centrales: `interception`, `effective_clearance`, `total_tackle`, `outfielder_block`,
  `ball_recovery`, `defensive_contributions`, `accurate_long_balls`, `error_lead_to_shot`. **No hay duelos aéreos.**
- **robots.txt**: `www.fotmob.com` → `Disallow: /api/*` para `User-agent: *` (permitido solo a buscadores).
  `data.fotmob.com` no tiene robots (403 AccessDenied de almacenamiento). **Términos de uso: pendiente lectura manual**
  (https://www.fotmob.com/terms).
- Decisión: SofaScore sigue como fuente principal (totales exactos, duelos aéreos, todos los jugadores).
  FotMob queda como validación cruzada de minutos. Sin recolector propio hasta revisar los términos.

## 2026-12-12 — SofaScore: bloqueo de IP confirmado ⚠️

- Pruebas con `--max-requests 5` el 2026-12-11 (noche) y el 2026-12-12: 5/5 × `403 challenge`; el corte automático
  frenó en el acto (no se acumulan pedidos).
- **Navegador desde la misma PC**: `https://api.sofascore.com/api/v1/player/1217939` → `{"error": {"code": 403,
  "reason": "challenge"}}`. El bloqueo **no es de la librería**: es de la IP (o de cómo SofaScore la ve), para toda la API.
- **Decisión: no cambiar de red para eludir el bloqueo.** Esperar, probar una vez por día con `--max-requests 5`
  y, cuando se levante, tandas de ≤300 fichas por día (el bloqueo apareció tras ~1.660 fichas seguidas).
- Mientras tanto: `04_test_wikidata.py --from-stats` consulta Wikidata con los IDs de los CSV de estadísticas,
  sin necesitar la ficha de SofaScore (nacionalidad y fecha de nacimiento para parte de los 707 sin ficha).

## 2026-12-12 — Fuentes alternativas evaluadas (solo lectura de documentación) ⏳

- **API-Football** (api-football.com): fuente oficial con API key. **La documentación no se pudo leer** desde la
  herramienta de Claude (403 en /pricing y /documentation-v3). Plan gratis, límites, campos por jugador
  (duelos aéreos, xG), cobertura y términos: **sin verificar**. Pendiente: leerlo en el navegador o probar una consulta.
- **Reep Register** (reep.football): registro de **IDs** entre proveedores, no de estadísticas.
  - Descarga gratuita (Parquet / CSV.gz / DuckDB ~321 MB), licencia **CC0 1.0** (uso libre, también comercial;
    cita solicitada como cortesía). Aclara que CC0 no otorga derechos sobre el material de terceros.
  - Incluye IDs de SofaScore (~703 mil filas), API-Football (~831 mil), Transfermarkt, Opta, Wyscout, FBref,
    StatsBomb; Wikidata como "overlay"; FotMob mencionado pero sin cifra propia.
  - Cobertura de ligas sudamericanas **no confirmada** en el texto (mapa interactivo no legible); verificar en
    `https://reep.football/coverage` o consultando la descarga.
  - Utilidad posible: cruzar SofaScore ↔ API-Football / FotMob, hoy sin puente (Wikidata no lo cubre o no está comprobado).
  - API: evaluación gratis 30 días (clave por email); producción paga. No hace falta para la descarga.

## 2026-12-14 — SofaScore: fichas completas ✅

- El bloqueo se levantó el 2026-12-12 (prueba con `--max-requests 5`: 5/5 sin fallos).
- Las 707 fichas pendientes se bajaron en tres días (300 + 300 + 101) sin fallos, sin cambiar de red:
  2.820 de 2.820 fichas de defensores (≥300 min).
- Re-corridos 04 (`--from-stats`) → 05 → 06: búsqueda Di Lollo 395 → 210 seleccionados (+ referencia);
  `sin_valor` 214 → 4, `edad_solo_wikidata` 134 → 0, `nacionalidad_no_verificada` 153 → 60.
- Para futuras descargas grandes: mantener `--max-requests 300` por día.

## 2026-12-14 — SofaScore: liga uruguaya sin métricas defensivas ⚠️

- En `uruguay_primera_division/2026` faltan para el **100% de los jugadores** (539): `interceptions`,
  `tackles`, `groundDuelsWonPercentage` y `errorLeadToGoal`. Ninguna otra liga cargada tiene ese hueco
  (control: columnas con > 50% faltante por liga/temporada).
- Es un hueco de cobertura de la fuente para toda la liga, no de jugadores puntuales. Se tratan como
  faltantes, nunca como 0.
- Efecto: en el score de rol (`scripts/08_score_candidates.py`) los 11 centrales candidatos de Uruguay
  quedan **sin score** (cubren el 75% del peso, el mínimo es 80%) y van a revisión manual.
- Alternativas a evaluar: FotMob como fuente de validación para esas métricas (ver su entrada).

## 2026-12-14/15 — SofaScore: Liga Portugal, Eredivisie y Belgian Pro League ✅

- IDs de torneo (no están en LanusStats) verificados con `07_sofascore_collect.py --list-seasons`:
  Liga Portugal **238**, Eredivisie **37** ("VriendenLoterij Eredivisie 25/26"), Belgian Pro League **38**
  ("Pro League"). Temporadas 25/26 (completa) + 26/27 (en curso).
- Bélgica: los **playoffs van en el mismo torneo** (25/26: máx. 3.600 min, 41 PJ). No hay riesgo de duplicar minutos.
- Fichas de defensores nuevos (≥300 min): 448, bajadas en tres tandas (100 + 48 el 14, 300 el 15) sin fallos.
  Total: 3.276 de 3.276. Desde ahora usar siempre `--max-age-days 30` (con el default de 7 días el script
  vuelve a pedir fichas ya descargadas).
- Resultado: pool de centrales 1.340 (Portugal 71, Eredivisie 71, Bélgica 67); búsqueda Di Lollo 216 candidatos
  (6 de estas ligas). Descartes revisados: Ordóñez y Araújo (valor €36M), Otamendi (38 años), laterales
  (A. Núñez, Y. Medina, D. Rivas); Rodrigo Abascal por valor €380k < €500k (valor de SofaScore posiblemente
  desactualizado: revisar a mano).

## 2026-12-14 — Coeficientes por liga para el score de rol ✅ (criterio propio + Opta como referencia)

- Para qué: con el score normalizado por liga (`config/projects/di_lollo/rol.yaml`), el mejor central de cada
  liga queda igual; el coeficiente de liga (`config/league_coefficients.yaml`) corrige por nivel.
- **Valor de mercado mediano por liga: descartado.** Mide poder económico, no nivel (ponía MLS y Liga MX por
  encima de Argentina).
- **Opta Power Rankings** (theanalyst.com, artículo "strongest leagues", actualización del 2026-07-27):
  cubre ligas de todo el mundo, rating 0–100 por club, liga = promedio de sus clubes. La tabla es una imagen o
  widget (la herramienta no la lee); se consultó a mano desde capturas el 2026-12-14. Condiciones de uso no
  encontradas (`/terms-of-use` da 404): **no se copia la tabla al repo**, solo los coeficientes derivados.
- **Fórmula** (escala propia): `coef = 0,65 + 0,35 × (rating_liga − rating_Perú) / (rating_Premier − rating_Perú)`
  (Perú 0,65 – Premier 1,00). Coincide en general con el borrador por criterio propio. Diferencias: Portugal
  debajo de Argentina y Bélgica, Paraguay arriba de Uruguay.
- **ClubElo** (clubelo.com): API abierta en CSV. En sus listados aparecen clubes de Argentina, Colombia, Perú,
  Ecuador, Chile y Bolivia, pero no hay ninguna frase que declare su cobertura. Pendiente: probar un pedido a
  la API (si cubre Sudamérica, es una alternativa abierta a Opta).
- **KickAlgor, ranking CONMEBOL** (por resultados en copas internacionales): visto solo en resultados de
  búsqueda, sin leerlo directamente. Útil como control del orden dentro de Sudamérica.
- **Paper Glicko-2** (arXiv 2310.11459, 2023): ratings de ligas de Europa y Sudamérica; referencia de método.

## 2026-12-17 — Wyscout (exportación en Excel) ✅ fuente separada, sin ID de jugador

- Origen: exportación de una cuenta de Wyscout ("búsqueda avanzada"), recibida como Excel. Uso: análisis propio;
  **no publicar los datos en bruto** (la licencia de Wyscout suele prohibir redistribuirlos). El archivo vive en
  `data/raw/wyscout/` (ignorado por Git) con una ficha `.meta.json` de origen.
- Contenido: ascenso argentino 2026, **2.327 filas** (B Nacional 917, Federal A 851, B Metropolitana 559),
  95 equipos, **113 métricas** con nombres originales de Wyscout. Trae métricas que SofaScore no tiene:
  pases progresivos, xG/xA, acciones defensivas ajustadas por posesión (PAdj), duelos defensivos y ofensivos
  separados, carreras progresivas, pases al último tercio.
- **Sin ID de jugador ni fecha de nacimiento**, y nombres a veces abreviados ("B. Costella"). Las filas se cargan
  sin vincular a `players` (`player_id` NULL); un cruce con SofaScore tendrá que ser por nombre + equipo + edad
  y verificado a mano. El ascenso casi no está en SofaScore (solo se cargó Primera).
- **0 = sin dato** en edad (46), altura (1.167), peso (1.410) y valor de mercado (1.833 de 2.327): se cargan como
  NULL. "unknown" en pie (1.107) y pasaporte también. En las métricas el 0 es real y la celda vacía es faltante.
- El Excel trae columnas agregadas después de exportar (competencia, año, puestos) y hojas por puesto con
  percentiles y puntajes calculados por terceros: se guardan en el archivo crudo pero **no se cargan**.
- Base: tablas `wyscout_player_seasons` (una fila por jugador-equipo-competencia) y `wyscout_metrics` (formato
  largo), vista `v_wyscout_latest`. Las métricas no se mezclan con las de SofaScore (definiciones distintas).
- Requiere `openpyxl` (agregado a `requirements.txt`).

## Pendientes (actualizado 2026-12-15)

- ⏳ Copas internacionales (Libertadores, Sudamericana; Champions/Europa League): hoy solo hay datos de liga
  local. Jugadores como Gustavo Gómez pueden rendir distinto en copa. Verificar si SofaScore las ofrece.

- ⏳ Minutos en los últimos 365 días (fase C): minutos por partido; hoy se usa la ventana por temporada.
- ⏳ IDs de torneo en SofaScore: Paraguay y el resto de Europa de segundo orden (Turquía, Grecia, Dinamarca,
  Escocia, Austria, Suiza, Championship, 2. Bundesliga, Serie B, Ligue 2) (`config/sofascore_tournaments.yaml`).
  Portugal, Eredivisie y Bélgica: hechos.
- ⏳ ClubElo: probar la API para ver si cubre Sudamérica (alternativa abierta para los coeficientes de liga).
- ⏳ Términos de uso de SofaScore y FotMob: lectura manual (no se pudieron leer desde la herramienta).
- ⏳ API-Football: leer documentación y términos en el navegador. Reep Register: verificar cobertura sudamericana.
- ℹ️ Colombia Clausura: cubierta por el torneo de año completo (11539); no habilitar el otro para no duplicar minutos.
- ✅ Resueltos: Brasileirão 2026, etiquetado por posición, cruce entre fuentes (Wikidata), evaluación de FotMob,
  fichas SofaScore de los 2.820 defensores (bloqueo superado con tandas de ≤300/día).
  Transfermarkt descartado como fuente de datos (licencia RSL `ai-all`); su ID solo llega vía Wikidata.
