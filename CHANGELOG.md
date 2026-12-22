# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.3.2] - 2026-12-22

- Add a read-only stdio client for existing HTTPS gateways and improve MCP parameter descriptions.
- Verify dependency hashes in CI and Docker builds. Update Python dependencies and the Scorecard upload action.
- Protect cached Basic credentials with a per-process key and derive panel and OAuth policy keys separately at startup. Existing panel and OAuth sessions require a new login after upgrade.

## [1.3.1] - 2026-12-22

### Added

- Publish the versioned GHCR image to the official MCP Registry after a successful Docker release using GitHub Actions OIDC.

## [1.3.0] - 2026-12-22

### Added

- Windows hosts now support update scans, update history, reboot indicators and delegated Windows Update installation. An administrator must grant each installation scope on the target using [the setup script](https://github.com/bmericc/cockpit-mcp-gateway/blob/v1.3.0/windows/configure-windows-update.ps1). Requests run asynchronously and do not reboot the host.
- Windows service failure diagnostics distinguish stopped automatic services from services with recent errors. Package tools support registry inventory and exact WinGet IDs. Firewall changes are scoped to the local subnet on private and domain networks.
- Added Microsoft Defender status and scan actions, hardware and driver inventories, disk health, BitLocker protection, device errors, activation, installed software and Windows security checks.

### Changed

- Windows remote commands with `as_root` require an already elevated Windows token. Limited sessions receive an error. Write operations still require confirmation and are unavailable in read-only mode.

## [1.2.2] - 2026-12-17

### Changed

- Panel messages (success and error notices) are now kept in the session and shown once after the redirect instead of travelling in the URL (`?error=...`). They no longer end up in history or proxy logs, and a crafted link cannot show a forged notice.
- Adding a shared SSH key to servers now happens in a window on the SSH Keys page. When the window opens the gateway looks in each Linux server's `authorized_keys`, shows which servers have the key, and adds it to one server or to all that lack it.
- The page policy allows the panel to call its own address (`connect-src 'self'`) so the window can update in place.

### Fixed

- Servers that already had the shared key (for example added by hand) were listed as missing it, because the panel only remembered keys it had added itself. The key is now looked up on the server, whatever its comment or options are.
- Adding a key no longer appends it to a line when `authorized_keys` does not end with a newline, and no longer adds a second copy of a key that is already there with another comment.

## [1.2.1] - 2026-12-17

### Added

- On the SSH Keys page, each key lists the Linux servers that do not have it yet. Clicking a server adds the public key to that server's `~/.ssh/authorized_keys` over the existing Cockpit or SSH connection. Adding twice does not duplicate the line.

### Changed

- The Windows target is no longer described as experimental in the README.

## [1.2.0] - 2026-12-16

### Added

- Inspect the Cockpit component, version and service state on Linux and Windows with `cockpit_info`. The panel and `list_servers` show the last measurement. Testing a server refreshes it.
- Windows now supports `top_processes`, `read_logs`, `firewall_status` and `available_updates`. Updates use the local Windows Update catalog. Firewall profiles remain available if the account cannot read rules.

### Changed

- The operating system selector now lists Linux and Windows.

### Fixed

- Windows retries Cockpit directly after an outage without waiting for the ten-minute SSH fallback cache to expire.
- MCP reports connection failures, command timeouts and nonzero remote exit codes as errors. PowerShell progress messages no longer clutter command output.

## [1.1.0] - 2026-12-16

### Added

- Experimental [Cockpit for Windows](https://github.com/bmericc/cockpit-for-windows) support. Select Windows in the panel to inspect system resources, networking, services and fleet health, manage services and run PowerShell commands.
- Windows targets use direct Cockpit connections with the signed-in account's privileges. SSH fallback and privilege elevation are unavailable.

### Fixed

- Connection checks no longer run the Linux `true` command. Testing an existing Windows host can identify it via `whoami` and PowerShell and save the platform for subsequent calls.

## [1.0.4] - 2026-12-14

### Added

- Separate panel pages for registered servers, server configuration, shared SSH keys and audit logs, with pagination for long lists.
- Light and dark green themes with a saved theme preference, including the login and OAuth screens.
- Configurable `TIMEZONE` for new audit entries, server checks and SSH key creation timestamps; new timestamps include their UTC offset.

### Changed

- Refreshed the English and Turkish login screenshots and added panel previews.

## [1.0.3] - 2026-12-09

### Changed

- Updated cryptography from `50.0.2` to `51.0.0`, asyncssh from `2.24.1` to `2.24.2`, httpx from `0.28.1` to `0.29.0`, uvicorn from `0.54.0` to `0.55.0` and bcrypt from `5.0.0` to `5.1.0`.
- Updated the base `python:3.15-slim` Docker image.

## [1.0.2] - 2026-12-01

### Changed

- Updated FastAPI from `0.162.0` to `0.165.0` and Pydantic from `2.14.2` to `2.14.4`.
- Updated OpenSSF Scorecard Action to `2.6.0` and the CodeQL SARIF uploader to `4.39.5`.

## [1.0.1] - 2026-11-18

### Added

- Docker installation guide and panel feature guide with screenshots, in English and Turkish (`docs/docker-install.md`, `docs/features.md`).
- `SECURITY.md`, `CONTRIBUTING.md` and this changelog.
- Docker images get a `{{major}}` tag (`1`) next to `1.0.0` and `1.0`.
- A GitHub release page is created for every version tag, with the notes taken from this changelog (`.github/workflows/release.yml`).

### Changed

- `latest` now moves only when a version tag is pushed; builds of `main` get only a `sha-<commit>` tag.
- Docker Hub publishing is skipped when the `DOCKERHUB_TOKEN` secret is missing; the Docker Hub user comes from the `DOCKERHUB_USERNAME` variable (repository owner by default).
- Image builds use the GitHub Actions cache.
- Cover and diagram images no longer show Claude.
- The gateway runs on the `mcp` 2.x Python SDK and the `python:3.15-slim` base image; other dependencies are updated too. Tool argument validation, tool errors and the user and IP in the audit log for SSE connections work as before.

## [1.0.0] - 2026-11-01

First versioned release.

### Added

- MCP gateway that manages Linux servers through Cockpit, with an SSH tunnel to Cockpit and plain SSH as fallbacks.
- Login with a Cockpit account plus a gateway password (`MCP_API_KEY`); OAuth 2.1 with PKCE and dynamic client registration, and HTTP Basic.
- Streamable HTTP transport at `/mcp`; HTTP+SSE stays at `/sse`.
- Read tools (`fleet_health`, `server_info`, `resource_usage`, `service_status`, `read_logs`, `firewall_status`, `available_updates` and more) and changing tools behind `confirm: true` (`service_action`, `install_updates`, `package_install`, `package_remove`, `firewall_rule`, `reboot_server`, `run_remote_command`); `MCP_READ_ONLY` disables the changing ones.
- Debian/Ubuntu (`apt`, `ufw`, AppArmor) and Fedora/RHEL (`dnf`, `firewalld`, SELinux) support.
- Web panel: servers with connection check, shared SSH keys, gateway public IP, connection proxy per server or `OUTBOUND_PROXY`.
- Audit log of MCP calls, connections and panel actions (`data/audit.log`, `/logs`).
- English interface with Turkish chosen from `Accept-Language`.
- Docker images for `linux/amd64`, `linux/arm64` and `linux/arm/v7` on GHCR and Docker Hub.

[Unreleased]: https://github.com/bmericc/cockpit-mcp-gateway/compare/v1.3.2...HEAD
[1.3.2]: https://github.com/bmericc/cockpit-mcp-gateway/compare/v1.3.1...v1.3.2
[1.3.1]: https://github.com/bmericc/cockpit-mcp-gateway/compare/v1.3.0...v1.3.1
[1.3.0]: https://github.com/bmericc/cockpit-mcp-gateway/compare/v1.2.2...v1.3.0
[1.2.2]: https://github.com/bmericc/cockpit-mcp-gateway/compare/v1.2.1...v1.2.2
[1.2.1]: https://github.com/bmericc/cockpit-mcp-gateway/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/bmericc/cockpit-mcp-gateway/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/bmericc/cockpit-mcp-gateway/compare/v1.0.4...v1.1.0
[1.0.4]: https://github.com/bmericc/cockpit-mcp-gateway/compare/v1.0.3...v1.0.4
[1.0.3]: https://github.com/bmericc/cockpit-mcp-gateway/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/bmericc/cockpit-mcp-gateway/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/bmericc/cockpit-mcp-gateway/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/bmericc/cockpit-mcp-gateway/releases/tag/v1.0.0
