# Element quality metrics

The *Mesh quality* section of the Meshing tab rates every tetrahedron with
four metrics. This page explains what each one measures, what a bad value
does to a simulation, and which metric matters for which kind of analysis.

All four metrics are about **shape**, not size: a large and a small
regular tetrahedron score the same. Whether the mesh is fine enough for
your results is a separate question, which you answer with a mesh
convergence study, not with these numbers.

## Overview

| Metric | Ideal (regular tet) | Range | "Poor" in pvp | Typical target |
|---|---|---|---|---|
| Min. dihedral angle | 70.53° | 0° … 70.53° | < 5° | > 10–15° |
| Max. dihedral angle | 70.53° | 70.53° … 180° | > 175° | < 160–165° |
| Scaled Jacobian | 1 | −1 … 1 | < 0.1 | > 0.2–0.3 |
| Radius ratio | 1 | 0 … 1 | < 0.1 | > 0.2–0.3 |

The "Poor" limits are what pvp counts in the *Poor* column. They are
deliberately lenient: below them an element is almost certainly a problem.
The targets in the last column are common rules of thumb for structural
FEM, not hard limits; solver manuals and company guidelines differ.

## Reading the statistics

- **Worst**: the single worst element. One bad element in a region with
  little stress gradient is often harmless. The same element at a notch,
  a contact or a load application point is not.
- **1 % worst**: the value that 99 % of the elements are better than. It
  tells you whether bad elements are rare exceptions or a systematic
  problem of the mesh.
- **Median**: the typical element. fTetWild and Netgen usually produce a
  good median; the tails matter more.
- **Poor**: number of elements beyond the limit above.
- **Inverted**: elements with negative volume. This number should always
  be 0, see [Scaled Jacobian](#scaled-jacobian).

**Clicking a histogram bar** highlights the elements of that bar (in their
quality colours while *Color by quality* is on, otherwise in teal: red
always means poor); the rest of the mesh turns translucent (the opacity is
adjustable, down to hidden) and the camera stays where it is. Shift+click
extends the selection to a range of bars, clicking the selected bar again
clears it. With the clip plane on, the cut moves to the worst selected
element. The element under the mouse pointer is outlined; double-click it
to make it the centre of rotation. Click the bar at the bad end to check
*where* the bad elements are: at a small feature of the geometry, at a thin
wall, or at a place you care about.

## Min. dihedral angle

The smallest angle between two faces of the tet, measured along their
common edge. A regular tet has 70.53° at all six edges.

**What it tells you:** small angles mean a flat or needle-shaped element.
These include *slivers* (four nearly coplanar nodes), *needles* (one very
short edge) and *wedges*. All of them have at least one tiny height
compared to their edge lengths.

**Why it matters:**

- **Conditioning**: the stiffness matrix of a flat element has very large
  and very small entries side by side. Iterative solvers then converge
  slowly or not at all, and direct solvers lose accuracy.
- **Explicit dynamics** (crash, impact, drop tests): the stable time step
  is proportional to the smallest element height. A single sliver can
  force a time step orders of magnitude smaller than the rest of the mesh
  needs, and the run takes that much longer. Check this metric first for
  any explicit analysis.
- **Modal analysis**: very stiff spurious modes and badly conditioned
  eigenproblems.

Check it for explicit dynamics, for iterative solvers on large models, and
generally as a first sanity check.

## Max. dihedral angle

The largest angle between two faces of the tet. 70.53° is ideal; close to
180° means two faces fold almost flat onto each other (a *cap* or a
sliver).

**What it tells you:** this is the angle that limits how well the element
can represent **gradients**. FEM computes strains, stresses and heat
fluxes as derivatives of the displacement or temperature field. When an
angle approaches 180°, the error of these derivatives grows without bound,
even if the element is small. This is known as the *maximum angle
condition*. Displacements can still look fine while stresses at the same
location are wrong.

**Why it matters:**

- **Stress evaluation** (static strength, fatigue, notch stresses): wrong
  peak stresses, typically as isolated hot spots that move when you
  remesh.
- **Thermal analysis**: wrong heat fluxes.
- Any result that is a derivative of the primary unknown.

Check it whenever you read stresses, strains or fluxes, which in
structural mechanics is almost always. Small angles (previous section)
hurt the solver; large angles hurt the results.

## Scaled Jacobian

The element's volume relative to the largest product of the three edge
lengths at one of its corners, scaled so that a regular tet gives 1. pvp
computes it on the corner nodes. Mid-side nodes of exported Tet10 elements
sit on straight edges, so the value also holds for the quadratic
elements.

**What it tells you:**

- **1**: regular tet.
- **Close to 0**: degenerate. The element has almost no volume compared
  to its size; all flat shapes (slivers, caps, needles) end up here.
- **≤ 0**: the element is **inverted**: turned inside out, with negative
  volume. pvp takes the sign relative to the orientation of the whole
  mesh, so this does not depend on the node ordering convention of the
  mesher.

**Why it matters:**

- **Inverted elements** make a solver stop at once ("negative Jacobian",
  "element distorted") or, worse, produce negative stiffness. A mesh with
  inverted elements is not usable.
- **Nonlinear analyses** with large deformations (plasticity, rubber,
  forming, large rotations): elements deform further during the analysis.
  One that starts at 0.05 can invert under load and abort the run, even
  though it was valid at the beginning. Keep a margin here, for example
  > 0.2–0.3 in the regions that deform most.
- It is the metric most solvers and pre-processors check, so it is a good
  number to compare against your solver's own mesh check.

Check it always, to make sure *Inverted* is 0, and with a margin for
nonlinear and large-deformation analyses.

## Radius ratio

Three times the radius of the inscribed sphere divided by the radius of
the circumscribed sphere. It is 1 for the regular tet and goes to 0 for
any kind of degeneration.

**What it tells you:** an overall shape measure. Unlike the dihedral
angles, which each catch particular shapes, the radius ratio reacts to
every kind of bad element: slivers, needles, caps and wedges. It
correlates well with the condition number of the element stiffness
matrix.

**Why it matters:** as a single overall number to compare meshes, for
example two mesher settings or the effect of *Netgen Steps*. If the radius
ratio is good everywhere, the other metrics are rarely a problem. If it is
bad, use the dihedral angles to find out which kind of bad shape it is.

Use it to compare meshes and as a quick overall check.

## Which metric for which analysis

| Analysis | Watch first | Why |
|---|---|---|
| Linear static, stresses | Max. dihedral, Scaled Jacobian | Stress accuracy; no inverted elements |
| Fatigue, notch stresses | Max. dihedral in the notch region | Peak stresses are gradients |
| Nonlinear, large deformation | Scaled Jacobian with margin | Elements must not invert under load |
| Explicit dynamics | Min. dihedral | Smallest height sets the time step |
| Modal / implicit dynamics | Radius ratio, Min. dihedral | Conditioning of the eigenproblem |
| Thermal | Max. dihedral | Heat flux is a gradient |
| Comparing mesh settings | Radius ratio | One overall number |

Whatever the analysis: *Inverted* must be 0.

## Improving a bad mesh

- **fTetWild**: lower *Stop Energy* (better worst elements, slower), raise
  *Max. Iterations* if the energy shown while meshing is still above the
  target when the iterations run out, or set *Netgen Steps* to 1–3 to run
  Netgen's optimizer afterwards.
- **Netgen (CAD)**: more *Optimization Steps*, a lower *Grading*.
- **Geometry**: very small faces, short edges and thin slivers in the
  input force bad elements in every mesher. Removing such features in CAD
  often helps more than any parameter.
- **Local sizes**: a finer mesh at a notch or a thin wall gives the mesher
  room for well-shaped elements there.

### The energy shown while meshing

While fTetWild runs, the status overlay shows the *max energy*. This is
the AMIPS energy of the worst element, the quantity fTetWild optimizes.
It is 3 for a regular tet and grows without bound as elements degenerate.
The run stops when it falls below *Stop Energy* or when *Max. Iterations*
is reached. It is related to the metrics above but not the same: always
judge the final mesh by the metrics in the *Mesh quality* section.

## Planned additions

Element size (smallest height, edge lengths), size jumps between
neighbouring tets and the Jacobian of curved Tet10 elements are not rated
yet; see [planned/quality_metrics.md](planned/quality_metrics.md).
