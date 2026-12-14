# -*- coding: utf-8 -*-
"""生成三个 Colab 笔记本（在 repo 根目录执行：python tools/build_notebooks.py）
  H3_Basic_ComfyUI.ipynb   基础：ComfyUI＋H3 模型组，不带工作流
  H3_Digital_Human.ipynb   数字人：基础＋工作流＋上传照片／粘贴提示词／生成
  H3_Toybox.ipynb          Toybox：通过网页前端生成图片和视频
修改笔记本时，请编辑此脚本并重新生成。"""
import json, os
from pathlib import Path
from pprint import pformat

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
api = json.loads(Path('workflows/H3_digital_human_api.json').read_text(encoding='utf-8'))
fix_src = Path('tools/userdata_slash_fix.py').read_text(encoding='utf-8')
ui_wf = Path('workflows/H3_digital_human.json').read_text(encoding='utf-8')
sample_prompt = api['7']['inputs']['prompt']
api['7']['inputs']['prompt'] = ''


def md(s):
    return {'cell_type': 'markdown', 'metadata': {}, 'source': s}


def code(s):
    return {'cell_type': 'code', 'metadata': {'cellView': 'form'}, 'execution_count': None, 'outputs': [], 'source': s}


MODEL_PRESETS = {
    'Sulphur-3 融合加速版 (Tri-PRISM TurboFusion INT8，推荐)': ('OliviaRossi/Minimax-H3-Sulphur3-10Erosmax-SingularityV2-TriPrism-TurboFusion', 'Sulphur3_10ErosMax_SingularityV2_TriPRISM_TurboFusion_realism_int8_convrot.safetensors', 6),
    'Sulphur-3 官方轻量版 (W4A8，10.7 GiB)': ('SulphurAI/Sulphur-3', 'quantized/s3_w4a8.safetensors', 20),
    'Sulphur-3 官方标准版 (Raw INT8，19.5 GiB)': ('SulphurAI/Sulphur-3', 'quantized/s3_raw_int8.safetensors', 20),
    '原版 PRISM (INT8，Singularity x 10Eros-Max)': ('OliviaRossi/Minimax-h3_Singularity-x-10Eros-Max_PRISM', 'Minimax-h3_Singularity_x_10Eros-Max_PRISM_int8.safetensors', 6),
}
MODEL_FORM = (
    f'MODEL_PRESET = {json.dumps(next(iter(MODEL_PRESETS)), ensure_ascii=False)} '
    f'#@param {json.dumps(list(MODEL_PRESETS), ensure_ascii=False)}\n'
    f'MODEL_PRESETS = {pformat(MODEL_PRESETS, sort_dicts=False)}\n'
    'model_repo, model_file, default_steps = MODEL_PRESETS[MODEL_PRESET]\n'
)
MODEL_TABLE = """
| 扩散模型 | 大小 | 数字人采样步数 |
|---|---|---|
| Sulphur-3 融合加速版（Tri-PRISM TurboFusion INT8，推荐） | 19.6 GiB | 6 步 |
| Sulphur-3 官方轻量版（W4A8，含 RL） | 10.7 GiB | 20 步 |
| Sulphur-3 官方标准版（Raw INT8，无 RL） | 19.5 GiB | 20 步 |
| 原版 PRISM（INT8，Singularity x 10Eros-Max） | 19.0 GiB | 6 步 |

"""

TQ = '"' * 3
cells = [
    md("""# MiniMax H3 数字人｜Colab 版（一张照片＋一段提示词 → 会说话的视频）

从上到下依次执行。**运行时请选 L4 GPU**（A100 也可以但很耗点数；T4 跑不动）。

| 步骤 | 做什么 | 时间（L4 实测） |
|---|---|---|
| ① 检查＋安装 | GPU／驱动不符就停下，不安装；通过才装 ComfyUI＋节点 | 约 1 分钟 |
| ② 启动 | 在后台启动 ComfyUI，工作流放进列表 | 约 1 分钟 |
| ③ 开界面 | Colab 内置代理（推荐）；③-b 是 cloudflare 备用 | 数秒 |
| ④ 下载模型 | 约 37 GB（ComfyUI 确定正常才下载） | 约 1 分钟 |
| ⑤ 上传照片 | 一张人物照片 | — |
| ⑥ 粘贴提示词 | 用 H3 提示词 skill 产生后整段粘贴 | — |
| ⑦ 生成 | 10 秒视频 | 约 4 分钟 |

只想用界面操作节点：跑 ①②③④ 就好。只想用表单生成视频：③ 可以跳过。

**Hugging Face 令牌（建议）**：左侧栏「🔑 密钥」新增 `HF_TOKEN`（请用**只读**令牌），并开启「笔记本访问权限」。

**交给桌面版 AI 生成**：跑 ①②③-b④，把 ③-b 的网址交给装了 `h3-colab-digital-human` skill 的 AI（skill 在 repo 的 `skills/`）。

④ 格可选择扩散模型，默认使用 Sulphur-3 融合加速版。下载后会同步更新 ComfyUI 工作流的模型和步数。模型组还包括官方 Qwen3-VL 文本编码器与 VAE。许可协议以各模型来源为准。
""" + MODEL_TABLE + """最新版：<https://github.com/Mingtha/minimax-h3-colab>"""),
    code("#@title ① 检查环境＋安装 ComfyUI（GPU 或驱动不符就停下，不会安装）\nFIX_SRC = " + repr(fix_src) + """
import torch, shutil, subprocess, sys, os
from pathlib import Path
if not torch.cuda.is_available():
    raise RuntimeError('没有 GPU：请到「运行时 → 更改运行时类型」选 L4 GPU，再重新运行此单元格')
cap = torch.cuda.get_device_capability(0)
drv = subprocess.run(['nvidia-smi', '--query-gpu=driver_version', '--format=csv,noheader'], capture_output=True, text=True).stdout.strip()
print('GPU:', torch.cuda.get_device_name(0), '| capability', cap, '| VRAM', round(torch.cuda.get_device_properties(0).total_memory / 2**30, 1), 'GiB')
print('驱动:', drv, '| 目前 PyTorch CUDA:', torch.version.cuda, '| 可用磁盘', round(shutil.disk_usage('/content').free / 2**30, 1), 'GiB')
if cap < (8, 0):
    raise RuntimeError(f'这张卡（capability {cap}）跑不动 int8 模型，没有安装任何东西。请换 L4（或 A100）再重新运行。')
if int(drv.split('.')[0]) < 580:
    raise RuntimeError(f'驱动 {drv} 不支持 CUDA 13（需要 580 以上），没有安装任何东西。请更换运行时（L4）再试。')
print('✅ 环境检查通过，开始安装')
# HF 令牌先放进环境变量：之后启动的 ComfyUI（含 ListHelper 的模型下载节点）都会沿用
try:
    from google.colab import userdata
    os.environ['HF_TOKEN'] = userdata.get('HF_TOKEN'); print('已读到 HF_TOKEN')
except Exception:
    print('没有设置 HF_TOKEN，之后改用匿名下载（请求过多时可能会限速）')
COMFY = Path('/content/ComfyUI')
if not COMFY.exists():
    subprocess.run(['git', 'clone', '--depth', '1', 'https://github.com/Comfy-Org/ComfyUI.git', str(COMFY)], check=True)
if not (torch.version.cuda or '').startswith('13'):
    print('安装 CUDA 13 版 PyTorch（int8 ConvRot 权重需要）…')
    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'torch', 'torchvision', 'torchaudio',
                    '--index-url', 'https://download.pytorch.org/whl/cu130'], check=True)
subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '-r', str(COMFY / 'requirements.txt'), 'huggingface_hub', 'hf_xet'], check=True)
# 预装 ListHelper 节点组（含 ModelDownloader：在界面里从 Hugging Face 抓模型）
LH = COMFY / 'custom_nodes' / 'ComfyUI-ListHelper'
if not LH.exists():
    subprocess.run(['git', 'clone', '--depth', '1', 'https://github.com/dseditor/ComfyUI-ListHelper.git', str(LH)], check=True)
subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '-r', str(LH / 'requirements.txt')], check=True)
# Colab 内置代理（③）会把网址的 %2F 解开，工作流列表点开会 404 → 装一个补路由的小插件
FIX = COMFY / 'custom_nodes' / 'colab_userdata_slash_fix'
FIX.mkdir(parents=True, exist_ok=True)
(FIX / '__init__.py').write_text(FIX_SRC, encoding='utf-8')
# 节点管理器（ComfyUI-Manager 已并入官方，用 pip 套件＋启动参数 --enable-manager）
if (COMFY / 'manager_requirements.txt').exists():
    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '-r', str(COMFY / 'manager_requirements.txt')], check=True)
out = subprocess.run([sys.executable, '-c', 'import torch;print(torch.__version__, torch.version.cuda, torch.cuda.is_available())'],
                     capture_output=True, text=True)
print('ComfyUI 会用的 PyTorch：', out.stdout.strip(), out.stderr[-300:])
"""),
    code("#@title ② 启动 ComfyUI（后台运行）＋把 H3 数字人工作流放进列表\nUI_WORKFLOW = " + repr(ui_wf) + """
import subprocess, time, urllib.request, sys
# --enable-cors-header：经 cloudflare 通道开界面时，浏览器的 Origin（trycloudflare 网址）
# 跟转进来的 Host（127.0.0.1）对不上，ComfyUI 默认会回 403「拒绝访问」；开这个参数才放行。
if 'server' in globals() and server.poll() is None:
    server.terminate(); server.wait(); print('已关闭旧的 ComfyUI，重新启动')
# --enable-compress-response-body：界面要抓一大包节点列表和前端文件，压缩后走通道快很多。
# 节点管理器安全等级：normal- ＝可从列表装节点，也可用 Git 网址安装（本地模式下）。
# 这台 Colab 用完即丢；但 HF_TOKEN 在环境变量里，自定义节点读得到 → HF 令牌请用「只读」的。
cfg = COMFY / 'user' / '__manager' / 'config.ini'
cfg.parent.mkdir(parents=True, exist_ok=True)
if not cfg.exists():
    cfg.write_text('[default]\\nsecurity_level = normal-\\n', encoding='utf-8')
# 工作流放进列表（③、③-b 都看得到）；文件名用英文，避免网址编码在代理上出问题
wf_dir = COMFY / 'user' / 'default' / 'workflows'
wf_dir.mkdir(parents=True, exist_ok=True)
(wf_dir / 'H3_digital_human.json').write_text(UI_WORKFLOW, encoding='utf-8')
for old_name in ('H3數字人.json', 'H3数字人.json'):
    old_cn = wf_dir / old_name
    if old_cn.exists(): old_cn.unlink()
Path('/content/H3_digital_human.json').write_text(UI_WORKFLOW, encoding='utf-8')
log = open('/content/comfyui.log', 'w')
server = subprocess.Popen([sys.executable, 'main.py', '--listen', '127.0.0.1', '--port', '8188', '--enable-cors-header', '--enable-manager', '--enable-compress-response-body'],
                          cwd=str(COMFY), stdout=log, stderr=subprocess.STDOUT)
for i in range(180):
    try:
        urllib.request.urlopen('http://127.0.0.1:8188/system_stats', timeout=2)
        print('ComfyUI 已启动'); break
    except Exception:
        time.sleep(2)
else:
    print(open('/content/comfyui.log').read()[-3000:])
    raise RuntimeError('ComfyUI 没有启动成功，看上面的日志')
"""),
    code("""#@title ③ 开启 ComfyUI 界面（推荐：Colab 内置代理，快、稳、网址不外流）
# 执行后下面会出现一个链接；显示成 localhost 也没关系，直接点它就会开新页面。
# ⚠️ 开页面的浏览器必须登录「跟这本 Colab 同一个 Google 账号」；账号不同就改用下一个单元格 ③-b。
from google.colab import output
output.serve_kernel_port_as_window(8188)
# 如果左侧工作流列表打不开（404），按下面下载 JSON，直接拖进 ComfyUI 画面就好
from google.colab import files
files.download('/content/H3_digital_human.json')
"""),
    code("""#@title ③-b（备用）用 cloudflare 网址开界面：浏览器登录的 Google 账号和 Colab 不同时用此单元格
# 会产生一个 trycloudflare 网址，点开就是 ComfyUI；也是交给桌面版 AI 操作时要给的网址。
# ⚠️ 网址没有密码，拿到的人都能用你的 GPU —— 不要贴到公开的地方。
import subprocess, re, time, json, urllib.request
if not Path('/content/cloudflared').exists():
    subprocess.run(['wget', '-q', '-O', '/content/cloudflared',
                    'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64'], check=True)
    subprocess.run(['chmod', '+x', '/content/cloudflared'], check=True)
# 通道的输出写进文件，不要接 PIPE：PIPE 没人读会塞满，通道就卡住，网页停在加载画面
if 'tun' in globals() and tun.poll() is None:
    tun.terminate(); tun.wait()
open('/content/cloudflared.log', 'w').close()
tun = subprocess.Popen(['/content/cloudflared', 'tunnel', '--no-autoupdate', '--url', 'http://127.0.0.1:8188'],
                       stdout=open('/content/cloudflared.log', 'a'), stderr=subprocess.STDOUT)
url = None
for i in range(60):
    time.sleep(1)
    m = re.search(r'https://[a-z0-9-]+\\.trycloudflare\\.com', open('/content/cloudflared.log').read())
    if m:
        url = m.group(0); break
print('👉 ComfyUI 界面：', url or '（没拿到网址，看 /content/cloudflared.log）')
"""),
    code("""#@title ④ 下载模型（约 37 GB）
# 默认直接从 Hugging Face 下载（最快）。HF 令牌已在 ① 读入。
# 只有在 Hugging Face 撞到流量上限时，才勾选 USE_DRIVE_CACHE：
#   勾选后会从「我的云端硬盘/H3_models」复制（比 HF 慢），云端硬盘没有的文件才去 HF 抓并顺便存一份。
""" + MODEL_FORM + """USE_DRIVE_CACHE = False  #@param {type:"boolean"}
from huggingface_hub import hf_hub_download
import shutil, os
CACHE = None
if USE_DRIVE_CACHE:
    from google.colab import drive
    drive.mount('/content/drive')
    CACHE = Path('/content/drive/MyDrive/H3_models'); CACHE.mkdir(parents=True, exist_ok=True)
files = [
    (model_repo, model_file, 'diffusion_models'),
    ('Comfy-Org/MiniMax-H3', 'text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors', 'text_encoders'),
    ('Comfy-Org/MiniMax-H3', 'vae/minimax_h3_video_vae_int8_convrot.safetensors', 'vae'),
    ('Comfy-Org/MiniMax-H3', 'vae/minimax_h3_audio_vae_fp32.safetensors', 'vae'),
]
for repo, name, folder in files:
    target = COMFY / 'models' / folder / Path(name).name
    target.parent.mkdir(parents=True, exist_ok=True)
    cached = CACHE / Path(name).name if CACHE else None
    if not target.is_file():
        if cached and cached.is_file():
            print('从云端硬盘复制', cached.name); shutil.copy(str(cached), str(target))
        else:
            got = Path(hf_hub_download(repo_id=repo, filename=name, local_dir='/content/hf'))
            shutil.move(str(got), str(target))
    if cached and not cached.is_file():
        print('存一份到云端硬盘', cached.name); shutil.copy(str(target), str(cached))
    print(folder, target.name, f'{target.stat().st_size / 2**30:.1f} GiB')
SELECTED_UNET = Path(model_file).name
SELECTED_STEPS = default_steps
print('🎬 主模型：', SELECTED_UNET, '；采样步数：', SELECTED_STEPS)
if default_steps > 6:
    print('所选模型未内置加速，数字人建议采样 20 步。')
wf_path = COMFY / 'user' / 'default' / 'workflows' / 'H3_digital_human.json'
if wf_path.is_file():
    import json
    wf = json.loads(wf_path.read_text(encoding='utf-8'))
    nodes = {node['id']: node for node in wf['nodes']}
    for node_id, index, name, value in ((1, 0, 'unet_name', SELECTED_UNET), (54, 2, 'steps', SELECTED_STEPS)):
        node = nodes[node_id]
        node['widgets_values'][index] = value
        if 'widgets_values_named' in node:
            node['widgets_values_named'][name] = value
    workflow = json.dumps(wf, ensure_ascii=False, indent=2)
    wf_path.write_text(workflow, encoding='utf-8')
    Path('/content/H3_digital_human.json').write_text(workflow, encoding='utf-8')
"""),
    code("""#@title ⑤ 上传人物照（一张）
from google.colab import files
from IPython.display import Image as _Img, display
up = files.upload()
IMAGE_NAME = list(up)[0]
(COMFY / 'input').mkdir(exist_ok=True)
(COMFY / 'input' / IMAGE_NAME).write_bytes(up[IMAGE_NAME])
display(_Img(data=up[IMAGE_NAME], width=320))
"""),
    code("#@title ⑥ 粘贴提示词＋设置（执行后下方会出现输入框）\n"
         "# 执行此单元格后，下面会出现一个大的输入框：把 skill 产生的整段提示词直接粘贴进去就好，\n"
         "# 不用管引号、换行。粘贴后无需再执行此单元格，直接执行 ⑦。\n"
         "import ipywidgets as W\n"
         "from IPython.display import display\n"
         "SAMPLE_PROMPT = " + repr(sample_prompt) + "\n"
         """_keep = prompt_box.value if 'prompt_box' in globals() else SAMPLE_PROMPT   # 重新运行此单元格会保留已粘贴的内容
prompt_box = W.Textarea(value=_keep, placeholder='把整段提示词贴在这里',
                        layout=W.Layout(width='100%', height='320px'))
dur_box = W.IntSlider(value=10, min=5, max=15, step=1, description='秒数')
mp_box = W.FloatText(value=0.4, description='百万像素')
seed_box = W.IntText(value=-1, description='seed（-1 随机）')
steps_box = W.IntSlider(value=SELECTED_STEPS if 'SELECTED_STEPS' in globals() else 6, min=4, max=30, step=1, description='采样步数')
clear_btn = W.Button(description='清空输入框')
clear_btn.on_click(lambda _: setattr(prompt_box, 'value', ''))
count = W.HTML()
def _count(change=None):
    n = len(prompt_box.value.split())
    count.value = f'<b>{n}</b> 个英文字（官方建议 350～500）'
prompt_box.observe(_count, names='value'); _count()
display(W.VBox([W.HBox([clear_btn, count]), prompt_box, dur_box, mp_box, seed_box, steps_box]))
"""),
    code("#@title ⑦ 生成视频\n"
         "import json, random, time, urllib.request\n"
         "from IPython.display import Video, display\n"
         "WORKFLOW = json.loads(" + repr(json.dumps(api, ensure_ascii=False)) + ")\n"
         """p = json.loads(json.dumps(WORKFLOW))
PROMPT = prompt_box.value.strip()
assert PROMPT, '⑥ 的输入框是空的，请先粘贴提示词'
print('这次送出的提示词开头：', PROMPT[:160].replace(chr(10), ' '), '…（共', len(PROMPT.split()), '字）')
DURATION_SECONDS, MEGAPIXELS, SEED = dur_box.value, mp_box.value, seed_box.value
p['7']['inputs']['prompt'] = PROMPT
p['5']['inputs']['image'] = IMAGE_NAME
p['56']['inputs']['value'] = int(DURATION_SECONDS)
p['61']['inputs']['megapixels'] = float(MEGAPIXELS)
p['54']['inputs']['seed'] = SEED if SEED >= 0 else random.randint(0, 2**50)
p['1']['inputs']['unet_name'] = SELECTED_UNET if 'SELECTED_UNET' in globals() else p['1']['inputs']['unet_name']
p['54']['inputs']['steps'] = int(steps_box.value)
print('🎬 主模型：', p['1']['inputs']['unet_name'], '；采样步数：', p['54']['inputs']['steps'])
req = urllib.request.Request('http://127.0.0.1:8188/prompt', data=json.dumps({'prompt': p}).encode(),
                             headers={'Content-Type': 'application/json'})
try:
    pid = json.loads(urllib.request.urlopen(req).read())['prompt_id']
except urllib.error.HTTPError as e:
    raise RuntimeError(e.read().decode()[:2000])
t0 = time.time(); print('已送出，生成中…（seed', p['54']['inputs']['seed'], '）')
while True:
    time.sleep(10)
    h = json.loads(urllib.request.urlopen('http://127.0.0.1:8188/history/' + pid).read())
    if pid in h:
        st = h[pid]['status']
        if st.get('status_str') == 'error':
            print(json.dumps(st, ensure_ascii=False)[:3000]); raise RuntimeError('生成失败')
        break
    print(f'  {int(time.time() - t0)} 秒', end='\\r')
vids = [v for o in h[pid]['outputs'].values() for v in o.get('images', []) + o.get('videos', []) if v['filename'].endswith('.mp4')]
out = COMFY / 'output' / vids[0]['subfolder'] / vids[0]['filename']
print(f'完成，{(time.time() - t0) / 60:.1f} 分钟：', out)
display(Video(str(out), embed=True, width=640))
from google.colab import files; files.download(str(out))
"""),
    code("""#@title 🔍 出问题时跑此单元格：看 GPU 与 ComfyUI 日志
import subprocess
print(subprocess.run(['nvidia-smi'], capture_output=True, text=True).stdout)
log = open('/content/comfyui.log', encoding='utf-8', errors='ignore').read()
keys = ('error', 'Error', 'int8', 'quant', 'fallback', 'out of memory', 'loaded', 'Prompt executed')
print('\\n'.join(l for l in log.splitlines() if any(k in l for k in keys))[-4000:])
"""),
]


def without(cell, *snippets):
    """从共用单元格拿掉数字人专用的片段；片段找不到就报错，避免改了上面却静默没拿掉。"""
    src = cell['source']
    for s in snippets:
        assert s in src, '找不到要拿掉的片段：' + s[:60]
        src = src.replace(s, '')
    return dict(cell, source=src)


HEAD_BASIC = md("""# MiniMax H3｜ComfyUI 基础版（Colab）

在 Colab 上装好 ComfyUI 与 MiniMax H3 模型组，**不带任何工作流**——开好界面后自己拉节点、或拖入自己的工作流学习。
从上到下依次执行。**运行时请选 L4 GPU**（A100 也可以但很耗点数；T4 跑不动）。

| 步骤 | 做什么 | 时间（L4 实测） |
|---|---|---|
| ① 检查＋安装 | GPU／驱动不符就停下，不安装；通过才装 ComfyUI＋节点管理器＋ListHelper | 约 1 分钟 |
| ② 启动 | 在后台启动 ComfyUI | 约 1 分钟 |
| ③ 开界面 | Colab 内置代理（推荐）；③-b 是 cloudflare 备用 | 数秒 |
| ④ 下载模型 | 约 37 GB（ComfyUI 确定正常才下载） | 约 1 分钟 |

想直接做「会说话的数字人」：改开同一个 repo 的 `H3_Digital_Human.ipynb`。

**Hugging Face 令牌（建议）**：左侧栏「🔑 密钥」新增 `HF_TOKEN`（请用**只读**令牌），并开启「笔记本访问权限」。

④ 格可选择扩散模型，默认使用 Sulphur-3 融合加速版。模型组还包括官方 Qwen3-VL 文本编码器与 VAE。许可协议以各模型来源为准。
""" + MODEL_TABLE + """最新版：<https://github.com/Mingtha/minimax-h3-colab>""")

C2_BASIC = without(cells[2],
    '＋把 H3 数字人工作流放进列表\nUI_WORKFLOW = ' + repr(ui_wf),
    """# 工作流放进列表（③、③-b 都看得到）；文件名用英文，避免网址编码在代理上出问题
wf_dir = COMFY / 'user' / 'default' / 'workflows'
wf_dir.mkdir(parents=True, exist_ok=True)
(wf_dir / 'H3_digital_human.json').write_text(UI_WORKFLOW, encoding='utf-8')
for old_name in ('H3數字人.json', 'H3数字人.json'):
    old_cn = wf_dir / old_name
    if old_cn.exists(): old_cn.unlink()
Path('/content/H3_digital_human.json').write_text(UI_WORKFLOW, encoding='utf-8')
""")
C3_BASIC = without(cells[3], """# 如果左侧工作流列表打不开（404），按下面下载 JSON，直接拖进 ComfyUI 画面就好
from google.colab import files
files.download('/content/H3_digital_human.json')
""")

# ---------------------------------------------------------------- H3 Toybox（网页前端）
# ComfyUI 只作为后台引擎、不开它的界面；浏览器只开 toybox/ 这个前端（Colab 内置代理）。
TOYBOX = [
    md("""# H3 Toybox｜Colab 版（可爱的 MiniMax H3 网页前端）

把想象丢进玩具箱，摇一摇就变成视频 🧸 ComfyUI 只在后台运行，**不用开 ComfyUI 界面**，所有操作都在 H3 Toybox 网页里。

从上到下依次执行。**运行时请选 L4 GPU**（A100 也可以但很耗点数；T4 跑不动）。

| 步骤 | 做什么 |
|---|---|
| ① 检查＋安装 | GPU／驱动不符就停下；通过才装 ComfyUI、3 个节点组、H3 Toybox |
| ② 下载模型 | 约 50 GB（含 7 GB 的提示词改写模型，可以不勾）；勾「加装生图」再多约 10 GB |
| ③ 启动＋开网页 | 在后台启动 ComfyUI 与 H3 Toybox，用 Colab 内置代理开网页；作品默认存到云端硬盘「H3Toybox」文件夹 |
| ③-b | 浏览器的 Google 账号和 Colab 不同时，改用 cloudflare 网址 |

**网页里能做的事**
- 🖼 **图片**（选用）：文生图，或拿最多 8 张图做编辑（换表情、换衣服、换风格、把人放进场景）。用 [P-H3-Image](https://huggingface.co/PrunaAI/P-H3-Image-Comfy) 挂在同一颗 H3 模型上，只多约 10 GB
- 🤖 **短片 Agent**：一句话规划成多段短片（要先在 ⚙ 设置填 Gemini 密钥）
- 🧸 **参考生成**：图片 9 张／视频 3 段／音频 3 段当参考，提示词里用 `@图片1` 标记
- 🎞 **首尾帧**：只放首帧、只放尾帧、或两张都放
- ✏️ **纯文字**：只靠一段描述
- 🧵 **延伸视频**：参考视频勾「延伸这段视频」，新片段会从它的最后一帧接下去，并自动接回原片
- ✨ **提示词改写**：把中文描述扩写成 H3 规格的英文提示词（改写结果默认收起来）。默认用 H3 官方的 9B 改写模型；也可以在 ⚙ 设置改用 **Gemini** 或 **OpenAI 兼容端点**
- ⚡ **快速模式**（默认开）：8 步出片；关掉是 12 步
- 📁 **素材库文件夹**：把图片、视频、声音拖进文件夹整理
- 每个视频都会显示目前做到哪一步、还要多久

**Hugging Face 令牌（建议）**：左侧栏「🔑 密钥」新增 `HF_TOKEN`（请用**只读**令牌），并开启「笔记本访问权限」。

② 格可选择扩散模型，默认使用 Sulphur-3 融合加速版。网页「⚙ 设置」可切换已下载的主模型。模型组还包括官方 Qwen3-VL 文字编码器与 VAE；LoRA、语义桥、潜空间放大器与改写模型镜像在 [dseditor/minimax-h3-studio-assets](https://huggingface.co/dseditor/minimax-h3-studio-assets)（各文件来源见该页）。许可协议以各模型来源为准。
""" + MODEL_TABLE + """最新版：<https://github.com/Mingtha/minimax-h3-colab>"""),
    code("""#@title ① 检查环境＋安装 ComfyUI、节点与 H3 Toybox（GPU 或驱动不符就停下，不会安装）
import torch, shutil, subprocess, sys, os
from pathlib import Path
if not torch.cuda.is_available():
    raise RuntimeError('没有 GPU：请到「运行时 → 更改运行时类型」选 L4 GPU，再重新运行此单元格')
cap = torch.cuda.get_device_capability(0)
drv = subprocess.run(['nvidia-smi', '--query-gpu=driver_version', '--format=csv,noheader'], capture_output=True, text=True).stdout.strip()
print('GPU:', torch.cuda.get_device_name(0), '| capability', cap, '| VRAM', round(torch.cuda.get_device_properties(0).total_memory / 2**30, 1), 'GiB')
print('驱动:', drv, '| 可用磁盘', round(shutil.disk_usage('/content').free / 2**30, 1), 'GiB')
if cap < (8, 0):
    raise RuntimeError(f'这张卡（capability {cap}）跑不动 int8 模型，没有安装任何东西。请换 L4（或 A100）再重新运行。')
if int(drv.split('.')[0]) < 580:
    raise RuntimeError(f'驱动 {drv} 不支持 CUDA 13（需要 580 以上），没有安装任何东西。请更换运行时（L4）再试。')
if shutil.disk_usage('/content').free < 72 * 2**30:
    raise RuntimeError('磁盘剩不到 72 GiB，放不下约 60 GB 的模型。请更换运行时。')
print('✅ 环境检查通过，开始安装')
try:
    from google.colab import userdata
    os.environ['HF_TOKEN'] = userdata.get('HF_TOKEN'); print('已读到 HF_TOKEN')
except Exception:
    print('没有设置 HF_TOKEN，之后改用匿名下载（请求过多时可能会限速）')

def clone(url, dest):
    if not Path(dest).exists():
        subprocess.run(['git', 'clone', '--depth', '1', url, str(dest)], check=True)
    else:
        subprocess.run(['git', '-C', str(dest), 'pull', '--ff-only'], check=False)

COMFY = Path('/content/ComfyUI')
clone('https://github.com/Comfy-Org/ComfyUI.git', COMFY)
if not (torch.version.cuda or '').startswith('13'):
    print('安装 CUDA 13 版 PyTorch（int8 ConvRot 权重需要）…')
    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'torch', 'torchvision', 'torchaudio',
                    '--index-url', 'https://download.pytorch.org/whl/cu130'], check=True)
subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '-r', str(COMFY / 'requirements.txt'), 'huggingface_hub', 'hf_xet'], check=True)
# 工作流用到的三个节点组（都不会动到 PyTorch）
NODES = {
    'minimax-h3-audio-t8': 'https://github.com/T8mars/comfyui-minimax-h3-audio-T8',        # 语义桥 Semantic Bridge
    'comfyui-SelfLift': 'https://github.com/facok/comfyui-SelfLift',                      # 低分辨率→潜空间放大→高分辨率
    'ComfyUI-H3-Motion-Context': 'https://github.com/NikoDemon80/ComfyUI-H3-Motion-Context',  # 延伸视频（运动上下文）
}
for name, url in NODES.items():
    clone(url, COMFY / 'custom_nodes' / name)
# 导演 Skill 只是文字档：放在 custom_nodes 外面，不加载它的节点
clone('https://github.com/T8mars/comfyui-minimax-h3-prompt-enhancer-T8', '/content/t8-enhancer')
# H3 Toybox 本体
clone('https://github.com/Mingtha/minimax-h3-colab.git', '/content/minimax-h3-colab')
APP = Path('/content/minimax-h3-colab/toybox')
print('ffmpeg:', shutil.which('ffmpeg') or '没有（延伸视频会失败）')
out = subprocess.run([sys.executable, '-c', 'import torch;print(torch.__version__, torch.version.cuda, torch.cuda.is_available())'],
                     capture_output=True, text=True)
print('ComfyUI 会用的 PyTorch：', out.stdout.strip(), out.stderr[-300:])
print('✅ 安装完成')
"""),
    code("""#@title ② 下载模型（约 50 GB）
# 默认直接从 Hugging Face 下载（最快）。HF 令牌已在 ① 读入。
# 只有在 Hugging Face 撞到流量上限时，才勾选 USE_DRIVE_CACHE：
#   勾选后会从「我的云端硬盘/H3_models」复制（比 HF 慢），云端硬盘没有的文件才去 HF 抓并顺便存一份。
""" + MODEL_FORM + """USE_DRIVE_CACHE = False  #@param {type:"boolean"}
#@markdown 不勾就少下载 7 GB：网页的本地改写会关掉，可以到 ⚙ 设置改用 Gemini 或 OpenAI 端点改写。
INCLUDE_REWRITER = True  #@param {type:"boolean"}
#@markdown 🖼 加装生图（多约 10 GB）：网页的「图片」页面可以文生图、拿最多 8 张图做编辑。挂在同一颗 H3 模型上。
INSTALL_IMAGE = True  #@param {type:"boolean"}
from huggingface_hub import hf_hub_download
import shutil, time
CACHE = None
if USE_DRIVE_CACHE:
    from google.colab import drive
    drive.mount('/content/drive')
    CACHE = Path('/content/drive/MyDrive/H3_models'); CACHE.mkdir(parents=True, exist_ok=True)
ASSETS = 'dseditor/minimax-h3-studio-assets'
files = [  # (repo, 文件, 放到 models/ 底下的哪里)
    (model_repo, model_file, 'diffusion_models'),
    ('Comfy-Org/MiniMax-H3', 'text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors', 'text_encoders'),
    ('Comfy-Org/MiniMax-H3', 'vae/minimax_h3_video_vae_int8_convrot.safetensors', 'vae'),
    ('Comfy-Org/MiniMax-H3', 'vae/minimax_h3_audio_vae_fp32.safetensors', 'vae'),
    # pika flex Ref2VA（2026-11-04 取代 dmad）：视频与 32×32 TTS 共用这一颗
    ('Comfy-Org/MiniMax-H3', 'loras/pika_h3_flex_ref2va_v1_bf16.safetensors', 'loras'),
] + [(ASSETS, f, str(Path(f).parent)) for f in [
    'loras/minimax_h3_turbo_v4_step600_ema_DasiwaREF2VAHybridV1_0_curveproj1025_compat_v001.safetensors',
    'loras/MysticXXX_MMH3-V2.safetensors',
    'loras/H3_Combat_V2.safetensors',
    'loras/Motion_Repair.safetensors',
    'loras/H3_SPEED_slider.safetensors',
    'semantic_bridge/t8_compat/BUNNY_H3_ActionLogic_Bridge_V1_T8_Compat.safetensors',
    'latent_upscale_models/minimax_h3_latent_upscaler_3d_fp16_V2.safetensors',
] + (['text_encoders/minimax_h3_rewriter_ref2va_qwen3.5_9b_w4a8.safetensors'] if INCLUDE_REWRITER else [])] + ([
    ('PrunaAI/P-H3-Image-Comfy', 'loras/p-h3-image_lora_bf16.safetensors', 'loras'),
    ('PrunaAI/P-H3-Image-Comfy', 'text_encoders/p-h3-image_text_encoder_int8_convrot.safetensors', 'text_encoders'),
    ('PrunaAI/P-H3-Image-Comfy', 'vae/p-h3-image_vae_int8_convrot.safetensors', 'vae'),
] if INSTALL_IMAGE else [])
t0 = time.time()
for repo, name, folder in files:
    target = COMFY / 'models' / folder / Path(name).name
    target.parent.mkdir(parents=True, exist_ok=True)
    cached = CACHE / Path(name).name if CACHE else None
    if not target.is_file():
        if cached and cached.is_file():
            print('从云端硬盘复制', cached.name); shutil.copy(str(cached), str(target))
        else:
            got = Path(hf_hub_download(repo_id=repo, filename=name, local_dir='/content/hf'))
            shutil.move(str(got), str(target))
    if cached and not cached.is_file():
        print('存一份到云端硬盘', cached.name); shutil.copy(str(target), str(cached))
    print(f'{folder:<28} {target.name[:60]:<60} {target.stat().st_size / 2**30:5.1f} GiB')
SELECTED_UNET = Path(model_file).name
print('🎬 主模型：', SELECTED_UNET)
# 官方提示词写作指南（改写模型照它写）
GUIDES = APP / 'guides'; GUIDES.mkdir(exist_ok=True)
for g in ('VIDEO_PROMPT_WRITING_GUIDE_ref_en.md', 'VIDEO_PROMPT_WRITING_GUIDE_base_en.md'):
    got = Path(hf_hub_download(repo_id='MiniMaxAI/MiniMax-H3', filename='docs/' + g, local_dir='/content/hf'))
    shutil.copy(str(got), str(GUIDES / g))
print(f'✅ 下载完成，{(time.time() - t0) / 60:.1f} 分钟')
"""),
    code("""#@title ③ 启动 ComfyUI（后台）＋ H3 Toybox，开网页
# 执行后下面会出现一个链接；显示成 localhost 也没关系，直接点它就会开新页面。
# ⚠️ 开页面的浏览器必须登录「跟这本 Colab 同一个 Google 账号」；账号不同就改用下一个单元格 ③-b。
#@markdown **作品存到云端硬盘**：素材库、文件夹、生成的视频、生成日志都放在「我的云端硬盘/H3Toybox」，
#@markdown 断线或不小心关掉运行时，重开后再跑一次 ①②③ 东西都还在。第一次会跳出授权窗口，按同意即可。
SAVE_TO_DRIVE = True  #@param {type:"boolean"}
#@markdown API 密钥也存到云端硬盘（下次不用重贴；但云端硬盘里会有一份密钥档）
SAVE_API_KEYS = False  #@param {type:"boolean"}
import subprocess, time, urllib.request, json, sys, os, shutil
def wait_http(url, name, log, tries=180):
    for i in range(tries):
        try:
            urllib.request.urlopen(url, timeout=2); print(name, '已启动'); return
        except Exception:
            time.sleep(2)
    print(open(log, encoding='utf-8', errors='ignore').read()[-3000:])
    raise RuntimeError(name + ' 没有启动成功，看上面的日志')

for proc in ('server', 'toybox'):
    if proc in globals() and globals()[proc].poll() is None:
        globals()[proc].terminate(); globals()[proc].wait()
# 作品放哪里：云端硬盘（授权成功）或这台运行时的暂存空间
DATA = Path('/content/h3toybox_data')
if SAVE_TO_DRIVE:
    try:
        from google.colab import drive
        drive.mount('/content/drive')
        DATA = Path('/content/drive/MyDrive/H3Toybox')
    except Exception as e:
        print('⚠️ 没有挂上云端硬盘（', e, '）：这次的作品只存在暂存空间，关掉运行时就会消失')
DATA.mkdir(parents=True, exist_ok=True)
# ComfyUI 的输出文件夹直接设在 DATA/output。不能用链接把 output/H3Toybox 接过去：
# ComfyUI 存档与 /view 都会解开链接检查真实位置，指到 output 外面就报
# 「Saving image outside the output folder is not allowed」。
output_root = DATA / 'output'
videos, out_dir = output_root / 'H3Toybox', COMFY / 'output' / 'H3Toybox'
videos.mkdir(parents=True, exist_ok=True)
# 旧版留下的东西搬过来，以前生成的视频才看得到：DATA/videos、旧链接指向的文件夹、机器上的 output/H3Toybox
old_dirs = [DATA / 'videos']
if out_dir.is_symlink():
    old_dirs.append(out_dir.resolve())
    out_dir.unlink()
elif out_dir.is_dir():
    old_dirs.append(out_dir)
for old in old_dirs:
    if old.is_dir() and old.resolve() != videos.resolve():
        for f in old.iterdir():
            if f.is_file() and not (videos / f.name).exists():
                shutil.move(str(f), str(videos / f.name))
# ComfyUI 只当引擎：只听 127.0.0.1，不对外开界面
server = subprocess.Popen([sys.executable, 'main.py', '--listen', '127.0.0.1', '--port', '8188',
                           '--output-directory', str(output_root)],
                          cwd=str(COMFY), stdout=open('/content/comfyui.log', 'w'), stderr=subprocess.STDOUT)
wait_http('http://127.0.0.1:8188/system_stats', 'ComfyUI', '/content/comfyui.log')
print('🎬 视频写到：', videos)
# H3 Toybox 的 Colab 设置（保留用户在网页设置页改过的内容，只覆写这台机器的路径）
(COMFY / 'input').mkdir(exist_ok=True)
cfg_path = DATA / 'config.json'
cfg = json.loads(cfg_path.read_text(encoding='utf-8')) if cfg_path.exists() else {}
cfg.update({
    'comfy_url': 'http://127.0.0.1:8188',
    'comfy_input_dir': str(COMFY / 'input'),
    'skills_dir': '/content/t8-enhancer/directional_skills',
    'free_after_rewrite': True,   # Colab 内存比较小：改写完就把 9B 模型卸载
})
cfg.pop('guides', None)
model_dir = COMFY / 'models' / 'diffusion_models'
active_unet = next((name for name in (globals().get('SELECTED_UNET'), cfg.get('unet'))
                    if name and (model_dir / name).is_file()), None)
if not active_unet:
    active_unet = next((p.name for p in sorted(model_dir.glob('*.safetensors')) if p.is_file()),
                       'Sulphur3_10ErosMax_SingularityV2_TriPRISM_TurboFusion_realism_int8_convrot.safetensors')
cfg['unet'] = active_unet
print('🎬 主模型：', active_unet)
# 🖼 图片页面：Colab 用 P-H3-Image，按实际文件判断是否已安装
PH3 = ('loras/p-h3-image_lora_bf16.safetensors', 'text_encoders/p-h3-image_text_encoder_int8_convrot.safetensors',
       'vae/p-h3-image_vae_int8_convrot.safetensors')
# 🤖 短片 Agent：Colab 上没有本地大模型，默认改走 Gemini（密钥在网页 ⚙ 设置填）
cfg['agent'] = dict(cfg.get('agent') or {}, provider=(cfg.get('agent') or {}).get('provider', 'gemini'))
cfg['image'] = dict(cfg.get('image') or {}, engine='ph3',
                    installed=all((COMFY / 'models' / f).is_file() for f in PH3))
ph3 = cfg['image'].get('ph3') or {}
if ph3.get('unet') and not (model_dir / ph3['unet']).is_file():
    ph3['unet'] = ''
cfg['image']['ph3'] = ph3
print('🖼 生图：', '已安装' if cfg['image']['installed'] else '没有安装（② 勾 INSTALL_IMAGE 才有）')
cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding='utf-8')
secrets = DATA / 'secrets.json' if SAVE_API_KEYS else Path('/content/h3toybox_secrets.json')
toybox = subprocess.Popen([sys.executable, 'server.py'], cwd=str(APP),
                          env=dict(os.environ, H3TOYBOX_PORT='8190', H3TOYBOX_DATA=str(DATA), H3TOYBOX_SECRETS=str(secrets)),
                          stdout=open('/content/toybox.log', 'w'), stderr=subprocess.STDOUT)
wait_http('http://127.0.0.1:8190/api/config', 'H3 Toybox', '/content/toybox.log', tries=30)
print('📁 作品存放位置：', DATA)
from google.colab import output
output.serve_kernel_port_as_window(8190, anchor_text='🧸 打开 H3 Toybox')
"""),
    code("""#@title ③-b（备用）用 cloudflare 网址开 H3 Toybox：浏览器登录的 Google 账号和 Colab 不同时用此单元格
# ⚠️ 网址没有密码，拿到的人都能用你的 GPU —— 不要贴到公开的地方。
import subprocess, re, time
if not Path('/content/cloudflared').exists():
    subprocess.run(['wget', '-q', '-O', '/content/cloudflared',
                    'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64'], check=True)
    subprocess.run(['chmod', '+x', '/content/cloudflared'], check=True)
# 通道的输出写进文件，不要接 PIPE：PIPE 没人读会塞满，通道就卡住
if 'tun' in globals() and tun.poll() is None:
    tun.terminate(); tun.wait()
open('/content/cloudflared.log', 'w').close()
tun = subprocess.Popen(['/content/cloudflared', 'tunnel', '--no-autoupdate', '--url', 'http://127.0.0.1:8190'],
                       stdout=open('/content/cloudflared.log', 'a'), stderr=subprocess.STDOUT)
url = None
for i in range(60):
    time.sleep(1)
    m = re.search(r'https://[a-z0-9-]+\\.trycloudflare\\.com', open('/content/cloudflared.log').read())
    if m:
        url = m.group(0); break
print('👉 H3 Toybox：', url or '（没拿到网址，看 /content/cloudflared.log）')
"""),
    code("""#@title 🔍 出问题时跑此单元格：看 GPU、ComfyUI 与 H3 Toybox 的日志
import subprocess
print(subprocess.run(['nvidia-smi'], capture_output=True, text=True).stdout)
print(subprocess.run(['free', '-g'], capture_output=True, text=True).stdout)
log = open('/content/comfyui.log', encoding='utf-8', errors='ignore').read()
keys = ('error', 'Error', 'Traceback', 'out of memory', 'SelfLift timing] high_resolution total', 'Prompt executed', 'IMPORT FAILED')
print('\\n'.join(l for l in log.splitlines() if any(k in l for k in keys))[-4000:])
print('---- H3 Toybox ----')
print(open('/content/toybox.log', encoding='utf-8', errors='ignore').read()[-2000:])
"""),
]

NOTEBOOKS = {
    'H3_Digital_Human.ipynb': cells,
    'H3_Basic_ComfyUI.ipynb': [HEAD_BASIC, cells[1], C2_BASIC, C3_BASIC, cells[4], cells[5], cells[9]],
    'H3_Toybox.ipynb': TOYBOX,
}
for fname, cs in NOTEBOOKS.items():
    nb = {'cells': cs,
          'metadata': {'accelerator': 'GPU', 'colab': {'provenance': [], 'gpuType': 'L4'},
                       'kernelspec': {'name': 'python3', 'display_name': 'Python 3'}},
          'nbformat': 4, 'nbformat_minor': 0}
    Path(fname).write_text(json.dumps(nb, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')
    # 自检：每个 code cell 都要能编译
    for i, c in enumerate(cs):
        if c['cell_type'] == 'code':
            compile(c['source'], f'{fname}:cell{i}', 'exec')
    print('ok', fname, 'cells =', len(cs))
