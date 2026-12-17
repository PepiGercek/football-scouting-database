"""Tests del esquema SQLite (src/scouting/db/schema.sql) sobre una base en memoria.

Los datos se insertan a mano dentro de cada test: son ficticios y solo existen durante el test.
"""

import sqlite3
from pathlib import Path

import pytest

SCHEMA = Path(__file__).resolve().parents[1] / "src" / "scouting" / "db" / "schema.sql"


@pytest.fixture
def con():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA.read_text(encoding="utf-8"))
    # Dos competiciones con la misma etiqueta de temporada, dos clubes
    c.executescript("""
        INSERT INTO competitions (competition_id, name) VALUES (1, 'Liga A'), (2, 'Liga B');
        INSERT INTO competition_seasons (competition_season_id, competition_id, season_label)
            VALUES (10, 1, '2026'), (20, 2, '2026');
        INSERT INTO teams (team_id, name) VALUES (100, 'Club A'), (200, 'Club B');
        INSERT INTO extractions (extraction_id, source, dataset, competition_season_id, extracted_at_utc, raw_path)
            VALUES (1, 'sofascore', 'league_season_stats', 10, '2026-12-11T00:00:00+00:00', 'a.csv'),
                   (2, 'sofascore', 'league_season_stats', 20, '2026-12-11T00:00:00+00:00', 'b.csv'),
                   (3, 'sofascore', 'player_profile', NULL, '2026-12-11T00:00:00+00:00', 'p.json'),
                   (4, 'wikidata', 'sofascore_id_lookup', NULL, '2026-12-11T00:00:00+00:00', 'w.json');
        INSERT INTO players (player_id, display_name) VALUES (1, 'Jugador transferido'), (2, 'Sin minutos'),
                                                             (3, 'Sin nacionalidad');
    """)
    yield c
    c.close()


def test_minutos_se_suman_entre_competiciones(con):  # caso Gabriel Rojas: Racing + Cruzeiro
    con.executescript("""
        INSERT INTO sofascore_season_stats (player_id, competition_season_id, team_id, extraction_id, minutesPlayed)
            VALUES (1, 10, 100, 1, 1290), (1, 20, 200, 2, 886);
    """)
    row = con.execute("SELECT minutes_played, n_competitions, n_teams FROM v_player_minutes "
                      "WHERE player_id = 1").fetchone()
    assert row == (2176, 2, 2)


def test_minutos_faltantes_siguen_siendo_null(con):  # faltante != 0
    con.execute("INSERT INTO sofascore_season_stats (player_id, competition_season_id, team_id, extraction_id, "
                "minutesPlayed) VALUES (2, 10, 100, 1, NULL)")
    assert con.execute("SELECT minutes_played FROM v_player_minutes WHERE player_id = 2").fetchone() == (None,)


def test_se_usa_la_extraccion_mas_reciente(con):
    con.executescript("""
        INSERT INTO extractions (extraction_id, source, dataset, competition_season_id, extracted_at_utc, raw_path)
            VALUES (5, 'sofascore', 'league_season_stats', 10, '2026-12-12T00:00:00+00:00', 'a2.csv');
        INSERT INTO sofascore_season_stats (player_id, competition_season_id, team_id, extraction_id, minutesPlayed)
            VALUES (1, 10, 100, 1, 1000), (1, 10, 100, 5, 1090);
    """)
    assert con.execute("SELECT minutes_played FROM v_player_minutes WHERE player_id = 1").fetchone() == (1090,)


def test_nacionalidades_de_varias_fuentes(con):  # caso Tolói: SofaScore ITA, Wikidata ITA|BRA
    con.executescript("""
        INSERT INTO player_source_ids (player_id, source, source_player_id, link_method)
            VALUES (1, 'sofascore', '111', 'sofascore_native'), (1, 'wikidata', 'Q1', 'wikidata_P12302');
        INSERT INTO player_nationalities (player_id, source, country_iso3, extraction_id)
            VALUES (1, 'sofascore', 'ITA', 3), (1, 'wikidata', 'ITA', 4), (1, 'wikidata', 'BRA', 4);
    """)
    row = con.execute("SELECT sofascore_country, has_brazil_any_source, nationality_verification "
                      "FROM v_player_nationality WHERE player_id = 1").fetchone()
    assert row == ("ITA", 1, "multi_source")


@pytest.mark.parametrize("setup, expected", [
    ("", "no_data"),
    ("INSERT INTO player_nationalities VALUES (3, 'sofascore', 'ARG', 3);", "sofascore_only"),
    ("INSERT INTO player_nationalities VALUES (3, 'sofascore', 'ARG', 3);"
     "INSERT INTO player_source_ids VALUES (3, 'wikidata', 'Q3', 'wikidata_P12302', 4);",
     "wikidata_without_citizenship"),
    # sin ficha de SofaScore, nacionalidad solo de Wikidata (caso --from-stats): una sola fuente, no verificada
    ("INSERT INTO player_source_ids VALUES (3, 'wikidata', 'Q3', 'wikidata_P12302', 4);"
     "INSERT INTO player_nationalities VALUES (3, 'wikidata', 'ARG', 4);",
     "wikidata_only"),
])
def test_estado_de_verificacion_de_nacionalidad(con, setup, expected):
    con.executescript(setup)
    row = con.execute("SELECT nationality_verification FROM v_player_nationality WHERE player_id = 3").fetchone()
    assert row == (expected,)


def test_un_id_de_fuente_no_puede_apuntar_a_dos_jugadores(con):
    con.execute("INSERT INTO player_source_ids VALUES (1, 'sofascore', '999', 'sofascore_native', NULL)")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO player_source_ids VALUES (2, 'sofascore', '999', 'sofascore_native', NULL)")


def test_conflicto_de_fecha_de_nacimiento(con):
    con.executescript("""
        INSERT INTO player_profiles (player_id, source, extraction_id, observed_at_utc, date_of_birth)
            VALUES (1, 'sofascore', 3, '2026-12-11', '1992-08-18'), (1, 'wikidata', 4, '2026-12-11', '1992-08-19');
    """)
    assert con.execute("SELECT diff_days FROM v_dob_conflicts WHERE player_id = 1").fetchone() == (1,)


# ---------- Wyscout ----------
def test_wyscout_usa_la_exportacion_mas_reciente_por_competicion(con):
    # Un Excel viejo con Liga A y Liga B, y uno nuevo solo con Liga A: Liga B sigue saliendo del viejo
    con.executescript("""
        INSERT INTO extractions (extraction_id, source, dataset, extracted_at_utc, raw_path)
            VALUES (6, 'wyscout', 'player_season_export', '2026-12-01T00:00:00+00:00', 'viejo.xlsx'),
                   (7, 'wyscout', 'player_season_export', '2026-12-17T00:00:00+00:00', 'nuevo.xlsx');
        INSERT INTO wyscout_player_seasons (competition_season_id, team_id, extraction_id, player_name_reported,
                                            minutes_played)
            VALUES (10, 100, 6, 'J. Viejo', 500), (20, 200, 6, 'J. LigaB', 700), (10, 100, 7, 'J. Viejo', 900);
    """)
    rows = con.execute("SELECT competition, player_name_reported, minutes_played, player_id "
                       "FROM v_wyscout_latest ORDER BY competition").fetchall()
    assert rows == [("Liga A", "J. Viejo", 900, None), ("Liga B", "J. LigaB", 700, None)]


def test_wyscout_metrica_vacia_es_null(con):
    con.executescript("""
        INSERT INTO extractions (extraction_id, source, dataset, extracted_at_utc, raw_path)
            VALUES (6, 'wyscout', 'player_season_export', '2026-12-17T00:00:00+00:00', 'x.xlsx');
        INSERT INTO wyscout_player_seasons (ws_row_id, competition_season_id, extraction_id, player_name_reported)
            VALUES (1, 10, 6, 'J. Uno');
        INSERT INTO wyscout_metrics (ws_row_id, metric, value)
            VALUES (1, 'Progressive passes per 90', NULL), (1, 'Passes per 90', 0);
    """)
    vals = dict(con.execute("SELECT metric, value FROM wyscout_metrics WHERE ws_row_id = 1").fetchall())
    assert vals == {"Progressive passes per 90": None, "Passes per 90": 0.0}
