"""Ejecuta una búsqueda definida en YAML contra la base maestra y exporta candidatos + descartados.

Uso:
    python scripts/06_run_search.py config/projects/di_lollo/busqueda.yaml

Salidas (en exports/<proyecto>/ y reports/<proyecto>/ si el YAML está en config/projects/<proyecto>/):
    exports/<name>.csv                  candidatos (jugador de referencia primero) con flags de revisión
    reports/descartados_<name>.csv      cada jugador excluido con TODOS sus motivos
    reports/search_<name>.json          configuración usada, cobertura de ligas y conteos
    exports/<name>_excluidos_scouting.csv  excluidos SOLO por criterio de scouting (pie, descarte manual):
                                        fuera del ranking, pero con todas sus métricas para los gráficos
    exports/<name>_seguimiento.csv      jugadores de `manual_watchlist` que la búsqueda descartó (ej. por
                                        minutos): fuera del ranking, con métricas y motivo para los gráficos

Reglas:
    - Un dato faltante nunca se trata como 0: según la configuración, el jugador se excluye
      o se mantiene con un flag para revisión manual.
    - Jugadores con minutos en varias competiciones: los minutos del filtro se suman; las
      métricas del CSV son las de la competición donde más minutos jugó (stats_scope lo indica),
      porque los porcentajes no se pueden sumar entre competiciones.
"""

import json
import sqlite3
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
from scouting.projects import output_dirs  # noqa: E402
from scouting.rules import (SCOUTING_CODES, completed_years, evaluate_player, find_by_sofascore_id,
                            parse_positions)  # noqa: E402

DB_PATH = PROJECT_ROOT / "data" / "db" / "scouting.sqlite"
LEAGUES_PATH = PROJECT_ROOT / "config" / "leagues.yaml"

# Columnas de sofascore_season_stats que no son métricas
STATS_META = {"stat_id", "player_id", "competition_season_id", "team_id", "extraction_id",
              "accumulation", "position_group", "player_name_reported"}
NOT_PER90 = {"minutesPlayed", "appearances", "rating"}   # + todo lo que termine en "Percentage"


def load_config(search_path: Path) -> tuple[dict, list[str]]:
    search = yaml.safe_load(search_path.read_text(encoding="utf-8"))
    groups = yaml.safe_load(LEAGUES_PATH.read_text(encoding="utf-8"))["groups"]
    unknown = [g for g in search["league_groups"] if g not in groups]
    if unknown:
        raise ValueError(f"Grupos de ligas no definidos en {LEAGUES_PATH.name}: {unknown}")
    leagues = list(dict.fromkeys(name for g in search["league_groups"] for name in groups[g]))
    bad = [lg for lg in search.get("exclude_leagues") or [] if lg not in leagues]
    if bad:  # evita que un error de tipeo deje la exclusión sin efecto en silencio
        raise ValueError(f"exclude_leagues no pertenece a los grupos de la búsqueda: {bad}")
    return search, leagues


def coverage(con, leagues: list[str], seasons: list[str]) -> list[dict]:
    loaded = pd.read_sql(
        "SELECT c.name AS league, cs.season_label, COUNT(DISTINCT s.player_id) AS players "
        "FROM v_sofascore_stats_latest s "
        "JOIN competition_seasons cs ON cs.competition_season_id = s.competition_season_id "
        "JOIN competitions c ON c.competition_id = cs.competition_id GROUP BY 1, 2", con)
    out = []
    for lg in leagues:
        rows = loaded[loaded["league"] == lg]
        in_season = rows[rows["season_label"].isin(seasons)]
        status = "ok" if not in_season.empty else ("otra_temporada" if not rows.empty else "no_cargada")
        out.append({"league": lg, "status": status, "players": int(in_season["players"].sum()),
                    "seasons_loaded": sorted(rows["season_label"].tolist())})
    return out


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    search_path = Path(sys.argv[1])
    exports_dir, reports_dir = output_dirs(search_path, PROJECT_ROOT)
    search, leagues = load_config(search_path)
    name, seasons = search["name"], [str(s) for s in search["seasons"]]
    pos_cfg, min_cfg = search["position"], search["minutes"]
    if min_cfg.get("window", "season") != "season":
        print("Solo está implementada la ventana 'season' (last_365_days: fase 2).")
        return 1

    con = sqlite3.connect(DB_PATH)
    cov = coverage(con, leagues, seasons)

    # 1) Estadísticas de las competiciones/temporadas de la búsqueda
    marks_l = ",".join("?" for _ in leagues)
    marks_s = ",".join("?" for _ in seasons)
    stats = pd.read_sql(f"""
        SELECT s.*, c.name AS league, cs.season_label, t.name AS stats_team,
               e.extracted_at_utc AS stats_extracted_at_utc
        FROM v_sofascore_stats_latest s
        JOIN competition_seasons cs ON cs.competition_season_id = s.competition_season_id
        JOIN competitions c ON c.competition_id = cs.competition_id
        JOIN extractions e ON e.extraction_id = s.extraction_id
        LEFT JOIN teams t ON t.team_id = s.team_id
        WHERE c.name IN ({marks_l}) AND cs.season_label IN ({marks_s})
    """, con, params=leagues + seasons)

    # 2) Una fila por jugador: competición principal (más minutos) + minutos totales
    stats["_m"] = stats["minutesPlayed"].fillna(-1)
    main_rows = stats.sort_values("_m", ascending=False).drop_duplicates("player_id").drop(columns="_m")
    agg = stats.groupby("player_id").agg(
        minutes_total=("minutesPlayed", lambda x: x.sum(min_count=1)),
        n_competitions=("competition_season_id", "nunique"),
        competitions_all=("league", lambda x: " | ".join(sorted(set(x)))),
        stats_teams_all=("stats_team", lambda x: " | ".join(sorted(set(x.dropna())))),
    ).reset_index()
    df = main_rows.merge(agg, on="player_id")
    if not min_cfg.get("sum_across_competitions", True):
        df["minutes_total"] = df["minutesPlayed"]
    df["stats_scope"] = df["n_competitions"].map(lambda n: "main_competition_only" if n > 1 else "all")

    # 3) Perfil, nacionalidad, IDs
    prof = pd.read_sql("""
        SELECT lp.player_id, lp.name AS profile_name, lp.date_of_birth, lp.height_cm, lp.preferred_foot,
               lp.positions_detailed, lp.market_value, lp.market_value_currency, lp.market_value_kind,
               lp.contract_until, ct.name AS current_team, lp.current_team_id,
               lp.observed_at_utc AS profile_observed_at_utc
        FROM v_player_latest_profile lp LEFT JOIN teams ct ON ct.team_id = lp.current_team_id
        WHERE lp.source = 'sofascore'""", con)
    wd = pd.read_sql("SELECT player_id, date_of_birth AS wikidata_dob FROM v_player_latest_profile "
                     "WHERE source = 'wikidata'", con)
    nat = pd.read_sql("SELECT * FROM v_player_nationality", con)
    ids = pd.read_sql("SELECT player_id, source, GROUP_CONCAT(source_player_id, '|') AS sid "
                      "FROM player_source_ids GROUP BY 1, 2", con)
    ids = ids.pivot(index="player_id", columns="source", values="sid").add_suffix("_id").reset_index()
    for col in ["sofascore_id", "wikidata_id", "transfermarkt_id"]:
        if col not in ids:
            ids[col] = None
    con.close()

    df = (df.merge(prof, on="player_id", how="left").merge(wd, on="player_id", how="left")
            .merge(nat, on="player_id", how="left").merge(ids, on="player_id", how="left"))
    df["name"] = df["profile_name"].fillna(df["player_name_reported"])
    today = date.today()
    # Edad para los filtros: SofaScore y Wikidata por separado (las reglas deciden y marcan el respaldo)
    df["age_completed"] = df["date_of_birth"].map(lambda d: completed_years(d, today))
    df["wikidata_age_completed"] = df["wikidata_dob"].map(lambda d: completed_years(d, today))
    # Fecha mostrada: la de SofaScore; si falta, la de Wikidata, con su origen en dob_source
    df["dob_source"] = df["date_of_birth"].notna().map({True: "sofascore", False: None})
    df.loc[df["date_of_birth"].isna() & df["wikidata_dob"].notna(), "dob_source"] = "wikidata"
    df["date_of_birth"] = df["date_of_birth"].fillna(df["wikidata_dob"])
    dob = pd.to_datetime(df["date_of_birth"], errors="coerce")
    # Truncado (no redondeado): 21,97 años se muestra 21,9, coherente con los años cumplidos del filtro
    df["age"] = ((pd.Timestamp(today) - dob).dt.days / 365.25 * 10).apply(np.floor) / 10
    pos_lists = df["positions_detailed"].map(parse_positions)
    df["primary_position"] = pos_lists.map(lambda xs: xs[0] if xs else None)
    wanted_pos = set(pos_cfg["any_of"])
    df["primary_is_target_position"] = pos_lists.map(lambda xs: (xs[0] in wanted_pos) if xs else None)

    # 4) Evaluación de reglas (src/scouting/rules.py): motivos de exclusión y flags de revisión
    ref_id = str(search["reference_player"]["sofascore_id"])
    results = df.apply(lambda r: evaluate_player(r, search), axis=1)
    df["exclusion_reasons"] = results.map(lambda x: "; ".join(m for _, m in x[0]) or None)
    df["review_flags"] = results.map(lambda x: "; ".join(m for _, m in x[1]) or None)
    df["_reason_codes"] = results.map(lambda x: [c for c, _ in x[0]])
    df["_flag_codes"] = results.map(lambda x: [c for c, _ in x[1]])
    df["is_reference"] = df["sofascore_id"] == ref_id
    if not df["is_reference"].any():
        print(f"AVISO: el jugador de referencia (SofaScore {ref_id}) no está en las ligas/temporadas de la búsqueda")

    # 5) Métricas por 90' (sobre los minutos de la competición principal, coherente con sus métricas)
    metric_cols = [c for c in main_rows.columns if c not in STATS_META
                   and c not in {"league", "season_label", "stats_team", "stats_extracted_at_utc"}]
    if search.get("output", {}).get("per90"):
        mins = df["minutesPlayed"].where(df["minutesPlayed"] > 0)
        for c in metric_cols:
            if c not in NOT_PER90 and not c.endswith("Percentage"):
                df[f"{c}_p90"] = (df[c] / mins * 90).round(3)

    front = ["is_reference", "review_flags", "name", "age", "age_completed", "date_of_birth", "dob_source", "height_cm", "preferred_foot",
             "positions_detailed", "primary_position", "primary_is_target_position",
             "all_nationalities", "sofascore_country", "wikidata_citizenships", "nationality_verification",
             "market_value", "market_value_currency", "market_value_kind", "contract_until",
             "current_team", "league", "stats_team", "competitions_all", "stats_teams_all",
             "minutes_total", "n_competitions", "stats_scope", "position_group"]
    ident = ["player_id", "sofascore_id", "wikidata_id", "transfermarkt_id"]
    trace = ["season_label", "stats_extracted_at_utc", "profile_observed_at_utc", "wikidata_dob"]
    p90 = [c for c in df.columns if c.endswith("_p90")]
    out_cols = front + metric_cols + p90 + ident + trace

    # Descartes manuales cuyo ID no aparece en el universo (error de tipeo o jugador fuera de las ligas)
    all_ids = {i for v in df["sofascore_id"].dropna() for i in str(v).split("|")}
    unknown_manual = [m for m in search.get("manual_exclusions") or [] if str(m["sofascore_id"]) not in all_ids]
    for m in unknown_manual:
        print(f"AVISO: descarte manual sin efecto, ID {m['sofascore_id']} ({m.get('name')}) no está en el universo")
    watch_cfg = search.get("manual_watchlist") or []
    unknown_watch = [w for w in watch_cfg if str(w["sofascore_id"]) not in all_ids]
    for w in unknown_watch:
        print(f"AVISO: seguimiento sin efecto, ID {w['sofascore_id']} ({w.get('name')}) no está en el universo")

    selected = df[df["exclusion_reasons"].isna() | df["is_reference"]].copy()
    selected = selected.sort_values(["is_reference", "minutes_total"], ascending=[False, False])
    discarded = df[df["exclusion_reasons"].notna() & ~df["is_reference"]].sort_values("minutes_total", ascending=False)
    only_scouting = discarded["_reason_codes"].map(lambda cs: bool(cs) and set(cs) <= SCOUTING_CODES)
    scouting_excl = discarded[only_scouting]
    # Seguimiento: descartados por la búsqueda que el analista quiere ver igual (no los de scouting,
    # que ya van en su propio CSV). Si un jugador en seguimiento es candidato, ya está en el CSV principal.
    in_watch = df["sofascore_id"].map(lambda sid: find_by_sofascore_id(sid, watch_cfg) is not None)
    watch = discarded[in_watch.loc[discarded.index] & ~only_scouting]
    watch_selected = selected.loc[in_watch.loc[selected.index], "name"].tolist()

    exports_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)
    out_csv = exports_dir / f"{name}.csv"
    selected[out_cols + ["exclusion_reasons"]].to_csv(out_csv, index=False, encoding="utf-8-sig")
    scout_csv = exports_dir / f"{name}_excluidos_scouting.csv"
    scouting_excl[out_cols + ["exclusion_reasons"]].to_csv(scout_csv, index=False, encoding="utf-8-sig")
    watch_csv = exports_dir / f"{name}_seguimiento.csv"
    watch[out_cols + ["exclusion_reasons"]].to_csv(watch_csv, index=False, encoding="utf-8-sig")
    disc_csv = reports_dir / f"descartados_{name}.csv"
    discarded[["name", "league", "stats_team", "position_group", "positions_detailed", "all_nationalities",
               "market_value", "minutes_total", "exclusion_reasons", "review_flags"] + ident].to_csv(
        disc_csv, index=False, encoding="utf-8-sig")

    reason_counts = discarded["_reason_codes"].explode().value_counts().to_dict()
    flag_counts = selected["_flag_codes"].explode().dropna().value_counts().to_dict()
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "search_file": search_path.as_posix(),
        "search": search,
        "coverage": cov,
        "pool": int(len(df)),
        "selected_including_reference": int(len(selected)),
        "selected_with_flags": int(selected["review_flags"].notna().sum()),
        "discarded": int(len(discarded)),
        "excluded_scouting_only": int(len(scouting_excl)),
        "manual_exclusions_without_effect": unknown_manual,
        "watchlist_exported": watch["name"].tolist(),
        "watchlist_already_selected": watch_selected,
        "watchlist_without_effect": unknown_watch,
        "exclusion_reason_counts": reason_counts,
        "review_flag_counts": flag_counts,
    }
    (reports_dir / f"search_{name}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    # 6) Resumen
    ok = [c["league"] for c in cov if c["status"] == "ok"]
    missing = [c["league"] for c in cov if c["status"] != "ok"]
    print(f"Búsqueda: {name} | temporadas {seasons}")
    print(f"Cobertura: {len(ok)}/{len(cov)} ligas cargadas -> {ok}")
    print(f"  Sin datos ({len(missing)}): RESULTADO PARCIAL")
    print(f"\nUniverso: {len(df)} jugadores | Seleccionados: {len(selected) - int(selected['is_reference'].any())} "
          f"(+ referencia) | Con flags de revisión: {report['selected_with_flags']} | Descartados: {len(discarded)}")
    print("Motivos de exclusión (un jugador puede tener varios):", reason_counts)
    print(f"Excluidos SOLO por criterio de scouting (pie / descarte manual): {len(scouting_excl)} "
          f"-> fuera del ranking, conservados para gráficos")
    print("Flags de revisión en seleccionados:", flag_counts)
    candidates = selected[~selected["is_reference"]]
    print("Seleccionados por liga principal:", candidates["league"].value_counts().to_dict())
    show = ["name", "age", "positions_detailed", "all_nationalities", "market_value", "current_team",
            "league", "minutes_total", "review_flags"]
    top = int(search.get("output", {}).get("print_top", 25))
    with pd.option_context("display.max_colwidth", 60, "display.width", 250):
        print(f"\nSeleccionados (primeros {top} de {len(candidates)} + referencia; lista completa en el CSV):")
        print(selected[show].head(top + 1).to_string(index=False))
    print(f"\nCSV: {out_csv.relative_to(PROJECT_ROOT)}")
    print(f"Excluidos de scouting: {scout_csv.relative_to(PROJECT_ROOT)}")
    if watch_cfg:
        print(f"Seguimiento ({len(watch)} fuera de la búsqueda: {watch['name'].tolist()}; "
              f"ya candidatos: {watch_selected}): {watch_csv.relative_to(PROJECT_ROOT)}")
    print(f"Descartados: {disc_csv.relative_to(PROJECT_ROOT)}")
    print(f"Reporte: {(reports_dir / f'search_{name}.json').relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
