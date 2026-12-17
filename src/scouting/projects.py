"""Proyectos: cada caso de scouting vive en config/projects/<proyecto>/ (búsqueda + rol)
y escribe sus salidas en exports/<proyecto>/ y reports/<proyecto>/.

El proyecto se deduce de la carpeta del YAML, así no hay que repetirlo dentro del archivo.
Un YAML fuera de config/projects/ escribe en exports/ y reports/ directamente (sin subcarpeta).
"""

from pathlib import Path

PROJECTS_SUBDIR = Path("config") / "projects"


def project_of(config_path: Path, root: Path) -> str | None:
    """Nombre del proyecto (carpeta dentro de config/projects/) o None si el YAML no está ahí."""
    path = Path(config_path)
    if not path.is_absolute():
        path = root / path
    try:
        rel = path.resolve().relative_to((root / PROJECTS_SUBDIR).resolve())
    except ValueError:
        return None
    return rel.parts[0] if len(rel.parts) >= 2 else None


def output_dirs(config_path: Path, root: Path) -> tuple[Path, Path]:
    """(carpeta de exports, carpeta de reports) para el proyecto del YAML."""
    project = project_of(config_path, root)
    exports, reports = root / "exports", root / "reports"
    if project:
        return exports / project, reports / project
    return exports, reports
