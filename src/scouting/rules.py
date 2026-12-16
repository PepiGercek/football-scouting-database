"""Reglas de búsqueda como funciones puras (sin base de datos), para poder testearlas.

`evaluate_player` recibe un jugador (dict o fila de pandas) y la configuración de la búsqueda
(el YAML ya leído) y devuelve (motivos de exclusión, flags de revisión), cada uno como lista
de tuplas (código, mensaje).

Principio: un dato faltante NUNCA se trata como 0. Según la configuración ("missing" /
"unverified": keep_flagged | exclude), el jugador se excluye o se mantiene con un flag.
"""

from datetime import date

import pandas as pd

Issue = tuple[str, str]  # (código, mensaje)

# Exclusiones "de scouting": criterio del analista, no del dato (pie hábil, descartes manuales).
# Un jugador excluido SOLO por estos motivos sale del ranking pero se conserva para los gráficos.
SCOUTING_CODES = frozenset({"pie_excluido", "exclusion_manual"})
FOOT_ES = {"Left": "zurdo", "Right": "diestro", "Both": "ambidiestro"}


def is_missing(value) -> bool:
    """None, NaN, pd.NA o NaT -> True. Ojo: 0 NO es faltante."""
    return value is None or bool(pd.isna(value))


def completed_years(dob, on: date):
    """Edad en años cumplidos ('YYYY-MM-DD' -> int). Sin fecha -> None (nunca 0)."""
    if not isinstance(dob, str) or len(dob) < 10:
        return None
    d = date.fromisoformat(dob[:10])
    return on.year - d.year - ((on.month, on.day) < (d.month, d.day))


def age_ok(age, cfg: dict) -> bool:
    return ("min" not in cfg or age >= cfg["min"]) and ("max" not in cfg or age <= cfg["max"])


def parse_positions(text) -> list[str]:
    """'DC|DL' -> ['DC', 'DL'] (conserva el orden de la fuente). Faltante -> []."""
    if is_missing(text):
        return []
    return [p for p in str(text).split("|") if p]


def parse_nationalities(text) -> set[str]:
    """'ARG,SYR' -> {'ARG', 'SYR'}. Faltante -> set()."""
    if is_missing(text):
        return set()
    return {n for n in str(text).split(",") if n}


def find_by_sofascore_id(sid, entries) -> dict | None:
    """Busca un jugador en una lista manual del YAML (descartes, seguimiento) por ID de SofaScore.
    `sid` puede traer varios IDs separados por "|" (un jugador con más de una ficha)."""
    if is_missing(sid) or not entries:
        return None
    by_id = {str(e["sofascore_id"]): e for e in entries}
    for one_id in str(sid).split("|"):
        if one_id in by_id:
            return by_id[one_id]
    return None


def evaluate_player(r, search: dict) -> tuple[list[Issue], list[Issue]]:
    """Aplica las reglas de la búsqueda a un jugador. Devuelve (motivos, flags)."""
    get = r.get
    reasons: list[Issue] = []
    flags: list[Issue] = []

    def missing(policy, code, msg):  # dato faltante: excluir o marcar según la configuración
        (flags if policy == "keep_flagged" else reasons).append((code, msg))

    pos_cfg, nat_cfg = search["position"], search["nationality"]
    mv_cfg, min_cfg = search["market_value"], search["minutes"]
    age_cfg = search.get("age")  # opcional

    # Liga excluida (opcional): se evalúa sobre la liga principal (la de más minutos).
    # Los minutos de esa liga siguen contando para jugadores cuya liga principal es otra.
    league = get("league")
    if not is_missing(league) and league in set(search.get("exclude_leagues") or []):
        reasons.append(("liga_excluida", f"liga principal excluida: {league}"))

    # Posición
    positions = parse_positions(get("positions_detailed"))
    wanted_pos = set(pos_cfg["any_of"])
    group = pos_cfg.get("group_prefilter")
    if group and get("position_group") != group:
        reasons.append(("grupo_posicion", f"grupo SofaScore {get('position_group')} != {group}"))
    elif not positions:
        missing(pos_cfg["missing"], "sin_posicion_detallada", "sin posición detallada")
    elif not set(positions) & wanted_pos:
        reasons.append(("posicion", f"posición {get('positions_detailed')} sin {'/'.join(sorted(wanted_pos))}"))

    # Nacionalidad: entra si alguna es de include_any; sale si CUALQUIER fuente indica una de exclude_any
    nats = parse_nationalities(get("all_nationalities"))
    include_nat, exclude_nat = set(nat_cfg["include_any"]), set(nat_cfg["exclude_any"])
    if nats & exclude_nat:
        reasons.append(("nacionalidad_excluida", f"nacionalidad excluida ({','.join(sorted(nats & exclude_nat))})"))
    elif not nats:
        missing(nat_cfg["unverified"], "sin_nacionalidad", "sin nacionalidad")
    elif not nats & include_nat:
        reasons.append(("nacionalidad_fuera", f"nacionalidad {','.join(sorted(nats))} fuera de la lista"))
    if nats and get("nationality_verification") != "multi_source":
        missing(nat_cfg["unverified"], "nacionalidad_no_verificada",
                f"nacionalidad no verificada ({get('nationality_verification')})")

    # Edad (bloque opcional)
    if age_cfg:
        a, wa = get("age_completed"), get("wikidata_age_completed")
        if is_missing(a) and is_missing(wa):
            missing(age_cfg.get("missing", "keep_flagged"), "sin_edad", "sin fecha de nacimiento")
        elif is_missing(a):
            # Respaldo: sin fecha en SofaScore se usa la de Wikidata (una sola fuente: queda marcado)
            flags.append(("edad_solo_wikidata", f"edad {int(wa)} según Wikidata (sin fecha en SofaScore)"))
            if not age_ok(wa, age_cfg):
                reasons.append(("edad", f"edad {int(wa)} (Wikidata) fuera de rango "
                                        f"{age_cfg.get('min', '-')}-{age_cfg.get('max', '-')}"))
        else:
            if not age_ok(a, age_cfg):
                reasons.append(("edad", f"edad {int(a)} fuera de rango {age_cfg.get('min', '-')}-{age_cfg.get('max', '-')}"))
            if not is_missing(wa) and age_ok(a, age_cfg) != age_ok(wa, age_cfg):
                flags.append(("edad_en_conflicto",
                              f"con la fecha de Wikidata tendría {int(wa)} años y el filtro de edad cambiaría"))

    # Valor de mercado (con margen opcional: apenas por encima del máximo = flag, no exclusión)
    mv = get("market_value")
    mv_limit = mv_cfg["max"]
    mv_soft = mv_limit * (1 + mv_cfg.get("tolerance_pct", 0) / 100)
    if is_missing(mv):
        missing(mv_cfg["missing"], "sin_valor", "sin valor de mercado")
    elif get("market_value_currency") != mv_cfg["currency"]:
        flags.append(("moneda", f"moneda {get('market_value_currency')} != {mv_cfg['currency']} (no comparado)"))
    elif mv > mv_soft:
        reasons.append(("valor", f"valor {mv / 1e6:.1f}M > {mv_soft / 1e6:.1f}M"))
    elif mv > mv_limit:
        flags.append(("valor_en_margen", f"valor {mv / 1e6:.1f}M supera {mv_limit / 1e6:.1f}M "
                                         f"(dentro del margen de {mv_cfg['tolerance_pct']}%)"))
    elif mv_cfg.get("min") is not None and mv < mv_cfg["min"]:  # mínimo opcional (estricto: el mínimo exacto entra)
        reasons.append(("valor_minimo", f"valor {mv / 1e3:.0f}k < {mv_cfg['min'] / 1e3:.0f}k"))

    # Minutos: "más de N" -> N exactos no alcanza. Sin dato -> motivo propio (no es 0 minutos)
    minutes = get("minutes_total")
    if is_missing(minutes):
        reasons.append(("sin_minutos", "sin minutos"))
    elif minutes <= min_cfg["min"]:
        reasons.append(("minutos", f"minutos {int(minutes)} <= {min_cfg['min']}"))

    # Club actual excluido (opcional): ej. jugadores que ya están en el club que busca (no son reemplazo)
    cur_team = get("current_team")
    if not is_missing(cur_team) and cur_team in set(search.get("exclude_current_teams") or []):
        reasons.append(("club_actual_excluido", f"ya juega en {cur_team}"))

    # Pie hábil (bloque opcional). Ej.: exclude [Left] -> sale el zurdo; "Both" (ambidiestro) sigue entrando
    foot_cfg = search.get("preferred_foot")
    if foot_cfg:
        foot = get("preferred_foot")
        if is_missing(foot):
            missing(foot_cfg.get("missing", "keep_flagged"), "sin_pie", "sin pie hábil")
        elif foot in set(foot_cfg.get("exclude") or []):
            note = f" ({foot_cfg['note']})" if foot_cfg.get("note") else ""
            reasons.append(("pie_excluido", f"pie {FOOT_ES.get(foot, foot)} excluido{note}"))

    # Descartes manuales de scouting (por ID de SofaScore, siempre con motivo)
    m = find_by_sofascore_id(get("sofascore_id"), search.get("manual_exclusions"))
    if m:
        date_txt = f", {m['date']}" if m.get("date") else ""
        reasons.append(("exclusion_manual", f"descarte manual: {m['reason']}{date_txt}"))

    # Flags informativos
    n_comp = get("n_competitions")
    if not is_missing(n_comp) and n_comp > 1:
        flags.append(("varias_competiciones", f"jugó en {n_comp} competiciones (métricas solo de la principal)"))
    cur, stats_team = get("current_team_id"), get("team_id")
    if not is_missing(cur) and not is_missing(stats_team) and cur != stats_team:
        flags.append(("club_actual_distinto", f"club actual distinto: {get('current_team')}"))
    dob, wd_dob = get("date_of_birth"), get("wikidata_dob")
    if not is_missing(dob) and not is_missing(wd_dob) and dob != wd_dob:
        flags.append(("conflicto_nacimiento", f"fecha de nacimiento en conflicto (Wikidata {wd_dob})"))

    return reasons, flags
