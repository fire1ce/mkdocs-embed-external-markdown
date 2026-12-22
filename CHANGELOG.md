# Changelog

## 3.1.0 — unreleased

- Retain the existing `external-markdown` entry point and
  `external_markdown(url, section)` syntax without evaluating unrelated page
  content as Jinja.
- Bound HTTPS sources by host, DNS, redirects, time, response size and content
  type; scope `GH_TOKEN` to explicitly configured GitHub hosts.
- Localize relative remote images into content-addressed generated assets,
  including private GitHub source images, closing issue 19 without exposing a
  token in the browser.
- Add deterministic cache/offline lock support and a sanitized build receipt
  containing native package provenance plus an optional Git Z tuple.
- Modernize Python packaging, verification and publication workflows.
- Add explicit security-reporting, community-support and sponsorship
  boundaries without changing the MIT licence.

Earlier release notes remain in [README.md](README.md).
