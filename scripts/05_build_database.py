"""Construye la base maestra SQLite (data/db/scouting.sqlite) a partir de los archivos crudos.

No descarga nada: lee data/raw/ y carga
  - estadísticas de liga de SofaScore    data/raw/sofascore/<liga>/<temporada>/*.csv + .meta.json
  - fichas de jugador de SofaScore       data/raw/sofascore/players/<id>.json
  - cruces de Wikidata                   data/raw/wikidata/*_sofascore_lookup.json
  - exportaciones de Wyscout (Excel)     data/raw/wyscout/*.xlsx + .meta.json (ver src/scouting/wyscout.py)

Reconstrucción completa: borra la base y la vuelve a crear desde src/scouting/db/schema.sql.
Se puede ejecutar cuantas veces se quiera; el resultado depende solo de lo que haya en data/raw/.

Uso:
    python scripts/05_build_database.py
"""

import json
import math
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = PROJECT_ROOT / "src" / "scouting" / "db" / "schema.sql"
DB_PATH = PROJECT_ROOT / "data" / "db" / "scouting.sqlite"
SOFA_RAW = PROJECT_ROOT / "data" / "raw" / "sofascore"
WIKI_RAW = PROJECT_ROOT / "data" / "raw" / "wikidata"
WYSCOUT_RAW = PROJECT_ROOT / "data" / "raw" / "wyscout"

sys.path.insert(0, str(PROJECT_ROOT / "src"))
from scouting.wyscout import split_export  # noqa: E402

# sqlite3 no sabe guardar tipos de numpy
sqlite3.register_adapter(np.int64, int)
sqlite3.register_adapter(np.bool_, bool)

# Columnas del CSV de SofaScore que no son métricas (se mapean a otras columnas de la tabla)
STATS_ID_COLUMNS = {"id", "player", "team", "team_id", "position_group"}


def clean(value):
    """NaN/None -> None (NULL). Nunca convierte faltantes en 0."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def rel(path: Path) -> str:
    return path.relative_to(PROJECT_ROOT).as_posix()


def ts_to_date(ts):
    return None if ts is None else datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()


class Loader:
    def __init__(self, con: sqlite3.Connection):
        self.con = con
        self.cache: dict[tuple, int] = {}
        self.warnings: list[str] = []

    # ---------- helpers de identidad (get-or-create por ID de fuente) ----------
    def _get_or_create(self, kind: str, source: str, source_id, name: str) -> int:
        key = (kind, source, str(source_id))
        if key in self.cache:
            return self.cache[key]
        table, id_col, map_table, map_col = {
            "competition": ("competitions", "competition_id", "competition_source_ids", "source_competition_id"),
            "team": ("teams", "team_id", "team_source_ids", "source_team_id"),
        }[kind]
        row = self.con.execute(
            f"SELECT {id_col} FROM {map_table} WHERE source=? AND {map_col}=?", (source, str(source_id))
        ).fetchone()
        if row:
            internal = row[0]
        else:
            internal = self.con.execute(f"INSERT INTO {table} (name) VALUES (?)", (name,)).lastrowid
            self.con.execute(
                f"INSERT INTO {map_table} ({id_col}, source, {map_col}) VALUES (?,?,?)", (internal, source, str(source_id))
            )
        self.cache[key] = internal
        return internal

    def competition(self, source, source_id, name):
        return self._get_or_create("competition", source, source_id, name)

    def team(self, source, source_id, name):
        if source_id is None:
            return None
        return self._get_or_create("team", source, int(source_id), name or "(sin nombre)")

    def season(self, competition_id, label, source, source_season_id) -> int:
        key = ("season", source, str(source_season_id))
        if key in self.cache:
            return self.cache[key]
        row = self.con.execute(
            "SELECT competition_season_id FROM season_source_ids WHERE source=? AND source_season_id=?",
            (source, str(source_season_id)),
        ).fetchone()
        if row:
            internal = row[0]
        else:
            internal = self.con.execute(
                "INSERT INTO competition_seasons (competition_id, season_label) VALUES (?,?)", (competition_id, label)
            ).lastrowid
            self.con.execute(
                "INSERT INTO season_source_ids (competition_season_id, source, source_season_id) VALUES (?,?,?)",
                (internal, source, str(source_season_id)),
            )
        self.cache[key] = internal
        return internal

    def player_by_source(self, source, source_player_id):
        row = self.con.execute(
            "SELECT player_id FROM player_source_ids WHERE source=? AND source_player_id=?",
            (source, str(source_player_id)),
        ).fetchone()
        return row[0] if row else None

    def sofascore_player(self, sofascore_id, name, extraction_id) -> int:
        key = ("player", "sofascore", str(int(sofascore_id)))
        if key in self.cache:
            return self.cache[key]
        internal = self.player_by_source("sofascore", int(sofascore_id))
        if internal is None:
            internal = self.con.execute("INSERT INTO players (display_name) VALUES (?)", (name,)).lastrowid
            self.con.execute(
                "INSERT INTO player_source_ids (player_id, source, source_player_id, link_method, extraction_id) "
                "VALUES (?,?,?,?,?)",
                (internal, "sofascore", str(int(sofascore_id)), "sofascore_native", extraction_id),
            )
        self.cache[key] = internal
        return internal

    def link(self, player_id, source, source_player_id, method, extraction_id):
        """Vincula un ID externo. Si ya está vinculado a OTRO jugador, lo reporta y no lo pisa."""
        existing = self.player_by_source(source, source_player_id)
        if existing is None:
            self.con.execute(
                "INSERT INTO player_source_ids (player_id, source, source_player_id, link_method, extraction_id) "
                "VALUES (?,?,?,?,?)",
                (player_id, source, str(source_player_id), method, extraction_id),
            )
        elif existing != player_id:
            self.warnings.append(f"Conflicto de identidad: {source} {source_player_id} ya vinculado a "
                                 f"player_id {existing}, se intentó vincular a {player_id}")

    def extraction(self, **kw) -> int:
        cols = ", ".join(kw)
        marks = ", ".join("?" for _ in kw)
        return self.con.execute(f"INSERT INTO extractions ({cols}) VALUES ({marks})", list(kw.values())).lastrowid

    # ---------- cargas ----------
    def load_sofascore_stats(self):
        table_cols = {r[1] for r in self.con.execute("PRAGMA table_info(sofascore_season_stats)")}
        for meta_path in sorted(SOFA_RAW.glob("*/*/*.meta.json")):
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            csv_path = meta_path.parent / meta["file"]
            df = pd.read_csv(csv_path)

            comp_id = self.competition("sofascore", meta["sofascore_tournament_id"], meta["league"])
            cs_id = self.season(comp_id, meta["season"], "sofascore", meta["sofascore_season_id"])
            ext_id = self.extraction(
                source="sofascore", dataset="league_season_stats", collector=meta.get("collector"),
                collector_version=meta.get("collector_version"), method=meta.get("method"),
                competition_season_id=cs_id, extracted_at_utc=meta["extracted_at_utc"],
                raw_path=rel(csv_path), row_count=len(df),
            )

            metric_cols = [c for c in df.columns if c not in STATS_ID_COLUMNS]
            unknown = [c for c in metric_cols if c not in table_cols]
            if unknown:  # la fuente agregó columnas nuevas: avisar en lugar de perderlas en silencio
                self.warnings.append(f"{csv_path.name}: columnas sin lugar en la tabla (no cargadas): {unknown}")
            metric_cols = [c for c in metric_cols if c in table_cols]

            insert_cols = ["player_id", "competition_season_id", "team_id", "extraction_id", "accumulation",
                           "position_group", "player_name_reported"] + metric_cols
            sql = (f"INSERT INTO sofascore_season_stats ({', '.join(insert_cols)}) "
                   f"VALUES ({', '.join('?' for _ in insert_cols)})")
            for rec in df.to_dict(orient="records"):
                player_id = self.sofascore_player(rec["id"], rec["player"], ext_id)
                team_id = self.team("sofascore", clean(rec.get("team_id")), rec.get("team"))
                values = [player_id, cs_id, team_id, ext_id, meta.get("accumulation"),
                          clean(rec.get("position_group")), rec["player"]] + [clean(rec[c]) for c in metric_cols]
                self.con.execute(sql, values)
            print(f"  estadísticas: {rel(csv_path)} ({len(df)} filas)")

    def load_sofascore_profiles(self):
        files = sorted((SOFA_RAW / "players").glob("*.json"))
        for path in files:
            record = json.loads(path.read_text(encoding="utf-8"))
            meta, p = record["_meta"], record["response"]["player"]
            ext_id = self.extraction(
                source="sofascore", dataset="player_profile", collector=meta.get("collector"),
                collector_version=meta.get("collector_version"), method=meta.get("endpoint"),
                extracted_at_utc=meta["extracted_at_utc"], raw_path=rel(path), row_count=1,
            )
            player_id = self.sofascore_player(p["id"], p.get("name"), ext_id)
            team = p.get("team") or {}
            mv = p.get("proposedMarketValueRaw") or {}
            self.con.execute(
                "INSERT INTO player_profiles (player_id, source, extraction_id, observed_at_utc, name, date_of_birth, "
                "height_cm, preferred_foot, positions_detailed, current_team_id, contract_until, market_value, "
                "market_value_currency, market_value_kind) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (player_id, "sofascore", ext_id, meta["extracted_at_utc"], p.get("name"),
                 ts_to_date(p.get("dateOfBirthTimestamp")), p.get("height"), p.get("preferredFoot"),
                 "|".join(p.get("positionsDetailed") or []) or None,
                 self.team("sofascore", team.get("id"), team.get("name")),
                 ts_to_date(p.get("contractUntilTimestamp")),
                 mv.get("value", p.get("proposedMarketValue")), mv.get("currency"),
                 "sofascore_proposed" if mv or p.get("proposedMarketValue") is not None else None),
            )
            iso3 = (p.get("country") or {}).get("alpha3")
            if iso3:
                self.con.execute(
                    "INSERT INTO player_nationalities (player_id, source, country_iso3, extraction_id) VALUES (?,?,?,?)",
                    (player_id, "sofascore", iso3, ext_id),
                )
        print(f"  fichas SofaScore: {len(files)}")

    def load_wikidata(self):
        for path in sorted(WIKI_RAW.glob("*_sofascore_lookup.json")):
            record = json.loads(path.read_text(encoding="utf-8"))
            meta = record["_meta"]
            bindings = record["response"]["results"]["bindings"]
            ext_id = self.extraction(
                source="wikidata", dataset="sofascore_id_lookup", collector="requests", method=meta.get("endpoint"),
                extracted_at_utc=meta["extracted_at_utc"], raw_path=rel(path), row_count=len(bindings),
            )
            not_found = 0
            for b in bindings:
                v = {k: x["value"] for k, x in b.items()}
                player_id = self.player_by_source("sofascore", v["sofa"])
                if player_id is None:
                    not_found += 1
                    continue
                qid = v["item"].rsplit("/", 1)[-1]
                self.link(player_id, "wikidata", qid, "wikidata_P12302", ext_id)
                if v.get("wd_transfermarkt_id"):
                    self.link(player_id, "transfermarkt", v["wd_transfermarkt_id"], "wikidata_P2446", ext_id)
                self.con.execute(
                    "INSERT INTO player_profiles (player_id, source, extraction_id, observed_at_utc, name, date_of_birth) "
                    "VALUES (?,?,?,?,?,?)",
                    (player_id, "wikidata", ext_id, meta["extracted_at_utc"], v.get("wd_name"),
                     (v.get("wd_dob") or "")[:10] or None),
                )
                for iso3 in {x for x in v.get("wd_citizenships_iso3", "").split("|") if x}:
                    self.con.execute(
                        "INSERT INTO player_nationalities (player_id, source, country_iso3, extraction_id) VALUES (?,?,?,?)",
                        (player_id, "wikidata", iso3, ext_id),
                    )
            if not_found:
                self.warnings.append(f"{path.name}: {not_found} IDs de SofaScore de Wikidata sin jugador en la base")
            print(f"  wikidata: {rel(path)} ({len(bindings)} filas)")

    def load_wyscout(self):
        """Excel de Wyscout + ficha .meta.json (origen, hoja, fecha). Sin ID de jugador: player_id queda NULL."""
        metas = sorted(WYSCOUT_RAW.glob("*.meta.json"))
        for meta_path in metas:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            xlsx = meta_path.parent / meta["file"]
            df = pd.read_excel(xlsx, sheet_name=meta.get("sheet", 0))   # requiere openpyxl
            rows, metrics, warns = split_export(df, meta.get("defaults"))
            self.warnings += [f"{xlsx.name}: {w}" for w in warns]
            ext_id = self.extraction(
                source="wyscout", dataset=meta.get("dataset", "player_season_export"), collector="excel_export",
                method=f"hoja {meta.get('sheet', 0)}", extracted_at_utc=meta["extracted_at_utc"],
                raw_path=rel(xlsx), row_count=len(rows),
            )
            cols = ["player_name_reported", "current_team_reported", "positions", "position_groups", "age",
                    "market_value", "contract_until", "birth_country", "passport_countries", "preferred_foot",
                    "height_cm", "weight_kg", "on_loan", "matches_played", "minutes_played"]
            sql = (f"INSERT INTO wyscout_player_seasons (competition_season_id, team_id, extraction_id, "
                   f"{', '.join(cols)}) VALUES ({', '.join('?' for _ in range(len(cols) + 3))})")
            row_ids = {}
            for r in rows.to_dict(orient="records"):
                comp_id = self.competition("wyscout", r["competition"], r["competition"])
                cs_id = self.season(comp_id, r["season_label"], "wyscout", f"{r['competition']}|{r['season_label']}")
                team = r["stats_team_reported"]
                team_id = None if team is None else self._get_or_create("team", "wyscout", team, team)
                cur = self.con.execute(sql, [cs_id, team_id, ext_id] + [clean(r[c]) for c in cols])
                row_ids[r["row_key"]] = cur.lastrowid
            self.con.executemany(
                "INSERT INTO wyscout_metrics (ws_row_id, metric, value) VALUES (?,?,?)",
                [(row_ids[k], m, clean(v)) for k, m, v in metrics.itertuples(index=False)],
            )
            print(f"  wyscout: {rel(xlsx)} ({len(rows)} filas, {metrics['metric'].nunique()} métricas)")
        if not metas:
            print("  wyscout: sin exportaciones en data/raw/wyscout/")


def main() -> int:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    loader = Loader(con)

    print(f"Construyendo {rel(DB_PATH)} desde data/raw/ ...")
    loader.load_sofascore_stats()
    loader.load_sofascore_profiles()
    loader.load_wikidata()
    loader.load_wyscout()
    con.commit()

    q = lambda sql: con.execute(sql).fetchall()
    print("\nFilas por tabla:")
    for (t,) in q("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        print(f"  {t}: {q(f'SELECT COUNT(*) FROM {t}')[0][0]}")

    print("\nIDs por fuente:", dict(q("SELECT source, COUNT(*) FROM player_source_ids GROUP BY source")))
    print("Verificación de nacionalidad:",
          dict(q("SELECT nationality_verification, COUNT(*) FROM v_player_nationality GROUP BY 1")))
    print("Con nacionalidad brasileña en alguna fuente:",
          q("SELECT COUNT(*) FROM v_player_nationality WHERE has_brazil_any_source")[0][0])
    print("Conflictos de fecha de nacimiento:", q("SELECT COUNT(*) FROM v_dob_conflicts")[0][0])
    print("Jugadores con minutos en más de una competición (2026):",
          q("SELECT COUNT(*) FROM v_player_minutes WHERE season_label='2026' AND n_competitions > 1")[0][0])

    ws = q("SELECT competition, season_label, COUNT(*), SUM(player_id IS NULL) FROM v_wyscout_latest GROUP BY 1, 2")
    if ws:
        print("Wyscout (competición, temporada, filas, sin vincular a players):", ws)

    print("\nControl Di Lollo:")
    row = con.execute("""
        SELECT p.display_name, m.minutes_played, m.appearances, lp.positions_detailed, lp.market_value,
               n.all_nationalities, n.nationality_verification,
               (SELECT GROUP_CONCAT(source || ':' || source_player_id, '  ') FROM player_source_ids s
                 WHERE s.player_id = p.player_id) AS ids
        FROM players p
        JOIN player_source_ids s ON s.player_id = p.player_id AND s.source = 'sofascore' AND s.source_player_id = '1217939'
        LEFT JOIN v_player_minutes m ON m.player_id = p.player_id AND m.season_label = '2026'
        LEFT JOIN v_player_latest_profile lp ON lp.player_id = p.player_id AND lp.source = 'sofascore'
        LEFT JOIN v_player_nationality n ON n.player_id = p.player_id
    """).fetchone()
    print(" ", row)

    if loader.warnings:
        print("\nAvisos:")
        for w in loader.warnings:
            print("  -", w)
    con.close()
    print(f"\nBase: {rel(DB_PATH)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
