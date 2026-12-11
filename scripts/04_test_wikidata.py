"""Prueba de Wikidata como segunda fuente: cruce por ID de SofaScore y nacionalidades múltiples.

Pasos:
  1) Busca propiedades de Wikidata cuyo nombre contenga "sofascore" o "transfermarkt" (no se asumen sus IDs).
  2) Con la propiedad de ID de jugador de SofaScore (si existe), consulta en UNA sola llamada a todos los
     jugadores del CSV de entrada: ficha de Wikidata, fecha de nacimiento, todas las ciudadanías (ISO alpha-3)
     e ID de Transfermarkt.
  3) Valida el cruce comparando la fecha de nacimiento de SofaScore con la de Wikidata.
  4) Muestra los casos de prueba: Di Lollo + jugadores cuyo país en SofaScore no es CONMEBOL
     (posibles dobles nacionalidades).

Uso:
    python scripts/04_test_wikidata.py
    python scripts/04_test_wikidata.py --input exports/defensores_arg_bra_2026_piloto.csv

Salidas:
    data/raw/wikidata/<timestamp>_properties.json         (respuesta SPARQL original)
    data/raw/wikidata/<timestamp>_sofascore_lookup.json   (respuesta SPARQL original)
    data/processed/wikidata/wikidata_by_sofascore_<input>.csv
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "wikidata"
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed" / "wikidata"
SPARQL_URL = "https://query.wikidata.org/sparql"
# Wikidata pide un User-Agent descriptivo. Genérico, sin datos personales.
HEADERS = {"User-Agent": "football-scouting-database/0.1 (personal research script) python-requests"}
CONMEBOL = {"ARG", "BOL", "BRA", "CHL", "COL", "ECU", "PRY", "PER", "URY", "VEN"}
REFERENCE_PLAYER_ID = 1217939  # Lautaro Di Lollo en SofaScore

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
    r = requests.post(SPARQL_URL, data={"query": query, "format": "json"}, headers=HEADERS, timeout=120)
    r.raise_for_status()
    data = r.json()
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", default="exports/defensores_arg_bra_2026_piloto.csv")
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    # 1) Descubrir propiedades
    props = rows(sparql(PROPERTIES_QUERY, stamp, "properties"))
    print("Propiedades encontradas:")
    for p in props:
        print(f"  {pid(p['p'])}: {p['pLabel']}")
    sofa_props = [p for p in props if "sofascore" in p["pLabel"].lower() and "player" in p["pLabel"].lower()]
    tm_props = [p for p in props if "transfermarkt" in p["pLabel"].lower() and "player" in p["pLabel"].lower()]
    if not sofa_props:
        print("\nNo hay propiedad de ID de jugador de SofaScore: el cruce tendría que ser por nombre + fecha de nacimiento.")
        return 0
    sofa_pid = pid(sofa_props[0]["p"])
    tm_pid = pid(tm_props[0]["p"]) if tm_props else None
    print(f"\nUsando SofaScore: {sofa_pid} | Transfermarkt: {tm_pid or '(no encontrada)'}")

    # 2) Consulta de todos los jugadores del CSV por ID de SofaScore
    players = pd.read_csv(PROJECT_ROOT / args.input, encoding="utf-8-sig").drop_duplicates("sofascore_player_id")
    values = " ".join(f'"{int(i)}"' for i in players["sofascore_player_id"])
    tm_line = f"OPTIONAL {{ ?item wdt:{tm_pid} ?tm . }}" if tm_pid else ""
    lookup_query = f"""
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
    wd = pd.DataFrame(rows(sparql(lookup_query, stamp, "sofascore_lookup")))
    if wd.empty:
        print("\nNingún jugador del CSV tiene ficha en Wikidata con ID de SofaScore.")
        return 0
    wd["sofascore_player_id"] = wd.pop("sofa").astype(int)
    wd["wikidata_qid"] = wd.pop("item").map(pid)
    wd["wd_dob"] = wd["wd_dob"].str[:10] if "wd_dob" in wd else None

    # IDs de SofaScore asociados a más de una ficha de Wikidata (o viceversa) = problema de identidad
    dup_sofa = wd[wd["sofascore_player_id"].duplicated(keep=False)]
    dup_qid = wd[wd["wikidata_qid"].duplicated(keep=False)]

    # 3) Validación del cruce: fecha de nacimiento SofaScore vs Wikidata
    m = players[["sofascore_player_id", "profile_name", "league", "date_of_birth", "country_alpha3"]].merge(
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
    out_csv = PROCESSED_DIR / f"wikidata_by_sofascore_{Path(args.input).stem}.csv"
    m.to_csv(out_csv, index=False, encoding="utf-8")

    # 4) Resumen
    n = len(m)
    print(f"\nCobertura: {int(found.sum())}/{n} jugadores con ficha en Wikidata ({found.mean():.0%})")
    print("  por liga:", m[found].groupby("league").size().to_dict(), "de", m.groupby("league").size().to_dict())
    print(f"Fecha de nacimiento: coincide {int((m['dob_match'] == True).sum())}, "
          f"difiere {int((m['dob_match'] == False).sum())}, sin dato para comparar {int((found & ~both_dob).sum())}")
    print(f"Con más de una ciudadanía en Wikidata: {int((m['wd_n_citizenships'] > 1).sum())}")
    print(f"Con ciudadanía brasileña en Wikidata pero país SofaScore != BRA: "
          f"{int(((m['wd_has_brazil'] == True) & (m['country_alpha3'] != 'BRA')).sum())}")
    print(f"IDs SofaScore con varias fichas Wikidata: {len(dup_sofa)} | fichas Wikidata con varios IDs SofaScore: {len(dup_qid)}")

    cols = ["profile_name", "league", "country_alpha3", "wikidata_qid", "date_of_birth", "wd_dob", "wd_citizenships_iso3"]
    diff = m[m["dob_match"] == False]
    if not diff.empty:
        print("\nFechas de nacimiento que difieren:")
        print(diff[cols].to_string(index=False))
    tests = m[(m["sofascore_player_id"] == REFERENCE_PLAYER_ID) | ~m["country_alpha3"].isin(CONMEBOL)]
    print("\nCasos de prueba (Di Lollo + país SofaScore no CONMEBOL):")
    print(tests[cols].to_string(index=False))
    multi = m[m["wd_n_citizenships"] > 1]
    if not multi.empty:
        print("\nJugadores con varias ciudadanías (primeros 30):")
        print(multi[cols].head(30).to_string(index=False))
    print(f"\nCSV: {out_csv.relative_to(PROJECT_ROOT)}")
    print(f"Respuestas originales: data/raw/wikidata/{stamp}_*.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
