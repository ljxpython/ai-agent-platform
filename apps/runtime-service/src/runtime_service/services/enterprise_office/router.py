"""L0 SemanticRouter (with Bigram TF-IDF fallback) and L1 Flash structured classifier."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import tempfile
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from runtime_service.middlewares.structured_output_guard import SchemaAdapter
from runtime_service.runtime.http_pool import maybe_shared_async_client
from runtime_service.services.enterprise_office.domain_registry import DomainRegistry
from runtime_service.services.enterprise_office.schemas import (
    ExecutionPlan,
    L1Decision,
    TaskNode,
)
from runtime_service.services.enterprise_office.working_memory import (
    build_office_model_messages,
)

logger = logging.getLogger(__name__)

EmbedFn = Callable[[list[str]], Awaitable[list[list[float]]]]

DEFAULT_L0_MAX_QUERY_LEN = 25
DEFAULT_L0_THRESHOLD = 0.90
DEFAULT_L0_TIMEOUT_SECONDS = 2.0

_PROCESS_ANCHOR_CACHE: dict[str, list[list[float]]] = {}
_PROCESS_ANCHOR_CACHE_MAX = 32

DEFAULT_DIRECT_REPLY_UTTERANCES: tuple[str, ...] = (
    "你好",
    "您好",
    "在吗",
    "在不在",
    "你是谁",
    "你是谁啊",
    "你叫什么名字",
    "你能做什么",
    "你会什么",
    "谢谢",
    "多谢",
    "好的谢谢",
    "早上好",
    "下午好",
    "辛苦了",
    "再见",
    "拜拜",
)

_TOKEN_ASCII_RE = re.compile(r"[a-z0-9_.-]+", re.IGNORECASE)
_TOKEN_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")


def tokenize_lexical(text: str) -> list[str]:
    """Tokenize mixed Chinese/ASCII short text into unigrams, bigrams, and ASCII words."""
    normalized = " ".join((text or "").strip().lower().split())
    if not normalized:
        return []
    tokens: list[str] = []
    for word in _TOKEN_ASCII_RE.findall(normalized):
        tokens.append(word)
    for run in _TOKEN_CJK_RE.findall(normalized):
        chars = list(run)
        tokens.extend(chars)
        for i in range(len(chars) - 1):
            tokens.append(chars[i] + chars[i + 1])
    return tokens


def _normalize_vector(vec: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(float(x) * float(x) for x in vec))
    if norm <= 0.0:
        return [0.0 for _ in vec]
    return [float(x) / norm for x in vec]


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=False))


@dataclass(frozen=True, slots=True)
class L0Match:
    label: str | None
    score: float
    backend: str
    degraded: bool = False


class _BigramTfidfIndex:
    """Zero-dependency fallback matcher using smoothed IDF + bigram cosine similarity."""

    def __init__(self, labels: list[str], utterances: list[str]) -> None:
        self.labels = labels
        self.utterances = utterances
        self.exact_map = {
            "".join(utt.strip().lower().split()): label
            for label, utt in zip(labels, utterances, strict=False)
        }
        doc_tokens = [tokenize_lexical(u) for u in utterances]
        n_docs = max(1, len(doc_tokens))
        df: Counter[str] = Counter()
        for toks in doc_tokens:
            df.update(set(toks))
        self.idf = {
            tok: math.log((n_docs + 1.0) / (count + 1.0)) + 1.0
            for tok, count in df.items()
        }
        self.doc_vecs = [self._vectorize(toks) for toks in doc_tokens]

    def _vectorize(self, tokens: Iterable[str]) -> dict[str, float]:
        tf = Counter(tokens)
        vec = {tok: freq * self.idf.get(tok, 1.0) for tok, freq in tf.items()}
        norm = math.sqrt(sum(v * v for v in vec.values()))
        if norm <= 0.0:
            return {}
        return {k: v / norm for k, v in vec.items()}

    def match(self, query: str) -> tuple[str | None, float]:
        compact = "".join(query.strip().lower().split())
        if compact in self.exact_map:
            return self.exact_map[compact], 1.0
        q_vec = self._vectorize(tokenize_lexical(query))
        if not q_vec:
            return None, 0.0
        best_label: str | None = None
        best_score = 0.0
        for label, d_vec in zip(self.labels, self.doc_vecs, strict=False):
            if not d_vec:
                continue
            score = sum(q_vec[k] * d_vec[k] for k in q_vec.keys() & d_vec.keys())
            if score > best_score:
                best_score = score
                best_label = label
        return best_label, best_score


def build_openai_embedder_from_env() -> tuple[EmbedFn | None, str]:
    """Create OpenAI-compatible /v1/embeddings client if configured; return (fn, model_key)."""
    base_url = (os.getenv("OFFICE_L0_EMBEDDING_BASE_URL") or "").strip().rstrip("/")
    model = (os.getenv("OFFICE_L0_EMBEDDING_MODEL") or "").strip()
    if not base_url or not model:
        return None, ""
    api_key = (os.getenv("OFFICE_L0_EMBEDDING_API_KEY") or "").strip()
    try:
        timeout = float(
            os.getenv(
                "OFFICE_L0_EMBEDDING_TIMEOUT_SECONDS", str(DEFAULT_L0_TIMEOUT_SECONDS)
            )
        )
    except ValueError:
        timeout = DEFAULT_L0_TIMEOUT_SECONDS
    timeout = max(0.2, min(timeout, 15.0))
    endpoint = (
        base_url if base_url.endswith("/embeddings") else f"{base_url}/embeddings"
    )

    async def _embed(texts: list[str]) -> list[list[float]]:
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req_timeout = max(timeout, 12.0) if len(texts) > 8 else timeout
        pooled = maybe_shared_async_client(
            endpoint, trust_env=True, timeout=req_timeout
        )
        if pooled is not None:
            resp = await pooled.post(
                endpoint,
                headers=headers,
                json={"model": model, "input": texts},
                timeout=req_timeout,
            )
            resp.raise_for_status()
            payload = resp.json()
        else:
            async with httpx.AsyncClient(timeout=req_timeout) as client:
                resp = await client.post(
                    endpoint,
                    headers=headers,
                    json={"model": model, "input": texts},
                )
                resp.raise_for_status()
                payload = resp.json()
        items = sorted(payload["data"], key=lambda item: item["index"])
        return [list(item["embedding"]) for item in items]

    return _embed, f"{endpoint}:{model}"


class SemanticRouter:
    """L0 fast short-query router using standalone lightweight embeddings with TF-IDF fallback."""

    def __init__(
        self,
        routes: Mapping[str, Sequence[str]],
        *,
        threshold: float = DEFAULT_L0_THRESHOLD,
        max_query_len: int = DEFAULT_L0_MAX_QUERY_LEN,
        embed_fn: EmbedFn | None = None,
        cache_key: str = "",
        cache_dir: Path | None = None,
    ) -> None:
        self.threshold = float(threshold)
        self.max_query_len = int(max_query_len)
        self.labels: list[str] = []
        self.utterances: list[str] = []
        for label, examples in routes.items():
            for ex in examples:
                cleaned = (ex or "").strip()
                if cleaned:
                    self.labels.append(label)
                    self.utterances.append(cleaned)
        self._embed_fn = embed_fn
        self._cache_key = cache_key
        if cache_dir is not None:
            self._cache_dir: Path | None = cache_dir
        else:
            env_dir = (os.getenv("OFFICE_L0_CACHE_DIR") or "").strip()
            if env_dir:
                self._cache_dir = Path(env_dir)
            elif cache_key:
                self._cache_dir = (
                    Path(tempfile.gettempdir()) / "ai_agent_platform_l0_cache"
                )
            else:
                self._cache_dir = None
        self._anchor_matrix: list[list[float]] | None = None
        self._tfidf = _BigramTfidfIndex(self.labels, self.utterances)

    def _anchor_digest(self) -> str:
        payload = {
            "key": self._cache_key or "_default_",
            "utterances": self.utterances,
        }
        return hashlib.sha256(
            json.dumps(payload, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:24]

    def _cache_file(self) -> Path | None:
        if self._cache_dir is None or not self._cache_key:
            return None
        return self._cache_dir / f"l0_anchors_{self._anchor_digest()}.json"

    async def _ensure_anchors(self) -> list[list[float]] | None:
        if self._anchor_matrix is not None:
            return self._anchor_matrix
        if self._embed_fn is None or not self.utterances:
            return None

        # 进程内按 embedding_model/base_url + utterances 复用锚点向量，避免每次 get_agent 重算。
        process_key = self._anchor_digest() if self._cache_key else None
        if process_key is not None and process_key in _PROCESS_ANCHOR_CACHE:
            cached_vectors = _PROCESS_ANCHOR_CACHE[process_key]
            if len(cached_vectors) == len(self.utterances):
                self._anchor_matrix = cached_vectors
                return self._anchor_matrix

        cache_file = self._cache_file()
        if cache_file is not None and cache_file.is_file():
            try:
                loaded = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(loaded, list) and len(loaded) == len(self.utterances):
                    self._anchor_matrix = [_normalize_vector(v) for v in loaded]
                    if process_key is not None:
                        if len(_PROCESS_ANCHOR_CACHE) >= _PROCESS_ANCHOR_CACHE_MAX:
                            _PROCESS_ANCHOR_CACHE.clear()
                        _PROCESS_ANCHOR_CACHE[process_key] = self._anchor_matrix
                    return self._anchor_matrix
            except Exception:
                logger.warning("Failed to load cached L0 anchor vectors", exc_info=True)

        vectors = await self._embed_fn(list(self.utterances))
        if len(vectors) != len(self.utterances):
            raise ValueError("embedding count mismatch for L0 anchors")
        self._anchor_matrix = [_normalize_vector(v) for v in vectors]
        if process_key is not None:
            if len(_PROCESS_ANCHOR_CACHE) >= _PROCESS_ANCHOR_CACHE_MAX:
                _PROCESS_ANCHOR_CACHE.clear()
            _PROCESS_ANCHOR_CACHE[process_key] = self._anchor_matrix
        if cache_file is not None:
            try:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(json.dumps(self._anchor_matrix), encoding="utf-8")
            except Exception:
                logger.warning("Failed to write L0 anchor cache", exc_info=True)
        return self._anchor_matrix

    async def match(self, query: str) -> L0Match:
        cleaned = (query or "").strip()
        if not cleaned or len(cleaned) > self.max_query_len or not self.utterances:
            return L0Match(label=None, score=0.0, backend="skipped")

        compact = "".join(cleaned.lower().split())
        if self._tfidf.exact_map.get(compact) == "direct_reply":
            return L0Match(
                label="direct_reply",
                score=1.0,
                backend="exact" if self._embed_fn is not None else "tfidf_bigram",
                degraded=False,
            )

        if self._embed_fn is not None:
            try:
                matrix = await self._ensure_anchors()
                if matrix:
                    q_vecs = await self._embed_fn([cleaned])
                    if not q_vecs:
                        raise ValueError("empty query embedding")
                    q_norm = _normalize_vector(q_vecs[0])
                    best_idx = -1
                    best_score = -1.0
                    for idx, anchor in enumerate(matrix):
                        score = _dot(anchor, q_norm)
                        if score > best_score:
                            best_score = score
                            best_idx = idx
                    label = (
                        self.labels[best_idx]
                        if best_idx >= 0 and best_score >= self.threshold
                        else None
                    )
                    return L0Match(
                        label=label,
                        score=max(0.0, best_score),
                        backend="embedding",
                        degraded=False,
                    )
            except Exception as exc:
                logger.warning(
                    "L0 embedding backend failed; degrading to lexical Bigram TF-IDF: %r",
                    exc,
                )
                label, score = self._tfidf.match(cleaned)
                return L0Match(
                    label=label if score >= self.threshold else None,
                    score=score,
                    backend="tfidf_bigram",
                    degraded=True,
                )

        label, score = self._tfidf.match(cleaned)
        return L0Match(
            label=label if score >= self.threshold else None,
            score=score,
            backend="tfidf_bigram",
            degraded=False,
        )


def _message_text(msg: BaseMessage) -> str:
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            block.get("text", "")
            for block in content
            if isinstance(block, Mapping) and isinstance(block.get("text"), str)
        )
    return str(content or "")


def _bind_json_mode(model: Any) -> tuple[Any, bool]:
    """Attach JSON object response_format when the model client supports it."""
    fmt = {"type": "json_object"}
    with_fmt = getattr(model, "with_response_format", None)
    if callable(with_fmt):
        return with_fmt(fmt), True
    from langchain_deepseek import ChatDeepSeek
    from langchain_openai import ChatOpenAI

    if isinstance(model, (ChatOpenAI, ChatDeepSeek)):
        return model.bind(response_format=fmt), True
    return model, False


def _is_response_format_unsupported(exc: Exception) -> bool:
    text = f"{exc} {getattr(exc, 'code', '')}".lower()
    return "response_format" in text or "unsupported_parameter" in text


async def invoke_structured_with_repair(
    model: Any,
    messages: list[BaseMessage],
    schema: type[Any],
    *,
    max_repairs: int = 2,
) -> Any:
    """Invoke a chat model and parse/repair a single JSON object matching Pydantic schema."""
    adapter = SchemaAdapter(schema)
    convo = list(messages)
    active_model, used_json = _bind_json_mode(model)
    last_errors: list[dict[str, str]] = []
    for attempt in range(max_repairs + 1):
        try:
            try:
                response = await active_model.ainvoke(
                    convo,
                    config={"tags": ["nostream", "langsmith:nostream"]},
                )
            except TypeError:
                response = await active_model.ainvoke(convo)
        except Exception as exc:
            if not (used_json and _is_response_format_unsupported(exc)):
                raise
            logger.warning(
                "Structured JSON response_format unsupported for %s; falling back: %s",
                schema.__name__,
                str(exc)[:200],
            )
            active_model = model
            used_json = False
            try:
                response = await active_model.ainvoke(
                    convo,
                    config={"tags": ["nostream", "langsmith:nostream"]},
                )
            except TypeError:
                response = await active_model.ainvoke(convo)
        raw_text = _message_text(response)
        try:
            return adapter.validate(raw_text)
        except Exception as exc:
            from runtime_service.middlewares.structured_output_guard import (
                format_validation_errors,
            )

            last_errors = format_validation_errors(exc)
            logger.warning(
                "Structured output validation failed for %s (attempt=%d/%d): errors=%s raw_head=%r",
                schema.__name__,
                attempt + 1,
                max_repairs + 1,
                json.dumps(last_errors, ensure_ascii=False)[:400],
                raw_text[:240],
            )
            if attempt >= max_repairs:
                raise ValueError(
                    f"Structured output validation failed for {schema.__name__}: {last_errors}"
                ) from exc
            convo.append(
                response
                if isinstance(response, BaseMessage)
                else AIMessage(content=raw_text)
            )
            convo.append(
                HumanMessage(
                    content=(
                        "上一次输出未通过 JSON Schema 校验，请仅输出一个合法 JSON 对象：\n"
                        f"校验错误：{json.dumps(last_errors, ensure_ascii=False)}\n"
                        f"字段定义：\n{adapter.field_summary()}"
                    )
                )
            )
    raise AssertionError("unreachable")


_L1_SYSTEM_PROMPT = """你是企业智能办公助手的 L1 轻量分诊器。请严格输出一个 JSON 对象，评估用户请求复杂度并改写检索表达：

规则：
1. 若用户只是纯寒暄/致谢、询问对话历史回顾或无需调用办公工具的通用对话，设 direct_reply_allowed=true, is_multi_intent=false, needs_deep_reasoning=false。
2. 仅当请求能在【单个只读工具】内【一次直接完成】（例如直接按已提供的关键词查公司制度、查项目列表、查收件箱），才允许走 L1 单域直达（is_multi_intent=false, needs_deep_reasoning=false），并填写 target_domain、tool_name、args、semantic_query、keywords。
3. 只要满足以下任一条件，必须设 is_multi_intent=true 或 needs_deep_reasoning=true 以升级到 L2 规划器：
   - 涉及多个部门/域或多人（例如同时查“李明和张伟”）；
   - 目标工具所需的关键 ID/邮箱尚未在消息中提供，需要先查人再查业务（例如用户问“查李明的年假还剩几天/资产”，需先 `lookup_employee` 获取 `emp_id` 再查 `query_hr_balance_and_assets`，严禁只做前半段查询就交差！）；
   - 涉及写操作（发邮件/改台账/提审批/保存纪要/约会/导出文档/提工单）或规则比对/风险排查。
4. 涉及公司制度、审批门槛、休假/报销/安全红线时，必须设 require_kb_grounding=true。
5. args 中的参数键名必须严格对照目录 required=[...]（如 lookup_employee 必须传 {"query": "..."}）。
6. 多域任务或升级 L2 时，target_domain 必须省略或填 null（严禁输出 "multi_domain" 等非目录枚举值）；严格只输出单个合法 JSON 对象。"""


async def classify_l1(
    flash_model: Any,
    user_query: str,
    history: Sequence[BaseMessage],
    registry: DomainRegistry,
    *,
    summary: str = "",
    working_memory: Mapping[str, Any] | None = None,
) -> L1Decision:
    """Run L1 Flash structured triage; falls back safely to L2 escalation on parse failure."""
    adapter = SchemaAdapter(L1Decision)
    catalog_text = registry.describe_catalog()
    sys_msg = SystemMessage(
        content=(
            f"{_L1_SYSTEM_PROMPT}\n\n"
            f"可用垂直域与工具目录：\n{catalog_text}\n\n"
            f"输出字段契约：\n{adapter.field_summary()}"
        )
    )
    prompt_messages = build_office_model_messages(
        sys_msg,
        history,
        user_query=user_query,
        summary=summary,
        working_memory=working_memory,
        max_recent=6,
    )
    try:
        return await invoke_structured_with_repair(
            flash_model, prompt_messages, L1Decision, max_repairs=2
        )
    except Exception as exc:
        logger.warning("L1 classification failed, escalating to L2: %s", exc)
        return L1Decision(
            is_multi_intent=True,
            needs_deep_reasoning=True,
            semantic_query=user_query,
        )


def should_escalate_to_l2(decision: L1Decision, registry: DomainRegistry) -> bool:
    """Return True when L1 decision must escalate to L2 Pro DAG planner."""
    if decision.direct_reply_allowed and not decision.is_multi_intent:
        return False
    if decision.is_multi_intent or decision.needs_deep_reasoning:
        return True
    if decision.target_domain is None or not decision.tool_name:
        return True
    spec = registry.get_tool(decision.tool_name)
    if spec is None or spec.domain != decision.target_domain:
        return True
    if spec.action_kind == "write":
        return True
    return False


def build_single_task_plan(
    decision: L1Decision,
    user_query: str,
) -> ExecutionPlan:
    """Build a single-node read ExecutionPlan from an accepted L1 fast-path decision."""
    assert decision.target_domain is not None and decision.tool_name is not None
    args = dict(decision.args)
    if decision.target_domain == "knowledge":
        args.setdefault("mode", "naive")
        args.setdefault("top_k", 8)
    return ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain=decision.target_domain,
                tool_name=decision.tool_name,
                action_kind="read",
                args=args,
                semantic_query=decision.semantic_query or user_query,
                keywords=list(decision.keywords)[:6],
                depends_on=[],
                rationale="L1 fast-path single-domain read",
            )
        ],
        require_kb_grounding=decision.require_kb_grounding
        or decision.target_domain == "knowledge",
        summary_goal=decision.semantic_query or user_query[:200],
    )


def build_l0_routes(registry: DomainRegistry) -> dict[str, tuple[str, ...]]:
    """Combine direct-reply anchors with registered domain utterances."""
    routes: dict[str, tuple[str, ...]] = {
        "direct_reply": DEFAULT_DIRECT_REPLY_UTTERANCES,
    }
    routes.update(registry.l0_routes())
    return routes
