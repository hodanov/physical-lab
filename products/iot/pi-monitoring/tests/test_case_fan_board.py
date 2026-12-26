import pytest
from case_fan_board import (
    BOARD_WIRES,
    IMAGES,
    NETLIST,
    SCHEMATIC_PINS,
    SCHEMATIC_WIRES,
    Hole,
    board_pins_by_net,
    connected_pins,
    render_drawings,
)


def test_board_has_the_holes_of_the_ae_d_4h() -> None:
    holes = 0
    for row in range(1, 15):
        for column in range(1, 19):
            try:
                Hole(row, column)
            except ValueError:
                continue
            holes += 1

    assert holes == 228


def test_schematic_joins_exactly_the_pins_of_each_net() -> None:
    assert connected_pins(SCHEMATIC_PINS, SCHEMATIC_WIRES) == set(NETLIST.values())


def test_schematic_check_notices_a_missing_wire() -> None:
    assert connected_pins(SCHEMATIC_PINS, SCHEMATIC_WIRES[1:]) != set(NETLIST.values())


def test_board_joins_exactly_the_pins_of_each_net() -> None:
    assert board_pins_by_net(BOARD_WIRES) == dict(NETLIST)


@pytest.mark.parametrize(
    ("net", "wires", "message"),
    [
        ("GND", ("H3 H9", "H5 J5"), "touches"),
        ("5V", ("F3 E3 E15 F15", "D9 D10"), "not one connected wire"),
        ("BASE", ("H9 L10",), "not a straight run"),
        ("BASE", ("H9 A1",), "no hole"),
    ],
)
def test_board_check_rejects_bad_wiring(net: str, wires: tuple[str, ...], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        board_pins_by_net({**BOARD_WIRES, net: wires})


def test_transistor_legs_follow_the_datasheet_order() -> None:
    nets = board_pins_by_net(BOARD_WIRES)

    assert [
        next(net for net, pins in nets.items() if f"Q1.{leg}" in pins) for leg in ("E", "C", "B")
    ] == ["GND", "FAN-", "BASE"]


def test_committed_drawings_are_current() -> None:
    for name, svg in render_drawings().items():
        assert (IMAGES / name).read_text() == svg, f"run drawings/case_fan_board.py for {name}"
