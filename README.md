# MiniMax H3 × ComfyUI on Google Colab

在 Google Colab 上用 MiniMax H3 生成带声音的视频。H3 Toybox 提供网页创作界面和完整的 ComfyUI 后台，数字人笔记本则把照片、提示词和生成操作放在同一本笔记本里。

| 笔记本 | 适合做什么 | 在 Colab 中打开 |
| --- | --- | --- |
| **H3_Toybox.ipynb（主力推荐）** | 一键部署 Toybox 和 ComfyUI。支持多模态参考生成、首尾帧、纯文字、视频延伸、短片 Agent 和 P-H3 生图改图。用 ②-b 或 ②-c 打开原生 ComfyUI。 | [![在 Colab 中打开](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Mingtha/minimax-h3-colab/blob/main/H3_Toybox.ipynb) |
| **H3_Digital_Human.ipynb（轻量数字人）** | 分步启动 ComfyUI 和数字人工作流。上传一张人物照片、填写提示词即可在笔记本中生成视频，也可用桌面 AI Skill 远程驱动。 | [![在 Colab 中打开](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Mingtha/minimax-h3-colab/blob/main/H3_Digital_Human.ipynb) |

## 使用前准备

- 两本笔记本默认选 **G4 GPU**，也兼容 **A100 / L4**。在 Colab 的「运行时 → 更改运行时类型」中选择可用 GPU。启动前会检查 CUDA 算力 **≥ 8.0** 和 NVIDIA 驱动 **≥ 580**，T4 不支持。
- `HF_TOKEN` 可选。可在 ① 填 Hugging Face 只读令牌，也可通过 Colab 左侧「密钥」添加 `HF_TOKEN` 并授予笔记本访问权限。Toybox 开启「保存到云盘」且成功挂载时，表单里的令牌会记到「我的云端硬盘/`H3Toybox/secrets.json`」，以后可以留空。Toybox 在表单填 `__CLEAR__` 可清除已保存的令牌。

## H3 Toybox

运行 **① 一键部署并启动 H3 Toybox**。它会更新项目、安装环境、下载模型，启动 Toybox（8190）和 ComfyUI（8188），并提供 Toybox 的 Colab 代理入口。

| ① 的表单 | 默认值 | 用途 |
| --- | --- | --- |
| 主模型 | Sulphur-3 融合加速版 | 选择扩散模型预设。 |
| HF_TOKEN | 留空 | 用于访问 Hugging Face，可读取已保存的令牌。 |
| 保存到云盘 | 开 | 将 Toybox 素材、设置和成品保存到 `H3Toybox/`。挂载失败时会退回当前运行时。 |
| 云盘缓存模型 | 关 | 从云盘 `H3_models/` 读取模型缓存并补齐缺失文件。 |
| 清理旧主模型 | 关 | 清理 `diffusion_models/` 下本次未选用的其他 `.safetensors`，再检查磁盘空间。 |

- **②-a 重新打开 H3 Toybox 窗口**。代理链接失效时可重新生成入口。
- **②-b 打开 ComfyUI 界面**。直接使用已经启动的原生界面，可以编辑和运行自己的工作流。
- **②-c Cloudflare 备用隧道**。在「目标服务」选 `H3 Toybox (8190)` 或 `ComfyUI (8188)`，生成对应的临时链接。两条隧道可以同时运行。链接无需密码，请勿公开分享。
- **🔍 排错诊断**。检查两个服务的进程和端口、GPU 显存、内存、磁盘余量与关键日志。

Toybox 的参考模式支持图片、视频、声音，也可以从已有视频结尾继续生成。首尾帧模式可用首图、尾图或两张图，纯文字模式直接提交提示词。短片 Agent 将需求拆成多个片段，逐段生成独立的视频，完成后一次性拼接成片。Colab 默认使用 Gemini 规划，可切换到 OpenAI 兼容端点或本地模型。P-H3 支持文生图和最多 8 张图的编辑，第一张是待编辑图。

提示词改写默认用本地 9B，可切换 Gemini 或 OpenAI 兼容端点。远端规划或改写调用失败、拒答时自动回退到本地 9B，改写还会在参考模式结果不合格时回退。参考模式会修正常见时间戳格式。更多操作见 [Toybox 使用说明](toybox/README.md)。

## H3 数字人

1. **① 安装环境**。检查 GPU，并安装 ComfyUI、ListHelper 和适用的 Manager 依赖。
2. **② 启动 ComfyUI 与数字人工作流**。在 8188 启动服务，并把工作流放入 ComfyUI 左侧列表。
3. **③ 打开 ComfyUI**。通过 Colab 代理打开原生界面，可勾选「下载工作流」保存 JSON。需要临时外部链接时用 **③-b Cloudflare 备用隧道**。
4. **④ 下载模型**。选择主模型，按需勾选「云盘缓存模型」或「清理旧主模型」。完成后会同步数字人工作流使用的主模型和默认步数。
5. **⑤ 上传人物照片**。检查缩略图和尺寸。
6. **⑥ 提示词与参数**。填写英文描述，台词保留原文。可设置时长（5–15 秒，默认 10 秒）、分辨率（默认 0.4 百万像素）、随机种子和采样步数。换模型后可点「同步推荐步数」。
7. **⑦ 生成视频**。监视器显示任务进度，可停止生成。结束后在笔记本中播放，默认自动下载。

## 模型和采样默认值

| Sulphur-3 主模型 | 估算体积 | Toybox 快速 / 普通 | 数字人默认 |
| --- | ---: | --- | ---: |
| 融合加速版（TurboFusion，推荐） | 19.6 GiB | 8 步（低 4 + 高 4，Sol-Attn 稀疏） / 8 步（低 2 + 高 6，全注意力） | 8 步 |
| 官方轻量版（W4A8） | 10.7 GiB | 20 步（低 10 + 高 10） / 24 步（低 12 + 高 12） | 20 步 |
| 官方标准版（Raw INT8） | 19.5 GiB | 20 步（低 10 + 高 10） / 24 步（低 12 + 高 12） | 20 步 |

Toybox 默认用快速模式。TurboFusion 普通模式使用实测锐度更高的全注意力设置。LoRA 53（`pika_h3_flex_ref2va`）、400（`MysticXXX_MMH3-V2`）和 TST 时序稳定默认关闭。TurboFusion 部署跳过 LoRA 53（1.83 GiB）。「⚙ 设置 → 🎬 主模型」可切换参考图编码精度（`ref_image_size`），`match` 跟随视频分辨率，`max` 使用最高 2048 px 的原生精度。

- **两本共用** Qwen3-VL 32B 文本编码器（14.62 GiB）、FP16 视频 VAE（4.85 GiB）和 FP32 音频 VAE（0.57 GiB）。
- **Toybox 额外下载** LoRA、语义桥、潜空间放大器、W4A8 量化的 9B 改写模型（6.85 GiB）及 P-H3 资产（LoRA、文本编码器和 VAE，共约 9.55 GiB）。P-H3 默认复用当前 H3 主模型。① 也会取得 MiniMax 官方的提示词指南。
- **下载和缓存** 同时处理最多三个文件，较大文件逐个处理。可用时优先用 `aria2c` 多连接下载模型，其余通过 Hugging Face Hub 和 `hf_xet` 下载，传输失败时可回退到 Hub。启用云盘缓存时优先复制已有缓存，并将缺失文件补写回云盘。开始前按本次缺失文件估算空间，另预留 6 GiB。

## 配套 AI Skills

- [`h3-toybox-sulphur3-prompt`](skills/h3-toybox-sulphur3-prompt/SKILL.md) 为 Toybox 的视频、短片和 P-H3 生图编写提示词与参数建议。把整个目录放入 AI 客户端的 skills 目录即可使用。
- [`h3-colab-digital-human`](skills/h3-colab-digital-human/SKILL.md) 让能运行 PowerShell 或 Python 的桌面 AI 调用 ComfyUI API。运行数字人笔记本的 ①、②、③-b、④，把隧道链接、人物照片路径和中文需求交给 AI 即可。若使用 Toybox，运行 ① 后在 ②-c 选择 `ComfyUI (8188)`，提供该链接，并让 Skill 使用 ① 下载的模型。Skill 会按需获取官方提示词指南。

## 本地运行

先启动已有所需模型和节点的 ComfyUI，再用其 Python 运行 `python toybox/server.py`。在浏览器打开 `http://127.0.0.1:8190`。在数据目录的 `config.json` 中可通过 `comfy_url`、`comfy_input_dir` 和 `comfy_output_dir` 指定后台与输入输出目录。本地默认使用 Qwen 生图引擎，需要使用 P-H3 时可设置 `image.engine` 为 `ph3`。

| 环境变量 | 用途 |
| --- | --- |
| `H3TOYBOX_PORT` | Toybox 端口，默认 `8190`。 |
| `H3TOYBOX_DATA` | 素材、成品、任务和设置目录，默认是 `toybox/`。 |
| `H3TOYBOX_SECRETS` | API 密钥文件，默认是数据目录下的 `secrets.json`。 |
| `H3TOYBOX_LOCAL_CACHE` | 可选的本地媒体缓存目录。Colab 将数据存在云盘时自动启用本地缓存。 |

## 维护

修改 `tools/build_notebooks.py` 或 `tools/colab_runtime.py` 后，重新生成两本笔记本。生成时会检查数字人 API 工作流与 Skill 自带版本的一致性，并编译各代码格。

```bash
python3 tools/build_notebooks.py
```

| 目录 | 内容 |
| --- | --- |
| [`tools/`](tools/) | Colab 运行时、笔记本生成器和 ComfyUI 代理兼容插件。 |
| [`toybox/`](toybox/) | Toybox 服务、网页前端、工作流模板和提示词资料。 |
| [`workflows/`](workflows/) | 数字人的 ComfyUI 界面工作流和 API 工作流。 |
| [`skills/`](skills/) | Toybox 提示词与数字人远程生成的 AI Skills。 |

两个启动入口会检查 GPU、驱动和 CUDA 13 版 PyTorch，兼容时复用现有 PyTorch。带条件启用的 Manager 保留已有配置。Colab 代理会解码工作流路径中的 `%2F`，内置补充路由避免打开工作流时出现 404。ComfyUI 启动时启用 CORS 和响应压缩，备用隧道日志按端口写入文件，避免管道写满阻塞。
