# Security Policy

## Supported versions

Only the latest release on `main` receives security fixes during the 0.x series.

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's *Report a vulnerability* button (Security → Advisories) on this repository. Include affected version, impact, and reproduction steps. Expect an acknowledgement within 7 days.

## Security model

- Raster Studio is offline-first. The desktop app makes no network connections.
- Untrusted inputs are image files and `.raster` projects. Mitigations in place:
  - Image decoding is limited to an explicit pixel budget (`RASTER_STUDIO_MAX_PIXELS`, default 400 MP) to stop decompression bombs.
  - `.raster` archives are read only through names listed in `project.json`; absolute paths and `..` components are rejected; source checksums are verified.
  - Projects never execute code and never write outside the chosen save path.
- Planned integration surfaces (CLI, MCP server, local HTTP API) will bind to localhost by default, require explicit opt-in for network exposure, validate every request, and confine file access to user-approved paths. They will be reviewed before release.
