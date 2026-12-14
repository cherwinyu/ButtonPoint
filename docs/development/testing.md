# Testing and acceptance

1. Find entry points and corresponding tests through the [feature modules](modules/README.md). For Windows test environments and commands, see [contributing](../../CONTRIBUTING.md#local-development); for Linux, see the [platform guide](../../apps/windows/rc003/LINUX.md#verification-and-release-gates).
2. Select scope under the [Windows validation rules](../../apps/windows/rc003/VALIDATION-AND-DELIVERY.md). Record the commit, runtime entry point, environment, actual commands, and exit results. Distinguish static checks, unit tests, application execution, physical hardware, and host verification.
3. For physical-device testing, record the device, host version, and observable results per feature. For buttons, cover both activation and release. For voice, confirm the hotkey, audio, termination, and text insertion separately. For installation or upgrade investigations, record the package source and isolation paths.
4. Use the [RC003 acceptance ledger](../../apps/windows/rc003/TESTING.md) to locate previous evidence, then confirm whether it remains applicable to the current commit.

For documentation-only changes, check source/documentation consistency, repository-relative links, section anchors, images, and build references. Device behavior requires evidence from its corresponding runtime records.
