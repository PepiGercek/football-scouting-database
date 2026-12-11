"""Recolector propio de estadísticas de liga de SofaScore (reemplaza a scripts/01_test_sofascore.py).

Diferencias con el script 01:
  - Las temporadas se piden a SofaScore (api/v1/unique-tournament/<id>/seasons), no a la lista fija
    de LanusStats (desactualizada). Se descargan las N más recientes según config/sofascore_tournaments.yaml.
  - Llama directamente al endpoint de estadísticas (el mismo que usa LanusStats, mismos campos) y guarda
    las respuestas JSON originales de cada página, además del CSV.
  - Procesa una liga o un grupo de config/leagues.yaml. Si una liga falla, se registra y sigue.

Salida (mismo formato que el script 01, compatible con los scripts 02-06):
    data/raw/sofascore/<liga>/<temporada>/<timestamp>_players_total.csv
    data/raw/sofascore/<liga>/<temporada>/<timestamp>_players_total.meta.json
    data/raw/sofascore/<liga>/<temporada>/<timestamp>_pages/*.json         (respuestas originales)
    reports/sofascore_collect_<timestamp>.json                              (resumen: ok / fallos / salteadas)

Uso:
    python scripts/07_sofascore_collect.py --league "Premier League"
    python scripts/07_sofascore_collect.py --group conmebol_primera
    python scripts/07_sofascore_collect.py --league "Premier League" --list-seasons     (no descarga)
"""

import argparse
import json
import random
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

import pandas as pd
import yaml
import LanusStats as ls

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "sofascore"
REPORTS_DIR = PROJECT_ROOT / "reports"
LEAGUES_PATH = PROJECT_ROOT / "config" / "leagues.yaml"
TOURNAMENTS_PATH = PROJECT_ROOT / "config" / "sofascore_tournaments.yaml"
POSITION_GROUPS = {"Goalkeepers": "G", "Defenders": "D", "Midfielders": "M", "Forwards": "F"}
MAX_PAGES = 50  # 100 jugadores por página


def slugify(text: str) -> str:
    """'Brasileirão Série A' -> 'brasileirao_serie_a'  (TODO: mover a src/scouting cuando haya módulo común)"""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "_", ascii_text.lower()).strip("_")


def pause():
    time.sleep(random.uniform(1.5, 2.5))


def tournament_id(league: str, cfg: dict):
    """ID del torneo: el de la configuración o, si no hay, el de LanusStats. None si no se conoce."""
    if cfg.get("sofascore_tournament_id"):
        return int(cfg["sofascore_tournament_id"]), "config"
    if league in ls.get_available_leagues("Sofascore"):
        return int(ls.get_available_season_for_leagues("Sofascore", league)["id"]), "lanusstats"
    return None, None


def fetch_stats(sofa, tid: int, sid: int, positions: str, fields: list[str], accumulation: str,
                pages_dir: Path, tag: str) -> pd.DataFrame:
    """Descarga todas las páginas del endpoint de estadísticas y guarda cada respuesta original."""
    rows, offset = [], 0
    for _ in range(MAX_PAGES):
        path = (f"api/v1/unique-tournament/{tid}/season/{sid}/statistics?limit=100&order=-rating"
                f"&offset={offset}&accumulation={accumulation}&fields={'%2C'.join(fields)}"
                f"&filters=position.in.{positions}")
        data = sofa.sofascore_request(path)
        (pages_dir / f"{tag}_offset{offset:05d}.json").write_text(
            json.dumps({"_meta": {"endpoint": path, "extracted_at_utc": datetime.now(timezone.utc).isoformat()},
                        "response": data}, ensure_ascii=False), encoding="utf-8")
        if not isinstance(data, dict) or "results" not in data:
            raise ValueError(f"respuesta sin 'results': {str(data)[:200]}")
        for res in data["results"]:
            player, team = res.get("player") or {}, res.get("team") or {}
            row = {k: v for k, v in res.items() if k not in ("player", "team")}
            row.update({"player": player.get("name"), "team": team.get("name"),
                        "id": player.get("id"), "team_id": team.get("id")})
            rows.append(row)
        pause()
        if data.get("page") is None or data.get("page") >= data.get("pages", 0):
            break
        offset += 100
    else:
        raise RuntimeError(f"se alcanzó el máximo de {MAX_PAGES} páginas: posible bucle")
    return pd.DataFrame(rows)


def collect_season(sofa, league: str, tid: int, season: dict, fields: list[str], accumulation: str) -> dict:
    label = str(season.get("year") or season["name"])
    extracted_at = datetime.now(timezone.utc)
    stamp = extracted_at.strftime("%Y%m%dT%H%M%SZ")
    out_dir = RAW_DIR / slugify(league) / slugify(label)
    pages_dir = out_dir / f"{stamp}_pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    parts = []
    for group, code in POSITION_GROUPS.items():
        part = fetch_stats(sofa, tid, season["id"], code, fields, accumulation, pages_dir, group.lower())
        part["position_group"] = group
        parts.append(part)
    total = fetch_stats(sofa, tid, season["id"], "~".join(POSITION_GROUPS.values()), fields, accumulation,
                        pages_dir, "all")
    df = pd.concat(parts, ignore_index=True)
    elapsed = round(time.perf_counter() - started, 1)

    ids_groups, ids_total = set(df["id"]), set(total["id"]) if not total.empty else set()
    validation = {
        "rows_by_group": df["position_group"].value_counts().to_dict(),
        "rows_groups": int(len(df)),
        "rows_total_unfiltered": int(len(total)),
        "ids_in_more_than_one_group": sorted(int(i) for i in df.loc[df["id"].duplicated(keep=False), "id"].unique()),
        "ids_missing_from_groups": sorted(int(i) for i in ids_total - ids_groups),
        "ids_only_in_groups": sorted(int(i) for i in ids_groups - ids_total),
    }

    csv_path = out_dir / f"{stamp}_players_{accumulation}.csv"
    df.to_csv(csv_path, index=False, encoding="utf-8")
    meta = {
        "source": "sofascore",
        "collector": "scripts/07_sofascore_collect.py (LanusStats.SofaScore.sofascore_request)",
        "collector_version": version("lanusstats"),
        "method": "api/v1/unique-tournament/{tid}/season/{sid}/statistics (una llamada por grupo de posición)",
        "league": league,
        "season": label,
        "season_name": season.get("name"),
        "sofascore_tournament_id": tid,
        "sofascore_season_id": season["id"],
        "accumulation": accumulation,
        "extracted_at_utc": extracted_at.isoformat(),
        "elapsed_seconds": elapsed,
        "rows": int(len(df)),
        "columns": list(map(str, df.columns)),
        "position_validation": validation,
        "raw_pages_dir": pages_dir.name,
        "file": csv_path.name,
    }
    csv_path.with_suffix(".meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    problems = validation["ids_in_more_than_one_group"] or validation["ids_missing_from_groups"] \
        or validation["ids_only_in_groups"]
    return {"league": league, "season": label, "season_name": season.get("name"), "season_id": season["id"],
            "status": "ok" if not problems else "ok_con_alertas_de_validacion", "rows": int(len(df)),
            "elapsed_seconds": elapsed, "file": csv_path.relative_to(PROJECT_ROOT).as_posix()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--league", action="append", help="Repetible")
    target.add_argument("--group", help="Grupo de config/leagues.yaml")
    parser.add_argument("--list-seasons", action="store_true", help="Solo listar temporadas (no descarga)")
    parser.add_argument("--accumulation", default="total")
    args = parser.parse_args()

    groups = yaml.safe_load(LEAGUES_PATH.read_text(encoding="utf-8"))["groups"]
    tcfg = yaml.safe_load(TOURNAMENTS_PATH.read_text(encoding="utf-8"))
    defaults, tournaments = tcfg.get("defaults", {}), tcfg.get("tournaments", {})
    if args.group and args.group not in groups:
        print(f"Grupo desconocido: {args.group}. Opciones: {list(groups)}")
        return 1
    leagues = args.league or groups[args.group]

    sofa = ls.SofaScore()
    fields = list(sofa.league_stats_fields)  # mismos campos que LanusStats -> mismas columnas
    results = []
    try:
        for league in leagues:
            if league not in tournaments:
                results.append({"league": league, "status": "sin_configuracion"})
                print(f"- {league}: sin configuración en {TOURNAMENTS_PATH.name} (salteada)")
                continue
            cfg = {**defaults, **(tournaments[league] or {})}
            if cfg.get("enabled") is False:
                results.append({"league": league, "status": "deshabilitada", "note": cfg.get("note")})
                print(f"- {league}: deshabilitada ({cfg.get('note')})")
                continue
            tid, tid_source = tournament_id(league, cfg)
            if tid is None:
                results.append({"league": league, "status": "sin_id_de_torneo"})
                print(f"- {league}: sin ID de torneo (salteada)")
                continue
            try:
                seasons = sofa.sofascore_request(f"api/v1/unique-tournament/{tid}/seasons")["seasons"]
                pause()
                chosen = seasons[: int(cfg["seasons_to_collect"])]  # SofaScore las devuelve de la más nueva a la más vieja
                print(f"- {league} (torneo {tid}, ID desde {tid_source}): "
                      f"{[(s.get('name'), s.get('year'), s['id']) for s in chosen]}")
                if args.list_seasons:
                    results.append({"league": league, "status": "listada",
                                    "seasons": [{k: s.get(k) for k in ("name", "year", "id")} for s in seasons[:6]]})
                    continue
                for season in chosen:
                    r = collect_season(sofa, league, tid, season, fields, args.accumulation)
                    print(f"    {r['season_name']}: {r['rows']} filas en {r['elapsed_seconds']}s [{r['status']}]")
                    results.append(r)
            except Exception as exc:  # una liga fallida no detiene el resto
                results.append({"league": league, "status": "error", "error": f"{type(exc).__name__}: {exc}"})
                print(f"    ERROR: {type(exc).__name__}: {exc}")
    finally:
        sofa.close()

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORTS_DIR / f"sofascore_collect_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    report_path.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    counts = pd.Series([r["status"] for r in results]).value_counts().to_dict()
    print(f"\nResumen: {counts}")
    print(f"Reporte: {report_path.relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
