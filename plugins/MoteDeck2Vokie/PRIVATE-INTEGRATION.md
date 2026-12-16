# ButtonPoint private plugin

This directory is based on MoteDeck2Vokie 0.2.1 (MoteDeck upstream `2d45d5c`). It keeps the Vokie 2.0 protocol-compatibility updates and listen-in mode. All published modes are resolved by stable IDs; a change in the display name does not change routing.
Unknown IDs safely fall back to ordinary input, and older sessions that only sent a name remain compatible.

This private copy does not read or write the official `MoteDeck` or `RemoteMic\RC003` paths. The ZIP on the official release page does not include the private isolation changes and cannot replace this plugin. This code update did not touch the user's Vokie installation.

Verification entry point: `node plugins/MoteDeck2Vokie/tests/private-worker.test.mjs`.
That check runs the real worker's functions with startup and networking disabled; it is not equivalent to real Vokie or audio acceptance.

The new configuration root is `%LOCALAPPDATA%\ClickPilot`. The plugin prefers that root and is compatible with the discovery file from the older private `%LOCALAPPDATA%\MoteDeckMouseControlPrivate\RC003`; it does not fall back to the official directory. Logs and session records are written to the new root. Application auto-update and rescue-install features have already been removed; the plugin is installed manually only.

## Manual ZIP and plugin identity

The private plugin's display name is `ButtonPoint2Vokie`. It uses an independent plugin ID and does not overwrite the official `MoteDeck2Vokie` install identity. The configuration-bridge protocol remains compatible with Vokie 2.0. Enable only the plugin you actually use, so that two plugins do not record at the same time.

Generate the ZIP and SHA-256 checksum file offline:

```sh
python plugins/MoteDeck2Vokie/package_private.py --output-dir /tmp/buttonpoint-plugin
```

This command only packs the listed local source. It does not go online, install anything, or trigger a program update. The ZIP root contains `vokie.plugin.json`, which the user must install manually in Vokie. Producing the package and passing static checks does not mean it has been accepted on a real Vokie Host.
