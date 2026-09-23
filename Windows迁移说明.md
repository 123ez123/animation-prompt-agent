# Windows 电脑迁移说明

这份说明用于把“动画制作准备 Agent”从当前 Mac 迁移到公司 Windows 电脑。请按顺序操作。

## 迁移前准备（本机）

1. 确认系统没有正在生成图片、声音或视频的任务。
2. 关闭本机运行的 `python run.py` 窗口，避免复制数据库时文件仍在变化。
3. 将项目根目录中的整个 `data` 文件夹复制到 U 盘、加密网盘或公司批准的安全传输渠道。

`data` 内包含：项目、剧本、资产图片、声音、视频、画布位置、版本历史、操作日志和本地设置。它不在 Git 中，单独 Git 拉代码不会带过去。

不要把 `data`、`.env` 或 API Key 上传到公开网盘、公开 GitHub 仓库或发送到多人群聊。

## Windows 环境安装

1. 安装 Git。
2. 安装 Python 3.10 或更高版本。安装界面务必勾选 **Add Python to PATH**。
3. 安装 Node.js 20 或更高版本（选择 LTS 版本即可）。
4. 打开 PowerShell，逐行运行：

```powershell
git clone -b agent/allow-free-director-review https://github.com/123ez123/animation-prompt-agent.git
cd animation-prompt-agent

cd backend
python -m pip install -r requirements.txt
cd ..\frontend
npm ci
npm run build
cd ..
```

## 放入当前项目数据

将第一部分备份的 `data` 文件夹放到 Windows 项目根目录，并选择“合并/替换同名文件”。正确位置如下：

```text
animation-prompt-agent/
  data/
    app.db
    settings.json
    projects/
    assets/
    videos/
```

如果只想得到一个干净的新系统，不需要复制 `data`，直接启动后新建项目即可。

## 配置 API Key

桌面上的 `动画制作Agent_API配置_仅本人保管.txt` 是本机导出的配置备份。将其内容放进 Windows 项目的 `backend/.env`；没有该文件时，先运行：

```powershell
Copy-Item backend/.env.example backend/.env
```

也可以启动系统后，在“设置”中填写 API Key。设置页保存的值会写入 `data/settings.json`，并优先于 `.env` 生效。

> 仅复制 `data` 时，里面的 `settings.json` 可能已含 API Key；这仍属于敏感文件，请按公司规范保管。

## 启动与检查

在项目根目录运行：

```powershell
python run.py
```

浏览器打开 [http://localhost:8866](http://localhost:8866)。检查：

1. 项目列表能看见原有项目。
2. 资产、画布和历史版本能正常打开。
3. 设置页的服务状态正常。
4. 用一个低成本图片任务验证接口可用后，再开始视频生成。

## 常见问题

- `python` 找不到：关闭并重新打开 PowerShell；仍无效时重新安装 Python，并勾选 PATH 选项。
- `npm` 找不到：重新安装 Node.js LTS，再打开新的 PowerShell。
- 页面能打开但生成失败：先检查公司网络是否允许访问 Kimi、RunningHub、MiniMax 与火山方舟，再检查设置页 API Key。
- 端口被占用：在 `backend/.env` 里将 `PORT=8866` 改为未被占用的端口，例如 `8867`，再重新运行。

## 安全收尾

迁移完成并验证可用后，删除 U 盘或临时位置上的 API Key 文本；保留在个人受控的加密位置即可。不要提交 `data/`、`backend/.env` 或密钥备份文件。
