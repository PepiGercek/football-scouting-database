"""Score de rol como funciones puras (sin base de datos), para poder testearlas.

Entrada: DataFrames con las columnas originales de SofaScore de la competición principal
(incluida `minutesPlayed`) y la lista de métricas del YAML de rol.

Principio: un dato faltante NUNCA se trata como 0. Una métrica sin dato se omite del promedio
y se informa qué fracción del peso total quedó cubierta.
"""

import numpy as np
import pandas as pd


def metric_key(metric: dict) -> str:
    """Nombre corto y estable de la métrica para las columnas de salida."""
    cols = metric.get("columns") or [metric["column"]]
    return "+".join(cols) + ("_p90" if metric.get("per90") else "")


def validate_metrics(metrics: list[dict]) -> None:
    keys = set()
    for m in metrics:
        if ("column" in m) == ("columns" in m):
            raise ValueError(f"Métrica '{m.get('label')}': usar 'column' o 'columns' (una sola)")
        if not isinstance(m.get("weight"), (int, float)) or m["weight"] < 0:
            raise ValueError(f"Métrica '{m.get('label')}': weight debe ser un número >= 0")
        k = metric_key(m)
        if k in keys:
            raise ValueError(f"Métrica repetida: {k}")
        keys.add(k)
    if sum(m["weight"] for m in metrics) <= 0:
        raise ValueError("La suma de pesos debe ser mayor a 0")


def metric_values(df: pd.DataFrame, metric: dict) -> pd.Series:
    """Valor de la métrica por jugador. Columnas sumadas: si falta alguna, queda faltante.
    per90 con minutos <= 0 o faltantes -> faltante."""
    cols = metric.get("columns") or [metric["column"]]
    missing_cols = [c for c in cols if c not in df.columns]
    if missing_cols:
        raise KeyError(f"Columnas inexistentes para '{metric.get('label')}': {missing_cols}")
    values = df[cols].sum(axis=1, min_count=len(cols))
    if metric.get("per90"):
        mins = df["minutesPlayed"].where(df["minutesPlayed"] > 0)
        values = values / mins * 90
    return values.astype(float)


def zscores(values: pd.Series, pool_values: pd.Series, invert: bool = False) -> pd.Series:
    """z-score contra el pool (desvío poblacional). Sin variación en el pool -> faltante."""
    ref = pool_values.dropna()
    sd = ref.std(ddof=0)
    if len(ref) == 0 or not np.isfinite(sd) or sd == 0:
        return pd.Series(np.nan, index=values.index)
    z = (values - ref.mean()) / sd
    return -z if invert else z


def percentile_in(values: pd.Series, pool_values: pd.Series, invert: bool = False) -> pd.Series:
    """Percentil de rango medio (0-100) de cada valor dentro del pool: los empates cuentan la mitad.
    invert: true -> 100 = el mejor aunque la métrica sea 'menos es mejor'. Faltante -> faltante."""
    ref = np.sort(pool_values.dropna().to_numpy(dtype=float))
    n = len(ref)

    def one(v):
        if pd.isna(v) or n == 0:
            return np.nan
        below = np.searchsorted(ref, v, side="left")
        equal = np.searchsorted(ref, v, side="right") - below
        above = n - below - equal
        better = above if invert else below
        return (better + 0.5 * equal) / n * 100

    return values.map(one).astype(float)


def weighted_score(z: pd.DataFrame, weights: dict[str, float], min_coverage: float):
    """Promedio ponderado de los z-scores disponibles por fila.
    Devuelve (score, cobertura de peso). Cobertura < min_coverage -> score faltante."""
    w = pd.Series(weights, dtype=float)
    z = z[w.index]
    has = z.notna()
    covered = has.mul(w, axis=1).sum(axis=1)
    coverage = covered / w.sum()
    score = z.fillna(0).mul(w, axis=1).sum(axis=1) / covered.where(covered > 0)
    score = score.where(coverage >= min_coverage)
    return score, coverage


def by_group(fn, values: pd.Series, groups: pd.Series, pool_values: pd.Series, pool_groups: pd.Series,
             **kwargs) -> pd.Series:
    """Aplica fn(valores, valores_del_pool) comparando cada fila solo con el pool de SU grupo (ej. su liga).
    Una fila cuyo grupo no está en el pool queda faltante."""
    out = pd.Series(np.nan, index=values.index, dtype=float)
    for g in groups.dropna().unique():
        mask = groups == g
        ref = pool_values[pool_groups == g]
        if len(ref.dropna()):
            out[mask] = fn(values[mask], ref, **kwargs)
    return out


def compute_scores(candidates: pd.DataFrame, pool: pd.DataFrame, metrics: list[dict],
                   min_coverage: float = 0.8, group_col: str | None = None) -> pd.DataFrame:
    """Score de rol de cada candidato contra el pool. Devuelve un DataFrame con el mismo índice que
    `candidates`: pct_<métrica>, score_raw, score_0_100, score_weight_coverage, score_missing_metrics.

    group_col (ej. "league"): cada jugador se compara solo con el pool de su mismo grupo (z-scores y
    percentiles por métrica). score_0_100 compara después esos scores con los de todo el pool."""
    validate_metrics(metrics)
    out = pd.DataFrame(index=candidates.index)
    if group_col:
        g_c, g_p = candidates[group_col], pool[group_col]
    else:
        g_c = pd.Series("all", index=candidates.index)
        g_p = pd.Series("all", index=pool.index)
    z_cand, z_pool, weights, labels = {}, {}, {}, {}
    for m in metrics:
        k = metric_key(m)
        inv = bool(m.get("invert"))
        v_c, v_p = metric_values(candidates, m), metric_values(pool, m)
        out[f"pct_{k}"] = by_group(percentile_in, v_c, g_c, v_p, g_p, invert=inv).round(1)
        z_cand[k] = by_group(zscores, v_c, g_c, v_p, g_p, invert=inv)
        z_pool[k] = by_group(zscores, v_p, g_p, v_p, g_p, invert=inv)
        weights[k], labels[k] = float(m["weight"]), m.get("label", k)
    weights = {k: w for k, w in weights.items() if w > 0}   # peso 0: se muestra, no entra al score
    zc, zp = pd.DataFrame(z_cand), pd.DataFrame(z_pool)
    out["score_raw"], out["score_weight_coverage"] = weighted_score(zc, weights, min_coverage)
    pool_score, _ = weighted_score(zp, weights, min_coverage)
    out["score_0_100"] = percentile_in(out["score_raw"], pool_score).round(1)
    out["score_raw"] = out["score_raw"].round(3)
    out["score_weight_coverage"] = out["score_weight_coverage"].round(3)
    out["score_missing_metrics"] = zc[list(weights)].isna().apply(
        lambda row: "; ".join(labels[k] for k, miss in row.items() if miss) or None, axis=1)
    return out


def apply_league_coefficients(score_0_100: pd.Series, leagues: pd.Series, coefficients: dict,
                              default: float = 1.0) -> tuple[pd.Series, pd.Series]:
    """score_adjusted = score_0_100 × coeficiente de la liga. Devuelve (ajustado, coeficiente usado)."""
    coef = leagues.map(lambda lg: coefficients.get(lg, default)).astype(float)
    return (score_0_100 * coef).round(1), coef
