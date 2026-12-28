# Football Scouting Database | pepinalytics

Infraestructura local de datos futbolísticos para scouting: recolectar, almacenar, actualizar y cruzar
datos de mercado y rendimiento de jugadores, y exportar CSV filtrados listos para analizar.
La prioridad son los datos, no una app visual: los gráficos se hacen aparte, a partir de los CSV.

La base es una sola y sirve para varios **proyectos** (casos de scouting). Cada proyecto define a quién busca
y cómo lo ordena en su propia carpeta, sin tocar el código.

## Proyectos

| Proyecto | Pregunta | Configuración | Estado |
|---|---|---|---|
| `di_lollo` | ¿Qué central sudamericano reemplaza a Di Lollo en Boca? | [config/projects/di_lollo/](config/projects/di_lollo/) | Cerrado (2026-12-17) |
| `rosario_central` | ¿Qué centrales de hasta 4 M€ pueden cubrir a Ávila, Mallo y Ovando? | [config/projects/rosario_central/](config/projects/rosario_central/) | Datos cerrados (2026-12-28), pieza en curso |

### Cómo crear un proyecto nuevo

1. Copiar `config/projects/di_lollo/` a `config/projects/<nuevo>/`.
2. En `busqueda.yaml` (quién entra): `name`, jugador de referencia, ligas, posición, nacionalidad, edad, valor,
   minutos y las exclusiones de scouting propias del caso.
3. En `rol.yaml` (cómo se ordena): `name`, `label`, la ruta `search` a la nueva búsqueda, las métricas y sus pesos.
4. Correr `06_run_search.py` y `08_score_candidates.py` con los YAML nuevos. Las salidas quedan en
   `exports/<nuevo>/` y `reports/<nuevo>/`, separadas de las de otros proyectos.

Conviene decidir al principio los criterios del analista (pie, clubes o rivales excluidos, valor, a quién mirar
igual): cambiarlos a mitad de camino obliga a volver a correr todo.

## Proyecto 1: reemplazo de Lautaro Di Lollo (Boca Juniors)

La pregunta: si Boca vende a Di Lollo, ¿qué centrales sudamericanos podría traer?

- **Universo:** centrales (DC) de nacionalidad CONMEBOL, sin brasileños (tampoco dobles nacionalidades),
  de 35 años o menos, valor estimado entre 0,5 y 12 M€ (10% de tolerancia) y más de 900 minutos.
- **Ligas:** primeras de CONMEBOL (menos Bolivia y Venezuela), MLS, Liga MX, las cinco grandes de Europa,
  Liga Portugal, Eredivisie, Bélgica y segunda de España. Temporadas 2026 (América) y 25/26 + 26/27 (Europa).
- **Score de rol "central para Boca":** 14 métricas ponderadas (juego aéreo, despejes, intercepciones,
  duelos, pelota larga, pase, errores, goles). Cada central se compara contra los centrales **de su propia
  liga** (z-scores, más de 900 min) y después se ajusta por un coeficiente de liga (Premier 1,00 … Perú 0,65),
  derivado del rating promedio de cada liga en el Opta Power Rankings.
- **Exclusiones de scouting** (criterio del analista, no del dato): zurdos (Boca ya tiene a Costa y
  Pellegrino), descartes manuales con motivo (ex River, etc.) y jugadores que ya están en Boca. Los excluidos
  no entran al ranking pero quedan en el CSV de gráficos con su puesto equivalente y una nota (asterisco).
- **Seguimiento:** jugadores que la búsqueda descarta por un dato (ej. pocos minutos por lesión) pero que se
  quieren mostrar igual.
- **Comparación interna:** Di Lollo contra sus compañeros de zaga en Boca.

Resultado: 151 candidatos ordenados por score, un top 15 sugerido por los datos y un CSV para gráficos.
La selección final, los radares y las conclusiones se arman en un proyecto aparte.

## Proyecto 2: centrales para Rosario Central

La pregunta: ¿qué centrales de hasta 4 M€ pueden cubrir a Gastón Ávila (zurdo), Facundo Mallo e Ignacio Ovando
(diestros)? Las salidas las aporta el analista: no están verificadas en la base.

- **Universo:** centrales CONMEBOL sin brasileños, de 35 años o menos, de 0,5 a 4 M€ (sin tolerancia) y más de
  900 minutos, en las ligas cargadas para el proyecto 1. Se excluye a los de Rosario Central y Newell's.
  Zurdos y diestros se leen por separado.
- **Referencia:** Ávila. Mallo y Ovando van como controles.
- **Pesos:** se compararon los de Boca (`rol_a_pesos_boca.yaml`) con unos equilibrados
  (`rol_b_pesos_central.yaml`), que dan más peso al corte y al mano a mano. Se eligieron los segundos; `rol.yaml`
  es el definitivo.
- **Resultado:** 172 candidatos, 11 sin score.
- **Preseleccionados**, los 8 primeros de cada pie:
  - Zurdos: Juan Ignacio Díaz, Mateo Carabajal, Bruno Amione, Felipe Sánchez, Franco Vázquez, Ronny Biojo
    (ambidiestro), Fernando Álvarez y César Haydar.
  - Diestros: Kevin Jappert, Danilo Arboleda, Nicolás Zalazar, Alan Barrionuevo, Jackson Porozo, Anderson
    Angulo, Stiven Barreiro y Manuel Capasso.

**Advertencias**
- El valor es una estimación de SofaScore, no el precio de venta.
- Las métricas son solo de la liga local, sin copas. No están cargados Paraguay ni el Clausura colombiano.
- El score compara a cada central con los de su liga y aplica un coeficiente propio, ordenado según Opta Power
  Rankings. Depende de los pesos y no mide proyección: importa al leer a juveniles como Ovando.
- La liga uruguaya no trae intercepciones, entradas, % de duelos en el piso ni errores. Esos 11 candidatos no
  llegan a la cobertura mínima (80% del peso) y quedan sin score, listados aparte.
- Mallo jugó 937 minutos: muestra chica.

**Qué quedó hecho y dónde**
- Búsqueda y score: `exports/rosario_central/` y `reports/rosario_central/`. En `opcion_a/` y `opcion_b/` está la
  comparación de pesos, con los valores anteriores a la actualización.
- El 28/12/2026 se actualizaron 33 fichas (los 15 primeros de cada pie, Ávila, Mallo y Ovando). Las anteriores
  están en `data/raw/sofascore/players_historial/2026-12-28/`. Las estadísticas siguen siendo del 11 al 14/12/2026.
- Los gráficos y el borrador del hilo se hacen en un proyecto aparte.

```powershell
# Actualizar solo algunos jugadores (IDs de SofaScore); --tag nombra las salidas
python scripts/02_sofascore_player_profiles.py --tag rosario_central_preseleccion --max-age-days 1 --max-requests 33 --ids 896624 896623
python scripts/05_build_database.py
python scripts/06_run_search.py config/projects/rosario_central/busqueda.yaml
python scripts/08_score_candidates.py config/projects/rosario_central/rol.yaml
```

**Próximo paso:** confirmar en otra fuente contratos, lesiones y salidas, y completar las justificaciones del hilo.

## Cómo funciona (pipeline)

```powershell
# 1) Estadísticas por liga y temporada (SofaScore), respuestas originales en data/raw/
python scripts/07_sofascore_collect.py --group conmebol_primera
# 2) Fichas de jugador (posición detallada, pie, altura, valor, contrato), incremental
python scripts/02_sofascore_player_profiles.py --all --position-group Defenders --min-minutes 300 --max-requests 300 --max-age-days 30
# 3) Segunda fuente: Wikidata (nacionalidades múltiples, fecha de nacimiento)
python scripts/04_test_wikidata.py --from-stats --position-group Defenders --min-minutes 300
# 4) Base maestra SQLite, reconstruida desde data/raw/ (incluye las exportaciones de Wyscout en data/raw/wyscout/)
python scripts/05_build_database.py
# 5) Búsqueda (filtros del YAML) y 6) score de rol
python scripts/06_run_search.py config/projects/di_lollo/busqueda.yaml
python scripts/08_score_candidates.py config/projects/di_lollo/rol.yaml
```

Los pasos 1 a 4 son comunes a todos los proyectos (cargan la base); 5 y 6 se corren por proyecto, con la
**búsqueda** (quién entra) y el **rol** (cómo se ordena) de `config/projects/<proyecto>/`.

| Script | Qué hace |
|---|---|
| `01_test_sofascore.py` | Primera prueba de SofaScore vía LanusStats (reemplazado por el 07) |
| `02_sofascore_player_profiles.py` | Fichas de jugador de SofaScore, incrementales, con tope de consultas por corrida |
| `03_build_pilot_csv.py` | Cruce del piloto (estadísticas + fichas); histórico |
| `04_test_wikidata.py` | Cruce con Wikidata por ID de SofaScore: ciudadanías múltiples y fecha de nacimiento |
| `05_build_database.py` | Reconstruye `data/db/scouting.sqlite` con el esquema de `src/scouting/db/schema.sql`: SofaScore, Wikidata y exportaciones de Wyscout |
| `06_run_search.py` | Aplica una búsqueda y exporta candidatos, descartados con todos sus motivos, excluidos de scouting y seguimiento |
| `07_sofascore_collect.py` | Recolector de estadísticas: pide las temporadas a la fuente, guarda las respuestas originales |
| `08_score_candidates.py` | Score de rol por liga + coeficientes, top N, CSV para gráficos y reporte |

## Estructura

```
config/          ligas, torneos y coeficientes (comunes a todos los proyectos)
config/projects/ un proyecto por carpeta: busqueda.yaml + rol.yaml
data/raw/        datos originales por fuente, con fecha de extracción
data/db/         base maestra SQLite
exports/<proyecto>/  CSV finales para análisis
reports/<proyecto>/  descartados, reportes de búsqueda y score (reports/ también guarda los de descarga)
scripts/         pasos del pipeline
src/scouting/    reglas de búsqueda, score y esquema de la base
tests/           pytest
SOURCES_LOG.md   registro de cada fuente probada: qué funcionó, qué no y por qué
```

`data/`, `exports/` y `reports/` no se suben a Git: se regeneran con los scripts.

## Principios de datos

- Los datos originales de cada fuente se guardan por separado, con fuente, competición, temporada y fecha de extracción.
- Cada jugador conserva sus IDs originales de cada fuente.
- Faltante ≠ cero: un dato que falta excluye al jugador o lo deja con un flag de revisión, según la configuración.
  En el score, una métrica faltante no cuenta y se informa qué cobertura tuvo cada jugador.
- No se mezclan métricas de proveedores distintos sin verificar que sus definiciones sean compatibles.
- Cada exclusión queda registrada con su motivo.

## Complicaciones (y cómo se resolvieron)

**Acceso a los datos**
- **No hay una fuente con todo.** SofaScore (API pública no oficial) dio estadísticas y fichas. Transfermarkt
  se descartó como fuente (su licencia RSL prohíbe todo uso de su contenido por IA, y este proyecto pasa los
  CSV a asistentes de IA), Pctile solo se consulta a mano (sus términos prohíben
  copiar datos) y FotMob quedó como validación.
- **Bloqueo por volumen.** SofaScore bloqueó la IP después de unas 1.660 consultas en un día. Se levantó al día
  siguiente. Desde ahí: tope de 300 consultas por día, descargas incrementales (solo fichas viejas o faltantes)
  y nada de cambiar de red para esquivar el bloqueo. Bajar las 3.276 fichas llevó varios días.
- **Catálogo desactualizado.** La librería LanusStats tenía temporadas viejas; se escribió un recolector propio
  que le pide las temporadas a la fuente.
- **Wikidata** cubre el 76% de las fechas de nacimiento y a veces responde 502 con consultas grandes.

**Calidad y alcance de los datos**
- La liga uruguaya no trae intercepciones, entradas ni duelos en el suelo: el score de esos jugadores se
  calcula con las métricas disponibles y se informa la cobertura.
- SofaScore no tiene "pases progresivos"; se usan pases precisos al último tercio y pelotas largas.
- Solo ligas locales: no hay copas (Libertadores, Sudamericana). Un central puede rendir distinto ahí.
- Los minutos son por temporada; Europa y Sudamérica tienen calendarios distintos (se suman dos temporadas
  europeas como aproximación a los últimos 12 meses).

**Método**
- **Comparar ligas distintas.** Comparar a todos juntos premiaba el estilo de una liga (16 argentinos en el
  top 25). Se pasó a comparar cada central contra los de su liga y ajustar después por nivel de liga.
- **Nivel de liga.** Se probó usar el valor de mercado promedio, pero ponía a la MLS y la Liga MX por encima
  de Argentina. Se terminó usando el rating promedio de Opta Power Rankings, reescalado. Solo se guardan los
  coeficientes derivados, no la tabla de Opta.
- **El "reemplazo ideal" no siempre sale primero.** Gustavo Gómez, que muchos nombran como el reemplazo ideal,
  no encabeza el score: el perfil mide al central que Boca necesita según estas métricas, no al mejor nombre.
  Quedó como control.
- **Criterios que aparecen durante el análisis** (zurdos, ex River, lesionados): se resolvieron con exclusiones
  de scouting y una lista de seguimiento en el YAML, siempre visibles y con motivo, en vez de borrar jugadores.

**Lo que haría más fácil el próximo caso**
- Definir al principio las decisiones de criterio: pie, clubes o rivales excluidos, valor, edad, ligas, minutos
  y a quién mirar igual.
- Reusar la base: las ligas, los coeficientes y las fichas de defensores ya están cargados; otra posición
  necesita su propio rol y sus fichas.
- Una fuente paga (Wyscout, StatsBomb, Opta) resolvería copas, métricas como pases progresivos y el límite de
  consultas, pero no las decisiones de criterio. Hay que revisar sus condiciones de uso antes de publicar datos.

## Puesta en marcha (Windows / PowerShell)

```powershell
py -V:Astral/CPython3.12.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Tests

```powershell
python -m pytest -q
```

Reglas de búsqueda, score, proyectos, carga de Wyscout y vistas de la base, con datos mínimos escritos a mano
(no requieren la base ni internet).

## Fuentes

SofaScore (estadísticas y fichas), Wikidata (nacionalidades y fechas de nacimiento), Wyscout (exportaciones en
Excel del ascenso argentino: tablas aparte, sin mezclar métricas con SofaScore), Opta Power Rankings
(referencia para los coeficientes de liga). Detalle de cada prueba en [SOURCES_LOG.md](SOURCES_LOG.md).
Los datos no se publican en este repositorio.

## Licencia

El código se publica bajo licencia [MIT](LICENSE). La licencia cubre solo el código: los datos de cada
fuente siguen sujetos a los términos de uso de esa fuente.
