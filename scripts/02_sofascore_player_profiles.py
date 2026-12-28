"""Fichas de jugador de SofaScore (posición detallada, país, nacimiento, altura, pie, contrato, valor).

Toma los jugadores del CSV de estadísticas más reciente de una liga/temporada (generado por
scripts/01 o 07), descarga la ficha de cada uno y genera un CSV plano.
Con --all recorre TODAS las ligas/temporadas descargadas y descarga cada ficha una sola vez.

Incremental: cada ficha se guarda como JSON original en data/raw/sofascore/players/<id>.json.
Si ya existe y tiene menos de --max-age-days días, no se vuelve a descargar.
Si se interrumpe (Ctrl+C), al volver a ejecutarlo continúa donde quedó.

--min-minutes se aplica POR FILA (liga/temporada). Un jugador entra si supera el mínimo en al menos una.
Ojo: debe ser menor o igual que (mínimo de minutos de la búsqueda / filas máximas por jugador).
Ej.: búsqueda > 900 min y hasta 3 filas por jugador -> prefiltro 300 no pierde a nadie.

Uso:
    python scripts/02_sofascore_player_profiles.py --league "Argentina Liga Profesional" --season "2026" --position-group Defenders
    python scripts/02_sofascore_player_profiles.py --all --position-group Defenders --min-minutes 300
    python scripts/02_sofascore_player_profiles.py --all --position-group Defenders --min-minutes 300 --limit 5
    python scripts/02_sofascore_player_profiles.py --all --position-group Defenders --min-minutes 300 --max-requests 800
    python scripts/02_sofascore_player_profiles.py --tag mi_preseleccion --max-age-days 1 --ids 975526 877400

Con --ids se piden solo esos jugadores (sin leer estadísticas); --tag da nombre al CSV y al reporte.
Ojo: descargar de nuevo una ficha pisa la anterior en players/<id>.json (copiarla antes si se quiere comparar).

Bloqueos: si SofaScore responde 403/challenge --max-blocked veces seguidas (default 5), el script se detiene
solo y guarda lo descargado. Relanzar más tarde con el mismo comando.

Salidas:
    data/raw/sofascore/players/<id>.json                                   (respuesta original + metadatos)
    data/processed/sofascore/player_profiles_<liga>_<temporada>_<grupo>.csv   (o player_profiles_all_<grupo>.csv)
    reports/sofascore_profiles_<...>.json                                  (descargadas, cacheadas, fallos, faltantes)
"""

import argparse
import json
import random
import re
import sys
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from importlib.metadata import version
from pathlib import Path

import pandas as pd
import LanusStats as ls

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "sofascore"
PLAYERS_RAW_DIR = RAW_DIR / "players"
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed" / "sofascore"
REPORTS_DIR = PROJECT_ROOT / "reports"
POSITION_GROUPS = ["Goalkeepers", "Defenders", "Midfielders", "Forwards"]


def slugify(text: str) -> str:
    """'Brasileirão Série A' -> 'brasileirao_serie_a'  (TODO: mover a src/scouting cuando haya módulo común)"""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "_", ascii_text.lower()).strip("_")


def latest_stats_csv(league: str, season: str) -> Path:
    folder = RAW_DIR / slugify(league) / slugify(season)
    files = sorted(folder.glob("*_players_total.csv"))
    if not files:
        raise FileNotFoundError(f"No hay CSV de estadísticas en {folder}. Ejecutá primero scripts/01_test_sofascore.py")
    return files[-1]


def all_latest_stats_csvs() -> list[Path]:
    """El CSV más reciente de cada carpeta <liga>/<temporada> descargada (excluye players/)."""
    out = []
    for season_dir in sorted(p for p in RAW_DIR.glob("*/*") if p.is_dir() and p.parent.name != "players"):
        files = sorted(season_dir.glob("*_players_total.csv"))
        if files:
            out.append(files[-1])
    return out


def select_ids(stats_path: Path, group, min_minutes: int) -> list[int] | None:
    """IDs de un CSV de estadísticas filtrados por grupo y minutos. None si el CSV no tiene position_group."""
    stats = pd.read_csv(stats_path)
    if group:
        if "position_group" not in stats.columns:
            return None
        stats = stats[stats["position_group"] == group]
    stats = stats[stats["minutesPlayed"] >= min_minutes]
    return [int(i) for i in stats["id"].drop_duplicates()]


def is_fresh(path: Path, max_age: timedelta) -> bool:
    if not path.exists():
        return False
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))["_meta"]
        extracted = datetime.fromisoformat(meta["extracted_at_utc"])
    except (KeyError, ValueError, json.JSONDecodeError):
        return False  # archivo corrupto o con otro formato: se vuelve a descargar
    return datetime.now(timezone.utc) - extracted < max_age


def ts_to_date(ts):
    """Timestamp Unix -> 'YYYY-MM-DD' (UTC). Faltante -> None (nunca 0)."""
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()


def flatten(record: dict) -> dict:
    """Ficha cruda -> fila plana. Los campos ausentes quedan como None (NaN en el CSV), no como 0."""
    p = record["response"].get("player", {})
    team = p.get("team") or {}
    country = p.get("country") or {}
    mv_raw = p.get("proposedMarketValueRaw") or {}
    return {
        "sofascore_player_id": p.get("id"),
        "name": p.get("name"),
        "slug": p.get("slug"),
        "position": p.get("position"),
        "positions_detailed": "|".join(p.get("positionsDetailed") or []) or None,
        "date_of_birth": ts_to_date(p.get("dateOfBirthTimestamp")),
        "height_cm": p.get("height"),
        "preferred_foot": p.get("preferredFoot"),
        "country_alpha3": country.get("alpha3"),
        "country_name": country.get("name"),
        "contract_until": ts_to_date(p.get("contractUntilTimestamp")),
        "market_value": mv_raw.get("value", p.get("proposedMarketValue")),
        "market_value_currency": mv_raw.get("currency"),
        "market_value_source": "sofascore_proposed",
        "team_id": team.get("id"),
        "team_name": team.get("name"),
        "profile_extracted_at_utc": record["_meta"]["extracted_at_utc"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--all", action="store_true", help="Todas las ligas/temporadas descargadas")
    parser.add_argument("--ids", type=int, nargs="+", help="Solo estos IDs de SofaScore (requiere --tag)")
    parser.add_argument("--tag", help="Nombre de las salidas cuando se usa --ids")
    parser.add_argument("--league")
    parser.add_argument("--season")
    parser.add_argument("--position-group", choices=POSITION_GROUPS, help="Filtrar por grupo de posición")
    parser.add_argument("--min-minutes", type=int, default=0,
                        help="Mínimo de minutos por fila liga/temporada (default 0)")
    parser.add_argument("--max-age-days", type=float, default=7, help="Antigüedad máxima de una ficha cacheada (default 7)")
    parser.add_argument("--limit", type=int, help="Procesar solo N jugadores (para pruebas)")
    parser.add_argument("--max-requests", type=int,
                        help="Máximo de fichas a pedir en esta corrida (descargas grandes en tandas)")
    parser.add_argument("--max-blocked", type=int, default=5,
                        help="Detenerse tras N bloqueos seguidos de SofaScore (403/challenge). Default 5")
    args = parser.parse_args()
    if bool(args.ids) != bool(args.tag):
        parser.error("--ids y --tag van juntos")
    if args.ids:
        if args.all or args.league or args.season or args.position_group or args.min_minutes:
            parser.error("--ids no se combina con --all, --league, --season, --position-group ni --min-minutes")
    elif args.all == bool(args.league or args.season) or (not args.all and not (args.league and args.season)):
        parser.error("usar --all, o bien --league y --season, o bien --ids y --tag")

    # 1) Selección de jugadores desde el/los CSV de estadísticas
    if args.ids:
        stats_paths = []
    else:
        stats_paths = all_latest_stats_csvs() if args.all else [latest_stats_csv(args.league, args.season)]
    ids, seen = list(dict.fromkeys(args.ids or [])), set()
    if stats_paths:
        print("Estadísticas:")
    for path in stats_paths:
        selected = select_ids(path, args.position_group, args.min_minutes)
        if selected is None:
            print(f"  {path.relative_to(PROJECT_ROOT)}: sin columna position_group (salteado; volver a descargar)")
            continue
        new = [i for i in selected if i not in seen]
        seen.update(new)
        ids += new
        print(f"  {path.relative_to(PROJECT_ROOT)}: {len(selected)} jugadores ({len(new)} nuevos)")
    if args.limit:
        ids = ids[: args.limit]
    print(f"Jugadores seleccionados (únicos): {len(ids)}")

    # 2) Descarga incremental
    PLAYERS_RAW_DIR.mkdir(parents=True, exist_ok=True)
    max_age = timedelta(days=args.max_age_days)
    to_fetch = [i for i in ids if not is_fresh(PLAYERS_RAW_DIR / f"{i}.json", max_age)]
    print(f"Ya descargadas y recientes: {len(ids) - len(to_fetch)} | A descargar: {len(to_fetch)}")
    pending_after_run = 0
    if args.max_requests and len(to_fetch) > args.max_requests:
        pending_after_run = len(to_fetch) - args.max_requests
        to_fetch = to_fetch[: args.max_requests]
        print(f"Tope --max-requests: se piden {len(to_fetch)} ahora; quedan {pending_after_run} para otra corrida")
    if to_fetch:
        print(f"Tiempo estimado: ~{round(len(to_fetch) * 2.3 / 60, 1)} min")

    failures = []
    blocked_streak = 0
    stopped_blocked = False
    attempted = 0
    collector_version = version("lanusstats")
    sofa = ls.SofaScore()
    try:
        for n, player_id in enumerate(to_fetch, start=1):
            attempted = n
            endpoint = f"api/v1/player/{player_id}"
            try:
                response = sofa.sofascore_request(endpoint)
                if not isinstance(response, dict) or "player" not in response:
                    raise ValueError(f"respuesta sin 'player': {str(response)[:200]}")
                record = {
                    "_meta": {
                        "source": "sofascore",
                        "endpoint": endpoint,
                        "collector": "LanusStats.SofaScore.sofascore_request",
                        "collector_version": collector_version,
                        "extracted_at_utc": datetime.now(timezone.utc).isoformat(),
                    },
                    "response": response,
                }
                (PLAYERS_RAW_DIR / f"{player_id}.json").write_text(
                    json.dumps(record, ensure_ascii=False), encoding="utf-8"
                )
                blocked_streak = 0
            except Exception as exc:  # una ficha fallida no detiene el resto...
                failures.append({"sofascore_player_id": player_id, "error": f"{type(exc).__name__}: {exc}"})
                # ...salvo un bloqueo: seguir insistiendo no sirve y puede alargarlo
                blocked_streak = blocked_streak + 1 if ("403" in str(exc) or "challenge" in str(exc)) else 0
                if blocked_streak >= args.max_blocked:
                    stopped_blocked = True
                    print(f"  {n}/{len(to_fetch)}: SofaScore bloqueó la conexión ({blocked_streak} veces seguidas). "
                          "Corte automático: relanzá más tarde (el modo incremental sigue donde quedó).")
                    break
            if n % 25 == 0 or n == len(to_fetch):
                print(f"  {n}/{len(to_fetch)} (fallos: {len(failures)})")
            time.sleep(random.uniform(1.5, 2.5))
    finally:
        sofa.close()

    # 3) CSV plano con todas las fichas disponibles de los seleccionados (nuevas + cacheadas)
    rows = []
    for player_id in ids:
        path = PLAYERS_RAW_DIR / f"{player_id}.json"
        if path.exists():
            rows.append(flatten(json.loads(path.read_text(encoding="utf-8"))))
    profiles = pd.DataFrame(rows)

    if args.ids:
        tag = slugify(args.tag)
    else:
        scope = ["all"] if args.all else [slugify(args.league), slugify(args.season)]
        tag = "_".join(scope + [(args.position_group or "allpositions").lower()])
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_csv = PROCESSED_DIR / f"player_profiles_{tag}.csv"
    profiles.to_csv(out_csv, index=False, encoding="utf-8")

    # 4) Reporte
    missing = profiles.isna().sum() if not profiles.empty else pd.Series(dtype=int)
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "stats_files": [p.relative_to(PROJECT_ROOT).as_posix() for p in stats_paths],
        "filters": {"position_group": args.position_group, "min_minutes": args.min_minutes, "limit": args.limit},
        "selected": len(ids),
        "fetched_now": attempted - len(failures),
        "from_cache": len(ids) - len(to_fetch),
        "failed": failures,
        "attempted": attempted,
        "stopped_by_block": stopped_blocked,
        "not_attempted": (len(to_fetch) - attempted) + pending_after_run,
        "profiles_in_csv": int(len(profiles)),
        "missing_values_by_column": {k: int(v) for k, v in missing.items() if v > 0},
        "positions_detailed_counts": profiles["positions_detailed"].value_counts(dropna=False).to_dict() if not profiles.empty else {},
        "country_counts": profiles["country_alpha3"].value_counts(dropna=False).head(20).to_dict() if not profiles.empty else {},
    }
    report_path = REPORTS_DIR / f"sofascore_profiles_{tag}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print(f"\nFichas en CSV: {len(profiles)} de {len(ids)} | Fallos: {len(failures)}")
    if report["not_attempted"]:
        print(f"Sin intentar en esta corrida: {report['not_attempted']} (relanzá el mismo comando para continuar)")
    print(f"CSV: {out_csv.relative_to(PROJECT_ROOT)}")
    print(f"Reporte: {report_path.relative_to(PROJECT_ROOT)}")
    print("\nFaltantes por columna:", report["missing_values_by_column"] or "ninguno")
    print("Posiciones detalladas:", report["positions_detailed_counts"])
    print("Países (top 20):", report["country_counts"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
