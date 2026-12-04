"""Decoding ``textures-*.tex`` payloads into RGBA pixels.

Each ``optimized-texture`` entry of a texture library names a range of the
library's ``.tex`` file and an Xbox ``D3DFORMAT``. The range holds the full
mip chain, largest level first; only level 0 is decoded here.

* Uncompressed formats (``L8``, ``A8``, ``P8``, ``A8R8G8B8``, ``X8R8G8B8``)
  are stored swizzled (Morton order), like every swizzled Xbox texture.
* ``DXT1``, ``DXT2/3`` and ``DXT4/5`` are stored as plain 4x4 blocks.
* ``LIN_*`` formats are linear rows.
* ``P8`` textures are the game's palettised normal maps. Their palette is not
  in the data files: the game copies 256 BGRA entries from its executable
  (guest VA ``0x3BA968``). :func:`xbe_normal_palette` reads it from the
  user's own ``default.xbe``.

Formats not listed (cube maps, negative codes, depth formats) raise
:class:`FormatError`. Pixel rows are returned top row first, as
``float32`` RGBA in ``0..1`` with shape ``(height, width, 4)``.
"""

import struct

import numpy as np

from . import FormatError

L8, A8R8G8B8, X8R8G8B8, P8 = 0x00, 0x06, 0x07, 0x0B
DXT1, DXT3, DXT5 = 0x0C, 0x0E, 0x0F
LIN_A8R8G8B8, LIN_X8R8G8B8, A8, LIN_A8 = 0x12, 0x1E, 0x19, 0x1F
LIN_L8 = 0x13

FORMAT_NAMES = {
    L8: "L8", A8R8G8B8: "A8R8G8B8", X8R8G8B8: "X8R8G8B8", P8: "P8",
    DXT1: "DXT1", DXT3: "DXT2/3", DXT5: "DXT4/5", LIN_A8R8G8B8: "LIN_A8R8G8B8",
    LIN_X8R8G8B8: "LIN_X8R8G8B8", A8: "A8", LIN_A8: "LIN_A8", LIN_L8: "LIN_L8",
}
_BYTES_PER_PIXEL = {
    L8: 1, A8: 1, P8: 1, A8R8G8B8: 4, X8R8G8B8: 4,
    LIN_A8R8G8B8: 4, LIN_X8R8G8B8: 4, LIN_A8: 1, LIN_L8: 1,
}
_SWIZZLED = {L8, A8, P8, A8R8G8B8, X8R8G8B8}
_BLOCK_BYTES = {DXT1: 8, DXT3: 16, DXT5: 16}

NORMAL_PALETTE_VA = 0x3BA968
MAX_DIMENSION = 4096


def supported(fmt):
    return fmt in _BYTES_PER_PIXEL or fmt in _BLOCK_BYTES


def level0_size(fmt, width, height):
    if fmt in _BLOCK_BYTES:
        return max(1, (width + 3) // 4) * max(1, (height + 3) // 4) * _BLOCK_BYTES[fmt]
    return width * height * _BYTES_PER_PIXEL[fmt]


# -- swizzle -----------------------------------------------------------------

def _swizzle_masks(width, height):
    mask_x = mask_y = 0
    bit = mask_bit = 1
    while bit < width or bit < height:
        if bit < width:
            mask_x |= mask_bit
            mask_bit <<= 1
        if bit < height:
            mask_y |= mask_bit
            mask_bit <<= 1
        bit <<= 1
    return mask_x, mask_y


def _deposit(values, mask):
    """Scatter the low bits of ``values`` into the set bits of ``mask``."""
    out = np.zeros_like(values)
    src = 0
    bit = 0
    while mask >> bit:
        if (mask >> bit) & 1:
            out |= ((values >> src) & 1) << bit
            src += 1
        bit += 1
    return out


def unswizzle_order(width, height):
    """Index array mapping linear (row-major) pixels to swizzled storage."""
    mask_x, mask_y = _swizzle_masks(width, height)
    xs = _deposit(np.arange(width, dtype=np.int64), mask_x)
    ys = _deposit(np.arange(height, dtype=np.int64), mask_y)
    return (ys[:, None] | xs[None, :]).reshape(-1)


# -- block compression ---------------------------------------------------------

def _rgb565(values):
    values = values.astype(np.uint32)
    r = (values >> 11) & 0x1F
    g = (values >> 5) & 0x3F
    b = values & 0x1F
    return np.stack([(r * 527 + 23) >> 6, (g * 259 + 33) >> 6,
                     (b * 527 + 23) >> 6], axis=-1).astype(np.float32)


def _color_blocks(blocks, force_four):
    """Decode the 8-byte colour half of DXT blocks: (n, 16, 3) uint8 values."""
    c0 = blocks[:, 0].astype(np.uint32) | (blocks[:, 1].astype(np.uint32) << 8)
    c1 = blocks[:, 2].astype(np.uint32) | (blocks[:, 3].astype(np.uint32) << 8)
    p0, p1 = _rgb565(c0), _rgb565(c1)
    four = (c0 > c1)[:, None] | force_four
    palette = np.empty((len(blocks), 4, 3), np.float32)
    palette[:, 0], palette[:, 1] = p0, p1
    palette[:, 2] = np.where(four, (2 * p0 + p1) / 3, (p0 + p1) / 2)
    palette[:, 3] = np.where(four, (p0 + 2 * p1) / 3, 0)
    alpha_zero = ~four[:, 0]  # 3-colour mode: index 3 is transparent black
    bits = (blocks[:, 4].astype(np.uint32) | (blocks[:, 5].astype(np.uint32) << 8)
            | (blocks[:, 6].astype(np.uint32) << 16)
            | (blocks[:, 7].astype(np.uint32) << 24))
    indices = (bits[:, None] >> (2 * np.arange(16, dtype=np.uint32))) & 3
    rgb = np.take_along_axis(palette, indices[:, :, None].astype(np.int64), axis=1)
    transparent = alpha_zero[:, None] & (indices == 3)
    return rgb, transparent


def _dxt_alpha_explicit(blocks):
    raw = blocks[:, :8]
    nibbles = np.stack([raw & 0x0F, raw >> 4], axis=-1).reshape(len(blocks), 16)
    return nibbles.astype(np.float32) * 17


def _dxt_alpha_interpolated(blocks):
    a0 = blocks[:, 0].astype(np.float32)
    a1 = blocks[:, 1].astype(np.float32)
    table = np.empty((len(blocks), 8), np.float32)
    table[:, 0], table[:, 1] = a0, a1
    eight = (a0 > a1)
    for i in range(1, 7):
        table[:, 1 + i] = np.where(eight, ((7 - i) * a0 + i * a1) / 7, 0)
    for i in range(1, 5):
        table[:, 1 + i] = np.where(eight, table[:, 1 + i], ((5 - i) * a0 + i * a1) / 5)
    table[:, 6] = np.where(eight, table[:, 6], 0)
    table[:, 7] = np.where(eight, table[:, 7], 255)
    bits = np.zeros(len(blocks), np.uint64)
    for i in range(6):
        bits |= blocks[:, 2 + i].astype(np.uint64) << np.uint64(8 * i)
    indices = (bits[:, None] >> (3 * np.arange(16, dtype=np.uint64))) & np.uint64(7)
    return np.take_along_axis(table, indices.astype(np.int64), axis=1)


def _decode_dxt(fmt, data, width, height):
    bw, bh = max(1, (width + 3) // 4), max(1, (height + 3) // 4)
    size = _BLOCK_BYTES[fmt]
    blocks = np.frombuffer(data, np.uint8, bw * bh * size).reshape(-1, size)
    color = blocks[:, -8:]
    rgb, transparent = _color_blocks(color, force_four=fmt != DXT1)
    if fmt == DXT1:
        alpha = np.where(transparent, 0.0, 255.0).astype(np.float32)
    elif fmt == DXT3:
        alpha = _dxt_alpha_explicit(blocks)
    else:
        alpha = _dxt_alpha_interpolated(blocks)
    rgba = np.concatenate([rgb, alpha[:, :, None]], axis=-1)  # (n, 16, 4)
    rgba = rgba.reshape(bh, bw, 4, 4, 4).transpose(0, 2, 1, 3, 4)
    rgba = rgba.reshape(bh * 4, bw * 4, 4)[:height, :width]
    return rgba / 255.0


# -- public --------------------------------------------------------------------

def decode(fmt, data, width, height, palette=None):
    """Level 0 of one texture as float32 RGBA rows, top row first."""
    if not (0 < width <= MAX_DIMENSION and 0 < height <= MAX_DIMENSION):
        raise FormatError(f"texture size {width}x{height} out of range")
    if not supported(fmt):
        raise FormatError(f"unsupported texture format {fmt}")
    needed = level0_size(fmt, width, height)
    if len(data) < needed:
        raise FormatError(f"texture data is {len(data)} bytes, needs {needed}")
    if fmt in _BLOCK_BYTES:
        return _decode_dxt(fmt, data, width, height).astype(np.float32)

    bpp = _BYTES_PER_PIXEL[fmt]
    pixels = np.frombuffer(data, np.uint8, width * height * bpp)
    pixels = pixels.reshape(width * height, bpp)
    if fmt in _SWIZZLED:
        pixels = pixels[unswizzle_order(width, height)]
    pixels = pixels.reshape(height, width, bpp)

    rgba = np.empty((height, width, 4), np.float32)
    if fmt in (A8R8G8B8, X8R8G8B8, LIN_A8R8G8B8, LIN_X8R8G8B8):
        rgba[..., 0] = pixels[..., 2]
        rgba[..., 1] = pixels[..., 1]
        rgba[..., 2] = pixels[..., 0]
        rgba[..., 3] = 255 if fmt in (X8R8G8B8, LIN_X8R8G8B8) else pixels[..., 3]
    elif fmt in (L8, LIN_L8):
        rgba[..., :3] = pixels[..., :1]
        rgba[..., 3] = 255
    elif fmt in (A8, LIN_A8):
        rgba[..., :3] = 255
        rgba[..., 3] = pixels[..., 0]
    elif fmt == P8:
        if palette is None:
            raise FormatError("P8 texture without a palette")
        rgba[:] = palette[pixels[..., 0]]
    return rgba / 255.0


def palette_from_bgra(raw):
    """A (256, 4) RGBA float palette from 1024 bytes of BGRA entries."""
    if len(raw) < 1024:
        raise FormatError("palette is shorter than 256 entries")
    entries = np.frombuffer(raw, np.uint8, 1024).reshape(256, 4).astype(np.float32)
    return entries[:, [2, 1, 0, 3]]


def xbe_read(xbe, va, size):
    """Read ``size`` bytes at guest virtual address ``va`` of an XBE image."""
    if xbe[:4] != b"XBEH":
        raise FormatError("not an XBE executable")
    base = struct.unpack_from("<I", xbe, 0x104)[0]
    count, headers = struct.unpack_from("<II", xbe, 0x11C)
    for index in range(count):
        offset = headers - base + index * 56
        if offset < 0 or offset + 56 > len(xbe):
            raise FormatError("XBE section table outside the file")
        _, section_va, virtual_size, raw, raw_size = struct.unpack_from(
            "<5I", xbe, offset)
        if section_va <= va and va + size <= section_va + virtual_size:
            start = raw + va - section_va
            if va + size > section_va + raw_size or start + size > len(xbe):
                raise FormatError("XBE range is not backed by file data")
            return xbe[start:start + size]
    raise FormatError(f"guest address {va:#x} is not in any XBE section")


def xbe_normal_palette(xbe):
    """The game's normal-map palette, read from ``default.xbe``.

    The palette's last entry is the flat normal (128, 128, 255); a palette
    that does not end that way is rejected rather than guessed at.
    """
    palette = palette_from_bgra(xbe_read(xbe, NORMAL_PALETTE_VA, 1024))
    if not np.array_equal(palette[255], np.array([128, 128, 255, 255], np.float32)):
        raise FormatError("default.xbe does not hold the expected normal palette")
    return palette
