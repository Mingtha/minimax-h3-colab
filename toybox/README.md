# H3 Toybox

一个接在 ComfyUI 后面的 MiniMax H3 网页前端（H3 Studio 改名重做，2026-10-30）。

本地先启动 ComfyUI（端口 8188），再用 ComfyUI 的 Python 执行 `toybox/server.py`，打开 `http://127.0.0.1:8190`。

## 三种模式

| 模式 | H3 任务 | 条件节点 | 改写用的指南 |
|---|---|---|---|
| 🧸 参考生成 | Ref2VA | `MiniMaxH3ReferenceToVideo`（图 9／视频 3／声音 3） | `guides/..._ref_en.md` |
| 🎞 首尾帧 | I2VA／FL2VA／L2VA（看放了几张） | `MiniMaxH3ImageToVideo` | `guides/..._base_en.md` |
| ✏️ 纯文字 | T2VA | `MiniMaxH3ImageToVideo`（不接图） | `guides/..._base_en.md` |

- 改写模型是 Ref2VA 训练的，base 任务它常回六段式；`normalize_base()` 会把它收回三段式，并重建第一行的对齐句（那一行是固定格式）。
- 指南来源：<https://huggingface.co/MiniMaxAI/MiniMax-H3/tree/main/docs>

## 🧵 延伸视频（参考模式）

在素材列表中勾选「延伸这段视频」，就可以从原片结尾继续生成：

1. ffmpeg 将原片最后 3 秒转换为 24 fps 和目标分辨率（`h3t_tail_*.mp4`）
2. `MiniMaxH3MotionContext`（NikoDemon80/ComfyUI-H3-Motion-Context）用原片末尾的 22 帧作为新片段开头的运动上下文，接在语义桥之后、采样器之前
3. 原片最后一帧同时当成一张参考图，告诉改写模型「从这一帧继续」
4. 解码后 `MiniMaxH3MotionContextTrim` 剪掉这 22 帧，再用 ffmpeg 把原片接上新片段 → `outputs/<job>_full.mp4`

SelfLift 采样器会把 `minimax_keyframes` 缩到低分辨率阶段，所以首尾帧与运动上下文都能直接接两段采样。

## 工作流改动（相对 WF.json）

- 拿掉只为预览存在的 `MiniMaxChunkFeedForward`(401) 与 `ModelPreviewOverrideKJ`(329)，SigmaShift(333) 直接接 scheduler／sampler
- `VHS_VideoCombine` 换成内置 `CreateVideo` ＋ `SaveVideo`（存到 `output/H3Toybox/`）
- 需要的插件：T8 audio（Semantic Bridge）、SelfLift、H3 Motion Context

## 进度与剩余时间

服务器用标准库自己连 ComfyUI 的 websocket（不需要 websocket-client），送件时带同一个 client_id，就收得到那个 prompt 的 executing／progress 事件。

- 阶段：排队 → 准备 → 低分辨率采样 → 高分辨率采样 → 解码存档 →（延伸）接回原片
- 预估：采样时用「已跑完的步」的中位数秒数外推；高分辨率步还没开始时，用历史的高／低步数比换算
- 每次跑完把各阶段时间（依像素×帧数正规化）以移动平均写进 `stats.json`，越用越准

## 切换主模型

在「⚙ 设置 → 主模型（扩散模型）」选择 ComfyUI 已下载的扩散模型，保存后对新任务生效。视频和 P-H3 生图共用主模型。桌面端也可在 `config.json` 的 `image.ph3.unet` 指定 P-H3 专用模型，留空时跟随主模型。

## 提示词改写的三种来源（设置页）

| 来源 | 说明 |
|---|---|
| 🧸 本地小模型（默认） | H3 官方 9B 改写模型的 W4A8 量化版，在 ComfyUI 的 `TextGenerate` 里跑 |
| 💎 Gemini | 填 API 密钥；模型默认 `gemini-3.8-flash`，列表另有 `gemini-3.5-flash-lite`，也可以自己输入；按「验证」会列出这把密钥可用的模型 |
| 🔌 OpenAI 兼容端点 | 端点网址、密钥（本地服务器可留空）、模型；「验证」送一个极短的 POST 确认端点可用，顺便读 `/models` |

- 三种来源吃的是同一份消息（`rewrite_message()`：system＝官方指南，user＝文字与图片交错）；base 任务的回复一律经过 `normalize_base()`。
- 密钥保存在服务器的 `secrets.json`，浏览器只收到 `has_key`；表单留空＝沿用、按「清除」才会删。

## ⚡ 快速模式（默认开）

SelfLift 会按当前 Sulphur-3 主模型是否内置加速自动匹配步数：TurboFusion 采用官方 8 步（快速模式 `4 低 + 4 高 + Sol-Attn` 稀疏加速；普通/质量模式 `2 低 + 6 高 + 全注意力`，实测锐度最高）；Sulphur-3 官方 W4A8 和 Raw INT8 为快速 20 步、标准 24 步（`steps_unaccelerated`）。`pika_h3_flex_ref2va`（53）、`MysticXXX_MMH3-V2`（400）与 `SelfLiftH3TST` 默认关闭以保证 Sulphur-3 最高锐度，TurboFusion 部署跳过 LoRA 53（1.83 GiB）。「⚙ 设置 → 🎬 主模型」中的参考图编码精度默认 `match`（跟随视频分辨率），也可用 `max`（原生高精度，最高 2048 px，增加耗时和显存）。

## 📁 素材库文件夹

素材可以拖进文件夹整理；拖到「🧸 全部素材」就移出来。文件夹只有一层，存在 `library/folders.json`，素材的 `folder` 栏位指向它。删文件夹不会删素材，素材会回到最外层。在文件夹里上传，或从生成结果「加入素材库」，都会直接放进目前的文件夹。

## 💾 资料放在哪里

用户做出来的东西都放在 `H3TOYBOX_DATA`（未设置就是程序文件夹本身）：`library/`（含 `folders.json`）、`outputs/`、`jobs.json`、`stats.json`、`config.json`、`ui_prefs.json`（界面生成参数偏好）。
API 密钥另外存在 `H3TOYBOX_SECRETS`（默认 `DATA/secrets.json`），不写进 `config.json`。
启动时 `restore_inputs()` 会把素材库里、但 ComfyUI input 文件夹缺的文件补回去（新的运行时 input 是空的）。

Colab ① 默认勾选「保存到云盘」，将数据存到「我的云端硬盘/H3Toybox」。取消勾选或挂载失败时改存 `/content/h3toybox_data`。ComfyUI 先写到运行时的 `/content/ComfyUI/output/`，Toybox 在启用云盘时会将任务的 ComfyUI 输出异步归档到数据目录下的 `output/`。API 密钥随数据目录保存在 `secrets.json`。成功挂载云盘后，在 ① 填一次 `HF_TOKEN` 就会存入同一文件，后续可留空。

## 已知

- 延伸接点后约第 2 帧有一帧几乎重复（帧差 1.5，正常约 19），播放时可能有 1/24 秒的顿点，尚未查明是哪一侧。

## Colab

在 `H3_Toybox.ipynb` 运行 **① 一键部署并启动 H3 Toybox**。完成后可以直接打开 Toybox（8190）和原生 ComfyUI（8188）。

- **安装**并行拉取 5 个仓库，优先用 `uv` 合并安装依赖。
- **下载**同时处理最多三个文件，优先用 `aria2c` 多连接下载模型，其余由 Hugging Face Hub 和 `hf_xet` 下载。勾选「云盘缓存模型」后优先读取云盘缓存并补写缺失文件，勾选「清理旧主模型」可先清理其他主模型。下载前会核算缺失文件和 6 GiB 余量。9B 改写和 P-H3 生图资产随 ① 下载。
- **启动**应用本次选择的主模型和默认步数。L4 运行时向服务传入 `H3TOYBOX_GPU_PROFILE=l4`。在系统内存低于 72 GiB 的运行时，9B 模型改写后会卸载。
- **②-a** 在 Colab 代理失效时重新打开 Toybox 窗口，**②-b** 打开原生 ComfyUI 界面，**②-c** 可下拉选择 Toybox 或 ComfyUI 生成备用隧道。

短片 Agent 逐段生成独立视频，全部完成后一次性拼接。远程规划或改写失败、拒答时自动回退到本地 9B。「停止」会结束后续分段生成；单个视频/图片任务支持在结果卡片点击「⏹ 停止」取消排队或中断生成，视频播放支持 HTTP Range 分段流式传输与一键下载。
