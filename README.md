# S6-POD-002 · 章节、嘉宾出场与相关推荐三张关联表

在节目主表之上新增 `episode_chapters`、`episode_guests`、`episode_related_items` 三张关联表、
`validate_chapters(chapters, duration_sec)` 校验函数、服务层 6 条上限校验，以及一层把它们暴露成
HTTP 的 FastAPI 接口（422 + 整批回滚）。技术栈：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic /
PostgreSQL 16。只用虚构数据，仓库内不含客户名称、真实企业或个人信息，也不含任何 DSN。

## 1. 运行

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

# 任一 PostgreSQL 16 实例（示例用本机自建集群）
export PIC_DSN=postgresql+psycopg://postgres:secret@127.0.0.1:5432/poc2551
python -m alembic upgrade head

# HTTP 服务（工厂形式，DSN 只从环境变量读取）
uvicorn "app.api:create_app" --factory --port 8080

# 不需要起服务的一次性演示：建表 → 三张表的正常与拒绝路径
PYTHONPATH=. python tools/demo.py
```

测试（真实 PostgreSQL 16，可一键跑完）：把 `PIC_TEST_DSN` 指向任一 PG16 库后

```sh
sh scripts/test.sh                 # pg_start（可选）→ ruff → mypy → pytest
```

`scripts/pg_start.sh` / `pg_stop.sh` 用 `PG_BIN` 指向的 PostgreSQL 16 二进制在本目录起一个
只监听 127.0.0.1 的临时集群（TCP 用 SCRAM 口令认证），跳过后 `PIC_TEST_DSN` 指向你的库即可，
没有数据库时测试会显式 skip 而不是假通过。

## 2. 接口与错误格式

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/v1/episodes/{episode_id}/chapters` | 整批替换章节；先校验再软删旧行、插入新行 |
| POST | `/api/v1/episodes/{episode_id}/guests` | 追加嘉宾（会员企业 / 非会员 + 授权书） |
| POST | `/api/v1/episodes/{episode_id}/related-items` | 追加相关推荐，单节目上限 6 条 |
| GET | `/api/v1/episodes/{episode_id}/related-items` | 读出并**经接口桩**补全标题（外部 ID 对接点） |
| GET | `/healthz` | 存活探针 |

错误统一为 `{"detail": {...}}`，校验类一律 **422**，节目不存在为 404：

```json
{"detail": {"code": "CHAPTER_VALIDATION_FAILED",
            "errors": [{"code": "FIRST_NOT_ZERO", "row": 1, "message": "第一章必须从 0 开始，实际 60"}]}}
{"detail": {"code": "RELATED_ITEMS_LIMIT", "row": 0, "message": "...", "count": 7, "limit": 6}}
{"detail": {"code": "GUEST_VALIDATION_FAILED",
            "errors": [{"code": "GUEST_AUTHORIZATION_REQUIRED", "row": 1, "message": "..."}]}}
```

`row` 是请求数组里的 1 起始行号，一次返回**全部**问题（不是一个一个报）。

```sh
curl -s -X POST localhost:8080/api/v1/episodes/$EP/related-items -H 'content-type: application/json' \
  -d '{"items":[{"item_type":"event","item_id":"6f1d4a52-0d0e-4d3e-9a7a-0f0b6c1e2a11","sort_order":0}]}'
```

## 3. 规则

### 章节 `episode_chapters`

字段：`episode_id`、`start_sec`（整数秒）、`title`（≤30 字）、`summary`（可空）、`sort_order`，
外加统一业务字段 `id/org_id/site_id/created_at/created_by/updated_at/deleted_at`（软删除）。

`validate_chapters(chapters, duration_sec)` 返回 `code + 行号` 的错误列表，空列表表示通过：

| code | 触发条件 |
| --- | --- |
| `EMPTY_CHAPTERS` | 列表为空 |
| `FIRST_NOT_ZERO` | 第一章 `start_sec != 0` |
| `NOT_ASCENDING` | 后一章 `start_sec` 不大于前一章（时间倒序或相等） |
| `DUPLICATE_START` | 同一节目内 `start_sec` 重复（两条都报，后者指向先出现者） |
| `EXCEEDS_DURATION` | 最后一章 `start_sec >= duration_sec`（`duration_sec` 为 null 时跳过） |
| `INVALID_START` / `TITLE_MISSING` / `TITLE_TOO_LONG` / `CHAPTER_FIELD_UNKNOWN` | 类型、必填、长度、未知字段 |

服务端 `replace_chapters` 用**库里存的** `duration_sec` 校验（不接受客户端自称时长），全部通过后
在同一事务里软删旧章节、按数组顺序写 `sort_order=0..n-1`；被拒时不改动任何行。数据库另有
`start_sec >= 0`、`char_length(title) <= 30` 的 CHECK 与 `(episode_id, start_sec) WHERE deleted_at IS NULL`
的部分唯一索引兜底。

### 嘉宾 `episode_guests`

字段：`episode_id`、`member_company_id`（跨模块只存 ID）、`guest_display_name`、`guest_title`、
`role`（`guest` 嘉宾 / `host` 主持 / `onstage` 现场出镜）、`sort_order`、`authorization_id`（授权书）。

| 情形 | 规则与错误码 |
| --- | --- |
| 会员企业嘉宾（`member_company_id` 有值） | 经 S2-CRM 桩确认企业存在（否则 `MEMBER_COMPANY_UNKNOWN`）且状态 `active`（否则 `MEMBER_COMPANY_INACTIVE`）；同一企业在一期内只能出现一次（`DUPLICATE_GUEST`，服务层先查、数据库部分唯一索引兜底） |
| 非会员嘉宾（`member_company_id` 为空） | 必须给 `authorization_id`（`GUEST_AUTHORIZATION_REQUIRED`）——没有会员关系时，只有授权书能授权出镜 |
| 任何嘉宾带了授权书 | 授权书必须存在（`AUTHORIZATION_UNKNOWN`）且状态为 `signed`（`AUTHORIZATION_REVOKED`） |
| 其他 | `GUEST_NAME_REQUIRED`、`GUEST_NAME_TOO_LONG`、`GUEST_TITLE_TOO_LONG`、`GUEST_ROLE_INVALID`、`GUEST_FIELD_UNKNOWN` |

嘉宾表只存 `member_company_id`，不冗余企业名称；读的时候经接口桩取，见第 5 节。

### 相关推荐 `episode_related_items`

字段：`episode_id`、`item_type`（`event` 活动 / `course` 课程 / `opportunity` 公开商机）、`item_id`、
`sort_order`。**每期最多 6 条**：`save_related_items` 先锁节目行（`SELECT ... FOR UPDATE`）再统计
「已存 + 本批」，超过即抛 `RelatedItemsLimit` → 422 `RELATED_ITEMS_LIMIT`，整批不写；同一目标重复
（批内或与已存）抛 `DUPLICATE_RELATED_ITEM`。两道数据库兜底：`item_type` 三值 CHECK、
`(episode_id, item_type, item_id) WHERE deleted_at IS NULL` 部分唯一索引。

## 4. 数据模型与迁移

两次迁移，`upgrade head` 一次建成：

| revision | 内容 |
| --- | --- |
| `56101905e85a` | 三张关联表 + `podcast_episodes` 最小替身（本单只借它做外键；真实表由 S6-POD-001 交付）+ 索引/CHECK |
| `9f2b7c4d1e55` | `(episode_id, member_company_id)` 部分唯一索引：同一会员企业在一期只出现一次 |

`alembic check` 与模型零差异（输出 `No new upgrade operations detected.`），
`downgrade base → upgrade head` 往返由 `tests/test_migration.py` 在独立 scratch 库上实测。
业务表统一字段：`id(UUID)`、`org_id`、`site_id`、`created_at`、`created_by`、`updated_at`、
`deleted_at`（软删除）；查询一律过滤 `deleted_at`。本单无金额字段。

接入 S6-POD-001 时：删除 `app/models.py` 里的 `PodcastEpisode` 替身与迁移中的同名建表语句，
保留 `episode_id` 外键即可，其余三张表不受影响。

## 5. 外部 ID 对接点（接口桩）

本单不持有会员企业、活动、课程、商机与授权书的数据，只存 ID。`app/stubs.py` 定义三个协议，
默认给的是内存实现，接入时替换成真实客户端即可，调用点不必改：

| 协议 | 读取什么 | 用在哪 | 真实来源 |
| --- | --- | --- | --- |
| `MemberCompanyDirectory.get(member_company_id) -> MemberCompany(id, display_name, status)` | 企业是否存在、是否 `active` | 写嘉宾时校验、读嘉宾时补名字 | S2-CRM 会员企业 |
| `AuthorizationRegistry.get(authorization_id) -> AuthorizationLetter(id, subject_name, status)` | 授权书是否存在、是否 `signed` | 写嘉宾时校验 | 授权书模块 |
| `ContentCatalog.title(item_type, item_id) -> str \| None` | 活动/课程/商机标题 | `GET .../related-items` 补全展示 | 活动、课程、招商模块 |

桩读不到时**不猜**：`GET .../related-items` 返回 `title: null, resolved: false`，前端据此显示「已下架/待补全」。

## 6. 测试与 CI

45 个用例（真实 PostgreSQL 16.4），分四组：

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_chapters.py` | 4 类章节错误逐条 + 组合；6 条上限（分两批累加也拦）；批内/已存重复；整批替换的校验、软删与 `sort_order` |
| `tests/test_guests.py` | 会员企业存在/停用、非会员缺授权书、授权书撤销/不存在、角色与姓名、同企业重复（服务层 + 数据库索引两种）、一条坏行整批不写 |
| `tests/test_api.py` | HTTP 层：四类章节错误 422（断言错误码集合与行号）、时长取自库、第 7 条 422 且仍是 6 条、4+3 批次 422 后仍是 4 条（原子回滚）、批内重复 422、桩补全读回、嘉宾 201/422、四个端点未知节目 404 |
| `tests/test_migration.py` | 独立 scratch 库上 `upgrade → downgrade base → upgrade` 与 `alembic check` 零漂移 |

CI（`.github/workflows/ci.yml`）：Python 3.11 / 3.12 两个矩阵 × PostgreSQL 16.4 服务容器，
步骤为 server version → `alembic upgrade head` → `alembic check` → `downgrade base` → `upgrade head`
→ `tools/demo.py` → `pytest -v`，另有一条 ruff + mypy 的 lint job。本机实测输出见
`docs/test-results.txt`（PG 16.4、ruff `All checks passed!`、mypy `Success: no issues found in 13 source files`、
`45 passed`）。

## 7. 配置与安全

- 只从环境变量读连接串（`PIC_DSN`，测试用 `PIC_TEST_DSN`），仓库内没有任何口令、token 或 DSN。
- 只用虚构数据：节目名、嘉宾名、企业名全部为「虚构…」，用例里没有真实企业或个人信息。
- 不引入任何向境外发送数据的第三方 SDK；依赖只有 FastAPI / SQLAlchemy / Alembic / psycopg / pydantic。
- 本单不安装任何 PostgreSQL 扩展（客户私有化部署，不默认有 `pg_trgm`/`vector` 权限），迁移与测试都不依赖扩展。
