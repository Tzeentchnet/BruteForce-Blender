"""Decoding ``animations-*.chnl`` channels and posing models with them.

A channel is a range of the library's ``.chnl`` file. Uniform channels hold
``num-frames`` values ``#f63f0f49`` seconds apart; keyed channels hold
``(f32 time, value)`` pairs. Rotations are compressed quaternions (three
int16/32767 components x, y, z; w = +sqrt(1 - x^2 - y^2 - z^2)).

A motion's targets name a part and a channel. Values are *absolute* local
transforms of the part: ``T((position or parent-point) + child-point) R(q)``.
"""

from dataclasses import dataclass

import numpy as np

from . import FormatError
from .assets import hash_of
from .names import name_hash
from .xform import BONE_AXES, BONE_AXES_INV, make_continuous, matrix_to_quat, quat_to_matrix

H_INTERVAL = 0xF63F0F49
FRAME_UNIFORM = 0xF8B95953
FRAME_KEYED = 0x00AD833C
DATA_QUAT = 0x06677BCB
DATA_POSITION = 0xF36D8810
DATA_POSITION_QUAT = 0x06901441
TARGET_PART = 0x1E2160B3
_VALUE_SIZE = {DATA_QUAT: 6, DATA_POSITION: 12, DATA_POSITION_QUAT: 18}


@dataclass
class Track:
    times: np.ndarray
    quats: np.ndarray | None = None      # (n, 4) wxyz
    positions: np.ndarray | None = None  # (n, 3)


def _quats(raw):
    xyz = raw.copy().view("<i2").astype(np.float64).reshape(-1, 3) / 32767.0
    w = np.sqrt(np.clip(1.0 - np.sum(xyz * xyz, axis=1), 0.0, 1.0))
    return np.concatenate([w[:, None], xyz], axis=1)


def decode_channel(channel_attrs, chnl):
    """A :class:`Track`, or None for channels that are not transforms."""
    a = channel_attrs
    data_type = hash_of(a.get(name_hash("data-type")))
    frame_type = hash_of(a.get(name_hash("frame-type")))
    size = _VALUE_SIZE.get(data_type)
    if size is None or frame_type not in (FRAME_UNIFORM, FRAME_KEYED):
        return None
    count = int(a.get(name_hash("num-frames")) or 0)
    offset = int(a.get(name_hash("offset")) or 0)
    keyed = frame_type == FRAME_KEYED
    stride = size + (4 if keyed else 0)
    if count <= 0:
        return None
    if offset < 0 or offset + count * stride > len(chnl):
        raise FormatError("channel passes the end of the .chnl")
    rows = np.frombuffer(chnl, np.uint8, count * stride, offset).reshape(count, stride)
    if keyed:
        times = rows[:, :4].copy().view("<f4")[:, 0].astype(np.float64)
        values = rows[:, 4:]
    else:
        interval = float(a.get(H_INTERVAL) or 1.0 / 30.0)
        times = np.arange(count) * interval
        values = rows
    track = Track(times)
    if data_type == DATA_QUAT:
        track.quats = _quats(values)
    elif data_type == DATA_POSITION:
        track.positions = values.copy().view("<f4").reshape(-1, 3).astype(np.float64)
    else:
        track.positions = values[:, :12].copy().view("<f4").reshape(-1, 3).astype(np.float64)
        track.quats = _quats(values[:, 12:18])
    return track


def _merge(first, second):
    """Combine a rotation track and a position track of one part."""
    if first.quats is None:
        first, second = second, first
    if second is None or second.positions is None or first.positions is not None:
        return first
    times = np.union1d(first.times, second.times)
    return Track(times, _sample_quats(first, times), _sample_positions(second, times))


def _sample_positions(track, times):
    if len(track.times) == 1:
        return np.repeat(track.positions, len(times), axis=0)
    return np.stack([np.interp(times, track.times, track.positions[:, i])
                     for i in range(3)], axis=1)


def _sample_quats(track, times):
    if len(track.times) == 1:
        return np.repeat(track.quats, len(times), axis=0)
    q = make_continuous(track.quats)
    out = np.stack([np.interp(times, track.times, q[:, i]) for i in range(4)], axis=1)
    return out / np.linalg.norm(out, axis=1, keepdims=True)


def motion_tracks(library, motion):
    """``{part name hash: Track}`` for one motion; undecodable channels are
    left out."""
    tracks = {}
    for target_type, part, channel in motion.targets:
        if target_type != TARGET_PART or channel not in library.channels:
            continue
        a, chnl = library.channels[channel]
        try:
            track = decode_channel(a, chnl)
        except FormatError:
            track = None
        if track is None:
            continue
        tracks[part] = _merge(tracks[part], track) if part in tracks else track
    return tracks


def pose_keys(rest_local, child_point, track):
    """Blender pose-bone keys for one part.

    Returns ``(times, quats, locations)`` where the quaternions (wxyz) and
    locations are the bone's ``matrix_basis`` in Blender's bone frame
    (``bind @ BONE_AXES``): ``S^-1 rest_local^-1 anim_local S``.
    """
    n = len(track.times)
    anim = np.tile(np.eye(4), (n, 1, 1))
    rotation = (quat_to_matrix(track.quats) if track.quats is not None
                else np.tile(rest_local[:3, :3], (n, 1, 1)))
    anim[:, :3, :3] = rotation
    cp = np.asarray(child_point, np.float64)
    if track.positions is not None:
        # A position channel replaces the parent point; the child-point
        # offset stays (rigid compounds' channels start at 0).
        anim[:, :3, 3] = track.positions + cp
    else:
        anim[:, :3, 3] = rest_local[:3, 3]
    basis = BONE_AXES_INV @ np.linalg.inv(rest_local) @ anim @ BONE_AXES
    quats = make_continuous(matrix_to_quat(basis[:, :3, :3]))
    return track.times, quats, basis[:, :3, 3]


def match_bones(motion_sets, part_names):
    """The motion sets sharing most part names with a model, best first."""
    names = set(part_names)
    scored = []
    for set_name, motions in motion_sets.items():
        targeted = {part for motion in motions[:8]
                    for kind, part, _ in motion.targets if kind == TARGET_PART}
        if not targeted:
            continue
        overlap = len(targeted & names) / len(targeted)
        if overlap >= 0.9:
            scored.append((overlap, set_name))
    return [name for _, name in sorted(scored, reverse=True)]


def motion_sets_for(library, archetype_name, part_names):
    """Motion sets that animate an archetype, best first: those its object
    types name, one named like the archetype, else sets matching its parts."""
    found = []
    for info in library.objecttypes.values():
        if info["archetype"] == archetype_name and info["motion"]:
            set_name = library.motion_sequences.get(info["motion"])
            if set_name in library.motion_sets:
                found.append(set_name)
    if archetype_name in library.motion_sets:
        found.append(archetype_name)
    if not found:
        found += match_bones(library.motion_sets, part_names)
    return list(dict.fromkeys(found))
