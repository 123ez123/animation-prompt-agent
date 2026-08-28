# 动画制作准备 Agent Web 版

将动画剧本自动分段、生成导演阐述、管理资产、生成视频提示词、并在无限画布上确认构图的局域网 Web 工具。

## 快速开始

### 1. 环境要求

- Python 3.10+
- Node.js 20+
- Runninghub.ai 账号（Enterprise-Shared API Key）

### 2. 安装依赖

```bash
# 后端
cd backend && pip install -r requirements.txt

# 前端
cd frontend && npm install
```

Windows PowerShell 可使用同一套命令；建议先安装 Python 3.10+（安装时勾选 **Add Python to PATH**）和 Node.js 20+。若 `python3` 命令不存在，后续启动时改用 `python run.py`。

### 3. 配置 API Key

复制并编辑 `.env` 文件：

```bash
cp backend/.env.example backend/.env
```

Windows PowerShell：

```powershell
Copy-Item backend/.env.example backend/.env
```

编辑 `backend/.env`，填入你的 Runninghub API Key：

```
RUNNINGHUB_API_KEY=你的32位API密钥
RUNNINGHUB_LLM_MODEL=glm-5.2
RUNNINGHUB_IMAGE_ENDPOINT=youchuan/text-to-image-v61
```

### 4. 构建前端

```bash
cd frontend && npm run build
```

### 5. 启动

```bash
python3 run.py
```

Windows PowerShell：

```powershell
python run.py
```

访问：
- **本地**：http://localhost:8866
- **局域网**：启动时会打印 LAN IP 地址，其他人通过该 IP 访问
- **API 文档**：http://localhost:8866/docs

## 使用流程

```
新建项目 → 粘贴剧本 → AI 自动分析
  → 分段 + 导演阐述 + 资产清单
    → 拖入资产参考图片 + 设置角色标准身高
      → AI 生成视频提示词
        → 连续宫格 / 无限画布确认构图
          → 视频生成
```

角色标准身高会按项目级硬约束贯穿视频提示词、连续宫格、无限画布构图和视频生成。系统同时使用米制高度、角色身体落点以及输入图片中真实可见的场景参照物约束比例；详细规则见 [角色体量参照工作流](docs/character-scale-workflow.md)。

视频节点除火山方舟外，还可选择 RunningHub 国内站的 Seedance 2.0、MiniMax H3 和 Wan 3.0；独立配置与使用说明见 [RunningHub 国内视频模型接入](docs/RUNNINGHUB_CN_VIDEO.md)。

## 项目结构

```
animation-prompt-agent/
├── backend/            # Python FastAPI 后端
│   ├── app/
│   │   ├── main.py     # 入口
│   │   ├── config.py   # 配置
│   │   ├── database.py # 数据库
│   │   ├── models.py   # ORM 模型
│   │   ├── schemas.py  # Pydantic 模型
│   │   ├── validators.py  # 校验（从 legacy 迁移）
│   │   ├── routers/    # API 路由
│   │   └── services/   # 业务逻辑
│   └── requirements.txt
├── frontend/           # React + Vite 前端
│   └── src/
│       ├── pages/      # 4 个页面
│       ├── components/ # 布局、脚本编辑、资产管理等组件
│       ├── api/        # API 调用封装
│       └── store/      # 状态管理
├── legacy/             # 原有 Python 脚本和参考文件
├── data/               # 运行时数据（gitignore）
├── run.py              # 一键启动
└── README.md
```

## 功能介绍

### 页面 1：剧本分析
- 创建项目，粘贴完整剧本
- 调用 Runninghub LLM 自动分段、撰写导演阐述、生成资产清单
- 可编辑所有 AI 生成内容

### 页面 2：资产管理
- 角色/场景/道具/载具的图片上传（拖拽）
- 资产名称编辑、状态管理
- 导演阐述查看与编辑

### 页面 3：提示词生成
- AI 结合完整剧本 + 导演阐述 + 资产信息生成视频提示词
- 逐段可编辑、复制

### 页面 4：构图画布
- 无限画布，每段为一个节点，自动连线
- 调用 Runninghub 图片 API 生成构图预览
- 拖拽调整布局，保存位置

### Agent 对话
- 右下角悬浮按钮，自然语言操作
- 示例："给第 3 段加一个特写镜头"
- 修改实时反映到页面

## 技术栈

| 层 | 技术 |
|---|---|
| 前端 | React 18 + Vite + Ant Design 5 + React Flow |
| 后端 | Python FastAPI + SQLAlchemy + SQLite |
| AI | Runninghub.ai (LLM API + Model API) |
| 部署 | 单进程，局域网内通过 IP 访问 |

## 局域网多人使用

启动服务后，同局域网内的其他人通过浏览器访问 `http://<你的IP>:8866` 即可，所有人同等权限。并发安全通过 SQLite WAL 模式 + 版本号乐观锁保证。

## 注意事项

- Runninghub API Key 需要 **Enterprise-Shared** 类型才能使用 LLM 和 Model API
- 生成图片结果在 Runninghub 服务器上仅保留 24 小时，系统会自动下载到本地
- 不要将 8866 端口暴露到公网（无登录鉴权）

## 发布前门禁

发布前可执行以下命令，依次验证后端回归、Python 编译、前端生产构建、生产依赖审计和正在运行服务的健康状态：

```powershell
python scripts/release_preflight.py --service-url http://127.0.0.1:8866/api/health
```

## 换电脑使用

代码可以通过 Git 拉取；第一次在新电脑上需要按上面的步骤安装 Python/Node 依赖，并在设置页重新填写各服务 API Key。密钥不会随 Git 同步。

项目、已生成图片/视频、版本历史和本地设置保存在 `data/`，同样不会提交到 Git。需要在公司电脑继续当前工作时，请在本机停止服务后，将整个 `data/` 文件夹通过受控方式复制到公司电脑项目根目录，再启动系统。不要把 `data/` 或 `.env` 提交到公开仓库。
