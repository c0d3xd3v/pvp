# Workflow

From an input geometry to an exported volume mesh with named boundaries.
The sidebar opens with the gear icon in the top-left corner; its toolbar
holds open, save and export.

## 1. Open the input

Folder icon in the toolbar, drag & drop onto the window, or pass the file
on the command line.

| Input | Formats | Notes |
|---|---|---|
| Triangle surface | `.stl`, `.obj` | Have no units: a dialog asks for the source unit and scales to millimetres |
| CAD | `.step`, `.stp`, `.iges`, `.igs` | Read in mm and tessellated; boundaries are picked per CAD face |
| Volume mesh | `.vol` (Netgen), `.msh` (Gmsh) | Boundary names in the file are kept |
| Result | `.vtk` | Surface with point fields, see [Results](#results) |
| Project | `.pvp` | Everything saved before, see [Save](#6-save-the-project) |

## 2. Input Data tab

Shows the file, vertex and triangle counts, and whether the surface is
closed. Each connected component is listed as a *Part* with a dot: green =
closed, orange = open (hover for the number of open edges). Only the
checked parts are meshed; unchecked ones are drawn translucent and can be
switched back on there.

## 3. Boundaries tab

Create boundary conditions and assign surface regions to them:

- With a boundary selected, hovering highlights the region a click would
  paint. Left-click paints it into the active boundary; right-click
  removes it from whatever boundary it was in.
- *Pick angle* sets the largest angle between neighbouring triangle
  normals that still counts as one region. On CAD input a click selects a
  whole CAD face instead.
- **Ctrl+Z** / **Ctrl+Shift+Z** undo and redo boundary edits.

Boundaries assigned before meshing are carried over to the new surface,
so the order of steps 3 and 4 does not matter.

## 4. Meshing tab

**Mesh settings**

- *Mesher*:
  - **FloatTetwild** (fTetWild) rebuilds the mesh from the triangles within
    a tolerance. It is robust for broken, self-intersecting or
    triangulated input.
  - **Netgen (CAD)** (only offered for STEP/IGES input) meshes the CAD
    geometry itself, with exact edges and element sizes that follow the
    curvature. It needs clean solids.
- *Preset*: Coarse, Medium or Fine. Fills in all parameters, scaled to the
  model size. Each parameter has a tooltip; the most important ones are:
  - fTetWild: *Edge Length (mm)* is the target edge length (default 5 % of
    the bounding-box diagonal). *Epsilon (mm)* is how far the tet surface
    may deviate from the input (smaller = more surface detail, more tets).
    *Stop Energy* / *Max. Iterations* control the optimization. *Netgen
    Steps* runs Netgen's optimizer afterwards.
  - Netgen: *Max. Edge (mm)*, *Grading* (how fast sizes may change),
    *Curvature Safety* (elements per radius on curved faces).
- *Parts* (more than one part checked):
  - **Conforming** makes one mesh with shared nodes on contact faces and
    one element set per part.
  - **Separate** meshes each part on its own, with duplicate nodes on
    contact faces (couple them in the solver, e.g. `*TIE`).

**Local sizes**: *Add points*, then click on the surface to refine the
mesh around those points. Set one size for all points or a size per
point. *Growth rate* sets how fast the edge length grows away from a
point.

Press **Run**. The status overlay in the top-right corner shows the stage,
elapsed time and, for fTetWild, the current worst element energy and the
node/tet counts. **Cancel** stops the run.

**Mesh quality**: after meshing, a histogram and statistics (worst, 1 %
worst, median, number of poor and inverted tets) for the chosen metric.
*Color by quality* colours the tets from red (bad) to green (good), with a
colour bar at the right edge that marks the poor limit and where this
mesh's min and max lie. Clicking a histogram bar highlights its tets (in their quality colours, or
teal without *Color by quality*) and makes the rest of the mesh
translucent; Shift+click selects a range of bars, and the line below the
histogram shows the selected range, its tet count and share. Hovering a
highlighted tet outlines it; double-clicking it centres the view on it. What each metric means is explained in
[quality_metrics.md](quality_metrics.md).

## 5. Export

Download icon in the toolbar. Writes the volume mesh plus its boundary
faces:

- Netgen `.vol`
- Gmsh `.msh` (v2 or v4 ASCII)
- CalculiX or Abaqus `.inp`

Every face carries the name of its boundary; unassigned faces are written
as `default`. Tet10 (quadratic) elements are optional for the formats
that support them (`.msh`, `.inp`). With several parts, each part gets its
own element set.

## 6. Save the project

Disk icon in the toolbar. Writes a `.pvp` file (HDF5) with the original
input file, surface, boundaries, volume mesh and mesher parameters. Open
it again like any other file.

## Results

Opening a `.vtk` result shows its point fields: pick a scalar field to
colour by, and animate vector fields such as displacements.

## View

- Left-drag rotates, middle-drag pans, the mouse wheel zooms, and a
  double-click centres the view on the picked point.
- The orientation gizmo in the lower-right corner snaps the camera to the
  ±X / ±Y / ±Z views.
- Sidebar switches: *show element edges* and *clip plane*. While the clip
  plane is on, an overlay at the top centre sets its normal (±x / ±y / ±z),
  and left-drag in the view moves the plane. In the Meshing tab the clip
  plane cuts whole tets, so you can look at the inside of the volume mesh.
