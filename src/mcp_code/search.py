"""BM25 and regex tool search for large MCP tool catalogs."""

from __future__ import annotations

import math
import operator
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from mcp_code.types import ToolSpec, to_snake

__all__ = ["BM25ToolSearcher", "SearchMatch", "ToolSearcher"]

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_LOOKUP_VERBS = frozenset({"list", "get", "search", "find", "fetch", "query", "read", "describe"})
_MAX_SPEC_CACHE = 4096


def _tokenize(text: str) -> list[str]:
    """Split identifiers (camelCase, snake_case, kebab-case) and prose into lowercase tokens."""
    expanded = to_snake(text).replace("_", " ")
    return _TOKEN_RE.findall(expanded.lower())


def _build_doc_entry(spec: ToolSpec) -> tuple[dict[str, int], int, str, float]:
    """Compute weighted term frequencies, document length, identifier string, and read bias."""
    name_tokens = _tokenize(f"{spec.server} {spec.name} {spec.method_name} {spec.title or ''}")
    desc_tokens = _tokenize(spec.description)
    param_parts: list[str] = []
    props = spec.input_schema.get("properties")
    if isinstance(props, dict):
        for pname, pschema in props.items():
            param_parts.append(str(pname))
            if isinstance(pschema, dict) and pschema.get("description"):
                param_parts.append(str(pschema["description"]))
    param_tokens = _tokenize(" ".join(param_parts))

    tf: Counter[str] = Counter()
    for tok in name_tokens:
        tf[tok] += 3
    for tok in param_tokens:
        tf[tok] += 2
    for tok in desc_tokens:
        tf[tok] += 1

    doc_len = sum(tf.values()) or 1
    ident_str = f"{spec.server}.{spec.name} {spec.method_name}".lower()

    # Tie-breaker prior: slightly prefer read-only lookup tools on equal BM25 scores.
    prior = 0.0
    if spec.read_only is True:
        prior += 0.04
    if spec.destructive is True:
        prior -= 0.05
    first_verb = spec.method_name.split("_", 1)[0]
    if first_verb in _LOOKUP_VERBS:
        prior += 0.03

    return dict(tf), doc_len, ident_str, prior


@dataclass(frozen=True)
class SearchMatch:
    """A single ranked tool match returned by :class:`ToolSearcher`."""

    spec: ToolSpec
    score: float


@runtime_checkable
class ToolSearcher(Protocol):
    """Extensible protocol for searching large MCP tool catalogs."""

    def search(
        self,
        specs: Sequence[ToolSpec],
        query: str,
        *,
        server: str | None = None,
        read_only_only: bool = False,
        exclude_destructive: bool = False,
        top_k: int = 10,
    ) -> list[SearchMatch]:
        """Rank and return up to ``top_k`` matching tools from ``specs``."""


class BM25ToolSearcher:
    """Weighted BM25 and regex tool searcher with per-spec token caching.

    Indexes server name, raw tool name, ``snake_case`` method name, description,
    and parameter names/descriptions with higher weight on identifiers than
    prose. Supports ``regex:<pattern>`` queries for exact naming-convention
    matching and favors read-only lookup tools when BM25 scores tie.
    """

    def __init__(self, *, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self._doc_cache: dict[
            tuple[str, str, str, int, bool | None, bool | None],
            tuple[dict[str, int], int, str, float],
        ] = {}

    def _get_doc(self, spec: ToolSpec) -> tuple[dict[str, int], int, str, float]:
        props = spec.input_schema.get("properties")
        prop_count = len(props) if isinstance(props, dict) else 0
        key = (
            spec.server,
            spec.name,
            spec.description,
            prop_count,
            spec.read_only,
            spec.destructive,
        )
        cached = self._doc_cache.get(key)
        if cached is not None:
            return cached
        entry = _build_doc_entry(spec)
        if len(self._doc_cache) >= _MAX_SPEC_CACHE:
            self._doc_cache.clear()
        self._doc_cache[key] = entry
        return entry

    def search(
        self,
        specs: Sequence[ToolSpec],
        query: str,
        *,
        server: str | None = None,
        read_only_only: bool = False,
        exclude_destructive: bool = False,
        top_k: int = 10,
    ) -> list[SearchMatch]:
        filtered = [
            s
            for s in specs
            if (server is None or s.server == server)
            and (not read_only_only or bool(s.read_only))
            and (not exclude_destructive or not bool(s.destructive))
        ]
        if not filtered or top_k <= 0:
            return []

        q = query.strip()
        if not q:
            return [SearchMatch(spec=s, score=1.0) for s in filtered[:top_k]]

        if q.startswith("regex:"):
            pattern_str = q[len("regex:") :].strip()
            try:
                rx = re.compile(pattern_str, re.IGNORECASE)
            except re.error:
                return []
            matches: list[tuple[float, str, str, SearchMatch]] = []
            for s in filtered:
                ident_fields = (
                    s.name,
                    s.method_name,
                    f"{s.server}.{s.name}",
                    f"{s.server}.{s.method_name}",
                )
                if any(rx.search(f) for f in ident_fields):
                    matches.append((-2.0, s.server, s.name, SearchMatch(spec=s, score=2.0)))
                elif rx.search(s.description):
                    matches.append((-1.0, s.server, s.name, SearchMatch(spec=s, score=1.0)))
            matches.sort(key=operator.itemgetter(0, 1, 2))
            return [m[3] for m in matches[:top_k]]

        q_tokens = _tokenize(q)
        if not q_tokens:
            return []

        docs: list[tuple[ToolSpec, dict[str, int], int, str, float]] = []
        df: dict[str, int] = {}
        total_len = 0
        for s in filtered:
            tf, doc_len, ident_str, prior = self._get_doc(s)
            total_len += doc_len
            for tok in tf:
                df[tok] = df.get(tok, 0) + 1
            docs.append((s, tf, doc_len, ident_str, prior))

        n_docs = len(docs)
        avgdl = total_len / n_docs
        q_lower = q.lower()
        q_unique = list(dict.fromkeys(q_tokens))
        k1 = self.k1
        b = self.b
        k1_plus_1 = k1 + 1.0

        scored: list[tuple[float, str, str, SearchMatch]] = []
        for s, tf, doc_len, ident_str, prior in docs:
            score = 0.0
            for qt in q_unique:
                freq = tf.get(qt, 0)
                if freq > 0:
                    doc_freq = df[qt]
                    idf = math.log(1.0 + (n_docs - doc_freq + 0.5) / (doc_freq + 0.5))
                    denom = freq + k1 * (1.0 - b + b * (doc_len / avgdl))
                    score += idf * (freq * k1_plus_1) / denom
                elif any(tok.startswith(qt) for tok in tf):
                    score += 0.35
            if q_lower in ident_str:
                score += 2.0
            if score > 0.0:
                final_score = round(score + prior, 4)
                scored.append(
                    (-final_score, s.server, s.name, SearchMatch(spec=s, score=final_score))
                )

        scored.sort(key=operator.itemgetter(0, 1, 2))
        return [item[3] for item in scored[:top_k]]
