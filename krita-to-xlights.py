"""
krita_xmodel_export.py

Krita plugin / Scripter script that converts circles on selected vector
layers into an xLights custom model (.xmodel).

Upgraded for Krita's Python 6 / Qt 6 environment.
"""

from __future__ import annotations

import math
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from krita import Krita
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
)


# ----------------------------------------------------------------------------
# Geometry primitives
# ----------------------------------------------------------------------------


@dataclass
class Dot:
    """A candidate node in document pixel coordinates."""

    x: float
    y: float
    r: float
    layer: str


# ----------------------------------------------------------------------------
# Transform handling
# ----------------------------------------------------------------------------


class Matrix:
    """2D affine transform: [a c e; b d f] in SVG order."""

    __slots__ = ("a", "b", "c", "d", "e", "f")

    def __init__(
        self,
        a: float = 1.0,
        b: float = 0.0,
        c: float = 0.0,
        d: float = 1.0,
        e: float = 0.0,
        f: float = 0.0,
    ):
        self.a, self.b, self.c, self.d, self.e, self.f = (
            a,
            b,
            c,
            d,
            e,
            f,
        )

    def multiply(self, other: "Matrix") -> "Matrix":
        """Return self * other: apply other first, then self."""
        return Matrix(
            self.a * other.a + self.c * other.b,
            self.b * other.a + self.d * other.b,
            self.a * other.c + self.c * other.d,
            self.b * other.c + self.d * other.d,
            self.a * other.e + self.c * other.f + self.e,
            self.b * other.e + self.d * other.f + self.f,
        )

    def apply(self, x: float, y: float) -> tuple[float, float]:
        return (
            self.a * x + self.c * y + self.e,
            self.b * x + self.d * y + self.f,
        )

    def scale_magnitude(self) -> float:
        """Average linear scale, used to transform radii."""
        sx = math.hypot(self.a, self.b)
        sy = math.hypot(self.c, self.d)
        return (sx + sy) / 2.0


_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"

_TRANSFORM_RE = re.compile(
    r"(matrix|translate|scale|rotate|skewX|skewY)"
    r"\s*\(([^)]*)\)"
)


def parse_transform(text: str | None) -> Matrix:
    matrix = Matrix()

    if not text:
        return matrix

    for name, args in _TRANSFORM_RE.findall(text):
        values = [float(value) for value in re.findall(_NUM, args)]

        if name == "matrix" and len(values) == 6:
            transform = Matrix(*values)

        elif name == "translate":
            tx = values[0] if values else 0.0
            ty = values[1] if len(values) > 1 else 0.0
            transform = Matrix(1, 0, 0, 1, tx, ty)

        elif name == "scale":
            sx = values[0] if values else 1.0
            sy = values[1] if len(values) > 1 else sx
            transform = Matrix(sx, 0, 0, sy, 0, 0)

        elif name == "rotate":
            angle = math.radians(values[0] if values else 0.0)
            cosine = math.cos(angle)
            sine = math.sin(angle)
            rotation = Matrix(cosine, sine, -sine, cosine, 0, 0)

            if len(values) >= 3:
                cx, cy = values[1], values[2]
                transform = (
                    Matrix(1, 0, 0, 1, cx, cy)
                    .multiply(rotation)
                    .multiply(Matrix(1, 0, 0, 1, -cx, -cy))
                )
            else:
                transform = rotation

        elif name == "skewX":
            transform = Matrix(
                1,
                0,
                math.tan(math.radians(values[0])),
                1,
                0,
                0,
            )

        elif name == "skewY":
            transform = Matrix(
                1,
                math.tan(math.radians(values[0])),
                0,
                1,
                0,
                0,
            )

        else:
            continue

        matrix = matrix.multiply(transform)

    return matrix


# ----------------------------------------------------------------------------
# Unit handling
# ----------------------------------------------------------------------------


_UNIT_PT_PER = {
    "": 1.0,
    "px": 1.0,
    "pt": 1.0,
    "pc": 12.0,
    "mm": 72.0 / 25.4,
    "cm": 720.0 / 25.4,
    "in": 72.0,
}


def to_user_units(token: str | None, default: float = 0.0) -> float:
    if token is None:
        return default

    token = token.strip()
    if not token:
        return default

    match = re.match(rf"^({_NUM})\s*([a-z%]*)$", token)
    if not match:
        return default

    value = float(match.group(1))
    unit = match.group(2)

    if unit == "%":
        return default

    return value * _UNIT_PT_PER.get(unit, 1.0)


# ----------------------------------------------------------------------------
# Circle extraction
# ----------------------------------------------------------------------------


def circularity_ok(rx: float, ry: float, tolerance: float) -> bool:
    if rx <= 0 or ry <= 0:
        return False

    ratio = max(rx, ry) / min(rx, ry)
    return ratio <= 1.0 + tolerance


def path_is_circle(d: str) -> tuple[float, float, float] | None:
    """
    Detect circles represented as SVG paths.

    Supports common arc and cubic/path representations and returns:
    (center_x, center_y, radius), or None.
    """
    tokens = re.findall(
        rf"[MmZzLlHhVvCcSsQqTtAa]|{_NUM}",
        d,
    )

    points: list[tuple[float, float]] = []
    current = (0.0, 0.0)
    start = (0.0, 0.0)

    index = 0
    command = None

    while index < len(tokens):
        token = tokens[index]

        if re.match(r"[A-Za-z]", token):
            command = token
            index += 1

            if command in "Zz":
                current = start

            continue

        if command is None:
            return None

        relative = command.islower()

        def numbers(count: int):
            nonlocal index
            values = tokens[index : index + count]
            index += count

            if len(values) != count:
                return None

            return [float(value) for value in values]

        if command in "Mm":
            values = numbers(2)
            if values is None:
                return None

            if relative:
                current = (
                    current[0] + values[0],
                    current[1] + values[1],
                )
            else:
                current = (values[0], values[1])

            start = current
            points.append(current)

        elif command in "Ll":
            values = numbers(2)
            if values is None:
                return None

            if relative:
                current = (
                    current[0] + values[0],
                    current[1] + values[1],
                )
            else:
                current = (values[0], values[1])

            points.append(current)

        elif command in "Cc":
            values = numbers(6)
            if values is None:
                return None

            if relative:
                current = (
                    current[0] + values[4],
                    current[1] + values[5],
                )
            else:
                current = (values[4], values[5])

            points.append(current)

        elif command in "Aa":
            values = numbers(7)
            if values is None:
                return None

            if relative:
                current = (
                    current[0] + values[5],
                    current[1] + values[6],
                )
            else:
                current = (values[5], values[6])

            points.append(current)

        elif command in "Hh":
            values = numbers(1)
            if values is None:
                return None

            current = (
                current[0] + values[0] if relative else values[0],
                current[1],
            )
            points.append(current)

        elif command in "Vv":
            values = numbers(1)
            if values is None:
                return None

            current = (
                current[0],
                current[1] + values[0] if relative else values[0],
            )
            points.append(current)

        elif command in "SsQq":
            values = numbers(4)
            if values is None:
                return None

            if relative:
                current = (
                    current[0] + values[2],
                    current[1] + values[3],
                )
            else:
                current = (values[2], values[3])

            points.append(current)

        elif command in "Tt":
            values = numbers(2)
            if values is None:
                return None

            if relative:
                current = (
                    current[0] + values[0],
                    current[1] + values[1],
                )
            else:
                current = (values[0], values[1])

            points.append(current)

        else:
            return None

    if len(points) < 3:
        return None

    xs = [point[0] for point in points]
    ys = [point[1] for point in points]

    center_x = (min(xs) + max(xs)) / 2.0
    center_y = (min(ys) + max(ys)) / 2.0
    radius_x = (max(xs) - min(xs)) / 2.0
    radius_y = (max(ys) - min(ys)) / 2.0

    if radius_x <= 0 or radius_y <= 0:
        return None

    radius = (radius_x + radius_y) / 2.0

    for x, y in points:
        distance = math.hypot(x - center_x, y - center_y)
        if distance > radius * 1.08:
            return None

    return center_x, center_y, radius


def extract_circles(
    svg_text: str,
    ellipse_tolerance: float,
    min_radius: float,
    layer_name: str,
) -> list[Dot]:
    """Extract circle centers from SVG user units."""
    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError:
        return []

    dots: list[Dot] = []

    def tag_name(element) -> str:
        return element.tag.split("}")[-1]

    def walk(element, parent_transform: Matrix):
        local_transform = parent_transform.multiply(
            parse_transform(element.get("transform"))
        )

        name = tag_name(element)

        if name in ("g", "svg", "a", "switch"):
            for child in element:
                walk(child, local_transform)
            return

        if name in (
            "defs",
            "symbol",
            "clipPath",
            "mask",
            "marker",
        ):
            return

        if element.get("display") == "none":
            return

        cx = cy = radius = None

        if name == "circle":
            cx = to_user_units(element.get("cx"))
            cy = to_user_units(element.get("cy"))
            radius = to_user_units(element.get("r"))

        elif name == "ellipse":
            radius_x = to_user_units(element.get("rx"))
            radius_y = to_user_units(element.get("ry"))

            if not circularity_ok(
                radius_x,
                radius_y,
                ellipse_tolerance,
            ):
                return

            cx = to_user_units(element.get("cx"))
            cy = to_user_units(element.get("cy"))
            radius = (radius_x + radius_y) / 2.0

        elif name == "path":
            found = path_is_circle(element.get("d", ""))
            if found is None:
                return

            cx, cy, radius = found

        elif name == "rect":
            width = to_user_units(element.get("width"))
            height = to_user_units(element.get("height"))
            radius_x = to_user_units(element.get("rx"))
            radius_y = to_user_units(element.get("ry"), radius_x)

            if not (
                width > 0
                and height > 0
                and circularity_ok(
                    width,
                    height,
                    ellipse_tolerance,
                )
                and radius_x >= width / 2.0 - 1e-6
                and radius_y >= height / 2.0 - 1e-6
            ):
                return

            cx = to_user_units(element.get("x")) + width / 2.0
            cy = to_user_units(element.get("y")) + height / 2.0
            radius = (width + height) / 4.0

        else:
            return

        if radius is None or radius <= 0:
            return

        global_x, global_y = local_transform.apply(cx, cy)
        global_radius = radius * local_transform.scale_magnitude()

        if global_radius < min_radius:
            return

        dots.append(
            Dot(
                global_x,
                global_y,
                global_radius,
                layer_name,
            )
        )

    walk(root, Matrix())
    return dots


# ----------------------------------------------------------------------------
# Krita layer access
# ----------------------------------------------------------------------------


def gather_vector_layers(doc):
    """Return selected vector layers, or all vector layers if none selected."""
    window = Krita.instance().activeWindow()
    view = window.activeView()
    selected = list(view.selectedNodes() or [])

    def is_vector(node):
        return node.type() == "vectorlayer"

    selected_vectors = [node for node in selected if is_vector(node)]
    if selected_vectors:
        return selected_vectors

    found = []

    def recurse(node):
        for child in node.childNodes():
            if is_vector(child):
                found.append(child)
            recurse(child)

    recurse(doc.rootNode())
    return found


def layer_to_svg(node) -> str:
    """
    Convert a Krita vector layer to SVG.

    Krita exposes toSvg() in current versions. The shape fallback is retained
    for compatibility with installations where toSvg() is unavailable.
    """
    if hasattr(node, "toSvg"):
        try:
            svg = node.toSvg()
            if svg:
                return svg
        except Exception:
            pass

    if hasattr(node, "shapes"):
        parts = []

        for shape in node.shapes():
            try:
                parts.append(shape.toSvg())
            except Exception:
                continue

        if parts:
            return (
                '<svg xmlns="http://www.w3.org/2000/svg">'
                + "".join(parts)
                + "</svg>"
            )

    return ""


def svg_scale_for_doc(doc) -> float:
    """
    Convert Krita SVG points to document pixels.

    Krita commonly emits vector SVG in points while the document resolution is
    expressed in DPI.
    """
    try:
        dpi = float(doc.resolution())
    except Exception:
        dpi = 72.0

    if dpi <= 0:
        dpi = 72.0

    return dpi / 72.0


# ----------------------------------------------------------------------------
# Grid fitting
# ----------------------------------------------------------------------------


def suggest_grid(
    doc_w: int,
    doc_h: int,
    dots: list[Dot],
    max_cells: int = 400,
) -> tuple[int, int]:
    """Suggest a grid resolution based on document aspect and dot spacing."""
    if len(dots) < 2:
        base = max(doc_w, doc_h)
        divisor = max(1, round(base / 120.0))

        return (
            max(2, round(doc_w / divisor)),
            max(2, round(doc_h / divisor)),
        )

    spacing = nearest_neighbour_spacing(dots)

    if spacing <= 0:
        spacing = max(doc_w, doc_h) / 120.0

    cell_size = spacing / 1.6
    columns = max(2, int(math.ceil(doc_w / cell_size)))
    rows = max(2, int(math.ceil(doc_h / cell_size)))

    if max(columns, rows) > max_cells:
        factor = max(columns, rows) / max_cells
        columns = max(2, int(round(columns / factor)))
        rows = max(2, int(round(rows / factor)))

    return columns, rows


def nearest_neighbour_spacing(dots: list[Dot]) -> float:
    """Return a robust low percentile of nearest-neighbour distances."""
    if len(dots) < 2:
        return 0.0

    xs = [dot.x for dot in dots]
    ys = [dot.y for dot in dots]

    span = max(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
    bucket_size = max(span / math.sqrt(len(dots)), 1e-6)

    grid: dict[tuple[int, int], list[Dot]] = {}

    for dot in dots:
        key = (
            int(dot.x // bucket_size),
            int(dot.y // bucket_size),
        )
        grid.setdefault(key, []).append(dot)

    distances = []

    for dot in dots:
        bucket_x = int(dot.x // bucket_size)
        bucket_y = int(dot.y // bucket_size)
        best = float("inf")

        for offset_x in (-1, 0, 1):
            for offset_y in (-1, 0, 1):
                for other in grid.get(
                    (bucket_x + offset_x, bucket_y + offset_y),
                    (),
                ):
                    if other is dot:
                        continue

                    distance = math.hypot(
                        other.x - dot.x,
                        other.y - dot.y,
                    )
                    best = min(best, distance)

        if best < float("inf"):
            distances.append(best)

    if not distances:
        return 0.0

    distances.sort()
    index = max(0, int(len(distances) * 0.05))
    return distances[index]


# ----------------------------------------------------------------------------
# Rasterise to grid and resolve collisions
# ----------------------------------------------------------------------------


def rasterise(
    dots: list[Dot],
    doc_w: float,
    doc_h: float,
    columns: int,
    rows: int,
    tight_bounds: bool,
) -> tuple[dict[tuple[int, int], int], list[str]]:
    """Map dots to grid cells, moving collisions to nearby free cells."""
    warnings: list[str] = []

    if not dots:
        return {}, warnings

    if tight_bounds:
        min_x = min(dot.x for dot in dots)
        max_x = max(dot.x for dot in dots)
        min_y = min(dot.y for dot in dots)
        max_y = max(dot.y for dot in dots)

        span_x = max(max_x - min_x, 1e-6)
        span_y = max(max_y - min_y, 1e-6)
    else:
        min_x = min_y = 0.0
        span_x = max(doc_w, 1e-6)
        span_y = max(doc_h, 1e-6)

    occupied: dict[tuple[int, int], int] = {}
    node_number = 0
    displaced = 0

    ordered = sorted(
        dots,
        key=lambda dot: (
            round(dot.y, 3),
            round(dot.x, 3),
        ),
    )

    for dot in ordered:
        normalized_x = (dot.x - min_x) / span_x
        normalized_y = (dot.y - min_y) / span_y

        column = int(round(normalized_x * (columns - 1)))
        row = int(round(normalized_y * (rows - 1)))

        column = min(max(column, 0), columns - 1)
        row = min(max(row, 0), rows - 1)

        cell = find_free_cell(
            occupied,
            column,
            row,
            columns,
            rows,
        )

        if cell is None:
            warnings.append(
                f"Dropped a circle at ({dot.x:.1f}, {dot.y:.1f}) "
                f"on '{dot.layer}' - grid full."
            )
            continue

        if cell != (column, row):
            displaced += 1

        node_number += 1
        occupied[cell] = node_number

    if displaced:
        warnings.append(
            f"{displaced} circle(s) landed on an occupied cell and were "
            "moved to the nearest free cell. Increase the grid size for a "
            "more faithful layout."
        )

    return occupied, warnings


def find_free_cell(
    occupied: dict[tuple[int, int], int],
    column: int,
    row: int,
    columns: int,
    rows: int,
) -> tuple[int, int] | None:
    """Search outward from a requested cell for an unoccupied cell."""
    if (column, row) not in occupied:
        return column, row

    max_ring = max(columns, rows)

    for ring in range(1, max_ring + 1):
        candidates = []

        for offset_x in range(-ring, ring + 1):
            for offset_y in (-ring, ring):
                candidates.append(
                    (column + offset_x, row + offset_y)
                )

        for offset_y in range(-ring + 1, ring):
            for offset_x in (-ring, ring):
                candidates.append(
                    (column + offset_x, row + offset_y)
                )

        candidates.sort(
            key=lambda cell: (
                (cell[0] - column) ** 2
                + (cell[1] - row) ** 2
            )
        )

        for candidate_x, candidate_y in candidates:
            if not (
                0 <= candidate_x < columns
                and 0 <= candidate_y < rows
            ):
                continue

            if (candidate_x, candidate_y) not in occupied:
                return candidate_x, candidate_y

    return None


# ----------------------------------------------------------------------------
# xLights model writer
# ----------------------------------------------------------------------------


def build_xmodel(
    name: str,
    columns: int,
    rows: int,
    occupied: dict[tuple[int, int], int],
    string_type: str = "RGB Nodes",
) -> str:
    """Build an xLights custom-model XML document."""
    row_strings = []

    for row in range(rows):
        cells = [
            str(occupied.get((column, row), ""))
            for column in range(columns)
        ]
        row_strings.append(",".join(cells))

    custom_model = ";".join(row_strings)

    attributes = {
        "name": name,
        "DisplayAs": "Custom",
        "StringType": string_type,
        "Transparency": "0",
        "PixelSize": "2",
        "ModelBrightness": "0",
        "Antialias": "1",
        "StrandNames": "",
        "NodeNames": "",
        "parm1": str(columns),
        "parm2": str(rows),
        "parm3": "1",
        "CustomModel": custom_model,
        "SourceVersion": "2024.x",
        "versionNumber": "5",
        "Depth": "1",
    }

    root = ET.Element("custommodel", attributes)
    xml_bytes = ET.tostring(
        root,
        encoding="UTF-8",
        xml_declaration=True,
    )

    build_xmodel.last_node_count = len(occupied)
    return xml_bytes.decode("utf-8")


# ----------------------------------------------------------------------------
# User interface
# ----------------------------------------------------------------------------


class ExportDialog(QDialog):
    def __init__(self, doc, dots, parent=None):
        super().__init__(parent)

        self.setWindowTitle("Export circles to xLights model")
        self.doc = doc
        self.dots = dots

        suggested_columns, suggested_rows = suggest_grid(
            doc.width(),
            doc.height(),
            dots,
        )

        layout = QVBoxLayout(self)

        info = QLabel(
            f"Document: {doc.width()} x {doc.height()} px\n"
            f"Circles found: {len(dots)}\n"
            f"Suggested grid: {suggested_columns} x "
            f"{suggested_rows}"
        )
        layout.addWidget(info)

        form = QFormLayout()

        document_name = os.path.splitext(
            os.path.basename(doc.fileName() or "model")
        )[0] or "model"

        self.name_edit = QLineEdit(document_name)
        form.addRow("Model name", self.name_edit)

        self.columns_spin = QSpinBox()
        self.columns_spin.setRange(2, 2000)
        self.columns_spin.setValue(suggested_columns)
        form.addRow("Grid columns", self.columns_spin)

        self.rows_spin = QSpinBox()
        self.rows_spin.setRange(2, 2000)
        self.rows_spin.setValue(suggested_rows)
        form.addRow("Grid rows", self.rows_spin)

        self.tight_check = QCheckBox(
            "Fit grid to circle bounding box "
            "(ignore empty margins)"
        )
        self.tight_check.setChecked(True)
        form.addRow(self.tight_check)

        self.string_combo = QComboBox()
        self.string_combo.addItems(
            [
                "RGB Nodes",
                "GRB Nodes",
                "BRG Nodes",
                "Single Color White",
            ]
        )
        form.addRow("String type", self.string_combo)

        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self):
        return {
            "name": self.name_edit.text().strip() or "model",
            "columns": self.columns_spin.value(),
            "rows": self.rows_spin.value(),
            "tight": self.tight_check.isChecked(),
            "string_type": self.string_combo.currentText(),
        }


# ----------------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------------


def run(
    ellipse_tolerance: float = 0.25,
    min_radius_px: float = 0.5,
):
    krita = Krita.instance()
    document = krita.activeDocument()

    if document is None:
        QMessageBox.warning(
            None,
            "xModel export",
            "No open document.",
        )
        return

    layers = gather_vector_layers(document)

    if not layers:
        QMessageBox.warning(
            None,
            "xModel export",
            "No vector layers selected or found in this document.",
        )
        return

    scale = svg_scale_for_doc(document)

    dots: list[Dot] = []
    skipped_layers = []

    for layer in layers:
        svg = layer_to_svg(layer)

        if not svg:
            skipped_layers.append(layer.name())
            continue

        found = extract_circles(
            svg,
            ellipse_tolerance,
            min_radius_px / max(scale, 1e-6),
            layer.name(),
        )

        dots.extend(
            Dot(
                dot.x * scale,
                dot.y * scale,
                dot.r * scale,
                dot.layer,
            )
            for dot in found
        )

    if not dots:
        message = "No circles found on the selected vector layers."

        if skipped_layers:
            message += (
                "\nCould not read SVG from: "
                + ", ".join(skipped_layers)
            )

        QMessageBox.warning(
            None,
            "xModel export",
            message,
        )
        return

    dots = dedupe_exact(dots, tolerance=0.5)

    dialog = ExportDialog(document, dots)

    if dialog.exec() != QDialog.DialogCode.Accepted:
        return

    options = dialog.values()

    occupied, warnings = rasterise(
        dots,
        document.width(),
        document.height(),
        options["columns"],
        options["rows"],
        options["tight"],
    )

    if not occupied:
        QMessageBox.warning(
            None,
            "xModel export",
            "Nothing to export.",
        )
        return

    xml_text = build_xmodel(
        options["name"],
        options["columns"],
        options["rows"],
        occupied,
        options["string_type"],
    )

    start_directory = (
        os.path.dirname(document.fileName() or "")
        or os.path.expanduser("~")
    )

    path, _ = QFileDialog.getSaveFileName(
        None,
        "Save xLights model",
        os.path.join(
            start_directory,
            options["name"] + ".xmodel",
        ),
        "xLights model (*.xmodel)",
    )

    if not path:
        return

    if not path.lower().endswith(".xmodel"):
        path += ".xmodel"

    try:
        with open(path, "w", encoding="utf-8") as file:
            file.write(xml_text)
    except OSError as error:
        QMessageBox.critical(
            None,
            "xModel export",
            f"Could not save the model:\n{error}",
        )
        return

    report = [
        f"Wrote {len(occupied)} nodes to:\n{path}",
        f"Grid: {options['columns']} x {options['rows']}",
    ]

    if skipped_layers:
        report.append(
            "Unreadable layers: " + ", ".join(skipped_layers)
        )

    report.extend(warnings)

    QMessageBox.information(
        None,
        "xModel export",
        "\n\n".join(report),
    )


def dedupe_exact(
    dots: list[Dot],
    tolerance: float,
) -> list[Dot]:
    """Remove circle centers that coincide within tolerance pixels."""
    kept: list[Dot] = []
    seen: dict[tuple[int, int], list[Dot]] = {}

    cell_size = max(tolerance, 1e-6)

    for dot in dots:
        key = (
            int(dot.x // cell_size),
            int(dot.y // cell_size),
        )

        duplicate = False

        for offset_x in (-1, 0, 1):
            for offset_y in (-1, 0, 1):
                for other in seen.get(
                    (
                        key[0] + offset_x,
                        key[1] + offset_y,
                    ),
                    (),
                ):
                    if math.hypot(
                        other.x - dot.x,
                        other.y - dot.y,
                    ) <= tolerance:
                        duplicate = True
                        break

                if duplicate:
                    break

            if duplicate:
                break

        if not duplicate:
            kept.append(dot)
            seen.setdefault(key, []).append(dot)

    return kept


if __name__ == "__main__":
    run()
    