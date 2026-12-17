"""Tests de src/scouting/projects.py: de qué proyecto es un YAML y dónde escribe sus salidas."""

from pathlib import Path

from scouting.projects import output_dirs, project_of

ROOT = Path("C:/repo")   # no se toca el disco: solo se calculan rutas


def test_yaml_de_un_proyecto():
    assert project_of(Path("config/projects/di_lollo/busqueda.yaml"), ROOT) == "di_lollo"


def test_ruta_absoluta_tambien_funciona():
    assert project_of(ROOT / "config/projects/ascenso/rol.yaml", ROOT) == "ascenso"


def test_yaml_fuera_de_projects_no_tiene_proyecto():
    assert project_of(Path("config/leagues.yaml"), ROOT) is None


def test_yaml_suelto_en_projects_no_es_proyecto():   # tiene que estar dentro de una carpeta
    assert project_of(Path("config/projects/suelto.yaml"), ROOT) is None


def test_salidas_en_subcarpeta_del_proyecto():
    exports, reports = output_dirs(Path("config/projects/di_lollo/rol.yaml"), ROOT)
    assert exports == ROOT / "exports" / "di_lollo"
    assert reports == ROOT / "reports" / "di_lollo"


def test_sin_proyecto_salidas_en_la_raiz():
    exports, reports = output_dirs(Path("otra/carpeta/busqueda.yaml"), ROOT)
    assert (exports, reports) == (ROOT / "exports", ROOT / "reports")
