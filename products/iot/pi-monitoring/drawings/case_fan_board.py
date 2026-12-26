"""Draw the case fan board (docs/case-fan.md) and check both drawings against one netlist."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

Point = tuple[float, float]
Polyline = tuple[Point, ...]

NETLIST: Mapping[str, frozenset[str]] = {
    "5V": frozenset({"J1.5V", "J2.+", "D1.K"}),
    "GND": frozenset({"J1.GND", "Q1.E", "R2.2"}),
    "GPIO17": frozenset({"J1.GPIO17", "R1.1"}),
    "BASE": frozenset({"R1.2", "R2.1", "Q1.B"}),
    "FAN-": frozenset({"J2.-", "D1.A", "Q1.C"}),
}
_NET_COLORS = {
    "5V": "#d62828",
    "GND": "#222222",
    "GPIO17": "#1565c0",
    "BASE": "#7b1fa2",
    "FAN-": "#e07a00",
}


@dataclass(frozen=True, slots=True, order=True)
class Hole:
    """A hole of the AE-D-4H board, seen from the parts side: row A-N down, column 1-18 across."""

    row: int
    column: int

    def __post_init__(self) -> None:
        rows, columns, corner_cut = 14, 18, 4
        to_edges = min(self.row, rows + 1 - self.row), min(self.column, columns + 1 - self.column)
        if min(to_edges) < 1 or sum(to_edges) <= corner_cut:
            raise ValueError(f"the board has no hole at row {self.row}, column {self.column}")

    @classmethod
    def parse(cls, label: str) -> "Hole":
        """Parse a label such as ``H7``."""
        return cls(ord(label[0]) - ord("A") + 1, int(label[1:]))

    @property
    def label(self) -> str:
        """The row letter and column number, such as ``H7``."""
        return f"{chr(ord('A') + self.row - 1)}{self.column}"

    @property
    def position(self) -> Point:
        """Millimetres from the board's top left corner, on the parts side."""
        pitch, left, top = 2.54, 1.91, 1.49
        return left + pitch * (self.column - 1), top + pitch * (self.row - 1)


PADS: Mapping[str, str] = {
    "J1.5V": "F3",
    "J1.GND": "H3",
    "J1.GPIO17": "J3",
    "Q1.E": "H7",
    "Q1.C": "H8",
    "Q1.B": "H9",
    "D1.K": "F9",
    "D1.A": "F13",
    "R1.1": "L5",
    "R1.2": "L9",
    "R2.1": "J9",
    "R2.2": "J5",
    "J2.+": "F15",
    "J2.-": "G15",
}
BOARD_WIRES: Mapping[str, tuple[str, ...]] = {
    "5V": ("F3 E3 E15 F15", "E9 F9"),
    "GND": ("H3 H7", "H5 J5"),
    "GPIO17": ("J3 L3 L5",),
    "BASE": ("H9 L9",),
    "FAN-": ("H8 G8 G15", "G13 F13"),
}

SCHEMATIC_PINS: Mapping[str, Point] = {
    "J1.5V": (210, 100),
    "J1.GPIO17": (210, 340),
    "J1.GND": (210, 500),
    "R1.1": (280, 340),
    "R1.2": (400, 340),
    "R2.1": (440, 370),
    "R2.2": (440, 470),
    "Q1.B": (490, 340),
    "Q1.C": (560, 270),
    "Q1.E": (560, 410),
    "D1.A": (680, 190),
    "D1.K": (680, 130),
    "J2.+": (800, 100),
    "J2.-": (800, 220),
}
SCHEMATIC_WIRES: tuple[Polyline, ...] = (
    ((210, 100), (800, 100)),
    ((680, 100), (680, 130)),
    ((210, 340), (280, 340)),
    ((400, 340), (490, 340)),
    ((440, 340), (440, 370)),
    ((210, 500), (560, 500), (560, 410)),
    ((440, 470), (440, 500)),
    ((560, 270), (560, 220), (800, 220)),
    ((680, 190), (680, 220)),
)


def _touches(point: Point, wire: Polyline) -> bool:
    return any(
        min(ax, bx) <= point[0] <= max(ax, bx) and min(ay, by) <= point[1] <= max(ay, by)
        for (ax, ay), (bx, by) in pairwise(wire)
    )


def connected_pins(pins: Mapping[str, Point], wires: Iterable[Polyline]) -> set[frozenset[str]]:
    """Group the pins that the wires join. Wires join where an end of one lies on another."""
    groups: list[tuple[set[str], list[Polyline]]] = [
        ({name}, [(point, point)]) for name, point in pins.items()
    ]
    for wire in wires:
        joined = [
            group
            for group in groups
            if any(
                _touches(end, other)
                for mine, other in [
                    pair for drawn in group[1] for pair in ((wire, drawn), (drawn, wire))
                ]
                for end in (mine[0], mine[-1])
            )
        ]
        groups = [group for group in groups if group not in joined]
        groups.append(
            (
                {name for names, _ in joined for name in names},
                [drawn for _, lines in joined for drawn in lines] + [wire],
            )
        )
    return {frozenset(names) for names, _ in groups}


def wired_holes(wire: str) -> tuple[Hole, ...]:
    """Every hole that a solder-side wire such as ``G3 E3 E15`` runs over, ends included."""
    corners = [Hole.parse(label) for label in wire.split()]
    holes = [corners[0]]
    for start, end in pairwise(corners):
        if (start.row == end.row) == (start.column == end.column):
            raise ValueError(f"{start.label} to {end.label} is not a straight run")
        steps = abs(end.row - start.row) + abs(end.column - start.column)
        holes += [
            Hole(
                start.row + (end.row - start.row) * step // steps,
                start.column + (end.column - start.column) * step // steps,
            )
            for step in range(1, steps + 1)
        ]
    return tuple(holes)


def board_nets(wires: Mapping[str, tuple[str, ...]]) -> dict[Hole, str]:
    """The net on each wired hole. Raises if two nets meet or a net is in separate pieces."""
    nets: dict[Hole, str] = {}
    for net, runs in wires.items():
        pieces = [set(wired_holes(run)) for run in runs]
        whole = pieces[0]
        for piece in pieces[1:]:
            if not whole & piece:
                raise ValueError(f"{net} is not one connected wire")
            whole |= piece
        for hole in whole:
            if nets.setdefault(hole, net) != net:
                raise ValueError(f"{net} touches {nets[hole]} at {hole.label}")
    return nets


def board_pins_by_net(wires: Mapping[str, tuple[str, ...]]) -> dict[str, frozenset[str]]:
    """The part legs soldered to each net of the board."""
    nets = board_nets(wires)
    legs = {name: Hole.parse(label) for name, label in PADS.items()}
    if len(set(legs.values())) != len(legs):
        raise ValueError("two part legs share a hole")
    return {
        net: frozenset(name for name, hole in legs.items() if nets.get(hole) == net)
        for net in wires
    }


@dataclass(slots=True)
class _Canvas:
    width: int
    height: int
    title: str
    items: list[str] = field(default_factory=list)

    def line(self, points: Iterable[Point], color: str, width: float, extra: str = "") -> None:
        path = " ".join(f"{x:g},{y:g}" for x, y in points)
        self.items.append(
            f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="{width:g}" '
            f'stroke-linecap="round" stroke-linejoin="round"{extra}/>'
        )

    def circle(self, center: Point, radius: float, fill: str, stroke: str = "none") -> None:
        self.items.append(
            f'<circle cx="{center[0]:g}" cy="{center[1]:g}" r="{radius:g}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="3"/>'
        )

    def box(self, corner: Point, size: Point, fill: str, stroke: str, radius: float = 0) -> None:
        self.items.append(
            f'<rect x="{corner[0]:g}" y="{corner[1]:g}" width="{size[0]:g}" '
            f'height="{size[1]:g}" rx="{radius:g}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="3"/>'
        )

    def shape(self, path: str, fill: str, stroke: str) -> None:
        self.items.append(f'<path d="{path}" fill="{fill}" stroke="{stroke}" stroke-width="3"/>')

    def text(
        self, at: Point, words: str, size: int = 20, color: str = "#222222", anchor: str = "middle"
    ) -> None:
        self.items.append(
            f'<text x="{at[0]:g}" y="{at[1]:g}" font-size="{size}" fill="{color}" '
            f'text-anchor="{anchor}">{words}</text>'
        )

    def svg(self) -> str:
        body = "\n".join(self.items)
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}" '
            f'width="{self.width}" height="{self.height}" font-family="sans-serif" '
            f'font-weight="bold">\n<title>{self.title}</title>\n'
            f'<rect width="100%" height="100%" fill="#ffffff"/>\n{body}\n</svg>\n'
        )


def _zigzag(start: Point, end: Point) -> Polyline:
    dx, dy = (end[0] - start[0]) / 12, (end[1] - start[1]) / 12
    side = 12 / max(abs(dx), abs(dy))
    peaks = [
        (
            start[0] + dx * (2 * peak + 1) - dy * side * (-1) ** peak,
            start[1] + dy * (2 * peak + 1) + dx * side * (-1) ** peak,
        )
        for peak in range(6)
    ]
    return (start, *peaks, end)


def render_schematic() -> str:
    """The circuit diagram."""
    ink = "#222222"
    canvas = _Canvas(1080, 580, "ケースのファン 回路図")
    canvas.text((540, 40), "ケースのファン 回路図", 26)
    for wire in SCHEMATIC_WIRES:
        canvas.line(wire, ink, 3)
    for joint in ((680, 100), (440, 340), (440, 500), (680, 220)):
        canvas.circle(joint, 6, ink)

    canvas.box((40, 70), (170, 460), "#f3f6fb", ink, 8)
    canvas.text((125, 60), "J1 ラズパイ側", 18)
    for pin, first, second in (
        ("J1.5V", "5V", "4番ピン"),
        ("J1.GPIO17", "GPIO17", "11番ピン"),
        ("J1.GND", "GND", "9番ピン"),
    ):
        x, y = SCHEMATIC_PINS[pin]
        canvas.circle((x, y), 6, "#ffffff", ink)
        canvas.text((x - 14, y - 2), first, 20, anchor="end")
        canvas.text((x - 14, y + 20), second, 15, "#555555", "end")

    canvas.line(_zigzag(SCHEMATIC_PINS["R1.1"], SCHEMATIC_PINS["R1.2"]), ink, 3)
    canvas.text((340, 305), "R1 1kΩ")
    canvas.line(_zigzag(SCHEMATIC_PINS["R2.1"], SCHEMATIC_PINS["R2.2"]), ink, 3)
    canvas.text((415, 426), "R2 10kΩ", anchor="end")

    canvas.circle((538, 340), 52, "none", ink)
    canvas.line((SCHEMATIC_PINS["Q1.B"], (520, 340)), ink, 3)
    canvas.line(((520, 308), (520, 372)), ink, 6)
    canvas.line(((520, 325), (560, 300), SCHEMATIC_PINS["Q1.C"]), ink, 3)
    canvas.line(((520, 355), (560, 380), SCHEMATIC_PINS["Q1.E"]), ink, 3)
    canvas.shape("M556 378 L537 375 L545 361 Z", ink, ink)
    canvas.text((604, 336), "Q1", anchor="start")
    canvas.text((604, 362), "2SC2120-Y", anchor="start")
    canvas.text((502, 332), "B", 16, "#555555")
    canvas.text((575, 288), "C", 16, "#555555", "start")
    canvas.text((575, 408), "E", 16, "#555555", "start")

    canvas.line((SCHEMATIC_PINS["D1.K"], (680, 142)), ink, 3)
    canvas.line((SCHEMATIC_PINS["D1.A"], (680, 178)), ink, 3)
    canvas.shape("M658 178 L702 178 L680 144 Z", ink, ink)
    canvas.line(((656, 142), (704, 142)), ink, 5)
    canvas.text((645, 156), "D1", anchor="end")
    canvas.text((645, 180), "1N4007", anchor="end")
    canvas.text((716, 146), "帯", 16, "#555555", "start")

    canvas.box((800, 70), (110, 180), "#f3f6fb", ink, 8)
    canvas.text((855, 60), "J2 ファン側", 18)
    for pin, word in (("J2.+", "赤 +"), ("J2.-", "黒 -")):
        x, y = SCHEMATIC_PINS[pin]
        canvas.circle((x, y), 6, "#ffffff", ink)
        canvas.text((x + 18, y + 7), word, anchor="start")
        canvas.line(((910, y), (985, y)), ink, 3)
    canvas.line(((985, 100), (985, 128)), ink, 3)
    canvas.line(((985, 192), (985, 220)), ink, 3)
    canvas.circle((985, 160), 32, "#ffffff", ink)
    canvas.text((985, 168), "M", 24)
    canvas.text((985, 250), "ファン", 18)
    canvas.text((985, 272), "5V 0.12A", 16, "#555555")
    return canvas.svg()


@dataclass(frozen=True, slots=True)
class _BoardView:
    mirrored: bool

    def place(self, point: Point) -> Point:
        scale, left, top, board_width = 20, 180, 130, 47
        x = board_width - point[0] if self.mirrored else point[0]
        return left + scale * x, top + scale * point[1]

    def hole(self, label: str) -> Point:
        return self.place(Hole.parse(label).position)

    def blank_canvas(self, title: str, note: str) -> _Canvas:
        canvas = _Canvas(1300, 960, title)
        canvas.text((650, 40), title, 28)
        canvas.text((650, 74), note, 18, "#555555")
        canvas.box((180, 130), (940, 720), "#eef0dc", "#8a8a6a", 6)
        for screw in ((3, 3), (44, 3), (3, 33), (44, 33)):
            canvas.circle(self.place(screw), 32, "#ffffff", "#8a8a6a")
        for column in range(1, 19):
            x, _ = self.place(Hole(7, column).position)
            for edge_y in (120, 874):
                canvas.text((x, edge_y), str(column), 18, "#555555")
        for row in range(1, 15):
            hole = Hole(row, 9)
            _, y = self.place(hole.position)
            for edge_x in (164, 1136):
                canvas.text((edge_x, y + 6), hole.label[0], 18, "#555555")
            for column in range(1, 19):
                try:
                    center = self.place(Hole(row, column).position)
                except ValueError:
                    continue
                canvas.circle(center, 8, "#c9cbb4")
        return canvas


def _net_of(pin: str) -> str:
    return next(net for net, pins in NETLIST.items() if pin in pins)


def render_parts_side() -> str:
    """The board seen from the parts side."""
    view = _BoardView(mirrored=False)
    canvas = view.blank_canvas("部品面: 部品を挿す側から見る", "うすい線は裏のはんだ面の配線")
    for net, wires in BOARD_WIRES.items():
        for wire in wires:
            path = [view.hole(label) for label in wire.split()]
            canvas.line(path, _NET_COLORS[net], 7, ' opacity="0.25"')
    lead = "#8d8d8d"

    for name, value in (("R1", "1kΩ"), ("R2", "10kΩ")):
        (ax, ay), (bx, _) = sorted(view.hole(PADS[f"{name}.{leg}"]) for leg in (1, 2))
        canvas.line(((ax, ay), (bx, ay)), lead, 6)
        canvas.box((ax + 38, ay - 23), (bx - ax - 76, 46), "#e8cfa0", "#7a5c2e", 14)
        canvas.text(((ax + bx) / 2, ay + 7), f"{name} {value}")

    (kx, ky), (ax, _) = view.hole(PADS["D1.K"]), view.hole(PADS["D1.A"])
    canvas.line(((kx, ky), (ax, ky)), lead, 6)
    canvas.box((kx + 50, ky - 27), (ax - kx - 100, 54), "#2b2b2b", "#2b2b2b", 5)
    canvas.box((kx + 58, ky - 26), (14, 52), "#e6e6e6", "#e6e6e6")
    canvas.text(((kx + ax) / 2 + 12, ky + 7), "D1", 20, "#ffffff")
    canvas.text((kx + 65, ky - 82), "帯は F9 側", 18)

    cx, cy = view.hole(PADS["Q1.C"])
    canvas.shape(f"M{cx - 48:g} {cy + 26:g} A52 52 0 1 1 {cx + 48:g} {cy + 26:g} Z", "#444", "#111")
    canvas.text((cx, cy - 26), "Q1", 20, "#ffffff")
    canvas.text((cx, cy + 50), "平らな面 = 印字の面", 16)

    for pin in ("J1.5V", "J1.GND", "J1.GPIO17"):
        x, y = view.hole(PADS[pin])
        canvas.line(((x, y), (150, y)), _NET_COLORS[_net_of(pin)], 9)
    for y, first, second in (
        (view.hole("F3")[1], "4番 5V", "J1.5V"),
        (view.hole("H3")[1], "9番 GND", "J1.GND"),
        (view.hole("J3")[1], "11番 GPIO17", "J1.GPIO17"),
    ):
        canvas.box((6, y - 19), (144, 38), "#ffffff", _NET_COLORS[_net_of(second)], 6)
        canvas.text((78, y + 7), first)
    canvas.text((78, view.hole("E3")[1] + 6), "J1 ラズパイへ", 18)

    jx, jy = view.hole(PADS["J2.+"])
    _, jy2 = view.hole(PADS["J2.-"])
    canvas.box((jx - 25, jy - 25), (50, jy2 - jy + 50), "#333333", "#111111", 4)
    for y, words, pin in ((jy, "ファン赤 +", "J2.+"), (jy2, "ファン黒 -", "J2.-")):
        canvas.line(((jx, y), (1150, y)), _NET_COLORS[_net_of(pin)], 4, ' stroke-dasharray="10 8"')
        canvas.box((1150, y - 19), (144, 38), "#ffffff", _NET_COLORS[_net_of(pin)], 6)
        canvas.text((1222, y + 7), words)
    canvas.text((1222, jy - 32), "J2 ファンへ", 18)

    for pin, label in PADS.items():
        canvas.circle(view.hole(label), 11, "#ffffff", _NET_COLORS[_net_of(pin)])
    for leg in "ECB":
        x, y = view.hole(PADS[f"Q1.{leg}"])
        canvas.text((x, y + 6), leg, 17)
    for label in ("F9", "G9", "H9", "J9"):
        _, y = view.hole(label)
        for edge_x in (164, 1136):
            canvas.circle((edge_x, y), 11, "#ffffff")
            canvas.text((edge_x, y + 6), label[0], 18, "#555555")
    canvas.text((650, 920), "J1 は線をはんだ付け、J2 は 2 ピンのピンヘッダ", 20)
    return canvas.svg()


def render_solder_side() -> str:
    """The board seen from the solder side: the parts side turned over left to right."""
    view = _BoardView(mirrored=True)
    canvas = view.blank_canvas(
        "はんだ面: 裏返して見る", "部品面とは左右が逆。列の番号は右から左へ進む"
    )
    for net, wires in BOARD_WIRES.items():
        for wire in wires:
            canvas.line([view.hole(label) for label in wire.split()], _NET_COLORS[net], 14)
    for pin, label in PADS.items():
        x, y = view.hole(label)
        canvas.circle((x, y), 17, "#ffffff", _NET_COLORS[_net_of(pin)])
        canvas.circle((x, y), 5, "#555555")
    captions: tuple[tuple[str, float, float, str], ...] = (
        ("J1.5V", 24, 7, "start"),
        ("J1.GND", 24, 7, "start"),
        ("J1.GPIO17", 24, 7, "start"),
        ("Q1.E", 0, 40, "middle"),
        ("Q1.C", 0, 40, "middle"),
        ("Q1.B", -24, 24, "end"),
        ("D1.K", 0, 38, "middle"),
        ("D1.A", 26, -8, "start"),
        ("R1.1", 0, 42, "middle"),
        ("R1.2", 0, 42, "middle"),
        ("R2.1", -26, 7, "end"),
        ("R2.2", 0, 42, "middle"),
        ("J2.+", -26, 0, "end"),
        ("J2.-", -26, 7, "end"),
    )
    for pin, dx, dy, anchor in captions:
        x, y = view.hole(PADS[pin])
        name, leg = pin.split(".")
        words = {"K": "K(帯)"}.get(leg, leg)
        canvas.text((x + dx, y + dy), f"{name} {words}", 17, anchor=anchor)
    for index, (net, color) in enumerate(_NET_COLORS.items()):
        x = 250 + index * 170
        canvas.line(((x, 914), (x + 40, 914)), color, 14)
        words = {"FAN-": "ファン -", "BASE": "ベース"}.get(net, net)
        canvas.text((x + 54, 921), words, 20, anchor="start")
    return canvas.svg()


def render_drawings() -> dict[str, str]:
    """Every drawing by file name, once the board and the schematic both match the netlist."""
    schematic = connected_pins(SCHEMATIC_PINS, SCHEMATIC_WIRES)
    if schematic != set(NETLIST.values()):
        raise ValueError(f"the schematic does not match the netlist: {schematic}")
    board = board_pins_by_net(BOARD_WIRES)
    if board != dict(NETLIST):
        raise ValueError(f"the board does not match the netlist: {board}")
    return {
        "case-fan-schematic.svg": render_schematic(),
        "case-fan-board-parts.svg": render_parts_side(),
        "case-fan-board-solder.svg": render_solder_side(),
    }


IMAGES = Path(__file__).resolve().parents[1] / "docs/images"

if __name__ == "__main__":
    for name, svg in render_drawings().items():
        (IMAGES / name).write_text(svg)
        print(IMAGES / name)
