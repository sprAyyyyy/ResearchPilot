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
