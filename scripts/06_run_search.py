"""Ejecuta una búsqueda definida en YAML contra la base maestra y exporta candidatos + descartados.

Uso:
    python scripts/06_run_search.py config/searches/candidatos_di_lollo.yaml

Salidas:
    exports/<name>.csv                  candidatos (jugador de referencia primero) con flags de revisión
    reports/descartados_<name>.csv      cada jugador excluido con TODOS sus motivos
    reports/search_<name>.json          configuración usada, cobertura de ligas y conteos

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

import pandas as pd
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DB_PATH = PROJECT_ROOT / "data" / "db" / "scouting.sqlite"
LEAGUES_PATH = PROJECT_ROOT / "config" / "leagues.yaml"
EXPORTS_DIR = PROJECT_ROOT / "exports"
REPORTS_DIR = PROJECT_ROOT / "reports"

# Columnas de sofascore_season_stats que no son métricas
STATS_META = {"stat_id", "player_id", "competition_season_id", "team_id", "extraction_id",
              "accumulation", "position_group", "player_name_reported"}
NOT_PER90 = {"minutesPlayed", "appearances", "rating"}   # + todo lo que termine en "Percentage"


def completed_years(dob, on: date):
    """Edad en años cumplidos ('YYYY-MM-DD' -> int). Sin fecha -> None (nunca 0)."""
    if not isinstance(dob, str) or len(dob) < 10:
        return None
    d = date.fromisoformat(dob[:10])
    return on.year - d.year - ((on.month, on.day) < (d.month, d.day))


def age_ok(age, cfg: dict) -> bool:
    return ("min" not in cfg or age >= cfg["min"]) and ("max" not in cfg or age <= cfg["max"])


def load_config(search_path: Path) -> tuple[dict, list[str]]:
    search = yaml.safe_load(search_path.read_text(encoding="utf-8"))
    groups = yaml.safe_load(LEAGUES_PATH.read_text(encoding="utf-8"))["groups"]
    unknown = [g for g in search["league_groups"] if g not in groups]
    if unknown:
        raise ValueError(f"Grupos de ligas no definidos en {LEAGUES_PATH.name}: {unknown}")
    leagues = list(dict.fromkeys(name for g in search["league_groups"] for name in groups[g]))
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
    search, leagues = load_config(search_path)
    name, seasons = search["name"], [str(s) for s in search["seasons"]]
    pos_cfg, nat_cfg = search["position"], search["nationality"]
    age_cfg = search.get("age")  # opcional
    mv_cfg, min_cfg = search["market_value"], search["minutes"]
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
    dob = pd.to_datetime(df["date_of_birth"], errors="coerce")
    df["age"] = ((pd.Timestamp(today) - dob).dt.days / 365.25).round(1)
    df["age_completed"] = df["date_of_birth"].map(lambda d: completed_years(d, today))
    df["wikidata_age_completed"] = df["wikidata_dob"].map(lambda d: completed_years(d, today))
    pos_lists = df["positions_detailed"].fillna("").str.split("|").map(lambda xs: [x for x in xs if x])
    df["primary_position"] = pos_lists.map(lambda xs: xs[0] if xs else None)
    wanted_pos = set(pos_cfg["any_of"])
    df["primary_is_target_position"] = pos_lists.map(lambda xs: (xs[0] in wanted_pos) if xs else None)

    # 4) Evaluación de reglas: motivos de exclusión y flags de revisión
    include_nat, exclude_nat = set(nat_cfg["include_any"]), set(nat_cfg["exclude_any"])
    ref_id = str(search["reference_player"]["sofascore_id"])

    def evaluate(r) -> tuple[list[tuple], list[tuple]]:
        """Devuelve (motivos de exclusión, flags de revisión) como listas de (código, mensaje)."""
        reasons, flags = [], []

        def missing(policy, code, msg):  # dato faltante: excluir o marcar según la configuración
            (flags if policy == "keep_flagged" else reasons).append((code, msg))

        # Posición
        group = pos_cfg.get("group_prefilter")
        if group and r["position_group"] != group:
            reasons.append(("grupo_posicion", f"grupo SofaScore {r['position_group']} != {group}"))
        elif not pos_lists[r.name]:
            missing(pos_cfg["missing"], "sin_posicion_detallada", "sin posición detallada")
        elif not (set(pos_lists[r.name]) & wanted_pos):
            reasons.append(("posicion", f"posición {r['positions_detailed']} sin {'/'.join(sorted(wanted_pos))}"))
        # Nacionalidad
        nats = set(str(r["all_nationalities"]).split(",")) if pd.notna(r["all_nationalities"]) else set()
        if nats & exclude_nat:
            reasons.append(("nacionalidad_excluida", f"nacionalidad excluida ({','.join(sorted(nats & exclude_nat))})"))
        elif not nats:
            missing(nat_cfg["unverified"], "sin_nacionalidad", "sin nacionalidad")
        elif not nats & include_nat:
            reasons.append(("nacionalidad_fuera", f"nacionalidad {','.join(sorted(nats))} fuera de la lista"))
        if nats and r["nationality_verification"] != "multi_source":
            missing(nat_cfg["unverified"], "nacionalidad_no_verificada",
                    f"nacionalidad no verificada ({r['nationality_verification']})")
        # Edad (bloque opcional)
        if age_cfg:
            a, wa = r["age_completed"], r["wikidata_age_completed"]
            if pd.isna(a):
                missing(age_cfg.get("missing", "keep_flagged"), "sin_edad", "sin fecha de nacimiento")
            else:
                if not age_ok(a, age_cfg):
                    reasons.append(("edad", f"edad {int(a)} fuera de rango {age_cfg.get('min', '-')}-{age_cfg.get('max', '-')}"))
                if pd.notna(wa) and age_ok(a, age_cfg) != age_ok(wa, age_cfg):
                    flags.append(("edad_en_conflicto",
                                  f"con la fecha de Wikidata tendría {int(wa)} años y el filtro de edad cambiaría"))
        # Valor de mercado (con margen opcional: apenas por encima del máximo = flag, no exclusión)
        mv = r["market_value"]
        mv_limit = mv_cfg["max"]
        mv_soft = mv_limit * (1 + mv_cfg.get("tolerance_pct", 0) / 100)
        if pd.isna(mv):
            missing(mv_cfg["missing"], "sin_valor", "sin valor de mercado")
        elif r["market_value_currency"] != mv_cfg["currency"]:
            flags.append(("moneda", f"moneda {r['market_value_currency']} != {mv_cfg['currency']} (no comparado)"))
        elif mv > mv_soft:
            reasons.append(("valor", f"valor {mv / 1e6:.1f}M > {mv_soft / 1e6:.1f}M"))
        elif mv > mv_limit:
            flags.append(("valor_en_margen", f"valor {mv / 1e6:.1f}M supera {mv_limit / 1e6:.1f}M "
                                             f"(dentro del margen de {mv_cfg['tolerance_pct']}%)"))
        # Minutos
        if pd.isna(r["minutes_total"]):
            reasons.append(("sin_minutos", "sin minutos"))
        elif r["minutes_total"] <= min_cfg["min"]:
            reasons.append(("minutos", f"minutos {int(r['minutes_total'])} <= {min_cfg['min']}"))
        # Flags informativos
        if r["n_competitions"] > 1:
            flags.append(("varias_competiciones",
                          f"jugó en {r['n_competitions']} competiciones (métricas solo de la principal)"))
        if pd.notna(r["current_team_id"]) and pd.notna(r["team_id"]) and r["current_team_id"] != r["team_id"]:
            flags.append(("club_actual_distinto", f"club actual distinto: {r['current_team']}"))
        if pd.notna(r["date_of_birth"]) and pd.notna(r["wikidata_dob"]) and r["date_of_birth"] != r["wikidata_dob"]:
            flags.append(("conflicto_nacimiento", f"fecha de nacimiento en conflicto (Wikidata {r['wikidata_dob']})"))
        return reasons, flags

    results = df.apply(evaluate, axis=1)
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

    front = ["is_reference", "review_flags", "name", "age", "age_completed", "date_of_birth", "height_cm", "preferred_foot",
             "positions_detailed", "primary_position", "primary_is_target_position",
             "all_nationalities", "sofascore_country", "wikidata_citizenships", "nationality_verification",
             "market_value", "market_value_currency", "market_value_kind", "contract_until",
             "current_team", "league", "stats_team", "competitions_all", "stats_teams_all",
             "minutes_total", "n_competitions", "stats_scope", "position_group"]
    ident = ["player_id", "sofascore_id", "wikidata_id", "transfermarkt_id"]
    trace = ["season_label", "stats_extracted_at_utc", "profile_observed_at_utc", "wikidata_dob"]
    p90 = [c for c in df.columns if c.endswith("_p90")]
    out_cols = front + metric_cols + p90 + ident + trace

    selected = df[df["exclusion_reasons"].isna() | df["is_reference"]].copy()
    selected = selected.sort_values(["is_reference", "minutes_total"], ascending=[False, False])
    discarded = df[df["exclusion_reasons"].notna() & ~df["is_reference"]].sort_values("minutes_total", ascending=False)

    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_csv = EXPORTS_DIR / f"{name}.csv"
    selected[out_cols + ["exclusion_reasons"]].to_csv(out_csv, index=False, encoding="utf-8-sig")
    disc_csv = REPORTS_DIR / f"descartados_{name}.csv"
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
        "exclusion_reason_counts": reason_counts,
        "review_flag_counts": flag_counts,
    }
    (REPORTS_DIR / f"search_{name}.json").write_text(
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
    print("Flags de revisión en seleccionados:", flag_counts)
    show = ["name", "age", "positions_detailed", "all_nationalities", "market_value", "current_team",
            "minutes_total", "review_flags"]
    with pd.option_context("display.max_colwidth", 60, "display.width", 250):
        print("\nSeleccionados:")
        print(selected[show].to_string(index=False))
    print(f"\nCSV: {out_csv.relative_to(PROJECT_ROOT)}")
    print(f"Descartados: {disc_csv.relative_to(PROJECT_ROOT)}")
    print(f"Reporte: reports/search_{name}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
