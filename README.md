# pvp

**pre / view / post** — a viewer for pre- and post-processing of FEM
simulations (structural mechanics and dynamics).

- Load surface meshes (`.stl`, `.obj`), CAD files (`.step`, `.iges`),
  volume meshes (`.vol`, `.msh`) and results (`.vtk`)
- Tetrahedral meshing with [fTetWild](https://github.com/wildmeshing/fTetWild)
  (robust on any triangle surface) or [Netgen](https://ngsolve.org) (directly
  on the CAD geometry), several parts conforming or separate, local mesh
  sizes around points
- Mesh quality view: histogram, colouring by element quality, jump to the
  worst elements
- Define boundary conditions by clicking surface faces (or CAD faces), with
  a hover preview and undo/redo
- Export the volume mesh with boundary-condition labels (Netgen `.vol`,
  Gmsh `.msh`, CalculiX/Abaqus `.inp`, optionally with Tet10 elements)
- Save everything as a single project file (`.pvp`)
- Result visualisation (scalar fields, displacement animation)

Built with Python, PySide6 (Qt Quick, Material Dark style) and VTK.

## Download

Ready-to-run builds for **Windows** and **Linux** are attached to each
[release](https://github.com/c0d3xd3v/pvp/releases): unpack the archive and
start `pvp` (Linux) or `pvp.exe` (Windows). No install step, no Python
needed on the target machine.

Builds of the latest `master` are available as artifacts of the
[build workflow](https://github.com/c0d3xd3v/pvp/actions/workflows/build.yml).

The Linux build needs a distribution at least as new as Ubuntu 22.04 (it
uses the system's C++ runtime and graphics drivers) and runs through X11
(XWayland on Wayland desktops).

## Documentation

- [Workflow](doc/workflow.md): from the input geometry to the exported mesh,
  step by step
- [Element quality metrics](doc/quality_metrics.md): what scaled Jacobian,
  dihedral angles and radius ratio tell you, and which to watch for which
  analysis
- [Building from source](doc/building.md): system packages, Python
  dependencies, packaging and the test suite, for developers

## Project status

**0.1.0-alpha** — the pre-processing chain (surface or CAD → tet mesh →
boundaries → export) works end to end, but expect rough edges and breaking changes,
including in the project file format.

### Roadmap

- **Gmsh as an optional additional mesher**: used when installed
  (`pip install gmsh`), not shipped in the release packages because Gmsh is
  GPL-licensed.

## License

pvp is licensed under the [Mozilla Public License 2.0](LICENSE) (MPL-2.0).

In short: you may use pvp for any purpose, including commercial and
closed-source projects, and combine it with code under other licenses. If
you distribute modified versions of pvp's own files, those modifications
must be made available under the MPL-2.0 as well. That way, improvements
find their way back into the project.

Third-party components keep their own licenses, e.g. fTetWild and libigl
(MPL-2.0), Qt/PySide6 (LGPLv3), Netgen/NGSolve (LGPL-2.1), VTK (BSD).
