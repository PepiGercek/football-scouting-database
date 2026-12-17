-- =====================================================================================
-- Base maestra de scouting (SQLite)
--
-- Principios:
--   * La base se construye A PARTIR de los archivos crudos (data/raw/). Se puede borrar y
--     reconstruir sin volver a descargar nada.
--   * Cada dato apunta a la extracción de la que salió (fuente, fecha, archivo crudo).
--   * Los IDs originales de cada fuente se conservan en tablas *_source_ids.
--   * Faltante = NULL. Nunca se rellena con 0.
--   * Una tabla de estadísticas por proveedor: las métricas de proveedores distintos no se mezclan.
--   * La clasificación de ligas (1er/2º orden, etc.) NO vive aquí: va en config/.
-- =====================================================================================

PRAGMA foreign_keys = ON;

-- -------------------------------------------------------------------------------------
-- Competiciones, temporadas y equipos
-- -------------------------------------------------------------------------------------
CREATE TABLE competitions (
    competition_id   INTEGER PRIMARY KEY,
    name             TEXT NOT NULL,
    country          TEXT                      -- NULL hasta tener el dato verificado
);

CREATE TABLE competition_source_ids (
    competition_id         INTEGER NOT NULL REFERENCES competitions(competition_id),
    source                 TEXT NOT NULL,      -- 'sofascore', 'wikidata', ...
    source_competition_id  TEXT NOT NULL,
    PRIMARY KEY (source, source_competition_id)
);

CREATE TABLE competition_seasons (
    competition_season_id  INTEGER PRIMARY KEY,
    competition_id         INTEGER NOT NULL REFERENCES competitions(competition_id),
    season_label           TEXT NOT NULL,      -- tal como lo nombra la fuente: '2026', '25/26', '2025-Apertura'
    start_date             TEXT,               -- 'YYYY-MM-DD'; NULL hasta conocerla (necesaria para 365 días)
    end_date               TEXT,
    UNIQUE (competition_id, season_label)
);

CREATE TABLE season_source_ids (
    competition_season_id  INTEGER NOT NULL REFERENCES competition_seasons(competition_season_id),
    source                 TEXT NOT NULL,
    source_season_id       TEXT NOT NULL,
    PRIMARY KEY (source, source_season_id)
);

CREATE TABLE teams (
    team_id          INTEGER PRIMARY KEY,
    name             TEXT NOT NULL,
    parent_team_id   INTEGER REFERENCES teams(team_id)   -- reserva/juveniles -> primer equipo (NULL si no aplica o no se sabe)
);

CREATE TABLE team_source_ids (
    team_id          INTEGER NOT NULL REFERENCES teams(team_id),
    source           TEXT NOT NULL,
    source_team_id   TEXT NOT NULL,
    PRIMARY KEY (source, source_team_id)
);

-- -------------------------------------------------------------------------------------
-- Extracciones: una fila por descarga / archivo crudo
-- -------------------------------------------------------------------------------------
CREATE TABLE extractions (
    extraction_id          INTEGER PRIMARY KEY,
    source                 TEXT NOT NULL,      -- 'sofascore', 'wikidata'
    dataset                TEXT NOT NULL,      -- 'league_season_stats', 'player_profile', 'sofascore_id_lookup'
    collector              TEXT,               -- 'LanusStats', 'requests', ...
    collector_version      TEXT,
    method                 TEXT,               -- método o endpoint
    competition_season_id  INTEGER REFERENCES competition_seasons(competition_season_id),
    extracted_at_utc       TEXT NOT NULL,      -- ISO 8601
    raw_path               TEXT NOT NULL UNIQUE,  -- relativo a la raíz del proyecto
    row_count              INTEGER
);

-- -------------------------------------------------------------------------------------
-- Jugadores e identidad entre fuentes
-- -------------------------------------------------------------------------------------
CREATE TABLE players (
    player_id        INTEGER PRIMARY KEY,      -- ID interno: ninguna fuente es "dueña" del jugador
    display_name     TEXT NOT NULL
);

CREATE TABLE player_source_ids (
    player_id         INTEGER NOT NULL REFERENCES players(player_id),
    source            TEXT NOT NULL,           -- 'sofascore', 'wikidata', 'transfermarkt'
    source_player_id  TEXT NOT NULL,
    link_method       TEXT NOT NULL,           -- 'sofascore_native', 'wikidata_P12302', 'wikidata_P2446', ...
    extraction_id     INTEGER REFERENCES extractions(extraction_id),
    PRIMARY KEY (source, source_player_id)
);
CREATE INDEX idx_player_source_ids_player ON player_source_ids(player_id);

-- Instantáneas del perfil por fuente y fecha (historial: permite ver la evolución del valor)
CREATE TABLE player_profiles (
    profile_id             INTEGER PRIMARY KEY,
    player_id              INTEGER NOT NULL REFERENCES players(player_id),
    source                 TEXT NOT NULL,
    extraction_id          INTEGER NOT NULL REFERENCES extractions(extraction_id),
    observed_at_utc        TEXT NOT NULL,
    name                   TEXT,
    date_of_birth          TEXT,               -- 'YYYY-MM-DD'
    height_cm              INTEGER,
    preferred_foot         TEXT,
    positions_detailed     TEXT,               -- 'DC|DL' (orden de la fuente)
    current_team_id        INTEGER REFERENCES teams(team_id),
    contract_until         TEXT,
    market_value           REAL,
    market_value_currency  TEXT,
    market_value_kind      TEXT,               -- 'sofascore_proposed' (estimación propia de la fuente)
    UNIQUE (player_id, source, observed_at_utc)
);

-- Una fila por nacionalidad, por fuente y por extracción
CREATE TABLE player_nationalities (
    player_id        INTEGER NOT NULL REFERENCES players(player_id),
    source           TEXT NOT NULL,
    country_iso3     TEXT NOT NULL,
    extraction_id    INTEGER NOT NULL REFERENCES extractions(extraction_id),
    PRIMARY KEY (player_id, source, country_iso3, extraction_id)
);

-- -------------------------------------------------------------------------------------
-- Estadísticas SofaScore: totales por jugador, temporada y club de las estadísticas.
-- Columnas con los nombres originales de SofaScore.
-- Ojo: los porcentajes con 0 intentos vienen como 0 desde la fuente (deberían ser indefinidos).
-- -------------------------------------------------------------------------------------
CREATE TABLE sofascore_season_stats (
    stat_id                       INTEGER PRIMARY KEY,
    player_id                     INTEGER NOT NULL REFERENCES players(player_id),
    competition_season_id         INTEGER NOT NULL REFERENCES competition_seasons(competition_season_id),
    team_id                       INTEGER REFERENCES teams(team_id),  -- club donde jugó esos minutos
    extraction_id                 INTEGER NOT NULL REFERENCES extractions(extraction_id),
    accumulation                  TEXT,
    position_group                TEXT,        -- 'Defenders', ... (NULL en extracciones anteriores al etiquetado)
    player_name_reported          TEXT,
    minutesPlayed                 INTEGER,
    appearances                   INTEGER,
    rating                        REAL,        -- propietario de SofaScore
    goals                         INTEGER,
    assists                       INTEGER,
    expectedGoals                 REAL,        -- NULL = faltante real (verificado), no 0
    yellowCards                   INTEGER,
    redCards                      INTEGER,
    groundDuelsWon                INTEGER,
    groundDuelsWonPercentage      REAL,
    aerialDuelsWon                INTEGER,
    aerialDuelsWonPercentage      REAL,
    totalDuelsWon                 INTEGER,
    totalDuelsWonPercentage       REAL,
    successfulDribbles            INTEGER,
    successfulDribblesPercentage  REAL,
    tackles                       INTEGER,
    interceptions                 INTEGER,
    clearances                    INTEGER,
    blockedShots                  INTEGER,
    dribbledPast                  INTEGER,
    errorLeadToGoal               INTEGER,
    errorLeadToShot               INTEGER,
    wasFouled                     INTEGER,
    fouls                         INTEGER,
    dispossessed                  INTEGER,
    accuratePasses                INTEGER,
    accuratePassesPercentage      REAL,
    accurateFinalThirdPasses      INTEGER,
    accurateLongBalls             INTEGER,
    accurateLongBallsPercentage   REAL,
    accurateCrosses               INTEGER,
    accurateCrossesPercentage     REAL,
    keyPasses                     INTEGER,
    bigChancesCreated             INTEGER,
    passToAssist                  INTEGER,
    totalShots                    INTEGER,
    shotsOnTarget                 INTEGER,
    bigChancesMissed              INTEGER,
    goalConversionPercentage      REAL,
    hitWoodwork                   INTEGER,
    offsides                      INTEGER,
    saves                         INTEGER,
    savedShotsFromInsideTheBox    INTEGER,
    savedShotsFromOutsideTheBox   INTEGER,
    goalsConcededInsideTheBox     INTEGER,
    goalsConcededOutsideTheBox    INTEGER,
    highClaims                    INTEGER,
    successfulRunsOut             INTEGER,
    punches                       INTEGER,
    runsOut                       INTEGER,
    UNIQUE (extraction_id, player_id, team_id)
);

-- -------------------------------------------------------------------------------------
-- Wyscout: exportaciones en Excel (búsqueda avanzada). Ver src/scouting/wyscout.py.
-- El Excel no trae ID de jugador ni fecha de nacimiento: player_id queda NULL hasta tener un
-- cruce verificado con otra fuente. Equipos y competiciones se identifican por nombre.
-- Edad, altura, peso y valor en 0 en el Excel = faltante (NULL aquí).
-- -------------------------------------------------------------------------------------
CREATE TABLE wyscout_player_seasons (
    ws_row_id              INTEGER PRIMARY KEY,
    player_id              INTEGER REFERENCES players(player_id),   -- NULL = sin vincular
    competition_season_id  INTEGER NOT NULL REFERENCES competition_seasons(competition_season_id),
    team_id                INTEGER REFERENCES teams(team_id),        -- equipo de esos minutos
    extraction_id          INTEGER NOT NULL REFERENCES extractions(extraction_id),
    player_name_reported   TEXT NOT NULL,                            -- tal cual Wyscout (a veces abreviado: "B. Costella")
    current_team_reported  TEXT,                                     -- equipo actual según Wyscout
    positions              TEXT,                                     -- 'LCB, LB' (orden de Wyscout)
    position_groups        TEXT,                                     -- columna agregada al Excel: 'defensoresCentrales', ...
    age                    INTEGER,
    market_value           REAL,
    contract_until         TEXT,
    birth_country          TEXT,
    passport_countries     TEXT,                                     -- 'Argentina, Italy' (nombres, no ISO)
    preferred_foot         TEXT,                                     -- 'Right' | 'Left' | 'Both' (formato SofaScore)
    height_cm              INTEGER,
    weight_kg              INTEGER,
    on_loan                INTEGER,                                  -- 1 / 0
    matches_played         INTEGER,
    minutes_played         INTEGER,
    UNIQUE (extraction_id, player_name_reported, team_id)
);

-- Métricas en formato largo: el nombre es el original de Wyscout ('Progressive passes per 90', ...).
-- value NULL = la columna vino en la exportación pero la celda estaba vacía.
CREATE TABLE wyscout_metrics (
    ws_row_id  INTEGER NOT NULL REFERENCES wyscout_player_seasons(ws_row_id),
    metric     TEXT NOT NULL,
    value      REAL,
    PRIMARY KEY (ws_row_id, metric)
);

-- Fase 2: minutos por partido (para calcular año calendario y últimos 365 días)
CREATE TABLE player_match_minutes (
    player_id              INTEGER NOT NULL REFERENCES players(player_id),
    source                 TEXT NOT NULL,
    source_match_id        TEXT NOT NULL,
    match_date             TEXT NOT NULL,      -- 'YYYY-MM-DD'
    competition_season_id  INTEGER REFERENCES competition_seasons(competition_season_id),
    team_id                INTEGER REFERENCES teams(team_id),
    minutes_played         INTEGER,            -- NULL = sin dato; 0 = convocado sin jugar (si la fuente lo distingue)
    extraction_id          INTEGER NOT NULL REFERENCES extractions(extraction_id),
    PRIMARY KEY (player_id, source, source_match_id)
);

-- =====================================================================================
-- Vistas
-- =====================================================================================

-- Estadísticas de la extracción más reciente de cada temporada
CREATE VIEW v_sofascore_stats_latest AS
WITH ranked AS (
    SELECT extraction_id,
           ROW_NUMBER() OVER (PARTITION BY competition_season_id ORDER BY extracted_at_utc DESC) AS rn
    FROM extractions
    WHERE source = 'sofascore' AND dataset = 'league_season_stats'
)
SELECT s.*
FROM sofascore_season_stats s
JOIN ranked r ON r.extraction_id = s.extraction_id AND r.rn = 1;

-- Wyscout: filas de la exportación más reciente de cada competición y temporada.
-- Un mismo Excel puede traer varias competiciones (la extracción es el archivo), por eso se ordena por fila.
CREATE VIEW v_wyscout_latest AS
WITH ranked AS (
    SELECT w.ws_row_id,
           DENSE_RANK() OVER (PARTITION BY w.competition_season_id
                              ORDER BY e.extracted_at_utc DESC, e.extraction_id DESC) AS rk
    FROM wyscout_player_seasons w
    JOIN extractions e ON e.extraction_id = w.extraction_id
)
SELECT w.*, c.name AS competition, cs.season_label, t.name AS stats_team
FROM wyscout_player_seasons w
JOIN ranked r ON r.ws_row_id = w.ws_row_id AND r.rk = 1
JOIN competition_seasons cs ON cs.competition_season_id = w.competition_season_id
JOIN competitions c ON c.competition_id = cs.competition_id
LEFT JOIN teams t ON t.team_id = w.team_id;

-- Minutos sumados por jugador y temporada, entre ligas y clubes (ej. Racing + Cruzeiro)
CREATE VIEW v_player_minutes AS
SELECT s.player_id,
       cs.season_label,
       SUM(s.minutesPlayed)                     AS minutes_played,
       SUM(s.appearances)                       AS appearances,
       COUNT(DISTINCT s.competition_season_id)  AS n_competitions,
       COUNT(DISTINCT s.team_id)                AS n_teams
FROM v_sofascore_stats_latest s
JOIN competition_seasons cs ON cs.competition_season_id = s.competition_season_id
GROUP BY s.player_id, cs.season_label;

-- Perfil más reciente de cada jugador en cada fuente
CREATE VIEW v_player_latest_profile AS
SELECT * FROM (
    SELECT p.*,
           ROW_NUMBER() OVER (PARTITION BY p.player_id, p.source ORDER BY p.observed_at_utc DESC) AS rn
    FROM player_profiles p
) WHERE rn = 1;

-- Nacionalidades unidas entre fuentes (última extracción de cada fuente)
CREATE VIEW v_player_nationality AS
WITH ranked AS (
    SELECT n.player_id, n.source, n.country_iso3,
           DENSE_RANK() OVER (PARTITION BY n.player_id, n.source ORDER BY e.extracted_at_utc DESC) AS rk
    FROM player_nationalities n
    JOIN extractions e ON e.extraction_id = n.extraction_id
),
cur AS (SELECT DISTINCT player_id, source, country_iso3 FROM ranked WHERE rk = 1)
SELECT p.player_id,
       (SELECT GROUP_CONCAT(DISTINCT c.country_iso3) FROM cur c
         WHERE c.player_id = p.player_id AND c.source = 'sofascore')  AS sofascore_country,
       (SELECT GROUP_CONCAT(DISTINCT c.country_iso3) FROM cur c
         WHERE c.player_id = p.player_id AND c.source = 'wikidata')   AS wikidata_citizenships,
       (SELECT GROUP_CONCAT(DISTINCT c.country_iso3) FROM cur c
         WHERE c.player_id = p.player_id)                             AS all_nationalities,
       EXISTS (SELECT 1 FROM cur c
                WHERE c.player_id = p.player_id AND c.country_iso3 = 'BRA') AS has_brazil_any_source,
       CASE
           WHEN NOT EXISTS (SELECT 1 FROM cur c WHERE c.player_id = p.player_id)
                AND NOT EXISTS (SELECT 1 FROM player_source_ids s
                                 WHERE s.player_id = p.player_id AND s.source = 'wikidata')
               THEN 'no_data'                       -- ninguna fuente aportó nacionalidad
           WHEN NOT EXISTS (SELECT 1 FROM player_source_ids s
                             WHERE s.player_id = p.player_id AND s.source = 'wikidata')
               THEN 'sofascore_only'
           WHEN EXISTS (SELECT 1 FROM cur c
                         WHERE c.player_id = p.player_id AND c.source = 'wikidata')
                AND EXISTS (SELECT 1 FROM cur c
                             WHERE c.player_id = p.player_id AND c.source = 'sofascore')
               THEN 'multi_source'                  -- dos fuentes aportan nacionalidad
           WHEN EXISTS (SELECT 1 FROM cur c
                         WHERE c.player_id = p.player_id AND c.source = 'wikidata')
               THEN 'wikidata_only'                 -- sin ficha de SofaScore: una sola fuente
           ELSE 'wikidata_without_citizenship'
       END AS nationality_verification
FROM players p;

-- Conflictos de fecha de nacimiento entre SofaScore y Wikidata
CREATE VIEW v_dob_conflicts AS
SELECT s.player_id,
       s.name                                              AS sofascore_name,
       s.date_of_birth                                     AS sofascore_dob,
       w.date_of_birth                                     AS wikidata_dob,
       CAST(julianday(w.date_of_birth) - julianday(s.date_of_birth) AS INTEGER) AS diff_days
FROM v_player_latest_profile s
JOIN v_player_latest_profile w ON w.player_id = s.player_id AND w.source = 'wikidata'
WHERE s.source = 'sofascore'
  AND s.date_of_birth IS NOT NULL AND w.date_of_birth IS NOT NULL
  AND s.date_of_birth <> w.date_of_birth;
