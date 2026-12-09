"""Generate ptli-striplines.bob, the Phoebus screen of the pTLi stripline IOC.

Layout after bpm_gui.py: acquisition control and "Mux manuale" on top, one row per
stripline (X, Y, SUM, the four electrodes, validity), the trajectory X/Y versus s below.
The striplines are those of example.yaml, in its order; the macros S1..Sn rename them.

Macros: P = iocprefix (LINAC:DIAG), C = control device (TRJ), S1..Sn = stripline names.
PVs are $(P):$(C):<PV> and $(P):$(Sn):<PV>, as the IOC serves them.

    python opi/make_bob.py        # rewrites opi/ptli-striplines.bob
"""

from pathlib import Path
from xml.sax.saxutils import escape

import yaml

HERE = Path(__file__).parent
CTRL = "$(P):$(C):"
TEAL, GREY, PANEL = (111, 154, 154), (200, 200, 200), (225, 225, 225)
YELLOW, BLACK, WHITE = (255, 255, 200), (0, 0, 0), (255, 255, 255)
GREEN, RED, AMBER, DARK = (60, 200, 60), (230, 40, 40), (255, 190, 0), (90, 90, 90)
X_RGB, Y_RGB = (0, 90, 220), (220, 40, 40)
WIDTH = 1180


def striplines():
    config = yaml.safe_load((HERE.parent / "example.yaml").read_text())
    return [(d["name"], float(d.get("s", 0.0))) for d in config["devices"] if not d.get("control")]


def color(tag, rgb):
    r, g, b = rgb
    return f'<{tag}><color red="{r}" green="{g}" blue="{b}"/></{tag}>'


def font(size=14, bold=False):
    style = "BOLD" if bold else "REGULAR"
    return f'<font><font family="Liberation Sans" style="{style}" size="{size:.1f}"/></font>'


def geom(x, y, w, h):
    return f"<x>{x}</x><y>{y}</y><width>{w}</width><height>{h}</height>"


def rect(name, x, y, w, h, rgb):
    return (f'<widget type="rectangle" version="2.0.0"><name>{name}</name>{geom(x, y, w, h)}'
            f'<line_width>0</line_width>{color("background_color", rgb)}</widget>')


def label(text, x, y, w, h=24, size=13, bold=False, align=0, bg=None, fg=BLACK, tooltip=""):
    bgxml = color("background_color", bg) + "<transparent>false</transparent>" if bg else ""
    tip = f"<tooltip>{escape(tooltip)}</tooltip>" if tooltip else ""
    return (f'<widget type="label" version="2.0.0"><name>{escape(text)}</name><text>{escape(text)}</text>'
            f'{geom(x, y, w, h)}{font(size, bold)}{color("foreground_color", fg)}{bgxml}{tip}'
            f'<horizontal_alignment>{align}</horizontal_alignment>'
            f'<vertical_alignment>1</vertical_alignment></widget>')


def update(pv, x, y, w, h=24, size=13, prec=-1, fmt=0, units=False, bg=YELLOW, align=2, alarm=True):
    return (f'<widget type="textupdate" version="2.0.0"><name>{escape(pv)}</name><pv_name>{pv}</pv_name>'
            f'{geom(x, y, w, h)}{font(size)}{color("background_color", bg)}'
            f'<transparent>false</transparent><format>{fmt}</format><precision>{prec}</precision>'
            f'<show_units>{str(units).lower()}</show_units>'
            f'<horizontal_alignment>{align}</horizontal_alignment><vertical_alignment>1</vertical_alignment>'
            f'<border_alarm_sensitive>{str(alarm).lower()}</border_alarm_sensitive>'
            f'<border_width>1</border_width>{color("border_color", (120, 120, 120))}</widget>')


def entry(pv, x, y, w, h=24, size=13, prec=-1):
    return (f'<widget type="textentry" version="3.0.0"><name>{escape(pv)}</name><pv_name>{pv}</pv_name>'
            f'{geom(x, y, w, h)}{font(size)}{color("background_color", WHITE)}'
            f'<format>1</format><precision>{prec}</precision><show_units>false</show_units>'
            f'<horizontal_alignment>2</horizontal_alignment></widget>')


def combo(pv, x, y, w, h=24, size=13):
    return (f'<widget type="combo" version="2.0.0"><name>{escape(pv)}</name><pv_name>{pv}</pv_name>'
            f'{geom(x, y, w, h)}{font(size)}<items_from_pv>true</items_from_pv></widget>')


def led(pv, x, y, size=22, on=GREEN, off=RED, tooltip=""):
    tip = f"<tooltip>{escape(tooltip)}</tooltip>" if tooltip else ""
    return (f'<widget type="led" version="2.0.0"><name>{escape(pv)}</name><pv_name>{pv}</pv_name>'
            f'{geom(x, y, size, size)}{color("off_color", off)}{color("on_color", on)}{tip}</widget>')


def write_button(text, pv, value, x, y, w, h=26, tooltip=""):
    tip = f"<tooltip>{escape(tooltip)}</tooltip>" if tooltip else ""
    return (f'<widget type="action_button" version="3.0.0"><name>btn_{escape(text)}</name>'
            f'<actions><action type="write_pv"><description>{escape(text)}</description>'
            f'<pv_name>{pv}</pv_name><value>{escape(value)}</value></action></actions>'
            f'<pv_name>{pv}</pv_name><text>{escape(text)}</text>{geom(x, y, w, h)}{font(12)}{tip}'
            f'</widget>')


def axis(tag, title, auto, lo, hi):
    inner = (f"<title>{escape(title)}</title><autoscale>{str(auto).lower()}</autoscale>"
             f"<log_scale>false</log_scale><minimum>{lo}</minimum><maximum>{hi}</maximum>"
             f"<show_grid>true</show_grid>"
             f'<title_font><font family="Liberation Sans" style="BOLD" size="13.0"/></title_font>'
             f'<scale_font><font family="Liberation Sans" style="REGULAR" size="12.0"/></scale_font>'
             f"<visible>true</visible>")
    if tag == "y_axis":
        inner += f"<on_right>false</on_right>{color('color', BLACK)}"
    return f"<{tag}>{inner}</{tag}>"


def trace(name, x_pv, y_pv, rgb):
    # trace_type 1: line; point_type 2: square
    return (f"<trace><name>{escape(name)}</name><x_pv>{x_pv}</x_pv><y_pv>{y_pv}</y_pv><err_pv/>"
            f"<axis>0</axis><trace_type>1</trace_type>{color('color', rgb)}"
            f"<line_width>2</line_width><line_style>0</line_style><point_type>2</point_type>"
            f"<point_size>9</point_size><visible>true</visible></trace>")


# loc PVs filled by the script below, one element per stripline
LOC_S, LOC_X, LOC_Y = ("loc://ptli_%s$(DID)(0.0,0.0)" % k for k in ("s", "x", "y"))

TRAJECTORY_SCRIPT = """from org.csstudio.display.builder.runtime.script import PVUtil
from jarray import array

# pvs: X, Y, S, Valid of every stripline, then the loc PVs s, x, y of the plot.
# An invalid reading is NaN, so the plot shows no point for it.
n = (len(pvs) - 3) // 4
s, x, y = [], [], []
for i in range(n):
    try:
        xv = PVUtil.getDouble(pvs[4 * i])
        yv = PVUtil.getDouble(pvs[4 * i + 1])
        sv = PVUtil.getDouble(pvs[4 * i + 2])
        ok = PVUtil.getDouble(pvs[4 * i + 3]) > 0.5
    except:
        continue
    s.append(sv)
    x.append(xv if ok else float('nan'))
    y.append(yv if ok else float('nan'))
pvs[4 * n].write(array(s, 'd'))
pvs[4 * n + 1].write(array(x, 'd'))
pvs[4 * n + 2].write(array(y, 'd'))
"""


def trajectory_plot(x, y, w, h, macros, s_lo, s_hi):
    triggers = "".join(f"<pv_name>$(P):$({m}):{pv}</pv_name>"
                       for m in macros for pv in ("X", "Y", "S", "Valid"))
    outputs = "".join(f'<pv_name trigger="false">{pv}</pv_name>' for pv in (LOC_S, LOC_X, LOC_Y))
    script = (f'<scripts><script file="EmbeddedPy"><text><![CDATA[{TRAJECTORY_SCRIPT}]]></text>'
              f"{triggers}{outputs}</script></scripts>")
    return (f'<widget type="xyplot" version="3.0.0"><name>trajectory</name>{geom(x, y, w, h)}'
            f"<title>Trajectory (readings not simultaneous: one stripline after the other)</title>"
            f'<title_font><font family="Liberation Sans" style="BOLD" size="13.0"/></title_font>'
            f"<show_legend>true</show_legend>{script}"
            f"{axis('x_axis', 's [m]', False, s_lo, s_hi)}"
            f"<y_axes>{axis('y_axis', 'X, Y [mm]', True, -10.0, 10.0)}</y_axes>"
            f"<traces>{trace('X', LOC_S, LOC_X, X_RGB)}{trace('Y', LOC_S, LOC_Y, Y_RGB)}</traces>"
            f"</widget>")


def screen() -> str:
    strips = striplines()
    macros = [f"S{i + 1}" for i in range(len(strips))]
    w = []
    # --- title bar -----------------------------------------------------------------
    w += [rect("title_bar", 0, 0, WIDTH, 50, TEAL),
          label("pTLi stripline trajectory   $(P)", 12, 10, 520, 30, 20, True, fg=WHITE),
          update(f"{CTRL}Simulated", 560, 13, 110, fmt=6, align=1, bg=GREY),
          label("Multiplexer", 690, 13, 95, 24, 13, fg=WHITE),
          led(f"{CTRL}MuxConnected", 785, 14, tooltip="ICP DAS ET-7267 relay module (Modbus TCP)"),
          label("Oscilloscope", 825, 13, 100, 24, 13, fg=WHITE),
          led(f"{CTRL}ScopeConnected", 925, 14, tooltip="Siglent SDS6054L (SCPI)"),
          label("data age [s]", 965, 13, 95, 24, 13, fg=WHITE),
          update(f"{CTRL}DataAge", 1060, 13, 105, prec=1, fmt=1),
          update(f"{CTRL}LastErrorLong", 12, 54, WIDTH - 24, 22, 11, fmt=6, bg=GREY, align=0, alarm=False)]
    # --- acquisition control -----------------------------------------------------------
    y = 84
    w.append(rect("control_panel", 0, y, WIDTH, 112, PANEL))
    w += [label("Acquisition", 12, y + 6, 150, 24, 15, True),
          label("Mode", 12, y + 36, 50), combo(f"{CTRL}Mode", 62, y + 36, 140),
          label("State", 220, y + 36, 50), update(f"{CTRL}State", 270, y + 36, 100, fmt=6, align=1),
          label("Settle [s]", 390, y + 36, 75, tooltip="wait after the switch, before reading (bpm_gui.py: 1 s)"),
          entry(f"{CTRL}Settle", 465, y + 36, 70, prec=2),
          label("Cycle [s]", 555, y + 36, 70), update(f"{CTRL}CycleTime", 625, y + 36, 80, prec=2, fmt=1),
          label("Cycles", 725, y + 36, 55), update(f"{CTRL}Cycles", 780, y + 36, 90, prec=0, fmt=1),
          label("Enabled", 890, y + 36, 65), update(f"{CTRL}Enabled", 955, y + 36, 50, prec=0, fmt=1),
          label("of", 1010, y + 36, 25, align=1), update(f"{CTRL}Striplines", 1035, y + 36, 50, prec=0, fmt=1),
          label("Acquiring", 12, y + 74, 80), update(f"{CTRL}Current", 92, y + 74, 110, fmt=6, align=1)]
    # "Mux manuale" of bpm_gui.py: connect one stripline without measuring, only in Stop
    x0 = 230
    w.append(label("Manual mux (Stop only)", x0, y + 74, 175, tooltip=(
        "Connects the electrodes of one stripline to the oscilloscope without measuring; "
        "OFF opens every relay. Accepted only with Mode = Stop.")))
    x = x0 + 180
    for (name, _), m in zip(strips, macros):
        w.append(write_button(f"$({m})", f"{CTRL}Manual", f"$({m})", x, y + 73, 100))
        x += 106
    w += [write_button("OFF", f"{CTRL}Manual", "OFF", x, y + 73, 60, tooltip="open every relay"),
          label("selected", x + 75, y + 74, 65), update(f"{CTRL}Manual", x + 140, y + 74, 110, fmt=6, align=1)]
    # --- one row per stripline -----------------------------------------------------------
    cols = [("Stripline", 110), ("Enable", 100), ("Acq", 40), ("Valid", 45), ("X [mm]", 85), ("Y [mm]", 85),
            ("SUM", 85), ("A", 75), ("B", 75), ("C", 75), ("D", 75), ("s [m]", 65), ("Relays", 60),
            ("Age [s]", 60), ("Reason", 130)]
    y = 206
    x = 12
    for head, cw in cols:
        w.append(label(head, x, y, cw - 4, 24, 12, True, align=1, bg=GREY))
        x += cw
    for row, m in enumerate(macros):
        yy = y + 30 + row * 30
        p = f"$(P):$({m}):"
        x = 12
        cells = []
        for head, cw in cols:
            cells.append((head, x, cw - 4))
            x += cw
        c = {head: (cx, cw) for head, cx, cw in cells}
        w += [label(f"$({m})", c["Stripline"][0], yy, c["Stripline"][1], 24, 13, True, bg=(215, 215, 215)),
              combo(f"{p}Enable", c["Enable"][0], yy, c["Enable"][1]),
              led(f"{p}Selected", c["Acq"][0] + 9, yy + 1, on=AMBER, off=DARK, tooltip="being acquired"),
              led(f"{p}Valid", c["Valid"][0] + 11, yy + 1, tooltip="last reading valid (else see Reason)")]
        for head, pv, prec in (("X [mm]", "X", 3), ("Y [mm]", "Y", 3), ("SUM", "SUM", 4), ("A", "A", 4),
                               ("B", "B", 4), ("C", "C", 4), ("D", "D", 4), ("s [m]", "S", 2),
                               ("Age [s]", "DataAge", 1)):
            w.append(update(f"{p}{pv}", c[head][0], yy, c[head][1], prec=prec, fmt=1))
        w += [update(f"{p}Relays", c["Relays"][0], yy, c["Relays"][1], fmt=6, align=1),
              update(f"{p}Reason", c["Reason"][0], yy, c["Reason"][1], 24, 11, fmt=6, align=0)]
    # --- trajectory ------------------------------------------------------------------------
    y = 206 + 30 + len(macros) * 30 + 12
    positions = [pos for _, pos in strips]
    s_lo, s_hi = (min(positions) - 2.0, max(positions) + 2.0) if positions else (0.0, 1.0)
    w.append(trajectory_plot(12, y, WIDTH - 24, 380, macros, s_lo, s_hi))
    height = y + 380 + 12

    defaults = "".join(f"<{m}>{name}</{m}>" for (name, _), m in zip(strips, macros))
    body = "\n  ".join(w)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<display version="2.0.0">\n'
            f"  <name>pTLi striplines $(P)</name>\n  <width>{WIDTH}</width>\n  <height>{height}</height>\n"
            f"  {color('background_color', GREY)}\n"
            f"  <macros><P>LINAC:DIAG</P><C>TRJ</C>{defaults}</macros>\n  {body}\n</display>\n")


if __name__ == "__main__":
    out = HERE / "ptli-striplines.bob"
    out.write_text(screen())
    print(out)
