"""Build the GPUI app and Dock icons, preserving the full transparent canvas."""
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]


def build() -> None:
    source = ROOT / "desktop/assets/app-icon.png"
    output = source.parent
    with tempfile.TemporaryDirectory(prefix="toolbox-icons-") as temporary:
        staging = Path(temporary)
        iconset = staging / "icon.iconset"
        iconset.mkdir()
        for size in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                pixels = size * scale
                suffix = "@2x" if scale == 2 else ""
                subprocess.run([
                    "sips", "-z", str(pixels), str(pixels), str(source), "--out",
                    str(iconset / f"icon_{size}x{size}{suffix}.png"),
                ], check=True, capture_output=True)
        (output / "app-icon-256.png").write_bytes(
            (iconset / "icon_256x256.png").read_bytes()
        )
        subprocess.run([
            "iconutil", "-c", "icns", str(iconset), "-o", str(output / "app-icon.icns"),
        ], check=True)


if __name__ == "__main__":
    build()
