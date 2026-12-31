#!/bin/zsh
set -eu
cd "${0:A:h}"
export PYTHONDONTWRITEBYTECODE=1
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if [[ ! -x .venv/bin/python || ! -f .venv/.studio-ready || requirements.txt -nt .venv/.studio-ready ]]; then
    echo '准备项目独立环境。仅首次安装或依赖变化时会下载。'
    if command -v uv >/dev/null; then
        [[ -x .venv/bin/python ]] || uv venv --python 3.12 .venv
        uv pip install --python .venv/bin/python -r requirements.txt
    else
        if command -v python3.12 >/dev/null; then
            runner=python3.12
        elif command -v python3.13 >/dev/null; then
            runner=python3.13
        else
            echo '请先安装 Python 3.12 或 uv。'
            exit 1
        fi
        [[ -x .venv/bin/python ]] || "$runner" -m venv .venv
        .venv/bin/python -m pip install -r requirements.txt
    fi
    touch .venv/.studio-ready
fi
.venv/bin/python -B selftest.py
.venv/bin/python -B preview.py
read -r "?回车关闭窗口。 " || true
