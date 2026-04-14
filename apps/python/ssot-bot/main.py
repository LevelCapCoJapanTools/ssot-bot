"""エントリポイント: stdin から JSON を読み込み execute() を呼ぶ。

使用例:
    echo '{"repo": "owner/repo", ...}' | GITHUB_APP_ID=12345 GITHUB_PRIVATE_KEY="..." python main.py
"""

import json
import logging
import os
import sys

from bot import execute

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    stream=sys.stderr,
)


def main() -> None:
    app_id = os.environ["GITHUB_APP_ID"]
    private_key = os.environ["GITHUB_PRIVATE_KEY"].replace("\\n", "\n")
    payload: dict = json.load(sys.stdin)
    result = execute(payload, app_id, private_key)
    json.dump(result, sys.stdout)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
