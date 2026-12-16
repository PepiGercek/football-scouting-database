"""Tests de las reglas de búsqueda (src/scouting/rules.py).

Los casos replican situaciones reales encontradas en el piloto (Tolói, Amor, Ramos Mingo, ...),
pero los datos de cada test son mínimos y escritos a mano: no dependen de la base ni de internet.
"""

from datetime import date

import pytest

from scouting.rules import completed_years, evaluate_player, parse_nationalities, parse_positions

# Configuración equivalente a config/searches/candidatos_di_lollo.yaml
SEARCH = {
    "position": {"group_prefilter": "Defenders", "any_of": ["DC"], "missing": "keep_flagged"},
    "nationality": {
        "include_any": ["ARG", "BOL", "BRA", "CHL", "COL", "ECU", "PER", "PRY", "URY", "VEN"],
        "exclude_any": ["BRA"],
        "unverified": "keep_flagged",
    },
    "age": {"max": 35, "missing": "keep_flagged"},
    "market_value": {"max": 12_000_000, "min": 500_000, "currency": "EUR", "tolerance_pct": 10,
                     "missing": "keep_flagged"},
    "minutes": {"min": 900},
    "exclude_leagues": ["Bolivia Division Profesional"],
    "preferred_foot": {"exclude": ["Left"], "missing": "keep_flagged", "note": "ya hay zurdos"},
    "manual_exclusions": [{"sofascore_id": 999, "name": "X", "reason": "ex rival", "date": "2026-12-15"}],
    "exclude_current_teams": ["Boca Juniors"],
}


def player(**overrides) -> dict:
    """Un central argentino que pasa todos los filtros. Cada test cambia solo lo que prueba."""
    base = {
        "position_group": "Defenders",
        "positions_detailed": "DC",
        "all_nationalities": "ARG",
        "nationality_verification": "multi_source",
        "age_completed": 25,
        "wikidata_age_completed": 25,
        "market_value": 5_000_000,
        "market_value_currency": "EUR",
        "league": "Argentina Liga Profesional",
        "minutes_total": 2000,
        "n_competitions": 1,
        "team_id": 1,
        "current_team_id": 1,
        "current_team": "Club",
        "date_of_birth": "2001-01-01",
        "wikidata_dob": "2001-01-01",
        "preferred_foot": "Right",
        "sofascore_id": "100",
    }
    base.update(overrides)
    return base


def codes(p) -> tuple[set, set]:
    reasons, flags = evaluate_player(p, SEARCH)
    return {c for c, _ in reasons}, {c for c, _ in flags}


def test_jugador_base_pasa_sin_motivos_ni_flags():
    assert codes(player()) == (set(), set())


# ---------- Nacionalidad ----------
def test_doble_nacionalidad_con_brasil_se_excluye():  # caso Rafael Tolói (SofaScore: ITA)
    reasons, _ = codes(player(all_nationalities="ITA,BRA"))
    assert "nacionalidad_excluida" in reasons


def test_doble_nacionalidad_conmebol_entra():  # caso Emiliano Amor (SofaScore: SYR)
    reasons, _ = codes(player(all_nationalities="ARG,SYR"))
    assert reasons == set()


def test_nacionalidad_no_conmebol_se_excluye():
    reasons, _ = codes(player(all_nationalities="ESP"))
    assert "nacionalidad_fuera" in reasons


def test_sin_nacionalidad_se_marca_no_se_excluye():
    reasons, flags = codes(player(all_nationalities=None, nationality_verification="no_data"))
    assert reasons == set()
    assert "sin_nacionalidad" in flags


def test_nacionalidad_solo_sofascore_se_marca():
    reasons, flags = codes(player(nationality_verification="sofascore_only"))
    assert reasons == set()
    assert "nacionalidad_no_verificada" in flags


def test_unverified_exclude_excluye():
    search = {**SEARCH, "nationality": {**SEARCH["nationality"], "unverified": "exclude"}}
    reasons, _ = evaluate_player(player(nationality_verification="sofascore_only"), search)
    assert "nacionalidad_no_verificada" in {c for c, _ in reasons}


# ---------- Minutos: "más de 900"; faltante != 0 ----------
@pytest.mark.parametrize("minutes, excluded", [(900, True), (901, False), (0, True)])
def test_limite_de_minutos(minutes, excluded):
    reasons, _ = codes(player(minutes_total=minutes))
    assert ("minutos" in reasons) is excluded


def test_minutos_faltantes_tienen_motivo_propio():
    reasons, _ = codes(player(minutes_total=float("nan")))
    assert "sin_minutos" in reasons
    assert "minutos" not in reasons  # no se trató como 0 minutos


# ---------- Valor de mercado con margen del 10% ----------
@pytest.mark.parametrize("value, reason, flag", [
    (12_000_000, False, False),   # justo en el máximo
    (12_400_000, False, True),    # caso Ramos Mingo: dentro del margen
    (13_200_000, False, True),    # límite del margen (caso Viery)
    (13_300_000, True, False),    # fuera del margen
])
def test_valor_y_margen(value, reason, flag):
    reasons, flags = codes(player(market_value=value))
    assert ("valor" in reasons) is reason
    assert ("valor_en_margen" in flags) is flag


@pytest.mark.parametrize("value, excluded", [(499_999, True), (500_000, False), (215_000, True)])
def test_valor_minimo(value, excluded):
    reasons, _ = codes(player(market_value=value))
    assert ("valor_minimo" in reasons) == excluded


def test_valor_minimo_no_aplica_a_faltantes():  # sin valor: se marca, no se excluye por mínimo
    reasons, flags = codes(player(market_value=None))
    assert "valor_minimo" not in reasons and "sin_valor" in flags


def test_sin_minimo_configurado_no_se_filtra():
    cfg = {**SEARCH, "market_value": {k: v for k, v in SEARCH["market_value"].items() if k != "min"}}
    reasons, _ = evaluate_player(player(market_value=50_000), cfg)
    assert reasons == []


# ---------- Ligas excluidas ----------
def test_liga_principal_excluida():
    reasons, _ = codes(player(league="Bolivia Division Profesional"))
    assert reasons == {"liga_excluida"}


def test_sin_ligas_excluidas_no_se_filtra():
    cfg = {k: v for k, v in SEARCH.items() if k != "exclude_leagues"}
    reasons, _ = evaluate_player(player(league="Bolivia Division Profesional"), cfg)
    assert reasons == []


def test_valor_faltante_se_marca():
    reasons, flags = codes(player(market_value=None))
    assert reasons == set()
    assert "sin_valor" in flags


def test_valor_cero_no_es_faltante():
    reasons, flags = codes(player(market_value=0))
    assert "sin_valor" not in flags


def test_otra_moneda_no_se_compara():
    _, flags = codes(player(market_value_currency="USD"))
    assert "moneda" in flags


# ---------- Posición ----------
@pytest.mark.parametrize("positions, excluded", [("DC", False), ("DC|DL", False), ("DL|DC", False), ("DL", True)])
def test_dc_entre_sus_posiciones(positions, excluded):
    reasons, _ = codes(player(positions_detailed=positions))
    assert ("posicion" in reasons) is excluded


def test_grupo_distinto_se_excluye():
    reasons, _ = codes(player(position_group="Midfielders"))
    assert "grupo_posicion" in reasons


def test_sin_posicion_detallada_se_marca():
    reasons, flags = codes(player(positions_detailed=None))
    assert reasons == set()
    assert "sin_posicion_detallada" in flags


# ---------- Edad ----------
def test_edad_en_anios_cumplidos():
    assert completed_years("1990-12-11", date(2026, 12, 10)) == 35  # día anterior al cumpleaños
    assert completed_years("1990-12-11", date(2026, 12, 11)) == 36  # el día del cumpleaños
    assert completed_years(None, date(2026, 12, 11)) is None
    assert completed_years(float("nan"), date(2026, 12, 11)) is None


@pytest.mark.parametrize("age, excluded", [(35, False), (36, True)])
def test_limite_de_edad(age, excluded):
    reasons, _ = codes(player(age_completed=age, wikidata_age_completed=age))
    assert ("edad" in reasons) is excluded


def test_conflicto_de_fecha_que_cambia_el_filtro_de_edad():
    _, flags = codes(player(age_completed=35, wikidata_age_completed=36))
    assert "edad_en_conflicto" in flags


def test_sin_fecha_en_sofascore_usa_wikidata_y_marca():
    reasons, flags = codes(player(age_completed=None, wikidata_age_completed=30))
    assert reasons == set() and flags == {"edad_solo_wikidata"}


def test_edad_de_wikidata_tambien_filtra():
    reasons, flags = codes(player(age_completed=None, wikidata_age_completed=38))
    assert reasons == {"edad"} and "edad_solo_wikidata" in flags


def test_sin_fecha_en_ninguna_fuente():
    reasons, flags = codes(player(age_completed=None, wikidata_age_completed=None))
    assert "sin_edad" in flags and "edad" not in reasons


def test_sin_bloque_de_edad_no_se_filtra():
    search = {k: v for k, v in SEARCH.items() if k != "age"}
    reasons, _ = evaluate_player(player(age_completed=40), search)
    assert reasons == []


# ---------- Flags informativos ----------
def test_club_actual_distinto():  # caso Mosquera / Lomónaco
    _, flags = codes(player(current_team_id=2, current_team="Elche"))
    assert "club_actual_distinto" in flags


def test_varias_competiciones():  # caso Gabriel Rojas
    _, flags = codes(player(n_competitions=2))
    assert "varias_competiciones" in flags


def test_motivos_se_acumulan():  # caso Thiago Silva: BRA y pocos minutos
    reasons, _ = codes(player(all_nationalities="BRA,FRA", minutes_total=830))
    assert {"nacionalidad_excluida", "minutos"} <= reasons


# ---------- Pie hábil y descartes manuales (exclusiones de scouting) ----------
def test_zurdo_excluido_con_nota():
    reasons, flags = evaluate_player(player(preferred_foot="Left"), SEARCH)
    assert [c for c, _ in reasons] == ["pie_excluido"]
    assert "zurdo" in reasons[0][1] and "ya hay zurdos" in reasons[0][1]


def test_ambidiestro_entra():
    assert codes(player(preferred_foot="Both")) == (set(), set())


def test_sin_pie_entra_con_flag_no_se_asume():
    reasons, flags = codes(player(preferred_foot=None))
    assert "pie_excluido" not in reasons and "sin_pie" in flags


def test_sin_bloque_de_pie_no_se_filtra():
    cfg = {k: v for k, v in SEARCH.items() if k != "preferred_foot"}
    reasons, _ = evaluate_player(player(preferred_foot="Left"), cfg)
    assert reasons == []


def test_descarte_manual_por_id_con_motivo():
    reasons, _ = evaluate_player(player(sofascore_id="999"), SEARCH)
    assert reasons == [("exclusion_manual", "descarte manual: ex rival, 2026-12-15")]


def test_descarte_manual_con_varios_ids():
    reasons, _ = codes(player(sofascore_id="555|999"))
    assert reasons == {"exclusion_manual"}


def test_descarte_manual_no_afecta_a_otros():
    assert codes(player(sofascore_id="998")) == (set(), set())


def test_exclusion_de_scouting_se_acumula_con_las_duras():
    reasons, _ = codes(player(preferred_foot="Left", minutes_total=500))
    assert {"pie_excluido", "minutos"} <= reasons


# ---------- Club actual excluido ----------
def test_jugador_del_club_que_busca_queda_afuera():  # caso Costa / Pellegrino
    reasons, _ = codes(player(current_team="Boca Juniors", current_team_id=1))
    assert reasons == {"club_actual_excluido"}


def test_exclusion_de_club_es_dura_no_de_scouting():
    from scouting.rules import SCOUTING_CODES
    assert "club_actual_excluido" not in SCOUTING_CODES


def test_jugo_en_el_club_pero_ya_no_esta_entra():  # caso Weigandt: estadísticas de Boca, hoy en LDU
    reasons, _ = codes(player(current_team="LDU", current_team_id=1))
    assert "club_actual_excluido" not in reasons


# ---------- Parsers ----------
def test_parsers():
    assert parse_positions("DL|DC") == ["DL", "DC"]  # conserva el orden
    assert parse_positions(None) == []
    assert parse_nationalities("ARG,SYR") == {"ARG", "SYR"}
    assert parse_nationalities(float("nan")) == set()


# ---------- Búsqueda por ID en listas manuales (descartes, seguimiento) ----------
def test_find_by_sofascore_id_encuentra_con_varios_ids():
    from scouting.rules import find_by_sofascore_id
    entries = [{"sofascore_id": 913401, "name": "Nehuén Pérez", "reason": "sonó en Boca"}]
    assert find_by_sofascore_id("555|913401", entries)["name"] == "Nehuén Pérez"


def test_find_by_sofascore_id_sin_dato_o_sin_lista():
    from scouting.rules import find_by_sofascore_id
    entries = [{"sofascore_id": 1, "name": "X", "reason": "r"}]
    assert find_by_sofascore_id(None, entries) is None
    assert find_by_sofascore_id("1", None) is None
    assert find_by_sofascore_id("2", entries) is None


def test_seguimiento_no_cambia_ningun_filtro():  # la lista de seguimiento no hace entrar a nadie
    cfg = dict(SEARCH, manual_watchlist=[{"sofascore_id": 100, "name": "X", "reason": "lesión"}])
    assert codes(player(minutes_total=545)) == ({"minutos"}, set())
    reasons, _ = evaluate_player(player(minutes_total=545), cfg)
    assert [c for c, _ in reasons] == ["minutos"]
