"""Where bundles come from, and decoding a bundle's descriptors.

A bundle is read either from a loose ``.tgz`` (whose schemas come from the
sibling ``common.tgz``) or directly from an Xbox disc image (whose schemas
come from ``data/common.tgz`` on the same disc). Nothing is extracted.

This module is Blender-independent so the add-on and headless audits share
exactly the same decoding path.
"""

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import FormatError
from .bundle import iter_members
from .bxml import parse_document
from .bxsd import SchemaSet, parse_schema
from .xiso import XisoImage

SCHEMA_BUNDLE = "common.tgz"
ISO_DATA_DIR = "data"
CATEGORY_PREFIXES = {
    "MODELS": ("objects-", "objecttypes-"),
    "MATERIALS": ("materials-",),
    "TEXTURES": ("textures-",),
    "ANIMATIONS": ("animations-",),
    "MAPS": ("levels-",),
}
ALL_CATEGORIES = frozenset(CATEGORY_PREFIXES)


def member_categories(member_name):
    """The content families a bundle member belongs to (may be empty)."""
    lowered = member_name.lower()
    basename = lowered.rsplit("/", 1)[-1]
    categories = {
        category for category, prefixes in CATEGORY_PREFIXES.items()
        if basename.startswith(prefixes)
    }
    if basename.startswith("world-materials"):
        categories.update(("MATERIALS", "WORLD_MATERIALS"))
    if "/characters/ms_" in lowered:
        categories.add("ANIMATIONS")
    return categories


class FileBundleSource:
    """A loose ``.tgz`` bundle with ``common.tgz`` beside it."""

    kind = "file"

    def __init__(self, bundle_path):
        self.path = Path(bundle_path)
        if not self.path.is_file():
            raise FileNotFoundError(f"bundle not found: {self.path}")
        self.schema_path = (self.path if self.path.name.lower() == SCHEMA_BUNDLE
                            else self.path.with_name(SCHEMA_BUNDLE))
        if not self.schema_path.is_file():
            raise FileNotFoundError(
                f"schema bundle not found beside selected bundle: {self.schema_path}"
            )
        self.name = self.path.name
        self.stem = self.path.stem
        self.sidecar_dir = self.path.parent
        self.origin = str(self.path)

    def members(self, suffixes=None):
        yield from iter_members(self.path, suffixes=suffixes)

    def schema_members(self):
        yield from iter_members(self.schema_path, suffixes=(".xsb",))


def iso_bundles(iso_path):
    """Names of the ``.tgz`` bundles directly under the disc's ``data`` folder."""
    with XisoImage(iso_path) as image:
        if image.find(ISO_DATA_DIR) is None:
            raise FormatError(f"{iso_path}: no '{ISO_DATA_DIR}' folder on this disc")
        return [entry.name for entry in image.listdir(ISO_DATA_DIR)
                if not entry.is_dir and entry.name.lower().endswith(".tgz")]


class IsoBundleSource:
    """A bundle read in place from ``data/<bundle>`` on an Xbox disc image."""

    kind = "iso"

    def __init__(self, iso_path, bundle_name):
        self.iso_path = Path(iso_path)
        if not self.iso_path.is_file():
            raise FileNotFoundError(f"disc image not found: {self.iso_path}")
        name = PurePosixPath(str(bundle_name).replace("\\", "/")).name
        if not name.lower().endswith(".tgz"):
            name += ".tgz"
        self.member_path = f"{ISO_DATA_DIR}/{name}"
        self.schema_member_path = f"{ISO_DATA_DIR}/{SCHEMA_BUNDLE}"
        with XisoImage(self.iso_path) as image:
            entry = image.find(self.member_path)
            if entry is None or entry.is_dir:
                raise FileNotFoundError(
                    f"no bundle {self.member_path} on {self.iso_path.name}"
                )
            if image.find(self.schema_member_path) is None:
                raise FileNotFoundError(
                    f"no {self.schema_member_path} on {self.iso_path.name}"
                )
            self.name = entry.name
        self.stem = Path(self.name).stem
        self.sidecar_dir = None  # a disc carries no loose preview images
        self.origin = f"{self.iso_path}::{self.member_path}"

    def _iter(self, member_path, suffixes):
        with XisoImage(self.iso_path) as image, image.open(member_path) as stream:
            yield from iter_members(stream, suffixes=suffixes)

    def members(self, suffixes=None):
        yield from self._iter(self.member_path, suffixes)

    def schema_members(self):
        yield from self._iter(self.schema_member_path, (".xsb",))


def open_source(path, bundle_name=None):
    """A source for a ``.tgz`` path, or for one bundle of a disc image."""
    path = Path(path)
    if path.suffix.lower() == ".tgz":
        return FileBundleSource(path)
    if not bundle_name:
        raise ValueError("choose which bundle on the disc image to import")
    return IsoBundleSource(path, bundle_name)


def load_schema_set(source):
    schemas = [parse_schema(data) for _, data in source.schema_members()]
    if not schemas:
        raise FormatError(f"no BXSD schemas for {source.origin}")
    return SchemaSet(schemas), len(schemas)


@dataclass
class DecodedBundle:
    source: object
    schema_count: int
    documents: list = field(default_factory=list)  # (member, Document, categories)
    skipped: list = field(default_factory=list)  # "member: reason"
    ignored: int = 0  # descriptors outside the requested families


def decode_source(source, requested=ALL_CATEGORIES, schemas=None):
    """Decode every requested non-empty descriptor of one bundle.

    ``requested`` is a set of families, or None for every descriptor
    (including sounds, strings and options). A descriptor that fails to
    decode is recorded in ``skipped``; it never silently disappears.
    """
    if schemas is None:
        schemas, schema_count = load_schema_set(source)
    else:
        schema_count = None
    result = DecodedBundle(source, schema_count)
    for member_name, data in source.members(suffixes=(".xmb",)):
        categories = member_categories(member_name)
        if requested is not None and not categories & set(requested):
            result.ignored += 1
            continue
        try:
            document = parse_document(data, schemas)
        except FormatError as error:
            result.skipped.append(f"{member_name}: {error}")
            continue
        result.documents.append((member_name, document, categories))
    return result
