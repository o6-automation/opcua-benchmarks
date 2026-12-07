# OPC UA server benchmarks

How fast are OPC UA servers? This project measures the common open-source OPC UA
server SDKs on your own computer and draws the comparison as charts.

It compares open62541, o6\Python, asyncua, node-opcua, the OPC Foundation .NET
SDK, Eclipse Milo, gopcua, S2OPC and async-opcua.

![Requests per second of each OPC UA server, unencrypted and encrypted](docs/images/summary-throughput.png)

Single-core benchmark, measured 2026-12-03 on an Intel Core i5-1145G7 under Linux.

## What gets measured

The same client program measures every server.

| Test | Question it answers |
| --- | --- |
| Reads | How many read requests per second can the server answer? Ten clients keep asking for values, once unencrypted and once encrypted. |
| Subscriptions | How many changing values can the server watch and report without missing updates? The number of values grows until the server falls behind. |

There are two versions of the benchmark:

| Command | The server may use |
| --- | --- |
| `python singlecore_server_bench.py` | one CPU core |
| `python multicore_server_bench.py` | four CPU cores |

The multi-core benchmark measures only the servers that run on several
threads: the OPC Foundation .NET SDK, Eclipse Milo, gopcua, S2OPC, async-opcua,
and node-opcua served by one front thread per core. The others use one core and
would not get faster.

## Setup

You need Linux on x86_64 with Python 3.11 to 3.14, Git, a C compiler, CMake
3.21 or later, and the OpenSSL development headers. On arm64, Eclipse Milo,
gopcua, S2OPC and async-opcua cannot be built, so the full benchmark stops at
the build. On Debian and Ubuntu:

```sh
sudo apt install git build-essential cmake libssl-dev python3-venv
git clone --recursive https://github.com/o6-automation/opcua-benchmarks.git
cd opcua-benchmarks
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

If you cloned without `--recursive`, run `git submodule update --init --recursive`
once. Run all later commands from the `opcua-benchmarks` folder with the
virtual environment active.

The benchmark builds every server SDK when it starts. To build them ahead and
see build errors before measuring starts, run:

```sh
python -m bench.build --node --dotnet --milo --gopcua --s2opc --async-opcua
```

Without flags, `python -m bench.build` builds only the open62541 programs; the
Python SDKs come from `requirements.txt`. Each flag adds one SDK:

| Flag | Builds |
| --- | --- |
| `--node` | Node.js and node-opcua |
| `--dotnet` | .NET and the OPC Foundation SDK |
| `--milo` | Eclipse Milo (x86_64 only) |
| `--gopcua` | gopcua (x86_64 only) |
| `--s2opc` | S2OPC (x86_64 only) |
| `--async-opcua` | async-opcua with a pinned Rust (x86_64 only) |

The build downloads each SDK's pinned toolchain or libraries into `deps/`, and
measuring uses only what is installed there. `--rebuild` builds everything from
scratch; `--verbose` shows the compiler output. Details per SDK:
[Node.js](common/node/README.md), [.NET](common/dotnet/README.md) and
[the other SDKs](common/SDK_SERVERS.md).

After you update the sources, for example with `git pull`, the benchmark
rebuilds what changed. Results measured with the old build cannot be mixed with
new ones, so start the benchmark without `--continue`.

## Check the setup

```sh
python first_run.py
```

This builds open62541, measures it briefly and serves the report at
http://127.0.0.1:8765; open that address in your browser. Stop it with Ctrl-C.
If the report shows read rates, the build and the measurement work on your
computer.

## Run the benchmark

```sh
python singlecore_server_bench.py
```

The command downloads and builds every server the first time, measures them and
draws the charts. Measuring takes a long time. Leave the computer idle
meanwhile, because other programs slow the servers down.

| Option | Effect |
| --- | --- |
| `--dry-run` | Show what will run, without building or measuring anything. |
| `--continue` | Continue a run you stopped with Ctrl-C. Everything measured before is kept. |
| `--plot` | Redraw the charts from saved results. |

For the multi-core benchmark, use `multicore_server_bench.py` in the same way.

## Results

Results go to the `results` folder, named after the benchmark and the date, for
example `results/bench-singlecore-server-yyyy-mm-dd.db`.

**Charts.** The charts are in a folder next to the results, for example
`results/bench-singlecore-server-yyyy-mm-dd.plots/`:

| File | Shows |
| --- | --- |
| `throughput_publication.png` | Requests per second for each server. Longer bars are faster; hatched bars are encrypted. |
| `subscriptions_10ms_publication.png` | Values changing 100 times per second. The top shows the largest load each server handled with at most 1% of updates missed; higher is better. |
| `subscriptions_100ms_publication.png` | The same with values changing 10 times per second. |

**Interactive report.** For all details, open the report in your browser:

```sh
python -m bench.show results/bench-singlecore-server-yyyy-mm-dd.db
```

The report is served at http://127.0.0.1:8765 until you press Ctrl-C. To show
each server's faster result of both benchmarks in its Summary tab, add the
multi-core results:

```sh
python -m bench.show results/bench-singlecore-server-yyyy-mm-dd.db \
    --multicore results/bench-multicore-server-yyyy-mm-dd.db
```

Results from the multi-core benchmark are marked "multicore".

## Problems

If a build fails, the benchmark stops and the terminal shows the error. If a
server fails during measuring, the benchmark continues; the charts show
"No result" for it and the report names the error. If you cannot solve it, open
an issue on GitHub and include that message.

## Add your own SDK

Adding a server SDK takes a small server program and one entry in a list. See
[Adding your OPC UA server SDK](docs/adding-an-sdk.md).

## Related topics

| Topic | What it covers |
| --- | --- |
| [Developer guide](README_DEV.md) | All benchmark suites, settings, tools, internals and tests |
| [Adding your OPC UA server SDK](docs/adding-an-sdk.md) | The server program and the SDK list entry |
| [Contributing](CONTRIBUTING.md) | Sign-off and license grant for contributions |

## License

Copyright (c) 2026 o6 Automation GmbH (Author: Daniel Opitz)

Licensed under the [GNU Affero General Public License, version 3 or later](LICENSE)
(`AGPL-3.0-or-later`). Third-party dependencies keep their own licenses.
