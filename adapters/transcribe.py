"""语音转写适配：faster-whisper 本地转写，全程不出机器（语音内容是隐私）。

设计成独立脚本、由 bot 子进程调用：模型加载 ~500MB 内存，转写完进程退出即释放，
常驻监听进程保持苗条；转写崩了也砸不到监听。
首次运行会下载模型（默认 small，约 460MB），之后走本地缓存。

用法：python3 adapters/transcribe.py <音频文件>    （stdout 输出转写文本）
模型可在 .env 配 FOREMAN_WHISPER_MODEL（tiny/base/small/medium，越大越准越慢）。
"""
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 本机网络不走代理什么都连不上，而 requests/huggingface_hub 不读 macOS 系统代理设置，
# 只认环境变量——把系统代理搬进来（用户自己设过的不动）。模型已缓存时下载不会发生。
for _k, _v in urllib.request.getproxies().items():
    os.environ.setdefault(f"{_k.upper()}_PROXY", _v)


def _env_model():
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.strip().startswith("FOREMAN_WHISPER_MODEL="):
                return line.split("=", 1)[1].strip()
    return ""


def transcribe(path):
    from faster_whisper import WhisperModel
    name = _env_model() or "small"
    model = WhisperModel(name, device="cpu", compute_type="int8")
    # initial_prompt 引导中文加标点；说英文时语言自动检测不受影响
    segments, _ = model.transcribe(str(path), initial_prompt="以下是普通话的句子。")
    return "".join(s.text for s in segments).strip()


if __name__ == "__main__":
    if len(sys.argv) < 2 or not Path(sys.argv[1]).exists():
        sys.exit("用法：python3 adapters/transcribe.py <音频文件>")
    print(transcribe(sys.argv[1]))
