# Textures (`textures-*.xmb` + `.tex`)

Reference code: [`textures.py`](../../bruteforce_blender/bfassets/textures.py),
[`assets.py`](../../bruteforce_blender/bfassets/assets.py) (`_add_textures`).

## Descriptor tree

```
texture-library                   data-file = "textures-….tex"
  optimized-texture
    #1b8535f0                     (the attributes are on this group child)
      name                        texture name hash
      format                      Xbox D3DFORMAT code (int)
      #120336ef                   mip level count
      width, height               level-0 size in pixels
      offset, size                byte range of the whole mip chain in the .tex
  animated-texture                a flipbook
    #1b8535f0  name, #e6375a47 (frames per second)
    frames
      frame  frame-number, #1ef06846 (index into frame-textures)
    frame-textures
      frame-texture  name         an optimized-texture name
```

Each range in the `.tex` holds the full mip chain, largest level first.
Level 0 is the first `level0_size(format, width, height)` bytes.

Materials can name an `animated-texture` instead of a texture. The
importer uses frame 0's texture (the frame whose `frame-number` is 0) and
does not animate it.

## Formats

The codes are Xbox `D3DFORMAT` values, which differ from PC Direct3D's.

| Code | Format | Storage | Notes |
|---|---|---|---|
| `0x00` | L8 | swizzled | grey, opaque |
| `0x06` | A8R8G8B8 | swizzled | bytes B, G, R, A |
| `0x07` | X8R8G8B8 | swizzled | bytes B, G, R, unused |
| `0x0B` | P8 | swizzled | **normal maps**, palette in the executable (below) |
| `0x0C` | DXT1 | 4×4 blocks | 8 bytes a block, 1-bit alpha in 3-colour mode |
| `0x0E` | DXT2/3 | 4×4 blocks | 16 bytes, explicit 4-bit alpha |
| `0x0F` | DXT4/5 | 4×4 blocks | 16 bytes, interpolated alpha |
| `0x12` | LIN_A8R8G8B8 | linear rows | |
| `0x13` | LIN_L8 | linear rows | |
| `0x19` | A8 | swizzled | alpha only; used by `alpha` material slots |
| `0x1E` | LIN_X8R8G8B8 | linear rows | |
| `0x1F` | LIN_A8 | linear rows | |
| negative (−12, ...) | ? | — | probably cube maps; not decoded |

DXT blocks are standard S3TC/BC1–3 and are **not** swizzled. Rows run top
to bottom (Direct3D order).

### Swizzling

Uncompressed swizzled formats store pixels in Morton (Z-order), the usual
Xbox scheme. Build the address by interleaving bits of x and y, lowest
first, alternating x then y while both still have bits (for non-square
textures, the longer axis continues alone):

```python
def masks(w, h):
    mx = my = 0; bit = out = 1
    while bit < w or bit < h:
        if bit < w: mx |= out; out <<= 1
        if bit < h: my |= out; out <<= 1
        bit <<= 1
    return mx, my
# address(x, y) = deposit(x, mx) | deposit(y, my)
# deposit(v, m) scatters v's low bits into m's set bits.
```

## Normal maps (P8) and the executable palette

P8 textures are the game's normal maps. Each pixel is an index into a
256-entry palette of normals. The palette is **not** in the data files:
the game copies it from its executable at code address `0x2857BE`. The
source is 256 BGRA entries (1024 bytes) at virtual address **`0x3BA968`**
in `default.xbe`.

To read a virtual address from an XBE:

```
base      = u32 @ 0x104          (image base)
count     = u32 @ 0x11C          (number of sections)
headers   = u32 @ 0x120          (section headers VA)
section i at file offset headers − base + 56·i:
  u32 flags, u32 virtual_address, u32 virtual_size, u32 raw_address, u32 raw_size, …
file offset of VA = raw_address + (VA − virtual_address)
```

The palette's last entry is the flat normal (128, 128, 255). The reference
decoder checks for this and refuses the palette if it is missing, rather
than guessing. Do not redistribute the palette, because it is part of the
game's executable. Read it from the user's own copy.

The maps are assumed to follow the DirectX convention for the green
channel, so the importer flips green for OpenGL-style renderers. This has
not been checked against an in-game capture.
