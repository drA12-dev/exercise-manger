import copy
from datetime import date, timedelta
import json
import os
import re
import time
import uuid

import arabic_reshaper
from bidi.algorithm import get_display

from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import Label as CoreLabel
from kivy.core.window import Window
from kivy.graphics import Color, Line, Rectangle
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

# ==========================================
# CONFIGURATION
# ==========================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "workout_data.json")
ARABIC_FONT = os.path.join(BASE_DIR, "NotoSansArabic-Regular.ttf")

MAX_PREVIEW_CHARS = 16
DOUBLE_TAP_INTERVAL = 0.35
LONG_PRESS_SECONDS = 0.45
NO_LOOP_LABEL = "None"

Window.softinput_mode = "below_target"
Window.clearcolor = (0.09, 0.09, 0.14, 1)

if not os.path.exists(ARABIC_FONT):
    raise FileNotFoundError("Arabic font not found: " + ARABIC_FONT)

# ==========================================
# WEEKLY DAYS
# ==========================================
DAYS = [
    "Saturday",
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
]

SHORT_DAYS = {
    "Saturday": "Sat",
    "Sunday": "Sun",
    "Monday": "Mon",
    "Tuesday": "Tue",
    "Wednesday": "Wed",
    "Thursday": "Thu",
    "Friday": "Fri",
}

COLUMN_LABELS = {
    "exercise": "Exercise",
    "sets": "Sets",
    "rest": "Rest",
    "notes": "Notes",
}


def today_day_name():
    """Map Python weekday (Mon=0..Sun=6) to DAYS starting with Saturday."""
    idx = (date.today().weekday() + 2) % 7
    return DAYS[idx]


# ==========================================
# COLORS
# ==========================================
BG = (0.09, 0.09, 0.14, 1)
FIELD_BG = (0.19, 0.20, 0.27, 1)
TABLE_BG = (0.18, 0.18, 0.26, 1)
HEADER_BG = (0.24, 0.25, 0.36, 1)

BLUE = (0.54, 0.71, 0.98, 1)
GREEN = (0.65, 0.89, 0.63, 1)
ORANGE = (0.98, 0.70, 0.53, 1)
WHITE = (1, 1, 1, 1)
TRANSPARENT_TEXT = (1, 1, 1, 0)

# ==========================================
# ARABIC PROCESSING
# ==========================================
ARABIC_RESHAPER = arabic_reshaper.ArabicReshaper(
    configuration={
        "delete_harakat": False,
        "support_ligatures": True,
    }
)


def has_arabic(text):
    raw = str(text)
    return any(
        "\u0600" <= ch <= "\u06FF"
        or "\u0750" <= ch <= "\u077F"
        or "\u08A0" <= ch <= "\u08FF"
        or "\uFB50" <= ch <= "\uFDFF"
        or "\uFE70" <= ch <= "\uFEFF"
        for ch in raw
    )


def shape_display_text(text):
    raw = str(text)
    if not raw or not has_arabic(raw):
        return raw
    try:
        reshaped = ARABIC_RESHAPER.reshape(raw)
        return get_display(reshaped, base_dir="R")
    except Exception as error:
        print("Arabic processing error:", error)
        return raw


def apply_font(widget, text):
    if has_arabic(str(text)):
        widget.font_name = ARABIC_FONT


def is_text_truncated(text):
    raw = str(text).strip()
    if not raw or raw == "-":
        return False
    lines = raw.splitlines()
    first_line = lines[0].strip()
    return len(lines) > 1 or len(first_line) > MAX_PREVIEW_CHARS


def format_preview(text):
    raw = str(text).strip()
    if not raw or raw == "-":
        return "-"
    lines = raw.splitlines()
    first_line = lines[0].strip()
    has_more_lines = len(lines) > 1
    if len(first_line) > MAX_PREVIEW_CHARS:
        trimmed = first_line[: MAX_PREVIEW_CHARS - 1].rstrip() + "..."
        return shape_display_text(trimmed)
    if has_more_lines:
        return shape_display_text(first_line + "...")
    return shape_display_text(first_line)


def ensure_exercise_meta(ex):
    if not isinstance(ex, dict):
        return {
            "uid": uuid.uuid4().hex[:8],
            "exercise": str(ex),
            "sets": "-",
            "rest": "-",
            "notes": "-",
        }
    if not ex.get("uid"):
        ex["uid"] = uuid.uuid4().hex[:8]
    ex.pop("done", None)
    return ex


# ==========================================
# ANALYTICS PARSING & CHARTS
# ==========================================
def _parse_single_time_token(token):
    t = str(token or "").strip().lower()
    if not t or t == "-":
        return None
    parts = re.findall(
        r"(\d+(?:\.\d+)?)\s*(h|hr|hrs|m|min|mins|s|sec|secs)?", t
    )
    if not parts:
        return None
    total = 0.0
    has_unit = False
    for num_s, unit in parts:
        val = float(num_s)
        if unit in ("h", "hr", "hrs"):
            total += val * 3600.0
            has_unit = True
        elif unit in ("m", "min", "mins"):
            total += val * 60.0
            has_unit = True
        elif unit in ("s", "sec", "secs"):
            total += val
            has_unit = True
        else:
            total += val
    if not has_unit and total <= 6.0:
        return total * 60.0
    return total


def parse_rest_seconds(text):
    """Parse rest strings including ranges ('30 sec - 2 min') and '+' sums ('1m + 30s')."""
    raw = str(text or "").strip().lower()
    if not raw or raw == "-":
        return None

    range_parts = re.split(r"\s*(?:-|–|—|to)\s*", raw)
    if len(range_parts) == 2:
        a = _parse_single_time_token(range_parts[0])
        b = _parse_single_time_token(range_parts[1])
        if a is not None and b is not None:
            return (a + b) / 2.0
        return a if a is not None else b

    plus_parts = [p.strip() for p in raw.split("+") if p.strip()]
    if len(plus_parts) > 1:
        vals = [_parse_single_time_token(p) for p in plus_parts]
        valid = [v for v in vals if v is not None]
        return sum(valid) if valid else None

    return _parse_single_time_token(raw)


def parse_sets_metrics(text):
    """Return (set_values_list, total_sum, avg_val) handling '+' as separate sets/sums."""
    raw = str(text or "")
    cleaned = re.sub(r"\([^)]*\)", " ", raw)
    tokens = re.split(r"[/,;\+]+", cleaned)
    values = []
    for tok in tokens:
        nums = [float(m) for m in re.findall(r"\d+(?:\.\d+)?", tok)]
        if nums:
            values.append(sum(nums) if len(nums) > 1 else nums[0])
    if not values:
        return [], None, None
    return values, sum(values), sum(values) / len(values)


def _draw_canvas_text(text, x, y, color=(0.82, 0.86, 0.96, 1), font_size=11):
    lbl = CoreLabel(text=str(text), font_size=font_size, color=color)
    lbl.refresh()
    tex = lbl.texture
    if tex is not None:
        Rectangle(texture=tex, pos=(x, y), size=tex.size)


class GoalProgressBar(Widget):
    """Smooth Kivy progress bar toward a selected goal."""

    def __init__(self, progress_ratio=0.0, fill_color=GREEN, **kwargs):
        super().__init__(**kwargs)
        self.progress_ratio = max(0.0, min(1.0, float(progress_ratio)))
        self.fill_color = fill_color
        self.bind(pos=self._redraw, size=self._redraw)

    def set_ratio(self, ratio):
        self.progress_ratio = max(0.0, min(1.0, float(ratio)))
        self._redraw()

    def _redraw(self, *args):
        self.canvas.clear()
        if self.width <= 4 or self.height <= 4:
            return
        with self.canvas:
            Color(0.14, 0.15, 0.22, 1)
            Rectangle(pos=self.pos, size=self.size)
            fill_w = self.width * self.progress_ratio
            if fill_w > 0:
                Color(*self.fill_color)
                Rectangle(pos=self.pos, size=(fill_w, self.height))
            Color(0.42, 0.49, 0.65, 1)
            Line(
                rectangle=(self.x, self.y, self.width, self.height),
                width=1.1,
            )


class ProgressChartWidget(Widget):
    """Canvas chart supporting line, bar, avg reference line, and PR markers."""

    def __init__(
        self,
        series,
        mode="line",
        line_color=BLUE,
        unit="",
        avg_val=None,
        pr_index=None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.series = series
        self.mode = mode
        self.line_color = line_color
        self.unit = unit
        self.avg_val = avg_val
        self.pr_index = pr_index
        self.bind(pos=self._redraw, size=self._redraw)

    def _redraw(self, *args):
        self.canvas.clear()
        if self.width <= 10 or self.height <= 10:
            return
        pad_l, pad_r, pad_t, pad_b = 50, 16, 18, 28
        plot_x = self.x + pad_l
        plot_y = self.y + pad_b
        plot_w = max(10, self.width - pad_l - pad_r)
        plot_h = max(10, self.height - pad_t - pad_b)

        vals = [v for _, v in self.series if v is not None]
        max_v = max(vals) if vals else 1.0
        if self.avg_val is not None and self.avg_val > max_v:
            max_v = self.avg_val
        if max_v <= 0:
            max_v = 1.0
        scale_max = max_v * 1.18

        with self.canvas:
            Color(0.12, 0.13, 0.19, 1)
            Rectangle(pos=self.pos, size=self.size)
            Color(0.35, 0.40, 0.54, 1)
            Line(
                points=[plot_x, plot_y + plot_h, plot_x, plot_y, plot_x + plot_w, plot_y],
                width=1.1,
            )
            for frac in (0.25, 0.5, 0.75, 1.0):
                gy = plot_y + plot_h * frac
                Color(0.20, 0.23, 0.32, 1)
                Line(points=[plot_x, gy, plot_x + plot_w, gy], width=0.8)

            _draw_canvas_text(
                f"{scale_max:.0f}{self.unit}", self.x + 4, plot_y + plot_h - 12, color=BLUE
            )
            _draw_canvas_text(
                f"{scale_max * 0.5:.0f}{self.unit}", self.x + 4, plot_y + plot_h * 0.5 - 6
            )
            _draw_canvas_text(f"0{self.unit}", self.x + 4, plot_y - 2)

            if self.avg_val is not None and self.avg_val > 0:
                avg_y = plot_y + min(1.0, self.avg_val / scale_max) * plot_h
                Color(0.95, 0.92, 0.55, 0.85)
                dash_x = plot_x
                while dash_x < plot_x + plot_w:
                    seg_end = min(plot_x + plot_w, dash_x + 8)
                    Line(points=[dash_x, avg_y, seg_end, avg_y], width=1.1)
                    dash_x += 14

            n = len(self.series)
            if n == 0:
                return
            step_x = plot_w / max(1, n if self.mode == "bar" else max(1, n - 1))
            segments = []
            for i, (lbl, val) in enumerate(self.series):
                if self.mode == "bar":
                    bx_center = plot_x + i * step_x + step_x * 0.5
                else:
                    bx_center = plot_x + (plot_w * 0.5 if n == 1 else i * step_x)
                if n <= 8 or i % max(1, n // 5) == 0 or i == n - 1:
                    _draw_canvas_text(
                        lbl, bx_center - 16, self.y + 5, color=(0.78, 0.83, 0.94, 1), font_size=10
                    )
                if val is None:
                    if segments and segments[-1]:
                        segments.append([])
                    continue
                ratio = max(0.0, min(1.0, val / scale_max))
                py = plot_y + ratio * plot_h
                is_pr = self.pr_index == i
                if self.mode == "bar":
                    bar_w = max(14, min(44, step_x * 0.56))
                    bx = bx_center - bar_w * 0.5
                    Color(*(GREEN if is_pr else self.line_color))
                    Rectangle(pos=(bx, plot_y), size=(bar_w, max(4, py - plot_y)))
                    _draw_canvas_text(
                        f"{val:.0f}{self.unit}", bx - 2, py + 4, color=WHITE, font_size=10
                    )
                else:
                    if not segments:
                        segments.append([])
                    segments[-1].append((i, bx_center, py, val))

            if self.mode == "line":
                for seg in segments:
                    if len(seg) >= 2:
                        flat = [coord for _, px, py, _ in seg for coord in (px, py)]
                        Color(*self.line_color)
                        Line(points=flat, width=2.4)
                for seg in segments:
                    for idx_pt, px, py, val in seg:
                        is_pr = self.pr_index == idx_pt
                        r = 6.5 if is_pr else 4.5
                        Color(*(ORANGE if is_pr else GREEN))
                        Rectangle(pos=(px - r, py - r), size=(r * 2, r * 2))
                        tag_txt = f"{val:.1f}{self.unit}" + (" PR" if is_pr else "")
                        _draw_canvas_text(
                            tag_txt,
                            px - 18,
                            py + r + 3,
                            color=ORANGE if is_pr else WHITE,
                            font_size=10,
                        )


# ==========================================
# BACKGROUND AND BORDERS
# ==========================================
def set_bg_color(widget, rgba):
    with widget.canvas.before:
        Color(*rgba)
        rect = Rectangle(pos=widget.pos, size=widget.size)

    def update(*args):
        rect.pos = widget.pos
        rect.size = widget.size

    widget.bind(pos=update, size=update)


def style_box(widget, bg_rgba, border_rgba=None, border_width=1.5):
    with widget.canvas.before:
        Color(*bg_rgba)
        rect = Rectangle(pos=widget.pos, size=widget.size)
        border = None
        if border_rgba is not None:
            Color(*border_rgba)
            border = Line(
                rectangle=(widget.x, widget.y, widget.width, widget.height),
                width=border_width,
            )

    def update(*args):
        rect.pos = widget.pos
        rect.size = widget.size
        if border is not None:
            border.rectangle = (widget.x, widget.y, widget.width, widget.height)

    widget.bind(pos=update, size=update)


def vertical_spacer(height=10):
    return Widget(size_hint_y=None, height=height)


def make_loop_input(text="", hint_text="Required loop name..."):
    return TextInput(
        text=text,
        hint_text=hint_text,
        multiline=False,
        size_hint_y=None,
        height=44,
        font_name=ARABIC_FONT,
        font_size="14sp",
        background_normal="",
        background_active="",
        background_color=FIELD_BG,
        foreground_color=WHITE,
        cursor_color=BLUE,
        padding=[10, 10, 10, 10],
    )


def calc_loop_btn_width(label_text):
    return max(124, min(220, len(str(label_text)) * 10 + 30))


def wrap_popup_scroll(box, padding=12, spacing=8):
    """Wrap a vertical BoxLayout inside a ScrollView with explicit sizing."""
    box.orientation = "vertical"
    box.padding = padding
    box.spacing = spacing
    box.size_hint_y = None
    box.bind(minimum_height=box.setter("height"))

    scroll = ScrollView(do_scroll_x=False, do_scroll_y=True)
    scroll.add_widget(box)
    return scroll


class NewlineTextInput(TextInput):
    """TextInput where pressing Enter/Return inserts a newline instead of submitting."""

    def keyboard_on_key_down(self, window, keycode, text, modifiers):
        key_name = (
            keycode[1] if isinstance(keycode, (tuple, list)) and len(keycode) > 1 else ""
        )
        if key_name in ("enter", "numpadenter"):
            if self.multiline:
                self.insert_text("\n")
            return True
        return super().keyboard_on_key_down(window, keycode, text, modifiers)


# ==========================================
# MAIN WORKOUT SCREEN
# ==========================================
class WorkoutPlannerScreen(BoxLayout):
    def __init__(self, app_ref, **kwargs):
        super().__init__(orientation="vertical", padding=12, spacing=8, **kwargs)
        self.app_ref = app_ref
        self.editing_index = None
        self.selected_index = None
        self.moving_index = None
        self._hold_event = None
        self._hold_triggered = False
        set_bg_color(self, BG)

        # TOP BAR
        top_bar = BoxLayout(size_hint_y=None, height=46, spacing=6)
        self.bw_top_btn = Button(
            text="",
            size_hint_x=None,
            width=82,
            font_size="12sp",
            bold=True,
            background_normal="",
            background_color=(0.16, 0.21, 0.19, 1),
            color=GREEN,
        )
        style_box(
            self.bw_top_btn,
            bg_rgba=(0.16, 0.21, 0.19, 1),
            border_rgba=GREEN,
            border_width=1.4,
        )
        self.bw_top_btn.bind(on_release=lambda *args: self.open_body_weight_popup())

        self.day_title_lbl = Label(
            text="",
            font_size="13.5sp",
            bold=True,
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            color=BLUE,
        )
        self.day_title_lbl.bind(size=self.day_title_lbl.setter("text_size"))

        self.week_box_btn = Button(
            text="",
            size_hint_x=None,
            width=96,
            font_size="12.5sp",
            bold=True,
            background_normal="",
            background_color=(0.24, 0.25, 0.36, 1),
            color=GREEN,
        )
        style_box(
            self.week_box_btn,
            bg_rgba=(0.24, 0.25, 0.36, 1),
            border_rgba=BLUE,
            border_width=1.5,
        )
        self.week_box_btn.bind(on_release=lambda *args: self.open_weeks_popup())

        self.total_weeks_btn = Button(
            text="",
            size_hint_x=None,
            width=54,
            font_size="12.5sp",
            bold=True,
            halign="center",
            valign="middle",
            background_normal="",
            background_color=(0.18, 0.19, 0.28, 1),
            color=ORANGE,
        )
        style_box(
            self.total_weeks_btn,
            bg_rgba=(0.18, 0.19, 0.28, 1),
            border_rgba=ORANGE,
            border_width=1.5,
        )
        self.total_weeks_btn.bind(on_release=lambda *args: self.open_total_mode_popup())

        top_bar.add_widget(self.bw_top_btn)
        top_bar.add_widget(self.day_title_lbl)
        top_bar.add_widget(self.week_box_btn)
        top_bar.add_widget(self.total_weeks_btn)
        self.add_widget(top_bar)

        # LOOP BANNER
        self.loop_banner_card = BoxLayout(
            size_hint_y=None, height=30, padding=[8, 2]
        )
        style_box(
            self.loop_banner_card,
            bg_rgba=(0.13, 0.14, 0.21, 1),
            border_rgba=(0.30, 0.36, 0.50, 1),
            border_width=1.0,
        )
        self.loop_banner_lbl = Label(
            text="",
            font_size="11.5sp",
            bold=True,
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            color=(0.84, 0.90, 1.0, 1),
        )
        self.loop_banner_lbl.bind(size=self.loop_banner_lbl.setter("text_size"))
        self.loop_banner_card.add_widget(self.loop_banner_lbl)
        self.add_widget(self.loop_banner_card)

        # TOP DAYS TABLE
        self.days_table_card = BoxLayout(
            orientation="vertical",
            padding=8,
            spacing=6,
            size_hint_y=None,
            height=96,
        )
        style_box(
            self.days_table_card,
            bg_rgba=(0.13, 0.13, 0.20, 1),
            border_rgba=(0.38, 0.45, 0.62, 1),
            border_width=1.5,
        )
        days_header = Label(
            text="Exercise Manager - Week Days",
            font_size="12sp",
            bold=True,
            size_hint_y=None,
            height=18,
            halign="left",
            valign="middle",
            color=(0.8, 0.84, 0.96, 1),
        )
        days_header.bind(size=days_header.setter("text_size"))
        self.days_table_card.add_widget(days_header)
        self.days_grid = GridLayout(cols=7, spacing=4, size_hint_y=None, height=56)
        self.days_table_card.add_widget(self.days_grid)
        self.add_widget(self.days_table_card)

        # MAIN SCROLL
        scroll = ScrollView(do_scroll_x=False, do_scroll_y=True)
        content = BoxLayout(orientation="vertical", spacing=6, size_hint_y=None)
        content.bind(minimum_height=content.setter("height"))

        # ACTION BUTTONS
        btns_grid = GridLayout(cols=2, spacing=10, size_hint_y=None, height=104)
        self.save_btn = Button(
            text="+ Add Exercise",
            font_size="14sp",
            bold=True,
            background_normal="",
            background_color=GREEN,
            color=BG,
        )
        self.save_btn.bind(on_release=lambda *args: self.open_exercise_form_popup(None))

        progress_btn = Button(
            text="Exercise Progress",
            font_size="14sp",
            bold=True,
            background_normal="",
            background_color=BLUE,
            color=BG,
        )
        progress_btn.bind(on_release=lambda *args: self.open_exercise_progress_popup())

        del_btn = Button(
            text="Delete Selected",
            font_size="14sp",
            bold=True,
            background_normal="",
            background_color=ORANGE,
            color=BG,
        )
        del_btn.bind(on_release=lambda *args: self.delete_selected())

        clear_btn = Button(
            text="Clear Selection",
            font_size="14sp",
            bold=True,
            background_normal="",
            background_color=(0.27, 0.28, 0.35, 1),
            color=WHITE,
        )
        clear_btn.bind(on_release=lambda *args: self.reset_form())

        btns_grid.add_widget(self.save_btn)
        btns_grid.add_widget(progress_btn)
        btns_grid.add_widget(del_btn)
        btns_grid.add_widget(clear_btn)
        content.add_widget(btns_grid)
        content.add_widget(vertical_spacer(14))

        # EXERCISES TABLE CARD
        self.table_card = BoxLayout(
            orientation="vertical", padding=10, spacing=8, size_hint_y=None
        )
        self.table_card.bind(minimum_height=self.table_card.setter("height"))
        style_box(
            self.table_card,
            bg_rgba=(0.13, 0.13, 0.20, 1),
            border_rgba=(0.38, 0.45, 0.62, 1),
            border_width=1.5,
        )

        header_row = BoxLayout(orientation="horizontal", spacing=6, size_hint_y=None, height=40)
        order_hdr = Label(
            text="Order",
            size_hint_x=None,
            width=60,
            font_size="12sp",
            bold=True,
            halign="center",
            valign="middle",
            color=(0.85, 0.89, 1.0, 1),
        )
        order_hdr.bind(size=order_hdr.setter("text_size"))
        style_box(
            order_hdr,
            bg_rgba=HEADER_BG,
            border_rgba=(0.45, 0.52, 0.68, 1),
            border_width=1.0,
        )
        header_row.add_widget(order_hdr)

        cols_grid_hdr = GridLayout(cols=4, spacing=6)
        for col_title in ["Exercise", "Sets", "Rest", "Notes"]:
            h_lbl = Label(
                text=col_title,
                font_size="13sp",
                bold=True,
                halign="center",
                valign="middle",
                color=(0.85, 0.89, 1.0, 1),
            )
            h_lbl.bind(size=h_lbl.setter("text_size"))
            style_box(
                h_lbl,
                bg_rgba=HEADER_BG,
                border_rgba=(0.45, 0.52, 0.68, 1),
                border_width=1.0,
            )
            cols_grid_hdr.add_widget(h_lbl)
        header_row.add_widget(cols_grid_hdr)
        self.table_card.add_widget(header_row)

        self.rows_box = BoxLayout(orientation="vertical", spacing=8, size_hint_y=None)
        self.rows_box.bind(minimum_height=self.rows_box.setter("height"))
        self.table_card.add_widget(self.rows_box)

        content.add_widget(self.table_card)
        content.add_widget(vertical_spacer(16))
        scroll.add_widget(content)
        self.add_widget(scroll)

        self.refresh_all()

    # ======================================
    # BODY WEIGHT POPUP (GOAL BAR + CHART)
    # ======================================
    def _calc_weight_goal_ratio(self, current_bw, goal_bw, start_bw):
        if current_bw is None or start_bw is None:
            return 0.0
        if goal_bw == start_bw:
            return 1.0 if current_bw == goal_bw else 0.0
        if goal_bw < start_bw:
            return max(0.0, min(1.0, (start_bw - current_bw) / (start_bw - goal_bw)))
        return max(0.0, min(1.0, (current_bw - start_bw) / (goal_bw - start_bw)))

    def open_body_weight_popup(self):
        wk_num = self.app_ref.current_week
        exact_bw = self.app_ref.get_week_body_weight(wk_num, fallback_last=False)
        inherited_bw = self.app_ref.get_week_body_weight(wk_num, fallback_last=True)
        seed_bw = (
            exact_bw
            if exact_bw is not None
            else (inherited_bw if inherited_bw is not None else 88.0)
        )
        state = {"bw": float(seed_bw), "is_set": exact_bw is not None}

        root = BoxLayout(orientation="vertical", padding=12, spacing=10)
        popup = Popup(title=f"Body Weight - Week {wk_num}", content=root, size_hint=(0.96, 0.80))

        status_text = (
            f"Logged for Week {wk_num}"
            if state["is_set"]
            else (
                f"Not logged yet — inheriting from previous week ({inherited_bw:.1f} kg)"
                if inherited_bw is not None
                else "Not logged yet — enter starting weight"
            )
        )
        status_lbl = Label(
            text=status_text,
            font_size="12sp",
            bold=True,
            size_hint_y=None,
            height=22,
            halign="left",
            color=GREEN if state["is_set"] else ORANGE,
        )
        status_lbl.bind(size=status_lbl.setter("text_size"))
        root.add_widget(status_lbl)

        adj_row = BoxLayout(orientation="horizontal", spacing=8, size_hint_y=None, height=46)
        minus_btn = Button(
            text="-0.5", background_normal="", background_color=FIELD_BG, color=WHITE, bold=True
        )
        val_lbl = Label(text=f"{state['bw']:.1f} kg", font_size="18sp", bold=True, color=GREEN)
        plus_btn = Button(
            text="+0.5", background_normal="", background_color=FIELD_BG, color=WHITE, bold=True
        )
        ti = TextInput(
            text=f"{state['bw']:.1f}",
            multiline=False,
            input_filter="float",
            size_hint_x=0.45,
            background_normal="",
            background_active="",
            background_color=FIELD_BG,
            foreground_color=WHITE,
            cursor_color=BLUE,
            padding=[10, 10, 10, 10],
        )

        def _step(delta):
            state["bw"] = max(20.0, round(state["bw"] + delta, 1))
            val_lbl.text = f"{state['bw']:.1f} kg"
            ti.text = f"{state['bw']:.1f}"

        minus_btn.bind(on_release=lambda *a: _step(-0.5))
        plus_btn.bind(on_release=lambda *a: _step(0.5))
        adj_row.add_widget(minus_btn)
        adj_row.add_widget(val_lbl)
        adj_row.add_widget(ti)
        adj_row.add_widget(plus_btn)
        root.add_widget(adj_row)

        goal_card = BoxLayout(
            orientation="vertical", padding=10, spacing=6, size_hint_y=None, height=112
        )
        style_box(goal_card, bg_rgba=TABLE_BG, border_rgba=GREEN, border_width=1.0)
        goal_bw = float(self.app_ref.weight_goal_kg)
        week_nums = self.app_ref.get_week_numbers()
        logged_pairs = [
            (w, self.app_ref.get_week_body_weight(w, fallback_last=False)) for w in week_nums
        ]
        logged_vals = [v for _, v in logged_pairs if v is not None]
        start_bw = logged_vals[0] if logged_vals else state["bw"]
        ratio = self._calc_weight_goal_ratio(state["bw"], goal_bw, start_bw)

        goal_lbl = Label(
            text=f"Weight Goal: {state['bw']:.1f} kg -> {goal_bw:.1f} kg ({ratio * 100:.0f}%)",
            font_size="12.5sp",
            bold=True,
            size_hint_y=None,
            height=22,
            halign="left",
            color=GREEN,
        )
        goal_lbl.bind(size=goal_lbl.setter("text_size"))
        p_bar = GoalProgressBar(progress_ratio=ratio, fill_color=GREEN, size_hint_y=None, height=20)
        presets_row = BoxLayout(orientation="horizontal", spacing=6, size_hint_y=None, height=34)

        def _refresh_goal_ui():
            g_val = float(self.app_ref.weight_goal_kg)
            r_now = self._calc_weight_goal_ratio(state["bw"], g_val, start_bw)
            goal_lbl.text = (
                f"Weight Goal: {state['bw']:.1f} kg -> {g_val:.1f} kg ({r_now * 100:.0f}%)"
            )
            p_bar.set_ratio(r_now)

        def _set_goal(new_g):
            self.app_ref.weight_goal_kg = float(new_g)
            self.app_ref.save_data()
            popup.dismiss()
            Clock.schedule_once(lambda dt: self.open_body_weight_popup(), 0.05)

        for g in (70, 75, 80, 85):
            gb = Button(
                text=f"{g}kg",
                font_size="11.5sp",
                bold=True,
                background_normal="",
                background_color=BLUE if int(goal_bw) == g else FIELD_BG,
                color=BG if int(goal_bw) == g else WHITE,
            )
            gb.bind(on_release=lambda inst, gv=g: _set_goal(gv))
            presets_row.add_widget(gb)

        custom_btn = Button(
            text="Custom",
            font_size="11.5sp",
            bold=True,
            background_normal="",
            background_color=ORANGE,
            color=BG,
        )
        custom_btn.bind(
            on_release=lambda *a: self._open_custom_goal_popup(
                goal_bw, _set_goal, label="Target body weight (kg):"
            )
        )
        presets_row.add_widget(custom_btn)

        goal_card.add_widget(goal_lbl)
        goal_card.add_widget(p_bar)
        goal_card.add_widget(presets_row)
        root.add_widget(goal_card)

        series = [(f"W{w}", val) for w, val in logged_pairs]
        avg_bw = (sum(logged_vals) / len(logged_vals)) if logged_vals else 0.0
        peak_bw = max(logged_vals) if logged_vals else None
        pr_idx = (
            next((i for i, (_, v) in enumerate(series) if v is not None and v == peak_bw), None)
            if peak_bw is not None
            else None
        )
        chart_hdr = Label(
            text=f"Weekly Weight Chart (Yellow = Avg {avg_bw:.1f}kg, Orange = Peak)",
            font_size="12sp",
            bold=True,
            size_hint_y=None,
            height=22,
            halign="left",
            color=BLUE,
        )
        chart_hdr.bind(size=chart_hdr.setter("text_size"))
        root.add_widget(chart_hdr)

        chart = ProgressChartWidget(
            series=series,
            mode="line",
            line_color=GREEN,
            unit="kg",
            avg_val=avg_bw if logged_vals else None,
            pr_index=pr_idx,
            size_hint_y=1,
        )
        root.add_widget(chart)

        btns = BoxLayout(orientation="horizontal", spacing=8, size_hint_y=None, height=44)
        clear_wk_btn = Button(
            text="Clear Wk", background_normal="", background_color=(0.35, 0.25, 0.25, 1), color=WHITE
        )
        cancel_btn = Button(
            text="Cancel", background_normal="", background_color=FIELD_BG, color=WHITE
        )
        save_btn = Button(
            text="Save Week Weight",
            background_normal="",
            background_color=GREEN,
            color=BG,
            bold=True,
        )

        def _clear_wk(*a):
            self.app_ref.clear_week_body_weight(wk_num)
            self.app_ref.save_data()
            self.refresh_all()
            popup.dismiss()

        def _save(*a):
            try:
                typed = float(ti.text.strip())
                if typed >= 20.0:
                    state["bw"] = round(typed, 1)
            except ValueError:
                pass
            self.app_ref.set_week_body_weight(wk_num, state["bw"])
            self.app_ref.save_data()
            self.refresh_all()
            popup.dismiss()

        clear_wk_btn.bind(on_release=_clear_wk)
        cancel_btn.bind(on_release=popup.dismiss)
        save_btn.bind(on_release=_save)
        btns.add_widget(clear_wk_btn)
        btns.add_widget(cancel_btn)
        btns.add_widget(save_btn)
        root.add_widget(btns)

        _refresh_goal_ui()
        popup.open()

    # ======================================
    # LONG-PRESS MOVE HELPERS
    # ======================================
    def _start_row_hold(self, row_idx):
        self._cancel_row_hold()
        self._hold_triggered = False

        def _activate(dt):
            self._hold_triggered = True
            self.moving_index = row_idx
            self.selected_index = row_idx
            self.refresh_rows()

        self._hold_event = Clock.schedule_once(_activate, LONG_PRESS_SECONDS)

    def _cancel_row_hold(self):
        if self._hold_event is not None:
            self._hold_event.cancel()
            self._hold_event = None

    def cancel_move_mode(self):
        self._cancel_row_hold()
        self.moving_index = None
        self.refresh_rows()

    def _complete_move_to(self, target_idx):
        week_data = self.app_ref.get_current_week_data()
        day_list = week_data.get(self.app_ref.current_day, [])
        src_idx = self.moving_index
        self.moving_index = None
        self._cancel_row_hold()
        if (
            src_idx is None
            or src_idx == target_idx
            or not (0 <= src_idx < len(day_list))
            or not (0 <= target_idx < len(day_list))
        ):
            self.refresh_rows()
            return
        item = day_list.pop(src_idx)
        day_list.insert(target_idx, item)
        self.selected_index = target_idx
        self.app_ref.save_data()
        self.refresh_all()

    # ======================================
    # EXERCISE PROGRESS POPUP (TABS + TOP STATS)
    # ======================================
    def collect_exercise_history(self, exercise_name):
        target = str(exercise_name).strip().lower()
        entries = []
        for wk_num in self.app_ref.get_week_numbers():
            wk_data = self.app_ref.data.get(str(wk_num), {})
            lp_name = self.app_ref.get_week_loop_name(wk_num)
            frac = self.app_ref.get_loop_week_fraction(wk_num)
            for day in DAYS:
                for ex in wk_data.get(day, []):
                    if not isinstance(ex, dict):
                        continue
                    name = str(ex.get("exercise", "")).strip()
                    if name.lower() != target:
                        continue
                    entries.append(
                        {
                            "week": wk_num,
                            "frac": frac,
                            "loop": lp_name,
                            "day": day,
                            "sets": str(ex.get("sets", ex.get("reps", "-")) or "-"),
                            "rest": str(ex.get("rest", "-") or "-"),
                            "notes": str(ex.get("notes", "-") or "-"),
                        }
                    )
        return entries

    def _make_kpi_card(self, title, value, color=BLUE):
        card = BoxLayout(orientation="vertical", padding=[8, 6], spacing=2)
        style_box(
            card,
            bg_rgba=TABLE_BG,
            border_rgba=(0.33, 0.39, 0.54, 1),
            border_width=1.0,
        )
        t_lbl = Label(
            text=title,
            font_size="10.5sp",
            color=(0.75, 0.80, 0.92, 1),
            halign="left",
            valign="middle",
        )
        t_lbl.bind(size=t_lbl.setter("text_size"))
        v_lbl = Label(
            text=str(value),
            font_size="15sp",
            bold=True,
            color=color,
            halign="left",
            valign="middle",
        )
        v_lbl.bind(size=v_lbl.setter("text_size"))
        card.add_widget(t_lbl)
        card.add_widget(v_lbl)
        return card

    def _open_custom_goal_popup(self, current_goal, on_save, label="Target average reps/sets:"):
        box = BoxLayout(orientation="vertical", padding=12, spacing=10)
        ti = TextInput(
            text=str(int(current_goal) if float(current_goal).is_integer() else current_goal),
            multiline=False,
            input_filter="float",
            size_hint_y=None,
            height=44,
            font_size="16sp",
            background_normal="",
            background_active="",
            background_color=FIELD_BG,
            foreground_color=WHITE,
            cursor_color=BLUE,
            padding=[10, 10, 10, 10],
        )
        btns = BoxLayout(orientation="horizontal", spacing=8, size_hint_y=None, height=42)
        cancel_btn = Button(
            text="Cancel", background_normal="", background_color=FIELD_BG, color=WHITE
        )
        ok_btn = Button(
            text="Set Goal", background_normal="", background_color=GREEN, color=BG, bold=True
        )
        popup = Popup(title="Custom Goal", content=box, size_hint=(0.82, 0.30))

        def _apply(*a):
            try:
                val = float(ti.text.strip())
                if val > 0:
                    on_save(val)
            except ValueError:
                pass
            popup.dismiss()

        cancel_btn.bind(on_release=popup.dismiss)
        ok_btn.bind(on_release=_apply)
        btns.add_widget(cancel_btn)
        btns.add_widget(ok_btn)
        box.add_widget(Label(text=label, color=WHITE, size_hint_y=None, height=24))
        box.add_widget(ti)
        box.add_widget(btns)
        popup.open()

    def open_exercise_progress_popup(self):
        week_data = self.app_ref.get_current_week_data()
        exercises = week_data.get(self.app_ref.current_day, [])
        if self.selected_index is None or self.selected_index >= len(exercises):
            self.show_info_popup(
                "Exercise Manager", "Tap an exercise row first to view its progress."
            )
            return

        ex = ensure_exercise_meta(exercises[self.selected_index])
        ex_name = str(ex.get("exercise", "Exercise")).strip()
        history = self.collect_exercise_history(ex_name)

        reps_series, rest_series, rep_avgs, rest_vals, total_sums = [], [], [], [], []
        for item in history:
            short_d = SHORT_DAYS.get(item["day"], item["day"][:3])
            tag = f"W{item['week']}·{short_d}"
            _, sum_v, avg_v = parse_sets_metrics(item["sets"])
            reps_series.append((tag, avg_v))
            if avg_v is not None:
                rep_avgs.append(avg_v)
            if sum_v is not None:
                total_sums.append(sum_v)
            r_val = parse_rest_seconds(item["rest"])
            rest_series.append((tag, r_val))
            if r_val is not None:
                rest_vals.append(r_val)

        avg_reps = (sum(rep_avgs) / len(rep_avgs)) if rep_avgs else 0.0
        avg_rest = (sum(rest_vals) / len(rest_vals)) if rest_vals else 0.0
        best_avg = max(rep_avgs) if rep_avgs else 0.0
        pr_rep_idx = (
            next((i for i, (_, v) in enumerate(reps_series) if v == best_avg), None)
            if rep_avgs
            else None
        )
        best_rest = max(rest_vals) if rest_vals else 0.0
        pr_rest_idx = (
            next((i for i, (_, v) in enumerate(rest_series) if v == best_rest), None)
            if rest_vals
            else None
        )

        if len(rep_avgs) >= 2 and rep_avgs[-2] != 0:
            delta_txt = f"{rep_avgs[-1] - rep_avgs[-2]:+.1f}"
        else:
            delta_txt = "Base"
        density = (avg_reps / (avg_rest / 60.0)) if avg_rest > 0 else avg_reps

        root = BoxLayout(orientation="vertical", padding=10, spacing=8)
        title_lbl = Label(
            text=shape_display_text(ex_name),
            font_name=ARABIC_FONT if has_arabic(ex_name) else "Roboto",
            font_size="14sp",
            bold=True,
            size_hint_y=None,
            height=28,
            halign="left",
            valign="middle",
            color=BLUE,
        )
        title_lbl.bind(size=title_lbl.setter("text_size"))
        root.add_widget(title_lbl)

        tab_names = ["Overview", "Reps", "Rest", "History"]
        tab_buttons = {}
        tab_bar = BoxLayout(orientation="horizontal", spacing=6, size_hint_y=None, height=38)
        panel_container = BoxLayout(orientation="vertical", size_hint_y=1)

        def _render_tab(tab_name):
            for k, btn in tab_buttons.items():
                active = k == tab_name
                btn.background_color = BLUE if active else FIELD_BG
                btn.color = BG if active else WHITE
            panel_container.clear_widgets()

            if tab_name == "Overview":
                box = BoxLayout(orientation="vertical", spacing=10)
                top_stats = BoxLayout(
                    orientation="horizontal", spacing=8, size_hint_y=None, height=48
                )
                style_box(top_stats, bg_rgba=HEADER_BG, border_rgba=BLUE, border_width=1.0)
                avg_stats_lbl = Label(
                    text=f"Avg Stats: {avg_reps:.1f} reps | {avg_rest:.0f}s rest",
                    font_size="12.5sp",
                    bold=True,
                    halign="left",
                    valign="middle",
                    color=WHITE,
                    padding=[10, 0],
                )
                avg_stats_lbl.bind(size=avg_stats_lbl.setter("text_size"))
                top_stats.add_widget(avg_stats_lbl)
                box.add_widget(top_stats)

                kpi_grid = GridLayout(cols=2, spacing=8, size_hint_y=None, height=144)
                kpi_grid.add_widget(self._make_kpi_card("AVG REPS / SETS", f"{avg_reps:.1f}", GREEN))
                kpi_grid.add_widget(self._make_kpi_card("DELTA VS PREV", delta_txt, ORANGE))
                kpi_grid.add_widget(self._make_kpi_card("AVG REST", f"{avg_rest:.0f}s", BLUE))
                kpi_grid.add_widget(
                    self._make_kpi_card("DENSITY (REPS/MIN)", f"{density:.1f}", WHITE)
                )
                box.add_widget(kpi_grid)

                insight_card = BoxLayout(
                    orientation="vertical", padding=10, spacing=4, size_hint_y=None, height=106
                )
                style_box(
                    insight_card, bg_rgba=(0.14, 0.16, 0.24, 1), border_rgba=BLUE, border_width=1.1
                )
                if len(history) == 1:
                    tip = "Baseline logged. Keep rest ranges consistent and push +1 rep or set on the next session."
                elif len(rep_avgs) >= 2 and rep_avgs[-1] > rep_avgs[-2]:
                    tip = "Upward progression detected. Hold your rest window and lock in clean reps."
                else:
                    tip = "Watch fatigue/recovery. If rest is drifting, standardize it before adding volume."
                ins_hdr = Label(
                    text="Training Insight",
                    font_size="12.5sp",
                    bold=True,
                    size_hint_y=None,
                    height=22,
                    halign="left",
                    color=BLUE,
                )
                ins_hdr.bind(size=ins_hdr.setter("text_size"))
                ins_body = Label(
                    text=tip, font_size="12.5sp", halign="left", valign="top", color=WHITE
                )
                ins_body.bind(size=ins_body.setter("text_size"))
                insight_card.add_widget(ins_hdr)
                insight_card.add_widget(ins_body)
                box.add_widget(insight_card)

                pr_card = BoxLayout(
                    orientation="vertical", padding=10, spacing=4, size_hint_y=None, height=64
                )
                style_box(pr_card, bg_rgba=TABLE_BG, border_rgba=ORANGE, border_width=1.0)
                pr_lbl = Label(
                    text=f"PR Avg: {best_avg:.1f} | Sessions: {len(history)} | Sum: {sum(total_sums):.0f}",
                    font_size="12.5sp",
                    bold=True,
                    halign="left",
                    valign="middle",
                    color=ORANGE,
                )
                pr_lbl.bind(size=pr_lbl.setter("text_size"))
                pr_card.add_widget(pr_lbl)
                box.add_widget(pr_card)
                box.add_widget(Widget(size_hint_y=1))
                panel_container.add_widget(box)

            elif tab_name == "Reps":
                box = BoxLayout(orientation="vertical", spacing=8)
                hdr = Label(
                    text=f"Average Reps / Sets (Yellow = Avg {avg_reps:.1f}, Orange = PR)",
                    font_size="12sp",
                    bold=True,
                    size_hint_y=None,
                    height=24,
                    halign="left",
                    color=GREEN,
                )
                hdr.bind(size=hdr.setter("text_size"))
                chart = ProgressChartWidget(
                    series=reps_series,
                    mode="line",
                    line_color=BLUE,
                    avg_val=avg_reps,
                    pr_index=pr_rep_idx,
                    size_hint_y=1,
                )
                box.add_widget(hdr)
                box.add_widget(chart)
                panel_container.add_widget(box)

            elif tab_name == "Rest":
                box = BoxLayout(orientation="vertical", spacing=8)
                hdr = Label(
                    text=f"Rest Time Bars (Yellow = Avg {avg_rest:.0f}s, Green = Peak)",
                    font_size="12sp",
                    bold=True,
                    size_hint_y=None,
                    height=24,
                    halign="left",
                    color=ORANGE,
                )
                hdr.bind(size=hdr.setter("text_size"))
                chart = ProgressChartWidget(
                    series=rest_series,
                    mode="bar",
                    line_color=ORANGE,
                    unit="s",
                    avg_val=avg_rest,
                    pr_index=pr_rest_idx,
                    size_hint_y=1,
                )
                box.add_widget(hdr)
                box.add_widget(chart)
                panel_container.add_widget(box)

            else:
                scroll = ScrollView(do_scroll_x=False, do_scroll_y=True, size_hint_y=1)
                h_box = BoxLayout(orientation="vertical", spacing=8, size_hint_y=None)
                h_box.bind(minimum_height=h_box.setter("height"))
                scroll.add_widget(h_box)
                if not history:
                    h_box.add_widget(Label(text="No history found yet.", size_hint_y=None, height=44))
                else:
                    for item in reversed(history):
                        detail_txt = (
                            f"Sets: {item['sets']} | Rest: {item['rest']} | Notes: {item['notes']}"
                        )
                        card = BoxLayout(
                            orientation="vertical",
                            padding=10,
                            spacing=4,
                            size_hint_y=None,
                            height=106,
                        )
                        style_box(
                            card,
                            bg_rgba=TABLE_BG,
                            border_rgba=(0.35, 0.42, 0.58, 1),
                            border_width=1.0,
                        )
                        top_txt = (
                            f"Wk {item['frac']} (#{item['week']}) | {item['loop']} | "
                            f"{SHORT_DAYS.get(item['day'], item['day'][:3])}"
                        )
                        top_lbl = Label(
                            text=shape_display_text(top_txt),
                            font_name=ARABIC_FONT if has_arabic(item["loop"]) else "Roboto",
                            font_size="12sp",
                            bold=True,
                            size_hint_y=None,
                            height=22,
                            halign="left",
                            valign="middle",
                            color=GREEN,
                        )
                        top_lbl.bind(size=top_lbl.setter("text_size"))
                        d_lbl = Label(
                            text=shape_display_text(detail_txt),
                            font_name=ARABIC_FONT if has_arabic(detail_txt) else "Roboto",
                            font_size="12sp",
                            size_hint_y=1,
                            halign="left",
                            valign="top",
                            color=WHITE,
                        )
                        d_lbl.bind(size=d_lbl.setter("text_size"))
                        card.add_widget(top_lbl)
                        card.add_widget(d_lbl)
                        h_box.add_widget(card)
                panel_container.add_widget(scroll)

        for t_name in tab_names:
            btn = Button(text=t_name, font_size="12sp", bold=True, background_normal="")
            btn.bind(on_release=lambda inst, name=t_name: _render_tab(name))
            tab_buttons[t_name] = btn
            tab_bar.add_widget(btn)

        root.add_widget(tab_bar)
        root.add_widget(panel_container)

        actions = BoxLayout(orientation="horizontal", spacing=8, size_hint_y=None, height=46)
        edit_btn = Button(
            text="Edit Exercise",
            background_normal="",
            background_color=ORANGE,
            color=BG,
            bold=True,
        )
        close_btn = Button(
            text="Close",
            background_normal="",
            background_color=(0.27, 0.28, 0.35, 1),
            color=WHITE,
            bold=True,
        )
        popup = Popup(
            title="Exercise Progress",
            content=root,
            size_hint=(0.98, 0.92),
            pos_hint={"center_x": 0.5, "center_y": 0.5},
        )

        def _go_edit(*a):
            idx_now = self.selected_index
            popup.dismiss()
            Clock.schedule_once(lambda dt: self.open_exercise_form_popup(idx_now), 0.05)

        edit_btn.bind(on_release=_go_edit)
        close_btn.bind(on_release=popup.dismiss)
        actions.add_widget(edit_btn)
        actions.add_widget(close_btn)
        root.add_widget(actions)

        _render_tab("Overview")
        popup.open()

    # ======================================
    # COLLECT PREVIOUSLY ADDED EXERCISES
    # ======================================
    def get_previous_exercises(self):
        seen = set()
        results = []
        week_nums = sorted(self.app_ref.get_week_numbers(), reverse=True)
        ordered_weeks = [self.app_ref.current_week] + [
            w for w in week_nums if w != self.app_ref.current_week
        ]
        for wk in ordered_weeks:
            wk_data = self.app_ref.data.get(str(wk), {})
            ordered_days = [self.app_ref.current_day] + [
                d for d in DAYS if d != self.app_ref.current_day
            ]
            for day in ordered_days:
                for ex in reversed(wk_data.get(day, [])):
                    if not isinstance(ex, dict):
                        continue
                    name = str(ex.get("exercise", "")).strip()
                    if not name or name == "-":
                        continue
                    key = name.lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    results.append(
                        {
                            "exercise": name,
                            "sets": str(ex.get("sets", ex.get("reps", "-")) or "-"),
                            "rest": str(ex.get("rest", "-") or "-"),
                            "notes": str(ex.get("notes", "-") or "-"),
                            "source": f"Wk {wk} | {SHORT_DAYS.get(day, day[:3])}",
                        }
                    )
        return results

    # ======================================
    # CREATE / EDIT EXERCISE POPUP
    # ======================================
    def open_exercise_form_popup(self, edit_index=None):
        week_data = self.app_ref.get_current_week_data()
        day_list = week_data.get(self.app_ref.current_day, [])
        is_edit = edit_index is not None and 0 <= edit_index < len(day_list)
        existing = ensure_exercise_meta(day_list[edit_index]) if is_edit else None

        init_exercise = "" if not is_edit else str(existing.get("exercise", ""))
        init_sets = (
            ""
            if not is_edit or str(existing.get("sets", "-")) == "-"
            else str(existing.get("sets", ""))
        )
        init_rest = (
            ""
            if not is_edit or str(existing.get("rest", "-")) == "-"
            else str(existing.get("rest", ""))
        )
        init_notes = (
            ""
            if not is_edit or str(existing.get("notes", "-")) == "-"
            else str(existing.get("notes", ""))
        )

        box = BoxLayout()
        scroll = wrap_popup_scroll(box, padding=10, spacing=8)

        copy_state = {"include_details": False}
        top_copy_bar = BoxLayout(orientation="horizontal", spacing=6, size_hint_y=None, height=38)
        copy_prev_btn = Button(
            text="Copy Previous Exercise",
            font_size="12sp",
            bold=True,
            background_normal="",
            background_color=HEADER_BG,
            color=BLUE,
        )
        details_toggle_btn = Button(
            text="With Sets/Rest: OFF",
            size_hint_x=0.52,
            font_size="11sp",
            bold=True,
            background_normal="",
            background_color=FIELD_BG,
            color=WHITE,
        )

        def _toggle_details(*a):
            copy_state["include_details"] = not copy_state["include_details"]
            details_toggle_btn.text = (
                "With Sets/Rest: ON" if copy_state["include_details"] else "With Sets/Rest: OFF"
            )
            details_toggle_btn.color = GREEN if copy_state["include_details"] else WHITE

        details_toggle_btn.bind(on_release=_toggle_details)
        top_copy_bar.add_widget(copy_prev_btn)
        top_copy_bar.add_widget(details_toggle_btn)

        form_grid = GridLayout(cols=2, spacing=8, size_hint_y=None, height=160)
        popup_inputs = {}
        specs = [
            ("Exercise Name", "exercise", init_exercise, False),
            ("Sets", "sets", init_sets, False),
            ("Rest Time", "rest", init_rest, False),
            ("Notes", "notes", init_notes, True),
        ]
        for lbl_txt, key, init_val, is_multi in specs:
            cell = BoxLayout(orientation="vertical", spacing=2, size_hint_y=None, height=76)
            lbl = Label(
                text=lbl_txt,
                font_size="12sp",
                bold=True,
                size_hint_y=None,
                height=20,
                halign="left",
                valign="middle",
                color=WHITE,
            )
            lbl.bind(size=lbl.setter("text_size"))
            f_box, ti, _ = self._make_overlay_input(
                initial_text=init_val,
                hint_text=lbl_txt,
                height=44,
                font_size="14sp",
                multiline=is_multi,
            )
            cell.add_widget(lbl)
            cell.add_widget(f_box)
            form_grid.add_widget(cell)
            popup_inputs[key] = ti

        popup = Popup(
            title="Exercise Manager - Edit" if is_edit else "Exercise Manager - Add",
            content=scroll,
            size_hint=(0.96, 0.56),
            pos_hint={"center_x": 0.5, "center_y": 0.55},
        )

        def _open_picker(*a):
            prev_list = self.get_previous_exercises()
            search_ti = TextInput(
                hint_text="Filter previous exercises...",
                multiline=False,
                size_hint_y=None,
                height=40,
                font_name=ARABIC_FONT,
                font_size="13sp",
                background_normal="",
                background_active="",
                background_color=FIELD_BG,
                foreground_color=WHITE,
                cursor_color=BLUE,
                padding=[8, 8, 8, 8],
            )
            items_box = BoxLayout(orientation="vertical", spacing=6, size_hint_y=None)
            items_box.bind(minimum_height=items_box.setter("height"))
            picker_root = BoxLayout(orientation="vertical", padding=8, spacing=6)
            picker_popup = Popup(
                title="Previous Exercises",
                content=picker_root,
                size_hint=(0.94, 0.72),
                pos_hint={"center_x": 0.5, "center_y": 0.52},
            )

            def _populate(query=""):
                items_box.clear_widgets()
                q = query.strip().lower()
                filtered = [
                    item for item in prev_list if not q or q in item["exercise"].lower()
                ]
                if not filtered:
                    items_box.add_widget(
                        Label(
                            text="No matching previous exercises.",
                            size_hint_y=None,
                            height=44,
                            color=(0.7, 0.72, 0.82, 1),
                        )
                    )
                    return
                for item in filtered:
                    btn = Button(
                        text=shape_display_text(f"{item['exercise']} ({item['source']})"),
                        font_name=ARABIC_FONT if has_arabic(item["exercise"]) else "Roboto",
                        size_hint_y=None,
                        height=46,
                        font_size="13sp",
                        halign="left",
                        valign="middle",
                        background_normal="",
                        background_color=TABLE_BG,
                        color=WHITE,
                    )
                    btn.bind(
                        size=lambda inst, sz: setattr(inst, "text_size", (sz[0] - 14, sz[1] - 6))
                    )

                    def _pick(inst, chosen=item):
                        popup_inputs["exercise"].text = chosen["exercise"]
                        if copy_state["include_details"]:
                            popup_inputs["sets"].text = (
                                "" if chosen["sets"] == "-" else chosen["sets"]
                            )
                            popup_inputs["rest"].text = (
                                "" if chosen["rest"] == "-" else chosen["rest"]
                            )
                            popup_inputs["notes"].text = (
                                "" if chosen["notes"] == "-" else chosen["notes"]
                            )
                        picker_popup.dismiss()

                    btn.bind(on_release=_pick)
                    items_box.add_widget(btn)

            search_ti.bind(text=lambda inst, val: _populate(val))
            _populate("")
            inner_scroll = ScrollView(do_scroll_x=False, do_scroll_y=True)
            inner_scroll.add_widget(items_box)
            close_picker = Button(
                text="Close",
                size_hint_y=None,
                height=38,
                background_normal="",
                background_color=(0.27, 0.28, 0.35, 1),
                color=WHITE,
            )
            close_picker.bind(on_release=picker_popup.dismiss)
            picker_root.add_widget(search_ti)
            picker_root.add_widget(inner_scroll)
            picker_root.add_widget(close_picker)
            picker_popup.open()

        copy_prev_btn.bind(on_release=_open_picker)

        actions = BoxLayout(orientation="horizontal", spacing=8, size_hint_y=None, height=44)
        cancel_btn = Button(
            text="Cancel",
            background_normal="",
            background_color=(0.27, 0.28, 0.35, 1),
            color=WHITE,
            bold=True,
        )
        save_btn = Button(
            text="Save Changes" if is_edit else "Save Exercise",
            background_normal="",
            background_color=BLUE if is_edit else GREEN,
            color=BG,
            bold=True,
        )

        def _submit(*a):
            ex_name = popup_inputs["exercise"].text.strip()
            if not ex_name:
                self.show_info_popup("Warning", "Please enter an exercise name first.")
                return
            sets_val = popup_inputs["sets"].text.strip() or "-"
            rest_val = popup_inputs["rest"].text.strip() or "-"
            notes_val = popup_inputs["notes"].text.strip() or "-"
            target_list = week_data.setdefault(self.app_ref.current_day, [])
            if is_edit:
                target = ensure_exercise_meta(target_list[edit_index])
                target["exercise"] = ex_name
                target["sets"] = sets_val
                target["rest"] = rest_val
                target["notes"] = notes_val
                target.pop("reps", None)
            else:
                target_list.append(
                    {
                        "uid": uuid.uuid4().hex[:8],
                        "exercise": ex_name,
                        "sets": sets_val,
                        "rest": rest_val,
                        "notes": notes_val,
                    }
                )
            self.app_ref.save_data()
            self.selected_index = None
            self.refresh_all()
            popup.dismiss()

        cancel_btn.bind(on_release=popup.dismiss)
        save_btn.bind(on_release=_submit)
        actions.add_widget(cancel_btn)
        actions.add_widget(save_btn)

        box.add_widget(top_copy_bar)
        box.add_widget(form_grid)
        box.add_widget(actions)
        popup.open()
        Clock.schedule_once(lambda dt: setattr(popup_inputs["exercise"], "focus", True), 0.05)

    # ======================================
    # LOOP MANAGEMENT
    # ======================================
    def open_loop_form_popup(self, mode="add", target_idx=None, on_done=None):
        is_edit = mode == "edit"
        if is_edit:
            if target_idx is None or not (0 <= target_idx < len(self.app_ref.loops)):
                return
            loop = self.app_ref.loops[target_idx]
            init_name = loop.get("name", "")
            init_weeks = max(1, int(loop.get("weeks", 4)))
            init_date = date.today()
        else:
            init_name = ""
            init_weeks = 4
            init_date = date.today()

        box = BoxLayout()
        outer_scroll = wrap_popup_scroll(box, padding=12, spacing=8)
        name_input = make_loop_input(text=init_name, hint_text="Required: enter loop name...")
        state = {"weeks": init_weeks, "start_date": init_date}

        length_row = BoxLayout(orientation="horizontal", spacing=6, size_hint_y=None, height=40)
        minus_wk = Button(
            text="-1 Wk", background_normal="", background_color=FIELD_BG, color=WHITE, bold=True
        )
        length_lbl = Label(text=f"Length: {state['weeks']} wks", color=BLUE, bold=True)
        plus_wk = Button(
            text="+1 Wk", background_normal="", background_color=FIELD_BG, color=WHITE, bold=True
        )

        def _sync_length_lbl():
            length_lbl.text = f"Length: {state['weeks']} wks"

        minus_wk.bind(
            on_release=lambda *a: (
                state.__setitem__("weeks", max(1, state["weeks"] - 1)),
                _sync_length_lbl(),
            )
        )
        plus_wk.bind(
            on_release=lambda *a: (
                state.__setitem__("weeks", state["weeks"] + 1),
                _sync_length_lbl(),
            )
        )
        length_row.add_widget(minus_wk)
        length_row.add_widget(length_lbl)
        length_row.add_widget(plus_wk)

        date_row = BoxLayout(orientation="horizontal", spacing=6, size_hint_y=None, height=40)
        date_lbl = Label(
            text=f"Phone Calendar Date: {state['start_date'].isoformat()}", color=GREEN, bold=True
        )
        sync_today_btn = Button(
            text="Use Today",
            size_hint_x=0.34,
            background_normal="",
            background_color=FIELD_BG,
            color=WHITE,
            bold=True,
        )
        sync_today_btn.bind(
            on_release=lambda *a: (
                state.__setitem__("start_date", date.today()),
                setattr(date_lbl, "text", f"Phone Calendar Date: {date.today().isoformat()}"),
            )
        )
        date_row.add_widget(date_lbl)
        date_row.add_widget(sync_today_btn)

        form_popup = Popup(
            title="Exercise Manager - Edit Loop" if is_edit else "Exercise Manager - Add New Loop",
            content=outer_scroll,
            size_hint=(0.94, 0.50),
            pos_hint={"center_x": 0.5, "center_y": 0.54},
        )

        actions = BoxLayout(orientation="horizontal", spacing=8, size_hint_y=None, height=44)
        cancel_btn = Button(
            text="Cancel",
            background_normal="",
            background_color=(0.27, 0.28, 0.35, 1),
            color=WHITE,
            bold=True,
        )
        confirm_btn = Button(
            text="Update Loop" if is_edit else "Create Loop",
            background_normal="",
            background_color=GREEN if is_edit else BLUE,
            color=BG,
            bold=True,
        )

        def _submit(*a):
            new_name = name_input.text.strip()
            if not new_name:
                self.show_info_popup("Name Required", "Please enter a loop name first.")
                return
            exclude = target_idx if is_edit else None
            if self.app_ref.loop_name_exists(new_name, exclude_idx=exclude):
                self.show_info_popup("Duplicate Name", f"'{new_name}' already exists.")
                return
            if is_edit:
                self.app_ref.rename_loop(target_idx, new_name)
                loop_obj = self.app_ref.loops[target_idx]
                loop_obj["weeks"] = state["weeks"]
                loop_obj["start_date"] = state["start_date"].isoformat()
                self.app_ref.ensure_loop_weeks_exist(target_idx)
                self.app_ref.save_data()
            else:
                self.app_ref.create_loop_with_weeks(
                    name=new_name,
                    length_weeks=state["weeks"],
                    start_date_str=state["start_date"].isoformat(),
                )
            self.refresh_all()
            form_popup.dismiss()
            if on_done:
                on_done()

        cancel_btn.bind(on_release=form_popup.dismiss)
        confirm_btn.bind(on_release=_submit)
        actions.add_widget(cancel_btn)
        actions.add_widget(confirm_btn)

        box.add_widget(name_input)
        box.add_widget(length_row)
        box.add_widget(date_row)
        box.add_widget(actions)
        form_popup.open()
        Clock.schedule_once(lambda dt: setattr(name_input, "focus", True), 0.05)

    def open_delete_loop_mode_popup(self, loop_idx, on_done=None):
        if loop_idx < 0 or loop_idx >= len(self.app_ref.loops):
            return
        lp_name = self.app_ref.loops[loop_idx].get("name", f"Loop {loop_idx + 1}")
        affected_count = sum(
            1
            for w in self.app_ref.get_week_numbers()
            if self.app_ref.get_week_loop_name(w) == lp_name
        )
        box = BoxLayout()
        outer = wrap_popup_scroll(box, padding=12, spacing=8)

        info_lbl = Label(
            text=shape_display_text(
                f"Delete [{lp_name}] ({affected_count} wks): also delete its weeks?"
            ),
            font_name=ARABIC_FONT if has_arabic(lp_name) else "Roboto",
            font_size="13.5sp",
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=54,
            color=WHITE,
        )
        info_lbl.bind(size=info_lbl.setter("text_size"))

        with_weeks_btn = Button(
            text="Delete Loop + All Its Weeks",
            size_hint_y=None,
            height=44,
            font_size="13.5sp",
            bold=True,
            background_normal="",
            background_color=ORANGE,
            color=BG,
        )
        keep_weeks_btn = Button(
            text="Delete Loop Only (Keep Weeks in All)",
            size_hint_y=None,
            height=44,
            font_size="13sp",
            bold=True,
            background_normal="",
            background_color=BLUE,
            color=BG,
        )
        cancel_btn = Button(
            text="Cancel",
            size_hint_y=None,
            height=40,
            font_size="13sp",
            bold=True,
            background_normal="",
            background_color=(0.27, 0.28, 0.35, 1),
            color=WHITE,
        )
        mode_popup = Popup(
            title="Exercise Manager - Delete Loop",
            content=outer,
            size_hint=(0.94, 0.42),
            pos_hint={"center_x": 0.5, "center_y": 0.52},
        )

        def _finish(delete_weeks):
            self.app_ref.delete_loop(loop_idx, delete_weeks=delete_weeks)
            self.selected_index = None
            self.moving_index = None
            self.reset_form()
            self.refresh_all()
            mode_popup.dismiss()
            if on_done:
                on_done()

        with_weeks_btn.bind(on_release=lambda *a: _finish(True))
        keep_weeks_btn.bind(on_release=lambda *a: _finish(False))
        cancel_btn.bind(on_release=mode_popup.dismiss)

        box.add_widget(info_lbl)
        box.add_widget(with_weeks_btn)
        box.add_widget(keep_weeks_btn)
        box.add_widget(cancel_btn)
        mode_popup.open()

    def open_loop_popup(self):
        loop = self.app_ref.get_active_loop()
        today_device = date.today()
        box = BoxLayout()
        outer_scroll = wrap_popup_scroll(box, padding=12, spacing=8)
        popup = Popup(
            title="Exercise Manager - Loops",
            content=outer_scroll,
            size_hint=(0.96, 0.64),
            pos_hint={"center_x": 0.5, "center_y": 0.52},
        )

        loop_bar = BoxLayout(orientation="horizontal", spacing=6, size_hint_x=None, height=38)
        loop_bar.bind(minimum_width=loop_bar.setter("width"))
        for idx_l, lp in enumerate(self.app_ref.loops):
            lp_name = lp.get("name", f"Loop {idx_l + 1}")
            is_act = idx_l == self.app_ref.active_loop_idx
            b = Button(
                text=lp_name,
                size_hint_x=None,
                width=calc_loop_btn_width(lp_name),
                font_size="12sp",
                bold=True,
                background_normal="",
                background_color=BLUE if is_act else FIELD_BG,
                color=BG if is_act else WHITE,
            )
            apply_font(b, lp_name)

            def _switch_loop(inst, i=idx_l):
                self.app_ref.active_loop_idx = i
                self.app_ref.current_week = self.app_ref.get_calendar_current_week_num(i)
                self.app_ref.ensure_week_exists(self.app_ref.current_week)
                self.app_ref.save_data()
                self.refresh_all()
                popup.dismiss()
                Clock.schedule_once(lambda dt: self.open_loop_popup(), 0.05)

            b.bind(on_release=_switch_loop)
            loop_bar.add_widget(b)

        loop_scroll = ScrollView(do_scroll_x=True, do_scroll_y=False, size_hint_y=None, height=40)
        loop_scroll.add_widget(loop_bar)

        prog = self.app_ref.get_dynamic_loop_progress()
        info_lbl = Label(
            text=shape_display_text(
                f"Active: {loop['name']} | {loop['weeks']} wks | "
                f"Today: {today_device.isoformat()} | OVR: {prog['overflow_weeks']}"
            ),
            font_name=ARABIC_FONT if has_arabic(loop["name"]) else "Roboto",
            size_hint_y=None,
            height=34,
            font_size="12sp",
            color=GREEN,
        )

        add_loop_btn = Button(
            text="+ Add New Loop",
            size_hint_y=None,
            height=44,
            background_normal="",
            background_color=BLUE,
            color=BG,
            bold=True,
        )
        add_loop_btn.bind(
            on_release=lambda *a: (
                popup.dismiss(),
                Clock.schedule_once(lambda dt: self.open_loop_form_popup(mode="add"), 0.05),
            )
        )

        edit_loop_btn = Button(
            text="Edit Active Loop",
            size_hint_y=None,
            height=44,
            background_normal="",
            background_color=GREEN,
            color=BG,
            bold=True,
        )
        edit_loop_btn.bind(
            on_release=lambda *a: (
                popup.dismiss(),
                Clock.schedule_once(
                    lambda dt: self.open_loop_form_popup(
                        mode="edit", target_idx=self.app_ref.active_loop_idx
                    ),
                    0.05,
                ),
            )
        )

        del_loop_btn = Button(
            text="Delete Active Loop",
            size_hint_y=None,
            height=42,
            background_normal="",
            background_color=(0.55, 0.25, 0.25, 1),
            color=WHITE,
            bold=True,
        )

        def _delete_loop(*a):
            if len(self.app_ref.loops) <= 1:
                self.show_info_popup("Exercise Manager", "At least one loop must remain.")
                return

            def _do_del():
                target_idx = self.app_ref.active_loop_idx
                self.open_delete_loop_mode_popup(target_idx, on_done=popup.dismiss)

            self.open_countdown_delete_popup(
                popup_title="Delete Loop",
                prompt_text=f"Delete loop [{loop.get('name')}]?",
                confirm_label="Continue",
                on_confirm=_do_del,
            )

        del_loop_btn.bind(on_release=_delete_loop)

        close_btn = Button(
            text="Close",
            size_hint_y=None,
            height=40,
            background_normal="",
            background_color=(0.27, 0.28, 0.35, 1),
            color=WHITE,
        )
        close_btn.bind(on_release=popup.dismiss)

        box.add_widget(loop_scroll)
        box.add_widget(info_lbl)
        box.add_widget(add_loop_btn)
        box.add_widget(edit_loop_btn)
        box.add_widget(del_loop_btn)
        box.add_widget(close_btn)
        popup.open()

    # ======================================
    # REUSABLE ARABIC OVERLAY INPUT HELPER
    # ======================================
    def _make_overlay_input(
        self,
        initial_text="",
        hint_text="",
        height=44,
        font_size="14sp",
        multiline=False,
    ):
        field_box = FloatLayout(size_hint_y=None, height=height)
        ti = NewlineTextInput(
            text=initial_text,
            hint_text=hint_text,
            multiline=multiline,
            size_hint=(1, 1),
            pos_hint={"x": 0, "y": 0},
            font_name=ARABIC_FONT,
            font_size=font_size,
            background_normal="",
            background_active="",
            background_color=FIELD_BG,
            foreground_color=WHITE,
            cursor_color=BLUE,
            padding=[8, 8, 8, 8] if multiline else [8, 0, 8, 0],
            halign="left",
        )
        overlay_lbl = Label(
            text="",
            size_hint=(1, 1),
            pos_hint={"x": 0, "y": 0},
            font_name=ARABIC_FONT,
            font_size=font_size,
            halign="right",
            valign="top" if multiline else "middle",
            color=WHITE,
            opacity=0,
        )

        def _update_layout(inst, *args):
            inst.text_size = (
                max(0, inst.width - 16),
                max(0, inst.height - (16 if multiline else 0)),
            )

        overlay_lbl.bind(pos=_update_layout, size=_update_layout)

        def _refresh(*args):
            val = ti.text
            if not multiline:
                ti.scroll_y = 0
            if has_arabic(val):
                overlay_lbl.text = shape_display_text(val)
                overlay_lbl.opacity = 1
                ti.foreground_color = TRANSPARENT_TEXT
            else:
                overlay_lbl.text = ""
                overlay_lbl.opacity = 0
                ti.foreground_color = WHITE

        def _on_touch(inst, touch):
            if overlay_lbl.opacity > 0 and overlay_lbl.collide_point(*touch.pos):
                ti.focus = True
                _refresh()
                return True
            return False

        overlay_lbl.bind(on_touch_down=_on_touch)
        ti.bind(text=_refresh, focus=_refresh)
        _refresh()

        field_box.add_widget(ti)
        field_box.add_widget(overlay_lbl)
        return field_box, ti, overlay_lbl

    # ======================================
    # PER-FIELD EDITABLE POPUP
    # ======================================
    def open_single_field_popup(self, row_idx, col_key):
        week_data = self.app_ref.get_current_week_data()
        day_list = week_data.get(self.app_ref.current_day, [])
        if row_idx < 0 or row_idx >= len(day_list):
            return
        ex = ensure_exercise_meta(day_list[row_idx])
        raw_val = ex.get("sets", ex.get("reps", "-")) if col_key == "sets" else ex.get(col_key, "-")
        col_title = COLUMN_LABELS.get(col_key, col_key)
        ex_name = str(ex.get("exercise", "Exercise"))

        root = BoxLayout(orientation="vertical", padding=14, spacing=12)
        header_lbl = Label(
            text=shape_display_text(f"{col_title} - {ex_name}"),
            font_name=ARABIC_FONT if has_arabic(f"{col_title} {ex_name}") else "Roboto",
            font_size="14sp",
            bold=True,
            size_hint_y=None,
            height=28,
            halign="left",
            valign="middle",
            color=BLUE,
        )
        header_lbl.bind(size=header_lbl.setter("text_size"))

        initial = "" if str(raw_val).strip() in ("", "-") else str(raw_val)
        is_notes = col_key == "notes"
        field_box, ti, _ = self._make_overlay_input(
            initial_text=initial,
            hint_text=f"Enter {col_title.lower()}...",
            height=170 if is_notes else 64,
            font_size="16sp",
            multiline=True,
        )
        field_box.size_hint_y = 1
        field_box.height = 0

        quick_bar = None
        if col_key == "rest":
            quick_bar = GridLayout(cols=4, spacing=6, size_hint_y=None, height=38)
            for preset in ["30s", "60s", "90s", "2m"]:
                p_btn = Button(
                    text=preset,
                    font_size="12sp",
                    bold=True,
                    background_normal="",
                    background_color=FIELD_BG,
                    color=WHITE,
                )
                p_btn.bind(on_release=lambda inst, val=preset: setattr(ti, "text", val))
                quick_bar.add_widget(p_btn)

        btns = BoxLayout(orientation="horizontal", spacing=10, size_hint_y=None, height=48)
        clear_btn = Button(
            text="Clear",
            size_hint_x=0.32,
            font_size="13sp",
            bold=True,
            background_normal="",
            background_color=(0.27, 0.28, 0.35, 1),
            color=WHITE,
        )
        clear_btn.bind(on_release=lambda *args: setattr(ti, "text", ""))
        cancel_btn = Button(
            text="Cancel",
            size_hint_x=0.34,
            font_size="14sp",
            bold=True,
            background_normal="",
            background_color=ORANGE,
            color=BG,
        )
        save_btn = Button(
            text="Save",
            size_hint_x=0.34,
            font_size="14sp",
            bold=True,
            background_normal="",
            background_color=GREEN,
            color=BG,
        )
        popup = Popup(
            title=shape_display_text(f"Edit {col_title}"),
            title_font=ARABIC_FONT if has_arabic(col_title) else "Roboto",
            content=root,
            size_hint=(0.94, 0.62 if is_notes else 0.48),
            pos_hint={"center_x": 0.5, "center_y": 0.55},
        )

        def _save(*args):
            cleaned = ti.text.strip()
            if col_key == "exercise" and not cleaned:
                self.show_info_popup("Warning", "Please enter an exercise name first.")
                return
            new_val = cleaned if cleaned else "-"
            if col_key == "sets":
                ex["sets"] = new_val
                ex.pop("reps", None)
            else:
                ex[col_key] = new_val
            if self.editing_index == row_idx:
                self.reset_form()
            self.app_ref.save_data()
            self.refresh_all()
            popup.dismiss()

        save_btn.bind(on_release=_save)
        cancel_btn.bind(on_release=popup.dismiss)

        root.add_widget(header_lbl)
        root.add_widget(field_box)
        if quick_bar is not None:
            root.add_widget(quick_bar)
        btns.add_widget(clear_btn)
        btns.add_widget(cancel_btn)
        btns.add_widget(save_btn)
        root.add_widget(btns)
        popup.open()
        Clock.schedule_once(lambda dt: setattr(ti, "focus", True), 0.05)

    # ======================================
    # 2-SECOND COUNTDOWN POPUP FOR DELETE
    # ======================================
    def open_countdown_delete_popup(
        self, popup_title, prompt_text, confirm_label, on_confirm
    ):
        box = BoxLayout()
        outer = wrap_popup_scroll(box, padding=12, spacing=10)
        info_lbl = Label(
            text=shape_display_text(prompt_text),
            font_name=ARABIC_FONT,
            font_size="14sp",
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=48,
            color=WHITE,
        )
        info_lbl.bind(size=info_lbl.setter("text_size"))

        state = {"remaining": 2, "ready": False, "event": None}
        confirm_btn = Button(
            text=f"Wait ({state['remaining']}s)...",
            size_hint_y=None,
            height=42,
            font_size="13sp",
            bold=True,
            background_normal="",
            background_color=(0.45, 0.24, 0.24, 1),
            color=WHITE,
        )
        cancel_btn = Button(
            text="Cancel",
            size_hint_y=None,
            height=40,
            font_size="13sp",
            bold=True,
            background_normal="",
            background_color=(0.27, 0.28, 0.35, 1),
            color=WHITE,
        )
        confirm_popup = Popup(
            title=shape_display_text(popup_title),
            title_font=ARABIC_FONT if has_arabic(popup_title) else "Roboto",
            content=outer,
            size_hint=(0.88, 0.34),
            pos_hint={"center_x": 0.5, "center_y": 0.52},
        )

        def _stop_timer(*args):
            if state["event"] is not None:
                state["event"].cancel()
                state["event"] = None

        def _tick(dt):
            state["remaining"] -= 1
            if state["remaining"] > 0:
                confirm_btn.text = f"Wait ({state['remaining']}s)..."
                return True
            state["event"] = None
            state["ready"] = True
            confirm_btn.text = confirm_label
            confirm_btn.background_color = ORANGE
            confirm_btn.color = BG
            return False

        def _on_confirm_press(*args):
            if not state["ready"]:
                return
            _stop_timer()
            confirm_popup.dismiss()
            if on_confirm:
                on_confirm()

        confirm_btn.bind(on_release=_on_confirm_press)
        cancel_btn.bind(on_release=lambda *args: (_stop_timer(), confirm_popup.dismiss()))
        confirm_popup.bind(on_dismiss=_stop_timer)

        box.add_widget(info_lbl)
        box.add_widget(confirm_btn)
        box.add_widget(cancel_btn)
        state["event"] = Clock.schedule_interval(_tick, 1.0)
        confirm_popup.open()

    # ======================================
    # INSTANT POPUP FOR TOTAL COUNTER & NUMBERING MODE
    # ======================================
    def open_total_mode_popup(self):
        curr_wk = self.app_ref.current_week
        curr_loop = self.app_ref.get_week_loop_name(curr_wk)
        all_total = len(self.app_ref.get_week_numbers())
        loop_total = self.app_ref.get_loop_week_count(curr_loop)

        box = BoxLayout()
        outer = wrap_popup_scroll(box, padding=12, spacing=8)

        all_btn = Button(
            text=f"All ({all_total})",
            size_hint_y=None,
            height=42,
            font_size="13sp",
            bold=True,
            background_normal="",
            background_color=BLUE if not self.app_ref.total_count_show_loop else FIELD_BG,
            color=BG if not self.app_ref.total_count_show_loop else WHITE,
        )
        loop_label = (
            f"Loop: {curr_loop} ({loop_total})"
            if curr_loop != NO_LOOP_LABEL
            else f"Loop ({loop_total})"
        )
        loop_btn = Button(
            text=loop_label,
            size_hint_y=None,
            height=42,
            font_size="13sp",
            bold=True,
            background_normal="",
            background_color=BLUE if self.app_ref.total_count_show_loop else FIELD_BG,
            color=BG if self.app_ref.total_count_show_loop else WHITE,
        )
        apply_font(loop_btn, loop_label)

        rel_btn = Button(
            text=(
                "Numbering: Loop 1/N (Tap -> Global)"
                if self.app_ref.week_numbering_relative_to_loop
                else "Numbering: Global (Tap -> Loop 1/N)"
            ),
            size_hint_y=None,
            height=42,
            font_size="12sp",
            bold=True,
            background_normal="",
            background_color=GREEN if self.app_ref.week_numbering_relative_to_loop else HEADER_BG,
            color=BG if self.app_ref.week_numbering_relative_to_loop else WHITE,
        )
        close_btn = Button(
            text="Close",
            size_hint_y=None,
            height=38,
            font_size="13sp",
            bold=True,
            background_normal="",
            background_color=(0.27, 0.28, 0.35, 1),
            color=WHITE,
        )
        popup = Popup(
            title="Exercise Manager - Counter",
            content=outer,
            size_hint=(0.90, 0.38),
            pos_hint={"center_x": 0.5, "center_y": 0.52},
        )

        def _set_total_mode(show_loop):
            self.app_ref.total_count_show_loop = show_loop
            self.app_ref.save_data()
            self.refresh_all()
            popup.dismiss()

        def _toggle_rel(*args):
            self.app_ref.toggle_numbering_mode()
            self.refresh_all()
            popup.dismiss()

        all_btn.bind(on_release=lambda *args: _set_total_mode(False))
        loop_btn.bind(on_release=lambda *args: _set_total_mode(True))
        rel_btn.bind(on_release=_toggle_rel)
        close_btn.bind(on_release=popup.dismiss)

        box.add_widget(all_btn)
        box.add_widget(loop_btn)
        box.add_widget(rel_btn)
        box.add_widget(close_btn)
        popup.open()

    # ======================================
    # WEEKS POPUP
    # ======================================
    def open_add_week_options_popup(self, selected_weeks, parent_popup):
        selected_list = (
            sorted(set(selected_weeks))
            if isinstance(selected_weeks, (list, set, tuple))
            else ([selected_weeks] if selected_weeks is not None else [])
        )
        primary_src = selected_list[0] if selected_list else None

        box = BoxLayout()
        outer = wrap_popup_scroll(box, padding=12, spacing=8)
        chosen_loop_idx = {"idx": self.app_ref.active_loop_idx}

        loop_choice_bar = BoxLayout(orientation="horizontal", spacing=8, size_hint_x=None, height=40)
        loop_choice_bar.bind(minimum_width=loop_choice_bar.setter("width"))
        loop_choice_buttons = {}

        def _refresh_loop_choice_buttons():
            for idx_l, btn_l in loop_choice_buttons.items():
                active = chosen_loop_idx["idx"] == idx_l
                btn_l.background_color = BLUE if active else FIELD_BG
                btn_l.color = BG if active else WHITE

        for idx_l, lp in enumerate(self.app_ref.loops):
            lp_name = lp.get("name", f"Loop {idx_l + 1}")
            b = Button(
                text=lp_name,
                size_hint_x=None,
                width=calc_loop_btn_width(lp_name),
                font_size="13sp",
                bold=True,
                background_normal="",
            )
            apply_font(b, lp_name)
            b.bind(
                on_release=lambda inst, i=idx_l: (
                    chosen_loop_idx.__setitem__("idx", i),
                    _refresh_loop_choice_buttons(),
                )
            )
            loop_choice_buttons[idx_l] = b
            loop_choice_bar.add_widget(b)
        _refresh_loop_choice_buttons()

        loop_choice_scroll = ScrollView(
            do_scroll_x=True, do_scroll_y=False, size_hint_y=None, height=42
        )
        loop_choice_scroll.add_widget(loop_choice_bar)

        empty_btn = Button(
            text="+ Empty New Week",
            size_hint_y=None,
            height=44,
            font_size="14sp",
            bold=True,
            background_normal="",
            background_color=GREEN,
            color=BG,
        )
        if len(selected_list) > 1:
            copy_label = f"+ Copy {len(selected_list)} Selected Weeks"
        elif primary_src is not None:
            copy_label = f"+ Copy Week {primary_src} (Manual)"
        else:
            copy_label = "+ Copy Last Week (Manual)"

        copy_btn = Button(
            text=copy_label,
            size_hint_y=None,
            height=44,
            font_size="14sp",
            bold=True,
            background_normal="",
            background_color=BLUE,
            color=BG,
        )
        cancel_btn = Button(
            text="Cancel",
            size_hint_y=None,
            height=40,
            font_size="13sp",
            bold=True,
            background_normal="",
            background_color=(0.27, 0.28, 0.35, 1),
            color=WHITE,
        )
        choice_popup = Popup(
            title="New Week Options",
            content=outer,
            size_hint=(0.94, 0.38),
            pos_hint={"center_x": 0.5, "center_y": 0.52},
        )

        def _finish_create(do_copy):
            target_idx = chosen_loop_idx["idx"]
            self.app_ref.active_loop_idx = target_idx
            last_created = None
            if do_copy and len(selected_list) > 1:
                for src_wk in selected_list:
                    last_created = self.app_ref.create_next_week(
                        copy_from_last=True, source_week=src_wk, loop_idx=target_idx
                    )
            else:
                last_created = self.app_ref.create_next_week(
                    copy_from_last=do_copy, source_week=primary_src, loop_idx=target_idx
                )
            self.app_ref.current_week = last_created
            self.selected_index = None
            self.moving_index = None
            self.reset_form()
            self.refresh_all()
            choice_popup.dismiss()
            parent_popup.dismiss()

        empty_btn.bind(on_release=lambda *args: _finish_create(False))
        copy_btn.bind(on_release=lambda *args: _finish_create(True))
        cancel_btn.bind(on_release=choice_popup.dismiss)

        box.add_widget(loop_choice_scroll)
        box.add_widget(empty_btn)
        box.add_widget(copy_btn)
        box.add_widget(cancel_btn)
        choice_popup.open()

    def open_weeks_popup(self):
        box = BoxLayout(orientation="vertical", padding=12, spacing=8)
        popup = Popup(
            title="Exercise Manager - Weeks",
            content=box,
            size_hint=(0.96, 0.84),
            pos_hint={"center_x": 0.5, "center_y": 0.52},
        )

        picked_weeks = set()
        multi_mode = {"enabled": False}
        expanded_sections = set()
        last_tap = {"wk": None, "ts": 0.0}
        week_buttons = []

        top_multi_bar = BoxLayout(orientation="horizontal", spacing=6, size_hint_y=None, height=38)
        multi_toggle_btn = Button(
            text="Multi Select: OFF",
            font_size="12.5sp",
            bold=True,
            background_normal="",
            background_color=FIELD_BG,
            color=WHITE,
        )
        clear_multi_btn = Button(
            text="Clear (0)",
            size_hint_x=0.38,
            font_size="12.5sp",
            bold=True,
            background_normal="",
            background_color=(0.27, 0.28, 0.35, 1),
            color=WHITE,
        )
        top_multi_bar.add_widget(multi_toggle_btn)
        top_multi_bar.add_widget(clear_multi_btn)

        sync_now_btn = Button(
            text="Sync to Today (Real Time)",
            size_hint_y=None,
            height=38,
            font_size="12.5sp",
            bold=True,
            background_normal="",
            background_color=HEADER_BG,
            color=BLUE,
        )

        def _sync_today(*a):
            self.app_ref.current_week = self.app_ref.get_calendar_current_week_num(
                self.app_ref.active_loop_idx
            )
            self.app_ref.current_day = today_day_name()
            self.app_ref.ensure_week_exists(self.app_ref.current_week)
            self.app_ref.save_data()
            self.refresh_all()
            popup.dismiss()

        sync_now_btn.bind(on_release=_sync_today)

        delete_week_btn = Button(
            text="Delete Week",
            size_hint_y=None,
            height=42,
            font_size="13sp",
            bold=True,
            background_normal="",
            background_color=(0.55, 0.25, 0.25, 1),
            color=WHITE,
        )

        tree_scroll = ScrollView(do_scroll_x=False, do_scroll_y=True)
        tree_box = BoxLayout(orientation="vertical", spacing=8, size_hint_y=None)
        tree_box.bind(minimum_height=tree_box.setter("height"))
        tree_scroll.add_widget(tree_box)

        def _sync_multi_labels():
            cnt = len(picked_weeks)
            clear_multi_btn.text = f"Clear ({cnt})"
            if multi_mode["enabled"]:
                multi_toggle_btn.text = "Multi Select: ON"
                multi_toggle_btn.background_color = ORANGE
                multi_toggle_btn.color = BG
                delete_week_btn.text = f"Delete Selected ({cnt})" if cnt else "Delete Week"
            else:
                multi_toggle_btn.text = "Multi Select: OFF"
                multi_toggle_btn.background_color = FIELD_BG
                multi_toggle_btn.color = WHITE
                delete_week_btn.text = f"Delete Week {cnt}" if cnt == 1 else "Delete Week"

        def _refresh_week_button_colors():
            for wk_num, btn in week_buttons:
                is_picked = wk_num in picked_weeks
                is_curr = self.app_ref.current_week == wk_num
                if is_picked:
                    btn.background_color = GREEN
                    btn.color = BG
                elif is_curr:
                    btn.background_color = BLUE
                    btn.color = BG
                else:
                    btn.background_color = FIELD_BG
                    btn.color = WHITE
            _sync_multi_labels()

        multi_toggle_btn.bind(
            on_release=lambda *a: (
                multi_mode.__setitem__("enabled", not multi_mode["enabled"]),
                _refresh_week_button_colors(),
            )
        )
        clear_multi_btn.bind(
            on_release=lambda *a: (picked_weeks.clear(), _refresh_week_button_colors())
        )

        def _on_week_item_press(wk_num):
            now = time.monotonic()
            is_double_tap = (
                last_tap["wk"] == wk_num and (now - last_tap["ts"]) <= DOUBLE_TAP_INTERVAL
            )
            last_tap["wk"] = wk_num
            last_tap["ts"] = now
            if is_double_tap and not multi_mode["enabled"]:
                last_tap["wk"] = None
                last_tap["ts"] = 0.0
                self.select_week(wk_num)
                popup.dismiss()
                return
            if multi_mode["enabled"]:
                if wk_num in picked_weeks:
                    picked_weeks.remove(wk_num)
                else:
                    picked_weeks.add(wk_num)
            else:
                if picked_weeks == {wk_num}:
                    picked_weeks.clear()
                else:
                    picked_weeks.clear()
                    picked_weeks.add(wk_num)
            _refresh_week_button_colors()

        def _make_section(
            section_key, title_text, weeks_list, label_builder, accent_color=BLUE, is_arabic_title=False
        ):
            is_open = section_key in expanded_sections
            arrow = "v" if is_open else ">"
            section_card = BoxLayout(
                orientation="vertical", spacing=6, padding=6, size_hint_y=None
            )
            section_card.bind(minimum_height=section_card.setter("height"))
            style_box(
                section_card,
                bg_rgba=(0.13, 0.13, 0.20, 1),
                border_rgba=accent_color if is_open else (0.32, 0.36, 0.48, 1),
                border_width=1.2,
            )
            sec_btn = Button(
                text=(
                    shape_display_text(f"{arrow} {title_text} ({len(weeks_list)} wks)")
                    if is_arabic_title
                    else f"{arrow} {title_text} ({len(weeks_list)} wks)"
                ),
                font_name=ARABIC_FONT if is_arabic_title else "Roboto",
                size_hint_y=None,
                height=44,
                font_size="13.5sp",
                bold=True,
                halign="left",
                valign="middle",
                background_normal="",
                background_color=HEADER_BG if is_open else FIELD_BG,
                color=GREEN if is_open else WHITE,
            )
            sec_btn.bind(size=lambda inst, sz: setattr(inst, "text_size", (sz[0] - 14, sz[1] - 6)))

            def _toggle(inst, key=section_key):
                if key in expanded_sections:
                    expanded_sections.remove(key)
                else:
                    expanded_sections.add(key)
                _rebuild_loop_tree()

            sec_btn.bind(on_release=_toggle)
            section_card.add_widget(sec_btn)

            if is_open:
                w_grid = GridLayout(cols=2, spacing=6, size_hint_y=None)
                w_grid.bind(minimum_height=w_grid.setter("height"))
                if not weeks_list:
                    w_grid.add_widget(
                        Label(
                            text="No weeks in this section yet.",
                            size_hint_y=None,
                            height=40,
                            font_size="12.5sp",
                            color=(0.7, 0.72, 0.82, 1),
                        )
                    )
                    w_grid.add_widget(Widget(size_hint_y=None, height=40))
                else:
                    for idx_in_sec, w_num in enumerate(weeks_list, start=1):
                        marker = self.app_ref.get_week_status_dot(w_num)
                        w_btn = Button(
                            text=f"{marker} {label_builder(idx_in_sec, w_num)}",
                            font_size="13.5sp",
                            bold=True,
                            halign="center",
                            valign="middle",
                            size_hint_y=None,
                            height=46,
                            background_normal="",
                        )
                        w_btn.bind(on_release=lambda inst, wk=w_num: _on_week_item_press(wk))
                        week_buttons.append((w_num, w_btn))
                        w_grid.add_widget(w_btn)
                rows_count = max(1, (max(1, len(weeks_list)) + 1) // 2)
                w_grid.height = rows_count * 52
                section_card.add_widget(w_grid)
            return section_card

        def _rebuild_loop_tree():
            tree_box.clear_widgets()
            week_buttons.clear()
            all_weeks = self.app_ref.get_week_numbers()
            tree_box.add_widget(
                _make_section(
                    section_key="__ALL__",
                    title_text="All Weeks",
                    weeks_list=all_weeks,
                    label_builder=lambda _idx, w_num: f"Week {self.app_ref.get_loop_week_fraction(w_num)}",
                    accent_color=ORANGE,
                    is_arabic_title=False,
                )
            )
            loop_names = []
            for lp in self.app_ref.loops:
                nm = lp.get("name")
                if nm and nm not in loop_names:
                    loop_names.append(nm)
            for w in all_weeks:
                nm = self.app_ref.get_week_loop_name(w)
                if nm != NO_LOOP_LABEL and nm not in loop_names:
                    loop_names.append(nm)
            for lp_name in loop_names:
                lp_weeks = [w for w in all_weeks if self.app_ref.get_week_loop_name(w) == lp_name]
                tree_box.add_widget(
                    _make_section(
                        section_key=lp_name,
                        title_text=lp_name,
                        weeks_list=lp_weeks,
                        label_builder=lambda idx_in_loop, w_num, total=max(1, len(lp_weeks)): f"Week {idx_in_loop}/{total}",
                        accent_color=BLUE,
                        is_arabic_title=has_arabic(lp_name),
                    )
                )
            _refresh_week_button_colors()

        manage_loops_btn = Button(
            text="Manage Loops",
            size_hint_y=None,
            height=40,
            font_size="13sp",
            bold=True,
            background_normal="",
            background_color=BLUE,
            color=BG,
        )
        manage_loops_btn.bind(
            on_release=lambda *a: (
                popup.dismiss(),
                Clock.schedule_once(lambda dt: self.open_loop_popup(), 0.05),
            )
        )

        add_week_btn = Button(
            text="+ Add New Week",
            size_hint_y=None,
            height=44,
            font_size="14sp",
            bold=True,
            background_normal="",
            background_color=GREEN,
            color=BG,
        )
        add_week_btn.bind(
            on_release=lambda *args: self.open_add_week_options_popup(sorted(picked_weeks), popup)
        )

        def _on_delete_press(*args):
            targets = sorted(picked_weeks) if picked_weeks else [self.app_ref.current_week]
            all_nums = self.app_ref.get_week_numbers()
            if len(all_nums) - len(targets) < 1:
                self.show_info_popup("Exercise Manager", "At least one week must remain.")
                return
            prompt = (
                f"Delete {len(targets)} selected weeks permanently?"
                if len(targets) > 1
                else f"Delete Week {targets[0]} permanently?"
            )

            def _do_delete_weeks():
                for wk_del in sorted(targets, reverse=True):
                    self.app_ref.delete_week(wk_del)
                picked_weeks.clear()
                self.selected_index = None
                self.moving_index = None
                self.reset_form()
                self.refresh_all()
                _rebuild_loop_tree()

            self.open_countdown_delete_popup(
                popup_title="Delete Weeks",
                prompt_text=prompt,
                confirm_label="Delete Now",
                on_confirm=_do_delete_weeks,
            )

        delete_week_btn.bind(on_release=_on_delete_press)

        close_btn = Button(
            text="Close",
            size_hint_y=None,
            height=40,
            font_size="13sp",
            bold=True,
            background_normal="",
            background_color=(0.27, 0.28, 0.35, 1),
            color=WHITE,
        )
        close_btn.bind(on_release=popup.dismiss)

        _rebuild_loop_tree()
        box.add_widget(top_multi_bar)
        box.add_widget(sync_now_btn)
        box.add_widget(tree_scroll)
        box.add_widget(manage_loops_btn)
        box.add_widget(add_week_btn)
        box.add_widget(delete_week_btn)
        box.add_widget(close_btn)
        popup.open()

    def select_week(self, week_num):
        self.app_ref.current_week = week_num
        self.app_ref.ensure_week_exists(week_num)
        self.app_ref.save_data()
        self.selected_index = None
        self.moving_index = None
        self.reset_form()
        self.refresh_all()

    def select_day(self, day_name):
        self.app_ref.current_day = day_name
        self.app_ref.save_data()
        self.selected_index = None
        self.moving_index = None
        self.reset_form()
        self.refresh_all()

    def refresh_all(self):
        wk = self.app_ref.current_week
        dy = self.app_ref.current_day
        frac = self.app_ref.get_loop_week_fraction(wk)
        today_device = date.today()

        exact_bw = self.app_ref.get_week_body_weight(wk, fallback_last=False)
        disp_bw = self.app_ref.get_week_body_weight(wk, fallback_last=True)
        if exact_bw is not None:
            self.bw_top_btn.text = f"{exact_bw:.1f}kg"
        elif disp_bw is not None:
            self.bw_top_btn.text = f"{disp_bw:.1f}*"
        else:
            self.bw_top_btn.text = "--kg"

        self.week_box_btn.text = f"Wk {frac}"
        self.day_title_lbl.text = f"{SHORT_DAYS.get(dy, dy[:3])} - {frac}"

        loop = self.app_ref.get_active_loop()
        prog = self.app_ref.get_dynamic_loop_progress()
        in_box_tag = "IN" if prog["current_in_loop"] else "OVR*"
        status_marker = self.app_ref.get_week_status_dot(wk)
        self.loop_banner_lbl.text = (
            f"{loop['name']} | {today_device.strftime('%b %d')} | "
            f"Wk {frac} | {status_marker} {in_box_tag}"
        )
        apply_font(self.loop_banner_lbl, loop["name"])

        if self.app_ref.total_count_show_loop:
            lp_name = self.app_ref.get_week_loop_name(wk)
            lp_total = self.app_ref.get_loop_week_count(lp_name)
            self.total_weeks_btn.text = f"{lp_total}"
            self.total_weeks_btn.color = BLUE
        else:
            all_total = len(self.app_ref.get_week_numbers())
            self.total_weeks_btn.text = f"{all_total}"
            self.total_weeks_btn.color = ORANGE

        self.refresh_days_grid()
        self.refresh_rows()

    def refresh_days_grid(self):
        self.days_grid.clear_widgets()
        week_data = self.app_ref.get_current_week_data()
        active_day = self.app_ref.current_day
        for day in DAYS:
            count = len(week_data.get(day, []))
            is_active = day == active_day
            short_lbl = SHORT_DAYS.get(day, day[:3])
            mark = str(count) if count > 0 else "-"
            day_btn = Button(
                text=f"{short_lbl}\n({mark})",
                font_size="12sp",
                bold=True,
                halign="center",
                valign="middle",
                background_normal="",
                background_color=BLUE if is_active else (HEADER_BG if count > 0 else FIELD_BG),
                color=BG if is_active else WHITE,
            )
            day_btn.bind(size=lambda inst, sz: setattr(inst, "text_size", (sz[0] - 2, sz[1] - 2)))
            day_btn.bind(on_release=lambda inst, d=day: self.select_day(d))
            self.days_grid.add_widget(day_btn)

    # ======================================
    # INFORMATION POPUP
    # ======================================
    def show_info_popup(self, title, message):
        box = BoxLayout(orientation="vertical", padding=14, spacing=12)
        msg_lbl = Label(
            text=shape_display_text(message),
            font_name=ARABIC_FONT,
            font_size="15sp",
            halign="center",
            valign="middle",
            color=WHITE,
        )
        msg_lbl.bind(size=msg_lbl.setter("text_size"))
        close_btn = Button(
            text="Close",
            size_hint_y=None,
            height=44,
            font_size="14sp",
            bold=True,
            background_normal="",
            background_color=BLUE,
            color=BG,
        )
        box.add_widget(msg_lbl)
        box.add_widget(close_btn)
        popup = Popup(
            title=shape_display_text(title),
            title_font=ARABIC_FONT if has_arabic(title) else "Roboto",
            content=box,
            size_hint=(0.90, 0.30),
            pos_hint={"center_x": 0.5, "center_y": 0.52},
        )
        close_btn.bind(on_release=popup.dismiss)
        popup.open()

    # ======================================
    # REFRESH TABLE (LONG-PRESS MOVE)
    # ======================================
    def refresh_rows(self):
        self.rows_box.clear_widgets()
        week_data = self.app_ref.get_current_week_data()
        exercises = week_data.get(self.app_ref.current_day, [])

        if self.moving_index is not None and 0 <= self.moving_index < len(exercises):
            moving_ex = ensure_exercise_meta(exercises[self.moving_index])
            move_bar = BoxLayout(
                orientation="horizontal", spacing=8, padding=[8, 4], size_hint_y=None, height=40
            )
            style_box(move_bar, bg_rgba=(0.24, 0.20, 0.16, 1), border_rgba=ORANGE, border_width=1.2)
            move_lbl = Label(
                text=shape_display_text(
                    f"Moving #{self.moving_index + 1}: {moving_ex.get('exercise', '')} — tap target row"
                ),
                font_name=ARABIC_FONT if has_arabic(moving_ex.get("exercise", "")) else "Roboto",
                font_size="12sp",
                bold=True,
                halign="left",
                valign="middle",
                shorten=True,
                shorten_from="right",
                color=ORANGE,
            )
            move_lbl.bind(size=move_lbl.setter("text_size"))
            cancel_move_btn = Button(
                text="Cancel",
                size_hint_x=None,
                width=74,
                font_size="12sp",
                bold=True,
                background_normal="",
                background_color=(0.35, 0.25, 0.25, 1),
                color=WHITE,
            )
            cancel_move_btn.bind(on_release=lambda *a: self.cancel_move_mode())
            move_bar.add_widget(move_lbl)
            move_bar.add_widget(cancel_move_btn)
            self.rows_box.add_widget(move_bar)

        if not exercises:
            frac = self.app_ref.get_loop_week_fraction(self.app_ref.current_week)
            empty_lbl = Label(
                text=f"No exercises added for {self.app_ref.current_day} (Week {frac}).",
                font_size="14sp",
                size_hint_y=None,
                height=54,
                color=(0.65, 0.67, 0.78, 1),
            )
            self.rows_box.add_widget(empty_lbl)
            return

        for idx, ex in enumerate(exercises):
            ex = ensure_exercise_meta(ex)
            row_box = BoxLayout(orientation="horizontal", spacing=6, size_hint_y=None, height=54)
            is_sel = self.selected_index == idx
            is_moving = self.moving_index == idx

            order_btn = Button(
                text="Move" if is_moving else f"#{idx + 1}",
                size_hint_x=None,
                width=60,
                font_size="12sp",
                bold=True,
                background_normal="",
                background_color=ORANGE if is_moving else (GREEN if is_sel else HEADER_BG),
                color=BG if (is_moving or is_sel) else WHITE,
            )

            def _on_order_press(instance, r_idx=idx):
                self._start_row_hold(r_idx)

            def _on_order_release(instance, r_idx=idx):
                self._cancel_row_hold()
                if self._hold_triggered:
                    self._hold_triggered = False
                    return
                if self.moving_index is not None:
                    if self.moving_index == r_idx:
                        self.cancel_move_mode()
                    else:
                        self._complete_move_to(r_idx)
                    return
                self.selected_index = None if self.selected_index == r_idx else r_idx
                self.refresh_rows()

            order_btn.bind(on_press=_on_order_press, on_release=_on_order_release)
            row_box.add_widget(order_btn)

            row_grid = GridLayout(cols=4, spacing=6)
            cols = [
                ("exercise", ex.get("exercise", "-")),
                ("sets", ex.get("sets", ex.get("reps", "-"))),
                ("rest", ex.get("rest", "-")),
                ("notes", ex.get("notes", "-")),
            ]
            for col_key, raw_val in cols:
                raw_val = str(raw_val)
                preview_txt = format_preview(raw_val)
                truncated = is_text_truncated(raw_val)

                if is_moving:
                    cell_bg = (0.36, 0.27, 0.18, 1)
                elif is_sel:
                    cell_bg = (0.33, 0.36, 0.48, 1)
                elif truncated:
                    cell_bg = (0.22, 0.23, 0.33, 1)
                else:
                    cell_bg = TABLE_BG

                cell_btn = Button(
                    text=preview_txt,
                    font_size="13sp",
                    halign="center",
                    valign="middle",
                    background_normal="",
                    background_color=cell_bg,
                    color=ORANGE if is_moving else (BLUE if truncated else WHITE),
                )
                cell_btn.bind(
                    size=lambda inst, sz: setattr(
                        inst, "text_size", (max(0, sz[0] - 8), max(0, sz[1] - 4))
                    )
                )
                apply_font(cell_btn, raw_val)

                def _on_cell_press(instance, r_idx=idx):
                    self._start_row_hold(r_idx)

                def _on_cell_release(
                    instance,
                    r_idx=idx,
                    c_key=col_key,
                    val=raw_val,
                    ex_name=ex.get("exercise", "Exercise"),
                ):
                    self._cancel_row_hold()
                    if self._hold_triggered:
                        self._hold_triggered = False
                        return
                    if self.moving_index is not None:
                        if self.moving_index == r_idx:
                            self.cancel_move_mode()
                        else:
                            self._complete_move_to(r_idx)
                        return
                    self.on_cell_press(r_idx, c_key, val, ex_name)

                cell_btn.bind(on_press=_on_cell_press, on_release=_on_cell_release)
                row_grid.add_widget(cell_btn)

            row_box.add_widget(row_grid)
            self.rows_box.add_widget(row_box)

    # ======================================
    # CELL PRESS
    # ======================================
    def on_cell_press(self, row_idx, col_key, raw_val, ex_name):
        self.selected_index = row_idx
        self.refresh_rows()
        self.open_single_field_popup(row_idx, col_key)

    # ======================================
    # DELETE SELECTED
    # ======================================
    def delete_selected(self):
        week_data = self.app_ref.get_current_week_data()
        day_list = week_data.get(self.app_ref.current_day, [])
        if self.selected_index is None or self.selected_index >= len(day_list):
            self.show_info_popup("Exercise Manager", "Tap a row first to select it for deletion.")
            return
        del day_list[self.selected_index]
        self.selected_index = None
        self.moving_index = None
        self.app_ref.save_data()
        self.reset_form()
        self.refresh_all()

    # ======================================
    # RESET SELECTION
    # ======================================
    def reset_form(self):
        self.editing_index = None
        self.selected_index = None
        self.moving_index = None
        self._cancel_row_hold()
        self.save_btn.text = "+ Add Exercise"
        self.save_btn.background_color = GREEN
        self.refresh_rows()


# ==========================================
# MAIN APPLICATION
# ==========================================
class WorkoutKivyApp(App):
    title = "Exercise Manager"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.current_week = 1
        self.current_day = today_day_name()
        self._loaded_current_week = False
        self.week_numbering_relative_to_loop = False
        self.total_count_show_loop = False
        self.body_weight_kg = None
        self.body_weights = {}
        self.weight_goal_kg = 75.0
        self.loops = []
        self.active_loop_idx = 0
        self.week_loops = {}
        self.data = self.load_data()
        if not self._loaded_current_week:
            self.current_week = self.get_calendar_current_week_num(self.active_loop_idx)
        self.ensure_week_exists(self.current_week)

    def get_calendar_current_week_num(self, loop_idx=None):
        """Return the week number corresponding to today's calendar date within the loop."""
        idx = self.active_loop_idx if loop_idx is None else loop_idx
        if not (0 <= idx < len(self.loops)):
            return self.get_week_numbers()[0]
        loop = self.loops[idx]
        start_wk = max(1, int(loop.get("start_week", 1)))
        length = max(1, int(loop.get("weeks", 4)))
        start_str = loop.get("start_date") or date.today().isoformat()
        try:
            loop_start = date.fromisoformat(start_str)
        except ValueError:
            loop_start = date.today()
        elapsed_days = (date.today() - loop_start).days
        offset = 0 if elapsed_days < 0 else min(length - 1, elapsed_days // 7)
        target_wk = start_wk + offset
        all_weeks = self.get_week_numbers()
        if target_wk in all_weeks:
            return target_wk
        return all_weeks[-1] if all_weeks else 1

    def get_week_status_dot(self, week_num):
        """Simple ASCII marker: [x] for active/passed weeks, [ ] for future weeks."""
        cal_wk = self.get_calendar_current_week_num(self.active_loop_idx)
        return "[x]" if int(week_num) <= int(cal_wk) else "[ ]"

    def get_week_body_weight(self, week_num, fallback_last=True):
        key = str(week_num)
        if key in self.body_weights and self.body_weights[key] is not None:
            return float(self.body_weights[key])
        if not fallback_last:
            return None
        for w in sorted(self.get_week_numbers(), reverse=True):
            if (
                w <= int(week_num)
                and str(w) in self.body_weights
                and self.body_weights[str(w)] is not None
            ):
                return float(self.body_weights[str(w)])
        return None

    def set_week_body_weight(self, week_num, weight_kg):
        self.body_weights[str(week_num)] = round(float(weight_kg), 1)
        logged_weeks = [
            w
            for w in self.get_week_numbers()
            if str(w) in self.body_weights and self.body_weights[str(w)] is not None
        ]
        if logged_weeks:
            self.body_weight_kg = float(self.body_weights[str(max(logged_weeks))])

    def clear_week_body_weight(self, week_num):
        self.body_weights.pop(str(week_num), None)
        logged_weeks = [
            w
            for w in self.get_week_numbers()
            if str(w) in self.body_weights and self.body_weights[str(w)] is not None
        ]
        self.body_weight_kg = (
            float(self.body_weights[str(max(logged_weeks))]) if logged_weeks else None
        )

    def _empty_week(self):
        return {day: [] for day in DAYS}

    def loop_name_exists(self, name, exclude_idx=None):
        target = str(name).strip().lower()
        for idx, lp in enumerate(self.loops):
            if exclude_idx is not None and idx == exclude_idx:
                continue
            if str(lp.get("name", "")).strip().lower() == target:
                return True
        return False

    def get_active_loop(self):
        if not self.loops:
            self.loops = [
                {
                    "id": uuid.uuid4().hex[:8],
                    "name": "Loop 1",
                    "weeks": 4,
                    "start_week": 1,
                    "start_date": date.today().isoformat(),
                }
            ]
            self.active_loop_idx = 0
        idx = max(0, min(self.active_loop_idx, len(self.loops) - 1))
        self.active_loop_idx = idx
        loop = self.loops[idx]
        loop.setdefault("id", uuid.uuid4().hex[:8])
        loop.setdefault("name", f"Loop {idx + 1}")
        loop.setdefault("weeks", 4)
        loop.setdefault("start_week", 1)
        loop.setdefault("start_date", date.today().isoformat())
        return loop

    def rename_loop(self, loop_idx, new_name):
        if not (0 <= loop_idx < len(self.loops)):
            return
        cleaned = str(new_name).strip()
        if not cleaned:
            return
        old_name = self.loops[loop_idx].get("name")
        self.loops[loop_idx]["name"] = cleaned
        for wk_key, lp_name in list(self.week_loops.items()):
            if lp_name == old_name:
                self.week_loops[wk_key] = cleaned

    def delete_loop(self, loop_idx, delete_weeks=False):
        if len(self.loops) <= 1 or not (0 <= loop_idx < len(self.loops)):
            return
        removed = self.loops.pop(loop_idx)
        removed_name = removed.get("name")
        affected_keys = [
            wk_key for wk_key, lp_name in self.week_loops.items() if lp_name == removed_name
        ]
        if delete_weeks:
            for wk_key in affected_keys:
                self.data.pop(wk_key, None)
                self.week_loops.pop(wk_key, None)
                self.body_weights.pop(wk_key, None)
            self.reindex_weeks()
        else:
            for wk_key in affected_keys:
                self.week_loops[wk_key] = NO_LOOP_LABEL
        self.active_loop_idx = max(0, min(self.active_loop_idx, len(self.loops) - 1))
        if self.loops:
            self.current_week = self.get_calendar_current_week_num(self.active_loop_idx)
        self.save_data()

    def ensure_loop_weeks_exist(self, loop_idx):
        if not (0 <= loop_idx < len(self.loops)):
            return
        loop = self.loops[loop_idx]
        start_wk = max(1, int(loop.get("start_week", 1)))
        length = max(1, int(loop.get("weeks", 4)))
        lp_name = loop.get("name", f"Loop {loop_idx + 1}")
        for offset in range(length):
            wk_num = start_wk + offset
            wk_key = str(wk_num)
            if wk_key not in self.data:
                self.data[wk_key] = self._empty_week()
            self.week_loops[wk_key] = lp_name

    def create_loop_with_weeks(self, name, length_weeks, start_date_str=None):
        cleaned_name = str(name).strip()
        if not cleaned_name:
            raise ValueError("Loop name is required.")
        self.reindex_weeks()
        last_num = max(self.get_week_numbers())
        length_weeks = max(1, int(length_weeks))
        start_wk = last_num + 1
        new_loop = {
            "id": uuid.uuid4().hex[:8],
            "name": cleaned_name,
            "weeks": length_weeks,
            "start_week": start_wk,
            "start_date": start_date_str or date.today().isoformat(),
        }
        self.loops.append(new_loop)
        self.active_loop_idx = len(self.loops) - 1
        for offset in range(length_weeks):
            wk_num = start_wk + offset
            wk_key = str(wk_num)
            self.data[wk_key] = self._empty_week()
            self.week_loops[wk_key] = cleaned_name
        self.current_week = self.get_calendar_current_week_num(self.active_loop_idx)
        self.save_data()

    def get_loop_week_dates(self, loop, week_offset_1based):
        start_str = loop.get("start_date") or date.today().isoformat()
        try:
            loop_start = date.fromisoformat(start_str)
        except ValueError:
            loop_start = date.today()
        offset_days = max(0, (week_offset_1based - 1) * 7)
        wk_start = loop_start + timedelta(days=offset_days)
        wk_end = wk_start + timedelta(days=6)
        return wk_start, wk_end

    def week_is_in_active_loop(self, week_num):
        loop = self.get_active_loop()
        start_wk = max(1, int(loop.get("start_week", 1)))
        length = max(1, int(loop.get("weeks", 4)))
        return start_wk <= week_num < start_wk + length

    def get_week_loop_name(self, week_num):
        wk_key = str(week_num)
        if wk_key in self.week_loops and self.week_loops[wk_key]:
            return self.week_loops[wk_key]
        for lp in self.loops:
            s_wk = int(lp.get("start_week", 1))
            ln = max(1, int(lp.get("weeks", 4)))
            if s_wk <= week_num < s_wk + ln:
                return lp.get("name", NO_LOOP_LABEL)
        return self.get_active_loop().get("name", NO_LOOP_LABEL)

    def get_loop_week_fraction(self, week_num):
        all_weeks = self.get_week_numbers()
        lp_name = self.get_week_loop_name(week_num)
        same_loop_weeks = [w for w in all_weeks if self.get_week_loop_name(w) == lp_name]
        if week_num in same_loop_weeks:
            idx = same_loop_weeks.index(week_num) + 1
            total = max(1, len(same_loop_weeks))
            return f"{idx}/{total}"
        return f"{week_num}/{max(1, len(all_weeks))}"

    def get_filter_loops(self):
        names = ["All"]
        for lp in self.loops:
            nm = lp.get("name")
            if nm and nm not in names:
                names.append(nm)
        return names

    def get_loop_week_count(self, loop_name):
        if not loop_name or loop_name == "All":
            return len(self.get_week_numbers())
        return sum(1 for w in self.get_week_numbers() if self.get_week_loop_name(w) == loop_name)

    def get_dynamic_loop_progress(self):
        loop = self.get_active_loop()
        length = max(1, int(loop.get("weeks", 4)))
        start_wk = max(1, int(loop.get("start_week", 1)))
        end_wk = start_wk + length - 1
        wk_in_loop = max(1, min(length, self.current_week - start_wk + 1))
        all_weeks = self.get_week_numbers()
        overflow_weeks = sum(1 for w in all_weeks if w > end_wk)
        return {
            "wk_in_loop": wk_in_loop,
            "length": length,
            "overflow_weeks": overflow_weeks,
            "current_in_loop": self.week_is_in_active_loop(self.current_week),
        }

    def get_week_numbers(self):
        nums = []
        for key in self.data.keys():
            try:
                n = int(key)
                if n >= 1:
                    nums.append(n)
            except ValueError:
                pass
        if not nums:
            nums = [1]
        return sorted(set(nums))

    def get_displayed_week_number(self, week_num):
        all_weeks = self.get_week_numbers()
        if week_num not in all_weeks:
            return 1
        if not self.week_numbering_relative_to_loop:
            return week_num
        lp_name = self.get_week_loop_name(week_num)
        same_loop_weeks = [w for w in all_weeks if self.get_week_loop_name(w) == lp_name]
        if week_num in same_loop_weeks:
            return same_loop_weeks.index(week_num) + 1
        return week_num

    def toggle_numbering_mode(self):
        self.week_numbering_relative_to_loop = not self.week_numbering_relative_to_loop
        self.save_data()

    def reindex_weeks(self, deleted_week=None):
        ordered_nums = self.get_week_numbers()
        new_data, new_week_loops, new_weights, old_to_new = {}, {}, {}, {}
        for idx, old_num in enumerate(ordered_nums, start=1):
            old_key = str(old_num)
            new_key = str(idx)
            old_to_new[old_num] = idx
            new_data[new_key] = {
                day: [ensure_exercise_meta(copy.deepcopy(ex)) for ex in self.data[old_key].get(day, [])]
                for day in DAYS
            }
            new_week_loops[new_key] = self.week_loops.get(
                old_key, self.get_active_loop().get("name", "Loop 1")
            )
            if old_key in self.body_weights and self.body_weights[old_key] is not None:
                new_weights[new_key] = float(self.body_weights[old_key])

        self.data = new_data
        self.week_loops = new_week_loops
        self.body_weights = new_weights

        for loop in self.loops:
            old_start = int(loop.get("start_week", 1))
            loop["start_week"] = old_to_new.get(old_start, 1)

        if self.current_week in old_to_new:
            self.current_week = old_to_new[self.current_week]
        elif deleted_week is not None:
            self.current_week = min(deleted_week, len(ordered_nums))
        else:
            self.current_week = 1

    def create_next_week(self, copy_from_last=False, source_week=None, loop_idx=None):
        self.reindex_weeks()
        last_num = max(self.get_week_numbers())
        next_num = last_num + 1
        next_key = str(next_num)
        src_num = source_week if source_week is not None else last_num
        target_loop_idx = self.active_loop_idx if loop_idx is None else loop_idx
        target_loop = (
            self.loops[target_loop_idx]
            if 0 <= target_loop_idx < len(self.loops)
            else self.get_active_loop()
        )
        loop_name = target_loop.get("name", "Loop 1")

        if copy_from_last:
            src_key = str(src_num)
            self.ensure_week_exists(src_num)
            source_week_data = self.data[src_key]
            self.data[next_key] = {
                day: [
                    ensure_exercise_meta(copy.deepcopy(ex)) for ex in source_week_data.get(day, [])
                ]
                for day in DAYS
            }
            src_bw = self.get_week_body_weight(src_num, fallback_last=True)
            if src_bw is not None:
                self.body_weights[next_key] = float(src_bw)
        else:
            self.data[next_key] = self._empty_week()
        self.week_loops[next_key] = loop_name
        self.save_data()
        return next_num

    def delete_week(self, week_num):
        nums = self.get_week_numbers()
        if len(nums) <= 1:
            return
        key = str(week_num)
        if key in self.data:
            del self.data[key]
        self.week_loops.pop(key, None)
        self.body_weights.pop(key, None)
        self.reindex_weeks(deleted_week=week_num)
        self.save_data()

    def ensure_week_exists(self, week_num):
        key = str(week_num)
        if key not in self.data:
            self.data[key] = self._empty_week()
        else:
            for day in DAYS:
                self.data[key].setdefault(day, [])
        self.week_loops.setdefault(key, self.get_active_loop().get("name", "Loop 1"))

    def get_current_week_data(self):
        self.ensure_week_exists(self.current_week)
        return self.data[str(self.current_week)]

    # ======================================
    # LOAD JSON
    # ======================================
    def load_data(self):
        self._loaded_current_week = False
        weeks = {"1": self._empty_week()}
        self.loops = []
        self.active_loop_idx = 0
        self.week_loops = {"1": "Loop 1"}
        self.body_weights = {}
        if os.path.exists(DATA_FILE):
            try:
                with open(DATA_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict) and isinstance(loaded.get("weeks"), dict):
                    loaded_weeks = {}
                    self.week_numbering_relative_to_loop = bool(
                        loaded.get(
                            "week_numbering_relative_to_loop",
                            loaded.get("week_numbering_relative_to_category", False),
                        )
                    )
                    self.total_count_show_loop = bool(
                        loaded.get(
                            "total_count_show_loop",
                            loaded.get("total_count_show_category", False),
                        )
                    )
                    raw_bw_kg = loaded.get("body_weight_kg")
                    self.body_weight_kg = float(raw_bw_kg) if raw_bw_kg is not None else None
                    self.weight_goal_kg = float(loaded.get("weight_goal_kg", 75.0) or 75.0)
                    raw_bw = loaded.get("body_weights")
                    if isinstance(raw_bw, dict):
                        self.body_weights = {
                            str(k): float(v) for k, v in raw_bw.items() if v is not None
                        }
                    self.loops = (
                        loaded.get("loops", []) if isinstance(loaded.get("loops"), list) else []
                    )
                    self.active_loop_idx = int(loaded.get("active_loop_idx", 0) or 0)
                    raw_week_loops = loaded.get("week_loops")
                    raw_cats = loaded.get("categories", {})
                    if isinstance(raw_week_loops, dict):
                        self.week_loops = {str(k): str(v) for k, v in raw_week_loops.items()}
                    elif isinstance(raw_cats, dict):
                        self.week_loops = {str(k): str(v) for k, v in raw_cats.items()}
                    for wk_key, wk_val in loaded["weeks"].items():
                        if isinstance(wk_val, dict):
                            loaded_weeks[str(wk_key)] = {
                                day: [
                                    ensure_exercise_meta(copy.deepcopy(ex))
                                    for ex in wk_val.get(day, [])
                                ]
                                for day in DAYS
                            }
                        if str(wk_key) not in self.week_loops:
                            self.week_loops[str(wk_key)] = "Loop 1"
                    if loaded_weeks:
                        weeks = loaded_weeks
                    self.data = weeks
                    self.get_active_loop()
                    self.reindex_weeks()

                    saved_day = loaded.get("current_day")
                    if saved_day in DAYS:
                        self.current_day = saved_day

                    saved_wk = loaded.get("current_week")
                    if saved_wk is not None:
                        try:
                            wk_int = int(saved_wk)
                            if str(wk_int) in self.data:
                                self.current_week = wk_int
                                self._loaded_current_week = True
                        except (TypeError, ValueError):
                            pass

                    return self.data
            except Exception as error:
                print("JSON loading error:", error)
        self.get_active_loop()
        return weeks

    # ======================================
    # SAVE JSON
    # ======================================
    def save_data(self):
        try:
            default_loop_name = self.get_active_loop().get("name", "Loop 1")
            for wk_key in self.data.keys():
                self.week_loops.setdefault(str(wk_key), default_loop_name)
            cleaned_weights = {
                str(k): float(v) for k, v in self.body_weights.items() if v is not None
            }
            payload = {
                "weeks": self.data,
                "week_loops": self.week_loops,
                "current_week": self.current_week,
                "current_day": self.current_day,
                "week_numbering_relative_to_loop": self.week_numbering_relative_to_loop,
                "total_count_show_loop": self.total_count_show_loop,
                "body_weight_kg": self.body_weight_kg,
                "body_weights": cleaned_weights,
                "weight_goal_kg": self.weight_goal_kg,
                "loops": self.loops,
                "active_loop_idx": self.active_loop_idx,
            }
            tmp_file = DATA_FILE + ".tmp"
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=4)
            os.replace(tmp_file, DATA_FILE)
        except Exception as error:
            print("JSON saving error:", error)

    # ======================================
    # BUILD
    # ======================================
    def build(self):
        return WorkoutPlannerScreen(self)


# ==========================================
# RUN
# ==========================================
if __name__ == "__main__":
    WorkoutKivyApp().run()
