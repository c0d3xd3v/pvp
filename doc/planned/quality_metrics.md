# Planned quality metrics

The four metrics in the *Mesh quality* section (min./max. dihedral angle,
scaled Jacobian, radius ratio, see [../quality_metrics.md](../quality_metrics.md))
rate the **shape** of each tet on its own. They miss element size, jumps in
size between neighbours, and the shape of curved quadratic elements.
Candidates, by practical value:

## Element size: min. height and edge lengths

- **Min. height per tet** (the smallest distance of a node from its
  opposite face) rather than the min. edge length: the stable time step of
  explicit solvers follows the element's characteristic length, which for a
  tet is its smallest height (LS-DYNA, for example, uses volume / largest
  face area, which is proportional to it). A sliver can have long edges and
  still a tiny height.
- **Edge lengths** (min / max over the mesh and per tet): a quick check
  whether thin walls get enough elements through the thickness (2–3 at
  least for bending).
- Optional: a **time step estimate** Δt ≈ h_min / c with
  c = √(E / ρ) from user-entered material data, with the tets that limit it
  highlighted like a selected histogram bar.

Cheap (NumPy over all tets, like the existing metrics) and not available
from the shape metrics at all.

## Size jumps between neighbours: volume ratio

Per tet the largest volume ratio to a neighbour across a shared face
(≥ 1, 1 = same size). Abrupt transitions cause artificial stress jumps
and wave reflections (dynamics, acoustics) even when every tet on its own
is well shaped. This is the only one of the candidates that looks at
neighbours. Face adjacency is a sort over the four faces of all tets, so
it is cheap as well. Relevant now that local sizes create graded regions.

Typical limit: neighbour volume ratio below roughly 3–10, depending on the
application.

## Aspect ratio

The most familiar number for engineers ("this element is 15 times longer
than it is thick") and the one many solver mesh checks report. The usual
normalized tet definition (circumradius / (3 · inradius), as in the Verdict
library) is exactly 1 / radius ratio, so it adds no information. It would
be a second display of the radius ratio, not a new metric. Other tools use
other definitions (longest edge / smallest height, longest / shortest
edge), so the formula has to be stated next to the value.

## Curved Tet10 Jacobian

The scaled Jacobian evaluated at the integration points (or mid-side
nodes) of quadratic tets. Only relevant once mid-side nodes are projected
onto the curved CAD geometry: today the Tet10 export puts them on straight
edges, where the corner value is exact. With projected nodes, a tet that is
fine at its corners can invert near a strongly curved face and stop the
solver. Plan this together with mid-side node projection, not before.
