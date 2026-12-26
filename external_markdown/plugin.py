"""Bounded external source inclusion for MkDocs.

The plugin retains the historical ``external_markdown(url, section)`` syntax,
and adds ``external_source(url, format, section)`` for explicitly typed source
documents. It never evaluates a page as an unrestricted Jinja template. Only
explicit external-source expressions are transformed.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.metadata
import ipaddress
import json
import logging
import mimetypes
import os
import re
import socket
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

import requests
import yaml
from mkdocs.config import base
from mkdocs.config import config_options as c
from mkdocs.exceptions import PluginError
from mkdocs.plugins import BasePlugin

LOG = logging.getLogger("mkdocs.plugins.external_markdown")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
COMMIT = re.compile(r"[0-9a-f]{40}\Z")
Z_TIME = re.compile(r"[0-9]{8}T[0-9]{6}Z\Z")
SOURCE_FORMATS = ("markdown", "json", "toml", "yaml", "text")
SOURCE_EXTENSIONS = {
    "markdown": (".md", ".markdown"),
    "json": (".json",),
    "toml": (".toml",),
    "yaml": (".yaml", ".yml"),
    "text": (".txt", ".ini", ".cfg", ".conf", ".env", ".properties"),
}
SOURCE_CONTENT_TYPES = {
    "markdown": {
        "text/markdown", "text/plain", "text/x-markdown", "application/octet-stream",
    },
    "json": {
        "application/json", "application/ld+json", "text/json", "text/plain",
        "application/octet-stream",
    },
    "toml": {
        "application/toml", "text/toml", "text/plain", "application/octet-stream",
    },
    "yaml": {
        "application/yaml", "application/x-yaml", "text/yaml", "text/x-yaml",
        "text/plain", "application/octet-stream",
    },
    "text": {"text/plain", "application/octet-stream"},
}
MARKDOWN_TYPE = {
    "text/markdown", "text/plain", "text/x-markdown", "application/octet-stream",
}
MACRO = re.compile(
    r"\{\{\s*(?P<function>external_markdown|external_source)\(\s*"
    r"(?P<arguments>(?:[^'\"()]|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\")*)"
    r"\s*\)\s*\}\}", re.DOTALL,
)
RAW_BLOCK = re.compile(r"\{%\s*raw\s*%\}(.*?)\{%\s*endraw\s*%\}", re.DOTALL)
HEADING = re.compile(r"^(?P<marks>#{1,6})[ \t]+(?P<title>.*?)[ \t]*#*[ \t]*$")
FENCE = re.compile(r"^[ \t]{0,3}(?P<fence>`{3,}|~{3,})")
INLINE_LINK = re.compile(
    r"(?P<image>!)?\[(?P<label>[^\]]*)\]\("
    r"(?P<target><[^>]+>|\"[^\"]+\"|'[^']+'|[^\s)]+)"
    r"(?P<title>[ \t]+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\)"
)


def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode()


def rooted(domain: str, value: Any) -> str:
    return hashlib.sha256(domain.encode() + b"\0" + canonical(value)).hexdigest()


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def native_version() -> str:
    try:
        return importlib.metadata.version("mkdocs-embed-external-markdown")
    except importlib.metadata.PackageNotFoundError:
        return "source-tree"


def _public_address(address: str) -> bool:
    value = ipaddress.ip_address(address.split("%", 1)[0])
    return not (value.is_private or value.is_loopback or value.is_link_local
                or value.is_multicast or value.is_reserved or value.is_unspecified)


def _strip_target_quotes(value: str) -> str:
    if len(value) >= 2 and ((value[0], value[-1]) in {("<", ">"), ('"', '"'), ("'", "'")}):
        return value[1:-1]
    return value


@dataclass(frozen=True)
class FetchResult:
    requested_url: str
    final_url: str
    content: bytes
    content_type: str
    etag: str | None
    last_modified: str | None
    token_used: bool


class ExternalMarkdownConfig(base.Config):
    allowed_hosts = c.ListOfItems(c.Type(str), default=[])
    token_hosts = c.ListOfItems(
        c.Type(str), default=["api.github.com", "github.com", "raw.githubusercontent.com"])
    timeout_seconds = c.Type(float, default=10.0)
    max_bytes = c.Type(int, default=1_048_576)
    max_asset_bytes = c.Type(int, default=5_242_880)
    max_redirects = c.Type(int, default=4)
    failure = c.Choice(("error", "warn"), default="error")
    localize_images = c.Type(bool, default=False)
    cache_dir = c.Optional(c.Type(str))
    lock_file = c.Optional(c.Type(str))
    offline = c.Type(bool, default=False)
    update_lock = c.Type(bool, default=False)
    receipt_path = c.Type(str, default="external-markdown-receipt.json")
    repository = c.Type(str, default="https://github.com/fire1ce/mkdocs-embed-external-markdown")
    revision = c.Optional(c.Type(str))
    observed_z = c.Optional(c.Type(str))
    artifact_sha256 = c.Optional(c.Type(str))


class EmbedExternalMarkdown(BasePlugin[ExternalMarkdownConfig]):
    """MkDocs lifecycle adapter for bounded external Markdown sources."""

    def __init__(self) -> None:
        super().__init__()
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "mkdocs-embed-external-markdown"})
        self._config_root = Path.cwd()
        self._site_dir = Path.cwd()
        self._site_url = ""
        self._cache_dir: Path | None = None
        self._lock: dict[str, Any] = {}
        self._fetches: dict[str, FetchResult] = {}
        self._casts: list[dict[str, Any]] = []
        self._assets: dict[str, bytes] = {}
        self._page_outputs: dict[str, dict[str, Any]] = {}
        self._active_page_url = ""

    def on_config(self, config, **_kwargs):
        self._config_root = Path(config.config_file_path).resolve().parent
        self._site_dir = Path(config.site_dir).resolve()
        self._site_url = str(config.site_url or "")
        self._fetches, self._casts, self._assets, self._page_outputs = {}, [], {}, {}
        if not 0 < self.config.timeout_seconds <= 120:
            raise PluginError("external-markdown timeout_seconds must be in (0, 120]")
        if not 1 <= self.config.max_bytes <= 32 * 1024 * 1024:
            raise PluginError("external-markdown max_bytes must be in [1, 33554432]")
        if not 1 <= self.config.max_asset_bytes <= 64 * 1024 * 1024:
            raise PluginError("external-markdown max_asset_bytes must be in [1, 67108864]")
        if not 0 <= self.config.max_redirects <= 10:
            raise PluginError("external-markdown max_redirects must be in [0, 10]")
        if (not self.config.receipt_path.endswith(".json")
                or Path(self.config.receipt_path).name != self.config.receipt_path):
            raise PluginError("external-markdown receipt_path must be one JSON filename")
        for host in [*self.config.allowed_hosts, *self.config.token_hosts]:
            if not host or host != host.casefold() or "/" in host or ":" in host:
                raise PluginError("external-markdown host lists require lowercase DNS names")
        if self.config.revision is not None and COMMIT.fullmatch(self.config.revision) is None:
            raise PluginError("external-markdown revision must be one full Git commit")
        if self.config.observed_z is not None and Z_TIME.fullmatch(self.config.observed_z) is None:
            raise PluginError("external-markdown observed_z must be YYYYMMDDTHHMMSSZ")
        if self.config.artifact_sha256 is not None and SHA256.fullmatch(self.config.artifact_sha256) is None:
            raise PluginError("external-markdown artifact_sha256 must be SHA-256")
        self._cache_dir = self._configured_path(self.config.cache_dir)
        if self._cache_dir is not None:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
        lock_path = self._configured_path(self.config.lock_file)
        if lock_path is not None and not lock_path.exists() and self.config.update_lock:
            self._lock = {}
        elif lock_path is not None:
            try:
                self._lock = json.loads(lock_path.read_bytes())
            except (OSError, json.JSONDecodeError) as exc:
                raise PluginError(f"external-markdown lock is unread: {lock_path}") from exc
            self._validate_lock(self._lock)
        else:
            self._lock = {}
        if self.config.offline and (self._cache_dir is None or not self._lock):
            raise PluginError("external-markdown offline mode requires cache_dir and lock_file")
        if self.config.update_lock and (self._cache_dir is None or lock_path is None):
            raise PluginError("external-markdown update_lock requires cache_dir and lock_file")
        if self.config.offline and self.config.update_lock:
            raise PluginError("external-markdown offline and update_lock are mutually exclusive")
        if self.config.localize_images and not self._site_url.startswith("https://"):
            raise PluginError("external-markdown localize_images requires an HTTPS site_url")
        return config

    def _configured_path(self, value: str | None) -> Path | None:
        if value is None or not value.strip():
            return None
        path = Path(value)
        return path.resolve() if path.is_absolute() else (self._config_root / path).resolve()

    @staticmethod
    def _validate_lock(value: Any) -> None:
        sources = value.get("sources") if isinstance(value, dict) else None
        if (not isinstance(value, dict) or value.get("kind") != "external-markdown-lock"
                or value.get("schema") != 1 or not isinstance(sources, dict)
                or any(not isinstance(key, str) or not isinstance(row, dict)
                       or set(row) != {"sha256", "final_url"}
                       or SHA256.fullmatch(str(row.get("sha256"))) is None
                       or not isinstance(row.get("final_url"), str)
                       for key, row in sources.items())):
            raise PluginError("external-markdown lock grammar differs")

    def _fail(self, message: str) -> str:
        if self.config.failure == "error":
            raise PluginError(message)
        LOG.warning("%s", message)
        return ""

    def _validate_url(
        self, url: str, *, markdown: bool = False, source_format: str | None = None,
    ) -> tuple[str, str]:
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or "").casefold()
            port = parsed.port
        except ValueError as exc:
            raise PluginError("external-markdown URL differs") from exc
        if (parsed.scheme != "https" or not host or parsed.username or parsed.password
                or parsed.query or parsed.fragment):
            raise PluginError("external-markdown accepts credential-free HTTPS URLs only")
        if port not in {None, 443}:
            raise PluginError("external-markdown URL port differs")
        if self.config.allowed_hosts and host not in self.config.allowed_hosts:
            raise PluginError(f"external-markdown host is outside allowed_hosts: {host}")
        selected_format = source_format or ("markdown" if markdown else None)
        if selected_format is not None:
            if selected_format not in SOURCE_FORMATS:
                raise PluginError("external-source format differs")
            path = unquote(parsed.path).casefold()
            extensions = SOURCE_EXTENSIONS[selected_format]
            if not path.endswith(extensions):
                expected = ", ".join(extensions)
                raise PluginError(
                    f"external-source {selected_format} path must end in {expected}"
                )
        try:
            addresses = {row[4][0] for row in socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)}
        except OSError as exc:
            raise PluginError(f"external-markdown DNS owner is unread: {host}") from exc
        if not addresses or any(not _public_address(address) for address in addresses):
            raise PluginError(f"external-markdown host resolves outside the public network: {host}")
        return host, parsed.geturl()

    def _request_headers(self, host: str) -> tuple[dict[str, str], bool]:
        token = os.getenv("GH_TOKEN") if host in self.config.token_hosts else None
        return ({"Authorization": f"Bearer {token}"} if token else {}), bool(token)

    @staticmethod
    def _bounded_response(response: requests.Response, limit: int) -> bytes:
        declared = response.headers.get("Content-Length")
        if declared is not None:
            try:
                if int(declared) > limit:
                    raise PluginError("external-markdown response exceeds the byte bound")
            except ValueError as exc:
                raise PluginError("external-markdown Content-Length differs") from exc
        body = bytearray()
        for chunk in response.iter_content(chunk_size=65_536):
            body.extend(chunk)
            if len(body) > limit:
                raise PluginError("external-markdown response exceeds the byte bound")
        return bytes(body)

    def _fetch(
        self, url: str, *, markdown: bool = False, limit: int,
        source_format: str | None = None,
    ) -> FetchResult:
        selected_format = source_format or ("markdown" if markdown else None)
        cache_shape = ({"url": url, "markdown": markdown}
                       if source_format is None else {"url": url, "format": source_format})
        cache_key = sha256(canonical(cache_shape))
        if cache_key in self._fetches:
            return self._fetches[cache_key]
        locked = (self._lock.get("sources") or {}).get(cache_key)
        if self.config.offline:
            if self._cache_dir is None or not isinstance(locked, dict):
                raise PluginError("external-markdown source is absent from the offline lock")
            expected = locked["sha256"]
            try:
                body = (self._cache_dir / expected).read_bytes()
            except OSError as exc:
                raise PluginError(f"external-markdown cached source is unread: {expected}") from exc
            if sha256(body) != expected:
                raise PluginError("external-markdown cached source root differs")
            result = FetchResult(url, locked["final_url"], body, "application/octet-stream", None, None, False)
            self._fetches[cache_key] = result
            return result
        current, token_used, response = url, False, None
        for redirect in range(self.config.max_redirects + 1):
            host, current = self._validate_url(
                current,
                markdown=markdown if redirect == 0 and source_format is None else False,
                source_format=selected_format if redirect == 0 and source_format is not None else None,
            )
            headers, used = self._request_headers(host)
            token_used = token_used or used
            try:
                response = self.session.get(current, headers=headers,
                                            timeout=self.config.timeout_seconds,
                                            stream=True, allow_redirects=False)
            except requests.RequestException as exc:
                raise PluginError(f"external-markdown request failed for {host}: {exc.__class__.__name__}") from exc
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("Location")
                response.close()
                if not location or redirect >= self.config.max_redirects:
                    raise PluginError("external-markdown redirect bound differs")
                current = urljoin(current, location)
                continue
            break
        if response is None:
            raise PluginError("external-markdown source returned no response")
        if response.status_code != 200:
            status = response.status_code
            response.close()
            raise PluginError(f"external-markdown source returned HTTP {status}")
        content_type = (
            response.headers.get("Content-Type", "application/octet-stream")
            .split(";", 1)[0].strip().casefold()
        )
        if selected_format is not None and content_type not in SOURCE_CONTENT_TYPES[selected_format]:
            response.close()
            raise PluginError(
                f"external-source {selected_format} content type differs: {content_type}"
            )
        if selected_format is None and not (
            content_type.startswith(("image/", "video/", "audio/"))
            or content_type == "application/octet-stream"
        ):
            response.close()
            raise PluginError(f"external-markdown asset content type differs: {content_type}")
        body = self._bounded_response(response, limit)
        result = FetchResult(url, current, body, content_type, response.headers.get("ETag"),
                             response.headers.get("Last-Modified"), token_used)
        response.close()
        observed = sha256(body)
        if (isinstance(locked, dict) and not self.config.update_lock
                and (locked["sha256"] != observed or locked["final_url"] != current)):
            raise PluginError("external-markdown source differs from its lock")
        if self._cache_dir is not None:
            path = self._cache_dir / observed
            if not path.exists():
                path.write_bytes(body)
        self._fetches[cache_key] = result
        return result

    @staticmethod
    def _decode_source(result: FetchResult) -> str:
        try:
            return result.content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PluginError("external-source is not UTF-8") from exc

    @staticmethod
    def _decode_markdown(result: FetchResult) -> str:
        """Compatibility alias for callers of the historical helper."""
        return EmbedExternalMarkdown._decode_source(result)

    @staticmethod
    def _validate_source_grammar(source: str, source_format: str) -> None:
        try:
            if source_format == "json":
                json.loads(source)
            elif source_format == "toml":
                tomllib.loads(source)
            elif source_format == "yaml":
                yaml.safe_load(source)
        except (json.JSONDecodeError, tomllib.TOMLDecodeError, yaml.YAMLError) as exc:
            raise PluginError(f"external-source {source_format} grammar differs") from exc

    @staticmethod
    def _source_block(source: str, source_format: str) -> str:
        longest = max((len(value) for value in re.findall(r"`+", source)), default=0)
        fence = "`" * max(3, longest + 1)
        body = source if source.endswith(("\n", "\r")) else f"{source}\n"
        return f"{fence}{source_format}\n{body}{fence}\n"

    @staticmethod
    def _heading_parts(markdown: str) -> Iterable[tuple[int, int, str]]:
        fence: str | None = None
        for index, line in enumerate(markdown.splitlines(keepends=True)):
            marker = FENCE.match(line)
            if marker:
                token = marker.group("fence")
                if fence is None:
                    fence = token[0]
                elif token[0] == fence:
                    fence = None
                continue
            if fence is None:
                heading = HEADING.match(line.rstrip("\r\n"))
                if heading:
                    yield index, len(heading.group("marks")), heading.group("title").strip()

    def extract_section_from_markdown(self, markdown: str, section_name: str, *_legacy) -> str | None:
        wanted = HEADING.match(section_name.strip())
        if wanted is None:
            return None
        level, title = len(wanted.group("marks")), wanted.group("title").strip().casefold()
        lines, headings = markdown.splitlines(keepends=True), list(self._heading_parts(markdown))
        for position, (index, current_level, current_title) in enumerate(headings):
            if current_level != level or current_title.casefold() != title:
                continue
            end = len(lines)
            for next_index, next_level, _ in headings[position + 1:]:
                if next_level <= level:
                    end = next_index
                    break
            return "".join(lines[index + 1:end])
        return None

    @staticmethod
    def _without_first_h1(markdown: str) -> str:
        lines = markdown.splitlines(keepends=True)
        for index, level, _ in EmbedExternalMarkdown._heading_parts(markdown):
            return "".join(lines[:index] + lines[index + 1:]) if level == 1 else markdown
        return markdown

    def _localize_image(self, url: str) -> str:
        result = self._fetch(url, markdown=False, limit=self.config.max_asset_bytes)
        root = sha256(result.content)
        suffix = Path(unquote(urlsplit(result.final_url).path)).suffix.casefold()
        if not suffix:
            suffix = mimetypes.guess_extension(result.content_type) or ".bin"
        if not re.fullmatch(r"\.[a-z0-9]{1,10}", suffix):
            suffix = ".bin"
        destination = f"assets/external-markdown/{root}{suffix}"
        self._assets[destination] = result.content
        return urljoin(self._site_url.rstrip("/") + "/", destination)

    def update_relative_links(self, markdown: str, base_url: str) -> str:
        def replace(match: re.Match[str]) -> str:
            is_image = bool(match.group("image"))
            target = _strip_target_quotes(match.group("target"))
            title = match.group("title") or ""
            if target.startswith("#"):
                rewritten = target
            else:
                rewritten = urljoin(base_url, target)
                if is_image and self.config.localize_images and not urlsplit(target).scheme:
                    rewritten = self._localize_image(rewritten)
            return f"{'!' if is_image else ''}[{match.group('label')}]({rewritten}{title})"
        return INLINE_LINK.sub(replace, markdown)

    def external_source(
        self, url: str, source_format: str, section_name: str | None = None, *,
        _legacy_markdown: bool = False,
    ) -> str:
        try:
            if source_format not in SOURCE_FORMATS:
                raise PluginError("external-source format differs")
            if section_name and source_format != "markdown":
                raise PluginError("external-source section is available only for markdown")
            if _legacy_markdown:
                self._validate_url(url, markdown=True)
                result = self._fetch(url, markdown=True, limit=self.config.max_bytes)
            else:
                self._validate_url(url, source_format=source_format)
                result = self._fetch(
                    url, source_format=source_format, limit=self.config.max_bytes,
                )
            source = self._decode_source(result)
            self._validate_source_grammar(source, source_format)
            if source_format == "markdown":
                selected = (self.extract_section_from_markdown(source, section_name)
                            if section_name else self._without_first_h1(source))
                if selected is None:
                    raise PluginError(f"external-source section is absent: {section_name}")
                transformed = self.update_relative_links(selected, result.final_url)
            else:
                transformed = self._source_block(source, source_format)
            cast = {
                "key": sha256(canonical(
                    {"url": url, "section": section_name or ""}
                    if _legacy_markdown else {
                        "url": url, "format": source_format, "section": section_name or "",
                    }
                )),
                "page": self._active_page_url,
                "format": source_format,
                "requested_url_sha256": sha256(url.encode()),
                "final_url_sha256": sha256(result.final_url.encode()),
                "section_sha256": sha256((section_name or "").encode()),
                "source_sha256": sha256(result.content),
                "output_sha256": sha256(transformed.encode()),
                "etag": result.etag, "last_modified": result.last_modified,
                "token_used": result.token_used,
            }
            cast["cast_root"] = rooted("external-markdown:cast", cast)
            self._casts.append(cast)
            return transformed
        except PluginError as exc:
            return self._fail(str(exc))

    def external_markdown(self, url: str, section_name: str | None = None) -> str:
        """Render the historical macro through the typed Markdown owner."""
        return self.external_source(
            url, "markdown", section_name, _legacy_markdown=True,
        )

    @staticmethod
    def _macro_arguments(function: str, source: str) -> tuple[str, str, str | None]:
        try:
            expression = ast.parse(f"{function}({source})", mode="eval").body
        except SyntaxError as exc:
            raise PluginError("external-source expression differs") from exc
        expected = {"external_markdown": (1, 2), "external_source": (2, 3)}
        bounds = expected.get(function)
        if (bounds is None or not isinstance(expression, ast.Call) or expression.keywords
                or not bounds[0] <= len(expression.args) <= bounds[1]
                or any(not isinstance(item, ast.Constant) or not isinstance(item.value, str)
                       for item in expression.args)):
            raise PluginError("external-source arguments differ")
        values = [item.value for item in expression.args]
        if function == "external_markdown":
            return values[0], "markdown", values[1] if len(values) == 2 else None
        return values[0], values[1], values[2] if len(values) == 3 else None

    def _render_segment(self, markdown: str) -> str:
        def replace(match: re.Match[str]) -> str:
            function = match.group("function")
            try:
                url, source_format, section = self._macro_arguments(
                    function, match.group("arguments"),
                )
            except PluginError as exc:
                return self._fail(str(exc))
            if function == "external_markdown":
                return self.external_markdown(url, section)
            return self.external_source(url, source_format, section)
        return MACRO.sub(replace, markdown)

    def on_page_markdown(self, markdown: str, page, **_kwargs) -> str:
        self._active_page_url = page.url
        selected, offset = [], 0
        for raw in RAW_BLOCK.finditer(markdown):
            selected.extend((self._render_segment(markdown[offset:raw.start()]), raw.group(1)))
            offset = raw.end()
        selected.append(self._render_segment(markdown[offset:]))
        return "".join(selected)

    def on_post_page(self, output: str, page, **_kwargs) -> str:
        raw = output.encode()
        self._page_outputs[page.file.src_uri] = {"url": page.url, "sha256": sha256(raw), "bytes": len(raw)}
        return output

    def _package_tree_root(self) -> str:
        package = Path(__file__).resolve().parent
        rows = []
        for path in sorted(package.rglob("*")):
            if (not path.is_file() or path.is_symlink() or "__pycache__" in path.parts
                    or path.suffix in {".pyc", ".pyo"}):
                continue
            raw = path.read_bytes()
            rows.append({"path": path.relative_to(package).as_posix(),
                         "sha256": sha256(raw), "bytes": len(raw)})
        return rooted("external-markdown:package-tree", rows)

    def on_post_build(self, config, **_kwargs) -> None:
        for relative, raw in sorted(self._assets.items()):
            target = self._site_dir / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        lock_root = None
        if self.config.update_lock:
            lock_path = self._configured_path(self.config.lock_file)
            assert lock_path is not None
            lock = {
                "kind": "external-markdown-lock",
                "schema": 1,
                "sources": {
                    key: {"sha256": sha256(row.content), "final_url": row.final_url}
                    for key, row in sorted(self._fetches.items())
                },
            }
            raw_lock = canonical(lock) + b"\n"
            temporary = lock_path.with_name(f".{lock_path.name}.tmp")
            temporary.write_bytes(raw_lock)
            temporary.replace(lock_path)
            lock_root = sha256(raw_lock)
        else:
            lock_path = self._configured_path(self.config.lock_file)
            if lock_path is not None and lock_path.is_file():
                lock_root = sha256(lock_path.read_bytes())
        plugin_tuple = {
            "repository": self.config.repository, "z": self.config.observed_z,
            "commit": self.config.revision,
            "artifact_sha256": self.config.artifact_sha256,
            "package_tree_root": self._package_tree_root(),
            "state": "observed" if (self.config.observed_z and self.config.revision
                                     and self.config.artifact_sha256) else "partial",
        }
        body = {
            "kind": "external-markdown-build-receipt", "schema": 1,
            "native_version": native_version(), "plugin_z_tuple": plugin_tuple,
            "source_formats": list(SOURCE_FORMATS),
            "lock_sha256": lock_root,
            "casts": sorted(self._casts, key=lambda row: (row["page"], row["key"])),
            "pages": {key: self._page_outputs[key] for key in sorted(self._page_outputs)},
            "assets": [{"path": path, "sha256": sha256(raw), "bytes": len(raw)}
                       for path, raw in sorted(self._assets.items())], "effect": None,
        }
        receipt = {**body, "receipt_root": rooted("external-markdown:build-receipt", body)}
        (self._site_dir / self.config.receipt_path).write_bytes(canonical(receipt) + b"\n")
        LOG.info("External Markdown receipt %s", receipt["receipt_root"])
