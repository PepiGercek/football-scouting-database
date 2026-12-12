"""Wikidata como segunda fuente: cruce por ID de SofaScore y nacionalidades múltiples.

Pasos:
  1) Busca propiedades de Wikidata cuyo nombre contenga "sofascore" o "transfermarkt" (no se asumen sus IDs).
  2) Con la propiedad de ID de jugador de SofaScore, consulta a los jugadores en lotes (POST):
     ficha de Wikidata, fecha de nacimiento, todas las ciudadanías (ISO alpha-3) e ID de Transfermarkt.
  3) Valida el cruce comparando la fecha de nacimiento de SofaScore con la de Wikidata.
  4) Reporta cobertura, dobles nacionalidades y brasileños "ocultos" (BRA en Wikidata, otro país en SofaScore).

Jugadores consultados:
  - por defecto: TODAS las fichas descargadas en data/raw/sofascore/players/*.json
  - con --input: los de un CSV con columnas sofascore_player_id, profile_name, league, date_of_birth, country_alpha3
  - con --from-stats: los IDs de los CSV de estadísticas más recientes de cada liga/temporada (no hace falta
    la ficha de SofaScore; útil si faltan fichas). Filtros opcionales: --position-group y --min-minutes (por fila).
    Fecha de nacimiento y país se completan desde la ficha cuando existe.

Uso:
    python scripts/04_test_wikidata.py
    python scripts/04_test_wikidata.py --input exports/defensores_arg_bra_2026_piloto.csv
    python scripts/04_test_wikidata.py --from-stats --position-group Defenders --min-minutes 300

Salidas:
    data/raw/wikidata/<timestamp>_properties.json                  (respuesta SPARQL original)
    data/raw/wikidata/<timestamp>_partNN_sofascore_lookup.json     (respuestas SPARQL originales, una por lote)
    data/processed/wikidata/wikidata_by_sofascore_<origen>.csv
"""

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "wikidata"
SOFASCORE_RAW = PROJECT_ROOT / "data" / "raw" / "sofascore"
PROFILES_DIR = SOFASCORE_RAW / "players"
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed" / "wikidata"
SPARQL_URL = "https://query.wikidata.org/sparql"
# Wikidata pide un User-Agent descriptivo. Genérico, sin datos personales.
HEADERS = {"User-Agent": "football-scouting-database/0.1 (personal research script) python-requests"}
CONMEBOL = {"ARG", "BOL", "BRA", "CHL", "COL", "ECU", "PRY", "PER", "URY", "VEN"}
REFERENCE_PLAYER_ID = 1217939  # Lautaro Di Lollo en SofaScore
BATCH_SIZE = 250               # IDs por consulta (consultas livianas: menos 502/504 del servicio SPARQL)
RETRY_WAITS = [5, 15, 30, 60]  # segundos de espera entre reintentos ante errores temporales
TRANSIENT_STATUS = {429, 500, 502, 503, 504}

PROPERTIES_QUERY = """
SELECT ?p ?pLabel WHERE {
  ?p a wikibase:Property ; rdfs:label ?pLabel .
  FILTER(LANG(?pLabel) = "en")
  FILTER(CONTAINS(LCASE(?pLabel), "sofascore") || CONTAINS(LCASE(?pLabel), "transfermarkt"))
}
"""


def sparql(query: str, stamp: str, name: str) -> dict:
    """Ejecuta una consulta SPARQL y guarda la respuesta original en data/raw/wikidata/."""
    # POST: con cientos de IDs la consulta no entra en una URL (GET da 414 URI Too Long)
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            r = requests.post(SPARQL_URL, data={"query": query, "format": "json"}, headers=HEADERS, timeout=120)
            if r.status_code in TRANSIENT_STATUS:
                raise requests.HTTPError(f"{r.status_code} {r.reason}", response=r)
            r.raise_for_status()
            data = r.json()
            break
        except (requests.HTTPError, requests.ConnectionError, requests.Timeout) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            transient = status is None or status in TRANSIENT_STATUS
            if not transient or attempt == len(RETRY_WAITS):
                raise
            wait = RETRY_WAITS[attempt]
            print(f"    {name}: error temporal ({exc}); reintento {attempt + 1}/{len(RETRY_WAITS)} en {wait}s")
            time.sleep(wait)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    record = {
        "_meta": {"source": "wikidata", "endpoint": SPARQL_URL, "extracted_at_utc": datetime.now(timezone.utc).isoformat(),
                  "query": query},
        "response": data,
    }
    (RAW_DIR / f"{stamp}_{name}.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return data


def rows(data: dict) -> list[dict]:
    """Convierte bindings SPARQL en dicts simples {variable: valor}."""
    return [{k: v["value"] for k, v in b.items()} for b in data["results"]["bindings"]]


def pid(uri: str) -> str:
    """'http://www.wikidata.org/entity/P1234' -> 'P1234'"""
    return uri.rsplit("/", 1)[-1]


def ts_to_date(ts):
    return None if ts is None else datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()


def players_from_profiles() -> pd.DataFrame:
    """Una fila por ficha de SofaScore descargada."""
    out = []
    for path in sorted(PROFILES_DIR.glob("*.json")):
        p = json.loads(path.read_text(encoding="utf-8"))["response"]["player"]
        out.append({
            "sofascore_player_id": p["id"],
            "profile_name": p.get("name"),
            "scope": "fichas SofaScore",
            "date_of_birth": ts_to_date(p.get("dateOfBirthTimestamp")),
            "country_alpha3": (p.get("country") or {}).get("alpha3"),
        })
    return pd.DataFrame(out)


def players_from_stats(group, min_minutes: int) -> pd.DataFrame:
    """IDs de los CSV de estadísticas más recientes de cada <liga>/<temporada>, con la ficha si existe."""
    frames = []
    for season_dir in sorted(d for d in SOFASCORE_RAW.glob("*/*") if d.is_dir() and d.parent.name != "players"):
        files = sorted(season_dir.glob("*_players_total.csv"))
        if not files:
            continue
        st = pd.read_csv(files[-1])
        if group:
            if "position_group" not in st.columns:
                print(f"  (omitido, sin position_group) {files[-1].relative_to(PROJECT_ROOT)}")
                continue
            st = st[st["position_group"] == group]
        st = st[st["minutesPlayed"] >= min_minutes]
        frames.append(pd.DataFrame({"sofascore_player_id": st["id"].astype(int), "stats_name": st["player"],
                                    "scope": f"{season_dir.parent.name}/{season_dir.name}"}))
    if not frames:
        return pd.DataFrame()
    ids = pd.concat(frames).drop_duplicates("sofascore_player_id")
    prof = players_from_profiles()
    if prof.empty:
        prof = pd.DataFrame(columns=["sofascore_player_id", "profile_name", "date_of_birth", "country_alpha3"])
    out = ids.merge(prof.drop(columns="scope", errors="ignore"), on="sofascore_player_id", how="left")
    print(f"  IDs desde estadísticas: {len(out)} | con ficha SofaScore: {int(out['profile_name'].notna().sum())} "
          f"| sin ficha: {int(out['profile_name'].isna().sum())}")
    out["profile_name"] = out["profile_name"].fillna(out.pop("stats_name"))
    return out


def lookup_query(ids: list[int], sofa_pid: str, tm_pid) -> str:
    values = " ".join(f'"{i}"' for i in ids)
    tm_line = f"OPTIONAL {{ ?item wdt:{tm_pid} ?tm . }}" if tm_pid else ""
    return f"""
SELECT ?sofa ?item (SAMPLE(?label) AS ?wd_name) (SAMPLE(?dob) AS ?wd_dob) (SAMPLE(?tm) AS ?wd_transfermarkt_id)
       (GROUP_CONCAT(DISTINCT ?iso; separator="|") AS ?wd_citizenships_iso3)
       (GROUP_CONCAT(DISTINCT ?citLabel; separator="|") AS ?wd_citizenships)
WHERE {{
  VALUES ?sofa {{ {values} }}
  ?item wdt:{sofa_pid} ?sofa .
  OPTIONAL {{ ?item rdfs:label ?label . FILTER(LANG(?label) = "en") }}
  OPTIONAL {{ ?item wdt:P569 ?dob . }}
  {tm_line}
  OPTIONAL {{
    ?item wdt:P27 ?cit .
    OPTIONAL {{ ?cit wdt:P298 ?iso . }}
    OPTIONAL {{ ?cit rdfs:label ?citLabel . FILTER(LANG(?citLabel) = "en") }}
  }}
}}
GROUP BY ?sofa ?item
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = parser.add_mutually_exclusive_group()
    src.add_argument("--input", help="CSV con sofascore_player_id (por defecto: todas las fichas descargadas)")
    src.add_argument("--from-stats", action="store_true",
                     help="IDs desde los CSV de estadísticas (no requiere fichas de SofaScore)")
    parser.add_argument("--position-group", help="Con --from-stats: Goalkeepers/Defenders/Midfielders/Forwards")
    parser.add_argument("--min-minutes", type=int, default=0, help="Con --from-stats: mínimo de minutos por fila")
    args = parser.parse_args()
    if (args.position_group or args.min_minutes) and not args.from_stats:
        parser.error("--position-group y --min-minutes solo se usan con --from-stats")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    # 0) Jugadores a consultar
    if args.input:
        players = pd.read_csv(PROJECT_ROOT / args.input, encoding="utf-8-sig").drop_duplicates("sofascore_player_id")
        players["scope"] = players["league"]
        origin = Path(args.input).stem
    elif args.from_stats:
        players = players_from_stats(args.position_group, args.min_minutes)
        origin = "_".join(["stats", (args.position_group or "allpositions").lower(), f"min{args.min_minutes}"])
    else:
        players = players_from_profiles()
        origin = "all_profiles"
    if players.empty:
        print("No hay jugadores para consultar.")
        return 1
    print(f"Jugadores a consultar: {len(players)} ({origin})")

    # 1) Descubrir propiedades
    props = rows(sparql(PROPERTIES_QUERY, stamp, "properties"))
    sofa_props = [p for p in props if "sofascore" in p["pLabel"].lower() and "player" in p["pLabel"].lower()]
    tm_props = [p for p in props if "transfermarkt" in p["pLabel"].lower() and "player" in p["pLabel"].lower()]
    if not sofa_props:
        print("No hay propiedad de ID de jugador de SofaScore en Wikidata.")
        return 1
    sofa_pid = pid(sofa_props[0]["p"])
    tm_pid = pid(tm_props[0]["p"]) if tm_props else None
    print(f"Propiedades: SofaScore {sofa_pid} | Transfermarkt {tm_pid or '(no encontrada)'}")

    # 2) Consulta en lotes
    all_ids = [int(i) for i in players["sofascore_player_id"]]
    found_rows = []
    failed_batches = []
    for n, start in enumerate(range(0, len(all_ids), BATCH_SIZE), start=1):
        batch = all_ids[start:start + BATCH_SIZE]
        try:
            data = sparql(lookup_query(batch, sofa_pid, tm_pid), stamp, f"part{n:02d}_sofascore_lookup")
        except requests.RequestException as exc:  # un lote fallido no detiene el resto
            failed_batches.append(n)
            print(f"  lote {n}: FALLÓ tras los reintentos ({exc}). {len(batch)} IDs sin consultar.")
            continue
        found_rows += rows(data)
        print(f"  lote {n}: {len(batch)} IDs -> {len(data['results']['bindings'])} con ficha en Wikidata")
        time.sleep(1)  # cortesía con el servicio público
    if failed_batches:
        print(f"ATENCIÓN: lotes fallidos {failed_batches}. Resultado PARCIAL: volvé a correr el script más tarde.")
    wd = pd.DataFrame(found_rows)
    if wd.empty:
        print("Ningún jugador tiene ficha en Wikidata con ID de SofaScore.")
        return 0
    wd["sofascore_player_id"] = wd.pop("sofa").astype(int)
    wd["wikidata_qid"] = wd.pop("item").map(pid)
    wd["wd_dob"] = wd["wd_dob"].str[:10] if "wd_dob" in wd else None
    for col in ["wd_name", "wd_transfermarkt_id", "wd_citizenships_iso3", "wd_citizenships"]:
        if col not in wd:
            wd[col] = None

    dup_sofa = wd[wd["sofascore_player_id"].duplicated(keep=False)]
    dup_qid = wd[wd["wikidata_qid"].duplicated(keep=False)]

    # 3) Validación del cruce: fecha de nacimiento SofaScore vs Wikidata
    m = players[["sofascore_player_id", "profile_name", "scope", "date_of_birth", "country_alpha3"]].merge(
        wd, on="sofascore_player_id", how="left")
    found = m["wikidata_qid"].notna()
    both_dob = found & m["date_of_birth"].notna() & m["wd_dob"].notna()
    m["dob_match"] = pd.Series(pd.NA, index=m.index, dtype="boolean")
    m.loc[both_dob, "dob_match"] = m.loc[both_dob, "date_of_birth"] == m.loc[both_dob, "wd_dob"]
    cits = m["wd_citizenships_iso3"].fillna("").str.split("|").map(lambda xs: {x for x in xs if x})
    m["wd_n_citizenships"] = cits.map(len).where(found)
    m["wd_has_brazil"] = cits.map(lambda s: "BRA" in s).where(found)
    m["wd_has_conmebol"] = cits.map(lambda s: bool(s & CONMEBOL)).where(found)

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    out_csv = PROCESSED_DIR / f"wikidata_by_sofascore_{origin}.csv"
    m.to_csv(out_csv, index=False, encoding="utf-8")

    # 4) Resumen
    n = len(m)
    print(f"\nCobertura: {int(found.sum())}/{n} jugadores con ficha en Wikidata ({found.mean():.0%})")
    if m["scope"].nunique() > 1:
        print("  por grupo:", m[found].groupby("scope").size().to_dict(), "de", m.groupby("scope").size().to_dict())
    with_cit = found & (m["wd_n_citizenships"] > 0)
    print(f"Con al menos una ciudadanía cargada en Wikidata: {int(with_cit.sum())}")
    print(f"Fecha de nacimiento: coincide {int((m['dob_match'] == True).sum())}, "
          f"difiere {int((m['dob_match'] == False).sum())}, sin dato para comparar {int((found & ~both_dob).sum())}")
    print(f"Con más de una ciudadanía en Wikidata: {int((m['wd_n_citizenships'] > 1).sum())}")
    print(f"IDs SofaScore con varias fichas Wikidata: {len(dup_sofa)} | fichas Wikidata con varios IDs SofaScore: {len(dup_qid)}")

    cols = ["profile_name", "scope", "country_alpha3", "wikidata_qid", "date_of_birth", "wd_dob", "wd_citizenships_iso3"]
    # "Ocultos" = SofaScore informa OTRO país. Sin ficha (país vacío) no es oculto: se cuenta aparte.
    has_sofa_country = m["country_alpha3"].notna()
    hidden = m[(m["wd_has_brazil"] == True) & has_sofa_country & (m["country_alpha3"] != "BRA")]
    print(f"\nBrasileños 'ocultos' (BRA en Wikidata, otro país en SofaScore): {len(hidden)}")
    if not hidden.empty:
        print(hidden[cols].to_string(index=False))
    conmebol_hidden = m[(m["wd_has_conmebol"] == True) & has_sofa_country & ~m["country_alpha3"].isin(CONMEBOL)]
    print(f"\nCONMEBOL 'ocultos' (ciudadanía CONMEBOL en Wikidata, país no CONMEBOL en SofaScore): {len(conmebol_hidden)}")
    if not conmebol_hidden.empty:
        print(conmebol_hidden[cols].head(40).to_string(index=False))
    no_profile = m[~has_sofa_country & (m["wd_n_citizenships"] > 0)]
    if not no_profile.empty:
        print(f"\nSin país en SofaScore (sin ficha) pero con ciudadanía en Wikidata: {len(no_profile)} "
              f"(BRA: {int((no_profile['wd_has_brazil'] == True).sum())}, "
              f"CONMEBOL: {int((no_profile['wd_has_conmebol'] == True).sum())}). Fuente única: no verificada.")
    ref = m[m["sofascore_player_id"] == REFERENCE_PLAYER_ID]
    if not ref.empty:
        print("\nControl Di Lollo:")
        print(ref[cols].to_string(index=False))
    print(f"\nCSV: {out_csv.relative_to(PROJECT_ROOT)}")
    print(f"Respuestas originales: data/raw/wikidata/{stamp}_*.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
