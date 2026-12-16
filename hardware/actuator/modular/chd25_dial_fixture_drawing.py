"""Build the dimensioned workshop sheet from the exported DXF and assembled STEP solids."""

import ezdxf
import numpy as np
from matplotlib import pyplot as plt
import vtk
from vtk.util.numpy_support import vtk_to_numpy
from ezdxf.path import make_path


def draw(dest, parts):
    fig = plt.figure(figsize=(11.69, 8.27))
    fig.text(0.06, 0.92, "Dial torque gauge plate", fontsize=22)
    fig.text(
        0.06,
        0.87,
        "First article   /   6061-T6 aluminum   /   dimensions in mm",
        fontsize=12,
    )
    ax = fig.add_axes([0.055, 0.37, 0.49, 0.46], aspect="equal")
    for entity in ezdxf.readfile(dest / "plate-profile.dxf").modelspace():
        points = np.array([v.xyz[:2] for v in make_path(entity).flattening(0.015)])
        ax.plot(*points.T, color="#1e3842", lw=1.3)
    ax.plot([-80, 80], [0, 0], ls="-.", lw=0.5, color="#5d7381")
    ax.plot([0, 0], [-49, 49], ls="-.", lw=0.5, color="#5d7381")
    for x in [-70, 70]:
        ax.plot([x, x], [3, 57], lw=0.6, color="#5d7381")
    ax.annotate(
        "", (-70, 54), (70, 54), arrowprops=dict(arrowstyle="<->", color="#344e56")
    )
    ax.text(0, 55, "140.00 eye centers", ha="center", va="bottom", fontsize=9)
    ax.set(xlim=(-85, 85), ylim=(-54, 66))
    ax.axis("off")
    view = fig.add_axes([0.60, 0.39, 0.34, 0.41], aspect="equal")
    scene = vtk.vtkRenderer()
    scene.SetBackground(1, 1, 1)
    for part, color in zip(
        parts,
        [(0.28, 0.52, 0.55), (0.69, 0.74, 0.76), *[(0.37, 0.42, 0.45)] * 4],
        strict=True,
    ):
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(part.toVtkPolyData(tolerance=0.08, angularTolerance=0.1))
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().SetColor(*color)
        scene.AddActor(actor)
    camera = scene.GetActiveCamera()
    camera.SetPosition(100, -220, 290)
    camera.SetFocalPoint(0, 0, 8)
    camera.SetViewUp(0, 0, 1)
    camera.ParallelProjectionOn()
    scene.ResetCamera()
    camera.SetParallelScale(69)
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(800, 690)
    window.AddRenderer(scene)
    window.Render()
    capture = vtk.vtkWindowToImageFilter()
    capture.SetInput(window)
    capture.ReadFrontBufferOff()
    capture.Update()
    pixels = vtk_to_numpy(capture.GetOutput().GetPointData().GetScalars()).reshape(
        690, 800, 3
    )
    view.imshow(np.flipud(pixels).copy())
    window.Finalize()
    view.axis("off")
    view.set_title("Existing socket and four M6 screws", fontsize=10)
    fig.text(0.06, 0.32, "PLATE GEOMETRY", fontsize=11, weight="bold")
    fig.text(
        0.06,
        0.285,
        "156 overall × 94 overall × 10.00 ±0.10 thick; R8 at both ends.\nTwo Ø4.20 +0.10/−0 through eyes at X = ±70.00 ±0.05, Y = 0 ±0.05.\nFour M6 × 1 through taps on Ø80 PCD at 45°, 135°, 225°, 315°.\nLocate tap centers within Ø0.20 of basic position relative to the plate\ncenter and eye axis. STEP/DXF shows Ø5 tap drill. Deburr all edges.",
        va="top",
        fontsize=9,
        linespacing=1.55,
    )
    fig.text(0.59, 0.32, "ASSEMBLY AND INSPECTION", fontsize=11, weight="bold")
    fig.text(
        0.59,
        0.285,
        "Seat the socket against the flat plate face.\nUse the four existing M6 × 12 socket-head screws.\nNominal thread engagement is 8.5 mm. Check seating.\nMeasure both eye radii from the installed spindle axis\nunder take-up load and record their uncertainty.",
        va="top",
        fontsize=9,
        linespacing=1.55,
    )
    fig.text(
        0.06,
        0.065,
        "Use the DXF for the plate profile and the STEP for assembly geometry. Gauge pins, force gauges and their clearances are site-selected.",
        fontsize=9,
    )
    fig.savefig(dest / "gauge-plate-drawing.pdf")
    plt.close(fig)
