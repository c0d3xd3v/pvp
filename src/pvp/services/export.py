"""Volume-mesh export: the project's tets + boundary partitions as an
ExportMesh, written in one of the formats of fileio/formats.py."""
from dataclasses import dataclass

import numpy as np

from pvp.fileio.export_model import BCGroup, ExportMesh
from pvp.fileio.formats import EXPORT_FORMATS
from pvp.model.partitions import Partitions
from pvp.model.project import Project

DEFAULT_GROUP = "default"   # unassigned triangles; read back as unassigned


def collect_bc_groups(partitions: Partitions, n_triangles: int,
                      ids: np.ndarray | None = None) -> list[BCGroup]:
    """One group per non-empty partition. Every triangle must end up in some
    group, otherwise the exported surface has holes; unassigned triangles go
    into a "default" group. ids: partition id per triangle (default: the
    partitions' own, i.e. triangles of the surface)."""
    if ids is None:
        ids = partitions.ids_per_cell()
    if ids is None:
        return [BCGroup(DEFAULT_GROUP, np.arange(n_triangles, dtype=np.int64))]
    if len(ids) != n_triangles:
        raise ValueError(f"surface has {len(ids)} triangles but the volume mesh "
                         f"boundary has {n_triangles}; they must be the same surface")
    groups = []
    assigned = np.zeros(n_triangles, dtype=bool)
    for p in partitions.all():
        faces = np.flatnonzero(ids == p.id)
        if faces.size:
            groups.append(BCGroup(p.name, faces.astype(np.int64)))
            assigned[faces] = True
    unassigned = np.flatnonzero(~assigned)
    if unassigned.size:
        groups.append(BCGroup(DEFAULT_GROUP, unassigned.astype(np.int64)))
    return groups


def region_name(component: int) -> str:
    """Export name of a body, matching "Part n" in the Input Data tab."""
    return f"Part_{component + 1}"


def build_export_mesh(project: Project) -> ExportMesh:
    vol = project.volume
    regions, names = None, []
    if project.volume_regions is not None:
        labels, regions = np.unique(project.volume_regions, return_inverse=True)
        names = [region_name(int(c)) for c in labels]
    return ExportMesh(nodes=vol.vertices, tets=vol.tetrahedra, surface_tri=vol.triangles,
                      bc_groups=collect_bc_groups(project.partitions, len(vol.triangles),
                                                  project.volume_partition_ids()),
                      regions=regions, region_names=names)


def export_summary(project: Project) -> dict:
    """Numbers shown in the export dialog."""
    if not project.can_export_volume():
        return {"boundaries": 0, "unassigned": 0, "tets": 0}
    try:
        groups = collect_bc_groups(project.partitions, len(project.volume.triangles),
                                   project.volume_partition_ids())
    except ValueError:
        groups = []
    return {"boundaries": sum(g.name != DEFAULT_GROUP for g in groups),
            "unassigned": sum(len(g.triangles) for g in groups if g.name == DEFAULT_GROUP),
            "tets": len(project.volume.tetrahedra)}


@dataclass
class ExportJob:
    """Everything needed to write an export, detached from the project."""
    path: str              # with the format's extension
    format_key: str
    quadratic: bool
    mesh: ExportMesh


def prepare_export(project: Project, path: str, format_key: str,
                   quadratic: bool = False) -> ExportJob:
    """Validate and snapshot (GUI thread, fast). Raises on errors."""
    fmt = EXPORT_FORMATS.get(format_key)
    if fmt is None:
        raise ValueError(f"Unknown export format: {format_key!r}")
    if not project.can_export_volume():
        raise ValueError("No volume mesh to export.")
    if not path.endswith(fmt.ext):
        path += fmt.ext
    return ExportJob(path, format_key, bool(quadratic and fmt.quadratic), build_export_mesh(project))


def write_export(job: ExportJob) -> ExportJob:
    """Write the file (any thread, the slow part). Raises on errors."""
    fmt = EXPORT_FORMATS[job.format_key]
    if fmt.quadratic:
        fmt.writer(job.path, job.mesh, quadratic=job.quadratic)
    else:
        fmt.writer(job.path, job.mesh)
    return job


def export_volume(project: Project, path: str, format_key: str, quadratic: bool = False) -> tuple[str, ExportMesh]:
    """Write the volume mesh; returns the path actually written (extension
    added if missing) and the exported mesh. Raises on errors."""
    job = write_export(prepare_export(project, path, format_key, quadratic))
    return job.path, job.mesh
