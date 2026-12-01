# API changelog

The format follows [Keep a Changelog](https://keepachangelog.com). The version is `info.version` in
[`openapi-v1.json`](openapi-v1.json). Compatible changes raise the minor version; breaking changes need `/v2/`
(see [README](README.md#versioning-and-deprecation)).

## 1.0.1 – 2026-12-01

### Fixed
- `If-Match` now uses the strong comparison required by RFC 9110: a weak tag (`W/"…"`) gets 412 instead of
  authorising the write. `If-None-Match` still accepts weak tags.

## 1.0.0 – 2026-12-01

### Added
- `GET /v1/summary`, `/v1/products`, `/v1/months`, `/v1/sources`, `/v1/sales`, `/v1/sales/{marketplace}/{external_id}`.
- `PUT` / `DELETE /v1/sales/{marketplace}/{external_id}/exclusion` with `If-Match` (412 / 428).
- ETag on every GET, `If-None-Match` → 304; errors as `application/problem+json`.

### Deprecated
- `GET /v1/totals`: renamed to `/v1/summary` (same data). It sends `Deprecation`, `Sunset` (2027-06-01) and
  `Link` headers and will be removed in v2.
