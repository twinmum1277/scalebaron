# This script sets up a GUI application version of your command-line tool using tkinter
# Core features: Load data, choose element, layout options, preview, and save composite
# TP: THIS VERSION CLONED from Josh's most recent upload, with user-friendly GUI layout changes, 3 sig fig constraint, ppm or CPS input

import os
import sys
import tkinter as tk
from tkinter import filedialog, ttk, font, simpledialog
from . import custom_dialogs
import numpy as np  # pyright: ignore[reportMissingImports]
import matplotlib  # pyright: ignore[reportMissingImports]
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.colors import Normalize, LogNorm
from matplotlib import cm
from openpyxl import load_workbook
from mpl_toolkits.axes_grid1.inset_locator import inset_axes
import math
import glob
import re
import tempfile
import time
import webbrowser
from PIL import Image, ImageTk, ImageDraw, ImageFont
import shutil
import pandas as pd
from .matrix_filename import parse_matrix_filename as _parse_matrix_filename
from .csv_matrix import load_csv_matrix_or_raise
from .pixel_repeat import repeated_square_factor
from . import hdf5_session
import base64
import io

BNEIR_URL = "https://sites.dartmouth.edu/bneir/"
SCALEBARON_ISSUES_URL = "https://github.com/twinmum1277/scalebaron/issues"

# Curated colormaps for elemental maps, grouped for the reference guide.
PERCEPTUALLY_UNIFORM_COLORMAPS = (
    "turbo",
    "viridis",
    "plasma",
    "inferno",
    "magma",
    "cividis",
)
CLASSIC_COLORMAPS = (
    "jet",
    "hot",
    "gray",
    "bone",
    "coolwarm",
    "RdYlBu_r",
)
RECOMMENDED_COLOR_SCHEMES = PERCEPTUALLY_UNIFORM_COLORMAPS + CLASSIC_COLORMAPS

class CompositeApp:

    def _natural_sort_key(self, s):
        """Natural sort key: splits strings into digit/non-digit runs.

        Example: 'sample2' < 'sample10' instead of lexicographic ordering.
        """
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

    def _order_panels_by_alias(self):
        """Reorder loaded panels by alias, using natural/numeric order. Fall back to the sample ID."""
        if not self.labels or len(self.labels) != len(self.matrices):
            return
        order = sorted(
            range(len(self.labels)),
            key=lambda i: self._natural_sort_key(self.sample_aliases.get(self.labels[i], self.labels[i])),
        )
        self.labels = [self.labels[i] for i in order]
        self.matrices = [self.matrices[i] for i in order]
    
    def _pt_from_font(self, var, default=16):
        """Return point size from a font StringVar: (None) -> default, else int in 6–72."""
        val = str(var.get()).strip()
        if not val or val == "(None)":
            return default
        try:
            return max(6, min(72, int(val)))
        except (ValueError, TypeError):
            return default

    def _pt_from_font_str(self, val_str, default=16):
        """Return point size from a string (e.g. from combobox.get()): (None) -> default, else int in 6–72."""
        val = str(val_str).strip()
        if not val or val == "(None)":
            return default
        try:
            return max(6, min(72, int(val)))
        except (ValueError, TypeError):
            return default

    def _get_element_label_font_value(self):
        """Return current Element label dropdown value from the widget so it's up-to-date when user just selected then clicked Preview."""
        c = getattr(self, "element_label_font_combobox", None)
        if c is not None and c.winfo_exists():
            return str(c.get()).strip()
        return str(self.element_label_font.get()).strip()

    def _on_element_label_font_change(self):
        """When Element label dropdown changes, update preview to show or hide label (if preview exists)."""
        if not getattr(self, "preview_image", None) or not getattr(self, "original_preview_image", None):
            return
        self.add_element_label()

    def _on_font_change_refresh_preview(self):
        """When display settings change and a preview exists, regenerate the composite."""
        # Do not auto-preview while Calculate Statistics or Batch is running —
        # those paths set scale_max and would otherwise trigger an unintended composite.
        if getattr(self, "_stats_calculating", False) or getattr(self, "_batch_running", False):
            return
        if not getattr(self, "matrices", None) or not self.matrices:
            return
        if not getattr(self, "preview_image", None):
            return
        self.generate_composite(preview=True)

    def _clear_preview_state(self):
        """Clear any cached preview so Save Composite cannot export a stale image."""
        preview_file = getattr(self, "preview_file", None)
        if preview_file and os.path.exists(preview_file):
            try:
                os.remove(preview_file)
            except Exception:
                pass
        self.preview_file = None
        self.preview_image = None
        self.original_preview_image = None
        self._base_preview_image = None
        self._last_previewed_element_unit = None
        if hasattr(self, "preview_label") and self.preview_label is not None:
            try:
                self.preview_label.config(
                    image="",
                    text=(
                        "\n\nCalculate statistics in the 'Setup & Statistics' tab first,\n"
                        "then click 'Preview composite' to generate preview here.\n\n"
                    ),
                )
                self.preview_label.image = None
            except Exception:
                pass

    def _resolve_export_background(self, cmap):
        """Return (bg_color, text_color) for composite and subplot export."""
        choice = (self.export_background.get() or "Colormap low").strip().lower()
        if choice == "black":
            bg_color = (0.0, 0.0, 0.0, 1.0)
        elif choice == "white":
            bg_color = (1.0, 1.0, 1.0, 1.0)
        else:
            bg_color = cmap(0)
        text_color = "white" if np.mean(bg_color[:3]) < 0.5 else "black"
        return bg_color, text_color

    def _colormap_dropdown_values(self):
        """Recommended schemes, keeping the current value if it is non-standard."""
        current = (self.color_scheme.get() or "").strip()
        values = list(RECOMMENDED_COLOR_SCHEMES)
        if current and current not in values:
            values = [current] + values
        return values

    def _colormap_guide_sections(self):
        """(section_title, scheme_names) pairs for the reference guide."""
        current = (self.color_scheme.get() or "").strip()
        sections = [
            ("Perceptually uniform", list(PERCEPTUALLY_UNIFORM_COLORMAPS)),
            ("Classic & diverging", list(CLASSIC_COLORMAPS)),
        ]
        if current and current not in RECOMMENDED_COLOR_SCHEMES:
            sections.insert(0, ("Current (non-standard)", [current]))
        return sections

    def _colormap_gradient_photo(self, name, photos_out):
        """Build a small gradient swatch PhotoImage; append to photos_out to retain reference."""
        cmap = matplotlib.colormaps.get_cmap(name)
        gradient = np.linspace(0, 1, 200)
        rgba = cmap(gradient)
        rgb = (rgba[:, :3] * 255).astype(np.uint8)
        img = Image.fromarray(rgb.reshape(1, -1, 3), mode="RGB")
        img = img.resize((200, 20), Image.NEAREST)
        photo = ImageTk.PhotoImage(img)
        photos_out.append(photo)
        return photo

    def _populate_colormap_guide_body(self, parent, photos_out, on_use):
        """Fill a frame with grouped colormap swatches and Use buttons."""
        for section_title, names in self._colormap_guide_sections():
            ttk.Label(
                parent,
                text=section_title,
                font=("TkDefaultFont", 10, "bold"),
            ).pack(anchor="w", padx=4, pady=(8, 2))
            ttk.Separator(parent, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=4, pady=(0, 4))
            for name in names:
                row = ttk.Frame(parent)
                row.pack(fill=tk.X, pady=3, padx=4)
                ttk.Label(row, text=name, width=11).pack(side=tk.LEFT, anchor="n")
                try:
                    photo = self._colormap_gradient_photo(name, photos_out)
                    tk.Label(row, image=photo, bd=1, relief=tk.SUNKEN).pack(
                        side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 6)
                    )
                except Exception:
                    ttk.Label(row, text="(unavailable)", style="Hint.TLabel").pack(side=tk.LEFT, padx=6)
                ttk.Button(
                    row,
                    text="Use",
                    width=5,
                    command=lambda n=name: on_use(n),
                ).pack(side=tk.RIGHT)

    def _attach_colormap_hover_guide(self, widget):
        """Show grouped colormap reference on hover; pointer can move into the panel."""
        state = {"popup": None, "show_timer": None, "hide_timer": None, "photos": []}

        def cancel_timer(key):
            if state[key]:
                try:
                    self.master.after_cancel(state[key])
                except Exception:
                    pass
                state[key] = None

        def cancel_all_timers():
            cancel_timer("show_timer")
            cancel_timer("hide_timer")

        def destroy_popup():
            cancel_all_timers()
            if state["popup"]:
                try:
                    state["popup"].destroy()
                except Exception:
                    pass
                state["popup"] = None
            state["photos"] = []

        def on_use(name):
            self.color_scheme.set(name)
            destroy_popup()

        def bind_hover_persistence(win):
            def enter(_event):
                cancel_timer("hide_timer")

            def leave(_event):
                cancel_timer("hide_timer")
                state["hide_timer"] = self.master.after(300, destroy_popup)

            win.bind("<Enter>", enter)
            win.bind("<Leave>", leave)

        def show_popup():
            cancel_timer("show_timer")
            if state["popup"]:
                return
            tw = tk.Toplevel(self.master)
            tw.wm_overrideredirect(True)
            try:
                tw.attributes("-topmost", True)
            except Exception:
                pass

            popup_w, popup_h = 380, 400
            x = widget.winfo_rootx() + widget.winfo_width() + 6
            y = widget.winfo_rooty() - 40
            sw = tw.winfo_screenwidth()
            sh = tw.winfo_screenheight()
            if x + popup_w > sw - 8:
                x = max(8, widget.winfo_rootx() - popup_w - 6)
            y = max(8, min(y, sh - popup_h - 8))
            tw.geometry(f"{popup_w}x{popup_h}+{x}+{y}")

            shell = tk.Frame(tw, bg="#f0f0f0", relief=tk.SOLID, borderwidth=1)
            shell.pack(fill=tk.BOTH, expand=True)
            tk.Label(
                shell,
                text="Colormap reference — click Use to apply",
                bg="#f0f0f0",
                fg="#333333",
                font=("TkDefaultFont", 10, "italic"),
                anchor="w",
                padx=8,
                pady=6,
            ).pack(fill=tk.X)

            outer = tk.Frame(shell, bg="#f0f0f0")
            outer.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 6))
            canvas = tk.Canvas(outer, highlightthickness=0, bg="#f0f0f0")
            scrollbar = ttk.Scrollbar(outer, orient=tk.VERTICAL, command=canvas.yview)
            inner = ttk.Frame(canvas)
            inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
            win_id = canvas.create_window((0, 0), window=inner, anchor="nw")

            def on_canvas_configure(event):
                canvas.itemconfig(win_id, width=event.width)

            canvas.bind("<Configure>", on_canvas_configure)
            canvas.configure(yscrollcommand=scrollbar.set)
            scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
            canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

            def on_mousewheel(event):
                if getattr(event, "num", None) == 5:
                    canvas.yview_scroll(1, "units")
                elif getattr(event, "num", None) == 4:
                    canvas.yview_scroll(-1, "units")
                else:
                    delta = getattr(event, "delta", 0)
                    step = int(-1 * (delta / 120)) if abs(delta) >= 120 else (-1 if delta > 0 else 1)
                    canvas.yview_scroll(step, "units")

            for w in (tw, shell, outer, canvas, inner):
                w.bind("<MouseWheel>", on_mousewheel)
                w.bind("<Button-4>", lambda e: canvas.yview_scroll(-1, "units"))
                w.bind("<Button-5>", lambda e: canvas.yview_scroll(1, "units"))

            self._populate_colormap_guide_body(inner, state["photos"], on_use)
            bind_hover_persistence(tw)
            bind_hover_persistence(shell)
            state["popup"] = tw

        def widget_enter(_event):
            cancel_timer("hide_timer")
            if state["popup"]:
                return
            cancel_timer("show_timer")
            state["show_timer"] = self.master.after(350, show_popup)

        def widget_leave(_event):
            cancel_timer("show_timer")
            cancel_timer("hide_timer")
            state["hide_timer"] = self.master.after(300, destroy_popup)

        widget.bind("<Enter>", widget_enter)
        widget.bind("<Leave>", widget_leave)

    def _get_inline_icon(self, icon_key, filename, size=22):
        """Small toolbar icon for tight control-panel rows (avoids sidebar clipping)."""
        if not hasattr(self, "_inline_icons"):
            self._inline_icons = {}
        if icon_key in self._inline_icons:
            return self._inline_icons[icon_key]
        path = os.path.join(os.path.dirname(__file__), "icons", filename)
        if not os.path.exists(path):
            return self.button_icons.get(icon_key)
        try:
            img = Image.open(path)
            if img.size[0] != size or img.size[1] != size:
                img = img.resize((size, size), Image.LANCZOS)
            photo = ImageTk.PhotoImage(img)
            self._inline_icons[icon_key] = photo
            return photo
        except Exception:
            return self.button_icons.get(icon_key)

    def _add_colormap_guide_trigger(self, parent):
        """Color-wheel icon beside colormap dropdown; hover opens the reference guide."""
        picker_icon = self._get_inline_icon("color_picker", "color_picker.png", size=22)
        if picker_icon:
            btn = tk.Button(
                parent,
                image=picker_icon,
                padx=1,
                pady=1,
                bg=getattr(self, "_gui_bg", "#f0f0f0"),
                relief="flat",
                highlightthickness=0,
                bd=0,
                cursor="hand2",
            )
            btn.image = picker_icon
        else:
            btn = tk.Label(
                parent,
                text="🎨",
                bg=getattr(self, "_gui_bg", "#f0f0f0"),
                font=("TkDefaultFont", 12),
                cursor="hand2",
            )
        btn.pack(side=tk.LEFT, padx=(0, 2))
        self._attach_colormap_hover_guide(btn)
        try:
            self._create_tooltip(btn, "Click for swatches")
        except Exception:
            pass
        return btn

    def _apply_colormap_from_guide(self, name, dialog=None):
        self.color_scheme.set(name)
        if dialog is not None:
            try:
                dialog.destroy()
            except Exception:
                pass

    SUBPLOT_CELL_INCHES = 4
    SUBPLOT_DPI = 300

    def _save_canonical_subplot(
        self,
        path,
        matrix,
        label,
        cmap,
        norm,
        bg_color,
        text_color,
        dx,
        dy,
        frame_w,
        frame_h,
        font_size,
        show_subplot_label,
    ):
        """Save one subplot PNG on the composite's shared micron frame."""
        subplot_fig, subplot_ax = plt.subplots(
            figsize=(self.SUBPLOT_CELL_INCHES, self.SUBPLOT_CELL_INCHES)
        )
        subplot_fig.patch.set_facecolor(bg_color)
        subplot_ax.set_facecolor(bg_color)
        self._draw_matrix_on_frame(
            subplot_ax, matrix, dx, dy, frame_w, frame_h, cmap, norm
        )
        if show_subplot_label:
            subplot_ax.set_title(f"{label}", color=text_color, fontsize=font_size)
        else:
            subplot_ax.set_title("", color=text_color)
        subplot_ax.axis("off")
        top = 0.92 if show_subplot_label else 1.0
        subplot_fig.subplots_adjust(left=0, right=1, top=top, bottom=0)
        subplot_fig.savefig(
            path,
            dpi=self.SUBPLOT_DPI,
            facecolor=subplot_fig.get_facecolor(),
        )
        plt.close(subplot_fig)

    def _make_scrollable_control_panel(self, parent):
        """Returns (container, inner_frame). Logo stays sticky; controls scroll on small screens."""
        container = tk.Frame(parent, width=280, bg=getattr(self, "_gui_bg", "#f0f0f0"))
        container.pack(side=tk.LEFT, fill=tk.Y, padx=5, pady=5)
        container.pack_propagate(False)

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
            if getattr(event, "num", None) == 5:
                canvas.yview_scroll(1, "units")
            elif getattr(event, "num", None) == 4:
                canvas.yview_scroll(-1, "units")
            else:
                delta = getattr(event, "delta", 0)
                step = int(-1 * (delta / 120)) if abs(delta) >= 120 else (-1 if delta > 0 else 1)
                canvas.yview_scroll(step, "units")

        for widget in (canvas, inner, content, container):
            widget.bind("<MouseWheel>", on_mousewheel)
            widget.bind("<Button-4>", lambda e: canvas.yview_scroll(-1, "units"))
            widget.bind("<Button-5>", lambda e: canvas.yview_scroll(1, "units"))

        return container, content

    def _configure_form_grid(self, frame, label_minsize=96):
        """Two-column form: fixed-width label column, inputs on the right (narrow sidebar safe)."""
        frame.columnconfigure(0, minsize=label_minsize, weight=0)
        frame.columnconfigure(1, weight=1)

    def _grid_unit_entry(self, parent, row, label, textvariable, entry_width=4, unit="µm"):
        """Label + compact numeric entry with unit suffix (e.g. 6 µm)."""
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="e", padx=5, pady=2)
        unit_row = ttk.Frame(parent)
        unit_row.grid(row=row, column=1, sticky="w", padx=5, pady=2)
        ttk.Entry(unit_row, textvariable=textvariable, width=entry_width).pack(side=tk.LEFT)
        if unit:
            ttk.Label(unit_row, text=unit).pack(side=tk.LEFT, padx=(2, 0))
        return unit_row

    def _font_candidates(self, family, bold=False):
        """Return ordered PIL font candidates for selected family/style."""
        fam = str(family or "Arial").strip().lower()
        if fam == "times":
            if bold:
                return [
                    "/System/Library/Fonts/Times.ttc",
                    "/Library/Fonts/Times New Roman Bold.ttf",
                    "timesbd.ttf",
                    "Times New Roman Bold.ttf",
                    "Times New Roman.ttf",
                    "times.ttf",
                ]
            return [
                "/System/Library/Fonts/Times.ttc",
                "/Library/Fonts/Times New Roman.ttf",
                "times.ttf",
                "Times New Roman.ttf",
            ]
        # Default sans-serif: Arial
        if bold:
            return [
                "/System/Library/Fonts/Arial Bold.ttf",
                "arialbd.ttf",
                "Arial Bold.ttf",
                "arial.ttf",
            ]
        return [
            "/System/Library/Fonts/Arial.ttf",
            "arial.ttf",
            "Arial.ttf",
        ]

    def _load_overlay_font(self, family, size_px, bold=False):
        """Load selected overlay font with robust cross-platform fallbacks."""
        for candidate in self._font_candidates(family, bold=bold):
            try:
                return ImageFont.truetype(candidate, size_px)
            except Exception:
                continue
        return ImageFont.load_default()

    def get_contrasting_text_color(self, cmap_name):
        rgba = plt.get_cmap(cmap_name)(0.0)  # Color for 0 value
        r, g, b = rgba[:3]
        brightness = 0.299 * r + 0.587 * g + 0.114 * b
        return 'black' if brightness > 0.5 else 'white'
    
    def pseudolog_norm(self, vmin=1, vmax=100):
        """
        Returns a Normalize-like object for pseudolog scaling.
        This is a simple implementation: log(x+1) scaling, so that 0 maps to 0.
        """
        class PseudoLogNorm(Normalize):
            def __init__(self, vmin=None, vmax=None, clip=False):
                super().__init__(vmin, vmax, clip)
            def __call__(self, value, clip=None):
                vmin, vmax = self.vmin, self.vmax
                value = np.asarray(value)
                # Avoid negative/NaN
                value = np.where(value < 0, 0, value)
                # log1p for pseudo-log
                normed = (np.log1p(value) - np.log1p(vmin)) / (np.log1p(vmax) - np.log1p(vmin))
                return np.clip(normed, 0, 1)
            def inverse(self, value):
                vmin, vmax = self.vmin, self.vmax
                return np.expm1(value * (np.log1p(vmax) - np.log1p(vmin)) + np.log1p(vmin))
        return PseudoLogNorm(vmin=vmin, vmax=vmax)
    
    def parse_matrix_filename(self, filename):
        """Parse matrix filename → (sample, analyte, unit_type). See matrix_filename.py."""
        return _parse_matrix_filename(filename)

    def _iter_matrix_files(self, input_dir, pattern_base="* matrix"):
        """Yield matrix files from input directory for both XLSX and CSV."""
        if not input_dir or not os.path.isdir(input_dir):
            return []
        files = []
        for ext in ("xlsx", "csv"):
            files.extend(glob.glob(os.path.join(input_dir, f"{pattern_base}.{ext}")))
        return sorted(files)

    def __init__(self, master):
        self.master = master
        master.title("ScaleBarOn Multi Map Scaler: v0.8.8")
        # Defer icon setup so it runs after the window is realized (fixes macOS dock icon).
        self.master.after(100, self._set_app_icon)

        self.pixel_size = tk.DoubleVar(value=6)
        self.scale_bar_length_um = tk.DoubleVar(value=500)
        self.num_rows = tk.IntVar(value=5)
        self.use_best_layout = tk.BooleanVar(value=False)  # Auto rows to minimize empty cells
        self.use_log = tk.BooleanVar(value=False)
        self.color_scheme = tk.StringVar(value="jet")
        self.element = tk.StringVar()
        self.unit = tk.StringVar()  # ppm, CPS, or raw; filters files when element has multiple units
        # Fonts: same style for each — (None) = off/default, then point sizes
        self.overlay_font_family = tk.StringVar(value="Arial")  # Arial (sans) or Times (serif)
        self.sample_name_font = tk.StringVar(value="12")   # (None) = off, else pt
        self.element_label_font = tk.StringVar(value="16")  # (None) = default 16 when adding, else pt
        self.scale_bar_font = tk.StringVar(value="10")     # (None) = off, else pt
        self.color_bar_font = tk.StringVar(value="10")     # (None) = default 10, else pt
        self.scale_max = tk.DoubleVar(value=1.0)  # New variable for scale_max, constrained to 2 decimal places
        self.use_custom_pixel_sizes = tk.BooleanVar(value=False)  # New variable for custom pixel sizes
        self.use_custom_pixel_sizes.trace_add('write', lambda *a: self._update_save_matrix_button_state())
        self.use_button_icons = tk.BooleanVar(value=False)  # Toggle for icon buttons
        # Optional credit text overlay on exported images (opt-in)
        self.add_credit_to_exports = tk.BooleanVar(value=False)
        self.export_image_format = tk.StringVar(value="PNG")
        self.export_background = tk.StringVar(value="Colormap low")
        self.credit_text = tk.StringVar(
            value=(
                "Collected at the Biomedical National Elemental Imaging Resource (BNEIR): "
                "NIGMS R24GM141194 & NIH 1S10OD032352"
            )
        )

        self.input_dir = None
        self.hdf5_session_path = None
        self.hdf5_session_meta = None
        self.hdf5_pixel_sizes_xy = {}  # sample -> (um_x, um_y) from session metadata
        self.output_dir = "./OUTPUT"
        os.makedirs(self.output_dir, exist_ok=True)

        self.matrices = []
        self.labels = []
        self.preview_file = None
        self.preview_image = None  # Current preview image (may have labels)
        self.original_preview_image = None  # Original unlabeled preview image
        self.custom_pixel_sizes = {}  # Dictionary to store custom pixel sizes
        self.pixel_sizes_by_sample = {}
        
        # Progress tracking
        self.progress_samples = []  # List of sample names
        self.progress_elements = []  # List of element names (unique, for dropdown)
        self.progress_columns = []   # List of (element, unit_type) for table columns, grouped: ppm, then CPS, then raw
        self.progress_table = None
        self.progress_data = {}  # {(sample, element, unit_type): status} where status is 'complete', 'partial', 'missing_file', or None
        self.sample_include = {}  # sample name -> bool; which samples to include in scaling/preview (default True)
        self.sample_aliases = {}  # sample name -> alias used for labels/overlays (optional)
        self.cells_per_pixel_by_sample = {}  # sample name -> repeated-square size, when above 1
        
        # Status tracking for simplified log
        self.status = "Idle"  # Idle, Busy, Finishing
        
        # Button icons storage
        self.button_icons = {}  # Dictionary to store loaded button icons
        # BNEIR logo (GUI header)
        self.bneir_logo_image = None
        
        style = ttk.Style()
        style.configure("Hint.TLabel", foreground="gray", font=("TkDefaultFont", 12, "italic"))
        # Single GUI background grey so control panels and logo area match (no light grey box around logo)
        self._gui_bg = "#f0f0f0"
        style.configure("TFrame", background=self._gui_bg)
        style.configure("TLabelframe", background=self._gui_bg)
        style.configure("TLabelframe.Label", background=self._gui_bg)
        # Load icons BEFORE creating buttons so they're available when buttons are created
        self.load_button_icons()
        # Load BNEIR logo if available
        self._load_bneir_logo()
        self.setup_widgets()

        # Load any existing sample aliases for this output directory
        self._load_sample_aliases()

    def setup_widgets(self):
        # Create notebook for tabs (similar to Muad'Data style)
        self.tabs = ttk.Notebook(self.master)
        self.tabs.pack(fill=tk.BOTH, expand=True)
        
        # Create tab frames
        self.setup_tab = ttk.Frame(self.tabs)
        self.preview_tab = ttk.Frame(self.tabs)
        
        # Add tabs
        self.tabs.add(self.setup_tab, text="Setup & Statistics")
        self.tabs.add(self.preview_tab, text="Preview & Export")
        
        # Build each tab
        self.build_setup_tab()
        self.build_preview_tab()
        
        # Set minimum window size
        self.master.minsize(600, 500)
        self.master.resizable(True, True)
        
        # Set initial window size to ensure all buttons and status log are visible
        # Width: 280px (left panel) + ~800px (right panel) + padding = ~1200px
        # Height: enough to show all controls and status log = ~800px
        self.master.geometry("1200x800")
        
        # Progress table window (created on demand - legacy, not used in tabbed interface)
        self.progress_table_window = None
        # Note: self.progress_table is created in build_setup_tab(), don't overwrite it here!
        
        # Preview window (created on demand) - kept for separate window option
        self.preview_window = None
        self.preview_window_label = None
    
    def build_setup_tab(self):
        """Build the Setup & Statistics tab."""
        control_container, left_frame = self._make_scrollable_control_panel(self.setup_tab)

        # Right side: Two-panel layout (Statistics Table, Progress Table)
        right_frame = ttk.Frame(self.setup_tab)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        # Select folders
        folders_group = ttk.LabelFrame(left_frame, text="Select folders", padding=10)
        folders_group.pack(fill=tk.X, pady=5)
        
        # Input folder
        ttk.Button(folders_group, text="Input", command=self.select_input_folder).pack(pady=(0, 2))
        self.input_folder_label = ttk.Label(folders_group, text="Input: None", font=("TkDefaultFont", 9), foreground="gray")
        self.input_folder_label.pack(pady=(0, 6))
        
        # Output folder
        ttk.Button(folders_group, text="Output", command=self.select_output_folder).pack(pady=(0, 2))
        self.output_folder_label = ttk.Label(folders_group, text=f"Output: {self.output_dir}", font=("TkDefaultFont", 9), foreground="gray")
        self.output_folder_label.pack(pady=(0, 0))

        import_group = ttk.LabelFrame(left_frame, text="Import session", padding=10)
        import_group.pack(fill=tk.X, pady=5)
        ttk.Button(import_group, text="HDF5", command=self.import_hdf5_session).pack(pady=(0, 2))
        self.hdf5_session_label = ttk.Label(
            import_group,
            text="HDF5: None",
            font=("TkDefaultFont", 9),
            foreground="gray",
            wraplength=260,
        )
        self.hdf5_session_label.pack(pady=(0, 0))
        
        # Element and Pixel Size controls
        element_pixel_frame = ttk.LabelFrame(left_frame, text="Element & Pixel Size", padding=10)
        element_pixel_frame.pack(fill=tk.X, pady=5)
        self._configure_form_grid(element_pixel_frame)
        
        # Element dropdown
        ttk.Label(element_pixel_frame, text="Element:").grid(row=0, column=0, sticky="e", padx=5, pady=2)
        self.element_dropdown = ttk.Combobox(element_pixel_frame, textvariable=self.element, state="disabled", width=12)
        self.element_dropdown.grid(row=0, column=1, padx=5, pady=2, sticky="w")
        # Unit dropdown (ppm, CPS, raw); filters files when element has multiple units
        ttk.Label(element_pixel_frame, text="Unit:").grid(row=1, column=0, sticky="e", padx=5, pady=2)
        self.unit_dropdown = ttk.Combobox(element_pixel_frame, textvariable=self.unit, state="readonly", width=12)
        self.unit_dropdown.grid(row=1, column=1, padx=5, pady=2, sticky="w")
        # Update unit dropdown and statistics when element changes; statistics when unit changes
        self.element.trace('w', lambda *args: (self.update_unit_dropdown(), self.update_statistics_table()))
        self.unit.trace('w', lambda *args: self.update_statistics_table())
        
        self._grid_unit_entry(element_pixel_frame, 2, "Pixel size:", self.pixel_size, entry_width=4)
        ttk.Label(
            element_pixel_frame,
            text="Hint: See metadata",
            style="Hint.TLabel",
        ).grid(row=3, column=0, columnspan=2, sticky="w", padx=5, pady=(0, 4))

        # Multiple sizes checkbox
        multi_size_frame = ttk.Frame(element_pixel_frame)
        multi_size_frame.grid(row=4, column=0, columnspan=2, sticky="w", padx=5, pady=(0, 0))
        ttk.Checkbutton(multi_size_frame, text="Multiple sizes?", variable=self.use_custom_pixel_sizes).pack(side="top", anchor="w")
        ttk.Button(multi_size_frame, text="Pixel Sizes", command=self.handle_pixel_sizes).pack(side="top", anchor="w", pady=(5, 0))
        
        # Action buttons
        button_frame = ttk.LabelFrame(left_frame, text="Actions", padding=10)
        button_frame.pack(fill=tk.X, pady=5)
        
        # Calculate statistics button
        ttk.Label(button_frame, text="Calculate statistics", style="Hint.TLabel").pack(pady=(0, 2))
        summarize_icon = self.button_icons.get('summarize')
        if summarize_icon:
            self.summarize_btn = tk.Button(button_frame, image=summarize_icon, command=self.load_data, 
                                          padx=2, pady=8, bg='#f0f0f0', relief='raised',
                                          activebackground='#4CAF50')
            self.summarize_btn.image = summarize_icon
        else:
            self.summarize_btn = ttk.Button(button_frame, text="📊", command=self.load_data, width=1)
        self.summarize_btn.pack(pady=(0, 10))
        
        # Batch processing
        ttk.Label(button_frame, text="Batch Processing", style="Hint.TLabel").pack(pady=(0, 2))
        batch_icon = self.button_icons.get('batch')
        if batch_icon:
            self.batch_btn = tk.Button(button_frame, image=batch_icon,
                  command=self.batch_process_all_elements,
                  padx=2, pady=8, bg="#4CAF50", fg="black", relief='raised',
                  activebackground='#45a049')
            self.batch_btn.image = batch_icon
        else:
            self.batch_btn = tk.Button(button_frame, text="⚡", command=self.batch_process_all_elements, 
                  bg="#4CAF50", fg="black", width=1, height=3)
        self.batch_btn.pack(pady=(0, 5))
        
        # Shared progress bar (Batch processing and Calculate Statistics; updates in real time with Status Log)
        self.batch_progress_frame = ttk.Frame(button_frame)
        self.batch_progress_frame.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(self.batch_progress_frame, text="Progress:", style="Hint.TLabel").pack(anchor="w")
        self.batch_progress_bar = ttk.Progressbar(self.batch_progress_frame, mode='determinate', maximum=100, value=0)
        self.batch_progress_bar.pack(fill=tk.X, pady=(2, 2))
        self.batch_progress_label = ttk.Label(self.batch_progress_frame, text="", style="Hint.TLabel")
        self.batch_progress_label.pack(anchor="w")
        
        # Status Log (inside scrollable control panel)
        log_group = ttk.LabelFrame(left_frame, text="Status Log", padding=5)
        log_group.pack(fill=tk.X, pady=5)

        log_frame = ttk.Frame(log_group)
        log_frame.pack(fill=tk.BOTH, expand=True)

        custom_font = font.Font(family="Arial", size=14, slant="roman")
        self.log = tk.Text(log_frame, height=12, width=30, wrap="word", font=custom_font)
        log_scrollbar = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log.yview)
        self.log.configure(yscrollcommand=log_scrollbar.set)

        self.log.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self._add_report_issue_button(left_frame)

        # Use PanedWindow to create resizable sections
        paned = ttk.PanedWindow(right_frame, orient=tk.VERTICAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        # Section 1: Statistics Table (top)
        stats_section = ttk.Frame(paned)
        paned.add(stats_section, weight=1)
        ttk.Label(stats_section, text="Statistics Table (Current Element):", style="Hint.TLabel").pack(anchor="center", padx=5, pady=(5, 0))
        
        stats_frame = ttk.Frame(stats_section)
        stats_frame.pack(fill=tk.BOTH, expand=True, pady=5, padx=5)
        
        # Create Treeview for statistics
        stats_columns = ('Sample', '25th Percentile', '50th Percentile', '75th Percentile', '99th Percentile', 'IQR', 'Mean')
        self.stats_table = ttk.Treeview(stats_frame, columns=stats_columns, show='headings', height=6)
        stats_xscroll = ttk.Scrollbar(stats_frame, orient=tk.HORIZONTAL, command=self.stats_table.xview)
        stats_yscroll = ttk.Scrollbar(stats_frame, orient=tk.VERTICAL, command=self.stats_table.yview)
        self.stats_table.configure(xscrollcommand=stats_xscroll.set, yscrollcommand=stats_yscroll.set)
        
        # Configure column headings
        for col in stats_columns:
            self.stats_table.heading(col, text=col)
            self.stats_table.column(col, width=100, anchor='center')
        
        self.stats_table.grid(row=0, column=0, sticky='nsew')
        stats_yscroll.grid(row=0, column=1, sticky='ns')
        stats_xscroll.grid(row=1, column=0, sticky='ew')
        stats_frame.grid_rowconfigure(0, weight=1)
        stats_frame.grid_columnconfigure(0, weight=1)
        
        # Section 2: Progress Table (bottom)
        progress_section = ttk.Frame(paned)
        paned.add(progress_section, weight=1)
        ttk.Label(progress_section, text="Progress Table:", style="Hint.TLabel").pack(anchor="center", padx=5, pady=(5, 0))

        progress_frame = ttk.Frame(progress_section)
        progress_frame.pack(fill=tk.BOTH, expand=True, pady=5, padx=5)

        # Progress table: frozen top two rows (units + elements) and frozen left columns
        # (Include, Sample, Cells/Pixel, Alias); main area scrolls both ways.
        self._progress_frozen_cols = 4  # Include, Sample ID, Cells/Pixel, Alias
        self._progress_header_rows = 2

        self._progress_scroll_grid = tk.Frame(progress_frame, bg=self._gui_bg)
        self._progress_scroll_grid.pack(fill=tk.BOTH, expand=True)
        self._progress_scroll_grid.grid_rowconfigure(1, weight=1)
        self._progress_scroll_grid.grid_columnconfigure(1, weight=1)

        self.progress_corner = tk.Frame(self._progress_scroll_grid, bg=self._gui_bg)
        self.progress_corner.grid(row=0, column=0, sticky="nw")

        top_wrap = tk.Frame(self._progress_scroll_grid, bg=self._gui_bg)
        top_wrap.grid(row=0, column=1, sticky="ew")
        self.progress_top_canvas = tk.Canvas(
            top_wrap,
            height=52,
            highlightthickness=0,
            bg=self._gui_bg,
        )
        self.progress_top_inner = tk.Frame(self.progress_top_canvas, bg=self._gui_bg)
        self.progress_top_window = self.progress_top_canvas.create_window((0, 0), window=self.progress_top_inner, anchor="nw")
        self.progress_top_canvas.pack(fill=tk.BOTH, expand=True)

        left_wrap = tk.Frame(self._progress_scroll_grid, bg=self._gui_bg)
        left_wrap.grid(row=1, column=0, sticky="ns")
        self.progress_left_canvas = tk.Canvas(
            left_wrap,
            highlightthickness=0,
            bg=self._gui_bg,
        )
        self.progress_left_inner = tk.Frame(self.progress_left_canvas, bg=self._gui_bg)
        self.progress_left_window = self.progress_left_canvas.create_window((0, 0), window=self.progress_left_inner, anchor="nw")
        self.progress_left_canvas.pack(fill=tk.BOTH, expand=True)

        main_cell = tk.Frame(self._progress_scroll_grid, bg=self._gui_bg)
        main_cell.grid(row=1, column=1, sticky="nsew")
        self.progress_main_canvas = tk.Canvas(
            main_cell,
            highlightthickness=0,
            bg=self._gui_bg,
        )
        self.progress_main_inner = tk.Frame(self.progress_main_canvas, bg=self._gui_bg)
        self.progress_main_window = self.progress_main_canvas.create_window((0, 0), window=self.progress_main_inner, anchor="nw")
        self.progress_main_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.progress_yscroll = ttk.Scrollbar(main_cell, orient=tk.VERTICAL, command=self._progress_yview_command)
        self.progress_yscroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.progress_xscroll = ttk.Scrollbar(
            self._progress_scroll_grid,
            orient=tk.HORIZONTAL,
            command=self._progress_xview_command,
        )
        self.progress_xscroll.grid(row=2, column=1, sticky="ew")

        def _progress_main_yscroll(first, last):
            try:
                self.progress_yscroll.set(first, last)
                self.progress_left_canvas.yview_moveto(float(first))
            except (ValueError, tk.TclError):
                pass

        def _progress_main_xscroll(first, last):
            try:
                self.progress_xscroll.set(first, last)
                self.progress_top_canvas.xview_moveto(float(first))
            except (ValueError, tk.TclError):
                pass

        def _progress_top_xscroll(first, last):
            """Keep main body in sync when the header row is scrolled horizontally."""
            try:
                self.progress_xscroll.set(first, last)
                self.progress_main_canvas.xview_moveto(float(first))
            except (ValueError, tk.TclError):
                pass

        self.progress_main_canvas.configure(yscrollcommand=_progress_main_yscroll, xscrollcommand=_progress_main_xscroll)
        self.progress_top_canvas.configure(xscrollcommand=_progress_top_xscroll)

        def _on_progress_top_inner_configure(event):
            self.progress_top_canvas.configure(scrollregion=self.progress_top_canvas.bbox("all"))

        def _on_progress_top_canvas_configure(event):
            try:
                self.progress_top_inner.update_idletasks()
                req_w = self.progress_top_inner.winfo_reqwidth()
                new_w = max(event.width, req_w)
                self.progress_top_canvas.itemconfig(self.progress_top_window, width=new_w)
            except Exception:
                self.progress_top_canvas.itemconfig(self.progress_top_window, width=event.width)

        def _on_progress_left_inner_configure(event):
            self.progress_left_canvas.configure(scrollregion=self.progress_left_canvas.bbox("all"))

        def _on_progress_main_inner_configure(event):
            self.progress_main_canvas.configure(scrollregion=self.progress_main_canvas.bbox("all"))

        def _on_progress_main_canvas_configure(event):
            try:
                self.progress_main_inner.update_idletasks()
                req_w = self.progress_main_inner.winfo_reqwidth()
                new_w = max(event.width, req_w)
                self.progress_main_canvas.itemconfig(self.progress_main_window, width=new_w)
            except Exception:
                self.progress_main_canvas.itemconfig(self.progress_main_window, width=event.width)

        self.progress_top_inner.bind("<Configure>", _on_progress_top_inner_configure)
        self.progress_top_canvas.bind("<Configure>", _on_progress_top_canvas_configure)
        self.progress_left_inner.bind("<Configure>", _on_progress_left_inner_configure)
        self.progress_main_inner.bind("<Configure>", _on_progress_main_inner_configure)
        self.progress_main_canvas.bind("<Configure>", _on_progress_main_canvas_configure)

        self._progress_bind_progress_table_mousewheel()

        # Back-compat: code checks hasattr(progress_table) and progress_table is not None
        self.progress_table = self.progress_main_inner
        # Legacy names (some code may reference canvas for scrollregion)
        self.progress_table_canvas = self.progress_main_canvas
        self.progress_table_inner = self.progress_main_inner

        # Legend for progress table colours
        legend_frame = ttk.Frame(progress_section)
        legend_frame.pack(fill=tk.X, padx=5, pady=(2, 0))
        _legends = (
            ("#90EE90", "Complete (composite saved)"),
            ("#FFE4B5", "Partial (statistics only)"),
            ("#FFB6C1", "Not started"),
            ("#D3D3D3", "No input file (!)"),
        )
        for bg, text in _legends:
            row = ttk.Frame(legend_frame)
            row.pack(side=tk.LEFT, padx=(0, 12))
            swatch = tk.Frame(row, width=14, height=14, bg=bg, relief="solid", borderwidth=1)
            swatch.pack(side=tk.LEFT, padx=(0, 4))
            swatch.pack_propagate(False)
            ttk.Label(row, text=text, style="Hint.TLabel").pack(side=tk.LEFT)

        # Include column cells are bound to _toggle_sample_include in update_progress_table()

        # Add refresh button for progress table
        refresh_frame = ttk.Frame(progress_section)
        refresh_frame.pack(fill=tk.X, padx=5, pady=(0, 5))
        ttk.Button(refresh_frame, text="Refresh Progress Table", command=self.refresh_progress_table).pack(side=tk.RIGHT)
    
    def build_preview_tab(self):
        """Build the Preview & Export tab."""
        control_container, control_frame = self._make_scrollable_control_panel(self.preview_tab)

        # Right side: Preview pane
        preview_frame = ttk.Frame(self.preview_tab)
        preview_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        # Element and Unit dropdowns at top (stacked, with aligned comboboxes)
        element_group = ttk.Frame(control_frame)
        element_group.pack(pady=5, fill=tk.X)

        # Element row
        ttk.Label(element_group, text="Element:").grid(row=0, column=0, sticky="e", padx=5, pady=(0, 2))
        # Element strings are short (e.g. 'Ca44', 'Total Ca'), so a narrow width is sufficient
        self.element_dropdown_preview = ttk.Combobox(
            element_group, textvariable=self.element, state="readonly", width=10
        )
        self.element_dropdown_preview.grid(row=0, column=1, sticky="w", padx=5, pady=(0, 2))

        # Unit row (moved below element to prevent being cut off)
        ttk.Label(element_group, text="Unit:").grid(row=1, column=0, sticky="e", padx=5, pady=(0, 0))
        self.unit_dropdown_preview = ttk.Combobox(
            element_group, textvariable=self.unit, state="readonly", width=10
        )
        self.unit_dropdown_preview.grid(row=1, column=1, sticky="w", padx=5, pady=(0, 0))
        
        # Layout controls
        layout_frame = ttk.LabelFrame(control_frame, text="Layout", padding=10)
        layout_frame.pack(fill=tk.X, pady=5)
        self._configure_form_grid(layout_frame)
        
        self._grid_unit_entry(layout_frame, 0, "Scale bar:", self.scale_bar_length_um, entry_width=4)
        
        # Rows
        ttk.Label(layout_frame, text="Rows:").grid(row=1, column=0, sticky="e", padx=5, pady=2)
        rows_entry = ttk.Entry(layout_frame, textvariable=self.num_rows, width=4)
        rows_entry.grid(row=1, column=1, padx=5, pady=2, sticky="w")
        
        # Preview, save, and batch all read this setting
        ttk.Checkbutton(layout_frame, text="Use best layout (auto rows)", variable=self.use_best_layout).grid(row=2, column=0, columnspan=2, sticky="w", padx=5, pady=2)
        ttk.Label(
            layout_frame,
            text="Used by preview, save, and batch.",
            style="Hint.TLabel",
        ).grid(row=3, column=0, columnspan=2, sticky="w", padx=5, pady=(0, 2))
        
        # Display controls
        display_frame = ttk.LabelFrame(control_frame, text="Display", padding=10)
        display_frame.pack(fill=tk.X, pady=5)
        self._configure_form_grid(display_frame, label_minsize=88)
        
        # Color scheme — wheel icon on the left so it is not clipped by the narrow sidebar
        ttk.Label(display_frame, text="Colormap:").grid(row=0, column=0, sticky="e", padx=5, pady=2)
        scheme_row = ttk.Frame(display_frame)
        scheme_row.grid(row=0, column=1, sticky="ew", padx=5, pady=2)
        self._add_colormap_guide_trigger(scheme_row)
        self.color_scheme_dropdown = ttk.Combobox(
            scheme_row,
            textvariable=self.color_scheme,
            values=self._colormap_dropdown_values(),
            width=8,
            state="readonly",
        )
        self.color_scheme_dropdown.pack(side=tk.LEFT)
        
        # Scale max
        ttk.Label(display_frame, text="Scale max:").grid(row=1, column=0, sticky="e", padx=5, pady=2)
        scale_max_entry = ttk.Entry(display_frame, textvariable=self.scale_max, width=6)
        scale_max_entry.grid(row=1, column=1, padx=5, pady=2, sticky="w")
        
        # Log Scale
        ttk.Checkbutton(display_frame, text="Log scale", variable=self.use_log).grid(
            row=2, column=0, columnspan=2, sticky="w", padx=5, pady=2
        )

        ttk.Label(display_frame, text="Background:").grid(row=3, column=0, sticky="e", padx=5, pady=2)
        self.export_background_dropdown = ttk.Combobox(
            display_frame,
            textvariable=self.export_background,
            values=["Colormap low", "Black", "White"],
            width=10,
            state="readonly",
        )
        self.export_background_dropdown.grid(row=3, column=1, padx=5, pady=2, sticky="w")

        ttk.Label(display_frame, text="Export:").grid(row=4, column=0, sticky="e", padx=5, pady=2)
        self.export_format_dropdown = ttk.Combobox(
            display_frame,
            textvariable=self.export_image_format,
            values=["PNG", "TIFF"],
            width=6,
            state="readonly",
        )
        self.export_format_dropdown.grid(row=4, column=1, padx=5, pady=2, sticky="w")
        
        # Label font size: same style for each — (None) = off/default, then point sizes
        font_frame = ttk.LabelFrame(control_frame, text="Label font size", padding=10)
        font_frame.pack(fill=tk.X, pady=5)
        self._configure_form_grid(font_frame)
        ttk.Label(font_frame, text="Font family:").grid(row=0, column=0, sticky="e", padx=5, pady=2)
        self.overlay_font_family_dropdown = ttk.Combobox(
            font_frame,
            textvariable=self.overlay_font_family,
            values=["Arial", "Times"],
            width=8,
            state="readonly",
        )
        self.overlay_font_family_dropdown.grid(row=0, column=1, padx=5, pady=2, sticky="w")
        font_dropdown_values = ["(None)", "8", "9", "10", "12", "14", "16", "18", "20", "24"]
        def _make_font_row(row, label, var, width=8):
            ttk.Label(font_frame, text=label).grid(row=row, column=0, sticky="e", padx=5, pady=2)
            c = ttk.Combobox(font_frame, textvariable=var, values=font_dropdown_values, width=width, state="readonly")
            c.grid(row=row, column=1, padx=5, pady=2, sticky="w")
            return c
        _make_font_row(1, "Sample names:", self.sample_name_font)
        self.element_label_font_combobox = _make_font_row(2, "Element label:", self.element_label_font)
        _make_font_row(3, "Scale bar:", self.scale_bar_font)
        _make_font_row(4, "Color bar:", self.color_bar_font)
        ttk.Checkbutton(font_frame, text="Add BNEIR credit", variable=self.add_credit_to_exports).grid(row=5, column=0, columnspan=2, sticky="", padx=5, pady=(4, 0))
        # When any font dropdown or credit checkbox changes, refresh preview if one exists
        def _refresh_preview_on_font_change(*args):
            self._on_font_change_refresh_preview()
        self.element_label_font.trace_add("write", _refresh_preview_on_font_change)
        self.sample_name_font.trace_add("write", _refresh_preview_on_font_change)
        self.scale_bar_font.trace_add("write", _refresh_preview_on_font_change)
        self.color_bar_font.trace_add("write", _refresh_preview_on_font_change)
        self.add_credit_to_exports.trace_add("write", _refresh_preview_on_font_change)
        self.overlay_font_family.trace_add("write", _refresh_preview_on_font_change)
        self.export_background.trace_add("write", _refresh_preview_on_font_change)
        self.color_scheme.trace_add("write", _refresh_preview_on_font_change)
        self.scale_max.trace_add("write", _refresh_preview_on_font_change)
        self.use_log.trace_add("write", _refresh_preview_on_font_change)

        # Action buttons
        action_frame = ttk.Frame(control_frame)
        action_frame.pack(fill=tk.X, pady=10)
        
        # Preview button
        ttk.Label(action_frame, text="Preview composite", style="Hint.TLabel").pack(pady=(5, 0))
        preview_icon = self.button_icons.get('preview')
        if preview_icon:
            self.preview_btn = tk.Button(action_frame, image=preview_icon, command=self.preview_composite,
                                        padx=2, pady=8, bg='#f0f0f0', relief='raised',
                                        activebackground='#4CAF50')
            self.preview_btn.image = preview_icon
        else:
            self.preview_btn = ttk.Button(action_frame, text="👁️", command=self.preview_composite, width=1)
        self.preview_btn.pack(pady=(0, 10))
        
        # Save Composite button
        ttk.Label(action_frame, text="Save Composite", style="Hint.TLabel").pack(pady=(5, 0))
        save_icon = self.button_icons.get('save')
        if save_icon:
            self.save_btn = tk.Button(action_frame, image=save_icon, command=self.save_composite,
                                     padx=2, pady=8, bg='#f0f0f0', relief='raised',
                                     activebackground='#4CAF50')
            self.save_btn.image = save_icon
        else:
            self.save_btn = ttk.Button(action_frame, text="💾", command=self.save_composite, width=1)
        self.save_btn.pack(pady=(0, 10))
        
        # Save Composite Matrix button (for Muad'Data); disabled when multiple pixel sizes (file has no per-panel scale)
        ttk.Label(action_frame, text="Save Composite Matrix (for Muad'Data)", style="Hint.TLabel").pack(pady=(5, 0))
        save_matrix_icon = self.button_icons.get('save_matrix')
        if save_matrix_icon:
            self.save_matrix_btn = tk.Button(action_frame, image=save_matrix_icon, command=self.save_composite_matrix,
                                             padx=2, pady=8, bg='#f0f0f0', relief='raised',
                                             activebackground='#4CAF50')
            self.save_matrix_btn.image = save_matrix_icon
        else:
            self.save_matrix_btn = ttk.Button(action_frame, text="💾 Matrix", command=self.save_composite_matrix, width=15)
        self.save_matrix_btn.pack(pady=(0, 5))
        self._update_save_matrix_button_state()
        
        # Status Log (inside scrollable control panel)
        log_group_preview = ttk.LabelFrame(control_frame, text="Status Log", padding=5)
        log_group_preview.pack(fill=tk.X, pady=5)

        log_frame_preview = ttk.Frame(log_group_preview)
        log_frame_preview.pack(fill=tk.BOTH, expand=True)

        custom_font_preview = font.Font(family="Arial", size=14, slant="roman")
        self.log_preview = tk.Text(log_frame_preview, height=12, width=30, wrap="word", font=custom_font_preview)
        log_scrollbar_preview = ttk.Scrollbar(log_frame_preview, orient=tk.VERTICAL, command=self.log_preview.yview)
        self.log_preview.configure(yscrollcommand=log_scrollbar_preview.set)

        self.log_preview.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scrollbar_preview.pack(side=tk.RIGHT, fill=tk.Y)

        self._add_report_issue_button(control_frame)

        # Preview pane
        self.preview_container = ttk.Frame(preview_frame)
        self.preview_container.pack(fill=tk.BOTH, expand=True)
        
        self.preview_label = ttk.Label(self.preview_container, 
                                      text="\n\nCalculate statistics in the 'Setup & Statistics' tab first,\nthen click 'Preview composite' to generate preview here.\n\n",
                                      font=("Arial", 12), foreground="gray", justify=tk.CENTER, anchor="center")
        self.preview_label.pack(fill=tk.BOTH, expand=True)
        
        # Bind resize event to update the preview image's aspect ratio
        self.preview_container.bind("<Configure>", self.on_resize)

    def _load_bneir_logo(self):
        """Load BNEIR logo image (used as small header in control panels) if file is available."""
        self.bneir_logo_image = None
        try:
            # Prefer package-relative icons folder; fall back to user-specific path if present
            candidates = [
                os.path.join(os.path.dirname(__file__), "icons", "BNEIR_logo.png"),
                os.path.join(os.path.dirname(__file__), "icons", "BNEIR_logo_1.png"),
                os.path.join(os.path.dirname(__file__), "icons", "BNEIR_logo_small.png"),
            ]
            logo_path = None
            for path in candidates:
                if os.path.exists(path):
                    logo_path = path
                    break
            if not logo_path:
                return
            img = Image.open(logo_path)
            max_width = 220
            w, h = img.size
            if w > max_width:
                new_w = max_width
                new_h = int(h * new_w / float(w))
                img = img.resize((new_w, new_h), Image.LANCZOS)
            # Normalize logo background to the app's canonical panel grey.
            try:
                bg_hex = getattr(self, "_gui_bg", "#f0f0f0").lstrip("#")
                if len(bg_hex) == 6:
                    bg_rgb = tuple(int(bg_hex[i : i + 2], 16) for i in (0, 2, 4))
                else:
                    bg_rgb = (240, 240, 240)
                rgba = img.convert("RGBA")
                arr = np.array(rgba, dtype=np.uint8)
                key = arr[0, 0, :3].astype(np.int16)
                rgb = arr[:, :, :3].astype(np.int16)
                diff = np.max(np.abs(rgb - key), axis=2)
                alpha = arr[:, :, 3]
                bg_mask = (diff <= 18) & (alpha > 0)
                arr[bg_mask, 0] = bg_rgb[0]
                arr[bg_mask, 1] = bg_rgb[1]
                arr[bg_mask, 2] = bg_rgb[2]
                img = Image.fromarray(arr, mode="RGBA")
            except Exception:
                pass
            self.bneir_logo_image = ImageTk.PhotoImage(img)
        except Exception:
            self.bneir_logo_image = None

    def _add_bneir_logo(self, parent):
        """Add BNEIR logo at the top of a control panel if logo is loaded. Centered; uses same GUI default grey as panels."""
        if not getattr(self, "bneir_logo_image", None):
            return
        bg = getattr(self, "_gui_bg", "#f0f0f0")
        container = tk.Frame(parent, bg=bg)
        container.pack(pady=(0, 5))
        lbl = tk.Label(container, image=self.bneir_logo_image, bg=bg, cursor="hand2")
        lbl.pack(anchor=tk.CENTER)
        lbl.bind("<Button-1>", lambda _e: webbrowser.open(BNEIR_URL))
        try:
            self._create_tooltip(lbl, "Open BNEIR website")
        except Exception:
            pass

    def _add_report_issue_button(self, parent):
        """Add a utility button to open the GitHub issue page."""
        row = ttk.Frame(parent)
        row.pack(fill=tk.X, pady=(6, 2))
        issue_icon = self.button_icons.get('report_issue')
        if issue_icon:
            btn = tk.Button(
                row,
                image=issue_icon,
                command=lambda: webbrowser.open(SCALEBARON_ISSUES_URL),
                padx=2,
                pady=2,
                bg=getattr(self, "_gui_bg", "#f0f0f0"),
                relief='raised',
                activebackground='#f5c6c6',
            )
            btn.image = issue_icon
            btn.pack(anchor=tk.CENTER)
        else:
            btn = ttk.Button(row, text="Report Issue", command=lambda: webbrowser.open(SCALEBARON_ISSUES_URL))
            btn.pack(anchor=tk.CENTER)
        try:
            self._create_tooltip(btn, "Report an Issue")
        except Exception:
            pass

    def _set_app_icon(self):
        """Set the ScaleBarOn logo for the main window and dialogs (replaces default Python logo)."""
        try:
            icon_names = ("scalebaron_icon.png", "ScaleBarOn LOGO.png")
            icon_path = None
            img = None
            for name in icon_names:
                path = os.path.join(os.path.dirname(__file__), "icons", name)
                if os.path.exists(path):
                    icon_path = path
                    img = Image.open(path)
                    break
            if img is None:
                try:
                    from importlib.resources import as_file, files
                    pkg = files("scalebaron")
                    for name in icon_names:
                        try:
                            with as_file(pkg / "icons" / name) as path:
                                icon_path = str(path)
                                with open(path, "rb") as f:
                                    img = Image.open(f).copy()
                            break
                        except Exception:
                            continue
                except Exception:
                    pass
            if img is None:
                return
            if img.size[0] > 64 or img.size[1] > 64:
                img = img.resize((64, 64), Image.LANCZOS)
            self._app_icon = ImageTk.PhotoImage(img)
            self.master.iconphoto(True, self._app_icon)
            self.master._dialog_icon = self._app_icon  # For custom_dialogs to show logo inside dialogs
            self.master._app_icon_ref = self._app_icon  # Keep ref on root so icon persists
            # On macOS, iconphoto() only affects the window; set dock icon via Cocoa (requires PyObjC)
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

    def load_button_icons(self):
        """
        Load custom button icons from the icons folder if they exist.
        Falls back to embedded base64-encoded icons if external files are not found.
        """
        icons_dir = os.path.join(os.path.dirname(__file__), 'icons')
        icon_files = {
            'summarize': 'summarize.png',
            'preview': 'preview.png',
            'add_label': 'add_label.png',  # Also check for 'label.png' as fallback
            'save': 'save.png',
            'save_matrix': 'save_matrix.png',
            'batch': 'batch.png',
            'progress': 'progress.png',
            'report_issue': 'report_issue_button.png',
            'color_picker': 'color_picker.png',
        }
        
        # Try to load embedded icons as fallback
        try:
            # Try relative import first (when used as package)
            try:
                from . import embedded_icons
                embedded_icons_dict = embedded_icons.EMBEDDED_ICONS
            except ImportError:
                # Try absolute import (when run directly)
                import embedded_icons
                embedded_icons_dict = embedded_icons.EMBEDDED_ICONS
        except (ImportError, AttributeError):
            # If embedded_icons module doesn't exist, use empty dict
            embedded_icons_dict = {}
        
        def load_icon_from_data(icon_data, source_name):
            """Load icon from image data (either file path or base64 string)."""
            try:
                if isinstance(icon_data, str) and len(icon_data) > 100 and not os.path.exists(icon_data):
                    # Base64 string (from embedded_icons)
                    icon_bytes = base64.b64decode(icon_data)
                    icon_img = Image.open(io.BytesIO(icon_bytes))
                else:
                    # File path
                    icon_img = Image.open(icon_data)
                
                # Resize to 32x32 (larger icons for better visibility)
                if icon_img.size[0] > 32 or icon_img.size[1] > 32:
                    icon_img = icon_img.resize((32, 32), Image.LANCZOS)
                elif icon_img.size[0] < 32 or icon_img.size[1] < 32:
                    # Upscale smaller icons
                    icon_img = icon_img.resize((32, 32), Image.LANCZOS)
                
                # Convert to PhotoImage for Tkinter
                return ImageTk.PhotoImage(icon_img)
            except Exception as e:
                # Silently fail - will use Unicode fallback
                return None
        
        for key, filename in icon_files.items():
            icon_loaded = False
            
            # First, try to load from external file
            icon_path = os.path.join(icons_dir, filename)
            # Special case: also check for 'label.png' if 'add_label.png' not found
            if key == 'add_label' and not os.path.exists(icon_path):
                alt_path = os.path.join(icons_dir, 'label.png')
                if os.path.exists(alt_path):
                    icon_path = alt_path
            if os.path.exists(icon_path):
                photo_image = load_icon_from_data(icon_path, filename)
                if photo_image:
                    self.button_icons[key] = photo_image
                    icon_loaded = True
            
            # If external file not found or failed, try embedded icon
            if not icon_loaded and key in embedded_icons_dict:
                photo_image = load_icon_from_data(embedded_icons_dict[key], f"embedded {key}")
                if photo_image:
                    self.button_icons[key] = photo_image
                    icon_loaded = True
            
            # If icon not loaded, will silently use Unicode/text fallback

    def _create_tooltip(self, widget, text):
        """Show a compact hover hint tooltip for controls."""
        tip = [None]

        def show(event):
            if tip[0] is not None:
                return
            x = widget.winfo_rootx() + 18
            y = widget.winfo_rooty() + widget.winfo_height() + 6
            tip[0] = tw = tk.Toplevel(widget)
            tw.wm_overrideredirect(True)
            tw.wm_geometry(f"+{x}+{y}")
            tk.Label(
                tw,
                text=text,
                justify=tk.LEFT,
                background="#fff7d6",
                foreground="#222222",
                relief=tk.SOLID,
                borderwidth=1,
                font=("TkDefaultFont", 10, "normal"),
                padx=6,
                pady=3,
            ).pack()

        def hide(event):
            if tip[0]:
                tip[0].destroy()
                tip[0] = None

        widget.bind("<Enter>", show)
        widget.bind("<Leave>", hide)

    def select_input_folder(self):
        folder_selected = filedialog.askdirectory(initialdir=self.input_dir or ".", title="Select Input Directory")
        if folder_selected:
            self.input_dir = folder_selected
            self.hdf5_session_path = None
            self.hdf5_session_meta = None
            self.hdf5_pixel_sizes_xy = {}
            if hasattr(self, "hdf5_session_label"):
                self.hdf5_session_label.config(text="HDF5: None")
            self.log_print(f"Input folder updated to: {self.input_dir}")
            self.update_element_dropdown()
            if hasattr(self, 'input_folder_label'):
                self.input_folder_label.config(text=f"Input: {self.input_dir}")
            # Scan and populate progress table
            self.scan_progress_table()

    def import_hdf5_session(self):
        """Import a single HDF5 imaging session (file-level, not folder scan)."""
        initial = self.hdf5_session_path or self.input_dir or "."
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
                    self.master,
                    "Not an HDF5 session",
                    "The selected file does not look like a supported HDF5 imaging session.",
                )
                return
            meta = hdf5_session.read_session_metadata(path)
        except ImportError as exc:
            custom_dialogs.showerror(self.master, "Missing dependency", str(exc))
            return
        except Exception as exc:
            custom_dialogs.showerror(self.master, "HDF5 import failed", str(exc))
            return

        self.hdf5_session_path = path
        self.hdf5_session_meta = meta
        self.input_dir = None
        self.matrices = []
        self.labels = []
        if hasattr(self, "input_folder_label"):
            self.input_folder_label.config(text="Input: None (HDF5 session)")
        self.apply_hdf5_session_metadata(meta)
        basename = os.path.basename(path)
        if hasattr(self, "hdf5_session_label"):
            self.hdf5_session_label.config(text=f"HDF5: {basename}")
        self.log_print(f"HDF5 session imported: {path}")
        self.log_print(f"  Imaging model: {meta.imaging_model.value}")
        if meta.active_group:
            self.log_print(f"  Active image group: {meta.active_group}")
        self.log_print(f"  Samples: {len(meta.samples)}; ppm channels: {len(meta.ppm_channels)}")

    def apply_hdf5_session_metadata(self, meta):
        """Populate progress table and element dropdown from HDF5 session metadata."""
        def elem_sort_key(elem):
            m = re.search(r"(\D+)(\d+)$", elem)
            if m:
                return (m.group(1), int(m.group(2)))
            return (elem, 0)

        self.progress_samples = sorted([s.name for s in meta.samples], key=self._natural_sort_key)
        self.progress_columns = [(elem, "ppm") for elem in sorted(meta.ppm_channels, key=elem_sort_key)]
        self.progress_elements = sorted(meta.ppm_channels, key=elem_sort_key)
        self.progress_data = {}
        self.hdf5_pixel_sizes_xy = {}
        self.custom_pixel_sizes = {}

        for sample in self.progress_samples:
            if sample not in self.sample_include:
                self.sample_include[sample] = True

        sample_geom = {s.name: s for s in meta.samples}
        for sample in self.progress_samples:
            geom = sample_geom.get(sample)
            if geom and geom.pixel_size_x_um and geom.pixel_size_y_um:
                self.hdf5_pixel_sizes_xy[sample] = (geom.pixel_size_x_um, geom.pixel_size_y_um)
                self.custom_pixel_sizes[sample] = geom.pixel_size_x_um

        for sample in self.progress_samples:
            for element in self.progress_elements:
                unit_type = "ppm"
                # All ppm outputs in the session are loadable; groupChannelNames only
                # reflects which channels were active in the imaging UI when saved.
                self.progress_data[(sample, element, unit_type)] = None

        if meta.samples:
            active = meta.active_group or meta.samples[0].name
            geom = sample_geom.get(active) or meta.samples[0]
            if geom.pixel_size_x_um:
                self.pixel_size.set(round(geom.pixel_size_x_um, 4))
            if geom.pixel_size_x_um and geom.pixel_size_y_um:
                if abs(geom.pixel_size_x_um - geom.pixel_size_y_um) > 0.01:
                    self.log_print(
                        f"  Pixel size (µm): X={geom.pixel_size_x_um:.4g}, "
                        f"Y={geom.pixel_size_y_um:.4g} (anisotropic; X used for scale bar)"
                    )
                else:
                    self.log_print(f"  Pixel size (µm): {geom.pixel_size_x_um:.4g}")
        try:
            from scipy.interpolate import griddata  # noqa: F401
        except ImportError:
            self.log_print(
                "  Note: install scipy for gap interpolation between laser spots "
                "(pip install scipy)"
            )

        if hasattr(self, "element_dropdown"):
            self.element_dropdown["values"] = self.progress_elements
            self.element_dropdown["state"] = "readonly"
        if hasattr(self, "element_dropdown_preview"):
            self.element_dropdown_preview["values"] = self.progress_elements
            self.element_dropdown_preview["state"] = "readonly"
        if self.progress_elements and (
            not self.element.get() or self.element.get() not in self.progress_elements
        ):
            self.element.set(self.progress_elements[0])
        self.unit.set("ppm")
        self.update_unit_dropdown()
        self._check_existing_progress()
        if hasattr(self, "progress_table") and self.progress_table is not None:
            self.update_progress_table()

    def _has_data_source(self):
        return bool(
            (self.input_dir and os.path.isdir(self.input_dir))
            or self.hdf5_session_path
        )

    def select_output_folder(self):
        folder_selected = filedialog.askdirectory(initialdir=self.output_dir, title="Select Output Directory")
        if folder_selected:
            self.output_dir = folder_selected
            self.output_folder_label.config(text=f"Output: {self.output_dir}")
            self.log_print(f"Output folder updated to: {self.output_dir}")
            # Reload sample aliases for the new output directory
            self.sample_aliases.clear()
            self._load_sample_aliases()
            # Re-check existing progress and update table
            if self.progress_samples:
                self._check_existing_progress()
                # Only update table if widget exists
                if hasattr(self, 'progress_table') and self.progress_table is not None:
                    self.update_progress_table()
        # If user cancels, keep the current output directory (no change)

    def show_progress_table_window(self):
        """Refresh the embedded progress table (now in Setup & Statistics tab)."""
        # Debug: Check if progress_table exists
        if not hasattr(self, 'progress_table') or self.progress_table is None:
            self.log_print("⚠️ Progress table widget not initialized. Please restart the application.")
            return
        
        self.set_status("Busy")
        
        # First scan the input folder to build the progress table structure
        if not self.progress_samples or not self.progress_elements:
            if self.input_dir and os.path.isdir(self.input_dir):
                self.log_print("Status: Busy - Scanning input folder...")
                self.scan_progress_table()
            elif self.output_dir and os.path.isdir(self.output_dir):
                # If no input dir but output dir exists, try to infer from output structure
                self.log_print("Status: Busy - Scanning output folder...")
                self._scan_progress_from_output()
            else:
                self.log_print("⚠️ Please select an input or output folder first to view progress table.")
                self.set_status("Idle")
                return
        
        # Always refresh the status to get latest updates
        self._check_existing_progress()
        self.update_progress_table()
        
        # Debug info
        if self.progress_samples and self.progress_elements:
            self.log_print(f"Status: Idle - Progress table updated: {len(self.progress_samples)} samples, {len(self.progress_elements)} elements")
        else:
            self.log_print("⚠️ No progress data found. Please calculate statistics first.")
        
        self.set_status("Idle")
        
        # Switch to Setup & Statistics tab to show the table
        self.tabs.select(0)  # Index 0 is the Setup & Statistics tab
    
    def refresh_progress_table(self):
        """Refresh the progress table by re-scanning and checking status."""
        if not hasattr(self, 'progress_table') or self.progress_table is None:
            self.log_print("⚠️ Progress table widget not initialized.")
            # Try to initialize if not already done
            if self.input_dir and os.path.isdir(self.input_dir):
                self.scan_progress_table()
            elif self.output_dir and os.path.isdir(self.output_dir):
                self._scan_progress_from_output()
            return
        
        self.set_status("Busy")
        self.log_print("Status: Busy - Refreshing progress table...")
        
        # Re-scan and update
        if self.input_dir and os.path.isdir(self.input_dir):
            self.scan_progress_table()
        elif self.output_dir and os.path.isdir(self.output_dir):
            # If we have progress data, just refresh status
            if self.progress_samples and self.progress_elements:
                self._check_existing_progress()
                self.update_progress_table()
            else:
                # Try to infer from output
                self._scan_progress_from_output()
        else:
            self.log_print("⚠️ No input or output folder set.")
            self.set_status("Idle")
            return
        
        self.set_status("Idle")
        if self.progress_samples and self.progress_elements:
            self.log_print(f"Status: Idle - Progress table refreshed: {len(self.progress_samples)} samples, {len(self.progress_elements)} elements")
        else:
            self.log_print("Status: Idle - No progress data found.")
    
    def _on_progress_table_click(self, event):
        """Toggle sample include when user clicks the Include (checkbox) column. No-op when using grid (Include cells bound separately)."""
        if not hasattr(self, 'progress_table') or self.progress_table is None:
            return
        if not hasattr(self.progress_table, 'identify_region'):
            return  # Grid of Labels, not Treeview; Include handled by _toggle_sample_include
        region = self.progress_table.identify_region(event.x, event.y)
        if region != "cell":
            return
        col = self.progress_table.identify_column(event.x)
        # Include is first data column (#1)
        if col != "#1":
            return
        item = self.progress_table.identify_row(event.y)
        if not item:
            return
        try:
            values = self.progress_table.item(item, "values")
            if len(values) < 2:
                return
            sample = values[1]
            if sample not in self.progress_samples:
                return
            self.sample_include[sample] = not self.sample_include.get(sample, True)
            self.update_progress_table()
        except Exception:
            pass
    
    def get_selected_samples(self):
        """Return list of sample names that are selected for scaling/preview. If none selected, returns all (backward compat)."""
        selected = [s for s in self.progress_samples if self.sample_include.get(s, True)]
        if not selected:
            return list(self.progress_samples)
        return selected
    
    def scan_progress_table(self):
        """Scan input folder and build initial progress table. Columns grouped by unit: ppm, CPS, raw."""
        if not self.input_dir or not os.path.isdir(self.input_dir):
            return

        samples = set()
        columns_seen = set()  # (element, unit_type)
        files_found = set()   # (sample, element, unit_type)

        # Scan for all matrix files (old format ppm/CPS, new format raw)
        for file in self._iter_matrix_files(self.input_dir):
            parsed = self.parse_matrix_filename(file)
            if parsed:
                sample, element, unit_type = parsed
                samples.add(sample)
                columns_seen.add((element, unit_type))
                files_found.add((sample, element, unit_type))

        def elem_sort_key(elem):
            m = re.search(r"(\D+)(\d+)$", elem)
            if m:
                return (m.group(1), int(m.group(2)))
            return (elem, 0)

        unit_order = ('ppm', 'CPS', 'raw')
        # Build progress_columns: ppm first, then CPS, then raw; within each group sort by element
        by_unit = {}
        for (element, unit_type) in columns_seen:
            by_unit.setdefault(unit_type, []).append(element)
        self.progress_columns = []
        for ut in unit_order:
            if ut in by_unit:
                for elem in sorted(by_unit[ut], key=elem_sort_key):
                    self.progress_columns.append((elem, ut))
        # Any unit type not in unit_order (e.g. future) at end
        for ut, elems in by_unit.items():
            if ut not in unit_order:
                for elem in sorted(elems, key=elem_sort_key):
                    self.progress_columns.append((elem, ut))

        self.progress_samples = sorted(samples, key=self._natural_sort_key)
        self.progress_elements = sorted(set(e for e, _ in self.progress_columns), key=elem_sort_key)
        for sample in self.progress_samples:
            if sample not in self.sample_include:
                self.sample_include[sample] = True

        # Build progress_data: (sample, element, unit_type) -> status
        self.progress_data = {}
        for sample in self.progress_samples:
            for (element, unit_type) in self.progress_columns:
                if (sample, element, unit_type) in files_found:
                    self.progress_data[(sample, element, unit_type)] = None
                else:
                    self.progress_data[(sample, element, unit_type)] = 'missing_file'

        self._check_existing_progress()
        # Only update table if widget exists
        if hasattr(self, 'progress_table') and self.progress_table is not None:
            self.update_progress_table()
    
    def _scan_progress_from_output(self):
        """Scan output folder to infer progress when input folder is not available. Folders are element_unit (e.g. Fe_ppm)."""
        if not self.output_dir or not os.path.isdir(self.output_dir):
            return
        
        samples = set()
        progress_cols = []  # (element, unit_type)
        
        # Scan output directories (element_unit folders e.g. Fe_ppm, Fe_CPS)
        for item in os.listdir(self.output_dir):
            element_dir = os.path.join(self.output_dir, item)
            if os.path.isdir(element_dir):
                composite_path = self._find_existing_composite(element_dir, item)
                hist_dir = os.path.join(element_dir, 'Histograms')
                
                if composite_path or (os.path.isdir(hist_dir) and os.listdir(hist_dir)):
                    # Parse element_unit: "Fe_ppm" -> (Fe, ppm)
                    if "_" in item and item.rsplit("_", 1)[1] in ('ppm', 'CPS', 'raw'):
                        elem, ut = item.rsplit("_", 1)
                        progress_cols.append((elem, ut))
                    else:
                        progress_cols.append((item, 'ppm'))  # legacy: no unit in folder name
                    if os.path.isdir(hist_dir):
                        for hist_file in os.listdir(hist_dir):
                            if hist_file.endswith('_histogram.png'):
                                sample = hist_file.replace('_histogram.png', '')
                                samples.add(sample)
        
        if samples and progress_cols:
            def sort_key(elem):
                m = re.search(r"(\D+)(\d+)$", elem)
                if m:
                    return (m.group(1), int(m.group(2)))
                return (elem, 0)

            self.progress_samples = sorted(samples, key=self._natural_sort_key)
            self.progress_columns = sorted(set(progress_cols), key=lambda x: (('ppm', 'CPS', 'raw').index(x[1]) if x[1] in ('ppm', 'CPS', 'raw') else 99, sort_key(x[0])))
            self.progress_elements = sorted(set(e for e, _ in self.progress_columns), key=sort_key)
            for sample in self.progress_samples:
                if sample not in self.sample_include:
                    self.sample_include[sample] = True
            self.progress_data = {}
            for sample in self.progress_samples:
                for (element, unit_type) in self.progress_columns:
                    self.progress_data[(sample, element, unit_type)] = None

            self._check_existing_progress()
            if hasattr(self, 'progress_table') and self.progress_table is not None:
                self.update_progress_table()
            self.log_print(f"📊 Inferred progress from output: {len(self.progress_samples)} samples, {len(self.progress_elements)} elements")
    
    def _check_existing_progress(self):
        """Check output folder for existing files. Supports both new (element_unit) and legacy (element) folder structure."""
        if not self.output_dir or not os.path.isdir(self.output_dir):
            return

        elem_units_with_composite = set()
        for (element, unit_type) in self.progress_columns:
            # New format: output_dir/Fe_ppm/Fe_ppm_composite.png
            elem_out = f"{element}_{unit_type}"
            new_dir = os.path.join(self.output_dir, elem_out)
            new_composite = self._find_existing_composite(new_dir, elem_out)
            # Legacy format: output_dir/Fe/Fe_composite.png
            legacy_dir = os.path.join(self.output_dir, element)
            legacy_composite = self._find_existing_composite(legacy_dir, element)
            if new_composite or legacy_composite:
                elem_units_with_composite.add((element, unit_type))

        for (sample, element, unit_type), current_status in list(self.progress_data.items()):
            if current_status == 'missing_file':
                continue
            if (element, unit_type) in elem_units_with_composite:
                self.progress_data[(sample, element, unit_type)] = 'complete'
            else:
                # Check for partial (histogram exists): new or legacy path
                elem_out = f"{element}_{unit_type}"
                new_hist = os.path.join(self.output_dir, elem_out, 'Histograms', f"{sample}_histogram.png")
                legacy_hist = os.path.join(self.output_dir, element, 'Histograms', f"{sample}_histogram.png")
                if (os.path.exists(new_hist) and os.path.getsize(new_hist) > 0) or \
                   (os.path.exists(legacy_hist) and os.path.getsize(legacy_hist) > 0):
                    self.progress_data[(sample, element, unit_type)] = 'partial'
                else:
                    self.progress_data[(sample, element, unit_type)] = None
    
    def update_statistics_table(self, stats_df=None):
        """Update the statistics table display with current element's statistics."""
        if not hasattr(self, 'stats_table') or self.stats_table is None:
            return
        
        # Clear existing rows
        for item in self.stats_table.get_children():
            self.stats_table.delete(item)
        
        # If no stats_df provided, try to load from file
        if stats_df is None:
            elem_out = self.get_element_output_subdir()
            if not elem_out:
                return
            
            stats_path = os.path.join(self.output_dir, elem_out, f"{elem_out}_statistics.csv")
            if os.path.exists(stats_path):
                try:
                    stats_df = pd.read_csv(stats_path)
                    # Ingest any stored aliases from the statistics file
                    if 'Sample' in stats_df.columns and 'Alias' in stats_df.columns:
                        for _, row in stats_df[['Sample', 'Alias']].dropna().iterrows():
                            sample = str(row['Sample'])
                            alias = str(row['Alias']).strip()
                            if alias and alias != sample:
                                self.sample_aliases[sample] = alias
                except Exception as e:
                    self.log_print(f"⚠️ Could not load statistics: {e}")
                    return
            else:
                return
        
        # Populate table (optionally limit to current session samples)
        if stats_df is not None and self.progress_samples:
            stats_df = stats_df[stats_df["Sample"].isin(self.progress_samples)]
        if stats_df is None or stats_df.empty:
            return
        for _, row in stats_df.iterrows():
            values = (
                str(row.get('Sample', '')),
                f"{row.get('25th Percentile', 0):.2f}",
                f"{row.get('50th Percentile', 0):.2f}",
                f"{row.get('75th Percentile', 0):.2f}",
                f"{row.get('99th Percentile', 0):.2f}",
                f"{row.get('IQR', 0):.2f}",
                f"{row.get('Mean', 0):.2f}"
            )
            self.stats_table.insert('', tk.END, values=values)
    
    def _toggle_sample_include(self, sample):
        """Toggle include state for a sample (called when user clicks Include cell)."""
        if sample not in self.progress_samples:
            return
        self.sample_include[sample] = not self.sample_include.get(sample, True)
        self.update_progress_table()

    def _progress_yview_command(self, *args):
        """Scroll both left stub and main body vertically (frozen panes)."""
        if hasattr(self, "progress_left_canvas"):
            self.progress_left_canvas.yview(*args)
        if hasattr(self, "progress_main_canvas"):
            self.progress_main_canvas.yview(*args)

    def _progress_xview_command(self, *args):
        """Scroll both top header and main body horizontally."""
        if hasattr(self, "progress_top_canvas"):
            self.progress_top_canvas.xview(*args)
        if hasattr(self, "progress_main_canvas"):
            self.progress_main_canvas.xview(*args)

    def _progress_bind_progress_table_mousewheel(self):
        """Wheel scrolls the progress table vertically on all panes."""
        def _wheel(event):
            try:
                self._progress_yview_command("scroll", -1 if event.delta > 0 else 1, "units")
            except Exception:
                pass

        def _wheel_linux(event):
            try:
                if event.num == 4:
                    self._progress_yview_command("scroll", -1, "units")
                elif event.num == 5:
                    self._progress_yview_command("scroll", 1, "units")
            except Exception:
                pass

        for w in (
            getattr(self, "progress_corner", None),
            getattr(self, "progress_top_canvas", None),
            getattr(self, "progress_left_canvas", None),
            getattr(self, "progress_main_canvas", None),
        ):
            if w is None:
                continue
            w.bind("<MouseWheel>", _wheel)
            w.bind("<Button-4>", _wheel_linux)
            w.bind("<Button-5>", _wheel_linux)

    def _progress_refresh_all_scrollregions(self):
        """Update scroll regions after table rebuild."""
        for cv in (
            getattr(self, "progress_top_canvas", None),
            getattr(self, "progress_left_canvas", None),
            getattr(self, "progress_main_canvas", None),
        ):
            if cv is None:
                continue
            try:
                bbox = cv.bbox("all")
                if bbox:
                    cv.configure(scrollregion=bbox)
            except Exception:
                pass

    def update_progress_table(self):
        """Update the progress table display. Uses a grid of Labels so each cell has its own colour."""
        if not hasattr(self, "progress_main_inner") or self.progress_main_inner is None:
            return

        corner = self.progress_corner
        top = self.progress_top_inner
        left = self.progress_left_inner
        main = self.progress_main_inner

        for w in corner.winfo_children():
            w.destroy()
        for w in top.winfo_children():
            w.destroy()
        for w in left.winfo_children():
            w.destroy()
        for w in main.winfo_children():
            w.destroy()

        # Status colours (per-cell)
        _bg_complete = "#90EE90"
        _bg_partial = "#FFE4B5"
        _bg_missing = "#FFB6C1"
        _bg_missing_file = "#D3D3D3"
        _bg_header = "#e0e0e0"
        _bg_include_sample = "#f0f0f0"

        progress_cols = getattr(self, 'progress_columns', None) or [(e, '') for e in self.progress_elements]
        if not progress_cols:
            tk.Label(main, text="No elements found. Please calculate statistics first.", bg=_bg_header, font=("TkDefaultFont", 11)).grid(row=0, column=0, sticky="ew", padx=2, pady=2)
            corner.update_idletasks()
            top.update_idletasks()
            left.update_idletasks()
            main.update_idletasks()
            self._progress_refresh_all_scrollregions()
            return

        if not self.progress_samples:
            tk.Label(main, text="No samples found. Please calculate statistics first.", bg=_bg_header, font=("TkDefaultFont", 11)).grid(row=0, column=0, sticky="ew", padx=2, pady=2)
            corner.update_idletasks()
            top.update_idletasks()
            left.update_idletasks()
            main.update_idletasks()
            self._progress_refresh_all_scrollregions()
            return
        max_sample_len = max([len(s) for s in self.progress_samples] + [6])
        max_alias_len = max([len(self.sample_aliases.get(s, "")) for s in self.progress_samples] + [5])
        col_widths = [
            4,  # Include checkbox
            max(8, min(max_sample_len + 1, 24)),   # Sample ID
            11,  # Cells/Pixel
            max(8, min(max_alias_len + 1, 24)),    # Alias
        ] + [5] * len(progress_cols)

        # Use pixel minsize across frozen/header/main panes so all rows align exactly.
        # Character-based `width=` can diverge due to font weight differences.
        font_body = font.Font(family="TkDefaultFont", size=11)
        font_header = font.Font(family="TkDefaultFont", size=11, weight="bold")

        frozen_col_px = [
            max(28, font_body.measure("☑") + 12),
            max(90, font_header.measure("Sample"), font_body.measure("0" * col_widths[1]) + 12),
            max(font_header.measure("Cells/Pixel") + 16, 72),
            max(80, font_header.measure("Alias"), font_body.measure("0" * col_widths[3]) + 12),
        ]
        elem_col_px = []
        for c, (element, unit_type) in enumerate(progress_cols):
            w_px = max(
                50,
                font_header.measure(str(element)) + 14,
                font_body.measure("0" * col_widths[4 + c]) + 10,
            )
            elem_col_px.append(w_px)

        for i, w_px in enumerate(frozen_col_px):
            corner.grid_columnconfigure(i, minsize=w_px)
            left.grid_columnconfigure(i, minsize=w_px)
        for i, w_px in enumerate(elem_col_px):
            top.grid_columnconfigure(i, minsize=w_px)
            main.grid_columnconfigure(i, minsize=w_px)

        # --- Frozen corner: header rows 0–1 for Include, Sample, Cells/Pixel, Alias ---
        for col in range(4):
            tk.Label(corner, text="", bg=_bg_header, font=("TkDefaultFont", 11, "bold"), anchor="w").grid(row=0, column=col, sticky="nsew", padx=1, pady=1)
        tk.Label(corner, text="✓", bg=_bg_header, font=("TkDefaultFont", 11, "bold"), anchor="center").grid(row=1, column=0, sticky="nsew", padx=1, pady=1)
        tk.Label(corner, text="Sample", bg=_bg_header, font=("TkDefaultFont", 11, "bold"), anchor="w").grid(row=1, column=1, sticky="nsew", padx=1, pady=1)
        tk.Label(corner, text="Cells/Pixel", bg=_bg_header, font=("TkDefaultFont", 11, "bold"), anchor="center").grid(row=1, column=2, sticky="nsew", padx=1, pady=1)
        tk.Label(corner, text="Alias", bg=_bg_header, font=("TkDefaultFont", 11, "bold"), anchor="w").grid(row=1, column=3, sticky="nsew", padx=1, pady=1)

        # --- Frozen top strip: units (row 0) + element names (row 1), scrolls horizontally only ---
        idx = 0
        while idx < len(progress_cols):
            element, unit_type = progress_cols[idx]
            group_ut = unit_type or ""
            run_start = idx
            while idx < len(progress_cols) and progress_cols[idx][1] == unit_type:
                idx += 1
            span = idx - run_start
            label_text = group_ut.upper() if group_ut else ""
            if label_text:
                tk.Label(top, text=label_text, bg=_bg_header, font=("TkDefaultFont", 9, "bold"),
                         anchor="center").grid(row=0, column=run_start, columnspan=span, sticky="nsew", padx=1, pady=1)
        for c, (element, unit_type) in enumerate(progress_cols):
            tk.Label(top, text=element, bg=_bg_header, font=("TkDefaultFont", 11, "bold"),
                     anchor="center").grid(row=1, column=c, sticky="nsew", padx=1, pady=1)

        # --- Frozen left strip: Include, Sample, Cells/Pixel, Alias (scrolls vertically with main) ---
        # --- Main body: status cells only ---
        for r, sample in enumerate(self.progress_samples):
            incl = self.sample_include.get(sample, True)
            incl_text = "☑" if incl else "☐"
            incl_lbl = tk.Label(left, text=incl_text, bg=_bg_include_sample, font=("TkDefaultFont", 11), anchor="center", cursor="hand2")
            incl_lbl.grid(row=r, column=0, sticky="nsew", padx=1, pady=1)
            incl_lbl.bind("<ButtonRelease-1>", lambda e, s=sample: self._toggle_sample_include(s))
            tk.Label(left, text=sample, bg=_bg_include_sample, font=("TkDefaultFont", 11),
                     anchor="w").grid(row=r, column=1, sticky="nsew", padx=1, pady=1)
            cells_per_pixel = self._cells_per_pixel_display(sample)
            cells_bg = "#F6C98A" if cells_per_pixel else _bg_include_sample
            tk.Label(left, text=cells_per_pixel, bg=cells_bg, font=("TkDefaultFont", 11),
                     anchor="center").grid(row=r, column=2, sticky="nsew", padx=1, pady=1)
            alias_text = self.sample_aliases.get(sample, "")
            alias_lbl = tk.Label(
                left,
                text=alias_text,
                bg=_bg_include_sample,
                font=("TkDefaultFont", 11, "italic"),
                anchor="w",
                cursor="xterm",
            )
            alias_lbl.grid(row=r, column=3, sticky="nsew", padx=1, pady=1)
            alias_lbl.bind("<ButtonRelease-1>", lambda e, s=sample: self._edit_sample_alias(s))

            for c, (element, unit_type) in enumerate(progress_cols):
                status = self.progress_data.get((sample, element, unit_type))
                if status == 'complete':
                    bg, text = _bg_complete, "✓"
                    status_text = "Complete"
                elif status == 'partial':
                    bg, text = _bg_partial, ""
                    status_text = "Partial"
                elif status == 'missing_file':
                    bg, text = _bg_missing_file, "!"
                    status_text = "No input file"
                else:
                    bg, text = _bg_missing, ""
                    status_text = "Not started"
                cell_lbl = tk.Label(
                    main,
                    text=text,
                    bg=bg,
                    font=("TkDefaultFont", 11),
                    anchor="center",
                )
                cell_lbl.grid(row=r, column=c, sticky="nsew", padx=1, pady=1)
                try:
                    unit_text = unit_type if unit_type else "(none)"
                    self._create_tooltip(
                        cell_lbl,
                        f"Sample: {sample}\nElement: {element}\nUnit: {unit_text}\nStatus: {status_text}",
                    )
                except Exception:
                    pass

        corner.update_idletasks()
        top.update_idletasks()
        left.update_idletasks()
        main.update_idletasks()
        # Match top header canvas height to content; align left strip width with corner.
        try:
            th = self.progress_top_inner.winfo_reqheight()
            if th > 1:
                self.progress_top_canvas.config(height=th)
        except Exception:
            pass
        try:
            lw = self.progress_left_inner.winfo_reqwidth()
            cw = self.progress_corner.winfo_reqwidth()
            w = max(lw, cw)
            if w > 1:
                self.progress_left_canvas.config(width=w)
        except Exception:
            pass
        self._progress_refresh_all_scrollregions()

    def update_sample_element_progress(self, sample, element, status='complete'):
        """Update progress for a specific sample-element pair. Updates all (sample, element, unit_type) entries."""
        for (s, e, ut), current in list(self.progress_data.items()):
            if s == sample and e == element:
                if current == 'missing_file':
                    continue
                self.progress_data[(s, e, ut)] = status
        if hasattr(self, 'progress_table') and self.progress_table is not None:
            self.update_progress_table()

    def _edit_sample_alias(self, sample):
        """Prompt user to edit the display alias for a sample."""
        current = self.sample_aliases.get(sample, "")
        initial = current or sample
        new_alias = simpledialog.askstring("Rename sample", f"Alias for sample '{sample}':", initialvalue=initial)
        if new_alias is None:
            return  # User cancelled
        new_alias = new_alias.strip()
        if not new_alias or new_alias == sample:
            # Clear alias if empty or identical to sample ID
            if sample in self.sample_aliases:
                del self.sample_aliases[sample]
        else:
            self.sample_aliases[sample] = new_alias
        # Persist aliases and refresh table
        self._save_sample_aliases()
        if hasattr(self, 'progress_table') and self.progress_table is not None:
            self.update_progress_table()
    
    def check_sample_element_status(self, sample, element, unit_type='ppm'):
        """Check the current status of a sample-element-unit based on output files."""
        if not self.output_dir:
            return None
        
        elem_out = f"{element}_{unit_type}"
        element_dir = os.path.join(self.output_dir, elem_out)
        # Check if composite exists (complete)
        if self._find_existing_composite(element_dir, elem_out):
            return 'complete'
        
        # Check if histogram exists (partial)
        hist_path = os.path.join(element_dir, 'Histograms', f"{sample}_histogram.png")
        if os.path.exists(hist_path):
            return 'partial'
        
        return None

    def batch_process_all_elements(self):
        """Process all elements found in the input folder automatically."""
        if not self._has_data_source():
            custom_dialogs.showerror(
                self.master,
                "Error",
                "Select an input folder or import an HDF5 session first.",
            )
            return
        
        # Only prompt for output folder if not already selected
        if not self.output_dir or not os.path.isdir(self.output_dir):
            self.select_output_folder()
            if not self.output_dir or not os.path.isdir(self.output_dir):
                return  # User cancelled
        
        # Use progress_columns (element, unit) so ppm and CPS are processed separately
        self.scan_progress_table()
        pairs = getattr(self, 'progress_columns', [])
        if not pairs:
            custom_dialogs.showwarning(self.master, "No Elements", "No element files found in the input folder.")
            return
        
        # Ask for confirmation. Layout is already set on Preview & Export, so
        # state it here instead of opening a second prompt.
        num_pairs = len(pairs)
        pair_labels = [f"{e} ({u})" for e, u in pairs]
        try:
            layout_text = self._layout_setting_text()
        except (tk.TclError, ValueError):
            custom_dialogs.showerror(
                self.master,
                "Layout",
                "Enter a whole number of rows (at least 1) on Preview & Export, or turn on Use best layout.",
            )
            return
        result = custom_dialogs.askyesno(
            self.master, "Batch Process Confirmation",
            f"This will process {num_pairs} element-unit combination(s):\n\n" +
            ", ".join(pair_labels) +
            "\n\nEach will:\n" +
            "1. Load data and generate histograms/statistics\n" +
            "2. Use the suggested 99th percentile as scale max\n" +
            "3. Generate and save the composite\n\n" +
            f"Layout: {layout_text}.\n"
            "Set this under Layout on the Preview & Export tab.\n\n"
            "This may take a while. Continue?"
        )
        
        if not result:
            return
        
        # Show progress bar and disable batch button so UI updates during run
        self._batch_running = True
        if hasattr(self, 'batch_btn'):
            self.batch_btn.config(state=tk.DISABLED)
        if hasattr(self, 'batch_progress_bar'):
            self.batch_progress_bar['value'] = 0
            self.batch_progress_bar['maximum'] = 100
        if hasattr(self, 'batch_progress_label'):
            self.batch_progress_label.config(text="Starting...")
        self.master.update()
        
        try:
            # Process each (element, unit) pair
            self.log_print(f"\n🚀 Starting batch processing of {num_pairs} element-unit combination(s)...")
            self.log_print(f"Layout: {layout_text}")
            successful = 0
            failed = []
            
            for idx, (elem, ut) in enumerate(pairs, 1):
                pair_label = f"{elem} ({ut})"
                try:
                    # Update progress bar and label so user sees live progress
                    if hasattr(self, 'batch_progress_bar'):
                        self.batch_progress_bar['value'] = (idx - 1) / num_pairs * 100
                    if hasattr(self, 'batch_progress_label'):
                        self.batch_progress_label.config(text=f"{idx}/{num_pairs}: {pair_label}")
                    self.master.update()
                    
                    self.log_print(f"\n[{idx}/{num_pairs}] Processing {pair_label}...")
                    
                    # Set element and unit
                    self.element.set(elem)
                    self.unit.set(ut)
                    self.master.update()
                    
                    # Load data (this sets scale_max automatically to 99th percentile)
                    self.load_data()
                    
                    # Check if data was loaded successfully
                    if not self.matrices:
                        self.log_print(f"⚠️  No data loaded for {pair_label}, skipping...")
                        failed.append((pair_label, "No data found"))
                        continue
                    
                    # Same layout as preview and save (Rows, or best layout when checked)
                    self.log_print(f"  Generating composite for {pair_label}...")
                    self.generate_composite(preview=False)
                    
                    successful += 1
                    self.log_print(f"✅ Completed {pair_label} ({idx}/{num_pairs})")
                    
                    # Move progress bar to completed
                    if hasattr(self, 'batch_progress_bar'):
                        self.batch_progress_bar['value'] = idx / num_pairs * 100
                    self.master.update()
                    
                except Exception as e:
                    error_msg = str(e)
                    self.log_print(f"❌ Error processing {pair_label}: {error_msg}")
                    failed.append((pair_label, error_msg))
                    import traceback
                    self.log_print(traceback.format_exc())
                    if hasattr(self, 'batch_progress_bar'):
                        self.batch_progress_bar['value'] = idx / num_pairs * 100
                    self.master.update()
                    continue

            # Summary (after loop completes)
            self.log_print(f"\n{'='*50}")
            self.log_print(f"Batch processing complete!")
            self.log_print(f"✅ Successful: {successful}/{num_pairs}")
            if failed:
                self.log_print(f"❌ Failed: {len(failed)}")
                for pair_label, reason in failed:
                    self.log_print(f"   - {pair_label}: {reason}")
            self.log_print(f"{'='*50}")
        finally:
            self._batch_running = False
            if hasattr(self, 'batch_btn'):
                self.batch_btn.config(state=tk.NORMAL)
            if hasattr(self, 'batch_progress_bar'):
                self.batch_progress_bar['value'] = 100
            if hasattr(self, 'batch_progress_label'):
                self.batch_progress_label.config(text="Complete")
            self.master.update()
        
        # Show completion message
        if failed:
            custom_dialogs.showwarning(
                self.master, "Batch Processing Complete",
                f"Processed {successful}/{num_pairs} element-unit combination(s) successfully.\n\n"
                f"{len(failed)} failed. Check the log for details."
            )
        else:
            custom_dialogs.showinfo(
                self.master, "Batch Processing Complete",
                f"Successfully processed all {num_pairs} element-unit combination(s)!"
            )

    def update_element_dropdown(self):
        elements = set()
        for file in self._iter_matrix_files(self.input_dir):
            parsed = self.parse_matrix_filename(file)
            if parsed:
                _, element, _ = parsed
                elements.add(element)
        
        if elements:
            element_list = sorted(list(elements))
            # Update both dropdowns if they exist
            if hasattr(self, 'element_dropdown'):
                self.element_dropdown['values'] = element_list
                self.element_dropdown['state'] = 'readonly'
            if hasattr(self, 'element_dropdown_preview'):
                self.element_dropdown_preview['values'] = element_list
                self.element_dropdown_preview['state'] = 'readonly'
            # Set the first element as default if no element is currently selected
            if not self.element.get() or self.element.get() not in element_list:
                self.element.set(next(iter(elements)))
            self.update_unit_dropdown()
        else:
            self.log_print("No valid element files found in the selected directory.")

    def get_element_output_subdir(self):
        """Return output subdirectory for current element+unit, e.g. 'Fe_ppm' or 'Ca_raw'."""
        element = self.element.get()
        unit = self.unit.get()
        if not element:
            return ""
        if unit:
            return f"{element}_{unit}"
        return element  # fallback for backward compat

    def update_unit_dropdown(self):
        """Populate unit dropdown with units that exist for the selected element."""
        element = self.element.get()
        units = []
        for (e, u) in getattr(self, 'progress_columns', []):
            if e == element:
                units.append(u)
        # Fallback: scan files if progress_columns not populated
        if not units and self.input_dir and os.path.isdir(self.input_dir):
            seen = set()
            for file in self._iter_matrix_files(self.input_dir, f"* {element}_* matrix"):
                parsed = self.parse_matrix_filename(file)
                if parsed:
                    _, _, ut = parsed
                    seen.add(ut)
            for file in self._iter_matrix_files(self.input_dir, f"* {element} matrix"):
                parsed = self.parse_matrix_filename(file)
                if parsed:
                    _, _, ut = parsed
                    seen.add(ut)
            units = sorted(seen, key=lambda u: ('ppm', 'CPS', 'raw').index(u) if u in ('ppm', 'CPS', 'raw') else 99)
        if units:
            for w in [getattr(self, 'unit_dropdown', None), getattr(self, 'unit_dropdown_preview', None)]:
                if w and w.winfo_exists():
                    w['values'] = units
                    w['state'] = 'readonly'
            if not self.unit.get() or self.unit.get() not in units:
                self.unit.set(units[0])
        else:
            for w in [getattr(self, 'unit_dropdown', None), getattr(self, 'unit_dropdown_preview', None)]:
                if w and w.winfo_exists():
                    w['values'] = []
                    w['state'] = 'readonly'
            self.unit.set("")

    def on_resize(self, event):
        """Handle resize events for preview container (legacy - preview now in separate window)."""
        # Only update if preview_image exists and we're still using main window preview
        if hasattr(self, 'preview_image') and self.preview_image is not None:
            # Only update if the resize is significant enough to avoid excessive updates
            if hasattr(self, '_last_resize_time'):
                current_time = time.time()
                if current_time - self._last_resize_time < 0.1:  # Throttle to max 10 updates per second
                    return
                self._last_resize_time = current_time
            else:
                self._last_resize_time = time.time()
            
            self.update_preview_image()

    def log_print(self, message, status_only=False):
        """Print message to log. If status_only=True, only show status-related messages."""
        # Helper function to write to a log widget
        def write_to_log(log_widget):
            if log_widget:
                if status_only:
                    # Only log status changes and important messages
                    if any(keyword in message.lower() for keyword in ['status', 'idle', 'busy', 'finishing', 'complete', 'error', 'warning', '⚠️', '✅', '❌']):
                        log_widget.insert(tk.END, message + "\n")
                        log_widget.see(tk.END)
                else:
                    # Show all messages for now, but we'll filter specific ones
                    # Skip verbose debug and progress messages
                    skip_keywords = ['found composite', 'skipping subplot', 'debug:', 'figure created', 'grid layout']
                    if not any(keyword in message.lower() for keyword in skip_keywords):
                        log_widget.insert(tk.END, message + "\n")
                        log_widget.see(tk.END)
        
        # Write to both log widgets (main log and preview tab log)
        write_to_log(self.log if hasattr(self, 'log') else None)
        write_to_log(self.log_preview if hasattr(self, 'log_preview') else None)
        
        # During batch or Calculate Statistics, process events so Status Log and progress bar update in real time
        if getattr(self, '_batch_running', False) or getattr(self, '_stats_calculating', False):
            self.master.update()
        else:
            self.master.update_idletasks()
    
    def set_status(self, status):
        """Set the application status (Idle, Busy, Finishing)."""
        self.status = status
        self.log_print(f"Status: {status}", status_only=True)

    def _export_image_extension(self):
        fmt = self.export_image_format.get().strip().lower()
        return ".tiff" if fmt in ("tiff", "tif") else ".png"

    def _composite_filename(self, elem_out):
        return f"{elem_out}_composite{self._export_image_extension()}"

    def _find_existing_composite(self, element_dir, elem_out):
        """Return path to an existing composite image (PNG or TIFF), or None."""
        for ext in (".png", ".tiff", ".tif"):
            path = os.path.join(element_dir, f"{elem_out}_composite{ext}")
            if os.path.exists(path) and os.path.getsize(path) > 0:
                return path
        return None

    def _save_export_image(self, pil_image, path, dpi=300):
        """Save a PIL image using the selected export format."""
        fmt = self.export_image_format.get().strip().lower()
        if fmt in ("tiff", "tif"):
            pil_image.save(path, format="TIFF", compression="tiff_lzw", dpi=(dpi, dpi))
        else:
            pil_image.save(path, format="PNG", dpi=(dpi, dpi))

    def _load_csv_matrix(self, path):
        """Load a 2D matrix from CSV (shared loader; see csv_matrix.py)."""
        return load_csv_matrix_or_raise(path)

    def load_matrix_2d(self, path):
        """Load a 2D matrix from XLSX or CSV, with robust error handling."""
        try:
            if str(path).lower().endswith(".csv"):
                return self._load_csv_matrix(path)
            wb = load_workbook(filename=path, read_only=True, data_only=True)
            ws = wb.active
            return np.array([[cell if isinstance(cell, (int, float)) and cell >= 0 else np.nan for cell in row] for row in ws.iter_rows(values_only=True)])
        except KeyError as e:
            # This often happens with Dropbox placeholder files that aren't fully synced
            error_msg = str(e)
            if "Content_Types" in error_msg or "archive" in error_msg.lower():
                raise FileNotFoundError(
                    f"File appears to be incomplete or not fully synced (Dropbox placeholder?): {os.path.basename(path)}\n"
                    f"Please ensure the file is fully downloaded before loading."
                )
            else:
                raise
        except Exception as e:
            # Re-raise with more context
            raise Exception(f"Error loading file {os.path.basename(path)}: {str(e)}")

    def _cells_per_pixel_factor(self, label):
        """Spreadsheet cells along one side of a single measurement. Blank means 1."""
        factor = getattr(self, "cells_per_pixel_by_sample", {}).get(label)
        try:
            factor = int(factor)
        except (TypeError, ValueError):
            return 1
        return factor if factor >= 1 else 1

    def _pixel_size_xy_um(self, label):
        """Return (dx, dy) in µm per spreadsheet cell. Both must be positive.

        The pixel size the user enters is the spot, one measurement. A map
        whose readings were copied into N by N cells is drawn at spot / N.
        An HDF5 session already stores µm per cell, so that size is used as given.
        """
        xy = getattr(self, "hdf5_pixel_sizes_xy", None) or {}
        pair = xy.get(label) if isinstance(xy, dict) else None
        if pair and len(pair) >= 2 and pair[0] and pair[1]:
            dx, dy = float(pair[0]), float(pair[1])
            if dx > 0 and dy > 0:
                return dx, dy
        raw = None
        by_sample = getattr(self, "pixel_sizes_by_sample", None) or {}
        if label in by_sample:
            raw = by_sample[label]
        elif getattr(self, "pixel_size", None) is not None:
            raw = self.pixel_size.get()
        try:
            dx = float(raw)
        except (TypeError, ValueError):
            dx = 0.0
        if not dx > 0:
            raise ValueError(
                f"{label} has no positive pixel size, so it cannot be drawn on the shared spatial scale."
            )
        cells = self._cells_per_pixel_factor(label)
        return dx / cells, dx / cells

    def downsample_matrix(self, matrix, target_max=512):
        """Block-average a matrix for faster rendering.

        Returns (matrix, factor). Multiply both pixel sizes by factor so the
        pixels that remain still cover their original physical distance.
        A leftover strip narrower than one block is omitted.
        """
        h, w = matrix.shape[:2]
        scale = max(h, w) / target_max
        if scale <= 1:
            return matrix, 1

        step = max(1, int(scale))
        new_h = (h // step) * step
        new_w = (w // step) * step
        cropped = matrix[:new_h, :new_w]
        reshaped = cropped.reshape(new_h // step, step, new_w // step, step)
        downsampled = reshaped.mean(axis=(1, 3))
        return downsampled, step

    def _matrix_for_display(self, matrix, dx, dy, downsample):
        """Return (matrix, dx, dy, factor) at the matrix's true physical size."""
        if not downsample:
            return matrix, float(dx), float(dy), 1
        displayed, factor = self.downsample_matrix(matrix)
        return displayed, float(dx) * factor, float(dy) * factor, factor

    def _prepare_shared_scale_panels(self, matrices, labels, downsample):
        """Fit every sample into one micron frame. Layout does not choose the scale."""
        if len(matrices) != len(labels):
            raise ValueError("Each composite sample needs a label and a matrix.")
        panels = []
        for matrix, label in zip(matrices, labels):
            dx, dy = self._pixel_size_xy_um(label)
            display, dx_d, dy_d, factor = self._matrix_for_display(matrix, dx, dy, downsample)
            panels.append({
                "label": label,
                "matrix": display,
                "dx": dx_d,
                "dy": dy_d,
                "pixel_dx": dx,
                "pixel_dy": dy,
                "factor": factor,
                "width_um": display.shape[1] * dx_d,
                "height_um": display.shape[0] * dy_d,
            })
        frame_w = max(panel["width_um"] for panel in panels)
        frame_h = max(panel["height_um"] for panel in panels)
        if frame_w <= 0 or frame_h <= 0:
            raise ValueError("Composite samples have no spatial extent.")
        return panels, frame_w, frame_h

    def _draw_matrix_on_frame(self, ax, matrix, dx, dy, frame_w, frame_h, cmap, norm):
        """Draw one map centered in the shared micron frame."""
        height, width = matrix.shape[:2]
        width_um = width * float(dx)
        height_um = height * float(dy)
        x0 = (frame_w - width_um) / 2.0
        y0 = (frame_h - height_um) / 2.0
        values = matrix if np.issubdtype(np.asarray(matrix).dtype, np.floating) else np.asarray(matrix, dtype=float)
        masked = np.ma.masked_invalid(values)
        image = ax.imshow(
            masked,
            cmap=cmap,
            norm=norm,
            aspect="equal",
            extent=[x0, x0 + width_um, y0, y0 + height_um],
        )
        ax.set_xlim(0, frame_w)
        ax.set_ylim(0, frame_h)
        ax.set_aspect("equal", adjustable="box", anchor="C")
        return image

    @staticmethod
    def _scale_bar_span_px(center_px, bar_length_px, image_width):
        """Return the scale-bar endpoints, keeping the exact pixel length on the page.

        The bar is shifted inward when centering it would clip an end. Returns None
        when the true length cannot fit in the image.
        """
        length = int(bar_length_px)
        width = int(image_width)
        if length <= 0 or width <= 0 or length > width:
            return None
        x1 = int(round(center_px)) - length // 2
        x2 = x1 + length
        if x1 < 0:
            x1 = 0
            x2 = length
        elif x2 > width:
            x2 = width
            x1 = width - length
        return x1, x2

    def import_custom_pixel_sizes(self):
        custom_dialogs.showinfo(self.master, "Load Custom Physical Pixel Size", "Select CSV file with custom pixel sizes (Cancel to generate template)")

        file_path = filedialog.askopenfilename(filetypes=[("CSV files", "*.csv")], title="Select Custom Pixel Sizes CSV (Cancel to generate template)")
        if file_path:
            try:
                df = pd.read_csv(file_path)
                self.custom_pixel_sizes = dict(zip(df['Sample'], df['Pixel Size']))
                self.log_print(f"Imported custom pixel sizes for {len(self.custom_pixel_sizes)} samples.")
            except Exception as e:
                self.log_print(f"Error importing custom pixel sizes: {str(e)}")
                self.generate_pixel_size_template()
        else:
            self.generate_pixel_size_template()

    def generate_pixel_size_template(self):
        if not self._has_data_source():
            custom_dialogs.showerror(
                self.master,
                "Error",
                "Select an input folder or import an HDF5 session first.",
            )
            return

        samples = set()
        if self.hdf5_session_path and self.progress_samples:
            samples = set(self.progress_samples)
        elif self.input_dir:
            for file in self._iter_matrix_files(self.input_dir):
                parsed = self.parse_matrix_filename(file)
                if parsed:
                    sample, _, _ = parsed
                    samples.add(sample)

        if not samples:
            custom_dialogs.showerror(self.master, "Error", "No valid sample files found in the input directory.")
            return

        df = pd.DataFrame({'Sample': list(samples), 'Pixel Size': self.pixel_size.get()})
        
        save_path = filedialog.asksaveasfilename(
            title="Save Pixel Size Template",
            defaultextension=".csv", 
            filetypes=[("CSV files", "*.csv")]
        )
        if save_path:
            df.to_csv(save_path, index=False)
            self.log_print(f"✅ Saved pixel size template to {save_path}")

    def handle_pixel_sizes(self):
        if not self._has_data_source():
            custom_dialogs.showerror(
                self.master,
                "Error",
                "Select an input folder or import an HDF5 session first.",
            )
            return

        self.import_custom_pixel_sizes()

    def _cells_per_pixel_display(self, sample):
        """Integer for the Cells/Pixel column, or blank when each reading is one cell."""
        factor = getattr(self, "cells_per_pixel_by_sample", {}).get(sample)
        if not factor:
            return ""
        return str(int(factor))

    def _report_repeated_pixels(self, loaded_samples, findings):
        """Record a cells-per-pixel finding beside the sample and in the status log."""
        if not hasattr(self, "cells_per_pixel_by_sample"):
            self.cells_per_pixel_by_sample = {}
        found = dict(findings)
        for sample in loaded_samples:
            factor = found.get(sample)
            if factor:
                self.cells_per_pixel_by_sample[sample] = factor
                self.log_print(f"{sample}: {factor} cells per pixel detected")
            else:
                self.cells_per_pixel_by_sample.pop(sample, None)
        if hasattr(self, "progress_table") and self.progress_table is not None:
            self.update_progress_table()

    def load_data(self):
        if not self._has_data_source():
            custom_dialogs.showerror(
                self.master,
                "Error",
                "Select an input folder or import an HDF5 session first.",
            )
            return
        # Only prompt for output folder if not already selected
        if not self.output_dir or not os.path.isdir(self.output_dir):
            self.select_output_folder()

        self.set_status("Busy")
        element = self.element.get()
        unit = self.unit.get()
        load_tasks = []

        if self.hdf5_session_path:
            meta = self.hdf5_session_meta or hdf5_session.read_session_metadata(
                self.hdf5_session_path
            )
            self.hdf5_session_meta = meta
            if unit == "ppm" and element not in meta.ppm_channels:
                custom_dialogs.showerror(
                    self.master,
                    "Error",
                    f"Element {element} is not available as ppm in this HDF5 session.",
                )
                return
            selected = set(self.get_selected_samples())
            for sample_geom in meta.samples:
                if sample_geom.name not in selected:
                    continue
                load_tasks.append(
                    {"sample": sample_geom.name, "path": None, "unit_type": unit or "ppm"}
                )
            if not load_tasks:
                custom_dialogs.showerror(
                    self.master,
                    "Error",
                    f"No selected samples for element {element}. "
                    "Use the Progress table checkboxes to include at least one sample.",
                )
                return
        else:
            # Search for files with old format (ppm/CPS) and new format (raw, no unit)
            # Filter by selected unit so ppm and CPS are never mixed
            if unit == 'ppm':
                files = self._iter_matrix_files(self.input_dir, f"* {element}_ppm matrix")
            elif unit == 'CPS':
                files = self._iter_matrix_files(self.input_dir, f"* {element}_CPS matrix")
            elif unit == 'raw':
                files = [f for f in self._iter_matrix_files(self.input_dir, f"* {element} matrix") if (p := self.parse_matrix_filename(f)) and p[2] == 'raw']
            else:
                # No unit selected - check if both ppm and CPS exist (would mix units)
                files_ppm = self._iter_matrix_files(self.input_dir, f"* {element}_ppm matrix")
                files_CPS = self._iter_matrix_files(self.input_dir, f"* {element}_CPS matrix")
                has_ppm = bool(files_ppm)
                has_CPS = bool(files_CPS)
                if has_ppm and has_CPS:
                    custom_dialogs.showerror(self.master, "Unit Required",
                        f"Element {element} has both ppm and CPS files. Please select a unit from the Unit dropdown.")
                    return
                # Single unit or raw only - use appropriate pattern
                if has_ppm:
                    files = files_ppm
                elif has_CPS:
                    files = files_CPS
                else:
                    files = [f for f in self._iter_matrix_files(self.input_dir, f"* {element} matrix") if (p := self.parse_matrix_filename(f)) and p[2] == 'raw']
            # Restrict to selected samples (Progress table Include column)
            selected = set(self.get_selected_samples())
            files = [f for f in files if (parsed := self.parse_matrix_filename(f)) and parsed[0] in selected and (not unit or parsed[2] == unit)]

            if not files:
                custom_dialogs.showerror(self.master, "Error", f"No files for element {element} among selected samples. Use the Progress table checkboxes to include at least one sample with data for this element.")
                return

            for f in files:
                parsed = self.parse_matrix_filename(f)
                if parsed:
                    sample, _, unit_type = parsed
                    load_tasks.append({"sample": sample, "path": f, "unit_type": unit_type})

        # Share progress bar with Batch so user sees live progress (same as batch processing)
        num_files = len(load_tasks)
        self._stats_calculating = True
        if hasattr(self, 'summarize_btn'):
            self.summarize_btn.config(state=tk.DISABLED)
        if hasattr(self, 'batch_progress_bar'):
            self.batch_progress_bar['value'] = 0
            self.batch_progress_bar['maximum'] = 100
        if hasattr(self, 'batch_progress_label'):
            self.batch_progress_label.config(text="Calculate statistics: Starting...")
        self.master.update()

        try:
            # Check for existing statistics.csv to enable incremental processing
            elem_out = self.get_element_output_subdir()
            stats_path = os.path.join(self.output_dir, elem_out, f"{elem_out}_statistics.csv")
            existing_stats_df = None
            existing_samples = set()

            if not self.hdf5_session_path and os.path.exists(stats_path):
                try:
                    existing_stats_df = pd.read_csv(stats_path)
                    if 'Sample' in existing_stats_df.columns:
                        existing_samples = set(existing_stats_df['Sample'].tolist())
                        # Progress table will show this information
                except Exception as e:
                    self.log_print(f"⚠️ Could not read existing statistics: {e}")

            # Determine if we need to calculate statistics
            # Get list of samples from load tasks
            samples_from_files = {task["sample"] for task in load_tasks}

            # Check if all samples already have statistics
            all_samples_exist = existing_samples and samples_from_files.issubset(existing_samples)

            if all_samples_exist:
                self.log_print("Status: Busy - Loading matrices (statistics already exist, skipping calculation)...")
            else:
                self.log_print("Status: Busy - Loading matrices and calculating statistics...")

            self.matrices = []
            self.labels = []
            self.current_element_unit = None  # ppm, CPS, or raw (for color bar label)
            self.pixel_sizes_by_sample = {}
            percentiles = []
            iqrs = []
            means = []
            new_samples = []  # Track which samples are new
            repeated_pixels = []
            loaded_samples = []

            # If using custom pixel sizes, only load data for samples present in the custom file
            samples_to_load = set(self.custom_pixel_sizes.keys()) if self.use_custom_pixel_sizes.get() else None

            for idx, task in enumerate(load_tasks, 1):
                sample = task["sample"]
                unit_type = task["unit_type"]
                f = task["path"]
                display_name = sample if f is None else os.path.basename(f)

                if samples_to_load is None or sample in samples_to_load:
                    if self.current_element_unit is None:
                        self.current_element_unit = unit_type
                    is_new = sample not in existing_samples

                    try:
                        if f is None:
                            matrix = hdf5_session.reconstruct_raster(
                                self.hdf5_session_path,
                                sample,
                                element,
                                unit=unit_type or "ppm",
                            )
                        else:
                            matrix = self.load_matrix_2d(f)
                        self.labels.append(sample)
                        self.matrices.append(matrix)
                        loaded_samples.append(sample)
                        factor = repeated_square_factor(matrix)
                        if factor:
                            repeated_pixels.append((sample, factor))
                    except NotImplementedError as e:
                        custom_dialogs.showerror(self.master, "Not supported yet", str(e))
                        self.set_status("Idle")
                        return
                    except (FileNotFoundError, Exception) as e:
                        error_msg = str(e)
                        self.log_print(f"❌ Failed to load {sample}: {error_msg}")
                        continue

                    if sample in self.hdf5_pixel_sizes_xy:
                        pixel_size = self.hdf5_pixel_sizes_xy[sample][0]
                    elif self.use_custom_pixel_sizes.get() and sample in self.custom_pixel_sizes:
                        pixel_size = self.custom_pixel_sizes[sample]
                    else:
                        pixel_size = self.pixel_size.get()

                    self.pixel_sizes_by_sample[sample] = pixel_size

                    if is_new:
                        new_samples.append(sample)

                        p25, p50, p75, p99 = np.nanpercentile(matrix, [25, 50, 75, 99])
                        iqr = p75 - p25
                        mean = np.nanmean(matrix)
                        percentiles.append((sample, p25, p50, p75, p99))
                        iqrs.append((sample, iqr))
                        means.append((sample, mean))

                        plt.figure(figsize=(10, 6))
                        plt.hist(matrix.flatten(), bins=50, range=(0, np.nanpercentile(matrix, 99)))
                        plt.title(f"Histogram for {sample}")
                        plt.xlabel("Value")
                        plt.ylabel("Frequency")
                        hist_path = os.path.join(self.output_dir, elem_out, 'Histograms', f"{sample}_histogram.png")
                        os.makedirs(os.path.dirname(hist_path), exist_ok=True)
                        plt.savefig(hist_path)
                        plt.close()

                        if hasattr(self, 'progress_table') and self.progress_table:
                            self.update_sample_element_progress(sample, element, 'partial')
                            self.update_progress_table()

                if hasattr(self, 'batch_progress_bar'):
                    self.batch_progress_bar['value'] = (idx / num_files) * 100
                if hasattr(self, 'batch_progress_label'):
                    self.batch_progress_label.config(text=f"Sample {idx} of {num_files}: {display_name}")
                self.master.update()

            self._report_repeated_pixels(loaded_samples, repeated_pixels)

            # Merge new statistics with existing ones (folder workflow only)
            if self.hdf5_session_path:
                percentiles_df = pd.DataFrame(percentiles, columns=['Sample', '25th Percentile', '50th Percentile', '75th Percentile', '99th Percentile'])
                iqr_df = pd.DataFrame(iqrs, columns=['Sample', 'IQR'])
                mean_df = pd.DataFrame(means, columns=['Sample', 'Mean'])
                stats_df = percentiles_df.merge(iqr_df, on='Sample').merge(mean_df, on='Sample')
                stats_df['Alias'] = stats_df['Sample'].map(lambda s: self.sample_aliases.get(s, s))
                stats_df = stats_df.map(lambda x: float(f"{x:.5g}") if isinstance(x, (int, float)) else x)
                os.makedirs(os.path.dirname(stats_path), exist_ok=True)
                stats_df.to_csv(stats_path, index=False)
            elif existing_stats_df is not None and new_samples:
                # Create new statistics DataFrame
                new_percentiles_df = pd.DataFrame(percentiles, columns=['Sample', '25th Percentile', '50th Percentile', '75th Percentile', '99th Percentile'])
                new_iqr_df = pd.DataFrame(iqrs, columns=['Sample', 'IQR'])
                new_mean_df = pd.DataFrame(means, columns=['Sample', 'Mean'])
                new_stats_df = new_percentiles_df.merge(new_iqr_df, on='Sample').merge(new_mean_df, on='Sample')
                # Attach aliases for new samples
                new_stats_df['Alias'] = new_stats_df['Sample'].map(lambda s: self.sample_aliases.get(s, s))

                # Ensure existing stats have Alias column as well
                if 'Alias' not in existing_stats_df.columns:
                    existing_stats_df['Alias'] = existing_stats_df['Sample'].map(lambda s: self.sample_aliases.get(s, s))

                # Combine with existing
                stats_df = pd.concat([existing_stats_df, new_stats_df], ignore_index=True)

                # Round statistics and save
                stats_df = stats_df.map(lambda x: float(f"{x:.5g}") if isinstance(x, (int, float)) else x)
                os.makedirs(os.path.dirname(stats_path), exist_ok=True)
                stats_df.to_csv(stats_path, index=False)
            elif existing_stats_df is not None:
                # No new samples, use existing (don't need to recalculate or save)
                stats_df = existing_stats_df
                self.log_print(f"✓ Using existing statistics for {len(existing_samples)} sample(s)")
            else:
                # No existing stats, create new
                percentiles_df = pd.DataFrame(percentiles, columns=['Sample', '25th Percentile', '50th Percentile', '75th Percentile', '99th Percentile'])
                iqr_df = pd.DataFrame(iqrs, columns=['Sample', 'IQR'])
                mean_df = pd.DataFrame(means, columns=['Sample', 'Mean'])
                stats_df = percentiles_df.merge(iqr_df, on='Sample').merge(mean_df, on='Sample')
                # Attach aliases column
                stats_df['Alias'] = stats_df['Sample'].map(lambda s: self.sample_aliases.get(s, s))

                # Round statistics and save
                stats_df = stats_df.map(lambda x: float(f"{x:.5g}") if isinstance(x, (int, float)) else x)
                os.makedirs(os.path.dirname(stats_path), exist_ok=True)
                stats_df.to_csv(stats_path, index=False)

            # Update statistics table display
            self.update_statistics_table(stats_df)

            # Update progress table
            if hasattr(self, 'progress_table') and self.progress_table:
                self._check_existing_progress()
                self.update_progress_table()

            self.set_status("Idle")
            self.log_print("Status: Idle - Statistics calculation complete.")

            # Drop any previous preview so scale_max updates cannot auto-render a composite,
            # and so Save cannot export an image from a different element.
            self._clear_preview_state()

            # Set scale_max based on 99th percentile of ALL data (existing + new)
            overall_99th = np.nanpercentile(np.hstack([m.flatten() for m in self.matrices]), 99)
            self.scale_max.set(round(overall_99th,3))
            self.log_print(f"Scale max set to {self.scale_max.get():.2f} based on overall 99th percentile (all {len(self.matrices)} sample(s))")

            # Update progress table - mark as partial (histograms and stats done)
            element = self.element.get()
            for sample in self.labels:
                self.update_sample_element_progress(sample, element, 'partial')

            # Update progress table display
            if hasattr(self, 'progress_table') and self.progress_table:
                self._check_existing_progress()
                self.update_progress_table()

            self._update_save_matrix_button_state()
        finally:
            self._stats_calculating = False
            if hasattr(self, 'summarize_btn'):
                self.summarize_btn.config(state=tk.NORMAL)
            if hasattr(self, 'batch_progress_bar'):
                self.batch_progress_bar['value'] = 100
            if hasattr(self, 'batch_progress_label'):
                notices = [
                    f"{sample}: {factor} cells per pixel detected"
                    for sample, factor in getattr(self, "cells_per_pixel_by_sample", {}).items()
                ]
                self.batch_progress_label.config(text="; ".join(notices) if notices else "Complete")

    def _sample_aliases_path(self):
        """Return path to the CSV that stores global sample aliases for this output directory."""
        return os.path.join(self.output_dir, "sample_aliases.csv")

    def _load_sample_aliases(self):
        """Load sample aliases from CSV if present."""
        path = self._sample_aliases_path()
        if not path or not os.path.exists(path):
            return
        try:
            df = pd.read_csv(path)
            if 'Sample' in df.columns and 'Alias' in df.columns:
                for _, row in df[['Sample', 'Alias']].dropna().iterrows():
                    sample = str(row['Sample'])
                    alias = str(row['Alias']).strip()
                    if alias and alias != sample:
                        self.sample_aliases[sample] = alias
        except Exception as e:
            self.log_print(f"⚠️ Could not load sample aliases: {e}")

    def _save_sample_aliases(self):
        """Persist current sample aliases to CSV."""
        path = self._sample_aliases_path()
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if not self.sample_aliases:
                # If there are no aliases, avoid writing an empty file
                if os.path.exists(path):
                    try:
                        os.remove(path)
                    except Exception:
                        pass
                return
            data = [{'Sample': s, 'Alias': a} for s, a in sorted(self.sample_aliases.items()) if a]
            if not data:
                return
            df = pd.DataFrame(data)
            df.to_csv(path, index=False)
        except Exception as e:
            self.log_print(f"⚠️ Could not save sample aliases: {e}")

    def show_preview_window(self):
        """Display the preview image in a separate window."""
        if not hasattr(self, 'preview_image') or self.preview_image is None:
            return
        
        # Close existing preview window if open
        if self.preview_window is not None and self.preview_window.winfo_exists():
            self.preview_window.destroy()
        
        # Create new preview window
        self.preview_window = tk.Toplevel(self.master)
        element = self.element.get()
        self.preview_window.title(f"Composite Preview - {element}")
        
        # Make window resizable
        self.preview_window.resizable(True, True)
        
        # Get image dimensions
        img_width, img_height = self.preview_image.size
        
        # Set window size to fit image (with some padding), but cap at screen size
        screen_width = self.master.winfo_screenwidth()
        screen_height = self.master.winfo_screenheight()
        
        # Scale down if image is larger than 90% of screen
        max_width = int(screen_width * 0.9)
        max_height = int(screen_height * 0.9)
        
        if img_width > max_width or img_height > max_height:
            # Calculate scaling factor
            scale_w = max_width / img_width
            scale_h = max_height / img_height
            scale = min(scale_w, scale_h)
            display_width = int(img_width * scale)
            display_height = int(img_height * scale)
        else:
            display_width = img_width
            display_height = img_height
        
        # Set window geometry (add padding for window chrome and control panel)
        control_panel_height = 100  # Space for controls at bottom
        window_width = display_width + 20
        window_height = display_height + 40 + control_panel_height
        
        # Set minimum size to ensure controls are always visible
        self.preview_window.minsize(400, 300)
        
        # Set initial geometry
        self.preview_window.geometry(f"{window_width}x{window_height}")
        
        # Center the window on screen
        x = (screen_width - window_width) // 2
        y = (screen_height - window_height) // 2
        self.preview_window.geometry(f"{window_width}x{window_height}+{x}+{y}")
        
        # Create frame for the image
        preview_frame = tk.Frame(self.preview_window)
        preview_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # Create label to display image (store reference for updates)
        # Start with empty label, will be populated after window is laid out
        self.preview_window_label = tk.Label(preview_frame)
        self.preview_window_label.pack(fill=tk.BOTH, expand=True)
        
        # Add info label
        info_label = tk.Label(preview_frame, 
                             text=f"{element} Composite - {img_width}x{img_height} pixels",
                             font=("Arial", 9), foreground="gray")
        info_label.pack(pady=(5, 0))
        
        # Create minimal control panel at bottom
        control_panel = tk.Frame(self.preview_window, bg='#f0f0f0', relief=tk.RAISED, borderwidth=1)
        control_panel.pack(fill=tk.X, side=tk.BOTTOM, padx=0, pady=0)
        
        # Left side: show current font size (set in Fonts group)
        font_frame = tk.Frame(control_panel, bg='#f0f0f0')
        font_frame.pack(side=tk.LEFT, padx=10, pady=8)
        tk.Label(font_frame, text="Element label (Label font size):", font=("Arial", 9), bg='#f0f0f0').pack(side=tk.LEFT, padx=(0, 5))
        font_value_label = tk.Label(font_frame, text=f"{self._pt_from_font(self.element_label_font, 16)} pt", font=("Arial", 9), bg='#f0f0f0', width=4)
        font_value_label.pack(side=tk.LEFT)
        
        # Right side: Save button
        button_frame = tk.Frame(control_panel, bg='#f0f0f0')
        button_frame.pack(side=tk.RIGHT, padx=10, pady=8)
        
        # Save Composite button with icon
        save_icon = self.button_icons.get('save')
        if save_icon:
            save_btn = tk.Button(button_frame, image=save_icon, 
                               command=self.save_composite,
                               padx=2, pady=8, bg="#4CAF50", fg="black", relief='raised',
                               activebackground='#45a049')
            save_btn.image = save_icon  # Keep reference
        else:
            save_btn = tk.Button(button_frame, text="💾", 
                                command=self.save_composite,
                                padx=2, pady=8, bg="#4CAF50", fg="black", relief='raised')
        save_btn.pack(side=tk.LEFT)
        
        # Handle window close
        self.preview_window.protocol("WM_DELETE_WINDOW", self._close_preview_window)
        
        # Bind resize event to update image size
        self.preview_window.bind("<Configure>", self._on_preview_window_resize)
        
        # Force window update and then set initial image size after layout is complete
        self.preview_window.update_idletasks()
        self.preview_window.after(10, self._update_preview_window_image)
    
    def _on_preview_window_resize(self, event):
        """Handle resize events for the preview window."""
        # Only update if this is the preview window being resized (not other widgets)
        if event.widget != self.preview_window:
            return
        
        # Throttle resize updates to avoid excessive redraws
        if not hasattr(self, '_preview_resize_time'):
            self._preview_resize_time = time.time()
        
        current_time = time.time()
        if current_time - self._preview_resize_time < 0.1:  # Max 10 updates per second
            return
        self._preview_resize_time = current_time
        
        # Update the image to fit the new window size
        self._update_preview_window_image()
    
    def _update_preview_window_image(self):
        """Update the image displayed in the preview window without recreating the window."""
        if not hasattr(self, 'preview_window_label') or self.preview_window_label is None:
            return
        
        if not hasattr(self, 'preview_image') or self.preview_image is None:
            return
        
        # Get available space from the preview frame (parent of the label)
        if hasattr(self, 'preview_window') and self.preview_window.winfo_exists():
            # Get the frame that contains the label
            preview_frame = self.preview_window_label.master
            # Force update to get accurate dimensions
            preview_frame.update_idletasks()
            frame_width = preview_frame.winfo_width()
            frame_height = preview_frame.winfo_height()
            
            # Account for padding (10px on each side) and info label space (~30px)
            available_width = max(100, frame_width - 20)  # Subtract padding
            available_height = max(100, frame_height - 50)  # Subtract padding and info label space
        else:
            available_width = 400
            available_height = 300
        
        # Get original image dimensions
        img_width, img_height = self.preview_image.size
        
        # Calculate aspect ratios
        img_aspect = img_width / img_height
        available_aspect = available_width / available_height
        
        # Resize to fit available space while maintaining aspect ratio
        if available_aspect > img_aspect:
            # Available space is wider - fit to height
            display_height = available_height
            display_width = int(display_height * img_aspect)
        else:
            # Available space is taller - fit to width
            display_width = available_width
            display_height = int(display_width / img_aspect)
        
        # Ensure minimum size
        display_width = max(100, display_width)
        display_height = max(100, display_height)
        
        # Resize and update image
        display_image = self.preview_image.resize((display_width, display_height), Image.LANCZOS)
        tk_image = ImageTk.PhotoImage(display_image)
        self.preview_window_label.config(image=tk_image)
        self.preview_window_label.image = tk_image  # Keep reference
    
    def _close_preview_window(self):
        """Close the preview window."""
        if self.preview_window:
            self.preview_window.destroy()
            self.preview_window = None
            self.preview_window_label = None
    
    def preview_composite(self):
        try:
            self.generate_composite(preview=True)
            # Track which element+unit was last previewed for safety validation
            self._last_previewed_element_unit = self.get_element_output_subdir()
            self.set_status("Idle")
            self.log_print("Status: Idle - Preview generated.")
        except Exception as e:
            self.set_status("Idle")
            self.log_print(f"❌ Error generating preview: {e}")

    def _update_save_matrix_button_state(self):
        """Disable Save Composite Matrix when no data or when multiple pixel sizes (saved file has no per-panel scale)."""
        if not hasattr(self, 'save_matrix_btn') or not self.save_matrix_btn.winfo_exists():
            return
        no_data = not getattr(self, 'matrices', None) or len(self.matrices) == 0
        multiple_sizes = self.use_custom_pixel_sizes.get()
        self.save_matrix_btn.config(state=tk.DISABLED if (no_data or multiple_sizes) else tk.NORMAL)

    def save_composite_matrix(self):
        """Save a composite matrix file that can be opened in muaddata for polygon selection.
        Output is a grid of matrices (with NaN padding/separators); pixel size is not stored in the file."""
        if not self.matrices:
            custom_dialogs.showerror(self.master, "Error", "No data loaded. Please load data first.")
            return

        self._order_panels_by_alias()
        
        self.set_status("Busy")
        self.log_print("Status: Busy - Creating composite matrix...")
        
        element = self.element.get()
        n = len(self.matrices)
        rows = self._composite_row_count(n)
        cols = math.ceil(n / rows)
        
        # Find maximum dimensions
        max_height = max(m.shape[0] for m in self.matrices)
        max_width = max(m.shape[1] for m in self.matrices)
        
        # Pad all matrices to the same size (pad with NaN)
        padded_matrices = []
        for matrix in self.matrices:
            h, w = matrix.shape
            pad_h = max_height - h
            pad_w = max_width - w
            # Pad on bottom and right with NaN
            padded = np.pad(matrix, ((0, pad_h), (0, pad_w)), mode='constant', constant_values=np.nan)
            padded_matrices.append(padded)
        
        # Create separator (row and column of NaN)
        separator_row = np.full((1, max_width), np.nan)
        separator_col = np.full((max_height, 1), np.nan)
        
        # Arrange matrices in grid with separators
        composite_rows = []
        for r in range(rows):
            row_matrices = []
            for c in range(cols):
                idx = r * cols + c
                if idx < len(padded_matrices):
                    row_matrices.append(padded_matrices[idx])
                else:
                    # Empty cell - fill with NaN
                    row_matrices.append(np.full((max_height, max_width), np.nan))
                # Add column separator between matrices (except last)
                if c < cols - 1:
                    row_matrices.append(separator_col)
            
            # Combine matrices in this row horizontally
            if row_matrices:
                row_composite = np.hstack(row_matrices)
                composite_rows.append(row_composite)
                # Add row separator between rows (except last)
                if r < rows - 1:
                    separator_row_full = np.full((1, row_composite.shape[1]), np.nan)
                    composite_rows.append(separator_row_full)
        
        # Combine all rows vertically
        composite_matrix = np.vstack(composite_rows) if composite_rows else np.array([])
        
        # Ask user for save location
        elem_out = self.get_element_output_subdir()
        default_name = f"{elem_out}_composite_matrix.xlsx"
        save_path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[
                ("Excel files", "*.xlsx"),
                ("CSV files", "*.csv")
            ],
            initialfile=default_name,
            initialdir=self.output_dir if self.output_dir else "."
        )
        
        if save_path:
            try:
                if save_path.endswith('.xlsx'):
                    df = pd.DataFrame(composite_matrix)
                    df.to_excel(save_path, header=False, index=False)
                elif save_path.endswith('.csv'):
                    df = pd.DataFrame(composite_matrix)
                    df.to_csv(save_path, header=False, index=False)
                
                self.log_print(f"✓ Composite matrix saved: {os.path.basename(save_path)}")
                self.log_print(f"  Shape: {composite_matrix.shape} (arranged as {rows} rows × {cols} cols)")
                self.log_print(f"  You can now open this file in Muad'Data for polygon selection!")
                custom_dialogs.showinfo(self.master, "Saved", 
                                  f"Composite matrix saved successfully!\n\n"
                                  f"File: {os.path.basename(save_path)}\n"
                                  f"Shape: {composite_matrix.shape}\n"
                                  f"Layout: {rows} rows × {cols} columns\n\n"
                                  f"You can now open this file in Muad'Data's\n"
                                  f"Element Viewer tab for polygon selection.")
                
            except Exception as e:
                custom_dialogs.showerror(self.master, "Save Error", f"Failed to save composite matrix:\n{str(e)}")
                self.log_print(f"❌ Error saving composite matrix: {e}")
        
        self.set_status("Idle")
    
    def save_composite(self):
        self.set_status("Busy")
        self.log_print("Status: Busy - Saving composite...")
        if self.preview_file:
            # Additional safety: Warn user if they're saving a preview that might be from a different element
            elem_out = self.get_element_output_subdir()
            last_key = getattr(self, '_last_previewed_element_unit', None)
            if last_key != elem_out:
                result = custom_dialogs.askyesno(self.master, "Potential Misidentification Warning", 
                    f"Warning: The preview image may be from a different element/unit than the currently selected '{elem_out}'. "
                    f"Do you want to proceed with saving? (It's recommended to generate a new preview first.)")
                if not result:
                    self.log_print("Save cancelled by user due to potential misidentification.")
                    return
            
            out_path = os.path.join(self.output_dir, elem_out, self._composite_filename(elem_out))
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            
            # Save the modified preview image (which includes element labels if added)
            if hasattr(self, 'preview_image'):
                self._save_export_image(self.preview_image, out_path)
            else:
                # Fallback to moving the original file if preview_image is not available
                shutil.move(self.preview_file, out_path)
            
            # Clean up the temporary file
            if os.path.exists(self.preview_file):
                os.remove(self.preview_file)
            self.preview_file = None
            
            # Update progress table - mark as complete
            element = self.element.get()
            for sample in self.labels:
                self.update_sample_element_progress(sample, element, 'complete')
            
            # Update progress table display
            if hasattr(self, 'progress_table') and self.progress_table:
                self._check_existing_progress()
                self.update_progress_table()
            
            self.set_status("Idle")
            self.log_print("Status: Idle - Composite saved.")
        else:
            self.generate_composite(preview=False)

    def _layout_setting_text(self):
        """Describe the Layout panel setting used by preview, save, and batch."""
        if getattr(self, "use_best_layout", None) and self.use_best_layout.get():
            return "best layout (auto rows)"
        rows = int(self.num_rows.get())
        if rows < 1:
            raise ValueError("Rows must be at least 1")
        return f"{rows} rows"

    def _composite_row_count(self, n, override_rows=None):
        """Rows for a composite: an explicit override, best layout, or the Rows field."""
        if n <= 0:
            return 1
        if override_rows is not None:
            return max(1, min(int(override_rows), n))
        if getattr(self, "use_best_layout", None) and self.use_best_layout.get():
            return self._best_composite_rows(n)
        rows = int(self.num_rows.get())
        if rows < 1:
            raise ValueError("Rows must be at least 1")
        return min(rows, n)

    def _best_composite_rows(self, n):
        """Return the number of rows that minimizes empty cells, then favors a square-ish grid."""
        if n <= 0:
            return 1
        if n == 1:
            return 1
        best_rows = 1
        best_empty = n - 1
        best_diff = n - 1  # |rows - cols|
        for r in range(1, n + 1):
            c = math.ceil(n / r)
            empty = r * c - n
            diff = abs(r - c)
            if empty < best_empty or (empty == best_empty and diff < best_diff):
                best_empty = empty
                best_diff = diff
                best_rows = r
        return best_rows

    def _build_overlay_image(
        self,
        base_image,
        tight_bbox,
        image_positions,
        scale_bar_pos,
        last_ax_width_fig,
        labels,
        show_labels,
        font_size_pt,
        text_color,
        scale_bar_um,
        scale_bar_caption,
        frame_width_um,
        draw_scale_bar=True,
        scale_bar_font_pt=10,
        draw_element_label=False,
        element_label_text="",
        element_label_font_pt=16,
        draw_credit=False,
        credit_text="",
        credit_font_pt=8,
        overlay_font_family="Arial",
        dpi=300,
    ):
        """
        Draw a single overlay: sample names, scale bar, and element label in base-image pixel coordinates.
        All annotations share the same layer and the same pt→pixel scaling (font_pt * dpi / 72).
        Returns RGBA PIL Image same size as base_image.
        """
        W, H = base_image.size
        bx0, by0 = getattr(tight_bbox, "x0", 0), getattr(tight_bbox, "y0", 0)
        bx1, by1 = getattr(tight_bbox, "x1", 1), getattr(tight_bbox, "y1", 1)
        bw = bx1 - bx0
        bh = by1 - by0

        def fig_to_pixel(fx, fy):
            px = (fx - bx0) / bw * W if bw else 0
            py = (by0 + bh - fy) / bh * H if bh else 0  # fig y: bottom=0, image y: top=0
            return (int(round(px)), int(round(py)))

        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        fill = (255, 255, 255) if text_color == "white" else (0, 0, 0)
        font_size_px = max(10, int(font_size_pt * dpi / 72))

        font = self._load_overlay_font(overlay_font_family, font_size_px, bold=True)

        if show_labels and labels and len(image_positions) == len(labels):
            for (x0, y0, w, h), label in zip(image_positions, labels):
                cx_fig = x0 + w * 0.5
                top_fig = y0 + h
                cx_px, top_px = fig_to_pixel(cx_fig, top_fig)
                draw.text((cx_px, top_px), label, fill=fill, font=font, anchor="mb")

        if (
            draw_scale_bar
            and frame_width_um
            and frame_width_um > 0
            and last_ax_width_fig
            and scale_bar_um
            and scale_bar_um > 0
        ):
            # The axes width is the shared frame, so this length is the same specimen scale on every panel.
            bar_length_px = (float(scale_bar_um) / float(frame_width_um)) * (last_ax_width_fig / bw) * W if bw else 0
            bar_length_px = max(1, int(round(bar_length_px)))
            sx0, sy0 = scale_bar_pos.x0, scale_bar_pos.y0
            sw, sh = scale_bar_pos.width, scale_bar_pos.height
            cx_fig = sx0 + sw * 0.5
            cy_fig = sy0 + sh * 0.5
            cx_px, cy_px = fig_to_pixel(cx_fig, cy_fig)
            span = self._scale_bar_span_px(cx_px, bar_length_px, W)
            label_lines = [f"{scale_bar_um:.0f} µm"]
            if scale_bar_caption:
                label_lines.append(scale_bar_caption)
            scale_bar_font_px = max(8, int(scale_bar_font_pt * dpi / 72))
            small_font = self._load_overlay_font(overlay_font_family, scale_bar_font_px, bold=False)
            if span is None:
                self.log_print(
                    f"Scale bar of {float(scale_bar_um):g} µm is wider than the figure, so it was not drawn."
                )
                label_x = cx_px
            else:
                x1, x2 = span
                draw.line([(x1, cy_px), (x2, cy_px)], fill=fill, width=max(2, int(3 * dpi / 150)))
                label_x = (x1 + x2) / 2.0
            draw.text((label_x, cy_px + 12), "\n".join(label_lines), fill=fill, font=small_font, anchor="mt")

        # Element label: same layer, same pt→pixel scaling (so size matches other annotations)
        if draw_element_label and element_label_text:
            el_font_pt = max(6, min(72, element_label_font_pt))
            el_font_px = max(8, int(el_font_pt * dpi / 72))
            el_font = self._load_overlay_font(overlay_font_family, el_font_px, bold=True)
            x_el, y_el = 50, H - 50
            draw.text((x_el, y_el), element_label_text, fill=fill, font=el_font, anchor="lb")

        # Optional credit / grant text in lower-right corner (subtle, not bright white)
        if draw_credit and credit_text:
            cr_font_pt = max(6, min(48, credit_font_pt))
            cr_font_px = max(6, int(cr_font_pt * dpi / 72))
            cr_font = self._load_overlay_font(overlay_font_family, cr_font_px, bold=False)
            margin = max(10, int(12 * dpi / 150))
            x_cr = W - margin
            y_cr = H - margin
            # Subtle mid-gray so it doesn't compete with data
            credit_color = "#666666"
            try:
                draw.text((x_cr, y_cr), credit_text, fill=credit_color, font=cr_font, anchor="rd")
            except Exception:
                draw.text((x_cr - 5, y_cr - 5), credit_text, fill=credit_color, font=cr_font)

        return overlay

    def generate_composite(self, preview=False, override_rows=None):
        if not self.matrices:
            self.log_print("⚠️ No data loaded.")
            return

        self._order_panels_by_alias()

        # Ensure font dropdowns have committed their value to the variables (readonly Combobox updates on focus out)
        self.master.update_idletasks()
        self.set_status("Busy")
        if preview:
            self.log_print("Status: Busy - Generating preview...")
        else:
            self.log_print("Status: Busy - Generating composite...")

        # Downsample large sets for speed. Pixel size is scaled with the block factor,
        # so every panel still shares one micron frame no matter the row count.
        use_downsampling = len(self.matrices) > 10
        panels, frame_w, frame_h = self._prepare_shared_scale_panels(
            self.matrices, self.labels, use_downsampling
        )
        for panel in panels:
            cells = self._cells_per_pixel_factor(panel["label"])
            if cells > 1:
                spot = panel["pixel_dx"] * cells
                self.log_print(
                    f"{panel['label']}: drawn at {panel['pixel_dx']:.2f} µm per cell ({spot:.2f} / {cells})"
                )
        if use_downsampling and any(panel["factor"] > 1 for panel in panels):
            self.log_print(
                "Large matrices were downsampled for display. Each specimen stays on the shared micron scale."
            )

        n = len(self.matrices)
        rows = self._composite_row_count(n, override_rows)
        cols = math.ceil(n / rows)
        self.log_print(f"Composite layout: {rows} rows × {cols} columns")
        fig = plt.figure(figsize=(4 * cols + 1, 4 * rows))
        gs = fig.add_gridspec(rows, cols + 1, width_ratios=[1] * cols + [0.2])
        axs = np.empty((rows, cols + 1), dtype=object)
        for r in range(rows):
            for c in range(cols):
                axs[r, c] = fig.add_subplot(gs[r, c])
        for r in range(rows - 1):
            axs[r, cols] = fig.add_subplot(gs[r, cols])
        inner_gs = gs[rows - 1, cols].subgridspec(2, 1, height_ratios=[3.5, 1], hspace=0.15)
        color_bar_ax = fig.add_subplot(inner_gs[0, 0])
        scale_bar_ax = fig.add_subplot(inner_gs[1, 0])
        axs[rows - 1, cols] = color_bar_ax
        cmap = matplotlib.colormaps.get_cmap(self.color_scheme.get()).copy()

        scale_max = self.scale_max.get()

        if self.use_log.get():
            norm = self.pseudolog_norm(vmin=1, vmax=scale_max)
        else:
            norm = Normalize(vmin=0, vmax=scale_max)

        bg_color, text_color = self._resolve_export_background(cmap)
        fig.patch.set_facecolor(bg_color)
        cmap.set_bad(color=bg_color)

        percentiles = []
        iqrs = []
        means = []

        im = None
        show_subplot_label = str(self.sample_name_font.get()).strip() != "(None)"
        font_size = self._pt_from_font(self.sample_name_font, 12) if show_subplot_label else 12  # overlay + subtitles

        for i, panel in enumerate(panels):
            matrix = panel["matrix"]
            label = panel["label"]
            if preview:
                self.log_print(f"   📊 Generating subplot {i+1}/{len(self.labels)}: {label}")
            r, c = i // cols, i % cols
            ax = axs[r, c]

            im = self._draw_matrix_on_frame(
                ax, matrix, panel["dx"], panel["dy"], frame_w, frame_h, cmap, norm
            )
            if show_subplot_label:
                # Sample names go on overlay layer (for future editing); keep title empty in base
                ax.set_title("", color=text_color, fontsize=font_size)
                if self.use_custom_pixel_sizes.get():
                    pixel_label = f"{int(round(panel['pixel_dx']))} µm/px"
                    subtitle_size = (font_size - 2) if font_size else 9
                    subtitle_size = max(subtitle_size, 8)
                    ax.text(
                        0.5,
                        -0.08,
                        pixel_label,
                        transform=ax.transAxes,
                        ha='center',
                        va='top',
                        color=text_color,
                        fontsize=subtitle_size
                    )
            else:
                ax.set_title("", color=text_color)
            ax.axis('off')
            ax.set_facecolor(bg_color)

            # Save individual subplot on the same micron frame as the composite
            elem_out = self.get_element_output_subdir()
            subplot_path = os.path.join(self.output_dir, elem_out, 'subplots', f"{label}.png")
            os.makedirs(os.path.dirname(subplot_path), exist_ok=True)
            self._save_canonical_subplot(
                subplot_path,
                matrix,
                label,
                cmap,
                norm,
                bg_color,
                text_color,
                panel["dx"],
                panel["dy"],
                frame_w,
                frame_h,
                font_size,
                show_subplot_label,
            )

            # Statistics stay on the original matrix. The display copy may be downsampled.
            original = self.matrices[i]
            p25, p50, p75, p99 = np.nanpercentile(original, [25, 50, 75, 99])
            iqr = p75 - p25
            mean = np.nanmean(original)
            percentiles.append((label, p25, p50, p75, p99))
            iqrs.append((label, iqr))
            means.append((label, mean))

        # Every image axes uses the shared frame, so any panel can calibrate the scale bar.
        scale_ax = axs[0, 0]

        color_bar_ax.set_facecolor(bg_color)
        # Do not call axis('off') here so color bar tick labels (units) remain visible

        # Add color bar to its dedicated axes (top of right column)
        cbar_pt = self._pt_from_font(self.color_bar_font, 10)
        cbar = plt.colorbar(im, cax=color_bar_ax, orientation='vertical')
        cbar.ax.yaxis.set_tick_params(color=text_color, labelsize=cbar_pt)
        cbar.outline.set_edgecolor(text_color)
        plt.setp(plt.getp(cbar.ax.axes, 'yticklabels'), color=text_color)
        offset_text = cbar.ax.yaxis.get_offset_text()
        if offset_text:
            offset_text.set_color(text_color)
        # Units label above color bar (ppm, CPS, or counts)
        if getattr(self, 'current_element_unit', None):
            u = self.current_element_unit
            units_label = 'ppm' if u == 'ppm' else ('CPS' if u == 'CPS' else 'counts')
            cbar.set_label(units_label, color=text_color, fontsize=cbar_pt)

        # The scale bar is a length on the shared frame, so it matches every specimen.
        scale_bar_um = self.scale_bar_length_um.get()
        scale_bar_caption = None

        # Scale bar and sample names drawn on overlay layer (same coords as base; locked together)
        scale_bar_ax.set_facecolor(bg_color)
        scale_bar_ax.axis('off')

        # Set background color and hide axes for image cells only (keep color bar labels visible)
        for ax in axs.flat:
            ax.set_facecolor(bg_color)
            if ax is not color_bar_ax:
                ax.axis('off')
        
        # Create standalone colorbar figure
        colorbar_fig, colorbar_ax = plt.subplots(figsize=(1, 4))
        colorbar_fig.patch.set_alpha(0.0)
        colorbar_ax.set_facecolor('none')

        # Re-create colorbar and apply styles again
        export_cbar = plt.colorbar(im, cax=colorbar_ax, orientation='vertical')

        # Reapply tick and outline styling (use same font size as main color bar)
        export_cbar.ax.yaxis.set_tick_params(color=text_color, labelsize=cbar_pt)
        export_cbar.outline.set_edgecolor(text_color)
        plt.setp(plt.getp(export_cbar.ax.axes, 'yticklabels'), color=text_color)
        # Set color for scientific notation offset label (e.g., "1e7")
        export_offset_text = export_cbar.ax.yaxis.get_offset_text()
        if export_offset_text:
            export_offset_text.set_color(text_color)
        if getattr(self, 'current_element_unit', None):
            u = self.current_element_unit
            units_label = 'ppm' if u == 'ppm' else ('CPS' if u == 'CPS' else 'counts')
            export_cbar.set_label(units_label, color=text_color, fontsize=cbar_pt)

        # Save
        elem_out = self.get_element_output_subdir()
        colorbar_path = os.path.join(self.output_dir, elem_out, f"{elem_out}_colorbar.png")
        colorbar_fig.savefig(colorbar_path, dpi=300, bbox_inches='tight', transparent=True)
        plt.close(colorbar_fig)

        # Overlay layer: sample names + scale bar (same coordinate system as base; locked together)
        # Draw first so equal-aspect axes have their final boxes, then map figure coords 1:1 to pixels.
        fig.canvas.draw()
        image_positions = [
            (axs[i // cols, i % cols].get_position().x0, axs[i // cols, i % cols].get_position().y0,
             axs[i // cols, i % cols].get_position().width, axs[i // cols, i % cols].get_position().height)
            for i in range(len(self.labels))
        ]
        scale_bar_pos = scale_bar_ax.get_position()
        last_ax_width_fig = scale_ax.get_position().width
        dpi = 300
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=dpi, facecolor=fig.get_facecolor())
        plt.close(fig)
        buf.seek(0)
        base_image = Image.open(buf).convert("RGB")
        # Element label: same overlay layer, same pt→pixel scaling
        el_val = self._get_element_label_font_value()
        draw_element_label = el_val != "(None)"
        element_label_text = ""
        if draw_element_label:
            element_name = self.element.get()
            units = "ppm"
            for file in self._iter_matrix_files(self.input_dir or ""):
                parsed = self.parse_matrix_filename(file)
                if parsed:
                    _, el, unit_type = parsed
                    if el == element_name:
                        units = "ppm" if unit_type == "ppm" else ("CPS" if unit_type == "CPS" else "counts")
                        break
            element_label_text = f"{element_name} ({units})"
        element_label_font_pt = self._pt_from_font_str(el_val, 16) if draw_element_label else 16
        # Optional credit / grant text in lower-right corner (opt-in)
        credit_text = (self.credit_text.get() or "").strip()
        draw_credit = bool(self.add_credit_to_exports.get() and credit_text)
        # Use full figure as bbox so (0,0)-(1,1) figure coords map to (0,0)-(W,H) pixels
        full_fig_bbox = type("Bbox", (), {"x0": 0, "y0": 0, "x1": 1, "y1": 1})()
        # Use aliases (if defined) for overlay labels; fall back to raw sample IDs
        overlay_labels = [self.sample_aliases.get(s, s) for s in self.labels]
        overlay = self._build_overlay_image(
            base_image,
            full_fig_bbox,
            image_positions,
            scale_bar_pos,
            last_ax_width_fig,
            overlay_labels,
            show_subplot_label,
            font_size if font_size is not None else 12,
            text_color,
            scale_bar_um,
            scale_bar_caption,
            frame_w,
            draw_scale_bar=str(self.scale_bar_font.get()).strip() != "(None)",
            scale_bar_font_pt=self._pt_from_font(self.scale_bar_font, 10),
            draw_element_label=draw_element_label,
            element_label_text=element_label_text,
            element_label_font_pt=element_label_font_pt,
            draw_credit=draw_credit,
            credit_text=credit_text,
            credit_font_pt=8,
            overlay_font_family=self.overlay_font_family.get(),
            dpi=dpi,
        )
        composited = Image.alpha_composite(base_image.convert("RGBA"), overlay).convert("RGB")

        # Store for future editing of sample names (redraw overlay only)
        self._base_preview_image = base_image
        self._overlay_sample_names = list(overlay_labels)

        if preview:
            self.preview_image = composited.copy()
            self.original_preview_image = self.preview_image.copy()
            self.preview_file = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
            self.preview_image.save(self.preview_file)
            # Mark preview as matching the currently selected element/unit (Save safety check)
            self._last_previewed_element_unit = self.get_element_output_subdir()

            # Update preview in the Preview tab
            self.update_preview_image()

            # Switch to Preview tab to show the preview
            self.tabs.select(1)  # Index 1 is the Preview & Export tab
            self.set_status("Idle")
        else:
            elem_out = self.get_element_output_subdir()
            out_path = os.path.join(self.output_dir, elem_out, self._composite_filename(elem_out))
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            self._save_export_image(composited, out_path)
            
            # Update progress table - mark as complete
            unit_type = self.unit.get() or 'ppm'
            for sample in self.labels:
                self.update_sample_element_progress(sample, self.element.get(), unit_type)
            
            # Update progress table display
            if hasattr(self, 'progress_table') and self.progress_table:
                self._check_existing_progress()
                self.update_progress_table()

            # Save percentiles, IQR, and mean table (including aliases)
            percentiles_df = pd.DataFrame(percentiles, columns=['Sample', '25th Percentile', '50th Percentile', '75th Percentile', '99th Percentile'])
            iqr_df = pd.DataFrame(iqrs, columns=['Sample', 'IQR'])
            mean_df = pd.DataFrame(means, columns=['Sample', 'Mean'])
            stats_df = percentiles_df.merge(iqr_df, on='Sample').merge(mean_df, on='Sample')
            stats_df['Alias'] = stats_df['Sample'].map(lambda s: self.sample_aliases.get(s, s))
            stats_path = os.path.join(self.output_dir, elem_out, f"{elem_out}_statistics.csv")
            stats_df.to_csv(stats_path, index=False)
            
            # Update statistics table display
            self.update_statistics_table(stats_df)
            
            self.set_status("Idle")
            self.log_print("Status: Idle - Composite saved.")

    def update_preview_image(self):
        """Update preview image in the Preview tab."""
        if not hasattr(self, 'preview_image') or self.preview_image is None:
            return
        
        # Force update to get accurate dimensions
        self.master.update_idletasks()
        self.preview_container.update_idletasks()
        
        container_width = self.preview_container.winfo_width()
        container_height = self.preview_container.winfo_height()
        
        # Handle zero or very small dimensions - use minimum sizes
        if container_width <= 10 or container_height <= 10:
            # Get window dimensions as fallback
            window_width = self.master.winfo_width()
            window_height = self.master.winfo_height()
            
            if window_width > 0 and window_height > 0:
                # Use most of the window space for preview, with minimums
                container_width = max(400, window_width - 250)  # Space for control panel
                container_height = max(300, window_height - 100)  # Space for window chrome
            else:
                # Default fallback dimensions - ensure minimum size
                container_width = max(400, 800)
                container_height = max(300, 600)
            
            # Force container to maintain minimum size
            self.preview_container.configure(width=max(400, container_width), height=max(300, container_height))
            
            # If we had to use fallback, schedule a retry to get proper dimensions
            if container_width == 800 and container_height == 600:
                self.master.after(100, self.update_preview_image)
                return
        
        img_width, img_height = self.preview_image.size
        
        # Basic safety check for image dimensions
        if img_width <= 0 or img_height <= 0:
            self.log_print(f"⚠️ Invalid image dimensions: {img_width}x{img_height}")
            return
        
        # Calculate aspect ratios
        img_aspect = img_width / img_height
        container_aspect = container_width / container_height
        
        # Resize to fit container while maintaining aspect ratio
        if container_aspect > img_aspect:
            # Container is wider - fit to height
            new_height = container_height
            new_width = int(new_height * img_aspect)
        else:
            # Container is taller - fit to width
            new_width = container_width
            new_height = int(new_width / img_aspect)
        
        # Ensure minimum size
        if new_width < 10 or new_height < 10:
            self.log_print(f"⚠️ Calculated size too small: {new_width}x{new_height}, using fallback")
            new_width = max(400, container_width)
            new_height = max(300, container_height)
        
        try:
            resized_image = self.preview_image.resize((new_width, new_height), Image.LANCZOS)
            tk_image = ImageTk.PhotoImage(resized_image)
            
            self.preview_label.config(image=tk_image)
            self.preview_label.image = tk_image  # Keep a reference to prevent garbage collection
        except Exception as e:
            # Log the error but don't crash the application
            self.log_print(f"⚠️ Warning: Failed to resize preview image: {e}")
            import traceback
            self.log_print(traceback.format_exc())

    def _add_element_label_to_image(self, img):
        """Draw element label on a PIL image if Element label font is not (None). Returns new image (or unchanged if off)."""
        el_val = self._get_element_label_font_value()
        if not img or el_val == "(None)":
            return img.copy() if img else img
        try:
            from PIL import ImageDraw, ImageFont
            labeled_image = img.convert("RGB").copy()
            draw = ImageDraw.Draw(labeled_image)
            element_name = self.element.get()
            units = "ppm"
            for file in self._iter_matrix_files(self.input_dir or ""):
                parsed = self.parse_matrix_filename(file)
                if parsed:
                    _, element, unit_type = parsed
                    if element == element_name:
                        units = "ppm" if unit_type == "ppm" else ("CPS" if unit_type == "CPS" else "counts")
                        break
            img_width, img_height = labeled_image.size
            font_size = self._pt_from_font_str(el_val, 16)
            font_size = max(6, font_size)  # only enforce a small minimum for readability
            font = self._load_overlay_font(self.overlay_font_family.get(), font_size, bold=True)
            element_text = f"{element_name} ({units})"
            x, y = 50, img_height - 50
            draw.text((x, y), element_text, fill=(255, 255, 255), font=font, anchor="lb")
            return labeled_image
        except Exception:
            return img.copy() if img else img

    def add_element_label(self):
        """Element label is drawn in the overlay; changing the dropdown triggers full refresh via trace. This runs refresh so preview updates (e.g. if called from elsewhere)."""
        self._on_font_change_refresh_preview()

def main():
    root = tk.Tk()
    app = CompositeApp(root)
    root.mainloop()

if __name__ == '__main__':
    main()