"""Prueba de recolección: estadísticas de jugadores de una liga desde SofaScore (vía LanusStats).

Uso:
    # 1) Ver temporadas disponibles para una liga (no descarga nada)
    python scripts/01_test_sofascore.py --league "Argentina Liga Profesional"

    # 2) Descargar una temporada y guardarla en data/raw/sofascore/
    python scripts/01_test_sofascore.py --league "Argentina Liga Profesional" --season "2026"

Descarga un grupo de posición por vez (Goalkeepers, Defenders, Midfielders, Forwards) y agrega
la columna `position_group`. Luego hace una descarga sin filtro de posición para validar que
ningún jugador falte ni aparezca en dos grupos.

Salida (por cada descarga):
    data/raw/sofascore/<liga>/<temporada>/<timestamp>_players_<accumulation>.csv
    data/raw/sofascore/<liga>/<temporada>/<timestamp>_players_<accumulation>.meta.json
"""

import argparse
import json
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

import pandas as pd
import LanusStats as ls

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "sofascore"
PAGE = "Sofascore"  # nombre de la página tal como lo devuelve ls.get_available_pages()
POSITION_GROUPS = ["Goalkeepers", "Defenders", "Midfielders", "Forwards"]


def slugify(text: str) -> str:
    """'Brasileirão Série A' -> 'brasileirao_serie_a'"""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "_", ascii_text.lower()).strip("_")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--league", required=True, help="Nombre exacto de la liga según LanusStats")
    parser.add_argument("--season", help="Temporada. Si se omite, solo lista las disponibles.")
    parser.add_argument("--accumulation", default="total", help="Tipo de acumulación de SofaScore (default: total)")
    args = parser.parse_args()

    # 1) Validar liga contra lo que la librería dice soportar
    leagues = ls.get_available_leagues(PAGE)
    if args.league not in leagues:
        print(f"Liga no disponible en LanusStats para {PAGE}: {args.league!r}")
        print("Ligas disponibles:", *leagues, sep="\n  ")
        return 1

    # 2) Temporadas disponibles
    # LanusStats devuelve {'id': <id torneo SofaScore>, 'seasons': {'2026': <id temporada>, ...}}
    info = ls.get_available_season_for_leagues(PAGE, args.league)
    tournament_id = info.get("id")
    seasons = info["seasons"]
    if args.season is None:
        print(f"Temporadas disponibles para {args.league!r} (torneo SofaScore id={tournament_id}):")
        print(*(f"{name} -> {sid}" for name, sid in seasons.items()), sep="\n  ")
        return 0
    if args.season not in seasons:
        print(f"Temporada {args.season!r} no disponible. Opciones: {list(seasons)}")
        return 1

    # 3) Descarga: un grupo de posición por vez + una descarga total para validar
    print(f"Descargando {args.league} {args.season} (accumulation={args.accumulation})...")
    sofa = ls.SofaScore()
    started = time.perf_counter()
    try:
        parts = []
        for group in POSITION_GROUPS:
            print(f"  - {group}")
            part = sofa.scrape_league_stats(
                league=args.league,
                season=args.season,
                accumulation=args.accumulation,
                selected_positions=[group],
            )
            part["position_group"] = group
            parts.append(part)
        print("  - (sin filtro, para validación)")
        df_total = sofa.scrape_league_stats(
            league=args.league,
            season=args.season,
            accumulation=args.accumulation,
        )
    finally:
        sofa.close()
    elapsed = round(time.perf_counter() - started, 1)
    df = pd.concat(parts, ignore_index=True)

    # 4) Validación de grupos de posición
    ids_groups = set(df["id"])
    ids_total = set(df_total["id"])
    dup_ids = sorted(df.loc[df["id"].duplicated(keep=False), "id"].unique())
    missing = sorted(ids_total - ids_groups)  # en el total pero en ningún grupo
    extra = sorted(ids_groups - ids_total)  # en algún grupo pero no en el total
    validation = {
        "rows_by_group": df["position_group"].value_counts().to_dict(),
        "rows_groups": int(len(df)),
        "rows_total_unfiltered": int(len(df_total)),
        "ids_in_more_than_one_group": [int(i) for i in dup_ids],
        "ids_missing_from_groups": [int(i) for i in missing],
        "ids_only_in_groups": [int(i) for i in extra],
    }

    # 5) Guardar datos tal como los devuelve la librería (+ position_group) y metadatos
    extracted_at = datetime.now(timezone.utc)
    out_dir = RAW_DIR / slugify(args.league) / slugify(args.season)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{extracted_at.strftime('%Y%m%dT%H%M%SZ')}_players_{args.accumulation}"
    csv_path = out_dir / f"{stem}.csv"
    meta_path = out_dir / f"{stem}.meta.json"

    df.to_csv(csv_path, index=False, encoding="utf-8")

    meta = {
        "source": "sofascore",
        "collector": "LanusStats",
        "collector_version": version("lanusstats"),
        "method": "SofaScore.scrape_league_stats (una llamada por grupo de posición)",
        "league": args.league,
        "season": args.season,
        "sofascore_tournament_id": tournament_id,
        "sofascore_season_id": seasons[args.season],
        "accumulation": args.accumulation,
        "extracted_at_utc": extracted_at.isoformat(),
        "elapsed_seconds": elapsed,
        "rows": int(len(df)),
        "columns": list(map(str, df.columns)),
        "position_validation": validation,
        "file": csv_path.name,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # 6) Resumen para inspección
    print(f"\nOK en {elapsed}s -> {len(df)} filas, {df.shape[1]} columnas")
    print(f"Guardado: {csv_path.relative_to(PROJECT_ROOT)}")
    print(f"Metadatos: {meta_path.relative_to(PROJECT_ROOT)}")
    print("\nValidación de grupos de posición:")
    print(json.dumps(validation, indent=2))
    nulls = df.isna().sum()
    nulls = nulls[nulls > 0]
    print("\nColumnas con faltantes (NaN):", "ninguna" if nulls.empty else "")
    if not nulls.empty:
        print(nulls.to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
