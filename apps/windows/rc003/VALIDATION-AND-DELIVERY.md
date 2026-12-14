# RC003 Windows verification rules

This page maintains verification depth, hardware requirements, result reuse, and hosted CI. For task grading and audits, see
Harness workflow. When artifacts are involved, choose a delivery level using
[RC003 builds and releases](../../../docs/development/packaging-and-release.md).
For private configuration and device isolation, see the [private runtime instructions](../../../docs/guides/private-mouse-control.md).

## Verification depth

### 1. Targeted check

Applies to local, reversible changes with a clear consumer. Check only this function or file, its direct call sites, similar
boundaries, and at least one success case and one failure case. A single-document change only needs a review of content, references, status, and formatting.

### 2. Affected-scope check

Applies to changes in a shared component, changes with multiple real consumers, or changes that cross one module boundary. Cover confirmed consumers,
critical states, compatibility paths, and failure recovery. Do not automatically expand to unrelated modules or the full test suite.

### 3. Full check

Perform a full check only when one of the following is true:

- A targeted or affected-scope check cannot prove that the change did not break other real consumers;
- The user explicitly requested a "full self-check" or "full test suite";
- The work has clearly entered a formal candidate or formal release;
- The change modified a public contract that the full test suite, a public boundary, or a candidate build itself depends on, and no equivalent narrower verification exists.

Before you actively widen the work into a full check, first state in one plain sentence what evidence the targeted check is missing. Do not run a full check automatically just because the task is
L3, because a commit is being prepared, because a full-test entry point already exists, or because a full gate was run in the past.

When performing a full audit and fix, the order of comprehensive coverage, read-only inspection, unified classification, and centralized fixes follows the
Full audit procedure. During the inspection phase, do not mechanically pre-run the full test suite; during the fix phase, run only targeted or
affected-scope checks; after all authorized fixes are stable and frozen, run the full check required by this task once against the final code state. If the same final state already has a successful result with sufficient scope, reuse it directly.

### 4. Basic usage flows first

- When a task involves a runnable program, user-visible interaction, a local test package, a formal candidate, or a formal release, list a small number of the most critical complete usage flows from this goal before starting verification. Do not fix that number in advance. For each flow, at least write down the starting state, the user's
  actual actions, the result they should see, and whether the user can understand and recover from a failure.
- Before running time-consuming full tests, repeated builds, or packaging checks, first walk through existing entry points that already represent real use.
  Typical RC003 basic flows are selected per task, including starting with ordinary privileges, recognizing the current version, starting a second instance, switching from an older version
  to a new portable or installed build, in-UI on-demand authorization, and the primary button or voice flow touched by this change; do not
  mechanically require every flow every time.
- When a basic flow depends on a new artifact, list the flow and the pass/fail criteria before building; after the artifact is produced, first run the check against the actual EXE,
  portable directory, or installer, and only then do wrap-up work such as the ZIP, per-file hashes, and the release manifest. If a source entry point, simulated events, or
  unit tests cannot prove installation, startup, upgrade, single-instance behavior, privilege switching, or version recognition, those must be verified separately on the actual artifact.
- If a basic flow fails, if the user cannot tell whether an action succeeded, or if the currently open program, version, and privilege state cannot be identified,
  stop expanding automated tests and packaging checks; locate the issue, fix it, or report it accurately first. No number of passing full-test items
  can turn this outcome into "basically usable," "candidate passed," or "ready to release."
- Pure documentation, internal refactors with no user entry point, and local low-level changes that do not produce an artifact do not mechanically follow this section; still perform a targeted or affected-scope check based on this change's impact. Flows that can only be completed with a real RC003, an input method, an audio endpoint, or another machine must be recorded as pending manual tests and must not be replaced by automated tests.

### 5. Fix the runtime environment before checks

Before starting tests, fix the working directory, interpreter, virtual environment,
`PYTHONPATH`, and Chinese encoding according to the project README or an entry point already in the current worktree; reuse that setup for the rest of the same task, and do not temporarily switch among multiple command sets after a failure. When a project entry point is already
clear, do not recursively scan the entire disk looking for Python, a virtual environment, or a dependency directory.

When a command fails because of a path, a module import, or encoding, first correct the runtime environment and rerun the original check; this kind of failure is not a product
defect, and it is not a reason to widen the test scope. Only failures that remain after the environment is fixed enter code or test-contract investigation.

## GitHub-hosted CI trigger points

To conserve hosted CI quota, run hosted CI only at key points that need extra platform verification. Ordinary pushes, ordinary PRs, and version
tags do not trigger hosted Windows or Linux CI. Use the final commit to be verified and the affected platforms as the basis.

- **Windows** is run once when an important Windows version or a formal candidate is frozen. It may also be run when a batch is being closed out, if the patch affects HID, Win32 input,
  a driver dependency, or the Windows build chain, and local targeted checks do not provide enough coverage.
- **Linux** is run when preparing a Linux delivery, or when Linux adaptation, shared runtime logic, dependency, or wheel-packaging changes truly need
  verification in a Linux environment. Pure Windows changes and small documentation edits are skipped by default.
- Reuse a successful result that already covers this scope for the same commit. Run the two platforms separately only when both need hosted verification.

Manually select the branch to verify in the corresponding workflow, or push the commit to be verified to a dedicated branch. Every push to a dedicated branch
triggers the corresponding workflow; use those branches only at the points above. A new run of each workflow on the same branch cancels the previous run.
Record the verified commit and the run link.

- [Windows CI](../../../.github/workflows/windows-rc003-ci.yml) runs on push, pull requests, and manual dispatch.
- [Linux CI](../../../.github/workflows/linux-compatibility.yml) runs on push, pull requests, and manual dispatch.

## Result reuse and invalidation

The same state is determined jointly by source and test content, locked dependencies, build scripts, fixed assets, and the actual artifact. When the same
state already has a successful result, reuse it directly and record the original command, time, and source; do not rerun the same gate "just to confirm
one last time."

The following situations invalidate the corresponding result:

- The source, related tests, dependency lock, build configuration, fixed assets, or artifact contents changed;
- After a failure, the content that would affect that check was changed in order to fix the problem;
- A change in the runtime environment is itself what this round is verifying;
- The original result is missing an exit code, a source state, or other key evidence sufficient to judge success.

A pure documentation change usually only needs the documentation to be rechecked; run the corresponding boundary check only when that document is part of this public boundary or packaging scope. Unless the document will be packed into the artifact or will change a build input, it does not invalidate unit-test or frozen-program
results. When only packaging files change, do not rerun source tests that are unrelated to packaging.

## Checkpoints and verification records

"Checkpoint / pending live test" means the source is in a stable state that can be independently rolled back, but real devices, host software, or human
judgment are still unfinished. It may have had only a targeted check, or it may already have a full check; the artifact delivery level is determined separately.

- `TESTING.md` records reusable test plans, actual results, and the manual queue. Record commands, the source commit, and
  the runtime environment, and mark static checks, unit tests, simulation, actual program runs, hardware, audio, input-method, and host results separately.
- `MAINTENANCE.md` records important maintenance batches, historical facts, and sources. Update formal conclusions after the code or artifact is stable.
- Failed checks should be fixed or reported accurately. Independent review batches and rulings follow the subagent and review rules.
  Pending manual tests for ordinary source tasks are recorded separately; candidates and releases are judged against the corresponding delivery gates.
