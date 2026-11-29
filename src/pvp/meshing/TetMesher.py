from dataclasses import dataclass, field
from typing import Callable, Optional, Protocol
import numpy as np


@dataclass
class ParamSpec:
    name: str
    label: str
    default: float
    min_value: float
    max_value: float
    step: float = 0.001          # linear step of the UI spin box
    tooltip: str = ""
    relative_steps: bool = False # spin box steps by a percentage of the value (lengths)


@dataclass
class MeshingResult:
    vertices: np.ndarray    # (N, 3) float
    triangles: np.ndarray   # (M, 3) int — outer surface
    tetrahedra: np.ndarray  # (K, 4) int
    # How each mesher run went (one per body when meshed separately);
    # mesher-specific dicts, see FTetWildMesher.run_summary
    runs: list = field(default_factory=list)


# Progress callback: (stage_label, fraction, max_energy, v_num, t_num).
# fraction is in [0, 1] when known or float('nan') for indeterminate.
# max_energy is NaN and v_num / t_num are -1 outside the main optimization
# phase (where metrics aren't available).
ProgressFn = Callable[[str, float, float, int, int], None]


class TetMesher(Protocol):
    name: str

    def param_schema(self, bbox_diagonal: float | None = None) -> list[ParamSpec]:
        """Return the parameter schema. When a bbox diagonal (in model units)
        is given, absolute-unit parameters get sensible defaults for that
        geometry."""
        ...

    def mesh(self, vertices: np.ndarray, triangles: np.ndarray,
             params: dict,
             progress: Optional[ProgressFn] = None) -> MeshingResult: ...

    # Optional: presets(bbox_diagonal) -> [(key, label, {param: value})],
    # complete parameter sets for the meshing tab's preset dropdown
