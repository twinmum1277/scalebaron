# -*- coding: utf-8 -*-
# Muad'Data v18 - Element Viewer + RGB Overlay + Zoom/Crop Feature
import tkinter as tk
from tkinter import filedialog, ttk, colorchooser, simpledialog
from . import custom_dialogs
from .matrix_filename import parse_matrix_filename as _parse_matrix_filename
from .csv_matrix import is_csv_path, load_csv_matrix
from .pixel_repeat import repeated_square_factor
from . import hdf5_session
import numpy as np
import pandas as pd
import matplotlib
# Force TkAgg backend so we don't mix the macOS native (MacOSX) backend with Tk, which can segfault on save
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.colors import Normalize
from matplotlib.widgets import RectangleSelector
from matplotlib.gridspec import GridSpec
from matplotlib.patches import Polygon, Rectangle
try:
    from scipy import stats
    SCIPY_AVAILABLE = True
except ImportError:
    SCIPY_AVAILABLE = False
    # Fallback mode calculation without scipy
import io
import os
import re
import sys
import json
import base64
import zlib
import webbrowser
from datetime import datetime
try:
    from PIL import Image, ImageTk
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

# Phase 1: Specimen selector UI only; set True when foreground-mask implementation is ready
SPECIMEN_SELECTOR_ENABLED = True
BNEIR_URL = "https://sites.dartmouth.edu/bneir/"
SCALEBARON_ISSUES_URL = "https://github.com/twinmum1277/scalebaron/issues"


def _path_token(value, fallback):
    token = re.sub(r"[^\w.\-+]+", "_", str(value or "")).strip("_")
    return token or fallback


def crop_piece_label(crop_name):
    """Turn a saved crop name such as 'Crop 2' into the sample suffix 'C2'."""
    match = re.search(r"(\d+)", str(crop_name or ""))
    if match:
        return f"C{int(match.group(1))}"
    return "C1"


def crop_export_filename(sample, analyte, unit, crop_name):
    """Matrix filename for one cropped piece. Always .xlsx, and parseable by parse_matrix_filename."""
    sample_name = f"{str(sample or 'sample').strip()} {crop_piece_label(crop_name)}".strip()
    analyte_name = str(analyte or "element").strip()
    if unit and str(unit).lower() != "raw":
        unit_token = "CPS" if str(unit).upper() == "CPS" else "ppm"
        return f"{sample_name} {analyte_name}_{unit_token} matrix.xlsx"
    return f"{sample_name} {analyte_name} matrix.xlsx"


def matching_sample_matrix_paths(directory, sample, unit):
    """Matrix files in directory that belong to the same sample and unit."""
    if not directory or not os.path.isdir(directory):
        return []
    paths = []
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        parsed = _parse_matrix_filename(name)
        if not parsed:
            continue
        file_sample, _analyte, file_unit = parsed
        if file_sample == sample and file_unit == unit:
            paths.append(path)
    return sorted(paths, key=lambda p: _parse_matrix_filename(os.path.basename(p))[1].lower())

# --- Math Expression Dialog (lifted from prior version) ---
class MathExpressionDialog:
    def __init__(self, parent, title="Enter Mathematical Expression"):
        self.result = None
        self.parent = parent
        # Create dialog window
        self.dialog = tk.Toplevel(parent)
        self.dialog.title(title)
        self.dialog.geometry("500x300")
        self.dialog.transient(parent)
        self.dialog.grab_set()
        
        # Center the dialog
        self.dialog.geometry("+%d+%d" % (parent.winfo_rootx() + 50, parent.winfo_rooty() + 50))
        
        # Build the dialog interface immediately
        self.build_dialog()
        
        # Make dialog modal
        self.dialog.focus_set()
        self.dialog.wait_window()
    
    def build_dialog(self):
        # Main frame
        main_frame = tk.Frame(self.dialog, padx=20, pady=20)
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Title
        title_label = tk.Label(main_frame, text="Map Math - Mathematical Expression", font=("TkDefaultFont", 14, "bold"))
        title_label.pack(pady=(0, 20))
        
        # Instructions
        instructions = tk.Label(main_frame, text="Enter a mathematical expression using 'x' as the variable.\nExample: x * 0.001 (to convert CPS to ppm)", 
                              font=("TkDefaultFont", 12), justify=tk.LEFT)
        instructions.pack(pady=(0, 15))
        
        # Expression entry
        tk.Label(main_frame, text="Expression:", font=("TkDefaultFont", 12)).pack(anchor='w')
        self.expression_entry = ttk.Entry(main_frame, font=("TkDefaultFont", 12), width=50)
        self.expression_entry.pack(fill=tk.X, pady=(5, 15))
        self.expression_entry.insert(0, "x * 0.001")
        self.expression_entry.focus()
        
        # Common expressions frame
        common_frame = tk.Frame(main_frame)
        common_frame.pack(fill=tk.X, pady=(0, 20))
        
        tk.Label(common_frame, text="Common expressions:", font=("TkDefaultFont", 12, "bold")).pack(anchor='w')
        
        # Common expression buttons
        common_expressions = [
            ("Square root", "np.sqrt(x)"),
            ("Log base 10", "np.log10(x)"),
            ("Natural log", "np.log(x)"),
            ("Square", "x ** 2")
        ]
        
        for label, expr in common_expressions:
            btn = ttk.Button(common_frame, text=label, command=lambda e=expr: self.expression_entry.delete(0, tk.END) or self.expression_entry.insert(0, e))
            btn.pack(side=tk.LEFT, padx=(0, 5), pady=2)
        
        # Buttons frame
        button_frame = tk.Frame(main_frame)
        button_frame.pack(fill=tk.X, pady=(20, 0))
        
        # Apply button
        apply_btn = tk.Button(button_frame, text="Apply Expression", command=self.apply_expression, 
                             font=("TkDefaultFont", 12, "bold"), bg="#4CAF50", fg="black", padx=0, pady=0)
        apply_btn.pack(side=tk.RIGHT, padx=(10, 0))
        
        # Cancel button
        cancel_btn = ttk.Button(button_frame, text="Cancel", command=self.cancel)
        cancel_btn.pack(side=tk.RIGHT)
        
        # Bind Enter key to apply
        self.expression_entry.bind("<Return>", lambda e: self.apply_expression())
        self.expression_entry.bind("<Escape>", lambda e: self.cancel())
        
        # Bind window close button
        self.dialog.protocol("WM_DELETE_WINDOW", self.cancel)
    
    def apply_expression(self):
        expression = self.expression_entry.get().strip()
        if not expression:
            custom_dialogs.showerror(self.parent, "Error", "Please enter a mathematical expression.")
            return
        
        # Validate expression
        try:
            # Test with a sample value
            x = 1.0
            eval(expression, {"__builtins__": {}}, {"x": x, "np": np})
            self.result = expression
            self.dialog.destroy()
        except Exception as e:
            custom_dialogs.showerror(self.parent, "Invalid Expression", f"The expression contains an error:\n{str(e)}\n\nPlease check your syntax.")
    
    def cancel(self):
        self.dialog.destroy()

class MuadDataViewer:
    def parse_matrix_filename(self, filename):
        """Parse matrix filename → (sample, analyte, unit_type). See matrix_filename.py."""
        return _parse_matrix_filename(filename)

    def _colorbar_label(self):
        """Colorbar label for the Element Viewer, derived from the loaded map's units."""
        unit = getattr(self, "single_units", None)
        return {"ppm": "ppm", "CPS": "CPS", "raw": "counts"}.get(unit, "")

    def _elem_sort_key(self, elem):
        m = re.search(r"(\D+)(\d+)$", elem)
        if m:
            return (m.group(1), int(m.group(2)))
        return (elem, 0)

    def _natural_sort_key(self, s):
        try:
            parts = re.split(r"(\d+)", str(s))
        except Exception:
            return (str(s),)
        key = []
        for p in parts:
            if p.isdigit():
                key.append(int(p))
            else:
                key.append(p.lower())
        return tuple(key)

    def _safe_path_token(self, value):
        return re.sub(r"[^\w.\-+]+", "_", str(value)).strip("_") or "item"
    
    def _populate_hdf5_pixel_sizes_xy(self, meta):
        """Build sample -> (um_x, um_y) from HDF5 session metadata."""
        sizes = {}
        for geom in meta.samples:
            px = geom.pixel_size_x_um
            py = geom.pixel_size_y_um
            if px is not None and py is not None and px > 0 and py > 0:
                sizes[geom.name] = (float(px), float(py))
        return sizes

    def _apply_hdf5_pixel_size(self, pixel_sizes_xy, sample, pixel_size_var):
        """Set a pixel-size Tk variable from HDF5 geometry for the given sample."""
        if not sample or not pixel_sizes_xy:
            return False
        sizes = pixel_sizes_xy.get(sample.strip())
        if not sizes:
            return False
        px = float(sizes[0])
        if px > 0:
            pixel_size_var.set(round(px, 4))
            return True
        return False

    def parse_geopixe_csv(self, filepath):
        """
        Parse GEOPIXE CSV file format to extract numeric matrix data.
        Delegates to the shared csv_matrix loader (stdlib csv for sparse/wide files,
        then pandas fallbacks). Returns None if parsing fails.
        """
        return load_csv_matrix(filepath)

    def _load_matrix_file(self, path):
        """Load a 2D matrix from XLSX or CSV (shared CSV parser for GEOPIXE exports)."""
        if is_csv_path(path):
            mat = load_csv_matrix(path)
            if mat is None:
                try:
                    with open(path, "r", encoding="utf-8", errors="ignore") as f:
                        first_lines = [f.readline().strip() for _ in range(5)]
                    preview = "\n".join(line[:100] for line in first_lines if line)
                    raise ValueError(
                        f"Failed to parse CSV file.\n\nFirst few lines:\n{preview}\n\n"
                        "Please check the file format or share the file structure for assistance."
                    )
                except ValueError:
                    raise
                except Exception:
                    raise ValueError("Failed to parse CSV file. Please check the file format.")
            return mat
        df = pd.read_excel(path, header=None)
        df = df.apply(pd.to_numeric, errors="coerce").dropna(how="all").dropna(axis=1, how="all")
        return df.to_numpy()

    def _effective_pixel_size_um(self, spot=None, cells_per_pixel=None, from_hdf5=None):
        """µm per spreadsheet cell. The typed size is one measurement, divided by cells/pixel.

        An HDF5 session already supplies µm per cell, so that value is not divided.
        """
        if spot is None:
            spot = self.pixel_size.get()
        if cells_per_pixel is None:
            cells_per_pixel = getattr(self, "cells_per_pixel", None)
        if from_hdf5 is None:
            from_hdf5 = getattr(self, "_pixel_size_from_hdf5", False)
        try:
            spot = float(spot)
        except (TypeError, ValueError):
            return 0.0
        if not spot > 0:
            return 0.0
        if from_hdf5:
            return spot
        try:
            factor = int(cells_per_pixel)
        except (TypeError, ValueError):
            factor = 1
        if factor < 1:
            factor = 1
        return spot / factor

    def _rgb_cell_size_um(self):
        return self._effective_pixel_size_um(
            self.rgb_pixel_size.get(),
            getattr(self, "rgb_cells_per_pixel", None),
            getattr(self, "_rgb_pixel_size_from_hdf5", False),
        )

    def _cells_per_pixel_note(self, factor, from_hdf5=False):
        if from_hdf5:
            return ""
        try:
            factor = int(factor)
        except (TypeError, ValueError):
            return ""
        if factor <= 1:
            return ""
        return str(factor)

    def _remember_cells_per_pixel(self, matrix, rgb=False):
        factor = repeated_square_factor(matrix)
        if rgb:
            self._rgb_pixel_size_from_hdf5 = False
            self.rgb_cells_per_pixel = factor
        else:
            self._pixel_size_from_hdf5 = False
            self.cells_per_pixel = factor
        self._refresh_cells_per_pixel_label(rgb=rgb)
        return factor

    def _clear_cells_per_pixel(self, rgb=False, from_hdf5=False):
        if rgb:
            self._rgb_pixel_size_from_hdf5 = from_hdf5
            self.rgb_cells_per_pixel = None
        else:
            self._pixel_size_from_hdf5 = from_hdf5
            self.cells_per_pixel = None
        self._refresh_cells_per_pixel_label(rgb=rgb)

    def _refresh_cells_per_pixel_label(self, rgb=False):
        if rgb:
            label = getattr(self, "rgb_cells_per_pixel_label", None)
            note = self._cells_per_pixel_note(
                getattr(self, "rgb_cells_per_pixel", None),
                getattr(self, "_rgb_pixel_size_from_hdf5", False),
            )
        else:
            label = getattr(self, "cells_per_pixel_label", None)
            note = self._cells_per_pixel_note(
                getattr(self, "cells_per_pixel", None),
                getattr(self, "_pixel_size_from_hdf5", False),
            )
        if label is not None:
            label.config(text=note)
    
    def __init__(self, root):
        self.root = root
        self.root.title("Muad'Data - Elemental Map Viewer")
        # Defer icon setup so it runs after window is realized (fixes macOS dock icon)
        self.root.after(100, self._set_app_icon)

        # Single Element Viewer state
        self.single_matrix = None
        self.single_colormap = tk.StringVar(value='viridis')
        self.single_min = tk.DoubleVar()
        self.single_max = tk.DoubleVar()
        self.show_colorbar = tk.IntVar()
        self.show_scalebar = tk.IntVar()
        self.export_image_format = tk.StringVar(value="PNG")
        self.pixel_size = tk.DoubleVar(value=1.0)
        self.cells_per_pixel = None
        self._pixel_size_from_hdf5 = False
        self.scale_length = tk.DoubleVar(value=50)
        self.single_file_label = None  # For displaying loaded file info
        self.single_file_name = None   # Store loaded file name
        self.single_file_path = None   # Store full path to loaded file (for polygon persistence)
        self.single_units = None       # Units of loaded map ('ppm', 'CPS', 'raw', or None)
        self._single_colorbar = None   # Store the colorbar object for removal

        # HDF5 session state (Element Viewer)
        self.hdf5_session_path = None
        self.hdf5_session_meta = None
        self.hdf5_pixel_sizes_xy = {}
        self.hdf5_sample = tk.StringVar()
        self.hdf5_unit = tk.StringVar(value="ppm")
        self.hdf5_element = tk.StringVar()
        self.hdf5_loaded_key = None

        # Add a variable for the user-settable max slider value
        self.max_slider_limit = tk.DoubleVar()

        # Histogram state
        self.histogram_canvas = None

        # Math expression state
        self.original_matrix = None  # For storing the original matrix before math ops

        # Zoom/Crop state
        self.zoom_active = False  # Whether zoom selection mode is active
        self.rectangle_selector = None  # RectangleSelector widget
        self.cropped_matrix = None  # Store the cropped matrix
        self.crop_bounds = None  # Current view window in full-matrix pixels (x1, x2, y1, y2)
        self.is_zoomed = False  # Whether we're currently viewing a zoomed region
        self.saved_crops = []  # Named rectangles for this sample, full-matrix pixels
        self.saved_crop_shape = None  # (rows, cols) the saved rectangles were drawn on
        self._crop_highlight_artists = []
        
        # Polygon selection state
        self.polygon_active = False  # Whether polygon selection mode is active
        self.polygon_vertices = []  # List of (x, y) tuples for current polygon being drawn
        self.polygon_patches = []  # List of Polygon patches for visualization
        # Polygon dicts: name, vertices, color, stats, optional source, optional specimen_mask (bool H×W),
        # optional specimen_hole_loops (list of vertex rings for drawing voids).
        self.polygon_data = []
        self.polygon_colors = plt.cm.tab20(np.linspace(0, 1, 20))  # 20 distinct colors
        self.polygon_color_index = 0
        self.polygon_results_window = None  # Results table window
        self.polygon_results_table = None  # Treeview widget for results

        # LOD (limit of detection) state for Element Viewer
        self.lod_bg_active = False
        self.lod_bg_vertices = []
        self.lod_bg_mask = None
        self.lod_bg_pixel_count = 0
        self.lod_bg_mean = None
        self.lod_bg_std = None
        self.lod_threshold = None  # mean_bg + 3 * std_bg
        self.lod_filtered_matrix = None
        self.lod_apply_preview = tk.BooleanVar(value=False)
        # After LOD instruction dialog: show scan-boundary outline until ROI done or cancelled
        self.lod_show_scan_boundary = False
        # Loaded from file; Apply uses these when shape matches current matrix
        self.lod_stored_roi_vertices = None
        self.lod_stored_roi_shape = None  # (H, W)

        # Magic wand (beta) state for Element Viewer
        self.magic_wand_active = False
        # Foreground = values >= bg + k*noise (MAD-based). Lower k → larger mask (whole specimen);
        # higher k → stricter, often only brighter sub-regions (e.g. folds). Default biased low
        # based on typical elemental maps; raise k if the mask bleeds into substrate/noise.
        self.magic_wand_k = tk.DoubleVar(value=0.75)
        self.magic_wand_connectivity = tk.IntVar(value=4)  # 4- or 8-neighbor connectivity
        self.magic_wand_background_mode = tk.StringVar(value="auto")  # 'auto' or 'sample'
        self.magic_wand_background_value = None
        self.magic_wand_noise_scale = None
        self.magic_wand_last_mask = None
        self.magic_wand_bg_set = False
        self.magic_wand_seed_row = None
        self.magic_wand_seed_col = None
        # Phase 2 defaults for specimen masking
        # Fill holes for smoother *outer contour geometry*. ROI stats still exclude void pixels
        # because we store an unfilled specimen mask for inclusion_mask.
        self.magic_wand_fill_holes = True
        # Drawing internal hole outlines can be visually noisy and slower; default off.
        self.magic_wand_draw_holes = tk.BooleanVar(value=False)
        # Discount only *large* enclosed voids so the ROI doesn't fragment.
        # Holes with area (in pixels) smaller than this are treated as specimen for stats.
        self.magic_wand_min_hole_area_px = tk.IntVar(value=2000)
        # Hard cap on how many hole outlines to draw (visualization only).
        self.magic_wand_max_holes_to_draw = tk.IntVar(value=25)
        self.magic_wand_min_area_px = 500
        # Limit how many separate components we turn into ROIs in one selection
        self.magic_wand_max_components = 4

        # RGB Overlay state
        self.rgb_data = {'R': None, 'G': None, 'B': None}
        # RGB zoom/crop state (independent of Element Viewer zoom)
        self.rgb_zoom_active = False
        self.rgb_rectangle_selector = None
        self.rgb_crop_bounds = None  # (x1, x2, y1, y2) in pixel indices
        self.rgb_is_zoomed = False
        # Set while Clear data resets sliders so those callbacks cannot redraw or open dialogs.
        self._rgb_suppress_overlay = False
        self.rgb_sliders = {}
        self.rgb_slider_max_var = {'R': tk.DoubleVar(value=1.0), 'G': tk.DoubleVar(value=1.0), 'B': tk.DoubleVar(value=1.0)}
        self.rgb_max_limits = {}
        self.rgb_labels = {}
        self.rgb_colors = {'R': '#ff0000', 'G': '#00ff00', 'B': '#0000ff'}  # Default colors
        self.rgb_color_buttons = {}
        self.rgb_gradient_canvases = {}
        self.file_root_label = None
        self.normalize_var = tk.IntVar()

        # RGB HDF5 session state (independent of Element Viewer)
        self.rgb_hdf5_session_path = None
        self.rgb_hdf5_session_meta = None
        self.rgb_hdf5_pixel_sizes_xy = {}
        self.rgb_hdf5_sample = tk.StringVar()
        self.rgb_hdf5_unit = tk.StringVar(value="ppm")

        # Spatial scale bar for RGB overlay
        self.rgb_pixel_size = tk.DoubleVar(value=1.0)
        self.rgb_cells_per_pixel = None
        self._rgb_pixel_size_from_hdf5 = False
        self.rgb_scale_length = tk.IntVar(value=100)  # whole µm only
        self.rgb_show_scalebar = tk.BooleanVar(value=True)

        # Responsive colorbar for RGB overlay
        self.rgb_colorbar_figure = None
        self.rgb_colorbar_ax = None
        self.rgb_colorbar_canvas = None

        # Correlation/Ratio Analysis state
        self.correlation_elem1 = tk.StringVar(value='R')
        self.correlation_elem2 = tk.StringVar(value='G')
        self.ratio_matrix = None
        self.correlation_coefficient = None
        self.ratio_figure = None
        self.ratio_ax = None
        self.ratio_canvas = None

        # Tabs
        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill=tk.BOTH, expand=True)
        # Scalebaron-style: Hint.TLabel for hint text; Status.TLabel for status text; group labels bold; green action button
        _style = ttk.Style()
        _style.configure("Hint.TLabel", foreground="gray", font=("TkDefaultFont", 12, "italic"))
        _style.configure("Status.TLabel", foreground="#555555", font=("TkDefaultFont", 10, "italic"))
        # Remove the visible band behind group headings: match outer GUI (Color 1)
        _style.configure("TFrame", background="#f0f0f0")
        _style.configure("TLabelframe", background="#f0f0f0")
        _style.configure("TLabelframe.Label", font=("TkDefaultFont", 12, "bold"),
                        background="#f0f0f0")
        # Collapsible-card body style (ScaleBarOn-like soft panel)
        _style.configure("Card.TFrame", background="#dcdcdc", borderwidth=0, relief="flat")
        _style.configure("CardInner.TFrame", background="#dcdcdc")
        _style.configure("Green.TButton", background="#4CAF50", foreground="black")
        _style.map("Green.TButton", background=[("active", "#45a049")])
        _style.configure("Red.TButton", background="#f44336", foreground="black")
        _style.map("Red.TButton", background=[("active", "#d32f2f")])

        # BNEIR logo (control panel header, same as ScaleBarOn)
        self._gui_bg = "#f0f0f0"
        self.bneir_logo_image = None
        self._load_bneir_logo()
        self._load_button_icons()

        self.single_tab = tk.Frame(self.tabs)
        self.rgb_tab = tk.Frame(self.tabs)
        self.zstack_tab = tk.Frame(self.tabs)

        self.tabs.add(self.single_tab, text="Element Viewer")
        self.tabs.add(self.rgb_tab, text="RGB Overlay")
        self.tabs.add(self.zstack_tab, text="Z-Stack / Sum")

        # Z-Stack state
        self.zstack_slices = []  # list of numpy arrays
        self.zstack_offsets = []  # list of (dy, dx) per slice
        self.zstack_file_labels = []  # list of file base names
        self.zstack_show_overlay = tk.BooleanVar(value=True)
        self.zstack_auto_pad = tk.BooleanVar(value=True)
        self.zstack_colormap = tk.StringVar(value='viridis')
        self.zstack_min = tk.DoubleVar(value=0.0)
        self.zstack_max = tk.DoubleVar(value=1.0)
        self.zmax_slider_limit = tk.DoubleVar(value=1.0)
        self.zstack_nudge_step = tk.IntVar(value=1)
        self.zstack_sum_matrix = None
        self.zstack_figure = None
        self._zstack_colorbar = None  # Store the colorbar object for removal
        self.zstack_ax = None
        self.zstack_canvas = None

        self.build_single_tab()
        self.build_rgb_tab()
        self.build_zstack_tab()

    def _make_scrollable_control_panel(self, parent):
        """Returns (container, inner_frame). Pack container on the left; put all controls in inner_frame.
        On laptops/small windows the sidebar scrolls so no controls are hidden.
        The BNEIR logo remains sticky at the top while only controls below scroll."""
        container = tk.Frame(parent)
        # Sticky header (logo always visible while controls scroll)
        header = tk.Frame(container, bg=getattr(self, "_gui_bg", "#f0f0f0"))
        header.pack(side=tk.TOP, fill=tk.X)
        self._add_bneir_logo(header)

        canvas = tk.Canvas(
            container,
            highlightthickness=0,
            bg=getattr(self, "_gui_bg", "#f0f0f0"),
        )
        scrollbar = tk.Scrollbar(container, orient=tk.VERTICAL, command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        content = ttk.Frame(inner, padding=10)
        content.pack(fill=tk.BOTH, expand=True)
        def on_canvas_configure(event):
            canvas.itemconfig(win_id, width=event.width)
        canvas.bind("<Configure>", on_canvas_configure)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        def on_mousewheel(event):
            # Linux: event.num 4/5; Windows: event.delta ±120; Mac: event.delta often ±1
            if getattr(event, "num", None) == 5:
                canvas.yview_scroll(1, "units")
            elif getattr(event, "num", None) == 4:
                canvas.yview_scroll(-1, "units")
            else:
                delta = getattr(event, "delta", 0)
                step = int(-1 * (delta / 120)) if abs(delta) >= 120 else (-1 if delta > 0 else 1)
                canvas.yview_scroll(step, "units")
        canvas.bind("<MouseWheel>", on_mousewheel)
        canvas.bind("<Button-4>", lambda e: canvas.yview_scroll(-1, "units"))
        canvas.bind("<Button-5>", lambda e: canvas.yview_scroll(1, "units"))
        return container, content

    def _load_bneir_logo(self):
        """Load BNEIR logo image (control panel header) if file is available. Requires PIL."""
        self.bneir_logo_image = None
        if not PIL_AVAILABLE:
            return
        try:
            candidates = [
                os.path.join(os.path.dirname(__file__), "icons", "BNEIR_logo.png"),
                os.path.join(os.path.dirname(__file__), "icons", "BNEIR_logo_1.png"),
                os.path.join(os.path.dirname(__file__), "icons", "BNEIR_logo_small.png"),
            ]
            img = None
            for logo_path in candidates:
                if not os.path.exists(logo_path):
                    continue
                try:
                    if logo_path.lower().endswith(".svg"):
                        import io
                        import cairosvg

                        png_data = cairosvg.svg2png(url=logo_path)
                        img = Image.open(io.BytesIO(png_data)).convert("RGBA")
                    else:
                        img = Image.open(logo_path)
                    # Successfully loaded one candidate; stop searching.
                    break
                except Exception as e:
                    img = None
                    continue
            if img is None:
                return
            max_width = 220
            w, h = img.size
            if w > max_width:
                new_w = max_width
                new_h = int(h * new_w / float(w))
                img = img.resize((new_w, new_h), Image.LANCZOS)
            self.bneir_logo_image = ImageTk.PhotoImage(img)
        except Exception:
            self.bneir_logo_image = None

    def _add_bneir_logo(self, parent):
        """Add BNEIR logo at the top of the control panel if loaded. Matches panel background, no extra shading."""
        if not getattr(self, "bneir_logo_image", None):
            return
        bg = getattr(self, "_gui_bg", "#f0f0f0")
        container = tk.Frame(parent, bg=bg)
        container.pack(pady=(0, 5))
        lbl = tk.Label(container, image=self.bneir_logo_image, bg=bg, cursor="hand2")
        lbl.pack(anchor=tk.CENTER)
        lbl.bind("<Button-1>", lambda _e: webbrowser.open(BNEIR_URL))
        self._create_tooltip(lbl, "Open BNEIR website")

    def _set_app_icon(self):
        """Set the Muad'Data gas-mask icon for the main window and dialogs (replaces default Python logo)."""
        if not PIL_AVAILABLE:
            return
        try:
            candidates = [
                os.path.join(os.path.dirname(__file__), "icons", "muaddata_icon.png"),
                os.path.join(os.path.dirname(__file__), "icons", "muaddata ICON.png"),
            ]
            icon_path = None
            for path in candidates:
                if os.path.exists(path):
                    icon_path = path
                    break
            if icon_path:
                img = Image.open(icon_path)
            else:
                # Fallback: load from package resource (e.g. when installed via pip)
                try:
                    from importlib.resources import files
                    pkg = files("scalebaron")
                    for name in ("muaddata_icon.png", "muaddata ICON.png"):
                        try:
                            with (pkg / "icons" / name).open("rb") as f:
                                img = Image.open(f).copy()
                            break
                        except Exception:
                            continue
                    else:
                        return
                except Exception:
                    return
            # Resize to standard icon size for best cross-platform display
            if img.size[0] > 64 or img.size[1] > 64:
                img = img.resize((64, 64), Image.LANCZOS)
            self._app_icon = ImageTk.PhotoImage(img)
            self.root.iconphoto(True, self._app_icon)
            self.root._dialog_icon = self._app_icon
            self.root._app_icon_ref = self._app_icon  # Keep ref on root so icon persists (macOS dock)
            if sys.platform == "darwin":
                try:
                    from AppKit import NSApplication, NSImage
                    nsimg = None
                    if icon_path and os.path.exists(icon_path):
                        nsimg = NSImage.alloc().initWithContentsOfFile_(icon_path)
                    if nsimg is None:
                        buf = io.BytesIO()
                        img.save(buf, format="PNG")
                        from Foundation import NSData
                        data = NSData.dataWithBytes_length_(buf.getvalue(), len(buf.getvalue()))
                        nsimg = NSImage.alloc().initWithData_(data)
                    if nsimg is not None:
                        NSApplication.sharedApplication().setApplicationIconImage_(nsimg)
                except Exception:
                    pass
        except Exception:
            pass

    def _load_button_icons(self):
        """Load viewmap, save, and clear icons (ScaleBarOn style). Used in Element Viewer and RGB tab."""
        self.button_icons = {}
        self.rgb_button_icons = {}
        if not PIL_AVAILABLE:
            return
        icons_dir = os.path.join(os.path.dirname(__file__), 'icons')
        for key, filename in [
            ('viewmap', 'viewmap.png'),
            ('save', 'save.png'),
            ('save_flag', 'save_flag.png'),
            ('map_math', 'map_math.png'),
            ('clear', 'clear.png'),
            ('load', 'load.png'),
            ('color_picker', 'color_picker.png'),
            ('report_issue', 'report_issue_button.png'),
        ]:
            path = os.path.join(icons_dir, filename)
            if not os.path.exists(path):
                continue
            try:
                if filename.lower().endswith('.svg'):
                    try:
                        import cairosvg
                        import io
                        png_data = cairosvg.svg2png(url=path, output_width=28, output_height=28)
                        img = Image.open(io.BytesIO(png_data))
                    except Exception:
                        continue
                else:
                    img = Image.open(path)
                    if img.size[0] != 28 or img.size[1] != 28:
                        img = img.resize((28, 28), Image.LANCZOS)
                photo = ImageTk.PhotoImage(img)
                self.button_icons[key] = photo
                self.rgb_button_icons[key] = photo
            except Exception:
                pass

    def _create_tooltip(self, widget, text):
        """Show a small tooltip when the mouse hovers over the widget."""
        tip = [None]
        def show(event):
            if tip[0] is not None:
                return
            x = widget.winfo_rootx() + 20
            y = widget.winfo_rooty() + widget.winfo_height() + 4
            tip[0] = tw = tk.Toplevel(widget)
            tw.wm_overrideredirect(True)
            tw.wm_geometry(f"+{x}+{y}")
            tk.Label(tw, text=text, justify=tk.LEFT, background="#ffffe0", relief=tk.SOLID,
                     borderwidth=1, font=("TkDefaultFont", 9), padx=4, pady=2).pack()
        def hide(event):
            if tip[0]:
                tip[0].destroy()
                tip[0] = None
        widget.bind("<Enter>", show)
        widget.bind("<Leave>", hide)

    def _create_collapsible_group(self, parent, title, expanded=True, body_padx=8, body_pady=6):
        """Create a collapsible command group with a triangle-like indicator."""
        base_bg = getattr(self, "_gui_bg", "#f0f0f0")
        panel_bg = "#dcdcdc"  # slightly darker panel for revealed controls, soft card look

        container = tk.Frame(parent, bg=base_bg)
        container.pack(fill=tk.X, pady=(0, 5))

        header = tk.Frame(container, bg=base_bg)
        header.pack(fill=tk.X)

        marker = tk.StringVar(value=("▾" if expanded else "▸"))
        title_lbl = tk.Label(
            header,
            text=title,
            bg=base_bg,
            fg="#202020",
            font=("TkDefaultFont", 13, "bold"),
            anchor="w",
        )
        title_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

        marker_lbl = tk.Label(
            header,
            text=marker.get(),
            bg=base_bg,
            fg="#202020",
            font=("TkDefaultFont", 18, "bold"),
            width=2,
            anchor="e",
        )
        marker_lbl.pack(side=tk.RIGHT)

        body_shell = ttk.Frame(container, style="Card.TFrame")
        body = ttk.Frame(body_shell, style="CardInner.TFrame")

        def _set_header_text():
            marker_lbl.config(text=marker.get())

        def _toggle():
            if marker.get() == "▾":
                marker.set("▸")
                try:
                    body_shell.pack_forget()
                except Exception:
                    pass
            else:
                marker.set("▾")
                body_shell.pack(fill=tk.X, padx=body_padx, pady=(body_pady, 0))
                body.pack(fill=tk.X, padx=8, pady=8)
            _set_header_text()

        for w in (header, title_lbl, marker_lbl):
            w.bind("<Button-1>", lambda e: _toggle())
            w.config(cursor="hand2")

        if expanded:
            body_shell.pack(fill=tk.X, padx=body_padx, pady=(body_pady, 0))
            body.pack(fill=tk.X, padx=8, pady=8)
        _set_header_text()
        return body

    def _add_report_issue_button(self, parent):
        """Add a utility button that opens the GitHub issue page."""
        row = ttk.Frame(parent)
        row.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 2))
        icon = self.button_icons.get('report_issue')
        if icon:
            btn = tk.Button(
                row,
                image=icon,
                command=lambda: webbrowser.open(SCALEBARON_ISSUES_URL),
                padx=2,
                pady=2,
                bg=getattr(self, "_gui_bg", "#f0f0f0"),
                relief='raised',
                activebackground='#f5c6c6',
            )
            btn.image = icon
            btn.pack(anchor=tk.CENTER)
        else:
            btn = ttk.Button(
                row,
                text="Report Issue",
                command=lambda: webbrowser.open(SCALEBARON_ISSUES_URL),
                width=14,
            )
            btn.pack(anchor=tk.CENTER)
        self._create_tooltip(btn, "Report an Issue")

    def pad_slices_to_same_size(self, slices):
        """Pad smaller matrices with zeros so all have the same shape as the largest (rows, cols)."""
        if not slices:
            return []
        max_rows = max(s.shape[0] for s in slices)
        max_cols = max(s.shape[1] for s in slices)
        padded = []
        for s in slices:
            r, c = s.shape
            if r == max_rows and c == max_cols:
                padded.append(s)
                continue
            pad_rows = max_rows - r
            pad_cols = max_cols - c
            # Pad on the right and bottom with zeros
            padded_s = np.pad(s, ((0, pad_rows), (0, pad_cols)), mode='constant', constant_values=0)
            padded.append(padded_s)
        return padded

    def apply_offsets_to_slices(self, slices, offsets):
        """Shift each slice by (dy, dx) using zero padding; keep same shape as input."""
        if not slices:
            return []
        H, W = slices[0].shape
        shifted = []
        for s, (dy, dx) in zip(slices, offsets):
            out = np.zeros_like(s)
            # Compute source and destination bounds
            src_y0 = max(0, -dy)
            src_y1 = min(H, H - dy)
            dst_y0 = max(0, dy)
            dst_y1 = dst_y0 + (src_y1 - src_y0)

            src_x0 = max(0, -dx)
            src_x1 = min(W, W - dx)
            dst_x0 = max(0, dx)
            dst_x1 = dst_x0 + (src_x1 - src_x0)

            if src_y1 > src_y0 and src_x1 > src_x0 and dst_y1 > dst_y0 and dst_x1 > dst_x0:
                out[dst_y0:dst_y1, dst_x0:dst_x1] = s[src_y0:src_y1, src_x0:src_x1]
            shifted.append(out)
        return shifted

    def build_zstack_tab(self):
        control_container, control_frame = self._make_scrollable_control_panel(self.zstack_tab)
        control_container.pack(side=tk.LEFT, fill=tk.Y)
        self._add_report_issue_button(control_frame)

        display_frame = tk.Frame(self.zstack_tab)
        display_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        slices_group = ttk.LabelFrame(control_frame, text="Slices", padding=10)
        slices_group.pack(fill=tk.X, pady=(0, 5))
        btn_row = ttk.Frame(slices_group)
        btn_row.pack(fill=tk.X)
        ttk.Button(btn_row, text="Add", command=self.zstack_add_slice, width=8).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(btn_row, text="Clear", command=self.zstack_clear_slices, style="Red.TButton", width=8).pack(side=tk.LEFT)
        self.zstack_listbox = tk.Listbox(slices_group, height=5, font=("TkDefaultFont", 12), bg="#f0f0f0", highlightthickness=0)
        self.zstack_listbox.pack(fill=tk.X, pady=(4, 4))
        self.zstack_listbox.bind('<<ListboxSelect>>', lambda e: self.update_zstack_offset_label())
        self.zstack_offset_label = ttk.Label(slices_group, text="Offset (dy, dx): --, --", style="Status.TLabel")
        self.zstack_offset_label.pack(anchor='w')

        nudge_group = ttk.LabelFrame(control_frame, text="Nudge", padding=10)
        nudge_group.pack(fill=tk.X, pady=(0, 5))
        nudge_frame = ttk.Frame(nudge_group)
        nudge_frame.pack(pady=(0, 4))
        up_btn = ttk.Button(nudge_frame, text="↑", width=3, command=lambda: self.zstack_nudge_selected( -1,  0))
        lf_btn = ttk.Button(nudge_frame, text="←", width=3, command=lambda: self.zstack_nudge_selected(  0, -1))
        dn_btn = ttk.Button(nudge_frame, text="↓", width=3, command=lambda: self.zstack_nudge_selected(  1,  0))
        rt_btn = ttk.Button(nudge_frame, text="→", width=3, command=lambda: self.zstack_nudge_selected(  0,  1))
        up_btn.grid(row=0, column=1)
        lf_btn.grid(row=1, column=0)
        dn_btn.grid(row=1, column=1)
        rt_btn.grid(row=1, column=2)
        step_frame = ttk.Frame(nudge_group)
        step_frame.pack(fill=tk.X)
        ttk.Label(step_frame, text="Step (px):").pack(side=tk.LEFT)
        self.zstack_step_spin = tk.Spinbox(step_frame, from_=1, to=100, increment=1, width=5, textvariable=self.zstack_nudge_step, font=("TkDefaultFont", 12), bg="#f0f0f0", highlightthickness=0)
        self.zstack_step_spin.pack(side=tk.LEFT, padx=(4, 0))
        ttk.Button(step_frame, text="1", width=2, command=lambda: self.zstack_nudge_step.set(1)).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(step_frame, text="5", width=2, command=lambda: self.zstack_nudge_step.set(5)).pack(side=tk.LEFT)
        ttk.Button(step_frame, text="10", width=2, command=lambda: self.zstack_nudge_step.set(10)).pack(side=tk.LEFT)
        reset_frame = ttk.Frame(nudge_group)
        reset_frame.pack(fill=tk.X, pady=(2, 0))
        ttk.Button(reset_frame, text="Reset sel.", command=self.zstack_reset_selected_offset, width=8).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(reset_frame, text="Reset all", command=self.zstack_reset_all_offsets, width=8).pack(side=tk.LEFT)

        colormap_group = ttk.LabelFrame(control_frame, text="Colormap & range", padding=10)
        colormap_group.pack(fill=tk.X, pady=(0, 5))
        zcmap_menu = ttk.Combobox(colormap_group, textvariable=self.zstack_colormap, values=plt.colormaps(), font=("TkDefaultFont", 12), width=12)
        zcmap_menu.pack(fill=tk.X, pady=(0, 4))
        min_label_frame = ttk.Frame(colormap_group)
        min_label_frame.pack(fill=tk.X)
        ttk.Label(min_label_frame, text="Min").pack(side=tk.LEFT)
        ttk.Button(min_label_frame, text="Set 0", command=self.set_zstack_min_to_zero, width=6).pack(side=tk.RIGHT, padx=(5, 0))
        self.zmin_val_label = ttk.Label(colormap_group, text="0.00")
        self.zmin_val_label.pack(anchor='w')
        self.zmin_slider = ttk.Scale(colormap_group, from_=0, to=1, orient=tk.HORIZONTAL,
                                     variable=self.zstack_min)
        self.zmin_slider.pack(fill=tk.X, pady=(0, 2))
        def _zmin_motion(e):
            self.zmin_val_label.config(text=f"{self.zstack_min.get():.2f}")
            self.zstack_render_preview()
        self.zmin_slider.bind("<B1-Motion>", _zmin_motion)
        self.zmin_slider.bind("<ButtonRelease-1>", _zmin_motion)
        ttk.Label(colormap_group, text="Max").pack(anchor='w')
        self.zmax_val_label = ttk.Label(colormap_group, text="1.00")
        self.zmax_val_label.pack(anchor='w')
        self.zmax_slider = ttk.Scale(colormap_group, from_=0, to=1, orient=tk.HORIZONTAL,
                                     variable=self.zstack_max)
        self.zmax_slider.pack(fill=tk.X, pady=(0, 2))
        def _zmax_motion(e):
            self.zmax_val_label.config(text=f"{self.zstack_max.get():.2f}")
            self.zstack_render_preview()
        self.zmax_slider.bind("<B1-Motion>", _zmax_motion)
        self.zmax_slider.bind("<ButtonRelease-1>", _zmax_motion)
        zcap_frame = ttk.Frame(colormap_group)
        zcap_frame.pack(fill=tk.X)
        ttk.Label(zcap_frame, text="Slider max:").pack(side=tk.LEFT)
        zcap_entry = ttk.Entry(zcap_frame, textvariable=self.zmax_slider_limit, width=8)
        zcap_entry.pack(side=tk.LEFT, padx=(5, 0))
        zcap_entry.bind("<Return>", lambda e: self.set_zmax_slider_limit())
        zcap_entry.bind("<FocusOut>", lambda e: self.set_zmax_slider_limit())
        ttk.Checkbutton(colormap_group, text="Auto-pad", variable=self.zstack_auto_pad).pack(anchor='w')
        ttk.Checkbutton(colormap_group, text="Show overlay", variable=self.zstack_show_overlay).pack(anchor='w')

        actions_group = ttk.LabelFrame(control_frame, text="Actions", padding=10)
        actions_group.pack(fill=tk.X, pady=(0, 5))
        ttk.Button(actions_group, text="Preview", command=self.zstack_render_preview, width=10).pack(pady=(0, 2))
        ttk.Button(actions_group, text="Sum Slices", command=self.zstack_sum_slices, style="Green.TButton", width=10).pack(pady=(0, 2))
        ttk.Button(actions_group, text="Save summed", command=self.zstack_save_sum, width=10).pack(pady=(0, 0))

        self.zstack_figure, self.zstack_ax = plt.subplots()
        self.zstack_ax.axis('off')
        self.zstack_canvas = FigureCanvasTkAgg(self.zstack_figure, master=display_frame)
        self.zstack_canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

    def zstack_add_slice(self):
        path = filedialog.askopenfilename(filetypes=[("Excel files", "*.xlsx"), ("CSV files", "*.csv")])
        if not path:
            return
        try:
            mat = self._load_matrix_file(path)
            self.zstack_slices.append(mat)
            self.zstack_offsets.append((0, 0))
            self.zstack_file_labels.append(os.path.basename(path))
            self.zstack_listbox.insert(tk.END, f"{os.path.basename(path)}  {mat.shape}")
            # Update sliders to data range
            min_val = float(np.nanmin(mat)) if np.isfinite(np.nanmin(mat)) else 0.0
            max_val = float(np.nanmax(mat)) if np.isfinite(np.nanmax(mat)) else 1.0
            self.zstack_min.set(min_val)
            self.zstack_max.set(max_val)
            self.zmin_slider.config(from_=min_val, to=max_val)
            self.zmax_slider.config(from_=min_val, to=max_val)
            self.zmin_slider.set(min_val)
            self.zmax_slider.set(max_val)
            self.zmin_val_label.config(text=f"{min_val:.2f}")
            self.zmax_val_label.config(text=f"{max_val:.2f}")
            self.zmax_slider_limit.set(round(max_val))
            self.zstack_render_preview()
            self.update_zstack_offset_label()
        except Exception as e:
            custom_dialogs.showerror(self.root, "Error", f"Failed to load slice:\n{e}")

    def set_zmax_slider_limit(self):
        try:
            val = float(self.zmax_slider_limit.get())
            min_val = self.zmax_slider.cget('from')
            if val > min_val:
                self.zmax_slider.config(to=val)
                # Adjust min slider upper bound as well to maintain consistency
                self.zmin_slider.config(to=val)
                if self.zstack_max.get() > val:
                    self.zstack_max.set(val)
                self.zmax_val_label.config(text=f"{self.zstack_max.get():.2f}")
                self.zmax_slider_limit.set(val)
                self.zstack_render_preview()
            else:
                self.zmax_slider_limit.set(self.zmax_slider.cget('to'))
        except Exception:
            self.zmax_slider_limit.set(self.zmax_slider.cget('to'))

    def set_zstack_min_to_zero(self):
        """Set Z-stack min value to zero."""
        self.zstack_min.set(0.0)
        self.zstack_render_preview()

    def zstack_clear_slices(self):
        self.zstack_slices = []
        self.zstack_offsets = []
        self.zstack_file_labels = []
        self.zstack_listbox.delete(0, tk.END)
        # Remove colorbar if it exists
        if self._zstack_colorbar is not None:
            try:
                self._zstack_colorbar.remove()
            except Exception:
                pass
            self._zstack_colorbar = None
        self.zstack_ax.clear()
        self.zstack_ax.axis('off')
        # Reset figure layout to remove colorbar space
        self.zstack_figure.tight_layout()
        self.zstack_canvas.draw()

    def update_zstack_offset_label(self):
        try:
            idxs = self.zstack_listbox.curselection()
            if not idxs:
                self.zstack_offset_label.config(text="Offset (dy, dx): --, --")
                return
            i = idxs[0]
            dy, dx = self.zstack_offsets[i]
            self.zstack_offset_label.config(text=f"Offset (dy, dx): {dy}, {dx}")
        except Exception:
            self.zstack_offset_label.config(text="Offset (dy, dx): --, --")

    def zstack_nudge_selected(self, dy, dx):
        idxs = self.zstack_listbox.curselection()
        if not idxs:
            return
        i = idxs[0]
        step = max(1, int(self.zstack_nudge_step.get()))
        cur_dy, cur_dx = self.zstack_offsets[i]
        self.zstack_offsets[i] = (cur_dy + dy * step, cur_dx + dx * step)
        self.update_zstack_offset_label()
        self.zstack_render_preview()

    def zstack_reset_selected_offset(self):
        idxs = self.zstack_listbox.curselection()
        if not idxs:
            return
        i = idxs[0]
        self.zstack_offsets[i] = (0, 0)
        self.update_zstack_offset_label()
        self.zstack_render_preview()

    def zstack_reset_all_offsets(self):
        self.zstack_offsets = [(0, 0) for _ in self.zstack_offsets]
        self.update_zstack_offset_label()
        self.zstack_render_preview()

    def zstack_render_preview(self):
        if not self.zstack_slices:
            return
        slices = [np.array(s, dtype=float) for s in self.zstack_slices]
        for s in slices:
            s[np.isnan(s)] = 0
        if self.zstack_auto_pad.get():
            slices = self.pad_slices_to_same_size(slices)
        # Apply offsets (ensure list matches length)
        if len(self.zstack_offsets) == len(slices):
            slices = self.apply_offsets_to_slices(slices, self.zstack_offsets)
        self.zstack_ax.clear()
        self.zstack_ax.axis('off')
        # Remove colorbar if it exists (preview doesn't show colorbar)
        if self._zstack_colorbar is not None:
            try:
                self._zstack_colorbar.remove()
            except Exception:
                pass
            self._zstack_colorbar = None
        vmin = self.zstack_min.get()
        vmax = self.zstack_max.get()
        if self.zstack_show_overlay.get():
            # Overlay with decreasing alpha so all are visible
            num = len(slices)
            base_alpha = 0.6 if num <= 2 else max(0.25, 0.8/num)
            for idx, s in enumerate(slices):
                alpha = base_alpha
                im = self.zstack_ax.imshow(s, cmap=self.zstack_colormap.get(), vmin=vmin, vmax=vmax, alpha=alpha, aspect='equal')
        else:
            # Show first slice only
            im = self.zstack_ax.imshow(slices[0], cmap=self.zstack_colormap.get(), vmin=vmin, vmax=vmax, aspect='equal')
        self.zstack_ax.set_aspect('equal')
        # Reset layout to use full figure space when no colorbar
        self.zstack_figure.tight_layout()
        self.zstack_canvas.draw()

    def zstack_sum_slices(self):
        if not self.zstack_slices:
            custom_dialogs.showwarning(self.root, "No Slices", "Please add at least one slice.")
            return
        slices = [np.array(s, dtype=float) for s in self.zstack_slices]
        for s in slices:
            s[np.isnan(s)] = 0
        if self.zstack_auto_pad.get():
            slices = self.pad_slices_to_same_size(slices)
        if len(self.zstack_offsets) == len(slices):
            slices = self.apply_offsets_to_slices(slices, self.zstack_offsets)
        # Sum pixel-wise
        total = np.zeros_like(slices[0], dtype=float)
        for s in slices:
            total += s
        self.zstack_sum_matrix = total
        # Render summed
        self.zstack_ax.clear()
        self.zstack_ax.axis('off')
        # Remove existing colorbar if it exists
        if self._zstack_colorbar is not None:
            try:
                self._zstack_colorbar.remove()
            except Exception:
                pass
            self._zstack_colorbar = None
        im = self.zstack_ax.imshow(total, cmap=self.zstack_colormap.get(), vmin=self.zstack_min.get(), vmax=self.zstack_max.get(), aspect='equal')
        self.zstack_ax.set_aspect('equal')
        self._zstack_colorbar = self.zstack_figure.colorbar(im, ax=self.zstack_ax, fraction=0.046, pad=0.04, shrink=0.4, label="Sum")
        self._zstack_colorbar.set_label("Sum", fontfamily='Arial', fontsize=14)
        self._zstack_colorbar.ax.tick_params(labelsize=12)
        self.zstack_figure.tight_layout()
        self.zstack_canvas.draw()
        custom_dialogs.showinfo(self.root, "Done", f"Summed {len(slices)} slice(s).")

    def zstack_save_sum(self):
        if self.zstack_sum_matrix is None:
            custom_dialogs.showwarning(self.root, "Nothing to Save", "Please sum slices first.")
            return
        # Default filename: Muad'Data/ScaleBarOn convention (Element Viewer friendly)
        default_name = "Summed Total matrix.xlsx"
        if self.zstack_file_labels:
            parsed = self.parse_matrix_filename(self.zstack_file_labels[0])
            if parsed:
                sample, element, unit_type = parsed
                default_name = f"Summed {element} matrix.xlsx"
        out_path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel files", "*.xlsx"), ("CSV files", "*.csv")],
            initialfile=default_name,
        )
        if not out_path:
            return
        try:
            if out_path.endswith('.xlsx'):
                # Save to Excel via pandas
                df = pd.DataFrame(self.zstack_sum_matrix)
                df.to_excel(out_path, header=False, index=False)
            else:
                # Default to CSV
                np.savetxt(out_path, self.zstack_sum_matrix, delimiter=",", fmt='%g')
            custom_dialogs.showinfo(self.root, "Saved", f"Saved summed matrix to: {out_path}")
        except Exception as e:
            custom_dialogs.showerror(self.root, "Error", f"Failed to save summed matrix:\n{e}")

    def build_single_tab(self):
        control_container, control_frame = self._make_scrollable_control_panel(self.single_tab)
        control_container.pack(side=tk.LEFT, fill=tk.Y)
        self._add_report_issue_button(control_frame)

        display_frame = tk.Frame(self.single_tab)
        display_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        # --- Load ---
        load_group = self._create_collapsible_group(control_frame, "Load", expanded=True)
        load_grid = ttk.Frame(load_group)
        load_grid.pack(fill=tk.X)
        load_grid.columnconfigure(0, weight=1, uniform="load")
        load_grid.columnconfigure(1, weight=1, uniform="load")
        ttk.Button(load_grid, text="Matrix", command=self.load_single_file, width=11).grid(
            row=0, column=0, sticky="ew", padx=(0, 3), pady=(0, 6)
        )
        ttk.Button(load_grid, text="Import HDF5", command=self.import_hdf5_session, width=11).grid(
            row=0, column=1, sticky="ew", padx=(3, 0), pady=(0, 6)
        )
        loaded_col = ttk.Frame(load_grid)
        loaded_col.grid(row=1, column=0, sticky="nw", padx=(2, 4))
        ttk.Label(loaded_col, text="LOADED:", font=("TkDefaultFont", 11, "italic")).pack(anchor="w")
        self.single_file_label = ttk.Label(
            loaded_col,
            text="None",
            font=("TkDefaultFont", 11, "italic"),
            wraplength=100,
            justify="left",
        )
        self.single_file_label.pack(anchor="w")

        selectors = ttk.Frame(load_grid)
        selectors.grid(row=1, column=1, sticky="new")
        self.hdf5_selectors_frame = selectors
        ttk.Label(selectors, text="Sample").pack(anchor=tk.CENTER)
        self.hdf5_sample_combo = ttk.Combobox(
            selectors, textvariable=self.hdf5_sample, state="disabled", width=11
        )
        self.hdf5_sample_combo.pack(fill=tk.X, pady=(0, 4))
        self.hdf5_sample_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_hdf5_sample_changed())
        ttk.Label(selectors, text="Units").pack(anchor=tk.CENTER)
        self.hdf5_unit_combo = ttk.Combobox(
            selectors, textvariable=self.hdf5_unit, state="disabled", width=11
        )
        self.hdf5_unit_combo.pack(fill=tk.X, pady=(0, 4))
        self.hdf5_unit_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_hdf5_unit_changed())
        ttk.Label(selectors, text="Element").pack(anchor=tk.CENTER)
        self.hdf5_element_combo = ttk.Combobox(
            selectors, textvariable=self.hdf5_element, state="disabled", width=11
        )
        self.hdf5_element_combo.pack(fill=tk.X, pady=(0, 4))
        self.hdf5_session_label = ttk.Label(
            load_grid, text="", style="Status.TLabel", wraplength=220, justify="left"
        )
        self.hdf5_session_label.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.hdf5_session_label.grid_remove()

        # --- Display ---
        display_group = self._create_collapsible_group(control_frame, "Display", expanded=True)
        ttk.Label(display_group, text="Colormap").pack(anchor="w")
        cmap_menu = ttk.Combobox(
            display_group,
            textvariable=self.single_colormap,
            values=plt.colormaps(),
            font=("TkDefaultFont", 12),
            width=18,
        )
        cmap_menu.pack(fill=tk.X, pady=(0, 4))
        min_label_frame = ttk.Frame(display_group)
        min_label_frame.pack(fill=tk.X)
        ttk.Label(min_label_frame, text="Min Value").pack(side=tk.LEFT)
        ttk.Button(min_label_frame, text="Set to 0", command=self.set_single_min_to_zero, width=8).pack(side=tk.RIGHT, padx=(5, 0))
        self.min_val_label = ttk.Label(display_group, text="0.00")
        self.min_val_label.pack(anchor="w")
        self.min_slider = ttk.Scale(display_group, from_=0, to=1, orient=tk.HORIZONTAL, variable=self.single_min)
        self.min_slider.pack(fill=tk.X, pady=(0, 2))
        def _single_min_motion(e):
            self.min_val_label.config(text=f"{self.single_min.get():.2f}")
            self.view_single_map(update_layout=False)
        self.min_slider.bind("<ButtonRelease-1>", _single_min_motion)
        self.min_slider.bind("<B1-Motion>", _single_min_motion)
        ttk.Label(display_group, text="Max Value").pack(anchor="w")
        self.max_val_label = ttk.Label(display_group, text="1.00")
        self.max_val_label.pack(anchor="w")
        max_slider_frame = ttk.Frame(display_group)
        max_slider_frame.pack(fill=tk.X)
        self.max_slider = ttk.Scale(max_slider_frame, from_=0, to=1, orient=tk.HORIZONTAL, variable=self.single_max)
        self.max_slider.pack(side=tk.LEFT, fill=tk.X, expand=True)
        def _single_max_motion(e):
            self.max_val_label.config(text=f"{self.single_max.get():.2f}")
            self.view_single_map(update_layout=False)
        self.max_slider.bind("<ButtonRelease-1>", _single_max_motion)
        self.max_slider.bind("<B1-Motion>", _single_max_motion)
        slider_max_frame = ttk.Frame(display_group)
        slider_max_frame.pack(fill=tk.X, pady=(2, 0))
        ttk.Label(slider_max_frame, text="Slider Max:").pack(side=tk.LEFT)
        self.max_slider_limit_entry = ttk.Entry(slider_max_frame, textvariable=self.max_slider_limit, width=6)
        self.max_slider_limit_entry.pack(side=tk.LEFT)
        self.max_slider_limit_entry.bind("<Return>", lambda e: self.set_max_slider_limit())
        self.max_slider_limit_entry.bind("<FocusOut>", lambda e: self.set_max_slider_limit())
        ttk.Checkbutton(display_group, text="Show Color Bar", variable=self.show_colorbar, command=self.view_single_map).pack(anchor="w")
        ttk.Checkbutton(display_group, text="Show Scale Bar", variable=self.show_scalebar, command=self.view_single_map).pack(anchor="w")

        # --- Update & Export ---
        commands_group = self._create_collapsible_group(control_frame, "Update & Export", expanded=True)
        elem_action_frame = ttk.Frame(commands_group)
        elem_action_frame.pack(fill=tk.X, pady=(4, 2))
        viewmap_icon = self.button_icons.get('viewmap')
        view_cell = ttk.Frame(elem_action_frame)
        view_cell.pack(side=tk.LEFT, padx=(0, 10))
        ttk.Label(view_cell, text="View Map", style="Hint.TLabel").pack(pady=(0, 2))
        if viewmap_icon:
            view_btn = tk.Button(
                view_cell,
                image=viewmap_icon,
                command=self.view_single_map,
                padx=4,
                pady=12,
                bg='#f0f0f0',
                relief='raised',
                activebackground='#4CAF50',
            )
            view_btn.image = viewmap_icon
            view_btn.pack(anchor=tk.CENTER)
        else:
            ttk.Button(
                view_cell,
                text="View",
                command=self.view_single_map,
                width=8,
            ).pack(anchor=tk.CENTER)
        save_icon = self.button_icons.get('save')
        save_cell = ttk.Frame(elem_action_frame)
        save_cell.pack(side=tk.LEFT, padx=(0, 10))
        ttk.Label(save_cell, text="Save", style="Hint.TLabel").pack(pady=(0, 2))
        if save_icon:
            save_btn = tk.Button(save_cell, image=save_icon, command=self.save_single_image, padx=4, pady=12, bg='#f0f0f0', relief='raised', activebackground='#4CAF50')
            save_btn.image = save_icon
            save_btn.pack(anchor=tk.CENTER)
        else:
            ttk.Button(save_cell, text="Save", command=self.save_single_image, width=8).pack(anchor=tk.CENTER)
        map_math_icon = self.button_icons.get('map_math')
        map_math_cell = ttk.Frame(elem_action_frame)
        map_math_cell.pack(side=tk.LEFT, padx=(0, 10))
        ttk.Label(map_math_cell, text="Map Math", style="Hint.TLabel").pack(pady=(0, 2))
        if map_math_icon:
            math_btn = tk.Button(map_math_cell, image=map_math_icon, command=self.open_map_math, padx=4, pady=12, bg='#f0f0f0', relief='raised', activebackground='#4CAF50')
            math_btn.image = map_math_icon
            math_btn.pack(anchor=tk.CENTER)
        else:
            ttk.Button(map_math_cell, text="Map Math", command=self.open_map_math, style="Green.TButton", width=10).pack(anchor=tk.CENTER)
        export_fmt_row = ttk.Frame(commands_group)
        export_fmt_row.pack(fill=tk.X, pady=(6, 0))
        ttk.Label(export_fmt_row, text="Export format:").pack(side=tk.LEFT)
        ttk.Combobox(
            export_fmt_row,
            textvariable=self.export_image_format,
            values=["PNG", "TIFF"],
            width=6,
            state="readonly",
        ).pack(side=tk.LEFT, padx=(5, 0))

        # --- Scale bar ---
        scale_group = self._create_collapsible_group(control_frame, "Scale Bar", expanded=False)
        scale_grid = ttk.Frame(scale_group)
        scale_grid.pack(fill=tk.X)
        ttk.Label(scale_grid, text="Pixel size (µm)").grid(row=0, column=0, sticky="w", pady=1)
        self.pixel_size_entry = ttk.Entry(scale_grid, textvariable=self.pixel_size, width=4)
        self.pixel_size_entry.grid(row=0, column=1, sticky="w", padx=(8, 0), pady=1)
        self.pixel_size_entry.bind("<Return>", lambda e: self.view_single_map())
        self.pixel_size_entry.bind("<FocusOut>", lambda e: self.view_single_map())
        ttk.Label(scale_grid, text="Cells/pixel").grid(row=1, column=0, sticky="w", pady=1)
        self.cells_per_pixel_label = ttk.Label(
            scale_grid, text="", foreground="#8a5a00", font=("TkDefaultFont", 12, "bold")
        )
        self.cells_per_pixel_label.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=1)
        ttk.Label(scale_grid, text="Length (µm)").grid(row=2, column=0, sticky="w", pady=1)
        self.scale_length_entry = ttk.Entry(scale_grid, textvariable=self.scale_length, width=4)
        self.scale_length_entry.grid(row=2, column=1, sticky="w", padx=(8, 0), pady=1)
        self.scale_length_entry.bind("<Return>", lambda e: self.view_single_map())
        self.scale_length_entry.bind("<FocusOut>", lambda e: self.view_single_map())

        # --- Zoom & crop ---
        zoom_group = self._create_collapsible_group(control_frame, "Zoom and Crop", expanded=False)
        self.zoom_button = ttk.Button(zoom_group, text="Select region", command=self.toggle_zoom_mode, width=10)
        self.zoom_button.pack(anchor=tk.CENTER, pady=(0, 2))
        self.save_crop_button = ttk.Button(zoom_group, text="Save cropped", command=self.save_cropped_matrix, state=tk.DISABLED, width=10)
        self.save_crop_button.pack(anchor=tk.CENTER, pady=(0, 2))
        self.reset_zoom_button = ttk.Button(zoom_group, text="Reset view", command=self.reset_zoom, state=tk.DISABLED, width=10)
        self.reset_zoom_button.pack(anchor=tk.CENTER, pady=(0, 2))
        self.crop_listbox = tk.Listbox(zoom_group, height=4, exportselection=False)
        self.crop_listbox.pack(fill=tk.X, pady=(2, 2))
        self.crop_listbox.bind("<<ListboxSelect>>", self._on_crop_list_select)
        self.crop_listbox.bind("<Double-Button-1>", self._preview_saved_crop)
        ttk.Label(
            zoom_group,
            text="Reset view before the next region.",
            style="Hint.TLabel",
        ).pack(anchor=tk.W, pady=(0, 2))
        self._create_tooltip(self.crop_listbox, "Click a saved crop to outline it on the map. Double-click to view it.")
        self.remove_crop_button = ttk.Button(zoom_group, text="Remove crop", command=self.remove_selected_crop, width=12)
        self.remove_crop_button.pack(anchor=tk.CENTER, pady=(0, 2))
        self.batch_export_button = ttk.Button(zoom_group, text="Batch export", command=self.batch_export_crops, width=12)
        self.batch_export_button.pack(anchor=tk.CENTER, pady=(0, 0))
        self._create_tooltip(
            self.batch_export_button,
            "Write the saved rectangles for this element, or for every element of this sample.",
        )

        # --- Region statistics ---
        region_group = self._create_collapsible_group(control_frame, "Region Statistics", expanded=False)
        self.polygon_button = ttk.Button(region_group, text="Select ROI", command=self.toggle_polygon_mode, width=10)
        self.polygon_button.pack(anchor=tk.CENTER, pady=(0, 2))
        self.view_stats_button = ttk.Button(region_group, text="Tabulate", command=self.show_polygon_results_window, width=10)
        self.view_stats_button.pack(anchor=tk.CENTER, pady=(0, 2))
        self.clear_polygons_button = ttk.Button(region_group, text="Clear polygons", command=self.clear_all_polygons, width=10)
        self.clear_polygons_button.pack(anchor=tk.CENTER, pady=(0, 0))

        # --- Detection limit (LOD): background 3σ filtering ---
        lod_group = self._create_collapsible_group(control_frame, "Detection Limit Filter", expanded=True)
        lod_btn_row = ttk.Frame(lod_group)
        lod_btn_row.pack(fill=tk.X, pady=(0, 4))
        self.lod_select_bg_button = ttk.Button(
            lod_btn_row,
            text="Start",
            command=self.toggle_lod_background_mode,
            width=7,
        )
        self.lod_select_bg_button.pack(side=tk.LEFT, padx=(0, 4))
        self.lod_compute_button = ttk.Button(
            lod_btn_row,
            text="Compute",
            command=self.compute_lod_from_background_roi,
            width=8,
        )
        self.lod_compute_button.pack(side=tk.LEFT)

        lod_roi_row = ttk.Frame(lod_group)
        lod_roi_row.pack(fill=tk.X, pady=(2, 4))
        self.lod_save_region_button = ttk.Button(
            lod_roi_row,
            text="Save ROI",
            command=self.save_lod_background_roi_file,
            width=9,
        )
        self.lod_save_region_button.pack(side=tk.LEFT, padx=(0, 4))
        self.lod_load_region_button = ttk.Button(
            lod_roi_row,
            text="Load ROI",
            command=self.load_lod_background_roi_file,
            width=9,
        )
        self.lod_load_region_button.pack(side=tk.LEFT, padx=(0, 4))
        self.lod_apply_region_button = ttk.Button(
            lod_roi_row,
            text="Apply region",
            command=self.apply_stored_lod_background_roi,
            width=9,
        )
        self.lod_apply_region_button.pack(side=tk.LEFT)
        try:
            self._create_tooltip(self.lod_save_region_button, "Save the current background polygon for LOD (JSON, reuse on other elements).")
            self._create_tooltip(self.lod_load_region_button, "Load a saved background region from a JSON file.")
            self._create_tooltip(self.lod_apply_region_button, "Apply the loaded region to this map (same image size as when saved).")
        except Exception:
            pass

        # LOD results box
        lod_results = ttk.LabelFrame(lod_group, text="LOD Results", padding=4)
        lod_results.pack(fill=tk.X, pady=(4, 4))
        self.lod_n_label = ttk.Label(lod_results, text="Background pixels: --", font=("TkDefaultFont", 12))
        self.lod_n_label.pack(anchor='center', pady=(2, 0))
        self.lod_mean_label = ttk.Label(lod_results, text="Mean background: --", font=("TkDefaultFont", 12))
        self.lod_mean_label.pack(anchor='center', pady=(1, 0))
        self.lod_sigma_label = ttk.Label(lod_results, text="SD Background: --", font=("TkDefaultFont", 12))
        self.lod_sigma_label.pack(anchor='center', pady=(1, 0))
        self.lod_value_label = ttk.Label(lod_results, text="LOD: --", font=("TkDefaultFont", 12, "bold"))
        self.lod_value_label.pack(anchor='center', pady=(1, 2))

        ttk.Checkbutton(
            lod_group,
            text="Apply LOD to preview",
            variable=self.lod_apply_preview,
            command=self._on_lod_apply_preview_toggle,
        ).pack(anchor='center')
        save_flag_cell = ttk.Frame(lod_group)
        save_flag_cell.pack(anchor='center', pady=(3, 0))
        ttk.Label(save_flag_cell, text="Save flag matrix", style="Hint.TLabel").pack(pady=(0, 2))

        save_flag_icon = self.button_icons.get('save_flag')
        if save_flag_icon:
            btn = tk.Button(
                save_flag_cell,
                image=save_flag_icon,
                command=self.save_lod_filtered_matrix,
                padx=2,
                pady=2,
                bg=getattr(self, "_gui_bg", "#f0f0f0"),
                relief='raised',
                activebackground='#4CAF50',
            )
            btn.image = save_flag_icon
            btn.pack(anchor=tk.CENTER)
            self._create_tooltip(btn, "Save filtered (_flag)")
        else:
            # Fallback if the icon file isn't available for some reason.
            self.lod_save_button = ttk.Button(
                save_flag_cell,
                text="Save filtered (_flag)",
                command=self.save_lod_filtered_matrix,
                width=17,
            )
            self.lod_save_button.pack(anchor=tk.CENTER)

        # --- Specimen mask → ROI (beta) ---
        wand_group = self._create_collapsible_group(control_frame, "Specimen Mask -> ROI (beta)", expanded=False)
        self.magic_wand_button = ttk.Button(
            wand_group,
            text="Select",
            command=self.toggle_magic_wand_mode,
            width=10,
        )
        self.magic_wand_button.pack(anchor=tk.CENTER, pady=(0, 2))
        self.save_masked_matrix_button = ttk.Button(
            wand_group,
            text="Save masked matrix",
            command=self.save_masked_matrix,
            width=16,
        )
        self.save_masked_matrix_button.pack(anchor=tk.CENTER, pady=(0, 2))
        self._create_tooltip(
            self.save_masked_matrix_button,
            "Write a new matrix the same shape as the parent: values inside "
            "the specimen mask are copied; outside pixels are blank (NaN).",
        )
        ttk.Label(wand_group, text="Threshold × noise:", style="Hint.TLabel").pack(anchor='w', pady=(2, 0))
        wand_scale = ttk.Scale(
            wand_group,
            from_=0.0,
            to=5.0,
            orient=tk.HORIZONTAL,
            variable=self.magic_wand_k,
        )
        wand_scale.pack(fill=tk.X, padx=5, pady=(0, 4))
        # Live display of current threshold multiplier (contour level proxy)
        self.magic_wand_k_value_label = ttk.Label(
            wand_group,
            text=f"{self.magic_wand_k.get():.2f}×",
            style="Status.TLabel",
        )
        self.magic_wand_k_value_label.pack(anchor='e', padx=(0, 5), pady=(0, 2))
        ttk.Label(
            wand_group,
            text="Lower = larger mask (typical tissue). Higher = stricter, bright features only; "
            "use if the mask spills past the specimen.",
            style="Hint.TLabel",
            wraplength=220,
        ).pack(anchor='w', pady=(0, 4))
        ttk.Label(wand_group, text="Connectivity:", style="Hint.TLabel").pack(anchor='w')
        conn_frame = ttk.Frame(wand_group)
        conn_frame.pack(fill=tk.X, pady=(0, 0))
        ttk.Radiobutton(
            conn_frame,
            text="4-neighbor",
            value=4,
            variable=self.magic_wand_connectivity,
        ).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Radiobutton(
            conn_frame,
            text="8-neighbor",
            value=8,
            variable=self.magic_wand_connectivity,
        ).pack(side=tk.LEFT)

        # Visualize which internal voids are discounted from specimen stats
        # (disabled by default for speed).
        ttk.Checkbutton(
            wand_group,
            text="Show discounted holes",
            variable=self.magic_wand_draw_holes,
            command=self._on_magic_wand_draw_holes_toggle,
        ).pack(anchor="w", pady=(2, 4))

        # Discount sensitivity: only exclude holes above this size for stats/outline.
        hole_sense_frame = ttk.Frame(wand_group)
        hole_sense_frame.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(hole_sense_frame, text="Min hole area (px):", style="Hint.TLabel").pack(
            side=tk.LEFT, padx=(0, 6)
        )
        hole_spin = tk.Spinbox(
            hole_sense_frame,
            from_=0,
            to=200000,
            increment=100,
            textvariable=self.magic_wand_min_hole_area_px,
            width=7,
            command=self._on_magic_wand_min_hole_area_change,
        )
        hole_spin.pack(side=tk.LEFT)
        hole_spin.bind("<Return>", self._on_magic_wand_min_hole_area_change)
        hole_spin.bind("<FocusOut>", self._on_magic_wand_min_hole_area_change)
        self.magic_wand_min_hole_area_spinbox = hole_spin
        ttk.Label(
            hole_sense_frame,
            text="small holes kept",
            style="Hint.TLabel",
        ).pack(side=tk.LEFT, padx=(6, 0))

        self.magic_wand_k.trace_add("write", lambda *args: self._update_magic_wand_k_label())
        self.magic_wand_k_scale = wand_scale
        wand_scale.bind("<ButtonRelease-1>", self._on_magic_wand_slider_release)

        self.single_figure, self.single_ax = plt.subplots()
        self.single_ax.axis('off')
        self.single_cursor_readout_var = tk.StringVar(value="X: --   Y: --   Z: --")
        self.single_cursor_readout_label = ttk.Label(
            display_frame,
            textvariable=self.single_cursor_readout_var,
            foreground="#555555",
            font=("TkDefaultFont", 13, "normal"),
            anchor='w',
        )
        self.single_cursor_readout_label.pack(side=tk.BOTTOM, fill=tk.X, padx=(4, 2), pady=(2, 2))
        self.single_canvas = FigureCanvasTkAgg(self.single_figure, master=display_frame)
        self.single_canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        # Connect click handler for specimen selector (enabled only when magic_wand_active is True)
        self.single_canvas.mpl_connect("button_press_event", self.on_single_ax_click)
        self.single_canvas.mpl_connect("motion_notify_event", self.on_single_ax_motion)
        self.single_canvas.mpl_connect("figure_leave_event", self.on_single_ax_leave)

    def set_max_slider_limit(self):
        """Set the maximum value of the max slider from the entry box."""
        try:
            val = float(self.max_slider_limit.get())
            min_val = self.max_slider.cget('from')
            if val > min_val:
                self.max_slider.config(to=val)
                # Keep min slider's upper bound consistent with max slider's upper bound
                self.min_slider.config(to=val)
                # If the current slider value is above the new max, set it to the new max
                if self.single_max.get() > val:
                    self.single_max.set(val)
                self.min_val_label.config(text=f"{self.single_min.get():.2f}")
                self.max_val_label.config(text=f"{self.single_max.get():.2f}")
                # Update the entry to show the value actually applied
                self.max_slider_limit.set(val)
                # Update the map (layout will be updated only if colorbar changes)
                self.view_single_map()
            else:
                # If entered value is not valid, reset to current slider max
                self.max_slider_limit.set(self.max_slider.cget('to'))
        except Exception:
            # If invalid input, reset to current slider max
            self.max_slider_limit.set(self.max_slider.cget('to'))

    def set_single_min_to_zero(self):
        """Set single map min value to zero."""
        self.single_min.set(0.0)
        self.view_single_map()

    # Removed histogram functions and UI per request

    # --- Specimen selector (beta) for Element Viewer ---
    def toggle_magic_wand_mode(self):
        """Enable or disable specimen selector (Phase 1: disabled; shows 'not yet implemented')."""
        if not SPECIMEN_SELECTOR_ENABLED:
            custom_dialogs.showinfo(
                self.root,
                "Specimen mask → ROI (beta)",
                "This specimen selector is not yet implemented.\nIt will be available in a future update.",
            )
            return
        if self.single_matrix is None:
            custom_dialogs.showwarning(self.root, "No Data", "Please load a matrix file first.")
            return
        self.magic_wand_active = not self.magic_wand_active
        if self.magic_wand_active:
            # Visually emphasize active state via text and style
            self.magic_wand_button.config(text="Cancel", style="Red.TButton")
            # Reset background/seed state and prompt user
            self.magic_wand_background_value = None
            self.magic_wand_noise_scale = None
            self.magic_wand_last_mask = None
            self.magic_wand_bg_set = False
            self.magic_wand_seed_row = None
            self.magic_wand_seed_col = None
            custom_dialogs.showinfo(
                self.root,
                "Specimen mask → ROI (beta)",
                "Click on a background region (outside the sample) to set background.\n"
                "Then click inside the sample to outline it.",
            )
            # Ensure polygon mode is off to avoid conflicting handlers
            if self.polygon_active:
                self.deactivate_polygon_mode()
        else:
            self.magic_wand_button.config(text="Select", style="TButton")

    def _update_magic_wand_k_label(self):
        """Update the small label showing the current threshold multiplier."""
        try:
            k_val = float(self.magic_wand_k.get())
        except Exception:
            k_val = 0.0
        if hasattr(self, "magic_wand_k_value_label") and self.magic_wand_k_value_label is not None:
            self.magic_wand_k_value_label.config(text=f"{k_val:.2f}×")

    def _on_magic_wand_slider_release(self, event=None):
        """Apply slider-driven refinement once the user releases the knob."""
        if (
            getattr(self, "magic_wand_active", False)
            and self.magic_wand_bg_set
            and self.magic_wand_seed_row is not None
            and self.magic_wand_seed_col is not None
        ):
            # Refresh without popping dialogs
            self.run_magic_wand_selection(
                self.magic_wand_seed_row,
                self.magic_wand_seed_col,
                show_feedback=False,
            )

    def _on_magic_wand_draw_holes_toggle(self):
        """Redraw only overlays (no stats recompute) when toggling hole outlines."""
        try:
            # draw_polygon_overlays clears/repacks polygon patches on top of the current image.
            self.draw_polygon_overlays()
            if getattr(self, "single_canvas", None) is not None:
                self.single_canvas.draw()
        except Exception:
            pass

    def _on_magic_wand_min_hole_area_change(self, event=None):
        """Re-run specimen selection after min-hole-area edits for fast iterative tuning."""
        # Normalize invalid values from direct text entry.
        try:
            v = int(float(self.magic_wand_min_hole_area_px.get()))
            if v < 0:
                v = 0
            self.magic_wand_min_hole_area_px.set(v)
        except Exception:
            self.magic_wand_min_hole_area_px.set(0)
        if (
            getattr(self, "magic_wand_active", False)
            and self.magic_wand_bg_set
            and self.magic_wand_seed_row is not None
            and self.magic_wand_seed_col is not None
        ):
            self.run_magic_wand_selection(
                self.magic_wand_seed_row,
                self.magic_wand_seed_col,
                show_feedback=False,
            )

    def on_single_ax_click(self, event):
        """Handle mouse clicks on the single-element map for magic-wand selection."""
        if not self.magic_wand_active:
            return
        if event.inaxes is not self.single_ax:
            return
        if self.single_matrix is None:
            return
        if event.xdata is None or event.ydata is None:
            return
        row, col = self._single_coords_to_indices(event.xdata, event.ydata)
        if row is None or col is None:
            return
        # First click in wand mode sets background from a local patch
        if not self.magic_wand_bg_set:
            self._set_magic_wand_background_from_click(row, col)
            return
        # Subsequent clicks outline the sample region containing the seed
        self.magic_wand_seed_row = row
        self.magic_wand_seed_col = col
        self.run_magic_wand_selection(row, col, show_feedback=True)

    def on_single_ax_motion(self, event):
        """Live Element Viewer readout: matrix X/Y index and pixel value (Z)."""
        if getattr(self, "single_cursor_readout_var", None) is None:
            return
        if self.single_matrix is None or event.inaxes is not self.single_ax:
            self.single_cursor_readout_var.set("X: --   Y: --   Z: --")
            return
        if event.xdata is None or event.ydata is None:
            self.single_cursor_readout_var.set("X: --   Y: --   Z: --")
            return
        row, col = self._single_coords_to_indices(event.xdata, event.ydata)
        if row is None or col is None:
            self.single_cursor_readout_var.set("X: --   Y: --   Z: --")
            return
        try:
            z = float(self.single_matrix[row, col])
        except Exception:
            self.single_cursor_readout_var.set("X: --   Y: --   Z: --")
            return
        z_str = "NaN" if np.isnan(z) else f"{z:.4g}"
        self.single_cursor_readout_var.set(f"X: {col}   Y: {row}   Z: {z_str}")

    def on_single_ax_leave(self, event=None):
        """Clear live Element Viewer readout when mouse exits the figure."""
        if getattr(self, "single_cursor_readout_var", None) is not None:
            self.single_cursor_readout_var.set("X: --   Y: --   Z: --")

    def _single_coords_to_indices(self, xdata, ydata):
        """Convert Element Viewer data coords to (row, col) indices on self.single_matrix."""
        if self.single_matrix is None:
            return None, None
        H, W = self.single_matrix.shape
        ext = getattr(self, '_single_extent_um', None)
        if ext:
            dx, _H, _W = ext
            if dx <= 0:
                return None, None
            col = int(round(xdata / dx))
            row = int(round(H - ydata / dx))
        else:
            # Match polygon ROI coordinate convention (no +0.5 offset).
            # The polygon tool uses `int(event.xdata)` / `int(event.ydata)` when ext is None.
            col = int(xdata)
            row = int(ydata)
        # Clamp to valid indices
        col = max(0, min(col, W - 1))
        row = max(0, min(row, H - 1))
        return row, col

    # --- LOD (limit of detection) workflow ---
    def toggle_lod_background_mode(self):
        """Toggle interactive polygon selection for LOD background ROI."""
        if self.single_matrix is None:
            custom_dialogs.showwarning(self.root, "No Data", "Please load a matrix file first.")
            return
        if not self.lod_bg_active:
            self.lod_bg_active = True
            self.lod_bg_vertices = []
            self.lod_select_bg_button.config(text="Cancel", style="Red.TButton")
            # Avoid interaction conflicts with other drawing modes.
            if self.polygon_active:
                self.deactivate_polygon_mode()
            if self.zoom_active:
                self.deactivate_zoom_mode()
            if self.magic_wand_active:
                self.magic_wand_active = False
                if hasattr(self, "magic_wand_button") and self.magic_wand_button is not None:
                    self.magic_wand_button.config(text="Select", style="TButton")
            self.lod_bg_cid = self.single_canvas.mpl_connect('button_press_event', self.on_lod_background_click)
            custom_dialogs.showinfo(
                self.root,
                "Background region for LOD",
                "Click to place vertices for a specimen-free background region.\nDouble-click (or click the first vertex) to complete.",
            )
            self.lod_show_scan_boundary = True
            self.view_single_map(update_layout=False)
        else:
            self.deactivate_lod_background_mode()

    def deactivate_lod_background_mode(self, clear_vertices=True):
        """Exit LOD background ROI selection mode."""
        self.lod_bg_active = False
        self.lod_show_scan_boundary = False
        if clear_vertices:
            self.lod_bg_vertices = []
        if hasattr(self, "lod_select_bg_button") and self.lod_select_bg_button is not None:
            self.lod_select_bg_button.config(text="Start", style="TButton")
        if hasattr(self, 'lod_bg_cid'):
            self.single_canvas.mpl_disconnect(self.lod_bg_cid)
        self.view_single_map()

    def on_lod_background_click(self, event):
        """Handle interactive clicks for LOD background polygon."""
        if not self.lod_bg_active or event.inaxes != self.single_ax:
            return
        if event.xdata is None or event.ydata is None:
            return
        row, col = self._single_coords_to_indices(event.xdata, event.ydata)
        if row is None or col is None:
            return
        x, y = int(col), int(row)
        if event.dblclick:
            if len(self.lod_bg_vertices) == 0 or self.lod_bg_vertices[-1] != (x, y):
                self.lod_bg_vertices.append((x, y))
            if len(self.lod_bg_vertices) >= 3:
                self.complete_lod_background_polygon()
            return
        if len(self.lod_bg_vertices) >= 3:
            x0, y0 = self.lod_bg_vertices[0]
            if abs(x - x0) < 5 and abs(y - y0) < 5:
                self.complete_lod_background_polygon()
                return
        self.lod_bg_vertices.append((x, y))
        self.view_single_map(update_layout=False)

    def complete_lod_background_polygon(self):
        """Finalize LOD background ROI and build background mask."""
        if len(self.lod_bg_vertices) < 3:
            custom_dialogs.showwarning(self.root, "Invalid region", "The background region needs at least 3 vertices.")
            self.lod_bg_vertices = []
            self.view_single_map()
            return
        self.lod_bg_mask = self._polygon_vertices_to_mask(self.lod_bg_vertices)
        self.deactivate_lod_background_mode(clear_vertices=False)
        self.view_single_map()

    def _polygon_vertices_to_mask(self, vertices):
        """Create boolean mask from polygon vertices in matrix index coords."""
        if self.single_matrix is None or vertices is None or len(vertices) < 3:
            return None
        h, w = self.single_matrix.shape
        y_coords, x_coords = np.mgrid[0:h, 0:w]
        points = np.column_stack([x_coords.ravel(), y_coords.ravel()])
        from matplotlib.path import Path
        mask = Path(vertices).contains_points(points).reshape(h, w)
        return np.asarray(mask, dtype=bool)

    def _lod_finite_data_bbox(self):
        """Inclusive (c0, c1, r0, r1) for finite pixels; full frame if all finite; None if no finite data."""
        if self.single_matrix is None:
            return None
        m = self.single_matrix
        H, W = m.shape
        valid = np.isfinite(m)
        if not np.any(valid):
            return None
        if np.all(valid):
            return (0, W - 1, 0, H - 1)
        rows = np.any(valid, axis=1)
        cols = np.any(valid, axis=0)
        ridx = np.where(rows)[0]
        cidx = np.where(cols)[0]
        return (int(cidx[0]), int(cidx[-1]), int(ridx[0]), int(ridx[-1]))

    def _lod_overlay_colors(self):
        """High-contrast marker/line colors for the LOD background ROI overlay."""
        try:
            import matplotlib
            cmap = matplotlib.colormaps.get_cmap(self.single_colormap.get())
            bg = cmap(0.0)
            brightness = float(np.mean(bg[:3]))
        except Exception:
            brightness = 0.5
        if brightness < 0.5:
            return "white", "black"
        return "black", "white"

    def save_lod_background_roi_file(self):
        """Save background polygon vertices to JSON for reuse on other element maps (same dimensions)."""
        if self.single_matrix is None:
            custom_dialogs.showwarning(self.root, "No Data", "Please load a matrix file first.")
            return
        verts = self.lod_bg_vertices
        if not verts or len(verts) < 3:
            custom_dialogs.showwarning(
                self.root,
                "No region",
                "Complete a background region first (Start, then finish the polygon).",
            )
            return
        H, W = self.single_matrix.shape
        base = os.path.splitext(os.path.basename(self.single_file_path or "matrix"))[0]
        default_name = base + "_lod_background_region.json"
        path = filedialog.asksaveasfilename(
            defaultextension=".json",
            initialfile=default_name,
            filetypes=[("JSON", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return
        data = {
            "version": 1,
            "shape": [int(H), int(W)],
            "vertices": [[float(x), float(y)] for x, y in verts],
            "description": "Muad'Data LOD background region (column, row) indices",
        }
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            self.lod_stored_roi_vertices = data["vertices"]
            self.lod_stored_roi_shape = (H, W)
            custom_dialogs.showinfo(self.root, "Saved", f"Saved background region:\n{path}")
        except Exception as e:
            custom_dialogs.showerror(self.root, "Error", f"Failed to save region file:\n{e}")

    def load_lod_background_roi_file(self):
        """Load background region vertices from JSON into memory for Apply region."""
        path = filedialog.askopenfilename(
            filetypes=[("JSON", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            sh = data.get("shape")
            verts = data.get("vertices")
            if not sh or len(sh) != 2 or not verts or len(verts) < 3:
                custom_dialogs.showerror(self.root, "Invalid file", "Expected shape and vertices (at least 3 points).")
                return
            self.lod_stored_roi_vertices = verts
            self.lod_stored_roi_shape = (int(sh[0]), int(sh[1]))
            custom_dialogs.showinfo(
                self.root,
                "Loaded",
                "Background region loaded. Use Apply region on each element map with the same dimensions.",
            )
        except Exception as e:
            custom_dialogs.showerror(self.root, "Error", f"Failed to load region file:\n{e}")

    def apply_stored_lod_background_roi(self):
        """Apply loaded (or last saved) vertices to the current matrix and rebuild the mask."""
        if self.single_matrix is None:
            custom_dialogs.showwarning(self.root, "No Data", "Please load a matrix file first.")
            return
        verts = self.lod_stored_roi_vertices
        if not verts or len(verts) < 3:
            custom_dialogs.showwarning(
                self.root,
                "No stored region",
                "Load a region file first, or save the current polygon after drawing it.",
            )
            return
        H, W = self.single_matrix.shape
        exp = self.lod_stored_roi_shape
        if exp is None or exp != (H, W):
            msg = (
                "Saved region has no shape metadata."
                if exp is None
                else f"This map is {H}×{W} but the saved region is for {exp[0]}×{exp[1]}."
            )
            custom_dialogs.showwarning(self.root, "Shape mismatch", msg)
            return
        self.lod_bg_vertices = [(int(round(v[0])), int(round(v[1]))) for v in verts]
        self.lod_bg_mask = self._polygon_vertices_to_mask(self.lod_bg_vertices)
        self.view_single_map()

    def compute_lod_from_background_roi(self):
        """Compute LOD as mean(background) + 3 * std(background) from selected ROI."""
        if self.single_matrix is None:
            custom_dialogs.showwarning(self.root, "No Data", "Please load a matrix file first.")
            return
        if self.lod_bg_mask is None:
            custom_dialogs.showwarning(
                self.root,
                "No background region",
                "Draw a region with Start, or use Apply region after loading a saved file.",
            )
            return
        vals = self.single_matrix[self.lod_bg_mask]
        vals = vals[np.isfinite(vals)]
        n = int(vals.size)
        self.lod_bg_pixel_count = n
        if n < 30:
            custom_dialogs.showwarning(
                self.root,
                "Background region too small",
                f"Need at least 30 valid background pixels. Found {n}.",
            )
            return
        mean_bg = float(np.mean(vals))
        std_bg = float(np.std(vals))
        self.lod_bg_mean = mean_bg
        self.lod_bg_std = std_bg
        self.lod_threshold = mean_bg + (3.0 * std_bg)
        self.lod_filtered_matrix = self._build_lod_filtered_matrix()
        if hasattr(self, "lod_n_label") and self.lod_n_label is not None:
            self.lod_n_label.config(text=f"Background pixels: {n}")
        if hasattr(self, "lod_mean_label") and self.lod_mean_label is not None:
            self.lod_mean_label.config(text=f"Mean background: {mean_bg:.4g}")
        if hasattr(self, "lod_sigma_label") and self.lod_sigma_label is not None:
            self.lod_sigma_label.config(text=f"SD Background: {std_bg:.4g}")
        if hasattr(self, "lod_value_label") and self.lod_value_label is not None:
            self.lod_value_label.config(text=f"LOD: {self.lod_threshold:.4g}")
        if self.lod_apply_preview.get():
            self.view_single_map()

    def _build_lod_filtered_matrix(self):
        """Return a filtered copy where values below LOD are set to NaN."""
        if self.single_matrix is None or self.lod_threshold is None:
            return None
        out = np.array(self.single_matrix, copy=True, dtype=float)
        finite = np.isfinite(out)
        out[finite & (out < float(self.lod_threshold))] = np.nan
        return out

    def _on_lod_apply_preview_toggle(self):
        """Refresh map after toggling LOD preview mode."""
        if self.lod_apply_preview.get() and self.lod_filtered_matrix is None and self.lod_threshold is not None:
            self.lod_filtered_matrix = self._build_lod_filtered_matrix()
        self.view_single_map()

    def _reset_lod_state(self):
        """Clear LOD ROI/results for a newly loaded dataset."""
        self.lod_bg_active = False
        self.lod_show_scan_boundary = False
        self.lod_bg_vertices = []
        self.lod_bg_mask = None
        self.lod_bg_pixel_count = 0
        self.lod_bg_mean = None
        self.lod_bg_std = None
        self.lod_threshold = None
        self.lod_filtered_matrix = None
        self.lod_apply_preview.set(False)
        if hasattr(self, "lod_n_label") and self.lod_n_label is not None:
            self.lod_n_label.config(text="Background pixels: --")
        if hasattr(self, "lod_mean_label") and self.lod_mean_label is not None:
            self.lod_mean_label.config(text="Mean background: --")
        if hasattr(self, "lod_sigma_label") and self.lod_sigma_label is not None:
            self.lod_sigma_label.config(text="SD Background: --")
        if hasattr(self, "lod_value_label") and self.lod_value_label is not None:
            self.lod_value_label.config(text="LOD: --")
        # Keep lod_stored_roi_* so user can Apply the same JSON across elements with matching shape
        if hasattr(self, "lod_select_bg_button") and self.lod_select_bg_button is not None:
            self.lod_select_bg_button.config(text="Start", style="TButton")

    def save_lod_filtered_matrix(self):
        """Save _flag matrix and sidecar metadata text file."""
        if self.single_matrix is None:
            custom_dialogs.showwarning(self.root, "No Data", "Please load a matrix file first.")
            return
        if self.lod_threshold is None:
            custom_dialogs.showwarning(self.root, "No LOD", "Compute LOD first.")
            return
        if self.lod_filtered_matrix is None:
            self.lod_filtered_matrix = self._build_lod_filtered_matrix()
        src = self.single_file_path or ""
        base_src, ext_src = os.path.splitext(src) if src else ("", ".xlsx")
        ext = ext_src.lower() if ext_src.lower() in (".xlsx", ".csv") else ".xlsx"
        default_name = (os.path.basename(base_src) + "_flag" + ext) if base_src else ("filtered_flag" + ext)
        save_path = filedialog.asksaveasfilename(
            defaultextension=ext,
            initialfile=default_name,
            filetypes=[("Excel files", "*.xlsx"), ("CSV files", "*.csv")],
        )
        if not save_path:
            return
        try:
            df = pd.DataFrame(self.lod_filtered_matrix)
            if save_path.lower().endswith(".csv"):
                df.to_csv(save_path, header=False, index=False)
            else:
                df.to_excel(save_path, header=False, index=False)
            self._write_lod_metadata_file(save_path)
            custom_dialogs.showinfo(self.root, "Saved", f"Saved LOD-filtered matrix:\n{save_path}")
        except Exception as e:
            custom_dialogs.showerror(self.root, "Error", f"Failed to save LOD-filtered matrix:\n{e}")

    def _combined_specimen_mask(self):
        """OR together all stored specimen masks for the current map shape.

        Returns
        -------
        (mask, n_rois) :
            ``mask`` is a bool H×W array, or ``None`` if no usable specimen
            masks are present. ``n_rois`` is how many ROI masks were combined.
        """
        if self.single_matrix is None:
            return None, 0
        h, w = self.single_matrix.shape
        combined = None
        n_rois = 0
        for poly in self.polygon_data or []:
            sm = poly.get("specimen_mask")
            if sm is None:
                continue
            m = np.asarray(sm, dtype=bool)
            if m.shape != (h, w):
                continue
            combined = m.copy() if combined is None else (combined | m)
            n_rois += 1
        return combined, n_rois

    def _build_masked_matrix(self, inclusion_mask):
        """Copy parent values inside ``inclusion_mask``; elsewhere NaN.

        Preserves parent NaNs that fall inside the mask. Shape matches parent.
        """
        parent = np.asarray(self.single_matrix, dtype=float)
        mask = np.asarray(inclusion_mask, dtype=bool)
        if mask.shape != parent.shape:
            raise ValueError(
                f"Mask shape {mask.shape} does not match matrix shape {parent.shape}"
            )
        out = np.full(parent.shape, np.nan, dtype=float)
        out[mask] = parent[mask]
        return out

    def save_masked_matrix(self):
        """Save a new matrix with only specimen-mask pixels from the parent file.

        Outside the mask, cells are blank (NaN). Same H×W as the loaded matrix
        so the result stays spatially aligned for ScaleBarOn / further Muad'Data work.
        """
        if self.single_matrix is None:
            custom_dialogs.showwarning(
                self.root, "No Data", "Please load a matrix file first."
            )
            return

        mask, n_rois = self._combined_specimen_mask()
        if mask is None or n_rois == 0:
            custom_dialogs.showwarning(
                self.root,
                "No Specimen Mask",
                "Create a specimen mask first (Specimen Mask → ROI → Select),\n"
                "then try Save masked matrix again.\n\n"
                "Tabulate only writes a statistics table; this export writes a "
                "full matrix with parent values kept inside the mask.",
            )
            return

        pixel_count = int(np.count_nonzero(mask))
        if pixel_count == 0:
            custom_dialogs.showwarning(
                self.root,
                "Empty Mask",
                "The specimen mask contains no pixels.",
            )
            return

        src = self.single_file_path or ""
        base_src, ext_src = os.path.splitext(src) if src else ("", ".xlsx")
        ext = ext_src.lower() if ext_src.lower() in (".xlsx", ".csv") else ".xlsx"
        default_name = (
            (os.path.basename(base_src) + "_masked" + ext)
            if base_src
            else ("specimen_masked" + ext)
        )
        save_path = filedialog.asksaveasfilename(
            defaultextension=ext,
            initialfile=default_name,
            filetypes=[("Excel files", "*.xlsx"), ("CSV files", "*.csv")],
        )
        if not save_path:
            return

        try:
            masked = self._build_masked_matrix(mask)
            df = pd.DataFrame(masked)
            if save_path.lower().endswith(".csv"):
                df.to_csv(save_path, header=False, index=False)
            else:
                if not save_path.lower().endswith(".xlsx"):
                    save_path += ".xlsx"
                df.to_excel(save_path, header=False, index=False)

            roi_note = (
                f"{n_rois} specimen ROI"
                if n_rois == 1
                else f"{n_rois} specimen ROIs (OR-combined)"
            )
            custom_dialogs.showinfo(
                self.root,
                "Saved",
                f"Masked matrix saved successfully!\n\n"
                f"File: {os.path.basename(save_path)}\n"
                f"Source: {roi_note}\n"
                f"Pixels kept: {pixel_count:,} of "
                f"{self.single_matrix.size:,}\n"
                f"Shape: {masked.shape} (same as parent)\n"
                f"Outside mask: blank (NaN)\n\n"
                f"You can import this into ScaleBarOn or reload it in Muad'Data.",
            )
        except Exception as e:
            custom_dialogs.showerror(
                self.root,
                "Save Error",
                f"Failed to save masked matrix:\n{e}",
            )

    def _write_lod_metadata_file(self, filtered_path):
        """Write sidecar metadata text file describing LOD calculation."""
        try:
            out = np.asarray(self.lod_filtered_matrix, dtype=float)
            finite_before = np.isfinite(self.single_matrix)
            finite_after = np.isfinite(out)
            flagged = int(np.sum(finite_before & ~finite_after))
            total = int(np.sum(finite_before))
            pct = (100.0 * flagged / total) if total > 0 else 0.0
            meta_path = os.path.splitext(filtered_path)[0] + "_lod.txt"
            lines = [
                "Muad'Data LOD filter metadata",
                f"Timestamp: {datetime.now().isoformat(timespec='seconds')}",
                f"Source file: {self.single_file_path or '(unspecified)'}",
                f"Filtered file: {filtered_path}",
                f"Background region pixels (valid): {self.lod_bg_pixel_count}",
                f"Background mean (mu_bg): {self.lod_bg_mean}",
                f"Background std (sigma_bg): {self.lod_bg_std}",
                f"LOD threshold (mu_bg + 3*sigma_bg): {self.lod_threshold}",
                f"Rule: values < LOD replaced with NaN",
                f"Flagged finite pixels: {flagged}/{total} ({pct:.2f}%)",
                "",
            ]
            with open(meta_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
        except Exception:
            pass

    def _compute_magic_wand_background_and_noise(self, mat):
        """Estimate background and noise scale from matrix values."""
        values = mat[~np.isnan(mat)]
        if values.size == 0:
            return 0.0, 1.0
        # Robust intensity prior: median background and MAD noise scale.
        # This is less sensitive to outliers/skew than percentile/IQR.
        background = float(np.nanmedian(values))
        mad = float(np.nanmedian(np.abs(values - background)))
        if not np.isfinite(mad) or mad <= 0:
            mad = float(np.nanstd(values))
        noise_scale = mad if np.isfinite(mad) and mad > 0 else 1.0
        return background, float(noise_scale)

    def _set_magic_wand_background_from_click(self, row, col, patch_radius=5):
        """Use a local patch around (row, col) to define background and noise."""
        mat = self.single_matrix
        if mat is None:
            return
        H, W = mat.shape
        r0 = max(0, row - patch_radius)
        r1 = min(H, row + patch_radius + 1)
        c0 = max(0, col - patch_radius)
        c1 = min(W, col + patch_radius + 1)
        patch = mat[r0:r1, c0:c1]
        vals = patch[~np.isnan(patch)]
        if vals.size == 0:
            # Fallback to global stats
            bg, noise = self._compute_magic_wand_background_and_noise(mat)
        else:
            # Robust patch stats: median + MAD
            bg = float(np.nanmedian(vals))
            mad = float(np.nanmedian(np.abs(vals - bg)))
            noise = mad if np.isfinite(mad) and mad > 0 else float(np.nanstd(vals))
            if not np.isfinite(noise) or noise <= 0:
                noise = 1.0
        self.magic_wand_background_value = bg
        self.magic_wand_noise_scale = noise
        self.magic_wand_bg_set = True
        custom_dialogs.showinfo(
            self.root,
            "Background set",
            "Background level has been set from the clicked region.\n"
            "Now click inside the sample to outline it.",
        )

    def _magic_wand_region_grow(self, mat, r0, c0, threshold):
        """Return boolean mask of region connected to (r0, c0) with values >= threshold."""
        H, W = mat.shape
        if np.isnan(mat[r0, c0]) or mat[r0, c0] < threshold:
            return np.zeros_like(mat, dtype=bool)
        mask = np.zeros_like(mat, dtype=bool)
        queue = [(r0, c0)]
        conn = int(self.magic_wand_connectivity.get() or 4)
        if conn == 8:
            neighbors = [(-1, -1), (-1, 0), (-1, 1),
                         (0, -1),           (0, 1),
                         (1, -1),  (1, 0),  (1, 1)]
        else:
            neighbors = [(-1, 0), (1, 0), (0, -1), (0, 1)]
        max_pixels = H * W
        processed = 0
        while queue:
            r, c = queue.pop()
            if mask[r, c]:
                continue
            v = mat[r, c]
            if np.isnan(v) or v < threshold:
                continue
            mask[r, c] = True
            processed += 1
            if processed > max_pixels:
                break
            for dr, dc in neighbors:
                rr, cc = r + dr, c + dc
                if 0 <= rr < H and 0 <= cc < W and not mask[rr, cc]:
                    queue.append((rr, cc))
        self.magic_wand_last_mask = mask
        return mask

    def run_magic_wand_selection(self, row, col, show_feedback=True):
        """Phase 2: build a specimen mask from threshold + cleanup, then add ROI(s) from components."""
        mat = self.single_matrix
        if mat is None:
            return
        H, W = mat.shape
        if row < 0 or col < 0 or row >= H or col >= W:
            return
        if np.isnan(mat[row, col]):
            if show_feedback:
                custom_dialogs.showwarning(self.root, "Invalid click", "Please click inside the specimen map area.")
            return

        # Prefer user-defined background from a click; fall back to auto if not set.
        if self.magic_wand_background_value is not None and self.magic_wand_noise_scale is not None:
            bg = self.magic_wand_background_value
            noise = self.magic_wand_noise_scale
        else:
            bg, noise = self._compute_magic_wand_background_and_noise(mat)

        k = float(self.magic_wand_k.get())
        threshold = bg + k * noise

        valid = ~np.isnan(mat)
        fg = valid & (mat >= threshold)
        if not np.any(fg):
            if show_feedback:
                custom_dialogs.showwarning(
                    self.root,
                    "No specimen found",
                    "Nothing passed the current threshold. Try lowering Threshold × noise or clicking a brighter region.",
                )
            return

        # Cleanup:
        #  - fg_clean_noholes: used for stats inclusion_mask (void pixels excluded)
        #  - fg_clean_geom: used for connected components + outer contour geometry
        #    (optionally fill holes to keep the outline less granular)
        fg_clean_noholes = fg
        fg_clean_geom = fg_clean_noholes
        try:
            from scipy import ndimage
            fg_clean_noholes = ndimage.binary_closing(
                fg_clean_noholes, structure=np.ones((3, 3), dtype=bool)
            )
            fg_clean_geom = fg_clean_noholes
            if getattr(self, "magic_wand_fill_holes", True):
                fg_clean_geom = ndimage.binary_fill_holes(fg_clean_noholes)
        except Exception:
            # Fallback: no morphological cleanup if scipy.ndimage isn't available.
            fg_clean_noholes = fg
            fg_clean_geom = fg

        # Connected components labeling.
        conn = int(self.magic_wand_connectivity.get() or 4)
        structure = np.ones((3, 3), dtype=bool) if conn == 8 else np.array(
            [[0, 1, 0], [1, 1, 1], [0, 1, 0]], dtype=bool
        )

        labels = None
        num = 0
        try:
            from scipy import ndimage
            labels, num = ndimage.label(fg_clean_geom, structure=structure)
        except Exception:
            # Pure-numpy BFS fallback labeling.
            labels = np.zeros((H, W), dtype=int)
            num = 0
            if conn == 8:
                neighbors = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
            else:
                neighbors = [(-1, 0), (1, 0), (0, -1), (0, 1)]
            current = 0
            for r in range(H):
                for c in range(W):
                    if not fg_clean_geom[r, c] or labels[r, c] != 0:
                        continue
                    current += 1
                    num = current
                    queue = [(r, c)]
                    labels[r, c] = current
                    while queue:
                        rr, cc = queue.pop()
                        for dr, dc in neighbors:
                            r2, c2 = rr + dr, cc + dc
                            if (
                                0 <= r2 < H
                                and 0 <= c2 < W
                                and fg_clean_geom[r2, c2]
                                and labels[r2, c2] == 0
                            ):
                                labels[r2, c2] = current
                                queue.append((r2, c2))

        if num <= 0:
            return

        seed_label = int(labels[row, col])
        areas = np.bincount(labels.ravel(), minlength=num + 1)

        min_area = int(getattr(self, "magic_wand_min_area_px", 0) or 0)
        keep_labels = [lbl for lbl in range(1, num + 1) if areas[lbl] >= min_area]
        if len(keep_labels) == 0:
            # If everything was filtered out, at least keep the seed component.
            if seed_label != 0:
                keep_labels = [seed_label]
            else:
                if show_feedback:
                    custom_dialogs.showwarning(
                        self.root,
                        "No specimen component",
                        "No large specimen component was found. Try lowering Threshold × noise or lowering Min object area.",
                    )
                return
        # Always include the seed component, but cap how many additional
        # components we turn into ROIs to avoid clutter from noisy masks.
        seed_in_keep = seed_label in keep_labels
        candidates = [lbl for lbl in keep_labels if lbl != seed_label]
        candidates = sorted(candidates, key=lambda l: areas[l], reverse=True)
        max_total = int(getattr(self, "magic_wand_max_components", 4) or 4)
        # Ensure seed component is included even if it didn't pass min_area filtering.
        selected_labels = [seed_label] if seed_label != 0 else []
        for lbl in candidates:
            if len(selected_labels) >= max_total:
                break
            selected_labels.append(lbl)
        selected_labels = [lbl for lbl in selected_labels if lbl != 0]

        # Replace previously generated specimen selector ROIs.
        self.polygon_data = [
            p for p in self.polygon_data if p.get("source") not in ("magic_wand", "specimen_selector")
        ]
        self.polygon_color_index = len(self.polygon_data) % len(self.polygon_colors) if self.polygon_colors is not None else 0

        added = 0
        for lbl in selected_labels:
            comp_mask_geom = labels == lbl
            vertices = self._mask_to_polygon_vertices(comp_mask_geom)
            if not vertices:
                continue
            # Stats discount only *large* enclosed holes so the ROI doesn't fragment.
            # comp_mask_geom is "geometry mask" where holes may have been filled for smoother outer contours.
            holes_mask = comp_mask_geom & (~fg_clean_noholes)
            try:
                min_hole_area_px = int(self.magic_wand_min_hole_area_px.get() or 0)
            except Exception:
                min_hole_area_px = 0

            if not np.any(holes_mask):
                # No holes (or effectively no discounting): include whole geometry mask.
                comp_mask_stats = comp_mask_geom
            elif min_hole_area_px <= 0:
                # Discount all holes.
                comp_mask_stats = comp_mask_geom & fg_clean_noholes
            else:
                # Discount only holes with area >= threshold.
                holes_large = np.zeros_like(holes_mask, dtype=bool)
                try:
                    from scipy import ndimage
                    holes_labels, holes_num = ndimage.label(holes_mask, structure=structure)
                    if holes_num > 0:
                        areas = np.bincount(holes_labels.ravel(), minlength=holes_num + 1)
                        large_labels = [i for i in range(1, holes_num + 1) if areas[i] >= min_hole_area_px]
                        for i in large_labels:
                            holes_large |= (holes_labels == i)
                except Exception:
                    # If labeling fails, fall back to discounting all holes.
                    holes_large = holes_mask

                comp_mask_stats = comp_mask_geom & (~holes_large)
            # Phase 2: build specimen ROI geometry, but defer stats until "Tabulate" (user confirms).
            self._add_magic_wand_polygon(
                vertices,
                compute_stats=False,
                specimen_mask=np.asarray(comp_mask_stats, dtype=bool).copy(),
            )
            added += 1

        if added == 0:
            if show_feedback:
                custom_dialogs.showwarning(
                    self.root,
                    "Selection failed",
                    "Could not extract a boundary from the selected specimen mask. Try adjusting Threshold × noise.",
                )
            return

        # Refresh overlays once. Stats are computed only when the user clicks "Tabulate".
        self.view_single_map()

        if show_feedback:
            custom_dialogs.showinfo(
                self.root,
                "Specimen mask → ROI",
                f"Created {added} specimen ROI(s).\n\nWhen you're happy with the boundaries, click 'Tabulate' in Region statistics to compute the ROI measurements.",
            )

    def _mask_to_polygon_vertices(self, mask):
        """Convert a boolean mask to an approximate outer boundary polygon in data coords.

        Uses (in order) scikit-image find_contours when available, then Matplotlib contour
        paths gathered in a way that works across Matplotlib 3.5–3.10+ (ContourSet no longer
        always populates ``collections``). Last resort: axis-aligned bounding box.
        """
        H, W = mask.shape
        m = np.asarray(mask, dtype=bool)

        def poly_area(verts_xy):
            if verts_xy.shape[0] < 3:
                return 0.0
            x = verts_xy[:, 0]
            y = verts_xy[:, 1]
            return 0.5 * float(np.sum(x * np.roll(y, -1) - y * np.roll(x, -1)))

        def bbox_vertices():
            ys, xs = np.where(m)
            if ys.size == 0:
                return []
            min_x, max_x = int(xs.min()), int(xs.max())
            min_y, max_y = int(ys.min()), int(ys.max())
            return [
                (float(min_x), float(min_y)),
                (float(max_x), float(min_y)),
                (float(max_x), float(max_y)),
                (float(min_x), float(max_y)),
            ]

        # 1) Optional scikit-image: (row, col) with row 0 at top → Path (x,y) = (col, row)
        try:
            from skimage.measure import find_contours as _find_contours

            contours = _find_contours(m.astype(float), 0.5)
            best_v = None
            best_a = 0.0
            for contour in contours:
                if contour.shape[0] < 3:
                    continue
                verts_xy = np.column_stack((contour[:, 1], contour[:, 0])).astype(float)
                a = abs(poly_area(verts_xy))
                if a > best_a:
                    best_a = a
                    best_v = verts_xy
            if best_v is not None:
                return [(float(x), float(y)) for x, y in best_v]
        except ImportError:
            pass
        except Exception:
            pass

        # 2) Matplotlib contour without touching the interactive backend (Agg Figure).
        try:
            from matplotlib.backends.backend_agg import FigureCanvasAgg
            from matplotlib.figure import Figure
            from matplotlib.path import Path as MPath

            fig = Figure(figsize=(1.0, 1.0))
            FigureCanvasAgg(fig)
            ax = fig.add_subplot(111)
            cs = ax.contour(m.astype(float), levels=[0.5])

            paths = []
            gp = getattr(cs, "get_paths", None)
            if callable(gp):
                try:
                    paths = list(gp())
                except Exception:
                    paths = []

            if not paths:
                colls = getattr(cs, "collections", None)
                if colls is not None:
                    try:
                        for coll in colls:
                            paths.extend(coll.get_paths())
                    except (TypeError, AttributeError, ValueError):
                        pass

            if not paths and hasattr(cs, "allsegs") and cs.allsegs:
                try:
                    for seg in cs.allsegs[0]:
                        seg = np.asarray(seg, dtype=float)
                        if seg.shape[0] >= 2:
                            paths.append(MPath(seg))
                except Exception:
                    pass

            if not paths:
                return bbox_vertices()

            best_verts = None
            best_area = None
            for p in paths:
                verts = np.asarray(p.vertices, dtype=float)
                if verts.shape[0] < 3:
                    continue
                area = poly_area(verts)
                if best_area is None or abs(area) > abs(best_area):
                    best_area = area
                    best_verts = verts.copy()

            if best_verts is None:
                return bbox_vertices()

            # Contour y-axis uses bottom-origin; convert to top-origin row indices (matches mgrid).
            best_verts[:, 1] = (H - 1) - best_verts[:, 1]
            return [(float(x), float(y)) for x, y in best_verts]
        except Exception:
            return bbox_vertices()

    # --- Specimen mask persistence (hole-aware stats & drawing) ---
    #
    # Options for "holes" (voids inside one connected component):
    #   A) inclusion_mask (stored bool H×W): stats = pixels where mask is True. Matches thresholded
    #      specimen exactly; holes are excluded. Best default for Tabulate / export.
    #   B) Polygon-only (no mask): outer contour filled in matplotlib.Path — holes incorrectly
    #      included in stats. Kept only for legacy JSON / manual ROIs.
    #   C) Future: user toggle "treat holes as specimen" could OR in hole pixels if needed.
    #
    def _encode_specimen_mask_json(self, mask):
        """Compact encoding for _polygons.json (packbits + zlib + base64)."""
        if mask is None:
            return None
        m = np.asarray(mask, dtype=bool)
        h, w = m.shape
        packed = np.packbits(m.ravel())
        blob = zlib.compress(packed.tobytes(), level=6)
        return {
            "h": int(h),
            "w": int(w),
            "packbits_zlib_b64": base64.b64encode(blob).decode("ascii"),
        }

    def _decode_specimen_mask_json(self, enc, shape_expected):
        """Restore bool mask; returns None if encoding missing or shape mismatch."""
        if not enc or not isinstance(enc, dict) or shape_expected is None:
            return None
        h0, w0 = int(shape_expected[0]), int(shape_expected[1])
        if int(enc.get("h", -1)) != h0 or int(enc.get("w", -1)) != w0:
            return None
        b64 = enc.get("packbits_zlib_b64")
        if not b64:
            return None
        try:
            raw = zlib.decompress(base64.b64decode(b64))
            packed = np.frombuffer(raw, dtype=np.uint8)
            nbits = h0 * w0
            flat = np.unpackbits(packed)[:nbits]
            if flat.size != nbits:
                return None
            return flat.reshape(h0, w0).astype(bool)
        except Exception:
            return None

    def _specimen_hole_vertex_loops(self, comp_mask):
        """Return vertex rings (each a list of (x,y)) tracing holes inside a single component."""
        m = np.asarray(comp_mask, dtype=bool)
        if not np.any(m):
            return []
        try:
            min_hole_area_px = int(self.magic_wand_min_hole_area_px.get() or 0)
        except Exception:
            min_hole_area_px = 0
        try:
            max_holes_to_draw = int(self.magic_wand_max_holes_to_draw.get() or 0)
        except Exception:
            max_holes_to_draw = 0
        try:
            from scipy import ndimage
            filled = ndimage.binary_fill_holes(m)
            holes = filled & ~m
            if not np.any(holes):
                return []
            hlbl, hn = ndimage.label(holes, structure=np.ones((3, 3), dtype=bool))
        except Exception:
            return []
        if hn <= 0:
            return []
        # Filter by hole size so we don't over-fragment outlines.
        areas = np.bincount(hlbl.ravel(), minlength=hn + 1)
        hole_labels = [i for i in range(1, hn + 1) if areas[i] >= min_hole_area_px]
        if not hole_labels:
            return []
        # Sort by area descending and cap.
        hole_labels = sorted(hole_labels, key=lambda i: areas[i], reverse=True)
        if max_holes_to_draw and len(hole_labels) > max_holes_to_draw:
            hole_labels = hole_labels[:max_holes_to_draw]
        loops = []
        for i in hole_labels:
            hm = hlbl == i
            verts = self._mask_to_polygon_vertices(hm)
            if len(verts) >= 3:
                loops.append(verts)
        return loops

    def _convex_hull(self, points):
        """Compute convex hull of a set of 2D points using monotone chain algorithm."""
        if points.shape[0] < 3:
            return None
        pts = sorted(set(map(tuple, points)))
        if len(pts) <= 1:
            return pts

        def cross(o, a, b):
            return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

        lower = []
        for p in pts:
            while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
                lower.pop()
            lower.append(p)

        upper = []
        for p in reversed(pts):
            while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
                upper.pop()
            upper.append(p)

        hull = lower[:-1] + upper[:-1]
        return hull

    def _add_magic_wand_polygon(self, vertices, compute_stats=True, specimen_mask=None):
        """Add a specimen-selector-generated polygon to the existing ROI system.

        If ``specimen_mask`` is the bool H×W component mask, statistics exclude holes (voids).
        Optionally draws internal hole outlines when ``magic_wand_draw_holes`` is enabled.
        """
        if not vertices:
            return
        # Close polygon by repeating first vertex at end for storage
        if vertices[0] != vertices[-1]:
            stored_vertices = vertices + [vertices[0]]
        else:
            stored_vertices = vertices
        color = self.polygon_colors[self.polygon_color_index % len(self.polygon_colors)]
        name = f"Specimen ROI {len(self.polygon_data) + 1}"
        smask = None
        hole_loops = []
        if specimen_mask is not None:
            smask = np.asarray(specimen_mask, dtype=bool).copy()
            draw_holes = False
            try:
                draw_holes = bool(getattr(self, "magic_wand_draw_holes", None).get())
            except Exception:
                draw_holes = False
            if draw_holes:
                hole_loops = self._specimen_hole_vertex_loops(smask)
        if compute_stats:
            stats_dict = self.calculate_polygon_statistics(
                vertices,
                inclusion_mask=smask,
            )
        else:
            stats_dict = None
        polygon_info = {
            'name': name,
            'vertices': stored_vertices,
            'color': color,
            'stats': stats_dict,
            'source': 'specimen_selector',
        }
        if smask is not None:
            polygon_info['specimen_mask'] = smask
        if hole_loops:
            polygon_info['specimen_hole_loops'] = hole_loops
        self.polygon_data.append(polygon_info)
        self.polygon_color_index = len(self.polygon_data) % len(self.polygon_colors)
        # Note: caller is responsible for refreshing the UI.

    # --- Math Expression Functionality ---
    def open_map_math(self):
        """Open the map math dialog and apply mathematical expressions to the loaded matrix."""
        if self.single_matrix is None:
            custom_dialogs.showwarning(self.root, "No Data", "Please load a matrix file first.")
            return
        
        # Create and show the math expression dialog
        dialog = MathExpressionDialog(self.root)
        
        if dialog.result:
            try:
                # Store original matrix if not already stored
                if self.original_matrix is None:
                    self.original_matrix = np.array(self.single_matrix, copy=True)
                
                # Create a copy of the current matrix for processing
                mat = np.array(self.single_matrix, dtype=float)
                
                # Create a mask for non-empty cells (where there are actual values)
                # We'll consider cells with values > 0 as non-empty
                non_empty_mask = (mat > 0) & ~np.isnan(mat)
                
                # Apply the expression only to non-empty cells
                result_mat = np.array(mat, copy=True)
                
                # For each non-empty cell, apply the expression
                for i in range(mat.shape[0]):
                    for j in range(mat.shape[1]):
                        if non_empty_mask[i, j]:
                            x = mat[i, j]
                            try:
                                # Safely evaluate the expression for this cell
                                result = eval(dialog.result, {"__builtins__": {}}, {"x": x, "np": np})
                                result_mat[i, j] = result
                            except Exception as e:
                                custom_dialogs.showerror(self.root, "Evaluation Error", f"Error evaluating expression for cell [{i},{j}]:\n{str(e)}")
                                return
                
                # Update the current matrix with the result
                self.single_matrix = result_mat
                
                # Update min/max values and sliders
                min_val = np.nanmin(result_mat)
                max_val = np.nanmax(result_mat)
                self.single_min.set(min_val)
                self.single_max.set(max_val)
                self.min_slider.config(from_=min_val, to=max_val)
                self.max_slider.config(from_=min_val, to=max_val)
                self.min_slider.set(min_val)
                self.max_slider.set(max_val)
                self.min_val_label.config(text=f"{min_val:.2f}")
                self.max_val_label.config(text=f"{max_val:.2f}")
                # Set the max_slider_limit variable and entry to the new max (rounded to integer)
                self.max_slider_limit.set(round(max_val))
                # Update view
                self.view_single_map()
                
                # Update file label to show modification status
                self.update_file_label()
                
                # Ask user if they want to save the result
                save_result = custom_dialogs.askyesno(self.root, "Save Result", 
                                                "Expression applied successfully!\n\nWould you like to save the result to a file?")
                
                if save_result:
                    self.save_math_result(result_mat, dialog.result)
                
            except Exception as e:
                custom_dialogs.showerror(self.root, "Error", f"Failed to apply expression:\n{str(e)}")

    def save_math_result(self, result_matrix, expression):
        """Save the math result to a file with automatic naming."""
        if self.single_file_name is None:
            # Fallback if no original filename
            default_name = "math_result.xlsx"
        else:
            # Create filename with _math suffix
            name_without_ext = os.path.splitext(self.single_file_name)[0]
            default_name = f"{name_without_ext}_math.xlsx"
        
        # Ask user for save location with pre-filled name
        save_path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[
                ("Excel files", "*.xlsx"),
                ("CSV files", "*.csv")
            ],
            initialfile=default_name
        )
        
        if save_path:
            try:
                if save_path.endswith('.xlsx'):
                    # Save as Excel
                    df = pd.DataFrame(result_matrix)
                    df.to_excel(save_path, header=False, index=False)
                elif save_path.endswith('.csv'):
                    # Save as CSV
                    df = pd.DataFrame(result_matrix)
                    df.to_csv(save_path, header=False, index=False)
                
                custom_dialogs.showinfo(self.root, "Saved", 
                                  f"Math result saved successfully!\n\n"
                                  f"File: {os.path.basename(save_path)}\n"
                                  f"Expression: {expression}\n"
                                  f"Matrix shape: {result_matrix.shape}")
                
            except Exception as e:
                custom_dialogs.showerror(self.root, "Save Error", f"Failed to save the result:\n{str(e)}")

    def update_file_label(self):
        """Update the file label to show loaded file and math status."""
        if self.single_file_name is not None:
            status = ""
            if self.is_zoomed:
                status = " (zoomed)"
            elif self.original_matrix is not None:
                status = " (modified)"
            self.single_file_label.config(text=f"{self.single_file_name}{status}")
        else:
            self.single_file_label.config(text="None")

    # --- End Math Expression Functionality ---

    # --- Zoom/Crop Functionality ---
    def toggle_zoom_mode(self):
        """Toggle zoom selection mode on/off."""
        if self.single_matrix is None:
            custom_dialogs.showwarning(self.root, "No Data", "Please load a matrix file first.")
            return
        
        if not self.zoom_active:
            # Activate zoom mode
            self.zoom_active = True
            self.zoom_button.config(text="Cancel selection", style="Red.TButton")
            
            # Create rectangle selector with white edge color for visibility
            self.rectangle_selector = RectangleSelector(
                self.single_ax,
                self.on_select,
                useblit=True,
                button=[1],  # Left mouse button
                minspanx=5,
                minspany=5,
                spancoords='pixels',
                interactive=False,
                props=dict(facecolor='none', edgecolor='white', linewidth=1, linestyle='--')
            )
        else:
            # Deactivate zoom mode
            self.deactivate_zoom_mode()
    
    def deactivate_zoom_mode(self):
        """Deactivate zoom selection mode."""
        self.zoom_active = False
        self.zoom_button.config(text="Select region", style="TButton")
        
        if self.rectangle_selector is not None:
            self.rectangle_selector.set_active(False)
            self.rectangle_selector = None
        
        # Redraw to remove selection rectangle
        self.view_single_map()
    
    def on_select(self, eclick, erelease):
        """Callback when a rectangle selection is made."""
        if not self.zoom_active:
            return
        if eclick.xdata is None or eclick.ydata is None or erelease.xdata is None or erelease.ydata is None:
            custom_dialogs.showwarning(self.root, "Invalid Selection", "Please complete the selection inside the image.")
            return

        H, W = self.single_matrix.shape[0], self.single_matrix.shape[1]
        ext = getattr(self, '_single_extent_um', None)
        if ext:
            # Axes use physical extent (µm); convert to pixel indices (same as polygon tool)
            dx, _H, _W = ext
            if dx <= 0:
                return
            x1 = int(round(eclick.xdata / dx))
            x2 = int(round(erelease.xdata / dx))
            # Row 0 is at top (ydata = H*dx); matrix row = H - ydata/dx
            r1 = int(round(H - eclick.ydata / dx))
            r2 = int(round(H - erelease.ydata / dx))
            y1, y2 = min(r1, r2), max(r1, r2)
            x1, x2 = min(x1, x2), max(x1, x2)
            # Clamp to valid pixel range
            x1 = max(0, min(x1, W - 1))
            x2 = max(0, min(x2, W))
            if x1 >= x2:
                x2 = min(x1 + 1, W)
            y1 = max(0, min(y1, H - 1))
            y2 = max(0, min(y2, H))
            if y1 >= y2:
                y2 = min(y1 + 1, H)
        else:
            # Default imshow: data coords are -0.5 to cols-0.5 (and similar for y); convert to indices
            x1 = int(round(eclick.xdata + 0.5))
            x2 = int(round(erelease.xdata + 0.5))
            y1 = int(round(eclick.ydata + 0.5))
            y2 = int(round(erelease.ydata + 0.5))
            x1, x2 = min(x1, x2), max(x1, x2)
            y1, y2 = min(y1, y2), max(y1, y2)
            # Clamp to valid range (avoids "out of bounds" when selecting at edges)
            x1 = max(0, min(x1, W - 1))
            x2 = max(0, min(x2, W))
            if x1 >= x2:
                x2 = min(x1 + 1, W)
            y1 = max(0, min(y1, H - 1))
            y2 = max(0, min(y2, H))
            if y1 >= y2:
                y2 = min(y1 + 1, H)

        # Validate bounds (should always pass after clamping; keep as safety)
        if x1 < 0 or y1 < 0 or x2 > W or y2 > H or x1 >= x2 or y1 >= y2:
            custom_dialogs.showerror(self.root, "Invalid Selection", "Selection is out of bounds. Please try again.")
            return

        if x2 - x1 < 5 or y2 - y1 < 5:
            custom_dialogs.showwarning(self.root, "Selection Too Small", "Please select a larger region.")
            return
        
        # Store the crop in full-matrix coordinates and keep it for later exports
        x1, x2, y1, y2 = self._selection_to_full_bounds(x1, x2, y1, y2)
        self.crop_bounds = (x1, x2, y1, y2)
        self._remember_crop(self.crop_bounds)

        # Deactivate zoom mode
        self.deactivate_zoom_mode()

        # Automatically zoom to the selected region
        self.crop_to_selection()
    
    def crop_to_selection(self):
        """Crop the matrix to the selected region and update display."""
        if self.crop_bounds is None or self.single_matrix is None:
            return

        # Keep the original map so later rectangles stay in the same coordinates
        if not self.is_zoomed:
            self.full_matrix_backup = self.single_matrix.copy()

        x1, x2, y1, y2 = self.crop_bounds
        full = self.full_matrix_backup
        height, width = full.shape
        x1 = max(0, min(int(x1), width - 1))
        x2 = max(0, min(int(x2), width))
        y1 = max(0, min(int(y1), height - 1))
        y2 = max(0, min(int(y2), height))
        if x1 >= x2 or y1 >= y2:
            return
        self.crop_bounds = (x1, x2, y1, y2)

        # Crop the matrix (note: matrix is [rows, cols] = [y, x])
        self.cropped_matrix = full[y1:y2, x1:x2].copy()

        # Replace the current matrix with the cropped version
        self.single_matrix = self.cropped_matrix
        
        # Update state
        self.is_zoomed = True
        
        # Update min/max sliders for the new data range
        min_val = np.nanmin(self.cropped_matrix)
        max_val = np.nanmax(self.cropped_matrix)
        self.single_min.set(min_val)
        self.single_max.set(max_val)
        self.min_slider.config(from_=min_val, to=max_val)
        self.max_slider.config(from_=min_val, to=max_val)
        self.min_slider.set(min_val)
        self.max_slider.set(max_val)
        self.min_val_label.config(text=f"{min_val:.2f}")
        self.max_val_label.config(text=f"{max_val:.2f}")
        self.max_slider_limit.set(round(max_val))
        
        # Enable save and reset buttons
        self.save_crop_button.config(state=tk.NORMAL)
        self.reset_zoom_button.config(state=tk.NORMAL)
        
        # Update display
        self.view_single_map()
        self.update_file_label()
    
    def save_cropped_matrix(self):
        """Save the cropped matrix to a file."""
        if self.cropped_matrix is None:
            custom_dialogs.showwarning(self.root, "No Cropped Data", "Please select and zoom to a region first.")
            return
        
        # Generate default filename in the matrix convention, always .xlsx
        _directory, sample, unit, analyte = self._current_sample_identity()
        crop_name = self._crop_name_for_bounds(self.crop_bounds)
        default_name = crop_export_filename(sample, analyte, unit, crop_name)

        # Ask user for save location
        save_path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel files", "*.xlsx")],
            initialfile=default_name
        )
        
        if save_path:
            try:
                if not save_path.lower().endswith(".xlsx"):
                    save_path += ".xlsx"
                df = pd.DataFrame(self.cropped_matrix)
                df.to_excel(save_path, header=False, index=False)
                
                x1, x2, y1, y2 = self.crop_bounds
                custom_dialogs.showinfo(self.root, "Saved", 
                                  f"Cropped matrix saved successfully!\n\n"
                                  f"File: {os.path.basename(save_path)}\n"
                                  f"Region: ({x1}, {y1}) to ({x2}, {y2})\n"
                                  f"Matrix shape: {self.cropped_matrix.shape}\n\n"
                                  f"You can now import this into ScaleBaron!")
                
            except Exception as e:
                custom_dialogs.showerror(self.root, "Save Error", f"Failed to save cropped matrix:\n{str(e)}")
    
    def reset_zoom(self):
        """Reset to the full matrix view."""
        if not self.is_zoomed:
            return
        
        # Restore the full matrix
        if hasattr(self, 'full_matrix_backup'):
            self.single_matrix = self.full_matrix_backup
            delattr(self, 'full_matrix_backup')
        
        # Reset state
        self.is_zoomed = False
        self.cropped_matrix = None
        self.crop_bounds = None
        
        # Update min/max sliders for the full data range
        min_val = np.nanmin(self.single_matrix)
        max_val = np.nanmax(self.single_matrix)
        self.single_min.set(min_val)
        self.single_max.set(max_val)
        self.min_slider.config(from_=min_val, to=max_val)
        self.max_slider.config(from_=min_val, to=max_val)
        self.min_slider.set(min_val)
        self.max_slider.set(max_val)
        self.min_val_label.config(text=f"{min_val:.2f}")
        self.max_val_label.config(text=f"{max_val:.2f}")
        self.max_slider_limit.set(round(max_val))
        
        # Disable save and reset buttons
        self.save_crop_button.config(state=tk.DISABLED)
        self.reset_zoom_button.config(state=tk.DISABLED)
        
        # Update display
        self.view_single_map()
        self.update_file_label()

    def _full_matrix_shape(self):
        """Shape of the uncropped map, as (rows, cols)."""
        if self.is_zoomed and hasattr(self, "full_matrix_backup"):
            return tuple(int(v) for v in self.full_matrix_backup.shape)
        if self.single_matrix is None:
            return None
        return tuple(int(v) for v in self.single_matrix.shape)

    def _selection_to_full_bounds(self, x1, x2, y1, y2):
        """Shift a selection made on a zoomed view back into full-matrix pixels."""
        if self.is_zoomed and self.crop_bounds is not None:
            origin_x, _origin_x2, origin_y, _origin_y2 = self.crop_bounds
            x1 += origin_x
            x2 += origin_x
            y1 += origin_y
            y2 += origin_y
        return int(x1), int(x2), int(y1), int(y2)

    def _current_sample_identity(self):
        """Return (directory, sample, unit, analyte) for the loaded map, or Nones."""
        if self.hdf5_session_path and self.hdf5_sample.get().strip():
            return (
                os.path.dirname(self.hdf5_session_path),
                self.hdf5_sample.get().strip(),
                (self.hdf5_unit.get() or "ppm").strip(),
                (self.hdf5_element.get() or "").strip(),
            )
        if not self.single_file_path:
            return None, None, None, None
        parsed = self.parse_matrix_filename(self.single_file_path)
        if parsed:
            sample, analyte, unit = parsed
            return os.path.dirname(self.single_file_path), sample, unit, analyte
        stem = os.path.splitext(os.path.basename(self.single_file_path))[0]
        return os.path.dirname(self.single_file_path), stem, self.single_units, stem

    def _crops_json_path(self):
        directory, sample, _unit, _analyte = self._current_sample_identity()
        if not directory or not sample:
            return None
        return os.path.join(directory, f"{_path_token(sample, 'sample')}_crops.json")

    def _next_crop_name(self):
        existing = {crop.get("name") for crop in self.saved_crops}
        number = 1
        while f"Crop {number}" in existing:
            number += 1
        return f"Crop {number}"

    def _refresh_crop_listbox(self):
        if not hasattr(self, "crop_listbox"):
            return
        self.crop_listbox.delete(0, tk.END)
        for crop in self.saved_crops:
            x1, x2, y1, y2 = crop["bounds"]
            self.crop_listbox.insert(tk.END, f"{crop['name']}  ({x1},{y1})–({x2},{y2})")

    def _remember_crop(self, bounds):
        """Append a rectangle for this sample and write the crop JSON."""
        shape = self._full_matrix_shape()
        if shape is None:
            return False
        if self.saved_crop_shape is not None and tuple(self.saved_crop_shape) != shape:
            custom_dialogs.showwarning(
                self.root,
                "Different map size",
                "Saved crops belong to a map of a different size. Remove them before saving a new rectangle.",
            )
            return False
        x1, x2, y1, y2 = (int(v) for v in bounds)
        self.saved_crop_shape = shape
        self.saved_crops.append({
            "name": self._next_crop_name(),
            "bounds": [x1, x2, y1, y2],
        })
        self._save_crops_json()
        self._refresh_crop_listbox()
        return True

    def _save_crops_json(self):
        path = self._crops_json_path()
        if not path:
            return
        try:
            if not self.saved_crops:
                self.saved_crop_shape = None
                if os.path.exists(path):
                    os.remove(path)
                return
            directory, sample, _unit, _analyte = self._current_sample_identity()
            payload = {
                "version": 1,
                "sample": sample,
                "shape": [int(self.saved_crop_shape[0]), int(self.saved_crop_shape[1])],
                "crops": self.saved_crops,
            }
            os.makedirs(directory, exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
        except Exception as exc:
            self.log_print(f"Could not save crop rectangles: {exc}") if hasattr(self, "log_print") else None

    def _load_saved_crops(self):
        """Load this sample's crop rectangles. Does not change the current view."""
        self.saved_crops = []
        self.saved_crop_shape = None
        path = self._crops_json_path()
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as handle:
                    payload = json.load(handle)
                shape = payload.get("shape")
                crops = payload.get("crops") or []
                if shape and len(shape) == 2:
                    self.saved_crop_shape = (int(shape[0]), int(shape[1]))
                loaded = []
                for crop in crops:
                    bounds = crop.get("bounds")
                    if not bounds or len(bounds) != 4:
                        continue
                    loaded.append({
                        "name": str(crop.get("name") or self._next_crop_name()),
                        "bounds": [int(v) for v in bounds],
                    })
                self.saved_crops = loaded
            except Exception:
                self.saved_crops = []
                self.saved_crop_shape = None
        self._refresh_crop_listbox()

    def _discard_zoom_view(self):
        """Drop the current zoom without deleting saved crop rectangles."""
        self.is_zoomed = False
        self.cropped_matrix = None
        self.crop_bounds = None
        if hasattr(self, "full_matrix_backup"):
            del self.full_matrix_backup
        if hasattr(self, "save_crop_button"):
            self.save_crop_button.config(state=tk.DISABLED)
            self.reset_zoom_button.config(state=tk.DISABLED)

    def _selected_crop(self):
        if not hasattr(self, "crop_listbox"):
            return None
        selection = self.crop_listbox.curselection()
        if not selection:
            return None
        index = selection[0]
        if index < 0 or index >= len(self.saved_crops):
            return None
        return self.saved_crops[index]

    def _clear_crop_highlight(self):
        for artist in self._crop_highlight_artists:
            try:
                artist.remove()
            except Exception:
                pass
        self._crop_highlight_artists = []

    def _crop_rectangle(self, bounds):
        """Rectangle covering crop pixel bounds on the current full-map axes."""
        x1, x2, y1, y2 = (int(v) for v in bounds)
        ext = getattr(self, "_single_extent_um", None)
        if ext:
            dx, height, _width = ext
            origin = (x1 * dx, (height - y2) * dx)
            width = (x2 - x1) * dx
            rect_height = (y2 - y1) * dx
        else:
            origin = (x1 - 0.5, y1 - 0.5)
            width = x2 - x1
            rect_height = y2 - y1
        return origin, width, rect_height

    def _draw_crop_highlight(self):
        """Outline the crop selected in the list. Only the full map shows that outline."""
        self._clear_crop_highlight()
        if self.is_zoomed or self.single_matrix is None or not hasattr(self, "single_ax"):
            return
        crop = self._selected_crop()
        if crop is None:
            return
        shape = self._full_matrix_shape()
        if self.saved_crop_shape is not None and shape != tuple(self.saved_crop_shape):
            return
        origin, width, height = self._crop_rectangle(crop["bounds"])
        if width <= 0 or height <= 0:
            return
        underlay = Rectangle(
            origin, width, height,
            fill=False, edgecolor="black", linewidth=3, linestyle="-", zorder=6,
        )
        outline = Rectangle(
            origin, width, height,
            fill=False, edgecolor="white", linewidth=1.5, linestyle="--", zorder=7,
        )
        self._crop_highlight_artists = [
            self.single_ax.add_patch(underlay),
            self.single_ax.add_patch(outline),
        ]

    def _on_crop_list_select(self, _event=None):
        """Outline the selected crop on the full map."""
        if self.single_matrix is None:
            return
        crop = self._selected_crop()
        if self.is_zoomed and crop is not None:
            current = tuple(int(v) for v in self.crop_bounds) if self.crop_bounds else None
            selected = tuple(int(v) for v in crop["bounds"])
            if selected != current:
                self.reset_zoom()
                return
        self._draw_crop_highlight()
        if hasattr(self, "single_canvas") and self.single_canvas is not None:
            self.single_canvas.draw_idle()

    def _preview_saved_crop(self, _event=None):
        if self.single_matrix is None or not self.saved_crops:
            return
        selection = self.crop_listbox.curselection()
        if not selection:
            return
        crop = self.saved_crops[selection[0]]
        shape = self._full_matrix_shape()
        if self.saved_crop_shape is not None and shape != tuple(self.saved_crop_shape):
            custom_dialogs.showwarning(
                self.root,
                "Different map size",
                "This crop was drawn on a map of a different size.",
            )
            return
        self.crop_bounds = tuple(int(v) for v in crop["bounds"])
        self.crop_to_selection()

    def remove_selected_crop(self):
        if not hasattr(self, "crop_listbox"):
            return
        selection = list(self.crop_listbox.curselection())
        if not selection:
            custom_dialogs.showwarning(self.root, "No crop selected", "Select a saved crop to remove.")
            return
        for index in reversed(selection):
            if 0 <= index < len(self.saved_crops):
                del self.saved_crops[index]
        self._save_crops_json()
        self._refresh_crop_listbox()

    def batch_export_crops(self):
        """Ask which rectangles and which elements to write, then save the cropped matrices."""
        if not self.saved_crops:
            custom_dialogs.showwarning(
                self.root,
                "No crops",
                "Select one or more regions first. Each selection is kept in the list.",
            )
            return
        if self.single_matrix is None:
            custom_dialogs.showwarning(self.root, "No Data", "Please load a matrix file first.")
            return

        choice = self._ask_batch_export_options()
        if choice is None:
            return
        crop_indices, scope = choice
        folder = filedialog.askdirectory(title="Folder for cropped matrices")
        if not folder:
            return
        written, skipped = self._export_crops_to_folder(crop_indices, scope, folder)
        if written:
            detail = f"Saved {written} cropped matrix file(s) to:\n{folder}"
            if skipped:
                detail += "\n\nSkipped:\n" + "\n".join(skipped)
            custom_dialogs.showinfo(self.root, "Batch export", detail)
        else:
            message = "No files were written."
            if skipped:
                message += "\n\n" + "\n".join(skipped)
            custom_dialogs.showwarning(self.root, "Batch export", message)

    def _ask_batch_export_options(self):
        """Modal chooser for crop rectangles and export scope. Returns (indices, scope) or None."""
        result = {"value": None}
        dialog = tk.Toplevel(self.root)
        dialog.title("Batch export")
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)

        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text="Crops to export").pack(anchor=tk.W)
        crop_list = tk.Listbox(frame, height=min(6, len(self.saved_crops)), selectmode=tk.EXTENDED, exportselection=False)
        crop_list.pack(fill=tk.X, pady=(2, 8))
        for crop in self.saved_crops:
            x1, x2, y1, y2 = crop["bounds"]
            crop_list.insert(tk.END, f"{crop['name']}  ({x1},{y1})–({x2},{y2})")
        crop_list.select_set(0, tk.END)

        scope = tk.StringVar(value="current")
        ttk.Radiobutton(frame, text="This element only", variable=scope, value="current").pack(anchor=tk.W)
        ttk.Radiobutton(
            frame,
            text="Every element of this sample (same unit)",
            variable=scope,
            value="sample",
        ).pack(anchor=tk.W, pady=(0, 8))

        buttons = ttk.Frame(frame)
        buttons.pack(anchor=tk.CENTER)

        def accept():
            indices = list(crop_list.curselection())
            if not indices:
                custom_dialogs.showwarning(dialog, "No crops", "Select at least one crop.")
                return
            result["value"] = (indices, scope.get())
            dialog.destroy()

        def cancel():
            dialog.destroy()

        ttk.Button(buttons, text="Export", command=accept, width=10).pack(side=tk.LEFT, padx=4)
        ttk.Button(buttons, text="Cancel", command=cancel, width=10).pack(side=tk.LEFT, padx=4)
        dialog.bind("<Escape>", lambda _e: cancel())
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.geometry(f"+{self.root.winfo_rootx() + 40}+{self.root.winfo_rooty() + 60}")
        dialog.wait_window()
        return result["value"]

    def _export_crops_to_folder(self, crop_indices, scope, folder):
        crops = [self.saved_crops[i] for i in crop_indices if 0 <= i < len(self.saved_crops)]
        written = 0
        skipped = []
        for label, matrix in self._iter_crop_sources(scope):
            sample, analyte, unit = label
            if matrix is None:
                skipped.append(f"{analyte}: could not load")
                continue
            shape = (int(matrix.shape[0]), int(matrix.shape[1]))
            if self.saved_crop_shape is not None and shape != tuple(self.saved_crop_shape):
                skipped.append(f"{analyte}: size {shape[0]}×{shape[1]} does not match the saved crops")
                continue
            for crop in crops:
                bounds = crop["bounds"]
                x1, x2, y1, y2 = (int(v) for v in bounds)
                if x1 < 0 or y1 < 0 or x2 > shape[1] or y2 > shape[0] or x1 >= x2 or y1 >= y2:
                    skipped.append(f"{analyte} {crop['name']}: rectangle is outside the map")
                    continue
                piece = matrix[y1:y2, x1:x2]
                out_path = os.path.join(folder, crop_export_filename(sample, analyte, unit, crop["name"]))
                try:
                    pd.DataFrame(piece).to_excel(out_path, header=False, index=False)
                    written += 1
                except Exception as exc:
                    skipped.append(f"{os.path.basename(out_path)}: {exc}")
        return written, skipped

    def _crop_name_for_bounds(self, bounds):
        """Name of the saved crop matching these full-matrix bounds, if any."""
        if bounds is None:
            return "Crop 1"
        target = tuple(int(v) for v in bounds)
        for crop in self.saved_crops:
            if tuple(int(v) for v in crop["bounds"]) == target:
                return crop["name"]
        if self.saved_crops:
            return self.saved_crops[-1]["name"]
        return "Crop 1"

    def _iter_crop_sources(self, scope):
        """Yield (sample, analyte, unit) and the full matrix for each map to crop."""
        directory, sample, unit, analyte = self._current_sample_identity()

        def current_matrix():
            if self.is_zoomed and hasattr(self, "full_matrix_backup"):
                return self.full_matrix_backup
            return self.single_matrix

        if scope != "sample" or not sample:
            yield (sample or "sample", analyte or "element", unit), current_matrix()
            return

        if self.hdf5_session_path:
            meta = self.hdf5_session_meta
            elements = self._hdf5_elements_for_unit(meta, unit) if meta else []
            if not elements and analyte:
                elements = [analyte]
            for element in elements:
                try:
                    matrix = hdf5_session.reconstruct_raster(
                        self.hdf5_session_path,
                        sample,
                        element,
                        unit=unit or "ppm",
                    )
                except Exception:
                    matrix = None
                yield (sample, element, unit), matrix
            return

        paths = matching_sample_matrix_paths(directory, sample, unit) if directory and unit else []
        if not paths:
            yield (sample, analyte or "element", unit), current_matrix()
            return
        for path in paths:
            parsed = self.parse_matrix_filename(path)
            file_sample, file_analyte, file_unit = parsed
            try:
                matrix = self._load_matrix_file(path)
            except Exception:
                matrix = None
            yield (file_sample, file_analyte, file_unit), matrix

    # --- End Zoom/Crop Functionality ---

    # --- Polygon Selection for Statistics ---
    def toggle_polygon_mode(self):
        """Toggle polygon selection mode on/off."""
        if self.single_matrix is None:
            custom_dialogs.showwarning(self.root, "No Data", "Please load a matrix file first.")
            return
        
        if not self.polygon_active:
            # Activate polygon mode
            self.polygon_active = True
            self.polygon_vertices = []
            self.polygon_button.config(text="Cancel selection", style="Red.TButton")
            
            # Disable zoom mode if active
            if self.zoom_active:
                self.deactivate_zoom_mode()
            
            # Connect event handlers (single handler handles both single and double click)
            self.polygon_cid = self.single_canvas.mpl_connect('button_press_event', self.on_polygon_click)
            
            custom_dialogs.showinfo(self.root, "Polygon Selection", 
                              "Click to place vertices.\n"
                              "Double-click the last vertex (or click the first vertex) to complete the polygon.")
        else:
            # Deactivate polygon mode
            self.deactivate_polygon_mode()
    
    def deactivate_polygon_mode(self):
        """Deactivate polygon selection mode."""
        self.polygon_active = False
        self.polygon_vertices = []
        self.polygon_button.config(text="Select ROI", style="TButton")
        # Disconnect event handlers
        if hasattr(self, 'polygon_cid'):
            self.single_canvas.mpl_disconnect(self.polygon_cid)
        # Redraw to remove temporary vertices
        self.view_single_map()
    
    def on_polygon_click(self, event):
        """Handle click events for polygon selection (both single and double click)."""
        if not self.polygon_active or event.inaxes != self.single_ax:
            return
        
        # Get coordinates in data space
        if event.xdata is None or event.ydata is None:
            return
        
        ext = getattr(self, '_single_extent_um', None)
        if ext:
            dx, H, W = ext
            if dx <= 0:
                return
            x = int(round(event.xdata / dx))
            y = int(round(H - event.ydata / dx))
        else:
            x, y = int(event.xdata), int(event.ydata)

        # Validate bounds
        if x < 0 or y < 0 or x >= self.single_matrix.shape[1] or y >= self.single_matrix.shape[0]:
            return
        
        # Handle double-click to complete polygon
        # Note: double-click also triggers a single-click event, so we need to handle it carefully
        if event.dblclick:
            # Add the vertex first (if not already added by single-click)
            # Check if this vertex is already the last one (to avoid duplicates)
            if len(self.polygon_vertices) == 0 or self.polygon_vertices[-1] != (x, y):
                self.polygon_vertices.append((x, y))
            
            # Now complete if we have enough vertices
            if len(self.polygon_vertices) >= 3:
                self.complete_polygon()
            return
        
        # Handle single click
        # Check if clicking on first vertex (close polygon)
        if len(self.polygon_vertices) >= 3:
            first_x, first_y = self.polygon_vertices[0]
            # Check if click is near first vertex (within 5 pixels)
            if abs(x - first_x) < 5 and abs(y - first_y) < 5:
                self.complete_polygon()
                return
        
        # Add vertex
        self.polygon_vertices.append((x, y))
        
        # Redraw to show current polygon
        self.view_single_map()
    
    def complete_polygon(self):
        """Complete the polygon and calculate statistics."""
        if len(self.polygon_vertices) < 3:
            custom_dialogs.showwarning(self.root, "Invalid Polygon", "A polygon needs at least 3 vertices.")
            self.polygon_vertices = []
            self.view_single_map()
            return
        
        # Close the polygon by adding first vertex at the end
        vertices = self.polygon_vertices + [self.polygon_vertices[0]]
        
        # Prompt for polygon name
        name = tk.simpledialog.askstring("Polygon Name", "Enter a name for this region:")
        if not name:
            # User cancelled, clear the polygon
            self.polygon_vertices = []
            self.view_single_map()
            return
        
        # Get color for this polygon
        color = self.polygon_colors[self.polygon_color_index % len(self.polygon_colors)]
        self.polygon_color_index += 1
        
        # Calculate statistics
        stats_dict = self.calculate_polygon_statistics(vertices)
        
        # Store polygon data
        polygon_info = {
            'name': name,
            'vertices': vertices,
            'color': color,
            'stats': stats_dict
        }
        self.polygon_data.append(polygon_info)
        
        # Auto-save polygons
        self.save_polygons_for_file()
        
        # Clear current vertices and deactivate mode
        self.polygon_vertices = []
        self.deactivate_polygon_mode()
        
        # Update display
        self.view_single_map()
        
        # Update results window if open
        if self.polygon_results_window:
            self.update_polygon_results_table()
        
        custom_dialogs.showinfo(self.root, "Polygon Complete", f"Region '{name}' added. Statistics calculated.")
    
    def calculate_polygon_statistics(self, vertices, inclusion_mask=None):
        """Calculate statistics for pixels inside the polygon or inside ``inclusion_mask``.

        When ``inclusion_mask`` is a bool array matching the current map shape (e.g. specimen
        component mask), statistics use exactly those pixels—voids / holes inside the outer
        contour are excluded. Otherwise uses a simple closed ``Path`` from *vertices* (holes
        are *not* excluded).
        """
        h, w = self.single_matrix.shape
        y_coords, x_coords = np.mgrid[0:h, 0:w]
        points = np.column_stack([x_coords.ravel(), y_coords.ravel()])

        use_mask = inclusion_mask is not None
        if use_mask:
            m = np.asarray(inclusion_mask, dtype=bool)
            if m.shape != (h, w):
                use_mask = False

        if use_mask:
            mask = m.ravel()
        else:
            from matplotlib.path import Path
            path = Path(vertices)
            mask = path.contains_points(points)
        mask = np.asarray(mask, dtype=bool).reshape(h, w)
        
        # Get values inside polygon
        values = self.single_matrix[mask]
        values = values[~np.isnan(values)]  # Remove NaN values
        
        if len(values) == 0:
            return {
                'sum': 0, 'mean': 0, 'std': 0, 'min': 0, 'max': 0,
                'median': 0, 'mode': 0, 'area_um2': 0, 'pixel_count': 0
            }
        
        # Calculate statistics
        pixel_count = len(values)
        pixel_size_um = self._effective_pixel_size_um()
        area_um2 = pixel_count * (pixel_size_um ** 2)
        
        # For mode, use the most frequent value (rounded for continuous data)
        # Bin the data and find the mode
        if SCIPY_AVAILABLE:
            try:
                mode_result = stats.mode(np.round(values, decimals=2))
                mode_value = float(mode_result.mode[0])
            except:
                # Fallback: use median if mode calculation fails
                mode_value = float(np.median(values))
        else:
            # Fallback: use histogram to find mode
            try:
                hist, bin_edges = np.histogram(np.round(values, decimals=2), bins=50)
                mode_bin = np.argmax(hist)
                mode_value = float((bin_edges[mode_bin] + bin_edges[mode_bin + 1]) / 2)
            except:
                mode_value = float(np.median(values))
        
        stats_dict = {
            'sum': float(np.sum(values)),
            'mean': float(np.mean(values)),
            'std': float(np.std(values)),
            'min': float(np.min(values)),
            'max': float(np.max(values)),
            'median': float(np.median(values)),
            'mode': mode_value,
            'area_um2': area_um2,
            'pixel_count': pixel_count
        }
        
        return stats_dict
    
    def recalculate_all_polygon_statistics(self):
        """Recalculate statistics for all existing polygons with the current element data."""
        if not self.polygon_data or self.single_matrix is None:
            return
        
        # Recalculate statistics for each polygon
        for poly_data in self.polygon_data:
            stored_vertices = poly_data['vertices']
            # Remove the duplicate first vertex at the end if present (for calculation)
            # The stored vertices have the first vertex duplicated at the end to close the polygon
            if len(stored_vertices) > 0 and stored_vertices[0] == stored_vertices[-1]:
                vertices = stored_vertices[:-1]
            else:
                vertices = stored_vertices
            # Recalculate statistics (specimen ROIs use stored mask so holes stay excluded)
            poly_data['stats'] = self.calculate_polygon_statistics(
                vertices,
                inclusion_mask=poly_data.get('specimen_mask'),
            )
        
        # Update the results table if it's open
        if self.polygon_results_table:
            self.update_polygon_results_table()
    
    def show_polygon_results_window(self):
        """Show or create the polygon statistics results window."""
        if self.polygon_results_window is None or not self.polygon_results_window.winfo_exists():
            # Create new window
            self.polygon_results_window = tk.Toplevel(self.root)
            self.polygon_results_window.title("Region Statistics")
            self.polygon_results_window.geometry("900x500")
            
            # Create frame for table and scrollbar
            table_frame = tk.Frame(self.polygon_results_window)
            table_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
            
            # Create Treeview with scrollbars
            scrollbar_y = ttk.Scrollbar(table_frame, orient=tk.VERTICAL)
            scrollbar_x = ttk.Scrollbar(table_frame, orient=tk.HORIZONTAL)
            
            columns = ('Name', 'Sum', 'Mean', 'SD', 'Min', 'Max', 'Median', 'Mode', 'Area (µm²)', 'Pixels')
            self.polygon_results_table = ttk.Treeview(table_frame, columns=columns, show='headings',
                                                     yscrollcommand=scrollbar_y.set,
                                                     xscrollcommand=scrollbar_x.set)
            
            # Configure scrollbars
            scrollbar_y.config(command=self.polygon_results_table.yview)
            scrollbar_x.config(command=self.polygon_results_table.xview)
            
            # Set column headings and widths
            column_widths = {'Name': 100, 'Sum': 80, 'Mean': 80, 'SD': 80, 'Min': 80, 'Max': 80,
                           'Median': 80, 'Mode': 80, 'Area (µm²)': 100, 'Pixels': 80}
            for col in columns:
                self.polygon_results_table.heading(col, text=col)
                self.polygon_results_table.column(col, width=column_widths.get(col, 100))
            
            # Pack table and scrollbars
            self.polygon_results_table.grid(row=0, column=0, sticky='nsew')
            scrollbar_y.grid(row=0, column=1, sticky='ns')
            scrollbar_x.grid(row=1, column=0, sticky='ew')
            table_frame.grid_rowconfigure(0, weight=1)
            table_frame.grid_columnconfigure(0, weight=1)
            
            # Configure table for extended selection (multiple rows)
            self.polygon_results_table.configure(selectmode='extended')
            
            # Bind copy and cut keyboard shortcuts
            self.polygon_results_table.bind('<Control-c>', self.copy_polygon_table_selection)
            self.polygon_results_table.bind('<Control-C>', self.copy_polygon_table_selection)
            self.polygon_results_table.bind('<Control-x>', self.copy_polygon_table_selection)
            self.polygon_results_table.bind('<Control-X>', self.copy_polygon_table_selection)
            
            # Bind right-click for context menu
            self.polygon_results_table.bind('<Button-3>', self.show_polygon_table_context_menu)
            
            # Create context menu
            self.polygon_table_context_menu = tk.Menu(self.polygon_results_window, tearoff=0)
            self.polygon_table_context_menu.add_command(label="Copy", command=self.copy_polygon_table_selection)
            self.polygon_table_context_menu.add_separator()
            self.polygon_table_context_menu.add_command(label="Select All", command=self.select_all_polygon_table_rows)
            
            # Export button
            export_frame = tk.Frame(self.polygon_results_window)
            export_frame.pack(fill=tk.X, padx=10, pady=(0, 10))
            ttk.Button(export_frame, text="Export to CSV", command=self.export_polygon_results).pack(side=tk.RIGHT)
        
        # Update the table
        self.update_polygon_results_table()
        
        # Bring window to front
        self.polygon_results_window.lift()
        self.polygon_results_window.focus()
    
    def update_polygon_results_table(self):
        """Update the polygon results table with current data."""
        if self.polygon_results_table is None:
            return
        
        # Clear existing items
        for item in self.polygon_results_table.get_children():
            self.polygon_results_table.delete(item)
        
        # Add rows for each polygon (compute stats lazily if missing)
        for poly_data in self.polygon_data:
            stats = poly_data.get('stats')
            if stats is None:
                vertices = poly_data.get('vertices', [])
                # Stored vertices already include the closing point.
                if len(vertices) > 0 and vertices[0] == vertices[-1]:
                    vertices_for_stats = vertices[:-1]
                else:
                    vertices_for_stats = vertices
                stats = self.calculate_polygon_statistics(
                    vertices_for_stats,
                    inclusion_mask=poly_data.get('specimen_mask'),
                )
                poly_data['stats'] = stats
            values = (
                poly_data['name'],
                f"{stats['sum']:.2f}",
                f"{stats['mean']:.2f}",
                f"{stats['std']:.2f}",
                f"{stats['min']:.2f}",
                f"{stats['max']:.2f}",
                f"{stats['median']:.2f}",
                f"{stats['mode']:.2f}",
                f"{stats['area_um2']:.2f}",
                f"{stats['pixel_count']}"
            )
            self.polygon_results_table.insert('', tk.END, values=values)
    
    def show_polygon_table_context_menu(self, event):
        """Show context menu on right-click."""
        if self.polygon_results_table is None:
            return
        
        # Select the item under the cursor if not already selected
        item = self.polygon_results_table.identify_row(event.y)
        if item:
            if item not in self.polygon_results_table.selection():
                self.polygon_results_table.selection_set(item)
        
        # Show context menu
        try:
            self.polygon_table_context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.polygon_table_context_menu.grab_release()
    
    def select_all_polygon_table_rows(self):
        """Select all rows in the polygon results table."""
        if self.polygon_results_table is None:
            return
        
        all_items = self.polygon_results_table.get_children()
        self.polygon_results_table.selection_set(all_items)
    
    def copy_polygon_table_selection(self, event=None):
        """Copy selected table cells/rows to clipboard."""
        if self.polygon_results_table is None:
            return "break"
        
        # Get selected items
        selected_items = self.polygon_results_table.selection()
        
        # If nothing selected, select all
        if not selected_items:
            selected_items = self.polygon_results_table.get_children()
            if not selected_items:
                return "break"
        
        # Get column names
        columns = self.polygon_results_table['columns']
        
        # Build clipboard text
        clipboard_lines = []
        
        # First, add header row
        header_row = '\t'.join(columns)
        clipboard_lines.append(header_row)
        
        # Add data rows for selected items
        for item_id in selected_items:
            item_values = self.polygon_results_table.item(item_id, 'values')
            if item_values:
                clipboard_lines.append('\t'.join(str(v) for v in item_values))
        
        # Copy to clipboard
        clipboard_text = '\n'.join(clipboard_lines)
        self.root.clipboard_clear()
        self.root.clipboard_append(clipboard_text)
        
        return "break"  # Prevent default behavior
    
    def export_polygon_results(self):
        """Export polygon statistics to CSV."""
        if not self.polygon_data:
            custom_dialogs.showwarning(self.root, "No Data", "No polygon regions to export.")
            return
        
        file_path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv")]
        )
        
        if not file_path:
            return
        
        try:
            # Create DataFrame
            rows = []
            for poly_data in self.polygon_data:
                row = {'Name': poly_data['name']}
                row.update(poly_data['stats'])
                rows.append(row)
            
            df = pd.DataFrame(rows)
            df.to_csv(file_path, index=False)
            custom_dialogs.showinfo(self.root, "Export Complete", f"Statistics exported to:\n{file_path}")
        except Exception as e:
            custom_dialogs.showerror(self.root, "Export Error", f"Failed to export:\n{e}")
    
    def clear_all_polygons(self):
        """Clear all polygon selections."""
        if not self.polygon_data:
            custom_dialogs.showinfo(self.root, "No Polygons", "No polygons to clear.")
            return
        
        result = custom_dialogs.askyesno(self.root, "Clear All Polygons", 
                                    f"Are you sure you want to clear all {len(self.polygon_data)} polygon region(s)?")
        if result:
            self.polygon_data = []
            self.polygon_patches = []
            self.polygon_color_index = 0
            self.polygon_vertices = []
            if self.polygon_active:
                self.deactivate_polygon_mode()
            
            # Auto-save (empty polygons)
            self.save_polygons_for_file()
            
            self.view_single_map()
            if self.polygon_results_table:
                self.update_polygon_results_table()
            custom_dialogs.showinfo(self.root, "Cleared", "All polygon regions have been cleared.")

    def get_polygon_file_path(self):
        """Get the path to the polygon JSON file for the current matrix or HDF5 map."""
        if self.hdf5_session_path and self.hdf5_sample.get() and self.hdf5_element.get():
            session_dir = os.path.dirname(self.hdf5_session_path)
            session_base = os.path.splitext(os.path.basename(self.hdf5_session_path))[0]
            sample = self._safe_path_token(self.hdf5_sample.get())
            element = self._safe_path_token(self.hdf5_element.get())
            unit = self._safe_path_token(self.hdf5_unit.get())
            return os.path.join(
                session_dir,
                f"{session_base}__{sample}__{element}_{unit}_polygons.json",
            )
        if not self.single_file_path:
            return None
        # Create polygon file path: same directory, same name, with _polygons.json extension
        base_path = os.path.splitext(self.single_file_path)[0]
        return f"{base_path}_polygons.json"
    
    def save_polygons_for_file(self):
        """Auto-save polygons to JSON file associated with current matrix file."""
        if not self.single_file_path and not self.hdf5_session_path:
            return
        
        polygon_file = self.get_polygon_file_path()
        if not polygon_file:
            return
        
        try:
            # Prepare data for JSON serialization
            # Convert numpy arrays to lists and handle color conversion
            json_data = []
            for poly_data in self.polygon_data:
                # Convert vertices (list of tuples) to list of lists
                vertices = [[float(v[0]), float(v[1])] for v in poly_data['vertices']]
                
                # Convert color (may be numpy array or tuple) to list
                color = poly_data['color']
                if isinstance(color, np.ndarray):
                    color = color.tolist()
                elif isinstance(color, tuple):
                    color = list(color)
                
                row = {
                    'name': poly_data['name'],
                    'vertices': vertices,
                    'color': color,
                    'source': poly_data.get('source', 'manual'),
                    # Stats are not saved; recalculated on load / Tabulate.
                }
                enc = self._encode_specimen_mask_json(poly_data.get('specimen_mask'))
                if enc is not None:
                    row['specimen_mask'] = enc
                json_data.append(row)
            
            # Save to JSON file
            with open(polygon_file, 'w') as f:
                json.dump(json_data, f, indent=2)
        except Exception as e:
            # Silently fail - don't interrupt user workflow
            pass
    
    def load_polygons_for_file(self):
        """Auto-load polygons from JSON file associated with current matrix file."""
        if self.single_matrix is None:
            return
        if not self.single_file_path and not self.hdf5_session_path:
            return
        
        polygon_file = self.get_polygon_file_path()
        if not polygon_file or not os.path.exists(polygon_file):
            # No saved polygons for this file
            return
        
        try:
            with open(polygon_file, 'r') as f:
                json_data = json.load(f)
            
            # Clear existing polygons
            self.polygon_data = []
            self.polygon_patches = []
            
            # Get matrix dimensions for validation
            h, w = self.single_matrix.shape
            
            # Load polygons and validate they're within bounds
            loaded_count = 0
            skipped_count = 0
            
            for poly_json in json_data:
                vertices = [(float(v[0]), float(v[1])) for v in poly_json['vertices']]
                
                # Validate vertices are within matrix bounds
                valid = True
                for x, y in vertices:
                    if x < 0 or x >= w or y < 0 or y >= h:
                        valid = False
                        break
                
                if not valid:
                    skipped_count += 1
                    continue
                
                # Convert color back to appropriate format
                color = poly_json['color']
                if isinstance(color, list):
                    if len(color) == 4:  # RGBA
                        color = tuple(color)
                    elif len(color) == 3:  # RGB
                        color = tuple(color)
                
                if len(vertices) > 1 and vertices[0] == vertices[-1]:
                    vertices_for_stats = vertices[:-1]
                else:
                    vertices_for_stats = vertices

                s_mask = self._decode_specimen_mask_json(
                    poly_json.get('specimen_mask'),
                    (h, w),
                )
                # Recalculate statistics with current matrix data
                stats_dict = self.calculate_polygon_statistics(
                    vertices_for_stats,
                    inclusion_mask=s_mask,
                )

                polygon_info = {
                    'name': poly_json['name'],
                    'vertices': vertices,
                    'color': color,
                    'stats': stats_dict,
                    'source': poly_json.get('source', 'manual'),
                }
                if s_mask is not None:
                    polygon_info['specimen_mask'] = s_mask
                    # Avoid eager hole-outline computation on load (can be slow).
                    # Recomputed lazily only if/when drawing holes is enabled.
                    polygon_info['specimen_hole_loops'] = None
                self.polygon_data.append(polygon_info)
                loaded_count += 1
            
            # Update color index to avoid color conflicts
            if loaded_count > 0:
                self.polygon_color_index = len(self.polygon_data) % len(self.polygon_colors)
            
            # Update display if polygons were loaded
            if loaded_count > 0:
                self.view_single_map()
                if skipped_count > 0:
                    custom_dialogs.showinfo(self.root, "Polygons Loaded", 
                                      f"Loaded {loaded_count} polygon region(s).\n"
                                      f"{skipped_count} polygon(s) skipped (out of bounds).")
        except Exception as e:
            # Silently fail - don't interrupt user workflow
            pass
    
    # --- End Polygon Selection Functionality ---

    # --- The rest of the code (RGB tab, etc) remains unchanged ---

    def build_rgb_tab(self):
        control_container, control_frame = self._make_scrollable_control_panel(self.rgb_tab)
        control_container.pack(side=tk.LEFT, fill=tk.Y)
        self._add_report_issue_button(control_frame)

        display_frame = tk.Frame(self.rgb_tab, bg="black")
        display_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        dataset_group = ttk.LabelFrame(control_frame, text="Dataset", padding=10)
        dataset_group.pack(fill=tk.X, pady=(0, 5))
        _rgb_load_width = 12
        ttk.Button(
            dataset_group,
            text="Load HDF5",
            command=self.import_rgb_hdf5_session,
            width=_rgb_load_width,
        ).pack(pady=(0, 4))
        self.rgb_hdf5_session_label = ttk.Label(dataset_group, text="HDF5: None", style="Status.TLabel")
        self.rgb_hdf5_session_label.pack(anchor='center', pady=(0, 4))
        rgb_hdf5_center = ttk.Frame(dataset_group)
        rgb_hdf5_center.pack(anchor=tk.CENTER)
        ttk.Label(rgb_hdf5_center, text="Sample").pack(anchor=tk.CENTER)
        self.rgb_hdf5_sample_combo = ttk.Combobox(
            rgb_hdf5_center,
            textvariable=self.rgb_hdf5_sample,
            state="disabled",
            width=_rgb_load_width,
        )
        self.rgb_hdf5_sample_combo.pack(pady=(0, 4))
        self.rgb_hdf5_sample_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_rgb_hdf5_sample_changed())
        ttk.Label(rgb_hdf5_center, text="Units").pack(anchor=tk.CENTER)
        self.rgb_hdf5_unit_combo = ttk.Combobox(
            rgb_hdf5_center,
            textvariable=self.rgb_hdf5_unit,
            state="disabled",
            width=_rgb_load_width,
        )
        self.rgb_hdf5_unit_combo.pack(pady=(0, 4))
        self.rgb_hdf5_unit_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_rgb_hdf5_unit_changed())
        self.file_root_label = ttk.Label(dataset_group, text="Nothing loaded yet", style="Status.TLabel")
        self.file_root_label.pack(anchor='center', pady=(4, 0))

        color_names = {'R': 'Red', 'G': 'Green', 'B': 'Blue'}
        _chan_bg = ttk.Style().lookup("TFrame", "background") or "#f0f0f0"
        slider_height = 140
        gradient_width = 12
        col_width = 48  # Min width per column for alignment

        channels_group = ttk.LabelFrame(control_frame, text="Channels", padding=10)
        channels_group.pack(fill=tk.X, pady=(0, 5))
        channels_grid = ttk.Frame(channels_group)
        channels_grid.pack(fill=tk.X)
        for c in range(3):
            channels_grid.columnconfigure(c, minsize=col_width, uniform='chan')

        load_icon = getattr(self, 'rgb_button_icons', {}).get('load')
        color_picker_icon = getattr(self, 'rgb_button_icons', {}).get('color_picker')
        self.rgb_sliders = {}
        self.rgb_labels = {}
        self.rgb_color_buttons = {}
        self.rgb_gradient_canvases = {}
        elem_labels = {}

        # Row 0: Load buttons
        for i, ch in enumerate(['R', 'G', 'B']):
            col = ttk.Frame(channels_grid)
            col.grid(row=0, column=i, padx=4, pady=(0, 2), sticky='n')
            if load_icon:
                load_btn = tk.Button(col, image=load_icon, command=lambda c=ch: self.load_rgb_file(c), padx=2, pady=2, bg='#f0f0f0', relief='flat', highlightthickness=0, bd=0)
                load_btn.image = load_icon
                load_btn.pack(anchor='center')
            else:
                load_btn = ttk.Button(col, text="Load", command=lambda c=ch: self.load_rgb_file(c), width=4)
                load_btn.pack(anchor='center')
            self._create_tooltip(load_btn, f"Load {color_names[ch]} channel (matrix file, or HDF5 element if session loaded)")

        # Row 1: Element labels
        for i, ch in enumerate(['R', 'G', 'B']):
            col = ttk.Frame(channels_grid)
            col.grid(row=1, column=i, padx=4, pady=(0, 2), sticky='n')
            lbl = ttk.Label(col, text="", style="Status.TLabel")
            lbl.pack(anchor='center')
            elem_labels[ch] = lbl

        # Row 2: "Slider max:" label (spanning above entries)
        ttk.Label(channels_grid, text="Slider max:").grid(row=2, column=0, columnspan=3, sticky='n', pady=(0, 2))

        # Row 3: Slider max entries
        for i, ch in enumerate(['R', 'G', 'B']):
            col = ttk.Frame(channels_grid)
            col.grid(row=3, column=i, padx=4, pady=(0, 2), sticky='n')
            self.rgb_max_limits[ch] = tk.DoubleVar(value=1.0)
            cap_entry = ttk.Entry(col, textvariable=self.rgb_max_limits[ch], width=6)
            cap_entry.pack(anchor='center')
            cap_entry.bind("<Return>", lambda e, c=ch: self.set_rgb_max_slider_limit(c))
            cap_entry.bind("<FocusOut>", lambda e, c=ch: self.set_rgb_max_slider_limit(c))

        # Row 4: Current slider value + vertical sliders + gradients
        for i, ch in enumerate(['R', 'G', 'B']):
            col = ttk.Frame(channels_grid)
            col.grid(row=4, column=i, padx=4, pady=(0, 2), sticky='n')
            rgb_slider_val_label = ttk.Label(col, text="1", width=7)  # fixed width for whole numbers (avoids resize)
            rgb_slider_val_label.pack(anchor='center', pady=(0, 2))
            slider_cell = ttk.Frame(col)
            slider_cell.pack(anchor='center')
            max_var = self.rgb_slider_max_var[ch]
            max_var.set(1.0)

            def on_slider_change(val, c=ch, val_label=rgb_slider_val_label):
                v = float(val)
                val_label.config(text=str(int(round(v))))
                self.update_rgb_max_value_display(c)
                # Clear data resets every slider after the matrices are gone. Those
                # callbacks are often delivered on the next Tk turn (inside the
                # "Cleared" dialog) and used to open a stack of "No Data" warnings.
                if self._rgb_suppress_overlay:
                    return
                if all(self.rgb_data[name] is None for name in "RGB"):
                    return
                self.view_rgb_overlay()

            # Use classic tk.Scale for reliable thumb tracking (ttk.Scale can fail on Windows)
            max_slider = tk.Scale(
                slider_cell,
                from_=1,
                to=0,
                orient=tk.VERTICAL,
                length=slider_height,
                variable=max_var,
                command=on_slider_change,
                resolution=0.01,
                showvalue=0,
                bg='#f0f0f0',
                troughcolor='#e0e0e0',
                highlightthickness=0,
            )
            max_slider.pack(side=tk.LEFT)
            gradient_canvas = tk.Canvas(slider_cell, height=slider_height, width=gradient_width, bg=_chan_bg, highlightthickness=0)
            gradient_canvas.pack(side=tk.LEFT)
            self.draw_gradient_vertical(gradient_canvas, self.rgb_colors[ch], gradient_width, slider_height)
            self.rgb_gradient_canvases[ch] = gradient_canvas

            self.rgb_sliders[ch] = {'max': max_slider}
            self.rgb_labels[ch] = {'elem': elem_labels[ch], 'slider_value': rgb_slider_val_label}

        # Row 5: Color picker buttons
        for i, ch in enumerate(['R', 'G', 'B']):
            col = ttk.Frame(channels_grid)
            col.grid(row=5, column=i, padx=4, pady=(0, 4), sticky='n')
            if color_picker_icon:
                color_btn = tk.Button(col, image=color_picker_icon, bg=self.rgb_colors[ch], fg='black',
                                      command=lambda c=ch: self.pick_channel_color(c), padx=2, pady=2,
                                      highlightthickness=0, bd=0, relief='flat')
                color_btn.image = color_picker_icon
            else:
                color_btn = tk.Button(col, text="Color", bg=self.rgb_colors[ch], fg='black', font=("TkDefaultFont", 10),
                                      command=lambda c=ch: self.pick_channel_color(c), width=4, padx=0, pady=0,
                                      highlightthickness=0, bd=0, relief='flat')
            color_btn.pack(anchor='center')
            self.rgb_color_buttons[ch] = color_btn
            self._create_tooltip(color_btn, f"Pick color for {color_names[ch]} channel")

        ttk.Checkbutton(channels_group, text="Normalize to 99th %", variable=self.normalize_var).pack(anchor='w', pady=(2, 0))

        scale_group = ttk.LabelFrame(control_frame, text="Spatial scale bar", padding=10)
        scale_group.pack(fill=tk.X, pady=(0, 5))
        scale_grid = ttk.Frame(scale_group)
        scale_grid.pack(fill=tk.X)
        ttk.Label(scale_grid, text="Pixel size (µm)").grid(row=0, column=0, sticky="w", pady=1)
        ttk.Entry(scale_grid, textvariable=self.rgb_pixel_size, width=4).grid(
            row=0, column=1, sticky="w", padx=(8, 0), pady=1
        )
        ttk.Label(scale_grid, text="Cells/pixel").grid(row=1, column=0, sticky="w", pady=1)
        self.rgb_cells_per_pixel_label = ttk.Label(
            scale_grid, text="", foreground="#8a5a00", font=("TkDefaultFont", 12, "bold")
        )
        self.rgb_cells_per_pixel_label.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=1)
        ttk.Label(scale_grid, text="Length (µm)").grid(row=2, column=0, sticky="w", pady=1)
        ttk.Entry(scale_grid, textvariable=self.rgb_scale_length, width=4).grid(
            row=2, column=1, sticky="w", padx=(8, 0), pady=1
        )
        ttk.Checkbutton(scale_group, text="Show scale bar", variable=self.rgb_show_scalebar).pack(anchor='w', pady=(2, 0))

        overlay_group = ttk.LabelFrame(control_frame, text="Overlay", padding=10)
        overlay_group.pack(fill=tk.X, pady=(0, 5))
        rgb_export_fmt_row = ttk.Frame(overlay_group)
        rgb_export_fmt_row.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(rgb_export_fmt_row, text="Export format:").pack(side=tk.LEFT)
        ttk.Combobox(
            rgb_export_fmt_row,
            textvariable=self.export_image_format,
            values=["PNG", "TIFF"],
            width=8,
            state="readonly",
        ).pack(side=tk.LEFT, padx=(5, 0))
        rgb_action_frame = ttk.Frame(overlay_group)
        rgb_action_frame.pack(fill=tk.X)
        viewmap_icon = getattr(self, 'rgb_button_icons', {}).get('viewmap')
        save_icon = getattr(self, 'rgb_button_icons', {}).get('save')
        # View overlay: hint label + viewmap (eye) icon button (ScaleBarOn style)
        view_cell = ttk.Frame(rgb_action_frame)
        view_cell.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Label(view_cell, text="View overlay", style="Hint.TLabel").pack(pady=(0, 2))
        if viewmap_icon:
            view_btn = tk.Button(view_cell, image=viewmap_icon, command=self.view_rgb_overlay, padx=2, pady=8, bg='#f0f0f0', relief='flat', highlightthickness=0, bd=0)
            view_btn.image = viewmap_icon
            view_btn.pack(anchor=tk.CENTER)
        else:
            view_btn = ttk.Button(view_cell, text="View", command=self.view_rgb_overlay, width=6)
            view_btn.pack(anchor=tk.CENTER)
        # Save RGB: hint label + centered icon button
        save_cell = ttk.Frame(rgb_action_frame)
        save_cell.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Label(save_cell, text="Save RGB", style="Hint.TLabel").pack(pady=(0, 2))
        if save_icon:
            save_btn = tk.Button(save_cell, image=save_icon, command=self.save_rgb_image, padx=2, pady=8, bg='#f0f0f0', relief='flat', highlightthickness=0, bd=0)
            save_btn.image = save_icon
            save_btn.pack(anchor=tk.CENTER)
        else:
            save_btn = ttk.Button(save_cell, text="Save", command=self.save_rgb_image, width=6)
            save_btn.pack(anchor=tk.CENTER)
        # Clear data: same row as View/Save, icon or text (trash from icons/bin.svg)
        clear_cell = ttk.Frame(rgb_action_frame)
        clear_cell.pack(side=tk.LEFT)
        ttk.Label(clear_cell, text="Clear data", style="Hint.TLabel").pack(pady=(0, 2))
        clear_icon = getattr(self, 'rgb_button_icons', {}).get('clear')  # bin.svg
        if clear_icon:
            clear_btn = tk.Button(clear_cell, image=clear_icon, command=self.clear_rgb_data, padx=2, pady=8, bg='#f44336', fg='black', relief='flat', highlightthickness=0, bd=0)
            clear_btn.image = clear_icon
            clear_btn.pack(anchor=tk.CENTER)
        else:
            clear_btn = ttk.Button(clear_cell, text="Clear", command=self.clear_rgb_data, style="Red.TButton", width=6)
            clear_btn.pack(anchor=tk.CENTER)

        # RGB Zoom & crop (mirrors Element Viewer styling)
        rgb_zoom_group = ttk.LabelFrame(control_frame, text="Zoom & crop", padding=10)
        rgb_zoom_group.pack(fill=tk.X, pady=(0, 5))
        self.rgb_zoom_button = ttk.Button(rgb_zoom_group, text="Select region (RGB)", command=self.toggle_rgb_zoom_mode, width=16)
        self.rgb_zoom_button.pack(anchor=tk.CENTER, pady=(0, 2))
        self.rgb_use_single_roi_button = ttk.Button(
            rgb_zoom_group,
            text="Use Element Viewer ROI",
            command=self.use_single_viewer_roi_in_rgb,
            width=20,
        )
        self.rgb_use_single_roi_button.pack(anchor=tk.CENTER, pady=(0, 2))
        self.rgb_save_crop_button = ttk.Button(
            rgb_zoom_group,
            text="Save cropped matrices",
            command=self.save_rgb_cropped_matrices,
            state=tk.DISABLED,
            width=20,
        )
        self.rgb_save_crop_button.pack(anchor=tk.CENTER, pady=(0, 2))
        self.rgb_reset_zoom_button = ttk.Button(
            rgb_zoom_group,
            text="Reset RGB view",
            command=self.reset_rgb_zoom,
            state=tk.DISABLED,
            width=16,
        )
        self.rgb_reset_zoom_button.pack(anchor=tk.CENTER, pady=(0, 0))

        ratio_group = ttk.LabelFrame(control_frame, text="Correlation & ratio", padding=10)
        ratio_group.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(ratio_group, text="Element 1 (num.):").pack(anchor='w')
        elem1_menu = ttk.Combobox(
            ratio_group,
            textvariable=self.correlation_elem1,
            values=['R', 'G', 'B'],
            state='readonly',
            font=("TkDefaultFont", 12),
            width=8,
        )
        elem1_menu.pack(fill=tk.X, pady=(0, 2))
        ttk.Label(ratio_group, text="Element 2 (denom.):").pack(anchor='w')
        elem2_menu = ttk.Combobox(
            ratio_group,
            textvariable=self.correlation_elem2,
            values=['R', 'G', 'B'],
            state='readonly',
            font=("TkDefaultFont", 12),
            width=8,
        )
        elem2_menu.pack(fill=tk.X, pady=(0, 2))
        ttk.Button(
            ratio_group,
            text="Ratio map",
            command=self.calculate_ratio_map,
            style="Green.TButton",
            width=10,
        ).pack(pady=(2, 2))
        self.correlation_label = ttk.Label(ratio_group, text="Pearson r: --", style="Status.TLabel")
        self.correlation_label.pack(anchor='w')
        ttk.Button(ratio_group, text="Save ratio matrix", command=self.save_ratio_matrix, width=12).pack(pady=(2, 0))

        # Add responsive colorbar canvas for RGB overlay
        colorbar_frame = tk.Frame(display_frame, bg="black")
        colorbar_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=(0, 0))
        self.rgb_colorbar_figure, self.rgb_colorbar_ax = plt.subplots(figsize=(3, 1.2), dpi=100, facecolor='black')
        self.rgb_colorbar_ax.set_facecolor('black')
        self.rgb_colorbar_ax.axis('off')
        self.rgb_colorbar_canvas = FigureCanvasTkAgg(self.rgb_colorbar_figure, master=colorbar_frame)
        self.rgb_colorbar_canvas.get_tk_widget().configure(bg="black", highlightthickness=0, bd=0)
        self.rgb_colorbar_canvas.get_tk_widget().pack(fill=tk.X, expand=True)

        self.rgb_figure = plt.figure(facecolor='black')
        self.rgb_figure.patch.set_facecolor('black')
        # Scale bar underneath image (row 1) so bar and label can sit close without crowding
        gs_rgb = self.rgb_figure.add_gridspec(2, 1, height_ratios=[1, 0.08], hspace=0.02)
        self.rgb_ax = self.rgb_figure.add_subplot(gs_rgb[0, 0])
        self.rgb_scale_bar_ax = self.rgb_figure.add_subplot(gs_rgb[1, 0])
        self.rgb_ax.set_facecolor('black')
        self.rgb_ax.axis('off')
        self.rgb_scale_bar_ax.set_facecolor('black')
        self.rgb_scale_bar_ax.axis('off')
        self.rgb_canvas = FigureCanvasTkAgg(self.rgb_figure, master=display_frame)
        self.rgb_canvas.get_tk_widget().configure(bg='black', highlightthickness=0)
        self.rgb_canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

    def pick_channel_color(self, channel):
        # Open color chooser and update color for the channel
        initial_color = self.rgb_colors[channel]
        color_code = colorchooser.askcolor(title=f"Pick color for channel {channel}", color=initial_color)
        if color_code and color_code[1]:
            self.rgb_colors[channel] = color_code[1]
            # Update button color
            self.rgb_color_buttons[channel].configure(bg=color_code[1])
            # Redraw vertical gradient
            self.draw_gradient_vertical(self.rgb_gradient_canvases[channel], color_code[1], 12, 140)
            # Update overlay if visible
            self.view_rgb_overlay()

    def update_rgb_max_value_display(self, channel):
        """Update the slider value display for the specified RGB channel (no-op; value shown by slider callback)."""
        pass

    def _release_rgb_zoom_selector(self):
        """Drop the RGB rectangle selector without redrawing the overlay."""
        self.rgb_zoom_active = False
        selector = self.rgb_rectangle_selector
        self.rgb_rectangle_selector = None
        if selector is not None:
            try:
                selector.set_active(False)
            except Exception:
                pass
        if hasattr(self, "rgb_zoom_button"):
            self.rgb_zoom_button.config(text="Select region (RGB)", style="TButton")

    def _reset_rgb_crop_state(self):
        """Forget an RGB crop without redrawing."""
        self.rgb_is_zoomed = False
        self.rgb_crop_bounds = None
        if hasattr(self, "rgb_save_crop_button"):
            self.rgb_save_crop_button.config(state=tk.DISABLED)
        if hasattr(self, "rgb_reset_zoom_button"):
            self.rgb_reset_zoom_button.config(state=tk.DISABLED)

    def clear_rgb_data(self):
        """Clear all RGB data and reset the interface."""
        # Slider command callbacks (and a live RectangleSelector) must not run
        # view_rgb_overlay or blit against axes we are about to wipe.
        self._rgb_suppress_overlay = True
        try:
            self._release_rgb_zoom_selector()
            self._reset_rgb_crop_state()
            self._clear_rgb_channels_only()
            self._clear_rgb_hdf5_session()
            if self.file_root_label is not None:
                self.file_root_label.config(text="Nothing loaded yet")
            if hasattr(self, "correlation_label"):
                self.correlation_label.config(text="Pearson r: --")
            # Clear the overlay displays
            if hasattr(self, 'rgb_ax') and self.rgb_ax is not None:
                self.rgb_ax.clear()
                self.rgb_ax.axis('off')
                self.rgb_ax.set_facecolor('black')
            if hasattr(self, 'rgb_scale_bar_ax') and self.rgb_scale_bar_ax is not None:
                self.rgb_scale_bar_ax.clear()
                self.rgb_scale_bar_ax.axis('off')
                self.rgb_scale_bar_ax.set_facecolor('black')
            if hasattr(self, 'rgb_canvas'):
                self.rgb_canvas.draw()
            if hasattr(self, 'rgb_colorbar_ax') and self.rgb_colorbar_ax is not None:
                self.rgb_colorbar_ax.clear()
                self.rgb_colorbar_ax.axis('off')
                if hasattr(self, 'rgb_colorbar_canvas'):
                    self.rgb_colorbar_canvas.draw()
            # Deliver any slider commands queued for the next idle turn
            # before the confirmation dialog starts its own event loop.
            try:
                self.root.update_idletasks()
            except tk.TclError:
                pass
        finally:
            self._rgb_suppress_overlay = False
        custom_dialogs.showinfo(self.root, "Cleared", "All RGB data has been cleared.")

    def _clear_rgb_channels_only(self):
        """Clear loaded RGB channel matrices and reset per-channel UI."""
        for ch in ['R', 'G', 'B']:
            self.rgb_data[ch] = None
            if ch in self.rgb_labels:
                self.rgb_labels[ch]['elem'].config(text="")
            if ch in self.rgb_sliders:
                self.rgb_sliders[ch]['max'].config(from_=1, to=0)
                self.rgb_slider_max_var[ch].set(1.0)
                self.rgb_labels[ch]['slider_value'].config(text="1")
            if ch in self.rgb_max_limits:
                self.rgb_max_limits[ch].set(1.0)
        if self.file_root_label is not None:
            if self.rgb_hdf5_session_path:
                basename = os.path.basename(self.rgb_hdf5_session_path)
                sample = self.rgb_hdf5_sample.get().strip()
                if sample:
                    self.file_root_label.config(text=f"Dataset: {sample} (HDF5: {basename})")
                else:
                    self.file_root_label.config(text=f"HDF5: {basename}")
            else:
                self.file_root_label.config(text="Nothing loaded yet")

    def _set_rgb_hdf5_selectors_enabled(self, enabled):
        state = "readonly" if enabled else "disabled"
        for combo in (self.rgb_hdf5_sample_combo, self.rgb_hdf5_unit_combo):
            combo.config(state=state)

    def _clear_rgb_hdf5_session(self):
        self.rgb_hdf5_session_path = None
        self.rgb_hdf5_session_meta = None
        self.rgb_hdf5_pixel_sizes_xy = {}
        self.rgb_hdf5_sample.set("")
        self.rgb_hdf5_unit.set("ppm")
        if hasattr(self, "rgb_hdf5_session_label"):
            self.rgb_hdf5_session_label.config(text="HDF5: None")
        if hasattr(self, "rgb_hdf5_sample_combo"):
            self.rgb_hdf5_sample_combo["values"] = []
            self.rgb_hdf5_unit_combo["values"] = []
            self._set_rgb_hdf5_selectors_enabled(False)

    def _apply_rgb_hdf5_session_metadata(self, meta):
        samples = sorted([s.name for s in meta.samples], key=self._natural_sort_key)
        self.rgb_hdf5_sample_combo["values"] = samples
        if samples:
            default_sample = meta.active_group if meta.active_group in samples else samples[0]
            self.rgb_hdf5_sample.set(default_sample)
        else:
            self.rgb_hdf5_sample.set("")

        units = self._hdf5_units_available(meta)
        self.rgb_hdf5_unit_combo["values"] = units
        if units:
            self.rgb_hdf5_unit.set(units[0])
        else:
            self.rgb_hdf5_unit.set("")

        self.rgb_hdf5_pixel_sizes_xy = self._populate_hdf5_pixel_sizes_xy(meta)

        self._set_rgb_hdf5_selectors_enabled(bool(samples and units))

        default_sample = self.rgb_hdf5_sample.get().strip()
        self._apply_hdf5_pixel_size(self.rgb_hdf5_pixel_sizes_xy, default_sample, self.rgb_pixel_size)
        self._clear_cells_per_pixel(rgb=True, from_hdf5=True)

        if self.file_root_label is not None and default_sample:
            self.file_root_label.config(text=f"Dataset: {default_sample}")

        if meta.imaging_model == hdf5_session.ImagingModel.FROM_SELECTIONS:
            custom_dialogs.showwarning(
                self.root,
                "FromSelections session",
                "This session uses the FromSelections imaging model. "
                "Raster reconstruction is not supported yet; only CellSpace sessions can be loaded.",
            )

    def _on_rgb_hdf5_sample_changed(self):
        sample = self.rgb_hdf5_sample.get().strip()
        self._apply_hdf5_pixel_size(self.rgb_hdf5_pixel_sizes_xy, sample, self.rgb_pixel_size)
        self._clear_cells_per_pixel(rgb=True, from_hdf5=True)
        self._clear_rgb_channels_only()

    def _on_rgb_hdf5_unit_changed(self):
        self._clear_rgb_channels_only()

    def import_rgb_hdf5_session(self):
        initial = self.rgb_hdf5_session_path or "."
        if initial and os.path.isfile(initial):
            initial = os.path.dirname(initial)
        path = filedialog.askopenfilename(
            initialdir=initial,
            title="Load HDF5 session",
            filetypes=[
                ("HDF5 session", "*.h5 *.hdf5 *.io4 *.vit"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        try:
            if not hdf5_session.is_hdf5_session(path):
                custom_dialogs.showerror(
                    self.root,
                    "Not an HDF5 session",
                    "The selected file does not look like a supported HDF5 imaging session.",
                )
                return
            meta = hdf5_session.read_session_metadata(path)
        except ImportError as exc:
            custom_dialogs.showerror(self.root, "Missing dependency", str(exc))
            return
        except Exception as exc:
            custom_dialogs.showerror(self.root, "HDF5 load failed", str(exc))
            return

        self._clear_rgb_channels_only()
        self.rgb_hdf5_session_path = path
        self.rgb_hdf5_session_meta = meta
        basename = os.path.basename(path)
        self.rgb_hdf5_session_label.config(text=f"HDF5: {basename}")
        self._apply_rgb_hdf5_session_metadata(meta)

        try:
            from scipy.interpolate import griddata  # noqa: F401
        except ImportError:
            custom_dialogs.showwarning(
                self.root,
                "Optional dependency",
                "Install scipy for gap interpolation between laser spots:\n\npip install scipy",
            )

    def _pick_rgb_hdf5_element(self, channel):
        """Prompt for an element from the active RGB HDF5 session."""
        meta = self.rgb_hdf5_session_meta
        if not meta:
            return None
        unit = self.rgb_hdf5_unit.get().strip()
        elements = self._hdf5_elements_for_unit(meta, unit)
        if not elements:
            custom_dialogs.showwarning(
                self.root,
                "No elements",
                f"No {unit} channels found in this HDF5 session.",
            )
            return None

        dialog = tk.Toplevel(self.root)
        dialog.title(f"{channel} channel element")
        dialog.transient(self.root)
        dialog.grab_set()
        choice = {"value": None}

        frame = ttk.Frame(dialog, padding=12)
        frame.pack()
        color_names = {'R': 'Red', 'G': 'Green', 'B': 'Blue'}
        ttk.Label(
            frame,
            text=f"Choose element for {color_names.get(channel, channel)} ({unit}):",
        ).pack(anchor='w', pady=(0, 6))
        var = tk.StringVar(value=elements[0])
        combo = ttk.Combobox(frame, textvariable=var, values=elements, state="readonly", width=18)
        combo.pack(pady=(0, 10))

        btn_row = ttk.Frame(frame)
        btn_row.pack()

        def accept():
            choice["value"] = var.get().strip()
            dialog.destroy()

        def cancel():
            dialog.destroy()

        ttk.Button(btn_row, text="Load", command=accept, width=8).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btn_row, text="Cancel", command=cancel, width=8).pack(side=tk.LEFT)
        dialog.bind("<Return>", lambda _e: accept())
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        combo.focus_set()
        self.root.wait_window(dialog)
        return choice["value"] or None

    def _apply_rgb_channel_loaded(self, channel, mat, sample, element, unit_type=None):
        """Populate one RGB channel after matrix or HDF5 load."""
        self.rgb_data[channel] = mat
        self.rgb_labels[channel]['elem'].config(text=element)
        if unit_type:
            self.file_root_label.config(text=f"Dataset: {sample} ({unit_type})")
        else:
            self.file_root_label.config(text=f"Dataset: {sample}")
        max_val = float(np.nanmax(mat))
        if np.isfinite(max_val):
            self.rgb_sliders[channel]['max'].config(from_=max_val, to=0)
            self.rgb_slider_max_var[channel].set(max_val)
            self.rgb_labels[channel]['slider_value'].config(text=str(int(round(max_val))))
            if channel in self.rgb_max_limits:
                self.rgb_max_limits[channel].set(round(max_val))
            self.update_rgb_max_value_display(channel)

    def _load_rgb_hdf5_channel(self, channel, element):
        sample = self.rgb_hdf5_sample.get().strip()
        unit = self.rgb_hdf5_unit.get().strip()
        if not sample or not unit:
            custom_dialogs.showwarning(self.root, "Incomplete selection", "Choose sample and units first.")
            return False

        meta = self.rgb_hdf5_session_meta
        if meta.imaging_model == hdf5_session.ImagingModel.FROM_SELECTIONS:
            custom_dialogs.showerror(
                self.root,
                "Not supported yet",
                "FromSelections raster reconstruction is not implemented yet.",
            )
            return False

        try:
            mat = hdf5_session.reconstruct_raster(
                self.rgb_hdf5_session_path,
                sample,
                element,
                unit=unit,
            )
        except NotImplementedError as exc:
            custom_dialogs.showerror(self.root, "Not supported yet", str(exc))
            return False
        except Exception as exc:
            custom_dialogs.showerror(self.root, "HDF5 load failed", str(exc))
            return False

        self._apply_hdf5_pixel_size(self.rgb_hdf5_pixel_sizes_xy, sample, self.rgb_pixel_size)
        self._clear_cells_per_pixel(rgb=True, from_hdf5=True)

        self._apply_rgb_channel_loaded(channel, mat, sample, element, unit_type=unit)
        custom_dialogs.showinfo(
            self.root,
            "Loaded",
            f"{channel} channel: {element} ({unit}) — shape {mat.shape}",
        )
        self.view_rgb_overlay()
        return True

    def set_rgb_max_slider_limit(self, channel):
        try:
            val = float(self.rgb_max_limits[channel].get())
            if val > 0:
                self.rgb_sliders[channel]['max'].config(from_=val, to=0)
                if self.rgb_slider_max_var[channel].get() > val:
                    self.rgb_slider_max_var[channel].set(val)
                self.rgb_labels[channel]['slider_value'].config(text=str(int(round(self.rgb_slider_max_var[channel].get()))))
                self.rgb_max_limits[channel].set(val)
                self.update_rgb_max_value_display(channel)
                self.view_rgb_overlay()
            else:
                self.rgb_max_limits[channel].set(self.rgb_sliders[channel]['max'].cget('from'))
        except Exception:
            self.rgb_max_limits[channel].set(self.rgb_sliders[channel]['max'].cget('from'))

    def draw_gradient(self, canvas, color):
        # Accepts either a color name ('red', 'green', 'blue') or a hex color
        canvas.delete("all")
        # If color is a hex string, interpolate from black to that color
        if isinstance(color, str) and color.startswith('#') and len(color) == 7:
            # Get RGB values
            r = int(color[1:3], 16)
            g = int(color[3:5], 16)
            b = int(color[5:7], 16)
            for i in range(256):
                frac = i / 255.0
                rr = int(r * frac)
                gg = int(g * frac)
                bb = int(b * frac)
                c = f'#{rr:02x}{gg:02x}{bb:02x}'
                canvas.create_line(i, 0, i, 10, fill=c)
        else:
            # Fallback to old behavior for 'red', 'green', 'blue'
            for i in range(256):
                c = {'red': f'#{i:02x}0000', 'green': f'#00{i:02x}00', 'blue': f'#0000{i:02x}'}[color]
                canvas.create_line(i, 0, i, 10, fill=c)

    def draw_gradient_vertical(self, canvas, color, width=12, height=100):
        """Draw vertical gradient: bright at top, black at bottom."""
        canvas.delete("all")
        w = max(1, width)
        h = max(1, height)
        if isinstance(color, str) and color.startswith('#') and len(color) == 7:
            r = int(color[1:3], 16)
            g = int(color[3:5], 16)
            b = int(color[5:7], 16)
            for i in range(h):
                frac = 1.0 - (i / max(1, h - 1))
                rr = int(r * frac)
                gg = int(g * frac)
                bb = int(b * frac)
                c = f'#{rr:02x}{gg:02x}{bb:02x}'
                canvas.create_line(0, i, w, i, fill=c)
        else:
            for i in range(h):
                frac = 1.0 - (i / max(1, h - 1))
                ii = int(255 * frac)
                c = {'red': f'#{ii:02x}0000', 'green': f'#00{ii:02x}00', 'blue': f'#0000{ii:02x}'}[color]
                canvas.create_line(0, i, w, i, fill=c)

    def _set_hdf5_selectors_enabled(self, enabled):
        state = "readonly" if enabled else "disabled"
        for combo in (self.hdf5_sample_combo, self.hdf5_unit_combo, self.hdf5_element_combo):
            combo.config(state=state)

    def _hdf5_selection_key(self):
        if not self.hdf5_session_path:
            return None
        sample = self.hdf5_sample.get().strip()
        element = self.hdf5_element.get().strip()
        unit = self.hdf5_unit.get().strip()
        if not sample or not element or not unit:
            return None
        return (sample, unit, element)

    def _hdf5_needs_load(self):
        if not self.hdf5_session_path:
            return False
        key = self._hdf5_selection_key()
        if not key:
            return False
        return key != self.hdf5_loaded_key

    def _clear_hdf5_session(self):
        self.hdf5_session_path = None
        self.hdf5_session_meta = None
        self.hdf5_pixel_sizes_xy = {}
        self.hdf5_loaded_key = None
        self.hdf5_sample.set("")
        self.hdf5_unit.set("ppm")
        self.hdf5_element.set("")
        if hasattr(self, "hdf5_session_label"):
            self.hdf5_session_label.config(text="")
            self.hdf5_session_label.grid_remove()
        if hasattr(self, "hdf5_sample_combo"):
            self.hdf5_sample_combo["values"] = []
            self.hdf5_unit_combo["values"] = []
            self.hdf5_element_combo["values"] = []
            self._set_hdf5_selectors_enabled(False)

    def _hdf5_units_available(self, meta):
        units = []
        if meta.ppm_channels:
            units.append("ppm")
        if meta.cps_channels:
            units.append("CPS")
        return units

    def _hdf5_elements_for_unit(self, meta, unit):
        if unit == "ppm":
            channels = meta.ppm_channels
        elif unit == "CPS":
            channels = meta.cps_channels
        else:
            channels = []
        return sorted(channels, key=self._elem_sort_key)

    def _update_hdf5_element_dropdown(self):
        meta = self.hdf5_session_meta
        if not meta:
            self.hdf5_element_combo["values"] = []
            self.hdf5_element.set("")
            return
        elements = self._hdf5_elements_for_unit(meta, self.hdf5_unit.get())
        self.hdf5_element_combo["values"] = elements
        if elements:
            current = self.hdf5_element.get()
            if current not in elements:
                self.hdf5_element.set(elements[0])
        else:
            self.hdf5_element.set("")

    def _on_hdf5_unit_changed(self):
        self._update_hdf5_element_dropdown()

    def _on_hdf5_sample_changed(self):
        sample = self.hdf5_sample.get().strip()
        self._apply_hdf5_pixel_size(self.hdf5_pixel_sizes_xy, sample, self.pixel_size)
        self._clear_cells_per_pixel(from_hdf5=True)

    def _apply_hdf5_session_metadata(self, meta):
        samples = sorted([s.name for s in meta.samples], key=self._natural_sort_key)
        self.hdf5_sample_combo["values"] = samples
        if samples:
            default_sample = meta.active_group if meta.active_group in samples else samples[0]
            self.hdf5_sample.set(default_sample)
        else:
            self.hdf5_sample.set("")

        units = self._hdf5_units_available(meta)
        self.hdf5_unit_combo["values"] = units
        if units:
            self.hdf5_unit.set(units[0])
        else:
            self.hdf5_unit.set("")

        self.hdf5_pixel_sizes_xy = self._populate_hdf5_pixel_sizes_xy(meta)

        self._update_hdf5_element_dropdown()
        self._set_hdf5_selectors_enabled(bool(samples and units))
        self.hdf5_loaded_key = None

        default_sample = self.hdf5_sample.get().strip()
        self._apply_hdf5_pixel_size(self.hdf5_pixel_sizes_xy, default_sample, self.pixel_size)
        self._clear_cells_per_pixel(from_hdf5=True)

        if meta.imaging_model == hdf5_session.ImagingModel.FROM_SELECTIONS:
            custom_dialogs.showwarning(
                self.root,
                "FromSelections session",
                "This session uses the FromSelections imaging model. "
                "Raster reconstruction is not supported yet; only CellSpace sessions can be loaded.",
            )

    def import_hdf5_session(self):
        initial = self.hdf5_session_path or "."
        if initial and os.path.isfile(initial):
            initial = os.path.dirname(initial)
        path = filedialog.askopenfilename(
            initialdir=initial,
            title="Import HDF5 session",
            filetypes=[
                ("HDF5 session", "*.h5 *.hdf5 *.io4 *.vit"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        try:
            if not hdf5_session.is_hdf5_session(path):
                custom_dialogs.showerror(
                    self.root,
                    "Not an HDF5 session",
                    "The selected file does not look like a supported HDF5 imaging session.",
                )
                return
            meta = hdf5_session.read_session_metadata(path)
        except ImportError as exc:
            custom_dialogs.showerror(self.root, "Missing dependency", str(exc))
            return
        except Exception as exc:
            custom_dialogs.showerror(self.root, "HDF5 import failed", str(exc))
            return

        self.single_matrix = None
        self.single_file_name = None
        self.single_file_path = None
        self.single_units = None
        self._reset_lod_state()

        self.hdf5_session_path = path
        self.hdf5_session_meta = meta
        basename = os.path.basename(path)
        self.hdf5_session_label.config(text=f"HDF5: {basename}")
        self.hdf5_session_label.grid()
        self._apply_hdf5_session_metadata(meta)

        try:
            from scipy.interpolate import griddata  # noqa: F401
        except ImportError:
            custom_dialogs.showwarning(
                self.root,
                "Optional dependency",
                "Install scipy for gap interpolation between laser spots:\n\npip install scipy",
            )

        if hasattr(self, "single_file_label") and self.single_file_label is not None:
            self.single_file_label.config(text="None")

    def _load_hdf5_map(self):
        """Reconstruct the HDF5 raster for the current sample/element selection."""
        if not self.hdf5_session_path or not self.hdf5_session_meta:
            custom_dialogs.showwarning(self.root, "No session", "Import an HDF5 session first.")
            return False

        sample = self.hdf5_sample.get().strip()
        element = self.hdf5_element.get().strip()
        unit = self.hdf5_unit.get().strip()
        if not sample or not element or not unit:
            custom_dialogs.showwarning(self.root, "Incomplete selection", "Choose sample, units, and element.")
            return False

        meta = self.hdf5_session_meta
        if meta.imaging_model == hdf5_session.ImagingModel.FROM_SELECTIONS:
            custom_dialogs.showerror(
                self.root,
                "Not supported yet",
                "FromSelections raster reconstruction is not implemented yet.",
            )
            return False

        try:
            mat = hdf5_session.reconstruct_raster(
                self.hdf5_session_path,
                sample,
                element,
                unit=unit,
            )
        except NotImplementedError as exc:
            custom_dialogs.showerror(self.root, "Not supported yet", str(exc))
            return False
        except Exception as exc:
            custom_dialogs.showerror(self.root, "HDF5 load failed", str(exc))
            return False

        self._discard_zoom_view()
        self.single_matrix = mat
        self.single_units = unit
        self.single_file_path = None
        self.single_file_name = f"{sample} {element}_{unit}"
        self.hdf5_loaded_key = self._hdf5_selection_key()

        min_val = float(np.nanmin(mat))
        max_val = float(np.nanmax(mat))
        self.single_min.set(min_val)
        self.single_max.set(max_val)
        self.min_slider.config(from_=min_val, to=max_val)
        self.max_slider.config(from_=min_val, to=max_val)
        self.min_slider.set(min_val)
        self.max_slider.set(max_val)
        self.min_val_label.config(text=f"{min_val:.2f}")
        self.max_val_label.config(text=f"{max_val:.2f}")
        self.max_slider_limit.set(round(max_val))

        self._apply_hdf5_pixel_size(self.hdf5_pixel_sizes_xy, sample, self.pixel_size)
        self._clear_cells_per_pixel(from_hdf5=True)

        self._reset_lod_state()
        if hasattr(self, "single_file_label") and self.single_file_label is not None:
            self.single_file_label.config(
                text=f"{sample} · {element} ({unit})"
            )
        self._load_saved_crops()
        self.load_polygons_for_file()
        return True

    def load_single_file(self):
        path = filedialog.askopenfilename(filetypes=[("Excel files", "*.xlsx"), ("CSV files", "*.csv")])
        if not path:
            return
        self._clear_hdf5_session()
        try:
            mat = self._load_matrix_file(path)
            self._discard_zoom_view()
            self._remember_cells_per_pixel(mat)
            self.single_matrix = mat
            # Update min/max values and sliders
            min_val = np.nanmin(mat)
            max_val = np.nanmax(mat)
            self.single_min.set(min_val)
            self.single_max.set(max_val)
            self.min_slider.config(from_=min_val, to=max_val)
            self.max_slider.config(from_=min_val, to=max_val)
            self.min_slider.set(min_val)
            self.max_slider.set(max_val)
            self.min_val_label.config(text=f"{min_val:.2f}")
            self.max_val_label.config(text=f"{max_val:.2f}")
            # Set the max_slider_limit variable and entry to the default max (rounded to integer)
            self.max_slider_limit.set(round(max_val))
            # Update loaded file label
            self.single_file_name = os.path.basename(path)
            self.single_file_path = path  # Store full path for polygon persistence
            parsed = self.parse_matrix_filename(path)
            self.single_units = parsed[2] if parsed else None
            self.update_file_label()
            self._reset_lod_state()

            # Load polygons and shared crop rectangles for this sample
            self._load_saved_crops()
            self.load_polygons_for_file()
            
            self.view_single_map()
        except Exception as e:
            custom_dialogs.showerror(self.root, "Error", f"Failed to load matrix file:\n{e}")
            self.single_file_label.config(text="None")
            self.single_file_name = None
            self.single_file_path = None
            self.single_units = None
            self._clear_cells_per_pixel()
            self._reset_lod_state()

    def view_single_map(self, update_layout=True):
        just_loaded_hdf5 = False
        if self.hdf5_session_path and self._hdf5_needs_load():
            if not self._load_hdf5_map():
                return
            just_loaded_hdf5 = True
        if self.single_matrix is None:
            return
        source_mat = self.single_matrix
        if self.lod_apply_preview.get() and self.lod_filtered_matrix is not None:
            source_mat = self.lod_filtered_matrix
        mat = np.array(source_mat, dtype=float)
        from_hdf5 = bool(self.hdf5_session_path)
        has_nan = np.any(np.isnan(mat))
        if from_hdf5 and has_nan:
            display_mat = np.ma.masked_where(np.isnan(mat), mat)
        else:
            mat[np.isnan(mat)] = 0
            display_mat = mat
        H, W = display_mat.shape[0], display_mat.shape[1]
        # Update min/max values from sliders in case they changed
        vmin = self.single_min.get()
        vmax = self.single_max.get()
        self.single_ax.clear()
        # Typed pixel size is one measurement. Copied squares are drawn at that size / cells per pixel.
        pixel_size_um = self._effective_pixel_size_um()
        cmap = plt.get_cmap(self.single_colormap.get())
        if isinstance(display_mat, np.ma.MaskedArray):
            cmap = cmap.copy()
            norm = Normalize(vmin=vmin, vmax=vmax)
            bg_color = cmap(norm(vmin))
            cmap.set_bad(color=bg_color)
            self.single_ax.set_facecolor(bg_color)
        if pixel_size_um > 0:
            extent = [0, W * pixel_size_um, 0, H * pixel_size_um]
            im = self.single_ax.imshow(display_mat, cmap=cmap, vmin=vmin, vmax=vmax,
                                       aspect='equal', extent=extent)
            self._single_extent_um = (pixel_size_um, H, W)
        else:
            im = self.single_ax.imshow(display_mat, cmap=cmap, vmin=vmin, vmax=vmax, aspect='auto')
            self._single_extent_um = None
        self.single_ax.set_aspect('equal' if pixel_size_um > 0 else 'auto')
        self.single_ax.axis('off')
        
        # Handle colorbar creation/removal
        colorbar_needed = self.show_colorbar.get()
        colorbar_exists = hasattr(self, '_single_colorbar') and self._single_colorbar is not None
        
        if colorbar_exists and not colorbar_needed:
            # Remove colorbar if it exists but shouldn't
            try:
                self._single_colorbar.remove()
            except Exception:
                pass
            self._single_colorbar = None
            # Layout needs to be updated when colorbar is removed
            update_layout = True
        elif not colorbar_exists and colorbar_needed:
            # Create colorbar if it doesn't exist but should
            cbar_label = self._colorbar_label()
            self._single_colorbar = self.single_figure.colorbar(im, ax=self.single_ax, fraction=0.046, pad=0.04, shrink=0.4, label=cbar_label)
            self._single_colorbar.set_label(cbar_label, fontfamily='Arial', fontsize=14)
            # Set tick labels to use Arial font
            self._single_colorbar.ax.tick_params(labelsize=12)
            for label in self._single_colorbar.ax.get_yticklabels():
                label.set_fontfamily('Arial')
            # Layout needs to be updated when colorbar is created
            update_layout = True
        elif colorbar_exists and colorbar_needed:
            # Update existing colorbar without recreating it
            self._single_colorbar.update_normal(im)
            # Ensure fonts are updated
            try:
                self._single_colorbar.set_label(self._colorbar_label(), fontfamily='Arial', fontsize=14)
                self._single_colorbar.ax.tick_params(labelsize=12)
                for label in self._single_colorbar.ax.get_yticklabels():
                    label.set_fontfamily('Arial')
            except Exception:
                pass
        
        if self.show_scalebar.get():
            scale_um = self.scale_length.get()
            ext = getattr(self, '_single_extent_um', None)
            bar_color = 'white'
            # Use axes coords so bar stays at bottom-left corner regardless of extent
            x0_ax, y0_ax = 0.02, 0.02
            if ext is not None:
                dx, _H, W = ext
                bar_frac = scale_um / (W * dx) if W * dx > 0 else 0.05
            else:
                ps = pixel_size_um
                bar_px = (scale_um / ps) if ps and ps > 0 else scale_um
                bar_frac = bar_px / W if W > 0 else 0.05
            bar_frac = min(bar_frac, 0.4)
            self.single_ax.plot([x0_ax, x0_ax + bar_frac], [y0_ax, y0_ax], color=bar_color, lw=3, transform=self.single_ax.transAxes)
            self.single_ax.text(0.02, 0.05, f"{int(scale_um)} µm", color=bar_color, fontsize=10, ha='left', va='top',
                               transform=self.single_ax.transAxes, fontfamily='Arial', clip_on=False)
        
        # Recalculate statistics for all existing polygons with the current element data
        self.recalculate_all_polygon_statistics()
        
        # Draw polygon overlays
        self.draw_polygon_overlays()
        self._draw_crop_highlight()
        
        if update_layout and not just_loaded_hdf5:
            self.single_figure.tight_layout()
        self.single_canvas.draw()
    
    def draw_polygon_overlays(self):
        """Draw all polygon selections on the map."""
        # Clear existing polygon patches
        for patch in self.polygon_patches:
            try:
                patch.remove()
            except:
                pass
        self.polygon_patches = []
        ext = getattr(self, '_single_extent_um', None)

        def to_axes(vx, vy):
            if ext:
                dx, H, W = ext
                return (vx * dx, (H - vy) * dx)
            return (vx, vy)

        # White dotted outline of finite-data / scan extent (only while LOD region selection is active)
        if getattr(self, "lod_show_scan_boundary", False) and getattr(self, "lod_bg_active", False):
            bbox = self._lod_finite_data_bbox()
            if bbox is not None:
                c0, c1, r0, r1 = bbox
                corners = [(c0, r0), (c1, r0), (c1, r1), (c0, r1), (c0, r0)]
                pts = [to_axes(v[0], v[1]) for v in corners]
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                self.single_ax.plot(
                    xs,
                    ys,
                    color="white",
                    linestyle=":",
                    linewidth=1.4,
                    dash_capstyle="round",
                    zorder=5,
                )

        for poly_data in self.polygon_data:
            vertices = poly_data['vertices']
            vert_axes = [to_axes(v[0], v[1]) for v in vertices]
            source = poly_data.get('source', 'manual')
            color = poly_data['color']

            # Determine line/fill color
            if isinstance(color, np.ndarray):
                if len(color) >= 3:
                    color_tuple = tuple(color[:3])
                else:
                    color_tuple = tuple(color)
            else:
                color_tuple = color

            if source in ('magic_wand', 'specimen_selector'):
                # High-contrast dashed outline: white on dark, black on light background
                try:
                    import matplotlib
                    cmap = matplotlib.colormaps.get_cmap(self.single_colormap.get())
                    bg = cmap(0.0)
                    brightness = float(np.mean(bg[:3]))
                except Exception:
                    brightness = 0.0
                line_color = 'white' if brightness < 0.5 else 'black'
                polygon = Polygon(
                    vert_axes,
                    closed=True,
                    fill=False,
                    edgecolor=line_color,
                    linewidth=1,
                    linestyle='--',
                )
            else:
                # Existing behavior: semi-transparent filled polygon
                polygon = Polygon(
                    vert_axes,
                    closed=True,
                    facecolor=color_tuple,
                    edgecolor=color_tuple,
                    alpha=0.3,
                    linewidth=2,
                )

            self.single_ax.add_patch(polygon)
            self.polygon_patches.append(polygon)

            # Specimen voids: inner boundaries (stats already exclude these via specimen_mask)
            draw_holes = False
            try:
                draw_holes = bool(getattr(self, "magic_wand_draw_holes", None).get())
            except Exception:
                draw_holes = False
            if source in ('magic_wand', 'specimen_selector') and draw_holes:
                hole_loops = poly_data.get('specimen_hole_loops')
                if hole_loops is None and poly_data.get('specimen_mask') is not None:
                    hole_loops = self._specimen_hole_vertex_loops(poly_data['specimen_mask'])
                    poly_data['specimen_hole_loops'] = hole_loops
                if hole_loops:
                    try:
                        import matplotlib
                        cmap = matplotlib.colormaps.get_cmap(self.single_colormap.get())
                        bg = cmap(0.0)
                        brightness = float(np.mean(bg[:3]))
                    except Exception:
                        brightness = 0.0
                    line_color = 'white' if brightness < 0.5 else 'black'
                    for loop in hole_loops:
                        h_axes = [to_axes(v[0], v[1]) for v in loop]
                        if len(h_axes) < 3:
                            continue
                        hp = Polygon(
                            h_axes,
                            closed=True,
                            fill=False,
                            edgecolor=line_color,
                            linewidth=0.9,
                            linestyle='--',
                        )
                        self.single_ax.add_patch(hp)
                        self.polygon_patches.append(hp)

        # Draw LOD background ROI overlay — hide completed ROI when LOD preview is
        # active, but always show while the user is actively placing vertices.
        lod_preview_on = self.lod_apply_preview.get()
        show_lod_roi = bool(self.lod_bg_vertices) and (
            self.lod_bg_active or not lod_preview_on
        )
        if show_lod_roi:
            line_color, marker_edge = self._lod_overlay_colors()
            pts = [to_axes(v[0], v[1]) for v in self.lod_bg_vertices]
            x_coords = [p[0] for p in pts]
            y_coords = [p[1] for p in pts]
            if len(pts) >= 1:
                self.single_ax.plot(
                    x_coords,
                    y_coords,
                    "o",
                    color=line_color,
                    markersize=8,
                    markeredgecolor=marker_edge,
                    markeredgewidth=1,
                    linestyle="None",
                    zorder=6,
                )
            if len(pts) >= 2:
                self.single_ax.plot(
                    x_coords,
                    y_coords,
                    color=line_color,
                    linewidth=2,
                    alpha=0.75,
                    zorder=6,
                )
            if len(pts) >= 3:
                self.single_ax.plot(
                    [pts[-1][0], pts[0][0]],
                    [pts[-1][1], pts[0][1]],
                    color=line_color,
                    linewidth=2,
                    linestyle="--",
                    alpha=0.75,
                    zorder=6,
                )
        
        # Draw current polygon being drawn (if active)
        if self.polygon_active and len(self.polygon_vertices) > 0:
            pts = [to_axes(v[0], v[1]) for v in self.polygon_vertices]
            x_coords = [p[0] for p in pts]
            y_coords = [p[1] for p in pts]
            self.single_ax.plot(x_coords, y_coords, 'wo', markersize=8, markeredgecolor='black', markeredgewidth=1)
            if len(self.polygon_vertices) > 1:
                self.single_ax.plot(x_coords, y_coords, 'w-', linewidth=2, alpha=0.5)
            if len(self.polygon_vertices) >= 3:
                self.single_ax.plot([pts[-1][0], pts[0][0]], [pts[-1][1], pts[0][1]], 'w--', linewidth=2, alpha=0.5, linestyle='dashed')

    def _image_export_extension(self):
        fmt = self.export_image_format.get().strip().lower()
        return ".tiff" if fmt in ("tiff", "tif") else ".png"

    def _image_save_filetypes(self):
        return [("PNG", "*.png"), ("TIFF", "*.tiff"), ("TIFF", "*.tif")]

    def _save_figure_export(self, fig, path, **kwargs):
        """Save a matplotlib figure as PNG or TIFF (LZW), honoring path extension or export format."""
        dpi = kwargs.pop("dpi", 300)
        ext = os.path.splitext(path)[1].lower()
        use_tiff = ext in (".tiff", ".tif")
        if not ext:
            path = path + self._image_export_extension()
            use_tiff = path.lower().endswith((".tiff", ".tif"))
        if use_tiff:
            try:
                fig.savefig(path, format="tiff", dpi=dpi, pil_kwargs={"compression": "tiff_lzw"}, **kwargs)
            except TypeError:
                fig.savefig(path, format="tiff", dpi=dpi, **kwargs)
        else:
            fig.savefig(path, format="png", dpi=dpi, **kwargs)
        return path

    def save_single_image(self):
        if self.single_matrix is None:
            return
        out_path = filedialog.asksaveasfilename(
            defaultextension=self._image_export_extension(),
            filetypes=self._image_save_filetypes(),
        )
        if out_path:
            self._save_figure_export(self.single_figure, out_path, bbox_inches="tight")

    def load_rgb_file(self, channel):
        if self.rgb_hdf5_session_path and self.rgb_hdf5_session_meta:
            element = self._pick_rgb_hdf5_element(channel)
            if not element:
                return
            self._load_rgb_hdf5_channel(channel, element)
            return

        path = filedialog.askopenfilename(filetypes=[("Excel files", "*.xlsx"), ("CSV files", "*.csv")])
        if not path:
            return
        try:
            mat = self._load_matrix_file(path)
            self._remember_cells_per_pixel(mat, rgb=True)
            file_name = os.path.basename(path)

            # Parse filename to extract sample and element
            parsed = self.parse_matrix_filename(path)
            if parsed:
                sample, element, unit_type = parsed
                root_name = sample
            else:
                # Fallback to simple parsing if filename doesn't match expected format
                root_name = file_name.split()[0]
                elem = next((part for part in file_name.split() if any(e in part for e in ['ppm', 'CPS'])), 'Unknown')
                element = elem.split('_')[0] if '_' in elem else elem

            self._apply_rgb_channel_loaded(channel, mat, root_name, element)
            custom_dialogs.showinfo(self.root, "Loaded", f"{channel} channel loaded with shape {mat.shape}")
        except Exception as e:
            custom_dialogs.showerror(self.root, "Error", f"Failed to load {channel} channel:\n{e}")

    def view_rgb_overlay(self, event=None):
        if self._rgb_suppress_overlay:
            return
        def rescale(mat, vmax):
            return np.clip(mat / (vmax + 1e-6), 0, 1)
        def get_scaled_matrix(channel):
            mat = self.rgb_data[channel]
            vmax = self.rgb_slider_max_var[channel].get()
            if self.normalize_var.get():
                p99 = np.nanpercentile(mat, 99)
                vmax = min(vmax, p99)
            scaled = rescale(mat, vmax)
            scaled[np.isnan(scaled)] = 0
            return scaled
        # Determine common shape across loaded channels (auto-align to overlapping region)
        shapes = [self.rgb_data[ch].shape for ch in 'RGB' if self.rgb_data[ch] is not None]
        if not shapes:
            custom_dialogs.showwarning(self.root, "No Data", "Please load at least one channel.")
            return
        # Use minimum height/width so all channels can be overlaid without mismatch
        min_H = min(s[0] for s in shapes)
        min_W = min(s[1] for s in shapes)
        shape = (min_H, min_W)
        composite = []
        for ch in 'RGB':
            mat = self.rgb_data[ch]
            if mat is None:
                composite.append(np.zeros(shape))
            else:
                # Scale and then trim to common shape
                scaled = get_scaled_matrix(ch)
                if scaled.shape[0] != min_H or scaled.shape[1] != min_W:
                    scaled = scaled[:min_H, :min_W]
                composite.append(scaled)
        # Now, instead of stacking as RGB, use the selected color for each channel
        rgb = np.zeros((shape[0], shape[1], 3), dtype=float)
        for idx, ch in enumerate('RGB'):
            color_hex = self.rgb_colors[ch]
            r = int(color_hex[1:3], 16) / 255.0
            g = int(color_hex[3:5], 16) / 255.0
            b = int(color_hex[5:7], 16) / 255.0
            # Add the channel's scaled matrix times the color
            rgb[..., 0] += composite[idx] * r
            rgb[..., 1] += composite[idx] * g
            rgb[..., 2] += composite[idx] * b
        rgb = np.clip(rgb, 0, 1)
        rgb[np.isnan(rgb)] = 0
        black_mask = np.all(rgb == 0, axis=2)
        rgb[black_mask] = [0, 0, 0]
        self.rgb_ax.clear()
        self.rgb_ax.imshow(rgb, aspect='equal')
        self.rgb_ax.set_aspect('equal')
        self.rgb_ax.axis('off')
        # Scale bar in strip underneath image; length from image transform so it stays accurate
        self.rgb_scale_bar_ax.clear()
        self.rgb_scale_bar_ax.set_facecolor('black')
        self.rgb_scale_bar_ax.axis('off')
        if self.rgb_show_scalebar.get():
            pixel_size_um = self._rgb_cell_size_um()
            scale_bar_um = int(self.rgb_scale_length.get())
            if pixel_size_um > 0:
                scale_bar_px = max(1, int(round(scale_bar_um / pixel_size_um)))
            else:
                scale_bar_px = 1
            # Bar length in figure coords from image axes transform
            p0_display = self.rgb_ax.transData.transform((0, 0))
            p1_display = self.rgb_ax.transData.transform((scale_bar_px, 0))
            p0_fig = self.rgb_figure.transFigure.inverted().transform(p0_display)
            p1_fig = self.rgb_figure.transFigure.inverted().transform(p1_display)
            bar_length_fig = p1_fig[0] - p0_fig[0]
            pos = self.rgb_scale_bar_ax.get_position()
            x_center_fig = pos.x0 + pos.width * 0.5
            # Bar and label in strip: bar at 68% up, label at 22% (fixed gap, not too close or far)
            y_bar_axes = 0.68
            y_label_axes = 0.22
            y_fig = pos.y0 + pos.height * y_bar_axes
            x_start_fig = x_center_fig - bar_length_fig * 0.5
            x_end_fig = x_center_fig + bar_length_fig * 0.5
            self.rgb_scale_bar_ax.hlines(y_fig, x_start_fig, x_end_fig, transform=self.rgb_figure.transFigure,
                                        colors='white', linewidth=3)
            self.rgb_scale_bar_ax.text(0.5, y_label_axes, f"{scale_bar_um} µm", transform=self.rgb_scale_bar_ax.transAxes,
                                      color='white', fontsize=9, ha='center', va='top', fontfamily='Arial')
        self.rgb_figure.tight_layout()
        self.rgb_figure.subplots_adjust(bottom=0.02)
        self.rgb_canvas.draw()
        # Draw responsive colorbar
        self.draw_rgb_colorbar()

        # If we were zoomed, reapply zoom to the new RGB image so view is consistent with crop bounds
        if self.rgb_is_zoomed and self.rgb_crop_bounds is not None:
            self._apply_rgb_crop_to_axes()

    def draw_rgb_colorbar(self):
        # Determine which channels are loaded
        loaded = [ch for ch in 'RGB' if self.rgb_data[ch] is not None]
        colors = [self.rgb_colors[ch] for ch in loaded]
        labels = []
        display_vals = []
        for ch in loaded:
            label = (self.rgb_labels[ch]['elem'].cget("text") or "").strip()
            labels.append(label if label else ch)
            # Current slider position (display max), formatted as integer
            val = int(round(self.rgb_slider_max_var[ch].get()))
            display_vals.append(val)
        self.rgb_colorbar_ax.clear()
        self.rgb_colorbar_ax.axis('off')
        if len(loaded) == 3:
            # Equilateral triangle vertices (240x120 canvas: apex top, base bottom)
            # height=100, base half-width = 100/√3 ≈ 58
            v0 = np.array([120.0, 10.0])   # apex (top center)
            v1 = np.array([178.0, 110.0])  # bottom right
            v2 = np.array([62.0, 110.0])   # bottom left
            # Draw triangle with barycentric interpolation
            triangle = np.zeros((120, 240, 3), dtype=float)
            rgb_vals = []
            for c in colors:
                r = int(c[1:3], 16) / 255.0
                g = int(c[3:5], 16) / 255.0
                b = int(c[5:7], 16) / 255.0
                rgb_vals.append([r, g, b])
            for y in range(120):
                for x in range(240):
                    p = np.array([x, y])
                    denom = ((v1[1] - v2[1])*(v0[0] - v2[0]) + (v2[0] - v1[0])*(v0[1] - v2[1]))
                    if denom == 0:
                        continue
                    l1 = ((v1[1] - v2[1])*(p[0] - v2[0]) + (v2[0] - v1[0])*(p[1] - v2[1])) / denom
                    l2 = ((v2[1] - v0[1])*(p[0] - v2[0]) + (v0[0] - v2[0])*(p[1] - v2[1])) / denom
                    l3 = 1 - l1 - l2
                    if (l1 >= 0) and (l2 >= 0) and (l3 >= 0):
                        # Additive mixing (matches overlay): scale so center = white when all three present
                        l1_add = min(1.0, 3 * l1)
                        l2_add = min(1.0, 3 * l2)
                        l3_add = min(1.0, 3 * l3)
                        color = l1_add * np.array(rgb_vals[0]) + l2_add * np.array(rgb_vals[1]) + l3_add * np.array(rgb_vals[2])
                        triangle[y, x, :] = np.clip(color, 0, 1)
            self.rgb_colorbar_ax.imshow(triangle, origin='upper', extent=[0, 1, 0, 0.5], aspect='equal')
            self.rgb_colorbar_ax.plot([v0[0]/240, v1[0]/240], [0.5 - v0[1]/120*0.5, 0.5 - v1[1]/120*0.5], color='k', lw=1)
            self.rgb_colorbar_ax.plot([v1[0]/240, v2[0]/240], [0.5 - v1[1]/120*0.5, 0.5 - v2[1]/120*0.5], color='k', lw=1)
            self.rgb_colorbar_ax.plot([v2[0]/240, v0[0]/240], [0.5 - v2[1]/120*0.5, 0.5 - v0[1]/120*0.5], color='k', lw=1)
            # Labels along outward normals: format "Channel: value"
            def px_to_data(v):
                return (v[0]/240, 0.5 - v[1]/120*0.5)
            v0d, v1d, v2d = px_to_data(v0), px_to_data(v1), px_to_data(v2)
            cend = ((v0d[0]+v1d[0]+v2d[0])/3, (v0d[1]+v1d[1]+v2d[1])/3)
            offset = 0.08
            for i, (vd, lbl, val) in enumerate(zip([v0d, v1d, v2d], labels, display_vals)):
                out = (vd[0] - cend[0], vd[1] - cend[1])
                n = np.hypot(out[0], out[1])
                if n > 0:
                    out = (out[0]/n, out[1]/n)
                    lx, ly = vd[0] + offset*out[0], vd[1] + offset*out[1]
                else:
                    out = (0, 1)
                    lx, ly = vd[0], vd[1] + offset
                txt = f"{lbl}: {val}"
                ha = 'center' if abs(out[0]) < 0.1 else ('left' if out[0] > 0 else 'right')
                va = 'bottom' if out[1] >= 0 else 'top'
                self.rgb_colorbar_ax.text(lx, ly, txt, color=colors[i], fontsize=10, ha=ha, va=va, fontweight='bold', fontfamily='Arial')
            self.rgb_colorbar_ax.set_aspect('equal')
            self.rgb_colorbar_ax.set_xlim(-0.1, 1.1)
            self.rgb_colorbar_ax.set_ylim(-0.1, 0.6)
        elif len(loaded) == 2:
            # Draw a horizontal gradient bar (rectangle: wider than tall, not square)
            width = 240
            height = 40
            grad = np.zeros((height, width, 3), dtype=float)
            rgb0 = np.array([int(colors[0][1:3], 16)/255.0, int(colors[0][3:5], 16)/255.0, int(colors[0][5:7], 16)/255.0])
            rgb1 = np.array([int(colors[1][1:3], 16)/255.0, int(colors[1][3:5], 16)/255.0, int(colors[1][5:7], 16)/255.0])
            for x in range(width):
                frac = x / (width-1)
                # Additive mixing (matches overlay): center = both at full intensity
                if frac <= 0.5:
                    ch0, ch1 = 1.0, 2 * frac
                else:
                    ch0, ch1 = 2 * (1 - frac), 1.0
                color = ch0 * rgb0 + ch1 * rgb1
                grad[:, x, :] = np.clip(color, 0, 1)
            # Extent: 1 unit wide, 0.25 tall so bar is rectangle (4:1) when aspect is equal
            self.rgb_colorbar_ax.imshow(grad, origin='upper', extent=[0, 1, 0, 0.25], aspect='equal')
            # Draw bar outline
            self.rgb_colorbar_ax.plot([0, 1], [0, 0], color='k', lw=1)
            self.rgb_colorbar_ax.plot([0, 1], [0.25, 0.25], color='k', lw=1)
            self.rgb_colorbar_ax.plot([0, 0], [0, 0.25], color='k', lw=1)
            self.rgb_colorbar_ax.plot([1, 1], [0, 0.25], color='k', lw=1)
            self.rgb_colorbar_ax.set_aspect('equal')
            self.rgb_colorbar_ax.set_xlim(-0.25, 1.25)
            self.rgb_colorbar_ax.set_ylim(-0.05, 0.45)
            self.rgb_colorbar_ax.text(-0.15, 0.38, f"{labels[0]}: {display_vals[0]}", color=colors[0], fontsize=10, ha='left', va='bottom', fontweight='bold', fontfamily='Arial')
            self.rgb_colorbar_ax.text(1.15, 0.38, f"{labels[1]}: {display_vals[1]}", color=colors[1], fontsize=10, ha='right', va='bottom', fontweight='bold', fontfamily='Arial')
        elif len(loaded) == 1:
            # Draw a single color bar
            width = 240
            height = 30
            grad = np.zeros((height, width, 3), dtype=float)
            rgb0 = [int(colors[0][1:3], 16)/255.0, int(colors[0][3:5], 16)/255.0, int(colors[0][5:7], 16)/255.0]
            for x in range(width):
                frac = x / (width-1)
                color = frac*np.array(rgb0)
                grad[:, x, :] = color
            self.rgb_colorbar_ax.imshow(grad, origin='upper', extent=[0, 1, 0, 1])
            self.rgb_colorbar_ax.plot([0, 1], [0, 0], color='k', lw=1)
            self.rgb_colorbar_ax.plot([0, 1], [1, 1], color='k', lw=1)
            self.rgb_colorbar_ax.plot([0, 0], [0, 1], color='k', lw=1)
            self.rgb_colorbar_ax.plot([1, 1], [0, 1], color='k', lw=1)
            self.rgb_colorbar_ax.text(1, 1.05, f"{labels[0]}: {display_vals[0]}", color=colors[0], fontsize=10, ha='right', va='bottom', fontweight='bold', fontfamily='Arial')
            self.rgb_colorbar_ax.set_xlim(0, 1)
            self.rgb_colorbar_ax.set_ylim(0, 1)
        else:
            # No channels loaded, clear
            self.rgb_colorbar_ax.set_xlim(0, 1)
            self.rgb_colorbar_ax.set_ylim(0, 1)
        self.rgb_colorbar_figure.tight_layout()
        self.rgb_colorbar_canvas.draw()

    # --- RGB Zoom/Crop Functionality ---
    def toggle_rgb_zoom_mode(self):
        """Toggle zoom selection mode on/off for the RGB overlay."""
        if all(self.rgb_data[c] is None for c in 'RGB'):
            custom_dialogs.showwarning(self.root, "No Data", "Please load at least one RGB channel first.")
            return

        if not self.rgb_zoom_active:
            # Activate zoom mode
            self.rgb_zoom_active = True
            self.rgb_zoom_button.config(text="Cancel selection (RGB)", style="Red.TButton")

            # Create rectangle selector on RGB axes
            self.rgb_rectangle_selector = RectangleSelector(
                self.rgb_ax,
                self.on_rgb_select,
                useblit=True,
                button=[1],
                minspanx=5,
                minspany=5,
                spancoords='pixels',
                interactive=False,
                props=dict(facecolor='none', edgecolor='white', linewidth=1, linestyle='--'),
            )
        else:
            # Deactivate zoom mode
            self.deactivate_rgb_zoom_mode()

    def deactivate_rgb_zoom_mode(self):
        """Deactivate RGB zoom selection mode."""
        self.rgb_zoom_active = False
        self.rgb_zoom_button.config(text="Select region (RGB)", style="TButton")

        if self.rgb_rectangle_selector is not None:
            self.rgb_rectangle_selector.set_active(False)
            self.rgb_rectangle_selector = None

        # Redraw overlay to remove selection rectangle (keep current zoom state)
        self.view_rgb_overlay()

    def on_rgb_select(self, eclick, erelease):
        """Callback when a rectangle selection is made on the RGB overlay."""
        if not self.rgb_zoom_active:
            return
        if (
            eclick.xdata is None
            or eclick.ydata is None
            or erelease.xdata is None
            or erelease.ydata is None
        ):
            custom_dialogs.showwarning(self.root, "Invalid Selection", "Please complete the selection inside the image.")
            return

        # Use default imshow coordinates: data coords are -0.5..cols-0.5 and -0.5..rows-0.5
        # Convert to pixel indices and clamp to valid range based on any loaded channel
        shape = None
        for ch in 'RGB':
            if self.rgb_data[ch] is not None:
                shape = self.rgb_data[ch].shape
                break
        if shape is None:
            return
        H, W = shape[0], shape[1]

        x1 = int(round(eclick.xdata + 0.5))
        x2 = int(round(erelease.xdata + 0.5))
        y1 = int(round(eclick.ydata + 0.5))
        y2 = int(round(erelease.ydata + 0.5))
        x1, x2 = min(x1, x2), max(x1, x2)
        y1, y2 = min(y1, y2), max(y1, y2)
        x1 = max(0, min(x1, W - 1))
        x2 = max(0, min(x2, W))
        if x1 >= x2:
            x2 = min(x1 + 1, W)
        y1 = max(0, min(y1, H - 1))
        y2 = max(0, min(y2, H))
        if y1 >= y2:
            y2 = min(y1 + 1, H)

        if x1 < 0 or y1 < 0 or x2 > W or y2 > H or x1 >= x2 or y1 >= y2:
            custom_dialogs.showerror(self.root, "Invalid Selection", "Selection is out of bounds. Please try again.")
            return

        if x2 - x1 < 5 or y2 - y1 < 5:
            custom_dialogs.showwarning(self.root, "Selection Too Small", "Please select a larger region.")
            return

        self.rgb_crop_bounds = (x1, x2, y1, y2)

        # Deactivate zoom mode and apply crop to RGB view
        self.deactivate_rgb_zoom_mode()
        self.rgb_is_zoomed = True
        self._apply_rgb_crop_to_axes()
        self.rgb_save_crop_button.config(state=tk.NORMAL)
        self.rgb_reset_zoom_button.config(state=tk.NORMAL)

    def _apply_rgb_crop_to_axes(self):
        """Apply current rgb_crop_bounds to the RGB axes display."""
        if self.rgb_crop_bounds is None:
            return

        x1, x2, y1, y2 = self.rgb_crop_bounds
        self.rgb_ax.set_xlim(x1 - 0.5, x2 - 0.5)
        self.rgb_ax.set_ylim(y2 - 0.5, y1 - 0.5)
        self.rgb_canvas.draw()

    def use_single_viewer_roi_in_rgb(self):
        """Apply the Element Viewer ROI (if any) to the RGB overlay."""
        if self.crop_bounds is None:
            custom_dialogs.showwarning(self.root, "No ROI", "No region has been selected in the Element Viewer.")
            return
        if all(self.rgb_data[c] is None for c in 'RGB'):
            custom_dialogs.showwarning(self.root, "No Data", "Please load at least one RGB channel first.")
            return

        x1, x2, y1, y2 = self.crop_bounds
        # Validate bounds against RGB data shape (in case shapes differ)
        shape = None
        for ch in 'RGB':
            if self.rgb_data[ch] is not None:
                shape = self.rgb_data[ch].shape
                break
        if shape is None:
            return
        H, W = shape[0], shape[1]
        x1 = max(0, min(x1, W - 1))
        x2 = max(0, min(x2, W))
        if x1 >= x2:
            x2 = min(x1 + 1, W)
        y1 = max(0, min(y1, H - 1))
        y2 = max(0, min(y2, H))
        if y1 >= y2:
            y2 = min(y1 + 1, H)

        self.rgb_crop_bounds = (x1, x2, y1, y2)
        self.rgb_is_zoomed = True
        self._apply_rgb_crop_to_axes()
        self.rgb_save_crop_button.config(state=tk.NORMAL)
        self.rgb_reset_zoom_button.config(state=tk.NORMAL)

    def save_rgb_cropped_matrices(self):
        """Save cropped matrices for all loaded RGB channels based on current rgb_crop_bounds."""
        if self.rgb_crop_bounds is None:
            custom_dialogs.showwarning(self.root, "No Cropped Region", "Please select a region or use the Element Viewer ROI first.")
            return
        if all(self.rgb_data[c] is None for c in 'RGB'):
            custom_dialogs.showwarning(self.root, "No Data", "Please load at least one RGB channel first.")
            return

        x1, x2, y1, y2 = self.rgb_crop_bounds

        # Ask user for base filename
        base_path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel files", "*.xlsx"), ("CSV files", "*.csv")],
            title="Save cropped RGB matrices",
        )
        if not base_path:
            return

        root, ext = os.path.splitext(base_path)
        if ext.lower() not in (".xlsx", ".csv"):
            ext = ".xlsx"
            base_path = root + ext

        # Generate and save one file per loaded channel
        for ch in 'RGB':
            mat = self.rgb_data[ch]
            if mat is None:
                continue

            cropped = mat[y1:y2, x1:x2]
            elem_label = (self.rgb_labels[ch]['elem'].cget("text") or ch).strip()
            safe_elem = elem_label.replace(" ", "_") if elem_label else ch
            out_path = f"{root}_{ch}_{safe_elem}{ext}"

            try:
                df = pd.DataFrame(cropped)
                if ext.lower() == ".xlsx":
                    df.to_excel(out_path, header=False, index=False)
                else:
                    df.to_csv(out_path, header=False, index=False)
            except Exception as e:
                custom_dialogs.showerror(self.root, "Save Error", f"Failed to save cropped matrix for {ch}:\n{str(e)}")
                return

        custom_dialogs.showinfo(self.root, "Saved", f"Cropped RGB matrices saved based on current region.\n\nBase name:\n{os.path.basename(base_path)}")

    def reset_rgb_zoom(self):
        """Reset RGB overlay to full view and clear crop state."""
        if not self.rgb_is_zoomed and self.rgb_crop_bounds is None:
            return

        self.rgb_is_zoomed = False
        self.rgb_crop_bounds = None

        # Reset axes to full extent by redrawing overlay
        self.view_rgb_overlay()

        # Disable zoom-related buttons
        self.rgb_save_crop_button.config(state=tk.DISABLED)
        self.rgb_reset_zoom_button.config(state=tk.DISABLED)

    def save_rgb_image(self):
        if all(self.rgb_data[c] is None for c in 'RGB'):
            custom_dialogs.showwarning(self.root, "No Data", "Please load at least one RGB channel before saving.")
            return
        try:
            # Check if RGB image exists
            if not hasattr(self, 'rgb_ax') or self.rgb_ax is None:
                custom_dialogs.showerror(self.root, "Error", "No RGB image to save. Please view the overlay first.")
                return
            images = self.rgb_ax.get_images()
            if not images:
                custom_dialogs.showerror(self.root, "Error", "No RGB image to save. Please view the overlay first.")
                return
        except Exception as e:
            custom_dialogs.showerror(self.root, "Error", f"Error accessing RGB image: {str(e)}")
            return
        
        out_path = filedialog.asksaveasfilename(
            defaultextension=self._image_export_extension(),
            filetypes=self._image_save_filetypes(),
        )
        if not out_path:
            return
        
        try:
            # Check if we should save with or without colorbar
            save_with_colorbar = custom_dialogs.askyesno(
                self.root,
                "Save Options",
                "Would you like to save the image with the colorbar?\n\n"
                "Yes: Save RGB image + colorbar combined\n"
                "No: Save RGB image only (no colorbar)"
            )
            
            if save_with_colorbar:
                # Create a combined figure with RGB image and colorbar
                # Get the RGB image data from the current figure
                img_array = self.rgb_ax.get_images()[0].get_array()
                
                # Get actual image dimensions
                img_height, img_width = img_array.shape[:2]
                aspect_ratio = img_width / img_height
                
                # Calculate figure size to preserve aspect ratio
                # Use a base height and scale width accordingly
                base_height = 10
                fig_width = base_height * aspect_ratio
                # Add space for colorbar (about 1.5 inches)
                colorbar_height = 1.5
                total_height = base_height + colorbar_height
                
                # Layout: image, then scale bar underneath, then channel colorbar
                scale_bar_height = 0.6
                fig = plt.figure(figsize=(fig_width, base_height + scale_bar_height + colorbar_height), dpi=300, facecolor='black')
                gs = GridSpec(3, 1, figure=fig, height_ratios=[base_height, scale_bar_height, colorbar_height], hspace=0.03)
                ax_main = fig.add_subplot(gs[0, 0])
                scale_bar_ax = fig.add_subplot(gs[1, 0])
                ax_main.imshow(img_array, aspect='equal', interpolation='nearest')
                ax_main.axis('off')
                ax_main.set_facecolor('black')
                scale_bar_ax.set_facecolor('black')
                scale_bar_ax.axis('off')
                cell_um = self._rgb_cell_size_um()
                if self.rgb_show_scalebar.get() and cell_um > 0:
                    scale_bar_um = int(self.rgb_scale_length.get())
                    scale_bar_px = max(1, int(round(scale_bar_um / cell_um)))
                    p0_display = ax_main.transData.transform((0, 0))
                    p1_display = ax_main.transData.transform((scale_bar_px, 0))
                    p0_fig = fig.transFigure.inverted().transform(p0_display)
                    p1_fig = fig.transFigure.inverted().transform(p1_display)
                    bar_length_fig = p1_fig[0] - p0_fig[0]
                    pos = scale_bar_ax.get_position()
                    x_center_fig = pos.x0 + pos.width * 0.5
                    y_bar_axes = 0.68
                    y_label_axes = 0.22
                    y_fig = pos.y0 + pos.height * y_bar_axes
                    x_start_fig = x_center_fig - bar_length_fig * 0.5
                    x_end_fig = x_center_fig + bar_length_fig * 0.5
                    scale_bar_ax.hlines(y_fig, x_start_fig, x_end_fig, transform=fig.transFigure,
                                       colors='white', linewidth=3)
                    scale_bar_ax.text(0.5, y_label_axes, f"{scale_bar_um} µm", transform=scale_bar_ax.transAxes,
                                     color='white', fontsize=9, ha='center', va='top', fontfamily='Arial')
                ax_cbar = fig.add_subplot(gs[2, 0])
                
                # Determine which channels are loaded and draw colorbar
                loaded = [ch for ch in 'RGB' if self.rgb_data[ch] is not None]
                colors = [self.rgb_colors[ch] for ch in loaded]
                labels = []
                display_vals = []
                for ch in loaded:
                    label = (self.rgb_labels[ch]['elem'].cget("text") or "").strip()
                    labels.append(label if label else ch)
                    display_vals.append(int(round(self.rgb_slider_max_var[ch].get())))
                
                ax_cbar.axis('off')
                
                if len(loaded) == 3:
                    # Equilateral triangle (200x100 canvas)
                    triangle = np.zeros((100, 200, 3), dtype=float)
                    rgb_vals = []
                    for c in colors:
                        r = int(c[1:3], 16) / 255.0
                        g = int(c[3:5], 16) / 255.0
                        b = int(c[5:7], 16) / 255.0
                        rgb_vals.append([r, g, b])
                    # height=80, base half-width = 80/√3 ≈ 46
                    v0 = np.array([100.0, 10.0])
                    v1 = np.array([146.0, 90.0])
                    v2 = np.array([54.0, 90.0])
                    for y in range(100):
                        for x in range(200):
                            p = np.array([x, y])
                            denom = ((v1[1] - v2[1])*(v0[0] - v2[0]) + (v2[0] - v1[0])*(v0[1] - v2[1]))
                            if denom == 0:
                                continue
                            l1 = ((v1[1] - v2[1])*(p[0] - v2[0]) + (v2[0] - v1[0])*(p[1] - v2[1])) / denom
                            l2 = ((v2[1] - v0[1])*(p[0] - v2[0]) + (v0[0] - v2[0])*(p[1] - v2[1])) / denom
                            l3 = 1 - l1 - l2
                            if (l1 >= 0) and (l2 >= 0) and (l3 >= 0):
                                color = l1 * np.array(rgb_vals[0]) + l2 * np.array(rgb_vals[1]) + l3 * np.array(rgb_vals[2])
                                triangle[y, x, :] = color
                    ax_cbar.imshow(triangle, origin='upper', extent=[0, 1, 0, 0.5], aspect='equal')
                    ax_cbar.plot([v0[0]/200, v1[0]/200], [0.5 - v0[1]/100*0.5, 0.5 - v1[1]/100*0.5], color='k', lw=1)
                    ax_cbar.plot([v1[0]/200, v2[0]/200], [0.5 - v1[1]/100*0.5, 0.5 - v2[1]/100*0.5], color='k', lw=1)
                    ax_cbar.plot([v2[0]/200, v0[0]/200], [0.5 - v2[1]/100*0.5, 0.5 - v0[1]/100*0.5], color='k', lw=1)
                    # Labels along outward normals: "Channel: value"
                    def _px_to_data(v, w=200, h=100):
                        return (v[0]/w, 0.5 - v[1]/h*0.5)
                    v0d, v1d, v2d = _px_to_data(v0), _px_to_data(v1), _px_to_data(v2)
                    cend = ((v0d[0]+v1d[0]+v2d[0])/3, (v0d[1]+v1d[1]+v2d[1])/3)
                    offset = 0.08
                    for i, (vd, lbl, val) in enumerate(zip([v0d, v1d, v2d], labels, display_vals)):
                        out = (vd[0] - cend[0], vd[1] - cend[1])
                        n = np.hypot(out[0], out[1])
                        if n > 0:
                            out = (out[0]/n, out[1]/n)
                            lx, ly = vd[0] + offset*out[0], vd[1] + offset*out[1]
                        else:
                            out = (0, 1)
                            lx, ly = vd[0], vd[1] + offset
                        txt = f"{lbl}: {val}"
                        ha = 'center' if abs(out[0]) < 0.1 else ('left' if out[0] > 0 else 'right')
                        va = 'bottom' if out[1] >= 0 else 'top'
                        ax_cbar.text(lx, ly, txt, color=colors[i], fontsize=8, ha=ha, va=va, fontweight='bold', fontfamily='Arial')
                    ax_cbar.set_aspect('equal')
                    ax_cbar.set_xlim(-0.1, 1.1)
                    ax_cbar.set_ylim(-0.1, 0.6)
                elif len(loaded) == 2:
                    # Draw horizontal gradient bar (rectangle: wider than tall)
                    width = 200
                    height = 40
                    grad = np.zeros((height, width, 3), dtype=float)
                    rgb0 = [int(colors[0][1:3], 16)/255.0, int(colors[0][3:5], 16)/255.0, int(colors[0][5:7], 16)/255.0]
                    rgb1 = [int(colors[1][1:3], 16)/255.0, int(colors[1][3:5], 16)/255.0, int(colors[1][5:7], 16)/255.0]
                    for x in range(width):
                        frac = x / (width-1)
                        color = (1-frac)*np.array(rgb0) + frac*np.array(rgb1)
                        grad[:, x, :] = color
                    ax_cbar.imshow(grad, origin='upper', extent=[0, 1, 0, 0.25], aspect='equal')
                    ax_cbar.plot([0, 1], [0, 0], color='k', lw=1)
                    ax_cbar.plot([0, 1], [0.25, 0.25], color='k', lw=1)
                    ax_cbar.plot([0, 0], [0, 0.25], color='k', lw=1)
                    ax_cbar.plot([1, 1], [0, 0.25], color='k', lw=1)
                    ax_cbar.set_aspect('equal')
                    ax_cbar.set_xlim(-0.25, 1.25)
                    ax_cbar.set_ylim(-0.05, 0.45)
                    ax_cbar.text(-0.15, 0.38, f"{labels[0]}: {display_vals[0]}", color=colors[0], fontsize=8, ha='left', va='bottom', fontweight='bold', fontfamily='Arial')
                    ax_cbar.text(1.15, 0.38, f"{labels[1]}: {display_vals[1]}", color=colors[1], fontsize=8, ha='right', va='bottom', fontweight='bold', fontfamily='Arial')
                elif len(loaded) == 1:
                    # Draw single color bar
                    width = 200
                    height = 30
                    grad = np.zeros((height, width, 3), dtype=float)
                    rgb0 = [int(colors[0][1:3], 16)/255.0, int(colors[0][3:5], 16)/255.0, int(colors[0][5:7], 16)/255.0]
                    for x in range(width):
                        frac = x / (width-1)
                        color = frac*np.array(rgb0)
                        grad[:, x, :] = color
                    ax_cbar.imshow(grad, origin='upper', extent=[0, 1, 0, 1])
                    ax_cbar.plot([0, 1], [0, 0], color='k', lw=1)
                    ax_cbar.plot([0, 1], [1, 1], color='k', lw=1)
                    ax_cbar.plot([0, 0], [0, 1], color='k', lw=1)
                    ax_cbar.plot([1, 1], [0, 1], color='k', lw=1)
                    ax_cbar.text(1, 1.1, f"{labels[0]}: {display_vals[0]}", color=colors[0], fontsize=8, ha='right', va='bottom', fontweight='bold', fontfamily='Arial')
                    ax_cbar.set_xlim(0, 1)
                    ax_cbar.set_ylim(0, 1.2)
                
                fig.tight_layout()
                out_path = self._save_figure_export(fig, out_path, bbox_inches="tight", facecolor="black")
                plt.close(fig)
            else:
                # Save without colorbar - image then scale bar underneath
                img_array = self.rgb_ax.get_images()[0].get_array()
                img_height, img_width = img_array.shape[:2]
                aspect_ratio = img_width / img_height
                base_height = 10
                fig_width = base_height * aspect_ratio
                fig = plt.figure(figsize=(fig_width, base_height * 1.08), dpi=300, facecolor='black')
                gs = GridSpec(2, 1, figure=fig, height_ratios=[1, 0.08], hspace=0.02)
                ax = fig.add_subplot(gs[0, 0])
                scale_bar_ax = fig.add_subplot(gs[1, 0])
                ax.imshow(img_array, aspect='equal', interpolation='nearest')
                ax.axis('off')
                ax.set_facecolor('black')
                scale_bar_ax.set_facecolor('black')
                scale_bar_ax.axis('off')
                cell_um = self._rgb_cell_size_um()
                if self.rgb_show_scalebar.get() and cell_um > 0:
                    scale_bar_um = int(self.rgb_scale_length.get())
                    scale_bar_px = max(1, int(round(scale_bar_um / cell_um)))
                    p0_display = ax.transData.transform((0, 0))
                    p1_display = ax.transData.transform((scale_bar_px, 0))
                    p0_fig = fig.transFigure.inverted().transform(p0_display)
                    p1_fig = fig.transFigure.inverted().transform(p1_display)
                    bar_length_fig = p1_fig[0] - p0_fig[0]
                    pos = scale_bar_ax.get_position()
                    x_center_fig = pos.x0 + pos.width * 0.5
                    y_bar_axes = 0.68
                    y_label_axes = 0.22
                    y_fig = pos.y0 + pos.height * y_bar_axes
                    x_start_fig = x_center_fig - bar_length_fig * 0.5
                    x_end_fig = x_center_fig + bar_length_fig * 0.5
                    scale_bar_ax.hlines(y_fig, x_start_fig, x_end_fig, transform=fig.transFigure,
                                        colors='white', linewidth=3)
                    scale_bar_ax.text(0.5, y_label_axes, f"{scale_bar_um} µm", transform=scale_bar_ax.transAxes,
                                     color='white', fontsize=9, ha='center', va='top', fontfamily='Arial')
                fig.patch.set_facecolor('black')
                out_path = self._save_figure_export(
                    fig, out_path, bbox_inches="tight", facecolor="black", pad_inches=0
                )
                plt.close(fig)
            
            custom_dialogs.showinfo(self.root, "Success", f"RGB image saved successfully to:\n{out_path}")
        except Exception as e:
            error_msg = f"Error saving RGB image:\n{str(e)}\n\nPlease try again. If the problem persists, ensure the overlay is displayed first."
            custom_dialogs.showerror(self.root, "Save Error", error_msg)
            # Try to close any open figures to prevent resource leaks
            try:
                plt.close('all')
            except:
                pass

    # --- Correlation & Ratio Analysis Functions ---
    def calculate_ratio_map(self):
        """Calculate the ratio map between two selected elements."""
        elem1 = self.correlation_elem1.get()
        elem2 = self.correlation_elem2.get()
        
        # Check if both elements are loaded
        if self.rgb_data[elem1] is None:
            custom_dialogs.showwarning(self.root, "Missing Data", f"Please load data for {elem1} channel first.")
            return
        if self.rgb_data[elem2] is None:
            custom_dialogs.showwarning(self.root, "Missing Data", f"Please load data for {elem2} channel first.")
            return
        
        # Check if trying to divide element by itself
        if elem1 == elem2:
            custom_dialogs.showwarning(self.root, "Invalid Selection", "Please select two different elements.")
            return
        
        # Get the matrices
        mat1 = self.rgb_data[elem1]
        mat2 = self.rgb_data[elem2]
        
        # Check if matrices have the same shape
        if mat1.shape != mat2.shape:
            custom_dialogs.showerror(self.root, "Shape Mismatch", 
                                f"Element matrices have different shapes:\n"
                                f"{elem1}: {mat1.shape}\n{elem2}: {mat2.shape}\n"
                                f"Cannot calculate ratio.")
            return
        
        # Calculate ratio (handle division by zero)
        with np.errstate(divide='ignore', invalid='ignore'):
            ratio = mat1 / mat2
            # Set infinite values to NaN
            ratio[np.isinf(ratio)] = np.nan
        
        self.ratio_matrix = ratio
        
        # Calculate Pearson correlation coefficient
        # Flatten and remove NaN values for correlation
        flat1 = mat1.flatten()
        flat2 = mat2.flatten()
        valid_mask = ~(np.isnan(flat1) | np.isnan(flat2) | (flat1 == 0) | (flat2 == 0))
        
        if np.sum(valid_mask) > 2:  # Need at least 2 points for correlation
            x = flat1[valid_mask]
            y = flat2[valid_mask]
            p_value = None
            try:
                from scipy.stats import pearsonr
                r_value, p_value = pearsonr(x, y)
            except ImportError:
                r_value = float(np.corrcoef(x, y)[0, 1])
            self.correlation_coefficient = r_value
            if p_value is not None:
                self.correlation_label.config(text=f"Pearson r: {r_value:.4f} (p={p_value:.2e})")
            else:
                self.correlation_label.config(text=f"Pearson r: {r_value:.4f}")
        else:
            self.correlation_coefficient = None
            self.correlation_label.config(text="Pearson r: insufficient data")
        
        # Get element names from labels
        elem1_name = (self.rgb_labels[elem1]['elem'].cget("text") or "").strip() or elem1
        elem2_name = (self.rgb_labels[elem2]['elem'].cget("text") or "").strip() or elem2
        
        # Display the ratio map in a new window
        self.display_ratio_map(ratio, elem1_name, elem2_name)
    
    def display_ratio_map(self, ratio, elem1_name, elem2_name):
        """Display the ratio map in a new window."""
        # Create a new window
        ratio_window = tk.Toplevel(self.root)
        ratio_window.title(f"Ratio Map: {elem1_name} / {elem2_name}")
        ratio_window.geometry("800x700")
        
        # Create figure
        fig, ax = plt.subplots(figsize=(8, 6))
        
        # Display ratio map with a diverging colormap
        # Calculate sensible vmin/vmax (exclude extreme outliers)
        valid_ratios = ratio[~np.isnan(ratio)]
        if len(valid_ratios) > 0:
            vmin = np.nanpercentile(ratio, 5)
            vmax = np.nanpercentile(ratio, 95)
        else:
            vmin, vmax = 0, 1
        
        im = ax.imshow(ratio, cmap='RdYlBu_r', vmin=vmin, vmax=vmax, aspect='equal')
        ax.set_aspect('equal')
        ax.axis('off')
        
        # Add colorbar
        cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04, shrink=0.4)
        cbar.set_label(f"{elem1_name} / {elem2_name}", fontfamily='Arial', fontsize=14)
        cbar.ax.tick_params(labelsize=12)
        for label in cbar.ax.get_yticklabels():
            label.set_fontfamily('Arial')
        
        # Add title with correlation info
        if self.correlation_coefficient is not None:
            ax.set_title(f"Ratio Map: {elem1_name} / {elem2_name}\nPearson r = {self.correlation_coefficient:.4f}", 
                        fontfamily='Arial', fontsize=14, pad=10)
        else:
            ax.set_title(f"Ratio Map: {elem1_name} / {elem2_name}", 
                        fontfamily='Arial', fontsize=14, pad=10)
        
        fig.tight_layout()
        
        # Embed in tkinter window
        canvas = FigureCanvasTkAgg(fig, master=ratio_window)
        canvas.draw()
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        
        # Add buttons at the bottom
        button_frame = tk.Frame(ratio_window)
        button_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=10)
        
        ttk.Button(button_frame, text="Save Ratio Matrix", command=self.save_ratio_matrix).pack(side=tk.LEFT, padx=5)
        ttk.Button(button_frame, text="Save image", command=lambda: self.save_ratio_image(fig)).pack(side=tk.LEFT, padx=5)
        ttk.Button(button_frame, text="Close", command=ratio_window.destroy).pack(side=tk.RIGHT, padx=5)
        
        # Store references
        self.ratio_figure = fig
        self.ratio_ax = ax
    
    def save_ratio_matrix(self):
        """Save the ratio matrix to an Excel or CSV file."""
        if self.ratio_matrix is None:
            custom_dialogs.showwarning(self.root, "No Ratio Data", "Please calculate a ratio map first.")
            return
        
        # Get element names for filename
        elem1 = self.correlation_elem1.get()
        elem2 = self.correlation_elem2.get()
        elem1_name = (self.rgb_labels[elem1]['elem'].cget("text") or "").strip() or elem1
        elem2_name = (self.rgb_labels[elem2]['elem'].cget("text") or "").strip() or elem2
        
        # Generate default filename
        default_name = f"{elem1_name}_over_{elem2_name}_ratio.xlsx"
        
        # Ask user for save location
        save_path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[
                ("Excel files", "*.xlsx"),
                ("CSV files", "*.csv")
            ],
            initialfile=default_name
        )
        
        if save_path:
            try:
                if save_path.endswith('.xlsx'):
                    df = pd.DataFrame(self.ratio_matrix)
                    df.to_excel(save_path, header=False, index=False)
                elif save_path.endswith('.csv'):
                    df = pd.DataFrame(self.ratio_matrix)
                    df.to_csv(save_path, header=False, index=False)
                
                corr_text = ""
                if self.correlation_coefficient is not None:
                    corr_text = f"\nPearson r = {self.correlation_coefficient:.4f}"
                
                custom_dialogs.showinfo(self.root, "Saved", 
                                  f"Ratio matrix saved successfully!\n\n"
                                  f"File: {os.path.basename(save_path)}\n"
                                  f"Ratio: {elem1_name} / {elem2_name}\n"
                                  f"Matrix shape: {self.ratio_matrix.shape}{corr_text}")
                
            except Exception as e:
                custom_dialogs.showerror(self.root, "Save Error", f"Failed to save ratio matrix:\n{str(e)}")
    
    def save_ratio_image(self, figure):
        """Save the ratio map figure using the selected export format (PNG or TIFF)."""
        out_path = filedialog.asksaveasfilename(
            defaultextension=self._image_export_extension(),
            filetypes=self._image_save_filetypes(),
        )
        if out_path:
            out_path = self._save_figure_export(figure, out_path, bbox_inches="tight")
            custom_dialogs.showinfo(self.root, "Saved", f"Ratio map image saved to:\n{os.path.basename(out_path)}")
    
    # --- End Correlation & Ratio Analysis Functions ---

def main():
    root = tk.Tk()
    root.geometry("1100x850")
    root.minsize(760, 620)  # Laptop-friendly; left panel scrolls so all controls stay reachable
    app = MuadDataViewer(root)
    root.mainloop()

if __name__ == '__main__':
    main()
