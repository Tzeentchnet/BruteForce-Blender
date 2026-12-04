# Collision (`objects-*.xmb` + `.ipn`)

Reference code: [`collision.py`](../../bruteforce_blender/bfassets/collision.py).

## Descriptor

```
#104db1cd                         collision library; data-file = "objects-….ipn"
  #f3f067ad  name=<shape>  #e9e44859=<byte offset in the .ipn>
  …
```

Shapes can be shared: several names may point to the same offset.

## Shape layout

| Offset | Size | Contents |
|---|---|---|
| +0 | 32 | header: centre (F32×3), a float (probably a bounding radius), extents (F32×3?), a key |
| +32 | 4 | u32 size |
| +36 | 12 | zero |
| +48 | … | polytope records, back to back |
| … | … | the vertex pool, shared by every polytope in the shape |
| … | … | a bounding-volume tree |

The **size** at +32 covers a whole single-hull shape but not every
multi-polytope shape, so do not use it to find the end of a shape.

### Polytope record

| Offset | Type | Meaning |
|---|---|---|
| 0 | u32 | vertex_offset: from this record to the vertex pool (a multiple of 16) |
| 4 | u32 | tree_offset: type 5 only, from this record to its own triangle tree, which lies after the pool |
| 8 | u32 | flags. Low byte: **4** = convex hull, **5** = triangle soup. For hulls the next byte looks like 3V − 3. |
| 12 | u32 | triangle count |
| 16 | 16 × count | triangles |

Each **triangle** is four u32 values: a key (probably a surface or
material id) and three vertex words. The **low 16 bits** of each vertex
word are an index into the pool. The high bits appear to be edge
adjacency links.

Records follow each other until the next record would start at the pool.
The pool's position is known from the first record's vertex_offset, and
all records of a shape must point to the same pool.

### Vertex pool

`float4` entries (x, y, z, 0), in the space of whatever names the shape.
The number of vertices is the largest index used + 1.

### Bounding-volume tree

After the pool there is a tree of 32-byte nodes. Leaves point back at
polytopes using negative offsets. You do not need the tree to get the
geometry, and its layout has not been worked out further.

## Where shapes are used

| Referenced by | Space |
|---|---|
| A simple archetype's `#f3f067ad/#051ac63e` | the archetype's mesh space |
| A compound archetype's `#01fcdabb/#051ac63e` | model space. Often covers only part of the model. |
| A part archetype's `#f3f067ad/#051ac63e` | that part's space (it moves with the part) |
| Level `terrain/blocks` `#051ac63e` | level space. Together they cover exactly the terrain's bounds. |
| Level `#12020dbb/blocker` `#051ac63e` + `transform` | placed by the transform. These are invisible walls. `physics-id` gives the surface. |
| Level `plate-detector` / `proximity-detector` | trigger volumes (the importer skips them) |

The spaces were determined by comparing each shape's bounds with its
mesh's bounds.

## Validation

Every shape on the retail disc walks cleanly to its pool: 17,416 unique
shapes (14,229 made only of hulls, 3,187 with soups) and 2.44 million
triangles. Not interpreted yet: the triangle keys, `physics-id`, the
exact header fields and the tree.
