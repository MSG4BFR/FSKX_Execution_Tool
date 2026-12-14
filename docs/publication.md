# Preparing standalone R and Python models

The operator command `python -m publication` builds an execution image for a single
script without an FSKX archive. It runs from the root of a trusted Runner checkout.
It uses the Runner's import aliases and Micromamba image. It needs no AI provider.
The web application and its existing archive resolution are unchanged.

## Requirements

- Python 3.11 or newer on the operator machine, using the standard library.
- A trusted **local** Docker daemon with BuildKit and Linux/amd64 containers.
  Check your selected Docker context and environment before starting.
- An existing, trusted image built from this repository's root Dockerfile.
  For example, run `docker build -t fskx-runner:local .` in a clean checkout.
  Check its image ID using `docker image inspect --format '{{.Id}}' fskx-runner:local`.
- A private writable cache directory outside the checkout. Restrict its permissions
  to the operator. Keep Docker access, the cache and any managed catalog away from
  model authors and MCP clients.

## Inspect and prepare

These examples use a synthetic cooling curve. The temperature starts at 84 degrees,
approaches 20 degrees and loses half the remaining difference every three minutes.
In a POSIX shell, choose one of the following sets of arguments.

```sh
demo=docs/publication-examples
set -- --base fskx-runner:local --script "$demo/cooling.R" --version 4.5 \
  --package jsonlite==2.0.0 --parameters "$demo/parameters.json" --file "$demo/times.csv"
```

```sh
demo=docs/publication-examples
set -- --base fskx-runner:local --script "$demo/cooling.py" --version 3.12 \
  --package more-itertools==10.7.0 --pypi more-itertools \
  --parameters "$demo/parameters.json" --file "$demo/times.csv"
```

1. Run `python -m publication inspect "$@"`. It reads inputs without evaluating the
   model. Review the source and input files separately. Compare the base ID with
   your trusted image and check package names, versions and sources. R6 or NumPy
   should appear automatically alongside the explicitly pinned dependency.
2. Set `review` to the inspected `review_sha256` and `cache` to the private directory.
   Run the first command below once to permit provisioning. Use the second command
   for offline reuse. Each command returns a JSON summary and the environment lock path.

```sh
python -m publication prepare "$@" --cache "$cache" --review "$review" --allow-downloads
python -m publication prepare "$@" --cache "$cache" --review "$review"
```

A PowerShell example for the Python model follows. Inspect the printed plan before
entering its hash. Use the same arguments on subsequent calls.

```powershell
$demo = 'docs/publication-examples'
$options = @('--base','fskx-runner:local','--script',"$demo/cooling.py",'--version','3.12',
             '--package','more-itertools==10.7.0','--pypi','more-itertools',
             '--parameters',"$demo/parameters.json",'--file',"$demo/times.csv")
$cache = Join-Path $HOME 'publication-locks'
python -m publication inspect @options
$review = Read-Host 'Reviewed SHA-256'
python -m publication prepare @options --cache $cache --review $review --allow-downloads
python -m publication prepare @options --cache $cache --review $review
```

The review covers the script bytes, canonical JSON parameters, companion file names
and contents, display name, requirements, build recipe and base ID. Changes require
a new review. Scripts with the same environment can reuse an image. The lock binds
the recipe and base to the resulting local image ID, observed interpreter and
packages, Conda build records and SHA-256 hashes of installed packages and wheels.
A cache hit repeats offline inspection. An absent lock fails offline. A missing
locked image, changed inventory or invalid lock interrupts preparation. Restore
the original image or use a new cache directory to provision and review a new
resolution. Back up the image and lock together. A future solve can select different
builds even for identical top-level pins.

## Script contract and limitations

- Provide one UTF-8 `.R` or `.py` file without a BOM (32 KiB maximum). Supply
  `--version major.minor` to accept a matching patch or specify all three components.
  Use `--name` for a short ASCII display name if the file stem is unsuitable.
- Read parameters from `inputs.json` (JSON object, up to 64 KiB, default `{}`).
  Repeat `--file` for up to 16 flat CSV, TSV, XLSX, JSON or TXT inputs. Use lowercase
  extensions and simple alphanumeric stems with optional underscores and hyphens.
  The total input limit is 4 MiB. Write a UTF-8 `result.csv` in the working directory.
  Printing output alone will fail the managed script contract.
- Python discovery uses the host's AST, standard library list and the Runner's
  import-to-distribution mapping. R discovery recognizes common literal calls to
  `library`, `require`, `requireNamespace`, `loadNamespace` and namespace references.
  Static discovery can miss dynamic imports or include optional packages. Inspect
  every proposed name for mistakes and supply extra dependencies via `--package NAME`.
  Scripts that require relative source files, special system libraries or downloads
  at execution time may need adaptation.
- Conda-forge is the default source. R packages use the `r-` prefix internally.
  Use repeated `--package NAME==VERSION` options for exact pins. Select a pinned
  Python package with `--pypi NAME` for a binary wheel from PyPI. Declare wheel
  dependencies separately. The builder runs `pip check` and rejects a wheel request
  already satisfied by Conda. URL dependencies, arbitrary channels, source builds
  and version ranges are unsupported. A missing or mismatched pin fails preparation.

## Optional managed MCP execution

The image builder works independently. For execution via MCP, install a compatible
managed Runner with the `fskx_runner_api.science_host` operator module, its runtime
resolver and a separate `fskx-mcp-local` STDIO executable. These are external
integration prerequisites. Use an existing enrolled client and its private catalog.
From the operator environment, set `catalog` to that directory, `spec` to a new
private file outside the checkout and `client_id` to the enrolled client ID.

```sh
python -m publication prepare "$@" --cache "$cache" --review "$review" \
  --catalog "$catalog" --output "$spec"
```

This step records the image inventory and verifies it against the lock. The new
specification contains the code, parameter values, data and effective package pins.
Keep it private. After separate execution review, set `spec_sha256` to its checked
hash and grant one use through the existing operator command.

```sh
python -m fskx_runner_api.science_host approve-reviewed --catalog "$catalog" \
  --client-id "$client_id" --spec "$spec" --sha256 "$spec_sha256" --seconds 900
```

Use the managed controller's loopback endpoint and the client's existing
`fskx-mcp-local --client /private/client.json` STDIO configuration. The client can
inspect, plan, submit and retrieve results for an approved input. The controller
may enforce additional package and resource checks. It runs the model offline by
image ID and publishes the CSV and receipt. There is no MCP tool for downloading
packages, building images, granting approval or running arbitrary host commands.

## Trust boundaries and tests

Only the fixed Dockerfile, builder and normalized package requirements enter the
online build context. Package requests reveal dependency names to the registries.
Treat downloaded dependencies and install hooks as executable code. Use trusted
packages and an isolated local builder. Docker access is privileged. The review
hash checks consistency and the lock records what was installed. Neither authenticates
an untrusted package. Use a disposable VM for hostile inputs. Enforce host-side disk
and download limits for large solves.

The offline verification containers run as UID 1000 with a read-only root filesystem,
no mounts from the host, no network, dropped capabilities and resource limits.
The managed controller enforces its own execution policy. The tests below use the
existing script profile with a 10-second execution limit, 512 MiB RAM and 16 MiB scratch.

Run `python tests/test_publication.py` for offline regression tests. For the live
test, install the MCP Python SDK in the controller test environment and set
`binary` to the installed STDIO executable and `base_id` to the trusted image ID.

```sh
python tests/live_publication_mcp.py --binary "$binary" --cache "$cache" \
  --base fskx-runner:local --base-id "$base_id" --allow-downloads
```

Use an empty cache to exercise first provisioning. Repeat without
`--allow-downloads` for offline reuse. The test only approves the included,
hash-checked fixtures in a temporary catalog. It runs both models, verifies
single-use approval and request replay, checks artifact hashes and compares both
CSV files against 84, 52, 36, 28, 24, 22 and 21. The images and locks remain available.
