import base64
import json
from typing import Any


def b64encode_json(obj: Any) -> str:
    raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


def b64decode_json(b64: str) -> Any:
    raw = base64.b64decode(b64.encode("ascii"))
    return json.loads(raw.decode("utf-8"))


