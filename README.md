# Football Scouting Database | pepinalytics

Infraestructura local de datos futbolísticos para scouting: recolectar, almacenar, actualizar y cruzar
datos de mercado y rendimiento de jugadores, y exportar CSV filtrados listos para analizar
(Python, ChatGPT, Claude, Codex).

## Estado

Fase inicial: prueba de fuentes de datos. Ver [SOURCES_LOG.md](SOURCES_LOG.md).

Piloto: Liga Profesional Argentina + Brasileirão.

## Puesta en marcha (Windows / PowerShell)

```powershell
py -V:Astral/CPython3.12.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Estructura

```
config/          filtros y clasificación de ligas (configurables, nada fijo en el código)
data/raw/        datos originales por fuente (sofascore/, transfermarkt/, fotmob/...) + metadatos
data/processed/  tablas limpias (Parquet)
data/db/         base maestra SQLite
exports/         CSV finales para análisis
reports/         cobertura, descartados, duplicados, faltantes
notebooks/       exploración
scripts/         scripts de prueba y recolección
src/scouting/    código del proyecto
tests/           pytest
```

`data/`, `exports/` y `reports/` no se suben a Git: se regeneran con los scripts.

## Principios de datos

- Los datos originales de cada fuente se guardan por separado, con fuente, competición, temporada y fecha de extracción.
- Cada jugador conserva sus IDs originales de cada fuente.
- Faltante ≠ cero.
- Minutos: se distingue año calendario, temporada y últimos 365 días.
- No se mezclan métricas de proveedores distintos sin verificar que sus definiciones sean compatibles.

## Tests

```powershell
python -m pytest -v
```

Reglas de búsqueda (`src/scouting/rules.py`) y vistas del esquema SQLite, con datos mínimos escritos a mano (no requieren la base ni internet).

## Scripts

| Script | Qué hace |
|---|---|
| `scripts/01_test_sofascore.py` | Descarga estadísticas de jugadores de una liga desde SofaScore (vía LanusStats), por grupo de posición, y las guarda en `data/raw/sofascore/` |
| `scripts/02_sofascore_player_profiles.py` | Descarga (incremental) las fichas de jugador de SofaScore: posición detallada, país, nacimiento, altura, pie, contrato, valor estimado |
| `scripts/03_build_pilot_csv.py` | Cruza estadísticas y fichas por ID de SofaScore, separa club de las estadísticas y club actual, exporta CSV + reporte del cruce |
| `scripts/04_test_wikidata.py` | Prueba Wikidata: cruce por ID de SofaScore, validación por fecha de nacimiento, ciudadanías múltiples |
| `scripts/05_build_database.py` | Reconstruye `data/db/scouting.sqlite` desde `data/raw/` con el esquema de `src/scouting/db/schema.sql` |
| `scripts/06_run_search.py` | Ejecuta una búsqueda de `config/searches/*.yaml` (ligas de `config/leagues.yaml`) y exporta candidatos + descartados con motivos |
| `scripts/07_sofascore_collect.py` | Recolector propio de SofaScore: temporadas pedidas a SofaScore (no a la lista fija de LanusStats), por liga o grupo, guarda las respuestas originales. Reemplaza al 01 |
