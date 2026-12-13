"""Run with:  python -m pytest test_extractor.py   (or: python test_extractor.py)"""
from extractor import _detect_insurer, _VEH_REG, _next_line_value


def test_previous_insurer_does_not_steal_the_label():
    # A Go Digit policy that names TATA AIG as the previous insurer. TATA AIG is
    # first in the catalogue, which used to win.
    text = ("Go Digit General Insurance Ltd. Digit Private Car Policy ... Go Digit ... "
            "Previous Insurer: TATA AIG General Insurance Co. Ltd. ... Go Digit")
    assert _detect_insurer(text) == "Go Digit"


def test_tie_goes_to_earliest_mention():
    assert _detect_insurer("SBI General Insurance quote. Previous insurer: New India") == "SBI General"


def test_no_insurer():
    assert _detect_insurer("nothing here") == "N/A"


def test_registration_rejects_dates():
    assert _VEH_REG.search("ON 01-OCT-2022") is None
    assert _VEH_REG.search("Reg No: MH 12 AB 3456").group(1) == "MH 12 AB 3456"
    assert _VEH_REG.search("DL01XY7890").group(1) == "DL01XY7890"


def test_wrapped_label_is_not_taken_as_the_value():
    # Go Digit policy schedule wraps its label over two lines.
    lines = ["Make", "MERCEDES-BENZ", "Model/Vehicle Variant (Sub-", "Type)", "GLE/300 d 4Matic"]
    assert _next_line_value(lines, r"model\s*/?\s*vehicle\s+variant.*") == "GLE/300 d 4Matic"
    assert _next_line_value(lines, r"make") == "MERCEDES-BENZ"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("all tests passed")
