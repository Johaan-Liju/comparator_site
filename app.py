import hashlib
import hmac
import io
import json
import os
import re
import tempfile
import time
import uuid
from datetime import timedelta
from urllib.parse import quote

from flask import Flask, render_template, request, send_file, jsonify, session, redirect, url_for
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.drawing.image import Image as XLImage

from extractor import (
    extract_policy_data, CORE_ADDONS, EXTENDED_ADDONS,
    _pymupdf_lines, _plumber_extract, _build_kv,
)

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024

# ── Access control ───────────────────────────────────────────────────────────
# Locally (python app.py) no password is needed. When hosted, the Dockerfile
# sets REQUIRE_AUTH=1 and the app refuses to start until APP_PASSWORD is set,
# so it can never go online unprotected by accident.
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")
HOSTED = os.environ.get("REQUIRE_AUTH") == "1"
if HOSTED and not APP_PASSWORD:
    raise RuntimeError("APP_PASSWORD environment variable must be set for the hosted app.")

# Signing key for login cookies. Derived from the password when not given
# explicitly, so changing APP_PASSWORD logs everyone out.
app.secret_key = os.environ.get("SECRET_KEY") or hashlib.sha256(
    ("policy-comparison-session:" + APP_PASSWORD).encode()
).hexdigest()
app.config.update(
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=HOSTED,
)

XLSX_MIMETYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@app.before_request
def require_login():
    if not APP_PASSWORD or request.endpoint in ("login", "static") or session.get("authed"):
        return None
    if request.method == "GET":
        return redirect(url_for("login"))
    return jsonify({"error": "You have been logged out. Please refresh the page and log in again."}), 401


@app.route("/login", methods=["GET", "POST"])
def login():
    if not APP_PASSWORD:
        return redirect(url_for("index"))
    error = None
    if request.method == "POST":
        given = request.form.get("password", "").encode()
        if hmac.compare_digest(given, APP_PASSWORD.encode()):
            session.clear()
            session.permanent = True
            session["authed"] = True
            return redirect(url_for("index"))
        time.sleep(1)  # slow down password guessing
        error = "Wrong password. Please try again."
    return render_template("login.html", error=error), (401 if error else 200)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


def _is_known(v) -> bool:
    return bool(v) and str(v).strip().upper() not in ("N/A", "NONE", "")


def pick_header(policies: list) -> dict:
    """The sheet's header (vehicle, owner, expiry) describes the customer, not
    one quote. Each insurer prints these fields differently and some omit them,
    so take the best value across all uploaded quotes instead of only the first."""
    def first_known(key, prefer=None):
        vals = [p.get(key) for p in policies if _is_known(p.get(key))]
        if prefer:
            preferred = [v for v in vals if prefer(v)]
            if preferred:
                return preferred[0]
        return vals[0] if vals else "N/A"

    # Expiry: the date most quotes agree on (one odd quote can't override it).
    dates = [p.get("policy_expiring_date") for p in policies if _is_known(p.get("policy_expiring_date"))]
    expiry = max(dates, key=lambda d: (dates.count(d), -dates.index(d))) if dates else "N/A"

    return {
        "product":              "Motor Insurance",
        "vehicle_model":        first_known("vehicle_model", prefer=lambda v: len(str(v).split()) >= 2),
        "policy_expiring_date": expiry,
        "insured_name":         first_known("insured_name", prefer=lambda v: len(str(v).split()) >= 2),
        "registration_number":  first_known("registration_number"),
    }


def build_comparison_excel(policies: list, output_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Comparison"

    DARK_BLUE = "002060"
    GREEN     = "3A7D22"
    RED       = "FF0000"
    WHITE     = "FFFFFF"

    def fill(hex_color):
        return PatternFill(start_color=hex_color, end_color=hex_color, fill_type="solid")

    def bfont(color="000000", size=11):
        return Font(bold=True, color=color, size=size)

    thin   = Side(border_style="thin", color="CCCCCC")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    right  = Alignment(horizontal="right",  vertical="center", wrap_text=True)
    left   = Alignment(horizontal="left",   vertical="center", wrap_text=True)

    # ── logo ────────────────────────────────────────────────────────────────
    logo_path = os.path.join(os.path.dirname(__file__), "logo.jpeg")
    if os.path.exists(logo_path):
        logo_img = XLImage(logo_path)
        logo_img.width  = 130
        logo_img.height = 65
        logo_img.anchor = "A1"
        ws.add_image(logo_img)
        ws.row_dimensions[1].height = 50

    first = pick_header(policies)
    n     = len(policies)
    last_col = get_column_letter(2 + n)

    # ── rows 2-6: shared header ──────────────────────────────────────────────
    header_info = [
        ("Product:",              first.get("product", "Motor Insurance"), False),
        ("Vehicle Model:",        first.get("vehicle_model", "N/A"),       True),
        ("Policy Expiring Date:", first.get("policy_expiring_date", "N/A"),True),
        ("Insured Name:",         first.get("insured_name", "N/A"),        True),
        ("Registration Number:",  first.get("registration_number", "N/A"), True),
    ]
    for i, (label, value, red) in enumerate(header_info, start=2):
        b = ws.cell(row=i, column=2, value=label)
        b.font = bfont(); b.alignment = right
        c = ws.cell(row=i, column=3, value=value)
        c.font = bfont(RED if red else "000000")
        c.alignment = left
        if n > 1:
            ws.merge_cells(f"C{i}:{last_col}{i}")

    # ── row 7: insurers ──────────────────────────────────────────────────────
    lb = ws.cell(row=7, column=2, value="Insurer:")
    lb.font = bfont(); lb.alignment = right
    for i, pol in enumerate(policies):
        c = ws.cell(row=7, column=3+i, value=pol.get("insurer", "N/A"))
        c.font = bfont(); c.alignment = center; c.border = border

    # ── rows 8-11: details ───────────────────────────────────────────────────
    for r, label, key in [
        (8,  "Policy Type:",                   "policy_type"),
        (9,  "Plan Coverage:",                 "plan_coverage"),
        (10, "Insured Declared Value (IDV):",  "idv"),
        (11, "Total Premium Payable:",         "total_premium"),
    ]:
        lb = ws.cell(row=r, column=2, value=label)
        lb.font = bfont(); lb.alignment = right
        for i, pol in enumerate(policies):
            c = ws.cell(row=r, column=3+i, value=pol.get(key))
            c.font = bfont(); c.alignment = center; c.border = border

    # ── row 12: ADD-ONS header ───────────────────────────────────────────────
    for col in range(2, 3+n):
        c = ws.cell(row=12, column=col, value="ADD-ONS:")
        c.font = Font(bold=True, color=WHITE)
        c.fill = fill(DARK_BLUE)
        c.alignment = center; c.border = border

    # ── determine which extended add-ons actually appear in any policy ───────
    active_extended = [
        name for name in EXTENDED_ADDONS
        if any(pol.get("addons", {}).get(name) == "Yes" for pol in policies)
    ]
    addon_rows = CORE_ADDONS + active_extended

    # ── add-on rows ──────────────────────────────────────────────────────────
    for ai, addon in enumerate(addon_rows):
        r = 13 + ai
        lb = ws.cell(row=r, column=2, value=f"{addon}:")
        lb.font = Font(bold=True, color=WHITE)
        lb.fill = fill(GREEN)
        lb.alignment = right; lb.border = border
        for i, pol in enumerate(policies):
            val = pol.get("addons", {}).get(addon, "No")
            c = ws.cell(row=r, column=3+i, value=val)
            c.font = Font(bold=True, color="1F7A1F" if val == "Yes" else "CC0000")
            c.alignment = center; c.border = border

    # ── column widths / row heights ──────────────────────────────────────────
    ws.column_dimensions["A"].width = 3
    ws.column_dimensions["B"].width = 44
    for i in range(n):
        ws.column_dimensions[get_column_letter(3+i)].width = 22

    ws.row_dimensions[9].height  = 45
    ws.row_dimensions[12].height = 20
    ws.freeze_panes = "C7"
    wb.save(output_path)


@app.route("/")
def index():
    return render_template("index.html", auth_enabled=bool(APP_PASSWORD))


def _save_upload(f, folder: str, index: int) -> str:
    """Save an upload under a neutral name; only the extension is kept,
    because the extractor uses it to tell images from PDFs."""
    ext = os.path.splitext(f.filename or "")[1].lower()
    path = os.path.join(folder, f"upload_{index}{ext}")
    f.save(path)
    return path


@app.route("/analyze", methods=["POST"])
def analyze():
    files = [f for f in request.files.getlist("policies") if f.filename]
    if not files:
        return jsonify({"error": "No files uploaded"}), 400
    if len(files) > 5:
        return jsonify({"error": "Maximum 5 policy files allowed"}), 400

    policies, errors = [], []

    # Uploads live in a temporary folder that is deleted as soon as
    # extraction finishes. Nothing about the customer is kept on the server.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for i, f in enumerate(files):
            path = _save_upload(f, tmp, i)
            try:
                policies.append(extract_policy_data(path, filename=f.filename))
            except Exception as e:
                # Show the user's own file name, not the internal temp path.
                msg = str(e).replace(os.path.basename(path), f.filename)
                msg = re.sub(r"[^\s'\"]*[\\/]+(?=" + re.escape(f.filename) + ")", "", msg)
                errors.append(f"{f.filename}: {msg}"[:300])

    if not policies:
        return jsonify({"error": "Could not extract data from any file.", "details": errors}), 400

    # Build the workbook in memory and send it straight back.
    buf = io.BytesIO()
    build_comparison_excel(policies, buf)
    buf.seek(0)

    output_name = f"Policy_Comparison_{uuid.uuid4().hex[:8]}.xlsx"
    resp = send_file(buf, mimetype=XLSX_MIMETYPE, as_attachment=True, download_name=output_name)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Policies-Processed"] = str(len(policies))
    if errors:
        resp.headers["X-Warnings"] = quote(json.dumps(errors))
    return resp


@app.route("/debug", methods=["POST"])
def debug_pdf():
    f = request.files.get("policy")
    if not f:
        return jsonify({"error": "No file"}), 400
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        fpath = _save_upload(f, tmp, 0)
        full_text, lines = _pymupdf_lines(fpath)
        plumber, grouped = _plumber_extract(fpath)
        tables    = [row for table in grouped for row in table]
        kv        = _build_kv(lines)
        parsed    = extract_policy_data(fpath, filename=f.filename)
        return jsonify({
            "pymupdf_text":  full_text[:8000],
            "plumber_text":  plumber[:4000],
            "lines_sample":  lines[:80],
            "tables":        tables[:30],
            "kv_pairs":      dict(list(kv.items())[:60]),
            "parsed_result": parsed,
        })


if __name__ == "__main__":
    # Local use only. Set FLASK_DEBUG=1 for auto-reload while developing;
    # never enable it on a public server. The hosted app runs under gunicorn.
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", port=5000)
