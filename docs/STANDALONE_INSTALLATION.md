# Standalone ZIP build and local installation

Package the exact approved release commit after review and version approval. Use
Git to package the tracked source, templates, catalog, pricing snapshots, tests,
handover documents and offline academic evidence. The ZIP is a source
distribution and needs Python and dependencies on the destination machine.
The Git repository retains commit history. [Release checklist](RELEASE_V2.0.0.md)

## Build and verify the source ZIP

From a repository checkout with the approved commit available, replace the
example value with the reviewed full SHA.

```sh
release_sha='<approved full commit SHA>'
git rev-parse --verify "${release_sha}^{commit}"
git archive --format=zip --prefix=CloudSelect-v2.0.0/ \
  --output=CloudSelect-v2.0.0.zip "$release_sha"
shasum -a 256 CloudSelect-v2.0.0.zip > CloudSelect-v2.0.0.zip.sha256
unzip -t CloudSelect-v2.0.0.zip
```

Record the exact SHA, archived snapshot versions, tested operating systems and
Python versions with the checksum. On Linux, `sha256sum` can replace `shasum`.
On Windows, use `Get-FileHash CloudSelect-v2.0.0.zip -Algorithm SHA256` in
PowerShell and compare the reported hex digest. Extract and test a clean copy
before distributing it. The archive excludes the `.git` database, untracked
files, virtual environments, caches and private local configuration.
Git export attributes omit the repository's CI tooling. The ZIP includes the
guides, contributor record, and academic evidence. Use `unzip -Z1` to
review the file list, scan the clean extraction and confirm exported sample
records contain no private workload notes before distributing the ZIP.

## Install from the extracted folder

Use Python 3.12 for a standalone installation. The extracted ZIP and offline
wheelhouse were exercised on macOS arm64 with Python 3.12.16. Hosted CI exercises
the repository suite on Ubuntu 24.04 with Python 3.12. Python 3.9.6 passed the
frozen baseline suite locally. Windows installation commands are supplied for
convenience and still need validation on the target machine. Open a shell in the extracted `CloudSelect-v2.0.0` folder. Separate
commands below are supplied for macOS/Linux and for Windows PowerShell.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q
FLASK_DEBUG=0 HOST=127.0.0.1 PORT=5088 python app.py
```

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
$env:FLASK_DEBUG='0'
$env:HOST='127.0.0.1'
$env:PORT='5088'
.\.venv\Scripts\python.exe app.py
```

Open [the local app](http://127.0.0.1:5088) and verify scenario D and its JSON
download. Stop the server with Ctrl+C. Port 5088 can be replaced with another
unused local port. Live pricing uses the local AWS profile and Google ADC when
available; Azure pricing is public. See the [README live pricing setup](../README.md#configure-live-pricing-credentials).

## Offline use

Install dependencies in advance. For a disconnected presentation computer,
download a wheelhouse on a connected machine using matching OS, architecture
and Python before transferring it. Use a fresh directory per platform and Python
version. Keep the wheelhouse separate from the source ZIP.

On the connected preparation machine:

```sh
python -m pip download --only-binary=:all: -r requirements.txt -d wheelhouse
```

Transfer the source ZIP and wheelhouse to the target. Extract the ZIP, put the
wheelhouse alongside `requirements.txt`, and activate a fresh virtual environment
using the installation steps above. On Windows, use the venv's
`.\.venv\Scripts\python.exe` in place of `python`. Install and check without
contacting a package index:

```sh
python -m pip install --no-index --find-links=wheelhouse -r requirements.txt
python -m pip check
python -m pytest -q
```

Rehearse startup and the scenario D download on the actual machine while
disconnected. If the wheel download reports an unavailable binary, prepare the
wheelhouse on a matching supported environment before the handoff.

To run entirely offline with the bundled pricing snapshot, set
`CLOUDSELECT_LIVE_PRICING=0` before starting Flask. The decision engine loads
its evidence locally. The UI can request Google Fonts
when online and uses fallback fonts without that connection. The saved JSON,
CSV and SVG evidence can be viewed without a server. Replay of a downloaded
record from the matching ZIP revision works locally. Replaying a historical
export against the exact earlier reviewed source requires access to the
corresponding Git objects, so keep an approved local repository clone for that
exercise. Figure regeneration uses the optional report environment.

[Examination runbook](PHASE_08_DEMO.md) · [Offline evidence directory](evidence/phase8/) · [Academic handoff](PHASE_09_SUBMISSION.md)
