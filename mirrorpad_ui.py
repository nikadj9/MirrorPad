"""Drawing and ttk styles for the MirrorPad panel."""

import math
import tkinter as tk
from tkinter import ttk


PANEL_BG = "#F3F3FA"
CARD_BG = "#FFFFFF"
TEXT = "#202035"
MUTED = "#66647E"
BORDER = "#E8E6F3"
ACCENT = "#5743BA"
TRACK = "#EDEBF7"


def rounded_image(master, size, radius, fill, outline=None, check=False, background=None):
    """Draw a small, stretchable image for ttk surfaces."""
    image = tk.PhotoImage(master=master, width=size, height=size)
    colors = []
    transparent = []
    for y in range(size):
        row = []
        for x in range(size):
            dx = x - min(max(x, radius), size - radius - 1)
            dy = y - min(max(y, radius), size - radius - 1)
            distance = math.hypot(dx, dy)
            color = fill
            if distance > radius:
                if background:
                    color = background
                else:
                    transparent.append((x, y))
            elif outline and (distance > radius - 1 or x in (0, size - 1) or y in (0, size - 1)):
                color = outline
            row.append(color)
        colors.append(row)
    image.put(" ".join("{" + " ".join(row) + "}" for row in colors))
    for x, y in transparent:
        image.transparency_set(x, y, True)
    if check:
        for x, y in ((4, 8), (5, 9), (6, 10), (7, 9), (8, 8), (9, 7), (10, 6), (11, 5)):
            image.put("white", to=(x, y, x + 1, y + 2))
    return image


def card(parent, pady):
    shell = tk.Frame(parent, bg=PANEL_BG)
    shell.pack(fill="x", padx=23, pady=pady)
    canvas = tk.Canvas(shell, bg=PANEL_BG, highlightthickness=0, bd=0, takefocus=False)
    canvas.place(x=0, y=0, relwidth=1, relheight=1)

    def draw(event):
        canvas.delete("card")
        x, y = event.width - 1, event.height - 1
        r = min(16, x / 2, y / 2)
        canvas.create_polygon(
            r, 1, x - r, 1, x, 1, x, r, x, y - r, x, y,
            x - r, y, r, y, 1, y, 1, y - r, 1, r, 1, 1,
            smooth=True, splinesteps=12, fill=CARD_BG, outline=BORDER, tags="card")

    canvas.bind("<Configure>", draw)
    inner = tk.Frame(shell, bg=CARD_BG)
    inner.pack(fill="both", expand=True, padx=14, pady=10)
    return inner


def configure_styles(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    images = []

    def surface(color, outline=None, background=CARD_BG):
        image = rounded_image(root, 21, 8, color, outline, background=background)
        images.append(image)
        return image

    def define_button(name, default, states, *, text_color=TEXT, disabled="#79768D",
                      padding=(10, 8), font="Segoe UI"):
        element = name + ".surface"
        style.element_create(element, "image", default, *states, border=9, padding=0,
                             sticky="nswe")
        style.layout(name, [(element, {"sticky": "nswe", "children": [
            ("Button.padding", {"sticky": "nswe", "children": [
                ("Button.label", {"sticky": "nswe"})
            ]})
        ]})])
        style.configure(name, font=(font, 10), padding=padding, foreground=text_color,
                        anchor="center")
        style.map(name, foreground=[("disabled", disabled)])

    white = surface(CARD_BG)
    neutral = surface("#F4F2FB", "#ECE9F7")
    hover = surface("#EDE8FB")
    stroke = surface("#EFEBFF", ACCENT)
    subdued = surface("#F8F7FC", "#F0EEF7")
    define_button("Pad.TButton", neutral, (
        ("disabled", subdued), ("focus", stroke), ("pressed", hover), ("active", hover),
    ))
    define_button("Primary.Pad.TButton", surface(ACCENT), (
        ("disabled", surface("#ECE8F8")), ("focus", surface("#4A359D", "#A896F9")),
        ("pressed", surface("#422F9C")), ("active", surface("#6652CC")),
    ), text_color="#FFFFFF", font="Segoe UI Semibold", padding=(11, 8))
    quiet_hover = surface("#EDE8FB", background=PANEL_BG)
    quiet_focus = surface("#EFEBFF", ACCENT, PANEL_BG)
    define_button("Quiet.Pad.TButton", surface(PANEL_BG, background=PANEL_BG), (
        ("focus", quiet_focus), ("pressed", quiet_hover), ("active", quiet_hover),
    ), text_color=MUTED, padding=(9, 6))
    define_button("Disclosure.Pad.TButton", white, (
        ("focus", stroke), ("pressed", hover), ("active", neutral),
    ), font="Segoe UI Semibold", padding=(6, 7))
    style.configure("Disclosure.Pad.TButton", anchor="w")

    mode_bg = surface(TRACK, background=TRACK)
    chosen = surface(CARD_BG, "#E4DEF7", TRACK)
    mode_focus = surface("#EFEBFF", ACCENT, TRACK)
    mode_hover = surface("#E8E2F8", background=TRACK)
    style.element_create("MirrorMode.surface", "image", mode_bg, ("focus", mode_focus),
                         ("selected", chosen), ("active", mode_hover), border=9, padding=0,
                         sticky="nswe")
    style.layout("Mode.TRadiobutton", [("MirrorMode.surface", {"sticky": "nswe", "children": [
        ("Radiobutton.padding", {"sticky": "nswe", "children": [
            ("Radiobutton.label", {"sticky": "nswe"})
        ]})
    ]})])
    style.configure("Mode.TRadiobutton", font=("Segoe UI Semibold", 10), anchor="center",
                    foreground=MUTED, padding=(9, 8))
    style.map("Mode.TRadiobutton", foreground=[("selected", ACCENT), ("active", TEXT)])

    unchecked = tk.PhotoImage(master=root, width=23, height=16)
    unchecked.tk.call(unchecked, "copy", rounded_image(root, 16, 4, CARD_BG, "#A9A3BE"))
    checked = tk.PhotoImage(master=root, width=23, height=16)
    checked.tk.call(checked, "copy", rounded_image(root, 16, 4, ACCENT, check=True))
    images.extend((unchecked, checked))
    style.element_create("MirrorCheck.indicator", "image", unchecked, ("selected", checked),
                         padding=0, sticky="w")
    for name, background in (("Pad.TCheckbutton", CARD_BG), ("Footer.TCheckbutton", PANEL_BG)):
        style.layout(name, [("Checkbutton.padding", {"sticky": "nswe", "children": [
            ("MirrorCheck.indicator", {"side": "left", "sticky": "w"}),
            ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
                ("Checkbutton.label", {"sticky": "w"})
            ]})
        ]})])
        style.configure(name, background=background, foreground=TEXT, font=("Segoe UI", 9),
                        padding=(0, 4), focuscolor=ACCENT)
        style.map(name, background=[("active", background)])

    style.configure("Pad.TCombobox", padding=(9, 5), fieldbackground="#FAF9FE",
                    background=TRACK, bordercolor=BORDER, arrowcolor=ACCENT, foreground=TEXT)
    style.map("Pad.TCombobox", bordercolor=[("focus", ACCENT)],
              fieldbackground=[("disabled", "#F4F2FA"), ("readonly", "#FAF9FE")],
              foreground=[("disabled", MUTED)],
              selectbackground=[("readonly", "#FAF9FE")], selectforeground=[("readonly", TEXT)])
    root.option_add("*TCombobox*Listbox.font", "{Segoe UI} 10")
    root.option_add("*TCombobox*Listbox.selectBackground", "#EAE4FB")
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT)
    return images
