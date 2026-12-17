"""Exportaciones de Wyscout (Excel de "búsqueda avanzada"): de la hoja original a filas de la base.

Lo que trae el Excel y cómo se trata:
  - Sin ID de jugador ni fecha de nacimiento: las filas NO se vinculan a `players` hasta tener un cruce
    verificado (player_id queda NULL). La clave de una fila es jugador + equipo + competencia + temporada.
  - Wyscout pone 0 cuando no tiene el dato en edad, altura, peso y valor de mercado: ahí 0 = faltante (NULL).
    En las métricas el 0 es real; la celda vacía es faltante.
  - "unknown" (pie, pasaporte) = faltante.
  - Las métricas se guardan con su nombre original de Wyscout, en formato largo (métrica, valor),
    porque cada exportación puede traer columnas distintas. No se mezclan con las de SofaScore.
"""

import math

import pandas as pd

# Columnas descriptivas del Excel -> columnas de wyscout_player_seasons. Todo lo demás numérico es métrica.
DESCRIPTIVE = {
    "Player": "player_name_reported",
    "Team": "current_team_reported",
    "Team within selected timeframe": "stats_team_reported",
    "Position": "positions",
    "Age": "age",
    "Market value": "market_value",
    "Contract expires": "contract_until",
    "Birth country": "birth_country",
    "Passport country": "passport_countries",
    "Foot": "preferred_foot",
    "Height": "height_cm",
    "Weight": "weight_kg",
    "On loan": "on_loan",
    "Matches played": "matches_played",
    "Minutes played": "minutes_played",
}
# Columnas agregadas al Excel después de exportarlo (no son de Wyscout): competencia, temporada, puestos
ADDED = {
    "Pais competencia": "competition_country",
    "Competencia": "competition",
    "Año": "season_label",
    "Puestos": "position_groups",
}
ZERO_MEANS_MISSING = {"age", "market_value", "height_cm", "weight_kg"}
UNKNOWN_MEANS_MISSING = {"preferred_foot", "passport_countries", "birth_country"}
FOOT = {"right": "Right", "left": "Left", "both": "Both"}   # mismo formato que SofaScore
REQUIRED = ["Player", "Team within selected timeframe", "Minutes played"]


def is_missing(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return isinstance(value, str) and value.strip() == ""


def _clean_descriptive(col: str, value):
    if is_missing(value):
        return None
    if col in UNKNOWN_MEANS_MISSING and str(value).strip().lower() == "unknown":
        return None
    if col in ZERO_MEANS_MISSING and value == 0:
        return None
    if col == "preferred_foot":
        return FOOT.get(str(value).strip().lower())
    if col == "on_loan":
        return {"yes": 1, "no": 0}.get(str(value).strip().lower())
    if col in {"age", "height_cm", "weight_kg", "matches_played", "minutes_played"}:
        return int(value)
    if col == "contract_until":
        return str(value)[:10]
    if col == "season_label":
        return str(int(value)) if isinstance(value, (int, float)) else str(value)
    if isinstance(value, str):
        return value.strip()
    return value


def split_export(df: pd.DataFrame, defaults: dict | None = None) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """Separa la hoja exportada en (filas descriptivas, métricas en formato largo, avisos).

    filas:    una por jugador-equipo, columnas de DESCRIPTIVE/ADDED ya limpias, más `row_key` (índice 0..n-1).
    métricas: row_key, metric (nombre original), value (float o None).
    defaults: valores para competition / season_label / competition_country si el Excel no los trae.
    """
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"Faltan columnas obligatorias en el Excel: {missing}")
    warnings = []
    known = {**DESCRIPTIVE, **ADDED}
    metric_cols = [c for c in df.columns if c not in known]
    non_numeric = [c for c in metric_cols if not pd.api.types.is_numeric_dtype(df[c])]
    if non_numeric:   # una columna de texto que no conocemos: avisar en vez de cargarla mal
        warnings.append(f"columnas de texto desconocidas (no cargadas): {non_numeric}")
        metric_cols = [c for c in metric_cols if c not in non_numeric]

    rows = pd.DataFrame({"row_key": range(len(df))})
    for src, dst in known.items():
        if src in df.columns:
            values = [_clean_descriptive(dst, v) for v in df[src]]
        else:
            values = [(defaults or {}).get(dst)] * len(df)
        rows[dst] = pd.Series(values, dtype=object)   # object: el faltante queda None (pandas lo pasaría a NaN)
    for dst in ("competition", "season_label"):
        if rows[dst].isna().any():
            raise ValueError(f"Falta `{dst}` en algunas filas: agregarlo al Excel o a la ficha .meta.json")

    key = ["player_name_reported", "stats_team_reported", "competition", "season_label"]
    dups = rows[rows.duplicated(key, keep=False)]
    if len(dups):
        warnings.append(f"{len(dups)} filas con la misma clave jugador+equipo+competencia+temporada")

    long = df[metric_cols].copy()
    long["row_key"] = range(len(df))
    long = long.melt(id_vars="row_key", var_name="metric", value_name="value")
    long["value"] = pd.Series([None if math.isnan(v) else v for v in long["value"].astype(float)], dtype=object)
    return rows, long.sort_values(["row_key", "metric"]).reset_index(drop=True), warnings


def to_wide(rows: pd.DataFrame, metrics: pd.DataFrame, id_col: str = "ws_row_id") -> pd.DataFrame:
    """Vuelve a armar una tabla ancha (una columna por métrica, numérica: faltante = NaN) para analizar en pandas."""
    numeric = metrics.assign(value=pd.to_numeric(metrics["value"], errors="coerce"))
    wide = numeric.pivot(index=id_col, columns="metric", values="value")
    wide.columns.name = None
    return rows.merge(wide, left_on=id_col, right_index=True, how="left")
