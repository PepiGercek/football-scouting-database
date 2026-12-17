"""Ordena los candidatos de una búsqueda con un score de rol (no descarta a nadie).

Uso:
    python scripts/08_score_candidates.py config/projects/di_lollo/rol.yaml

Requiere haber corrido antes la búsqueda del rol (scripts/06_run_search.py), que genera
exports/<búsqueda>.csv. El grupo de comparación (pool) se lee de la base maestra.

Salidas (en exports/<proyecto>/ y reports/<proyecto>/ si el YAML está en config/projects/<proyecto>/):
    exports/<búsqueda>_score.csv      todos los candidatos (+ referencia) ordenados por score
    exports/<búsqueda>_top<N>.csv     referencia + los N primeros (propuesta para revisión manual)
    exports/<búsqueda>_graficos.csv   referencia + candidatos + excluidos de scouting (pie, descarte manual)
                                      + compañeros de equipo de la referencia (bloque `teammates` del rol)
                                      + seguimiento (`manual_watchlist` de la búsqueda: descartados que se
                                      quieren mostrar igual, ej. por lesión),
                                      con columnas `estado` y `nota` (asterisco listo para usar en un gráfico)
    reports/score_<rol>.json          configuración usada, pool, controles y avisos

Método: ver el encabezado del YAML de rol y src/scouting/scoring.py.
"""

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import warnings

import pandas as pd
import yaml

# Aviso de rendimiento de pandas por agregar columnas de a una: cosmético con ~200 filas
warnings.simplefilter("ignore", pd.errors.PerformanceWarning)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
from scouting.projects import output_dirs  # noqa: E402
from scouting.rules import FOOT_ES, find_by_sofascore_id, parse_positions  # noqa: E402
from scouting.scoring import apply_league_coefficients, compute_scores, metric_key  # noqa: E402

DB_PATH = PROJECT_ROOT / "data" / "db" / "scouting.sqlite"
LEAGUES_PATH = PROJECT_ROOT / "config" / "leagues.yaml"


def read_yaml(path: Path) -> dict:
    return yaml.safe_load((PROJECT_ROOT / path).read_text(encoding="utf-8"))


def search_leagues(search: dict) -> list[str]:
    groups = yaml.safe_load(LEAGUES_PATH.read_text(encoding="utf-8"))["groups"]
    leagues = list(dict.fromkeys(name for g in search["league_groups"] for name in groups[g]))
    excluded = set(search.get("exclude_leagues") or [])
    return [lg for lg in leagues if lg not in excluded]


def load_pool(leagues: list[str], seasons: list[str], pool_cfg: dict) -> pd.DataFrame:
    """Centrales de las ligas de la búsqueda: fila de la competición principal (más minutos)."""
    con = sqlite3.connect(DB_PATH)
    ml, ms = ",".join("?" for _ in leagues), ",".join("?" for _ in seasons)
    stats = pd.read_sql(f"""
        SELECT s.*, c.name AS league, cs.season_label
        FROM v_sofascore_stats_latest s
        JOIN competition_seasons cs ON cs.competition_season_id = s.competition_season_id
        JOIN competitions c ON c.competition_id = cs.competition_id
        WHERE c.name IN ({ml}) AND cs.season_label IN ({ms})
    """, con, params=leagues + seasons)
    prof = pd.read_sql("SELECT player_id, name AS profile_name, positions_detailed "
                       "FROM v_player_latest_profile WHERE source = 'sofascore'", con)
    con.close()
    stats["_m"] = stats["minutesPlayed"].fillna(-1)
    main = stats.sort_values("_m", ascending=False).drop_duplicates("player_id").drop(columns="_m")
    main = main.merge(prof, on="player_id", how="left")
    wanted = set(pool_cfg["positions_any_of"])
    is_pos = main["positions_detailed"].map(lambda t: bool(wanted & set(parse_positions(t))))
    return main[is_pos & (main["minutesPlayed"] > pool_cfg["min_minutes"])].reset_index(drop=True)


def load_teammates(leagues: list[str], seasons: list[str], tm_cfg: dict, positions: list[str],
                   exclude_ids: set[str]) -> pd.DataFrame:
    """Centrales del equipo de la referencia (ej. Boca), con su fila de ese equipo (la de más minutos).
    Se usan para comparar a la referencia con sus compañeros; no son candidatos."""
    con = sqlite3.connect(DB_PATH)
    ml, ms = ",".join("?" for _ in leagues), ",".join("?" for _ in seasons)
    stats = pd.read_sql(f"""
        SELECT s.*, c.name AS league, cs.season_label, t.name AS stats_team
        FROM v_sofascore_stats_latest s
        JOIN competition_seasons cs ON cs.competition_season_id = s.competition_season_id
        JOIN competitions c ON c.competition_id = cs.competition_id
        JOIN teams t ON t.team_id = s.team_id
        WHERE c.name IN ({ml}) AND cs.season_label IN ({ms}) AND t.name = ?
    """, con, params=leagues + seasons + [tm_cfg["team"]])
    prof = pd.read_sql("""
        SELECT lp.player_id, lp.name AS profile_name, lp.positions_detailed, lp.preferred_foot, lp.height_cm,
               lp.market_value, lp.market_value_currency, lp.contract_until, lp.date_of_birth,
               ct.name AS current_team
        FROM v_player_latest_profile lp LEFT JOIN teams ct ON ct.team_id = lp.current_team_id
        WHERE lp.source = 'sofascore'""", con)
    ids = pd.read_sql("SELECT player_id, GROUP_CONCAT(source_player_id, '|') AS sofascore_id "
                      "FROM player_source_ids WHERE source = 'sofascore' GROUP BY 1", con)
    con.close()
    stats["_m"] = stats["minutesPlayed"].fillna(-1)
    tm = stats.sort_values("_m", ascending=False).drop_duplicates("player_id").drop(columns="_m")
    tm = tm.merge(prof, on="player_id", how="left").merge(ids, on="player_id", how="left")
    wanted = set(positions)
    is_pos = tm["positions_detailed"].map(lambda t: bool(wanted & set(parse_positions(t))))
    tm = tm[is_pos & (tm["minutesPlayed"] >= tm_cfg.get("min_minutes", 0))
            & ~tm["sofascore_id"].astype(str).isin(exclude_ids)].copy()
    tm["name"] = tm["profile_name"].fillna(tm["player_name_reported"])
    dob = pd.to_datetime(tm["date_of_birth"], errors="coerce")
    tm["age"] = ((pd.Timestamp.today().normalize() - dob).dt.days / 365.25 * 10) // 1 / 10
    tm["minutes_total"] = tm["minutesPlayed"]
    tm["is_reference"] = False
    tm["estado"] = "companero"
    return tm.reset_index(drop=True)


def chart_note(r, search: dict, note_min_minutes: float) -> str | None:
    """Nota corta para usar como asterisco en gráficos: por qué un jugador está fuera del ranking
    o por qué su score hay que leerlo con cuidado."""
    notes = []
    if r["estado"] == "excluido_scouting":
        foot_cfg = search.get("preferred_foot") or {}
        if r.get("preferred_foot") in set(foot_cfg.get("exclude") or []):
            extra = f" ({foot_cfg['note']})" if foot_cfg.get("note") else ""
            notes.append(f"{FOOT_ES.get(r['preferred_foot'], r['preferred_foot'])}{extra}")
        manual = find_by_sofascore_id(r.get("sofascore_id"), search.get("manual_exclusions"))
        if manual:
            notes.append(manual["reason"])
    if r["estado"] == "seguimiento":
        w = find_by_sofascore_id(r.get("sofascore_id"), search.get("manual_watchlist"))
        if w:
            notes.append(f"seguimiento: {w['reason']}")
        if isinstance(r.get("exclusion_reasons"), str):
            notes.append(f"fuera de la búsqueda ({r['exclusion_reasons']})")
    m = r.get("minutesPlayed")
    if pd.notna(m) and m < note_min_minutes:
        notes.append(f"{m:.0f} min en su liga principal")
    if pd.isna(r.get("score_raw")):
        miss = r.get("score_missing_metrics")
        notes.append(f"sin score (faltan: {miss})" if isinstance(miss, str) else "sin score")
    return "* " + "; ".join(notes) if notes else None


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    role_path = Path(sys.argv[1])
    exports_dir, reports_dir = output_dirs(role_path, PROJECT_ROOT)
    role = yaml.safe_load(role_path.read_text(encoding="utf-8"))
    search = read_yaml(Path(role["search"]))
    search_exports, _ = output_dirs(Path(role["search"]), PROJECT_ROOT)   # donde el 06 dejó los candidatos
    coef_cfg = read_yaml(Path(role["league_coefficients"]))
    seasons = [str(s) for s in search["seasons"]]
    leagues = search_leagues(search)
    warnings: list[str] = []

    # 1) Candidatos (salida de la búsqueda) y pool (base maestra)
    cand_csv = search_exports / f"{search['name']}.csv"
    if not cand_csv.exists():
        print(f"No existe {cand_csv.relative_to(PROJECT_ROOT)}: correr antes scripts/06_run_search.py {role['search']}")
        return 1
    if DB_PATH.stat().st_mtime > cand_csv.stat().st_mtime:
        warnings.append(f"La base es más nueva que {cand_csv.name}: conviene re-correr la búsqueda (06)")
    cand = pd.read_csv(cand_csv, dtype={"sofascore_id": str})
    cand["estado"] = cand["is_reference"].astype(bool).map({True: "referencia", False: "candidato"})
    scout_csv = search_exports / f"{search['name']}_excluidos_scouting.csv"
    if scout_csv.exists():
        excl = pd.read_csv(scout_csv, dtype={"sofascore_id": str})
        excl["estado"] = "excluido_scouting"
        cand = pd.concat([cand, excl], ignore_index=True)
    else:
        warnings.append(f"No existe {scout_csv.name}: re-correr la búsqueda (06) para incluir excluidos de scouting")
    watch_csv = search_exports / f"{search['name']}_seguimiento.csv"
    if search.get("manual_watchlist"):
        if watch_csv.exists():
            watch = pd.read_csv(watch_csv, dtype={"sofascore_id": str})
            watch["estado"] = "seguimiento"
            cand = pd.concat([cand, watch], ignore_index=True)
        else:
            warnings.append(f"No existe {watch_csv.name}: re-correr la búsqueda (06) para incluir el seguimiento")
    tm_cfg = role.get("teammates")
    if tm_cfg:
        ref_ids = set(cand.loc[cand["is_reference"].astype(bool), "sofascore_id"].astype(str))
        mates = load_teammates(leagues, seasons, tm_cfg, role["pool"]["positions_any_of"], ref_ids)
        if mates.empty:
            warnings.append(f"Sin compañeros de {tm_cfg['team']} con >= {tm_cfg.get('min_minutes', 0)} min")
        cand = pd.concat([cand, mates], ignore_index=True)
    pool = load_pool(leagues, seasons, role["pool"])
    if len(pool) < role["pool"].get("small_pool_warning", 0):
        warnings.append(f"Pool chico: {len(pool)} jugadores")

    # 2) Score contra el pool + ajuste por liga
    coefs = coef_cfg.get("coefficients") or {}
    default = float(coef_cfg.get("default", 1.0))
    no_coef = sorted(set(cand["league"].dropna()) - set(coefs))
    if no_coef:
        warnings.append(f"Ligas sin coeficiente (se usa {default}): {no_coef}")
    normalize = role["score"].get("normalize", "all")
    if normalize not in ("league", "all"):
        raise ValueError(f"score.normalize debe ser 'league' o 'all', no {normalize!r}")
    min_cov = role["score"]["min_weight_coverage"]
    scores = compute_scores(cand, pool, role["metrics"], min_cov,
                            group_col="league" if normalize == "league" else None)
    if normalize == "league":
        # Comparación: el mismo score contra TODOS los centrales juntos (sin separar por liga)
        glob = compute_scores(cand, pool, role["metrics"], min_cov)[["score_raw", "score_0_100"]]
        scores = scores.join(glob.add_prefix("global_"))
        small = role["pool"].get("small_league_warning", 0)
        sizes = pool["league"].value_counts()
        chicos = {lg: int(n) for lg, n in sizes.items() if n < small}
        if chicos:
            warnings.append(f"Ligas con pocos centrales en el pool (< {small}): {chicos}")
        sin_pool = sorted(set(cand["league"].dropna()) - set(sizes.index))
        if sin_pool:
            warnings.append(f"Ligas de candidatos sin centrales en el pool (quedan sin score): {sin_pool}")
    cand = cand.join(scores).copy()   # copy(): evita el PerformanceWarning de pandas (muchas columnas)
    cand["score_adjusted"], cand["league_coefficient"] = apply_league_coefficients(
        cand["score_0_100"], cand["league"], coefs, default)
    few = cand["minutesPlayed"].isna() | (cand["minutesPlayed"] <= role["pool"]["min_minutes"])
    cand["score_note"] = None
    cand.loc[few, "score_note"] = cand.loc[few, "minutesPlayed"].map(
        lambda m: f"pocos minutos en la competición principal ({m:.0f}): score poco estable"
        if pd.notna(m) else "sin minutos en la competición principal")
    cand.loc[cand["score_raw"].isna(), "score_note"] = "sin score: datos insuficientes"

    # 3) Orden: referencia primero (sin puesto), después por score ajustado (sin score al final).
    #    Los excluidos de scouting no tienen puesto: se informa el que tendrían (rank_equivalente).
    note_min = float(role["output"].get("note_min_minutes", 1500))
    cand["nota"] = cand.apply(lambda r: chart_note(r, search, note_min), axis=1)
    is_excl = cand["estado"].isin(["excluido_scouting", "companero", "seguimiento"])
    excluded = cand[is_excl].copy()   # sin puesto: excluidos de scouting, compañeros y seguimiento
    cand = cand[~is_excl].copy()
    is_ref = cand["is_reference"].astype(bool)
    others = cand[~is_ref].sort_values(["score_adjusted", "minutes_total"], ascending=[False, False],
                                       na_position="last")
    others["rank"] = range(1, len(others) + 1)
    others.loc[others["score_adjusted"].isna(), "rank"] = None
    if "global_score_0_100" in others:
        g = others["global_score_0_100"].rank(ascending=False, method="first")
        others["rank_global"] = g.where(others["global_score_0_100"].notna())
    ranked = pd.concat([cand[is_ref].assign(rank=None), others])
    ranked_scores = others["score_adjusted"].dropna().to_numpy()
    excluded["rank"] = None
    excluded["rank_equivalente"] = excluded["score_adjusted"].map(
        lambda v: int((ranked_scores > v).sum()) + 1 if pd.notna(v) else None)

    score_cols = ["rank", "estado", "nota", "is_reference", "name", "age", "current_team", "league", "market_value",
                  "minutes_total", "minutesPlayed", "score_adjusted", "score_0_100", "league_coefficient",
                  "score_raw", "score_weight_coverage", "score_missing_metrics", "score_note"]
    if "rank_global" in ranked:
        score_cols += ["rank_global", "global_score_0_100", "global_score_raw"]
    pct_cols = [f"pct_{metric_key(m)}" for m in role["metrics"]]
    rest = [c for c in cand.columns if c not in score_cols + pct_cols]
    ranked = ranked[score_cols + pct_cols + rest]
    charts = pd.concat([ranked, excluded], ignore_index=True)
    charts = charts[["rank", "rank_equivalente"] + [c for c in charts.columns if c not in ("rank", "rank_equivalente")]]

    exports_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)
    top_n = int(role["output"]["top_n"])
    out_csv = exports_dir / f"{search['name']}_score.csv"
    top_csv = exports_dir / f"{search['name']}_top{top_n}.csv"
    ranked.to_csv(out_csv, index=False, encoding="utf-8-sig")
    charts_csv = exports_dir / f"{search['name']}_graficos.csv"
    charts.to_csv(charts_csv, index=False, encoding="utf-8-sig")
    ranked[ranked["is_reference"].astype(bool) | (ranked["rank"] <= top_n)].to_csv(
        top_csv, index=False, encoding="utf-8-sig")

    # 4) Controles
    controls = []
    for c in role.get("controls") or []:
        row = ranked[ranked["sofascore_id"] == str(c["sofascore_id"])]
        ex = excluded[excluded["sofascore_id"] == str(c["sofascore_id"])]
        if row.empty and not ex.empty:
            e = ex.iloc[0]
            controls.append({"name": c["name"], "status": f"excluido de scouting ({e['nota']}); "
                             f"puesto equivalente {e['rank_equivalente']}"})
            continue
        if row.empty:
            controls.append({"name": c["name"], "status": "no está entre los candidatos de la búsqueda"})
            continue
        r = row.iloc[0]
        rg = r.get("rank_global")
        controls.append({"name": c["name"], "rank": None if pd.isna(r["rank"]) else int(r["rank"]),
                         "rank_global": None if rg is None or pd.isna(rg) else int(rg),
                         "is_reference": bool(r["is_reference"]),
                         "score_adjusted": None if pd.isna(r["score_adjusted"]) else float(r["score_adjusted"]),
                         "score_raw": None if pd.isna(r["score_raw"]) else float(r["score_raw"])})

    n_cand = int((~ranked["is_reference"].astype(bool)).sum())
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "role_file": role_path.as_posix(),
        "role": role,
        "league_coefficients": {"source": coef_cfg.get("source"), "default": default, "used": coefs},
        "pool_size": int(len(pool)),
        "pool_by_league": pool["league"].value_counts().to_dict(),
        "candidates": n_cand,
        "candidates_without_score": int(ranked["score_raw"].isna().sum()),
        "excluded_scouting": int((excluded["estado"] == "excluido_scouting").sum()),
        "teammates": excluded.loc[excluded["estado"] == "companero", "name"].tolist(),
        "watchlist": excluded.loc[excluded["estado"] == "seguimiento", "name"].tolist(),
        "controls": controls,
        "warnings": warnings,
    }
    (reports_dir / f"score_{role['name']}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    # 5) Resumen
    print(f"Rol: {role['label']} | búsqueda: {search['name']} | coeficientes: {coef_cfg.get('source')}")
    print(f"Normalización: {'por liga (cada central contra los de su liga)' if normalize == 'league' else 'todo el pool junto'}")
    print(f"Pool (centrales > {role['pool']['min_minutes']} min en su competición principal): {len(pool)} jugadores")
    print("  por liga:", report["pool_by_league"])
    print(f"Candidatos: {n_cand} | sin score: {report['candidates_without_score']} | "
          f"con pocos minutos en la competición principal: {int(few.loc[others.index].sum())}")
    for w in warnings:
        print("AVISO:", w)
    show = ["rank", "name", "age", "current_team", "league", "market_value", "minutesPlayed",
            "score_adjusted", "score_raw", "score_weight_coverage"]
    if "rank_global" in ranked:
        show.append("rank_global")
    print(f"Top 25 por liga (candidatos): {ranked[ranked['rank'] <= 25]['league'].value_counts().to_dict()}")
    k = int(role["output"].get("print_top", 25))
    with pd.option_context("display.width", 250, "display.max_colwidth", 40):
        print(f"\nTop {k} (+ referencia):")
        print(ranked[show].head(k + 1).to_string(index=False))
    scout_out = excluded[excluded["estado"] == "excluido_scouting"]
    if len(scout_out):
        with pd.option_context("display.width", 250, "display.max_colwidth", 70):
            print(f"\nExcluidos de scouting ({len(scout_out)}; fuera del ranking, en el CSV de gráficos). "
                  f"Los que estarían en el top {k}:")
            top_ex = scout_out[scout_out["rank_equivalente"].notna() & (scout_out["rank_equivalente"] <= k)]
            print(top_ex.sort_values("rank_equivalente")[["rank_equivalente", "name", "current_team", "league",
                                                          "score_adjusted", "nota"]].to_string(index=False)
                  if len(top_ex) else "  (ninguno)")
    mates_out = excluded[excluded["estado"] == "companero"]
    if len(mates_out):
        with pd.option_context("display.width", 250, "display.max_colwidth", 70):
            print(f"\nCompañeros de {tm_cfg['team']} (centrales con >= {tm_cfg.get('min_minutes', 0)} min; "
                  f"comparación con la referencia, no son candidatos):")
            print(mates_out.sort_values("minutesPlayed", ascending=False)[
                ["name", "preferred_foot", "minutesPlayed", "score_adjusted", "rank_equivalente", "nota"]
            ].to_string(index=False))
    watch_out = excluded[excluded["estado"] == "seguimiento"]
    if len(watch_out):
        with pd.option_context("display.width", 250, "display.max_colwidth", 90):
            print("\nSeguimiento (fuera de la búsqueda, se muestran igual; score poco estable si hay pocos minutos):")
            print(watch_out[["name", "current_team", "league", "market_value", "minutes_total", "minutesPlayed",
                             "score_adjusted", "rank_equivalente", "nota"]].to_string(index=False))
    print("\nControles:")
    for c in controls:
        if "status" in c:
            print(f"  {c['name']}: {c['status']}")
        elif c["is_reference"]:
            print(f"  {c['name']}: referencia | score {c['score_adjusted']}")
        else:
            extra = f" | puesto sin separar por liga: {c['rank_global']}" if c.get("rank_global") else ""
            print(f"  {c['name']}: puesto {c['rank']} de {n_cand} | score {c['score_adjusted']}{extra}")
    print(f"\nCSV: {out_csv.relative_to(PROJECT_ROOT)}")
    print(f"Top {top_n}: {top_csv.relative_to(PROJECT_ROOT)}")
    print(f"Para gráficos (candidatos + {int((excluded['estado'] == 'excluido_scouting').sum())} excluidos de "
          f"scouting + {int((excluded['estado'] == 'companero').sum())} compañeros + "
          f"{len(watch_out)} en seguimiento, con nota): "
          f"{charts_csv.relative_to(PROJECT_ROOT)}")
    print(f"Reporte: {(reports_dir / f'score_{role['name']}.json').relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
