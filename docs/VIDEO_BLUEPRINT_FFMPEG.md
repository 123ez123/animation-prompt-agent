# 视频反推模块的 FFmpeg 依赖

该模块把 FFmpeg 与 ffprobe 作为明确的系统依赖，不在服务启动时静默降级。

- 服务端执行分析或上传参考视频时会检测两个命令是否都在 `PATH` 中。
- 缺失时页面会收到明确错误：安装 FFmpeg、将 `bin` 目录加入 `PATH`，再重启平台。
- 本模块支持 5–30 秒、最大 250MB 的 MP4、MOV、WebM、MKV 文件。

FFmpeg 只做元数据、抽帧和 *candidate cut* 检测；真实 Transition 必须经过视觉模型对候选点前后高密度帧的验证。
