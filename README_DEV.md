# Developer guide

This guide is for people who change the benchmarks, run individual suites, or
add SDKs and suites. To run the standard comparison, see the [README](README.md).

## Repository layout

```text
server_bench.py               the server benchmark: settings, running, command line
singlecore_server_bench.py    runs server_bench.py with one server core
multicore_server_bench.py     runs server_bench.py with four server cores
first_run.py                  one short measurement to check the setup
server_plots.py               the publication charts drawn from a saved run
bench/                        command-line entry points (python -m bench.<name>), reports
common/                       shared code: SDK list, database, workers, options, report helpers
  sdks.py                     the list of every server SDK
  servers/                    the built-in reference servers (open62541, Python)
  <sdk>/                      server programs of the other SDKs
throughput/                   suite: read/write throughput
server_limits/                suite: throughput and latency under growing load
server_capacity/              suite: highest sustained scalar Read rate
subscription/                 suite: monitored-item capacity
docs/                         adding-an-sdk.md
tests/                        regression tests
deps/                         pinned open62541 source and downloaded toolchains
```

## Setup

Requirements: Linux, Python 3.11 to 3.14, Git, a C compiler, CMake 3.21 or
later, and OpenSSL development headers (`build-essential cmake libssl-dev
python3-venv` on Debian and Ubuntu).

```sh
git submodule update --init --recursive
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m bench.build
```

`python -m bench.build` builds the native workers and only rebuilds what is out
of date. `--rebuild` forces a clean build; `--verbose` shows the compiler output.

To check that the setup works, run `python first_run.py`. It measures
open62541 against itself with scalar Reads, saves the run as `first-run` in
`results/first-run.db`, and serves the report until Ctrl-C.

Optional SDKs have their own flags; the flags can be combined:

| Flag | Builds | Platforms |
| --- | --- | --- |
| `--node` | Node.js and node-opcua | Linux x64 and arm64 |
| `--dotnet` | .NET and the OPC Foundation workers | Linux x64 and arm64 |
| `--milo` | Eclipse Milo with a pinned JDK and Maven | Linux x64 |
| `--gopcua` | gopcua with a pinned Go | Linux x64 |
| `--s2opc` | S2OPC with pinned mbedtls and expat | Linux x64 |
| `--async-opcua` | async-opcua with a pinned Rust | Linux x64 |
| `--node-opcua-fronts` | node-opcua served by front threads (needs `--node`) | Linux x64 |

Setup downloads the toolchains into `deps/`; measuring uses only what is
installed there. Details: [Node](common/node/README.md),
[.NET](common/dotnet/README.md), [server-only SDKs](common/SDK_SERVERS.md).

The native workers use the pinned open62541 source with fatal-only logging
(`UA_LOGLEVEL=600`). Measurements record its commit, compiler, build options,
generated configuration and binary hashes. Changed workers need a new named run.

## The SDK list

[common/sdks.py](common/sdks.py) lists every server SDK once: name, label, plot
and report colours, source folder, build step, the suites that accept it, and
whether the server benchmark measures it. Build flags, every suite's allowed
servers, report labels and colours, and the server benchmark read this list.
[Adding your OPC UA server SDK](docs/adding-an-sdk.md) describes the server
program and the entry. A checkout that keeps SDKs elsewhere adds them with
`common.extensions.register_sdk()`.

## The server benchmark

[server_bench.py](server_bench.py) holds the settings and the procedure; the two
scripts only choose the CPU allocation.

**Workload.** Throughput: ten native open62541 clients, 100 scalar Read requests
in flight per client, `None` and `Basic256Sha256`, seven repetitions.
Subscriptions: a linear sweep of monitored items with 10 ms and 100 ms sampling
and 1,000 ms publishing, observed by the client. The single-core run measures
every SDK in the list with `in_presets=True`, the multi-core run every SDK with
`multithreaded=True` (`preset()` in [server_bench.py](server_bench.py)). Edit
`benchmark_config()` to change the workload.

**CPU layout.** The server gets one logical CPU on each of its physical cores:
one core for `singlecore`, `MULTICORE_SERVER_CORES` (4) from
[common/workers.py](common/workers.py) for `multicore`. The other logical CPUs
of those cores stay idle. The throughput clients get all remaining physical
cores; the single subscription client needs only one of them. The run stops
before building anything if the machine has too few cores. Saved runs record
the CPUs in their `cpu_affinity` metadata.

**Runs and databases.** A run is saved as `singlecore-server` or
`multicore-server` in `results/bench-<run>-<date>.db`. A normal start clears
that run; `--continue` resumes the latest database with its saved settings;
a `DATABASE` argument selects another file. `--dry-run` prints the database, the
SDKs and the CPU layout.

**Optional servers.** `OPTIONAL_SERVERS` holds servers measured only with
`--with NAME`. Each one can skip the subscription sweep with a stated reason,
and can get a fresh server process for every throughput sample. The public
repository defines none.

**Timeouts.** The server benchmark allows ten minutes per throughput sample,
enough for the slower encrypted SDKs; other throughput runs allow 120 seconds.
`BENCH_SAMPLE_TIMEOUT` (seconds) overrides both without changing the workload.

**Charts.** [server_plots.py](server_plots.py) recomputes rates and progress
from the saved raw counts. Throughput bars show the mean, with ticks at ±1
sample standard deviation (n−1 denominator), ordered by unencrypted mean;
missing measurements read "No result". Subscription charts use a logarithmic
load axis and rank the servers by their largest passing load above the curves.

## Suites

| Suite | Measures |
| --- | --- |
| [throughput](throughput/README.md) | Read and write throughput across client/server pairs, payload sizes and security policies |
| [server_limits](server_limits/README.md) | Throughput and latency as client count and pipeline depth grow |
| [server_capacity](server_capacity/README.md) | Adaptive search for the scalar Read capacity of each server |
| [subscription](subscription/README.md) | Monitored-item capacity from application counter progress |

Every suite stores its settings, measurements and reports in one SQLite
database. `python -m bench bench.db` writes the default settings of every suite
and opens the scheduler. Without the scheduler, each suite has four commands:
`new` writes its defaults, `config` changes one setting, `sample` measures and
`show` serves the report. Each suite's README shows them in order.

`python -m bench.<suite> config <db> --help` lists a suite's settings. Narrow
the defaults before sampling: they can take a long time, and they include
servers that need an optional build. The server-capacity defaults include
Node.js and .NET; the subscription defaults also include Milo, gopcua and
S2OPC.

**Named runs.** `sample ... --name <name> --amend` continues a saved run; keep
its measurement settings unchanged. Each run keeps its own results, failures,
metadata, reports and a snapshot of its settings.

**Reports.** `python -m bench.show <db>` builds a combined page with a run
overview and one tab per suite, stores it in the database and serves it on
localhost until Ctrl-C. `--build-only` stores the reports without serving,
`--force` rebuilds cached reports, and `--name` selects a run. With
`--multicore <db>`, the Summary tab shows each SDK's faster result of the
single-core and the multi-core run; a multi-core variant such as
`node-opcua-fronts` (`variant_of`) counts as its SDK.

**Measurement conditions.** The benchmarks use local port 4840 and can saturate
the CPUs and memory. Run them on an idle machine and keep hardware, setup and
settings the same when comparing results. They measure specific operations, not
overall SDK quality.

**o6\Python evaluation package.** The pip-installed o6 package is an evaluation
version with a runtime limit per process. Longer cases may fail or stay
incomplete; this repository does not extend the limit.

## Tests

```sh
python -m pip install pytest
python -m pytest tests
```

Build the native workers first for the live checks across all four suites,
including encrypted throughput and subscription clocks:

```sh
BENCH_NATIVE_LIVE=1 python -m pytest tests/test_native_live.py
```

## Extending the harness

[common/extensions.py](common/extensions.py) registers additional suites
(`register_suite`), native projects (`register_c_project`), build steps
(`register_build_step`) and SDKs (`register_sdk`) before the harness loads.
Registered suites get the shared settings, scheduling, result storage and
reports.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the DCO sign-off and the additional
contributor license grant to o6 Automation GmbH.
