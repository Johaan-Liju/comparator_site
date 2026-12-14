"""Run with:  python -m pytest test_extractor.py   (or: python test_extractor.py)"""
from extractor import _detect_insurer, _VEH_REG, _next_line_value, _detect_addons, _SECTION_START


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


def test_tata_addon_wording():
    text = ("Section - I ADD ON COVERS(C)\nAdd : Repair of Glass, Rubber & Plastic Parts (TA08)\n"
            "₹ 0\nAdd : Misfuelling (TA24)\n₹ 85.00\n")
    addons, _ = _detect_addons(text, text.splitlines(), [])
    assert addons["IMT 23"] == "Yes" and addons["Misfuel Cover"] == "Yes"


def test_icici_smart_saver_and_total_with_addon():
    # ICICI prints "Total Premium with Addon" after the add-ons; it must not start the add-on section.
    assert not _SECTION_START.search("Total Premium with Addon")
    text = ("EME Cover\n₹ 299\nILSmartAssist - Prime\n₹ 499\nSmart Saver Plus\n₹ 100\n"
            "Total Premium with Addon\n₹ 5845\n")
    addons, _ = _detect_addons(text, text.splitlines(), [])
    assert addons["Smart Saver (ICICI)"] == "Yes" and addons["Emergency Medical Expenses"] == "Yes"
    assert addons["IL Smart Assist (ICICI)"] == "Yes" and addons["Road Side Assistance"] == "No"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("all tests passed")
