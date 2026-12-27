"""Pin both the archived Blender add-on and the public headless subset."""

from pathlib import Path

CORE = Path(__file__).resolve().parent / "core"
ORIGINAL = "6cd16f83eac9de9e26395ce8da27eeb3c4ed5b66baed90f132f2a1096b4d516e"
BUNDLED = "d0932bb891d082727285e52910d61a3a907f32ce2f372e326fc3067ba57e2da8"


def validate(info, parent):
    expected = BUNDLED if Path(parent).resolve() == CORE else ORIGINAL
    package = (Path(parent) / "placement_recorder").resolve()
    if Path(info["package_path"]).resolve() != package or info["source_sha256"] != expected:
        raise RuntimeError("Unexpected checker package or source revision")
    return expected
