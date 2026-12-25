# -*- coding: utf-8 -*-
"""生成精简版 H3 Colab 笔记本。修改本文件或 colab_runtime.py 后运行 python3 tools/build_notebooks.py。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.colab_runtime import MODEL_PRESETS, NOTEBOOK_VERSION

API_PATH = ROOT / "workflows/H3_digital_human_api.json"
SKILL_API_PATH = ROOT / "skills/h3-colab-digital-human/assets/workflow_api.json"

MODEL_CHOICES = json.dumps(list(MODEL_PRESETS), ensure_ascii=False)
DEFAULT_MODEL = json.dumps(next(iter(MODEL_PRESETS)), ensure_ascii=False)

BOOTSTRAP_PULL = """import importlib, subprocess, sys
from pathlib import Path
_R = Path('/content/minimax-h3-colab')
if (_R / '.git').is_dir():
    subprocess.run(['git', '-C', str(_R), 'pull', '--ff-only'], check=True)
else:
    subprocess.run(['git', 'clone', '--depth', '1', 'https://github.com/Mingtha/minimax-h3-colab.git', str(_R)], check=True)
if str(_R) not in sys.path:
    sys.path.insert(0, str(_R))
import tools.colab_runtime as rt
rt = importlib.reload(rt)
"""

BOOTSTRAP_ENSURE = """import subprocess, sys
from pathlib import Path
_R = Path('/content/minimax-h3-colab')
if not (_R / 'tools/colab_runtime.py').is_file():
    subprocess.run(['git', 'clone', '--depth', '1', 'https://github.com/Mingtha/minimax-h3-colab.git', str(_R)], check=True)
if str(_R) not in sys.path:
    sys.path.insert(0, str(_R))
import tools.colab_runtime as rt
"""


def md(source: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": source}


def code(source: str) -> dict:
    return {
        "cell_type": "code",
        "metadata": {"cellView": "form"},
        "execution_count": None,
        "outputs": [],
        "source": source,
    }


def intro(title: str, steps: str, note: str = "") -> dict:
    lines = [
        f"## {title} `{NOTEBOOK_VERSION}`",
        f"默认 G4 GPU（兼容 A100 / L4）· {steps}",
    ]
    if note:
        lines.append(note)
    return md("\n\n".join(lines))


def toybox_notebook() -> list[dict]:
    header = intro(
        "H3 Toybox",
        "① 部署启动 · ②-a 打开 Toybox · ②-b 打开 ComfyUI · ②-c 备用隧道 · 🔍 排错诊断",
    )
    cell_deploy = (
        "#@title ① 一键部署并启动 H3 Toybox { single-column: true }\n"
        f"主模型 = {DEFAULT_MODEL}  #@param {MODEL_CHOICES}\n"
        'HF_TOKEN = ""  #@param {type:"string", placeholder:"可选，填一次自动记到云盘（__CLEAR__ 清除）"}\n'
        '保存到云盘 = True  #@param {type:"boolean"}\n'
        '云盘缓存模型 = False  #@param {type:"boolean"}\n'
        '清理旧主模型 = False  #@param {type:"boolean"}\n\n'
        + BOOTSTRAP_PULL
        + """rt.deploy_toybox(
    model_preset=主模型,
    hf_token=HF_TOKEN,
    save_to_drive=保存到云盘,
    use_drive_cache=云盘缓存模型,
    clean_other_models=清理旧主模型,
)
"""
    )
    cell_reopen = (
        "#@title ②-a 重新打开 H3 Toybox 窗口\n"
        + BOOTSTRAP_ENSURE
        + "rt.reopen_toybox()\n"
    )
    cell_comfy = (
        "#@title ②-b 打开 ComfyUI 界面\n"
        + BOOTSTRAP_ENSURE
        + "rt.open_comfy()\n"
    )
    cell_tunnel = (
        "#@title ②-c Cloudflare 备用隧道 { single-column: true }\n"
        '目标服务 = "H3 Toybox (8190)"  #@param ["H3 Toybox (8190)", "ComfyUI (8188)"]\n\n'
        + BOOTSTRAP_ENSURE
        + "rt.open_tunnel(目标服务)\n"
    )
    cell_diag = (
        "#@title 🔍 排错诊断\n"
        + BOOTSTRAP_ENSURE
        + "rt.diagnose(check_toybox=True)\n"
    )
    return [header, code(cell_deploy), code(cell_reopen), code(cell_comfy), code(cell_tunnel), code(cell_diag)]


def digital_human_notebook() -> list[dict]:
    steps = "① 装环境 · ② 启动 · ③/③-b 打开 · ④ 下模型 · ⑤ 传照片 · ⑥ 提示词 · ⑦ 生成 · 🔍 诊断"
    header = intro("MiniMax H3 数字人", steps)
    cell_env = (
        "#@title ① 安装环境 { single-column: true }\n"
        'HF_TOKEN = ""  #@param {type:"string", placeholder:"可选，留空自动读 Colab 密钥"}\n\n'
        + BOOTSTRAP_PULL
        + "rt.setup_comfy(hf_token=HF_TOKEN)\n"
    )
    cell_launch = (
        "#@title ② 启动 ComfyUI 与数字人工作流\n"
        + BOOTSTRAP_ENSURE
        + "rt.launch_comfy()\n"
    )
    cell_open = (
        "#@title ③ 打开 ComfyUI { single-column: true }\n"
        '下载工作流 = False  #@param {type:"boolean"}\n'
        + BOOTSTRAP_ENSURE
        + "rt.open_comfy(download_workflow=下载工作流)\n"
    )
    cell_tunnel = (
        "#@title ③-b Cloudflare 备用隧道\n"
        + BOOTSTRAP_ENSURE
        + "rt.start_tunnel(8188, '/system_stats', 'ComfyUI', '②')\n"
    )
    cell_dl = (
        "#@title ④ 下载模型 { single-column: true }\n"
        f"主模型 = {DEFAULT_MODEL}  #@param {MODEL_CHOICES}\n"
        '云盘缓存模型 = False  #@param {type:"boolean"}\n'
        '清理旧主模型 = False  #@param {type:"boolean"}\n\n'
        + BOOTSTRAP_ENSURE
        + "rt.download_comfy_models(主模型, use_drive_cache=云盘缓存模型, clean_other_models=清理旧主模型)\n"
    )
    cell_upload = "#@title ⑤ 上传人物照片\n" + BOOTSTRAP_ENSURE + "rt.digital_upload()\n"
    cell_prompt = "#@title ⑥ 提示词与参数\n" + BOOTSTRAP_ENSURE + "rt.digital_prompt()\n"
    cell_generate = (
        "#@title ⑦ 生成视频 { single-column: true }\n"
        '自动下载 = True  #@param {type:"boolean"}\n\n'
        + BOOTSTRAP_ENSURE
        + "VIDEO_TASK = rt.digital_generate(auto_download=自动下载)\n"
    )
    cell_diag = "#@title 🔍 排错诊断\n" + BOOTSTRAP_ENSURE + "rt.diagnose(check_toybox=False)\n"
    return [header, code(cell_env), code(cell_launch), code(cell_open), code(cell_tunnel),
            code(cell_dl), code(cell_upload), code(cell_prompt), code(cell_generate), code(cell_diag)]


def validate_workflows() -> None:
    reference = json.loads(API_PATH.read_text(encoding="utf-8"))
    skill = json.loads(SKILL_API_PATH.read_text(encoding="utf-8"))
    required = {"1", "5", "7", "16", "54", "56", "61"}
    for name, workflow in [("笔记本", reference), ("skill", skill)]:
        missing = required - workflow.keys()
        if missing:
            raise ValueError(f"{name} 工作流缺少核心节点 {sorted(missing)}")
        for node_id, key in [("1", "unet_name"), ("54", "steps")]:
            if key not in workflow[node_id]["inputs"]:
                raise ValueError(f"{name} 工作流节点 {node_id} 缺少默认值 {key}")
    ignored = {"filename_prefix", "prompt", "image"}
    for workflow in (reference, skill):
        for node in workflow.values():
            for field in ignored:
                node.get("inputs", {}).pop(field, None)
    if reference != skill:
        changed = sorted(key for key in reference.keys() | skill.keys() if reference.get(key) != skill.get(key))
        raise ValueError(f"API 工作流不一致，差异节点 {changed}")


def main() -> None:
    validate_workflows()
    print("ok API 工作流一致性")
    notebooks = {
        "H3_Digital_Human.ipynb": digital_human_notebook(),
        "H3_Toybox.ipynb": toybox_notebook(),
    }
    for name, cells in notebooks.items():
        for index, cell in enumerate(cells):
            if cell["cell_type"] == "code":
                compile(cell["source"], f"{name}:cell{index}", "exec")
        notebook = {
            "cells": cells,
            "metadata": {
                "accelerator": "GPU",
                "colab": {"provenance": [], "gpuType": "G4"},
                "kernelspec": {"name": "python3", "display_name": "Python 3"},
            },
            "nbformat": 4,
            "nbformat_minor": 0,
        }
        (ROOT / name).write_text(json.dumps(notebook, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print("ok", name, "cells =", len(cells))


if __name__ == "__main__":
    main()
