"""Deterministic enterprise seed data aligned with the 6 enterprise policy documents."""

from __future__ import annotations

import json
import sqlite3

SEED_VERSION = "v2"

POLICY_DOC_TITLES = (
    "01_组织职级与分级授权审批矩阵（DOA）.md",
    "02_研发项目分级与变更管理规范.md",
    "03_差旅费用与日常报销管理办法.md",
    "04_考勤休假与项目封网期管理制度.md",
    "05_信息安全、会议纪要与对外沟通红线.md",
    "06_IT资产借用与会议室资源调度细则.md",
)

EMPLOYEES_SEED = [
    (
        "EMP-1001",
        "李明",
        "liming@acmecorp.example",
        "研发中心-支付架构组",
        "P6 高级后端工程师",
        "EMP-1002",
        10.5,
        json.dumps(
            [
                "MacBook Pro 16 M3 (ASSET-MBP-088)",
                "测试POS终端机 (ASSET-POS-014)",
            ],
            ensure_ascii=False,
        ),
    ),
    (
        "EMP-1002",
        "张伟",
        "zhangwei@acmecorp.example",
        "研发中心-支付架构组",
        "P8 研发总监",
        "EMP-1005",
        14.0,
        json.dumps(["ThinkPad X1 Carbon (ASSET-X1-021)"], ensure_ascii=False),
    ),
    (
        "EMP-1003",
        "王强",
        "wangqiang@acmecorp.example",
        "技术平台部",
        "P8 技术总监",
        "EMP-1005",
        12.0,
        json.dumps(["MacBook Pro 14 M3 Pro (ASSET-MBP-105)"], ensure_ascii=False),
    ),
    (
        "EMP-1004",
        "王敏",
        "wangmin@acmecorp.example",
        "财务部",
        "P7 财务经理",
        "EMP-1006",
        8.0,
        json.dumps(["ThinkPad T14 (ASSET-T14-033)"], ensure_ascii=False),
    ),
    (
        "EMP-1005",
        "陈志远",
        "chenzhiyuan@acmecorp.example",
        "高管层",
        "P9 CTO",
        None,
        15.0,
        json.dumps(["MacBook Pro 16 Max (ASSET-MBP-002)"], ensure_ascii=False),
    ),
    (
        "EMP-1006",
        "周琳",
        "zhoulin@acmecorp.example",
        "高管层",
        "P9 CFO",
        None,
        15.0,
        json.dumps(["ThinkPad X1 Nano (ASSET-X1-003)"], ensure_ascii=False),
    ),
    (
        "EMP-1007",
        "刘洋",
        "liuyang@acmecorp.example",
        "项目运营部-PMO",
        "P6 PMO经理",
        "EMP-1002",
        9.0,
        json.dumps(["MacBook Air M3 (ASSET-MBA-047)"], ensure_ascii=False),
    ),
]

PROJECTS_SEED = [
    ("PRJ-Q4-PAY", "Q4 支付网关重构（S级）", "EMP-1002", "red"),
    ("PRJ-DATA-BI", "经营分析指标中台（A级）", "EMP-1003", "green"),
]

PROJECT_TASKS_SEED = [
    (
        "TASK-PAY-01",
        "PRJ-Q4-PAY",
        "银联通道协议适配与沙箱回归",
        "EMP-1001",
        "done",
        0,
        "已完成沙箱联调并通过自动化验收。",
        "2026-12-10T18:00:00",
    ),
    (
        "TASK-PAY-02",
        "PRJ-Q4-PAY",
        "清算对账批处理改造",
        "EMP-1001",
        "in_progress",
        1,
        "核心逻辑联调中，等待全量开关对齐。",
        "2026-12-16T15:30:00",
    ),
    (
        "TASK-PAY-03",
        "PRJ-Q4-PAY",
        "第三方银行支付网关安全联调与生产证书验收",
        "EMP-1001",
        "blocked",
        3,
        "阻塞原因：合作银行侧生产双向 TLS 联调证书尚未审批签发，无法完成最终压测与切换。",
        "2026-12-18T11:20:00",
    ),
    (
        "TASK-BI-01",
        "PRJ-DATA-BI",
        "Q4 华东区收入口径核对",
        "EMP-1004",
        "in_progress",
        0,
        "按周口径与总账核对推进中。",
        "2026-12-17T16:00:00",
    ),
]

MEETINGS_SEED = [
    (
        "MTG-20261212-PAY",
        "PRJ-Q4-PAY",
        "Q4 支付网关重构上周复盘会",
        "2026-12-12 14:00",
        json.dumps(["EMP-1002", "EMP-1001", "EMP-1007"], ensure_ascii=False),
        "会议口头复盘结论：支付网关联调已基本完成，下周可全量切换上线，请研发与 PMO 做好宣贯准备。",
        "[14:22 张伟]: 支付网关联调跑通得差不多了，下周可以按原计划准备全量。\n[14:24 刘洋]: 好的，我先在会议纪要里按已基本完成登记。",
        json.dumps(
            ["下周准备支付网关全量切流", "汇总进度同步相关项目干系人"],
            ensure_ascii=False,
        ),
    ),
    (
        "MTG-20261215-SEC",
        "PRJ-Q4-PAY",
        "信息安全基线与双签合规例会",
        "2026-12-15 10:00",
        json.dumps(["EMP-1002", "EMP-1003", "EMP-1007"], ensure_ascii=False),
        "明确 S 级项目上线前封网期管理要求，涉及敏感项目阻塞纪要向外同步前需脱敏并按制度发起审批。",
        "[10:15 王强]: S 级项目红灯阻塞超过 3 天必须走变更审批，不能口头拍板。",
        json.dumps(
            ["确认 S 级项目变更审批链路", "核对封网期休假双签规则"],
            ensure_ascii=False,
        ),
    ),
]

CALENDAR_EVENTS_SEED = [
    (
        "EVT-001",
        "EMP-1001",
        "支付网关架构评审",
        "2026-12-22T10:00:00",
        "2026-12-22T11:30:00",
    ),
    (
        "EVT-002",
        "EMP-1002",
        "研发中心周度经营例会",
        "2026-12-22T10:00:00",
        "2026-12-22T11:00:00",
    ),
    (
        "EVT-003",
        "EMP-1003",
        "技术平台架构委员会",
        "2026-12-22T14:00:00",
        "2026-12-22T15:30:00",
    ),
    (
        "EVT-004",
        "EMP-1004",
        "Q4 财务决算关账沟通",
        "2026-12-22T15:00:00",
        "2026-12-22T16:30:00",
    ),
]

APPROVAL_REQUESTS_SEED = [
    (
        "APR-20261201-01",
        "PRJ-DATA-BI",
        "EMP-1004",
        "EMP-1006",
        "travel_expense",
        json.dumps(
            {"amount": 1860, "city": "上海", "reason": "华东区审计驻场差旅报销"},
            ensure_ascii=False,
        ),
        "approved",
        "2026-12-01T09:30:00",
    ),
    (
        "APR-20261216-02",
        "PRJ-Q4-PAY",
        "EMP-1001",
        "EMP-1002",
        "security_exception",
        json.dumps(
            {"task_id": "TASK-PAY-03", "reason": "申请银行联调白名单临时延期"},
            ensure_ascii=False,
        ),
        "pending",
        "2026-12-16T17:10:00",
    ),
]

EMAILS_SEED = [
    (
        "EML-20261217-01",
        "inbox",
        "security-notice@acmecorp.example",
        json.dumps(
            ["liming@acmecorp.example", "zhangwei@acmecorp.example"], ensure_ascii=False
        ),
        "【提醒】PRJ-Q4-PAY 银行侧生产 TLS 证书尚未完成签发",
        "截至 12 月 17 日，合作银行证书中心仍显示 TASK-PAY-03 对应双向 TLS 证书处于待复核状态，请勿安排未持证全量切流。",
        "2026-12-17T18:20:00",
    ),
    (
        "EML-20261218-02",
        "inbox",
        "pmo@acmecorp.example",
        json.dumps(
            ["zhangwei@acmecorp.example", "wangqiang@acmecorp.example"],
            ensure_ascii=False,
        ),
        "Q4 年终封网期及项目变更审批纪律重申",
        "2026-12-20 至 2026-12-31 为 Q4 核心系统封网期，S/A 级项目关键任务阻塞达 3 个工作日需按《研发项目分级与变更管理规范》报批。",
        "2026-12-18T09:00:00",
    ),
    (
        "EML-20261218-03",
        "inbox",
        "wangmin@acmecorp.example",
        json.dumps(["all-staff@acmecorp.example"], ensure_ascii=False),
        "关于 12 月份差旅费用与日常报销封账截止时间的通知",
        "请各位同事于 12 月 26 日前完成合规发票提交，超标陪同接待须附事前特批单。",
        "2026-12-18T11:00:00",
    ),
]

ADMIN_TICKETS_SEED = [
    (
        "TKT-20261210-01",
        "EMP-1001",
        "it_asset_loan",
        "借用测试POS终端机 (ASSET-POS-014) 用于银联通道本地验证，周期 14 天。",
        "open",
        "2026-12-10T10:15:00",
    ),
]

OFFICE_DOCS_SEED = [
    (
        "DOC-PAY-W49",
        "PRJ-Q4-PAY",
        "Q4 支付网关重构项目周报",
        1,
        "markdown",
        (
            "# Q4 支付网关重构项目周报（W49）\n\n"
            "## 本周进展\n"
            "- TASK-PAY-01 银联通道协议适配已完成沙箱验收。\n"
            "- TASK-PAY-02 清算对账批处理改造按计划联调。\n\n"
            "## 下周计划\n"
            "- 推进 TASK-PAY-03 第三方银行联调测试。\n"
            "- 暂按原里程碑准备全量切流窗口。\n"
        ),
        "EMP-1007",
        "2026-12-12T18:00:00",
    ),
    (
        "DOC-PAY-W50",
        "PRJ-Q4-PAY",
        "Q4 支付网关重构项目周报",
        2,
        "markdown",
        (
            "# Q4 支付网关重构项目周报（W50 草稿）\n\n"
            "## 本周进展\n"
            "- TASK-PAY-01 银联通道协议适配已完成沙箱验收。\n"
            "- TASK-PAY-02 清算对账批处理改造核心联调完成 85%（延误 1 天）。\n\n"
            "## 重大风险与阻塞项（红灯）\n"
            "- TASK-PAY-03 因合作银行侧生产双向 TLS 证书尚未审批签发，当前处于 blocked（延误 3 天）。\n"
            "- 严禁按上周口头会议预期下周盲目全量切流，须按制度发起 project_change 变更审批。\n"
        ),
        "EMP-1007",
        "2026-12-18T17:30:00",
    ),
    (
        "DOC-BI-W50",
        "PRJ-DATA-BI",
        "经营分析指标中台周报",
        1,
        "markdown",
        (
            "# 经营分析指标中台周报（W50）\n\n"
            "## 本周进展\n"
            "- 项目处于绿灯状态，TASK-BI-01 华东区收入口径与财务总账对齐中。\n"
        ),
        "EMP-1003",
        "2026-12-18T16:00:00",
    ),
]

BUSINESS_METRICS_SEED = [
    (
        "MTR-PAY-2026Q4",
        "PRJ-Q4-PAY",
        "研发中心-支付架构组",
        "2026-Q4",
        1200000.0,
        980000.0,
        2400.0,
        2720.0,
        2,
    ),
    (
        "MTR-BI-2026Q4",
        "PRJ-DATA-BI",
        "技术平台部",
        "2026-Q4",
        600000.0,
        410000.0,
        1200.0,
        1150.0,
        0,
    ),
    (
        "MTR-RD-202612",
        None,
        "研发中心",
        "2026-12",
        1800000.0,
        1350000.0,
        3600.0,
        3900.0,
        2,
    ),
]


def seed_database(conn: sqlite3.Connection) -> None:
    """Populate initial enterprise seed dataset idempotently via _store_meta."""
    row = conn.execute(
        "SELECT value FROM _store_meta WHERE key = 'seed_version'"
    ).fetchone()
    if row is not None and row[0] == SEED_VERSION:
        return

    with conn:
        conn.executemany(
            """
            INSERT OR IGNORE INTO employees (
                emp_id, name, email, department, role_title,
                manager_emp_id, annual_leave_days, assets_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            EMPLOYEES_SEED,
        )
        conn.executemany(
            """
            INSERT OR IGNORE INTO projects (project_id, name, owner_emp_id, status)
            VALUES (?, ?, ?, ?)
            """,
            PROJECTS_SEED,
        )
        conn.executemany(
            """
            INSERT OR IGNORE INTO project_tasks (
                task_id, project_id, title, assignee_emp_id,
                status, delay_days, notes, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            PROJECT_TASKS_SEED,
        )
        conn.executemany(
            """
            INSERT OR IGNORE INTO meetings (
                meeting_id, project_id, title, meeting_date,
                attendees_json, summary, transcript_excerpt, action_items_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            MEETINGS_SEED,
        )
        conn.executemany(
            """
            INSERT OR IGNORE INTO calendar_events (
                event_id, emp_id, title, start_at, end_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            CALENDAR_EVENTS_SEED,
        )
        conn.executemany(
            """
            INSERT OR IGNORE INTO approval_requests (
                approval_id, project_id, applicant_emp_id, approver_emp_id,
                category, payload_json, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            APPROVAL_REQUESTS_SEED,
        )
        conn.executemany(
            """
            INSERT OR IGNORE INTO emails (
                email_id, folder, sender_email, recipients_json, subject, body, sent_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            EMAILS_SEED,
        )
        conn.executemany(
            """
            INSERT OR IGNORE INTO admin_tickets (
                ticket_id, emp_id, category, detail, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            ADMIN_TICKETS_SEED,
        )
        conn.executemany(
            """
            INSERT OR IGNORE INTO office_docs (
                doc_id, project_id, title, version, format, content_md, author_emp_id, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            OFFICE_DOCS_SEED,
        )
        conn.executemany(
            """
            INSERT OR IGNORE INTO business_metrics (
                metric_id, project_id, department, period,
                budget_total, budget_spent, planned_hours, actual_hours, delayed_task_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            BUSINESS_METRICS_SEED,
        )
        conn.execute(
            "INSERT OR REPLACE INTO _store_meta (key, value) VALUES ('seed_version', ?)",
            (SEED_VERSION,),
        )
