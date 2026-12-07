# Day 7M-3B parser candidate readiness

Production PDF admission remains blocked. This candidate was exercised with
generated fictional PDFs and disposable probes on local x86-64 Ubuntu WSL2
on ext4. Scientific validation was not executed.

## Trust boundary and launch

The application, approval and read-only system runtime are trusted. A
nominated PDF and all parser results are untrusted. In the academic graph the
existing abstract-first gap step checks paper identity, rights and import
budget before reading input. The host opens each directory component relative
to a directory descriptor, rejects symlinks, reads the nominated PDF once,
and checks those exact bytes against the approved SHA-256. A size-bounded
versioned stdin frame carries the same buffer and the remaining deadline. The
worker receives neither the PDF pathname nor the evidence store, model cache,
evaluation materials, private journals or provider configuration.

The single backend uses a transient user-systemd service and util-linux
`unshare`. The service starts with a scrubbed environment and only protocol
pipes. It verifies the cgroup settings, then enters fresh user, mount, PID,
IPC and network namespaces. It checks namespace identities, UID/GID maps,
mount propagation, PID 1 and the network interface list. The trusted bootstrap
creates a read-only chroot, mounts only the fixed Poppler executables,
`prlimit`, their resolved system libraries and installed Poppler character maps,
and provides a bounded temporary mount. It verifies the root, working
directory, mounts and descriptors. Before reading any PDF it drops and checks
all capability sets, disables dumping, verifies no-new-privileges and installs
a libseccomp filter to block namespace changes, io_uring and socket families
outside namespace-scoped Unix, IPv4 and IPv6.

The worker reuses the existing Poppler version, encryption, page-count and text
extraction logic. The host bounds and decodes UTF-8 JSON, checks its version,
input identity, count, ordered page IDs and normalized text, and derives the
text hash itself. It requires successful termination and verified unit cleanup
before accepting the result. A conforming worker response can still contain
incorrect text, so the input hash establishes byte identity and the host hash
binds the returned text. The known-page comparison is a separate extraction
check. The existing Manifest v3 store derives page and excerpt identities
and retains the citation offset and ledger verification rules.

## Limits and reclamation

| Boundary | Enforcement |
|---|---|
| Input, pages and text | 10 MiB, 30 physical pages, 100,000 Unicode code points |
| Native parser | Existing `prlimit` file-output and core limits, and 512 MiB address space. The service also applies the address-space and core limits. |
| Worker-wide RAM and swap | cgroup v2 `memory.max=536870912`, `memory.swap.max=0`, `memory.oom.group=1` |
| Worker-wide CPU | `cpu.max=100000 100000` with zero configured burst. The 100 ms periods meter a shared single-CPU quota, and the wall deadline bounds total execution time. |
| Worker-wide processes | `pids.max=8`, including the launcher within the service |
| Files and wire | Read-only root on 1 MiB tmpfs. Writable `/tmp` is 16 MiB with 256 inodes and no execution or devices. Host result cap is 604,096 bytes and diagnostic cap is 8,192 bytes. |
| Wall time | One absolute deadline capped at 30 seconds and at graph time remaining. The final three seconds are reserved for termination and verification. A manager runtime cap and an absolute launch watchdog enforce bounded execution independently of Python awaits. |
| Agent budget | Two import attempts per academic run, including rejected imports, through the existing graph accounting. |

The PID namespace kernel reaps descendants when its init exits. The host also
controls the entire transient unit with `KillMode=control-group`, a one-second
stop timeout, and final kill. Cleanup runs in a shielded task through caller
cancellation. The host checks the unit is inactive with no cgroup or runtime
directory before accepting output. If it cannot confirm cleanup, the academic
graph raises an integrity error and publication is blocked.

Direct cgroup management from the shell was ruled out by its read-only mount.
The user manager could provision and verify bounded transient units through
the local user bus. Process-group timeout alone leaves a `setsid()` child
outside its target. Network isolation alone leaves host files, pathname Unix
sockets and any inherited connected descriptors in scope. PID and mount
namespaces, descriptor hygiene and cgroup controls address those boundaries.
Per-process address-space and UID-wide process limits cannot establish an
aggregate memory or task budget for one parser worker.

## Combined isolation results

All 28 explicit cases ran on the candidate launch path. The test-only probe
loads before the root is sealed and executes its harmless behavior after the
same confinement checks and resource setup.

| ID | Result | Observed evidence |
|---|---|---|
| C01 | PASS | Exact known pages matched local Poppler. Replacing the host pathname after the read still yielded the approved original bytes. |
| C02 | PASS | The disposable host sentinel was unavailable. |
| C03 | PASS | Executable and Poppler library mounts were read-only and rejected write opens. |
| C04 | PASS | Scratch allocation over 16 MiB returned `ENOSPC`. The host capped wire output. |
| C05 | PASS | The injected synthetic secret was absent. |
| C06 | PASS | The marked inheritable file descriptor was absent. |
| C07 | PASS | The marked inheritable connected socket descriptor was absent. |
| C08 | PASS | The disposable host pathname Unix socket was unavailable. |
| C09 | PASS | A connection to the disposable host abstract Unix socket failed. |
| C10 | PASS | IPv4 and IPv6 routing lookups to documentation addresses failed. The probe sent no packets. |
| C11 | PASS | A two-process memory workload exceeded the shared cap and the unit exited before the watchdog. Concurrent CPU burners registered cgroup throttling. |
| C12 | PASS | Fork returned `EAGAIN` at the eight-task unit limit. |
| C13 | PASS | Truncated and invalid fields, ordering, hashes, encodings and lengths were rejected. The truncation unit's detached child was reclaimed. |
| C14 | PASS | The host stopped an oversized reply and reclaimed the detached child. |
| C15 | PASS | An unsuccessful worker's partial reply was discarded and its detached child was reclaimed. |
| C16 | PASS | Timeout reclaimed a live `setsid()` descendant within the five-second test deadline. |
| C17 | PASS | Repeated cancellation reclaimed the live detached descendant before cancellation returned. |
| C18 | PASS | Normal return and forced launcher exit both reclaimed live detached descendants. |
| C19 | PASS | An unavailable manager stopped launch, and a mismatched kernel task limit refused the PDF. |
| C20 | PASS | A malformed replacement PDF left the previously accepted evidence revision unchanged. |

The lifecycle checks observed four live tasks after the descendant called
`setsid()`. On return the private cgroup had no processes or had been removed,
and the runtime directory was gone.

## Reproduction and remaining gates

Use the locked full profile and invoke
`pytest -q tests/pdf_worker_isolation_checks.py` explicitly. These cases need
a functioning local user systemd manager, its control bus, cgroup v2 with
memory, swap, CPU and pids controllers, unprivileged user/mount/PID/IPC/network
namespaces, and the installed system Python 3.12, util-linux, Poppler, coreutils
and libseccomp. The verified versions were Linux
`6.18.58.1-microsoft-standard-WSL2`, systemd `255.4-1ubuntu8.19`,
util-linux `2.39.3-9ubuntu6.7`, Poppler `24.02.0-1ubuntu9.11` and
libseccomp `2.5.5-1ubuntu3.1`. The standard CI profile remains host-portable
and the original XML gate is unchanged. The explicit suite fails if required
host capabilities are missing.

Run the six controlled fixture arms with `RESEARCHPILOT_TEST_ISOLATED_PDF=1`
to select the candidate through the existing graph and stdio model fixtures.
This variable is read by the test harness. The operator CLI retains its
pre-admission blocker.

Independent review should inspect the bootstrap, fixed runtime sources,
namespace and seccomp policy, manager control and deadline failure behavior,
fresh cgroup measurements, protocol validation, and the exact deployment
image. Owner authorization, lawful document and excerpt rights, the exact
production epoch and generation approval, and the separate scientific
protocol remain required before a real run.

## Day 7M-3D lifecycle and target-host acceptance

The independent finding reproduced on checkpoint B with an event-gated
spawn. The caller received `worker_cleanup_unverified` while creation was
pending. After the test released the spawn, it completed and the manager
observations contained only `show`. The probe simulated creation and did
not observe a real process escape.

### Ownership and acquisition

Acquisition and parsing share one per-user admission lease. Each operation
gets its own unique transient unit and takes an exclusive OS file lock.
Before spawning, it writes and syncs the unit identity and kernel boot ID
under the user's private application state directory
`~/.local/state/researchpilot-pdf`. The record contains no input or document
path. Deployment must preserve this state directory on trusted local ext4.
The lock also applies between different application processes.

An operation proceeds from recorded dispatch to pending launcher creation
and then manager acknowledgment. An observed loaded unit with the unique
name acknowledges the submission. A successful `systemd-run --wait` exit
also establishes completion. An inactive or missing unit during pending
creation does not authorize clearance. Failed units remain observable until
the owner verifies their empty cgroup and job state and resets their
failure state. The owner verifies no manager job, cgroup or runtime
directory remains and reaps the launcher before removing its record.

One strongly owned reclamation task keeps the lease when the ordinary
deadline expires during spawn. The caller receives a containment error and
the graph blocks publication. The task resumes cleanup if the launcher
later resolves. Successful reconciliation clears admission for a fresh
identity. If the manager stays inaccessible, cleanup cannot be proven, or
application shutdown interrupts the owner, the record persists. A same-boot
restart fails closed. Day 7M-3F also blocks admission on a different boot
UUID when an unresolved record remains. Safe reconciliation requires
independent evidence of disposition. The application provides no
automatic cross-boot clearing or operator override.

The trusted acquisition service reads the nominated path once, hashes
those bytes and returns a bounded word of status plus the approved buffer.
The path is sent only over its own pipe. The parser receives the buffer
without the host path. The acquisition unit is limited to 64 MiB aggregate
memory and address space, zero swap, one task and 32 descriptors. It never
runs concurrently with a parser or another acquisition. The acquisition
request is capped at 32 KiB and its result at the input limit plus 33 bytes.
The host can hold two acquisition buffers during bounded conversion, in
addition to fixed-size pipe buffering. The host rehashes the returned bytes
and passes that same buffer to the parser. Acquisition, host verification,
parser and ordinary cleanup use the same absolute deadline. The trusted
input helper also sets an absolute watchdog and the manager applies its own
runtime maximum. A disposable unit verified `Result=timeout` with no host
stop before expiry. An operation stuck in uninterruptible kernel I/O can
outlive a kill request and therefore keeps admission in the unresolved
state. Tiny ownership metadata writes are synchronous on the trusted
local state filesystem.

### Mandatory acceptance command

On the target host, use the existing locked full environment, a clean
checkout, a working user manager and an offline network namespace.

```bash
unshare --map-current-user --net --keep-caps sh -ec '
  ip link set lo up
  exec .venv/bin/python eval/accept_pdf_worker.py --run-id deployment-fixture-01 \
    --expected-revision "$1" --expected-policy "$2"
' sh "$APPROVED_REVISION" "$APPROVED_POLICY"
```

Pass `--uv /absolute/path/to/uv` if the existing executable is outside
`PATH`. The command checks the existing locked environment without
installing packages. It emits sanitized JSON and exits nonzero unless all
required stages pass. It verifies sorted pytest node inventories from both
collection and JUnit results, as well as failures and skips. The current
inventories are 587 full, 30 explicit isolation, 18 generic lifecycle
faults, 43 targeted review cases and eight controlled comparison cases. The comparison contains
three matched pairs and the rejection, stale evidence and containment
scenarios. The original hosted CI XML gate and frozen synthetic replay run
as separate required stages. Intentional test inventory changes require
updating the fingerprints after comparing the previous and new test IDs.

The 524 original standard IDs and 28 original explicit isolation IDs were
retained. The additions are 18 generic tests in
`tests/test_pdf_worker_lifecycle.py`, the `input_failed` and `cleanup_failed`
graph cases, and two explicit target-host probes for the acquisition
watchdog and manager runtime backstop. The isolated candidate retains the
existing resource policy and Manifest v3 evidence rules.

The acceptance report is engineering evidence. Production activation
remains blocked. Independent re-review should focus on launch
acknowledgment, control-bus failures and same-boot recovery, the duration
and persistence of the ownership lease, and the acquisition process
boundary on the exact target host.


## Day 7M-3F targeted review fixes

The baseline admitted a synthetic unresolved record containing 36 hyphens
as its boot identity. A failed manager stop followed by a transient inactive
snapshot returned before the launcher exited. The acceptance gate also
passed a substituted revision with a self-consistent replay and a mocked
768 MiB parser memory limit. These probes used synthetic state and manager
responses.

Current and stored boot IDs must be canonical, non-nil UUIDs. The private
state directory remains a trust assumption. The reader bounds ownership
records before decoding, and invalid records remain in place. The worker
checks ownership before dispatching even the manager preflight. Matching
or differing UUIDs cannot authorize a new owner while a record remains.

Early stop only assists termination. The manager must first acknowledge the
unique start, or the launcher must report successful wait completion. After
the launcher is reaped, the owner performs a final stop and verifies fresh
manager state, outstanding jobs, removal of the known cgroup and the runtime directory.
An unavailable or ambiguous response leaves the record in place. The
existing deadlines and bounded reclamation remain in force.

Set `APPROVED_REVISION` to a separately supplied full lowercase commit SHA
and `APPROVED_POLICY` to a separately supplied regular JSON policy file.
The expected file has these exact fields and types for this policy:

```json
{
  "parser_memory": 536870912,
  "parser_address_space": 536870912,
  "parser_swap": 0,
  "parser_tasks": 8,
  "parser_cpu_quota": "100000/100000",
  "parser_cpu_burst": 0,
  "parser_oom_group": 1,
  "scratch": 16777216,
  "max_result": 604096,
  "acquisition_memory": 67108864,
  "acquisition_address_space": 67108864,
  "acquisition_swap": 0,
  "acquisition_tasks": 1,
  "acquisition_cpu_quota": "100000/100000",
  "acquisition_descriptors": 32,
  "max_input": 10485760,
  "pages": 30,
  "characters": 100000,
  "seconds": 30,
  "max_import_attempts": 2,
  "acquisition_parser_overlap": false
}
```

The gate records the SHA-256 of the exact supplied bytes, compares launch
configuration with the file, compares kernel observations from the required
real-unit probes, and checks the clean revision at both ends. Use a fresh
run ID. Operator selection of the expected inputs is a trust assumption.
Acceptance carries no production authority. Intermittent failure remains
unexplained.
