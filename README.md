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
- （建议）**Hugging Face 只读令牌**：左侧栏「🔑 密钥」新增 `HF_TOKEN`，并开启「笔记本访问权限」。没有也能下载，只是请求过多时可能会限速。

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

- **①** 先检查 GPU 与驱动，不符合就直接停下、不会安装任何东西；通过才安装 ComfyUI（CUDA 13 版 PyTorch、节点管理器、[ListHelper](https://github.com/dseditor/ComfyUI-ListHelper) 节点组）。
- **②** 在后台启动 ComfyUI。
- **③** 用 Colab 内置代理开启界面：下方出现的链接显示成 `localhost` 也没关系，**直接点它**。

![① ② ③ 执行结果](docs/images/03_cells_1_to_3.png)

> ③ 需要浏览器登录**跟 Colab 同一个 Google 账号**。账号不同、或要把界面交给 AI 操作时，改用 **③-b**（cloudflare 网址）。
> ⚠️ ③-b 的网址没有密码，拿到的人都能用你的 GPU，不要贴到公开的地方。

### 3. ④ 下载模型

ComfyUI 确认正常之后才下载，避免装坏了还白抓 37 GB。

![下载模型](docs/images/04_download_models.png)

`USE_DRIVE_CACHE` 默认不勾：直接从 Hugging Face 下载最快。只有撞到 HF 流量上限时才勾选，改从「我的云端硬盘/H3_models」复制（第一次会顺便存一份）。

![从云端硬盘复制](docs/images/05_drive_cache.png)

### 4a. 基础版：开始玩 ComfyUI

到这里就装好了。在界面里拉节点、或把自己的工作流 JSON 拖进画面。节点管理器已开启，可以自由安装自定义节点。

### 4b. 数字人版：⑤ 上传照片 → ⑥ 粘贴提示词 → ⑦ 生成

数字人笔记本的 ② 会把工作流放进 ComfyUI 左侧的工作流列表，想看节点可以直接点开。

![工作流列表](docs/images/06_comfyui_workflow.png)

- **⑤** 上传一张人物照片。
- **⑥** 执行后下方出现大输入框，把整段提示词直接粘贴进去（不用管引号、换行），并设置秒数（5～15）、分辨率、seed。重新运行此单元格会保留已粘贴的内容。
- **⑦** 生成，完成后在笔记本里播放并自动下载。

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

`H3_Toybox.ipynb` 跑 ①②③ 三个单元格就好：ComfyUI 只在后台运行，用 Colab 内置代理直接开 H3 Toybox 网页（程序在 `toybox/`，说明在 [`toybox/README.md`](toybox/README.md)）。

- 下载约 50 GB：上面四个基础模型＋[dseditor/minimax-h3-studio-assets](https://huggingface.co/dseditor/minimax-h3-studio-assets) 的 LoRA、语义桥、潜空间放大器与 9B 提示词改写模型（各文件来源见该页）。不勾 `INCLUDE_REWRITER` 可省 7 GB，网页的改写开关会自动关掉。
- 节点组：T8 audio（语义桥）、SelfLift（两段采样）、H3 Motion Context（延伸视频）。
- 官方提示词指南不随本 repo 散布，② 会从 MiniMax 官方 repo 下载到 `toybox/guides/`。
- 本地版在 Windows 用 ComfyUI 内嵌 Python 直接跑 `toybox/server.py`；`config.json` 指定 ComfyUI 网址与 input 文件夹。

---

## 模型

| 文件 | 来源 | 大小 |
|---|---|---|
| `Minimax-h3_Singularity_x_10Eros-Max_PRISM_int8` | [OliviaRossi/Minimax-h3_Singularity-x-10Eros-Max_PRISM](https://huggingface.co/OliviaRossi/Minimax-h3_Singularity-x-10Eros-Max_PRISM) | 18.9 GB |
| `qwen3vl_32b_minimax_h3_nvfp4_awq` | [Comfy-Org/MiniMax-H3](https://huggingface.co/Comfy-Org/MiniMax-H3) | 14.6 GB |
| `minimax_h3_video_vae_int8_convrot` | Comfy-Org/MiniMax-H3 | 2.6 GB |
| `minimax_h3_audio_vae_fp32` | Comfy-Org/MiniMax-H3 | 0.6 GB |

主模型是 int8 融合模型，加速已融合，6 步出片，不需要另外挂 LoRA。各模型授权依照其来源。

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
- `workflows/H3_digital_human_api.json`：API 格式（⑦ 与 skill 用）
