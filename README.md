# Personal System Inspector

个人系统统一监控平台 **2.0**。在原有主机/服务巡检、事件去抖、每日日报与 AI 接入的基础上，推倒重写为 **服务器层 / 应用层 / 业务层** 三层监控系统：采集时序指标、提供分层总览与指标趋势、支持业务 KPI 阈值告警，并优先接入 **投资决策支持系统（IDSS）** 作为首个业务监控对象。

- 网页 / API / MCP 统一入口：`http://192.168.0.111:31880/`（内网纯 HTTP，不启动 HTTPS/TLS 监听）。
- AI API / OpenAPI：`http://192.168.0.111:31880/api/v1`、`/openapi.json`、`/docs`；MCP：`/mcp`。详见 [AI 接入说明](docs/AI接入说明.md)。
- 本文档覆盖：系统介绍、监控模型、页面、配置、部署、运维与访问方式。

## 2.0 核心能力

| 能力 | 说明 |
|---|---|
| 三层监控 | 服务器层（主机、Docker）、应用层（接口、数据库、日志、Jenkins、systemd）、业务层（数据健康、同步任务、业务 KPI） |
| 时序指标 | 每次巡检将数值指标写入 `metric_samples`，支持 6 小时至 30 天趋势、最新/最小/最大/均值；旧库可回退历史结果 |
| 分层总览 | 总览展示总体状态、三层状态与计数、KPI 卡片、服务健康、异常/恢复与 30 天趋势；可按层下钻 |
| 业务 KPI 与告警 | 检查项 `indicators` 配置阈值（`max`/`min` 模式），业务状态进入既有事件去抖、通知与日报链路 |
| IDSS 监控 | 应用健康（内网/公网）、运行信息、systemd 单元、数据健康、同步状态、任务中心，共 7 项 |
| 向后兼容 | 保留旧 13 张 SQLite 表、旧配置、旧页面 ID、旧 HTTP API、AI/OAuth/MCP 与 Jenkins/systemd 发布 |
| 轻量架构 | Python 3.12 + FastAPI + SQLite + APScheduler + Vue 3 + 原生 SVG 图表；无 Redis/Celery/重型监控组件，无 CDN |

## 架构

```text
APScheduler / 手动 API / MCP
              │
              ▼
InspectionEngine ──► CheckRunner ──► HTTP/TCP/TLS、SSH 主机/Docker/日志、
       │                              systemd、PostgreSQL/MySQL、Jenkins、
       │                              business（IDSS 预设 / json_kpi）
       ├──► SQLite：旧 13 表 + metric_samples 时序表
       ├──► Mailer：事件告警/恢复与每日 09:00 日报
       └──► SettingsStore：运行时开关、调度与阈值
FastAPI（app/web）──► /api/monitoring/* 三层聚合 + 旧 API + AI/OAuth/MCP
Vue 3（app/templates + static）──► 监控总览 / 巡检管理 / 原有页面
```

目录结构：

```text
src/app/
├── core/         配置、安全、脱敏
├── db/           SQLAlchemy 模型与 Database（旧 13 表 + metric_samples）
├── domain/       分层元数据、CheckResult、指标扁平化与 KPI 阈值
├── collectors/   各层只读采集器（含 systemd.py、business.py）
├── services/     引擎、监控聚合、调度、邮件、设置存储、AI API/OAuth/MCP
├── web/          FastAPI 应用工厂与路由
├── templates/    login / dashboard 薄壳 / 邮件模板
├── static/       app.css、js/{charts,monitoring,app}.js、ai-access.js、Vue 3
└── *.py          旧模块兼容门面
```

设计细节见 [系统设计说明书](docs/系统设计说明书.md)，需求见 [需求规格说明书](docs/需求规格说明书.md)。

## 页面

左侧导航与 TAB 均带图标，左下角显示当前用户、角色、版本号与退出按钮；移动端响应式。13 个页面 ID 与权限完全保留：

| 页面 ID | 名称 | 功能 |
|---|---|---|
| `dashboard` | 监控总览 | **总览 / 服务器 / 应用 / 业务** 四个 Tab：三层状态、KPI 卡、服务健康、状态分布、30 天趋势、异常/恢复、检查项列表、指标选择与折线趋势 |
| `inspection` | 巡检管理 | 巡检计划（固定间隔/每日时刻、时间窗口、启动巡检）、阈值参数、检查项搜索/分类/启用停用/批量操作，管理员可编辑 |
| `hosts` `services` `docker` `databases` `logs` `jenkins` | 各分类 | 按类别查看检查项状态、最近检查、响应时间与消息 |
| `history` | 历史记录 | 近 7/14/30 天状态趋势与每日明细 |
| `tasks` | 任务中心 | 调度计划、执行历史、任务状态与结果 |
| `config` | 系统配置 | 展示脱敏后的 `app.json`、`checks.yaml`、运行时配置 |
| `ai` | AI 接入 | 管理员/个人 AI 凭据管理、MCP 与 OAuth 说明、连接测试 |
| `users` | 权限管理 | 用户、角色与普通用户页面权限维护 |

## 监控模型与指标

- **服务器层**：主机 SSH 采集 CPU、内存、Swap、磁盘、Inode、负载、运行时长、进程、失败单元、网络流量等；Docker 检查容器状态与资源。
- **应用层**：HTTP/JSON 断言与响应时间、TLS 剩余天数、systemd `invest-dss.service` 状态/重启/内存、数据库连接与容量、日志错误计数、Jenkins 任务。
- **业务层**：IDSS 业务 API 采集数值 KPI（`market_lag_days`、`market_stale_symbols`、`recent_task_failures`、`sync_failed`、`sync_stale_running`、`tasks_failed` 等），按 `indicators` 阈值判级。
- **阈值规则**：默认 `max` 模式（`>= warning` 预警、`>= critical` 严重）；`mode: min` 用于“越小越差”的 0/1 状态。业务预设内部判定与 `indicators` 阈值共同生效、取更严格者，KPI 超阈值会触发事件与通知。缺失指标不生成空卡片，由检查项状态与消息体现。
- **时序存储**：`metric_samples` 只新增、不改旧表；默认保留 30 天，每轮成功巡检后清理。旧库升级后趋势图可回退最近历史结果重建。

IDSS 业务阈值摘要（完整见 `config/checks.yaml`）：健康错误数 ≥1 严重；近期失败任务 ≥1 预警、≥3 严重；行情落后 ≥5 天预警、≥15 天严重；行情过期 ≥50 预警、≥200 严重；同步失败/超时运行 ≥1 预警、≥2 严重；任务失败/无运行记录 ≥1 预警、≥3 严重。

## 配置文件说明

| 文件/位置 | 用途 | 发布行为 |
|---|---|---|
| `config/app.json` | 应用名称、端口、时区、数据库、调度、邮件、日志、`monitoring` 保留策略 | 首次创建；线上 `shared/config/app.json` **增量发布不覆盖** |
| `config/checks.yaml` | 巡检项定义、断言、阈值、`indicators`、IDSS 应用/业务配置、`business`/`systemd_ssh` 检查 | 随代码版本发布，覆盖线上共享副本 |
| `.env` / 共享 `.env` | 所有密码、Token、SSH、SMTP、IDSS 凭据与 AI 内网 HTTP 基址配置，由 Jenkins Credentials 注入 | 共享 `.env` 保留未知键；新键首次需运维写入，权限 600；旧 TLS 键由发布脚本清理 |
| SQLite `inspection_settings` / `check_settings` | 页面修改的调度、阈值与检查项开关，优先级高于文件默认值 | 位于共享 data，跨版本保留 |
| `.env.example` | 环境变量清单（仅占位，无真实值） | 仓库维护 |

`app.json` 新增配置：

```json
"monitoring": { "retention_days": 30, "trend_days": 30 }
```

- `retention_days`：指标样本保留天数，默认 30（1–3650）；兼容旧位置 `app.monitoring`。线上已有 `app.json` 未配置时按默认 30 生效。
- `trend_days`：保留给展示趋势窗口（当前总览固定最近 30 天）。

IDSS 业务监控所需环境变量（只写变量名到 YAML）：

```bash
IDSS_API_USERNAME=<只读/API 账号>
IDSS_API_PASSWORD=<对应密码>
# 应用层 systemd 检查复用
UBUNTU_SSH_USERNAME=...
UBUNTU_SSH_PASSWORD=...
# 可选：UBUNTU_SSH_KEY_PATH
```

未配置凭据时，业务检查项为 `UNKNOWN`，不会产生误告警；配置后 Token 仅在采集器内存缓存，不落库、不写日志或页面。`checks.yaml` 中分别用 `username_env` / `password_env` 引用。

`business` 检查常见字段：

```yaml
- name: IDSS 同步状态
  id: biz-idss-sync
  category: business
  type: business
  preset: idss_sync_status        # idss_health_data / idss_sync_status / idss_tasks / json_kpi
  service: 投资决策支持系统
  base_url: http://192.168.0.111:32080
  username_env: IDSS_API_USERNAME
  password_env: IDSS_API_PASSWORD
  critical_failed: 2
  stale_running_minutes: 120
  require_scheduler: true
  indicators:
    - {key: sync_failed, label: 失败同步任务数, unit: 个, warning: 1, critical: 2}
```

通用 `json_kpi` 可用 `url`、`kpis: [{key, path, label, unit, scale, mode, warning, critical}]`、`json_assertions`，以及可选登录字段（`login_path`、`username_env`、`password_env`）。新增业务检查后预计需执行一次巡检（或等待周期巡检）才会在总览出现 KPI。

## 访问方式

1. 浏览器打开 `http://192.168.0.111:31880/`，使用 `data/password.txt` 中的账号登录；管理员默认拥有全部页面。
2. 登录后默认进入监控总览；左侧导航切换到其他页面。普通用户由管理员在“权限管理”中分配页面。
3. 健康探针：`GET /health/live`、`GET /health/ready`。
4. 监控 API：
   - `GET /api/monitoring/overview?days=30`（需登录与 `dashboard` 页面权限）
   - `GET /api/monitoring/metrics?check_id=...&metric_key=...&hours=24`（`hours` 1–720）
5. 旧 API 全部保留：`/api/summary`、`/api/checks`、`/api/incidents`、`/api/history`、`/api/inspection`、`/api/tasks`、`/api/config`、`/api/users`、`/api/run`、`/api/email/preview`、`/api/email/test` 等。
6. AI/MCP：浏览器从“系统配置 → AI 接入”创建个人凭据；API/MCP 入口与示例见 [AI 接入说明](docs/AI接入说明.md) 和 `examples/ai_client.py`。

## 本地运行

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'
export APP_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
export APP_CONFIG_PATH=config/app.json
export CHECKS_CONFIG_PATH=config/checks.yaml
.venv/bin/uvicorn app.main:app --app-dir src --host 127.0.0.1 --port 31880
```

- 首次本地运行需在 `data/password.txt` 创建管理员，例如 `admin:<强密码>:admin`（`data/` 不入库，`logs/` 已忽略）；也可用 `ADMIN_INITIAL_PASSWORD` 由首次部署脚本初始化。
- 本地未配置真实凭据时，对应检查项为 `UNKNOWN`；带凭据的旧检查与 IDSS 业务检查需在环境变量或本地 `.env` 中提供。
- 修改 `config/checks.yaml` 后重启服务；页面中的开关/调度/阈值保存在 SQLite 并即时生效。

## 部署方式（Jenkins + systemd）

沿用既有发布体系，不引入 Docker：

1. 代码合并并推送到 GitHub `main`。
2. 在 Jenkins 手工构建 `personal-system-inspector`（或等待 `pollSCM` 触发）。
3. 流水线在发布工作区创建 Python 3.12 `.test-venv`，执行 Ruff、pytest、compileall 与脚本语法检查；通过后打包代码（排除 `.git/.env/data/logs`）送到远端。
4. `deploy/jenkins-deploy.sh`：
   - 使用 `deploy/backup.py` 在线备份共享 SQLite、`app.json`、`password.txt`、`.env`；
   - 更新共享 `config/checks.yaml` 与 `.env`（不覆盖 `app.json`，保留未列出的键如 `IDSS_*`）；
   - 在 `releases/<BUILD>-<SHA>` 创建独立 Python 3.12 `.venv` 并安装应用，写入 `version.env`（版本号为 Jenkins 构建号）；
   - 等待现有任务完成，切换 `current` 软链，重启 `personal-system-inspector.service`，检查 live/ready 后执行启动巡检；
   - 健康失败自动切回上一版本；清理旧版本时保留当前与 2 个历史版本。
5. 首次部署需准备共享目录、`data/password.txt`、`.env`、systemd 单元与回环 SSH 凭据；`.env` 中需写入 `IDSS_API_USERNAME`、`IDSS_API_PASSWORD`（建议用 `install -m 600` 或只读编辑，不打印密码）。

详细步骤、首次初始化与回滚见 [部署说明](docs/部署说明.md)；运维见 [运维手册](docs/运维手册.md)；巡检项见 [巡检项清单](docs/巡检项清单.md)。

## 运维方式

- 服务状态：`systemctl status personal-system-inspector`、`journalctl -u personal-system-inspector -f`。
- 健康检查：`curl --fail http://127.0.0.1:31880/health/ready`。
- 修改运行时开关/调度/阈值：使用“巡检管理”页面，立即生效并跨发布保留。
- 修改检查项/阈值：编辑仓库 `config/checks.yaml` 并通过 Jenkins 发布；紧急现场修改共享 `checks.yaml` 后重启，但下次发布会恢复仓库版本。
- 修改共享 `app.json`（如调整 `monitoring.retention_days`）：直接编辑线上文件后重启；后续发布不会覆盖。
- 业务凭据轮换：更新共享 `.env` 中 `IDSS_API_PASSWORD`（保持 600 权限）后重启服务；不写入仓库或页面。
- 监控总览显示“暂无业务 KPI”时：确认业务检查项已启用、共享 `.env` 凭据有效、IDSS API 可达，并手动巡检一次。
- 数据备份：发布自动在线备份；手工备份见 [运维手册](docs/运维手册.md)。保留期清理只删除过期 `metric_samples`，不删除旧历史表。
- AI 接入运维与安全：见 [AI 接入说明](docs/AI接入说明.md)、[安全说明](docs/安全说明.md)。

## 测试与质量

```bash
.venv/bin/ruff check .
.venv/bin/pytest -q
.venv/bin/python -m compileall -q src deploy examples
bash -n deploy/jenkins-deploy.sh
node --check src/app/static/js/charts.js
node --check src/app/static/js/monitoring.js
node --check src/app/static/js/app.js
```

覆盖核心配置与脱敏、三层领域/KPI、引擎去抖与状态机、监控聚合/序列/保留策略、采集器（含 systemd 与 IDSS 业务预设）、旧 API 与 AI/OAuth/MCP、部署脚本文案与前端静态资源；`tests/test_ui.py` 校验模板薄壳、静态资源、IDSS KPI 阈值与监控 API 契约（安装 Node 时额外执行 JS 语法检查）。测试结果与真实冒烟记录见 [测试报告](docs/测试报告.md)。

## 兼容性与边界

- 单进程 Uvicorn；调度器、限流与业务 Token 缓存位于进程内存，不支持多实例。
- 旧数据库只增表 `metric_samples`，不自动迁移旧数据；旧 `check_results` 趋势回退仅扫描最近 2000 条。
- 业务检查依赖 IDSS 接口结构；IDSS 字段变更需同步调整预设解析与测试。
- 系统自身仅提供内网 HTTP 入口（31880），不启动 HTTPS/TLS 监听，不要求内部 CA 或证书；请仅在可信内网使用，不要暴露到公网。外部巡检目标仍可配置 HTTPS 并采集 TLS 剩余天数。
- CentOS 7 已停止常规安全维护；建议限制网络访问并规划升级。
