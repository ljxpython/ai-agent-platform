import pytest

from runtime_service.runtime import (
    RuntimeResolutionError,
    parse_runtime_context,
    runtime_context_hash,
)
from runtime_service.services.dearflow_agent.modes import apply_reasoning, resolve_mode


def test_context_mode_is_signed_and_legacy_is_stable():
    assert runtime_context_hash({}) == runtime_context_hash({"execution_mode": None})
    assert (
        len(
            {
                runtime_context_hash({"execution_mode": mode})
                for mode in ("flash", "standard", "pro", "ultra")
            }
        )
        == 4
    )
    assert runtime_context_hash({}) != runtime_context_hash(
        {"execution_mode": "standard"}
    )
    for value in ("unknown", [], True, 1):
        with pytest.raises(RuntimeResolutionError):
            parse_runtime_context({"execution_mode": value})
    with pytest.raises(RuntimeResolutionError):
        resolve_mode("unknown")


def test_reasoning_configuration_does_not_mutate_model():
    from langchain_deepseek import ChatDeepSeek

    original = ChatDeepSeek(
        model="DeepSeek-V4-Flash", api_key="test", base_url="http://localhost"
    )
    flash, flash_info = apply_reasoning(original, resolve_mode("flash"))
    pro, _ = apply_reasoning(original, resolve_mode("pro"))
    assert original.extra_body is None
    assert flash.extra_body["thinking"]["type"] == "disabled"
    assert pro.extra_body["thinking"]["type"] == "enabled"
    assert flash_info["reasoning"]["thinking"]["type"] == "disabled"
    configured = original.model_copy(
        update={"extra_body": {"private_extension": "not-for-tracing"}}
    )
    updated, info = apply_reasoning(configured, resolve_mode("pro"))
    assert updated.extra_body["private_extension"] == "not-for-tracing"
    assert "private_extension" not in info["reasoning"]
    assert resolve_mode("ultra").delegation and resolve_mode("pro").delegation


def test_reasoning_configuration_supports_openai_compatible_deepseek_v4():
    from runtime_service.runtime.modeling import ChatOpenAIWithReasoning

    original = ChatOpenAIWithReasoning(
        model="deepseek-v4.1-flash",
        api_key="test",
        base_url="http://localhost:8000/v1",
    )
    flash, flash_info = apply_reasoning(original, resolve_mode("flash"))
    pro, pro_info = apply_reasoning(original, resolve_mode("pro"))
    std, std_info = apply_reasoning(original, resolve_mode("standard"))

    assert original.extra_body is None
    assert flash.extra_body == {"thinking": {"type": "disabled"}}
    assert flash_info["reasoning"] == {"thinking": {"type": "disabled"}}
    assert pro.extra_body == {
        "thinking": {"type": "enabled"},
        "reasoning_effort": "medium",
    }
    assert pro_info["reasoning"]["thinking"]["type"] == "enabled"
    # standard mode now explicitly disables thinking instead of leaving model_default on
    assert std.extra_body == {"thinking": {"type": "disabled"}}
    assert std_info == {"reasoning": {"thinking": {"type": "disabled"}}}

    glm = ChatOpenAIWithReasoning(
        model="glm-5.3", api_key="test", base_url="http://localhost:8000/v1"
    )
    glm_std, _ = apply_reasoning(glm, resolve_mode("standard"))
    glm_pro, _ = apply_reasoning(glm, resolve_mode("pro"))
    assert glm_std.extra_body == {"thinking": {"type": "disabled"}}
    assert glm_pro.extra_body == {"thinking": {"type": "enabled"}}

    qwen = ChatOpenAIWithReasoning(
        model="qwen3.8-max", api_key="test", base_url="http://localhost:8000/v1"
    )
    qwen_std, _ = apply_reasoning(qwen, resolve_mode("standard"))
    qwen_ultra, _ = apply_reasoning(qwen, resolve_mode("ultra"))
    assert qwen_std.extra_body == {"enable_thinking": False}
    assert qwen_ultra.extra_body == {"enable_thinking": True}

    kimi = ChatOpenAIWithReasoning(
        model="kimi-k3", api_key="test", base_url="http://localhost:8000/v1"
    )
    kimi_std, kimi_info = apply_reasoning(kimi, resolve_mode("standard"))
    assert kimi_std is kimi
    assert kimi_info["reason"] == "model_reasoning_control_not_supported"
