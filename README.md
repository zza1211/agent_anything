# Agent Anything · 主脑工作台

单用户内网试用版。一个 Python 进程提供 Web 界面和 JSON API，用 SQLite 保存项目对话、已确认偏好、工作经验与每日简报。页面的脚本、图标和样式都在仓库内。无需安装第三方 Python 包、Node.js、Paperclip 或 OpenCode。

## 三步启动

1. 把仓库或解压后的文件夹带入内网。准备带 SQLite 的 Python 3.11 或更新版本。
2. 将 `.env.example` 复制为 `.env`，在服务端填写模型地址、模型名和密钥。系统环境变量优先。模型网关必须支持非流式 OpenAI 兼容 Chat Completions。
3. 在仓库根目录运行 `python -B -X utf8 run.py`，Windows 也可双击 `start.cmd`。打开 [本机工作台](http://127.0.0.1:8787/)，发一条消息检查模型是否可用。

```dotenv
OPENAI_BASE_URL=http://model.internal:8000/v1
OPENAI_MODEL=your-model-id
OPENAI_API_KEY=
```

地址和模型名仅为示例。程序会在地址末尾追加 `/chat/completions`。网关不鉴权时可将密钥留空。需要私有 CA 时让运行 Python 的系统信任内网证书，或通过环境变量 `SSL_CERT_FILE` 指向 CA 证书文件。客户端直连配置地址，不使用系统代理、不跟随重定向。更改配置后重启。

不配置模型也能管理项目、提交反馈、记录工作和查看简报。聊天会明确提示尚未配置。没有内置模型或外部服务兜底。

## 内网服务器

默认只监听 127.0.0.1。其他电脑要使用时，在服务器上运行 `python -c "import secrets; print(secrets.token_urlsafe(32))"` 生成随机令牌，将结果保存在服务端 `.env` 的 `APP_TOKEN`，再将 `APP_HOST` 改成内网 IPv4 地址或 `0.0.0.0`。启动后从浏览器打开服务器地址和端口，输入服务访问令牌。浏览器不需要模型密钥。

| 配置项 | 默认值 | 说明 |
|---|---|---|
| APP_HOST | 127.0.0.1 | 非本机监听必须设置至少 16 位的服务访问令牌 |
| APP_PORT | 8787 | Web 与 API 共用端口 |
| APP_TOKEN | 空 | 一个令牌对应一个共享工作台，刷新页面后需重新输入 |
| MODEL_TIMEOUT | 90 | 模型请求的套接字超时秒数，范围 1–600 |
| BRIEF_HOUR | 18 | 每日简报归档起始小时，按 UTC+8，范围 0–23 |
| DATA_DIR | data | 默认相对仓库根目录，保存 SQLite 数据 |

**部署边界**　按单人工作台设计。持有服务令牌的人可查看、修改所有项目并调用模型。服务自身使用 HTTP，跨机器请限制到受信网络，并通过 HTTPS 反向代理访问，转发时保留原始 Host。不要将端口暴露到公网。通过反向代理时，即便后端仅监听本机也请配置令牌。SQLite 为明文文件，限制数据目录权限，停服后完整备份该目录。请勿上传 `.env`、数据库或内部工作材料。

## 试用一轮

1. 在「日常工作」里说「上次报告太长了，下次先给结论」。到「偏好」确认、忽略或撤销候选。纠正按钮也可直接提交希望采用的规则。只有确认后的规则会作为长期偏好加入后续请求。
2. 在「工作」记录一项重要成果，标题用「复算积压排期」，详情写「经验：先确认每日新增，再计算净消化量」。下次在相同项目讨论排期，系统会按主题召回方法。也可以提交失败和待决策事项，处理后标记解决。
3. 新建第二个项目，记录「重新评估排期」。到「经验」查看两个项目的关联、建议和 W 编号。也能在两条记录中使用相同的 `#业务主题` 标签，或直接引用 `W-1`。建议只在工作台显示，不会触发派单。
4. 「简报」汇总所有项目，按成果、风险、待决策分组，每类最多三项。成果只算当天的工作记录，未解决的失败和决策跨日保留。服务运行时默认在北京时间 18 点开始归档，当天持续更新。页面保持打开时每分钟刷新简报并显示每日提醒。往日可按日期查询，停机错过归档时按记录时间重建。不会向外部消息平台发送数据。

### 数据如何使用

- 用户聊天和反馈在服务端用本地规则提取候选，可能漏判或误判。新一轮聊天最多引用同一项目最近 6 轮对话、20 条已确认偏好和 4 条相关经验。包含偏好信号的历史对话轮次从普通上下文中排除。不同项目聊天不会合并。
- 只有主动发送聊天请求才调用配置的模型。项目名称、当次消息和上述上下文会发往网关。成功的对话保存在本地，模型错误只记录简短分类，恢复后关闭对应风险。工作记录中可提炼的经验也可能进入后续请求，请只录入允许发送给该模型的内容。
- 工作结果来自使用者或业务系统通过 API 的显式提交。模型回复本身不会算作完成任务。经验和关联采用规则、标签与来源编号，未训练模型权重。不会自动连接旧工作台、扫描磁盘或读取其他应用。这个版本不包含原机实例、定时派单和多代理核验。
- 工作台显示最近 200 条消息、最近 300 条工作记录和所有待处理项。跨项目关联检查最近 240 条记录。每日简报按全部记录计算。

## 对接现有系统

请求使用 UTF-8 JSON。配置 `APP_TOKEN` 时除静态页面和 `/health` 外，均需 HTTP 头 `Authorization: Bearer <服务访问令牌>`。POST 需 `Content-Type: application/json`，正文最多 64 KiB。错误返回 `{"error":"说明"}`。

| 方法 | 路径 | 参数或结果 |
|---|---|---|
| GET | `/health` | 进程状态和模型是否已配置，不调用模型 |
| GET | `/api/state` | 工作台快照，包括项目、消息、偏好、工作、经验、机会与简报 |
| POST | `/api/projects` | `{"name":"试点项目"}`，返回 id |
| POST | `/api/chat` | `{"project_id":1,"message":"汇总排期风险"}`，返回 answer |
| POST | `/api/feedback` | `{"project_id":1,"text":"先给结论"}` |
| POST | `/api/preferences` | `{"id":1,"status":"confirmed"}`，撤销或忽略用 dismissed |
| POST | `/api/work` | `{"project_id":1,"title":"排期复核","detail":"共 9 个工作日","status":"success"}`，支持 success、failure、decision，返回 id |
| POST | `/api/resolve` | `{"id":1}`，处理风险或决策 |
| GET | `/api/brief` | 当日简报，可附 `?date=YYYY-MM-DD` |

以下 Python 示例可以直接连接本机服务。远程使用时将地址换成内网 HTTPS 地址，并在调用方设置环境变量 `APP_TOKEN`。

```python
import json, os, urllib.request

base = "http://127.0.0.1:8787"
headers = {"Content-Type": "application/json"}
if os.getenv("APP_TOKEN"):
    headers["Authorization"] = "Bearer " + os.environ["APP_TOKEN"]

def call(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=100) as response:
        return json.load(response)

print(call("/api/work", {"project_id": 1, "status": "decision",
                         "title": "确认验收范围", "detail": "是否扩大到第二组？"}))
print(call("/api/brief"))
```

## Docker 可选部署

有 Docker Compose 时填好 `.env` 并设置 `APP_TOKEN` 后运行 `docker compose up -d --build`。容器内监听所有地址，所以即使只映射到宿主机回环地址也需要令牌。Compose 使用命名卷 `brain-data` 存储数据。模型地址需从容器内可达。离线环境请提前准备 `python:3.12-slim` 镜像，或直接采用上面的 Python 启动方式。

## 验证

```sh
python -B -X utf8 -m unittest discover -s tests -v
```

测试创建临时数据库和两个本机回环 HTTP 服务，模拟模型，无需真实密钥或外部网络。
