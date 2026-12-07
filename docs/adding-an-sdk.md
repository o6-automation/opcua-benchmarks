# Adding your OPC UA server SDK

The benchmarks measure every server with the same clients, so adding an SDK
means writing one small server program and adding one entry to a list. You do
not change any suite, runner or report.

## 1. Write the server program

Put it in `common/<name>/`, for example `common/my-sdk/`. Its build must
produce `common/<name>/build/server`. async-opcua is a complete example in Rust:
[main.rs](../common/async-opcua/src/main.rs) (about 250 lines) implements
throughput mode, and [counter.rs](../common/async-opcua/src/counter.rs)
implements counter mode.

The program has two modes.

### Throughput mode (default)

```text
server --port 4840 --security None|Basic256Sha256
       [--certificate cert.der --private-key key.der --trust-certificate client.der]
       [--array-sizes 1001,2001]
```

- Expose the same address space as the reference server
  [common/servers/open62541_server.c](../common/servers/open62541_server.c):
  100 scalar Int32 variables from `ns=1;i=1001`, and one Int32 array per
  `--array-sizes` entry from `ns=1;i=2001`. The constants are in
  [common/contract.h](../common/contract.h).
- With `--security Basic256Sha256`, use the given certificate and key, trust
  the given client certificate, and offer SignAndEncrypt.
- When the server accepts connections, print one line containing
  `benchmark server ready` to standard output.

### Counter mode (subscriptions)

```text
server --counter <port> <items> <sampling_ms> <client|server>
```

The server creates `<items>` variables, updates them at the sampling rate, and
reports its counts as JSON lines (`ready`, `armed`, `result`, `done`). The
[async-opcua counter](../common/async-opcua/src/counter.rs) shows every event,
and the [subscription suite](../subscription/README.md) explains the
measurement. Leave counter mode out if your SDK cannot do it, and list only the
other suites in its entry (see `suites` below).

### Optional: `--runtime-info`

`server --runtime-info` prints one JSON object with the SDK and runtime
versions, for example `{"sdk": "1.2.0", "rustc": "1.99.1"}`. The build stores
the whole object with the results, and the plots show the `sdk` value as the
version.

## 2. Add one entry to the SDK list

Open [common/sdks.py](../common/sdks.py) and add an entry to `SDKS`:

```python
Sdk(
    "my-sdk",
    "My SDK (Zig)",
    plot_color="#5B6B8C",
    report_colors=("#5b6b8c", "#9fb0d0"),
    source=ROOT / "common/my-sdk",
    build="my_build:build",
    runtime_info=True,
),
```

| Field | Meaning |
| --- | --- |
| `name` | Name on the command line and in results |
| `label` | Name in reports and plots |
| `plot_color`, `report_colors` | Colour in the published plots; in the HTML reports for light and dark themes |
| `source` | Folder of the server program |
| `build` | `"module:function"` that builds it, called with `verbose=` and `force=`, returning `True` on success. The function must write `build/server` and `build/provenance.json` (see below). |
| `fingerprint` | Optional `"module:function"` returning the hash that ties a build to its inputs (default: a hash of the files in `source` and of the SDK's entry in `common/sdk_toolchains.json`, if it has one) |
| `build_flag` | The `bench.build` flag that builds it (default: `--<name>`) |
| `suites` | Suites that may measure it (default: all four) |
| `in_presets` | Measured by the single-core server benchmark (default: yes) |
| `multithreaded` | The server runs on several threads; the multi-core server benchmark measures it (default: no) |
| `variant_of` | The SDK this entry serves differently, for example with more threads; the Summary tab shows the faster of the two in that SDK's row (default: none) |
| `runtime_info` | The server answers `--runtime-info` (default: no) |
| `managed_heap` | The runtime reserves far more address space than it uses, as the JVM and Go do. The server gets a heap limit instead of an address-space limit (default: no). |

A checkout that keeps its SDK outside this repository calls
`common.extensions.register_sdk(Sdk(...))` from its extension instead.

### The build function

The benchmarks run a server only if `build/provenance.json` matches the current
sources and the built files, so a run never uses a stale build. Put the build
function in a module that Python can import from the repository root, such as
`my_build.py`, and name it in `build="my_build:build"`. After building, write
the file like this:

```python
# my_build.py
import json

from common import sdk_workers


def build(verbose: bool, force: bool) -> bool:
    inputs = sdk_workers.input_fingerprint("my-sdk")
    ...  # compile into common/my-sdk/build/server
    manifest = {"inputs": inputs, "artifacts": sdk_workers.artifacts("my-sdk")}
    (sdk_workers.SDKS["my-sdk"].output / "provenance.json").write_text(json.dumps(manifest, indent=2))
    return True
```

`force=True` asks for a clean build and `verbose=True` for the build tool's
output. `inputs` must equal `sdk_workers.input_fingerprint(name)` and
`artifacts` must equal `sdk_workers.artifacts(name)`, both computed when the
run starts. Any
other keys you add (SDK version, compiler) are stored with the results. To also
pin a downloaded toolchain, add an entry for the SDK to
`common/sdk_toolchains.json`; the default fingerprint includes it.

## 3. Build and run

```sh
python -m bench.build --my-sdk                # the flag is --<name>
python singlecore_server_bench.py --dry-run   # check that my-sdk is listed
python singlecore_server_bench.py
python multicore_server_bench.py
```

The entry also makes the SDK selectable in every suite it supports, for
example `python -m bench.throughput config bench.db pair open62541:my-sdk`.
