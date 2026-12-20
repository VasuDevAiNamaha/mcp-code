"""Zero-dependency BM25 & regex tool search for massive MCP catalogs (100-1,000+ tools)."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from mcp_code.types import ToolSpec, to_snake

__all__ = ["BM25ToolSearcher", "SearchMatch", "ToolSearcher"]

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    """Split identifiers (camelCase, snake_case, kebab-case) and prose into lowercase tokens."""
    expanded = to_snake(text).replace("_", " ")
    return _TOKEN_RE.findall(expanded.lower())


def _spec_field_tokens(spec: ToolSpec) -> tuple[list[str], list[str], list[str]]:
    """Return ``(name_tokens, desc_tokens, param_tokens)`` for weighted BM25 scoring."""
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
    return name_tokens, desc_tokens, param_tokens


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
    """Zero-dependency stdlib BM25 + substring/regex tool searcher.

    Indexes server name, raw tool name, normalized ``snake_case`` method name,
    description, and parameter names/descriptions with higher field weight on
    identifiers than prose. Also supports ``regex:<pattern>`` queries when the
    caller wants exact naming-convention matching.
    """

    def __init__(self, *, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b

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

        # Optional explicit regex mode: "regex:^get_.*ticket"
        if q.startswith("regex:"):
            pattern_str = q[len("regex:") :].strip()
            try:
                rx = re.compile(pattern_str, re.IGNORECASE)
            except re.error:
                return []
            matches: list[SearchMatch] = []
            for s in filtered:
                ident_fields = (
                    s.name,
                    s.method_name,
                    f"{s.server}.{s.name}",
                    f"{s.server}.{s.method_name}",
                )
                if any(rx.search(f) for f in ident_fields):
                    matches.append(SearchMatch(spec=s, score=2.0))
                elif rx.search(s.description):
                    matches.append(SearchMatch(spec=s, score=1.0))
            matches.sort(key=lambda m: (-m.score, m.spec.server, m.spec.name))
            return matches[:top_k]

        q_tokens = _tokenize(q)
        if not q_tokens:
            return []

        # Build weighted term frequency per document: name=3x, params=2x, desc=1x
        docs: list[tuple[ToolSpec, Counter[str], int, str]] = []
        df: Counter[str] = Counter()
        total_len = 0
        for s in filtered:
            name_toks, desc_toks, param_toks = _spec_field_tokens(s)
            tf: Counter[str] = Counter()
            for tok in name_toks:
                tf[tok] += 3
            for tok in param_toks:
                tf[tok] += 2
            for tok in desc_toks:
                tf[tok] += 1
            doc_len = sum(tf.values()) or 1
            total_len += doc_len
            for tok in tf:
                df[tok] += 1
            ident_str = f"{s.server}.{s.name} {s.method_name}".lower()
            docs.append((s, tf, doc_len, ident_str))

        n_docs = len(docs)
        avgdl = total_len / n_docs
        q_lower = q.lower()
        q_unique = list(dict.fromkeys(q_tokens))

        scored: list[SearchMatch] = []
        for s, tf, doc_len, ident_str in docs:
            score = 0.0
            for qt in q_unique:
                freq = tf.get(qt, 0)
                if freq > 0:
                    doc_freq = df[qt]
                    idf = math.log(1.0 + (n_docs - doc_freq + 0.5) / (doc_freq + 0.5))
                    denom = freq + self.k1 * (1.0 - self.b + self.b * (doc_len / avgdl))
                    score += idf * (freq * (self.k1 + 1.0)) / denom
                elif any(tok.startswith(qt) for tok in tf):
                    # Lightweight prefix boost for partial identifier queries
                    score += 0.35
            if q_lower in ident_str:
                score += 2.0
            if score > 0.0:
                scored.append(SearchMatch(spec=s, score=round(score, 4)))

        scored.sort(key=lambda m: (-m.score, m.spec.server, m.spec.name))
        return scored[:top_k]
