# CloudSelect V2.0

CloudSelect is an academic decision support system for choosing among three
representative cloud virtual machines for a stated workload. Comparing sticker
prices alone can overlook storage, internet transfer, capacity, and mandatory
evidence. CloudSelect estimates scoped monthly costs, checks hard requirements,
and shows which alternatives can be ranked and why.

The objective is a reproducible comparison, with explicit missing evidence,
documented preference weights, and sensitivity analysis. The compared options
are AWS EC2 `t3.medium`, Azure VM `B2s`, and Google Compute Engine `e2-medium`.
CloudSelect runs locally with Python and a browser. Live public pricing is
enabled by default: Azure uses its public Retail Prices API, AWS uses the
filtered Price List API and local AWS credentials, and Google Cloud uses ADC.
The catalog currently contains only these three VM sizes; live pricing does not
discover additional sizes.

## Capabilities

- Compare documented capacity and monthly cost components against a workload.
- Apply optional budget and deployment certification requirements.
- Weight cost, security fit, scalability, performance, and ease of management.
- Inspect confirmed, provisional and excluded alternatives, exact ties, and
  one-way sensitivity ranges. Explore candidate-set and egress allowance effects.
- Run historical presets A–C and workload scenarios D–F. Download deterministic
  JSON, validate its contents, and replay it against matching software and data.

## Architecture and stack

Flask receives a workload and renders HTML through Jinja. Python modules load
local JSON snapshots, estimate costs, check eligibility, rank candidates, and
calculate sensitivity. Browser JavaScript helps enter preferences. The server
validates and evaluates them. Pytest covers tests and the Flask routes. GitHub
Actions runs the hosted suite.

| Path | Purpose |
| --- | --- |
| `app.py` | Flask routes and local server entry point |
| `dss/` | Validation, costing, eligibility, scoring, sensitivity and export |
| `data/` | Versioned provider catalog and pricing, plus a historical fixture |
| `templates/`, `static/` | Jinja pages, CSS and JavaScript |
| `tests/` | Model and web regression tests |
| `scripts/` | Offline replay, academic artifacts and local latency analysis |
| `docs/` | Guides, verification, methodology, evidence and attribution |

## Install and run

Use Python **3.12**, a terminal and a browser. Git is needed for a clone.
Alternatively extract an approved [standalone ZIP](docs/STANDALONE_INSTALLATION.md)
and start at the virtual environment step. macOS ARM64 with Python 3.12.16
was tested from a clean ZIP and wheelhouse. Hosted Ubuntu 24.04 CI tests
Python 3.12. Python 3.9.6 also passed the historical local suite. The Windows
commands are documented and remain unverified on Windows.

### macOS and Linux

```bash
git clone https://github.com/Ashutoshpatil4902/Cloudselect.git
cd Cloudselect
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q
FLASK_DEBUG=0 HOST=127.0.0.1 PORT=5088 python app.py
```

### Windows PowerShell

```powershell
git clone https://github.com/Ashutoshpatil4902/Cloudselect.git
cd Cloudselect
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
$env:FLASK_DEBUG="0"
$env:HOST="127.0.0.1"
$env:PORT="5088"
.\.venv\Scripts\python.exe app.py
```

Open [CloudSelect on loopback](http://127.0.0.1:5088). Stop with **Ctrl+C**.

### Configure live pricing credentials

Azure retail prices are public. For AWS, configure the normal AWS credential
chain with read-only `pricing:GetProducts` permission; set `AWS_PROFILE` to a
profile configured outside the source tree if needed. For Google Cloud, install
and configure `gcloud`, then run:

```sh
gcloud auth application-default login --scopes=https://www.googleapis.com/auth/cloud-billing.readonly
```

Do not put access keys or OAuth tokens in source files or paste them into the
app. Provider lookup failures are shown as unavailable rates, never replaced by
the bundled snapshot. Results cache live quotes for up to one hour. For offline
use, set `CLOUDSELECT_LIVE_PRICING=0` before starting Flask; those results use
the dated bundled snapshot instead.

For subsequent startup on macOS or Linux:

```bash
cd Cloudselect
source .venv/bin/activate
FLASK_DEBUG=0 HOST=127.0.0.1 PORT=5088 python app.py
```

For subsequent startup on Windows:

```powershell
cd Cloudselect
$env:FLASK_DEBUG="0"
$env:HOST="127.0.0.1"
$env:PORT="5088"
.\.venv\Scripts\python.exe app.py
```

If the port is occupied, pick another port and use it in the browser URL. If
imports fail, run `python -m pip check` with the same virtual environment
interpreter that starts Flask. If a browser tab cannot connect, check that Flask
is running and that the host and port match the terminal output.

### Offline operation and export

Prepare dependencies on a connected matching OS, CPU architecture and Python
version, then install from the [offline wheelhouse](docs/STANDALONE_INSTALLATION.md#offline-use).
Set `CLOUDSELECT_LIVE_PRICING=0` for offline evaluations. The optional Google
Fonts stylesheet falls back to system fonts offline.

Download evaluation JSON from Results and run
`python -m scripts.verify_evaluation path/to/cloudselect-evaluation-v1.json`.
Matching current ZIP exports replay without Git metadata. Historical replay may
need the matching approved Git objects. Restart Flask after source changes so
the software fingerprint reflects the new source.

## Data and limitations

The [capacity catalog](data/catalog.v1.json) and [pricing snapshot](data/pricing.v1.json)
contain dated observations, regions, units, and source URLs. Live lookup covers
the currently catalogued SKUs only. Input limits are 100 vCPU, 128 GiB RAM, and
20,000 GB storage, but larger requests can still fail capacity checks because
the catalog does not yet include larger sizes. Live exports preserve quote
lines and sources but are explicitly non-replayable; snapshot exports remain
replayable with matching software and files. Results are scoped estimates.
Deployment certification applicability and non-cost provider observations
remain unresolved. Synthetic records demonstrate mathematics and verification.
Local latency measurements apply to the test computer. Neither is provider
performance evidence. One-way sensitivity describes a single weight varying
at a time.

## Documentation

[User guide](docs/USER_GUIDE.md) · [Maintenance guide](docs/MAINTENANCE_GUIDE.md) · [Verification](docs/TEST_RESULTS.md) · [Contributors](CONTRIBUTORS.md)
