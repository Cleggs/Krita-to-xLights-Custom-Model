# Krita Circle-to-xLights Model Exporter

A Krita Python plugin / Scripter script that detects circles on vector layers and exports them as an xLights custom model (`.xmodel`).

The script is designed for Krita’s Python 6 and Qt 6 environment.

## AI-Generated Code Notice

This project was generated with the assistance of ChatGPT 5.6 (Luna/High). The code, documentation, and implementation should be reviewed, tested, and maintained by consumers before use in production or safety-critical environments.

AI assistance does not replace verification of:

- Krita API compatibility
- PyQt6 compatibility
- xLights file-format compatibility
- Exported model accuracy
- Hardware and lighting-system behaviour

This codebase is only uploaded as it might be useful for someone else who wants to streamline the generation of 'pixel circles' into Model Data for xLights.

## Disclaimer

Use this software at your own risk. Always inspect the generated xLights model before deploying it to lighting hardware.

## Features

- Detects circles represented as SVG circles, ellipses, rounded rectangles, and paths.
- Supports transforms such as translation, scaling, rotation, and skewing.
- Works with selected vector layers, or all vector layers when none are selected.
- Converts detected circles into a configurable xLights grid with collision handling.
- Exports models with several string types, including RGB, GRB, BRG, and white nodes.

The scenario in mind is to treat pixels as millimetres (e.g. a 1200mm x 900mm canvas = 1200px x 900px) so that the pixel shape of 12px round roughly equates to a position of a `WS2811` Bullet Pixel. The same approach can be considered for Seed Pixels using the same dimensions. It has not been tested for Seed Pixel use cases.

## High-Level Overview

The script performs the following steps:

1. **Reads vector layers from the active Krita document**
   - Selected vector layers are used when available.
   - If no vector layers are selected, all vector layers in the document are searched.

2. **Converts vector content to SVG**
   - Krita’s `toSvg()` method is used when available.
   - A shape-by-shape fallback is included for compatibility.

3. **Extracts circular shapes**
   - The script checks SVG circles, circular ellipses, fully rounded square/rectangular shapes, and supported SVG paths.
   - Transforms and document resolution are applied to convert positions into document pixel coordinates.

4. **Maps circles to a grid**
   - A suggested grid size is calculated from the document dimensions and circle spacing.
   - Each circle is assigned to a grid cell.
   - If multiple circles map to the same cell, the script searches for the nearest available cell.

5. **Writes an xLights model**
   - The grid is serialized into xLights custom-model XML.
   - The result is saved as a `.xmodel` file.

## Requirements

- Krita with Python scripting support.
- Krita Python 6 / Qt 6 environment.
- A document containing vector layers and circular vector shapes.
- xLights for using the generated `.xmodel` file.

## How to Run

### Option 1: Run from Krita’s Scripter

1. Open the document containing the vector circles in Krita.
2. Open Krita’s Python Scripter:
   - Use the menu option for the Python Scripter, commonly found under **Tools** or **Settings** depending on the Krita version.
3. Paste the contents of `krita_xmodel_export.py` into the Scripter.
4. Run the script.
5. Select the vector layers to export, or leave them unselected to search all vector layers.
6. Complete the export dialog.
7. Choose a destination for the generated `.xmodel` file.

The script can also be executed from a Python console if your Krita installation provides one.

### Option 2: Install as a Krita Plugin

The exact plugin installation location depends on the operating system and Krita configuration.

1. Create a plugin directory named:

   `krita_xmodel_export`

2. Place the Python script in that directory.
3. Add the plugin metadata and registration files required by your Krita version. Krita Python plugins generally require a plugin package containing an `__init__.py` file and a `.desktop` metadata file.
4. Copy the plugin directory into Krita’s Python plugin directory.
5. Restart Krita.
6. Enable the plugin in:

   **Settings → Configure Krita → Python Plugin Manager**

7. Restart Krita again if requested.
8. Run the exporter from the plugin’s menu entry or tool location.

> Note: The supplied file contains the exporter logic and entry point, but it does not include Krita plugin metadata files. For a fully installable plugin, the appropriate `__init__.py` and `.desktop` files must be added for the target Krita version.

## How to Use

1. Create or open a Krita document.
2. Add vector layers containing the circles you want to export.
3. Select the desired vector layers in the Layers docker.
   - If no vector layers are selected, the script searches all vector layers.
4. Run the exporter.
5. Review the information shown in the export dialog:
   - Document size
   - Number of circles found
   - Suggested grid dimensions
6. Configure the export options:
   - **Model name**: Name used for the xLights model.
   - **Grid columns**: Number of columns in the custom model.
   - **Grid rows**: Number of rows in the custom model.
   - **Fit grid to circle bounding box**: Removes unused margins and fits the grid around the detected circles.
   - **String type**: Select the desired xLights node/string type.
7. Click **OK**.
8. Choose where to save the `.xmodel` file.
9. Import or copy the generated model into xLights and configure it as needed.

## Shape Detection Notes

The exporter supports:

- SVG `<circle>` elements.
- Nearly circular `<ellipse>` elements.
- Fully rounded square or rectangular `<rect>` elements.
- Several common SVG path formats, including paths using lines, curves, and arcs.

Shapes that are too small, unsupported, hidden, or not sufficiently circular are ignored.

## Collision Handling

If multiple circles map to the same grid cell, the script moves later circles to the nearest free cell. A warning is included in the completion message when this occurs.

For a more accurate layout:

- Increase the grid columns and rows.
- Use evenly spaced circles.
- Avoid placing multiple circles at the same position.
- Disable tight bounds if document-relative positioning is preferred.