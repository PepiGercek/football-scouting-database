"""Tests de src/scouting/wyscout.py con una hoja mínima escrita a mano (columnas reales de Wyscout)."""

import math

import pandas as pd
import pytest

from scouting.wyscout import split_export, to_wide


def export(**overrides) -> pd.DataFrame:
    """Dos filas: un central con todos los datos y un jugador con los 'sin dato' típicos de Wyscout."""
    base = {
        "Player": ["B. Costella", "C. Medina"],
        "Team": ["Club A", "Club C"],
        "Team within selected timeframe": ["Club A", "Club B"],
        "Position": ["LCB, RCB", "CF"],
        "Age": [24, 0],                       # 0 = sin dato
        "Market value": [300000, 0],          # 0 = sin dato
        "Contract expires": ["2026-12-31", float("nan")],
        "Birth country": ["Argentina", "unknown"],
        "Passport country": ["Argentina, Italy", "unknown"],
        "Foot": ["right", "unknown"],
        "Height": [186, 0],
        "Weight": [80, 0],
        "On loan": ["no", "yes"],
        "Matches played": [20, 3],
        "Minutes played": [1700, 120],
        "Progressive passes per 90": [5.2, float("nan")],   # vacío = faltante
        "Goals": [0, 1],                                    # 0 real
        "Competencia": ["B Nacional", "B Nacional"],
        "Año": [2026, 2026],
    }
    base.update(overrides)
    return pd.DataFrame(base)


def test_ceros_de_wyscout_son_faltantes_en_datos_descriptivos():
    rows, _, _ = split_export(export())
    r = rows.iloc[1]
    assert r["age"] is None and r["market_value"] is None and r["height_cm"] is None and r["weight_kg"] is None


def test_unknown_es_faltante_y_pie_en_formato_sofascore():
    rows, _, _ = split_export(export())
    assert rows["preferred_foot"].tolist() == ["Right", None]
    assert rows["passport_countries"].tolist() == ["Argentina, Italy", None]
    assert rows["birth_country"].tolist() == ["Argentina", None]


def test_datos_descriptivos_limpios():
    rows, _, _ = split_export(export())
    r = rows.iloc[0]
    assert (r["age"], r["height_cm"], r["on_loan"], r["contract_until"], r["season_label"]) == (24, 186, 0, "2026-12-31", "2026")
    assert rows["stats_team_reported"].tolist() == ["Club A", "Club B"]   # equipo de los minutos, no el actual
    assert rows.iloc[1]["contract_until"] is None


def test_metricas_en_formato_largo_cero_real_y_vacio_faltante():
    _, metrics, _ = split_export(export())
    v = {(k, m): val for k, m, val in metrics.itertuples(index=False)}
    assert v[(0, "Goals")] == 0.0
    assert v[(1, "Progressive passes per 90")] is None
    assert v[(0, "Progressive passes per 90")] == 5.2
    assert set(metrics["metric"]) == {"Goals", "Progressive passes per 90"}   # lo descriptivo no es métrica


def test_competencia_desde_la_ficha_si_el_excel_no_la_trae():
    df = export().drop(columns=["Competencia", "Año"])
    rows, _, _ = split_export(df, {"competition": "Federal A", "season_label": "2026"})
    assert rows["competition"].tolist() == ["Federal A", "Federal A"]


def test_sin_competencia_ni_ficha_da_error():
    with pytest.raises(ValueError, match="competition"):
        split_export(export().drop(columns=["Competencia"]))


def test_falta_columna_obligatoria_da_error():
    with pytest.raises(ValueError, match="Minutes played"):
        split_export(export().drop(columns=["Minutes played"]))


def test_columna_de_texto_desconocida_avisa_y_no_se_carga():
    _, metrics, warns = split_export(export(Comentario=["ok", "ver"]))
    assert "Comentario" not in set(metrics["metric"]) and any("Comentario" in w for w in warns)


def test_clave_duplicada_avisa():
    df = export(Player=["B. Costella", "B. Costella"], **{"Team within selected timeframe": ["Club A", "Club A"]})
    _, _, warns = split_export(df)
    assert any("misma clave" in w for w in warns)


def test_to_wide_rearma_una_columna_por_metrica():
    rows, metrics, _ = split_export(export())
    rows = rows.rename(columns={"row_key": "ws_row_id"})
    wide = to_wide(rows, metrics.rename(columns={"row_key": "ws_row_id"}))
    assert wide.loc[0, "Progressive passes per 90"] == 5.2
    assert math.isnan(wide.loc[1, "Progressive passes per 90"])
