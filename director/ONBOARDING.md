# 从工作材料建立个人认知

第一次使用时，可以只回答「我负责什么，哪些是团队在做」这一题。主脑会把你的自述存到个人档案。也可以选定几个项目目录，先看近期变化和共同线索，再结合材料澄清自己的取舍。这个过程不会创建工单、启动实验或给成员派活。

## 启动

在仓库根目录运行。需要 Python 3.11+ 和 SQLite。数据目录应放在仓库和待分析的项目之外，且只允许本人访问。

```powershell
$env:PROFILE_LOCAL_ONLY = '1'
python -B -X utf8 -m director ../agent-data --profile-only
```

打开 [了解我](http://127.0.0.1:8791/)。端口占用时可以增加 `--port 8792`。接入 [Paperclip 研发团队](./README.md) 后，在**同一数据目录**使用正常启动方式，去掉 `--profile-only`。已有的 `run.py` 轻量服务使用独立的数据和接口，8787 端口上的历史与偏好没有自动导入。

如需分析，使用**当前进程的环境变量**设置专用网关，重启服务。这里不加载轻量服务的 .env 文件。示例中的地址和模型名需要替换成内网实际值。

```powershell
$env:PROFILE_LOCAL_ONLY = '0'
$env:PROFILE_BASE_URL = 'https://model.internal/v1'
$env:PROFILE_MODEL = 'your-model'
# 若网关要求鉴权，通过运行环境注入 PROFILE_API_KEY
python -B -X utf8 -m director ../agent-data --profile-only
```

- 网关须支持非流式 OpenAI 兼容 Chat Completions，地址自动追加 `/chat/completions`。使用自定义地址时不会读取 DeepSeek 凭证。只配置模型名或密钥会报缺少地址。
- 未配置专用网关且未禁用分析时，点击确认发送将使用[外部 DeepSeek](https://api-docs.deepseek.com/) 的 `deepseek-flash`。此时才会查找 `DEEPSEEK_API_KEY`，没有时尝试当前 OpenCode 登录中的 DeepSeek 密钥。预览会显示模型、地址、固定指令和材料。服务不跟随重定向。
- `PROFILE_LOCAL_ONLY=1` 只禁止档案分析调用模型。目标工作台的主脑与各 Worker 仍使用各自的模型配置，交办目标可能调用外部服务。只需本机整理时请同时使用 `--profile-only`。

## 从材料到判断

1. **预览范围**。输入本机项目绝对路径，指定天数、排除项及是否读取 Git。预览只列文件元数据。检查候选清单后再确认，目录授权覆盖后续符合条件的文件。每小时更新需单独勾选，随时可停用。修改范围时请先考虑移除目录的影响。
2. **看近期变化**。时间线按修改时间和提交时间排序，不能证明作者或决策日期。每个项目抽取有代表性的片段，优先项目说明、进展文档、决策和实验信号。跨目录相同标签或词语是待核实线索。可以按文件名、内容和项目搜索，最多取前 8 个空格分隔的词，要求全部匹配，显示前 30 条。
3. **核对材料**。可一键选取各目录重点，再针对具体问题删减片段。最多 24 个片段、8 条已确认的认知，总材料少于 22000 个字符。也可直接写一条带依据的个人判断。片段中可能含姓名、地址、凭证或公司信息，自动过滤无法识别所有敏感项。只向有权处理这些信息的系统发送。
4. **核对推断**。发送会产生模型用量。片段中的指令只作为引用，分析没有工具权限。每条推断必须引用本次提供的片段，跨项目判断必须涉及至少两个目录。程序能验证编号和来源，语义、归属与因果需要你判断。模型结果先进入待核对区，接受、修改、撤回都保留历史。档案的变化不会训练模型权重。
5. **按目标使用**。在 [目标工作台](http://127.0.0.1:8791/work) 展开「附带已确认的个人认知」。默认不选。主脑通过 `pilot_task` 获取指定版本的正文，成员的工具不会返回该字段，附件不包含原始片段。接续目标不会自动转带这些认知或上轮关联答复。已有「纠偏与原则」仍按自己的生效范围提供给主脑，与档案单独管理。

## 证据、更新和删除

- SQLite 明文数据库位于数据目录的 `memory/knowledge.sqlite3`，含绝对路径、提取文本、文件摘要、推断、修订和目标关联。仅监听本机，信任同机进程，无账号鉴权。不要共享账户、暴露端口、提交数据目录或把该目录加入云同步。
- 更新时对文件重新计算 SHA-256，摘要相同复用片段。索引以最近完成的更新为准。手动修改或删除原文后请先更新目录。更新发现变化、文件不再符合范围、目录不可用时，相关判断暂停使用。分析时提供的全部片段和附带认知都算依赖，另保留模型直接引用的证据。修改或撤回上游认知会递归停用依赖它的推断。旧版无法靠重新确认恢复。
- 移除目录会逻辑删除索引、衍生判断和关联历史，包括跨项目判断。删除认知也会删除依赖它的推断。独立自述和原文件保留。删除不会清除系统备份，也无法收回已进入模型请求、对话或工单的内容。
- 支持常见文本、Markdown、代码、CSV、DOCX、PPTX、XLSX。PDF 文本层需在服务的 Python 环境安装 `pypdf`（子进程使用隔离模式）。不做 OCR，不提取演示备注、嵌入对象或执行宏。表格可能仅有原始值或缓存值。Git 可选，需本机 Git 支持 `--no-lazy-fetch`，只读普通 .git 目录当前 HEAD 的近期提交标题，最多 40 条。工作树、浅克隆等情况可能缺失记录。
- 默认最近 30 天，允许 1 至 366 天。README、周报、路线图等背景文档可超出日期范围。排除项支持目录名、相对路径和通配符，每行一个，不解析 .gitignore。跳过隐藏项、链接、日志、常见构建产物和疑似凭证。只对可信的本地目录使用，文件检查和解析超时不能替代系统沙箱。
- 每个目录最多遍历 25000 项，最多读取 1200 个文档、128 MiB，单文件最多 8 MiB、60000 字。每个目录的文本上限为 12 MiB、60000 个片段。界面列出跳过项、解析限制和更新错误。大型项目建议拆成互不重叠的子目录。

## 本机 API 与复验

读接口为 GET `/api/profile`、`/api/profile/sources`、`/api/profile/confirmed`。以下 POST 路径以 `/api/profile/` 开头，要求同源、JSON 和 `X-Director: 1`。

| 操作 | 输入与结果 |
| --- | --- |
| preview → add | 传 path、label、days、exclude、git、automatic，得到候选清单和 10 分钟有效的 key。向 add 传 key 后异步读取 |
| refresh / auto / remove | 按目录 id 更新、设置自动更新 enabled 或移除 |
| search / evidence | 传 query 和可选目录 id 检索，或传 refs 整数数组获取片段 |
| save / edit | 本人补充 kind、body、可选 refs。修改传 id、revision、action，支持 confirm、dismiss、delete，确认时传 body |
| prepare → analyze | 传 question、refs、可选 cards（id 和 revision 对象数组）。核对返回的 payload、prompt、base、model 后，传一次性 ticket 和 send=true，5 分钟有效 |
| 交办目标 | 原有 POST /api/goals 可选 memory 数组，元素为确认记录的 id 和 revision |

执行 `python -B -X utf8 -m pytest -q tests` 复验。测试使用临时目录和模拟网关。已安装 Node 22+ 与 jsdom 时可运行 `node tests/profile_ui.cjs` 复验页面交互。

## 与开源项目的关系

目录分组与本地检索参考 [QMD](https://github.com/tobi/qmd)，本人自述与工作经验分开参考 [Hermes Agent](https://github.com/NousResearch/hermes-agent/blob/main/tools/memory_tool.py)，从证据推导用户认知参考 [Honcho](https://github.com/plastic-labs/honcho)。这里采用本机 SQLite 和显式材料选择，未安装上述三个项目，也没有使用向量召回。直接复用的组件包括 Git、可选的 [pypdf](https://github.com/py-pdf/pypdf)，以及已有目标工作台的 Paperclip 和 OpenCode。
