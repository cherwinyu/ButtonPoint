# ButtonPoint collaboration

Start with [Contributing](CONTRIBUTING.md), the [documentation index](docs/README.md) and the [build and test guide](docs/development/public-build.md). Use the [pull request template](.github/PULL_REQUEST_TEMPLATE.md) for reviews.

- Check Git status and worktree before editing. Preserve pre-existing changes and scope each commit to its task.
- Keep ButtonPoint isolated from official MoteDeck applications, configuration and device services. Follow the [runtime guide](docs/guides/private-mouse-control.md).
- Get task authorization before accessing real user configuration or logs, changing system or device state, handling signing or published artifacts, building distributable artifacts, committing, pushing or releasing. Keep secrets out of Git.
- Increment the Windows patch version for each ordinary change batch as described in [Contributing](CONTRIBUTING.md#versioning). Source snapshots do not by themselves authorize a release.
- Run focused checks, report their results and identify outstanding hardware or UI checks. Review compatibility before importing upstream patches. The user decides major product and cross-system trade-offs.
- Read the [app switching decision](apps/windows/rc003/docs/decisions/no-screen-icon-for-app-switching.md) before changing Windows app switching.
- For WeType voice input with a Bluetooth headset in WeCom, capture the evidence described in the [meeting audio guide](docs/guides/wetype-wecom-audio-troubleshooting.md).
