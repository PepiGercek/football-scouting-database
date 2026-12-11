"""Cruza estadísticas de liga (script 01) con fichas de jugador (script 02) de SofaScore y exporta un CSV.

Todavía SIN filtros de scouting (minutos, valor, nacionalidad, posición fina): eso irá en un paso
posterior, configurable desde config/. Este script solo une, ordena y reporta la calidad del cruce.

Uso:
    python scripts/03_build_pilot_csv.py --season "2026" --position-group Defenders --league "Argentina Liga Profesional" --league "Brasileirão Série A" --output defensores_arg_bra_2026_piloto

Salidas:
    exports/<output>.csv                (UTF-8 con BOM, para que Excel muestre bien las tildes)
    reports/join_<output>.json          (sin ficha, fichas sin estadísticas, IDs en varias ligas, faltantes)
"""

import argparse
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "sofascore"
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed" / "sofascore"
EXPORTS_DIR = PROJECT_ROOT / "exports"
REPORTS_DIR = PROJECT_ROOT / "reports"
POSITION_GROUPS = ["Goalkeepers", "Defenders", "Midfielders", "Forwards"]

# Columnas de identidad/contexto/perfil, en este orden. El resto (métricas) va después.
FRONT_COLUMNS = [
    "sofascore_player_id", "profile_name", "stats_player_name",
    "league", "season", "sofascore_tournament_id", "sofascore_season_id",
    "position_group", "positions_detailed",
    "date_of_birth", "age_at_profile", "height_cm", "preferred_foot",
    "country_alpha3", "country_name",
    "market_value", "market_value_currency", "market_value_source", "contract_until",
    "current_team", "current_team_id", "stats_team", "stats_team_id", "changed_team",
    "minutesPlayed", "appearances",
]
TAIL_COLUMNS = ["stats_source", "stats_extracted_at_utc", "profile_source", "profile_extracted_at_utc"]


def slugify(text: str) -> str:
    """'Brasileirão Série A' -> 'brasileirao_serie_a'  (TODO: mover a src/scouting cuando haya módulo común)"""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "_", ascii_text.lower()).strip("_")


def load_league(league: str, season: str, group: str) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Devuelve (estadísticas del grupo, fichas, metadatos de las estadísticas) para una liga."""
    folder = RAW_DIR / slugify(league) / slugify(season)
    stats_files = sorted(folder.glob("*_players_total.csv"))
    if not stats_files:
        raise FileNotFoundError(f"Sin estadísticas en {folder}. Ejecutá scripts/01_test_sofascore.py")
    stats_path = stats_files[-1]
    meta = json.loads(stats_path.with_suffix(".meta.json").read_text(encoding="utf-8"))

    stats = pd.read_csv(stats_path)
    if "position_group" not in stats.columns:
        raise ValueError(f"{stats_path.name} no tiene position_group. Volvé a ejecutar scripts/01_test_sofascore.py")
    stats = stats[stats["position_group"] == group].copy()

    profiles_path = PROCESSED_DIR / f"player_profiles_{slugify(league)}_{slugify(season)}_{group.lower()}.csv"
    if not profiles_path.exists():
        raise FileNotFoundError(f"Sin fichas: {profiles_path}. Ejecutá scripts/02_sofascore_player_profiles.py")
    profiles = pd.read_csv(profiles_path)

    stats = stats.rename(columns={
        "id": "sofascore_player_id", "player": "stats_player_name",
        "team": "stats_team", "team_id": "stats_team_id",
    })
    stats["league"] = league
    stats["season"] = season
    stats["sofascore_tournament_id"] = meta.get("sofascore_tournament_id")
    stats["sofascore_season_id"] = meta.get("sofascore_season_id")
    stats["stats_source"] = "sofascore"
    stats["stats_extracted_at_utc"] = meta.get("extracted_at_utc")

    profiles = profiles.rename(columns={
        "name": "profile_name", "team_name": "current_team", "team_id": "current_team_id",
    }).drop(columns=["slug", "position"], errors="ignore")
    profiles["profile_source"] = "sofascore"

    info = {"league": league, "stats_file": stats_path.name, "profiles_file": profiles_path.name}
    return stats, profiles, info


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--league", action="append", required=True, help="Repetible: una vez por liga")
    parser.add_argument("--season", required=True)
    parser.add_argument("--position-group", choices=POSITION_GROUPS, default="Defenders")
    parser.add_argument("--output", required=True, help="Nombre del CSV de salida, sin extensión")
    args = parser.parse_args()

    frames, inputs = [], []
    stats_without_profile, profiles_without_stats = [], []
    for league in args.league:
        stats, profiles, info = load_league(league, args.season, args.position_group)
        inputs.append(info)
        merged = stats.merge(profiles, on="sofascore_player_id", how="outer", indicator=True)
        stats_without_profile += [
            {"league": league, "sofascore_player_id": int(r.sofascore_player_id), "name": r.stats_player_name}
            for r in merged[merged["_merge"] == "left_only"].itertuples()
        ]
        profiles_without_stats += [
            {"league": league, "sofascore_player_id": int(r.sofascore_player_id), "name": r.profile_name}
            for r in merged[merged["_merge"] == "right_only"].itertuples()
        ]
        # Se exportan solo los jugadores con estadísticas (con o sin ficha)
        frames.append(merged[merged["_merge"] != "right_only"].drop(columns="_merge"))

    df = pd.concat(frames, ignore_index=True)

    # Columnas derivadas
    dob = pd.to_datetime(df["date_of_birth"], errors="coerce")
    profile_date = pd.to_datetime(df["profile_extracted_at_utc"], errors="coerce", utc=True).dt.tz_localize(None)
    df["age_at_profile"] = ((profile_date - dob).dt.days / 365.25).round(1)
    # changed_team: True/False solo si ambos IDs existen; si falta alguno queda vacío (desconocido, no False)
    both = df["stats_team_id"].notna() & df["current_team_id"].notna()
    df["changed_team"] = pd.Series(pd.NA, index=df.index, dtype="boolean")
    df.loc[both, "changed_team"] = df.loc[both, "stats_team_id"] != df.loc[both, "current_team_id"]

    # Orden de columnas: identidad/perfil, métricas, trazabilidad
    front = [c for c in FRONT_COLUMNS if c in df.columns]
    tail = [c for c in TAIL_COLUMNS if c in df.columns]
    metrics = [c for c in df.columns if c not in front and c not in tail]
    df = df[front + metrics + tail].sort_values(["league", "minutesPlayed"], ascending=[True, False])

    # Jugadores con estadísticas en más de una liga del export (ej. transferidos ARG -> BRA en el año)
    multi = df.groupby("sofascore_player_id")["league"].nunique()
    multi_ids = multi[multi > 1].index
    multi_league = (
        df[df["sofascore_player_id"].isin(multi_ids)]
        [["sofascore_player_id", "profile_name", "league", "stats_team", "minutesPlayed"]]
        .to_dict(orient="records")
    )

    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_csv = EXPORTS_DIR / f"{args.output}.csv"
    df.to_csv(out_csv, index=False, encoding="utf-8-sig")

    missing = df.isna().sum()
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "season": args.season,
        "position_group": args.position_group,
        "inputs": inputs,
        "rows_exported": int(len(df)),
        "rows_by_league": df["league"].value_counts().to_dict(),
        "stats_without_profile": stats_without_profile,
        "profiles_without_stats": profiles_without_stats,
        "players_in_more_than_one_league": multi_league,
        "changed_team_counts": df["changed_team"].value_counts(dropna=False).rename(str).to_dict(),
        "missing_values_by_column": {k: int(v) for k, v in missing.items() if v > 0},
    }
    report_path = REPORTS_DIR / f"join_{args.output}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print(f"Filas exportadas: {len(df)}  {report['rows_by_league']}")
    print(f"Estadísticas sin ficha: {len(stats_without_profile)} | Fichas sin estadísticas: {len(profiles_without_stats)}")
    print(f"Jugadores en más de una liga: {len(multi_ids)}")
    print(f"Cambiaron de club (estadísticas vs. ficha): {report['changed_team_counts']}")
    print(f"Columnas: {df.shape[1]}")
    print(f"\nCSV: {out_csv.relative_to(PROJECT_ROOT)}")
    print(f"Reporte: {report_path.relative_to(PROJECT_ROOT)}")
    print("\nFaltantes por columna:", report["missing_values_by_column"] or "ninguno")
    return 0


if __name__ == "__main__":
    sys.exit(main())
