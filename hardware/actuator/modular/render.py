"""Render the exported machining geometry in each of the three arrangements."""

from xml.etree import ElementTree as ET

import mujoco
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from kit import JOINT_MM, ROOT, Layout, transform
from twin import GENERATED, STATORS, frame_attrs


def panel(layout, pose):
    root = ET.Element("mujoco")
    ET.SubElement(root, "visual").append(ET.Element("global", offwidth="720", offheight="620"))
    assets = ET.SubElement(root, "asset")
    ET.SubElement(
        assets,
        "texture",
        name="sky",
        type="skybox",
        builtin="gradient",
        width="128",
        height="512",
        rgb1=".78 .83 .86",
        rgb2=".86 .89 .90",
    )
    world = ET.SubElement(root, "worldbody")
    ET.SubElement(
        world,
        "light",
        pos="-.6 -.8 1.7",
        dir=".25 .35 -1",
        directional="true",
        diffuse=".7 .72 .73",
        ambient=".35 .36 .38",
        castshadow="false",
    )
    ET.SubElement(world, "geom", type="plane", size="0 0 .01", rgba=".76 .79 .80 1")
    frames, tip = layout.frames(pose)
    axes = iter(pose)
    centers = [np.zeros(3), tip[:3, 3]]
    part_names = set()
    for (kind, _), frame in zip(layout.modules, frames):
        rotation = transform(roll_z=next(axes)) if kind == "joint" else np.eye(4)
        for name in (*STATORS, "output-adapter", "joint-key") if kind == "joint" else (kind, kind + "-key"):
            if name not in part_names:
                ET.SubElement(
                    assets, "mesh", name=name, file=str(GENERATED / f"{name}.stl"), scale=".001 .001 .001"
                )
                part_names.add(name)
            basis = frame @ rotation if name in ("output-adapter", "joint-key") else frame
            body = ET.SubElement(world, "body", **frame_attrs(basis))
            color = {
                "drive-envelope": ".13 .18 .20",
                "output-adapter": ".78 .45 .13",
                "elbow": ".28 .44 .47",
                "link": ".74 .77 .78",
            }.get(name, ".48 .54 .57")
            ET.SubElement(body, "geom", type="mesh", mesh=name, rgba=color + " 1")
        centers.append(frame[:3, 3])
        if kind == "joint":
            centers.append((frame @ transform(z=JOINT_MM / 2))[:3, 3])
    points = np.array(centers) * 0.001
    center = (points.max(axis=0) + points.min(axis=0)) / 2
    camera = mujoco.MjvCamera()
    camera.lookat[:] = center
    camera.azimuth = -52
    camera.elevation = -16
    camera.distance = np.linalg.norm(np.ptp(points, axis=0)) * 1.6 + 0.23
    model = mujoco.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"))
    d = mujoco.MjData(model)
    mujoco.mj_forward(model, d)
    with mujoco.Renderer(model, height=620, width=720) as renderer:
        renderer.update_scene(d, camera=camera)
        return Image.fromarray(renderer.render())


def main():
    cases = [
        ("spindle", "Instrument spindle", [20]),
        ("planar", "Planar arm", [30, -60]),
        ("spatial", "Spatial arm", [25, -18, 21]),
        ("six-axis", "Six-axis arm", [6, -7, 10, 8, -9, 15]),
    ]
    image = Image.new("RGB", (1440, 1440), "#f3f5f4")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("DejaVuSans.ttf", 31)
    small = ImageFont.truetype("DejaVuSans.ttf", 21)
    for i, (key, title, pose) in enumerate(cases):
        layout = Layout.read(ROOT / "layouts" / f"{key}.json")
        offset = (i % 2) * 720
        top = (i // 2) * 720
        image.paste(panel(layout, pose), (offset, top))
        draw.text((offset + 24, top + 631), title, font=font, fill="#1a2a30")
        counts = [
            f"{n} {kind}{'s' if n != 1 else ''}"
            for kind in ("joint", "link", "elbow")
            if (n := sum(p == kind for p, _ in layout.modules))
        ]
        draw.text((offset + 25, top + 678), "  ·  ".join(counts), font=small, fill="#384c50")
    image.save(GENERATED / "arrangements.webp", quality=93)


if __name__ == "__main__":
    main()
