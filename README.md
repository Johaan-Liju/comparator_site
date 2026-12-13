# Motor Insurance Policy Comparison Tool

A web application that extracts data from up to 5 motor insurance policy PDFs and generates a styled side-by-side comparison Excel sheet — **no API keys or paid services**. Run it on your own computer, or host it online behind a password so anyone in the office can use it from a browser (see [Putting it online](#putting-it-online)).

---

## Features

- Upload up to 5 motor insurance PDFs (quotes or renewal notices)
- Automatically detects insurer, vehicle details, IDV, premium, and 15+ add-ons
- Generates a formatted Excel comparison chart matching industry-standard templates
- Supports major Indian insurers: TATA AIG, ICICI Lombard, Bajaj Allianz, Zuno, HDFC ERGO, and more
- Debug mode to inspect raw extracted text and KV pairs for any PDF
- Drag-and-drop file upload UI

---

## Supported Add-Ons

| Add-On | Add-On |
|--------|--------|
| Nil Depreciation | NCB Protection |
| Engine Protection | IMT 23 |
| Consumables Cover | IMT 25 (CNG/LPG) |
| Road Side Assistance | Passenger PA Cover |
| Return To Invoice | Tyre Protection |
| Emergency Transport & Hotel | Key Replacement |
| Personal Belongings Cover | Emergency Medical Expenses |
| Legal Liability to Paid Driver | Personal Accident (Owner Driver) |

---

## Requirements

- Python 3.10+
- pip

- Optional: [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) for scanned PDFs and photos of quotes (the hosted version installs it automatically)

### Python Dependencies

See `requirements.txt`: flask, pdfplumber, pymupdf, openpyxl, pytesseract, Pillow, and gunicorn (the production server used when hosted).

---

## Installation

```bash
# Clone or download the project
cd acha_agent

# Install dependencies
pip install -r requirements.txt
```

---

## Usage

### Start the server

```bash
python app.py
```

Then open your browser at: **http://localhost:5000**

No password is needed when running locally. To test the login screen locally, set `APP_PASSWORD` before starting. For auto-reload while editing code, set `FLASK_DEBUG=1` (never on a public server).

### Using the web UI

1. Drag and drop up to 5 policy PDFs onto the upload area, or click to browse
2. Click **Analyze & Generate Comparison**
3. Download the generated Excel file when processing is complete

### Debug a single PDF

Click **Debug PDF** after selecting a file to inspect:
- Raw extracted text (PyMuPDF and pdfplumber)
- Detected KV field pairs
- Table data
- Full parsed result

This is useful for diagnosing why a specific field or add-on wasn't detected correctly.

---

## Putting it online

The included `Dockerfile` packages the app with Tesseract and a production server (gunicorn), so it can run on any host that accepts Docker. It is hosted on [Railway](https://railway.com):

1. Push this code to a **private** GitHub repository.
2. On Railway: **New Project → Deploy from GitHub repo**, and pick the repository. Railway detects the `Dockerfile` automatically.
3. In the service's **Variables** tab, add `APP_PASSWORD` with a strong password (mark it **sealed** so it can't be read back). The app refuses to start without it. Click **Deploy** to apply.
4. **Settings → Networking → Generate Domain**. Share the `https://….up.railway.app` link and the password with the office.
5. Optional but recommended: **Settings → Healthcheck Path** = `/login`. A broken deploy is then rejected and the previous version keeps running.

Plan: the **Free** plan works. Also add the variable `WEB_CONCURRENCY` = `1`: it runs one server process, which keeps even the largest uploads (several long policy documents) inside Free's 512 MB. Two uploads at the same moment then take turns. Free sleeps after a few idle minutes, so the first visit afterwards can fail or be slow; refreshing fixes it. **Hobby** ($5/month) stays always on; there you can leave `WEB_CONCURRENCY` out.

Do not use Vercel for this app: it has no Tesseract (scanned PDFs such as most ICICI quotes fail) and caps uploads at 4.5 MB.

After that:
- **Updating the app:** push to GitHub and Railway redeploys automatically.
- **Changing the password:** edit `APP_PASSWORD` on Railway and click **Deploy**. Everyone is logged out and must use the new one.
- **Staying logged in:** a login lasts 30 days per browser, or until **Log out** is clicked.

### Privacy

Uploaded PDFs are saved to a temporary folder only while they're being read, then deleted. The Excel file is built in memory and sent straight back. Nothing about customers is stored on the server.

### Testing the hosted setup locally

```bash
docker build -t policy-comparison .
docker run -p 8000:8000 -e APP_PASSWORD=choose-a-password policy-comparison
```

Then open **http://localhost:8000**.

---

## How It Works

### Text Extraction

Uses two extraction engines and picks the richer result:

- **PyMuPDF (`fitz`)** — word-position-based line reconstruction; preserves column separation (used for all per-line parsing)
- **pdfplumber** — layout-mode text extraction; captures more text in complex layouts (used for keyword search)

### Field Detection

- **Insurer** — matched against a catalogue of 20 Indian insurers using regex patterns
- **IDV** — searches for "Total IDV", "Insured Declared Value", minimum threshold of ₹50,000 to avoid false matches
- **Premium** — targets "Total Premium Payable" / "Final Premium" (GST-inclusive totals)
- **Registration, Expiry Date** — pattern matched from KV pairs and line context
- **Insured Name** — KV lookup with 15+ field label variants; falls back to "Dear Mr./Mrs." salutation; insurer names are automatically filtered out

### Add-On Detection (3-pass system)

1. **Pass 1** — keyword presence in the isolated add-on section using a domain-expert canonical term list (200+ terms across 15 core add-ons)
2. **Pass 2** — table rows with explicit Yes/No cells
3. **Pass 3** — line-by-line Yes/No scanning

Negation markers (`not opted`, `not covered`, `excluded`, `N/A`) suppress false positives with a 50-character context window.

### Excel Output

Generated with `openpyxl`, styled to match the reference template:
- Dark blue header (`#002060`)
- Green add-on labels (`#3A7D22`)
- Yes/No values color-coded green/red
- Dynamic columns for each insurer
- Extended add-on rows appear only when detected in at least one policy

---

## Known Limitations

- **Scanned / image-only PDFs** are read with Tesseract OCR, which is less reliable than a real text layer. For example, an insurer name that only appears in a logo may come out as N/A.
- **Bundled add-ons** (e.g., ICICI Lombard's RSA and Tyre bundled inside "Smart Saver Plus") cannot be detected because they are not listed as individual line items in the PDF
- **Name extraction** may return N/A for PDFs that don't include a clearly labeled insured/customer name field

---

## Project Structure

```
acha_agent/
├── app.py              # Flask routes, login, and Excel generation
├── extractor.py        # PDF extraction and add-on detection logic
├── requirements.txt    # Python dependencies
├── Dockerfile          # Hosted setup: Tesseract + gunicorn, password required
├── logo.jpeg           # Logo placed at the top of each Excel sheet
└── templates/
    ├── index.html      # Upload page
    └── login.html      # Password page (only shown when APP_PASSWORD is set)
```

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/` | Upload UI |
| `GET`/`POST` | `/login` | Password page (only when `APP_PASSWORD` is set) |
| `GET` | `/logout` | End the session |
| `POST` | `/analyze` | Process PDFs, returns the Excel file directly (warnings in the `X-Warnings` header) |
| `POST` | `/debug` | Inspect raw extraction data for one PDF |

When `APP_PASSWORD` is set, every route except `/login` requires being logged in.
