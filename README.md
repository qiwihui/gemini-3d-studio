# Gemini 3D Studio

面向 Antigravity Remote Agents、Gemini 和 `google-colab-cli` 的 3D 镜头制作模板仓库。流程参考了 0xDipper 的 Astra 3D Studio 实践,将本地 Mac + GPT-6.3 Astra + 第三方 GPU MCP 替换为云端 Linux Remote Sandbox + Gemini + 官方 `google-colab-cli` + Blender Cycles (或 Three.js)。

## 目录结构

```text
.
├── .agents/
│   ├── environment.json              # Remote Agent 自动安装 uv、google-colab-cli、ffmpeg
│   └── skills/
│       ├── colab-operator/SKILL.md   # google-colab-cli 认证、传文件、释放 GPU 规范
│       └── gemini-3d-studio/SKILL.md # 单帧对齐、分片渲染、编码、视觉审片全流程
├── examples/
│   └── first-shot/
│       ├── BRIEF.md                  # 入门镜头需求文档 (红球弹跳三级石灰岩台阶)
│       └── build_ball_scene.py       # 纯 Python 物理函数 + 48kHz 音频合成 + Blender 渲染脚本
├── prompts/
│   ├── reviewer-prompt.md            # 只读审片 subagent 提示词
│   └── shot-brief-template.md        # 新镜头需求模板 (含 4-pass 时间轴与 Three.js 选项)
├── scripts/
│   ├── doctor.py                     # 环境与 Colab 认证自检
│   ├── colab_blender_worker.py       # 运行在 Colab VM 上的 Blender 渲染 worker
│   ├── colab_render.py               # 本地/Remote 端调度脚本 (支持 --dry-run 与自动 stop)
│   ├── encode_mp4.py                 # FFmpeg -n 编码与 ffprobe 流校验
│   ├── gdrive_cache.py               # 可选 Google Drive 缓存同步与恢复脚本 (Blender 包与镜头产物)
│   ├── studio_check.py               # 仓库规范自检与 PNG 序列缺帧检测
│   └── test_studio_scripts.py        # 标准库 unittest 回归测试
├── AGENTS.md                         # Antigravity Remote Agent 自动加载的项目规则
└── README.md
```

## 1. 在 Antigravity Remote Project 中接入

1. 在 Antigravity Remote Projects 中关联本仓库 `https://github.com/qiwihui/gemini-3d-studio`。
2. 每次新建远端会话时,环境会自动执行 `.agents/environment.json` 中的 `install` 命令,安装 `uv`、`google-colab-cli` 与 `ffmpeg`。
3. 仓库根目录的 `AGENTS.md` 和 `.agents/skills/*/SKILL.md` 会被自动加载。
4. 不要把任何密钥或 token 写入 `.agents/environment.json` 或代码文件。

## 2. 配置 Google Colab CLI 认证

在 Antigravity Remote Project 的 Interactive Terminal 中完成一次认证。

方式 A (推荐,无浏览器弹窗,`--auth=adc`):

```bash
gcloud auth application-default login \
  --scopes=openid,https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/userinfo.email,https://www.googleapis.com/auth/colaboratory
```

四个 scope 必须同时带上。缺少 `colaboratory` 或 `userinfo.email` 会导致 Colab 后端返回 401。

方式 B (`--auth=oauth2`):

```bash
colab --auth=oauth2 sessions
```

验证环境与认证:

```bash
python3 scripts/doctor.py --check-auth
```

如果 `colab` 命令返回 401/403,先运行 `colab --auth=adc whoami` 核对当前邮箱与 scopes,不要运行 `colab auth` (`colab auth` 用于向 VM 内核注入 GCP 凭据,不解决 CLI 登录问题)。

## 3. 可选: 在 Google Drive 缓存 Blender

`scripts/colab_blender_worker.py` 按以下顺序查找 Blender 可执行文件:

1. 环境变量 `BLENDER_BIN`
2. `/content/drive/MyDrive/gemini-3d-studio/blender/blender`
3. `/content/tools/blender/blender`
4. 未找到时自动下载官方 Blender 4.5.3 Linux x64 压缩包并解压到 `/content/tools/blender`

在交互式 Colab 笔记本里把 Blender 4.5.3 解压到 MyDrive 的上述路径一次,后续任务可节省下载时间。注意不要在无人值守的 Agent 中调用 `colab drivemount`,该命令需要 TTY。

如果当前环境已登录 `gdrive` CLI,也可以通过可选脚本 `scripts/gdrive_cache.py` 缓存或恢复 Blender 安装包与镜头中间产物 (目录结构为 `gemini-3d-studio/cache/blender/` 与 `gemini-3d-studio/<shot>/intermediates/`):

```bash
python3 scripts/gdrive_cache.py status
python3 scripts/gdrive_cache.py sync-blender --version 4.5.3
python3 scripts/gdrive_cache.py restore-blender --version 4.5.3 --dest .cache/blender --extract
python3 scripts/gdrive_cache.py push-shot --shot first-shot --mp4 renders/first-shot/final_v2.mp4 --frames-dir renders/first-shot/frames --audio renders/first-shot/audio.wav --tag v2
python3 scripts/gdrive_cache.py pull-shot --shot first-shot --list
```

以上命令均支持 `--dry-run` 预演,且 `restore-blender` 与 `pull-shot` 默认校验 SHA256 并在未加 `--overwrite` 时拒绝覆盖已有文件。如需显式指定 Drive 根目录 ID,可传入 `--root-id <FOLDER_ID>` 或设置环境变量 `GDRIVE_CACHE_ROOT_ID`。

## 4. 跑通第一个 5 秒镜头 (`examples/first-shot`)

### 4.1 预演命令 (不消耗 GPU)

```bash
python3 scripts/colab_render.py --dry-run single --frame 50 --gpu T4
python3 scripts/colab_render.py --dry-run render --start 1 --end 120 --chunk 60 --gpu L4
```

### 4.2 单帧 4-pass 对齐与测速

先在 `T4` 上渲染第 50 帧的 `clay`、`wireframe`、`materials`、`final` 四个通道,确认构图、接触点和单帧耗时:

```bash
python3 scripts/colab_render.py single \
  --scene examples/first-shot/build_ball_scene.py \
  --frame 50 \
  --passes clay,wireframe,materials,final \
  --samples 32 \
  --gpu T4 \
  --out renders/first-shot/preview_f0050
```

### 4.3 分片渲染全序列 (120 帧,24 fps)

确认第 50 帧对齐无误后,按每片 60 帧提交 `L4` 渲染并生成 48 kHz 立体声弹跳音效:

```bash
python3 scripts/colab_render.py render \
  --scene examples/first-shot/build_ball_scene.py \
  --start 1 \
  --end 120 \
  --chunk 60 \
  --pass breakdown \
  --samples 64 \
  --gpu L4 \
  --audio \
  --out renders/first-shot
```

`colab_render.py` 会在 `finally` 块中自动调用 `colab stop -s <session>` 释放 VM。如需连续调试保留会话,显式加 `--keep-session`,调试结束后手动执行 `python3 scripts/colab_render.py stop --session gemini-3d`。

### 4.4 合成 MP4 与校验

```bash
python3 scripts/encode_mp4.py \
  --frames-dir renders/first-shot/frames \
  --pattern "frame_%04d.png" \
  --audio renders/first-shot/audio.wav \
  --fps 24 \
  --out renders/first-shot/final_v1.mp4

python3 scripts/studio_check.py \
  --check-shot renders/first-shot/frames \
  --expected-frames 120 \
  --mp4 renders/first-shot/final_v1.mp4
```

### 4.5 只读审片

把 `prompts/reviewer-prompt.md` 交给一个只读 subagent (或新建独立审片会话),让它通过 `read_file` 检查 4 张 PNG 和 MP4,按帧号指出缺陷。修改后优先重渲同一个问题帧对比,再补渲对应分片。

## 5. GPU 选型与成本习惯

- `T4`: 用于单帧对齐、材质调试、耗时估算。
- `L4` / `A100`: 用于最终 1080p Cycles 序列渲染。
- 如果账号暂无 `L4` 或 `A100` 配额 (`colab new` 返回 400),退回 `T4` 或降低 `--samples` 与分辨率。
- 不要在未测单帧耗时的情况下直接提交 120 帧序列。

## 6. 本地检查与测试

```bash
python3 scripts/test_studio_scripts.py -v
python3 scripts/studio_check.py --check-repo
python3 examples/first-shot/build_ball_scene.py --check-only
```
