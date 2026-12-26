from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from mkdocs.config.defaults import MkDocsConfig
from mkdocs.exceptions import PluginError

from external_markdown.plugin import EmbedExternalMarkdown, canonical, sha256

BASE_URL = "https://example.test/guide/FILE.md"


class Response:
    def __init__(self, body: bytes, *, url: str, content_type: str = "text/markdown") -> None:
        self.status_code = 200
        self.headers = {"Content-Type": content_type, "Content-Length": str(len(body))}
        self.body = body
        self.url = url

    def iter_content(self, chunk_size: int):
        del chunk_size
        yield self.body

    def close(self) -> None:
        return None


def configured(tmp_path: Path, **values) -> EmbedExternalMarkdown:
    plugin = EmbedExternalMarkdown()
    plugin.load_config(values)
    config = MkDocsConfig()
    config.config_file_path = str(tmp_path / "mkdocs.yml")
    config.site_dir = str(tmp_path / "site")
    config.site_url = "https://docs.example/"
    Path(config.config_file_path).write_text("site_name: fixture\n")
    plugin.on_config(config)
    return plugin


@pytest.mark.parametrize(
    ("label", "target", "expected"),
    [
        ("external", "https://github.com", "https://github.com"),
        ("external anchor", "https://example.test/page#x", "https://example.test/page#x"),
        ("anchor", "#links", "#links"),
        ("local", "page.md", "https://example.test/guide/page.md"),
        ("local anchor", "page.md#test", "https://example.test/guide/page.md#test"),
    ],
)
def test_update_relative_links(tmp_path, label, target, expected):
    plugin = configured(tmp_path, localize_images=False)
    source = f"[{label}]({target})"
    assert plugin.update_relative_links(source, BASE_URL) == f"[{label}]({expected})"


def test_explicit_macro_does_not_render_unrelated_jinja(tmp_path, monkeypatch):
    plugin = configured(tmp_path, localize_images=False)
    body = b"# Remote\n\n## Install\ntext\n\n## Next\nignored\n"
    monkeypatch.setattr(plugin, "_validate_url", lambda url, **kwargs: ("example.test", url))
    monkeypatch.setattr(plugin.session, "get", lambda url, **kwargs: Response(body, url=url))
    page = SimpleNamespace(url="docs/", file=SimpleNamespace(src_uri="docs.md"))
    source = ("# Local\n\n{{ unrelated.value }}\n\n"
              "{{ external_markdown('https://example.test/README.md', '## Install') }}\n")
    result = plugin.on_page_markdown(source, page)
    assert "{{ unrelated.value }}" in result
    assert "text" in result
    assert "ignored" not in result
    legacy_key = sha256(canonical({
        "url": "https://example.test/README.md", "markdown": True,
    }))
    assert legacy_key in plugin._fetches


@pytest.mark.parametrize(
    ("source_format", "path", "content_type", "body", "expected"),
    [
        ("json", "config.json", "application/json", b'{"enabled": true}\n', "```json"),
        ("toml", "config.toml", "application/toml", b'enabled = true\n', "```toml"),
        ("yaml", "config.yaml", "application/yaml", b'enabled: true\n', "```yaml"),
        ("text", "config.txt", "text/plain", b'enabled=true\n', "```text"),
    ],
)
def test_external_source_renders_validated_source_block(
    tmp_path, monkeypatch, source_format, path, content_type, body, expected,
):
    plugin = configured(tmp_path)
    monkeypatch.setattr(plugin, "_validate_url", lambda url, **kwargs: ("example.test", url))
    monkeypatch.setattr(
        plugin.session, "get", lambda url, **kwargs: Response(body, url=url, content_type=content_type),
    )
    page = SimpleNamespace(url="docs/", file=SimpleNamespace(src_uri="docs.md"))
    source = f"{{{{ external_source('https://example.test/{path}', '{source_format}') }}}}"
    result = plugin.on_page_markdown(source, page)
    assert result.startswith(expected)
    assert body.decode() in result
    assert plugin._casts[-1]["format"] == source_format
    typed_key = sha256(canonical({
        "url": f"https://example.test/{path}", "format": source_format,
    }))
    assert typed_key in plugin._fetches


def test_external_source_markdown_preserves_section_semantics(tmp_path, monkeypatch):
    plugin = configured(tmp_path)
    body = b"# Remote\n\n## Install\ntext\n\n## Next\nignored\n"
    monkeypatch.setattr(plugin, "_validate_url", lambda url, **kwargs: ("example.test", url))
    monkeypatch.setattr(plugin.session, "get", lambda url, **kwargs: Response(body, url=url))
    page = SimpleNamespace(url="docs/", file=SimpleNamespace(src_uri="docs.md"))
    source = "{{ external_source('https://example.test/README.md', 'markdown', '## Install') }}"
    result = plugin.on_page_markdown(source, page)
    assert "text" in result
    assert "ignored" not in result
    assert plugin._casts[-1]["format"] == "markdown"


def test_source_block_chooses_fence_longer_than_source_content():
    result = EmbedExternalMarkdown._source_block("value = ```literal```\n", "toml")
    assert result.startswith("````toml\n")
    assert result.endswith("````\n")


@pytest.mark.parametrize(
    ("source_format", "source"),
    [("json", "{"), ("toml", "key = ["), ("yaml", "[broken")],
)
def test_external_source_rejects_invalid_native_grammar(tmp_path, source_format, source):
    plugin = configured(tmp_path)
    with pytest.raises(PluginError, match=f"{source_format} grammar differs"):
        plugin._validate_source_grammar(source, source_format)


def test_external_source_rejects_section_for_non_markdown(tmp_path):
    plugin = configured(tmp_path)
    plugin.config.failure = "warn"
    assert plugin.external_source(
        "https://example.test/config.json", "json", "## Invalid",
    ) == ""


def test_external_source_rejects_format_extension_mismatch(tmp_path, monkeypatch):
    plugin = configured(tmp_path)
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, None, ("93.184.216.34", 443))],
    )
    with pytest.raises(PluginError, match="json path must end in .json"):
        plugin._validate_url("https://example.test/config.yaml", source_format="json")


def test_external_source_rejects_content_type_mismatch(tmp_path, monkeypatch):
    plugin = configured(tmp_path)
    source = "https://example.test/config.json"
    monkeypatch.setattr(plugin, "_validate_url", lambda url, **kwargs: ("example.test", url))
    monkeypatch.setattr(
        plugin.session, "get",
        lambda url, **kwargs: Response(b'{"ok": true}', url=url, content_type="text/html"),
    )
    with pytest.raises(PluginError, match="json content type differs"):
        plugin._fetch(source, source_format="json", limit=1024)


def test_external_source_requires_utf8(tmp_path):
    from external_markdown.plugin import FetchResult

    result = FetchResult("source", "source", b"\xff", "text/plain", None, None, False)
    with pytest.raises(PluginError, match="not UTF-8"):
        EmbedExternalMarkdown._decode_source(result)


def test_external_source_arguments_are_literal_and_typed(tmp_path):
    plugin = configured(tmp_path)
    assert plugin._macro_arguments("external_source", "'x.json', 'json'") == (
        "x.json", "json", None,
    )
    with pytest.raises(PluginError, match="arguments differ"):
        plugin._macro_arguments("external_source", "variable, 'json'")


def test_raw_block_preserves_documented_macro(tmp_path):
    plugin = configured(tmp_path)
    page = SimpleNamespace(url="docs/", file=SimpleNamespace(src_uri="docs.md"))
    source = "{% raw %}{{ external_markdown('https://example.test/README.md', '') }}{% endraw %}"
    assert plugin.on_page_markdown(source, page) == "{{ external_markdown('https://example.test/README.md', '') }}"


def test_private_relative_image_is_localized_without_exposing_token(tmp_path, monkeypatch):
    plugin = configured(tmp_path, localize_images=True, token_hosts=["raw.githubusercontent.com"])
    plugin._active_page_url = "guide/"
    image = b"PNG"
    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setattr(plugin, "_validate_url", lambda url, **kwargs: ("raw.githubusercontent.com", url))

    def request(url, **kwargs):
        assert kwargs["headers"] == {"Authorization": "Bearer secret"}
        return Response(image, url=url, content_type="image/png")

    monkeypatch.setattr(plugin.session, "get", request)
    output = plugin.update_relative_links('![test]("./images/test.png")',
                                          "https://raw.githubusercontent.com/o/r/c/docs/README.md")
    root = hashlib.sha256(image).hexdigest()
    assert output == f"![test](https://docs.example/assets/external-markdown/{root}.png)"
    assert plugin._assets == {f"assets/external-markdown/{root}.png": image}


def test_rejects_private_addresses(tmp_path, monkeypatch):
    plugin = configured(tmp_path)
    monkeypatch.setattr("socket.getaddrinfo",
                        lambda *args, **kwargs: [(None, None, None, None, ("127.0.0.1", 443))])
    with pytest.raises(PluginError, match="public network"):
        plugin._validate_url("https://example.test/README.md", markdown=True)


def test_token_is_scoped_to_selected_hosts(tmp_path, monkeypatch):
    plugin = configured(tmp_path, token_hosts=["raw.githubusercontent.com"])
    monkeypatch.setenv("GH_TOKEN", "secret")
    assert plugin._request_headers("raw.githubusercontent.com") == ({"Authorization": "Bearer secret"}, True)
    assert plugin._request_headers("example.test") == ({}, False)


def test_byte_bound_is_enforced(tmp_path):
    plugin = configured(tmp_path)
    with pytest.raises(PluginError, match="byte bound"):
        plugin._bounded_response(Response(b"too large", url=BASE_URL), 2)


def test_offline_lock_reproduces_source(tmp_path):
    body, source = b"# Remote\n", "https://example.test/README.md"
    key = sha256(canonical({"url": source, "markdown": True}))
    root = sha256(body)
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / root).write_bytes(body)
    lock = {"kind": "external-markdown-lock", "schema": 1,
            "sources": {key: {"sha256": root, "final_url": source}}}
    (tmp_path / "external-markdown.lock.json").write_text(json.dumps(lock))
    plugin = configured(tmp_path, offline=True, cache_dir="cache",
                        lock_file="external-markdown.lock.json")
    result = plugin._fetch(source, markdown=True, limit=1024)
    assert result.content == body


def test_update_lock_writes_only_roots(tmp_path):
    plugin = configured(tmp_path, cache_dir="cache", lock_file="external-markdown.lock.json",
                        update_lock=True)
    source = "https://example.test/README.md"
    body = b"# Remote\n"
    key = sha256(canonical({"url": source, "markdown": True}))
    from external_markdown.plugin import FetchResult

    plugin._fetches[key] = FetchResult(source, source, body, "text/markdown", None, None, False)
    plugin._site_dir.mkdir(parents=True)
    plugin.on_post_build(SimpleNamespace(site_dir=str(plugin._site_dir)))
    lock = json.loads((tmp_path / "external-markdown.lock.json").read_text())
    assert lock == {"kind": "external-markdown-lock", "schema": 1,
                    "sources": {key: {"sha256": sha256(body), "final_url": source}}}


def test_receipt_retains_loaded_lock_root(tmp_path):
    body = b"# Remote\n"
    source = "https://example.test/README.md"
    key = sha256(canonical({"url": source, "markdown": True}))
    lock = {"kind": "external-markdown-lock", "schema": 1,
            "sources": {key: {"sha256": sha256(body), "final_url": source}}}
    lock_bytes = canonical(lock) + b"\n"
    (tmp_path / "external-markdown.lock.json").write_bytes(lock_bytes)
    plugin = configured(tmp_path, lock_file="external-markdown.lock.json")
    plugin._site_dir.mkdir(parents=True)
    plugin.on_post_build(SimpleNamespace(site_dir=str(plugin._site_dir)))
    receipt = json.loads((plugin._site_dir / "external-markdown-receipt.json").read_text())
    assert receipt["lock_sha256"] == sha256(lock_bytes)


def test_receipt_carries_z_tuple_and_no_secret(tmp_path, monkeypatch):
    plugin = configured(tmp_path, revision="1" * 40, observed_z="20261222T190000Z",
                        artifact_sha256="2" * 64)
    plugin._site_dir.mkdir(parents=True)
    monkeypatch.setattr(plugin, "_package_tree_root", lambda: "3" * 64)
    plugin.on_post_build(SimpleNamespace(site_dir=str(plugin._site_dir)))
    receipt = json.loads((plugin._site_dir / "external-markdown-receipt.json").read_text())
    assert receipt["plugin_z_tuple"] == {
        "repository": "https://github.com/fire1ce/mkdocs-embed-external-markdown",
        "z": "20261222T190000Z", "commit": "1" * 40,
        "artifact_sha256": "2" * 64, "package_tree_root": "3" * 64,
        "state": "observed",
    }
    assert "secret" not in json.dumps(receipt).casefold()
    assert receipt["source_formats"] == ["markdown", "json", "toml", "yaml", "text"]


def test_request_failures_do_not_echo_url(tmp_path, monkeypatch):
    plugin = configured(tmp_path)
    monkeypatch.setattr(plugin, "_validate_url", lambda url, **kwargs: ("example.test", url))

    def request(*args, **kwargs):
        raise requests.ConnectionError("network")

    monkeypatch.setattr(plugin.session, "get", request)
    with pytest.raises(PluginError, match="ConnectionError") as failure:
        plugin._fetch("https://example.test/README.md", markdown=True, limit=1024)
    assert "README" not in str(failure.value)
