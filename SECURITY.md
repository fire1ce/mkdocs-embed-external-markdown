# Security policy

## Supported release

The latest release on PyPI is the supported release. Security fixes normally
ship in a new patch or minor release; older versions receive no separate fix
branch unless a release note says otherwise.

## Reporting a vulnerability

Report vulnerabilities through
[GitHub private vulnerability reporting](https://github.com/fire1ce/mkdocs-embed-external-markdown/security/advisories/new).
Do not open a public issue containing a secret, private source URL, token,
exploit payload or affected private repository coordinate.

Include the installed package version, Python and MkDocs versions, the smallest
configuration that reproduces the problem, expected and observed behaviour,
and whether the source required authentication. Remove credentials and private
content before submitting.

An acknowledgement or remediation date is not promised before the report is
read and reproduced. The advisory owner returns status through GitHub's private
advisory thread.

## Security boundary

The plugin is a build-time Markdown transformer. It does not grant access to a
remote source. Tokens remain scoped by the configured token hosts; generated
browser assets must contain no credential. A report about a third-party source,
GitHub account, MkDocs installation or hosting provider may be redirected to
that native owner.

Every external source has an explicit format and matching filename extension.
The response must return an admitted content type and valid UTF-8. JSON, TOML
and YAML pass their native safe parser before their original text is placed in
a source fence; source data is never evaluated as a template or executable
configuration. Markdown alone enters the Markdown rendering path. Keep
`allowed_hosts` narrow and prefer immutable revision URLs plus the offline
lock for reproducible publication.
