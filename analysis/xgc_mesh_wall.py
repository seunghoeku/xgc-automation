"""Wall-node indices of an XGC mesh file with the index base detected from the triangulation.

`grid_wall_nodes` in xgc.mesh.bp is written zero-based by the C++ I/O (devel202609 and later) but was one-based in the
older Fortran output. Subtracting 1 blindly shifts every wall node by one (the surface-end nodes become interior nodes).
The mesh boundary (edges that belong to exactly one triangle) decides which base is right."""
import numpy as np
from collections import Counter

def boundary_nodes(tri):
    tri = np.asarray(tri); tri = tri - tri.min(); count = Counter()
    for a, b, c in tri:
        for u, v in ((a, b), (b, c), (c, a)): count[(min(u, v), max(u, v))] += 1
    return set(int(x) for k, v in count.items() if v == 1 for x in k)

def wall_nodes0(f):
    """zero-based wall-node indices from an open adios2.FileReader of xgc.mesh.bp"""
    wall = np.asarray(f.read("grid_wall_nodes")).reshape(-1); bnodes = boundary_nodes(f.read("nd_connect_list"))
    for base in (0, 1):
        if set((wall - base).tolist()) == bnodes: return wall - base
    raise ValueError("grid_wall_nodes matches the mesh boundary with neither 0- nor 1-based indexing")

def wall_nodes0_path(path):
    import adios2
    with adios2.FileReader(path) as f: return wall_nodes0(f)
