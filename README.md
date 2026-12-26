# MkDocs Embed External Markdown and Sources Plugin

[![PyPI - Downloads][pypi-image]][pypi-url]
[![contributions welcome][contributions-image]][contributions-url]
[![MIT license][license-image]][license-url]

[pypi-image]: https://img.shields.io/pypi/dm/mkdocs-embed-external-markdown
[pypi-url]: https://pypi.org/project/mkdocs-embed-external-markdown/
[contributions-image]: https://img.shields.io/badge/contributions-welcome-brightgreen.svg?style=flat
[contributions-url]: https://github.com/fire1ce/mkdocs-embed-external-markdown
[license-image]: https://img.shields.io/badge/License-MIT-blue.svg
[license-url]: https://mit-license.org/

## About

MkDocs Embed External Markdown injects a **section** or **full Markdown** content from a bounded URL.
It can also embed explicitly typed JSON, TOML, YAML and plain-text configuration sources as safe fenced
source blocks. The established package name and Markdown language remain compatible.

## Installation

Install the package with pip:

```shell
pip install mkdocs-embed-external-markdown
```

### Installation for development

To run the tests, first install the package and its test dependencies with pip:

```shell
pip install .[test]
```

You can now run the tests in `tests/` with `pytest`:

```shell
python -m pytest tests/
```

## Configuration

Enable the plugin in your `mkdocs.yml` file:

```yaml
plugins:
  - external-markdown:
      allowed_hosts:
        - raw.githubusercontent.com
      timeout_seconds: 10
      max_bytes: 1048576
      failure: error
      localize_images: true
```

`external-source` is an alias for the same plugin owner. Configure only one of
the two entry points in a site:

```yaml
plugins:
  - external-source:
      allowed_hosts:
        - raw.githubusercontent.com
      failure: error
```

## Compatibility with GitHub private repositories

If `GH_TOKEN` is set, it is sent only to hosts listed in `token_hosts` (GitHub
API, GitHub and GitHub Raw by default). Relative images from an authenticated
Markdown source are fetched during the build and written as content-addressed
generated assets, so the browser never receives the token. This closes
[issue 19](https://github.com/fire1ce/mkdocs-embed-external-markdown/issues/19).

## Reproducible sources and Z tuples

The plugin can cache exact source bytes and require an
`external-markdown.lock.json` file in offline builds. Every build writes a
sanitized `external-markdown-receipt.json` containing source and transformed
output hashes. Optional `repository`, `revision`, `observed_z` and
`artifact_sha256` configuration fields form a Git Z tuple:

Set `cache_dir`, `lock_file` and `update_lock: true` in an attended network
build to create the lock. Set `offline: true` in reproducible builds to refuse
network access and accept only byte-equal cached sources.

```text
(repository, Z, commit) + artifact SHA-256 + package tree root
```

The native package version remains the compatibility coordinate. The Z tuple
is provenance and never substitutes for SemVer.

## Usage

- Section defined by **"##/###/####..."** header (h2/h3/h4...)
- **"#"** header (h1) will be **removed** from source content so you can use use your own header
- **"##/###/####..."** header (h2/h3/h4...) will be **removed** from source **section** content so you can use use your own header
- Supports multiple **sections** from any source

`external_markdown` accepts a required **URL** and an optional **section name**.

```markdown
{{ external_markdown('url', '## section name') }}
```

`external_source` accepts a required **URL**, a required source **format**, and
an optional Markdown section. The format is explicit; it is not inferred from
remote bytes or a response header.

```markdown
{{ external_source('https://raw.githubusercontent.com/owner/repository/commit/config.json', 'json') }}
{{ external_source('https://raw.githubusercontent.com/owner/repository/commit/config.toml', 'toml') }}
{{ external_source('https://raw.githubusercontent.com/owner/repository/commit/config.yaml', 'yaml') }}
{{ external_source('https://raw.githubusercontent.com/owner/repository/commit/config.env', 'text') }}
{{ external_source('https://raw.githubusercontent.com/owner/repository/commit/README.md', 'markdown', '## Usage') }}
```

| Format | Admitted paths | Build transform |
| --- | --- | --- |
| `markdown` | `.md`, `.markdown` | rendered by MkDocs after optional heading selection and link rewriting |
| `json` | `.json` | parsed by Python's JSON owner, then embedded as a `json` source block |
| `toml` | `.toml` | parsed by Python's native `tomllib`, then embedded as a `toml` source block |
| `yaml` | `.yaml`, `.yml` | parsed with PyYAML's safe loader, then embedded as a `yaml` source block |
| `text` | `.txt`, `.ini`, `.cfg`, `.conf`, `.env`, `.properties` | embedded as a `text` source block |

JSON, TOML and YAML remain source text; parsing validates their declared
grammar but does not normalize, reorder or rewrite their bytes. A non-Markdown
source cannot select a Markdown heading. Its fence is chosen longer than every
backtick run in the source, so source bytes cannot end the generated block.

### Full Markdown Content

Embed full markdown content from a given url, you can use the following example:

```markdown
{{ external_markdown('https://raw.githubusercontent.com/fire1ce/DDNS-Cloudflare-Bash/main/README.md', '') }}
```

### Specific Section

Embed markdown section from a given url, you can use the following example:

```markdown
{{ external_markdown('https://raw.githubusercontent.com/fire1ce/DDNS-Cloudflare-Bash/main/README.md', '## Installation') }}
```

## MkDocs Example

The following example shows how to use the plugin in mkdocs project:

````markdown
# Example Page

This is an example page.

## Embedding Multiple Markdown Sections From Different URLs

### First Embedded Section

```markdown
{{ external_markdown('https://raw.githubusercontent.com/mkdocs/mkdocs/master/README.md', '## Features') }}
```

### Second Embedded Section

```markdown
{{ external_markdown('https://raw.githubusercontent.com/squidfunk/mkdocs-material/master/README.md', '## Quick start') }}
```
````

Will produce the following page:

![MkDocs Embed External Markdown Plugin](https://user-images.githubusercontent.com/16795594/155761254-17b47e65-d27e-438b-a476-15bd04fdc3ec.jpg)

## Explicit macro transformation

The plugin transforms only explicit `external_markdown(...)` and
`external_source(...)` calls. Other Jinja-like, Ansible and mathematical
syntax remains source text. A documented expression can still be protected
with a raw block:

````markdown
{% raw %}

```bash
docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' container_name_or_id
```

{% endraw %}
````

## Known Issues

- [ ]

See the [changelog](https://github.com/fire1ce/mkdocs-embed-external-markdown/blob/main/CHANGELOG.md)
and [credits](https://github.com/fire1ce/mkdocs-embed-external-markdown/blob/main/CREDITS.md).
Security reports follow the private route in
[SECURITY.md](https://github.com/fire1ce/mkdocs-embed-external-markdown/blob/main/SECURITY.md).
Maintenance can be supported through the repository's
[funding links](https://github.com/sponsors/fire1ce); sponsorship does not
change the MIT licence or buy issue priority.

## Changelog

### Version 3.xx

Version 3.0.1 (2023-06-21)

Fixed:

- [x] Crash caused by conflict with Jinja2 render engine expects `config` parameter from other 3rd party plugins.

Version 3.0.0 (2023-06-20)

Added

- [x] Modularized the code into separate methods for improved readability and maintainability.
- [x] Added type hints for better code understanding and possible performance improvements.
- [x] Included regex pre-compilation for performance enhancement.
- [x] Enhanced URL validation to check for the structure of a URL rather than just the presence of .md.
- [x] Improved error logging through the use of logger.warning instead of print statements, which integrates with MkDocs' logging system.
- [x] Added handling for relative links in the markdown, making them absolute based on the base URL.
- [x] Introduced better error handling for Connection Errors and Status Codes through optional return types.

Removed:

- [x] Removed the use of sys.exit(1) on error, allowing the MkDocs build process to continue even if the plugin encounters an issue.
- [x] Removed the strict requirement for a section level at the beginning of a section name.

Changed

- [x] Switched from using re.compile for one-time regex patterns to using re.match or re.search.
- [x] Extracted the GitHub token once at the beginning of the request method instead of multiple times.
- [x] Replaced the check for .md at the end of the URL with a more comprehensive regular expression to validate the URL's structure.

Fixed:

- [x] Handling of section extraction is now more robust and less prone to errors.

Please note that this is a major version update and may contain breaking changes. Carefully read the updated documentation and test the plugin thoroughly before upgrading in a production environment.

### Version 2.xx Changelog Archive

**Braking change: Section name must include Markdown Section header like: `## Section name`**

Changelog:

- [x] Add ability to import content from private github repositories. Thanks to @sd0408
- [x] Added support for multi level sections such as `### Section name` and `#### Section name`
- [x] Better Handling of parsing makrdowns wich contains `#` in the content
- [x] Failing Mkdocs Build when Markdown content cannot be fetched

## License

This project is licensed under the terms of the [MIT License](LICENSE.md).
