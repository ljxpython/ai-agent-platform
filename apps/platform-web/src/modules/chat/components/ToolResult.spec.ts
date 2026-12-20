import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import ToolResult from "./ToolResult.vue";
import type { ToolItem } from "../transcript";

describe("ToolResult.vue", () => {
  it("renders write_todos with humanized title and subtitle", () => {
    const tool: ToolItem = {
      key: "todo-tool-1",
      id: "call-todo-1",
      name: "write_todos",
      input: {
        todos: [
          { content: "读取 report.py 分析缺陷", status: "in_progress" },
          { content: "修复计算逻辑", status: "pending" },
          { content: "执行测试验证", status: "completed" },
        ],
      },
      output: undefined,
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
        },
      },
    });

    expect(wrapper.text()).toContain("更新任务清单");
    expect(wrapper.text()).toContain("· 共 3 项");
    expect(wrapper.text()).toContain("已返回");
  });

  it("expands to render structured todo list and emits inspect for task board", async () => {
    const tool: ToolItem = {
      key: "todo-tool-2",
      id: "call-todo-2",
      name: "write_todos",
      input: [
        { content: "定位缺陷", status: "in_progress" },
        { content: "提交修复", status: "pending" },
      ],
      output: undefined,
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
        },
      },
    });

    // 初始折叠
    expect(wrapper.text()).not.toContain("待办计划 · 共 2 项");

    // 点击展开
    const toggleButton = wrapper.find("button");
    await toggleButton.trigger("click");

    expect(wrapper.text()).toContain("待办计划 · 共 2 项");
    expect(wrapper.text()).toContain("定位缺陷");
    expect(wrapper.text()).toContain("进行中");
    expect(wrapper.text()).toContain("提交修复");
    expect(wrapper.text()).toContain("待处理");

    // 检查在详情面板查看任务看板按钮
    const inspectBtn = wrapper.find(".pw-table-tool-button");
    expect(inspectBtn.exists()).toBe(true);
    expect(inspectBtn.text()).toContain("在详情面板查看任务看板 →");

    await inspectBtn.trigger("click");
    expect(wrapper.emitted("inspect")).toBeTruthy();
    expect(wrapper.emitted("inspect")![0]).toEqual([tool]);
  });

  it("renders parse_document warnings with humanized localized messages", async () => {
    const tool: ToolItem = {
      key: "doc-tool-1",
      id: "call-doc-1",
      name: "parse_document",
      input: {
        file_path: "/workspace/uploads/contract.pdf",
        query: "付款条件",
      },
      output: JSON.stringify({
        version: 1,
        pages: 2,
        format: "pdf",
        matched_pages: [],
        chunks: [],
        text: "",
        truncated: false,
        warnings: ["no_query_match_in_selected_range"],
      }),
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    expect(wrapper.text()).toContain("解析文档");
    expect(wrapper.text()).toContain("contract.pdf");

    // 点击展开
    const toggleButton = wrapper.find("button");
    await toggleButton.trigger("click");

    expect(wrapper.text()).toContain(
      '在指定页码范围内未匹配到关键词 "付款条件"',
    );
  });

  it("renders generated image only once when both output text and artifact contain the same image path", async () => {
    const imagePath =
      "/workspace/generated/29e6f9b9523246afba17dcc8b17f2747.png";
    const tool: ToolItem = {
      key: "img-tool-1",
      id: "call-img-1",
      name: "edit_image",
      input: {
        image_path: "/workspace/uploads/original.png",
        prompt: "添加迪迦奥特曼",
      },
      output: imagePath,
      artifact: {
        runtime_images: [
          {
            version: 1,
            path: imagePath,
            mime_type: "image/png",
            size_bytes: 1024,
            sha256: "0".repeat(64),
          },
        ],
      },
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          BaseIcon: true,
          ThreadImage: {
            template:
              '<div class="stub-thread-image" :data-path="imageRef?.path">image</div>',
            props: ["imageRef"],
          },
        },
      },
    });

    expect(wrapper.text()).toContain("图像编辑/图生图");
    expect(wrapper.text()).toContain(`· 产物: ${imagePath}`);

    // 点击展开
    const toggleButton = wrapper.find("button");
    await toggleButton.trigger("click");

    // 关键断言：卡片展开后，ThreadImage 只被渲染恰好 1 次，坚决杜绝双重渲染
    const renderedImages = wrapper.findAll(".stub-thread-image");
    expect(renderedImages.length).toBe(1);
    expect(renderedImages[0].attributes("data-path")).toBe(imagePath);
  });

  it("renders image via fallback runtimeImages section when output is plain text without image path", async () => {
    const imagePath = "/workspace/generated/fallback.png";
    const tool: ToolItem = {
      key: "img-tool-2",
      id: "call-img-2",
      name: "generate_image",
      input: { prompt: "画一只可爱的猫" },
      output: "已成功执行生图操作",
      artifact: {
        runtime_images: [
          {
            version: 1,
            path: imagePath,
            mime_type: "image/png",
            size_bytes: 1024,
            sha256: "0".repeat(64),
          },
        ],
      },
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          BaseIcon: true,
          ThreadImage: {
            template:
              '<div class="stub-thread-image" :data-path="imageRef?.path">image</div>',
            props: ["imageRef"],
          },
        },
      },
    });

    // 点击展开
    const toggleButton = wrapper.find("button");
    await toggleButton.trigger("click");

    const renderedImages = wrapper.findAll(".stub-thread-image");
    expect(renderedImages.length).toBe(1);
    expect(renderedImages[0].attributes("data-path")).toBe(imagePath);
  });

  it("renders '正在生成参数 · 已生成 1.5k 字符' during streamingInput and switches to '执行中' when executing", async () => {
    const streamingTool: ToolItem = {
      key: "write-tool-1",
      id: "call-write-1",
      name: "write_file",
      input: {
        path: "/workspace/outputs/report.md",
        content: "# 综合报告\n" + "内容段落".repeat(380),
      },
      status: "running",
      streamingInput: true,
      streamingChars: 1526,
    };

    const wrapper = mount(ToolResult, {
      props: { tool: streamingTool },
      global: {
        stubs: {
          SubagentCard: true,
          BaseIcon: true,
          MessageContent: true,
        },
      },
    });

    expect(wrapper.text()).toContain("write_file");
    expect(wrapper.text()).toContain("report.md");
    expect(wrapper.text()).toContain("正在生成参数 · 已生成 1.5k 字符");

    // 展开后应显示正在流式生成写入内容预览
    await wrapper.find("button").trigger("click");
    expect(wrapper.text()).toContain("正在流式生成写入内容");

    // 切换为工具执行阶段（streamingInput: false）
    await wrapper.setProps({
      tool: {
        ...streamingTool,
        streamingInput: false,
        streamingChars: undefined,
      },
    });
    expect(wrapper.text()).toContain("执行中");
    expect(wrapper.text()).not.toContain("正在生成参数");
  });

  it("renders structured tool error with summary and recovery tag badge in collapsed bar and formatted json on expand", async () => {
    const rawJson = JSON.stringify({
      status: "error",
      code: "tool.invalid_input",
      error: "工具输入不符合要求，请修正参数后继续。",
      recovery: "correct_input",
    });

    const tool: ToolItem = {
      key: "error-tool-1",
      id: "call-err-1",
      name: "search_web",
      input: { query: "" },
      output: rawJson,
      status: "error",
      error: undefined, // 模拟真实 SDK 中 call.error 为 undefined 的场景
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    // 折叠态：应显示失败状态、中文错误摘要和 Tag 徽章
    expect(wrapper.text()).toContain("失败");
    expect(wrapper.text()).toContain("工具输入不符合要求，请修正参数后继续。");
    expect(wrapper.text()).toContain("可修正参数");

    // 点击展开
    await wrapper.find("button").trigger("click");
    expect(wrapper.text()).toContain("结果");
    // 展开后应包含只读格式化 JSON 代码块
    const pre = wrapper.find(".pw-tool-error-output");
    expect(pre.exists()).toBe(true);
    expect(pre.text()).toContain('"code": "tool.invalid_input"');
    expect(pre.text()).toContain('"recovery": "correct_input"');
  });

  it("unpacks MCP content blocks array error and renders choose_alternative tag badge", async () => {
    const tool: ToolItem = {
      key: "mcp-err-1",
      id: "call-mcp-1",
      name: "generate_bar_chart",
      input: { data: [] },
      output: [
        {
          type: "text",
          text: JSON.stringify({
            status: "error",
            code: "tool.upstream_unavailable",
            error: "图表渲染服务不可用，请换用折线图",
            recovery: "choose_alternative",
          }),
        },
      ],
      status: "error",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    expect(wrapper.text()).toContain("失败");
    expect(wrapper.text()).toContain("图表渲染服务不可用，请换用折线图");
    expect(wrapper.text()).toContain("可选择其他方式");
  });

  it("renders non-JSON plain text error and shows pre block on expand", async () => {
    const plainError = "Error: file not found: /workspace/main.py";
    const tool: ToolItem = {
      key: "plain-err-1",
      id: "call-plain-1",
      name: "read_file",
      input: { path: "/workspace/main.py" },
      output: plainError,
      status: "error",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    expect(wrapper.text()).toContain("失败");
    expect(wrapper.text()).toContain(plainError);

    // 展开后验证
    await wrapper.find("button").trigger("click");
    expect(wrapper.find(".pw-tool-error-output").text()).toContain(plainError);
  });

  it("handles unknown outcome error without duplicate conflicting warning banners", async () => {
    const tool: ToolItem = {
      key: "unknown-err-1",
      id: "call-unknown-1",
      name: "generate_image",
      input: { prompt: "山水画" },
      output: JSON.stringify({
        status: "unknown",
        task_id: "task-img-999",
        error: "生成任务终态未知，远程超时",
        recovery: "do_not_repeat",
      }),
      status: "error",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    // 折叠态：摘要与 Tag 徽章
    expect(wrapper.text()).toContain("生成任务终态未知，远程超时");
    expect(wrapper.text()).toContain("先核对结果");

    // 点击展开：包含专用黄色告警框与 task_id
    await wrapper.find("button").trigger("click");
    expect(wrapper.text()).toContain("生成任务终态未知 (unknown)");
    expect(wrapper.text()).toContain("task-img-999");
    expect(wrapper.text()).toContain("切勿盲目重复点击生成");
  });

  it("renders parse_document error with highest priority when tool.status is error", async () => {
    const tool: ToolItem = {
      key: "doc-err-1",
      id: "call-doc-err-1",
      name: "parse_document",
      input: { file_path: "/workspace/uploads/corrupted.docx" },
      output: JSON.stringify({
        error: "invalid_document",
        message: "文档结构损坏，无法解析 OOXML 容器",
      }),
      status: "error",
      error: "文档结构损坏，无法解析 OOXML 容器",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    // 展开状态
    await wrapper.find("button").trigger("click");
    expect(wrapper.text()).toContain("文档结构损坏，无法解析 OOXML 容器");
    // 确保没有渲染正常的空成功卡片（如“共 0 页”）
    expect(wrapper.text()).not.toContain("共 0 个段落");
    expect(wrapper.text()).not.toContain("共 0 页");
  });

  it("renders DOCX with sections, matched_sections, truncation and next_read suggestion", async () => {
    const tool: ToolItem = {
      key: "doc-docx-1",
      id: "call-docx-1",
      name: "parse_document",
      input: { file_path: "/workspace/uploads/方案.docx", query: "交付" },
      output: JSON.stringify({
        version: 1,
        format: "docx",
        sections: 45,
        read_range: [1, 20],
        matched_sections: [2],
        chunks: [{ section: 2, char_offset: 0, text: "交付时间为周五。" }],
        text: "交付时间为周五。",
        truncated: true,
        warnings: ["docx_body_only", "docx_table_structure_flattened"],
        next_read: {
          file_path: "/workspace/uploads/方案.docx",
          query: "交付",
          read_options: { section_start: 21 },
        },
      }),
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    // 副标题包含段落号
    expect(wrapper.text()).toContain("方案.docx (第 2 段)");

    await wrapper.find("button").trigger("click");
    expect(wrapper.text()).toContain("共 45 个段落/表格");
    expect(wrapper.text()).toContain("已命中第 2 段");
    expect(wrapper.text()).toContain("可继续指定 section_start 和 section_end");
    expect(wrapper.text()).toContain("建议续读参数：section_start = 21");
    expect(wrapper.text()).toContain("已读取正文，页眉页脚等未包含");
    expect(wrapper.text()).toContain("表格结构可能简化");
    expect(wrapper.text()).toContain("第 2 段");
    expect(wrapper.text()).toContain("偏移量: 0");
    expect(wrapper.text()).toContain("交付时间为周五。");
  });

  it("renders PPTX with slides count, matched slides, and slide chunks", async () => {
    const tool: ToolItem = {
      key: "doc-pptx-1",
      id: "call-pptx-1",
      name: "parse_document",
      input: { file_path: "/workspace/uploads/汇报.pptx" },
      output: JSON.stringify({
        version: 1,
        format: "pptx",
        pages: 12,
        read_range: [1, 5],
        matched_pages: [1, 3],
        chunks: [{ page: 1, char_offset: 0, text: "季度架构总结汇报" }],
        text: "季度架构总结汇报",
        truncated: true,
        warnings: ["presentation_text_only"],
        next_read: {
          file_path: "/workspace/uploads/汇报.pptx",
          read_options: { page_start: 6 },
        },
      }),
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    expect(wrapper.text()).toContain("汇报.pptx (第 1、3 张幻灯片)");

    await wrapper.find("button").trigger("click");
    expect(wrapper.text()).toContain("共 12 张幻灯片");
    expect(wrapper.text()).toContain("已命中第 1、3 张幻灯片");
    expect(wrapper.text()).toContain(
      "可继续指定 page_start 和 page_end 查询后续幻灯片",
    );
    expect(wrapper.text()).toContain("建议续读参数：page_start = 6");
    expect(wrapper.text()).toContain("仅读取幻灯片文本，图片与动画未解析");
    expect(wrapper.text()).toContain("第 1 张幻灯片");
  });

  it("formats all document warnings and desensitizes unknown warnings", async () => {
    const tool: ToolItem = {
      key: "doc-warn-1",
      id: "call-doc-warn-1",
      name: "parse_document",
      input: { file_path: "/workspace/uploads/test.docx" },
      output: JSON.stringify({
        version: 1,
        format: "docx",
        sections: 10,
        text: "内容",
        truncated: false,
        warnings: [
          "slide_3_no_text_layer_ocr_required",
          "document_no_text",
          "external_relationship_ignored",
          "use_data_analysis_skill_in_sandbox",
          "suspicious_internal_path_disclosure_error",
        ],
      }),
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    await wrapper.find("button").trigger("click");
    expect(wrapper.text()).toContain("第 3 张幻灯片无可读取文本");
    expect(wrapper.text()).toContain("文档内没有可读取的文本内容");
    expect(wrapper.text()).toContain("外部链接已忽略");
    expect(wrapper.text()).toContain("该表格交由数据分析工具读取");
    // 未知 warning 脱敏
    expect(wrapper.text()).toContain("文档读取提示：存在未识别的格式限制");
    expect(wrapper.text()).not.toContain(
      "suspicious_internal_path_disclosure_error",
    );
  });

  it("renders large tool output preview and suppresses inspect button for virtual large result paths", async () => {
    const previewContent =
      "Tool result too large, the result of this tool call budget-large was saved in the filesystem at this path: /large_tool_results/3afa3b3de3c839f459926cc015a69943cfcc546bc0c130f85f723448292901b0/budget-large\n\nHere is a preview...";

    const tool: ToolItem = {
      key: "virtual-read-1",
      id: "call-read-1",
      name: "read_file",
      input: {
        file_path:
          "/large_tool_results/3afa3b3de3c839f459926cc015a69943cfcc546bc0c130f85f723448292901b0/budget-large",
      },
      output: previewContent,
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    await wrapper.find("button").trigger("click");
    // 虚拟路径下绝对不渲染在详情面板查看按钮
    expect(wrapper.find(".pw-table-tool-button").exists()).toBe(false);
    // 显示虚拟大结果文件提示
    expect(wrapper.text()).toContain("虚拟大结果文件 · 仅供模型按需回读");
  });

  it("preserves evidence sources and artifacts when text result is offloaded as plain text", async () => {
    const offloadedContent =
      "Tool result too large, saved at /large_tool_results/abc/call-1";

    const tool: ToolItem = {
      key: "evidence-tool-1",
      id: "call-ev-1",
      name: "search_web",
      input: { query: "AI 架构" },
      output: offloadedContent, // 纯文本，非 JSON
      artifact: {
        sources: [
          {
            title: "架构设计论文",
            source_url: "https://example.com/paper.pdf",
            kind: "full_text",
            content_hash: "hash123456",
            preview: "这是抓取的正文预览证据",
          },
        ],
      },
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    await wrapper.find("button").trigger("click");
    // 即使 output 无法 JSON.parse，依靠 artifact.sources 依然能展示证据来源
    expect(wrapper.text()).toContain("核实的证据来源 · 共 1 条");
    const sourcesToggle = wrapper
      .findAll(".cursor-pointer")
      .find((el) => el.text().includes("核实的证据来源"));
    if (sourcesToggle) {
      await sourcesToggle.trigger("click");
      expect(wrapper.text()).toContain("架构设计论文");
    }
  });

  it("renders structured subagent_steps timeline when result carries subagent_steps", async () => {
    const tool: ToolItem = {
      key: "sub-steps-1",
      id: "call-sub-steps-1",
      name: "run_contract_audit",
      input: { contract_id: "CTR-CLOUD-2026" },
      output: JSON.stringify({
        task_id: "t1",
        domain: "contract_audit",
        mode: "subagent",
        status: "ok",
        summary: "识别 2 条高危违约修订",
        subagent_steps: [
          {
            tool: "diff_contract_versions",
            status: "ok",
            summary: "7.3 赔偿下调",
          },
          {
            tool: "verify_clause_compliance",
            status: "error",
            summary: "违反 LAW-RED-04",
          },
        ],
      }),
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    await wrapper.find("button").trigger("click");
    const panel = wrapper.find('[data-testid="tool-subagent-steps"]');
    expect(panel.exists()).toBe(true);
    expect(panel.text()).toContain("contract_audit");
    expect(panel.text()).toContain("共 2 步");
    expect(panel.text()).toContain("diff_contract_versions");
    expect(panel.text()).toContain("verify_clause_compliance");
    expect(panel.text()).toContain("违反 LAW-RED-04");
  });

  it("renders all 15 subagent_steps without outer max-h-96 clipping", async () => {
    const steps = Array.from({ length: 15 }, (_, idx) => ({
      tool: `step_tool_${idx + 1}`,
      status: "ok",
      summary: `步骤 ${idx + 1} 结果`,
    }));
    const tool: ToolItem = {
      key: "sub-steps-15",
      id: "call-sub-steps-15",
      name: "run_contract_audit",
      input: { contract_id: "CTR-CLOUD-2026" },
      output: JSON.stringify({
        task_id: "t1",
        domain: "contract_audit",
        mode: "subagent",
        status: "ok",
        summary: "共 15 步执行完成",
        subagent_steps: steps,
      }),
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    await wrapper.find("button").trigger("click");
    const panel = wrapper.find('[data-testid="tool-subagent-steps"]');
    expect(panel.exists()).toBe(true);
    expect(panel.text()).toContain("共 15 步");
    expect(panel.text()).toContain("#15");
    expect(panel.text()).toContain("step_tool_15");
    expect(
      wrapper
        .findAll(".max-h-96")
        .filter((el) =>
          el.find('[data-testid="tool-subagent-steps"]').exists(),
        ),
    ).toHaveLength(0);
  });

  it("renders expandable args & output inside subagent_steps and normalizes legacy subagent sources", async () => {
    const tool: ToolItem = {
      key: "sub-steps-detail-1",
      id: "call-sub-detail-1",
      name: "run_contract_audit",
      input: { contract_id: "CTR-CLOUD-2026" },
      output: JSON.stringify({
        task_id: "t1",
        domain: "contract_audit",
        mode: "subagent",
        status: "ok",
        summary: "核查完成",
        sources: [
          {
            type: "diff",
            ref: "diff_contract_versions(CTR-CLOUD-2026, v2→v3)",
            detail: "changed_count=3",
          },
          {
            type: "redline",
            ref: "search_legal_redlines(赔偿 红线)",
            detail: "LAW-RED-04 / LAW-RED-09",
          },
        ],
        subagent_steps: [
          {
            call_id: "call_1",
            tool: "diff_contract_versions",
            status: "ok",
            args: {
              contract_id: "CTR-CLOUD-2026",
              base_version: "v2",
              target_version: "v3",
            },
            preview: '{"status":"ok","changed_count":3}',
            output: JSON.stringify({
              status: "ok",
              changed_count: 3,
              diffs: [{ section_no: "7.3", change: "200万 -> 20万" }],
            }),
          },
        ],
      }),
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    await wrapper.find("button").trigger("click");
    const stepDetails = wrapper.find(
      '[data-testid="tool-subagent-steps"] details',
    );
    expect(stepDetails.exists()).toBe(true);
    expect(stepDetails.text()).toContain("调用参数");
    expect(stepDetails.text()).toContain("返回内容");
    expect(stepDetails.text()).toContain('"base_version": "v2"');
    expect(stepDetails.text()).toContain('"section_no": "7.3"');

    // Expand sources section and verify normalized ref/detail render instead of "未知来源"
    const sourcesToggle = wrapper
      .findAll(".cursor-pointer")
      .find((el) => el.text().includes("核实的证据来源"));
    expect(sourcesToggle).toBeTruthy();
    await sourcesToggle!.trigger("click");
    expect(wrapper.text()).not.toContain("未知来源");
    expect(wrapper.text()).toContain("版本比对");
    expect(wrapper.text()).toContain("法务红线");
    expect(wrapper.text()).toContain(
      "diff_contract_versions(CTR-CLOUD-2026, v2→v3)",
    );
    expect(wrapper.text()).toContain("changed_count=3");
    expect(wrapper.text()).toContain("内部核查凭据");
  });

  it("backfills concrete evidence preview from facts and subagent_steps when source only carries source_ref & title", async () => {
    const tool: ToolItem = {
      key: "sub-sources-backfill-1",
      id: "call-sub-backfill-1",
      name: "run_contract_audit",
      input: { contract_id: "CTR-CLOUD-2026" },
      output: JSON.stringify({
        task_id: "t1",
        domain: "contract_audit",
        mode: "subagent",
        status: "ok",
        summary: "核查完成",
        facts: [
          {
            entity_id: "CTR-CLOUD-2026",
            field: "v3#7.3 数据出境赔偿上限",
            value: "旧值 v2：200万元；新值 v3：20万元，违反 LAW-RED-04。",
            source_ref: "v3#7.3",
          },
        ],
        sources: [
          {
            source_ref: "v3#7.3",
            title: "v3 第7.3条 数据出境赔偿上限",
            kind: "subagent_fact",
          },
          {
            source_ref: "LAW-RED-09",
            title: "法务红线 LAW-RED-09 禁止无审批次级转包",
            kind: "subagent_fact",
          },
        ],
        subagent_steps: [
          {
            tool: "search_legal_redlines",
            status: "ok",
            output: JSON.stringify({
              status: "ok",
              redlines: [
                {
                  redline_id: "LAW-RED-09",
                  rule_text: "严禁供应商单方次级转包任何云服务或数据处理责任",
                },
              ],
            }),
          },
        ],
      }),
      status: "finished",
    };

    const wrapper = mount(ToolResult, {
      props: { tool },
      global: {
        stubs: {
          SubagentCard: true,
          MessageContent: true,
          BaseIcon: true,
        },
      },
    });

    await wrapper.find("button").trigger("click");
    const sourcesToggle = wrapper
      .findAll(".cursor-pointer")
      .find((el) => el.text().includes("核实的证据来源"));
    expect(sourcesToggle).toBeTruthy();
    await sourcesToggle!.trigger("click");
    expect(wrapper.text()).toContain("旧值 v2：200万元；新值 v3：20万元");
    expect(wrapper.text()).toContain(
      "严禁供应商单方次级转包任何云服务或数据处理责任",
    );
    expect(wrapper.text()).toContain("LAW-RED-09");
  });
});
