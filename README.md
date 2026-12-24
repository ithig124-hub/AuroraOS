# AuroraOS ODYSSEY

Home server OS for the Raspberry Pi 5 and similar boards. Source and prebuilt frontend ship inside the release ZIP asset attached to each GitHub Release in this repository.

## Wireless updates

Aurora's Settings -> Update Centre reads the latest published release from this repository's Releases page (`releases/latest`), downloads the `ODYSSEY-AuroraOS-<version>.zip` asset, verifies its `VERSION`, snapshots the installed version and restarts itself. If the new version does not answer, Aurora rolls back by itself.

The repository and its release assets are public, so a Pi running Aurora needs no GitHub token. An optional token can be saved in Update Centre for private forks.

## Releases

- **v1.0.1** (current): fixes the Chronicle page crash, fixes wireless update checks and the service restart, adds Google Drive sign-in and uploads into the `CHILLDRIVE` folder.
- **v1.0.0**: first ODYSSEY release (Chronicle auto-connect, status bar, ODYSSEY Dark theme).
