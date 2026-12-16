# Changelog

## 0.2.0 — 2026-12-16 (unreleased)

- Validate HTTPS API URL overrides and send each confirmed PATCH once. Only GET reads retry on HTTP 429, 5xx, timeouts and network errors.
- Mark call and availability overwrites as destructive, idempotent writes. Preserve existing confirmation inputs.
- Describe paged calls and capped lookups separately. Validate identifiers used in request paths.
- Omit service payloads, URLs and credentials from tool errors.
- Add display titles, explicit safety hints, three workflow prompts and four discovery and guidance resources.
- Add offline discovery, error and stdio contract checks, registry metadata and client setup examples.

## 0.1.0

- Initial PATLive tools with stdio and Streamable HTTP support.
