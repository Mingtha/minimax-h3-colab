"""2026-11-04: H3 Toybox on Colab gets the 🖼 picture tab through P-H3-Image (PrunaAI): a LoRA on the PRISM model the
notebook already downloads + its own text encoder and image VAE = about 10 GB more (a full Qwen-Image would be
about 20 GB). Optional in cell ② (INSTALL_IMAGE); cell ③ tells the Toybox whether the files are really there."""
from pathlib import Path

p = Path(__file__).resolve().parent / "build_notebooks.py"
s = p.read_text(encoding="utf-8")


def rep(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:80])
    s = s.replace(old, new)


rep('''| ② 下载模型 | 约 50 GB（含 7 GB 的提示词改写模型，可以不勾） |''',
    '''| ② 下载模型 | 约 50 GB（含 7 GB 的提示词改写模型，可以不勾）；勾「加装生图」再多约 10 GB |''')
rep('''- 🧸 **参考生成**：图片 9 张／视频 3 段／音频 3 段当参考，提示词里用 `@图片1` 标记''',
    '''- 🖼 **图片**（选用）：文生图，或拿最多 8 张图做编辑（换表情、换衣服、换风格、把人放进场景）。用 [P-H3-Image](https://huggingface.co/PrunaAI/P-H3-Image-Comfy) 挂在同一颗 H3 模型上，只多约 10 GB
- 🤖 **短片 Agent**：一句话规划成多段短片（要先在 ⚙ 设置填 Gemini 密钥）
- 🧸 **参考生成**：图片 9 张／视频 3 段／音频 3 段当参考，提示词里用 `@图片1` 标记''')
rep('''if shutil.disk_usage('/content').free < 60 * 2**30:
    raise RuntimeError('磁盘剩不到 60 GiB，放不下约 50 GB 的模型。请更换运行时。')
print('✅ 环境检查通过，开始安装')
try:''', '''if shutil.disk_usage('/content').free < 72 * 2**30:
    raise RuntimeError('磁盘剩不到 72 GiB，放不下约 60 GB 的模型。请更换运行时。')
print('✅ 环境检查通过，开始安装')
try:''')
rep('''INCLUDE_REWRITER = True  #@param {type:"boolean"}
from huggingface_hub import hf_hub_download''', '''INCLUDE_REWRITER = True  #@param {type:"boolean"}
#@markdown 🖼 加装生图（多约 10 GB）：网页的「图片」页面可以文生图、拿最多 8 张图做编辑。挂在同一颗 H3 模型上。
INSTALL_IMAGE = True  #@param {type:"boolean"}
from huggingface_hub import hf_hub_download''')
rep('''] + (['text_encoders/minimax_h3_rewriter_ref2va_qwen3.5_9b_w4a8.safetensors'] if INCLUDE_REWRITER else [])]''',
    '''] + (['text_encoders/minimax_h3_rewriter_ref2va_qwen3.5_9b_w4a8.safetensors'] if INCLUDE_REWRITER else [])] + ([
    ('PrunaAI/P-H3-Image-Comfy', 'loras/p-h3-image_lora_bf16.safetensors', 'loras'),
    ('PrunaAI/P-H3-Image-Comfy', 'text_encoders/p-h3-image_text_encoder_int8_convrot.safetensors', 'text_encoders'),
    ('PrunaAI/P-H3-Image-Comfy', 'vae/p-h3-image_vae_int8_convrot.safetensors', 'vae'),
] if INSTALL_IMAGE else [])''')
rep('''cfg.pop('guides', None)
cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding='utf-8')''',
    '''cfg.pop('guides', None)
# 🖼 图片页面：Colab 用 P-H3-Image（挂在 PRISM 上）；有没有装，看文件是不是真的在
PH3 = ('loras/p-h3-image_lora_bf16.safetensors', 'text_encoders/p-h3-image_text_encoder_int8_convrot.safetensors',
       'vae/p-h3-image_vae_int8_convrot.safetensors')
cfg['image'] = dict(cfg.get('image') or {}, engine='ph3',
                    installed=all((COMFY / 'models' / f).is_file() for f in PH3))
print('🖼 生图：', '已安装' if cfg['image']['installed'] else '没有安装（② 勾 INSTALL_IMAGE 才有）')
cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding='utf-8')''')
p.write_text(s, encoding="utf-8")
print("patched")
