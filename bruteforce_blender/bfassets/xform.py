"""Small NumPy transform helpers (column vectors, 4x4 matrices).

Quaternions are ``(w, x, y, z)``, the order the game's descriptors use.
"""

import numpy as np

# Game space (right-handed, Y up, characters facing -Z) to Blender
# (right-handed, Z up): (x, y, z) -> (x, -z, y). A pure rotation.
GAME_TO_BLENDER = np.array([[1, 0, 0, 0],
                            [0, 0, -1, 0],
                            [0, 1, 0, 0],
                            [0, 0, 0, 1]], np.float64)
BLENDER_TO_GAME = GAME_TO_BLENDER.T.copy()

# Blender bones point along their local +Y; the game's bones point along
# local -X. A bone's Blender frame is (bind matrix) @ BONE_AXES.
BONE_AXES = np.array([[0, -1, 0, 0],
                      [1, 0, 0, 0],
                      [0, 0, 1, 0],
                      [0, 0, 0, 1]], np.float64)
BONE_AXES_INV = BONE_AXES.T.copy()


def quat_to_matrix(q):
    """``(..., 4)`` wxyz quaternions to ``(..., 3, 3)`` rotation matrices."""
    q = np.asarray(q, np.float64)
    q = q / np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-12)
    w, x, y, z = np.moveaxis(q, -1, 0)
    return np.stack([
        np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)], -1),
        np.stack([2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)], -1),
        np.stack([2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)], -1),
    ], -2)


def matrix_to_quat(m):
    """``(..., 3, 3)`` rotation matrices to wxyz quaternions (w >= 0)."""
    m = np.asarray(m, np.float64)
    shape = m.shape[:-2]
    m = m.reshape(-1, 3, 3)
    out = np.empty((len(m), 4))
    trace = m[:, 0, 0] + m[:, 1, 1] + m[:, 2, 2]
    diag = np.stack([m[:, 0, 0], m[:, 1, 1], m[:, 2, 2]], 1)
    pick = np.where(trace > 0, -1, np.argmax(diag, 1))
    for case in (-1, 0, 1, 2):
        sel = pick == case
        if not sel.any():
            continue
        r = m[sel]
        if case == -1:
            s = np.sqrt(np.maximum(trace[sel] + 1, 1e-12)) * 2
            q = [0.25 * s, (r[:, 2, 1] - r[:, 1, 2]) / s,
                 (r[:, 0, 2] - r[:, 2, 0]) / s, (r[:, 1, 0] - r[:, 0, 1]) / s]
        elif case == 0:
            s = np.sqrt(np.maximum(1 + r[:, 0, 0] - r[:, 1, 1] - r[:, 2, 2], 1e-12)) * 2
            q = [(r[:, 2, 1] - r[:, 1, 2]) / s, 0.25 * s,
                 (r[:, 0, 1] + r[:, 1, 0]) / s, (r[:, 0, 2] + r[:, 2, 0]) / s]
        elif case == 1:
            s = np.sqrt(np.maximum(1 + r[:, 1, 1] - r[:, 0, 0] - r[:, 2, 2], 1e-12)) * 2
            q = [(r[:, 0, 2] - r[:, 2, 0]) / s, (r[:, 0, 1] + r[:, 1, 0]) / s,
                 0.25 * s, (r[:, 1, 2] + r[:, 2, 1]) / s]
        else:
            s = np.sqrt(np.maximum(1 + r[:, 2, 2] - r[:, 0, 0] - r[:, 1, 1], 1e-12)) * 2
            q = [(r[:, 1, 0] - r[:, 0, 1]) / s, (r[:, 0, 2] + r[:, 2, 0]) / s,
                 (r[:, 1, 2] + r[:, 2, 1]) / s, 0.25 * s]
        out[sel] = np.stack(q, 1)
    out *= np.where(out[:, :1] < 0, -1.0, 1.0)
    out /= np.linalg.norm(out, axis=1, keepdims=True)
    return out.reshape(shape + (4,))


def make_continuous(quats):
    """Flip signs so consecutive quaternions stay in the same hemisphere."""
    q = np.array(quats, np.float64)
    for i in range(1, len(q)):
        if np.dot(q[i], q[i - 1]) < 0:
            q[i] = -q[i]
    return q


def translation(t):
    m = np.eye(4)
    m[:3, 3] = t
    return m


def compose(position=(0, 0, 0), quat=(1, 0, 0, 0)):
    m = np.eye(4)
    m[:3, :3] = quat_to_matrix(quat)
    m[:3, 3] = position
    return m


def joint_local(parent_point, orientation, child_point):
    """A joint's child transform: T(parent-point + child-point) R(orientation).

    The child-point is the child's offset in the parent's space, not a pivot
    in the child's space: the parts of trees and other rigid compounds only
    fit together this way (checked on all 194 on the disc)."""
    offset = np.asarray(parent_point, float) + np.asarray(child_point, float)
    return compose(offset, orientation)


def row_transform(values):
    """A 12-float descriptor transform (3x3 rows, then translation; row
    vectors) as a column-vector 4x4 matrix."""
    v = np.asarray(values, np.float64)
    m = np.eye(4)
    m[:3, :3] = v[:9].reshape(3, 3).T
    m[:3, 3] = v[9:12]
    return m


def inverse_bind_to_global(values):
    """A part's 12-float inverse bind matrix (``#e4b822af``) as its global
    bind transform."""
    v = np.asarray(values, np.float64).reshape(4, 3)
    r, t = v[:3], v[3]
    m = np.eye(4)
    m[:3, :3] = r.T
    m[:3, 3] = -t @ r
    return m


def to_blender(matrix):
    """A game-space transform as a Blender-space transform."""
    return GAME_TO_BLENDER @ matrix @ BLENDER_TO_GAME


def points_to_blender(points):
    p = np.asarray(points)
    return np.stack([p[:, 0], -p[:, 2], p[:, 1]], 1)
