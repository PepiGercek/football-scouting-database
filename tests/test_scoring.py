"""Tests del score de rol (src/scouting/scoring.py).

Datos mínimos escritos a mano: no dependen de la base ni de internet.
"""

import numpy as np
import pandas as pd
import pytest

from scouting.scoring import (apply_league_coefficients, compute_scores, metric_key, metric_values,
                              percentile_in, validate_metrics, weighted_score, zscores)

AERIAL = {"label": "Aéreos /90", "column": "aerialDuelsWon", "per90": True, "weight": 3}
AERIAL_PCT = {"label": "Aéreos %", "column": "aerialDuelsWonPercentage", "per90": False, "weight": 1}
DRIBBLED = {"label": "Regateado /90", "column": "dribbledPast", "per90": True, "weight": 2, "invert": True}
ERRORS = {"label": "Errores /90", "columns": ["errorLeadToShot", "errorLeadToGoal"], "per90": True, "weight": 1,
          "invert": True}


def frame(**cols) -> pd.DataFrame:
    return pd.DataFrame(cols)


# --- metric_values ---------------------------------------------------------------------------------

def test_per90_usa_minutos_de_la_competicion():
    df = frame(aerialDuelsWon=[30.0], minutesPlayed=[900.0])
    assert metric_values(df, AERIAL).iloc[0] == pytest.approx(3.0)


def test_porcentaje_no_se_convierte():
    df = frame(aerialDuelsWonPercentage=[61.5], minutesPlayed=[2700.0])
    assert metric_values(df, AERIAL_PCT).iloc[0] == 61.5


def test_minutos_cero_o_faltantes_dan_faltante_no_cero():
    df = frame(aerialDuelsWon=[10.0, 10.0], minutesPlayed=[0.0, np.nan])
    assert metric_values(df, AERIAL).isna().all()


def test_columnas_sumadas_con_una_faltante_queda_faltante():
    df = frame(errorLeadToShot=[2.0, 1.0], errorLeadToGoal=[np.nan, 0.0], minutesPlayed=[900.0, 900.0])
    v = metric_values(df, ERRORS)
    assert pd.isna(v.iloc[0])
    assert v.iloc[1] == pytest.approx(0.1)   # (1 + 0) / 900 * 90: un 0 real sí es un dato


def test_columna_inexistente_avisa():
    with pytest.raises(KeyError):
        metric_values(frame(minutesPlayed=[900.0]), AERIAL)


# --- validate_metrics ----------------------------------------------------------------------------

def test_metrica_con_column_y_columns_es_error():
    with pytest.raises(ValueError):
        validate_metrics([{"label": "x", "column": "a", "columns": ["a"], "weight": 1}])


def test_peso_negativo_es_error():
    with pytest.raises(ValueError):
        validate_metrics([{**AERIAL, "weight": -1}])


def test_metrica_repetida_es_error():
    with pytest.raises(ValueError):
        validate_metrics([AERIAL, dict(AERIAL)])


def test_metric_key():
    assert metric_key(AERIAL) == "aerialDuelsWon_p90"
    assert metric_key(ERRORS) == "errorLeadToShot+errorLeadToGoal_p90"


# --- zscores / percentiles -------------------------------------------------------------------------

def test_zscore_e_invert():
    pool = pd.Series([1.0, 2.0, 3.0])
    z = zscores(pd.Series([3.0]), pool)
    assert z.iloc[0] == pytest.approx(1 / np.std([1, 2, 3]))
    assert zscores(pd.Series([3.0]), pool, invert=True).iloc[0] == pytest.approx(-z.iloc[0])


def test_zscore_sin_variacion_es_faltante():
    assert zscores(pd.Series([2.0]), pd.Series([2.0, 2.0])).isna().all()


def test_percentil_rango_medio_y_empates():
    pool = pd.Series([1.0, 2.0, 3.0, 4.0])
    p = percentile_in(pd.Series([4.0, 2.5, 0.0]), pool)
    assert list(p) == [87.5, 50.0, 0.0]


def test_percentil_invertido_100_es_el_mejor():
    pool = pd.Series([1.0, 2.0, 3.0, 4.0])
    assert percentile_in(pd.Series([0.5]), pool, invert=True).iloc[0] == 100.0


def test_percentil_de_faltante_es_faltante():
    assert percentile_in(pd.Series([np.nan]), pd.Series([1.0, 2.0])).isna().all()


# --- weighted_score --------------------------------------------------------------------------------

def test_score_ponderado_omite_faltante_y_reporta_cobertura():
    z = pd.DataFrame({"a": [1.0, 1.0], "b": [-1.0, np.nan]})
    score, cov = weighted_score(z, {"a": 3, "b": 1}, min_coverage=0.5)
    assert score.iloc[0] == pytest.approx((3 - 1) / 4)
    assert score.iloc[1] == pytest.approx(1.0)   # NO (3*1 + 1*0) / 4: el faltante no es 0
    assert cov.iloc[1] == pytest.approx(0.75)


def test_score_bajo_cobertura_minima_queda_faltante():
    z = pd.DataFrame({"a": [np.nan], "b": [1.0]})
    score, cov = weighted_score(z, {"a": 3, "b": 1}, min_coverage=0.8)
    assert pd.isna(score.iloc[0]) and cov.iloc[0] == pytest.approx(0.25)


# --- compute_scores --------------------------------------------------------------------------------

def test_compute_scores_ordena_y_respeta_invert():
    pool = frame(aerialDuelsWon=[10.0, 20.0, 30.0, 40.0], dribbledPast=[40.0, 30.0, 20.0, 10.0],
                 minutesPlayed=[900.0] * 4)
    cand = frame(aerialDuelsWon=[40.0, 10.0], dribbledPast=[10.0, 40.0], minutesPlayed=[900.0, 900.0])
    s = compute_scores(cand, pool, [AERIAL, DRIBBLED])
    assert s["score_raw"].iloc[0] > 0 > s["score_raw"].iloc[1]
    assert s["pct_dribbledPast_p90"].iloc[0] == 87.5        # el menos regateado, arriba
    assert s["score_0_100"].iloc[0] > s["score_0_100"].iloc[1]
    assert s["score_missing_metrics"].isna().all()


def test_compute_scores_informa_metrica_faltante():
    pool = frame(aerialDuelsWon=[10.0, 20.0, 30.0], dribbledPast=[3.0, 2.0, 1.0], minutesPlayed=[900.0] * 3)
    cand = frame(aerialDuelsWon=[30.0], dribbledPast=[np.nan], minutesPlayed=[900.0])
    s = compute_scores(cand, pool, [AERIAL, DRIBBLED], min_coverage=0.5)
    assert s["score_missing_metrics"].iloc[0] == "Regateado /90"
    assert s["score_weight_coverage"].iloc[0] == pytest.approx(0.6)


def test_peso_cero_no_entra_al_score_pero_tiene_percentil():
    pool = frame(aerialDuelsWon=[10.0, 20.0, 30.0], dribbledPast=[1.0, 2.0, 3.0], minutesPlayed=[900.0] * 3)
    cand = frame(aerialDuelsWon=[30.0], dribbledPast=[3.0], minutesPlayed=[900.0])
    with_zero = compute_scores(cand, pool, [AERIAL, {**DRIBBLED, "weight": 0}])
    only_aerial = compute_scores(cand, pool, [AERIAL])
    assert with_zero["score_raw"].iloc[0] == only_aerial["score_raw"].iloc[0]
    assert not pd.isna(with_zero["pct_dribbledPast_p90"].iloc[0])


# --- normalización por liga ------------------------------------------------------------------------

def test_por_liga_cada_jugador_se_compara_con_su_liga():
    # Liga A despeja mucho (estilo), Liga B poco: el mejor de cada liga debe quedar igual de arriba
    pool = frame(league=["A"] * 3 + ["B"] * 3, clearances=[60.0, 70.0, 80.0, 10.0, 20.0, 30.0],
                 minutesPlayed=[900.0] * 6)
    cand = frame(league=["A", "B"], clearances=[80.0, 30.0], minutesPlayed=[900.0, 900.0])
    m = [{"label": "Despejes /90", "column": "clearances", "per90": True, "weight": 1}]
    by_league = compute_scores(cand, pool, m, group_col="league")
    together = compute_scores(cand, pool, m)
    assert by_league["score_raw"].iloc[0] == pytest.approx(by_league["score_raw"].iloc[1])
    assert list(by_league["pct_clearances_p90"]) == [83.3, 83.3]
    assert together["score_raw"].iloc[0] > together["score_raw"].iloc[1]   # sin separar: gana el estilo


def test_por_liga_sin_pool_de_su_liga_queda_sin_score():
    pool = frame(league=["A", "A"], clearances=[10.0, 20.0], minutesPlayed=[900.0, 900.0])
    cand = frame(league=["Z"], clearances=[20.0], minutesPlayed=[900.0])
    m = [{"label": "Despejes /90", "column": "clearances", "per90": True, "weight": 1}]
    s = compute_scores(cand, pool, m, group_col="league")
    assert pd.isna(s["score_raw"].iloc[0]) and pd.isna(s["pct_clearances_p90"].iloc[0])


# --- coeficientes por liga -------------------------------------------------------------------------

def test_coeficiente_1_no_cambia_el_score():
    adj, coef = apply_league_coefficients(pd.Series([80.0]), pd.Series(["Liga A"]), {"Liga A": 1.0})
    assert adj.iloc[0] == 80.0 and coef.iloc[0] == 1.0


def test_coeficiente_y_default_para_liga_sin_dato():
    adj, coef = apply_league_coefficients(pd.Series([80.0, 80.0]), pd.Series(["Liga A", "Liga X"]),
                                          {"Liga A": 0.5}, default=0.9)
    assert list(adj) == [40.0, 72.0] and list(coef) == [0.5, 0.9]
