# MiniMax H3 × ComfyUI on Google Colab

在 Google Colab 上用 L4 GPU 跑 **MiniMax H3**（影音一起生成的视频模型），不用自己的显卡。
只要有 **Google AI Pro** 订阅（附 Colab 计算单元）就能上手。

| 笔记本 | 用途 | 开启 |
|---|---|---|
| **H3_Basic_ComfyUI** | 基础学习：装好 ComfyUI＋H3 模型组，**不带工作流**，自己拉节点 | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Mingtha/minimax-h3-colab/blob/main/H3_Basic_ComfyUI.ipynb) |
| **H3_Digital_Human** | 数字人：一张人物照片＋一段提示词 → 会说话的视频；也可以交给桌面版 AI 用 skill 生成 | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Mingtha/minimax-h3-colab/blob/main/H3_Digital_Human.ipynb) |
| **H3_Toybox** 🧸 | 可爱的网页前端：参考生成／首尾帧／纯文字／延伸视频＋提示词改写与剩余时间；🖼 **选用的图片页面**（P-H3-Image 挂在同一颗 H3 上：文生图、最多 8 张图编辑，多约 10 GB）；🤖 短片 Agent（Gemini）。只开网页，不用碰 ComfyUI 界面（约 50 GB 模型，加生图约 60 GB） | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Mingtha/minimax-h3-colab/blob/main/H3_Toybox.ipynb) |

> 一律从上面的按钮开启：笔记本改版只要更新这个 repo，按钮永远开到最新版，不必再传新的分享网址。

---

## 需要准备

- **Google AI Pro 订阅**（Colab Pro 的计算单元）。L4 约每小时 1.5 个计算单元。
- 运行时选 **L4 GPU**。A100 也能跑但很耗点数；**T4 跑不动**（int8 模型需要 compute capability 8.0 以上）。
- （建议）**Hugging Face 只读令牌**：可直接填在笔记本 ① 的 `HF_TOKEN` 表单栏（H3 Toybox 开启云端硬盘与密钥保存时会自动记到 `H3Toybox/secrets.json`，下次留空也能自动读取），或在左侧栏「🔑 密钥」新增 `HF_TOKEN` 并开启「笔记本访问权限」。没有也能下载，只是请求过多时可能会限速。

## L4 实测时间

| 步骤 | 时间 |
|---|---|
| ① 检查环境＋安装 ComfyUI | 约 45 秒 |
| ② 启动 ComfyUI | 约 30 秒 |
| ④ 下载模型（约 37 GB） | 约 1 分钟 |
| 生成 10 秒视频（0.4 百万像素） | 约 4 分钟 |

---

## 操作步骤

### 1. 开启笔记本

点上方表格的 **Open in Colab**。也可以在 Colab 首页按「开启笔记本 → GitHub」，搜索 `Mingtha/minimax-h3-colab`。

![Colab 首页](docs/images/01_colab_home.png)
![从 GitHub 开启](docs/images/02_open_from_github.png)

开启后先到「运行时 → 更改运行时类型」选 **L4 GPU**。

### 2. 从上到下执行 ①②③

- **①** 先检查 GPU 与驱动，不符合就直接停下、不会安装任何东西；通过后安装 ComfyUI、节点管理器和 [ListHelper](https://github.com/dseditor/ComfyUI-ListHelper)。依赖优先由 `uv` 合并安装，已有 CUDA 13 版 PyTorch 时会跳过重装。
- **②** 在后台启动 ComfyUI。
- **③** 用 Colab 内置代理开启界面：下方出现的链接显示成 `localhost` 也没关系，**直接点它**。

![① ② ③ 执行结果](docs/images/03_cells_1_to_3.png)

> ③ 需要浏览器登录**跟 Colab 同一个 Google 账号**。账号不同、或要把界面交给 AI 操作时，改用 **③-b**（cloudflare 网址）。
> ⚠️ ③-b 的网址没有密码，拿到的人都能用你的 GPU，不要贴到公开的地方。

### 3. ④ 下载模型

确认 ComfyUI 正常运行后，在 `MODEL_PRESET` 选择要下载的扩散模型。默认是 Sulphur-3 融合加速版。

![下载模型](docs/images/04_download_models.png)

片场监视器显示每个文件的估算体积、状态与耗时。模型通过 `hf_xet` 并发下载，最多同时传输三个文件。开启 `USE_DRIVE_CACHE` 后优先从「我的云端硬盘/H3_models」复制，缺失文件从 Hugging Face 下载后写回 Drive。

下载前按本次缺失文件核算空间，并预留 6 GiB。切换模型时可勾选 `CLEAN_OTHER_MODELS`，先删除 `diffusion_models/` 目录中的其他 `.safetensors` 主模型，再核算空间。

![从云端硬盘复制](docs/images/05_drive_cache.png)

### 4a. 基础版：开始玩 ComfyUI

到这里就装好了。在界面里拉节点、或把自己的工作流 JSON 拖进画面。节点管理器已开启，可以自由安装自定义节点。

### 4b. 数字人版：⑤ 上传照片 → ⑥ 粘贴提示词 → ⑦ 生成

数字人笔记本的 ② 会把工作流放进 ComfyUI 左侧的工作流列表。需要将 JSON 拖入界面时，在 ③ 勾选 `DOWNLOAD_WORKFLOW_JSON`。

![工作流列表](docs/images/06_comfyui_workflow.png)

- **⑤** 上传一张人物照片，核对缩略图、尺寸和宽高比。
- **⑥** 执行后下方出现大输入框，把整段提示词直接粘贴进去，并设置秒数（5～15）、分辨率、seed 和采样步数。采样步数默认取 ④ 所选模型的建议值。更换主模型后可点击「同步模型推荐步数」。导演台同时显示英文词数与估算分辨率。
- **⑦** 在拍片监视器中查看队列状态、耗时与随机种子。点击「停止生成」可取消本次任务。完成后在笔记本内播放，取消勾选 `AUTO_DOWNLOAD` 可关闭自动下载。

![提示词输入框](docs/images/07_prompt_box.png)

提示词要照 MiniMax 官方的 Ref2VA 格式写（英文本文、台词保留原文）。可以请 AI 用官方 [`h3-prompt-writing`](https://github.com/MiniMax-AI/MiniMax-H3/tree/main/.claude/skills/h3-prompt-writing) skill 产生。

---

## 交给桌面版 AI：`h3-colab-digital-human` skill

`skills/h3-colab-digital-human/` 让能执行本地 PowerShell（或 Python）的桌面版 AI（Claude Desktop、ChatGPT Desktop 等）直接帮你生成：

1. 你在 Colab 跑 **①、②、③-b、④**（两本笔记本都可以），把 ③-b 的网址交给 AI。
2. 给 AI 一张人物照片的路径和一句中文需求（说什么、什么语气、几秒）。
3. AI 看照片写提示词 → 透过 ComfyUI API 上传、生成、下载视频到你的电脑。

安装：把 `skills/h3-colab-digital-human` 整个文件夹放进 AI 的 skills 目录。官方提示词指南不随本 repo 散布，skill 会引导 AI 从 MiniMax 官方 repo 下载（见 `references/H3_NOTICE.md`）。

## H3 Toybox：网页前端版

`H3_Toybox.ipynb` 运行 **① 一键部署并启动**即可打开 H3 Toybox 网页（说明见 [`toybox/README.md`](toybox/README.md)）。代理报 404 时用 **②-a** 重新打开窗口，需要备用链接时用 **②-b**。

- ① 并行拉取六个仓库，并与其他笔记本共用并发下载、Drive 缓存、磁盘核算和旧主模型清理。
- 在 ① 选择扩散模型。除扩散模型、文本编码器和两个 VAE 外，还会下载 LoRA、语义桥、潜空间放大器与 9B 提示词改写模型，来源见 [dseditor/minimax-h3-studio-assets](https://huggingface.co/dseditor/minimax-h3-studio-assets)。取消勾选 `INCLUDE_REWRITER` 可省 7 GB。
- 节点组：T8 audio（语义桥）、SelfLift（两段采样）、H3 Motion Context（延伸视频）。
- 官方提示词指南不随本 repo 散布，① 会从 MiniMax 官方 repo 下载到 `toybox/guides/`。
- ① 根据启动时的主模型自动匹配视频步数：TurboFusion 与 PRISM 为快速 8 步、标准 12 步，Sulphur-3 官方 W4A8 与 Raw INT8 为快速 20 步、标准 24 步。
- Toybox 网页已内置 HTTP Range 分段流式播放（拖动进度条流畅）、排队/运行中任务真取消、顶栏主模型显示、成品一键下载、`Ctrl+Enter` 提交与窄屏响应式布局。
- 本地版在 Windows 用 ComfyUI 内嵌 Python 直接跑 `toybox/server.py`；`config.json` 指定 ComfyUI 网址与 input 文件夹。

---

## 模型

| 扩散模型 | Hugging Face | 大小 | 特点 |
|---|---|---|---|
| Sulphur-3 融合加速版（默认推荐） | [Tri-PRISM TurboFusion INT8](https://huggingface.co/OliviaRossi/Minimax-H3-Sulphur3-10Erosmax-SingularityV2-TriPrism-TurboFusion) | 约 19.6 GiB | 内置 8 步 TurboFusion 加速，数字人默认 6 步 |
| Sulphur-3 官方轻量版 | [W4A8](https://huggingface.co/SulphurAI/Sulphur-3/blob/main/quantized/s3_w4a8.safetensors) | 约 10.7 GiB | 含 RL 的量化版，无内置加速，数字人建议 20 步 |
| Sulphur-3 官方标准版 | [Raw INT8](https://huggingface.co/SulphurAI/Sulphur-3/blob/main/quantized/s3_raw_int8.safetensors) | 约 19.5 GiB | 无 RL 的量化版，无内置加速，数字人建议 20 步 |
| 原版 PRISM | [Singularity x 10Eros-Max INT8](https://huggingface.co/OliviaRossi/Minimax-h3_Singularity-x-10Eros-Max_PRISM) | 约 19.0 GiB | 内置加速，数字人建议 6 步 |

四个扩散模型共用以下文件。各模型的许可协议见来源页面。

| 文件 | 来源 | 大小 |
|---|---|---|
| `qwen3vl_32b_minimax_h3_nvfp4_awq` | [Comfy-Org/MiniMax-H3](https://huggingface.co/Comfy-Org/MiniMax-H3) | 14.6 GB |
| `minimax_h3_video_vae_int8_convrot` | Comfy-Org/MiniMax-H3 | 2.6 GB |
| `minimax_h3_audio_vae_fp32` | Comfy-Org/MiniMax-H3 | 0.6 GB |

## 踩过的坑（笔记本里已处理）

| 症状 | 原因 | 处理 |
|---|---|---|
| cloudflare 网址开界面显示「拒绝访问」403 | 浏览器 Origin 与转进来的 Host 对不上 | 启动加 `--enable-cors-header` |
| cloudflare 网址卡在加载画面 | 通道输出接 PIPE 没人读，塞满就停 | 将输出写入文件 |
| Colab 代理下点开工作流列表出现 404 | 代理把网址里的 `%2F` 解开，路径变两段 | 预装一个补路由的小插件（`tools/userdata_slash_fix.py`） |
| 驱动版本太旧 | int8 ConvRot 需要 CUDA 13（驱动 580 以上） | ① 先检查，不符就停下 |

## 给维护者

三本笔记本由 `tools/build_notebooks.py` 产生，**不要直接改 ipynb**：

```bash
python tools/build_notebooks.py
```

- `workflows/H3_digital_human.json`：ComfyUI 界面格式工作流
- `workflows/H3_digital_human_api.json`：⑦ 使用的 API 工作流。生成脚本会核对它与 skill 中 API 工作流的核心节点、默认模型、步数与其他字段，允许提示词、照片和输出文件名前缀不同。
