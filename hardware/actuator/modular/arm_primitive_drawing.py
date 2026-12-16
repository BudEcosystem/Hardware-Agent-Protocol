"""Draw the primitive and arrangement sheet from the released native STEP geometry."""

from pathlib import Path
from functools import lru_cache
import sys

import cadquery as cq
import numpy as np
import vtk
from vtk.util.numpy_support import vtk_to_numpy
from matplotlib import pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages


@lru_cache(maxsize=128)
def mesh(shape):
    return shape.toVtkPolyData(tolerance=0.13, angularTolerance=0.16)


def render(path, eye=(1, -1.6, 0.95)):
    scene = vtk.vtkRenderer()
    scene.SetBackground(1, 1, 1)
    for s, name, loc, _ in cq.Assembly.load(str(path)):
        leaf = name.rsplit("/", 1)[-1]
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(mesh(s))
        a = vtk.vtkActor()
        a.SetMapper(mapper)
        m = loc.wrapped.Transformation()
        world = vtk.vtkMatrix4x4()
        for i in range(3):
            for j in range(4):
                world.SetElement(i, j, m.Value(i + 1, j + 1))
        a.SetUserMatrix(world)
        color = (
            (0.18, 0.46, 0.53)
            if "elbow" in leaf
            else (
                (0.39, 0.59, 0.65)
                if "link" in leaf
                else (0.8, 0.53, 0.24) if "rotor" in leaf else (0.35, 0.41, 0.44)
            )
        )
        a.GetProperty().SetColor(*color)
        scene.AddActor(a)
    cam = scene.GetActiveCamera()
    cam.SetPosition(*eye)
    cam.SetFocalPoint(0, 0, 0)
    cam.SetViewUp(0, 0, 1)
    cam.ParallelProjectionOn()
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(670, 570)
    window.AddRenderer(scene)
    scene.ResetCamera()
    window.Render()
    grab = vtk.vtkWindowToImageFilter()
    grab.SetInput(window)
    grab.ReadFrontBufferOff()
    grab.Update()
    pixels = np.flipud(
        vtk_to_numpy(grab.GetOutput().GetPointData().GetScalars()).reshape(570, 670, 3)
    ).copy()
    window.Finalize()
    y, x = np.where(np.min(pixels, axis=2) < 245)
    return pixels[max(0, y.min() - 6) : y.max() + 7, max(0, x.min() - 6) : x.max() + 7]


def panel(fig, box, pixels):
    a = fig.add_axes(box)
    a.imshow(pixels)
    a.axis("off")


def draw(kit, builds, out):
    with PdfPages(out) as pdf:
        fig = plt.figure(figsize=(11.69, 8.27))
        fig.text(0.06, 0.91, "The three TA90-A primitives", fontsize=23)
        fig.text(
            0.06,
            0.85,
            "Dimensions in mm. All three parts use the same keyed interface.",
            fontsize=13,
        )
        for i, (filename, title, caption) in enumerate(
            [
                (
                    "CHD-25-100",
                    "Rotary joint",
                    "Input to output: 160 along Z.\nThe rotor and adapter turn about local +Z.",
                ),
                (
                    "elbow",
                    "Right-angle elbow",
                    "Output center: +76 X and +76 Z.\nOutput normal points along input +X.",
                ),
                (
                    "link",
                    "Straight link",
                    "Input to output: 130 along Z.\nThe output face keeps the input orientation.",
                ),
            ]
        ):
            x = 0.06 + i * 0.31
            panel(
                fig, [x, 0.46, 0.25, 0.32], render(kit / "stock" / (filename + ".step"))
            )
            fig.text(x, 0.39, title, fontsize=15, weight="bold")
            fig.text(
                x,
                0.34,
                caption.replace("Input to output:", "Face spacing is").replace(
                    "Output center:", "Output center is"
                ),
                fontsize=10,
                va="top",
                linespacing=1.5,
            )
        fig.text(0.06, 0.19, "At each seam", fontsize=13, weight="bold")
        fig.text(
            0.06,
            0.14,
            "Locate on the pilot and diamond key. Rotate the incoming module by 0°, 90°, 180° or 270° about the preceding output normal.\nClamp with four M6 screws on the Ø80 bolt circle. Inspect the seated faces before fitting the next module.",
            fontsize=11,
            va="top",
            linespacing=1.5,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = plt.figure(figsize=(11.69, 8.27))
        fig.text(0.06, 0.91, "Four arrangements from the same interface", fontsize=22)
        specs = [
            (
                "four-axis",
                "Installed four-axis structure",
                "4 CHD-20 joints, 5 elbows, 2 links",
            ),
            ("six-axis", "Six-axis bench structure", "6 CHD-25 joints, 5 elbows"),
            (
                "six-axis-reclocked",
                "Six-axis alternate",
                "Same parts, different elbow clocks",
            ),
            (
                "mixed",
                "Mixed three-axis example",
                "2 CHD-25 joints, 1 CHD-20, 2 elbows, 1 link",
            ),
        ]
        for i, (name, title, desc) in enumerate(specs):
            x = 0.07 + 0.48 * (i % 2)
            y = 0.5 - 0.40 * (i // 2)
            panel(
                fig, [x, y + 0.05, 0.34, 0.28], render(builds / name / "structure.step")
            )
            fig.text(x, y, title, fontsize=12, weight="bold")
            fig.text(x, y - 0.035, desc, fontsize=10)
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    draw(*map(Path, sys.argv[1:]))
